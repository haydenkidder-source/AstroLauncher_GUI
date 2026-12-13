"""Windows QProcess child that forwards stdin commands and relays CTRL_BREAK.

QProcess captures this child's pipes. A private console lets it signal only
the launcher's group, and a job keeps the launcher tied to the QProcess lifetime.
If that console/job setup fails, the launcher still starts, as a plain child
(see start_launcher), so a setup problem never aborts Start.
"""

import ctypes
import os
import signal
import subprocess
import sys
import threading
from contextlib import suppress
from ctypes import wintypes


GUI_DISCONNECT_BREAK_DELAY = 45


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


def _private_console_and_job():
    """Give this helper a hidden private console and a kill-on-close job (Windows only)."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetConsoleWindow.restype = wintypes.HWND
    kernel.FreeConsole()
    if not kernel.AllocConsole():
        raise ctypes.WinError(ctypes.get_last_error())
    user = ctypes.WinDLL("user32")
    user.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
    user.ShowWindow(kernel.GetConsoleWindow(), 0)  # SW_HIDE
    job, limits = _make_job(kernel)
    return kernel, job, limits


def _disarm_job(kernel, job, limits):
    """Drop kill-on-close so processes in the job outlive this helper."""
    limits.BasicLimitInformation.LimitFlags = 0
    if kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
        kernel.CloseHandle(job)


def _popen(command):
    return subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=sys.stdout, stderr=sys.stderr, bufsize=0,
        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
    )


def start_launcher(command):
    """Start the launcher; return (child, job) where job is None without console/job setup.

    Any failure of the private console, the job, or its assignment falls back to a plain
    subprocess in its own process group, with the same stdin relay.
    """
    try:
        job = _private_console_and_job()
        return _popen(command), job
    except Exception as exc:  # noqa: BLE001 - setup problems must never abort Start
        print(f"[GUI] helper setup failed: {exc}; starting launcher without a private console/job",
              file=sys.stderr, flush=True)
    return _popen(command), None


def send_break(child):
    """Ask the launcher's process group to stop (CTRL_BREAK); raises OSError if impossible."""
    event = getattr(signal, "CTRL_BREAK_EVENT", None)
    if event is None:
        raise OSError("CTRL_BREAK_EVENT is unavailable on this platform")
    os.kill(child.pid, event)


def _log_relay_message(message):
    with suppress(OSError, ValueError):  # The GUI may also have closed its stderr pipe.
        print(message, file=sys.stderr, flush=True)


def relay_line(line, child_stdin, break_launcher):
    """Forward one GUI command line: "q" becomes a console break, anything else is stdin."""
    if line == b"q\n":
        try:
            break_launcher()
        except OSError as exc:  # e.g. no shared console in the fallback; stdin relay goes on
            _log_relay_message(f"[GUI] Could not send a stop signal to the launcher: {exc}")
    else:
        child_stdin.write(line)


def _stop_after_gui_disconnect(child):
    if child.poll() is not None:
        return

    def break_if_running():
        if child.poll() is None:
            with suppress(OSError):
                send_break(child)

    _log_relay_message("[GUI] Lost the GUI connection; asking the launcher to stop")
    # Keep the deadline independent of the stdin write in case the child stops reading.
    timer = threading.Timer(GUI_DISCONNECT_BREAK_DELAY, break_if_running)
    timer.daemon = True
    timer.start()
    with suppress(OSError, ValueError):
        child.stdin.write(b"stop\n")


def relay_commands(child, commands, *, stop_on_eof=False):
    """Relay GUI commands and optionally request shutdown when the input reaches EOF."""
    stdin_broken = False
    try:
        for line in commands:
            if child.poll() is not None:
                break
            if stdin_broken and line != b"q\n":
                continue
            try:
                relay_line(line, child.stdin, lambda: send_break(child))
            except (OSError, ValueError) as exc:
                stdin_broken = True
                if child.poll() is None:
                    _log_relay_message(f"[GUI] Could not relay launcher input: {exc}")
        else:
            if stop_on_eof:
                _stop_after_gui_disconnect(child)
    except OSError as exc:
        if child.poll() is None:
            _log_relay_message(f"[GUI] Could not relay launcher input: {exc}")
    finally:
        with suppress(OSError, ValueError):
            child.stdin.close()


def _relay_stdin(child):
    try:
        with open(sys.stdin.fileno(), "rb", buffering=0, closefd=False) as commands:
            relay_commands(child, commands, stop_on_eof=True)
    except (AttributeError, OSError, ValueError) as exc:  # no usable stdin (sys.stdin may be None)
        _log_relay_message(f"[GUI] Could not read launcher input: {exc}")
        with suppress(OSError, ValueError):
            child.stdin.close()


def run(command):
    try:
        child, job = start_launcher(command)
    except OSError as exc:
        print(f"[GUI] Could not start the launcher: {exc}", file=sys.stderr, flush=True)
        return 1
    threading.Thread(target=_relay_stdin, args=(child,), daemon=True).start()
    code = child.wait()
    # The job stays armed: when this helper exits (or crashes), Windows closes the job
    # handle and kills any launcher/server processes left behind, so nothing is orphaned.
    # Only a packaged AstroLauncher.exe that exited cleanly may have started a detached
    # updater on purpose; let that one outlive the job.
    if job is not None and code == 0 and getattr(sys, "frozen", False):
        _disarm_job(*job)
    return code


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
