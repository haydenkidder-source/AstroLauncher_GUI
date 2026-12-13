"""Exercise the Windows launcher's real shutdown methods without starting a server."""

import ast
import io
import ntpath
import subprocess
import threading
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest import mock

from tests.test_stop_command import ROOT, load_launcher_class


def load_methods(path, class_name, methods, **namespace):
    """Compile selected methods and the production timeout without Windows imports."""
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == class_name)
    cls.body = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name in methods]
    assert {n.name for n in cls.body} == set(methods)
    tree.body = [n for n in tree.body if isinstance(n, ast.Assign)
                 and getattr(n.targets[0], "id", None) == "SHUTDOWN_TIMEOUT"] + [cls]
    exec(compile(tree, path, "exec"), namespace)
    return namespace[class_name], namespace


class TestLauncherShutdown(unittest.TestCase):
    def setUp(self):
        self.logger = mock.Mock()
        cls, self.namespace = load_launcher_class(self.logger, mock.Mock())
        self.launcher = cls()
        self.launcher._shutdown_started = threading.Lock()
        self.launcher._gui_stop_requested = True
        self.launcher.DedicatedServer = mock.Mock()

    def test_fallback_during_shutdown_is_ignored(self):
        kill = self.launcher.DedicatedServer.kill_server

        def interrupt(**kwargs):
            if kill.call_count == 1:
                self.launcher.signal_handler(None, None)

        kill.side_effect = interrupt
        self.launcher.signal_handler(None, None)
        kill.assert_called_once_with(reason="Launcher shutting down via GUI", save=True)
        self.logger.logPrint.assert_called_once_with("Shutdown already in progress")

    def check_blocked_save(self, commands):
        started = threading.Event()
        release = threading.Event()
        finished = threading.Event()
        stopped = threading.Event()
        workers = []

        def save():
            workers.append(threading.current_thread())
            started.set()
            release.wait(5)
            finished.set()

        self.launcher.request_gui_save = save
        self.launcher.request_gui_stop = stopped.set
        self.namespace["open"] = mock.Mock(return_value=io.BytesIO(commands))
        reader = threading.Thread(target=self.launcher.read_stdin_commands, daemon=True)
        reader.start()
        try:
            self.assertTrue(started.wait(2))
            self.assertTrue(stopped.wait(2), "stop was blocked by the save")
            reader.join(2)
            self.assertFalse(reader.is_alive())
            self.assertFalse(finished.is_set())
            self.assertEqual(len(workers), 1)
            self.assertTrue(workers[0].daemon)
            self.assertIsNot(workers[0], reader)
        finally:
            release.set()
            reader.join(2)
            for worker in workers:
                worker.join(2)

    def test_stop_dispatched_while_save_blocks(self):
        self.check_blocked_save(b"save\nstop\n")

    def test_duplicate_save_refused_while_worker_runs(self):
        self.check_blocked_save(b"save\nsave\nstop\n")
        self.logger.logPrint.assert_called_with("GUI save refused: a save is already running")


