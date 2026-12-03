"""Single-writer device history. Only fresh Deco observations advance the store."""
import json
import logging
import os
import tempfile
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path

HISTORY_LEN = 60
GRACE = 60          # seconds a vanished device stays listed before it counts as having left
WARMUP = 75         # seconds after start before joins and leaves are recorded
FLUSH_INTERVAL = 30  # seconds between automatic writes (including retries)
log = logging.getLogger(__name__)


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _invalid_constant(value):
    raise ValueError(f"invalid JSON number: {value}")


def _validate(data):
    # Older documents can omit either collection. Keep unknown fields on round-trip.
    if not isinstance(data, dict) or (data and not ({"seen", "events"} & data.keys())):
        raise ValueError("expected a history object with seen or events")
    seen, events = data.get("seen", {}), data.get("events", [])
    if not isinstance(seen, dict) or not all(
        isinstance(rec, dict) and isinstance(rec.get("first_seen"), str)
        and (rec.get("last_seen") is None or isinstance(rec["last_seen"], str))
        for rec in seen.values()
    ):
        raise ValueError("invalid seen records")
    if not isinstance(events, list) or not all(
        isinstance(event, dict) and all(isinstance(event.get(k), str) for k in ("ts", "kind", "mac"))
        for event in events
    ):
        raise ValueError("invalid event records")


def _identity(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def _placeholder(device):
    return (device.get("grace") or device.get("idle") or device.get("cached")
            or device.get("snapshot") or device.get("source") in ("idle", "cached", "snapshot"))


class Store:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._t0 = time.monotonic()
        self._last_attempt: float | None = None
        self._dirty = False
        self.persistence_error: str | None = None
        self._identity = None
        data = {}
        try:
            with self.path.open(encoding="utf-8") as f:
                self._identity = _identity(os.fstat(f.fileno()))
                data = json.load(f, object_pairs_hook=_unique_keys, parse_constant=_invalid_constant)
                _validate(data)
        except FileNotFoundError:
            pass  # first run; do not create a file until there is genuine history
        except (ValueError, RecursionError) as exc:
            raise ValueError(f"Invalid history at {self.path}; file left untouched: {exc}") from exc
        self.seen: dict[str, dict] = data.pop("seen", {})
        self.events: list[dict] = data.pop("events", [])
        self._extra = data
        self.rates: dict[str, deque] = {}
        self._online_prev: set[str] | None = None  # only a fresh poll establishes a baseline
        self._last: dict[str, tuple[float, dict]] = {}

    def _enrich(self, devices):
        for d in devices:
            mac = d["mac"]
            rec = self.seen.get(mac, {})
            d["first_seen"] = rec.get("first_seen")
            d["last_seen"] = rec.get("last_seen")
            d["history"] = list(self.rates.get(mac, ()))

    def update(self, devices: list[dict], record_events: bool = True):
        """Enrich rows in place. Pass False for idle, cached, snapshot or failed polls."""
        with self._lock:
            if not record_events or (devices and all(_placeholder(d) for d in devices)):
                self._enrich(devices)
                return  # not even a baseline change, deferred write, or retry

            t, ts = time.monotonic(), now_iso()
            rows = {d["mac"]: d for d in devices}
            placeholders = {mac for mac, d in rows.items() if _placeholder(d)}
            online = set()
            for mac, d in rows.items():
                if mac in placeholders or not d["online"]:
                    continue
                online.add(mac)
                self._last[mac] = (t, dict(d))
                rec = self.seen.setdefault(mac, {"first_seen": ts})
                fields = {"name": d["name"], "ip": d["ip"], "last_seen": ts}
                if any(k not in rec or rec[k] != v for k, v in fields.items()):
                    rec.update(fields)
                    self._dirty = True
                self.rates.setdefault(mac, deque(maxlen=HISTORY_LEN)).append(d["down"] + d["up"])

            observed = bool(online)
            for mac, (seen_t, last) in list(self._last.items()):
                if mac in online or mac in placeholders:
                    continue
                if mac not in rows and t - seen_t < GRACE:
                    devices.append(dict(last, down=0, up=0, online=True, grace=True))
                    online.add(mac)  # grace suppresses a leave; it is NOT a new observation
                else:
                    del self._last[mac]
            prev = self._online_prev
            if prev is not None:
                online.update(prev & placeholders)  # a placeholder proves neither a join nor a leave
            changed = prev is not None and online != prev and t - self._t0 > WARMUP
            if changed:
                for kind, macs in (("joined", online - prev), ("left", prev - online)):
                    for mac in sorted(macs):
                        self.events.append({"ts": ts, "kind": kind, "mac": mac,
                                            "name": self.seen[mac].get("name", mac)})
                del self.events[:-200]
                self._dirty = True
            self._online_prev = online
            self._enrich(devices)
            if (observed or changed) and self._dirty and (
                self._last_attempt is None or t - self._last_attempt >= FLUSH_INTERVAL
            ):
                try:
                    self.flush()
                except (OSError, TypeError, ValueError):
                    log.exception("Cannot persist device history to %s; changes remain pending", self.path)

    def flush(self):
        """Synchronously persist pending history, regardless of throttling. Raises on failure."""
        with self._lock:
            if not self._dirty:
                return
            self._last_attempt = time.monotonic()
            try:
                self._save()
            except (OSError, TypeError, ValueError) as exc:
                self.persistence_error = str(exc)
                raise
            self._dirty = False
            self.persistence_error = None

    def _save(self):
        # The parent directory must already exist. Use a private sibling temporary so
        # readers see the complete old or new file, never a partially written document.
        directory = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY)
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                             prefix=f".{self.path.name}.", delete=False) as f:
                tmp = Path(f.name)
                json.dump({**self._extra, "seen": self.seen, "events": self.events}, f, allow_nan=False)
                f.flush()
                os.fsync(f.fileno())
                # Detect edits/removal (including corruption) since load/last save rather
                # than replacing someone else's history. This is not a multi-writer lock.
                try:
                    current = _identity(self.path.lstat())
                except FileNotFoundError:
                    current = None
                if current != self._identity:
                    raise OSError(f"History changed outside this store; refusing to overwrite {self.path}")
                os.replace(tmp, self.path)
                tmp = None
                self._identity = _identity(os.fstat(f.fileno()))
            os.fsync(directory)  # the rename itself must also survive a crash
        finally:
            try:
                if tmp is not None:
                    tmp.unlink(missing_ok=True)
            finally:
                os.close(directory)
