#!/usr/bin/env python3
"""Records which WiFi devices are near the barn, using a USB adapter in monitor mode.

A phone or other device looking for a network sends a "probe request". Each minute this writes one row
per device heard asking (address, signal, the network names it asked for) and one row saying the watcher
was running. Only probe requests are kept; nothing else that is overheard is stored.

Storing, clock correction and sending to InfluxDB are ble_watch.py's, with a queue of its own.
"""
import glob
import json
import os
import select
import socket
import subprocess
import sys
import threading
import time

import ble_watch as b

DB = os.environ.get("WIFI_DB", "/var/lib/wifi-watch/queue.db")
DRIVER = os.environ.get("WIFI_DRIVER", "rtw_8822bu")  # the USB adapter; never the Pi's own WiFi
CHANNELS = (1, 6, 11, 1, 6, 11, 36, 149)  # phones mostly ask on 1, 6 and 11
DWELL = 2  # seconds on each channel
SILENT_MINUTES = 10  # access points announce themselves constantly, so no frames at all means stuck


def adapter(driver=DRIVER, root="/sys/class/net"):
    for path in sorted(glob.glob(root + "/*")):
        if os.path.basename(os.path.realpath(path + "/device/driver")) == driver:
            return os.path.basename(path)
    return None


def unblock():
    """Run as root before the watcher: the Pi keeps WiFi switched off, so unblock this adapter only."""
    name = adapter()
    for soft in glob.glob("/sys/class/net/%s/phy80211/rfkill*/soft" % name) if name else []:
        with open(soft, "w") as f:
            f.write("0")


def signal(header):
    """The signal strength in a radiotap header, or None."""
    if len(header) < 8:
        return None
    words, at = [], 4
    while at + 4 <= len(header):
        words.append(int.from_bytes(header[at:at + 4], "little"))
        at += 4
        if not words[-1] & 0x80000000:
            break
    # The fields before the signal, in order, as (size, alignment).
    for bit, (size, align) in enumerate(((8, 8), (1, 1), (1, 1), (4, 2), (2, 2), (1, 1))):
        if words[0] & (1 << bit):
            at = (at + align - 1) // align * align
            if bit == 5:
                return int.from_bytes(header[at:at + 1], "little", signed=True) if at < len(header) else None
            at += size
    return None


def probe(packet):
    """(address, signal, network name or "") if this is a probe request, else None."""
    if len(packet) < 4:
        return None
    length = int.from_bytes(packet[2:4], "little")
    frame = packet[length:]
    if len(frame) < 24 or frame[0] != 0x40:
        return None
    ssid, at = "", 24
    while at + 2 <= len(frame):
        tag, size = frame[at], frame[at + 1]
        if tag == 0:
            ssid = frame[at + 2:at + 2 + size].decode("utf-8", "replace")
            break
        at += 2 + size
    return frame[10:16].hex(":").upper(), signal(packet[:length]), ssid


class Minute(b.Minute):
    def __init__(self):
        super().__init__()
        self.frames = 0

    def probed(self, mac, rssi, ssid):
        # An address with this bit set was made up by the device, and changes.
        self.hear(mac, rssi, kind="private" if int(mac[:2], 16) & 2 else "fixed")
        name = "".join(c for c in ssid if c.isprintable())
        if name:
            self.seen[mac].setdefault("ssids", set()).add(name)

    def take(self):
        rows = super().take()[:-1]  # without the Bluetooth scanner's row
        for row in rows:
            if "ssids" in row:
                row["ssids"] = " | ".join(sorted(row["ssids"]))[:200]
        frames, self.frames = self.frames, 0
        return rows + [{"kind": "scanner", "devices": len(rows), "frames": frames}]


def line(ts, clock_ok, data):
    r = json.loads(data)
    if r["kind"] == "scanner":
        return "wifi_scanner,host=barn devices=%di,frames=%di,clock_ok=%di %d" % (
            r["devices"], r["frames"], clock_ok, ts)
    fields = ["count=%di" % r["count"], "clock_ok=%di" % clock_ok]
    if r.get("rssi_max") is not None:
        fields += ["rssi_max=%di" % r["rssi_max"], "rssi_min=%di" % r["rssi_min"],
                   "rssi_avg=%.1f" % r["rssi_avg"]]
    if r.get("ssids"):
        fields.append("asked_for=%s" % b.text(r["ssids"]))
    return "wifi_seen,mac=%s,type=%s %s %d" % (b.tag(r["mac"]), b.tag(r.get("type") or "unknown"),
                                               ",".join(fields), ts)


def run(*command, check=True):
    subprocess.run(command, check=check, capture_output=not check)


def listen(queue, name):
    run("ip", "link", "set", name, "down")
    run("iw", "dev", name, "set", "type", "monitor")
    run("ip", "link", "set", name, "up")
    radio = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(3))
    radio.bind((name, 0))
    print("listening on %s" % name, flush=True)

    minute, boot, silent = Minute(), b.boot_id(), 0
    channel, hop, write = 0, 0, time.monotonic() + 60
    while True:
        if time.monotonic() >= hop:
            # A channel the country setting doesn't allow is refused; carry on with the next.
            run("iw", "dev", name, "set", "channel", str(CHANNELS[channel % len(CHANNELS)]), check=False)
            channel, hop = channel + 1, time.monotonic() + DWELL
        if select.select([radio], [], [], 0.5)[0]:
            packet = radio.recv(4096)
            minute.frames += 1
            heard = probe(packet)
            if heard:
                minute.probed(*heard)
        if time.monotonic() >= write:
            write += 60
            silent = silent + 1 if not minute.frames else 0
            rows = minute.take()
            now, mono, synced = time.time(), time.monotonic(), b.clock_synced()
            if synced:
                queue.correct_clock(now, mono, boot)
            queue.add(rows, now, mono, boot, synced)
            dropped = queue.prune(now, synced)
            if dropped:
                print("dropped %d unsent rows (too old or queue full)" % dropped, flush=True)
            if silent >= SILENT_MINUTES:
                raise RuntimeError("no WiFi frames at all for %d minutes; restarting" % SILENT_MINUTES)


def main():
    queue = b.Queue(DB)
    if not b.TOKEN:
        print("no INFLUX_TOKEN yet: recording only, nothing is sent", flush=True)
    threading.Thread(target=b.upload_forever, args=(queue, line), daemon=True).start()
    name = adapter()
    if not name:
        print("no WiFi adapter plugged in (driver %s); waiting" % DRIVER, flush=True)
    while not name:
        time.sleep(60)
        name = adapter()
    listen(queue, name)


if __name__ == "__main__":
    unblock() if sys.argv[1:] == ["unblock"] else main()
