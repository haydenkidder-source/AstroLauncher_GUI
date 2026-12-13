Adds a **Windows EXE** (no Python needed) and fixes a Windows bug in the World page. Based on v1.9.0.

## What's new
- **Windows EXE**: `AstroLauncherGUI.exe` plus `AstroLauncher.exe` in one folder. Double-click `AstroLauncherGUI.exe`. See "Download" below.
- **Fix: "Saving..." stuck after Refresh now (Windows).** Windows can stamp a save file a few milliseconds older than the clock reading taken just before it, so a fast save looked older than the request and the indicator never cleared. A small tolerance fixes it, and CI now repeats that test six times on every run.
- **The packaged launcher never replaces itself with upstream's AstroLauncher.exe.** The GUI starts it with `-U`, and that setting is no longer lost when the launcher re-reads `Launcher.ini`.
- Packaged launcher output is UTF-8, so accented player names and chat show correctly in the Console page.
- The Windows helper no longer throws when it starts without a standard-input handle.
- CI on real Windows (Python 3.12 and 3.13): 181 tests pass, and the build smoke-tests the EXE (launcher starts, GUI opens, GUI starts the launcher).

## Download
- **EXE (recommended):** attached to this release as `AstroLauncherGUI-windows.zip`. Right-click -> Extract All into a folder that is not inside the server folder, keep both `.exe` files together, then double-click `AstroLauncherGUI.exe`.
- **From source:** `git clone` the repo (the `master` branch is this release), then double-click `run_gui.bat` (Python 3.11-3.13, 64-bit).

Then: Console page -> Launch options -> set the server folder (the one containing `AstroServer.exe`) -> Start. Stop your current launcher and server first, and back up `Astro\Saved\SaveGames`. Full steps and a checklist are in `TESTING.md`.

## Known gaps
- The EXE is not code-signed. Windows shows "Windows protected your PC": choose More info -> Run anyway. Antivirus tools sometimes flag programs built with PyInstaller.
- Not yet exercised against a live Astroneer server by the project owner; please use the checklist in `TESTING.md`.
- Players and Settings pages are still placeholders.
- Loose-item counts are estimates from save data; the lag threshold is still being learned.

See `CHANGELOG.md` for the full list.
