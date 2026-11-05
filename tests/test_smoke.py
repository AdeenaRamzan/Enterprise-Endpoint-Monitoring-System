"""Phase 0.6 smoke tests.

Covers the plan's baseline acceptance: the server starts, the console page
loads, an agent can report an event that reaches the DB, and that event is
then readable through the authenticated API. Uses TestClient (no live
processes, no screen capture), so it runs anywhere including CI.
"""


def test_server_health(client):
    """Server starts and answers health."""
    resp = client.get("/health")
    assert resp.status_code == 200


def test_console_page_loads(client):
    """The backend-served console page renders HTML."""
    resp = client.get("/")
    assert resp.status_code == 200
    assert "text/html" in resp.headers.get("content-type", "")


def test_admin_login(admin_token):
    """The seeded admin can authenticate and gets a token."""
    assert isinstance(admin_token, str) and len(admin_token) > 10


def test_activity_event_reaches_db(client, admin_token):
    """An agent (consent-gated, no JWT) can report an activity event, and it
    is persisted and readable through the authenticated console API."""
    employee_id = "smoke-host-01"

    # 1. Agent posts consent (prerequisite for /activity).
    r = client.post(
        "/consent",
        data={"employee_id": employee_id, "hostname": employee_id, "policy_version": "v1.0"},
    )
    assert r.status_code == 200, r.text

    # 2. Agent reports an activity event.
    r = client.post(
        "/activity",
        data={
            "employee_id": employee_id,
            "event_type": "APP",
            "severity": "info",
            "summary": "smoke test event",
            "occurred_at": "2026-11-05T12:00:00",
            "detail": "{}",
        },
    )
    assert r.status_code == 200, r.text
    assert r.json().get("status") == "recorded"

    # 3. Console reads it back (auth required).
    r = client.get(
        f"/activity/{employee_id}",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert r.status_code == 200, r.text
    events = r.json()
    assert any(e["summary"] == "smoke test event" for e in events)


def test_activity_rejected_without_consent(client):
    """Data minimization guard: no consent on file -> event is refused."""
    r = client.post(
        "/activity",
        data={
            "employee_id": "never-consented",
            "event_type": "APP",
            "severity": "info",
            "summary": "should be rejected",
            "occurred_at": "2026-11-05T12:00:00",
            "detail": "{}",
        },
    )
    assert r.status_code == 403
