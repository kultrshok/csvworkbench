# CSV Workbench: ai-readme

The handbook for a session changing this code without the conversation it was built in. Read it, then README.md. Update both and VERSION in the same pass as any change.

## 1. Rules that apply here

- **Anonymous and unbranded.** No names, handles, emails, employer names, machine names or drive letters in code, comments, docs, tests or commits. Sample data is made up.
- **Exception:** report PDFs do carry the username of the person who builds them, under the title and as the author property. It's a work requirement, so never remove it. It applies to the output, not to anything in the repo.
- **Complete bundle, nothing to install.** The tool ships as a zip with its own Python in `runtime\` (built by `tools/Build-Bundle.ps1`). It must run on a machine with nothing extra installed and no admin rights. The launcher uses `runtime\pythonw.exe -E -s` when it's there.
- **Offline, no Node.js.** No network use of any kind, including setup: the launcher sets `PIP_NO_INDEX=1` and `PIP_FIND_LINKS=wheels`, and stops if Python 3.12+ isn't installed instead of letting `Setup-Python.ps1` download it. Never add Node.js, npm or any package that needs the internet. Tests never touch the network.
- **Pinned packages with hashes** for Windows 64-bit, Python 3.12 and 3.13. Only Pillow (charts) and reportlab (PDF) are used; the engine is standard library only.
- **Hostile input.** Size limits on everything, no eval, commands as argument lists, plain-text matching only (never a user pattern), numbers from settings and fields clamped, CSV cells defused on export.
- **Never overwrite without asking**; `.bak` of what was there.
- Tabs, camelCase, comments on their own line, `.cmd` files CRLF, `Setup-Python.ps1` UTF-8 with BOM and CRLF. Keep lines marked `hand-edited, keep`. Change only the lines needed.
- Versions are x.y.z, each place 0 to 9. Bump `VERSION`, `VERSION` in `csv_engine.py` and the README header together.

- **Every error is trapped and logged** (`crash_log.py`): `record()` in each except block that isn't plain control flow, `explain()` for what the person sees. Never `except: pass` on a real failure.

## 2. Design intent

- Two stacked tables: imported data on top, the new CSV below. Drag and drop or buttons.
- Repairs are automatic but never silent: each one is an `Issue` with before and after text. A guess is flagged `check` (orange), a sure fix `fixed` (green). When unsure, keep all the text.
- What a table shows is what it saves.
- The report output stays inside what `md_to_pdf.py` reads.

## 3. File map

| File | Role |
|---|---|
| `tools/csv_engine.py` | Reading, repair, epoch, `Table` (merge), `View` (order, filter, sort, search), `dedupeRows`, `chartData`, `exportCsv`, `buildMarkdown`, `writeSafely` |
| `tools/blend.py` | Header patterns, `Linker` (what links the files), `blendRows()` -> `Blend`, `saveDifferences` |
| `tools/chart_draw.py` | `drawChart(spec, data, size)` -> Pillow picture; `pngBytes()` |
| `tools/grid.py` | `Grid`: canvas table that draws only visible cells; selection, dragging, resizing, in-place edit |
| `tools/csv_workbench.py` | `App` (window, jobs, undo, menus), `ChartPanel`, `Popup` |
| `tools/crash_log.py` | `install(app)`, `record(where, error)`, `explain(error)`, `watch(root, show)`, `run(app, main)`. **Identical copy from Report Prep** |
| `tools/md_to_pdf.py`, `tools/pdfdoc.py` | Report builder. **Identical copies from Report Prep**: change them there and copy them here |
| `tools/Setup-Python.ps1` | Python and package setup; copy of the shared one, unchanged (the launcher makes it offline) |
| `tools/Build-Bundle.ps1` | Builds `dist/CsvWorkbench-<version>-win64.zip`: portable CPython (python-build-standalone via uv, pinned `-PythonVersion`) plus packages from `wheels/` plus the app and tests. uv is for building only |
| `wheels/` | The pinned wheels for Windows 64-bit, Python 3.12 and 3.13; pip installs only from here |

## 4. How it works

- **Reading (`readCsv`):** decode, find the separator by the steadiest column count, then `readRecords()` line by line. A line with an odd number of quotes is joined with the next ones only if that gives the expected column count (up to 100 lines); otherwise its quotes are treated as strays.
- **Too many columns (`repairWide`):** drop empty extras; else re-split with `'` or a backtick as the quote; else try rejoining at every position and score each against `ColumnProfile` (share of each type in good rows, known values, length). A lead of 0.5 or more counts as sure.
- **Merging:** columns match on `headerKey()` (letters and digits only, lower case). Column 0 is always the source file name (`builtIn`). Rows are `Row` objects shared by both views, so an edit shows in both.
- **Epoch:** digits decide the unit (10, 13, 16, 19) per value, within 2001 to five years ahead. `looksLikeEpoch()` decides what converts by itself. The original stays in `row.raw[column]`; `renderEpoch()` redraws a column when the zone changes.
- **Blending:** `headerKind()` names a header by pattern; `readValues()` uses `VALUE_KINDS` for a header no pattern knows, unless `OTHERS_RE` says it belongs to another machine. Short device ids never place rows. `Linker` scores column pairs on shared values plus a header bonus and ranks `options`; `isSure()` decides whether to ask. `resolve()` gives every row a record key: the chosen field, else another id in the same `FAMILIES` group that points at one record only, repeated until nothing more can be placed, so links chain across files. `blendRows()` sorts each record newest first and takes the first value per column. Accuracy comes before matching more: an ambiguous id places nothing, and `DETAIL_KINDS` (application, CVE...) never link. `details` splits a record into one row per application; rows that name none count towards each, but only id columns are copied across, never facts such as Installed.
- **Made columns:** `Table.makeColumn()` adds columns that belong to no file (`made`), such as `Status (scanner)`. `Table.others` lets column changes reach blended rows, which aren't in `table.rows`. Every row must be as wide as `table.columns`: call `padRows()` after adding one.
- **Size:** `Table.size()` gives the share of the tightest limit and `addFile()` raises `TooBig` before changing anything. `App.leftOut` holds what didn't fit, `updateSize()` draws the bar, and `blend.splitPlan()` makes the batches.
- **Undo:** `remember(label, extra)` saves both views and the row list; `extra` undoes changed cells. Importing or taking out a file clears it.
- **Jobs:** importing and PDF building run on a thread that posts to `App.queue`; `pump()` handles them on the Tk thread. Threads never touch widgets. `handle()` takes one message; `pump()` catches and logs whatever it raises, frees the app and always reschedules itself.
- **Report escaping (`mdText`):** the builder decodes HTML entities and reads `\\*`; other backslash escapes print as they are, so use entities.
- **Chart colours:** fixed order, checked for colour-blind separation between neighbours. Don't reorder or cycle them; Other is grey.

