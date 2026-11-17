"""Accounts for installed copies (docs/auth-v2.md): username + password, activation keys and a license with an expiry
date, checked against the PersonalBB accounts database (Supabase project "personalbb").

How it works:
  * The worker calls the database only through its public RPC functions (pbb_*), with the project's publishable
    key; the tables are private, secrets are stored there as bcrypt hashes.
  * Signing in sends the password once. The server answers with a session token bound to this computer (device id =
    SHA-256 of the Windows MachineGuid, never the raw id). The token, the username and the kind of secret (pw_kind:
    "key" = the old personal key, "password" = a password the user chose) go to Windows Credential Manager; the
    password itself is never stored here. The next start checks the token, so the user signs in once per computer and
    stays signed in until "Sair", a password change elsewhere, the administrator revokes the device, or the license
    expires.
  * Accounts from before v2 keep working unchanged: their personal key is typed in the password field (pw_kind "key")
    and /api/license/activate stays as the old alias taking {"key"}.
  * Refusals of the sign-in flows (wrong password, expired license, used activation key…) reach the UI as
    {"ok": false, "error", "code"} with HTTP 200 — the same shape the server uses — so the screens can react to the
    code (and translate it). The status carries a code too when signed out: "license_expired", "session_ended" (the
    server refused the stored session) or "offline" (no server). Admin routes raise instead (HTTP 400 with the
    server's message).
  * Offline: a session confirmed in the last OFFLINE_DAYS keeps working without the server, never past the known
    license expiry.
  * Required only when PERSONALBB_REQUIRE_LOGIN=1 (set by the installed app's launcher). A development checkout
    (or the Mac browser setup) runs without it, but can still sign in from SOURCES to use the account's key vault.
  * Signing in also derives the user's vault key (vault.py); signing out forgets it.
"""

import functools
import hashlib
import json
import math
import os
import platform
import re
import sys
import threading
import time
import urllib.parse
from datetime import datetime, timezone

from . import __version__, secrets, store
from .net import SourceError, now_iso, request_json

SOURCE = "PersonalBB contas"
AUTH_URL = os.environ.get("PERSONALBB_AUTH_URL", "https://afspvnkjhddzpspdonhg.supabase.co")
# Publishable key: public by design (it only reaches the pbb_* functions, which check credentials themselves).
AUTH_KEY = os.environ.get("PERSONALBB_AUTH_KEY", "sb_publishable_i935_YPx5r1gxPDUJuNb6Q_WcaVVS0M")
OFFLINE_DAYS = 30
RECHECK_S = 6 * 3600
# After a failed check (server unreachable, no offline grace) the gate answers from memory for this long instead of
# making every request wait for another call to the server; the sign-in screen's "Tentar de novo" forces a check
# (/api/license/status?refresh=1).
RETRY_S = 60
LICENSE_WARN_DAYS = 15
# PERSONALBB_SESSION_SUFFIX keeps a test worker's session apart from the real one (same Windows user).
_SFX = os.environ.get("PERSONALBB_SESSION_SUFFIX", "")
USER_SECRET, TOKEN_SECRET, KIND_SECRET = f"SESSION_USER{_SFX}", f"SESSION_TOKEN{_SFX}", f"SESSION_PWKIND{_SFX}"
LAST_KV = f"license:last{_SFX}"
OPEN_PATHS = ("/api/health", "/api/license/", "/api/vault/unlock", "/api/app/info")
USERNAME_RE = re.compile(r"^[A-Za-z0-9._-]{3,32}$")
VERSION_RE = re.compile(r"^\d+(\.\d+){1,3}([-+][0-9A-Za-z.-]+)?$")
KEY_PURPOSES = ("signup", "renewal", "any")

_state = {"checked": 0.0, "retry_at": 0.0, "ok": False, "info": None, "error": None, "code": None, "hint": None,
          "offline": False}
_lock = threading.RLock()


def required() -> bool:
    return os.environ.get("PERSONALBB_REQUIRE_LOGIN", "") in ("1", "true", "yes")


