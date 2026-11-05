import pyotp


def test_totp_setup_and_confirm_flow(client, admin_token):
    # 1. Setup TOTP
    resp = client.post("/api/auth/totp/setup", headers={"Authorization": f"Bearer {admin_token}"})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert "secret" in data
    assert "provisioning_uri" in data
    assert "admin" in data["provisioning_uri"]
    secret = data["secret"]

    # 2. Confirm with bad code -> 400
    bad_resp = client.post(
        "/api/auth/totp/confirm",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"secret": secret, "code": "000000"},
    )
    assert bad_resp.status_code == 400

    # 3. Confirm with valid code -> 200
    valid_code = pyotp.TOTP(secret).now()
    good_resp = client.post(
        "/api/auth/totp/confirm",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"secret": secret, "code": valid_code},
    )
    assert good_resp.status_code == 200
    assert good_resp.json()["status"] == "totp_enabled"

    # 4. Check /api/auth/me shows totp_enabled: True
    me_resp = client.get("/api/auth/me", headers={"Authorization": f"Bearer {admin_token}"})
    assert me_resp.status_code == 200
    assert me_resp.json()["totp_enabled"] is True

    # 5. Subsequent login requires TOTP
    login_resp = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "changeme123"},
    )
    assert login_resp.status_code == 200
    login_data = login_resp.json()
    assert login_data.get("requires_totp") is True
    assert "totp_token" in login_data
    assert "access_token" not in login_data
    totp_token = login_data["totp_token"]

    # 6. Verify with bad code -> 401
    verify_bad = client.post(
        "/api/auth/totp/verify",
        json={"totp_token": totp_token, "code": "000000"},
    )
    assert verify_bad.status_code == 401

    # 7. Verify with valid code -> 200, returns full access token
    verify_good = client.post(
        "/api/auth/totp/verify",
        json={"totp_token": totp_token, "code": pyotp.TOTP(secret).now()},
    )
    assert verify_good.status_code == 200
    full_token = verify_good.json()["access_token"]
    assert full_token is not None

    # 8. Use new token to access protected endpoint
    audit_resp = client.get("/api/audit", headers={"Authorization": f"Bearer {full_token}"})
    assert audit_resp.status_code == 200

    # 9. SuperAdmin cannot disable TOTP -> 403
    del_resp = client.delete("/api/auth/totp", headers={"Authorization": f"Bearer {full_token}"})
    assert del_resp.status_code == 403
