"""Device-free, standard-library validation of site-specific aperture evidence."""
import hashlib
import json
import math
import re


def finite(value, name):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(name + ' must be a finite number')
    return float(value)


def validate(calibration):
    c = calibration
    if c.get('verification_status') != 'measured_points_v1':
        raise ValueError('Expected measured_points_v1')
    if c.get('aperture_verified') is not False or c.get('full_range_accuracy') != 'not_validated':
        raise ValueError('Point measurements do not establish full-range calibration')
    if c.get('larger_is_more_open') is not True or c.get('units') != 'm':
        raise ValueError('Expected meters and increasing opening direction')
    if not isinstance(c.get('device_id'), str) or not c['device_id'].strip():
        raise ValueError('Missing target gripper device identity')
    low = finite(c.get('min_width_m'), 'minimum')
    high = finite(c.get('max_width_m'), 'maximum')
    driver = finite(c.get('installed_driver_max_width_m'), 'driver maximum')
    if low != 0 or not 0 < high <= 0.12 or abs(driver - .085) > 1e-9:
        raise ValueError('This release supports the existing 0.085m Robotiq driver mapping only')
    if c.get('minimum_source') not in ('user_confirmed', 'measured'):
        raise ValueError('Minimum requires an explicit evidence source')
    digest = c.get('measurement_evidence_sha256', '')
    if not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest):
        raise ValueError('Missing measurement evidence SHA256')
    points = c.get('paired_measurements')
    if not isinstance(points, list) or len(points) < 2:
        raise ValueError('At least two paired measurements are required')
    pairs = []
    for p in points:
        if not isinstance(p, dict) or p.get('source_sha256') != digest:
            raise ValueError('Every measurement must refer to the verified evidence file')
        actual = finite(p.get('actual_width_m'), 'actual width')
        native = finite(p.get('native_width_m'), 'native width')
        if not low <= actual <= high or not 0 <= native <= driver + 1e-6:
            raise ValueError('Measurement outside physical or driver range')
        pairs.append((actual, native))
    pairs.sort()
    if any(a[0] >= b[0] or a[1] >= b[1] for a, b in zip(pairs, pairs[1:])):
        raise ValueError('Measurements must be distinct and increasing in both domains')
    if abs(pairs[-1][0] - high) > 1e-9:
        raise ValueError('Largest physical opening must be a measured point')
    return c


def validate_evidence(calibration, path):
    validate(calibration)
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != calibration['measurement_evidence_sha256']:
        raise ValueError('Aperture evidence file hash mismatch')
    e = json.loads(raw)
    for k in ('device_id', 'units', 'min_width_m', 'max_width_m', 'minimum_source',
              'installed_driver_max_width_m'):
        if e.get(k) != calibration[k]:
            raise ValueError('Aperture evidence differs: ' + k)
    if not isinstance(e.get('measured_at'), str) or not e['measured_at'].strip():
        raise ValueError('Missing measurement date')
    if not isinstance(e.get('instrument'), str) or not e['instrument'].strip():
        raise ValueError('Missing measurement instrument/source')
    expected = [{k: p[k] for k in ('actual_width_m', 'native_width_m')}
                for p in calibration['paired_measurements']]
    if e.get('paired_measurements') != expected:
        raise ValueError('Aperture evidence point values differ')


def from_evidence(path):
    raw = path.read_bytes()
    e = json.loads(raw)
    digest = hashlib.sha256(raw).hexdigest()
    c = {k: e[k] for k in ('device_id', 'units', 'min_width_m', 'max_width_m',
                           'minimum_source', 'installed_driver_max_width_m')}
    c.update(verification_status='measured_points_v1', aperture_verified=False,
             larger_is_more_open=True, full_range_accuracy='not_validated',
             measurement_evidence_sha256=digest,
             width_source='native encoder width in m; site-specific measured pairs; no fitted mapping',
             paired_measurements=[dict(p, source_sha256=digest) for p in e['paired_measurements']])
    validate_evidence(c, path)
    return c
