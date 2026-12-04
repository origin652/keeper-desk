"""Zero-knowledge client-side cryptography for Keeper Desk cloud sync.

- Generates 256-bit random Sync Keys (`KD1-XXXX-...`, Base32 grouped for easy copy/paste).
- Also accepts custom user passphrases (>= 12 chars) via PBKDF2-HMAC-SHA256.
- Derives two cryptographically independent 256-bit subkeys via HKDF-SHA256:
    1. `auth_token`: sent as Bearer token to Cloudflare Worker (Worker only stores SHA-256 hash).
    2. `enc_key`: NEVER leaves the local device; encrypts all snapshots, deltas, and blobs via AES-256-GCM.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import zlib
from dataclasses import dataclass
from typing import Any

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

ENVELOPE_VERSION = b"\x01"
SYNC_KEY_PREFIX = "KD1"
PAIRING_PREFIX = "KDSYNC1:"


@dataclass(frozen=True)
class DerivedSyncKeys:
    auth_token: str  # URL-safe base64 Bearer token sent to Worker
    auth_hash: str   # Hex SHA-256 of auth_token (matches Worker VAULT_AUTH_HASH)
    enc_key: bytes   # 32-byte AES-256-GCM key, strictly local


def generate_sync_key() -> str:
    """Generate a high-entropy 256-bit Sync Key formatted as `KD1-XXXX-XXXX-...`."""
    raw = secrets.token_bytes(32)
    b32 = base64.b32encode(raw).decode("ascii").rstrip("=")  # 52 chars
    groups = [b32[i : i + 4] for i in range(0, len(b32), 4)]
    return f"{SYNC_KEY_PREFIX}-" + "-".join(groups)


def _decode_master_material(sync_key: str) -> bytes:
    cleaned = sync_key.strip()
    if not cleaned:
        raise ValueError("同步密钥不能为空")

    upper = cleaned.upper()
    if upper.startswith(f"{SYNC_KEY_PREFIX}-") or upper.startswith(f"{SYNC_KEY_PREFIX} "):
        body = upper[len(SYNC_KEY_PREFIX) + 1 :].replace("-", "").replace(" ", "")
        pad = "=" * ((8 - len(body) % 8) % 8)
        try:
            raw = base64.b32decode(body + pad, casefold=True)
        except Exception as exc:
            raise ValueError("同步密钥格式无效，请检查是否复制完整") from exc
        if len(raw) != 32:
            raise ValueError("同步密钥长度无效")
        return raw

    # Custom passphrase fallback (>= 12 chars)
    if len(cleaned) < 12:
        raise ValueError("自定义口令至少需要 12 个字符，或使用系统生成的 KD1 随机密钥")
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b"keeper-desk-passphrase-salt-v1",
        iterations=600_000,
    )
    return kdf.derive(cleaned.encode("utf-8"))


def derive_sync_keys(sync_key: str) -> DerivedSyncKeys:
    """Derive independent `auth_token` and `enc_key` from the Sync Key."""
    ikm = _decode_master_material(sync_key)
    auth_bytes = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b"keeper-desk-sync-hkdf-v1",
        info=b"worker-auth-token-v1",
    ).derive(ikm)
    enc_key = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b"keeper-desk-sync-hkdf-v1",
        info=b"aes-256-gcm-payload-v1",
    ).derive(ikm)
    auth_token = base64.urlsafe_b64encode(auth_bytes).decode("ascii").rstrip("=")
    auth_hash = hashlib.sha256(auth_token.encode("utf-8")).hexdigest()
    return DerivedSyncKeys(auth_token=auth_token, auth_hash=auth_hash, enc_key=enc_key)


def encrypt_bytes(plaintext: bytes, enc_key: bytes, aad: str = "", compress: bool = True) -> bytes:
    """Optionally compress then encrypt bytes with AES-256-GCM.

    Wire layout: [version=0x01][flags: 1=zlib, 0=raw][12B nonce][ciphertext + 16B GCM tag]
    """
    if compress:
        body = zlib.compress(plaintext, level=6)
        flag = b"\x01"
    else:
        body = plaintext
        flag = b"\x00"
    nonce = os.urandom(12)
    aad_bytes = aad.encode("utf-8") if aad else b""
    ct = AESGCM(enc_key).encrypt(nonce, body, aad_bytes)
    return ENVELOPE_VERSION + flag + nonce + ct


def decrypt_bytes(envelope: bytes, enc_key: bytes, aad: str = "") -> bytes:
    if len(envelope) < 2 + 12 + 16:
        raise ValueError("加密数据包损坏或长度不足")
    if envelope[0:1] != ENVELOPE_VERSION:
        raise ValueError(f"不支持的加密封装版本: {envelope[0]}")
    compressed = envelope[1:2] == b"\x01"
    nonce = envelope[2:14]
    ct = envelope[14:]
    aad_bytes = aad.encode("utf-8") if aad else b""
    plain = AESGCM(enc_key).decrypt(nonce, ct, aad_bytes)
    return zlib.decompress(plain) if compressed else plain


def encrypt_json(obj: Any, enc_key: bytes, aad: str = "") -> str:
    raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    env = encrypt_bytes(raw, enc_key, aad=aad, compress=True)
    return base64.b64encode(env).decode("ascii")


def decrypt_json(cipher_b64: str, enc_key: bytes, aad: str = "") -> Any:
    env = base64.b64decode(cipher_b64.encode("ascii"))
    raw = decrypt_bytes(env, enc_key, aad=aad)
    return json.loads(raw.decode("utf-8"))


def encode_pairing_code(worker_url: str, sync_key: str) -> str:
    payload = {"url": worker_url.strip().rstrip("/"), "key": sync_key.strip()}
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return PAIRING_PREFIX + base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_pairing_code(code: str) -> tuple[str, str]:
    text = code.strip()
    if not text.startswith(PAIRING_PREFIX):
        raise ValueError("无效的配对凭证，应以 KDSYNC1: 开头")
    b64 = text[len(PAIRING_PREFIX) :]
    pad = "=" * ((4 - len(b64) % 4) % 4)
    try:
        data = json.loads(base64.urlsafe_b64decode((b64 + pad).encode("ascii")).decode("utf-8"))
        url = str(data["url"]).strip().rstrip("/")
        key = str(data["key"]).strip()
    except Exception as exc:
        raise ValueError("配对凭证解析失败，请确认完整复制") from exc
    if not url or not key:
        raise ValueError("配对凭证缺少服务端地址或密钥")
    # Validate key format immediately
    derive_sync_keys(key)
    return url, key


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
