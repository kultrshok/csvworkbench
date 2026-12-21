#!/usr/bin/env python3
# csv_engine: reads and repairs CSV files, merges them on common headers, and exports CSV or report Markdown.
# Standard library only. No network. Nothing found inside a file is ever run.

import csv
import io
import os
import re
import shutil
import statistics
import tempfile
import unicodedata
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

VERSION = "1.0.0"

MAX_FILE_BYTES = 200 * 1024 * 1024
MAX_ROWS = 500_000
MAX_CELLS = 10_000_000
MAX_COLUMNS = 1000
MAX_CELL_CHARS = 100_000
# how many lines one quoted cell may span before its opening quote is treated as a stray
MAX_JOINED_LINES = 100
MAX_ISSUES_PER_FILE = 2000
SOURCE_NAME = "Source file"

csv.field_size_limit(MAX_FILE_BYTES)


class CsvError(Exception):
	"""A problem to show the user as is."""


# ------------------------------------------------------------ text cleaning
INVISIBLE_RE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f​‌‍⁠﻿]")
MOJIBAKE_RE = re.compile("Ã[\u0080-¿Œ-™]|â€|Â[ -¿]")
WRAPPERS = {"'": "'", "`": "`", '"': '"', "‘": "’", "“": "”", "´": "´"}
WRAPPER_STARTS = tuple(WRAPPERS)
NUMBER_RE = re.compile(r"^[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)?(?:\.\d+)?(?:[eE][+-]?\d{1,3})?$")
def sizeShare(rows, columns):
	"""1.0 is full. Rows, cells and columns each have a limit, and the tightest one counts."""
	return max(rows / MAX_ROWS, rows * columns / MAX_CELLS, columns / MAX_COLUMNS)


# 1.23457E+11: what a spreadsheet leaves of a long number
ROUNDED_RE = re.compile(r"\d(?:\.\d+)?E\+(?:1[1-9]|[2-9]\d)")
IP_RE = re.compile(r"^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}$")


def cleanCell(text, unwrap=True):
	"""Returns (clean text, set of fix names)."""
	fixes = set()
	if not text:
		return text, fixes
	if not text.isascii() or not text.isprintable():
		fixed = INVISIBLE_RE.sub("", text.replace(" ", " "))
		if MOJIBAKE_RE.search(fixed):
			try:
				fixed = fixed.encode("cp1252").decode("utf-8")
			except (UnicodeEncodeError, UnicodeDecodeError):
				pass
		if fixed != text:
			fixes.add("special characters")
			text = fixed
	stripped = text.strip()
	if unwrap and stripped:
		if stripped.startswith('="') and stripped.endswith('"') and '"' not in stripped[2:-1]:
			stripped = stripped[2:-1]
			fixes.add("wrapping quotes or ticks")
		while len(stripped) >= 2 and stripped[0] in WRAPPERS and stripped[-1] == WRAPPERS[stripped[0]]:
			inner = stripped[1:-1]
			if stripped[0] in inner or stripped[-1] in inner:
				break
			stripped = inner.strip()
			fixes.add("wrapping quotes or ticks")
		# a lone leading tick is how spreadsheets mark "this is text"
		if len(stripped) > 1 and stripped[0] == "'" and (stripped[1].isdigit() or stripped[1] in "=+-@"):
			stripped = stripped[1:]
			fixes.add("wrapping quotes or ticks")
	if len(stripped) > MAX_CELL_CHARS:
		stripped = stripped[:MAX_CELL_CHARS]
		fixes.add("oversized cells (cut)")
	return stripped, fixes


def headerKey(name):
	"""Host Name, host_name and HOSTNAME all become hostname."""
	folded = unicodedata.normalize("NFKC", name).casefold()
	return "".join(c for c in folded if c.isalnum()) or folded.strip()


def parseNumber(text):
	"""Plain numbers, with thousands commas, a currency sign or a percent sign allowed. None if it isn't one."""
	text = text.strip()
	if not text or len(text) > 40:
		return None
	sign = 1
	if text[0] == "(" and text[-1] == ")":
		sign, text = -1, text[1:-1]
	text = text.replace("$", "").replace("€", "").replace("£", "").rstrip("%").strip()
	if not any(c.isdigit() for c in text) or not NUMBER_RE.match(text):
		return None
	value = float(text.replace(",", "")) * sign
	return value if abs(value) < 1e300 else None


DATE_FORMATS = (
	"%m/%d/%Y %H:%M:%S", "%m/%d/%Y %H:%M", "%m/%d/%Y %I:%M:%S %p", "%m/%d/%Y %I:%M %p", "%m/%d/%Y", "%m/%d/%y",
	"%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d/%m/%Y", "%b %d, %Y", "%d %b %Y", "%b %d %Y %H:%M:%S",
)


def parseDate(text):
	"""Returns a naive datetime as written, or None. Slash dates are read month first unless that can't be."""
	text = text.strip()
	if not 6 <= len(text) <= 40 or not any(c in text for c in "-/ ,T") or not any(c.isdigit() for c in text):
		return None
	if text[:4].isdigit():
		try:
			return datetime.fromisoformat(text.replace(" UTC", "")).replace(tzinfo=None)
		except ValueError:
			return None
	for pattern in DATE_FORMATS:
		try:
			return datetime.strptime(text, pattern)
		except ValueError:
			continue
	return None


def typeOf(text):
	text = text.strip()
	if not text:
		return "blank"
	if IP_RE.match(text):
		return "ip"
	if parseNumber(text) is not None:
		return "number"
	if parseDate(text) is not None:
		return "date"
	return "text"


