#!/usr/bin/env python3
# test_gui: drives the app without a person. The window opens off-screen and closes by itself.
"""python tests\\test_gui.py   -> prints PASS lines, exits 1 on the first failure."""

import os
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "tools"))
os.environ["APPDATA"] = tempfile.mkdtemp()

import tkinter as tk
from tkinter import filedialog, messagebox

import csv_workbench as bench

# no dialogs in a test: questions answer yes, except opening the finished PDF
messagebox.askyesno = lambda title, text, **k: "Open it?" not in text
messagebox.showerror = lambda *a, **k: print("ERROR DIALOG", a)


def check(name, condition):
	if not condition:
		print("FAIL", name)
		sys.exit(1)
	print("PASS", name)


def settle(app, seconds=0.3):
	end = time.time() + seconds
	while time.time() < end:
		app.root.update()
		time.sleep(0.01)


def waitJob(app, limit=60):
	end = time.time() + limit
	while app.busy and time.time() < end:
		settle(app, 0.1)
	settle(app)


def columnX(grid, column, part=0.4):
	order = grid.view.order
	return int(grid.gutter() - grid.left + sum(grid.widthOf(c) for c in order[:order.index(column)]) + grid.widthOf(column) * part)


def dragTo(app, grid, x, y, target, tx, ty):
	"""Press, move and release with real mouse events. Only the lookup of what's under the pointer is stood in for."""
	real = app.targetGrid
	app.targetGrid = lambda *a: target
	dx = target.canvas.winfo_rootx() - grid.canvas.winfo_rootx()
	dy = target.canvas.winfo_rooty() - grid.canvas.winfo_rooty()
	grid.canvas.event_generate("<ButtonPress-1>", x=x, y=y)
	grid.canvas.event_generate("<B1-Motion>", x=x + 10, y=y + 10)
	grid.canvas.event_generate("<B1-Motion>", x=dx + tx, y=dy + ty)
	grid.canvas.event_generate("<ButtonRelease-1>", x=dx + tx, y=dy + ty)
	app.targetGrid = real
	settle(app)


def makeFiles(folder):
	lines = ["Host Name,IP Address,Severity,Last Seen,Owner Note"]
	for i in range(60):
		lines.append("web%02d,10.0.0.%d,%s,%d,checked on time" % (i % 20, i % 20 + 1, ("High", "Medium", "Low")[i % 3], 1764547200000 + i * 43200000))
	lines[5] = "web03,10.0.0.4,High,1764720000000,late, see ticket"
	lines[9] = "'web07',`10.0.0.8`,Medium,1764892800000,\"stray"
	first = folder / "scanner.csv"
	first.write_text("\n".join(lines), encoding="utf-8")
	second = folder / "inventory.csv"
	second.write_text("host_name;site;severity\n" + "".join("db%02d;%s;Low\n" % (i, ("North", "South")[i % 2]) for i in range(1, 13)) + "db01;South;Low\n", encoding="utf-8")
	return [first, second]


def start(folder):
	root = tk.Tk()
	app = bench.App(root)
	root.geometry("1400x860+6000+100")
	settle(app)
	app.startImport([str(p) for p in makeFiles(folder)])
	waitJob(app)
	return app


def columnOf(app, name):
	return next(i for i, c in enumerate(app.table.columns) if c.name == name)


