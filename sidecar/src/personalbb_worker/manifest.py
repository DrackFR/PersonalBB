"""Reproducible manifests (C12, audit finding A08): which build ran, and what a calculation needs to be recomputed.
Guide: docs/manifests.md.

Build id (`build_info()` / `build_id()`, never None):
  1. git — a source checkout, also a worktree whose `.git` is a FILE ("gitdir: …", refs read from its `commondir`):
     the commit from HEAD (loose ref, then packed-refs), and `dirty` from
     `git --no-optional-locks status --porcelain -- <SHIPPED_PATHS>` (untracked files inside the shipped paths count:
     they change what runs; noise elsewhere in the tree does not). No git on the PATH → dirty is null.
  2. stamp — the installed app: scripts/package.ps1 writes BUILD.json into the bundled personalbb_worker folder
     ({"schema": "personalbb.build/1", "commit", "dirty", "version", "built_at"}). A stamp found in a checkout
     without .git is used but reported as possibly stale (`stamp_in_checkout`).
  3. "unknown", with `reason`.
  The id reads `<commit[:12]>`, then `-dirty` (changes) or `-unknown` (dirty state unknown). `code_sha256` is the
  SHA-256 of the worker's own .py files (relative path + content, CRLF read as LF), its native extension
  (_pbbnative*.pyd/.so) and the Python version. `warm()` computes both in a background thread; `build_id_nowait()`
  never blocks ("pending" until warm) — /api/health uses it.

Execution manifest (`execution(...)`), schema "personalbb.manifest/1" — see docs/manifests.md for the exact rules:
  - `fingerprint` = SHA-256 of canonical {schema, flow, contract, engine, params, seed, inputs}: what is needed to
    recompute. Build id and computed_at are provenance, left out. `params.clock` is the day the calculation was run
    for, present on every flow whose answer depends on today.
  - `result_sha256` = SHA-256 of the answer without RESULT_EXCLUDED keys (at any depth).
  - `complete` = false with `not_fingerprinted` [...] when something the flow reads is deliberately not hashed.
  - The fingerprint of an exported DOCUMENT is something else: the SHA-256 of its bytes (snapshots.py `sha256`).
  `verify(m)` recomputes the fingerprint from the manifest's own content.

Recipes: a handler that knows what it read (BTST, PERF, RISK, TR/TRA) puts a recipe under "manifest"
(`with_recipe(payload, lambda: recipe(...))`): resolved params, clock, inputs, not_fingerprinted. `attach()`
(app.Handler._run, after contracts.respond) turns a recipe and/or a contracted answer (FLOWS) into the manifest.
Nothing here writes: build info reads files (and runs `git status` in a checkout), flows read the payload, the
ledger revision is a SELECT — manifests work under C11's read-only mode. Stdlib only.
"""

import hashlib
import json
import math
import os
import platform
import re
import subprocess
import sys
import threading
import urllib.parse
from datetime import date
from pathlib import Path

from . import __version__
from .net import now_iso

SCHEMA = "personalbb.manifest/1"
RECIPE_SCHEMA = "personalbb.manifest-recipe/1"
BUILD_SCHEMA = "personalbb.build/1"
STAMP_NAME = "BUILD.json"
PKG_DIR = Path(__file__).resolve().parent
REPO_ROOT = PKG_DIR.parents[2]          # sidecar/src/personalbb_worker -> repo (only when that layout holds)
# What ships (installer / worker / UI): git status is scoped to these paths.
SHIPPED_PATHS = ("sidecar/src", "apps/desktop/src", "apps/desktop/src-tauri", "scripts")
NATIVE_GLOBS = ("_pbbnative*.pyd", "_pbbnative*.so")
# Volatile keys: when something was fetched / computed, not what it is. Left out of input and result hashes.
VOLATILE = frozenset({"ingested_at", "computed_at", "built_at", "fetched_at", "manifest", "contract_violation",
                      "seconds", "data_seconds"})
# The result hash also leaves out what depends on the age of the data or the fetch state (stale flags, the whole
# metadata block: stale/asof/notes are recomputed from the inputs and today's date).
RESULT_EXCLUDED = VOLATILE | {"metadata", "stale", "stale_reason"}
FINGERPRINT_KEYS = ("schema", "flow", "contract", "engine", "params", "seed", "inputs")

