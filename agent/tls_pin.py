"""Agent-side TLS CA pinning (Phase 1.2).

On-prem servers use a private CA (see tools/gen_certs.py). The agent is given
that CA certificate plus its expected SHA-256 fingerprint. Before trusting the
CA file, the agent checks the file's fingerprint equals the pinned value — so a
swapped or MITM CA file is rejected — and then uses only that CA to verify the
server. It refuses any server whose certificate does not chain to this CA.

No third-party crypto dependency is required here: fingerprinting a PEM cert is
done with hashlib over the DER bytes, so this works inside the frozen agent.
"""
from __future__ import annotations

import base64
import hashlib
import re
import ssl
from pathlib import Path


class PinError(Exception):
    """Raised when the CA file does not match the pinned fingerprint."""


_PEM_RE = re.compile(
    rb"-----BEGIN CERTIFICATE-----(.+?)-----END CERTIFICATE-----",
    re.DOTALL,
)


def _first_cert_der(pem_bytes: bytes) -> bytes:
    m = _PEM_RE.search(pem_bytes)
    if not m:
        raise PinError("No PEM certificate found in CA file")
    b64 = b"".join(m.group(1).split())
    return base64.b64decode(b64)


def cert_fingerprint_sha256(pem_bytes: bytes) -> str:
    """SHA-256 fingerprint of the first certificate in a PEM blob, formatted
    exactly as tools/gen_certs.py emits it: 'sha256:' + lowercase hex."""
    der = _first_cert_der(pem_bytes)
    return "sha256:" + hashlib.sha256(der).hexdigest()


def _normalize(fp: str) -> str:
    """Canonicalize a fingerprint for comparison: 'sha256:' + lowercase hex,
    tolerating a missing prefix or colon-separated hex bytes."""
    hex_part = fp.strip().lower().replace("sha256:", "").replace(":", "")
    return "sha256:" + hex_part


def verify_pinned_ca(ca_path: str | Path, expected_fingerprint: str) -> str:
    """Check the CA file matches the pinned fingerprint. Returns the CA path
    on success; raises PinError on mismatch or a missing file."""
    ca_path = Path(ca_path)
    if not ca_path.exists():
        raise PinError(f"Pinned CA file not found: {ca_path}")
    actual = cert_fingerprint_sha256(ca_path.read_bytes())
    if _normalize(actual) != _normalize(expected_fingerprint):
        raise PinError(
            f"CA fingerprint mismatch — refusing to trust server.\n"
            f"  expected: {expected_fingerprint}\n  actual:   {actual}"
        )
    return str(ca_path)


def make_ssl_context(ca_path: str | Path, expected_fingerprint: str) -> ssl.SSLContext:
    """Build an SSLContext that trusts ONLY the pinned CA (for websockets and
    manual TLS). Verifies the fingerprint first."""
    verify_pinned_ca(ca_path, expected_fingerprint)
    ctx = ssl.create_default_context(cafile=str(ca_path))
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED
    return ctx


def requests_verify(ca_path: str | Path, expected_fingerprint: str) -> str:
    """Return the CA path to pass as requests' ``verify=`` after confirming the
    pin. Using the private CA as the only trust anchor means requests rejects
    any server not signed by it."""
    return verify_pinned_ca(ca_path, expected_fingerprint)
