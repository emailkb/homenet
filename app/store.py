"""Remembers when devices were first/last seen, logs joins and leaves, keeps rate history."""
import json
import time
from collections import deque
from datetime import datetime
from pathlib import Path

HISTORY_LEN = 60
GRACE = 60          # seconds a vanished device stays listed before it counts as having left
WARMUP = 75         # seconds after start before joins and leaves are recorded


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path):
        self.path = path
        self._t0 = time.time()
        self.seen: dict[str, dict] = {}
        self.events: list[dict] = []
        self.rates: dict[str, deque] = {}
        self._online_prev: set[str] | None = None  # None until the first poll sets a baseline
        self._last: dict[str, tuple[float, dict]] = {}   # mac -> (when last seen online, that device)
        if path.exists():
            try:
                data = json.loads(path.read_text())
                self.seen, self.events = data.get("seen", {}), data.get("events", [])
            except Exception:
                pass

    def update(self, devices: list[dict], record_events: bool = True):
        ts = now_iso()
        if record_events:
            # The Deco's client list drops sleeping devices for a few seconds at a time. Keep a device
            # on screen (idle) for GRACE seconds after it vanishes, so blips are not joins and leaves.
            t = time.time()
            present = {d["mac"] for d in devices if d["online"]}
            for d in devices:
                if d["online"]:
                    self._last[d["mac"]] = (t, dict(d))
            for mac, (seen_t, d) in list(self._last.items()):
                if mac in present:
                    continue
                if t - seen_t < GRACE:
                    ghost = dict(d, down=0, up=0, online=True, grace=True)
                    devices.append(ghost)
                else:
                    del self._last[mac]
        online = {d["mac"] for d in devices if d["online"]}
        for d in devices:
            rec = self.seen.setdefault(d["mac"], {"first_seen": ts})
            rec.update(name=d["name"], ip=d["ip"])
            if d["online"]:
                rec["last_seen"] = ts
            self.rates.setdefault(d["mac"], deque(maxlen=HISTORY_LEN)).append(d["down"] + d["up"])
            d["first_seen"] = rec["first_seen"]
            d["last_seen"] = rec.get("last_seen")
            d["history"] = list(self.rates[d["mac"]])
        # No join/leave events while warming up: the Deco's first few client lists are incomplete.
        if record_events and self._online_prev is not None and time.time() - self._t0 > WARMUP:
            names = {d["mac"]: d["name"] for d in devices}
            for mac in online - self._online_prev:
                self.events.append({"ts": ts, "kind": "joined", "mac": mac, "name": names.get(mac, mac)})
            for mac in self._online_prev - online:
                nm = self.seen.get(mac, {}).get("name", mac)
                self.events.append({"ts": ts, "kind": "left", "mac": mac, "name": nm})
            self.events = self.events[-200:]
        self._online_prev = online
        self._save()

    def _save(self):
        try:
            self.path.write_text(json.dumps({"seen": self.seen, "events": self.events}))
        except Exception:
            pass
