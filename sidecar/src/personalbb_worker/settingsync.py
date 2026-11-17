"""Account settings sync (docs/auth-v2.md, pbb.user_settings): the UI's preferences and workspaces travel with the
account, encrypted on this computer like the API key vault, so another computer signed in to the same account gets them.

  * Each item is one UI setting (a localStorage key such as "pbb.views") holding an opaque string, plus the time the
    UI wrote it (`at`, ms). The UI merges per item, last writer wins on `at` (apps/desktop/src/sync.ts).
  * Encryption: vault.encrypt/decrypt (HMAC-SHA256 keystream + tag, standard library only) under a subkey of the vault
    key dedicated to settings, with the item name bound into the tag as "settings|<name>". A settings blob therefore
    never opens as a vault item (or as another setting), and the database only ever stores ciphertext (limits: docs/vault-crypto-review.md, F1).
  * The plaintext ({"v": value, "at": at}) is zlib-compressed first: workspaces are verbose JSON and the server caps
    each blob at 256 KB.
  * A deletion is stored as an encrypted tombstone (value null) instead of dropping the row, so it reaches the other
    computers in last-writer order instead of being undone by the next computer that still has the value.
  * Active only when signed in with the vault key on this computer (vault unlocked); otherwise the routes answer
    {"enabled": false, "reason"} and nothing leaves the machine.

Routes: GET /api/settings/sync (pull: decrypted items) and POST /api/settings/sync {"items": [{name, value, at}]}.
"""

import base64
import hashlib
import hmac
import json
import re
import zlib
from datetime import datetime

from . import license, vault

NAME_RE = re.compile(r"^[a-z][a-z0-9._-]{1,63}\Z")
MAX_BLOB = 262144  # pbb.user_settings.blob check
MAX_ITEMS = 128  # per account (pbb_settings_put)
PUT_BATCH = 64  # per call (pbb_settings_put)
_LABEL = b"personalbb-settings"


class Off(Exception):
    """Sync is not available here; `reason` is "disabled" (vault turned off), "signed_out" or "locked"."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


# ------------------------------------------------------------------ crypto

def _key(master: bytes) -> bytes:
    return hmac.new(master, _LABEL, hashlib.sha256).digest()


def seal(master: bytes, name: str, value: str | None, at: int) -> str:
    plain = zlib.compress(json.dumps({"v": value, "at": at}, separators=(",", ":")).encode(), 9)  # ASCII: a lone surrogate must not raise
    return vault.encrypt(_key(master), f"settings|{name}", base64.b64encode(plain).decode())


def unseal(master: bytes, name: str, blob: str) -> tuple[str | None, int]:
    """(value, at) of one blob; ValueError when it does not open with this key (or was made for another name)."""
    packed = vault.decrypt(_key(master), f"settings|{name}", blob)
    try:
        doc = json.loads(zlib.decompress(base64.b64decode(packed)))
    except (ValueError, zlib.error) as e:
        raise ValueError(f"{name}: conteúdo inválido / {name}: invalid content") from e
    value, at = doc.get("v"), doc.get("at")
    if (value is not None and not isinstance(value, str)) or not isinstance(at, int):
        raise ValueError(f"{name}: conteúdo inválido / {name}: invalid content")
    return value, at


# ------------------------------------------------------------------ session

def _context() -> tuple[dict, bytes]:
    """RPC session arguments and the vault key, or Off with the reason."""
    if not vault.enabled():
        raise Off("disabled")
    user, token = license._session()
    if not user or not token:
        raise Off("signed_out")
    master = vault._master()
    if not master:
        raise Off("locked")
    return {"p_username": user, "p_device": license.device_hash(), "p_token": token}, master


def _epoch_ms(iso: str | None) -> int | None:
    try:
        return int(datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        return None


# ------------------------------------------------------------------ pull / push

def pull() -> dict:
    """Every setting stored in the account, decrypted, and whose account it is (the UI keeps its sync state per
    user). Items that do not open with this computer's vault key (the
    password was reset by an administrator) are named in "unreadable": the UI overwrites them with its own copy."""
    sess, master = _context()
    rows = (license.rpc("pbb_settings_get", **sess) or {}).get("items") or []
    items, unreadable = [], []
    for r in rows:
        if not isinstance(r, dict):
            continue  # not a row: the server's answer is not trusted
        name = r.get("name") if isinstance(r.get("name"), str) else ""
        try:
            value, at = unseal(master, name, r.get("blob") or "")
        except (ValueError, UnicodeDecodeError):
            unreadable.append(name)
            continue
        items.append({"name": name, "value": value, "at": at, "updated_at": _epoch_ms(r.get("updated_at"))})
    return {"enabled": True, "username": sess["p_username"], "items": items, "unreadable": unreadable}


def _item(it: dict, master: bytes) -> dict:
    name, value, at = it.get("name"), it.get("value"), it.get("at")
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise ValueError(f"nome de preferência inválido: {name!r} / invalid preference name: {name!r}")
    if value is not None and not isinstance(value, str):
        raise ValueError(f"{name}: o valor deve ser texto ou null / {name}: the value must be text or null")
    if not isinstance(at, int) or isinstance(at, bool) or at < 0:
        raise ValueError(f"{name}: 'at' deve ser o horário da alteração em ms / {name}: 'at' must be the change time in ms")
    blob = seal(master, name, value, at)
    if len(blob) > MAX_BLOB:
        raise ValueError(f"{name}: grande demais para sincronizar ({len(blob) // 1024} KB cifrados; limite "
                         f"{MAX_BLOB // 1024} KB) / {name}: too large to sync ({len(blob) // 1024} KB encrypted; limit {MAX_BLOB // 1024} KB)")
    return {"name": name, "blob": blob}


def push(items: list) -> int:
    """Encrypt and store [{name, value, at}] (value null = deleted). All items are checked before anything is sent."""
    if not isinstance(items, list) or len(items) > MAX_ITEMS:
        raise ValueError(f"envie uma lista de até {MAX_ITEMS} preferências / send a list of up to {MAX_ITEMS} preferences")
    sess, master = _context()
    body = [_item(it if isinstance(it, dict) else {}, master) for it in items]
    if len({b["name"] for b in body}) != len(body):
        raise ValueError("preferência repetida na mesma lista / repeated preference in the same list")
    for i in range(0, len(body), PUT_BATCH):
        license.rpc("pbb_settings_put", **sess, p_items=body[i:i + PUT_BATCH])
    return len(body)


# ------------------------------------------------------------------ routes

def h_get(q):
    try:
        return pull()
    except Off as e:
        return {"enabled": False, "reason": e.reason, "items": [], "unreadable": []}


def h_post(body):
    try:
        return {"enabled": True, "ok": True, "count": push((body or {}).get("items"))}
    except Off as e:
        return {"enabled": False, "reason": e.reason, "ok": False, "count": 0}


ROUTES_GET = [(r"^/api/settings/sync$", h_get)]
ROUTES_POST = [(r"^/api/settings/sync$", h_post)]
