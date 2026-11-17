"""SWAP: swap-rate monitor — B3 DI × pré and DI × IPCA, US Treasury par yields.

BR: B3 "Taxas de Mercado para Swaps" (file TS<AAMMDD> of the Pesquisa por Pregão, TaxaSwap.txt, fixed
width): curve PRE (DI × pré) and DIC (DI × IPCA, real), % a.a. base 252, with calendar-day (DC) and
business-day (DU) counts per vertex. Shown at standard calendar-day tenors; a tenor that is not a vertex
is interpolated flat-forward on business days (DU taken linearly between the two vertices) and flagged.
Changes vs the previous session, one week and one month earlier come from each session's own file. The
download is a ZIP holding a self-extracting archive: it is opened in memory as a ZIP (never run, never
written to disk) and only the two curves are kept (sqlite kv, per session). The older "Taxas Referenciais"
page (www2.bmf.com.br) answers "Unspecified error" for every date, so it is not used. Without any B3 file
the pré curve is derived from DI1 settlements (flat-forward) and labelled so; then only Δ 1D exists.
US: Treasury daily par yields (curves.us_curve, official CSV) with Δ 1D/1W/1M/1Y. There is no free USD swap
(SOFR OIS) curve — ICE swap rates left FRED in 2022 — so SOFR overnight (FRED) is shown as the reference
floating rate.
"""

import io
import json
import math
import time
import zipfile
from datetime import date, timedelta

from . import config, curves, futures, store
from .calendar_br import business_days, is_business_day
from .net import SourceError, get_bytes, now_iso
from .sources import brapi_futures, fred

SOURCE = "B3 (Taxas de Mercado para Swaps)"
URL = "https://www.b3.com.br/pesquisapregao/download?filelist=TS{d:%y%m%d}.ex_,"
PAGE = "https://www.b3.com.br/pt_br/market-data-e-indices/servicos-de-dados/market-data/historico/boletins-diarios/pesquisa-por-pregao/pesquisa-por-pregao/"
CURVES = {"PRE": "DI × pré", "DIC": "DI × IPCA"}
# (calendar days, pt label, en label)
TENORS = [(30, "1M", "1M"), (60, "2M", "2M"), (90, "3M", "3M"), (180, "6M", "6M"), (360, "1A", "1Y"), (720, "2A", "2Y"),
          (1080, "3A", "3Y"), (1800, "5A", "5Y"), (2520, "7A", "7Y"), (3600, "10A", "10Y"), (5400, "15A", "15Y"),
          (7200, "20A", "20Y"), (10800, "30A", "30Y")]
COMPARE = {"1D": 1, "1W": 7, "1M": 30}
MISS_TTL = 3600     # a session file not published yet is retried after an hour
LOOKBACK = 7        # business days tried when looking for a published file


# ------------------------------------------------------------------ parsing (pure)

def parse_taxaswap(text: str, codes=tuple(CURVES)) -> dict:
    """TaxaSwap.txt → {"date": iso, "curves": {code: [[DC, DU, rate %]…]}} (vertices sorted by DC)."""
    out: dict[str, list] = {c: [] for c in codes}
    day = None
    for line in text.splitlines():
        if len(line) < 72:
            continue
        code = line[21:26].strip()
        if code not in out:
            continue
        day = day or f"{line[11:15]}-{line[15:17]}-{line[17:19]}"
        rate = int(line[52:66]) / 1e7 * (-1 if line[51] == "-" else 1)
        out[code].append([int(line[41:46]), int(line[46:51]), rate])
    return {"date": day, "curves": {c: sorted(v) for c, v in out.items()}}