class Refused(ValueError):
    """A refusal the server logged ({"ok": false, "error", "code"}) or the same rule checked here first."""

    def __init__(self, message: str, code: str | None = None):
        super().__init__(message)
        self.code = code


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
    """Call a pbb_* function. Logged refusals raise Refused (with the server's code); other server-side errors
    (invalid session, not an administrator…) raise ValueError with the server's message."""
    try:
        out, _ = request_json(f"{AUTH_URL}/rest/v1/rpc/{fn}", SOURCE, timeout=20, json_body=params,
                              headers={"apikey": AUTH_KEY, "Content-Type": "application/json"})
    except SourceError as e:
        detail = getattr(e, "detail", None)
        if e.status and 400 <= e.status < 500 and detail:
            raise ValueError(detail) from None
        raise
    if isinstance(out, dict) and out.get("ok") is False:
        raise Refused(out.get("error") or "recusado pelo servidor de contas / refused by the accounts server", out.get("code"))
    return out


# ------------------------------------------------------------------ rules checked before the server (same as SQL)

def validate_username(username: str) -> None:
    if not USERNAME_RE.match(username):
        raise Refused("usuário: de 3 a 32 caracteres (letras, números, ponto, _ ou -) / username: 3 to 32 characters (letters, digits, dot, _ or -)", "invalid_username")


def validate_password(password: str, username: str) -> None:
    if not 10 <= len(password.encode()) <= 72:
        raise Refused("a senha deve ter de 10 a 72 caracteres (letras acentuadas contam como 2) / the password must be 10 to 72 characters (accented letters count as 2)", "weak_password")
    if password.lower() == username.lower():
        raise Refused("a senha não pode ser igual ao nome de usuário / the password cannot be the same as the username", "weak_password")
    if len(set(password)) == 1:
        raise Refused("a senha não pode ser um único caractere repetido / the password cannot be a single repeated character", "weak_password")


def _credentials(body: dict, field: str = "password") -> tuple[str, str]:
    """(username, secret) from a request body. The secret is used exactly as typed (passwords compare exactly)."""
    user = (body.get("username") or "").strip()
    secret = body.get(field) or ""
    if not user or not secret:
        raise ValueError("informe usuário e senha / enter username and password")
    return user, secret


def _activation_key(body: dict) -> str:
    key = (body.get("activation_key") or "").strip()
    if not key:
        raise Refused("informe a chave de ativação (PBB-XXXXX-XXXXX-XXXXX-XXXXX) / enter the activation key (PBB-XXXXX-XXXXX-XXXXX-XXXXX)", "invalid_key")
    return key


# ------------------------------------------------------------------ license dates

def _ts(value) -> float | None:
    """Epoch seconds of a timestamp from the server; None for "no expiry" (or an unreadable value)."""
    if not value:
        return None
    try:
        d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()


def _expired(info: dict | None, now: float) -> bool:
    exp = _ts((info or {}).get("license_expires_at"))
    return exp is not None and now >= exp


def _license(info: dict, now: float) -> dict:
    """License fields of the status, computed from the expiry date (so they stay right offline)."""
    exp = _ts(info.get("license_expires_at"))
    days = None if exp is None else max(0, math.ceil((exp - now) / 86400))
    expired = exp is not None and now >= exp
    return {"license_expires_at": info.get("license_expires_at") if exp is not None else None, "days_left": days,
            "license_warning": days is not None and not expired and days <= LICENSE_WARN_DAYS,
            "license_expired": expired}


def _offline_until(last: dict) -> float | None:
    """How long the last confirmed session works without the server: OFFLINE_DAYS, capped at the license expiry."""
    if not last.get("ok_at"):
        return None
    until = last["ok_at"] + OFFLINE_DAYS * 86400
    exp = _ts(last.get("license_expires_at"))
    return min(until, exp) if exp is not None else until


# ------------------------------------------------------------------ session

def _session() -> tuple[str | None, str | None]:
    return secrets.get(USER_SECRET), secrets.get(TOKEN_SECRET)


def _kind() -> str:
    """pw_kind of the stored session; sessions from before v2 have none and are all personal keys."""
    return secrets.get(KIND_SECRET) or "key"


def _save_session(username: str, token: str, pw_kind: str) -> None:
    secrets.put(USER_SECRET, username)
    secrets.put(TOKEN_SECRET, token)
    secrets.put(KIND_SECRET, pw_kind)


def _last() -> dict:
    return json.loads(store.kv_get(LAST_KV) or "{}")


