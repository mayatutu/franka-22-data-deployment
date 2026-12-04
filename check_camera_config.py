"""Validate existing UVC maps and prepared config without opening camera devices."""
import argparse
import importlib.util
import json
from pathlib import Path
import yaml

ROOT=Path(__file__).resolve().parent


def check(robot_config,setup_path):
    config=yaml.safe_load(Path(robot_config).read_text(encoding='utf-8'))
    adapter=config.get('adapter_config',{})
    if adapter.get('camera_backend')!='uvc':raise ValueError('Continuous recording requires adapter_config.camera_backend: uvc')
    path=Path(adapter.get('camera_config',''))
    if not path.is_absolute():raise ValueError('Use the existing absolute adapter_config.camera_config path')
    spec=importlib.util.spec_from_file_location('offline_uvc_check',ROOT/'payload/droid/camera_utils/camera_readers/uvc_camera.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    rows=module.validate_config(path)  # NPZ reads only; never constructs NativeStream.
    setup_path=Path(setup_path);setup=json.loads(setup_path.read_text(encoding='utf-8'))
    expected={str(x) for x in setup['camera_serials'].values()}
    if {r['serial'] for r in rows}!=expected:raise ValueError('UVC identities do not match setup roles')
    optics=json.loads((setup_path.parent/setup['camera_calibration']).read_text(encoding='utf-8'))
    by_serial={r['serial']:r for r in rows}
    for role,serial in setup['camera_serials'].items():
        if optics[role]['npz_sha256']!=by_serial[str(serial)]['calibration_sha256']:
            raise ValueError('Setup evidence does not describe the installed UVC map: '+role)
    return {'status':'pass','cameras':len(rows),'scope':'configuration and NPZ bytes only; no device opened'}


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--robot-config',required=True);p.add_argument('--setup',required=True)
    a=p.parse_args();print(json.dumps(check(a.robot_config,a.setup)))
