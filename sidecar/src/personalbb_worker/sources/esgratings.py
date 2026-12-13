"""Openly published company ESG assessments, no key (formats checked live on 2026-12-12).

  WBA   World Benchmarking Alliance, "Social Benchmark 2024 — core social indicators data set" (one xlsx linked on
        the data set page; CC BY 4.0, www.worldbenchmarkingalliance.org/disclaimer). About 2,000 of the most
        influential companies, each scored out of 20 on 18 indicators: respect human rights (CSI 1-8, /8), decent
        work (CSI 9-14, /6), act ethically (CSI 15-18, /4). Assessments are dated 2021-2024 (column YEAR).
  SBTi  Science Based Targets initiative, companies-excel.xlsx of the target dashboard: validation status of each
        company's near-term, long-term and net-zero climate targets. The site's terms allow personal and
        non-commercial use with the source credited and linked (sciencebasedtargets.org/about-us/website-terms-of-use).

Both files change a few times a year, so the parsed rows are kept TTL = 30 days. A company is matched by ISIN issuer
code, then LEI, then its normalised name; no match means "not covered", never a zero.
Fixtures mode returns a small deterministic set."""

import io
import re
import unicodedata
import urllib.parse
import zipfile
from datetime import date, timedelta
from xml.etree import ElementTree as ET

from .. import config, net
from ..kvcache import cached
from ..net import SourceError, get_bytes, now_iso

WBA = "WBA"
WBA_PAGE = "https://www.worldbenchmarkingalliance.org/latest/data-set-2024-social-benchmark"
WBA_LICENSE = "CC BY 4.0 — World Benchmarking Alliance"
SBTI = "SBTi"
SBTI_FILE = "https://files.sciencebasedtargets.org/production/files/companies-excel.xlsx"
SBTI_PAGE = "https://sciencebasedtargets.org/target-dashboard"
SBTI_LICENSE = "Science Based Targets initiative — uso pessoal / non-commercial, with attribution"
TTL = 30 * 86400
MAX_BYTES = 80_000_000
WBA_AREAS = (("human_rights", 1, 8), ("decent_work", 9, 14), ("ethics", 15, 18))

net.MIN_INTERVAL.setdefault(WBA, 1.0)
net.MIN_INTERVAL.setdefault(SBTI, 1.0)

_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
_REF = re.compile(r"^([A-Z]+)")
# Words that carry no identity in a company name.
_SUFFIXES = frozenset("inc incorporated corp corporation co company cos companies ltd limited plc sa s a ag se nv bv ab asa "
                      "oyj spa holdings holding group grupo the and cia participacoes adr".split())


# ------------------------------------------------------------------ xlsx

def _sheet_path(z: zipfile.ZipFile, wanted: str | None) -> str:
    """Archive path of the sheet whose name starts with `wanted` (the first sheet when None)."""
    book = ET.fromstring(z.read("xl/workbook.xml"))
    rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
    for sheet in book.iter(f"{_NS}sheet"):
        if wanted is None or (sheet.get("name") or "").strip().lower().startswith(wanted.lower()):
            target = rels[sheet.get(_REL)].lstrip("/")
            return target if target.startswith("xl/") else f"xl/{target}"
    raise KeyError(wanted)


def read_sheet(data: bytes, sheet: str | None = None) -> list[dict]:
    """Rows of one sheet as {column letter: text}. Only the shared strings the sheet points at are kept, so a
    workbook with a very large string table (WBA's evidence sheet) is read in bounded memory."""
    z = zipfile.ZipFile(io.BytesIO(data))
    rows, wanted = [], set()
    with z.open(_sheet_path(z, sheet)) as fh:
        for _, el in ET.iterparse(fh):
            if el.tag != f"{_NS}row":
                continue
            row = {}
            for c in el.iter(f"{_NS}c"):
                m = _REF.match(c.get("r") or "")
                if not m:
                    continue
                kind, v = c.get("t"), c.find(f"{_NS}v")
                if kind == "s" and v is not None:
                    index = int(v.text)
                    wanted.add(index)
                    row[m.group(1)] = index
                elif kind == "inlineStr":
                    row[m.group(1)] = "".join(t.text or "" for t in c.iter(f"{_NS}t"))
                elif v is not None:
                    row[m.group(1)] = v.text or ""
            rows.append(row)
            el.clear()
    strings, i = {}, 0
    if wanted and "xl/sharedStrings.xml" in z.namelist():
        with z.open("xl/sharedStrings.xml") as fh:
            for _, el in ET.iterparse(fh):
                if el.tag != f"{_NS}si":
                    continue
                if i in wanted:
                    strings[i] = "".join(t.text or "" for t in el.iter(f"{_NS}t"))
                i += 1
                el.clear()
    return [{k: strings.get(v, "") if isinstance(v, int) else v for k, v in row.items()} for row in rows]


