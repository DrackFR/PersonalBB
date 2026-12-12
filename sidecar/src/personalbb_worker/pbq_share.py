"""PBQuant apps shared with named colleagues through the PersonalBB account (docs/pbquant-sharing.md).

The owner of a published app (pbq_projects.publish) sends its frozen copy — the archive of work/apps/<app_id>, in the
.pbqz format of an exported project — to the accounts server with a list of recipient usernames
(supabase/migrations/20261212120000_pbb_app_share.sql). Only the owner and those recipients can download it: access
is checked by the server against each caller's session, and the owner can send a new version, change the list or
withdraw it at any time. A recipient's computer:

  * lists what was shared with them (GET /api/pbq/shares, which also lists the user's own shares);
  * receives one: the archive is downloaded, its SHA-256 checked, its contents checked like any imported archive
    (pbq_projects.check_archive) and installed as a *received* project. A received project holds someone else's
    code: it cannot be run or published until the user accepts it (pbq_projects.accept_project), as for an imported
    .pbqz. A newer version replaces the files of the same project (the previous state is snapshotted first) and the
    project goes back to "received", so changed code is accepted again;
  * then publishes it and pins it to the Launchpad like any app of their own (UI: PBQuant → Apps).

Not end-to-end encrypted: like the account itself, a shared app trusts the accounts server (said in the UI and the doc).
Dev/test profiles never reach the real accounts server (same guard as cloudsync): they use the fake one
(scripts/fake-auth-server.py, PERSONALBB_AUTH_URL).

Local bookkeeping, per signed-in user, in STATE_DIR/pbquant/meta/shares.json:
  {"<user>": {"sent": {app_id: share_id}, "received": {share_id: {"project", "version", "owner", "title"}}}}

Routes: GET /api/pbq/shares; POST /api/pbq/shares/{send,receive,revoke}.
"""

import base64
import hashlib
import json
import re
import zipfile
from pathlib import Path

from . import pbq_projects as pp
from . import secrets as _secrets

MAX_ARCHIVE = 9 * 1024 * 1024      # bytes of the .pbqz (the server refuses more)
MAX_RECIPIENTS = 50
USERNAME_RE = re.compile(r"^[A-Za-z0-9._-]{3,32}\Z")
SHARE_ID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")
REAL_AUTH_HOST = "afspvnkjhddzpspdonhg.supabase.co"  # the accounts project (supabase/README.md)
NOT_E2E = ("O app é guardado no servidor de contas como enviado (não é criptografado de ponta a ponta). / "
           "The app is stored on the accounts server as sent (not end-to-end encrypted).")


class Unavailable(ValueError):
    """Sharing cannot run now (signed out, a dev profile with the real server…): 409 with a `reason` the UI shows."""
    status = 409

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.payload = {"error": message, "reason": reason}


class Refusal(ValueError):
    """The server refused (unknown recipient, quota, not found): 400 with its `code` (and `unknown` names)."""
    status = 400

    def __init__(self, message: str, code: str | None, extra: dict | None = None):
        super().__init__(message)
        self.payload = {"error": message, "code": code, **(extra or {})}


# ------------------------------------------------------------------ account

def _session() -> dict:
    from . import license
    if _secrets.isolated() and REAL_AUTH_HOST in license.AUTH_URL:
        raise Unavailable("isolated", "desativado em perfis dev/test com a conta real: use o servidor de contas falso / "
                                      "off in dev/test profiles with the real account: use the fake accounts server")
    user, token = license._session()
    if not user or not token:
        raise Unavailable("signed_out", "entre na sua conta PersonalBB para compartilhar apps / "
                                        "sign in to your PersonalBB account to share apps")
    return {"p_username": user, "p_device": license.device_hash(), "p_token": token}


def _call(fn: str, **params) -> dict:
    """rpc that keeps the server's `unknown` list on an unknown_recipient refusal (license.rpc drops extra keys)."""
    from . import license
    sess = _session()
    try:
        out, _ = license.request_json(f"{license.AUTH_URL}/rest/v1/rpc/{fn}", license.SOURCE, timeout=60,
                                      json_body={**sess, **params},
                                      headers={"apikey": license.AUTH_KEY, "Content-Type": "application/json"})
    except license.SourceError as e:
        detail = getattr(e, "detail", None)
        if e.status and 400 <= e.status < 500 and detail:
            raise ValueError(detail) from None
        raise
    if isinstance(out, dict) and out.get("ok") is False:
        extra = {"unknown": out["unknown"]} if isinstance(out.get("unknown"), list) else None
        raise Refusal(out.get("error") or "recusado pelo servidor de contas / refused by the accounts server",
                      out.get("code"), extra)
    if not isinstance(out, dict):
        raise ValueError("resposta inesperada do servidor de contas / unexpected answer from the accounts server")
    return out


# ------------------------------------------------------------------ local bookkeeping

def _book_path() -> Path:
    return pp.meta_dir() / "shares.json"


