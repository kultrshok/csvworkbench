#!/usr/bin/env python3
# test_engine: checks reading, repair, epoch times, merging, filters, charts and exports on made-up data. No network.
"""python tests\\test_engine.py"""

import csv
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import chart_draw
import csv_engine as engine
import md_to_pdf

FOLDER = Path(tempfile.mkdtemp())


def write(name, text, encoding="utf-8"):
	path = FOLDER / name
	path.write_bytes(text.encode(encoding) if isinstance(text, str) else text)
	return path


def read(name, text, encoding="utf-8", **options):
	return engine.readCsv(write(name, text, encoding), **options)


def values(parsed):
	return [row[1] for row in parsed.rows]


def makeTable(*files):
	table = engine.Table()
	for i, text in enumerate(files):
		table.addFile(read("t%d.csv" % i, text))
	view = engine.View(table)
	view.order = [i for i in range(1, len(table.columns))]
	view.rows = table.rows
	view.refresh()
	return table, view


GOOD = "".join("web%02d,10.0.0.%d,%s,open\n" % (i, i, "patched on time") for i in range(1, 9))


class Reading(unittest.TestCase):
	def test_quotes_ticks_and_wrappers(self):
		parsed = read("a.csv", "host,id,note\n'web01',`7`,\"\"\"hi\"\"\"\n\u201cweb02\u201d,=\"0012\",'00456\nit's,a 'b' c,'a' or 'b'\n")
		self.assertEqual(values(parsed), [["web01", "7", "hi"], ["web02", "0012", "00456"], ["it's", "a 'b' c", "'a' or 'b'"]])

	def test_unwrap_can_be_turned_off(self):
		self.assertEqual(values(read("a2.csv", "a,b\n'x',1\n", unwrap=False)), [["'x'", "1"]])

	def test_real_multi_line_cells_survive(self):
		parsed = read("b.csv", 'a,b,c\n1,"two\nlines, here",3\n4,"say ""hi""",6\n')
		self.assertEqual(values(parsed), [["1", "two\nlines, here", "3"], ["4", 'say "hi"', "6"]])
		self.assertEqual(parsed.issues, [])

	def test_stray_quote_only_hurts_its_own_row(self):
		parsed = read("c.csv", 'a,b,c\n1,"oops,3\n4,5,6\n7,8,9\n')
		self.assertEqual(values(parsed), [["1", "oops", "3"], ["4", "5", "6"], ["7", "8", "9"]])
		self.assertIn("Stray quote", parsed.issues[0].text)

	def test_extra_comma_goes_back_where_it_belongs(self):
		parsed = read("d.csv", "host,ip,note,state\n" + GOOD + "web09,10.0.0.9,late, see ticket,open\n")
		self.assertEqual(values(parsed)[-1], ["web09", "10.0.0.9", "late, see ticket", "open"])
		self.assertEqual(parsed.rows[-1][2], "fixed")

	def test_unsure_repairs_are_marked(self):
		parsed = read("e.csv", "a,b\nred,one\nblue,two\ngreen,three\npink,x,four\n")
		self.assertEqual(parsed.rows[-1][2], "check")
		self.assertEqual(",".join(values(parsed)[-1]), "pink,x,four")

	def test_commas_inside_ticks(self):
		parsed = read("f.csv", "name,n\n'Smith, B',1\n'Jones, C',2\nplain,3\nplain,4\nplain,5\n")
		self.assertEqual(values(parsed)[0], ["Smith, B", "1"])

	def test_short_rows_and_trailing_commas(self):
		parsed = read("g.csv", "a,b,c\n1,2,3\n4,5\n6,7,8,,\n")
		self.assertEqual(values(parsed), [["1", "2", "3"], ["4", "5", ""], ["6", "7", "8"]])
		self.assertEqual([r[2] for r in parsed.rows], ["", "check", ""])

	def test_line_break_in_an_unquoted_cell(self):
		rows = "".join("%d,fine note,open\n" % i for i in range(1, 9))
		parsed = read("h.csv", "id,note,state\n" + rows + "9,broken\nnote,open\n10,ok note,open\n")
		self.assertEqual(values(parsed)[8:], [["9", "broken note", "open"], ["10", "ok note", "open"]])

	def test_title_lines_repeat_headers_and_blank_names(self):
		parsed = read("i.csv", "Weekly export\n\nhost,,host\nw1,2,3\nhost,,host\nw2,5,6\n")
		self.assertEqual(parsed.headers, ["host", "Column 2", "host (2)"])
		self.assertEqual(len(parsed.rows), 2)

	def test_encodings_delimiters_and_hidden_characters(self):
		self.assertEqual(values(read("j.csv", "a;b\ncaf\u00e9;1\n", "cp1252")), [["caf\u00e9", "1"]])
		self.assertEqual(values(read("k.csv", "a\tb\nx\ty\n", "utf-16")), [["x", "y"]])
		self.assertEqual(values(read("l.csv", "a,b\nx\u200by\u00a0z,caf\u00c3\u00a9\n")), [["xy z", "caf\u00e9"]])

	def test_a_file_that_does_not_fit_changes_nothing(self):
		table = engine.Table()
		table.addFile(read("a.csv", "Host,IP\nweb1,10.0.0.1\nweb2,10.0.0.2\n"))
		self.assertEqual(table.size()[1:], (2, 6))
		big, held = read("b.csv", "Host,OS\nweb3,Linux\n"), engine.MAX_ROWS
		self.assertEqual(table.size(1, big.headers)[1:], (3, 12))
		engine.MAX_ROWS = 2
		try:
			self.assertEqual(table.size()[0], 1)
			with self.assertRaises(engine.TooBig):
				table.addFile(big)
		finally:
			engine.MAX_ROWS = held
		self.assertEqual((len(table.rows), len(table.columns), len(table.files)), (2, 3, 1))
		# a file taken out gives its room back, columns too
		second = table.addFile(big)[0]
		table.removeFile(second)
		self.assertEqual(table.size()[1:], (2, 6))

	def test_rounded_long_numbers_are_flagged(self):
		parsed = read("r.csv", "Serial,Size\n1.23457E+11,1.5E+3\n4.0E+14,2\n")
		self.assertEqual([(i.level, i.text[:33]) for i in parsed.issues], [("check", "Serial: a spreadsheet rounded 2 long numbers"[:33])])

	def test_limits(self):
		with self.assertRaises(engine.CsvError):
			read("m.csv", "\n\n")
		old, engine.MAX_FILE_BYTES = engine.MAX_FILE_BYTES, 10
		try:
			with self.assertRaises(engine.CsvError):
				read("n.csv", "a,b\n1,2\n3,4\n")
		finally:
			engine.MAX_FILE_BYTES = old


