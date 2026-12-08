"""Passwords, tokens, TOTP MFA and envelope encryption (F-050, F-051)."""
import base64
import hashlib
import os
import secrets

import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from taxai.config import get_settings

_ph = PasswordHasher()


def hash_password(pw: str) -> str:
    return _ph.hash(pw)


def verify_password(pw_hash: str, pw: str) -> bool:
    try:
        return _ph.verify(pw_hash, pw)
    except VerifyMismatchError:
        return False


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _decode_key(b64: str, name: str) -> bytes:
    key = base64.b64decode(b64)
    if len(key) != 32:
        raise RuntimeError(f"{name} must be 32 bytes base64")
    return key


def key_id(key: bytes) -> bytes:
    """8-byte fingerprint stored in each blob so the right KEK is found after a rotation."""
    return hashlib.sha256(b"taxai-kek|" + key).digest()[:8]


def _kek() -> bytes:
    return _decode_key(get_settings().master_key, "TAXAI_MASTER_KEY")


def current_key_id() -> str:
    return key_id(_kek()).hex()


def _keyring() -> list[bytes]:
    """Current KEK first, then retired ones (TAXAI_PREVIOUS_MASTER_KEYS) that can still decrypt old blobs."""
    prev = [k.strip() for k in get_settings().previous_master_keys.split(",") if k.strip()]
    return [_kek()] + [_decode_key(k, "TAXAI_PREVIOUS_MASTER_KEYS entry") for k in prev]


def _wrap(dk: bytes) -> bytes:
    kek, nk = _kek(), os.urandom(12)
    return b"TXE2" + key_id(kek) + nk + AESGCM(kek).encrypt(nk, dk, b"dk")


def _unwrap(blob: bytes) -> tuple[bytes, bytes]:
    """-> (data key, rest of blob after the key header). Accepts TXE1 (before rotation support) and TXE2."""
    if blob[:4] == b"TXE2":
        kid, nk, wrapped, rest = blob[4:12], blob[12:24], blob[24:72], blob[72:]
        for kek in _keyring():
            if key_id(kek) == kid:
                return AESGCM(kek).decrypt(nk, wrapped, b"dk"), rest
        raise ValueError("blob was encrypted with a master key that is not configured")
    if blob[:4] == b"TXE1":
        nk, wrapped, rest = blob[4:16], blob[16:64], blob[64:]
        for kek in _keyring():
            try:
                return AESGCM(kek).decrypt(nk, wrapped, b"dk"), rest
            except InvalidTag:
                continue
        raise ValueError("blob was encrypted with a master key that is not configured")
    raise ValueError("unknown blob format")


def encrypt_blob(data: bytes) -> bytes:
    """Envelope encryption: random data key encrypts the blob, KEK encrypts the data key.

    Layout: b"TXE2" | 8B key id | 12B nonce_k | 48B wrapped_key | 12B nonce_d | ciphertext
    (legacy b"TXE1" blobs have no key id and are still read).
    """
    dk = AESGCM.generate_key(bit_length=256)
    nd = os.urandom(12)
    return _wrap(dk) + nd + AESGCM(dk).encrypt(nd, data, None)


def decrypt_blob(blob: bytes) -> bytes:
    dk, rest = _unwrap(blob)
    nd, ct = rest[:12], rest[12:]
    return AESGCM(dk).decrypt(nd, ct, None)


def rewrap_blob(blob: bytes) -> bytes | None:
    """Re-wrap the data key under the current KEK (key rotation). The payload is not re-encrypted.
    Returns None when the blob already uses the current key."""
    if blob[:4] == b"TXE2" and blob[4:12] == key_id(_kek()):
        return None
    dk, rest = _unwrap(blob)
    return _wrap(dk) + rest


def encrypt_str(s: str) -> str:
    return base64.b64encode(encrypt_blob(s.encode())).decode()


def decrypt_str(s: str) -> str:
    return decrypt_blob(base64.b64decode(s)).decode()


def new_totp_secret() -> str:
    return pyotp.random_base32()


def verify_totp(secret: str, code: str) -> bool:
    return pyotp.TOTP(secret).verify(code, valid_window=1)


def totp_uri(secret: str, email: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name="TaxAI Workpapers")