def _clear_session() -> None:
    for name in (USER_SECRET, TOKEN_SECRET, KIND_SECRET):
        secrets.put(name, "")
    store.kv_set(LAST_KV, json.dumps({}))
    from . import vault
    vault.forget()  # the vault key goes with the session


def _remember(info: dict) -> None:
    keep = ("username", "display_name", "role", "pw_kind", "must_change_password", "license_expires_at")
    store.kv_set(LAST_KV, json.dumps({**{k: info.get(k) for k in keep}, "ok_at": time.time()}))


def _accept(info: dict) -> None:
    """A session the server just confirmed (sign-in, check or password change)."""
    info = {k: v for k, v in info.items() if k != "token"}
    info["pw_kind"] = info.get("pw_kind") or _kind()
    _remember(info)
    with _lock:
        _state.update(ok=True, info=info, error=None, code=None, hint=None, offline=False, checked=time.time(),
                      retry_at=0.0)


def _signed_out(error: str | None = None, code: str | None = None, hint: str | None = None,
                retry_s: float = 0.0) -> None:
    with _lock:
        now = time.time()
        _state.update(ok=False, info=None, error=error, code=code, hint=hint, offline=False, checked=now,
                      retry_at=now + retry_s)


def check(force: bool = False) -> dict:
    """Current sign-in state; talks to the server at most every RECHECK_S (or when forced, or once the known license
    expiry has passed), and after a failed check not again for RETRY_S. The lock is held across the call, so
    concurrent requests wait for one answer instead of each calling the server."""
    with _lock:
        user, token = _session()
        now = time.time()
        if not user or not token:
            _state.update(ok=False, info=None, offline=False, checked=now)
            return _view()
        if not force and _state["ok"] and now - _state["checked"] < RECHECK_S and not _expired(_state["info"], now):
            return _view()
        if not force and not _state["ok"] and now < _state["retry_at"]:
            return _view()
        try:
            info = rpc("pbb_check", p_username=user, p_device=device_hash(), p_token=token)
            if info.get("pw_kind") and info["pw_kind"] != _kind():
                secrets.put(KIND_SECRET, info["pw_kind"])
            _accept(info)
        except ValueError as e:  # the server refused this session: sign in again
            _refused(user, str(e), now)
        except (SourceError, OSError) as e:
            _offline(user, e, now)
        return _view()


def _refused(user: str, error: str, now: float) -> None:
    last = _last()
    expired = (last.get("username") or "").lower() == user.lower() and _expired(last, now)
    _clear_session()
    if expired:
        _signed_out("sua licença venceu: entre com sua senha para renová-la", "license_expired", user)
    else:
        # The server gives one message for every reason (password changed elsewhere, device freed, 60 days idle, a
        # license expired without this computer knowing): signing in again answers with the precise refusal.
        _signed_out(f"sua sessão neste computador terminou: entre de novo ({error}) / your session on this computer ended: sign in again ({error})", "session_ended", user)


def _offline(user: str, err: Exception, now: float) -> None:
    """No server: honour a recent confirmation, never past the known license expiry."""
    last = _last()
    until = _offline_until(last)
    if (last.get("username") or "").lower() == user.lower() and until is not None and now < until:
        _state.update(ok=True, info=last, offline=True, error=None, code=None, hint=None, checked=now, retry_at=0.0)
    elif _expired(last, now):
        _signed_out("sua licença venceu: conecte-se à internet para renová-la / your license expired: connect to the internet to renew it", "license_expired", user, RETRY_S)
    else:
        _signed_out(f"sem conexão com o servidor de contas ({err}) / no connection to the accounts server ({err})", "offline", user, RETRY_S)


def _view() -> dict:
    now = time.time()
    ok = bool(_state["ok"])
    info = (_state["info"] or {}) if ok else {}
    return {"required": required(), "signed_in": ok, "username": info.get("username"),
            "display_name": info.get("display_name"), "role": info.get("role"),
            "pw_kind": info.get("pw_kind") if ok else None,
            "must_change_password": bool(info.get("must_change_password")), **_license(info, now),
            "error": _state["error"], "code": _state["code"], "username_hint": _state["hint"],
            "offline": ok and bool(_state["offline"]), "offline_until": _offline_until(_last()) if ok else None,
            "device": device_hash()[:12], "device_label": device_label(),
            "server": urllib.parse.urlsplit(AUTH_URL).hostname}