class Epoch(unittest.TestCase):
	def test_units_and_zones(self):
		table, _ = makeTable("event_time,n\n1700000000,1\n1700000001,2\n", "EventTime,n\n1700000000123,3\n")
		self.assertEqual([r.values[1] for r in table.rows], ["2023-11-14 22:13:20.000", "2023-11-14 22:13:21.000", "2023-11-14 22:13:20.123"])
		table.revertEpoch(1)
		self.assertEqual([r.values[1] for r in table.rows], ["1700000000", "1700000001", "1700000000123"])

	def test_lookalikes_are_left_alone(self):
		table, _ = makeTable("phone,account_id,amount\n2125550100,1700000000,1500\n3125550100,1700000001,1600\n")
		self.assertEqual(table.rows[0].values[1:], ["2125550100", "1700000000", "1500"])
		self.assertIsNone(engine.epochParts("9999999999999"))


class Merging(unittest.TestCase):
	def test_common_headers(self):
		table, _ = makeTable("Host Name,IP\nw1,1.1.1.1\n", "host_name,Owner\nw2,ops\n")
		self.assertEqual([c.name for c in table.columns], ["Source file", "Host Name", "IP", "Owner"])
		self.assertEqual([r.values[1:] for r in table.rows], [["w1", "1.1.1.1", ""], ["w2", "", "ops"]])
		self.assertEqual(table.commonColumns(), [1])

	def test_dedupe(self):
		table, _ = makeTable("a,b\nx,1\nX ,1\ny,1\n", "a,b\nx,1\n")
		kept, removed = engine.dedupeRows(table.rows, [1, 2])
		self.assertEqual((len(kept), len(removed)), (2, 2))
		self.assertEqual(len(engine.dedupeRows(table.rows, [1, 2], ignoreCase=False)[1]), 1)
		self.assertEqual(engine.dedupeRows(table.rows, [2], keepLast=True)[0][0].fileId, 2)

	def test_combine_keeps_clashes(self):
		table, _ = makeTable("a,b\n1,\n,2\n3,4\n")
		moved, clashes = table.mergeColumns(2, 1)
		self.assertEqual(([r.values[1:] for r in table.rows], len(moved), clashes), ([["1", ""], ["2", ""], ["3", "4"]], 1, 1))


