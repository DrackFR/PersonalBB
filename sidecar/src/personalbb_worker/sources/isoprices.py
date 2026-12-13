"""Hourly day-ahead electricity prices published by the grid operators (US hubs) and European bidding zones.

Keyless (formats checked live on 2026-12-12 unless said otherwise):
  CAISO   OASIS SingleZip PRC_LMP, market run DAM: a zip with one CSV (OPR_DT, OPR_HR, NODE, LMP_TYPE, MW).
  MISO    marketreports/YYYYMMDD_da_expost_lmp.csv: one row per node and value (LMP/MCC/MLC), columns HE 1..HE 24 (EST).
  ISO-NE  histRpts/da-lmp/WW_DALMP_ISO_YYYYMMDD.csv: "D" rows: date, hour ending, location id, name, type, LMP.
  NYISO   public/csv/damlbmp/YYYYMMDDdamlbmp_zone.csv: "Time Stamp","Name","PTID","LBMP ($/MWHr)",… (documented format;
          the host did not resolve from this computer on 2026-12-12, so it was not checked live).
  Europe  energy-charts.info (Fraunhofer ISE, CC BY 4.0, data of ENTSO-E / SMARD): day-ahead price by bidding zone.
With a key:
  PJM     Data Miner 2 da_hrl_lmps (header Ocp-Apim-Subscription-Key, free registration): PJM_API_KEY. Without a key
          the operator is listed as needing one, never fetched.
Not reachable from here without an account: ERCOT (HTTP 403 outside the US; its API needs registration) and SPP.

Hours are the operator's local delivery hours, as published: each operator day is 1..24 (hour ending), a 23/25-hour
daylight-saving day is kept as published (a repeated hour is averaged). Returns {hub id: {"name", "hours": [24]}}.
Fixtures mode returns a deterministic day."""

import csv
import io
import random
import urllib.parse
import zipfile
from datetime import date, datetime, timedelta, timezone

from .. import config, net, secrets
from ..kvcache import cached
from ..net import SourceError, get_bytes, now_iso

CAISO = "CAISO OASIS"
MISO = "MISO"
ISONE = "ISO New England"
NYISO = "NYISO"
PJM = "PJM Data Miner"
EUROPE = "energy-charts.info"
CAISO_URL = "http://oasis.caiso.com/oasisapi/SingleZip"
MISO_URL = "https://docs.misoenergy.org/marketreports/{ymd}_da_expost_lmp.csv"
ISONE_URL = "https://www.iso-ne.com/histRpts/da-lmp/WW_DALMP_ISO_{ymd}.csv"
NYISO_URL = "https://mis.nyiso.com/public/csv/damlbmp/{ymd}damlbmp_zone.csv"
PJM_URL = "https://api.pjm.com/api/v1/da_hrl_lmps"
ENERGYCHARTS_URL = "https://api.energy-charts.info/price"
PJM_KEY = "PJM_API_KEY"
TTL = 6 * 3600
TTL_PAST = 7 * 86400

net.MIN_INTERVAL.setdefault(CAISO, 5.0)  # OASIS refuses bursts (HTTP 429)
net.MIN_INTERVAL.setdefault(EUROPE, 2.0)  # the European tab asks for eight zones; it answers 429 to bursts

OPERATORS = {
    "CAISO": {"source": CAISO, "page": "http://oasis.caiso.com/", "tz": "Pacific", "unit": "US$/MWh"},
    "MISO": {"source": MISO, "page": "https://www.misoenergy.org/markets-and-operations/real-time--market-data/market-reports/",
             "tz": "EST", "unit": "US$/MWh"},
    "ISONE": {"source": ISONE, "page": "https://www.iso-ne.com/isoexpress/web/reports/pricing", "tz": "Eastern", "unit": "US$/MWh"},
    "NYISO": {"source": NYISO, "page": "https://www.nyiso.com/energy-market-operational-data", "tz": "Eastern", "unit": "US$/MWh"},
    "PJM": {"source": PJM, "page": "https://dataminer2.pjm.com/feed/da_hrl_lmps", "tz": "Eastern", "unit": "US$/MWh"},
    "EU": {"source": EUROPE, "page": "https://www.energy-charts.info/", "tz": "CET", "unit": "EUR/MWh"},
}