def allowed(path: str) -> bool:
    """Gate for the HTTP API: open paths always; everything else needs a session (with a valid license and no pending
    password change) when sign-in is required."""
    if not required() or path.startswith(OPEN_PATHS):
        return True
    info = _state["info"] if _state["ok"] else None
    if info is None or _expired(info, time.time()):
        check()
        info = _state["info"] if _state["ok"] else None
    return bool(info) and not info.get("must_change_password")


def _signed_in(info: dict, secret: str) -> dict:
    """Store the session a sign-in returned and derive the vault key (the only moment the secret is here)."""
    kind = info.get("pw_kind") or "key"
    _save_session(info["username"], info["token"], kind)
    from . import vault
    vault.remember_key(secret, info["username"], kind)
    _accept({**info, "pw_kind": kind})
    return {"ok": True, **_view()}


def _user_flow(handler):
    """Sign-in flows answer refusals as {"ok": false, "error", "code"} so the screen can act on the code."""
    @functools.wraps(handler)
    def run(body, *args):
        try:
            return handler(body, *args)
        except Refused as e:
            return {"ok": False, "error": str(e), "code": e.code}
    return run


# ------------------------------------------------------------------ routes: the user's own account

def h_status(q):
    st = check(force=q.get("refresh") == "1")
    if not st["signed_in"]:
        try:
            srv = rpc("pbb_status") or {}
            st["server_has_users"] = bool(srv.get("has_users"))
            st["signup"] = bool(srv.get("signup"))
        except (ValueError, SourceError, OSError) as e:
            st["server_has_users"] = None
            st["signup"] = None
            if st["code"] != "license_expired":  # the expired screen keeps its code and says it is offline itself
                st["code"], st["error"] = "offline", f"servidor de contas indisponível ({e}) / accounts server unavailable ({e})"
    return st


@_user_flow
def h_login(body):
    user, password = _credentials(body)
    info = rpc("pbb_login", p_username=user, p_password=password, p_device=device_hash(), p_label=device_label())
    return _signed_in(info, password)


def h_activate(body):
    """Old sign-in route ({username, key}): the personal key is the password of a pw_kind "key" account."""
    return h_login({"username": body.get("username"), "password": body.get("key")})


@_user_flow
def h_signup(body):
    user, password = _credentials(body)
    validate_username(user)
    validate_password(password, user)
    info = rpc("pbb_signup", p_username=user, p_password=password, p_activation_key=_activation_key(body),
               p_device=device_hash(), p_label=device_label(), p_display=(body.get("display_name") or "").strip() or None)
    return _signed_in(info, password)


@_user_flow
def h_redeem(body):
    """Renew a license with a new activation key. From the expired-license screen (nobody signed in here) it also
    signs in; for the account signed in here it refreshes the expiry; anyone else's session is left alone."""
    user, password = _credentials(body)
    out = rpc("pbb_redeem_key", p_username=user, p_password=password, p_activation_key=_activation_key(body),
              p_device=device_hash())
    renewed = {"added_days": out.get("added_days"), "renewed_until": out.get("license_expires_at")}
    me = _session()[0]
    if not me:
        return {**h_login({"username": user, "password": password}), **renewed}
    if me.lower() == user.lower():
        check(force=True)
    return {"ok": True, **_view(), **renewed}


