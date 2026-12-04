import asyncio
import time
from types import SimpleNamespace
import pytest
from colosseum_client import roboeval, evaluation
from pathlib import Path
ASSETS=Path(__file__).parent/"fixtures/roboeval/setup.json"


def test_low_space_rejects_trial_before_any_device(tmp_path, monkeypatch):
    monkeypatch.setattr(roboeval.shutil, "disk_usage", lambda p: SimpleNamespace(free=19*1024**3))
    config=SimpleNamespace(robot_type="franka",test=False,recording=True)
    def no_device(*a,**k):pytest.fail("device constructed on low disk")
    with pytest.raises(RuntimeError,match="require 20 GiB"):
        asyncio.run(evaluation.run_trial(config,{}, {},tmp_path,None,robot_factory=no_device))


def test_low_space_writer_fails_and_closes_without_filling_disk(tmp_path, monkeypatch):
    monkeypatch.setattr(roboeval.shutil, "disk_usage", lambda p: SimpleNamespace(free=1*1024**3))
    recorder=roboeval.RoboEvalRecorder(tmp_path,ASSETS,run_id="disk-fixture",task={},model={},control_hz=30,image_size=(512,288))
    try:
        recorder._enqueue("state", {"disk_test": True})
        deadline=time.monotonic()+3
        while recorder._error is None and time.monotonic()<deadline:time.sleep(.01)
        with pytest.raises(RuntimeError,match="disk space insufficient"):
            recorder.check()
    finally:
        recorder.capture("close")
    assert not recorder._worker.is_alive()
    assert all(not worker.is_alive() for worker in recorder._camera_workers)
