"""Run only device-free tests against a temporary runtime assembled from the frozen payload."""
from pathlib import Path
import argparse
import shutil
import sys
import tempfile
import os
import json

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))


def copy_sources(source, destination):
    source=Path(source).resolve()
    if not source.is_dir(): raise ValueError('Missing target source directory: '+str(source))
    for p in source.rglob('*'):
        rel=p.relative_to(source)
        if any(x in ('__pycache__','.git','.venv','envs','eval_runs','private','node_modules') for x in rel.parts):continue
        if p.is_file() and p.suffix in ('.py','.proto','.html','.js'):
            out=destination/rel;out.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(p,out)


def assemble(runtime, client_root=None, ui_root=None, droid_package=None, plans=()):
    import portable
    m=portable.manifest()
    target_mode=client_root is not None
    if plans and not target_mode:raise ValueError('--plan requires --client-root; do not test against a substituted baseline')
    if target_mode and (not plans or ui_root is None or droid_package is None):
        raise ValueError('Target verification requires --plan, --client-root, --ui-root and --droid-package')
    roots={}
    if target_mode:
        roots={k:Path(v).resolve() for k,v in [('client',client_root),('ui',ui_root),('droid',droid_package)]}
        for group,source in roots.items():copy_sources(source,runtime/group)
    else:
        copy_sources(ROOT/'test_support/client',runtime/'client')
    # In target mode only non-target groups supply test reference data. Never
    # silently add Client/UI/DROID changes absent from the reviewed plan.
    for source in (ROOT/'payload').rglob('*'):
        rel=source.relative_to(ROOT/'payload')
        if source.is_file() and (not target_mode or rel.parts[0] not in roots):
            out=runtime/rel;out.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(source,out)
    seen=set()
    for folder in plans:
        folder=Path(folder);plan=json.loads((folder/'plan.json').read_text(encoding='utf-8'))
        if plan['manifest_sha256']!=portable.digest((ROOT/'manifest.json').read_bytes()):
            raise ValueError('Plan belongs to a different release')
        for row in plan['rows']:
            name=row['path'];rel=Path(name)
            if rel.is_absolute() or '..' in rel.parts:raise ValueError('Invalid staged path')
            if row['status']!='ready':raise ValueError('Unresolved merge plan')
            if name.startswith('site/'):continue
            if name in seen:raise ValueError('Multiple plans supply the same file: '+name)
            seen.add(name)
            group=rel.parts[0]
            if group in roots:
                expected=roots[group]/Path(*rel.parts[1:])
                if Path(row['target']).resolve()!=expected.resolve():
                    raise ValueError('Plan target does not match the supplied source root: '+name)
                if portable.file_hash(expected)!=row['before']:
                    raise ValueError('Target changed after planning: '+name)
            data=(folder/'staged'/name).read_bytes()
            if portable.digest(data)!=row['after']:raise ValueError('Staged file changed')
            out=runtime/rel;out.parent.mkdir(parents=True,exist_ok=True);out.write_bytes(data)
    if target_mode:
        required={e['path'] for e in m['files'] if e['path'].split('/')[0] in roots}
        if required-seen:raise ValueError('Incomplete Client/UI/DROID plan: '+', '.join(sorted(required-seen)))
    return {'mode':'target-plan' if target_mode else 'package-fixture',
            'target_groups':sorted(roots),'reference_only_groups':['policy','plugins','external','flux','nuc'] if target_mode else []}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--junit',required=True)
    p.add_argument('--client-root',help='Existing target Client root (contains src); copied only')
    p.add_argument('--ui-root',help='Actual target UI source directory')
    p.add_argument('--droid-package',help='Actual target droid package directory')
    p.add_argument('--plan',action='append',default=[],help='Overlay reviewed staged plan, repeat for roles')
    p.add_argument('--setup',help='Validate the generated target setup using this temporary runtime before tests')
    p.add_argument('--select',nargs='*',help='Optional pytest test filenames/node IDs relative to tests/')
    args=p.parse_args()
    import portable
    portable.manifest()
    import pytest
    with tempfile.TemporaryDirectory(prefix='franka22-check-') as temp:
        runtime=Path(temp)
        print(json.dumps(assemble(runtime,args.client_root,args.ui_root,args.droid_package,args.plan)))
        os.environ['FRANKA22_TEST_PAYLOAD']=str(runtime)
        sys.path.insert(0,str(runtime/'client/src'))
        import colosseum_client.roboeval as recorder
        assert Path(recorder.__file__).is_relative_to(runtime)
        print('Verified test import:',recorder.__file__)
        if args.setup:
            recorder.load_setup(args.setup)
            print('Target setup and evidence validated; no device opened')
        selection=[str(ROOT/'tests'/s) for s in args.select] if args.select else [str(ROOT/'tests')]
        return pytest.main([*selection,'-q','--junitxml='+str(Path(args.junit).absolute())])


if __name__=='__main__':raise SystemExit(main())
