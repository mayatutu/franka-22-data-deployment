"""Restartable dataset backfill; never executes robot actions."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import fcntl
import json
from pathlib import Path
import re
import sys

from .evaluation import EvalAPI, save
from .robot_config import RobotClientConfig


def emit(event, **fields):
    print(json.dumps({'at': datetime.now(timezone.utc).isoformat(), 'event': event, **fields}, ensure_ascii=False), flush=True)


def safe_detail(response):
    # Validation input/context can contain credentials: retain only field locations/types/messages.
    try:
        detail = response.json().get('detail')
    except (ValueError, AttributeError):
        return None
    def clean(value):
        text = str(value)[:500]
        text = re.sub(r'https?://\S+', '[url]', text)
        text = re.sub(r'(?i)(bearer\s+|token[=: ]+|password[=: ]+)\S+', r'\1[redacted]', text)
        return text
    if isinstance(detail, list):
        return [{k: ([clean(x) for x in d[k]] if k == 'loc' and isinstance(d[k], list) else clean(d[k]))
                 for k in ('loc', 'type', 'msg') if k in d} for d in detail[:12] if isinstance(d, dict)]
    return clean(detail) if isinstance(detail, str) else None


class UploadAPI(EvalAPI):
    def __init__(self, config):
        super().__init__(config)
        self.last_request = None
        self.last_error = None
        self.client.event_hooks['response'].append(self._diagnostic)

    def _diagnostic(self, response):
        if response.is_error:
            response.read()
            self.last_error = {'status': response.status_code, 'detail': safe_detail(response)}

    def request(self, method, path, body=None):
        self.last_request = {'method': method, 'route': path.split('?')[0]}
        self.last_error = None
        return super().request(method, path, body)


def backfill_supplement_exports(config, manifest, local, assignment):
    """Repair only post-feedback supplemental exports; never execute a trial."""
    if not local.get('submitted') or not local.get('result'):
        return
    if assignment.get('state') != 'completed':
        raise ValueError('Supplement backfill requires a completed Router assignment')
    from .evaluation import export_evaluation_run
    for run in assignment['runs']:
        path = manifest.parent / run['id']
        if (path / 'roboeval/clock.json').exists() and not (path / 'lerobot/meta/info.json').exists():
            export_evaluation_run(config, assignment, local, run, path,
                                  assignment['task'], assignment.get('track', 'open'))



def upload_batch(root, manifests, api, *, retry_confirmed=False, limit=None, config=None):
    counts = Counter(); failures = []
    for manifest in manifests:
        ev = manifest.parent.name
        try:
            local = json.loads(manifest.read_text())
            assignment = None
            if limit is not None and counts['attempted_runs'] >= limit:
                break
            if config is not None and local.get('submitted') and local.get('result') and any(
                    manifest.parent.glob('*/roboeval/clock.json')):
                assignment = api.request('GET', f'/assignments/{ev}')
                backfill_supplement_exports(config, manifest, local, assignment)
            runs = [r for r in local.get('assignment', {}).get('runs', [])
                    if (manifest.parent / r['id'] / 'lerobot/meta/info.json').is_file()]
            if not runs:
                counts['no_dataset_evals'] += 1
                continue
            pending = []
            for run in runs:
                if local.get('datasets_uploaded', {}).get(run['id']) is True and not retry_confirmed:
                    counts['already_confirmed_runs'] += 1
                else:
                    pending.append(run)
            if not pending:
                continue
            if limit is not None and counts['attempted_runs'] >= limit:
                break
            if assignment is None:
                assignment = api.request('GET', f'/assignments/{ev}')
            owned = {r['id'] for r in assignment['runs']}
        except Exception as exc:
            counts['failed_evals'] += 1
            failure = {'evaluation_id': ev, 'stage': 'assignment_or_local_read', 'error_type': type(exc).__name__,
                       'request': getattr(api, 'last_request', None), 'http': getattr(api, 'last_error', None)}
            failures.append(failure); emit('failure', **failure)
            continue
        for run in pending:
            if limit is not None and counts['attempted_runs'] >= limit:
                break
            rid = run['id']; counts['attempted_runs'] += 1
            emit('run_start', evaluation_id=ev, run_id=rid, side=run.get('side'))
            try:
                if rid not in owned:
                    raise ValueError('Local run is not in server assignment')
                api.upload_dataset(rid, manifest.parent / rid / 'lerobot')
                # Merge fresh state after the network call; cooperate with UI operation lock.
                with (manifest.parent / '.ui-operation.lock').open('a') as state_lock:
                    fcntl.flock(state_lock, fcntl.LOCK_EX)
                    current = json.loads(manifest.read_text())
                    current.setdefault('datasets_uploaded', {})[rid] = True
                    save(manifest, current)
                counts['succeeded_runs'] += 1
                emit('run_success', evaluation_id=ev, run_id=rid)
            except Exception as exc:
                counts['failed_runs'] += 1
                failure = {'evaluation_id': ev, 'run_id': rid, 'stage': 'upload_or_confirmation',
                           'error_type': type(exc).__name__, 'request': getattr(api, 'last_request', None),
                           'http': getattr(api, 'last_error', None)}
                failures.append(failure); emit('failure', **failure)
            save(root / 'dataset-upload-progress.json', {'counts': dict(counts), 'failures': failures,
                 'updated_at': datetime.now(timezone.utc).isoformat(), 'complete': False})
    result = {'counts': dict(counts), 'failures': failures,
              'updated_at': datetime.now(timezone.utc).isoformat(), 'complete': True}
    save(root / 'dataset-upload-progress.json', result)
    emit('summary', **result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('config')
    parser.add_argument('--evaluation-id')
    parser.add_argument('--retry-confirmed', action='store_true', help='Revalidate even locally confirmed uploads')
    parser.add_argument('--limit-runs', type=int, help='Bound actual upload attempts for validation')
    args = parser.parse_args()
    if args.evaluation_id and not re.fullmatch(r'[A-Za-z0-9_-]+', args.evaluation_id):
        parser.error('Invalid evaluation ID')
    if args.limit_runs is not None and args.limit_runs < 1:
        parser.error('--limit-runs must be positive')
    config = RobotClientConfig.from_yaml(args.config)
    root = Path(config.evaluation_dir).resolve(); root.mkdir(parents=True, exist_ok=True)
    with (root / '.dataset-upload.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            emit('already_running', message='Another upload batch holds the lock; no duplicate started')
            return 0
        manifests = ([root / args.evaluation_id / 'manifest.json'] if args.evaluation_id
                     else sorted(root.glob('*/manifest.json')))
        emit('batch_start', manifests=len(manifests), retry_confirmed=args.retry_confirmed, limit_runs=args.limit_runs)
        api = UploadAPI(config)
        try:
            result = upload_batch(root, manifests, api, retry_confirmed=args.retry_confirmed, limit=args.limit_runs, config=config)
        finally:
            api.close()
        return 1 if result['failures'] else 0


if __name__ == '__main__':
    sys.exit(main())
