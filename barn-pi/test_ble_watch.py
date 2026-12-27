"""Tests for ble_watch.py. No Bluetooth, no network.    python -m unittest discover barn-pi"""
import io
import os
import tempfile
import unittest
import urllib.error

import ble_watch as b

DAY = 86400


def refuse(code):
    def post(body):
        raise urllib.error.HTTPError("u", code, "no", {}, io.BytesIO())
    return post


class T(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.q = b.Queue(os.path.join(self.dir.name, "q.db"))

    def tearDown(self):
        self.q.db.close()
        self.dir.cleanup()

    def add(self, ts, mono=0, boot="b", synced=True, mac="AA:BB"):
        m = b.Minute()
        m.hear(mac, -60, "Phone", "random", 76)
        m.hear(mac, -40)
        self.q.add(m.take(), ts, mono, boot, synced)

    def test_a_minute_is_summed_and_says_the_scanner_ran(self):
        m = b.Minute()
        m.hear("AA", -60, "x")
        m.hear("AA", -40)
        device, scanner = m.take()
        self.assertEqual((device["count"], device["rssi_max"], device["rssi_min"], device["rssi_avg"]), (2, -40, -60, -50))
        self.assertEqual(scanner, {"kind": "scanner", "devices": 1})
        self.assertEqual(m.take(), [{"kind": "scanner", "devices": 0}])

    def test_a_hostile_name_stays_inside_its_field(self):
        m = b.Minute()
        m.hear("AA", -50, 'a" ,x=1i 5\nble_seen,mac=z count=1i \\')
        out = b.line(100, 1, b.json.dumps(m.take()[0]))
        self.assertNotIn("\n", out)
        self.assertIn('name="a\\" ,x=1i 5ble_seen,mac=z count=1i \\\\"', out)

    def test_sent_rows_are_deleted(self):
        self.add(100)
        sent = []
        b.send(self.q, self.q.oldest(10), sent.append)
        self.assertEqual(self.q.count(), 0)
        self.assertIn("ble_seen,mac=AA:BB,type=random", sent[0])

    def test_no_network_keeps_everything(self):
        self.add(100)

        def down(body):
            raise OSError("unreachable")
        with self.assertRaises(OSError):
            b.send(self.q, self.q.oldest(10), down)
        with self.assertRaises(urllib.error.HTTPError):
            b.send(self.q, self.q.oldest(10), refuse(401))
        self.assertEqual(self.q.count(), 2)

    def test_a_row_influx_refuses_is_set_aside_not_lost(self):
        self.add(100)
        b.send(self.q, self.q.oldest(10), refuse(400))
        self.assertEqual(self.q.count(), 0)
        self.assertEqual(self.q.db.execute("SELECT COUNT(*) FROM rejected").fetchone()[0], 2)

    def test_a_month_offline_is_kept_and_older_than_45_days_is_not(self):
        now = 100 * DAY
        self.add(now - 31 * DAY)
        self.assertEqual(self.q.prune(now, True), 0)
        self.add(now - 46 * DAY)
        self.assertEqual(self.q.prune(now, True), 2)
        self.assertEqual(self.q.count(), 2)

    def test_an_unset_clock_deletes_nothing(self):
        self.add(1, synced=True)
        self.assertEqual(self.q.prune(100 * DAY, False), 0)

    def test_times_are_corrected_once_the_clock_is_set(self):
        self.add(5, mono=10, boot="now", synced=False)
        self.add(5, mono=10, boot="earlier", synced=False)
        self.q.correct_clock(now=10_000, mono=70, boot="now")
        rows = self.q.oldest(10)
        self.assertEqual([(r[1], r[2]) for r in rows], [(9940, 1), (9940, 1), (5, 0), (5, 0)])


if __name__ == "__main__":
    unittest.main()
