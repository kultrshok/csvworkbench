#!/usr/bin/env python3
# test_blend: checks header patterns, matching and collapsing on made-up, deliberately messy system dumps. No network.
"""python tests\\test_blend.py"""

import random
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import blend
import csv_engine as engine

FOLDER = Path(tempfile.mkdtemp())
T = 1764547200


class Case(unittest.TestCase):
	def load(self, **files):
		self.table = engine.Table()
		for name, text in files.items():
			path = FOLDER / (name + ".csv")
			path.write_text(text, encoding="utf-8")
			self.table.addFile(engine.readCsv(path))
		self.linker = blend.Linker(self.table, self.table.rows, list(range(len(self.table.columns))))
		return self.linker

	def name(self, c):
		return None if c is None else self.table.columns[c].name

	def linkNames(self, links):
		return [self.name(c) for c in links.values()]

	def run_(self, goal=None, keep="newest", helpers=True, modes=None, detail=None):
		links = next(o[1] for o in self.linker.options if goal in (None, o[0]))
		details = self.linker.detailColumns(links, detail)
		shared = self.linker.shared(links, details.values())
		for entry in shared:
			entry["mode"] = (modes or {}).get(self.name(entry["target"]), entry["mode"])
			if entry["mode"] == "each":
				entry["columns"] = {f: self.table.makeColumn("%s (%d)" % (self.name(entry["target"]), f)) for f in self.linker.files if any(c in self.linker.columns[f] for c in entry["members"])}
		shared = [s for s in shared if s["mode"] != "apart"]
		matchedBy = self.table.makeColumn("Matched by")
		self.table.padRows()
		self.result = blend.blendRows(self.linker, links, self.linker.times, matchedBy, keep, shared, helpers, details)
		names = [self.name(c) for c in self.result.order]
		return [dict(zip(names, (r.values[c] for c in self.result.order))) for r in self.result.rows]


class Headers(Case):
	def test_spellings_of_the_same_field(self):
		for kind, names in {
			"host name": ("Hostname", "host_name", "HostName", "ComputerName", "Computer Name", "DNSName", "DNS Name", "FQDN", "Device Name", "server", "NetBIOS Name", "SystemName"),
			"ip address": ("IP", "ip_addr", "IP Address", "IPv4 Address", "IPAddress", "Host IP", "IPv6", "IPv6Address", "ip_v4", "IP Addresses", "Last Known IP", "Private IP"),
			"mac address": ("MAC", "mac_address", "MACAddress", "Physical Address", "MAC Addr", "Wi-Fi MAC", "Device MAC Address"),
			"device id": ("Device ID", "deviceId", "MachineGUID", "Agent ID", "BIOS UUID", "Computer ID", "asset_uuid"),
			"operating system": ("OS", "OS Name", "Operating System", "OperatingSystem", "host_os", "OSPlatform"),
			"operating system version": ("OS Version", "os_build", "OperatingSystemVersion"),
			"port": ("Port", "Port Number", "Open Ports", "tcp_port"),
			"sha-256": ("SHA256", "SHA-256", "sha256_hash", "File SHA256", "Sha256Sum"),
			"sha-1": ("SHA1", "SHA-1 Hash"), "md5": ("MD5", "md5_checksum", "FileMD5"),
			"sid": ("SID", "User SID", "ObjectSid"), "cve": ("CVE", "CVE ID", "CVEs"),
			"serial number": ("Serial", "Serial No.", "SerialNumber", "S/N", "Device Serial Number", "Service Tag"),
			"status": ("Status", "Device Status", "current_status"),
			"application": ("Application", "App", "app_name", "Software", "Installed Software", "ProductName"),
			"last seen": ("Last Seen", "last_seen_ms", "LastContact", "Last Check-in"),
			"time stamp": ("timestamp", "Time Stamp", "epoch", "epoch_ms", "EpochTime"),
		}.items():
			for name in names:
				self.assertEqual(blend.headerKind(name)[0], kind, name)

	def test_near_misses_are_different_fields(self):
		for a, b in (("Source IP", "IP Address"), ("Public IP", "IP Address"), ("Default Gateway", "IP Address"), ("Source Port", "Destination Port"), ("OS Version", "OS"), ("SHA1", "SHA256"), ("Device ID", "Device Name"), ("Patch Status", "Status"), ("First Name", "Host Name"), ("Site ID", "Site"), ("Last Seen", "First Seen"), ("State", "Status"), ("MAC Vendor", "MAC Address")):
			self.assertNotEqual(blend.headerKind(a)[0], blend.headerKind(b)[0], (a, b))

	def test_ids_are_tidied(self):
		self.assertEqual([blend.hostKey(v) for v in ("CORP\\WEB01$", " Web01 ", "web01.", "N/A", "10.0.0.5", "localhost")], ["web01", "web01", "web01", "", "", ""])
		self.assertEqual([blend.ipKey(v) for v in ("010.000.000.005", "10.0.0.5:443", "10.0.0.5/24", "FE80::1", "2001:DB8::0001", "DHCP", "127.0.0.1", "0.0.0.0", "169.254.3.4", "10.0.0.999")], ["10.0.0.5"] * 3 + ["", "2001:db8::1", "", "", "", "", ""])
		self.assertEqual(len({blend.linkKey(v) for v in ("00:1A:2B:3C:4D:5E", "00-1a-2b-3c-4d-5e", "00 1A 2B 3C 4D 5E", "001a.2b3c.4d5e", "001a-2b3c-4d5e", "001A2B-3C4D5E", "001A2B3C4D5E")}), 1)


