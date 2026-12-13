"""Exercise the launcher API client against a loopback HTTP server."""

import json
import os
import socket
import threading
import time
import unittest
from dataclasses import FrozenInstanceError
from datetime import timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict

from astro_gui.api_client import PlayerInfo, Poller, ServerSnapshot, fetch_snapshot


def launcher_payload() -> Dict[str, Any]:
    return {
        "status": "ready",
        "rready": True,
        "server_version": "1.2.3",
        "hasUpdate": "v2.0.0",
        "settings": {
            "MaxServerFramerate": "30.000000",
            "PublicIP": "1.2.3.4",
            "ServerName": "D4E2D82097F29E63",
            "MaximumPlayerCount": "8",
            "OwnerName": "Alamain",
            "Port": "7777",
        },
        "stats": {
            "build": "1.2.3", "ownerName": "Alamain", "maxInGamePlayers": 8,
            "playersInGame": 0, "playersKnownToGame": 4, "saveGameName": "THE CREW",
            "playerActivityTimeout": 0, "secondsInGame": 3646,
            "serverName": "D4E2D82097F29E63", "serverURL": "1.2.3.4:7777",
            "averageFPS": 3.0, "hasServerPassword": True, "isEnforcingWhitelist": False,
            "creativeMode": False, "isAchievementProgressionDisabled": False,
        },
        "players": {"playerInfo": [
            {"playerGuid": "753021099641031168", "playerCategory": "Owner",
             "playerName": "Alamain", "inGame": False, "index": 0},
        ]},
        "viewers": 0,
        "admin": False,
        "logs": "",
    }


