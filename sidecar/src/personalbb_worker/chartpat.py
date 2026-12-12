"""LTEC / CTEC: classical chart-pattern recognition over daily OHLC bars — one security (pivots, patterns, an
in-sample hit rate per pattern type) or the members of an index (each name's most recent pattern).

Everything here is a pure function of the bars it is given; the routes only load the CHART bars (techscreen.load:
app.h_prices, memoised, split-restated, NOT dividend-adjusted) and cut them at the as-of date. The rules, with every
tolerance, are in docs/chartpat.md; the constants below carry a one-line comment each.

Method
  1. Swing pivots by a zigzag on highs and lows. A high pivot is confirmed on the first bar whose low is at least the
     threshold below the highest high since the last low pivot (and the mirror for a low pivot). Threshold = swing %
     of the extreme ("pct:5") or a multiple of the Wilder ATR(14) on the extreme's bar ("atr:2.5"). A pivot is known
     only from its confirmation bar on: that is the date patterns may use it (no look-ahead). The running extreme
     after the last confirmed pivot is returned apart ("tentative") and never used by a pattern.
  2. Each detector reads the latest pivots when a pivot is confirmed (H&S, double/triple tops, triangles, wedges,
     rectangles) or walks forward bar by bar from an anchor (flags/pennants from a pole top, cup and handle from a
     high pivot). Bottoms are the tops of the mirrored series (prices negated), so every rule is written once.
  3. A tracker walks the bars after detection: forming → confirmed (a CLOSE beyond the breakout line by BREAK_PCT)
     → target reached (intraday high/low touches the target) | failed (a close back inside the breakout line by
     BREAK_PCT, or beyond the invalidation level). A forming pattern fails when price closes beyond its invalidation
     level/line, or expires (no breakout within its window, or past a triangle's apex).
  4. Overlapping detections of the same type (spans sharing ≥ OVERLAP_MIN of the shorter one) are reduced to the
     best quality.
  5. Hit rate per type, in-sample on the same security: confirmed patterns whose target was touched before a close
     beyond the invalidation level, within HIT_BARS bars of the breakout; open cases (fewer bars) are left out.

No look-ahead: pivots are used only from their confirmation bar, detectors and the tracker read bars up to the as-of
bar, so analyze(bars, asof=D) equals analyze(bars cut at D) whatever comes after D (tests check this).
"""

import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from .net import now_iso

# ------------------------------------------------------------------ constants (rules and tolerances)

ATR_N = 14               # Wilder ATR period of the ATR-multiple zigzag
SWING_DEFAULT = ("atr", 2.5)  # zigzag threshold: 2.5 × ATR(14) (≈ 5 % on a stock with a 2 % daily range)
SWING_PCT_RANGE = (1.0, 30.0)  # accepted % thresholds
SWING_ATR_RANGE = (0.5, 10.0)  # accepted ATR multiples
BREAK_PCT = 0.005        # breakout / back-inside: a CLOSE beyond the line by ≥ 0.5 % of the line's value
MIN_HEIGHT_PCT = 0.03    # a pattern's height must be ≥ 3 % of price (smaller ones are noise)
EXPIRY_MIN, EXPIRY_MAX = 20, 120  # a forming pattern expires after clip(its span, 20, 120) bars without breakout
OVERLAP_MIN = 0.5        # same-type patterns whose spans overlap by ≥ 50 % of the shorter one: keep the best
TOUCH_TOL = 0.01         # a bar "touches" a boundary when its high (upper) / low (lower) is within 1 % of the line
VOL_N = 20               # breakout volume ÷ mean volume of the 20 bars before it (same source only)
HIT_BARS = 60            # hit-rate horizon after the breakout, in bars
QUALITY_W = {"symmetry": 0.3, "fit": 0.3, "touches": 0.2, "volume": 0.2}  # renormalised over the parts present

# head and shoulders (top; the inverse is the mirror)
HS_HEAD_MIN = 0.15       # head above the higher shoulder by ≥ 15 % of the head's height over the neckline
HS_SHOULDER_MIN = 0.25   # each shoulder ≥ 25 % of the head's height above the neckline
HS_SHOULDER_TOL = 0.5    # |left − right shoulder| ≤ 50 % of the head's height
HS_NECK_TOL = 0.5        # |neckline drift between its two lows| ≤ 50 % of the head's height
HS_TIME_RATIO = 2.5      # bars shoulder→head vs head→shoulder within a factor 2.5

# double / triple top (bottom = mirror)
DT_TOL = 0.03            # the two peaks within 3 % of the higher one
DT_MIN_BARS, DT_MAX_BARS = 10, 250  # bars between the two peaks
TT_TOL = 0.03            # the three peaks within 3 % of their mean ((max − min) / mean)
TT_MIN_GAP, TT_MAX_BARS = 5, 300    # bars between consecutive peaks ≥ 5; first to last peak ≤ 300

# triangles, wedges, rectangles (lines through the last 4–6 alternating pivots)
LINE_WINDOWS = (4, 5, 6) # pivots per window (≥ 2 highs and ≥ 2 lows)
LINE_MIN_BARS, LINE_MAX_BARS = 15, 300  # first to last pivot
LINE_FIT_MAX = 0.2       # every pivot within 20 % of the starting height from its least-squares line
LINE_FIT_TOL = 0.15      # fit score = 1 − RMS residual / (15 % of the starting height)
FLAT_TOL = 0.2           # a line is flat when it drifts ≤ 20 % of the starting height over the pattern
CONVERGE_MAX = 0.75      # triangles / wedges: width at the last pivot ≤ 75 % of the starting width
RECT_WIDTH = (0.75, 1.33)  # rectangle: width at the last pivot within these multiples of the starting width

# flags and pennants (bull; bear = mirror)
POLE_MIN_PCT = 0.08      # pole: rise ≥ 8 % from its low
POLE_MIN_BARS, POLE_MAX_BARS = 2, 15  # pole length in bars (top must be the highest high of the 15 bars before it)
FLAG_MIN_BARS, FLAG_MAX_BARS = 5, 20  # consolidation length before a breakout
FLAG_MAX_RETRACE = 0.5   # closes in the consolidation stay above top − 50 % of the pole (also the invalidation)
FLAG_MAX_HEIGHT = 0.5    # consolidation range (max high − min low) ≤ 50 % of the pole
FLAG_SLOPE_MAX = 0.01    # flag lines may not rise more than 1 % of the pole per bar (flat or against the pole)
FLAG_SLOPE_DOWN = 0.08   # …nor fall more than 8 % of the pole per bar
FLAG_PARALLEL = (0.5, 2.0)  # flag: end width / start width of the fitted lines
PENNANT_CONV = 0.6       # pennant: upper falling, lower rising, end width ≤ 60 % of the start width
FLAG_FIT_TOL = 0.15      # fit score = 1 − RMS of highs/lows around the lines / (15 % of the pole)

# cup and handle (bullish only)
CUP_RIM_TOL = 0.05       # right rim within 5 % of the left rim; a high > left rim + 5 % before a handle ends it
CUP_MIN_DEPTH, CUP_MAX_DEPTH = 0.12, 0.50  # depth below the lower rim, as a fraction of it
CUP_MIN_BARS, CUP_MAX_BARS = 25, 300       # left rim to right rim
CUP_ROUND_MIN = 0.6      # U, not V: ≥ 60 % of the cup's closes in its lower half (a straight V gives 50 %)
HANDLE_MIN_BARS, HANDLE_MAX_BARS = 3, 25   # handle length (bars after the right rim without a new high)
CUP_HANDLE_MAX = 0.5     # handle closes stay in the upper half of the cup (also the invalidation before breakout)

# scan
SCAN_MAX = 100           # members scanned per universe (the largest by index weight)
SCAN_WORKERS = 4         # concurrent price loads
SCAN_TTL = 15 * 60       # a finished scan is served for 15 minutes (refresh=1 starts a new one)
SCAN_KEEP = 8            # finished scans kept in memory
PERIODS = {"6M": 183, "1Y": 366, "2Y": 731, "3Y": 1096, "5Y": 1827, "10Y": 3653}
PERIOD_DEFAULT = "2Y"


def _tm(code, pt, en, bias, fpt, fen):
    return {"code": code, "pt": pt, "en": en, "bias": bias, "target_pt": fpt, "target_en": fen}


