"""Tests for the page code inside netmon.yaml. Nothing here talks to the router.

    python -m unittest discover 7-all-the-apps/netmon

The code is read out of the ConfigMap in netmon.yaml, so these test what actually gets deployed.
"""
import importlib.util
import pathlib
import tempfile
import unittest

import yaml

MANIFEST = pathlib.Path(__file__).parent.parent / "netmon.yaml"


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
        self.assertIn("IP 0", kinds)  # traffic with no recognised kind still shows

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

    def test_size(self):
        self.assertEqual(n.size(999), "999 B")
        self.assertEqual(n.size(1500), "1.5 KB")
        self.assertEqual(n.size(2_000_000_000_000), "2.0 TB")


class Page(unittest.TestCase):
    def state(self, nlbw=NLBW):
        raw = {"nlbw": nlbw, "vnstat": {"eth1": VNSTAT, "br-lan": None}, "leases": LEASES}
        return {"data": n.build(raw), "at": 1000.0, "error": None}

    def test_shows_devices_and_names(self):
        page = n.render(self.state(), now=1030)
        self.assertIn("desktop", page)
        self.assertIn("10.10.101.120", page)
        self.assertIn("Updated 30 seconds ago", page)

    def test_names_are_escaped(self):
        raw = {"nlbw": NLBW, "vnstat": {}, "leases": "1 aa 10.10.101.66 <script>x</script> 01\n"}
        page = n.render({"data": n.build(raw), "at": 1.0, "error": None}, now=2)
        self.assertNotIn("<script>x", page)

    def test_empty_counter_is_called_out(self):
        page = n.render(self.state({"columns": COLUMNS, "data": []}), now=1030)
        self.assertIn("nlbwmon restart", page)

    def test_router_down_keeps_old_numbers_and_says_so(self):
        s = self.state()
        s["error"] = "timed out"
        page = n.render(s, now=1000 + 3 * 3600)
        self.assertIn("Can't read the router: timed out", page)
        self.assertIn("3.0 hours ago", page)
        self.assertIn("desktop", page)

    def test_before_the_first_answer(self):
        page = n.render({"error": "refused"}, now=1)
        self.assertIn("Can't read the router", page)
        self.assertIn("Nothing yet", page)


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

    def test_page_shows_live_and_waiting_states(self):
        live = {}
        waiting = n.render({"error": None}, now=1, live=n.live_summary(live, {}, 1))
        self.assertIn("first reading", waiting)
        n.step_live(live, n.parse_conntrack(self.table(100, 900)), 1000)
        n.step_live(live, n.parse_conntrack(self.table(150, 1900)), 1020)
        page = n.render(Page().state(), now=1030, live=n.live_summary(live, {"10.10.101.66": "desktop"}, 1030))
        self.assertIn("Right now: devices", page)
        self.assertIn("93.184.216.34", page)

    def test_rate(self):
        self.assertEqual(n.rate(1_250_000, 10), "1.0 Mbit/s")
        self.assertEqual(n.rate(1000, 10), "1 kbit/s")


if __name__ == "__main__":
    unittest.main()
