import os
import json
from pathlib import Path
import shutil
import numpy as np
from PIL import Image
import pyarrow.parquet as pq
import pytest
from test_franka_continuous import fixture
from colosseum_client.franka_continuous_export import FORMAT, load_sources, sha
from colosseum_client.lerobot_export import export_trial
from colosseum_client.roboeval_shared import camera_calibration, structured_b6_labels

ROOT = Path(__file__).resolve().parents[2]

def write(path, value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value),encoding="utf-8")

def jsonl(path, values):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text("".join(json.dumps(v)+"\n" for v in values),encoding="utf-8")

def source(tmp_path, duration=200_000_000, image_size=(640,480)):
    root=tmp_path/"roboeval"
    shutil.copytree(Path(__file__).parent/"fixtures/roboeval",root)
    setup=json.loads((root/"setup.json").read_text())
    data=fixture(duration=duration)
    data["policies"]=data["policies"][:1];data["commands"]=data["commands"][:1];data["executions"]=data["executions"][:1]
    data["executions"][0]["plan_id"]=0
    data["policies"][0]["plan_id"]=0
    for state in data["states"]:
        state.update(joint_velocity_rad_s=[0.]*7,ee_position_m=[0.]*3,ee_quaternion_wxyz=[1.,0.,0.,0.],
            joint_torque_nm=[0.]*7,external_joint_torque_estimate_nm=[0.]*7,gripper_position=[.4],
            gripper_motor_current_a=.01,gripper_motor_current_raw=1,
            diagnostics=dict(robot_diagnostics_valid=True,robot_mode=1,robot_state_error_code=0,
                robot_current_errors=[],robot_last_motion_errors=[]))
    arm=root/"arms"/setup["arm_id"]
    counts={}
    for key,name in [("states","state"),("policies","policy"),("commands","command"),("executions","execution")]:
        jsonl(arm/(name+".jsonl"),data[key]);counts[name]=len(data[key])
    for camera,records in data["frames"].items():
        is_wrist=camera==setup["wrist_camera"]
        parent=arm if is_wrist else root/"shared/cameras"
        name="wrist" if is_wrist else camera
        frames=parent/(name+"_frames");frames.mkdir(parents=True)
        for i,r in enumerate(records):
            r.update(size=list(image_size),frame_index=i,source_sequence=i,timestamp_s=r["captured_ns"]/1e9)
            Image.fromarray(np.full((image_size[1],image_size[0],3),(i*20)%256,np.uint8)).save(frames/("%06d.png"%i))
        jsonl(parent/(name+".jsonl"),records);counts[name]=len(records)
    write(root/"clock.json",dict(clock_id="test-clock",origin_monotonic_s=0))
    write(root/"recording.json",dict(format_version=FORMAT,complete=True,trial_completed=True,counts=counts,end_ns=duration))
    assets={key:root/setup[key] for key in ["camera_calibration","camera_mounts"]}
    write(root/"camera-calibration.json",camera_calibration(setup,assets,image_size))
    write(root/"shared/outcome.json",dict(clock_id="test-clock",score_0_100=50,
        labels=structured_b6_labels({"score_0_100":50},{"drops":"no","damage":"no","spills":"not_applicable"})))
    jsonl(root/"shared/inference.jsonl",[dict(plan_id=0,error=None,clock_id="test-clock",observation_time_s=.08,request_sent_s=.09,action_ready_s=.098)])
    jsonl(root/"shared/operator.jsonl",[dict(event=e,clock_id="test-clock",timestamp_s=i*.1) for i,e in enumerate(["episode_start","episode_end","reset_start","reset_end"])])
    return root

def test_formal_export_preserves_source_and_reads_back(tmp_path):
    root=source(tmp_path)
    before={p.relative_to(root):sha(p) for p in root.rglob("*") if p.is_file()}
    output=export_trial(tmp_path,["head_image","left_image","right_image"],fps=15,
        robot_type="franka",task="offline fixture",metadata={"run_id":"fixture"})
    assert len([p for p in output.rglob("*") if p.is_file()])==9
    table=pq.read_table(output/"data/chunk-000/file-000.parquet")
    assert "observation.capture_timestamp" not in table.column_names
    assert "timestamp" in table.column_names
    assert "observation.capture_timestamp" not in json.loads((output/"meta/info.json").read_text())["features"]
    assert not any("capture_timestamp" in name for name in pq.read_schema(output/"meta/episodes/chunk-000/file-000.parquet").names)
    from colosseum_client.roboeval import validate_upload
    validate_upload(output,"fixture")
    with pytest.raises(ValueError,match="run mismatch"):
        validate_upload(output,"wrong-run")
    assert table.num_rows==4
    assert "roboeval/alignment" not in table.column_names
    assert "observation.joint_velocity" in table.column_names
    assert "observation.gripper_current" in table.column_names
    assert not (tmp_path/"raw_100hz").exists()
    assert json.loads((output/"meta/info.json").read_text())["fps"]==30
    assert before=={p.relative_to(root):sha(p) for p in root.rglob("*") if p.is_file()}
    assert export_trial(tmp_path,["head_image","left_image","right_image"],fps=15,
        robot_type="franka",task="offline fixture",metadata={"run_id":"fixture"})==output