def _num(s) -> float | None:
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def _year(s) -> int | None:
    m = re.search(r"(20\d\d)", str(s or ""))
    return int(m.group(1)) if m else None


def _serial_date(s) -> str | None:
    """Excel day number -> ISO date; an ISO text passes through."""
    n = _num(s)
    if n is None:
        return str(s)[:10] if re.match(r"\d{4}-\d\d-\d\d", str(s or "")) else None
    return (date(1899, 12, 30) + timedelta(days=int(n))).isoformat() if n > 1 else None


# ------------------------------------------------------------------ WBA

def parse_wba(rows: list[dict]) -> list[dict]:
    """The "Indicator & element scores" sheet: one dict per company (totals and the three areas)."""
    head_at = next((i for i, r in enumerate(rows) if any(v.strip() == "WBA ID" for v in r.values())), None)
    if head_at is None:
        raise SourceError(WBA, "formato mudou: sem cabeçalho 'WBA ID' / format changed: no 'WBA ID' header")
    head = {col: " ".join(v.split()).upper() for col, v in rows[head_at].items()}
    cols = {label: col for col, label in head.items()}
    total = next((col for col, label in head.items() if label.startswith("CSI TOTAL")), None)
    need = [cols.get(k) for k in ("WBA ID", "COMPANY NAME", "SECTOR", "ISIN")]
    if total is None or None in need:
        raise SourceError(WBA, "formato mudou: faltam colunas / format changed: missing columns")
    csi = {int(label[4:]): col for col, label in head.items() if re.fullmatch(r"CSI \d{1,2}", label)}
    out = []
    for r in rows[head_at + 1:]:
        score = _num(r.get(total))
        name = (r.get(cols["COMPANY NAME"]) or "").strip()
        if not name or score is None:
            continue
        areas = {}
        for key, lo, hi in WBA_AREAS:
            values = [_num(r.get(csi.get(i, ""))) for i in range(lo, hi + 1)]
            areas[key] = None if any(v is None for v in values) else sum(values)
        out.append({"name": name, "sector": (r.get(cols["SECTOR"]) or "").strip(),
                    "country": (r.get(cols.get("HQ COUNTRY", "")) or "").strip(),
                    "isin": (r.get(cols["ISIN"]) or "").strip().upper(),
                    "benchmark": (r.get(cols.get("BENCHMARK", "")) or "").strip(),
                    "year": _year(r.get(cols.get("YEAR", ""))), "score": score, **areas})
    if not out:
        raise SourceError(WBA, "nenhuma empresa na planilha / no company in the sheet")
    return out


def wba_link(page: bytes) -> str:
    m = re.search(rb'href="([^"]+Social-Benchmark[^"]+\.xlsx)"', page)
    if not m:
        raise SourceError(WBA, "a página do conjunto de dados não traz o arquivo / the data set page has no file link")
    return urllib.parse.urljoin(WBA_PAGE, m.group(1).decode("ascii", "replace"))


def _fetch_wba() -> list[dict]:
    data = get_bytes(wba_link(get_bytes(WBA_PAGE, WBA, timeout=60)), WBA, timeout=240)
    if len(data) > MAX_BYTES:
        raise SourceError(WBA, "arquivo maior que o esperado / file larger than expected")
    try:
        return parse_wba(read_sheet(data, "3."))
    except (zipfile.BadZipFile, ET.ParseError, KeyError) as e:
        raise SourceError(WBA, f"planilha ilegível ({type(e).__name__}) / unreadable workbook ({type(e).__name__})") from e


# ------------------------------------------------------------------ SBTi

SBTI_COLUMNS = (("name", "company_name"), ("isin", "isin"), ("lei", "lei"), ("country", "location"), ("sector", "sector"),
                ("near_status", "near_term_status"), ("near_class", "near_term_target_classification"),
                ("near_year", "near_term_target_year"), ("long_status", "long_term_status"),
                ("long_year", "long_term_target_year"), ("netzero_status", "net_zero_status"),
                ("netzero_year", "net_zero_year"), ("updated", "date_updated"))


