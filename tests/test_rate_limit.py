"""Tests for rate limiting (Phase 1.6 / slowapi)."""


def test_rate_limiting_enforcement(client):
    # Testing that rapid requests beyond limit trigger 429
    # Login has a limit (e.g., rate_limit_login = 10/minute)
    # We send requests until we hit 429 or verify headers
    responses = []
    for _ in range(25):
        resp = client.post(
            "/api/auth/login",
            json={"username": "nonexistent", "password": "wrongpassword123"},
        )
        responses.append(resp.status_code)
        if resp.status_code == 429:
            break

    # At least one request should have been 429 (either from lockout or slowapi rate limiting)
    assert 429 in responses
