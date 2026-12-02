"""TP-Link Deco adapter.

One shared session, one call at a time (the Deco allows a single admin session and is slow: a read
takes 2-3 s). Every poll fetches only the client list. Slow-changing data (mesh nodes, WAN status,
blocked list, which node each client sits on) is refreshed in a background thread about once a
minute, one call at a time, so it never holds up the live client list."""
import threading

from tplink_deco_api import DecoClient

BAND = {"band2_4": "2.4G", "band5": "5G", "band6": "6G", "wired": "wired"}
SLOW_EVERY = 20      # polls between background refreshes of the slow-changing data


def band_of(connection_type: str, wire_type: str) -> str:
    if wire_type == "wired" or connection_type == "wired":
        return "wired"
    return BAND.get(connection_type, connection_type or "?")


def is_randomized(mac: str) -> bool:
    """Locally-administered bit set: the device is using a private/random MAC."""
    try:
        return bool(int(mac.replace("-", ":").split(":")[0], 16) & 0x02)
    except ValueError:
        return False


class DecoSource:
    def __init__(self, host: str, password: str):
        self.host = host
        self._password = password
        self._client: DecoClient | None = None
        self._lock = threading.Lock()
        self._n = 0
        self._slow_busy = False
        self._slow = {"nodes": [], "inet_up": None, "blocked": set(), "node_of": {}}

    def _login(self) -> DecoClient:
        if self._client is None:
            client = DecoClient(self.host, "admin", self._password, timeout=30)
            client.login()
            self._client = client
        return self._client

    def _call(self, fn, retry: bool = True):
        """Run one SDK call under the lock. On failure drop the session and (optionally) retry once."""
        with self._lock:
            try:
                return fn(self._login())
            except Exception:
                if not retry:
                    raise
                self._client = None
                return fn(self._login())

    # --- background refresh of slow-changing data ---------------------------
    def _refresh_slow(self):
        def step(fn):
            try:
                return self._call(fn, retry=False)   # a failed side call must not drop the live session
            except Exception:
                return None
        try:
            nodes = step(lambda c: c.get_device_list())
            if nodes:
                self._slow["nodes"] = nodes
            node_of = {}
            for n in self._slow["nodes"]:           # which node each client is attached to
                clients = step(lambda c, n=n: c.get_client_list(n.mac))
                for cl in clients or []:
                    node_of[cl.mac] = n.custom_nickname or n.nickname or n.mac
            if node_of:
                self._slow["node_of"] = node_of
            internet = step(lambda c: c.get_internet_status())
            if internet is not None:
                st = str(internet.ipv4.inet_status).lower()
                # Observed on this Deco: 'online' while connected. Anything unrecognised stays unknown.
                self._slow["inet_up"] = True if st in ("online", "connected") else False if st in ("offline", "disconnected") else None
            blocked = step(lambda c: {b.mac for b in c.clients.get_blocked()})
            if blocked is not None:
                self._slow["blocked"] = blocked
        finally:
            self._slow_busy = False

    def _kick_slow(self):
        if not self._slow_busy:
            self._slow_busy = True
            threading.Thread(target=self._refresh_slow, daemon=True, name="deco-slow").start()

    # --- the live poll ------------------------------------------------------
    def poll(self) -> dict:
        self._n += 1
        if self._n % SLOW_EVERY == 3:       # not on the first polls: let the live list arrive first
            self._kick_slow()
        clients = self._call(lambda c: c.get_client_list())
        nodes, inet_up, blocked, node_of = (self._slow[k] for k in ("nodes", "inet_up", "blocked", "node_of"))
        devices = [{
            "mac": c.mac, "name": c.name or c.mac, "ip": c.ip,
            "band": band_of(c.connection_type, c.wire_type),
            "down": c.down_speed, "up": c.up_speed, "online": c.online,
            "client_type": c.client_type, "randomized": is_randomized(c.mac),
            "blocked": c.mac in blocked, "node": node_of.get(c.mac),
        } for c in clients]
        node_list = [{
            "mac": n.mac, "name": n.custom_nickname or n.nickname or n.mac,
            "role": n.role, "ip": n.device_ip, "model": n.device_model,
            "firmware": n.software_ver, "online": str(n.group_status).lower() != "disconnected",
        } for n in nodes]
        return {"devices": devices, "nodes": node_list, "internet_up": inet_up}

    # --- writes -------------------------------------------------------------
    def block(self, mac: str, name: str, client_type: str):
        self._call(lambda c: c.clients.block(mac, name, client_type))
        self._slow["blocked"] = self._slow["blocked"] | {mac}      # show it at once, then confirm in the background
        self._kick_slow()

    def unblock(self, mac: str):
        self._call(lambda c: c.clients.unblock(mac))
        self._slow["blocked"] = self._slow["blocked"] - {mac}
        self._kick_slow()

    def rename(self, mac: str, name: str):
        self._call(lambda c: c.clients.update(mac, name))
