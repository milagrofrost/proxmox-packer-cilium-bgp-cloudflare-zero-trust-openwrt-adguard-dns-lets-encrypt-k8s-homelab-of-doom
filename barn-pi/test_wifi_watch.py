"""Tests for wifi_watch.py. No radio, no network.    python -m unittest discover barn-pi"""
import json
import unittest

import wifi_watch as w


def packet(mac="3a:11:22:33:44:55", ssid=b"HomeNet", subtype=0x40, rssi=-61):
    # radiotap: flags, rate, channel and signal present
    header = bytes([0, 0, 15, 0]) + (0b101110).to_bytes(4, "little")
    header += bytes([0, 2]) + bytes(4) + rssi.to_bytes(1, "little", signed=True)
    frame = bytes([subtype, 0, 0, 0]) + b"\xff" * 6 + bytes.fromhex(mac.replace(":", "")) + b"\xff" * 6 + bytes(2)
    return header + frame + bytes([0, len(ssid)]) + ssid


class T(unittest.TestCase):
    def test_a_probe_request_is_read(self):
        self.assertEqual(w.probe(packet()), ("3A:11:22:33:44:55", -61, "HomeNet"))

    def test_other_frames_are_not_kept(self):
        self.assertIsNone(w.probe(packet(subtype=0x80)))  # a beacon
        self.assertIsNone(w.probe(b"\x00\x00\x08\x00"))

    def test_a_minute_sums_a_device_and_says_it_ran(self):
        m = w.Minute()
        m.frames = 9
        for ssid in ("b", "a", "b", ""):
            m.probed("3A:11:22:33:44:55", -60, ssid)
        device, scanner = m.take()
        self.assertEqual((device["count"], device["type"], device["ssids"]), (4, "private", "a | b"))
        self.assertEqual(scanner, {"kind": "scanner", "devices": 1, "frames": 9})
        self.assertEqual(m.take(), [{"kind": "scanner", "devices": 0, "frames": 0}])

    def test_a_hostile_network_name_stays_inside_its_field(self):
        m = w.Minute()
        m.probed("00:11:22:33:44:55", -50, 'x" \nwifi_seen,mac=fake count=1i')
        out = w.line(1700000000, 1, json.dumps(m.take()[0]))
        self.assertEqual(len(out.splitlines()), 1)
        self.assertIn('asked_for="x\\" wifi_seen,mac=fake count=1i"', out)
        self.assertTrue(out.startswith("wifi_seen,mac=00:11:22:33:44:55,type=fixed "))


if __name__ == "__main__":
    unittest.main()
