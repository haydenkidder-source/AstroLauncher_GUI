"""Exercise the offscreen sidebar against the fake launcher."""

import os
import socket
import tempfile
import time
import unittest
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

try:
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
except ImportError:
    raise unittest.SkipTest("PySide6 is not importable")

from astro_gui.main_window import MainWindow
from astro_gui.procstats import psutil
from astro_gui.world.history import WorldHistory


FAKE_LAUNCHER = Path(__file__).resolve().parents[1] / "tools" / "fake_launcher.py"


class TestGuiSaveControl(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def wait_for(self, predicate, description, timeout=8):
        deadline = time.monotonic() + timeout
        while not predicate():
            if time.monotonic() >= deadline:
                self.fail(f"Timed out waiting for {description}")
            QTest.qWait(20)

    def test_stdin_save_round_trip(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        save_dir = root / "Astro" / "Saved" / "SaveGames"
        (root / "Launcher.ini").write_text(
            "[AstroLauncher]\nDisableWebServer=true\n", encoding="utf-8",
        )
        def parse_stub(path):
            # the fake launcher's save has no world actors, which the real parser now rejects
            return ({"actor_table_complete": True, "tether_count": 0, "actor_count": 1},
                    [{"class": "ResourceNugget_Zinc_C", "category": "resource_nugget",
                      "planet": "Sylva", "x": 0, "y": 0, "z": 0}], 0)

        window = MainWindow(
            str(root), launcher_script=str(FAKE_LAUNCHER),
            launcher_args=("--no-api", "--save-dir", str(save_dir)),
            world_parse=parse_stub,
        )
        def close_window():
            window.close()
            self.wait_for(lambda: window.proc is None and not window.world_page.writes_pending(),
                          "window shutdown")

        self.addCleanup(close_window)
        snapshots = []
        window.world_snapshot_ready.connect(snapshots.append)
        self.assertFalse(window.request_save())
        window.start()
        self.wait_for(lambda: window.status == "ready", "launcher startup")
        self.assertTrue(window.request_save())
        self.wait_for(lambda: "GUI save completed" in window.console.toPlainText(), "save completion")
        self.wait_for(lambda: bool(snapshots), "stable save snapshot", timeout=4)
        self.assertEqual(window.console.toPlainText().count("GUI requested a save"), 1)
        self.assertEqual(len(snapshots), 1)
        snapshot = snapshots[0]
        self.assertIs(window.world_snapshot, snapshot)
        self.assertEqual(list(save_dir.iterdir()), [save_dir / snapshot.file_name])
        self.assertRegex(snapshot.file_name, r"^MY BASE\$\d{4}\.\d{2}\.\d{2}-\d{2}\.\d{2}\.\d{2}\.savegame$")
        self.assertEqual(snapshot.warning_count, 0)
        self.assertTrue(snapshot.summary["actor_table_complete"])
        window.stop()
        self.wait_for(lambda: window.proc is None, "graceful launcher stop")
        self.assertIn("Launcher exited (code 0).", window.console.toPlainText())
        self.assertFalse(window.request_save())


class TestGuiSmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")

    def setUp(self):
        try:
            with socket.socket() as reserve:
                reserve.bind(("127.0.0.1", 0))
                port = reserve.getsockname()[1]
        except PermissionError as exc:
            self.skipTest(f"Loopback sockets are blocked: {exc}")

        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        Path(tempdir.name, "Launcher.ini").write_text(
            f"[AstroLauncher]\nWebServerPort={port}\n", encoding="utf-8",
        )
        self.window = MainWindow(
            tempdir.name, launcher_script=str(FAKE_LAUNCHER), launcher_args=("--port", str(port)),
        )
        self.addCleanup(self.close_window)
        self.window.show()

    def close_window(self):
        self.window.close()
        self.wait_for(lambda: not self.window.isVisible(), "window shutdown")

    def wait_for(self, predicate, description, timeout=8):
        deadline = time.monotonic() + timeout
        while not predicate():
            if time.monotonic() >= deadline:
                self.fail(f"Timed out waiting for {description}\n{self.window.console.toPlainText()}")
            QTest.qWait(20)

    def assert_controls(self, *, start, stop, restart):
        window = self.window
        for buttons in ((window.start_btn, window.stop_btn, window.restart_btn),
                        window.console_buttons):
            self.assertEqual(tuple(button.isEnabled() for button in buttons), (start, stop, restart))
        for control in (window.path_edit, window.ini_edit, window.browse_btn):
            self.assertEqual(control.isEnabled(), start)

    def test_start_stop_and_restart(self):
        window = self.window
        self.assert_controls(start=True, stop=False, restart=False)
        window.start_btn.click()
        self.assertEqual(window.status, "starting")
        self.assertIn("Waiting for launcher web server", window.description.text())
        self.assert_controls(start=False, stop=True, restart=True)
        self.wait_for(lambda: window.snapshot.launcher_status == "starting", "starting API snapshot")
        self.wait_for(lambda: window.status == "ready" and window.snapshot.launcher_status == "ready",
                      "running API snapshot")
        history = WorldHistory(window.save_watcher.server_folder)
        self.wait_for(lambda: bool(history.series("players_in_game")), "recorded API health sample")
        self.assertEqual(window.server_name.text(), "Demo Server")
        self.assertEqual(window.rcon_status.caption.text(), "RCON ready")
        self.assertTrue(window.update_badge.isVisible())
        self.assertEqual(window.metrics["Server FPS"][0].text(), "58")
        self.assertEqual(window.metrics["Server FPS"][1].text(), "60 FPS limit")
        self.assertEqual(window.metrics["Players"][1].text(), "4 known players")
        self.assertIn(" / 8", window.metrics["Players"][0].text())
        self.assertEqual(window.metrics["Uptime"][0].text(), "26h 03m")
        if psutil is not None:
            self.wait_for(lambda: "GiB" in window.metrics["CPU / RAM"][0].text(), "process stats")
        self.assertEqual(window.players_table.rowCount(), 4)
        self.assertEqual(window.players_table.item(0, 0).text(), "Nova")
        self.assertEqual(window.players_table.cellWidget(1, 2).caption.text(), "In game")

        window.nav.button(1).click()
        self.assertEqual(window.pages.currentIndex(), 1)
        self.wait_for(lambda: "Server ready!" in window.console.toPlainText(), "ready log")
        text = "Nova joined the server."
        self.wait_for(lambda: text in window.console.toPlainText(), "player join log")
        self.wait_for(lambda: window.players_table.cellWidget(0, 2).caption.text() == "In game",
                      "player presence change")
        window.console_buttons[1].click()
        self.assertEqual(window.status, "stopping")
        self.assert_controls(start=False, stop=False, restart=False)
        self.wait_for(lambda: window.proc is None and window.status == "stopped", "graceful stop")
        self.assert_controls(start=True, stop=False, restart=False)
        self.assertEqual(window.rcon_status.caption.text(), "Launcher not running")
        self.assertIn("Kill Server: Launcher shutting down via GUI", window.console.toPlainText())
        self.assertIn("Launcher exited (code 0).", window.console.toPlainText())

        window.console_buttons[0].click()
        self.wait_for(lambda: window.snapshot.launcher_status == "ready", "second start")
        previous = window.proc
        window.console_buttons[2].click()
        self.assertEqual(window.status, "stopping")
        self.wait_for(lambda: window.proc is not None and window.proc is not previous
                      and window.status == "starting", "restart startup")
        self.wait_for(lambda: window.snapshot.launcher_status == "ready", "restart ready")
        self.wait_for(lambda: window.console.toPlainText().count("Server ready!") == 3,
                      "logs from all three sessions")
        self.assert_controls(start=False, stop=True, restart=True)
