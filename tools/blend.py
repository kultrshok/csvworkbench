#!/usr/bin/env python3
# blend: collapses rows from several files into one row per host, IP address or other chosen field.
# Headers are matched by pattern first, then the values decide. Standard library only.

import csv
import functools
import io
import ipaddress
import re
import unicodedata
from collections import Counter
from datetime import datetime, timezone

from csv_engine import CsvError, DATE_FORMATS, dedupeRows, epochParts, headerKey, IP_RE, Issue, MAX_CELL_CHARS, parseDate, Row, safeCell, sizeShare, TIME_HINT_RE, typeOf, writeSafely

MAX_BLEND_ISSUES = 2000
# leaves room in each batch for a file that grew since
BATCH_SHARE = 0.75
# the imported rows plus the blended ones
MAX_BLEND_CELLS = 30_000_000
TOO_BIG = "That's too much data to blend at once. Nothing was changed. Filter some rows out, or blend half the files, save the result, and blend the saved files together."

# ------------------------------------------------------------ header patterns
SHORT_WORDS = {
	"addr": "address", "num": "number", "no": "number", "nbr": "number", "#": "number", "desc": "description", "descr": "description",
	"dept": "department", "loc": "location", "sev": "severity", "ver": "version", "mfr": "manufacturer", "mfg": "manufacturer",
	"os": "operating system", "acct": "account", "emp": "employee", "qty": "quantity", "mgr": "manager", "pc": "computer", "svr": "server",
}
THING = r"(?:host|device|computer|machine|server|system|node|asset|workstation|endpoint|net ?bios|client|vm|virtual machine)"
HASH = r"(?:file |process |image )?%s(?: ?(?:hash|sum|checksum|digest|value))?"
WHEN = r"(?: (?:at|on|date|time))?"
# (kind, how good a linking field it makes, pattern for the whole header once headerWords() has tidied it)
HEADER_KINDS = [(kind, strength, re.compile(pattern.replace("THING", THING))) for kind, strength, pattern in (
	("serial number", 0.2, r"(?:(?:THING|bios|chassis|hardware) )?(?:serial(?: ?number| id)?|s ?n)|service tag"),
	("asset id", 0.2, r"asset ?(?:id|tag|number)"),
	("host name", 0.25, r"THING ?names?|hosts?|computer|machine|server|endpoint|(?:short|full|long) host ?name|(?:THING )?(?:fqdn|fully qualified (?:domain|host) ?name|dns (?:host ?)?name)"),
	("device id", 0.2, r"(?:THING|agent|sensor|bios|hardware) ?(?:id|guid|uuid|unique id|identifier)"),
	("employee id", 0.2, r"(?:employee|staff|personnel) ?(?:id|number)"),
	("ticket number", 0.2, r"(?:ticket|incident)(?: ?(?:id|number))?"),
	("mac address", 0.15, r"(?:(?:THING|primary|wi ?fi|wireless|wired|lan|ethernet|nic) )?mac(?: ?(?:address(?:es)?|id))?|(?:ethernet|physical|hardware|nic) address(?:es)?"),
	("email", 0.15, r"(?:user |work |primary )?(?:e ?mail|mail)(?: ?address)?|user principal name|upn"),
	("sid", 0.15, r"(?:user |account |object |security )?sid|security (?:id|identifier)"),
	("user name", 0.1, r"user(?: ?(?:name|id))?|log ?[io]n(?: ?(?:name|id))?|s ?am ?account ?name|account name"),
	("ip address", 0.02, r"(?:(?:THING|primary|internal|private|local|lan|current|last|last known) )?ips?(?: ?v ?[46])?(?: ?address(?:es)?)?"),
	("sha-256", 0.1, HASH % "sha ?(?:2 )?256"),
	("sha-1", 0.1, HASH % "sha ?1"),
	("sha-512", 0.1, HASH % "sha ?(?:2 )?512"),
	("md5", 0.1, HASH % "md ?5"),
	("cve", 0.02, r"cves?(?: ?(?:id|number))?"),
	("application", 0.0, r"(?:installed |display )?(?:application|app|software|program|product|package)s?(?: ?(?:name|title))?"),
	("application version", 0.0, r"(?:application|app|software|program|product|package) version"),
	("finding", 0.0, r"(?:vulnerability|finding|plugin)(?: ?(?:name|id|title))?"),
	("patch", 0.0, r"(?:hot ?fix|patch|kb)(?: ?(?:name|id|number|article))?"),
	("service", 0.0, r"service(?: name)?"),
	("port", 0.0, r"(?:(?:open|tcp|udp|service|listening) )?ports?(?: ?number)?"),
	("guid", 0.05, r"guid|uuid"),
	("id", 0.0, r"(?:record |unique )?id"),
	("operating system", 0.0, r"(?:THING )?operating system(?: (?:name|platform|type))?"),
	("operating system version", 0.0, r"(?:THING )?operating system (?:version|build|release)"),
	("domain", 0.0, r"(?:ad |windows |dns )?domain(?: name)?"),
	("severity", 0.0, r"severity(?: (?:level|rating))?"),
	("status", 0.0, r"(?:(?:current|THING) )?status|THING state"),
	("owner", 0.0, r"(?:THING )?owner(?: name)?"),
	("location", 0.0, r"(?:THING )?(?:location|site)(?: name)?"),
	("department", 0.0, r"department(?: name)?"),
	("manufacturer", 0.0, r"(?:THING )?(?:manufacturer|vendor|make)"),
	("model", 0.0, r"(?:THING )?model(?: (?:name|number))?"),
	("phone", 0.0, r"(?:tele)?phone(?: number)?"),
	("first seen", 0.0, r"first (?:seen|found|detected|discovered)" + WHEN),
	("last seen", 0.0, r"last (?:seen|contact|check ?in)" + WHEN),
	("time stamp", 0.0, r"(?:event |scan |report )?(?:epoch ?)?(?:time ?stamp|date ?time|time)|epoch"),
	("created", 0.0, r"(?:date )?created" + WHEN + r"|creation (?:date|time)"),
	("updated", 0.0, r"(?:date |last )?(?:updated|modified)" + WHEN + r"|last update"),
)]
STRENGTHS = {kind: strength for kind, strength, _ in HEADER_KINDS}
HASH_KINDS = ("sha-256", "sha-1", "sha-512", "md5")
# fields that name the same thing, most trusted first: a row without the chosen one can be placed by another
FAMILIES = (("serial number", "device id", "asset id", "mac address", "host name", "ip address"), ("employee id", "sid", "email", "user name"))
# one machine has many of these, so they never link machines and can each have a row
DETAIL_KINDS = ("application", "cve", "finding", "patch", "port", "service") + HASH_KINDS
# kinds where a second value is more data, not a disagreement
EVERY_KINDS = DETAIL_KINDS + ("ip address", "mac address")
# two different ones of these mean two machines, until something says otherwise
ONE_MACHINE_KINDS = ("serial number", "device id", "asset id", "mac address")
SHARED_ID = "shared"
ONE_FILE = "Only in one file"
# why a row was left on its own
NOT_PLACED = {"": "Nothing to match on", SHARED_ID: "Unclear: several records share its id"}
# best field for telling which row is newest
TIME_KINDS = ("last seen", "time stamp", "updated", "created", "first seen")


