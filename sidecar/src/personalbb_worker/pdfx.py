"""Layout-aware PDF extraction with pdfplumber (pack "pdf"): tables of any filing (DOCS → TBLX, CSV export), the
fields of a credit-rating agency report (RATG) and the debt maturity schedule of financial-statement notes (DDIS).

Documents come only through the document viewer (docviewer.fetch: the CVM / regulator hosts it allows, stored once
by SHA-256), so what is parsed is exactly what the viewer shows, and every result carries that SHA-256 and the page
numbers it came from. The stdlib reader (pdftext.py / doctext.py) stays the first, fast path for plain text;
pdfplumber is the layout-aware step after it, and the AI reading (RATG's /api/ipe/ai) is the fallback only when this
parse finds nothing. Parsed results are cached per document hash and parser version in kv `pdfx:*` (reading history:
personal for the assistant, like `doc:`).

Without the pack the routes answer 424 (packs.PackMissing) and the UI shows the install card.
"""

import io
import json
import re
import unicodedata
from datetime import date

from . import ai_exposure, docviewer, qlcore, store
from .net import now_iso

VERSION = "2"
MAX_PAGES = 80          # pages read per document for tables / rating reports
DDIS_MAX_PAGES = 400    # financial statements: the borrowings note of a large DFP sits past page 80
MAX_TABLES = 200
TEXT_SETTINGS = {"vertical_strategy": "text", "horizontal_strategy": "text", "snap_tolerance": 3,
                 "join_tolerance": 3, "intersection_tolerance": 5, "min_words_vertical": 2, "min_words_horizontal": 1}


# ------------------------------------------------------------------ basics

