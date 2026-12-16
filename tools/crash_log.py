#!/usr/bin/env python3
# crash_log: writes every error to a local text file, so a problem can be traced afterwards.
# Standard library only. Nothing is ever sent anywhere.
"""install("ToolName") once at startup, then record() in each except block.
Anything nobody caught (main thread, worker thread, window callback, hard crash) is logged too.
"""

import faulthandler
import os
import platform
import sys
import tempfile
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

MAX_LOG_BYTES = 2_000_000
# a fault that repeats on every mouse move mustn't fill the disk
MAX_ENTRIES = 1000
MAX_LINE = 600
MAX_LINES = 200
REPEAT_SECONDS = 30

state = {"path": None, "app": "", "entries": 0, "context": None, "hardFile": None}
lock = threading.Lock()


def install(app, context=None):
	"""Start logging to <settings folder>\\<app>\\logs\\errors.log. `context` returns a short text about what's loaded."""
	state.update(app=app, context=context, entries=0)
	base = Path(os.environ.get("APPDATA") or Path.home())
	for folder in (base / app / "logs", Path(tempfile.gettempdir()) / (app + "-logs")):
		try:
			folder.mkdir(parents=True, exist_ok=True)
			keepSmall(folder / "errors.log")
			with open(folder / "errors.log", "a", encoding="utf-8"):
				state["path"] = folder / "errors.log"
			break
		except OSError:
			continue
	sys.excepthook = onUncaught
	threading.excepthook = lambda args: record("A background job stopped", args.exc_value)
	sys.unraisablehook = lambda args: record("Cleaning up failed", args.exc_value)
	if state["path"]:
		try:
			# a crash inside Python itself can't run any code, so the file has to be open beforehand
			keepSmall(state["path"].with_name("hard_crash.log"))
			state["hardFile"] = open(state["path"].with_name("hard_crash.log"), "a", encoding="utf-8")
			faulthandler.enable(state["hardFile"])
		except (OSError, RuntimeError, ValueError) as error:
			record("Hard crashes can't be logged", error)
	write("started", "%s %s, Python %s, %s" % (app, version(), platform.python_version(), platform.platform()))
	return state["path"]


def keepSmall(path):
	"""A log that has grown too big becomes <name>.old.log, replacing the one before."""
	try:
		if path.stat().st_size > MAX_LOG_BYTES:
			os.replace(path, path.with_suffix(".old.log"))
	except OSError:
		# not there yet, or another copy of the app has it open
		pass


def version():
	try:
		return (Path(__file__).resolve().parent.parent / "VERSION").read_text(encoding="utf-8").strip()[:20]
	except (OSError, ValueError):
		return "(no version)"


def write(kind, text):
	if not state["path"]:
		return
	lines = [line[:MAX_LINE] for line in str(text).splitlines()]
	if len(lines) > MAX_LINES:
		lines = lines[:MAX_LINES // 2] + ["..."] + lines[-MAX_LINES // 2:]
	try:
		with lock:
			state["entries"] += 1
			if state["entries"] > MAX_ENTRIES:
				return
			with open(state["path"], "a", encoding="utf-8", errors="replace") as out:
				out.write("%s  %s  %s\n" % (datetime.now().astimezone().isoformat(" ", "seconds"), kind, "\n    ".join(lines)))
	except OSError:
		# a full disk or a locked file must not turn one error into two
		pass


def record(where, error=None):
	"""Log an error with its traceback and what was loaded. Never raises."""
	try:
		text = str(where)
		if state["context"]:
			try:
				text += "\nloaded: %s" % state["context"]()
			except Exception as problem:
				text += "\nloaded: unknown (%s)" % type(problem).__name__
		if error is not None:
			text += "\n" + "".join(traceback.format_exception(error))
		write("error" if error is not None else "note", text)
	except Exception:
		# the logger is the last resort, so there's nowhere left to report to
		pass


def explain(error):
	"""What to tell the person."""
	if isinstance(error, MemoryError):
		text = "The computer ran out of memory. Close other programs, or work on fewer or smaller files at a time."
	else:
		text = "Something went wrong (%s)." % type(error).__name__
	return text + ("\n\nThe details are in %s" % state["path"] if state["path"] else "")


def onUncaught(kind, error, trace):
	if issubclass(kind, KeyboardInterrupt):
		sys.__excepthook__(kind, error, trace)
		return
	record("The program stopped", error)
	if sys.stderr is not None:
		sys.__excepthook__(kind, error, trace)
	elif os.name == "nt":
		# started without a console, so a message box is the only way to say so
		import ctypes
		ctypes.windll.user32.MessageBoxW(None, explain(error), state["app"], 0x10)


def watch(root, show):
	"""Log errors from buttons, keys and timers in a tkinter window, and show each one once, not on every mouse move."""
	last = {}

	def caught(kind, error, trace):
		record("An action in the window failed", error)
		frames = traceback.extract_tb(trace)
		spot = (kind, frames[-1].filename, frames[-1].lineno) if frames else (kind,)
		if time.monotonic() - last.get(spot, -REPEAT_SECONDS) >= REPEAT_SECONDS:
			last[spot] = time.monotonic()
			show(explain(error))

	root.report_callback_exception = caught


def run(app, main):
	"""For command-line tools: run main() and return its exit code, with anything unexpected logged and said plainly."""
	if state["app"] != app:
		install(app)
	try:
		return main()
	except Exception as error:
		record("The tool stopped", error)
		print(explain(error), file=sys.stderr)
		return 1
