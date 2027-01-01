"""AES-128-ECB framing helpers for Narwal J1 WebSocket payloads."""

from __future__ import annotations

import base64
import binascii
import json
from typing import Any

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .const import AES_ECB_KEY
from .exceptions import NarwalError


def aes_ecb_encode(plaintext: str, key: bytes = AES_ECB_KEY) -> str:
    """Encrypt a UTF-8 string with AES-128-ECB + zero-byte padding and Base64-encode."""
    if not plaintext:
        return ""
    raw = plaintext.encode("utf-8")
    rem = len(raw) % 16
    if rem != 0:
        raw += b"\x00" * (16 - rem)
    cipher = Cipher(algorithms.AES(key), modes.ECB())  # noqa: S305
    encryptor = cipher.encryptor()
    ciphertext = encryptor.update(raw) + encryptor.finalize()
    return base64.b64encode(ciphertext).decode("ascii")


def aes_ecb_decode(b64_ciphertext: str, key: bytes = AES_ECB_KEY) -> str:
    """Base64-decode and decrypt AES-128-ECB payload, stripping trailing zero-byte padding."""
    if not b64_ciphertext:
        return ""
    try:
        compact = "".join(b64_ciphertext.split())
        ciphertext = base64.b64decode(compact, validate=True)
        if not ciphertext or len(ciphertext) % 16 != 0:
            raise NarwalError("Ciphertext length must be a non-empty multiple of 16 bytes")
        cipher = Cipher(algorithms.AES(key), modes.ECB())  # noqa: S305
        decryptor = cipher.decryptor()
        plaintext = decryptor.update(ciphertext) + decryptor.finalize()
        cleaned = plaintext.rstrip(b"\x00")
        return cleaned.decode("utf-8")
    except NarwalError:
        raise
    except (binascii.Error, ValueError, UnicodeDecodeError) as err:
        raise NarwalError(f"Failed to decode AES-ECB payload: {err}") from err


def aes_ecb_decode_json(b64_ciphertext: str, key: bytes = AES_ECB_KEY) -> dict[str, Any]:
    """Decrypt an AES-128-ECB Base64 payload into a JSON dictionary."""
    text = aes_ecb_decode(b64_ciphertext, key=key)
    try:
        data = json.loads(text)
    except json.JSONDecodeError as err:
        raise NarwalError(f"Invalid JSON in WebSocket payload: {err}") from err
    if not isinstance(data, dict):
        msg = f"Expected JSON object in WebSocket payload, got {type(data).__name__}"
        raise NarwalError(msg)
    return data
