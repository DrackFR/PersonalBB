"""B3 futures (FUT): contract calendar, DI1 rate/PU maths, DI curve, generic roll.

Contract codes are {ROOT}{MONTH}{YY} (DI1F27 = DI1, January 2027) with B3 month
letters F G H J K M N Q U V X Z = Jan…Dec.

Expiry rules (checked against brapi's expirationDate for every listed contract
on 2026-10-27; "inferred" where no live contract confirmed it):
  DI1, DOL      first business day of the contract month (verified)
  WDO, DDI      same as DOL (inferred: same B3 FX/cupom calendar)
  IND, WIN      Wednesday closest to the 15th of even months (verified); if that
                Wednesday is a holiday, the next business day (inferred)
Last trading day: the session before expiry for DI1/DOL/WDO/DDI (verified on
DI1/DOL), expiry day itself for IND/WIN (verified). B3 holds no session on
the year's last business day (verified: brapi lastTradeDate DI1F29 ->
2028-12-28, DI1F34 -> 2033-12-29) nor on Dec 24 (inferred), although both
count as business days (DU). Roots without a rule use brapi's dates only.

DI1 (verified against brapi settlements: DU counted from the session date,
inclusive, to expiry, exclusive, on the national calendar):
  PU   = 100 000 / (1 + i)^(DU/252)
  DV01 = PU × (DU/252) / (1 + i) × 0,0001   (R$ per contract per bp; multiplier 1)
  fwd(a→b) = ((1+i_b)^(DU_b/252) / (1+i_a)^(DU_a/252))^(252/(DU_b−DU_a)) − 1
Curve: vertices = settlement rates; flat-forward between vertices (constant
forward rate, i.e. log-linear discount factors); before the first vertex the
first rate is held flat; no extrapolation beyond the last vertex.

Generic series (C1, C2…): C1 on a given session is the first contract whose
roll session (last trade − roll_days trading days) has not passed. roll_days
per root is a convention, not a B3 rule (DI1 0, DOL/WDO/IND/WIN 3), overridable
with roll=. Stitched series are not back-adjusted at rolls.

Routes are exposed via ROUTES_GET for app.py to mount.
"""

import re
from datetime import date, timedelta

from . import config
from .calendar_br import business_days, is_business_day
from . import brapifirst
from .sources import brapi_futures, brapi_futopts

MONTH_CODES = "FGHJKMNQUVXZ"
_SYMBOL = re.compile(r"^([A-Z0-9]{3})([FGHJKMNQUVXZ])(\d{2})$")
_ROOT = re.compile(r"^[A-Z0-9]{3}$")

ALL_MONTHS = tuple(range(1, 13))
EVEN_MONTHS = (2, 4, 6, 8, 10, 12)

# root -> expiry rule, listing cycle of near contracts, last-trade rule, roll convention, verified?
RULES = {
    "DI1": {"expiry": "first_bd", "months": ALL_MONTHS, "last_trade": "bd_before", "roll_days": 0, "verified": True},
    "DOL": {"expiry": "first_bd", "months": ALL_MONTHS, "last_trade": "bd_before", "roll_days": 3, "verified": True},
    "WDO": {"expiry": "first_bd", "months": ALL_MONTHS, "last_trade": "bd_before", "roll_days": 3, "verified": False},
    "DDI": {"expiry": "first_bd", "months": ALL_MONTHS, "last_trade": "bd_before", "roll_days": 0, "verified": False},
    "IND": {"expiry": "wed15", "months": EVEN_MONTHS, "last_trade": "expiry", "roll_days": 3, "verified": True},
    "WIN": {"expiry": "wed15", "months": EVEN_MONTHS, "last_trade": "expiry", "roll_days": 3, "verified": True},
}
RULE_TEXT = {
    "first_bd": ("1º dia útil do mês de vencimento", "first business day of the contract month"),
    "wed15": ("quarta-feira mais próxima do dia 15 (meses pares)", "Wednesday closest to the 15th (even months)"),
}
# Roots offered as chips in the UI (brapi lists many more; any 3-character root is accepted).
ROOTS = [
    ("DI1", "DI de um dia", "One-day interbank deposit (DI)", "rate"),
    ("DAP", "Cupom de IPCA", "IPCA coupon", "rate"),
    ("DDI", "Cupom cambial", "FX coupon", "rate"),
    ("DOL", "Dólar comercial", "US dollar", "price"),
    ("WDO", "Mini dólar", "Mini US dollar", "price"),
    ("IND", "Ibovespa", "Ibovespa", "price"),
    ("WIN", "Mini Ibovespa", "Mini Ibovespa", "price"),
    ("BGI", "Boi gordo", "Live cattle", "price"),
    ("CCM", "Milho", "Corn", "price"),
    ("ICF", "Café arábica", "Arabica coffee", "price"),
    ("SJC", "Soja", "Soybean", "price"),
]
CURVE_ROOTS = {"DI1"}          # 252-day exponential compounding; DAP/DDI use other conventions
GENERIC_MAX_CONTRACTS = 16     # brapi history calls for one stitched generic series
LIMITS = [
    ("brapi Pro: dados de fim de dia (atualizados à noite); histórico de ~1 ano por contrato — o histórico local "
     "cresce a cada consulta.", "brapi Pro: end-of-day data (refreshed nightly); ~1 year of history per contract — "
     "the local history grows with each query."),
    ("Contratos em aberto e abertura não são fornecidos pela brapi.",
     "Open interest and opening price are not provided by brapi."),
    ("Var. % é a oscilação informada pela brapi (unidade não documentada para contratos de taxa); "
     "Δ bp vem da sessão anterior guardada localmente.",
     "Chg % is brapi's oscillation (unit undocumented for rate contracts); Δ bp comes from the previous "
     "session stored locally."),
]