def test_missing_frame_is_rejected(tmp_path):
    root=source(tmp_path)
    next(root.rglob("000000.png")).unlink()
    with pytest.raises(ValueError,match="Missing source PNG"):load_sources(tmp_path)

@pytest.mark.parametrize("file", ["shared/outcome.json","camera-calibration.json"])
def test_missing_content_blocks_export(tmp_path,file):
    root=source(tmp_path)
    write(root/file,{})
    with pytest.raises((ValueError,KeyError)): load_sources(tmp_path)

def test_evaluation_entrypoint_reaches_continuous_export(tmp_path,monkeypatch):
    from types import SimpleNamespace
    from colosseum_client import evaluation as e
    root=source(tmp_path)
    write(tmp_path/"recording-context.json",dict(fps=15,robot_type="franka",test=True,
        action_space="joint_position",execution_enabled=True,roboeval=True))
    monkeypatch.setattr(e.roboeval_shared,"record_outcome",lambda *a:json.loads((root/"shared/outcome.json").read_text()))
    config=SimpleNamespace(cameras={c:c for c in ["head_image","left_image","right_image"]},institution="fixture",scene="fixture",evaluator="fixture")
    task={"instruction":"fixture","cameras":list(config.cameras)}
    result=e.export_evaluation_run(config,{"id":"fixture","task":task},{"result":{},"outcomes":{"A":{}}},
        {"id":"fixture","side":"A"},tmp_path,task,"open")
    assert (tmp_path/"lerobot/meta/info.json").is_file()
    assert json.loads((tmp_path/"lerobot/meta/info.json").read_text())["fps"]==30


@pytest.mark.parametrize("status", [None, {}, {"format_version": "unsupported"}])
def test_new_recording_cannot_fallback_to_ordinary(tmp_path,status):
    write(tmp_path/"recording-context.json", {"recording_format": FORMAT})
    if status is not None:
        write(tmp_path/"roboeval/recording.json",status)
    with pytest.raises(ValueError,match="ordinary fallback forbidden"):
        export_trial(tmp_path,["head_image","left_image","right_image"],fps=15,
            robot_type="franka",task="fixture",metadata={"run_id":"fixture"})
    assert not (tmp_path/"lerobot").exists()


def test_ab_delivery_has_exact_layout_and_no_raw_videos(tmp_path):
    from colosseum_client.franka_continuous_export import package_assignment,validate_export
    import subprocess
    runs=[]
    for side in ("A","B"):
        run=tmp_path/("source-"+side);source(run)
        export_trial(run,["head_image","left_image","right_image"],fps=15,robot_type="franka",
            task="same task",metadata={"run_id":side,"side":side,"assignment_id":"assignment"})
        runs.append(run)
    destination=package_assignment(*runs,tmp_path/"task")
    assert {p.name for p in destination.iterdir()}=={"A","B"}
    assert len([p for p in destination.rglob("*") if p.is_file()])==18
    for side in ("A","B"):
        root=destination/side
        assert {p.name for p in root.iterdir()}=={"lerobot"}
        table=pq.read_table(root/"lerobot/data/chunk-000/file-000.parquet")
        assert table.num_rows==4 and all(len(a)==8 for a in table["action"].to_pylist())
        assert not (root/"raw_100hz").exists()
        for video in (root/"lerobot/videos").rglob("*.mp4"):
            probe=json.loads(subprocess.check_output(["ffprobe","-v","error","-show_entries","stream=avg_frame_rate,nb_frames","-of","json",str(video)]))
            assert probe["streams"][0]["avg_frame_rate"]=="30/1"
            assert int(probe["streams"][0]["nb_frames"])==table.num_rows
        validate_export(root/"lerobot",side)
    with pytest.raises(ValueError,match="already exists"):package_assignment(*runs,destination)
    with pytest.raises(ValueError,match="side/format"):package_assignment(runs[1],runs[0],tmp_path/"swapped")
    (destination/"A/lerobot/data/chunk-000/file-000.parquet").write_bytes(b"tampered")
    with pytest.raises(ValueError,match="checksum"):validate_export(destination/"A/lerobot","A")


