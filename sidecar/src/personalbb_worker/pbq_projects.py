"""PBQuant Desktop project store: projects, snapshots, the examples catalogue and published apps (docs/pbquant.md).

Everything lives under STATE_DIR/pbquant (computed on every call, so a test or dev profile never reaches the real
folder):

  work/projects/<id>/   one folder per project (Jupyter's file browser sees work/)
  work/apps/<app_id>/   frozen copy of a published project
  meta/projects.json    {id: {created, origin, published, received, main}}
  meta/apps.json        [{id, title, description, project, notebook, published_at}]
  meta/snapshots/<id>/  <snapshot_id>.zip + index.json
  meta/trash/           deleted projects, replaced app copies, pre-revert folders (never removed automatically)
  meta/outbox/          exported archives (<id>-<utc>.pbqz)
  meta/tmp/             build area: copies are assembled here, then renamed into place (same volume)

This module moves and deletes the user's work, so:
  * ids follow the contract's rule (plus no reserved Windows name) and are unique case-insensitively;
  * every path is checked to stay inside its root, and links / junctions (any reparse point) are never followed,
    copied or archived;
  * nothing is removed: delete moves to meta/trash, revert snapshots the current state first and trashes the old
    folder, rename/duplicate never overwrite;
  * new folders are built in meta/tmp and renamed into place, so a failure leaves the previous state intact; a file
    held open (Windows) turns into a 409 the UI can show;
  * one process-wide lock serialises mutations, meta/*.json is written atomically and rebuilt from the folders when
    missing or corrupt (a corrupt file is kept aside, not deleted);
  * imported archives are untrusted: names, types, counts and sizes are checked before anything is written.

Stdlib only. Routes are exported as ROUTES_GET / ROUTES_POST for app.py to mount.
"""

import json
import os
import re
import secrets
import shutil
import stat
import threading
import time
import unicodedata
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from . import config
from .docviewer import Raw

# ------------------------------------------------------------------ constants

ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.()\-]{0,79}$")
ID_MAX = 80
RESERVED = frozenset({"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$",
                      *(f"COM{i}" for i in "0123456789¹²³"), *(f"LPT{i}" for i in "0123456789¹²³")})
APP_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,59}$")
EXAMPLE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
SNAPSHOT_ID_RE = re.compile(r"^\d{8}T\d{6}Z-[0-9a-f]{6}$")
SKIP_DIRS = frozenset({".ipynb_checkpoints", "__pycache__"})
BAD_CHARS = set('<>:"|?*\\') | {chr(c) for c in range(32)} | {"\x7f"}

MANIFEST_NAME = "pbquant-project.json"  # inside an exported archive, never extracted into the project
ARCHIVE_EXT = ".pbqz"
MAX_ARCHIVE_FILE_BYTES = 1024 * 1024 * 1024  # the .pbqz file itself
MAX_IMPORT_ENTRIES = 5000
MAX_IMPORT_BYTES = 512 * 1024 * 1024  # total uncompressed
MAX_IMPORT_RATIO = 200  # uncompressed / compressed, checked for entries over RATIO_MIN_BYTES
RATIO_MIN_BYTES = 1024 * 1024
MAX_PATH_DEPTH = 32
MAX_REL_PATH = 400

KERNELSPEC = {"name": "pbquant", "display_name": "PBQuant Python 3", "language": "python"}

ASSET_CLASSES = [
    {"id": "equity", "label": ["Ações", "Equity"]},
    {"id": "fixed_income", "label": ["Renda fixa", "Fixed income"]},
    {"id": "funds", "label": ["Fundos", "Funds"]},
    {"id": "fx", "label": ["Câmbio", "FX"]},
    {"id": "macro", "label": ["Macro", "Macro"]},
    {"id": "portfolio", "label": ["Carteira", "Portfolio"]},
]
WORKFLOWS = [
    {"id": "security_selection", "label": ["Seleção de ativos", "Security selection"]},
    {"id": "portfolio_construction", "label": ["Construção de carteira", "Portfolio construction"]},
    {"id": "risk_management", "label": ["Gestão de risco", "Risk management"]},
    {"id": "trade_execution", "label": ["Execução de ordens", "Trade execution"]},
]
LEVELS = ("beginner", "intermediate", "advanced")
MAX_EXAMPLE_OUTPUT_BYTES = 256 * 1024  # all outputs of one shipped notebook, serialised

EXAMPLES_DIR = Path(__file__).resolve().parent / "pbq" / "examples"  # tests patch this

_lock = threading.RLock()


class Conflict(ValueError):
    """The operation cannot run now (a file in use, a name taken by a race…). app._run sends `payload` with 409."""

    status = 409

    def __init__(self, message: str):
        super().__init__(message)
        self.payload = {"error": message, "conflict": True}


# ------------------------------------------------------------------ folders (computed per call)

def root() -> Path:
    return Path(config.STATE_DIR) / "pbquant"


def work_dir() -> Path:
    return root() / "work"


def projects_dir() -> Path:
    return work_dir() / "projects"


def apps_dir() -> Path:
    return work_dir() / "apps"


def meta_dir() -> Path:
    return root() / "meta"


def _snapshots_root() -> Path:
    return meta_dir() / "snapshots"


def _trash_dir() -> Path:
    return meta_dir() / "trash"


def outbox_dir() -> Path:
    return meta_dir() / "outbox"


def _tmp_dir() -> Path:
    return meta_dir() / "tmp"


def _ensure(p: Path) -> Path:
    p.mkdir(parents=True, exist_ok=True)
    if _is_link(p):
        raise RuntimeError(f"{p} is a link; PBQuant refuses to follow it")
    return p


# ------------------------------------------------------------------ small helpers

def _now() -> int:
    return int(time.time())


