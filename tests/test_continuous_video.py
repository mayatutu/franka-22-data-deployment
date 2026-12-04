import json
from pathlib import Path

import numpy as np
from PIL import Image
import pytest

from colosseum_client.continuous_video import VideoWriter, STORAGE, validate_segments
from colosseum_client.franka_continuous_export import (
    CAMERAS, load_sources, cleanup_verified_png, validate_cleaned_source,
)
from colosseum_client.lerobot_export import export_trial
from test_continuous_export import source, write, jsonl


def video_source(path):
    root = source(path, image_size=(512, 288))
    setup = json.loads((root/'setup.json').read_text())
    for camera in CAMERAS:
        wrist = camera == setup['wrist_camera']
        name = 'wrist' if wrist else camera
        parent = root/'arms'/setup['arm_id'] if wrist else root/'shared/cameras'
        folder = parent/(name+'_frames')
        records = [json.loads(s) for s in (parent/(name+'.jsonl')).read_text().splitlines()]
        writer = VideoWriter(folder, (512, 288), segment_frames=3)
        try:
            for row in records:
                png = folder/('%06d.png' % row['frame_index'])
                with Image.open(png) as im:
                    row.update(writer.write(np.asarray(im)))
                png.unlink()
        finally:
            writer.close()
        jsonl(parent/(name+'.jsonl'), records)
    status = json.loads((root/'recording.json').read_text())
    status['image_storage'] = STORAGE
    write(root/'recording.json', status)
    return root


def test_video_export_nine_files_cleanup_and_retry(tmp_path):
    root = video_source(tmp_path)
    load_sources(tmp_path)
    assert not list(root.rglob('*.png'))
    args = dict(fps=30, robot_type='franka', task='video fixture', metadata={'run_id':'fixture'})
    output = export_trial(tmp_path, list(CAMERAS), **args)
    assert len([p for p in output.rglob('*') if p.is_file()]) == 9
    marker = json.loads((output/'meta/colosseum.json').read_text())
    assert marker['source_image_storage'] == STORAGE
    assert len(marker['source_video_files']) >= 6
    cleanup_verified_png(output)
    assert not list(root.rglob('*.mp4'))
    validate_cleaned_source(output)
    assert export_trial(tmp_path, list(CAMERAS), **args) == output


def test_missing_segment_fails_without_cleanup(tmp_path):
    root = video_source(tmp_path)
    next(root.rglob('*.mp4')).unlink()
    with pytest.raises(ValueError, match='Missing'):
        load_sources(tmp_path)
    assert not (tmp_path/'png-cleanup.json').exists()


def test_encoder_failure_releases_process_and_watchdog(tmp_path):
    writer = VideoWriter(tmp_path, (512, 288))
    writer.write(np.zeros((288,512,3), np.uint8))
    proc = writer.process
    proc.kill()
    proc.wait(timeout=5)
    with pytest.raises((RuntimeError, BrokenPipeError, OSError)):
        writer.close()
    assert not writer.guard.is_alive()
    assert not list(tmp_path.glob('segment-000000.mp4'))


def test_segments_have_exact_counts_and_close_is_idempotent(tmp_path):
    writer = VideoWriter(tmp_path, (64, 48), segment_frames=3)
    records = []
    for i in range(8):
        records.append(dict(size=[64,48], **writer.write(np.full((48,64,3),i*20,np.uint8))))
    writer.close()
    writer.close()
    validate_segments(tmp_path, records)
    assert len(list(tmp_path.glob('*.mp4'))) == 3
    assert not writer.guard.is_alive()


def test_producer_video_and_action_recorder_without_png(tmp_path):
    from types import SimpleNamespace
    import time
    from colosseum_client.roboeval import RoboEvalRecorder
    from colosseum_client.recording import TrialRecorder
    ASSETS = Path(__file__).parent/"fixtures/roboeval/setup.json"
    recorder = RoboEvalRecorder(tmp_path, ASSETS, run_id='video-producer', task={}, model={},
                               control_hz=30, video_storage=True)
    ordinary = TrialRecorder(tmp_path, list(CAMERAS), store_images=False)
    pixels = np.zeros((720,1280,3), np.uint8)
    try:
        for i in range(10):
            for role in recorder.camera_paths:
                recorder.accept_camera(role, pixels, {'driver_time':time.monotonic(), 'sequence':i})
            ordinary.add(SimpleNamespace(images={c:pixels for c in CAMERAS}, joints=np.zeros(7),
                         gripper=np.zeros(1),cartesian_position=np.zeros(6)), np.ones(8))
            time.sleep(.034)
        recorder.trial_completed = True
    finally:
        try:
            recorder.close()
        finally:
            ordinary.close()
    assert not list(tmp_path.rglob('*.png'))
    status = json.loads((recorder.path/'recording.json').read_text())
    assert status['complete'] and status['image_storage'] == STORAGE
    for role, parent in recorder.camera_paths.items():
        records = [json.loads(line) for line in (parent/(role+'.jsonl')).read_text().splitlines()]
        assert len(records) == 10
        validate_segments(parent/(role+'_frames'), records)