# operator -> {hub id: (node id in the file, name pt, name en)}
HUBS = {
    "CAISO": {"NP15": ("TH_NP15_GEN-APND", "Califórnia Norte (NP15)", "Northern California (NP15)"),
              "SP15": ("TH_SP15_GEN-APND", "Califórnia Sul (SP15)", "Southern California (SP15)"),
              "ZP26": ("TH_ZP26_GEN-APND", "Califórnia Central (ZP26)", "Central California (ZP26)")},
    "MISO": {k: (node, pt, en) for k, node, pt, en in (
        ("MINN", "MINN.HUB", "Minnesota Hub", "Minnesota Hub"), ("ILLINOIS", "ILLINOIS.HUB", "Illinois Hub", "Illinois Hub"),
        ("INDIANA", "INDIANA.HUB", "Indiana Hub", "Indiana Hub"), ("MICHIGAN", "MICHIGAN.HUB", "Michigan Hub", "Michigan Hub"),
        ("ARKANSAS", "ARKANSAS.HUB", "Arkansas Hub", "Arkansas Hub"), ("LOUISIANA", "LOUISIANA.HUB", "Louisiana Hub", "Louisiana Hub"),
        ("TEXAS", "TEXAS.HUB", "Texas Hub (MISO)", "Texas Hub (MISO)"))},
    "ISONE": {"MASSHUB": (".H.INTERNAL_HUB", "Mass Hub", "Mass Hub"), "BOSTON": (".Z.NEMASSBOST", "Boston (NEMA)", "Boston (NEMA)"),
              "CT": (".Z.CONNECTICUT", "Connecticut", "Connecticut"), "MAINE": (".Z.MAINE", "Maine", "Maine")},
    "NYISO": {"NYC": ("N.Y.C.", "Nova York (cidade)", "New York City"), "LONGIL": ("LONGIL", "Long Island", "Long Island"),
              "HUDVL": ("HUD VL", "Vale do Hudson", "Hudson Valley"), "WEST": ("WEST", "Oeste de Nova York", "New York West")},
    "PJM": {"WESTERN": ("WESTERN HUB", "PJM Western Hub", "PJM Western Hub"), "EASTERN": ("EASTERN HUB", "PJM Eastern Hub", "PJM Eastern Hub"),
            "AEPDAYTON": ("AEP-DAYTON HUB", "AEP-Dayton Hub", "AEP-Dayton Hub"), "NJ": ("NEW JERSEY HUB", "New Jersey Hub", "New Jersey Hub")},
    "EU": {k: (node, pt, en) for k, node, pt, en in (
        ("DE", "DE-LU", "Alemanha-Luxemburgo", "Germany-Luxembourg"), ("FR", "FR", "França", "France"), ("ES", "ES", "Espanha", "Spain"),
        ("NL", "NL", "Países Baixos", "Netherlands"), ("IT", "IT-North", "Itália (Norte)", "Italy (North)"), ("PL", "PL", "Polônia", "Poland"),
        ("NO", "NO2", "Noruega (NO2)", "Norway (NO2)"), ("PT", "PT", "Portugal", "Portugal"))},
}


class NoKey(SourceError):
    def __init__(self):
        super().__init__(PJM, secrets.no_key_text(PJM_KEY))


def _num(x) -> float | None:
    try:
        v = float(str(x).replace(",", ""))
    except (TypeError, ValueError):
        return None
    return v if v == v and abs(v) != float("inf") else None


def _collect(rows: dict[str, dict[int, list]]) -> dict[str, list]:
    """{hub: [24 values]} from {hub: {hour 1..25: [values]}}; hour 25 folds into 24."""
    out = {}
    for hub, hours in rows.items():
        day = [None] * 24
        for h in range(1, 25):
            vals = list(hours.get(h, []))
            if h == 24:
                vals += hours.get(25, [])
            if vals:
                day[h - 1] = sum(vals) / len(vals)
        if any(v is not None for v in day):
            out[hub] = day
    return out


def _wanted(op: str) -> dict[str, str]:
    return {node: hub for hub, (node, _, _) in HUBS[op].items()}


