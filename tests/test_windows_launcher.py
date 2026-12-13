"""The Windows launcher helper: stdin relay and the plain-subprocess fallback.

The private console and job use Windows-only ctypes calls, so those are not run here;
the relay, the fallback path and the job-disarm decision are plain Python.
"""

import io
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "astro_gui" / "windows_launcher.py"

from astro_gui import windows_launcher  # noqa: E402

ECHO_CHILD = (
    "import sys\n"
    "for line in sys.stdin:\n"
    "    print('child got', line.strip(), flush=True)\n"
    "    if line.strip() == 'stop':\n"
    "        sys.exit(3)\n"
)


class FakeStdin:
    def __init__(self, fail=False):
        self.lines, self.closed, self.fail = [], False, fail

    def write(self, line):
        if self.fail:
            raise BrokenPipeError("pipe closed")
        self.lines.append(line)

    def close(self):
        self.closed = True


class TestRelayLine(unittest.TestCase):
    def test_commands_other_than_q_go_to_the_child_stdin(self):
        stdin, breaks = FakeStdin(), []
        for line in (b"stop\n", b"save\n", b"qq\n"):
            windows_launcher.relay_line(line, stdin, lambda: breaks.append(1))
        self.assertEqual(stdin.lines, [b"stop\n", b"save\n", b"qq\n"])
        self.assertEqual(breaks, [])

    def test_q_sends_a_break_and_is_not_forwarded(self):
        stdin, breaks = FakeStdin(), []
        windows_launcher.relay_line(b"q\n", stdin, lambda: breaks.append(1))
        self.assertEqual((stdin.lines, breaks), ([], [1]))

    def test_a_failed_break_is_reported_and_does_not_raise(self):
        def no_console():
            raise OSError("no console")

        err = io.StringIO()
        with redirect_stderr(err):
            windows_launcher.relay_line(b"q\n", FakeStdin(), no_console)
        self.assertIn("Could not send a stop signal to the launcher: no console", err.getvalue())

    @unittest.skipIf(hasattr(windows_launcher.signal, "CTRL_BREAK_EVENT"), "Windows has CTRL_BREAK")
    def test_send_break_reports_missing_ctrl_break_as_oserror(self):
        with self.assertRaises(OSError):
            windows_launcher.send_break(SimpleNamespace(pid=1))