# ------------------------------------------------------------------ codes & calendar

def month_code(month: int) -> str:
    if not 1 <= month <= 12:
        raise ValueError(f"mês inválido: {month} / invalid month: {month}")
    return MONTH_CODES[month - 1]


def code_month(code: str) -> int:
    i = MONTH_CODES.find(code.upper()) if len(code) == 1 else -1
    if i < 0:
        raise ValueError(f"código de mês B3 inválido: {code} / invalid B3 month code: {code}")
    return i + 1


def symbol(root: str, year: int, month: int) -> str:
    return f"{root.upper()}{month_code(month)}{year % 100:02d}"


def parse_symbol(sym: str) -> tuple[str, int, int]:
    """DI1F27 -> ("DI1", 2027, 1). Two-digit years are 2000-based."""
    m = _SYMBOL.match(sym.upper().strip())
    if not m:
        raise ValueError(f"código de contrato inválido: {sym} (esperado RAIZ+MÊS+AA, ex.: DI1F27) / invalid contract code: {sym} (expected ROOT+MONTH+YY, e.g. DI1F27)")
    return m.group(1), 2000 + int(m.group(3)), code_month(m.group(2))


def _last_business_day_of_year(year: int) -> date:
    d = date(year, 12, 31)
    while not is_business_day(d):
        d -= timedelta(days=1)
    return d


# São Paulo municipal and state holidays on which B3 did not trade although they are national business days (DU and
# CDI unaffected). Explicit dates, not a rule: only the days confirmed by B3's own records are listed, 1998-2021
# (corpus cases OFF-B3-SP-CLOSURES, OFF-B3-SP-CLOSURES-2010-2018 and OFF-B3-CLOSURES-1998-2009, C10-B2; the tests
# require this set to equal the dates backed by a stored official row). 1998-2018: no quotes in B3's COTAHIST files
# (before the 2008 merger these are Bovespa's cash-equity sessions; BM&F's own calendar is not in those files), and
# named in the exchange's calendar of the year from 2011 on (2014-06-12 is the municipal holiday of the World Cup
# opening); 2019 and 2021: B3's calendars. The set also holds the two other closed national business days found:
# Holy Thursday of 1998 and 1999 (1998-04-09, 1999-04-01). 20 Nov was a session until 2003 (a weekend in 2004-2005).
# In 2020 B3 traded on 9 Jul and 20 Nov (the city moved its holidays), from 2022 it trades on all of them, and years
# before 1998 are not listed: the files of 1994-1997 show other closures (Ash Wednesday, election days) and were not
# compared.
SP_CLOSURES = frozenset(date.fromisoformat(s) for s in (
    "1998-04-09", "1998-07-09", "1999-01-25", "1999-04-01", "1999-07-09", "2000-01-25", "2001-01-25", "2001-07-09",
    "2002-01-25", "2002-07-09", "2003-07-09", "2004-07-09", "2005-01-25", "2006-01-25", "2006-11-20", "2007-01-25",
    "2007-07-09", "2007-11-20", "2008-01-25", "2008-07-09", "2008-11-20", "2009-07-09", "2009-11-20",
    "2010-01-25", "2010-07-09", "2011-01-25", "2012-01-25", "2012-07-09", "2012-11-20", "2013-01-25", "2013-07-09",
    "2013-11-20", "2014-06-12", "2014-07-09", "2014-11-20", "2015-07-09", "2015-11-20", "2016-01-25", "2017-01-25",
    "2017-11-20", "2018-01-25", "2018-07-09", "2018-11-20",
    "2019-01-25", "2019-07-09", "2019-11-20", "2021-01-25", "2021-07-09"))

