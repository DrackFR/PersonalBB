"""Readable text of a filing: paragraphs ("blocks") of an HTML / PDF / XML / TXT document, call-transcript structure
(speaker, role, prepared remarks / questions / answers), dictionary topics, excerpts that match a query, and figures,
dates and tickers read from the text. Pure functions over bytes or blocks (no network, no database): docsearch.py (DS)
and docviewer.py (DOCV) fetch and cache.

A block is {"id", "text", "h"?, "page"?, "speaker"?, "role"?, "section"?, "rows"?}: id is stable for the same bytes
("b12"); h marks a heading; rows holds the cells of a table (text is the same rows, " | "-joined); section is
"prepared" | "question" | "answer" | "operator" in a transcript.
"""

import html
import re

from . import pdftext
from .newsfeed import strip_accents

VERSION = "8"            # bump when the block rules change: cached texts are parsed again
MAX_BLOCKS = 6000
MAX_CHARS = 2_500_000
BULLETS = "•●▪◦■–-·*"

# ------------------------------------------------------------------ HTML


def decode(data: bytes) -> str:
    m = re.search(rb"charset=[\"']?([A-Za-z0-9_\-]+)", data[:4096])
    for enc in ([m.group(1).decode("ascii", "ignore")] if m else []) + ["utf-8", "cp1252"]:
        try:
            return data.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return data.decode("utf-8", errors="replace")


_STRIP = re.compile(r"<!--.*?-->|<(script|style|head|ix:header|noscript|svg|nav)\b.*?</\1\s*>", re.I | re.S)
_TR = re.compile(r"<tr\b[^>]*>((?:(?!<tr\b).)*?)</tr\s*>", re.I | re.S)
_BOLD = re.compile(r"<(?:b|strong)(?:\s[^>]*)?>|<[a-z0-9]+\b[^>]*font-weight\s*:\s*(?:bold|[6-9]00)[^>]*>", re.I)
_HEAD = re.compile(r"<h[1-6]\b[^>]*>", re.I)
_BREAK = re.compile(r"<(?:br|hr)\b[^>]*>|</?(?:p|div|li|ul|ol|h[1-6]|table|section|article|dt|dd|blockquote|pre|center)\b[^>]*>", re.I)
_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")
_PAGE = re.compile(r"^(?:(?:page|p[aá]gina)\s+)?(\d{1,4})(?:\s*(?:of|/|de)\s*\d{1,4})?$|^-\s*(\d{1,4})\s*-$", re.I)
_FILLER = re.compile(r"^[\s._\-–—=*~]{4,}$")
_ITEM = re.compile(r"^(?:part\s+[ivx]+\b|item\s+\d+[a-c]?\b[.:]?)", re.I)


def _plain(fragment: str) -> str:
    s = html.unescape(_TAG.sub("", fragment)).replace("​", "").replace("\xad", "")
    return _WS.sub(" ", s).strip()


def _cells(inner: str) -> list[str]:
    """The non-empty cells of one table row, with "$" / "(" glued to the figure and ")" / "%" to the one before."""
    out: list[str] = []
    for c in re.split(r"</t[dh]\s*>", inner, flags=re.I):
        t = _plain(_BREAK.sub(" ", c))
        if not t:
            continue
        if out and re.fullmatch(r"\)?\s*%|\)|pp", t):
            out[-1] += t
        elif out and out[-1] in ("$", "US$", "R$", "€", "£", "(", "$("):
            out[-1] += t
        else:
            out.append(t)
    return out


def _row(m: re.Match) -> str:
    inner = m.group(1)
    cells = _cells(inner)
    if not cells:
        return "\n"
    bold = "\x01" if _BOLD.search(inner) else ""
    esc = lambda x: html.escape(x, quote=False)  # noqa: E731
    if len(cells) == 1 or (len(cells) == 2 and cells[1] in ("Q", "A")):  # a layout row: its inner paragraphs stay apart
        parts = [p for p in (_plain(x) for x in _BREAK.split(re.sub(r"</t[dh]\s*>", "<br>", inner, flags=re.I))) if p]
        return "\n" + "".join(f"{bold}{esc(p)}\n" for p in (parts or cells))
    if len(cells) == 2 and len(cells[0]) <= 2 and cells[0][0] in BULLETS:
        return f"\n• {esc(cells[1])}\n"
    if len(cells) == 2 and cells[0].endswith(":") and len(cells[0]) <= 60 and (len(cells[1]) > 25 or _NAME_ONLY.match(cells[0][:-1])) and not re.match(r"[$€£R\d(]", cells[1]):
        return f"\n{esc(cells[0])} {esc(cells[1])}\n"  # "Name: what was said" set as two columns
    return "\n\x02" + "\x1f".join(esc(c) for c in cells) + "\n"


