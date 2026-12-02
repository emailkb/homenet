"""Store the Deco and Pi-hole passwords in the macOS Keychain, after testing them.

Run this yourself in a terminal (it prompts with hidden input):
    cd ~/projects/homenet && .venv/bin/python setup_credentials.py
Press Enter at a prompt to skip that device.
"""
import getpass

import httpx
import keyring

from app import config
from tplink_deco_api import DecoClient


def test_deco(pw: str) -> str | None:
    try:
        DecoClient(config.DECO_HOST, "admin", pw, timeout=10).login()
        return None
    except Exception as e:
        return f"{type(e).__name__}: {e}"


def test_pihole(pw: str) -> str | None:
    try:
        r = httpx.post(f"http://{config.PIHOLE_HOST}/api/auth", json={"password": pw}, timeout=8)
        s = r.json().get("session", {})
        if not s.get("valid"):
            return s.get("message") or f"HTTP {r.status_code}"
        if s.get("totp"):
            return "2FA is on: create an app password in Pi-hole (Settings) and use that"
        httpx.delete(f"http://{config.PIHOLE_HOST}/api/auth", headers={"X-FTL-SID": s["sid"]}, timeout=8)
        return None
    except Exception as e:
        return f"{type(e).__name__}: {e}"


def ask(label: str, name: str, tester):
    have = keyring.get_password(config.KEYCHAIN_SERVICE, name)
    hint = "already saved, Enter to keep it" if have else "Enter to skip"
    pw = getpass.getpass(f"{label}, password ({hint}): ")
    if not pw:
        print(f"  {name}: {'kept the saved one' if have else 'skipped'}")
        return
    again = getpass.getpass("  type it again to confirm: ")
    if again != pw:
        print(f"  {name}: the two entries differ. Nothing saved. Run this again.")
        return
    err = tester(pw)
    if err and ("Errno 65" in err or "No route to host" in err):
        # macOS can let curl through but block this Python from the home network when launched
        # from Terminal. The server (which can reach the device) tests the password instead and
        # shows the result in the page header; a rejected password is never retried.
        print(f"  {name}: could not test from this Terminal (macOS network privacy). Saving untested;")
        print("  the server will test it on its next poll and the page header will show the result.")
        err, untested = None, True
    else:
        untested = False
    if err:
        print(f"  {name}: login FAILED ({err}). Nothing saved.")
        return
    keyring.set_password(config.KEYCHAIN_SERVICE, name, pw)
    status = "saved to Keychain, NOT yet tested" if untested else "login OK, saved to Keychain"
    print(f"  {name}: {status} (service '{config.KEYCHAIN_SERVICE}').")


if __name__ == "__main__":
    print("Deco must not have the TP-Link app open as admin during the test (one admin session at a time).")
    ask(f"Deco owner ({config.DECO_HOST})", "deco", test_deco)
    ask(f"Pi-hole app password ({config.PIHOLE_HOST})", "pihole", test_pihole)
    print("Done. If the server is running, the page goes live within about 5 seconds.")
