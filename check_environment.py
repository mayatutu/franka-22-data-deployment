"""Read installed dependency metadata and tool paths; no downloads or device imports."""
import argparse
import importlib.metadata
import json
import re
import shutil
import sys
import subprocess

CLIENT={'numpy':((1,26),(3,)), 'pyarrow':((18,),(26,)), 'Pillow':((10,),(12,)),
        'protobuf':((6,33,5),(7,)), 'PyYAML':((6,),(7,)), 'httpx':((0,27),(1,)),
        'websockets':((15,),(16,))}


def check(role, tests=False):
    requirements=dict(CLIENT) if role=='client' else {name:CLIENT[name] for name in ('PyYAML','protobuf','numpy')}
    if tests:requirements['pytest']=((9,),(10,))
    report=[]
    for name,(low,high) in requirements.items():
        try:
            version=importlib.metadata.version(name)
            parts=tuple(int(x) for x in re.findall(r'\d+',version)[:3])
            valid=(parts+(0,)*3)[:3]>=(low+(0,)*3)[:3] and (parts+(0,)*3)[:3]<(high+(0,)*3)[:3]
        except importlib.metadata.PackageNotFoundError:version=None;valid=False
        report.append(dict(package=name,version=version,compatible=valid))
    tools={name:shutil.which(name) for name in (['git','ffmpeg','ffprobe'] if role=='client' else ['git'])}
    python_ok=sys.version_info>=(3,10)
    encoder_ok=None
    if role=='client':
        encoder_ok=False
        if tools['ffmpeg']:
            result=subprocess.run([tools['ffmpeg'],'-hide_banner','-encoders'],capture_output=True,text=True,timeout=20)
            encoder_ok=result.returncode==0 and 'libx264' in result.stdout
    return dict(role=role,python=sys.version.split()[0],python_compatible=python_ok,
        packages=report,tools=tools,libx264=encoder_ok,
        ok=python_ok and all(r['compatible'] for r in report) and all(tools.values()) and encoder_ok is not False)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--role',choices=['client','policy'],required=True)
    p.add_argument('--tests',action='store_true',help='Also check the device-free test runner dependency')
    args=p.parse_args();r=check(args.role,args.tests);print(json.dumps(r,indent=2));raise SystemExit(0 if r['ok'] else 1)