TYPES: dict[str, dict] = {
    "head_shoulders": _tm("HS", "Ombro-cabeça-ombro", "Head and shoulders", "bearish",
                          "linha de pescoço no rompimento − (cabeça − pescoço sob a cabeça)",
                          "neckline at breakout − (head − neckline under the head)"),
    "inv_head_shoulders": _tm("IHS", "OCO invertido", "Inverse head and shoulders", "bullish",
                              "pescoço no rompimento + (pescoço sobre a cabeça − cabeça)",
                              "neckline at breakout + (neckline over the head − head)"),
    "double_top": _tm("DT", "Topo duplo", "Double top", "bearish",
                      "vale − (média dos topos − vale)", "trough − (mean of the peaks − trough)"),
    "double_bottom": _tm("DB", "Fundo duplo", "Double bottom", "bullish",
                         "pico + (pico − média dos fundos)", "peak + (peak − mean of the troughs)"),
    "triple_top": _tm("TT", "Topo triplo", "Triple top", "bearish",
                      "suporte − (média dos topos − suporte)", "support − (mean of the peaks − support)"),
    "triple_bottom": _tm("TB", "Fundo triplo", "Triple bottom", "bullish",
                         "resistência + (resistência − média dos fundos)", "resistance + (resistance − mean of the troughs)"),
    "asc_triangle": _tm("AT", "Triângulo ascendente", "Ascending triangle", "bullish",
                        "linha rompida + altura inicial do triângulo", "broken line + the triangle's starting height"),
    "desc_triangle": _tm("DST", "Triângulo descendente", "Descending triangle", "bearish",
                         "linha rompida − altura inicial do triângulo", "broken line − the triangle's starting height"),
    "sym_triangle": _tm("ST", "Triângulo simétrico", "Symmetrical triangle", "neutral",
                        "linha rompida ± altura inicial do triângulo", "broken line ± the triangle's starting height"),
    "rectangle": _tm("RECT", "Retângulo", "Rectangle", "neutral",
                     "linha rompida ± altura do retângulo", "broken line ± the rectangle's height"),
    "rising_wedge": _tm("RW", "Cunha ascendente", "Rising wedge", "bearish",
                        "linha inferior no início da cunha", "lower line at the wedge's start"),
    "falling_wedge": _tm("FW", "Cunha descendente", "Falling wedge", "bullish",
                         "linha superior no início da cunha", "upper line at the wedge's start"),
    "bull_flag": _tm("BF", "Bandeira de alta", "Bull flag", "bullish",
                     "linha rompida + altura do mastro", "broken line + pole height"),
    "bear_flag": _tm("BRF", "Bandeira de baixa", "Bear flag", "bearish",
                     "linha rompida − altura do mastro", "broken line − pole height"),
    "bull_pennant": _tm("BP", "Flâmula de alta", "Bull pennant", "bullish",
                        "linha rompida + altura do mastro", "broken line + pole height"),
    "bear_pennant": _tm("BRP", "Flâmula de baixa", "Bear pennant", "bearish",
                        "linha rompida − altura do mastro", "broken line − pole height"),
    "cup_handle": _tm("CUP", "Xícara com alça", "Cup and handle", "bullish",
                      "borda direita + profundidade da xícara", "right rim + cup depth"),
}
BY_CODE = {m["code"]: t for t, m in TYPES.items()}
GROUPS = {
    "HSALL": ["head_shoulders", "inv_head_shoulders"], "DOUBLE": ["double_top", "double_bottom"],
    "TRIPLE": ["triple_top", "triple_bottom"], "TRIANGLES": ["asc_triangle", "desc_triangle", "sym_triangle"],
    "WEDGES": ["rising_wedge", "falling_wedge"], "FLAGS": ["bull_flag", "bear_flag"],
    "PENNANTS": ["bull_pennant", "bear_pennant"], "TOPS": ["head_shoulders", "double_top", "triple_top"],
    "BOTTOMS": ["inv_head_shoulders", "double_bottom", "triple_bottom"],
}
# the mirrored type of each top-form detector
_MIRROR = {"head_shoulders": "inv_head_shoulders", "double_top": "double_bottom", "triple_top": "triple_bottom",
           "bull_flag": "bear_flag", "bull_pennant": "bear_pennant"}


class PatternError(ValueError):
    """A parameter the module cannot read; the message is bilingual (pt / en)."""


# ------------------------------------------------------------------ parameters

def parse_swing(raw) -> tuple[str, float]:
    """'5' / '5%' / 'pct:5' -> ('pct', 5.0); 'atr2.5' / 'atr:2.5' / '2.5atr' -> ('atr', 2.5); empty -> default."""
    s = str(raw or "").strip().lower().replace(" ", "")
    if not s:
        return SWING_DEFAULT
    mode = "atr" if "atr" in s else "pct"
    num = s.replace("atr", "").replace("pct", "").replace("%", "").strip(":")
    try:
        x = float(num)
    except ValueError:
        raise PatternError(f"swing inválido '{raw}' (ex.: 5, pct:5, atr:2.5) / invalid swing '{raw}' (e.g. 5, pct:5, "
                           "atr:2.5)") from None
    lo, hi = SWING_ATR_RANGE if mode == "atr" else SWING_PCT_RANGE
    if not lo <= x <= hi:
        raise PatternError(f"swing {mode} fora de {lo}–{hi} / swing {mode} outside {lo}–{hi}")
    return mode, x


def swing_text(sw: tuple[str, float]) -> str:
    return f"{sw[0]}:{sw[1]:g}"


def parse_types(raw) -> list[str]:
    """Comma list of type names, codes (HS, DT…) or groups (TRIANGLES, FLAGS…); empty = every type."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return list(TYPES)
    items = raw if isinstance(raw, (list, tuple)) else str(raw).replace(";", ",").split(",")
    out: list[str] = []
    for x in items:
        k = str(x).strip()
        if not k:
            continue
        u = k.upper()
        if k.lower() in TYPES:
            got = [k.lower()]
        elif u in BY_CODE:
            got = [BY_CODE[u]]
        elif u in GROUPS:
            got = GROUPS[u]
        elif u == "ALL":
            got = list(TYPES)
        else:
            raise PatternError(f"padrão desconhecido '{k}' / unknown pattern '{k}'")
        out += [g for g in got if g not in out]
    return out or list(TYPES)


# ------------------------------------------------------------------ series

def _num(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


class Series:
    """Aligned daily columns (ascending dates; only bars with a positive close). high/low default to the bar's
    open/close range when missing; volume None when missing."""

    __slots__ = ("d", "o", "h", "l", "c", "v", "src")

    def __init__(self, d, o, h, l, c, v, src):
        self.d, self.o, self.h, self.l, self.c, self.v, self.src = d, o, h, l, c, v, src

    @classmethod
    def from_bars(cls, bars, asof: str | None = None) -> "Series":
        rows = sorted((b for b in bars or [] if b.get("date")), key=lambda b: str(b["date"])[:10])
        d, o, h, l, c, v, src = [], [], [], [], [], [], []
        for b in rows:
            day = str(b["date"])[:10]
            if asof and day > asof:
                break
            cl = _num(b.get("close"))
            if cl is None or cl <= 0:
                continue
            op = _num(b.get("open")) or cl
            hi, lo = _num(b.get("high")), _num(b.get("low"))
            hi = max(x for x in (hi, op, cl) if x is not None)
            lo = min(x for x in (lo, op, cl) if x is not None and x > 0)
            if d and d[-1] == day:
                continue
            d.append(day)
            o.append(op)
            h.append(hi)
            l.append(lo)
            c.append(cl)
            vol = _num(b.get("volume"))
            v.append(vol if vol is not None and vol >= 0 else None)
            src.append(b.get("source"))
        return cls(d, o, h, l, c, v, src)

    def __len__(self):
        return len(self.c)

    def mirror(self) -> "Series":
        """Prices negated (high ↔ −low): a bottom of this series is a top of the mirror."""
        return Series(self.d, [-x for x in self.o], [-x for x in self.l], [-x for x in self.h], [-x for x in self.c],
                      self.v, self.src)


class Line:
    """A straight line in (bar index, price): value(k) by linear interpolation / extrapolation."""

    __slots__ = ("i1", "p1", "i2", "p2")

    def __init__(self, i1, p1, i2, p2):
        self.i1, self.p1, self.i2, self.p2 = i1, p1, i2, p2

    @property
    def slope(self) -> float:
        return 0.0 if self.i2 == self.i1 else (self.p2 - self.p1) / (self.i2 - self.i1)

    def at(self, k: float) -> float:
        return self.p1 + self.slope * (k - self.i1)


def _lsq(xs: list[int], ys: list[float]) -> Line:
    """Least-squares line through (x, y), as the fitted values at the first and last x."""
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx if sxx else 0.0
    a = my - b * mx
    return Line(xs[0], a + b * xs[0], xs[-1], a + b * xs[-1])


def _clip(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return lo if x < lo else hi if x > hi else x


def _tol(level: float) -> float:
    return BREAK_PCT * abs(level)


# ------------------------------------------------------------------ pivots

def atr(s: Series, n: int = ATR_N) -> list[float]:
    """Wilder ATR(n); before n bars, the mean true range so far (causal)."""
    out, tr_sum, prev = [], 0.0, None
    for k in range(len(s)):
        tr = s.h[k] - s.l[k] if prev is None else max(s.h[k] - s.l[k], abs(s.h[k] - prev), abs(s.l[k] - prev))
        if k < n:
            tr_sum += tr
            out.append(tr_sum / (k + 1))
        else:
            out.append((out[-1] * (n - 1) + tr) / n)
        prev = s.c[k]
    return out


def pivots(s: Series, swing: tuple[str, float] = SWING_DEFAULT) -> tuple[list[dict], dict | None]:
    """Zigzag swing pivots -> (confirmed pivots in order, the tentative running extreme or None). Each pivot:
    {i, date, price, kind "H"|"L", conf_i, conf_date}."""
    mode, val = swing
    n = len(s)
    if n < 2:
        return [], None
    a = atr(s) if mode == "atr" else None

    def down_level(i):  # a high pivot at i is confirmed by a low at or below this
        return s.h[i] * (1 - val / 100) if mode == "pct" else s.h[i] - val * a[i]

    def up_level(i):
        return s.l[i] * (1 + val / 100) if mode == "pct" else s.l[i] + val * a[i]

    out: list[dict] = []

    def add(i, kind, k):
        out.append({"i": i, "date": s.d[i], "price": s.h[i] if kind == "H" else s.l[i], "kind": kind,
                    "conf_i": k, "conf_date": s.d[k]})

    trend, hi_i, lo_i = 0, 0, 0
    for k in range(1, n):
        if trend == 0:
            if s.h[k] > s.h[hi_i]:
                hi_i = k
            if s.l[k] < s.l[lo_i]:
                lo_i = k
            if hi_i < k and s.l[k] <= down_level(hi_i):
                add(hi_i, "H", k)
                trend, lo_i = -1, k
            elif lo_i < k and s.h[k] >= up_level(lo_i):
                add(lo_i, "L", k)
                trend, hi_i = 1, k
        elif trend == 1:
            if s.h[k] > s.h[hi_i]:
                hi_i = k
            elif s.l[k] <= down_level(hi_i):
                add(hi_i, "H", k)
                trend, lo_i = -1, k
        else:
            if s.l[k] < s.l[lo_i]:
                lo_i = k
            elif s.h[k] >= up_level(lo_i):
                add(lo_i, "L", k)
                trend, hi_i = 1, k
    tent = None
    if trend == 1:
        tent = {"i": hi_i, "date": s.d[hi_i], "price": s.h[hi_i], "kind": "H"}
    elif trend == -1:
        tent = {"i": lo_i, "date": s.d[lo_i], "price": s.l[lo_i], "kind": "L"}
    return out, tent


def _mirror_pivots(P: list[dict]) -> list[dict]:
    return [{**p, "price": -p["price"], "kind": "L" if p["kind"] == "H" else "H"} for p in P]


# ------------------------------------------------------------------ quality helpers

def _touches(s: Series, lines: list[tuple[Line, str]], i0: int, i1: int) -> int:
    """Touch events on the boundary lines between bars i0..i1: a bar whose high (upper) / low (lower) is within
    TOUCH_TOL of the line; consecutive touching bars count once."""
    n = 0
    for ln, side in lines:
        prev = False
        for k in range(max(0, i0), min(len(s) - 1, i1) + 1):
            lv = ln.at(k)
            x = s.h[k] if side == "upper" else s.l[k]
            hit = abs(x - lv) <= TOUCH_TOL * abs(lv)
            if hit and not prev:
                n += 1
            prev = hit
    return n


def _volume_score(s: Series, k: int) -> float | None:
    """Breakout volume ÷ mean of the VOL_N bars before it, as a 0–1 score (ratio 0.5 → 0, 2 → 1); None without
    VOL_N bars of volume from the breakout bar's own source."""
    if k < VOL_N or s.v[k] is None:
        return None
    prev = s.v[k - VOL_N:k]
    if any(x is None for x in prev) or any(src != s.src[k] for src in s.src[k - VOL_N:k]):
        return None
    m = sum(prev) / VOL_N
    if m <= 0:
        return None
    return round(_clip((s.v[k] / m - 0.5) / 1.5), 4)