class Views(unittest.TestCase):
	def test_sort_is_by_kind_with_blanks_last(self):
		_, view = makeTable("n,x\n10,a\n9,b\n,c\n1,d\n")
		view.sortBy(1, False)
		view.refresh()
		self.assertEqual([r.values[1] for r in view.shown], ["1", "9", "10", ""])
		view.sortBy(1, True)
		view.refresh()
		self.assertEqual([r.values[1] for r in view.shown], ["10", "9", "1", ""])

	def test_filters_and_search(self):
		_, view = makeTable("n,x\n10,alpha (a+)+\n9,beta\n2,Alphabet\n")
		for op, value, value2, count in (("contains", "alpha", "", 2), ("contains", "(a+)+", "", 1), ("greater than", "5", "", 0), ("does not equal", "beta", "", 2)):
			view.filters = {}
			view.setFilter(2, op, value, value2)
			view.refresh()
			self.assertEqual(len(view.shown), count, op)
		view.filters = {}
		view.setFilter(1, "between", "9", "2")
		view.query, view.onlyMatches = "ALPHA", True
		view.refresh()
		self.assertEqual(len(view.shown), 1)

	def test_move_columns(self):
		view = engine.View(engine.Table())
		view.order = [1, 2, 3, 4]
		view.moveColumns({1, 2}, 4)
		self.assertEqual(view.order, [3, 4, 1, 2])
		view.moveColumns({2}, 0)
		self.assertEqual(view.order, [2, 3, 4, 1])


class Exports(unittest.TestCase):
	def test_csv_is_defused_and_backed_up(self):
		_, view = makeTable('a,b\n=1+1,-5\n@cmd,"x, y"\n')
		path = FOLDER / "out.csv"
		path.write_text("old")
		engine.exportCsv(path, view)
		with open(path, newline="", encoding="utf-8-sig") as handle:
			self.assertEqual(list(csv.reader(handle)), [["a", "b"], ["'=1+1", "-5"], ["'@cmd", "x, y"]])
		self.assertEqual((FOLDER / "out.csv.bak").read_text(), "old")

	def test_report_reads_back_through_the_builder(self):
		nasty = "[x](javascript:1) <b>|*a* `c` `d` C:\\dir_name &amp;"
		_, view = makeTable('host,note\nweb01,"%s"\n' % nasty)
		data = engine.chartData(view.shown, 1)
		image = chart_draw.drawChart({"kind": "Bar", "title": "T"}, data)
		(FOLDER / "visuals").mkdir(exist_ok=True)
		(FOLDER / "visuals" / "c.png").write_bytes(chart_draw.pngBytes(image))
		text = engine.buildMarkdown("R&D <plan>", "", "sub * title", view, charts=[{"path": "visuals/c.png", "title": "T", "data": data}], chartNumbers=True)
		md = FOLDER / "r.md"
		md.write_text(text, encoding="utf-8")
		row = next(l for l in text.split("\n") if l.startswith("| web01 | &#91;"))
		self.assertEqual(md_to_pdf.splitRow(row)[1].replace("\\*", "*"), nasty.replace("`", "'"))
		warnings = []
		reader = md_to_pdf.Reader(text, FOLDER, warnings.append)
		reader.readTitle()
		reader.readBody()
		self.assertEqual((warnings, reader.kicker, reader.title), ([], "REPORT", "R&D plan"))
		self.assertTrue(md_to_pdf.convertFile(md, force=True).is_file())

	def test_wide_tables_are_refused(self):
		_, view = makeTable(",".join("c%d" % i for i in range(13)) + "\n" + ",".join("1" * 13) + "\n")
		with self.assertRaises(engine.CsvError):
			engine.buildMarkdown("T", view=view)


class Charts(unittest.TestCase):
	def setUp(self):
		rows = "".join("2026-0%d-1%d,web%02d,%d,%s\n" % (i % 3 + 1, i % 9, i % 14, i, "open" if i % 3 else "closed") for i in range(60))
		_, self.view = makeTable("day,host,score,state\n" + rows)

	def test_grouping(self):
		data = engine.chartData(self.view.shown, 2, top=5)
		self.assertEqual(data["categories"][-1], "Other (9)")
		self.assertEqual(sum(data["series"][0][1]), 60)
		months = engine.chartData(self.view.shown, 1, "Sum", 3, bucket="Month")
		self.assertEqual(months["categories"], ["2026-01", "2026-02", "2026-03"])
		self.assertEqual(sum(months["series"][0][1]), sum(range(60)))

	def test_quiet_days_are_not_hidden(self):
		_, view = makeTable("d,x\n2026-01-01,1\n2026-01-04,1\n")
		self.assertEqual(engine.chartData(view.shown, 1)["series"][0][1], [1, 0, 0, 1])

	def test_every_kind_draws(self):
		for kind in chart_draw.KINDS:
			split = None if kind in ("Donut", "Big number") else 4
			data = engine.chartData(self.view.shown, 1 if kind == "Line" else 2, split=split, top=5)
			image = chart_draw.drawChart({"kind": kind, "title": "Test", "subtitle": "s", "note": "n"}, data)
			self.assertEqual(image.size, (1600, 900), kind)

	def test_plain_errors(self):
		with self.assertRaises(engine.CsvError):
			engine.chartData(self.view.shown, 2, "Sum")
		with self.assertRaises(chart_draw.ChartError):
			chart_draw.drawChart({"kind": "Donut", "title": ""}, engine.chartData(self.view.shown, 2, top=12))


if __name__ == "__main__":
	unittest.main(verbosity=1)