class TestShutdownWait(unittest.TestCase):
    def setUp(self):
        self.logger = mock.Mock()
        self.psutil = mock.Mock()
        self.os = mock.Mock()
        self.os.getpid.return_value = 123
        cls, self.namespace = load_methods(
            "cogs/AstroDedicatedServer.py", "AstroDedicatedServer",
            {"kill_server", "saveGame", "shutdownServer", "setStatus"},
            AstroLogging=self.logger, psutil=self.psutil, os=self.os, time=mock.Mock())
        self.server = cls()
        self.server.busy = False
        self.server._save_lock = threading.Lock()
        self.server.process = SimpleNamespace(pid=42)
        self.server.AstroRCON = mock.Mock(connected=True)
        self.server.getSaves = mock.Mock()
        self.server.deregister_all_server = mock.Mock()
        self.parent = self.psutil.Process.return_value
        self.child = mock.Mock()
        self.grandchild = mock.Mock()
        self.tree = [self.parent, self.child, self.grandchild]
        self.parent.children.side_effect = lambda recursive=False: (
            self.tree[1:] if recursive else [self.child])
        self.psutil.wait_procs.return_value = (self.tree, [])
        self.calls = mock.Mock()
        self.calls.attach_mock(self.server.AstroRCON.DSSaveGame, "save")
        self.calls.attach_mock(self.server.AstroRCON.DSServerShutdown, "shutdown")
        self.calls.attach_mock(self.psutil.wait_procs, "wait")
        self.calls.attach_mock(self.server.deregister_all_server, "deregister")
        self.calls.attach_mock(self.child.kill, "kill_child")
        self.calls.attach_mock(self.os.kill, "kill_launcher")

    def test_save_shutdown_and_wait_for_entire_tree(self):
        self.parent.children.side_effect = [self.tree[1:], []]
        self.server.kill_server("GUI", save=True)
        self.parent.children.assert_any_call(recursive=True)
        self.psutil.Process.assert_called_with(42)
        self.assertEqual(self.calls.mock_calls, [
            mock.call.save(None), mock.call.shutdown(), mock.call.wait(self.tree, timeout=30),
            mock.call.deregister(), mock.call.kill_launcher(123, 9)])
        self.server.getSaves.assert_not_called()
        self.assertEqual(self.server.status, "off")
        self.logger.logPrint.assert_any_call("Waiting for the server to save and exit...")
        self.logger.logPrint.assert_any_call("Server exited cleanly")

    def test_timeout_warns_then_kills_in_order(self):
        self.psutil.wait_procs.return_value = ([self.parent], self.tree[1:])
        self.server.kill_server("GUI", save=True)
        self.logger.logPrint.assert_any_call("Server did not exit within 30 s, killing it", "warning")
        self.assertEqual(self.calls.mock_calls, [
            mock.call.save(None), mock.call.shutdown(), mock.call.wait(self.tree, timeout=30),
            mock.call.deregister(), mock.call.kill_child(), mock.call.kill_launcher(123, 9)])
        self.assertEqual(self.server.status, "off")

    def test_one_shared_timeout_and_restart_keeps_launcher(self):
        self.namespace["SHUTDOWN_TIMEOUT"] = 0.01
        self.psutil.wait_procs.return_value = ([], self.tree)
        self.server.kill_server("restart", save=True, killLauncher=False)
        self.psutil.wait_procs.assert_called_once_with(self.tree, timeout=0.01)
        self.child.kill.assert_called_once_with()
        self.os.kill.assert_not_called()
        self.assertEqual(self.server.status, "off")

    def test_in_progress_save_is_not_repeated(self):
        self.server.busy = "Saving"
        self.server.kill_server("GUI", save=True)
        self.server.AstroRCON.DSSaveGame.assert_not_called()
        self.server.AstroRCON.DSServerShutdown.assert_called_once_with()
        self.psutil.wait_procs.assert_called_once_with(self.tree, timeout=30)

    def test_shutdown_cannot_overtake_a_gui_save_command(self):
        sending = threading.Event()
        release = threading.Event()
        waiting = threading.Event()
        lock = self.server._save_lock

        def acquire(**kwargs):
            if "timeout" in kwargs:
                waiting.set()
            return lock.acquire(**kwargs)

        def send(name):
            sending.set()
            return release.wait(5)

        self.server._save_lock = SimpleNamespace(acquire=acquire, release=lock.release)
        self.server.AstroRCON.DSSaveGame.side_effect = send
        worker = threading.Thread(target=self.server.saveGame, daemon=True)
        stop = threading.Thread(target=self.server.kill_server, args=("GUI", True), daemon=True)
        worker.start()
        try:
            self.assertTrue(sending.wait(2))
            stop.start()
            self.assertTrue(waiting.wait(2))
            self.server.AstroRCON.DSServerShutdown.assert_not_called()
        finally:
            release.set()
            worker.join(2)
            if stop.ident is not None:
                stop.join(2)
        self.assertFalse(stop.is_alive())
        self.server.AstroRCON.DSSaveGame.assert_called_once_with(None)
        self.server.AstroRCON.DSServerShutdown.assert_called_once_with()
        self.server.getSaves.assert_not_called()
        self.assertEqual(self.server.status, "off")

    def test_stalled_save_command_has_a_bounded_wait(self):
        self.server.busy = "Saving"
        self.server._save_lock = mock.Mock()
        self.server._save_lock.acquire.return_value = False
        self.server.kill_server("GUI", save=True)
        self.server._save_lock.acquire.assert_called_once_with(timeout=5)
        self.server._save_lock.release.assert_not_called()
        self.server.AstroRCON.DSServerShutdown.assert_called_once_with()
        self.psutil.wait_procs.assert_called_once_with(self.tree, timeout=30)

    def test_disconnected_or_no_save_skips_graceful_steps(self):
        for connected, save in ((False, True), (True, False), (None, True)):
            with self.subTest(connected=connected, save=save):
                self.calls.reset_mock()
                if connected is None:
                    self.server.AstroRCON = None
                else:
                    self.server.AstroRCON.connected = connected
                self.server.kill_server("exit", save=save)
                self.assertEqual(self.calls.mock_calls, [
                    mock.call.deregister(), mock.call.kill_child(), mock.call.kill_launcher(123, 9)])
                self.assertEqual(self.server.status, "off")

    def test_failures_do_not_bypass_remaining_steps(self):
        self.server.AstroRCON.DSSaveGame.side_effect = OSError("save")
        self.server.AstroRCON.DSServerShutdown.side_effect = OSError("shutdown")
        self.psutil.wait_procs.side_effect = OSError("wait")
        self.server.deregister_all_server.side_effect = OSError("deregister")
        self.server.kill_server("GUI", save=True)
        self.assertEqual(self.calls.mock_calls, [
            mock.call.save(None), mock.call.shutdown(), mock.call.wait(self.tree, timeout=30),
            mock.call.deregister(), mock.call.kill_child(), mock.call.kill_launcher(123, 9)])
        self.assertEqual(self.server.status, "off")


