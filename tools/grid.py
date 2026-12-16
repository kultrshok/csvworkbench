#!/usr/bin/env python3
# grid: a fast spreadsheet-style table for tkinter. Only the visible cells are drawn, so big files scroll smoothly.

import tkinter as tk
from tkinter import font as tkfont, ttk

HEADER_BG, HEADER_ON, GUTTER_BG = "#e9edf2", "#bcd6f5", "#f3f5f8"
LINE, STRIPE, PICKED, HIT = "#d9dee5", "#f9fafc", "#d6e7fb", "#ffe08a"
FLAGS = {"fixed": "#cfe8d5", "check": "#ffd0a8"}
TEXT, SOFT = "#1c1f23", "#6b7280"
DRAG_START = 6


class Grid(ttk.Frame):
	"""Shows a csv_engine.View. The app supplies the handlers: onHeaderMenu, onEdit, onDrop, onSelect."""

	def __init__(self, master, view, app, emptyText):
		super().__init__(master)
		self.view, self.app, self.emptyText = view, app, emptyText
		self.widths = {}
		self.top, self.left = 0, 0
		self.pickedRows, self.pickedColumns = set(), set()
		self.anchor = None
		self.cursor = None
		self.freeze = True
		self.drag = None
		self.dropAt = None
		self.drawJob = None
		self.font = tkfont.nametofont("TkDefaultFont").copy()
		self.bold = self.font.copy()
		self.bold.configure(weight="bold")
		self.charWidth = max(self.font.measure("0"), 4)
		self.rowHeight = self.font.metrics("linespace") + 8
		self.canvas = tk.Canvas(self, background="white", highlightthickness=1, highlightbackground=LINE, takefocus=True)
		self.yBar = ttk.Scrollbar(self, orient="vertical", command=self.yScroll)
		self.xBar = ttk.Scrollbar(self, orient="horizontal", command=self.xScroll)
		self.canvas.grid(row=0, column=0, sticky="nsew")
		self.yBar.grid(row=0, column=1, sticky="ns")
		self.xBar.grid(row=1, column=0, sticky="ew")
		self.rowconfigure(0, weight=1)
		self.columnconfigure(0, weight=1)
		for event, handler in (
			("<Configure>", lambda e: self.redraw()), ("<ButtonPress-1>", self.onPress), ("<B1-Motion>", self.onMove),
			("<ButtonRelease-1>", self.onRelease), ("<Double-Button-1>", self.onDouble), ("<Button-3>", self.onRight),
			("<Motion>", self.onHover), ("<MouseWheel>", self.onWheel), ("<Shift-MouseWheel>", self.onSideWheel), ("<Key>", self.onKey),
		):
			self.canvas.bind(event, handler)

	# --- geometry
	def gutter(self):
		return self.charWidth * max(len(str(len(self.view.shown))), 3) + 18

	def widthOf(self, column):
		if column not in self.widths:
			longest = len(self.view.table.columns[column].name) + 5
			for row in self.view.shown[:200]:
				longest = max(longest, len(row.values[column]))
			self.widths[column] = min(max(longest, 6), 42) * self.charWidth + 14
		return self.widths[column]

	def visibleRows(self):
		return max((self.canvas.winfo_height() - self.rowHeight) // self.rowHeight, 1)

	def rowAt(self, y):
		"""Index into view.shown, -1 for the header, None for empty space."""
		line = int(y // self.rowHeight)
		if self.freeze:
			index = -1 if line == 0 else self.top + line - 1
		else:
			index = self.top + line - 1
		return index if -1 <= index < len(self.view.shown) else None

	def columnAt(self, x):
		"""(position in view.order or None, left edge)."""
		edge = self.gutter() - self.left
		if x < self.gutter():
			return None, 0
		for position, column in enumerate(self.view.order):
			if x < edge + self.widthOf(column):
				return position, edge
			edge += self.widthOf(column)
		return None, edge

	def dropPosition(self, x):
		position, edge = self.columnAt(x)
		if position is None:
			return 0 if x < self.gutter() else len(self.view.order)
		return position + (x > edge + self.widthOf(self.view.order[position]) / 2)

	# --- scrolling
	def clampScroll(self):
		extra = 0 if self.freeze else 1
		self.top = max(0, min(self.top, len(self.view.shown) + extra - self.visibleRows()))
		room = self.canvas.winfo_width() - self.gutter()
		self.left = max(0, min(self.left, sum(self.widthOf(c) for c in self.view.order) + 30 - room))

	def yScroll(self, action, amount, unit=None):
		if action == "moveto":
			self.top = int(float(amount) * (len(self.view.shown) + 1))
		else:
			self.top += int(amount) * (self.visibleRows() if unit == "pages" else 1)
		self.redraw()

	def xScroll(self, action, amount, unit=None):
		if action == "moveto":
			self.left = int(float(amount) * (sum(self.widthOf(c) for c in self.view.order) + 30))
		else:
			self.left += int(amount) * (400 if unit == "pages" else 40)
		self.redraw()

	def onWheel(self, event):
		self.top -= int(event.delta / 120) * 3
		self.redraw()

	def onSideWheel(self, event):
		self.left -= int(event.delta / 120) * 80
		self.redraw()

	# --- drawing
	def reset(self):
		"""After the data changed: forget what no longer exists."""
		shown = set(self.view.shown) if self.pickedRows else ()
		self.pickedRows = {r for r in self.pickedRows if r in shown}
		self.pickedColumns &= set(self.view.order)
		self.redraw()

	def redraw(self):
		if self.drawJob is None:
			self.drawJob = self.after_idle(self.draw)

	def draw(self):
		self.drawJob = None
		canvas, view, tall = self.canvas, self.view, self.rowHeight
		canvas.delete("all")
		width, height = canvas.winfo_width(), canvas.winfo_height()
		if width < 10:
			return
		self.clampScroll()
		if not view.order:
			canvas.create_text(width / 2, height / 2, text=self.emptyText, fill=SOFT, font=self.font, justify="center", width=width - 40)
			self.yBar.set(0, 1)
			self.xBar.set(0, 1)
			self.drawDrop(height)
			return
		gutter = self.gutter()
		headerShown = self.freeze or self.top == 0
		first = self.top if self.freeze else max(self.top - 1, 0)
		startY = tall if headerShown else 0
		rows = view.shown[first:first + (height - startY) // tall + 1]
		needle = view.query.strip().casefold()
		x = gutter - self.left
		for column in view.order:
			wide = self.widthOf(column)
			if x + wide > gutter and x < width:
				self.drawColumn(column, x, wide, rows, startY, headerShown, needle, height)
			x += wide
		# cover what spilled past the last column, then the row numbers on the left
		canvas.create_rectangle(x, 0, max(width, x) + 2000, height, fill="white", outline="")
		canvas.create_line(x, 0, x, startY + len(rows) * tall, fill=LINE)
		canvas.create_rectangle(0, 0, gutter, height, fill=GUTTER_BG, outline="")
		y = startY
		for i, row in enumerate(rows):
			color = PICKED if row in self.pickedRows else FLAGS.get(row.flag)
			if color:
				canvas.create_rectangle(0, y, gutter, y + tall, fill=color, outline="")
			canvas.create_text(gutter - 8, y + tall / 2, text=str(first + i + 1), anchor="e", fill=SOFT, font=self.font)
			y += tall
		if headerShown:
			canvas.create_rectangle(0, 0, gutter, tall, fill=HEADER_BG, outline="")
			canvas.create_line(0, tall, width, tall, fill=SOFT)
		canvas.create_line(gutter, 0, gutter, height, fill=LINE)
		self.drawDrop(height)
		total = len(view.shown) + 1
		self.yBar.set(self.top / total, min((self.top + self.visibleRows()) / total, 1))
		span = sum(self.widthOf(c) for c in view.order) + 30
		self.xBar.set(self.left / span, min((self.left + width - gutter) / span, 1))

	def drawColumn(self, column, x, wide, rows, startY, headerShown, needle, height):
		# columns go left to right, so each background hides any text that spilled out of the one before
		canvas, tall = self.canvas, self.rowHeight
		picked = column in self.pickedColumns
		canvas.create_rectangle(x, 0, x + wide + 2000, height, fill="white", outline="")
		if picked:
			canvas.create_rectangle(x, startY, x + wide, startY + len(rows) * tall, fill=PICKED, outline="")
		room = int((wide - 10) / self.charWidth * 1.25)
		y = startY
		for row in rows:
			text = row.values[column]
			if needle and text and needle in text.casefold():
				canvas.create_rectangle(x, y, x + wide, y + tall, fill=HIT, outline="")
			elif row in self.pickedRows:
				canvas.create_rectangle(x, y, x + wide, y + tall, fill=PICKED, outline="")
			canvas.create_line(x, y + tall, x + wide, y + tall, fill=LINE)
			if text:
				text = text[:room + 2].replace("\n", "⏎").replace("\t", " ")
				if len(text) > room or (len(text) * self.charWidth > wide * 0.8 and self.font.measure(text) > wide - 10):
					while len(text) > 1 and self.font.measure(text + "…") > wide - 10:
						text = text[:-1]
					text += "…"
				canvas.create_text(x + 6, y + tall / 2, text=text, anchor="w", fill=TEXT, font=self.font)
			y += tall
		canvas.create_line(x, 0, x, y, fill=LINE)
		if not headerShown:
			return
		info = self.view.table.columns[column]
		canvas.create_rectangle(x, 0, x + wide, tall, fill=HEADER_ON if picked else HEADER_BG, outline="")
		name = info.name
		while len(name) > 1 and self.bold.measure(name) > wide - 34:
			name = name[:-2] + "…" if len(name) > 2 else name[0]
		canvas.create_text(x + 6, tall / 2, text=name, anchor="w", fill=TEXT, font=self.bold)
		mark = "▾"
		if self.view.sorts and self.view.sorts[0][0] == column:
			mark = "↓" if self.view.sorts[0][1] else "↑"
		filtered = column in self.view.filters
		if filtered:
			canvas.create_rectangle(x + wide - 20, 3, x + wide - 3, tall - 3, fill=HIT, outline="")
		canvas.create_text(x + wide - 11, tall / 2, text=mark, fill=TEXT, font=self.bold)
		canvas.create_line(x + wide, 0, x + wide, tall, fill="#b9c2cd")

	def drawDrop(self, height):
		if self.dropAt is not None:
			x = self.gutter() - self.left + sum(self.widthOf(c) for c in self.view.order[:self.dropAt])
			self.canvas.create_line(x, 0, x, height, fill="#257de0", width=3)

	def showDrop(self, position):
		if position != self.dropAt:
			self.dropAt = position
			self.redraw()

	# --- selection
	def pickRow(self, index, extend=False, toggle=False):
		row = self.view.shown[index]
		self.pickedColumns.clear()
		if extend and self.anchor is not None:
			low, high = sorted((min(self.anchor, len(self.view.shown) - 1), index))
			self.pickedRows = set(self.view.shown[low:high + 1])
		else:
			if toggle:
				self.pickedRows ^= {row}
			else:
				self.pickedRows = {row}
			self.anchor = index
		self.changed()

	def pickColumn(self, column, extend=False, toggle=False):
		self.pickedRows.clear()
		if extend and self.pickedColumns:
			spots = [self.view.order.index(c) for c in self.pickedColumns] + [self.view.order.index(column)]
			self.pickedColumns = set(self.view.order[min(spots):max(spots) + 1])
		elif toggle:
			self.pickedColumns ^= {column}
		else:
			self.pickedColumns = {column}
		self.changed()

	def pickAll(self):
		self.pickedColumns.clear()
		self.pickedRows = set(self.view.shown)
		self.changed()

	def changed(self):
		self.app.onSelect(self)
		self.redraw()

	def chosenRows(self):
		"""Picked rows in the order they show."""
		return [r for r in self.view.shown if r in self.pickedRows] if self.pickedRows else []

	def chosenColumns(self):
		return [c for c in self.view.order if c in self.pickedColumns]

	def goTo(self, index, column=None):
		self.pickRow(index)
		if not self.top <= index < self.top + self.visibleRows() - 1:
			self.top = max(index - self.visibleRows() // 3, 0)
		if column is not None and column in self.view.order:
			x = sum(self.widthOf(c) for c in self.view.order[:self.view.order.index(column)])
			room = self.canvas.winfo_width() - self.gutter()
			if not self.left <= x <= self.left + room - self.widthOf(column):
				self.left = max(x - 60, 0)
		self.redraw()

	# --- mouse
	def edgeAt(self, x):
		"""The column whose right edge is under the pointer."""
		edge = self.gutter() - self.left
		for column in self.view.order:
			edge += self.widthOf(column)
			if abs(x - edge) <= 4 and x > self.gutter():
				return column
		return None

	def onHover(self, event):
		onEdge = self.rowAt(event.y) == -1 and self.edgeAt(event.x) is not None
		self.canvas.configure(cursor="sb_h_double_arrow" if onEdge else "")

	def onPress(self, event):
		self.canvas.focus_set()
		self.drag = None
		index, (position, edge) = self.rowAt(event.y), self.columnAt(event.x)
		extend, toggle = bool(event.state & 0x1), bool(event.state & 0x4)
		if not self.view.order or index is None:
			return
		if index == -1:
			grip = self.edgeAt(event.x)
			if grip is not None:
				self.drag = {"kind": "resize", "column": grip, "x": event.x, "width": self.widthOf(grip)}
			elif position is None:
				if event.x < self.gutter():
					self.pickAll()
			else:
				column = self.view.order[position]
				if event.x > edge + self.widthOf(column) - 22:
					self.app.onHeaderMenu(self, column, event)
					return
				later = column in self.pickedColumns and not extend and not toggle
				if not later:
					self.pickColumn(column, extend, toggle)
				self.drag = {"kind": "columns", "x": event.x, "y": event.y, "live": False, "later": column if later else None}
			return
		row = self.view.shown[index]
		self.cursor = (index, self.view.order[position] if position is not None else None)
		later = row in self.pickedRows and not extend and not toggle
		if not later:
			self.pickRow(index, extend, toggle)
		else:
			self.app.onSelect(self)
		self.drag = {"kind": "rows", "x": event.x, "y": event.y, "live": False, "later": index if later else None}

	def onMove(self, event):
		drag = self.drag
		if not drag:
			return
		if drag["kind"] == "resize":
			self.widths[drag["column"]] = max(drag["width"] + event.x - drag["x"], 30)
			self.redraw()
			return
		if not drag["live"]:
			if abs(event.x - drag["x"]) + abs(event.y - drag["y"]) < DRAG_START:
				return
			drag["live"] = True
		self.app.onDragMove(self, drag["kind"], event.x_root, event.y_root)

	def onRelease(self, event):
		drag, self.drag = self.drag, None
		if not drag or drag["kind"] == "resize":
			return
		if drag["live"]:
			self.app.onDragEnd(self, drag["kind"], event.x_root, event.y_root)
		elif drag["later"] is not None:
			if drag["kind"] == "rows":
				self.pickRow(drag["later"])
			else:
				self.pickColumn(drag["later"])

	def onDouble(self, event):
		index = self.rowAt(event.y)
		if index == -1:
			grip = self.edgeAt(event.x)
			if grip is not None:
				self.widths.pop(grip, None)
				self.redraw()
			return
		position, _ = self.columnAt(event.x)
		if index is not None and position is not None:
			self.drag = None
			self.startEdit(index, self.view.order[position])

	def onRight(self, event):
		index, (position, _) = self.rowAt(event.y), self.columnAt(event.x)
		if index is None or not self.view.order:
			return
		if index == -1:
			if position is not None:
				column = self.view.order[position]
				if column not in self.pickedColumns:
					self.pickColumn(column)
				self.app.onHeaderMenu(self, column, event)
			return
		if self.view.shown[index] not in self.pickedRows:
			self.pickRow(index)
		self.cursor = (index, self.view.order[position] if position is not None else None)
		self.app.onRowMenu(self, event)

	# --- editing a cell in place
	def startEdit(self, index, column):
		row = self.view.shown[index]
		self.goTo(index, column)
		self.canvas.update_idletasks()
		x = self.gutter() - self.left + sum(self.widthOf(c) for c in self.view.order[:self.view.order.index(column)])
		line = index - self.top + 1
		entry = ttk.Entry(self.canvas, font=self.font)
		entry.insert(0, row.values[column])
		entry.select_range(0, "end")
		entry.place(x=x, y=line * self.rowHeight, width=max(self.widthOf(column), 160), height=self.rowHeight + 2)
		entry.focus_set()
		state = {"done": False}

		def finish(save):
			if state["done"]:
				return
			state["done"] = True
			value = entry.get()
			entry.destroy()
			self.canvas.focus_set()
			if save and value != row.values[column]:
				self.app.onEdit(row, column, value)

		entry.bind("<Return>", lambda e: finish(True))
		entry.bind("<FocusOut>", lambda e: finish(True))
		entry.bind("<Escape>", lambda e: finish(False))

	# --- keyboard
	def onKey(self, event):
		count = len(self.view.shown)
		if not count:
			return None
		ctrl, shift = bool(event.state & 0x4), bool(event.state & 0x1)
		key = event.keysym.lower()
		if ctrl and key == "a":
			self.pickAll()
		elif ctrl and key == "c":
			self.app.copyPicked(self)
		elif key == "delete":
			self.app.removePicked(self)
		elif key in ("up", "down", "prior", "next", "home", "end"):
			now = self.cursor[0] if self.cursor else 0
			page = self.visibleRows() - 1
			target = {"up": now - 1, "down": now + 1, "prior": now - page, "next": now + page, "home": 0, "end": count - 1}[key]
			target = min(max(target, 0), count - 1)
			self.cursor = (target, self.cursor[1] if self.cursor else None)
			if shift:
				self.pickRow(target, extend=True)
				if not self.top <= target < self.top + self.visibleRows() - 1:
					self.top = max(target - self.visibleRows() // 2, 0)
					self.redraw()
			else:
				self.goTo(target)
		elif key in ("left", "right"):
			self.left += 60 if key == "right" else -60
			self.redraw()
		elif key == "f2" and self.cursor and self.cursor[1] in self.view.order:
			self.startEdit(min(self.cursor[0], count - 1), self.cursor[1])
		else:
			return None
		return "break"