# The first day from which is_trading_day is the exchange's session calendar. A documented limit, not a behaviour:
# nothing reads it to change an answer. Before 1998 the exchange's own quote files (COTAHIST, 1986-1997; corpus case
# OFF-B3-SESSIONS-BEFORE-1998) disagree with the rule below in every year: Ash Wednesday and Holy Thursday closed,
# election days and bank holidays (1 Feb 1991, 1 Jul 1994), and until 1990 national holidays observed on other days
# (sessions on dates the calendar has as holidays), which a set of closures cannot express. Before the 2008 merger
# the comparison is with Bovespa's cash-equity sessions only (BM&F's own calendar was not retrieved).
SESSIONS_VALID_FROM = date(1998, 1, 1)


def is_trading_day(d: date) -> bool:
    """B3 session: business day except Dec 24, the year's last business day (no trading, still DU) and the listed
    São Paulo closures of 1998-2021. Checked against the exchange's records from SESSIONS_VALID_FROM (1998-01-01) on;
    for earlier dates the same rule answers, but it was not the exchange's calendar."""
    return (is_business_day(d) and (d.month, d.day) != (12, 24) and d != _last_business_day_of_year(d.year)
            and d not in SP_CLOSURES)


def add_trading_days(d: date, n: int) -> date:
    """Move n B3 sessions forward (n > 0) or back (n < 0)."""
    step = 1 if n >= 0 else -1
    n = abs(n)
    while n > 0:
        d += timedelta(days=step)
        if is_trading_day(d):
            n -= 1
    return d


def first_business_day(year: int, month: int) -> date:
    d = date(year, month, 1)
    while not is_business_day(d):
        d += timedelta(days=1)
    return d


def wednesday_near_15(year: int, month: int) -> date:
    d = date(year, month, 15)
    d += timedelta(days=(2 - d.weekday() + 3) % 7 - 3)  # nearest Wednesday (Mon..Sun -> −3..+3)
    while not is_business_day(d):
        d += timedelta(days=1)
    return d


def expiry(root: str, year: int, month: int) -> date | None:
    """Rule-based expiry, or None for roots without a known rule."""
    rule = RULES.get(root.upper())
    if not rule:
        return None
    return first_business_day(year, month) if rule["expiry"] == "first_bd" else wednesday_near_15(year, month)


def expiry_for(sym: str) -> date | None:
    return expiry(*parse_symbol(sym))


def last_trade_for(sym: str) -> date | None:
    root = parse_symbol(sym)[0]
    exp = expiry_for(sym)
    if exp is None:
        return None
    if RULES[root]["last_trade"] == "expiry":
        return exp if is_trading_day(exp) else add_trading_days(exp, -1)
    return add_trading_days(exp, -1)


def du(start: date, end: date) -> int:
    """Business days in [start, end) — DU/252 convention."""
    return business_days(start, end)


def describe_rule(root: str) -> dict | None:
    rule = RULES.get(root.upper())
    if not rule:
        return None
    pt, en = RULE_TEXT[rule["expiry"]]
    return {"expiry": rule["expiry"], "pt": pt, "en": en, "verified": rule["verified"],
            "roll_days": rule["roll_days"], "months": list(rule["months"])}


# ------------------------------------------------------------------ DI1 maths

def pu_from_rate(rate: float, days: int) -> float:
    """DI1 unit price: 100 000 / (1+i)^(DU/252); rate as a fraction."""
    return 100000.0 / (1 + rate) ** (days / 252)


def rate_from_pu(pu: float, days: int) -> float:
    if days <= 0 or pu <= 0:
        raise ValueError("DU e PU devem ser positivos / DU and PU must be positive")
    return (100000.0 / pu) ** (252 / days) - 1


def dv01(rate: float, days: int, multiplier: float = 1.0) -> float:
    """R$ change per contract for a 1 bp move: |dPU/di| × 0,0001 (analytic)."""
    return pu_from_rate(rate, days) * (days / 252) / (1 + rate) * 1e-4 * multiplier


