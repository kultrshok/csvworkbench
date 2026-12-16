#!/usr/bin/env python3
# chart_draw: draws report charts with Pillow. The preview and the saved PNG come from the same code.

import io
import math
import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

KINDS = ("Bar", "Column", "Stacked bar", "Stacked column", "Line", "Donut", "Big number")
SIZES = {"Wide (16:9)": (1600, 900), "Half page (2:1)": (1600, 800), "Square": (1200, 1200)}

SURFACE = "#ffffff"
INK = "#191919"
SOFT = "#666666"
GRID = "#e3e3e3"
AXIS = "#b5b5b5"
# fixed order, checked for colour-blind separation between neighbours; the last slot is for Other
SERIES = ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2")
OTHER = "#8c8c8c"
# drawn this much bigger, then shrunk, for smooth edges
OVER = 2


class ChartError(Exception):
	"""A problem to show the user as is."""


def findFont(names, size):
	folder = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
	for name in names:
		for candidate in (str(folder / name), name):
			try:
				return ImageFont.truetype(candidate, size)
			except OSError:
				continue
	return ImageFont.load_default(size)


def shortNumber(value, step=None):
	"""1,284 then 12.9K then 4.2M."""
	if value is None:
		return ""
	size = abs(value)
	for limit, suffix in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e4, "K")):
		if size >= limit:
			unit = 1e3 if suffix == "K" else limit
			return ("%.1f" % (value / unit)).rstrip("0").rstrip(".") + suffix
	if float(value).is_integer():
		return format(int(value), ",")
	if step is not None and step < 1:
		return format(value, ",.%df" % min(max(0, -math.floor(math.log10(step))), 6))
	return format(value, ",.1f") if size >= 1 else format(value, ".2g")


def niceTicks(numbers, count=5):
	low, high = min(numbers), max(numbers)
	low, high = min(low, 0), max(high, 0)
	if low == high:
		high = 1
	rough = (high - low) / count
	power = 10 ** math.floor(math.log10(rough))
	step = next(m * power for m in (1, 2, 2.5, 5, 10) if m * power >= rough * 0.999)
	# whole numbers never get a tick at 0.5
	if all(float(n).is_integer() for n in numbers):
		step = max(math.ceil(step), 1)
	first, last = math.floor(low / step + 1e-9), math.ceil(high / step - 1e-9)
	return [i * step for i in range(first, last + 1)], step


class Canvas:
	def __init__(self, width, height):
		self.unit = OVER
		self.width, self.height = width, height
		self.image = Image.new("RGB", (width * OVER, height * OVER), SURFACE)
		self.pen = ImageDraw.Draw(self.image)
		self.fonts = {}

	def font(self, size, bold=False):
		key = (size, bold)
		if key not in self.fonts:
			names = ("seguisb.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf") if bold else ("segoeui.ttf", "arial.ttf", "DejaVuSans.ttf")
			self.fonts[key] = findFont(names, int(size * OVER))
		return self.fonts[key]

	def measure(self, text, size, bold=False):
		return self.pen.textlength(text, font=self.font(size, bold)) / OVER

	def text(self, x, y, text, size, color=INK, anchor="la", bold=False):
		self.pen.text((x * OVER, y * OVER), text, font=self.font(size, bold), fill=color, anchor=anchor)

	def fit(self, text, size, limit, bold=False):
		"""Shorten with an ellipsis until it fits."""
		text = " ".join(text.split())[:300]
		if self.measure(text, size, bold) <= limit:
			return text
		while text and self.measure(text + "\u2026", size, bold) > limit:
			text = text[:-1]
		return text.rstrip() + "\u2026"

	def wrap(self, text, size, limit, lines, bold=False):
		words, out = text.split(), []
		while words and len(out) < lines:
			if len(out) == lines - 1:
				out.append(self.fit(" ".join(words), size, limit, bold))
				break
			line = words.pop(0)
			while words and self.measure(line + " " + words[0], size, bold) <= limit:
				line += " " + words.pop(0)
			out.append(self.fit(line, size, limit, bold))
		return out

	def line(self, points, color, width):
		self.pen.line([(x * OVER, y * OVER) for x, y in points], fill=color, width=max(1, round(width * OVER)), joint="curve")

	def dot(self, x, y, radius, color):
		ring = radius + 2
		self.pen.ellipse([(x - ring) * OVER, (y - ring) * OVER, (x + ring) * OVER, (y + ring) * OVER], fill=SURFACE)
		self.pen.ellipse([(x - radius) * OVER, (y - radius) * OVER, (x + radius) * OVER, (y + radius) * OVER], fill=color)

	def box(self, x0, y0, x1, y1, color, radius=0, corners=(True, True, True, True)):
		spot = [x0 * OVER, y0 * OVER, x1 * OVER - 1, y1 * OVER - 1]
		if spot[2] < spot[0] or spot[3] < spot[1]:
			return
		radius = min(radius, (x1 - x0) / 2, (y1 - y0) / 2)
		self.pen.rounded_rectangle(spot, radius=max(radius, 0) * OVER, fill=color, corners=corners)

	def finish(self):
		return self.image.resize((self.width, self.height), Image.LANCZOS)


