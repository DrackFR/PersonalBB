"""ERNM: earnings implied move — the cost of the straddle around the next results date vs the moves after past results.

Next results date: ERN (events.h_ern_ticker) — B3: the company's Calendário de Eventos Corporativos (CVM IPE,
"oficial": the date the company scheduled, which it may still change) or an estimate (same period one year earlier +
52 weeks, "estimado", not confirmed); US: Finnhub's earnings calendar (with its bmo/amc hour) or an estimate from the
SEC 8-K item 2.02 dates. `date=` (+ `timing=`) overrides it.

Reaction session (rule, stated in every answer):
  amc (after the close)  base = close of the last session on or before the release date; day 0 = first session AFTER it
  bmo (before the open)  base = close of the last session BEFORE the release date; day 0 = first session on or after it
  dmh (during the session) as bmo; the open gap then precedes the news and is not a reaction
B3: CVM files carry a date, no time, so B3 releases follow ERN's convention — after the close (amc) unless timing=bmo;
each past row also shows the move under the other convention (move_alt) so a before-the-open company stands out. US:
the SEC acceptance time of each 8-K sets amc / bmo / dmh per release (timing= overrides).

Implied move: the first expiry AFTER day 0 (the option lives through the whole reaction session); ATM = the listed strike
nearest the spot with a priced call AND put (no strike interpolation; `straddle_interp` = the straddle linearly
interpolated in strike between the two strikes around the spot, when both have both sides). implied move = straddle /
spot — the market price of the absolute move to that expiry (event + the ordinary days in between; ATM straddle
~ 0.8 x sigma x sqrt(T) x S). Event vol (one session of event variance, Delta = 1/252, IV = ATM IV per expiry):
  pre/post   expiry e0 before day 0 and e1 after:  sigma_e^2 = sigma1^2 T1 - sigma0^2 (T1 - Delta)
  two post   e1 < e2 both after day 0:             sigma_b^2 = (sigma2^2 T2 - sigma1^2 T1) / (T2 - T1),
                                                   sigma_e^2 = sigma1^2 T1 - sigma_b^2 (T1 - Delta)
  the event-day standard deviation sigma_e (a return), expected |move| = sigma_e x sqrt(2/pi) (normal).
The chain must predate the event: when its session is later than the base session (an overdue date, or a before-the-
open release today) the straddle and the event vol are post-event prices, so both are null with the reason.
Historical moves (adjusted daily bars, volcones.ohlc_bars): close-to-close = C(day 0) / C(base) - 1, open gap =
O(day 0) / C(base) - 1, for the last N past releases; stats of |move| (mean, median, percentiles), signed mean, share
up; comparison implied vs realised: ratio and hit ratio = share of past releases whose |close-to-close move| exceeded
today's implied move (and today's event-only expected move). Quotes: OPTA's liquidity fields (OI, session volume,
sessions since the last trade, spread) on both straddle legs; a premium never becomes zero.

Routes are exposed via ROUTES_GET for app.py to mount.
"""

import bisect
import math
import statistics
from datetime import date

from . import events, optstrat

N_DEFAULT, N_MAX = 8, 40
DELTA = 1 / 252
RESULT_KINDS = ("ITR", "DFP", "EARN")
TIMINGS = ("amc", "bmo", "dmh")
MAX_GAP_DAYS = 6       # day 0 more than this many calendar days after the release = a hole in the price data
TIMING_RULE = {
    "amc": ("após o fechamento: base = fechamento do pregão da divulgação (ou o anterior); dia 0 = pregão seguinte",
            "after the close: base = close of the release session (or the one before); day 0 = next session"),
    "bmo": ("antes da abertura: base = fechamento do pregão anterior; dia 0 = o pregão da divulgação",
            "before the open: base = previous session's close; day 0 = the release session"),
    "dmh": ("durante o pregão: base = fechamento do pregão anterior; dia 0 = o pregão da divulgação (o gap de abertura "
            "é anterior à notícia)", "during the session: base = previous close; day 0 = the release session (the "
                                     "opening gap precedes the news)"),
}


def _today() -> date:  # patched in tests
    return date.today()


