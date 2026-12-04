"""Load the shipped prerequisite code with fake device/RPC dependencies only."""
import importlib.util
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock,patch

ROOT=Path(os.environ['FRANKA22_TEST_PAYLOAD'])/'droid'


def load(path,name):
    spec=importlib.util.spec_from_file_location(name,ROOT/path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


def test_recording_rpc_never_launches_controller_and_owns_context():
    context=Mock();client=Mock()
    rpc=SimpleNamespace(Context=Mock(return_value=context),Client=Mock(return_value=client))
    with patch.dict(sys.modules,{'zerorpc':rpc}):
        mod=load('misc/server_interface.py','test_rpc_prerequisite')
        connection=mod.ServerInterface(ip_address='fixture.invalid',launch=False)
        client.launch_controller.assert_not_called();client.launch_robot.assert_not_called()
        rpc.Client.assert_called_once_with(context=context,heartbeat=20)
        connection.close();connection.close()
        client.close.assert_called_once();context.term.assert_called_once()


def environment_dependencies(validator):
    robot=Mock();camera=Mock()
    modules={
        'gym':SimpleNamespace(Env=object),
        'droid.calibration.calibration_utils':SimpleNamespace(load_calibration_info=lambda:{}),
        'droid.camera_utils.info':SimpleNamespace(camera_type_dict={}),
        'droid.misc.parameters':SimpleNamespace(hand_camera_id='fixture',nuc_ip='fixture.invalid'),
        'droid.misc.server_interface':SimpleNamespace(ServerInterface=robot),
        'droid.misc.time':SimpleNamespace(time_ms=lambda:0),
        'droid.misc.transformations':SimpleNamespace(change_pose_frame=Mock()),
        'droid.camera_utils.camera_readers.uvc_camera':SimpleNamespace(
            UvcMultiCameraWrapper=camera,validate_config=validator),
    }
    return modules,robot,camera


def test_invalid_uvc_config_rejected_before_robot_connection():
    import pytest
    modules,robot,camera=environment_dependencies(Mock(side_effect=ValueError('bad calibration')))
    with patch.dict(sys.modules,modules):
        mod=load('robot_env.py','test_invalid_robot_env')
        with pytest.raises(ValueError,match='bad calibration'):
            mod.RobotEnv(camera_backend='uvc',camera_config='fixture.yaml',do_reset=False)
    robot.assert_not_called();camera.assert_not_called()


def test_uvc_environment_honors_explicit_no_reset_and_closes_resources():
    modules,robot,camera=environment_dependencies(Mock())
    with patch.dict(sys.modules,modules):
        mod=load('robot_env.py','test_valid_robot_env')
        env=mod.RobotEnv(camera_backend='uvc',camera_config='fixture.yaml',do_reset=False)
        robot.return_value.update_joints.assert_not_called()
        robot.return_value.update_gripper.assert_not_called()
        env.close();env.close()
    robot.return_value.close.assert_called_once()
    camera.return_value.disable_cameras.assert_called_once()