def _quality(parts: dict) -> float:
    have = {k: v for k, v in parts.items() if v is not None and k in QUALITY_W}
    w = sum(QUALITY_W[k] for k in have)
    return round(sum(QUALITY_W[k] * v for k, v in have.items()) / w, 4) if w else 0.0


def _expiry(span: int) -> int:
    return int(_clip(span, EXPIRY_MIN, EXPIRY_MAX))


def _closes_inside(s: Series, i0: int, i1: int, upper: Line | None, lower: Line | None) -> bool:
    for k in range(i0, i1 + 1):
        if upper is not None and s.c[k] > upper.at(k) + _tol(upper.at(k)):
            return False
        if lower is not None and s.c[k] < lower.at(k) - _tol(lower.at(k)):
            return False
    return True


# ------------------------------------------------------------------ detectors (top form; bottoms via the mirror)
# A candidate: type, points [(role, i, price)], lines [(role, Line, i_from)], touch [(Line, side)], sides
# {dir: Line} (the breakout lines), pre (invalidation before breakout: Line | float | None, on the side opposite
# the expected breakout), opp {dir: Line | float} (invalidation after a breakout in dir, fixed at the breakout bar),
# target(dir, level) -> price, start_i, end_i, detect_i, expire_i, height, parts.

def _hs(s: Series, P: list[dict], j: int) -> list[dict]:
    if j < 5 or P[j]["kind"] != "H":
        return []
    L0, LS, L1, HD, L2, RS = P[j - 5:j + 1]
    neck = Line(L1["i"], L1["price"], L2["i"], L2["price"])
    height = HD["price"] - neck.at(HD["i"])
    if height <= 0 or height < MIN_HEIGHT_PCT * abs(HD["price"]):
        return []
    hl, hr = LS["price"] - neck.at(LS["i"]), RS["price"] - neck.at(RS["i"])
    if HD["price"] - max(LS["price"], RS["price"]) < HS_HEAD_MIN * height:
        return []
    if min(hl, hr) < HS_SHOULDER_MIN * height or abs(LS["price"] - RS["price"]) > HS_SHOULDER_TOL * height:
        return []
    if abs(L2["price"] - L1["price"]) > HS_NECK_TOL * height:
        return []
    t1, t2 = HD["i"] - LS["i"], RS["i"] - HD["i"]
    if min(t1, t2) <= 0 or max(t1, t2) / min(t1, t2) > HS_TIME_RATIO:
        return []
    if not L0["price"] < min(L1["price"], L2["price"]):  # an uptrend into the pattern
        return []
    if not _closes_inside(s, LS["i"], RS["i"], None, neck):
        return []
    price_sym = 1 - abs(LS["price"] - RS["price"]) / (HS_SHOULDER_TOL * height)
    time_sym = 1 - abs(math.log(t1 / t2)) / math.log(HS_TIME_RATIO)
    span = RS["i"] - LS["i"]
    return [{
        "type": "head_shoulders",
        "points": [("prior", L0["i"], L0["price"]), ("left_shoulder", LS["i"], LS["price"]), ("neck_1", L1["i"], L1["price"]),
                   ("head", HD["i"], HD["price"]), ("neck_2", L2["i"], L2["price"]), ("right_shoulder", RS["i"], RS["price"])],
        "lines": [("neckline", neck, LS["i"])], "touch": [(neck, "lower")],
        "sides": {"down": neck}, "pre": RS["price"], "opp": {"down": RS["price"]},
        "target": lambda d, lv, h=height: lv - h,
        "start_i": LS["i"], "end_i": RS["i"], "detect_i": RS["conf_i"], "expire_i": RS["i"] + _expiry(span),
        "height": height,
        "parts": {"symmetry": round(_clip(0.5 * _clip(price_sym) + 0.5 * _clip(time_sym)), 4),
                  "fit": round(_clip(1 - abs(L2["price"] - L1["price"]) / (HS_NECK_TOL * height)), 4)},
    }]


def _double_top(s: Series, P: list[dict], j: int) -> list[dict]:
    if j < 3 or P[j]["kind"] != "H":
        return []
    L0, H1, L1, H2 = P[j - 3:j + 1]
    top = max(H1["price"], H2["price"])
    if abs(H1["price"] - H2["price"]) > DT_TOL * abs(top):
        return []
    gap = H2["i"] - H1["i"]
    if not DT_MIN_BARS <= gap <= DT_MAX_BARS:
        return []
    mean = (H1["price"] + H2["price"]) / 2
    height = mean - L1["price"]
    if height < MIN_HEIGHT_PCT * abs(mean) or not L0["price"] < L1["price"]:
        return []
    neck = Line(L1["i"], L1["price"], H2["i"], L1["price"])
    peaks = Line(H1["i"], mean, H2["i"], mean)
    a, b = L1["i"] - H1["i"], H2["i"] - L1["i"]
    return [{
        "type": "double_top",
        "points": [("prior", L0["i"], L0["price"]), ("peak_1", H1["i"], H1["price"]), ("trough", L1["i"], L1["price"]),
                   ("peak_2", H2["i"], H2["price"])],
        "lines": [("neckline", neck, H1["i"]), ("resistance", Line(H1["i"], H1["price"], H2["i"], H2["price"]), H1["i"])],
        "touch": [(neck, "lower"), (peaks, "upper")],
        "sides": {"down": neck}, "pre": top, "opp": {"down": top},
        "target": lambda d, lv, h=height: lv - h,
        "start_i": H1["i"], "end_i": H2["i"], "detect_i": H2["conf_i"], "expire_i": H2["i"] + _expiry(gap),
        "height": height,
        "parts": {"symmetry": round(_clip(1 - abs(math.log(a / b)) / math.log(4)) if a > 0 and b > 0 else 0.0, 4),
                  "fit": round(_clip(1 - abs(H1["price"] - H2["price"]) / (DT_TOL * abs(top))), 4)},
    }]


