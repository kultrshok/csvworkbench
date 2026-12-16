#!/usr/bin/env python3
# blend: collapses rows from several files into one row per host, IP address or other chosen field.
# Headers are matched by pattern first, then the values decide. Standard library only.

import csv
import io
import ipaddress
import re
import unicodedata
from collections import Counter
from datetime import datetime, timezone

from csv_engine import DATE_FORMATS, IP_RE, MAX_CELL_CHARS, TIME_HINT_RE, CsvError, Issue, Row, dedupeRows, epochParts, parseDate, safeCell, typeOf, writeSafely

MAX_BLEND_ISSUES = 2000
# the imported rows plus the blended ones
MAX_BLEND_CELLS = 30_000_000

# ------------------------------------------------------------ header patterns
SHORT_WORDS = {
	"addr": "address", "num": "number", "no": "number", "nbr": "number", "#": "number", "desc": "description", "descr": "description",
	"dept": "department", "loc": "location", "sev": "severity", "ver": "version", "mfr": "manufacturer", "mfg": "manufacturer",
	"os": "operating system", "acct": "account", "emp": "employee", "qty": "quantity", "mgr": "manager", "pc": "computer", "svr": "server",
}
THING = r"(?:host|device|computer|machine|server|system|node|asset|workstation|endpoint|net ?bios|client)"
# (kind, how good a linking field it makes, pattern for the whole header once headerWords() has tidied it)
HEADER_KINDS = [(kind, strength, re.compile(pattern)) for kind, strength, pattern in (
	("serial number", 0.2, r"(?:%s )?(?:serial(?: ?number| id)?|s ?n)|service tag" % THING),
	("asset id", 0.2, r"asset ?(?:id|tag|number)"),
	("host name", 0.25, r"%s ?name|host|computer|machine|server|endpoint|(?:%s )?(?:fqdn|fully qualified (?:domain|host) ?name|dns (?:host ?)?name)" % (THING, THING)),
	("employee id", 0.2, r"(?:employee|staff|personnel) ?(?:id|number)"),
	("ticket number", 0.2, r"(?:ticket|incident)(?: ?(?:id|number))?"),
	("mac address", 0.15, r"mac(?: ?address)?|(?:ethernet|physical) address"),
	("email", 0.15, r"(?:user |work |primary )?(?:e ?mail|mail)(?: ?address)?"),
	("user name", 0.1, r"user(?: ?(?:name|id))?|log ?[io]n(?: ?(?:name|id))?|s ?am ?account ?name|account name"),
	("ip address", 0.02, r"(?:%s )?ip(?: ?v4)?(?: ?address)?" % THING),
	("cve", 0.02, r"cve(?: ?(?:id|number))?"),
	("id", 0.0, r"(?:record |unique )?id|guid|uuid"),
	("operating system", 0.0, r"operating system(?: name)?"),
	("severity", 0.0, r"severity(?: (?:level|rating))?"),
	("status", 0.0, r"(?:current |%s )?status|%s state" % (THING, THING)),
	("owner", 0.0, r"(?:%s )?owner(?: name)?" % THING),
	("location", 0.0, r"(?:%s )?(?:location|site)(?: name)?" % THING),
	("department", 0.0, r"department(?: name)?"),
	("manufacturer", 0.0, r"manufacturer|vendor|make"),
	("model", 0.0, r"(?:%s )?model(?: (?:name|number))?" % THING),
	("port", 0.0, r"port(?: number)?"),
	("phone", 0.0, r"(?:tele)?phone(?: number)?"),
	("first seen", 0.0, r"first (?:seen|found|detected|discovered)(?: (?:at|on|date|time))?"),
	("last seen", 0.0, r"last (?:seen|contact|check ?in)(?: (?:at|on|date|time))?"),
	("time stamp", 0.0, r"(?:event |scan |report )?(?:epoch ?)?(?:time ?stamp|date ?time|time)|epoch"),
	("created", 0.0, r"(?:date )?created(?: (?:at|on|date|time))?|creation (?:date|time)"),
	("updated", 0.0, r"(?:date |last )?(?:updated|modified)(?: (?:at|on|date|time))?|last update"),
)]
# fields that name the same thing, most trusted first: a row without the chosen one can be placed by another
FAMILIES = (("serial number", "asset id", "mac address", "host name", "ip address"), ("employee id", "email", "user name"))
# best field for telling which row is newest
TIME_KINDS = ("last seen", "time stamp", "updated", "created", "first seen")