def headerWords(name):
	"""HostName, host_name and HOST-NAME become "host name"; Serial No. becomes "serial number"."""
	text = unicodedata.normalize("NFKC", name)
	text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", re.sub(r"(?<=[A-Z]{2})s(?![a-z])", "", text.replace("IPv", "Ipv"))).casefold()
	return " ".join(SHORT_WORDS.get(w, w) for w in re.findall(r"#|[^\W_]+", text))


def headerKind(name):
	"""(kind, strength): the kind of field a header names, or its own tidied words when no pattern fits."""
	words = re.sub(r"(?<=\w) (?:ms|millis|milliseconds|seconds|epoch|utc)$", "", headerWords(name))
	for kind, strength, pattern in HEADER_KINDS:
		if pattern.fullmatch(words):
			return kind, strength
	return words or name, 0.0


def kindLabel(kind):
	text = re.sub(r"\b(?:ip|mac|cve|id|sid|guid|sha|md5)\b", lambda m: m.group().upper(), kind)
	return text[:1].upper() + text[1:]


# ------------------------------------------------------------ values
# 00:1a:2b:3c:4d:5e, 00-1a-..., 00 1a ..., 001a.2b3c.4d5e, 001a-2b3c-4d5e and 001a2b-3c4d5e
MAC_RE = re.compile(r"[0-9a-f]{2}([:. -])(?:[0-9a-f]{2}\1){4}[0-9a-f]{2}|[0-9a-f]{4}([.:-])[0-9a-f]{4}\2[0-9a-f]{4}|[0-9a-f]{6}[:-][0-9a-f]{6}")
GUID_RE = re.compile(r"\{?[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\}?")
# a long number that a spreadsheet rounded: many different ids end up looking the same
ROUNDED_RE = re.compile(r"\d(?:\.\d+)?e\+\d{1,3}", re.I)
OS_RE = re.compile(r"(?:microsoft )?windows(?: server)? (?:\d|xp|vista|nt)|.*\b(?:ubuntu|debian|red ?hat|rhel|centos|fedora|suse|sles|alma ?linux|rocky linux|oracle linux|amazon linux|linux|mac ?os|os x|esxi|aix|solaris|freebsd|android|ios|ios-xe|nx-os|junos|pan-os|fortios|chrome ?os)\b")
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
	if len(text) in (13, 14, 17) and MAC_RE.fullmatch(text):
		text = re.sub(r"[:. -]", "", text)
	elif len(text) in (36, 38) and GUID_RE.fullmatch(text):
		text = text.strip("{}")
	elif text.startswith(("sha", "md5")):
		text = re.sub(r"^(?:sha-?\d+|md5)[:=]\s*(?=[0-9a-f]{32})", "", text)
	return "" if text in NO_VALUE else text


