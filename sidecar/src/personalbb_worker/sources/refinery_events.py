"""US refinery incidents by refinery and unit (REFO), from two federal public files (checked live 2026-12-12).

- US Coast Guard National Response Center, "FOIA" yearly workbooks (nrc.uscg.mil/FOIAFiles/CYyy.xlsx, keyless, updated
  weekly, ~12 MB): every release, fire and upset reported by telephone, with the company, place, time, cause, whether
  there was a fire and the caller's description. The reports are initial and not verified by any agency.
- EIA Refinery Capacity Report (refcapYY.xlsx, yearly): capacity of each operable refinery by unit.

A report is kept when the place is a refinery. The unit, the kind of event and the EIA refinery are read from the text
and the address here (so they are approximate), and the unit's capacity is the EIA's, not a volume confirmed offline:
no free source says how much capacity is down or when it returns (IIR, Genscape and Wood Mackenzie sell that).

Every function returns (data, ingested_at, stale) from the cache; in fixtures mode a small deterministic set."""

import re
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path
from xml.etree import ElementTree

from .. import config, net
from ..kvcache import cached
from ..net import SourceError, now_iso

NRC = "US Coast Guard NRC"
NRC_URL = "https://nrc.uscg.mil/FOIAFiles/CY{yy:02d}.xlsx"
NRC_PAGE = "https://nrc.uscg.mil/"
EIA = "EIA"
CAP_PAGE = "https://www.eia.gov/petroleum/refinerycapacity/"
NRC_TTL = 2 * 86400
CAP_TTL = 30 * 86400
UA = {"User-Agent": "PersonalBB/1.0 (desktop research app)"}
_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_RID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"

STATES = {"Alabama": "AL", "Alaska": "AK", "Arkansas": "AR", "California": "CA", "Colorado": "CO", "Delaware": "DE",
          "Hawaii": "HI", "Illinois": "IL", "Indiana": "IN", "Kansas": "KS", "Kentucky": "KY", "Louisiana": "LA",
          "Michigan": "MI", "Minnesota": "MN", "Mississippi": "MS", "Montana": "MT", "Nevada": "NV", "New Jersey": "NJ",
          "New Mexico": "NM", "North Dakota": "ND", "Ohio": "OH", "Oklahoma": "OK", "Pennsylvania": "PA",
          "Tennessee": "TN", "Texas": "TX", "Utah": "UT", "Virginia": "VA", "Washington": "WA", "West Virginia": "WV",
          "Wisconsin": "WI", "Wyoming": "WY", "Georgia": "GA", "New York": "NY", "Virgin Islands": "VI", "Puerto Rico": "PR"}

