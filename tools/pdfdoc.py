#!/usr/bin/env python3
# pdfdoc: small PDF document kit on reportlab. md_to_pdf.py and other report scripts build their pages from it.
"""Building blocks for report PDFs on US Letter with 2.54 cm (1 in) margins.

Markup in text: **bold**, *italic*, `code`, and \\* for a plain star.
Table widths are in DXA (1/20 point, 1440 to the inch). The text is 9360 DXA (16.5 cm, 6.5 in) wide.
"""

import getpass
import io
import os
import re
from pathlib import Path
from xml.sax.saxutils import escape

from PIL import Image as Picture, ImageOps
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Image, KeepTogether, ListFlowable, ListItem, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle, XPreformatted

FULL_WIDTH = 9360
MAX_IMAGE_BYTES = 50 * 1024 * 1024
MAX_IMAGE_PIXELS = 80_000_000
IMAGE_FORMATS = ("PNG", "JPEG", "GIF", "BMP", "TIFF", "WEBP")

NAVY, TEAL, GRAY = (colors.HexColor(c) for c in ("#1F3A5F", "#2A9D8F", "#6B7280"))
# table stripe, code background, inline code text, table lines
LIGHT, CODEBG, CODECOL, GRID = (colors.HexColor(c) for c in ("#F3F4F6", "#F4F6F8", "#B03A2E", "#D1D5DB"))


# ------------------------------------------------------------ fonts
WINDOWS_FONTS = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
DEJAVU = Path("/usr/share/fonts/truetype/dejavu")
MAC_FONTS = Path("/Library/Fonts")
SANS_FONTS = (
	[WINDOWS_FONTS / n for n in ("arial.ttf", "arialbd.ttf", "ariali.ttf", "arialbi.ttf")],
	[DEJAVU / n for n in ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf", "DejaVuSans-Oblique.ttf", "DejaVuSans-BoldOblique.ttf")],
	[MAC_FONTS / n for n in ("Arial.ttf", "Arial Bold.ttf", "Arial Italic.ttf", "Arial Bold Italic.ttf")],
)
MONO_FONTS = (WINDOWS_FONTS / "consola.ttf", DEJAVU / "DejaVuSansMono.ttf", MAC_FONTS / "Courier New.ttf")


def registerFonts():
	"""TrueType fonts carry arrows and accents. The built-in Helvetica is the fallback."""
	sans, bold, mono = "Helvetica", "Helvetica-Bold", "Courier"
	for paths in SANS_FONTS:
		if all(p.is_file() for p in paths):
			names = ("Doc", "Doc-Bold", "Doc-Italic", "Doc-BoldItalic")
			for name, path in zip(names, paths):
				pdfmetrics.registerFont(TTFont(name, str(path)))
			pdfmetrics.registerFontFamily("Doc", *names)
			sans, bold = "Doc", "Doc-Bold"
			break
	for path in MONO_FONTS:
		if path.is_file():
			pdfmetrics.registerFont(TTFont("DocMono", str(path)))
			mono = "DocMono"
			break
	return sans, bold, mono


SANS, BOLD, MONO = registerFonts()
ASCII_SWAPS = {"\u2192": "->", "\u2265": ">=", "\u2264": "<=", "\u2013": "-", "\u2026": "...", "\u2713": "v"}


def safeText(text):
	"""Swap symbols Helvetica doesn't have, and drop control characters."""
	text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(text))
	if SANS == "Helvetica":
		for symbol, plain in ASCII_SWAPS.items():
			text = text.replace(symbol, plain)
	return text


def md(text):
	"""**bold**, *italic*, `code` -> reportlab markup. The text is escaped first, so its own tags never run."""
	out = escape(safeText(text))
	# park escaped stars (such as \*.example.com) where the bold and italic rules can't see them
	out = out.replace("\\*", "\x00")
	out = re.sub(r"`([^`]+)`", r'<font face="%s" color="#B03A2E">\1</font>' % MONO, out)
	out = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", out)
	out = re.sub(r"(?<![\w*])\*([^*\n]+)\*(?![\w*])", r"<i>\1</i>", out)
	return out.replace("\x00", "*")


# ------------------------------------------------------------ styles
def style(name, size, leading, font=SANS, **more):
	return ParagraphStyle(name, fontName=font, fontSize=size, leading=leading, **more)


