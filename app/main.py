"""homenet: one page for the Deco mesh and the Pi-hole.

A background poller refreshes shared state and pushes each new overview to every open page over
Server-Sent Events. Polling is fast while a page is open and slow when nobody is watching, so the
(slow) Deco is not hammered for no reason."""
import asyncio
import contextlib
import copy
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from tplink_deco_api.exceptions import AuthenticationError

from . import config
from .audit import ActionAudit
from .deco import DecoSource
from .pihole import PiholeSource
from .store import Store, now_iso

ROOT = Path(__file__).resolve().parent.parent
audit = ActionAudit(ROOT / 'data' / 'actions.sqlite3')
store = Store(ROOT / "data" / "seen.json")
(ROOT / "data").mkdir(exist_ok=True)
try:   # data/snapshot.json is private to your network and not in git; without it the page starts empty
    SNAPSHOT = json.loads((ROOT / "data" / "snapshot.json").read_text())
except FileNotFoundError:
    SNAPSHOT = {"captured_at": now_iso(), "devices": [], "nodes": [
        {"mac": "", "name": "Deco", "role": "master", "ip": "", "model": "", "firmware": "", "online": True}]}

# Shared state, rebuilt by the background poller. Browser tabs only read it.
S = {
    "overview": None, "version": 0,
    "queries": [],
    "deco": None, "pihole": None,            # source objects, created when a secret exists
    "deco_error": None, "pihole_error": None,
    "deco_retry_at": 0.0, "pihole_retry_at": 0.0,
    "deco_bad_secret": None, "pihole_bad_secret": None,
    "pihole_slow": {}, "tick": 0,
    "deco_last": None, "pihole_last": None,   # (time, data) of the last good poll
}
STALE_AFTER = 45     # seconds a device may hiccup before its last good data stops being shown
POLL_LOCK = threading.Lock()          # the poller and button actions must not poll at the same time
POOL = ThreadPoolExecutor(max_workers=4)
SUBS: set[asyncio.Queue] = set()      # one queue per open page
WAKE: asyncio.Event | None = None


def _is_auth_failure(e: Exception) -> bool:
    """A rejected password (not a network problem). These are never retried with the same secret."""
    if isinstance(e, (AuthenticationError, PermissionError)):
        return True
    return isinstance(e, httpx.HTTPStatusError) and e.response.status_code in (401, 403)


def _connect():
    for name, cls, host in (("deco", DecoSource, config.DECO_HOST), ("pihole", PiholeSource, config.PIHOLE_HOST)):
        pw = config.secret(name)
        if S[name] is None and pw and pw != S[f"{name}_bad_secret"]:
            S[name] = cls(host, pw)
            if S[f"{name}_bad_secret"] is not None:   # the user saved a new secret: forget the old failure
                S[f"{name}_bad_secret"] = None
                S[f"{name}_error"] = None


def _poll_deco(now: float):
    """Returns (state, data). state: live | snapshot | error."""
    if S["deco"] and now >= S["deco_retry_at"]:
        try:
            data = S["deco"].poll()
            S["deco_error"] = None
            S["deco_last"] = (time.time(), data)   # when the answer arrived, not when the poll started
            return "live", data
        except Exception as e:
            S["deco_error"] = f"{type(e).__name__}: {e}"
            if _is_auth_failure(e):
                S["deco_bad_secret"] = S["deco"]._password
                S["deco_error"] = "Deco rejected the password. Not retrying until you save a new one (setup_credentials.py)."
                S["deco"] = None
                return "error", None
            S["deco_retry_at"] = now + 5        # hiccup, not a rejected password: keep the source (it re-logs in by itself)
    elif not S["deco"] and not S["deco_bad_secret"]:
        return "snapshot", None
    last = S["deco_last"]                       # ride out a hiccup with the last good data for a while
    if last and now - last[0] < STALE_AFTER:
        return "live", copy.deepcopy(last[1])
    return "error", None


