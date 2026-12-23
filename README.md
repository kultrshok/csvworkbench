# CSV Workbench

Version 1.0.0 · runs offline on Windows · Python 3.12 or 3.13 · no Node.js

Part of Twig's Tools: free tools from one IT admin to another.

> **Use at your own risk.** Check what it saves before you rely on it, and keep your original CSVs.

CSV Workbench imports multiple CSV files, repairs them, blends them into one list and writes the selected columns and rows to a new CSV, a chart or a report.

## Contents

1. [Installation](#installation)
   - [Release zip](#release-zip)
   - [Source checkout](#source-checkout)
   - [Building the zip](#building-the-zip)
2. [Operation](#operation)
   - [Workflow](#workflow)
   - [Table commands](#table-commands)
3. [Repairs](#repairs)
4. [Blend files](#blend-files)
   - [Procedure](#procedure)
   - [Row matching](#row-matching)
   - [Conflicting values](#conflicting-values)
5. [Capacity](#capacity)
6. [Charts](#charts)
7. [Reports](#reports)
8. [Limits and safety](#limits-and-safety)
9. [Error log](#error-log)
10. [Tests](#tests)
11. [Changelog](#changelog)
12. [License](#license)
13. [Index](#index)

## Installation

### Release zip

1. Extract **CsvWorkbench-<version>-win64.zip** to any writable location.
2. Run **CSV Workbench.cmd**, or drop CSV files onto it.

The zip contains its own Python and packages in `runtime\`. It installs nothing, needs no administrator rights and uses neither the internet nor Node.js. To remove it, delete the folder.

> [!NOTE]
> Deleting the folder leaves the settings in `%APPDATA%\CsvWorkbench`.

### Source checkout

Without `runtime\`, the launcher requires an installed Python 3.12 or 3.13 and installs the pinned packages from `wheels\` only. If Python is missing, it reports this and stops. It never downloads anything.

### Building the zip

The build computer requires uv. The zip and its `.sha256` file are written to `dist\`.

PowerShell:

```powershell
.\tools\Build-Bundle.ps1
```

## Operation

### Workflow

1. **Import files** or **Import folder**. Every file lands in the top table.
2. To collapse exports from several systems into one list, press [**Blend files**](#blend-files). Otherwise, select the content of the new CSV: drag column headers or rows to the bottom table, or select them and press **Add columns** or **Add rows**.
   - The first columns added bring every row shown in the top table. Filter first to bring fewer.
   - The first rows added bring every column shown in the top table.
3. **Save new CSV**, or **Report** for the Markdown (and PDF, if ticked).

### Table commands

| Task | Action |
|---|---|
| Select several | Ctrl-click or Shift-click headers or rows. Ctrl+A selects every row |
| Move a column | Drag its header sideways, in either table |
| Sort, filter, rename, hide, combine | The arrow at the right of a header, or right-click it |
| Remove from the new CSV | Drag it back up, press Delete, or use **Take out** |
| Search | Type in Search (Ctrl+F). F3 and Shift+F3 step through. Tick **Only show matches** to narrow the tables |
| Fix a cell | Double-click it or press F2. The change shows in both tables; the file on disk isn't touched |
| Undo | Ctrl+Z, up to 30 steps |
| Scroll the header with the rows | Untick **Freeze header row** |

Both tables save exactly what they show: order, sort and filters included.

## Repairs

Every change is listed on the **Fixes** tab with the text before and after. Click a line to jump to its row. Row numbers are green where a row was fixed and orange where it needs a look.

| Problem | Action |
|---|---|
| Quotes, ticks or backticks around a field (`'web01'`, `="007"`) | Removed. `it's` and `'a' or 'b'` are not changed |
| A stray quote that would swallow the next rows | Only its own line is affected |
| A comma inside a field that pushed the row into extra columns | Rejoined where the column types fit best. Orange when two spots fit about equally |
| Rows with too few columns | Filled with blanks, orange. Joined with the next line when a line break clearly split them |
| Hidden characters, non-breaking spaces, garbled accents | Cleaned |
| Title lines above the header, repeated headers, nameless columns | Skipped, dropped, named Column 4 and so on |

The encoding (UTF-8, UTF-16, Windows-1252) and the separator (comma, semicolon, tab, pipe) are detected automatically. **Import options** disables the repairs or marks the first row as data.

> [!NOTE]
> Set **Import options** before importing.

**Common headers:** `Host Name`, `host_name` and `HOSTNAME` become one column. **Columns** lists every header, how many files have it, and a button to show only the common ones. Join headers that differ further (`src` and `Source IP`) manually with **Combine into** on the header menu. The top table stacks the rows; **Blend files** matches them up.

**Epoch times:** seconds, milliseconds, microseconds and nanoseconds become `2026-01-31 14:05:09`, even mixed in one column. It's automatic when the header sounds like a time, or the values have 13 or more digits and the header doesn't sound like an id. Any other column: header menu, **Turn epoch times into dates**. The same menu puts the numbers back. Choose UTC or local time at the top right.

**Remove duplicates:** pick which columns must match. It shows the count before removing anything.

## Blend files

Blend files reduces exports from several systems to one row per host, IP address, serial number or any other field. It operates on the rows and columns shown in the top table. The result replaces the new CSV; Undo restores the previous one. Imported rows and source files are not modified.

### Procedure

1. **Make one row for each:** select the field to collapse to. The most likely field is preselected. If no link between the files can be determined, the field must be selected manually.
   **and each:** preselected when hosts have several applications, CVEs, patches, ports or services, so that each gets its own row and its attributes stay with it. Choose **(nothing else)** for one row per host with the applications in a list.
2. Check the field and the time picked for each file. Files can be excluded.
3. Check the columns that several files have, then press **Blend**.

The selections are stored for each export format, identified by a hash of its headers, and preselected on the next run.

### Row matching

| Input | Handling |
|---|---|
| `Hostname`, `host_name`, `ComputerName`, `DNSName`, `FQDN` | All read as the host name. Operating system, device ID, port, IP (v4 and v6), MAC, serial, SID, SHA and MD5 hashes, CVE, status, owner, last seen and others have patterns too |
| A header that says nothing, such as `Value` | The values decide: IP, MAC (any punctuation), GUID, SID, MD5, SHA-1, SHA-256, SHA-512, email, CVE, KB number, port such as `443/tcp`, operating system or full host name |
| `Source IP`, `Default Gateway`, `Public IP` | Kept apart from the machine's own address |
| A long number a spreadsheet rounded, such as `1.23457E+11` | Links nothing, and the Fixes tab says so. Export that file again without opening it in a spreadsheet |
| `WEB01`, `web01.corp.example`, `CORP\web01$` | One host. If `web01` exists in two domains, the full names stay apart and the short one isn't guessed |
| `010.000.000.005`, `10.0.0.5:443`, `10.0.0.5/24` | One address. MAC addresses match however they're punctuated |
| No host name, only an IP address (or serial, asset tag, MAC) | Placed by that, if it points to exactly one host in the other files. Links chain: IP to MAC in one file, MAC to host in another |
| An address that several hosts, network cards or serials share | It places nothing. Those rows stay on their own, marked **Unclear** |
| The same application on two machines | Never joins them |
| `N/A`, `unknown`, `localhost`, `0.0.0.0` and the like | Treated as blank, so they never pull unrelated machines together |
| A field that lists several addresses | Any of them can place a row. When collapsing to IP address, the first one counts |

Partial exports combine: host with application, application with IP, and IP with host produce one report.

### Conflicting values

The row with the newest time takes precedence. Additional values, including second addresses and applications, are kept in one cell separated by `; `. Alternatively, keep all values or always prefer one file. Status and time columns also get one column per system (`Status (scanner)`, `Status (inventory)`). Other differences turn the row orange and are on the Fixes tab. Times with no time zone count as UTC, and slash dates are read month first.

**Verification:** the summary counts every imported row once: matched, only in one file, or not placed. **Save differences** writes every value that lost, with the file it came from. The last two columns say how each row was matched and which files it was found in, and **Show unmatched rows** filters to the rest.

## Capacity

The **Space used** bar at the top fills up as files come in: green, orange from 70%, red from 90%. It follows the tightest limit: 500,000 rows, 10 million cells (rows times columns) or 1,000 columns.

Each file is checked before it is merged. A file that does not fit is rejected entirely, and the loaded data is unchanged. **How to split** then lists batches that fit, each containing linked files.

1. Import one batch, press **Blend files**, and save the new CSV. Do the same for each batch.
2. Remove all data, import the saved CSVs and blend them the same way.

In a test with 20 exports, blending in two batches gave the same facts as blending all at once for 99.98% of them. The remainder were machines sharing one address, which are easier to detect with all files loaded.

## Charts

Bar, column, stacked, line, donut and big number, from either table. Select the grouping field and the value: a count, sum, average, smallest or largest. Dates group by hour, day, week, month, quarter or year. Small groups past **Show top** fold into Other. **Save picture** writes a PNG; **Add to report** puts the chart in the report. 

> [!NOTE]
> A chart in a report is a snapshot. Add it again after the data changes.

## Reports

**Report** writes Markdown for the report builder, with chart pictures in `visuals\` beside it. Tick **Build the PDF too** to run the builder (`tools\md_to_pdf.py`). A page fits 12 columns, and cells over 200 characters are shortened in the report (never in the CSV).

## Limits and safety

- No network use at all, at setup or at run time. No telemetry. Nothing inside a file is ever run.
- No Node.js, npm or any JavaScript tooling anywhere.
- 200 MB a file, 500,000 rows and 1,000 columns in total. A 200,000-row, 12-column file imports in about 5 seconds. Four 100,000-row dumps blend in about 10 seconds.
- Cells that start with `=`, `+`, `-` or `@` receive a leading `'` in the saved CSV to prevent spreadsheet execution. Plain numbers are not changed.
- Saving over a file asks first and keeps the old one as `.bak`. A PDF asks first.
- A report PDF says "Written by" under the title, and in its author property, with the username of the person who builds it. Dates are empty, and chart pictures carry no properties.
- Settings are kept in `%APPDATA%\CsvWorkbench\settings.json`: options, last folder, window size, and how each export was linked last time (column names only, no data).

## Error log

Every error is caught and written to `%APPDATA%\CsvWorkbench\logs\errors.log` on this computer, with the time, where in the code it happened and how much was loaded. `hard_crash.log` beside it is for crashes inside Python itself; a line there while the app kept running is harmless. Nothing is sent anywhere. 

> [!NOTE]
> The log can contain file names and, within error messages, values from files. Review it before sharing.

 At 2 MB a log becomes `.old.log`. The **Error log** button at the bottom right opens the folder.

## Tests

Run all tests, or the engine (29 checks), blend (31 checks) and GUI (48 checks, off-screen) tests individually.

Command Prompt:

```bat
tests\Run-Tests.cmd
```

Command Prompt:

```bat
python tests\test_engine.py
```

Command Prompt:

```bat
python tests\test_blend.py
```

Command Prompt:

```bat
python tests\test_gui.py
```

## Changelog

- **1.0.0:** first public release, as part of Twig's Tools. Same app as 0.7.1; the license is held by Twig's Tools.
- **0.7.1:** MIT license and third-party notices, shipped in the zip too. The build no longer leaves compiled `.pyc` files (which held the build computer's folder path) in the zip.
- **0.7.0:** complete bundle: a zip with its own Python and packages, nothing to install, no admin rights, no internet. Source checkouts install only from `wheels\`.
- **0.6.0:** Space used bar, advice on splitting work that's too big, and an error log. A job that fails no longer leaves the app stuck.
- **0.5.0:** patterns for common IT fields in headers and values, rounded long numbers flagged, shared addresses spotted by network card or serial, faster blending.
- **0.4.0:** blending chains links across partial exports, keeps every unique value, and can make one row per host and application.
- **0.3.0:** Blend files: one row per host, IP address or other field from several files.
- **0.2.0:** report PDFs print "Written by" and the username under the title.
- **0.1.0:** first version.

## License

MIT, © 2026 Twig's Tools, see `LICENSE`. The bundled Python and packages keep their own licenses; see `THIRD-PARTY-NOTICES.md`.

## Index

| Term | Section |
|---|---|
| Administrator rights | [Release zip](#release-zip) |
| Charts | [Charts](#charts) |
| Common headers | [Repairs](#repairs) |
| Duplicates | [Repairs](#repairs) |
| Encoding and separator | [Repairs](#repairs) |
| Epoch times | [Repairs](#repairs) |
| Formula neutralization | [Limits and safety](#limits-and-safety) |
| PDF output | [Reports](#reports) |
| Row and size limits | [Capacity](#capacity) |
| Settings file | [Limits and safety](#limits-and-safety) |
| Undo | [Table commands](#table-commands) |
| Unmatched rows | [Conflicting values](#conflicting-values) |