def colorFor(index, name):
	return OTHER if name == "Other" or index >= len(SERIES) else SERIES[index]


def drawLegend(canvas, series, left, top, right):
	x, y = left, top
	for i, (name, _) in enumerate(series):
		label = canvas.fit(name, 22, 320)
		needed = 30 + canvas.measure(label, 22) + 34
		if x + needed > right and x > left:
			x, y = left, y + 36
		canvas.box(x, y + 4, x + 20, y + 24, colorFor(i, name), 4)
		canvas.text(x + 30, y + 14, label, 22, SOFT, "lm")
		x += needed
	return y + 50


def drawBars(canvas, spec, data, area, across, stacked):
	"""across=True draws horizontal bars, otherwise columns."""
	left, top, right, bottom = area
	categories, series = data["categories"], data["series"]
	if stacked:
		if any(v is not None and v < 0 for _, values in series for v in values):
			raise ChartError("Stacked charts can't show negative values. Use Bar or Column.")
		totals = [sum(values[i] or 0 for _, values in series) for i in range(len(categories))]
		numbers = [0] + totals
	else:
		numbers = [v for _, values in series for v in values if v is not None] or [0]
	ticks, step = niceTicks(numbers)
	first, last = ticks[0], ticks[-1]
	showValues = spec.get("showValues", True)
	lanes = 1 if stacked else len(series)
	if across:
		labels = [canvas.fit(c, 22, (right - left) * 0.32) for c in categories]
		left += max(canvas.measure(l, 22) for l in labels) + 18
		right -= 90 if showValues else 20
		if not showValues:
			bottom -= 40
		band = (bottom - top) / len(categories)
		scale = lambda v: left + (v - first) / (last - first) * (right - left)
	else:
		left += max(canvas.measure(shortNumber(t, step), 20) for t in ticks) + 16
		band = (right - left) / len(categories)
		wrapped = [canvas.wrap(c, 20, band - 10, 2) for c in categories]
		bottom -= 14 + 28 * max(len(w) for w in wrapped)
		if showValues:
			top += 30
		scale = lambda v: bottom - (v - first) / (last - first) * (bottom - top)
	# with every bar labelled the value axis would only repeat the numbers
	if not across or not showValues:
		for tick in ticks:
			at = scale(tick)
			if across:
				canvas.line([(at, top), (at, bottom)], GRID, 1)
				canvas.text(at, bottom + 10, shortNumber(tick, step), 20, SOFT, "ma")
			else:
				canvas.line([(left, at), (right, at)], GRID, 1)
				canvas.text(left - 12, at, shortNumber(tick, step), 20, SOFT, "rm")
	thick = min(band * 0.72 / lanes, 64)
	every = 1
	if not across and data["isTime"]:
		widest = max(canvas.measure(c, 20) for c in categories) + 20
		every = max(1, math.ceil(widest / band))
	for i, category in enumerate(categories):
		start = (top if across else left) + band * i + (band - thick * lanes) / 2
		middle = (top if across else left) + band * (i + 0.5)
		if across:
			canvas.text(left - 14, middle, labels[i], 22, INK, "rm")
		elif every == 1:
			for n, part in enumerate(wrapped[i]):
				canvas.text(middle, bottom + 12 + 27 * n, part, 20, INK, "ma")
		elif i % every == 0 and middle + widest / 2 <= right + 40:
			canvas.text(middle, bottom + 12, category, 20, INK, "ma")
		run = 0
		live = [n for n, (_, values) in enumerate(series) if values[i]]
		for n, (name, values) in enumerate(series):
			value = values[i]
			if not value:
				continue
			color = OTHER if len(series) == 1 and category.startswith("Other (") else colorFor(n, name)
			base = run if stacked else 0
			a, b = scale(base), scale(base + value)
			lane = start + (0 if stacked else thick * n)
			# a thin gap keeps touching bars apart
			gap = 2 if lanes > 1 else 0
			if stacked and run:
				a += 2 if across else -2
			rounded = not stacked or n == live[-1]
			if across:
				ends = (value < 0, value > 0, value > 0, value < 0) if rounded else (False,) * 4
				canvas.box(min(a, b), lane, max(a, b), lane + thick - gap, color, 6 if rounded else 0, ends)
			else:
				ends = (value > 0, value > 0, value < 0, value < 0) if rounded else (False,) * 4
				canvas.box(lane, min(a, b), lane + thick - gap, max(a, b), color, 6 if rounded else 0, ends)
			run += value
			if showValues and not stacked:
				labelValue(canvas, value, b, lane + (thick - gap) / 2, across, thick * (1.6 if lanes == 1 else 1.0), band if lanes == 1 else thick)
		if showValues and stacked and run:
			labelValue(canvas, run, scale(run), start + thick / 2, across, thick, band)
	zero = scale(0)
	canvas.line([(zero, top), (zero, bottom)] if across else [(left, zero), (right, zero)], AXIS, 1.5)


