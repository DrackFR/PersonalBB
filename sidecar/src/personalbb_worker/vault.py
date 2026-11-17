"""Per-account API key vault: each user's keys live in the PersonalBB accounts database (Supabase), encrypted on this
computer before they leave it, so a signed-in computer (Windows app, Mac browser…) gets them without typing them again.

What that protects (docs/vault-crypto-review.md): the stored rows. A copy of the database holds only ciphertext, and
opening it means guessing the password through scrypt. It does not protect against the accounts server itself: the
password is sent to it at sign-in, and the vault key derives from that password.

  * Vault key, derived when the user signs in (the only moment the worker sees the secret) and kept in this
    computer's secure store (Credential Manager / Keychain) as VAULT_KEY; logging out forgets it:
      - pw_kind "key" (personal keys from before accounts v2): scrypt(normalised key, "personalbb-vault|<username>"),
        unchanged, so existing vaults keep opening;
      - pw_kind "password": scrypt(exact password, "personalbb-vault-v2|<username>").
    Changing the password re-encrypts every item, and the synced settings (settingsync), for the new key in the same
    server call (rekey).
  * Each value is encrypted here before it leaves: HMAC-SHA256 in counter mode for the keystream and an
    HMAC-SHA256 tag over (version, name, nonce, ciphertext) — standard library only, separate subkeys for each.
    The server stores ciphertext plus a check tag derived from the vault key, so a device can tell when its key is
    stale (the admin issued a temporary password: the old ciphertext is unreadable and the user re-saves the keys).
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
NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}\Z")
# Names the vault never serves (the session itself and the vault key live only on this computer).
# FACTSET_: the FactSet key is tied to this computer's IP allowlist and the user's own seat; it stays local.
LOCAL_ONLY = ("SESSION_", "VAULT_", "FACTSET_")

# "unreadable": names whose blob does not open although the check tag says the key is right (a damaged item, or one
# written in a format this version does not know); "epoch" counts sign-outs and key changes (see _refresh_held).
_state = {"values": {}, "names": [], "loaded_at": 0.0, "check": None, "error": None, "mismatch": False,
          "unreadable": [], "epoch": 0}
_lock = threading.Lock()
_loading = threading.Lock()


# ------------------------------------------------------------------ crypto

def derive(personal_key: str, username: str) -> bytes:
    """Vault key of a pw_kind "key" account (pinned by known-answer tests: existing vaults depend on it)."""
    k = re.sub(r"\s", "", personal_key or "").upper()  # same normalisation as the server (pbb.norm_key)
    return hashlib.scrypt(k.encode(), salt=f"personalbb-vault|{username.strip().lower()}".encode(), **SCRYPT)


def derive_password(password: str, username: str) -> bytes:
    """Vault key of a pw_kind "password" account: the password exactly as typed (the server compares it exactly)."""
    return hashlib.scrypt(password.encode(), salt=f"personalbb-vault-v2|{username.strip().lower()}".encode(), **SCRYPT)


def master_for(secret: str, username: str, pw_kind: str) -> bytes:
    return derive_password(secret, username) if pw_kind == "password" else derive(secret, username)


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


# Names that may be bound into a tag: a vault item (NAME_RE) or a synced setting ("settings|<name>", settingsync).
# The v1 tag covers VERSION|name|nonce+ct with no length prefix, so a name carrying a "|" of its own would make the
# split between name and nonce ambiguous (a blob stored as NAME could be presented as "NAME|<its first bytes>" with
# the rest shifted, and its tag would still verify). Refusing such names here closes that for v1 without changing a
# single stored byte; docs/vault-crypto-review.md, finding F2.
BOUND_RE = re.compile(r"^(?:settings\|)?[A-Za-z][A-Za-z0-9._-]{1,63}\Z")


def _tag(master: bytes, name: str, nonce: bytes, ct: bytes) -> bytes:
    if not isinstance(name, str) or not BOUND_RE.match(name):
        raise ValueError(f"nome inválido para o cofre: {name!r} / invalid name for the vault: {name!r}")
    return hmac.new(_sub(master, "mac"), VERSION + b"|" + name.encode() + b"|" + nonce + ct, hashlib.sha256).digest()


def encrypt(master: bytes, name: str, value: str) -> str:
    data = value.encode()
    nonce = os.urandom(16)
    ct = bytes(a ^ b for a, b in zip(data, _stream(_sub(master, "enc"), nonce, len(data))))
    return VERSION.decode() + "." + base64.urlsafe_b64encode(nonce + ct + _tag(master, name, nonce, ct)).decode()


def decrypt(master: bytes, name: str, blob: str) -> str:
    """The value, or ValueError (also for a blob or name of the wrong type: the server's answer is not trusted)."""
    if not isinstance(blob, str):
        raise ValueError(f"{name}: valor cifrado inválido / {name}: invalid encrypted value")
    ver, _, body = blob.partition(".")
    raw = base64.urlsafe_b64decode(body.encode()) if ver == VERSION.decode() else b""
    if len(raw) < 48:
        raise ValueError(f"{name}: valor cifrado inválido / {name}: invalid encrypted value")
    nonce, ct, tag = raw[:16], raw[16:-32], raw[-32:]
    if not hmac.compare_digest(tag, _tag(master, name, nonce, ct)):
        raise ValueError(f"{name}: não confere com a chave do cofre / {name}: does not match the vault key")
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
        key = base64.b64decode(v) if v else None
    except ValueError:
        return None
    return key if key and len(key) == SCRYPT["dklen"] else None  # a damaged entry is "locked", never a wrong key


def remember_key(secret: str, username: str, pw_kind: str = "key") -> None:
    """Called at sign-in, the only moment the worker sees the password (or personal key)."""
    if enabled():
        store_master(master_for(secret, username, pw_kind))


def store_master(master: bytes) -> None:
    if not enabled():
        return
    secrets.write_local(KEY_SECRET, base64.b64encode(master).decode())
    with _lock:
        _state["epoch"] += 1
    invalidate()


def forget() -> None:
    if enabled():
        secrets.delete_local(KEY_SECRET)
    store.kv_set(CACHE_KV, "{}")
    with _lock:
        _state.update(values={}, names=[], loaded_at=0.0, check=None, error=None, mismatch=False, unreadable=[],
                      epoch=_state["epoch"] + 1)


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

def _apply(master: bytes | None, payload: dict, error: str | None, epoch: int | None = None) -> None:
    """Take the server's (or the offline copy's) answer. Nothing in it is trusted: an item that is not
    {"name": <vault name>, "blob": <text>} is skipped and never listed.

    "mismatch" means this computer's key is not the vault's (the check tag differs, or there is no check tag and an
    item fails): nothing is served and saving is refused until the user signs in again or resets the vault. An item
    that fails under the right key is only named in "unreadable": the others keep working and saving that key again
    replaces it. Reset is never the answer to one bad item.

    `epoch`: the answer is dropped when a sign-out or key change happened since the download started."""
    values, names, mismatch, unreadable = {}, [], False, []
    payload = payload if isinstance(payload, dict) else {}
    check = payload.get("check") if isinstance(payload.get("check"), str) else None
    items = payload.get("items") if isinstance(payload.get("items"), list) else []
    items = [it for it in items if isinstance(it, dict) and isinstance(it.get("name"), str) and NAME_RE.match(it["name"])
             and not it["name"].startswith(LOCAL_ONLY)]
    names = [it["name"] for it in items]
    if master and check and check != check_tag(master):  # a public value: no need for a constant-time comparison
        mismatch = True
    elif master:
        for it in items:
            try:
                values[it["name"]] = decrypt(master, it["name"], it.get("blob"))
            except ValueError:  # includes UnicodeDecodeError and a bad base64 body
                unreadable.append(it["name"])
        mismatch = bool(unreadable) and not check
    with _lock:
        if epoch is not None and epoch != _state["epoch"]:
            return
        _state.update(values={} if mismatch else values, names=names, check=check, error=error, mismatch=mismatch,
                      unreadable=[] if mismatch else unreadable, loaded_at=time.time())


def load(force: bool = False) -> None:
    """Download the user's vault (at most every REFRESH_S); offline, fall back to the last copy (ciphertext).

    The first load (and a forced one) blocks: no key is served before the vault answered. A routine refresh runs in
    a background thread and callers keep the values they have, so no request waits on the accounts database (a free
    Supabase project that went idle can take seconds to answer)."""
    if not force and time.time() - _state["loaded_at"] < REFRESH_S:
        return
    if not force and _state["loaded_at"] != 0.0:
        if _loading.acquire(blocking=False):
            threading.Thread(target=_refresh_held, name="vault-refresh", daemon=True).start()
        return
    if not _loading.acquire(timeout=30):
        return
    _refresh_held(force)


def _refresh_held(force: bool = False) -> None:
    """The download itself; runs with _loading held and releases it."""
    try:
        if not force and time.time() - _state["loaded_at"] < REFRESH_S:
            return  # another thread loaded it while this one waited
        epoch = _state["epoch"]  # a sign-out or key change while the server answers makes this download void
        sess = _session() if enabled() else None
        if not sess:
            with _lock:
                _state.update(values={}, names=[], check=None, error=None, mismatch=False, unreadable=[],
                              loaded_at=time.time())
            return
        user, device, token = sess
        master = _master()
        try:
            payload = _rpc("pbb_vault_get", p_username=user, p_device=device, p_token=token) or {}
            if epoch != _state["epoch"]:
                return
            store.kv_set(CACHE_KV, json.dumps({"user": user, "at": time.time(), "payload": payload}))
            _apply(master, payload, None, epoch)
        except (ValueError, SourceError, OSError) as e:
            from . import license
            c = _cached()
            fresh = c.get("user") == user and time.time() - c.get("at", 0) < license.OFFLINE_DAYS * 86400
            _apply(master, (c.get("payload") or {}) if fresh else {}, f"cofre indisponível ({e})", epoch)
    finally:
        _loading.release()


def _cached() -> dict:
    """The last downloaded copy (ciphertext), or {} when the stored text is not what this module wrote."""
    try:
        c = json.loads(store.kv_get(CACHE_KV) or "{}")
    except ValueError:
        return {}
    return c if isinstance(c, dict) and isinstance(c.get("at", 0), (int, float)) else {}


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
        raise ValueError("entre na sua conta (SOURCES → Conta) para salvar chaves no cofre / sign in to your account (SOURCES → Account) to save keys in the vault")
    if not master:
        raise ValueError("desbloqueie o cofre com sua senha (SOURCES → Conta) / unlock the vault with your password (SOURCES → Account)")
    load(force=True)
    if _state["mismatch"]:
        raise ValueError("o cofre foi cifrado com outra senha: redefina o cofre e salve as chaves de novo / the vault was encrypted with another password: reset the vault and save the keys again")
    body = []
    for name, value in items.items():
        if not NAME_RE.match(name) or name.startswith(LOCAL_ONLY):
            raise ValueError(f"nome de chave inválido: {name} / invalid key name: {name}")
        value = (value or "").strip()
        body.append({"name": name, "blob": encrypt(master, name, value) if value else None})
    if body:
        user, device, token = sess
        _rpc("pbb_vault_put", p_username=user, p_device=device, p_token=token, p_check=check_tag(master), p_items=body)
    load(force=True)
    return len(body)


def rekey(old_secret: str, old_kind: str, new_password: str, username: str) -> tuple[dict | None, dict, bytes]:
    """The vault and the synced settings re-encrypted for a new password, for pbb_change_password:
    (p_vault, report, new master key).

    p_vault is {"check", "items", "settings"?} (pbb.replace_vault): every vault item and every synced setting
    decrypted with the key of the current secret and encrypted with the new one. "settings" is sent only when the
    account has some, so the server leaves them alone otherwise. A vault the current secret cannot open (an
    administrator reset the password) is sent back exactly as stored and reported as report["unreadable"]: the user
    resets it and saves the keys again. p_vault is None when there is nothing to carry over. Items or settings that
    fail their own tag are left out and named in report["lost"] / report["settings_lost"]."""
    new = derive_password(new_password, username)
    sess = _session()
    if not sess:
        raise ValueError("entre na sua conta primeiro / sign in to your account first")
    user, device, token = sess
    stored = _rpc("pbb_vault_get", p_username=user, p_device=device, p_token=token) or {}
    rows = (_rpc("pbb_settings_get", p_username=user, p_device=device, p_token=token) or {}).get("items") or []
    check, items = stored.get("check"), stored.get("items") or []
    report = {"items": 0, "unreadable": False, "lost": [], "settings": 0, "settings_lost": []}
    if not check and not items and not rows:
        return None, report, new
    old = master_for(old_secret, username, old_kind)
    if check and check != check_tag(old):
        if not rows:
            return None, {**report, "items": len(items), "unreadable": True}, new
        payload = {"check": check, "items": [{"name": it.get("name"), "blob": it.get("blob")} for it in items
                                             if isinstance(it, dict)]}
        report.update(items=len(items), unreadable=True)
    else:
        moved, lost = _reencrypt(old, new, items, decrypt, encrypt)
        payload = {"check": check_tag(new), "items": moved}
        report.update(items=len(moved), lost=lost)
    if rows:
        payload["settings"], report["settings_lost"] = _reseal_settings(old, new, rows)
        report["settings"] = len(payload["settings"])
    return payload, report, new


def _reencrypt(old: bytes, new: bytes, rows: list, open_, close) -> tuple[list, list]:
    """[{name, blob}] opened with `old` and closed with `new`; rows that do not open are left out and named."""
    moved, lost = [], []
    for it in rows:
        if not isinstance(it, dict):
            continue  # not a row this client wrote; nothing to name
        name = it.get("name") if isinstance(it.get("name"), str) else ""
        try:
            moved.append({"name": name, "blob": close(new, name, open_(old, name, it.get("blob") or ""))})
        except (ValueError, KeyError, UnicodeDecodeError):
            lost.append(name)
    return moved, lost


def _reseal_settings(old: bytes, new: bytes, rows: list) -> tuple[list, list]:
    """Synced settings (settingsync) moved to the new key with the same name, value and timestamp."""
    from . import settingsync
    return _reencrypt(old, new, rows, settingsync.unseal,
                      lambda key, name, opened: settingsync.seal(key, name, *opened))


def reset() -> None:
    sess = _session()
    if not sess:
        raise ValueError("entre na sua conta primeiro / sign in to your account first")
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
            "unreadable": _state["unreadable"],
            "loaded_at": _state["loaded_at"] or None,
            "local": [{"name": n, "in_vault": n in _state["names"],
                       "origin": "credential" if secrets.read_local(n) else "env"} for n in sorted(local)]}


def h_unlock(body):
    """Sign in (or re-sign in) with username + password (or the old personal key, sent as "key"): also derives and
    stores the vault key. A refusal comes back as license's {"ok": false, "error", "code"}."""
    from . import license
    view = license.h_login({"username": body.get("username"), "password": body.get("password") or body.get("key")})
    if view.get("ok") is False:
        return view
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
            # only once the vault copy opened to this very value (a name the server lists is not proof)
            if n in local and _state["values"].get(n) == local[n].strip() and secrets.read_local(n):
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