def forward_rate(du1: int, r1: float, du2: int, r2: float) -> float:
    """Implied rate between two vertices (DU/252 compounding)."""
    if du2 <= du1:
        raise ValueError("vértices fora de ordem / vertices out of order")
    f1 = (1 + r1) ** (du1 / 252)
    f2 = (1 + r2) ** (du2 / 252)
    return (f2 / f1) ** (252 / (du2 - du1)) - 1


def interp_flat_forward(vertices: list[tuple[int, float]], days: int) -> float | None:
    """Rate at `days` on a curve of (DU, rate) vertices sorted by DU, flat-forward."""
    if not vertices or days <= 0:
        return None
    if days <= vertices[0][0]:
        return vertices[0][1]
    for (d1, r1), (d2, r2) in zip(vertices, vertices[1:]):
        if days <= d2:
            f = forward_rate(d1, r1, d2, r2)
            factor = (1 + r1) ** (d1 / 252) * (1 + f) ** ((days - d1) / 252)
            return factor ** (252 / days) - 1
    return None  # no extrapolation past the last vertex


def di_curve(rows: list[dict], step: int = 10) -> dict:
    """Term structure from DI1 rows (du, rate): vertices with forwards + a flat-forward grid."""
    pts = {}
    for r in rows:
        if r.get("du") and r["du"] > 0 and r.get("rate") is not None and r["du"] not in pts:
            pts[r["du"]] = r
    vs = [pts[k] for k in sorted(pts)]
    vertices, prev = [], None
    for r in vs:
        fwd = forward_rate(prev["du"], prev["rate"], r["du"], r["rate"]) if prev else r["rate"]
        vertices.append({"symbol": r["symbol"], "expiry": r["expiry"], "du": r["du"], "rate": r["rate"],
                         "forward": fwd, "forward_from_du": prev["du"] if prev else 0})
        prev = r
    pairs = [(v["du"], v["rate"]) for v in vertices]
    grid = []
    if pairs:
        for d in list(range(step, pairs[-1][0], step)) + [pairs[-1][0]]:
            grid.append({"du": d, "rate": interp_flat_forward(pairs, d)})
    return {"vertices": vertices, "grid": grid, "method": "flat-forward (DU/252)",
            "rate_basis": "settlement rate (taxa de ajuste)"}


# ------------------------------------------------------------------ roll / generic

def roll_session(last_trade: date, roll_days: int) -> date:
    """Last session on which the generic still holds this contract."""
    return add_trading_days(last_trade, -roll_days) if roll_days else last_trade


def _last_trade(c: dict) -> date | None:
    if c.get("last_trade"):
        return date.fromisoformat(c["last_trade"])
    try:
        return last_trade_for(c["symbol"])
    except ValueError:
        return date.fromisoformat(c["expiry"]) if c.get("expiry") else None


def generic(contracts: list[dict], on: date, roll_days: int, n: int = 1) -> dict | None:
    """The n-th generic contract on session `on` and when it rolls.

    contracts: dicts with symbol and last_trade (or expiry / a rule). Returns
    {"symbol", "index", "roll_last", "roll_date"} where roll_date is the first
    session on the next contract.
    """
    chain = sorted((c for c in contracts if _last_trade(c)), key=lambda c: (_last_trade(c), c["symbol"]))
    for i, c in enumerate(chain):
        last = roll_session(_last_trade(c), roll_days)
        if last >= on:
            j = i + n - 1
            if j >= len(chain):
                return None
            g = chain[j]
            g_last = roll_session(_last_trade(g), roll_days)
            return {"symbol": g["symbol"], "index": j, "roll_last": g_last.isoformat(),
                    "roll_date": add_trading_days(g_last, 1).isoformat()}
    return None