def headerWords(name):
	"""HostName, host_name and HOST-NAME become "host name"; Serial No. becomes "serial number"."""
	text = unicodedata.normalize("NFKC", name)
	text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", text.replace("IPv", "Ipv")).casefold()
	return " ".join(SHORT_WORDS.get(w, w) for w in re.findall(r"#|[^\W_]+", text))


def headerKind(name):
	"""(kind, strength): the kind of field a header names, or its own tidied words when no pattern fits."""
	words = re.sub(r"(?<=\w) (?:ms|millis|milliseconds|seconds|epoch|utc)$", "", headerWords(name))
	for kind, strength, pattern in HEADER_KINDS:
		if pattern.fullmatch(words):
			return kind, strength
	return words or name, 0.0


def kindLabel(kind):
	return {"ip address": "IP address", "mac address": "MAC address", "cve": "CVE", "id": "ID", "asset id": "Asset ID", "employee id": "Employee ID"}.get(kind, kind[:1].upper() + kind[1:])


# ------------------------------------------------------------ values
MAC_RE = re.compile(r"(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}|(?:[0-9a-f]{4}\.){2}[0-9a-f]{4}")
IP_PART_RE = re.compile(r"(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?::\d{1,5}|/\d{1,2})?")
DOMAIN_NAME_RE = re.compile(r"[a-z0-9_-]*[a-z][a-z0-9_-]*(?:\.[a-z0-9_-]+)+")
# these mean "nothing here"; taken as real values they would pull unrelated rows together
NO_VALUE = {
	"", "-", "--", "?", ".", "n/a", "#n/a", "na", "none", "null", "nil", "(blank)", "unknown", "undefined", "not available", "tbd", "0",
	"localhost", "localhost.localdomain", "000000000000", "ffffffffffff", "default string", "to be filled by o.e.m.", "system serial number", "not specified",
}


def linkKey(text):
	"""Links match whatever the capitals and spacing, and however a MAC address is punctuated."""
	text = " ".join(text.split()).casefold()
	if len(text) in (14, 17) and MAC_RE.fullmatch(text):
		text = re.sub(r"[:.-]", "", text)
	return "" if text in NO_VALUE else text


def hostKey(text):
	"""CORP\\WEB01$ and web01. become web01. An IP address in a host column isn't a name."""
	text = linkKey(text).rsplit("\\", 1)[-1].rstrip("$.")
	return "" if text in NO_VALUE or IP_PART_RE.fullmatch(text) else text


def ipKey(text):
	"""010.001.002.003, 10.1.2.3:443 and 10.1.2.3/24 become 10.1.2.3. Anything that can't identify a machine is blank."""
	text = text.strip().casefold()
	match = IP_PART_RE.fullmatch(text)
	if match:
		parts = [int(p) for p in match.groups()]
		if max(parts) > 255 or parts[0] in (0, 127) or parts[:2] == [169, 254] or parts == [255] * 4:
			return ""
		return "%d.%d.%d.%d" % tuple(parts)
	if ":" not in text:
		return ""
	try:
		address = ipaddress.IPv6Address(text.strip("[]").split("%")[0])
	except ValueError:
		return ""
	return "" if address.is_loopback or address.is_link_local or address.is_unspecified else str(address)


def idList(kind, text):
	"""The ids in one cell. A cell often lists several IP or MAC addresses."""
	parts = re.split(r"[;,|\s]+", text) if kind in ("ip address", "mac address") else (text,)
	clean = {"host name": hostKey, "ip address": ipKey}.get(kind, linkKey)
	return tuple(k for k in map(clean, parts) if k)


def tidyId(kind, text):
	"""Padded addresses are written plainly; everything else stays as it was."""
	return ipKey(text) or text if kind == "ip address" and IP_RE.match(text.strip()) else text


