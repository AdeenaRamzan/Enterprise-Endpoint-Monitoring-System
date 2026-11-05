"""Phase 1.3 agent enrollment / token / revoke tests."""
import pytest
from starlette.websockets import WebSocketDisconnect


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _new_token(client, admin_token, max_uses=1, hours=24):
    r = client.post(
        "/api/enrollment/tokens",
        json={"max_uses": max_uses, "expires_in_hours": hours},
        headers=_auth(admin_token),
    )
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _enroll(client, token, host="host-1"):
    return client.post(
        "/api/agents/enroll",
        json={
            "token": token,
            "hostname": host,
            "machine_guid": "guid-" + host,
            "os_version": "Windows 11",
            "agent_version": "1.0.0",
        },
    )


def test_enrollment_token_requires_admin(client):
    r = client.post("/api/enrollment/tokens", json={"max_uses": 1, "expires_in_hours": 1})
    assert r.status_code == 401  # no bearer token at all


def test_full_enroll_and_token_exchange(client, admin_token):
    tok = _new_token(client, admin_token)
    r = _enroll(client, tok, "alpha")
    assert r.status_code == 200, r.text
    agent_id = r.json()["agent_id"]
    secret = r.json()["agent_secret"]
    assert agent_id.startswith("agt_") and len(secret) >= 16

    # Exchange secret -> short-lived JWT
    r = client.post("/api/agents/token", json={"agent_id": agent_id, "agent_secret": secret})
    assert r.status_code == 200, r.text
    assert r.json()["access_token"]
    assert r.json()["expires_in"] == 15 * 60


def test_bad_secret_rejected(client, admin_token):
    tok = _new_token(client, admin_token)
    agent_id = _enroll(client, tok, "beta").json()["agent_id"]
    r = client.post("/api/agents/token", json={"agent_id": agent_id, "agent_secret": "x" * 32})
    assert r.status_code == 401


def test_token_single_use_exhausts(client, admin_token):
    tok = _new_token(client, admin_token, max_uses=1)
    assert _enroll(client, tok, "gamma").status_code == 200
    # second use of a 1-use token is refused
    assert _enroll(client, tok, "gamma2").status_code == 403


def test_invalid_token_refused(client):
    assert _enroll(client, "not-a-real-token").status_code == 403


def test_revoke_blocks_token_exchange(client, admin_token):
    tok = _new_token(client, admin_token)
    enr = _enroll(client, tok, "delta").json()
    agent_id, secret = enr["agent_id"], enr["agent_secret"]
    # works before revoke
    assert client.post("/api/agents/token",
                       json={"agent_id": agent_id, "agent_secret": secret}).status_code == 200
    # revoke
    assert client.post(f"/api/agents/{agent_id}/revoke",
                       headers=_auth(admin_token)).status_code == 200
    # refused after revoke
    assert client.post("/api/agents/token",
                       json={"agent_id": agent_id, "agent_secret": secret}).status_code == 401


def test_heartbeat_ws_requires_agent_token(client):
    """WS connect with no token is rejected (closed), not accepted."""
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/agent_heartbeat") as ws:
            ws.send_json({"msg_type": "heartbeat", "employee_id": "x", "status": "active"})
            ws.receive_json()


def test_heartbeat_ws_accepts_valid_agent_token(client, admin_token):
    tok = _new_token(client, admin_token)
    enr = _enroll(client, tok, "epsilon").json()
    jwt = client.post("/api/agents/token",
                      json={"agent_id": enr["agent_id"], "agent_secret": enr["agent_secret"]}
                      ).json()["access_token"]
    # Should connect without raising; send a heartbeat (no response expected).
    with client.websocket_connect(f"/ws/agent_heartbeat?token={jwt}") as ws:
        ws.send_json({"msg_type": "heartbeat", "employee_id": "epsilon", "status": "active"})


def test_revoke_immediately_drops_open_socket(client, admin_token):
    tok = _new_token(client, admin_token)
    enr = _enroll(client, tok, "zeta").json()
    agent_id = enr["agent_id"]
    jwt = client.post(
        "/api/agents/token",
        json={"agent_id": agent_id, "agent_secret": enr["agent_secret"]},
    ).json()["access_token"]

    with client.websocket_connect(f"/ws/agent_heartbeat?token={jwt}") as ws:
        # Revoke the agent via REST API while socket is open
        rev_resp = client.post(f"/api/agents/{agent_id}/revoke", headers=_auth(admin_token))
        assert rev_resp.status_code == 200

        # Attempting to receive/send on the socket should raise WebSocketDisconnect (code 1008)
        with pytest.raises(WebSocketDisconnect) as exc_info:
            ws.receive_json()
        assert exc_info.value.code == 1008