def _triple_top(s: Series, P: list[dict], j: int) -> list[dict]:
    if j < 5 or P[j]["kind"] != "H":
        return []
    L0, H1, L1, H2, L2, H3 = P[j - 5:j + 1]
    hs = [H1["price"], H2["price"], H3["price"]]
    mean = sum(hs) / 3
    if (max(hs) - min(hs)) > TT_TOL * abs(mean):
        return []
    g1, g2 = H2["i"] - H1["i"], H3["i"] - H2["i"]
    if min(g1, g2) < TT_MIN_GAP or H3["i"] - H1["i"] > TT_MAX_BARS:
        return []
    support = min(L1["price"], L2["price"])
    height = mean - support
    if height < MIN_HEIGHT_PCT * abs(mean) or not L0["price"] < support:
        return []
    neck = Line(L1["i"], support, H3["i"], support)
    peaks = Line(H1["i"], mean, H3["i"], mean)
    return [{
        "type": "triple_top",
        "points": [("prior", L0["i"], L0["price"]), ("peak_1", H1["i"], H1["price"]), ("trough_1", L1["i"], L1["price"]),
                   ("peak_2", H2["i"], H2["price"]), ("trough_2", L2["i"], L2["price"]), ("peak_3", H3["i"], H3["price"])],
        "lines": [("support", neck, H1["i"]), ("resistance", peaks, H1["i"])],
        "touch": [(neck, "lower"), (peaks, "upper")],
        "sides": {"down": neck}, "pre": max(hs), "opp": {"down": max(hs)},
        "target": lambda d, lv, h=height: lv - h,
        "start_i": H1["i"], "end_i": H3["i"], "detect_i": H3["conf_i"], "expire_i": H3["i"] + _expiry(H3["i"] - H1["i"]),
        "height": height,
        "parts": {"symmetry": round(_clip(1 - abs(math.log(g1 / g2)) / math.log(4)), 4),
                  "fit": round(_clip(1 - (max(hs) - min(hs)) / (TT_TOL * abs(mean))), 4)},
    }]


def _line_patterns(s: Series, P: list[dict], j: int) -> list[dict]:
    """Triangles, wedges and rectangles from the last 4, 5 or 6 pivots ending at pivot j (normal, unmirrored)."""
    out = []
    for w in LINE_WINDOWS:
        if j - w + 1 < 0:
            continue
        win = P[j - w + 1:j + 1]
        hs = [p for p in win if p["kind"] == "H"]
        ls = [p for p in win if p["kind"] == "L"]
        if len(hs) < 2 or len(ls) < 2:
            continue
        i0, i1 = win[0]["i"], win[-1]["i"]
        if not LINE_MIN_BARS <= i1 - i0 <= LINE_MAX_BARS:
            continue
        up = _lsq([p["i"] for p in hs], [p["price"] for p in hs])
        lo = _lsq([p["i"] for p in ls], [p["price"] for p in ls])
        h0, w1 = up.at(i0) - lo.at(i0), up.at(i1) - lo.at(i1)
        mid = (up.at(i0) + lo.at(i0)) / 2
        if h0 <= 0 or w1 <= 0 or h0 < MIN_HEIGHT_PCT * abs(mid):
            continue
        res = [p["price"] - up.at(p["i"]) for p in hs] + [p["price"] - lo.at(p["i"]) for p in ls]
        if max(abs(r) for r in res) > LINE_FIT_MAX * h0:
            continue
        du, dl = (up.at(i1) - up.at(i0)) / h0, (lo.at(i1) - lo.at(i0)) / h0
        flat_u, flat_l = abs(du) <= FLAT_TOL, abs(dl) <= FLAT_TOL
        conv = w1 <= CONVERGE_MAX * h0
        if flat_u and flat_l and RECT_WIDTH[0] <= w1 / h0 <= RECT_WIDTH[1]:
            typ = "rectangle"
        elif flat_u and dl > FLAT_TOL and conv:
            typ = "asc_triangle"
        elif flat_l and du < -FLAT_TOL and conv:
            typ = "desc_triangle"
        elif du < -FLAT_TOL and dl > FLAT_TOL and conv:
            typ = "sym_triangle"
        elif du > FLAT_TOL and dl > FLAT_TOL and dl > du and conv:
            typ = "rising_wedge"
        elif du < -FLAT_TOL and dl < -FLAT_TOL and du < dl and conv:
            typ = "falling_wedge"
        else:
            continue
        if not _closes_inside(s, i0, i1, up, lo):
            continue
        rect_h = (h0 + w1) / 2
        apex = None
        if typ != "rectangle" and h0 > w1:
            apex = i0 + h0 / (h0 - w1) * (i1 - i0)
        expire = i1 + _expiry(i1 - i0)
        if apex is not None:
            expire = min(expire, int(apex))
        if typ in ("asc_triangle", "falling_wedge"):
            sides, pre, opp = {"up": up}, lo, {"up": lo}
        elif typ in ("desc_triangle", "rising_wedge"):
            sides, pre, opp = {"down": lo}, up, {"down": up}
        else:
            sides, pre, opp = {"up": up, "down": lo}, None, {"up": lo, "down": up}
        if typ in ("asc_triangle", "desc_triangle", "sym_triangle"):
            target = (lambda d, lv, h=h0: lv + h if d == "up" else lv - h)
        elif typ == "rectangle":
            target = (lambda d, lv, h=rect_h: lv + h if d == "up" else lv - h)
        elif typ == "rising_wedge":
            target = (lambda d, lv, b=lo.at(i0): b)
        else:
            target = (lambda d, lv, b=up.at(i0): b)
        rms = math.sqrt(sum(r * r for r in res) / len(res))
        pts = [(f"{'high' if p['kind'] == 'H' else 'low'}_{n + 1}", p["i"], p["price"]) for n, p in enumerate(win)]
        out.append({
            "type": typ, "points": pts,
            "lines": [("upper", up, i0), ("lower", lo, i0)], "touch": [(up, "upper"), (lo, "lower")],
            "sides": sides, "pre": pre, "opp": opp, "target": target,
            "start_i": i0, "end_i": i1, "detect_i": win[-1]["conf_i"], "expire_i": expire,
            "height": h0 if typ != "rectangle" else rect_h, "apex_i": apex,
            "parts": {"symmetry": round(1 - abs(len(hs) - len(ls)) / (len(hs) + len(ls)), 4),
                      "fit": round(_clip(1 - rms / (LINE_FIT_TOL * h0)), 4)},
        })
    return out


# ------------------------------------------------------------------ tracker

def _post(s: Series, k_b: int, d: str, line: Line | None, target: float, inval: float, last: int):
    """After a breakout on bar k_b in direction d: ("target", k) when the target is touched (intraday), ("invalidated",
    k) on a close beyond the invalidation level, ("back_inside", k) on a close back inside the breakout line by
    BREAK_PCT, or (None, None) while none happened. The target is checked first on a bar."""
    for k in range(k_b + 1, last + 1):
        if d == "up":
            if s.h[k] >= target:
                return "target", k
            if s.c[k] < inval:
                return "invalidated", k
            if line is not None and s.c[k] < line.at(k) - _tol(line.at(k)):
                return "back_inside", k
        else:
            if s.l[k] <= target:
                return "target", k
            if s.c[k] > inval:
                return "invalidated", k
            if line is not None and s.c[k] > line.at(k) + _tol(line.at(k)):
                return "back_inside", k
    return None, None


def _outcome(s: Series, k_b: int, d: str, target: float, inval: float, last: int, horizon: int = HIT_BARS) -> str:
    """Hit-rate outcome: target touched before a close beyond the invalidation level within `horizon` bars ("hit"),
    the reverse ("stop"), neither in `horizon` bars ("timeout"), or fewer bars than that so far ("open")."""
    for k in range(k_b + 1, min(last, k_b + horizon) + 1):
        if (s.h[k] >= target) if d == "up" else (s.l[k] <= target):
            return "hit"
        if (s.c[k] < inval) if d == "up" else (s.c[k] > inval):
            return "stop"
    return "timeout" if last - k_b >= horizon else "open"