def sameValue(kind, a, b):
	if kind in ("ip address", "mac address"):
		return set(idList(kind, a)) == set(idList(kind, b)) and bool(idList(kind, a))
	return " ".join(a.split()).casefold() == " ".join(b.split()).casefold()


def roughKey(text):
	"""For comparing columns: a full host name counts as its short one."""
	text = linkKey(text)
	if "." in text:
		if IP_PART_RE.fullmatch(text):
			return ipKey(text)
		if DOMAIN_NAME_RE.fullmatch(text):
			return text.split(".", 1)[0]
	return text


class Profile:
	"""The distinct values of one column in one file, what type they are, and how close they are to one per row."""

	def __init__(self, rows, column):
		counts = Counter(r.values[column] for r in rows)
		filled = len(rows) - counts.pop("", 0)
		self.keys = {roughKey(v) for v in counts} - {""}
		self.unique = len(self.keys) / filled if filled else 0.0
		sample = list(counts)[:200]
		types = Counter(typeOf(v) for v in sample)
		self.type = types.most_common(1)[0][0] if types else "blank"
		self.usable = len(self.keys) >= 2 and self.type != "date"
		# 1, 2, 3... turns up in every file and proves nothing
		self.isCounter = self.type == "number" and max(map(len, self.keys), default=0) < 6
		# what the values look like, for headers that say nothing
		tests = (("ip address", ipKey), ("mac address", lambda v: MAC_RE.fullmatch(v.strip().casefold())), ("host name", lambda v: DOMAIN_NAME_RE.fullmatch(v.strip().casefold())))
		self.looks = next((kind for kind, test in tests if sample and sum(1 for v in sample if test(v)) > len(sample) / 2), None)


class Times:
	"""Reads row times as seconds since 1970. Dates with no zone count as UTC, like converted epoch times."""

	def __init__(self):
		self.pattern = None
		self.seen = {}

	def read(self, row, column):
		if column is None:
			return 0.0
		text = row.raw[column] if row.raw and column in row.raw else row.values[column]
		if text not in self.seen:
			self.seen[text] = self.parse(text.strip())
		return self.seen[text]

	def tidy(self, row, column):
		"""(the time in one standard layout, its epoch text so it follows the UTC or local choice). Left alone if unreadable."""
		text, seconds = row.values[column], self.read(row, column)
		if not seconds:
			return text, ""
		if ":" not in text and not text.strip().isdigit():
			return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%d"), ""
		epoch = str(int(seconds))
		return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%d %H:%M:%S"), epoch if epochParts(epoch) else ""

	def parse(self, text):
		parts = epochParts(text)
		if parts:
			return parts[1] + parts[2] / 1e6
		moment = None
		try:
			# the layout that worked last time, which saves trying them all on every row
			moment = datetime.fromisoformat(text) if text[:4].isdigit() else datetime.strptime(text, self.pattern) if self.pattern else None
		except ValueError:
			pass
		if moment is None:
			moment = parseDate(text)
			if moment is None:
				return 0.0
			if not text[:4].isdigit():
				self.pattern = next((p for p in DATE_FORMATS if not p.startswith("%d/") and fits(text, p)), None)
		return (moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)).timestamp()


def fits(text, pattern):
	try:
		return bool(datetime.strptime(text, pattern))
	except ValueError:
		return False


