"""MNEME — event analogues: today's setup of one stock → the past days that looked most like it → what followed.

No AI. Two modes on GET /api/analogues/<ticker>:

similar (default)
    "Today's setup" is a vector of features computed only from data up to the setup day t (the last session, or
    `asof`):
        r1     last session's return, %                      C_t / C_{t−1} − 1
        gap    opening gap, %                                O_t / C_{t−1} − 1          (None without opens)
        r5     5-session return, %                           C_t / C_{t−5} − 1
        r20    20-session return, %                          C_t / C_{t−20} − 1
        dd52   distance from the 52-week high, %             C_t / max(C_{t−251..t}) − 1   (≤ 0; full window needed)
        rvp    realised-volatility percentile, 0–100         rank of RV20_t among the RV20 of the last 252 sessions
                                                             (RV20 = sample sd of the last 20 daily log returns ×
                                                             √252; share of those ≤ today's, ≥ 126 values needed)
        vol    volume against its average, log ratio         ln(V_t / mean(V_{t−20..t−1}))   (≥ 10 positive days)
    plus three event flags, one per type, 1 when an event of that type has its day 0 on the session:
        RES    earnings release (B3: first ITR/DFP delivery or the press release of the day before — EVTS's
               b3_releases; US: SEC 8-K item 2.02, whose acceptance time sets day 0)
        FR     material fact (CVM IPE "Fato Relevante", re-filings excluded; B3 only)
        DIV    dividend ex-date (B3: brapi's date is the last day with rights → day 0 = next session; US: the ex day)
    Day 0 follows EVTS: CVM dates carry no time of day, so a filing counts after the close by default (timing=amc →
    day 0 = first session after the date; timing=bmo → the date itself or the next session).

    Distance. Each continuous feature is standardised with the mean and sample sd of that security's own history up
    to t (z = (x − μ) / σ; no later day enters the scale; a peer is standardised on its own history, so a peer's
    analogue is "as unusual for it" as today is for the subject). With the features F available today (a feature
    missing today is dropped; a candidate day missing one of F is not comparable) and unit weights:
        d(t, i) = sqrt( ( Σ_{f∈F} (z_tf − z_if)² + P · #event types that differ ) / |F| )
    events=hard (default): a candidate must have the same three flags as today (an earnings day is matched with
    earnings days only), the penalty term is then 0; events=soft: P = 4 per differing type (a mismatch costs as much
    as 2 sd on one feature); events=off: flags ignored.
    Selection. Candidates are sorted by distance and taken greedily, skipping any day within `spacing` sessions of an
    analogue already taken from the same security (default 21 = the longest horizon, so the analogues' forward
    windows do not overlap), until K are kept. A candidate must be at least `spacing` sessions before t (days just
    before t are the same episode and their outcome is not known yet).

event
    Every past day 0 of one event type (`type` = RES, FR or DIV) of the stock (and its peers), thinned greedily so
    that two kept events of one security are at least `spacing` sessions apart (HYPO's non_overlapping rule). Their
    distance to today's setup is shown, not used. entry=prev measures from the close before day 0 (so the event-day
    reaction is included); entry=close (default) from the close of day 0.

What followed. For h ∈ {1, 5, 10, 21} sessions: forward return C_{i+h} / C_b − 1 (b = i, or i − 1 with entry=prev)
on dividend-adjusted closes, only where i + h ≤ t (no outcome after the setup day is used). Per horizon: n, mean,
median, hit rate (share > 0), worst, best, quartiles (linear interpolation), sd and the standard error of the mean,
against the unconditional distribution of the SAME stock (every comparable day of the subject with i + h ≤ t;
overlapping windows) and the excess of the mean; a bootstrap p-value of HYPO (means of n random days from the
unconditional pool). The average path: for k = 0…21 the mean, median and quartiles of the analogues' cumulative
return, with the unconditional mean path for reference. With asof < the last session, the stock's realised forward
returns after asof are shown next to the table.

Honesty. Analogues are a description of the past, not a forecast. K = 20 days give a standard error of the mean of
about sd/√20 ≈ 0.22 sd — at 21 sessions that is several percent for a typical stock, so most differences from the
unconditional mean are noise; the bootstrap p is shown to make that visible. The scale, the choice of features and
of K are researcher choices; peers' analogues mix in other companies; survivorship: only today's tickers.

Rust twins: every numeric core below (pct_change … path_bands) takes and returns plain lists of floats / ints.
"""

import math
import re
from bisect import bisect_left, bisect_right
from datetime import date, timedelta

from . import kvcache
from .net import now_iso