S = {
	"body": style("body", 10, 14, spaceAfter=6),
	"small": style("small", 8.5, 11, textColor=GRAY, spaceAfter=6),
	"h1": style("h1", 16, 20, BOLD, keepWithNext=1, textColor=NAVY, spaceBefore=16, spaceAfter=7),
	"h2": style("h2", 13, 17, BOLD, keepWithNext=1, textColor=TEAL, spaceBefore=12, spaceAfter=5),
	"h3": style("h3", 11, 14, BOLD, keepWithNext=1, textColor=NAVY, spaceBefore=9, spaceAfter=4),
	"title": style("title", 26, 31, BOLD, textColor=NAVY, spaceAfter=6),
	"kicker": style("kicker", 11, 14, BOLD, textColor=TEAL),
	"sub": style("sub", 14, 18, textColor=GRAY, spaceAfter=18),
	"headerLine": style("headerLine", 10, 14, textColor=GRAY, spaceAfter=4),
	"caption": style("caption", 8.5, 11, textColor=GRAY, alignment=TA_CENTER, spaceAfter=10),
	"cell": style("cell", 8.5, 11),
	"cellh": style("cellh", 8.5, 11, BOLD, textColor=colors.white),
	"code": style("code", 7.2, 9.2, MONO, textColor=colors.HexColor("#1F2937")),
	"calloutTitle": style("calloutTitle", 10, 14, textColor=NAVY, spaceAfter=3),
	"calloutBody": style("calloutBody", 10, 14),
}


# ------------------------------------------------------------ flowables
def dxa(width):
	"""DXA -> points."""
	return width / 20.0


def para(text, style="body"):
	return Paragraph(md(text), S[style]) if text else Spacer(1, 4)


def h1(text):
	return para(text, "h1")


def h2(text):
	return para(text, "h2")


def h3(text):
	return para(text, "h3")


def pageBreak():
	return PageBreak()


def bullet(text):
	item = ListItem(Paragraph(md(text), S["body"]), leftIndent=14)
	return ListFlowable([item], bulletType="bullet", start="\u2022", leftIndent=14, bulletFontName=SANS, bulletColor=NAVY)


def numbered(items):
	entries = [ListItem(Paragraph(md(t), S["body"]), leftIndent=18) for t in items]
	return ListFlowable(entries, bulletType="1", bulletFormat="%s.", leftIndent=18, bulletFontName=SANS, bulletFontSize=10)


def wrapCode(line, widthChars):
	"""Break a long code line after a comma, at a space or at a pipe, and indent what follows."""
	out = []
	while len(line) > widthChars:
		cut = max(line.rfind(", ", 0, widthChars) + 1, line.rfind(" ", 0, widthChars), line.rfind("|", 0, widthChars))
		if cut <= 20:
			cut = widthChars
		out.append(line[:cut].rstrip())
		line = "        " + line[cut:].lstrip()
	return out + [line]


def code(body, widthChars=104):
	"""Shaded monospace block. // comments are green."""
	marked = []
	for line in body.split("\n"):
		for part in wrapCode(line, max(int(widthChars), 40)):
			part = escape(safeText(part))
			at = part.find("//")
			if at >= 0 and not re.search(r"https?:$", part[:at]):
				part = part[:at] + '<font color="#6A8759">' + part[at:] + "</font>"
			marked.append(part)
	# one table row per 6 lines, so a long block can split across pages
	rows = [[XPreformatted("\n".join(marked[i:i + 6]), S["code"])] for i in range(0, len(marked), 6)]
	block = Table(rows, colWidths=[dxa(FULL_WIDTH)])
	block.setStyle(TableStyle([
		("BACKGROUND", (0, 0), (-1, -1), CODEBG),
		("LINEBEFORE", (0, 0), (0, -1), 2.2, TEAL),
		("LEFTPADDING", (0, 0), (-1, -1), 8),
		("TOPPADDING", (0, 0), (-1, -1), 0),
		("BOTTOMPADDING", (0, 0), (-1, -1), 0),
		("TOPPADDING", (0, 0), (-1, 0), 5),
		("BOTTOMPADDING", (0, -1), (-1, -1), 5),
	]))
	return [block, Spacer(1, 8)]