_lock = threading.Lock()
_cache: dict = {}
_warm = {"started": False}


# ------------------------------------------------------------------ hashing

def canonical(obj) -> bytes:
    """Canonical JSON bytes (sorted keys, no spaces, UTF-8; non-finite floats become null, dates become text)."""
    try:
        text = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False, default=str)
    except ValueError:  # NaN / ±Inf somewhere: null, as every JSON answer does (contracts.dumps)
        text = json.dumps(_finite(obj), sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False,
                          default=str)
    return text.encode("utf-8")


def digest(obj) -> str:
    return hashlib.sha256(canonical(obj)).hexdigest()


def _finite(v):
    if isinstance(v, float):
        return v if math.isfinite(v) else None
    if isinstance(v, dict):
        return {str(k): _finite(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_finite(x) for x in v]
    return v


def strip_volatile(v, keys=VOLATILE):
    """A copy without the volatile keys, at any depth."""
    if isinstance(v, dict):
        return {k: strip_volatile(x, keys) for k, x in v.items() if k not in keys}
    if isinstance(v, (list, tuple)):
        return [strip_volatile(x, keys) for x in v]
    return v


_memo = threading.local()  # for_response: digests of the payload's own arrays, so the result hash reuses them


def _data_digest(rows) -> str:
    memo = getattr(_memo, "d", None)
    if memo is not None and id(rows) in memo:
        return memo[id(rows)][1]
    d = digest(strip_volatile(rows))
    if memo is not None and isinstance(rows, (list, dict)):
        memo[id(rows)] = (rows, d)  # keep the object alive: its id must not be reused while the memo lives
    return d


def result_digest(payload) -> str:
    """SHA-256 of the answer without RESULT_EXCLUDED keys (any depth). Inside for_response, a top-level value that
    was already hashed as an input (the same object, e.g. prices `bars`, series `obs`) enters as {"sha256": <that
    input's sha256>} — same determinism, one pass less over 25 years of bars."""
    memo = getattr(_memo, "d", None)
    if memo and isinstance(payload, dict):
        payload = {k: ({"sha256": memo[id(v)][1]} if id(v) in memo and memo[id(v)][0] is v else v)
                   for k, v in payload.items()}
    return digest(strip_volatile(payload, RESULT_EXCLUDED))


def data_input(name: str, rows, date_key: str = "date", **extra) -> dict:
    """An input given as rows (a list of dicts with a date, or any JSON value): count, first/last date and SHA-256 of
    the rows without their volatile keys (a re-fetch of the same values keeps the hash)."""
    rows = rows if rows is not None else []
    out = {"name": name, "rows": len(rows) if isinstance(rows, (list, dict)) else None, "sha256": _data_digest(rows)}
    if isinstance(rows, list) and rows and isinstance(rows[0], dict) and date_key in rows[0]:
        ds = [str(r.get(date_key))[:10] for r in rows if isinstance(r, dict) and r.get(date_key)]
        if ds:
            out["first"], out["last"] = min(ds), max(ds)
    out.update({k: v for k, v in extra.items() if v is not None})
    return out


def series_input(name: str, dates, *columns, **extra) -> dict:
    """An input given as a date list and value columns of the same length (engine series, TR records)."""
    dates = [d.isoformat() if hasattr(d, "isoformat") else str(d) for d in (dates or [])]
    out = {"name": name, "rows": len(dates), "sha256": digest([dates, *[list(c) if c is not None else None
                                                                        for c in columns]])}
    if dates:
        out["first"], out["last"] = dates[0][:10], dates[-1][:10]
    out.update({k: v for k, v in extra.items() if v is not None})
    return out


def mapping_input(name: str, values: dict | None, **extra) -> dict:
    """An input given as {date: value} (closes, rates): sorted by date and hashed like series_input."""
    items = sorted((values or {}).items())
    return series_input(name, [k for k, _ in items], [v for _, v in items], **extra)


# ------------------------------------------------------------------ code and build

def _hash_tree(root: Path, include=None, exclude=()) -> str:
    h = hashlib.sha256()
    files = sorted(p for p in root.rglob("*.py") if "__pycache__" not in p.parts)
    for p in files:
        rel = p.relative_to(root).as_posix()
        if include is not None and not any(rel == i or rel.startswith(i.rstrip("/") + "/") for i in include):
            continue
        if any(rel == e or rel.startswith(e.rstrip("/") + "/") for e in exclude):
            continue
        try:
            data = p.read_bytes().replace(b"\r\n", b"\n")
        except OSError:
            continue
        h.update(rel.encode("utf-8") + b"\0" + hashlib.sha256(data).digest())
    return h.hexdigest()


def python_tag() -> str:
    return f"{platform.python_implementation()}-{platform.python_version()}"


def _native_digest(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted({q for g in NATIVE_GLOBS for q in root.glob(g)}):
        if ".old-" in p.name:  # left behind while a worker held the previous build (package.ps1 removes them)
            continue
        try:
            h.update(p.name.encode("utf-8") + b"\0" + hashlib.sha256(p.read_bytes()).digest())
        except OSError:
            continue
    return h.hexdigest()


def code_sha256(include=None, exclude=()) -> str:
    """SHA-256 of the worker package's .py files (all of them, or the `include` prefixes), the native extension and
    the Python version — once per process."""
    key = ("code", tuple(include) if include else None, tuple(exclude))
    with _lock:
        if key not in _cache:
            parts = (_hash_tree(PKG_DIR, include, exclude), _native_digest(PKG_DIR), python_tag())
            _cache[key] = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()
        return _cache[key]


def _read(p: Path) -> str:
    return p.read_text("utf-8").strip()


def git_dir(root: Path) -> Path | None:
    """The git directory of a checkout: `.git` itself, or what a `.git` FILE points to (a worktree / submodule)."""
    g = root / ".git"
    if g.is_dir():
        return g
    if g.is_file():
        text = _read(g)
        if text.startswith("gitdir:"):
            p = Path(text[7:].strip())
            p = p if p.is_absolute() else (root / p)
            return p.resolve() if p.is_dir() else None
    return None


def _common_dir(gd: Path) -> Path:
    f = gd / "commondir"
    if f.is_file():
        p = Path(_read(f))
        p = p if p.is_absolute() else (gd / p)
        return p.resolve()
    return gd


def _resolve_ref(gd: Path, ref: str) -> str | None:
    common = _common_dir(gd)
    for _ in range(5):  # a symbolic ref may point to another
        val = None
        for base in dict.fromkeys((gd, common)):
            p = base / ref
            if p.is_file():
                val = _read(p)
                break
        if val is None:
            packed = common / "packed-refs"
            if packed.is_file():
                val = next((ln.split()[0] for ln in packed.read_text("utf-8").splitlines()
                            if ln and ln[0] not in "#^" and ln.endswith(" " + ref)), None)
        if val and val.startswith("ref: "):
            ref = val[5:].strip()
            continue
        return val
    return None


def git_head(root: Path) -> dict | None:
    """{commit, ref, worktree} of a checkout, None when `root` has no .git."""
    gd = git_dir(root)
    if gd is None:
        return None
    head = _read(gd / "HEAD")
    ref = head[5:].strip() if head.startswith("ref: ") else None
    sha = _resolve_ref(gd, ref) if ref else head
    return {"commit": sha if sha and re.fullmatch(r"[0-9a-f]{40}", sha) else None, "ref": ref,
            "worktree": (root / ".git").is_file()}


_PATH_START = r"(?:[A-Za-z]:[\\/]|\\\\|/(?:home|Users|root|mnt|tmp|var)/)"
_PATH_RX = re.compile(_PATH_START + r"""[^\s'"<>|]*""")
# A quoted path (Python's OSError text: [Errno 2] …: 'C:\\Program Files\\x'): spaces included, up to the closing quote.
_QUOTED_PATH_RX = re.compile(r"""(['"])""" + _PATH_START + r"""[^'"\r\n]*\1""")
_USER_MARK = "\x00"  # stands for the user name while paths are replaced: no space, so a path runs on through it


def _user_names() -> list[str]:
    names = {os.environ.get("USERNAME"), os.environ.get("USER"), Path.home().name}
    return sorted((n for n in names if n and len(n.strip()) > 2), key=len, reverse=True)


def redact(text: str | None) -> str | None:
    """A message without local paths or the user name (dirty_reason, reason, error texts that go into manifests,
    snapshots and the model's tool results). The user name goes first — "C:/Users/John Smith/…" would otherwise stop
    the path pattern at the space — then quoted paths (spaces and all), then the other paths."""
    if text is None:
        return None
    s = str(text).replace(_USER_MARK, "")
    for user in _user_names():
        s = re.sub(r"(?<![A-Za-z0-9])" + re.escape(user) + r"(?![A-Za-z0-9])", _USER_MARK, s, flags=re.IGNORECASE)
    s = _QUOTED_PATH_RX.sub(lambda m: f"{m.group(1)}<caminho/path>{m.group(1)}", s)
    s = _PATH_RX.sub("<caminho/path>", s)
    return s.replace(_USER_MARK, "<usuário/user>")


def git_status(root: Path, paths=SHIPPED_PATHS) -> tuple[bool | None, str | None, int | None]:
    """(dirty, reason when unknown, number of changed paths) from `git --no-optional-locks status --porcelain`
    scoped to the shipped paths (untracked files there included). Reads only: no index refresh is written."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    kw = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {}
    try:
        r = subprocess.run(["git", "--no-optional-locks", "-C", str(root), "status", "--porcelain", "--", *paths],
                           capture_output=True, timeout=10, env=env, stdin=subprocess.DEVNULL, **kw)
    except FileNotFoundError:
        return None, "git não encontrado no PATH / git not on the PATH", None
    except (OSError, subprocess.SubprocessError) as e:
        return None, f"git status falhou / failed: {type(e).__name__}", None
    if r.returncode != 0:
        msg = (r.stderr or b"").decode("utf-8", "replace").strip().splitlines()
        return None, redact(f"git status: código {r.returncode}" + (f" ({msg[0][:160]})" if msg else "")), None
    lines = [ln for ln in r.stdout.decode("utf-8", "replace").splitlines() if ln.strip()]
    return bool(lines), None, len(lines)


def _stamp(path: Path) -> dict | None:
    try:
        d = json.loads(path.read_text("utf-8-sig"))
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict) or d.get("schema") != BUILD_SCHEMA:
        return None
    sha = str(d.get("commit") or "").lower()
    return {"commit": sha if re.fullmatch(r"[0-9a-f]{40}", sha) else None,
            "dirty": d.get("dirty") if isinstance(d.get("dirty"), bool) else None,
            "version": d.get("version"), "built_at": d.get("built_at")}


def _make_id(commit: str | None, dirty: bool | None) -> str:
    if not commit:
        return "unknown"
    return commit[:12] + ("-dirty" if dirty else "-unknown" if dirty is None else "")


def compute_build(pkg_dir: Path = PKG_DIR, repo_root: Path = REPO_ROOT, status=git_status) -> dict:
    """The build record (uncached; build_info() caches it). `status` is injectable for tests."""
    out = {"id": "unknown", "version": __version__, "source": "unknown", "commit": None, "ref": None, "dirty": None,
           "dirty_reason": None, "changes": None, "worktree": False, "built_at": None, "stamp_in_checkout": False,
           "reason": None}
    reasons = []
    in_checkout = (repo_root / "sidecar" / "src" / pkg_dir.name).resolve() == pkg_dir.resolve()
    if in_checkout:
        try:
            head = git_head(repo_root)
        except OSError as e:
            head, reasons = None, [f"leitura do .git falhou / .git unreadable: {type(e).__name__}"]
        if head is None and not reasons:
            reasons.append("checkout sem .git / no .git in the checkout")
        elif head is not None and head["commit"] is None:
            reasons.append(f"HEAD sem commit resolvido / HEAD did not resolve ({head['ref'] or 'detached'})")
        elif head is not None:
            dirty, why, n = status(repo_root)
            out.update(source="git", commit=head["commit"], ref=head["ref"], worktree=head["worktree"],
                       dirty=dirty, dirty_reason=redact(why), changes=n)
    else:
        reasons.append("fora de um checkout (pacote instalado) / not a source checkout")
    if out["source"] == "unknown":
        st = _stamp(pkg_dir / STAMP_NAME)
        if st and st["commit"]:
            out.update(source="stamp", commit=st["commit"], dirty=st["dirty"], built_at=st["built_at"],
                       dirty_reason=None if st["dirty"] is not None else "o carimbo não diz / the stamp does not say")
            if in_checkout:
                out["stamp_in_checkout"] = True
                reasons.append(f"{STAMP_NAME} de {st['built_at'] or '?'} num checkout sem git: pode estar desatualizado "
                               f"/ {STAMP_NAME} in a checkout without git: it may be stale")
            if st["version"] and st["version"] != __version__:
                reasons.append(f"carimbo da versão {st['version']} / stamp of version {st['version']}")
        else:
            reasons.append(f"sem {STAMP_NAME} válido no pacote / no valid {STAMP_NAME} in the package")
    out["id"] = _make_id(out["commit"], out["dirty"])
    out["reason"] = None if out["source"] == "git" else redact("; ".join(reasons)) or None
    return out


def build_info(refresh: bool = False) -> dict:
    """The build record of this process (computed once): id (never None), version, source git|stamp|unknown, commit,
    ref, dirty (+ dirty_reason when unknown), worktree, built_at (stamp), stamp_in_checkout, reason."""
    with _lock:
        if refresh or "build" not in _cache:
            _cache["build"] = compute_build()
        return dict(_cache["build"])


def build_id() -> str:
    return build_info()["id"]


def warm() -> None:
    """Compute the build record and the code fingerprint in a background thread (once per process)."""
    with _lock:
        if _warm["started"]:
            return
        _warm["started"] = True

    def run():
        try:
            build_info()
            code_sha256()
        except Exception:  # noqa: BLE001 — a later blocking call reports it
            pass
    threading.Thread(target=run, daemon=True, name="manifest-warm").start()


def build_id_nowait() -> str:
    """The build id without waiting: the cached value, else "pending" (and warm() starts). For /api/health."""
    b = _cache.get("build")
    if b is not None:
        return b["id"]
    warm()
    return "pending"


def provenance() -> dict:
    b = build_info()
    return {k: b[k] for k in ("id", "version", "source", "commit", "dirty", "dirty_reason", "worktree",
                              "stamp_in_checkout", "reason")}


# ------------------------------------------------------------------ manifests

def execution(flow: str, *, module: str, params: dict, inputs: list, coverage: dict | None = None,
              result=None, seed=None, contract: str | None = None, engine: dict | None = None,
              code: str | None = None, not_fingerprinted=()) -> dict:
    """An execution manifest. `result` (the answer or its metrics) gives result_sha256; `code` overrides the
    code fingerprint (default: the whole worker package); `not_fingerprinted` lists what the flow reads but does not
    hash (complete = false then)."""
    eng = {"module": module, "app_version": __version__, "code_sha256": code or code_sha256(), **(engine or {})}
    missing = list(dict.fromkeys(str(x) for x in not_fingerprinted or ()))
    m = {"schema": SCHEMA, "kind": "execution", "flow": flow, "contract": contract, "engine": eng,
         "params": params, "seed": seed, "inputs": inputs, "coverage": coverage or {},
         "complete": not missing, "not_fingerprinted": missing,
         "result_sha256": result_digest(result) if result is not None else None,
         "build": provenance(), "computed_at": now_iso()}
    m["fingerprint"] = fingerprint(m)
    return m


def fingerprint(m: dict) -> str:
    return digest({k: m.get(k) for k in FINGERPRINT_KEYS})


def verify(m) -> dict:
    """Recompute a manifest's execution fingerprint from its own content."""
    if not isinstance(m, dict) or m.get("schema") != SCHEMA or not isinstance(m.get("fingerprint"), str):
        return {"ok": False, "reason": "não é um manifesto / not a manifest"}
    fp = fingerprint(m)
    return {"ok": fp == m["fingerprint"], "fingerprint": m["fingerprint"], "recomputed": fp}


def request_params(path: str) -> dict:
    """Route path and query (keys starting with '_' are cache busters, left out), canonical order."""
    u = urllib.parse.urlsplit(path)
    q = {k: v for k, v in sorted(urllib.parse.parse_qsl(u.query, keep_blank_values=True)) if not k.startswith("_")}
    return {"path": urllib.parse.unquote(u.path), "query": q}


def recipe(flow: str, module: str, *, params: dict | None = None, inputs: list | None = None,
           not_fingerprinted=(), clock=None) -> dict:
    """What a handler read, for attach(): resolved params (dates the request left relative to today), the clock
    (`date` the run used as today), hashed inputs, and what it read without hashing."""
    return {"schema": RECIPE_SCHEMA, "flow": flow, "module": module, "params": params or {}, "inputs": inputs or [],
            "not_fingerprinted": list(not_fingerprinted or ()),
            "clock": clock.isoformat() if hasattr(clock, "isoformat") else clock}


def with_recipe(payload: dict, make) -> dict:
    """payload["manifest"] = make() — a failure never fails the handler (the manifest then says it is incomplete)."""
    try:
        payload["manifest"] = make()
    except Exception as e:  # noqa: BLE001 — provenance must not take the user's answer down
        payload["manifest"] = {"schema": RECIPE_SCHEMA, "error": redact(f"{type(e).__name__}: {e}")}
    return payload


# ------------------------------------------------------------------ contracted flows (C08 tags)

def _coverage(p: dict) -> dict:
    md = p.get("metadata") if isinstance(p.get("metadata"), dict) else {}
    cov = {k: md.get(k) for k in ("asof", "stale", "stale_reason", "partial", "partial_reason", "missing_values")
           if k in md}
    if isinstance(md.get("point_in_time"), dict):
        cov["point_in_time"] = md["point_in_time"]
    if isinstance(md.get("portfolio"), dict):
        cov["missing_prices"] = md["portfolio"].get("missing_prices")
        cov["excluded"] = md["portfolio"].get("excluded")
    return cov


def _tr_item(it: dict) -> dict:
    return series_input(str(it.get("ticker")), it.get("dates"), it.get("pr"), kind=it.get("kind"),
                        divs=digest(it.get("divs") or []), sources=it.get("sources"))


def tr_record_input(rec: dict) -> dict:
    """A totalreturn.record as read by analyse(): dates, closes, proceeds and splits (the whole history)."""
    return series_input(str(rec.get("ticker")), rec.get("dates"), rec.get("closes"), kind=rec.get("kind"),
                        divs=digest(rec.get("divs") or {}), splits=digest(rec.get("splits") or {}),
                        sources=rec.get("sources"))


def _components(block) -> list:
    """DCF pit components / WACC inputs: value, date, source, basis of each (sorted by name)."""
    out = []
    for name, c in sorted((block or {}).items()):
        if isinstance(c, dict):
            out.append({"name": name, **{k: c.get(k) for k in ("value", "date", "source", "basis", "available_at",
                                                               "hybrid") if k in c}})
        else:
            out.append({"name": name, "value": c})
    return out


def ledger_revision() -> dict:
    """Revision of the ledger (rows, last id, SHA-256 of the entries) — a SELECT only (works read-only)."""
    from . import store
    rows = store.rows("SELECT id, trade_date, account, kind, ticker, qty, price, amount, currency, reverses_id "
                      "FROM ledger_txn ORDER BY id")
    return {"name": "ledger_txn", "rows": len(rows), "last_id": rows[-1]["id"] if rows else None,
            "sha256": digest(rows)}


def _inputs_prices(p):
    return [data_input("bars", p.get("bars"), sources=p.get("sources"), cotahist_units=p.get("cotahist_units")),
            data_input("dividends", p.get("dividends") or [], status=p.get("dividends_status")),
            data_input("share_events", p.get("share_events") or [])]


def _inputs_calc(p):
    return [{"name": i.get("id"), "rows": i.get("rows"), "first": i.get("first"),
             "last": (i.get("last") or {}).get("date"), "sha256": i.get("sha256") or digest(i.get("last")),
             "source": i.get("source"), "freq": i.get("freq")} for i in p.get("inputs") or []]


def _inputs_dcf(p):
    pit = p.get("pit") if isinstance(p.get("pit"), dict) else {}
    return [{"name": "pit.components", "items": _components(pit.get("components")),
             "sha256": digest(_components(pit.get("components")))},
            data_input("history", p.get("history")), data_input("inputs", p.get("inputs") or {})]


def _inputs_wacc(p):
    return [{"name": "inputs", "items": _components(p.get("inputs")), "sha256": digest(_components(p.get("inputs")))}]


def _inputs_ledger(p):
    out = [ledger_revision()]
    if isinstance(p.get("positions"), list):
        out.append(data_input("prices", [{k: x.get(k) for k in ("ticker", "price", "price_date", "last_date", "close",
                                                                 "fx_rate", "fx_date") if k in x}
                                         for x in p["positions"] if isinstance(x, dict)]))
    return out


def _always(p):
    return True


def _no_asof(p):
    """DCF / WACC: today's data unless valued as of a date."""
    pit = p.get("pit") if isinstance(p.get("pit"), dict) else {}
    return not (pit.get("asof") or p.get("asof"))


LEDGER_GAP = ("PTAX de cada provento e fluxo (income, mwr) e último preço por posição fora de positions / PTAX of "
              "each proceed and flow (income, mwr), last price of positions not listed")


class Flow:
    def __init__(self, flow, module, inputs, clock=None, missing=()):
        self.flow, self.module, self.inputs, self.clock, self.missing = flow, module, inputs, clock, tuple(missing)


FLOWS = {
    "prices.v1": Flow("prices", "app.h_prices", _inputs_prices),
    "total_return.v1": Flow("total_return", "totalreturn", lambda p: [_tr_item(p)], _always),
    "tra.v1": Flow("tra", "totalreturn", lambda p: [_tr_item(it) for it in p.get("items") or []], _always),
    "series.v1": Flow("series", "macroseries", lambda p: [data_input(str(p.get("id")), p.get("obs"),
                                                                     source=p.get("source"))]),
    "calc.v1": Flow("calc", "calc", _inputs_calc, _always),
    "fin.v1": Flow("fin", "app.h_fin", lambda p: [data_input("statements", strip_volatile(
        {k: v for k, v in p.items() if k not in ("metadata", "contract")}))]),
    "dcf.v1": Flow("dcf", "dcf", _inputs_dcf, _no_asof),
    "wacc.v1": Flow("wacc", "wacc", _inputs_wacc, _no_asof),
    "dcf_cases.v1": Flow("dcf_cases", "namedcases",
                         lambda p: [data_input("cases", p.get("cases") or p.get("versions") or [])]),
    "ledger.v1": Flow("ledger", "ledger", _inputs_ledger, _always, (LEDGER_GAP,)),
    "perf.v1": Flow("perf", "performance", lambda p: [ledger_revision()], _always),
    "perf_stats.v1": Flow("perf_stats", "perfstats", lambda p: [ledger_revision()], _always),
    "risk.v1": Flow("risk", "risk", _inputs_ledger, _always),
}


def _recipe_of(payload: dict) -> dict | None:
    r = payload.get("manifest")
    return r if isinstance(r, dict) and r.get("schema") == RECIPE_SCHEMA else None


def for_response(path: str, payload: dict, tag: str | None = None) -> dict | None:
    """The execution manifest of an answer: contracted (FLOWS) and/or carrying a handler's recipe (None otherwise)."""
    tag = tag or payload.get("contract")
    spec = FLOWS.get(tag) if isinstance(tag, str) else None
    rec = _recipe_of(payload)
    if spec is None and rec is None:
        return None
    rec = rec or {}
    flow = spec.flow if spec else rec.get("flow") or "?"
    module = spec.module if spec else rec.get("module") or "?"
    missing = list(rec.get("not_fingerprinted") or ()) + list(spec.missing if spec else ())
    if rec.get("error"):
        missing.append(f"receita do handler falhou / handler recipe failed: {rec['error']}")
    params = request_params(path)
    if rec.get("params"):
        params["resolved"] = rec["params"]
    clock = rec.get("clock") or (date.today().isoformat() if spec and spec.clock and spec.clock(payload) else None)
    if clock:
        params["clock"] = clock
    _memo.d = {}
    try:
        inputs = (spec.inputs(payload) if spec else []) + list(rec.get("inputs") or [])
        return execution(flow, module=module, contract=tag if spec else None, params=params, inputs=inputs,
                         coverage=_coverage(payload), result=payload, not_fingerprinted=missing)
    finally:
        _memo.d = None


def attach(path: str, payload):
    """app.Handler hook: a contracted answer, or one carrying a recipe, gets its `manifest`; anything else passes
    untouched. A manifest that cannot be built never fails the request (it carries `error` instead)."""
    tag = payload.get("contract") if type(payload) is dict else None  # OPTA/OSTR carry a dict "contract" (option size)
    if type(payload) is not dict or ((not isinstance(tag, str) or tag not in FLOWS) and _recipe_of(payload) is None):
        return payload
    try:
        m = for_response(path, payload)
    except Exception as e:  # noqa: BLE001 — provenance must not take the user's answer down
        m = {"schema": SCHEMA, "kind": "execution", "complete": False, "error": redact(f"{type(e).__name__}: {e}"),
             "build": provenance()}
    return {**payload, "manifest": m}
