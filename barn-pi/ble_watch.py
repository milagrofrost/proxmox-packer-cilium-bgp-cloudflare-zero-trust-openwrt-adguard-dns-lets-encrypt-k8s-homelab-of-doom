#!/usr/bin/env python3
"""Records which Bluetooth devices are near the barn, keeps the record on the Pi, and sends it to
InfluxDB in the cluster when it can.

Each minute, one row per device heard (address, name, signal, maker) and one row saying the scanner was
running. Rows wait in SQLite on the Pi and are deleted only after InfluxDB has accepted them, so an
outage loses nothing: they are kept KEEP_DAYS (45) even if nothing can be sent.

The Pi has no hardware clock. Each row notes whether the clock had been set from the internet; rows
made before that in the same boot are corrected once it is, and any that never could be are sent with
clock_ok=0.
"""
import json
import os
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request

DB = os.environ.get("DB", "/var/lib/ble-watch/queue.db")
INFLUX_URL = os.environ.get("INFLUX_URL", "http://10.10.100.58:8086")
ORG = os.environ.get("INFLUX_ORG", "homelab")
BUCKET = os.environ.get("INFLUX_BUCKET", "speedtest")
TOKEN = os.environ.get("INFLUX_TOKEN", "")
KEEP_DAYS = float(os.environ.get("KEEP_DAYS", "45"))
MAX_MB = float(os.environ.get("MAX_MB", "2000"))
BATCH = 2000
SYNC_FLAG = "/run/systemd/timesync/synchronized"


def clock_synced():
    return os.path.exists(SYNC_FLAG)


# A quiet barn goes half an hour with nothing to hear, so only hours of silence count as a stuck radio.
QUIET_MINUTES = 6 * 60


def boot_id():
    try:
        with open("/proc/sys/kernel/random/boot_id") as f:
            return f.read().strip()
    except OSError:
        return "unknown"


class Queue:
    def __init__(self, path):
        self.lock = threading.Lock()
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        # FULL gives the space back to the card as sent rows are deleted. Set before the first table.
        self.db.execute("PRAGMA auto_vacuum=FULL")
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")  # the Pi may lose power without warning
        self.db.executescript(
            "CREATE TABLE IF NOT EXISTS queue(id INTEGER PRIMARY KEY, ts REAL, mono REAL, boot TEXT,"
            " clock_ok INT, data TEXT);"
            "CREATE TABLE IF NOT EXISTS rejected(id INTEGER PRIMARY KEY, ts REAL, data TEXT, why TEXT);")

    def add(self, rows, ts, mono, boot, synced):
        with self.lock, self.db:
            self.db.executemany("INSERT INTO queue(ts,mono,boot,clock_ok,data) VALUES(?,?,?,?,?)",
                                [(ts, mono, boot, int(synced), json.dumps(r)) for r in rows])

    def correct_clock(self, now, mono, boot):
        """Now that the time is known, date this boot's earlier rows by how long ago they were made."""
        with self.lock, self.db:
            return self.db.execute("UPDATE queue SET ts = ? - (? - mono), clock_ok = 1 "
                                   "WHERE clock_ok = 0 AND boot = ?", (now, mono, boot)).rowcount

    def oldest(self, n):
        with self.lock:
            return self.db.execute("SELECT id,ts,clock_ok,data FROM queue ORDER BY id LIMIT ?", (n,)).fetchall()

    def delete(self, ids):
        with self.lock, self.db:
            self.db.executemany("DELETE FROM queue WHERE id=?", [(i,) for i in ids])

    def reject(self, row, why):
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO rejected VALUES(?,?,?,?)", (row[0], row[1], row[3], why))
            self.db.execute("DELETE FROM queue WHERE id=?", (row[0],))

    def count(self):
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM queue").fetchone()[0]

    def size_mb(self):
        with self.lock:
            pages = self.db.execute("PRAGMA page_count").fetchone()[0]
            return pages * self.db.execute("PRAGMA page_size").fetchone()[0] / 1e6

    def prune(self, now, synced, keep_days=KEEP_DAYS, max_mb=MAX_MB):
        """Only an outage longer than keep_days, or a full queue, ever drops unsent rows."""
        dropped = 0
        if synced:  # a clock that might be wrong must not decide what is old
            with self.lock, self.db:
                dropped = self.db.execute("DELETE FROM queue WHERE clock_ok = 1 AND ts < ?",
                                          (now - keep_days * 86400,)).rowcount
        while self.size_mb() > max_mb and self.count():
            with self.lock, self.db:
                dropped += self.db.execute("DELETE FROM queue WHERE id IN "
                                           "(SELECT id FROM queue ORDER BY id LIMIT 5000)").rowcount
        return dropped


def tag(value):
    return str(value).replace("\\", "").replace(",", "\\,").replace(" ", "\\ ").replace("=", "\\=")


def text(value):
    """A string field. Device names are whatever a stranger chose, so nothing may break out of it."""
    clean = "".join(c for c in str(value) if c.isprintable())[:200]
    return '"' + clean.replace("\\", "\\\\").replace('"', '\\"') + '"'


