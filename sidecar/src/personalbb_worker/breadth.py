"""BRDTH: B3 market breadth for a universe of stocks — IBOV / IBrA / SMLL (or any B3 index of members.py, sector
indices included), one B3 sector inside an index, or a W list passed as tickers.

Daily series, all from closing prices in price_bar (split-adjusted brapi bars; imported COTAHIST only before the
first brapi bar, linked at the junction):
  advancers / decliners / unchanged and the A/D line (cumulative net advances);
  % of members above their 20 / 50 / 200-session moving average;
  new 52-week (252 sessions) and 20-session highs and lows, closing basis, and their net;
  McClellan oscillator (EMA 19 − EMA 39 of ratio-adjusted net advances, (A − D) / (A + D) × 1000) and its
  summation index (cumulative sum of the oscillator, from the first computed day);
  up/down volume ratio (traded value of advancers ÷ decliners) and the Arms index (TRIN = (A/D) ÷ (up vol/down vol));
  Zweig breadth thrust (10-day EMA of A / (A + D) going from below 0.40 to above 0.615 within 10 sessions);
  % of members with a positive 1-month (21 sessions) and 3-month (63 sessions) return;
plus Ibovespa (^BVSP) and an equal-weight index of the members for the overlay, today's snapshot with signal
flags, and a per-member table (last, 1D, 1M, 3M, distance to the 50/200 averages, 52-week high/low flags).

Membership is today's (B3 portfolio of the day): applied to the past it carries survivorship bias.

Data cost (brapi quota): price_bar is the store. A member with no stored history is bootstrapped once with a
multi-ticker request (range=5y, 20 symbols per call) — members already loaded by CHART/BTST/FACT (range=max)
are adopted without a request. After that every refresh is incremental: one multi-ticker request per 20 members
(range=5d, or 1mo/3mo/1y after a long gap), at most every 15 minutes while B3 is open and once after the close
(nothing on weekends and holidays). brapi restates its history after splits: when a refreshed bar disagrees with
the stored one by more than 2 %, that member's full history is fetched again (range=max). Ibovespa comes through
stats_api.closes / brapi.quote("^BVSP", "5d"), the caches IBOV.IDX already uses.
"""

import json
import math
import threading
import time
import urllib.parse
from collections import deque
from datetime import date, datetime, timedelta, timezone

from . import config, store
from .net import SingleFlight, SourceError, get_json, now_iso

SOURCE = "brapi"
BATCH = 20                 # symbols per multi-ticker brapi request (as MMAP)
FULL_RANGE = "5y"          # bootstrap: 3 shown years + 52-week / 200-session look-back
SPLIT_RANGE = "max"        # restated history after a split: every stored row is replaced
INTRADAY_TTL = 15 * 60     # refresh cadence while B3 is open
SHOW_YEARS = 3
MAX_TICKERS = 400
SPLIT_TOL = 0.02           # a refreshed close this far from the stored one = brapi restated the history
MA_WINDOWS = (20, 50, 200)
HL_LONG, HL_SHORT = 252, 20
RET_1M, RET_3M = 21, 63
MCC_FAST, MCC_SLOW = 19, 39
THRUST_EMA, THRUST_LOW, THRUST_HIGH, THRUST_DAYS = 10, 0.40, 0.615, 10
MAX_GAP = 10               # sessions: a member's return over a longer hole in its bars is not counted
STATE_KEY = "brdth:state"  # {ticker: {"full": epoch of the full history, "inc": epoch of the last refresh}}
CACHE_TTL = 60

_lock = threading.Lock()
_flights = SingleFlight()
_memo: dict[str, tuple[float, dict]] = {}


# ------------------------------------------------------------------ indicator math (pure)

def ema(xs: list[float | None], n: int) -> list[float | None]:
    """Exponential average with alpha = 2 / (n + 1), seeded with the first value; None days keep the last value."""
    a = 2.0 / (n + 1)
    out: list[float | None] = []
    cur = None
    for x in xs:
        if x is not None:
            cur = x if cur is None else cur + a * (x - cur)
        out.append(cur)
    return out


def sma(xs: list[float | None], n: int) -> list[float | None]:
    """Simple average of the last n non-None values (None until n are seen)."""
    out: list[float | None] = []
    win: deque = deque()
    s = 0.0
    for x in xs:
        if x is not None:
            win.append(x)
            s += x
            if len(win) > n:
                s -= win.popleft()
        out.append(s / n if len(win) == n else None)
    return out


def mcclellan(adv: list[int | None], dec: list[int | None]) -> tuple[list, list, list]:
    """(ratio-adjusted net advances ×1000, oscillator = EMA19 − EMA39 of it, summation index = its running sum).
    Days without counted members (None) carry the averages and add nothing to the sum."""
    rana: list[float | None] = []
    for a, d in zip(adv, dec):
        rana.append(None if a is None or d is None or a + d == 0 else (a - d) / (a + d) * 1000.0)
    fast, slow = ema(rana, MCC_FAST), ema(rana, MCC_SLOW)
    osc = [None if f is None or s is None or r is None else f - s for f, s, r in zip(fast, slow, rana)]
    summ: list[float | None] = []
    acc = None
    for o in osc:
        if o is not None:
            acc = (acc or 0.0) + o
        summ.append(acc)
    return rana, osc, summ