def test_preview_before_and_after_source_cleanup(tmp_path):
    from colosseum_client.continuous_video import preview_video
    video_source(tmp_path)
    preview = tmp_path/'preview/head.mp4'
    assert preview_video(tmp_path, 'head_image', preview) == preview
    output = export_trial(tmp_path,list(CAMERAS),fps=30,robot_type='franka',task='preview',metadata={'run_id':'fixture'})
    cleanup_verified_png(output)
    preview.unlink()
    assert preview_video(tmp_path, 'head_image', preview) == preview
    assert preview.stat().st_size > 0


def test_partial_video_cleanup_keeps_retry_possible(tmp_path, monkeypatch):
    video_source(tmp_path)
    output = export_trial(tmp_path,list(CAMERAS),fps=30,robot_type='franka',task='cleanup',metadata={'run_id':'fixture'})
    original = Path.unlink
    removed = []
    def fail_second(path, *a, **kw):
        if path.suffix == '.mp4' and 'roboeval' in path.parts:
            if removed:
                raise PermissionError('injected source cleanup failure')
            removed.append(path)
        return original(path,*a,**kw)
    with monkeypatch.context() as patch:
        patch.setattr(Path,'unlink',fail_second)
        with pytest.raises(PermissionError):
            cleanup_verified_png(output)
    receipt = json.loads((tmp_path/'png-cleanup.json').read_text())
    assert receipt['status'] == 'deleting'
    cleanup_verified_png(output)
    validate_cleaned_source(output)
    assert not list((tmp_path/'roboeval').rglob('*.mp4'))


def test_corrupt_source_segment_is_rejected(tmp_path):
    root = video_source(tmp_path)
    video = next(root.rglob('*.mp4'))
    video.write_bytes(video.read_bytes()[:100])
    import subprocess
    with pytest.raises((ValueError, subprocess.CalledProcessError)):
        load_sources(tmp_path)
    assert not (tmp_path/'png-cleanup.json').exists()


def test_video_writer_disk_failure_does_not_complete(tmp_path, monkeypatch):
    import time
    from colosseum_client.roboeval import RoboEvalRecorder
    ASSETS = Path(__file__).parent/"fixtures/roboeval/setup.json"
    def disk_full(*a):
        raise OSError('injected disk full')
    monkeypatch.setattr(VideoWriter,'write',disk_full)
    recorder = RoboEvalRecorder(tmp_path,ASSETS,run_id='disk-failure',task={},model={},control_hz=30,video_storage=True)
    recorder.accept_wrist(np.zeros((720,1280,3),np.uint8),{'driver_time':time.monotonic(),'sequence':0})
    with pytest.raises(RuntimeError,match='disk full'):
        recorder.close()
    assert not json.loads((recorder.path/'recording.json').read_text())['complete']
    assert all(not thread.is_alive() for thread in recorder._camera_workers)


def test_repeated_video_writer_start_stop_releases_resources(tmp_path):
    import psutil
    import os
    import threading
    process = psutil.Process()
    def handles():
        return process.num_handles() if os.name == 'nt' else process.num_fds()
    counts = []
    for i in range(20):
        writer = VideoWriter(tmp_path/str(i),(64,48))
        for _ in range(3):
            writer.write(np.zeros((48,64,3),np.uint8))
        writer.close()
        counts.append(handles())
    assert counts[-1] <= counts[0]+2
    assert not any(t.name == 'video-pipe-watchdog' for t in threading.enumerate())


def test_native_bgr_resize_preserves_color_and_full_field(tmp_path):
    from colosseum_client.continuous_video import decode_frames
    image = np.zeros((720,1280,3),np.uint8)
    # Distinct edge quadrants detect BGR/RGB reversal, cropping, and flipping.
    image[:360,:640] = [0,0,255]
    image[:360,640:] = [0,255,0]
    image[360:,:640] = [255,0,0]
    image[360:,640:] = [255,255,255]
    writer = VideoWriter(tmp_path,(512,288),input_size=(1280,720),pixel_format='bgr24')
    row = dict(size=[512,288],**writer.write(image))
    writer.close()
    frames = decode_frames(tmp_path,[row])
    try:
        result = next(frames)
        assert result.shape == (288,512,3)
        for y,x,color in [(5,5,[255,0,0]),(5,506,[0,255,0]),(282,5,[0,0,255]),(282,506,[255,255,255])]:
            assert np.max(np.abs(result[y,x].astype(int)-color)) <= 5
    finally:
        frames.close()


def test_cleanup_rejects_nonvideo_manifest_target(tmp_path):
    from colosseum_client.franka_continuous_export import source_video_manifest
    with pytest.raises(ValueError,match='Unsafe'):
        source_video_manifest(dict(source_image_storage=STORAGE,
            source_hashes={'setup.json':'x'},source_video_files=['setup.json']))


