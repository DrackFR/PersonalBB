"""In-memory stand-in for the PersonalBB accounts server (docs/auth-v2.md, section "Contrato"), for trying the
sign-in screens, the account menu and USERS without touching the real Supabase project. Standard library only.

    python scripts/fake-auth-server.py [--port 18299]

then start a worker that requires sign-in and talks to it (a session suffix keeps any real session untouched):

    PERSONALBB_AUTH_URL=http://127.0.0.1:18299 PERSONALBB_REQUIRE_LOGIN=1 PERSONALBB_SESSION_SUFFIX=_FAKE \
        python -m personalbb_worker

It answers POST /rest/v1/rpc/<fn> like PostgREST does for the pbb_* functions: refusals come back as
{"ok": false, "error", "code"} (HTTP 200, as the SQL returns them), session errors as HTTP 403
{"code": "28000", "message": "sessao invalida"} and other raised errors as HTTP 400. Everything lives in memory and is
lost on exit; the seeded accounts and activation keys are printed at start. Secrets are hashed with PBKDF2 here
(bcrypt on the real server): the comparison rules are the same (pw_kind "key" after normalisation, "password" exact).
The sidecar tests import FakeAuth from this file, so the fake and the worker are tested against each other.
"""

import argparse
import hashlib
import hmac
import inspect
import json
import math
import re
import secrets
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DAY = 86400.0
LOCK_WINDOW_S, LOCK_FAILS = 15 * 60, 8
IDLE_DAYS = 60
CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
USERNAME_RE = re.compile(r"^[A-Za-z0-9._-]{3,32}$")
SETTING_RE = re.compile(r"^[a-z][a-z0-9._-]{1,63}$")
VAULT_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
PURPOSES = ("signup", "renewal", "any")
USER_ACTIONS = ("login", "activate", "redeem", "password")  # failures that count towards the per-user lockout
DEVICE_ACTIONS = ("signup", "redeem")                        # ... and towards the per-device lockout


