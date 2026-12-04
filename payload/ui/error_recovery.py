"""Local-only cleanup requested by the operator before starting a fresh A/B."""
import json
from pathlib import Path
import re
import shutil
import time
import hashlib

from submission import mark_manifest


def abandonment_plan(root, eid):
    """Read-only, exact local deletion scope; never changes Router scores."""
    root = Path(root).resolve()
    folder = _child(root, eid)
    manifest = folder / 'manifest.json'
    if manifest.is_symlink():
        raise ValueError('Linked manifest cannot be used for cleanup')
    document = json.loads(manifest.read_text(encoding='utf-8'))
    # Caller must hold the evaluation lock and exclude active jobs. A persisted
    # processing marker with no worker is an interrupted submission, also recoverable.
    if document.get('local_submission', {}).get('state') not in ('failed', 'processing'):
        raise ValueError('Only a failed local submission can be abandoned')
    assignment = document['assignment']
    if assignment['id'] != eid:
        raise ValueError('Evaluation identity mismatch')
    runs = assignment['runs']
    if len(runs) != 2 or {r['side'] for r in runs} != {'A', 'B'} or len({r['id'] for r in runs}) != 2:
        raise ValueError('Expected distinct A and B run directories')
    paths = [_child(folder, run['id']) for run in assignment['runs']]
    paths += [_child(folder, name) for name in ('ui-initial-scene', 'ui-feishu-photos')]
    cache = root.parent / 'eval_review_cache'
    if cache.exists():
        if cache.is_symlink() or cache.resolve().parent != root.parent:
            raise ValueError('Linked preview cache cannot be deleted')
        paths.append(_child(cache, eid))
    entries = []
    for path in paths:
        if not path.exists():
            continue
        if not path.is_dir():
            raise ValueError('Expected artifact directory: ' + path.name)
        for child in sorted(path.rglob('*')):
            if child.is_symlink() or (hasattr(child, 'is_junction') and child.is_junction()):
                raise ValueError('Linked artifact cannot be deleted: ' + child.name)
            if not child.resolve().is_relative_to(path.resolve()):
                raise ValueError('Artifact escapes its directory')
            if child.is_file():
                stat = child.stat()
                entries.append((str(child), stat.st_size, stat.st_mtime_ns))
    token = hashlib.sha256(json.dumps(entries).encode()).hexdigest()
    return dict(evaluation_id=eid, paths=[str(p) for p in paths], files=len(entries),
        bytes=sum(e[1] for e in entries), token=token, sides=[r['side'] for r in assignment['runs']],
        failure=document.get('local_abandon', {}).get('failure', document['local_submission']), scores_preserved=True)


def abandon_submission(root, eid, token):
    """Caller holds the evaluation lock; retryable on partial filesystem failure."""
    plan = abandonment_plan(root, eid)
    if not token or token != plan['token']:
        raise ValueError('Local data changed; inspect and confirm deletion again')
    receipt = {**plan, 'status': 'processing', 'requested_at': time.time()}
    mark_manifest(root, eid, local_abandon=receipt)
    try:
        for name in plan['paths']:
            path = Path(name)
            if path.exists():
                shutil.rmtree(path)
        if any(Path(name).exists() for name in plan['paths']):
            raise RuntimeError('Local artifacts remain after cleanup')
        mark_manifest(root, eid, local_abandon={**receipt, 'status': 'complete', 'completed_at': time.time()},
            local_submission={'state': 'abandoned'})
    except BaseException as exc:
        mark_manifest(root, eid, local_abandon={**receipt, 'status': 'failed'},
            local_submission={'state': 'failed', 'stage': '放弃本轮/删除本地数据',
                'error': type(exc).__name__, 'message': str(exc)[:2000]})
        raise


def _child(parent, name):
    if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', name):
        raise ValueError('Invalid evaluation artifact ID')
    path = parent / name
    if path.is_symlink() or (hasattr(path, 'is_junction') and path.is_junction()):
        raise ValueError('Linked evaluation artifacts cannot be deleted')
    if path.resolve().parent != parent.resolve():
        raise ValueError('Evaluation artifact escapes its parent')
    return path


def cleanup(root, eid, store):
    root = Path(root).resolve()
    folder = _child(root, eid)
    manifest = folder / 'manifest.json'
    if manifest.is_symlink():
        raise ValueError('Linked manifest cannot be used for cleanup')
    document = json.loads(manifest.read_text(encoding='utf-8'))
    recovery = document.get('error_recovery')
    row = store.get(eid)
    if not recovery or recovery.get('mode') != 'local_restart' or not row:
        raise ValueError('Explicit local restart is required before deleting captures')
    if row['confirmed_at'] or row['intent'] or document.get('submitted') or document.get('uploaded'):
        raise ValueError('Submitted or uploaded data cannot be deleted here')
    if recovery.get('cleanup_complete'):
        return
    assignment = document['assignment']
    if assignment['id'] != eid:
        raise ValueError('Evaluation identity mismatch')
    paths = [_child(folder, run['id']) for run in assignment['runs']]
    paths.append(_child(folder, 'ui-initial-scene'))
    cache = root.parent / 'eval_review_cache'
    if cache.exists():
        if cache.is_symlink() or cache.resolve().parent != root.parent:
            raise ValueError('Linked preview cache cannot be deleted')
        paths.append(_child(cache, eid))
    # Validate the whole deletion set before touching any artifact. Never follow links.
    for path in paths:
        if path.exists():
            if not path.is_dir():
                raise ValueError('Expected artifact directory: ' + path.name)
            for child in path.rglob('*'):
                if child.is_symlink() or (hasattr(child, 'is_junction') and child.is_junction()):
                    raise ValueError('Linked artifact cannot be deleted: ' + child.name)
                if not child.resolve().is_relative_to(path.resolve()):
                    raise ValueError('Artifact escapes its directory')
    for path in paths:
        if path.exists():
            shutil.rmtree(path)
    mark_manifest(root, eid, discarded=True, error_recovery={**recovery, 'cleanup_complete': True,
                                           'cleaned_at': time.time()})
