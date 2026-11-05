"""Shared pytest fixtures.

Every test runs against an isolated temp SQLite DB and temp storage dir so
the real ``monitoring.db`` and ``storage/`` are never touched. Env vars are
set here, at conftest import time, before ``server.main`` (and therefore the
SQLAlchemy engine) is imported inside fixtures.
"""
import os
import tempfile

import pytest

# Isolated DB + storage for the whole test session. Set before importing the app.
_TMP = tempfile.mkdtemp(prefix="cybermon-test-")
os.environ["DATABASE_URL"] = f"sqlite:///{os.path.join(_TMP, 'test.db')}"
os.environ["STORAGE_ROOT"] = os.path.join(_TMP, "storage")
os.environ.setdefault("JWT_SECRET", "test-secret")


@pytest.fixture(scope="session")
def client():
    """A FastAPI TestClient with startup events run (tables created, admin seeded)."""
    import main  # imported late so the env above is in effect
    from fastapi.testclient import TestClient

    with TestClient(main.app) as c:
        yield c


@pytest.fixture(autouse=True)
def _reset_rate_limits():
    """Reset slowapi rate limits before and after every test so tests don't pollute each other."""
    import main
    if hasattr(main, "limiter") and main.limiter:
        main.limiter.limiter.storage.reset()
    yield
    if hasattr(main, "limiter") and main.limiter:
        main.limiter.limiter.storage.reset()


@pytest.fixture()
def admin_token(client):
    """Bearer token for the bootstrapped SuperAdmin (dev seed)."""
    resp = client.post("/auth/login", data={"username": "admin", "password": "changeme123"})
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]
