"""Passwords, tokens, TOTP MFA and envelope encryption (F-050, F-051)."""
import base64
import hashlib
import os
import secrets

import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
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


def _kek() -> bytes:
    key = base64.b64decode(get_settings().master_key)
    if len(key) != 32:
        raise RuntimeError("TAXAI_MASTER_KEY must be 32 bytes base64")
    return key


def encrypt_blob(data: bytes) -> bytes:
    """Envelope encryption: random data key encrypts the blob, KEK encrypts the data key.

    Layout: b"TXE1" | 12B nonce_k | 48B wrapped_key | 12B nonce_d | ciphertext
    """
    dk = AESGCM.generate_key(bit_length=256)
    nk, nd = os.urandom(12), os.urandom(12)
    wrapped = AESGCM(_kek()).encrypt(nk, dk, b"dk")
    return b"TXE1" + nk + wrapped + nd + AESGCM(dk).encrypt(nd, data, None)


def decrypt_blob(blob: bytes) -> bytes:
    if blob[:4] != b"TXE1":
        raise ValueError("unknown blob format")
    nk, wrapped, nd, ct = blob[4:16], blob[16:64], blob[64:76], blob[76:]
    dk = AESGCM(_kek()).decrypt(nk, wrapped, b"dk")
    return AESGCM(dk).decrypt(nd, ct, None)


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
