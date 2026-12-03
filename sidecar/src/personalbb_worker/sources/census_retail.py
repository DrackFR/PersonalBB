"""US Census Bureau — monthly retail trade (MRTS history) and the advance report (MARTS), xlsx files, keyless.

  MRTS:  https://www.census.gov/retail/mrts/www/mrtssales92-present.xlsx   one sheet per year 1992…, a "NOT ADJUSTED"
         and an "ADJUSTED(2)" block, rows by NAICS code, $ millions; latest month = preliminary (one behind MARTS).
  MARTS: https://www.census.gov/retail/marts/www/marts_current.xlsx        Table 1: advance month (a), preliminary (p),
         revised (r) and the same months a year earlier, not adjusted and adjusted. Sub-sectors marked (*) have no
         advance estimate; (S) = suppressed, (NA) = not available: all kept as missing, never zero.
(api.census.gov now needs a key; these files do not.) Checked live 2026-12-03 (Oct-2026 advance, Sep-2026 MRTS).
Public domain (US federal government work).
"""

import re

from ..net import SourceError, cached_file
from .nyfed import xlsx_sheets

SOURCE = "Census"
MRTS = "https://www.census.gov/retail/mrts/www/mrtssales92-present.xlsx"
MARTS = "https://www.census.gov/retail/marts/www/marts_current.xlsx"
TTL = 12 * 3600
TOTAL = "44X72"
MONTHS = {m: i + 1 for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"))}
_mem: dict = {}


def code_of(v) -> str:
    """'441.0' → '441'; '4411, 4412' → '4411,4412'."""
    s = str(v or "").strip()
    if not s:
        return ""
    return ",".join(p.strip()[:-2] if p.strip().endswith(".0") else p.strip() for p in s.split(","))


def _num(v):
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v or "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def _rows(cells: dict) -> dict[int, dict[int, object]]:
    rows: dict[int, dict[int, object]] = {}
    for (r, c), v in cells.items():
        rows.setdefault(r, {})[c] = v
    return rows


def parse_mrts(data: bytes, adjusted: bool = False, names: dict | None = None) -> dict[str, dict[str, float]]:
    """{NAICS code (TOTAL for retail and food services): {YYYY-MM-01: $ millions}} from every year sheet. names, when
    given, collects {code: "Kind of business" text} (newest sheet's wording first)."""
    sheets, _ = xlsx_sheets(data)
    out: dict[str, dict[str, float]] = {}
    want_block = "ADJUSTED" if adjusted else "NOT ADJUSTED"
    for name, cells in sheets.items():
        if not re.fullmatch(r"\d{4}", name.strip()):
            continue
        rows = _rows(cells)
        cols: dict[int, str] = {}
        block, first = None, False
        for r in sorted(rows):
            row = rows[r]
            labels = {c: str(v).strip() for c, v in row.items() if isinstance(v, str)}
            for c, s in labels.items():  # header: "Jan. 2026", "Sep. 2026(p)"
                m = re.match(r"^([A-Za-z]{3})[a-z]*\.?\s+(\d{4})", s)
                if m and m.group(1).lower() in MONTHS:
                    cols[c] = f"{m.group(2)}-{MONTHS[m.group(1).lower()]:02d}-01"
            lab = str(row.get(1) or "").strip().upper()
            if lab in ("NOT ADJUSTED", "ADJUSTED(2)", "ADJUSTED"):
                block, first = lab, True
                continue
            if block is None or (block != want_block and not (adjusted and block.startswith("ADJUSTED"))):
                continue
            code = code_of(row.get(0))
            vals = {p: _num(row.get(c)) for c, p in cols.items()}
            if not any(v is not None for v in vals.values()):
                continue
            if first and not code:
                code = TOTAL  # the first data row of a block is retail and food services, total
            first = False
            if not code or code in out and any(k in out[code] for k in vals):
                continue
            if names is not None and str(row.get(1) or "").strip():
                names.setdefault(code, re.sub(r"\s+", " ", str(row.get(1)).strip()).rstrip(".…"))
            series = out.setdefault(code, {})
            for p, v in vals.items():
                if v is not None:
                    series[p] = v
    if TOTAL not in out:
        raise SourceError(SOURCE, "MRTS sem o total do varejo / MRTS without the retail total")
    return out


def parse_marts(data: bytes) -> tuple[dict[str, dict[str, float]], str | None]:
    """Not-adjusted block of Table 1 → ({code: {YYYY-MM-01: $ millions}}, advance month)."""
    sheets, _ = xlsx_sheets(data)
    cells = next((v for k, v in sheets.items() if k.strip().lower().startswith("table 1")), None)
    if cells is None:
        raise SourceError(SOURCE, "MARTS sem a Tabela 1 / MARTS without Table 1")
    rows = _rows(cells)
    nsa_from = nsa_to = None
    for r in sorted(rows)[:12]:
        for c, v in rows[r].items():
            s = str(v).strip().lower()
            if s.startswith("not adjusted"):
                nsa_from = c
            elif s.startswith("adjusted"):
                nsa_to = c
        if nsa_from is not None and nsa_to is not None:
            break
    if nsa_from is None:
        raise SourceError(SOURCE, "MARTS: cabeçalho 'Not Adjusted' ausente / missing 'Not Adjusted' header")
    nsa_to = nsa_to if nsa_to is not None else 99
    cols, years, advance, data_start = {}, {}, None, None
    for r in sorted(rows)[:14]:
        row = rows[r]
        for c in range(nsa_from, nsa_to):
            v = row.get(c)
            y = _num(v)
            if y and 1990 <= y <= 2100 and float(y).is_integer() and c not in cols:
                years[c] = int(y)
            s = str(v or "").strip().lower()
            m = re.match(r"^([a-z]{3})[a-z]*\.?\d*$", s)
            if m and m.group(1) in MONTHS:
                yy = next((years[k] for k in sorted(years, reverse=True) if k <= c), None)
                if yy:
                    cols[c] = f"{yy}-{MONTHS[m.group(1)]:02d}-01"
                    if "3" in s[3:] and advance is None:  # footnote 3 marks the advance estimate column
                        advance = cols[c]
        if cols and data_start is None:
            data_start = r + 1
    if not cols:
        raise SourceError(SOURCE, "MARTS: colunas de mês não encontradas / month columns not found")
    out: dict[str, dict[str, float]] = {}
    first, pending = True, None
    for r in sorted(rows):
        if data_start is not None and r < data_start:
            continue
        row = rows[r]
        vals = {p: _num(row.get(c)) for c, p in cols.items()}
        code = code_of(row.get(0))
        if not any(v is not None for v in vals.values()):
            # a label that wraps ("444 Building material & garden eq. &" / "supplies dealers … values") carries its
            # code to the next row
            pending = code or (pending if not str(row.get(1) or "").strip() else None)
            continue
        if not code and pending:
            code = pending
        pending = None
        if first and not code:
            code = TOTAL
        first = False
        if not code or code in out:
            continue
        out[code] = {p: v for p, v in vals.items() if v is not None}
    if TOTAL not in out:
        raise SourceError(SOURCE, "MARTS sem o total / MARTS without the total")
    return out, advance or (max(cols.values()) if cols else None)


def levels() -> tuple[dict[str, dict[str, float]], dict]:
    """Not-adjusted monthly sales by NAICS code: MRTS history overlaid with the newer MARTS months (advance and
    revised). → (series, info {advance, mrts_last, fetched_at, stale})."""
    p1, m1 = cached_file(MRTS, SOURCE, "mrtssales92-present.xlsx", TTL)
    p2, m2 = cached_file(MARTS, SOURCE, "marts_current.xlsx", TTL)
    key = (m1.get("fetched_epoch"), m2.get("fetched_epoch"))
    if _mem.get("key") != key:
        labels: dict[str, str] = {}
        hist = parse_mrts(p1.read_bytes(), names=labels)
        _mem["labels"] = labels
        mrts_last = max(hist[TOTAL]) if hist.get(TOTAL) else None
        try:
            adv, advance = parse_marts(p2.read_bytes())
        except SourceError:
            adv, advance = {}, None
        merged = {k: dict(v) for k, v in hist.items()}
        for code, s in adv.items():
            merged.setdefault(code, {}).update(s)
        _mem.update(key=key, data=(merged, {"advance": advance if adv else None, "mrts_last": mrts_last}))
    data, info = _mem["data"]
    fetched = min(x for x in (m1.get("fetched_at"), m2.get("fetched_at")) if x) if (m1.get("fetched_at") or m2.get("fetched_at")) else None
    return data, {**info, "fetched_at": fetched, "stale": bool(m1.get("stale") or m2.get("stale"))}


def _adjusted() -> dict[str, dict[str, float]]:
    """Seasonally adjusted monthly sales by NAICS code: the MRTS "ADJUSTED" block only (the advance MARTS table's adjusted
    block is not read, so this ends one month before levels())."""
    p1, m1 = cached_file(MRTS, SOURCE, "mrtssales92-present.xlsx", TTL)
    key = m1.get("fetched_epoch")
    if _mem.get("sa_key") != key:
        _mem.update(sa_key=key, sa=parse_mrts(p1.read_bytes(), adjusted=True))
    return _mem["sa"]


def monthly(codes: list[str] | None = None, adjusted: bool = False, years: int = 10) -> dict[str, list[list]]:
    """Public API for other modules (ALTD spend.py): {code: [["YYYY-MM", USD millions], …]} oldest first, the last
    `years` years up to the newest month. Codes are NAICS as Census writes them ("44X72" total, "441", "4541", "722",
    "4411,4412"); None or [] = every code. Not adjusted = MRTS history + MARTS advance/revised months (levels());
    adjusted = the MRTS adjusted block. An unknown code maps to [] (never zeros); SourceError when Census fails."""
    data = _adjusted() if adjusted else levels()[0]
    want = [str(c).strip() for c in codes] if codes else sorted(data)
    last = max(data[TOTAL]) if data.get(TOTAL) else max((max(s) for s in data.values() if s), default=None)
    cut = None
    if last and years and years > 0:
        cut = f"{int(last[:4]) - int(years):04d}-{last[5:7]}"
    out: dict[str, list[list]] = {}
    for c in want:
        s = data.get(code_of(c)) or {}
        out[c] = [[p[:7], v] for p, v in sorted(s.items()) if cut is None or p[:7] > cut]
    return out


def meta(codes: list[str] | None = None) -> dict[str, dict]:
    """{code: {"label", "level", "parent"}} for the codes of monthly() (None = every code). label = Census's "Kind of
    business" text (English); level 0 = retail and food services total, 1 = a 3-digit sector or a Census aggregate
    (e.g. "4400A"), deeper = NAICS digits under the longest listed numeric prefix; parent = that code (None for the
    total). An unknown code gets label None, level None, parent None."""
    data, _ = levels()
    labels = _mem.get("labels") or {}
    known = set(data)

    def parent_of(c: str) -> str | None:
        """The listed code right above c: a Census group that lists it ("4411,4412" over "4411"), else the longest
        shorter numeric prefix ("441" over "4413"), else the total."""
        if c == TOTAL:
            return None
        parts = c.split(",")
        head = parts[0]
        if not head.isdigit():
            return TOTAL
        best, score = None, None
        for k in known:
            kp = k.split(",")
            if k == c or not all(x.isdigit() for x in kp):
                continue
            if len(kp) == 1 and len(k) < len(head) and head.startswith(k):
                sc = (len(k), 1)
            elif len(kp) > 1 and len(parts) == 1 and head in kp:
                sc = (len(head), 0)
            else:
                continue
            if score is None or sc > score:
                best, score = k, sc
        return best or TOTAL

    def level_of(c: str) -> int:
        n, p = 0, c
        while p != TOTAL and n < 8:
            p = parent_of(p)
            n += 1
        return n

    out: dict[str, dict] = {}
    for c in ([str(x).strip() for x in codes] if codes else sorted(known)):
        k = code_of(c)
        if k not in known:
            out[c] = {"label": None, "level": None, "parent": None}
            continue
        out[c] = {"label": labels.get(k) or ("Retail and food services sales, total" if k == TOTAL else None),
                  "level": level_of(k), "parent": parent_of(k)}
    return out


def test() -> str:
    data, info = levels()
    last = max(data[TOTAL])
    return f"Varejo EUA (NSA) {last[:7]}: US$ {data[TOTAL][last]:,.0f} mi" + (" (antecipado)" if info.get("advance") == last else "")