def unzip_taxaswap(blob: bytes) -> str | None:
    """Outer ZIP → inner self-extracting archive (opened as a ZIP) → TaxaSwap.txt; None for an empty ZIP
    (B3 answers that for sessions not published yet or without trading)."""
    outer = zipfile.ZipFile(io.BytesIO(blob))
    if not outer.namelist():
        return None
    inner = outer.read(outer.namelist()[0])
    try:
        z = zipfile.ZipFile(io.BytesIO(inner))
    except zipfile.BadZipFile:
        return inner.decode("latin-1")
    name = next((n for n in z.namelist() if n.lower().endswith(".txt")), None)
    return z.read(name).decode("latin-1") if name else None


def rate_at(points: list, dc: int) -> tuple[float | None, float | None, bool]:
    """(rate %, DU, interpolated) at `dc` calendar days on [[DC, DU, rate]] vertices; None beyond the last one."""
    for p in points:
        if p[0] == dc:
            return p[2], p[1], False
    lo = [p for p in points if p[0] < dc]
    hi = [p for p in points if p[0] > dc]
    if not lo or not hi:
        return None, None, True
    (c1, d1, r1), (c2, d2, r2) = lo[-1], hi[0]
    du = d1 + (d2 - d1) * (dc - c1) / (c2 - c1)
    if d2 <= d1 or du <= 0:
        return r1, du, True
    l1, l2 = math.log1p(r1 / 100) * d1 / 252, math.log1p(r2 / 100) * d2 / 252
    lf = l1 + (l2 - l1) * (du - d1) / (d2 - d1)
    return math.expm1(lf * 252 / du) * 100, du, True


def table(now: dict, then: dict[str, dict | None]) -> list[dict]:
    """Rows per tenor: pré, real, breakeven and Δ bp of the pré rate vs each comparison session."""
    pre, real = now["curves"].get("PRE") or [], now["curves"].get("DIC") or []
    rows = []
    for dc, pt, en in TENORS:
        r, du, interp = rate_at(pre, dc)
        if r is None:
            continue
        rr = rate_at(real, dc)[0] if real else None
        row = {"tenor": pt, "tenor_en": en, "dc": dc, "du": round(du) if du is not None else None, "pre": r, "interp": interp,
               "real": rr, "bei": ((1 + r / 100) / (1 + rr / 100) - 1) * 100 if rr is not None else None}
        for k, f in then.items():
            old = rate_at(f["curves"].get("PRE") or [], dc)[0] if f else None
            row[f"d{k}"] = (r - old) * 100 if old is not None else None
        rows.append(row)
    return rows


# ------------------------------------------------------------------ B3 files

def session_file(d: date) -> dict | None:
    """Parsed curves of one session (kv cache, kept: past files do not change); None if B3 has no file."""
    key = f"swap:b3:{d:%Y%m%d}"
    hit = store.kv_get(key)
    if hit:
        return json.loads(hit)
    miss = store.kv_get(key + ":miss")
    if miss and time.time() - float(miss) < MISS_TTL:
        return None
    try:
        text = unzip_taxaswap(get_bytes(URL.format(d=d), "B3", timeout=45))
    except zipfile.BadZipFile as e:
        raise SourceError("B3", f"arquivo TS{d:%y%m%d} ilegível / file TS{d:%y%m%d} unreadable") from e
    parsed = parse_taxaswap(text) if text else None
    if not parsed or not parsed["curves"].get("PRE"):
        store.kv_set(key + ":miss", str(time.time()))
        return None
    data = {**parsed, "ingested_at": now_iso()}
    store.kv_set(key, json.dumps(data))
    return data


def latest(on_or_before: date, tries: int = LOOKBACK, strict: bool = False) -> dict | None:
    """Most recent published session on or before a date. A failed download moves on to the day before,
    unless strict (comparisons: an earlier session would be mislabelled as "1 day ago")."""
    d, n, err = on_or_before, 0, None
    while n < tries:
        if is_business_day(d):
            n += 1
            try:
                f = session_file(d)
            except SourceError as e:
                if strict:
                    raise
                f, err = None, err or e
            if f:
                return f
        d -= timedelta(days=1)
    if err:
        raise err
    return None