@_user_flow
def h_password(body):
    """Change the password. The vault is re-encrypted for the new password and sent in the same call, so the server
    swaps both at once; a vault the old secret cannot open is left as it was and reported."""
    user, token = _session()
    if not user or not token:
        raise ValueError("entre na sua conta primeiro / sign in to your account first")
    current, new = body.get("current") or "", body.get("new") or ""
    if not current:
        raise Refused("informe a senha atual / enter the current password", "bad_credentials")
    validate_password(new, user)
    if new == current:
        raise Refused("a nova senha deve ser diferente da atual / the new password must differ from the current one", "weak_password")
    from . import vault
    payload, report, master = vault.rekey(current, _kind(), new, user)
    # The server replaces the whole vault with what is sent: rows that did not open would be deleted. Ask first.
    # (A vault the current secret cannot open at all is sent back untouched; its settings are unreadable anyway.)
    gone = [] if report["unreadable"] else report["lost"] + report["settings_lost"]
    if gone and not body.get("discard_unreadable"):
        raise Refused("não foi possível ler: " + ", ".join(gone) + ". Trocar a senha agora apaga esses itens da conta; "
                      "confirme para continuar ou salve-os de novo antes"
                      " / could not read: " + ", ".join(gone) + ". Changing the password now deletes these account items; "
                      "confirm to continue or save them again first", "vault_loss")
    out = rpc("pbb_change_password", p_username=user, p_device=device_hash(), p_token=token, p_current=current,
              p_new=new, p_vault=payload)
    kind = out.get("pw_kind") or "password"
    vault.store_master(master)  # key first: a crash here leaves a session the server already ended, not a stale key
    _save_session(user, out["token"], kind)
    _accept({**(_state["info"] or {"username": user}), "pw_kind": kind, "must_change_password": False})
    return {"ok": True, **_view(), "vault": report}


@_user_flow
def h_bootstrap(body):
    """First run of the whole system: creates the administrator (only while no user exists), signs this computer in
    and returns the personal key once so the owner can write it down."""
    user = (body.get("username") or "").strip()
    validate_username(user)
    out = rpc("pbb_bootstrap_admin", p_username=user, p_display=(body.get("display_name") or "").strip() or None)
    return {**h_login({"username": out["username"], "password": out["key"]}), "new_key": out["key"]}


def h_logout(body):
    user, token = _session()
    if user and token:
        try:
            rpc("pbb_logout", p_username=user, p_device=device_hash(), p_token=token)
        except (ValueError, SourceError, OSError):
            pass  # signing out locally still works offline
    _clear_session()
    _signed_out()
    return _view()


def _version(v: str | None) -> tuple:
    """1.2 == 1.2.0; pre-release and build suffixes are ignored."""
    nums = [int(x) for x in re.findall(r"\d+", re.split(r"[-+]", v or "")[0])[:4]]
    return tuple(nums + [0] * (4 - len(nums)))


def h_app_info(q):
    """Version published by the administrator (pbb_app_info) against this worker's version, for the update banner."""
    out = rpc("pbb_app_info") or {}
    published = out.get("version")
    url = out.get("url") if str(out.get("url") or "").startswith("https://") else None
    return {"local": __version__, "version": published, "url": url, "notes": out.get("notes"),
            "published_at": out.get("published_at"),
            "update_available": bool(published) and _version(published) > _version(__version__)}


# ------------------------------------------------------------------ routes: administration

def _admin(fn: str, **params):
    user, token = _session()
    if not user or not token:
        raise ValueError("entre como administrador primeiro / sign in as administrator first")
    return rpc(fn, p_admin=user, p_device=device_hash(), p_token=token, **params)


def _is_me(username: str) -> bool:
    return (_session()[0] or "").lower() == username.lower()


def h_users(q):
    return {"items": _admin("pbb_admin_list_users"), "at": now_iso()}


def h_create_user(body):
    out = _admin("pbb_admin_create_user", p_username=(body.get("username") or "").strip(),
                 p_display=body.get("display_name") or None, p_role=body.get("role") or "user",
                 p_max_devices=int(body.get("max_devices") or 3), p_note=body.get("note") or None)
    return {"username": out["username"], "new_key": out["key"]}


def h_user_disable(body, username):
    return _admin("pbb_admin_set_disabled", p_username=username, p_disabled=bool(body.get("disabled", True)))


def h_user_reset(body, username):
    """New personal key (the pre-v2 way to reset an account; it also works as a temporary password)."""
    out = _admin("pbb_admin_reset_key", p_username=username)
    if _is_me(out["username"]):
        # A new key for yourself ends every session of yours, this one included: sign this computer in again with
        # the new key at once, so the panel stays up and the key can be copied (and the vault key follows it).
        h_login({"username": out["username"], "password": out["key"]})
    return {"username": out["username"], "new_key": out["key"]}


def h_user_revoke(body, username):
    return _admin("pbb_admin_revoke_device", p_username=username, p_device_prefix=(body.get("device") or ""))