def thrust(adv: list[int | None], dec: list[int | None]) -> tuple[list[float | None], list[bool]]:
    """Zweig breadth thrust: (10-day EMA of A / (A + D), fired) — fired on the day the EMA closes above 0.615
    within 10 sessions of its last close below 0.40 (once per run above 0.615)."""
    ratio = [None if a is None or d is None or a + d == 0 else a / (a + d) for a, d in zip(adv, dec)]
    e = ema(ratio, THRUST_EMA)
    fired = [False] * len(e)
    last_low = None
    above = False
    for i, x in enumerate(e):
        if x is None or ratio[i] is None:
            continue
        if x < THRUST_LOW:
            last_low = i
        if x > THRUST_HIGH:
            if not above and last_low is not None and i - last_low <= THRUST_DAYS:
                fired[i] = True
            above = True
        else:
            above = False
    return e, fired


def _member_stats(closes: list[float | None], vals: list[float | None]) -> dict:
    """Per-date facts for one member over the shared calendar (closes None where it has no bar): daily return,
    traded value, above-MA flags, new highs/lows (closing basis: today's close above every close of the previous
    251 / 19 bars), 1M / 3M return. Every look-back counts the member's own bars."""
    n = len(closes)
    ret: list[float | None] = [None] * n
    above = {w: [None] * n for w in MA_WINDOWS}
    nh = {w: [None] * n for w in (HL_LONG, HL_SHORT)}
    nl = {w: [None] * n for w in (HL_LONG, HL_SHORT)}
    r1m: list[float | None] = [None] * n
    r3m: list[float | None] = [None] * n
    bars: list[float] = []
    sums = {w: 0.0 for w in MA_WINDOWS}
    maxq = {w: deque() for w in (HL_LONG, HL_SHORT)}
    minq = {w: deque() for w in (HL_LONG, HL_SHORT)}
    last_i = None
    for i, c in enumerate(closes):
        if c is None or c <= 0:
            continue
        k = len(bars)
        if last_i is not None and i - last_i <= MAX_GAP and bars[-1] > 0:
            ret[i] = c / bars[-1] - 1
        last_i = i
        for w in (HL_LONG, HL_SHORT):  # windows over the previous w - 1 bars
            lo = k - (w - 1)
            for q in (maxq[w], minq[w]):
                while q and q[0] < lo:
                    q.popleft()
            if k >= w - 1:
                nh[w][i] = c > bars[maxq[w][0]]
                nl[w][i] = c < bars[minq[w][0]]
        bars.append(c)
        for w in (HL_LONG, HL_SHORT):
            while maxq[w] and bars[maxq[w][-1]] <= c:
                maxq[w].pop()
            maxq[w].append(k)
            while minq[w] and bars[minq[w][-1]] >= c:
                minq[w].pop()
            minq[w].append(k)
        for w in MA_WINDOWS:
            sums[w] += c
            if k >= w:
                sums[w] -= bars[k - w]
            if k >= w - 1:
                above[w][i] = c > sums[w] / w
        if k >= RET_1M:
            r1m[i] = c / bars[k - RET_1M] - 1
        if k >= RET_3M:
            r3m[i] = c / bars[k - RET_3M] - 1
    return {"ret": ret, "val": vals, "above": above, "nh": nh, "nl": nl, "r1m": r1m, "r3m": r3m}


def _share(num: int, den: int, active: int) -> float | None:
    """% of eligible members, None when fewer than half of today's members (or < 3) are eligible."""
    return num / den * 100 if den >= 3 and den >= active * 0.5 else None