class RpcError(Exception):
    """A raised SQL error: PostgREST answers with this HTTP status and {"code", "message"}."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


class Refusal(Exception):
    """A logged refusal: {"ok": false, "error", "code"} with HTTP 200."""

    def __init__(self, code: str, error: str):
        super().__init__(error)
        self.code, self.error = code, error


def _session_error() -> RpcError:
    return RpcError(403, "28000", "sessao invalida")


def iso(ts: float | None) -> str | None:
    return None if ts is None else datetime.fromtimestamp(ts, timezone.utc).isoformat()


def parse_ts(value) -> float | None:
    if value in (None, ""):
        return None
    try:
        d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise RpcError(400, "22007", "data invalida") from None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()


def norm_key(k: str | None) -> str:
    """pbb.norm_key: personal keys and temporary passwords compare upper-case, without whitespace."""
    return re.sub(r"\s", "", k or "").upper()


def norm_activation(k: str | None) -> str:
    s = re.sub(r"[^A-Z0-9]", "", (k or "").upper()).translate(str.maketrans("OIL", "011"))
    return s[3:] if len(s) == 23 and s.startswith("PBB") else s


def sha256(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def _random_chars(n: int) -> str:
    return "".join(CROCKFORD[b % 32] for b in secrets.token_bytes(n))  # 256 is a multiple of 32: uniform


def new_personal_key() -> str:
    s = _random_chars(27)
    return "-".join((s[0:4], s[4:8], s[8:12], s[12:16], s[16:]))


def new_activation_key() -> str:
    s = _random_chars(20)
    return "PBB-" + "-".join(s[i:i + 5] for i in range(0, 20, 5))


def _hash(secret: str) -> str:
    salt = secrets.token_hex(8)
    return salt + "$" + hashlib.pbkdf2_hmac("sha256", secret.encode(), salt.encode(), 1000).hex()


def _matches(stored: str, secret: str) -> bool:
    salt, _, want = stored.partition("$")
    return hmac.compare_digest(hashlib.pbkdf2_hmac("sha256", secret.encode(), salt.encode(), 1000).hex(), want)


def password_problem(password: str, username: str) -> str | None:
    if not 10 <= len(password.encode()) <= 72:
        return "a senha deve ter de 10 a 72 bytes"
    if password.lower() == username.lower():
        return "a senha nao pode ser igual ao nome de usuario"
    if len(set(password)) == 1:
        return "a senha nao pode ser um unico caractere repetido"
    return None


class FakeAuth:
    """The pbb_* contract over dicts. `call(fn, params)` returns the JSON result or raises RpcError; `clock` can be
    replaced (tests move time forward to expire licenses and idle sessions)."""

    def __init__(self, clock=time.time):
        self.clock = clock
        self.users: dict[str, dict] = {}        # lower(username) -> row
        self.devices: dict[tuple, dict] = {}    # (lower(username), device_hash) -> row
        self.keys: dict[int, dict] = {}         # activation keys by id
        self.redemptions: list[dict] = []
        self.events: list[dict] = []
        self.vaults: dict[str, dict] = {}       # lower(username) -> {"check", "items": {name: blob}}
        self.settings: dict[str, dict] = {}     # lower(username) -> {name: {"blob", "updated_at", "updated_device"}}
        self.data: dict[str, dict] = {}         # lower(username) -> {"meta", "blobs", "versions"} (pbb_data_*)
        self.shares: dict[str, dict] = {}       # share id -> shared PBQuant app (pbb_share_*)
        self.release = {"version": None, "url": None, "notes": None, "published_at": None}
        self._lock = threading.Lock()

    # ------------------------------------------------------------ dispatch

    def call(self, fn: str, params: dict):
        handler = getattr(self, fn, None) if fn.startswith("pbb_") else None
        try:
            bound = inspect.signature(handler).bind(**params) if handler else None
        except TypeError:  # parameter names that match no signature: PostgREST cannot find the function either
            bound = None
        if bound is None:
            raise RpcError(404, "PGRST202", f"Could not find the function public.{fn}({', '.join(sorted(params))})")
        with self._lock:
            try:
                return handler(*bound.args, **bound.kwargs)
            except Refusal as r:
                return {"ok": False, "error": r.error, "code": r.code}

    # ------------------------------------------------------------ helpers

    def _log(self, username, device, action, ok, reason=None):
        self.events.append({"at": self.clock(), "username": username, "device": device, "action": action, "ok": ok,
                            "reason": reason})

    def _locked(self, username: str | None, device: str | None, actions: tuple, by_device: bool = False) -> bool:
        since = self.clock() - LOCK_WINDOW_S
        fails = [e for e in self.events if not e["ok"] and e["at"] > since and e["action"] in actions]
        if by_device:
            return sum(e["device"] == device for e in fails) >= LOCK_FAILS
        return sum((e["username"] or "").lower() == (username or "").lower() for e in fails) >= LOCK_FAILS

    def _user(self, username: str | None) -> dict | None:
        return self.users.get((username or "").lower())

    def _verify(self, u: dict | None, secret: str | None) -> bool:
        """Constant work whether or not the user exists (no enumeration by timing)."""
        if u is None:
            _matches(_hash("decoy"), secret or "")
            return False
        given = norm_key(secret) if u["pw_kind"] == "key" else (secret or "")
        return _matches(u["hash"], given)

    def _days_left(self, u: dict) -> int | None:
        exp = u["license_expires_at"]
        return None if exp is None else max(0, math.ceil((exp - self.clock()) / DAY))

    def _expired(self, u: dict) -> bool:
        return u["license_expires_at"] is not None and u["license_expires_at"] <= self.clock()

    def _license(self, u: dict) -> dict:
        return {"license_expires_at": iso(u["license_expires_at"]), "days_left": self._days_left(u)}

    def _new_user(self, username, display, role, secret, pw_kind, *, must_change=False, expires=None, key_id=None,
                  created_by=None, max_devices=3, note=None) -> dict:
        now = self.clock()
        u = {"username": username, "display_name": display, "role": role, "pw_kind": pw_kind,
             "hash": _hash(norm_key(secret) if pw_kind == "key" else secret), "hint": secret[-4:],
             "must_change_password": must_change, "license_expires_at": expires, "activation_key_id": key_id,
             "password_changed_at": None, "key_rotated_at": now, "disabled": False, "max_devices": max_devices,
             "note": note, "created_at": now, "created_by": created_by, "last_login": None}
        self.users[username.lower()] = u
        return u

    def _set_secret(self, u: dict, secret: str, pw_kind: str, must_change: bool) -> None:
        u.update(pw_kind=pw_kind, hash=_hash(norm_key(secret) if pw_kind == "key" else secret), hint=secret[-4:],
                 must_change_password=must_change, key_rotated_at=self.clock())
        for (owner, _), d in self.devices.items():
            if owner == u["username"].lower():
                d["token_hash"] = None

    def _issue(self, u: dict, device: str, label: str | None) -> str:
        """Register this device (within max_devices) and return a fresh session token."""
        key = (u["username"].lower(), device)
        d = self.devices.get(key)
        if not d or d["revoked"]:
            active = sum(1 for (owner, _), x in self.devices.items() if owner == key[0] and not x["revoked"])
            if active >= u["max_devices"]:
                raise Refusal("device_limit", f"limite de {u['max_devices']} dispositivos atingido; peca ao "
                                              "administrador para liberar um")
        tok = secrets.token_hex(32)
        now = self.clock()
        self.devices[key] = {"label": (label or (d or {}).get("label") or "")[:80], "token_hash": sha256(tok),
                             "issued_at": now, "first_seen": (d or {}).get("first_seen", now), "last_seen": now,
                             "revoked": False}
        u["last_login"] = now
        return tok

    def _session(self, username, device, token) -> dict:
        u = self._user(username)
        d = self.devices.get(((username or "").lower(), device)) if u else None
        now = self.clock()
        if (not u or u["disabled"] or not d or d["revoked"] or not d["token_hash"]
                or not hmac.compare_digest(d["token_hash"], sha256(token or "")) or d["issued_at"] < u["key_rotated_at"]
                or now - d["last_seen"] > IDLE_DAYS * DAY or self._expired(u)):
            raise _session_error()
        d["last_seen"] = now
        return u

    def _admin(self, admin, device, token) -> dict:
        u = self._session(admin, device, token)
        if u["role"] != "admin":
            raise RpcError(403, "42501", "somente administradores")
        return u

    def _target(self, username) -> dict:
        u = self._user(username)
        if not u:
            raise RpcError(400, "22023", f"usuario {username} nao existe")
        return u

    def _login_view(self, u: dict, token: str) -> dict:
        return {"ok": True, "username": u["username"], "display_name": u["display_name"], "role": u["role"],
                "token": token, "pw_kind": u["pw_kind"], "must_change_password": u["must_change_password"],
                **self._license(u)}

    def _key_for(self, raw: str, purpose: str) -> dict:
        """The activation key behind `raw`, usable for `purpose`, or a refusal."""
        h = sha256(norm_activation(raw))
        k = next((x for x in self.keys.values() if x["key_hash"] == h), None)
        if k is None:
            raise Refusal("invalid_key", "chave de ativacao invalida")
        if k["revoked_at"] is not None:
            raise Refusal("key_revoked", "esta chave de ativacao foi revogada")
        if k["redeemed_at"] is not None:
            raise Refusal("key_used", "esta chave de ativacao ja foi usada")
        if k["valid_until"] is not None and k["valid_until"] <= self.clock():
            raise Refusal("key_expired", "o prazo para usar esta chave de ativacao terminou")
        if k["purpose"] not in ("any", purpose):
            raise Refusal("invalid_key", "esta chave serve so para " + ("criar conta" if k["purpose"] == "signup"
                                                                       else "renovar a licenca"))
        return k

    def _redeem(self, k: dict, u: dict, kind: str) -> tuple[float | None, float]:
        before = u["license_expires_at"]
        after = max(before or 0.0, self.clock()) + k["days"] * DAY
        k.update(redeemed_by=u["username"], redeemed_at=self.clock())
        u["license_expires_at"] = after
        self.redemptions.append({"key_id": k["id"], "user": u["username"], "at": self.clock(), "days": k["days"],
                                 "expires_before": before, "expires_after": after, "kind": kind})
        return before, after

    def _key_status(self, k: dict) -> str:
        if k["revoked_at"] is not None:
            return "revogada"
        if k["redeemed_at"] is not None:
            return "usada"
        if k["valid_until"] is not None and k["valid_until"] <= self.clock():
            return "vencida"
        return "disponivel"

    # ------------------------------------------------------------ kept functions

    def pbb_status(self):
        return {"has_users": bool(self.users), "server_time": iso(self.clock()), "signup": True}

    def pbb_bootstrap_admin(self, p_username, p_display=None):
        if self.users:
            raise RpcError(403, "42501", "ja existe um administrador")
        if not USERNAME_RE.match(p_username or ""):
            raise RpcError(400, "23514", "nome de usuario invalido")
        key = new_personal_key()
        self._new_user(p_username, p_display, "admin", key, "key")
        self._log(p_username, None, "bootstrap", True)
        return {"username": p_username, "key": key, "role": "admin"}

    def pbb_activate(self, p_username, p_key, p_device, p_label=None):
        out = self._login(p_username, p_key, p_device, p_label, "activate")
        return {k: out[k] for k in ("ok", "username", "display_name", "role", "token")}

    def pbb_check(self, p_username, p_device, p_token):
        u = self._session(p_username, p_device, p_token)
        return {"ok": True, "username": u["username"], "display_name": u["display_name"], "role": u["role"],
                "pw_kind": u["pw_kind"], "must_change_password": u["must_change_password"], **self._license(u)}

    def pbb_logout(self, p_username, p_device, p_token):
        self._session(p_username, p_device, p_token)
        self.devices[(p_username.lower(), p_device)].update(token_hash=None, revoked=True)
        self._log(p_username, p_device, "logout", True)
        return {"ok": True}

    def pbb_admin_create_user(self, p_admin, p_device, p_token, p_username, p_display=None, p_role="user",
                              p_max_devices=3, p_note=None):
        admin = self._admin(p_admin, p_device, p_token)
        if self._user(p_username):
            raise RpcError(409, "23505", f"usuario {p_username} ja existe")
        if not USERNAME_RE.match(p_username or ""):
            raise RpcError(400, "23514", "nome de usuario invalido")
        key = new_personal_key()
        self._new_user(p_username, p_display, p_role or "user", key, "key", must_change=True,
                       created_by=admin["username"], max_devices=p_max_devices or 3, note=p_note)
        self._log(p_username, None, "create", True, "por " + p_admin)
        return {"username": p_username, "key": key}

    def pbb_admin_list_users(self, p_admin, p_device, p_token):
        self._admin(p_admin, p_device, p_token)
        out = []
        for u in sorted(self.users.values(), key=lambda x: x["created_at"]):
            key = self.keys.get(u["activation_key_id"]) if u["activation_key_id"] else None
            devices = sorted(((dev, d) for (owner, dev), d in self.devices.items() if owner == u["username"].lower()),
                             key=lambda x: -x[1]["last_seen"])
            out.append({"username": u["username"], "display_name": u["display_name"], "role": u["role"],
                        "disabled": u["disabled"], "max_devices": u["max_devices"], "key_hint": u["hint"],
                        "note": u["note"], "created_at": iso(u["created_at"]), "pw_kind": u["pw_kind"],
                        "must_change_password": u["must_change_password"],
                        "license_expires_at": iso(u["license_expires_at"]), "last_login": iso(u["last_login"]),
                        "activation_key_hint": key["hint"] if key else None,
                        "devices": [{"device": dev[:12], "label": d["label"], "last_seen": iso(d["last_seen"]),
                                     "revoked": d["revoked"]} for dev, d in devices]})
        return out

    def pbb_admin_set_disabled(self, p_admin, p_device, p_token, p_username, p_disabled):
        self._admin(p_admin, p_device, p_token)
        if p_username.lower() == p_admin.lower():
            raise RpcError(403, "42501", "nao desative a propria conta")
        u = self._user(p_username)
        if u:
            u["disabled"] = bool(p_disabled)
        self._log(p_username, None, "disable" if p_disabled else "enable", True, "por " + p_admin)
        return {"ok": u is not None}

    def pbb_admin_reset_key(self, p_admin, p_device, p_token, p_username):
        self._admin(p_admin, p_device, p_token)
        u = self._target(p_username)
        key = new_personal_key()
        self._set_secret(u, key, "key", must_change=True)
        self._log(p_username, None, "reset_key", True, "por " + p_admin)
        return {"username": u["username"], "key": key}

    def pbb_admin_revoke_device(self, p_admin, p_device, p_token, p_username, p_device_prefix):
        self._admin(p_admin, p_device, p_token)
        hit = False
        for (owner, dev), d in self.devices.items():
            if owner == p_username.lower() and len(p_device_prefix or "") >= 8 and dev.startswith(p_device_prefix):
                d.update(revoked=True, token_hash=None)
                hit = True
        self._log(p_username, p_device_prefix, "revoke_device", True, "por " + p_admin)
        return {"ok": hit}

    def pbb_vault_get(self, p_username, p_device, p_token):
        u = self._session(p_username, p_device, p_token)
        v = self.vaults.get(u["username"].lower(), {"check": None, "items": {}})
        return {"check": v["check"], "items": [{"name": n, "blob": b} for n, b in sorted(v["items"].items())]}

    def pbb_vault_put(self, p_username, p_device, p_token, p_check, p_items):
        u = self._session(p_username, p_device, p_token)
        v = self.vaults.setdefault(u["username"].lower(), {"check": None, "items": {}})
        if v["check"] is None:
            v["check"] = p_check
        elif v["check"] != p_check:
            raise RpcError(400, "22023", "cofre cifrado com outra chave pessoal: redefina o cofre")
        for it in p_items:
            if it.get("blob") is None:
                v["items"].pop(it["name"], None)
            else:
                v["items"][it["name"]] = it["blob"]
        self._log(p_username, p_device, "vault_put", True, f"{len(p_items)} itens")
        return {"ok": True, "count": len(p_items)}

    def pbb_vault_reset(self, p_username, p_device, p_token):
        u = self._session(p_username, p_device, p_token)
        self.vaults.pop(u["username"].lower(), None)
        self._log(p_username, p_device, "vault_reset", True)
        return {"ok": True}

    # ------------------------------------------------------------ new user functions

    def pbb_login(self, p_username, p_password, p_device, p_label=None):
        return self._login(p_username, p_password, p_device, p_label, "login")

    def _login(self, p_username, p_password, p_device, p_label, action):
        if self._locked(p_username, p_device, USER_ACTIONS):
            self._log(p_username, p_device, action, False, "bloqueado")
            raise Refusal("locked", "muitas tentativas; tente de novo em 15 minutos")
        u = self._user(p_username)
        if not self._verify(u, p_password):
            self._log(p_username, p_device, action, False, "credenciais")
            raise Refusal("bad_credentials", "usuario ou senha invalidos")
        if u["disabled"]:
            self._log(p_username, p_device, action, False, "desativado")
            raise Refusal("disabled", "usuario desativado")
        if self._expired(u):
            self._log(p_username, p_device, action, False, "licenca vencida")
            raise Refusal("license_expired", "sua licenca venceu; informe uma nova chave de ativacao para renovar")
        try:
            tok = self._issue(u, p_device, p_label)
        except Refusal:
            self._log(p_username, p_device, action, False, "limite de dispositivos")
            raise
        self._log(u["username"], p_device, action, True)
        return self._login_view(u, tok)

    def pbb_signup(self, p_username, p_password, p_activation_key, p_device, p_label=None, p_display=None):
        if self._locked(None, p_device, DEVICE_ACTIONS, by_device=True):
            self._log(p_username, p_device, "signup", False, "bloqueado")
            raise Refusal("locked", "muitas tentativas; tente de novo em 15 minutos")
        if not USERNAME_RE.match(p_username or ""):
            raise Refusal("invalid_username", "usuario: 3 a 32 caracteres (letras, numeros . _ -)")
        problem = password_problem(p_password or "", p_username)
        if problem:
            raise Refusal("weak_password", problem)
        if self._user(p_username):
            raise Refusal("username_taken", "este nome de usuario ja existe")
        try:
            k = self._key_for(p_activation_key, "signup")
        except Refusal as r:
            self._log(p_username, p_device, "signup", False, r.code)
            raise
        u = self._new_user(p_username, p_display, "user", p_password, "password", key_id=k["id"])
        self._redeem(k, u, "signup")
        tok = self._issue(u, p_device, p_label)
        self._log(p_username, p_device, "signup", True)
        return self._login_view(u, tok)

    def pbb_redeem_key(self, p_username, p_password, p_activation_key, p_device):
        if (self._locked(p_username, p_device, USER_ACTIONS)
                or self._locked(None, p_device, DEVICE_ACTIONS, by_device=True)):
            self._log(p_username, p_device, "redeem", False, "bloqueado")
            raise Refusal("locked", "muitas tentativas; tente de novo em 15 minutos")
        u = self._user(p_username)
        if not self._verify(u, p_password):
            self._log(p_username, p_device, "redeem", False, "credenciais")
            raise Refusal("bad_credentials", "usuario ou senha invalidos")
        if u["disabled"]:
            raise Refusal("disabled", "usuario desativado")
        if u["license_expires_at"] is None:
            raise Refusal("lifetime", "esta conta nao tem vencimento: nao precisa de renovacao")
        try:
            k = self._key_for(p_activation_key, "renewal")
        except Refusal as r:
            self._log(p_username, p_device, "redeem", False, r.code)
            raise
        self._redeem(k, u, "renewal")
        self._log(u["username"], p_device, "redeem", True, f"+{k['days']} dias")
        return {"ok": True, **self._license(u), "added_days": k["days"]}

    def pbb_change_password(self, p_username, p_device, p_token, p_current, p_new, p_vault=None):
        u = self._session(p_username, p_device, p_token)
        if self._locked(p_username, p_device, USER_ACTIONS):
            raise Refusal("locked", "muitas tentativas; tente de novo em 15 minutos")
        if not self._verify(u, p_current):
            self._log(p_username, p_device, "password", False, "credenciais")
            raise Refusal("bad_credentials", "senha atual incorreta")
        problem = password_problem(p_new or "", u["username"])
        if problem:
            raise Refusal("weak_password", problem)
        self._set_secret(u, p_new, "password", must_change=False)
        u["password_changed_at"] = self.clock()
        if p_vault is not None:  # the re-encrypted vault replaces the old one in the same step as the password
            self.vaults[u["username"].lower()] = {"check": p_vault.get("check"),
                                                 "items": {it["name"]: it["blob"] for it in p_vault.get("items") or []}}
            if isinstance(p_vault.get("settings"), list):  # pbb.replace_vault: without "settings" they stay as they are
                self.settings[u["username"].lower()] = {
                    it["name"]: {"blob": it["blob"], "updated_at": self.clock(), "updated_device": p_device[:12]}
                    for it in p_vault["settings"]}
        tok = self._issue(u, p_device, None)
        self._log(u["username"], p_device, "password", True)
        return {"ok": True, "token": tok, "pw_kind": "password"}

    def pbb_settings_get(self, p_username, p_device, p_token):
        u = self._session(p_username, p_device, p_token)
        rows = self.settings.get(u["username"].lower(), {})
        return {"ok": True, "items": [{"name": n, "blob": r["blob"], "updated_at": iso(r["updated_at"])}
                                      for n, r in sorted(rows.items())]}

    def pbb_settings_put(self, p_username, p_device, p_token, p_items):
        u = self._session(p_username, p_device, p_token)
        rows = self.settings.setdefault(u["username"].lower(), {})
        for it in p_items:
            if not SETTING_RE.match(it.get("name") or ""):
                raise RpcError(400, "22023", "nome de preferencia invalido")
            if it.get("blob") is None:
                rows.pop(it["name"], None)
            elif not 16 <= len(it["blob"]) <= 262144:
                raise RpcError(400, "22023", "preferencia fora do tamanho permitido")
            else:
                rows[it["name"]] = {"blob": it["blob"], "updated_at": self.clock(), "updated_device": p_device[:12]}
        return {"ok": True, "count": len(p_items)}

    # ------------------------------------------------------------ personal data (20261123180000_pbb_data_sync)

    DATA_LIMIT, DATA_HARD = 150 * 1024 * 1024, 200 * 1024 * 1024

    def _data(self, u) -> dict:
        return self.data.setdefault(u["username"].lower(), {"meta": None, "blobs": {}, "versions": {}})

    @staticmethod
    def _data_usage(d) -> int:
        return sum(len(b["body"]) for b in d["blobs"].values()) + sum(len(v["manifest"]) for v in d["versions"].values())

    @staticmethod
    def _version_json(v) -> dict:
        return {k: (iso(v[k]) if k == "created_at" else v[k]) for k in ("gen", "kind", "created_at", "device", "label", "bytes")}

    def _data_gc(self, d, grace_s: float) -> None:
        used = {b for v in d["versions"].values() for b in v["refs"]}
        now = self.clock()
        for bid in [b for b, row in d["blobs"].items() if b not in used and row["created_at"] < now - grace_s]:
            del d["blobs"][bid]

    def _data_retain(self, d) -> None:
        head, now = d["meta"]["head_gen"], self.clock()
        main = sorted((v for v in d["versions"].values() if v["kind"] != "side"), key=lambda v: v["gen"], reverse=True)
        keep = {v["gen"] for v in main[:5]}
        for days, unit in ((14, "%Y-%m-%d"), (183, "%Y-%m")):
            seen = set()
            for v in main:
                if v["created_at"] > now - days * DAY:
                    bucket = datetime.fromtimestamp(v["created_at"], timezone.utc).strftime(unit)
                    if bucket not in seen:
                        seen.add(bucket)
                        keep.add(v["gen"])
        for g, v in list(d["versions"].items()):
            if g != head and g not in keep and not (v["kind"] == "side" and v["created_at"] > now - 30 * DAY):
                del d["versions"][g]
        self._data_gc(d, DAY)
        while self._data_usage(d) > self.DATA_LIMIT:
            victims = sorted(g for g in d["versions"] if g != head)
            if not victims:
                break
            del d["versions"][victims[0]]
            self._data_gc(d, DAY)

    def pbb_data_state(self, p_username, p_device, p_token):
        d = self._data(self._session(p_username, p_device, p_token))
        m = d["meta"] or {}
        return {"ok": True, "key_check": m.get("key_check"), "head": m.get("head_gen"),
                "recovery": m.get("recovery") is not None, "bytes": self._data_usage(d), "limit": self.DATA_LIMIT,
                "versions": [self._version_json(v) for _, v in sorted(d["versions"].items(), reverse=True)]}

    def pbb_data_init(self, p_username, p_device, p_token, p_key_check):
        d = self._data(self._session(p_username, p_device, p_token))
        if not re.match(r"^[A-Za-z0-9_-]{16,64}$", p_key_check or ""):
            raise RpcError(400, "23514", "key_check invalido")
        if d["meta"] is None:
            d["meta"] = {"key_check": p_key_check, "head_gen": None, "next_gen": 1, "recovery": None}
            self._log(p_username, p_device, "data_init", True)
        return {"ok": True, "key_check": d["meta"]["key_check"]}

    def pbb_data_missing(self, p_username, p_device, p_token, p_ids):
        d = self._data(self._session(p_username, p_device, p_token))
        if not isinstance(p_ids, list) or len(p_ids) > 8192:
            raise RpcError(400, "22023", "lista de blocos inválida")
        return {"ok": True, "missing": sorted({str(i) for i in p_ids} - set(d["blobs"]))}

    def pbb_data_put(self, p_username, p_device, p_token, p_blobs):
        d = self._data(self._session(p_username, p_device, p_token))
        if not isinstance(p_blobs, list) or len(p_blobs) > 64 or len(json.dumps(p_blobs)) > 8 * 1024 * 1024:
            raise RpcError(400, "22023", "lote de blocos inválido")
        n = 0
        for it in p_blobs:
            bid, body = it.get("id"), it.get("body")
            if not re.match(r"^[0-9a-f]{32}$", bid or "") or not isinstance(body, str) or not 16 <= len(body) <= 4194304:
                raise RpcError(400, "23514", "bloco invalido")
            if bid not in d["blobs"]:
                d["blobs"][bid] = {"body": body, "created_at": self.clock()}
                n += 1
        if self._data_usage(d) > self.DATA_HARD:
            raise RpcError(400, "22023", "limite de espaço dos dados pessoais atingido")
        return {"ok": True, "count": n}

    def pbb_data_commit(self, p_username, p_device, p_token, p_expected, p_kind, p_manifest, p_refs, p_bytes,
                        p_label=None):
        d = self._data(self._session(p_username, p_device, p_token))
        if p_kind not in ("auto", "manual", "restore", "side") or not isinstance(p_refs, list) or len(p_refs) > 8192:
            raise RpcError(400, "22023", "versão inválida")
        m = d["meta"]
        if m is None:
            raise RpcError(400, "22023", "área de dados não iniciada")
        if p_kind != "side" and m["head_gen"] != p_expected:
            return {"ok": False, "code": "conflict", "head": m["head_gen"],
                    "error": "outro computador enviou uma versão mais nova / another computer sent a newer version"}
        if any(r not in d["blobs"] for r in p_refs):
            raise RpcError(400, "22023", "blocos ausentes")
        if not isinstance(p_manifest, str) or not 16 <= len(p_manifest) <= 4194304 or (p_label and len(p_label) > 80):
            raise RpcError(400, "23514", "versão inválida")
        g = m["next_gen"]
        d["versions"][g] = {"gen": g, "kind": p_kind, "created_at": self.clock(), "device": p_device[:12],
                            "label": p_label, "bytes": max(int(p_bytes or 0), 0), "manifest": p_manifest,
                            "refs": set(p_refs)}
        m["next_gen"] = g + 1
        if p_kind != "side":
            m["head_gen"] = g
        self._data_retain(d)
        return {"ok": True, "gen": g, "head": m["head_gen"]}

    def pbb_data_get(self, p_username, p_device, p_token, p_gen):
        d = self._data(self._session(p_username, p_device, p_token))
        v = d["versions"].get(p_gen)
        if v is None:
            return {"ok": False, "code": "not_found", "error": "versão não encontrada / version not found"}
        return {**self._version_json(v), "ok": True, "manifest": v["manifest"]}

    def pbb_data_blobs(self, p_username, p_device, p_token, p_ids):
        d = self._data(self._session(p_username, p_device, p_token))
        if not isinstance(p_ids, list) or len(p_ids) > 64:
            raise RpcError(400, "22023", "lista de blocos inválida")
        return {"ok": True, "blobs": [{"id": i, "body": d["blobs"][i]["body"]} for i in sorted(set(p_ids)) if i in d["blobs"]]}

    def pbb_data_set_recovery(self, p_username, p_device, p_token, p_recovery):
        d = self._data(self._session(p_username, p_device, p_token))
        if d["meta"] is None:
            raise RpcError(400, "22023", "área de dados não iniciada")
        d["meta"]["recovery"] = p_recovery
        return {"ok": True}

    def pbb_data_recovery(self, p_username, p_device, p_token):
        d = self._data(self._session(p_username, p_device, p_token))
        return {"ok": True, "recovery": (d["meta"] or {}).get("recovery")}

    def pbb_data_purge(self, p_username, p_device, p_token):
        u = self._session(p_username, p_device, p_token)
        self.data.pop(u["username"].lower(), None)
        self._log(p_username, p_device, "data_purge", True)
        return {"ok": True}

    # ------------------------------------------------------------ shared PBQuant apps (20261212120000_pbb_app_share)

    SHARE_MAX, SHARE_BODY, SHARE_TOTAL, SHARE_TO = 20, 12582912, 60 * 1024 * 1024, 50

    def _share_recipients(self, owner: dict, names) -> tuple[list[str], list[str]]:
        if not isinstance(names, list):
            raise RpcError(400, "22023", "recipients must be a list of usernames")
        if len(names) > self.SHARE_TO:
            raise RpcError(400, "22023", "at most 50 recipients")
        ids, unknown = [], []
        for n in names:
            u = self._user(n) if isinstance(n, str) and re.match(r"^[A-Za-z0-9._-]{3,32}$", n) else None
            if not u or u["disabled"]:
                unknown.append(n if isinstance(n, str) else "")
            elif u is not owner and u["username"].lower() not in ids:
                ids.append(u["username"].lower())
        return ids, unknown

    def _share_recipients_json(self, s: dict) -> list:
        return [{"username": self.users[k]["username"], "display": self.users[k]["display_name"],
                 "fetched_version": t["fetched_version"], "fetched_at": iso(t["fetched_at"])}
                for k, t in sorted(s["to"].items())]

    def pbb_share_put(self, p_username, p_device, p_token, p_share, p_title, p_description, p_notebook, p_body,
                      p_sha256, p_bytes, p_recipients):
        u = self._session(p_username, p_device, p_token)
        me = u["username"].lower()
        ids, unknown = self._share_recipients(u, p_recipients)
        if unknown:
            self._log(p_username, p_device, "share_put", False, "unknown_recipient")
            return {"ok": False, "code": "unknown_recipient", "unknown": unknown,
                    "error": "usuário(s) não encontrado(s) / user(s) not found: " + ", ".join(unknown)}
        if not ids:
            return {"ok": False, "code": "no_recipient", "error": "escolha pelo menos um colega / choose at least one colleague"}
        shares = self.shares
        if p_share is not None and (p_share not in shares or shares[p_share]["owner"] != me):
            self._log(p_username, p_device, "share_put", False, "not_found")
            return {"ok": False, "code": "not_found", "error": "compartilhamento não encontrado / share not found"}
        mine = [s for s in shares.values() if s["owner"] == me]
        if p_share is None and len(mine) >= self.SHARE_MAX:
            return {"ok": False, "code": "quota", "error": "limite de 20 apps compartilhados / limit of 20 shared apps"}
        used = sum(len(s["body"]) for s in mine if s["id"] != p_share)
        if used + len(p_body or "") > self.SHARE_TOTAL:
            return {"ok": False, "code": "quota", "error": "limite de 60 MB em apps compartilhados / 60 MB limit for shared apps"}
        if not (isinstance(p_title, str) and 1 <= len(p_title) <= 120 and isinstance(p_notebook, str)
                and 1 <= len(p_notebook) <= 200 and isinstance(p_body, str) and 16 <= len(p_body) <= self.SHARE_BODY
                and isinstance(p_sha256, str) and re.match(r"^[0-9a-f]{64}$", p_sha256)
                and isinstance(p_bytes, int) and 1 <= p_bytes <= 9437184 and len(p_description or "") <= 2000):
            raise RpcError(400, "23514", "new row violates check constraint")
        now = self.clock()
        if p_share is None:
            sid = "%s-%s-%s-%s-%s" % tuple(secrets.token_hex(n) for n in (4, 2, 2, 2, 6))
            s = shares[sid] = {"id": sid, "owner": me, "version": 1, "created_at": now, "to": {}}
        else:
            s = shares[p_share]
            s["version"] += 1
            s["to"] = {k: t for k, t in s["to"].items() if k in ids}
        s.update(title=p_title, description=p_description or "", notebook=p_notebook, body=p_body, sha256=p_sha256,
                 bytes=p_bytes, updated_at=now)
        for k in ids:
            s["to"].setdefault(k, {"added_at": now, "fetched_version": None, "fetched_at": None})
        self._log(p_username, p_device, "share_put", True, s["id"])
        return {"ok": True, "id": s["id"], "version": s["version"], "recipients": self._share_recipients_json(s)}

    def pbb_share_list(self, p_username, p_device, p_token):
        me = self._session(p_username, p_device, p_token)["username"].lower()
        shares = sorted(self.shares.values(), key=lambda s: s["updated_at"], reverse=True)
        mine = [{"id": s["id"], "title": s["title"], "description": s["description"], "notebook": s["notebook"],
                 "bytes": s["bytes"], "version": s["version"], "created_at": iso(s["created_at"]),
                 "updated_at": iso(s["updated_at"]), "recipients": self._share_recipients_json(s)}
                for s in shares if s["owner"] == me]
        inbox = [{"id": s["id"], "owner": self.users[s["owner"]]["username"],
                  "owner_display": self.users[s["owner"]]["display_name"], "title": s["title"],
                  "description": s["description"], "notebook": s["notebook"], "bytes": s["bytes"], "sha256": s["sha256"],
                  "version": s["version"], "updated_at": iso(s["updated_at"]), "added_at": iso(s["to"][me]["added_at"]),
                  "fetched_version": s["to"][me]["fetched_version"]}
                 for s in shares if me in s["to"] and not self.users[s["owner"]]["disabled"]]
        return {"ok": True, "mine": mine, "inbox": inbox}

    def pbb_share_get(self, p_username, p_device, p_token, p_share):
        me = self._session(p_username, p_device, p_token)["username"].lower()
        s = self.shares.get(p_share)
        if not s or self.users[s["owner"]]["disabled"] or (s["owner"] != me and me not in s["to"]):
            self._log(p_username, p_device, "share_get", False, "not_found")
            return {"ok": False, "code": "not_found", "error": "compartilhamento não encontrado / share not found"}
        if me in s["to"]:
            s["to"][me].update(fetched_version=s["version"], fetched_at=self.clock())
        self._log(p_username, p_device, "share_get", True, s["id"])
        o = self.users[s["owner"]]
        return {"ok": True, "id": s["id"], "owner": o["username"], "owner_display": o["display_name"],
                "title": s["title"], "description": s["description"], "notebook": s["notebook"], "body": s["body"],
                "sha256": s["sha256"], "bytes": s["bytes"], "version": s["version"], "updated_at": iso(s["updated_at"])}

    def pbb_share_revoke(self, p_username, p_device, p_token, p_share, p_recipients=None):
        u = self._session(p_username, p_device, p_token)
        me = u["username"].lower()
        shares = self.shares
        s = shares.get(p_share)
        if s and s["owner"] == me:
            if p_recipients is None:
                del shares[p_share]
                self._log(p_username, p_device, "share_delete", True, p_share)
                return {"ok": True, "deleted": True}
            ids, _ = self._share_recipients(u, p_recipients)
            for k in ids:
                s["to"].pop(k, None)
            self._log(p_username, p_device, "share_revoke", True, p_share)
            return {"ok": True, "deleted": False, "recipients": self._share_recipients_json(s)}
        if not s or me not in s["to"]:
            return {"ok": False, "code": "not_found", "error": "compartilhamento não encontrado / share not found"}
        del s["to"][me]
        self._log(p_username, p_device, "share_leave", True, p_share)
        return {"ok": True, "deleted": False, "left": True}

    def pbb_app_info(self):
        r = self.release
        return {"ok": True, "version": r["version"], "url": r["url"], "notes": r["notes"],
                "published_at": iso(r["published_at"])}

    # ------------------------------------------------------------ new admin functions

    def pbb_admin_create_keys(self, p_admin, p_device, p_token, p_days, p_count=1, p_note=None, p_valid_days=None,
                              p_purpose="any"):
        admin = self._admin(p_admin, p_device, p_token)
        if not 1 <= int(p_days) <= 3650 or not 1 <= int(p_count) <= 100 or p_purpose not in PURPOSES:
            raise RpcError(400, "22023", "parametros invalidos para gerar chaves")
        now = self.clock()
        out = []
        for _ in range(int(p_count)):
            key = new_activation_key()
            kid = len(self.keys) + 1
            valid_until = now + int(p_valid_days) * DAY if p_valid_days else None
            self.keys[kid] = {"id": kid, "key_hash": sha256(norm_activation(key)), "hint": key[-4:], "days": int(p_days),
                              "note": p_note, "created_by": admin["username"], "created_at": now,
                              "valid_until": valid_until, "redeemed_by": None, "redeemed_at": None, "revoked_at": None,
                              "purpose": p_purpose}
            out.append({"id": kid, "key": key, "hint": key[-4:], "days": int(p_days), "valid_until": iso(valid_until),
                        "purpose": p_purpose})
        self._log(p_admin, p_device, "create_keys", True, f"{p_count} x {p_days} dias")
        return {"ok": True, "keys": out}

    def pbb_admin_list_keys(self, p_admin, p_device, p_token):
        self._admin(p_admin, p_device, p_token)
        return {"ok": True, "items": [
            {"id": k["id"], "hint": k["hint"], "days": k["days"], "note": k["note"], "purpose": k["purpose"],
             "status": self._key_status(k), "created_at": iso(k["created_at"]), "valid_until": iso(k["valid_until"]),
             "redeemed_by": k["redeemed_by"], "redeemed_at": iso(k["redeemed_at"])}
            for k in sorted(self.keys.values(), key=lambda x: -x["id"])]}

    def pbb_admin_revoke_key(self, p_admin, p_device, p_token, p_key_id):
        self._admin(p_admin, p_device, p_token)
        k = self.keys.get(int(p_key_id))
        if k is None:
            raise Refusal("invalid_key", "chave de ativacao nao encontrada")
        if k["redeemed_at"] is not None:
            raise Refusal("key_used", "esta chave ja foi usada e nao pode ser revogada")
        k["revoked_at"] = k["revoked_at"] or self.clock()
        self._log(p_admin, p_device, "revoke_key", True, f"chave ...{k['hint']}")
        return {"ok": True}

    def pbb_admin_set_license(self, p_admin, p_device, p_token, p_username, p_expires_at=None):
        self._admin(p_admin, p_device, p_token)
        u = self._target(p_username)
        u["license_expires_at"] = parse_ts(p_expires_at)
        self._log(p_username, None, "set_license", True, f"por {p_admin}: {p_expires_at or 'sem vencimento'}")
        return {"ok": True, "license_expires_at": iso(u["license_expires_at"])}

    def pbb_admin_reset_password(self, p_admin, p_device, p_token, p_username):
        self._admin(p_admin, p_device, p_token)
        u = self._target(p_username)
        temp = "-".join(_random_chars(4) for _ in range(3))
        self._set_secret(u, temp, "key", must_change=True)
        self._log(p_username, None, "reset_password", True, "por " + p_admin)
        return {"ok": True, "temp_password": temp}

    def pbb_admin_events(self, p_admin, p_device, p_token, p_limit=200):
        self._admin(p_admin, p_device, p_token)
        rows = self.events[::-1][:max(1, min(int(p_limit or 200), 1000))]
        return {"ok": True, "items": [{"at": iso(e["at"]), "username": e["username"], "device": (e["device"] or "")[:12],
                                       "action": e["action"], "ok": e["ok"], "reason": e["reason"]} for e in rows]}

    def pbb_admin_set_release(self, p_admin, p_device, p_token, p_version, p_url=None, p_notes=None):
        self._admin(p_admin, p_device, p_token)
        self.release = {"version": p_version, "url": p_url, "notes": p_notes, "published_at": self.clock()}
        self._log(p_admin, p_device, "set_release", True, p_version)
        return {"ok": True}

    # ------------------------------------------------------------ seed for manual testing

    def seed(self) -> dict:
        """Accounts that show every screen: a legacy administrator (personal key, no expiry), a license about to
        expire, an expired one, an admin-created user who must change the temporary key, and activation keys."""
        now = self.clock()
        admin_key = new_personal_key()
        self._new_user("admin", "Administrador", "admin", admin_key, "key")
        self._new_user("maria", "Maria Souza", "user", "maria-senha-2026", "password", expires=now + 10 * DAY + 3600)
        self._new_user("joao", "João Lima", "user", "joao-senha-2026", "password", expires=now - 3 * DAY)
        novato_key = new_personal_key()
        self._new_user("novato", "Novato", "user", novato_key, "key", must_change=True, created_by="admin")
        self.release = {"version": "0.2.0", "url": "https://example.com/personalbb/0.2.0",
                        "notes": "Contas v2: senha, chaves de ativação e licença.", "published_at": now}
        keys = {}
        for purpose, days, note in (("signup", 30, "cadastro"), ("signup", 30, "cadastro"),
                                    ("renewal", 90, "renovação"), ("any", 365, "anual")):
            k = new_activation_key()
            kid = len(self.keys) + 1
            self.keys[kid] = {"id": kid, "key_hash": sha256(norm_activation(k)), "hint": k[-4:], "days": days,
                              "note": note, "created_by": "admin", "created_at": now, "valid_until": now + 30 * DAY,
                              "redeemed_by": None, "redeemed_at": None, "revoked_at": None, "purpose": purpose}
            keys.setdefault(purpose, []).append((k, days))
        return {"accounts": [("admin", admin_key, "administrador, chave pessoal antiga, sem vencimento"),
                             ("maria", "maria-senha-2026", "senha, licença vence em 10 dias"),
                             ("joao", "joao-senha-2026", "senha, licença vencida há 3 dias"),
                             ("novato", novato_key, "criado pelo admin: precisa trocar a senha")],
                "keys": keys}


# ------------------------------------------------------------------ HTTP (PostgREST-shaped)

def make_handler(fake: FakeAuth):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            print(f"[fake-auth] {self.command} {self.path} {args[1] if len(args) > 1 else ''}", flush=True)

        def _send(self, status: int, payload) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            m = re.match(r"^/rest/v1/rpc/([a-z_]+)$", self.path)
            if not m:
                return self._send(404, {"code": "PGRST000", "message": "not found"})
            try:
                params = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                self._send(200, fake.call(m.group(1), params))
            except RpcError as e:
                self._send(e.status, {"code": e.code, "message": e.message, "details": None, "hint": None})
            except (ValueError, KeyError) as e:
                self._send(400, {"code": "22023", "message": str(e), "details": None, "hint": None})

    return Handler


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--port", type=int, default=18299)
    ap.add_argument("--empty", action="store_true", help="no seeded accounts (shows the first-run administrator screen)")
    args = ap.parse_args()
    fake = FakeAuth()
    print(f"Servidor de contas falso em http://127.0.0.1:{args.port} (PERSONALBB_AUTH_URL)")
    if not args.empty:
        seeded = fake.seed()
        print("\nContas:")
        for user, secret, what in seeded["accounts"]:
            print(f"  {user:8} {secret:34} {what}")
        print("\nChaves de ativação (válidas por 30 dias):")
        for purpose, ks in seeded["keys"].items():
            for k, days in ks:
                print(f"  {k}  {days:>3} dias  {purpose}")
    print(flush=True)
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(fake))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
