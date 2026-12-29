# CaDence — repo guide

**Name:** CaDence since 2026-12-27 (Ca = calcium, cadence = rhythm); before that
iNeuron-NetSync. The GitHub address is `samuelczk/CaDence` (the old address forwards).
Still under the old name ON PURPOSE: this folder on the lab Mac, and the files shared
byte-for-byte with the lab (two of them mention it in comments). New installs go to
`~/CaDence` / `C:\CaDence`; an install made under the old name is found and used where
it is (both installers, both apps). `CNP_*` variable names are unchanged.

Shareable, CPU-only distribution of the calcium pipeline for OTHER LABS (non-programmers).
Main path: the **one-click install** (`INSTALL_WINDOWS.bat` / `INSTALL_MAC.sh` → `install/`)
builds four pinned conda envs (suite2p, cascade, analysis, gui) in a private Miniforge, and
the GUI's **Analyze my movies** page runs all three stages over a folder of TIFs via
`tools/analyze_folder.py`; **Compare my groups** runs `tools/compare_plate.py`. The Suite2p
modes sit behind "Show advanced tools". `docs/index.html` is the simple web page for
newcomers (GitHub Pages from `/docs`, live at samuelczk.github.io/CaDence; redesigned 2026-12-28 to lead with the app and match its look: one file, no libraries; `docs/img/app_*.webp` are real screenshots of the 0.3.0 Mac app on the example plate, light and dark, so retake them when the screens change; the four older `docs/img/[1-4]_*.png` were removed on 2026-12-29). User guide: `HOW_TO_INSTALL.md` (plain language — keep it that
way). Docker (stages 2–3 only) is a secondary path. Public repo. The full *scientific*
context lives in the parent project's `CLAUDE.md`, not here.

## Layout
- `pipeline/run_pipeline.py` — orchestrator / container entrypoint; routes a recording via its `config.json`.
- `pipeline/config.py` — config validation + route→family/target mapping. **Repo-native, stable.**
- `pipeline/{run_cascade,run_metrics,pipeline_fixes}.py` + `event_analysis_template.ipynb` — the
  **scientific code**, VENDORED from the parent project (see sync boundary).
- `tools/analyze_folder.py` — stages 1→2→3 over a folder of TIFs, each in its own env (found
  via `CNP_CONDA_BASE` or `sys.prefix`); copies workbooks to `<folder>/RESULTS/`. Repo-native glue.
- `tools/batch_suite2p.py` (stage 1) and `tools/apply_cell_rule.py` (stage 1b), both
  mirrored from the parent — keep them **byte-identical** to the lab copies (`cmp` them);
  `tests/test_stage1b.py` is identical in both repos too. `tools/compare_plate.py` = the lab's
  version (quadrant pooling `<well>_s1..s4` → one whole-well value, `--min-active 5` for
  synchrony/burst/team rows) + accepting `<rec>_metrics.xlsx` names; on plates 2354 and 09-28
  it writes the same comparison workbook as the lab tool (0 differing rows, 2026-10-10).
  2026-12-27: lab's row/well groups ported; the only other difference is that the burst row
  names the real movie length (identical wording for 3-min movies).
- `pipeline/run_group.py` (repo-native) pools `<well>_s1..` with the same rules
  (`pool_positions`); keep the two in step. It reads the event-gated STTC rows; until
  2026-12-27 it looked for a retired section name and left synchrony blank.