def test_stalled_encoder_pipe_is_killed_and_reaped(tmp_path, monkeypatch):
    import subprocess
    import sys
    import time
    original = subprocess.Popen
    def stalled(*args, **kwargs):
        return original([sys.executable,'-S','-c','import time; time.sleep(60)'], **kwargs)
    monkeypatch.setattr(subprocess, 'Popen', stalled)
    writer = VideoWriter(tmp_path,(512,288),timeout=.3)
    started = time.monotonic()
    try:
        with pytest.raises((BrokenPipeError,OSError,RuntimeError)):
            writer.write(np.zeros((288,512,3),np.uint8))
        process = writer.process
    finally:
        with pytest.raises((BrokenPipeError,OSError,RuntimeError)):
            writer.close()
    assert time.monotonic()-started < 5
    assert writer.expired and process.poll() is not None
    assert not writer.guard.is_alive()


def test_full_camera_queue_invalidates_capture_without_silent_drop(tmp_path, monkeypatch):
    import threading
    import time
    from colosseum_client.roboeval import RoboEvalRecorder
    ASSETS = Path(__file__).parent/"fixtures/roboeval/setup.json"
    entered, release = threading.Event(), threading.Event()
    def blocked(writer, pixels):
        entered.set()
        assert release.wait(5)
        return dict(video_file='segment-000000.mp4',video_frame_index=0)
    monkeypatch.setattr(VideoWriter,'write',blocked)
    recorder = RoboEvalRecorder(tmp_path,ASSETS,run_id='queue-fault',task={},model={},control_hz=30,
                               video_storage=True,queue_size=3)
    pixels = np.zeros((720,1280,3),np.uint8)
    try:
        recorder.accept_wrist(pixels,{'driver_time':time.monotonic(),'sequence':0})
        assert entered.wait(3)
        recorder.accept_wrist(pixels,{'driver_time':time.monotonic(),'sequence':1})
        recorder.accept_wrist(pixels,{'driver_time':time.monotonic(),'sequence':2})
        with pytest.raises(RuntimeError,match='queue full'):
            recorder.check()
    finally:
        release.set()
        with pytest.raises(RuntimeError,match='queue full'):
            recorder.close()
    assert not json.loads((recorder.path/'recording.json').read_text())['complete']
    assert all(not worker.is_alive() for worker in recorder._camera_workers)


def test_encoders_ready_before_any_camera_sample(tmp_path):
    from colosseum_client.roboeval import RoboEvalRecorder
    ASSETS = Path(__file__).parent/"fixtures/roboeval/setup.json"
    recorder = RoboEvalRecorder(tmp_path,ASSETS,run_id='prepared',task={},model={},control_hz=30,video_storage=True)
    writers = list(recorder._video_writers.values())
    try:
        assert len(writers) == 3
        assert all(w.process is not None and w.process.poll() is None for w in writers)
        assert all(q.empty() for q in recorder._camera_queues.values())
        assert all(recorder.counts[k] == 0 for k in recorder.camera_paths)
    finally:
        recorder.close()
    assert all(w.process is None and not w.guard.is_alive() for w in writers)


def test_partial_encoder_preparation_failure_releases_all_resources(tmp_path,monkeypatch):
    from colosseum_client.roboeval import RoboEvalRecorder
    ASSETS = Path(__file__).parent/"fixtures/roboeval/setup.json"
    original = VideoWriter.start
    writers = []
    def fail_second(writer):
        writers.append(writer)
        if len(writers) == 2:
            raise OSError('injected encoder preparation failure')
        original(writer)
    monkeypatch.setattr(VideoWriter,'start',fail_second)
    with pytest.raises(OSError,match='preparation failure'):
        RoboEvalRecorder(tmp_path,ASSETS,run_id='failed-prepare',task={},model={},control_hz=30,video_storage=True)
    assert len(writers) == 2
    assert all(w.process is None and not w.guard.is_alive() for w in writers)


def test_shifted_frame_identity_is_rejected(tmp_path):
    root = video_source(tmp_path)
    setup = json.loads((root/'setup.json').read_text())
    path = root/'arms'/setup['arm_id']/'wrist.jsonl'
    rows = [json.loads(s) for s in path.read_text().splitlines()]
    for row in rows:
        row['source_id'] += 1
    jsonl(path,rows)
    with pytest.raises(ValueError,match='Source ID/frame index mismatch'):
        load_sources(tmp_path)


def test_training_pixels_use_received_frame_not_future_capture(tmp_path):
    import subprocess
    video_source(tmp_path)
    output = export_trial(tmp_path,list(CAMERAS),fps=30,robot_type='franka',task='causal pixels',metadata={'run_id':'fixture'})
    # Grid starts at100ms. Source frame3 was captured just before100ms but only
    # received at101ms. First training row must use frame2, followed by3/4/5.
    for camera in CAMERAS:
        video = output/'videos'/('observation.images.'+camera)/'chunk-000/file-000.mp4'
        raw = subprocess.check_output(['ffmpeg','-nostdin','-v','error','-i',str(video),
            '-map','0:v:0','-vsync','0','-f','rawvideo','-pix_fmt','rgb24','pipe:1'])
        pixels = np.frombuffer(raw,np.uint8).reshape(4,288,512,3)
        assert np.all(np.abs(pixels[:,144,256,:].astype(int)-np.array([40,60,80,100])[:,None]) <= 3)
