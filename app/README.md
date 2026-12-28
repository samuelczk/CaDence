# The app

One window instead of a web page in a browser and a Terminal window. The science is
untouched: the app starts the same tools (`tools/analyze_folder.py`, `tools/compare_plate.py`,
`tools/preview_detection.py`) in the same four environments as the one-click install, and
writes the same files. A folder analyzed in the app opens in the older page (`gui/app.py`)
and the other way round.

| File | What it is |
|---|---|
| `engine.py` | Everything the app can do, as plain functions (open a folder, check it, start and stop a run, read results, compare groups, cell settings). No web code. Raises `Problem` for things the person can fix. |
| `server.py` | A small web server on this computer only (127.0.0.1) that hands the engine's functions to the window. Uses only what Python ships with: a freshly built `gui` environment has no web-server package (the first real setup, 2026-12-27, showed `tornado` is not there). |
| `movie.py` | Makes a small copy of a recording's movie for playing it under the outlines: reads the raw `.tif` files again, lines the frames up as the cell finding did, and keeps two small pictures per frame ("as filmed" and "only what changes") in `plane0/viewer_movie.bin`. Made on the first Play; safe to delete. |
| `plate_report.py` | The one-page report (`RESULTS/<folder>_report.html`): the plate's details, one small plate per label of the plate map, comparison graphs, how clumped the groups are, every recording with its cautions. One file with everything inside, so it can be e-mailed or printed to PDF. It only repeats numbers from the workbooks and from `RESULTS/clumping`. |
| `queue_runner.py` | Works through the waiting list (`<install>/app_queue.json`): starts the next folder when no analysis is running, also while the window is closed. |
| `web/` | The screens: `index.html`, `app.css`, `app.js`. Hand-written, no libraries, nothing loaded from the internet. |
| `mac/main.swift` | The Mac window. First open: runs `install/install_mac.sh` behind a progress bar. Every open: starts `server.py` and shows it. |
| `mac/setup.html` | The first-open setup page. |
| `mac/make_icon.swift` | Draws the icon, so no picture file is kept in the repo. |
| `mac/build_mac.sh` | Builds `dist/CaDence.app` and the `.dmg` people download. |
| `windows/Launcher.cs` | The Windows program (`CaDence.exe`). First open: runs `install/install_windows.ps1` behind a progress bar. Every open: starts `server.py` and shows it in a window of its own. The pipeline's code travels inside the `.exe`. |
| `windows/build_windows.sh` | Builds the `.exe` and a ZIP to hand out, on a Mac or Linux machine that has Mono. |
| `windows/build_windows.bat` (+ `.ps1`) | Builds the same `.exe` on Windows, with the C# compiler that is part of Windows. |
| `windows/icon.ico`, `web/icon.png` | The icon (made from the Mac icon), for the `.exe` and for the window's title bar. |
| `windows/READ_ME_FIRST.txt` | The short note that goes into the ZIP beside the `.exe`. |
| `VERSION` | The app's version number. |

Also part of it: `tools/viewer_data.py` (analysis environment) rebuilds each cell's trace,
firing times and the pair-by-pair togetherness scores for the cell viewer with the
pipeline's own functions, and checks them against the workbook (firing counts and each
cell's average togetherness must agree, or the screen says so).

`tools/clumping.py` (2026-12-28) measures how clumped the cells are, from each recording's
average picture. Run on a folder it writes `RESULTS/clumping/` (`clumping.json`, one red
overlay and one see-through mask per recording, a contact sheet); with `--into <workbook>`
it also adds the clumping rows, tests, graphs and notes to a comparison workbook. Its
measuring part needs only numpy and scipy, so the engine imports it directly (`gui`
environment) for the check of one picture; the folder run goes through the `analysis`
environment. It is the lab's `tools/clumping.py` with the same settings: on ten recordings
both gave identical masks and numbers (2026-12-28). A change of the settings there has to be
copied here, with `VERSION` raised so kept results are measured again.

## What the screens do

- **Analyze my movies**: check a folder, start, stop, continue; progress per movie with the
  time left; a waiting list when another folder is already running; the Mac is kept awake
  (`caffeinate`) until a run ends; drag a folder onto the window to open it; the Dock icon
  bounces and a sound plays when a run ends.
