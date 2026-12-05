"""
API key storage.

Keys are encrypted at rest with a key derived from this machine and this
installation, then written 0600. This stops a key leaking through a synced
folder, a backup or a screen-share of the data directory. It is not protection
against someone who already has your user account — nothing local can be.

The plaintext key is only ever read inside llm/providers.py, at the moment of
an outbound request. It is never returned by any HTTP route, never logged, and
never placed in a prompt.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import platform
import uuid
from pathlib import Path

import config

KEY_FILE = config.DATA_DIR / "keys.json"
SALT_FILE = config.DATA_DIR / "keys.salt"


def _machine_secret() -> bytes:
    if not SALT_FILE.exists():
        SALT_FILE.parent.mkdir(parents=True, exist_ok=True)
        SALT_FILE.write_bytes(os.urandom(32))
        try:
            os.chmod(SALT_FILE, 0o600)
        except OSError:
            pass
    fingerprint = "|".join([platform.node(), platform.system(),
                            str(uuid.getnode()), str(config.HOME)])
    return hashlib.pbkdf2_hmac("sha256", fingerprint.encode(),
                               SALT_FILE.read_bytes(), 120_000)


def _fernet():
    try:
        from cryptography.fernet import Fernet
    except ImportError:
        return None
    return Fernet(base64.urlsafe_b64encode(_machine_secret()))


def _xor(data: bytes, secret: bytes) -> bytes:
    return bytes(b ^ secret[i % len(secret)] for i, b in enumerate(data))


def _encrypt(plain: str) -> str:
    box = _fernet()
    if box:
        return "f1:" + box.encrypt(plain.encode()).decode()
    return "x1:" + base64.b64encode(_xor(plain.encode(), _machine_secret())).decode()


def _decrypt(blob: str) -> str:
    if blob.startswith("f1:"):
        box = _fernet()
        if not box:
            raise RuntimeError("This key needs the 'cryptography' package to unlock.")
        return box.decrypt(blob[3:].encode()).decode()
    if blob.startswith("x1:"):
        return _xor(base64.b64decode(blob[3:]), _machine_secret()).decode()
    return blob


def _read() -> dict:
    try:
        return json.loads(KEY_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _write(data: dict) -> None:
    KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    KEY_FILE.write_text(json.dumps(data), encoding="utf-8")
    try:
        os.chmod(KEY_FILE, 0o600)
    except OSError:
        pass


def set_key(provider: str, key: str) -> None:
    data = _read()
    key = (key or "").strip()
    if key:
        data[provider] = {"blob": _encrypt(key), "hint": _hint(key),
                          "encrypted": _fernet() is not None}
    else:
        data.pop(provider, None)
    _write(data)


def get_key(provider: str) -> str | None:
    entry = _read().get(provider)
    if not entry:
        return os.environ.get(f"{provider.upper()}_API_KEY")
    try:
        return _decrypt(entry["blob"])
    except Exception:
        return None


def _hint(key: str) -> str:
    return f"{key[:6]}…{key[-4:]}" if len(key) > 12 else "…"


def status() -> dict:
    """Safe to send to the browser: presence and a masked hint, never the key."""
    data = _read()
    out = {}
    for provider in config.LLM_PROVIDERS:
        entry = data.get(provider)
        env = bool(os.environ.get(f"{provider.upper()}_API_KEY"))
        out[provider] = {
            "set": bool(entry) or env,
            "hint": entry["hint"] if entry else ("from environment" if env else ""),
            "encrypted": bool(entry and entry.get("encrypted")),
            "source": "stored" if entry else ("environment" if env else "none"),
        }
    return out
