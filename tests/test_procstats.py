"""Exercise process sampling and AstroServer process discovery."""

import os
import subprocess
import sys
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from astro_gui import procstats


class TestProcessStats(unittest.TestCase):
    @unittest.skipIf(procstats.psutil is None, "psutil is not installed")
    def test_current_tree_and_cpu_across_samples(self) -> None:
        root_pid = os.getpid()
        sampler = procstats.ProcessTreeSampler()
        before = sampler.sample(root_pid)
        self.assertIsNotNone(before)
        self.assertIn(root_pid, before.pids)
        self.assertEqual(before.cpu_percent, 0.0)

        command = [sys.executable, "-c", "import time; print('ready', flush=True); time.sleep(30)"]
        with subprocess.Popen(command, stdout=subprocess.PIPE) as child:
            try:
                self.assertIsNotNone(child.stdout)
                self.assertEqual(child.stdout.readline().strip(), b"ready")
                tree = sampler.sample(root_pid)
                self.assertIsNotNone(tree)
                self.assertIn(child.pid, tree.pids)
                self.assertGreaterEqual(tree.num_threads, before.num_threads + 1)
                self.assertGreater(tree.rss_mb, before.rss_mb)
                self.assertGreaterEqual(tree.uptime_s, before.uptime_s)

                busy_until = time.process_time() + 0.05
                while time.process_time() < busy_until:
                    pass
                later = sampler.sample(root_pid)
                self.assertIsNotNone(later)
                self.assertGreater(later.cpu_percent, 0.0)
                self.assertGreater(later.uptime_s, tree.uptime_s)

                public_sample = procstats.sample_process_tree(root_pid)
                self.assertIsNotNone(public_sample)
                self.assertIn(child.pid, public_sample.pids)
            finally:
                child.terminate()
                child.wait(timeout=5)

        self.assertIsNone(procstats.sample_process_tree(child.pid))
        remaining = sampler.sample(root_pid)
        self.assertIsNotNone(remaining)
        self.assertNotIn(child.pid, remaining.pids)

    def test_missing_psutil(self) -> None:
        with patch.object(procstats, "psutil", None):
            self.assertIsNone(procstats.sample_process_tree(os.getpid()))
            self.assertIsNone(procstats.find_server_process())

    def test_find_server_process(self) -> None:
        unrelated = SimpleNamespace(pid=1, info={"name": "AstroLauncher.exe"})
        unknown = SimpleNamespace(pid=2, info={"name": None})
        shipping = SimpleNamespace(pid=3, info={"name": "ASTROSERVER-Win64-Shipping.EXE"})
        server = SimpleNamespace(pid=4, info={"name": "AstroServer.exe"})
        with patch.object(procstats, "psutil") as psutil:
            psutil.process_iter.return_value = [unrelated, unknown]
            self.assertIsNone(procstats.find_server_process())
            psutil.process_iter.return_value = [unrelated, unknown, shipping]
            self.assertEqual(procstats.find_server_process(), shipping.pid)
            psutil.process_iter.return_value = [unrelated, unknown, shipping, server]
            self.assertEqual(procstats.find_server_process(), server.pid)