class Values(Case):
	def test_values_name_the_field(self):
		h = "0123456789abcdef"
		for kind, samples in {
			"ip address": ("10.0.0.5", "10.0.0.5, 10.0.0.6", "2001:db8::5"),
			"mac address": ("00:1A:2B:3C:4D:5E", "001a.2b3c.4d5e", "001A2B3C4D5E"),
			"guid": ("6F9619FF-8B86-D011-B42D-00C04FC964FF", "{6f9619ff-8b86-d011-b42d-00c04fc964ff}"),
			"sid": ("S-1-5-21-1004336348-1177238915-682003330-512",),
			"md5": (h * 2,), "sha-1": (h * 2 + h[:8],), "sha-256": (h * 4, "sha256:" + h * 4), "sha-512": (h * 8,),
			"cve": ("CVE-2025-12345",), "patch": ("KB5034441",), "port": ("443/tcp", "udp/53"), "email": ("a.b@corp.example",),
			"operating system": ("Windows Server 2022 Datacenter", "Microsoft Windows 11 Pro", "Ubuntu 24.04 LTS", "Red Hat Enterprise Linux 9", "macOS 15.1"),
			"host name": ("web01.corp.example",),
			None: ("setup.exe", "Chrome", "1234", "windows team", "12:30", "1.2.3", "2025-01-01"),
		}.items():
			for text in samples:
				tidied = text.casefold()
				self.assertEqual(next((k for k, test in blend.VALUE_KINDS if test(tidied)), None), kind, text)

	def test_unnamed_columns_are_lined_up_by_value(self):
		h = lambda i: "%064x" % (i * 7919 ** 9)
		self.load(
			a="Name of thing,Value,Fingerprint\n" + "".join("srv%d.corp.example,10.0.0.%d,%s\n" % (i, i, h(i)) for i in range(1, 9)),
			b="Hostname,IP Address,SHA256\n" + "".join("SRV%d,10.0.0.%d,SHA256:%s\n" % (i, i, h(i).upper()) for i in range(1, 9)))
		rows = self.run_("Host name")
		self.assertEqual(len(rows), 8)
		self.assertEqual((rows[0]["Value"], rows[0]["Fingerprint"].count(";")), ("10.0.0.1", 0))
		self.assertEqual(self.result.differences, [])

	def test_another_machines_address_is_not_this_ones(self):
		self.load(a="Hostname,Default Gateway\nweb1,10.0.0.254\nweb2,10.0.1.254\n", b="IP,App\n10.0.0.254,Router tool\n10.0.1.254,Router tool\n")
		self.assertFalse([o for o in self.linker.options if o[0] == "Host name" and o[2] >= 0.5])
		self.assertEqual(self.linker.helpers(1, "host name"), [])

	def test_short_device_ids_do_not_place_rows_but_long_ones_do(self):
		guid = "6f9619ff-8b86-d011-b42d-00c04fc9%04x"
		self.load(a="Hostname,Device ID\nweb1,17\nweb2,18\n", b="Device ID,Status\n17,Up\n18,Down\n")
		self.assertEqual(len(self.run_("Host name")), 4)
		self.assertFalse(self.linker.isSure())
		self.load(a="Hostname,Device ID\n" + "".join("web%d,%s\n" % (i, guid % i) for i in range(3)), b="DeviceGUID,Status\n" + "".join("{%s},Up\n" % (guid % i).upper() for i in range(3)))
		self.assertEqual([r["Status"] for r in self.run_("Host name")], ["Up"] * 3)

	def test_rounded_ids_place_nothing(self):
		self.load(a="Hostname,Serial\nweb1,1.23457E+11\nweb2,SN2\nweb3,SN3\n", b="Serial,Status\n1.23457E+11,Up\nSN2,Down\nSN3,Up\n")
		self.assertEqual({r["Hostname"]: r["Status"] for r in self.run_("Host name")}, {"web1": "", "web2": "Down", "web3": "Up", "": "Up"})