- `app/` — **the app** (2026-12-27, Mac first; not released; Windows program written, see the end of this bullet): one
  window instead of browser + Terminal. `engine.py` (all logic, plain functions) + `server.py`
  (Python's own http.server on 127.0.0.1, key + header checks; do NOT add a web-server
  package: a fresh `gui` env has none) + `web/` (hand-written screens, no libraries) +
  `mac/` (Swift window, first-open setup that runs `install/install_mac.sh` with `CNP_APP=1`
  behind a progress bar parsed from its `==> N/7` lines — keep that wording — and
  `build_mac.sh` → git-ignored `dist/`). It starts the same tools and writes the same run
  files as `gui/app.py`, so the two interoperate. `tools/viewer_data.py` rebuilds traces and
  firing times for the cell viewer with `pipeline_fixes` and self-checks against the
  workbook. `movie.py` (small playable copy of a movie, `plane0/viewer_movie.bin`), `plate_report.py`
  (one-page HTML report in RESULTS), `queue_runner.py` (waiting list). **2026-12-28
  (branch `app-clumping-platemap`, not merged):** plate map with several labels + plate
  details + "compare one label within one group of another" (`RESULTS/comparisons/<what>/`),
  the clumping number everywhere (`tools/clumping.py`, the lab's measure with identical
  settings and results; repo-native, NOT byte-identical: keep its `SETTINGS` in step with
  the lab copy and raise `VERSION` when they change), and a "Check before filming" page
  with no built-in pass mark. **Later the same day (same branch, uncommitted when written):**
  `tools/trim_start.py` + `analyze_folder.py --skip-start N` (cells found on the whole movie,
  stages 2-3 on a copy with the first N s cut, in `<folder>/<folder> (first N s left out)/`;
  whole-movie results untouched), `tools/paired_compare.py` (same groups across plates, one
  value per plate; and the same wells before/after; it imports compare_plate's `pool_well`
  so the per-well numbers are the same), `tools/figures.py` (graphs as data; slide pictures
  1920x1080; rebuilds a plate comparison's graphs from its Key Numbers sheet). All three are
  repo-native; the lab's own `tools/trim_start_rerun.py` is a different script. Screens:
  "Compare across plates", "Before and after", "Slide pictures".
  **Version 0.2.0 (same branch):** a well can be left out with a reason (`excluded` in the
  plate map file; filtered in `engine.compare/across/series`, never in compare_plate.py),
  `engine.suggest_skip` proposes the seconds to leave out, "Before and after" takes 2 to 8
  time points (`engine.series`; test = first against last), and `figures.py` also writes
  PDF/SVG and a PowerPoint file. That last one added **python-pptx==1.0.2 to the analysis
  env**: pinned in both installers (which also top up an env built earlier) and in
  `self_test.py`; the app pip-installs it on demand into an older install.
  **Version 0.3.0 (2026-12-28):** the same program with a designed look (`app/web/` only:
  movement, frosted bars, bento tiles, skeletons; no `color-mix()` because the Mac window on
  macOS 12 lacks it). Notes: `app/README.md`, "How the screens look and move".
  **Version 0.4.0 (2026-12-29)** = the next three tools, the freeze watcher below, a progress bar that counts each movie once after a freeze restart (`engine.stage1_place`; same rule in `gui/app.py`), and five tries for the CASCADE model download in both installers. The three tools: hints on wells
  that stand out from their own plate (`app/wellcheck.py`; marks NOT yet tried on real
  plates), a methods text written from the result files (`app/methods_text.py`: keep its
  sentences in step with the science code), and "How many plates?" (`app/plan.py`, power of
  the same t-tests the app runs). All three only read results; none changes a number. The first-open setup
  was run for real on 2026-12-27 (self-test passed). `tests/test_app.py` (gui env).
  **Windows:** `app/windows/Launcher.cs` (C# 5, plain ASCII, .NET Framework 4.5 = nothing to
  install) runs `install/install_windows.ps1` hidden with `CNP_APP=1` behind a progress bar
  read from its `==> N/7` / `building <name>` / `STOPPED:` / `INSTALLATION COMPLETE` lines
  (keep that wording), then shows the server in Edge "app" mode and asks it to stop with
  `/call/quit`. `build_windows.sh` builds the `.exe` on a Mac with Mono. **Passed on a real Windows
  on 2026-12-27** (GitHub's Windows machine, job `windows-app` in
  `.github/workflows/install-test.yml`, run 52062866385): built with Windows' own compiler,
  set itself up from nothing in 9 minutes, opened in Edge, and exited when the window was
  closed. Nobody has clicked through it by hand on a PC yet (folder picker, a real analysis).
  Details: `app/README.md`.
- `tools/make_example_movies.py` — the six synthetic movies behind "Use the example movies"
  (row B in sync, row C not). `tests/test_gui.py` (gui env) clicks through the page.
- **Stage 1b — cells by size** (adopted in the parent 2026-10-10): every Suite2p ROI with
  equivalent diameter ≥ the profile's `min_cell_diameter_um` (default 8) is a cell; Suite2p's
  classifier is ignored (always on, at chance on iNeurons, skew-lookup off-by-one). Pixel size
  from the TIF (MetaMorph `spatial-calibration-x`), else the profile's `um_per_px` fallback
  (analyze_folder retries with it only on a missing-calibration error), else a hard failure —
  never guessed. Writes `iscell_suite2p.npy` (backup), `cell_rule.json`; moves now-stale
  CASCADE output to `_stale_pre_cell_rule/`. analyze_folder runs it per recording after
  stage 1 and redoes stages 2–3 when `cell_rule.json` is newer than the workbook. The
  Suite2p-output GUI modes do NOT apply it (they take the user's `iscell.npy` as given).
- **Freeze watcher** (2026-12-29, in the shared `tools/batch_suite2p.py`): stage 1 does its
  work in a second copy of itself and restarts a recording that shows no processor use and
  no change to `data.bin` for 15 minutes (`--freeze-minutes`, 0 = off; `--freeze-retries`
  2). A recording that keeps freezing is a `FAILED  froze repeatedly` row in stage 1's
  SUMMARY, which the app already reads. After a restart the `[i/N]` headings count the
  remaining movies, so the app's progress bar can step back once. `tests/test_stage1_freeze.py`
  (same file in the lab repo). Never seen on a real frozen plate yet.
- **Dark final frames**: batch_suite2p drops ≤5 trailing frames after an abrupt drop
  (`find_dark_tail`), via a trimmed scratch copy; record in `plane0/frame_trim.json`.
- **Detection profiles** (`tools/detection_profiles.py`): built-in JSON in
  `settings/detection_profiles/` (default "Lippmann iNeurons, 10X" = 12 **px**, kept in px on
  purpose: 16.4 µm → 12.009 px, which would count as a different setting and force re-runs;
  "Lippmann iNeurons, 20X" = 24 px at 0.685 µm/px — never pool 10X with 20X);
  user profiles in `<install>/profiles/` (outside the code, so updates keep them). A profile →
  batch_suite2p `--diameter|--diameter-um --cellprob-threshold --flow-threshold --img`.
  batch_suite2p treats a finished recording as done only if its ops.npy detection matches
  (else REDO + removes stale cascade/metrics files), writes `plane0/detection_settings.json`;
  analyze_folder refuses stages 2–3 on mismatched detection and passes `detection_expected`
  to the run_pipeline guard; run_group warns on mixed detection. Defaults reproduce the old
  settings dict exactly (verified) and all lab plates dry-run as done.
- `tools/preview_detection.py` (suite2p env): Suite2p's own `anatomical.select_rois` on a
  meanImg/max_proj built like `detection_wrapper` (no registration, first N frames). On B05 its
  images match Suite2p's (r = 1.0 mean, 0.994 max_proj).
- `install/` — `install_windows.ps1` (must stay ASCII: PowerShell 5.1), `install_mac.sh`
  (both try the CASCADE model download 5 times with a growing pause: its server answered
  "too busy" during a CI run on 2026-12-29; `CNP_RETRY_WAIT` shortens the pause on the Mac),
  `get_mac.sh` (the one-line Mac install: downloads the ZIP and runs `INSTALL_MAC.sh`;
  `CNP_ZIP_URL=file://…` tests it without GitHub), `self_test.py`. Version pins live in BOTH installers AND `self_test.py` EXPECTED — change
  all three together. They equal the parent project's verified envs.
- `docker/` (Dockerfile, `bake_models.py`, `run.sh`/`run.bat`, README — the image is NOT
  published; users must build it), `envs/` (Docker/manual only — NOT used by the
  installers), `settings/pipeline_settings.npy`, `examples/`, `docs/` (`TECHNICAL_README.md`
  = the old long README).

## Sync boundary (important)
The scientific code is maintained in the parent project and MIRRORED here — do not diverge it in
this repo. The orchestrator calls fixed signatures: `run_cascade(plane0, family, fps, ...) -> plane0`
and `run_metrics(plane0, cfg) -> out_path`. Pure-internal rewrites need no glue change; only
input/output **contract** changes touch `config.py` / `run_pipeline.py`. When updating science
code, port the FINALIZED parent version, then re-run the acceptance test.

## Don't break
- `install/self_test.py` must pass on a real install (it also runs the planted-structure test
  and a synthetic TIF through all 3 stages). `.bat` files are stored CRLF (`.gitattributes`).
- `examples/acceptance_test.sh` MUST pass — planted synthetic structure → active cells, STTC z>3,
  a network burst, provenance stamp, and **no `RUNID` placeholder junk**. Run it after any change.
- Notebook instantiation handles `cell["source"]` as str OR list and HARD-FAILS if the
  `RUNID_metrics` placeholder survives. Keep that guard (a silent no-op once wrote junk files).
- Every run emits `*_metrics.PROVENANCE.txt`; `cascade_meta.json` records the true model + rate
  (family derived from the model name, not the requested flag).
- No GPU needed. `envs/cascade.yml` is pinned — **TF 2.15 requires numpy<2** (load-bearing).
- **Cellpose (inside Suite2p detection) uses a GPU whenever `cellpose.core.use_gpu()` says one
  works**, ignoring Suite2p's `torch_device`: MPS on Apple Silicon; never on the Windows install
  (CPU torch). B05 1024²: MPS 434 vs CPU 435 cells, 99.1% pixel overlap; CPU ~40 min vs MPS
  1–2 min. GitHub's macOS runner has a broken virtual MPS (0 cells), so the workflow patches
  `cellpose.core._use_gpu_torch` there only. Measured Mac throughput: 64 × 3-min recordings
  in 5 h 51 min (M2 Pro). Keep HOW_TO_INSTALL.md's timing table in line with these.
- `settings/pipeline_settings.npy` is the canonical Suite2p detection config (Cellpose, `img='meanImg'`,
  diameter 12) — the ONLY guard that users' stage-1 detection matches ours. Keep it shipped.

## Routing
CASCADE is **GECI-only**: jGCaMP8s→`GC8s`, jGCaMP8f→`GC8f` (family must match the indicator; the
generic `Global` under-calls). Fluo-4 (dye) → dF/F0, no CASCADE. See `config.example.json` + `docs/`.
