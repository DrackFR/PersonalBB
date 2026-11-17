"""WIRP: policy-rate path implied by futures — Copom (DI1) and FOMC (30-day fed funds futures).

Brazil: the overnight CDI is taken as a step function that moves only on Copom effective dates (the
business day after each decision) and is bootstrapped from B3 DI1 settlement rates (DU/252):
  (1 + R_v)^(DU_v/252) = Π_windows (1 + r_k)^(len_k/252)
starting from today's CDI (SGS 4389). Each meeting is solved with the last DI1 maturity before the next
meeting (the longest window priced only by that decision). When two or more meetings fall between DI1
maturities, equal steps across them are assumed (flagged "grouped"). Implied Selic target = implied CDI +
today's Selic − CDI spread. No term/risk premium adjustment — the DI1 curve carries one, so far meetings
read high. Only liquid maturities are used (session volume ≥ 5% of the most traded one): B3 sets the
settlement of untraded months by its own methodology, and a meeting solved on one of those reads noisy.
Compared with the Focus median Selic per meeting.

US: CME 30-day fed funds futures (ZQ<month><yy>.CBT via brapi, delayed) settle to 100 − the month's average
effective fed funds rate (EFFR). For a month with an FOMC decision on day d of N days (new rate from d+1):
  avg = d/N · r_start + (N−d)/N · r_end
r_start = the previous month's end rate, re-anchored to the contract average whenever a month has no
meeting; the first anchor is today's EFFR (FRED DFF, needs the key; otherwise the current month's
contract). When fewer than 10 days follow the decision and the next month has no meeting, r_end = the
next month's average (CME FedWatch's convention). Implied target midpoint = today's midpoint (FRED
DFEDTARU/DFEDTARL) + the cumulative implied change.

Probabilities (both): the implied change Δ is split between the two adjacent multiples of 25 bp
that bracket it, linearly (e.g. −37 bp → 52% −25 bp / 48% −50 bp). This is the standard market shorthand,
not a full probability distribution: it ignores risk premia and outcomes outside the bracket.
"""

import calendar
import math
import urllib.parse
from datetime import date, timedelta

from . import config, econcal, focus, futures, store
from .calendar_br import business_days, is_business_day
from .kvcache import cached
from .net import SourceError, get_json, now_iso
from .sources import bcb, brapi_futures, fed, fred

STEP_BP = 25.0
TAIL_DU = 63            # last known meeting: DI1 maturities up to ~3 months after it
MIN_SPAN = 5            # a maturity fewer DU than this after a meeting cannot price it alone
LIQ_SHARE = 0.05        # DI1 vertices used: session volume ≥ 5% of the most traded maturity
ZQ_MONTHS = 15          # current month + 14
ZQ_TTL = 300
NEXT_MONTH_DAYS = 10    # fewer days than this after the decision → use the next month's contract


# ------------------------------------------------------------------ shared

def bracket(delta_bp: float, step: float = STEP_BP) -> dict:
    """Linear split of an implied change between the two adjacent multiples of `step` bp."""
    d = round(delta_bp, 6)
    lo = math.floor(d / step) * step
    p_hi = (d - lo) / step
    return {"lo": lo, "hi": lo + step, "p_lo": 1 - p_hi, "p_hi": p_hi}


def _lf(rate: float, du: float) -> float:
    """Log capitalisation factor of `rate` (fraction a.a., 252) over `du` business days."""
    return math.log1p(rate) * du / 252


# ------------------------------------------------------------------ Brazil (DI1)

