#!/usr/bin/env python3
# md_to_pdf: turn Markdown reports into PDFs, using the page kit in pdfdoc.py.
"""Turn Markdown reports into PDFs.

	python tools\\md_to_pdf.py "report.md"
	python tools\\md_to_pdf.py "reports\\*.md" --output-folder pdf --force

Each Markdown file becomes a PDF with the same name, next to it or in --output-folder.
The report says who wrote it, under the title: the username of the person running this, or --author.
A PDF that's already there is only replaced with --force.

Supported Markdown:
	# Title                     the report title (first one only); later "# " headings are sections
	**KICKER** \u00b7 subtitle       optional line right after the title: label and grey subtitle
	## / ### / ####             section headings
	paragraphs, **bold**, *italic*, `code`, [link text](url), \\* for a plain star
	- or * bullets, 1. numbered lists
	| pipe | tables |
	```fenced code blocks```
	> **Callout title**         block quotes become shaded callout boxes
	![caption](image.png)       pictures, by relative path, from the report's folder or the folder
	                            this runs in; a following *caption* line is used as the caption
	---                         horizontal rule (ignored; spacing comes from headings)
	<!-- pagebreak -->          start a new page
Paragraphs under a "Bibliography", "References" or "Sources" heading are set in small type.
"""

import argparse
import glob
import html
import os
import re
import sys
import tempfile
from pathlib import Path

import crash_log

if __name__ == "__main__":
	# before the other imports, so a missing package is logged too
	crash_log.install("ReportPrep")

sys.path.insert(0, str(Path(__file__).resolve().parent))

from reportlab.platypus.doctemplate import LayoutError

from pdfdoc import FULL_WIDTH, build, bullet, callout, code, currentUsername, h1, h2, h3, headerBlock, img, numbered, pageBreak, para, table, writtenBy

VERSION = "0.4.0"

MAX_REPORT_BYTES = 20 * 1024 * 1024
# narrowest column, in DXA, so short columns stay readable
MIN_COLUMN = 700
# 16.5 by 20.3 cm: a bigger picture is scaled down to this
IMAGE_MAX_WIDTH = 6.5
IMAGE_MAX_HEIGHT = 8.0
SMALL_PRINT = ("bibliography", "references", "sources")

TITLE_RE = re.compile(r"^#\s+(.*)$")
HEADING_RE = re.compile(r"^(#{1,4})\s+(.*)$")
KICKER_RE = re.compile(r"^\*\*([^*]{1,200})\*\*\s*[\u00b7|\-]\s*(.*)$")
BULLET_RE = re.compile(r"^\s*[-*+]\s+(.*)$")
NUMBERED_RE = re.compile(r"^\s*\d{1,9}[.)]\s+(.*)$")
IMAGE_RE = re.compile(r"^!\[([^\]]{0,1000})\]\(([^)]{1,1000})\)\s*$")
CAPTION_RE = re.compile(r"^\*([^*].*?)\*\s*$")
DIVIDER_RE = re.compile(r"^\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$")
PAGE_BREAK_RE = re.compile(r"^<!--\s*page\s*-?break\s*-->$", re.I)
RULE_RE = re.compile(r"^\s*(-{3,}|\*{3,}|_{3,})\s*$")
# the length caps keep a crafted line from making the search crawl
LINK_RE = re.compile(r"(?<!!)\[([^\]]{1,1000})\]\(([^)]{1,2000})\)")
SCHEME_RE = re.compile(r"^[a-z][a-z0-9+.\-]*:", re.I)
SAFE_SCHEME_RE = re.compile(r"^(?:https?|mailto):", re.I)


def linkText(match):
	"""[text](url) prints as 'text (url)'. Only web, mail and relative addresses are shown."""
	label, url = match.groups()
	if label == url or (SCHEME_RE.match(url) and not SAFE_SCHEME_RE.match(url)):
		return label
	return "%s (%s)" % (label, url)


def toMarkup(text):
	"""Markdown inline text -> pdfdoc markup. pdfdoc handles bold, italic and code itself."""
	parts = re.split(r"(`[^`]*`)", text)
	for i, part in enumerate(parts):
		if i % 2:
			# a pair of stars inside code would otherwise turn italic
			parts[i] = part.replace("*", "\\*")
		else:
			parts[i] = html.unescape(LINK_RE.sub(linkText, part).replace("<br>", " "))
	return "".join(parts)


def splitRow(line):
	"""Cells of one '| a | b |' row. '\\|' inside a cell is a plain pipe."""
	line = line.strip()
	if line.startswith("|"):
		line = line[1:]
	if line.endswith("|") and not line.endswith("\\|"):
		line = line[:-1]
	return [toMarkup(cell.strip().replace("\\|", "|")) for cell in re.split(r"(?<!\\)\|", line)]


