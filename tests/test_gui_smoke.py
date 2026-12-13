"""Exercise the offscreen sidebar against the fake launcher's loopback API."""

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


FAKE_LAUNCHER = Path(__file__).resolve().parents[1] / "tools" / "fake_launcher.py"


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
        self.addCleanup(self.window.close)
        self.window.show()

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
        self.assertIn("Kill Server:", window.console.toPlainText())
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
