#!/usr/bin/env python3
# csv_workbench: desktop app to merge, repair, search and chart CSV files, then build a new CSV or a report from them.
"""Run:  pythonw tools\\csv_workbench.py [files to import ...]
Everything runs on this computer: no network, no accounts, no telemetry.
"""

import hashlib
import json
import os
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import crash_log

# before the other imports, so a missing package is logged too
crash_log.install("CsvWorkbench")

from PIL import Image, ImageTk

import blend
import chart_draw
import csv_engine as engine
from grid import Grid

APP = "CSV Workbench"
FILE_TYPES = [("CSV and text tables", "*.csv *.tsv *.txt"), ("All files", "*.*")]
CSV_EXT = {".csv", ".tsv", ".txt"}
MAX_UNDO = 30
MAX_SAVED_BLENDS = 200
NONE = "(none)"
# how full the session is when the bar starts to warn, and when it turns red
NEARLY_FULL, FULL = 0.7, 0.9


# ------------------------------------------------------------ settings
DEFAULT_SETTINGS = {
	"lastDir": "", "geometry": "1400x860", "localTime": False, "freezeHeader": True,
	"repair": True, "unwrap": True, "epoch": True, "hasHeader": True,
	# how each system's export was linked last time
	"blends": {},
}


def settingsPath():
	return Path(os.environ.get("APPDATA") or Path.home()) / "CsvWorkbench" / "settings.json"


def loadSettings():
	settings = dict(DEFAULT_SETTINGS, blends={})
	try:
		stored = json.loads(settingsPath().read_text(encoding="utf-8"))
	except FileNotFoundError:
		return settings
	except (OSError, ValueError) as error:
		crash_log.record("The settings couldn't be read, so the defaults are used", error)
		return settings
	if isinstance(stored, dict):
		for key, default in DEFAULT_SETTINGS.items():
			if type(stored.get(key)) is type(default):
				settings[key] = stored[key]
	if not re.fullmatch(r"\d{3,4}x\d{3,4}", settings["geometry"]):
		settings["geometry"] = DEFAULT_SETTINGS["geometry"]
	if not os.path.isdir(settings["lastDir"]):
		settings["lastDir"] = ""
	return settings


def saveSettings(settings):
	try:
		path = settingsPath()
		path.parent.mkdir(parents=True, exist_ok=True)
		path.write_text(json.dumps(settings, indent="\t"), encoding="utf-8")
	except OSError as error:
		crash_log.record("The settings couldn't be saved", error)


def plural(count, word):
	return "%s %s%s" % (format(count, ","), word, "" if count == 1 else "s")


