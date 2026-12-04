"""Exercise the public CLI against generated files only; never use real devices."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import portable
import run_checks

ROOT=Path(__file__).resolve().parent


def fixture(root):
    target=root/'target'
    for group in ('client','ui'):
        run_checks.copy_sources(ROOT/'test_support'/group,target/group)
    entries=portable.manifest()['files']
    for e in entries:
        path=target/e['path'];base=ROOT/'base'/e['path']
        if e.get('base_sha256') is None:
            if path.exists():path.unlink()  # generated fixture only
            continue
        source=base if base.exists() else ROOT/'payload'/e['path']
        path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(source.read_bytes())
    return target,entries


def cli(*args):
    result=subprocess.run([sys.executable,'-I','-S','-X','utf8',str(ROOT/'portable.py'),*map(str,args)],
                          capture_output=True,text=True,encoding='utf-8')
    if result.returncode:raise RuntimeError(result.stderr or result.stdout)
    return json.loads(result.stdout)


def exercise():
    with tempfile.TemporaryDirectory(prefix='franka22-first-install-') as tmp:
        root=Path(tmp);target,entries=fixture(root)
        groups=sorted({e['path'].split('/')[0] for e in entries})
        mapping=root/'map.json';plan=root/'plan'
        argv=['map-template','--groups',','.join(groups),'--out',mapping]
        for group in groups:argv+=['--root',group+'='+str(target/group)]
        cli(*argv);report=cli('plan','--map',mapping,'--out',plan)
        if report['conflicts']:raise AssertionError(report['conflicts'])
        run_checks.assemble(root/'runtime',target/'client',target/'ui',target/'droid',[plan])
        rows=json.loads((plan/'plan.json').read_text(encoding='utf-8'))['rows']
        # Include the README's generated-site/config attach path in the transaction.
        source=root/'example.json';source.write_text('{"fixture_only":true}\n')
        destination=target/'assets/example.json'
        cli('attach',plan,'--source',source,'--target',destination)
        report=cli('report',plan)
        result=cli('install',plan,'--review-sha256',report['review_sha256'],'--services-stopped')
        for row in rows:
            assert portable.file_hash(row['target'])==row['after'],row['path']
        assert destination.read_bytes()==source.read_bytes()
        cli('rollback',plan,'--services-stopped')
        for row in rows:
            assert portable.file_hash(row['target'])==row['before'],row['path']
        assert not destination.exists()
        return {'status':'pass','payload_files':len(entries),'installed_files':result['files'],
                'groups':groups,'target_plan_assembly':'pass','rollback_all_hashes':'pass',
                'scope':'repository-only generated fixture; no hardware or target-host validation'}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--report')
    args=parser.parse_args();result=exercise();text=json.dumps(result,indent=2)
    if args.report:Path(args.report).write_text(text+'\n',encoding='utf-8')
    print(text)