def copom_path(r0: float, vertices: list[tuple[int, float]], meetings: list[int], tail: int = TAIL_DU,
               min_span: int = MIN_SPAN) -> list[dict]:
    """Bootstrap the CDI after each meeting.

    r0: CDI on the curve's session (fraction); vertices: (DU, settlement rate) sorted by DU; meetings: DU
    from the session to each effective date, increasing and > 0. Returns one dict per meeting:
    {rate, vertex_du, span, grouped} (rate None when no DI1 maturity prices it).
    """
    vs = sorted((d, r) for d, r in vertices if d > 0 and r is not None)
    n = len(meetings)
    rates: list[float] = []
    out: list[dict] = []

    def base(k: int) -> float:  # log factor from the session to meeting k's effective date
        lf, prev_du, prev_r = 0.0, 0, r0
        for i in range(k):
            lf += _lf(prev_r, meetings[i] - prev_du)
            prev_du, prev_r = meetings[i], rates[i]
        return lf + _lf(prev_r, meetings[k] - prev_du)

    k = 0
    while k < n:
        j, cand = k, []
        while True:
            hi = meetings[j + 1] if j + 1 < n else meetings[j] + tail
            cand = [v for v in vs if meetings[j] + min_span <= v[0] <= hi]
            if cand or j + 1 >= n:
                break
            j += 1
        if not cand:
            out += [{"rate": None, "vertex_du": None, "span": None, "grouped": False} for _ in range(k, n)]
            break
        vdu, vrate = cand[-1]
        need = _lf(vrate, vdu) - base(k)
        prev = rates[-1] if rates else r0
        if j == k:
            r = math.expm1(need * 252 / (vdu - meetings[k]))
            rates.append(r)
            out.append({"rate": r, "vertex_du": vdu, "span": vdu - meetings[k], "grouped": False})
        else:
            def gap(s: float) -> float:
                lf = sum(_lf(prev + (i - k + 1) * s, meetings[i + 1] - meetings[i]) for i in range(k, j))
                return lf + _lf(prev + (j - k + 1) * s, vdu - meetings[j]) - need
            lo, hi_s = -0.05, 0.05  # ±500 bp per meeting
            for _ in range(80):
                mid = (lo + hi_s) / 2
                lo, hi_s = (mid, hi_s) if gap(mid) < 0 else (lo, mid)
            s = (lo + hi_s) / 2
            for i in range(k, j + 1):
                rates.append(prev + (i - k + 1) * s)
                out.append({"rate": rates[-1], "vertex_du": vdu, "span": vdu - meetings[i], "grouped": True})
        k = j + 1
    return out


def _next_bd(d: date) -> date:
    d += timedelta(days=1)
    while not is_business_day(d):
        d += timedelta(days=1)
    return d


def _on_or_before(obs: list[dict], day: str) -> dict | None:
    pts = [o for o in obs if o.get("value") is not None and o["date"] <= day]
    return pts[-1] if pts else None


def liquid(rows: list[dict], share: float = LIQ_SHARE) -> list[dict]:
    """DI1 rows whose session volume is at least `share` of the largest (all rows when volume is unknown)."""
    top = max((r.get("volume") or 0 for r in rows), default=0)
    return [r for r in rows if (r.get("volume") or 0) >= share * top] if top > 0 else rows


def br_path(session: date, di_rows: list[dict], cdi: float, selic: float | None, calendars: list[dict],
            focus_meetings: list[dict], today: date) -> dict:
    """Implied path per upcoming Copom meeting (pure: all inputs given). cdi/selic in % a.a."""
    meets = []
    for cal in calendars:
        for i, (d1, d2) in enumerate(cal["meetings"], start=1):
            d2d = date.fromisoformat(d2)
            if d2d >= session:
                eff = _next_bd(d2d)
                meets.append({"key": f"R{i}/{cal['year']}", "start": d1, "decision": d2, "effective": eff.isoformat(),
                              "du": business_days(session, eff), "decided": d2d < today})
    meets.sort(key=lambda m: m["decision"])
    rows = sorted((r for r in di_rows if r.get("du") and r["du"] > 0 and r.get("rate") is not None), key=lambda r: r["du"])
    used = liquid(rows)
    by_du = {r["du"]: r for r in used}
    sol = copom_path(cdi / 100, [(r["du"], r["rate"]) for r in used], [m["du"] for m in meets])
    spread = (selic - cdi) if selic is not None else 0.0
    fmed = {m["meeting"]: m for m in focus_meetings}
    out, prev = [], cdi / 100
    for m, s in zip(meets, sol):
        if s["rate"] is None:
            out.append({**m, "cdi": None, "selic": None})
            continue
        delta = (s["rate"] - prev) * 1e4
        selic_impl = s["rate"] * 100 + spread
        f = fmed.get(m["key"])
        out.append({**m, "cdi": s["rate"] * 100, "selic": selic_impl, "delta_bp": delta, "cum_bp": (s["rate"] - cdi / 100) * 1e4,
                    "probs": bracket(delta), "vertex": by_du[s["vertex_du"]]["symbol"], "vertex_du": s["vertex_du"], "span_du": s["span"],
                    "grouped": s["grouped"], "focus": f["median"] if f else None, "focus_resp": f["resp"] if f else None,
                    "vs_focus_bp": (selic_impl - f["median"]) * 100 if f else None})
        prev = s["rate"]
    first = rows[0] if rows else None
    return {"session": session.isoformat(), "cdi": cdi, "selic": selic, "spread": spread, "meetings": out,
            "first_vertex": {"symbol": first["symbol"], "du": first["du"], "rate": first["rate"] * 100} if first else None,
            "vertices": [{"symbol": r["symbol"], "expiry": r["expiry"], "du": r["du"], "rate": r["rate"] * 100, "volume": r.get("volume"),
                          "used": r in used} for r in rows[:24]]}