# unit id, text in the report, EIA products summed for its capacity, capacity unit
UNITS = (
    ("fcc", r"\bFCCU?\b|FLUID(?:IZED)? CAT|CATALYTIC CRACK|CAT[ -]CRACK", ("CAT CRACKING: FRESH FEED",), "b/d"),
    ("coker", r"\bCOKER\b|COKING UNIT|DELAYED COK", ("THERM CRACKING, DELAYED COKING", "THERM CRACKING, FLUID COKING"), "b/d"),
    ("hydrocracker", r"HYDRO[ -]?CRACK", ("CAT HYDROCRACKING, GAS OIL", "CAT HYDROCRACKING, DISTILLATE",
                                          "CAT HYDROCRACKING, RESIDUAL"), "b/d"),
    ("hydrotreater", r"HYDRO[ -]?TREAT|DESULFURI|\bHDS\b", ("DESULFURIZATION,",), "b/d"),
    ("reformer", r"REFORMER|PLATFORMER", ("CAT REFORMING",), "b/d"),
    ("alky", r"\bALKY\b|ALKYLATION", ("ALKYLATES",), "b/d"),
    ("vacuum", r"VACUUM (?:TOWER|UNIT|DISTILL|COLUMN)|VAC UNIT", ("VACUUM DISTILLATION",), "b/d"),
    ("crude", r"CRUDE (?:DISTILLATION )?(?:UNIT|TOWER)|\bCDU\b|ATMOSPHERIC (?:TOWER|UNIT)", ("OPERATING CAPACITY",), "b/d"),
    ("sru", r"SULFUR (?:RECOVERY|PLANT|UNIT)|\bSRU\b", ("SULFUR (SHORT TONS/DAY)",), "t/d"),
    ("hydrogen", r"HYDROGEN (?:PLANT|UNIT)", ("HYDROGEN (MMCFD)",), "MMcf/d"),
    ("boiler", r"BOILER|COGEN", (), None),
    ("tank", r"STORAGE TANK|\bTANK\b", (), None),
    ("flare", r"\bFLAR(?:E|ES|ED|ING)\b", (), None),
)
_REFINERY = re.compile(r"\bREFINER(?:Y|IES)\b")
# refineries that are not oil refineries (vegetable oil, sugar, metals)
_NOT_OIL = re.compile(r"\b(?:ADM|CARGILL|BUNGE|ASAHI|DOMINO|SUGAR|METALS?|DREYFUS|ARCHER DANIELS)\b")
_UPDATE_OF = re.compile(r"UPDATE (?:TO|OF) (?:THE )?(?:NRC )?(?:ORIGINAL )?(?:NRC )?(?:REPORT)?[^0-9]{0,20}(\d{6,8})")
_NOT_NAME = {"WEST", "EAST", "NORTH", "SOUTH", "CITY", "PORT", "VALLEY", "BIG", "INC", "LLC", "CO", "COMPANY", "CORP", "CORPORATION", "LP", "LTD", "THE", "USA", "US", "OIL", "PETROLEUM",
             "REFINERY", "REFINING", "REFINERIES", "ENERGY", "PRODUCTS", "MARKETING", "OPERATIONS", "AND", "OF", "CHEMICAL",
             "MANUFACTURING", "PARTNERS", "HOLDINGS", "GROUP"}


def fixture_mode() -> bool:
    return config.MODE == "fixtures"


# ------------------------------------------------------------------ xlsx

def _sheets(z: zipfile.ZipFile) -> dict:
    """{sheet name: member path}."""
    rels = {r.get("Id"): r.get("Target") for r in ElementTree.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
    out = {}
    for s in ElementTree.fromstring(z.read("xl/workbook.xml")).iter(f"{_NS}sheet"):
        target = rels.get(s.get(_RID), "")
        out[s.get("name")] = target.lstrip("/") if target.startswith("/") else f"xl/{target}"
    return out


def _strings(z: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in z.namelist():
        return []
    out = []
    with z.open("xl/sharedStrings.xml") as fh:
        for _, el in ElementTree.iterparse(fh):
            if el.tag == f"{_NS}si":
                out.append("".join(t.text or "" for t in el.iter(f"{_NS}t")))
                el.clear()
    return out


def _col(ref: str) -> int:
    n = 0
    for ch in ref:
        if not ch.isalpha():
            break
        n = n * 26 + ord(ch.upper()) - 64
    return n - 1


def sheet_rows(z: zipfile.ZipFile, member: str, strings: list[str]):
    """Rows of one sheet as dicts keyed by the header row."""
    header: dict | None = None
    with z.open(member) as fh:
        for _, el in ElementTree.iterparse(fh):
            if el.tag != f"{_NS}row":
                continue
            row = {}
            for k, c in enumerate(el.findall(f"{_NS}c")):
                v, kind = c.find(f"{_NS}v"), c.get("t")
                if kind == "s" and v is not None:
                    val = strings[int(v.text)]
                elif kind == "inlineStr":
                    val = "".join(x.text or "" for x in c.iter(f"{_NS}t"))
                else:
                    val = v.text if v is not None else None
                row[_col(c.get("r")) if c.get("r") else k] = val
            el.clear()
            if header is None:
                header = row
            else:
                yield {name: row.get(k) for k, name in header.items()}


# ------------------------------------------------------------------ reading the reports

def when(value) -> tuple[str | None, str | None]:
    """(YYYY-MM-DD, HH:MM) from "MM/DD/YYYY HH:MM" text or an Excel serial number."""
    s = str(value or "").strip()
    m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})(?:\s+(\d{1,2}):(\d\d))?", s)
    if m:
        try:
            day = date(int(m[3]), int(m[1]), int(m[2]))
        except ValueError:
            return None, None
        return day.isoformat(), f"{int(m[4]):02d}:{m[5]}" if m[4] else None
    try:
        at = datetime(1899, 12, 30) + timedelta(days=float(s))
    except (ValueError, OverflowError):
        return None, None
    return at.date().isoformat(), at.strftime("%H:%M")