def _t(pt: str, en: str) -> dict:
    """A text the UI shows: {"pt", "en"} (the UI picks one with t())."""
    return {"pt": pt, "en": en}


# ------------------------------------------------------------------ pure pieces

def align(dates: list[str], opens: list, closes: list, release: str, timing: str) -> dict:
    """Base and day-0 sessions of one release under `timing` and the close-to-close move and open gap (None when the
    sessions are missing). dates ascending; opens/closes aligned with them (None = unknown)."""
    if timing == "amc":
        ib = bisect.bisect_right(dates, release) - 1
        i0 = ib + 1
    else:
        i0 = bisect.bisect_left(dates, release)
        ib = i0 - 1
    out = {"timing": timing, "base_date": dates[ib] if 0 <= ib < len(dates) else None,
           "day0": dates[i0] if 0 <= i0 < len(dates) else None, "close_before": None, "close_after": None,
           "open_after": None, "move": None, "gap": None, "note": None}
    if ib < 0 or i0 >= len(dates):
        out["note"] = (_t("sem pregão antes", "no session before") if ib < 0
                       else _t("dia 0 ainda não negociado", "day 0 not traded yet"))
        return out
    if (date.fromisoformat(dates[i0]) - date.fromisoformat(release)).days > MAX_GAP_DAYS:
        out["note"] = _t("lacuna nos preços após a divulgação", "gap in the prices after the release")
        return out
    cb, ca, oa = closes[ib], closes[i0], opens[i0]
    out.update(close_before=cb, close_after=ca, open_after=oa)
    if cb:
        out["move"] = ca / cb - 1 if ca else None
        out["gap"] = oa / cb - 1 if oa else None
    return out


def percentile(xs: list[float], p: float) -> float | None:
    """Linear interpolation between order statistics (type 7)."""
    s = sorted(xs)
    if not s:
        return None
    k = (len(s) - 1) * p
    lo = math.floor(k)
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def move_stats(xs: list[float]) -> dict:
    a = [abs(x) for x in xs]
    n = len(xs)
    return {"n": n, "mean_abs": sum(a) / n if n else None, "median_abs": statistics.median(a) if n else None,
            "p25_abs": percentile(a, 0.25), "p75_abs": percentile(a, 0.75), "p90_abs": percentile(a, 0.90),
            "max_abs": max(a) if n else None, "mean": sum(xs) / n if n else None,
            "up": sum(1 for x in xs if x > 0) / n if n else None,
            "sd": statistics.stdev(xs) if n >= 2 else None}


def compare(moves: list[float], implied: float | None, event_move: float | None = None) -> dict:
    a = [abs(x) for x in moves]
    n = len(a)
    mean = sum(a) / n if n else None
    out = {"n": n, "implied": implied, "mean_abs": mean, "median_abs": statistics.median(a) if n else None,
           "ratio": implied / mean if implied is not None and mean else None,
           "hit_ratio": sum(1 for x in a if x > implied) / n if n and implied is not None else None,
           "event_move": event_move,
           "ratio_event": event_move / mean if event_move is not None and mean else None,
           "hit_ratio_event": sum(1 for x in a if x > event_move) / n if n and event_move is not None else None}
    return out


def straddle(rows: list[dict], expiry: str, spot: float) -> dict:
    """ATM straddle of one expiry from candidate rows (optstrat._row shape): nearest strike with both sides priced."""
    by: dict[float, dict] = {}
    for r in rows:
        if r["expiry"] != expiry or r["side"] not in ("call", "put") or r["price_used"] is None:
            continue
        by.setdefault(r["strike"], {})[r["side"]] = r
    both = sorted(k for k, v in by.items() if "call" in v and "put" in v)
    out = {"expiry": expiry, "atm_strike": None, "call": None, "put": None, "straddle": None, "implied_move": None,
           "straddle_interp": None, "implied_move_interp": None, "interp_strikes": None, "iv_atm": None,
           "reason": None}
    if not both or not spot:
        out["reason"] = (_t("nenhum strike com call e put com prêmio", "no strike with a priced call and put") if spot
                         else _t("sem preço do ativo", "no underlying price"))
        return out
    K = min(both, key=lambda k: (abs(k - spot), k))
    c, p = by[K]["call"], by[K]["put"]
    st = c["price_used"] + p["price_used"]
    ivs = [x["iv"] for x in (c, p) if x.get("iv")]
    out.update(atm_strike=K, call=c, put=p, straddle=st, implied_move=st / spot,
               iv_atm=sum(ivs) / len(ivs) if ivs else None)
    lo = [k for k in both if k <= spot]
    hi = [k for k in both if k >= spot]
    if lo and hi:
        k1, k2 = lo[-1], hi[0]
        s1 = by[k1]["call"]["price_used"] + by[k1]["put"]["price_used"]
        s2 = by[k2]["call"]["price_used"] + by[k2]["put"]["price_used"]
        si = s1 if k2 == k1 else s1 + (s2 - s1) * (spot - k1) / (k2 - k1)
        out.update(straddle_interp=si, implied_move_interp=si / spot, interp_strikes=[k1, k2])
    return out