def test_legacy_source_can_export30_without_sidecar(tmp_path):
    from colosseum_client.franka_continuous_export import LEGACY_FORMAT,validate_export
    root=source(tmp_path)
    status=json.loads((root/"recording.json").read_text());status["format_version"]=LEGACY_FORMAT
    write(root/"recording.json",status)
    historical=tmp_path/"raw_100hz";historical.mkdir();(historical/"keep.txt").write_text("existing data")
    output=export_trial(tmp_path,["head_image","left_image","right_image"],fps=15,
        robot_type="franka",task="fixture",metadata={"run_id":"fixture"})
    validate_export(output,"fixture")
    assert (historical/"keep.txt").read_text()=="existing data"
    assert {p.name for p in historical.iterdir()}=={"keep.txt"}
    assert "raw_100hz" not in json.loads((output/"meta/colosseum.json").read_text())


def test_failed_publish_leaves_no_partial_delivery(tmp_path,monkeypatch):
    source(tmp_path)
    original=Path.rename
    def fail_training(self,target):
        if self.name=="lerobot":raise OSError("simulated publication failure")
        return original(self,target)
    monkeypatch.setattr(Path,"rename",fail_training)
    with pytest.raises(OSError,match="publication"):
        export_trial(tmp_path,["head_image","left_image","right_image"],fps=15,
            robot_type="franka",task="fixture",metadata={"run_id":"fixture"})
    assert not (tmp_path/"lerobot").exists() and not (tmp_path/"raw_100hz").exists()
    assert (tmp_path/"roboeval/recording.json").exists()


def test_long_wait30_physical_columns_and_complete_evidence(tmp_path):
    from colosseum_client.franka_continuous_export import validate_export, PHYSICAL_FIELDS
    root=source(tmp_path,duration=2_000_000_000)
    setup=json.loads((root/"setup.json").read_text())
    state_path=root/"arms"/setup["arm_id"]/"state.jsonl"
    states=[json.loads(line) for line in state_path.read_text().splitlines()]
    for i,r in enumerate(states):
        r["joint_velocity_rad_s"]=[i*.001]*7
        r["joint_torque_nm"]=[i*.01]*7
        r["external_joint_torque_estimate_nm"]=[i*.002]*7
        r["gripper_motor_current_raw"]=i
        r["gripper_motor_current_a"]=i*.01
    jsonl(state_path,states)
    output=export_trial(tmp_path,["head_image","left_image","right_image"],fps=30,
        robot_type="franka",task="long wait",metadata={"run_id":"long-wait"})
    table=pq.read_table(output/"data/chunk-000/file-000.parquet")
    assert table.num_rows==58
    for i in range(table.num_rows):
        stamp=100_000_000+i*1_000_000_000//30
        state=max((r for r in states if r["received_ns"]<=stamp),key=lambda r:r["received_ns"])
        assert table["action"][i].as_py()==pytest.approx([.1]*8)
        for name,(field,size,unit) in PHYSICAL_FIELDS.items():
            expected=state[field]; expected=expected if isinstance(expected,list) else [expected]
            assert table[name][i].as_py()==pytest.approx(expected)
    ep=pq.read_table(output/"meta/episodes/chunk-000/file-000.parquet")
    assert not {"roboeval/source_files","roboeval/states","roboeval/frames"}.intersection(ep.column_names)
    records=ep["roboeval/actions"][0].as_py()
    raw=json.loads(next(r["evidence_json"] for r in records if r["kind"]=="policy"))
    assert raw["native_outputs"]=={"native.output":[.1]*8}
    validate_export(output,"long-wait")
    # Rehash a tampered action, so rejection must come from semantic checks.
    import pyarrow as pa
    values=table["action"].to_pylist();values[-1]=[.9]*8
    table=table.set_column(table.schema.get_field_index("action"),"action",pa.array(values,type=table.schema.field("action").type))
    data=output/"data/chunk-000/file-000.parquet";pq.write_table(table,data)
    marker=json.loads((output/"meta/colosseum.json").read_text());marker["files"]["data/chunk-000/file-000.parquet"]=sha(data)
    write(output/"meta/colosseum.json",marker)
    with pytest.raises(ValueError):validate_export(output,"long-wait")




def test_calibration_dimension_mismatch_rejected(tmp_path):
    root=source(tmp_path,image_size=(1280,720))
    p=root/"camera-calibration.json";d=json.loads(p.read_text())
    d["cameras"]["head_image"]["recorded_image_size"]=[640,480];write(p,d)
    with pytest.raises(ValueError,match="calibration/image dimensions"):load_sources(tmp_path)


