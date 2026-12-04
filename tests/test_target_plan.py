import json
from pathlib import Path
import tempfile
import unittest
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import first_install_smoke as smoke
import portable
import run_checks


class TargetPlanTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.target,entries=smoke.fixture(self.root)
        mapping={e['path']:str(self.target/e['path']) for e in entries
                 if e['path'].split('/')[0] in ('client','ui','droid')}
        path=self.root/'map.json';path.write_text(json.dumps({'files':mapping}))
        self.plan=self.root/'plan';portable.prepare(path,self.plan)
    def tearDown(self):self.temp.cleanup()
    def assemble(self,**kwargs):
        args=dict(client_root=self.target/'client',ui_root=self.target/'ui',
                  droid_package=self.target/'droid',plans=[self.plan]);args.update(kwargs)
        return run_checks.assemble(self.root/'runtime',**args)
    def test_complete_plan(self):
        self.assertEqual(self.assemble()['mode'],'target-plan')
    def test_omission_rejected(self):
        path=self.plan/'plan.json';plan=json.loads(path.read_text());plan['rows'].pop()
        path.write_text(json.dumps(plan))
        with self.assertRaisesRegex(ValueError,'Incomplete'):self.assemble()
    def test_drift_rejected(self):
        plan=json.loads((self.plan/'plan.json').read_text())
        path=Path(plan['rows'][0]['target']);path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(b'# target changed\n')
        with self.assertRaisesRegex(ValueError,'Target changed'):self.assemble()
    def test_wrong_root_rejected(self):
        other=self.root/'other';other.mkdir()
        with self.assertRaisesRegex(ValueError,'does not match'):self.assemble(client_root=other)
    def test_target_roots_required(self):
        with self.assertRaisesRegex(ValueError,'requires --client-root'):
            run_checks.assemble(self.root/'runtime',plans=[self.plan])
    def test_public_cli_transaction(self):
        self.assertEqual(smoke.exercise()['status'],'pass')