def compute(dates: list[str], closes: dict[str, list[float | None]], values: dict[str, list[float | None]] | None = None) -> dict:
    """Every breadth series over `dates` from aligned member closes (and traded values, R$, for the volume series)."""
    values = values or {}
    n = len(dates)
    stats = {t: _member_stats(c, values.get(t) or [None] * n) for t, c in closes.items()}
    keys = ("adv", "dec", "unch", "active", "upval", "downval", "valcount")
    agg = {k: [0] * n for k in keys}
    pct_num = {k: [0] * n for k in ("a20", "a50", "a200", "p1m", "p3m")}
    pct_den = {k: [0] * n for k in pct_num}
    hl = {k: [0] * n for k in ("nh52", "nl52", "nh20", "nl20")}
    hl_den = {k: [0] * n for k in ("52", "20")}
    for s in stats.values():
        for i in range(n):
            r = s["ret"][i]
            if r is None:
                continue
            agg["active"][i] += 1
            v = s["val"][i]
            if r > 1e-9:
                agg["adv"][i] += 1
                if v is not None:
                    agg["upval"][i] += v
            elif r < -1e-9:
                agg["dec"][i] += 1
                if v is not None:
                    agg["downval"][i] += v
            else:
                agg["unch"][i] += 1
            if v is not None:
                agg["valcount"][i] += 1
            for w, k in ((20, "a20"), (50, "a50"), (200, "a200")):
                f = s["above"][w][i]
                if f is not None:
                    pct_den[k][i] += 1
                    pct_num[k][i] += f
            for src, k in (("r1m", "p1m"), ("r3m", "p3m")):
                x = s[src][i]
                if x is not None:
                    pct_den[k][i] += 1
                    pct_num[k][i] += x > 0
            for w, tag in ((HL_LONG, "52"), (HL_SHORT, "20")):
                h = s["nh"][w][i]
                if h is not None:
                    hl_den[tag][i] += 1
                    hl["nh" + tag][i] += h
                    hl["nl" + tag][i] += s["nl"][w][i]
    active = agg["active"]
    ok = [a >= 3 for a in active]
    adv = [a if o else None for a, o in zip(agg["adv"], ok)]
    dec = [d if o else None for d, o in zip(agg["dec"], ok)]
    unch = [u if o else None for u, o in zip(agg["unch"], ok)]
    net = [None if a is None else a - d for a, d in zip(adv, dec)]
    ad_line: list[float | None] = []
    acc = None
    for x in net:
        if x is not None:
            acc = (acc or 0) + x
        ad_line.append(acc)
    rana, osc, summ = mcclellan(adv, dec)
    t_ema, fired = thrust(adv, dec)
    vol_ratio: list[float | None] = []
    trin: list[float | None] = []
    for i in range(n):
        up, dn, a, d = agg["upval"][i], agg["downval"][i], adv[i], dec[i]
        if not ok[i] or agg["valcount"][i] < active[i] * 0.5 or up <= 0 or dn <= 0:
            vol_ratio.append(None)
            trin.append(None)
            continue
        vol_ratio.append(up / dn)
        trin.append((a / d) / (up / dn) if a and d else None)

    def hl_series(k, tag):
        return [hl[k][i] if hl_den[tag][i] >= 3 and hl_den[tag][i] >= active[i] * 0.5 else None for i in range(n)]
    nh52, nl52, nh20, nl20 = hl_series("nh52", "52"), hl_series("nl52", "52"), hl_series("nh20", "20"), hl_series("nl20", "20")
    return {
        "adv": adv, "dec": dec, "unch": unch, "active": active, "net": net, "ad_line": ad_line,
        "rana": rana, "mcc_osc": osc, "mcc_sum": summ,
        "above20": [_share(pct_num["a20"][i], pct_den["a20"][i], active[i]) for i in range(n)],
        "above50": [_share(pct_num["a50"][i], pct_den["a50"][i], active[i]) for i in range(n)],
        "above200": [_share(pct_num["a200"][i], pct_den["a200"][i], active[i]) for i in range(n)],
        "nh52": nh52, "nl52": nl52, "net52": [None if h is None else h - l for h, l in zip(nh52, nl52)],
        "nh20": nh20, "nl20": nl20, "net20": [None if h is None else h - l for h, l in zip(nh20, nl20)],
        "vol_ratio": vol_ratio, "trin": trin, "trin10": sma(trin, 10),
        "thrust_ema": t_ema, "thrust": fired,
        "pos1m": [_share(pct_num["p1m"][i], pct_den["p1m"][i], active[i]) for i in range(n)],
        "pos3m": [_share(pct_num["p3m"][i], pct_den["p3m"][i], active[i]) for i in range(n)],
        "_stats": stats,
    }


def ew_index(dates: list[str], stats: dict[str, dict]) -> list[float | None]:
    """Equal-weight index of the members (mean daily return of the members counted that day), 100 at the start."""
    out: list[float | None] = []
    lvl = None
    for i in range(len(dates)):
        rs = [s["ret"][i] for s in stats.values() if s["ret"][i] is not None]
        if rs:
            lvl = (lvl or 100.0) * (1 + sum(rs) / len(rs))
        out.append(lvl)
    return out


def calendar(bar_dates: dict[str, list[str]]) -> list[str]:
    """Sessions: dates on which at least 60 % of the members listed then (first bar ≤ d ≤ last bar) have a bar —
    drops stray bars (a holiday print, a lone late bar) without needing an exchange calendar."""
    count: dict[str, int] = {}
    spans = []
    for ds in bar_dates.values():
        if not ds:
            continue
        spans.append((ds[0], ds[-1]))
        for d in ds:
            count[d] = count.get(d, 0) + 1
    out = []
    for d in sorted(count):
        listed = sum(1 for a, b in spans if a <= d <= b)
        if listed and count[d] >= 0.6 * listed:
            out.append(d)
    return out


def align(dates: list[str], bars: dict[str, dict]) -> list[float | None]:
    return [bars[d] if d in bars else None for d in dates]


# ------------------------------------------------------------------ signals and snapshot

def _last(xs: list, i: int):
    return xs[i] if 0 <= i < len(xs) else None