VERSION = 1
FEATURES = ("r1", "gap", "r5", "r20", "dd52", "rvp", "vol")
FEATURE_NAMES = {
    "r1": ("Retorno do último pregão", "Last session's return"), "gap": ("Gap de abertura", "Opening gap"),
    "r5": ("Retorno em 5 pregões", "5-session return"), "r20": ("Retorno em 20 pregões", "20-session return"),
    "dd52": ("Distância da máxima de 52 semanas", "Distance from the 52-week high"),
    "rvp": ("Percentil da vol realizada (20d em 1 ano)", "Realised-vol percentile (20d within 1 year)"),
    "vol": ("Volume / média de 20 pregões (log)", "Volume / 20-session mean (log)"),
}
FEATURE_UNITS = {"r1": "pct", "gap": "pct", "r5": "pct", "r20": "pct", "dd52": "pct", "rvp": "pctile", "vol": "log"}
EVENT_TYPES = ("RES", "FR", "DIV")
EVENT_NAMES = {"RES": ("Divulgação de resultados", "Earnings release"), "FR": ("Fato relevante", "Material fact"),
               "DIV": ("Data ex de proventos", "Dividend ex-date")}
HORIZONS = (1, 5, 10, 21)
K_DEFAULT, K_MIN, K_MAX = 20, 5, 60
SPACING_DEFAULT, SPACING_MAX = 21, 126
YEARS_DEFAULT, YEARS_MIN, YEARS_MAX = 10, 2, 25
MAX_PEERS = 5
PENALTY = 4.0
HIGH_N, RV_N, RANK_N, VOL_N = 252, 20, 252, 20
MIN_SCALE = 30           # values needed to standardise a feature
EVENTS_TTL = 12 * 3600
TICKER_RE = re.compile(r"^[A-Za-z0-9.\-^=_]{1,24}$")


# ================================================================== kernels (pure, plain lists)

def pct_change(c: list[float], n: int) -> list[float | None]:
    """(c[i] / c[i−n] − 1) · 100, None for the first n days or a non-positive base."""
    return [None if i < n or not c[i - n] or c[i - n] <= 0 else (c[i] / c[i - n] - 1) * 100 for i in range(len(c))]


def gap_pct(o: list[float | None], c: list[float]) -> list[float | None]:
    """(o[i] / c[i−1] − 1) · 100; None without an open."""
    return [None if i == 0 or not o[i] or o[i] <= 0 or not c[i - 1] or c[i - 1] <= 0 else (o[i] / c[i - 1] - 1) * 100
            for i in range(len(c))]


def dist_high(c: list[float], n: int = HIGH_N) -> list[float | None]:
    """(c[i] / max(c[i−n+1..i]) − 1) · 100, only with a full window (monotonic deque, O(N))."""
    out: list[float | None] = [None] * len(c)
    dq: list[int] = []   # indices with decreasing closes
    head = 0
    for i, x in enumerate(c):
        while len(dq) > head and c[dq[-1]] <= x:
            dq.pop()
        dq.append(i)
        if dq[head] <= i - n:
            head += 1
        if i >= n - 1 and c[dq[head]] > 0:
            out[i] = (x / c[dq[head]] - 1) * 100
    return out


def realised_vol(c: list[float], n: int = RV_N) -> list[float | None]:
    """Annualised % sd (n − 1 denominator) of the last n daily log returns ending at i."""
    lr: list[float | None] = [None] + [math.log(c[i] / c[i - 1]) if c[i] > 0 and c[i - 1] > 0 else None
                                       for i in range(1, len(c))]
    out: list[float | None] = [None] * len(c)
    for i in range(n, len(c)):
        w = lr[i - n + 1:i + 1]
        if any(x is None for x in w):
            continue
        m = math.fsum(w) / n
        out[i] = math.sqrt(math.fsum((x - m) ** 2 for x in w) / (n - 1)) * math.sqrt(252) * 100
    return out


