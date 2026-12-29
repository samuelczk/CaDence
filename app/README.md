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

Three more tools came on 2026-12-28, all repo-native (the lab has no copy to keep in step):

- `tools/trim_start.py` + `tools/analyze_folder.py --skip-start SECONDS`: **leave out the
  first seconds of every movie**. Cells are found on the whole movie as always; then a copy
  of each recording with its traces cut is made in `<folder>/<folder name> (first N s left
  out)/<recording>/suite2p/plane0/` (marker `TRIMMED_START.json`), and stages 2-3 run on the
  copy. The whole-movie results are not touched. The copies open in the app as a folder of
  their own, which starts with the whole movies' plate map. A copy is rebuilt when its
  recording's cell list or traces changed; a folder without the marker is never deleted.
  `app/movie.py` starts the small movie at the same frame (`ops["trimmed_start_frames"]`).
- `tools/paired_compare.py` (analysis environment): comparisons where every sample has a
  partner. **Plates**: the same groups on several plates, one number per plate and group
  (the mean of that group's wells), paired t-test across plates (3 or more). **Change**: the
  same wells in two folders, after minus before per well, a paired t-test per group and a
  Welch test between two groups' changes. With **more than two folders** (a series of time
  points, up to 8) every time point is drawn and listed on a "Per time point" sheet, and
  the tests compare the first time point with the last. It reads the per-well numbers exactly as
  `compare_plate.py` does (it imports `pool_well` and friends; checked: 25 rows, 0
  differences against a comparison workbook) plus the clumping numbers. A difference that is
  the same in every pair is reported, not tested. Writes a workbook, `graphs/` and
  `figures.json`.
- `tools/figures.py` (analysis environment): a graph as data (`dots` or `paired`), drawn
  small for the screens and at **1920 x 1080 for slides** (1 to 3 per slide, optional
  heading, white or see-through). `from_workbook()` rebuilds a plate comparison's graphs
  from its "Key Numbers" sheet with the same Welch test, so slide pictures need no rerun.
  On slides the names of the lines go in one row under the graphs. `--pptx` also writes a
  **PowerPoint file** of the slides (python-pptx, pinned in both installers and
  `install/self_test.py`): the picture fills each slide, the heading is a text box that can
  be edited, and the slide's notes say what each graph tested. `--paper FOLDER` saves each
  graph on its own as **PDF and SVG** with text kept as text. Names under a graph shrink,
  then slant, so many time points never overlap.
- **A well left out on purpose** is kept in the plate map file under `excluded`
  (`{well: reason}`). It stays in its group, but `engine.compare`, "Compare across plates"
  and "Before and after" drop it before any number is made, and every workbook's Notes sheet
  names it with its reason. `tools/compare_plate.py` itself is not changed.
- `engine.suggest_skip` / `engine.fade_end`: **how many seconds to leave out**, read from
  the firing times of the results already there. A movie counts as starting with a burst by
  the same rule as the caution on the plate view (first 30 s at twice the later rate, at
  least 20 firings, movie at least 90 s long); the burst ends at the second by which 90% of
  the firings above the usual rate have happened. The suggestion covers nearly all the
  affected movies, plus a margin, rounded up to 5 s, at most 60.

## What the screens do

- **Analyze my movies**: check a folder, start, stop, continue; progress per movie with the
  time left; a waiting list when another folder is already running; the Mac is kept awake
  (`caffeinate`) until a run ends; drag a folder onto the window to open it; the Dock icon
  bounces and a sound plays when a run ends. Under "More options": **leave out the first
  seconds of every movie** (for movies that fade fast at the start); the check says what
  will happen per movie, and the run ends with a button that opens the folder of copies.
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
  **Leave out**: a tool under the groups marks a well that went wrong (out of focus, no
  cells, a bubble) with a reason; it is struck through on the map, greyed on the plate view,
  and named on the report and in the workbooks.
  **Slides and figures**: tick graphs of a comparison and save them at slide size into a
  `slides` folder next to its workbook, with a PowerPoint file of them if wanted, and as
  PDF and SVG into `figures for papers`.