## 5. Recipes

- **New release zip:** bump the version, run `tools/Build-Bundle.ps1`, unzip it somewhere new and run `tests/Run-Tests.cmd` inside it (it uses the bundled Python). Old builds move to `dist/_old`.
- **Newer Python in the bundle:** pass `-PythonVersion 3.13.x` (keep 3.12 or 3.13 so the wheels match), then test the zip.
- **Change a package:** update `requirements.txt` with hashes, then refill `wheels/` (run once per Python version):
  `py -3 -m pip download --require-hashes -r requirements.txt --platform win_amd64 --python-version 3.12 --implementation cp --only-binary=:all: -d wheels`. Move old wheels to `_to_delete`, then check the offline install and tests (section 6).
- **New repair:** cell-level goes in `cleanCell()` (add its first character to the quick test in `readCsv`), row-level in the `readCsv` loop with `parsed.note()`. Add a test.
- **New header spelling:** add it to the pattern in `HEADER_KINDS` (tested against tidied words, whole header) and to `test_blend.py`. Keep near misses such as Source IP out.
- **New filter:** add to `FILTER_OPS` and `makeTest()`.
- **New chart:** add to `KINDS`, write a `drawX(canvas, spec, data, area)`, call it from `drawChart()`.

## 6. Testing

`python tests/test_engine.py`, `python tests/test_blend.py` and `python tests/test_gui.py` must all pass before a version bump. Check the zip too: unzip it, run its tests with its own Python, a bare PATH and sockets blocked. Check offline too: install into a fresh venv with `PIP_NO_INDEX=1` and `PIP_FIND_LINKS=wheels`, and run the tests with sockets blocked.

## 7. Backlog

- Polars was measured for the blend (December 2026): grouping 400,000 rows takes 0.3 s in plain Python and 0.13 s in Polars, out of about 10 s, for a 51 MB package. Not worth it unless the whole engine moves.
- Place a row with a shared address by whichever host had it nearest in time. Not asked for yet.

## 8. Changelog

- **1.0.0:** first public release under Twig's Tools (LICENSE copyright "Twig's Tools", README line under the title). No code change from 0.7.1.
- **0.7.1:** LICENSE (MIT) and THIRD-PARTY-NOTICES.md, both copied into the zip. Build-Bundle runs Python with `-B` (the env var is ignored under `-E`) so no .pyc carrying the build path lands in the zip, and moves pip's `Scripts\*.exe` launchers (which hold that path) to `dist/_old`. Keep the notices table in step with `wheels/` and the bundled Python.
- **0.7.0:** complete bundle with its own Python (`Build-Bundle.ps1`), offline setup from `wheels/` for source checkouts. Confirmed no Node.js anywhere.
- **0.6.0:** size bar, split advice, error log.
- **0.5.0:** IT field patterns for headers and values, rounded ids ignored, shared addresses spotted by `ONE_MACHINE_KINDS`.
- **0.4.0:** chained links, unique values kept, host and application rows.
- **0.3.0:** Blend files.
- **0.2.0:** "Written by" line in report PDFs.
- **0.1.0:** first version.
