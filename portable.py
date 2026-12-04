"""Local-files-only preparation/install/rollback. No network, services or device APIs."""
from pathlib import Path
import argparse
import ast
import contextlib
import hashlib
import json
import os
import shutil
import stat
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def save(path, value):
    atomic(Path(path), (json.dumps(value, indent=2, ensure_ascii=False)+'\n').encode(), 0o600)


def safe(path):
    p = Path(path)
    if not p.is_absolute():
        raise ValueError('Target must be absolute: ' + str(p))
    for parent in [p, *p.parents]:
        if parent.is_symlink():
            raise ValueError('Symlink path refused: ' + str(parent))
        if hasattr(parent, 'is_junction') and parent.is_junction():
            raise ValueError('Junction path refused: ' + str(parent))
    if p.exists() and not p.is_file():
        raise ValueError('Expected regular file: ' + str(p))
    return p


def file_hash(path):
    p = safe(path)
    return digest(p.read_bytes()) if p.exists() else None


def atomic(path, data, mode=0o600, owner=None):
    safe(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    safe(path)
    fd, tmp = tempfile.mkstemp(prefix='.franka22-', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        if owner is not None and hasattr(os, 'chown'):
            st = os.stat(tmp)
            if (st.st_uid, st.st_gid) != tuple(owner):
                os.chown(tmp, *owner)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)  # Only this call's rebuildable temporary file.


def manifest():
    m = read_json(ROOT/'manifest.json')
    for e in m['files']:
        rel = Path(e['path'])
        if rel.is_absolute() or '..' in rel.parts:
            raise ValueError('Invalid package path')
        if digest((ROOT/'payload'/rel).read_bytes()) != e['sha256']:
            raise ValueError('Payload checksum mismatch: ' + str(rel))
        if e['base_available'] and digest((ROOT/'base'/rel).read_bytes()) != e['base_sha256']:
            raise ValueError('Base checksum mismatch: ' + str(rel))
    return m


def syntax(data, name):
    if name.endswith('.py'):
        ast.parse(data.decode('utf-8-sig'), filename=name)
    try:
        text = data.decode('utf-8-sig')
    except UnicodeDecodeError:
        if name.endswith(('.py', '.json', '.yaml', '.yml', '.proto', '.cpp', '.hpp')):
            raise
        return  # Reviewed local binary attachment (e.g. an isolated NUC build).
    if any(line.startswith(('<<<<<<<', '=======', '>>>>>>>')) for line in text.splitlines()):
        raise ValueError('Unresolved conflict markers: ' + name)


def prepare(mapping, output):
    m = manifest()
    mapping = read_json(mapping)
    files = mapping['files']
    known = {e['path'] for e in m['files']}
    if not files or set(files) - known:
        raise ValueError('Empty map or unknown file IDs')
    targets = [safe(p) for p in files.values()]
    if len({str(p.resolve()).casefold() if os.name == 'nt' else str(p.resolve()) for p in targets}) != len(targets):
        raise ValueError('Duplicate target paths')
    output = Path(output).absolute()
    if output.exists():
        raise ValueError('Plan directory already exists; use a fresh directory')
    if any(output == p or p in output.parents or output in p.parents for p in targets):
        raise ValueError('Plan directory overlaps target')
    output.mkdir(parents=True)
    plan = dict(release_id=m['release_id'], manifest_sha256=digest((ROOT/'manifest.json').read_bytes()),
                excluded=sorted(known-set(files)), rows=[])
    for e in m['files']:
        name = e['path']
        if name not in files:
            continue
        target = safe(files[name])
        current = target.read_bytes() if target.exists() else None
        before = digest(current) if current is not None else None
        incoming = (ROOT/'payload'/name).read_bytes()
        status = 'ready'
        method = 'exact-baseline'
        if before == e['sha256']:
            result, method = incoming, 'already-installed'
        elif before == e['base_sha256']:
            result = incoming
        elif current is not None and e['base_available']:
            if shutil.which('git') is None:
                raise ValueError('Git executable required for local three-way merge; no repository writes occur')
            with tempfile.TemporaryDirectory(prefix='franka22-merge-') as temp:
                a, b, c = [Path(temp)/n for n in ('current', 'base', 'incoming')]
                a.write_bytes(current)
                b.write_bytes((ROOT/'base'/name).read_bytes())
                c.write_bytes(incoming)
                r = subprocess.run(['git', 'merge-file', '-p', str(a), str(b), str(c)],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                if r.returncode not in range(0, 128):
                    raise ValueError('git merge-file failed: ' + name)
                result = r.stdout
                status = 'conflict' if r.returncode else 'ready'
                method = 'three-way'
        else:
            # Never silently replace unrelated/new-file collisions or missing known files.
            result = current if current is not None else incoming
            status, method = 'conflict', 'manual-baseline-review-required'
        if status == 'ready':
            syntax(result, name)
        stage = output/'staged'/name
        stage.parent.mkdir(parents=True, exist_ok=True)
        stage.write_bytes(result)
        if current is not None:
            snapshot = output/'original'/name
            snapshot.parent.mkdir(parents=True, exist_ok=True)
            snapshot.write_bytes(current)
        st = target.stat() if target.exists() else None
        plan['rows'].append(dict(path=name, target=str(target), before=before, after=digest(result),
                                 status=status, method=method, mode=stat.S_IMODE(st.st_mode) if st else 0o644,
                                 owner=[st.st_uid, st.st_gid] if st and os.name != 'nt' else None))
    save(output/'plan.json', plan)
    return report(output)


def report(directory):
    directory = Path(directory)
    p = directory/'plan.json'
    plan = read_json(p)
    return dict(plan=str(p), review_sha256=digest(p.read_bytes()), files=len(plan['rows']),
                conflicts=[r['path'] for r in plan['rows'] if r['status'] != 'ready'],
                excluded=plan['excluded'])


def resolve(directory, name, reviewed):
    directory = Path(directory)
    plan = read_json(directory/'plan.json')
    row = next(r for r in plan['rows'] if r['path'] == name)
    if file_hash(row['target']) != row['before']:
        raise ValueError('Target changed since planning')
    data = Path(reviewed).read_bytes()
    syntax(data, name)
    atomic(directory/'staged'/name, data)
    row.update(after=digest(data), status='ready', method='explicit-reviewed-resolution')
    save(directory/'plan.json', plan)
    return report(directory)


def attach(directory, source, target):
    directory = Path(directory).absolute()
    if (directory/'receipt.json').exists():
        raise ValueError('Cannot change an executed transaction')
    target = safe(target)
    data = Path(source).read_bytes()
    plan = read_json(directory/'plan.json')
    if any(Path(r['target']).resolve() == target.resolve() for r in plan['rows']):
        raise ValueError('Target already present in plan')
    if directory in target.parents:
        raise ValueError('Target overlaps plan')
    name = 'site/%04d-%s' % (len(plan['rows']), target.name)
    syntax(data, name)
    before = file_hash(target)
    st = target.stat() if target.exists() else None
    atomic(directory/'staged'/name, data)
    if before is not None:
        atomic(directory/'original'/name, target.read_bytes())
    plan['rows'].append(dict(path=name, target=str(target), before=before, after=digest(data),
        status='ready', method='explicit-site-asset', mode=stat.S_IMODE(st.st_mode) if st else 0o600,
        owner=[st.st_uid, st.st_gid] if st and os.name != 'nt' else None))
    save(directory/'plan.json', plan)
    return report(directory)


@contextlib.contextmanager
def lock(directory):
    p = Path(directory)/'.transaction-lock'
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.write(fd, str(os.getpid()).encode())
    os.close(fd)
    try:
        yield
    finally:
        p.unlink()


def verify_plan(directory, review):
    directory = Path(directory).absolute()
    p = directory/'plan.json'
    if digest(p.read_bytes()) != review:
        raise ValueError('Review digest differs; inspect the current plan')
    plan = read_json(p)
    if digest((ROOT/'manifest.json').read_bytes()) != plan['manifest_sha256']:
        raise ValueError('Release changed since plan generation')
    manifest()
    for r in plan['rows']:
        if r['status'] != 'ready':
            raise ValueError('Resolve all conflicts before installation')
        data = (directory/'staged'/r['path']).read_bytes()
        if digest(data) != r['after']:
            raise ValueError('Staged content modified; use resolve to record reviewed bytes')
        syntax(data, r['path'])
    return directory, plan


def restore(directory, receipt):
    # Preflight every file before restoring any; refuse concurrent edits.
    for r in receipt['rows']:
        if file_hash(r['target']) not in (r['before'], r['after']):
            raise ValueError('Concurrent modification blocks rollback: ' + r['path'])
        if r['before'] is not None:
            if digest((directory/'backup'/r['path']).read_bytes()) != r['before']:
                raise ValueError('Backup corrupted: ' + r['path'])
    for r in reversed(receipt['rows']):
        target = safe(r['target'])
        if file_hash(target) == r['before']:
            continue
        if r['before'] is None:
            quarantine = directory/'quarantine'/r['path']
            if quarantine.exists():
                raise ValueError('Quarantine already exists')
            quarantine.parent.mkdir(parents=True, exist_ok=True)
            os.replace(target, quarantine)
        else:
            atomic(target, (directory/'backup'/r['path']).read_bytes(), r['mode'], r['owner'])
        if file_hash(target) != r['before']:
            raise ValueError('Restore verification failed')
    receipt['status'] = 'rolled_back'
    save(directory/'receipt.json', receipt)


def install(directory, review):
    directory, plan = verify_plan(directory, review)
    with lock(directory):
        if (directory/'receipt.json').exists():
            receipt = read_json(directory/'receipt.json')
            if receipt['status'] == 'installed' and all(file_hash(r['target']) == r['after'] for r in receipt['rows']):
                return {'status': 'already-installed'}
            raise ValueError('Existing transaction: inspect/rollback, then create a new plan')
        for r in plan['rows']:
            if file_hash(r['target']) != r['before']:
                raise ValueError('Target changed before installation: ' + r['path'])
        backup = directory/'backup'
        backup.mkdir(mode=0o700)
        for r in plan['rows']:
            if r['before'] is not None:
                data = safe(r['target']).read_bytes()
                if digest(data) != r['before']:
                    raise ValueError('Target changed during backup')
                atomic(backup/r['path'], data, 0o600)
                if digest((backup/r['path']).read_bytes()) != r['before']:
                    raise ValueError('Backup verification failed')
        receipt = dict(status='installing', rows=plan['rows'], review_sha256=review)
        save(directory/'receipt.json', receipt)
        try:
            for r in plan['rows']:
                if file_hash(r['target']) != r['before']:
                    raise ValueError('Concurrent modification during installation')
                data = (directory/'staged'/r['path']).read_bytes()
                if digest(data) != r['after']:
                    raise ValueError('Staged bytes changed during installation')
                atomic(safe(r['target']), data, r['mode'], r['owner'])
                if file_hash(r['target']) != r['after']:
                    raise ValueError('Installed content verification failed')
            receipt['status'] = 'installed'
            save(directory/'receipt.json', receipt)
        except Exception:
            restore(directory, receipt)
            raise
    return {'status': 'installed', 'files': len(plan['rows'])}


def rollback(directory):
    directory = Path(directory).absolute()
    with lock(directory):
        receipt = read_json(directory/'receipt.json')
        restore(directory, receipt)
    return {'status': 'rolled_back'}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='command', required=True)
    sub.add_parser('verify')
    a = sub.add_parser('map-template')
    a.add_argument('--groups', required=True, help='Comma-separated client,ui,droid,policy,plugins,external,flux,nuc')
    a.add_argument('--out', required=True)
    a.add_argument('--root',action='append',default=[],help='Optional GROUP=/absolute/root; repeat per group')
    a = sub.add_parser('plan')
    a.add_argument('--map', required=True)
    a.add_argument('--out', required=True)
    a = sub.add_parser('report'); a.add_argument('directory')
    a = sub.add_parser('resolve')
    a.add_argument('directory'); a.add_argument('--path', required=True); a.add_argument('--reviewed', required=True)
    a = sub.add_parser('attach')
    a.add_argument('directory'); a.add_argument('--source', required=True); a.add_argument('--target', required=True)
    a = sub.add_parser('install')
    a.add_argument('directory'); a.add_argument('--review-sha256', required=True)
    a.add_argument('--services-stopped', action='store_true', required=True)
    a = sub.add_parser('rollback')
    a.add_argument('directory'); a.add_argument('--services-stopped', action='store_true', required=True)
    args = p.parse_args()
    if args.command == 'verify':
        m = manifest(); result = dict(release=m['release_id'], files=len(m['files']), status='verified')
    elif args.command == 'map-template':
        groups = set(args.groups.split(','))
        m = manifest()
        known = {e['path'].split('/')[0] for e in m['files']}
        if groups-known: raise ValueError('Unknown groups')
        roots={}
        for item in args.root:
            group,value=item.split('=',1)
            if group not in groups or not Path(value).is_absolute():raise ValueError('Invalid group root')
            roots[group]=Path(value)
        out = Path(args.out)
        if out.exists(): raise ValueError('Map already exists')
        save(out.absolute(), {'files': {e['path']: str(roots[e['path'].split('/')[0]]/e['path'].split('/',1)[1])
             if e['path'].split('/')[0] in roots else 'REPLACE_WITH_ABSOLUTE_TARGET_PATH'
             for e in m['files'] if e['path'].split('/')[0] in groups}})
        result = {'map': str(out)}
    elif args.command == 'plan': result = prepare(args.map, args.out)
    elif args.command == 'report': result = report(args.directory)
    elif args.command == 'resolve': result = resolve(args.directory, args.path, args.reviewed)
    elif args.command == 'attach': result = attach(args.directory, args.source, args.target)
    elif args.command == 'install': result = install(args.directory, args.review_sha256)
    else: result = rollback(args.directory)
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
