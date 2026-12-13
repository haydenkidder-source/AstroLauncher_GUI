"""Serve a local launcher API and emit console output for GUI development."""

import argparse
from datetime import datetime, timedelta
import json
from pathlib import Path
import signal
import struct
import sys
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


COLORS = {"DEBUG": 90, "INFO": 32, "WARNING": 33, "CHAT": 36}
READY_AFTER = 3.0
SAVE_NAME = "MY BASE"
PLAYERS = (
    ("Nova", "Owner"), ("Orbit", "Admin"), ("Vela", "Whitelisted"), ("Kepler", "Pending"),
)
ACTIVITY = (
    ("INFO", "Nova joined the server."),
    ("CHAT", "Orbit: Meet at the shuttle in two minutes."),
    ("INFO", "Nova left the server."),
    ("INFO", "Autosave completed for MY BASE."),
)


def log(level, message):
    stamp = time.strftime("%H:%M:%S")
    print(f"\x1b[90m{stamp}\x1b[0m - \x1b[{COLORS[level]}m{level:<7}\x1b[0m {message}",
          flush=True)


def synthetic_save():
    """A wrapped GVAS with no properties, world actors, or players."""
    payload = struct.pack("<4sII3Hi", b"GVAS", 1, 0, 4, 27, 0, 0)
    payload += struct.pack("<ii10si5s", 0, 10, b"AstroSave\0", 5, b"None\0")
    payload += struct.pack("<IBii", 1, 0, 0, 0)  # format, flag, empty level name, index
    payload += struct.pack("<8i", *([0] * 8))  # empty world chunk, controllers, players
    header = struct.pack("<8sII", bytes.fromhex("be40374aee0b74a3"), 1, len(payload))
    return header + zlib.compress(payload)


class Launcher:
    def __init__(self):
        self.started_at = time.monotonic()
        self.activity = -1
        self.ready = False
        self.stopping = False
        self.stop_reason = "signal"
        self.ignore_stop_command = False

    def wait_for_stop(self, delay):
        deadline = time.monotonic() + delay
        while not self.stopping:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(remaining, 0.05))
        return self.stopping

    def snapshot(self):
        ready = self.ready
        activity = self.activity
        stopping = self.stopping
        players = [
            {"playerGuid": str(index + 1), "playerName": name, "playerCategory": category,
             "index": index, "inGame": ready and (index != 0 or activity in (0, 1))}
            for index, (name, category) in enumerate(PLAYERS)
        ] if ready else []
        return {
            "status": "shutdown" if stopping else "ready" if ready else "starting",
            "rready": ready and not stopping,
            "server_version": "1.2.x",
            "hasUpdate": True,
            "settings": {
                "ServerName": "Demo Server", "OwnerName": "Nova",
                "Port": "8777", "MaximumPlayerCount": "8", "MaxServerFramerate": "60",
            },
            "stats": {
                "serverName": "Demo Server", "ownerName": "Nova", "build": "1.2.x",
                "saveGameName": SAVE_NAME, "playersInGame": sum(p["inGame"] for p in players),
                "playersKnownToGame": len(players), "maxInGamePlayers": 8, "averageFPS": 58,
                "secondsInGame": 93784 + int(time.monotonic() - self.started_at),
            } if ready else None,
            "players": {"playerInfo": players},
            "forceUpdate": False, "viewers": 0, "instanceID": "fake-launcher",
            "admin": False, "logs": "",
        }

    def read_stdin_commands(self, save_dir):
        try:
            with open(sys.stdin.fileno(), "rb", buffering=0, closefd=False) as commands:
                for line in commands:
                    command = line.strip()
                    if command == b"save":
                        self.request_save(save_dir)
                    elif command == b"stop":
                        self.request_stop()
                    else:
                        log("DEBUG", "Ignoring unknown stdin command")
        except (OSError, ValueError):
            log("DEBUG", "Launcher stdin is unavailable")

    def request_stop(self):
        log("INFO", "GUI requested a stop")
        if self.ignore_stop_command:
            log("DEBUG", "Ignoring the stop command (--ignore-stop-command)")
        elif not self.stopping:
            self.stop_reason = "GUI"
            self.stopping = True

    def request_save(self, save_dir):
        log("INFO", "GUI requested a save")
        if not self.ready:
            log("INFO", "GUI save refused: RCON is disconnected")
        elif self.stopping:
            log("INFO", "GUI save refused: server is busy")
        elif save_dir is None:
            log("INFO", "GUI save refused: no save directory configured")
        else:
            try:
                save_dir.mkdir(parents=True, exist_ok=True)
                timestamp = datetime.now()
                while True:
                    save_file = save_dir / f"{SAVE_NAME}${timestamp:%Y.%m.%d-%H.%M.%S}.savegame"
                    try:
                        with save_file.open("xb") as stream:
                            stream.write(synthetic_save())
                        break
                    except FileExistsError:
                        timestamp += timedelta(seconds=1)
            except OSError:
                log("INFO", "GUI save refused: save command failed")
            else:
                log("INFO", "GUI save completed")

    def run(self):
        for delay, message in (
            (0, "AstroLauncher starting."),
            (0.3, "Loaded launcher settings."),
            (0.3, "Checking dedicated server files."),
            (0.3, "Starting Server process"),
            (0.3, "Waiting for server registration."),
        ):
            if self.wait_for_stop(delay):
                break
            log("INFO", message)

        remaining = max(0, self.started_at + READY_AFTER - time.monotonic())
        if not self.wait_for_stop(remaining):
            self.ready = True
            log("INFO", "Connected to server RCON.")
            log("INFO", f"Server ready! Took {READY_AFTER:g} seconds to register.")
        while not self.wait_for_stop(2):
            self.activity = (self.activity + 1) % len(ACTIVITY)
            log(*ACTIVITY[self.activity])

        log("INFO", f"Kill Server: Launcher shutting down via {self.stop_reason}")
        log("INFO", "Saving MY BASE.")
        time.sleep(1)
        log("INFO", "Dedicated server process exited.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=5000)
    parser.add_argument("--no-api", action="store_true", help="Run without the loopback API")
    parser.add_argument("--stdin-control", action="store_true")
    parser.add_argument("--save-dir", type=Path)
    parser.add_argument("--ignore-stop-command", action="store_true",
                        help="Log but ignore the stdin stop command (signals still work)")
    parser.add_argument("--ignore-signals", action="store_true",
                        help="Ignore SIGINT/SIGBREAK too, so only a force kill ends the launcher")
    args = parser.parse_args()
    launcher = Launcher()
    launcher.ignore_stop_command = args.ignore_stop_command

    def handle_stop(_signum, _frame):
        if not args.ignore_signals:
            launcher.stopping = True

    signal.signal(signal.SIGINT, handle_stop)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, handle_stop)

    if args.stdin_control:
        threading.Thread(target=launcher.read_stdin_commands, args=(args.save_dir,),
                         daemon=True).start()
    if args.no_api:
        launcher.run()
        return

    class APIHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != "/api":
                self.send_error(404)
                return
            body = json.dumps(launcher.snapshot()).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _format, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", args.port), APIHandler) as server:
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
        worker.start()
        try:
            launcher.run()
        finally:
            server.shutdown()
            worker.join()


if __name__ == "__main__":
    main()