def hostKey(text):
	"""CORP\\WEB01$ and web01. become web01. An IP address in a host column isn't a name."""
	text = linkKey(text).rsplit("\\", 1)[-1].rstrip("$.")
	return "" if text in NO_VALUE or IP_PART_RE.fullmatch(text) else text


@functools.lru_cache(maxsize=200_000)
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


@functools.lru_cache(maxsize=200_000)
def idList(kind, text):
	"""The ids in one cell. A cell often lists several IP or MAC addresses."""
	if ROUNDED_RE.fullmatch(text.strip()):
		return ()
	parts = re.split(r"[;,|\s]+" if kind == "ip address" else r"\s*[;,|]\s*", text) if kind in ("ip address", "mac address") else (text,)
	if kind == "device id":
		# device 17 in one system isn't device 17 in another; a long id is the same everywhere
		parts = [t for t in parts if len(t.strip()) >= 12]
	clean = {"host name": hostKey, "ip address": ipKey}.get(kind, linkKey)
	return tuple(k for k in map(clean, parts) if k)


def tidyId(kind, text):
	"""Padded addresses are written plainly; everything else stays as it was."""
	return ipKey(text) or text if kind == "ip address" and IP_RE.match(text.strip()) else text


def sameValue(kind, a, b):
	if kind in ("ip address", "mac address"):
		return set(idList(kind, a)) == set(idList(kind, b)) and bool(idList(kind, a))
	if " ".join(a.split()).casefold() == " ".join(b.split()).casefold():
		return True
	# the same hash or GUID, written another way
	return (kind in HASH_KINDS or kind in ("guid", "device id")) and linkKey(a) == linkKey(b) != ""


def roughKey(text):
	"""For comparing columns: a full host name counts as its short one."""
	text = linkKey(text)
	if "." in text:
		if IP_PART_RE.fullmatch(text):
			return ipKey(text)
		if DOMAIN_NAME_RE.fullmatch(text):
			return text.split(".", 1)[0]
	return text


def fullMatch(pattern):
	pattern = re.compile(pattern)
	return lambda v: pattern.fullmatch(v)


