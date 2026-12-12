"""Document viewer: filings fetched from the regulator, kept byte-for-byte and served inside the terminal.

Each document is stored once under its SHA-256 (DATA_DIR/docs/<sha>.<ext>), so what is shown is exactly
what was downloaded — the "as filed" stamp prints that fingerprint, the fetch time and, when the regulator
later serves different bytes for the same link, both fingerprints. Only regulator / central-bank hosts are fetched
(the worker never becomes a general proxy), and HTML is served with a sandbox CSP so a filing cannot run
script in the terminal's origin.
"""

import hashlib
import json
import time
import urllib.parse
from dataclasses import dataclass, field

from . import ai_exposure, config, store
from .net import get_bytes, now_iso

HOSTS = {"www.rad.cvm.gov.br": "CVM", "rad.cvm.gov.br": "CVM", "fnet.bmfbovespa.com.br": "B3 Fundos.NET", "www.sec.gov": "SEC EDGAR", "sec.gov": "SEC EDGAR",
         "www.bcb.gov.br": "Banco Central do Brasil", "www.federalreserve.gov": "Federal Reserve",
         "www.ecb.europa.eu": "ECB", "www.bankofengland.co.uk": "Bank of England", "www.boj.or.jp": "Bank of Japan",
         # REGS: official documents of the regulators it follows (net source "Regulatory feeds": the REGS switch in
         # SOURCES covers them; CVM's legislation site keeps the CVM source)
         "conteudo.cvm.gov.br": "CVM", **{h: "Regulatory feeds" for h in (
             "www.govinfo.gov", "www2.susep.gov.br", "previc.bnweb.org", "www.esma.europa.eu", "www.eba.europa.eu",
             "www.eiopa.europa.eu", "finance.ec.europa.eu", "www.bankingsupervision.europa.eu", "www.fca.org.uk",
             "www.bis.org", "www.fsb.org", "www.iosco.org", "www.cftc.gov", "www.occ.gov", "www.fdic.gov",
             "www.fincen.gov", "brdr.hkma.gov.hk", "asic.gov.au", "www.asic.gov.au", "download.asic.gov.au",
             "www.apra.gov.au", "www.fsa.go.jp",
             "www.ifrs.org")}}
MAX_BYTES = 40 * 1024 * 1024
KINDS = {"pdf": "application/pdf", "html": "text/html; charset=utf-8", "zip": "application/zip",
         "xml": "application/xml", "txt": "text/plain; charset=utf-8", "bin": "application/octet-stream"}


@dataclass
class Raw:
    """A non-JSON response (the handler sends body and headers as they are)."""
    body: bytes
    content_type: str
    headers: dict = field(default_factory=dict)


def source_of(url: str) -> str:
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" or u.hostname not in HOSTS:
        raise ValueError("só documentos da CVM, SEC, Banco Central, Fed, BCE, BoE, BoJ e dos reguladores do REGS abrem no visualizador / "
                         "only CVM, SEC, Banco Central, Fed, ECB, BoE, BoJ and REGS regulator documents open in the viewer")
    return HOSTS[u.hostname]


def sniff(data: bytes) -> str:
    head = data[:512].lstrip().lower()
    if data[:5] == b"%PDF-":
        return "pdf"
    if data[:2] == b"PK":
        return "zip"
    if head.startswith((b"<!doctype html", b"<html")) or b"<html" in head or b"<body" in head:
        return "html"
    if head.startswith(b"<?xml"):
        return "xml"
    try:
        data[:4096].decode("utf-8")
        return "txt"
    except UnicodeDecodeError:
        return "bin"


def _folder():
    p = config.DATA_DIR / "docs"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _download(url: str, src: str) -> bytes:
    headers = {}
    if src == "SEC EDGAR":
        from .sources.edgar import _headers  # SEC requires a contact User-Agent
        headers = _headers()
    data = get_bytes(url, src, timeout=90, headers=headers)
    if src == "B3 Fundos.NET":
        from .sources import fnet
        data = fnet.unwrap(data)
    if len(data) > MAX_BYTES:
        raise ValueError(f"documento grande demais ({len(data) // 1_048_576} MB) / document too large ({len(data) // 1_048_576} MB)")
    return data


