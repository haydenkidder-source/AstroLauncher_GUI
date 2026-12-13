# Changelog

## v1.9.1 - Windows EXE and Windows fixes

Added
- Windows EXE package built by GitHub Actions (`Build Windows EXE` workflow): `AstroLauncherGUI.exe` plus
  `AstroLauncher.exe` in one folder, no Python needed. Download the `AstroLauncherGUI-windows` artifact from the run.
  The workflow smoke-tests the built programs on Windows (launcher starts, GUI opens, GUI starts the launcher).

Fixed
- World page: "Saving..." after **Refresh now** could stay on screen on Windows. Windows can stamp a save file a few
  milliseconds older than the clock reading taken just before it, so a fast save looked older than the request. A
  small tolerance now accepts it. The CI test for this is repeated six times on every run.
- The packaged launcher never replaces itself with the upstream AstroLauncher.exe: the GUI starts it with `-U`, and
  that setting is no longer lost when the launcher re-reads `Launcher.ini`.
- Packaged launcher output is UTF-8 when the GUI reads it, so accented player names and chat are not garbled.
- The Windows helper no longer throws when it starts without a standard-input handle (windowed EXE).

Changed
- `TESTING.md` explains how to download and run the EXE; `run_gui.bat` (from source) still works.

Known gaps
- The EXE is not code-signed, so Windows shows "Windows protected your PC" (More info -> Run anyway).
- Not yet exercised against a live Astroneer server by the project owner; use the steps in `TESTING.md` and back up
  `SaveGames` first.
- Loose-item counts are estimates from save data; the lag threshold is still being learned.

## v1.9.0 - first GUI release (fork of AstroLauncher v1.8.5.1)

Added
- PySide6 desktop GUI (`run_gui.bat` / `AstroLauncherGUI.py`): sidebar with Overview, Console, World (Players and
  Settings are placeholders). Start, Stop and Restart; live console; status, players, FPS, uptime, CPU and RAM.
- World page: loose-object estimates (nuggets by mineral, per-planet counts, hotspots) read from the server's save
  files, a trend chart with server FPS and "Mark lag now" markers, "Refresh now", local-only alerts (off by default),
  and history backfilled from older saves and backups.
- Launcher: `--stdin-control` flag so the GUI can ask for a save or a graceful stop; shutdown now takes a save and
  waits for the server to exit before killing it; repeated stop signals are ignored while shutting down.
- Windows helper that gives the launcher its own console and kill-on-close job object, and stops the server
  gracefully if the GUI disappears.
- Windows CI (GitHub Actions) running the test suite on Python 3.12 and 3.13.

Changed
- Launcher imports and runs on Python 3.12+ (`distutils` removed), web assets resolve from the source folder.
- A quick Stop then Start no longer trips the "port already in use" check on leftover connections.
- Helper programs the launcher runs (PowerShell, netsh) no longer inherit the GUI's control pipe.

Known gaps
- Not yet exercised against a live server on Windows by the project owner; use the steps in `TESTING.md` and back up
  `SaveGames` first.
- Loose-item counts are estimates from save data; the lag threshold is still being learned.
