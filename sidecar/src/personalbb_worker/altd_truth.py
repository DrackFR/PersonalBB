"""ALTD reported truth (WP2): fiscal calendars, reported KPIs and point-in-time consensus (docs/altd.md section 4).

Fiscal periods, US. Quarter boundaries come from the company's own SEC XBRL facts (edgar.companyfacts, cached a
day): the start and end of every quarterly revenue fact (QUARTER_DAYS: 12- to 17-week quarters, so the 16-week
quarters of Costco's Q4 or Kroger's Q1 too), keyed by (start, end), never by the fy / fp tags (those describe the
filing: a comparative repeats an older period under the newer filing's tags). Fourth quarters have no 10-Q: Q4 =
fiscal year - nine months with the same start (derived_q4). When two annual facts share one end (Wingstop tagged
FY2023 both 2022-12-27..2023-12-30 and 2023-01-01..2023-12-30) the start that follows the previous year end wins,
else the one shared by a nine-month fact. Fiscal-year names follow the company's latest 10-K
(edgar.fiscal_index: Walmart's year to January 2027 is FY2027); quarters are numbered by their position in the year.
Release dates come from the item 2.02 8-Ks (kpi8k.releases: the submissions JSON with its older pages, the SEC
acceptance time in New York, bmo / dmh / amc), matched to a quarter by ernnote.match_release (the earliest release
after the quarter end, on or before its 10-Q / 10-K); without one the 10-Q / 10-K filing date stands in. Quarters
after the last filed one are projected with project_ends from `rule` (entity JSON) or from the rule inferred from the
last four years of filed quarter ends and every filed fiscal-year end since the calendar last changed (four recent
year ends often fit several anchor days); "open" is the quarter containing today (UTC), "next" the one after.

Brazil: calendar quarters from the CVM ITR / DFP facts (earnmatrix), release dates from events.b3_releases.

Fiscal rules (infer_fiscal_rule / project_ends):
  calendar         quarters end Mar 31, Jun 30, Sep 30, Dec 31 (NFLX, CMG, MCD)
  month_end        other calendar-month quarters, e.g. WMT [4, 7, 10, 1] (fiscal year to January 31)
  last_weekday     52/53-week year ending on the last `weekday` of the year-end month (WING: last Saturday of
                   December), quarters of `weeks` [13, 13, 13, 13] counted from the previous year end, so the 53rd week
                   falls in Q4 (WING's Q1 2023 ended on April 1, 13 weeks after December 31, 2022)
  nearest_weekday  52/53-week year ending on the `weekday` nearest to `anchor_day` of the year-end month (SBUX: the
                   Sunday closest to September 30), quarters as above
`months` lists the quarter-end months in fiscal order with the year-end month last (nominal for the weekday rules).
An unrecognised calendar gets {"type": "approx", "days": 91}.

Reported KPIs: revenue from XBRL (the first-filed value kept as first_value; Q4 derived) or CVM account 3.01; the 8-K
KPIs of sources/kpi8k in table altd_kpi with sentence, accession, document and extractor version. Releases are read on
demand, at most MAX_FETCH per call, newest first, once per accession and extractor version (kv altd:kpi8k:<SEC>), so a
second call makes no SEC request. Manual rows (source "manual") win over the extracted value of the fiscal quarter
whose end is nearest (within MATCH_DAYS, like the consensus) and carry manual=True.

History-free calls (a model call without the user's permission, ai_exposure.history_free): the read marks, table
altd_kpi and the manual rows follow what the user opened and typed, so such a call neither reads nor writes them. It
reads the newest MAX_FETCH releases itself (kept only in memory for MEMO_TTL), offers the KPIs of a ticker never
opened, and leaves the manual KPIs and consensus out.

Consensus: table altd_consensus keeps one snapshot per security, KPI, period, vendor and UTC day, taken by
capture_consensus (Yahoo earningsTrend revenue avg / low / high / analysts for 0q and +1q through yahoo + eeg;
TradingView revenues_fq_h estimates of the quarters not reported yet), never back-dated. TradingView's estimates of
reported quarters are kept once as origin "tv_history" (published after the fact, dated the day first seen); they
only fill quarters with no snapshot. Vendor periods are matched to the SEC fiscal quarters by position, never by the
vendor's labels: both vendors give month ends, up to a month away from a 52/53-week quarter's end, and quarters of
12/12/12/16 or 16/12/12/12 weeks (Costco, Domino's, CAVA) drift up to ~35 days from a 3-month grid. TradingView's last
reported quarter (fiscal_period_end_fq) is the fiscal end within VENDOR_DAYS of it and a row k quarters away the
fiscal end k quarters later (tv_map); Yahoo's 0q / +1q endDate goes to the quarter ending in that month or within
VENDOR_DAYS of it, kept while it is not reported yet, one row per quarter. consensus() uses one vendor per series (the
one covering most periods), the last snapshot taken strictly before the report date, and manual entries first. The
capture universe includes the user's own mappings: for a ticker outside the curated file Yahoo is asked directly,
without its public caches (kv yf:qs: and EEG's eeg:snap:, which the assistant lists without the personal opt-in); the
altd_consensus row is the record. Every write (altd_kpi, altd_consensus and the 8-K read marks in kv) is one
transaction (_tx), rolled back when a statement fails.
"""

import contextlib
import json
import math
import random
import re
import sqlite3
import threading
import time
import zlib
from collections import Counter
from datetime import date, datetime, timedelta, timezone

from . import config, store
from .net import SourceError, now_iso

MATCH_DAYS = 10          # stored / typed period end -> SEC fiscal end
VENDOR_DAYS = 31         # a vendor's month-end label -> the fiscal end in that month or within a month of it
DRIFT_DAYS = 45          # TradingView row k quarters from the anchor -> fiscal end nearest anchor end + k x 91.3 days
MAX_FETCH = 12          # 8-K exhibits read per reported() call (an index page and the exhibit each)
MEMO_TTL = 900.0         # seconds a company's calendar (and a history-free call's 8-K reading) is reused in memory
QUARTER_DAYS = (80, 125)  # end - start of a fiscal quarter: 12 weeks (83) to 17 (118); six months are 167 and up
YEARS_MAX = 15
INFER_QUARTERS = 16      # the fiscal rule is inferred from the last four years of quarter ends
KV_8K = "altd:kpi8k:"    # + SEC -> {"v": 1, "acc": {accession: {"ext", "at", "end", "n", "doc", "note"}}}
VENDORS = ("tradingview", "yahoo")  # tie-break order when both cover as many periods
UNITS = ("usd", "brl", "pct", "count")
RULE_TYPES = ("calendar", "month_end", "last_weekday", "nearest_weekday", "approx")
WEEKDAY_RULES = ("last_weekday", "nearest_weekday")
SOURCE_XBRL = "SEC EDGAR XBRL"
SOURCE_CVM = "CVM DFP/ITR"

REVENUE_CONCEPTS = ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
                    "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet", "SalesRevenueGoodsNet")
BOUNDARY_CONCEPTS = ("NetIncomeLoss", "OperatingIncomeLoss")  # quarter boundaries when no revenue is tagged
QUARTER_FORMS = ("10-Q", "10-Q/A", "10-K", "10-K/A")
ANNUAL_FORMS = ("10-K", "10-K/A")

