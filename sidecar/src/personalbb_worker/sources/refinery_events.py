"""US refinery incidents by refinery and unit (REFO), from public files (checked live 2026-12-12).

- US Coast Guard National Response Center, "FOIA" yearly workbooks (nrc.uscg.mil/FOIAFiles/CYyy.xlsx, keyless, updated
  weekly, ~12 MB): every release, fire and upset reported by telephone, with the company, place, time, cause, whether
  there was a fire and the caller's description. The reports are initial and not verified by any agency.
- EIA Refinery Capacity Report (refcapYY.xlsx, yearly): capacity of each operable refinery by unit.

- SEC EDGAR: the refiners' own 8-K earnings releases, searched for turnarounds (needs the user's SEC contact).

A report is kept when the place is a refinery. The unit, the kind of event and the EIA refinery are read from the text
and the address here (so they are approximate). `incidents` estimates what is offline (the EIA nameplate of the unit
after a fire or shutdown: an upper bound) and the return from later start-up reports and headlines; `planned` reads the
turnarounds the refiners announce. Metered offline volume per unit (IIR, Genscape, Wood Mackenzie) is only sold.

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


# ------------------------------------------------------------------ offline volume and return (estimate)

_STARTUP = re.compile(r"START(?:ING|ED)?[ -]?UP|RE-?START(?:ING|ED)?\b|RETURN(?:ED|ING)? TO SERVICE|BACK (?:ON[ -]?LINE|IN SERVICE)")
_BACK = re.compile(r"\b(?:restarts|restarted|resumes|resumed|back online|back in service|returns? to (?:normal|service))\b", re.I)
_EXPECT = re.compile(r"\b(?:expect\w*|plans?|aims?|set|due|could|may|will|to)\b[^.;]{0,40}?\b(?:restart|resume|return)\w*\b"
                     r"|\b(?:restart|return)\w*\b[^.;]{0,30}?\b(?:expected|planned|due)\b", re.I)
_DOWN_FOR = re.compile(r"\b(?:for|in|within|about|around|at least|up to)\s+(\d{1,3}|a|two|three|four|five|six)\s*[- ]?(day|week|month)s?\b", re.I)
_UNTIL = re.compile(r"\b(?:in|until|by|early|mid|late)[ -](?:early |mid[ -]|late )?(January|February|March|April|May|June|July|August|September|"
                    r"October|November|December|next week|next month)\b", re.I)
_WORDS = {"a": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}


def headline_timing(title: str) -> dict:
    """What a headline says about a restart: {"restarted": bool, "expected": bool, "days": int|None, "when": str|None}."""
    text = title or ""
    expected = bool(_EXPECT.search(text))
    down = _DOWN_FOR.search(text)
    days = None
    if down:
        count = _WORDS.get(down.group(1).lower()) or int(down.group(1))
        days = count * {"day": 1, "week": 7, "month": 30}[down.group(2).lower()]
    until = _UNTIL.search(text)
    return {"restarted": bool(_BACK.search(text)) and not expected, "expected": expected, "days": days,
            "when": until.group(1) if until else None}


def _names_refinery(title: str, refinery: str) -> bool:
    """A headline names the refinery's town (the "company — SITE" label's site) and speaks of a refinery or a unit."""
    company, _, site = refinery.partition(" — ")
    text = title.upper()
    if not site or not re.search(rf"\b{re.escape(site.upper())}\b", text):
        return False
    return bool(_REFINERY.search(text) or _tokens(company) & _tokens(text) or unit_of(text))


def incidents(rows: list[dict], headlines: list[dict], today: date, cluster_days: int = 7, open_days: int = 21) -> list[dict]:
    """One line per refinery and unit event, with the capacity estimated offline and what is known of the return.

    Reports of the same refinery and unit within `cluster_days` of each other are one incident. A fire or shutdown is
    taken as the whole unit out (its EIA nameplate: an upper bound, not a measured volume); upsets count no volume.
    A fire whose report names no unit is listed with no volume.
    Return: a later NRC report of the unit starting up, or a headline naming the refinery that says it restarted
    ("back"), or one that gives the expected restart or length ("expected"). Without any of these an incident younger
    than `open_days` is "open" and counted, an older one "unknown" and not counted."""
    by: dict[tuple, list[dict]] = {}
    for r in sorted((r for r in rows if r.get("refinery") and r["date"]), key=lambda r: (r["date"], r["time"] or "")):
        unit = None if r.get("unit") in ("flare", "tank") else r.get("unit")
        if unit or r["kind"] == "fire":  # a fire is listed even when the report names no process unit
            by.setdefault((r["refinery"], unit), []).append(r if unit else {**r, "unit_cap": None, "unit_measure": None})
    out = []
    for (refinery, unit), reports_ in by.items():
        current = None
        for r in reports_:
            day = date.fromisoformat(r["date"])
            startup = r["kind"] != "fire" and bool(_STARTUP.search((r.get("description") or "").upper()))
            if current and startup and not current["return_date"] and day > date.fromisoformat(current["start"]):
                current.update(return_date=r["date"], return_source=f"NRC {r['id']} (partida / start-up)")
                continue
            if current and (day - date.fromisoformat(current["last_report"])).days <= cluster_days:
                current["reports"] += 1
                current["last_report"] = r["date"]
                if r["kind"] in ("fire", "shutdown") and current["kind"] != "fire":
                    current["kind"] = r["kind"]
                continue
            if r["kind"] not in ("fire", "shutdown", "upset"):
                continue
            current = {"refinery": refinery, "state": r.get("state"), "padd": r.get("padd"), "unit": unit, "kind": r["kind"],
                       "start": r["date"], "last_report": r["date"], "reports": 1, "capacity": r.get("unit_cap"),
                       "measure": r.get("unit_measure"), "crude_bpd": r.get("crude_bpd"), "return_date": None,
                       "return_source": None, "expected": None, "expected_days": None, "url": None}
            out.append(current)
    for item in out:
        start = date.fromisoformat(item["start"])
        named = sorted((h for h in headlines if h.get("date") and h["date"] >= item["start"]
                        and _names_refinery(h.get("title") or "", item["refinery"])), key=lambda h: h["date"])
        for h in named:
            said = headline_timing(h["title"])
            if said["restarted"] and not item["return_date"]:
                item.update(return_date=h["date"], return_source=h.get("domain") or "GDELT", url=h.get("url"))
            elif (said["expected"] or said["days"]) and not item["expected"]:
                item.update(expected=h["title"], expected_days=said["days"], url=item["url"] or h.get("url"))
        if item["return_date"]:
            item["status"] = "back"
        elif item["expected"]:
            item["status"] = "expected"
        else:
            item["status"] = "open" if (today - start).days <= open_days else "unknown"
        counts = item["kind"] in ("fire", "shutdown") and item["measure"] == "b/d"
        item["offline_bpd"] = item["capacity"] if counts and item["status"] in ("open", "expected") else None
        end = date.fromisoformat(item["return_date"]) if item["return_date"] else None
        item["days_out"] = (end - start).days if end else None
        item["lost_barrels"] = item["capacity"] * item["days_out"] if counts and end else None
    return sorted(out, key=lambda x: (x["start"], x["refinery"]), reverse=True)


def offline_summary(items: list[dict]) -> dict:
    """Capacity estimated out now (open or expected incidents, one per refinery and unit), in b/d, total and by PADD.
    A crude unit out and its downstream units are different streams: the crude figure is reported apart."""
    seen, crude, secondary, padds = set(), 0.0, 0.0, {}
    for x in items:
        key = (x["refinery"], x["unit"])
        if not x.get("offline_bpd") or key in seen:
            continue
        seen.add(key)
        if x["unit"] == "crude":
            crude += x["offline_bpd"]
        else:
            secondary += x["offline_bpd"]
        padds[x.get("padd") or "—"] = padds.get(x.get("padd") or "—", 0.0) + x["offline_bpd"]
    return {"crude_bpd": crude, "secondary_bpd": secondary, "units": len(seen), "by_padd": padds}


# ------------------------------------------------------------------ planned turnarounds (the refiners' own filings)

REFINERS = ("VLO", "MPC", "PSX", "PBF", "DINO", "DK", "CVI", "PARR")
EDGAR_PAGE = "https://efts.sec.gov/LATEST/search-index"
_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")
_QUARTER = {"first": 1, "second": 2, "third": 3, "fourth": 4}
_WINDOW = re.compile(r"\b(?:(?P<qw>first|second|third|fourth)[ -]quarter(?:\s+(?:of\s+)?(?P<qy>20\d\d))?"
                     r"|Q(?P<qn>[1-4])(?:\s*(?:of\s+)?['’]?(?P<qy2>20\d\d|\d\d))?"
                     r"|(?P<half>first|second) half(?:\s+(?:of\s+)?(?P<hy>20\d\d))?"
                     r"|(?:in|during|beginning|starting|late|early|mid)[ -](?P<month>January|February|March|April|May|June|July|August|"
                     r"September|October|November|December)(?:\s+(?P<my>20\d\d))?"
                     r"|(?:in|to|into|during)\s+(?P<year>20\d\d))\b", re.I)
_DONE = re.compile(r"\b(?:completed|finished|concluded)\b", re.I)
_MOVED = re.compile(r"\b(?:move[ds]?|moving|defer\w*|postpon\w*|shift\w*|reschedul\w*|push\w*)\b", re.I)
_AHEAD = re.compile(r"\b(?:will|plan\w*|schedul\w*|expect\w*|begin\w*|upcoming|next|until)\b", re.I)
_LENGTH = re.compile(r"\b(\d{1,3})[ -](day|week)s?\b", re.I)


def units_of(text: str) -> list[str]:
    up = (text or "").upper()
    return [uid for uid, rx, _, _ in UNITS if uid not in ("flare", "tank", "boiler") and re.search(rx, up)]


def window_of(match, year: int) -> tuple[str, str, str]:
    """(label, first day, last day) of one timing phrase; `year` when the phrase names none."""
    g = match.groupdict()
    if g["qw"] or g["qn"]:
        q = _QUARTER[g["qw"].lower()] if g["qw"] else int(g["qn"])
        y = g["qy"] or g["qy2"]
        y = year if not y else int(y) + (2000 if int(y) < 100 else 0)
        m0 = (q - 1) * 3 + 1
        return f"{y}-Q{q}", date(y, m0, 1).isoformat(), (date(y + (q == 4), (m0 + 2) % 12 + 1, 1) - timedelta(days=1)).isoformat()
    if g["half"]:
        h, y = _QUARTER[g["half"].lower()], int(g["hy"] or year)
        return f"{y}-H{h}", date(y, 1 if h == 1 else 7, 1).isoformat(), date(y, 6, 30).isoformat() if h == 1 else date(y, 12, 31).isoformat()
    if g["month"]:
        m, y = _MONTHS.index(g["month"].lower()) + 1, int(g["my"] or year)
        return f"{y}-{m:02d}", date(y, m, 1).isoformat(), (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)).isoformat()
    y = int(g["year"])
    return str(y), date(y, 1, 1).isoformat(), date(y, 12, 31).isoformat()


def turnaround_rows(sentences_: list[str], refineries: list[dict], filer: str, filed: str) -> list[dict]:
    """Turnarounds a filer's sentences describe, matched to its own EIA refineries (town or state name) and units.
    Sentences naming neither a refinery of the filer nor a unit, or no timing, are left out (boilerplate)."""
    mine = [r for r in refineries if _tokens(f"{r['company']} {r['corp']}") & _tokens(filer)]
    out, seen = [], set()
    year = int((filed or "2000")[:4])
    states = {v: k for k, v in STATES.items()}
    for text in sentences_:
        low = text.lower()
        if "turnaround" not in low and "planned maintenance" not in low:
            continue
        sites = [r for r in mine if re.search(rf"\b{re.escape(r['site'])}\b", text, re.I)]
        if not sites:
            sites = [r for r in mine if r["state"] in states and re.search(rf"\b{states[r['state']]}\b", text)
                     and sum(1 for x in mine if x["state"] == r["state"]) == 1]
        units = units_of(text)
        found = list(_WINDOW.finditer(text))
        if not found or not (sites or units):
            continue
        moved = bool(_MOVED.search(text))
        status = "moved" if moved else "completed" if _DONE.search(text) and not _AHEAD.search(text) else "planned"
        pick = found[-1] if moved else found[0]
        label, start, end = window_of(pick, year)
        length = _LENGTH.search(text)
        days = int(length.group(1)) * (7 if length.group(2).lower() == "week" else 1) if length else None
        for ref in sites or [None]:
            caps = [unit_capacity(ref, u) for u in units] if ref else []
            cap = sum(v for v, m in caps if v and m == "b/d") or None
            key = (ref["site"] if ref else None, tuple(units), label, status)
            if key in seen:
                continue
            seen.add(key)
            out.append({"company": filer, "refinery": f"{ref['company']} — {ref['site']}" if ref else None, "units": units,
                        "status": status, "window": label, "start": start, "end": end, "days": days, "capacity_bpd": cap,
                        "crude_bpd": ref["units"].get("OPERATING CAPACITY") if ref else None, "text": text[:600], "filed": filed})
    return out


def _turnaround_sentences(url: str) -> list[str]:
    """The sentences of one filing exhibit that speak of a turnaround (the document itself is not kept)."""
    from .. import docviewer, doctext
    from .kpi8k import sentences
    stamp, data = docviewer.fetch_transient(url)
    _, blocks, _ = doctext.blocks_of(data, stamp["kind"])
    return [s.strip() for b in blocks for s in sentences(b.get("text") or "")
            if re.search(r"turnaround|planned maintenance", s, re.I)][:80]


def planned(today: date, refineries: list[dict], days: int = 150) -> tuple[dict, str, bool]:
    """{"rows", "filings"}: turnarounds in the last earnings releases (8-K exhibits) of the large US refiners, found by
    SEC full-text search. Needs the user's SEC contact, as every SEC request does."""
    if fixture_mode():
        y, filed = today.year + 1, today.isoformat()
        rows = turnaround_rows([f"Sample Refining plans a turnaround of the Port Arthur coker in the first quarter of {y} "
                                "lasting about 45 days."], refineries, "Sample Refining", filed)
        return {"rows": [{**r, "ticker": "SMPL", "url": None} for r in rows], "filings": 1}, now_iso(), False
    from . import edgar, edgar_fts
    edgar._headers()  # says to set the contact before anything is asked
    ciks = {}
    for ticker in REFINERS:
        row = edgar.lookup(ticker)
        if row:
            ciks[str(row["cik"]).zfill(10)] = ticker
    page, ingested, stale = edgar_fts.search(ttl=86400, q="turnaround refinery", forms=("8-K",), ciks=list(ciks),
                                             since=(today - timedelta(days=days)).isoformat(), until=today.isoformat(), sort="date")
    taken: dict[str, int] = {}
    rows, filings = [], 0
    for item in sorted(page["items"], key=lambda x: x["date"] or "", reverse=True):
        cik = str(item["cik"]).zfill(10)
        if cik not in ciks or taken.get(cik, 0) >= 2 or filings >= 14:
            continue
        taken[cik] = taken.get(cik, 0) + 1
        filings += 1
        try:
            found, _, _ = cached(f"refo:turnaround:{item['id']}", 30 * 86400, lambda url=item["url"]: _turnaround_sentences(url))
        except (SourceError, OSError, ValueError):
            continue
        rows += [{**r, "ticker": ciks[cik], "url": item["url"]}
                 for r in turnaround_rows(found, refineries, item["company"], item["date"])]
    seen, out = set(), []
    for r in rows:  # newest filing first: a later release replaces what an older one said of the same work
        key = (r["refinery"], tuple(r["units"]), r["window"][:4])
        if key not in seen:
            seen.add(key)
            out.append(r)
    return {"rows": sorted(out, key=lambda r: (r["start"], r["refinery"] or "")), "filings": filings}, ingested, stale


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
