"""CFTC: Commitments of Traders positioning screen — a curated universe ranked by how extreme each trader class's net
position is against its own history, the week's movers and one contract's history per class.

Data: the CFTC's public reporting (Socrata) through sources/cftc.py — futures-only reports, weekly, dated on the
report's "as of" Tuesday and released (normally) on Friday at 15:30 New York time:
  legacy (L, every contract): non-commercial, commercial, non-reportable;
  disaggregated (D, commodities): producer/merchant/processor/user, swap dealers, managed money, other reportables;
  traders in financial futures (T, financials): dealer/intermediary, asset manager/institutional, leveraged funds,
  other reportables.
One batched query per report (`cftc_contract_market_code in (…)`) brings five years of the whole universe; it is
cached in the kv table (namespace cftc) and refreshed only when a new report is due: from the expected release time
(holiday rule below) it is retried at most hourly until the new week appears, otherwise at most every three days.

Comparable groups (the classes are NOT identical across reports — the mapping is shown on screen):
  SPEC  "especuladores": managed money (D) / leveraged funds (T); legacy: non-commercial;
  AM    "gestores": asset managers/institutional (T only — D and L have no such class: null with the reason);
  HEDGE "produtores/hedgers": producer/merchant (D) / dealer/intermediary (T, the sell side, not producers);
        legacy: commercial.
Commodities resolve the groups in D, financials in T; NONCOMM / COMM / NONREPT use the legacy report for every
contract, MM / PM / SWAP only D, LEV / DEALER only T, OTHER the contract's own D or T report.

Per contract and class, on the latest report:
  net        = long − short (contracts; spreads excluded)
  net %OI    = 100 × net / open interest
  Δnet       = net_t − net_(t−1 week)    (only when the previous report is 4–10 days earlier; a gap gives null)
  Δ %OI      = 100 × Δnet / OI_t         (the week's flow as a share of the market; "movers" sort on it)
  Δ share pp = net%OI_t − net%OI_(t−1)
  COT index  = 100 × (x_t − min) / (max − min) over the window (1Y, 3Y default, 5Y), x = net (or net %OI)
  percentile = 100 × (#{x < x_t} + ½ #{x = x_t}) / n over the same window (empirical mid-rank, current week
               included: symmetric, so the window's minimum and maximum sit at 50/n and 100 − 50/n)
  A window without variation (max = min, e.g. a class holding nothing) has neither: both null, never flagged.
  The window holds the reports dated after (latest − 365.25 × years days); fewer than 26 weeks → null, fewer than
  90 % of the expected weeks → computed but flagged partial. The same rule applies to the latest week and to every
  week of the rolling series in the detail (`rolling_partial`). Extremes: ≤ lo or ≥ hi (15 / 85 by default).
Release date: the Friday of the as-of week; when a US federal holiday falls on its Wednesday, Thursday or Friday the
CFTC releases on the next business day after Friday (a Monday or Tuesday holiday does not delay it — checked against
the CFTC's published 2026 schedule) — an estimate from the calendar, not a field of the data. Stale when the latest
report is older than the one due a day after its expected release. Reports are compared by week, not by exact date:
when the Tuesday is a holiday the CFTC dates the report on the Monday before.
"""

import hashlib
import math
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

from .kvcache import cached
from .markethours import _nth_weekday, _ny, _observed
from .net import SourceError
from .sources import cftc

SOURCE = cftc.SOURCE
URL = cftc.URL
DATE = cftc.DATE
CACHE_VERSION = 1
SCREEN_YEARS = 5          # history fetched for the ranking (largest window)
DETAIL_YEARS = 10         # history fetched for one contract's detail
MAX_TTL = 3 * 86400       # a cached report set is re-read at least every three days (revisions)
RETRY_TTL = 3600          # once a new report is due: at most one query per report per hour until it appears
LONG_LATE_TTL = 6 * 3600  # when the data is more than five weeks behind (a CFTC outage): every six hours
STALE_GRACE = timedelta(hours=26)
MIN_OBS = 26
FULL_SHARE = 0.9
WEEKS_PER_YEAR = 365.25 / 7
WINDOWS = {"1Y": 1, "3Y": 3, "5Y": 5}
DEFAULT_WINDOW = "3Y"
SPARK_WEEKS = 52
PAGE = 50000

# trader classes per report: the long/short columns are cftc.POS[(report, stem)][:2]
STEMS = {"L": ("noncomm", "comm", "nonrept"),
         "D": ("prod_merc", "swap", "m_money", "other_rept"),
         "T": ("dealer", "asset_mgr", "lev_money", "other_rept")}
REPORT_NAME = {"L": ("Legado", "Legacy"), "D": ("Desagregado", "Disaggregated"), "T": ("TFF (financeiros)", "TFF (financials)")}
CLASS_NAME = {
    ("L", "noncomm"): ("Não comerciais", "Non-commercial"),
    ("L", "comm"): ("Comerciais", "Commercial"),
    ("L", "nonrept"): ("Não reportáveis", "Non-reportable"),
    ("D", "prod_merc"): ("Produtores/comerciantes", "Producer/merchant"),
    ("D", "swap"): ("Swap dealers", "Swap dealers"),
    ("D", "m_money"): ("Managed money", "Managed money"),
    ("D", "other_rept"): ("Outros reportáveis", "Other reportables"),
    ("T", "dealer"): ("Dealers/intermediários", "Dealer/intermediary"),
    ("T", "asset_mgr"): ("Asset managers/institucionais", "Asset manager/institutional"),
    ("T", "lev_money"): ("Leveraged funds", "Leveraged funds"),
    ("T", "other_rept"): ("Outros reportáveis", "Other reportables"),
}

# The comparable groups: report → class stem (missing report = the group does not exist there)
GROUPS = {
    "SPEC": {"L": "noncomm", "D": "m_money", "T": "lev_money"},
    "AM": {"T": "asset_mgr"},
    "HEDGE": {"L": "comm", "D": "prod_merc", "T": "dealer"},
}
GROUP_NAME = {"SPEC": ("Especuladores", "Speculators"), "AM": ("Gestores", "Asset managers"),
              "HEDGE": ("Produtores/hedgers", "Producers/hedgers")}
# class keys accepted by ?cls=: the groups, then explicit classes (report, stem); OTHER resolves to D or T by kind
EXPLICIT = {"NONCOMM": ("L", "noncomm"), "COMM": ("L", "comm"), "NONREPT": ("L", "nonrept"),
            "MM": ("D", "m_money"), "PM": ("D", "prod_merc"), "SWAP": ("D", "swap"),
            "LEV": ("T", "lev_money"), "DEALER": ("T", "dealer"), "OTHER": (None, "other_rept")}
CLASS_KEYS = (*GROUPS, *EXPLICIT)

