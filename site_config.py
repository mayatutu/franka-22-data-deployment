"""Generate target-specific recording assets without opening cameras or robots."""
from pathlib import Path
import argparse
import hashlib
import json
import os
import shutil
import math
from calibration import from_evidence, validate_evidence, finite

ROOT = Path(__file__).resolve().parent
ROLES = ('head_image', 'left_image', 'right_image')


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def write(path, obj):
    path = Path(path)
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False)+'\n', encoding='utf-8')
    os.chmod(path, 0o600)


def generate(input_path, output):
    input_path = Path(input_path).resolve()
    cfg = read(input_path)
    def resource(name):
        p = Path(cfg[name]).expanduser()
        if not p.is_absolute(): p = input_path.parent/p
        if not p.is_file(): raise ValueError('Missing resource: ' + name)
        return p.resolve()
    evidence = resource('aperture_evidence')
    calibration = from_evidence(evidence)
    cameras = read(resource('camera_calibration'))
    if set(cameras) != set(ROLES) or set(cfg['camera_serials']) != set(ROLES):
        raise ValueError('Exactly three camera roles required')
    serials = {role: str(cfg['camera_serials'][role]) for role in ROLES}
    if len(set(serials.values())) != 3 or any(not x.isdigit() for x in serials.values()):
        raise ValueError('Three distinct target serial numbers required')
    for role in ROLES:
        c = cameras[role]
        if str(c['serial']) != serials[role] or c['source_image_size'] != [1280, 720]:
            raise ValueError('Camera serial/input size mismatch: ' + role)
        # Runtime load_setup performs matrix and resized-image validation.
        if not all(k in c for k in ('K_source', 'view')):
            raise ValueError('Missing SDK/rectification camera fields: ' + role)
        sdk = c.get('sdk_export', {})
        stereo = c.get('sdk_stereo', {})
        if str(sdk.get('serial')) != serials[role] or stereo.get('unit') != 'm':
            raise ValueError('Missing or mismatched SDK stereo metadata: ' + role)
        for name, value, shape in [('K_source',c['K_source'],(3,3)),('R',stereo.get('R'),(3,3))]:
            if not isinstance(value,list) or len(value)!=shape[0] or any(not isinstance(row,list) or len(row)!=shape[1] for row in value):
                raise ValueError('Invalid camera matrix '+name)
            for row in value:
                for v in row: finite(v,name)
        t=stereo.get('T_m')
        if not isinstance(t,list) or len(t)!=3:raise ValueError('Invalid stereo translation')
        if not 0 < math.sqrt(sum(finite(x,'T_m')**2 for x in t)) < .5:raise ValueError('Stereo baseline/unit invalid')
    runtime = resource('runtime_urdf')
    limits = resource('control_limits')
    output = Path(output).absolute()
    if output.exists(): raise ValueError('Output exists; use a fresh directory')
    setup = read(ROOT/'templates/setup.template.json')
    setup['gripper_calibration'] = calibration
    setup['camera_serials'] = serials
    setup['model_provenance']['runtime_urdf_sha256'] = hashlib.sha256(runtime.read_bytes()).hexdigest()
    setup['model_provenance']['control_limits_sha256'] = hashlib.sha256(limits.read_bytes()).hexdigest()
    for key in ('joint_position_lower_rad','joint_position_upper_rad','joint_speed_limits_rad_s','joint_torque_limits_nm'):
        values = cfg[key]
        if not isinstance(values,list) or len(values)!=7:raise ValueError('Expected seven target limit values: '+key)
        setup[key] = [finite(v,key) for v in values]
    if any(a>=b for a,b in zip(setup['joint_position_lower_rad'],setup['joint_position_upper_rad'])):
        raise ValueError('Target joint lower/upper limits invalid')
    if any(x<=0 for key in ('joint_speed_limits_rad_s','joint_torque_limits_nm') for x in setup[key]):
        raise ValueError('Target speed/torque limits must be positive')
    if not isinstance(cfg['limits_semantics'],dict):raise ValueError('Missing limit provenance')
    setup['limits_semantics'] = cfg['limits_semantics']
    output.mkdir(parents=True, mode=0o700)
    shutil.copyfile(ROOT/'templates/fr3-kinematic.urdf', output/setup['urdf'])
    shutil.copyfile(runtime, output/setup['runtime_urdf'])
    shutil.copyfile(limits, output/setup['control_limits'])
    shutil.copyfile(evidence, output/setup['aperture_evidence'])
    write(output/setup['camera_calibration'], cameras)
    write(output/setup['camera_mounts'], {role: dict(serial=serials[role],
          parent_frame='panda_link8' if role == 'head_image' else 'panda_link0',
          translation_m=None, quaternion_wxyz=None, status='unavailable',
          source='not collected; mounting extrinsics excluded from agreed scope') for role in ROLES})
    write(output/'setup.json', setup)
    validate_evidence(setup['gripper_calibration'], output/setup['aperture_evidence'])
    return {'generated': str(output), 'device_id': calibration['device_id']}


def robot_config(original, output, setup, asset_setup):
    import yaml  # Use the existing Client environment; no dependency installation here.
    target = Path(setup)
    if not target.is_absolute(): raise ValueError('Final setup path must be absolute')
    cfg = yaml.safe_load(Path(original).read_text(encoding='utf-8'))
    if not isinstance(cfg, dict) or cfg.get('robot_type') != 'franka':
        raise ValueError('Expected existing Franka configuration')
    out = Path(output)
    if out.exists(): raise ValueError('Refusing to overwrite existing configuration')
    site = read(asset_setup)
    cfg.update(recording=True, roboeval_setup=str(target), skip_upload=True,
               image_width=512, image_height=288, cameras=site['camera_serials'])
    fd = os.open(out, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        yaml.safe_dump(cfg, f, allow_unicode=True, sort_keys=False)
    return {'prepared_private_config': str(out), 'credentials_printed': False}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='cmd', required=True)
    a = sub.add_parser('generate'); a.add_argument('--input', required=True); a.add_argument('--out', required=True)
    a = sub.add_parser('robot-config')
    a.add_argument('--original', required=True); a.add_argument('--out', required=True)
    a.add_argument('--final-setup', required=True); a.add_argument('--asset-setup', required=True)
    args = p.parse_args()
    result = generate(args.input, args.out) if args.cmd == 'generate' else robot_config(
        args.original, args.out, args.final_setup, args.asset_setup)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__': main()
