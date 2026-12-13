First release of the AstroLauncher GUI fork (based on AstroLauncher v1.8.5.1).

## What's new
- **Desktop GUI** (PySide6): sidebar with Overview, Console and World pages. Start / Stop / Restart, live console, status, players, FPS, uptime, CPU and RAM. Players and Settings pages are placeholders.
- **World page**: loose-object estimates read from the server's save files (nuggets by mineral, per-planet counts, hotspots), a trend chart with server FPS and "Mark lag now" markers, "Refresh now", local-only alerts (off by default), and history backfilled from older saves and backups.
- **Safer shutdown**: Stop saves the game and waits for the server to exit before anything is killed; closing the window asks first.
- **Windows helper** that gives the launcher its own console and a kill-on-close job object, and stops the server gracefully if the GUI disappears.
- **Windows CI** (GitHub Actions): the full test suite passes on real Windows with Python 3.12 and 3.13.

## How to run it (Windows, 64-bit Python 3.11-3.13)
1. Stop your current launcher and server, and back up `Astro\Saved\SaveGames`.
2. Download the source for this release, or `git clone` the repo (the `master` branch is this release).
3. Double-click `run_gui.bat` (first run creates a `.venv` and installs packages).
4. Console page -> Launch options -> set the server folder (the one containing `AstroServer.exe`) -> Start.

Full steps and a checklist are in `TESTING.md`.

## Known gaps
- Not yet exercised against a live server by the project owner; please use the checklist in `TESTING.md`.
- Loose-item counts are estimates from save data; the lag threshold is still being learned.
- No packaged `.exe` yet; this release runs from source via `run_gui.bat`.

See `CHANGELOG.md` for the full list.
