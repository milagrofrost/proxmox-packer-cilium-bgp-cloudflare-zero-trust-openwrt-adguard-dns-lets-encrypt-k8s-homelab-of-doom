"""Tests for the page code inside netmon.yaml. Nothing here talks to the router.

    python -m unittest discover 7-all-the-apps/netmon

The code is read out of the ConfigMap in netmon.yaml, so these test what actually gets deployed.
"""
import importlib.util
import json
import pathlib
import struct
import tempfile
import unittest
from collections import deque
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
        for key in ("ip", "name", "about", "conns", "down", "up", "spark"):
            self.assertIn(key, live["devices"][0])
        for key in ("remote", "kind", "extra", "app", "ports", "who", "down", "up"):
            self.assertIn(key, live["places"][0])
        for key in ("apps", "apps_ready", "apps_error"):
            self.assertIn(key, live)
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


def load_tally():
    path = pathlib.Path(__file__).parent / "router" / "netify-tally.py"
    spec = importlib.util.spec_from_file_location("netify_tally", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


nt = load_tally()


def netify_flow(digest, app="Unknown", protocol="HTTP/S", name=None, ip="10.10.101.66", remote="93.184.216.34", other_type="remote"):
    return {"type": "flow", "flow": {"digest": digest, "detected_application_name": app, "detected_protocol_name": protocol,
                                     "host_server_name": name, "local_ip": ip, "other_ip": remote, "other_type": other_type}}


def netify_stats(digest, down, up, kind="flow_stats"):
    return {"type": kind, "flow": {"digest": digest, "other_bytes": down, "local_bytes": up}}


class RouterTally(unittest.TestCase):
    def test_names_for_what_was_seen(self):
        self.assertEqual(nt.pretty("netify.apple-itunes"), "Apple (iTunes)")
        self.assertEqual(nt.pretty("netify.amazon"), "Amazon")
        self.assertEqual(nt.pretty("netify.some-new_app"), "Some New App")
        self.assertEqual(nt.site("www.google.com"), "google.com")
        self.assertEqual(nt.site("a.b.plex.direct"), "plex.direct")
        self.assertEqual(nt.site("news.bbc.co.uk"), "bbc.co.uk")
        self.assertIsNone(nt.site("1.2.3.4"))
        self.assertIsNone(nt.site("localhost"))

    def test_a_connection_is_called_its_app_else_its_site_else_its_protocol(self):
        self.assertEqual(nt.describe(netify_flow("a", app="netify.amazon", name="api.amazon.com")["flow"]), ("Amazon", "app", "api.amazon.com"))
        self.assertEqual(nt.describe(netify_flow("b", name="x.plex.direct")["flow"]), ("plex.direct", "site", "x.plex.direct"))
        self.assertEqual(nt.describe(netify_flow("c", protocol="QUIC")["flow"]), ("QUIC", "protocol", None))

    def test_a_dns_lookup_is_not_traffic_to_the_name_it_asked_for(self):
        label, kind, name = nt.describe(netify_flow("d", protocol="DNS", name="www.google.com")["flow"])
        self.assertEqual((label, kind, name), ("DNS", "protocol", None))
        tally = nt.Tally()
        tally.feed(netify_flow("d", protocol="DNS", name="www.google.com", remote="1.1.1.1"))
        self.assertNotIn("1.1.1.1", tally.names)

    def test_stream_is_split_even_when_it_arrives_in_pieces(self):
        one, two = json.dumps({"type": "a"}).encode(), json.dumps({"type": "b", "n": 1}).encode()
        stream = b'{"length": %d}\n%s\n{"length": %d}\n%s\n' % (len(one), one, len(two), two)
        found, rest = nt.objects(stream)
        self.assertEqual([o["type"] for o in found], ["a", "b"])
        part, rest = nt.objects(stream[:len(stream) - 5])
        self.assertEqual([o["type"] for o in part], ["a"])
        found, rest = nt.objects(rest + stream[len(stream) - 5:])
        self.assertEqual([o["type"] for o in found], ["b"])
        self.assertEqual(nt.objects(b"garbage\n" + stream)[0][0]["type"], "a")  # a bad line is skipped, not fatal

    def test_bytes_are_counted_per_device_and_label(self):
        tally = nt.Tally()
        tally.feed(netify_flow("x", app="netify.amazon", name="api.amazon.com"))
        tally.feed(netify_flow("y", app="netify.amazon", name="api.amazon.com", ip="10.10.101.120", remote="3.3.3.3"))
        tally.feed(netify_stats("x", 1000, 100))
        tally.feed(netify_stats("x", 500, 50))
        tally.feed(netify_stats("y", 7, 3, "flow_purge"))
        self.assertEqual(tally.apps["10.10.101.66|Amazon"][:2], [1500, 150])
        self.assertEqual(tally.apps["10.10.101.120|Amazon"][:2], [7, 3])
        self.assertNotIn("y", tally.flows)  # a closed connection is forgotten
        self.assertEqual(tally.names["93.184.216.34"], ["api.amazon.com", "Amazon", tally.names["93.184.216.34"][2], "app"])

    def test_bytes_of_a_connection_opened_before_we_started_are_kept_apart(self):
        tally = nt.Tally()
        tally.feed(netify_stats("old", 900, 100))
        self.assertEqual((tally.apps, tally.unmatched), ({}, 1000))

    def test_local_connections_are_ignored(self):
        tally = nt.Tally()
        tally.feed(netify_flow("l", other_type="local", remote="10.10.101.210"))
        tally.feed(netify_stats("l", 5, 5))
        self.assertEqual(tally.apps, {})

    def test_the_document_netmon_reads(self):
        now = [1000.0]
        tally = nt.Tally(now=lambda: now[0])
        tally.feed(netify_flow("x", app="netify.gmail", name="imap.gmail.com"))
        tally.feed(netify_stats("x", 10, 5))
        doc = json.loads(json.dumps(tally.document()))
        self.assertEqual(doc["apps"], {"10.10.101.66|Gmail": [10, 5, "app"]})
        self.assertEqual(doc["names"], {"93.184.216.34": ["imap.gmail.com", "Gmail", "app"]})
        self.assertEqual((doc["since"], doc["t"]), (1000, 1000))

    def test_silent_connections_and_old_names_are_forgotten(self):
        now = [0.0]
        tally = nt.Tally(now=lambda: now[0])
        tally.feed(netify_flow("x", name="a.example.org"))
        now[0] = nt.FORGET_AFTER + 1
        tally.feed(netify_flow("fresh", name="b.example.org", remote="5.5.5.5"))
        tally.tidy()
        self.assertEqual(list(tally.flows), ["fresh"])
        with mock.patch.object(nt, "NAMES_KEEP", 1):
            tally.tidy()
        self.assertEqual(list(tally.names), ["5.5.5.5"])

    def test_the_file_is_replaced_whole(self):
        path = pathlib.Path(tempfile.mkdtemp()) / "sub" / "netify.json"
        nt.write({"a": 1}, str(path))
        self.assertEqual(json.loads(path.read_text()), {"a": 1})
        self.assertFalse(path.with_suffix(".json.tmp").exists())


class Apps(unittest.TestCase):
    def doc(self, down, up, since=100):
        return {"since": since, "unmatched": 0, "names": {"93.184.216.34": ["api.amazon.com", "Amazon", "app"]},
                "apps": {"10.10.101.66|Amazon": [down, up, "app"], "10.10.101.120|plex.direct": [down * 2, up, "site"]}}

    def run_three(self):
        live = {}
        n.step_apps(live, self.doc(0, 0), 1000)
        n.step_apps(live, self.doc(1000, 100), 1020)
        n.step_apps(live, self.doc(1600, 160), 1040)
        return live

    def test_growth_between_readings_is_what_moved(self):
        live = self.run_three()
        self.assertEqual([s["t"] for s in live["app_samples"]], [1020, 1040])
        self.assertEqual(live["app_samples"][1]["apps"]["10.10.101.66|Amazon"], [600, 60, "app"])

    def test_the_first_reading_and_a_restarted_tally_are_only_starting_points(self):
        live = {}
        n.step_apps(live, self.doc(5000, 500), 1000)
        self.assertEqual(len(live["app_samples"]), 0)
        n.step_apps(live, self.doc(10, 1, since=200), 1020)  # totals started again: no negative traffic
        self.assertEqual(len(live["app_samples"]), 0)
        n.step_apps(live, self.doc(110, 11, since=200), 1040)
        self.assertEqual(live["app_samples"][0]["apps"]["10.10.101.66|Amazon"], [100, 10, "app"])

    def test_apps_for_a_window_and_a_device(self):
        live = self.run_three()
        view = n.live_summary({**live, "ready": True, "samples": deque(), "conns": {}, "since": 1000}, {"10.10.101.120": "nas"}, 1040)
        self.assertEqual([a["app"] for a in view["apps"]], ["plex.direct", "Amazon"])  # biggest first
        self.assertEqual(view["apps"][0]["who"], "nas")
        self.assertTrue(view["apps_ready"])
        only = n.live_summary({**live, "ready": True, "samples": deque(), "conns": {}, "since": 1000}, {}, 1040, device="10.10.101.66")
        self.assertEqual([a["app"] for a in only["apps"]], ["Amazon"])
        self.assertEqual((only["apps"][0]["down"], only["apps"][0]["up"]), (1600, 160))
        short = n.live_summary({**live, "ready": True, "samples": deque(), "conns": {}, "since": 1000}, {}, 1040 + 15, window=30)
        self.assertEqual(short["apps"][0]["down"], 1200)  # only the newest reading is inside 30 seconds

    def test_netify_names_beat_dns_names_and_tag_the_app(self):
        live = Live().three()
        live.update(netify_names={"93.184.216.34": ["api.amazon.com", "Amazon", "app"]})
        place = n.live_summary(live, {}, 1040, dns={"93.184.216.34": "guess.example.net"})["places"][0]
        self.assertEqual((place["remote"], place["kind"], place["app"]), ("api.amazon.com", "dns", "Amazon"))
        live.update(netify_names={"93.184.216.34": ["x.plex.direct", "plex.direct", "site"]})
        place = n.live_summary(live, {}, 1040)["places"][0]
        self.assertEqual((place["remote"], place["app"]), ("x.plex.direct", None))  # a site is not an app

    def test_without_the_tally_the_page_still_works_and_says_so(self):
        live = Live().three()
        view = n.live_summary(live, {}, 1040)
        self.assertEqual((view["apps"], view["apps_ready"]), ([], False))
        live["netify_error"] = "not found"
        view = n.live_summary(live, {}, 1040)
        notices = n.snapshot(Snapshot().state(), view, 1040)["notices"]
        self.assertTrue(any("app names" in x and "not found" in x for x in notices))


def load_facts():
    path = pathlib.Path(__file__).parent / "router" / "device-facts.py"
    spec = importlib.util.spec_from_file_location("device_facts", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


df = load_facts()


def dns_name_bytes(name):
    return b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\x00"


def dns_record(owner, rtype, data):
    return dns_name_bytes(owner) + struct.pack("!HHIH", rtype, 1, 120, len(data)) + data


def mdns_answer(records):
    return struct.pack("!HHHHHH", 0, 0x8400, 0, len(records), 0, 0) + b"".join(records)


def udp_frame(payload, sport, dport, mac="aa:bb:cc:00:11:22", ip="10.10.101.50", vlan=False):
    udp = struct.pack("!HHHH", sport, dport, 8 + len(payload), 0) + payload
    packet = bytes([0x45, 0]) + struct.pack("!HHHBBH", 20 + len(udp), 0, 0, 64, 17, 0) + bytes(map(int, ip.split("."))) + bytes([224, 0, 0, 251]) + udp
    src = bytes.fromhex(mac.replace(":", ""))
    return (b"\x01\x00\x5e\x00\x00\xfb" + src + (b"\x81\x00\x00\x01" if vlan else b"") + b"\x08\x00" + packet)


def dhcp_request(host=None, vendor=None, fp=(1, 3, 6)):
    options = b"\x35\x01\x03"
    if host:
        options += bytes([12, len(host)]) + host.encode()
    if vendor:
        options += bytes([60, len(vendor)]) + vendor.encode()
    options += bytes([55, len(fp)]) + bytes(fp) + b"\xff"
    return b"\x01\x01\x06\x00" + b"\x00" * 232 + b"\x63\x82\x53\x63" + options


class DeviceListener(unittest.TestCase):
    def feed(self, facts, payload, sport, dport, **kw):
        facts.feed(udp_frame(payload, sport, dport, **kw))

    def test_an_mdns_answer_gives_name_services_and_model(self):
        txt = b"".join(bytes([len(x)]) + x for x in (b"am=AppleTV3,2", b"fn=Living Room"))
        answer = mdns_answer([
            dns_record("Living-Room-Apple-TV.local", 1, bytes([10, 10, 101, 50])),
            dns_record("_airplay._tcp.local", 12, dns_name_bytes("Living Room._airplay._tcp.local")),
            dns_record("Living Room._airplay._tcp.local", 16, txt)])
        facts = df.Facts()
        self.feed(facts, answer, 5353, 5353)
        d = facts.devices["aa:bb:cc:00:11:22"]
        self.assertEqual((d["host"], d["model"], d["friendly"], d["ip"]), ("Living-Room-Apple-TV", "AppleTV3,2", "Living Room", "10.10.101.50"))
        self.assertEqual(d["services"], {"_airplay._tcp": "Living Room"})

    def test_a_shared_printer_does_not_make_the_computer_a_printer(self):
        answer = mdns_answer([dns_record("Zebra._printer._tcp.local", 16, bytes([22]) + b"ty=Zebra Label Printer")])
        facts = df.Facts()
        self.feed(facts, answer, 5353, 5353)
        d = facts.devices["aa:bb:cc:00:11:22"]
        self.assertEqual((d["model"], d["printer"]), (None, "Zebra Label Printer"))

    def test_a_question_says_nothing_about_the_asker(self):
        question = struct.pack("!HHHHHH", 0, 0, 1, 0, 0, 0) + dns_name_bytes("_airplay._tcp.local") + struct.pack("!HH", 12, 1)
        facts = df.Facts()
        self.feed(facts, question, 5353, 5353)
        self.assertEqual(facts.devices["aa:bb:cc:00:11:22"]["services"], {})

    def test_compressed_names_and_garbage(self):
        base = struct.pack("!HHHHHH", 0, 0x8400, 0, 2, 0, 0)
        first = dns_record("host.local", 1, bytes([10, 0, 0, 1]))
        pointer = b"\xc0" + bytes([12])  # points at "host.local" in the first record
        second = pointer + struct.pack("!HHIH", 28, 1, 120, 16) + b"\x00" * 16
        self.assertEqual(df.mdns_facts(base + first + second)["host"], "host")
        self.assertEqual(df.mdns_facts(b"\x00\x01")["host"], None)
        self.assertEqual(df.mdns_facts(base + b"\xc0\xc0")["host"], None)  # a pointer loop is not followed forever

    def test_ssdp_notify_and_vlan_tagged_frames(self):
        notify = b"NOTIFY * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nNT: upnp:rootdevice\r\nSERVER: Linux/4.9 UPnP/1.0 Roku/9.4\r\n\r\n"
        facts = df.Facts()
        self.feed(facts, notify, 1900, 1900, vlan=True)
        d = facts.devices["aa:bb:cc:00:11:22"]
        self.assertEqual((d["ssdp"], d["ssdp_type"]), ("Linux/4.9 UPnP/1.0 Roku/9.4", "upnp:rootdevice"))

    def test_dhcp_request_gives_host_vendor_and_a_system_guess(self):
        facts = df.Facts()
        self.feed(facts, dhcp_request("Pixel-8", "android-dhcp-14", (1, 3, 6, 15)), 68, 67, ip="0.0.0.0")
        d = facts.devices["aa:bb:cc:00:11:22"]
        self.assertEqual((d["dhcp_host"], d["dhcp_vendor"], d["dhcp_fp"], d["os"]), ("Pixel-8", "android-dhcp-14", "1,3,6,15", "Android 14"))

    def test_system_guesses_are_cautious(self):
        self.assertEqual(df.guess_os(None, "MSFT 5.0"), "Windows")
        self.assertEqual(df.guess_os("1,121,3,6,15,119,252,95,44,46", None), "Apple (iOS or macOS)")
        self.assertIsNone(df.guess_os("1,3,6", None))
        self.assertIsNone(df.dhcp_facts(b"\x02" + b"\x00" * 300))  # a server's reply is not a client's request

    def test_the_capture_stream_is_split_into_packets(self):
        one, two = udp_frame(b"x", 1, 2), udp_frame(b"yy", 1, 2)
        record = lambda p: struct.pack("<IIII", 0, 0, len(p), len(p)) + p
        stream = record(one) + record(two)
        packets, rest = df.pcap_records(stream[:-3])
        self.assertEqual((packets, rest), ([one], record(two)[:-3]))
        with self.assertRaises(ValueError):
            df.pcap_records(struct.pack("<IIII", 0, 0, 10**6, 10**6) + b"junk")

    def test_the_file_survives_a_restart_and_a_bad_file_is_ignored(self):
        facts = df.Facts()
        self.feed(facts, dhcp_request("kept"), 68, 67)
        path = pathlib.Path(tempfile.mkdtemp()) / "keep.json"
        df.write(facts.document(), str(path))
        self.assertEqual(df.load(str(path))["aa:bb:cc:00:11:22"]["dhcp_host"], "kept")
        path.write_text("not json")
        self.assertEqual(df.load(str(path)), {})
        self.assertEqual(df.load(str(path) + ".missing"), {})

    def test_the_list_of_devices_has_a_limit(self):
        facts = df.Facts()
        with mock.patch.object(df, "MAX_DEVICES", 1):
            self.feed(facts, dhcp_request("a"), 68, 67, mac="aa:bb:cc:00:11:01")
            self.feed(facts, dhcp_request("b"), 68, 67, mac="aa:bb:cc:00:11:02")
        self.assertEqual(list(facts.devices), ["aa:bb:cc:00:11:01"])


class Describing(unittest.TestCase):
    FACTS = {"28:f0:76:3b:96:a2": {"ip": "10.10.101.141", "host": "frosts-iMac", "model": "iMac16,2", "services": {"_smb._tcp": "x"}},
             "3c:2a:f4:5a:52:43": {"ip": "10.10.101.12", "host": "BRN3C2AF45A5243", "printer": "Brother HL-3170CDW series",
                                   "services": {"_printer._tcp": "", "_ipp._tcp": ""}},
             "5c:f9:38:bf:6a:2c": {"ip": "10.10.101.186", "host": "Living-Room-Apple-TV", "model": "AppleTV3,2", "services": {"_airplay._tcp": ""}},
             "aa:aa:aa:00:00:01": {"ip": "10.10.101.60", "os": "Android 14", "dhcp_host": "Pixel-8", "services": {}},
             "10:b4:1d:f5:96:74": {"ip": "10.10.101.194", "ssdp": "Linux/3.14 UPnP/1.0 Sonos/70.3", "services": {}}}
    DATA = {"hosts": {"10.10.101.141": "frosts-iMac"}, "macs": {"10.10.101.141": "28:f0:76:3b:96:a2", "10.10.101.253": "bc:24:11:87:9d:23",
                                                                   "10.10.101.177": "aa:4e:c7:de:60:9f"}}

    def test_models_kinds_and_systems_become_a_short_description(self):
        info = n.describe_devices(self.DATA, self.FACTS, {})
        self.assertEqual(info["10.10.101.141"]["about"], "iMac (iMac16,2)")
        self.assertEqual(info["10.10.101.12"]["about"], "Printer (Brother HL-3170CDW series)")
        self.assertEqual(info["10.10.101.186"]["about"], "Apple TV (AppleTV3,2)")
        self.assertEqual(info["10.10.101.60"]["about"], "Android 14 · random MAC")
        self.assertEqual(info["10.10.101.194"]["about"], "Linux (UPnP)")
        self.assertEqual(info["10.10.101.253"]["about"], "Proxmox VM")
        self.assertEqual(info["10.10.101.177"]["about"], "random MAC")

    def test_names_come_from_the_lease_then_what_it_announced(self):
        info = n.describe_devices(self.DATA, self.FACTS, {})
        self.assertEqual(info["10.10.101.141"]["name"], "frosts-iMac")           # lease
        self.assertEqual(info["10.10.101.186"]["name"], "Living-Room-Apple-TV")  # announced, no lease name
        self.assertEqual(info["10.10.101.60"]["name"], "Pixel-8")                # DHCP request host name
        self.assertEqual(info["10.10.101.253"]["name"], "")

    def test_your_labels_beat_everything_by_address_or_mac(self):
        labels, problems = n.load_labels(self.write_labels({
            "10.10.101.141": {"name": "Desk iMac", "note": "Matt's"}, "AA:AA:AA:00:00:01": "Spare phone",
            "10.10.101.200": "Not on the network yet"}))
        self.assertEqual(problems, [])
        info = n.describe_devices(self.DATA, self.FACTS, labels)
        self.assertEqual((info["10.10.101.141"]["name"], info["10.10.101.141"]["about"]), ("Desk iMac", "Matt's · iMac (iMac16,2)"))
        self.assertEqual(info["10.10.101.60"]["name"], "Spare phone")
        self.assertEqual(info["10.10.101.200"]["name"], "Not on the network yet")

    def write_labels(self, content):
        path = pathlib.Path(tempfile.mkdtemp()) / "devices.json"
        path.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")
        return str(path)

    def test_bad_label_entries_are_skipped_and_reported(self):
        labels, problems = n.load_labels(self.write_labels({"nonsense": "x", "10.10.101.5": {"colour": "red"}, "10.10.101.6": "ok", "10.10.101.7": 5}))
        self.assertEqual(list(labels), ["10.10.101.6"])
        self.assertEqual(len(problems), 3)
        self.assertEqual(n.load_labels(self.write_labels("[1, 2"))[0], {})
        self.assertIn("device labels file", n.load_labels(self.write_labels("[1, 2"))[1][0])
        self.assertEqual(n.load_labels("/nonexistent/devices.json"), ({}, []))  # no file is fine, it is optional

    def test_arp_and_lease_addresses(self):
        arp = ("IP address       HW type     Flags       HW address            Mask     Device\n"
               "10.10.101.253    0x1         0x2         bc:24:11:87:9d:23     *        br-lan\n"
               "10.10.101.99     0x1         0x0         00:00:00:00:00:00     *        br-lan\n")
        self.assertEqual(n.arp_macs(arp), {"10.10.101.253": "bc:24:11:87:9d:23"})
        leases = "1797757025 AA:BB:CC:DD:EE:FF 10.10.101.66 desktop 01:aa\n"
        self.assertEqual(n.lease_macs(leases), {"10.10.101.66": "aa:bb:cc:dd:ee:ff"})
        raw = {"nlbw": NLBW, "vnstat": {}, "leases": leases, "arp": arp}
        self.assertEqual(n.build(raw)["macs"], {"10.10.101.253": "bc:24:11:87:9d:23", "10.10.101.66": "aa:bb:cc:dd:ee:ff"})

    def test_the_page_gets_names_and_descriptions_everywhere(self):
        info = n.describe_devices(self.DATA, self.FACTS, {})
        state = Snapshot().state()
        live = n.live_summary(Live().three(), {"10.10.101.66": "Desk"}, 1040, abouts={"10.10.101.66": "a PC"})
        self.assertEqual((live["devices"][0]["name"], live["devices"][0]["about"]), ("Desk", "a PC"))
        info["10.10.101.66"] = {"name": "Desk", "about": "a PC", "mac": ""}
        month = n.snapshot(state, live, 1040, info=info)["month"]["devices"]
        self.assertEqual({d["ip"]: (d["name"], d["about"]) for d in month}["10.10.101.66"], ("Desk", "a PC"))

    def test_notices_for_the_listener_and_the_labels(self):
        live = {"ready": True, "error": None, "problems": [], "dns_error": None, "facts_error": "gone", "label_problems": ["'x' is odd"]}
        notices = n.snapshot(Snapshot().state(), live, 1040)["notices"]
        self.assertTrue(any("announce" in x and "gone" in x for x in notices))
        self.assertIn("Ignored in your device labels: 'x' is odd", notices)


class History(unittest.TestCase):
    NOW = 1_800_000_000.0  # 2027-01-15 08:00 UTC

    def store(self, directory=None, now=None):
        clock = [now or self.NOW]
        store = n.Store(directory or tempfile.mkdtemp(), now=lambda: clock[0])
        store.namer = lambda remote: ["host.example", "Plex", "app"] if remote == "1.2.3.4" else None
        return store, clock

    def record(self, store, hours, every=20, down=1000):
        t = self.NOW - hours * 3600
        while t < self.NOW:
            store.add_live({"t": t, "dt": every, "ip": {"10.0.0.1": {"down": down, "up": 100}, "10.0.0.2": {"down": 50, "up": 5}},
                            "dest": {"1.2.3.4|443|TCP": {"down": down - 100, "up": 90, "who": {"10.0.0.1": [down - 100, 90]}},
                                     "5.6.7.8|80|TCP": {"down": 10, "up": 1, "who": {"10.0.0.2": [10, 1]}}}})
            store.add_apps({"t": t, "dt": every, "apps": {"10.0.0.1|Plex": [down - 100, 90, "app"], "10.0.0.2|Other": [50, 5, "protocol"]}})
            t += every
        store.flush()

    def live(self, **extra):
        return {"ready": True, "samples": deque(), "app_samples": deque(), "conns": {}, "since": self.NOW - 100, **extra}

    def test_totals_are_written_per_five_minutes_in_a_file_per_day(self):
        store, _ = self.store()
        self.record(store, 1)
        files = sorted(p.name for p in pathlib.Path(store.dir).iterdir())
        self.assertEqual(files, ["2027-01-15.jsonl"])
        lines = [json.loads(line) for line in (pathlib.Path(store.dir) / files[0]).read_text().splitlines()]
        self.assertEqual(len(lines), 12)
        self.assertEqual(lines[0]["ip"]["10.0.0.1"], [15000, 1500])  # 15 readings of 1000 down, 100 up
        self.assertEqual(lines[0]["names"], {"1.2.3.4": ["host.example", "Plex", "app"]})

    def test_only_the_busiest_places_are_kept_per_bucket(self):
        store, _ = self.store()
        with mock.patch.object(n, "STORE_DEST", 1):
            self.record(store, 1)
        self.assertEqual(list(store.records(self.NOW - 600, self.NOW)[0]["dest"]), ["1.2.3.4|443|TCP"])

    def test_a_range_of_hours_is_read_back_from_the_stored_totals(self):
        store, _ = self.store()
        self.record(store, 3)
        out = n.live_summary(self.live(), {}, self.NOW, window=3 * 3600, store=store)
        self.assertEqual(out["total"], {"down": 567000, "up": 56700})  # 540 readings of 1,050 down and 105 up
        self.assertEqual((out["covered"], out["start"], out["end"]), (10800, round(self.NOW - 10800), round(self.NOW)))
        self.assertEqual(out["average"], {"down": 420, "up": 42})
        self.assertEqual([a["app"] for a in out["apps"]], ["Plex", "Other"])
        self.assertEqual(out["places"][0]["remote"], "host.example")
        self.assertEqual(out["open"], 0)  # a range that ends now still has connections open now

    def test_a_past_range_by_dates(self):
        store, _ = self.store()
        self.record(store, 3)
        start, end = self.NOW - 2 * 3600, self.NOW - 3600
        out = n.live_summary(self.live(), {}, self.NOW, start=start, end=end, store=store)
        self.assertEqual(out["total"]["down"], 189000)  # one hour of 180 readings
        self.assertIsNone(out["open"])
        self.assertTrue(all(start <= p["t"] <= end for p in out["series"]))

    def test_device_and_app_filters(self):
        store, _ = self.store()
        self.record(store, 1)
        mine = self.live(since=self.NOW + 1)  # this run began after the stored hour, so all of it counts
        out = n.live_summary(mine, {}, self.NOW, window=3600, store=store, device="10.0.0.2")
        self.assertEqual(out["total"], {"down": 9000, "up": 900})
        self.assertEqual([x["remote"] for x in out["places"]], ["5.6.7.8"])
        out = n.live_summary(mine, {}, self.NOW, window=3600, store=store, app="Plex")
        self.assertEqual(out["total"], {"down": 162000, "up": 16200})
        self.assertEqual([d["ip"] for d in out["devices"]], ["10.0.0.1"])
        self.assertEqual([p["remote"] for p in out["places"]], ["host.example"])  # only places whose app is Plex
        self.assertIsNone(out["open"])  # open connections are not counted per app
        self.assertEqual(out["devices_total"], 1)

    def test_the_chart_never_gets_more_than_the_limit(self):
        store, _ = self.store()
        self.record(store, 48, every=300)
        out = n.live_summary(self.live(), {}, self.NOW, window=48 * 3600, store=store)
        self.assertLessEqual(len(out["series"]), n.POINTS)
        self.assertEqual(out["total"]["down"], 48 * 12 * 1050)
        # the rate of a bigger step is still bytes over the seconds covered, not a sum of rates
        self.assertEqual(out["series"][0]["down"], round(1050 * 8 / 300))

    def test_long_ranges_come_from_hourly_totals_and_give_the_same_sums(self):
        store, _ = self.store()
        self.record(store, 72, every=300)
        raw = n.live_summary(self.live(), {}, self.NOW, window=2 * 86400, store=store)
        hourly = n.live_summary(self.live(), {}, self.NOW, window=3 * 86400, store=store)
        self.assertEqual(raw["total"]["down"], 2 * 288 * 1050)
        self.assertEqual(hourly["total"]["down"], 3 * 288 * 1050)
        self.assertEqual(len(store.hourly("2027-01-14")), 24)
        self.assertEqual(store.hourly("2027-01-14")[0]["ip"]["10.0.0.1"], [12000, 1200])  # twelve five-minute readings

    def test_in_a_long_range_the_open_five_minutes_joins_its_hour(self):
        store, _ = self.store()
        self.record(store, 72, every=300)
        store.add_live({"t": self.NOW + 10, "dt": 20, "ip": {"10.0.0.1": {"down": 500, "up": 5}}, "dest": {}})
        now = self.NOW + 20
        out = n.live_summary(self.live(), {}, now, window=3 * 86400, store=store)
        self.assertEqual(out["total"]["down"], 3 * 288 * 1050 + 500)
        hours = store.records(now - 3 * 86400, now)
        self.assertTrue(all(r.get("w") == 3600 for r in hours))
        self.assertEqual(len({r["t"] for r in hours}), len(hours))  # one record per hour, none twice

    def test_this_runs_own_readings_are_not_counted_twice(self):
        store, _ = self.store()
        self.record(store, 1)  # stored while this run was going: its buckets end after the run began
        live = self.live(since=self.NOW - 3600)
        live["samples"].append({"t": self.NOW - 30, "dt": 20, "ip": {"10.0.0.9": {"down": 7, "up": 1}}, "dest": {}})
        out = n.live_summary(live, {}, self.NOW, window=3600, store=store)
        self.assertEqual((out["total"], [d["ip"] for d in out["devices"]]), ({"down": 7, "up": 1}, ["10.0.0.9"]))

    def test_a_restart_in_the_middle_of_a_bucket_adds_up(self):
        directory = tempfile.mkdtemp()
        for _ in range(2):  # the same five minutes written twice
            store, _clock = self.store(directory)
            store.add_live({"t": self.NOW - 100, "dt": 20, "ip": {"10.0.0.1": {"down": 10, "up": 1}}, "dest": {}})
            store.flush()
        again, _ = self.store(directory)
        self.assertEqual(again.records(self.NOW - 600, self.NOW)[0]["ip"]["10.0.0.1"], [20, 2])

    def test_old_files_are_removed_and_the_first_day_is_known(self):
        directory = pathlib.Path(tempfile.mkdtemp())
        for day in ("2026-09-01", "2027-01-10", "2027-01-14"):
            (directory / (day + ".jsonl")).write_text(json.dumps({"t": 1_799_000_000, "ip": {}, "apps": {}, "dest": {}}) + "\n")
        store, _ = self.store(str(directory))
        store.add_live({"t": self.NOW, "dt": 20, "ip": {"10.0.0.1": {"down": 1, "up": 1}}, "dest": {}})
        store.flush()
        self.assertEqual(sorted(p.name for p in directory.iterdir()), ["2027-01-10.jsonl", "2027-01-14.jsonl", "2027-01-15.jsonl"])
        self.assertEqual(store.since(), 1_799_000_000)

    def test_a_half_written_line_and_a_missing_folder_do_no_harm(self):
        directory = pathlib.Path(tempfile.mkdtemp())
        (directory / "2027-01-15.jsonl").write_text(json.dumps({"t": self.NOW - 300, "ip": {"10.0.0.1": [5, 5]}, "apps": {}, "dest": {}}) + "\n" + '{"t": 17999')
        store, _ = self.store(str(directory))
        self.assertEqual(len(store.records(self.NOW - 600, self.NOW)), 1)
        missing = n.Store("/nonexistent/netmon-data")
        self.assertFalse(missing.enabled)
        self.assertIn("not there", missing.error)
        missing.add_live({"t": self.NOW, "dt": 20, "ip": {"a": {"down": 1, "up": 1}}, "dest": {}})
        missing.flush()  # nothing to write to, nothing raised
        self.assertEqual(missing.records(self.NOW - 600, self.NOW + 1), [])

    def test_a_folder_that_stops_working_is_reported_and_retried(self):
        store, _ = self.store()
        store.add_live({"t": self.NOW, "dt": 20, "ip": {"a": {"down": 1, "up": 1}}, "dest": {}})
        with mock.patch("builtins.open", side_effect=OSError("stale file handle")):
            store.flush()
        self.assertEqual(store.error, "stale file handle")
        store.add_live({"t": self.NOW + 400, "dt": 20, "ip": {"a": {"down": 1, "up": 1}}, "dest": {}})
        store.flush()
        self.assertIsNone(store.error)

    def test_ranges_in_the_address_are_checked(self):
        now = self.NOW
        self.assertEqual(n.parse_range({"window": ["86400"]}, now), (now - 86400, now))
        self.assertEqual(n.parse_range({"from": [str(now - 7200)], "to": [str(now - 3600)]}, now), (now - 7200, now - 3600))
        default = (now - n.WINDOW, now)
        for bad in ({"window": ["abc"]}, {"window": ["0"]}, {"window": [str(10 ** 9)]}, {"from": ["5"], "to": ["1"]},
                    {"from": ["1"], "to": ["2"]}, {"from": [str(now - 100 * 86400)], "to": [str(now)]}, {"from": ["x"], "to": ["y"]}, {"from": ["1"]}):
            self.assertEqual(n.parse_range(bad, now), default, bad)
        self.assertEqual(n.parse_range({"from": [str(now - 60)], "to": [str(now + 99999)]}, now), (now - 60, now))  # the future is cut off

    def test_the_api_reports_the_history(self):
        store, _ = self.store()
        self.record(store, 1)
        snap = n.snapshot(Snapshot().state(), n.live_summary(self.live(), {}, self.NOW, window=3600, store=store), self.NOW,
                          history={"enabled": True, "error": "disk full", "since": store.since(), "retain_days": 90})
        self.assertEqual(snap["history"]["since"], round(self.NOW - 3600) - round(self.NOW - 3600) % 300)
        self.assertTrue(any("History isn't being saved" in x and "disk full" in x for x in snap["notices"]))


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
