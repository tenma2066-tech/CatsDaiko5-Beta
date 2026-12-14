"""AES + CRYPT envelope helpers, stdlib-only.

Wire format CONFIRMED statically 2026-12-13 (REPORT6.md):
- Every game-API request/response body is CRYPT
  (ApiSettings.EnabledEnCrypt is a constant `true`; all endpoints used
  here pass ContentType.CRYPT).
- Request body bytes = Base64( UTF-8 JSON of WebTransferData ):
    {"iv": base64(16-byte random IV),
     "value": base64(AES-256-CBC/PKCS7 ciphertext of the UTF-8 DTO JSON),
     "mac": lowercase hex HMAC-SHA256(key, iv_b64 + value_b64)}
  Content-Type: application/octet-stream.
- Response body is the same envelope (normal AND error/warning/
  maintenance DTOs). Master files: same envelope with the master
  EncryptionKey (base64) as key, plaintext = gzip(JSON); or raw gzip
  when the response Content-Type is application/gzip.
- Key: ApiKey embedded constant (32 bytes after base64 decode),
  version-keyed dictionary with "current" fallback. The key VALUE is
  never in source or reports; it is loaded from a 0600 file
  (work/api_key.bin) by the CLI.

AES-256 is implemented in pure Python below so no openssl subprocess
(and no key material in a process argv) is involved. It is only used
for small API bodies and master files, so speed is a non-issue.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os

# ---------------------------------------------------------------- AES-256
# S-box generated algorithmically (GF(2^8) inverse + affine transform).

def _gf_mul(a: int, b: int) -> int:
    p = 0
    for _ in range(8):
        if b & 1:
            p ^= a
        hi = a & 0x80
        a = (a << 1) & 0xFF
        if hi:
            a ^= 0x1B
        b >>= 1
    return p


def _build_sboxes():
    sbox = []
    for x in range(256):
        inv = 0
        if x:
            # x^254 = multiplicative inverse
            inv = 1
            base, exp = x, 254
            while exp:
                if exp & 1:
                    inv = _gf_mul(inv, base)
                base = _gf_mul(base, base)
                exp >>= 1
        s = inv
        for shift in (1, 2, 3, 4):
            s ^= ((inv << shift) | (inv >> (8 - shift))) & 0xFF
        sbox.append((s ^ 0x63) & 0xFF)
    inv_sbox = [0] * 256
    for i, v in enumerate(sbox):
        inv_sbox[v] = i
    return sbox, inv_sbox


_SBOX, _INV_SBOX = _build_sboxes()
_RCON = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40]


def _expand_key(key: bytes) -> list[list[int]]:
    """AES-256 key expansion -> 15 round keys of 16 bytes (column-major)."""
    if len(key) != 32:
        raise ValueError("AES-256 key must be 32 bytes")
    words = [list(key[i:i + 4]) for i in range(0, 32, 4)]
    for i in range(8, 60):
        temp = list(words[i - 1])
        if i % 8 == 0:
            temp = temp[1:] + temp[:1]
            temp = [_SBOX[b] for b in temp]
            temp[0] ^= _RCON[i // 8 - 1]
        elif i % 8 == 4:
            temp = [_SBOX[b] for b in temp]
        words.append([words[i - 8][j] ^ temp[j] for j in range(4)])
    return [[words[4 * r + c][row] for c in range(4) for row in range(4)]
            for r in range(15)]


def _shift_rows(s: list[int], inverse: bool) -> list[int]:
    out = [0] * 16
    for row in range(4):
        for col in range(4):
            src_col = (col - row) % 4 if inverse else (col + row) % 4
            out[col * 4 + row] = s[src_col * 4 + row]
    return out


def _mix_columns(s: list[int], inverse: bool) -> list[int]:
    out = [0] * 16
    for col in range(4):
        a = s[col * 4:col * 4 + 4]
        if inverse:
            out[col * 4 + 0] = (_gf_mul(a[0], 14) ^ _gf_mul(a[1], 11)
                                ^ _gf_mul(a[2], 13) ^ _gf_mul(a[3], 9))
            out[col * 4 + 1] = (_gf_mul(a[0], 9) ^ _gf_mul(a[1], 14)
                                ^ _gf_mul(a[2], 11) ^ _gf_mul(a[3], 13))
            out[col * 4 + 2] = (_gf_mul(a[0], 13) ^ _gf_mul(a[1], 9)
                                ^ _gf_mul(a[2], 14) ^ _gf_mul(a[3], 11))
            out[col * 4 + 3] = (_gf_mul(a[0], 11) ^ _gf_mul(a[1], 13)
                                ^ _gf_mul(a[2], 9) ^ _gf_mul(a[3], 14))
        else:
            out[col * 4 + 0] = _gf_mul(a[0], 2) ^ _gf_mul(a[1], 3) ^ a[2] ^ a[3]
            out[col * 4 + 1] = a[0] ^ _gf_mul(a[1], 2) ^ _gf_mul(a[2], 3) ^ a[3]
            out[col * 4 + 2] = a[0] ^ a[1] ^ _gf_mul(a[2], 2) ^ _gf_mul(a[3], 3)
            out[col * 4 + 3] = _gf_mul(a[0], 3) ^ a[1] ^ a[2] ^ _gf_mul(a[3], 2)
    return out


def _aes_block(block: bytes, round_keys, decrypt: bool) -> bytes:
    s = [b ^ k for b, k in zip(block, round_keys[14 if decrypt else 0])]
    rounds = range(13, 0, -1) if decrypt else range(1, 14)
    for r in rounds:
        if decrypt:
            s = _shift_rows(s, inverse=True)
            s = [_INV_SBOX[b] for b in s]
            s = [b ^ k for b, k in zip(s, round_keys[r])]
            s = _mix_columns(s, inverse=True)
        else:
            s = [_SBOX[b] for b in s]
            s = _shift_rows(s, inverse=False)
            s = _mix_columns(s, inverse=False)
            s = [b ^ k for b, k in zip(s, round_keys[r])]
    if decrypt:
        s = _shift_rows(s, inverse=True)
        s = [_INV_SBOX[b] for b in s]
        s = [b ^ k for b, k in zip(s, round_keys[0])]
    else:
        s = [_SBOX[b] for b in s]
        s = _shift_rows(s, inverse=False)
        s = [b ^ k for b, k in zip(s, round_keys[14])]
    return bytes(s)


def aes256_cbc_encrypt(data: bytes, key: bytes, iv: bytes) -> bytes:
    """AES-256-CBC with PKCS7 padding (FastAES CipherMode.CBC/PKCS7)."""
    if len(iv) != 16:
        raise ValueError("CBC IV must be 16 bytes")
    pad = 16 - (len(data) % 16)
    data = data + bytes([pad]) * pad
    round_keys = _expand_key(key)
    out = bytearray()
    prev = iv
    for i in range(0, len(data), 16):
        block = bytes(a ^ b for a, b in zip(data[i:i + 16], prev))
        prev = _aes_block(block, round_keys, decrypt=False)
        out += prev
    return bytes(out)


def aes256_cbc_decrypt(data: bytes, key: bytes, iv: bytes) -> bytes:
    if len(iv) != 16:
        raise ValueError("CBC IV must be 16 bytes")
    if not data or len(data) % 16:
        raise ValueError("ciphertext length must be a positive multiple of 16")
    round_keys = _expand_key(key)
    out = bytearray()
    prev = iv
    for i in range(0, len(data), 16):
        block = data[i:i + 16]
        plain = _aes_block(block, round_keys, decrypt=True)
        out += bytes(a ^ b for a, b in zip(plain, prev))
        prev = block
    pad = out[-1]
    if pad < 1 or pad > 16 or out[-pad:] != bytes([pad]) * pad:
        raise ValueError("bad PKCS7 padding (wrong key/iv?)")
    return bytes(out[:-pad])


# ------------------------------------------------------------ CRYPT envelope

def crypt_mac(key: bytes, iv_b64: str, value_b64: str) -> str:
    """CalculateHMACSHA256: HMAC-SHA256(key, UTF8(iv_b64 + value_b64)), hex."""
    return hmac.new(
        key, (iv_b64 + value_b64).encode("utf-8"), hashlib.sha256
    ).hexdigest()


def crypt_encrypt_body(plain: bytes, key: bytes) -> bytes:
    """WebRequest.CreatePostData CRYPT branch: DTO bytes -> wire bytes.

    iv = 16 random bytes (RNGCryptoServiceProvider in the real client);
    value = Base64(AES-256-CBC/PKCS7(plain)); mac = HMAC hex over the
    two base64 strings; wire = Base64(UTF8 JSON {"iv","value","mac"}).
    """
    iv = os.urandom(16)
    iv_b64 = base64.b64encode(iv).decode("ascii")
    value_b64 = base64.b64encode(
        aes256_cbc_encrypt(plain, key, iv)).decode("ascii")
    envelope = {"iv": iv_b64, "value": value_b64,
                "mac": crypt_mac(key, iv_b64, value_b64)}
    return base64.b64encode(
        json.dumps(envelope, separators=(",", ":")).encode("utf-8"))


def crypt_decrypt_envelope(envelope: dict, key: bytes,
                           verify_mac: bool = True) -> bytes:
    iv_b64 = envelope["iv"]
    value_b64 = envelope["value"]
    if verify_mac:
        expected = crypt_mac(key, iv_b64, value_b64)
        if not hmac.compare_digest(expected, str(envelope.get("mac", ""))):
            raise ValueError("CRYPT envelope mac mismatch")
    return aes256_cbc_decrypt(
        base64.b64decode(value_b64), key, base64.b64decode(iv_b64))


def crypt_decrypt_body(wire: bytes, key: bytes,
                       verify_mac: bool = True) -> bytes:
    """Inverse of crypt_encrypt_body (response side, DecodeResponseData)."""
    envelope = json.loads(base64.b64decode(wire.strip()).decode("utf-8"))
    return crypt_decrypt_envelope(envelope, key, verify_mac=verify_mac)


def derive_key_candidates(encryption_key: str) -> list[bytes]:
    """Candidate 32-byte keys from a MasterGroupResponseDto.EncryptionKey.

    Statically confirmed 2026-12-13: the real client does
    Base64Decode(param.K) — candidate 1 is the real one. The others are
    kept only as a fallback if the server ever changes encoding.
    """
    candidates: list[bytes] = []
    for decoder in (base64.b64decode, bytes.fromhex):
        try:
            raw = decoder(encryption_key)
        except Exception:
            continue
        if len(raw) == 32:
            candidates.append(raw)
    raw_utf8 = encryption_key.encode("utf-8")
    candidates.append((raw_utf8 + b"\x00" * 32)[:32])
    return candidates
