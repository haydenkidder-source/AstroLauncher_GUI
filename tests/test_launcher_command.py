import os
import sys
import unittest
from unittest import mock

from astro_gui import launcher


class LauncherCommandTests(unittest.TestCase):
    def test_source_mode_runs_the_python_script(self):
        program, args, base = launcher.launcher_command("C:/srv", "Launcher.ini")
        self.assertEqual(program, sys.executable)
        self.assertEqual(args[0], "-u")
        self.assertTrue(args[1].endswith("AstroLauncher.py"))
        self.assertNotIn("-U", args)
        self.assertEqual(args[-4:], ["-p", "C:/srv", "-i", "Launcher.ini"])
        self.assertTrue(os.path.isdir(base))

    def test_frozen_mode_uses_sibling_exe_and_turns_off_self_update(self):
        fake_exe = os.path.join(os.sep, "pkg", "AstroLauncherGUI.exe")
        with mock.patch.object(sys, "frozen", True, create=True), \
                mock.patch.object(sys, "executable", fake_exe):
            program, args, base = launcher.launcher_command("C:/srv", "Launcher.ini")
        self.assertEqual(os.path.basename(program), "AstroLauncher.exe")
        self.assertEqual(os.path.dirname(program), os.path.dirname(os.path.abspath(fake_exe)))
        self.assertEqual(args[0], "-U")
        self.assertEqual(args[-4:], ["-p", "C:/srv", "-i", "Launcher.ini"])


if __name__ == "__main__":
    unittest.main()
