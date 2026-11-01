"""Per-account API key vault: each user's keys live in the PersonalBB accounts database (Supabase), encrypted end to
end, so a signed-in computer (Windows app, Mac browser…) gets them without typing them again.

  * Vault key: scrypt(personal key, salt = "personalbb-vault|<username>"), derived when the user signs in (the only
    moment the worker sees the personal key) and kept in this computer's secure store (Credential Manager /
    Keychain) as VAULT_KEY. Logging out forgets it.
  * Each value is encrypted here before it leaves: HMAC-SHA256 in counter mode for the keystream and an
    HMAC-SHA256 tag over (version, name, nonce, ciphertext) — standard library only, separate subkeys for each.
    The server stores ciphertext plus a check tag derived from the vault key, so a device can tell when its key is
    stale (the admin issued a new personal key: the old ciphertext is unreadable and the user re-saves the keys).
  * Decrypted values stay in memory only. The ciphertext of the last download is kept in the local store, so the
    keys keep working offline for license.OFFLINE_DAYS.
  * Lookup order (secrets.lookup): account vault, then Credential Manager / Keychain, then the environment.
"""

import base64
import hashlib
import hmac
import json
import os
import re
import threading
import time

from . import secrets, store
from .net import SourceError

VERSION = b"v1"
REFRESH_S = 15 * 60
SCRYPT = {"n": 2 ** 15, "r": 8, "p": 1, "maxmem": 64 * 1024 * 1024, "dklen": 32}
_SFX = os.environ.get("PERSONALBB_SESSION_SUFFIX", "")
KEY_SECRET = f"VAULT_KEY{_SFX}"
CACHE_KV = f"vault:cache{_SFX}"
NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
# Names the vault never serves (the session itself and the vault key live only on this computer).
LOCAL_ONLY = ("SESSION_", "VAULT_")

_state = {"values": {}, "names": [], "loaded_at": 0.0, "check": None, "error": None, "mismatch": False}
_lock = threading.Lock()
_loading = threading.Lock()


# ------------------------------------------------------------------ crypto

def derive(personal_key: str, username: str) -> bytes:
    k = re.sub(r"\s", "", personal_key or "").upper()  # same normalisation as the server (pbb.norm_key)
    return hashlib.scrypt(k.encode(), salt=f"personalbb-vault|{username.strip().lower()}".encode(), **SCRYPT)


def _sub(master: bytes, label: str) -> bytes:
    return hmac.new(master, label.encode(), hashlib.sha256).digest()


def check_tag(master: bytes) -> str:
    return base64.urlsafe_b64encode(_sub(master, "check")[:24]).decode()


def _stream(key: bytes, nonce: bytes, n: int) -> bytes:
    out = bytearray()
    i = 0
    while len(out) < n:
        out += hmac.new(key, nonce + i.to_bytes(4, "big"), hashlib.sha256).digest()
        i += 1
    return bytes(out[:n])


def encrypt(master: bytes, name: str, value: str) -> str:
    data = value.encode()
    nonce = os.urandom(16)
    ct = bytes(a ^ b for a, b in zip(data, _stream(_sub(master, "enc"), nonce, len(data))))
    tag = hmac.new(_sub(master, "mac"), VERSION + b"|" + name.encode() + b"|" + nonce + ct, hashlib.sha256).digest()
    return VERSION.decode() + "." + base64.urlsafe_b64encode(nonce + ct + tag).decode()


def decrypt(master: bytes, name: str, blob: str) -> str:
    ver, _, body = (blob or "").partition(".")
    raw = base64.urlsafe_b64decode(body.encode()) if ver == VERSION.decode() else b""
    if len(raw) < 48:
        raise ValueError(f"{name}: valor cifrado inválido")
    nonce, ct, tag = raw[:16], raw[16:-32], raw[-32:]
    want = hmac.new(_sub(master, "mac"), VERSION + b"|" + name.encode() + b"|" + nonce + ct, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, want):
        raise ValueError(f"{name}: não confere com a chave do cofre")
    return bytes(a ^ b for a, b in zip(ct, _stream(_sub(master, "enc"), nonce, len(ct)))).decode()


# ------------------------------------------------------------------ local key and session

def enabled() -> bool:
    """PERSONALBB_VAULT=0 turns the vault off (the test suite sets it: no real store, no network)."""
    return os.environ.get("PERSONALBB_VAULT", "1") != "0"


def _master() -> bytes | None:
    if not enabled():
        return None
    v = secrets.read_local(KEY_SECRET)
    try:
        return base64.b64decode(v) if v else None
    except ValueError:
        return None


def remember_key(personal_key: str, username: str) -> None:
    """Called at sign-in, the only moment the worker sees the personal key."""
    if not enabled():
        return
    secrets.write_local(KEY_SECRET, base64.b64encode(derive(personal_key, username)).decode())
    invalidate()


def forget() -> None:
    if enabled():
        secrets.delete_local(KEY_SECRET)
    store.kv_set(CACHE_KV, "{}")
    with _lock:
        _state.update(values={}, names=[], loaded_at=0.0, check=None, error=None, mismatch=False)


def invalidate() -> None:
    with _lock:
        _state["loaded_at"] = 0.0


def _session() -> tuple[str, str, str] | None:
    from . import license
    user, token = license._session()
    return (user, license.device_hash(), token) if user and token else None


def _rpc(fn: str, **params):
    from . import license
    return license.rpc(fn, **params)


# ------------------------------------------------------------------ load / lookup

