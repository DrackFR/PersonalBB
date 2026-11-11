"""NB: launch a local research notebook (marimo, or JupyterLab as fallback).

The worker never installs anything. It looks for a runner in this order —
uvx, uv (`uv tool run`), `python -m marimo`, `python -m jupyter lab` — and
starts it as a detached process bound to 127.0.0.1 on a free port, with the
worker's STATE_DIR/DATA_DIR/PYTHONPATH passed through so notebooks read the same
store via personalbb_worker.research. Servers are tracked in memory and in
STATE_DIR/notebook_servers.json so a restarted worker can still list/stop them.

Routes are exported as ROUTES_GET / ROUTES_POST for app.py to mount.
"""

import importlib.util
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
from pathlib import Path

from . import admission, config
from .net import now_iso

REPO_ROOT = Path(__file__).resolve().parents[3]
SRC_DIR = Path(__file__).resolve().parents[1]  # sidecar/src, put on PYTHONPATH for notebooks
NOTEBOOK_DIR = Path(os.environ.get("PERSONALBB_NOTEBOOK_DIR", REPO_ROOT / "notebooks"))
REGISTRY = config.STATE_DIR / "notebook_servers.json"
LOG_DIR = config.STATE_DIR / "notebook_logs"
MAX_SERVERS = admission.env_int("PERSONALBB_NB_MAX_SERVERS", 6, 1, 64)  # C13: notebook servers alive at once

# Starter notebooks shipped in notebooks/ double as templates for "new".
TEMPLATES = {
    "prices": ("price_returns.py", "Preço e retornos de um ticker / Price chart and returns"),
    "fundamentals": ("pit_fundamentals.py", "Fundamentos point-in-time (CVM) / PIT fundamentals"),
    "screen": ("screen_factor.py", "Screen e fator / Screen and factor sketch"),
    "blank": (None, "Notebook vazio / Blank notebook"),
}

BLANK = '''import marimo

app = marimo.App()


@app.cell
def _():
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sidecar" / "src"))
    import marimo as mo
    from personalbb_worker import research as r
    return mo, r


@app.cell
def _(r):
    r.tables()
    return


if __name__ == "__main__":
    app.run()
'''

INSTALL_HINT = {
    "recommended": "uv tool install marimo",
    "pip": f'"{sys.executable}" -m pip install --user marimo',
    "jupyter": f'"{sys.executable}" -m pip install --user jupyterlab',
    "uv": "https://docs.astral.sh/uv/getting-started/installation/",
}

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\- ]{0,80}$")
_lock = threading.Lock()
_servers: dict[int, dict] = {}


# ------------------------------------------------------------------ runner detection

def _has_module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def detect_runner() -> dict | None:
    """First available runner, or None. 'kind' is marimo or jupyter."""
    uvx = shutil.which("uvx")
    if uvx:
        return {"id": "uvx", "kind": "marimo", "exe": uvx, "label": "uvx marimo"}
    uv = shutil.which("uv")
    if uv:
        return {"id": "uv", "kind": "marimo", "exe": uv, "label": "uv tool run marimo"}
    if _has_module("marimo"):
        return {"id": "python-marimo", "kind": "marimo", "exe": sys.executable, "label": "python -m marimo"}
    if _has_module("jupyterlab"):
        return {"id": "python-jupyter", "kind": "jupyter", "exe": sys.executable, "label": "python -m jupyter lab"}
    return None


def build_command(runner: dict, notebook: Path, port: int, token: str) -> tuple[list[str], str]:
    """argv and browser URL for one server. marimo gets a fixed access token so the
    URL is known without reading the child's output."""
    host = "127.0.0.1"
    marimo_args = ["edit", str(notebook), "--host", host, "--port", str(port), "--headless",
                   "--token-password", token]
    extra = [a for p in os.environ.get("PERSONALBB_NB_WITH", "").split(",") if p.strip() for a in ("--with", p.strip())]
    rid = runner["id"]
    if rid == "uvx":
        argv = [runner["exe"], *extra, "marimo", *marimo_args]
    elif rid == "uv":
        argv = [runner["exe"], "tool", "run", *extra, "marimo", *marimo_args]
    elif rid == "python-marimo":
        argv = [runner["exe"], "-m", "marimo", *marimo_args]
    elif rid == "python-jupyter":
        argv = [runner["exe"], "-m", "jupyter", "lab", "--no-browser", f"--ip={host}", f"--port={port}",
                f"--ServerApp.token={token}", f"--ServerApp.root_dir={notebook.parent}"]
        return argv, f"http://{host}:{port}/lab/tree/{notebook.name}?token={token}"
    else:
        raise ValueError(f"unknown runner {rid}")
    return argv, f"http://{host}:{port}/?access_token={token}"


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def child_env() -> dict:
    env = dict(os.environ)
    env["PERSONALBB_STATE_DIR"] = str(config.STATE_DIR)
    env["PERSONALBB_DATA_DIR"] = str(config.DATA_DIR)
    env["PERSONALBB_MODE"] = config.MODE
    env["PERSONALBB_URL"] = f"http://127.0.0.1:{config.PORT}"  # notebooks' pbb client talks to this worker
    env["PYTHONPATH"] = os.pathsep.join([str(SRC_DIR), *[p for p in [env.get("PYTHONPATH")] if p]])
    env.pop("PERSONALBB_PORT", None)  # a notebook must never start a second worker on our port by accident
    return env


# ------------------------------------------------------------------ notebook files

