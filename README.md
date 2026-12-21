# CSV Workbench

Version 1.0.0 · runs offline on Windows · Python 3.12 or 3.13 · no Node.js

Part of Twig's Tools: free tools from one IT admin to another.

> **Use at your own risk.** So far this tool has only been tested with made-up sample files. Check what it saves before you rely on it, and keep your original CSVs.

Import a pile of CSV files, let it repair them and blend them into one list, pick the columns and rows you want, and save a new CSV, a chart or a report.

## Start

Unzip **CsvWorkbench-<version>-win64.zip** anywhere you can write (Desktop, Documents, a USB stick) and double-click **CSV Workbench.cmd**, or drop CSV files onto it. The zip carries its own Python and packages in `runtime\`, so nothing gets installed, no admin rights are needed, and no internet or Node.js is used. To remove it, delete the folder; settings stay in `%APPDATA%\CsvWorkbench`.

To build the zip, run `tools\Build-Bundle.ps1` on a computer with uv (build only). It lands in `dist\` with a `.sha256` file beside it.

From a source checkout without `runtime\`, the launcher needs Python 3.12 or 3.13 already installed and installs the pinned packages from `wheels\` only. If Python is missing it says so and stops; it never downloads anything.

## Use

1. **Import files** or **Import folder**. Every file lands in the top table.
2. To collapse dumps from several systems into one list, press **Blend files** (below). Otherwise pick what you want in the new CSV: drag column headers or rows down to the bottom table, or pick them and press **Add columns** / **Add rows**.
   - Adding columns first brings every row showing above, so filter first to bring fewer.
   - Adding rows first brings every column showing above.
3. **Save new CSV**, or **Report** for the Markdown (and PDF, if ticked).

| To | Do this |
|---|---|
| Pick several | Ctrl-click or Shift-click headers or rows; Ctrl+A picks every row |
| Move a column | Drag its header sideways, in either table |
| Sort, filter, rename, hide, combine | The arrow at the right of a header, or right-click it |
| Take something out of the new CSV | Drag it back up, press Delete, or use **Take out** |
| Search | Type in Search (Ctrl+F). F3 and Shift+F3 step through. Tick **Only show matches** to narrow the tables |
| Fix a cell | Double-click it or press F2. The change shows in both tables; the file on disk isn't touched |
| Go back | Ctrl+Z, up to 30 steps |
| Let the header scroll away | Untick **Freeze header row** |

Both tables save exactly what they show: order, sort and filters included.

## What it repairs

Everything it changes is listed on the **Fixes** tab with the text before and after. Click a line to jump to its row. Row numbers are green where a row was fixed and orange where it needs a look.

| Problem | What happens |
|---|---|
| Quotes, ticks or backticks around a field (`'web01'`, `="007"`) | Taken off. `it's` and `'a' or 'b'` are left alone |
| A stray quote that would swallow the next rows | Only its own line is affected |
| A comma inside a field that pushed the row into extra columns | Rejoined where the column types fit best. Orange when two spots fit about equally |
| Rows with too few columns | Filled with blanks, orange. Joined with the next line when a line break clearly split them |
| Hidden characters, non-breaking spaces, garbled accents | Cleaned |
| Title lines above the header, repeated headers, nameless columns | Skipped, dropped, named Column 4 and so on |

It also works out the encoding (UTF-8, UTF-16, Windows-1252) and the separator (comma, semicolon, tab, pipe). **Import options** turns the repairs off or says the first row isn't a header; set it before importing.

**Common headers:** `Host Name`, `host_name` and `HOSTNAME` become one column. **Columns** lists every header, how many files have it, and a button to show only the common ones. Headers that differ more than that (`src` and `Source IP`) are joined by hand with **Combine into** on the header menu. The top table stacks the rows; **Blend files** matches them up.

**Epoch times:** seconds, milliseconds, microseconds and nanoseconds become `2026-01-31 14:05:09`, even mixed in one column. It's automatic when the header sounds like a time, or the values have 13 or more digits and the header doesn't sound like an id. Any other column: header menu, **Turn epoch times into dates**. The same menu puts the numbers back. Choose UTC or local time at the top right.

**Remove duplicates:** pick which columns must match. It shows the count before removing anything.

## Blend files