def _poll_pihole(now: float):
    """Returns (state, summary dict or None). state: live | off | error."""
    if S["pihole"] and now >= S["pihole_retry_at"]:
        try:
            ph = S["pihole"].fast()
            if S["tick"] % 15 == 0 or not S["pihole_slow"]:
                S["pihole_slow"] = S["pihole"].slow()
            S["queries"] = S["pihole"].queries(30)
            S["pihole_error"] = None
            S["pihole_last"] = (time.time(), copy.deepcopy(ph))
            return "live", ph
        except Exception as e:
            S["pihole_error"] = f"{type(e).__name__}: {e}"
            if _is_auth_failure(e):
                S["pihole_bad_secret"] = S["pihole"]._password
                S["pihole_error"] = "Pi-hole rejected the password. Not retrying until you save a new one (setup_credentials.py)."
                S["pihole"] = None
                return "error", None
            S["pihole_retry_at"] = now + 5      # hiccup: keep the source and session, try again soon
    elif not S["pihole"] and not S["pihole_bad_secret"]:
        return "off", None
    last = S["pihole_last"]
    if last and now - last[0] < STALE_AFTER:
        return "live", copy.deepcopy(last[1])
    return "error", None


def poll_once():
    with POLL_LOCK:
        t0 = time.time()
        _connect()
        f_deco, f_ph = POOL.submit(_poll_deco, t0), POOL.submit(_poll_pihole, t0)   # in parallel
        deco_state, deco_data = f_deco.result()
        ph_state, ph = f_ph.result()

        live = deco_state == "live"
        if not live:
            deco_data = {"devices": [dict(d) for d in SNAPSHOT["devices"]],
                         "nodes": SNAPSHOT["nodes"], "internet_up": None}
        store.update(deco_data["devices"], record_events=live)

        if ph:
            by_ip = ph.pop("clients_by_ip")
            for d in deco_data["devices"]:
                d["dns"] = by_ip.get(d["ip"])
            ph.update(S["pihole_slow"])
        else:
            for d in deco_data["devices"]:
                d["dns"] = None

        devices = deco_data["devices"]
        online = [d for d in devices if d["online"]]
        bands: dict[str, int] = {}
        for d in online:
            bands[d["band"]] = bands.get(d["band"], 0) + 1
        S["version"] += 1
        S["overview"] = {
            "version": S["version"],
            "source": {
                "deco": deco_state, "pihole": ph_state,
                "deco_error": S["deco_error"], "pihole_error": S["pihole_error"],
                "updated": now_iso(), "snapshot_at": SNAPSHOT["captured_at"],
                "deco_data_at": datetime.fromtimestamp(S["deco_last"][0]).astimezone().isoformat(timespec="seconds") if live and S["deco_last"] else None,
                "poll_ms": round((time.time() - t0) * 1000),
            },
            "devices": devices, "nodes": deco_data["nodes"] or SNAPSHOT["nodes"], "internet_up": deco_data["internet_up"],
            "totals": {"online": len(online), "down": sum(d["down"] for d in online),
                       "up": sum(d["up"] for d in online), "bands": bands},
            "pihole": ph, "queries": S["queries"] if ph else [], "events": store.events[-40:][::-1],
        }
        S["tick"] += 1


def notify():
    for q in list(SUBS):
        with contextlib.suppress(asyncio.QueueFull):
            q.put_nowait(1)


async def run(fn, *a):
    return await asyncio.get_running_loop().run_in_executor(None, fn, *a)


async def refresh_now():
    await run(poll_once)
    notify()


async def poller():
    global WAKE
    WAKE = asyncio.Event()
    while True:
        try:
            await refresh_now()
        except Exception as e:  # never let the loop die
            print("poll error:", e)
        delay = config.POLL_ACTIVE if SUBS else config.POLL_IDLE
        WAKE.clear()
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(WAKE.wait(), timeout=delay)


