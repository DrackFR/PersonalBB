"""Sign-in for installed copies: a username and a personal key (XXXX-XXXX-XXXX-XXXX-XXXXXXXXXXX), checked once
per computer against the PersonalBB accounts database (Supabase project "personalbb").

How it works:
  * The worker calls the database only through its public RPC functions (pbb_*), with the project's publishable
    key; the tables are private and keys are stored there as bcrypt hashes.
  * Signing in sends the key once. The server answers with a session token bound to this computer (device id =
    SHA-256 of the Windows MachineGuid, never the raw id). The token and username go to Windows Credential
    Manager; the key itself is never stored here. The next start checks the token, so the user signs in once
    per computer and stays signed in until "Sair" (log off), a key reset or the administrator revokes the device.
  * Offline: a session confirmed in the last OFFLINE_DAYS keeps working without the server.
  * Required only when PERSONALBB_REQUIRE_LOGIN=1 (set by the installed app's launcher). A development checkout
    (or the Mac browser setup) runs without it, but can still sign in from SOURCES to use the account's key vault.
  * Signing in also derives the user's vault key (vault.py); signing out forgets it.
"""

import hashlib
import json
import os
import platform
import sys
import threading
import time
import urllib.parse

from . import secrets, store
from .net import SourceError, now_iso, request_json

SOURCE = "PersonalBB contas"
AUTH_URL = os.environ.get("PERSONALBB_AUTH_URL", "https://afspvnkjhddzpspdonhg.supabase.co")
# Publishable key: public by design (it only reaches the pbb_* functions, which check credentials themselves).
AUTH_KEY = os.environ.get("PERSONALBB_AUTH_KEY", "sb_publishable_i935_YPx5r1gxPDUJuNb6Q_WcaVVS0M")
OFFLINE_DAYS = 30
RECHECK_S = 6 * 3600
# PERSONALBB_SESSION_SUFFIX keeps a test worker's session apart from the real one (same Windows user).
_SFX = os.environ.get("PERSONALBB_SESSION_SUFFIX", "")
USER_SECRET, TOKEN_SECRET = f"SESSION_USER{_SFX}", f"SESSION_TOKEN{_SFX}"
OPEN_PATHS = ("/api/health", "/api/license/", "/api/vault/unlock")

_state = {"checked": 0.0, "ok": False, "info": None, "error": None}
_lock = threading.Lock()


def required() -> bool:
    return os.environ.get("PERSONALBB_REQUIRE_LOGIN", "") in ("1", "true", "yes")


# ------------------------------------------------------------------ device and server

def machine_id() -> str:
    """Windows MachineGuid (stable per installation of Windows); elsewhere a per-user fallback."""
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                                winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
                return str(winreg.QueryValueEx(k, "MachineGuid")[0])
        except OSError:
            pass
    return f"{platform.node()}|{os.environ.get('USERNAME') or os.environ.get('USER') or ''}"


def device_hash() -> str:
    return hashlib.sha256(f"personalbb|{machine_id()}".encode()).hexdigest()


def device_label() -> str:
    return f"{platform.node()} ({platform.system()} {platform.release()})"[:80]


def rpc(fn: str, **params) -> object:
    """Call a pbb_* function. Server-side refusals come back as ValueError with the server's message."""
    try:
        out, _ = request_json(f"{AUTH_URL}/rest/v1/rpc/{fn}", SOURCE, timeout=20, json_body=params,
                              headers={"apikey": AUTH_KEY, "Content-Type": "application/json"})
        # Refusals that must stay logged server-side come back as {"ok": false, "error": ...} (not an exception).
        if isinstance(out, dict) and out.get("ok") is False and out.get("error"):
            raise ValueError(out["error"])
        return out
    except SourceError as e:
        detail = getattr(e, "detail", None)
        if e.status and 400 <= e.status < 500 and detail:
            raise ValueError(detail) from None
        raise


# ------------------------------------------------------------------ session

def _session() -> tuple[str | None, str | None]:
    return secrets.get(USER_SECRET), secrets.get(TOKEN_SECRET)


def _save_session(username: str, token: str) -> None:
    secrets.put(USER_SECRET, username)
    secrets.put(TOKEN_SECRET, token)


def _clear_session() -> None:
    secrets.put(USER_SECRET, "")
    secrets.put(TOKEN_SECRET, "")
    store.kv_set("license:last", json.dumps({}))
    from . import vault
    vault.forget()  # the vault key goes with the session


def _remember(info: dict) -> None:
    store.kv_set("license:last", json.dumps({"username": info.get("username"), "display_name": info.get("display_name"),
                                             "role": info.get("role"), "ok_at": time.time()}))


def check(force: bool = False) -> dict:
    """Current sign-in state; talks to the server at most every RECHECK_S (or when forced)."""
    with _lock:
        user, token = _session()
        if not user or not token:
            _state.update(ok=False, info=None, error=None, checked=time.time())
            return _view()
        if not force and _state["ok"] and time.time() - _state["checked"] < RECHECK_S:
            return _view()
        try:
            info = rpc("pbb_check", p_username=user, p_device=device_hash(), p_token=token)
            _remember(info)
            _state.update(ok=True, info=info, error=None, checked=time.time())
        except ValueError as e:  # the server refused this session: sign in again
            _clear_session()
            _state.update(ok=False, info=None, error=str(e), checked=time.time())
        except (SourceError, OSError) as e:  # offline: honour a recent confirmation
            last = json.loads(store.kv_get("license:last") or "{}")
            fresh = last.get("username") == user and time.time() - last.get("ok_at", 0) < OFFLINE_DAYS * 86400
            _state.update(ok=fresh, info=last if fresh else None, checked=time.time(),
                          error=None if fresh else f"sem conexão com o servidor de contas ({e})")
        return _view()


