# Testing AstroLauncher GUI (first test build)

## 0. Before you start
- Stop your current (stock) AstroLauncher and the Astroneer server. Two launchers can't share the server and ports.
- Back up `D:\AstroneerServer\Astro\Saved\SaveGames` (copy the folder somewhere) just in case.

## 1. Get the code
Download or `git clone` the repo into a folder that is **not** inside the server folder, then check out the exact build you were given:

```
git checkout <commit hash from the message>
```

(The branch tip may contain newer, untested work. The commit hash is the build that was verified.)

## 2. Run
Double-click `run_gui.bat`. The first run creates a `.venv` and installs packages (a few minutes, needs internet).
Then in the window: Console page -> Launch options -> Server path = `D:\AstroneerServer` -> press Start.
(The launcher reads/writes `Launcher.ini` in the server folder, the same one your stock launcher uses.)

Windows may ask to allow Python through the firewall the first time. Allow it on private networks.

## 3. What to check (tell me yes/no for each, plus anything odd)
1. Console shows launcher output and the server reaches "Server ready!".
2. Overview shows: Running, players n/max, FPS, uptime, CPU/RAM; the players table fills when someone joins.
3. **Stop** button: console shows "GUI requested a stop" then a clean shutdown. No leftover `AstroServer` process in Task Manager.
   **Save check:** note the time, press Stop, then look at the newest file in `D:\AstroneerServer\Astro\Saved\SaveGames`. Did its modified time update at the stop? (This tells us whether the server writes a final save on shutdown.)
4. **Restart** button works end to end.
5. **World** page:
   - After the first save is read, the counts and "Nuggets by mineral" fill in. The first time you open it you may see "Backfilling history (n/12)..." while it reads your older saves and backups; the trend chart fills in with past points.
   - **Refresh now** triggers a save and the numbers update.
   - **Mark lag now** adds a dashed line to the chart.
   - Loose-item numbers are **estimates** from the save file. Please check whether the number rises when you arrive on a new planet and drops after you put items into storage.
6. **Close the window while the server runs:** it should ask whether to stop the server and close. Choosing "Stop and close" saves and stops the server and exits. Cancel keeps everything running.
7. Players and Settings pages are placeholders ("Coming soon") in this build.

Your data: the World history is kept in `D:\AstroneerServer\AstroLauncherGUI\history.sqlite`. Nothing is sent anywhere; alerts stay on this PC and are off by default.

## If the install fails
If pip says `No matching distribution found for PySide6-Essentials`, your Python is too new for it. Install Python 3.13 from python.org (keep "Add to PATH" ticked), delete the `.venv` folder, and run `run_gui.bat` again (it prefers 3.13/3.12/3.11 automatically). If an install is interrupted, just run `run_gui.bat` again; it repeats the install until it finishes.

## If something fails
Copy the console text and the last lines of the window, plus what you clicked, and send them over. The launcher's own logs are in `D:\AstroneerServer\logs` (`server.log` and `debug.log`).