@contextlib.asynccontextmanager
async def lifespan(app):
    task = asyncio.create_task(poller())
    yield
    task.cancel()


app = FastAPI(lifespan=lifespan)


def guard(request: Request):
    """Writes need a custom header: a cross-site page cannot send it without a preflight."""
    if request.headers.get("x-homenet") != "1":
        raise HTTPException(403, "missing X-Homenet header")


def need_live(name: str):
    src = S[name]
    if src is None:
        raise HTTPException(409, f"{name} is not connected. Run setup_credentials.py first.")
    return src


@app.get("/api/overview")
def overview():
    if S["overview"] is None:
        raise HTTPException(503, "first poll still running")
    return S["overview"]


@app.get("/api/stream")
async def stream(request: Request):
    """Server-Sent Events: sends the current overview, then a new one after every poll."""
    q: asyncio.Queue = asyncio.Queue(maxsize=1)
    SUBS.add(q)
    if WAKE is not None:
        WAKE.set()      # a page just opened: poll now instead of waiting out the idle delay

    async def gen():
        last = 0
        try:
            while True:
                if S["overview"] is not None and S["version"] != last:
                    last = S["version"]
                    yield f"data: {json.dumps(S['overview'])}\n\n"
                try:
                    await asyncio.wait_for(q.get(), timeout=15)
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
                if await request.is_disconnected():
                    break
        finally:
            SUBS.discard(q)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/pihole/queries")
def pihole_queries():
    return S["queries"]


class Rename(BaseModel):
    name: str


from .pihole import Blocking  # shared with the adapter so direct calls cannot bypass the timer cap


class Domain(BaseModel):
    domain: str
    kind: str  # allow | deny


def find_device(mac: str):
    for d in (S["overview"] or {}).get("devices", []):
        if d["mac"] == mac:
            return d
    raise HTTPException(404, "unknown device")


@app.post("/api/devices/{mac}/block")
async def block(mac: str, request: Request):
    guard(request)
    d = find_device(mac)
    await run(audit.call, 'block', mac, need_live("deco").block, mac, d["name"], d.get("client_type", ""))
    await refresh_now()
    return {"ok": True}


@app.post("/api/devices/{mac}/unblock")
async def unblock(mac: str, request: Request):
    guard(request)
    await run(audit.call, 'unblock', mac, need_live("deco").unblock, mac)
    await refresh_now()
    return {"ok": True}


@app.post("/api/devices/{mac}/rename")
async def rename(mac: str, body: Rename, request: Request):
    guard(request)
    name = body.name.strip()[:48]
    if not name:
        raise HTTPException(400, "name is empty")
    await run(audit.call, 'rename', mac, need_live("deco").rename, mac, name)
    await refresh_now()
    return {"ok": True}


@app.post("/api/pihole/blocking")
async def pihole_blocking(body: Blocking, request: Request):
    guard(request)
    await run(audit.call, 'resume' if body.enabled else 'pause', '' if body.enabled else f'{body.timer}s', need_live("pihole").set_blocking, body.enabled, body.timer)
    await refresh_now()
    return {"ok": True}


@app.post("/api/pihole/domains")
async def pihole_domain(body: Domain, request: Request):
    guard(request)
    if body.kind not in ("allow", "deny"):
        raise HTTPException(400, "kind must be allow or deny")
    domain = body.domain.strip().lower()
    if not domain or " " in domain or "/" in domain:
        raise HTTPException(400, "not a valid domain")
    await run(audit.call, body.kind + '-domain', domain, need_live("pihole").add_domain, domain, body.kind)
    await refresh_now()
    return {"ok": True}


@app.get('/api/network-quality')
def network_quality():
    try:
        return json.loads((ROOT / 'data' / 'quality.json').read_text())
    except (OSError, ValueError):
        raise HTTPException(503, 'No connectivity sample available')


app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


@app.get("/")
def index():
    return FileResponse(ROOT / "static" / "index.html", headers={"Cache-Control": "no-cache"})
