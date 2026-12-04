import copy
import json
from pathlib import Path
import sys
import numpy as np
import pytest

sys.path.insert(0,str(Path(__file__).parents[1]))
import site_config
import camera_assets
from colosseum_client.roboeval import load_setup
from colosseum_client.roboeval_shared import validate_aperture


def site_input(tmp):
    fixture=Path(__file__).parent/'fixtures/roboeval'
    old=json.loads((fixture/'setup.json').read_text())
    camera=json.loads((fixture/'camera-calibration-source.json').read_text())
    ids=dict(head_image='11111111',left_image='22222222',right_image='33333333')
    for role,serial in ids.items():
        camera[role]['serial']=serial
        camera[role]['sdk_export']['serial']=serial
    (tmp/'camera.json').write_text(json.dumps(camera))
    evidence=dict(device_id='target-new-gripper',units='m',measured_at='2026-12-04',instrument='fixture',
        min_width_m=0,max_width_m=.0842,minimum_source='user_confirmed',installed_driver_max_width_m=.085,
        paired_measurements=[dict(actual_width_m=.0411,native_width_m=.0415),dict(actual_width_m=.0842,native_width_m=.085)])
    (tmp/'evidence.json').write_text(json.dumps(evidence))
    value=dict(aperture_evidence='evidence.json',camera_calibration='camera.json',camera_serials=ids,
        runtime_urdf=str((fixture/'runtime-panda-arm.urdf').resolve()),control_limits=str((fixture/'control-limits.yaml').resolve()),
        limits_semantics={'source':'synthetic test fixture'})
    for k in ('joint_position_lower_rad','joint_position_upper_rad','joint_speed_limits_rad_s','joint_torque_limits_nm'):value[k]=old[k]
    (tmp/'site.json').write_text(json.dumps(value))
    return tmp/'site.json'


def test_new_site_runtime_setup_and_evidence(tmp_path):
    source=site_input(tmp_path);out=tmp_path/'assets'
    site_config.generate(source,out)
    setup,assets,version=load_setup(out/'setup.json')
    assert setup['gripper_calibration']['max_width_m']==.0842
    assert setup['camera_serials']['head_image']=='11111111'
    assert len(version)==64
    (out/'aperture-evidence.json').write_text('{}')
    with pytest.raises(ValueError,match='hash'):load_setup(out/'setup.json')


def test_legacy_evidence_still_loads():
    setup,_,_=load_setup(Path(__file__).parent/'fixtures/roboeval/setup.json')
    validate_aperture(setup['gripper_calibration'])


def test_no_verified_flag_bypass_for_new_schema(tmp_path):
    source=site_input(tmp_path);out=tmp_path/'assets';site_config.generate(source,out)
    setup=json.loads((out/'setup.json').read_text());setup['gripper_calibration']['aperture_verified']=True
    (out/'setup.json').write_text(json.dumps(setup))
    with pytest.raises(ValueError,match='full-range'):load_setup(out/'setup.json')


def test_config_preserves_model_credentials_and_control(tmp_path):
    import yaml
    source=site_input(tmp_path);out=tmp_path/'assets';site_config.generate(source,out)
    original={'robot_type':'franka','token':'FAKE_TEST_ONLY','url':'wss://example.invalid',
        'control_hz':15,'max_trial_steps':800,'evaluation_dir':'keep','policy_server_url':'ws://127.0.0.1:1',
        'adapter_config':{'keep':True},'llm_model_api_keys':{'fake-model':'FAKE_TEST_ONLY'}}
    cfg=tmp_path/'robot.yaml';cfg.write_text(yaml.safe_dump(original))
    prepared=tmp_path/'prepared.yaml'
    site_config.robot_config(cfg,prepared,str((tmp_path/'target/setup.json').resolve()),out/'setup.json')
    actual=yaml.safe_load(prepared.read_text())
    for key in original:assert actual[key]==original[key]
    assert actual['skip_upload'] is True and actual['recording'] is True
    assert yaml.safe_load(cfg.read_text())==original


def test_bad_target_limits_do_not_create_output(tmp_path):
    p=site_input(tmp_path);v=json.loads(p.read_text());v['joint_speed_limits_rad_s'][0]=-1;p.write_text(json.dumps(v))
    with pytest.raises(ValueError):site_config.generate(p,tmp_path/'assets')
    assert not (tmp_path/'assets').exists()


def test_camera_asset_build_and_mismatch(tmp_path):
    spec={}
    for i,role in enumerate(('head_image','left_image','right_image')):
        serial=str(12300000+i)
        np.savez(tmp_path/(role+'.npz'),serial=np.array(serial),pixel_order=np.array('BGR'),
                 K=np.eye(3),map_x=np.zeros((720,1280),np.float32),map_y=np.zeros((720,1280),np.float32))
        sdk=dict(serial=serial,translation_unit='m',R=np.eye(3).tolist(),T_m=[.063,0,0],
            raw_left_K=np.eye(3).tolist(),raw_right_K=np.eye(3).tolist(),raw_left_d=[0]*5,raw_right_d=[0]*5)
        (tmp_path/(role+'.json')).write_text(json.dumps(sdk))
        spec[role]=dict(serial=serial,npz=role+'.npz',sdk_json=role+'.json')
    p=tmp_path/'cameras.json';p.write_text(json.dumps(spec))
    camera_assets.build(p,tmp_path/'out.json')
    assert len(json.loads((tmp_path/'out.json').read_text()))==3
    spec['head_image']['serial']='wrong';p.write_text(json.dumps(spec))
    with pytest.raises(ValueError,match='mismatch'):camera_assets.build(p,tmp_path/'bad.json')


def test_existing_uvc_maps_match_prepared_site_without_devices(tmp_path):
    import hashlib
    import yaml
    import check_camera_config
    from types import SimpleNamespace
    from unittest.mock import patch
    ids={role:str(12300000+i) for i,role in enumerate(('head_image','left_image','right_image'))}
    rows=[];optics={}
    for role,serial in ids.items():
        path=tmp_path/(serial+'.npz')
        np.savez(path,serial=np.array(serial),pixel_order=np.array('BGR'),K=np.eye(3),
                 map_x=np.zeros((720,1280),np.float32),map_y=np.zeros((720,1280),np.float32))
        sha=hashlib.sha256(path.read_bytes()).hexdigest()
        rows.append(dict(serial=serial,device='/dev/v4l/by-path/fixture-'+serial+'-video-index0',
                         identity_confirmed=True,calibration=str(path),calibration_sha256=sha))
        optics[role]=dict(npz_sha256=sha)
    uvc=tmp_path/'uvc.yaml';uvc.write_text(yaml.safe_dump(dict(version=1,cameras=rows)))
    robot=tmp_path/'robot.yaml';robot.write_text(yaml.safe_dump(dict(adapter_config=dict(camera_backend='uvc',camera_config=str(uvc)))))
    setup=tmp_path/'setup.json';setup.write_text(json.dumps(dict(camera_serials=ids,camera_calibration='optics.json')))
    optical=tmp_path/'optics.json';optical.write_text(json.dumps(optics))
    with patch.dict(sys.modules,{'cv2':SimpleNamespace()}):
        assert check_camera_config.check(robot,setup)['status']=='pass'
        optics['head_image']['npz_sha256']='0'*64;optical.write_text(json.dumps(optics))
        with pytest.raises(ValueError,match='installed UVC map'):check_camera_config.check(robot,setup)