def _level(x, k):
    return x.at(k) if isinstance(x, Line) else x


def _track(s: Series, c: dict, last: int) -> dict | None:
    """State of a line-based candidate as of bar `last` (never reads a later bar)."""
    if c["detect_i"] > last:
        return None
    pre = c.get("pre")
    bias = next(iter(c["sides"])) if len(c["sides"]) == 1 else None
    for k in range(c["detect_i"], last + 1):
        cl = s.c[k]
        for d, ln in c["sides"].items():
            lv = ln.at(k)
            if (d == "up" and cl > lv + _tol(lv)) or (d == "down" and cl < lv - _tol(lv)):
                target = c["target"](d, lv)
                inval = _level(c["opp"][d], k)
                what, kk = _post(s, k, d, ln, target, inval, last)
                return {"state": "failed" if what in ("invalidated", "back_inside") else "confirmed",
                        "reason": what, "state_i": kk if kk is not None else k, "brk_i": k, "dir": d, "level": lv,
                        "target": target, "inval": inval, "hit_i": kk if what == "target" else None, "line": ln}
        if pre is not None and bias is not None:
            pv = _level(pre, k)
            tol = _tol(pv) if isinstance(pre, Line) else 0.0
            if (bias == "down" and cl > pv + tol) or (bias == "up" and cl < pv - tol):
                return {"state": "failed", "reason": "invalidated", "state_i": k, "brk_i": None, "dir": None}
        if k >= c["expire_i"]:
            return {"state": "failed", "reason": "expired", "state_i": k, "brk_i": None, "dir": None}
    return {"state": "forming", "reason": None, "state_i": c["detect_i"], "brk_i": None, "dir": None}


# ------------------------------------------------------------------ forward-walking detectors

def _flag_fit(s: Series, i0: int, i1: int, pole: float, top: float):
    xs = list(range(i0, i1 + 1))
    up = _lsq(xs, [s.h[k] for k in xs])
    lo = _lsq(xs, [s.l[k] for k in xs])
    w0, w1 = up.at(i0) - lo.at(i0), up.at(i1) - lo.at(i1)
    if w0 <= 0 or w1 <= 0:
        return None
    if max(s.h[k] for k in xs) - min(s.l[k] for k in xs) > FLAG_MAX_HEIGHT * pole:
        return None
    floor = top - FLAG_MAX_RETRACE * pole
    if min(s.c[k] for k in xs) < floor or max(s.c[k] for k in xs) > top:
        return None
    su, sl = up.slope / pole, lo.slope / pole
    if su < 0 < sl and w1 <= PENNANT_CONV * w0:
        kind = "pennant"
    elif (max(su, sl) <= FLAG_SLOPE_MAX and min(su, sl) >= -FLAG_SLOPE_DOWN
          and FLAG_PARALLEL[0] <= w1 / w0 <= FLAG_PARALLEL[1]):
        kind = "flag"
    else:
        return None
    res = [s.h[k] - up.at(k) for k in xs] + [s.l[k] - lo.at(k) for k in xs]
    rms = math.sqrt(sum(r * r for r in res) / len(res))
    retr = (top - min(s.c[k] for k in xs)) / pole
    return {"kind": kind, "up": up, "lo": lo, "fit": round(_clip(1 - rms / (FLAG_FIT_TOL * pole)), 4),
            "symmetry": round(_clip(1 - retr / FLAG_MAX_RETRACE), 4)}


def _flags(s: Series, last: int) -> list[dict]:
    """Bull flags / pennants of series s (bear ones: call on the mirror). Resolved candidates (state included)."""
    out = []
    h, l, c = s.h, s.l, s.c
    for B in range(1, last):
        lo_from = max(0, B - POLE_MAX_BARS)
        if any(h[k] >= h[B] for k in range(lo_from, B)):
            continue
        A = min(range(lo_from, B), key=lambda k: l[k])
        pole = h[B] - l[A]
        if B - A < POLE_MIN_BARS or pole < POLE_MIN_PCT * abs(l[A]):
            continue
        floor = h[B] - FLAG_MAX_RETRACE * pole
        fit, detect, res = None, None, None
        end = min(last, B + FLAG_MAX_BARS + 1)
        for k in range(B + 1, end + 1):
            if k - 1 - B >= FLAG_MIN_BARS:
                f = _flag_fit(s, B + 1, k - 1, pole, h[B])
                if f is not None:
                    fit = f
                    if detect is None:
                        detect = k - 1
                # else: once detected, a bar that breaks the shape keeps the last valid lines (no flicker)
            if fit is None:
                if h[k] > h[B] or c[k] < floor:
                    break
                continue
            lv = fit["up"].at(k)
            if c[k] > lv + _tol(lv):
                target = lv + pole
                what, kk = _post(s, k, "up", fit["up"], target, floor, last)
                res = {"state": "failed" if what in ("invalidated", "back_inside") else "confirmed", "reason": what,
                       "state_i": kk if kk is not None else k, "brk_i": k, "dir": "up", "level": lv, "target": target,
                       "inval": floor, "hit_i": kk if what == "target" else None, "line": fit["up"]}
                break
            if c[k] < floor:
                res = {"state": "failed", "reason": "invalidated", "state_i": k, "brk_i": None, "dir": None}
                break
            if k == B + FLAG_MAX_BARS + 1:
                res = {"state": "failed", "reason": "expired", "state_i": k, "brk_i": None, "dir": None}
                break
        if fit is None or detect is None:
            continue
        if res is None:
            res = {"state": "forming", "reason": None, "state_i": detect, "brk_i": None, "dir": None}
        i_end = (res["brk_i"] - 1) if res.get("brk_i") is not None else min(last, B + FLAG_MAX_BARS)
        typ = "bull_pennant" if fit["kind"] == "pennant" else "bull_flag"
        cand = {
            "type": typ,
            "points": [("pole_start", A, l[A]), ("pole_top", B, h[B])],
            "lines": [("upper", fit["up"], B + 1), ("lower", fit["lo"], B + 1), ("pole", Line(A, l[A], B, h[B]), A)],
            "touch": [(fit["up"], "upper"), (fit["lo"], "lower")],
            "sides": {"up": fit["up"]}, "pre": floor, "opp": {"up": floor},
            "target": lambda d, lv, p=pole: lv + p,
            "start_i": A, "end_i": max(B + 1, min(i_end, last)), "detect_i": detect, "expire_i": B + FLAG_MAX_BARS + 1,
            "height": pole, "parts": {"symmetry": fit["symmetry"], "fit": fit["fit"]},
        }
        out.append((cand, res))
    return out


