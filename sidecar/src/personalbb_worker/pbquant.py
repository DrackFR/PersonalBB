"""PBQuant Desktop: the Jupyter server behind BQNT / BQAP (docs/pbquant.md).

One JupyterLab server per worker, from the optional `pbquant` pack, bound to 127.0.0.1 on a free port and isolated
from any Jupyter the user has: its config, data, runtime and IPython dirs live in STATE_DIR/pbquant/jupyter, it sees
one kernel (`pbquant`, this interpreter with the installed packs on its path) and one root folder
(STATE_DIR/pbquant/work). The server loads our extension `pbquant_ext`, which serves the shell and forwards the
shell's API calls back to this worker.

Stdlib only; the pack's code runs in the child process (pbq/boot.py), never in the worker. Routes: /api/pbq/status,
/start, /open, /stop. The project store's routes (/api/pbq/projects…) are in pbq_projects.py.
"""

import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import admission, config, packs
from .net import now_iso

PACK = "pbquant"
KERNEL = "pbquant"
KERNEL_TITLE = "PBQuant Python 3"
PBQ_DIR = Path(__file__).resolve().parent / "pbq"
LIB_DIR = PBQ_DIR / "lib"  # pql, pbquant_ext: top-level modules in the server and in kernels
BOOT = PBQ_DIR / "boot.py"
THEME_DIR = PBQ_DIR / "theme"
VOILA_TEMPLATE = "pbquant"
SHELL_PROBE = "/pbquant/"  # served by pbq/lib/pbquant_ext: 200 with the login when the extension loaded
# A kernel that cannot apply the defaults still starts: the notebook just gets plotly's own look.
KERNEL_STARTUP = """# Written by PersonalBB at every PBQuant server start; edits are lost.
try:
    import pbqkernel as _pbqkernel
    _pbqkernel.setup()
    del _pbqkernel
except Exception:
    pass
"""
START_TIMEOUT = admission.env_float("PERSONALBB_PBQ_START_TIMEOUT", 60.0, 5.0, 600.0)  # seconds until the server answers
STOP_TIMEOUT = 10.0
CULL_IDLE = admission.env_int("PERSONALBB_PBQ_CULL_IDLE", 24 * 3600, 0, 30 * 24 * 3600)  # idle kernel shutdown, s; 0 = never
LOG_MAX = 2 * 1024 * 1024
TARGETS = ("home", "help", "examples", "project", "app")
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.()\-]{0,79}$")
# What the server and its kernels inherit from the worker's environment. Connector keys and tokens exported in the
# worker's shell are deliberately left out: notebooks reach data through the worker (pql), not with its keys.
_ENV_KEEP = {"PATH", "PATHEXT", "COMSPEC", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "TEMP", "TMP", "TMPDIR", "HOME",
             "LOCALAPPDATA", "APPDATA", "PROGRAMDATA", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "USERNAME",
             "COMPUTERNAME", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "LANG", "LC_ALL", "TZ",
             "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE"}
_ENV_PASS = ("PERSONALBB_PROFILE", "PERSONALBB_PACKS_DIR", "PERSONALBB_USER_ENV", "PERSONALBB_VAULT")

_lock = threading.RLock()
_proc: subprocess.Popen | None = None  # the child this process started (kept so it is reaped when it exits)


class ServerFailed(RuntimeError):
    """The Jupyter server did not start (the message carries the end of its log)."""


# ------------------------------------------------------------------ paths

def root() -> Path:
    return Path(config.STATE_DIR) / "pbquant"


def work_dir() -> Path:
    return root() / "work"


def jupyter_dir() -> Path:
    return root() / "jupyter"


def _registry() -> Path:
    return jupyter_dir() / "server.json"


def _log_path() -> Path:
    return jupyter_dir() / "logs" / "server.log"