def br_b3(today: date) -> dict:
    now = latest(today)
    if not now:
        raise LookupError(f"{SOURCE}: nenhum arquivo nos últimos {LOOKBACK} pregões / {SOURCE}: no file in the last {LOOKBACK} sessions")
    day = date.fromisoformat(now["date"])
    then, errors = {}, {}
    for k, n in COMPARE.items():
        try:
            then[k] = latest(day - timedelta(days=n), strict=True)
        except SourceError as e:
            then[k], errors[k] = None, str(e)
    return {"date": now["date"], "method": "b3", "source": SOURCE, "url": PAGE, "ingested_at": now.get("ingested_at"),
            "compare": {k: f and f["date"] for k, f in then.items()}, "tenors": table(now, then), "compare_errors": errors}


def br_di1() -> dict:
    """Fallback: the pré curve read off DI1 settlements (flat-forward) at the same tenors; Δ only vs the prior session."""
    ts = brapi_futures.term_structure("DI1")
    board = futures.board("DI1", ts["contracts"], prev=None if ts.get("fixture") else brapi_futures.previous_bar)
    rows = [r for r in board["rows"] if r.get("du") and r["du"] > 0 and r.get("rate") is not None and not r.get("expired")]
    session = date.fromisoformat(board["session"])
    vs = [(r["du"], r["rate"]) for r in rows]
    prev = [(r["du"], r["rate"] - r["chg_bp"] / 1e4) for r in rows if r.get("chg_bp") is not None]
    out = []
    for dc, pt, en in TENORS:
        du = business_days(session, session + timedelta(days=dc))
        r = futures.interp_flat_forward(vs, du)
        if r is None:
            continue
        p = futures.interp_flat_forward(prev, du) if len(prev) == len(vs) else None
        out.append({"tenor": pt, "tenor_en": en, "dc": dc, "du": du, "pre": r * 100, "interp": True, "real": None, "bei": None,
                    "d1D": (r - p) * 1e4 if p is not None else None, "d1W": None, "d1M": None})
    return {"date": board["session"], "method": "di1", "source": ts["source"], "url": None, "ingested_at": ts.get("ingested_at"),
            "stale": ts.get("stale"), "compare": {"1D": None, "1W": None, "1M": None}, "tenors": out}


# ------------------------------------------------------------------ US

def us() -> dict:
    c = curves.h_curve({}, "US")
    keep = ("tenor", "years", "now", "d1D", "d1W", "d1M", "d1Y")
    out = {"date": c.get("date"), "source": c.get("source"), "url": c.get("url"), "ingested_at": c.get("ingested_at"),
           "stale": c.get("stale"), "compare": c.get("compare"), "fixture": c.get("fixture", False),
           "tenors": [{k: t.get(k) for k in keep} for t in c.get("tenors") or []], "sofr": None}
    if config.FRED_API_KEY and config.MODE != "fixtures":
        store.db()
        obs = [o for o in fred.series("SOFR", 1)["obs"] if o["value"] is not None]
        if obs:
            out["sofr"] = {"date": obs[-1]["date"], "value": obs[-1]["value"],
                           "d1D": (obs[-1]["value"] - obs[-2]["value"]) * 100 if len(obs) > 1 else None}
    return out


def h_swap(q):
    errors: dict[str, str] = {}
    br = None
    try:
        br = br_b3(date.today())
    except (SourceError, LookupError) as e:
        errors["B3"] = str(e)
        try:
            br = br_di1()
        except (SourceError, LookupError, ValueError) as e2:
            errors["DI1"] = str(e2)
    try:
        u = us()
    except (SourceError, LookupError, ValueError, KeyError) as e:
        u, errors["US"] = None, str(e)
    return {"br": br, "us": u, "errors": errors, "fetched_at": now_iso()}


ROUTES_GET = [(r"^/api/swap$", h_swap)]
