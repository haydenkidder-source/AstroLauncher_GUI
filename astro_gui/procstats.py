"""Collect resource usage for an AstroServer process tree."""

from __future__ import annotations

import time
from dataclasses import dataclass
from threading import Lock
from typing import Dict, Optional, Tuple

try:
    import psutil
except ImportError:
    psutil = None


@dataclass(frozen=True)
class ProcessStats:
    """Totals across sampled processes and uptime for the root and server."""

    cpu_percent: float
    rss_mb: float
    num_threads: int
    pids: Tuple[int, ...]
    uptime_s: float
    server_uptime_s: Optional[float] = None


def uptime_metric(seconds_in_game: Optional[int], stats: Optional[ProcessStats],
                  launcher_running: bool) -> Tuple[str, str]:
    """Return the Overview value and its session label."""
    subtitle = "Server session"
    if seconds_in_game is None:
        if stats is None:
            return "-", subtitle if launcher_running else "Server stopped"
        if stats.server_uptime_s is None:
            seconds_in_game = int(stats.uptime_s)
            subtitle = "Launcher session"
        else:
            seconds_in_game = int(stats.server_uptime_s)
    hours, remainder = divmod(seconds_in_game, 3600)
    return f"{hours}h {remainder // 60:02d}m", subtitle


def _process_name(process: psutil.Process) -> str:
    try:
        return process.name().lower()
    except (psutil.Error, OSError):
        return ""


class ProcessTreeSampler:
    """Keep psutil process instances so consecutive samples measure CPU use."""

    def __init__(self) -> None:
        self._processes: Dict[int, psutil.Process] = {}
        self._lock = Lock()

    def sample(self, root_pid: int, *,
               launcher_executable: Optional[str] = None) -> Optional[ProcessStats]:
        """Sample the root and readable descendants, or return None."""
        if psutil is None or type(root_pid) is not int or root_pid <= 0:
            return None
        with self._lock:
            return self._sample(root_pid, launcher_executable)

    def _sample(self, root_pid: int, launcher_executable: Optional[str]) -> Optional[ProcessStats]:
        previous = self._processes
        self._processes = {}
        try:
            root = psutil.Process(root_pid)
            if launcher_executable is not None:
                # On Windows QProcess owns the signal relay, which starts the launcher.
                name = launcher_executable.lower()
                root = next((child for child in root.children(recursive=True)
                             if _process_name(child) == name), None)
                if root is None:
                    return None
            started_at = root.create_time()
            processes = [root, *root.children(recursive=True)]
        except (psutil.Error, OSError, OverflowError):
            return None

        cpu_percent = 0.0
        rss = 0
        num_threads = 0
        server_started_at = None
        for candidate in processes:
            cached = previous.get(candidate.pid)
            process = cached if cached == candidate else candidate
            try:
                if not process.is_running():
                    if candidate is root:
                        return None
                    continue
                with process.oneshot():
                    process_rss = process.memory_info().rss
                    threads = process.num_threads()
                    cpu = process.cpu_percent(interval=None)
            except (psutil.Error, OSError):
                if candidate is root:
                    return None
                continue
            self._processes[process.pid] = process
            cpu_percent += cpu
            rss += process_rss
            num_threads += threads
            # Match only within this launcher tree and prefer AstroServer.exe.
            name = _process_name(process)
            if name.startswith("astroserver") and (
                server_started_at is None or name == "astroserver.exe"
            ):
                try:
                    server_started_at = process.create_time()
                except (psutil.Error, OSError):
                    pass

        now = time.time()
        return ProcessStats(
            cpu_percent=cpu_percent,
            rss_mb=rss / (1024 * 1024),
            num_threads=num_threads,
            pids=tuple(sorted(self._processes)),
            uptime_s=max(0.0, now - started_at),
            server_uptime_s=(max(0.0, now - server_started_at)
                             if server_started_at is not None else None),
        )


_sampler = ProcessTreeSampler()


def sample_process_tree(root_pid: int) -> Optional[ProcessStats]:
    """Sample a process tree, reusing CPU baselines from the previous call."""
    return _sampler.sample(root_pid)


def find_server_process() -> Optional[int]:
    """Return an AstroServer executable's PID, preferring AstroServer.exe."""
    if psutil is None:
        return None
    fallback = None
    try:
        for process in psutil.process_iter(["name"]):
            name = (process.info["name"] or "").lower()
            if name == "astroserver.exe":
                return process.pid
            if fallback is None and name.startswith("astroserver") and name.endswith(".exe"):
                fallback = process.pid
    except (psutil.Error, OSError):
        pass
    return fallback