def h_br(q) -> dict:
    today = date.today()
    ts = brapi_futures.term_structure("DI1", force=q.get("refresh") == "1")
    board = futures.board("DI1", ts["contracts"])
    session = date.fromisoformat(board["session"])
    store.db()
    cdi_s, selic_s = bcb.series("4389", 1), bcb.series("432", 1)
    cdi = _on_or_before(cdi_s["obs"], session.isoformat())
    selic = _on_or_before(selic_s["obs"], session.isoformat())
    if not cdi:
        _why = f": {cdi_s['error']}" if cdi_s.get("error") else ""
        raise SourceError(bcb.SOURCE, f"CDI (SGS 4389) indisponível{_why} / CDI (SGS 4389) unavailable{_why}")
    cals, cal_ing, cal_stale = cached("cal:copom", econcal.WEEK, econcal._copom_calendars)
    try:
        fc = focus.h_copom({})
        fmeet, fdate = fc.get("meetings") or [], fc.get("date")
    except (SourceError, LookupError, ValueError):
        fmeet, fdate = [], None
    out = br_path(session, [r for r in board["rows"] if not r.get("expired")], cdi["value"], selic and selic["value"], cals, fmeet, today)
    return {"region": "BR", **out, "cdi_date": cdi["date"], "focus_date": fdate,
            "sources": {"DI1": {"source": ts["source"], "ingested_at": ts.get("ingested_at"), "stale": ts.get("stale")},
                        "Copom": {"source": "BCB (calendário do Copom)", "ingested_at": cal_ing, "stale": cal_stale},
                        "CDI/Selic": {"source": bcb.SOURCE, "ingested_at": cdi_s.get("ingested_at"), "stale": cdi_s.get("stale")}},
            "source": ts["source"], "ingested_at": ts.get("ingested_at"), "stale": bool(ts.get("stale")), "fetched_at": now_iso(),
            "method": "bootstrap DI1 (DU/252), CDI em degraus nas datas de efetivação do Copom"}


# ------------------------------------------------------------------ US (fed funds futures)

def zq_symbol(y: int, m: int) -> str:
    return f"ZQ{futures.MONTH_CODES[m - 1]}{y % 100:02d}.CBT"


def _months(start: date, n: int) -> list[tuple[int, int]]:
    y, m, out = start.year, start.month, []
    for _ in range(n):
        out.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def fed_path(today: date, r0: float, avg: dict[tuple[int, int], float], meetings: list[date]) -> list[dict]:
    """Implied EFFR after each FOMC decision in the months that have a contract (see module docstring).

    avg: (year, month) → implied average EFFR in % (100 − price); meetings: decision days (statement day).
    """
    months = sorted(avg)
    mtg = {(d.year, d.month): d for d in meetings}
    start, out = r0, []
    for i, ym in enumerate(months):
        a = avg[ym]
        d = mtg.get(ym)
        if d is None:
            start = a  # no decision this month: the contract itself is the month's rate
            continue
        if d < today:
            start = r0  # decided earlier this month: today's EFFR already has it
            continue
        n = calendar.monthrange(*ym)[1]
        after = n - d.day
        nxt = months[i + 1] if i + 1 < len(months) else None
        nxt_free = nxt is not None and nxt not in mtg and nxt == (ym[0] + (ym[1] == 12), ym[1] % 12 + 1)
        if after < NEXT_MONTH_DAYS and nxt_free:
            end, method, sym = avg[nxt], "next", zq_symbol(*nxt)
        elif after > 0:
            end, method, sym = (a - start * d.day / n) / (after / n), "same", zq_symbol(*ym)
        else:
            out.append({"decision": d.isoformat(), "start_rate": start, "rate": None, "method": None, "contract": None})
            continue
        delta = (end - start) * 100
        out.append({"decision": d.isoformat(), "start_rate": start, "rate": end, "delta_bp": delta, "cum_bp": (end - r0) * 100,
                    "probs": bracket(delta), "method": method, "contract": sym, "today": d == today})
        start = end
    return out


