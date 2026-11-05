"""Phase 1.7 tests: first-run setup wizard, JSON login, /api/* auth enforcement."""


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_setup_status_reports_owner_exists(client):
    # The dev seed created a SuperAdmin, so setup is not needed in this env.
    r = client.get("/api/setup/status")
    assert r.status_code == 200
    body = r.json()
    assert body["needs_setup"] is False
    assert "org_name" in body


def test_setup_owner_refused_once_owner_exists(client):
    r = client.post("/api/setup/owner", json={
        "username": "owner2", "password": "StrongPassw0rd", "org_name": "X",
    })
    assert r.status_code == 403


def test_setup_owner_password_strength(client, monkeypatch):
    """With no owner, a weak password is rejected (400)."""
    import main
    monkeypatch.setattr(main, "_owner_exists", lambda db: False)
    r = client.post("/api/setup/owner", json={
        "username": "weakowner", "password": "short", "org_name": "Acme",
    })
    assert r.status_code == 400
    assert "Password must contain" in r.json()["detail"]


def test_setup_owner_creates_and_logs_in(client, monkeypatch):
    import main
    monkeypatch.setattr(main, "_owner_exists", lambda db: False)
    r = client.post("/api/setup/owner", json={
        "username": "realowner", "password": "Sup3rStrongPass", "org_name": "Acme Inc",
    })
    assert r.status_code == 200, r.text
    assert r.json()["access_token"]
    assert r.json()["role"] == "SuperAdmin"


def test_json_login(client):
    r = client.post("/api/auth/login", json={"username": "admin", "password": "changeme123"})
    assert r.status_code == 200, r.text
    token = r.json()["access_token"]
    me = client.get("/api/auth/me", headers=_auth(token))
    assert me.status_code == 200
    assert me.json()["username"] == "admin"
    assert me.json()["role"] == "SuperAdmin"


def test_api_requires_auth(client):
    """The data surface the console uses is no longer open."""
    for path in ("/api/dashboard/summary", "/api/endpoints", "/api/activity",
                 "/api/alerts", "/api/rules", "/api/video-wall/sessions"):
        assert client.get(path).status_code == 401, f"{path} should require auth"


def test_api_actions_require_auth(client):
    assert client.post("/api/sessions/remote", json={"endpointId": "x"}).status_code == 401
    assert client.post("/api/sessions/s1/blank", json={"blank": True}).status_code == 401
    assert client.post("/api/reports/export").status_code == 401
    assert client.post("/api/rules", json={"name": "r"}).status_code == 401


def test_api_works_with_token(client):
    token = client.post("/api/auth/login",
                        json={"username": "admin", "password": "changeme123"}).json()["access_token"]
    r = client.get("/api/dashboard/summary", headers=_auth(token))
    assert r.status_code == 200


def test_remote_action_is_audited(client):
    token = client.post("/api/auth/login",
                        json={"username": "admin", "password": "changeme123"}).json()["access_token"]
    client.post("/api/sessions/remote", json={"endpointId": "EP-1"}, headers=_auth(token))
    r = client.get("/api/audit", params={"action": "remote_session_start"}, headers=_auth(token))
    assert any(i["action"] == "remote_session_start" for i in r.json()["items"])