def parse_caiso(data: bytes) -> dict[str, list]:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        text = z.read(z.namelist()[0]).decode("utf-8", "replace")
    except (zipfile.BadZipFile, IndexError, KeyError):
        raise SourceError(CAISO, "resposta não é o zip do OASIS / answer is not the OASIS zip") from None
    if "ERR_CODE" in text[:600] or "<?xml" in text[:100]:
        raise SourceError(CAISO, "OASIS recusou o pedido (sem dados) / OASIS refused the request (no data)")
    want, got = _wanted("CAISO"), {}
    for r in csv.DictReader(io.StringIO(text)):
        hub = want.get(r.get("NODE"))
        v = _num(r.get("MW"))
        h = _num(r.get("OPR_HR"))
        if hub and r.get("LMP_TYPE") == "LMP" and v is not None and h:
            got.setdefault(hub, {}).setdefault(int(h), []).append(v)
    return _collect(got)


def parse_miso(data: bytes) -> dict[str, list]:
    rows = csv.reader(io.StringIO(data.decode("utf-8", "replace")))
    header = None
    want, got = _wanted("MISO"), {}
    for r in rows:
        if header is None:
            if r[:3] == ["Node", "Type", "Value"]:
                header = [i for i, c in enumerate(r) if c.startswith("HE ")]
            continue
        if len(r) < 3 or r[2] != "LMP" or r[0] not in want:
            continue
        for n, i in enumerate(header, 1):
            v = _num(r[i]) if i < len(r) else None
            if v is not None:
                got.setdefault(want[r[0]], {}).setdefault(n, []).append(v)
    if header is None:
        raise SourceError(MISO, "formato do relatório mudou / report format changed")
    return _collect(got)


def parse_isone(data: bytes) -> dict[str, list]:
    want, got = _wanted("ISONE"), {}
    seen = False
    for r in csv.reader(io.StringIO(data.decode("utf-8", "replace"))):
        if len(r) < 7 or r[0] != "D":
            continue
        seen = True
        hub = want.get(r[4])
        v = _num(r[6])
        try:
            h = int(r[2].rstrip("X")) + (24 if r[2].endswith("X") else 0)  # "02X" is the repeated hour
        except ValueError:
            continue
        if hub and v is not None:
            got.setdefault(hub, {}).setdefault(h if h <= 24 else h - 24, []).append(v)
    if not seen:
        raise SourceError(ISONE, "formato do relatório mudou / report format changed")
    return _collect(got)


def parse_nyiso(data: bytes) -> dict[str, list]:
    rows = csv.DictReader(io.StringIO(data.decode("utf-8-sig", "replace")))
    want, got = _wanted("NYISO"), {}
    if not rows.fieldnames or "Name" not in rows.fieldnames:
        raise SourceError(NYISO, "formato do arquivo mudou / file format changed")
    price = next((c for c in rows.fieldnames if c.startswith("LBMP")), None)
    for r in rows:
        hub = want.get((r.get("Name") or "").strip())
        v = _num(r.get(price)) if price else None
        stamp = (r.get("Time Stamp") or "").strip()  # "12/10/2026 00:00" = hour beginning
        if not hub or v is None or len(stamp) < 13:
            continue
        try:
            h = int(stamp[11:13]) + 1
        except ValueError:
            continue
        got.setdefault(hub, {}).setdefault(h, []).append(v)
    return _collect(got)


def parse_pjm(d) -> dict[str, list]:
    items = d.get("items") if isinstance(d, dict) else d
    if items is None:
        raise SourceError(PJM, "resposta sem items / response without items")
    want, got = _wanted("PJM"), {}
    for r in items:
        hub = want.get(str(r.get("pnode_name") or "").strip())
        v = _num(r.get("total_lmp_da"))
        at = str(r.get("datetime_beginning_ept") or "")
        if hub and v is not None and len(at) >= 13:
            got.setdefault(hub, {}).setdefault(int(at[11:13]) + 1, []).append(v)
    return _collect(got)


def parse_europe(d, day: str) -> list:
    """24 hourly values (CET) of one delivery day; quarter-hour series are averaged."""
    from . import energycharts
    hours: dict[int, list] = {}
    for s, v in zip(d.get("unix_seconds") or [], d.get("price") or []):
        if not isinstance(v, (int, float)):
            continue
        local = datetime.fromtimestamp(s + energycharts.cet_offset(s), timezone.utc)
        if local.date().isoformat() == day:
            hours.setdefault(local.hour + 1, []).append(v)
    return _collect({"x": hours}).get("x") or [None] * 24