def _utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _is_link(p) -> bool:
    """A symlink, a junction or any other reparse point (never followed, copied or archived)."""
    try:
        st = os.lstat(p)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    return bool(getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def _inside(base: Path, p: Path) -> bool:
    try:
        rb, rp = base.resolve(), p.resolve()
    except OSError:
        return False
    return rp != rb and rp.is_relative_to(rb)


def _segment_ok(seg: str) -> bool:
    if not seg or seg in (".", "..") or len(seg) > 255:
        return False
    if any(c in BAD_CHARS for c in seg) or seg[-1] in ". ":
        return False
    return seg.split(".")[0].rstrip(" ").upper() not in RESERVED


def check_id(pid) -> str:
    """A project id by the contract's rule; ValueError otherwise."""
    if not isinstance(pid, str) or not ID_RE.match(pid) or pid[-1] in ". " or not _segment_ok(pid):
        raise ValueError(f"nome de projeto inválido / invalid project name: {pid!r} (letras, números, espaço, "
                         "_ . ( ) -; até 80; sem ponto ou espaço no fim; não um nome reservado do Windows / letters, "
                         "digits, space, _ . ( ) -; up to 80; no trailing dot or space; not a reserved Windows name)")
    return pid


def _check_rel(rel) -> list[str]:
    """Segments of a relative POSIX path that stays inside its folder; ValueError otherwise."""
    if not isinstance(rel, str) or not rel or len(rel) > MAX_REL_PATH or rel.startswith("/"):
        raise ValueError(f"caminho inválido / invalid path: {rel!r}")
    parts = rel.split("/")
    if len(parts) > MAX_PATH_DEPTH or not all(_segment_ok(s) for s in parts):
        raise ValueError(f"caminho inválido / invalid path: {rel!r}")
    return parts


def _write_json(path: Path, data) -> None:
    """Atomic: temp file in the same folder, fsync, os.replace."""
    _ensure(path.parent)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        _replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def _replace(src: Path, dst: Path) -> None:
    for attempt in range(5):  # antivirus / indexer may hold the target for a moment on Windows
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.05)


def _read_json(path: Path):
    """(data, ok): ok is False when the file exists but cannot be parsed (then it is kept aside, never deleted)."""
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, True
    except OSError:
        return None, False
    try:
        return json.loads(raw), True
    except ValueError:
        try:
            os.replace(path, path.with_name(f"{path.name}.corrupt-{_utc()}-{secrets.token_hex(2)}"))
        except OSError:
            pass
        return None, False


def _in_use(e: OSError, what: str) -> Conflict:
    return Conflict(f"{what}: um arquivo está em uso (feche-o no Jupyter e tente de novo) / a file is in use "
                    f"(close it in Jupyter and try again) [{type(e).__name__}: {e.strerror or e}]")


def _rename(src: Path, dst: Path, what: str) -> None:
    """os.rename that never overwrites and reports a held file as 409."""
    if dst.exists() and not (src.name.casefold() == dst.name.casefold() and src.parent == dst.parent):
        raise Conflict(f"{what}: o destino já existe / target already exists: {dst.name}")
    try:
        os.rename(src, dst)
    except PermissionError as e:
        raise _in_use(e, what) from None
    except FileExistsError:
        raise Conflict(f"{what}: o destino já existe / target already exists: {dst.name}") from None
    except OSError as e:
        if getattr(e, "winerror", None) in (5, 32, 33):  # access denied, sharing / lock violation
            raise _in_use(e, what) from None
        raise


def _new_tmp() -> Path:
    p = _ensure(_tmp_dir()) / f"t-{secrets.token_hex(6)}"
    p.mkdir()
    return p


def _rmtree_own(p: Path) -> None:
    """Remove a folder this module built itself in meta/tmp (never a user's folder)."""
    if p.exists() and _inside(_tmp_dir(), p):
        shutil.rmtree(p, ignore_errors=True)


def _trash_target(stem: str) -> Path:
    base = _ensure(_trash_dir())
    name = f"{stem}-{_utc()}"
    target, n = base / name, 2
    while target.exists():
        target, n = base / f"{name}-{n}", n + 1
    return target


# ------------------------------------------------------------------ walking and copying (links never followed)

def _entries(base: Path, rel: str = ""):
    """(kind, path, rel) for every directory ("d") and regular file ("f") under base, sorted, skipping SKIP_DIRS,
    links and anything that is neither."""
    try:
        items = sorted(os.scandir(base / rel if rel else base), key=lambda e: e.name)
    except OSError:
        return
    for e in items:
        if _is_link(e.path):
            continue
        r = f"{rel}/{e.name}" if rel else e.name
        try:
            if e.is_dir(follow_symlinks=False):
                if e.name in SKIP_DIRS:
                    continue
                yield "d", Path(e.path), r
                yield from _entries(base, r)
            elif e.is_file(follow_symlinks=False):
                yield "f", Path(e.path), r
        except OSError:
            continue