def _guard() -> None:
    """A dev/test worker never runs a server over the real folder (config.guard_profile covers STATE_DIR already;
    this keeps the rule next to the code that writes)."""
    if config.PROFILE in ("dev", "test") and config.inside_real_root(root()):
        raise RuntimeError(f"refusing to use {root()} from a {config.PROFILE} profile")


# ------------------------------------------------------------------ what the child runs with

def pack_installed() -> bool:
    """The pack is in the packs folder (as opposed to importable from the interpreter's own site-packages)."""
    return (packs.pack_dir(PACK) / packs.MARKER).is_file()


def site_paths() -> list[str]:
    """Folders for the child's sys.path, first wins: our lib, the pbquant pack, then every other installed pack in
    dependency order (so notebooks can also use the pricing, plots, bigdata… packs the user installed)."""
    out = [str(LIB_DIR)]
    if not pack_installed():
        return out
    man = packs.manifest()
    order = [PACK] + [p for p in packs._order(man) if p != PACK]
    for pid in order:
        d = packs.pack_dir(pid)
        if (d / packs.MARKER).is_file() and not (d / packs.REMOVING).exists():
            out.append(str(d))
    return out


def child_env(token: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k.upper() in _ENV_KEEP}
    for k in _ENV_PASS:
        if os.environ.get(k):
            env[k] = os.environ[k]
    j = jupyter_dir()
    env.update({
        "PBQUANT_SITE": os.pathsep.join(site_paths()),
        "PERSONALBB_STATE_DIR": str(config.STATE_DIR),
        "PERSONALBB_DATA_DIR": str(config.DATA_DIR),
        "PERSONALBB_PACKS_DIR": str(config.PACKS_DIR),
        "PERSONALBB_MODE": config.MODE,
        "PERSONALBB_URL": f"http://127.0.0.1:{config.PORT}",  # pql and the shell's proxy talk to this worker
        "JUPYTER_CONFIG_DIR": str(j / "config"),
        "JUPYTER_DATA_DIR": str(j / "data"),
        "JUPYTER_RUNTIME_DIR": str(j / "runtime"),
        "IPYTHONDIR": str(j / "ipython"),
        "JUPYTER_TOKEN": token,  # read by jupyter_server's IdentityProvider; never on the command line
        "MPLCONFIGDIR": os.environ.get("MPLCONFIGDIR") or str(Path(config.PACKS_DIR) / packs.manifest()["target"] / "_mplcache"),
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUNBUFFERED": "1",
    })
    if pack_installed():
        pack = packs.pack_dir(PACK)
        env.update({"JUPYTER_PATH": str(pack / "share" / "jupyter"),
                    "JUPYTER_CONFIG_PATH": str(pack / "etc" / "jupyter"),
                    "JUPYTERLAB_DIR": str(pack / "share" / "jupyter" / "lab")})
    return env


def _python_argv() -> list[str]:
    """The interpreter and its flags: isolated when the pack comes from the packs folder (the installed app)."""
    return [sys.executable, "-I"] if pack_installed() else [sys.executable]


def kernel_spec() -> dict:
    return {"argv": [*_python_argv(), str(BOOT), "kernel", "-f", "{connection_file}"],
            "display_name": KERNEL_TITLE, "language": "python", "interrupt_mode": "signal",
            "metadata": {"debugger": True}}


def server_config(port: int) -> dict:
    """jupyter_server_config.json. The token comes from the environment (JUPYTER_TOKEN)."""
    return {
        "ServerApp": {
            "ip": "127.0.0.1", "port": port, "port_retries": 0, "open_browser": False,
            "root_dir": str(work_dir()), "allow_remote_access": False,
            "jpserver_extensions": {"pbquant_ext": True},
            "terminals_enabled": False,  # a shell prompt is not part of the product; code runs in kernels
        },
        "KernelSpecManager": {"allowed_kernelspecs": [KERNEL], "ensure_native_kernel": False},
        "MultiKernelManager": {"default_kernel_name": KERNEL},
        "MappingKernelManager": {"cull_idle_timeout": CULL_IDLE, "cull_interval": 300, "cull_connected": True,
                                 "cull_busy": False},
        "FileContentsManager": {"delete_to_trash": False},  # send2trash would put files in the user's Recycle Bin
        # Published apps: our template (offline, PBQuant skin; see pbq/theme/voila.html.j2). The shell passes ?theme=;
        # a notebook cannot pick another template. Tracebacks are shown: the reader is the author, on their own PC.
        "VoilaConfiguration": {"template": VOILA_TEMPLATE, "theme": "dark", "allow_template_override": "NO",
                               "show_tracebacks": True},
    }