def html_blocks(data: bytes | str) -> tuple[str | None, list[dict]]:
    """(title, blocks) of an HTML filing. Whitespace in the source is not a line break (only block tags are)."""
    s = data if isinstance(data, str) else decode(data)
    m = re.search(r"<title[^>]*>(.*?)</title>", s, re.I | re.S)
    title = _plain(m.group(1)) if m else None
    s = _STRIP.sub(" ", s)
    s = _WS.sub(" ", s)
    s = _HEAD.sub("\n\x00", s)
    s = _TR.sub(_row, s)
    s = _BOLD.sub(lambda k: "\x01" + k.group(0), s)
    s = _BREAK.sub("\n", s)
    s = html.unescape(_TAG.sub("", s)).replace("​", "").replace("\xad", "")
    raw: list[dict] = []
    for line in s.split("\n"):
        if line.lstrip(" \x01\x00").startswith("\x02"):
            cells = [c for c in (_WS.sub(" ", x.replace("\x01", "").replace("\x00", "")).strip()
                                 for x in line.split("\x02", 1)[1].split("\x1f")) if c]
            if cells:
                raw.append({"row": cells})
            continue
        head = "\x00" in line
        bold = line.strip(" \x00").startswith("\x01")
        t = _WS.sub(" ", re.sub(r"[\x00\x01\x02]", "", line).replace("\x1f", " ")).strip()
        if not t or _FILLER.match(t):
            continue
        short = len(t) <= 140 and not t.endswith((".", ";", ","))
        raw.append({"text": t, "h": head or (bold and short) or bool(_ITEM.match(t) and len(t) <= 140)})
    return title or None, _assemble(raw)


def _assemble(raw: list[dict]) -> list[dict]:
    """Lines → blocks: page numbers and running headers dropped, a paragraph cut by a page break put back together,
    consecutive table rows kept as one table."""
    count: dict[str, int] = {}
    for r in raw:
        if "text" in r and len(r["text"]) <= 120:
            count[r["text"]] = count.get(r["text"], 0) + 1
    marks = [i for i, r in enumerate(raw) if "text" in r and _PAGE.match(r["text"])]
    seq = len(marks) >= 2  # page numbers only count when they come as a series
    running: set[str] = set()
    if seq:
        near = {j for i in marks for j in range(max(0, i - 4), min(len(raw), i + 5))}
        close: dict[str, int] = {}
        for j in near:
            t = raw[j].get("text")
            if t:
                close[t] = close.get(t, 0) + 1
        running = {t for t, n in count.items() if n >= 3 and n >= len(marks) * 0.5 and close.get(t, 0) >= n * 0.8
                   and not re.fullmatch(r"(?:operator|q|a)\s*:?", t, re.I) and not _PAGE.match(t)}
    seen_run: set[str] = set()
    out: list[dict] = []
    page, cut, chars = 1, False, 0
    for r in raw:
        if "row" in r:
            text = " | ".join(r["row"])
            if out and "rows" in out[-1] and len(out[-1]["rows"]) < 200:
                out[-1]["rows"].append(r["row"])
                out[-1]["text"] += "\n" + text
            else:
                out.append({"text": text, "rows": [r["row"]], "page": page})
            chars += len(text)
            cut = False
        else:
            t = r["text"]
            pm = _PAGE.match(t)
            if pm and seq:
                n = int(pm.group(1) or pm.group(2))
                if n in (page, page + 1) or page == 1:
                    page = n + 1
                    cut = True
                    continue
            if t in running:
                if t in seen_run:
                    cut = True
                    continue
                seen_run.add(t)
            prev = out[-1] if out else None
            if prev and not prev.get("h") and "rows" not in prev and not r["h"] and (
                    (cut and len(prev["text"]) > 60 and not re.search(r"[.!?:;)\"”’]$", prev["text"]))
                    or (len(prev["text"]) > 25 and re.match(r"[a-zà-ú,;)]", t) and not re.search(r"[.!?:;]$", prev["text"]))):
                prev["text"] += " " + t
            else:
                b = {"text": t, "page": page}
                if r["h"]:
                    b["h"] = True
                out.append(b)
            chars += len(t)
            cut = False
        if len(out) >= MAX_BLOCKS or chars >= MAX_CHARS:
            break
    if not seq:
        for b in out:
            b.pop("page", None)
    return out


def text_blocks(text: str) -> list[dict]:
    """Plain text → paragraphs at blank lines (or at every line when there is none)."""
    parts = re.split(r"\n\s*\n", text) if re.search(r"\n\s*\n", text) else text.split("\n")
    return [{"text": t} for t in (_WS.sub(" ", p).strip() for p in parts) if t and not _FILLER.match(t)][:MAX_BLOCKS]


# ------------------------------------------------------------------ PDF


_NARROW = set("iljtfrI.,;:!'|()[]-’ ")
_WIDE = set("mwMW%@—…")


def _em(text: str) -> float:
    """Rough width of a run in em (proportional sans / serif averages)."""
    return sum(0.29 if c in _NARROW else 0.85 if c in _WIDE else 0.66 if c.isupper() else 0.53 for c in text)