# what values look like, for headers that say nothing: (kind, test on the tidied lower-case text), first match wins
VALUE_KINDS = (
	("ip address", lambda v: idList("ip address", v)),
	("mac address", lambda v: MAC_RE.fullmatch(v) or re.fullmatch(r"(?=.*[a-f])(?=.*\d)[0-9a-f]{12}", v)),
	("guid", GUID_RE.fullmatch),
	("sid", fullMatch(r"s-1-\d+(?:-\d+){1,14}")),
	("sha-512", fullMatch(r"(?:sha-?512[:=])?[0-9a-f]{128}")),
	("sha-256", fullMatch(r"(?:sha-?256[:=])?[0-9a-f]{64}")),
	("sha-1", fullMatch(r"(?:sha-?1[:=])?[0-9a-f]{40}")),
	("md5", fullMatch(r"(?:md5[:=])?[0-9a-f]{32}")),
	("email", fullMatch(r"[^@\s]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+")),
	("cve", fullMatch(r"cve-\d{4}-\d{4,7}")),
	("patch", fullMatch(r"kb\d{6,8}")),
	("port", fullMatch(r"\d{1,5} ?/ ?(?:tcp|udp)|(?:tcp|udp) ?[/:] ?\d{1,5}")),
	("operating system", OS_RE.match),
	# two dots at least, so setup.exe isn't taken for a machine
	("host name", lambda v: v.count(".") > 1 and DOMAIN_NAME_RE.fullmatch(v)),
)
# a header with one of these names some other machine, network or file, whatever its values look like
OTHERS_RE = re.compile(r"\b(?:source|src|destination|dest|dst|remote|peer|gateway|router|dns|dhcp|subnet|network|netmask|mask|public|external|nat|vpn|proxy|scanner|parent|previous|old|next|controller|manager|attacker|domain|url|site|file|process|image|path|by|owner|relay|management)\b")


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
		tidied = [" ".join(v.split()).casefold() for v in sample]
		self.looks = next((kind for kind, test in VALUE_KINDS if sum(1 for v in tidied if test(v)) > len(tidied) * 0.6), None)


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
		self.readValues()
		self.scores, self.idLists = {}, {}
		self.times = {f: self.timeColumn(f) for f in self.files}
		self.options = self.findOptions()

	def readValues(self):
		"""Name a column by its values when its header matches no pattern, such as IP addresses under "Value"."""
		for f in self.files:
			known = {self.kinds[c][0] for c in self.columns[f]}
			found = {}
			for c in self.columns[f]:
				looks, header = self.profiles[f][c].looks, headerWords(self.table.columns[c].name)
				other = OTHERS_RE.search(header.replace("file", "") if looks in HASH_KINDS else header)
				if looks and looks not in known and self.kinds[c][0] not in STRENGTHS and not other:
					found.setdefault(looks, []).append(c)
			for kind, columns in found.items():
				# two columns that look alike leave it open which one is meant
				if len(columns) == 1:
					self.kinds[columns[0]] = (kind, STRENGTHS[kind])

	def strengthIn(self, f, c):
		"""How good a linking field a column is. Small counting numbers under "Device ID" prove nothing."""
		kind, strength = self.kinds[c]
		return 0.0 if kind in ("device id", "guid") and self.profiles[f][c].isCounter else strength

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
		strength = min(self.strengthIn(fileA, a), self.strengthIn(fileB, b))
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
		if any(self.kinds[c][0] in DETAIL_KINDS and self.kinds[c][0] not in HASH_KINDS for c in (a, b)):
			# two machines with the same application aren't the same machine
			score *= 0.2
		return score + (0.15 if sameHeader else 0) + strength

	def helpers(self, f, kind):
		"""Other columns in a file that can place a row when it has no `kind`: [(kind, column)], most trusted first."""
		family = next((g for g in FAMILIES if kind in g), ())
		return [(k, c) for k in family if k != kind for c in self.columns[f] if self.kinds[c][0] == k and not (k == "device id" and self.profiles[f][c].isCounter)]

	def suggest(self, fileId, column):
		"""The best partner in every other file for one field: ({file id: column or None}, average score)."""
		picks, scores, kind = {fileId: column}, {}, self.kinds[column][0]
		for other in self.files:
			if other == fileId:
				continue
			score, best = max(((self.score(fileId, column, other, c), c) for c in self.columns[other]), default=(0.0, None))
			sameHeader = best is not None and self.kinds[best][0] == kind
			picks[other] = best if score >= 0.4 or (score and sameHeader) else None
			scores[other] = score
		# no host name there, but an id that leads to one, maybe through a third file
		reached = [f for f in picks if picks[f] is not None]
		for f in reached:
			for other in self.files:
				if picks[other] is None and other not in reached:
					best = max((self.score(f, a, other, b) for k, a in self.helpers(f, kind) for j, b in self.helpers(other, kind) if j == k), default=0)
					if best >= 0.4:
						scores[other] = min(best, 1.1)
						reached.append(other)
		return picks, sum(scores.values()) / max(len(scores), 1)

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
		return max(self.strengthIn(f, c) for f, c in option[1].items() if c is not None)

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
		return all(self.strengthIn(g, d) or not self.profiles[g][d].isCounter for g, d in linked) and all(self.score(f, c, g, d) >= 0.4 or (self.kinds[c][1] and self.kinds[c][0] == self.kinds[d][0]) for g, d in linked[1:])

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
		Returns ({file id: [key or None]}, {file id: [kind of id that placed the row]}, {"helped", "unclear", "shared"})."""
		kind = self.linkKind(links)
		# a short device id is fine when the person picked the field
		keys = {f: [ids[0] if ids else "" for ids in self.ids(f, c, "id" if kind == "device id" else kind)] if c is not None else [""] * len(self.groups[f]) for f, c in links.items()}
		how = {f: [kind if k else "" for k in mine] for f, mine in keys.items()}
		counts = {"helped": 0, "unclear": 0, "shared": 0}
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
		"""Place rows that have no key by another id, as long as that id points at one record only.

		Links chain: an address can lead to a MAC address in one file, and that to a host name in another."""
		ids = {}
		for f in links:
			listed = [(k, self.ids(f, c, k)) for k, c in self.helpers(f, kind) if c != links[f]]
			if kind == "host name" and links[f] is not None:
				# an IP address written where the host name goes still says which host it is
				listed.append(("ip address", self.ids(f, links[f], "ip address")))
			for i in range(len(keys[f])):
				mine = [(k, short.get(one, one) if k == "host name" else one) for k, column in listed for one in column[i]]
				if mine:
					ids[(f, i)] = mine
		owner, behind = {}, {}
		for mine in ids.values():
			strong = [d for d in mine if d[0] in ONE_MACHINE_KINDS]
			if strong:
				for d in mine:
					if d[0] == "ip address":
						behind.setdefault(d, set()).update(strong)

		def trusted(d):
			# an address seen with two network cards or serials is shared, unless they all lead to the same record
			record, cards = owner.get(d), behind.get(d, ())
			return bool(record) and (len({c[0] for c in cards}) == len(cards) or all(owner.get(c) == record for c in cards))

		def learn(spot):
			f, i = spot
			for d in ids[spot]:
				if owner.setdefault(d, keys[f][i]) != keys[f][i]:
					# two records share this id, so it can't place anything
					owner[d] = ""

		def place(spot):
			found = next((d for d in ids[spot] if trusted(d)), None)
			if found:
				keys[spot[0]][spot[1]], how[spot[0]][spot[1]] = owner[found], found[0]
			return bool(found)

		def spread(waiting):
			while True:
				placed = [spot for spot in waiting if place(spot)]
				if not placed:
					return waiting
				for spot in placed:
					learn(spot)
				done = set(placed)
				waiting = [spot for spot in waiting if spot not in done]

		waiting = []
		for spot in ids:
			if keys[spot[0]][spot[1]]:
				learn(spot)
			else:
				waiting.append(spot)
		before = len(waiting)
		waiting = spread(waiting)
		counts["helped"] = before - len(waiting)
		# rows that share an id nobody can name still belong together
		for k in next((g for g in FAMILIES if kind in g), ()):
			for spot in waiting:
				fresh = next((d for d in ids[spot] if d[0] == k and d not in owner), None)
				if fresh and not place(spot):
					keys[spot[0]][spot[1]], how[spot[0]][spot[1]] = fresh, k
				if keys[spot[0]][spot[1]]:
					learn(spot)
			waiting = spread([spot for spot in waiting if not keys[spot[0]][spot[1]]])
		for f, i in waiting:
			how[f][i] = SHARED_ID
		counts["shared"] = len(waiting)

	def labelOf(self, c):
		kind = self.kinds[c][0]
		return kindLabel(kind) if kind in DETAIL_KINDS else self.table.columns[c].name

	def detailLabels(self, links):
		"""Fields that can split a record into several rows, such as Application. The likely ones come first."""
		found = [c for f in links for c in self.columns[f] if c not in links.values() and c != self.times[f]]
		found.sort(key=lambda c: self.kinds[c][0] not in DETAIL_KINDS)
		return list(dict.fromkeys(self.labelOf(c) for c in found))

	def detailColumns(self, links, label):
		"""{file id: the column that holds this field, for the files that have it}"""
		out = {}
		for f in links:
			for c in self.columns[f]:
				if c not in links.values() and self.labelOf(c) == label:
					out.setdefault(f, c)
		return out

	def guessDetail(self, links, keys):
		"""Application, CVE and the like, when records have several of them. None when one row per record loses nothing."""
		for label in self.detailLabels(links):
			details = self.detailColumns(links, label)
			if self.kinds[next(iter(details.values()))][0] not in DETAIL_KINDS:
				return None
			first, several = {}, set()
			for f, c in details.items():
				for key, row in zip(keys[f], self.groups[f]):
					value = linkKey(row.values[c])
					if key and value and first.setdefault(key, value) != value:
						several.add(key)
			if len(several) > len(first) * 0.02:
				return label
		return None

	def shared(self, links, skip=()):
		"""Columns that several files fill: [{target, members, mode, isTime}]. mode is "one" (the newest value), "all" values or "each" file's beside it."""
		byKind = {}
		for f in links:
			for c in self.columns[f]:
				if c not in links.values() and c not in skip:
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
					out.append({"target": group[0], "members": group, "mode": "each" if kind == "status" or isTime else "all" if kind in EVERY_KINDS else "one", "isTime": isTime})
		return out