def unit_of(text: str) -> str | None:
    """The process unit named in the description; "flare" only when nothing else is."""
    up = (text or "").upper()
    for uid, rx, _, _ in UNITS:
        if re.search(rx, up):
            return uid
    return None


def kind_of(text: str, fire: bool, incident_type: str = "") -> str:
    """fire · shutdown · upset (upset, flaring, trip, power loss) · maintenance (incl. start-up) · release."""
    up = (text or "").upper()
    if fire or re.search(r"\bEXPLOSION\b|\bFIRE\b(?! WATER| DEPARTMENT| EXTINGUISHER)", up) and not re.search(r"NO FIRE", up):
        return "fire"
    if re.search(r"SHUT(?:TING)?[ -]?DOWN", up):
        return "shutdown"
    if re.search(r"\bUPSET\b|\bFLAR(?:E|ES|ED|ING)\b|\bTRIP(?:PED)?\b|POWER (?:OUTAGE|FAILURE|LOSS|DIP|BUMP)|MALFUNCTION", up):
        return "upset"
    if re.search(r"TURNAROUND|MAINTENANCE|START[ -]?UP", up):
        return "maintenance"
    return "release"


def is_refinery(company: str, description: str, fixed_object: str) -> bool:
    """An oil refinery: the report's object type, "refinery" in the text, or "refining" in the company name."""
    name, text = (company or "").upper(), (description or "").upper()
    if _NOT_OIL.search(name):
        return False
    return (fixed_object or "").upper() == "REFINERY" or bool(_REFINERY.search(f"{name} {text}")) or "REFINING" in name


def drop_superseded(rows: list[dict]) -> list[dict]:
    """Leave out a report that a later "update to report N" replaces."""
    old = {m for r in rows for m in _UPDATE_OF.findall((r.get("description") or "").upper()) if m != r["id"]}
    return [r for r in rows if r["id"] not in old]


def parse_nrc(path) -> list[dict]:
    """Refinery reports of one NRC yearly workbook."""
    with zipfile.ZipFile(path) as z:
        sheets, strings = _sheets(z), _strings(z)
        need = ("CALLS", "INCIDENT_COMMONS", "INCIDENT_DETAILS", "INCIDENTS")
        if any(n not in sheets for n in need):
            raise SourceError(NRC, "planilha do NRC em formato inesperado / unexpected NRC workbook")
        company = {r.get("SEQNOS"): r.get("RESPONSIBLE_COMPANY") for r in sheet_rows(z, sheets["CALLS"], strings)}
        obj = {r.get("SEQNOS"): r.get("TYPE_OF_FIXED_OBJECT") for r in sheet_rows(z, sheets["INCIDENTS"], strings)}
        fire = {r.get("SEQNOS") for r in sheet_rows(z, sheets["INCIDENT_DETAILS"], strings) if r.get("FIRE_INVOLVED") == "Y"}
        out = []
        for r in sheet_rows(z, sheets["INCIDENT_COMMONS"], strings):
            seq = r.get("SEQNOS")
            text = re.sub(r"\s+", " ", r.get("DESCRIPTION_OF_INCIDENT") or "").strip()
            if not seq or not is_refinery(company.get(seq) or "", text, obj.get(seq) or ""):
                continue
            day, at = when(r.get("INCIDENT_DATE_TIME"))
            out.append({"id": str(seq), "date": day, "time": at, "company": (company.get(seq) or "").strip() or None,
                        "city": (r.get("LOCATION_NEAREST_CITY") or "").strip() or None,
                        "state": (r.get("LOCATION_STATE") or "").strip() or None,
                        "address": (r.get("LOCATION_ADDRESS") or "").strip() or None,
                        "type": r.get("TYPE_OF_INCIDENT"), "cause": r.get("INCIDENT_CAUSE"), "fire": seq in fire,
                        "unit": unit_of(text), "kind": kind_of(text, seq in fire), "description": text[:700]})
    return drop_superseded(out)