def rule_chain(root: str, start: date, end: date) -> list[dict]:
    """Rule-listed contracts (near cycle) with last trade in [start, end]."""
    rule = RULES.get(root.upper())
    if not rule:
        raise LookupError(f"série genérica exige regra de vencimento conhecida ({', '.join(RULES)}) / generic series requires a known expiry rule ({', '.join(RULES)})")
    out = []
    y, m = start.year, start.month
    while date(y, m, 1) <= end + timedelta(days=62):
        if m in rule["months"]:
            s = symbol(root, y, m)
            lt = last_trade_for(s)
            if start <= lt and lt <= end + timedelta(days=62):
                out.append({"symbol": s, "expiry": expiry_for(s).isoformat(), "last_trade": lt.isoformat()})
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def stitch(chain: list[dict], bars_by_symbol: dict, sessions: list[date], roll_days: int, n: int = 1) -> tuple[list, list]:
    """Generic series: for each session take the bar of the contract that is C<n> on it (no adjustment)."""
    out, segments = [], []
    idx = {s: {b["date"]: b for b in bars} for s, bars in bars_by_symbol.items()}
    for d in sessions:
        g = generic(chain, d, roll_days, n)
        if not g:
            continue
        b = idx.get(g["symbol"], {}).get(d.isoformat())
        if not b:
            continue
        out.append({**b, "contract": g["symbol"]})
        if segments and segments[-1]["symbol"] == g["symbol"]:
            segments[-1]["to"] = d.isoformat()
        else:
            segments.append({"symbol": g["symbol"], "from": d.isoformat(), "to": d.isoformat()})
    return out, segments


# ------------------------------------------------------------------ board

def _rate_fields(c: dict, days: int) -> dict:
    rate = c["settle_rate"] if c.get("settle_rate") is not None else c.get("close")
    if rate is None or days <= 0:
        return {"rate": rate, "pu": c.get("settle"), "dv01": None, "pu_model": None}
    mult = c.get("multiplier") or 1.0
    return {"rate": rate, "pu": c["settle"] if c.get("settle") is not None else pu_from_rate(rate, days),
            "pu_model": pu_from_rate(rate, days), "dv01": dv01(rate, days, mult)}


def board(root: str, contracts: list[dict], roll_days: int | None = None, prev=None) -> dict:
    """Contracts table (+ DU, rule check, DI1 rate/PU/DV01), generic C1/C2 and the DI curve.

    prev(symbol, date_iso) -> previous stored bar or None (for Δ bp); omitted in fixtures mode. Each row's
    `chg_from` is the date of the bar its Δ is measured from (None without a Δ): it may be several sessions
    back when the local history has a gap.
    """
    root = root.upper()
    rule = RULES.get(root)
    roll_days = rule["roll_days"] if roll_days is None and rule else (roll_days or 0)
    sessions = sorted({c["date"] for c in contracts if c.get("date")})
    session = date.fromisoformat(sessions[-1]) if sessions else date.today()
    rows = []
    for c in contracts:
        on = date.fromisoformat(c["date"]) if c.get("date") else session
        exp = date.fromisoformat(c["expiry"]) if c.get("expiry") else None
        days = du(on, exp) if exp else None
        row = {**c, "du": days, "dc": (exp - on).days if exp else None, "expired": exp is not None and exp <= on}
        try:
            rexp = expiry_for(c["symbol"]) if rule else None
        except ValueError:
            rexp = None
        row["expiry_rule"] = rexp.isoformat() if rexp else None
        row["expiry_rule_ok"] = (rexp.isoformat() == c.get("expiry")) if rexp and c.get("expiry") else None
        if c.get("quotation_type") == "rate":
            row.update(_rate_fields(c, days or 0))
            p = prev(c["symbol"], c["date"]) if prev and c.get("date") else None
            pr = p and (p.get("settle_rate") if p.get("settle_rate") is not None else p.get("close"))
            row["chg_bp"] = (row["rate"] - pr) * 1e4 if pr is not None and row.get("rate") is not None else None
            row["chg_from"] = p.get("date") if row["chg_bp"] is not None else None
        else:
            row["notional"] = c["settle"] * c["multiplier"] if c.get("settle") is not None and c.get("multiplier") else None
            p = prev(c["symbol"], c["date"]) if prev and c.get("date") else None
            row["chg"] = c["settle"] - p["settle"] if p and p.get("settle") is not None and c.get("settle") is not None else None
            row["chg_from"] = p.get("date") if row["chg"] is not None else None
        rows.append(row)
    rows.sort(key=lambda r: (r.get("expiry") or "9999", r["symbol"]))
    live = [r for r in rows if not r["expired"]]
    gen = {"roll_days": roll_days, "c1": generic(live, session, roll_days, 1), "c2": generic(live, session, roll_days, 2)}
    curve = di_curve(live) if root in CURVE_ROOTS else None
    return {"root": root, "session": session.isoformat(), "rows": rows, "generic": gen, "curve": curve,
            "rule": describe_rule(root)}


# ------------------------------------------------------------------ history