def _plain(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


def _open(data: bytes):
    qlcore.need(qlcore.PDF)
    import pdfplumber  # noqa: PLC0415  (pack "pdf": never at module level)
    return pdfplumber.open(io.BytesIO(data))


def _cell(c) -> str:
    return re.sub(r"\s+", " ", str(c)).strip() if c is not None else ""


def br_number(s: str) -> float | None:
    """'1.234.567' → 1234567, '(1.234,5)' → −1234.5, '1,234.5' (EN) → 1234.5, '-' / '—' → None."""
    t = (s or "").strip().replace("R$", "").replace("US$", "").replace(" ", " ").strip()
    if not t or t in {"-", "—", "–", "n/a", "N/A"}:
        return None
    neg = t.startswith("(") and t.endswith(")") or t.startswith("-") or t.startswith("−")
    t = t.strip("()-−+ ").replace(" ", "")
    if not re.fullmatch(r"\d[\d.,]*", t):
        return None
    if "," in t and "." in t:
        if t.rfind(",") > t.rfind("."):
            t = t.replace(".", "").replace(",", ".")
        else:
            t = t.replace(",", "")
    elif "," in t:
        head, _, tail = t.rpartition(",")
        t = t.replace(",", "") if len(tail) == 3 and head else t.replace(",", ".")
    elif t.count(".") >= 1:
        head, _, tail = t.rpartition(".")
        if len(tail) == 3 and (t.count(".") > 1 or len(head) <= 3):
            t = t.replace(".", "")
    try:
        v = float(t)
    except ValueError:
        return None
    return -v if neg else v


def _numeric_share(rows: list[list[str]]) -> float:
    cells = [c for r in rows for c in r if c]
    return sum(br_number(c) is not None for c in cells) / len(cells) if cells else 0.0


def tables_of(pdf, pages=None, text_fallback: bool = True) -> list[dict]:
    """Tables per page: ruled tables first (pdfplumber "lines"); pages without any use the "text" strategy, kept
    only when the table looks like data (≥ 2 rows, ≥ 2 columns, ≥ 25 % numeric cells)."""
    out = []
    last = max(pages) if pages else MAX_PAGES
    for p in pdf.pages[:last]:
        n = p.page_number
        if pages and n not in pages:
            continue
        found = [(t, "lines") for t in p.find_tables()]
        if not found and text_fallback:
            found = [(t, "text") for t in p.find_tables(TEXT_SETTINGS)]
        for i, (t, strategy) in enumerate(found):
            rows = [[_cell(c) for c in r] for r in t.extract()]
            rows = [r for r in rows if any(r)]
            if len(rows) < 2 or max(len(r) for r in rows) < 2:
                continue
            if strategy == "text" and _numeric_share(rows) < 0.25:
                continue
            out.append({"page": n, "index": i, "strategy": strategy, "bbox": [round(x, 1) for x in t.bbox],
                        "n_rows": len(rows), "n_cols": max(len(r) for r in rows), "rows": rows})
            if len(out) >= MAX_TABLES:
                return out
    return out


def page_texts(pdf, limit: int = MAX_PAGES) -> list[tuple[int, str]]:
    return [(p.page_number, p.extract_text() or "") for p in pdf.pages[:limit]]


# ------------------------------------------------------------------ rating reports

_NAT = r"(?:br|BR)?(?:AAA|AA|A|BBB|BB|B|CCC|CC|C|D|RD|SD)[+-]?(?:\s?\((?:bra|exp\)?\s?\(bra|BRA)\)|\.br\b)"
_NAT2 = r"\bbr(?:AAA|AA|A|BBB|BB|B|CCC|CC|C|D)[+-]?\b"
_MOODYS_NAT = r"\b(?:Aaa|Aa[123]|A[123]|Baa[123]|Ba[123]|B[123]|Caa[123]|Ca|C)\.br\b"
_GLOBAL = r"(?<![A-Za-z(])(?:AAA|AA[+-]?|A[+-]?|BBB[+-]?|BB[+-]?|B[+-]?|CCC[+-]?|CC|RD|SD|D)(?![A-Za-z.(+-])"
_MOODYS = r"\b(?:Aaa|Aa[123]|A[123]|Baa[123]|Ba[123]|B[123]|Caa[123]|Ca)\b(?!\.br)"
_RATING = re.compile(f"({_NAT}|{_NAT2}|{_MOODYS_NAT})")
_RATING_GLOBAL = re.compile(f"({_MOODYS}|{_GLOBAL})")
# In running text a global-scale grade counts only when quoted ('BB+', ‘Ba1’) or right after a rating word ("IDR BB+"):
# a bare "A" is also the Portuguese article.
_Q = "['‘’\"“”]"
_GLOBAL_TEXT = re.compile(_Q + r"\s*(" + _MOODYS + "|" + _GLOBAL + r")\s*" + _Q + "|"
                          r"(?:ratings?|nota|idrs?|cfr)\s+(?:de\s+|em\s+|of\s+|at\s+)?"
                          r"(AAA|AA[+-]?|A[+-]|BBB[+-]?|BB[+-]?|B[+-]|CCC[+-]?|Aaa|Aa[123]|A[123]|Baa[123]|Ba[123]|B[123]|Caa[123])(?![\w(.])")
_COLON_GLOBAL = re.compile(r":\s*(AAA|AA[+-]?|A[+-]|BBB[+-]?|BB[+-]?|B[+-]|CCC[+-]?|Aaa|Aa[123]|A[123]|Baa[123]|Ba[123]|B[123]|Caa[123])(?![\w(.])")
_PRINT_HEADER = re.compile(r"^\s*\d{1,2}/\d{1,2}/\d{2,4},?\s+\d{1,2}:\d{2}(?:\s*[AP]M)?\s*", re.I)
_MONTHS = {m: i for i, ms in enumerate([("jan", "janeiro", "january"), ("fev", "feb", "fevereiro", "february"),
                                         ("mar", "marco", "march"), ("abr", "apr", "abril", "april"), ("mai", "may", "maio"),
                                         ("jun", "junho", "june"), ("jul", "julho", "july"), ("ago", "aug", "agosto", "august"),
                                         ("set", "sep", "sept", "setembro", "september"), ("out", "oct", "outubro", "october"),
                                         ("nov", "novembro", "november"), ("dez", "dec", "dezembro", "december")], 1) for m in ms}
_DATELINE = re.compile(r"(?:rio de janeiro|sao paulo|nova york|new york|londres|london|chicago|toronto|mexico|buenos aires)"
                       r"\s*[,\-–—]\s*(\d{1,2})\s+(?:de\s+)?([a-z]{3,9})\.?\s+(?:de\s+)?(\d{4})")
_OUTLOOK = [("estável", r"\best[aá]vel\b|\bstable\b"), ("positiva", r"\bpositiv[ao]\b|\bpositive\b"),
            ("negativa", r"\bnegativ[ao]\b|\bnegative\b"), ("em desenvolvimento", r"em desenvolvimento|\bdeveloping\b|\bevolving\b"),
            ("observação", r"\bobserva[cç][aã]o\b|\bcreditwatch\b|rating watch|\bwatch\b")]
_ACTIONS = [("afirmação", r"\bafirm|\baffirm|\breafirm"), ("elevação", r"\belev[ao]u?|\bupgrad|\bsob[ei]"),
            ("rebaixamento", r"\brebaix|\bdowngrad"), ("atribuição", r"\batribu|\bassign|\binici"),
            ("retirada", r"\bretir|\bwithdr")]
_RATING_WORD = re.compile(r"\brating|\bnota|\bclassifica|\bidr\b|\bcfr\b", re.I)
_INSTRUMENT = re.compile(r"deb[eê]ntures?|emiss[aã]o|s[eé]rie|notes|bonds?|cri\b|cra\b|nota comercial|cotas|"
                         r"rating corporativo|corporate|emissor|issuer|idr|cfr|longo prazo|curto prazo|long-term|short-term", re.I)


def _outlook(text: str) -> str | None:
    p = _plain(text)
    for name, rx in _OUTLOOK:
        if re.search(rx, p):
            return name
    return None


def _action(text: str) -> str | None:
    p = _plain(text)
    for name, rx in _ACTIONS:
        if re.search(rx, p):
            return name
    return None


def _scale(token: str, ctx: str = "") -> str:
    """National-scale grades always carry the agency's marker — Fitch '(bra)', S&P 'br' prefix, Moody's '.br'; a grade
    without it is global scale (local or foreign currency, which `ctx` may name)."""
    if re.search(r"\(bra\)|\.br\b|^br", token, re.I):
        return "nacional"
    return "global"


def _report_date(first: str, full: str) -> str | None:
    """The report's dateline ("Fitch Ratings - Rio de Janeiro - 12 Mar 2026", "São Paulo, 5 de agosto de 2025"),
    else the first date of the first page outside a browser print header."""
    for text in (first, full):
        m = _DATELINE.search(_plain(text))
        if m and m.group(2) in _MONTHS:
            try:
                return date(int(m.group(3)), _MONTHS[m.group(2)], int(m.group(1))).isoformat()
            except ValueError:
                pass
    body = "\n".join(_PRINT_HEADER.sub("", ln) for ln in first.splitlines())
    ds = _dates(body) or _dates(full)
    return ds[0] if ds else None


def _dates(text: str) -> list[str]:
    from . import doctext
    return doctext.dates_in(text)


def rating_report(data: bytes) -> dict:
    """Agency, ratings (instrument, grade, scale, outlook, action, page), report date from a rating report PDF.
    Tables first (rows with a rating in a cell), then lines of text with a rating next to a rating word."""
    from . import iperatings
    with _open(data) as pdf:
        texts = page_texts(pdf)
        tabs = tables_of(pdf, pages=set(range(1, 6)))
    full = "\n".join(t for _, t in texts)
    agency = iperatings.agency_of(_plain("\n".join(t for _, t in texts[:2]))) or iperatings.agency_of(_plain(full))
    found, seen = [], set()
    # 1) tables: instrument | rating | outlook rows
    for t in tabs:
        header = " ".join(t["rows"][0])
        for r in t["rows"][1:] if len(t["rows"]) > 1 else []:
            line = " | ".join(r)
            m = _RATING.search(line)
            if not m and _RATING_WORD.search(header + " " + line):  # a global grade only as a whole cell
                m = next((x for x in (_RATING_GLOBAL.fullmatch(c.strip()) for c in r) if x), None)
            if not m:
                continue
            tok = m.group(1).strip()
            inst = next((c for c in r if c and not _RATING.search(c) and not _RATING_GLOBAL.fullmatch(c.strip())
                         and _outlook(c) is None), None)
            key = (tok, inst)
            if key in seen:
                continue
            seen.add(key)
            found.append({"instrument": inst, "rating": tok, "scale": _scale(tok, header + " " + line),
                          "outlook": _outlook(line) or _outlook(header), "action": _action(line), "page": t["page"],
                          "from": "table"})
    # 2) text lines
    if not found:
        for page_no, text in texts:
            lines = text.splitlines()
            for i, line in enumerate(lines):
                m = _RATING.search(line) or _GLOBAL_TEXT.search(line)
                if not m and _RATING_WORD.search(line):  # "Rating de emissor em escala global: BB-"
                    m = _COLON_GLOBAL.search(line)
                if not m:
                    continue
                tok = next(g for g in m.groups() if g).strip()
                ctx = " ".join(lines[max(0, i - 1):i + 2])
                inst_line = line if _INSTRUMENT.search(line) else (lines[i - 1] if i and _INSTRUMENT.search(lines[i - 1]) else line)
                inst = re.sub(r"\s+", " ", _PRINT_HEADER.sub("", inst_line)).strip()[:160]
                key = (tok, inst)
                if key in seen:
                    continue
                seen.add(key)
                found.append({"instrument": inst, "rating": tok, "scale": _scale(tok, ctx), "outlook": _outlook(line) or _outlook(ctx),
                              "action": _action(line) or _action(ctx), "page": page_no, "from": "text"})
                if len(found) >= 20:
                    break
    first = texts[0][1] if texts else ""
    return {"ok": bool(found), "agency": agency, "ratings": found, "date": _report_date(first, full),
            "outlook": next((f["outlook"] for f in found if f["outlook"]), None) or _outlook(first),
            "action": next((f["action"] for f in found if f["action"]), None) or _action(first),
            "pages": len(texts), "parser": f"pdfplumber v{VERSION}"}


# ------------------------------------------------------------------ debt maturity schedule

_DEBT_PAGE = re.compile(r"emprestimos(?: e |, )financiamentos|emprestimos|financiamentos|debentures|borrowings|"
                        r"loans and financing|endividamento")
_MATURITY_PAGE = re.compile(r"vencimento|cronograma|amortiza|maturity|maturities|longo prazo|nao circulante")
_YEAR_LABEL = re.compile(r"^(?:(?:a partir de|apos|após|acima de|after|from|de)\s+)?(20\d\d)(?:\s*(?:em diante|e seguintes|"
                         r"onwards|and thereafter|a 20\d\d|-\s*20\d\d|\+))?$", re.I)
_UNIT = [(1e3, r"em milhares|r\$\s?mil\b|milhares de reais|in thousands|thousands of"),
         (1e6, r"em milh[oõ]es|r\$\s?milh|r\$\s?mm\b|milh[oõ]es de reais|in millions|millions of")]


def _unit(text: str) -> tuple[float, str]:
    p = _plain(text)
    for scale, rx in _UNIT:
        if re.search(_plain(rx), p):
            return scale, "R$ mil" if scale == 1e3 else "R$ milhões"
    return 1.0, "R$ (unidade não indicada / unit not stated)"


def _year_of(label: str) -> tuple[str | None, bool]:
    lab = _plain(label).strip().rstrip(":")
    m = _YEAR_LABEL.match(lab)
    if not m:
        return None, False
    open_end = bool(re.search(r"a partir|apos|acima|after|from|em diante|seguintes|onwards|thereafter|\+", lab)) or \
        bool(re.search(r"20\d\d\s*(?:a|-)\s*20\d\d", lab))
    return m.group(1), open_end


def _rows_schedule(rows: list[list[str]]) -> list[dict]:
    """(year, value) from a table whose first cell is a year ('2027', 'Após 2030', '2031 em diante'); the value is the
    'Total' column when the header names one, else the last number of the row."""
    header = [_plain(c) for c in rows[0]] if rows else []
    total_col = next((j for j, c in enumerate(header) if c.strip() in ("total", "consolidado")), None)
    out = []
    for r in rows:
        if not r:
            continue
        year, open_end = _year_of(r[0])
        if not year:
            continue
        vals = [br_number(c) for c in r[1:]]
        v = None
        if total_col is not None and total_col - 1 < len(vals) and total_col >= 1:
            v = vals[total_col - 1]
        if v is None:
            v = next((x for x in reversed(vals) if x is not None), None)
        if v is None:
            continue
        out.append({"year": int(year), "label": r[0], "open_end": open_end, "value": v})
    return out


def _lines_schedule(text: str) -> list[dict]:
    """Year-first text lines ('2027 1.234 2.345', '2029 - 2031 83,675 …', 'Após 2030 4.500'): the label is the longest
    run of leading words that reads as a year label; the value is the line's last number."""
    out = []
    for line in text.splitlines():
        parts = line.strip().split()
        if len(parts) < 2:
            continue
        for k in range(min(4, len(parts) - 1), 0, -1):
            label = " ".join(parts[:k])
            year, open_end = _year_of(label)
            if year:
                nums = [x for x in (br_number(p) for p in parts[k:]) if x is not None]
                if nums:
                    out.append({"year": int(year), "label": label, "open_end": open_end, "value": nums[-1]})
                break
    return out


_YEAR_TOK = re.compile(r"20\d\d")
_CURRENT = re.compile(r"(?<!non-)(?<!non )(?<!nao )\b(?:current|circulante)\b")
_AFTER = re.compile(r"\b(?:after|apos|acima de|a partir de|em diante|thereafter|onwards)\b")


def _trailing_numbers(line: str) -> list[float]:
    """The numbers at the end of a line ('-' counts as 0), stopping at the first word."""
    vals = []
    for tok in reversed(line.split()):
        if tok in ("-", "—", "–"):
            vals.append(0.0)
            continue
        v = br_number(tok)
        if v is None:
            break
        vals.append(v)
    return vals[::-1]


def _transposed_schedule(text: str) -> list[dict]:
    """Sections laid out with the years as column headers — 'Current | 2027 | 2028 | 2029 | After 2029 | Subtotal |
    Total' — and a total row of numbers under them (the borrowings and debentures notes of most DFP/ITR). The row is
    mapped only when its count matches the header and, when a subtotal column exists, the years add up to it."""
    lines = text.splitlines()
    out = []
    for i, ln in enumerate(lines):
        toks = ln.split()
        # a year right after "after / após / from" names the open-ended column, not another year
        years = [int(x) for k, x in enumerate(toks) if _YEAR_TOK.fullmatch(x)
                 and not (k and _plain(toks[k - 1]) in ("after", "apos", "from", "acima", "de", "thereafter"))]
        if len(years) < 2 or years != sorted(years) or len(set(years)) != len(years):
            continue
        if any(br_number(x) is not None and not _YEAR_TOK.fullmatch(x) for x in toks):
            continue  # a data row, not a header
        region = _plain(" ".join(lines[max(0, i - 3):i + 3]))
        has_cur, has_after = bool(_CURRENT.search(region)), bool(_AFTER.search(region))
        has_sub, has_tot = "subtotal" in region, bool(re.search(r"\btotal\b", region.replace("subtotal", "")))
        want = has_cur + len(years) + has_after + has_sub + has_tot
        picked = None
        for j in range(i + 1, min(len(lines), i + 14)):
            nums = _trailing_numbers(lines[j])
            if len(nums) != want:
                continue
            words = lines[j].split()
            label = " ".join(words[:len(words) - len(nums)])
            if not label or re.search(r"\btotal\b", _plain(label)):
                picked = (nums, label, True)  # the unlabelled / total row: the last one wins
            elif picked is None:
                picked = (nums, label, False)
        if not picked:
            continue
        nums, label, _ = picked
        k = 0
        cur = nums[k] if has_cur else None
        k += has_cur
        ys = nums[k:k + len(years)]
        k += len(years)
        after = nums[k] if has_after else None
        k += has_after
        sub = nums[k] if has_sub else None
        if sub is not None and abs(sum(ys) + (after or 0) - sub) > max(2.0, abs(sub) * 0.005):
            continue  # the columns do not add up: wrong mapping, not a schedule
        rows = []
        if cur is not None:
            rows.append({"year": years[0] - 1, "label": "Circulante (12 meses) / Current (12 months)", "open_end": False,
                         "current": True, "value": cur})
        rows += [{"year": y, "label": str(y), "open_end": False, "value": v} for y, v in zip(years, ys)]
        if after is not None:
            rows.append({"year": years[-1] + 1, "label": f"Após {years[-1]} / After {years[-1]}", "open_end": True, "value": after})
        out.append({"rows": rows, "row_label": label or None, "checked": sub is not None, "header": ln.strip()})
    return out


def debt_maturities(data: bytes) -> dict:
    """Per-year maturities of loans, financing and debentures from financial-statement notes, on the pages that name
    borrowings and a maturity schedule. Two layouts: years down the first column (a table, or text lines), and years
    across the header with a total row (each such section — borrowings, debentures — checked against its subtotal and
    added up by year). The layout with the most distinct years wins; page(s), unit and the raw rows come back so the
    numbers can be checked against the document."""
    with _open(data) as pdf:
        texts = page_texts(pdf, DDIS_MAX_PAGES)
        pages = {n for n, t in texts if _DEBT_PAGE.search(_plain(t)) and _MATURITY_PAGE.search(_plain(t))}
        tabs = tables_of(pdf, pages=pages) if pages else []
    by_page = dict(texts)
    cands = []
    for t in tabs:
        rows = _rows_schedule(t["rows"])
        if len({r["year"] for r in rows}) >= 2:
            cands.append({"page": t["page"], "pages": [t["page"]], "from": f"table:{t['strategy']}", "rows": rows, "table": t["rows"]})
    for n in sorted(pages):
        rows = _lines_schedule(by_page[n])
        if len({r["year"] for r in rows}) >= 2:
            cands.append({"page": n, "pages": [n], "from": "text", "rows": rows, "table": None})
    sections = [{**sec, "page": n} for n in sorted(pages) for sec in _transposed_schedule(by_page[n])]
    if sections:
        total: dict[tuple, dict] = {}
        for sec in sections:
            for r in sec["rows"]:
                key = (r["year"], r["open_end"], r.get("current", False))
                cur = total.setdefault(key, {**r, "value": 0.0})
                cur["value"] += r["value"]
        cands.append({"page": sections[0]["page"], "pages": sorted({x["page"] for x in sections}), "from": "text:columns",
                      "rows": list(total.values()), "table": None,
                      "sections": [{"page": x["page"], "label": x["row_label"], "header": x["header"], "checked": x["checked"],
                                    "rows": x["rows"]} for x in sections]})
    if not cands:
        return {"ok": False, "pages_checked": sorted(pages), "rows": [], "parser": f"pdfplumber v{VERSION}",
                "reason": {"pt": "nenhuma tabela de vencimentos encontrada nas notas de empréstimos",
                           "en": "no maturity table found in the borrowings notes"}}
    best = max(cands, key=lambda c: (len({r["year"] for r in c["rows"]}), c["from"] == "text:columns", -c["page"]))
    scale, unit = _unit(by_page.get(best["page"], ""))
    if scale == 1.0:  # the unit is usually stated once, at the top of the statements
        scale, unit = _unit("\n".join(t for _, t in texts[:12]))
    seen, rows = set(), []
    for r in sorted(best["rows"], key=lambda r: (r["year"], r["open_end"], not r.get("current", False))):
        k = (r["year"], r["open_end"], r.get("current", False))
        if k in seen:
            continue
        seen.add(k)
        rows.append({**r, "value_brl": r["value"] * scale})
    out = {"ok": True, "page": best["page"], "pages": best["pages"], "from": best["from"], "unit": unit, "scale": scale,
           "rows": rows, "total": sum(r["value"] for r in rows), "table": best["table"], "pages_checked": sorted(pages),
           "candidates": len(cands), "parser": f"pdfplumber v{VERSION}"}
    if best.get("sections"):
        out["sections"] = best["sections"]
    return out


# ------------------------------------------------------------------ cached runs on viewer documents

def _doc_bytes(url: str) -> tuple[dict, bytes]:
    docviewer.source_of(url)
    if ai_exposure.history_free():  # for the model without permission: no cache, no stamp, nothing kept
        return docviewer.fetch_transient(url)
    stamp = docviewer.fetch(url)
    path = docviewer._folder() / f"{stamp['sha256']}.{stamp['kind']}"
    return stamp, path.read_bytes()


def run(kind: str, url: str, refresh: bool = False) -> dict:
    """kind = tables | rating | ddis on the viewer's copy of `url`; cached per SHA-256 and parser version."""
    fn = {"tables": lambda b: {"tables": _tables_bytes(b)}, "rating": rating_report, "ddis": debt_maturities}.get(kind)
    if fn is None:
        raise ValueError("kind ∈ ['tables', 'rating', 'ddis']")
    stamp, data = _doc_bytes(url)
    if stamp.get("kind") != "pdf":
        raise ValueError("o documento não é PDF / the document is not a PDF")
    key = f"pdfx:{kind}:v{VERSION}:{stamp['sha256']}"
    hit = None if (refresh or stamp.get("transient")) else store.kv_get(key)
    if hit:
        return {**json.loads(hit), "cached": True}
    res = fn(data)
    out = {**res, "url": url, "sha256": stamp["sha256"], "source": stamp.get("source"), "parsed_at": now_iso()}
    if not stamp.get("transient"):
        store.kv_set(key, json.dumps(out, ensure_ascii=False))
    return {**out, "cached": False}


def cached(kind: str, sha: str | None) -> dict | None:
    hit = store.kv_get(f"pdfx:{kind}:v{VERSION}:{sha}") if sha else None
    return json.loads(hit) if hit else None


def _tables_bytes(data: bytes) -> list[dict]:
    with _open(data) as pdf:
        return tables_of(pdf)


# ------------------------------------------------------------------ routes

def h_tables(q):
    """TBLX / DOCS: tables of a filing PDF (url= a document the viewer allows; page= optional, one page). Ruled tables
    by pdfplumber's line finder, otherwise text-aligned tables that look like data. Each table: page, rows."""
    out = run("tables", (q.get("url") or "").strip(), q.get("refresh") == "1")
    page = q.get("page")
    if page:
        out = {**out, "tables": [t for t in out["tables"] if str(t["page"]) == str(page)]}
    return out


def h_ddis_doc(q):
    """DDIS: per-year debt maturities parsed from one financial-statement PDF (url=)."""
    return run("ddis", (q.get("url") or "").strip(), q.get("refresh") == "1")


_FIN_TYPE = re.compile(r"demonstra[cç][oõ]es financeiras|informa[cç][oõ]es trimestrais|\bitr\b|\bdfp\b|"
                       r"release|resultado|financial statements|earnings", re.I)


def summary(kind: str, link: str | None) -> dict | None:
    """The cached parse of the viewer's current copy of a link (None when never opened or never parsed)."""
    stamp = json.loads(store.kv_get(f"doc:{link}") or "null") if link else None
    hit = cached(kind, stamp.get("sha256")) if stamp else None
    if not hit:
        return None
    keep = {"rating": ("ok", "agency", "ratings", "date", "outlook", "action"),
            "ddis": ("ok", "page", "pages", "rows", "unit")}[kind]
    return {**{k: hit.get(k) for k in keep}, "sha256": hit.get("sha256"), "parsed_at": hit.get("parsed_at"),
            "parser": hit.get("parser")}


def ddis_filings(rows: list[dict]) -> list[dict]:
    """IPE filings that may hold the statements' notes or a results release (category 'Dados Econômico-Financeiros')."""
    out = []
    for r in rows:
        cat = _plain(r.get("category") or "")
        text = " ".join(str(r.get(k) or "") for k in ("type", "kind", "subject"))
        if "economico-financeiros" in cat.replace(" ", "") or "economico financeiros" in cat:
            if _FIN_TYPE.search(text) and "rating" not in _plain(text):
                out.append(r)
    return sorted(out, key=lambda r: (r.get("delivered") or "", r.get("protocol") or ""), reverse=True)


def h_ddis(q, ticker):
    """DDIS: a company's financial-statement / results filings on CVM IPE (the PDFs that may hold the debt maturity
    table), with any cached parse; years= 1–6 (default 2)."""
    from . import fixtures, iperatings
    sec = iperatings.security(ticker)
    years = max(1, min(int(q.get("years") or 2), iperatings.YEARS_MAX))
    if sec.get("source") == fixtures.SOURCE:
        rows, meta, errors = [], {"source": fixtures.SOURCE, "fetched_at": None, "stale": False}, {}
    elif not sec.get("cd_cvm"):
        raise LookupError(f"{sec['ticker']} sem código CVM / {sec['ticker']} has no CVM code")
    else:
        rows, meta, errors = iperatings.ipe_rows(sec["cd_cvm"], years)
    items = []
    for r in ddis_filings(rows)[:60]:
        items.append({**r, "ddis": summary("ddis", r.get("link"))})
    return {"security": sec, "items": items, "meta": meta, "errors": errors, "years": years,
            "notes": [{"pt": "Documentos IPE da categoria 'Dados Econômico-Financeiros' (demonstrações, ITR/DFP, release). "
                             "A tabela de vencimentos é lida das notas de empréstimos e financiamentos com pdfplumber; "
                             "confira a página indicada.",
                       "en": "IPE filings of category 'Dados Econômico-Financeiros' (statements, ITR/DFP, release). The "
                             "maturity table is read from the borrowings notes with pdfplumber; check the page shown."}]}


def h_ipe_parse(body: dict) -> dict:
    """RATG: layout parse of one rating report (POST link=), no AI and no budget. Fields with page provenance and the
    filing's protocol; ok=false means the caller may fall back to the AI reading (/api/ipe/ai)."""
    link = (body.get("link") or "").strip()
    out = run("rating", link, bool(body.get("refresh")))
    return {**out, "protocol": body.get("protocol"), "fallback": None if out.get("ok") else "ai"}


ROUTES_GET = [
    (r"^/api/doc/tables$", h_tables),
    (r"^/api/ddis/doc$", h_ddis_doc),
    (r"^/api/ddis/([A-Za-z0-9.\-]+)$", h_ddis),
]
ROUTES_POST = [(r"^/api/ipe/parse$", h_ipe_parse)]
