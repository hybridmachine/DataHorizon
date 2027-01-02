# SPDX-License-Identifier: GPL-3.0-only
"""Windows: let the programs that a Python worker starts end together with it, as a process group does elsewhere.

The worker puts itself into a job object, and everything that it starts belongs to that job too. Only the worker has a handle of
the job. Windows closes that handle when the worker ends, however it ends, and then stops what is left in the job."""
import ctypes
from ctypes import wintypes

KILL_ON_JOB_CLOSE = 0x2000
BREAKAWAY_OK = 0x0800  # A program can leave the job when it asks for that, as it can leave a process group.
EXTENDED_LIMITS = 9

_job = None


class _BasicLimits(ctypes.Structure):
    _fields_ = [('process_time', ctypes.c_int64), ('job_time', ctypes.c_int64), ('flags', wintypes.DWORD), ('minimum_set', ctypes.c_size_t),
                ('maximum_set', ctypes.c_size_t), ('processes', wintypes.DWORD), ('affinity', ctypes.c_size_t), ('priority', wintypes.DWORD),
                ('scheduling', wintypes.DWORD)]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [('basic', _BasicLimits), ('io', ctypes.c_uint64 * 6), ('process_memory', ctypes.c_size_t), ('job_memory', ctypes.c_size_t),
                ('peak_process_memory', ctypes.c_size_t), ('peak_job_memory', ctypes.c_size_t)]


def _kernel():
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateJobObjectW.argtypes, kernel.CreateJobObjectW.restype = [ctypes.c_void_p, wintypes.LPCWSTR], wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.SetInformationJobObject.restype = wintypes.BOOL
    kernel.AssignProcessToJobObject.argtypes, kernel.AssignProcessToJobObject.restype = [wintypes.HANDLE, wintypes.HANDLE], wintypes.BOOL
    kernel.GetCurrentProcess.argtypes, kernel.GetCurrentProcess.restype = [], wintypes.HANDLE
    kernel.CloseHandle.argtypes, kernel.CloseHandle.restype = [wintypes.HANDLE], wintypes.BOOL
    return kernel


def _limit(kernel, job, flags):
    limits = _ExtendedLimits()
    limits.basic.flags = flags
    return kernel.SetInformationJobObject(job, EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits))


def enter():
    """Put this process into a job of its own. If Windows refuses, the worker runs as before and only its programs are not stopped."""
    global _job
    kernel = _kernel()
    job = kernel.CreateJobObjectW(None, None)  # Programs do not inherit the handle.
    if not job:
        return
    if _limit(kernel, job, KILL_ON_JOB_CLOSE | BREAKAWAY_OK) and kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess()):
        _job = job
    else:
        kernel.CloseHandle(job)


def stop_programs_at_exit(stop):
    """Say whether the programs end with this process. They do after ``enter``."""
    if _job is not None:
        _limit(_kernel(), _job, (KILL_ON_JOB_CLOSE if stop else 0) | BREAKAWAY_OK)