def _decorate_bars(spec: dict, bars: list[dict]) -> list[dict]:
    """Per-bar DU and, for rate contracts, rate / PU / DV01."""
    exp = date.fromisoformat(spec["expiry"]) if spec.get("expiry") else None
    out = []
    for b in bars:
        row = dict(b)
        if exp and b.get("date"):
            row["du"] = du(date.fromisoformat(b["date"]), exp)
            if spec.get("quotation_type") == "rate":
                row.update(_rate_fields({**b, "multiplier": spec.get("multiplier")}, row["du"]))
        out.append(row)
    return out


def contract_history(sym: str, force: bool = False, asof: date | None = None, *, filters: dict | None = None) -> dict:
    h = brapi_futures.history(sym, force, asof, filters=filters) if filters else brapi_futures.history(sym, force, asof)
    return {**h, "bars": _decorate_bars(h["spec"], h["bars"]), "generic": False}


def generic_history(root: str, n: int = 1, roll_days: int | None = None, force: bool = False,
                    asof: date | None = None) -> dict:
    """C<n> stitched from rule-listed contracts over the last year (one brapi call per contract, cached)."""
    root = root.upper()
    if not 1 <= n <= 4:
        raise ValueError("genérico deve ser C1…C4 / generic must be C1…C4")
    rule = RULES.get(root)
    if not rule:
        raise LookupError(f"série genérica exige regra de vencimento conhecida ({', '.join(RULES)}) / generic series requires a known expiry rule ({', '.join(RULES)})")
    roll_days = rule["roll_days"] if roll_days is None else roll_days
    end = asof or date.today()
    while not is_trading_day(end):
        end -= timedelta(days=1)
    start = end - timedelta(days=365)
    chain = rule_chain(root, start, end + timedelta(days=400))
    sessions = []
    d = start
    while d <= end:
        if is_trading_day(d):
            sessions.append(d)
        d += timedelta(days=1)
    need = []
    for d in sessions:
        g = generic(chain, d, roll_days, n)
        if g and g["symbol"] not in need:
            need.append(g["symbol"])
    need = need[-GENERIC_MAX_CONTRACTS:]
    bars_by, errors, srcs, ings, stale, spec = {}, [], set(), [], False, None
    for s in need:
        try:
            h = brapi_futures.history(s, force, asof)
        except (LookupError, brapi_futures.SourceError) as e:
            errors.append(f"{s}: {e}")
            continue
        bars_by[s] = h["bars"]
        srcs.add(h["source"])
        stale = stale or h["stale"]
        if h.get("ingested_at"):
            ings.append(h["ingested_at"])
        spec = h["spec"]
    if not bars_by:
        _why = f" ({'; '.join(errors)})" if errors else ""
        raise LookupError(f"{root} C{n}: sem histórico{_why} / {root} C{n}: no history{_why}")
    bars, segments = stitch(chain, bars_by, sessions, roll_days, n)
    specs = {c["symbol"]: c for c in chain}
    dec = []
    for b in bars:  # DU / PU against the contract each bar came from
        cs = {**(spec or {}), "expiry": specs[b["contract"]]["expiry"]}
        dec += _decorate_bars(cs, [b])
    return {"symbol": f"{root} C{n}", "root": root, "generic": True, "n": n, "roll_days": roll_days,
            "spec": {**(spec or {}), "symbol": f"{root} C{n}", "expiry": None},
            "bars": dec, "segments": segments, "contracts": need, "errors": errors,
            "source": " + ".join(sorted(srcs)), "ingested_at": min(ings) if ings else None,
            "stale": stale, "fixture": config.MODE == "fixtures",
            "note": "sem ajuste nas rolagens / not back-adjusted at rolls"}


# ------------------------------------------------------------------ routes

def _root_and_focus(token: str) -> tuple[str, str | None]:
    t = token.upper()
    if _SYMBOL.match(t):
        return parse_symbol(t)[0], t
    if not _ROOT.match(t):
        raise ValueError(f"raiz de futuro inválida: {token} (ex.: DI1, DOL, WIN, IND) / invalid futures root: {token} (e.g. DI1, DOL, WIN, IND)")
    return t, None


def _roll(q) -> int | None:
    if q.get("roll") in (None, ""):
        return None
    r = int(q["roll"])
    if not 0 <= r <= 20:
        raise ValueError("roll deve estar entre 0 e 20 pregões / roll must be between 0 and 20 sessions")
    return r