def h_user_license(body, username):
    """Set the expiry date (ISO timestamp) or remove it (null = no expiry)."""
    expires = body.get("expires_at") or None
    if expires is not None and _ts(expires) is None:
        raise ValueError("data de vencimento inválida / invalid expiry date")
    out = _admin("pbb_admin_set_license", p_username=username, p_expires_at=expires)
    if _is_me(username):
        check(force=True)
    return {"username": username, "license_expires_at": out.get("license_expires_at")}


def h_user_password_reset(body, username):
    """Temporary password (shown once): every session of that user ends and the old vault can no longer be read."""
    if _is_me(username):
        raise ValueError("para a sua própria conta use Alterar senha no menu do usuário / for your own account use Change password in the user menu")
    out = _admin("pbb_admin_reset_password", p_username=username)
    return {"username": username, "temp_password": out["temp_password"]}


def _int(body: dict, name: str, lo: int, hi: int, default: int | None = None) -> int | None:
    raw = body.get(name)
    if raw in (None, ""):
        return default
    try:
        v = int(raw)
    except (TypeError, ValueError):
        raise ValueError(f"{name}: informe um número inteiro / {name}: enter an integer") from None
    if not lo <= v <= hi:
        raise ValueError(f"{name}: entre {lo} e {hi} / {name}: must be between {lo} and {hi}")
    return v


def h_keys(q):
    return {"items": (_admin("pbb_admin_list_keys") or {}).get("items") or [], "at": now_iso()}


def h_create_keys(body):
    purpose = body.get("purpose") or "any"
    if purpose not in KEY_PURPOSES:
        raise ValueError(f"finalidade deve ser uma de {KEY_PURPOSES} / purpose must be one of {KEY_PURPOSES}")
    out = _admin("pbb_admin_create_keys", p_days=_int(body, "days", 1, 3650), p_count=_int(body, "count", 1, 100, 1),
                 p_note=(body.get("note") or "").strip() or None, p_valid_days=_int(body, "valid_days", 1, 3650),
                 p_purpose=purpose)
    return {"keys": out.get("keys") or []}


def h_key_revoke(body, key_id):
    return _admin("pbb_admin_revoke_key", p_key_id=int(key_id))


def h_events(q):
    out = _admin("pbb_admin_events", p_limit=_int(q, "limit", 1, 1000, 200))
    return {"items": (out or {}).get("items") or [], "at": now_iso()}


def h_release(body):
    version = (body.get("version") or "").strip()
    url = (body.get("url") or "").strip() or None
    if not VERSION_RE.match(version):
        raise ValueError("versão no formato 1.2.3 / version in the format 1.2.3")
    if url and not url.startswith("https://"):
        raise ValueError("o link da versão deve começar com https:// / the version link must start with https://")
    _admin("pbb_admin_set_release", p_version=version, p_url=url, p_notes=(body.get("notes") or "").strip() or None)
    return {"ok": True, "version": version}


_U = r"([A-Za-z0-9._-]{3,32})"
ROUTES_GET = [
    (r"^/api/license/status$", h_status),
    (r"^/api/license/users$", h_users),
    (r"^/api/license/keys$", h_keys),
    (r"^/api/license/events$", h_events),
    (r"^/api/app/info$", h_app_info),
]
ROUTES_POST = [
    (r"^/api/license/login$", h_login),
    (r"^/api/license/activate$", h_activate),
    (r"^/api/license/signup$", h_signup),
    (r"^/api/license/redeem$", h_redeem),
    (r"^/api/license/password$", h_password),
    (r"^/api/license/bootstrap$", h_bootstrap),
    (r"^/api/license/logout$", h_logout),
    (r"^/api/license/users$", h_create_user),
    (rf"^/api/license/users/{_U}/disable$", h_user_disable),
    (rf"^/api/license/users/{_U}/reset$", h_user_reset),
    (rf"^/api/license/users/{_U}/revoke$", h_user_revoke),
    (rf"^/api/license/users/{_U}/license$", h_user_license),
    (rf"^/api/license/users/{_U}/password-reset$", h_user_password_reset),
    (r"^/api/license/keys$", h_create_keys),
    (r"^/api/license/keys/(\d+)/revoke$", h_key_revoke),
    (r"^/api/license/release$", h_release),
]