def lab_config() -> dict:
    """jupyter_lab_config.json: no calls home (news, update check), no extension manager, our stylesheet.

    `expose_app_in_browser` publishes JupyterLab's application object as `window.jupyterapp`: the project window (the
    shell page around the JupyterLab frame, same origin) registers the commands of the "Project" menu on it."""
    return {"LabApp": {"custom_css": True, "news_url": None, "check_for_updates_class": "jupyterlab.NeverCheckForUpdate",
                       "extension_manager": "readonly", "expose_app_in_browser": True}}


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def prepare(port: int) -> None:
    """Create the folders and (re)write everything the server reads: config, kernel spec, theme."""
    _guard()
    j = jupyter_dir()
    for d in (work_dir() / "projects", work_dir() / "apps", root() / "meta", j / "runtime", j / "ipython", j / "logs"):
        d.mkdir(parents=True, exist_ok=True)
    _write_json(j / "config" / "jupyter_server_config.json", server_config(port))
    _write_json(j / "config" / "jupyter_lab_config.json", lab_config())
    _write_json(j / "data" / "kernels" / KERNEL / "kernel.json", kernel_spec())
    css = THEME_DIR / "custom.css"
    if css.is_file():
        (j / "config" / "custom").mkdir(parents=True, exist_ok=True)
        shutil.copyfile(css, j / "config" / "custom" / "custom.css")
    overrides = THEME_DIR / "overrides.json"
    if overrides.is_file():
        (j / "config" / "labconfig").mkdir(parents=True, exist_ok=True)
        shutil.copyfile(overrides, j / "config" / "labconfig" / "default_setting_overrides.json")
    # The "Project" menu is declared by a hand-written JupyterLab extension (pbq/theme/labextension): a menu given
    # through the setting overrides is merged twice by JupyterLab 4.6 (a console warning per item, doubled separators).
    ext = j / "data" / "labextensions" / "pbquant"
    shutil.rmtree(ext, ignore_errors=True)
    if (THEME_DIR / "labextension").is_dir():
        shutil.copytree(THEME_DIR / "labextension", ext)
    # Voilà finds templates under <JUPYTER_DATA_DIR>/voila/templates/<name>.
    tpl = j / "data" / "voila" / "templates" / VOILA_TEMPLATE
    (tpl / "static").mkdir(parents=True, exist_ok=True)
    _write_json(tpl / "conf.json", {"base_template": "lab"})
    shutil.copyfile(THEME_DIR / "voila.html.j2", tpl / "index.html.j2")
    if css.is_file():
        shutil.copyfile(css, tpl / "static" / "pbquant.css")
    else:
        (tpl / "static" / "pbquant.css").write_text("", encoding="utf-8")
    widgets_js = THEME_DIR / "labextension" / "static" / "pbqwidgets.js"
    if widgets_js.is_file():
        shutil.copyfile(widgets_js, tpl / "static" / "pbqwidgets.js")
    else:
        (tpl / "static" / "pbqwidgets.js").write_text("", encoding="utf-8")
    # Kernel defaults (plotly skin): IPython runs the files of <IPYTHONDIR>/profile_default/startup at kernel start.
    startup = j / "ipython" / "profile_default" / "startup"
    startup.mkdir(parents=True, exist_ok=True)
    (startup / "00-pbquant.py").write_text(KERNEL_STARTUP, encoding="utf-8")