def signals(dates: list[str], s: dict, index: list[float | None]) -> list[dict]:
    """Flags for the header strip, from the last session: {id, tone: bull|bear|info, pt, en}."""
    out: list[dict] = []
    if not dates:
        return out
    i = len(dates) - 1

    def add(sid, tone, pt, en):
        out.append({"id": sid, "tone": tone, "pt": pt, "en": en})
    fired = [j for j in range(max(0, i - 19), i + 1) if s["thrust"][j]]
    if fired:
        d = dates[fired[-1]]
        add("thrust", "bull", f"Zweig breadth thrust em {d}", f"Zweig breadth thrust on {d}")
    osc, prev = _last(s["mcc_osc"], i), _last(s["mcc_osc"], i - 1)
    if osc is not None:
        if prev is not None and (osc > 0) != (prev > 0):
            add("mcc_cross", "bull" if osc > 0 else "bear", f"McClellan cruzou {'acima' if osc > 0 else 'abaixo'} de zero",
                f"McClellan crossed {'above' if osc > 0 else 'below'} zero")
        if osc >= 100:
            add("mcc_ob", "info", "McClellan ≥ +100: amplitude esticada (sobrecomprado)", "McClellan ≥ +100: breadth stretched (overbought)")
        elif osc <= -100:
            add("mcc_os", "info", "McClellan ≤ −100: amplitude esticada (sobrevendido)", "McClellan ≤ −100: breadth stretched (oversold)")
    a200 = _last(s["above200"], i)
    if a200 is not None:
        if a200 <= 20:
            add("a200_low", "bull", f"Só {a200:.0f}% acima da MM200: lavagem (washout)", f"Only {a200:.0f}% above the 200-day MA: washout")
        elif a200 >= 80:
            add("a200_high", "info", f"{a200:.0f}% acima da MM200: participação ampla", f"{a200:.0f}% above the 200-day MA: broad participation")
    a50 = _last(s["above50"], i)
    if a50 is not None and a200 is not None:
        if a50 > 50 >= a200:
            add("a50_turn", "bull", "Maioria acima da MM50 e minoria acima da MM200: recuperação de curto prazo",
                "Majority above the 50-day MA, minority above the 200-day: short-term repair")
        elif a50 < 50 <= a200:
            add("a50_fade", "bear", "Minoria acima da MM50 com maioria acima da MM200: deterioração de curto prazo",
                "Minority above the 50-day MA, majority above the 200-day: short-term deterioration")
    n52 = _last(s["net52"], i)
    if n52 is not None and (s["nh52"][i] or s["nl52"][i]):
        if n52 > 0:
            add("hl_pos", "bull", f"Novas máximas 52s superam mínimas ({s['nh52'][i]} × {s['nl52'][i]})",
                f"52-week highs outnumber lows ({s['nh52'][i]} vs {s['nl52'][i]})")
        elif n52 < 0:
            add("hl_neg", "bear", f"Novas mínimas 52s superam máximas ({s['nl52'][i]} × {s['nh52'][i]})",
                f"52-week lows outnumber highs ({s['nl52'][i]} vs {s['nh52'][i]})")
    t10 = _last(s["trin10"], i)
    if t10 is not None:
        if t10 >= 1.5:
            add("trin_hi", "bull", f"TRIN médio 10d {t10:.2f}: pressão vendedora extrema (sobrevendido)",
                f"10-day TRIN {t10:.2f}: extreme selling pressure (oversold)")
        elif t10 <= 0.7:
            add("trin_lo", "bear", f"TRIN médio 10d {t10:.2f}: compra esticada (sobrecomprado)", f"10-day TRIN {t10:.2f}: stretched buying (overbought)")
    # divergence over 3 months: the index at a 63-session high (low) while the A/D line is not
    w = 63
    if i >= w and index[i] is not None:
        idx_win = [x for x in index[i - w:i + 1] if x is not None]
        ad_win = [x for x in s["ad_line"][i - w:i + 1] if x is not None]
        ad = s["ad_line"][i]
        if idx_win and ad_win and ad is not None:
            span = (max(ad_win) - min(ad_win)) or 1
            if index[i] >= max(idx_win) and (max(ad_win) - ad) / span > 0.15:
                add("div_bear", "bear", "Divergência: índice na máxima de 3 meses, linha A/D não confirma",
                    "Divergence: index at a 3-month high, A/D line not confirming")
            elif index[i] <= min(idx_win) and (ad - min(ad_win)) / span > 0.15:
                add("div_bull", "bull", "Divergência: índice na mínima de 3 meses, linha A/D acima da mínima",
                    "Divergence: index at a 3-month low, A/D line above its low")
    return out


SNAP_KEYS = ("adv", "dec", "unch", "net", "ad_line", "mcc_osc", "mcc_sum", "above20", "above50", "above200",
             "nh52", "nl52", "net52", "nh20", "nl20", "net20", "vol_ratio", "trin", "trin10", "thrust_ema", "pos1m", "pos3m",
             "active")


def snapshot(dates: list[str], s: dict) -> dict:
    """Last session's readings with the previous session's and the value 5 sessions back."""
    if not dates:
        return {}
    i = len(dates) - 1
    return {"date": dates[i], "prev_date": _last(dates, i - 1),
            "now": {k: s[k][i] for k in SNAP_KEYS}, "prev": {k: _last(s[k], i - 1) for k in SNAP_KEYS},
            "wk": {k: _last(s[k], i - 5) for k in SNAP_KEYS}}


# ------------------------------------------------------------------ refresh (brapi, incremental)

BRT = timezone(timedelta(hours=-3))


def _session_bounds(now: datetime) -> tuple[bool, float]:
    """(B3 open now, epoch of the latest session close + margin that has already passed)."""
    from .futures import is_trading_day
    from .monitorflags import FINAL_MARGIN, b3_close
    local = now.astimezone(BRT)
    d = local.date()
    is_open = False
    if is_trading_day(d):
        start = datetime(d.year, d.month, d.day, 10, tzinfo=BRT)
        end = b3_close(d) + FINAL_MARGIN
        is_open = start <= now < end
        if now >= end:
            return False, end.timestamp()
    p = d - timedelta(days=1)
    for _ in range(15):
        if is_trading_day(p):
            break
        p -= timedelta(days=1)
    return is_open, (b3_close(p) + FINAL_MARGIN).timestamp()


def due(last_epoch: float | None, now: datetime | None = None) -> bool:
    """Whether a member refreshed at last_epoch needs another incremental request now: every 15 minutes while B3
    is open, once after each session's close; never in between (night, weekends, holidays)."""
    if not last_epoch:
        return True
    now = now or datetime.now(timezone.utc)
    is_open, cutoff = _session_bounds(now)
    if is_open:
        return now.timestamp() - last_epoch >= INTRADAY_TTL
    return last_epoch < cutoff


