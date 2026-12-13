"""Graceful stop over the launcher's stdin control channel, with signal and kill fallbacks."""

import ast
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"

ROOT = Path(__file__).resolve().parents[1]
FAKE_LAUNCHER = ROOT / "tools" / "fake_launcher.py"
LAUNCHER_METHODS = (
    "read_stdin_commands", "request_gui_stop", "_stopped_before_server_start",
    "_gui_stop_reason", "signal_handler",
)


def load_launcher_class(logger, thread_module):
    """Compile the real stop-command methods of AstroLauncher.py without importing it.

    The launcher module needs Windows-only dependencies at import time, so only the
    methods under test are lifted out of its source.
    """
    tree = ast.parse((ROOT / "AstroLauncher.py").read_text(encoding="utf-8"))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "AstroLauncher")
    body = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name in LAUNCHER_METHODS]
    assert {n.name for n in body} == set(LAUNCHER_METHODS)
    module = ast.Module(body=[ast.ClassDef(name="Launcher", bases=[], keywords=[], body=body,
                                           decorator_list=[])], type_ignores=[])
    ast.fix_missing_locations(module)
    namespace = {"AstroLogging": logger, "_thread": thread_module, "sys": mock.MagicMock()}
    exec(compile(module, "AstroLauncher.py", "exec"), namespace)  # noqa: S102
    return namespace["Launcher"], namespace


class TestLauncherStopCommand(unittest.TestCase):
    def setUp(self):
        self.messages = []
        logger = SimpleNamespace(logPrint=lambda text, *args, **kwargs: self.messages.append(text))
        self.thread = SimpleNamespace(interrupt_main=mock.Mock())
        cls, self.namespace = load_launcher_class(logger, self.thread)
        self.launcher = cls()
        self.launcher._gui_stop_lock = threading.Lock()
        self.launcher._gui_stop_requested = False
        self.launcher._gui_stop_reason_used = False
        self.launcher._gui_stop_ready = False
        self.launcher.DedicatedServer = mock.Mock()

    def test_stop_before_handler_is_installed_only_records_the_request(self):
        self.launcher.request_gui_stop()
        self.thread.interrupt_main.assert_not_called()
        self.assertTrue(self.launcher._stopped_before_server_start())
        self.assertIn("GUI requested a stop", self.messages)

    def test_no_stop_requested_means_start_continues(self):
        self.assertFalse(self.launcher._stopped_before_server_start())

    def test_stop_runs_once_even_when_requested_twice(self):
        self.launcher._gui_stop_ready = True
        self.launcher.request_gui_stop()
        self.launcher.request_gui_stop()
        self.thread.interrupt_main.assert_called_once_with()

    def test_interrupt_failure_never_raises(self):
        self.launcher._gui_stop_ready = True
        self.thread.interrupt_main.side_effect = RuntimeError("boom")
        self.launcher.request_gui_stop()

    def test_signal_handler_reports_gui_then_signal(self):
        self.launcher.request_gui_stop()
        self.launcher.signal_handler(None, None)
        self.launcher.signal_handler(None, None)
        reasons = [call.kwargs["reason"] for call in self.launcher.DedicatedServer.kill_server.call_args_list]
        self.assertEqual(reasons, ["Launcher shutting down via GUI",
                                   "Launcher shutting down via signal"])
        for call in self.launcher.DedicatedServer.kill_server.call_args_list:
            self.assertIs(call.kwargs["save"], True)

    def test_plain_signal_keeps_the_signal_reason(self):
        self.launcher.signal_handler(None, None)
        self.launcher.DedicatedServer.kill_server.assert_called_once_with(
            reason="Launcher shutting down via signal", save=True)

    @unittest.skipIf(os.name == "nt", "uses an os.pipe as stdin")
    def test_stdin_thread_dispatches_commands_and_survives_errors(self):
        launcher = self.launcher
        calls = []
        launcher.request_gui_save = lambda: calls.append("save")
        launcher.request_gui_stop = lambda: (calls.append("stop"), 1 / 0)
        read_fd, write_fd = os.pipe()
        self.addCleanup(lambda: os.close(read_fd))
        self.namespace["sys"].stdin = SimpleNamespace(fileno=lambda: read_fd)
        worker = threading.Thread(target=launcher.read_stdin_commands, daemon=True)
        worker.start()
        os.write(write_fd, b"stop\r\nbogus\nsave\nstop\n")
        os.close(write_fd)
        worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(calls, ["stop", "save", "stop"])


try:
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
except ImportError:
    QTest = None

if QTest is not None:
    from astro_gui import main_window
    from astro_gui.main_window import MainWindow


