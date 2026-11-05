"""Generate a local CA and a server certificate for Cyber Monitor (Phase 1.2).

On-prem deployments have no public DNS / public CA, so we mint our own small
CA and a server certificate signed by it. The agent pins the CA's SHA-256
fingerprint (printed at the end) and refuses to talk to any server whose
certificate does not chain to that CA.

Usage:
    python tools/gen_certs.py --out ./certs --host 192.168.1.100 --host cybermon.lan

Outputs (into --out, which should be git-ignored):
    ca.key, ca.crt           - the local CA (keep ca.key SECRET and backed up)
    server.key, server.crt   - the server certificate (serve these with uvicorn)
    ca_fingerprint.txt       - the CA SHA-256 fingerprint for agent pinning

Nothing here is secret-free: treat ca.key / server.key like passwords.
"""
from __future__ import annotations

import argparse
import datetime
import ipaddress
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

CA_VALID_DAYS = 3650      # 10 years
SERVER_VALID_DAYS = 825   # within the 825-day max browsers accept


def _rsa_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=4096)


def _write_key(path: Path, key: rsa.RSAPrivateKey) -> None:
    path.write_bytes(
        key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )


def _write_cert(path: Path, cert: x509.Certificate) -> None:
    path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))


def ca_fingerprint_sha256(cert: x509.Certificate) -> str:
    """Return the CA cert SHA-256 fingerprint as lowercase hex (no colons),
    prefixed 'sha256:' — the exact string the agent pins."""
    return "sha256:" + cert.fingerprint(hashes.SHA256()).hex()


def build_ca() -> tuple[rsa.RSAPrivateKey, x509.Certificate]:
    key = _rsa_key()
    now = datetime.datetime.now(datetime.UTC)
    name = x509.Name([
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Cyber Monitor"),
        x509.NameAttribute(NameOID.COMMON_NAME, "Cyber Monitor Local CA"),
    ])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=1))
        .not_valid_after(now + datetime.timedelta(days=CA_VALID_DAYS))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True, key_cert_sign=True, crl_sign=True,
                content_commitment=False, key_encipherment=False, data_encipherment=False,
                key_agreement=False, encipher_only=False, decipher_only=False,
            ),
            critical=True,
        )
        .sign(key, hashes.SHA256())
    )
    return key, cert


def build_server_cert(
    ca_key: rsa.RSAPrivateKey, ca_cert: x509.Certificate, hosts: list[str]
) -> tuple[rsa.RSAPrivateKey, x509.Certificate]:
    key = _rsa_key()
    now = datetime.datetime.now(datetime.UTC)
    # Build SubjectAltNames: IPs as IPAddress, everything else as DNSName.
    sans: list[x509.GeneralName] = []
    for h in hosts:
        try:
            sans.append(x509.IPAddress(ipaddress.ip_address(h)))
        except ValueError:
            sans.append(x509.DNSName(h))
    cn = hosts[0] if hosts else "localhost"
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)]))
        .issuer_name(ca_cert.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=1))
        .not_valid_after(now + datetime.timedelta(days=SERVER_VALID_DAYS))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.SubjectAlternativeName(sans), critical=False)
        .add_extension(
            x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )
    return key, cert


def generate(out_dir: Path, hosts: list[str]) -> str:
    """Generate CA + server cert into out_dir. Returns the CA fingerprint."""
    out_dir.mkdir(parents=True, exist_ok=True)
    ca_key, ca_cert = build_ca()
    srv_key, srv_cert = build_server_cert(ca_key, ca_cert, hosts)

    _write_key(out_dir / "ca.key", ca_key)
    _write_cert(out_dir / "ca.crt", ca_cert)
    _write_key(out_dir / "server.key", srv_key)
    _write_cert(out_dir / "server.crt", srv_cert)

    fp = ca_fingerprint_sha256(ca_cert)
    (out_dir / "ca_fingerprint.txt").write_text(fp + "\n")
    return fp


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Generate local CA + server TLS cert.")
    parser.add_argument("--out", default="./certs", help="Output directory (default ./certs).")
    parser.add_argument(
        "--host",
        action="append",
        dest="hosts",
        default=None,
        help="A hostname or IP for the server cert SAN. Repeatable. "
        "Defaults to localhost + 127.0.0.1.",
    )
    args = parser.parse_args(argv)
    hosts = args.hosts or ["localhost", "127.0.0.1"]
    out = Path(args.out)
    fp = generate(out, hosts)
    print(f"Wrote CA + server cert to {out.resolve()}")
    print(f"  SANs: {', '.join(hosts)}")
    print(f"  CA fingerprint (pin this in the agent): {fp}")
    print("\nServe the API over TLS with:")
    print(f"  uvicorn main:app --host 0.0.0.0 --port 8443 "
          f"--ssl-keyfile {out / 'server.key'} --ssl-certfile {out / 'server.crt'}")
    print("\nKeep ca.key and server.key SECRET. Back up ca.key — losing it means re-enrolling agents.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