# id -> ([pt, en], kind, unit; None = the security's currency)
KPI_DEFS = {
    "revenue": (["Receita", "Revenue"], "level", None),
    "sws_growth": (["Vendas do sistema (cresc. a/a)", "System-wide sales growth"], "growth", "pct"),
    "sss_dom": (["Vendas mesmas lojas, doméstico", "Domestic same store sales"], "growth", "pct"),
    "sss_intl": (["Vendas mesmas lojas, internacional", "International same store sales"], "growth", "pct"),
    "comps_global": (["Vendas comparáveis, global", "Global comparable sales"], "growth", "pct"),
    "comps_us": (["Vendas comparáveis, EUA", "U.S. comparable sales"], "growth", "pct"),
    "comps_na": (["Vendas comparáveis, América do Norte", "North America comparable sales"], "growth", "pct"),
    "comps_china": (["Vendas comparáveis, China", "China comparable sales"], "growth", "pct"),
    "comps_intl": (["Vendas comparáveis, internacional", "International comparable sales"], "growth", "pct"),
    "comps_iom": (["Vendas comparáveis, mercados operados internacionais",
                   "International Operated Markets comparable sales"], "growth", "pct"),
    "comps_idl": (["Vendas comparáveis, mercados licenciados internacionais",
                   "International Developmental Licensed Markets comparable sales"], "growth", "pct"),
    "comps_us_exfuel": (["Vendas comparáveis Walmart EUA (sem combustível)", "Walmart U.S. comp sales (ex. fuel)"],
                        "growth", "pct"),
    "comps": (["Vendas comparáveis", "Comparable sales"], "growth", "pct"),
    "units": (["Lojas no fim do período", "Store count (period end)"], "stock", "count"),
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS altd_kpi (
    sec TEXT NOT NULL, kpi TEXT NOT NULL, period_end TEXT NOT NULL, value REAL, unit TEXT, source TEXT NOT NULL,
    accession TEXT, doc_url TEXT, sentence TEXT, extractor TEXT, first_seen TEXT, updated_at TEXT,
    PRIMARY KEY (sec, kpi, period_end, source)
);
CREATE TABLE IF NOT EXISTS altd_consensus (
    sec TEXT NOT NULL, kpi TEXT NOT NULL, period_end TEXT NOT NULL, source TEXT NOT NULL, as_of TEXT NOT NULL,
    value REAL, n INTEGER, low REAL, high REAL, origin TEXT NOT NULL,
    PRIMARY KEY (sec, kpi, period_end, source, as_of)
);
"""

_tls = threading.local()
_write = threading.Lock()
_memo: dict[tuple, tuple[float, dict]] = {}
_memo_8k: dict[tuple, tuple[float, dict]] = {}  # (sec, accession, extractor) -> a history-free call's reading
_memo_lock = threading.Lock()
_sec_locks: dict[str, threading.Lock] = {}


def _db():
    conn = store.db()
    if getattr(_tls, "conn", None) is not conn:
        conn.executescript(SCHEMA)
        _tls.conn = conn
    return conn


@contextlib.contextmanager
def _tx(conn):
    """The module's write lock and one transaction on this thread's connection: ends any transaction left open on
    entry (as store._transaction does, so a failed write elsewhere cannot keep a stale snapshot), commits at the end,
    and rolls back when a statement fails ("database is locked" behind a long VACUUM, a bad value). Left open, it
    would keep every other writer waiting, and this thread's pooled connection (one per request thread) would go on
    reading a frozen snapshot and fail every later write. Every write in this module (altd_kpi, altd_consensus and
    the 8-K read marks in kv) goes through it."""
    with _write:
        try:
            if conn.in_transaction:
                conn.commit()
            yield
            conn.commit()
        except BaseException:
            conn.rollback()
            raise


def _today() -> date:  # patched in tests
    return datetime.now(timezone.utc).date()


def _history_free() -> bool:
    """Inside a model call without the user's permission (ai_exposure.history_free): the 8-K read marks, table
    altd_kpi and the manual rows follow what the user opened and typed, so they are neither read nor written."""
    from . import ai_exposure  # lazy: large module
    return ai_exposure.history_free()


def reset_cache() -> None:
    """Forget the in-memory calendars and history-free 8-K readings (tests; a changed entity rule)."""
    with _memo_lock:
        _memo.clear()
        _memo_8k.clear()


# ------------------------------------------------------------------ small helpers

def _d(s) -> date:
    return s if isinstance(s, date) else date.fromisoformat(str(s)[:10])


def _iso(d: date) -> str:
    return d.isoformat()


def _note(pt: str, en: str) -> dict:
    return {"pt": pt, "en": en}


def _num(v) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v) if math.isfinite(v) else None


def _month_end(y: int, m: int) -> date:
    y += (m - 1) // 12
    m = (m - 1) % 12 + 1
    return (date(y + 1, 1, 1) if m == 12 else date(y, m + 1, 1)) - timedelta(days=1)


def _is_month_end(d: date) -> bool:
    return (d + timedelta(days=1)).day == 1


def _months_to(m: int) -> list[int]:
    """Quarter-end months in fiscal order, ending with the year-end month m: 12 -> [3, 6, 9, 12]."""
    return [(m + 3 * k - 1) % 12 + 1 for k in (1, 2, 3, 4)]


def _last_weekday(y: int, m: int, w: int) -> date:
    e = _month_end(y, m)
    return e - timedelta(days=(e.weekday() - w) % 7)


def _nearest_weekday(y: int, m: int, day: int, w: int) -> date:
    a = date(y, m, min(day, _month_end(y, m).day))
    delta = (w - a.weekday()) % 7
    return a + timedelta(days=delta) if delta <= 3 else a - timedelta(days=7 - delta)


def _nearest_date(d: date, ends: list[date], within: int = MATCH_DAYS) -> date | None:
    best = None
    for e in ends:
        gap = abs((e - d).days)
        if gap <= within and (best is None or gap < best[0]):
            best = (gap, e)
    return best[1] if best else None


def fiscal_label(fy: int, fq: int) -> str:
    """"2026 Q3"."""
    if int(fq) not in (1, 2, 3, 4):
        raise ValueError(f"trimestre fiscal inválido: {fq} / invalid fiscal quarter: {fq}")
    return f"{int(fy)} Q{int(fq)}"


_SEC = re.compile(r"[A-Z0-9][A-Z0-9.\-]{0,23}")


def _norm(sec) -> str:
    s = str(sec or "").strip().upper()
    if not _SEC.fullmatch(s):
        raise ValueError(f"código de ativo inválido: {sec!r} / invalid security id: {sec!r}")
    return s


def _market(sec: str) -> tuple[str, str]:
    """("US", "WING") for WING.US, ("BR", "PETR4") for a B3 share; LookupError for anything else (fixtures mode
    accepts any id)."""
    if sec.endswith(".US") and len(sec) > 3:
        return "US", sec[:-3]
    base = sec[:-3] if sec.endswith(".SA") else sec
    if re.fullmatch(r"[A-Z0-9]{4}\d{1,2}", base) or config.MODE == "fixtures":
        return "BR", base
    raise LookupError(f"{sec}: ALTD cobre ações dos EUA (.US) e da B3 / ALTD covers US (.US) and B3 shares")


def _years(years) -> int:
    try:
        y = int(years)
    except (TypeError, ValueError):
        raise ValueError(f"years inválido: {years!r} / invalid years: {years!r}") from None
    if not 1 <= y <= YEARS_MAX:
        raise ValueError(f"years deve estar entre 1 e {YEARS_MAX} / years must be between 1 and {YEARS_MAX}")
    return y


def _kpi(kpi, market: str, source: str | None = None) -> dict:
    k = str(kpi or "").strip().lower()
    if k not in KPI_DEFS:
        raise ValueError(f"KPI desconhecido: {kpi!r} / unknown KPI: {kpi!r} ({', '.join(KPI_DEFS)})")
    label, kind, unit = KPI_DEFS[k]
    if source is None:
        source = ("xbrl" if market == "US" else "cvm") if k == "revenue" else "8k"
    return {"id": k, "label": list(label), "kind": kind, "unit": unit or ("brl" if market == "BR" else "usd"),
            "source": source}


def _sec_lock(sec: str) -> threading.Lock:
    with _memo_lock:
        return _sec_locks.setdefault(sec, threading.Lock())


# ------------------------------------------------------------------ fiscal-calendar helpers (pure)

def fiscal_quarters(ends: list[str]) -> list[dict]:
    """Sorted quarter end dates -> [{"start", "end", "days"}] (days inclusive); start = previous end + 1 day, the
    first one 90 days before its end (13 weeks) with "approx_start": True."""
    out, prev = [], None
    for e in sorted({_iso(_d(x)) for x in ends}):
        end = _d(e)
        if prev is None:
            out.append({"start": _iso(end - timedelta(days=90)), "end": e, "days": 91, "approx_start": True})
        else:
            out.append({"start": _iso(prev + timedelta(days=1)), "end": e, "days": (end - prev).days})
        prev = end
    return out


def _fit_year_end(fys: list[date], w: int) -> dict | None:
    """The weekday rule every fiscal-year end in `fys` follows: last `w` of one month, else the `w` nearest to one
    anchor day (a month's last day when one fits, else the middle of the days that fit in the month holding most of
    the year ends)."""
    months = {d.month for d in fys}
    if len(months) == 1:
        m = next(iter(months))
        if all(d == _last_weekday(d.year, m, w) for d in fys):
            return {"type": "last_weekday", "weekday": w, "months": _months_to(m)}
    feasible = []
    for m in range(1, 13):
        for day in range(1, _month_end(2001, m).day + 1):
            if all(any(_nearest_weekday(y, m, day, w) == d for y in (d.year - 1, d.year, d.year + 1)) for d in fys):
                feasible.append((m, day))
    if not feasible:
        return None
    # "Nearest" calendars are anchored on a month's last day (Sunday nearest September 30, Saturday nearest January
    # 31): when that fits it wins, even over the month holding most of the year ends (Tuesday nearest December 31
    # ended 2023-01-03, 2024-01-02, 2024-12-31 and 2025-12-30, which January 2 fits too, a week off in 2026)
    m, day = next(((m, day) for m, day in feasible if day == _month_end(2001, m).day), (None, None))
    if m is None:
        per_month = Counter(d.month for d in fys)
        m = sorted({m for m, _ in feasible}, key=lambda m: (-per_month.get(m, 0), m))[0]
        days = sorted(day for mm, day in feasible if mm == m)
        day = days[len(days) // 2]
    return {"type": "nearest_weekday", "weekday": w, "months": _months_to(m), "anchor_day": day}


def _infer_weeks(ends: list[date], fys: list[date]) -> list[int]:
    """Weeks per quarter in the 52-week years ([13, 13, 13, 13]; Costco-like calendars [12, 12, 12, 16])."""
    seen = Counter()
    for p, f in zip(fys, fys[1:]):
        if (f - p).days != 364:
            continue
        inside = [d for d in ends if p < d <= f]
        if len(inside) != 4 or inside[-1] != f:
            continue
        lens = [(inside[0] - p).days] + [(inside[i] - inside[i - 1]).days for i in (1, 2, 3)]
        if all(x % 7 == 0 for x in lens):
            seen[tuple(x // 7 for x in lens)] += 1
    return list(seen.most_common(1)[0][0]) if seen else [13, 13, 13, 13]


def infer_fiscal_rule(ends: list[str], fy_ends: list[str] | None = None) -> dict:
    """The fiscal rule behind past quarter ends (see the module docstring). `fy_ends` (fiscal-year ends, from the
    annual facts) fixes which quarter closes the year; without it a 14-week quarter marks a 53-week year's Q4. Year
    ends before the first quarter end pin the anchor day down: the longest run of them back from the recent ones that
    one rule explains is used (a calendar changed years ago leaves the ones before the change out)."""
    ds = sorted({_d(e) for e in ends or []})
    if not ds:
        raise ValueError("sem datas de fim de trimestre / no quarter end dates")
    fys_given = sorted({_d(e) for e in fy_ends or []})
    if all(_is_month_end(d) for d in ds):
        res = {d.month % 3 for d in ds}
        if len(res) == 1:
            r = next(iter(res))
            if r == 0:
                return {"type": "calendar"}
            months = [m for m in range(1, 13) if m % 3 == r]
            fy_m = {d.month for d in fys_given}
            m = next(iter(fy_m)) if len(fy_m) == 1 and next(iter(fy_m)) in months else None
            return {"type": "month_end", "months": _months_to(m) if m else months}
        return {"type": "approx", "days": 91}
    wds = {d.weekday() for d in ds}
    if len(wds) == 1:
        w = next(iter(wds))
        cands = []
        recent = [d for d in fys_given if d >= ds[0]]
        if recent and all(d.weekday() == w for d in recent):
            first = len(fys_given) - len(recent)
            i = next((i for i in range(first) if _fit_year_end(fys_given[i:], w)), first)
            cands.append(fys_given[i:])
        else:
            long_q = [i for i in range(1, len(ds)) if 95 <= (ds[i] - ds[i - 1]).days <= 99]
            for p in ([long_q[-1]] if long_q else range(min(4, len(ds)))):
                cands.append([d for d in ds if round((d - ds[p]).days / 91.3125) % 4 == 0])
        best = None
        for fys in cands:
            rule = _fit_year_end(fys, w)
            if rule is None:
                continue
            rank = (rule["type"] == "last_weekday", rule["months"][-1] == 12)
            if best is None or rank > best[0]:
                best = (rank, rule, fys)
        if best:
            rule, fys = best[1], best[2]
            rule["weeks"] = _infer_weeks(ds, fys)
            return rule
    return {"type": "approx", "days": 91}


def _int_in(x, lo: int, hi: int) -> bool:
    """An integer from lo to hi: never a bool, a float (30.0) nor text ("13"), which a mapping typed by the user can
    hold and the date arithmetic of project_ends cannot take."""
    return isinstance(x, int) and not isinstance(x, bool) and lo <= x <= hi


def _check_rule(rule) -> dict:
    if not isinstance(rule, dict) or rule.get("type") not in RULE_TYPES:
        raise ValueError(f"regra fiscal inválida: {rule!r} / invalid fiscal rule: {rule!r}")
    t = rule["type"]
    months = rule.get("months")
    if t in ("month_end",) + WEEKDAY_RULES:
        # four distinct months 3 apart in fiscal order, each the one 3 months after the previous: [3, 6, 9, 12],
        # [4, 7, 10, 1] (never [3, 3, 3, 3], whose quarters would end a year apart)
        if (not isinstance(months, list) or len(months) != 4 or not all(_int_in(m, 1, 12) for m in months)
                or any(b != (a + 2) % 12 + 1 for a, b in zip(months, months[1:]))):
            raise ValueError("regra fiscal: months = 4 meses distintos a cada 3, na ordem fiscal (ex.: [3, 6, 9, 12], "
                             "[4, 7, 10, 1]) / fiscal rule: months = 4 distinct months 3 apart, in fiscal order "
                             "(e.g. [3, 6, 9, 12], [4, 7, 10, 1])")
    if t in WEEKDAY_RULES and not _int_in(rule.get("weekday"), 0, 6):
        raise ValueError("regra fiscal: weekday 0-6 (seg=0) / fiscal rule: weekday 0-6 (Mon=0)")
    if t == "nearest_weekday" and not _int_in(rule.get("anchor_day"), 1, 31):
        raise ValueError("regra fiscal: anchor_day 1-31 / fiscal rule: anchor_day 1-31")
    weeks = rule.get("weeks")
    if weeks is not None and (not isinstance(weeks, list) or len(weeks) != 4
                              or not all(_int_in(x, 1, 52) for x in weeks) or sum(weeks) != 52):
        raise ValueError("regra fiscal: weeks = 4 inteiros somando 52 / fiscal rule: weeks = 4 integers adding to 52")
    if t == "approx" and rule.get("days") is not None and not _int_in(rule["days"], *QUARTER_DAYS):
        lo, hi = QUARTER_DAYS
        raise ValueError(f"regra fiscal: days {lo}-{hi} (um trimestre) / fiscal rule: days {lo}-{hi} (one quarter)")
    return rule


def _fy_end(rule: dict, y: int) -> date:
    m = rule["months"][-1]
    if rule["type"] == "last_weekday":
        return _last_weekday(y, m, rule["weekday"])
    return _nearest_weekday(y, m, rule["anchor_day"], rule["weekday"])


def project_ends(last_end: str, rule: dict, n: int) -> list[str]:
    """The next n quarter ends after last_end under `rule`. Weekday rules: the fiscal-year end of each year, quarters
    of rule["weeks"] (default 13 each) from the previous year end, the last quarter running to the year end."""
    _check_rule(rule)
    last, n, out = _d(last_end), int(n), []
    if n <= 0:
        return out
    t = rule["type"]
    if t in ("calendar", "month_end"):
        months = {3, 6, 9, 12} if t == "calendar" else set(rule["months"])
        k = 0
        while len(out) < n:
            e = _month_end(last.year, last.month + k)
            if e > last and e.month in months:
                out.append(_iso(e))
            k += 1
    elif t in WEEKDAY_RULES:
        weeks = rule.get("weeks") or [13, 13, 13, 13]
        y = last.year - 1
        while len(out) < n:
            p, f = _fy_end(rule, y - 1), _fy_end(rule, y)
            q1 = p + timedelta(weeks=weeks[0])
            q2 = q1 + timedelta(weeks=weeks[1])
            q3 = q2 + timedelta(weeks=weeks[2])
            for e in (q1, q2, q3, f):
                if e > last + timedelta(days=6) and len(out) < n:
                    out.append(_iso(e))
            y += 1
    else:
        step = int(rule.get("days") or 91)
        out = [_iso(last + timedelta(days=step * k)) for k in range(1, n + 1)]
    return out


# ------------------------------------------------------------------ XBRL quarters (pure)

def _by_concept(gaap: dict, concepts) -> dict[str, dict[tuple, dict]]:
    """concept -> (start, end) -> {"first", "latest", "n", "annual"} over 10-K / 10-Q facts in USD."""
    out = {}
    for c in concepts:
        groups: dict[tuple, list] = {}
        for f in ((gaap.get(c) or {}).get("units") or {}).get("USD") or []:
            if f.get("form") not in QUARTER_FORMS or not f.get("start") or not f.get("end") or _num(f.get("val")) is None:
                continue
            groups.setdefault((f["start"], f["end"]), []).append(f)
        if groups:
            out[c] = {}
            for k, fs in groups.items():
                fs.sort(key=lambda f: (f.get("filed") or "", f.get("accn") or ""))
                out[c][k] = {"first": fs[0], "latest": fs[-1], "n": len(fs),
                             "annual": any(f.get("form") in ANNUAL_FORMS for f in fs)}
    return out


def xbrl_quarters(gaap: dict, concepts=REVENUE_CONCEPTS) -> dict:
    """Fiscal quarters and years of a company's us-gaap facts (companyfacts["facts"]["us-gaap"]):
    {"quarters": [{"start", "end", "value", "first_value", "first_filed", "filed", "accn", "first_accn", "concept",
    "derived_q4"}], "years": [{"start", "end", "value", "first_filed", "accn", "concept"}]}, oldest first. A period
    takes the first concept (priority order) that reports it; value = latest filing, first_value = first filing."""
    byc = _by_concept(gaap, concepts)
    merged: dict[tuple, dict] = {}
    for c in concepts:
        for k, v in (byc.get(c) or {}).items():
            merged.setdefault(k, {**v, "concept": c})

    def span(k):
        return (_d(k[1]) - _d(k[0])).days

    lo, hi = QUARTER_DAYS  # 16- and 17-week quarters too (Costco's Q4, Kroger's Q1), never a six-month fact
    q3 = {k: v for k, v in merged.items() if lo <= span(k) <= hi}
    nine = {k: v for k, v in merged.items() if 250 <= span(k) <= 285}
    years = {k: v for k, v in merged.items() if 350 <= span(k) <= 380 and v["annual"]}

    fy: list[tuple] = []
    for end in sorted({k[1] for k in years}):
        cands = sorted(k for k in years if k[1] == end)
        pick = None
        if fy:
            nxt = _iso(_d(fy[-1][1]) + timedelta(days=1))
            pick = next((k for k in cands if k[0] == nxt), None)
            cands = [k for k in cands if k[0] > fy[-1][1]] or cands
        if pick is None:
            pick = next((k for k in cands if any(n[0] == k[0] for n in nine)), None)
        if pick is None:
            pick = max(cands, key=lambda k: (years[k]["n"], k[0]))
        if fy and pick[0] <= fy[-1][1]:
            continue  # overlaps the previous year: a mis-tagged fact
        fy.append(pick)

    qs: dict[str, tuple] = {}
    for end in sorted({k[1] for k in q3}):
        cands = sorted(k for k in q3 if k[1] == end)
        prev = max(qs) if qs else None
        nxt = _iso(_d(prev) + timedelta(days=1)) if prev else None
        qs[end] = next((k for k in cands if k[0] == nxt), None) or max(cands, key=lambda k: (q3[k]["n"], k[0]))

    def row(k, v, derived=False, value=None, first=None, start=None):
        return {"start": start or k[0], "end": k[1],
                "value": v["latest"]["val"] if value is None else value,
                "first_value": v["first"]["val"] if first is None else first,
                "first_filed": v["first"].get("filed"), "filed": v["latest"].get("filed"),
                "accn": v["latest"].get("accn"), "first_accn": v["first"].get("accn"), "concept": v["concept"],
                "derived_q4": derived}

    out = {e: row(k, q3[k]) for e, k in qs.items()}
    for s, e in fy:
        if e in out:
            continue  # the fourth quarter was tagged directly
        a = merged[(s, e)]
        same = byc.get(a["concept"]) or {}
        nk = max((k for k in nine if k[0] == s and k[1] < e), key=lambda k: (k in same, k[1]), default=None)
        if nk is not None:
            b = same.get(nk) or merged[nk]
            av = same.get((s, e)) or a
            start = _iso(_d(nk[1]) + timedelta(days=1))
            value = av["latest"]["val"] - b["latest"]["val"]
            first = av["first"]["val"] - b["first"]["val"]
        else:  # three filed quarters of the year
            inside = sorted((out[x] for x in out if s <= out[x]["start"] and x < e), key=lambda q: q["end"])
            if len(inside) != 3 or inside[0]["start"] != s:
                continue
            start = _iso(_d(inside[-1]["end"]) + timedelta(days=1))
            value = a["latest"]["val"] - sum(q["value"] for q in inside)
            first = a["first"]["val"] - sum(q["first_value"] for q in inside)
        if not lo <= (_d(e) - _d(start)).days <= hi:
            continue
        out[e] = row((s, e), a, True, value, first, start)
    yrows = [{"start": s, "end": e, "value": merged[(s, e)]["latest"]["val"],
              "first_filed": merged[(s, e)]["first"].get("filed"), "accn": merged[(s, e)]["latest"].get("accn"),
              "concept": merged[(s, e)]["concept"]} for s, e in fy]
    return {"quarters": [out[e] for e in sorted(out)], "years": yrows}


# ------------------------------------------------------------------ calendar model

def _fy_guess(end: str) -> int:
    d = _d(end)
    return d.year - 1 if d.month == 1 and d.day <= 7 else d.year


def _label_us(quarters: list[dict], years: list[dict], idx: dict) -> list[dict]:
    """fy / fq of filed US quarters: the fiscal year (frame) containing the quarter, named after the latest 10-K's
    fiscal year (edgar.fiscal_index) and counted back by elapsed years; fq by position in the year."""
    frames = [{"start": _d(y["start"]), "end": _d(y["end"])} for y in years]
    if frames:
        ref_end = frames[-1]["end"]
        ref_fy = (idx.get(_iso(ref_end)) or (None,))[0] or _fy_guess(_iso(ref_end))
        for f in frames:
            f["fy"] = int(ref_fy) - round((ref_end - f["end"]).days / 365.25)
    out = []
    for q in quarters:
        e = _d(q["end"])
        frame = next((f for f in frames if f["start"] <= e <= f["end"]), None)
        if frame is None and frames and e > frames[-1]["end"]:  # the current year, not closed yet
            frame = {"start": frames[-1]["end"] + timedelta(days=1), "fy": frames[-1]["fy"] + 1}
        if frame is not None:
            fq = min(4, max(1, round(((e - frame["start"]).days + 1) / 91.3125)))
            out.append({**q, "fy": frame["fy"], "fq": fq})
            continue
        fy, fp = idx.get(q["end"]) or (None, None)
        fq = {"Q1": 1, "Q2": 2, "Q3": 3, "FY": 4, "Q4": 4}.get(fp or "")
        if fy and fq:
            out.append({**q, "fy": int(fy), "fq": fq})
    return out


def _finish(real: list[dict], rule: dict, rels: list[dict], market: str, today: date) -> list[dict]:
    """Filed quarters + the projected ones up to the quarter after the open one, with label, days, weeks53,
    release (report date and time) and reported."""
    from . import ernnote  # lazy: its release matcher (US: first 8-K after the end; B3: by period end)
    quarters = [dict(q, real=True) for q in sorted(real, key=lambda q: q["end"])]
    if quarters:
        last = quarters[-1]
        proj = project_ends(last["end"], rule, 12)
        prev, fy, fq = last["end"], last["fy"], last["fq"]
        for e in proj:
            fq, fy = (1, fy + 1) if fq == 4 else (fq + 1, fy)
            start = _iso(_d(prev) + timedelta(days=1))
            quarters.append({"start": start, "end": e, "fy": fy, "fq": fq, "real": False, "value": None,
                             "first_value": None, "first_filed": None, "accn": None, "first_accn": None,
                             "concept": None, "derived_q4": False})
            prev = e
            if _d(start) > today:
                break  # the quarter after the open one
    weeks = rule.get("weeks") or [13, 13, 13, 13]
    for q in quarters:
        days = (_d(q["end"]) - _d(q["start"])).days + 1
        q["days"] = days
        q["label"] = fiscal_label(q["fy"], q["fq"])
        q["weeks53"] = rule.get("type") in WEEKDAY_RULES and days == 7 * (weeks[q["fq"] - 1] + 1)
        rel = None
        if _d(q["end"]) < today:
            rel = ernnote.match_release(rels, market, q["end"], q.get("first_filed") if market == "US" else None)
        q["release"] = rel
        q["reported"] = bool(q["real"] or rel)
        if rel:
            q["report_date"], q["report_time"] = rel["release"], rel.get("timing")
        elif q["real"] and q.get("first_filed"):
            q["report_date"], q["report_time"] = q["first_filed"], None  # no 8-K: the 10-Q / 10-K filing day
        else:
            q["report_date"], q["report_time"] = None, None
    return quarters


def _us_model(sec: str, symbol: str, years: int, rule: dict | None) -> dict:
    from .sources import edgar, kpi8k  # lazy: network-backed sources
    row = edgar.lookup(symbol) or (edgar.lookup(symbol.replace(".", "-")) if "." in symbol else None)
    if not row:
        raise LookupError(f"{sec}: CIK não encontrado na lista da SEC (defina SEC_USER_AGENT em SOURCES) / "
                          f"{sec}: CIK not found in the SEC list (set SEC_USER_AGENT in SOURCES)")
    cik = int(row["cik"])
    facts, meta = edgar.companyfacts(cik)
    gaap = (facts.get("facts") or {}).get("us-gaap") or {}
    notes = []
    xq = xbrl_quarters(gaap)
    if not xq["quarters"]:
        xq = xbrl_quarters(gaap, BOUNDARY_CONCEPTS)
        for q in xq["quarters"]:
            q.update(value=None, first_value=None, concept=None)
        notes.append(_note("Sem receita trimestral no XBRL: trimestres pelos fatos de lucro, sem receita.",
                           "No quarterly revenue in XBRL: quarters from the income facts, without revenue."))
    if not xq["quarters"]:
        raise LookupError(f"{sec}: sem trimestres no XBRL da SEC / {sec}: no quarters in SEC XBRL")
    idx = edgar.fiscal_index(gaap)
    real = _label_us(xq["quarters"], xq["years"], idx)
    if rule is None:  # every filed year end: four recent ones often fit several anchor days
        ends = [q["end"] for q in real][-INFER_QUARTERS:]
        rule = infer_fiscal_rule(ends, [y["end"] for y in xq["years"]] or None)
    today = _today()
    since = _iso(today - timedelta(days=366 * (years + 1)))
    try:
        rels = kpi8k.releases(cik, since)
    except SourceError as e:
        rels = []
        notes.append(_note(f"Datas de divulgação (8-K) indisponíveis: {e}", f"Release dates (8-K) unavailable: {e}"))
    quarters = _finish(real, rule, rels, "US", today)
    if rule.get("type") in WEEKDAY_RULES:
        notes.append(_note("Ano fiscal de 52/53 semanas: um trimestre com uma semana a mais (ano de 53 semanas) é "
                           "marcado weeks53.",
                           "52/53-week fiscal year: a quarter one week longer (53-week year) is marked weeks53."))
    if any(q["real"] and q["release"] is None and _d(q["end"]) >= _d(since) for q in quarters):
        notes.append(_note("Trimestres sem 8-K item 2.02: a data do 10-Q / 10-K é usada como divulgação.",
                           "Quarters without an item 2.02 8-K: the 10-Q / 10-K filing date is used as the report date."))
    return {"sec": sec, "market": "US", "symbol": symbol, "cik": cik, "currency": "USD", "source": SOURCE_XBRL,
            "rule": rule, "quarters": quarters, "fixture": False, "notes": notes, "fetched_at": meta.get("fetched_at"),
            "sources": [{"id": "sec_xbrl", "label": "SEC EDGAR XBRL companyfacts",
                         "url": f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json",
                         "fetched_at": meta.get("fetched_at"), "stale": bool(meta.get("stale"))},
                        {"id": "sec_8k", "label": "SEC EDGAR 8-K item 2.02",
                         "url": f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}&type=8-K"}]}


def _br_model(sec: str, base: str, years: int, rule: dict | None) -> dict:
    from . import app, earnmatrix, events  # lazy: route modules (CVM facts, B3 deliveries)
    s = app.resolve(base)
    if not s.get("cd_cvm"):
        raise LookupError(f"{base}: sem código CVM (não é companhia aberta brasileira ou cadastro indisponível) / "
                          f"{base}: no CVM code (not a Brazilian public company or registry unavailable)")
    today = _today()
    ys = list(range(today.year - years - 1, today.year + 1))
    facts, errors = earnmatrix._br_facts(s["cd_cvm"], ys)
    src = earnmatrix._BR(facts, s["ticker"])
    real = []
    for r in earnmatrix.build(src, "SALES", sorted(y for y in src.calendar() if y in ys)):
        prev = _d(r["start"]) - timedelta(days=1)
        for k, c in enumerate(r["quarters"]):
            start, prev = _iso(prev + timedelta(days=1)), _d(c["end"])
            if c["value"] is None:
                continue
            avail = (c.get("available_at") or "")[:10] or None
            real.append({"start": start, "end": c["end"], "fy": r["fy"], "fq": k + 1, "value": c["value"],
                         "first_value": None, "first_filed": avail, "accn": None, "first_accn": None,
                         "concept": "3.01", "derived_q4": bool(c["derived"]) and k == 3})
    if not real:
        raise LookupError(f"{base}: sem receita trimestral na CVM / {base}: no quarterly revenue at CVM")
    notes = [_note(f"CVM: {e}", f"CVM: {e}") for e in errors[:3]]
    try:
        rels = events.b3_releases(s["cd_cvm"], ys[0], today.year)
    except Exception as e:  # noqa: BLE001 — the calendar still stands without release dates
        rels = []
        notes.append(_note(f"Datas de divulgação indisponíveis: {e}", f"Release dates unavailable: {e}"))
    rule = rule or {"type": "calendar"}
    return {"sec": sec, "market": "BR", "symbol": base, "cik": None, "currency": s.get("currency") or "BRL",
            "source": SOURCE_CVM, "rule": rule, "quarters": _finish(real, rule, rels, "BR", today), "fixture": False,
            "notes": notes, "fetched_at": now_iso(),
            "sources": [{"id": "cvm", "label": "CVM DFP/ITR (conta 3.01)", "url": "https://dados.cvm.gov.br/"}]}


def _fixture_model(sec: str, years: int) -> dict:
    """Deterministic synthetic calendar quarters, released 28 days after the end, revenue growing ~2 % a quarter."""
    today = _today()
    rnd = random.Random(zlib.crc32(sec.encode("utf-8")))
    level = 1e9 * (0.5 + rnd.random())
    quarters = []
    for y in range(today.year - years - 2, today.year + 2):
        for fq, (m, dd) in enumerate(((3, 31), (6, 30), (9, 30), (12, 31)), 1):
            end, start = date(y, m, dd), date(y, m - 2, 1)
            if quarters and _d(quarters[-1]["start"]) > today:
                continue  # stop after the quarter that follows the open one
            level *= 1.02 + 0.03 * (rnd.random() - 0.5)
            rd = end + timedelta(days=28)
            done = rd <= today
            quarters.append({"start": _iso(start), "end": _iso(end), "days": (end - start).days + 1, "fy": y, "fq": fq,
                             "label": fiscal_label(y, fq), "real": done, "reported": done,
                             "value": float(round(level)) if done else None,
                             "first_value": float(round(level)) if done else None,
                             "first_filed": _iso(rd) if done else None, "accn": None, "first_accn": None,
                             "concept": "fixture", "derived_q4": False, "weeks53": False, "release": None,
                             "report_date": _iso(rd) if done else None, "report_time": "amc" if done else None})
    market = "US" if sec.endswith(".US") else "BR"
    return {"sec": sec, "market": market, "symbol": sec[:-3] if market == "US" else sec, "cik": None,
            "currency": "USD" if market == "US" else "BRL", "source": "FIXTURE", "rule": {"type": "calendar"},
            "quarters": quarters, "fixture": True, "fetched_at": None,
            "notes": [_note("Dados sintéticos (modo fixtures).", "Synthetic data (fixtures mode).")],
            "sources": [{"id": "fixture", "label": "FIXTURE"}]}


def _model(sec: str, years: int, rule: dict | None) -> dict:
    if config.MODE == "fixtures":
        return _fixture_model(sec, years)
    market, base = _market(sec)
    key = (sec, years, json.dumps(rule, sort_keys=True) if rule else None, _today().isoformat())
    now = time.monotonic()
    with _memo_lock:
        hit = _memo.get(key)
        if hit and now - hit[0] < MEMO_TTL:
            return hit[1]
    m = _us_model(sec, base, years, rule) if market == "US" else _br_model(sec, base, years, rule)
    with _memo_lock:
        _memo[key] = (time.monotonic(), m)
    return m


def _period(q: dict | None) -> dict | None:
    if q is None:
        return None
    return {k: q.get(k) for k in ("label", "fy", "fq", "start", "end", "days", "reported", "report_date", "report_time",
                                  "derived_q4", "weeks53")}


def _split(m: dict, years: int) -> tuple[list[dict], dict | None, dict | None]:
    """(ended quarters of the window, open quarter, next quarter)."""
    today = _today()
    ended = [q for q in m["quarters"] if _d(q["end"]) < today]
    open_q = next((q for q in m["quarters"] if _d(q["start"]) <= today <= _d(q["end"])), None)
    nxt = next((q for q in m["quarters"] if _d(q["start"]) > today), None)
    return ended[-years * 4:], open_q, nxt


def fiscal_periods(sec: str, years: int = 6, rule: dict | None = None) -> dict:
    """{"sec", "currency", "source", "rule", "periods", "open", "next", "fixture", "notes", "sources", "fetched_at"}.
    periods = the quarters that ended before today (UTC) within `years` fiscal years, oldest first, reported or not;
    open = the quarter containing today; next = the one after (see the module docstring for the rules)."""
    sec = _norm(sec)
    years = _years(years)
    if rule is not None:
        _check_rule(rule)
    m = _model(sec, years, rule)
    window, open_q, nxt = _split(m, years)
    return {"sec": sec, "currency": m["currency"], "source": m["source"], "rule": m["rule"],
            "periods": [_period(q) for q in window], "open": _period(open_q), "next": _period(nxt),
            "fixture": m["fixture"], "notes": list(m["notes"]), "sources": list(m["sources"]),
            "fetched_at": m.get("fetched_at")}


# ------------------------------------------------------------------ KPIs

def _marker(sec: str) -> dict:
    try:
        d = json.loads(store.kv_get(KV_8K + sec) or "null")
    except ValueError:
        d = None
    return d if isinstance(d, dict) and d.get("v") == 1 and isinstance(d.get("acc"), dict) else {"v": 1, "acc": {}}


def kpis_for(sec: str) -> list[dict]:
    """[{"id", "label": [pt, en], "kind", "unit", "source"}]: revenue, the 8-K KPIs of the ticker's extractor (the
    generic "comps" only while it may still find something) and every KPI with manual rows. A history-free call gets
    the answer for a ticker never opened: the generic KPI offered, no manual KPI."""
    sec = _norm(sec)
    market, base = _market(sec)
    public = _history_free()
    ids: list[tuple[str, str | None]] = [("revenue", None)]
    if market == "US":
        from .sources import kpi8k  # lazy: SEC-backed source
        specific = base in kpi8k.TICKER_KPIS
        if not specific and config.MODE != "fixtures" and not public:
            read = _marker(sec)["acc"]
            found = _db().execute("SELECT 1 FROM altd_kpi WHERE sec=? AND source='8k' LIMIT 1", (sec,)).fetchone()
            generic_ok = bool(found) or not read or any((r or {}).get("n") for r in read.values())
        else:
            generic_ok = True
        if specific or generic_ok:
            ids += [(k, "8k") for k in kpi8k.kpis_for_symbol(base)]
    if not public:
        have = {k for k, _ in ids}
        for r in _db().execute("SELECT DISTINCT kpi FROM altd_kpi WHERE sec=? AND source='manual' ORDER BY kpi", (sec,)):
            if r["kpi"] in KPI_DEFS and r["kpi"] not in have:
                ids.append((r["kpi"], "manual"))
    return [_kpi(k, market, src) for k, src in ids]


def _doc_index(cik: int | None, accn: str | None) -> str | None:
    if not cik or not accn:
        return None
    return f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accn.replace('-', '')}/{accn}-index.htm"


def _store_8k(sec: str, period_end: str, res: dict) -> int:
    now = now_iso()
    conn = _db()
    with _tx(conn):
        for r in res.get("rows") or []:
            conn.execute(
                "INSERT INTO altd_kpi (sec, kpi, period_end, value, unit, source, accession, doc_url, sentence, extractor, "
                "first_seen, updated_at) VALUES (?, ?, ?, ?, ?, '8k', ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (sec, kpi, period_end, source) DO UPDATE SET value=excluded.value, unit=excluded.unit, "
                "accession=excluded.accession, doc_url=excluded.doc_url, sentence=excluded.sentence, "
                "extractor=excluded.extractor, updated_at=excluded.updated_at",
                (sec, r["kpi"], period_end, r["value"], r.get("unit"), res.get("accession"), res.get("doc_url"),
                 r.get("sentence"), r.get("extractor") or res.get("extractor"), now, now))
    return len(res.get("rows") or [])


def _ensure_8k(sec: str, m: dict, quarters: list[dict]) -> list[dict]:
    """Read the item 2.02 releases of `quarters` not read yet with the current extractor (newest first, at most
    MAX_FETCH); store their KPIs. Returns notes."""
    from .sources import kpi8k  # lazy: SEC-backed source
    ext = kpi8k.extractor_id(m["symbol"])
    notes = []
    with _sec_lock(sec):
        mark = _marker(sec)
        acc = mark["acc"]
        todo = [q for q in sorted(quarters, key=lambda q: q["end"], reverse=True)
                if (q.get("release") or {}).get("accession") and (acc.get(q["release"]["accession"]) or {}).get("ext") != ext]
        done = 0
        for q in todo[:MAX_FETCH]:
            a = q["release"]["accession"]
            try:
                res = kpi8k.release_kpis(m["symbol"], m["cik"], a)
            except SourceError as e:
                notes.append(_note(f"8-K {a} não lido: {e}", f"8-K {a} not read: {e}"))
                break
            except (LookupError, ValueError) as e:
                acc[a] = {"ext": ext, "at": now_iso(), "end": q["end"], "n": 0, "doc": None, "note": str(e)[:200]}
                done += 1
                continue
            n = _store_8k(sec, q["end"], res)
            acc[a] = {"ext": ext, "at": now_iso(), "end": q["end"], "n": n, "doc": res.get("doc_url"),
                      "note": res.get("note")}
            done += 1
        if done:
            conn = _db()
            with _tx(conn):
                conn.execute("INSERT OR REPLACE INTO kv(k, v) VALUES (?, ?)",
                             (KV_8K + sec, json.dumps(mark, separators=(",", ":"))))
        left = len(todo) - done
        if left > 0:
            notes.append(_note(f"{left} comunicados 8-K ainda não lidos: serão lidos nas próximas consultas.",
                               f"{left} 8-K releases not read yet: they are read on the next requests."))
    return notes


def _read_8k_public(sec: str, m: dict, quarters: list[dict]) -> tuple[list[dict], list[dict]]:
    """History-free 8-K KPIs: the newest MAX_FETCH item 2.02 releases of `quarters` read now, kept only in memory for
    MEMO_TTL (an overview asks for every KPI of the same releases), never the read marks nor table altd_kpi. Every
    call reads the same releases, so the answer is the same whatever the user opened.
    -> (rows like table altd_kpi's with "kpi", first_seen = the release date; notes)"""
    from .sources import kpi8k  # lazy: SEC-backed source
    ext = kpi8k.extractor_id(m["symbol"])
    todo = [q for q in sorted(quarters, key=lambda q: q["end"], reverse=True)
            if (q.get("release") or {}).get("accession")]
    rows, notes, done = [], [], 0
    with _sec_lock("public:" + sec):  # not the lock of the user's own reads: never wait on them
        for q in todo[:MAX_FETCH]:
            a, key = q["release"]["accession"], (sec, q["release"]["accession"], ext)
            with _memo_lock:
                hit = _memo_8k.get(key)
            if hit and time.monotonic() - hit[0] < MEMO_TTL:
                res = hit[1]
            else:
                try:
                    res = kpi8k.release_kpis(m["symbol"], m["cik"], a)
                except SourceError as e:
                    notes.append(_note(f"8-K {a} não lido: {e}", f"8-K {a} not read: {e}"))
                    break
                except (LookupError, ValueError):
                    res = {"rows": []}  # no readable release: nothing to extract, as in _ensure_8k
                now = time.monotonic()
                with _memo_lock:
                    for k in [k for k, (at, _) in _memo_8k.items() if now - at >= MEMO_TTL]:
                        del _memo_8k[k]
                    _memo_8k[key] = (now, res)
            done += 1
            for r in res.get("rows") or []:
                rows.append({"kpi": r["kpi"], "period_end": q["end"], "value": r["value"],
                             "first_seen": q["release"].get("release"), "doc_url": res.get("doc_url"),
                             "sentence": r.get("sentence"), "accession": a,
                             "extractor": r.get("extractor") or res.get("extractor")})
    left = len(todo) - done
    if left > 0:
        notes.append(_note(f"{left} comunicados 8-K mais antigos não lidos: a consulta do assistente sem dados pessoais "
                           f"lê só os {MAX_FETCH} mais recentes.",
                           f"{left} older 8-K releases not read: an assistant request without personal data reads only "
                           f"the newest {MAX_FETCH}."))
    return rows, notes


def _stored(sec: str, kpi: str, source: str) -> list[dict]:
    return [dict(r) for r in _db().execute(
        "SELECT * FROM altd_kpi WHERE sec=? AND kpi=? AND source=? ORDER BY period_end", (sec, kpi, source))]


def _fixture_kpi_rows(sec: str, kd: dict, quarters: list[dict]) -> list[dict]:
    rnd = random.Random(zlib.crc32(f"{sec}|{kd['id']}".encode("utf-8")))
    out, level = [], 1000.0 + rnd.randint(0, 500)
    for q in quarters:
        if not q["reported"]:
            continue
        if kd["kind"] == "growth":
            v = round(0.03 + 0.08 * (rnd.random() - 0.5), 4)
        else:
            level += rnd.randint(5, 40)
            v = level
        out.append({"period_end": q["end"], "value": v, "source": "8k", "accession": None, "doc_url": None,
                    "sentence": "fixture", "extractor": "fixture/1", "first_seen": q["report_date"]})
    return out


def reported(sec: str, kpi: str, years: int = 6) -> dict:
    """{"sec", "kpi": {...}, "rows": [{"period_end", "label", "value", "yoy", "first_value", "first_seen", "source",
    "doc_url", "sentence", "manual", ...}], "fixture", "notes", "sources"} for the quarters of the last `years`
    fiscal years, oldest first. Growth KPIs are already y/y (yoy = value); others are compared with the same fiscal
    quarter a year earlier. A manual row replaces the value of the fiscal quarter whose end is nearest its date
    (within MATCH_DAYS) and takes that end; a history-free call gets the public values only (module docstring)."""
    sec = _norm(sec)
    years = _years(years)
    market, _ = _market(sec)
    kd = _kpi(kpi, market)
    public = _history_free()
    m = _model(sec, years, None)
    window, _, _ = _split(m, years)
    notes, sources = list(m["notes"]), list(m["sources"])
    rows: list[dict] = []
    if kd["id"] == "revenue":
        for q in m["quarters"]:
            if q.get("value") is None:
                continue
            rows.append({"period_end": q["end"], "value": float(q["value"]),
                         "first_value": _num(q.get("first_value")), "first_seen": q.get("first_filed"),
                         "source": "xbrl" if m["market"] == "US" else "cvm",
                         "doc_url": _doc_index(m.get("cik"), q.get("first_accn")), "sentence": None, "manual": False,
                         "accession": q.get("first_accn"), "concept": q.get("concept"), "derived": q.get("derived_q4")})
    else:
        if m["fixture"]:
            stored = _fixture_kpi_rows(sec, kd, m["quarters"])
        elif public:
            got, more = _read_8k_public(sec, m, window) if m["market"] == "US" else ([], [])
            notes += more
            stored = [r for r in got if r["kpi"] == kd["id"]]
        else:
            if m["market"] == "US":
                notes += _ensure_8k(sec, m, window)
            stored = _stored(sec, kd["id"], "8k")
        for r in stored:
            rows.append({"period_end": r["period_end"], "value": r["value"], "first_value": r["value"],
                         "first_seen": r.get("first_seen"), "source": "8k", "doc_url": r.get("doc_url"),
                         "sentence": r.get("sentence"), "manual": False, "accession": r.get("accession"),
                         "extractor": r.get("extractor")})
    ends = [_d(q["end"]) for q in m["quarters"]]
    by_end = {r["period_end"]: r for r in rows}  # extracted rows are dated by the fiscal end of their quarter
    # The user's values are matched like the consensus (pick_consensus): a date typed a few days off the fiscal end
    # (Walmart's comp weeks end on the Friday before it) still replaces that quarter's extracted value instead of
    # adding a second row with its label; of two for one quarter, the last saved wins. Never in a history-free call:
    # they are personal, and dropping them afterwards would leave a gap exactly where the user typed one.
    manual: dict[str, dict] = {}
    for r in ([] if public else _stored(sec, kd["id"], "manual")):
        fe = _nearest_date(_d(r["period_end"]), ends)
        key = _iso(fe) if fe else r["period_end"]
        if key not in manual or (r.get("updated_at") or "") >= (manual[key].get("updated_at") or ""):
            manual[key] = r
    for key, r in manual.items():
        by_end[key] = {"period_end": key, "value": r["value"], "first_value": r["value"],
                       "first_seen": r.get("first_seen"), "source": "manual", "doc_url": None,
                       "sentence": r.get("sentence"), "manual": True, "accession": None,
                       "updated_at": r.get("updated_at")}
    fq_of = {q["end"]: (q["fy"], q["fq"], q["label"]) for q in m["quarters"]}
    keyed = {}
    for r in by_end.values():
        fe = _nearest_date(_d(r["period_end"]), ends)
        r["label"] = fq_of[_iso(fe)][2] if fe else None
        if fe:
            keyed[fq_of[_iso(fe)][:2]] = r
    for r in by_end.values():
        if kd["kind"] == "growth":
            r["yoy"] = r["value"]
            continue
        fe = _nearest_date(_d(r["period_end"]), ends)
        prior = keyed.get((fq_of[_iso(fe)][0] - 1, fq_of[_iso(fe)][1])) if fe else None
        r["yoy"] = (r["value"] / prior["value"] - 1) if prior and r["value"] is not None and prior["value"] else None
    cut = _d(window[0]["start"]) if window else _today() - timedelta(days=366 * years)
    out = sorted((r for r in by_end.values() if _d(r["period_end"]) >= cut), key=lambda r: r["period_end"])
    if kd["id"] != "revenue" and m["market"] == "US" and not m["fixture"]:
        sources.append({"id": "sec_8k_exhibits", "label": "SEC EDGAR 8-K EX-99.1 (kpi8k)"})
    if not out:
        notes.append(_note(f"Sem valores de {kd['label'][0]} no período.", f"No {kd['label'][1]} values in the window."))
    return {"sec": sec, "kpi": kd, "rows": out, "fixture": m["fixture"], "notes": notes, "sources": sources}


# ------------------------------------------------------------------ consensus

def tv_map(hist: list[dict], anchor, ends: list[str], actuals: dict | None = None) -> dict:
    """TradingView revenues_fq_h rows -> fiscal ends, by position in the fiscal quarter list `ends`. The last reported
    row is the quarter of `anchor` (fiscal_period_end_fq, epoch seconds or ISO date: a month end, up to a month away
    from a 52/53-week quarter's end), i.e. the fiscal end within VENDOR_DAYS of it. A row k quarters away by label
    order is the fiscal end k quarters later: the one nearest that end + k x 91.3 days, within DRIFT_DAYS. That is the
    end k places away in the list (12/12/12/16 and 16/12/12/12 calendars stay within ~30 days of it), while a quarter
    missing from the list leaves only its own row unmatched instead of shifting the rows beyond it. "vendor_end" is
    TradingView's nominal end (anchor + 3k months); when the anchor's own quarter is missing from the list, each row
    goes to the fiscal end within MATCH_DAYS of its vendor_end (enough for 13-week calendars). When `actuals`
    (fiscal end -> reported revenue) are given, TradingView's actuals must agree within 2 % on at least half of the
    comparable rows (a shift of one quarter is tried). -> {"rows": [{"period_end", "vendor_end", "label", "value",
    "actual", "reported"}], "ok", "shift", "checked", "matched"}"""
    lab = re.compile(r"^(\d{4})-Q([1-4])$")
    items = []
    for r in hist or []:
        m = lab.match(str((r or {}).get("FiscalPeriod") or "")) if isinstance(r, dict) else None
        if m:
            items.append((int(m.group(1)) * 4 + int(m.group(2)) - 1, r))
    rep = [i for i, r in items if r.get("IsReported")]
    fail = {"rows": [], "ok": False, "shift": 0, "checked": 0, "matched": 0}
    if not rep or anchor in (None, ""):
        return fail
    if isinstance(anchor, (int, float)) and not isinstance(anchor, bool):
        a_end = datetime.fromtimestamp(float(anchor), timezone.utc).date()
    else:
        a_end = _d(anchor)
    a_idx = max(rep)
    fiscal = sorted({_d(e) for e in ends})
    a_fe = _nearest_date(a_end, fiscal, VENDOR_DAYS)

    def mapped(shift):
        rows = []
        for i, r in items:
            k = i - a_idx + shift
            v_end = (_month_end(a_end.year, a_end.month + 3 * k) if _is_month_end(a_end)
                     else a_end + timedelta(days=round(91.3125 * k)))
            if a_fe is not None:
                fe = _nearest_date(a_fe + timedelta(days=round(91.3125 * k)), fiscal, DRIFT_DAYS)
            else:  # the anchor's own quarter is missing from the list: TradingView's grid, within MATCH_DAYS
                fe = _nearest_date(v_end, fiscal)
            if fe is not None:
                rows.append({"period_end": _iso(fe), "vendor_end": _iso(v_end), "label": r.get("FiscalPeriod"),
                             "value": _num(r.get("Estimate")), "actual": _num(r.get("Actual")),
                             "reported": bool(r.get("IsReported"))})
        return rows

    best = None
    for shift in (0, -1, 1):  # a quarter-on-quarter-stable revenue passes 2 % shifted too: the smallest error wins
        rows = mapped(shift)
        pairs = [(r["actual"], (actuals or {}).get(r["period_end"])) for r in rows if r["actual"]]
        pairs = [(a, b) for a, b in pairs if b]
        if not pairs:
            if shift == 0:
                return {"rows": rows, "ok": bool(rows), "shift": 0, "checked": 0, "matched": 0}
            continue
        ok = sum(1 for a, b in pairs if abs(a / b - 1) <= 0.02)
        err = sum(abs(a / b - 1) for a, b in pairs) / len(pairs)
        key = (ok * 2 >= len(pairs), -err)
        if best is None or key > best[5]:
            best = (shift, ok, len(pairs), rows, err, key)
    shift, ok, n, rows = best[:4]
    good = n > 0 and ok * 2 >= n
    return {"rows": rows if good else [], "ok": good, "shift": shift, "checked": n, "matched": ok}


def pick_consensus(periods: list[dict], stored: list[dict], open_end: str | None = None) -> dict:
    """Point-in-time consensus per fiscal period from stored snapshots (pure). periods: [{"end", "label",
    "report_date", "reported"}]; stored: altd_consensus rows. One vendor for the whole series (most periods covered;
    ties: tradingview, yahoo); per period a manual row wins, else that vendor's last capture taken strictly before
    the report date (before or on the period end when the report date is unknown; the latest while not reported),
    else its tv_history row. -> {"rows", "current", "vendor"}"""
    ends = sorted(_d(p["end"]) for p in periods)
    by_end: dict[str, list] = {}
    for r in stored:
        fe = _nearest_date(_d(r["period_end"]), ends)
        if fe is not None:
            by_end.setdefault(_iso(fe), []).append(r)
    cover: dict[str, set] = {}
    for e, rs in by_end.items():
        for r in rs:
            if r["source"] != "manual":
                cover.setdefault(r["source"], set()).add(e)
    vendor = max(cover, key=lambda s: (len(cover[s]), -(VENDORS.index(s) if s in VENDORS else 9))) if cover else None
    out, current = [], None
    for p in periods:
        rs = by_end.get(p["end"], [])
        man = [r for r in rs if r["source"] == "manual"]
        pick = max(man, key=lambda r: r["as_of"]) if man else None
        if pick is None:
            caps = [r for r in rs if r["source"] == vendor and r.get("origin") == "capture"]
            if p.get("report_date"):
                caps = [r for r in caps if r["as_of"] < p["report_date"]]
            elif p.get("reported"):
                caps = [r for r in caps if r["as_of"] <= p["end"]]
            pick = max(caps, key=lambda r: r["as_of"]) if caps else None
        if pick is None and p.get("reported"):
            hist = [r for r in rs if r["source"] == vendor and r.get("origin") == "tv_history"]
            pick = min(hist, key=lambda r: r["as_of"]) if hist else None
        if pick is None:
            continue
        row = {"period_end": p["end"], "label": p.get("label"), "value": pick["value"], "n": pick.get("n"),
               "low": pick.get("low"), "high": pick.get("high"), "source": pick["source"], "as_of": pick["as_of"],
               "origin": pick.get("origin"), "manual": pick["source"] == "manual"}
        out.append(row)
        if p["end"] == open_end:
            current = row
    return {"rows": out, "current": current, "vendor": vendor}


def _fixture_consensus(sec: str, quarters: list[dict]) -> list[dict]:
    rnd = random.Random(zlib.crc32(f"{sec}|consensus".encode("utf-8")))
    out, last = [], None
    today = _today()
    for q in quarters:
        if q["value"] is not None:
            v = round(q["value"] * (1 + 0.04 * (rnd.random() - 0.5)))
            out.append({"period_end": q["end"], "source": "tradingview", "origin": "capture", "value": float(v),
                        "as_of": _iso(_d(q["report_date"]) - timedelta(days=1)), "n": 8 + rnd.randint(0, 12),
                        "low": float(round(v * 0.97)), "high": float(round(v * 1.03))})
            last = q["value"]
        elif last is not None and _d(q["start"]) <= today:
            v = round(last * 1.02)
            out.append({"period_end": q["end"], "source": "tradingview", "origin": "capture", "value": float(v),
                        "as_of": _iso(today), "n": 12, "low": float(round(v * 0.97)), "high": float(round(v * 1.03))})
    return out


def consensus(sec: str, kpi: str = "revenue") -> dict:
    """{"sec", "kpi", "rows": [{"period_end", "label", "value", "n", "low", "high", "source", "as_of", "origin",
    "manual"}], "current": row|None, "vendor", "fixture", "notes", "sources"}: point-in-time consensus per fiscal
    period (ended, open and next). Revenue in money; KPI consensus (comps) only from manual entries. A history-free
    call leaves the manual entries out before picking (a manual row picked and dropped afterwards would hide the
    vendor's snapshot of that quarter)."""
    sec = _norm(sec)
    market, _ = _market(sec)
    kd = _kpi(kpi, market)
    m = _model(sec, 6, None)
    window, open_q, nxt = _split(m, 6)
    periods = window + [q for q in (open_q, nxt) if q is not None]
    sql = "SELECT * FROM altd_consensus WHERE sec=? AND kpi=?" + (" AND source!='manual'" if _history_free() else "")
    stored = [dict(r) for r in _db().execute(sql, (sec, kd["id"]))]
    if m["fixture"] and kd["id"] == "revenue":
        stored += _fixture_consensus(sec, periods)
    res = pick_consensus(periods, stored, open_q["end"] if open_q else None)
    notes = []
    if any(r["origin"] == "tv_history" for r in res["rows"]):
        notes.append(_note("Linhas tv_history: estimativa do TradingView publicada depois do resultado (sem data de "
                           "captura anterior à divulgação).",
                           "tv_history rows: TradingView's estimate as published after the report (no snapshot taken "
                           "before the release)."))
    if kd["id"] != "revenue":
        notes.append(_note("Consenso de KPI só por entrada manual.", "KPI consensus comes from manual entries only."))
    sources = [{"id": "tradingview", "label": "TradingView revenues_fq_h"},
               {"id": "yahoo", "label": "Yahoo Finance earningsTrend"}] if kd["id"] == "revenue" else []
    return {"sec": sec, "kpi": kd, "rows": res["rows"], "current": res["current"], "vendor": res["vendor"],
            "fixture": m["fixture"], "notes": notes, "sources": sources}


def _tv_symbols(sec: str) -> list[str]:
    """Scanner symbols a security may have (a US share is asked on each exchange; one answers)."""
    if sec.endswith(".US"):
        base = sec[:-3].replace("-", ".")
        return [f"{x}:{base}" for x in ("NASDAQ", "NYSE", "AMEX", "CBOE")]
    return [f"BMFBOVESPA:{sec[:-3] if sec.endswith('.SA') else sec}"]


def _tv_fetch(market: str, secs: list[str]) -> dict[str, dict]:
    from .sources import tradingview_scanner as tvs  # lazy: network-backed source
    cand = {t: s for s in secs for t in _tv_symbols(s)}
    tickers, out = list(cand), {}
    for i in range(0, len(tickers), 80):
        chunk = tickers[i:i + 80]
        _, rows = tvs.scan(market, ["revenues_fq_h", "fiscal_period_end_fq"], [], symbols={"tickers": chunk},
                           usd=False, limit=len(chunk))
        for r in rows:
            s = cand.get(r.get("symbol"))
            if s and s not in out and isinstance(r.get("revenues_fq_h"), list) and r["revenues_fq_h"]:
                out[s] = r
    return out


def _targets(m: dict) -> set[str]:
    """Fiscal ends a snapshot may be taken for: quarters not reported yet, up to the next one."""
    _, _, nxt = _split(m, 6)
    return {q["end"] for q in m["quarters"] if not q["reported"] and (nxt is None or q["end"] <= nxt["end"])}


def _store_tv(sec: str, m: dict, row: dict, today: str) -> tuple[int, int]:
    actuals = {q["end"]: q["value"] for q in m["quarters"] if q.get("value") is not None}
    res = tv_map(row.get("revenues_fq_h") or [], row.get("fiscal_period_end_fq"), [q["end"] for q in m["quarters"]],
                 actuals)
    if not res["ok"]:
        raise LookupError(f"TradingView: trimestres não conferem com os da SEC/CVM ({res['matched']}/{res['checked']}) / "
                          f"TradingView: quarters do not match SEC/CVM ({res['matched']}/{res['checked']})")
    targets = _targets(m)
    cap = hist = 0
    conn = _db()
    with _tx(conn):
        for r in res["rows"]:
            if r["value"] is None:
                continue
            if r["reported"]:
                # once per quarter, dated the day first seen; OR IGNORE: a capture of that quarter taken earlier the
                # same day (TradingView turned it reported after the release) holds today's key, so the history row
                # comes the next day instead of failing the whole pass
                cur = conn.execute(
                    "INSERT OR IGNORE INTO altd_consensus (sec, kpi, period_end, source, as_of, value, n, low, high, "
                    "origin) SELECT ?, 'revenue', ?, 'tradingview', ?, ?, NULL, NULL, NULL, 'tv_history' WHERE NOT "
                    "EXISTS (SELECT 1 FROM altd_consensus WHERE sec=? AND kpi='revenue' AND period_end=? AND "
                    "source='tradingview' AND origin='tv_history')",
                    (sec, r["period_end"], today, r["value"], sec, r["period_end"]))
                hist += cur.rowcount
            elif r["period_end"] in targets:
                conn.execute("INSERT OR REPLACE INTO altd_consensus (sec, kpi, period_end, source, as_of, value, n, low, "
                             "high, origin) VALUES (?, 'revenue', ?, 'tradingview', ?, ?, NULL, NULL, NULL, 'capture')",
                             (sec, r["period_end"], today, r["value"]))
                cap += 1
    return cap, hist


def _curated(sec: str) -> bool:
    """Whether the security is in the curated entity file (the capture universe also holds the user's mappings)."""
    from . import altd_entities  # lazy: the entity registry
    try:
        return altd_entities.get(sec, curated_only=True) is not None
    except ValueError:
        return False


def _capture_yahoo(sec: str, m: dict, today: str) -> int:
    from . import eeg  # lazy: Yahoo estimates parser and its snapshot store
    from .sources import yahoo
    sym, _, _ = eeg.yahoo_symbol(sec)
    if _curated(sec):
        res, ingested, stale = yahoo.summary_cached(sym, eeg.MODULES)
        if stale or str(ingested or "")[:10] != today:
            res, ingested, stale = yahoo.summary_cached(sym, eeg.MODULES, force=True)
        if stale or str(ingested or "")[:10] != today:
            raise SourceError(yahoo.SOURCE, "sem resposta de hoje: dados antigos nunca são gravados como de hoje / "
                                            "no answer today: old data is never recorded as today's")
        view = eeg.parse(res, ingested)
        try:
            eeg.save_snap(sym, view)
        except Exception:  # noqa: BLE001 — EEG's own history is a bonus
            pass
    else:
        # A ticker of the user's own mapping: asked directly, nothing kept under its symbol. yf:qs: and eeg:snap: are
        # public kv the assistant lists without the personal opt-in, and a daily rewrite would name every ticker the
        # user mapped (altd.py blanks their consensus for the same reason); the altd_consensus row is the record.
        view = eeg.parse(yahoo.quote_summary(sym, eeg.MODULES), now_iso())
    ends = [_d(q["end"]) for q in m["quarters"]]
    targets = _targets(m)
    n, taken = 0, set()
    conn = _db()
    with _tx(conn):
        for p in view.get("periods") or []:
            rv = p.get("revenue") or {}
            if p.get("kind") != "q" or p.get("rel") not in ("0q", "+1q") or _num(rv.get("current")) is None:
                continue
            # endDate is a month end: the quarter ending in that month or within a month of it (Domino's 12-week Q3
            # ends up to 24 days before its label), only while not reported yet, never two rows on one quarter
            fe = _nearest_date(_d(p["end"]), ends, VENDOR_DAYS)
            if fe is None or _iso(fe) not in targets or fe in taken:
                continue
            taken.add(fe)
            na = _num(rv.get("analysts"))
            conn.execute("INSERT OR REPLACE INTO altd_consensus (sec, kpi, period_end, source, as_of, value, n, low, "
                         "high, origin) VALUES (?, 'revenue', ?, 'yahoo', ?, ?, ?, ?, ?, 'capture')",
                         (sec, _iso(fe), today, rv["current"], int(na) if na is not None else None,
                          _num(rv.get("low")), _num(rv.get("high"))))
            n += 1
    return n


def capture_consensus(secs: list[str]) -> dict:
    """Today's (UTC) revenue consensus snapshot of each security: Yahoo earningsTrend (0q / +1q) and TradingView
    (quarters not reported yet, plus its history of reported quarters once). A second run the same day replaces
    that day's rows; a provider answering only from an old cache is skipped, never back-dated.
    -> {"ok", "date", "captured": [{"sec", "yahoo", "tradingview", "history"}], "errors": [{"sec", "source",
    "error"}], "fixture", "notes"}"""
    today = _iso(_today())
    errors, ids = [], []
    for s in ([secs] if isinstance(secs, str) else list(secs or [])):
        try:
            ids.append(_norm(s))
        except ValueError as e:
            errors.append({"sec": str(s), "source": "input", "error": str(e)})
    ids = list(dict.fromkeys(ids))
    if config.MODE == "fixtures":
        return {"ok": True, "date": today, "captured": [], "errors": errors, "fixture": True,
                "notes": [_note("Modo fixtures: nada capturado.", "Fixtures mode: nothing captured.")]}
    models = {}
    for sec in ids:
        try:
            models[sec] = _model(sec, 6, None)
        except (LookupError, ValueError, SourceError) as e:
            errors.append({"sec": sec, "source": "calendar", "error": str(e)})
    tv: dict[str, dict] = {}
    for market, group in (("america", [s for s in models if models[s]["market"] == "US"]),
                          ("brazil", [s for s in models if models[s]["market"] == "BR"])):
        if group:
            try:
                tv.update(_tv_fetch(market, group))
            except (SourceError, ValueError) as e:
                errors.append({"sec": None, "source": "tradingview", "error": str(e)})
    captured = []
    for sec, m in models.items():  # a failed write (sqlite3.Error, rolled back by _tx) stops only that security
        res = {"sec": sec, "yahoo": 0, "tradingview": 0, "history": 0}
        try:
            res["yahoo"] = _capture_yahoo(sec, m, today)
        except (LookupError, SourceError, ValueError, sqlite3.Error) as e:
            errors.append({"sec": sec, "source": "yahoo", "error": str(e)})
        if sec in tv:
            try:
                res["tradingview"], res["history"] = _store_tv(sec, m, tv[sec], today)
            except (LookupError, ValueError, sqlite3.Error) as e:
                errors.append({"sec": sec, "source": "tradingview", "error": str(e)})
        captured.append(res)
    return {"ok": any(r["yahoo"] or r["tradingview"] for r in captured) or not ids, "date": today,
            "captured": captured, "errors": errors, "fixture": False, "notes": []}


# ------------------------------------------------------------------ manual entries

def _manual_rows(sec: str, kind: str, kpi: str) -> list[dict]:
    conn = _db()
    if kind == "kpi":
        rows = conn.execute("SELECT period_end, value, unit, sentence AS note, first_seen, updated_at FROM altd_kpi "
                            "WHERE sec=? AND kpi=? AND source='manual' ORDER BY period_end", (sec, kpi))
    else:
        rows = conn.execute("SELECT period_end, value, as_of FROM altd_consensus WHERE sec=? AND kpi=? AND "
                            "source='manual' ORDER BY period_end, as_of", (sec, kpi))
    return [{**dict(r), "kpi": kpi, "kind": kind, "manual": True} for r in rows]


def record_manual(sec, kind, kpi, period_end, value=None, unit=None, note=None, delete=False) -> dict:
    """Write (or with delete=True remove) a manual reported KPI (altd_kpi, source "manual") or a manual consensus
    (altd_consensus, origin "manual", dated today UTC; the note is not kept). Growth values are decimals (0.054 =
    5.4 %) in unit "pct"; a reported KPI cannot end in the future. delete=True removes the manual values of that
    period: every one dated within MATCH_DAYS of period_end (the readers give such a value to the quarter whose end
    is nearest, so deleting by the quarter's end removes one typed a few days off). ValueError on bad input,
    LookupError for a security outside ALTD's markets.
    -> {"ok", "deleted", "rows": the manual rows of that security, kind and KPI}"""
    sec = _norm(sec)
    kind = str(kind or "").strip().lower()
    if kind not in ("kpi", "consensus"):
        raise ValueError("kind deve ser 'kpi' ou 'consensus' / kind must be 'kpi' or 'consensus'")
    market, _ = _market(sec)  # LookupError for an id the readers would refuse too
    kd = _kpi(kpi, market)
    pe = str(period_end or "").strip()
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", pe):
            raise ValueError
        pend = _d(pe)
    except ValueError:
        raise ValueError(f"period_end deve ser AAAA-MM-DD: {period_end!r} / period_end must be YYYY-MM-DD: "
                         f"{period_end!r}") from None
    conn = _db()
    if delete:
        table = "altd_kpi" if kind == "kpi" else "altd_consensus"
        lo, hi = _iso(pend - timedelta(days=MATCH_DAYS)), _iso(pend + timedelta(days=MATCH_DAYS))
        with _tx(conn):
            cur = conn.execute(f"DELETE FROM {table} WHERE sec=? AND kpi=? AND period_end BETWEEN ? AND ? "
                               "AND source='manual'", (sec, kd["id"], lo, hi))
        return {"ok": True, "deleted": cur.rowcount, "rows": _manual_rows(sec, kind, kd["id"])}
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"valor inválido: {value!r} / invalid value: {value!r}") from None
    if not math.isfinite(v):
        raise ValueError("valor deve ser finito / value must be finite")
    u = str(unit or kd["unit"]).strip().lower()
    if u not in UNITS:
        raise ValueError(f"unidade inválida: {unit!r} ({', '.join(UNITS)}) / invalid unit: {unit!r}")
    if kd["kind"] == "growth":
        if u != "pct":
            raise ValueError("KPI de crescimento usa unit 'pct' / growth KPIs use unit 'pct'")
        if abs(v) > 3:
            raise ValueError("crescimento em decimal (0.054 = 5,4%) / growth as a decimal (0.054 = 5.4%)")
    elif v < 0:
        raise ValueError("valor negativo não é aceito para este KPI / negative values are not accepted for this KPI")
    if kind == "kpi" and pend > _today():
        raise ValueError("KPI divulgado não pode terminar no futuro / a reported KPI cannot end in the future")
    now = now_iso()
    with _tx(conn):
        if kind == "kpi":
            text = (str(note).strip()[:500] or None) if note is not None else None
            conn.execute(
                "INSERT INTO altd_kpi (sec, kpi, period_end, value, unit, source, accession, doc_url, sentence, extractor, "
                "first_seen, updated_at) VALUES (?, ?, ?, ?, ?, 'manual', NULL, NULL, ?, 'manual', ?, ?) "
                "ON CONFLICT (sec, kpi, period_end, source) DO UPDATE SET value=excluded.value, unit=excluded.unit, "
                "sentence=excluded.sentence, updated_at=excluded.updated_at",
                (sec, kd["id"], _iso(pend), v, u, text, now, now))
        else:
            conn.execute("INSERT OR REPLACE INTO altd_consensus (sec, kpi, period_end, source, as_of, value, n, low, high, "
                         "origin) VALUES (?, ?, ?, 'manual', ?, ?, NULL, NULL, NULL, 'manual')",
                         (sec, kd["id"], _iso(pend), _iso(_today()), v))
    return {"ok": True, "deleted": 0, "rows": _manual_rows(sec, kind, kd["id"])}