# ------------------------------------------------------------------ EIA capacity

def parse_refcap(path) -> list[dict]:
    """[{company, corp, site, state, padd, units: {product: capacity}}] of the capacity workbook. Calendar-day figures
    win over stream-day ones; next-year projections are left out."""
    with zipfile.ZipFile(path) as z:
        strings, sheets = _strings(z), _sheets(z)
        out: dict = {}
        per_day: dict = {}
        stream: dict = {}
        for r in sheet_rows(z, next(iter(sheets.values())), strings):
            supply, product = r.get("SUPPLY") or "", (r.get("PRODUCT") or "").strip()
            company = (r.get("COMPANY_NAME") or "").strip()
            raw_site = (r.get("SITE") or "").strip()
            site = re.sub(r" (?:EAST|WEST)$", "", raw_site)  # the two halves of one plant are summed
            if not company or "Next Year" in supply or "NEXT YEAR" in product:
                continue
            state = STATES.get((r.get("STATE_NAME") or "").strip(), r.get("STATE_NAME"))
            key = (company, site, state)
            ref = out.setdefault(key, {"company": company, "corp": (r.get("CORPORATION") or "").strip(), "site": site,
                                       "state": state, "padd": r.get("PADD"), "units": {}})
            try:
                value = float(r.get("QUANTITY"))
            except (TypeError, ValueError):
                continue
            (per_day if "calendar day" in supply else stream)[(key, product, raw_site)] = value
        for (key, product, _), value in {**stream, **per_day}.items():
            out[key]["units"][product] = out[key]["units"].get(product, 0.0) + value
    return sorted(out.values(), key=lambda x: (x["state"] or "", x["site"]))


def unit_capacity(refinery: dict, unit: str | None) -> tuple[float | None, str | None]:
    for uid, _, products, measure in UNITS:
        if uid == unit:
            vals = [v for p, v in refinery["units"].items() if any(p == x or (x.endswith(",") and p.startswith(x))
                                                                   or (x == "CAT REFORMING" and p.startswith(x)) for x in products)]
            return (sum(vals), measure) if vals else (None, None)
    return None, None


def _tokens(s: str) -> set[str]:
    return {t for t in re.findall(r"[A-Z0-9]{2,}", (s or "").upper()) if t not in _NOT_NAME}


def match_refinery(row: dict, refineries: list[dict]) -> dict | None:
    """The EIA refinery of a report: same state, then the site named as city or in the text, then company words.
    None when nothing or more than one refinery fits equally well."""
    words = _tokens(f"{row.get('company') or ''} {row.get('address') or ''}")
    text = f"{row.get('company') or ''} {row.get('address') or ''} {row.get('description') or ''}".upper()
    city = (row.get("city") or "").upper()
    scored = []
    towns = {r["site"].upper() for r in refineries if r["state"] == row.get("state")}
    for r in refineries:
        if r["state"] != row.get("state"):
            continue
        site = r["site"].upper()
        place = 3 if city == site else 2 if site and re.search(rf"\b{re.escape(site)}\b", text) else 0
        name = min(2, len(words & _tokens(f"{r['company']} {r['corp']}"))) * 2
        if not place and city in towns and city != site:
            continue  # the report names another refinery town: company words alone are not enough
        if place or name:
            scored.append((place + name, r))
    if not scored:
        return None
    best = max(s for s, _ in scored)
    top = [r for s, r in scored if s == best]
    return top[0] if len(top) == 1 and best >= 2 else None


def enrich(rows: list[dict], refineries: list[dict]) -> list[dict]:
    """Each report with its EIA refinery, crude capacity and the capacity of the unit named (blank when not known)."""
    out = []
    for row in rows:
        ref = match_refinery(row, refineries)
        crude = ref["units"].get("OPERATING CAPACITY") if ref else None
        cap, measure = unit_capacity(ref, row["unit"]) if ref else (None, None)
        out.append({**row, "refinery": f"{ref['company']} — {ref['site']}" if ref else None, "padd": ref["padd"] if ref else None,
                    "crude_bpd": crude, "unit_cap": cap, "unit_measure": measure})
    return sorted(out, key=lambda r: (r["date"] or "", r["time"] or "", r["id"]), reverse=True)