def safe_path(name: str) -> Path:
    """Resolve a notebook name inside NOTEBOOK_DIR; rejects paths, '..' and absolutes."""
    name = (name or "").strip()
    if not name or "/" in name or "\\" in name or ":" in name or ".." in name or not _NAME.match(name):
        raise ValueError(f"invalid notebook name: {name!r} (letters, digits, _ - . only; no folders)")
    if not name.lower().endswith((".py", ".ipynb")):
        name += ".py"
    root = NOTEBOOK_DIR.resolve()
    p = (root / name).resolve()
    if p.parent != root:
        raise ValueError(f"notebook must live in {root}")
    return p


def notebooks() -> list[dict]:
    if not NOTEBOOK_DIR.is_dir():
        return []
    out = []
    for p in sorted(NOTEBOOK_DIR.iterdir()):
        if p.is_file() and p.suffix.lower() in (".py", ".ipynb") and not p.name.startswith(("_", ".")):
            st = p.stat()
            out.append({"name": p.name, "bytes": st.st_size, "modified": st.st_mtime})
    return out


def templates() -> list[dict]:
    return [{"id": k, "file": f, "label": label, "available": f is None or (NOTEBOOK_DIR / f).is_file()}
            for k, (f, label) in TEMPLATES.items()]


def create(name: str, template: str) -> Path:
    if template not in TEMPLATES:
        raise ValueError(f"template must be one of {list(TEMPLATES)}")
    p = safe_path(name)
    if p.exists():
        raise ValueError(f"{p.name} already exists")
    src = TEMPLATES[template][0]
    text = BLANK if src is None else (NOTEBOOK_DIR / src).read_text(encoding="utf-8")
    NOTEBOOK_DIR.mkdir(parents=True, exist_ok=True)
    with open(p, "x", encoding="utf-8", newline="\n") as fh:  # "x": never overwrite
        fh.write(text)
    return p


# ------------------------------------------------------------------ process tracking

def _alive(pid: int) -> bool:
    if os.name == "nt":
        # os.kill(pid, 0) would TerminateProcess on Windows; ask the kernel instead.
        import ctypes
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
        k32.CloseHandle(h)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _listening(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.2):
            return True
    except OSError:
        return False


def _load():
    try:
        for s in json.loads(REGISTRY.read_text(encoding="utf-8")):
            _servers.setdefault(int(s["pid"]), s)
    except (OSError, ValueError, KeyError, TypeError):
        pass


def _save():
    try:
        REGISTRY.write_text(json.dumps(list(_servers.values()), indent=1), encoding="utf-8")
    except OSError:
        pass


def servers() -> list[dict]:
    """Tracked servers still alive (dead ones are pruned)."""
    with _lock:
        _load()
        for pid in [p for p in _servers if not _alive(p)]:
            del _servers[pid]
        _save()
        return [{**s, "listening": _listening(s["port"])} for s in _servers.values()]


def launch(name: str) -> dict:
    p = safe_path(name)
    if not p.is_file():
        raise LookupError(f"notebook not found: {p.name}")
    runner = detect_runner()
    if not runner:
        raise LookupError("nenhum executor de notebook encontrado / no notebook runner found — install one: "
                          f"{INSTALL_HINT['recommended']}  (or {INSTALL_HINT['pip']})")
    if len(servers()) >= MAX_SERVERS:  # C13: every launch is a detached server process; they must not pile up
        raise admission.Busy(f"{MAX_SERVERS} notebooks já abertos — feche um antes de abrir outro / "
                             f"{MAX_SERVERS} notebook servers already running — stop one first",
                             429, retry_after=30, kind="notebook", limit=MAX_SERVERS)
    port, token = free_port(), secrets.token_urlsafe(16)
    argv, url = build_command(runner, p, port, token)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / f"{p.stem}-{port}.log"
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
    else:
        kw["start_new_session"] = True
    with open(log_path, "ab") as log:
        proc = subprocess.Popen(argv, cwd=str(p.parent), env=child_env(), stdin=subprocess.DEVNULL,
                                stdout=log, stderr=subprocess.STDOUT, close_fds=True, **kw)
    info = {"pid": proc.pid, "port": port, "url": url, "notebook": p.name, "runner": runner["id"],
            "kind": runner["kind"], "log": str(log_path), "started_at": now_iso()}
    with _lock:
        _load()
        _servers[proc.pid] = info
        _save()
    return info


def stop(pid: int) -> dict:
    """Stop a server we started (and its children). Unknown PIDs are refused."""
    pid = int(pid)
    with _lock:
        _load()
        if pid not in _servers:
            raise LookupError(f"PID {pid} is not a notebook server started by PersonalBB")
        info = _servers.pop(pid)
        _save()
    if _alive(pid):
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=15,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            try:
                os.killpg(pid, signal.SIGTERM)
            except OSError:
                pass
    return {"stopped": pid, "notebook": info.get("notebook")}


# ------------------------------------------------------------------ routes

def h_nb(q):
    runner = detect_runner()
    return {"runner": runner, "install": None if runner else INSTALL_HINT, "notebook_dir": str(NOTEBOOK_DIR),
            "notebooks": notebooks(), "templates": templates(), "servers": servers(), "mode": config.MODE}


def h_nb_open(body):
    name = body.get("name") or ""
    created = False
    if body.get("new"):
        create(name, str(body["new"]))
        created = True
    return {**launch(name), "created": created}


def h_nb_new(body):
    p = create(body.get("name") or "", str(body.get("template") or "blank"))
    return {"created": p.name}


def h_nb_stop(body):
    if body.get("pid") is None:
        raise ValueError("pid required")
    return stop(body["pid"])


ROUTES_GET = [
    (r"^/api/nb$", h_nb),
]

ROUTES_POST = [
    (r"^/api/nb/open$", h_nb_open),
    (r"^/api/nb/new$", h_nb_new),
    (r"^/api/nb/stop$", h_nb_stop),
]
