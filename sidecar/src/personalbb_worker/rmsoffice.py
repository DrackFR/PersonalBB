"""RMS-2b: research documents in and out of Office, e-mail and the file system (docs/rms.md, "rmsoffice.py").

In:  .docx .pptx .xlsx (zip + xml.etree), .eml (stdlib email), .mht/.mhtml (OneNote / Word web archives), .html, .pdf
     (pdftext through doctext), .md .txt .csv  ->  markdown body + plain text + metadata (`extract`); `import_files`
     turns them into rms documents (dedupe by the SHA-256 of the file, original kept as an attachment); the inbox
     folder (`config.STATE_DIR/rms/inbox`) is scanned by `inbox_scan`.
Out: `export_doc` renders a document as .docx (built with zipfile), .md, .html or .txt; `GET /api/rms/xl` gives
     one custom field value as plain text for Excel (WEBSERVICE / excel/PersonalBB_RMS.bas).

Stdlib only. Office files are untrusted input: the zip is capped (entries, total uncompressed size) and XML with a
DOCTYPE / entity declaration is refused (no entity expansion, no external DTD).

Two ways in: `POST /api/rms/office {op: "import"}` with base64 files (JSON, several at once), and the raw body
`POST /api/rms/upload` (app.py inline route, X-Filename = URL-encoded name; `?doc_id=` attaches instead of importing)
handled by `upload()` — no base64 overhead, the body spooled to disk while it arrives.
"""

import base64
import csv
import email
import email.policy
import email.utils
import hashlib
import io
import json
import mimetypes
import os
import re
import shutil
import time
import urllib.parse
import zipfile
from datetime import date
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape as _esc

from . import config, doctext, rms, store
from .docviewer import Raw
from .net import now_iso

# ---------------------------------------------------------------- limits

MAX_FILE = 60 * 1024 * 1024  # one imported file
MAX_UNZIPPED = 100 * 1024 * 1024  # total uncompressed size of an Office zip
MAX_ENTRY = 40 * 1024 * 1024  # one zip member
MAX_ENTRIES = 5000
MAX_ROWS = 200  # xlsx rows per sheet
MAX_CSV_ROWS = 500
MAX_COLS = 40
MAX_BODY = 900_000
MAX_ATTACH = 20  # attachments taken from one e-mail
MAX_FILES = 40  # per request
NEEDS_SAVE_AS = {
    ".msg": "arquivo .msg: no Outlook use Arquivo > Salvar como > .eml (ou arraste o e-mail para uma pasta) / "
            ".msg file: in Outlook use File > Save As > .eml (or drag the e-mail into a folder)",
    ".doc": "formato .doc antigo: salve como .docx no Word / old .doc format: save it as .docx in Word",
    ".xls": "formato .xls antigo: salve como .xlsx no Excel / old .xls format: save it as .xlsx in Excel",
    ".ppt": "formato .ppt antigo: salve como .pptx no PowerPoint / old .ppt format: save it as .pptx in PowerPoint",
    ".one": "arquivo .one: no OneNote exporte a página como Página da Web de arquivo único (.mht) ou .docx / "
            ".one file: in OneNote export the page as Single File Web Page (.mht) or .docx",
}
SUPPORTED = (".docx", ".eml", ".mht", ".mhtml", ".html", ".htm", ".pdf", ".pptx", ".xlsx", ".md", ".markdown", ".txt",
             ".csv")

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PR = "{http://schemas.openxmlformats.org/package/2006/relationships}"
S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
DC = "{http://purl.org/dc/elements/1.1/}"
DCT = "{http://purl.org/dc/terms/}"


# ---------------------------------------------------------------- safe zip / xml

class _Zip:
    """A zip opened with limits: entry count, declared total size and a running budget on what is really read."""

    def __init__(self, data: bytes):
        try:
            self.z = zipfile.ZipFile(io.BytesIO(data))
        except (zipfile.BadZipFile, ValueError, NotImplementedError) as e:
            raise ValueError(f"arquivo ilegível (não é um pacote Office válido) / unreadable file (not a valid Office "
                             f"package): {e}") from None
        infos = self.z.infolist()
        if len(infos) > MAX_ENTRIES or sum(i.file_size for i in infos) > MAX_UNZIPPED:
            raise ValueError("pacote grande demais ou suspeito (zip bomb) / package too large or suspicious (zip bomb)")
        self.names = {i.filename for i in infos}
        self.budget = MAX_UNZIPPED

    def has(self, name: str) -> bool:
        return name in self.names

    def read(self, name: str) -> bytes:
        try:
            with self.z.open(name) as f:
                d = f.read(min(MAX_ENTRY, self.budget) + 1)
        except KeyError:
            raise ValueError(f"parte ausente no arquivo / missing part: {name}") from None
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError, OSError) as e:
            raise ValueError(f"arquivo ilegível / unreadable file: {e}") from None
        if len(d) > min(MAX_ENTRY, self.budget):
            raise ValueError("pacote grande demais ou suspeito (zip bomb) / package too large or suspicious (zip bomb)")
        self.budget -= len(d)
        return d

    def xml(self, name: str, optional: bool = False):
        if optional and name not in self.names:
            return None
        return parse_xml(self.read(name))