def fitRow(cells, count):
	"""Exactly one cell per column: short rows are padded, extra cells join the last one."""
	if len(cells) > count:
		return cells[:count - 1] + [" | ".join(cells[count - 1:])]
	return cells + [""] * (count - len(cells))


def columnWidths(header, rows):
	"""Share the width by each column's longest text, with a minimum per column."""
	# long cells wrap anyway, so their weight is capped to leave the others room
	weights = [min(max(max(len(row[i]) for row in [header] + rows), 4), 60) for i in range(len(header))]
	widths = [max(FULL_WIDTH * weight / sum(weights), MIN_COLUMN) for weight in weights]
	return [round(width * FULL_WIDTH / sum(widths)) for width in widths]


def findPicture(target, folder):
	"""The picture's path if it's a relative path inside the report's folder or the working folder, else None."""
	target = html.unescape(target).replace("%20", " ")
	if SCHEME_RE.match(target) or target[:1] in ("/", "\\"):
		return None
	path = (Path(folder) / target).resolve()
	allowed = (Path(folder).resolve(), Path.cwd().resolve())
	return path if any(path.is_relative_to(root) for root in allowed) and path.is_file() else None


class Reader:
	"""Walks the Markdown lines and collects pdfdoc flowables in .flow."""

	def __init__(self, text, folder, warn=print, author=None):
		self.author = author or currentUsername()
		self.lines = text.splitlines()
		self.folder = folder
		self.warn = warn
		self.at = 0
		self.flow = []
		self.pending = []
		self.smallPrint = False
		self.title, self.kicker = None, "REPORT"

	def peek(self):
		return self.lines[self.at].strip() if self.at < len(self.lines) else None

	def skipBlank(self):
		while self.peek() == "":
			self.at += 1

	def takeWhile(self, test):
		start = self.at
		while self.at < len(self.lines) and test(self.lines[self.at]):
			self.at += 1
		return self.lines[start:self.at]

	def flush(self):
		if self.pending:
			self.flow.append(para(toMarkup(" ".join(self.pending)), "small" if self.smallPrint else "body"))
			self.pending = []

	def readTitle(self):
		self.skipBlank()
		match = TITLE_RE.match(self.peek() or "")
		if not match:
			self.at = 0
			self.flow.append(writtenBy(self.author))
			return
		self.title, subtitle = match.group(1).strip(), ""
		self.at += 1
		self.skipBlank()
		match = KICKER_RE.match(self.peek() or "")
		if match:
			self.kicker, subtitle = match.group(1).strip(), match.group(2).strip()
			self.at += 1
		self.flow += headerBlock(self.kicker, toMarkup(self.title), toMarkup(subtitle), bigGap="WHITEPAPER" in self.kicker.upper(), author=self.author)

	def readHeading(self, match):
		text = toMarkup(match.group(2).strip())
		# "#" and "##" are both top-level sections
		self.flow.append({1: h1, 2: h1, 3: h2, 4: h3}[len(match.group(1))](text))
		self.smallPrint = text.strip("* ").lower().startswith(SMALL_PRINT)
		self.at += 1

	def readCode(self):
		self.at += 1
		self.flow += code("\n".join(self.takeWhile(lambda l: not l.strip().startswith("```"))))
		self.at += 1

	def readPicture(self, match):
		caption = match.group(1)
		self.at += 1
		# an italic line after the picture, blank lines aside, is its caption
		resume = self.at
		self.skipBlank()
		after = CAPTION_RE.match(self.peek() or "")
		if after:
			caption = after.group(1)
			self.at += 1
		else:
			self.at = resume
		path = findPicture(match.group(2), self.folder)
		if path is None:
			self.warn("  warning: picture missing or outside the report's folder, skipped: %s" % match.group(2))
			return
		try:
			self.flow += img(path, IMAGE_MAX_WIDTH, toMarkup(caption) or None, IMAGE_MAX_HEIGHT)
		except (OSError, ValueError) as error:
			crash_log.record("A picture was skipped", error)
			self.warn("  warning: picture couldn't be used, skipped: %s" % error)

	def readQuote(self):
		lines = [l.strip()[1:].strip() for l in self.takeWhile(lambda l: l.strip().startswith(">"))]
		lines = [l for l in lines if l]
		match = re.match(r"^\*\*(.+)\*\*$", lines[0]) if lines else None
		title = match.group(1) if match else "Note"
		self.flow += [callout(toMarkup(title), toMarkup(" ".join(lines[1:] if match else lines))), para("")]

	def readTable(self):
		lines = self.takeWhile(lambda l: l.strip().startswith("|"))
		header = splitRow(lines[0])
		rows = [fitRow(splitRow(l), len(header)) for l in lines[1:] if not DIVIDER_RE.match(l.strip())]
		self.flow += [table(header, rows, columnWidths(header, rows)), para("")]

	def readBody(self):
		while self.at < len(self.lines):
			line = self.peek()
			heading, picture = HEADING_RE.match(line), IMAGE_RE.match(line)
			isBreak = PAGE_BREAK_RE.match(line)
			isBlank = not line or RULE_RE.match(line)
			isBlock = heading or picture or isBreak or isBlank or line.startswith(("```", ">", "|")) or BULLET_RE.match(line) or NUMBERED_RE.match(line)
			if not isBlock:
				self.pending.append(line)
				self.at += 1
				continue
			self.flush()
			if isBreak:
				self.flow.append(pageBreak())
				self.at += 1
			elif isBlank:
				self.at += 1
			elif heading:
				self.readHeading(heading)
			elif line.startswith("```"):
				self.readCode()
			elif picture:
				self.readPicture(picture)
			elif line.startswith(">"):
				self.readQuote()
			elif line.startswith("|"):
				self.readTable()
			elif BULLET_RE.match(line):
				self.flow += [bullet(toMarkup(BULLET_RE.match(l).group(1))) for l in self.takeWhile(BULLET_RE.match)]
			else:
				self.flow.append(numbered([toMarkup(NUMBERED_RE.match(l).group(1)) for l in self.takeWhile(NUMBERED_RE.match)]))
		self.flush()


