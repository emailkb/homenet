"""Pi-hole v6 REST adapter. One session, reused; re-login once on 401."""
import threading

import httpx

BLOCKED_PREFIXES = ("GRAVITY", "REGEX", "DENYLIST", "EXTERNAL_BLOCKED")


def is_blocked_status(status: str) -> bool:
    return (status or "").upper().startswith(BLOCKED_PREFIXES)


class PiholeSource:
    def __init__(self, host: str, password: str):
        self.base = f"http://{host}/api"
        self._password = password
        self._sid: str | None = None
        self._http = httpx.Client(timeout=8)
        self._lock = threading.Lock()

    # --- plumbing -----------------------------------------------------------
    def _login(self):
        r = self._http.post(f"{self.base}/auth", json={"password": self._password})
        r.raise_for_status()
        session = r.json()["session"]
        if not session.get("valid"):
            raise PermissionError(session.get("message") or "Pi-hole login refused")
        self._sid = session["sid"]

    def _req(self, method: str, path: str, **kw):
        with self._lock:
            for attempt in (1, 2):
                if self._sid is None:
                    self._login()
                r = self._http.request(method, f"{self.base}{path}",
                                       headers={"X-FTL-SID": self._sid}, **kw)
                if r.status_code == 401 and attempt == 1:
                    self._sid = None
                    continue
                r.raise_for_status()
                return r.json() if r.content else {}

    # --- reads --------------------------------------------------------------
    def fast(self) -> dict:
        """Cheap calls made on every poll."""
        blocking = self._req("GET", "/dns/blocking")
        summary = self._req("GET", "/stats/summary")
        all_clients = self._req("GET", "/stats/top_clients", params={"count": 100})
        blocked_clients = self._req("GET", "/stats/top_clients", params={"count": 100, "blocked": "true"})
        q = summary.get("queries", {})
        by_ip = {}
        for c in all_clients.get("clients", []):
            by_ip[c.get("ip")] = {"queries": c.get("count", 0), "blocked": 0}
        for c in blocked_clients.get("clients", []):
            by_ip.setdefault(c.get("ip"), {"queries": 0, "blocked": 0})["blocked"] = c.get("count", 0)
        return {
            "blocking": blocking.get("blocking"),
            "timer": blocking.get("timer"),
            "total": q.get("total", 0), "blocked": q.get("blocked", 0),
            "percent": q.get("percent_blocked", 0),
            "gravity": summary.get("gravity", {}).get("domains_being_blocked", 0),
            "clients_by_ip": by_ip,
        }

    def slow(self) -> dict:
        """Heavier calls, made every few polls."""
        history = self._req("GET", "/history").get("history", [])
        top_blocked = self._req("GET", "/stats/top_domains", params={"count": 10, "blocked": "true"})
        return {
            "history": [{"ts": h["timestamp"], "total": h["total"], "blocked": h["blocked"]} for h in history],
            "top_blocked": top_blocked.get("domains", []),
        }

    def queries(self, length: int = 30) -> list[dict]:
        rows = self._req("GET", "/queries", params={"length": length}).get("queries", [])
        return [{
            "time": r.get("time"), "domain": r.get("domain"),
            "client": (r.get("client") or {}).get("name") or (r.get("client") or {}).get("ip"),
            "client_ip": (r.get("client") or {}).get("ip"),
            "status": r.get("status"), "blocked": is_blocked_status(r.get("status", "")),
        } for r in rows]

    # --- writes -------------------------------------------------------------
    def set_blocking(self, enabled: bool, timer: int | None = None):
        body = {"blocking": enabled}
        if timer:
            body["timer"] = int(timer)
        self._req("POST", "/dns/blocking", json=body)

    def add_domain(self, domain: str, kind: str):
        """kind: 'allow' or 'deny'. Exact-match entries only."""
        self._req("POST", f"/domains/{kind}/exact",
                  json={"domain": domain, "comment": "added from homenet", "enabled": True})