# ------------------------------------------------------------------ process helpers

def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _alive(pid: int) -> bool:
    if os.name == "nt":
        import ctypes
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
        k32.CloseHandle(h)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def _api(info: dict, path: str, method: str = "GET", timeout: float = 3.0) -> int:
    """HTTP status of a call to the server's own API with its token, or 0 when it does not answer."""
    req = urllib.request.Request(f"http://127.0.0.1:{int(info['port'])}{path}", method=method,
                                 headers={"Authorization": f"token {info['token']}"},
                                 data=b"" if method == "POST" else None)
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=timeout) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except (OSError, ValueError):
        return 0


def _ours(info: dict) -> bool:
    """The process at the registered port answers to the registered token: it is the server we started."""
    return _api(info, "/api/status") == 200


def _load() -> dict | None:
    try:
        info = json.loads(_registry().read_text(encoding="utf-8"))
        if isinstance(info, dict) and {"pid", "port", "token"} <= set(info):
            return info
    except (OSError, ValueError):
        pass
    return None


def _forget() -> None:
    try:
        _registry().unlink()
    except OSError:
        pass


def _kill(pid: int) -> None:
    if not _alive(pid):
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(int(pid)), "/T", "/F"], capture_output=True, timeout=20,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    else:
        import signal
        try:
            os.killpg(int(pid), signal.SIGTERM)
        except OSError:
            pass


def _log_tail(n: int = 12) -> str:
    try:
        lines = _log_path().read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    # the server prints its login URL: never repeat a token
    return "\n".join(re.sub(r"(token=)[A-Za-z0-9_\-]+", r"\1…", ln) for ln in lines[-n:])


def _public(info: dict, state: str) -> dict:
    return {"state": state, "port": int(info["port"]), "pid": int(info["pid"]), "started_at": info.get("started_at"),
            "base": f"http://127.0.0.1:{int(info['port'])}", "cull_idle_timeout": CULL_IDLE}


# ------------------------------------------------------------------ lifecycle

def running() -> dict | None:
    """The registered server when it is ours and answering, else None (a dead registration is dropped)."""
    with _lock:
        info = _load()
        if info is None:
            return None
        if _alive(info["pid"]) and _ours(info):
            return info
        if not _alive(info["pid"]):
            _forget()
        return None


def start() -> dict:
    """Start the server, or return the running one. Raises packs.PackMissing (424) without the pack."""
    global _proc
    with _lock:
        info = running()
        if info:
            return info
        packs.require(PACK)
        stale = _load()
        if stale:  # registered, alive, but not answering to our token: only stop it when it really is our child
            if stale.get("exe") == sys.executable and stale.get("boot") == str(BOOT):
                _kill(stale["pid"])
            _forget()
        port, token = free_port(), secrets.token_urlsafe(32)
        prepare(port)
        log = _log_path()
        if log.is_file() and log.stat().st_size > LOG_MAX:
            os.replace(log, log.with_suffix(".log.1"))
        kw = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {"start_new_session": True}
        argv = [*_python_argv(), str(BOOT), "lab"]
        with open(log, "ab") as fh:
            proc = subprocess.Popen(argv, cwd=str(work_dir()), env=child_env(token), stdin=subprocess.DEVNULL,
                                    stdout=fh, stderr=subprocess.STDOUT, close_fds=True, **kw)
        _proc = proc
        info = {"pid": proc.pid, "port": port, "token": token, "started_at": now_iso(), "exe": sys.executable,
                "boot": str(BOOT)}
        _write_json(_registry(), info)
        deadline = time.monotonic() + START_TIMEOUT
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                _forget()
                raise ServerFailed(f"o servidor do PBQuant encerrou ao iniciar (código {proc.returncode}) / "
                                   f"the PBQuant server exited at start (code {proc.returncode})\n{_log_tail()}")
            if _ours(info):
                # The server answers, but an extension that failed to import only leaves a line in the log: without
                # ours there is no shell (every PBQuant page would be a 404) and no fix for apps that never load.
                if _api(info, SHELL_PROBE, timeout=10.0) != 200:
                    _kill(proc.pid)
                    _forget()
                    raise ServerFailed("o servidor iniciou sem a interface do PBQuant / the server started without "
                                       f"the PBQuant shell\n{_log_tail(40)}")
                return info
            time.sleep(0.25)
        _kill(proc.pid)
        _forget()
        raise ServerFailed(f"o servidor do PBQuant não respondeu em {START_TIMEOUT:g} s / "
                           f"the PBQuant server did not answer within {START_TIMEOUT:g} s\n{_log_tail()}")