class TestShutdownRcon(unittest.TestCase):
    def setUp(self):
        cls, _ = load_methods(
            "cogs/AstroRCON.py", "AstroRCON",
            {"__init__", "lockRcon", "_send_without_reply", "DSSaveGame", "DSServerShutdown"},
            RLock=threading.RLock, contextmanager=contextmanager, time=mock.Mock())
        self.rcon = cls(None)
        self.rcon.socket = mock.Mock()
        self.rcon.socket.gettimeout.return_value = None

    def test_signal_can_save_inside_interrupted_rcon_call(self):
        with self.rcon.lockRcon():
            self.assertTrue(self.rcon.DSSaveGame())
            self.rcon.DSServerShutdown()
        self.assertEqual(self.rcon.socket.sendall.call_args_list,
                         [mock.call(b"DSSaveGame\n"), mock.call(b"DSServerShutdown\n")])
        self.assertEqual(self.rcon.socket.settimeout.call_args_list,
                         [mock.call(2), mock.call(None)] * 2)

    def test_lock_and_send_timeouts_do_not_hang(self):
        self.rcon.lock = mock.Mock()
        self.rcon.lock.acquire.return_value = False
        self.assertFalse(self.rcon.DSSaveGame())
        self.rcon.lock.acquire.assert_called_once_with(timeout=2)
        self.rcon.lock.release.assert_not_called()
        self.rcon.lock.acquire.return_value = True
        self.rcon.socket.sendall.side_effect = TimeoutError()
        self.assertFalse(self.rcon.DSSaveGame())
        self.rcon.socket.settimeout.assert_called_with(None)
        self.rcon.lock.release.assert_called_once_with()


class TestFirewallQueries(unittest.TestCase):
    def setUp(self):
        self.run = mock.Mock()
        self.call = mock.Mock()
        cls, _ = load_methods(
            "AstroLauncher.py", "AstroLauncher", {"configure_firewall"},
            subprocess=SimpleNamespace(run=self.run, call=self.call, DEVNULL=subprocess.DEVNULL,
                                       TimeoutExpired=subprocess.TimeoutExpired),
            AstroLogging=mock.Mock(), ntpath=ntpath, os=SimpleNamespace(getcwd=lambda: r"C:\Game"),
            sys=SimpleNamespace(argv=["Launcher.exe"]))
        self.launcher = cls()
        self.launcher.launcherConfig = SimpleNamespace(
            AdminAutoConfigureFirewall=True, DisableWebServer=False, WebServerPort=5000)
        self.launcher.isExecutable = self.launcher.is_admin = True
        self.launcher.astroPath = r"C:\Game"

    def test_firewall_queries_use_devnull_and_match_rules(self):
        outputs = ["State ON", r"Program C:\Game\astro\binaries\win64\astroserver-win64-shipping.exe",
                   r"Program C:\Game\Launcher.exe", "LocalPort 5000"]
        self.run.side_effect = [SimpleNamespace(stdout=output) for output in outputs]
        self.launcher.configure_firewall()
        self.assertEqual(self.run.call_count, 4)
        for call in self.run.call_args_list:
            self.assertEqual(call.kwargs["stdin"], subprocess.DEVNULL)
            self.assertTrue(call.kwargs["capture_output"])
            self.assertTrue(call.kwargs["text"])
            self.assertGreater(call.kwargs["timeout"], 0)
        self.call.assert_not_called()

    def test_query_timeout_aborts_rule_changes(self):
        self.run.side_effect = [SimpleNamespace(stdout="State ON"), subprocess.TimeoutExpired("netsh", 10)]
        self.launcher.configure_firewall()
        self.call.assert_not_called()


if __name__ == "__main__":
    unittest.main()