def _join(parts: list[tuple[float, str]]) -> str:
    """Runs of one line joined: a space only where the gap says so, measured with the line's own character size — the
    runs of the CVM system's PDFs split words."""
    parts = sorted(parts, key=lambda r: r[0])  # stable: runs with the same x (no Td between them) stay in content order
    if len(parts) == 1:
        return parts[0][1].strip()
    ratio = sorted((x1 - x0) / _em(a) for (x0, a), (x1, _) in zip(parts, parts[1:]) if len(a.strip()) >= 2 and x1 - x0 > 0.5)
    size = ratio[int(len(ratio) * 0.3)] if ratio else 10.0  # the tight third: runs followed by the next with no gap
    out = parts[0][1]
    for (x0, a), (x1, b) in zip(parts, parts[1:]):
        if not a.strip() or not b.strip() or out.endswith(" ") or b.startswith(" "):
            out += b
        elif x1 - x0 <= 0.5:  # position not tracked between the two
            out += (" " if (a[-1].islower() and b[0].isupper()) or (len(a) >= 4 and a[-1].isdigit() and b[0].isdigit()) else "") + b
        else:
            out += (" " if (x1 - x0) - _em(a) * size > 0.16 * size else "") + b
    return _WS.sub(" ", out).strip()


def pdf_blocks(data: bytes) -> list[dict]:
    """Paragraphs of a machine-generated PDF, by page (pdftext: no OCR; a scanned or exotic PDF gives [])."""
    try:
        items = pdftext.extract(data)
    except Exception:  # noqa: BLE001 — a PDF the simple reader cannot follow reads as "no text"
        return []
    rows: list[tuple[int, float, list]] = []
    for p, y, x, t in sorted(items, key=lambda r: (r[0], -r[1])):
        if rows and rows[-1][0] == p and abs(rows[-1][1] - y) <= 2.5:
            rows[-1][2].append((x, t))
        else:
            rows.append((p, y, [(x, t)]))
    lines = [(p, y, _join(parts)) for p, y, parts in rows]
    lines = [ln for ln in lines if ln[2] and not _FILLER.match(ln[2])]
    if not lines:
        return []
    total = sum(len(ln[2]) for ln in lines)
    letters = sum(c.isalnum() or c == " " for ln in lines for c in ln[2])
    if total and letters / total < 0.6:  # glyph codes without a usable character map
        return []
    by_len = sorted(len(ln[2]) for ln in lines)
    wide = by_len[int(len(by_len) * 0.85)]
    gaps = sorted(a[1] - b[1] for a, b in zip(lines, lines[1:]) if a[0] == b[0] and 0 < a[1] - b[1] < 60)
    lead = gaps[len(gaps) // 3] if gaps else 12.0
    out: list[dict] = []
    prev = None
    for p, y, t in lines:
        if _PAGE.match(t) and len(t) <= 14:
            continue
        new = (prev is None or prev[0] != p or (prev[1] - y) > lead * 1.6 or t[0] in "•●▪■"
               or re.match(r"(?:\d{1,2}(?:\.\d{1,2})*[.)]|[a-z]\)|\([a-z0-9]{1,3}\))\s", t) is not None
               or (len(prev[2]) < wide * 0.72 and re.search(r"[.!?:;]$", prev[2]) is not None))
        if new and prev is not None and prev[0] != p and out and not out[-1].get("h") \
                and not re.search(r"[.!?:;]$", prev[2]) and re.match(r"[a-zà-ú]", t):
            new = False
        if new or not out:
            b = {"text": t, "page": p}
            if len(t) <= 90 and not re.search(r"[.;,]$", t) and (t.isupper() or re.match(r"\d{1,2}(?:\.\d{1,2})*[.)]?\s+[A-ZÀ-Ú]", t)):
                b["h"] = True
            out.append(b)
        else:
            out[-1]["text"] += " " + t
            out[-1].pop("h", None)
        prev = (p, y, t)
        if len(out) >= MAX_BLOCKS:
            break
    return out


# ------------------------------------------------------------------ document → blocks


def blocks_of(data: bytes, kind: str) -> tuple[str | None, list[dict], str | None]:
    """(title, blocks with ids, note) of a stored document; note says why there is no text ("pt / en")."""
    title, note = None, None
    if kind == "html":
        title, bl = html_blocks(data)
    elif kind == "pdf":
        bl = pdf_blocks(data)
        if not bl:
            note = ("PDF sem texto extraível (digitalizado ou com fontes sem mapa de caracteres): use o original / "
                    "PDF without extractable text (scanned, or fonts with no character map): use the original")
    elif kind == "xml":
        s = decode(data)
        if re.search(r"<(?:html|body|div|p)\b", s[:20000], re.I):
            title, bl = html_blocks(s)
        else:
            bl = [{"text": x} for x in (_WS.sub(" ", html.unescape(y)).strip() for y in re.split(r"<[^>]+>", s)) if x][:MAX_BLOCKS]
    elif kind == "txt":
        s = decode(data)
        bl = html_blocks(s)[1] if re.search(r"<(?:p|div|table)\b", s[:20000], re.I) else text_blocks(s)
    else:
        bl, note = [], f"arquivo {kind.upper()}: sem texto para ler aqui / {kind.upper()} file: no text to read here"
    for i, b in enumerate(bl):
        b["id"] = f"b{i}"
    if not bl and note is None:
        note = "documento sem texto / document has no text"
    return title, bl, note


# ------------------------------------------------------------------ call transcripts

_NAME = r"[A-ZÀ-Ý][\w.'’\-]*(?:\s+(?:[A-ZÀ-Ý][\w.'’\-]*|de|da|do|dos|van|von|der|di|la|le)){1,4}"
_NAME_ONLY = re.compile(rf"^{_NAME}$")
_NAME_COLON = re.compile(rf"^([Oo]perator|OPERATOR|Operador(?:a)?|{_NAME})\s*:\s*(.*)$", re.S)
_QA_MARK = re.compile(rf"^([QA])\s*[-–—:]\s*({_NAME})(?:\s*[“\"].*?[”\"])?\s*(?:\{{.*\}}|<.*>)?\s*$")
_OPERATOR = re.compile(r"^(?:operator|operador(?:a)?|moderator|moderador(?:a)?)\s*:?$", re.I)
_LIST_MGMT = re.compile(r"^(?:corporate|company|management|executives?)(?:\s*participants?)?:?$|^participantes? da companhia$")
_LIST_ANALYST = re.compile(r"^(?:(?:other|conference\s*call|call|outros)\s*(?:participants?|participantes)|analysts?|analistas):?$")
_SEC_PREP = re.compile(r"^(?:presentation|prepared\s*remarks|management\s*discussion\s*section|apresentacao|opening\s*remarks):?$")
_SEC_QA = re.compile(r"^(?:questions?\s*(?:and|&)\s*answers?(?:\s*(?:section|session))?|q\s*&\s*a(?:\s*(?:section|session))?"
                     r"|question[-\s]*and[-\s]*answer(?:\s*(?:section|session))?|perguntas\s*e\s*respostas):?$")
_CALL_WORDS = re.compile(r"transcri|earnings (?:conference )?call|conference call|teleconfer|investor day|capital markets day|fireside chat", re.I)
_STOP_NAMES = {"Good Morning", "Good Afternoon", "Good Evening", "Thank You", "Forward Looking Statements", "Table Of Contents"}
_NOT_NAME = re.compile(r"(?i)\b(?:months?|ended|year|fiscal|quarter|table|note|item|total|company|inc|corp|section|part|page|statements?|"
                       r"contents|income|assets|cash|average|other|exchange|street|common stock|net)\b")
_ROLE_LINE = re.compile(r"(?i)^(?:analyst|chief|president|chair|executive|senior|vice|head|director|interim|ceo|cfo|coo|managing|co-founder|founder|general counsel|treasurer|partner)\b[^.]*\.?$")


def _squash(t: str) -> str:
    """Heading text normalised: "C O R P O R A T E  P A R T I C I P A N T S" → "corporate participants"."""
    x = t.strip().strip(".:•● ")
    if re.fullmatch(r"(?:\S\s+){5,}\S", x):  # letter-spaced
        x = re.sub(r"\s+", "", x)
        x = re.sub(r"(?i)(participants?|answers?|call|and)", r" \1 ", x)
    return re.sub(r"\s+", " ", strip_accents(x).lower()).strip()


def _split_person(t: str) -> tuple[str, str]:
    t = re.sub(r"^[\s•●▪◦■·*\-–]+", "", t).strip()
    t = re.sub(r"\s*[“\"][^”\"]{1,20}[”\"]", "", t)
    m = re.match(r"^(.{3,48}?)(?:\s+[–—-]\s+|\s*,\s+|\s*–\s*)(.+)$", t)
    return (m.group(1).strip(), m.group(2).strip()) if m else (t, "")


def _people(blocks: list[dict]) -> dict[str, dict]:
    """{name: {role, side}} from the participant lists at the top of the transcript."""
    people: dict[str, dict] = {}
    mode = None
    for b in blocks[:150]:
        for line in b["text"].split("\n"):
            line = line.replace(" | ", ", ") if "rows" in b else line
            k = _squash(line)
            if _OPERATOR.match(line.strip()) or _SEC_PREP.match(k) or _SEC_QA.match(k) or line.strip().lower().startswith("operator"):
                return people
            if _LIST_MGMT.match(k):
                mode = "mgmt"
            elif _LIST_ANALYST.match(k):
                mode = "analyst"
            elif k in ("participants", "participantes"):
                mode = mode or "mgmt"
            elif mode and len(line) <= 170:
                name, role = _split_person(line)
                if _NAME_ONLY.match(name) and name not in _STOP_NAMES and len(name.split()) <= 5:
                    people.setdefault(name, {"role": role, "side": mode})
            elif mode and len(line) > 220:
                mode = None
    return people


def transcript(blocks: list[dict]) -> dict | None:
    """Marks speaker / role / section on the blocks of a call transcript (in place; speaker lines get "turn") and
    returns {"type", "speakers": [{name, role, side, turns}], "qa"}; None (blocks untouched) when it is not one."""
    if len(blocks) < 8:
        return None
    people = _people(blocks)
    # Names that stand alone on a line several times are speakers even when no list names them.
    alone: dict[str, int] = {}
    roles: dict[str, str] = {}
    for i, b in enumerate(blocks):
        t = b["text"].strip()
        if "rows" in b or len(t) > 60:
            continue
        m = _NAME_COLON.match(t)
        nm = m.group(1) if m and not m.group(2).strip() else t if _NAME_ONLY.match(t) else None
        if nm and nm not in _STOP_NAMES and not _NOT_NAME.search(nm) and not _SEC_QA.match(_squash(nm)) and not _SEC_PREP.match(_squash(nm)):
            nxt = blocks[i + 1]["text"].strip() if i + 1 < len(blocks) else ""
            role = nxt if b.get("h") and len(nxt) <= 120 and _ROLE_LINE.match(nxt) else ""
            if role:
                roles.setdefault(nm, role)
            alone[nm] = alone.get(nm, 0) + (3 if role else 2 if m else 1)
    for b in blocks:  # "Name: what was said" lines, when the same name opens several
        m = _NAME_COLON.match(b["text"]) if "rows" not in b else None
        if m and len(m.group(2)) > 1 and m.group(1) not in _STOP_NAMES and not _NOT_NAME.search(m.group(1)):
            alone[m.group(1)] = alone.get(m.group(1), 0) + 1
    least = 2 if any("transcript" in b["text"].lower() for b in blocks[:40]) else 3
    for nm, n in alone.items():
        if n >= least and nm not in people and not _OPERATOR.match(nm):
            role = roles.get(nm, "")
            people[nm] = {"role": role, "side": "analyst" if role.lower().startswith("analyst") else ""}

    def who(text: str) -> tuple[str, str, str, str] | None:
        """(name, role, side, rest) when the block starts a turn."""
        t = text.strip()
        if _OPERATOR.match(t):
            return "Operator", "", "operator", ""
        m = _QA_MARK.match(t)
        if m:
            return m.group(2), "", "analyst" if m.group(1) == "Q" else "mgmt", ""
        m = _NAME_COLON.match(t)
        if m:
            nm, rest = m.group(1).strip(), m.group(2).strip()
            if _OPERATOR.match(nm):
                return "Operator", "", "operator", rest
            return (nm, people[nm]["role"], people[nm]["side"], rest) if nm in people else None
        if len(t) > 150:
            return None
        if t in people:
            return t, people[t]["role"], people[t]["side"], ""
        name, role = _split_person(t)
        if name in people and role and not re.search(r"[.!?]$", t):
            p = people[name]
            a, z = strip_accents(role).lower(), strip_accents(p["role"]).lower()
            if not z or a[:12] == z[:12] or z in a:
                return name, p["role"] or role, p["side"], ""
        return None

    turns = [(i, w) for i, b in enumerate(blocks) if not ("rows" in b and len(b["rows"]) > 1) and (w := who(b["text"]))]
    real = []  # entries of the participant lists look like turns: a turn is followed by speech before the next one
    for k, (i, w) in enumerate(turns):
        end = turns[k + 1][0] if k + 1 < len(turns) else len(blocks)
        if w[3] or any(not _SEC_PREP.match(_squash(blocks[j]["text"])) and not _LIST_ANALYST.match(_squash(blocks[j]["text"]))
                       for j in range(i + 1, end)):
            real.append((i, w))
    head = " ".join(b["text"] for b in blocks[:60])[:12000]
    operator = any(w[0] == "Operator" for _, w in real)
    listed = {w[0] for _, w in real if people.get(w[0], {}).get("side")}
    if len(real) < 6 or len({w[0] for _, w in real}) < 2 or not (operator or (_CALL_WORDS.search(head) and len(listed) >= 2)
                                                                or ("transcript" in head.lower() and len({w[0] for _, w in real}) >= 3)):
        return None
    # Nothing before the first "Operator" (or presentation heading) is speech: the lists above it are not turns.
    first = next((i for i, w in real if w[0] == "Operator"), real[0][0])
    prep = next((i for i, b in enumerate(blocks) if len(b["text"]) <= 60 and _SEC_PREP.match(_squash(b["text"]))), None)
    floor = min((x for x in (first, prep) if x is not None), default=0)
    starts = {i: w for i, w in real if i >= floor}
    mgmt = {n for n, p in people.items() if p["side"] == "mgmt"}

    section, cur, calls = None, None, ""
    stat: dict[str, dict] = {}
    for i, b in enumerate(blocks):
        k = _squash(b["text"]) if len(b["text"]) <= 60 else ""
        if i >= floor and k and _SEC_QA.match(k):
            section, cur = "qa", None
            b["h"] = True
            continue
        if i >= floor and k and _SEC_PREP.match(k):
            section, cur = "prepared", None
            b["h"] = True
            continue
        w = starts.get(i)
        if w:
            name, role, side, rest = w
            section = section or "prepared"
            if section == "prepared" and len(stat) >= 2 and (name == "Operator" or not operator):
                after = (rest + " " + " ".join(blocks[j]["text"] for j in range(i + 1, min(i + 3, len(blocks)))))[:900].lower()
                if re.search(r"(?:first|next) question|primeira pergunta|question[- ]and[- ]answer", after):
                    section = "qa"
                    if name != "Operator" and "question" in after and not people.get(name, {}).get("side"):
                        people.setdefault(name, {"role": ""})["side"] = side = "operator"  # a moderator with a name
                        stat.setdefault(name, {"name": name, "role": role, "side": "operator", "turns": 0})["side"] = "operator"
                        w = (name, role, side, rest)
            if not side:
                asked = calls.lower()  # the moderator's last words: "the next question is from … (name)"
                side = ("mgmt" if name in mgmt or section == "prepared" else stat[name]["side"] if name in stat else "analyst"
                        if mgmt or ("question" in asked and name.split()[-1].lower() in asked) else "mgmt")
            s = stat.setdefault(name, {"name": name, "role": role, "side": side, "turns": 0})
            s["turns"] += 1
            if w[2]:
                s["side"] = w[2]
            side = s["side"]
            calls = rest if side == "operator" else ""
            cur = {"speaker": name, "role": s["role"] or role,
                   "section": "operator" if side == "operator" else "prepared" if section == "prepared"
                   else "question" if side == "analyst" else "answer"}
            if rest:
                b["text"] = rest
            else:
                b["turn"] = True
            b.update({a: z for a, z in cur.items() if z})
            b.pop("h", None)
            continue
        if cur:
            t = b["text"].strip()
            if t in ("Q", "A") and i and blocks[i - 1].get("turn"):
                b["turn"] = True
                stat[cur["speaker"]]["side"] = "analyst" if t == "Q" else "mgmt"
                cur["section"] = "question" if t == "Q" else "answer"
            elif i and blocks[i - 1].get("turn") and len(t) <= 120 and "rows" not in b and (
                    (cur["role"] and strip_accents(t).lower() == strip_accents(cur["role"]).lower()) or _ROLE_LINE.match(t)):
                b["turn"] = True
                cur["role"] = cur["role"] or t
                stat[cur["speaker"]]["role"] = stat[cur["speaker"]]["role"] or t
            elif cur["section"] == "operator":
                calls += " " + t
            b.update({a: z for a, z in cur.items() if z})
            b.pop("h", None)
    return {"type": call_type(head), "speakers": sorted(stat.values(), key=lambda s: -s["turns"]),
            "qa": any(b.get("section") == "question" for b in blocks)}


def merge_turns(blocks: list[dict]) -> list[dict]:
    """The blocks of a transcript without its speaker / role lines (kept as marks on the paragraphs they introduce)."""
    out = [b for b in blocks if not b.pop("turn", False)]
    for i, b in enumerate(out):
        b["id"] = f"b{i}"
    return out


def call_type(head: str) -> str:
    h = head.lower()
    if "capital markets day" in h:
        return "cmd"
    if "investor day" in h or "analyst day" in h:
        return "investorday"
    if re.search(r"earnings|results (?:conference )?call|quarter|trimestre|resultados", h[:3000]):
        return "earnings"
    if re.search(r"acquisition|merger|business combination|combination between", h[:4000]):
        return "ma"
    return "conference"


# ------------------------------------------------------------------ topics (a small labelled dictionary, not a model)

# id: (pt, en, what is added to an EDGAR full-text query for the topic, pattern over accent-free lower-case text)
TOPICS: dict[str, tuple[str, str, str, str]] = {
    "genai": ("IA generativa", "Generative AI", '"generative ai"', r"generative ai|generative artificial intelligence|ia generativa|large language models?|\bllms?\b|genai"),
    "ai": ("IA e aprendizado de máquina", "AI & Machine Learning", '"machine learning"', r"artificial intelligence|machine learning|inteligencia artificial|aprendizado de maquina|deep learning"),
    "cloud": ("Computação em nuvem", "Cloud Computing", '"cloud computing"', r"\bcloud\b|computacao em nuvem|nuvem publica|data ?cent(?:er|re)s?"),
    "automation": ("Automação", "Automation", "automation", r"automation|automated|robotic|automacao|robotizacao"),
    "revenue": ("Receita", "Revenue", "revenue", r"\brevenues?\b|net sales|receitas?\b|faturamento"),
    "margins": ("Margens", "Margins", '"gross margin"', r"\bmargins?\b|\bmargem|\bmargens\b|\bebitda\b"),
    "guidance": ("Projeções (guidance)", "Guidance", "guidance", r"\bguidance\b|outlook|projecoes|projecao"),
    "capex": ("Investimentos (capex)", "Capex", '"capital expenditures"', r"\bcapex\b|capital expenditures?|investimentos de capital"),
    "dividends": ("Dividendos e recompras", "Dividends & Buybacks", "dividend", r"dividends?\b|share repurchase|buybacks?|dividendos|juros sobre (?:o )?capital|\bjcp\b|recompra"),
    "debt": ("Dívida", "Debt", "indebtedness", r"indebtedness|senior notes|credit facility|leverage|endividamento|divida liquida|debentures?"),
    "ma": ("Fusões e aquisições", "M&A", "acquisition", r"\bacquisitions?\b|\bmerger\b|aquisic(?:ao|oes)|incorporacao|fusao"),
    "tariffs": ("Tarifas", "Tariffs", "tariffs", r"\btariffs?\b|\btarifas? (?:de importacao|comercia)|tarifaco"),
    "inflation": ("Inflação", "Inflation", "inflation", r"\binflation\b|inflacao|\bipca\b"),
    "rates": ("Juros e política monetária", "Rates & Monetary Policy", '"monetary policy"', r"monetary policy|interest rates?|federal funds|politica monetaria|taxa selic|\bcopom\b"),
    "climate": ("Clima e energia", "Climate & Energy", '"climate change"', r"climate change|greenhouse|renewable|emissions?\b|mudancas climaticas|energia renovavel|\besg\b"),
    "cyber": ("Cibersegurança", "Cybersecurity", "cybersecurity", r"cyber ?security|data breach|ciberseguranca|seguranca cibernetica"),
    "legal": ("Litígios e regulação", "Litigation & Regulation", "litigation", r"litigation|lawsuit|legal proceedings|litigio|processo judicial|contingencias"),
}
_TOPIC_RX = {k: re.compile(v[3]) for k, v in TOPICS.items()}


def topics_of(text: str) -> list[dict]:
    """[{id, n}] by number of mentions (dictionary above)."""
    t = strip_accents(text).lower()
    out = [{"id": k, "n": len(rx.findall(t))} for k, rx in _TOPIC_RX.items()]
    return sorted((x for x in out if x["n"]), key=lambda x: -x["n"])


def has_topic(text: str, topic: str) -> bool:
    rx = _TOPIC_RX.get(topic)
    return bool(rx and rx.search(strip_accents(text).lower()))


# ------------------------------------------------------------------ query → excerpts


def query_terms(q: str) -> tuple[list[str], list[str]]:
    """(phrases, words) of a search, accent-free lower case; excluded terms and OR/AND are left out."""
    phrases, words = [], []
    for minus, ph, w in re.findall(r'(-?)"([^"]*)"|(\S+)', q or ""):
        if minus or (w.startswith("-") and len(w) > 1) or w.upper() in ("AND", "OR", "NOT"):
            continue
        t = strip_accents((ph or w).strip().strip("'\"*,;")).lower()
        if re.search(r"\w", t):
            (phrases if ph and " " in t else words).append(re.sub(r"\s+", " ", t))
    return phrases, words


def term_regex(q: str) -> re.Pattern | None:
    ph, ws = query_terms(q)
    alts = [re.escape(x).replace(r"\ ", r"\s+") for x in sorted(ph, key=len, reverse=True)]
    alts += [re.escape(x) + r"\w{0,3}" if len(x) > 3 else re.escape(x) for x in sorted(ws, key=len, reverse=True)]
    return re.compile(r"(?<!\w)(?:" + "|".join(alts) + r")(?!\w)") if alts else None


H0, H1 = "\x02", "\x03"


def fold(text: str) -> str:
    """Accent-free lower case of the same length (offsets stay valid on the original)."""
    out = strip_accents(text).lower()
    if len(out) == len(text):
        return out
    return "".join((strip_accents(c).lower() or " ")[0] for c in text)


def mark(text: str, rx: re.Pattern | None, width: int = 420) -> tuple[str, int]:
    """(window of the text around the first hit with \\x02…\\x03 marks, number of hits in the whole text)."""
    hits = [m.span() for m in rx.finditer(fold(text))] if rx else []
    if not hits:
        return (text[:width] + (" …" if len(text) > width else "")), 0
    a = 0
    if len(text) > width:
        a = max(0, hits[0][0] - width // 3)
        if a:
            sp = text.find(" ", a)
            a = sp + 1 if 0 <= sp < hits[0][0] else a
    z = min(len(text), a + width)
    out, i = ("… " if a else ""), a
    for s, e in hits:
        if s < a or e > z:
            continue
        out += text[i:s] + H0 + text[s:e] + H1
        i = e
    return out + text[i:z] + (" …" if z < len(text) else ""), len(hits)


def excerpts(blocks: list[dict], q: str, limit: int = 5, section: str | None = None) -> dict:
    """{total, hits, items}: the paragraphs that match the query, best first (the whole query before part of it), each
    with its page or speaker. total = matching paragraphs, hits = occurrences in the document."""
    rx = term_regex(q)
    if rx is None:
        return {"total": 0, "hits": 0, "items": []}
    phrases, words = query_terms(q)
    need = len(phrases) + len(words)
    found, hits = [], 0
    for i, b in enumerate(blocks):
        if section and b.get("section") != section:
            continue
        f = fold(b["text"])
        n = len(rx.findall(f))
        if not n:
            continue
        hits += n
        flat = re.sub(r"\s+", " ", f)
        got = sum(1 for p in phrases if p in flat) + sum(1 for w in words if w in f)
        # prose before tables and headings
        found.append((got, min(n, 4) * 0.5 - (3 if b.get("h") else 0) - (2 if "rows" in b or sum(c.isdigit() for c in f) > len(f) * 0.22 else 0), -i, i))
    pool = [x for x in found if x[0] >= need] or found
    pool.sort(reverse=True)
    items = []
    for x in pool[:limit]:
        b = blocks[x[3]]
        text, n = mark(b["text"].replace("\n", " ; "), rx)
        items.append({"id": b["id"], "idx": x[3], "text": text, "n": n,
                      **{k: b[k] for k in ("page", "speaker", "role", "section", "h") if b.get(k)}})
    return {"total": len(pool), "hits": hits, "items": items}


# ------------------------------------------------------------------ facts read from the text

_MONEY = re.compile(r"(?:US\$|R\$|\$|€|£)\s?\d[\d.,]*(?:\s?(?:trillion|billion|million|thousand|trilh(?:ão|ões)|bilh(?:ão|ões)|milh(?:ão|ões)|mil|bi|mi|bn|mn)\b)?", re.I)
_PCT = re.compile(r"[-+]?\d{1,3}(?:[.,]\d{1,2})?\s?%")
_EN_MONTHS = "January February March April May June July August September October November December".split()
_PT_MONTHS = "janeiro fevereiro março abril maio junho julho agosto setembro outubro novembro dezembro".split()
_DATE_EN = re.compile(r"\b(" + "|".join(_EN_MONTHS) + r")\s+(\d{1,2}),\s+(\d{4})")
_DATE_PT = re.compile(r"\b(\d{1,2})º?\s+de\s+(" + "|".join(_PT_MONTHS) + r")\s+de\s+(\d{4})", re.I)
_DATE_NUM = re.compile(r"\b(\d{2})/(\d{2})/(\d{4})\b")
_EXCH = re.compile(r"\b(?:NASDAQ|NYSE(?: American| Arca)?|Nasdaq(?: Global(?: Select)?| Capital)?(?: Market)?|New York Stock Exchange)"
                   r"\s*[:,]\s*[“\"]?([A-Z]{1,5}(?:[.-][A-Z])?)\b[”\"]?")
_SCALE = {"trillion": 1e12, "billion": 1e9, "bn": 1e9, "bi": 1e9, "million": 1e6, "mn": 1e6, "mi": 1e6, "thousand": 1e3, "mil": 1e3}


def dates_in(text: str) -> list[str]:
    out = [(int(m.group(3)), _EN_MONTHS.index(m.group(1)) + 1, int(m.group(2))) for m in _DATE_EN.finditer(text)]
    out += [(int(m.group(3)), _PT_MONTHS.index(m.group(2).lower()) + 1, int(m.group(1))) for m in _DATE_PT.finditer(text)]
    out += [(int(m.group(3)), int(m.group(2)), int(m.group(1))) for m in _DATE_NUM.finditer(text)]
    return [f"{y:04d}-{mo:02d}-{d:02d}" for y, mo, d in out if 1990 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31]


def _window(text: str, s: int, e: int, pad: int = 70) -> str:
    a, z = max(0, s - pad), min(len(text), e + pad)
    if a:
        a = text.find(" ", a, s) + 1 or a
    return ("…" if a else "") + text[a:z].strip() + ("…" if z < len(text) else "")


def amount(s: str) -> float:
    """"US$ 1.5 billion" → 1.5e9, "R$ 2,3 bilhões" → 2.3e9 (Brazilian separators after R$)."""
    m = re.search(r"\d[\d.,]*", s)
    if not m:
        return 0.0
    d = m.group(0).rstrip(".,")
    d = d.replace(".", "").replace(",", ".") if s.upper().startswith("R$") else d.replace(",", "")
    try:
        v = float(d)
    except ValueError:
        return 0.0
    w = strip_accents(s[m.end():]).lower().strip()
    for k, f in (("trilh", 1e12), ("bilh", 1e9), ("milh", 1e6)):
        if w.startswith(k):
            return v * f
    return v * _SCALE.get(w, 1)


def facts(blocks: list[dict], today: str) -> dict:
    """Figures and dates of the text with where they are (block index); exchange-quoted tickers; no model involved."""
    money: dict[str, dict] = {}
    pct: dict[str, dict] = {}
    dates: dict[str, dict] = {}
    tick: dict[str, int] = {}
    for i, b in enumerate(blocks):
        if "rows" in b:
            continue
        t = b["text"]
        for m in _MONEY.finditer(t):
            k = re.sub(r"\s+", " ", m.group(0)).strip().rstrip(".,")
            money.setdefault(k, {"value": k, "n": 0, "idx": i, "context": _window(t, *m.span())})["n"] += 1
        for m in _PCT.finditer(t):
            k = m.group(0).replace(" ", "")
            pct.setdefault(k, {"value": k, "n": 0, "idx": i, "context": _window(t, *m.span())})["n"] += 1
        if len(t) < 6000:
            for d in dates_in(t):
                dates.setdefault(d, {"date": d, "n": 0, "idx": i, "context": t[:150] + ("…" if len(t) > 150 else "")})["n"] += 1
        for m in _EXCH.finditer(t):
            tick[m.group(1)] = tick.get(m.group(1), 0) + 1
    big = sorted(money.values(), key=lambda x: -amount(x["value"]))[:8]
    keep = list({x["value"]: x for x in big + sorted(money.values(), key=lambda x: -x["n"])[:8]}.values())
    return {"words": sum(len(b["text"].split()) for b in blocks), "paragraphs": len(blocks),
            "pages": max((b.get("page") or 0 for b in blocks), default=0) or None,
            "money": keep[:12], "percents": sorted(pct.values(), key=lambda x: -x["n"])[:10],
            "future_dates": sorted((x for x in dates.values() if x["date"] >= today), key=lambda x: x["date"])[:12],
            "dates": sorted((x for x in dates.values() if x["date"] < today), key=lambda x: -x["n"])[:8],
            "us_tickers": [k for k, _ in sorted(tick.items(), key=lambda x: -x[1])][:8]}