def zq_quotes(today: date) -> dict:
    syms = [zq_symbol(y, m) for y, m in _months(today, ZQ_MONTHS)]

    def fetch():
        tok = {"token": config.BRAPI_TOKEN} if config.BRAPI_TOKEN else {}
        d = get_json(f"https://brapi.dev/api/quote/{urllib.parse.quote(','.join(syms), safe=',')}?{urllib.parse.urlencode(tok)}", "brapi")
        return {r["symbol"]: {"price": r.get("regularMarketPrice"), "prev": r.get("regularMarketPreviousClose"),
                              "volume": r.get("regularMarketVolume"), "time": r.get("regularMarketTime")}
                for r in d.get("results") or [] if r.get("symbol")}

    return cached(f"wirp:zq:{today:%Y%m}", ZQ_TTL, fetch)


def _fred_last(sid: str) -> dict | None:
    s = fred.series(sid, 1)
    return _on_or_before(s["obs"], date.today().isoformat())


def h_us(q) -> dict:
    today = date.today()
    if not config.BRAPI_TOKEN:
        raise LookupError("brapi token ausente (defina BRAPI_TOKEN em SOURCES): futuros de fed funds exigem o plano pago / brapi token missing (set BRAPI_TOKEN in SOURCES): fed funds futures require the paid plan")
    quotes, q_ing, q_stale = zq_quotes(today)
    contracts, avg = [], {}
    for y, m in _months(today, ZQ_MONTHS):
        sym = zq_symbol(y, m)
        qq = quotes.get(sym)
        if not qq or qq.get("price") is None:
            break  # strip ends at the first missing month (no gaps in the chain)
        avg[(y, m)] = 100 - qq["price"]
        contracts.append({"month": f"{y}-{m:02d}", "symbol": sym, **qq, "implied": 100 - qq["price"],
                          "chg_bp": (qq["prev"] - qq["price"]) * 100 if qq.get("prev") is not None else None})
    if not avg:
        raise LookupError("brapi: nenhum contrato de fed funds (ZQ) cotado / brapi: no fed funds (ZQ) contract quoted")
    mts, m_ing, m_stale = cached("cal:fomc", econcal.WEEK, fed.meetings)
    meetings = [date.fromisoformat(m["end"]) for m in mts]
    sep = {m["end"]: m["sep"] for m in mts}
    errors: dict[str, str] = {}
    effr = target_hi = target_lo = None
    if config.FRED_API_KEY:
        store.db()
        try:
            effr, target_hi, target_lo = _fred_last("DFF"), _fred_last("DFEDTARU"), _fred_last("DFEDTARL")
        except SourceError as e:
            errors["FRED"] = str(e)
    else:
        errors["FRED"] = "FRED_API_KEY ausente — âncora = contrato do mês corrente; sem faixa-alvo"
    first = min(avg)
    r0, anchor = (effr["value"], "EFFR (FRED DFF)") if effr else (avg[first], f"{zq_symbol(*first)} (contrato do mês)")
    path = fed_path(today, r0, avg, [d for d in meetings if (d.year, d.month) >= first])
    mid = (target_hi["value"] + target_lo["value"]) / 2 if target_hi and target_lo else None
    for p in path:
        p["sep"] = sep.get(p["decision"], False)
        p["implied_mid"] = mid + p["cum_bp"] / 100 if mid is not None and p.get("rate") is not None else None
    for c in contracts:
        c["meeting"] = next((d.isoformat() for d in meetings if f"{d.year}-{d.month:02d}" == c["month"]), None)
    return {"region": "US", "anchor": anchor, "r0": r0, "effr": effr, "target": {"lo": target_lo and target_lo["value"],
            "hi": target_hi and target_hi["value"], "date": target_hi and target_hi["date"]} if target_hi else None,
            "meetings": path, "contracts": contracts, "errors": errors, "source": "brapi (CME ZQ, atraso de minutos)",
            "ingested_at": q_ing, "stale": q_stale, "calendar": {"source": fed.SOURCE, "ingested_at": m_ing, "stale": m_stale},
            "fetched_at": now_iso(), "method": "FedWatch simplificado (média mensal, 25 bp)"}


def h_wirp(q, region):
    region = region.upper()
    if region == "BR":
        return h_br(q)
    if region == "US":
        return h_us(q)
    raise ValueError("região: BR ou US / region: BR or US")


ROUTES_GET = [(r"^/api/wirp/([A-Za-z]{2})$", h_wirp)]