def labelValue(canvas, value, end, middle, across, room, band):
	label = shortNumber(value)
	if across:
		# skip the number when bars are too thin to carry one
		if room >= 15:
			canvas.text(end + (10 if value >= 0 else -10), middle, label, 20, INK, "lm" if value >= 0 else "rm")
	elif canvas.measure(label, 20) <= band - 4:
		canvas.text(middle, end + (-8 if value >= 0 else 8), label, 20, INK, "md" if value >= 0 else "ma")


def drawLine(canvas, spec, data, area):
	left, top, right, bottom = area
	categories, series = data["categories"], data["series"]
	numbers = [v for _, values in series for v in values if v is not None]
	if not numbers:
		raise ChartError("There are no numbers to draw.")
	ticks, step = niceTicks(numbers)
	left += max(canvas.measure(shortNumber(t, step), 20) for t in ticks) + 16
	right -= 90
	bottom -= 44
	scale = lambda v: bottom - (v - ticks[0]) / (ticks[-1] - ticks[0]) * (bottom - top)
	place = lambda i: left + (right - left) * (i / (len(categories) - 1) if len(categories) > 1 else 0.5)
	for tick in ticks:
		canvas.line([(left, scale(tick)), (right, scale(tick))], AXIS if tick == 0 else GRID, 1)
		canvas.text(left - 12, scale(tick), shortNumber(tick, step), 20, SOFT, "rm")
	widest = min(max(canvas.measure(c, 20) for c in categories), 240) + 24
	every = max(1, math.ceil(widest * len(categories) / max(right - left, 1)))
	for i in range(0, len(categories), every):
		canvas.text(place(i), bottom + 14, canvas.fit(categories[i], 20, 240), 20, INK, "ma")
	ends = []
	for n, (name, values) in enumerate(series):
		color = colorFor(n, name)
		run, runs = [], []
		for i, value in enumerate(values):
			if value is None:
				runs.append(run)
				run = []
			else:
				run.append((place(i), scale(value)))
		runs.append(run)
		for run in runs:
			if len(run) > 1:
				canvas.line(run, color, 4)
			elif run:
				canvas.dot(run[0][0], run[0][1], 6, color)
		filled = [i for i, v in enumerate(values) if v is not None]
		if filled:
			at = filled[-1]
			canvas.dot(place(at), scale(values[at]), 7, color)
			ends.append((scale(values[at]), place(at), values[at]))
	ends.sort()
	crowded = any(b[0] - a[0] < 26 for a, b in zip(ends, ends[1:]))
	if spec.get("showValues", True) and not crowded:
		for y, x, value in ends:
			canvas.text(x + 16, y, shortNumber(value), 22, INK, "lm", True)


