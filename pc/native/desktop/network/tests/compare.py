"""Test-only oracle. No network, persistent secrets, config, desktop or SDK access."""
import json
import os
import sys
from pathlib import Path

# Site packages have already been located by Python. Subsequent module-level
# lookups are sandboxed to the empty test directory owned by the Rust runner.
here = Path.cwd()
assert not list(here.iterdir())
for name in ("APPDATA", "LOCALAPPDATA", "HOME", "USERPROFILE", "CODEX_HOME", "TMP", "TEMP"):
    os.environ[name] = str(here)

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
import gateway_crypto as old
import secret_store


def temporary_tls():
    from datetime import datetime, timedelta, timezone
    from base64 import b64encode
    from ipaddress import ip_address
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization as ser, hashes
    from cryptography.hazmat.primitives.asymmetric import ec

    def issue(cn, issuer=None):
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, cn)])
        now = datetime.now(timezone.utc)
        b = (x509.CertificateBuilder()
             .subject_name(name).issuer_name(issuer[1].subject if issuer else name)
             .serial_number(x509.random_serial_number()).public_key(key.public_key())
             .not_valid_before(now - timedelta(hours=1)).not_valid_after(now + timedelta(hours=1))
             .add_extension(x509.BasicConstraints(ca=not issuer, path_length=None), critical=True))
        if issuer:
            b = b.add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip_address("127.0.0.1"))]), critical=False)
        return key, b.sign(issuer[0] if issuer else key, hashes.SHA256())

    def encode(cert):
        return b64encode(cert.public_bytes(ser.Encoding.DER)).decode("ascii")

    ca = issue("test root")
    key, cert = issue("loopback", ca)
    der = key.private_bytes(ser.Encoding.DER, ser.PrivateFormat.PKCS8, ser.NoEncryption())
    return dict(key=b64encode(der).decode("ascii"), ca=encode(ca[1]), cert=encode(cert), other=encode(issue("different")[1]))


def handle(data):
    if data.get("tls"):
        return temporary_tls()
    private, public = old.generate_device_identity()
    phone = old.GatewayCrypto("t" * 48, "isolated-pair", "phone-b",
                              private_key=data.get("phonePrivate", private),
                              peer_public_keys={"bridge-a": data["public"]})
    if "response" in data:
        event = phone.decrypt(data["response"], "bridge-a")
        return {"ok": event == {"type": "pong", "text": "中文 ✓"} and phone.received_counters["bridge-a"] == 128}
    assert secret_store.unprotect_secret(data["wrapped"]) == "隔离 Starly 123"
    return dict(phonePrivate=private, phonePublic=public, dpapi=secret_store.protect_secret("旧版临时"),
                fingerprint=old.device_key_fingerprint(data["public"]),
                sealed=phone.encrypt({"type": "ping", "text": "中文 ✓"}, "bridge-a"))


print(json.dumps(handle(json.loads(sys.stdin.buffer.read())), ensure_ascii=True))
