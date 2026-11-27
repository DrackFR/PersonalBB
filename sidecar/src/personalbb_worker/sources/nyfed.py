"""NY Fed ACM Treasury term premia (Adrian, Crump and Moench), free file, no key.

https://www.newyorkfed.org/medialibrary/media/research/data_indicators/ACMTermPremium.xls — the only download the
"Treasury Term Premia" page links (checked 2026-11-02). It is a legacy Excel 97–2003 workbook (OLE2 compound file
holding a BIFF8 "Workbook" stream); the daily sheet has a DATE column and, for n = 01…10 years, ACMYnn (model-fitted
zero-coupon yield), ACMTPnn (term premium) and ACMRNYnn (risk-neutral yield = expected average short rate), all in %.
The standard library has no Excel reader, so a minimal one is here: compound-file streams (FAT, mini FAT) and the BIFF8
cell records (NUMBER, RK, MULRK, LABELSST with the shared-string table and its CONTINUE records, LABEL, FORMULA's
cached number). An .xlsx (zip of XML) is read too, should the NY Fed switch formats.

The file sits in the download cache for 1 day (updated about weekly). Fixtures mode is synthetic (FIXTURE).
"""

import io
import math
import random
import re
import struct
import zipfile
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from xml.etree import ElementTree

from .. import config, fixtures
from ..calendar_br import is_business_day
from ..net import SourceError, cached_file

SOURCE = "NY Fed"
URL = "https://www.newyorkfed.org/medialibrary/media/research/data_indicators/ACMTermPremium.xls"
PAGE = "https://www.newyorkfed.org/research/data_indicators/term-premia-tabs"
TTL = 86400
MATURITIES = tuple(range(1, 11))
KINDS = {"TP": "ACMTP", "Y": "ACMY", "RNY": "ACMRNY"}
CFB_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
END_OF_CHAIN = 0xFFFFFFFE


class FormatError(ValueError):
    pass


# ------------------------------------------------------------------ OLE2 compound file

def _chain(fat: list[int], start: int) -> list[int]:
    out, seen = [], set()
    while start < len(fat) and start not in seen:
        out.append(start)
        seen.add(start)
        start = fat[start]
    return out


def cfb_stream(data: bytes, wanted: tuple[str, ...]) -> bytes:
    """The first stream of the compound file whose name is in `wanted` (case-insensitive)."""
    if data[:8] != CFB_MAGIC or len(data) < 512:
        raise FormatError("não é um arquivo OLE2 / not an OLE2 file")
    ss = 1 << struct.unpack_from("<H", data, 0x1E)[0]
    mss = 1 << struct.unpack_from("<H", data, 0x20)[0]
    n_fat, dir_start = struct.unpack_from("<II", data, 0x2C)
    cutoff, minifat_start, n_minifat, difat_start, n_difat = struct.unpack_from("<IIIII", data, 0x38)

    def sector(n: int) -> bytes:
        return data[(n + 1) * ss:(n + 2) * ss]

    difat = list(struct.unpack_from("<109I", data, 0x4C))
    nxt = difat_start
    for _ in range(n_difat):
        words = struct.unpack(f"<{ss // 4}I", sector(nxt))
        difat += words[:-1]
        nxt = words[-1]
    fat: list[int] = []
    for n in difat[:n_fat]:
        fat += struct.unpack(f"<{ss // 4}I", sector(n))

    def read(start: int, size: int) -> bytes:
        return b"".join(sector(n) for n in _chain(fat, start))[:size]

    directory = b"".join(sector(n) for n in _chain(fat, dir_start))
    entries = []
    for off in range(0, len(directory) - 127, 128):
        name_len, kind = struct.unpack_from("<HB", directory, off + 0x40)
        name = directory[off:off + max(0, name_len - 2)].decode("utf-16-le", "replace")
        start, size = struct.unpack_from("<II", directory, off + 0x74)
        entries.append((name, kind, start, size))
    root = next((e for e in entries if e[1] == 5), None)
    wanted_l = {w.lower() for w in wanted}
    for name, kind, start, size in entries:
        if kind != 2 or name.lower() not in wanted_l:
            continue
        if size >= cutoff or root is None:
            return read(start, size)
        mini = read(root[2], root[3])
        minifat = list(struct.unpack(f"<{len(b) // 4}I", b)) if (b := read(minifat_start, n_minifat * ss)) else []
        return b"".join(mini[n * mss:(n + 1) * mss] for n in _chain(minifat, start))[:size]
    raise FormatError("arquivo OLE2 sem a planilha (stream Workbook) / OLE2 file without the workbook (Workbook stream)")