def drawDonut(canvas, spec, data, area):
	left, top, right, bottom = area
	if len(data["series"]) > 1:
		raise ChartError("A donut shows one set of numbers. Clear Split by, or use a stacked chart.")
	parts = [(c, v) for c, v in zip(data["categories"], data["series"][0][1]) if v]
	if not parts or any(v < 0 for _, v in parts):
		raise ChartError("A donut needs values above zero.")
	if len(parts) > 7:
		raise ChartError("A donut stops being readable past 7 slices. Set Show top to 6 or less, or use Bar.")
	total = sum(v for _, v in parts)
	size = min(bottom - top, (right - left) * 0.45)
	cx, cy, radius = left + size / 2 + 20, (top + bottom) / 2, size / 2
	angle = -90.0
	for i, (name, value) in enumerate(parts):
		sweep = 360 * value / total
		canvas.pen.pieslice([(cx - radius) * OVER, (cy - radius) * OVER, (cx + radius) * OVER, (cy + radius) * OVER], angle, angle + sweep, fill=colorFor(i, "Other" if name.startswith("Other (") else name))
		angle += sweep
	if len(parts) > 1:
		angle = -90.0
		for _, value in parts:
			radians = math.radians(angle)
			canvas.line([(cx, cy), (cx + (radius + 2) * math.cos(radians), cy + (radius + 2) * math.sin(radians))], SURFACE, 4)
			angle += 360 * value / total
	hole = radius * 0.62
	canvas.pen.ellipse([(cx - hole) * OVER, (cy - hole) * OVER, (cx + hole) * OVER, (cy + hole) * OVER], fill=SURFACE)
	canvas.text(cx, cy - 8, shortNumber(total), 60, INK, "mm", True)
	canvas.text(cx, cy + 40, "Total", 22, SOFT, "mm")
	x = cx + radius + 70
	rowHeight = min(62, (bottom - top) / len(parts))
	y = cy - rowHeight * (len(parts) - 1) / 2
	for i, (name, value) in enumerate(parts):
		canvas.box(x, y - 11, x + 22, y + 11, colorFor(i, "Other" if name.startswith("Other (") else name), 4)
		canvas.text(right, y, "%.1f%%" % (100 * value / total), 24, SOFT, "rm")
		canvas.text(right - 110, y, shortNumber(value), 24, INK, "rm", True)
		canvas.text(x + 36, y, canvas.fit(name, 24, right - 240 - x), 24, INK, "lm")
		y += rowHeight


def drawNumbers(canvas, spec, data, area):
	left, top, right, bottom = area
	if len(data["series"]) > 1:
		raise ChartError("Big number shows one set of numbers. Clear Split by.")
	parts = list(zip(data["categories"], data["series"][0][1]))
	if len(parts) > 8:
		raise ChartError("Big number fits up to 8. Set Show top to 7 or less, or use Bar.")
	if len(parts) == 1:
		canvas.text((left + right) / 2, (top + bottom) / 2 - 20, shortNumber(parts[0][1]) or "n/a", 200, INK, "mm", True)
		canvas.text((left + right) / 2, (top + bottom) / 2 + 110, parts[0][0] if parts[0][0] != "All" else spec.get("valueName", ""), 32, SOFT, "mm")
		return
	across = min(len(parts), 4 if len(parts) > 3 else 3)
	down = math.ceil(len(parts) / across)
	cellWidth, cellHeight = (right - left) / across, min((bottom - top) / down, 320)
	for i, (name, value) in enumerate(parts):
		x, y = left + cellWidth * (i % across), top + cellHeight * (i // across) + 20
		canvas.line([(x, y), (x + cellWidth - 40, y)], GRID, 2)
		canvas.text(x, y + 20, canvas.fit(name, 26, cellWidth - 50), 26, SOFT)
		canvas.text(x, y + 60, shortNumber(value) or "n/a", 88, INK, "la", True)


def drawChart(spec, data, size="Wide (16:9)"):
	"""spec: kind, title, subtitle, note, showValues, valueName. Returns an RGB picture."""
	kind = spec.get("kind")
	if kind not in KINDS or size not in SIZES:
		raise ChartError("Unknown chart type or size.")
	if not data["categories"]:
		raise ChartError("There is nothing to draw.")
	if kind in ("Bar", "Stacked bar") and len(data["categories"]) > 60:
		raise ChartError("Too many bars to read. Use Line, or a bigger time step.")
	width, height = SIZES[size]
	canvas = Canvas(width, height)
	left, right, y, bottom = 60, width - 60, 48, height - 44
	for line in canvas.wrap(spec.get("title", ""), 40, right - left, 2, True):
		canvas.text(left, y, line, 40, INK, "la", True)
		y += 52
	if spec.get("subtitle"):
		canvas.text(left, y, canvas.fit(spec["subtitle"], 24, right - left), 24, SOFT)
		y += 40
	if spec.get("note"):
		canvas.text(left, bottom, canvas.fit(spec["note"], 18, right - left), 18, SOFT, "ls")
		bottom -= 44
	y += 18
	series = data["series"]
	if len(series) > 1 and kind not in ("Donut", "Big number"):
		y = drawLegend(canvas, series, left, y, right)
	area = (left, y, right, bottom)
	if kind == "Line":
		drawLine(canvas, spec, data, area)
	elif kind == "Donut":
		drawDonut(canvas, spec, data, area)
	elif kind == "Big number":
		drawNumbers(canvas, spec, data, area)
	else:
		drawBars(canvas, spec, data, area, "bar" in kind.lower(), kind.startswith("Stacked"))
	return canvas.finish()


def pngBytes(image):
	"""Pixels only: a fresh picture carries no metadata."""
	out = io.BytesIO()
	image.save(out, "PNG", optimize=True)
	return out.getvalue()