def _cups(s: Series, P: list[dict], last: int) -> list[tuple[dict, dict]]:
    """Cup and handle from every high pivot (left rim), walking forward bar by bar."""
    out = []
    h, l, c = s.h, s.l, s.c
    for H1 in P:
        if H1["kind"] != "H":
            continue
        i1, top = H1["i"], H1["price"]
        bot_i, rim_i, detect, res = None, None, None, None
        hlow_i = None
        geo = None
        for k in range(i1 + 1, min(last, i1 + CUP_MAX_BARS + HANDLE_MAX_BARS + 1) + 1):
            if rim_i is None:
                if h[k] > top * (1 + CUP_RIM_TOL):
                    break
                if bot_i is None or l[k] < l[bot_i]:
                    bot_i = k
                if (top - l[bot_i]) > CUP_MAX_DEPTH * top:
                    break
                if h[k] >= top * (1 - CUP_RIM_TOL) and k > bot_i:
                    depth = min(top, h[k]) - l[bot_i]
                    if depth < CUP_MIN_DEPTH * min(top, h[k]) or k - i1 < CUP_MIN_BARS or k - i1 > CUP_MAX_BARS:
                        break
                    half = l[bot_i] + 0.5 * depth
                    share = sum(1 for x in range(i1, k + 1) if c[x] <= half) / (k - i1 + 1)
                    if share < CUP_ROUND_MIN:
                        break
                    rim_i, hlow_i = k, None
                    geo = {"share": share}
                continue
            # handle phase: the right rim is the highest high since the bottom
            rim = h[rim_i]
            depth = min(top, rim) - l[bot_i]
            floor = rim - CUP_HANDLE_MAX * depth
            handle_len = k - 1 - rim_i
            if detect is not None and handle_len >= HANDLE_MIN_BARS and c[k] > rim + _tol(rim):
                target = rim + depth
                inval = min(l[x] for x in range(rim_i + 1, k))
                line = Line(rim_i, rim, k, rim)
                what, kk = _post(s, k, "up", line, target, inval, last)
                res = {"state": "failed" if what in ("invalidated", "back_inside") else "confirmed", "reason": what,
                       "state_i": kk if kk is not None else k, "brk_i": k, "dir": "up", "level": rim, "target": target,
                       "inval": inval, "hit_i": kk if what == "target" else None, "line": line}
                hlow_i = min(range(rim_i + 1, k), key=lambda x: l[x])
                break
            if detect is None and h[k] > rim:
                if h[k] > top * (1 + CUP_RIM_TOL):
                    break  # well above the left rim before any handle: a cup without a handle, not reported
                rim_i = k  # a higher right rim before the handle formed: the handle starts again
                continue
            if c[k] < floor:
                if detect is None:
                    break
                res = {"state": "failed", "reason": "invalidated", "state_i": k, "brk_i": None, "dir": None}
                break
            if k - rim_i > HANDLE_MAX_BARS:
                if detect is not None:
                    res = {"state": "failed", "reason": "expired", "state_i": k, "brk_i": None, "dir": None}
                break
            if detect is None and k - rim_i >= HANDLE_MIN_BARS and k >= H1["conf_i"]:
                detect = k
        if detect is None or rim_i is None:
            continue
        if res is None:
            res = {"state": "forming", "reason": None, "state_i": detect, "brk_i": None, "dir": None}
        rim = h[rim_i]
        depth = min(top, rim) - l[bot_i]
        h_end = res["brk_i"] - 1 if res.get("brk_i") is not None else min(last, res["state_i"])
        if hlow_i is None and h_end > rim_i:
            hlow_i = min(range(rim_i + 1, h_end + 1), key=lambda x: l[x])
        a, b = bot_i - i1, rim_i - bot_i
        rim_sym = 1 - abs(top - rim) / (CUP_RIM_TOL * top)
        time_sym = 1 - abs(math.log(a / b)) / math.log(3) if a > 0 and b > 0 else 0.0
        pts = [("left_rim", i1, top), ("bottom", bot_i, l[bot_i]), ("right_rim", rim_i, rim)]
        if hlow_i is not None:
            pts.append(("handle_low", hlow_i, l[hlow_i]))
        floor = rim - CUP_HANDLE_MAX * depth
        cand = {
            "type": "cup_handle", "points": pts,
            "lines": [("rim", Line(i1, top, rim_i, rim), i1), ("breakout", Line(rim_i, rim, rim_i + 1, rim), rim_i)],
            "touch": [(Line(i1, top, rim_i, rim), "upper")],
            "sides": {"up": Line(rim_i, rim, rim_i + 1, rim)}, "pre": floor, "opp": {"up": floor},
            "target": lambda d, lv, dp=depth: lv + dp,
            "start_i": i1, "end_i": rim_i, "detect_i": detect, "expire_i": rim_i + HANDLE_MAX_BARS + 1,
            "height": depth,
            "parts": {"symmetry": round(_clip(0.5 * _clip(rim_sym) + 0.5 * _clip(time_sym)), 4),
                      "fit": round(_clip((geo["share"] - 0.5) / 0.5), 4)},
        }
        out.append((cand, res))
    return out


# ------------------------------------------------------------------ output

def _pt(s: Series, i: int, price: float, sgn: int, role: str | None = None) -> dict:
    out = {"date": s.d[i], "price": round(sgn * price, 6)}
    if role:
        out = {"role": role, **out}
    return out


def _emit(s: Series, c: dict, r: dict, sgn: int, last: int) -> dict:
    """The public record of a resolved candidate, prices back in the series' own sign."""
    typ = c["type"] if sgn == 1 else _MIRROR[c["type"]]
    meta = TYPES[typ]
    flip = {"up": "down", "down": "up"}
    brk = r.get("brk_i")
    draw_end = brk if brk is not None else min(last, max(r["state_i"], c["end_i"]))
    lines = []
    for role, ln, i_from in c["lines"]:
        i_to = draw_end if role not in ("pole", "rim") else ln.i2
        i_from = max(0, min(i_from, i_to))
        lines.append({"role": role, "p1": _pt(s, ln.i1, ln.p1, sgn), "p2": _pt(s, ln.i2, ln.p2, sgn),
                      "draw": [{"date": s.d[i_from], "value": round(sgn * ln.at(i_from), 6)},
                               {"date": s.d[i_to], "value": round(sgn * ln.at(i_to), 6)}]})
    parts = dict(c["parts"])
    parts["touches"] = round(_clip(_touches(s, c["touch"], c["start_i"], draw_end) / (len(c["points"]) + 2)), 4)
    parts["volume"] = _volume_score(s, brk) if brk is not None else None
    bias_dir = "up" if meta["bias"] == "bullish" else "down" if meta["bias"] == "bearish" else None
    target = targets = inval = None
    if brk is not None:
        target, inval = r["target"], r["inval"]
    else:  # provisional, from the lines on the as-of bar (forming) or on the bar it failed / expired
        ref = last if r["state"] == "forming" else r["state_i"]
        sides = c["sides"]
        if len(sides) == 1:
            d0, ln = next(iter(sides.items()))
            target = c["target"](d0, ln.at(ref))
            inval = _level(c["pre"], ref) if c.get("pre") is not None else None
        else:
            targets = {d if sgn == 1 else flip[d]: round(sgn * c["target"](d, ln.at(ref)), 6) for d, ln in sides.items()}
    direction = r.get("dir")
    if direction and sgn == -1:
        direction = flip[direction]
    last_close = s.c[last] * sgn
    tgt = round(sgn * target, 6) if target is not None else None
    out = {
        "id": f"{typ}:{s.d[c['start_i']]}:{s.d[c['end_i']]}",
        "type": typ, "code": meta["code"], "label": {"pt": meta["pt"], "en": meta["en"]},
        "bias": meta["bias"] if meta["bias"] != "neutral" or not direction else ("bullish" if direction == "up" else "bearish"),
        "direction": direction, "state": r["state"], "reason": r.get("reason"), "state_date": s.d[r["state_i"]],
        "start": s.d[c["start_i"]], "end": s.d[c["end_i"]], "detected": s.d[c["detect_i"]],
        "points": [_pt(s, i, p, sgn, role) for role, i, p in c["points"]],
        "lines": lines,
        "breakout": ({"date": s.d[brk], "close": round(sgn * s.c[brk], 6), "level": round(sgn * r["level"], 6)}
                     if brk is not None else None),
        "target": tgt, "targets": targets,
        "target_formula": {"pt": meta["target_pt"], "en": meta["target_en"]},
        "invalidation": round(sgn * inval, 6) if inval is not None else None,
        "target_hit": s.d[r["hit_i"]] if r.get("hit_i") is not None else None,
        "height": round(c["height"], 6),
        "quality": _quality(parts), "quality_parts": parts,
        "last_close": round(last_close, 6),
        "distance_to_target": round(tgt / last_close - 1, 6) if tgt is not None and last_close else None,
        "_span": (c["start_i"], brk if brk is not None else max(c["end_i"], c["detect_i"])),
        "_outcome": (_outcome(s, brk, r["dir"], r["target"], r["inval"], last) if brk is not None else None),
        "_bias_dir": bias_dir,
    }
    if c.get("apex_i") is not None:  # the date of the triangle's apex when it is already inside the series
        out["apex"] = s.d[int(c["apex_i"])] if c["apex_i"] <= last else None
    return out


def _dedupe(rows: list[dict]) -> list[dict]:
    """Same-type patterns whose spans overlap by ≥ OVERLAP_MIN of the shorter: the best quality stays (ties: the
    later detection)."""
    kept: list[dict] = []
    for p in sorted(rows, key=lambda r: (r["quality"], r["detected"]), reverse=True):
        a0, a1 = p["_span"]
        clash = False
        for q in kept:
            if q["type"] != p["type"]:
                continue
            b0, b1 = q["_span"]
            inter = min(a1, b1) - max(a0, b0)
            shorter = max(1, min(a1 - a0, b1 - b0))
            if inter > 0 and inter / shorter >= OVERLAP_MIN:
                clash = True
                break
        if not clash:
            kept.append(p)
    return kept


def _stats(rows: list[dict]) -> dict:
    out = {}
    for typ, meta in TYPES.items():
        mine = [r for r in rows if r["type"] == typ and r["_outcome"] is not None]
        cnt = {k: sum(1 for r in mine if r["_outcome"] == k) for k in ("hit", "stop", "timeout", "open")}
        decided = cnt["hit"] + cnt["stop"] + cnt["timeout"]
        out[typ] = {"code": meta["code"], "label": {"pt": meta["pt"], "en": meta["en"]}, "confirmed": len(mine),
                    **cnt, "decided": decided, "hit_rate": round(cnt["hit"] / decided, 4) if decided else None,
                    "horizon_bars": HIT_BARS, "in_sample": True}
    return out


