from pathlib import Path, PurePosixPath
from types import SimpleNamespace
import json
import sys
import pytest

sys.path.insert(0,str(Path(__file__).parents[1]))
import nuc_build as n
import portable


def recipe(tmp):
    for name in ('franka_panda_client','generated_grpc_protos'):
        folder=tmp/('CMakeFiles/'+name+'.dir');folder.mkdir(parents=True)
        (folder/'flags.make').write_text('CXX_DEFINES = -D_GLIBCXX_USE_CXX11_ABI=1\nCXX_INCLUDES = -I/opt/include\nCXX_FLAGS = -O3 -std=c++14\n')
    link=tmp/'CMakeFiles/franka_panda_client.dir/link.txt'
    link.write_text('/usr/bin/c++ -O3 CMakeFiles/franka_panda_client.dir/src/clients/franka_panda_client/franka_panda_client.cpp.o -o franka_panda_client libgenerated_grpc_protos.a /opt/lib/libfranka.so -lpthread')
    return link


def test_outputs_redirected_and_no_controller_execution(tmp_path):
    recipe(tmp_path)
    cmds=n.commands(PurePosixPath('/isolated/work'),PurePosixPath('/opt/env'),tmp_path,Path('/usr/bin/c++'))
    assert len(cmds)==9
    assert all(cmd[0]!='/isolated/work/franka_panda_client' for cmd in cmds)
    for cmd in cmds:
        if '-o' in cmd:assert cmd[cmd.index('-o')+1].startswith('/isolated/work/')
    assert '--python_out=/isolated/work' in cmds[0]


def test_unexpected_link_target_refused(tmp_path):
    link=recipe(tmp_path);link.write_text(link.read_text().replace('-o franka_panda_client','-o /live/controller'))
    with pytest.raises(ValueError):n.commands(PurePosixPath('/isolated'),PurePosixPath('/opt/env'),tmp_path,Path('/usr/bin/c++'))


def test_output_producing_flags_refused():
    with pytest.raises(ValueError):n.flags('CXX_DEFINES =\nCXX_INCLUDES =\nCXX_FLAGS = -O3 -MF /live/file\n')


def test_build_failure_recorded_no_install(tmp_path,monkeypatch):
    plan=dict(inputs={},baseline={},commands=[['/fixture/compiler','-o','isolated']])
    path=tmp_path/'build-plan.json';portable.save(path,plan)
    monkeypatch.setattr(n.subprocess,'run',lambda *a,**k:SimpleNamespace(returncode=1,stdout=b'',stderr=b'fixture failure'))
    with pytest.raises(RuntimeError,match='step failed'):n.run(tmp_path,portable.digest(path.read_bytes()))
    report=portable.read_json(tmp_path/'build-result.json')
    assert report['controller_executed'] is False and report['installed_files_modified'] is False
    assert report['baseline_unchanged'] is True and report['status']!='pass'