class TestAPIClient(unittest.TestCase):
    def setUp(self) -> None:
        self.status = 200
        self.body = b"{}"
        self.request_received = threading.Event()
        self.release_response = threading.Event()
        self.release_response.set()

        case = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path != "/api" or self.headers.get("Authorization") or self.headers.get("Cookie"):
                    self.send_error(404)
                    return
                case.request_received.set()
                if not case.release_response.wait(5):
                    return
                self.send_response(case.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(case.body)))
                try:
                    self.end_headers()
                    self.wfile.write(case.body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def log_message(self, format: str, *args: Any) -> None:
                pass

        try:
            self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        except PermissionError as exc:
            self.skipTest(f"Loopback sockets are blocked: {exc}")
        self.addCleanup(self.server.server_close)
        self.port = self.server.server_address[1]
        thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.release_response.set)

    def serve_json(self, payload: Any) -> ServerSnapshot:
        self.body = json.dumps(payload).encode("utf-8")
        return fetch_snapshot(self.port)

    def test_full_parse(self) -> None:
        snapshot = self.serve_json(launcher_payload())
        expected = ServerSnapshot(
            reachable=True, launcher_status="ready", rcon_ready=True, server_version="1.2.3",
            has_update=True, server_name="D4E2D82097F29E63", owner_name="Alamain",
            public_port=7777, max_players=8, players_in_game=0, players_known=4,
            max_framerate=30.0, avg_fps=3.0, seconds_in_game=3646, save_name="THE CREW",
            build="1.2.3", has_password=True, whitelist_enforced=False, creative_mode=False,
            players=[PlayerInfo("753021099641031168", "Alamain", "Owner", False)],
            fetched_at=snapshot.fetched_at,
        )
        self.assertEqual(snapshot, expected)
        self.assertIs(snapshot.fetched_at.tzinfo, timezone.utc)
        with self.assertRaises(FrozenInstanceError):
            setattr(snapshot, "reachable", False)
        with self.assertRaises(FrozenInstanceError):
            setattr(snapshot.players[0], "in_game", True)

    def test_missing_keys_and_null_stats(self) -> None:
        snapshot = self.serve_json({"status": "starting", "stats": None, "players": {}})
        self.assertEqual(snapshot, ServerSnapshot(True, launcher_status="starting",
                                                  fetched_at=snapshot.fetched_at))
        payload = launcher_payload()
        payload["stats"] = None
        snapshot = self.serve_json(payload)
        self.assertEqual(snapshot.owner_name, "Alamain")
        self.assertEqual(snapshot.server_name, "D4E2D82097F29E63")
        self.assertEqual(snapshot.max_players, 8)

    def test_extra_keys_and_web_api_stats(self) -> None:
        payload = launcher_payload()
        del payload["stats"]["secondsInGame"]
        del payload["settings"]["Port"]
        payload["stats"]["averageFPS"] = 3
        payload["stats"]["unexpected"] = {"value": 10}
        payload["players"]["playerInfo"].extend([None, {"playerGuid": 123, "extra": "ignored"}])
        payload["futureKey"] = True
        snapshot = self.serve_json(payload)
        self.assertTrue(snapshot.reachable)
        self.assertIsNone(snapshot.seconds_in_game)
        self.assertEqual(snapshot.avg_fps, 3.0)
        self.assertEqual(snapshot.public_port, 7777)
        self.assertEqual(snapshot.players[1:], [PlayerInfo("123", "", "", False)])

    def test_connection_refused(self) -> None:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            snapshot = fetch_snapshot(sock.getsockname()[1])
        self.assertFalse(snapshot.reachable)
        # Windows retries a refused loopback connection for ~2 s, longer than the client timeout
        accepted = ("Connection refused", "Request timed out") if os.name == "nt" else ("Connection refused",)
        self.assertIn(snapshot.error, accepted)

    def test_invalid_json(self) -> None:
        self.body = b"{incomplete"
        snapshot = fetch_snapshot(self.port)
        self.assertFalse(snapshot.reachable)
        self.assertEqual(snapshot.error, "Invalid JSON")

    def test_non_object_json(self) -> None:
        snapshot = self.serve_json([])
        self.assertFalse(snapshot.reachable)
        self.assertEqual(snapshot.error, "Expected a JSON object")

    def test_http_500(self) -> None:
        self.status = 500
        snapshot = fetch_snapshot(self.port)
        self.assertFalse(snapshot.reachable)
        self.assertEqual(snapshot.error, "HTTP 500")

    def test_slow_server_times_out(self) -> None:
        self.release_response.clear()
        snapshot = fetch_snapshot(self.port, timeout=0.1)
        self.assertTrue(self.request_received.is_set())
        self.assertFalse(snapshot.reachable)
        self.assertEqual(snapshot.error, "Request timed out")

    def test_poller_delivers_repeated_snapshots_and_restarts(self) -> None:
        self.body = json.dumps(launcher_payload()).encode("utf-8")
        received = []
        delivered = threading.Event()

        def callback(snapshot: ServerSnapshot) -> None:
            received.append(snapshot)
            if len(received) >= 2:
                delivered.set()

        poller = Poller(callback, interval=0.02, port=self.port)
        self.addCleanup(poller.stop)
        poller.start()
        poller.start()
        self.assertTrue(delivered.wait(2))
        self.assertTrue(poller.stop())
        self.assertTrue(all(snapshot.launcher_status == "ready" for snapshot in received))
        self.assertTrue(all(snapshot.reachable for snapshot in received))
        self.assertTrue(poller.stop())
        delivered.clear()
        poller.start()
        self.assertTrue(delivered.wait(2))
        self.assertTrue(poller.stop())

    def test_poller_stops_during_fetch(self) -> None:
        self.release_response.clear()
        received = []
        poller = Poller(received.append, interval=60, port=self.port, timeout=0.15)
        self.addCleanup(poller.stop)
        poller.start()
        self.assertTrue(self.request_received.wait(2))
        start = time.monotonic()
        self.assertTrue(poller.stop())
        self.assertLess(time.monotonic() - start, 0.5)
        self.assertEqual(received, [])