def h_fut(q, token):
    root, focus = _root_and_focus(token)
    ts = brapi_futures.term_structure(root, include_expired=q.get("expired") == "1", force=q.get("refresh") == "1")
    prev = None if ts.get("fixture") else brapi_futures.previous_bar
    out = board(root, ts["contracts"], _roll(q), prev)
    return {**out, "focus": focus, "source": ts["source"], "ingested_at": ts["ingested_at"], "stale": ts["stale"],
            "errors": ts.get("errors", []), "fixture": bool(ts.get("fixture")),
            "roots": [{"root": r, "pt": pt, "en": en, "kind": k} for r, pt, en, k in ROOTS],
            "limits": [{"pt": pt, "en": en} for pt, en in LIMITS]}


def h_fut_history(q, token):
    root, focus = _root_and_focus(token)
    contract = (q.get("contract") or focus or "C1").upper()
    m = re.match(r"^C(\d)$", contract)
    if m:
        return generic_history(root, int(m.group(1)), _roll(q), force=q.get("refresh") == "1")
    if parse_symbol(contract)[0] != root:
        raise ValueError(f"{contract} não pertence a {root} / {contract} does not belong to {root}")
    return contract_history(contract, force=q.get("refresh") == "1", filters=q)


def h_fut_specs(q, token):
    root, _ = _root_and_focus(token)
    return brapi_futures.contract_list(root, include_expired=q.get("expired") == "1", force=q.get("refresh") == "1", filters=q)


ROUTES_GET = [
    (r"^/api/fut/([A-Za-z0-9]+)$", h_fut),
    (r"^/api/fut/([A-Za-z0-9]+)/history$", h_fut_history),
    (r"^/api/fut/([A-Za-z0-9]+)/specs$", h_fut_specs),
]


def _option_handler(path):
    def handle(q):
        return brapi_futopts.query(path, q)
    return handle


def h_quotes(q):
    symbols = list(dict.fromkeys(s.strip().upper() for s in (q.get("symbols") or "").split(",") if s.strip()))
    if not 1 <= len(symbols) <= 20:
        raise ValueError("informe de 1 a 20 contratos")
    roots = sorted({_root_and_focus(symbol)[0] for symbol in symbols})

    def fallback():
        curves = [brapi_futures.term_structure(root) for root in roots]
        rows = [row for curve in curves for row in curve["contracts"] if row["symbol"] in symbols]
        return {"quotes": rows, "source": curves[0]["source"] + " (term structure)"}

    return brapifirst.prefer(lambda: brapi_futures.quotes(symbols), fallback, what="futures quote",
                            usable=lambda out: bool(out["quotes"]), needs_token=False)


def h_contract_specs(q):
    symbols = list(dict.fromkeys(s.strip().upper() for s in (q.get("symbols") or "").split(",") if s.strip()))
    if not 1 <= len(symbols) <= 20:
        raise ValueError("informe de 1 a 20 contratos")
    roots = sorted({_root_and_focus(symbol)[0] for symbol in symbols})
    force = q.get("refresh") == "1"

    def fallback():
        lists = [brapi_futures.contract_list(root, include_expired=True, force=force) for root in roots]
        rows = [row for result in lists for row in result["contracts"] if row["symbol"] in symbols]
        return {"specs": rows, "source": lists[0]["source"] + " (contract list)",
                "stale": any(result["stale"] for result in lists)}

    return brapifirst.prefer(lambda: brapi_futures.specs(symbols, force), fallback, what="futures specs",
                            usable=lambda out: bool(out["specs"]), needs_token=False)


ROUTES_GET += [
    (r"^/api/fut-quotes$", h_quotes),
    (r"^/api/fut-contract-specs$", h_contract_specs),
    *((rf"^/api/fut-options/{path}$", _option_handler(path)) for path in brapi_futopts.ROUTES),
]


