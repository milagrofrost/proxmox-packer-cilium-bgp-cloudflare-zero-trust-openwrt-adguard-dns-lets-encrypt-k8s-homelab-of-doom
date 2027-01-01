"""The barn visitor check, whose script lives in 7-all-the-apps/barn-visitor.yaml. No network.
python -m unittest discover .github/validate"""
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

FILE = Path(__file__).resolve().parents[2] / "7-all-the-apps" / "barn-visitor.yaml"
DOCS = {d["kind"]: d for d in yaml.safe_load_all(FILE.read_text(encoding="utf-8")) if d}
SCRIPT = DOCS["ConfigMap"]["data"]["watch.py"]
w = {"__name__": "watch"}
exec(compile(SCRIPT, "watch.py", "exec"), w)

NOW = 1_000_000.0
HEARD = [("d1", NOW - 120), ("d1", NOW - 60), ("d1", NOW)]


class Decide(unittest.TestCase):
    def test_three_minutes_of_one_device_and_none_of_ours(self):
        self.assertEqual(w["decide"](NOW, HEARD, [], 0), (True, 3))

    def test_two_minutes_are_not_enough(self):
        self.assertFalse(w["decide"](NOW, HEARD[1:], [], 0)[0])

    def test_different_devices_do_not_add_up(self):
        self.assertFalse(w["decide"](NOW, [("d1", NOW - 120), ("d2", NOW - 60), ("d3", NOW)], [], 0)[0])

    def test_one_minute_twice_counts_once(self):
        self.assertFalse(w["decide"](NOW, [("d1", NOW)] * 5, [], 0)[0])

    def test_old_minutes_do_not_count(self):
        self.assertFalse(w["decide"](NOW, [("d1", NOW - 700), ("d1", NOW - 650), ("d1", NOW)], [], 0)[0])

    def test_ours_on_the_wifi_lately(self):
        self.assertFalse(w["decide"](NOW, HEARD, [NOW - 14 * 60], 0)[0])
        self.assertTrue(w["decide"](NOW, HEARD, [NOW - 16 * 60], 0)[0])

    def test_quiet_after_an_alert(self):
        self.assertFalse(w["decide"](NOW, HEARD, [], NOW + 1)[0])


class Check(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        for name, value in (("token", "t"), ("webhook", "http://hook"), ("devices", "AA:BB:CC:00:00:01")):
            (self.folder / name).write_text(value)
        self.sent = []

    def check(self, ble=(HEARD, NOW), wifi=({}, NOW), dry=False, seen=None):
        fakes = {"SETTINGS": str(self.folder), "DRY_RUN": dry, "bluetooth": lambda token: ble,
                 "barn_wifi": lambda devices: wifi, "fetch": lambda *a, **k: self.sent.append(a)}
        with mock.patch.dict(w, fakes):
            return w["check"](NOW, 0, {} if seen is None else seen)

    def test_sends_and_then_waits(self):
        said, quiet_until = self.check()
        self.assertTrue(said.startswith("sent: "))
        self.assertEqual(quiet_until, NOW + 3600)
        self.assertEqual(self.sent[0][0], "http://hook")

    def test_dry_run_sends_nothing(self):
        self.assertTrue(self.check(dry=True)[0].startswith("would send: "))
        self.assertEqual(self.sent, [])

    def test_remembers_a_phone_that_has_moved_to_the_house(self):
        seen = {}
        self.check(ble=([], NOW), wifi=({"aa:01": NOW - 300}, NOW), seen=seen)
        self.assertEqual(self.check(seen=seen)[0], "")  # AeroMon no longer lists it at the barn
        self.assertEqual(self.sent, [])

    def test_old_data_is_not_judged(self):
        self.assertIn("Bluetooth record", self.check(ble=(HEARD, NOW - 600))[0])
        self.assertIn("access point", self.check(wifi=({}, NOW - 600))[0])
        self.assertEqual(self.sent, [])

    def test_records_counts_with_the_write_token(self):
        (self.folder / "write_token").write_text("wt")
        self.check(ble=([], NOW), wifi=({"aa:01": NOW}, NOW))
        url, data, headers = self.sent[0]
        self.assertIn("bucket=barn-visitor", url)
        self.assertEqual(data, b"barn_visitor heard=0i,ours=1i,alert=0i 1000000")
        self.assertEqual(headers, {"Authorization": "Token wt"})

    def test_a_failed_record_keeps_the_hour_of_quiet(self):
        (self.folder / "write_token").write_text("wt")
        with mock.patch.dict(w, {"record": mock.Mock(side_effect=OSError)}):
            said, quiet_until = self.check(dry=True)
        self.assertTrue(said.startswith("would send: "))
        self.assertEqual(quiet_until, NOW + 3600)

    def test_missing_settings(self):
        (self.folder / "devices").unlink()
        self.assertIn("not set up", self.check()[0])
        self.assertEqual(self.sent, [])


class Reading(unittest.TestCase):
    def test_influx_csv(self):
        text = ",result,table,_time\r\n,_result,0,2026-01-01T00:00:00Z\r\n,_result,0,2026-01-01T00:01:00Z\r\n\r\n"
        with mock.patch.dict(w, {"fetch": lambda *a, **k: text}):
            first, second = w["times"]("t", "q")
        self.assertEqual(second - first, 60)
        with mock.patch.dict(w, {"fetch": lambda *a, **k: "\r\n"}):
            self.assertEqual(w["times"]("t", "q"), [])

    def test_bluetooth_sightings_keep_the_device(self):
        text = (",result,table,_time,mac\r\n,_result,0,2026-01-01T00:00:00Z,aa\r\n"
                ",_result,0,2026-01-01T00:01:00Z,bb\r\n\r\n")
        with mock.patch.dict(w, {"fetch": lambda *a, **k: text}):
            (a, first), (b, second) = w["sightings"]("t", "q")
        self.assertEqual((a, b, second - first), ("aa", "bb", 60))

    def test_only_our_devices_on_the_barn_ap(self):
        answers = {
            "/api/summary": '{"aps": [{"ip": "192.168.0.121", "last_ok": 5}, {"ip": "10.0.0.1", "last_ok": 9}]}',
            "/api/clients": '[{"mac": "aa:01", "ap_ip": "192.168.0.121", "last_seen": 1},'
                            ' {"mac": "aa:01", "ap_ip": "10.0.0.1", "last_seen": 2},'
                            ' {"mac": "bb:02", "ap_ip": "192.168.0.121", "last_seen": 3}]'}
        with mock.patch.dict(w, {"fetch": lambda url: answers[url[len(w["AEROMON"]):]]}):
            self.assertEqual(w["barn_wifi"]({"aa:01"}), ({"aa:01": 1}, 5))


class Manifest(unittest.TestCase):
    def test_a_changed_script_replaces_the_pod(self):
        annotations = DOCS["Deployment"]["spec"]["template"]["metadata"]["annotations"]
        self.assertEqual(annotations["checksum/script"], hashlib.sha256(SCRIPT.encode()).hexdigest()[:16])


if __name__ == "__main__":
    unittest.main()
