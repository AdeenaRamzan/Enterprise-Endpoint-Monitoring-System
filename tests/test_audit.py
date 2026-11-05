"""Phase 1.5 admin audit-log tests: coverage + filterable API."""


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_successful_login_is_audited(client, admin_token):
    # admin_token fixture performed a login; it should appear in the trail.
    r = client.get("/api/audit", params={"action": "login"}, headers=_auth(admin_token))
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert any(i["actor"] == "admin" and i["action"] == "login" for i in items)


def test_failed_login_is_audited(client, admin_token):
    import auth
    auth.clear_login_failures("ghost")
    client.post("/auth/login", data={"username": "ghost", "password": "nope"})
    r = client.get("/api/audit", params={"action": "login_failed"}, headers=_auth(admin_token))
    assert r.status_code == 200
    items = r.json()["items"]
    assert any(i["actor"] == "ghost" and i["action"] == "login_failed" for i in items)


def test_audit_requires_owner(client):
    assert client.get("/api/audit").status_code == 401


def test_audit_filters_by_actor_and_action(client, admin_token):
    r = client.get("/api/audit", params={"actor": "admin", "action": "login"},
                   headers=_auth(admin_token))
    assert r.status_code == 200
    body = r.json()
    assert body["total"] >= 1
    assert all(i["actor"] == "admin" and i["action"] == "login" for i in body["items"])


def test_audit_actions_list(client, admin_token):
    r = client.get("/api/audit/actions", headers=_auth(admin_token))
    assert r.status_code == 200
    actions = r.json()["actions"]
    assert "login" in actions
    assert actions == sorted(actions)  # distinct + ordered


def test_audit_records_ip(client, admin_token):
    r = client.get("/api/audit", params={"action": "login"}, headers=_auth(admin_token))
    items = r.json()["items"]
    # TestClient sets a client host, so ip should be populated (not None).
    assert any(i["ip"] for i in items)


def test_pagination_shape(client, admin_token):
    r = client.get("/api/audit", params={"limit": 2, "offset": 0}, headers=_auth(admin_token))
    body = r.json()
    assert body["limit"] == 2 and body["offset"] == 0
    assert len(body["items"]) <= 2
    assert "total" in body