@unittest.skipIf(QTest is None, "PySide6 is not importable")
class TestGuiStopEscalation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def wait_for(self, predicate, description, timeout=10):
        deadline = time.monotonic() + timeout
        while not predicate():
            if time.monotonic() >= deadline:
                self.fail(f"Timed out waiting for {description}\n{self.window.console.toPlainText()}")
            QTest.qWait(20)

    def make_window(self, *launcher_args, signal_delay=6000, kill_delay=20000):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        (root / "Launcher.ini").write_text("[AstroLauncher]\nDisableWebServer=true\n", encoding="utf-8")
        for name, value in (("STOP_SIGNAL_DELAY_MS", signal_delay), ("STOP_TIMEOUT_MS", kill_delay)):
            patcher = mock.patch.object(main_window, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.window = MainWindow(str(root), launcher_script=str(FAKE_LAUNCHER),
                                 launcher_args=("--no-api", *launcher_args))
        self.addCleanup(self.close_window)
        return self.window

    def close_window(self):
        self.window.close()
        self.wait_for(lambda: self.window.proc is None and not self.window.world_page.writes_pending(),
                      "window shutdown")

    def start_ready(self, window):
        window.start()
        self.wait_for(lambda: window.status == "ready", "launcher startup")

    def test_stop_command_stops_the_launcher_without_fallbacks(self):
        window = self.make_window()
        self.start_ready(window)
        window.stop()
        self.assertEqual(window.status, "stopping")
        self.wait_for(lambda: window.proc is None and window.status == "stopped", "stop command")
        text = window.console.toPlainText()
        self.assertIn("GUI requested a stop", text)
        self.assertIn("Kill Server: Launcher shutting down via GUI", text)
        self.assertIn("Launcher exited (code 0).", text)
        self.assertNotIn("sending a stop signal", text)
        self.assertNotIn("force killing", text)
        self.assertFalse(window.signal_timer.isActive())
        self.assertFalse(window.kill_timer.isActive())

    def test_signal_fallback_engages_when_stop_command_is_ignored(self):
        window = self.make_window("--ignore-stop-command", signal_delay=400)
        self.start_ready(window)
        window.stop()
        self.wait_for(lambda: window.proc is None and window.status == "stopped", "signal fallback")
        text = window.console.toPlainText()
        self.assertIn("GUI requested a stop", text)
        self.assertIn("Ignoring the stop command", text)
        self.assertIn("Launcher did not stop on request; sending a stop signal.", text)
        self.assertIn("Kill Server: Launcher shutting down via signal", text)
        self.assertIn("Launcher exited (code 0).", text)
        self.assertNotIn("force killing", text)

    def test_force_kill_is_last_when_command_and_signal_are_ignored(self):
        window = self.make_window("--ignore-stop-command", "--ignore-signals",
                                  signal_delay=300, kill_delay=1500)
        self.start_ready(window)
        window.stop()
        self.wait_for(lambda: window.proc is None and window.status == "stopped", "force kill")
        text = window.console.toPlainText()
        self.assertIn("sending a stop signal", text)
        self.assertIn("Launcher did not exit in time; force killing.", text)
        self.assertLess(text.index("sending a stop signal"), text.index("force killing"))
        self.assertNotIn("Kill Server", text)

    def test_stop_while_the_launcher_is_still_starting(self):
        window = self.make_window()
        window.start()
        window.stop()
        self.wait_for(lambda: window.proc is None and window.status == "stopped", "early stop")
        text = window.console.toPlainText()
        self.assertNotIn("force killing", text)
        self.assertNotIn("Server ready!", text)

    def test_restart_cycles_use_the_stop_command(self):
        window = self.make_window()
        self.start_ready(window)
        for cycle in (1, 2):
            previous = window.proc
            window.restart()
            self.assertEqual(window.status, "stopping")
            self.wait_for(lambda: window.proc is not None and window.proc is not previous
                          and window.status == "ready", f"restart {cycle}")
            text = window.console.toPlainText()
            self.assertEqual(text.count("Kill Server: Launcher shutting down via GUI"), cycle)
        self.assertNotIn("sending a stop signal", text)
        self.assertNotIn("force killing", text)
        self.assertEqual(text.count("Launcher exited (code 0)."), 2)

    def test_closing_while_stopping_leaves_no_active_timers(self):
        window = self.make_window("--ignore-stop-command", "--ignore-signals")
        self.start_ready(window)
        window.stop()
        self.assertTrue(window.signal_timer.isActive())
        window.close()
        self.wait_for(lambda: window.proc is None, "window shutdown")
        self.assertFalse(window.signal_timer.isActive())
        self.assertFalse(window.kill_timer.isActive())


if __name__ == "__main__":
    unittest.main()
