"""Observe real Client API confirmations; preserve the original export/upload order."""
import json
from pathlib import Path
from contextlib import contextmanager


def mark_manifest(root, eid, **fields):
    path = Path(root) / eid / 'manifest.json'
    if not path.exists():
        return
    value = json.loads(path.read_text(encoding='utf-8'))
    value.update(fields)
    tmp = path.with_suffix('.ui.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(path)


def submission_finished(document):
    status = document.get('local_submission') or {}
    return status.get('state') == 'complete' or (status.get('state') == 'abandoned'
        and document.get('local_abandon', {}).get('status') == 'complete')


def submission_blocker(root):
    """A result confirmation cannot release unfinished local processing."""
    for path in sorted(Path(root).glob('*/manifest.json')):
        document = json.loads(path.read_text(encoding='utf-8'))
        status = document.get('local_submission')
        if status and not submission_finished(document):
            return path.parent.name
    return None


@contextmanager
def local_submission(root, eid):
    mark_manifest(root, eid, local_submission={'state': 'processing'})
    try:
        yield
        from colosseum_client.franka_continuous_export import validate_export, validate_cleaned_source
        folder = Path(root) / eid
        document = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
        runs = document['assignment']['runs']
        if len(runs) != 2 or {run['side'] for run in runs} != {'A', 'B'}:
            raise ValueError('Both A and B datasets must be complete')
        for run in runs:
            path = folder / run['id']
            validate_export(path / 'lerobot', run['id'])
            validate_cleaned_source(path / 'lerobot')
            receipt = json.loads((path / 'png-cleanup.json').read_text(encoding='utf-8'))
            marker = json.loads((path / 'lerobot/meta/colosseum.json').read_text(encoding='utf-8'))
            source_videos_remain = any((path / 'roboeval' / name).exists() for name in marker.get('source_video_files', []))
            if receipt.get('status') != 'complete' or any(path.rglob('*.png')) or source_videos_remain:
                raise ValueError('Source image/video cleanup is incomplete: ' + run['side'])
        mark_manifest(root, eid, local_submission={'state': 'complete'})
    except BaseException as exc:
        side = None
        stage = '导出/校验/源文件清理'
        document = json.loads((Path(root) / eid / 'manifest.json').read_text(encoding='utf-8'))
        for run in document.get('assignment', {}).get('runs', []):
            path = Path(root) / eid / run['id']
            receipt = path / 'png-cleanup.json'
            if not receipt.exists() or json.loads(receipt.read_text()).get('status') != 'complete':
                side = run.get('side')
                stage = '导出/校验' if not (path / 'lerobot/meta/colosseum.json').exists() else '源文件清理/校验'
                break
        mark_manifest(root, eid, local_submission={'state': 'failed', 'error': type(exc).__name__,
            'message': str(exc)[:2000], 'side': side, 'stage': stage})
        raise


def reconcile(api, store, root, eid):
    row = store.get(eid)
    if not row or row['confirmed_at']:
        if row and row['confirmed_at']:
            mark_manifest(root, eid, submitted=True)
        return 'submitted' if row and row['confirmed_at'] else 'historical'
    if row['state'] == 'discarded':
        mark_manifest(root, eid, discarded=True)
        return 'discarded'
    if not row['intent'] and not row['discard_reason']:
        return row['state']
    try:
        remote = api.request('GET', '/assignments/' + eid)
    except Exception:
        store.state(eid, 'unknown')
        return 'unknown'
    if row['discard_reason'] and remote.get('state') in ('aborted', 'discarded', 'cancelled'):
        store.discard(eid)
        mark_manifest(root, eid, discarded=True)
        return 'discarded'
    if row['intent'] and remote.get('state') == 'completed' and remote.get('result') == json.loads(row['intent']):
        store.confirm(eid, remote['result'], 'assignment_get')
        mark_manifest(root, eid, submitted=True)
        return 'submitted'
    if remote.get('state') == 'pending':
        store.state(eid, 'scored')
        return 'scored'
    store.state(eid, 'unknown')
    return 'unknown'


def install_api_hook(ev, store, root, on_assignment=None):
    original = ev.EvalAPI.request

    def request(api, method, path, body=None):
        is_result = method.upper() == 'POST' and path.endswith('/result')
        eid = path.split('/')[2] if is_result else None
        if is_result:
            row = store.get(eid)
            if row and row['confirmed_at']:
                return {'ok': True}
            store.intent(eid, body)
        try:
            result = original(api, method, path, body)
        except BaseException:
            if is_result:
                store.state(eid, 'unknown')
            raise
        if is_result:
            store.confirm(eid, body)
        if method.upper() == 'POST' and path == '/next' and on_assignment:
            on_assignment(result)
        return result
    ev.EvalAPI.request = request
    return original