def table(headers, rows, widths):
	data = [[Paragraph(md(h), S["cellh"]) for h in headers]] + [[Paragraph(md(c), S["cell"]) for c in row] for row in rows]
	# splitInRow lets a row taller than a page carry on over the next one
	grid = Table(data, colWidths=[dxa(w) for w in widths], repeatRows=1, splitInRow=1)
	look = [
		("BACKGROUND", (0, 0), (-1, 0), NAVY),
		("GRID", (0, 0), (-1, -1), 0.4, GRID),
		("VALIGN", (0, 0), (-1, -1), "TOP"),
		("TOPPADDING", (0, 0), (-1, -1), 3.5),
		("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
		("LEFTPADDING", (0, 0), (-1, -1), 5),
		("RIGHTPADDING", (0, 0), (-1, -1), 5),
	]
	look += [("BACKGROUND", (0, i), (-1, i), LIGHT) for i in range(2, len(data), 2)]
	grid.setStyle(TableStyle(look))
	return grid


def cleanPicture(path):
	"""The picture re-saved from pixels, so no EXIF, GPS or author data reaches the PDF. Returns (file, width, height)."""
	if os.path.getsize(path) > MAX_IMAGE_BYTES:
		raise ValueError("picture is over %d MB: %s" % (MAX_IMAGE_BYTES >> 20, os.path.basename(path)))
	with Picture.open(path, formats=IMAGE_FORMATS) as source:
		if source.width * source.height > MAX_IMAGE_PIXELS:
			raise ValueError("picture has too many pixels: %s" % os.path.basename(path))
		isPhoto = source.format == "JPEG"
		turned = ImageOps.exif_transpose(source)
		pixels = turned.convert("RGB" if isPhoto else "RGBA")
	fresh = Picture.new(pixels.mode, pixels.size)
	fresh.paste(pixels)
	out = io.BytesIO()
	if isPhoto:
		fresh.save(out, "JPEG", quality=92)
	else:
		fresh.save(out, "PNG")
	out.seek(0)
	return out, fresh.width, fresh.height


def img(path, widthInches=6.3, caption=None, maxHeightInches=None):
	"""A picture at its own ratio, with a caption. maxHeightInches narrows a tall one to fit."""
	data, width, height = cleanPicture(path)
	if maxHeightInches:
		widthInches = min(widthInches, maxHeightInches * width / height)
	parts = [Spacer(1, 4), Image(data, width=widthInches * inch, height=widthInches * inch * height / width)]
	if caption:
		parts.append(Paragraph(md(caption), S["caption"]))
	return [KeepTogether(parts)]


def callout(title, text, fill="#EAF6F4", bar="#2A9D8F"):
	inner = [Paragraph("<b>%s</b>" % md(title), S["calloutTitle"]), Paragraph(md(text), S["calloutBody"])]
	box = Table([[inner]], colWidths=[dxa(FULL_WIDTH)], splitInRow=1)
	box.setStyle(TableStyle([
		("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(fill)),
		("LINEBEFORE", (0, 0), (0, -1), 4, colors.HexColor(bar)),
		("LEFTPADDING", (0, 0), (-1, -1), 12),
		("RIGHTPADDING", (0, 0), (-1, -1), 12),
		("TOPPADDING", (0, 0), (-1, -1), 8),
		("BOTTOMPADDING", (0, 0), (-1, -1), 8),
	]))
	return box


def rule():
	line = Table([[""]], colWidths=[dxa(FULL_WIDTH)], rowHeights=[2])
	line.setStyle(TableStyle([("LINEABOVE", (0, 0), (-1, 0), 1.2, TEAL)]))
	return line


def writtenBy(author):
	return Paragraph(escape(safeText("Written by %s" % author)), S["headerLine"])


def headerBlock(kicker, title, subtitle, bigGap=False, author=None):
	"""Type label, title, grey subtitle line, who wrote it if given, and a rule."""
	gap = [Spacer(1, 2.2 * inch)] if bigGap else []
	byline = [writtenBy(author)] if author else []
	return gap + [
		Paragraph(escape(safeText(kicker)), S["kicker"]),
		Spacer(1, 4),
		Paragraph(md(title), S["title"]),
		Paragraph(md(subtitle), S["headerLine"]),
	] + byline + [
		rule(),
		Spacer(1, 8),
	]


# ------------------------------------------------------------ writing the file
def currentUsername():
	"""Login name of the person running the tool. Work reports must say who wrote them."""
	try:
		return getpass.getuser()
	except (ImportError, KeyError, OSError):
		return "unknown user"


def build(path, flow, title, footerLabel, author=None):
	"""Write the PDF. The author is the person running the tool unless one is given; dates stay empty."""
	author = author or currentUsername()

	def drawPage(canvas, doc):
		canvas.setAuthor(author)
		canvas.setCreator("")
		canvas.setSubject("")
		canvas.setDateFormatter(lambda *parts: "")
		canvas.saveState()
		canvas.setFont(SANS, 7.5)
		canvas.setFillColor(GRAY)
		canvas.drawCentredString(LETTER[0] / 2, 0.55 * inch, safeText("%s  |  Page %d" % (footerLabel, doc.page)))
		canvas.restoreState()

	doc = SimpleDocTemplate(str(path), pagesize=LETTER, leftMargin=inch, rightMargin=inch, topMargin=inch, bottomMargin=inch, title=title, author=author)
	doc.build(flow, onFirstPage=drawPage, onLaterPages=drawPage)
	return path


# older report scripts import these names
current_username = currentUsername
header_block = headerBlock
page_break = pageBreak