# ------------------------------------------------------------------ loading

def _nrc_year(year: int) -> tuple[list[dict], str, bool]:
    yy = year % 100
    path, meta = net.cached_file(NRC_URL.format(yy=yy), NRC, f"CY{yy:02d}.xlsx", NRC_TTL, headers=UA)
    stamp = Path(path).stat().st_mtime_ns
    rows, ingested, _ = cached(f"nrg:nrc:v2:{year}:{stamp}", 30 * 86400, lambda: parse_nrc(path))
    return rows, meta.get("fetched_at") or ingested, bool(meta.get("stale"))


def reports(today: date, days: int) -> tuple[dict, str, bool]:
    """Refinery reports of the last `days` days (two yearly files when the window crosses January)."""
    since = (today - timedelta(days=days)).isoformat()
    if fixture_mode():
        d = lambda k: (today - timedelta(days=k)).isoformat()  # noqa: E731
        base = {"time": "09:30", "type": "FIXED", "address": None}
        rows = [{**base, "id": "FX1", "date": d(4), "company": "Sample Refining", "city": "PASCAGOULA", "state": "MS",
                 "cause": "EQUIPMENT FAILURE", "fire": True, "unit": "fcc", "kind": "fire", "description": "FIRE ON THE FCCU"},
                {**base, "id": "FX2", "date": d(20), "company": "Sample Refining", "city": "PORT ARTHUR", "state": "TX",
                 "cause": "UNKNOWN", "fire": False, "unit": "coker", "kind": "upset", "description": "COKER UPSET, FLARING"}]
        return {"rows": [r for r in rows if r["date"] >= since], "errors": []}, now_iso(), False
    rows, errors, ingested, stale = [], [], None, False
    years = sorted({today.year, int(since[:4])}, reverse=True)
    for year in years:
        try:
            got, when_, old = _nrc_year(year)
        except (SourceError, OSError, zipfile.BadZipFile, ElementTree.ParseError) as exc:
            errors.append(f"NRC {year}: {exc}")
            continue
        rows += got
        ingested, stale = ingested or when_, stale or old
    if not rows and errors:
        raise SourceError(NRC, "; ".join(errors))
    return {"rows": [r for r in rows if (r["date"] or "") >= since], "errors": errors}, ingested, stale


def capacity() -> tuple[dict, str, bool]:
    """{year, refineries} of the newest EIA Refinery Capacity Report."""
    if fixture_mode():
        ref = lambda site, state: {"company": "SAMPLE REFINING CO", "corp": "SAMPLE", "site": site, "state": state, "padd": "3",  # noqa: E731
                                   "units": {"OPERATING CAPACITY": 350000.0, "CAT CRACKING: FRESH FEED": 80000.0,
                                             "THERM CRACKING, DELAYED COKING": 60000.0}}
        return {"year": date.today().year, "refineries": [ref("PASCAGOULA", "MS"), ref("PORT ARTHUR", "TX")]}, now_iso(), False

    def fetch():
        page = net.get_bytes(CAP_PAGE, EIA, timeout=60, headers=UA).decode("utf-8", "replace")
        found = sorted(set(re.findall(r'href="(?:/petroleum/refinerycapacity/)?(refcap(\d\d)\.xlsx)"', page)), key=lambda x: x[1])
        if not found:
            raise SourceError(EIA, "arquivo do Refinery Capacity Report não encontrado / capacity file not found")
        name, yy = found[-1]
        path, _ = net.cached_file(CAP_PAGE + name, EIA, name, CAP_TTL, headers=UA)
        refineries = parse_refcap(path)
        if not refineries:
            raise SourceError(EIA, "planilha de capacidade vazia / empty capacity workbook")
        return {"year": 2000 + int(yy), "refineries": refineries}
    return cached("nrg:refcap:v2", CAP_TTL, fetch)


def test() -> str:
    data, _, _ = reports(date.today(), 30)
    return f"{len(data['rows'])} relatos de refinaria em 30 dias"