class TestRelayCommands(unittest.TestCase):
    def test_relays_lines_then_closes_the_child_stdin(self):
        child = SimpleNamespace(stdin=FakeStdin(), poll=lambda: None)
        windows_launcher.relay_commands(child, iter([b"save\n", b"stop\n"]))
        self.assertEqual(child.stdin.lines, [b"save\n", b"stop\n"])
        self.assertTrue(child.stdin.closed)

    def test_stops_relaying_once_the_child_has_exited(self):
        child = SimpleNamespace(stdin=FakeStdin(), poll=lambda: 0)
        windows_launcher.relay_commands(child, iter([b"stop\n"]))
        self.assertEqual(child.stdin.lines, [])
        self.assertTrue(child.stdin.closed)

    def test_a_failed_write_is_reported_once_and_q_still_sends_a_break(self):
        for error in (BrokenPipeError("broken pipe"), ValueError("closed pipe")):
            with self.subTest(error=type(error).__name__):
                child = SimpleNamespace(stdin=FakeStdin(), poll=lambda: None)
                err = io.StringIO()
                with mock.patch.object(child.stdin, "write", side_effect=error) as write, \
                        mock.patch.object(windows_launcher, "send_break") as send_break, \
                        redirect_stderr(err):
                    windows_launcher.relay_commands(child, [b"save\n", b"stop\n", b"q\n", b"save\n"])
                write.assert_called_once_with(b"save\n")
                send_break.assert_called_once_with(child)
                self.assertEqual(err.getvalue().splitlines(),
                                 [f"[GUI] Could not relay launcher input: {error}"])
                self.assertTrue(child.stdin.closed)

    def test_gui_eof_writes_one_stop_and_schedules_one_break(self):
        child = SimpleNamespace(stdin=FakeStdin(), poll=lambda: None)
        err = io.StringIO()
        with mock.patch.object(windows_launcher.threading, "Timer") as timer, \
                mock.patch.object(windows_launcher, "send_break") as send_break, \
                redirect_stderr(err):
            windows_launcher.relay_commands(child, [b"save\n"], stop_on_eof=True)
            self.assertEqual(child.stdin.lines, [b"save\n", b"stop\n"])
            self.assertTrue(child.stdin.closed)
            timer.assert_called_once_with(45, mock.ANY)
            self.assertIs(timer.return_value.daemon, True)
            timer.return_value.start.assert_called_once_with()
            send_break.assert_not_called()
            timer.call_args.args[1]()
            send_break.assert_called_once_with(child)
        self.assertEqual(err.getvalue().splitlines(),
                         ["[GUI] Lost the GUI connection; asking the launcher to stop"])

    def test_gui_eof_skips_shutdown_when_the_launcher_already_exited(self):
        child = SimpleNamespace(stdin=FakeStdin(), poll=lambda: 0)
        err = io.StringIO()
        with mock.patch.object(windows_launcher.threading, "Timer") as timer, redirect_stderr(err):
            windows_launcher.relay_commands(child, [], stop_on_eof=True)
        timer.assert_not_called()
        self.assertEqual(child.stdin.lines, [])
        self.assertEqual(err.getvalue(), "")
        self.assertTrue(child.stdin.closed)

    def test_gui_eof_skips_the_break_when_the_launcher_exits_during_the_delay(self):
        child = SimpleNamespace(stdin=FakeStdin(), poll=mock.Mock(return_value=None))
        with mock.patch.object(windows_launcher.threading, "Timer") as timer, \
                mock.patch.object(windows_launcher, "send_break") as send_break, \
                redirect_stderr(io.StringIO()):
            windows_launcher.relay_commands(child, [], stop_on_eof=True)
            child.poll.return_value = 0
            timer.call_args.args[1]()
        send_break.assert_not_called()

    def test_gui_eof_ignores_a_broken_stop_pipe_and_a_failed_break(self):
        child = SimpleNamespace(stdin=FakeStdin(fail=True), poll=lambda: None)
        err = mock.Mock()
        err.write.side_effect = BrokenPipeError
        with mock.patch.object(windows_launcher.threading, "Timer") as timer, \
                mock.patch.object(windows_launcher, "send_break", side_effect=OSError) as send_break, \
                redirect_stderr(err):
            windows_launcher.relay_commands(child, [], stop_on_eof=True)
            timer.call_args.args[1]()
        self.assertTrue(child.stdin.closed)
        send_break.assert_called_once_with(child)


class TestStartLauncher(unittest.TestCase):
    def test_setup_failure_falls_back_to_a_plain_popen(self):
        child = object()
        err = io.StringIO()
        with mock.patch.object(windows_launcher, "_private_console_and_job",
                               side_effect=OSError("AllocConsole failed")), \
                mock.patch.object(windows_launcher, "_popen", return_value=child) as popen, \
                redirect_stderr(err):
            result = windows_launcher.start_launcher(["launcher", "-p", "x"])
        self.assertEqual(result, (child, None))
        popen.assert_called_once_with(["launcher", "-p", "x"])
        self.assertEqual(
            err.getvalue().strip(),
            "[GUI] helper setup failed: AllocConsole failed; "
            "starting launcher without a private console/job",
        )

    def test_a_failed_job_after_the_console_still_starts_the_launcher(self):
        # The private console is set up first; a later popen failure inside the guarded
        # block (for example while attached to the job) is retried without the job.
        child = object()
        with mock.patch.object(windows_launcher, "_private_console_and_job",
                               return_value=("kernel", "job", "limits")), \
                mock.patch.object(windows_launcher, "_popen",
                                  side_effect=[OSError("assign failed"), child]) as popen, \
                redirect_stderr(io.StringIO()):
            result = windows_launcher.start_launcher(["launcher"])
        self.assertEqual(result, (child, None))
        self.assertEqual(popen.call_count, 2)

    def test_successful_setup_returns_the_job(self):
        child, job = object(), ("kernel", "job", "limits")
        with mock.patch.object(windows_launcher, "_private_console_and_job", return_value=job), \
                mock.patch.object(windows_launcher, "_popen", return_value=child) as popen:
            self.assertEqual(windows_launcher.start_launcher(["launcher"]), (child, job))
        popen.assert_called_once_with(["launcher"])