def range_for(last_date: str | None, today: date) -> str:
    """Smallest brapi range that still overlaps the last stored bar (the overlap is how a split is detected)."""
    if not last_date:
        return FULL_RANGE
    gap = (today - date.fromisoformat(last_date)).days
    return "5d" if gap <= 4 else "1mo" if gap <= 25 else "3mo" if gap <= 80 else "1y" if gap <= 330 else FULL_RANGE


def _fetch(symbols: list[str], range_: str) -> list[dict]:
    """One multi-ticker brapi request: the results list (unknown symbols are simply absent)."""
    params = {"range": range_, "interval": "1d"}
    if config.BRAPI_TOKEN:
        params["token"] = config.BRAPI_TOKEN  # never logged: SourceError messages carry no URL
    joined = urllib.parse.quote(",".join(symbols), safe=",")
    return get_json(f"https://brapi.dev/api/quote/{joined}?{urllib.parse.urlencode(params)}", SOURCE).get("results") or []


def _bars(res: dict) -> list[tuple]:
    out = []
    for b in res.get("historicalDataPrice") or []:
        if b.get("close") is None or b.get("date") is None:
            continue
        out.append((time.strftime("%Y-%m-%d", time.gmtime(b["date"])), b.get("open"), b.get("high"), b.get("low"),
                    b["close"], b.get("volume")))
    return out