- **Look at the cells**: the whole plate at a glance (coloured by any key number, one small
  square per filmed place of a well); per recording, the outlines on the picture, a cell's
  trace, all cells at once, the movie playing under the outlines, lines between cells that
  fire together, and plain-word cautions (too few active cells, no cells, short movie, dark
  frames left out, pixel size taken from the cell setting, many more firings in the first
  30 seconds). Every picture can be saved to `RESULTS/pictures/`. **Clumping**: a "cells in
  clumps" number per recording (a tile, a column, a way to colour the plate) and a "mark the
  clumps" box that lays the red patches over the picture. The plate view also shows each
  well's group as a coloured stripe.
- **Compare my groups**: a plate map with up to six **labels** (Genotype, Coating,
  Treatment, ...), each sorting the wells into up to four groups, plus optional details of
  the plate (filming date, batch, days in culture, notes). A comparison takes the groups of
  one label on every well, or only on the wells of one group of another label. The map is
  saved as it is edited (`RESULTS/_app_groups.json`, which an older app can still read) and
  can be copied from another plate. The first label on every well writes
  `RESULTS/<folder>_plate_comparison.xlsx` as before; every other comparison gets its own
  folder under `RESULTS/comparisons/`, so none replaces another. Each comparison also gets
  the clumping rows and a "Compared by / Plate map / Plate" block in the workbook's Notes.
- **Check before filming** (under Tools): one picture or a few seconds of movie of a well
  -> the share of its cells in clumps, the clumps marked on the picture, and a plot of that
  number against the recordings already analyzed at the same magnification (their share of
  firing cells, togetherness, or cells found). There is deliberately **no built-in pass
  mark**; the person can type their own limit, kept in `app_state.json`. The pixel size is
  read from the TIF, else asked for; never guessed.
- **Cell settings**: built-in and own settings, with a preview of the outlines.

Cautions state facts already in the results; none of them changes a number. The lines
between cells show the pair scores above a chosen level. They are not the workbook's
statistical test of connections (that one uses random shuffles and is not redone here).

## Build and try (Mac)

```bash
bash app/mac/build_mac.sh
```

gives `dist/CaDence.app` and `dist/CaDence-<version>-mac.dmg` (`dist/` is
git-ignored). Needs only Apple's command-line tools; nothing is downloaded. The first time
the app is opened it offers the one-time setup (about 6 GB, into `~/CaDence`); a Mac
that already has the one-click install skips the downloads and only runs the self-test.

To work on the screens without building anything, run the server by hand and open the
address it prints in a browser:

```bash
CNP_CONDA_BASE=~/CaDence/conda ~/CaDence/conda/envs/gui/bin/python app/server.py
```

Tests: `python tests/test_app.py` with the `gui` environment's Python (no data, no network).
With `CNP_APP_TEST_FOLDER=<an analyzed folder>` and `CNP_CONDA_BASE=<install>/conda` it also
opens every recording there and checks firings and pair scores against the workbooks.

Checked on 2026-12-27 on one Mac: the first-open setup from nothing (about 20 minutes,
4.1 GB, self-test passed), then the example movies analyzed, viewed, played and compared
inside the built app. Not checked: real plates, another person's Mac. For Windows see below.

## Windows

```bash
bash app/windows/build_windows.sh
```

gives `dist/CaDence.exe` (under 1 MB) and `dist/CaDence-<version>-windows.zip`.
The `.exe` is plain .NET Framework 4.5 code, which every Windows 10 and 11 already has, so
a person installs nothing first, and it can be built on a Mac. On Windows itself,
`app\windows\build_windows.bat` builds it with nothing installed.

How it differs from the Mac app:

- **The window is Microsoft Edge in "app" mode** (one page, no address bar or tabs, its own
  profile folder in the person's private `%LOCALAPPDATA%\CaDence\app_window`, so it
  never mixes with their browsing and no other account on the PC can read it).
  Edge is part of Windows 10 and 11; Chrome is used if Edge is missing; with neither, the
  page opens in the usual browser and a small window stays up to close the program.
  Windows has no built-in web view that a small program can use without shipping more files.
- **Closing the window ends the program.** The launcher asks the server to stop
  (`/call/quit`; Windows has no polite stop signal). An analysis that is running goes on.