class TestRunJobHandling(unittest.TestCase):
    def run_with(self, code, job, frozen):
        child = SimpleNamespace(wait=lambda: code)
        with mock.patch.object(windows_launcher, "start_launcher", return_value=(child, job)), \
                mock.patch.object(windows_launcher.threading, "Thread"), \
                mock.patch.object(windows_launcher, "_disarm_job") as disarm, \
                mock.patch.object(sys, "frozen", frozen, create=True):
            self.assertEqual(windows_launcher.run(["launcher"]), code)
        return disarm

    def test_the_job_stays_armed_in_source_mode_even_after_a_clean_exit(self):
        self.run_with(0, ("k", "j", "l"), frozen=False).assert_not_called()

    def test_the_job_stays_armed_after_a_crash(self):
        self.run_with(1, ("k", "j", "l"), frozen=True).assert_not_called()

    def test_only_a_clean_packaged_exit_releases_the_job_for_the_updater(self):
        self.run_with(0, ("k", "j", "l"), frozen=True).assert_called_once_with("k", "j", "l")

    def test_no_job_means_nothing_to_disarm(self):
        self.run_with(0, None, frozen=True).assert_not_called()

    def test_a_launcher_that_cannot_start_exits_with_an_error(self):
        err = io.StringIO()
        with mock.patch.object(windows_launcher, "start_launcher",
                               side_effect=FileNotFoundError("no such launcher")), \
                redirect_stderr(err):
            self.assertEqual(windows_launcher.run(["missing"]), 1)
        self.assertIn("Could not start the launcher: no such launcher", err.getvalue())


class TestHelperProcess(unittest.TestCase):
    """Run the helper as the GUI does and talk to it over pipes."""

    def run_helper(self, stdin_data, timeout=20):
        return subprocess.run(
            [sys.executable, "-u", str(HELPER), sys.executable, "-u", "-c", ECHO_CHILD],
            input=stdin_data, capture_output=True, timeout=timeout,
        )

    def test_stdin_commands_reach_the_launcher_and_its_exit_code_is_returned(self):
        result = self.run_helper(b"save\nstop\n")
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertIn(b"child got save", result.stdout)
        self.assertIn(b"child got stop", result.stdout)

    def test_gui_eof_stops_the_launcher(self):
        result = self.run_helper(b"")
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertIn(b"child got stop", result.stdout)
        self.assertIn(b"[GUI] Lost the GUI connection; asking the launcher to stop", result.stderr)

    @unittest.skipIf(os.name == "nt", "the fallback only runs here when ctypes.WinDLL is missing")
    def test_helper_falls_back_when_no_windows_console_is_available(self):
        result = self.run_helper(b"stop\n")
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertIn(b"[GUI] helper setup failed:", result.stderr)
        self.assertIn(b"starting launcher without a private console/job", result.stderr)

    @unittest.skipIf(os.name == "nt", "CTRL_BREAK cannot be missing on Windows")
    def test_q_without_ctrl_break_does_not_stop_the_stdin_relay(self):
        result = self.run_helper(b"q\nstop\n")
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertIn(b"Could not send a stop signal to the launcher", result.stderr)
        self.assertIn(b"child got stop", result.stdout)


class TestRelayWithoutStdin(unittest.TestCase):
    """A windowed frozen exe started without a stdin handle has sys.stdin = None."""

    def test_missing_stdin_does_not_raise(self):
        child = SimpleNamespace(stdin=mock.Mock(), poll=lambda: None)
        err = io.StringIO()
        with mock.patch.object(sys, "stdin", None), redirect_stderr(err):
            windows_launcher._relay_stdin(child)
        child.stdin.close.assert_called()


if __name__ == "__main__":
    unittest.main()
