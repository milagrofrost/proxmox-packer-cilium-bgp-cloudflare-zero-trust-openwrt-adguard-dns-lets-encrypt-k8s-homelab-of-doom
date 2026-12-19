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


if __name__ == "__main__":
    unittest.main()