- **The setup** runs `install/install_windows.ps1` hidden, with `CNP_BASE`, `CNP_APP=1` and
  `CNP_APP_EXE` set; the installer then copies the `.exe` into the install folder and points
  the Desktop shortcut at it. The progress bar is read from the installer's own lines
  (`==> N/7`, `building <name>`, `STOPPED:`, `INSTALLATION COMPLETE`): keep that wording
  (`tests/test_app.py` checks it).
- **Not on Windows:** dragging a folder onto the window, and the taskbar icon does not
  flash when a run ends (the window's title changes and a short tone plays instead). The
  folder dialog is the one Python brings.
- **The setup window is a little soft** on screens set to 125% or more: Windows enlarges it
  itself. Making it sharp means scaling its layout by hand, which should wait until it can
  be looked at on a Windows screen.
- **Not signed.** Windows shows "Windows protected your PC" the first time (More info, then
  Run anyway). Signing needs a paid certificate.

`Launcher.cs` must stay plain ASCII and plain C# 5 (the compiler inside Windows knows nothing
newer). For checks without any window: `--check` (start the server on the existing install,
talk to it, stop it; writes `<install>\app_check.txt`), `--parse-log <file>`, `--extract
<folder>`, `--setup-auto` (the first-open setup with nobody clicking).

**State on 2026-12-27: passed on a real Windows, with nobody clicking.** GitHub's Windows
machine (job `windows-app` in `.github/workflows/install-test.yml`, run 52062866385) built
it with the compiler that is part of Windows, ran its first-open setup from nothing (9
minutes there, self-test passed), found the copied program and the Desktop shortcut, ran
its check, opened it in Edge, closed the window and saw the program and its server exit.
The job uploads pictures of the screen and the logs. The first run found one real fault:
started from PowerShell 7, the program handed that shell's module list to Windows' own
PowerShell, which then could not unzip (fixed: the variable is removed). Also checked with
Mono on the Mac: it compiles with no warnings, unpacks its code correctly, follows the
installer's lines, and against a real install starts, talks to and stops the server. An
independent read of the code found three faults, all fixed (text cut off at enlarged
display scaling, the window's profile in a folder other accounts could read, a silent exit
when Edge would not open). **Not checked: a person clicking through it on a PC** (the
folder dialog, a real analysis, a display set to 125% or 150%).

## How the window and the server trust each other

The server listens on 127.0.0.1 only, on a free port. The window makes a random key, gives
it to the server when starting it, and sends it once when loading the page; after that it
is a cookie the page's own scripts cannot read. Every call also needs a header that a plain
web form cannot send, and the server refuses any address other than this computer. It
serves pictures only from folders the person opened in the app, or from the install.
On Windows the key is on Edge's command line, and in the history of the window's own Edge
profile, where other programs of the same Windows user could read it; such programs can
already read that user's files, so this gives nothing away to them. Other accounts on the PC
cannot: the profile is in the person's private folder, not in the install. (The install
folder itself, `C:\CaDence`, is like any folder a normal user makes on `C:`: other
accounts on that PC can read and change it. That was already so for the one-click install,
and it is what lets several people share one install.)

## Not done yet

- **Windows.** The engine, server and screens are the same on Windows; what is missing is
  the window program and the first-open setup around `install/install_windows.ps1`. It has
  to be built and tried on a Windows PC.
- **Check before filming on real stills.** Tried on single frames and short movies made
  from the average pictures of four real recordings with camera-like noise added (within
  1 to 4 percentage points of the whole-movie number); not yet on a picture taken at the
  microscope before filming. A dropped file still opens its folder, not the check.
- **Clumping on a well's edge.** A bright well edge counts as a clump. The screens say so
  and show the patches, but nothing masks the edge out.
- **Clumping at 20X.** The measure was tuned on 10X pictures; at 20X fibre bundles and big
  neurons get called clumps (the lab's own finding). Help says so; nothing corrects for it.
- **Signing.** The Mac app is signed "ad hoc". A Mac that downloaded it shows a warning,
  and the person has to allow it once in System Settings > Privacy & Security. Removing the
  warning needs an Apple Developer ID.
- The app's code updates itself from a newer app; the environments do not. A change of the
  version pins still means running the installer again.
