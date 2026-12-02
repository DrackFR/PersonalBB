"""Optional third-party libraries ("packs"): detect, install from the bundled wheelhouse or PyPI, remove, activate.

Stdlib only (this module must import without any pack). The manifest `sidecar/packs/packs.json` names the packs and
their import names; `sidecar/packs/packs.lock` (scripts/lock_packs.py) pins every wheel with its sha256. A pack is a
pip `--target` folder `PACKS_DIR/<target>/<pack>/` with a marker `.pbb-pack.json`. Third-party code is imported only
inside functions, after `require("<pack>")`; never at module top level (tests/test_no_toplevel_deps.py).

    status() / available(p) / require(p) / activate() / install(p, source, confirm=…) / remove(p, confirm=…)
    python -m personalbb_worker.packs status | install <pack> [--source wheelhouse|pypi] --yes | remove <pack> --yes
Nothing is downloaded or installed unless the caller confirms (UI click, or `--yes` typed by the user on the CLI).
"""

import collections
import hashlib
import importlib
import importlib.machinery
import importlib.metadata
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

from . import config

_HERE = Path(__file__).resolve().parent
# Source checkout: sidecar/packs next to src/; installed app: <resources>/sidecar/packs next to personalbb_worker/.
_SRC_DIRS = (_HERE.parents[1] / "packs", _HERE.parent / "packs")
MANIFEST_PATH = next((d / "packs.json" for d in _SRC_DIRS if (d / "packs.json").is_file()), _SRC_DIRS[0] / "packs.json")
LOCK_PATH = MANIFEST_PATH.with_name("packs.lock")
SOURCE_WHEELHOUSE = _HERE.parents[2] / "apps" / "desktop" / "src-tauri" / "wheelhouse"
MARKER = ".pbb-pack.json"
REMOVING = ".pbb-removing"
PYPI_HOST = "pypi.org"
PIP_TIMEOUT = 20 * 60  # seconds: pip install; the import check gets VERIFY_TIMEOUT
VERIFY_TIMEOUT = 5 * 60
LOCK_NAME = ".lock"
_ENV_KEEP = {"PATH", "SYSTEMROOT", "SYSTEMDRIVE", "TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "MPLCONFIGDIR", "HOME", "TMPDIR"}

_lock = threading.RLock()
_jobs: dict[str, dict] = {}
_thread: threading.Thread | None = None
_dll_handles: list = []
_hash_cache: dict[tuple, str] = {}
_disk_cache: dict[tuple, float] = {}


class PackMissing(LookupError):
    """A function needs a pack that is not installed. app._run sends `payload` with HTTP status 424."""

    status = 424

    def __init__(self, pack: str, size_mb: dict | None = None, message: str = ""):
        super().__init__(message)
        self.pack = pack
        self.payload = {"error": "pack_missing", "pack": pack, "size_mb": size_mb or {}, "message": message}


# ------------------------------------------------------------------ manifest, lock, paths

def manifest() -> dict:
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def _norm(n: str) -> str:
    return re.sub(r"[-_.]+", "-", n).lower()


def parse_lock(text: str) -> dict[str, list[tuple[str, str, str]]]:
    """{section: [(name, version, sha256)]}; sections are pack ids plus "pip" for the `# tool: pip` block."""
    out: dict[str, list[tuple[str, str, str]]] = {}
    cur = None
    for line in text.splitlines():
        line = line.strip()
        m = re.match(r"^#\s*(pack|tool):\s*(\S+)$", line)
        if m:
            cur = m.group(2)
            out[cur] = []
            continue
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^([A-Za-z0-9._-]+)==([^\s]+)\s+--hash=sha256:([0-9a-f]{64})$", line)
        if not m or cur is None:
            raise ValueError(f"packs.lock: unreadable line {line!r}")
        out[cur].append((m.group(1), m.group(2), m.group(3)))
    return out


def lock() -> dict[str, list[tuple[str, str, str]]]:
    return parse_lock(LOCK_PATH.read_text(encoding="utf-8"))


def _section_text(pack: str) -> str:
    """The lock section of one pack as a pip requirements file."""
    return "".join(f"{n}=={v} --hash=sha256:{h}\n" for n, v, h in lock()[pack])


def _check_pack(pack) -> dict:
    man = manifest()
    if not isinstance(pack, str) or pack not in man["packs"]:
        raise ValueError(f"pacote desconhecido / unknown pack {pack!r}")
    return man


def _root() -> Path:
    return Path(config.PACKS_DIR) / manifest()["target"]


def pack_dir(pack: str) -> Path:
    return _root() / pack


def interpreter_tag() -> str:
    return f"cp{sys.version_info.major}{sys.version_info.minor}-win_amd64"


def install_supported() -> tuple[bool, str | None]:
    target = manifest()["target"]
    tag = interpreter_tag()
    if sys.platform != "win32" or tag != target:
        py = ".".join(map(str, sys.version_info[:3]))
        return False, (f"Python {py} não é o alvo das bibliotecas ({target}): instale-as no seu próprio Python "
                       f"(pip install …). / Python {py} is not the packs' target ({target}): install them into your own "
                       f"Python (pip install …).")
    return True, None


def wheelhouse_dir() -> Path | None:
    env = os.environ.get("PERSONALBB_WHEELHOUSE")
    if env:
        return Path(env)
    for d in (Path(sys.executable).resolve().parent.parent / "wheelhouse", SOURCE_WHEELHOUSE):
        if d.is_dir():
            return d
    return None


def _sha256(p: Path) -> str:
    st = p.stat()
    key = (str(p), st.st_size, st.st_mtime_ns)
    if key not in _hash_cache:
        h = hashlib.sha256()
        with open(p, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        _hash_cache[key] = h.hexdigest()
    return _hash_cache[key]


def _find_wheel(wh: Path, name: str, version: str) -> Path | None:
    for p in wh.glob("*.whl"):
        parts = p.name.split("-")
        if len(parts) >= 5 and _norm(parts[0]) == _norm(name) and parts[1] == version:
            return p
    return None


def _wheels_ok(wh: Path | None, entries: list[tuple[str, str, str]]) -> tuple[bool, str | None]:
    """(every wheel of `entries` present in `wh` with the lock's sha256, first problem)."""
    if wh is None or not wh.is_dir():
        return False, "sem wheelhouse / no wheelhouse"
    for n, v, h in entries:
        w = _find_wheel(wh, n, v)
        if w is None:
            return False, f"wheel {n}=={v} ausente do wheelhouse / wheel {n}=={v} missing from the wheelhouse"
        if _sha256(w) != h:
            return False, f"wheel {w.name}: sha256 difere do packs.lock / wheel {w.name}: sha256 differs from packs.lock"
    return True, None


# ------------------------------------------------------------------ detection

def _vtuple(v: str) -> tuple[int, ...]:
    out = []
    for part in re.split(r"[.+-]", v):
        m = re.match(r"\d+", part)
        if not m:
            break
        out.append(int(m.group()))
    return tuple(out)


def _in_range(version: str, spec: str) -> bool:
    """PEP 440-ish range check (==, !=, >=, <=, >, <, ~=, ==X.*). Fails closed: an unparseable clause is False."""
    v = _vtuple(version)
    for clause in filter(None, (c.strip() for c in spec.split(","))):
        m = re.match(r"^(~=|==|!=|>=|<=|>|<)\s*([0-9][0-9A-Za-z.*+!-]*)$", clause)
        if not m:
            return False
        op, raw = m.groups()
        if raw.endswith(".*"):
            b = _vtuple(raw[:-2])
            if op not in ("==", "!=") or not b:
                return False
            ok = (v[:len(b)] == b) == (op == "==")
        else:
            b = _vtuple(raw)
            if not b:
                return False
            n = max(len(v), len(b))
            x, y = v + (0,) * (n - len(v)), b + (0,) * (n - len(b))
            if op == "~=":
                if len(b) < 2:
                    return False
                ok = x >= y and x[:len(b) - 1] == y[:len(b) - 1]
            else:
                ok = {">=": x >= y, "<=": x <= y, "==": x == y, "!=": x != y, "<": x < y, ">": x > y}[op]
        if not ok:
            return False
    return True


def _under(path: str | None, root: Path) -> bool:
    if not path:
        return False
    try:
        rp = Path(os.path.normcase(str(Path(path).resolve()))).parts
        rr = Path(os.path.normcase(str(root.resolve()))).parts
    except OSError:
        return False
    return rp[:len(rr)] == rr


def _probe(name: str) -> tuple[str | None, str | None]:
    """(location, version) of an importable top-level module, or (None, None). Imports nothing."""
    try:  # sys.path only: a module still loaded after its pack was removed must not count as present
        spec = importlib.machinery.PathFinder.find_spec(name)
    except (ImportError, ValueError, AttributeError):
        spec = None
    if spec is None:
        return None, None
    loc = spec.origin if spec.origin not in (None, "namespace") else None
    if not loc and spec.submodule_search_locations:
        loc = next(iter(spec.submodule_search_locations), None)
    try:
        ver = importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        ver = None
    return loc, ver


_intact_cache: dict[tuple, bool] = {}


def _pack_intact(pack: str, man: dict) -> bool:
    """The pack folder has a marker whose dists all have a .dist-info of that version in the folder itself."""
    d = pack_dir(pack)
    try:
        mk = d / MARKER
        marker = json.loads(mk.read_text(encoding="utf-8")).get("dists")
        key = (str(d), mk.stat().st_mtime_ns)
    except (OSError, ValueError, AttributeError):
        return False
    if not isinstance(marker, dict) or not marker:
        return False
    if key not in _intact_cache:
        found = {}
        for dist in importlib.metadata.distributions(path=[str(d)]):
            found[_norm(dist.metadata["Name"] or "")] = dist.version
        _intact_cache[key] = all(found.get(_norm(n)) == v for n, v in marker.items())
    if not _intact_cache[key]:
        return False
    return True


def _shared_dists_agree(pack: str, man: dict) -> bool:
    """A dist listed by more than one pack (typing-extensions) resolves to the locked version whatever pack put it on
    sys.path first; otherwise the pack counts as outdated."""
    for d in man["packs"][pack]["dists"]:
        if sum(any(x["name"] == d["name"] for x in q["dists"]) for q in man["packs"].values()) < 2:
            continue
        try:
            if importlib.metadata.version(d["name"]) != d["version"]:
                return False
        except importlib.metadata.PackageNotFoundError:
            return False
    return True


def _detect(pack: str, man: dict) -> str:
    """installed | system | outdated | broken | missing (without job state)."""
    p = man["packs"][pack]
    marker = (pack_dir(pack) / MARKER).is_file()
    where, outdated = set(), False
    for name, spec in p["imports"].items():
        loc, ver = _probe(name)
        if loc is None:
            return "broken" if marker else "missing"
        if ver is None or not _in_range(ver, spec):
            outdated = True
        where.add("installed" if _under(loc, Path(config.PACKS_DIR)) else "system")
    if "installed" in where:
        if not _pack_intact(pack, man):
            return "broken"
        if not _shared_dists_agree(pack, man):
            outdated = True
    if outdated:
        return "outdated"
    return "installed" if "installed" in where else "system"


def _child_env(**extra: str) -> dict[str, str]:
    """A scrubbed environment for pip / the import check: no API keys, no PYTHON*, no PERSONALBB_*."""
    env = {k: v for k, v in os.environ.items() if k.upper() in _ENV_KEEP}
    env.update(extra)
    return env


def _popen_kw() -> dict:
    return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {}


def _acquire(root: Path):
    """Exclusive cross-process lock (root/.lock) for an install or removal. Raises ValueError when another PersonalBB
    window holds it. Creates `root`: call it only when something is going to be written there."""
    root.mkdir(parents=True, exist_ok=True)
    f = open(root / LOCK_NAME, "a+b")
    try:
        f.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        raise ValueError("outra janela do PersonalBB está instalando/removendo pacotes: aguarde e tente de novo. / "
                         "another PersonalBB window is installing or removing packs: wait and try again.") from None
    return f


def _release(f) -> None:
    try:
        f.close()  # closing drops the lock
    except OSError:
        pass


def _leftovers(root: Path) -> list[Path]:
    return [p for pat in (".*.tmp-*", ".*.old-*", ".*.trash-*") for p in root.glob(pat)]


def _clean_leftovers(root: Path) -> None:
    """Needs the install lock. Interrupted installs: temp folders go; an `.old` folder whose pack is gone is put back."""
    for p in _leftovers(root):
        m = re.match(r"^\.(.+)\.old-", p.name)
        if m and not (root / m.group(1)).exists():
            try:
                os.replace(p, root / m.group(1))
                continue
            except OSError:
                pass
        shutil.rmtree(p, ignore_errors=True)


def _order(man: dict) -> list[str]:
    out: list[str] = []

    def visit(pid):
        if pid in out:
            return
        for r in man["packs"][pid].get("requires", []):
            visit(r)
        out.append(pid)
    for pid in man["packs"]:
        visit(pid)
    return out


def activate() -> None:
    """Idempotent. Puts installed pack folders on sys.path (dependencies first), registers their DLL folders, points
    matplotlib's cache into the packs folder and finishes removals that were pending because files were in use."""
    with _lock:
        try:
            man = manifest()
        except (OSError, ValueError):
            return
        root = _root()
        changed = False
        if root.is_dir():
            if _leftovers(root) and not any(j["state"] == "running" for j in _jobs.values()):
                try:
                    lf = _acquire(root)
                except ValueError:
                    lf = None  # another window (or this process's own job) is working: leave its folders alone
                if lf:
                    try:
                        _clean_leftovers(root)
                    finally:
                        _release(lf)
            for pid in _order(man):
                d = root / pid
                if (d / REMOVING).exists():
                    if str(d) in sys.path:
                        sys.path.remove(str(d))
                    shutil.rmtree(d, ignore_errors=True)
                    continue
                if (d / MARKER).is_file() and str(d) not in sys.path:
                    sys.path.append(str(d))
                    changed = True
                    if hasattr(os, "add_dll_directory"):
                        for libs in d.glob("*.libs"):
                            try:
                                _dll_handles.append(os.add_dll_directory(str(libs)))
                            except OSError:
                                pass
        os.environ.setdefault("MPLCONFIGDIR", str(root / "_mplcache"))
        if changed:
            importlib.invalidate_caches()


def available(pack: str) -> bool:
    man = _check_pack(pack)
    activate()
    return _detect(pack, man) in ("installed", "system")


def require(pack: str) -> None:
    if not available(pack):
        man = manifest()
        p = man["packs"][pack]
        dl = p["size_mb"]["download"]
        raise PackMissing(pack, p["size_mb"],
                          f"O pacote “{p['title'][0]}” não está instalado (≈ {dl} MB): instale em SOURCES → Packs. / "
                          f"The “{p['title'][1]}” pack is not installed (≈ {dl} MB): install it in SOURCES → Packs.")


# ------------------------------------------------------------------ status

def _disk_mb(pack: str) -> float | None:
    d = pack_dir(pack)
    mk = d / MARKER
    if not mk.is_file():
        return None
    key = (str(d), mk.stat().st_mtime_ns)
    if key not in _disk_cache:
        _disk_cache[key] = round(sum(f.stat().st_size for f in d.rglob("*") if f.is_file()) / 1e6, 1)
    return _disk_cache[key]


def _job_view(job: dict | None) -> dict | None:
    if not job:
        return None
    return {"state": job["state"], "started": job["started"], "finished": job["finished"],
            "log": list(job["log"])[-20:], "error": job["error"]}


def status() -> dict:
    man = manifest()
    activate()
    lk = lock()
    wh = wheelhouse_dir()
    all_entries = [e for entries in lk.values() for e in entries]
    complete, _ = _wheels_ok(wh, all_entries) if wh and all_entries else (False, None)
    supported, reason = install_supported()
    pip_ok = _pip_usable(wh, lk)
    packs = []
    with _lock:
        for pid in _order(man):
            p = man["packs"][pid]
            st = _detect(pid, man)
            job = _jobs.get(pid)
            if job and job["state"] == "running":
                st = "installing"
            elif job and job["state"] == "error" and st in ("missing", "outdated", "broken"):
                st = "error"
            marker = {}
            try:
                marker = json.loads((pack_dir(pid) / MARKER).read_text(encoding="utf-8")).get("dists", {})
            except (OSError, ValueError):
                pass
            dists = []
            for d in p["dists"]:
                ver = marker.get(d["name"])
                if ver is None and st in ("installed", "system", "outdated"):
                    try:
                        ver = importlib.metadata.version(d["name"])
                    except importlib.metadata.PackageNotFoundError:
                        ver = None
                dists.append({"name": d["name"], "version": d["version"], "installed": ver, "license": d.get("license", "")})
            ok, _ = _wheels_ok(wh, lk.get(pid, [])) if lk.get(pid) else (False, None)
            packs.append({"id": pid, "title": p["title"], "enables": p["enables"], "requires": p.get("requires", []),
                          "status": st, "dists": dists, "size_mb": p["size_mb"], "disk_mb": _disk_mb(pid),
                          "sources": (["wheelhouse"] if ok else []) + (["pypi"] if pip_ok else []), "job": _job_view(job)})
    return {"target": man["target"], "python": ".".join(map(str, sys.version_info[:3])), "dir": str(config.PACKS_DIR),
            "wheelhouse": {"present": bool(wh and wh.is_dir()), "path": str(wh) if wh else None, "complete": bool(complete)},
            "install_supported": supported, "reason": reason, "packs": packs}


# ------------------------------------------------------------------ install / remove

def _say(job: dict, line: str) -> None:
    job["log"].append(line.rstrip()[:400])
    job["lines"] = job.get("lines", 0) + 1  # total ever logged: the deque keeps only the last 200


def _pip_usable(wh: Path | None, lk: dict) -> bool:
    """A pip exists to run: the lock-hashed wheel in the wheelhouse folder (even a lone one) or an importable pip."""
    if wh is not None and lk.get("pip"):
        n, v, h = lk["pip"][0]
        try:
            w = _find_wheel(wh, n, v) if wh.is_dir() else None
            if w is not None and _sha256(w) == h:
                return True
        except OSError:
            pass
    return importlib.util.find_spec("pip") is not None


def _pip_cmd(wh: Path | None, lk: dict) -> list[str]:
    """pip from the wheelhouse wheel (hash checked against the lock's `tool: pip` line) or the interpreter's own."""
    if wh is not None and lk.get("pip"):
        n, v, h = lk["pip"][0]
        w = _find_wheel(wh, n, v) if wh.is_dir() else None
        if w is not None:
            if _sha256(w) != h:
                raise ValueError(f"wheel {w.name}: sha256 difere do packs.lock / wheel {w.name}: sha256 differs from packs.lock")
            return [sys.executable, "-I", str(w) + os.sep + "pip"]
    if importlib.util.find_spec("pip") is not None:
        return [sys.executable, "-I", "-m", "pip"]
    raise ValueError("pip indisponível / pip is not available (no wheel in the wheelhouse, no pip in this Python)")


_VERIFY = r"""
import importlib, json, os, sys
paths, names = json.loads(sys.argv[1]), json.loads(sys.argv[2])
for p in paths:
    sys.path.insert(0, p)
    if hasattr(os, "add_dll_directory"):
        for d in os.scandir(p):
            if d.name.endswith(".libs") and d.is_dir():
                os.add_dll_directory(d.path)
for n in names:
    importlib.import_module(n)
print("verified", ",".join(names))
"""


def _run_install(pack: str, source: str, job: dict, lockf) -> None:
    man = manifest()
    p = man["packs"][pack]
    lk = lock()
    wh = wheelhouse_dir()
    root = _root()
    uid = uuid.uuid4().hex[:8]
    tmp = root / f".{pack}.tmp-{uid}"
    req_dir = None
    try:
        if config.PROFILE in ("dev", "test") and config.inside_real_root(Path(config.PACKS_DIR)):
            raise RuntimeError("refusing to install into the real PersonalBB folder from a dev/test profile")
        _clean_leftovers(root)  # interrupted earlier installs (we hold the lock, so nobody else owns them)
        req_dir = Path(tempfile.mkdtemp(prefix="pbb-req-"))
        req = req_dir / "requirements.txt"
        req.write_text(_section_text(pack), encoding="utf-8", newline="\n")
        cmd = _pip_cmd(wh, lk) + ["install", "--isolated", "--no-input", "--disable-pip-version-check", "--no-cache-dir",
                                  "--only-binary=:all:", "--require-hashes", "--no-deps", "--target", str(tmp),
                                  "-r", str(req)]
        cmd += ["--no-index", "--find-links", str(wh)] if source == "wheelhouse" else ["--index-url", f"https://{PYPI_HOST}/simple"]
        _say(job, f"{'wheelhouse' if source == 'wheelhouse' else PYPI_HOST}: pip install {pack}")
        mpl = str(root / "_mplcache")
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                text=True, encoding="utf-8", errors="replace", env=_child_env(MPLCONFIGDIR=mpl),
                                **_popen_kw())
        timed_out = []
        timer = threading.Timer(PIP_TIMEOUT, lambda: (timed_out.append(1), proc.kill()))
        timer.start()
        try:
            with proc.stdout:
                for line in proc.stdout:
                    _say(job, line)
            code = proc.wait()
        finally:
            timer.cancel()
        if timed_out:
            raise RuntimeError(f"pip excedeu o tempo limite ({PIP_TIMEOUT:g} s) / pip timed out after {PIP_TIMEOUT:g} s")
        if code != 0:
            raise RuntimeError(f"pip exited with code {code}")
        # Verify in a fresh interpreter, with this pack's folder and the (already installed) packs it requires.
        paths = [str(tmp)] + [str(pack_dir(r)) for r in p.get("requires", [])]
        try:
            chk = subprocess.run([sys.executable, "-I", "-c", _VERIFY, json.dumps(paths), json.dumps(list(p["imports"]))],
                                 capture_output=True, text=True, encoding="utf-8", errors="replace",
                                 stdin=subprocess.DEVNULL, env=_child_env(MPLCONFIGDIR=mpl), timeout=VERIFY_TIMEOUT,
                                 **_popen_kw())
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"verificação excedeu o tempo limite ({VERIFY_TIMEOUT:g} s) / import check timed out after {VERIFY_TIMEOUT:g} s") from None
        if chk.returncode != 0:
            raise RuntimeError("import check failed: " + (chk.stderr.strip().splitlines() or ["?"])[-1])
        _say(job, chk.stdout.strip())
        dst, old = root / pack, root / f".{pack}.old-{uid}"
        with _lock:
            moved = placed = False
            try:
                if dst.exists():
                    if str(dst) in sys.path:
                        sys.path.remove(str(dst))
                    try:
                        os.replace(dst, old)
                    except OSError as e:
                        raise RuntimeError(f"the current {pack} folder is in use (close other windows or restart): {e}") from e
                    moved = True
                os.replace(tmp, dst)
                placed = True
                (dst / MARKER).write_text(json.dumps({
                    "pack": pack, "dists": {n: v for n, v, _ in lk[pack]},
                    "lock_sha256": hashlib.sha256(_section_text(pack).encode()).hexdigest(),
                    "installed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}, indent=1), encoding="utf-8")
            except BaseException:
                # Roll back: drop the half-placed new folder and put the previous one back.
                if placed:
                    shutil.rmtree(dst, ignore_errors=True)
                if moved and old.exists() and not dst.exists():
                    try:
                        os.replace(old, dst)
                    except OSError:
                        pass
                activate()
                raise
            shutil.rmtree(old, ignore_errors=True)
            activate()
        _say(job, "installed / instalado")
        job["state"] = "done"
    except Exception as e:  # noqa: BLE001 — reported through the job, never raised in the thread
        job["error"] = str(e)
        job["state"] = "error"
        _say(job, f"error: {e}")
        shutil.rmtree(tmp, ignore_errors=True)
    finally:
        job["finished"] = time.time()
        if req_dir:
            shutil.rmtree(req_dir, ignore_errors=True)
        _release(lockf)


def install(pack: str, source: str = "wheelhouse", confirm: bool = False, confirm_host: str | None = None) -> dict:
    global _thread
    man = _check_pack(pack)
    if confirm is not True:
        raise ValueError("a instalação exige confirmação (confirm: true) / install needs confirm: true")
    if source not in ("wheelhouse", "pypi"):
        raise ValueError("source must be 'wheelhouse' or 'pypi'")
    if source == "pypi" and confirm_host != PYPI_HOST:
        raise ValueError(f"o download do PyPI exige confirm_host: {PYPI_HOST} / downloading from PyPI needs confirm_host: {PYPI_HOST}")
    ok, reason = install_supported()
    if not ok:
        raise ValueError(reason)
    activate()
    for r in man["packs"][pack].get("requires", []):
        if _detect(r, man) not in ("installed", "system"):
            raise ValueError(f"o pacote '{pack}' exige '{r}' instalado antes / pack '{pack}' needs pack '{r}' first")
    lk = lock()
    if not lk.get(pack):
        raise ValueError(f"packs.lock has no section for '{pack}'")
    if source == "wheelhouse":
        good, why = _wheels_ok(wheelhouse_dir(), lk[pack])
        if not good:
            raise ValueError(f"wheelhouse unusable: {why}")
    _pip_cmd(wheelhouse_dir(), lk)  # raises ValueError early when there is no pip at all
    with _lock:
        if any(j["state"] == "running" for j in _jobs.values()):
            raise ValueError("outra instalação em andamento / another pack job is running")
        lockf = _acquire(_root())  # another window of the app: ValueError
        job = {"pack": pack, "source": source, "state": "running", "started": time.time(), "finished": None,
               "log": collections.deque(maxlen=200), "error": None}
        _jobs[pack] = job
        try:
            _thread = threading.Thread(target=_run_install, args=(pack, source, job, lockf), name=f"pack-install-{pack}",
                                       daemon=True)
            _thread.start()
        except BaseException:
            _release(lockf)
            raise
    return {"started": True, "job": _job_view(job)}


def wait(timeout: float | None = None) -> None:
    t = _thread
    if t is not None:
        t.join(timeout)


def remove(pack: str, confirm: bool = False) -> dict:
    man = _check_pack(pack)
    if confirm is not True:
        raise ValueError("a remoção exige confirmação (confirm: true) / remove needs confirm: true")
    with _lock:
        if any(j["state"] == "running" for j in _jobs.values()):
            raise ValueError("há uma instalação em andamento / a pack job is running")
        activate()
        for pid, other in man["packs"].items():
            if pack in other.get("requires", []) and (pack_dir(pid) / MARKER).is_file():
                raise ValueError(f"o pacote '{pid}' exige '{pack}': remova '{pid}' antes / pack '{pid}' needs '{pack}': remove it first")
        d = pack_dir(pack)
        if not d.exists():
            return {"removed": True}
        lockf = _acquire(_root())
        try:
            if str(d) in sys.path:
                sys.path.remove(str(d))
            trash = d.parent / f".{pack}.trash-{uuid.uuid4().hex[:8]}"
            try:
                os.replace(d, trash)
            except OSError:
                # Files in use (loaded DLLs): hide the pack now, delete at the next activate() (restart).
                try:
                    (d / MARKER).unlink(missing_ok=True)
                    (d / REMOVING).write_text("pending\n", encoding="utf-8")
                except OSError as e:
                    raise ValueError(f"cannot remove {pack}: {e}") from e
                _jobs.pop(pack, None)
                return {"removed": False, "pending_restart": True}
            shutil.rmtree(trash, ignore_errors=True)
            _jobs.pop(pack, None)
            _disk_cache.clear()
            # Loaded DLLs (numpy/scipy imported in this process) keep the renamed folder on disk: the pack is gone
            # from sys.path and status, and activate() deletes the leftover at the next start.
            return {"removed": True, "cleanup_pending": trash.exists()}
        finally:
            _release(lockf)


# ------------------------------------------------------------------ routes

def h_status(q):
    return status()


def h_install(body):
    return install(body.get("pack"), body.get("source") or "wheelhouse", body.get("confirm"), body.get("confirm_host"))


def h_remove(body):
    return remove(body.get("pack"), body.get("confirm"))


ROUTES_GET = [(r"^/api/packs$", h_status)]
ROUTES_POST = [(r"^/api/packs/install$", h_install), (r"^/api/packs/remove$", h_remove)]


# ------------------------------------------------------------------ CLI

def main(argv: list[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m personalbb_worker.packs")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    a = sub.add_parser("install")
    a.add_argument("pack")
    a.add_argument("--source", choices=("wheelhouse", "pypi"), default="wheelhouse")
    a.add_argument("--yes", action="store_true", help="confirm (you are the user typing this)")
    r = sub.add_parser("remove")
    r.add_argument("pack")
    r.add_argument("--yes", action="store_true")
    args = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    try:
        if args.cmd == "status":
            s = status()
            print(f"target {s['target']}  python {s['python']}  dir {s['dir']}")
            print(f"wheelhouse: {s['wheelhouse']}  install_supported: {s['install_supported']}")
            if s["reason"]:
                print(f"  {s['reason']}")
            for p in s["packs"]:
                print(f"  {p['id']:<9} {p['status']:<10} disk={p['disk_mb']} sources={p['sources']}")
            return 0
        if not args.yes:
            print("refusing without --yes", file=sys.stderr)
            return 2
        if args.cmd == "install":
            job = install(args.pack, args.source, True, PYPI_HOST if args.source == "pypi" else None)["job"]
            seen = 0
            while True:
                wait(0.5)
                with _lock:
                    j = _jobs[args.pack]
                    lines, total = list(j["log"]), j.get("lines", 0)
                for line in lines[max(0, len(lines) - (total - seen)):]:  # the log is a window of the last lines
                    print(line)
                seen = total
                if j["state"] != "running":
                    break
            return 0 if j["state"] == "done" else 1
        print(json.dumps(remove(args.pack, True)))
        return 0
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