def sortKey(text):
	if IP_RE.match(text):
		return (1, sum(int(p) << (24 - 8 * i) for i, p in enumerate(text.split("."))), "")
	number = parseNumber(text)
	if number is not None:
		return (0, number, "")
	return (2, 0, text.casefold())


# ------------------------------------------------------------ epoch times
EPOCH_DIVISOR = {10: 1, 13: 1000, 16: 1_000_000, 19: 1_000_000_000}
EPOCH_NAMES = {10: "seconds", 13: "milliseconds", 16: "microseconds", 19: "nanoseconds"}
EPOCH_RE = re.compile(r"^(\d{10}|\d{13}|\d{16}|\d{19})(?:\.(\d{1,9}))?$")
EPOCH_FLOOR = 1_000_000_000
TIME_HINT_RE = re.compile(r"time|date|epoch|stamp|created|updated|modified|start|end|seen|when|expire|login|logon|^ts$|_ts$|_at$", re.I)
ID_HINT_RE = re.compile(r"phone|mobile|fax|serial|account|acct|number|barcode|sku|\bid\b|_id$|id$", re.I)


def epochParts(text):
	"""(digits in the whole part, seconds as int, microseconds) or None if it can't be an epoch time."""
	match = EPOCH_RE.match(text.strip())
	if not match:
		return None
	digits = len(match.group(1))
	divisor = EPOCH_DIVISOR[digits]
	whole, rest = divmod(int(match.group(1)), divisor)
	if not EPOCH_FLOOR <= whole <= datetime.now().timestamp() + 5 * 366 * 86400:
		return None
	micros = rest * 1_000_000 // divisor
	if digits == 10 and match.group(2):
		micros = int(match.group(2).ljust(6, "0")[:6])
	return digits, whole, micros


