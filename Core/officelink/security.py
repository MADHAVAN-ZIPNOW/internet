"""Certificates, pairing codes, authentication and secret storage.

No custom cryptography: TLS 1.3 from OpenSSL, SHA-256, HMAC-SHA256 and Windows DPAPI.
"""
import base64
import datetime
import hashlib
import hmac
import json
import os
import secrets
import ssl
import sys
from pathlib import Path

PAIRING_PREFIX = "OLT1-"


def make_certificate(cert_path: Path, key_path: Path) -> None:
    """Create the office gateway's self-signed certificate (once)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "OfficeLink Gateway")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=3650))
        .sign(key, hashes.SHA256())
    )
    cert_path.parent.mkdir(parents=True, exist_ok=True)
    key_path.write_bytes(key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ))
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))


def fingerprint_of_pem(cert_path: Path) -> str:
    der = ssl.PEM_cert_to_DER_cert(cert_path.read_text())
    return hashlib.sha256(der).hexdigest()


def server_context(cert_path: Path, key_path: Path) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.load_cert_chain(str(cert_path), str(key_path))
    return ctx


def client_context() -> ssl.SSLContext:
    # The certificate is self-signed, so CA validation cannot apply. The caller MUST
    # call check_fingerprint() right after the handshake, before sending anything.
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def check_fingerprint(ssl_object, expected: str) -> None:
    der = ssl_object.getpeercert(binary_form=True)
    actual = hashlib.sha256(der or b"").hexdigest()
    if not hmac.compare_digest(actual, expected.lower()):
        raise ssl.SSLError("office certificate does not match the pairing code")


def new_device_key() -> str:
    return secrets.token_hex(32)


def auth_mac(key_hex: str, nonce: str, device: str) -> str:
    msg = f"officelink-v1|{nonce}|{device}".encode()
    return hmac.new(bytes.fromhex(key_hex), msg, hashlib.sha256).hexdigest()


def encode_pairing(host: str, port: int, fingerprint: str, device: str, key: str) -> str:
    data = {"h": host, "p": port, "f": fingerprint, "d": device, "k": key}
    return PAIRING_PREFIX + base64.urlsafe_b64encode(json.dumps(data).encode()).decode()


def decode_pairing(code: str) -> dict:
    code = "".join(code.split())
    if not code.startswith(PAIRING_PREFIX):
        raise ValueError("A pairing code starts with OLT1-")
    try:
        data = json.loads(base64.urlsafe_b64decode(code[len(PAIRING_PREFIX):]))
        out = {
            "host": str(data["h"]),
            "port": int(data["p"]),
            "fingerprint": str(data["f"]).lower(),
            "device": str(data["d"]),
            "key": str(data["k"]).lower(),
        }
        if not (out["host"] and 0 < out["port"] < 65536 and out["device"]):
            raise ValueError("bad value")
        if len(bytes.fromhex(out["fingerprint"])) != 32 or len(bytes.fromhex(out["key"])) != 32:
            raise ValueError("bad length")
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("The pairing code is incomplete or damaged") from exc
    return out


# --- Secret storage -------------------------------------------------------

def _dpapi(data: bytes, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]

    buf = ctypes.create_string_buffer(data, len(data))
    source = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    target = Blob()
    func = ctypes.windll.crypt32.CryptProtectData if protect else ctypes.windll.crypt32.CryptUnprotectData
    if not func(ctypes.byref(source), None, None, None, None, 0, ctypes.byref(target)):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(target.data, target.size)
    finally:
        ctypes.windll.kernel32.LocalFree(target.data)


def save_secret(path: Path, obj) -> None:
    """Write JSON encrypted for the current Windows user (plain file elsewhere)."""
    raw = json.dumps(obj).encode()
    if sys.platform == "win32":
        raw = _dpapi(raw, True)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(raw)
    os.replace(tmp, path)


def load_secret(path: Path, default=None):
    if not path.exists():
        return default
    raw = path.read_bytes()
    if sys.platform == "win32":
        raw = _dpapi(raw, False)
    return json.loads(raw.decode())
