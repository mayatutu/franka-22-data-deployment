import os
import copy
import importlib.util
from pathlib import Path
import unittest

MODULE = Path(os.environ['FRANKA22_TEST_PAYLOAD']) / 'client/src/colosseum_client/franka_continuous.py'
spec = importlib.util.spec_from_file_location('franka_continuous', MODULE)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def fixture(space='joint_position', duration=500_000_000):
    clock = 'test-clock'
    start = 100_000_000
    targets = [[0.1] * m.ACTION_DIMENSIONS[space], [0.2] * m.ACTION_DIMENSIONS[space]]
    policies = [dict(source_id=i, clock_id=clock, received_ns=t-2_000_000,
        native_outputs={'native.output': target}, model_identity='fixture-model', targets=[target])
        for i, (t, target) in enumerate(zip((start, 300_000_000), targets))]
    commands = [dict(source_id=i, execution_id=i, clock_id=clock, action_space=space,
        command=target, send_started_ns=t-1_000_000, returned_ns=t, result='returned')
        for i, (t, target) in enumerate(zip((start, 300_000_000), targets))]
    executions = [dict(source_id=i, clock_id=clock, result='succeeded', event_ns=t,
        completed_ns=t, send_started_ns=t-1_000_000, sent=True, command_ids=[i],
        policy_source_id=i, chunk_index=0, action_space=space, policy_action=target)
        for i, (t, target) in enumerate(zip((start, 300_000_000), targets))]
    states = [dict(source_id=i, clock_id=clock, received_ns=t, sampled_ns=t, valid=True,
        component_sources={'robot': i, 'gripper': i//4}, joint_position_rad=[i/10000]*7,
        gripper_width_m=.03) for i,t in enumerate(range(0,duration+1,10_000_000))]
    frames = {c: [dict(source_id=i, clock_id=clock, received_ns=t+1_000_000,
        captured_ns=t, size=[640,480], valid=True)
        for i,t in enumerate(range(0,duration+1,33_333_333))] for c in m.CAMERAS}
    return dict(states=states, frames=frames, executions=executions, commands=commands,
        policies=policies,end_ns=duration,action_space=space,clock_id=clock)


class AlignmentTests(unittest.TestCase):
    def test_transient_camera_age_is_reported_without_dropping_grid(self):
        data = fixture()
        for f in data['frames']['left_image']:
            if f['captured_ns'] >= 100_000_000:
                f['received_ns'] += 110_000_000
        result = m.align(**data, fps=30)
        self.assertEqual(len(result['rows']), 13)
        self.assertGreater(result['quality']['image_over_100ms_count'], 0)
        self.assertLessEqual(result['quality']['image_max_age_ns'], 200_000_000)
        for row in result['rows']:
            self.assertLessEqual(row['image_sources']['left_image']['received_ns'], row['grid_ns'])

    def test_camera_age_200ms_boundary(self):
        data = fixture()
        for cam in data['frames']:
            data['frames'][cam] = data['frames'][cam][:10]
            data['frames'][cam][-1]['captured_ns'] = 300_000_000
        m.align(**data, fps=30)
        data['frames']['left_image'][-1]['captured_ns'] -= 1
        with self.assertRaisesRegex(ValueError, 'older than 200ms'):
            m.align(**data, fps=30)

    def test_all_franka_spaces_and_no_resend(self):
        for space,dim in m.ACTION_DIMENSIONS.items():
            with self.subTest(space=space):
                data=fixture(space); before=copy.deepcopy(data); result=m.align(**data)
                self.assertEqual(data,before)
                rows=result['rows']; self.assertEqual(len(rows),41)
                self.assertEqual([r['grid_ns'] for r in rows],list(range(100_000_000,500_000_001,10_000_000)))
                self.assertEqual(rows[19]['action'],[.1]*dim)
                self.assertEqual(rows[20]['action'],[.2]*dim)
                self.assertTrue(rows[19]['action_reused'])
                self.assertFalse(rows[20]['action_reused'])
                self.assertNotEqual(rows[1]['joint_position_rad'],rows[0]['joint_position_rad'])

    def test_long_inference_wait_retains_grid_and_sources(self):
        data=fixture(duration=16_000_000_000)
        rows=m.align(**data)['rows']
        self.assertEqual(len(rows),1591)
        self.assertEqual(rows[-1]['action'],[.2]*8)
        self.assertGreater(rows[-1]['state_source_id'],rows[20]['state_source_id'])

    def test_skipped_finish_is_not_success(self):
        data=fixture(); data['executions'].append(dict(source_id=2,clock_id='test-clock',
            event_ns=400_000_000,result='skipped',completed_ns=None))
        self.assertEqual(m.align(**data)['rows'][-1]['action_source_id'],1)
        data['executions'][-1]['completed_ns']=400_000_000
        with self.assertRaisesRegex(ValueError,'Unsuccessful'): m.align(**data)

    def test_no_successful_action_rejected(self):
        data=fixture(); data['executions']=[dict(source_id=0,clock_id='test-clock',event_ns=0,result='skipped')]
        with self.assertRaisesRegex(ValueError,'No successfully'): m.align(**data)

    def test_future_state_not_used(self):
        data=fixture(); data['states']=data['states'][11:]
        with self.assertRaisesRegex(ValueError,'No causal'): m.align(**data)

    def test_state_age_is_report_only(self):
        data=fixture(); data['states']=data['states'][:1]
        result=m.align(**data)
        self.assertEqual(result['quality']['state_over_20ms_count'],41)
        self.assertEqual(result['rows'][-1]['state_source_id'],0)

    def test_camera_transport_delay_does_not_hide_old_picture(self):
        data=fixture()
        for f in data['frames']['head_image']: f['captured_ns']=0
        with self.assertRaisesRegex(ValueError,'older than 200ms'): m.align(**data)

    def test_unknown_source_and_tampered_target_rejected(self):
        for mutation in ('missing_command','wrong_target','wrong_clock','no_native'):
            with self.subTest(mutation=mutation):
                data=fixture()
                if mutation=='missing_command': data['commands']=[]
                if mutation=='wrong_target': data['executions'][0]['policy_action']=[9]*8
                if mutation=='wrong_clock': data['states'][0]['clock_id']='other'
                if mutation=='no_native': data['policies'][0]['native_outputs']={}
                with self.assertRaises(ValueError): m.align(**data)

    def test_no_future_frame_even_when_capture_is_early(self):
        data=fixture()
        for frames in data['frames'].values():
            for frame in frames: frame['received_ns']+=200_000_000
        with self.assertRaisesRegex(ValueError,'No causal'): m.align(**data)

    def test_duplicate_and_reordered_sources_rejected(self):
        for field in ('source_id','received_ns'):
            data=fixture(); data['states'][2][field]=0
            with self.assertRaises(ValueError): m.align(**data)

    def test_nonfinite_action_rejected(self):
        data=fixture(); data['executions'][0]['policy_action'][0]=float('nan')
        with self.assertRaisesRegex(ValueError,'Nonfinite'): m.align(**data)

    def test_policy_target_distinct_from_limited_command(self):
        data=fixture(); data['commands'][0]['command']=[.05]*8
        self.assertEqual(m.align(**data)['rows'][0]['action'],[.1]*8)

    def test_grid_ends_without_padding(self):
        data=fixture(); data['end_ns']=499_999_999
        self.assertEqual(m.align(**data)['rows'][-1]['grid_ns'],490_000_000)

    def test_item_contract_has_all_22(self):
        self.assertEqual(len(set(m.EXPECTED_ITEMS)),22)
        self.assertIn('A11',m.EXPECTED_ITEMS); self.assertIn('C8',m.EXPECTED_ITEMS)


if __name__=='__main__': unittest.main()


def test_30hz_uses_independent_causal_selection_and_integer_clock():
    data=fixture()
    # A new action arrives after the100Hz tick at130ms but before the30Hz tick.
    t=132_000_000
    data["policies"][1]["received_ns"]=t-2_000_000
    data["commands"][1].update(send_started_ns=t-1_000_000,returned_ns=t)
    data["executions"][1].update(event_ns=t,completed_ns=t,send_started_ns=t-1_000_000)
    slow=m.align(**data,fps=30);fast=m.align(**data)
    assert slow["rows"][1]["grid_ns"]==133_333_333
    assert slow["rows"][1]["action_source_id"]==1
    assert fast["rows"][3]["action_source_id"]==0
    assert [r["grid_ns"] for r in slow["rows"]]==[100_000_000+i*1_000_000_000//30 for i in range(13)]
    assert all(len(r["action"])==8 for r in slow["rows"])


def test_30hz_inclusive_end_at_fractional_nanosecond_boundary():
    data=fixture(duration=133_333_333)
    data["executions"]=data["executions"][:1]
    result=m.align(**data,fps=30)
    assert len(result["rows"])==2
    data["end_ns"]-=1
    assert len(m.align(**data,fps=30)["rows"])==1