# ------------------------------------------------------------ working out what links the files
class Linker:
	def __init__(self, table, rows, columns):
		self.table = table
		self.groups = {}
		for row in rows:
			# rows that are already a blend are left out
			if row.files is None and row.fileId in table.files:
				self.groups.setdefault(row.fileId, []).append(row)
		self.files = list(self.groups)
		self.columns = {f: [c for c in columns if not table.columns[c].builtIn and f in table.columns[c].files] for f in self.files}
		self.profiles = {f: {c: Profile(self.groups[f], c) for c in self.columns[f]} for f in self.files}
		self.kinds = {c: headerKind(table.columns[c].name) for f in self.files for c in self.columns[f]}
		self.scores, self.idLists = {}, {}
		self.times = {f: self.timeColumn(f) for f in self.files}
		self.options = self.findOptions()

	def timeColumn(self, f):
		"""The column that says how fresh a row is, or None."""
		found = []
		for c in self.columns[f]:
			if self.profiles[f][c].type == "date" or self.table.columns[c].epoch:
				kind = self.kinds[c][0]
				rank = TIME_KINDS.index(kind) if kind in TIME_KINDS else 5 if TIME_HINT_RE.search(self.table.columns[c].name) else 6
				found.append((rank, c))
		return min(found)[1] if found else None

	def score(self, fileA, a, fileB, b):
		"""0 to about 1.4: how well two columns link. Under 0.15 means only the headers agree."""
		spot = (fileA, a, fileB, b)
		if spot not in self.scores:
			self.scores[spot] = self.scores[(fileB, b, fileA, a)] = self.compare(*spot)
		return self.scores[spot]

	def compare(self, fileA, a, fileB, b):
		pa, pb = self.profiles[fileA][a], self.profiles[fileB][b]
		sameHeader = a == b or self.kinds[a][0] == self.kinds[b][0]
		strength = min(self.kinds[a][1], self.kinds[b][1])
		if not pa.usable or not pb.usable or (pa.type != pb.type and not sameHeader):
			return 0.0
		shared = len(pa.keys & pb.keys)
		if not shared:
			return 0.05 + strength / 4 if sameHeader and strength else 0.0
		# two shared values prove little, and neither does a field that repeats in both files unless its header says it's an id
		unique = max(pa.unique, pb.unique, 0.8 if sameHeader and strength else 0)
		score = shared / min(len(pa.keys), len(pb.keys)) * unique * (0.7 + 0.3 * min(shared / 5, 1))
		if (pa.isCounter or pb.isCounter) and not strength:
			score *= 0.6 if sameHeader else 0.3
		return score + (0.15 if sameHeader else 0) + strength

	def helpers(self, f, kind):
		"""Other columns in a file that can place a row when it has no `kind`: [(kind, column)], most trusted first."""
		family = next((g for g in FAMILIES if kind in g), ())
		return [(k, c) for k in family if k != kind for c in self.columns[f] if self.kinds[c][0] == k]

	def suggest(self, fileId, column):
		"""The best partner in every other file for one field: ({file id: column or None}, average score)."""
		picks, scores, kind = {fileId: column}, [], self.kinds[column][0]
		mine = self.helpers(fileId, kind)
		for other in self.files:
			if other == fileId:
				continue
			score, best = max(((self.score(fileId, column, other, c), c) for c in self.columns[other]), default=(0.0, None))
			sameHeader = best is not None and self.kinds[best][0] == kind
			picks[other] = best if score >= 0.4 or (score and sameHeader) else None
			# no host name here, but an IP address that the first file can turn into one
			if picks[other] is None:
				score = max([score] + [min(self.score(fileId, a, other, b), 1.1) for k, a in mine for j, b in self.helpers(other, kind) if j == k])
			scores.append(score)
		return picks, sum(scores) / max(len(scores), 1)

	def findOptions(self):
		"""[(label, {file id: column or None}, score)]: the fields the files can be collapsed to, best first."""
		found = {}
		for f in self.files:
			for c in self.columns[f]:
				kind, strength = self.kinds[c]
				if self.profiles[f][c].usable:
					picks, score = self.suggest(f, c)
					label = kindLabel(kind) if strength else self.table.columns[c].name
					if label not in found or score > found[label][2]:
						found[label] = (label, picks, score)
		ranked, seen = [], set()
		for option in sorted(found.values(), key=lambda o: -o[2]):
			# the same link seen from another file isn't another choice
			link = frozenset(option[1].items())
			if link not in seen:
				ranked.append(option)
				seen.add(link)
		if ranked:
			# host name, IP address and serial often all work: then the steadier one goes first
			close = [o for o in ranked if o[2] >= ranked[0][2] - 0.25 and self.familyOf(o) and self.familyOf(o) == self.familyOf(ranked[0])]
			if close:
				best = max(close, key=lambda o: (self.strengthOf(o), o[2]))
				ranked.remove(best)
				ranked.insert(0, best)
		return ranked

	def strengthOf(self, option):
		return max(self.kinds[c][1] for c in option[1].values() if c is not None)

	def familyOf(self, option):
		kinds = {self.kinds[c][0] for c in option[1].values() if c is not None}
		return next((g for g in FAMILIES if kinds.intersection(g)), ())

	def isSure(self):
		"""False when the person has to be asked what links the files."""
		if not self.options:
			return False
		_, picks, score = self.options[0]
		family = self.familyOf(self.options[0])
		lead = score - max((o[2] for o in self.options[1:] if not family or self.familyOf(o) != family), default=0)
		linked = [(f, c) for f, c in picks.items() if c is not None]
		if score < 0.5 or lead < 0.05:
			return False
		f, c = linked[0]
		return all(self.kinds[d][1] or not self.profiles[g][d].isCounter for g, d in linked) and all(self.score(f, c, g, d) >= 0.4 or (self.kinds[c][1] and self.kinds[c][0] == self.kinds[d][0]) for g, d in linked[1:])

	def ids(self, f, column, kind):
		"""The ids in one column, row by row."""
		spot = (f, column, kind)
		if spot not in self.idLists:
			texts = [r.values[column] for r in self.groups[f]]
			made = {t: idList(kind, t) for t in set(texts)}
			self.idLists[spot] = [made[t] for t in texts]
		return self.idLists[spot]

	def linkKind(self, links):
		"""What kind of thing the chosen fields hold, from their headers or else from their values."""
		known = Counter(self.kinds[c][0] for c in links.values() if c is not None and self.kinds[c][1])
		if known:
			return "host name" if "host name" in known else known.most_common(1)[0][0]
		looks = Counter(self.profiles[f][c].looks for f, c in links.items() if c is not None and self.profiles[f][c].looks)
		if looks:
			return looks.most_common(1)[0][0]
		return next(self.kinds[c][0] for c in links.values() if c is not None)

	def resolve(self, links, useHelpers=True):
		"""Work out which record each row belongs to.

		links: {file id: column, or None when the file has no such field}.
		Returns ({file id: [key or None]}, {file id: [kind of id that placed the row]}, {"helped", "unclear"})."""
		kind = self.linkKind(links)
		keys = {f: [ids[0] if ids else "" for ids in self.ids(f, c, kind)] if c is not None else [""] * len(self.groups[f]) for f, c in links.items()}
		how = {f: [kind if k else "" for k in mine] for f, mine in keys.items()}
		counts = {"helped": 0, "unclear": 0}
		# web01 and web01.corp.example are one host, unless web01 exists in two domains
		full = {}
		hosts = [self.ids(f, c, "host name") for f in links for c in self.columns[f] if c == links[f] and kind == "host name" or c != links[f] and self.kinds[c][0] == "host name"]
		for k in {k for listed in hosts for ids in listed for k in ids}:
			if "." in k:
				full.setdefault(k.split(".", 1)[0], set()).add(k)
		short = {k: s for s, names in full.items() if len(names) == 1 for k in names}
		if kind == "host name":
			twice = {s for s, names in full.items() if len(names) > 1}
			for f in keys:
				counts["unclear"] += sum(1 for k in keys[f] if k in twice)
				keys[f] = [short.get(k, k) for k in keys[f]]
		if useHelpers:
			self.useHelpers(links, keys, how, kind, counts, short)
		return {f: [k or None for k in mine] for f, mine in keys.items()}, how, counts

	def useHelpers(self, links, keys, how, kind, counts, short):
		"""Place rows that have no key by another id, as long as that id points at one record only."""
		values = {}
		for f in links:
			values[f] = []
			for k, c in self.helpers(f, kind):
				if c != links[f]:
					listed = self.ids(f, c, k)
					values[f].append((k, [tuple(short.get(one, one) for one in ids) for ids in listed] if k == "host name" else listed))
			if kind == "host name" and links[f] is not None:
				# an IP address written where the host name goes still says which host it is
				values[f].append(("ip address", self.ids(f, links[f], "ip address")))
		owner = {}
		for f, mine in values.items():
			for k, listed in mine:
				for key, ids in zip(keys[f], listed):
					if key:
						for one in ids:
							if owner.setdefault((k, one), key) != key:
								owner[(k, one)] = ""
		for f, mine in values.items():
			for i, key in enumerate(keys[f]):
				if key:
					continue
				ids = [(k, one) for k, listed in mine for one in listed[i]]
				found = next((d for d in ids if owner.get(d)), None)
				if found:
					counts["helped"] += 1
					keys[f][i], how[f][i] = owner[found], found[0]
				else:
					# rows that share an id nobody can name still belong together
					found = next((d for d in ids if d not in owner), None)
					if found:
						keys[f][i], how[f][i] = found, found[0]

	def shared(self, links):
		"""Columns that several files fill: [{target, members, mode, isTime}]. mode is "one" column or "each" file's beside it."""
		byKind = {}
		for f in links:
			for c in self.columns[f]:
				if c not in links.values():
					byKind.setdefault(self.kinds[c][0], {}).setdefault(c, set()).add(f)
		out = []
		for kind, members in byKind.items():
			owners = [f for files in members.values() for f in files]
			types = {self.profiles[f][c].type for c, files in members.items() for f in files} - {"blank"}
			# never two columns of one file, and never different types of data
			together = len(members) > 1 and len(owners) == len(set(owners)) and len(types) < 2
			for group in [list(members)] if together else [[c] for c in members]:
				if len(set().union(*(members[c] for c in group))) > 1:
					isTime = kind in TIME_KINDS or any(self.profiles[f][c].type == "date" for c in group for f in members[c])
					out.append({"target": group[0], "members": group, "mode": "each" if kind == "status" or isTime else "one", "isTime": isTime})
		return out