- **Compare across plates** (under Tools): tick analyzed plates that have a plate map, pick
  the label (and optionally "only wells where ..."), and get one line per plate on every
  graph, a sentence such as "KCNT1 is lower than WT on all 3 plates", every measure in a
  table, a workbook and slide pictures. It warns when plates differ in magnification, in
  detection settings or in how much of the start was left out, and when two plates have the
  same batch written in their plate details. Results are kept in
  `<install>/Across plates/`.
- **Analyze my movies**, under "More options": next to the box for leaving out the first
  seconds, **Suggest a number** looks at when the cells fired and proposes one.
- **Before and after** (under Tools): two or more analyzed folders of the same wells, in
  order of time, each with a short name of its own (Before, After, Day 21, ...), matched by
  well name; all wells together or each group of a label on its own (with a test of whether
  the groups changed differently). Results are kept in the last folder under
  `RESULTS/before and after/`. The page says that time alone changes a culture and that
  cells are found afresh in each movie, so the numbers are per well, not per cell.
- **Check before filming** (under Tools): one picture or a few seconds of movie of a well
  -> the share of its cells in clumps, the clumps marked on the picture, and a plot of that
  number against the recordings already analyzed at the same magnification (their share of
  firing cells, togetherness, or cells found). There is deliberately **no built-in pass
  mark**; the person can type their own limit, kept in `app_state.json`. The pixel size is
  read from the TIF, else asked for; never guessed.
- **Hints on wells that stand out** (`wellcheck.py`, `engine.suspects`; released in 0.4.0):
  every recording is set against the rest of its own plate, from numbers the analysis
  already wrote plus two averages of Suite2p's brightness traces. Four hints: cells that
  barely stand out from the ring around them (hazy or out of focus), far fewer cells, much
  smaller flashes, and a network burst in the first 5 s of a movie whose cells are fading.
  "Far below" = under a share of the plate's middle value AND more than 3 robust spreads
  under it, with at least 6 recordings. They join the `!` marks and "Worth knowing", and
  "Compare my groups" lists them with a **Leave out** button that fills in the reason.
  Nothing is ever left out by the program.
- **Methods text** (`methods_text.py`, `engine.methods`; button on the whole-plate view and
  next to a comparison): the paragraphs for a paper's methods section, written from what
  the folder's files record (`detection_settings.json`, `cell_rule.json`,
  `cascade_meta.json`, each workbook's Summary and Provenance sheets, the plate map, the
  clumping file), with the papers to cite and a list of what only the person knows. A
  sentence is written only when its fact was found. The fixed counts that are not in any
  result file (500 and 200 surrogates, the 99th percentile) are read from the notebook
  template and written only when the recordings' `template_sha256_12` matches the
  installed template. Saved as `RESULTS/methods.txt`. **When the science code changes what
  a step means, change the sentence in `methods_text.py` in the same pull request.**
- **How many plates?** (under Tools; `plan.py`, `engine.plan`): starts from a saved
  comparison across plates (plans plates, paired t-test), a comparison on one plate (plans
  wells per group, two-sample t-test) or typed numbers, and gives the fewest that find the
  difference 4 times out of 5 at p < 0.05, a "to be safe" count with the spread at its
  80% upper limit, and a small curve. A box per measure plans for another difference.
- **Cell settings**: built-in and own settings, with a preview of the outlines.

Cautions state facts already in the results; none of them changes a number. The lines
between cells show the pair scores above a chosen level. They are not the workbook's
statistical test of connections (that one uses random shuffles and is not redone here).

## How the screens look and move

The look lives in `web/app.css`; the rules of the house are at its top. In short:

- **Readable first.** Text is at least 4.5:1 against what it sits on, in light and in dark.
  Everything that can be clicked shows where the keyboard is. A colour never carries a
  meaning alone: notes have a sign, a chosen card has a tick.
- **Frosted bars.** The side bar is a floating frosted panel and the top bar is frosted
  with the page scrolling under it (the look of macOS 26, kept subtle). A computer set to
  show less see-through, or a browser that cannot frost, gets solid bars.
