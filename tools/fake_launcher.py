"""Serve a local launcher API and emit console output for GUI development."""

import argparse
import json
import signal
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


COLORS = {"INFO": 32, "WARNING": 33, "CHAT": 36}
READY_AFTER = 3.0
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


class Launcher:
    def __init__(self):
        self.started_at = time.monotonic()
        self.activity = -1
        self.ready = False
        self.stopping = False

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
                "saveGameName": "MY BASE", "playersInGame": sum(p["inGame"] for p in players),
                "playersKnownToGame": len(players), "maxInGamePlayers": 8, "averageFPS": 58,
                "secondsInGame": 93784 + int(time.monotonic() - self.started_at),
            } if ready else None,
            "players": {"playerInfo": players},
            "forceUpdate": False, "viewers": 0, "instanceID": "fake-launcher",
            "admin": False, "logs": "",
        }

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

        log("INFO", "Kill Server: Saving MY BASE.")
        time.sleep(1)
        log("INFO", "Dedicated server process exited.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=5000)
    args = parser.parse_args()
    launcher = Launcher()

    def handle_stop(_signum, _frame):
        launcher.stopping = True

    signal.signal(signal.SIGINT, handle_stop)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, handle_stop)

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