Turns dumps from several systems into one row per host, IP address, serial number or any other field. It uses the rows and columns showing in the top table, and the result replaces the new CSV (Undo brings the old one back). The imported rows don't change, and neither do the files.

1. **Make one row for each:** pick the data point to collapse to. The best guess is filled in. When it can't tell what links the files, it asks and waits.
   **and each:** when hosts have several applications, CVEs, patches, ports or services, this is filled in too, so each one gets its own row and facts like "installed" stay with the right application. Choose **(nothing else)** for one row per host with the applications in a list.
2. Check the field and the time picked for each file. A file can also be left out.
3. Check the columns that several files have, then press **Blend**.

It remembers the choice for each system's export (by a hash of its headers), so next time the window opens already set up.

**How rows are matched**

| In the files | What happens |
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

**Partial exports** work together: one with host and application, one with application and IP, and one with IP and host make one report.

**When systems disagree**, the row with the newest time wins. Data that's simply more, such as a second address or application, is kept, with `; ` between values in one cell. You can keep all values, or always trust one file, instead. Status and time columns also get one column per system (`Status (scanner)`, `Status (inventory)`). Other differences turn the row orange and are on the Fixes tab. Times with no time zone count as UTC, and slash dates are read month first.

**Checking the result:** the summary counts every imported row once: matched, only in one file, or not placed. **Save differences** writes every value that lost, with the file it came from. The last two columns say how each row was matched and which files it was found in, and **Show unmatched rows** filters to the rest.

## When there's too much data

The **Space used** bar at the top fills up as files come in: green, orange from 70%, red from 90%. It follows the tightest limit: 500,000 rows, 10 million cells (rows times columns) or 1,000 columns.

Each file is checked before it's merged. One that doesn't fit is left out whole, and what's loaded stays as it was. **How to split** then lists batches that fit, each with files that link to each other:

1. Import one batch, press **Blend files**, and save the new CSV. Do the same for each batch.
2. Take everything out, import the saved CSVs, and blend those the same way.

In a test with 20 exports, blending in two batches gave the same facts as blending all at once for 99.98% of them. The rest were machines sharing one address, which is easier to spot with every file loaded.

## Charts

Bar, column, stacked, line, donut and big number, from either table. Pick what to group by and what to show: a count, sum, average, smallest or largest. Dates group by hour, day, week, month, quarter or year. Small groups past **Show top** fold into Other. **Save picture** writes a PNG; **Add to report** puts the chart in the report. A chart in the report is a snapshot: change the data and you add it again.

## Reports

**Report** writes Markdown for the report builder, with chart pictures in `visuals\` beside it. Tick **Build the PDF too** to run the builder (`tools\md_to_pdf.py`). A page fits 12 columns, and cells over 200 characters are shortened in the report (never in the CSV).

## Limits and safety

- No network use at all, at setup or at run time. No telemetry. Nothing inside a file is ever run.
- No Node.js, npm or any JavaScript tooling anywhere.
- 200 MB a file, 500,000 rows and 1,000 columns in total. A 200,000-row, 12-column file imports in about 5 seconds. Four 100,000-row dumps blend in about 10 seconds.
- Cells that start with `=`, `+`, `-` or `@` get a leading `'` in the saved CSV so a spreadsheet won't run them. Plain numbers such as -5 are left alone.
- Saving over a file asks first and keeps the old one as `.bak`. A PDF asks first.
- A report PDF says "Written by" under the title, and in its author property, with the username of the person who builds it, which is a work requirement. Dates are empty, and chart pictures carry no properties.
- Settings are kept in `%APPDATA%\CsvWorkbench\settings.json`: options, last folder, window size, and how each export was linked last time (column names only, no data).

## Error log

Every error is caught and written to `%APPDATA%\CsvWorkbench\logs\errors.log` on this computer, with the time, where in the code it happened and how much was loaded. `hard_crash.log` beside it is for crashes inside Python itself; a line there while the app kept running is harmless. Nothing is sent anywhere. The log can hold file names and, inside an error message, a value from a file, so look before sharing it. At 2 MB a log becomes `.old.log`. The **Error log** button at the bottom right opens the folder.

## Tests

`tests\Run-Tests.cmd`, or `python tests\test_engine.py` (29 checks), `python tests\test_blend.py` (31 checks) and `python tests\test_gui.py` (48 checks, drives the app off-screen).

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
