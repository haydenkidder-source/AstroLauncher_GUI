"""Windows QProcess child that forwards stdin commands and relays CTRL_BREAK.

QProcess captures this child's pipes. A private console lets it signal only
the launcher's group, and a job keeps the launcher tied to the QProcess lifetime.
"""

import ctypes
import os
import signal
import subprocess
import sys
import threading
from ctypes import wintypes


def _make_job(kernel):
    class BasicLimits(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", BasicLimits),
            ("IoInfo", ctypes.c_ulonglong * 6),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = (
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
    )
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)

    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    limits = ExtendedLimits()
    limits.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not (
        kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
        and kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess())
    ):
        error = ctypes.get_last_error()
        kernel.CloseHandle(job)
        raise ctypes.WinError(error)
    return job, limits


def run(command):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetConsoleWindow.restype = wintypes.HWND
    kernel.FreeConsole()
    if not kernel.AllocConsole():
        raise ctypes.WinError(ctypes.get_last_error())
    user = ctypes.WinDLL("user32")
    user.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
    user.ShowWindow(kernel.GetConsoleWindow(), 0)  # SW_HIDE
    job, limits = _make_job(kernel)
    child = subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=sys.stdout, stderr=sys.stderr,
        bufsize=0,
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
    )

    def relay_input():
        try:
            with open(sys.stdin.fileno(), "rb", buffering=0, closefd=False) as commands:
                for command_line in commands:
                    if child.poll() is not None:
                        break
                    if command_line == b"q\n":
                        os.kill(child.pid, signal.CTRL_BREAK_EVENT)
                    else:
                        child.stdin.write(command_line)
        except OSError as exc:
            if child.poll() is None:
                print(f"[GUI] Could not relay launcher input: {exc}", file=sys.stderr, flush=True)
        finally:
            child.stdin.close()

    threading.Thread(target=relay_input, daemon=True).start()
    code = child.wait()
    # A normal launcher exit can intentionally leave a detached updater running.
    # The handle retains kill-on-close if QProcess kills this relay before then.
    limits.BasicLimitInformation.LimitFlags = 0
    if kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
        kernel.CloseHandle(job)
    return code


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
