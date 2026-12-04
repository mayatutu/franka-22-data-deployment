"""Bounded admission for closed recordings; manifests remain the durable journal."""
import json
import os
import shutil
from pathlib import Path

MAX_PENDING = 2  # One exporting round plus at most one waiting round.
MIN_FREE_BYTES = 20 * 1024**3


def pending(root):
    result = []
    from submission import submission_finished
    for path in sorted(Path(root).glob('*/manifest.json')):
        doc = json.loads(path.read_text(encoding='utf-8'))
        if doc.get('local_submission') and not submission_finished(doc):
            result.append((path.parent.name, doc))
    return result


def status(root, busy, queued=(), *, free_bytes=None):
    items = pending(root)
    free = shutil.disk_usage(root).free if free_bytes is None else free_bytes
    failure = None
    for eid, doc in items:
        local = doc['local_submission']
        active = busy(eid) or eid in queued
        if local.get('state') == 'failed' or not active:
            failure = {**local, 'state': 'failed', 'evaluation_id': eid, 'busy': active}
            if not active and local.get('state') != 'failed':
                failure['message'] = '导出任务已中断；源文件保留，请重试导出或查看记录。'
            break
    reason = ('有导出失败或中断，请先重试处理' if failure else
              '未完成导出已达到两轮上限，请等待清理完成' if len(items) >= MAX_PENDING else
              '磁盘空闲不足 20 GiB，请等待导出清理或检查空间' if free < MIN_FREE_BYTES else '')
    return dict(enabled=True, pending=len(items), limit=MAX_PENDING, free_bytes=free,
                blocked=bool(reason), reason=reason, failure=failure,
                items=[{'evaluation_id': eid, **doc['local_submission']} for eid, doc in items])


def require_closed(root, eid):
    folder = Path(root) / eid
    doc = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
    runs = doc['assignment']['runs']
    if doc.get('recording_error') or len(runs) != 2 or {r['side'] for r in runs} != {'A', 'B'}:
        raise ValueError('必须先完成 A、B 录制，再排队导出')
    for run in runs:
        rec = json.loads((folder / run['id'] / 'roboeval/recording.json').read_text(encoding='utf-8'))
        if rec.get('complete') is not True:
            raise ValueError('录制源文件尚未关闭：' + run['side'])


def limit_worker():
    """Only called in the dedicated export child, before importing compute libraries."""
    for name in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
        os.environ[name] = '1'
    if os.name == 'posix':
        os.nice(15)
        if hasattr(os, 'sched_getaffinity'):
            available = sorted(os.sched_getaffinity(0))
            os.sched_setaffinity(0, available[-2:])
    elif os.name == 'nt':
        import ctypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        handle = ctypes.c_void_p(kernel.GetCurrentProcess())
        process_mask, system_mask = ctypes.c_size_t(), ctypes.c_size_t()
        if not kernel.GetProcessAffinityMask(handle, ctypes.byref(process_mask), ctypes.byref(system_mask)):
            raise ctypes.WinError(ctypes.get_last_error())
        cpus = [i for i in range(ctypes.sizeof(process_mask)*8) if process_mask.value & (1 << i)]
        if not kernel.SetProcessAffinityMask(handle, ctypes.c_size_t(sum(1 << i for i in cpus[-2:]))):
            raise ctypes.WinError(ctypes.get_last_error())
        if not kernel.SetPriorityClass(handle, 0x4000):  # BELOW_NORMAL_PRIORITY_CLASS
            raise ctypes.WinError(ctypes.get_last_error())