def convertFile(mdPath, outputFolder=None, author=None, force=False):
	"""Write <name>.pdf for one Markdown file and return its path."""
	mdPath = Path(mdPath)
	if mdPath.stat().st_size > MAX_REPORT_BYTES:
		raise ValueError("the report is over %d MB" % (MAX_REPORT_BYTES >> 20))
	folder = Path(outputFolder) if outputFolder else mdPath.parent
	pdfPath = folder / (mdPath.stem + ".pdf")
	if pdfPath.exists() and not force:
		raise ValueError("%s is already there. Add --force to replace it" % pdfPath)
	reader = Reader(mdPath.read_text(encoding="utf-8-sig", errors="replace"), mdPath.resolve().parent, author=author)
	reader.readTitle()
	reader.readBody()
	title = reader.title or mdPath.stem
	footer = "%s  |  %s" % (title, reader.kicker.title()) if reader.title else title
	folder.mkdir(parents=True, exist_ok=True)
	# a failed build never leaves half a PDF or harms the old one
	handle, temp = tempfile.mkstemp(prefix="~", suffix=".tmp", dir=str(folder))
	os.close(handle)
	try:
		build(temp, reader.flow, title, footer, reader.author)
		os.replace(temp, pdfPath)
	finally:
		if os.path.exists(temp):
			os.unlink(temp)
	return pdfPath


def expandPaths(patterns):
	"""File names and wildcards (PowerShell and cmd don't expand * for Python)."""
	paths = []
	for pattern in patterns:
		paths += sorted(glob.glob(pattern)) if glob.has_magic(pattern) and not os.path.isfile(pattern) else [pattern]
	return paths


def main(argv=None):
	parser = argparse.ArgumentParser(prog="md_to_pdf", description="Turn Markdown reports into PDFs.")
	parser.add_argument("files", nargs="+", metavar="report.md", help="Markdown files; wildcards are fine")
	parser.add_argument("--output-folder", help="where the PDFs go (default: next to each .md file)")
	parser.add_argument("--author", help="name for the Written by line and the PDF's author property (default: the username of the person running this)")
	parser.add_argument("--force", action="store_true", help="replace PDFs that are already there")
	args = parser.parse_args(argv)
	paths = expandPaths(args.files)
	if not paths:
		sys.exit("No Markdown files matched.")
	failures = 0
	for path in paths:
		try:
			print("ok", convertFile(path, args.output_folder, args.author, args.force))
		except FileNotFoundError as error:
			crash_log.record("Not found: %s" % path, error)
			print("not found: %s" % path)
			failures += 1
		except PermissionError as error:
			crash_log.record("Can't write the PDF for %s" % path, error)
			print("Can't write %s: close it (it's probably open in a PDF viewer) and run this again." % (error.filename2 or error.filename))
			failures += 1
		except (LayoutError, OSError, ValueError) as error:
			crash_log.record("%s couldn't be built" % path, error)
			print("%s: %s" % (path, str(error)[:400]))
			failures += 1
		except Exception as error:
			crash_log.record("%s couldn't be built" % path, error)
			print("%s: %s" % (path, crash_log.explain(error)))
			failures += 1
	sys.exit(1 if failures else 0)


if __name__ == "__main__":
	sys.exit(crash_log.run("ReportPrep", main))