def ingest(results: list[dict], check_split: bool = True) -> tuple[set[str], set[str]]:
    """Upsert the bars of a brapi multi-ticker answer into price_bar (source brapi) -> (symbols written, symbols whose
    stored history brapi has since restated — a split / reverse split / bonus: a close before the newest bar off by
    more than SPLIT_TOL)."""
    conn = store.db()
    ing = now_iso()
    written, restated = set(), set()
    for res in results:
        sym = (res.get("symbol") or "").upper()
        bars = _bars(res)
        if not sym or not bars:
            continue
        if check_split and len(bars) > 1:
            last = max(b[0] for b in bars)
            # Only bars stored on a later (UTC) day than their session count: a bar saved mid-session holds a partial
            # close that may legitimately differ from the final one by more than SPLIT_TOL.
            old = {r["date"]: r["close"] for r in store.rows(
                f"SELECT date, close, ingested_at FROM price_bar WHERE ticker=? AND source=? "
                f"AND date IN ({','.join('?' * len(bars))})", (sym, SOURCE, *[b[0] for b in bars]))
                if (r["ingested_at"] or "")[:10] > r["date"]}
            for d, _o, _h, _l, c, _v in bars:
                if d < last and old.get(d) and c and abs(c / old[d] - 1) > SPLIT_TOL:
                    restated.add(sym)
                    break
        conn.executemany("INSERT OR REPLACE INTO price_bar VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                         [(sym, d, o, h, lo, c, v, None, None, SOURCE, ing) for d, o, h, lo, c, v in bars])
        written.add(sym)
    conn.commit()
    return written, restated


def _load_state() -> dict:
    try:
        return json.loads(store.kv_get(STATE_KEY) or "{}")
    except ValueError:
        return {}


def _coverage(tickers: list[str]) -> dict[str, tuple[str, str]]:
    """{ticker: (first, last brapi bar date)}."""
    out = {}
    for i in range(0, len(tickers), 400):
        part = tickers[i:i + 400]
        for r in store.rows(f"SELECT ticker, MIN(date) AS a, MAX(date) AS b FROM price_bar WHERE source=? AND close IS NOT NULL "
                            f"AND ticker IN ({','.join('?' * len(part))}) GROUP BY ticker", (SOURCE, *part)):
            out[r["ticker"]] = (r["a"], r["b"])
    return out


def refresh(tickers: list[str], now: datetime | None = None, force: bool = False) -> dict:
    """Bring the members' bars in price_bar up to date at the lowest request cost -> {requests, bootstrap, incremental,
    resplit, adopted, errors, skipped}. Serialised: two screens refreshing at once share one pass."""
    report = {"requests": 0, "bootstrap": [], "incremental": 0, "resplit": [], "adopted": 0, "errors": [], "skipped": None,
              "missing": []}
    if config.MODE == "fixtures":
        report["skipped"] = "fixtures"
        return report
    if not config.BRAPI_TOKEN:
        report["skipped"] = "no_token"
        return report
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(BRT).date()
    need_from = (today - timedelta(days=int(365.25 * 5) - 10)).isoformat()
    with _lock:
        state = _load_state()
        cov = _coverage(tickers)
        groups: dict[str, list[str]] = {}
        for t in tickers:
            st = state.get(t) or {}
            first, last = cov.get(t, (None, None))
            if not st.get("full"):
                if first and first <= need_from:
                    st["full"] = now.timestamp()  # a range=max load from CHART/BTST/FACT: adopted, no request
                    state[t] = st
                    report["adopted"] += 1
                else:
                    if force or due(st.get("inc"), now):  # a name brapi did not return is asked again next session
                        groups.setdefault(FULL_RANGE, []).append(t)
                    continue
            if force or due(st.get("inc"), now):
                groups.setdefault(range_for(last, today), []).append(t)
        got: set[str] = set()
        restated: set[str] = set()
        stamp = now.timestamp()

        def run(range_, syms, check):
            for i in range(0, len(syms), BATCH):
                part = syms[i:i + BATCH]
                try:
                    report["requests"] += 1
                    w, r = ingest(_fetch(part, range_), check_split=check)
                except (SourceError, OSError, ValueError) as e:
                    report["errors"].append(str(e))
                    continue
                got.update(w)
                restated.update(r)
                for t in w:
                    st = state.setdefault(t, {})
                    st["inc"] = stamp
                    if range_ in (FULL_RANGE, SPLIT_RANGE):
                        st["full"] = stamp
        for range_ in ("5d", "1mo", "3mo", "1y", FULL_RANGE):
            syms = groups.get(range_) or []
            if not syms:
                continue
            if range_ == FULL_RANGE:
                report["bootstrap"] = list(syms)
            else:
                report["incremental"] += len(syms)
            run(range_, syms, range_ != FULL_RANGE)
        if restated:
            report["resplit"] = sorted(restated)
            run(SPLIT_RANGE, sorted(restated), False)
        asked = [t for syms in groups.values() for t in syms]
        report["missing"] = sorted(t for t in asked if t not in got) if not report["errors"] else []
        for t in report["missing"]:  # unknown to brapi (delisted, renamed): don't ask again until the next session
            state.setdefault(t, {})["inc"] = stamp
        store.kv_set(STATE_KEY, json.dumps(state))
    return report


# ------------------------------------------------------------------ loading

def load(tickers: list[str], since: str) -> tuple[dict[str, dict[str, float]], dict[str, dict[str, float]], list[str]]:
    """({ticker: {date: close}}, {ticker: {date: traded value R$}}, tickers using COTAHIST) from price_bar.
    brapi bars (split-adjusted) win; imported COTAHIST (raw prices) only before the first brapi bar, scaled by the
    ratio of the two closes on the first date both have."""
    from .sources import cotahist
    closes: dict[str, dict[str, float]] = {t: {} for t in tickers}
    vals: dict[str, dict[str, float]] = {t: {} for t in tickers}
    raw: dict[str, dict[str, tuple[float, float | None]]] = {t: {} for t in tickers}
    for i in range(0, len(tickers), 400):
        part = tickers[i:i + 400]
        for r in store.rows(f"SELECT ticker, date, close, volume, source FROM price_bar WHERE date>=? AND close IS NOT NULL "
                            f"AND close>0 AND source IN (?, ?) AND ticker IN ({','.join('?' * len(part))})",
                            (since, SOURCE, cotahist.SOURCE, *part)):
            t = r["ticker"]
            if r["source"] == SOURCE:
                closes[t][r["date"]] = r["close"]
                if r["volume"]:
                    vals[t][r["date"]] = r["volume"] * r["close"]  # brapi: shares traded
            else:
                raw[t][r["date"]] = (r["close"], r["volume"])  # COTAHIST: VOLTOT, already R$
    used = []
    for t in tickers:
        if not raw[t]:
            continue
        first = min(closes[t]) if closes[t] else None
        if first is None:
            k = 1.0
        else:
            both = sorted(d for d in raw[t] if d in closes[t])
            if not both:
                continue
            k = closes[t][both[0]] / raw[t][both[0]][0]
        early = [d for d in raw[t] if first is None or d < first]
        for d in early:
            closes[t][d] = raw[t][d][0] * k
            if raw[t][d][1]:
                vals[t][d] = raw[t][d][1]
        if early:
            used.append(t)
    return closes, vals, used


def _ibov(since: str, errors: list[str]) -> dict[str, float]:
    """Ibovespa closes through the caches IBOV.IDX uses (^BVSP: range=max every 6 h, range=5d every 15 min)."""
    if config.BRAPI_TOKEN and config.MODE != "fixtures":
        from . import stats_api
        from .sources import brapi
        try:
            stats_api.closes("^BVSP")
            brapi.quote("^BVSP", "5d")
        except Exception as e:  # stored bars are still served
            errors.append(f"Ibovespa: {e}")
    rows = store.rows("SELECT date, close FROM price_bar WHERE ticker='^BVSP' AND date>=? AND close IS NOT NULL ORDER BY date", (since,))
    return {r["date"]: r["close"] for r in rows}


# ------------------------------------------------------------------ universe

def universe(index: str | None, tickers: list[str] | None, sector: str | None) -> dict:
    """{kind, code, name, rows: [{ticker, name, sector, sector_id, weight}], portfolio_date, stale}."""
    from . import marketmap, members
    if tickers:
        seen, rows = set(), []
        for t in tickers:
            t = t.strip().upper()
            if t and t not in seen and "." not in t and not t.startswith("^"):
                seen.add(t)
                sec = store.one("SELECT name FROM security WHERE ticker=?", (t,)) or {}
                rows.append({"ticker": t, "name": sec.get("name"), "sector": None, "sector_id": None, "weight": None})
        skipped = [t.upper() for t in tickers if t.strip() and ("." in t or t.startswith("^"))]
        if not rows:
            raise ValueError("nenhum ticker da B3 na lista (BRDTH só cobre ações da B3) / no B3 ticker in the list (BRDTH only covers B3 stocks)")
        return {"kind": "list", "code": "LIST", "name": "Lista", "rows": rows[:MAX_TICKERS], "skipped": skipped,
                "portfolio_date": None, "stale": False}
    memb = members.members(index or "IBOV")
    rows = []
    for r in memb["rows"]:
        sid, pt, en = marketmap.sector(r.get("sector"))
        rows.append({"ticker": r["ticker"], "name": r.get("name"), "sector": pt, "sector_en": en, "sector_id": sid,
                     "weight": r.get("weight")})
    sectors = sorted({(r["sector_id"], r["sector"], r["sector_en"]) for r in rows})
    out = {"kind": "index", "code": memb["index"], "name": memb.get("name") or memb["index"], "portfolio_date": memb.get("date"),
           "stale": bool(memb.get("stale")), "sectors": [{"id": a, "pt": b, "en": c} for a, b, c in sectors]}
    if sector:
        sid = sector.strip().lower()
        rows = [r for r in rows if r["sector_id"] == sid]
        if not rows:
            raise ValueError(f"setor {sector} sem membros em {memb['index']} — use um de "
                             f"{', '.join(s[0] for s in sectors)} / sector {sector} has no members in {memb['index']}; use one of {', '.join(s[0] for s in sectors)}")
        out.update(kind="sector", sector=sid, sector_name=rows[0]["sector"], sector_name_en=rows[0]["sector_en"])
    out["rows"] = rows[:MAX_TICKERS]
    return out


# ------------------------------------------------------------------ the screen

def _r(x, d=4):
    return None if x is None or (isinstance(x, float) and not math.isfinite(x)) else round(x, d) if isinstance(x, float) else x


def member_rows(uni_rows: list[dict], dates: list[str], closes: dict[str, list], s: dict) -> list[dict]:
    stats = s["_stats"]
    out = []
    for u in uni_rows:
        t = u["ticker"]
        c = closes.get(t) or []
        idx = [i for i, x in enumerate(c) if x is not None]
        row = {**u, "last": None, "date": None, "r1d": None, "r1m": None, "r3m": None, "d50": None, "d200": None,
               "hi52": None, "lo52": None, "from_hi": None, "from_lo": None, "nh52": False, "nl52": False, "bars": len(idx)}
        if idx:
            i = idx[-1]
            bars = [c[j] for j in idx]
            st = stats[t]
            row.update(last=c[i], date=dates[i], r1d=st["ret"][i], r1m=st["r1m"][i], r3m=st["r3m"][i],
                       nh52=bool(st["nh"][HL_LONG][i]), nl52=bool(st["nl"][HL_LONG][i]),
                       nh20=bool(st["nh"][HL_SHORT][i]), nl20=bool(st["nl"][HL_SHORT][i]))
            for w, k in ((50, "d50"), (200, "d200")):
                if len(bars) >= w:
                    row[k] = bars[-1] / (sum(bars[-w:]) / w) - 1
            if len(bars) >= 2:
                win = bars[-HL_LONG:]
                row.update(hi52=max(win), lo52=min(win), from_hi=bars[-1] / max(win) - 1, from_lo=bars[-1] / min(win) - 1,
                           full52=len(bars) >= HL_LONG)
        out.append({k: _r(v) for k, v in row.items()})
    return out


def build(index: str | None = None, tickers: list[str] | None = None, sector: str | None = None,
          force: bool = False, now: datetime | None = None) -> dict:
    uni = universe(index, tickers, sector)
    names = [r["ticker"] for r in uni["rows"]]
    report = refresh(names, now=now, force=force)
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(BRT).date()
    since = (today - timedelta(days=int(365.25 * 5))).isoformat()
    raw_closes, raw_vals, cota = load(names, since)
    cal = calendar({t: sorted(c) for t, c in raw_closes.items()})
    closes = {t: align(cal, raw_closes[t]) for t in names}
    vals = {t: align(cal, raw_vals[t]) for t in names}
    s = compute(cal, closes, vals)
    errors = list(report["errors"])
    ibov = _ibov(since, errors)
    ix = align(cal, ibov)
    ew = ew_index(cal, s["_stats"])
    show_from = (today - timedelta(days=int(365.25 * SHOW_YEARS))).isoformat()
    i0 = next((i for i, d in enumerate(cal) if d >= show_from), len(cal))
    keep = ("adv", "dec", "unch", "active", "net", "ad_line", "mcc_osc", "mcc_sum", "above20", "above50", "above200",
            "nh52", "nl52", "net52", "nh20", "nl20", "net20", "vol_ratio", "trin", "trin10", "thrust_ema", "pos1m", "pos3m")
    series = {k: [_r(x) for x in s[k][i0:]] for k in keep}
    with_data = [t for t in names if any(x is not None for x in closes[t])]
    no_data = [t for t in names if t not in with_data]
    sessions = len(cal)
    last = cal[-1] if cal else None
    is_open, _ = _session_bounds(now)
    partial = bool(last and last == today.isoformat() and is_open)
    notes = [
        {"pt": "Membros = carteira atual; aplicada ao passado, ignora quem saiu do índice (viés de sobrevivência).",
         "en": "Members = today's portfolio; applied to the past it ignores names that left the index (survivorship bias)."},
        {"pt": "Fechamentos ajustados por desdobramentos (brapi); máximas/mínimas pelo fechamento, não pela máxima do dia.",
         "en": "Closes adjusted for splits (brapi); highs/lows on a closing basis, not intraday highs."},
        {"pt": "Volume = valor negociado (R$): fechamento × ações (brapi) ou volume financeiro (COTAHIST).",
         "en": "Volume = traded value (R$): close × shares (brapi) or financial volume (COTAHIST)."},
    ]
    if partial:
        notes.append({"pt": "Pregão em andamento: a última sessão é parcial (cotações brapi com ~15 min de atraso).",
                      "en": "Session in progress: the last session is partial (brapi quotes, ~15 min delayed)."})
    years = sessions / 252
    if sessions < 260:
        notes.append({"pt": f"Histórico curto ({sessions} sessões): MM200, máximas/mínimas de 52 semanas e retorno 3M ficam "
                            "indisponíveis até haver dados (token brapi com histórico longo ou IMPORT do COTAHIST).",
                      "en": f"Short history ({sessions} sessions): 200-day MA, 52-week highs/lows and 3M return stay "
                            "unavailable until there is data (a brapi token with long history or a COTAHIST IMPORT)."})
    if report["skipped"] == "no_token":
        notes.append({"pt": "Sem token brapi: nada é baixado; só os preços já guardados (COTAHIST importado, gráficos abertos).",
                      "en": "No brapi token: nothing is downloaded; only prices already stored (imported COTAHIST, charts opened)."})
    if cota:
        notes.append({"pt": f"COTAHIST antes do primeiro dado brapi ({len(cota)} ativos), ligado pela razão na junção; "
                            "eventos anteriores à junção não são ajustados.",
                      "en": f"COTAHIST before the first brapi bar ({len(cota)} stocks), linked by the ratio at the junction; "
                            "events before the junction are not adjusted."})
    if no_data:
        notes.append({"pt": f"Sem preços ({len(no_data)}): {', '.join(no_data[:15])}{'…' if len(no_data) > 15 else ''}.",
                      "en": f"No prices ({len(no_data)}): {', '.join(no_data[:15])}{'…' if len(no_data) > 15 else ''}."})
    if uni.get("skipped"):
        notes.append({"pt": f"Fora da B3, ignorados: {', '.join(uni['skipped'][:10])}.",
                      "en": f"Not B3, ignored: {', '.join(uni['skipped'][:10])}."})
    thrust_days = [cal[i] for i in range(i0, len(cal)) if s["thrust"][i]]
    return {
        "universe": {k: v for k, v in uni.items() if k != "rows"} | {"count": len(names), "with_data": len(with_data)},
        "asof": last, "partial": partial, "dates": cal[i0:],
        "index": {"name": "Ibovespa", "ticker": "^BVSP", "values": [_r(x, 2) for x in ix[i0:]]},
        "ew": [_r(x, 3) for x in ew[i0:]],
        "series": series, "thrust_days": thrust_days,
        "snapshot": {k: ({kk: _r(vv) for kk, vv in v.items()} if isinstance(v, dict) else v)
                     for k, v in snapshot(cal, s).items()},
        "signals": signals(cal, s, ix),
        "members": member_rows(uni["rows"], cal, closes, s),
        "history": {"sessions": sessions, "from": cal[0] if cal else None, "years": round(years, 2),
                    "shown_from": cal[i0] if i0 < len(cal) else None},
        "fetch": {k: v for k, v in report.items() if k != "errors"} | {"bootstrap": len(report["bootstrap"])},
        "errors": errors, "notes": notes,
        "source": "B3 carteira do dia (membros) + brapi (preços diários, price_bar)" + (" + COTAHIST" if cota else ""),
        "fetched_at": now_iso(), "stale": bool(errors),
        "definitions": DEFINITIONS,
    }


DEFINITIONS = {
    "pt": "A/D: altas − baixas no dia; linha A/D = soma acumulada. McClellan = MME19 − MME39 de (A−D)/(A+D)×1000; "
          "índice de soma = soma acumulada do oscilador. %>MM n: membros com fechamento acima da média de n pregões. "
          "Novas máximas/mínimas: fechamento acima/abaixo de todos os 251 (52s) ou 19 (20d) fechamentos anteriores. "
          "Vol. alta/baixa = valor negociado das altas ÷ das baixas; TRIN (Arms) = (A/D) ÷ (vol. alta/vol. baixa), > 1 = "
          "pressão vendedora. Thrust de Zweig: MME10 de A/(A+D) sai de < 0,40 para > 0,615 em até 10 pregões. "
          "%1M/%3M: membros com retorno positivo em 21/63 pregões.",
    "en": "A/D: advancers − decliners; A/D line = running sum. McClellan = EMA19 − EMA39 of (A−D)/(A+D)×1000; summation "
          "index = running sum of the oscillator. %>MA n: members closing above their n-session average. New highs/lows: "
          "close above/below every one of the previous 251 (52w) or 19 (20d) closes. Up/down vol = traded value of "
          "advancers ÷ decliners; TRIN (Arms) = (A/D) ÷ (up vol/down vol), > 1 = selling pressure. Zweig thrust: EMA10 "
          "of A/(A+D) moves from < 0.40 to > 0.615 within 10 sessions. %1M/%3M: members with a positive 21/63-session return.",
}


# ------------------------------------------------------------------ route

def h_breadth(q):
    """BRDTH: market breadth of a B3 universe — daily A/D, McClellan, % above MAs, new highs/lows, TRIN, Zweig thrust.

    q: universe= IBOV (default) | IBRA | SMLL | any MEMB index code; tickers= comma list (a W list; overrides universe);
    sector= B3 sector id inside the index (fin, mat, oil, utl, ind, ncy, cyc, hea, tec, com); refresh=1 forces the
    incremental price request now."""
    tickers = [t for t in (q.get("tickers") or "").replace(";", ",").replace(" ", ",").split(",") if t.strip()]
    index = (q.get("universe") or "IBOV").strip() or "IBOV"
    sector = (q.get("sector") or "").strip() or None
    force = q.get("refresh") == "1"
    key = json.dumps([index.upper(), sorted(t.upper() for t in tickers), sector])
    hit = _memo.get(key)
    if hit and not force and time.time() - hit[0] < CACHE_TTL:
        return hit[1]
    data = _flights.do(key, lambda: build(index, tickers or None, sector, force=force))
    _memo[key] = (time.time(), data)
    return data


ROUTES_GET = [(r"^/api/breadth$", h_breadth)]