def parse_xml(data: bytes):
    """ElementTree root of untrusted XML; a DOCTYPE or ENTITY declaration (entity expansion) is refused."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        raise ValueError("XML em UTF-16 não suportado / UTF-16 XML not supported")
    if re.search(rb"<!\s*(?:DOCTYPE|ENTITY)", data[:200000], re.I):
        raise ValueError("XML com DOCTYPE/ENTITY recusado (segurança) / XML with DOCTYPE/ENTITY refused (security)")
    try:
        return ET.fromstring(data)
    except ET.ParseError as e:
        raise ValueError(f"XML inválido / invalid XML: {e}") from None


def _rels(z: _Zip, part: str) -> dict:
    """{rId: (type tail, target)} of the relationships file of a part."""
    d, n = part.rsplit("/", 1) if "/" in part else ("", part)
    path = f"{d}/_rels/{n}.rels" if d else f"_rels/{n}.rels"
    root = z.xml(path, optional=True)
    out = {}
    if root is not None:
        for r in root.iter(PR + "Relationship"):
            out[r.get("Id")] = (r.get("Type", "").rsplit("/", 1)[-1], r.get("Target", ""), r.get("TargetMode"))
    return out


def _resolve(base: str, target: str) -> str:
    if target.startswith("/"):
        return target.lstrip("/")
    parts = base.rsplit("/", 1)[0].split("/") if "/" in base else []
    for seg in target.split("/"):
        if seg == "..":
            if parts:
                parts.pop()
        elif seg and seg != ".":
            parts.append(seg)
    return "/".join(parts)


# ---------------------------------------------------------------- markdown helpers

def _cell(s) -> str:
    return re.sub(r"\s+", " ", str(s if s is not None else "")).strip().replace("|", "\\|")


def table_md(rows: list[list]) -> str:
    rows = [[_cell(c) for c in r] for r in rows]
    rows = [r for r in rows if any(r)]
    if not rows:
        return ""
    n = max(len(r) for r in rows)
    rows = [r + [""] * (n - len(r)) for r in rows]
    out = ["| " + " | ".join(rows[0]) + " |", "|" + "|".join([" --- "] * n) + "|"]
    out += ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return "\n".join(out)


_BAD_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")


def _fmt_runs(segs: list) -> str:
    """[(text, bold, italic, href)] → markdown; adjacent segments with the same format are merged, the spaces stay
    outside the emphasis markers."""
    merged: list[list] = []
    for t, b, i, h in segs:
        if not t:
            continue
        if merged and merged[-1][1:] == [b, i, h]:
            merged[-1][0] += t
        else:
            merged.append([t, b, i, h])
    out = []
    for t, b, i, h in merged:
        core = t.strip()
        if not core:
            out.append(t if not out or not out[-1].endswith(" ") else "")
            continue
        lead, trail = t[:len(t) - len(t.lstrip())], t[len(t.rstrip()):]
        if b and i:
            core = f"***{core}***"
        elif b:
            core = f"**{core}**"
        elif i:
            core = f"*{core}*"
        if h:
            core = f"[{core}]({h})"
        out.append(lead + core + trail)
    return re.sub(r"[ \t]+", " ", "".join(out)).strip()


def _first_heading(md: str) -> str | None:
    m = re.search(r"^#{1,6}[ \t]+(.+?)[ \t#]*$", md, re.M)
    return m.group(1).strip() if m else None


def _stem(name: str) -> str:
    s = Path(str(name).replace("\\", "/")).stem.strip()
    return re.sub(r"[_]+", " ", s) or "Documento / Document"


def _iso(d) -> str | None:
    try:
        return d.date().isoformat() if hasattr(d, "date") else date.fromisoformat(str(d)[:10]).isoformat()
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- markdown block parser (export, plain text)

_LI = re.compile(r"^(\s*)([-*+]|\d+[.)])\s+(.*)$")
_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_HR = re.compile(r"^\s*([-*_])(?:\s*\1){2,}\s*$")


def _split_row(ln: str) -> list[str]:
    s = ln.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    cells = re.split(r"(?<!\\)\|", s)
    return [c.replace("\\|", "|").strip() for c in cells]


def md_blocks(md: str) -> list[tuple]:
    """Markdown-lite → [("h", level, text) | ("p", text) | ("li", ordered, depth, text) | ("table", rows) |
    ("code", lines) | ("quote", text) | ("hr",)]."""
    lines = md.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ").split("\n")
    out: list[tuple] = []
    para: list[str] = []

    def flush():
        if para:
            out.append(("p", " ".join(para)))
            para.clear()

    i, n = 0, len(lines)
    while i < n:
        ln = lines[i]
        s = ln.strip()
        if s.startswith("```"):
            flush()
            i += 1
            code = []
            while i < n and not lines[i].strip().startswith("```"):
                code.append(lines[i])
                i += 1
            i += 1
            out.append(("code", code))
            continue
        if not s:
            flush()
            i += 1
            continue
        m = re.match(r"^(#{1,6})[ \t]+(.*?)[ \t]*#*[ \t]*$", s)
        if m:
            flush()
            out.append(("h", len(m.group(1)), m.group(2)))
            i += 1
            continue
        if _HR.match(s):
            flush()
            out.append(("hr",))
            i += 1
            continue
        if "|" in s and i + 1 < n and _SEP.match(lines[i + 1]) and "|" in lines[i + 1] + s:
            flush()
            rows = [_split_row(ln)]
            i += 2
            while i < n and lines[i].strip() and "|" in lines[i]:
                rows.append(_split_row(lines[i]))
                i += 1
            out.append(("table", rows))
            continue
        m = _LI.match(ln)
        if m:
            flush()
            out.append(("li", m.group(2)[0].isdigit(), min(len(m.group(1)) // 2, 6), m.group(3).strip()))
            i += 1
            continue
        if s.startswith(">"):
            flush()
            out.append(("quote", s.lstrip("> ").strip()))
            i += 1
            continue
        para.append(s)
        i += 1
    flush()
    return out


_INL = re.compile(r"\*\*\*(.+?)\*\*\*|\*\*(.+?)\*\*|(?<![\*\w])\*(?!\s)(.+?)(?<![\s\*])\*(?![\*\w])|`([^`]+)`"
                  r"|\[([^\]]+)\]\(([^)\s]+)\)")


def inline(text: str, b: bool = False, i: bool = False, href: str | None = None) -> list[tuple]:
    """Inline markdown → [(text, bold, italic, code, href)]."""
    out: list[tuple] = []
    pos = 0
    for m in _INL.finditer(text):
        if m.start() > pos:
            out.append((text[pos:m.start()], b, i, False, href))
        if m.group(1) is not None:
            out += inline(m.group(1), True, True, href)
        elif m.group(2) is not None:
            out += inline(m.group(2), True, i, href)
        elif m.group(3) is not None:
            out += inline(m.group(3), b, True, href)
        elif m.group(4) is not None:
            out.append((m.group(4), b, i, True, href))
        else:
            out += inline(m.group(5), b, i, m.group(6))
        pos = m.end()
    if pos < len(text):
        out.append((text[pos:], b, i, False, href))
    return out


def _plain_inline(text: str) -> str:
    return "".join(r[0] for r in inline(text))


def plain_text(md: str) -> str:
    """Markdown → plain text (headings and paragraphs on their own lines, list items with "- ", table rows tab-separated)."""
    out = []
    for blk in md_blocks(md):
        k = blk[0]
        if k == "h":
            out += [_plain_inline(blk[2]), ""]
        elif k == "p":
            out += [_plain_inline(blk[1]), ""]
        elif k == "li":
            out.append("  " * blk[2] + ("1. " if blk[1] else "- ") + _plain_inline(blk[3]))
        elif k == "table":
            out += ["\t".join(_plain_inline(c) for c in r) for r in blk[1]] + [""]
        elif k == "code":
            out += blk[1] + [""]
        elif k == "quote":
            out += [_plain_inline(blk[1]), ""]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


# ---------------------------------------------------------------- HTML → markdown

class _HtmlMd(HTMLParser):
    SKIP = {"script", "style", "head", "title", "svg", "noscript", "template"}
    BLOCK = {"p", "div", "section", "article", "header", "footer", "aside", "main", "nav", "form", "address",
             "figure", "figcaption", "dl", "dt", "dd", "center", "fieldset"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.buf: list[str] = []
        self.skip = 0
        self.lists: list[list] = []  # [ordered, counter]
        self.prefix = ""  # list-item prefix waiting for the first text
        self.href: list[str | None] = []
        self.pre = 0
        self.head = 0
        self.bq = 0
        self.tdepth = 0
        self.rows: list[list] = []
        self.row: list | None = None
        self.cell_save: list | None = None
        self.title = ""
        self._in_title = False

    # -- output helpers
    def _text(self) -> str:
        s = "".join(self.buf)
        self.buf = []
        if self.pre:
            return s.strip("\n")
        s = s.replace("\xa0", " ")
        s = re.sub(r"[ \t\r\f\v]+", " ", s)
        s = re.sub(r" ?\n ?", "\n", s)
        s = re.sub(r"\*\*\*\*|\*\*\s+\*\*|(?<!\*)\*\s+\*(?!\*)", " ", s)
        return s.strip()

    def flush(self, blank: bool = True) -> None:
        t = self._text()
        if not t:
            return
        pre = self.prefix
        item = bool(pre)
        self.prefix = ""
        if self.bq and not pre:
            pre = "> "
        lines = t.split("\n")
        for k, ln in enumerate(lines):
            self.out.append((pre if k == 0 else "") + ln.strip())
        if blank and not item:
            self.out.append("")

    def _end_cell(self) -> None:
        if self.cell_save is not None:
            cell = self._text()
            self.buf = self.cell_save
            self.cell_save = None
            if self.row is not None:
                self.row.append(cell)

    def blank(self) -> None:
        if self.out and self.out[-1] != "":
            self.out.append("")

    # -- parser events
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in self.SKIP:
            self.skip += 1
            if tag == "title":
                self._in_title = True
            return
        if self.skip:
            return
        if self.tdepth and tag not in ("table", "tr", "td", "th", "br", "b", "strong", "i", "em", "a", "p", "div",
                                       "span", "li", "ul", "ol"):
            return
        if tag == "table":
            if self.tdepth == 0:
                self.flush()
                self.rows, self.row = [], None
            self.tdepth += 1
        elif tag == "tr" and self.tdepth == 1:
            self._end_cell()
            if self.row:
                self.rows.append(self.row)
            self.row = []
        elif tag in ("td", "th") and self.tdepth == 1:
            self._end_cell()
            if self.row is None:
                self.row = []
            self.cell_save, self.buf = self.buf, []
        elif tag in ("td", "th", "tr") and self.tdepth > 1:
            self.buf.append(" ")
        elif tag == "br":
            if self.tdepth:
                self.buf.append(" ")
            elif self.pre:
                self.buf.append("\n")
            else:
                self.flush(False)
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.flush()
            self.head = int(tag[1])
            self.buf.append("#" * self.head + " ")
        elif tag in ("ul", "ol"):
            self.flush()
            self.lists.append([tag == "ol", 0])
        elif tag == "li":
            self.flush(False)
            if not self.lists:
                self.lists.append([False, 0])
            top = self.lists[-1]
            top[1] += 1
            self.prefix = "  " * (len(self.lists) - 1) + (f"{top[1]}. " if top[0] else "- ")
        elif tag in ("b", "strong") and not self.head and not self.pre:
            self.buf.append("**")
        elif tag in ("i", "em") and not self.head and not self.pre:
            self.buf.append("*")
        elif tag == "a":
            self.href.append(a.get("href"))
            self.buf.append("[")
        elif tag == "pre":
            self.flush()
            self.pre += 1
        elif tag == "blockquote":
            self.flush()
            self.bq += 1
        elif tag == "hr":
            self.flush()
            self.out += ["---", ""]
        elif tag in self.BLOCK and not self.tdepth:
            self.flush()
        elif tag == "img" and a.get("alt"):
            self.buf.append(a["alt"])

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
            if tag == "title":
                self._in_title = False
            return
        if self.skip:
            return
        if tag in ("td", "th") and self.tdepth == 1:
            self._end_cell()
        elif tag == "tr" and self.tdepth == 1:
            self._end_cell()
            if self.row is not None:
                self.rows.append(self.row)
            self.row = None
        elif tag == "table" and self.tdepth:
            self.tdepth -= 1
            if self.tdepth == 0:
                self._end_cell()
                if self.row:
                    self.rows.append(self.row)
                    self.row = None
                t = table_md(self.rows)
                if t:
                    self.blank()
                    self.out += t.split("\n") + [""]
                self.rows = []
        elif self.tdepth > 1:
            return
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.flush()
            self.head = 0
        elif tag in ("ul", "ol"):
            self.flush()
            if self.lists:
                self.lists.pop()
            if not self.lists:
                self.blank()
        elif tag == "li":
            self.flush(False)
        elif tag in ("b", "strong") and not self.head and not self.pre:
            self.buf.append("**")
        elif tag in ("i", "em") and not self.head and not self.pre:
            self.buf.append("*")
        elif tag == "a":
            h = self.href.pop() if self.href else None
            if h and re.match(r"(?i)(https?://|mailto:)", h):
                self.buf.append(f"]({h.strip()})")
            else:
                # not a usable link: drop the brackets again
                for k in range(len(self.buf) - 1, -1, -1):
                    if self.buf[k] == "[":
                        del self.buf[k]
                        break
        elif tag == "pre":
            t = self._text()
            self.pre = max(0, self.pre - 1)
            if t:
                self.out += ["```"] + t.split("\n") + ["```", ""]
        elif tag == "blockquote":
            self.flush()
            self.bq = max(0, self.bq - 1)
        elif tag in self.BLOCK or tag == "p":
            self.flush()

    def handle_data(self, data):
        if self._in_title:
            self.title += data
            return
        if self.skip:
            return
        self.buf.append(data if self.pre else re.sub(r"\s+", " ", data))

    def result(self) -> str:
        self.flush()
        if self.rows and self.tdepth:
            t = table_md(self.rows)
            if t:
                self.out += t.split("\n") + [""]
        return re.sub(r"\n{3,}", "\n\n", "\n".join(self.out)).strip()


def html_to_md(html_text: str) -> tuple[str, str]:
    """(markdown, <title>) of an HTML string."""
    p = _HtmlMd()
    try:
        p.feed(html_text)
        p.close()
    except Exception:  # noqa: BLE001 — broken markup: take what was read
        pass
    return p.result(), re.sub(r"\s+", " ", p.title).strip()


# ---------------------------------------------------------------- format readers

def _result(title, body, doc_date=None, owner=None, doc_type=None, attachments=None, meta=None, fallback=""):
    body = _BAD_XML.sub("", body or "")[:MAX_BODY].strip()
    title = re.sub(r"\s+", " ", title or "").strip() or _first_heading(body) or _stem(fallback)
    return {"title": title[:300], "body": body, "text": plain_text(body), "doc_date": doc_date, "owner": owner,
            "doc_type": doc_type, "attachments": attachments or [], "meta": meta or {}}


def _core(z: _Zip) -> dict:
    root = z.xml("docProps/core.xml", optional=True)
    if root is None:
        return {}
    g = lambda tag: (root.findtext(tag) or "").strip()  # noqa: E731
    return {"title": g(DC + "title"), "creator": g(DC + "creator"), "created": g(DCT + "created")[:10] or None,
            "modified": g(DCT + "modified")[:10] or None}


# --- docx

def _styles_map(z: _Zip) -> dict:
    root = z.xml("word/styles.xml", optional=True)
    out = {}
    if root is not None:
        for st in root.iter(W + "style"):
            n = st.find(W + "name")
            out[st.get(W + "styleId")] = (n.get(W + "val") if n is not None else "").lower()
    return out


def _numbering_map(z: _Zip) -> dict:
    """{numId: {ilvl: numFmt}}"""
    root = z.xml("word/numbering.xml", optional=True)
    if root is None:
        return {}
    abstract = {}
    for an in root.iter(W + "abstractNum"):
        abstract[an.get(W + "abstractNumId")] = {
            int(lv.get(W + "ilvl", "0")): (lv.find(W + "numFmt").get(W + "val") if lv.find(W + "numFmt") is not None else "bullet")
            for lv in an.findall(W + "lvl")}
    out = {}
    for num in root.iter(W + "num"):
        ref = num.find(W + "abstractNumId")
        if ref is not None:
            out[num.get(W + "numId")] = abstract.get(ref.get(W + "val"), {})
    return out


def _docx_runs(p, rels: dict, heading: bool) -> list:
    segs: list = []

    def run(r, href=None):
        pr = r.find(W + "rPr")
        b = i = False
        if pr is not None:
            for tag in ("b", "i"):
                e = pr.find(W + tag)
                on = e is not None and e.get(W + "val", "1").lower() not in ("0", "false", "off")
                if tag == "b":
                    b = on
                else:
                    i = on
        if heading:
            b = i = False
        txt = []
        for c in r:
            if c.tag == W + "t":
                txt.append(c.text or "")
            elif c.tag in (W + "tab", W + "br", W + "cr", W + "noBreakHyphen"):
                txt.append(" " if c.tag != W + "noBreakHyphen" else "-")
        if txt:
            segs.append(("".join(txt), b, i, href))

    def walk(parent, href=None):
        for c in parent:
            if c.tag == W + "r":
                run(c, href)
            elif c.tag == W + "hyperlink":
                h = None
                rid = c.get(R + "id")
                if rid in rels and rels[rid][2] == "External" and re.match(r"(?i)(https?://|mailto:)", rels[rid][1]):
                    h = rels[rid][1]
                walk(c, h)
            elif c.tag in (W + "ins", W + "smartTag", W + "sdt", W + "sdtContent", W + "fldSimple"):
                walk(c, href)

    walk(p)
    return segs


def _docx_para(p, ctx) -> tuple[str, str] | None:
    """(kind, markdown) of a w:p: kind 'title' | 'h' | 'li' | 'p'."""
    ppr = p.find(W + "pPr")
    sid = ""
    numid, ilvl = None, 0
    if ppr is not None:
        ps = ppr.find(W + "pStyle")
        sid = ps.get(W + "val", "") if ps is not None else ""
        npr = ppr.find(W + "numPr")
        if npr is not None:
            ni, il = npr.find(W + "numId"), npr.find(W + "ilvl")
            numid = ni.get(W + "val") if ni is not None else None
            ilvl = int(il.get(W + "val", "0")) if il is not None else 0
    name = ctx["styles"].get(sid, "") or sid.lower()
    level = 0
    m = re.match(r"^(?:heading|t[ií]tulo)\s*(\d)$", name) or re.match(r"^heading(\d)$", sid.lower())
    if m:
        level = min(int(m.group(1)), 6)
    is_title = name == "title" or sid.lower() == "title"
    segs = _docx_runs(p, ctx["rels"], bool(level or is_title))
    text = _fmt_runs(segs)
    if not text:
        return None
    if is_title:
        return "title", text
    if level:
        return "h", "#" * level + " " + text
    if numid not in (None, "0"):
        fmt = ctx["numbering"].get(numid, {}).get(ilvl, "bullet")
        if fmt != "none":
            return "li", "  " * min(ilvl, 6) + ("1. " if fmt != "bullet" else "- ") + text
    elif re.match(r"^list (bullet|number|paragraph)", name) or re.match(r"(?i)^list(bullet|number)", sid):
        return "li", ("1. " if "number" in name or "Number" in sid else "- ") + text
    return "p", text


def _docx_table(tbl, ctx) -> str:
    rows = []
    for tr in tbl.findall(W + "tr"):
        cells = []
        for tc in tr.findall(W + "tc"):
            parts = []
            for p in tc.iter(W + "p"):
                t = _fmt_runs(_docx_runs(p, ctx["rels"], False))
                if t:
                    parts.append(t)
            cells.append(" ".join(parts))
        rows.append(cells)
    return table_md(rows)


def _docx(name: str, data: bytes) -> dict:
    z = _Zip(data)
    if not z.has("word/document.xml"):
        raise ValueError("não é um .docx (word/document.xml ausente) / not a .docx (word/document.xml missing)")
    root = z.xml("word/document.xml")
    ctx = {"styles": _styles_map(z), "numbering": _numbering_map(z), "rels": _rels(z, "word/document.xml")}
    body = root.find(W + "body")
    items: list[tuple[str, str]] = []
    title = None

    def blocks(parent):
        nonlocal title
        for c in parent:
            if c.tag == W + "p":
                r = _docx_para(c, ctx)
                if r:
                    if r[0] == "title":
                        title = title or r[1]
                    else:
                        items.append(r)
            elif c.tag == W + "tbl":
                t = _docx_table(c, ctx)
                if t:
                    items.append(("p", t))
            elif c.tag in (W + "sdt", W + "sdtContent"):
                blocks(c)

    if body is not None:
        blocks(body)
    md = ""
    for k, (kind, text) in enumerate(items):
        if k:
            md += "\n" if kind == "li" and items[k - 1][0] == "li" else "\n\n"
        md += text
    core = _core(z)
    return _result(title or core.get("title"), md, core.get("created") or core.get("modified"), core.get("creator") or None,
                   meta={"format": "docx", "paragraphs": len(items)}, fallback=name)


# --- pptx

def _a_text(p) -> str:
    out = []
    for e in p.iter():
        if e.tag == A + "t":
            out.append(e.text or "")
        elif e.tag == A + "br":
            out.append(" ")
    return re.sub(r"\s+", " ", "".join(out)).strip()


def _pptx(name: str, data: bytes) -> dict:
    z = _Zip(data)
    pres = "ppt/presentation.xml"
    if not z.has(pres):
        raise ValueError("não é um .pptx / not a .pptx")
    prels = _rels(z, pres)
    root = z.xml(pres)
    order = []
    for sid in root.iter(P + "sldId"):
        rid = sid.get(R + "id")
        if rid in prels:
            order.append(_resolve(pres, prels[rid][1]))
    if not order:
        order = sorted((n for n in z.names if re.match(r"ppt/slides/slide\d+\.xml$", n)),
                       key=lambda n: int(re.findall(r"\d+", n)[-1]))
    parts, first_title = [], None
    for k, sp_name in enumerate(order[:300], 1):
        if not z.has(sp_name):
            continue
        sroot = z.xml(sp_name)
        title, lines, notes = None, [], ""
        for e in sroot.iter():
            if e.tag == P + "sp":
                ph = e.find(f".//{P}nvPr/{P}ph")
                ptype = ph.get("type", "body") if ph is not None else ""
                tb = e.find(P + "txBody")
                if tb is None:
                    continue
                paras = [(int((pp.find(A + "pPr").get("lvl", "0") if pp.find(A + "pPr") is not None else "0") or 0), _a_text(pp))
                         for pp in tb.findall(A + "p")]
                paras = [(l, t) for l, t in paras if t]
                if not paras:
                    continue
                if ptype in ("title", "ctrTitle"):
                    title = title or " ".join(t for _, t in paras)
                elif ptype in ("sldNum", "dt", "ftr", "hdr"):
                    continue
                elif ptype == "subTitle":
                    lines += [("p", t) for _, t in paras]
                else:
                    lines += [("li", "  " * min(l, 6) + "- " + t) for l, t in paras]
            elif e.tag == P + "graphicFrame":
                tbl = e.find(f".//{A}tbl")
                if tbl is not None:
                    rows = [[_a_text(tc) for tc in tr.findall(A + "tc")] for tr in tbl.findall(A + "tr")]
                    t = table_md(rows)
                    if t:
                        lines.append(("p", t))
        for typ, target, _m in _rels(z, sp_name).values():
            if typ == "notesSlide":
                np_ = _resolve(sp_name, target)
                if z.has(np_):
                    nroot = z.xml(np_)
                    nt = []
                    for e in nroot.iter(P + "sp"):
                        ph = e.find(f".//{P}nvPr/{P}ph")
                        if ph is not None and ph.get("type") == "body":
                            nt += [t for t in (_a_text(pp) for pp in e.iter(A + "p")) if t]
                    notes = " ".join(nt)
        first_title = first_title or title
        out = [f"## {title or f'Slide {k}'}"]
        prev = None
        chunk = ""
        for kind, t in lines:
            chunk += ("\n" if kind == "li" and prev == "li" else "\n\n") + t
            prev = kind
        out_text = out[0] + chunk
        if notes:
            out_text += f"\n\n> **Notas / Notes:** {notes}"
        parts.append(out_text)
    core = _core(z)
    return _result(first_title or core.get("title"), "\n\n".join(parts), core.get("created") or core.get("modified"),
                   core.get("creator") or None, meta={"format": "pptx", "slides": len(parts)}, fallback=name)


# --- xlsx

def _col(ref: str) -> int:
    n = 0
    for ch in re.match(r"[A-Z]+", ref.upper()).group(0):
        n = n * 26 + ord(ch) - 64
    return n - 1


def _xlsx(name: str, data: bytes) -> dict:
    z = _Zip(data)
    wb = "xl/workbook.xml"
    if not z.has(wb):
        raise ValueError("não é um .xlsx / not an .xlsx")
    shared = []
    if z.has("xl/sharedStrings.xml"):
        for si in z.xml("xl/sharedStrings.xml").iter(S + "si"):
            shared.append("".join(t.text or "" for t in si.iter(S + "t")))
    rels = _rels(z, wb)
    sheets = []
    for sh in z.xml(wb).iter(S + "sheet"):
        rid = sh.get(R + "id")
        if rid in rels:
            sheets.append((sh.get("name") or "Sheet", _resolve(wb, rels[rid][1])))
    parts, truncated = [], False
    for sname, path in sheets[:30]:
        if not z.has(path):
            continue
        rows = []
        for row in z.xml(path).iter(S + "row"):
            if len(rows) >= MAX_ROWS:
                truncated = True
                break
            cells: dict[int, str] = {}
            for c in row.findall(S + "c"):
                ref = c.get("r") or ""
                if not re.match(r"[A-Za-z]+\d+$", ref):
                    continue
                t, v = c.get("t"), c.findtext(S + "v")
                if t == "s":
                    try:
                        val = shared[int(v)]
                    except (TypeError, ValueError, IndexError):
                        val = ""
                elif t == "inlineStr":
                    val = "".join(x.text or "" for x in c.iter(S + "t"))
                elif t == "b":
                    val = "TRUE" if v == "1" else "FALSE"
                else:
                    val = v or ""
                    if val and t in (None, "n"):
                        try:
                            f = float(val)
                            val = str(int(f)) if f == int(f) and abs(f) < 1e15 else f"{f:.10g}"
                        except (ValueError, OverflowError):
                            pass
                if val != "" and _col(ref) < MAX_COLS:
                    cells[_col(ref)] = val
            if cells:
                width = max(cells) + 1
                rows.append([cells.get(i, "") for i in range(width)])
        t = table_md(rows)
        if t:
            parts.append(f"## {sname}\n\n{t}" + (f"\n\n*(+ linhas omitidas / rows omitted, max {MAX_ROWS})*" if truncated else ""))
    core = _core(z)
    return _result(core.get("title") or _stem(name), "\n\n".join(parts), core.get("created") or core.get("modified"),
                   core.get("creator") or None, meta={"format": "xlsx", "sheets": len(sheets), "truncated": truncated},
                   fallback=name)


# --- e-mail, web archive

def _part_text(part) -> str:
    raw = part.get_payload(decode=True)
    if raw is None:
        return ""
    cs = part.get_content_charset()
    if cs:
        try:
            return raw.decode(cs, "replace")
        except LookupError:
            pass
    return doctext.decode(raw)


def _msg_body(msg) -> tuple[str, str]:
    """(markdown body, html title) of a message: text/plain when it has content, else the HTML as markdown."""
    plain = html_part = None
    for part in msg.walk():
        if part.is_multipart() or part.get_content_disposition() == "attachment":
            continue
        ct = part.get_content_type()
        if ct == "text/plain" and plain is None:
            plain = _part_text(part)
        elif ct == "text/html" and html_part is None:
            html_part = _part_text(part)
    if plain and plain.strip():
        return plain.strip(), ""
    if html_part:
        return html_to_md(html_part)
    return "", ""


def _hdr(msg, name: str) -> str:
    try:
        return re.sub(r"\s+", " ", str(msg.get(name) or "")).strip()
    except Exception:  # noqa: BLE001 — a malformed header reads as absent
        return ""


def _eml(name: str, data: bytes) -> dict:
    try:
        msg = email.message_from_bytes(data, policy=email.policy.default)
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"e-mail ilegível / unreadable e-mail: {e}") from None
    if not (msg.get("From") or msg.get("Subject") or msg.get("To")):
        raise ValueError("não parece um e-mail (.eml sem cabeçalhos) / not an e-mail (.eml without headers)")
    subject, sender = _hdr(msg, "Subject"), _hdr(msg, "From")
    nm, addr = email.utils.parseaddr(sender)
    owner = nm or addr or None
    day = None
    try:
        day = email.utils.parsedate_to_datetime(_hdr(msg, "Date")).date().isoformat()
    except (TypeError, ValueError, IndexError):
        pass
    body, _t = _msg_body(msg)
    head = [f"- **From:** {sender}"] if sender else []
    for h in ("To", "Cc"):
        if _hdr(msg, h):
            head.append(f"- **{h}:** {_hdr(msg, h)}")
    if _hdr(msg, "Date"):
        head.append(f"- **Date:** {_hdr(msg, 'Date')}")
    atts = []
    for part in msg.walk():
        if part.is_multipart():
            continue
        fn = part.get_filename()
        disp = part.get_content_disposition()
        if not fn and disp != "attachment":
            continue
        if part.get_content_type() == "text/plain" and not fn:
            continue
        payload = part.get_payload(decode=True)
        if payload is None and part.get_content_type() == "message/rfc822":
            payload = part.get_payload()[0].as_bytes() if part.get_payload() else None
            fn = fn or (_stem(str((part.get_payload()[0].get("Subject") or "message"))) + ".eml")
        if not payload:
            continue
        atts.append({"name": fn or f"anexo-{len(atts) + 1}", "mime": part.get_content_type(), "data": payload})
        if len(atts) >= MAX_ATTACH:
            break
    md = "\n".join(head) + ("\n\n" if head and body else "") + body
    return _result(subject or None, md, day, owner, "email", atts,
                   {"format": "eml", "from": sender, "to": _hdr(msg, "To"), "n_attachments": len(atts)}, fallback=name)


def _mht(name: str, data: bytes) -> dict:
    try:
        msg = email.message_from_bytes(data, policy=email.policy.default)
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"arquivo MHT ilegível / unreadable MHT file: {e}") from None
    html_part = None
    for part in msg.walk():
        if not part.is_multipart() and part.get_content_type() == "text/html":
            html_part = part
            break
    if html_part is None:
        raise ValueError("MHT sem parte text/html / MHT without a text/html part")
    md, title = html_to_md(_part_text(html_part))
    subj = _hdr(msg, "Subject")
    if subj.lower().startswith("=?"):
        subj = ""
    return _result(title or subj, md, meta={"format": "mht"}, fallback=name)


def _html(name: str, data: bytes) -> dict:
    md, title = html_to_md(doctext.decode(data))
    return _result(title, md, meta={"format": "html"}, fallback=name)


def _pdf(name: str, data: bytes) -> dict:
    if data[:5] != b"%PDF-":
        raise ValueError("não é um PDF / not a PDF")
    blocks = doctext.pdf_blocks(data)
    out, page = [], None
    for b in blocks:
        out.append(("## " if b.get("h") else "") + b["text"])
    meta = {"format": "pdf", "pages": len({b.get("page") for b in blocks})}
    if not blocks:
        meta["note"] = "PDF sem texto extraível (digitalizado?) / PDF without extractable text (scanned?)"
    first = next((b["text"] for b in blocks if b.get("h")), None)
    return _result(first, "\n\n".join(out), meta=meta, fallback=name)


def _csv(name: str, text: str) -> dict:
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = []
    for k, row in enumerate(csv.reader(io.StringIO(text), dialect)):
        if k > MAX_CSV_ROWS:
            break
        rows.append(row[:MAX_COLS])
    body = table_md(rows)
    if k > MAX_CSV_ROWS:
        body += f"\n\n*(+ linhas omitidas / rows omitted, max {MAX_CSV_ROWS})*"
    return _result(None, body, meta={"format": "csv", "rows": min(k + 1, MAX_CSV_ROWS)}, fallback=name)


def extract(name: str, data: bytes) -> dict:
    """File → {title, body (markdown), text (plain), doc_date|None, owner|None, doc_type|None, attachments:
    [{name, mime, data}], meta}. ValueError for an unsupported or unreadable file."""
    ext = Path(str(name).replace("\\", "/")).suffix.lower()
    if ext in NEEDS_SAVE_AS:
        raise ValueError(NEEDS_SAVE_AS[ext])
    if ext not in SUPPORTED:
        raise ValueError(f"formato não suportado / unsupported format: {ext or name} "
                         f"(aceitos / accepted: {' '.join(SUPPORTED)})")
    if not data:
        raise ValueError("arquivo vazio / empty file")
    if len(data) > MAX_FILE:
        raise ValueError("arquivo grande demais / file too large")
    try:
        if ext == ".docx":
            return _docx(name, data)
        if ext == ".pptx":
            return _pptx(name, data)
        if ext == ".xlsx":
            return _xlsx(name, data)
        if ext == ".eml":
            return _eml(name, data)
        if ext in (".mht", ".mhtml"):
            return _mht(name, data)
        if ext in (".html", ".htm"):
            return _html(name, data)
        if ext == ".pdf":
            return _pdf(name, data)
        text = doctext.decode(data).replace("\r\n", "\n")
        if ext == ".csv":
            return _csv(name, text)
        return _result(None, text, meta={"format": ext[1:]}, fallback=name)
    except ValueError:
        raise
    except Exception as e:  # noqa: BLE001 — anything a hostile or broken file can throw is "unreadable"
        raise ValueError(f"arquivo ilegível / unreadable file: {type(e).__name__}: {e}") from None


# ---------------------------------------------------------------- rms wrappers (soft until RMS-1 lands)

def _attach(doc_id: int, name: str, data: bytes, mime: str | None = None, text: str | None = None):
    fn = getattr(rms, "attach", None)
    if fn:
        return fn(doc_id, name, data, mime, text)
    conn = rms.db()
    sha = hashlib.sha256(data).hexdigest()
    d = config.STATE_DIR / "rms" / "files"
    d.mkdir(parents=True, exist_ok=True)
    f = d / sha
    if not f.exists():
        f.write_bytes(data)
    with conn:
        conn.execute("INSERT INTO rms_attachment (doc_id, name, mime, size, sha256, text, created_at) VALUES (?,?,?,?,?,?,?)",
                     (doc_id, name[:200], mime, len(data), sha, text, now_iso()))
    rms.reindex(doc_id)
    return {"name": name, "sha256": sha}


_CASHTAG = re.compile(r"\$([A-Z]{1,6}(?:\.[A-Z]{1,2})?)\b")
_B3 = re.compile(r"\b([A-Z]{4}\d{1,2})\b")


def _detect(text: str) -> list[str]:
    fn = getattr(rms, "detect", None)
    if fn:
        try:
            return [str(x["ticker"] if isinstance(x, dict) else x) for x in fn(text)]
        except Exception:  # noqa: BLE001 — detection is a convenience
            return []
    counts: dict[str, int] = {}
    for rx in (_CASHTAG, _B3):
        for m in rx.finditer(text):
            counts[m.group(1)] = counts.get(m.group(1), 0) + 1
    return sorted(counts, key=lambda t: -counts[t])


def _text_of(name: str, data: bytes) -> str:
    try:
        return extract(name, data)["text"][:500_000]
    except ValueError:
        return ""


# ---------------------------------------------------------------- import

def _defaults(d) -> dict:
    d = d or {}
    return {"tickers": rms._tickers(d.get("tickers")), "tags": rms._labels(d.get("tags")),
            "team": d.get("team") or None, "owner": d.get("owner") or None, "doc_type": d.get("doc_type") or d.get("type") or None}


def _one(name: str, data: bytes, dflt: dict, prices_fn=None):
    """→ ("created", summary) | ("duplicate", doc_id); ValueError on failure."""
    sha = hashlib.sha256(data).hexdigest()
    conn = rms.db()
    hit = store.one("SELECT id FROM rms_doc WHERE source_sha=? ORDER BY id LIMIT 1", (sha,))
    if hit:
        return "duplicate", hit["id"]
    x = extract(name, data)
    ext = Path(name).suffix.lower().lstrip(".")
    found = _detect((x["title"] + "\n" + x["text"])[:60000])[:10]
    tickers = list(dflt["tickers"])
    for t in found:
        if t not in tickers:
            tickers.append(t)
    dtype = dflt["doc_type"] or x["doc_type"] or "note"
    if dtype not in rms.DOC_TYPES:
        dtype = "note"
    owner = (x["owner"] or dflt["owner"]) if x["doc_type"] == "email" else (dflt["owner"] or x["owner"])
    doc = {"title": x["title"], "body": x["body"], "doc_type": dtype, "tickers": tickers, "tags": dflt["tags"],
           "team": dflt["team"], "owner": owner, "source": f"import:{ext}", "source_name": name, "source_sha": sha,
           "doc_date": x["doc_date"] or rms.today(), "status": "published"}
    created = rms.create_doc(doc, prices_fn) if prices_fn else rms.create_doc(doc)
    did = created["id"]
    try:
        _attach(did, name, data, _mime(name), x["text"])
        for a in x["attachments"]:
            _attach(did, a["name"], a["data"], a.get("mime"), _text_of(a["name"], a["data"]))
    except Exception:  # noqa: BLE001 — the document exists; a failed attachment must not lose it
        pass
    row = store.one("SELECT * FROM rms_doc WHERE id=?", (did,))
    s = rms.summary(row)
    s["n_attachments"] = store.one("SELECT COUNT(*) n FROM rms_attachment WHERE doc_id=?", (did,))["n"]
    return "created", s


_MIMES = {".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
          ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
          ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ".pdf": "application/pdf",
          ".eml": "message/rfc822", ".mht": "multipart/related", ".mhtml": "multipart/related", ".html": "text/html",
          ".htm": "text/html", ".md": "text/markdown", ".markdown": "text/markdown", ".txt": "text/plain",
          ".csv": "text/csv"}


def _mime(name: str) -> str:
    return _MIMES.get(Path(name).suffix.lower(), "application/octet-stream")


def _base(name) -> str:
    return Path(str(name or "").replace("\\", "/")).name or "arquivo"


def import_files(files: list[dict], defaults: dict | None = None, prices_fn=None) -> dict:
    """files: [{name, data: bytes}] → {ok, created: DocSummary[], duplicates: [{name, doc_id}], failed: [{name, error}]}."""
    dflt = _defaults(defaults)
    created, dups, failed = [], [], []
    for f in files or []:
        name = _base(f.get("name"))
        try:
            kind, res = _one(name, f.get("data") or b"", dflt, prices_fn)
        except (ValueError, LookupError) as e:
            failed.append({"name": name, "error": str(e)})
            continue
        except Exception as e:  # noqa: BLE001 — one bad file never stops the batch
            failed.append({"name": name, "error": f"{type(e).__name__}: {e}"})
            continue
        if kind == "created":
            created.append(res)
        else:
            dups.append({"name": name, "doc_id": res})
    return {"ok": not failed, "created": created, "duplicates": dups, "failed": failed}


# ---------------------------------------------------------------- inbox folder

def inbox_dir() -> Path:
    return config.STATE_DIR / "rms" / "inbox"


def _log_path() -> Path:
    return config.STATE_DIR / "rms" / "inbox_log.json"


def _read_log() -> dict:
    try:
        d = json.loads(_log_path().read_text(encoding="utf-8"))
        return {"imported": int(d.get("imported", 0)), "failed": list(d.get("failed", []))}
    except (OSError, ValueError, TypeError):
        return {"imported": 0, "failed": []}


def _pending_files() -> list[Path]:
    d = inbox_dir()
    if not d.is_dir():
        return []
    out = []
    for p in sorted(d.iterdir()):
        n = p.name
        if not p.is_file() or n.startswith((".", "~$")) or n.lower().endswith((".tmp", ".part", ".crdownload")):
            continue
        out.append(p)
    return out


def inbox_status() -> dict:
    """{path, pending: [{name, size, modified}], imported_count, failed: [{name, error}]} — a pure read."""
    pend = []
    for p in _pending_files():
        try:
            st = p.stat()
            pend.append({"name": p.name, "size": st.st_size,
                         "modified": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(st.st_mtime))})
        except OSError:
            continue
    log = _read_log()
    return {"path": str(inbox_dir()), "pending": pend, "imported_count": log["imported"],
            "failed": [{"name": f.get("name"), "error": f.get("error")} for f in log["failed"][-50:]]}


def _move(src: Path, folder: str) -> None:
    dest_dir = inbox_dir() / folder
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / src.name
    k = 2
    while dest.exists():
        dest = dest_dir / f"{src.stem} ({k}){src.suffix}"
        k += 1
    shutil.move(str(src), str(dest))


def inbox_scan(defaults: dict | None = None, settle: float = 1.0, prices_fn=None) -> dict:
    """Import every file of the inbox folder; processed files move to inbox/imported/, failures to inbox/failed/ (error
    kept in the log). Files modified in the last `settle` seconds (still being copied) stay for the next scan."""
    inbox_dir().mkdir(parents=True, exist_ok=True)
    dflt = defaults or {}
    log = _read_log()
    res = {"ok": True, "created": [], "duplicates": [], "failed": [], "skipped": []}
    now = time.time()
    for p in _pending_files():
        try:
            if settle and now - p.stat().st_mtime < settle:
                res["skipped"].append(p.name)
                continue
            data = p.read_bytes()
        except OSError:
            res["skipped"].append(p.name)  # locked by the program that is writing it
            continue
        r = import_files([{"name": p.name, "data": data}], dflt, prices_fn)
        try:
            if r["failed"]:
                _move(p, "failed")
                res["failed"] += r["failed"]
                log["failed"] += [{**f, "at": now_iso()} for f in r["failed"]]
            else:
                _move(p, "imported")
                res["created"] += r["created"]
                res["duplicates"] += r["duplicates"]
                log["imported"] += 1
        except OSError as e:
            res["failed"].append({"name": p.name, "error": f"não foi possível mover / could not move: {e}"})
    log["failed"] = log["failed"][-200:]
    try:
        _log_path().write_text(json.dumps(log, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    res["ok"] = not res["failed"]
    return res


# ---------------------------------------------------------------- export

def _safe_name(title: str, ext: str) -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", re.sub(r"[^\x00-\x7f]", lambda m: _ascii(m.group(0)), title)).strip("._-")
    return (s[:80] or "documento") + "." + ext


def _ascii(c: str) -> str:
    import unicodedata
    return unicodedata.normalize("NFKD", c).encode("ascii", "ignore").decode() or "_"


def _meta_line(doc: dict) -> str:
    bits = []
    if doc.get("tickers"):
        bits.append("Tickers: " + ", ".join(doc["tickers"]))
    if doc.get("doc_date"):
        bits.append("Date: " + doc["doc_date"])
    if doc.get("owner"):
        bits.append("Owner: " + doc["owner"])
    t = rms.DOC_TYPES.get(doc.get("doc_type") or "")
    if t:
        bits.append("Type: " + t[1])
    return "  |  ".join(bits)


def _x(s) -> str:
    return _esc(_BAD_XML.sub("", str(s)))


def _w_run(text: str, b=False, i=False, code=False, color: str | None = None, size: int | None = None) -> str:
    rpr = ("<w:rFonts w:ascii=\"Courier New\" w:hAnsi=\"Courier New\"/>" if code else "") + ("<w:b/>" if b else "") \
        + ("<w:i/>" if i else "") + (f"<w:color w:val=\"{color}\"/>" if color else "") \
        + (f"<w:sz w:val=\"{size}\"/>" if size else "")
    return f"<w:r>{'<w:rPr>' + rpr + '</w:rPr>' if rpr else ''}<w:t xml:space=\"preserve\">{_x(text)}</w:t></w:r>"


def _w_inline(text: str, b=False, i=False) -> str:
    runs = inline(text, b, i)
    out, prev_href = [], None
    for t, rb, ri, code, href in runs:
        if prev_href and href != prev_href:
            out.append(_w_run(f" ({prev_href})"))
        out.append(_w_run(t, rb, ri, code))
        prev_href = href
    if prev_href:
        out.append(_w_run(f" ({prev_href})"))
    return "".join(out)


def _w_p(inner: str, style: str | None = None, extra: str = "") -> str:
    ppr = (f"<w:pStyle w:val=\"{style}\"/>" if style else "") + extra
    return f"<w:p>{'<w:pPr>' + ppr + '</w:pPr>' if ppr else ''}{inner}</w:p>"


def _w_table(rows: list[list[str]]) -> str:
    n = max(len(r) for r in rows)
    out = ["<w:tbl><w:tblPr><w:tblStyle w:val=\"TableGrid\"/><w:tblW w:w=\"0\" w:type=\"auto\"/></w:tblPr><w:tblGrid>"
           + "<w:gridCol/>" * n + "</w:tblGrid>"]
    for k, r in enumerate(rows):
        out.append("<w:tr>")
        for c in r + [""] * (n - len(r)):
            shade = "<w:shd w:val=\"clear\" w:color=\"auto\" w:fill=\"E7E6E6\"/>" if k == 0 else ""
            out.append("<w:tc><w:tcPr><w:tcW w:w=\"0\" w:type=\"auto\"/>" + shade + "</w:tcPr>"
                       + _w_p(_w_inline(c)) + "</w:tc>")
        out.append("</w:tr>")
    out.append("</w:tbl>")
    return "".join(out)


_STYLES = ("<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
           "<w:styles xmlns:w=\"http://schemas.openxmlformats.org/wordprocessingml/2006/main\">"
           "<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii=\"Calibri\" w:hAnsi=\"Calibri\" w:cs=\"Calibri\"/>"
           "<w:sz w:val=\"22\"/><w:lang w:val=\"en-US\"/></w:rPr></w:rPrDefault><w:pPrDefault><w:pPr>"
           "<w:spacing w:after=\"120\" w:line=\"264\" w:lineRule=\"auto\"/></w:pPr></w:pPrDefault></w:docDefaults>"
           "<w:style w:type=\"paragraph\" w:default=\"1\" w:styleId=\"Normal\"><w:name w:val=\"Normal\"/><w:qFormat/></w:style>"
           "<w:style w:type=\"paragraph\" w:styleId=\"Title\"><w:name w:val=\"Title\"/><w:basedOn w:val=\"Normal\"/>"
           "<w:next w:val=\"Normal\"/><w:qFormat/><w:pPr><w:spacing w:after=\"120\"/></w:pPr>"
           "<w:rPr><w:b/><w:sz w:val=\"44\"/></w:rPr></w:style>"
           + "".join(
               f"<w:style w:type=\"paragraph\" w:styleId=\"Heading{n}\"><w:name w:val=\"heading {n}\"/>"
               f"<w:basedOn w:val=\"Normal\"/><w:next w:val=\"Normal\"/><w:qFormat/><w:pPr><w:keepNext/>"
               f"<w:spacing w:before=\"{240 if n < 3 else 160}\" w:after=\"80\"/><w:outlineLvl w:val=\"{n - 1}\"/></w:pPr>"
               f"<w:rPr><w:b/><w:sz w:val=\"{ {1: 34, 2: 30, 3: 26, 4: 24, 5: 22, 6: 22}[n] }\"/></w:rPr></w:style>"
               for n in range(1, 7))
           + "<w:style w:type=\"paragraph\" w:styleId=\"ListParagraph\"><w:name w:val=\"List Paragraph\"/>"
             "<w:basedOn w:val=\"Normal\"/><w:qFormat/><w:pPr><w:spacing w:after=\"40\"/></w:pPr></w:style>"
             "<w:style w:type=\"table\" w:default=\"1\" w:styleId=\"TableNormal\"><w:name w:val=\"Normal Table\"/>"
             "<w:tblPr><w:tblInd w:w=\"0\" w:type=\"dxa\"/><w:tblCellMar><w:top w:w=\"0\" w:type=\"dxa\"/>"
             "<w:left w:w=\"108\" w:type=\"dxa\"/><w:bottom w:w=\"0\" w:type=\"dxa\"/><w:right w:w=\"108\" w:type=\"dxa\"/>"
             "</w:tblCellMar></w:tblPr></w:style>"
             "<w:style w:type=\"table\" w:styleId=\"TableGrid\"><w:name w:val=\"Table Grid\"/>"
             "<w:basedOn w:val=\"TableNormal\"/><w:tblPr><w:tblBorders>"
           + "".join(f"<w:{s} w:val=\"single\" w:sz=\"4\" w:space=\"0\" w:color=\"999999\"/>"
                     for s in ("top", "left", "bottom", "right", "insideH", "insideV"))
           + "</w:tblBorders></w:tblPr></w:style></w:styles>")


def _numbering_xml(ordered_lists: int) -> str:
    def abstract(aid: int, bullet: bool) -> str:
        lv = []
        for k in range(9):
            lv.append(f"<w:lvl w:ilvl=\"{k}\"><w:start w:val=\"1\"/><w:numFmt w:val=\"{'bullet' if bullet else 'decimal'}\"/>"
                      f"<w:lvlText w:val=\"{'•' if bullet else '%' + str(k + 1) + '.'}\"/><w:lvlJc w:val=\"left\"/>"
                      f"<w:pPr><w:ind w:left=\"{720 * (k + 1)}\" w:hanging=\"360\"/></w:pPr></w:lvl>")
        return f"<w:abstractNum w:abstractNumId=\"{aid}\"><w:multiLevelType w:val=\"hybridMultilevel\"/>{''.join(lv)}</w:abstractNum>"
    nums = ["<w:num w:numId=\"1\"><w:abstractNumId w:val=\"0\"/></w:num>"]
    for k in range(ordered_lists):
        nums.append(f"<w:num w:numId=\"{k + 2}\"><w:abstractNumId w:val=\"1\"/><w:lvlOverride w:ilvl=\"0\">"
                    f"<w:startOverride w:val=\"1\"/></w:lvlOverride></w:num>")
    return ("<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
            "<w:numbering xmlns:w=\"http://schemas.openxmlformats.org/wordprocessingml/2006/main\">"
            + abstract(0, True) + abstract(1, False) + "".join(nums) + "</w:numbering>")


def build_docx(doc: dict) -> bytes:
    """A document (rms.get_doc shape) → .docx bytes: a header block (title, tickers, date, owner) and the markdown body
    as Word paragraphs (Heading1-6, bold/italic, bullets, numbered lists, tables, links as text)."""
    paras = [_w_p(_w_run(doc.get("title") or "", False), "Title")]
    meta = _meta_line(doc)
    if meta:
        paras.append(_w_p(_w_run(meta, i=True, color="666666")))
    ordered, prev_ordered = 0, False
    for blk in md_blocks(doc.get("body") or ""):
        k = blk[0]
        if k != "li":
            prev_ordered = False
        if k == "h":
            paras.append(_w_p(_w_inline(blk[2]), f"Heading{min(blk[1], 6)}"))
        elif k == "p":
            paras.append(_w_p(_w_inline(blk[1])))
        elif k == "li":
            _, is_ord, depth, text = blk
            if is_ord:
                if not prev_ordered:
                    ordered += 1
                num = ordered + 1
            else:
                num = 1
            prev_ordered = is_ord
            paras.append(_w_p(_w_inline(text), "ListParagraph",
                              f"<w:numPr><w:ilvl w:val=\"{min(depth, 8)}\"/><w:numId w:val=\"{num}\"/></w:numPr>"))
        elif k == "table":
            paras.append(_w_table([[c for c in r] for r in blk[1]]))
            paras.append(_w_p(""))
        elif k == "code":
            for ln in blk[1] or [""]:
                paras.append(_w_p(_w_run(ln, code=True)))
        elif k == "quote":
            paras.append(_w_p(_w_inline(blk[1], i=True), None, "<w:ind w:left=\"567\"/>"))
        elif k == "hr":
            paras.append(_w_p("", None, "<w:pBdr><w:bottom w:val=\"single\" w:sz=\"6\" w:space=\"1\" w:color=\"999999\"/></w:pBdr>"))
    ns = ("xmlns:w=\"http://schemas.openxmlformats.org/wordprocessingml/2006/main\" "
          "xmlns:r=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships\"")
    document = (f"<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?><w:document {ns}><w:body>"
                + "".join(paras) + "<w:sectPr><w:pgSz w:w=\"11906\" w:h=\"16838\"/><w:pgMar w:top=\"1134\" w:right=\"1134\" "
                "w:bottom=\"1134\" w:left=\"1134\" w:header=\"708\" w:footer=\"708\" w:gutter=\"0\"/></w:sectPr></w:body></w:document>")
    ctypes = ("<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
              "<Types xmlns=\"http://schemas.openxmlformats.org/package/2006/content-types\">"
              "<Default Extension=\"rels\" ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/>"
              "<Default Extension=\"xml\" ContentType=\"application/xml\"/>"
              "<Override PartName=\"/word/document.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml\"/>"
              "<Override PartName=\"/word/styles.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml\"/>"
              "<Override PartName=\"/word/numbering.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml\"/>"
              "<Override PartName=\"/docProps/core.xml\" ContentType=\"application/vnd.openxmlformats-package.core-properties+xml\"/>"
              "</Types>")
    rels = ("<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
            "<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">"
            "<Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument\" Target=\"word/document.xml\"/>"
            "<Relationship Id=\"rId2\" Type=\"http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties\" Target=\"docProps/core.xml\"/>"
            "</Relationships>")
    drels = ("<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
             "<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">"
             "<Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles\" Target=\"styles.xml\"/>"
             "<Relationship Id=\"rId2\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering\" Target=\"numbering.xml\"/>"
             "</Relationships>")
    day = str(doc.get("doc_date") or rms.today())[:10]
    core = ("<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
            "<cp:coreProperties xmlns:cp=\"http://schemas.openxmlformats.org/package/2006/metadata/core-properties\" "
            "xmlns:dc=\"http://purl.org/dc/elements/1.1/\" xmlns:dcterms=\"http://purl.org/dc/terms/\" "
            "xmlns:xsi=\"http://www.w3.org/2001/XMLSchema-instance\">"
            f"<dc:title>{_x(doc.get('title') or '')}</dc:title><dc:creator>{_x(doc.get('owner') or 'PersonalBB')}</dc:creator>"
            f"<dcterms:created xsi:type=\"dcterms:W3CDTF\">{day}T00:00:00Z</dcterms:created></cp:coreProperties>")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ctypes)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", document)
        z.writestr("word/_rels/document.xml.rels", drels)
        z.writestr("word/styles.xml", _STYLES)
        z.writestr("word/numbering.xml", _numbering_xml(ordered))
        z.writestr("docProps/core.xml", core)
    return buf.getvalue()


def _h_inline(text: str) -> str:
    out = []
    for t, b, i, code, href in inline(text):
        s = _esc(t)
        if code:
            s = f"<code>{s}</code>"
        if b:
            s = f"<strong>{s}</strong>"
        if i:
            s = f"<em>{s}</em>"
        if href and re.match(r"(?i)(https?://|mailto:)", href):
            s = f"<a href=\"{_esc(href, {chr(34): '&quot;'})}\">{s}</a>"
        out.append(s)
    return "".join(out)


def build_html(doc: dict) -> str:
    body, stack = [], []

    def close(d=0):
        while len(stack) > d:
            body.append(f"</{stack.pop()}>")

    for blk in md_blocks(doc.get("body") or ""):
        k = blk[0]
        if k == "li":
            _, ordered, depth, text = blk
            tag = "ol" if ordered else "ul"
            depth = min(depth, len(stack))
            close(depth + 1)
            if len(stack) > depth and stack[depth] != tag:
                close(depth)
            while len(stack) < depth + 1:
                stack.append(tag)
                body.append(f"<{tag}>")
            body.append(f"<li>{_h_inline(text)}</li>")
            continue
        close()
        if k == "h":
            body.append(f"<h{blk[1]}>{_h_inline(blk[2])}</h{blk[1]}>")
        elif k == "p":
            body.append(f"<p>{_h_inline(blk[1])}</p>")
        elif k == "table":
            rows = blk[1]
            n = max(len(r) for r in rows)
            t = ["<table>"]
            for j, r in enumerate(rows):
                tag = "th" if j == 0 else "td"
                t.append("<tr>" + "".join(f"<{tag}>{_h_inline(c)}</{tag}>" for c in r + [""] * (n - len(r))) + "</tr>")
            body.append("".join(t) + "</table>")
        elif k == "code":
            body.append("<pre>" + _esc("\n".join(blk[1])) + "</pre>")
        elif k == "quote":
            body.append(f"<blockquote>{_h_inline(blk[1])}</blockquote>")
        elif k == "hr":
            body.append("<hr>")
    close()
    meta = _meta_line(doc)
    return ("<!DOCTYPE html>\n<html><head><meta charset=\"utf-8\"><title>" + _esc(doc.get("title") or "") + "</title>"
            "<style>body{font-family:Calibri,Arial,sans-serif;max-width:860px;margin:2em auto;line-height:1.5;color:#222}"
            "table{border-collapse:collapse}td,th{border:1px solid #999;padding:3px 8px}th{background:#eee}"
            "pre{background:#f4f4f4;padding:8px}blockquote{margin-left:1em;color:#555;border-left:3px solid #bbb;padding-left:8px}"
            ".meta{color:#666;font-style:italic}</style></head><body>\n<h1>" + _esc(doc.get("title") or "") + "</h1>\n"
            + (f"<p class=\"meta\">{_esc(meta)}</p>\n" if meta else "") + "\n".join(body) + "\n</body></html>\n")


def build_md(doc: dict) -> str:
    body = (doc.get("body") or "").strip()
    head = f"# {doc.get('title') or ''}"
    meta = _meta_line(doc)
    return head + "\n\n" + (f"*{meta}*\n\n" if meta else "") + body + "\n"


def export_doc(doc_id: int, fmt: str) -> Raw:
    fmt = (fmt or "docx").lower()
    if fmt not in ("docx", "md", "html", "txt"):
        raise ValueError("formato: docx, md, html ou txt / format: docx, md, html or txt")
    doc = rms.get_doc(int(doc_id))
    if fmt == "docx":
        body, ctype = build_docx(doc), _MIMES[".docx"]
    elif fmt == "md":
        body, ctype = build_md(doc).encode("utf-8"), "text/markdown; charset=utf-8"
    elif fmt == "html":
        body, ctype = build_html(doc).encode("utf-8"), "text/html; charset=utf-8"
    else:
        txt = doc["title"] + "\n" + _meta_line(doc) + "\n\n" + plain_text(doc.get("body") or "") + "\n"
        body, ctype = txt.encode("utf-8"), "text/plain; charset=utf-8"
    fname = _safe_name(doc.get("title") or "documento", fmt)
    star = urllib.parse.quote((doc.get("title") or "documento")[:80] + "." + fmt, safe="")
    return Raw(body, ctype, {"Content-Disposition": f"attachment; filename=\"{fname}\"; filename*=UTF-8''{star}",
                             "Cache-Control": "no-store"})


# ---------------------------------------------------------------- Excel text route

def _xl_text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, float):
        return str(int(v)) if v == int(v) and abs(v) < 1e15 else repr(v)
    if isinstance(v, (list, tuple)):
        return ", ".join(str(x) for x in v)
    return str(v)


def xl_value(ticker: str, field: str) -> str:
    t, f = (ticker or "").strip().upper(), (field or "").strip().upper()
    if not t or not f:
        return ""
    cur = rms.field_current(t, [f]).get(f)
    return _xl_text(cur["value"]) if cur else ""


# ---------------------------------------------------------------- routes

def h_inbox(q):
    """The RMS inbox folder: path, files waiting, how many were imported so far and the failures (pure read)."""
    return inbox_status()


def h_export(q, doc_id):
    """A research document as a file: ?format=docx|md|html|txt (default docx)."""
    return export_doc(int(doc_id), q.get("format") or "docx")


def h_xl(q):
    """Current value of a custom field of a ticker as plain text (Excel WEBSERVICE); empty when not set."""
    return Raw(xl_value(q.get("ticker", ""), q.get("field", "")).encode("utf-8"), "text/plain; charset=utf-8",
               {"Cache-Control": "no-store"})


def upload(data: bytes, filename: str, query: dict | None = None) -> dict:
    """One file sent as the raw request body (POST /api/rms/upload, app.py; X-Filename = the URL-encoded name).

    ?doc_id=N attaches it to document N (→ {attachment, doc}); otherwise it is imported as a new document like
    op=import (→ the import_files answer), with ?tickers=&tags=&type=&owner=&team= as defaults. No base64, no JSON
    size limit: up to MAX_FILE (import) or rms.MAX_ATTACHMENT (attach)."""
    q = query or {}
    get = lambda k: str((q.get(k)[0] if isinstance(q.get(k), list) else q.get(k)) or "").strip()  # noqa: E731
    name = _base(urllib.parse.unquote(filename or "").strip()) or "arquivo"
    if not data:
        raise ValueError("corpo vazio: envie o arquivo como corpo da requisição / empty body: send the file as the body")
    if get("doc_id"):
        try:
            did = int(get("doc_id"))
        except ValueError:
            raise ValueError("doc_id: inteiro / integer") from None
        mime = get("mime") or mimetypes.guess_type(name)[0]
        att = rms.attach(did, name, data, mime)
        return {"attachment": att, "doc": rms.get_doc(did)}
    if len(data) > MAX_FILE:
        raise ValueError(f"arquivo maior que {MAX_FILE // 1_048_576} MB / file larger than {MAX_FILE // 1_048_576} MB")
    return import_files([{"name": name, "data": data}],
                        {k: get(k) for k in ("tickers", "tags", "type", "owner", "team") if get(k)})


def h_office(body):
    op = (body or {}).get("op")
    if op == "import":
        files = body.get("files") or []
        if not isinstance(files, list) or not files:
            raise ValueError("files: lista de {name, base64} / list of {name, base64}")
        if len(files) > MAX_FILES:
            raise ValueError(f"no máximo {MAX_FILES} arquivos por vez / at most {MAX_FILES} files per request")
        decoded = []
        for f in files:
            try:
                data = base64.b64decode(str(f.get("base64") or ""), validate=False)
            except (ValueError, TypeError):
                raise ValueError(f"base64 inválido / invalid base64: {f.get('name')}") from None
            decoded.append({"name": f.get("name"), "data": data})
        return import_files(decoded, body.get("defaults"))
    if op == "inbox_scan":
        return inbox_scan(body.get("defaults"))
    raise ValueError("op: import, inbox_scan")


ROUTES_GET = [
    (r"^/api/rms/inbox$", h_inbox),
    (r"^/api/rms/docs/(\d+)/export$", h_export),
    (r"^/api/rms/xl$", h_xl),
]
ROUTES_POST = [
    (r"^/api/rms/office$", h_office),
]
