"""TOTP two-factor authentication helpers (Phase 1 tail).

Uses ``pyotp`` for TOTP secret generation, provisioning URI (for QR codes),
and code verification.  The provisioning URI follows the ``otpauth://`` standard
so any standard authenticator app (Google Authenticator, Authy, 1Password, etc.)
can scan it.

Decision D-009: auth transport stays JWT-bearer; TOTP is added as a second
factor rather than migrating to cookie-sessions + CSRF.
"""

import pyotp


def generate_totp_secret() -> str:
    """Return a new base32-encoded TOTP secret."""
    return pyotp.random_base32()


def get_provisioning_uri(secret: str, username: str, org_name: str = "Cyber Monitor") -> str:
    """Return an ``otpauth://`` URI suitable for QR-code generation."""
    totp = pyotp.TOTP(secret)
    return totp.provisioning_uri(name=username, issuer_name=org_name)


def verify_totp_code(secret: str, code: str) -> bool:
    """Verify a 6-digit TOTP code.  Allows ±1 window (30 s each side)
    to tolerate slight clock drift on the user's device."""
    totp = pyotp.TOTP(secret)
    return totp.verify(code, valid_window=1)
