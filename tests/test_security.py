"""Phase 1.4 / 1.6 security tests."""
import auth


def test_public_api_blocked_by_default(client):
    """R-01: unauthenticated /public/* surface is 404 when the gate is off."""
    for path in ("/public/status", "/public/users", "/public/remote/start/x"):
        r = client.get(path)
        assert r.status_code == 404, f"{path} -> {r.status_code}"


def test_security_headers_present(client):
    r = client.get("/health")
    assert r.headers.get("x-content-type-options") == "nosniff"
    assert r.headers.get("x-frame-options") == "DENY"
    assert "referrer-policy" in r.headers


def test_argon2_hash_and_verify():
    h = auth.hash_password("correct horse battery staple")
    assert h.startswith("$argon2")
    assert auth.verify_password("correct horse battery staple", h)
    assert not auth.verify_password("wrong", h)


def test_legacy_bcrypt_hash_still_verifies_and_needs_rehash():
    import bcrypt

    legacy = bcrypt.hashpw(b"legacy-pass", bcrypt.gensalt()).decode()
    assert auth.verify_password("legacy-pass", legacy)
    assert not auth.verify_password("nope", legacy)
    assert auth.needs_rehash(legacy) is True
    assert auth.needs_rehash(auth.hash_password("x")) is False


def test_login_lockout_after_max_failures(client):
    """After the configured number of bad attempts the account is locked (429)."""
    from config import settings

    username = "lockme"
    auth.clear_login_failures(username)
    # Exhaust the allowed failures.
    for _ in range(settings.login_max_failures):
        r = client.post("/auth/login", data={"username": username, "password": "bad"})
        assert r.status_code == 401
    # Next attempt is locked, even with any password.
    r = client.post("/auth/login", data={"username": username, "password": "bad"})
    assert r.status_code == 429
    auth.clear_login_failures(username)


def test_successful_login_clears_failures(client):
    auth.clear_login_failures("admin")
    client.post("/auth/login", data={"username": "admin", "password": "wrong"})
    r = client.post("/auth/login", data={"username": "admin", "password": "changeme123"})
    assert r.status_code == 200
    # Counter cleared -> a later single failure does not immediately lock.
    assert auth.login_is_locked("admin")[0] is False


def test_inline_console_contains_escape_html(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "function escapeHtml" in r.text

