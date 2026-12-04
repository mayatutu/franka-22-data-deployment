"""Prepare/build isolated NUC artifacts using its existing compiler flags. Never run a controller."""
from pathlib import Path
import argparse
import hashlib
import json
import re
import shlex
import shutil
import subprocess
import portable


def flags(text):
    result = {}
    for key in ('CXX_DEFINES', 'CXX_INCLUDES', 'CXX_FLAGS'):
        match = re.search(r'^'+key+r'\s*=\s*(.*)$', text, re.M)
        if not match: raise ValueError('Missing compiler flags: '+key)
        result[key] = shlex.split(match.group(1))
    args = sum(result.values(), [])
    if any(x in ('-o','-MF','-MT','-MQ','-MJ','-MD','-MMD') or
           x.startswith(('-save-temps','-fplugin','-fprofile','@','-Wl,','-specs=')) for x in args):
        raise ValueError('Unsupported output-producing compiler flags; review target build')
    return result


def commands(work, prefix, build, compiler):
    client = flags((build/'CMakeFiles/franka_panda_client.dir/flags.make').read_text())
    proto = flags((build/'CMakeFiles/generated_grpc_protos.dir/flags.make').read_text())
    out = [[str(prefix/'bin/protoc'), '-I'+str(work), '-I'+str(prefix/'include'),
            '--cpp_out='+str(work), '--python_out='+str(work), str(work/'polymetis.proto')]]
    for name, config in [('polymetis.pb.cc',proto),('polymetis.grpc.pb.cc',proto),('franka_panda_client.cpp',client)]:
        out.append([str(compiler), '-I'+str(work), *config['CXX_DEFINES'], *config['CXX_INCLUDES'],
                    *config['CXX_FLAGS'], '-c',str(work/name),'-o',str(work/(name+'.o'))])
    out += [['/usr/bin/ar','qc',str(work/'libgenerated_grpc_protos.a'),str(work/'polymetis.pb.cc.o'),str(work/'polymetis.grpc.pb.cc.o')],
            ['/usr/bin/ranlib',str(work/'libgenerated_grpc_protos.a')]]
    link = shlex.split((build/'CMakeFiles/franka_panda_client.dir/link.txt').read_text())
    old = 'CMakeFiles/franka_panda_client.dir/src/clients/franka_panda_client/franka_panda_client.cpp.o'
    if (not link or Path(link[0]).resolve()!=compiler.resolve() or link.count(old)!=1
            or link.count('libgenerated_grpc_protos.a')!=1 or link.count('-o')!=1
            or link[link.index('-o')+1]!='franka_panda_client'):
        raise ValueError('Unsupported target link recipe; no build executed')
    link = [str(work/'franka_panda_client.cpp.o') if x==old else
            str(work/'libgenerated_grpc_protos.a') if x=='libgenerated_grpc_protos.a' else x for x in link]
    link[link.index('-o')+1] = str(work/'franka_panda_client')
    if any(not x.startswith(('-', '/')) or x.startswith('@') or
           any(bad in x for bad in ('-Map','--out-implib','--output','--plugin','-fplugin','-save-temps')) for x in link):
        raise ValueError('Unexpected relative/output link operand')
    out += [link, ['/usr/bin/readelf','-h',str(work/'franka_panda_client')],
            ['/usr/bin/readelf','-d',str(work/'franka_panda_client')]]
    return out


