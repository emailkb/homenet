"""Configuration. Secrets live in the macOS Keychain, never in files."""
import os

DECO_HOST = os.getenv("DECO_HOST", "192.168.68.1")
PIHOLE_HOST = os.getenv("PIHOLE_HOST", "192.168.68.111")
KEYCHAIN_SERVICE = "homenet"
POLL_ACTIVE = float(os.getenv("POLL_ACTIVE", "0.3"))    # pause between polls while a page is open
POLL_IDLE = float(os.getenv("POLL_IDLE", "30"))       # pause between polls when nobody is watching
# After a failed login, wait this long before trying again (Deco counts failed attempts).
LOGIN_BACKOFF_SECONDS = 300


def secret(name: str) -> str | None:
    """Read a secret ('deco' or 'pihole') from the Keychain; None if unset."""
    try:
        import keyring
        return keyring.get_password(KEYCHAIN_SERVICE, name)
    except Exception:
        return None
