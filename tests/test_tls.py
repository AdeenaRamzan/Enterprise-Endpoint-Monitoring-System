"""Phase 1.2 TLS tests: cert generation + agent CA pinning round-trip."""
import importlib.util
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


gen_certs = _load("gen_certs", _ROOT / "tools" / "gen_certs.py")
tls_pin = _load("tls_pin", _ROOT / "agent" / "tls_pin.py")


def test_generate_and_pin_roundtrip(tmp_path):
    fp = gen_certs.generate(tmp_path, ["localhost", "127.0.0.1"])
    assert fp.startswith("sha256:")
    for f in ("ca.key", "ca.crt", "server.key", "server.crt", "ca_fingerprint.txt"):
        assert (tmp_path / f).exists()

    # The agent's independent fingerprint of ca.crt matches what gen_certs reported.
    agent_fp = tls_pin.cert_fingerprint_sha256((tmp_path / "ca.crt").read_bytes())
    assert agent_fp == fp
    # And the pin verifies.
    assert tls_pin.verify_pinned_ca(tmp_path / "ca.crt", fp) == str(tmp_path / "ca.crt")


def test_pin_rejects_wrong_fingerprint(tmp_path):
    gen_certs.generate(tmp_path, ["localhost"])
    with pytest.raises(tls_pin.PinError, match="mismatch"):
        tls_pin.verify_pinned_ca(tmp_path / "ca.crt", "sha256:" + "00" * 32)


def test_pin_rejects_swapped_ca(tmp_path):
    """A different CA file (e.g. a MITM's) fails the pin even though it's a
    valid cert."""
    good = tmp_path / "good"
    evil = tmp_path / "evil"
    good_fp = gen_certs.generate(good, ["localhost"])
    gen_certs.generate(evil, ["localhost"])
    # Pin says 'good', but we present 'evil's CA -> rejected.
    with pytest.raises(tls_pin.PinError):
        tls_pin.verify_pinned_ca(evil / "ca.crt", good_fp)


def test_fingerprint_tolerates_colon_format(tmp_path):
    fp = gen_certs.generate(tmp_path, ["localhost"])
    hex_part = fp.split(":", 1)[1]
    colon_fmt = ":".join(hex_part[i:i + 2] for i in range(0, len(hex_part), 2))
    assert tls_pin.verify_pinned_ca(tmp_path / "ca.crt", colon_fmt)


def test_setup_status_includes_tls_info(client):
    r = client.get("/api/setup/status")
    assert r.status_code == 200
    data = r.json()
    assert "tls_configured" in data
    assert isinstance(data["tls_configured"], bool)


def test_setup_certs_endpoint(client, admin_token):
    r = client.post(
        "/api/setup/certs",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"hosts": ["localhost", "127.0.0.1", "monitor.local"]},
    )
    assert r.status_code == 200
    data = r.json()
    assert data["status"] == "ok"
    assert data["ca_fingerprint"].startswith("sha256:")
    assert "monitor.local" in data["hosts"]