def stop() -> dict:
    global _proc
    with _lock:
        info = _load()
        if info is None:
            return {"stopped": False}
        if _alive(info["pid"]) and _ours(info):
            _api(info, "/api/shutdown", "POST", timeout=5.0)  # graceful: shuts the kernels down first
            deadline = time.monotonic() + STOP_TIMEOUT
            while time.monotonic() < deadline and _alive(info["pid"]):
                time.sleep(0.2)
            _kill(info["pid"])
        if _proc is not None and _proc.pid == info["pid"]:
            try:
                _proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        _forget()
        return {"stopped": True, "pid": int(info["pid"])}


def _q(s: str) -> str:
    return urllib.parse.quote(s, safe="")


def link(info: dict, target: str = "home", ident: str | None = None, lang: str | None = None,
         theme: str | None = None) -> str:
    """Deep link into the shell, with the login token. Never log or show the result."""
    if target not in TARGETS:
        raise ValueError(f"target must be one of {list(TARGETS)}")
    if target in ("project", "app"):
        if not isinstance(ident, str) or not _ID.match(ident) or ident.endswith((".", " ")):
            raise ValueError("id inválido / invalid id")
        path = f"/pbquant/{target}/{_q(ident)}"
    else:
        path = {"home": "/pbquant/", "help": "/pbquant/help", "examples": "/pbquant/help/examples"}[target]
    query = [("token", info["token"])]
    if lang in ("pt", "en"):
        query.append(("lang", lang))
    if theme in ("dark", "light"):
        query.append(("theme", theme))
    return f"http://127.0.0.1:{int(info['port'])}{path}?{urllib.parse.urlencode(query)}"


def status() -> dict:
    st = packs.status()
    by_id = {p["id"]: p for p in st["packs"]}
    mine = by_id.get(PACK)
    pack = None
    if mine:
        pack = {"id": PACK, "state": mine["status"], "size_mb": mine["size_mb"], "sources": mine["sources"],
                "requires": [{"id": r, "state": by_id[r]["status"], "size_mb": by_id[r]["size_mb"]}
                             for r in mine["requires"] if r in by_id]}
    info = running()
    counts = {"projects": 0, "apps": 0, "examples": 0}
    try:
        from . import pbq_projects
        counts = pbq_projects.counts()
    except Exception:  # noqa: BLE001 — the status must answer even when the store cannot be read
        pass
    return {"pack": pack, "install_supported": st["install_supported"], "reason": st["reason"],
            "server": _public(info, "up") if info else None, "work_dir": str(work_dir()), "counts": counts}


# ------------------------------------------------------------------ routes

def h_status(q):
    return status()


def h_start(body):
    info = start()
    return {"server": _public(info, "up"), "url": link(info)}


def h_open(body):
    target = str(body.get("target") or "home")
    if target not in TARGETS:
        raise ValueError(f"target must be one of {list(TARGETS)}")
    info = start()
    return {"url": link(info, target, body.get("id"), body.get("lang"), body.get("theme"))}


def h_stop(body):
    return stop()


ROUTES_GET = [(r"^/api/pbq/status$", h_status)]
ROUTES_POST = [(r"^/api/pbq/start$", h_start), (r"^/api/pbq/open$", h_open), (r"^/api/pbq/stop$", h_stop)]