def _apply(master: bytes | None, payload: dict, error: str | None) -> None:
    values, mismatch = {}, False
    check = payload.get("check")
    if master and check and check != check_tag(master):
        mismatch = True
    elif master:
        for it in payload.get("items") or []:
            try:
                values[it["name"]] = decrypt(master, it["name"], it["blob"])
            except (ValueError, KeyError, UnicodeDecodeError):
                mismatch = True
    with _lock:
        _state.update(values=values, names=[it["name"] for it in payload.get("items") or []], check=check,
                      error=error, mismatch=mismatch, loaded_at=time.time())


def load(force: bool = False) -> None:
    """Download the user's vault (at most every REFRESH_S); offline, fall back to the last copy (ciphertext)."""
    if not force and time.time() - _state["loaded_at"] < REFRESH_S:
        return
    # The first load blocks (no key is served before the vault answered); later refreshes never make callers wait.
    if not _loading.acquire(blocking=_state["loaded_at"] == 0.0, timeout=30 if _state["loaded_at"] == 0.0 else -1):
        return
    try:
        if not force and time.time() - _state["loaded_at"] < REFRESH_S:
            return  # another thread loaded it while this one waited
        sess = _session() if enabled() else None
        if not sess:
            with _lock:
                _state.update(values={}, names=[], check=None, error=None, mismatch=False, loaded_at=time.time())
            return
        user, device, token = sess
        master = _master()
        try:
            payload = _rpc("pbb_vault_get", p_username=user, p_device=device, p_token=token) or {}
            store.kv_set(CACHE_KV, json.dumps({"user": user, "at": time.time(), "payload": payload}))
            _apply(master, payload, None)
        except (ValueError, SourceError, OSError) as e:
            from . import license
            c = json.loads(store.kv_get(CACHE_KV) or "{}")
            fresh = c.get("user") == user and time.time() - c.get("at", 0) < license.OFFLINE_DAYS * 86400
            _apply(master, (c.get("payload") or {}) if fresh else {}, f"cofre indisponível ({e})")
    finally:
        _loading.release()


def peek(name: str) -> str | None:
    """Value of one key from the account vault, or None (used by secrets.lookup)."""
    if name.startswith(LOCAL_ONLY) or not enabled():
        return None
    load()
    return _state["values"].get(name) or None


def active() -> bool:
    """Signed in with a usable vault key: SOURCES saves to the account."""
    return bool(enabled() and _master() and _session() and not _state["mismatch"])


# ------------------------------------------------------------------ writes

def put_many(items: dict[str, str | None]) -> int:
    """Encrypt and upload {name: value}; None or "" deletes that name. Returns how many were sent."""
    sess, master = _session(), _master()
    if not sess:
        raise ValueError("entre na sua conta (SOURCES → Conta) para salvar chaves no cofre")
    if not master:
        raise ValueError("desbloqueie o cofre com sua chave pessoal (SOURCES → Conta)")
    load(force=True)
    if _state["mismatch"]:
        raise ValueError("o cofre foi cifrado com outra chave pessoal: redefina o cofre e salve as chaves de novo")
    body = []
    for name, value in items.items():
        if not NAME_RE.match(name) or name.startswith(LOCAL_ONLY):
            raise ValueError(f"nome de chave inválido: {name}")
        value = (value or "").strip()
        body.append({"name": name, "blob": encrypt(master, name, value) if value else None})
    if body:
        user, device, token = sess
        _rpc("pbb_vault_put", p_username=user, p_device=device, p_token=token, p_check=check_tag(master), p_items=body)
    load(force=True)
    return len(body)


def reset() -> None:
    sess = _session()
    if not sess:
        raise ValueError("entre na sua conta primeiro")
    user, device, token = sess
    _rpc("pbb_vault_reset", p_username=user, p_device=device, p_token=token)
    load(force=True)


def secret_names() -> list[str]:
    from . import connectors
    names = []
    for c in connectors.CONNECTORS:
        names += [c["secret"]] if c.get("secret") else []
        names += [x["secret"] for x in c.get("extra", [])]
    return names


def local_keys() -> dict[str, str]:
    """Keys saved on this computer (Credential Manager / Keychain, environment) for the known connectors."""
    out = {}
    for n in secret_names():
        v = secrets.read_local(n) or secrets.read_env(n)
        if v:
            out[n] = v
    return out


# ------------------------------------------------------------------ routes

def h_status(q):
    from . import license
    load(force=q.get("refresh") == "1")
    st = license.check()
    local = local_keys()
    return {"signed_in": st["signed_in"], "username": st.get("username"), "unlocked": bool(_master()),
            "mismatch": _state["mismatch"], "error": _state["error"], "names": _state["names"],
            "loaded_at": _state["loaded_at"] or None,
            "local": [{"name": n, "in_vault": n in _state["names"],
                       "origin": "credential" if secrets.read_local(n) else "env"} for n in sorted(local)]}


def h_unlock(body):
    """Sign in (or re-sign in) with username + personal key: also derives and stores the vault key."""
    from . import license
    view = license.h_activate(body)
    load(force=True)
    return {**view, "vault": h_status({})}


def h_migrate(body):
    """Send this computer's keys to the account vault; optionally delete the local copies afterwards."""
    local = local_keys()
    names = body.get("names") or sorted(local)
    sent = put_many({n: local[n] for n in names if n in local})
    deleted = []
    if body.get("delete_local"):
        for n in names:
            if n in _state["names"] and secrets.read_local(n):
                secrets.delete_local(n)
                deleted.append(n)
    return {"sent": sent, "deleted_local": deleted, "vault": h_status({})}


def h_reset(body):
    reset()
    return h_status({})


ROUTES_GET = [(r"^/api/vault/status$", h_status)]
ROUTES_POST = [
    (r"^/api/vault/unlock$", h_unlock),
    (r"^/api/vault/migrate$", h_migrate),
    (r"^/api/vault/reset$", h_reset),
]