def fetch_transient(url: str) -> tuple[dict, bytes]:
    """(stamp, bytes) of a document downloaded now and kept nowhere: no viewer cache read (so no cache hit and no
    timing trace of the user's history), no file, no 'doc:' stamp. For the assistant and the MCP bridge without the
    user's permission (ai_exposure.history_free)."""
    src = source_of(url)
    data = _download(url, src)
    return {"url": url, "source": src, "sha256": hashlib.sha256(data).hexdigest(), "kind": sniff(data),
            "size": len(data), "transient": True}, data


def fetch(url: str, refresh: bool = False) -> dict:
    """Stamp for a document link, downloading it the first time (or on refresh). A call made for the model without
    the user's permission (ai_exposure.history_free) neither reads nor writes the cache and the history."""
    if ai_exposure.history_free():
        return fetch_transient(url)[0]
    src = source_of(url)
    key = f"doc:{url}"
    prev = json.loads(store.kv_get(key) or "null")
    if prev and not refresh and (_folder() / f"{prev['sha256']}.{prev['kind']}").exists():
        return prev
    data = _download(url, src)
    sha = hashlib.sha256(data).hexdigest()
    kind = sniff(data)
    path = _folder() / f"{sha}.{kind}"
    if not path.exists():
        path.write_bytes(data)
    stamp = {"url": url, "source": src, "sha256": sha, "kind": kind, "size": len(data),
             "fetched_at": prev["fetched_at"] if prev and prev["sha256"] == sha else now_iso(),
             "checked_at": now_iso(), "first_sha256": (prev or {}).get("first_sha256") or (prev or {}).get("sha256") or sha}
    stamp["changed"] = stamp["first_sha256"] != sha
    store.kv_set(key, json.dumps(stamp))
    return stamp


def h_doc(q):
    url = q.get("url") or ""
    return fetch(url, refresh=q.get("refresh") == "1")


def h_raw(q, sha, kind):
    if kind not in KINDS:
        raise ValueError("tipo inválido / invalid type")
    path = _folder() / f"{sha}.{kind}"
    if not path.exists():
        raise LookupError("documento não está no cache — abra-o pelo visualizador / document is not in the cache — open it from the viewer")
    data = path.read_bytes()
    headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=31536000, immutable",
               "Content-Disposition": f'inline; filename="{sha[:12]}.{kind}"'}
    if kind in ("html", "xml"):  # XML may be XHTML/SVG with script: same sandbox as HTML
        base = (q.get("base") or "").replace('"', "") if kind == "html" else ""
        if base:
            try:
                source_of(base)
                data = data.replace(b"<head>", f'<head><base href="{base}">'.encode(), 1) if b"<head>" in data[:4096] \
                    else f'<base href="{base}">'.encode() + data
            except ValueError:
                pass
        # No script, no forms, no plugins: images and inline styles only.
        headers["Content-Security-Policy"] = "sandbox; default-src 'none'; img-src https: data:; style-src 'unsafe-inline' https:; font-src https: data:"
    return Raw(data, KINDS[kind], headers)


def h_text(q):
    """GET /api/doc/text?url= : the same document as readable paragraphs (DOCV), with the viewer's stamp. The text is
    parsed by docsearch/doctext; url may also be copom:<ata|comunicado>:<n> or report:<id> (no stamp)."""
    from . import docsearch
    return docsearch.text(q.get("url") or "", refresh=q.get("refresh") == "1")


ROUTES_GET = [
    (r"^/api/doc$", h_doc),
    (r"^/api/doc/text$", h_text),
    (r"^/api/doc/raw/([0-9a-f]{64})\.([a-z]+)$", h_raw),
]