def analyze(bars, swing=SWING_DEFAULT, types=None, asof: str | None = None) -> dict:
    """Pivots, patterns (as of the last bar up to `asof`) and the in-sample hit rate per type. `bars`: dicts with
    date, open, high, low, close[, volume, source]; `swing`: ("pct"|"atr", value) or its text; `types`: names, codes
    or groups (parse_types)."""
    sw = parse_swing(swing) if not isinstance(swing, tuple) else swing
    want = parse_types(types)
    s = Series.from_bars(bars, asof)
    n = len(s)
    base = {"swing": swing_text(sw), "types": want, "n_bars": n, "first": s.d[0] if n else None,
            "last": s.d[-1] if n else None, "last_close": s.c[-1] if n else None}
    if n < 10:
        return {**base, "pivots": [], "tentative": None, "patterns": [], "stats": _stats([]),
                "short": True}
    last = n - 1
    P, tent = pivots(s, sw)
    rows = []
    for sgn in (1, -1):
        w = s if sgn == 1 else s.mirror()
        WP = P if sgn == 1 else _mirror_pivots(P)
        for j in range(len(WP)):
            tt = _triple_top(w, WP, j)
            found = _hs(w, WP, j) + tt + ([] if tt else _double_top(w, WP, j))
            for c in found:
                r = _track(w, c, last)
                if r is not None:
                    rows.append(_emit(w, c, r, sgn, last))
        for c, r in _flags(w, last):
            rows.append(_emit(w, c, r, sgn, last))
        if sgn == 1:
            for c, r in _cups(w, WP, last):
                rows.append(_emit(w, c, r, sgn, last))
            for j in range(len(WP)):
                for c in _line_patterns(w, WP, j):
                    r = _track(w, c, last)
                    if r is not None:
                        rows.append(_emit(w, c, r, sgn, last))
    rows = [r for r in rows if r["type"] in want]
    rows = _dedupe(rows)
    stats = _stats(rows)
    rows.sort(key=lambda r: (r["state_date"], r["quality"]), reverse=True)
    for r in rows:
        for k in ("_span", "_outcome", "_bias_dir"):
            r.pop(k, None)
    piv = [{"date": p["date"], "price": p["price"], "kind": p["kind"], "confirmed": p["conf_date"]} for p in P]
    return {**base, "pivots": piv,
            "tentative": {"date": tent["date"], "price": tent["price"], "kind": tent["kind"]} if tent else None,
            "patterns": rows, "stats": stats}


# ------------------------------------------------------------------ data

def _load(ticker: str, refresh: bool = False, prices_fn=None) -> dict:
    """The CHART bars of one security through TSCR's memo (techscreen.load: same split restating, same caches)."""
    from . import techscreen
    return techscreen.load(ticker, refresh, prices_fn)


def _frame_bars(packed, asof: str | None, period: str | None) -> list[dict]:
    """Packed columns -> bar dicts up to `asof`, starting `period` before the last of them."""
    f = packed.frame(asof)
    if not f.dates:
        return []
    start = None
    if period and period != "MAX":
        last = date.fromisoformat(f.dates[-1])
        start = (last - timedelta(days=PERIODS[period])).isoformat()
    out = []
    for i, d in enumerate(f.dates):
        if start and d < start:
            continue
        out.append({"date": d, "open": f.open[i], "high": f.high[i], "low": f.low[i], "close": f.close[i],
                    "volume": f.volume[i], "source": f.src[i]})
    return out


def _period(raw) -> str:
    p = str(raw or PERIOD_DEFAULT).strip().upper()
    if p not in PERIODS and p != "MAX":
        raise PatternError(f"período inválido '{raw}' ({', '.join(PERIODS)}, MAX) / invalid period '{raw}'")
    return p


def _asof(raw) -> str | None:
    s = str(raw or "").strip()
    if not s:
        return None
    try:
        return date.fromisoformat(s[:10]).isoformat()
    except ValueError:
        raise PatternError(f"asof deve ser AAAA-MM-DD: {s} / asof must be YYYY-MM-DD: {s}") from None


ASSUMPTIONS = [
    {"pt": "Regras geométricas explícitas, com tolerâncias fixas (docs/chartpat.md): um padrão é uma leitura mecânica, "
           "não uma recomendação de compra ou venda.",
     "en": "Explicit geometric rules with fixed tolerances (docs/chartpat.md): a pattern is a mechanical reading, not a "
           "buy or sell recommendation."},
    {"pt": "Sem olhar o futuro: um pivô só é usado a partir do pregão que o confirma; o estado de um padrão numa data usa "
           "só barras até ela. Um rompimento ocorrido antes da confirmação do último pivô é datado nessa confirmação.",
     "en": "No look-ahead: a pivot is used only from the session that confirms it; a pattern's state on a date uses only "
           "bars up to it. A breakout that happened before the last pivot was confirmed is dated on that confirmation."},
    {"pt": "Taxa de acerto dentro da amostra, no próprio ativo e período: poucos casos, sem custos, sem seleção fora da "
           "amostra — indicativa, não preditiva.",
     "en": "Hit rate is in-sample, on this security and period: few cases, no costs, no out-of-sample selection — "
           "indicative, not predictive."},
    {"pt": "Preços do CHART ajustados por desdobramentos, não por proventos: uma data ex pode parecer um rompimento de "
           "baixa.",
     "en": "CHART prices split-adjusted, not dividend-adjusted: an ex-date can look like a downside breakout."},
    {"pt": "Volume só entra na qualidade quando os 20 pregões anteriores ao rompimento vêm da mesma fonte (COTAHIST em "
           "R$, brapi em ações).",
     "en": "Volume enters the quality only when the 20 sessions before the breakout come from one source (COTAHIST in "
           "R$, brapi in shares)."},
]


def one(ticker: str, period: str = PERIOD_DEFAULT, swing=SWING_DEFAULT, types=None, asof: str | None = None,
        refresh: bool = False, prices_fn=None) -> dict:
    t0 = time.time()
    d = _load(ticker, refresh, prices_fn)
    bars = _frame_bars(d["bars"], asof, period)
    if not bars:
        raise LookupError(f"sem preços para {ticker} / no prices for {ticker}")
    res = analyze(bars, swing, types)
    sources = list(d.get("sources") or [])
    notes = []
    if res.get("short"):
        notes.append({"pt": "Histórico curto demais para procurar padrões.", "en": "Too little history to look for patterns."})
    if d.get("cotahist_units") == "raw":
        notes.append({"pt": "Barras do COTAHIST sem ajuste de desdobramentos: um desdobramento parece um rompimento.",
                      "en": "COTAHIST bars not restated for splits: a split looks like a breakout."})
    for e in d.get("errors") or []:
        notes.append({"pt": f"Falha ao atualizar: {str(e)[:160]} (preços já guardados)",
                      "en": f"Refresh failed: {str(e)[:160]} (prices already stored)"})
    sec = d.get("security") or {}
    return {
        "ticker": sec.get("ticker") or ticker.upper(), "name": sec.get("name"), "period": period, "asof": asof,
        "bars": [{k: b[k] for k in ("date", "open", "high", "low", "close", "volume")} for b in bars],
        **res, "notes": notes, "assumptions": ASSUMPTIONS, "rules": rules(),
        "source": "preços do CHART: " + (" + ".join(str(x) for x in sources) or "—"), "sources": sources,
        "ingested_at": d["bars"].ingested_at if hasattr(d.get("bars"), "ingested_at") else None,
        "stale": bool(d.get("errors")), "computed_at": now_iso(), "elapsed_ms": round((time.time() - t0) * 1000),
    }


def rules() -> dict:
    """The constants that define the rules (for the UI's definitions page)."""
    g = globals()
    keys = [k for k in g if k.isupper() and not k.startswith("_") and isinstance(g[k], (int, float, tuple))]
    return {**{k: g[k] for k in sorted(keys)}, "QUALITY_W": QUALITY_W}


# ------------------------------------------------------------------ universe scan (background job)

_jobs: dict[tuple, dict] = {}
_jobs_lock = threading.Lock()


def universe_code(raw: str | None) -> str:
    """The canonical code of a scan universe, without any request: a B3 index (members.code) or a US index
    (marketmap_us: SPX, NDX, DJIA, RUT and their aliases, SP500 included). Raises PatternError otherwise."""
    from . import config
    c = (raw or "IBOV").strip().upper()
    if config.MODE == "fixtures":
        return c
    from . import marketmap_us
    us = c if c in marketmap_us.INDEXES else marketmap_us.canonical(c)
    if us and marketmap_us.INDEXES[us]["region"] == "us":
        return us
    from . import members
    try:
        return members.code(c)
    except ValueError:
        raise PatternError(f"universo desconhecido: {c} (índice da B3, ou SPX/SP500, NDX, DJIA, RUT) / unknown "
                           f"universe: {c} (a B3 index, or SPX/SP500, NDX, DJIA, RUT)") from None