def _copy_tree(src: Path, dst: Path, skip: frozenset = frozenset()) -> None:
    """Copy src's contents into the existing empty folder dst (same skip rules as everywhere)."""
    for kind, p, rel in _entries(src):
        if rel in skip or rel.split("/")[0] in skip:
            continue
        target = dst.joinpath(*rel.split("/"))
        if kind == "d":
            target.mkdir(exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copy2(p, target, follow_symlinks=False)
            except PermissionError as e:
                raise _in_use(e, f"copiar / copy {rel}") from None


def _stats(folder: Path) -> tuple[int, int, int]:
    nbytes = nfiles = 0
    newest = 0.0
    for kind, p, _ in _entries(folder):
        if kind != "f":
            continue
        try:
            st = os.stat(p)
        except OSError:
            continue
        nbytes += st.st_size
        nfiles += 1
        newest = max(newest, st.st_mtime)
    if not newest:
        try:
            newest = folder.stat().st_mtime
        except OSError:
            newest = 0
    return nbytes, nfiles, int(newest)


def _notebooks(folder: Path) -> list[str]:
    """Relative paths of the notebooks, top level first, then by name."""
    nbs = [rel for kind, _, rel in _entries(folder) if kind == "f" and rel.lower().endswith(".ipynb")]
    return sorted(nbs, key=lambda r: (r.count("/"), r.casefold()))


def _zip_folder(folder: Path, dest: Path, manifest: dict | None = None) -> int:
    """Zip folder into dest atomically (temp file + os.replace); returns the archive size."""
    _ensure(dest.parent)
    tmp = dest.with_name(f".{dest.name}.{secrets.token_hex(4)}.tmp")
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
            if manifest is not None:
                zf.writestr(MANIFEST_NAME, json.dumps(manifest, ensure_ascii=False, indent=1))
            for kind, p, rel in _entries(folder):
                if kind == "d":
                    zf.writestr(zipfile.ZipInfo(rel + "/"), b"")
                else:
                    try:
                        zf.write(p, rel)
                    except PermissionError as e:
                        raise _in_use(e, f"ler / read {rel}") from None
        _replace(tmp, dest)
    finally:
        if tmp.exists():
            tmp.unlink()
    return dest.stat().st_size


# ------------------------------------------------------------------ untrusted archives

def check_archive(zf: zipfile.ZipFile, skip_top: frozenset = frozenset()) -> list[tuple[zipfile.ZipInfo, str, bool]]:
    """Every entry to extract as (info, rel, is_dir), after checking the whole archive; ValueError on anything
    suspicious: absolute or drive paths, backslashes, '..', reserved names, links or other non-regular entries,
    encrypted entries, duplicates (case-insensitive), a file that is also a folder, too many entries or bytes."""
    infos = zf.infolist()
    if len(infos) > MAX_IMPORT_ENTRIES:
        raise ValueError(f"arquivo com entradas demais / archive has too many entries (> {MAX_IMPORT_ENTRIES})")
    out, seen, files, dirs = [], set(), set(), set()
    total = 0
    for i in infos:
        name = i.filename
        if i.flag_bits & 0x1:
            raise ValueError(f"entrada criptografada / encrypted entry: {name!r}")
        mode = (i.external_attr >> 16) & 0xFFFF
        ftype = stat.S_IFMT(mode)
        is_dir = name.endswith("/")
        if ftype and ftype not in (stat.S_IFREG, stat.S_IFDIR):
            raise ValueError(f"entrada que não é arquivo nem pasta (link?) / entry is not a file or folder: {name!r}")
        if ftype == stat.S_IFDIR and not is_dir:
            raise ValueError(f"entrada inconsistente / inconsistent entry: {name!r}")
        rel = name[:-1] if is_dir else name
        parts = _check_rel(rel)
        if any(p in SKIP_DIRS for p in parts) or (not is_dir and rel in skip_top):
            continue
        key = rel.casefold()
        if key in seen:
            raise ValueError(f"entrada duplicada / duplicate entry: {name!r}")
        seen.add(key)
        for k in range(1, len(parts)):
            dirs.add("/".join(parts[:k]).casefold())
        (dirs if is_dir else files).add(key)
        if not is_dir:
            total += i.file_size
            if total > MAX_IMPORT_BYTES:
                raise ValueError(f"arquivo grande demais descompactado / archive too large uncompressed "
                                 f"(> {MAX_IMPORT_BYTES // (1024 * 1024)} MB)")
            if i.file_size > RATIO_MIN_BYTES and i.file_size > MAX_IMPORT_RATIO * max(i.compress_size, 1):
                raise ValueError(f"taxa de compressão suspeita / suspicious compression ratio: {name!r}")
        out.append((i, rel, is_dir))
    clash = files & dirs
    if clash:
        raise ValueError(f"entrada que é arquivo e pasta / entry is both a file and a folder: {sorted(clash)[0]!r}")
    return out


def _extract(zf: zipfile.ZipFile, entries, dest: Path) -> None:
    """Extract checked entries into the empty folder dest; sizes are enforced while writing."""
    total = 0
    for info, rel, is_dir in entries:
        target = dest.joinpath(*rel.split("/"))
        if not _inside(dest, target):
            raise ValueError(f"caminho fora da pasta / path escapes the folder: {rel!r}")
        if is_dir:
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        left = info.file_size
        with zf.open(info) as src, open(target, "xb") as out:
            while True:
                chunk = src.read(1024 * 1024)
                if not chunk:
                    break
                left -= len(chunk)
                total += len(chunk)
                if left < 0 or total > MAX_IMPORT_BYTES:
                    raise ValueError(f"tamanho declarado incorreto / entry larger than declared: {rel!r}")
                out.write(chunk)


# ------------------------------------------------------------------ meta

def _norm_entry(e, folder: Path | None = None) -> dict:
    e = e if isinstance(e, dict) else {}
    created = e.get("created")
    if not isinstance(created, (int, float)) or isinstance(created, bool):
        try:
            created = folder.stat().st_ctime if folder else _now()
        except OSError:
            created = _now()
    origin = e.get("origin")
    origin = {"example": origin["example"]} if isinstance(origin, dict) and isinstance(origin.get("example"), str) else None
    pub = e.get("published")
    pub = ({"app_id": pub["app_id"], "at": int(pub.get("at") or 0)}
           if isinstance(pub, dict) and isinstance(pub.get("app_id"), str) and APP_ID_RE.match(pub["app_id"]) else None)
    main = e.get("main") if isinstance(e.get("main"), str) else None
    return {"created": int(created), "origin": origin, "published": pub, "received": e.get("received") is True,
            "main": main}


def _folder_ids() -> list[str]:
    base = projects_dir()
    try:
        items = list(os.scandir(base))
    except OSError:
        return []
    out = []
    for e in items:
        if _is_link(e.path) or not e.is_dir(follow_symlinks=False):
            continue
        try:
            out.append(check_id(e.name))
        except ValueError:
            continue  # a folder Jupyter's user made by hand with an invalid name: not a project
    return sorted(out, key=str.casefold)


def _load_meta() -> dict:
    """projects.json reconciled with the folders: a folder without an entry gets one, an entry without a folder is
    dropped, a missing or corrupt file is rebuilt (published from apps.json). Written back when it changed."""
    path = meta_dir() / "projects.json"
    data, ok = _read_json(path)
    if not isinstance(data, dict):
        if data is not None:  # valid JSON of the wrong shape: rebuild
            ok = False
        data = {}
    ids = _folder_ids()
    apps_by_project = {a["project"]: a for a in _load_apps() if a.get("project")}
    meta, changed = {}, not ok
    for pid in ids:
        folder = projects_dir() / pid
        if pid in data:
            entry = _norm_entry(data[pid], folder)
            changed |= entry != data[pid]
        else:
            entry = _norm_entry({}, folder)
            a = apps_by_project.get(pid)
            if a:
                entry["published"] = {"app_id": a["id"], "at": int(a.get("published_at") or 0)}
            changed = True
        meta[pid] = entry
    changed |= set(data) != set(meta)
    if changed and (path.exists() or meta):
        _write_json(path, meta)
    return meta


def _save_meta(meta: dict) -> None:
    _write_json(meta_dir() / "projects.json", meta)


def _norm_app(a) -> dict | None:
    if not isinstance(a, dict) or not isinstance(a.get("id"), str) or not APP_ID_RE.match(a["id"]):
        return None
    s = lambda k: a.get(k) if isinstance(a.get(k), str) else None  # noqa: E731
    return {"id": a["id"], "title": s("title") or a["id"], "description": s("description") or "",
            "project": s("project"), "notebook": s("notebook"), "published_at": int(a.get("published_at") or 0)}


def _load_apps() -> list[dict]:
    """apps.json reconciled with work/apps: entries without a folder dropped, folders without an entry listed."""
    data, _ = _read_json(meta_dir() / "apps.json")
    apps = [x for x in map(_norm_app, data if isinstance(data, list) else []) if x]
    base = apps_dir()
    present = set()
    try:
        for e in os.scandir(base):
            if APP_ID_RE.match(e.name) and not _is_link(e.path) and e.is_dir(follow_symlinks=False):
                present.add(e.name)
    except OSError:
        pass
    out, seen = [], set()
    for a in apps:
        if a["id"] in present and a["id"] not in seen:
            out.append(a)
            seen.add(a["id"])
    for aid in sorted(present - seen):
        nbs = _notebooks(base / aid)
        out.append({"id": aid, "title": aid, "description": "", "project": None,
                    "notebook": nbs[0] if nbs else None, "published_at": int((base / aid).stat().st_mtime)})
    return out


def _save_apps(apps: list[dict]) -> None:
    _write_json(meta_dir() / "apps.json", apps)


def _snap_dir(pid: str) -> Path:
    return _snapshots_root() / pid


def _load_snapshots(pid: str) -> list[dict]:
    d = _snap_dir(pid)
    data, _ = _read_json(d / "index.json")
    by_id = {}
    for s in data if isinstance(data, list) else []:
        if isinstance(s, dict) and isinstance(s.get("id"), str) and SNAPSHOT_ID_RE.match(s["id"]):
            by_id[s["id"]] = {"id": s["id"], "label": s.get("label") if isinstance(s.get("label"), str) else "",
                              "at": int(s.get("at") or 0), "bytes": int(s.get("bytes") or 0)}
    try:
        files = {p.stem: p for p in d.glob("*.zip") if SNAPSHOT_ID_RE.match(p.stem)}
    except OSError:
        files = {}
    # index order is creation order (two snapshots in one second have random suffixes); zips missing from the
    # index (index lost or corrupt) are added by file time
    out = [s for sid, s in by_id.items() if sid in files]
    extra = []
    for sid, p in files.items():
        if sid not in by_id:
            st = p.stat()
            extra.append({"id": sid, "label": "", "at": int(st.st_mtime), "bytes": st.st_size, "_t": st.st_mtime_ns})
    for s in sorted(extra, key=lambda s: (s.pop("_t"), s["id"])):
        out.append(s)
    return out


# ------------------------------------------------------------------ project lookup

def _taken(name: str, ignore: str | None = None) -> bool:
    key = name.casefold()
    try:
        names = os.listdir(projects_dir())
    except OSError:
        return False
    return any(n.casefold() == key and n != ignore for n in names)


def _project_path(pid) -> Path:
    """The folder of an existing project, by its exact id; LookupError when there is none."""
    check_id(pid)
    base = projects_dir()
    try:
        names = os.listdir(base)
    except OSError:
        names = []
    if pid not in names:
        raise LookupError(f"projeto não encontrado / project not found: {pid}")
    p = base / pid
    if _is_link(p) or not p.is_dir() or not _inside(base, p):
        raise LookupError(f"projeto não encontrado / project not found: {pid}")
    return p


def _unique_name(base: str) -> str:
    base = base[:ID_MAX].rstrip(" .")
    if not _taken(base):
        return check_id(base)
    for n in range(2, 1000):
        sfx = f" ({n})"
        cand = base[:ID_MAX - len(sfx)].rstrip(" .") + sfx
        if not _taken(cand):
            return check_id(cand)
    raise Conflict(f"nomes esgotados / no free name for {base!r}")


def _main_of(folder: Path, recorded) -> str | None:
    if isinstance(recorded, str):
        try:
            parts = _check_rel(recorded)
            p = folder.joinpath(*parts)
            if p.is_file() and not _is_link(p) and _inside(folder, p):
                return recorded
        except ValueError:
            pass
    nbs = _notebooks(folder)
    return nbs[0] if nbs else None


def _project_obj(pid: str, entry: dict) -> dict:
    folder = projects_dir() / pid
    nbytes, nfiles, modified = _stats(folder)
    return {"id": pid, "name": pid, "bytes": nbytes, "files": nfiles, "modified": modified,
            "created": entry["created"], "main": _main_of(folder, entry.get("main")), "origin": entry["origin"],
            "published": entry["published"], "snapshots": len(_load_snapshots(pid)), "received": entry["received"]}


def _project(pid: str) -> dict:
    meta = _load_meta()
    if pid not in meta:
        raise LookupError(f"projeto não encontrado / project not found: {pid}")
    return _project_obj(pid, meta[pid])


def _body(b) -> dict:
    if not isinstance(b, dict):
        raise ValueError("corpo JSON deve ser um objeto / JSON body must be an object")
    return b


def _confirmed(b: dict) -> None:
    if b.get("confirm") is not True:
        raise ValueError("confirmação necessária / confirmation required: send confirm: true")


def empty_notebook() -> dict:
    return {"cells": [{"cell_type": "code", "execution_count": None, "id": secrets.token_hex(4), "metadata": {},
                       "outputs": [], "source": []}],
            "metadata": {"kernelspec": dict(KERNELSPEC),
                         "language_info": {"name": "python", "file_extension": ".py", "mimetype": "text/x-python"}},
            "nbformat": 4, "nbformat_minor": 5}


def _install(tmp: Path, pid: str, entry: dict, meta: dict) -> dict:
    """Rename a folder built in meta/tmp into projects/<pid> and record its meta entry."""
    if _taken(pid):
        raise Conflict(f"já existe um projeto com esse nome / a project with that name already exists: {pid}")
    _rename(tmp, _ensure(projects_dir()) / pid, "criar projeto / create project")
    meta[pid] = entry
    _save_meta(meta)
    return _project_obj(pid, entry)


# ------------------------------------------------------------------ projects

def list_projects() -> dict:
    with _lock:
        meta = _load_meta()
        return {"dir": str(projects_dir()), "projects": [_project_obj(pid, e) for pid, e in meta.items()]}


def new_project(name, example=None) -> dict:
    with _lock:
        check_id(name)
        if _taken(name):
            raise Conflict(f"já existe um projeto com esse nome / a project with that name already exists: {name}")
        if example is not None:
            return _from_example(example, name)
        meta = _load_meta()
        tmp = _new_tmp()
        try:
            nb = f"{name}.ipynb"
            (tmp / nb).write_text(json.dumps(empty_notebook(), indent=1), encoding="utf-8")
            entry = _norm_entry({"created": _now(), "main": nb})
            return {"project": _install(tmp, name, entry, meta)}
        finally:
            _rmtree_own(tmp)


def rename_project(pid, name) -> dict:
    with _lock:
        src = _project_path(pid)
        check_id(name)
        if name == pid:
            return _project(pid)
        if _taken(name, ignore=pid):
            raise Conflict(f"já existe um projeto com esse nome / a project with that name already exists: {name}")
        meta = _load_meta()
        _rename(src, projects_dir() / name, "renomear / rename")
        sold, snew = _snap_dir(pid), _snap_dir(name)
        try:
            if sold.exists():
                if snew.exists() and snew.name.casefold() != sold.name.casefold():  # left over by an old project with the new name: keep it, out of the way
                    _rename(snew, _trash_target(f"{name}.snapshots"), "snapshots")
                _rename(sold, snew, "snapshots")
        except Exception:
            _rename(projects_dir() / name, src, "desfazer / undo rename")
            raise
        meta[name] = meta.pop(pid, None) or _norm_entry({})
        _save_meta(meta)
        apps = _load_apps()
        if any(a["project"] == pid for a in apps):
            for a in apps:
                if a["project"] == pid:
                    a["project"] = name
            _save_apps(apps)
        return _project_obj(name, meta[name])


def duplicate_project(pid, name=None) -> dict:
    with _lock:
        src = _project_path(pid)
        if name is None:
            name = _unique_name(pid)  # pid itself is taken: "<id> (2)", "(3)"...
        check_id(name)
        if _taken(name):
            raise Conflict(f"já existe um projeto com esse nome / a project with that name already exists: {name}")
        meta = _load_meta()
        old = meta.get(pid) or _norm_entry({})
        tmp = _new_tmp()
        try:
            _copy_tree(src, tmp)
            entry = _norm_entry({"created": _now(), "origin": old["origin"], "main": old["main"]})
            return _install(tmp, name, entry, meta)
        finally:
            _rmtree_own(tmp)


def delete_project(pid, confirm=False) -> dict:
    with _lock:
        if confirm is not True:
            raise ValueError("confirmação necessária / confirmation required: send confirm: true")
        src = _project_path(pid)
        meta = _load_meta()
        target = _trash_target(pid)
        _rename(src, target, "apagar / delete")
        sd = _snap_dir(pid)
        if sd.exists():
            try:
                _rename(sd, target.with_name(target.name + ".snapshots"), "snapshots")
            except Exception:
                _rename(target, src, "desfazer / undo delete")
                raise
        meta.pop(pid, None)
        _save_meta(meta)
        return {"deleted": pid, "trash": str(target)}


def snapshots(pid) -> dict:
    with _lock:
        _project_path(pid)
        return {"snapshots": _load_snapshots(pid)}


def _take_snapshot(pid: str, label: str = "") -> dict:
    src = _project_path(pid)
    d = _ensure(_snap_dir(pid))
    sid = f"{_utc()}-{secrets.token_hex(3)}"
    while (d / f"{sid}.zip").exists():
        sid = f"{_utc()}-{secrets.token_hex(3)}"
    nbytes = _zip_folder(src, d / f"{sid}.zip")
    snap = {"id": sid, "label": label, "at": _now(), "bytes": nbytes}
    index = [s for s in _load_snapshots(pid) if s["id"] != sid] + [snap]
    _write_json(d / "index.json", index)
    return snap


def snapshot(pid, label=None) -> dict:
    if label is not None and not isinstance(label, str):
        raise ValueError("label deve ser texto / label must be a string")
    with _lock:
        return {"snapshot": _take_snapshot(pid, (label or "")[:200])}


def revert(pid, snapshot_id, confirm=False) -> dict:
    with _lock:
        if confirm is not True:
            raise ValueError("confirmação necessária / confirmation required: send confirm: true")
        src = _project_path(pid)
        if not isinstance(snapshot_id, str) or not SNAPSHOT_ID_RE.match(snapshot_id):
            raise ValueError(f"snapshot inválido / invalid snapshot id: {snapshot_id!r}")
        zpath = _snap_dir(pid) / f"{snapshot_id}.zip"
        if not zpath.is_file() or _is_link(zpath):
            raise LookupError(f"snapshot não encontrado / snapshot not found: {snapshot_id}")
        tmp = _new_tmp()
        try:
            with zipfile.ZipFile(zpath) as zf:  # checked like any archive: the file sits in a user-writable folder
                _extract(zf, check_archive(zf), tmp)
            saved = _take_snapshot(pid, f"antes de restaurar / before revert to {snapshot_id}")
            old = _trash_target(f"{pid}-reverted")
            _rename(src, old, "restaurar / revert")
            try:
                _rename(tmp, src, "restaurar / revert")
            except Exception:
                _rename(old, src, "desfazer / undo revert")
                raise
        except zipfile.BadZipFile as e:
            raise ValueError(f"snapshot corrompido / corrupt snapshot: {e}") from None
        finally:
            _rmtree_own(tmp)
        return {"project": _project(pid), "saved": saved}


def export_project(pid) -> dict:
    with _lock:
        src = _project_path(pid)
        entry = _load_meta().get(pid) or _norm_entry({})
        manifest = {"format": "pbquant-project", "version": 1, "id": pid, "main": _main_of(src, entry["main"]),
                    "origin": entry["origin"], "exported_at": _now()}
        dest = _ensure(outbox_dir()) / f"{pid}-{_utc()}{ARCHIVE_EXT}"
        n = 2
        while dest.exists():
            dest = outbox_dir() / f"{pid}-{_utc()}-{n}{ARCHIVE_EXT}"
            n += 1
        nbytes = _zip_folder(src, dest, manifest)
        return {"path": str(dest), "bytes": nbytes}


def import_project(path) -> dict:
    if not isinstance(path, str) or not path.strip():
        raise ValueError("path obrigatório / path required")
    p = Path(path).expanduser()
    if _is_link(p) or not p.is_file():
        raise LookupError(f"arquivo não encontrado / file not found: {path}")
    if p.stat().st_size > MAX_ARCHIVE_FILE_BYTES:
        raise ValueError("arquivo grande demais / archive too large")
    with _lock:
        tmp = _new_tmp()
        try:
            with open(p, "rb") as f:  # read only, wherever the user picked it
                try:
                    zf = zipfile.ZipFile(f)
                except zipfile.BadZipFile:
                    raise ValueError("não é um arquivo de projeto PBQuant (zip) / not a PBQuant project archive (zip)") from None
                with zf:
                    entries = check_archive(zf, skip_top=frozenset({MANIFEST_NAME}))
                    manifest = {}
                    if MANIFEST_NAME in zf.namelist():
                        info = zf.getinfo(MANIFEST_NAME)
                        if info.file_size <= 64 * 1024:
                            try:
                                manifest = json.loads(zf.read(info).decode("utf-8"))
                            except (ValueError, UnicodeDecodeError):
                                manifest = {}
                    manifest = manifest if isinstance(manifest, dict) else {}
                    _extract(zf, entries, tmp)
            base = manifest.get("id")
            try:
                check_id(base)
            except ValueError:
                base = _sanitize_name(p.stem.rsplit("-", 1)[0] if p.suffix == ARCHIVE_EXT else p.stem) or "Projeto importado"
            name = _unique_name(base)
            entry = _norm_entry({"created": _now(), "origin": manifest.get("origin"), "received": True,
                                 "main": _main_of(tmp, manifest.get("main"))})
            return {"project": _install(tmp, name, entry, _load_meta())}
        finally:
            _rmtree_own(tmp)


def accept_project(pid) -> dict:
    with _lock:
        _project_path(pid)
        meta = _load_meta()
        meta[pid]["received"] = False
        _save_meta(meta)
        return {"project": _project_obj(pid, meta[pid])}


def _sanitize_name(text: str) -> str:
    """ASCII-folded, disallowed characters replaced, fitted to the id rule (may be empty)."""
    t = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii")
    t = re.sub(r"[^A-Za-z0-9 _.()\-]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip().lstrip(" _.()-")
    return t[:ID_MAX].rstrip(" .")


# ------------------------------------------------------------------ examples

_cat_cache: dict = {}


def _pair(v) -> bool:
    return isinstance(v, list) and len(v) == 2 and all(isinstance(x, str) and x.strip() for x in v)


def _check_notebook(path: Path, where: str, errs: list) -> None:
    try:
        nb = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        errs.append(f"{where}: notebook ilegível / unreadable notebook ({e})")
        return
    if not isinstance(nb, dict) or nb.get("nbformat") != 4 or not isinstance(nb.get("cells"), list):
        errs.append(f"{where}: não é nbformat 4 / not nbformat 4")
        return
    ks = (nb.get("metadata") or {}).get("kernelspec") or {}
    if not isinstance(ks, dict) or ks.get("name") != KERNELSPEC["name"]:
        errs.append(f"{where}: kernelspec deve ser / must be {KERNELSPEC['name']!r}")
    outs = sum(len(json.dumps(c.get("outputs") or [])) for c in nb["cells"] if isinstance(c, dict))
    if outs > MAX_EXAMPLE_OUTPUT_BYTES:
        errs.append(f"{where}: saídas grandes demais / outputs too large ({outs} bytes)")


def validate_catalog(base: Path | None = None) -> list[dict]:
    """The examples of catalog.json, strictly checked; ValueError listing every problem."""
    base = Path(base or EXAMPLES_DIR)
    try:
        data = json.loads((base / "catalog.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ValueError(f"catalog.json ilegível / unreadable: {e}") from None
    if not isinstance(data, dict) or not isinstance(data.get("examples"), list):
        raise ValueError('catalog.json deve ser / must be {"examples": [...]}')
    errs, ids = [], set()
    keys = {"id", "title", "asset_class", "workflow", "summary", "description", "results", "features", "notebook",
            "preview", "level"}
    classes, flows = {a["id"] for a in ASSET_CLASSES}, {w["id"] for w in WORKFLOWS}
    for n, ex in enumerate(data["examples"]):
        where = f"examples[{n}]"
        if not isinstance(ex, dict):
            errs.append(f"{where}: não é objeto / not an object")
            continue
        if set(ex) != keys:
            errs.append(f"{where}: campos / fields {sorted(set(ex) ^ keys)}")
            continue
        eid = ex["id"]
        if not isinstance(eid, str) or not EXAMPLE_ID_RE.match(eid):
            errs.append(f"{where}: id inválido / invalid id {eid!r}")
            continue
        where = f"{eid}"
        if eid in ids:
            errs.append(f"{where}: id duplicado / duplicate id")
        ids.add(eid)
        for k in ("title", "summary", "description"):
            if not _pair(ex[k]):
                errs.append(f"{where}: {k} deve ser / must be [pt, en]")
        for k in ("results", "features"):
            if not isinstance(ex[k], list) or not all(_pair(x) for x in ex[k]):
                errs.append(f"{where}: {k} deve ser / must be [[pt, en], ...]")
        if ex["asset_class"] not in classes:
            errs.append(f"{where}: asset_class {ex['asset_class']!r}")
        if ex["workflow"] is not None and ex["workflow"] not in flows:
            errs.append(f"{where}: workflow {ex['workflow']!r}")
        if ex["level"] not in LEVELS:
            errs.append(f"{where}: level {ex['level']!r} (um de / one of {LEVELS})")
        folder = base / eid
        if not folder.is_dir() or _is_link(folder):
            errs.append(f"{where}: pasta ausente / folder missing")
            continue
        nb = ex["notebook"]
        if not isinstance(nb, str) or "/" in nb or not _segment_ok(nb) or not nb.endswith(".ipynb"):
            errs.append(f"{where}: notebook inválido / invalid notebook {nb!r}")
        elif not (folder / nb).is_file():
            errs.append(f"{where}: notebook ausente / missing {nb}")
        else:
            _check_notebook(folder / nb, f"{where}/{nb}", errs)
        pv = ex["preview"]
        if pv is not None:
            if not isinstance(pv, str) or "/" in pv or not _segment_ok(pv) or not pv.lower().endswith(".png"):
                errs.append(f"{where}: preview inválido / invalid preview {pv!r}")
            elif not (folder / pv).is_file():
                errs.append(f"{where}: preview ausente / missing {pv}")
            else:
                with open(folder / pv, "rb") as f:
                    if f.read(8) != b"\x89PNG\r\n\x1a\n":
                        errs.append(f"{where}: preview não é PNG / preview is not a PNG")
    if errs:
        raise ValueError("catálogo de exemplos inválido / invalid examples catalogue:\n  " + "\n  ".join(errs))
    return data["examples"]


def _catalog() -> list[dict]:
    """The validated catalogue, cached by the catalog file's mtime."""
    path = Path(EXAMPLES_DIR) / "catalog.json"
    try:
        key = (str(path), path.stat().st_mtime_ns)
    except OSError:
        return []
    if _cat_cache.get("key") != key:
        _cat_cache.update(key=key, examples=validate_catalog(path.parent))
    return _cat_cache["examples"]


def _example(eid) -> dict:
    if not isinstance(eid, str) or not EXAMPLE_ID_RE.match(eid):
        raise ValueError(f"exemplo inválido / invalid example id: {eid!r}")
    for ex in _catalog():
        if ex["id"] == eid:
            return ex
    raise LookupError(f"exemplo não encontrado / example not found: {eid}")


def list_examples() -> dict:
    return {"examples": _catalog(), "asset_classes": ASSET_CLASSES, "workflows": WORKFLOWS}


def example_preview(eid) -> Raw:
    ex = _example(eid)
    if not ex["preview"]:
        raise LookupError(f"exemplo sem imagem / example has no preview: {eid}")
    folder = Path(EXAMPLES_DIR) / ex["id"]
    p = folder / ex["preview"]
    if _is_link(p) or not _inside(folder, p) or not p.is_file():
        raise LookupError(f"imagem não encontrada / preview not found: {eid}")
    return Raw(p.read_bytes(), "image/png", {"Cache-Control": "max-age=3600"})


def _from_example(eid, name: str) -> dict:
    ex = _example(eid)
    folder = Path(EXAMPLES_DIR) / ex["id"]
    meta = _load_meta()
    tmp = _new_tmp()
    try:
        _copy_tree(folder, tmp, skip=frozenset({ex["preview"]}) if ex["preview"] else frozenset())
        entry = _norm_entry({"created": _now(), "origin": {"example": ex["id"]}, "main": ex["notebook"]})
        return {"project": _install(tmp, name, entry, meta)}
    finally:
        _rmtree_own(tmp)


def add_example(eid, lang=None) -> dict:
    lang = lang or "pt"
    if lang not in ("pt", "en"):
        raise ValueError("lang deve ser pt ou en / lang must be pt or en")
    with _lock:
        ex = _example(eid)
        title = _sanitize_name(ex["title"][0 if lang == "pt" else 1]) or ex["id"]
        name = _unique_name(f"{'Exemplo' if lang == 'pt' else 'Sample Notebook'} - {title}")
        return _from_example(eid, name)


# ------------------------------------------------------------------ apps

def _slug(text: str) -> str:
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    t = re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:50].strip("-")
    return t or "app"


def list_apps() -> dict:
    with _lock:
        return {"apps": _load_apps()}


def publish(project, notebook=None, title=None, description=None) -> dict:
    for k, v in (("title", title), ("description", description), ("notebook", notebook)):
        if v is not None and not isinstance(v, str):
            raise ValueError(f"{k} deve ser texto / must be a string")
    with _lock:
        src = _project_path(project)
        meta = _load_meta()
        entry = meta[project]
        nb = notebook or _main_of(src, entry.get("main"))
        if not nb:
            raise ValueError("o projeto não tem notebook / the project has no notebook")
        parts = _check_rel(nb)
        if not nb.lower().endswith(".ipynb") or not src.joinpath(*parts).is_file() or _is_link(src.joinpath(*parts)):
            raise LookupError(f"notebook não encontrado / notebook not found: {nb}")
        apps = _load_apps()
        mine = next((a for a in apps if a["project"] == project), None)
        app_id = (entry.get("published") or {}).get("app_id") or (mine or {}).get("id")
        if not app_id or any(a["id"] == app_id and a["project"] not in (project, None) for a in apps):
            base, app_id, n = _slug(project), None, 1
            taken = {a["id"] for a in apps if a["project"] != project}
            try:
                taken |= {e.name for e in os.scandir(apps_dir())} - {a["id"] for a in apps if a["project"] == project}
            except OSError:
                pass
            while app_id is None or app_id in taken:
                app_id = base if n == 1 else f"{base[:56]}-{n}"
                n += 1
        dest = _ensure(apps_dir()) / app_id
        tmp = _new_tmp()
        old = None
        try:
            _copy_tree(src, tmp)
            if dest.exists():
                if _is_link(dest):
                    raise Conflict(f"pasta do app é um link / app folder is a link: {app_id}")
                old = _tmp_dir() / f"old-{secrets.token_hex(6)}"
                _rename(dest, old, "republicar / republish")
            try:
                _rename(tmp, dest, "publicar / publish")
            except Exception:
                if old is not None:
                    _rename(old, dest, "desfazer / undo publish")
                    old = None
                raise
        finally:
            _rmtree_own(tmp)
            if old is not None:
                _rmtree_own(old)  # the previous frozen copy this module made; the project itself is untouched
        at = _now()
        prev = next((a for a in apps if a["id"] == app_id), None)
        app = {"id": app_id, "title": (title if title is not None else (prev or {}).get("title")) or project,
               "description": description if description is not None else (prev or {}).get("description") or "",
               "project": project, "notebook": nb, "published_at": at}
        apps = [a for a in apps if a["id"] != app_id and a["project"] != project]
        apps.append(app)
        _save_apps(apps)
        entry["published"] = {"app_id": app_id, "at": at}
        _save_meta(meta)
        return {"app": app}


def unpublish(app_id, confirm=False) -> dict:
    with _lock:
        if confirm is not True:
            raise ValueError("confirmação necessária / confirmation required: send confirm: true")
        if not isinstance(app_id, str) or not APP_ID_RE.match(app_id):
            raise ValueError(f"app inválido / invalid app id: {app_id!r}")
        apps = _load_apps()
        app = next((a for a in apps if a["id"] == app_id), None)
        dest = apps_dir() / app_id
        if app is None or _is_link(dest) or not dest.is_dir():
            raise LookupError(f"app não encontrado / app not found: {app_id}")
        _rename(dest, _trash_target(f"app-{app_id}"), "despublicar / unpublish")
        _save_apps([a for a in apps if a["id"] != app_id])
        meta = _load_meta()
        changed = False
        for e in meta.values():
            if (e.get("published") or {}).get("app_id") == app_id:
                e["published"] = None
                changed = True
        if changed:
            _save_meta(meta)
        return {"unpublished": app_id}


# ------------------------------------------------------------------ for the server module

def counts() -> dict:
    """{projects, apps, examples}: folder counts only (no meta rebuild), cheap enough for /api/pbq/status."""
    def dirs(base: Path, rx) -> int:
        try:
            return sum(1 for e in os.scandir(base)
                       if rx(e.name) and not _is_link(e.path) and e.is_dir(follow_symlinks=False))
        except OSError:
            return 0

    def valid_id(n: str) -> bool:
        try:
            check_id(n)
            return True
        except ValueError:
            return False

    try:
        examples = len(_catalog())
    except ValueError:
        examples = 0
    return {"projects": dirs(projects_dir(), valid_id), "apps": dirs(apps_dir(), APP_ID_RE.match),
            "examples": examples}


# ------------------------------------------------------------------ routes

def h_projects(q):
    return list_projects()


def h_snapshots(q):
    return snapshots(q.get("id"))


def h_examples(q):
    return list_examples()


def h_preview(q):
    return example_preview(q.get("id"))


def h_apps(q):
    return list_apps()


def h_new(b):
    b = _body(b)
    return new_project(b.get("name"), b.get("example"))


def h_rename(b):
    b = _body(b)
    return {"project": rename_project(b.get("id"), b.get("name"))}


def h_duplicate(b):
    b = _body(b)
    return {"project": duplicate_project(b.get("id"), b.get("name"))}


def h_delete(b):
    b = _body(b)
    return delete_project(b.get("id"), b.get("confirm"))


def h_snapshot(b):
    b = _body(b)
    return snapshot(b.get("id"), b.get("label"))


def h_revert(b):
    b = _body(b)
    return revert(b.get("id"), b.get("snapshot"), b.get("confirm"))


def h_export(b):
    b = _body(b)
    return export_project(b.get("id"))


def h_import(b):
    b = _body(b)
    return import_project(b.get("path"))


def h_accept(b):
    b = _body(b)
    return accept_project(b.get("id"))


def h_example_add(b):
    b = _body(b)
    return add_example(b.get("id"), b.get("lang"))


def h_publish(b):
    b = _body(b)
    return publish(b.get("project"), b.get("notebook"), b.get("title"), b.get("description"))


def h_unpublish(b):
    b = _body(b)
    return unpublish(b.get("id"), b.get("confirm"))


ROUTES_GET = [
    (r"^/api/pbq/projects$", h_projects),
    (r"^/api/pbq/projects/snapshots$", h_snapshots),
    (r"^/api/pbq/examples$", h_examples),
    (r"^/api/pbq/examples/preview$", h_preview),
    (r"^/api/pbq/apps$", h_apps),
]

ROUTES_POST = [
    (r"^/api/pbq/projects/new$", h_new),
    (r"^/api/pbq/projects/rename$", h_rename),
    (r"^/api/pbq/projects/duplicate$", h_duplicate),
    (r"^/api/pbq/projects/delete$", h_delete),
    (r"^/api/pbq/projects/snapshot$", h_snapshot),
    (r"^/api/pbq/projects/revert$", h_revert),
    (r"^/api/pbq/projects/export$", h_export),
    (r"^/api/pbq/projects/import$", h_import),
    (r"^/api/pbq/projects/accept$", h_accept),
    (r"^/api/pbq/examples/add$", h_example_add),
    (r"^/api/pbq/apps/publish$", h_publish),
    (r"^/api/pbq/apps/unpublish$", h_unpublish),
]