class Splitting(unittest.TestCase):
	def test_batches_fit_and_can_link(self):
		dns, apps = ["Host", "IP"], ["App", "IP", "Version"]
		files = [("dns%d" % i, 100_000, dns) for i in range(4)] + [("apps%d" % i, 100_000, apps) for i in range(6)]
		batches, tooBig = blend.splitPlan(files)
		self.assertEqual((sorted(n for b in batches for n in b), tooBig), (sorted(f[0] for f in files), []))
		for batch in batches:
			self.assertLessEqual(len(batch) * 100_000, 500_000 * blend.BATCH_SHARE)
			self.assertTrue(any(n.startswith("dns") for n in batch), batch)

	def test_small_and_oversized_files(self):
		self.assertEqual(blend.splitPlan([("a", 10, ["Host"]), ("b", 10, ["Host"])]), ([["a", "b"]], []))
		self.assertEqual(blend.splitPlan([("a", 10, ["Host"]), ("huge", 900_000, ["Host"])]), ([["a"]], [("huge", 3)]))
		self.assertEqual(blend.splitPlan([]), ([], []))


class Collapsing(Case):
	def system(self, rows, header):
		return header + "\n" + "\n".join(rows) + "\n"

	def dumps(self):
		self.load(
			scanner=self.system(["WEB%02d.corp.example,10.0.0.%d,Up,%d" % (i, i, (T + i) * 1000) for i in range(1, 21)], "HostName,IP Address,Status,Last Seen"),
			cmdb=self.system(["web%02d,Retired,%d,team%d" % (i, T + 900, i % 3) for i in range(5, 25)], "Computer Name,Device Status,Timestamp,Owner"),
			ping=self.system(["010.000.000.%03d;Down;%d" % (i, T - 900) for i in range(1, 21)], "ip_addr;status;epoch"))

	def test_host_dumps_collapse_to_one_row_each(self):
		self.dumps()
		self.assertTrue(self.linker.isSure())
		self.assertEqual(self.linker.options[0][0], "Host name")
		self.assertEqual(self.linkNames(self.linker.options[0][1]), ["HostName", "Computer Name", None])
		rows = self.run_()
		self.assertEqual(len(rows), 24)
		row = rows[4]
		self.assertEqual(row["HostName"], "WEB05.corp.example")
		self.assertEqual((row["Status"], row["Status (1)"], row["Status (2)"], row["Status (3)"]), ("Retired", "Up", "Retired", "Down"))
		self.assertEqual((row["Owner"], row["Matched by"], row["Source file"]), ("team2", "Host name and IP address", "scanner.csv + cmdb.csv + ping.csv"))
		# the newest wins per host: web01 isn't in the inventory, so the scanner's later look counts
		self.assertEqual(rows[0]["Status"], "Up")
		self.assertEqual(rows[23]["Matched by"], "Only in one file")
		self.assertEqual(self.result.files, [["scanner.csv", 20, 20, 0, 0], ["cmdb.csv", 20, 16, 4, 0], ["ping.csv", 20, 20, 0, 0]])
		self.assertEqual(self.result.stats["helped"], 20)
		# a padded address is the same address, so only statuses differ
		self.assertEqual({d[1] for d in self.result.differences}, {"Status"})
		self.assertEqual(row["IP Address"], "10.0.0.5")

	def test_any_field_can_be_the_one(self):
		self.dumps()
		rows = self.run_("IP address")
		self.assertEqual(len(rows), 24)
		self.assertEqual(self.linkNames(next(o[1] for o in self.linker.options if o[0] == "IP address")), ["IP Address", None, "ip_addr"])
		# three owners, and the 40 rows that name none stay as they are
		self.assertEqual(len(self.run_("Owner")), 43)

	def test_other_ids_can_be_turned_off(self):
		self.dumps()
		rows = self.run_(helpers=False)
		self.assertEqual(len(rows), 44)
		self.assertEqual(self.result.files[2][4], 20)

	def test_blank_like_names_never_merge_machines(self):
		self.load(
			a="Hostname,Serial,Site\n" + "".join("pc%d,S%d,North\n" % (i, i) for i in range(1, 8)) + "N/A,X1,East\nunknown,X2,West\n,X3,South\n",
			b="host_name,Status\n" + "".join("PC%d,Up\n" % i for i in range(1, 8)) + "N/A,Down\n-,Up\n")
		rows = self.run_()
		self.assertEqual(len(rows), 12)
		self.assertEqual(sorted(r["Site"] for r in rows if r["Serial"].startswith("X")), ["East", "South", "West"])

	def test_same_short_name_in_two_domains_stays_apart(self):
		self.load(
			a="Hostname,Site\nweb01.east.example,East\nweb01.west.example,West\n" + "".join("db%d.east.example,East\n" % i for i in range(6)),
			b="Hostname,Owner\nweb01,ops\n" + "".join("db%d,dba\n" % i for i in range(6)))
		rows = self.run_()
		self.assertEqual(len(rows), 9)
		self.assertEqual(self.result.stats["unclear"], 1)
		self.assertEqual([r["Owner"] for r in rows if r["Hostname"].startswith("web01.")], ["", ""])

	def test_an_address_two_hosts_share_places_nothing(self):
		self.load(
			a="Hostname,IP\nweb1,10.0.0.1\nweb2,10.0.0.1\nweb3,10.0.0.3\nweb4,10.0.0.4; 10.0.0.44\n",
			b="IP,Status\n10.0.0.1,Up\n10.0.0.3,Up\n10.0.0.44,Down\n")
		rows = self.run_("Host name")
		self.assertEqual({r["Hostname"]: r["Status"] for r in rows}, {"web1": "", "web2": "", "web3": "Up", "web4": "Down", "": "Up"})

	def test_address_in_the_host_column(self):
		self.load(a="Hostname,IP,Site\nweb1,10.0.0.1,North\nweb2,10.0.0.2,South\nweb3,10.0.0.3,South\n", b="Host,Status\n10.0.0.1,Up\nweb2,Down\nweb3,Down\n")
		rows = self.run_("Host name")
		self.assertEqual([(r["Hostname"], r["Status"]) for r in rows], [("web1", "Up"), ("web2", "Down"), ("web3", "Down")])

	def test_repeats_inside_one_file_keep_the_newest(self):
		self.load(
			a="Host,Status,Time\nweb1,Up,%d\nweb1,Down,%d\nweb1,Up,%d\nweb2,Up,%d\n" % (T, T + 50, T + 20, T),
			b="Host,Owner\nweb1,ops\nweb2,dba\n")
		rows = self.run_("Host name")
		self.assertEqual([(r["Host"], r["Status"], r["Owner"]) for r in rows], [("web1", "Down", "ops"), ("web2", "Up", "dba")])
		# the older status is listed, not lost, and isn't a warning
		self.assertEqual(self.result.differences, [("web1", "Status", "Down", "a.csv", "Up", "a.csv")])
		self.assertEqual({r.flag for r in self.result.rows}, {""})

	SLOP = {
		"installs": "Hostname,Application,Installed,Last Seen\nWEB1,Chrome,Yes,%d\nWEB1,Zoom,No,%d\nweb2,Chrome,Yes,%d\n" % (T, T, T),
		"network": "App Name,IP\nchrome,10.0.0.1\nSlack,10.0.0.1\nSlack,10.0.0.2\nSlack,10.0.0.9\nZoom,10.0.0.50\n",
		"dns": "IP Address,Host,Site\n10.0.0.1,web1.corp.example,North\n10.0.0.2,web2.corp.example,South\n10.0.0.3,web3.corp.example,South\n10.0.0.50,proxy1,DMZ\n10.0.0.50,proxy2,DMZ\n",
	}

	def test_three_partial_exports_make_one_report(self):
		"""Host and application, application and address, address and host: no file has all three."""
		self.load(**self.SLOP)
		self.assertTrue(self.linker.isSure())
		label, links, _ = self.linker.options[0]
		self.assertEqual((label, self.linkNames(links)), ("Host name", ["Hostname", None, "Host"]))
		self.assertEqual(self.linker.guessDetail(links, self.linker.resolve(links)[0]), "Application")
		rows = self.run_(detail="Application")
		got = {(r["Hostname"], r["Application"].lower(), r["Installed"], r["IP"], r["Site"]) for r in rows}
		self.assertEqual(got, {
			("web1.corp.example", "chrome", "Yes", "10.0.0.1", "North"),
			("web1.corp.example", "zoom", "No", "10.0.0.1", "North"),
			("web1.corp.example", "slack", "", "10.0.0.1", "North"),
			("web2.corp.example", "chrome", "Yes", "10.0.0.2", "South"),
			("web2.corp.example", "slack", "", "10.0.0.2", "South"),
			("web3.corp.example", "", "", "10.0.0.3", "South"),
			("proxy1", "", "", "10.0.0.50", "DMZ"), ("proxy2", "", "", "10.0.0.50", "DMZ"),
			("", "slack", "", "10.0.0.9", ""), ("", "zoom", "", "10.0.0.50", ""),
		})
		shared = next(r for r in rows if r["IP"] == "10.0.0.50" and not r["Hostname"])
		self.assertEqual(shared["Matched by"], "Unclear: several records share its id")
		self.assertEqual(self.result.stats["shared"], 1)
		self.assertEqual([sum(f[2:]) for f in self.result.files], [3, 5, 5])

	def test_one_row_per_host_lists_every_application(self):
		self.load(**self.SLOP)
		rows = {r["Hostname"]: r for r in self.run_()}
		self.assertEqual(sorted(rows["web1.corp.example"]["Application"].lower().split("; ")), ["chrome", "slack", "zoom"])
		self.assertEqual(sorted(rows["web2.corp.example"]["Application"].split("; ")), ["Chrome", "Slack"])
		self.assertEqual(self.result.differences, [])

	def test_links_chain_through_other_ids(self):
		many = range(1, 9)
		self.load(
			a="App,IP\n" + "".join("Tool%d,10.0.0.%d\n" % (i, i) for i in many),
			b="IP Address,MAC\n" + "".join("10.0.0.%d,00:00:5E:00:53:%02X\n" % (i, i) for i in many),
			c="mac_address,Serial\n" + "".join("00-00-5e-00-53-%02x,SN%d\n" % (i, i) for i in many),
			d="Serial Number,Computer Name\n" + "".join("SN%d,pc%d\n" % (i, i) for i in many))
		rows = self.run_("Host name")
		self.assertEqual([(r["App"], r["Computer Name"]) for r in rows], [("Tool%d" % i, "pc%d" % i) for i in many])
		# and with no host names anywhere, the ids still hold the rows together
		self.load(a="App,IP\n" + "".join("Tool%d,10.0.0.%d\n" % (i, i) for i in many), b="IP,MAC\n" + "".join("10.0.0.%d,00:00:5E:00:53:%02X\n" % (i, i) for i in many))
		self.assertEqual(len(self.run_()), 8)

	def test_an_address_with_two_network_cards_is_shared(self):
		"""Only one host name is known for 10.0.0.5, but two cards use it, so it can't place the application."""
		hosts = "".join("web%d,10.0.0.%d,00:00:5E:00:53:%02X\n" % (i, i, i) for i in range(1, 6))
		self.load(a="Host,IP,MAC\n" + hosts, b="IP,MAC\n10.0.0.5,00:00:5E:00:53:99\n10.0.0.4,00:00:5E:00:53:04\n", c="App,IP\nZoom,10.0.0.5\nSlack,10.0.0.4\n")
		rows = self.run_("Host name")
		self.assertEqual({r["Host"]: r["App"] for r in rows if r["Host"] in ("web4", "web5")}, {"web4": "Slack", "web5": ""})
		self.assertEqual(self.result.stats["shared"], 1)

	def test_twenty_partial_exports(self):
		"""Four kinds of export, five times over. Only every fourth file has both a host name and an address."""
		rng = random.Random(3)
		files = {}
		for n in range(20):
			machines = rng.sample(range(1, 201), 200)
			lines = {
				0: lambda i: "SRV%03d.corp.example,10.1.0.%d" % (i, i), 1: lambda i: "App%d,10.1.0.%d" % (n, i),
				2: lambda i: "srv%03d,App%d,Yes" % (i, n), 3: lambda i: "00-00-5e-00-53-%02x,010.001.000.%03d" % (i, i),
			}[n % 4]
			files["f%02d" % n] = ("Host,IP", "App Name,ip_addr", "ComputerName,Application,Installed", "MAC,IPv4 Address")[n % 4] + "\n" + "\n".join(map(lines, machines))
		self.load(**files)
		self.assertTrue(self.linker.isSure())
		rows = self.run_()
		self.assertEqual((len(rows), {len(r["App Name"].split("; ")) for r in rows}), (200, {10}))
		for r in rows:
			number = int(r["Host"][3:6])
			self.assertEqual((r["IP"], int(r["MAC"][-2:], 16)), ("10.1.0.%d" % number, number))

	def test_an_application_never_joins_machines(self):
		self.load(a="Application,Vendor\nChrome,Google\nZoom,Zoom\nSlack,Slack\n", b="App,IP\nChrome,10.0.0.1\nZoom,10.0.0.2\nSlack,10.0.0.3\n")
		self.assertFalse(self.linker.isSure())

	def test_every_address_is_kept_and_newest_wins_a_conflict(self):
		self.load(
			a="Host,IP,OS,Updated\nweb1,10.0.0.1,Windows 10,%d\nweb2,10.0.0.2,Ubuntu,%d\n" % (T, T),
			b="Host,IP,OS,Updated\nweb1,10.0.0.7,Windows 11,%d\nweb2,10.0.0.2,Ubuntu,%d\n" % (T + 9, T + 9))
		rows = self.run_("Host name")
		self.assertEqual([(r["IP"], r["OS"]) for r in rows], [("10.0.0.7; 10.0.0.1", "Windows 11"), ("10.0.0.2", "Ubuntu")])
		self.assertEqual(self.result.differences, [("web1", "OS", "Windows 11", "b.csv", "Windows 10", "a.csv")])

	def test_losing_values_are_listed(self):
		files = {"a": "Host,Owner,Last Seen\nweb1,ops,2025-12-01 10:00\nweb2,dba,2025-12-05 10:00\n", "b": "Host,Owner,Last Seen\nWEB1,net,12/02/2025 10:00\nweb2,DBA,12/02/2025 10:00\n"}
		self.load(**files)
		rows = self.run_("Host name")
		self.assertEqual([r["Owner"] for r in rows], ["net", "dba"])
		self.assertEqual(self.result.differences, [("WEB1", "Owner", "net", "b.csv", "ops", "a.csv")])
		self.assertEqual([r.flag for r in self.result.rows], ["check", ""])
		# every file's times come out in one layout
		self.assertEqual((rows[0]["Last Seen"], rows[0]["Last Seen (1)"]), ("2025-12-02 10:00:00", "2025-12-01 10:00:00"))
		path = FOLDER / "differences.csv"
		blend.saveDifferences(path, self.result.differences)
		self.assertIn("WEB1,Owner,net,b.csv,ops,a.csv", path.read_text(encoding="utf-8-sig"))
		self.load(**files)
		self.assertEqual(self.run_("Host name", keep=1)[0]["Owner"], "ops")
		self.load(**files)
		self.assertEqual(self.run_("Host name", keep="all")[0]["Owner"], "net; ops")

	def test_asks_when_nothing_links(self):
		self.load(a="Box,Colour\nA1,red\nA2,blue\nA3,red\n", b="Crate,Weight\nZ9,5\nZ8,6\nZ7,7\n")
		self.assertFalse(self.linker.isSure())
		# two files numbered 1, 2, 3 aren't linked by that
		self.load(a="Row,Name\n1,x\n2,y\n3,z\n", b="Line,Place\n1,p\n2,q\n3,r\n")
		self.assertFalse(self.linker.isSure())

	def test_a_system_with_no_hosts_in_common_still_lines_up(self):
		many = "".join("web%d,10.0.0.%d\n" % (i, i) for i in range(1, 10))
		self.load(a="Host,IP\n" + many, b="host_name,Site\n" + "".join("db%d,North\n" % i for i in range(9)), c="Computer,IP Address\n" + many, d="ip,Status\n" + "".join("10.0.0.%d,Up\n" % i for i in range(1, 10)))
		self.assertTrue(self.linker.isSure())
		self.assertEqual(self.linkNames(self.linker.options[0][1]), ["Host", "host_name", "Computer", None])
		self.assertEqual(len(self.run_()), 18)

	def test_links_on_values_when_headers_say_nothing(self):
		self.load(a="Thing,Colour\n" + "".join("node-%d.lab.example,red\n" % i for i in range(9)), b="Label,Weight\n" + "".join("NODE-%d,%d\n" % (i, i) for i in range(9)))
		self.assertTrue(self.linker.isSure())
		self.assertEqual(len(self.run_()), 9)

	def test_imported_rows_are_untouched_and_survive_another_import(self):
		self.dumps()
		before = [list(r.values[:8]) for r in self.table.rows]
		self.run_()
		self.assertEqual([r.values[:8] for r in self.table.rows], before)
		held = self.result.rows
		self.table.others = lambda: held
		(FOLDER / "late.csv").write_text("Hostname,Rack\nweb01,R1\n", encoding="utf-8")
		self.table.addFile(engine.readCsv(FOLDER / "late.csv"))
		self.assertEqual({len(r.values) for r in self.table.allRows()}, {len(self.table.columns)})

	def test_against_a_known_answer(self):
		"""300 machines scattered over four messy exports: every blended row must match what was really there."""
		rng = random.Random(7)
		truth = {i: {"ip": "10.9.%d.%d" % (i // 200, i % 200 + 1), "owner": "team%d" % (i % 7), "last": {}} for i in range(300)}
		noise = ["%s", " %s ", "'%s'", "\"%s\""]
		write = lambda text: rng.choice(noise) % text
		files = {"scan": [], "cmdb": [], "ping": [], "agent": []}
		for i, machine in truth.items():
			for name in files:
				if rng.random() < 0.8:
					seen, status = T + rng.randrange(10**6), rng.choice(("Up", "Down", "Unknown"))
					machine["last"][name] = (seen, status)
					host = "app%03d" % i
					files[name].append({
						"scan": lambda: "%s,%s,%s,%d" % (write(host.upper() + ".corp.example"), machine["ip"], status, seen * 1000),
						"cmdb": lambda: "%s,%s,%s,%d" % (write(rng.choice((host, host.upper(), "CORP\\" + host))), status, machine["owner"], seen),
						"ping": lambda: "%s,%s,%d" % (write(machine["ip"]), status, seen),
						"agent": lambda: "%s,%s,%d" % (write(host), status, seen),
					}[name]())
		for rows in files.values():
			rng.shuffle(rows)
		heads = {"scan": "HostName,IP Address,Status,last_seen_ms", "cmdb": "Computer Name,Status,Owner,Updated", "ping": "ip_addr,Status,epoch", "agent": "FQDN,Agent Status,timestamp"}
		self.load(**{n: heads[n] + "\n" + "\n".join(rows) for n, rows in files.items()})
		self.assertTrue(self.linker.isSure())
		rows = self.run_()
		self.assertEqual(sum(f[1] for f in self.result.files), sum(len(r) for r in files.values()))
		byHost = {r["HostName"].lower().split("\\")[-1].split(".")[0]: r for r in rows if r["HostName"]}
		order = list(files)
		for i, machine in truth.items():
			named = {n for n in machine["last"] if n != "ping"}
			if not named:
				continue
			row = byHost["app%03d" % i]
			# a ping row can only be placed when the scan says whose address it is
			reachable = {n: v for n, v in machine["last"].items() if n != "ping" or "scan" in machine["last"]}
			self.assertEqual(row["Source file"].split(" + "), [n + ".csv" for n in order if n in reachable])
			statuses = {n: v for n, v in reachable.items() if n != "agent"}
			if statuses:
				self.assertEqual(row["Status"], max(statuses.values())[1])
			for n, (_, status) in statuses.items():
				self.assertEqual(row["Status (%d)" % (order.index(n) + 1)], status)


if __name__ == "__main__":
	unittest.main(verbosity=1)