def _load_book(user: str) -> dict:
    try:
        data = json.loads(_book_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    mine = data.get(user.lower()) if isinstance(data, dict) else None
    mine = mine if isinstance(mine, dict) else {}
    sent = {k: v for k, v in (mine.get("sent") or {}).items() if isinstance(v, str) and SHARE_ID_RE.match(v)} \
        if isinstance(mine.get("sent"), dict) else {}
    received = {k: v for k, v in (mine.get("received") or {}).items() if SHARE_ID_RE.match(k) and isinstance(v, dict)} \
        if isinstance(mine.get("received"), dict) else {}
    return {"sent": sent, "received": received}


def _save_book(user: str, book: dict) -> None:
    try:
        data = json.loads(_book_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data = data if isinstance(data, dict) else {}
    data[user.lower()] = book
    pp._write_json(pp._ensure(pp.meta_dir()) / "shares.json", data)


def _recipients(value) -> list[str]:
    if isinstance(value, str):
        value = [x for x in re.split(r"[\s,;]+", value) if x]
    if not isinstance(value, list) or not value or not all(isinstance(x, str) for x in value):
        raise ValueError("informe os usuários dos colegas / give your colleagues' usernames")
    names, seen = [], set()
    for x in value:
        x = x.strip().lstrip("@")
        if not USERNAME_RE.match(x):
            raise ValueError(f"usuário inválido / invalid username: {x!r}")
        if x.lower() not in seen:
            seen.add(x.lower())
            names.append(x)
    if len(names) > MAX_RECIPIENTS:
        raise ValueError(f"no máximo {MAX_RECIPIENTS} colegas por app / at most {MAX_RECIPIENTS} colleagues per app")
    return names


def _share_id(value) -> str:
    if not isinstance(value, str) or not SHARE_ID_RE.match(value.lower()):
        raise ValueError(f"compartilhamento inválido / invalid share id: {value!r}")
    return value.lower()


# ------------------------------------------------------------------ owner side

def _pack_app(app: dict) -> bytes:
    """Archive of the app's frozen copy (what colleagues get is what was published, not the live project)."""
    with pp._lock:
        folder = pp.apps_dir() / app["id"]
        if pp._is_link(folder) or not folder.is_dir():
            raise LookupError(f"cópia publicada não encontrada / published copy not found: {app['id']}")
        tmp = pp._new_tmp()
        try:
            dest = tmp / "app.pbqz"
            manifest = {"format": "pbquant-project", "version": 1, "id": app["project"], "main": app["notebook"],
                        "origin": None, "exported_at": pp._now(), "app": {"title": app["title"],
                                                                           "description": app["description"]}}
            pp._zip_folder(folder, dest, manifest)
            data = dest.read_bytes()
        finally:
            pp._rmtree_own(tmp)
    if len(data) > MAX_ARCHIVE:
        raise ValueError(f"app grande demais para compartilhar ({len(data) // 1024 // 1024} MB; máximo 9 MB) — "
                         f"tire dados e saídas grandes do projeto / app too large to share (max 9 MB): drop large data "
                         f"files and outputs from the project")
    return data


def send(app_id, recipients, share=None) -> dict:
    """Share a published app with colleagues, or send a new version / change who has it (same share)."""
    if not isinstance(app_id, str) or not pp.APP_ID_RE.match(app_id):
        raise ValueError(f"app inválido / invalid app id: {app_id!r}")
    names = _recipients(recipients)
    app = next((a for a in pp.list_apps()["apps"] if a["id"] == app_id), None)
    if not app:
        raise LookupError(f"app não encontrado / app not found: {app_id}")
    user = _session()["p_username"]
    book = _load_book(user)
    sid = _share_id(share) if share is not None else book["sent"].get(app_id)
    data = _pack_app(app)
    params = {"p_share": sid, "p_title": (app["title"] or app_id)[:120], "p_description": (app["description"] or "")[:2000],
              "p_notebook": app["notebook"][:200], "p_body": base64.b64encode(data).decode("ascii"),
              "p_sha256": hashlib.sha256(data).hexdigest(), "p_bytes": len(data), "p_recipients": names}
    try:
        out = _call("pbb_share_put", **params)
    except Refusal as e:
        if sid is not None and share is None and e.payload.get("code") == "not_found":  # withdrawn elsewhere: start anew
            book["sent"].pop(app_id, None)
            out = _call("pbb_share_put", **{**params, "p_share": None})
        else:
            raise
    book["sent"][app_id] = out["id"]
    _save_book(user, book)
    return {"share": {"id": out["id"], "app": app_id, "version": out.get("version"), "bytes": len(data),
                      "recipients": out.get("recipients") or []}, "note": NOT_E2E}


def revoke(share, recipients=None) -> dict:
    """Owner: withdraw the share (no recipients) or remove some colleagues. Recipient: drop it from their own list."""
    sid = _share_id(share)
    names = _recipients(recipients) if recipients not in (None, [], "") else None
    out = _call("pbb_share_revoke", p_share=sid, p_recipients=names)
    user = _session()["p_username"]
    book = _load_book(user)
    if out.get("deleted"):
        book["sent"] = {k: v for k, v in book["sent"].items() if v != sid}
    if out.get("left"):
        book["received"].pop(sid, None)  # the project stays: it is the user's copy now
    _save_book(user, book)
    return {k: out[k] for k in ("deleted", "left", "recipients") if k in out}


# ------------------------------------------------------------------ recipient side

def listing() -> dict:
    out = _call("pbb_share_list")
    user = _session()["p_username"]
    book = _load_book(user)
    projects = set(pp._load_meta())
    by_share = {v: k for k, v in book["sent"].items()}
    apps = {a["id"] for a in pp.list_apps()["apps"]}
    mine = []
    for s in out.get("mine") or []:
        if not isinstance(s, dict) or not isinstance(s.get("id"), str):
            continue
        app = by_share.get(s["id"])
        mine.append({**s, "app": app if app in apps else None})
    inbox = []
    for s in out.get("inbox") or []:
        if not isinstance(s, dict) or not isinstance(s.get("id"), str):
            continue
        rec = book["received"].get(s["id"]) or {}
        project = rec.get("project") if rec.get("project") in projects else None
        installed = rec.get("version") if project else None
        inbox.append({**s, "project": project, "installed_version": installed,
                      "update": bool(project) and isinstance(s.get("version"), int) and s["version"] != installed})
    return {"user": user, "mine": mine, "inbox": inbox, "note": NOT_E2E}


def _verified(got: dict) -> bytes:
    try:
        data = base64.b64decode(got.get("body") or "", validate=True)
    except (ValueError, TypeError):
        raise ValueError("arquivo recebido corrompido / received archive is corrupt") from None
    if len(data) > MAX_ARCHIVE or hashlib.sha256(data).hexdigest() != got.get("sha256"):
        raise ValueError("arquivo recebido não confere (SHA-256) / received archive does not match its SHA-256")
    return data


def _replace_files(pid: str, data: bytes, version, main) -> dict:
    """New version into an existing received project: snapshot, check and extract to tmp, swap, back to received."""
    with pp._lock:
        src = pp._project_path(pid)
        tmp = pp._new_tmp()
        try:
            arc = tmp.parent / f"{tmp.name}.pbqz"
            arc.write_bytes(data)
            try:
                with zipfile.ZipFile(arc) as zf:
                    entries = pp.check_archive(zf, skip_top=frozenset({pp.MANIFEST_NAME}))
                    pp._extract(zf, entries, tmp)
            except zipfile.BadZipFile:
                raise ValueError("não é um arquivo de projeto PBQuant (zip) / not a PBQuant project archive (zip)") from None
            finally:
                arc.unlink(missing_ok=True)
            pp._take_snapshot(pid, f"antes da versão {version} compartilhada / before shared version {version}")
            old = pp._trash_target(f"{pid}-shared-v{version}")
            pp._rename(src, old, "atualizar / update")
            try:
                pp._rename(tmp, src, "atualizar / update")
            except Exception:
                pp._rename(old, src, "desfazer / undo update")
                raise
        finally:
            pp._rmtree_own(tmp)
        meta = pp._load_meta()
        entry = meta[pid]
        entry["received"] = True  # changed code: accepted again before it runs
        entry["main"] = pp._main_of(src, main)
        pp._save_meta(meta)
        return pp._project_obj(pid, entry)


def receive(share) -> dict:
    """Download a shared app into a received project (new, or the same project for a newer version)."""
    sid = _share_id(share)
    got = _call("pbb_share_get", p_share=sid)
    data = _verified(got)
    user = _session()["p_username"]
    book = _load_book(user)
    rec = book["received"].get(sid) or {}
    pid = rec.get("project")
    if pid and pid in pp._load_meta():
        project = _replace_files(pid, data, got.get("version"), got.get("notebook"))
        updated = True
    else:
        with pp._lock:
            tmp = pp._new_tmp()
            try:
                arc = tmp / f"{pp._sanitize_name(got.get('title') or 'App compartilhado')[:60] or 'App compartilhado'}.pbqz"
                arc.write_bytes(data)
                project = pp.import_project(str(arc))["project"]
            finally:
                pp._rmtree_own(tmp)
        updated = False
    book["received"][sid] = {"project": project["id"], "version": got.get("version"), "owner": got.get("owner"),
                             "title": got.get("title")}
    _save_book(user, book)
    return {"project": project, "updated": updated, "share": {k: got.get(k) for k in
            ("id", "owner", "owner_display", "title", "description", "notebook", "version", "bytes", "updated_at")}}


# ------------------------------------------------------------------ routes

def h_list(q):
    return listing()


def h_send(b):
    b = pp._body(b)
    return send(b.get("app"), b.get("recipients"), b.get("share"))


def h_receive(b):
    b = pp._body(b)
    return receive(b.get("id"))


def h_revoke(b):
    b = pp._body(b)
    return revoke(b.get("id"), b.get("recipients"))


ROUTES_GET = [
    (r"^/api/pbq/shares$", h_list),
]

ROUTES_POST = [
    (r"^/api/pbq/shares/send$", h_send),
    (r"^/api/pbq/shares/receive$", h_receive),
    (r"^/api/pbq/shares/revoke$", h_revoke),
]