def event_vol(sig_a: float | None, T_a: float, sig_b: float | None, T_b: float, a_before: bool,
              delta: float = DELTA) -> dict:
    """Event-day variance from two ATM IVs (T in years on the session clock). a_before: expiry a ends before day 0."""
    out = {"method": "pre_post" if a_before else "two_post", "sigma_event": None, "expected_abs_move": None,
           "base_vol": None, "reason": None}
    if not sig_a or not sig_b or T_a <= 0 or T_b <= 0:
        out["reason"] = _t("IV ATM ou prazo ausente em um dos vencimentos", "ATM IV or term missing on one expiry")
        return out
    if a_before:
        base2 = sig_a * sig_a
        var_e = sig_b * sig_b * T_b - base2 * (T_b - delta)
    else:
        if T_b <= T_a:
            out["reason"] = _t("vencimentos fora de ordem", "expiries out of order")
            return out
        base2 = (sig_b * sig_b * T_b - sig_a * sig_a * T_a) / (T_b - T_a)
        if base2 <= 0:
            out["reason"] = _t("variância de base negativa (estrutura a termo invertida demais)",
                               "negative base variance (term structure too inverted)")
            return out
        var_e = sig_a * sig_a * T_a - base2 * (T_a - delta)
    out["base_vol"] = math.sqrt(base2)
    if var_e <= 0:
        out["reason"] = _t("variância do evento ≤ 0: as IVs não precificam um salto no dia do resultado",
                           "event variance ≤ 0: the IVs price no jump on the results day")
        return out
    se = math.sqrt(var_e)
    out.update(sigma_event=se, expected_abs_move=se * math.sqrt(2 / math.pi))
    return out


def reaction_day(market: str, release: date, timing: str) -> tuple[date, date]:
    """(base session, day 0) of an upcoming release on the market's session calendar."""
    if timing == "amc":
        base = release if optstrat.is_session(market, release) else optstrat.prev_session(market, release)
        return base, optstrat.add_sessions(market, release, 1)
    day0 = release if optstrat.is_session(market, release) else optstrat.add_sessions(market, release, 1)
    return optstrat.prev_session(market, day0), day0


# ------------------------------------------------------------------ data

def _ern(ticker: str, years: int, timing: str | None) -> dict:
    q = {"years": str(years), "days": "200"}
    if timing:
        q["timing"] = timing
    return events.h_ern_ticker(q, ticker)


def next_release(ern: dict, today: date) -> dict | None:
    ups = [e for e in ern.get("upcoming") or [] if e.get("kind") in RESULT_KINDS and e.get("date")]
    if not ups:
        ups = [e for e in ern.get("upcoming") or [] if e.get("kind") == "CALL" and e.get("date")]
    ups = sorted(ups, key=lambda e: e["date"])
    fresh = [e for e in ups if e["date"] >= today.isoformat()]
    return (fresh or ups or [None])[0]


def _bars(ticker: str, errors: list) -> tuple[list, str | None]:
    try:
        from .volcones import ohlc_bars
        return ohlc_bars(ticker)
    except Exception as e:  # noqa: BLE001
        errors.append(f"preços: {e}")
        return [], None