def prepare(plan_directory, prefix, build, compiler, output):
    plan_directory, prefix, build, compiler, output = [Path(x).resolve() for x in
        (plan_directory,prefix,build,compiler,output)]
    plan = portable.read_json(plan_directory/'plan.json')
    selected = {Path(r['path']).name:r for r in plan['rows'] if r['path'].startswith('nuc/')}
    inputs = ['polymetis.proto','franka_panda_client.cpp','roboeval_diagnostics.hpp']
    if output.exists(): raise ValueError('Output already exists')
    for name in inputs:
        r=selected[name]
        if r['status']!='ready':raise ValueError('Resolve NUC merge conflicts first')
        if portable.file_hash(r['target'])!=r['before']:raise ValueError('NUC baseline changed')
        data=(plan_directory/'staged'/r['path']).read_bytes()
        if portable.digest(data)!=r['after']:raise ValueError('Staged NUC source changed')
    original = Path(selected['polymetis.proto']['target']).read_text()
    incoming = (plan_directory/'staged'/selected['polymetis.proto']['path']).read_text()
    service = lambda s: re.findall(r'\bservice\s+\w+\s*\{[^}]*\}', re.sub(r'//[^\n]*','',s),re.S)
    if not service(original) or service(original)!=service(incoming):
        raise ValueError('RPC services changed: regenerate gRPC code with reviewed target toolchain')
    recipes = commands(output,prefix,build,compiler)
    output.mkdir(mode=0o700,parents=True)
    for name in inputs:
        shutil.copyfile(plan_directory/'staged'/selected[name]['path'],output/name)
    for name in ('polymetis.grpc.pb.h','polymetis.grpc.pb.cc'):
        shutil.copyfile(build/name,output/name)
    tracked = [Path(r['target']) for r in plan['rows'] if Path(r['target']).exists()]
    tracked += [build/'CMakeFiles/franka_panda_client.dir/flags.make',
                build/'CMakeFiles/generated_grpc_protos.dir/flags.make',
                build/'CMakeFiles/franka_panda_client.dir/link.txt']
    before = {str(p):portable.digest(p.read_bytes()) for p in tracked}
    report = dict(commands=recipes, baseline=before, build_root=str(build),
                  inputs={p.name:portable.digest(p.read_bytes()) for p in output.iterdir() if p.is_file()},
                  controller_executed=False, installed_files_modified=False)
    portable.save(output/'build-plan.json',report)
    return {'plan':str(output/'build-plan.json'),'review_sha256':portable.digest((output/'build-plan.json').read_bytes())}


def run(directory, review):
    directory=Path(directory).resolve();path=directory/'build-plan.json'
    if portable.digest(path.read_bytes())!=review:raise ValueError('Build plan review hash mismatch')
    plan=portable.read_json(path)
    for name,h in plan['inputs'].items():
        if portable.digest((directory/name).read_bytes())!=h:raise ValueError('Build input changed')
    if any(portable.file_hash(p)!=h for p,h in plan['baseline'].items()):raise ValueError('Baseline changed')
    result={'status':'building','controller_executed':False,'installed_files_modified':False,'steps':[]}
    try:
        for i,cmd in enumerate(plan['commands']):
            # Commands are reviewed arrays; no shell, service or controller invocation.
            completed=subprocess.run(cmd,cwd=directory,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=600)
            (directory/('step-%02d.stdout'%i)).write_bytes(completed.stdout)
            (directory/('step-%02d.stderr'%i)).write_bytes(completed.stderr)
            result['steps'].append({'step':i,'returncode':completed.returncode})
            if completed.returncode:raise RuntimeError('Build step failed: '+str(i))
        for name in ('franka_panda_client','libgenerated_grpc_protos.a','polymetis.pb.h','polymetis.pb.cc','polymetis_pb2.py'):
            if not (directory/name).is_file() or (directory/name).stat().st_size==0:
                raise RuntimeError('Missing build artifact: '+name)
        if (directory/'franka_panda_client').read_bytes()[:4]!=b'\x7fELF':
            raise RuntimeError('Controller artifact is not ELF')
        result['status']='pass'
    except BaseException as exc:
        result['status']='failed'
        result['error']=str(exc)
        raise
    finally:
        result['baseline_unchanged']=all(portable.file_hash(p)==h for p,h in plan['baseline'].items())
        if not result['baseline_unchanged']:result['status']='failed'
        result['artifacts']={p.name:portable.digest(p.read_bytes()) for p in directory.iterdir() if p.is_file()}
        portable.save(directory/'build-result.json',result)
    if not result['baseline_unchanged']:raise RuntimeError('Baseline changed during isolated build')
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__);s=p.add_subparsers(dest='cmd',required=True)
    a=s.add_parser('prepare')
    for name in ('plan','prefix','build','compiler','out'):a.add_argument('--'+name,required=True)
    a=s.add_parser('build');a.add_argument('directory');a.add_argument('--review-sha256',required=True)
    a=p.parse_args()
    r=prepare(a.plan,a.prefix,a.build,a.compiler,a.out) if a.cmd=='prepare' else run(a.directory,a.review_sha256)
    print(json.dumps(r,indent=2))


if __name__=='__main__':main()