# ------------------------------------------------------------------ BIFF8

def _records(stream: bytes, pos: int = 0):
    while pos + 4 <= len(stream):
        rtype, length = struct.unpack_from("<HH", stream, pos)
        yield rtype, stream[pos + 4:pos + 4 + length]
        pos += 4 + length


def _rk(v: int) -> float:
    x = float(v >> 2 if v & 0x80000000 == 0 else (v >> 2) - (1 << 30)) if v & 2 else \
        struct.unpack("<d", struct.pack("<Q", (v & 0xFFFFFFFC) << 32))[0]
    return x / 100 if v & 1 else x


def _unicode(data: bytes, pos: int, count_size: int = 2) -> tuple[str, int]:
    """A BIFF8 unicode string (count, flags, chars, no rich text / extension expected) and the next position."""
    n = data[pos] if count_size == 1 else struct.unpack_from("<H", data, pos)[0]
    pos += count_size
    flags = data[pos]
    pos += 1
    runs = ext = 0
    if flags & 8:
        runs = struct.unpack_from("<H", data, pos)[0]
        pos += 2
    if flags & 4:
        ext = struct.unpack_from("<I", data, pos)[0]
        pos += 4
    width = 2 if flags & 1 else 1
    raw = data[pos:pos + n * width]
    text = raw.decode("utf-16-le" if width == 2 else "latin-1", "replace")
    return text, pos + n * width + 4 * runs + ext