def line(ts, clock_ok, data):
    r = json.loads(data)
    if r["kind"] == "scanner":
        return "ble_scanner,host=barn devices=%di,clock_ok=%di %d" % (r["devices"], clock_ok, ts)
    fields = ["count=%di" % r["count"], "clock_ok=%di" % clock_ok]
    if r.get("rssi_max") is not None:
        fields += ["rssi_max=%di" % r["rssi_max"], "rssi_min=%di" % r["rssi_min"],
                   "rssi_avg=%.1f" % r["rssi_avg"]]
    for key in ("name", "services"):
        if r.get(key):
            fields.append("%s=%s" % (key, text(r[key])))
    if r.get("company") is not None:
        fields.append("company=%di" % r["company"])
    return "ble_seen,mac=%s,type=%s %s %d" % (tag(r["mac"]), tag(r.get("type") or "unknown"),
                                              ",".join(fields), ts)


def post(body):
    request = urllib.request.Request(
        "%s/api/v2/write?org=%s&bucket=%s&precision=s" % (INFLUX_URL, ORG, BUCKET), data=body.encode(),
        headers={"Authorization": "Token " + TOKEN})
    urllib.request.urlopen(request, timeout=30).close()


def send(queue, rows, post=post, to_line=line):
    """Send rows and delete them once accepted. A row InfluxDB will never accept is set aside, so it
    can't hold up the ones behind it. Anything else (no network, bad token) raises and keeps all."""
    try:
        post("\n".join(to_line(ts, ok, data) for _, ts, ok, data in rows))
    except urllib.error.HTTPError as error:
        if error.code not in (400, 422):
            raise
        if len(rows) == 1:
            queue.reject(rows[0], "HTTP %d" % error.code)
            return
        half = len(rows) // 2
        send(queue, rows[:half], post, to_line)
        send(queue, rows[half:], post, to_line)
        return
    queue.delete([r[0] for r in rows])


class Minute:
    """What has been heard since the last write."""

    def __init__(self):
        self.seen = {}

    def hear(self, mac, rssi, name=None, kind=None, company=None, services=()):
        d = self.seen.setdefault(mac, {"kind": "device", "mac": mac, "count": 0, "n": 0, "sum": 0,
                                       "rssi_max": None, "rssi_min": None})
        d["count"] += 1
        if rssi is not None and -127 <= rssi < 20:
            d["n"] += 1
            d["sum"] += rssi
            d["rssi_max"] = rssi if d["rssi_max"] is None else max(d["rssi_max"], rssi)
            d["rssi_min"] = rssi if d["rssi_min"] is None else min(d["rssi_min"], rssi)
        if name:
            d["name"] = name
        if kind:
            d["type"] = kind
        if company is not None:
            d["company"] = company
        if services:
            d["services"] = " ".join(sorted(services))[:200]

    def take(self):
        seen, self.seen = self.seen, {}
        rows = []
        for d in seen.values():
            n, total = d.pop("n"), d.pop("sum")
            if n:
                d["rssi_avg"] = total / n
            rows.append(d)
        return rows + [{"kind": "scanner", "devices": len(rows)}]


def upload_forever(queue, to_line=line):
    failing = False
    while True:
        try:
            while TOKEN and clock_synced():
                rows = queue.oldest(BATCH)
                if not rows:
                    break
                send(queue, rows, to_line=to_line)
                if failing:
                    print("sending again; %d rows waiting" % queue.count(), flush=True)
                    failing = False
        except Exception as error:
            if not failing:  # once per outage, not once a minute for a month
                print("can't send, keeping rows: %s" % error, file=sys.stderr, flush=True)
                failing = True
        time.sleep(60)


async def scan(queue):
    import asyncio

    from bleak import BleakScanner

    minute, boot, quiet = Minute(), boot_id(), 0

    def heard(device, adv):
        data = adv.platform_data[1] if len(adv.platform_data) > 1 else {}
        minute.hear(device.address, adv.rssi, adv.local_name, data.get("AddressType"),
                    next(iter(adv.manufacturer_data), None), adv.service_uuids)

    while True:
        # Restarted every ten minutes: BlueZ sometimes stops reporting without saying so.
        async with BleakScanner(heard, bluez={"filters": {"Transport": "auto", "DuplicateData": True}}):
            for _ in range(10):
                await asyncio.sleep(60)
                rows = minute.take()
                now, mono, synced = time.time(), time.monotonic(), clock_synced()
                if synced:
                    queue.correct_clock(now, mono, boot)
                queue.add(rows, now, mono, boot, synced)
                dropped = queue.prune(now, synced)
                if dropped:
                    print("dropped %d unsent rows (too old or queue full)" % dropped, flush=True)
                quiet = quiet + 1 if len(rows) == 1 else 0
                if quiet >= QUIET_MINUTES:
                    raise RuntimeError(f"nothing heard for {QUIET_MINUTES // 60} hours; restarting the scanner")


def main():
    import asyncio

    queue = Queue(DB)
    if not TOKEN:
        print("no INFLUX_TOKEN yet: recording only, nothing is sent", flush=True)
    threading.Thread(target=upload_forever, args=(queue,), daemon=True).start()
    asyncio.run(scan(queue))


if __name__ == "__main__":
    main()