def _view() -> dict:
    info = _state["info"] or {}
    last = json.loads(store.kv_get("license:last") or "{}")
    return {"required": required(), "signed_in": bool(_state["ok"]), "username": info.get("username"),
            "display_name": info.get("display_name"), "role": info.get("role"), "error": _state["error"],
            "device": device_hash()[:12], "device_label": device_label(),
            "offline_until": (last.get("ok_at", 0) + OFFLINE_DAYS * 86400) if last.get("ok_at") else None,
            "server": urllib.parse.urlsplit(AUTH_URL).hostname}


def allowed(path: str) -> bool:
    """Gate for the HTTP API: open paths always; everything else needs a session when sign-in is required."""
    if not required() or path.startswith(OPEN_PATHS):
        return True
    return bool(_state["ok"]) or check()["signed_in"]


# ------------------------------------------------------------------ routes

def h_status(q):
    st = check(force=q.get("refresh") == "1")
    if not st["signed_in"]:
        try:
            st["server_has_users"] = bool((rpc("pbb_status") or {}).get("has_users"))
        except (ValueError, SourceError, OSError) as e:
            st["server_has_users"] = None
            st["error"] = st["error"] or f"servidor de contas indisponível ({e})"
    return st


def h_activate(body):
    user = (body.get("username") or "").strip()
    key = (body.get("key") or "").strip()
    if not user or not key:
        raise ValueError("informe usuário e chave")
    info = rpc("pbb_activate", p_username=user, p_key=key, p_device=device_hash(), p_label=device_label())
    _save_session(info["username"], info["token"])
    _remember(info)
    from . import vault
    vault.remember_key(key, info["username"])  # the only moment the personal key is here: derive the vault key
    with _lock:
        _state.update(ok=True, info=info, error=None, checked=time.time())
    return _view()


def h_bootstrap(body):
    """First run of the whole system: creates the administrator (only while no user exists), signs this
    computer in and returns the key once so the owner can write it down."""
    user = (body.get("username") or "").strip()
    if not user:
        raise ValueError("informe o nome de usuário do administrador")
    out = rpc("pbb_bootstrap_admin", p_username=user, p_display=(body.get("display_name") or None))
    view = h_activate({"username": out["username"], "key": out["key"]})
    return {**view, "new_key": out["key"]}


def h_logout(body):
    user, token = _session()
    if user and token:
        try:
            rpc("pbb_logout", p_username=user, p_device=device_hash(), p_token=token)
        except (ValueError, SourceError, OSError):
            pass  # signing out locally still works offline
    _clear_session()
    with _lock:
        _state.update(ok=False, info=None, error=None, checked=time.time())
    return _view()


def _admin_args() -> dict:
    user, token = _session()
    if not user or not token:
        raise ValueError("entre como administrador primeiro")
    return {"p_admin": user, "p_device": device_hash(), "p_token": token}


def h_users(q):
    return {"items": rpc("pbb_admin_list_users", **_admin_args()), "at": now_iso()}


def h_create_user(body):
    out = rpc("pbb_admin_create_user", **_admin_args(), p_username=(body.get("username") or "").strip(),
              p_display=body.get("display_name") or None, p_role=body.get("role") or "user",
              p_max_devices=int(body.get("max_devices") or 3), p_note=body.get("note") or None)
    return {"username": out["username"], "new_key": out["key"]}


def h_user_disable(body, username):
    return rpc("pbb_admin_set_disabled", **_admin_args(), p_username=username, p_disabled=bool(body.get("disabled", True)))


def h_user_reset(body, username):
    me = (_session()[0] or "").lower()
    out = rpc("pbb_admin_reset_key", **_admin_args(), p_username=username)
    if out["username"].lower() == me:
        # A new key for yourself ends every session of yours, this one included: sign this computer in again with
        # the new key at once, so the panel stays up and the key can be copied (and the vault key follows it).
        h_activate({"username": out["username"], "key": out["key"]})
    return {"username": out["username"], "new_key": out["key"]}


def h_user_revoke(body, username):
    return rpc("pbb_admin_revoke_device", **_admin_args(), p_username=username, p_device_prefix=(body.get("device") or ""))


ROUTES_GET = [
    (r"^/api/license/status$", h_status),
    (r"^/api/license/users$", h_users),
]
ROUTES_POST = [
    (r"^/api/license/activate$", h_activate),
    (r"^/api/license/bootstrap$", h_bootstrap),
    (r"^/api/license/logout$", h_logout),
    (r"^/api/license/users$", h_create_user),
    (r"^/api/license/users/([A-Za-z0-9._-]{3,32})/disable$", h_user_disable),
    (r"^/api/license/users/([A-Za-z0-9._-]{3,32})/reset$", h_user_reset),
    (r"^/api/license/users/([A-Za-z0-9._-]{3,32})/revoke$", h_user_revoke),
]