def _sst(chunks: list[bytes]) -> list[str]:
    """The shared-string table from the SST record and its CONTINUEs. A string's characters may break across records;
    each CONTINUE then restarts with one flags byte giving the width of the characters that follow."""
    out: list[str] = []
    k, pos = 0, 8
    total = struct.unpack_from("<I", chunks[0], 4)[0] if chunks and len(chunks[0]) >= 8 else 0

    def need():
        nonlocal k, pos
        while k < len(chunks) and pos >= len(chunks[k]):
            k, pos = k + 1, 0

    for _ in range(total):
        need()
        if k >= len(chunks):
            break
        buf = chunks[k]
        n = struct.unpack_from("<H", buf, pos)[0]
        flags = buf[pos + 2]
        pos += 3
        runs = ext = 0
        if flags & 8:
            runs = struct.unpack_from("<H", buf, pos)[0]
            pos += 2
        if flags & 4:
            ext = struct.unpack_from("<I", buf, pos)[0]
            pos += 4
        width = 2 if flags & 1 else 1
        parts, left = [], n
        while left > 0:
            if pos >= len(chunks[k]):
                k, pos = k + 1, 0
                if k >= len(chunks):
                    break
                width = 2 if chunks[k][0] & 1 else 1
                pos = 1
            take = min(left, (len(chunks[k]) - pos) // width)
            raw = chunks[k][pos:pos + take * width]
            parts.append(raw.decode("utf-16-le" if width == 2 else "latin-1", "replace"))
            pos += take * width
            left -= take
        out.append("".join(parts))
        skip = 4 * runs + ext  # rich-text runs and extension data may also cross records
        while skip > 0 and k < len(chunks):
            step = min(skip, len(chunks[k]) - pos)
            pos += step
            skip -= step
            if skip:
                k, pos = k + 1, 0
    return out


Sheets = dict[str, dict[tuple[int, int], object]]


def biff_sheets(stream: bytes) -> tuple[Sheets, bool]:
    """({sheet name: {(row, col): float | str}}, 1904 date system?); dates stay Excel serial numbers."""
    sheets, sst_chunks, in_sst = [], [], False
    date1904 = False
    for rtype, data in _records(stream):
        if rtype == 0x00FC:
            sst_chunks, in_sst = [data], True
            continue
        if rtype == 0x003C and in_sst:
            sst_chunks.append(data)
            continue
        in_sst = False
        if rtype == 0x0085:
            name, _ = _unicode(data, 6, 1)
            sheets.append((name, struct.unpack_from("<I", data, 0)[0]))
        elif rtype == 0x0022:
            date1904 = struct.unpack_from("<H", data, 0)[0] == 1
        elif rtype == 0x000A:
            break
    sst = _sst(sst_chunks) if sst_chunks else []
    out = {}
    for name, offset in sheets:
        cells: dict[tuple[int, int], object] = {}
        for rtype, data in _records(stream, offset):
            if rtype == 0x000A:
                break
            if rtype in (0x0203, 0x027E, 0x00FD, 0x0204, 0x0006) and len(data) >= 6:
                row, col = struct.unpack_from("<HH", data, 0)
                if rtype == 0x0203:
                    cells[(row, col)] = struct.unpack_from("<d", data, 6)[0]
                elif rtype == 0x027E:
                    cells[(row, col)] = _rk(struct.unpack_from("<I", data, 6)[0])
                elif rtype == 0x00FD:
                    i = struct.unpack_from("<I", data, 6)[0]
                    cells[(row, col)] = sst[i] if i < len(sst) else ""
                elif rtype == 0x0204:
                    cells[(row, col)] = _unicode(data, 6)[0]
                elif data[12:14] != b"\xff\xff":  # FORMULA with a cached number
                    cells[(row, col)] = struct.unpack_from("<d", data, 6)[0]
            elif rtype == 0x00BD:
                row, col = struct.unpack_from("<HH", data, 0)
                for j in range((len(data) - 6) // 6):
                    cells[(row, col + j)] = _rk(struct.unpack_from("<I", data, 4 + 6 * j + 2)[0])
        out[name] = cells
    return out, date1904


# ------------------------------------------------------------------ xlsx

def xlsx_sheets(data: bytes) -> tuple[Sheets, bool]:
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    rel_ns = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            for si in ElementTree.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", ns):
                shared.append("".join(t.text or "" for t in si.iter(f"{{{ns['m']}}}t")))
        rels = {r.get("Id"): r.get("Target") for r in ElementTree.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
        out = {}
        for sh in ElementTree.fromstring(z.read("xl/workbook.xml")).find("m:sheets", ns):
            target = rels[sh.get(rel_ns)].lstrip("/")
            path = target if target.startswith("xl/") else f"xl/{target}"
            cells = {}
            for c in ElementTree.fromstring(z.read(path)).iter(f"{{{ns['m']}}}c"):
                m = re.match(r"([A-Z]+)(\d+)", c.get("r") or "")
                v = c.find("m:v", ns)
                inline = c.get("t") == "inlineStr"
                if not m or (not inline and (v is None or v.text is None)):
                    continue
                col = 0
                for ch in m.group(1):
                    col = col * 26 + ord(ch) - 64
                if inline:
                    value = "".join(t.text or "" for t in c.findall("m:is//m:t", ns))
                elif c.get("t") == "s":
                    value = shared[int(v.text)]
                else:
                    value = v.text if c.get("t") == "str" else float(v.text)
                cells[(int(m.group(2)) - 1, col - 1)] = value
            out[sh.get("name")] = cells
    return out, False


# ------------------------------------------------------------------ ACM table

def _as_day(v, date1904: bool) -> str | None:
    if isinstance(v, float):
        if not math.isfinite(v) or v < 1:
            return None
        return ((date(1904, 1, 1) if date1904 else date(1899, 12, 30)) + timedelta(days=int(v))).isoformat()
    s = str(v).strip()
    for fmt in ("%d-%b-%Y", "%Y-%m-%d", "%m/%d/%Y", "%d-%b-%y"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _finite(x) -> float | None:
    return x if isinstance(x, float) and math.isfinite(x) else None


def acm_table(sheets: Sheets, date1904: bool = False) -> dict:
    """{"dates": [...], "TP": {n: [...]}, "Y": {...}, "RNY": {...}} from the daily sheet (else the first ACM sheet)."""
    for name in sorted(sheets, key=lambda n: "daily" not in n.lower()):
        cells = sheets[name]
        heads = {(r, c): str(v).strip().upper() for (r, c), v in cells.items() if isinstance(v, str)}
        hdr = next((r for (r, c), v in heads.items() if v == "ACMTP10"), None)
        if hdr is None:
            continue
        cols = {v: c for (r, c), v in heads.items() if r == hdr}
        date_col = cols.get("DATE", 0)
        missing = [f"{p}{n:02d}" for p in KINDS.values() for n in MATURITIES if f"{p}{n:02d}" not in cols]
        if missing:
            raise SourceError(SOURCE, f"formato do arquivo ACM mudou: faltam {', '.join(missing[:4])} / ACM file format changed: missing {', '.join(missing[:4])}")
        rows: dict[str, dict] = {}
        last = max(r for r, _ in cells)
        for r in range(hdr + 1, last + 1):
            day = _as_day(cells[(r, date_col)], date1904) if (r, date_col) in cells else None
            if day:
                rows[day] = {f"{p}{n:02d}": cells.get((r, cols[f"{p}{n:02d}"])) for p in KINDS.values() for n in MATURITIES}
        if not rows:
            raise SourceError(SOURCE, "arquivo ACM sem linhas de dados / ACM file without data rows")
        dates = sorted(rows)
        return {"dates": dates, **{k: {n: [_finite(rows[d][f"{p}{n:02d}"]) for d in dates] for n in MATURITIES}
                                   for k, p in KINDS.items()}}
    raise SourceError(SOURCE, "formato do arquivo ACM mudou: nenhuma planilha com ACMTP10 / ACM file format changed: no sheet with ACMTP10")


def parse(data: bytes) -> dict:
    try:
        if data[:8] == CFB_MAGIC:
            return acm_table(*biff_sheets(cfb_stream(data, ("Workbook", "Book"))))
        if data[:2] == b"PK":
            return acm_table(*xlsx_sheets(data))
    except (FormatError, struct.error, KeyError, IndexError, ElementTree.ParseError, zipfile.BadZipFile) as e:
        raise SourceError(SOURCE, f"arquivo ACM ilegível ({type(e).__name__}) / ACM file unreadable ({type(e).__name__})") from None
    raise SourceError(SOURCE, "arquivo ACM em formato desconhecido (nem .xls nem .xlsx) / ACM file in unknown format (neither .xls nor .xlsx)")


@lru_cache(maxsize=2)
def _parsed(path: str, fetched_at: str) -> dict:
    return parse(Path(path).read_bytes())


def synthetic(start: date, end: date) -> dict:
    rng = random.Random(1961)
    out: dict = {"dates": [], **{k: {n: [] for n in MATURITIES} for k in KINDS}}
    short, tp10 = 3.0, 0.5
    d = start
    while d <= end:
        if is_business_day(d):
            short = min(8.0, max(0.05, short + rng.gauss(0, 0.03)))
            tp10 = tp10 + rng.gauss(-0.0005 * tp10, 0.02)
            out["dates"].append(d.isoformat())
            for n in MATURITIES:
                tp = tp10 * n / 10 - 0.05
                rny = short + 0.15 * math.log1p(n)
                out["TP"][n].append(round(tp, 4))
                out["RNY"][n].append(round(rny, 4))
                out["Y"][n].append(round(rny + tp, 4))
        d += timedelta(days=1)
    return out


def acm() -> dict:
    """The daily ACM table plus provenance."""
    if config.MODE == "fixtures":
        today = date.today()
        return {**synthetic(today - timedelta(days=365 * 20), today - timedelta(days=3)), "fixture": True,
                "meta": {"source": fixtures.SOURCE, "url": None, "fetched_at": None, "stale": False}}
    path, meta = cached_file(URL, SOURCE, "ACMTermPremium.xls", TTL)
    return {**_parsed(str(path), meta["fetched_at"]), "fixture": False,
            "meta": {"source": SOURCE, "url": PAGE, "fetched_at": meta["fetched_at"], "stale": bool(meta.get("stale"))}}



# Markets Data API, independent of the ACM spreadsheet.
MARKETS_API = "https://markets.newyorkfed.org/api"
MARKETS_PAGE = "https://markets.newyorkfed.org/static/docs/markets-api.html"
MARKETS_TTL = 3600
RATES = ("SOFR", "EFFR", "OBFR", "TGCR", "BGCR")
DEALER_SERIES = {
    "PDPOSGST-TOT": ("Net Treasury positions, ex TIPS", "Posição líquida em Treasuries, exceto TIPS"),
    "PDPOSCS-TOT": ("Net corporate positions", "Posição líquida em títulos corporativos"),
    "PDPOSFGS-TOT": ("Net agency/GSE positions, ex MBS", "Posição líquida em agências/GSE, exceto MBS"),
    "PDPOSMBS-TOT": ("Net agency/GSE MBS positions", "Posição líquida em MBS de agências/GSE"),
    "PDPOSABS-TOT": ("Net ABS positions", "Posição líquida em ABS"),
    "PDGSWOEXTTOT": ("Treasury transactions, ex TIPS", "Negócios em Treasuries, exceto TIPS"),
    "PDTRCS-TOT": ("Corporate transactions", "Negócios em títulos corporativos"),
    "PDTRFGSXM-TOT": ("Agency/GSE transactions, ex MBS", "Negócios em agências/GSE, exceto MBS"),
    "PDTRMBS-TOT": ("Agency/GSE MBS transactions", "Negócios em MBS de agências/GSE"),
}
RATE_FIELDS = {"rate": "percentRate", "p1": "percentPercentile1", "p25": "percentPercentile25",
               "p75": "percentPercentile75", "p99": "percentPercentile99", "volume_bn": "volumeInBillions"}
SOMA_FIELDS = ("total", "bills", "notesbonds", "tips", "frn", "agencies", "mbs", "cmbs", "tipsInflationCompensation")


def _market_num(value) -> float | None:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return n if math.isfinite(n) else None


def parse_reference_rates(payload: dict) -> list[dict]:
    return [{"date": row["effectiveDate"], "name": row["type"], "revision": row.get("revisionIndicator") or None,
             **{k: _market_num(row.get(field)) for k, field in RATE_FIELDS.items()}}
            for row in payload["refRates"] if row.get("type") in RATES and row.get("effectiveDate")]


def parse_reverse_repo(payload: dict) -> list[dict]:
    rows = []
    for row in payload["repo"]["operations"]:
        if not row.get("operationDate") or row.get("operationType") != "Reverse Repo":
            continue
        details = row.get("details") or []
        rows.append({"date": row["operationDate"], "id": row.get("operationId"), "term": row.get("term"),
                     "maturity": row.get("maturityDate"), "method": row.get("operationMethod"),
                     "offering_rate": _market_num(details[0].get("percentOfferingRate")) if len(details) == 1 else None,
                     "award_rate": _market_num(details[0].get("percentAwardRate")) if len(details) == 1 else None,
                     "submitted": _market_num(row.get("totalAmtSubmitted")),
                     "accepted": _market_num(row.get("totalAmtAccepted")),
                     "counterparties": _market_num(row.get("acceptedCpty"))})
    return rows


def parse_soma(payload: dict) -> list[dict]:
    rows = [{"date": r["asOfDate"], **{k: _market_num(r.get(k)) for k in SOMA_FIELDS}}
            for r in payload["soma"]["summary"] if r.get("asOfDate")]
    return sorted(rows, key=lambda r: r["date"], reverse=True)[:52]


def parse_dealers(payload: dict) -> list[dict]:
    return [{"date": r["asofdate"], "code": r["keyid"], "name": DEALER_SERIES[r["keyid"]][0],
             "name_pt": DEALER_SERIES[r["keyid"]][1], "value_mn": _market_num(r.get("value"))}
            for r in payload["pd"]["timeseries"] if r.get("keyid") in DEALER_SERIES and r.get("asofdate")]


def markets(group: str) -> dict:
    from ..kvcache import cached
    from ..net import get_json

    def get(path):
        return get_json(f"{MARKETS_API}/{path}.json", SOURCE, timeout=15)

    def fetch():
        try:
            if group == "rates":
                latest = parse_reference_rates(get("rates/all/latest"))
                history = parse_reference_rates(get("rates/secured/sofr/last/35"))
                return {"rows": latest, "history": sorted(history, key=lambda r: r["date"])}
            if group == "rrp":
                return {"rows": parse_reverse_repo(get("rp/reverserepo/all/results/last/30"))}
            if group == "soma":
                return {"rows": parse_soma(get("soma/summary"))}
            # Discover the current series break before asking for the current week's report.
            series = max(get("pd/list/seriesbreaks")["pd"]["seriesbreaks"], key=lambda row: row["startdate"])
            code = series["seriesbreak"]
            if not re.fullmatch(r"[A-Z0-9]+", code):
                raise ValueError("invalid series break")
            return {"rows": parse_dealers(get(f"pd/latest/{code}")), "series_break": code}
        except (KeyError, TypeError, ValueError) as e:
            raise SourceError(SOURCE, f"Markets API: formato inesperado / unexpected format ({type(e).__name__})") from None

    if group not in ("rates", "rrp", "soma", "dealers"):
        raise ValueError("group: rates, rrp, soma, dealers")
    if config.MODE == "fixtures":
        return {"rows": [], "group": group, "source": fixtures.SOURCE, "url": MARKETS_PAGE,
                "asof": None, "ingested_at": None, "stale": False}
    data, ingested_at, stale = cached(f"fedm:{group}", MARKETS_TTL, fetch)
    return {**data, "group": group, "source": SOURCE, "url": MARKETS_PAGE,
            "asof": max((r["date"] for r in data["rows"]), default=None),
            "ingested_at": ingested_at, "stale": stale}