def parse_sbti(rows: list[dict]) -> list[dict]:
    if not rows:
        raise SourceError(SBTI, "planilha vazia / empty sheet")
    cols = {v.strip().lower(): col for col, v in rows[0].items() if v}
    missing = [h for _, h in SBTI_COLUMNS if h not in cols]
    if missing:
        raise SourceError(SBTI, f"formato mudou: faltam colunas {', '.join(missing)} / format changed: missing columns")
    out = []
    for r in rows[1:]:
        row = {key: (r.get(cols[h]) or "").strip() for key, h in SBTI_COLUMNS}
        if not row["name"]:
            continue
        row["updated"] = _serial_date(row["updated"])
        for key in ("near_year", "long_year", "netzero_year"):
            row[key] = _year(row[key])
        row["isin"], row["lei"] = row["isin"].upper(), row["lei"].upper()
        out.append(row)
    if not out:
        raise SourceError(SBTI, "nenhuma empresa na planilha / no company in the sheet")
    return out


def _fetch_sbti() -> list[dict]:
    data = get_bytes(SBTI_FILE, SBTI, timeout=240)
    if len(data) > MAX_BYTES:
        raise SourceError(SBTI, "arquivo maior que o esperado / file larger than expected")
    try:
        return parse_sbti(read_sheet(data))
    except (zipfile.BadZipFile, ET.ParseError, KeyError) as e:
        raise SourceError(SBTI, f"planilha ilegível ({type(e).__name__}) / unreadable workbook ({type(e).__name__})") from e


# ------------------------------------------------------------------ matching

def name_key(name: str) -> str:
    """Accent-free identity words of a company name, joined ("Exxon Mobil Corp." -> "exxonmobil")."""
    plain = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()
    words = [w for w in re.split(r"[^a-z0-9]+", plain) if w and w not in _SUFFIXES]
    return "".join(words)


def isin_issuer(isin: str) -> str:
    """The part of an ISIN shared by one issuer's share classes: "BRPETR" (Brazil), "US594918" (US/Canada CUSIP);
    elsewhere the whole ISIN."""
    s = (isin or "").strip().upper()
    if len(s) != 12:
        return ""
    return s[:6] if s.startswith("BR") else s[:8] if s[:2] in ("US", "CA") else s


def match(rows: list[dict], names=(), isins=(), leis=()) -> dict | None:
    """The row of one company: by ISIN issuer, then LEI, then exact normalised name. `isins` may hold issuer
    prefixes such as "BRPETR"."""
    issuers = {isin_issuer(i) or i.upper() for i in isins if i}
    if issuers:
        for r in rows:
            if r.get("isin") and isin_issuer(r["isin"]) in issuers:
                return r
    wanted = {x.upper() for x in leis if x}
    if wanted:
        for r in rows:
            if r.get("lei") in wanted:
                return r
    keys = {k for k in (name_key(n) for n in names if n) if len(k) > 2}
    if keys:
        for r in rows:
            if name_key(r["name"]) in keys:
                return r
    return None


# ------------------------------------------------------------------ cached reads

def _fixture_wba() -> list[dict]:
    names = (("Exemplo Energia", "BREXEMACNOR0", "Brazil", 12.0), ("Exemplo Energy Corp", "US0000001000", "United States", 9.5),
             ("Petróleo Exemplo", "BRPETRACNOR9", "Brazil", 11.5), ("Norte Oil", "NO0000000001", "Norway", 15.0),
             ("Sul Oil", "", "Argentina", 4.0))
    return [{"name": n, "sector": "Extractives", "country": c, "isin": i, "benchmark": "Fixtures", "year": 2024,
             "score": s, "human_rights": s / 2, "decent_work": s / 4, "ethics": s / 4} for n, i, c, s in names]


def _fixture_sbti() -> list[dict]:
    return [{"name": "Exemplo Energia", "isin": "BREXEMACNOR0", "lei": "", "country": "Brazil", "sector": "Oil and Gas",
             "near_status": "Validated Targets", "near_class": "1.5°C", "near_year": 2030, "long_status": "", "long_year": None,
             "netzero_status": "", "netzero_year": None, "updated": "2026-01-15"}]


def wba() -> tuple[list[dict], str, bool]:
    """(rows, ingested_at, stale)."""
    if config.MODE == "fixtures":
        return _fixture_wba(), now_iso(), False
    return cached("esg:wba:1", TTL, _fetch_wba)


def sbti() -> tuple[list[dict], str, bool]:
    if config.MODE == "fixtures":
        return _fixture_sbti(), now_iso(), False
    return cached("esg:sbti:1", TTL, _fetch_sbti)


def test() -> str:
    rows, _, _ = sbti()
    return f"SBTi: {len(rows)} empresas"