def epochText(parts, useLocal, showMillis):
	moment = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=parts[1], microseconds=parts[2])
	if useLocal:
		moment = moment.astimezone()
	text = moment.strftime("%Y-%m-%d %H:%M:%S")
	return text + ".%03d" % (moment.microsecond // 1000) if showMillis else text


def looksLikeEpoch(name, values):
	"""True when a column is safe to convert without being asked."""
	filled = [v for v in values if v.strip()][:5000]
	if not filled:
		return False
	hits = sum(1 for v in filled if epochParts(v))
	if hits < len(filled) * 0.9:
		return False
	if TIME_HINT_RE.search(name):
		return True
	# 13+ digits in the right range is almost never anything else; 10 digits could be an id
	return not ID_HINT_RE.search(name) and len(filled[0].split(".")[0]) >= 13


# ------------------------------------------------------------ reading one file
class Issue:
	__slots__ = ("fileName", "fileId", "line", "level", "text", "before", "after", "row")

	def __init__(self, fileName, line, level, text, before="", after=""):
		self.fileName, self.fileId, self.line, self.level, self.text = fileName, None, line, level, text
		self.before, self.after = before[:2000], after[:2000]
		# the blended row it's about, if any
		self.row = None


class ParsedFile:
	def __init__(self, path):
		self.path = Path(path)
		self.name = self.path.name
		self.headers = []
		# each row is (line number, values, flag) where flag is "", "fixed" or "check"
		self.rows = []
		self.issues = []
		self.hiddenIssues = 0
		self.encoding = ""
		self.delimiter = ","

	def note(self, line, level, text, before="", after=""):
		if len(self.issues) < MAX_ISSUES_PER_FILE:
			self.issues.append(Issue(self.name, line, level, text, before, after))
		else:
			self.hiddenIssues += 1


def decodeBytes(data):
	if data.startswith((b"\xff\xfe", b"\xfe\xff")):
		return data.decode("utf-16", errors="replace"), "UTF-16"
	if b"\x00" in data[:200] and data[1:200:2].count(0) > 40:
		return data.decode("utf-16-le", errors="replace"), "UTF-16"
	try:
		return data.decode("utf-8-sig"), "UTF-8"
	except UnicodeDecodeError:
		return data.decode("cp1252", errors="replace"), "Windows-1252"


def splitLine(line, delimiter, quote='"'):
	if quote not in line:
		return line.split(delimiter)
	return next(csv.reader([line], delimiter=delimiter, quotechar=quote), [])


def modalWidth(lines, delimiter):
	"""(most common field count, share of lines that have it) over a sample."""
	widths = Counter(len(splitLine(l, delimiter)) for l in lines if l.strip() and l.count('"') % 2 == 0)
	if not widths:
		return 1, 0.0
	width, hits = max(widths.items(), key=lambda kv: (kv[1], kv[0]))
	return width, hits / sum(widths.values())


def findDelimiter(lines):
	best, bestScore = ",", 0.0
	for delimiter in ",;\t|":
		width, share = modalWidth(lines, delimiter)
		score = share * min(width, 12) if width > 1 else 0
		if score > bestScore:
			best, bestScore = delimiter, score
	return best


def readRecords(lines, delimiter, expected, parsed):
	"""Yields (line number, fields, raw text, note). Joins real multi-line cells and contains stray quotes."""
	i = 0
	while i < len(lines):
		line = lines[i]
		start = i
		i += 1
		if not line.strip():
			continue
		if '"' not in line:
			yield start + 1, line.split(delimiter), line, ""
			continue
		quotes = line.count('"')
		if quotes % 2 == 0:
			yield start + 1, splitLine(line, delimiter), line, ""
			continue
		joined = None
		for j in range(i, min(i + MAX_JOINED_LINES, len(lines))):
			quotes += lines[j].count('"')
			if quotes % 2 == 0:
				raw = "\n".join(lines[start:j + 1])
				fields = next(csv.reader(io.StringIO(raw, newline=""), delimiter=delimiter), [])
				if len(fields) == expected:
					joined = fields
					i = j + 1
				break
		if joined:
			yield start + 1, joined, raw, ""
		else:
			fields = [f.strip() for f in line.split(delimiter)]
			fields = [f[1:] if f.startswith('"') and f.count('"') == 1 else f for f in fields]
			fields = [f[:-1] if f.endswith('"') and f.count('"') == 1 else f for f in fields]
			yield start + 1, fields, line, "stray quote"


class ColumnProfile:
	"""What a column normally holds, used to work out where a split cell belongs."""

	def __init__(self, values):
		sample = [v.strip() for v in values]
		self.types = Counter(typeOf(v) for v in sample)
		self.total = max(len(sample), 1)
		distinct = set(sample)
		self.known = distinct if len(distinct) <= max(3, self.total * 0.3) else set()
		lengths = [len(v) for v in sample if v]
		self.length = statistics.median(lengths) if lengths else 0

	def score(self, text):
		text = text.strip()
		points = self.types[typeOf(text)] / self.total
		if self.known:
			points += 1.0 if text in self.known else -0.5
		elif text and self.length and max(len(text), self.length) > 3 * min(len(text), self.length) + 4:
			points -= 0.25
		return points


def repairWide(fields, raw, width, delimiter, profiles):
	"""A row with too many fields. Returns (fields, sure, how)."""
	extra = len(fields) - width
	if not any(f.strip() for f in fields[width:]):
		return fields[:width], True, "dropped empty extra columns"
	for quote in ("'", "`"):
		if quote in raw and "\n" not in raw:
			again = splitLine(raw, delimiter, quote)
			if len(again) == width:
				return again, True, "kept the text inside %s together" % ("ticks" if quote == "`" else "single quotes")
	if not profiles:
		return fields[:width - 1] + [delimiter.join(fields[width - 1:])], False, "put the extra text in the last column"
	ranked = []
	for at in range(width):
		merged = fields[:at] + [delimiter.join(fields[at:at + extra + 1])] + fields[at + extra + 1:]
		score = sum(p.score(v) for p, v in zip(profiles, merged))
		# free text has a space after its comma; a real column boundary usually doesn't
		score += 0.6 * sum(1 for f in fields[at + 1:at + extra + 1] if f.startswith(" ")) / extra
		ranked.append((score, at, merged))
	ranked.sort(key=lambda r: (-r[0], r[1]))
	sure = len(ranked) == 1 or ranked[0][0] - ranked[1][0] >= 0.5
	return ranked[0][2], sure, "rejoined the text split across columns %d to %d" % (ranked[0][1] + 1, ranked[0][1] + extra + 1)


def uniqueNames(names):
	used, out = set(), []
	for i, name in enumerate(names):
		name = re.sub(r"\s+", " ", name).strip()[:200] or "Column %d" % (i + 1)
		base, n = name, 2
		while headerKey(name) in used:
			name = "%s (%d)" % (base, n)
			n += 1
		used.add(headerKey(name))
		out.append(name)
	return out


def readCsv(path, unwrap=True, repair=True, hasHeader=True):
	"""Read and repair one file. Raises CsvError when it can't or shouldn't be read."""
	parsed = ParsedFile(path)
	try:
		size = parsed.path.stat().st_size
		if size > MAX_FILE_BYTES:
			raise CsvError("%s is %d MB. The limit is %d MB a file. Export it in %d parts, such as by site or date." % (parsed.name, size >> 20, MAX_FILE_BYTES >> 20, size // MAX_FILE_BYTES + 1))
		data = parsed.path.read_bytes()
	except OSError as error:
		raise CsvError("Couldn't read %s: %s" % (parsed.name, error.strerror or error))
	text, parsed.encoding = decodeBytes(data)
	del data
	if "�" in text:
		parsed.note(0, "check", "Some characters couldn't be decoded and show as �")
	lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
	del text
	if lines and re.match(r"^sep=.$", lines[0].strip(), re.I):
		lines[0] = ""
	if not any(l.strip() for l in lines):
		raise CsvError("%s is empty." % parsed.name)
	if len(lines) > MAX_ROWS * 2:
		raise CsvError("%s has %s lines. Export it in %d parts, such as by site or date." % (parsed.name, format(len(lines), ","), len(lines) // MAX_ROWS + 1))
	sample = lines[:2000]
	parsed.delimiter = delimiter = findDelimiter(sample)
	expected, share = modalWidth(sample, delimiter)
	if expected > MAX_COLUMNS:
		raise CsvError("%s has %d columns. The limit is %d." % (parsed.name, expected, MAX_COLUMNS))
	records = list(readRecords(lines, delimiter, expected, parsed))
	del lines

	# report exports often put a title line or two above the real header
	skip = 0
	if expected >= 3:
		while skip < min(10, len(records) - 1) and sum(1 for f in records[skip][1] if f.strip()) <= 1:
			parsed.note(records[skip][0], "fixed", "Skipped a title line above the header", records[skip][2])
			skip += 1
	records = records[skip:]
	if hasHeader:
		headerLine, header, _, _ = records.pop(0)
		header = [cleanCell(h)[0] for h in header]
	else:
		headerLine, header = 0, [""] * expected
	while header and not header[-1] and len(header) > expected:
		header.pop()
	blankTail = all(not "".join(r[1][len(header):]).strip() for r in records)
	if expected > len(header) and share > 0.5 and not blankTail:
		parsed.note(headerLine, "check", "The header names %d columns but the rows have %d. Added names for the rest." % (len(header), expected))
		header += [""] * (expected - len(header))
	if len(header) > MAX_COLUMNS:
		raise CsvError("%s has %d columns. The limit is %d." % (parsed.name, len(header), MAX_COLUMNS))
	if hasHeader:
		for i, name in enumerate(header):
			if not name:
				parsed.note(headerLine, "fixed", "Column %d had no name. Called it Column %d." % (i + 1, i + 1))
	parsed.headers = uniqueNames(header)
	width = len(parsed.headers)
	good = [r[1] for r in records if len(r[1]) == width and not r[3]][:2000]
	profiles = [ColumnProfile([row[c] for row in good]) for c in range(width)] if len(good) >= 3 else []

	headerCheck = [h.casefold() for h in header]
	cellFixes = Counter()
	firstFix = {}
	i = 0
	while i < len(records):
		line, fields, raw, note = records[i]
		i += 1
		flag = ""
		if hasHeader and len(fields) == width and fields[0] and [cleanCell(f)[0].casefold() for f in fields] == headerCheck:
			parsed.note(line, "fixed", "Dropped a repeat of the header row", raw)
			continue
		if note:
			flag = "check" if len(fields) != width else "fixed"
			parsed.note(line, flag, "Stray quote mark: read this line on its own", raw, delimiter.join(fields))
		if len(fields) > width:
			if repair:
				before = len(fields)
				fields, sure, how = repairWide(fields, raw, width, delimiter, profiles)
				if how != "dropped empty extra columns":
					level = "fixed" if sure and flag != "check" else "check"
					flag = level
					parsed.note(line, level, "%d columns instead of %d: %s" % (before, width, how), raw, " | ".join(fields))
			else:
				fields = fields[:width - 1] + [delimiter.join(fields[width - 1:])]
				flag = "check"
				parsed.note(line, "check", "Too many columns: the extra text is in the last column", raw)
		elif len(fields) < width:
			nextUp = records[i] if i < len(records) else None
			# a line break inside an unquoted cell: the next line finishes this one
			if repair and nextUp and not nextUp[3] and len(fields) + len(nextUp[1]) - 1 == width and profiles:
				firstType = profiles[0].types.most_common(1)[0][0]
				joined = fields[:-1] + [fields[-1] + " " + nextUp[1][0]] + nextUp[1][1:]
				if firstType not in ("text", "blank") and typeOf(nextUp[1][0]) != firstType and typeOf(fields[0]) == firstType:
					i += 1
					parsed.note(line, "check", "Joined with line %d: a line break had split this row" % nextUp[0], raw + "\n" + nextUp[2], " | ".join(joined))
					fields, flag = joined, "check"
			if len(fields) < width:
				parsed.note(line, "check", "%d columns instead of %d: filled the rest with blanks" % (len(fields), width), raw)
				fields = fields + [""] * (width - len(fields))
				flag = "check"
		values = []
		for c, cell in enumerate(fields):
			# the quick test skips the full clean for ordinary cells
			if cell and (not cell.isascii() or not cell.isprintable() or cell[0] in " '`\"=" or cell[-1] == " " or len(cell) > MAX_CELL_CHARS):
				cell, fixes = cleanCell(cell, unwrap)
				for fix in fixes:
					cellFixes[(fix, c)] += 1
					firstFix.setdefault((fix, c), (line, fields[c], cell))
			values.append(cell)
		if any(values):
			parsed.rows.append((line, values, flag))
	for (fix, c), count in cellFixes.items():
		line, before, after = firstFix[(fix, c)]
		level = "check" if "cut" in fix else "fixed"
		parsed.note(line, level, "%s: cleaned %s in %s cell%s" % (parsed.headers[c], fix, format(count, ","), "" if count == 1 else "s"), before, after)
	for c, name in enumerate(parsed.headers):
		rounded = [(line, values[c]) for line, values, _ in parsed.rows if "E+" in values[c] and ROUNDED_RE.fullmatch(values[c])]
		if rounded:
			parsed.note(rounded[0][0], "check", "%s: a spreadsheet rounded %s long numbers. The real digits aren't in this file, so export it again without opening it in a spreadsheet" % (name, format(len(rounded), ",")), rounded[0][1])
	if parsed.hiddenIssues:
		parsed.issues.append(Issue(parsed.name, 0, "check", "%s more rows needed fixing and aren't listed" % format(parsed.hiddenIssues, ",")))
	return parsed


# ------------------------------------------------------------ the merged table
class Column:
	def __init__(self, name, builtIn=False):
		self.name = name
		self.key = headerKey(name)
		self.builtIn = builtIn
		self.spellings = {name}
		self.files = set()
		self.epoch = False
		# made by a blend, not read from a file
		self.made = False


class Row:
	__slots__ = ("values", "raw", "fileId", "line", "flag", "files")

	def __init__(self, values, fileId, line, flag):
		self.values, self.fileId, self.line, self.flag = values, fileId, line, flag
		# column -> the epoch text it had before conversion
		self.raw = None
		# ids of the files a blended row came from
		self.files = None


class TooBig(CsvError):
	"""The file is fine, but there's no room left for it in this session."""


class Table:
	"""Every imported row under one set of columns. Column 0 is always the source file name."""

	def __init__(self):
		self.columns = [Column(SOURCE_NAME, True)]
		self.rows = []
		self.files = {}
		self.issues = []
		self.useLocal = False
		self.nextId = 1
		# rows held outside the table, such as blended ones, that column changes must reach too
		self.others = lambda: ()

	def allRows(self):
		mine = set(self.rows)
		return self.rows + [r for r in self.others() if r not in mine]

	def findColumn(self, name):
		key = headerKey(name)
		for i, column in enumerate(self.columns):
			if column.key == key and not column.builtIn and not column.made:
				return i
		return None

	def size(self, moreRows=0, names=()):
		"""(share of the tightest limit, rows, cells), now or with another file's rows and headers added."""
		columns = sum(1 for c in self.columns if c.builtIn or c.files)
		for name in names:
			at = self.findColumn(name)
			columns += at is None or not self.columns[at].files
		rows = len(self.rows) + moreRows
		return sizeShare(rows, columns), rows, rows * columns

	def padRows(self):
		width = len(self.columns)
		for row in self.allRows():
			if len(row.values) < width:
				row.values.extend([""] * (width - len(row.values)))

	def makeColumn(self, name):
		"""A column for blended values. Returns its index; blending again uses the same one."""
		for i, column in enumerate(self.columns):
			if column.made and column.name == name:
				return i
		if len(self.columns) >= MAX_COLUMNS:
			raise CsvError("That would pass the limit of %s columns." % format(MAX_COLUMNS, ","))
		self.columns.append(Column(name))
		self.columns[-1].made = True
		return len(self.columns) - 1

	def addFile(self, parsed, convertEpoch=True):
		"""Merge a parsed file in. Returns (file id, indexes of the columns that are new)."""
		newNames = [n for n in parsed.headers if self.findColumn(n) is None]
		total = len(self.columns) + len(newNames)
		share, rowCount, cells = self.size(len(parsed.rows), parsed.headers)
		if share > 1 or total > MAX_COLUMNS:
			raise TooBig("%s doesn't fit: that would make %s rows and %s cells." % (parsed.name, format(rowCount, ","), format(cells, ",")))
		fileId = self.nextId
		self.nextId += 1
		target, added = [], []
		for name in parsed.headers:
			at = self.findColumn(name)
			if at is None:
				at = len(self.columns)
				label = name if headerKey(name) != self.columns[0].key else name + " (imported)"
				column = Column(label)
				column.key = headerKey(name)
				self.columns.append(column)
				added.append(at)
			self.columns[at].spellings.add(name)
			self.columns[at].files.add(fileId)
			target.append(at)
		self.padRows()
		blank = [""] * len(self.columns)
		blank[0] = parsed.name
		newRows = []
		for line, values, flag in parsed.rows:
			merged = blank.copy()
			for at, value in zip(target, values):
				merged[at] = value
			newRows.append(Row(merged, fileId, line, flag))
		self.rows.extend(newRows)
		self.files[fileId] = {"name": parsed.name, "path": parsed.path, "rows": len(newRows), "encoding": parsed.encoding, "delimiter": parsed.delimiter}
		for issue in parsed.issues:
			issue.fileId = fileId
		self.issues.extend(parsed.issues)
		if convertEpoch:
			for at, name in zip(target, parsed.headers):
				if looksLikeEpoch(name, [r.values[at] for r in newRows]):
					count, kinds = self.convertEpoch(at, newRows)
					note = Issue(parsed.name, 0, "fixed", "%s: turned %s epoch times (%s) into dates" % (name, format(count, ","), ", ".join(kinds)))
					note.fileId = fileId
					self.issues.append(note)
		return fileId, added

	def removeFile(self, fileId):
		self.rows = [r for r in self.rows if r.fileId != fileId]
		self.issues = [i for i in self.issues if i.fileId != fileId]
		self.files.pop(fileId, None)
		for column in self.columns:
			column.files.discard(fileId)

	def convertEpoch(self, at, rows=None):
		"""Turn epoch values into dates. The unit is read per value, so seconds and milliseconds can be mixed."""
		count, kinds = 0, set()
		for row in self.allRows() if rows is None else rows:
			parts = epochParts(row.values[at])
			if parts:
				if row.raw is None:
					row.raw = {}
				row.raw[at] = row.values[at]
				kinds.add(EPOCH_NAMES[parts[0]])
				count += 1
		if count:
			self.columns[at].epoch = True
			self.renderEpoch(at)
		return count, sorted(kinds)

	def renderEpoch(self, at):
		held = [(row, epochParts(row.raw[at])) for row in self.allRows() if row.raw and at in row.raw]
		# one layout for the whole column: milliseconds show everywhere or nowhere
		showMillis = any(parts[2] >= 1000 for _, parts in held)
		for row, parts in held:
			row.values[at] = epochText(parts, self.useLocal, showMillis)

	def revertEpoch(self, at):
		for row in self.allRows():
			if row.raw and at in row.raw:
				row.values[at] = row.raw.pop(at)
		self.columns[at].epoch = False

	def setTimeZone(self, useLocal):
		self.useLocal = bool(useLocal)
		for at, column in enumerate(self.columns):
			if column.epoch:
				self.renderEpoch(at)

	def mergeColumns(self, source, target):
		"""Move source's values into target where target is blank. Returns (moved rows, clashes left behind)."""
		moved, clashes = [], 0
		for row in self.allRows():
			value = row.values[source]
			if not value:
				continue
			if not row.values[target] or row.values[target] == value:
				moved.append((row, value, row.values[target], row.raw.pop(source, None) if row.raw else None))
				row.values[target], row.values[source] = value, ""
				if moved[-1][3] is not None:
					row.raw[target] = moved[-1][3]
			else:
				clashes += 1
		if self.columns[source].epoch:
			self.columns[target].epoch = True
			self.renderEpoch(target)
		return moved, clashes

	def commonColumns(self):
		"""Indexes of the columns every imported file has."""
		return [i for i, c in enumerate(self.columns) if not c.builtIn and self.files and len(c.files) == len(self.files)]


def dedupeRows(rows, columns, ignoreCase=True, keepLast=False):
	"""Returns (kept rows, removed rows). Rows match when every listed column matches, ignoring outer spaces."""
	seen, kept, removed = set(), [], []
	for row in reversed(rows) if keepLast else rows:
		key = tuple(row.values[c].strip().casefold() if ignoreCase else row.values[c].strip() for c in columns)
		if key in seen:
			removed.append(row)
		else:
			seen.add(key)
			kept.append(row)
	if keepLast:
		kept.reverse()
	return kept, removed


# ------------------------------------------------------------ a view: order, filter, sort, search
FILTER_OPS = ("contains", "does not contain", "equals", "does not equal", "starts with", "ends with", "is blank", "is not blank", "greater than", "less than", "between", "is one of")


def makeTest(op, value="", value2=""):
	"""Returns a function that says whether a cell passes. All matching is plain text, never a pattern."""
	if op not in FILTER_OPS:
		raise CsvError("Unknown filter: %s" % op)
	if op == "is one of":
		wanted = set(value)
		return lambda cell: cell in wanted
	needle = value.strip().casefold()
	low, high = sortKey(value.strip()), sortKey(value2.strip())
	if op == "between" and high < low:
		low, high = high, low
	return {
		"contains": lambda cell: needle in cell.casefold(),
		"does not contain": lambda cell: needle not in cell.casefold(),
		"equals": lambda cell: cell.strip().casefold() == needle,
		"does not equal": lambda cell: cell.strip().casefold() != needle,
		"starts with": lambda cell: cell.strip().casefold().startswith(needle),
		"ends with": lambda cell: cell.strip().casefold().endswith(needle),
		"is blank": lambda cell: not cell.strip(),
		"is not blank": lambda cell: bool(cell.strip()),
		# like is compared with like: a number test never passes a text cell
		"greater than": lambda cell: bool(cell) and sortKey(cell)[0] == low[0] and sortKey(cell) > low,
		"less than": lambda cell: bool(cell) and sortKey(cell)[0] == low[0] and sortKey(cell) < low,
		# text ranges include everything that starts with the upper value, so a date range covers its last day
		"between": lambda cell: bool(cell) and (low <= sortKey(cell) <= high or (high[0] == 2 and low[0] == 2 and cell.casefold().startswith(high[2]))),
	}[op]


class View:
	"""Which columns and rows of a table are showing, and in what order."""

	def __init__(self, table):
		self.table = table
		self.order = []
		self.rows = []
		self.filters = {}
		self.sorts = []
		self.query = ""
		self.onlyMatches = False
		self.shown = []
		self.matchCount = 0

	def refresh(self):
		tests = [(c, f["test"]) for c, f in self.filters.items()]
		rows = [r for r in self.rows if all(test(r.values[c]) for c, test in tests)] if tests else list(self.rows)
		needle = self.query.strip().casefold()
		if needle:
			hits = [r for r in rows if self.matches(r, needle)]
			self.matchCount = len(hits)
			if self.onlyMatches:
				rows = hits
		else:
			self.matchCount = 0
		for c, descending in reversed(self.sorts):
			filled = [r for r in rows if r.values[c]]
			filled.sort(key=lambda r: sortKey(r.values[c]), reverse=descending)
			# blanks go last either way
			rows = filled + [r for r in rows if not r.values[c]]
		self.shown = rows

	def matches(self, row, needle):
		values = row.values
		return any(needle in values[c].casefold() for c in self.order)

	def sortBy(self, column, descending):
		self.sorts = [(column, descending)] + [s for s in self.sorts if s[0] != column][:2]

	def setFilter(self, column, op, value="", value2=""):
		if op == "is one of":
			label = "%d picked" % len(value)
		else:
			label = " ".join(p for p in (op, value, "and " + value2 if op == "between" else "") if p)
		self.filters[column] = {"op": op, "value": value, "value2": value2, "test": makeTest(op, value, value2), "label": label}

	def moveColumns(self, columns, before):
		"""Move columns so they sit in front of position `before` (an index into the current order)."""
		moving = [c for c in self.order if c in columns]
		before -= sum(1 for c in self.order[:before] if c in columns)
		rest = [c for c in self.order if c not in columns]
		self.order = rest[:before] + moving + rest[before:]


# ------------------------------------------------------------ chart numbers
MEASURES = ("Count rows", "Count different values", "Sum", "Average", "Smallest", "Largest")
BUCKETS = ("Auto", "Hour", "Day", "Week", "Month", "Quarter", "Year", "As written")


def bucketLabel(moment, bucket):
	if bucket == "Hour":
		return moment.strftime("%Y-%m-%d %H:00")
	if bucket == "Day":
		return moment.strftime("%Y-%m-%d")
	if bucket == "Week":
		return (moment - timedelta(days=moment.weekday())).strftime("%Y-%m-%d")
	if bucket == "Month":
		return moment.strftime("%Y-%m")
	if bucket == "Quarter":
		return "%d Q%d" % (moment.year, (moment.month + 2) // 3)
	return str(moment.year)


def bucketRange(first, last, bucket):
	"""Every label between two dates, so a quiet day shows as a gap or zero instead of vanishing."""
	step = {"Hour": timedelta(hours=1), "Day": timedelta(days=1), "Week": timedelta(days=7)}.get(bucket, timedelta(days=27))
	labels, at = [], first
	while at <= last and len(labels) < 2000:
		label = bucketLabel(at, bucket)
		if not labels or labels[-1] != label:
			labels.append(label)
		at += step
	end = bucketLabel(last, bucket)
	if labels and labels[-1] != end:
		labels.append(end)
	return labels


def measureOf(values, measure):
	if measure == "Count rows":
		return len(values)
	if measure == "Count different values":
		return len({v.strip().casefold() for v in values if v.strip()})
	numbers = [n for n in (parseNumber(v) for v in values) if n is not None]
	if not numbers:
		return None
	if measure == "Sum":
		return sum(numbers)
	if measure == "Average":
		return sum(numbers) / len(numbers)
	return min(numbers) if measure == "Smallest" else max(numbers)


def chartData(rows, category, measure="Count rows", value=None, split=None, bucket="Auto", order="Largest first", top=10, maxSeries=7):
	"""Group rows for a chart. Returns {categories, series: [(name, values)], isTime, notes, bucket}."""
	if measure not in MEASURES or bucket not in BUCKETS:
		raise CsvError("Unknown chart setting.")
	if measure != "Count rows" and value is None:
		raise CsvError("Pick the column to measure.")
	if not rows:
		raise CsvError("There are no rows to chart.")
	top = min(max(int(top), 1), 50)
	notes = []
	if measure not in ("Count rows", "Count different values"):
		skipped = sum(1 for r in rows if r.values[value].strip() and parseNumber(r.values[value]) is None)
		if skipped:
			notes.append("%s values that aren't numbers were left out" % format(skipped, ","))
	isTime = False
	if category is None:
		keyed = [("All", r) for r in rows]
	else:
		filled = [r for r in rows if r.values[category].strip()]
		sample = filled[:500]
		isTime = bucket != "As written" and bool(sample) and sum(1 for r in sample if parseDate(r.values[category])) >= 0.8 * len(sample)
		if isTime:
			dated = [(parseDate(r.values[category]), r) for r in rows]
			lost = sum(1 for moment, _ in dated if moment is None)
			if lost:
				notes.append("%s rows with no usable date were left out" % format(lost, ","))
			dated = [d for d in dated if d[0] is not None]
			first, last = min(d[0] for d in dated), max(d[0] for d in dated)
			if bucket == "Auto":
				days = (last - first).total_seconds() / 86400
				bucket = "Hour" if days <= 2 else "Day" if days <= 62 else "Week" if days <= 200 else "Month" if days <= 1500 else "Year"
			labels = bucketRange(first, last, bucket)
			if len(labels) > 400:
				raise CsvError("That makes %d points. Pick a bigger time step." % len(labels))
			keyed = [(bucketLabel(moment, bucket), r) for moment, r in dated]
		else:
			keyed = [(r.values[category].strip() or "(blank)", r) for r in rows]
	groups = {}
	for key, row in keyed:
		groups.setdefault(key, []).append(row)
	cells = lambda members: [r.values[value] if value is not None else "" for r in members]
	if isTime:
		categories = labels
	else:
		totals = {k: measureOf(cells(m), measure) for k, m in groups.items()}
		if order == "By name":
			categories = sorted(groups, key=sortKey)
		elif order == "As they appear":
			categories = list(groups)
		else:
			reverse = order == "Largest first"
			categories = sorted(groups, key=lambda k: (totals[k] is None, (-totals[k] if reverse else totals[k]) if totals[k] is not None else 0))
		if len(categories) > top:
			# the biggest ones stay whatever the order, and the rest fold into Other
			biggest = set(sorted(groups, key=lambda k: (totals[k] is None, -(totals[k] or 0)))[:top])
			folded = [k for k in categories if k not in biggest]
			other = "Other (%d)" % len(folded)
			groups[other] = [r for k in folded for r in groups[k]]
			categories = [k for k in categories if k in biggest] + [other]
	if split is None:
		names = [None]
		seriesOf = lambda row: None
	else:
		label = lambda row: row.values[split].strip() or "(blank)"
		counts = Counter(label(r) for _, r in keyed)
		names = [n for n, _ in counts.most_common(maxSeries)]
		keep = set(names)
		if len(counts) > maxSeries:
			names.append("Other")
		seriesOf = lambda row: label(row) if label(row) in keep else "Other"
	empty = 0 if measure in ("Count rows", "Count different values", "Sum") else None
	series = []
	buckets = {}
	for c in categories:
		for row in groups.get(c, ()):
			buckets.setdefault((seriesOf(row), c), []).append(row)
	for name in names:
		values = []
		for c in categories:
			members = buckets.get((name, c))
			result = measureOf(cells(members), measure) if members else empty
			values.append(empty if result is None else result)
		series.append((name, values))
	return {"categories": categories, "series": series, "isTime": isTime, "notes": notes, "bucket": bucket if isTime else ""}


# ------------------------------------------------------------ export
def safeCell(text):
	"""Stop a spreadsheet from running a cell as a formula. Plain numbers such as -5 are left alone."""
	if text and text.lstrip()[:1] in ("=", "+", "-", "@") and parseNumber(text) is None:
		return "'" + text
	return "'" + text if text[:1] in ("\t", "\r") else text


def writeSafely(path, data):
	"""Write bytes through a temporary file. Anything already there is kept as .bak first."""
	path = Path(path)
	handle, temp = tempfile.mkstemp(prefix="~", suffix=".tmp", dir=str(path.parent))
	try:
		with os.fdopen(handle, "wb") as out:
			out.write(data)
		if path.exists():
			shutil.copy2(path, str(path) + ".bak")
		os.replace(temp, path)
	except Exception:
		if os.path.exists(temp):
			os.unlink(temp)
		raise


def exportCsv(path, view):
	out = io.StringIO(newline="")
	writer = csv.writer(out, lineterminator="\r\n")
	writer.writerow([safeCell(view.table.columns[c].name) for c in view.order])
	for row in view.shown:
		writer.writerow([safeCell(row.values[c]) for c in view.order])
	# the byte order mark makes Excel read accents correctly; Report Prep strips it
	writeSafely(path, out.getvalue().encode("utf-8-sig", errors="replace"))
	return len(view.shown)


# what md_to_pdf.py can lay out: 6.5 in of text width, and no table row taller than a page
MAX_REPORT_COLUMNS = 12
MAX_REPORT_CELL = 200
MD_ENTITIES = {"&": "&amp;", "<": "&lt;", ">": "&gt;", "[": "&#91;", "]": "&#93;", "|": "&#124;"}


def mdText(text, limit=None):
	"""Data as plain report text. md_to_pdf.py decodes entities and reads \\* as a star; no other escape works there."""
	text = re.sub(r"\s+", " ", text).strip()
	if limit and len(text) > limit:
		text = text[:limit - 1].rstrip() + "\u2026"
	if text.count("`") > 1:
		text = text.replace("`", "'")
	return "".join(MD_ENTITIES.get(c, c) for c in text).replace("*", "\\*")


def mdPlain(text):
	"""For the title and kicker, which the builder also prints undecoded in the page footer."""
	return re.sub(r"\s+", " ", re.sub(r"[*`\[\]<>|]", "", text)).strip()


def mdTable(rows):
	rows = [[mdText(c, MAX_REPORT_CELL) for c in row] for row in rows]
	out = ["| " + " | ".join(rows[0]) + " |", "|" + "---|" * len(rows[0])]
	return out + ["| " + " | ".join(row) + " |" for row in rows[1:]] + [""]


def formatNumber(value):
	if value is None:
		return ""
	if float(value).is_integer():
		return format(int(value), ",")
	return format(value, ",.2f")


def chartTable(chart):
	data = chart["data"]
	head = [chart.get("categoryName") or "Category"] + [name or chart.get("valueName") or "Value" for name, _ in data["series"]]
	return [head] + [[c] + [formatNumber(values[i]) for _, values in data["series"]] for i, c in enumerate(data["categories"])]


def buildMarkdown(title, kicker="", subtitle="", view=None, maxRows=500, charts=(), chartNumbers=False, sources=True, useLocal=False, withTable=True):
	"""charts: list of {path, title, note, data, ...}. Output stays inside what the report builder reads."""
	withTable = withTable and view is not None and bool(view.order)
	if withTable and len(view.order) > MAX_REPORT_COLUMNS:
		raise CsvError("A report page fits %d columns and there are %d. Take some out, or leave the table out." % (MAX_REPORT_COLUMNS, len(view.order)))
	out = ["# " + (mdPlain(title) or "Untitled"), ""]
	if kicker.strip() or subtitle.strip():
		# the builder only reads this line when both the label and the dot are there
		out += ["**%s** \u00b7 %s" % (mdPlain(kicker).upper() or "REPORT", mdText(subtitle)), ""]
	if charts:
		out += ["## Charts", ""]
		for chart in charts:
			caption = mdPlain(chart["title"]) or "Chart"
			out += ["![%s](%s)" % (caption, chart["path"]), "", "*%s*" % (mdPlain(chart.get("note") or "") or caption), ""]
			if chartNumbers:
				if len(chart["data"]["series"]) >= MAX_REPORT_COLUMNS:
					raise CsvError("The numbers table for a chart has too many columns for a report page.")
				out += mdTable(chartTable(chart))
	if withTable:
		total = len(view.shown)
		maxRows = min(max(int(maxRows), 1), 5000)
		out += ["## Data", ""]
		if total > maxRows:
			out += ["First %s of %s rows." % (format(maxRows, ","), format(total, ",")), ""]
		if any(len(r.values[c]) > MAX_REPORT_CELL for r in view.shown[:maxRows] for c in view.order):
			out += ["Cells over %d characters are shortened here." % MAX_REPORT_CELL, ""]
		out += mdTable([[view.table.columns[c].name for c in view.order]] + [[r.values[c] for c in view.order] for r in view.shown[:maxRows]])
		if any(view.table.columns[c].epoch for c in view.order):
			out += ["Converted times are in %s." % ("local time" if useLocal else "UTC"), ""]
	if sources and view is not None:
		used = Counter(f for r in view.shown for f in r.files or (r.fileId,))
		names = [(view.table.files[f]["name"], n) for f, n in sorted(used.items()) if f in view.table.files]
		if names:
			out += ["## Data files", ""] + mdTable([["File", "Rows used"]] + [[n, format(c, ",")] for n, c in names])
	return "\n".join(out).rstrip() + "\n"
