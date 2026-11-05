"""Phase 1.3 agent-side tests: secret storage round-trip + JWT cache logic."""
import importlib
import sys
import time
from pathlib import Path

import pytest

_AGENT = Path(__file__).resolve().parents[1] / "agent"
if str(_AGENT) not in sys.path:
    sys.path.insert(0, str(_AGENT))


@pytest.fixture()
def store(tmp_path, monkeypatch):
    # Redirect storage to a temp dir on both Windows (PROGRAMDATA) and dev.
    monkeypatch.setenv("PROGRAMDATA", str(tmp_path))
    monkeypatch.setenv("CM_STATE_DIR", str(tmp_path / "state"))
    import secret_store
    importlib.reload(secret_store)
    return secret_store


def test_secret_roundtrip(store):
    store.store_secret("agent_secret", "s3cr3t-value-123456")
    assert store.load_secret("agent_secret") == "s3cr3t-value-123456"


def test_missing_secret_is_none(store):
    assert store.load_secret("does_not_exist") is None


def test_delete_secret(store):
    store.store_secret("agent_id", "agt_abc")
    assert store.load_secret("agent_id") == "agt_abc"
    store.delete_secret("agent_id")
    assert store.load_secret("agent_id") is None


def test_token_refresh_logic(store):
    import enrollment
    importlib.reload(enrollment)

    # No token cached -> needs refresh.
    assert enrollment._token_needs_refresh() is True

    # Fresh token far from expiry -> no refresh.
    enrollment._cached_jwt = "jwt"
    enrollment._cached_jwt_expiry = time.time() + 1000
    assert enrollment._token_needs_refresh() is False

    # Within the skew window -> needs refresh.
    enrollment._cached_jwt_expiry = time.time() + 30
    assert enrollment._token_needs_refresh() is True

    enrollment.reset_cache()
    assert enrollment._cached_jwt is None


def test_not_enrolled_raises(store):
    import enrollment
    importlib.reload(enrollment)
    enrollment.reset_cache()
    with pytest.raises(RuntimeError, match="not enrolled"):
        enrollment.get_jwt("http://localhost:8000")