def fetch_day(op: str, day: str) -> dict[str, list]:
    """One operator, one delivery day (no cache). PJM raises NoKey without a key."""
    d = date.fromisoformat(day)
    ymd = d.strftime("%Y%m%d")
    if op == "CAISO":
        # operating day in Pacific time: the GMT window starts at 07:00/08:00 of the day
        q = {"queryname": "PRC_LMP", "market_run_id": "DAM", "version": "1", "resultformat": "6",
             "node": ",".join(n for n, _, _ in HUBS["CAISO"].values()),
             "startdatetime": f"{ymd}T07:00-0000", "enddatetime": f"{(d + timedelta(days=1)).strftime('%Y%m%d')}T08:00-0000"}
        got = parse_caiso(get_bytes(f"{CAISO_URL}?{urllib.parse.urlencode(q, safe=',:')}", CAISO, timeout=60))
    elif op == "MISO":
        got = parse_miso(get_bytes(MISO_URL.format(ymd=ymd), MISO, timeout=60))
    elif op == "ISONE":
        got = parse_isone(get_bytes(ISONE_URL.format(ymd=ymd), ISONE, timeout=60))
    elif op == "NYISO":
        got = parse_nyiso(get_bytes(NYISO_URL.format(ymd=ymd), NYISO, timeout=60))
    elif op == "PJM":
        key = secrets.get(PJM_KEY)
        if not key:
            raise NoKey()
        q = {"rowCount": "500", "startRow": "1", "type": "HUB", "datetime_beginning_ept": f"{d:%m/%d/%Y} 00:00 to {d:%m/%d/%Y} 23:00"}
        got = parse_pjm(net.get_json(f"{PJM_URL}?{urllib.parse.urlencode(q)}", PJM, timeout=60, headers={"Ocp-Apim-Subscription-Key": key}))
    else:
        raise ValueError("op")
    if not got:
        raise SourceError(OPERATORS[op]["source"], f"sem preços para {day} / no prices for {day}")
    return got


def _europe_day(day: str) -> tuple[dict, str, bool, list]:
    d = date.fromisoformat(day)
    out, errors, stamps, stale = {}, [], [], False
    for hub, (zone, _, _) in HUBS["EU"].items():
        def fetch(zone=zone):
            q = {"bzn": zone, "start": (d - timedelta(days=1)).isoformat(), "end": day}
            raw = net.get_json(f"{ENERGYCHARTS_URL}?{urllib.parse.urlencode(q)}", EUROPE, timeout=40)
            hours = parse_europe(raw, day)
            if not any(v is not None for v in hours):
                raise SourceError(EUROPE, f"{zone}: sem preços / no prices")
            return hours
        try:
            data, ingested, old = cached(f"nrg:iso:EU:{zone}:{day}", _ttl(day), fetch)
        except SourceError as e:
            errors.append(str(e))
            continue
        out[hub] = data
        stamps.append(ingested)
        stale = stale or old
    return out, min(stamps, default=None), stale, errors


def _ttl(day: str) -> float:
    return TTL_PAST if day < (date.today() - timedelta(days=2)).isoformat() else TTL


def fixture_day(op: str, day: str) -> dict[str, list]:
    out = {}
    for i, hub in enumerate(HUBS[op]):
        rng = random.Random(f"iso:{op}:{hub}:{day}")
        base = 45 + 6 * i
        out[hub] = [round(max(1.0, base + (18 if 6 <= h <= 9 or 17 <= h <= 21 else -8 if h < 5 else 0) + rng.gauss(0, 4)), 2) for h in range(24)]
    return out


def day(op: str, day_: str) -> tuple[dict, str | None, bool, list]:
    """(hubs → 24 hourly values, ingested_at, stale, errors) of one operator and delivery day, cached."""
    if op not in OPERATORS:
        raise ValueError(f"op: {' '.join(OPERATORS)}")
    if config.MODE == "fixtures":
        return fixture_day(op, day_), now_iso(), False, []
    if op == "EU":
        return _europe_day(day_)
    try:
        data, ingested, stale = cached(f"nrg:iso:{op}:{day_}", _ttl(day_), lambda: fetch_day(op, day_))
    except SourceError as e:
        return {}, None, False, [str(e)]
    return data, ingested, stale, []


def test() -> str:
    d = (date.today() - timedelta(days=2)).isoformat()
    got = fetch_day("MISO", d)
    return f"MISO {d}: {len(got)} hubs"