@pytest.mark.parametrize("skip_upload", [False, True])
@pytest.mark.parametrize("initial_state", ["completed", "pending"])
def test_ui_completed_submit_real_export_upload_cleanup_retry(tmp_path, monkeypatch, skip_upload, initial_state):
    import importlib.util
    from types import SimpleNamespace
    from colosseum_client import evaluation as e, lerobot_export as lx
    ui = Path(os.environ['FRANKA22_TEST_PAYLOAD'])/'ui/task_annotations.py'
    spec=importlib.util.spec_from_file_location("ui_task_annotations_regression",ui)
    annotation=importlib.util.module_from_spec(spec);spec.loader.exec_module(annotation)
    folder=tmp_path/"ev_test";run=folder/"run_test";run.mkdir(parents=True)
    root=source(run)
    write(run/"recording-context.json",dict(fps=30,robot_type="franka",test=True,
        action_space="joint_position",execution_enabled=True,roboeval=True))
    cameras=["head_image","left_image","right_image"]
    for camera in cameras:
        (run/camera).mkdir();(run/camera/"000000.png").write_bytes(b"ordinary snapshot")
    assignment=dict(id="ev_test",state=initial_state,track="open",test=True,inference_mode="local",
        task=dict(instruction="fixture",cameras=cameras),runs=[dict(id="run_test",side="A",state="finished")])
    write(folder/"manifest.json",dict(assignment=assignment,result={"preference":"A"},outcomes={"A":{}},task_difficulty=3))
    config=SimpleNamespace(evaluation_dir=str(tmp_path),track="open",robot_type="franka",test=True,
        policy_server_url="offline",recording=True,roboeval_setup="fixture",skip_upload=skip_upload,
        cameras={c:c for c in cameras},institution="fixture",scene="fixture",evaluator="fixture")
    monkeypatch.setattr(e.roboeval_shared,"record_outcome",lambda *a:json.loads((root/"shared/outcome.json").read_text()))
    requests=[]; fail=[True]
    class API(e.EvalAPI):
        def __init__(self,config):self.config=config
        def close(self):pass
        def request(self,method,route,body=None):
            requests.append((method,route))
            if route=="/assignments/ev_test":return assignment
            if method=="POST" and route=="/assignments/ev_test/result":
                assignment["state"]="completed"
                return {"ok":True}
            if route.endswith("/dataset"):
                assert len(body["files"])==9
                return {}
            if "/upload-url?" in route:return {"complete":True}
            if route.endswith("/dataset/complete"):
                if fail[0]:raise RuntimeError("injected remote completion failure")
                return {"complete":True}
            raise AssertionError((method,route))
    monkeypatch.setattr(e,"EvalAPI",API)
    monkeypatch.setattr(e,"input",lambda prompt="": "n", raising=False)
    monkeypatch.setattr(e,"make_robot",lambda *a,**k:pytest.fail("submit must not touch hardware"))
    with annotation.annotate_exports(lx):
        if not skip_upload:
            if initial_state == "completed":
                with pytest.raises(RuntimeError,match="remote completion"):
                    e.run_evaluation(config,resume="ev_test")
            else:
                e.run_evaluation(config,resume="ev_test")
            assert list(root.rglob("*.png"))
            assert not (run/"png-cleanup.json").exists()
        fail[0]=False
        e.run_evaluation(config,resume="ev_test")
        assert not list(root.rglob("*.png"))
        assert all(not list((run/c).glob("*.png")) for c in cameras)
        assert json.loads((run/"png-cleanup.json").read_text())["status"]=="complete"
        assert len([p for p in (run/"lerobot").rglob("*") if p.is_file()])==9
        assert json.loads((run/"lerobot/meta/colosseum.json").read_text())["task_difficulty"]==3
        e.run_evaluation(config,resume="ev_test")  # retry works without PNGs, no result repost
    assert sum(method=="POST" and route.endswith("/result") for method,route in requests) == (initial_state == "pending")
    if skip_upload:
        assert not any(method=="POST" and "/dataset" in route for method,route in requests)
        assert not json.loads((run/"png-cleanup.json").read_text())["upload_confirmed"]
    else:
        assert json.loads((folder/"manifest.json").read_text())["datasets_uploaded"]["run_test"]
    (root/"setup.json").write_text("{}")
    with annotation.annotate_exports(lx):
        with pytest.raises(ValueError,match="Retained source changed"):
            e.run_evaluation(config,resume="ev_test")
