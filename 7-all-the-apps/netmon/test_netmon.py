"""Tests for the page code inside netmon.yaml. Nothing here talks to the router.

    python -m unittest discover 7-all-the-apps/netmon

The code is read out of the ConfigMap in netmon.yaml, so these test what actually gets deployed.
"""
import importlib.util
import pathlib
import tempfile
import unittest
from unittest import mock

import yaml

MANIFEST = pathlib.Path(__file__).parent.parent / "netmon.yaml"


def manifest_text(key):
    for doc in yaml.safe_load_all(MANIFEST.read_text(encoding="utf-8")):
        if doc and doc["kind"] == "ConfigMap" and doc["metadata"]["name"] == "code":
            return doc["data"][key]


def load():
    for doc in yaml.safe_load_all(MANIFEST.read_text(encoding="utf-8")):
        if doc and doc["kind"] == "ConfigMap" and doc["metadata"]["name"] == "code":
            source = doc["data"]["netmon.py"]
            break
    path = pathlib.Path(tempfile.mkdtemp()) / "netmon.py"
    path.write_text(source, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("netmon", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


n = load()

COLUMNS = ["proto", "port", "ip", "conns", "rx_bytes", "rx_pkts", "tx_bytes", "tx_pkts", "layer7"]
NLBW = {"columns": COLUMNS, "data": [
    ["TCP", 443, "10.10.101.66", 10, 5000, 1, 1000, 1, "HTTPS"],
    ["UDP", 443, "10.10.101.66", 5, 3000, 1, 500, 1, "QUIC"],
    ["TCP", 443, "10.10.101.120", 2, 100, 1, 50, 1, "HTTPS"],
    ["IP", 0, "10.10.101.120", 1, 10, 1, 10, 1, None],
]}
LEASES = "1797757025 aa:bb:cc:dd:ee:ff 10.10.101.66 desktop 01:aa\n1797757026 aa:bb:cc:dd:ee:00 10.10.101.120 * 01:aa\n"
VNSTAT = {"interfaces": [{"traffic": {"day": [
    {"date": {"year": 2026, "month": 12, "day": 18}, "rx": 100, "tx": 900},
    {"date": {"year": 2026, "month": 12, "day": 19}, "rx": 200, "tx": 800}]}}]}


class Parsing(unittest.TestCase):
    def test_names_skip_devices_without_one(self):
        self.assertEqual(n.names(LEASES), {"10.10.101.66": "desktop"})

    def test_summary_adds_up_per_device_and_kind(self):
        s = n.summarize(NLBW, {"10.10.101.66": "desktop"})
        first = s["devices"][0]
        self.assertEqual((first["ip"], first["name"], first["conns"], first["down"], first["up"]),
                         ("10.10.101.66", "desktop", 15, 8000, 1500))
        kinds = {k["kind"]: k for k in s["kinds"]}
        self.assertEqual(kinds["HTTPS"]["down"], 5100)
        self.assertIn("Other", kinds)  # traffic with no recognised kind still shows

    def test_biggest_first(self):
        s = n.summarize(NLBW, {})
        totals = [d["down"] + d["up"] for d in s["devices"]]
        self.assertEqual(totals, sorted(totals, reverse=True))

    def test_wan_and_lan_directions(self):
        self.assertEqual(n.daily(VNSTAT, True)[0], {"date": "2026-12-19", "down": 200, "up": 800})
        self.assertEqual(n.daily(VNSTAT, False)[0], {"date": "2026-12-19", "down": 800, "up": 200})

    def test_missing_interface_is_empty(self):
        self.assertEqual(n.daily(None, True), [])
        self.assertEqual(n.daily({"interfaces": []}, True), [])



class PageFile(unittest.TestCase):
    def test_the_javascript_is_valid(self):
        import re
        import shutil
        import subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        script = re.search(r"<script>(.*)</script>", manifest_text("page.html"), re.S).group(1)
        path = pathlib.Path(tempfile.mkdtemp()) / "page.js"
        path.write_text(script, encoding="utf-8")
        done = subprocess.run([node, "--check", str(path)], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_the_page_reads_only_what_the_api_sends(self):
        # The fields the page uses, as a contract: renaming one in the code must be noticed here.
        live = n.live_summary(Live().three(), {}, 1040)
        for key in ("ready", "series", "rate", "peak", "total", "open", "devices", "places", "span", "window", "interval", "device"):
            self.assertIn(key, live)
        for key in ("down", "up", "t"):
            self.assertIn(key, live["series"][0])
        for key in ("ip", "name", "conns", "down", "up", "spark"):
            self.assertIn(key, live["devices"][0])
        for key in ("remote", "kind", "extra", "ports", "who", "down", "up"):
            self.assertIn(key, live["places"][0])
        snap = n.snapshot(Snapshot().state(), live, 1040)
        for key in ("now", "updated", "notices", "windows", "month", "live"):
            self.assertIn(key, snap)
        for key in ("devices", "kinds", "wan", "lan", "total"):
            self.assertIn(key, snap["month"])


class Snapshot(unittest.TestCase):
    def state(self, nlbw=NLBW):
        raw = {"nlbw": nlbw, "vnstat": {"eth1": VNSTAT, "br-lan": None}, "leases": LEASES}
        return {"data": n.build(raw), "at": 1000.0, "error": None}

    def live(self, **extra):
        return {"ready": True, "error": None, "problems": [], "dns_error": None, **extra}

    def test_month_has_devices_names_kinds_and_days(self):
        m = n.snapshot(self.state(), self.live(), 1030)["month"]
        self.assertEqual(m["devices"][0]["name"], "desktop")
        self.assertEqual({k["kind"] for k in m["kinds"]}, {"HTTPS", "QUIC", "Other"})  # unrecognised traffic is not called "IP 0"
        self.assertEqual(m["wan"][0]["date"], "2026-12-19")
        self.assertEqual(m["lan"], [])
        self.assertEqual((m["total"]["down"], m["total"]["up"]), (8110, 1560))

    def test_one_device_gets_its_own_kinds_and_totals(self):
        m = n.snapshot(self.state(), self.live(), 1030, "10.10.101.120")["month"]
        self.assertEqual({k["kind"] for k in m["kinds"]}, {"HTTPS", "Other"})
        self.assertEqual((m["total"]["down"], m["total"]["up"]), (110, 60))
        self.assertEqual(len(m["devices"]), 2)  # the list itself stays whole, so you can pick another device

    def test_no_notices_when_all_is_well(self):
        self.assertEqual(n.snapshot(self.state(), self.live(), 1030)["notices"], [])

    def test_an_empty_counter_is_called_out(self):
        notices = n.snapshot(self.state({"columns": COLUMNS, "data": []}), self.live(), 1030)["notices"]
        self.assertTrue(any("nlbwmon restart" in x for x in notices))

    def test_router_down_says_why_and_how_old_the_numbers_are(self):
        state = self.state()
        state["error"] = "timed out"
        notices = n.snapshot(state, self.live(), 1000 + 3 * 3600)["notices"]
        self.assertIn("Can't read the router: timed out. The monthly numbers are from 3.0 hours ago.", notices)
        self.assertIsNotNone(n.snapshot(state, self.live(), 1000)["month"])  # the old numbers are still sent

    def test_before_the_first_answer(self):
        snap = n.snapshot({"error": "refused"}, {"ready": False, "error": None}, 1)
        self.assertIsNone(snap["month"])
        self.assertEqual(snap["notices"], ["Can't read the router: refused."])

    def test_live_problems_become_notices(self):
        live = self.live(error="no table", dns_error="no log", problems=["Bad: 'x' is not an address range"])
        notices = n.snapshot(self.state(), live, 1030)["notices"]
        self.assertEqual(len(notices), 3)
        self.assertTrue(any("connection table" in x for x in notices) and any("DNS log" in x for x in notices))

    def test_everything_is_json(self):
        import json
        json.dumps(n.snapshot(self.state(), self.live(), 1030))


TCP = ("ipv4     2 tcp      6 300 ESTABLISHED src=10.10.101.66 dst=93.184.216.34 sport=5000 dport=443 packets=5 bytes={up} "
       "src=93.184.216.34 dst=74.1.2.3 sport=443 dport=5000 packets=5 bytes={down} [ASSURED] mark=0 zone=0 use=2")
UDP = ("ipv4     2 udp      17 30 src=10.10.101.120 dst=8.8.8.8 sport=4000 dport=53 packets=1 bytes=70 "
       "src=8.8.8.8 dst=74.1.2.3 sport=53 dport=4000 packets=1 bytes=120 mark=0 zone=0 use=2")
LOCAL = ("ipv4     2 tcp      6 300 ESTABLISHED src=10.10.101.66 dst=10.10.101.210 sport=1 dport=2049 packets=1 bytes=9 "
         "src=10.10.101.210 dst=10.10.101.66 sport=2049 dport=1 packets=1 bytes=9 [ASSURED] mark=0 zone=0 use=2")
INBOUND = ("ipv4     2 tcp      6 300 ESTABLISHED src=45.33.32.156 dst=74.1.2.3 sport=1 dport=22 packets=1 bytes=9 "
           "src=74.1.2.3 dst=45.33.32.156 sport=22 dport=1 packets=1 bytes=9 [ASSURED] mark=0 zone=0 use=2")


class Live(unittest.TestCase):
    def table(self, up, down):
        return "\n".join([TCP.format(up=up, down=down), UDP, LOCAL, INBOUND, "garbage", ""])

    def test_only_home_to_internet_connections_count(self):
        flows = n.parse_conntrack(self.table(100, 900))
        self.assertEqual([(f["client"], f["remote"], f["proto"], f["port"]) for f in flows],
                         [("10.10.101.66", "93.184.216.34", "TCP", "443"), ("10.10.101.120", "8.8.8.8", "UDP", "53")])
        self.assertEqual((flows[0]["up"], flows[0]["down"]), (100, 900))

    def test_first_reading_is_only_a_starting_point(self):
        live = {}
        n.step_live(live, n.parse_conntrack(self.table(100, 900)), 1000)
        view = n.live_summary(live, {}, 1000)
        self.assertEqual(view["devices"], [])

    def test_growth_between_readings_is_what_moved(self):
        live = {}
        n.step_live(live, n.parse_conntrack(self.table(100, 900)), 1000)
        n.step_live(live, n.parse_conntrack(self.table(150, 1900)), 1020)
        view = n.live_summary(live, {"10.10.101.66": "desktop"}, 1020)
        d = view["devices"][0]
        self.assertEqual((d["name"], d["down"], d["up"], d["conns"]), ("desktop", 1000, 50, 1))
        self.assertEqual(view["places"][0]["remote"], "93.184.216.34")
        self.assertEqual(view["places"][0]["who"], "desktop")

    def test_a_reused_slot_does_not_go_negative(self):
        live = {}
        n.step_live(live, n.parse_conntrack(self.table(5000, 9000)), 1000)
        n.step_live(live, n.parse_conntrack(self.table(10, 20)), 1020)
        d = n.live_summary(live, {}, 1020)["devices"][0]
        self.assertEqual((d["down"], d["up"]), (20, 10))

    def test_old_readings_drop_out_of_the_window(self):
        live = {}
        n.step_live(live, n.parse_conntrack(self.table(0, 0)), 1000)
        n.step_live(live, n.parse_conntrack(self.table(10, 1000)), 1020)
        n.step_live(live, n.parse_conntrack(self.table(10, 1000)), 1020 + n.WINDOW + 40)
        self.assertEqual(n.live_summary(live, {}, 1400)["devices"], [])

    def test_not_ready_before_the_second_reading(self):
        live = {}
        self.assertFalse(n.live_summary(live, {}, 1)["ready"])
        n.step_live(live, n.parse_conntrack(self.table(100, 900)), 1000)
        self.assertEqual(n.live_summary(live, {}, 1000)["series"], [])

    def three(self, hosts=None):
        live = {}
        for t, (up, down) in ((1000, (0, 0)), (1020, (1000, 20000)), (1040, (1500, 30000))):
            n.step_live(live, n.parse_conntrack(self.table(up, down)), t)
        return live

    def test_every_reading_becomes_a_rate_in_bits_per_second(self):
        view = n.live_summary(self.three(), {}, 1040)
        self.assertEqual([p["t"] for p in view["series"]], [1020, 1040])
        # 20,000 bytes down over 20 s is 8,000 bit/s. The UDP flow never grows, so it adds nothing after the first reading.
        self.assertEqual(view["series"][0]["down"], 8000)
        self.assertEqual(view["series"][1]["down"], 4000)
        self.assertEqual(view["rate"]["down"], round((view["series"][0]["down"] + view["series"][1]["down"]) / 2))
        self.assertEqual(view["peak"]["down"], max(p["down"] for p in view["series"]))
        self.assertEqual(view["total"]["down"], 30000)

    def test_a_device_gets_its_own_chart_totals_and_places(self):
        view = n.live_summary(self.three(), {}, 1040, device="10.10.101.66")
        self.assertEqual(view["device"], "10.10.101.66")
        self.assertEqual(view["total"]["down"], 30000)
        self.assertEqual([p["remote"] for p in view["places"]], ["93.184.216.34"])
        self.assertEqual(view["open"], 1)
        self.assertEqual(view["devices"], n.live_summary(self.three(), {}, 1040)["devices"])  # the list of devices stays whole

    def test_each_device_has_a_small_trend(self):
        d = n.live_summary(self.three(), {}, 1040)["devices"][0]
        self.assertEqual(len(d["spark"]), 2)
        self.assertEqual(len(n.spark(list(range(100)))), 24)
        self.assertEqual(n.spark([1.4, 2.6]), [1, 3])

    def test_a_shorter_range_leaves_out_older_readings(self):
        live = self.three()
        self.assertEqual(len(n.live_summary(live, {}, 1040, window=300)["series"]), 2)
        self.assertEqual(len(n.live_summary(live, {}, 1040, window=30)["series"]), 2)
        self.assertEqual(len(n.live_summary(live, {}, 1040 + 29, window=30)["series"]), 1)

    def test_history_keeps_an_hour_and_the_biggest_places_per_reading(self):
        live = {}
        n.step_live(live, [], 0)
        for i in range(1, 400):
            n.step_live(live, n.parse_conntrack(self.table(i, i * 10)), i * 20)
        self.assertLessEqual(live["samples"][-1]["t"] - live["samples"][0]["t"], n.HISTORY)
        with mock.patch.object(n, "DEST_KEEP", 1):
            second = lambda up, down: TCP.format(up=up, down=down).replace("93.184.216.34", "93.184.216.99").replace("5000", "5001")
            before = {}
            n.step_live(before, n.parse_conntrack(self.table(0, 0) + "\n" + second(0, 0)), 0)
            n.step_live(before, n.parse_conntrack(self.table(10, 5000) + "\n" + second(10, 3000)), 20)
            kept = before["samples"][-1]
            self.assertEqual(list(kept["dest"]), ["93.184.216.34|443|TCP"])  # only the biggest place is remembered
            self.assertEqual(sum(v["down"] for v in kept["ip"].values()), 8000)  # but the device totals count both


class Serving(unittest.TestCase):
    def test_the_page_and_the_api_are_served(self):
        import http.client
        import json
        import threading
        from http.server import ThreadingHTTPServer
        page = pathlib.Path(tempfile.mkdtemp()) / "page.html"
        page.write_text("<!doctype html><title>x</title>", encoding="utf-8")
        server = ThreadingHTTPServer(("127.0.0.1", 0), n.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with mock.patch.object(n, "PAGE", str(page)), mock.patch.dict(n.STATE, {}, clear=True), mock.patch.dict(n.LIVE, {}, clear=True):
                def get(path):
                    c = http.client.HTTPConnection("127.0.0.1", server.server_address[1])
                    c.request("GET", path)
                    r = c.getresponse()
                    out = r.status, r.getheader("Content-Type"), r.read()
                    c.close()
                    return out
                self.assertEqual(get("/health")[0], 200)
                status, kind, body = get("/")
                self.assertEqual((status, kind.split(";")[0], body), (200, "text/html", b"<!doctype html><title>x</title>"))
                status, kind, body = get("/api?window=900&device=10.10.101.66")
                self.assertEqual((status, kind), (200, "application/json"))
                self.assertFalse(json.loads(body)["live"]["ready"])
                self.assertEqual(get("/api?window=nonsense&device=<script>")[0], 200)  # junk is ignored, not an error
                self.assertEqual(get("/nothing")[0], 404)
            with mock.patch.object(n, "PAGE", str(page.parent / "missing.html")):
                self.assertEqual(get("/")[0], 500)
        finally:
            server.shutdown()
            server.server_close()


class Ranges(unittest.TestCase):
    def ranges(self, text=None):
        path = None
        if text is not None:
            path = pathlib.Path(tempfile.mkdtemp()) / "ranges.json"
            path.write_text(text, encoding="utf-8")
        return n.load_ranges(str(path or pathlib.Path(tempfile.mkdtemp()) / "missing.json"))

    def test_common_ranges_name_well_known_addresses(self):
        r, bad = self.ranges()
        self.assertEqual(bad, [])
        self.assertEqual(n.label_for("17.253.119.202", r), "Apple")
        self.assertEqual(n.label_for("142.251.153.119", r), "Google")
        self.assertEqual(n.label_for("1.1.1.1", r), "Cloudflare DNS")
        self.assertIsNone(n.label_for("93.184.216.34", r))
        self.assertIsNone(n.label_for("not an address", r))

    def test_your_own_range_names_an_address(self):
        r, bad = self.ranges('{"My bank": ["93.184.216.0/24"]}')
        self.assertEqual(n.label_for("93.184.216.34", r), "My bank")

    def test_most_specific_wins_and_yours_beat_common_on_a_tie(self):
        r, _ = self.ranges('{"My Apple box": ["17.5.0.0/16"], "Mine": ["17.0.0.0/8"]}')
        self.assertEqual(n.label_for("17.5.1.1", r), "My Apple box")  # more specific than the /8
        self.assertEqual(n.label_for("17.9.1.1", r), "Mine")  # same size as Apple's /8, yours first

    def test_a_typo_skips_that_line_only_and_is_reported(self):
        r, bad = self.ranges('{"Good": ["93.184.216.0/24"], "Bad": ["93.184.216.0/99", "nonsense"]}')
        self.assertEqual(len(bad), 2)
        self.assertEqual(n.label_for("93.184.216.1", r), "Good")

    def test_a_broken_file_still_gives_the_common_ranges(self):
        r, bad = self.ranges("{not json")
        self.assertTrue(bad)
        self.assertEqual(n.label_for("17.1.1.1", r), "Apple")

    def test_named_ranges_collapse_into_one_row(self):
        live = {}
        apple = lambda ip, port, up, down: (
            f"ipv4     2 tcp      6 300 ESTABLISHED src=10.10.101.66 dst={ip} sport={port} dport=443 packets=5 bytes={up} "
            f"src={ip} dst=74.1.2.3 sport=443 dport={port} packets=5 bytes={down} [ASSURED] mark=0 zone=0 use=2")
        def table(k):
            return "\n".join([apple("17.253.119.202", 5000, 100 * k, 1000 * k), apple("17.57.144.13", 5001, 10 * k, 100 * k),
                              TCP.format(up=50 * k, down=500 * k)])
        n.step_live(live, n.parse_conntrack(table(1)), 1000)
        n.step_live(live, n.parse_conntrack(table(2)), 1020)
        r, _ = self.ranges()
        places = n.live_summary(live, {}, 1020, r)["places"]
        apple_row = next(p for p in places if p["remote"] == "Apple")
        self.assertEqual(apple_row["kind"], "range")
        self.assertEqual((apple_row["down"], apple_row["up"]), (1100, 110))
        other = next(p for p in places if p["remote"] == "93.184.216.34")
        self.assertEqual(other["kind"], "ip")
        self.assertEqual(other["ports"], "TCP 443")


def dns_answer(name_labels, addresses):
    """A DNS answer in wire form, base64, the way AdGuard Home stores it: one question, then A records that point
    back at the question's name."""
    import base64
    import ipaddress
    import struct
    name = b"".join(bytes([len(x)]) + x.encode() for x in name_labels) + b"\0"
    out = struct.pack(">HHHHHH", 1, 0x8180, 1, len(addresses), 0, 0) + name + struct.pack(">HH", 1, 1)
    for address in addresses:
        out += b"\xc0\x0c" + struct.pack(">HHIH", 1, 1, 60, 4) + ipaddress.IPv4Address(address).packed
    return base64.b64encode(out).decode()


def log_line(host, addresses, client="10.10.101.66"):
    import json
    return json.dumps({"T": "2026-12-20T00:00:00Z", "QH": host + ".", "QT": "A", "IP": client,
                       "Answer": dns_answer(host.split("."), addresses)})


class DnsNames(unittest.TestCase):
    def test_reads_addresses_out_of_an_answer(self):
        self.assertEqual(n.dns_addresses(dns_answer(["a", "example", "com"], ["93.184.216.34", "93.184.216.35"])),
                         ["93.184.216.34", "93.184.216.35"])

    def test_junk_gives_no_addresses(self):
        for junk in ("", "!!!", "AAAA", None):
            self.assertEqual(n.dns_addresses(junk), [])

    def test_learns_names_and_skips_a_cut_off_first_line(self):
        known = {}
        text = '"half a line","Answer":"x"}\n' + log_line("chatgpt.com", ["104.18.32.47"]) + "\n" + log_line("api.telegram.org", ["149.154.166.110"]) + "\n"
        n.learn_names(text, known)
        self.assertEqual(known, {"104.18.32.47": "chatgpt.com", "149.154.166.110": "api.telegram.org"})

    def test_newest_answer_wins(self):
        known = {}
        n.learn_names(log_line("old.example.com", ["1.2.3.4"]) + "\n" + log_line("new.example.com", ["1.2.3.4"]), known)
        self.assertEqual(known["1.2.3.4"], "new.example.com")

    def test_old_pairs_are_forgotten_past_the_limit(self):
        known = {}
        with mock.patch.object(n, "DNS_KEEP", 2):
            n.learn_names("\n".join(log_line(f"h{i}.example.com", [f"1.2.3.{i}"]) for i in range(1, 5)), known)
        self.assertEqual(list(known.values()), ["h3.example.com", "h4.example.com"])


class Naming(unittest.TestCase):
    def places(self, ranges_text, dns, remotes):
        live = {}
        def table(k):
            return "\n".join(
                f"ipv4     2 tcp      6 300 ESTABLISHED src=10.10.101.66 dst={ip} sport={5000 + i} dport=443 packets=5 bytes={100 * k} "
                f"src={ip} dst=74.1.2.3 sport=443 dport={5000 + i} packets=5 bytes={1000 * k} [ASSURED] mark=0 zone=0 use=2"
                for i, ip in enumerate(remotes))
        n.step_live(live, n.parse_conntrack(table(1)), 1000)
        n.step_live(live, n.parse_conntrack(table(2)), 1020)
        path = pathlib.Path(tempfile.mkdtemp()) / "r.json"
        path.write_text(ranges_text, encoding="utf-8")
        ranges, _ = n.load_ranges(str(path))
        return n.live_summary(live, {}, 1020, ranges, dns)["places"]

    def test_addresses_with_one_name_become_one_row(self):
        dns = {"93.184.216.34": "cdn.example.com", "93.184.216.35": "cdn.example.com"}
        rows = self.places("{}", dns, ["93.184.216.34", "93.184.216.35"])
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["remote"], rows[0]["kind"], rows[0]["extra"]), ("cdn.example.com", "dns", "93.184.216.34 +1"))
        self.assertEqual(rows[0]["down"], 2000)

    def test_a_name_beats_a_built_in_range_but_not_your_own(self):
        dns = {"17.253.119.202": "gsp-ssl.ls.apple.com"}
        self.assertEqual(self.places("{}", dns, ["17.253.119.202"])[0]["remote"], "gsp-ssl.ls.apple.com")
        self.assertEqual(self.places('{"My Apple": ["17.253.0.0/16"]}', dns, ["17.253.119.202"])[0]["remote"], "My Apple")

    def test_built_in_range_and_bare_address_when_there_is_no_name(self):
        self.assertEqual(self.places("{}", {}, ["17.253.119.202"])[0]["remote"], "Apple")
        self.assertEqual(self.places("{}", {}, ["93.184.216.34"])[0]["remote"], "93.184.216.34")


if __name__ == "__main__":
    unittest.main()