def h_derivatives_portfolio(q):
    from . import ledger, options
    from .net import SourceError

    if (q.get("scope") or "").lower() not in ("portfolio", "carteira") and (q.get("tickers") or "").upper() not in ("PORT", "CARTEIRA"):
        raise ValueError("informe scope=portfolio")
    # A short derivative is still an open position. The shared helper lists only positive net quantities.
    longs = brapifirst.portfolio_tickers()
    net: dict[str, float] = {}
    for position in ledger.positions()["positions"]:
        if (position.get("currency") or "BRL").upper() == "BRL":
            ticker = position["ticker"]
            net[ticker] = net.get(ticker, 0.0) + float(position["qty"] or 0)
    tickers = list(dict.fromkeys([*longs, *(ticker for ticker, qty in net.items() if qty < -1e-9)]))
    if not tickers:
        raise ValueError("carteira vazia: nenhuma posicao aberta no LEDGER")
    future_symbols, option_symbols, underlyings, future_roots = [], [], [], set()
    for ticker in tickers:
        if re.fullmatch(r"[A-Z0-9]{3}[FGHJKMNQUVXZ]\d{2}", ticker):
            future_symbols.append(ticker)
            future_roots.add(ticker[:3])
        elif re.fullmatch(r"[A-Z0-9]{3}[FGHJKMNQUVXZ]\d{2}[CP]\d+", ticker) or options.infer_from_symbol(ticker, date.today()):
            option_symbols.append(ticker)
        elif re.fullmatch(r"[A-Z]{4}\d{1,2}", ticker) or ticker == options.fixtures.TICKER:
            underlyings.append(ticker)
    rows, expirations, errors, matched = [], [], [], set()
    equity_targets = {u: {s for s in option_symbols if s[:4] == u[:4]} for u in underlyings}
    future_targets: dict[str, set] = {root: set() for root in future_roots}
    for symbol in option_symbols:
        if any(symbol in held for held in equity_targets.values()):
            continue
        inferred = options.infer_from_symbol(symbol, date.today())
        try:
            history = brapi_futopts.query("historical", {"symbol": symbol})
            root = (history.get("option") or {}).get("underlyingAsset")
            if root:
                future_targets.setdefault(root, set()).add(symbol)
                continue
        except (SourceError, LookupError):
            pass
        if inferred and inferred["expiration"]:
            try:
                history = brapi_futopts.query("historical", {"symbol": symbol,
                                                            "expirationDate": inferred["expiration"]}, future=False)
                u = (history.get("option") or {}).get("underlyingSymbol")
                if u:
                    equity_targets.setdefault(u, set()).add(symbol)
            except (SourceError, LookupError):
                pass
    for future, targets in ((False, equity_targets), (True, future_targets)):
        for u, held in targets.items():
            try:
                if not future and u == options.fixtures.TICKER:
                    dates = options.fixture_market()["expirations"]
                else:
                    dates = brapi_futopts.query("expirations", {"underlying": u}, future=future)["expirations"]
                dates = sorted(dates)
                expirations.append({"underlying": u, "expirations": dates[:3]})
                for expiry in dates:
                    if not held - matched:
                        break
                    params = {"underlying": u, "expirationDate": expiry}
                    chain = brapi_futopts.query("chain", params, future=future)
                    selected = {(r["symbol"], r.get("strike")): dict(r)
                                for r in chain.get("series", []) if r.get("symbol") in held}
                    for route in ("positions", "analytics"):
                        if route == "analytics" and not selected:
                            continue
                        try:
                            answer = brapi_futopts.query(route, {**params, "date": chain.get("date")}, future=future)
                            for row in answer.get(route, []):
                                symbol = row.get("symbol")
                                if symbol not in held:
                                    continue
                                key = (symbol, row.get("strike"))
                                current = selected.setdefault(key, {})
                                fields = {k: v for k, v in row.items() if v is not None and k != "date"}
                                if (current.get("openInterestDate") or "") > (row.get("openInterestDate") or ""):
                                    for field in ("openInterest", "openInterestChange", "openInterestDate"):
                                        fields.pop(field, None)
                                current.update(fields)
                        except (SourceError, LookupError) as err:
                            errors.append({"underlying": u, "error": str(err)})
                    rows.extend(selected.values())
                    matched.update(r["symbol"] for r in selected.values())
            except (SourceError, LookupError) as err:
                errors.append({"underlying": u, "error": str(err)})
    quotes, sources = [], set()
    for i in range(0, len(future_symbols), 20):
        try:
            answer = h_quotes({"symbols": ",".join(future_symbols[i:i + 20])})
            quotes.extend(answer["quotes"])
            sources.add(answer["source"])
            if answer.get("brapi_error"):
                errors.append({"error": answer["brapi_error"]})
        except (SourceError, LookupError) as err:
            errors.append({"error": str(err)})
    return {"scope": "portfolio", "options": rows, "futures": quotes, "expirations": expirations,
            "unresolved": sorted((set(option_symbols) - matched)
                                 | (set(future_symbols) - {r["symbol"] for r in quotes})),
            "errors": errors, "source": " + ".join(sorted(sources | ({brapi_futures.SOURCE} if rows else set())))
            or brapi_futures.SOURCE}


ROUTES_GET += [(r"^/api/derivatives/portfolio$", h_derivatives_portfolio)]