def history_moves(bars: list, releases: list[dict], timing_default: str | None, market: str, n: int,
                  today: date, implied: float | None = None) -> list[dict]:
    """Moves after the last n past releases (newest first)."""
    dates = [b[0] for b in bars]
    opens = [b[1] for b in bars]
    closes = [b[4] for b in bars]
    past = sorted((r for r in releases if r.get("release") and r["release"] < today.isoformat()),
                  key=lambda r: r["release"], reverse=True)[:n]
    out = []
    for r in past:
        tm = r.get("timing") if r.get("timing") in TIMINGS else (timing_default or "amc")
        a = align(dates, opens, closes, r["release"], tm)
        row = {"release": r["release"], "kind": r.get("kind"), "period": r.get("period"), "time": r.get("time"), **a}
        if market == "BR":  # the other convention, to spot a company that releases before the open
            alt = align(dates, opens, closes, r["release"], "bmo" if tm == "amc" else "amc")
            row.update(move_alt=alt["move"], day0_alt=alt["day0"], timing_alt=alt["timing"])
        row["exceeded"] = None if row["move"] is None or implied is None else abs(row["move"]) > implied
        out.append(row)
    return out


def _leg_info(r: dict | None) -> dict | None:
    if not r:
        return None
    return {k: r.get(k) for k in ("symbol", "side", "strike", "expiry", "price_used", "price_basis", "bid", "ask",
                                  "quote_date", "iv", "iv_source", "oi", "vol_session", "age_du", "spread_pct")}


def _flags(r: dict | None) -> list[str]:
    from .optagg import WIDE_SPREAD
    if not r:
        return []
    f = []
    if r.get("price_basis") == "close_stale":
        f.append("stale_close")
    if r.get("age_du") is not None and r["age_du"] > optstrat.DEFAULT_MAX_AGE:
        f.append("idle")
    if r.get("spread_pct") is not None and r["spread_pct"] > WIDE_SPREAD:
        f.append("wide_spread")
    if r.get("oi") is None:
        f.append("no_oi")
    elif not r["oi"]:
        f.append("zero_oi")
    if not r.get("iv"):
        f.append("no_iv")
    return f


NOTES = {
    "pt": [
        "Movimento implícito = straddle ATM ÷ spot: o preço de mercado do movimento absoluto até o vencimento (resultado "
        "+ os pregões comuns até lá). Um straddle ATM vale ≈ 0,8 × σ × √T × S.",
        "Vol do evento: um pregão de variância extra no dia 0, a partir das IVs ATM (pre/post: σₑ² = σ₁²T₁ − σ₀²(T₁ − 1/252); "
        "dois pós: σ_b² = (σ₂²T₂ − σ₁²T₁)/(T₂ − T₁), σₑ² = σ₁²T₁ − σ_b²(T₁ − 1/252)); movimento esperado |r| = σₑ√(2/π).",
        "Movimentos passados: preços ajustados, fechamento do pregão-base → fechamento do dia 0, e gap = abertura do dia 0 ÷ "
        "fechamento-base − 1.",
        "Acerto = parcela dos resultados passados cujo |movimento| superou o movimento implícito de hoje. Comparar o "
        "implícito até o vencimento com o movimento de um dia superestima o implícito quando há vários pregões até o vencimento.",
        "Datas da B3 sem hora: convenção após o fechamento (amc) salvo timing=bmo; cada linha mostra também o movimento na "
        "outra convenção.",
    ],
    "en": [
        "Implied move = ATM straddle ÷ spot: the market price of the absolute move to expiry (results + the ordinary "
        "sessions until then). An ATM straddle is worth ≈ 0.8 × σ × √T × S.",
        "Event vol: one session of extra variance on day 0, from the ATM IVs (pre/post: σₑ² = σ₁²T₁ − σ₀²(T₁ − 1/252); "
        "two post: σ_b² = (σ₂²T₂ − σ₁²T₁)/(T₂ − T₁), σₑ² = σ₁²T₁ − σ_b²(T₁ − 1/252)); expected |r| = σₑ√(2/π).",
        "Past moves: adjusted prices, base-session close → day-0 close, and gap = day-0 open ÷ base close − 1.",
        "Hit ratio = share of past releases whose |move| exceeded today's implied move. Comparing the move implied to "
        "expiry with a one-day move overstates the implied one when several sessions remain to expiry.",
        "B3 dates carry no time: after-the-close convention (amc) unless timing=bmo; each row also shows the move under "
        "the other convention.",
    ],
}