# ------------------------------------------------------------ blending
class Blend:
	"""The result: rows and columns for the new CSV, and what it takes to check them."""

	def __init__(self):
		self.rows, self.order, self.issues, self.stats = [], [], [], {}
		# (record name, column name, kept value, file it came from, other value, file that one came from)
		self.differences = []
		# [file name, rows in, rows matched with another file, rows only here, rows not placed]
		self.files = []


def blendRows(linker, links, times, matchedBy, keep="newest", shared=(), useHelpers=True, details=None):
	"""Collapse the files to one row per record, or per record and detail. The imported rows aren't changed.

	links, times: {file id: column or None}. matchedBy: column that says how each row was matched.
	keep: "newest", "all", or the id of the file that wins.
	shared: entries from Linker.shared(); one with mode "each" also needs "columns": {file id: column for that file's own value}.
	details: {file id: column} from Linker.detailColumns(), for one row per host and application."""
	table, out, details = linker.table, Blend(), details or {}
	files = [f for f in linker.files if f in links]
	if len(files) < 2 or all(links[f] is None for f in files):
		raise CsvError("Pick the linking field first.")
	width = len(table.columns)
	rowsIn = sum(len(linker.groups[f]) for f in files)
	keyColumn = next(links[f] for f in files if links[f] is not None)
	detailColumn = next(iter(details.values()), None)
	keys, how, stats = linker.resolve(links, useHelpers)
	into = {c: s["target"] for s in shared for c in s["members"]}
	into.update({c: detailColumn for c in details.values()})
	own = {s["target"]: s["columns"] for s in shared if s["mode"] == "each"}
	timeTargets = {s["target"] for s in shared if s["isTime"]}
	everyTargets = {s["target"] for s in shared if s["mode"] == "all"}
	names = {f: table.files[f]["name"] for f in files}
	# for each file: (column in the new CSV, column the value comes from)
	plan = {f: [(keyColumn if c == links[f] else into.get(c, c), c) for c in linker.columns[f]] for f in files}
	kindOf = {t: linker.kinds[c][0] for f in files for t, c in plan[f]}
	inShared = {s["target"] for s in shared}
	timeTargets |= {t for f in files for t, c in plan[f] if linker.kinds[c][0] in TIME_KINDS or c == times.get(f)}
	everyTargets |= {t for t, kind in kindOf.items() if kind in EVERY_KINDS and t not in inShared}
	family = next((g for g in FAMILIES if linker.linkKind(links) in g), ())
	idTargets = [t for t, kind in kindOf.items() if kind in family and t != keyColumn]
	clock = Times()
	records, loose = {}, 0
	for rank, f in enumerate(files):
		for key, kind, row in zip(keys[f], how[f], linker.groups[f]):
			if key is None:
				loose += 1
				key = loose
			records.setdefault(key, []).append((f != keep, -clock.read(row, times.get(f)), rank, row, kind))
	# at least one row per record, so this is known before the long part starts
	if (len(table.rows) + len(records)) * width > MAX_BLEND_CELLS:
		raise CsvError(TOO_BIG)
	if sum(len(found) for found in records.values()) != rowsIn:
		raise CsvError("The blend lost track of some rows, so nothing was changed.")

	def addValue(values, target, value):
		"""Add a value to a list cell unless it's already there."""
		if not any(sameValue(kindOf[target], value, v) for v in values[target].split("; ")):
			values[target] = (values[target] + "; " + value)[:MAX_CELL_CHARS]
			return True
		return False

	def reduce(found):
		"""One output row from its source rows, newest first. Returns (values, raw, flag, clashes, origin)."""
		values, raw, lead, origin, clashes = [""] * width, {}, {}, {}, {}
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
				isFirst = (target, f) not in lead
				first = lead.setdefault((target, f), age)
				spots = [] if values[target] else [target]
				if isFirst and target in own:
					spots.append(own[target][f])
				for spot in spots:
					values[spot] = value
					origin[spot] = f, age
					if row.raw and source in row.raw:
						raw[spot] = row.raw[source]
					elif target in timeTargets:
						# one layout for every file's times, or sorting them means nothing
						values[spot], epoch = clock.tidy(row, source)
						if epoch:
							raw[spot] = epoch
				if values[target] == value or target == keyColumn or target in timeTargets or target in spots:
					continue
				# unique data is kept: every application, every address, and several values one file gives at the same moment
				if keep == "all" or target in everyTargets or origin[target] == (f, age):
					if addValue(values, target, value):
						raw.pop(target, None)
				elif not any(sameValue(kindOf[target], value, v) for v in values[target].split("; ")):
					# an older row of the same file is out of date, which is worth listing but not a warning
					clashes.setdefault((target, value, f), isFirst or first == age)
		return values, raw, flag, clashes, origin

	tally = {f: [names[f], len(linker.groups[f]), 0, 0, 0] for f in files}
	seen = set()
	for found in records.values():
		if len(found) > 1:
			found.sort(key=lambda r: r[:3])
		used = {r[3].fileId for r in found}
		placed = found[0][4]
		if placed in ("", SHARED_ID):
			matchText, spot = NOT_PLACED[placed], 4
		elif len(used) > 1:
			matchText, spot = " and ".join(dict.fromkeys(kindLabel(r[4]) for r in sorted(found, key=lambda r: r[2]))), 2
		else:
			matchText, spot = ONE_FILE, 3
		for r in found:
			tally[r[3].fileId][spot] += 1
		groups = [found]
		if details:
			# rows that name no application say something about the host, so they count towards each of its rows
			split, general = {}, []
			for r in found:
				column = details.get(r[3].fileId)
				key = linkKey(r[3].values[column]) if column is not None else ""
				if key:
					split.setdefault(key, []).append(r)
				else:
					general.append(r)
			if split:
				groups = [sorted(g + general, key=lambda r: r[:3]) if general else g for g in split.values()]
		keyTexts = [r[3].values[links[r[3].fileId]] for r in found if links[r[3].fileId] is not None]
		# web01.corp.example says more than web01, and a name says more than an address
		keyText = max((tidyId(kindOf[keyColumn], t) for t in keyTexts if t), key=lambda n: (not IP_RE.match(n), len(n)), default="")
		for group in groups:
			values, raw, flag, clashes, origin = reduce(group)
			values[keyColumn] = keyText
			raw.pop(keyColumn, None)
			if len(groups) > 1:
				# an address on one application's row is the host's address on all of them
				for r in found:
					for target, source in plan[r[3].fileId]:
						if target in idTargets and r[3].values[source]:
							value = tidyId(kindOf[target], r[3].values[source])
							if not values[target]:
								values[target], origin[target] = value, (r[3].fileId, r[1])
							elif target in everyTargets:
								addValue(values, target, value)
			here = {r[3].fileId for r in group}
			values[0] = " + ".join(dict.fromkeys(names[f] for f in files if f in here))
			values[matchedBy] = matchText
			# a difference the side-by-side columns already show isn't worth an orange row
			loud = [c for c, warn in clashes.items() if warn and c[0] not in own]
			row = Row(values, group[0][3].fileId, group[0][3].line, "check" if loud else flag)
			row.raw, row.files = raw or None, tuple(f for f in files if f in here)
			out.rows.append(row)
			name = keyText or "(blank)"
			for target, value, f in clashes:
				difference = (name, table.columns[target].name, values[target], names[origin[target][0]], value, names[f])
				if difference not in seen:
					seen.add(difference)
					out.differences.append(difference)
			for target, value, f in loud:
				if len(out.issues) < MAX_BLEND_ISSUES:
					issue = Issue("", 0, "check", "%s: %s differs" % (name[:80], table.columns[target].name), "Kept: %s (%s)" % (values[target], names[origin[target][0]]), "Also found: %s (%s)" % (value, names[f]))
					issue.row = row
					out.issues.append(issue)
		if (len(table.rows) + len(out.rows)) * width > MAX_BLEND_CELLS:
			raise CsvError(TOO_BIG)

	out.order = [keyColumn] + ([detailColumn] if details else [])
	for target in dict.fromkeys(t for f in files for t, _ in plan[f]):
		if target not in out.order:
			out.order.append(target)
			out.order += [own[target][f] for f in files if f in own.get(target, ())]
	# the last two columns say how each row was matched and which files it was found in
	out.order += [matchedBy, 0]
	before = len(out.rows)
	out.rows, _ = dedupeRows(out.rows, out.order)
	out.files = [tally[f] for f in files]
	out.stats = dict(stats, rowsIn=rowsIn, rowsOut=len(out.rows), records=len(records), duplicates=before - len(out.rows))
	return out


