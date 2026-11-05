"""Agent enrollment & token client (Phase 1.3).

Flow:
  1. If no stored agent credentials, POST /api/agents/enroll with the
     enrollment token -> receive and store {agent_id, agent_secret}.
  2. Exchange the secret at POST /api/agents/token for a short-lived JWT,
     cached in memory and refreshed automatically before it expires.
  3. The JWT is passed on the heartbeat WebSocket (?token=...).

The stored secret is protected by secret_store (DPAPI on Windows).
"""
from __future__ import annotations

import time
import uuid

import requests
from secret_store import load_secret, store_secret

AGENT_ID_KEY = "agent_id"
AGENT_SECRET_KEY = "agent_secret"

# Refresh the JWT when it has less than this many seconds left.
_REFRESH_SKEW_SECONDS = 120

_cached_jwt: str | None = None
_cached_jwt_expiry: float = 0.0  # unix epoch seconds


def machine_guid() -> str:
    """Stable per-machine id. On Windows reads the OS MachineGuid; otherwise a
    value generated once and stored."""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography") as k:
            val, _ = winreg.QueryValueEx(k, "MachineGuid")
            return str(val)
    except Exception:
        existing = load_secret("machine_guid")
        if existing:
            return existing
        gen = str(uuid.uuid4())
        store_secret("machine_guid", gen)
        return gen


def is_enrolled() -> bool:
    return bool(load_secret(AGENT_ID_KEY) and load_secret(AGENT_SECRET_KEY))


def enroll(server_url: str, enroll_token: str, *, hostname: str, os_version: str,
           agent_version: str, verify=True, timeout: int = 15) -> str:
    """Enroll with the server and persist the credentials. Returns agent_id."""
    resp = requests.post(
        f"{server_url.rstrip('/')}/api/agents/enroll",
        json={
            "token": enroll_token,
            "hostname": hostname,
            "machine_guid": machine_guid(),
            "os_version": os_version,
            "agent_version": agent_version,
        },
        timeout=timeout,
        verify=verify,
    )
    resp.raise_for_status()
    data = resp.json()
    store_secret(AGENT_ID_KEY, data["agent_id"])
    store_secret(AGENT_SECRET_KEY, data["agent_secret"])
    return data["agent_id"]


def _token_needs_refresh(now: float | None = None) -> bool:
    now = now if now is not None else time.time()
    return (not _cached_jwt) or (now >= _cached_jwt_expiry - _REFRESH_SKEW_SECONDS)


def get_jwt(server_url: str, *, verify=True, timeout: int = 15, force: bool = False) -> str:
    """Return a valid agent JWT, exchanging the stored secret and caching it.
    Refreshes automatically when near expiry."""
    global _cached_jwt, _cached_jwt_expiry
    if not force and not _token_needs_refresh():
        return _cached_jwt

    agent_id = load_secret(AGENT_ID_KEY)
    agent_secret = load_secret(AGENT_SECRET_KEY)
    if not agent_id or not agent_secret:
        raise RuntimeError("Agent is not enrolled (no stored credentials).")

    resp = requests.post(
        f"{server_url.rstrip('/')}/api/agents/token",
        json={"agent_id": agent_id, "agent_secret": agent_secret},
        timeout=timeout,
        verify=verify,
    )
    resp.raise_for_status()
    data = resp.json()
    _cached_jwt = data["access_token"]
    _cached_jwt_expiry = time.time() + int(data.get("expires_in", 900))
    return _cached_jwt


def reset_cache() -> None:
    """Drop the cached JWT (e.g. after a 401 from the server)."""
    global _cached_jwt, _cached_jwt_expiry
    _cached_jwt = None
    _cached_jwt_expiry = 0.0
