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


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--junit',required=True)
    p.add_argument('--client-root',help='Existing target Client root (contains src); copied only')
    p.add_argument('--plan',action='append',default=[],help='Overlay reviewed staged plan, repeat for roles')
    p.add_argument('--setup',help='Validate the generated target setup using this temporary runtime before tests')
    p.add_argument('--select',nargs='*',help='Optional pytest test filenames/node IDs relative to tests/')
    args=p.parse_args()
    import portable
    portable.manifest()
    import pytest
    with tempfile.TemporaryDirectory(prefix='franka22-check-') as temp:
        runtime=Path(temp)
        shutil.copytree(Path(args.client_root) if args.client_root else ROOT/'test_support/client',runtime/'client',
                        ignore=shutil.ignore_patterns('__pycache__','.git','.venv','envs','eval_runs','private'))
        for source in (ROOT/'payload').rglob('*'):
            if source.is_file():
                out=runtime/source.relative_to(ROOT/'payload')
                out.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(source,out)
        for folder in args.plan:
            folder=Path(folder);plan=json.loads((folder/'plan.json').read_text(encoding='utf-8'))
            for row in plan['rows']:
                if row['status']!='ready':raise ValueError('Unresolved merge plan')
                if row['path'].startswith('site/'):continue
                data=(folder/'staged'/row['path']).read_bytes()
                if portable.digest(data)!=row['after']:raise ValueError('Staged file changed')
                out=runtime/row['path'];out.parent.mkdir(parents=True,exist_ok=True);out.write_bytes(data)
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