def splitPlan(files):
	"""([batch of file names, ...], [(name, parts) of files too big on their own]) for files given as (name, rows, headers).

	Batches are filled evenly, starting with the files that tie host names to other ids, so each batch can link."""
	def share(group):
		return sizeShare(sum(f[1] for f in group), 1 + len({headerKey(h) for f in group for h in f[2]}))

	def order(f):
		ids = {headerKind(h)[0] for h in f[2]}.intersection(FAMILIES[0])
		return "host name" not in ids, len(ids) < 2, -f[1]

	tooBig = [(f[0], int(share([f]) / BATCH_SHARE) + 1) for f in files if share([f]) > 1]
	files = sorted((f for f in files if share([f]) <= 1), key=order)
	for count in range(1, len(files) + 1):
		batches = [[] for _ in range(count)]
		for f in files:
			batch = min(batches, key=lambda b: share(b + [f]))
			if batch and share(batch + [f]) > BATCH_SHARE:
				break
			batch.append(f)
		else:
			return [[f[0] for f in b] for b in batches], tooBig
	return [[f[0]] for f in files], tooBig


def saveDifferences(path, differences):
	out = io.StringIO(newline="")
	writer = csv.writer(out, lineterminator="\r\n")
	writer.writerow(["Record", "Column", "Kept", "Kept from", "Other value", "Other value from"])
	writer.writerows([safeCell(c) for c in d] for d in differences)
	writeSafely(path, out.getvalue().encode("utf-8-sig", errors="replace"))