# The curated universe: id, CFTC contract market code (checked against Socrata 2026-11-10), kind (com → D,
# fin → T), sector, name pt, name en, note (pt, en) or None.
UNIVERSE = [
    ("BRL", "102741", "fin", "FX", "Real brasileiro (CME)", "Brazilian real (CME)", None),
    ("DXY", "098662", "fin", "FX", "Índice do dólar (ICE)", "US dollar index (ICE)", None),
    ("EUR", "099741", "fin", "FX", "Euro (CME)", "Euro FX (CME)", None),
    ("JPY", "097741", "fin", "FX", "Iene (CME)", "Japanese yen (CME)", None),
    ("MXN", "095741", "fin", "FX", "Peso mexicano (CME)", "Mexican peso (CME)", None),
    ("SOY", "005602", "com", "GRAINS", "Soja (CBOT)", "Soybeans (CBOT)", None),
    ("SOYOIL", "007601", "com", "GRAINS", "Óleo de soja (CBOT)", "Soybean oil (CBOT)", None),
    ("SOYMEAL", "026603", "com", "GRAINS", "Farelo de soja (CBOT)", "Soybean meal (CBOT)", None),
    ("CORN", "002602", "com", "GRAINS", "Milho (CBOT)", "Corn (CBOT)", None),
    ("WHEAT", "001602", "com", "GRAINS", "Trigo SRW (CBOT)", "Wheat SRW (CBOT)", None),
    ("KCWHEAT", "001612", "com", "GRAINS", "Trigo HRW (KC)", "Wheat HRW (KC)", None),
    ("SUGAR", "080732", "com", "SOFTS", "Açúcar nº 11 (ICE)", "Sugar No. 11 (ICE)", None),
    ("COFFEE", "083731", "com", "SOFTS", "Café C (ICE)", "Coffee C (ICE)", None),
    ("COTTON", "033661", "com", "SOFTS", "Algodão nº 2 (ICE)", "Cotton No. 2 (ICE)", None),
    ("OJ", "040701", "com", "SOFTS", "Suco de laranja (ICE)", "Orange juice FCOJ (ICE)", None),
    ("LCATTLE", "057642", "com", "LIVESTOCK", "Boi gordo (CME)", "Live cattle (CME)", None),
    ("FCATTLE", "061641", "com", "LIVESTOCK", "Bezerro/feeder (CME)", "Feeder cattle (CME)", None),
    ("WTI", "067651", "com", "ENERGY", "Petróleo WTI (NYMEX)", "WTI crude (NYMEX)", None),
    ("BRENT", "06765T", "com", "ENERGY", "Brent last day (NYMEX)", "Brent last day (NYMEX)",
     ("O Brent da ICE Futures Europe não é reportado à CFTC; este é o contrato financeiro de Brent da NYMEX.",
      "ICE Futures Europe Brent is not reported to the CFTC; this is NYMEX's financial Brent contract.")),
    ("NATGAS", "023651", "com", "ENERGY", "Gás natural Henry Hub (NYMEX)", "Natural gas Henry Hub (NYMEX)", None),
    ("GOLD", "088691", "com", "METALS", "Ouro (COMEX)", "Gold (COMEX)", None),
    ("SILVER", "084691", "com", "METALS", "Prata (COMEX)", "Silver (COMEX)", None),
    ("COPPER", "085692", "com", "METALS", "Cobre (COMEX)", "Copper (COMEX)", None),
    ("ES", "13874A", "fin", "EQUITY", "E-mini S&P 500 (CME)", "E-mini S&P 500 (CME)", None),
    ("NQ", "209742", "fin", "EQUITY", "E-mini Nasdaq-100 (CME)", "E-mini Nasdaq-100 (CME)", None),
    ("RTY", "239742", "fin", "EQUITY", "E-mini Russell 2000 (CME)", "E-mini Russell 2000 (CME)", None),
    ("VIX", "1170E1", "fin", "EQUITY", "VIX futuros (CFE)", "VIX futures (CFE)", None),
    ("TU", "042601", "fin", "RATES", "Treasury 2 anos (CBOT)", "2-year T-note (CBOT)", None),
    ("FV", "044601", "fin", "RATES", "Treasury 5 anos (CBOT)", "5-year T-note (CBOT)", None),
    ("TY", "043602", "fin", "RATES", "Treasury 10 anos (CBOT)", "10-year T-note (CBOT)", None),
    ("US", "020601", "fin", "RATES", "Treasury bond (CBOT)", "Treasury bond (CBOT)", None),
    ("SOFR", "134741", "fin", "RATES", "SOFR 3 meses (CME)", "3-month SOFR (CME)",
     ("Substitui o Eurodólar (descontinuado em jun/2023).", "Replaces Eurodollar futures (discontinued June 2023).")),
    ("FF", "045601", "fin", "RATES", "Fed funds 30 dias (CBOT)", "30-day fed funds (CBOT)", None),
]
SECTOR_NAME = {"FX": ("Moedas", "FX"), "GRAINS": ("Grãos", "Grains"), "SOFTS": ("Softs", "Softs"),
               "LIVESTOCK": ("Pecuária", "Livestock"), "ENERGY": ("Energia", "Energy"), "METALS": ("Metais", "Metals"),
               "EQUITY": ("Índices de ações", "Equity indices"), "RATES": ("Juros", "Rates")}
BY_ID = {u[0]: u for u in UNIVERSE}
BY_CODE = {u[1]: u for u in UNIVERSE}
UNIVERSE_CODES = tuple(u[1] for u in UNIVERSE)
UNIVERSE_SIG = hashlib.sha1(",".join(UNIVERSE_CODES).encode()).hexdigest()[:10]


def _why(code: str, pt: str, en: str) -> dict:
    return {"code": code, "pt": pt, "en": en}


# ------------------------------------------------------------------ release calendar

def federal_holidays(year: int) -> frozenset[date]:
    """US federal holidays (observed dates) of `year`, plus Dec 31 when the next New Year's Day is a Saturday."""
    days = {
        _observed(date(year, 1, 1)),
        _nth_weekday(year, 1, 0, 3),    # Martin Luther King Jr. Day
        _nth_weekday(year, 2, 0, 3),    # Washington's Birthday
        _nth_weekday(year, 5, 0, -1),   # Memorial Day
        _observed(date(year, 6, 19)),   # Juneteenth
        _observed(date(year, 7, 4)),
        _nth_weekday(year, 9, 0, 1),    # Labor Day
        _nth_weekday(year, 10, 0, 2),   # Columbus Day
        _observed(date(year, 11, 11)),  # Veterans Day
        _nth_weekday(year, 11, 3, 4),   # Thanksgiving
        _observed(date(year, 12, 25)),
    }
    if date(year + 1, 1, 1).weekday() == 5:
        days.add(date(year, 12, 31))
    return frozenset(d for d in days if d.year == year)


def _holiday(d: date) -> bool:
    return d in federal_holidays(d.year)


def release_date(as_of: date) -> date:
    """Expected release day of the report dated `as_of` (a Tuesday, or the Monday when the Tuesday is a holiday):
    that week's Friday, or the next business day after it when a federal holiday falls on the week's Wednesday,
    Thursday or Friday. A Monday or Tuesday holiday leaves the release on Friday (CFTC 2026 schedule: the MLK,
    Presidents', Memorial, Labor and Columbus Day weeks release on Friday; New Year's Day on a Thursday, Juneteenth
    and July 4 observed on a Friday, Veterans Day on a Wednesday, Thanksgiving and Christmas on a Friday release on
    the Monday after)."""
    fri = as_of + timedelta(days=(4 - as_of.weekday()) % 7)
    if not any(_holiday(fri - timedelta(days=k)) for k in range(3)):
        return fri
    d = fri + timedelta(days=1)
    while d.weekday() >= 5 or _holiday(d):
        d += timedelta(days=1)
    return d


def release_time(as_of: date) -> datetime:
    r = release_date(as_of)
    return datetime(r.year, r.month, r.day, 15, 30, tzinfo=_ny(r))


def due_as_of(now: datetime) -> date:
    """The latest report date (Tuesday) whose expected release time has passed at `now` (aware)."""
    d = now.astimezone(_ny(now.date())).date()
    t = d - timedelta(days=(d.weekday() - 1) % 7)
    while release_time(t) > now:
        t -= timedelta(days=7)
    return t