class Popup(tk.Toplevel):
	"""A small window over the app. Its Close button, Esc and a click on the main window all close it."""

	def __init__(self, app, title):
		super().__init__(app.root)
		self.app = app
		self.withdraw()
		self.title(title)
		self.transient(app.root)
		self.body = ttk.Frame(self, padding=12)
		self.body.pack(fill="both", expand=True)
		self.buttons = ttk.Frame(self, padding=(12, 0, 12, 12))
		self.buttons.pack(fill="x", side="bottom")
		ttk.Button(self.buttons, text="Close", command=self.destroy).pack(side="right")
		self.bind("<Escape>", lambda e: self.destroy())
		if app.popup is not None and app.popup.winfo_exists():
			app.popup.destroy()
		app.popup = self

	def show(self, focus=None):
		self.update_idletasks()
		root = self.app.root
		x = root.winfo_rootx() + max((root.winfo_width() - self.winfo_reqwidth()) // 2, 0)
		y = root.winfo_rooty() + max((root.winfo_height() - self.winfo_reqheight()) // 3, 0)
		self.geometry("+%d+%d" % (x, y))
		self.deiconify()
		(focus or self).focus_set()


# ------------------------------------------------------------ the app
class App:
	def __init__(self, root, paths=()):
		self.root = root
		self.settings = loadSettings()
		self.table = engine.Table()
		self.table.useLocal = self.settings["localTime"]
		self.source = engine.View(self.table)
		self.source.order = [0]
		self.builder = engine.View(self.table)
		self.table.others = lambda: self.builder.rows
		self.blendIssues = []
		self.queue = queue.Queue()
		self.busy = False
		self.undoStack = []
		self.charts = []
		self.popup = None
		self.ghost = None
		self.searchJob = None
		# files that didn't fit: {path: (name, rows, headers)}
		self.leftOut = {}
		crash_log.state["context"] = self.describe
		crash_log.watch(root, self.showCrash)
		root.title(APP)
		root.geometry(self.settings["geometry"])
		root.minsize(900, 560)
		self.buildTopBar()
		self.buildSizeBar()
		self.status = tk.StringVar(value="Import some CSV files to start.")
		bar = ttk.Frame(root, padding=(8, 3))
		bar.pack(side="bottom", fill="x")
		ttk.Label(bar, textvariable=self.status, anchor="w").pack(side="left", fill="x", expand=True)
		ttk.Button(bar, text="Error log", command=self.openLog).pack(side="right")
		self.progress = ttk.Progressbar(bar, mode="indeterminate", length=120)
		self.tabs = ttk.Notebook(root)
		self.tabs.pack(fill="both", expand=True, padx=6, pady=(0, 2))
		self.buildDataTab()
		self.chartPanel = ChartPanel(self.tabs, self)
		self.tabs.add(self.chartPanel, text="  Charts  ")
		self.tabs.bind("<<NotebookTabChanged>>", lambda e: self.chartPanel.onShow() if self.tabs.index("current") == 1 else None)
		self.active = self.sourceGrid
		root.bind("<Button-1>", self.onRootClick)
		root.bind("<Control-z>", self.onUndoKey)
		root.bind("<Control-f>", lambda e: self.searchBox.focus_set())
		root.bind("<Control-o>", lambda e: self.importFiles())
		root.bind("<F3>", lambda e: self.findNext(1))
		root.bind("<Shift-F3>", lambda e: self.findNext(-1))
		root.protocol("WM_DELETE_WINDOW", self.close)
		self.refresh()
		self.pump()
		if paths:
			self.startImport(paths)

	# --- layout
	def buildTopBar(self):
		bar = ttk.Frame(self.root, padding=(8, 6))
		bar.pack(fill="x")
		ttk.Button(bar, text="Import files...", command=self.importFiles).pack(side="left")
		ttk.Button(bar, text="Import folder...", command=self.importFolder).pack(side="left", padx=4)
		options = ttk.Menubutton(bar, text="Import options")
		menu = tk.Menu(options, tearoff=False)
		self.flags = {}
		for key, label in (("hasHeader", "First row is the header"), ("repair", "Repair rows with too many or too few columns"), ("unwrap", "Take off wrapping quotes and ticks"), ("epoch", "Turn epoch times into dates")):
			self.flags[key] = tk.BooleanVar(value=self.settings[key])
			menu.add_checkbutton(label=label, variable=self.flags[key], command=self.keepSettings)
		options["menu"] = menu
		options.pack(side="left")
		self.undoButton = ttk.Button(bar, text="Undo", command=self.undo, state="disabled")
		self.undoButton.pack(side="left", padx=(12, 0))
		ttk.Label(bar, text="Search").pack(side="left", padx=(24, 4))
		self.searchText = tk.StringVar()
		self.searchBox = ttk.Entry(bar, textvariable=self.searchText, width=28)
		self.searchBox.pack(side="left")
		self.searchText.trace_add("write", lambda *a: self.searchSoon())
		self.searchBox.bind("<Return>", lambda e: self.findNext(1))
		self.searchBox.bind("<Escape>", lambda e: self.searchText.set(""))
		ttk.Button(bar, text="Previous", command=lambda: self.findNext(-1)).pack(side="left", padx=(4, 0))
		ttk.Button(bar, text="Next", command=lambda: self.findNext(1)).pack(side="left")
		self.onlyMatches = tk.BooleanVar()
		ttk.Checkbutton(bar, text="Only show matches", variable=self.onlyMatches, command=self.search).pack(side="left", padx=8)
		self.freeze = tk.BooleanVar(value=self.settings["freezeHeader"])
		ttk.Checkbutton(bar, text="Freeze header row", variable=self.freeze, command=self.setFreeze).pack(side="right")
		self.zone = tk.StringVar(value="Local time" if self.settings["localTime"] else "UTC")
		zone = ttk.Combobox(bar, textvariable=self.zone, values=("UTC", "Local time"), state="readonly", width=10)
		zone.pack(side="right", padx=(4, 12))
		zone.bind("<<ComboboxSelected>>", lambda e: self.setZone())
		ttk.Label(bar, text="Show converted times in").pack(side="right")

	def buildSizeBar(self):
		bar = ttk.Frame(self.root, padding=(8, 0, 8, 6))
		bar.pack(fill="x")
		ttk.Label(bar, text="Space used").pack(side="left")
		self.sizeCanvas = tk.Canvas(bar, width=260, height=14, highlightthickness=1, highlightbackground="#8a8a8a", background="#ffffff")
		self.sizeCanvas.pack(side="left", padx=8)
		self.sizeText = tk.StringVar()
		ttk.Label(bar, textvariable=self.sizeText).pack(side="left")
		self.splitButton = ttk.Button(bar, text="How to split...", command=self.showSplit)

	def updateSize(self):
		"""Redraw the fill bar, and say what to do when there's little room left."""
		share, rows, cells = self.table.size()
		color = "#2f7d4f" if share < NEARLY_FULL else "#d98200" if share < FULL else "#c0392b"
		self.sizeCanvas.delete("all")
		self.sizeCanvas.create_rectangle(0, 0, int(262 * min(share, 1)), 16, fill=color, width=0)
		text = "%d%%: %s of %s rows, %.1f of %d million cells." % (round(share * 100), format(rows, ","), format(engine.MAX_ROWS, ","), cells / 1e6, engine.MAX_CELLS // 10**6)
		if self.leftOut:
			text += " %s didn't fit. Split the work into batches." % plural(len(self.leftOut), "file")
		elif share >= FULL:
			text += " Full. Blend and save these, then start the next batch."
		elif share >= NEARLY_FULL:
			text += " Nearly full. Split the work if there's much more to add."
		self.sizeText.set(text)
		if self.leftOut or share >= NEARLY_FULL:
			self.splitButton.pack(side="left", padx=8)
		else:
			self.splitButton.pack_forget()

	def showSplit(self):
		"""Which files to blend together, and in what order."""
		files = []
		for fileId, info in self.table.files.items():
			files.append((info["name"], info["rows"], [c.name for c in self.table.columns if fileId in c.files]))
		batches, tooBig = blend.splitPlan(files + list(self.leftOut.values()))
		box = Popup(self, "How to split")
		lines = []
		if self.leftOut:
			names = [name for name, _, _ in self.leftOut.values()]
			lines.append("No room for: %s%s. The files that did fit are loaded." % (", ".join(names[:6]), " and %d more" % (len(names) - 6) if len(names) > 6 else ""))
		for name, parts in tooBig:
			lines.append("%s is too big on its own. Export it in %d parts, such as by site or date." % (name, parts))
		if len(batches) > 1:
			lines.append("Work in %d batches. Each one mixes files that link to each other." % len(batches))
			lines.append("1. Take out the files that aren't in the batch, import the ones that are, and press Blend files.")
			lines.append("2. Press Save new CSV, then do the next batch.")
			lines.append("3. Take everything out, import the saved CSVs, and blend those the same way. That's the full report.")
		elif batches:
			lines.append("These files fit together, so there's no need to split them yet. Before adding a lot more, blend them,")
			lines.append("save the new CSV, take the files out, and import the saved CSV in their place. It's much smaller.")
		for text in lines:
			ttk.Label(box.body, text=text, wraplength=720, justify="left").pack(anchor="w", pady=1)
		if len(batches) > 1:
			frame, tree = self.makeTree(box.body, (("Batch", 80, "w"), ("File", 480, "w")), height=12)
			for number, names in enumerate(batches, 1):
				for name in sorted(names):
					tree.insert("", "end", values=(number, name))
			frame.pack(fill="both", expand=True, pady=(8, 0))
		box.batches = batches
		box.show()

	def buildDataTab(self):
		sides = ttk.PanedWindow(self.tabs, orient="horizontal")
		self.tabs.add(sides, text="  Data  ")
		panel = ttk.Notebook(sides, width=270)
		sides.add(panel, weight=0)
		self.buildFilesPanel(panel)
		self.buildFixesPanel(panel)
		stack = ttk.PanedWindow(sides, orient="vertical")
		sides.add(stack, weight=1)

		top = ttk.Frame(stack)
		stack.add(top, weight=3)
		bar = ttk.Frame(top, padding=(0, 4))
		bar.pack(fill="x")
		self.sourceLabel = ttk.Label(bar, text="Imported data")
		self.sourceLabel.pack(side="left")
		ttk.Button(bar, text="Columns...", command=self.showColumns).pack(side="right")
		ttk.Button(bar, text="Remove duplicates...", command=lambda: self.showDedupe(self.sourceGrid)).pack(side="right", padx=4)
		ttk.Button(bar, text="Clear filters and sort", command=lambda: self.clearView(self.source)).pack(side="right")
		self.sourceGrid = Grid(top, self.source, self, "Nothing here yet. Import one or more CSV files.")
		self.sourceGrid.pack(fill="both", expand=True)

		bottom = ttk.Frame(stack)
		stack.add(bottom, weight=2)
		bar = ttk.Frame(bottom, padding=(0, 4))
		bar.pack(fill="x")
		ttk.Button(bar, text="▼ Add columns", command=self.addPickedColumns).pack(side="left")
		ttk.Button(bar, text="▼ Add rows", command=self.addPickedRows).pack(side="left", padx=4)
		ttk.Button(bar, text="▲ Take out", command=lambda: self.removePicked(self.builderGrid)).pack(side="left")
		ttk.Button(bar, text="Blend files...", command=self.startBlend).pack(side="left", padx=(4, 0))
		ttk.Button(bar, text="Start over", command=self.clearBuilder).pack(side="left", padx=4)
		ttk.Button(bar, text="Report...", command=self.showReport).pack(side="right")
		ttk.Button(bar, text="Save new CSV...", command=self.saveCsv).pack(side="right", padx=4)
		ttk.Button(bar, text="Clear filters and sort", command=lambda: self.clearView(self.builder)).pack(side="right")
		ttk.Button(bar, text="Remove duplicates...", command=lambda: self.showDedupe(self.builderGrid)).pack(side="right", padx=4)
		# last in, so a long label gives way to the buttons
		self.builderLabel = ttk.Label(bar, text="New CSV")
		self.builderLabel.pack(side="left", padx=12, fill="x", expand=True)
		hint = "The new CSV. Drag column headers or rows down here, or pick them above and use the Add buttons.\nAdding columns first brings every row showing above. Adding rows first brings every column showing above.\nBlend files makes one row for each host, IP address or other field, with the matching data from every file."
		self.builderGrid = Grid(bottom, self.builder, self, hint)
		self.builderGrid.pack(fill="both", expand=True)
		self.setFreeze()

	def makeTree(self, master, columns, **more):
		frame = ttk.Frame(master)
		tree = ttk.Treeview(frame, columns=[c[0] for c in columns], show="headings", **more)
		for name, width, anchor in columns:
			tree.heading(name, text=name, anchor=anchor)
			tree.column(name, width=width, anchor=anchor, stretch=anchor == "w")
		bar = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
		tree.configure(yscrollcommand=bar.set)
		bar.pack(side="right", fill="y")
		tree.pack(side="left", fill="both", expand=True)
		return frame, tree

	def buildFilesPanel(self, panel):
		page = ttk.Frame(panel, padding=4)
		panel.add(page, text=" Files ")
		frame, self.fileTree = self.makeTree(page, (("File", 170, "w"), ("Rows", 70, "e")))
		frame.pack(fill="both", expand=True)
		ttk.Button(page, text="Take out this file", command=self.removeFile).pack(fill="x", pady=(4, 0))

	def buildFixesPanel(self, panel):
		page = ttk.Frame(panel, padding=4)
		panel.add(page, text=" Fixes ")
		self.sidePanel = panel
		self.onlyChecks = tk.BooleanVar()
		ttk.Checkbutton(page, text="Only what needs a look", variable=self.onlyChecks, command=self.fillFixes).pack(anchor="w")
		frame, self.fixTree = self.makeTree(page, (("Line", 60, "e"), ("What was found", 190, "w")))
		frame.pack(fill="both", expand=True)
		self.fixTree.tag_configure("check", background="#ffe3cb")
		self.fixTree.bind("<<TreeviewSelect>>", self.onFix)
		self.fixText = tk.Text(page, height=11, width=30, wrap="word", state="disabled", font="TkDefaultFont", background="#fafbfc")
		self.fixText.pack(fill="x", pady=(4, 0))

	# --- small helpers
	def say(self, text):
		self.status.set(text)

	def describe(self):
		"""What's loaded, for the error log. Counts only, no data."""
		return "%d files, %d rows, %d columns, new CSV %d rows, %s" % (len(self.table.files), len(self.table.rows), len(self.table.columns), len(self.builder.rows), "busy: " + self.status.get() if self.busy else "idle")

	def showCrash(self, text):
		self.say("That didn't work. The details are in the error log.")
		messagebox.showerror(APP, text, parent=self.root)

	def openLog(self):
		path = crash_log.state["path"]
		if path is None:
			self.say("There's no error log: its folder can't be written to.")
			return
		os.startfile(path.parent)

	def fail(self, error):
		crash_log.record("Shown to the user: %s" % error, sys.exc_info()[1])
		messagebox.showerror(APP, str(error), parent=self.root)

	def keepSettings(self):
		for key, flag in self.flags.items():
			self.settings[key] = bool(flag.get())
		saveSettings(self.settings)

	def onRootClick(self, event):
		if self.popup is not None and self.popup.winfo_exists():
			self.popup.destroy()

	def close(self):
		if self.builder.order and not messagebox.askyesno(APP, "Close? Anything not saved is lost.", parent=self.root):
			return
		if self.root.state() == "normal":
			self.settings["geometry"] = self.root.geometry().split("+")[0].split("-")[0]
		self.keepSettings()
		self.root.destroy()

	def setFreeze(self):
		for grid in (self.sourceGrid, self.builderGrid) if hasattr(self, "builderGrid") else ():
			grid.freeze = bool(self.freeze.get())
			grid.redraw()
		self.settings["freezeHeader"] = bool(self.freeze.get())

	def setZone(self):
		self.settings["localTime"] = self.zone.get() == "Local time"
		self.table.setTimeZone(self.settings["localTime"])
		saveSettings(self.settings)
		self.refresh()

	def gridFor(self, view):
		return self.sourceGrid if view is self.source else self.builderGrid

	def refresh(self):
		"""Recompute both views and redraw everything that depends on them."""
		for view, grid in ((self.source, self.sourceGrid), (self.builder, self.builderGrid)):
			view.refresh()
			grid.reset()
		for label, name, view in ((self.sourceLabel, "Imported data", self.source), (self.builderLabel, "New CSV", self.builder)):
			text = "%s: %s" % (name, plural(len(view.shown), "row"))
			if len(view.shown) != len(view.rows):
				text += " of %s" % format(len(view.rows), ",")
			text += ", %s" % plural(len(view.order), "column")
			if view.filters:
				text += "   Filtered: " + "; ".join("%s %s" % (self.table.columns[c].name, f["label"]) for c, f in view.filters.items())[:120]
			label.configure(text=text)
		self.updateSize()
		if self.tabs.index("current") == 1:
			self.chartPanel.onShow()

	# --- undo
	def remember(self, label, extra=None):
		"""Save both views, the row list and the column names. `extra` is a function that undoes changed cells."""
		views = [(v, list(v.order), list(v.rows), dict(v.filters), list(v.sorts)) for v in (self.source, self.builder)]
		names = [(c, c.name) for c in self.table.columns]
		rows, blendIssues = self.table.rows, self.blendIssues

		def back():
			if extra:
				extra()
			self.table.rows = rows
			if self.blendIssues is not blendIssues:
				self.blendIssues = blendIssues
				self.fillFixes()
			for column, name in names:
				column.name = name
			for view, order, viewRows, filters, sorts in views:
				view.order, view.rows, view.filters, view.sorts = order, viewRows, filters, sorts

		self.undoStack.append((label, back))
		del self.undoStack[:-MAX_UNDO]
		self.undoButton.configure(state="normal")

	def undo(self):
		if self.undoStack:
			label, back = self.undoStack.pop()
			back()
			self.table.padRows()
			# rows that come back may have been drawn in another time zone
			self.table.setTimeZone(self.table.useLocal)
			self.refresh()
			self.say("Undid: " + label)
		if not self.undoStack:
			self.undoButton.configure(state="disabled")

	def onUndoKey(self, event):
		if not isinstance(event.widget, (tk.Entry, tk.Text)):
			self.undo()

	def forgetUndo(self):
		# file changes rebuild the table, so older steps no longer fit it
		self.undoStack.clear()
		self.undoButton.configure(state="disabled")

	# --- importing
	def importFiles(self):
		names = filedialog.askopenfilenames(parent=self.root, title="Import CSV files", filetypes=FILE_TYPES, initialdir=self.settings["lastDir"] or None)
		if names:
			self.startImport(names)

	def importFolder(self):
		folder = filedialog.askdirectory(parent=self.root, title="Import every CSV in a folder", initialdir=self.settings["lastDir"] or None)
		if folder:
			paths = sorted(p for p in Path(folder).iterdir() if p.is_file() and p.suffix.lower() in (".csv", ".tsv"))
			if paths:
				self.startImport(paths)
			else:
				self.say("No .csv or .tsv files in that folder.")

	def startImport(self, paths):
		if self.busy:
			self.say("Still busy with the last job.")
			return
		have = {info["path"].resolve() for info in self.table.files.values()}
		fresh = []
		for path in (Path(p) for p in paths):
			if path.is_file() and path.suffix.lower() in CSV_EXT and path.resolve() not in have:
				fresh.append(path)
				have.add(path.resolve())
		if not fresh:
			self.say("Nothing new to import: those files are already in, or aren't CSV, TSV or TXT.")
			return
		self.settings["lastDir"] = str(fresh[0].parent)
		self.keepSettings()
		self.setBusy("Reading %s..." % plural(len(fresh), "file"))
		self.importTally = {"files": 0, "rows": 0, "checks": 0, "errors": [], "skipped": len(paths) - len(fresh)}
		options = {"unwrap": self.settings["unwrap"], "repair": self.settings["repair"], "hasHeader": self.settings["hasHeader"]}
		threading.Thread(target=self.importWorker, args=(fresh, options), daemon=True).start()

	def importWorker(self, paths, options):
		try:
			for path in paths:
				try:
					self.queue.put(("parsed", engine.readCsv(path, **options)))
				except engine.CsvError as error:
					crash_log.record("%s wasn't imported" % path.name, error)
					self.queue.put(("importError", str(error)))
				except Exception as error:
					crash_log.record("%s couldn't be read" % path.name, error)
					self.queue.put(("importError", "%s couldn't be read. %s" % (path.name, crash_log.explain(error))))
		finally:
			self.queue.put(("imported",))

	def setBusy(self, text):
		self.busy = True
		self.say(text)
		self.progress.pack(side="right")
		self.progress.start(12)

	def endBusy(self):
		self.busy = False
		self.progress.stop()
		self.progress.pack_forget()

	def pump(self):
		"""Handle what the jobs have posted. One bad message must not stop the ones after it."""
		try:
			while True:
				try:
					message = self.queue.get_nowait()
				except queue.Empty:
					break
				try:
					self.handle(message)
				except Exception as error:
					crash_log.record("Finishing a job failed (%s)" % message[0], error)
					if message[0] == "parsed":
						# the rest of the import is still coming
						self.importTally["errors"].append("%s couldn't be added. %s" % (message[1].name, crash_log.explain(error)))
					else:
						self.endBusy()
						self.showCrash(crash_log.explain(error))
		finally:
			self.root.after(80, self.pump)

	def handle(self, message):
		if message[0] == "parsed":
			self.takeParsed(message[1])
		elif message[0] == "importError":
			self.importTally["errors"].append(message[1])
		elif message[0] == "imported":
			self.finishImport()
		elif message[0] == "linked":
			self.endBusy()
			self.showBlend(message[1])
		elif message[0] == "blended":
			self.finishBlend(*message[1:])
		elif message[0] == "failed":
			self.endBusy()
			self.say("That didn't work.")
			self.fail(message[1])
		elif message[0] == "pdf":
			self.finishPdf(*message[1:])

	def takeParsed(self, parsed):
		try:
			fileId, added = self.table.addFile(parsed, self.settings["epoch"])
		except engine.TooBig as error:
			crash_log.record("Left out: %s" % error)
			self.leftOut[parsed.path.resolve()] = (parsed.name, len(parsed.rows), list(parsed.headers))
			self.updateSize()
			return
		except engine.CsvError as error:
			crash_log.record("%s wasn't added" % parsed.name, error)
			self.importTally["errors"].append(str(error))
			return
		self.leftOut.pop(parsed.path.resolve(), None)
		self.updateSize()
		self.source.order += added
		self.source.rows = self.table.rows
		self.fileTree.insert("", "end", iid=str(fileId), values=(parsed.name, format(len(parsed.rows), ",")))
		self.importTally["files"] += 1
		self.importTally["rows"] += len(parsed.rows)
		self.importTally["checks"] += sum(1 for i in parsed.issues if i.level == "check")

	def finishImport(self):
		self.endBusy()
		self.forgetUndo()
		self.sourceGrid.widths.clear()
		self.refresh()
		self.fillFixes()
		tally = self.importTally
		text = "Imported %s from %s. %s in every file." % (plural(tally["rows"], "row"), plural(tally["files"], "file"), plural(len(self.table.commonColumns()), "column"))
		if tally["checks"]:
			text += " %s to look at, in orange on the Fixes tab." % plural(tally["checks"], "thing")
			self.sidePanel.select(1)
		if tally["skipped"]:
			text += " Skipped %s already in or not CSV." % plural(tally["skipped"], "file")
		if len(self.table.files) > 1:
			text += " Blend files... collapses them to one row per host, IP or other field."
		self.say(text)
		if self.leftOut:
			self.showSplit()
		if tally["errors"]:
			self.fail("\n".join(tally["errors"][:12]))

	def removeFile(self):
		if self.busy:
			self.say("Still busy with the last job.")
			return
		picked = self.fileTree.selection()
		if not picked:
			self.say("Pick a file in the list first.")
			return
		names = ", ".join(self.table.files[int(i)]["name"] for i in picked)
		gone = {int(i) for i in picked}
		blended = any(gone.intersection(r.files or ()) for r in self.builder.rows)
		question = "Take %s out of this session? The file on disk isn't touched." % names
		if blended:
			question += " The new CSV was blended from it, so that gets emptied too."
		if not messagebox.askyesno(APP, question, parent=self.root):
			return
		if blended:
			self.builder.order, self.builder.rows, self.builder.filters, self.builder.sorts, self.blendIssues = [], [], {}, [], []
		for fileId in gone:
			self.table.removeFile(fileId)
			self.fileTree.delete(str(fileId))
		self.source.rows = self.table.rows
		self.builder.rows = [r for r in self.builder.rows if r.fileId not in gone]
		# columns that only those files had go too
		empty = {i for i, c in enumerate(self.table.columns) if not c.builtIn and not c.files and not c.made}
		for view in (self.source, self.builder):
			view.order = [c for c in view.order if c not in empty]
			view.filters = {c: f for c, f in view.filters.items() if c not in empty}
			view.sorts = [s for s in view.sorts if s[0] not in empty]
		self.forgetUndo()
		self.refresh()
		self.fillFixes()
		self.say("Took out %s." % names)

	# --- the fixes list
	def fillFixes(self):
		self.fixTree.delete(*self.fixTree.get_children())
		self.fixItems = {}
		wanted = [i for i in self.table.issues if i.level == "check" or not self.onlyChecks.get()]
		for fileId, info in self.table.files.items():
			mine = [i for i in wanted if i.fileId == fileId]
			if not mine:
				continue
			self.fixTree.insert("", "end", values=("", info["name"]))
			for issue in mine:
				item = self.fixTree.insert("", "end", values=(issue.line or "", issue.text), tags=(issue.level,))
				self.fixItems[item] = issue
		if self.blendIssues:
			self.fixTree.insert("", "end", values=("", "Blended rows"))
		for issue in self.blendIssues:
			item = self.fixTree.insert("", "end", values=("", issue.text), tags=(issue.level,))
			self.fixItems[item] = issue
		checks = sum(1 for i in self.table.issues + self.blendIssues if i.level == "check")
		self.sidePanel.tab(1, text=" Fixes (%s) " % format(checks, ",") if checks else " Fixes ")

	def onFix(self, _event=None):
		picked = self.fixTree.selection()
		issue = self.fixItems.get(picked[0]) if picked else None
		if issue is None:
			return
		text = issue.text
		if issue.before:
			text += ("\n\n" if issue.row else "\n\nIn the file:\n") + issue.before[:600]
		if issue.after:
			text += ("\n\n" if issue.row else "\n\nNow:\n") + issue.after[:600]
		self.fixText.configure(state="normal")
		self.fixText.delete("1.0", "end")
		self.fixText.insert("1.0", text)
		self.fixText.configure(state="disabled")
		if issue.row in self.builder.shown:
			self.builderGrid.goTo(self.builder.shown.index(issue.row))
		if issue.line:
			for index, row in enumerate(self.source.shown):
				if row.fileId == issue.fileId and row.line == issue.line:
					self.sourceGrid.goTo(index)
					return

	# --- search
	def searchSoon(self):
		if self.searchJob:
			self.root.after_cancel(self.searchJob)
		self.searchJob = self.root.after(350, self.search)

	def search(self):
		self.searchJob = None
		for view in (self.source, self.builder):
			view.query = self.searchText.get()[:500]
			view.onlyMatches = bool(self.onlyMatches.get())
		self.refresh()
		if self.source.query.strip():
			self.say("%s in the imported data and %s in the new CSV contain \"%s\"." % (plural(self.source.matchCount, "row"), format(self.builder.matchCount, ","), self.source.query.strip()))

	def findNext(self, step):
		if self.searchJob:
			self.root.after_cancel(self.searchJob)
			self.search()
		grid, view = self.active, self.active.view
		needle = view.query.strip().casefold()
		count = len(view.shown)
		if not needle or not count:
			return
		start = grid.cursor[0] if grid.cursor else -step
		for offset in range(1, count + 1):
			index = (start + step * offset) % count
			if view.matches(view.shown[index], needle):
				column = next(c for c in view.order if needle in view.shown[index].values[c].casefold())
				grid.cursor = (index, column)
				grid.goTo(index, column)
				return
		self.say("No match in this table.")

	# --- what the grids call
	def onSelect(self, grid):
		self.active = grid
		if grid.cursor and grid.cursor[1] is not None and grid.pickedRows and grid.cursor[0] < len(grid.view.shown):
			row, column = grid.view.shown[grid.cursor[0]], grid.cursor[1]
			if column < len(row.values):
				origin = " (was %s)" % row.raw[column] if row.raw and column in row.raw else ""
				self.say("%s picked.   %s: %s%s" % (plural(len(grid.pickedRows), "row"), self.table.columns[column].name, " ".join(row.values[column].split())[:300], origin))
		elif grid.pickedColumns:
			self.say("%s picked." % plural(len(grid.pickedColumns), "column"))

	def onEdit(self, row, column, value):
		old, raw, flag = row.values[column], (row.raw or {}).get(column), row.flag

		def back():
			row.values[column], row.flag = old, flag
			if raw is not None:
				row.raw[column] = raw

		self.remember("edit", back)
		if raw is not None:
			del row.raw[column]
		row.values[column] = value[:engine.MAX_CELL_CHARS]
		if row.flag == "check":
			# a row someone has corrected by hand no longer needs a look
			row.flag = "fixed"
		self.refresh()

	def targetGrid(self, x, y):
		widget = self.root.winfo_containing(x, y)
		return next((g for g in (self.sourceGrid, self.builderGrid) if widget is g.canvas), None)

	def onDragMove(self, grid, kind, x, y):
		if self.ghost is None:
			count = len(grid.pickedRows) if kind == "rows" else len(grid.pickedColumns)
			self.ghost = tk.Label(self.root, text=" %s " % plural(count, kind[:-1]), background="#257de0", foreground="white")
		self.ghost.place(x=x - self.root.winfo_rootx() + 16, y=y - self.root.winfo_rooty() + 16)
		self.ghost.lift()
		target = self.targetGrid(x, y)
		for other in (self.sourceGrid, self.builderGrid):
			wants = other is target and kind == "columns" and not (target is self.sourceGrid and grid is self.builderGrid)
			other.showDrop(other.dropPosition(x - other.canvas.winfo_rootx()) if wants else None)

	def onDragEnd(self, grid, kind, x, y):
		if self.ghost is not None:
			self.ghost.destroy()
			self.ghost = None
		target = self.targetGrid(x, y)
		self.sourceGrid.showDrop(None)
		self.builderGrid.showDrop(None)
		if target is None:
			return
		position = target.dropPosition(x - target.canvas.winfo_rootx())
		if target is grid:
			if kind == "columns":
				self.remember("move columns")
				grid.view.moveColumns(set(grid.pickedColumns), position)
				self.refresh()
		elif target is self.builderGrid:
			if kind == "columns":
				self.addColumns(grid.chosenColumns(), position)
			else:
				self.addRows(grid.chosenRows())
		else:
			self.removePicked(grid)

	# --- building the new CSV
	def addColumns(self, columns, position=None):
		columns = [c for c in columns if c not in self.builder.order]
		if not columns:
			self.say("Pick one or more column headers above that aren't in the new CSV yet.")
			return
		self.remember("add columns")
		at = len(self.builder.order) if position is None else position
		self.builder.order[at:at] = columns
		text = "Added %s." % plural(len(columns), "column")
		if not self.builder.rows:
			self.builder.rows = list(self.source.shown)
			text += " Brought in the %s showing above." % plural(len(self.builder.rows), "row")
		self.refresh()
		self.say(text)

	def addRows(self, rows):
		have = set(self.builder.rows)
		fresh = [r for r in rows if r not in have]
		if not fresh:
			self.say("Pick one or more rows above that aren't in the new CSV yet.")
			return
		self.remember("add rows")
		if not self.builder.order:
			self.builder.order = [c for c in self.source.order if not self.table.columns[c].builtIn]
		self.builder.rows = self.builder.rows + fresh
		self.refresh()
		self.say("Added %s." % plural(len(fresh), "row"))

	def addPickedColumns(self):
		self.addColumns(self.sourceGrid.chosenColumns())

	def addPickedRows(self):
		self.addRows(self.sourceGrid.chosenRows())

	def removePicked(self, grid):
		if grid is self.sourceGrid:
			columns = set(grid.pickedColumns)
			if columns:
				self.hideColumns(columns)
			else:
				self.say("Rows stay in the imported data. Filter them out, or take them out of the new CSV below.")
			return
		if not grid.pickedColumns and not grid.pickedRows:
			self.say("Pick rows or columns in the new CSV first.")
			return
		self.remember("take out")
		if grid.pickedColumns:
			self.dropFromView(self.builder, set(grid.pickedColumns))
		else:
			self.builder.rows = [r for r in self.builder.rows if r not in grid.pickedRows]
		self.refresh()

	def dropFromView(self, view, columns):
		view.order = [c for c in view.order if c not in columns]
		view.filters = {c: f for c, f in view.filters.items() if c not in columns}
		view.sorts = [s for s in view.sorts if s[0] not in columns]

	def hideColumns(self, columns):
		self.remember("hide columns")
		self.dropFromView(self.source, columns)
		self.refresh()
		self.say("Hid %s. Columns... brings them back." % plural(len(columns), "column"))

	def startBlend(self):
		"""Look for the linking field on a thread, then open the Blend window."""
		if self.busy:
			self.say("Still busy with the last job.")
			return
		if len({r.fileId for r in self.source.shown}) < 2:
			self.say("Blending needs rows from at least two files showing above.")
			return
		self.setBusy("Looking for the field that links the files...")
		rows, columns = list(self.source.shown), list(self.source.order)

		def look():
			linker = blend.Linker(self.table, rows, columns)
			if linker.isSure():
				# the window asks for this first, so have it ready
				linker.resolve(linker.options[0][1])
			return ("linked", linker)

		self.runJob(look)

	def runJob(self, job):
		def work():
			try:
				self.queue.put(job())
			except engine.CsvError as error:
				self.queue.put(("failed", str(error)))
			except Exception as error:
				crash_log.record("A job failed", error)
				self.queue.put(("failed", crash_log.explain(error)))

		threading.Thread(target=work, daemon=True).start()

	def finishBlend(self, result, name, matchedBy):
		self.endBusy()
		self.remember("blend files")
		self.builder.rows, self.builder.order, self.builder.filters, self.builder.sorts = result.rows, result.order, {}, []
		for c in {c for r in result.rows if r.raw for c in r.raw}:
			self.table.columns[c].epoch = True
		self.table.setTimeZone(self.table.useLocal)
		self.blendIssues = result.issues
		self.builderGrid.widths.clear()
		self.refresh()
		self.fillFixes()
		self.say("Blended %s into %s, one for each %s. Undo brings back what was there." % (plural(result.stats["rowsIn"], "row"), format(result.stats["rowsOut"], ","), name))
		self.showSummary(result, matchedBy)

	def clearBuilder(self):
		if self.builder.order or self.builder.rows:
			self.remember("start over")
			self.builder.order, self.builder.rows, self.builder.filters, self.builder.sorts, self.blendIssues = [], [], {}, [], []
			self.fillFixes()
			self.refresh()

	def clearView(self, view):
		self.remember("clear filters and sort")
		view.filters, view.sorts = {}, []
		self.refresh()

	def copyPicked(self, grid):
		view = grid.view
		columns = grid.chosenColumns() or view.order
		rows = grid.chosenRows() or (view.shown if grid.pickedColumns else [])
		if not rows:
			return
		clean = lambda text: engine.safeCell(re.sub(r"[\t\r\n]+", " ", text))
		lines = ["\t".join(clean(self.table.columns[c].name) for c in columns)]
		lines += ["\t".join(clean(r.values[c]) for c in columns) for r in rows]
		self.root.clipboard_clear()
		self.root.clipboard_append("\n".join(lines))
		self.say("Copied %s." % plural(len(rows), "row"))

	# --- menus
	def popMenu(self, menu, event):
		try:
			menu.tk_popup(event.x_root, event.y_root)
		finally:
			menu.grab_release()

	def onRowMenu(self, grid, event):
		menu = tk.Menu(self.root, tearoff=False)
		if grid is self.sourceGrid:
			menu.add_command(label="Add rows to the new CSV", command=self.addPickedRows)
		else:
			menu.add_command(label="Take rows out", command=lambda: self.removePicked(grid))
		menu.add_command(label="Copy", command=lambda: self.copyPicked(grid))
		index, column = grid.cursor
		if column is not None:
			value = grid.view.shown[index].values[column]
			menu.add_separator()
			menu.add_command(label="Edit cell", command=lambda: grid.startEdit(index, column))
			menu.add_command(label="Only show rows with this value", command=lambda: self.applyFilter(grid.view, column, "is one of", {value}))
		self.popMenu(menu, event)

	def onHeaderMenu(self, grid, column, event):
		view, info = grid.view, self.table.columns[column]
		if column not in grid.pickedColumns:
			grid.pickColumn(column)
		menu = tk.Menu(self.root, tearoff=False)
		menu.add_command(label="Sort smallest first (A to Z)", command=lambda: self.applySort(view, column, False))
		menu.add_command(label="Sort largest first (Z to A)", command=lambda: self.applySort(view, column, True))
		menu.add_command(label="Filter...", command=lambda: self.showFilter(view, column))
		if column in view.filters:
			menu.add_command(label="Clear this filter", command=lambda: self.applyFilter(view, column, None))
		menu.add_separator()
		menu.add_command(label="Move left", command=lambda: self.shiftColumn(view, column, -1))
		menu.add_command(label="Move right", command=lambda: self.shiftColumn(view, column, 1))
		if grid is self.sourceGrid:
			menu.add_command(label="Add to the new CSV", command=self.addPickedColumns)
			menu.add_command(label="Hide", command=lambda: self.hideColumns(set(grid.pickedColumns)))
		else:
			menu.add_command(label="Take out", command=lambda: self.removePicked(grid))
		if not info.builtIn:
			menu.add_separator()
			menu.add_command(label="Rename...", command=lambda: self.renameColumn(column))
			if info.epoch:
				menu.add_command(label="Put the epoch numbers back", command=lambda: self.epochBack(column))
			else:
				menu.add_command(label="Turn epoch times into dates", command=lambda: self.epochToDates(column))
			others = tk.Menu(menu, tearoff=False)
			for other in [c for c in view.order if c != column and not self.table.columns[c].builtIn][:40]:
				others.add_command(label=self.table.columns[other].name, command=lambda o=other: self.combineColumns(column, o))
			menu.add_cascade(label="Combine into", menu=others)
		self.popMenu(menu, event)

	def applySort(self, view, column, descending):
		self.remember("sort")
		view.sortBy(column, descending)
		self.refresh()

	def applyFilter(self, view, column, op, value="", value2=""):
		self.remember("filter")
		if op is None:
			view.filters.pop(column, None)
		else:
			view.setFilter(column, op, value, value2)
		self.refresh()

	def shiftColumn(self, view, column, step):
		at = view.order.index(column)
		if 0 <= at + step < len(view.order):
			self.remember("move column")
			view.order.insert(at + step, view.order.pop(at))
			self.refresh()

	def renameColumn(self, column):
		info = self.table.columns[column]
		name = simpledialog.askstring(APP, "New name for this column:", initialvalue=info.name, parent=self.root)
		name = " ".join((name or "").split())[:200]
		if not name or name == info.name:
			return
		if any(c is not info and c.name.casefold() == name.casefold() for c in self.table.columns):
			self.fail("Another column is already called %s. Use Combine into to join them." % name)
			return
		self.remember("rename")
		info.name = name
		self.refresh()

	def epochToDates(self, column):
		count, kinds = self.table.convertEpoch(column)
		if not count:
			self.say("No epoch times in %s. They have 10, 13, 16 or 19 digits and fall between 2001 and five years from now." % self.table.columns[column].name)
			return
		self.remember("epoch to dates", lambda: self.table.revertEpoch(column))
		self.refresh()
		self.say("Turned %s (%s) into dates." % (plural(count, "epoch time"), ", ".join(kinds)))

	def epochBack(self, column):
		rows = [r for r in self.table.allRows() if r.raw and column in r.raw]
		self.table.revertEpoch(column)
		self.remember("put epoch back", lambda: self.table.convertEpoch(column, rows))
		self.refresh()

	def combineColumns(self, column, into):
		source, target = self.table.columns[column], self.table.columns[into]
		wasEpoch = target.epoch
		files = set(target.files)
		moved, clashes = self.table.mergeColumns(column, into)

		def back():
			for row, value, before, raw in moved:
				row.values[column], row.values[into] = value, before
				if raw is not None:
					row.raw[column] = row.raw.pop(into)
			target.epoch, target.files = wasEpoch, files

		self.remember("combine columns", back)
		if clashes:
			self.say("Moved %s. %s already had a different value, so those stay in %s." % (plural(len(moved), "value"), plural(clashes, "row"), source.name))
		else:
			target.files |= source.files
			self.dropFromView(self.source, {column})
			self.dropFromView(self.builder, {column})
			self.say("Combined %s into %s (%s)." % (source.name, target.name, plural(len(moved), "value")))
		self.refresh()

	# --- popups
	def showFilter(self, view, column):
		name = self.table.columns[column].name
		box = Popup(self, "Filter %s" % name)
		now = view.filters.get(column, {"op": "contains", "value": "", "value2": ""})
		op = tk.StringVar(value=now["op"])
		isList = now["op"] == "is one of"
		first, second = tk.StringVar(value="" if isList else now["value"]), tk.StringVar(value=now["value2"])
		row = ttk.Frame(box.body)
		row.pack(fill="x")
		ttk.Label(row, text="Show rows where %s" % name[:40]).pack(anchor="w")
		ttk.Combobox(row, textvariable=op, values=[o for o in engine.FILTER_OPS if o != "is one of"], state="readonly", width=18).pack(side="left", pady=4)
		entry = ttk.Entry(row, textvariable=first, width=24)
		entry.pack(side="left", padx=4)
		ttk.Label(row, text="and").pack(side="left")
		ttk.Entry(row, textvariable=second, width=16).pack(side="left", padx=4)
		ttk.Label(box.body, text="Or pick values (Ctrl or Shift for several):").pack(anchor="w", pady=(8, 2))
		counts = engine.Counter(r.values[column] for r in view.rows)
		common = counts.most_common(1000)
		frame, tree = self.makeTree(box.body, (("Value", 320, "w"), ("Rows", 80, "e")), height=12)
		frame.pack(fill="both", expand=True)
		for i, (value, count) in enumerate(common):
			tree.insert("", "end", iid=str(i), values=(" ".join(value.split())[:200] or "(blank)", format(count, ",")))
		if isList:
			tree.selection_set([str(i) for i, (v, _) in enumerate(common) if v in now["value"]])
		if len(counts) > len(common):
			ttk.Label(box.body, text="Showing the 1,000 most common of %s." % format(len(counts), ",")).pack(anchor="w")

		def apply():
			picked = {common[int(i)][0] for i in tree.selection()}
			choice, needs = op.get(), op.get() not in ("is blank", "is not blank")
			if first.get().strip() or not needs or not picked:
				if choice == "is one of" or (needs and not first.get().strip()) or (choice == "between" and not second.get().strip()):
					self.say("Type a value, or pick some from the list.")
					return
				self.applyFilter(view, column, choice, first.get(), second.get())
			else:
				self.applyFilter(view, column, "is one of", picked)
			box.destroy()

		# typing a condition and picking values are alternatives, so one clears the other
		tree.bind("<<TreeviewSelect>>", lambda e: first.set("") if tree.selection() else None)
		entry.bind("<Key>", lambda e: tree.selection_set(()))
		box.bind("<Return>", lambda e: apply())
		ttk.Button(box.buttons, text="Apply", command=apply).pack(side="left")
		ttk.Button(box.buttons, text="Clear this filter", command=lambda: (self.applyFilter(view, column, None), box.destroy())).pack(side="left", padx=4)
		box.show(entry)

	def showColumns(self):
		box = Popup(self, "Columns")
		total = len(self.table.files)
		ttk.Label(box.body, text="Headers that match apart from capitals, spaces and punctuation were joined.\nDouble-click a column to show or hide it.").pack(anchor="w")
		frame, tree = self.makeTree(box.body, (("Showing", 70, "w"), ("Column", 220, "w"), ("In files", 80, "e"), ("Also spelled", 260, "w")), height=18)
		frame.pack(fill="both", expand=True, pady=6)

		def fill():
			tree.delete(*tree.get_children())
			for i, column in enumerate(self.table.columns):
				if column.files or column.builtIn:
					spellings = ", ".join(sorted(column.spellings - {column.name}))
					tree.insert("", "end", iid=str(i), values=("Yes" if i in self.source.order else "", column.name, "" if column.builtIn else "%d of %d" % (len(column.files), total), spellings))

		def setShown(columns):
			self.remember("show or hide columns")
			keep = [c for c in self.source.order if c in columns]
			self.dropFromView(self.source, set(self.source.order) - set(columns))
			self.source.order = keep + [c for c in columns if c not in keep]
			self.refresh()
			fill()

		def toggle(event):
			item = tree.identify_row(event.y)
			if item:
				i = int(item)
				setShown([c for c in self.source.order if c != i] if i in self.source.order else self.source.order + [i])

		tree.bind("<Double-Button-1>", toggle)
		fill()
		ttk.Button(box.buttons, text="Show only common columns", command=lambda: setShown([0] + self.table.commonColumns())).pack(side="left")
		ttk.Button(box.buttons, text="Show all", command=lambda: setShown([i for i, c in enumerate(self.table.columns) if c.files or c.builtIn])).pack(side="left", padx=4)
		box.show()

	def showBlend(self, linker):
		ask, missing, leaveOut, noTime = "(pick a field)", "(not in this file)", "(leave this file out)", "(none)"
		modes = {"one": "Newest value", "each": "Newest, plus one per file", "all": "Every value", "apart": "Kept separate"}
		nothing = "(nothing else)"
		columns, files, options = self.table.columns, linker.files, {o[0]: o[1] for o in linker.options}
		saved = {f: self.settings["blends"].get(self.layoutOf(linker, f)) for f in files}
		known = all(isinstance(entry, dict) for entry in saved.values()) and len({str(entry.get("goal")) for entry in saved.values()}) == 1
		sure = known or linker.isSure()
		box = Popup(self, "Blend files")
		top = ttk.Frame(box.body)
		top.pack(fill="x")
		ttk.Label(top, text="Make one row for each", font=self.sourceGrid.bold).pack(side="left")
		goal = ttk.Combobox(top, values=list(options), state="readonly", width=30)
		goal.pack(side="left", padx=8)
		ttk.Label(top, text="and each", font=self.sourceGrid.bold).pack(side="left")
		detail = ttk.Combobox(top, values=[nothing], state="readonly", width=24)
		detail.set(nothing)
		detail.pack(side="left", padx=8)
		head = tk.StringVar()
		title = ttk.Label(box.body, textvariable=head)
		title.pack(anchor="w", pady=(4, 8))

		# a long file list scrolls
		holder = ttk.Frame(box.body)
		holder.pack(fill="x")
		canvas = tk.Canvas(holder, highlightthickness=0, background=ttk.Style(self.root).lookup("TFrame", "background") or "#f0f0f0")
		bar = ttk.Scrollbar(holder, orient="vertical", command=canvas.yview)
		canvas.configure(yscrollcommand=bar.set)
		form = ttk.Frame(canvas)
		canvas.create_window(0, 0, anchor="nw", window=form)
		for i, text in enumerate(("File", "Field that links it", "Time of each row", "")):
			ttk.Label(form, text=text, foreground="#555").grid(row=0, column=i, sticky="w", padx=8 if i else 0)
		chosen, times, counts = {}, {}, {}
		for i, f in enumerate(files, 1):
			ttk.Label(form, text=self.table.files[f]["name"][:44]).grid(row=i, column=0, sticky="w", pady=2)
			chosen[f], counts[f] = tk.StringVar(value=ask), tk.StringVar()
			times[f] = tk.StringVar(value=noTime if linker.times[f] is None else columns[linker.times[f]].name)
			names = [columns[c].name for c in linker.columns[f]]
			for at, variable, choices, width in ((1, chosen[f], names + [missing, leaveOut], 26), (2, times[f], names + [noTime], 22)):
				field = ttk.Combobox(form, textvariable=variable, values=choices, state="readonly", width=width)
				field.grid(row=i, column=at, padx=8, pady=2)
				# the wheel must not change a choice by accident
				field.bind("<MouseWheel>", lambda e: "break")
				if at == 1:
					field.bind("<<ComboboxSelected>>", lambda e, f=f: pick(f))
			ttk.Label(form, textvariable=counts[f], width=30).grid(row=i, column=3, sticky="w")

		helpers = tk.BooleanVar(value=True)
		ttk.Checkbutton(box.body, text="Place rows without it by another id (serial, device ID, asset tag, MAC, host name, IP, email) when that points to one record", variable=helpers, command=lambda: fill()).pack(anchor="w", pady=(8, 0))
		row = ttk.Frame(box.body)
		row.pack(fill="x", pady=(8, 0))
		ttk.Label(row, text="When values differ, keep").pack(side="left")
		keep = ttk.Combobox(row, values=["the newest", "all of them, newest first"] + ["%d. %s" % (i, self.table.files[f]["name"]) for i, f in enumerate(files, 1)], state="readonly", width=34)
		keep.current(0 if any(c is not None for c in linker.times.values()) else 2)
		keep.pack(side="left", padx=8)
		ttk.Label(box.body, text="Columns that several files have. Double-click one to change how it comes out:").pack(anchor="w", pady=(10, 2))
		frame, tree = self.makeTree(box.body, (("Column", 190, "w"), ("Also called", 250, "w"), ("In the new CSV", 190, "w")), height=7)
		frame.pack(fill="both", expand=True)
		state = {"links": {}, "shared": [], "modes": {}, "details": {}, "ownDetail": False}

		def readColumn(f, variable):
			return next((c for c in linker.columns[f] if columns[c].name == variable.get()), None)

		def fill():
			links = state["links"] = {f: readColumn(f, chosen[f]) for f in files if chosen[f].get() != leaveOut}
			linked = any(c is not None for c in links.values())
			ready = len(links) > 1 and linked and all(chosen[f].get() != ask for f in links)
			for f in files:
				counts[f].set("")
			if linked:
				keys = linker.resolve(links, helpers.get())[0]
				seen = engine.Counter(k for mine in keys.values() for k in set(mine) if k)
				for f, mine in keys.items():
					counts[f].set("%s of %s rows match" % (format(sum(1 for k in mine if k and seen[k] > 1), ","), format(len(mine), ",")))
				labels = linker.detailLabels(links)
				detail.configure(values=[nothing] + labels)
				if not state["ownDetail"]:
					detail.set(linker.guessDetail(links, keys) or nothing)
				elif detail.get() not in labels:
					detail.set(nothing)
			state["details"] = linker.detailColumns(links, detail.get())
			state["shared"] = linker.shared(links, state["details"].values())
			tree.delete(*tree.get_children())
			for i, entry in enumerate(state["shared"]):
				entry["mode"] = state["modes"].get(entry["target"], entry["mode"])
				tree.insert("", "end", iid=str(i), values=(columns[entry["target"]].name, ", ".join(columns[c].name for c in entry["members"][1:]), modes[entry["mode"]]))
			if not ready:
				head.set("Which field links these files? Choose it above, or pick the one that holds the same thing in each file.")
			elif known:
				head.set("Set up the way you blended these exports last time. Check it, then press Blend.")
			else:
				head.set("Check how the files link, then press Blend. Capitals don't matter, and web01 matches web01.corp.example.")
			if ready and state["details"]:
				head.set(head.get() + "\nOne row for each %s of a record keeps the facts about it together. Choose %s for one row with a list." % (detail.get(), nothing))
			title.configure(foreground="#555" if ready else "#b04a00")
			go.configure(state="normal" if ready else "disabled")

		def setLinks(picks, onlyWaiting=False):
			kinds = {linker.kinds[c][0] for c in picks.values() if c is not None}
			for f, c in picks.items():
				if not onlyWaiting or (c is not None and chosen[f].get() == ask):
					canHelp = any(linker.helpers(f, k) for k in kinds)
					chosen[f].set(columns[c].name if c is not None else missing if canHelp else ask)

		def choose(_event=None):
			setLinks(options[goal.get()])
			fill()

		def pick(f):
			# one answer fills in the files still waiting for one
			column = readColumn(f, chosen[f])
			if column is not None:
				setLinks(linker.suggest(f, column)[0], True)
				kind = blend.kindLabel(linker.kinds[column][0])
				goal.set(kind if kind in options else columns[column].name)
			fill()

		def toggle(event):
			item = tree.identify_row(event.y)
			if item:
				entry = state["shared"][int(item)]
				steps = ["one", "each", "all"] + (["apart"] if len(entry["members"]) > 1 else [])
				state["modes"][entry["target"]] = steps[(steps.index(entry["mode"]) + 1) % len(steps)]
				fill()

		def apply():
			links, shared = state["links"], [s for s in state["shared"] if s["mode"] != "apart"]
			stems = engine.uniqueNames([Path(self.table.files[f]["name"]).stem[:40] for f in files])
			try:
				for entry in shared:
					if entry["mode"] == "each":
						having = [(f, stem) for f, stem in zip(files, stems) if f in links and any(c in linker.columns[f] for c in entry["members"])]
						entry["columns"] = {f: self.table.makeColumn("%s (%s)" % (columns[entry["target"]].name, stem)) for f, stem in having}
				matchedBy = self.table.makeColumn("Matched by")
			except engine.CsvError as error:
				self.fail(error)
				return
			self.table.padRows()
			when = {f: readColumn(f, times[f]) for f in links}
			rule = ("newest", "all")[keep.current()] if keep.current() < 2 else files[keep.current() - 2]
			useHelpers, details = helpers.get(), dict(state["details"])
			name = goal.get() + (" and " + detail.get() if details else "")
			for f, c in links.items():
				self.settings["blends"][self.layoutOf(linker, f)] = {"goal": goal.get(), "detail": detail.get(), "link": "" if c is None else columns[c].key, "time": "" if when[f] is None else columns[when[f]].key}
			for old in list(self.settings["blends"])[:-MAX_SAVED_BLENDS]:
				del self.settings["blends"][old]
			saveSettings(self.settings)
			box.destroy()
			self.setBusy("Blending...")
			self.runJob(lambda: ("blended", blend.blendRows(linker, links, when, matchedBy, rule, shared, useHelpers, details), name, matchedBy))

		def chooseDetail(_event=None):
			state["ownDetail"] = True
			fill()

		goal.bind("<<ComboboxSelected>>", choose)
		detail.bind("<<ComboboxSelected>>", chooseDetail)
		tree.bind("<Double-Button-1>", toggle)
		go = ttk.Button(box.buttons, text="Blend", command=apply)
		go.pack(side="left")
		box.chosen, box.goal, box.go, box.keep, box.choose, box.pick, box.state, box.head, box.detail, box.chooseDetail = chosen, goal, go, keep, choose, pick, state, head, detail, chooseDetail
		if known:
			byKey = {f: {columns[c].key: columns[c].name for c in linker.columns[f]} for f in files}
			goal.set(str(saved[files[0]].get("goal"))[:200])
			detail.set(str(saved[files[0]].get("detail"))[:200])
			state["ownDetail"] = True
			for f, entry in saved.items():
				chosen[f].set(byKey[f].get(str(entry.get("link")), missing))
				times[f].set(byKey[f].get(str(entry.get("time")), noTime))
		elif sure:
			goal.current(0)
			setLinks(linker.options[0][1])
		fill()
		form.update_idletasks()
		canvas.configure(width=form.winfo_reqwidth(), height=min(form.winfo_reqheight(), 280), scrollregion=(0, 0, form.winfo_reqwidth(), form.winfo_reqheight()))
		if form.winfo_reqheight() > 280:
			bar.pack(side="right", fill="y")
		canvas.pack(side="left", fill="both", expand=True)
		self.say("Check the Blend window, then press Blend." if sure else "Choose what links the files.")
		box.show()

	def layoutOf(self, linker, f):
		"""Names one system's export by its headers, so the same export is recognised next time. Only a hash is kept."""
		keys = sorted(self.table.columns[c].key for c in linker.columns[f])
		return hashlib.sha256("\n".join(keys).encode("utf-8", errors="replace")).hexdigest()[:20]

	def showSummary(self, result, matchedBy):
		stats, box = result.stats, Popup(self, "Blend summary")
		ttk.Label(box.body, text="%s became %s." % (plural(stats["rowsIn"], "row"), format(stats["rowsOut"], ",")), font=self.sourceGrid.bold).pack(anchor="w")
		frame, tree = self.makeTree(box.body, (("File", 230, "w"), ("Rows", 80, "e"), ("Matched another file", 140, "e"), ("Only in this file", 110, "e"), ("Not placed", 100, "e")), height=min(max(len(result.files), 2), 12))
		frame.pack(fill="both", expand=True, pady=8)
		for name, *numbers in result.files:
			tree.insert("", "end", values=[name] + [format(n, ",") for n in numbers])
		lines = ["Every imported row is counted once in this table."]
		if stats["helped"]:
			lines.append("%s had no usable value in the linking field and were placed by another id." % plural(stats["helped"], "row"))
		if stats["unclear"]:
			lines.append("%s use a short host name that exists in two domains, so they were kept apart." % plural(stats["unclear"], "row"))
		if stats["shared"]:
			lines.append("%s have only an id that several records share, such as one address for many hosts, so they stay on their own." % plural(stats["shared"], "row"))
		if stats["duplicates"]:
			lines.append("%s with nothing to match on removed." % plural(stats["duplicates"], "duplicate"))
		lines.append("%s lost to a newer one. Save differences lists each one with what was kept. Apart from older times, nothing else was dropped." % plural(len(result.differences), "value"))
		lines.append("The last two columns of the new CSV say how each row was matched and which files it came from.")
		for text in lines:
			ttk.Label(box.body, text=text).pack(anchor="w")

		def save():
			name = filedialog.asksaveasfilename(parent=box, title="Save the differences", defaultextension=".csv", filetypes=[("CSV", "*.csv")], initialdir=self.settings["lastDir"] or None, initialfile="differences.csv")
			if name:
				try:
					blend.saveDifferences(name, result.differences)
					self.say("Saved %s to %s." % (plural(len(result.differences), "difference"), name))
				except OSError as error:
					self.fail("Couldn't save: %s" % (error.strerror or error))

		def unmatched():
			box.destroy()
			self.applyFilter(self.builder, matchedBy, "is one of", {blend.ONE_FILE, *blend.NOT_PLACED.values()})

		ttk.Button(box.buttons, text="Show unmatched rows", command=unmatched).pack(side="left")
		ttk.Button(box.buttons, text="Save differences...", command=save, state="normal" if result.differences else "disabled").pack(side="left", padx=4)
		box.show()

	def showDedupe(self, grid):
		view = grid.view
		columns = [c for c in view.order if not self.table.columns[c].builtIn]
		if not columns or not view.rows:
			self.say("There are no rows here yet.")
			return
		where = "imported data" if grid is self.sourceGrid else "new CSV"
		box = Popup(self, "Remove duplicates")
		ttk.Label(box.body, text="In the %s, rows are duplicates when these columns all match:" % where).pack(anchor="w")
		holder = ttk.Frame(box.body)
		holder.pack(fill="both", expand=True, pady=6)
		listing = tk.Listbox(holder, selectmode="multiple", height=14, width=46, exportselection=False)
		bar = ttk.Scrollbar(holder, orient="vertical", command=listing.yview)
		listing.configure(yscrollcommand=bar.set)
		bar.pack(side="right", fill="y")
		listing.pack(side="left", fill="both", expand=True)
		for column in columns:
			listing.insert("end", self.table.columns[column].name)
		listing.select_set(0, "end")
		ignoreCase, keepLast = tk.BooleanVar(value=True), tk.BooleanVar()
		found = tk.StringVar()

		def count(*_):
			chosen = [columns[i] for i in listing.curselection()]
			removed = engine.dedupeRows(view.rows, chosen, ignoreCase.get(), keepLast.get())[1] if chosen else []
			found.set("%s to remove" % plural(len(removed), "duplicate"))

		ttk.Checkbutton(box.body, text="Treat capitals and small letters as the same", variable=ignoreCase, command=count).pack(anchor="w")
		ttk.Checkbutton(box.body, text="Keep the last one instead of the first", variable=keepLast, command=count).pack(anchor="w")
		ttk.Label(box.body, textvariable=found, font=self.sourceGrid.bold).pack(anchor="w", pady=(6, 0))
		listing.bind("<<ListboxSelect>>", count)

		def apply():
			chosen = [columns[i] for i in listing.curselection()]
			if not chosen:
				return
			kept, removed = engine.dedupeRows(view.rows, chosen, ignoreCase.get(), keepLast.get())
			box.destroy()
			if not removed:
				self.say("No duplicates.")
				return
			self.remember("remove duplicates")
			view.rows = kept
			if view is self.source:
				self.table.rows = kept
			self.refresh()
			self.say("Removed %s from the %s. Undo brings them back." % (plural(len(removed), "duplicate"), where))

		ttk.Button(box.buttons, text="Remove", command=apply).pack(side="left")
		ttk.Button(box.buttons, text="All columns", command=lambda: (listing.select_set(0, "end"), count())).pack(side="left", padx=4)
		ttk.Button(box.buttons, text="No columns", command=lambda: (listing.select_clear(0, "end"), count())).pack(side="left")
		count()
		box.show()

	# --- saving
	def saveCsv(self):
		if not self.builder.order or not self.builder.shown:
			self.say("The new CSV is empty. Drag columns or rows into it first.")
			return
		name = filedialog.asksaveasfilename(parent=self.root, title="Save the new CSV", defaultextension=".csv", filetypes=[("CSV", "*.csv")], initialdir=self.settings["lastDir"] or None, initialfile="combined.csv")
		if name:
			try:
				count = engine.exportCsv(name, self.builder)
			except OSError as error:
				self.fail("Couldn't save: %s" % (error.strerror or error))
				return
			self.say("Saved %s to %s." % (plural(count, "row"), name))

	def showReport(self):
		hasData = bool(self.builder.order and self.builder.shown)
		if not hasData and not self.charts:
			self.say("Nothing to report yet. Fill the new CSV, or add a chart to the report on the Charts tab.")
			return
		box = Popup(self, "Report")
		form = ttk.Frame(box.body)
		form.pack(fill="x")
		fields = {}
		for i, (key, label, value) in enumerate((("title", "Title", "Data summary"), ("kicker", "Label above the title", "REPORT"), ("subtitle", "Subtitle", ""))):
			ttk.Label(form, text=label).grid(row=i, column=0, sticky="w", pady=2)
			fields[key] = tk.StringVar(value=value)
			ttk.Entry(form, textvariable=fields[key], width=48).grid(row=i, column=1, padx=8, pady=2)
		tooWide = len(self.builder.order) > engine.MAX_REPORT_COLUMNS
		table, numbers, sources, pdf = tk.BooleanVar(value=hasData and not tooWide), tk.BooleanVar(), tk.BooleanVar(value=hasData), tk.BooleanVar()
		limit = tk.StringVar(value="500")
		row = ttk.Frame(box.body)
		row.pack(fill="x", pady=(10, 0))
		ttk.Checkbutton(row, text="The new CSV as a table, up to", variable=table, state="normal" if hasData and not tooWide else "disabled").pack(side="left")
		ttk.Entry(row, textvariable=limit, width=6).pack(side="left", padx=4)
		ttk.Label(row, text="rows").pack(side="left")
		if tooWide:
			ttk.Label(box.body, text="A report page fits %d columns and the new CSV has %d, so the table is off." % (engine.MAX_REPORT_COLUMNS, len(self.builder.order))).pack(anchor="w")
		ttk.Label(box.body, text="Charts in the report: %d (add them on the Charts tab)" % len(self.charts)).pack(anchor="w", pady=2)
		ttk.Checkbutton(box.body, text="Put each chart's numbers under it", variable=numbers).pack(anchor="w")
		ttk.Checkbutton(box.body, text="List the files the rows came from", variable=sources).pack(anchor="w")
		ttk.Checkbutton(box.body, text="Build the PDF too", variable=pdf).pack(anchor="w")

		def save():
			name = filedialog.asksaveasfilename(parent=box, title="Save the report Markdown", defaultextension=".md", filetypes=[("Markdown", "*.md")], initialdir=self.settings["lastDir"] or None, initialfile="report.md")
			if not name:
				return
			view = self.builder if hasData else None
			try:
				rows = int(limit.get()) if limit.get().strip().isdigit() else 500
				path = self.writeReport(Path(name), {k: v.get() for k, v in fields.items()}, view, table.get(), rows, numbers.get(), sources.get())
			except (OSError, engine.CsvError) as error:
				self.fail("Couldn't save: %s" % error)
				return
			box.destroy()
			self.say("Saved %s." % path)
			if pdf.get():
				self.buildPdf(path)

		ttk.Button(box.buttons, text="Save...", command=save).pack(side="left")
		box.show()

	def writeReport(self, path, words, view, withTable, maxRows, chartNumbers, sources):
		stem = re.sub(r"[^A-Za-z0-9_-]+", "_", path.stem)[:40] or "report"
		charts = [dict(c, path="visuals/%s_chart%d.png" % (stem, i)) for i, c in enumerate(self.charts, 1)]
		text = engine.buildMarkdown(words["title"], words["kicker"], words["subtitle"], view, maxRows, charts, chartNumbers, sources, self.table.useLocal, withTable)
		if charts:
			(path.parent / "visuals").mkdir(exist_ok=True)
		for chart in charts:
			engine.writeSafely(path.parent / chart["path"], chart["png"])
		engine.writeSafely(path, text.encode("utf-8"))
		return path

	def buildPdf(self, mdPath):
		pdf = mdPath.with_suffix(".pdf")
		replace = pdf.exists()
		if replace and not messagebox.askyesno(APP, "%s is already there. Replace it?" % pdf.name, parent=self.root):
			return
		self.setBusy("Building %s..." % pdf.name)
		threading.Thread(target=self.pdfWorker, args=(mdPath, pdf, replace), daemon=True).start()

	def pdfWorker(self, mdPath, pdf, replace):
		# the console python next to pythonw, with its window turned off
		python = Path(sys.executable).with_name("python.exe")
		command = [str(python if python.is_file() else sys.executable), str(HERE / "md_to_pdf.py")] + (["--force"] if replace else []) + ["--", str(mdPath)]
		flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
		try:
			result = subprocess.run(command, cwd=str(mdPath.parent), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600, creationflags=flags)
			self.queue.put(("pdf", result.returncode == 0, pdf, (result.stdout + result.stderr).strip()))
		except Exception as error:
			crash_log.record("The report builder couldn't be run", error)
			self.queue.put(("pdf", False, pdf, str(error)))

	def finishPdf(self, worked, pdf, output):
		self.endBusy()
		if not worked:
			self.say("The PDF wasn't built.")
			self.fail("The PDF wasn't built:\n" + output[-800:])
			return
		self.say("Built %s." % pdf)
		if messagebox.askyesno(APP, "Built %s. Open it?" % pdf.name, parent=self.root):
			os.startfile(str(pdf))


# ------------------------------------------------------------ the Charts tab
class ChartPanel(ttk.Frame):
	def __init__(self, master, app):
		super().__init__(master, padding=6)
		self.app = app
		self.job = None
		self.image = self.photo = self.data = None
		form = ttk.Frame(self, width=300)
		form.pack(side="left", fill="y", padx=(0, 8))
		self.vars, self.boxes = {}, {}
		self.row = 0
		self.form = form
		self.combo("from", "Data from", ("New CSV", "Imported data"), "Imported data")
		self.combo("kind", "Chart", chart_draw.KINDS, "Bar")
		self.combo("group", "Group by", (NONE,), NONE)
		self.combo("measure", "Show", engine.MEASURES, "Count rows")
		self.combo("value", "Of column", (NONE,), NONE)
		self.combo("split", "Split by", (NONE,), NONE)
		self.combo("bucket", "Time step", engine.BUCKETS, "Auto")
		self.combo("order", "Order", ("Largest first", "Smallest first", "By name", "As they appear"), "Largest first")
		self.field("top", "Show top", "10")
		self.field("title", "Title", "")
		self.field("subtitle", "Subtitle", "")
		self.field("note", "Note below", "")
		self.combo("size", "Size", tuple(chart_draw.SIZES), "Wide (16:9)")
		self.vars["values"] = tk.BooleanVar(value=True)
		ttk.Checkbutton(form, text="Write the numbers on the chart", variable=self.vars["values"], command=self.soon).grid(row=self.row, column=0, columnspan=2, sticky="w", pady=4)
		buttons = ttk.Frame(form)
		buttons.grid(row=self.row + 1, column=0, columnspan=2, sticky="ew", pady=6)
		ttk.Button(buttons, text="Save picture...", command=self.save).pack(side="left")
		ttk.Button(buttons, text="Add to report", command=self.addToReport).pack(side="left", padx=4)
		ttk.Label(form, text="Charts in the report").grid(row=self.row + 2, column=0, columnspan=2, sticky="w")
		self.listing = tk.Listbox(form, height=5, exportselection=False)
		self.listing.grid(row=self.row + 3, column=0, columnspan=2, sticky="ew")
		ends = ttk.Frame(form)
		ends.grid(row=self.row + 4, column=0, columnspan=2, sticky="ew", pady=4)
		ttk.Button(ends, text="Take out", command=self.dropChart).pack(side="left")
		ttk.Button(ends, text="Report...", command=app.showReport).pack(side="right")
		form.columnconfigure(1, weight=1)
		right = ttk.Frame(self)
		right.pack(side="left", fill="both", expand=True)
		self.message = tk.StringVar()
		ttk.Label(right, textvariable=self.message, foreground="#555").pack(anchor="w")
		self.numbersFrame, self.numbers = app.makeTree(right, (("Group", 200, "w"),), height=6)
		self.numbersFrame.pack(side="bottom", fill="x", pady=(6, 0))
		self.preview = tk.Label(right, background="#eef1f4")
		self.preview.pack(fill="both", expand=True)
		self.preview.bind("<Configure>", lambda e: self.fit())

	def combo(self, key, label, values, start):
		self.vars[key] = tk.StringVar(value=start)
		ttk.Label(self.form, text=label).grid(row=self.row, column=0, sticky="w", pady=2)
		self.boxes[key] = ttk.Combobox(self.form, textvariable=self.vars[key], values=values, state="readonly", width=26)
		self.boxes[key].grid(row=self.row, column=1, sticky="ew", pady=2)
		self.boxes[key].bind("<<ComboboxSelected>>", lambda e: self.onPick(key))
		self.row += 1

	def field(self, key, label, start):
		self.vars[key] = tk.StringVar(value=start)
		ttk.Label(self.form, text=label).grid(row=self.row, column=0, sticky="w", pady=2)
		ttk.Entry(self.form, textvariable=self.vars[key]).grid(row=self.row, column=1, sticky="ew", pady=2)
		self.vars[key].trace_add("write", lambda *a: self.soon())
		self.row += 1

	def get(self, key):
		return self.vars[key].get()

	def view(self):
		return self.app.builder if self.get("from") == "New CSV" else self.app.source

	def onShow(self):
		names = [self.app.table.columns[c].name for c in self.view().order]
		for key in ("group", "value", "split"):
			self.boxes[key]["values"] = [NONE] + names
			if self.get(key) != NONE and self.get(key) not in names:
				self.vars[key].set(NONE)
		self.soon()

	def onPick(self, key):
		if key == "from":
			self.onShow()
		self.soon()

	def soon(self):
		if self.job:
			self.after_cancel(self.job)
		self.job = self.after(250, self.update)

	def column(self, key):
		name = self.get(key)
		return next((c for c in self.view().order if self.app.table.columns[c].name == name), None) if name != NONE else None

	def autoTitle(self):
		measure, value, group = self.get("measure"), self.get("value"), self.get("group")
		what = "Number of rows" if measure == "Count rows" else "Different values of %s" % value if measure == "Count different values" else "%s of %s" % (measure, value)
		return what + (" by %s" % group if group != NONE else "") + (" and %s" % self.get("split") if self.get("split") != NONE else "")

	def update(self):
		self.job = None
		view = self.view()
		try:
			top = int(self.get("top")) if self.get("top").strip().isdigit() else 10
			if not view.shown:
				raise engine.CsvError("There are no rows in the %s." % self.get("from").replace("Imported", "imported").replace("New", "new"))
			data = engine.chartData(view.shown, self.column("group"), self.get("measure"), self.column("value"), self.column("split"), self.get("bucket"), self.get("order"), top)
			valueName = self.get("value") if self.get("measure") != "Count rows" else "Rows"
			title = self.get("title").strip() or self.autoTitle()
			spec = {"kind": self.get("kind"), "title": title, "subtitle": self.get("subtitle").strip(), "note": self.get("note").strip(), "showValues": self.vars["values"].get(), "valueName": valueName}
			self.image = chart_draw.drawChart(spec, data, self.get("size"))
		except (engine.CsvError, chart_draw.ChartError) as error:
			self.image = self.data = None
			self.message.set(str(error))
			self.fit()
			return
		except Exception as error:
			crash_log.record("The chart couldn't be drawn", error)
			self.image = self.data = None
			self.message.set("The chart couldn't be drawn (%s). The details are in the error log." % type(error).__name__)
			self.fit()
			return
		self.data, self.spec = data, spec
		self.message.set(". ".join(data["notes"]) or ("Time step: %s" % data["bucket"] if data["bucket"] else "%s used" % plural(len(view.shown), "row")))
		self.fit()
		rows = engine.chartTable(self.entry())
		self.numbers.configure(columns=[str(i) for i in range(len(rows[0]))])
		for i, name in enumerate(rows[0]):
			self.numbers.heading(str(i), text=name, anchor="w" if i == 0 else "e")
			self.numbers.column(str(i), width=220 if i == 0 else 110, anchor="w" if i == 0 else "e", stretch=i == 0)
		self.numbers.delete(*self.numbers.get_children())
		for row in rows[1:]:
			self.numbers.insert("", "end", values=row)

	def fit(self):
		if self.image is None:
			self.preview.configure(image="")
			self.photo = None
			return
		width, height = self.preview.winfo_width() - 12, self.preview.winfo_height() - 12
		if width > 50 and height > 50:
			small = self.image.copy()
			small.thumbnail((width, height), Image.LANCZOS)
			self.photo = ImageTk.PhotoImage(small)
			self.preview.configure(image=self.photo)

	def entry(self):
		return {"title": self.spec["title"], "note": self.spec["note"], "data": self.data, "categoryName": self.get("group") if self.get("group") != NONE else "", "valueName": self.spec["valueName"]}

	def ready(self):
		if self.job:
			self.after_cancel(self.job)
			self.update()
		if self.image is None:
			self.app.say("There's no chart to use yet. The line above the preview says why.")
		return self.image is not None

	def save(self):
		if not self.ready():
			return
		name = filedialog.asksaveasfilename(parent=self.app.root, title="Save the chart", defaultextension=".png", filetypes=[("PNG picture", "*.png")], initialdir=self.app.settings["lastDir"] or None, initialfile="chart.png")
		if name:
			try:
				engine.writeSafely(name, chart_draw.pngBytes(self.image))
				self.app.say("Saved %s." % name)
			except OSError as error:
				self.app.fail("Couldn't save: %s" % (error.strerror or error))

	def addToReport(self):
		if self.ready():
			self.app.charts.append(dict(self.entry(), png=chart_draw.pngBytes(self.image)))
			self.listing.insert("end", self.spec["title"])
			self.app.say("Added. Report... saves it with the new CSV.")

	def dropChart(self):
		for index in reversed(self.listing.curselection()):
			self.listing.delete(index)
			del self.app.charts[index]


def main():
	if os.name == "nt":
		import ctypes
		try:
			ctypes.windll.shcore.SetProcessDpiAwareness(1)
		except (AttributeError, OSError) as error:
			crash_log.record("The window may look blurry", error)
	root = tk.Tk()
	root.tk.call("tk", "scaling", root.winfo_fpixels("1i") / 72.0)
	style = ttk.Style(root)
	if "vista" in style.theme_names():
		style.theme_use("vista")
	style.configure("Treeview", rowheight=int(root.winfo_fpixels("1i") / 72.0 * 15))
	App(root, sys.argv[1:])
	root.mainloop()


if __name__ == "__main__":
	main()