def scan_universe(code: str) -> dict:
    """{code, name, tickers (largest first, ≤ SCAN_MAX), requested, truncated, portfolio_date, source} of a code from
    universe_code(). B3 indexes via members.members (B3's portfolio of the day, cached); US indexes via
    marketmap_us.by_index (TradingView members, cap weight). Fixtures mode: the fixture security only."""
    from . import config
    if config.MODE == "fixtures":
        from . import fixtures
        return {"code": code, "name": "FIXTURE", "tickers": [fixtures.TICKER], "requested": 1, "truncated": False,
                "portfolio_date": None, "source": fixtures.SOURCE}
    from . import marketmap_us
    if code in marketmap_us.INDEXES:
        mm = marketmap_us.by_index(code)
        ms = [m for g in mm.get("groups") or [] for m in g.get("members") or []]
        ms.sort(key=lambda m: -(m.get("weight") or 0))
        tickers = [m.get("id") or f"{str(m['ticker']).replace('.', '-')}.US" for m in ms if m.get("ticker")]
        name, pdate, src = marketmap_us.INDEXES[code]["name"], None, "TradingView (membros / members)"
    else:
        from . import members
        m = members.members(code)
        rows = sorted((r for r in m["rows"] if r.get("ticker")), key=lambda r: -(r.get("weight") or 0))
        tickers = [r["ticker"] for r in rows]
        name, pdate, src = m.get("name") or code, m.get("date"), m.get("source")
    if not tickers:
        raise LookupError(f"sem membros para {code} / no members for {code}")
    uniq = list(dict.fromkeys(tickers))
    return {"code": code, "name": name, "tickers": uniq[:SCAN_MAX], "requested": len(uniq),
            "truncated": len(uniq) > SCAN_MAX, "portfolio_date": pdate, "source": src}


def _pick(res: dict, days: int, state: str | None) -> dict | None:
    """The security's most recent pattern whose state date is within the last `days` sessions (ties: quality)."""
    n = res.get("n_bars") or 0
    if not n or not res.get("patterns"):
        return None
    cut = res["_dates"][max(0, n - days)]
    ok = [p for p in res["patterns"] if p["state_date"] >= cut and (state in (None, "any") or p["state"] == state)]
    if not ok:
        return None
    return max(ok, key=lambda p: (p["state_date"], p["quality"]))


def _scan_one(ticker: str, period: str, sw, want, days: int, state: str | None, refresh: bool, prices_fn) -> dict:
    try:
        d = _load(ticker, refresh, prices_fn)
        bars = _frame_bars(d["bars"], None, period)
        res = analyze(bars, sw, want)
        res["_dates"] = [b["date"] for b in bars]
        p = _pick(res, days, state)
        sec = d.get("security") or {}
        row = {"ticker": sec.get("ticker") or ticker, "name": sec.get("name"), "last": res.get("last"),
               "last_close": res.get("last_close"), "pattern": None}
        if p:
            row["pattern"] = {k: p[k] for k in ("id", "type", "code", "label", "bias", "direction", "state", "reason",
                                                "state_date", "start", "detected", "breakout", "target", "targets",
                                                "invalidation", "target_hit", "quality", "distance_to_target")}
            st = res["stats"].get(p["type"]) or {}
            row["hit_rate"] = {"hit_rate": st.get("hit_rate"), "decided": st.get("decided"), "in_sample": True}
        if d.get("errors"):
            row["warnings"] = [str(x)[:160] for x in d["errors"][:2]]
        return row
    except Exception as e:  # one security failing never stops the scan
        return {"ticker": ticker, "error": {"pt": str(e)[:200], "en": str(e)[:200]}}
    finally:
        try:
            from . import store
            store.close()
        except Exception:  # noqa: BLE001 — closing a thread's connection is best effort
            pass


def _order(r: dict):
    p = r.get("pattern")
    return (0 if p else 1 if "error" not in r else 2, -(p["quality"] if p else 0), r.get("ticker") or "")


def _snapshot(job: dict) -> dict:
    rows = sorted(job["rows"], key=_order)
    return {k: v for k, v in job.items() if k not in ("rows", "thread")} | {
        "rows": rows, "progress": {"done": job["done"], "total": job["total"]},
        "counts": {"with_pattern": sum(1 for r in rows if r.get("pattern")),
                   "errors": sum(1 for r in rows if "error" in r), "scanned": len(rows)}}


def start_scan(universe: str, types=None, days: int = 10, state: str | None = None, swing=SWING_DEFAULT,
               period: str = PERIOD_DEFAULT, refresh: bool = False, prices_fn=None, wait: bool = False) -> dict:
    """Start (or join) the scan of a universe in a background thread and return its state at once: running (members
    being listed, then progress and the rows so far), done or error. A finished scan is served for SCAN_TTL seconds
    unless refresh; a running one is joined, never started twice. wait=True blocks until it ends (tests)."""
    sw = parse_swing(swing) if not isinstance(swing, tuple) else swing
    want = parse_types(types)
    st = (state or "any").lower()
    if st not in ("any", "forming", "confirmed", "failed"):
        raise PatternError(f"estado inválido '{state}' (any, forming, confirmed, failed) / invalid state '{state}'")
    days = max(1, min(int(days), 250))
    code = universe_code(universe)
    key = (code, tuple(want), days, st, swing_text(sw), period)
    with _jobs_lock:
        job = _jobs.get(key)
        reuse = job is not None and (job["status"] == "running" or (
            job["status"] == "done" and time.time() - job["t_end"] < SCAN_TTL and not refresh))
        if not reuse:
            job = {"status": "running", "phase": "members", "universe": {"code": code},
                   "params": {"types": want, "days": days, "state": st, "swing": swing_text(sw), "period": period},
                   "done": 0, "total": 0, "rows": [], "error": None, "started_at": now_iso(), "finished_at": None,
                   "t_end": 0.0}
            _jobs[key] = job
            old = sorted((k for k in _jobs if _jobs[k]["status"] != "running"), key=lambda k: _jobs[k]["t_end"])
            for k in old[:max(0, len(_jobs) - SCAN_KEEP)]:
                _jobs.pop(k, None)
            th = threading.Thread(target=_scan_work, args=(job, code, period, sw, want, days, st, refresh, prices_fn),
                                  daemon=True, name=f"chartpat-scan-{code}")
            job["thread"] = th
            th.start()
    if wait:
        job["thread"].join()
    with _jobs_lock:
        return _snapshot(job) | {"assumptions": ASSUMPTIONS}


def _scan_work(job, code, period, sw, want, days, st, refresh, prices_fn):
    try:
        uni = dict(scan_universe(code))
        tickers = uni.pop("tickers")
        with _jobs_lock:
            job["universe"] = uni | {"count": len(tickers)}
            job["total"], job["phase"] = len(tickers), "prices"
        with ThreadPoolExecutor(max_workers=max(1, min(SCAN_WORKERS, len(tickers)))) as pool:
            for row in pool.map(lambda t: _scan_one(t, period, sw, want, days, None if st == "any" else st, refresh,
                                                    prices_fn), tickers):
                with _jobs_lock:
                    job["rows"].append(row)
                    job["done"] += 1
        job["status"] = "done"
    except Exception as e:  # noqa: BLE001 — the job reports it (unknown index, members unavailable…)
        job["status"], job["error"] = "error", {"pt": str(e)[:200], "en": str(e)[:200]}
    finally:
        job["phase"], job["finished_at"], job["t_end"] = None, now_iso(), time.time()
        try:
            from . import store
            store.close()
        except Exception:  # noqa: BLE001 — best effort
            pass


# ------------------------------------------------------------------ routes

def h_one(q, ticker):
    """LTEC <ticker>: q: period= 6M|1Y|2Y (default)|3Y|5Y|10Y|MAX; swing= pct:5 | atr:2.5 (default); types= names,
    codes or groups; asof= YYYY-MM-DD (only bars up to it); refresh=1 skips TSCR's 10-minute price memo."""
    return one(ticker.upper(), _period(q.get("period")), q.get("swing") or SWING_DEFAULT, q.get("types"),
               _asof(q.get("asof")), q.get("refresh") == "1")


def h_scan(q):
    """LTEC scan: q: universe= IBOV|IBRA|SMLL|…|SPX (SP500)|NDX|DJIA|RUT; types=; days= sessions (default 10); state=
    any (default)|forming|confirmed|failed; swing=; period= (default 2Y); refresh=1 starts a new scan. Returns the
    job: status running (progress, rows so far) | done | error."""
    try:
        days = int(q.get("days") or 10)
    except ValueError:
        raise PatternError("days deve ser inteiro / days must be an integer") from None
    return start_scan(q.get("universe") or "IBOV", q.get("types"), days, q.get("state"),
                      q.get("swing") or SWING_DEFAULT, _period(q.get("period")), q.get("refresh") == "1")


def h_types(q):
    """The pattern catalogue (types, codes, groups, target formulas) and the rule constants, for the UI."""
    return {"types": [{"type": t, **m} for t, m in TYPES.items()], "groups": GROUPS, "rules": rules(),
            "swing_default": swing_text(SWING_DEFAULT), "assumptions": ASSUMPTIONS}


ROUTES_GET = [
    (r"^/api/chartpat/types$", h_types),
    (r"^/api/chartpat/scan$", h_scan),
    (r"^/api/chartpat/([A-Za-z0-9._^=\-]+)$", h_one),
]
