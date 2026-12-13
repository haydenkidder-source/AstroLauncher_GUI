"""Poll the local AstroLauncher web API without authentication."""

import json
import logging
import math
import socket
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener


@dataclass(frozen=True)
class PlayerInfo:
    """A player reported by the dedicated server."""

    guid: str
    name: str
    category: str
    in_game: bool


@dataclass(frozen=True)
class ServerSnapshot:
    """The result of one poll, with None for unavailable metrics."""

    reachable: bool
    error: Optional[str] = None
    launcher_status: str = "unknown"
    rcon_ready: bool = False
    server_version: Optional[str] = None
    has_update: bool = False
    server_name: Optional[str] = None
    owner_name: Optional[str] = None
    public_port: Optional[int] = None
    max_players: Optional[int] = None
    players_in_game: Optional[int] = None
    players_known: Optional[int] = None
    max_framerate: Optional[float] = None
    avg_fps: Optional[float] = None
    seconds_in_game: Optional[int] = None
    save_name: Optional[str] = None
    build: Optional[str] = None
    has_password: Optional[bool] = None
    whitelist_enforced: Optional[bool] = None
    creative_mode: Optional[bool] = None
    players: List[PlayerInfo] = field(default_factory=list)
    fetched_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


class _NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str,
                         headers: Any, newurl: str) -> None:
        return None


def _object(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _string(value: Any) -> Optional[str]:
    return value if isinstance(value, str) else None


def _boolean(value: Any) -> Optional[bool]:
    return value if isinstance(value, bool) else None


def _integer(value: Any) -> Optional[int]:
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if type(value) not in (int, str):
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _number(value: Any) -> Optional[float]:
    if type(value) not in (int, float, str):
        return None
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _public_port(settings: Dict[str, Any], stats: Dict[str, Any]) -> Optional[int]:
    port = _integer(settings.get("Port"))
    if port is not None and 1 <= port <= 65535:
        return port
    server_url = _string(stats.get("serverURL"))
    if not server_url:
        return None
    try:
        return urlsplit(server_url if "://" in server_url else "//" + server_url).port
    except ValueError:
        return None


def _players(value: Any) -> List[PlayerInfo]:
    entries = _object(value).get("playerInfo")
    if not isinstance(entries, list):
        return []
    players = []
    for entry in entries:
        player = _object(entry)
        guid = player.get("playerGuid")
        if type(guid) not in (str, int) or guid == "":
            continue
        players.append(PlayerInfo(
            guid=str(guid),
            name=_string(player.get("playerName")) or "",
            category=_string(player.get("playerCategory")) or "",
            in_game=player.get("inGame") is True,
        ))
    return players


def _parse_snapshot(data: Dict[str, Any]) -> ServerSnapshot:
    stats = _object(data.get("stats"))
    settings = _object(data.get("settings"))
    max_players = _integer(stats.get("maxInGamePlayers"))
    if max_players is None:
        max_players = _integer(settings.get("MaximumPlayerCount"))
    update = data.get("hasUpdate")
    return ServerSnapshot(
        reachable=True,
        launcher_status=_string(data.get("status")) or "unknown",
        rcon_ready=data.get("rready") is True,
        server_version=_string(data.get("server_version")),
        has_update=update is True or bool(_string(update)),
        server_name=_string(stats.get("serverName")) or _string(settings.get("ServerName")),
        owner_name=_string(stats.get("ownerName")) or _string(settings.get("OwnerName")),
        public_port=_public_port(settings, stats),
        max_players=max_players,
        players_in_game=_integer(stats.get("playersInGame")),
        players_known=_integer(stats.get("playersKnownToGame")),
        max_framerate=_number(settings.get("MaxServerFramerate")),
        avg_fps=_number(stats.get("averageFPS")),
        seconds_in_game=_integer(stats.get("secondsInGame")),
        save_name=_string(stats.get("saveGameName")),
        build=_string(stats.get("build")),
        has_password=_boolean(stats.get("hasServerPassword")),
        whitelist_enforced=_boolean(stats.get("isEnforcingWhitelist")),
        creative_mode=_boolean(stats.get("creativeMode")),
        players=_players(data.get("players")),
    )


def fetch_snapshot(port: int = 5000, timeout: float = 2.0,
                   scheme: str = "http") -> ServerSnapshot:
    """Fetch /api and report request or decoding failures in the snapshot."""
    try:
        if scheme not in ("http", "https") or not 1 <= port <= 65535:
            return ServerSnapshot(False, "Invalid API address")
        opener = build_opener(ProxyHandler({}), _NoRedirects())
        with opener.open(f"{scheme}://127.0.0.1:{port}/api", timeout=timeout) as response:
            body = response.read()
        try:
            data = json.loads(body)
        except (ValueError, RecursionError):
            return ServerSnapshot(False, "Invalid JSON")
        if not isinstance(data, dict):
            return ServerSnapshot(False, "Expected a JSON object")
        return _parse_snapshot(data)
    except HTTPError as exc:
        exc.close()
        error = f"HTTP {exc.code}"
    except (socket.timeout, TimeoutError, ConnectionRefusedError, URLError) as exc:
        reason = exc.reason if isinstance(exc, URLError) else exc
        if isinstance(reason, (socket.timeout, TimeoutError)):
            error = "Request timed out"
        elif isinstance(reason, ConnectionRefusedError):
            error = "Connection refused"
        else:
            error = "Connection failed"
    except Exception:
        error = "API request failed"
    return ServerSnapshot(False, error)


class Poller:
    """Poll immediately, then wait between callbacks on a worker thread."""

    def __init__(self, callback: Callable[[ServerSnapshot], None], interval: float = 1.0,
                 *, port: int = 5000, timeout: float = 2.0, scheme: str = "http") -> None:
        if not math.isfinite(interval) or interval <= 0:
            raise ValueError("interval must be positive and finite")
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be positive and finite")
        self._callback = callback
        self._interval = interval
        self._port = port
        self._timeout = timeout
        self._scheme = scheme
        self._lock = threading.Lock()
        self._stopping = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        """Start polling if a worker is not already running."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stopping.clear()
            self._thread = threading.Thread(target=self._run, name="AstroAPIPoller", daemon=True)
            self._thread.start()

    def stop(self, *, wait=True) -> bool:
        """Request shutdown and return whether the worker has exited."""
        with self._lock:
            self._stopping.set()
            thread = self._thread
        if thread is None:
            return True
        if not wait or thread is threading.current_thread():
            return not thread.is_alive()
        thread.join(timeout=self._timeout + 0.1)
        return not thread.is_alive()

    def _run(self) -> None:
        while not self._stopping.is_set():
            snapshot = fetch_snapshot(self._port, self._timeout, self._scheme)
            if self._stopping.is_set():
                return
            try:
                self._callback(snapshot)
            except Exception:
                logging.getLogger(__name__).exception("Polling callback failed")
            self._stopping.wait(self._interval)
