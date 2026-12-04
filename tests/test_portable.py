import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import portable as p
import calibration as c


class CalibrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)/'evidence.json'
        self.evidence = dict(device_id='test-new-device', units='m', measured_at='2026-12-04',
            instrument='test caliper fixture', min_width_m=0, max_width_m=.0842,
            minimum_source='user_confirmed', installed_driver_max_width_m=.085,
            paired_measurements=[dict(actual_width_m=.0411,native_width_m=.0415),
                                 dict(actual_width_m=.0842,native_width_m=.085)])
        self.path.write_text(json.dumps(self.evidence))
    def tearDown(self): self.tmp.cleanup()
    def test_new_device_values(self):
        result = c.from_evidence(self.path)
        self.assertEqual(result['max_width_m'],.0842)
        self.assertFalse(result['aperture_verified'])
        c.validate_evidence(result,self.path)
    def test_file_tamper(self):
        result = c.from_evidence(self.path)
        self.path.write_text(self.path.read_text()+' ')
        with self.assertRaisesRegex(ValueError,'hash'): c.validate_evidence(result,self.path)
    def test_invalid_values(self):
        original = c.from_evidence(self.path)
        for key,value in [('units','mm'),('larger_is_more_open',False),('aperture_verified',True),
                          ('device_id',''),('max_width_m',float('nan')),('installed_driver_max_width_m',.14),
                          ('min_width_m',-.01),('full_range_accuracy','verified')]:
            with self.subTest(key=key):
                v=copy.deepcopy(original);v[key]=value
                with self.assertRaises(ValueError): c.validate(v)
    def test_bad_pairs(self):
        original=c.from_evidence(self.path)
        for points in [[],original['paired_measurements'][:1],
                       [original['paired_measurements'][0]]*2,
                       [dict(original['paired_measurements'][0],native_width_m=.086),original['paired_measurements'][1]],
                       [dict(original['paired_measurements'][0],source_sha256='a'*64),original['paired_measurements'][1]]]:
            with self.subTest(points=points):
                v=copy.deepcopy(original);v['paired_measurements']=points
                with self.assertRaises(ValueError):c.validate(v)
    def test_evidence_identity_not_just_hash(self):
        v=c.from_evidence(self.path);v['device_id']='other'
        with self.assertRaisesRegex(ValueError,'differs'):c.validate_evidence(v,self.path)


class TransactionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.pkg=self.root/'package';self.pkg.mkdir()
        self.patch=mock.patch.object(p,'ROOT',self.pkg);self.patch.start()
        self.target=self.root/'target';self.target.mkdir()
        self.plan=self.root/'plan'
        self.rows=[];self.mapping={}
        self.add('client/demo.py',b'a=1\n',b'a=2\n')
        self.add('client/new.py',None,b'new=True\n')
        self.finish()
    def tearDown(self):self.patch.stop();self.tmp.cleanup()
    def add(self,name,before,after):
        target=self.target/name
        if before is not None:
            target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(before)
            base=self.pkg/'base'/name;base.parent.mkdir(parents=True,exist_ok=True);base.write_bytes(before)
        payload=self.pkg/'payload'/name;payload.parent.mkdir(parents=True,exist_ok=True);payload.write_bytes(after)
        self.rows.append(dict(path=name,base_sha256=p.digest(before) if before is not None else None,
            base_available=before is not None,sha256=p.digest(after)))
        self.mapping[name]=str(target)
    def finish(self):
        (self.pkg/'manifest.json').write_text(json.dumps(dict(release_id='fixture',files=self.rows)))
        self.map=self.root/'map.json';self.map.write_text(json.dumps(dict(files=self.mapping)))
    def prepare(self):return p.prepare(self.map,self.plan)
    def test_install_idempotent_rollback_preserves_new_file(self):
        r=self.prepare();p.install(self.plan,r['review_sha256'])
        self.assertEqual((self.target/'client/demo.py').read_bytes(),b'a=2\n')
        self.assertEqual(p.install(self.plan,r['review_sha256'])['status'],'already-installed')
        p.rollback(self.plan)
        self.assertEqual((self.target/'client/demo.py').read_bytes(),b'a=1\n')
        self.assertFalse((self.target/'client/new.py').exists())
        self.assertEqual((self.plan/'quarantine/client/new.py').read_bytes(),b'new=True\n')
    def test_target_drift_refused_before_write(self):
        r=self.prepare();(self.target/'client/demo.py').write_bytes(b'a=3\n')
        with self.assertRaisesRegex(ValueError,'changed'):p.install(self.plan,r['review_sha256'])
        self.assertFalse((self.target/'client/new.py').exists())
    def test_tampered_staged_refused(self):
        r=self.prepare();(self.plan/'staged/client/demo.py').write_bytes(b'a=9\n')
        with self.assertRaisesRegex(ValueError,'Staged'):p.install(self.plan,r['review_sha256'])
    def test_wrong_review_digest(self):
        self.prepare()
        with self.assertRaisesRegex(ValueError,'Review'):p.install(self.plan,'0'*64)
    def test_install_failure_restores_all(self):
        r=self.prepare();original=p.atomic
        def failing(path,*args,**kwargs):
            if Path(path)==self.target/'client/new.py':raise OSError('injected disk fault')
            return original(path,*args,**kwargs)
        with mock.patch.object(p,'atomic',side_effect=failing):
            with self.assertRaisesRegex(OSError,'disk fault'):p.install(self.plan,r['review_sha256'])
        self.assertEqual((self.target/'client/demo.py').read_bytes(),b'a=1\n')
        self.assertEqual(p.read_json(self.plan/'receipt.json')['status'],'rolled_back')
    def test_rollback_refuses_concurrent_edit(self):
        r=self.prepare();p.install(self.plan,r['review_sha256'])
        (self.target/'client/demo.py').write_bytes(b'a=100\n')
        with self.assertRaisesRegex(ValueError,'Concurrent'):p.rollback(self.plan)
        self.assertTrue((self.target/'client/new.py').exists())
    def test_backup_corruption_refused(self):
        r=self.prepare();p.install(self.plan,r['review_sha256'])
        (self.plan/'backup/client/demo.py').write_bytes(b'broken')
        with self.assertRaisesRegex(ValueError,'Backup'):p.rollback(self.plan)
    def test_three_way_preserves_target_customization(self):
        before=b'a=1\n'+b'\n'*15+b'custom=1\n'
        self.rows=[];self.mapping={};self.add('client/merge.py',before,b'a=2\n'+b'\n'*15+b'custom=1\n');self.finish()
        (self.target/'client/merge.py').write_bytes(b'a=1\n'+b'\n'*15+b'custom=7\n')
        r=self.prepare();self.assertFalse(r['conflicts'])
        p.install(self.plan,r['review_sha256'])
        self.assertIn(b'custom=7', (self.target/'client/merge.py').read_bytes())
        self.assertIn(b'a=2', (self.target/'client/merge.py').read_bytes())
    def test_conflict_requires_explicit_resolution(self):
        (self.target/'client/demo.py').write_bytes(b'a=3\n')
        r=self.prepare();self.assertIn('client/demo.py',r['conflicts'])
        with self.assertRaisesRegex(ValueError,'conflicts'):p.install(self.plan,r['review_sha256'])
        reviewed=self.root/'resolved.py';reviewed.write_bytes(b'a=4\n')
        r=p.resolve(self.plan,'client/demo.py',reviewed);p.install(self.plan,r['review_sha256'])
        self.assertEqual((self.target/'client/demo.py').read_bytes(),b'a=4\n')
    def test_missing_expected_file_not_silently_created(self):
        (self.target/'client/demo.py').unlink()
        r=self.prepare();self.assertIn('client/demo.py',r['conflicts'])
    def test_new_file_collision(self):
        (self.target/'client/new.py').write_bytes(b'important=True\n')
        r=self.prepare();self.assertIn('client/new.py',r['conflicts'])
    def test_attach_configuration_and_restore(self):
        self.prepare();cfg=self.target/'private/robot.yaml';cfg.parent.mkdir();cfg.write_bytes(b'token: fake\n')
        prepared=self.root/'prepared.yaml';prepared.write_bytes(b'token: fake\nrecording: true\n')
        r=p.attach(self.plan,prepared,cfg);p.install(self.plan,r['review_sha256']);p.rollback(self.plan)
        self.assertEqual(cfg.read_bytes(),b'token: fake\n')
    def test_binary_attachment(self):
        self.prepare();binary=self.root/'binary';binary.write_bytes(b'\x7fELF\xff\x00')
        target=self.target/'binary';target.write_bytes(b'old binary')
        r=p.attach(self.plan,binary,target);p.install(self.plan,r['review_sha256']);p.rollback(self.plan)
        self.assertEqual(target.read_bytes(),b'old binary')
    def test_duplicate_target_refused(self):
        values=list(self.mapping);self.mapping[values[1]]=self.mapping[values[0]];self.finish()
        with self.assertRaisesRegex(ValueError,'Duplicate'):self.prepare()
    def test_symlink_refused(self):
        link=self.root/'linked'
        try:link.symlink_to(self.target,target_is_directory=True)
        except OSError:self.skipTest('OS denies symlink creation')
        self.mapping['client/demo.py']=str(link/'client/demo.py');self.finish()
        with self.assertRaisesRegex(ValueError,'Symlink'):self.prepare()
    def test_exclusive_lock(self):
        r=self.prepare();(self.plan/'.transaction-lock').write_text('fixture')
        with self.assertRaises(FileExistsError):p.install(self.plan,r['review_sha256'])
    def test_recover_interrupted_transaction(self):
        r=self.prepare();p.install(self.plan,r['review_sha256'])
        receipt=p.read_json(self.plan/'receipt.json');receipt['status']='installing';p.save(self.plan/'receipt.json',receipt)
        p.rollback(self.plan)
        self.assertEqual((self.target/'client/demo.py').read_bytes(),b'a=1\n')


if __name__=='__main__':unittest.main()
