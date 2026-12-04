"""Build optical calibration assets from existing NPZ and SDK exports; no live camera API."""
from pathlib import Path
import argparse
import hashlib
import json
import numpy as np


def sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''):h.update(chunk)
    return h.hexdigest()


def matrix(value, shape, name):
    a=np.asarray(value,dtype=float)
    if a.shape!=shape or not np.isfinite(a).all():raise ValueError('Invalid '+name)
    return a


def build(input_path, output):
    input_path=Path(input_path).resolve();spec=json.loads(input_path.read_text(encoding='utf-8'))
    if set(spec)!={'head_image','left_image','right_image'}:raise ValueError('Exactly three roles required')
    result={}
    for role,row in spec.items():
        serial=str(row['serial'])
        npz=(input_path.parent/row['npz']).resolve()
        sdk_path=(input_path.parent/row['sdk_json']).resolve()
        sdk=json.loads(sdk_path.read_text(encoding='utf-8'))
        if str(sdk['serial'])!=serial or sdk['translation_unit']!='m':
            raise ValueError('SDK serial/unit mismatch')
        with np.load(npz,allow_pickle=False) as data:
            if str(data['serial'].item())!=serial or str(data['pixel_order'].item())!='BGR':
                raise ValueError('NPZ identity/pixel order mismatch')
            K=matrix(data['K'],(3,3),'rectified K')
            for key in ('map_x','map_y'):
                if data[key].shape!=(720,1280) or data[key].dtype!=np.float32 or not np.isfinite(data[key]).all():
                    raise ValueError('Invalid rectification map')
        R=matrix(sdk['R'],(3,3),'stereo R');T=matrix(sdk['T_m'],(3,),'stereo T')
        if not np.allclose(R.T@R,np.eye(3),atol=1e-4) or abs(np.linalg.det(R)-1)>1e-4:
            raise ValueError('Invalid stereo rotation')
        for name in ('raw_left_K','raw_right_K'):matrix(sdk[name],(3,3),name)
        for name in ('raw_left_d','raw_right_d'):
            a=np.asarray(sdk[name],dtype=float)
            if a.ndim!=1 or a.size<4 or not np.isfinite(a).all():raise ValueError('Invalid '+name)
        if not 0 < np.linalg.norm(T) < .5:raise ValueError('Stereo baseline/unit invalid')
        result[role]=dict(serial=serial,view='left_rectified_optical',source_image_size=[1280,720],
            K_source=K.tolist(),distortion_recorded=[0.]*5,
            image_pipeline='UVC BGR left eye; installed NPZ rectification; FFmpeg Lanczos resize',
            npz_sha256=sha(npz),sdk_export_sha256=sha(sdk_path),sdk_export=sdk,
            sdk_stereo=dict(R=R.tolist(),T_m=T.tolist(),unit='m',
                reference='SDK raw stereo transform; internal optical cameras, not robot/world'))
    if len({r['serial'] for r in result.values()})!=3:raise ValueError('Duplicate serials')
    output=Path(output)
    with output.open('x',encoding='utf-8') as f:json.dump(result,f,indent=2);f.write('\n')
    return {'output':str(output),'cameras':3}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input',required=True);p.add_argument('--out',required=True)
    a=p.parse_args();print(json.dumps(build(a.input,a.out)))


if __name__=='__main__':main()