def view(ticker: str, q: dict | None = None) -> dict:
    q = q or {}
    u = ticker.upper()
    errors: list[str] = []
    n = int(optstrat._num(q, "n", N_DEFAULT, 1, N_MAX))
    timing_q = (q.get("timing") or "").lower() or None
    if timing_q and timing_q not in TIMINGS:
        raise ValueError(f"timing deve ser um de {TIMINGS} / timing must be one of {TIMINGS}")
    today = _today()
    years = max(2, min(10, math.ceil(n / 4) + 1))
    ern = _ern(u, years, timing_q)
    errors += ern.get("errors") or []
    market = "US" if ern.get("market") == "US" else "BR"
    # ---- next results date
    if q.get("date"):
        d0 = str(q["date"])[:10]
        date.fromisoformat(d0)
        nxt = {"date": d0, "kind": None, "period": None, "status": "informada", "source": "informada (date=)",
               "confirmed": None}
    else:
        e = next_release(ern, today)
        nxt = None if e is None else {
            "date": e["date"], "kind": e.get("kind"), "period": e.get("period"), "status": e.get("status"),
            "source": e.get("source") or ("estimativa: " + e["basis"] if e.get("basis") else None), "basis": e.get("basis"),
            "link": e.get("link"), "hour": e.get("hour"), "overdue": bool(e.get("overdue")),
            "confirmed": e.get("status") == "oficial"}
    if nxt:
        hour = nxt.get("hour") if nxt.get("hour") in TIMINGS else None
        tm = timing_q or hour or "amc"
        nxt["timing"] = tm
        nxt["timing_source"] = (_t("informado (timing=)", "given (timing=)") if timing_q
                                else _t("Finnhub (hour)", "Finnhub (hour)") if hour
                                else _t("convenção (CVM sem hora)", "convention (CVM gives no time)") if market == "BR"
                                else _t("suposto (sem hora no calendário)", "assumed (no time in the calendar)"))
        nxt["timing_rule"] = {"pt": TIMING_RULE[tm][0], "en": TIMING_RULE[tm][1]}
        base, day0 = reaction_day(market, date.fromisoformat(nxt["date"]), tm)
        nxt.update(base_day=base.isoformat(), reaction_day=day0.isoformat(),
                   days=(date.fromisoformat(nxt["date"]) - today).days)
    # ---- options around it
    chain = None
    ev = None
    if nxt and nxt["reaction_day"] >= today.isoformat():
        try:
            ex = optstrat.list_expirations(u)
            exps = [e for e in ex["expirations"] if e > (ex["ref"] or today.isoformat())]
            post = [e for e in exps if e > nxt["reaction_day"]]
            pre = [e for e in exps if e < nxt["reaction_day"]]
            if not post:
                raise LookupError(f"nenhum vencimento listado depois de {nxt['reaction_day']} / no listed expiry after {nxt['reaction_day']}")
            want = [post[0]] + ([pre[-1]] if pre else post[1:2])
            p = optstrat.params({"max_age": "off", "r": q.get("r"), "spot": q.get("spot"), "refresh": q.get("refresh")})
            d = optstrat.load_chains(u, p, errors=errors, want=want)
            spot = d["spot"]
            ses = optstrat.sessions_fn(d["market"])
            settle = date.fromisoformat(d["trade_date"]) if d["trade_date"] else today
            st = straddle(d["rows"], post[0], spot)
            T1 = ses(settle, date.fromisoformat(post[0])) / 252
            legs = {"call": _leg_info(st["call"]), "put": _leg_info(st["put"])}
            flags = {"call": _flags(st["call"]), "put": _flags(st["put"])}
            st.update(call=legs["call"], put=legs["put"], flags=flags, du=ses(settle, date.fromisoformat(post[0])),
                      sessions_after_event=ses(date.fromisoformat(nxt["reaction_day"]), date.fromisoformat(post[0])))
            other = want[1] if len(want) > 1 else None
            if other:
                iv_o, _ = optstrat._atm_iv(d["rows"], other, spot)
                To = ses(settle, date.fromisoformat(other)) / 252
                if other < post[0]:
                    ev = event_vol(iv_o, To, st["iv_atm"], T1, True)
                else:
                    ev = event_vol(st["iv_atm"], T1, iv_o, To, False)
                ev["expiries"] = sorted([other, post[0]])
                ev["iv"] = {other: iv_o, post[0]: st["iv_atm"]}
            else:
                ev = {"method": None, "sigma_event": None, "expected_abs_move": None, "base_vol": None,
                      "reason": _t("só um vencimento útil: sem decomposição da vol do evento",
                                   "only one usable expiry: no event-vol decomposition")}
            # the chain must predate the event: a session after the base close already prices the results
            post_event = settle.isoformat() > nxt["base_day"]
            if post_event:
                why = _t(f"cadeia do pregão {settle.isoformat()}, posterior ao fechamento-base {nxt['base_day']}: o "
                         "resultado já está nos preços — sem movimento implícito para este evento",
                         f"chain of the {settle.isoformat()} session, after the base close {nxt['base_day']}: the "
                         "results are already in the prices — no implied move for this event")
                st.update(straddle=None, implied_move=None, straddle_interp=None, implied_move_interp=None, reason=why)
                ev = {**ev, "sigma_event": None, "expected_abs_move": None, "base_vol": None, "reason": why}
            chain = {"spot": spot, "spot_source": d["spot_source"], "trade_date": d["trade_date"], "rate": d["rate"],
                     "post_event": post_event,
                     "expiries_used": want, "straddle": st, "contract": d["contract"], "source": d["source"],
                     "ingested_at": d["ingested_at"], "stale": d["stale"], "fixture": d["fixture"]}
        except (LookupError, ValueError) as e:
            errors.append(f"opções: {e}")
        except Exception as e:  # noqa: BLE001 — a source failure must not hide the history
            errors.append(f"opções: {e}")
    elif nxt:
        errors.append("a próxima data já passou (atrasada): sem straddle para ela — informe date= / the next date has passed (overdue): no straddle for it — provide date=")
    else:
        errors.append("ERN sem próxima data de resultado para este ativo: informe date=AAAA-MM-DD / ERN has no next earnings date for this asset: provide date=YYYY-MM-DD")
    # ---- history
    bars, price_src = _bars(u, errors)
    implied = chain["straddle"]["implied_move"] if chain else None
    hist = history_moves(bars, ern.get("history") or [], timing_q or (None if market == "US" else "amc"), market, n,
                         today, implied) if bars else []
    moves = [h["move"] for h in hist if h["move"] is not None]
    gaps = [h["gap"] for h in hist if h["gap"] is not None]
    em = ev["expected_abs_move"] if ev else None
    return {
        "underlying": u, "market": market, "name": ern.get("name"), "today": today.isoformat(), "next": nxt,
        "chain": chain, "event_vol": ev, "history": hist,
        "stats": {"close": move_stats(moves), "gap": move_stats(gaps)},
        "compare": compare(moves, implied, em),
        "n": n, "timing": timing_q, "timing_rules": {k: {"pt": v[0], "en": v[1]} for k, v in TIMING_RULE.items()},
        "price_source": price_src, "price_asof": bars[-1][0] if bars else None,
        "sources": {"calendar": "ERN — CVM IPE / Finnhub / SEC EDGAR", "prices": price_src,
                    "options": chain["source"] if chain else None},
        "notes": NOTES, "errors": errors,
        "source": " + ".join(x for x in ("ERN", chain["source"] if chain else None, price_src) if x),
        "ingested_at": chain["ingested_at"] if chain else None, "stale": bool(chain and chain["stale"]),
    }


# ------------------------------------------------------------------ routes

def h_ernm(q, ticker):
    """Earnings implied move. q: n= (past releases, 1-40, default 8), timing=amc|bmo|dmh, date=YYYY-MM-DD (override
    the next results date), r=, spot=, refresh=1."""
    return view(ticker, q)


ROUTES_GET = [(r"^/api/ernm/([A-Za-z0-9.\-]+)$", h_ernm)]
