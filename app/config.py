"""Configuration. Secrets live in the macOS Keychain, never in files."""
import os

DECO_HOST = os.getenv("DECO_HOST", "192.168.68.1")
PIHOLE_HOST = os.getenv("PIHOLE_HOST", "192.168.68.111")
KEYCHAIN_SERVICE = "homenet"
POLL_ACTIVE = max(10.0, float(os.getenv("POLL_ACTIVE", "12")))  # pause between scheduled active polls
POLL_IDLE = float(os.getenv("POLL_IDLE", "30"))                   # pause between scheduled idle polls
# After a failed login, wait this long before trying again (Deco counts failed attempts).
LOGIN_BACKOFF_SECONDS = 300


def secret(name: str) -> str | None:
    """Read a secret ('deco' or 'pihole') from the Keychain; None if unset."""
    directory = os.environ.get("CREDENTIALS_DIRECTORY")
    if directory:
        from pathlib import Path
        if name not in {"deco", "pihole"}:
            raise ValueError("Unknown Homenet credential")
        return (Path(directory) / name).read_text()
    try:
        import keyring
        return keyring.get_password(KEYCHAIN_SERVICE, name)
    except Exception:
        return None