def freshness(latest: str | None, now: datetime | None = None) -> dict:
    """Report date, expected release and the staleness flag for the latest report date in the data."""
    now = now or datetime.now(timezone.utc)
    due = due_as_of(now - STALE_GRACE)
    out = {"as_of": latest, "released": None, "expected_as_of": due.isoformat(), "next_as_of": None,
           "next_release": None, "stale": True, "weeks_behind": None, "holiday_week": False}
    nxt = due_as_of(now) + timedelta(days=7)
    out["next_as_of"], out["next_release"] = nxt.isoformat(), release_date(nxt).isoformat()
    if not latest:
        return out
    lt = date.fromisoformat(latest)
    rel = release_date(lt)
    out["released"] = rel.isoformat()
    out["holiday_week"] = rel.weekday() != 4
    behind = max(0, (due - lt).days // 7)
    out["weeks_behind"] = behind
    out["stale"] = behind > 0
    return out


# ------------------------------------------------------------------ fetch and cache

def _int(x: float | None):
    return int(x) if x is not None and float(x).is_integer() else x


def compact(rep: str, rows: list[dict]) -> dict:
    """Socrata rows of report `rep` → {code: {d: [dates], oi: [...], net: {stem: [...]}}}, dates ascending. A missing
    long or short leaves that week's net None (never 0)."""
    stems = STEMS[rep]
    by: dict[str, dict[str, tuple]] = {}
    for r in rows:
        code = str(r.get("cftc_contract_market_code") or "").strip().upper()
        d = str(r.get(DATE) or "")[:10]
        if not code or len(d) != 10:
            continue
        nets = {s: _int(cftc.value(r, rep, s, "net")) for s in stems}
        by.setdefault(code, {})[d] = (_int(cftc._num(r.get("open_interest_all"))), nets)
    out = {}
    for code, m in by.items():
        ds = sorted(m)
        out[code] = {"d": ds, "oi": [m[d][0] for d in ds], "net": {s: [m[d][1][s] for d in ds] for s in stems}}
    return out


def _query(rep: str, **params) -> list[dict]:
    """cftc._query with a body that is not JSON (an HTML maintenance page, a truncated response) reported as a
    SourceError, so the kv cache serves the previous copy marked stale instead of failing the whole report."""
    try:
        return cftc._query(rep, **params)
    except SourceError:
        raise
    except ValueError as e:  # json.JSONDecodeError and UnicodeDecodeError are both ValueErrors
        raise SourceError(SOURCE, f"resposta não é JSON ({type(e).__name__}) / response is not JSON ({type(e).__name__})") from e


def _behind(last: str | None, due: date) -> bool:
    """True when the data lacks the report of `due`'s week. Compared by week: a holiday Tuesday dates the report on
    the Monday before, which is that week's report, not an older one."""
    return not last or (due - date.fromisoformat(last)).days >= 7


def _fetch(rep: str, codes: tuple[str, ...], years: int) -> dict:
    for c in codes:  # interpolated into SoQL: only plain contract codes
        if not cftc._CODE.match(c):
            raise LookupError(f"CFTC: código de contrato inválido {c!r} / CFTC: invalid contract code {c!r}")
    stems = STEMS[rep]
    cols = [c for s in stems for c in cftc.POS[(rep, s)][:2]]
    start = (date.today() - timedelta(days=round(365.25 * years) + 21)).isoformat()
    inl = ",".join(f"'{c}'" for c in codes)
    where = f"cftc_contract_market_code in({inl}) AND {DATE} >= '{start}'"
    rows: list[dict] = []
    while True:
        page = _query(rep, **{"$select": ",".join([DATE, "cftc_contract_market_code", "open_interest_all", *cols]),
                                   "$where": where, "$order": f"{DATE} ASC, cftc_contract_market_code ASC",
                                   "$limit": PAGE, "$offset": len(rows)})
        rows += page
        if len(page) < PAGE:
            break
    data = compact(rep, rows)
    names = {}
    if rep == "L" and data:  # the CFTC's own market names, from the latest weeks only
        recent = (date.today() - timedelta(days=60)).isoformat()
        for r in _query("L", **{"$select": f"cftc_contract_market_code,market_and_exchange_names,{DATE}",
                                     "$where": f"cftc_contract_market_code in({inl}) AND {DATE} >= '{recent}'",
                                     "$order": f"{DATE} DESC", "$limit": 5000}):
            c = str(r.get("cftc_contract_market_code") or "").strip().upper()
            if c and c not in names and r.get("market_and_exchange_names"):
                names[c] = str(r["market_and_exchange_names"]).strip()
    last = max((v["d"][-1] for v in data.values() if v["d"]), default=None)
    return {"years": years, "codes": data, "names": names, "last": last, "requested": list(codes)}


def load(rep: str, codes: tuple[str, ...], years: int, key: str, now: datetime | None = None) -> tuple[dict, str, bool]:
    """(data, ingested_at, stale) of one report for `codes`, refreshed by the release calendar (module doc)."""
    now = now or datetime.now(timezone.utc)
    fetch = lambda: _fetch(rep, codes, years)  # noqa: E731
    data, ingested, stale = cached(key, MAX_TTL, fetch)
    due = due_as_of(now)
    last = data.get("last")
    if not stale and _behind(last, due):
        late = last and (due - date.fromisoformat(last)).days > 35
        data, ingested, stale = cached(key, LONG_LATE_TTL if late else RETRY_TTL, fetch)
    return data, ingested, stale


def _universe_key(rep: str) -> str:
    return f"cftc:screen:v{CACHE_VERSION}:{rep}:u{UNIVERSE_SIG}:{SCREEN_YEARS}"


def _contract_key(rep: str, code: str) -> str:
    return f"cftc:screen:v{CACHE_VERSION}:{rep}:{code}:{DETAIL_YEARS}"


def _load_all(reps: tuple[str, ...], loader) -> tuple[dict, dict]:
    """Each report loaded in parallel: ({rep: (data, ingested, stale)}, {rep: error}). A failing report never hides
    the others; when all fail the first error is raised."""
    got, errors = {}, {}
    with ThreadPoolExecutor(max_workers=len(reps)) as pool:
        futs = {rep: pool.submit(loader, rep) for rep in reps}
        for rep, f in futs.items():
            try:
                got[rep] = f.result()
            except (SourceError, LookupError, ValueError) as e:
                errors[rep] = e
    if not got and errors:
        raise next(iter(errors.values()))
    return got, {rep: str(e) for rep, e in errors.items()}


# ------------------------------------------------------------------ statistics (pure)

def window_values(dates: list[str], xs: list, end: int, years: int) -> list[float]:
    """Non-null values of xs[0..end] dated after (dates[end] − 365.25 × years days)."""
    cut = (date.fromisoformat(dates[end]) - timedelta(days=round(365.25 * years))).isoformat()
    return [x for d, x in zip(dates[:end + 1], xs[:end + 1]) if d > cut and x is not None]


def cot_index(values: list[float], x: float) -> float | None:
    """100 × (x − min) / (max − min); null when the window has no variation."""
    lo, hi = min(values), max(values)
    return None if hi == lo else 100 * (x - lo) / (hi - lo)


def percentile(values: list[float], x: float) -> float | None:
    """Empirical mid-rank: 100 × (#{v < x} + ½ #{v = x}) / n. Symmetric (the minimum and maximum of n distinct
    values sit at 50/n and 100 − 50/n) and ties share their rank; null when the window has no variation, like the
    COT index (a flat series is not "at its maximum")."""
    if min(values) == max(values):
        return None
    below = sum(1 for v in values if v < x)
    equal = sum(1 for v in values if v == x)
    return 100 * (below + 0.5 * equal) / len(values)


def expected_weeks(years: int) -> int:
    return round(WEEKS_PER_YEAR * years)


def window_partial(n: int, years: int) -> bool:
    """A window holding fewer than 90 % of its expected weeks: statistics computed but flagged partial."""
    return n < FULL_SHARE * expected_weeks(years)


def quantile(sorted_vals: list[float], q: float) -> float:
    """Linear-interpolation quantile of an ascending list."""
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = q * (len(sorted_vals) - 1)
    i = int(math.floor(pos))
    j = min(i + 1, len(sorted_vals) - 1)
    return sorted_vals[i] + (sorted_vals[j] - sorted_vals[i]) * (pos - i)


def pct_oi(net, oi):
    return 100 * net / oi if net is not None and oi else None


def class_stats(dates: list[str], nets: list, ois: list, years: int, basis: str = "net",
                lo: float = 15, hi: float = 85) -> dict:
    """Latest-week statistics of one class: net, %OI, weekly change, COT index and percentile over the window.
    Every missing input gives null with its reason in `notes`; partial results list the fields in `missing`."""
    out = {"as_of": None, "net": None, "net_pct_oi": None, "oi": None, "chg_net": None, "chg_pct_oi": None,
           "chg_share_pp": None, "index": None, "pctile": None, "n": 0, "expected_n": expected_weeks(years),
           "window_from": None, "min": None, "max": None, "band_lo": None, "band_hi": None, "extreme": None,
           "partial": False, "missing": [], "notes": []}
    if not dates:
        out["missing"] = ["net", "net_pct_oi", "chg_net", "index", "pctile"]
        out["notes"].append(_why("no_data", "sem relatórios para este contrato", "no reports for this contract"))
        out["partial"] = True
        return out
    end = len(dates) - 1
    out["as_of"], out["oi"] = dates[end], ois[end]
    net = nets[end]
    if net is None:
        out["missing"] = ["net", "net_pct_oi", "chg_net", "index", "pctile"]
        out["notes"].append(_why("no_net", "posições comprada/vendida ausentes no último relatório",
                                 "long/short positions missing from the latest report"))
        out["partial"] = True
        return out
    out["net"] = net
    out["net_pct_oi"] = pct_oi(net, ois[end])
    if out["net_pct_oi"] is None:
        out["missing"].append("net_pct_oi")
        out["notes"].append(_why("no_oi", "contratos em aberto ausentes ou zero", "open interest missing or zero"))
    # weekly change: the previous report must be about one week earlier
    if end >= 1:
        gap = (date.fromisoformat(dates[end]) - date.fromisoformat(dates[end - 1])).days
        prev = nets[end - 1]
        if 4 <= gap <= 10 and prev is not None:
            out["chg_net"] = net - prev
            out["chg_pct_oi"] = pct_oi(out["chg_net"], ois[end])
            prev_share = pct_oi(prev, ois[end - 1])
            if out["net_pct_oi"] is not None and prev_share is not None:
                out["chg_share_pp"] = out["net_pct_oi"] - prev_share
        elif prev is None:
            out["notes"].append(_why("prev_missing", "posição da semana anterior ausente", "previous week's position missing"))
        else:
            out["notes"].append(_why("gap", f"semana anterior ausente (intervalo de {gap} dias)",
                                     f"previous week missing ({gap}-day gap)"))
    else:
        out["notes"].append(_why("first", "sem relatório anterior", "no earlier report"))
    if out["chg_net"] is None:
        out["missing"].append("chg_net")
    # window statistics
    xs = nets if basis == "net" else [pct_oi(n, o) for n, o in zip(nets, ois)]
    x = xs[end]
    if x is None:
        out["missing"] += ["index", "pctile"]
        out["notes"].append(_why("no_basis", "valor-base ausente (OI)", "basis value missing (OI)"))
    else:
        vals = window_values(dates, xs, end, years)
        out["n"] = len(vals)
        out["window_from"] = (date.fromisoformat(dates[end]) - timedelta(days=round(365.25 * years))).isoformat()
        if len(vals) < MIN_OBS:
            out["missing"] += ["index", "pctile"]
            out["notes"].append(_why("short", f"histórico curto: {len(vals)} semanas (mínimo {MIN_OBS})",
                                     f"short history: {len(vals)} weeks (minimum {MIN_OBS})"))
        else:
            srt = sorted(vals)
            out["min"], out["max"] = srt[0], srt[-1]
            out["band_lo"], out["band_hi"] = quantile(srt, lo / 100), quantile(srt, hi / 100)
            out["pctile"] = percentile(vals, x)
            out["index"] = cot_index(vals, x)
            if out["index"] is None:
                out["missing"] += ["index", "pctile"]
                out["notes"].append(_why("flat", "sem variação na janela: índice e percentil indefinidos",
                                         "no variation in the window: index and percentile undefined"))
            if window_partial(len(vals), years):
                out["partial"] = True
                out["notes"].append(_why("window_partial",
                                         f"janela incompleta: {len(vals)} de ~{out['expected_n']} semanas",
                                         f"incomplete window: {len(vals)} of ~{out['expected_n']} weeks"))
    out["partial"] = out["partial"] or bool(out["missing"])
    return out


def flag(value: float | None, lo: float, hi: float) -> str | None:
    if value is None:
        return None
    return "high" if value >= hi else "low" if value <= lo else None


def rolling(dates: list[str], xs: list, years: int) -> tuple[list, list, list]:
    """(percentile, COT index, partial) of each week within its own trailing window, by the same rule as
    class_stats: null below MIN_OBS weeks, where the value is missing or where the window is flat; computed but
    partial (True) below 90 % of the expected weeks."""
    span = timedelta(days=round(365.25 * years))
    pct: list = []
    idx: list = []
    part: list = []
    start = 0
    for i, x in enumerate(xs):
        cut = (date.fromisoformat(dates[i]) - span).isoformat()
        while start < i and dates[start] <= cut:
            start += 1
        vals = [v for v in xs[start:i + 1] if v is not None] if x is not None else []
        if len(vals) < MIN_OBS:
            pct.append(None)
            idx.append(None)
            part.append(False)
            continue
        p = percentile(vals, x)
        v = cot_index(vals, x)
        pct.append(round(p, 2) if p is not None else None)
        idx.append(round(v, 2) if v is not None else None)
        part.append(p is not None and window_partial(len(vals), years))
    return pct, idx, part


# ------------------------------------------------------------------ class resolution

def resolve(key: str, kind: str) -> tuple[str | None, str | None, dict | None]:
    """(report, stem, None) for class key `key` on a contract of kind com|fin, or (None, None, reason)."""
    if key in GROUPS:
        rep = "D" if kind == "com" else "T"
        stem = GROUPS[key].get(rep)
        if stem is None:
            return None, None, _why("no_class", "o relatório desagregado (commodities) não tem classe de gestores (asset managers)",
                                    "the disaggregated report (commodities) has no asset-manager class")
        return rep, stem, None
    rep, stem = EXPLICIT[key]
    if rep is None:
        rep = "D" if kind == "com" else "T"
    if rep == "D" and kind != "com":
        return None, None, _why("no_report", "classe do relatório desagregado: só commodities",
                                "disaggregated-report class: commodities only")
    if rep == "T" and kind != "fin":
        return None, None, _why("no_report", "classe do relatório TFF: só financeiros", "TFF-report class: financials only")
    return rep, stem, None


def mapping() -> list[dict]:
    """The comparable groups, one row per group with the class each report uses (shown on screen)."""
    out = []
    for g, reps in GROUPS.items():
        row = {"group": g, "pt": GROUP_NAME[g][0], "en": GROUP_NAME[g][1]}
        for rep in ("L", "D", "T"):
            stem = reps.get(rep)
            row[rep] = {"stem": stem, "pt": CLASS_NAME[(rep, stem)][0], "en": CLASS_NAME[(rep, stem)][1]} if stem else None
        out.append(row)
    return out


def class_label(key: str) -> dict:
    if key in GROUPS:
        return {"key": key, "group": True, "pt": GROUP_NAME[key][0], "en": GROUP_NAME[key][1]}
    rep, stem = EXPLICIT[key]
    if rep is None:
        return {"key": key, "group": False, "pt": "Outros reportáveis (D ou T)", "en": "Other reportables (D or T)",
                "report": None}
    return {"key": key, "group": False, "pt": f"{CLASS_NAME[(rep, stem)][0]} ({REPORT_NAME[rep][0]})",
            "en": f"{CLASS_NAME[(rep, stem)][1]} ({REPORT_NAME[rep][1]})", "report": rep}


# ------------------------------------------------------------------ parameters

def _params(q) -> dict:
    w = str(q.get("window") or DEFAULT_WINDOW).upper()
    if w not in WINDOWS:
        raise ValueError("window: 1Y, 3Y ou 5Y / window: 1Y, 3Y or 5Y")
    key = str(q.get("cls") or "SPEC").upper()
    if key not in CLASS_KEYS:
        raise ValueError(f"cls: {', '.join(CLASS_KEYS)}")
    try:
        lo, hi = float(q.get("lo") or 15), float(q.get("hi") or 85)
    except ValueError:
        raise ValueError("lo/hi: números entre 0 e 100 / lo/hi: numbers between 0 and 100") from None
    if not (0 <= lo < 50 < hi <= 100):
        raise ValueError("limiares: 0 ≤ lo < 50 < hi ≤ 100 / thresholds: 0 <= lo < 50 < hi <= 100")
    rank = str(q.get("rank") or "pctile").lower()
    if rank not in ("pctile", "index"):
        raise ValueError("rank: pctile ou index / rank: pctile or index")
    basis = str(q.get("basis") or "net").lower()
    if basis not in ("net", "pct_oi"):
        raise ValueError("basis: net ou pct_oi / basis: net or pct_oi")
    return {"window": w, "years": WINDOWS[w], "cls": key, "lo": lo, "hi": hi, "rank": rank, "basis": basis}


def _method(p: dict) -> dict:
    x_pt = "posição líquida (contratos)" if p["basis"] == "net" else "posição líquida em % do OI"
    x_en = "net position (contracts)" if p["basis"] == "net" else "net position as % of OI"
    return {
        "pt": f"x = {x_pt}. Índice COT = 100 × (x − mín) ÷ (máx − mín) na janela de {p['window']}; percentil = 100 × "
              "(nº de semanas com x < x atual + ½ nº com x = x atual) ÷ nº de semanas na janela (posto empírico médio, "
              "semana atual incluída; janela sem variação → ambos nulos). "
              f"Extremo: ≤ {p['lo']:g} ou ≥ {p['hi']:g} ({'percentil' if p['rank'] == 'pctile' else 'índice COT'}). "
              "Líquido = comprado − vendido (spreads fora); % OI = 100 × líquido ÷ contratos em aberto; "
              "Δ % OI = 100 × Δ líquido na semana ÷ OI atual.",
        "en": f"x = {x_en}. COT index = 100 × (x − min) ÷ (max − min) over the {p['window']} window; percentile = 100 × "
              "(weeks with x < current x + ½ weeks with x = current x) ÷ weeks in the window (empirical mid-rank, "
              "current week included; a window without variation → both null). "
              f"Extreme: ≤ {p['lo']:g} or ≥ {p['hi']:g} ({'percentile' if p['rank'] == 'pctile' else 'COT index'}). "
              "Net = long − short (spreads excluded); % OI = 100 × net ÷ open interest; "
              "Δ % OI = 100 × the week's Δ net ÷ current OI.",
    }


ASSUMPTIONS = [
    _why("futures_only", "Relatórios só de futuros (sem opções); posições na terça, divulgadas na sexta 15:30 ET.",
         "Futures-only reports (no options); positions as of Tuesday, released Friday 15:30 ET."),
    _why("not_identical", "As classes não são idênticas entre relatórios: managed money ≠ leveraged funds ≠ não comerciais; "
         "dealers (TFF) são o lado vendedor/intermediário, não produtores.",
         "Classes are not identical across reports: managed money ≠ leveraged funds ≠ non-commercial; "
         "TFF dealers are the sell side/intermediaries, not producers."),
    _why("hedgers_short", "Produtores/hedgers costumam ficar vendidos líquidos: o percentil mede a posição contra a "
         "própria história, não a direção absoluta.",
         "Producers/hedgers are usually net short: the percentile ranks the position against its own history, "
         "not its absolute direction."),
    _why("oi_trend", "Percentis da posição em contratos sofrem com a tendência do OI; use a base % OI para comparar "
         "períodos com OI muito diferente.",
         "Percentiles of positions in contracts are affected by OI trends; use the % OI basis when OI changed a lot."),
    _why("release_estimate", "Data de divulgação estimada pelo calendário (feriado federal na quarta, quinta ou sexta da "
         "semana → próximo dia útil após sexta; feriado na segunda ou terça não atrasa); não vem nos dados. "
         "Fechamentos extraordinários do governo não estão no calendário.",
         "Release date estimated from the calendar (federal holiday on the week's Wednesday, Thursday or Friday → next "
         "business day after Friday; a Monday or Tuesday holiday does not delay it); it is not in the data. "
         "Extraordinary government closures are not in the calendar."),
    _why("overlap", "Semanas consecutivas compartilham quase toda a janela: percentis são de uma série autocorrelacionada.",
         "Consecutive weeks share almost the whole window: percentiles come from an autocorrelated series."),
]


# ------------------------------------------------------------------ screen

def _series_of(data: dict | None, code: str) -> dict | None:
    return ((data or {}).get("codes") or {}).get(code)


def _stats_for(entry: dict | None, stem: str, p: dict) -> dict:
    if not entry:
        return class_stats([], [], [], p["years"], p["basis"], p["lo"], p["hi"])
    return class_stats(entry["d"], entry["net"][stem], entry["oi"], p["years"], p["basis"], p["lo"], p["hi"])


def _null_stats(reason: dict, years: int) -> dict:
    s = class_stats([], [], [], years)
    s["notes"] = [reason]
    return s


def build_rows(datasets: dict, errors: dict, p: dict) -> list[dict]:
    """One row per universe contract (pure, from compact datasets {rep: data})."""
    rows = []
    metric = "pctile" if p["rank"] == "pctile" else "index"
    for uid, code, kind, sector, pt, en, note in UNIVERSE:
        legacy = _series_of(datasets.get("L"), code)
        row = {"id": uid, "code": code, "kind": kind, "sector": sector, "sector_pt": SECTOR_NAME[sector][0],
               "sector_en": SECTOR_NAME[sector][1], "pt": pt, "en": en, "note": note and {"pt": note[0], "en": note[1]},
               "cftc_name": ((datasets.get("L") or {}).get("names") or {}).get(code),
               "report": None, "class_pt": None, "class_en": None}
        rep, stem, reason = resolve(p["cls"], kind)
        if reason:
            st = _null_stats(reason, p["years"])
        elif rep in errors:
            st = _null_stats(_why("report_error", f"relatório {REPORT_NAME[rep][0]} indisponível: {errors[rep]}",
                                  f"{REPORT_NAME[rep][1]} report unavailable: {errors[rep]}"), p["years"])
        else:
            row["report"] = rep
            row["class_pt"], row["class_en"] = CLASS_NAME[(rep, stem)]
            st = _stats_for(_series_of(datasets.get(rep), code), stem, p)
        st["extreme"] = flag(st[metric], p["lo"], p["hi"])
        entry = _series_of(datasets.get(rep), code) if rep else None
        row["spark"] = entry["net"][stem][-SPARK_WEEKS:] if entry else []
        row["spark_dates"] = entry["d"][-SPARK_WEEKS:] if entry else []
        row.update(st)
        # the three comparable groups side by side (percentile and flow), on the contract's own report
        cmp_ = {}
        for g in GROUPS:
            grep, gstem, greason = resolve(g, kind)
            if greason or grep in errors:
                cmp_[g] = None
                continue
            gs = _stats_for(_series_of(datasets.get(grep), code), gstem, p)
            cmp_[g] = {"net": gs["net"], "net_pct_oi": gs["net_pct_oi"], "chg_pct_oi": gs["chg_pct_oi"],
                       "pctile": gs["pctile"], "index": gs["index"], "extreme": flag(gs[metric], p["lo"], p["hi"])}
        row["compare"] = cmp_
        row["legacy_as_of"] = legacy["d"][-1] if legacy and legacy["d"] else None
        rows.append(row)
    latest = {rep: (d or {}).get("last") for rep, d in datasets.items()}
    for r in rows:
        last = latest.get(r["report"]) if r["report"] else None
        r["lagging"] = bool(r["as_of"] and last and r["as_of"] < last)
        if r["lagging"]:
            r["notes"].append(_why("lagging", f"sem relatório em {last}: último é {r['as_of']}",
                                   f"no report on {last}: latest is {r['as_of']}"))
            r["partial"] = True
    return rows


def rank_key(row: dict, metric: str):
    v = row.get(metric)
    return (v is None, -(abs(v - 50)) if v is not None else 0, row["id"])


def screen(q, now: datetime | None = None) -> dict:
    p = _params(q)
    got, errors = _load_all(("L", "D", "T"), lambda rep: load(rep, UNIVERSE_CODES, SCREEN_YEARS, _universe_key(rep), now))
    datasets = {rep: g[0] for rep, g in got.items()}
    rows = build_rows(datasets, errors, p)
    metric = "pctile" if p["rank"] == "pctile" else "index"
    rows.sort(key=lambda r: rank_key(r, metric))
    latest = max((d.get("last") or "" for d in datasets.values()), default="") or None
    ingested = [g[1] for g in got.values() if g[1]]
    return {
        "params": p, "class": class_label(p["cls"]), "mapping": mapping(), "rows": rows,
        "summary": {"high": sum(1 for r in rows if r["extreme"] == "high"), "low": sum(1 for r in rows if r["extreme"] == "low"),
                    "with_data": sum(1 for r in rows if r["net"] is not None), "count": len(rows)},
        "report": freshness(latest, now),
        "datasets": {rep: {"name_pt": REPORT_NAME[rep][0], "name_en": REPORT_NAME[rep][1], "dataset": cftc.DATASETS[rep],
                           "as_of": g[0].get("last"), "ingested_at": g[1], "stale": g[2],
                           "contracts": len(g[0].get("codes") or {})} for rep, g in got.items()},
        "errors": [{"report": rep, "error": e} for rep, e in errors.items()],
        "source": SOURCE, "url": URL, "ingested_at": min(ingested) if ingested else None,
        "stale": any(g[2] for g in got.values()), "method": _method(p), "assumptions": ASSUMPTIONS,
        "history_years": SCREEN_YEARS,
    }


# ------------------------------------------------------------------ one contract

def _kind_of(code: str, available: dict) -> str:
    if code in BY_CODE:
        return BY_CODE[code][2]
    return "com" if "D" in available else "fin"


def contract(code: str, q, now: datetime | None = None) -> dict:
    code = code.strip().upper()
    if not cftc._CODE.match(code):
        raise LookupError("CFTC: código de contrato inválido (ex.: 102741, 088691, 13874A) / CFTC: invalid contract code (e.g. 102741, 088691, 13874A)")
    p = _params(q)
    known = BY_CODE.get(code)
    reps = ("L", "D", "T") if not known else ("L", "D") if known[2] == "com" else ("L", "T")
    got, errors = _load_all(reps, lambda rep: load(rep, (code,), DETAIL_YEARS, _contract_key(rep, code), now))
    series = {rep: _series_of(g[0], code) for rep, g in got.items()}
    available = {rep: s for rep, s in series.items() if s and s["d"]}
    if not available:
        if errors:
            raise SourceError(SOURCE, "; ".join(f"{REPORT_NAME[r][0]}: {e}" for r, e in errors.items()))
        raise LookupError(f"CFTC: contrato {code} sem relatórios nos últimos {DETAIL_YEARS} anos / CFTC: contract {code} has no reports in the last {DETAIL_YEARS} years")
    kind = _kind_of(code, available)
    u = BY_CODE.get(code)
    reports = {}
    for rep, s in available.items():
        if rep == "D" and kind != "com" or rep == "T" and kind != "fin":
            continue
        classes = {}
        for stem in STEMS[rep]:
            xs = s["net"][stem] if p["basis"] == "net" else [pct_oi(n, o) for n, o in zip(s["net"][stem], s["oi"])]
            rp, ri, rpart = rolling(s["d"], xs, p["years"])
            st = class_stats(s["d"], s["net"][stem], s["oi"], p["years"], p["basis"], p["lo"], p["hi"])
            st["extreme"] = flag(st["pctile" if p["rank"] == "pctile" else "index"], p["lo"], p["hi"])
            classes[stem] = {"pt": CLASS_NAME[(rep, stem)][0], "en": CLASS_NAME[(rep, stem)][1], "net": s["net"][stem],
                             "net_pct_oi": [None if v is None else round(v, 3) for v in
                                            (pct_oi(n, o) for n, o in zip(s["net"][stem], s["oi"]))],
                             "rolling_pctile": rp, "rolling_index": ri, "rolling_partial": rpart, "stats": st}
        reports[rep] = {"name_pt": REPORT_NAME[rep][0], "name_en": REPORT_NAME[rep][1], "dates": s["d"], "oi": s["oi"],
                        "classes": classes, "as_of": s["d"][-1]}
    groups = {}
    for g in GROUPS:
        rep, stem, reason = resolve(g, kind)
        groups[g] = ({"report": rep, "stem": stem, "pt": GROUP_NAME[g][0], "en": GROUP_NAME[g][1]}
                     if not reason and rep in reports else {"report": None, "stem": None, "pt": GROUP_NAME[g][0],
                                                          "en": GROUP_NAME[g][1], "reason": reason or _why(
                                                              "report_missing", "relatório indisponível", "report unavailable")})
    sel_rep, sel_stem, sel_reason = resolve(p["cls"], kind)
    if sel_rep not in reports:
        if sel_reason is None:
            sel_reason = _why("report_missing", f"relatório {REPORT_NAME[sel_rep][0]} sem dados para este contrato",
                              f"no {REPORT_NAME[sel_rep][1]} report data for this contract")
        sel_rep, sel_stem = None, None
    latest_detail, detail_err = None, None
    try:
        latest_detail = cftc.report(code)
    except (SourceError, LookupError, ValueError) as e:  # the long/short/trader breakdown is optional context
        detail_err = str(e)
    last = max((r["as_of"] for r in reports.values()), default=None)
    ingested = [g[1] for g in got.values() if g[1]]
    errs = [{"report": rep, "error": e} for rep, e in errors.items()]
    if detail_err:
        errs.append({"report": "latest", "error": detail_err})
    return {
        "code": code, "id": u[0] if u else None, "pt": u[4] if u else None, "en": u[5] if u else None,
        "kind": kind, "sector": u[3] if u else None, "note": {"pt": u[6][0], "en": u[6][1]} if u and u[6] else None,
        "cftc_name": (got["L"][0].get("names") or {}).get(code) if "L" in got else None,
        "params": p, "class": class_label(p["cls"]), "selected": {"report": sel_rep, "stem": sel_stem,
                                                                  "reason": sel_reason},
        "groups": groups, "mapping": mapping(), "reports": reports, "latest": latest_detail,
        "report": freshness(last, now), "errors": errs, "source": SOURCE, "url": URL,
        "ingested_at": min(ingested) if ingested else None, "stale": any(g[2] for g in got.values()),
        "method": _method(p), "assumptions": ASSUMPTIONS, "history_years": DETAIL_YEARS,
    }


# ------------------------------------------------------------------ COTR: every contract of the legacy report

# COTR (cot list + detail) reads only the legacy futures-only report, for every contract the CFTC published in its
# latest week (not the curated UNIVERSE): speculators = non-commercial, commercials = commercial, retail =
# non-reportable. Net = long − short (spreads excluded); the weekly change is the CFTC's own change_in_* field (so it
# exists even when the previous week is not in the data); change % = 100 × Δnet ÷ |net − Δnet| (null when the previous
# net is 0); long share = long ÷ (long + short). Categories come from the CFTC's commodity group/subgroup.
COT_CLASSES = (("spec", "noncomm", "Especuladores", "Speculators"), ("comm", "comm", "Comerciais", "Commercials"),
               ("retail", "nonrept", "Varejo (não reportáveis)", "Retail (non-reportable)"))
COT_CATS = {"FX": ("Moedas", "Currencies"), "ENERGY": ("Energia", "Energy"), "METALS": ("Metais", "Metals"),
            "RATES": ("Juros", "Rates"), "AGS": ("Agrícolas", "Agriculture"), "OTHER": ("Outros", "Other")}
_COT_SUB = {"CURRENCY": "FX", "CURRENCY(NON-MAJOR)": "FX", "PETROLEUM AND PRODUCTS": "ENERGY",
            "NATURAL GAS AND PRODUCTS": "ENERGY", "ELECTRICITY AND SOURCES": "ENERGY", "PRECIOUS METALS": "METALS",
            "BASE METALS": "METALS", "INTEREST RATES - U.S. TREASURY": "RATES",
            "INTEREST RATES - NON U.S. TREASURY": "RATES", "INTEREST RATE SWAPS": "RATES"}
# well-known contracts: short label, name pt, name en (anything else shows the CFTC's contract name and its code)
COT_LABELS = {
    "232741": ("AUD/USD", "Dólar australiano", "Australian Dollar"),
    "102741": ("BRL/USD", "Real brasileiro", "Brazilian Real"),
    "133741": ("BTC/USD", "Bitcoin futuros CME", "Bitcoin CME Futures"),
    "090741": ("CAD/USD", "Dólar canadense", "Canadian Dollar"),
    "092741": ("CHF/USD", "Franco suíço", "Swiss Franc"),
    "099741": ("EUR/USD", "Euro", "Euro FX"),
    "096742": ("GBP/USD", "Libra esterlina", "British Pound"),
    "097741": ("JPY/USD", "Iene", "Japanese Yen"),
    "095741": ("MXN/USD", "Peso mexicano", "Mexican Peso"),
    "112741": ("NZD/USD", "Dólar neozelandês", "New Zealand Dollar"),
    "122741": ("ZAR/USD", "Rand sul-africano", "South African Rand"),
    "098662": ("DXY", "Índice do dólar", "US Dollar Index"),
    "067651": ("WTI", "Petróleo WTI (NYMEX)", "WTI Crude (NYMEX)"),
    "06765T": ("BRENT", "Brent last day (NYMEX)", "Brent Last Day (NYMEX)"),
    "03565B": ("NATGAS", "Gás natural Henry Hub", "Natural Gas Henry Hub"),
    "111659": ("RBOB", "Gasolina RBOB", "RBOB Gasoline"),
    "022651": ("ULSD", "Diesel NY Harbor ULSD", "NY Harbor ULSD"),
    "088691": ("GOLD", "Ouro", "Gold"),
    "084691": ("SILVER", "Prata", "Silver"),
    "085692": ("COPPER", "Cobre", "Copper"),
    "076651": ("PLATINUM", "Platina", "Platinum"),
    "075651": ("PALLADIUM", "Paládio", "Palladium"),
    "042601": ("UST 2Y", "Treasury 2 anos", "2-Year T-Note"),
    "044601": ("UST 5Y", "Treasury 5 anos", "5-Year T-Note"),
    "043602": ("UST 10Y", "Treasury 10 anos", "10-Year T-Note"),
    "020601": ("UST BOND", "Treasury bond", "Treasury Bond"),
    "134741": ("SOFR 3M", "SOFR 3 meses", "3-Month SOFR"),
    "045601": ("FED FUNDS", "Fed funds 30 dias", "30-Day Fed Funds"),
    "13874A": ("ES", "E-mini S&P 500", "E-mini S&P 500"),
    "13874+": ("S&P 500", "S&P 500 consolidado", "S&P 500 Consolidated"),
    "20974+": ("NASDAQ-100", "Nasdaq-100 consolidado", "Nasdaq-100 Consolidated"),
    "209742": ("NQ", "E-mini Nasdaq-100", "E-mini Nasdaq-100"),
    "239742": ("RTY", "E-mini Russell 2000", "E-mini Russell 2000"),
    "1170E1": ("VIX", "VIX futuros (CFE)", "VIX Futures (CFE)"),
    "002602": ("CORN", "Milho", "Corn"),
    "005602": ("SOYBEANS", "Soja", "Soybeans"),
    "007601": ("SOY OIL", "Óleo de soja", "Soybean Oil"),
    "026603": ("SOY MEAL", "Farelo de soja", "Soybean Meal"),
    "001602": ("WHEAT SRW", "Trigo SRW", "Wheat SRW"),
    "001612": ("WHEAT HRW", "Trigo HRW", "Wheat HRW"),
    "080732": ("SUGAR", "Açúcar nº 11", "Sugar No. 11"),
    "083731": ("COFFEE", "Café C", "Coffee C"),
    "073732": ("COCOA", "Cacau", "Cocoa"),
    "033661": ("COTTON", "Algodão nº 2", "Cotton No. 2"),
    "057642": ("LIVE CATTLE", "Boi gordo", "Live Cattle"),
    "061641": ("FEEDER CATTLE", "Bezerro (feeder)", "Feeder Cattle"),
    "054642": ("LEAN HOGS", "Suíno magro", "Lean Hogs"),
}
COT_CODE = re.compile(r"^[A-Z0-9+]{3,8}$")  # the CFTC's consolidated rows (13874+) carry a '+'
_COT_COLS = ["cftc_contract_market_code", "market_and_exchange_names", "contract_market_name", "commodity_group_name",
             "commodity_subgroup_name", "contract_units", "open_interest_all", "change_in_open_interest_all",
             "noncomm_positions_long_all", "noncomm_positions_short_all", "noncomm_postions_spread_all",
             "comm_positions_long_all", "comm_positions_short_all", "nonrept_positions_long_all",
             "nonrept_positions_short_all", "change_in_noncomm_long_all", "change_in_noncomm_short_all",
             "change_in_noncomm_spead_all", "change_in_comm_long_all", "change_in_comm_short_all",
             "change_in_nonrept_long_all", "change_in_nonrept_short_all"]
COT_HISTORY_WEEKS = 52


def cot_category(group: str | None, subgroup: str | None) -> str:
    sub = (subgroup or "").strip().upper()
    if sub in _COT_SUB:
        return _COT_SUB[sub]
    if sub.startswith("INTEREST RATE"):
        return "RATES"
    if (group or "").strip().upper() == "AGRICULTURE":
        return "AGS"
    return "OTHER"


def _cot_names(row: dict) -> tuple[str, str | None, str | None, str]:
    """(label, name pt, name en, exchange) of one legacy row; unknown contracts have no friendly name."""
    code = str(row.get("cftc_contract_market_code") or "").strip().upper()
    full = str(row.get("market_and_exchange_names") or "").strip()
    market, _, exchange = full.partition(" - ")
    short = str(row.get("contract_market_name") or "").strip() or market.strip() or code
    if code in COT_LABELS:
        lab, pt, en = COT_LABELS[code]
        return lab, pt, en, exchange.strip()
    return short, None, None, exchange.strip()


def _chg_pct(level, chg):
    """100 × chg ÷ |level − chg| (the change relative to last week's level); null when last week's level is 0."""
    if level is None or chg is None:
        return None
    prev = level - chg
    return round(100 * chg / abs(prev), 2) if prev else None


def cot_class(row: dict, stem: str) -> dict:
    """Long, short, spread, net, weekly change (CFTC field) and long share of one legacy class."""
    lf, sf, spf = cftc.POS[("L", stem)]
    num = cftc._num
    lg, sh = num(row.get(lf)), num(row.get(sf))
    net = lg - sh if lg is not None and sh is not None else None
    cl = num(row.get(f"change_in_{stem}_long_all"))
    cs = num(row.get(f"change_in_{stem}_short_all"))
    chg = cl - cs if cl is not None and cs is not None else None
    tot = lg + sh if lg is not None and sh is not None else None
    return {"long": _int(lg), "short": _int(sh), "spread": _int(num(row.get(spf))) if spf else None,
            "net": _int(net), "chg": _int(chg), "chg_pct": _chg_pct(net, chg),
            "long_share": round(100 * lg / tot, 2) if tot else None}


def cot_item(row: dict) -> dict | None:
    code = str(row.get("cftc_contract_market_code") or "").strip().upper()
    if not COT_CODE.match(code):
        return None
    lab, pt, en, exchange = _cot_names(row)
    cat = cot_category(row.get("commodity_group_name"), row.get("commodity_subgroup_name"))
    oi = cftc._num(row.get("open_interest_all"))
    out = {"code": code, "label": lab, "pt": pt, "en": en, "known": code in COT_LABELS, "exchange": exchange,
           "cftc_name": str(row.get("market_and_exchange_names") or "").strip(), "cat": cat, "oi": _int(oi)}
    for key, stem, _, _ in COT_CLASSES:
        c = cot_class(row, stem)
        out[key], out[f"{key}_chg"] = c["net"], c["chg"]
    return out


def _cot_cached(key: str, fetch, now: datetime | None = None) -> tuple[dict, str, bool]:
    """cached() with the release-calendar refresh of load(): kept up to MAX_TTL, retried hourly once a report is due."""
    now = now or datetime.now(timezone.utc)
    data, ingested, stale = cached(key, MAX_TTL, fetch)
    due = due_as_of(now)
    last = data.get("last")
    if not stale and _behind(last, due):
        late = last and (due - date.fromisoformat(last)).days > 35
        data, ingested, stale = cached(key, LONG_LATE_TTL if late else RETRY_TTL, fetch)
    return data, ingested, stale


def _cot_fetch_list() -> dict:
    top = _query("L", **{"$select": f"max({DATE}) as last"})
    last = str((top[0] if top else {}).get("last") or "")[:10]
    if len(last) != 10:
        raise SourceError(SOURCE, "relatório legado sem data / legacy report without a date")
    rows: list[dict] = []
    while True:
        page = _query("L", **{"$select": ",".join(_COT_COLS), "$where": f"{DATE} = '{last}T00:00:00.000'",
                              "$order": "cftc_contract_market_code ASC", "$limit": PAGE, "$offset": len(rows)})
        rows += page
        if len(page) < PAGE:
            break
    return {"last": last, "rows": rows}


def cot_list(now: datetime | None = None) -> dict:
    """Every contract of the latest legacy report: label, category, open interest and the three classes' nets."""
    data, ingested, stale = _cot_cached(f"cftc:cot:v{CACHE_VERSION}:list", _cot_fetch_list, now)
    items = [it for it in (cot_item(r) for r in data.get("rows") or []) if it]
    items.sort(key=lambda it: (not it["known"], -(it["oi"] or 0), it["code"]))
    counts = {c: sum(1 for it in items if it["cat"] == c) for c in COT_CATS}
    return {"as_of": data.get("last"), "report": freshness(data.get("last"), now), "items": items,
            "categories": [{"key": k, "pt": v[0], "en": v[1], "count": counts[k]} for k, v in COT_CATS.items()],
            "classes": [{"key": k, "pt": pt, "en": en} for k, _, pt, en in COT_CLASSES],
            "source": SOURCE, "url": URL, "ingested_at": ingested, "stale": stale}


def _cot_fetch_contract(code: str) -> dict:
    start = (date.today() - timedelta(days=7 * (COT_HISTORY_WEEKS + 3))).isoformat()
    rows = _query("L", **{"$select": ",".join([DATE, *_COT_COLS]),
                          "$where": f"cftc_contract_market_code='{code}' AND {DATE} >= '{start}'",
                          "$order": f"{DATE} ASC", "$limit": 500})
    last = max((str(r.get(DATE) or "")[:10] for r in rows), default=None)
    return {"last": last, "rows": rows}


def cot_contract(code: str, now: datetime | None = None) -> dict:
    """One contract: the latest week's three classes (long, short, spread, net, weekly change, long share), open
    interest and its change, and 52 weeks of each class's net."""
    code = code.strip().upper().replace("_", "+")  # the UI writes '+' as '_' in the path
    if not COT_CODE.match(code):
        raise LookupError("COTR: código de contrato inválido (ex.: 232741, 088691, 13874+) / COTR: invalid contract code (e.g. 232741, 088691, 13874+)")
    data, ingested, stale = _cot_cached(f"cftc:cot:v{CACHE_VERSION}:c:{code}", lambda: _cot_fetch_contract(code), now)
    by: dict[str, dict] = {}
    for r in data.get("rows") or []:
        d = str(r.get(DATE) or "")[:10]
        if len(d) == 10:
            by[d] = r
    if not by:
        raise LookupError(f"COTR: contrato {code} sem relatórios no último ano / COTR: contract {code} has no reports in the last year")
    dates = sorted(by)[-COT_HISTORY_WEEKS:]
    row = by[dates[-1]]
    item = cot_item(row) or {}
    oi = cftc._num(row.get("open_interest_all"))
    chg_oi = cftc._num(row.get("change_in_open_interest_all"))
    classes = [{"key": key, "pt": pt, "en": en, **cot_class(row, stem)} for key, stem, pt, en in COT_CLASSES]
    history: dict = {"dates": dates}
    for key, stem, _, _ in COT_CLASSES:
        history[key] = [cot_class(by[d], stem)["net"] for d in dates]
    history["oi"] = [_int(cftc._num(by[d].get("open_interest_all"))) for d in dates]
    cat = item.get("cat", "OTHER")
    return {"code": code, "label": item.get("label"), "pt": item.get("pt"), "en": item.get("en"),
            "known": item.get("known"), "exchange": item.get("exchange"), "cftc_name": item.get("cftc_name"),
            "units": row.get("contract_units"), "cat": cat, "cat_pt": COT_CATS[cat][0], "cat_en": COT_CATS[cat][1],
            "as_of": dates[-1], "report": freshness(dates[-1], now), "oi": _int(oi), "oi_chg": _int(chg_oi),
            "oi_chg_pct": _chg_pct(oi, chg_oi), "classes": classes, "history": history,
            "source": SOURCE, "url": URL, "ingested_at": ingested, "stale": stale}


def h_cot_list(q):
    return cot_list()


def h_cot_contract(q, code):
    return cot_contract(code)


# ------------------------------------------------------------------ routes

def h_screen(q):
    return screen(q)


def h_contract(q, code):
    key = code.strip().upper()
    if key in BY_ID:
        key = BY_ID[key][1]
    return contract(key, q)


ROUTES_GET = [
    (r"^/api/cftc/screen$", h_screen),
    (r"^/api/cftc/contract/([A-Za-z0-9]{2,8})$", h_contract),
    (r"^/api/cftc/cot$", h_cot_list),
    (r"^/api/cftc/cot/([A-Za-z0-9_]{3,8})$", h_cot_contract),
]
