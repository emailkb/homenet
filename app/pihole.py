"""Pi-hole v6 over authenticated TLS. Only reads may be replayed after a 401."""
import os
import re
import ssl
import threading
from functools import cached_property

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

BLOCKED_PREFIXES = ("GRAVITY", "REGEX", "DENYLIST", "EXTERNAL_BLOCKED")
MAX_PAUSE_SECONDS = 4 * 60 * 60


class Blocking(BaseModel):
    """The same command validation applies to the HTTP API and direct adapter calls."""
    model_config = ConfigDict(strict=True, extra="forbid")
    enabled: bool
    timer: int | None = Field(default=None, ge=1, le=MAX_PAUSE_SECONDS)

    @model_validator(mode="after")
    def check_timer(self):
        if not self.enabled and self.timer is None:
            raise ValueError("Pausing Pi-hole requires a timer in seconds")
        if self.enabled and self.timer is not None:
            raise ValueError("Resuming Pi-hole must not schedule another pause")
        return self


def pihole_client(host: str) -> httpx.Client:
    """Dial the configured address, but use the certificate's DNS name for TLS and HTTP."""
    target = httpx.URL(f"https://{host}")
    if not target.host or target.userinfo or target.raw_path != b"/" or target.fragment:
        raise ValueError("PIHOLE_HOST must be a host or host:port")
    name = os.environ.get("PIHOLE_TLS_NAME", "pi.hole")
    if len(name) > 253 or not all(re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
                                   for label in name.split(".")):
        raise ValueError("PIHOLE_TLS_NAME must be a DNS hostname without a port")
    ca_file = os.environ.get("PIHOLE_CA_FILE")
    if ca_file == "":
        raise ValueError("PIHOLE_CA_FILE must name a CA bundle or be unset")
    try:
        context = ssl.create_default_context(cafile=ca_file)
    except PermissionError as exc:
        # The poller reserves PermissionError for a rejected password.
        raise ValueError("Cannot read Pi-hole CA bundle") from exc
    context.hostname_checks_common_name = False
    # Some Pi-hole-generated roots omit keyUsage. Opt in only for this machine's
    # loopback service and a single explicitly supplied CA, never for system trust.
    if os.environ.get('PIHOLE_LOCAL_CA_COMPAT') == '1':
        if target.host not in {'127.0.0.1', '::1'} or not ca_file or len(context.get_ca_certs()) != 1:
            raise ValueError('Local CA compatibility requires loopback and one explicit CA')
        context.verify_flags &= ~ssl.VERIFY_X509_STRICT
        assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED

    def set_tls_name(request: httpx.Request):
        request.extensions["sni_hostname"] = name  # httpcore uses this for SNI AND certificate matching

    return httpx.Client(base_url=target.copy_with(path="/api/"), verify=context, timeout=8,
                        headers={"Host": f"{name}:{target.port}" if target.port else name},
                        event_hooks={"request": [set_tls_name]}, trust_env=False, follow_redirects=False)


def login(client: httpx.Client, password: str) -> dict:
    response = client.post("auth", json={"password": password})
    response.raise_for_status()
    session = response.json()["session"]
    if not session.get("valid") or not session.get("sid"):
        raise PermissionError("Pi-hole login refused")
    return session


def is_blocked_status(status: str) -> bool:
    return (status or "").upper().startswith(BLOCKED_PREFIXES)


class PiholeSource:
    def __init__(self, host: str, password: str):
        self._host = host
        self._password = password
        self._sid: str | None = None
        self._lock = threading.Lock()

    # --- plumbing -----------------------------------------------------------
    @cached_property
    def _http(self):
        # A missing CA must fail the Pi-hole operation, not construction of the entire poller.
        return pihole_client(self._host)

    def _req(self, method: str, path: str, **kw):
        with self._lock:
            for attempt in (1, 2):
                if self._sid is None:
                    self._sid = login(self._http, self._password)["sid"]
                r = self._http.request(method, path,
                                       headers={"X-FTL-SID": self._sid}, **kw)
                if r.status_code == 401:
                    self._sid = None
                    if method == "GET" and attempt == 1:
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
        command = Blocking(enabled=enabled, timer=timer)
        body = {"blocking": command.enabled}
        if command.timer is not None:
            body["timer"] = command.timer
        self._req("POST", "/dns/blocking", json=body)

    def add_domain(self, domain: str, kind: str):
        """kind: 'allow' or 'deny'. Exact-match entries only."""
        self._req("POST", f"/domains/{kind}/exact",
                  json={"domain": domain, "comment": "added from homenet", "enabled": True})
