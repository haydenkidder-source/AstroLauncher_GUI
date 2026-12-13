# Testing AstroLauncher GUI (first test build)

## 0. Before you start
- Stop your current (stock) AstroLauncher and the Astroneer server. Two launchers can't share the server and ports.
- Back up `D:\AstroneerServer\Astro\Saved\SaveGames` (copy the folder somewhere) just in case.

## 1. Get the program (pick one)

**A. The EXE (no Python needed) - recommended.**
1. On GitHub open the repo's **Actions** tab -> the newest green **Build Windows EXE** run for `master` (or the dev branch).
2. At the bottom, under **Artifacts**, download **AstroLauncherGUI-windows** (about 57 MB, you must be logged in to GitHub).
3. Right-click the zip -> Extract All into a folder that is **not** inside the server folder (for example `C:\AstroLauncherGUI`). Keep `AstroLauncherGUI.exe` and `AstroLauncher.exe` together.
4. Double-click `AstroLauncherGUI.exe`. Windows may say "Windows protected your PC" (the file is not code-signed): More info -> Run anyway. Antivirus programs sometimes flag programs built with PyInstaller; add an exception for the folder if it does.

**B. From source (needs Python 3.11-3.13, 64-bit).** The `master` branch is the v1.9.0 release (the version is in `cogs/utils.py`):

```
git clone https://github.com/haydenkidder-source/AstroLauncher_GUI.git
cd AstroLauncher_GUI
```

If you already have the folder: `git pull` on `master`. Then double-click `run_gui.bat`. The first run creates a `.venv` and installs packages (a few minutes, needs internet).

## 2. Run
In the window: Console page -> Launch options -> Server path = `D:\AstroneerServer` -> press Start.
(The launcher reads/writes `Launcher.ini` in the server folder, the same one your stock launcher uses.)

Windows may ask to allow the program through the firewall the first time. Allow it on private networks.
Your server folder is remembered for next time. The launcher uses the same `Launcher.ini` as your stock launcher, so keep `DisableWebServer` off and the web port at its default (the GUI reads player counts, FPS and the player table from the launcher's local web API).

## 3. What to check (tell me yes/no for each, plus anything odd)
1. Console shows launcher output and the server reaches "Server ready!".
2. Overview shows: Running, players n/max, FPS, uptime, CPU/RAM; the players table fills when someone joins.
3. **Stop** button: console shows "GUI requested a stop" then a clean shutdown. No leftover `AstroServer` process in Task Manager.
   **Save check (important, not yet verified on Windows):** in the game, make an obvious change (place or move something), then press Stop right away, then Start again and join. Is the change still there? Also note whether the newest file in `D:\AstroneerServer\Astro\Saved\SaveGames` got a new modified time at the stop (an autosave could also explain a new time, so the in-game change is the real test).
4. **Restart** button works end to end.
5. **World** page:
   - After the first save is read, the counts and "Nuggets by mineral" fill in. The first time you open it you may see "Backfilling history (n/N)..." while it reads your older saves and backups (N depends on how many you have, up to 100); the trend chart fills in with past points.
   - **Refresh now** asks the server to save (only when it is running and ready) and then reads the newest save file; with the server stopped it just re-reads the newest file on disk.
   - **Mark lag now** adds a dashed line to the chart.
   - Loose-item numbers are **estimates** from the save file. Please check whether the number rises when you arrive on a new planet and drops after you put items into storage.
6. **Close the window while the server runs** (use the GUI window's own close button; closing the black console window behind it ends everything immediately, the same as with the stock launcher): it should ask whether to stop the server and close. Choosing "Stop and close" saves and stops the server and exits. Cancel keeps everything running.
7. Players and Settings pages are placeholders ("Coming soon") in this build.

Your data: the World history is kept in `D:\AstroneerServer\AstroLauncherGUI\history.sqlite`. The World page and its alerts stay on this PC (alerts are off by default). The launcher itself still talks to the Astroneer/PlayFab services as the stock launcher does.

## If the install fails
If pip says `No matching distribution found for PySide6-Essentials`, your Python is either too new or a 32-bit install. Install **64-bit** Python 3.13 from python.org (keep "Add to PATH" ticked), delete the `.venv` folder, and run `run_gui.bat` again (it prefers 3.13/3.12/3.11 automatically). If an install is interrupted, just run `run_gui.bat` again; it repeats the install until it finishes.

## If something fails
Copy the console text and the last lines of the window, plus what you clicked, and send them over. The launcher's own logs are in `D:\AstroneerServer\logs` (`server.log` and `debug.log`).
