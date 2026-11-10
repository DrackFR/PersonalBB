"""Diagnostic bundle for support: GET /api/diag returns a zip the user can attach to a bug report.

Contents: the tail of the worker log written by the desktop shell (main.rs: %LOCALAPPDATA%\\PersonalBB\\logs\\
worker.log, rotated to worker.1.log … worker.5.log), /api/status, connector status, provider call statistics
(net.STATS), versions and OS. Everything goes through redact() before it is zipped: the value of every configured
secret, the account session token and the accounts API key are replaced, and so is anything that looks like a
credential (bearer tokens, JWTs, sb_publishable_/sb_secret_ keys, long hex or base64 runs, key=… query parameters).
"""

import io
import json
import platform
import re
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from . import __version__, config, connectors, docviewer, license, native, net, secrets

LOG_DIR = config._local / "PersonalBB" / "logs"
LOG_NAMES = ("worker.1.log", "worker.log")  # oldest first: the tail spans the last rotation
TAIL_LINES = 2000
TAIL_BYTES = 4 * 1024 * 1024  # enough for 2000 long lines without reading a whole 5 MB log twice
MASK = "‹redacted›"
_MIN_SECRET_LEN = 6  # shorter values ("1", "yes") would mask ordinary text

# (pattern, replacement): a group 1 is the label kept in front of the mask, so the reader sees what was removed.
_PATTERNS = [(re.compile(p), r) for p, r in [
    (r"(?i)\b((?:bearer|basic)\s+)[A-Za-z0-9._~+/=\-]{8,}", rf"\1{MASK}"),
    (r"(?i)\b((?:authorization|apikey|api-key|x-api-key|cookie)\s*[:=]\s*)[^\s,;\"']+", rf"\1{MASK}"),
    (r"(?i)([?&;]\s*(?:token|apikey|api_key|key|access_token|refresh_token|password|secret|sig)=)[^&\s\"'#]+",
     rf"\1{MASK}"),
    (r"(?i)(\"(?:token|apikey|api_key|access_token|refresh_token|password|secret|key|value)\"\s*:\s*\")[^\"]+",
     rf"\1{MASK}"),
    (r"\bsb_(?:publishable|secret)_[A-Za-z0-9_\-]+", MASK),
    (r"\beyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]*", MASK),  # JWT
    (r"\b[0-9a-fA-F]{24,}\b", MASK),
    (r"(?<![A-Za-z0-9_\-/\\.])[A-Za-z0-9_\-+/]{40,}={0,2}", MASK),  # long opaque token, not a path segment
]]


def secret_values() -> list[str]:
    """Every credential this worker could hold, longest first so a value never survives as a suffix of another."""
    names = set(config.SECRET_NAMES) | {license.TOKEN_SECRET}
    for c in connectors.CONNECTORS:
        names.update(n for n in [c.get("secret"), *(x.get("secret") for x in c.get("extra", []))] if n)
    values = {license.AUTH_KEY}
    for name in names:
        try:
            values.add(secrets.lookup(name)[0])
        except Exception:  # a broken credential store must not stop the bundle
            continue
    return sorted((v for v in values if v and len(v) >= _MIN_SECRET_LEN), key=len, reverse=True)


def redact(text: str, known: list[str]) -> str:
    for v in known:
        text = text.replace(v, MASK)
    for pattern, repl in _PATTERNS:
        text = pattern.sub(repl, text)
    return text


def log_tail(log_dir: Path = None, lines: int = TAIL_LINES) -> str:
    log_dir = log_dir or LOG_DIR
    out: list[str] = []
    for name in LOG_NAMES:
        p = log_dir / name
        if not p.is_file():
            continue
        with open(p, "rb") as fh:
            size = fh.seek(0, 2)
            fh.seek(max(0, size - TAIL_BYTES))
            chunk = fh.read().decode("utf-8", "replace").splitlines()
        out += chunk[1:] if size > TAIL_BYTES else chunk  # the first line of a mid-file read is partial
    if not out:
        return f"(nenhum log em {log_dir}: o worker só grava log quando iniciado pelo app instalado)\n"
    return "\n".join(out[-lines:]) + "\n"


def versions() -> dict:
    return {"worker": __version__, "python": sys.version, "implementation": platform.python_implementation(),
            "os": platform.platform(), "machine": platform.machine(), "mode": config.MODE,
            "executable": sys.executable, "native_kernels": native.status(),
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def _status() -> dict:
    from . import app  # app imports this module through ROUTE_MODULES; import at call time, not at load
    return app.h_status({})


def _connectors() -> list[dict]:
    """Which secret each connector uses and where it was found, never its value."""
    keep = ("id", "name", "source", "required", "key_origin", "state", "stats")
    return [{k: c.get(k) for k in keep} | {"secret_name": c.get("secret"), "extra": [
        {"secret_name": x.get("secret"), "key_origin": x.get("key_origin")} for x in c.get("extra", [])]}
        for c in connectors.status()]


def _section(fn) -> object:
    try:
        return fn()
    except Exception as e:  # one failing part must not cost the user the rest of the bundle
        return {"error": f"{type(e).__name__}: {e}"}


def bundle(log_dir: Path = None) -> bytes:
    known = secret_values()
    parts = {
        "versions.json": versions(),
        "status.json": _section(_status),
        "connectors.json": _section(_connectors),
        "net_stats.json": _section(lambda: {k: dict(v) for k, v in net.STATS.items()}),
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in parts.items():
            z.writestr(name, redact(json.dumps(data, ensure_ascii=False, indent=2, default=str), known))
        z.writestr("worker.log", redact(str(_section(lambda: log_tail(log_dir))), known))
        z.writestr("LEIA-ME.txt", README)
    return buf.getvalue()


README = """Pacote de diagnóstico do PersonalBB / PersonalBB diagnostic bundle.

versions.json   versões do worker, do Python e do sistema operacional
status.json     /api/status (modo, pastas, contagens do banco local)
connectors.json estado dos conectores: só a origem de cada chave, nunca o valor
net_stats.json  chamadas, erros e circuito por provedor desde que o worker iniciou
worker.log      últimas linhas do log do worker (e do log anterior à última rotação)

Chaves, tokens de sessão e trechos com cara de credencial foram substituídos por ‹redacted›.
Confira o conteúdo antes de enviar.
"""


def h_diag(q):
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return docviewer.Raw(bundle(), "application/zip",
                         {"Content-Disposition": f'attachment; filename="personalbb-diag-{stamp}.zip"',
                          "Cache-Control": "no-store"})


ROUTES_GET = [
    (r"^/api/diag$", h_diag),
]