def main():
	folder = Path(tempfile.mkdtemp())
	app = start(folder)
	top, bottom = app.sourceGrid, app.builderGrid
	host, severity, seen = (columnOf(app, n) for n in ("Host Name", "Severity", "Last Seen"))
	check("both files merge on common headers", len(app.table.rows) == 73 and [app.table.columns[c].name for c in app.table.commonColumns()] == ["Host Name", "Severity"])
	check("epoch milliseconds become dates", app.table.rows[0].values[seen] == "2025-12-01 00:00:00")
	check("split row is repaired", app.table.rows[4].values[-2] == "late, see ticket" or "late, see ticket" in app.table.rows[4].values)
	check("ticks come off", app.table.rows[8].values[host] == "web07")
	check("fixes are listed", len(app.fixTree.get_children()) > 2)

	y = top.rowHeight // 2
	dragTo(app, top, columnX(top, host), y, bottom, 100, 60)
	check("dragging a header down adds the column and the rows", app.builder.order == [host] and len(app.builder.shown) == 73)
	dragTo(app, top, columnX(top, severity), y, bottom, 5, 60)
	check("drop position is kept", app.builder.order == [severity, host])
	dragTo(app, bottom, columnX(bottom, severity), y, bottom, columnX(bottom, host, 0.9), y)
	check("dragging inside a table moves the column", app.builder.order == [host, severity])
	dragTo(app, bottom, columnX(bottom, severity), y, top, 200, 60)
	check("dragging up takes it out", app.builder.order == [host])
	app.undo()
	check("undo brings it back", app.builder.order == [host, severity])
	app.clearBuilder()
	dragTo(app, top, 80, int(top.rowHeight * 2.5), bottom, 100, 60)
	check("dragging a row down adds one row", len(app.builder.rows) == 1 and app.builder.rows[0] is app.source.shown[1] and 0 not in app.builder.order)
	app.clearBuilder()

	app.searchText.set("DB0")
	settle(app, 0.6)
	check("search counts matches", app.source.matchCount == 10)
	app.findNext(1)
	check("next goes to a match", app.source.shown[top.cursor[0]].values[host].startswith("db0"))
	app.onlyMatches.set(True)
	app.search()
	check("only show matches", len(app.source.shown) == 10)
	app.onlyMatches.set(False)
	app.searchText.set("")
	settle(app, 0.6)

	app.applyFilter(app.source, severity, "equals", "high")
	count = len(app.source.shown)
	app.applySort(app.source, seen, True)
	check("filter and sort", 0 < count < 73 and app.source.shown[0].values[seen] >= app.source.shown[1].values[seen])
	top.pickColumn(host)
	top.pickColumn(severity, toggle=True)
	app.addPickedColumns()
	check("the add button brings only the rows showing", len(app.builder.rows) == count and len(app.builder.order) == 2)
	app.clearView(app.source)

	app.freeze.set(False)
	app.setFreeze()
	top.top = 20
	settle(app)
	loose = top.rowAt(3)
	app.freeze.set(True)
	app.setFreeze()
	settle(app)
	check("header freezes and unfreezes", loose == 19 and top.rowAt(3) == -1)

	row = app.source.shown[0]
	app.onEdit(row, host, "edited")
	check("edit", row.values[host] == "edited")
	app.undo()
	check("undo edit", row.values[host] == "web00")
	app.epochBack(seen)
	check("epoch numbers come back", row.values[seen] == "1764547200000")
	app.undo()
	app.zone.set("Local time")
	app.setZone()
	app.zone.set("UTC")
	app.setZone()
	check("time zone round trip", row.values[seen] == "2025-12-01 00:00:00")

	for opener in (lambda: app.showFilter(app.source, severity), app.showColumns, lambda: app.showDedupe(top), app.showReport):
		opener()
		settle(app, 0.1)
		# Tk only delivers keys to a window that has the focus
		app.popup.focus_force()
		app.root.update()
		app.popup.event_generate("<Escape>")
		settle(app, 0.1)
		if app.popup.winfo_exists():
			check("popup closes on Esc", False)
	check("popups open and close on Esc", True)

	filedialog.asksaveasfilename = lambda **k: str(folder / "new.csv")
	app.saveCsv()
	check("new CSV is saved", (folder / "new.csv").read_text(encoding="utf-8-sig").startswith("Host Name,Severity\n"))

	app.tabs.select(1)
	settle(app, 0.2)
	panel = app.chartPanel
	panel.vars["group"].set("Severity")
	panel.vars["split"].set("Source file")
	panel.vars["kind"].set("Stacked column")
	panel.soon()
	settle(app, 0.8)
	check("chart preview draws", panel.photo is not None and len(panel.numbers.get_children()) == 3)
	panel.addToReport()
	words = {"title": "Monthly scan", "kicker": "Briefing", "subtitle": "Made-up data"}
	path = app.writeReport(folder / "report.md", words, app.builder, True, 500, True, True)
	check("report Markdown and chart are saved", path.is_file() and (folder / "visuals" / "report_chart1.png").is_file())
	app.buildPdf(path)
	waitJob(app)
	check("PDF is built", (folder / "report.pdf").is_file())

	# host names differ in case and domain, and the third file only has addresses
	app.tabs.select(0)
	(folder / "cmdb.csv").write_text("ComputerName,Device Status,Updated\n" + "".join("WEB%02d.corp.example,Active,%d\n" % (i, 1764547200 + i) for i in range(20)), encoding="utf-8")
	(folder / "ping.csv").write_text("ip_addr,Status,epoch\n" + "".join("10.0.0.%d,Up,%d\n" % (i + 1, 1764500000 + i) for i in range(20)), encoding="utf-8")
	app.startImport([str(folder / "cmdb.csv"), str(folder / "ping.csv")])
	waitJob(app)
	was = (list(app.builder.rows), list(app.builder.order))
	app.startBlend()
	waitJob(app)
	box = app.popup
	check("only a list of applications and the like asks for more rows", box.detail.get() == "(nothing else)")
	check("blend window links the files by itself", box.goal.get() == "Host name" and [v.get() for v in box.chosen.values()] == ["Host Name", "Host Name", "ComputerName", "(not in this file)"])
	box.chosen[3].set("(pick a field)")
	box.pick(4)
	check("blend waits while a file has no answer", str(box.go["state"]) == "disabled" and "Which field" in box.head.get())
	box.pick(1)
	check("one answer fills in the rest", box.chosen[3].get() == "ComputerName" and str(box.go["state"]) == "normal")
	box.go.invoke()
	waitJob(app)
	names = [app.table.columns[c].name for c in app.builder.order]
	web = next(r for r in app.builder.rows if r.values[host].lower().startswith("web04"))
	check("blend makes one row per host", len(app.builder.rows) == 32 and web.values[host] == "WEB04.corp.example" and "Device Status (ping)" in names and "Matched by" in names)
	check("summary opens", app.popup.title() == "Blend summary")
	app.popup.destroy()
	app.zone.set("Local time")
	app.setZone()
	app.zone.set("UTC")
	app.setZone()
	app.undo()
	check("undo brings the old new CSV back", (app.builder.rows, app.builder.order) == was and not app.blendIssues)
	app.startBlend()
	waitJob(app)
	check("the same exports are set up like last time", "last time" in app.popup.head.get() and app.popup.goal.get() == "Host name")
	app.popup.go.invoke()
	waitJob(app)
	app.popup.destroy()
	(folder / "apps.csv").write_text("Hostname,Application,Installed\n" + "".join("web%02d,%s,Yes\n" % (i, a) for i in range(5) for a in ("Chrome", "Zoom")), encoding="utf-8")
	app.startImport([str(folder / "apps.csv")])
	waitJob(app)
	app.startBlend()
	waitJob(app)
	app.popup.goal.current(0)
	app.popup.choose()
	check("applications get a row each", app.popup.detail.get() == "Application" and app.popup.goal.get() == "Host name")
	app.popup.go.invoke()
	waitJob(app)
	check("blend by host and application", len(app.builder.rows) == 37 and app.builder.order[1] == columnOf(app, "Application"))
	app.popup.destroy()
	# the fill bar, and a file there's no room for
	check("the bar shows what's loaded", "rows" in app.sizeText.get() and not app.splitButton.winfo_manager())
	held, loaded = bench.engine.MAX_ROWS, len(app.table.rows)
	bench.engine.MAX_ROWS = loaded + 5
	(folder / "late.csv").write_text("Hostname,OS\n" + "".join("web%02d,Linux\n" % i for i in range(9)), encoding="utf-8")
	app.startImport([str(folder / "late.csv")])
	waitJob(app)
	check("a file that doesn't fit is left out whole", len(app.table.rows) == loaded and "1 file didn't fit" in app.sizeText.get())
	check("the split window opens with batches", app.popup.winfo_exists() and len(app.popup.batches) > 1 and app.splitButton.winfo_manager() == "pack")
	app.popup.destroy()
	bench.engine.MAX_ROWS = held
	app.startImport([str(folder / "late.csv")])
	waitJob(app)
	check("it goes in once there's room", len(app.table.rows) == loaded + 9 and not app.leftOut)

	# errors nobody expected: each is logged, and the app carries on
	log = bench.crash_log.state["path"]
	shown = []
	app.showCrash = shown.append
	bench.crash_log.watch(app.root, app.showCrash)
	messagebox.showerror = lambda *a, **k: shown.append(a[1])

	def boom(name):
		raise RuntimeError("made-up fault in " + name)

	app.setBusy("Testing...")
	app.runJob(lambda: boom("a job"))
	waitJob(app)
	check("a failed job frees the app", not app.busy and "errors.log" in shown[-1])
	app.setBusy("Testing...")
	app.queue.put(("blended", None, "x", None))
	waitJob(app)
	check("a failed finish frees the app", not app.busy and len(shown) == 2)
	for _ in range(3):
		app.root.after(0, spoil := lambda: boom("a button"))
	settle(app)
	check("a fault that repeats is shown once", len(shown) == 3)
	thread = bench.threading.Thread(target=boom, args=("a thread",))
	thread.start()
	thread.join()
	text = log.read_text(encoding="utf-8")
	check("every fault is in the log with where it happened", all("made-up fault in " + n in text for n in ("a job", "a button", "a thread")) and "in boom" in text and "loaded: " in text)
	check("hard crashes are logged too", bench.crash_log.faulthandler.is_enabled() and log.with_name("hard_crash.log").exists())
	app.say("")
	app.startImport([str(folder / "apps.csv"), str(folder / "nothing.csv")])
	settle(app)
	check("the app still answers", "Nothing new" in app.status.get())
	app.fileTree.selection_set("3", "4", "5", "6")
	app.removeFile()
	check("taking out a blended file empties the new CSV", not app.builder.rows and not app.builder.order)

	app.fileTree.selection_set("2")
	app.removeFile()
	check("taking a file out drops its rows and columns", len(app.table.rows) == 60 and all(app.table.columns[c].name != "site" for c in app.source.order))
	app.close()
	print("ALL PASS")


if __name__ == "__main__":
	main()