# ------------------------------------------------------------ blending
class Blend:
	"""The result: rows and columns for the new CSV, and what it takes to check them."""

	def __init__(self):
		self.rows, self.order, self.issues, self.stats = [], [], [], {}
		# (record name, column name, kept value, file it came from, other value, file that one came from)
		self.differences = []
		# [file name, rows in, rows matched with another file, rows only here, rows with nothing to match on]
		self.files = []


def blendRows(linker, links, times, matchedBy, keep="newest", shared=(), useHelpers=True):
	"""Collapse the files to one row per record. The imported rows aren't changed.

	links, times: {file id: column or None}. matchedBy: column that says how each row was matched.
	keep: "newest", "all", or the id of the file that wins.
	shared: entries from Linker.shared(); one with mode "each" also needs "columns": {file id: column for that file's own value}."""
	table, out = linker.table, Blend()
	files = [f for f in linker.files if f in links]
	if len(files) < 2 or all(links[f] is None for f in files):
		raise CsvError("Pick the linking field first.")
	width = len(table.columns)
	rowsIn = sum(len(linker.groups[f]) for f in files)
	keyColumn = next(links[f] for f in files if links[f] is not None)
	keys, how, stats = linker.resolve(links, useHelpers)
	into = {c: s["target"] for s in shared for c in s["members"]}
	own = {s["target"]: s["columns"] for s in shared if s["mode"] == "each"}
	timeTargets = {s["target"] for s in shared if s["isTime"]}
	names = {f: table.files[f]["name"] for f in files}
	# for each file: (column in the new CSV, column the value comes from)
	plan = {f: [(keyColumn if c == links[f] else into.get(c, c), c) for c in linker.columns[f]] for f in files}
	kindOf = {t: linker.kinds[c][0] for f in files for t, c in plan[f]}
	clock = Times()
	records, loose = {}, 0
	for rank, f in enumerate(files):
		for key, kind, row in zip(keys[f], how[f], linker.groups[f]):
			if key is None:
				loose += 1
				key = loose
			records.setdefault(key, []).append((f != keep, -clock.read(row, times.get(f)), rank, row, kind))
	if (len(table.rows) + len(records)) * width > MAX_BLEND_CELLS:
		raise CsvError("That's too much data to blend at once. Filter some rows out, or leave out files you don't need.")
	if sum(len(found) for found in records.values()) != rowsIn:
		raise CsvError("The blend lost track of some rows, so nothing was changed.")

	tally = {f: [names[f], len(linker.groups[f]), 0, 0, 0] for f in files}
	for found in records.values():
		if len(found) > 1:
			found.sort(key=lambda r: r[:3])
		values, raw, lead, origin, keyTexts, clashes = [""] * width, {}, {}, {}, [], {}
		flag = ""
		for _, age, _, row, _ in found:
			f = row.fileId
			if row.flag == "check":
				flag = "check"
			for target, source in plan[f]:
				value = row.values[source]
				if not value:
					continue
				value = tidyId(kindOf[target], value)
				if target == keyColumn:
					keyTexts.append(value)
				isFirst = (target, f) not in lead
				first = lead.setdefault((target, f), age)
				spots = [] if values[target] else [target]
				if isFirst and target in own:
					spots.append(own[target][f])
				for spot in spots:
					values[spot] = value
					origin[spot] = f
					if row.raw and source in row.raw:
						raw[spot] = row.raw[source]
					elif target in timeTargets:
						# one layout for every file's times, or sorting them means nothing
						values[spot], epoch = clock.tidy(row, source)
						if epoch:
							raw[spot] = epoch
				if values[target] == value or target == keyColumn or target in timeTargets or target in spots:
					continue
				if keep == "all":
					if not any(sameValue(kindOf[target], value, v) for v in values[target].split("; ")):
						values[target] = (values[target] + "; " + value)[:MAX_CELL_CHARS]
						raw.pop(target, None)
				# an older row of the same file is just out of date
				elif (isFirst or first == age) and not sameValue(kindOf[target], value, values[target]):
					clashes[(target, value, f)] = None
		if keyTexts:
			# web01.corp.example says more than web01, and a name says more than an address
			values[keyColumn] = max(keyTexts, key=lambda n: (not IP_RE.match(n), len(n)))
			raw.pop(keyColumn, None)
		used = {r[3].fileId for r in found}
		kinds = list(dict.fromkeys(kindLabel(r[4]) for r in sorted(found, key=lambda r: r[2]) if r[4]))
		values[0] = " + ".join(dict.fromkeys(names[f] for f in files if f in used))
		values[matchedBy] = "Nothing to match on" if not found[0][4] else " and ".join(kinds) if len(used) > 1 else "Only in one file"
		spot = 4 if not found[0][4] else 2 if len(used) > 1 else 3
		for r in found:
			tally[r[3].fileId][spot] += 1
		# a difference the side-by-side columns already show isn't worth an orange row
		loud = [d for d in clashes if d[0] not in own]
		row = Row(values, found[0][3].fileId, found[0][3].line, "check" if loud else flag)
		row.raw, row.files = raw or None, tuple(f for f in files if f in used)
		out.rows.append(row)
		name = values[keyColumn] or "(blank)"
		for target, value, f in clashes:
			out.differences.append((name, table.columns[target].name, values[target], names[origin[target]], value, names[f]))
		for target, value, f in loud:
			if len(out.issues) < MAX_BLEND_ISSUES:
				issue = Issue("", 0, "check", "%s: %s differs" % (name[:80], table.columns[target].name), "Kept: %s (%s)" % (values[target], names[origin[target]]), "Also found: %s (%s)" % (value, names[f]))
				issue.row = row
				out.issues.append(issue)

	out.order = [keyColumn]
	for target in dict.fromkeys(t for f in files for t, _ in plan[f]):
		if target != keyColumn:
			out.order.append(target)
			out.order += [own[target][f] for f in files if f in own.get(target, ())]
	# the last two columns say how each row was matched and which files it was found in
	out.order += [matchedBy, 0]
	before = len(out.rows)
	out.rows, _ = dedupeRows(out.rows, out.order)
	flagged = sum(1 for r in out.rows if r.flag == "check")
	out.files = [tally[f] for f in files]
	out.stats = dict(stats, rowsIn=rowsIn, rowsOut=len(out.rows), duplicates=before - len(out.rows), matched=sum(1 for r in out.rows if len(r.files) > 1), flagged=flagged)
	return out


def saveDifferences(path, differences):
	out = io.StringIO(newline="")
	writer = csv.writer(out, lineterminator="\r\n")
	writer.writerow(["Record", "Column", "Kept", "Kept from", "Other value", "Other value from"])
	writer.writerows([safeCell(c) for c in d] for d in differences)
	writeSafely(path, out.getvalue().encode("utf-8-sig", errors="replace"))
