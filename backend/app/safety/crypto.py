"""Pure-Python stdlib authenticated encryption for restart-safe tenant API key storage."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os

from ..config import get_settings

_FALLBACK_MASTER_KEY = "resqflow-local-fallback-secret-key"
_DISALLOWED_PROD_KEYS = {
    "",
    _FALLBACK_MASTER_KEY,
    "replace-with-local-random-secret",
    "changeme",
    "secret",
}


def _resolve_master_key(secret_key: str | None = None) -> bytes:
    settings = get_settings()
    raw = (secret_key if secret_key is not None else settings.APP_SECRET_KEY).strip()
    if settings.APP_ENV.strip().lower() == "production":
        if raw in _DISALLOWED_PROD_KEYS or len(raw) < 16:
            raise RuntimeError("APP_SECRET_KEY must be set to a strong non-default secret in production.")
        return raw.encode("utf-8")
    return (raw or _FALLBACK_MASTER_KEY).encode("utf-8")


def _keystream(enc_key: bytes, nonce: bytes, length: int) -> bytes:
    blocks: list[bytes] = []
    counter = 0
    produced = 0
    while produced < length:
        block = hashlib.sha256(enc_key + nonce + counter.to_bytes(4, "big")).digest()
        blocks.append(block)
        produced += len(block)
        counter += 1
    return b"".join(blocks)[:length]


def encrypt_secret(plaintext: str, *, secret_key: str | None = None) -> str:
    """Encrypt a secret string using PBKDF2-HMAC + SHA-256 stream + HMAC-SHA256."""
    if not plaintext:
        return ""
    master = _resolve_master_key(secret_key)
    salt = os.urandom(16)
    nonce = os.urandom(16)
    derived = hashlib.pbkdf2_hmac("sha256", master, salt, 20_000, dklen=64)
    enc_key, mac_key = derived[:32], derived[32:]

    pt_bytes = plaintext.encode("utf-8")
    ks = _keystream(enc_key, nonce, len(pt_bytes))
    ct_bytes = bytes(a ^ b for a, b in zip(pt_bytes, ks))
    mac = hmac.new(mac_key, salt + nonce + ct_bytes, "sha256").digest()
    blob = base64.urlsafe_b64encode(salt + nonce + mac + ct_bytes).decode("ascii")
    return f"v1:{blob}"


def decrypt_secret(token: str, *, secret_key: str | None = None) -> str:
    """Decrypt and verify a secret encrypted by encrypt_secret."""
    if not token:
        return ""
    if not token.startswith("v1:"):
        raise ValueError("Unsupported encrypted secret version.")
    raw = base64.urlsafe_b64decode(token[3:].encode("ascii"))
    if len(raw) < 64:
        raise ValueError("Corrupted encrypted secret payload.")

    salt, nonce, mac, ct_bytes = raw[:16], raw[16:32], raw[32:64], raw[64:]
    master = _resolve_master_key(secret_key)
    derived = hashlib.pbkdf2_hmac("sha256", master, salt, 20_000, dklen=64)
    enc_key, mac_key = derived[:32], derived[32:]

    expected_mac = hmac.new(mac_key, salt + nonce + ct_bytes, "sha256").digest()
    if not hmac.compare_digest(mac, expected_mac):
        raise ValueError("Encrypted secret integrity check failed.")

    ks = _keystream(enc_key, nonce, len(ct_bytes))
    pt_bytes = bytes(a ^ b for a, b in zip(ct_bytes, ks))
    return pt_bytes.decode("utf-8")