- **Movement with a reason.** A page change fades the old page out and lets the new one
  rise in; the side bar's highlight is one piece that slides (`go`, `entrances`, `placePill`
  in `web/app.js`). Every redraw builds the page anew, so `born` remembers when each part
  first appeared and a redraw in the middle of an entrance carries it on. It is done by hand
  and not with the browser's View Transitions, which the Mac window lacks on macOS 12 to 14.
  A computer set to reduce motion gets none.
- **Tiles of different sizes** for one recording's numbers (`bento`), with a ring for the
  share of cells that fired and a bar for togetherness. Both only repeat a number that is
  written next to them.
- **Skeletons** (`skel`): the grey outline of what is about to appear, with the words that
  say what the program is doing still above it.
- **A narrow window** (under 880 px) folds the side bar to its signs.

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

- **The new look in the real windows.** The look and movement of 2026-12-28 were checked
  in a Chromium browser pane (light, dark, narrow) and in the Mac app's own window on
  macOS 26, in dark, on four screens (a test build with `--base`, pictures taken with
  `CNP_TEST_PICTURE`). Not yet: the Mac window in light, a Mac older than macOS 26 (the
  stylesheet avoids `color-mix()` for macOS 12, but nobody has looked), and Windows by
  hand (GitHub's Windows machine opens it and takes pictures). Released as 0.3.0.
- **Windows by hand.** The Windows program builds and set itself up on GitHub's Windows
  machine (2026-12-27); nobody has clicked through it on a PC yet. The three tools of
  2026-12-28 were tried on a Mac only (in a browser pane, and on 2026-12-29 in the built
  0.4.0 Mac app's own window: plate view with hints, methods text, "How many plates?").
- **The hints on wells were never tried on a real plate.** Their marks (0.8x, 0.25x, 0.5x
  of the plate's middle value; a burst within 5 s with 10% fading) were chosen by
  reasoning on 2026-12-28 with the raw movies away, and checked only on made-up numbers
  and on a copy of the example movies with one well made hazy by hand. Try them on the
  September and November plates before trusting which wells they point at, and change the
  marks in `wellcheck.py` if they point at too many or too few.
- **The methods text was read against the code, not by a second person.** It was written
  from the notebook template and `pipeline_fixes.py` as they are in this repo; nobody who
  writes methods sections has read it yet. The Suite2p and Cellpose versions it names are
  the installed ones, not ones recorded at the time of the run.
- **"How many plates?" is a planning guide.** The arithmetic agrees with textbook values
  and with a simulation, but it plans each measure alone, assumes bell-curve scatter, and
  starts from a difference that few plates tend to overstate. The screen says all of this.
- **The 2026-12-28 tools on real plates.** Tried on the example movies and on copies of
  them (three "plates", whole movies against movies with 10, 15 and 20 s left out). Not yet
  on a plate filmed in four places per well (`_s1`..`_s4`), not on a real drug experiment,
  and not on real repeat plates. The same holds for the additions of the evening of
  2026-12-28 (wells left out, a series of time points, PDF/SVG and PowerPoint output). A paired test on 3 or 4 plates only finds large, consistent
  differences; the screens say so.
- **The PowerPoint file** has been read back by python-pptx and drawn by LibreOffice; it has
  not been opened in PowerPoint or Keynote themselves. Its graphs are pictures (the numbers
  cannot be edited in PowerPoint); only the heading is text.
- **An install made before 0.2** has no PowerPoint writer. The app adds it by itself the
  first time a PowerPoint file is asked for (needs the internet once); that path is covered
  by a test with a pretend download, not by a real old install.
- **Suggest a number** was tried on made-up firing times only: the example movies are
  shorter than 90 s, too short for it to judge, and no real plate was at hand.
- **A series of time points** tests the first against the last only; there is no test of a
  trend across all of them.
- **Before and after** matches wells by name only. It cannot follow one cell from the first
  movie to the second.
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