def trailing_rank(x: list[float | None], n: int = RANK_N, min_count: int = RANK_N // 2) -> list[float | None]:
    """Percentile (0–100) of x[i] among the non-missing x[i−n+1..i] (share ≤ x[i]); None with < min_count values."""
    out: list[float | None] = [None] * len(x)
    for i, v in enumerate(x):
        if v is None:
            continue
        w = [y for y in x[max(0, i - n + 1):i + 1] if y is not None]
        if len(w) >= min_count:
            out[i] = 100.0 * sum(1 for y in w if y <= v) / len(w)
    return out


def volume_ratio(v: list[float | None], n: int = VOL_N, min_count: int = VOL_N // 2) -> list[float | None]:
    """ln(v[i] / mean of the positive v[i−n..i−1]); None without volume today or with < min_count positive days."""
    out: list[float | None] = [None] * len(v)
    for i in range(n, len(v)):
        if not v[i] or v[i] <= 0:
            continue
        w = [y for y in v[i - n:i] if y and y > 0]
        if len(w) >= min_count:
            m = math.fsum(w) / len(w)
            out[i] = math.log(v[i] / m)
    return out


def percentile_of(col: list[float | None], upto: int, value: float | None) -> float | None:
    """Share (0–100) of the non-missing col[0..upto] that are ≤ value."""
    if value is None:
        return None
    w = [y for y in col[:upto + 1] if y is not None]
    return 100.0 * sum(1 for y in w if y <= value) / len(w) if w else None


def scale(col: list[float | None], upto: int, min_count: int = MIN_SCALE) -> tuple[float | None, float | None]:
    """Mean and sample sd of the non-missing col[0..upto]; (None, None) with too few values or no variation."""
    w = [y for y in col[:upto + 1] if y is not None]
    if len(w) < min_count:
        return None, None
    m = math.fsum(w) / len(w)
    sd = math.sqrt(math.fsum((y - m) ** 2 for y in w) / (len(w) - 1))
    return (m, sd) if sd > 0 else (None, None)


def zcol(col: list[float | None], mean: float | None, sd: float | None) -> list[float | None]:
    if mean is None or sd is None:
        return [None] * len(col)
    return [None if y is None else (y - mean) / sd for y in col]


def distances(zs: list[list[float | None]], target: list[float | None], flags: list[list[int | None]],
              tflags: list[int | None], mode: str = "hard", penalty: float = PENALTY) -> list[float | None]:
    """Distance of every row to the target (see the module doc). zs / flags are column-major (feature × day);
    target[k] None drops feature k; a row missing a used feature, or (hard) with different flags, is None.
    A flag column or target flag that is None (unknown) makes the row None unless mode is 'off'."""
    used = [k for k, z in enumerate(target) if z is not None]
    if not used:
        return [None] * (len(zs[0]) if zs else 0)
    n = len(zs[used[0]])
    out: list[float | None] = []
    for i in range(n):
        acc = []
        ok = True
        for k in used:
            z = zs[k][i]
            if z is None:
                ok = False
                break
            acc.append((target[k] - z) ** 2)
        if ok and mode != "off":
            for e, tf in enumerate(tflags):
                f = flags[e][i]
                if tf is None or f is None:
                    ok = False
                    break
                if f != tf:
                    if mode == "hard":
                        ok = False
                        break
                    acc.append(penalty)
        out.append(math.sqrt(math.fsum(acc) / len(used)) if ok else None)
    return out


def pick_spaced(dist: list[float | None], group: list[int], pos: list[int], k: int, spacing: int) -> list[int]:
    """Greedy nearest-first selection of up to k rows: a row is skipped when a kept row of the same group lies fewer
    than `spacing` positions away. Ties broken by the later position (the more recent day). Returns row indices in
    the order taken."""
    order = sorted((i for i, d in enumerate(dist) if d is not None), key=lambda i: (dist[i], -pos[i], group[i]))
    kept: list[int] = []
    for i in order:
        if len(kept) >= k:
            break
        if any(group[j] == group[i] and abs(pos[j] - pos[i]) < spacing for j in kept):
            continue
        kept.append(i)
    return kept


def forward(c: list[float], idx: list[int], h: int, lag: int = 0, last: int | None = None) -> list[float | None]:
    """(c[i+h] / c[i−lag] − 1) · 100 for each i, None when i + h > last (default: the series end) or i − lag < 0."""
    last = len(c) - 1 if last is None else last
    return [None if i + h > last or i - lag < 0 or c[i - lag] <= 0 else (c[i + h] / c[i - lag] - 1) * 100 for i in idx]


def quantile(xs_sorted: list[float], q: float) -> float:
    """Linear interpolation between order statistics (same rule as hypo.quantile)."""
    pos = q * (len(xs_sorted) - 1)
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(xs_sorted) - 1)
    return xs_sorted[lo] + (xs_sorted[hi] - xs_sorted[lo]) * (pos - lo)


def summary(xs: list[float]) -> list[float | None]:
    """[n, mean, median, hit, worst, best, q25, q75, sd, se] of a list (empty → n 0 and None elsewhere)."""
    n = len(xs)
    if not n:
        return [0] + [None] * 9
    s = sorted(xs)
    m = math.fsum(xs) / n
    sd = math.sqrt(math.fsum((x - m) ** 2 for x in xs) / (n - 1)) if n > 1 else None
    return [n, m, quantile(s, 0.5), sum(1 for x in xs if x > 0) / n, s[0], s[-1], quantile(s, 0.25), quantile(s, 0.75),
            sd, sd / math.sqrt(n) if sd is not None else None]


SUMMARY_KEYS = ("n", "mean", "median", "hit", "worst", "best", "q25", "q75", "sd", "se")


def path_bands(rows: list[list[float | None]]) -> list[list[float | None]]:
    """Column-wise over equal-length rows: [mean, q25, median, q75, n] per column (None where no value)."""
    if not rows:
        return []
    out = []
    for k in range(len(rows[0])):
        col = sorted(r[k] for r in rows if r[k] is not None)
        if not col:
            out.append([None, None, None, None, 0])
            continue
        out.append([math.fsum(col) / len(col), quantile(col, 0.25), quantile(col, 0.5), quantile(col, 0.75), len(col)])
    return out


def event_flags(n: int, day0s: list[int] | None) -> list[int | None]:
    """1 on the sessions in day0s, 0 elsewhere; all None when the event list is unknown."""
    if day0s is None:
        return [None] * n
    out: list[int | None] = [0] * n
    for i in day0s:
        if 0 <= i < n:
            out[i] = 1
    return out


def thin(idx: list[int], spacing: int) -> list[int]:
    """Keep an event only when it is ≥ spacing sessions after the previous kept one (hypo.non_overlapping)."""
    from .hypo import non_overlapping
    return non_overlapping(sorted(set(idx)), max(1, spacing))


# ================================================================== assembly (no I/O)

def day0_index(dates: list[str], when: str, timing: str) -> int | None:
    """EVTS's rule: after the close (amc) → the first session after `when`; else the first on or after it."""
    i = bisect_right(dates, when) if timing == "amc" else bisect_left(dates, when)
    return i if i < len(dates) else None


def feature_columns(s: dict) -> dict[str, list[float | None]]:
    c, o, v = s["close"], s["open"], s["volume"]
    return {"r1": pct_change(c, 1), "gap": gap_pct(o, c), "r5": pct_change(c, 5), "r20": pct_change(c, 20),
            "dd52": dist_high(c, HIGH_N), "rvp": trailing_rank(realised_vol(c, RV_N), RANK_N), "vol": volume_ratio(v, VOL_N)}


def _prep(s: dict, feats: tuple, timing: str) -> dict:
    """Columns, scales, z-scores and event flags of one series (already cut at its setup day)."""
    n = len(s["dates"])
    t = n - 1
    cols = feature_columns(s)
    zs, scales = [], []
    for f in feats:
        m, sd = scale(cols[f], t)
        scales.append((m, sd))
        zs.append(zcol(cols[f], m, sd))
    day0: dict[str, list[int] | None] = {}
    rows_by_d0: dict[int, list[dict]] = {}
    for typ in EVENT_TYPES:
        evs = (s.get("events") or {}).get(typ)
        if evs is None:
            day0[typ] = None
            continue
        ks = []
        for e in evs:
            k = day0_index(s["dates"], e["date"], e.get("timing") or timing)
            if k is not None:
                ks.append(k)
                rows_by_d0.setdefault(k, []).append({**e, "type": typ})
        day0[typ] = sorted(set(ks))
    flags = [event_flags(n, day0[typ]) for typ in EVENT_TYPES]
    return {"cols": cols, "zs": zs, "scales": scales, "day0": day0, "flags": flags, "t": t, "ev_rows": rows_by_d0}


def _r(x, d=4):
    return None if x is None else round(x, d)


def analyse(subject: dict, peers: list[dict], opt: dict, full_subject: dict | None = None) -> dict:
    """The MNEME payload. Series: {ticker, name, dates, close, open, volume, events: {type: [{date, timing, subject,
    link}]} | {type: None}} cut at the setup day (the subject's last date). `full_subject`: the uncut subject, for the
    realised forward returns after asof."""
    feats = tuple(opt["features"])
    mode, ev_mode, k, spacing, lag = opt["mode"], opt["events"], opt["k"], opt["spacing"], opt["lag"]
    H = max(HORIZONS)
    S = _prep(subject, feats, opt["timing"])
    t = S["t"]
    if t < 30:
        raise ValueError(f"{subject['ticker']}: histórico curto demais ({t + 1} pregões) / history too short ({t + 1} sessions)")
    target = [S["zs"][j][t] for j in range(len(feats))]
    tflags = [f[t] for f in S["flags"]]
    setup_feats = []
    for j, f in enumerate(feats):
        val = S["cols"][f][t]
        setup_feats.append({"id": f, "pt": FEATURE_NAMES[f][0], "en": FEATURE_NAMES[f][1], "unit": FEATURE_UNITS[f],
                            "value": _r(val), "pct": _r(percentile_of(S["cols"][f], t, val), 1), "z": _r(target[j], 3),
                            "mean": _r(S["scales"][j][0]), "sd": _r(S["scales"][j][1]), "used": target[j] is not None})
    setup_events = [{"type": typ, "pt": EVENT_NAMES[typ][0], "en": EVENT_NAMES[typ][1],
                     "on": None if tflags[e] is None else bool(tflags[e]), "known": S["day0"][typ] is not None,
                     "subjects": [x.get("subject") for x in S["ev_rows"].get(t, []) if x["type"] == typ]}
                    for e, typ in enumerate(EVENT_TYPES)]
    if mode == "similar" and not any(x is not None for x in target):
        raise ValueError("nenhuma característica do dia pôde ser calculada (histórico curto?) / no feature of the day "
                         "could be computed (short history?)")
    # event types matched: those whose list is known for the subject (an unknown type is dropped and said)
    active = [e for e, typ in enumerate(EVENT_TYPES) if S["day0"][typ] is not None] if ev_mode != "off" else []
    # candidates across the subject and its peers
    series = [(subject, S)] + [(p, _prep(p, feats, opt["timing"])) for p in peers]
    dist_all, group, pos = [], [], []
    notes_peer = []
    for g, (s, P) in enumerate(series):
        n = len(s["dates"])
        last_ok = P["t"] - spacing           # a candidate is at least `spacing` sessions before its setup day
        d = distances(P["zs"], target, [P["flags"][e] for e in active], [tflags[e] for e in active],
                      ev_mode if active else "off")
        if mode == "event":
            typ = opt["type"]
            if P["day0"][typ] is None:
                notes_peer.append(s["ticker"])
                continue
            soft = distances(P["zs"], target, P["flags"], [], "off")
            for i in thin([i for i in P["day0"][typ] if i <= P["t"] - 1], spacing):
                dist_all.append(soft[i])
                group.append(g)
                pos.append(i)
            continue
        if g > 0 and any(P["day0"][EVENT_TYPES[e]] is None for e in active):
            notes_peer.append(s["ticker"])   # its rows are None (unknown flags): left out
        for i in range(n):
            if i <= last_ok and d[i] is not None:
                dist_all.append(d[i])
                group.append(g)
                pos.append(i)
    if mode == "event":
        chosen = sorted(range(len(pos)), key=lambda r: (series[group[r]][0]["dates"][pos[r]]), reverse=True)
        candidates = len(pos)
    else:
        chosen = pick_spaced(dist_all, group, pos, k, spacing)
        candidates = len(pos)
    # what followed
    analogues, path_rows = [], []
    fwd_by_h: list[list[float]] = [[] for _ in HORIZONS]
    for r in chosen:
        s, P = series[group[r]]
        i = pos[r]
        c = s["close"]
        fw = [forward(c, [i], h, lag, P["t"])[0] for h in HORIZONS]
        for j, x in enumerate(fw):
            if x is not None:
                fwd_by_h[j].append(x)
        path_rows.append([forward(c, [i], kk, lag, P["t"])[0] for kk in range(H + 1)])
        evs = P["ev_rows"].get(i, [])
        analogues.append({
            "ticker": s["ticker"], "date": s["dates"][i], "distance": _r(dist_all[r], 3),
            "features": [_r(P["cols"][f][i]) for f in feats],
            "events": sorted({x["type"] for x in evs}, key=EVENT_TYPES.index),
            "subjects": [str(x.get("subject") or "")[:160] for x in evs][:3],
            "links": [x["link"] for x in evs if isinstance(x.get("link"), str) and re.match(r"^https?://", x["link"])][:1],
            "fwd": [_r(x) for x in fw]})
    # the unconditional distribution of the subject
    comparable = [i for i in range(t + 1) if all(S["zs"][j][i] is not None for j in range(len(feats)) if target[j] is not None)]
    if not comparable:
        comparable = list(range(1, t + 1))
    from .hypo import bootstrap_p
    table = []
    for j, h in enumerate(HORIZONS):
        pool = [x for x in forward(subject["close"], comparable, h, lag, t) if x is not None]
        a = dict(zip(SUMMARY_KEYS, summary(fwd_by_h[j])))
        u = dict(zip(SUMMARY_KEYS, summary(pool)))
        bs = bootstrap_p(fwd_by_h[j], pool, seed=20261117 + h) if len(fwd_by_h[j]) >= 2 else {"p": None}
        row = {"h": h, **{kk: _r(v) for kk, v in a.items()}, **{f"u_{kk}": _r(v) for kk, v in u.items()},
               "excess": _r(a["mean"] - u["mean"]) if a["mean"] is not None and u["mean"] is not None else None,
               "boot_p": _r(bs["p"], 4), "strength": _strength(a["n"])}
        if full_subject is not None and len(full_subject["dates"]) > t + 1:
            fc = full_subject["close"]
            row["realised"] = _r(forward(fc, [t], h, lag)[0])
        table.append(row)
    bands = path_bands(path_rows)
    u_path = []
    for kk in range(H + 1):
        xs = [x for x in forward(subject["close"], comparable, kk, lag, t) if x is not None]
        u_path.append(_r(math.fsum(xs) / len(xs)) if xs else None)
    path = {"k": list(range(H + 1)), "mean": [_r(b[0]) for b in bands], "q25": [_r(b[1]) for b in bands],
            "median": [_r(b[2]) for b in bands], "q75": [_r(b[3]) for b in bands], "n": [b[4] for b in bands],
            "u_mean": u_path}
    return {"setup": {"date": subject["dates"][t], "features": setup_feats, "events": setup_events},
            "analogues": analogues, "table": table, "path": path, "candidates": candidates,
            "peers_without_events": notes_peer, "feature_ids": list(feats),
            "matched_events": [EVENT_TYPES[e] for e in active] if mode == "similar" else [],
            "start": subject["dates"][0], "sessions": t + 1}


def _strength(n: int) -> str:
    return "none" if n == 0 else "very_weak" if n < 10 else "weak" if n < 30 else "moderate" if n < 100 else "fair"


# ================================================================== data

def _cut_date(years: int) -> str:
    return (date.today() - timedelta(days=round(366 * years))).isoformat()


def load_prices(ticker: str, years: int) -> dict:
    """Dividend-adjusted closes, opens adjusted by the same factor, raw volumes and the proceeds list, through the
    CHART price path (app.h_prices), like HYPO."""
    from .app import h_prices  # lazy: app imports this module
    t = ticker.upper()
    d = h_prices({"years": str(years)}, t)
    ds, cs, os_, vs = [], [], [], []
    for b in d.get("bars") or []:
        c = b.get("close")
        if not c or c <= 0:
            continue
        adj = b.get("adj_close") or c
        f = adj / c
        o = b.get("open")
        ds.append(b["date"])
        cs.append(adj)
        os_.append(o * f if o and o > 0 else None)
        vs.append(b.get("volume") if (b.get("volume") or 0) > 0 else None)
    if len(ds) < 60:
        raise LookupError(f"{t}: histórico de preços insuficiente ({len(ds)} pregões) / {t}: insufficient price history ({len(ds)} sessions)")
    sec = d.get("security") or {}
    return {"ticker": t, "name": sec.get("name"), "dates": ds, "close": cs, "open": os_, "volume": vs,
            "dividends": d.get("dividends") or [], "source": " + ".join(d.get("sources") or [])}


def load_events(ticker: str, dividends: list[dict], since: str, until: str) -> tuple[dict, list[str]]:
    """{RES|FR|DIV: [{date, timing, subject, link}] | None (unknown)} through EVTS's own collectors; filings cached
    EVENTS_TTL. Errors are returned as text, never raised."""
    from . import events as E
    errs: list[str] = []
    out: dict = {typ: None for typ in EVENT_TYPES}
    try:
        sec = E._security(ticker)
    except Exception as e:  # noqa: BLE001 — an unknown security: no events, said on screen
        return out, [f"{ticker}: {e}"]
    try:
        out["DIV"] = [{k: e.get(k) for k in ("date", "timing", "subject", "link")}
                      for e in E._events_for(sec, ["DIV"], since, until, {}, [], dividends)]
    except Exception as e:  # noqa: BLE001
        errs.append(f"{ticker} DIV: {e}")

    def fetch():
        res: dict = {}
        if sec["market"] == "BR":
            if not sec.get("cd_cvm"):
                return {"RES": None, "FR": None, "error": "sem código CVM / no CVM code"}
            from .sources import cvm_events
            ipe = cvm_events.ipe_range({sec["cd_cvm"]}, int(since[:4]), int(until[:4])).get(sec["cd_cvm"], [])
            for typ in ("RES", "FR"):
                res[typ] = [{k: e.get(k) for k in ("date", "timing", "subject", "link")}
                            for e in E._events_for(sec, [typ], since, until, {}, ipe, [])]
        else:
            res["RES"] = [{k: e.get(k) for k in ("date", "timing", "subject", "link")}
                          for e in E._events_for(sec, ["RES"], since, until, {}, [], [])] if sec.get("cik") else None
            res["FR"] = None   # a CVM document: not defined for US stocks
        return res
    try:
        data, _, _ = kvcache.cached(f"mneme:events:v{VERSION}:{sec['ticker']}:{since}:{until}", EVENTS_TTL, fetch)
        for typ in ("RES", "FR"):
            out[typ] = data.get(typ)
        if data.get("error"):
            errs.append(f"{ticker}: {data['error']}")
    except Exception as e:  # noqa: BLE001
        errs.append(f"{ticker} RES/FR: {e}")
    return out, errs


def _cut(s: dict, asof: str | None) -> dict:
    if not asof:
        return s
    n = bisect_right(s["dates"], asof)
    return {**s, **{k: s[k][:n] for k in ("dates", "close", "open", "volume")}}


# ================================================================== options

def _int(v, name: str, lo: int, hi: int, default: int) -> int:
    if v in (None, ""):
        return default
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{name}: inteiro entre {lo} e {hi} / {name}: integer between {lo} and {hi}") from None
    if f != int(f) or not lo <= int(f) <= hi:
        raise ValueError(f"{name}: inteiro entre {lo} e {hi} / {name}: integer between {lo} and {hi}")
    return int(f)


def options(q: dict) -> dict:
    """Validated query parameters (see h_analogues)."""
    mode = (q.get("mode") or "similar").lower()
    if mode not in ("similar", "event"):
        raise ValueError("mode: similar ou event / mode: similar or event")
    typ = (q.get("type") or "").upper() or None
    if mode == "event" and typ not in EVENT_TYPES:
        raise ValueError(f"type ∈ {', '.join(EVENT_TYPES)} no modo event / type ∈ {', '.join(EVENT_TYPES)} in event mode")
    ev = (q.get("events") or "hard").lower()
    if ev not in ("hard", "soft", "off"):
        raise ValueError("events: hard, soft ou off / events: hard, soft or off")
    feats = [f.strip().lower() for f in (q.get("features") or "").split(",") if f.strip()] or list(FEATURES)
    bad = [f for f in feats if f not in FEATURES]
    if bad:
        raise ValueError(f"features ⊂ {', '.join(FEATURES)} / features ⊂ {', '.join(FEATURES)}")
    feats = [f for f in FEATURES if f in feats]
    peers = []
    for p in re.split(r"[,\s;]+", (q.get("peers") or "").upper()):
        if p and p not in peers:
            if not TICKER_RE.match(p):
                raise ValueError(f"peer inválido: {p!r} / invalid peer: {p!r}")
            peers.append(p)
    if len(peers) > MAX_PEERS:
        raise ValueError(f"no máximo {MAX_PEERS} pares / at most {MAX_PEERS} peers")
    asof = (q.get("asof") or "").strip() or None
    if asof:
        try:
            asof = date.fromisoformat(asof).isoformat()
        except ValueError:
            raise ValueError("asof: data AAAA-MM-DD / asof: a YYYY-MM-DD date") from None
    timing = (q.get("timing") or "amc").lower()
    if timing not in ("amc", "bmo"):
        raise ValueError("timing: amc ou bmo / timing: amc or bmo")
    entry = (q.get("entry") or "close").lower()
    if entry not in ("close", "prev"):
        raise ValueError("entry: close ou prev / entry: close or prev")
    if entry == "prev" and mode != "event":
        raise ValueError("entry=prev só no modo event / entry=prev only in event mode")
    return {"mode": mode, "type": typ, "events": ev, "features": feats, "peers": peers, "asof": asof, "timing": timing,
            "entry": entry, "lag": 1 if entry == "prev" else 0,
            "k": _int(q.get("k"), "k", K_MIN, K_MAX, K_DEFAULT),
            "spacing": _int(q.get("spacing"), "spacing", 1, SPACING_MAX, SPACING_DEFAULT),
            "years": _int(q.get("years"), "years", YEARS_MIN, YEARS_MAX, YEARS_DEFAULT)}


# ================================================================== route

def _notes(opt: dict, res: dict, errors: list[str]) -> list[dict]:
    n21 = next((r for r in res["table"] if r["h"] == 21), None)
    out = [{"pt": "Descrição do passado, não previsão: os análogos mostram o que aconteceu depois de dias parecidos; o "
                  "movimento de hoje pode ser outro.",
            "en": "A description of the past, not a forecast: the analogues show what happened after similar days; "
                  "today's move may differ."}]
    if n21 and n21["n"]:
        se = n21.get("se")
        out.append({"pt": f"Amostra pequena: {n21['n']} análogos em 21 pregões; erro-padrão da média ≈ "
                          f"{'—' if se is None else f'{se:.1f}'} p.p. Diferenças menores que ~2 erros-padrão do retorno "
                          "incondicional são compatíveis com acaso (veja o p bootstrap).",
                    "en": f"Small sample: {n21['n']} analogues at 21 sessions; standard error of the mean ≈ "
                          f"{'—' if se is None else f'{se:.1f}'} pp. Differences smaller than ~2 standard errors from the "
                          "unconditional return are consistent with chance (see the bootstrap p)."})
    out.append({"pt": "Características calculadas só com dados até o dia do setup; escala (média e desvio) do próprio "
                      "histórico até esse dia; retornos futuros em fechamentos ajustados por proventos, só até esse dia.",
                "en": "Features use data up to the setup day only; the scale (mean and sd) is the security's own history "
                      "up to that day; forward returns on dividend-adjusted closes, only up to that day."})
    out.append({"pt": f"Espaçamento mínimo de {opt['spacing']} pregões entre análogos do mesmo ativo; a amostra "
                      "incondicional usa todos os dias (janelas sobrepostas).",
                "en": f"Minimum spacing of {opt['spacing']} sessions between analogues of one security; the unconditional "
                      "sample uses every day (overlapping windows)."})
    out.append({"pt": "Dia 0 dos eventos: datas da CVM sem hora contam após o fechamento (pregão seguinte) com timing=amc; "
                      "data ex de proventos da B3 = pregão seguinte à data-com. Fato relevante só na B3.",
                "en": "Event day 0: CVM dates without a time count after the close (next session) with timing=amc; B3 "
                      "dividend ex-date = the session after the last day with rights. Material facts only on B3."})
    if opt["peers"]:
        out.append({"pt": "Pares: análogos de outras empresas, cada uma na sua própria escala; a distribuição incondicional "
                          "é só a do ativo principal.",
                    "en": "Peers: analogues from other companies, each on its own scale; the unconditional distribution "
                          "is the subject's only."})
    out.append({"pt": "Viés de sobrevivência: só tickers negociados hoje.", "en": "Survivorship: only tickers traded today."})
    for e in errors:
        out.append({"pt": f"Fonte: {e}", "en": f"Source: {e}"})
    return out


def analogues_for(ticker: str, opt: dict) -> dict:
    t = ticker.upper()
    if not TICKER_RE.match(t):
        raise ValueError(f"ticker inválido: {ticker!r} / invalid ticker: {ticker!r}")
    years_load = opt["years"] + 1          # one year of warm-up for the 52-week windows
    full = load_prices(t, years_load)
    if opt["asof"] and opt["asof"] < full["dates"][0]:
        raise ValueError("asof antes do início do histórico / asof before the start of the history")
    since, until = full["dates"][0], opt["asof"] or full["dates"][-1]
    errors: list[str] = []
    ev, errs = load_events(t, full["dividends"], since, until)
    errors += errs
    full["events"] = ev
    subject = _cut(full, opt["asof"])
    peers, srcs = [], {t: full["source"]}
    for p in opt["peers"]:
        if p == t:
            continue
        try:
            ps = load_prices(p, years_load)
            pev, perrs = load_events(p, ps["dividends"], ps["dates"][0], until)
            errors += perrs
            ps["events"] = pev
            peers.append(_cut(ps, opt["asof"]))
            srcs[p] = ps["source"]
        except Exception as e:  # noqa: BLE001 — a peer that fails is left out and named
            errors.append(f"{p}: {e}")
    res = analyse(subject, peers, opt, full if opt["asof"] else None)
    return {"ticker": t, "name": full.get("name"), "mode": opt["mode"], "type": opt["type"],
            "params": {k: opt[k] for k in ("k", "spacing", "years", "events", "timing", "entry", "asof", "features")},
            "peers": [p["ticker"] for p in peers], "horizons": list(HORIZONS),
            "feature_names": {f: FEATURE_NAMES[f] for f in FEATURES}, "event_names": EVENT_NAMES,
            "last_date": full["dates"][-1], **res, "sources": srcs, "errors": errors,
            "notes": _notes(opt, res, errors), "computed_at": now_iso()}


def h_analogues(q: dict, ticker: str) -> dict:
    """MNEME: today's setup of a stock → the K most similar past days (and peers') → the forward returns that followed,
    against the stock's unconditional distribution. No AI.

    GET /api/analogues/<ticker>?mode=similar|event&type=RES|FR|DIV&k=20&spacing=21&years=10&peers=A,B&features=r1,gap,
    r5,r20,dd52,rvp,vol&events=hard|soft|off&asof=YYYY-MM-DD&timing=amc|bmo&entry=close|prev — see the module doc."""
    return analogues_for(ticker, options(q or {}))


ROUTES_GET = [
    (r"^/api/analogues/([A-Za-z0-9.\-^=_]+)$", h_analogues),
]
