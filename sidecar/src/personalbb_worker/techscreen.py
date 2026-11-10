"""TSCR: technical-condition screen over a universe (a W list passed as tickers, or the members of a B3 index), as
of any past date — "crossed the 200-day average", "broke out to a new high", "RSI left oversold", "abnormal volume".

Data: the CHART path (app.h_prices: B3 via brapi / imported COTAHIST, .US via Tiingo, .CRYPTO, …), the security's
whole stored history exactly as CHART requests it (no years trim: the EMA/RSI seed is the first stored bar, whatever
the conditions or the as-of date), one request per security through the providers' own caches (brapi quotes 15 min /
full history 6 h), at most WORKERS at a time, and memoised here MEMO_TTL seconds in compact columns (Packed) so
editing the conditions re-screens without a new download. Prices are the chart's candles in today's shares:
split-adjusted when the bars can be restated (B3: brapi's share events, raw COTAHIST without them is flagged; US: the
Tiingo close is as traded and is divided here by its split_adj, the volume multiplied by it, as DES and FFLD do —
CHART draws US candles as traded), NOT dividend-adjusted (an ex-dividend drop is a real move of the quoted price);
only the gap conditions restate the previous close to today's dividend basis, as ANOM does, so an ex-date is not a
gap.

Indicators come from techind.py, the worker's port of the chart's indicators.ts (golden-vector parity, decision D3):
same formulas bar for bar. SMAs, highs/lows, volume and gaps are exactly CHART's; EMA/RSI depend on where the series
starts and CHART warms its studies on 300 bars before the visible window, so a long EMA can differ slightly from the
line drawn on CHART (see ASSUMPTIONS).

Conditions — a token CODE:param:param…; trailing parameters may be left out (defaults below):
  XA:a:b:K / XB:a:b:K   a crossed above / below b on one of the last K sessions: a[t−1] ≤ b[t−1] and a[t] > b[t]
                        (below: ≥ and <). a, b ∈ CLOSE | SMAn | EMAn: price vs average, or golden / death cross.
                        "XA:SMA200" = XA:CLOSE:SMA200.
  ABOVE:a:b / BELOW:a:b a is above / below b on the as-of session (a state, not an event).
  HIGH:N:basis:K        new N-session high on one of the last K sessions: the close (basis CLOSE) or the day's high
                        (basis HIGH) is strictly above every one of the previous N−1 sessions. N = 252 ≈ 52 weeks.
  LOW:N:basis:K         new N-session low (basis CLOSE or LOW), strictly below the previous N−1.
  RSIUP:n:L:K           Wilder RSI(n) left oversold: RSI[t−1] < L ≤ RSI[t] (L = 30) on one of the last K sessions.
  RSIDN:n:L:K           left overbought: RSI[t−1] > L ≥ RSI[t] (L = 70).
  VOL:N:x:K             abnormal volume: volume[t] / mean(volume of the N sessions BEFORE t) ≥ x. Only when bar t and
                        those N come from the same source: COTAHIST stores the financial volume (R$), brapi and
                        Tiingo count shares, so a window mixing them is null ("mixed volume sources"), never a ratio.
  VOLZ:N:x:K            abnormal volume as a z-score: (volume[t] − that mean) / its population σ ≥ x (same rule).
  GAPUP:p:K / GAPDN:p:K open[t] / previous close − 1 ≥ p % (gap down: ≤ −p %).
Thresholds are compared after rounding the statistic to 9 decimals, so a gap of exactly 2 % (10 → 9.80) is a 2 % gap.
Event conditions take the most recent event in the window and report whether its state still holds on the as-of
session ("holds": price still above the average after XA, RSI still ≥ L after RSIUP…); a reversed event stays a
match (it happened) and is flagged "reverted" on screen.
Presets (PRESETS) name the common ones: MA200, GOLDEN, BRK52, RSI…  Conditions combine with AND or OR.

Three-valued results, never a guess: each condition is true (with the session it happened and the values that show
it), false, or null when the data cannot say — too little history for the indicator ("need 201 sessions, have 62"),
or a missing input inside the window (named in "missing"). AND is true only when every condition is true, false as
soon as one is false; OR is true as soon as one is true, false only when all are false; anything else is null.
A result decided while some condition was null is flagged partial, with the missing inputs listed. Bars without a
valid close are not sessions (as on CHART, which drops them before drawing its studies); one inside a condition's
look-back flags the result partial and names its date in "missing".

As-of: every series is cut at the as-of date before anything is computed, so no value after it is ever read. History
is today's split-adjusted one (levels before a later split are rescaled; crosses, highs, ratios and gaps are not
affected). The latest session of the universe is the newest date shared by at least a fifth of the screened names; a
name whose last bar is older is evaluated on that bar and flagged stale. Today's bar before the close (B3: brapi
~15 min delayed) is provisional: an intraday cross or volume count can still change.
"""

import math
import re
import sys
import threading
import time
from array import array
from bisect import bisect_right
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

from . import techind
from .net import now_iso

MAX_TICKERS = 150
MAX_CONDS = 8
WORKERS = 4            # concurrent h_prices calls (brapi's own single-flight and caches sit underneath)
MEMO_TTL = 10 * 60
MEMO_MAX_BARS = 1_500_000  # bars kept in the memo across securities (~60 bytes each in Packed columns)
SPEC_MAX = 400         # characters of a SALT rule's condition text
ROUND = 9              # decimals a statistic is rounded to before it meets its threshold (float noise at the edge)
GAP_LIST = 5           # dates of skipped bars named in "missing"
BRT = timezone(timedelta(hours=-3))
LINE_RX = re.compile(r"^(?:CLOSE|(SMA|EMA)(\d{1,3}))$")
TOKEN_SPLIT = re.compile(r"[\s,;]+")

_memo: dict[str, tuple[float, dict]] = {}
_memo_lock = threading.Lock()


# ------------------------------------------------------------------ condition catalogue

def _p(key, typ, default, pt, en, lo=None, hi=None, choices=None):
    return {"key": key, "type": typ, "default": default, "pt": pt, "en": en, "min": lo, "max": hi, "choices": choices}


_WITHIN = lambda d: _p("within", "int", d, "Em até (pregões)", "Within (sessions)", 1, 60)  # noqa: E731
_LINES = lambda: [_p("a", "line", "CLOSE", "Série", "Series"), _p("b", "line", "SMA200", "Referência", "Reference")]  # noqa: E731

CATALOGUE: list[dict] = [
    {"code": "XA", "kind": "crossed_above", "event": True, "pt": "Cruzou acima", "en": "Crossed above",
     "params": [*_LINES(), _WITHIN(1)],
     "help": {"pt": "A série passa de ≤ para > a referência (preço vs média, ou média curta vs longa). O evento mais recente "
                    "da janela conta mesmo que tenha revertido depois (marcado 'revertido').",
              "en": "The series goes from ≤ to > the reference (price vs average, or short vs long average). The latest "
                    "event in the window counts even if it reversed later (flagged 'reverted')."}},
    {"code": "XB", "kind": "crossed_below", "event": True, "pt": "Cruzou abaixo", "en": "Crossed below",
     "params": [*_LINES(), _WITHIN(1)],
     "help": {"pt": "A série passa de ≥ para < a referência (revertido depois = marcado 'revertido').",
              "en": "The series goes from ≥ to < the reference (reversed later = flagged 'reverted')."}},
    {"code": "ABOVE", "kind": "above", "event": False, "pt": "Acima de", "en": "Above",
     "params": _LINES(),
     "help": {"pt": "A série está acima da referência no pregão de referência.",
              "en": "The series is above the reference on the as-of session."}},
    {"code": "BELOW", "kind": "below", "event": False, "pt": "Abaixo de", "en": "Below",
     "params": _LINES(),
     "help": {"pt": "A série está abaixo da referência no pregão de referência.",
              "en": "The series is below the reference on the as-of session."}},
    {"code": "HIGH", "kind": "made_high", "event": True, "pt": "Nova máxima", "en": "New high",
     "params": [_p("n", "int", 252, "Janela (pregões)", "Window (sessions)", 5, 1000),
                _p("basis", "enum", "CLOSE", "Base", "Basis", choices=["CLOSE", "HIGH"]), _WITHIN(1)],
     "help": {"pt": "Fechamento (ou máxima do dia) acima de todos os N−1 pregões anteriores: rompimento. 252 ≈ 52 semanas.",
              "en": "Close (or the day's high) above every one of the previous N−1 sessions: a breakout. 252 ≈ 52 weeks."}},
    {"code": "LOW", "kind": "made_low", "event": True, "pt": "Nova mínima", "en": "New low",
     "params": [_p("n", "int", 252, "Janela (pregões)", "Window (sessions)", 5, 1000),
                _p("basis", "enum", "CLOSE", "Base", "Basis", choices=["CLOSE", "LOW"]), _WITHIN(1)],
     "help": {"pt": "Fechamento (ou mínima do dia) abaixo de todos os N−1 pregões anteriores.",
              "en": "Close (or the day's low) below every one of the previous N−1 sessions."}},
    {"code": "RSIUP", "kind": "rsi_exit_oversold", "event": True, "pt": "IFR saiu da sobrevenda", "en": "RSI left oversold",
     "params": [_p("n", "int", 14, "Períodos", "Periods", 2, 100), _p("level", "num", 30, "Nível", "Level", 1, 99), _WITHIN(5)],
     "help": {"pt": "IFR (Wilder) estava abaixo do nível e fecha nele ou acima (voltou abaixo depois = 'revertido').",
              "en": "RSI (Wilder) was below the level and closes at or above it (back below later = 'reverted')."}},
    {"code": "RSIDN", "kind": "rsi_exit_overbought", "event": True, "pt": "IFR saiu da sobrecompra", "en": "RSI left overbought",
     "params": [_p("n", "int", 14, "Períodos", "Periods", 2, 100), _p("level", "num", 70, "Nível", "Level", 1, 99), _WITHIN(5)],
     "help": {"pt": "IFR (Wilder) estava acima do nível e fecha nele ou abaixo (voltou acima depois = 'revertido').",
              "en": "RSI (Wilder) was above the level and closes at or below it (back above later = 'reverted')."}},
    {"code": "VOL", "kind": "abnormal_volume", "event": True, "pt": "Volume anormal (×média)", "en": "Abnormal volume (×avg)",
     "params": [_p("n", "int", 20, "Média de (pregões)", "Average of (sessions)", 5, 250),
                _p("x", "num", 2, "Mínimo (×)", "At least (×)", 1, 100), _WITHIN(1)],
     "help": {"pt": "Volume do pregão ÷ média dos N pregões anteriores (o próprio pregão fica fora da média). Só com os N "
                    "da mesma fonte do pregão: COTAHIST traz volume financeiro (R$), brapi em ações.",
              "en": "Session volume ÷ average of the N previous sessions (the session itself is not in the average). Only "
                    "when those N share the session's source: COTAHIST holds the financial volume (R$), brapi shares."}},
    {"code": "VOLZ", "kind": "abnormal_volume", "event": True, "pt": "Volume anormal (z)", "en": "Abnormal volume (z)",
     "params": [_p("n", "int", 20, "Média de (pregões)", "Average of (sessions)", 5, 250),
                _p("x", "num", 2, "z mínimo", "Minimum z", 0.5, 20), _WITHIN(1)],
     "help": {"pt": "(Volume − média dos N anteriores) ÷ desvio-padrão populacional deles (mesma fonte, como no ×média).",
              "en": "(Volume − mean of the N previous) ÷ their population standard deviation (same source, as for ×avg)."}},
    {"code": "GAPUP", "kind": "gap_up", "event": True, "pt": "Gap de alta", "en": "Gap up",
     "params": [_p("pct", "num", 2, "Mínimo (%)", "At least (%)", 0.1, 50), _WITHIN(1)],
     "help": {"pt": "Abertura ÷ fechamento anterior (ajustado a proventos) − 1 ≥ p%.",
              "en": "Open ÷ previous close (dividend-restated) − 1 ≥ p%."}},
    {"code": "GAPDN", "kind": "gap_down", "event": True, "pt": "Gap de baixa", "en": "Gap down",
     "params": [_p("pct", "num", 2, "Mínimo (%)", "At least (%)", 0.1, 50), _WITHIN(1)],
     "help": {"pt": "Abertura ÷ fechamento anterior (ajustado a proventos) − 1 ≤ −p%.",
              "en": "Open ÷ previous close (dividend-restated) − 1 ≤ −p%."}},
]
BY_CODE = {c["code"]: c for c in CATALOGUE}

# Named conditions (also command-line tails of TSCR). The first four are the headline chips.
PRESETS: dict[str, dict] = {
    "MA200": {"token": "XA:CLOSE:SMA200:5", "pt": "Cruzou a MM200", "en": "Crossed the 200-day MA"},
    "BRK52": {"token": "HIGH:252:CLOSE:1", "pt": "Rompeu máxima 52s", "en": "52-week breakout"},
    "RSI": {"token": "RSIUP:14:30:5", "pt": "IFR saiu da sobrevenda", "en": "RSI left oversold"},
    "VOLX": {"token": "VOL:20:2:1", "pt": "Volume anormal", "en": "Abnormal volume"},
    "BRK20": {"token": "HIGH:20:CLOSE:1", "pt": "Rompeu máxima 20d", "en": "20-day breakout"},
    "GOLDEN": {"token": "XA:SMA50:SMA200:10", "pt": "Cruz dourada (50×200)", "en": "Golden cross (50×200)"},
    "DEATH": {"token": "XB:SMA50:SMA200:10", "pt": "Cruz da morte (50×200)", "en": "Death cross (50×200)"},
    "MA200DN": {"token": "XB:CLOSE:SMA200:5", "pt": "Perdeu a MM200", "en": "Lost the 200-day MA"},
    "LOW52": {"token": "LOW:252:CLOSE:1", "pt": "Nova mínima 52s", "en": "New 52-week low"},
    "RSIOB": {"token": "RSIDN:14:70:5", "pt": "IFR saiu da sobrecompra", "en": "RSI left overbought"},
    "ABOVE200": {"token": "ABOVE:CLOSE:SMA200", "pt": "Acima da MM200", "en": "Above the 200-day MA"},
    "GAP": {"token": "GAPUP:2:1", "pt": "Gap de alta ≥ 2%", "en": "Gap up ≥ 2%"},
}


class SpecError(ValueError):
    """A condition the screen cannot read; the message is bilingual (pt / en)."""


def _line_name(ref: str, lang: str) -> str:
    if ref == "CLOSE":
        return "Preço" if lang == "pt" else "Price"
    m = LINE_RX.match(ref)
    kind, n = m.group(1), m.group(2)
    return f"{'MM' if kind == 'SMA' else 'MME'}{n}" if lang == "pt" else f"{kind}{n}"


def _fmt_num(x: float) -> str:
    return f"{x:g}"


def _parse_value(p: dict, raw: str):
    raw = raw.strip().upper()
    if p["type"] == "line":
        m = LINE_RX.match(raw)
        if not m or (m.group(2) and not 2 <= int(m.group(2)) <= 400):
            raise SpecError(f"série inválida '{raw}' (CLOSE, SMAn ou EMAn, n de 2 a 400) / invalid series '{raw}' "
                            "(CLOSE, SMAn or EMAn, n from 2 to 400)")
        return raw if raw == "CLOSE" else f"{m.group(1)}{int(m.group(2))}"
    if p["type"] == "enum":
        if raw not in p["choices"]:
            raise SpecError(f"{p['key']} deve ser {'/'.join(p['choices'])} / {p['key']} must be {'/'.join(p['choices'])}")
        return raw
    if p["key"] == "n" and raw in ("52W", "52S"):
        raw = "252"
    try:
        x = float(raw)
    except ValueError:
        raise SpecError(f"{p['key']} numérico: '{raw}' / {p['key']} must be numeric: '{raw}'") from None
    if not math.isfinite(x) or not p["min"] <= x <= p["max"]:
        raise SpecError(f"{p['key']} fora do intervalo {p['min']:g}–{p['max']:g}: {raw} / "
                        f"{p['key']} out of range {p['min']:g}–{p['max']:g}: {raw}")
    if p["type"] == "int":
        if x != int(x):
            raise SpecError(f"{p['key']} inteiro: {raw} / {p['key']} must be an integer: {raw}")
        return int(x)
    return x


def parse_cond(token: str) -> dict:
    """One condition token (or preset name) -> {id (canonical token), code, kind, event, params, need, label}."""
    tok = (token or "").strip().upper()
    if tok in PRESETS:
        tok = PRESETS[tok]["token"]
    parts = tok.split(":")
    spec = BY_CODE.get(parts[0])
    if not spec:
        raise SpecError(f"condição desconhecida '{token}' — use {', '.join(BY_CODE)} ou {', '.join(PRESETS)} / "
                        f"unknown condition '{token}' — use {', '.join(BY_CODE)} or {', '.join(PRESETS)}")
    vals = [v for v in parts[1:]]
    pdefs = spec["params"]
    lines = [p for p in pdefs if p["type"] == "line"]
    # "XA:SMA200" (one series) means the price against it.
    if len(lines) == 2 and vals and LINE_RX.match(vals[0].strip().upper()) and (len(vals) == 1 or not LINE_RX.match(vals[1].strip().upper())):
        vals = ["CLOSE", *vals]
    if len(vals) > len(pdefs):
        raise SpecError(f"parâmetros demais em '{token}' / too many parameters in '{token}'")
    params = {}
    for i, p in enumerate(pdefs):
        params[p["key"]] = _parse_value(p, vals[i]) if i < len(vals) and vals[i].strip() != "" else p["default"]
    if len(lines) == 2 and params["a"] == params["b"]:
        raise SpecError(f"série e referência iguais em '{token}' / series and reference are the same in '{token}'")
    cid = ":".join([spec["code"], *(_fmt_num(params[p["key"]]) if p["type"] in ("int", "num") else params[p["key"]] for p in pdefs)])
    c = {"id": cid, "code": spec["code"], "kind": spec["kind"], "event": spec["event"], "params": params}
    c["need"] = need(c)
    c["label"] = label(c)
    return c


def _first_index(ref: str) -> int:
    """Bar index of the first value of a line (CLOSE 0, SMAn / EMAn n−1)."""
    m = LINE_RX.match(ref)
    return int(m.group(2)) - 1 if m.group(2) else 0


def need(c: dict) -> int:
    """Sessions of history the condition needs to be decided on every session of its window."""
    p, code = c["params"], c["code"]
    k = p.get("within", 1)
    if code in ("XA", "XB"):
        return max(_first_index(p["a"]), _first_index(p["b"])) + 1 + k
    if code in ("ABOVE", "BELOW"):
        return max(_first_index(p["a"]), _first_index(p["b"])) + 1
    if code in ("HIGH", "LOW"):
        return p["n"] + k - 1
    if code in ("RSIUP", "RSIDN"):
        return p["n"] + 1 + k
    if code in ("VOL", "VOLZ"):
        return p["n"] + k
    return 1 + k  # gaps


def label(c: dict) -> dict:
    p, code = c["params"], c["code"]
    out = {}
    for lang in ("pt", "en"):
        pt = lang == "pt"
        k = p.get("within", 1)
        win = ("no pregão" if k == 1 else f"em {k} pregões") if pt else ("on the session" if k == 1 else f"within {k} sessions")
        if code in ("XA", "XB", "ABOVE", "BELOW"):
            a, b = _line_name(p["a"], lang), _line_name(p["b"], lang)
            verb = {"XA": ("cruzou acima de", "crossed above"), "XB": ("cruzou abaixo de", "crossed below"),
                    "ABOVE": ("acima de", "above"), "BELOW": ("abaixo de", "below")}[code][0 if pt else 1]
            out[lang] = f"{a} {verb} {b}" + (f" {win}" if code in ("XA", "XB") else "")
        elif code in ("HIGH", "LOW"):
            n = p["n"]
            span = ("52 semanas" if pt else "52 weeks") if n == 252 else (f"{n} pregões" if pt else f"{n} sessions")
            basis = {"CLOSE": ("fechamento", "close"), "HIGH": ("máxima do dia", "intraday high"),
                     "LOW": ("mínima do dia", "intraday low")}[p["basis"]][0 if pt else 1]
            what = ("Nova máxima" if code == "HIGH" else "Nova mínima") if pt else ("New high" if code == "HIGH" else "New low")
            out[lang] = f"{what} de {span} ({basis}) {win}" if pt else f"{what} of {span} ({basis}) {win}"
        elif code in ("RSIUP", "RSIDN"):
            lvl = _fmt_num(p["level"])
            if pt:
                out[lang] = (f"IFR{p['n']} voltou acima de {lvl} {win}" if code == "RSIUP" else f"IFR{p['n']} voltou abaixo de {lvl} {win}")
            else:
                out[lang] = (f"RSI{p['n']} back above {lvl} {win}" if code == "RSIUP" else f"RSI{p['n']} back below {lvl} {win}")
        elif code in ("VOL", "VOLZ"):
            x = _fmt_num(p["x"])
            if code == "VOL":
                out[lang] = (f"Volume ≥ {x}× a média de {p['n']} pregões {win}" if pt else f"Volume ≥ {x}× its {p['n']}-session average {win}")
            else:
                out[lang] = (f"Volume z ≥ {x} ({p['n']} pregões) {win}" if pt else f"Volume z ≥ {x} ({p['n']} sessions) {win}")
        else:
            pc = _fmt_num(p["pct"])
            up = code == "GAPUP"
            out[lang] = (f"Gap de {'alta' if up else 'baixa'} ≥ {pc}% {win}" if pt else f"Gap {'up' if up else 'down'} ≥ {pc}% {win}")
    return out


def parse_conds(raw) -> list[dict]:
    """A list of tokens, or one string of tokens separated by commas / spaces / semicolons -> conditions (deduplicated)."""
    toks = raw if isinstance(raw, list) else TOKEN_SPLIT.split(str(raw or ""))
    out, seen = [], set()
    for t in toks:
        t = str(t).strip()
        if not t:
            continue
        c = parse_cond(t)
        if c["id"] not in seen:
            seen.add(c["id"])
            out.append(c)
    if not out:
        raise SpecError("nenhuma condição — ex.: conds=MA200,VOLX / no condition — e.g. conds=MA200,VOLX")
    if len(out) > MAX_CONDS:
        raise SpecError(f"no máximo {MAX_CONDS} condições / at most {MAX_CONDS} conditions")
    return out


def parse_logic(raw) -> str:
    lg = str(raw or "and").strip().lower()
    if lg not in ("and", "or"):
        raise SpecError("logic deve ser and ou or / logic must be and or or")
    return lg


def parse_spec(text: str) -> tuple[str, list[dict]]:
    """A saved condition text ("AND XA:CLOSE:SMA200:1 VOL:20:2:1"; the logic word is optional, AND by default)."""
    toks = [t for t in TOKEN_SPLIT.split(str(text or "").strip()) if t]
    logic = "and"
    if toks and toks[0].upper() in ("AND", "OR"):
        logic = toks.pop(0).lower()
    return logic, parse_conds(toks)


def spec_text(logic: str, conds: list[dict]) -> str:
    return " ".join([logic.upper(), *(c["id"] for c in conds)])


def clean_spec(text) -> str:
    """Validated, canonical condition text for a SALT technical rule (raises SpecError, a ValueError)."""
    if not isinstance(text, str) or len(text) > SPEC_MAX:
        raise SpecError(f"condições técnicas: texto de até {SPEC_MAX} caracteres / technical conditions: text of up to "
                        f"{SPEC_MAX} characters")
    logic, conds = parse_spec(text)
    return spec_text(logic, conds)


# ------------------------------------------------------------------ evaluation (pure)

_NAN = float("nan")
_PX = ("open", "high", "low", "close", "volume", "adj_close")


_SPLIT_DIV = ("open", "high", "low", "close")  # ÷ split_adj; volume × split_adj (shares); adj_close as given


def _num(x) -> float:
    return float(x) if techind.is_num(x) else _NAN


def split_factor(b: dict) -> float:
    """The factor that puts a bar in today's shares (contract prices.v1, the rule of football.restate_bars and DES):
    US bars carry the close as traded and split_adj = the product of the splits after the bar, so price ÷ split_adj and
    volume × split_adj; B3 bars restated by the worker carry close_raw (and never a US split_adj) and are used as they
    are; any other bar (brapi, Yahoo, crypto) is already in today's units."""
    k = b.get("split_adj")
    if b.get("close_raw") is None and techind.is_num(k) and k > 0:
        return float(k)
    return 1.0


def _restated(b: dict, col: str, k: float) -> float:
    v = _num(b.get(col))
    if k == 1.0:
        return v
    return v / k if col in _SPLIT_DIV else v * k if col == "volume" else v


def _opt(x: float):
    return None if x != x else x  # NaN -> None


class Packed:
    """One security's bars (ascending, any provider shape) in compact columns: an interned date list, float arrays
    (NaN = missing) and a source index per bar. What the memo keeps (a dict per bar costs ~10× more) and what
    frame() cuts at an as-of date. Every bar is put in today's shares first (split_factor: US closes as traded ÷
    split_adj, volume × it), so a split is never read as a crash, a new low, a cross or abnormal volume; split_bars
    counts the bars restated that way."""

    __slots__ = ("dates", "cols", "src", "src_names", "last", "ingested_at", "split_bars")

    def __init__(self, bars: list[dict]):
        rows = sorted((b for b in bars or [] if b.get("date")), key=lambda b: str(b["date"])[:10])
        self.dates = [sys.intern(str(b["date"])[:10]) for b in rows]
        ks = [split_factor(b) for b in rows]
        self.split_bars = sum(1 for k in ks if k != 1.0)
        self.cols = {c: array("d", (_restated(b, c, k) for b, k in zip(rows, ks))) for c in _PX}
        names: list = []
        index: dict = {}
        src = array("H")
        for b in rows:
            s = b.get("source")
            if s not in index:
                index[s] = len(names)
                names.append(s)
            src.append(index[s])
        self.src, self.src_names = src, names
        good = [b for b in rows if _valid_close(b.get("close"))]
        # the newest bar with a close: its date, fetch time and source decide whether today's bar is provisional
        self.last = {k: good[-1].get(k) for k in ("date", "ingested_at", "source")} if good else None
        self.ingested_at = max((str(b["ingested_at"]) for b in rows if b.get("ingested_at")), default=None)

    def __len__(self):
        return len(self.dates)

    def frame(self, asof: str | None = None) -> "Frame":
        """The bars up to the as-of date (no later value is read) with a valid close; the dates of those without one
        are kept in Frame.skipped."""
        hi = bisect_right(self.dates, asof) if asof else len(self.dates)
        close = self.cols["close"]
        keep, skipped = [], []
        for i in range(hi):
            (keep if _valid_close(close[i]) else skipped).append(i)
        col = {k: [_opt(self.cols[k][i]) for i in keep] for k in _PX}
        return Frame([self.dates[i] for i in keep], col, [self.src_names[self.src[i]] for i in keep],
                     [self.dates[i] for i in skipped])


def _valid_close(x) -> bool:
    return techind.is_num(x) and x > 0


class Frame:
    """One security's sessions up to the as-of date, as aligned lists (None = missing), with indicators computed
    once on demand. Build it with Packed(bars).frame(asof)."""

    def __init__(self, dates: list[str], col: dict[str, list], src: list, skipped: list[str] | None = None):
        self.dates = dates
        self.open, self.high, self.low = col["open"], col["high"], col["low"]
        self.close, self.volume, self.adj = col["close"], col["volume"], col["adj_close"]
        self.src = src
        self.skipped = skipped or []
        # run[i]: how many sessions up to i (included) come from bar i's source without interruption
        self.run: list[int] = []
        for i, s in enumerate(src):
            self.run.append(self.run[-1] + 1 if i and src[i - 1] == s else 1)
        self._cache: dict = {}

    def __len__(self):
        return len(self.dates)

    def _get(self, key, make):
        if key not in self._cache:
            self._cache[key] = make()
        return self._cache[key]

    def line(self, ref: str) -> list:
        if ref == "CLOSE":
            return self.close
        m = LINE_RX.match(ref)
        n = int(m.group(2))
        fn = techind.sma if m.group(1) == "SMA" else techind.ema
        return self._get(ref, lambda: fn(self.close, n))

    def rsi(self, n: int) -> list:
        return self._get(("RSI", n), lambda: techind.rsi(self.close, n))

    def vol_ratio(self, n: int) -> list:
        return self._get(("VR", n), lambda: techind.vol_ratio(self.volume, n))

    def vol_z(self, n: int) -> list:
        return self._get(("VZ", n), lambda: techind.vol_zscore(self.volume, n))

    def vol_avg(self, n: int) -> list:
        return self._get(("VA", n), lambda: techind.vol_avg_prev(self.volume, n))

    def vol_sd(self, n: int) -> list:
        return self._get(("VS", n), lambda: techind.shift(techind.stdev(self.volume, n), 1))

    def same_source(self, i: int, n: int) -> bool:
        """Bar i and the n sessions before it come from one source (one volume unit)."""
        return self.run[i] >= n + 1

    def prior_extreme(self, basis: str, n: int, i: int, highest: bool):
        """Max (min) of the basis series over the n−1 sessions before i; None when short or a value is missing."""
        lo = i - (n - 1)
        if lo < 0:
            return None
        series = {"CLOSE": self.close, "HIGH": self.high, "LOW": self.low}[basis]
        window = series[lo:i]
        fn = techind.rolling_max if highest else techind.rolling_min
        return fn(window, n - 1)[-1]

    def prev_close_restated(self, i: int):
        """Previous close on bar i's dividend basis (adj[i−1] ÷ (adj[i] ÷ close[i])); the plain previous close when
        the bars carry no adjusted close."""
        pc, c, a0, a1 = self.close[i - 1], self.close[i], self.adj[i - 1], self.adj[i]
        if not techind.is_num(pc):
            return None
        if techind.is_num(a0) and techind.is_num(a1) and techind.is_num(c) and a1 > 0 and c > 0:
            return a0 / (a1 / c)
        return pc


def _v(pt: str, en: str, v, fmt: str) -> dict:
    return {"pt": pt, "en": en, "v": v if techind.is_num(v) else None, "fmt": fmt}


def _r(x: float) -> float:
    """A statistic rounded to ROUND decimals before it meets a threshold: 9.8 / 10 − 1 = −0.0199999… is −2 %."""
    return round(x, ROUND)


def _cause(tag_pt: str, tag_en: str, pt: str, en: str) -> dict:
    """Why a value is null although no input is missing (tag = the short name listed in "missing")."""
    return {"tag_pt": tag_pt, "tag_en": tag_en, "pt": pt, "en": en}


def _at(f: Frame, c: dict, i: int) -> tuple[bool | None, list[dict], dict | None]:
    """(hit, justifying values, cause) of condition c on bar i; hit None when an input is missing (cause None) or the
    statistic is undefined although nothing is missing (cause says why)."""
    p, code = c["params"], c["code"]
    nums = techind.is_num
    if code in ("XA", "XB", "ABOVE", "BELOW"):
        a, b = f.line(p["a"]), f.line(p["b"])
        an, bn = _line_name(p["a"], "pt"), _line_name(p["b"], "pt")
        ae, be = _line_name(p["a"], "en"), _line_name(p["b"], "en")
        vals = [_v(an, ae, a[i], "px"), _v(bn, be, b[i], "px")]
        if code in ("ABOVE", "BELOW"):
            if not (nums(a[i]) and nums(b[i])):
                return None, vals, None
            vals.append(_v("Distância", "Distance", a[i] / b[i] - 1 if b[i] else None, "pct"))
            return (a[i] > b[i]) if code == "ABOVE" else (a[i] < b[i]), vals, None
        if i < 1:
            return None, vals, None
        vals += [_v(f"{an} ant.", f"prev {ae}", a[i - 1], "px"), _v(f"{bn} ant.", f"prev {be}", b[i - 1], "px")]
        if not all(nums(x) for x in (a[i], b[i], a[i - 1], b[i - 1])):
            return None, vals, None
        if code == "XA":
            return a[i - 1] <= b[i - 1] and a[i] > b[i], vals, None
        return a[i - 1] >= b[i - 1] and a[i] < b[i], vals, None
    if code in ("HIGH", "LOW"):
        hi = code == "HIGH"
        series = {"CLOSE": f.close, "HIGH": f.high, "LOW": f.low}[p["basis"]]
        x = series[i]
        prior = f.prior_extreme(p["basis"], p["n"], i, hi)
        bpt, ben = {"CLOSE": ("Fechamento", "Close"), "HIGH": ("Máxima", "High"), "LOW": ("Mínima", "Low")}[p["basis"]]
        vals = [_v(bpt, ben, x, "px"),
                _v(f"{'Máx.' if hi else 'Mín.'} {p['n'] - 1} ant.", f"prior {p['n'] - 1} {'max' if hi else 'min'}", prior, "px")]
        if not (nums(x) and nums(prior)):
            return None, vals, None
        vals.append(_v("Acima/abaixo", "Beyond", x / prior - 1 if prior else None, "pct"))
        return (x > prior) if hi else (x < prior), vals, None
    if code in ("RSIUP", "RSIDN"):
        r = f.rsi(p["n"])
        lvl = p["level"]
        cur, prev = r[i], r[i - 1] if i >= 1 else None
        vals = [_v(f"IFR{p['n']}", f"RSI{p['n']}", cur, "num"), _v("IFR ant.", "prev RSI", prev, "num"),
                _v("Nível", "Level", lvl, "num")]
        if not (nums(cur) and nums(prev)):
            return None, vals, None
        cur, prev = _r(cur), _r(prev)
        return (prev < lvl <= cur) if code == "RSIUP" else (prev > lvl >= cur), vals, None
    if code in ("VOL", "VOLZ"):
        n = p["n"]
        vol = f.volume[i]
        mixed = i >= n and not f.same_source(i, n)
        avg = None if mixed else f.vol_avg(n)[i]
        stat = None if mixed else (f.vol_ratio(n)[i] if code == "VOL" else f.vol_z(n)[i])
        vals = [_v("Volume", "Volume", vol, "int"), _v(f"Média {n} ant.", f"prior {n} avg", avg, "int"),
                _v("× média" if code == "VOL" else "z", "× avg" if code == "VOL" else "z", stat, "x" if code == "VOL" else "num")]
        if mixed:
            srcs = sorted({str(s) for s in f.src[i - n:i + 1]})
            return None, vals, _cause(
                "volume de fontes diferentes", "mixed volume sources",
                f"volumes de fontes diferentes no pregão e nos {n} anteriores ({', '.join(srcs)}): COTAHIST traz volume "
                "financeiro (R$), brapi/Tiingo ações — não comparáveis",
                f"volumes from different sources in the session and the {n} before it ({', '.join(srcs)}): COTAHIST "
                "holds the financial volume (R$), brapi/Tiingo shares — not comparable")
        if not nums(stat):
            if nums(vol) and nums(avg):
                if code == "VOL" and avg <= 0:
                    return None, vals, _cause("média de volume zero", "zero average volume",
                                              f"média de volume zero nos {n} pregões anteriores (sem negócios)",
                                              f"zero average volume over the {n} previous sessions (no trades)")
                if code == "VOLZ" and f.vol_sd(n)[i] == 0:
                    return None, vals, _cause("volume sem variação", "no volume variation",
                                              f"volume sem variação nos {n} pregões anteriores (desvio-padrão zero)",
                                              f"no volume variation over the {n} previous sessions (zero σ)")
            return None, vals, None
        return _r(stat) >= p["x"], vals, None
    # gaps
    o = f.open[i]
    pc = f.prev_close_restated(i) if i >= 1 else None
    gap = o / pc - 1 if nums(o) and nums(pc) and pc > 0 else None
    vals = [_v("Abertura", "Open", o, "px"), _v("Fech. ant.", "prev close", pc, "px"), _v("Gap", "Gap", gap, "pct")]
    if gap is None:
        return None, vals, None
    g = _r(gap * 100)
    return (g >= p["pct"]) if code == "GAPUP" else (g <= -p["pct"]), vals, None


def _holds(f: Frame, c: dict, a: int) -> bool | None:
    """Whether an event's resulting state still holds on the as-of bar a (XA: still above; XB: still below; RSIUP:
    RSI still ≥ the level; RSIDN: still ≤). None for conditions without such a state or when a value is missing."""
    p, code = c["params"], c["code"]
    nums = techind.is_num
    if code in ("XA", "XB"):
        x, y = f.line(p["a"])[a], f.line(p["b"])[a]
        if not (nums(x) and nums(y)):
            return None
        return x > y if code == "XA" else x < y
    if code in ("RSIUP", "RSIDN"):
        r = f.rsi(p["n"])[a]
        if not nums(r):
            return None
        return _r(r) >= p["level"] if code == "RSIUP" else _r(r) <= p["level"]
    return None


def _missing(vals: list[dict]) -> list[tuple[str, str]]:
    """(pt, en) names of the inputs a value list lacks."""
    return [(v["pt"], v["en"]) for v in vals if v["v"] is None]


def evaluate_cond(f: Frame, c: dict, a: int) -> dict:
    """Condition c over its window ending at bar a (the as-of session) ->
    {id, matched, date, values, reason, missing, short_history, holds}.
    The most recent hit in the window wins (holds: does its state still hold on bar a; None when not applicable);
    with no hit, any undecidable session makes the result null."""
    k = c["params"].get("within", 1) if c["event"] else 1
    unknown: list[int] = []
    miss: list[tuple[str, str]] = []
    causes: list[dict] = []
    first_vals = None
    for i in range(a, a - k, -1):
        if i < 0:
            unknown.append(i)
            continue
        hit, vals, cause = _at(f, c, i)
        if first_vals is None:
            first_vals = vals
        if hit:
            return {"id": c["id"], "matched": True, "date": f.dates[i], "values": vals, "reason": None, "missing": [],
                    "short_history": False, "holds": _holds(f, c, a) if c["event"] else None}
        if hit is None:
            unknown.append(i)
            if cause is not None:
                if all(x["en"] != cause["en"] for x in causes):
                    causes.append(cause)
            else:
                miss += [m for m in _missing(vals) if m not in miss]
    if not unknown:
        return {"id": c["id"], "matched": False, "date": None, "values": first_vals or [], "reason": None, "missing": [],
                "short_history": False, "holds": None}
    have, req = a + 1, c["need"]
    if have < req:
        reason = {"pt": f"histórico insuficiente: {have} pregões, precisa de {req}",
                  "en": f"insufficient history: {have} sessions, needs {req}"}
    else:
        days = [f.dates[i] for i in unknown if i >= 0]
        when = f"{days[-1]}…{days[0]}" if len(days) > 1 else (days[0] if days else "—")
        parts_pt = [x["pt"] for x in causes]
        parts_en = [x["en"] for x in causes]
        if miss or not causes:
            parts_pt.insert(0, f"dados ausentes ({', '.join(m[0] for m in miss) or 'entrada'})")
            parts_en.insert(0, f"missing data ({', '.join(m[1] for m in miss) or 'input'})")
        reason = {"pt": f"{'; '.join(parts_pt)} em {when}", "en": f"{'; '.join(parts_en)} on {when}"}
    missing = [m[1] for m in miss] + [x["tag_en"] for x in causes]
    return {"id": c["id"], "matched": None, "date": None, "values": first_vals or [], "reason": reason,
            "missing": missing or ["history"], "short_history": have < req, "holds": None}


def combine(results: list[dict], logic: str) -> bool | None:
    """Kleene AND / OR over true / false / None."""
    ms = [r["matched"] for r in results]
    if logic == "or":
        return True if any(m is True for m in ms) else False if all(m is False for m in ms) else None
    return False if any(m is False for m in ms) else True if all(m is True for m in ms) else None


def screen_bars(bars, conds: list[dict], logic: str, asof: str | None = None) -> dict:
    """Evaluate the conditions on one security's bars (a list of bars ascending, any provider shape, or a Packed) as
    of a date. Pure. -> {matched, date, bar_date, close, sessions, partial, missing, gaps, reverted, conds} or {error}."""
    f = (bars if isinstance(bars, Packed) else Packed(bars)).frame(asof)
    if not len(f):
        return {"error": {"pt": f"sem preços até {asof}" if asof else "sem preços",
                          "en": f"no prices up to {asof}" if asof else "no prices"}}
    a = len(f) - 1
    res = [evaluate_cond(f, c, a) for c in conds]
    m = combine(res, logic)
    if m is True:
        hits = [r["date"] for r, c in zip(res, conds) if r["matched"] and c["event"]]
        when = max(hits) if hits else f.dates[a]
    else:
        when = None
    # bars without a valid close inside the look-back of some condition: not sessions (as on CHART), but named
    span_from = f.dates[max(0, a - max(c["need"] for c in conds) + 1)]
    gaps = [d for d in f.skipped if d >= span_from]
    miss = sorted({x for r in res if r["matched"] is None for x in r["missing"]})
    miss += [f"close {d}" for d in gaps[-GAP_LIST:]] + (["close …"] if len(gaps) > GAP_LIST else [])
    return {"matched": m, "date": when, "bar_date": f.dates[a], "close": f.close[a], "sessions": len(f),
            "partial": m is not None and (any(r["matched"] is None for r in res) or bool(gaps)), "missing": miss,
            "gaps": gaps, "reverted": any(r["holds"] is False for r in res), "conds": res}


# ------------------------------------------------------------------ data

def _today() -> date:
    return datetime.now(BRT).date()


def _prices(ticker: str) -> dict:
    """The security's whole stored history, exactly the payload CHART requests (/api/prices/<id>, no years trim): the
    EMA/RSI seed is then the first stored bar, independent of the conditions and of the as-of date."""
    from .app import h_prices  # lazy: app imports every module
    return h_prices({}, ticker)


def _slim(d: dict) -> dict:
    """What the screen keeps of an h_prices payload: the bars packed in columns (sources per bar kept: volume units
    differ between them), the provider errors and whether raw COTAHIST bars could not be split-restated."""
    warn = [str(x) for x in d.get("errors") or []]
    if d.get("stale_reason") and d["stale_reason"] not in warn:
        warn.append(str(d["stale_reason"]))
    return {"security": {k: (d.get("security") or {}).get(k) for k in ("ticker", "name")},
            "bars": Packed(d.get("bars") or []),
            "sources": list(d.get("sources") or []), "errors": warn,
            "cotahist_units": d.get("cotahist_units")}


def _memo_put(key: str, d: dict) -> None:
    """Keep d; drop expired entries, then the oldest ones while the memo holds more than MEMO_MAX_BARS bars."""
    with _memo_lock:
        now = time.time()
        _memo[key] = (now, d)
        for k in [k for k, (t, _) in _memo.items() if now - t >= MEMO_TTL]:
            _memo.pop(k, None)
        total = sum(len(v[1]["bars"]) for v in _memo.values())
        for k in sorted(_memo, key=lambda k: _memo[k][0]):
            if total <= MEMO_MAX_BARS:
                break
            if k != key:
                total -= len(_memo.pop(k)[1]["bars"])


def load(ticker: str, refresh: bool = False, prices_fn=None) -> dict:
    """The CHART bars of one security (memoised MEMO_TTL s per ticker; prices_fn(ticker) replaces h_prices, unmemoised)."""
    if prices_fn is not None:
        return _slim(prices_fn(ticker))
    if not refresh:
        with _memo_lock:
            hit = _memo.get(ticker)
        if hit and time.time() - hit[0] < MEMO_TTL:
            return hit[1]
    d = _slim(_prices(ticker))
    _memo_put(ticker, d)
    return d


def _provisional(ticker: str, last: dict) -> bool:
    """Today's bar before the session's final close (B3: monitorflags.final_close; other markets: any bar dated
    today, Brasília time)."""
    if "." not in ticker:
        from .monitorflags import final_close
        return not final_close(last)
    return str(last.get("date") or "")[:10] >= _today().isoformat()


def universe(tickers_raw: str | None, index: str | None) -> dict:
    """{kind, code, name, tickers, requested, truncated, portfolio_date, source}."""
    from .corrmap import parse_tickers
    tickers = parse_tickers(tickers_raw, limit=10_000) if tickers_raw else []
    if tickers:
        out = {"kind": "list", "code": "LIST", "name": None, "requested": len(tickers), "portfolio_date": None, "source": None}
    elif index:
        from . import members
        try:
            code = members.code(index)
        except Exception as e:
            raise SpecError(f"índice desconhecido: {index} / unknown index: {index}") from e
        m = members.members(code)
        tickers = [r["ticker"] for r in m["rows"] if r.get("ticker")]
        if not tickers:
            raise LookupError(f"sem membros para {code} / no members for {code}")
        out = {"kind": "index", "code": code, "name": m.get("name") or code, "requested": len(tickers),
               "portfolio_date": m.get("date"), "source": m.get("source"), "stale": bool(m.get("stale"))}
    else:
        raise SpecError("universo vazio: informe tickers= ou universe=IBOV / empty universe: give tickers= or universe=IBOV")
    out["truncated"] = len(tickers) > MAX_TICKERS
    out["tickers"] = tickers[:MAX_TICKERS]
    return out


def _session(rows: list[dict]) -> str | None:
    """Newest bar date shared by at least a fifth of the evaluated names (one early print cannot define it)."""
    counts = Counter(r["bar_date"] for r in rows if r.get("bar_date"))
    need_n = max(1, sum(counts.values()) // 5)
    return max((d for d, n in counts.items() if n >= need_n), default=None)


def _order(r: dict):
    """Matches first (newest event first), then undecided, then the rest; errors last; ticker within each."""
    rank = {True: 0, None: 1, False: 2}
    newest = -date.fromisoformat(r["date"]).toordinal() if r.get("date") else 0
    return (1 if r.get("error") else 0, rank.get(r.get("matched"), 3), newest, r["ticker"])


ASSUMPTIONS = [
    {"pt": "Preços do CHART (todo o histórico guardado) em ações de hoje: B3 ajustada por desdobramentos quando a brapi "
           "informa os eventos (COTAHIST sem eventos fica bruto e é sinalizado: um desdobramento aparece como gap, nova "
           "mínima ou cruzamento); EUA (Tiingo, fechamento como negociado) divididos aqui pelos desdobramentos "
           "posteriores e volume multiplicado por eles, então antes de um desdobramento os níveis diferem das velas "
           "como negociadas do CHART. Não ajustados por proventos (só o gap usa o fechamento anterior ajustado a "
           "proventos). Diários; brapi com ~15 min de atraso, COTAHIST no fim do dia — não é tempo real.",
     "en": "CHART prices (the whole stored history) in today's shares: B3 split-adjusted when brapi provides the share "
           "events (COTAHIST without them stays raw and is flagged: a split then looks like a gap, a new low or a "
           "cross); US (Tiingo, close as traded) divided here by the later splits and volume multiplied by them, so US "
           "levels differ from the as-traded candles on CHART before a split. Not dividend-adjusted (only the gap uses "
           "the dividend-restated previous close). Daily; brapi ~15 min delayed, COTAHIST end of day — not real time."},
    {"pt": "Mesmas fórmulas do gráfico (indicators.ts, paridade por vetores de referência): MM simples, MME com semente na "
           "MM dos n primeiros, IFR de Wilder, calculados desde o primeiro pregão guardado — não dependem das condições "
           "nem da data de referência. O CHART aquece seus estudos com 300 pregões antes da janela visível: MM, máximas, "
           "volume e gaps são idênticos; MME/IFR longos podem diferir um pouco do traçado no CHART perto de um cruzamento.",
     "en": "The chart's formulas (indicators.ts, golden-vector parity): simple MA, EMA seeded with the SMA of the first n, "
           "Wilder RSI, computed from the first stored session — independent of the conditions and of the as-of date. "
           "CHART warms its studies on 300 sessions before the visible window: MAs, highs, volume and gaps are identical; "
           "long EMAs/RSIs can differ slightly from the line on CHART close to a cross."},
    {"pt": "Data de referência: cada série é cortada nela antes do cálculo (sem olhar o futuro). O histórico é o de hoje, "
           "ajustado por desdobramentos posteriores: níveis antigos ficam reescalados, cruzamentos e razões não mudam.",
     "en": "As-of date: each series is cut there before computing (no look-ahead). History is today's, adjusted for later "
           "splits: old levels are rescaled, crosses and ratios are unchanged."},
    {"pt": "Sem dado suficiente o resultado é nulo (—) com o motivo, nunca 'não'. Barras sem fechamento não contam como "
           "pregão (como no CHART); dentro da janela, marcam o resultado como incompleto. Nova máxima/mínima: estritamente "
           "acima/abaixo dos N−1 pregões anteriores. Eventos 'em até K pregões': vale o mais recente, mesmo que tenha "
           "revertido depois (marcado 'revertido').",
     "en": "Without enough data the result is null (—) with the reason, never 'no'. Bars without a close are not sessions "
           "(as on CHART); inside the window they flag the result incomplete. New high/low: strictly beyond the previous "
           "N−1 sessions. Events 'within K sessions': the latest counts, even if it reversed later (flagged 'reverted')."},
    {"pt": "Volume: o próprio pregão fica fora da média, e a média/z só usa os N pregões anteriores da mesma fonte do "
           "pregão — COTAHIST traz volume financeiro (R$), brapi/Tiingo ações; janela com fontes misturadas = nulo.",
     "en": "Volume: the session itself is excluded from the average, and the average/z uses only the N previous sessions "
           "from the session's own source — COTAHIST holds the financial volume (R$), brapi/Tiingo shares; a window "
           "mixing them is null."},
    {"pt": "Membros de índice = carteira de hoje (viés de sobrevivência num pregão passado).",
     "en": "Index members = today's portfolio (survivorship bias on a past date)."},
]


def run(conds: list[dict], logic: str, tickers_raw: str | None = None, index: str | None = None,
        asof: str | None = None, refresh: bool = False, prices_fn=None) -> dict:
    uni = universe(tickers_raw, index)
    names = uni.pop("tickers")

    def one(t: str) -> dict:
        try:
            d = load(t, refresh, prices_fn)
        except Exception as e:  # one security failing never stops the others
            return {"ticker": t, "name": None, "error": {"pt": str(e)[:200], "en": str(e)[:200]}}
        sec = d["security"]
        r = screen_bars(d["bars"], conds, logic, asof)
        out = {"ticker": sec.get("ticker") or t, "name": sec.get("name"), "source": " + ".join(d["sources"]), **r}
        if d["errors"]:  # the provider failed but stored bars were served: shown, and the run is marked stale
            out["warnings"] = [str(x)[:160] for x in d["errors"][:3]]
        if "error" not in r:
            last = d["bars"].last
            out["provisional"] = bool(last) and str(last["date"])[:10] == r["bar_date"] and _provisional(t, last)
            out["raw_units"] = d.get("cotahist_units") == "raw"
            out["ingested_at"] = d["bars"].ingested_at
        return out

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=max(1, min(WORKERS, len(names)))) as pool:
        rows = list(pool.map(one, names))
    session = _session([r for r in rows if "error" not in r])
    for r in rows:
        if "error" not in r:
            r["stale"] = bool(session and r["bar_date"] < session)
    rows.sort(key=_order)
    ok = [r for r in rows if "error" not in r]
    counts = {"matched": sum(1 for r in ok if r["matched"] is True), "unknown": sum(1 for r in ok if r["matched"] is None),
              "no": sum(1 for r in ok if r["matched"] is False), "errors": len(rows) - len(ok), "total": len(rows)}
    notes = []
    if uni["truncated"]:
        notes.append({"pt": f"Universo cortado: {MAX_TICKERS} de {uni['requested']} ativos (os primeiros"
                            f"{' por peso' if uni['kind'] == 'index' else ' da lista'}).",
                      "en": f"Universe truncated: {MAX_TICKERS} of {uni['requested']} securities (the first"
                            f"{' by weight' if uni['kind'] == 'index' else ' of the list'})."})
    if asof and session and session < asof:
        notes.append({"pt": f"Último pregão até {asof}: {session}.", "en": f"Last session up to {asof}: {session}."})
    prov = sum(1 for r in ok if r.get("provisional"))
    if prov:
        notes.append({"pt": f"Pregão em andamento: {prov} ativo(s) com a barra de hoje parcial — o sinal pode mudar até o fechamento.",
                      "en": f"Session in progress: {prov} name(s) with today's partial bar — the signal can change by the close."})
    stale = sum(1 for r in ok if r.get("stale"))
    if stale:
        notes.append({"pt": f"{stale} ativo(s) sem barra no pregão {session}: avaliados na última barra (marcados).",
                      "en": f"{stale} name(s) without a bar on {session}: evaluated on their last bar (flagged)."})
    short = sum(1 for r in ok if r["matched"] is None and any(c["short_history"] for c in r["conds"]))
    if short:
        notes.append({"pt": f"{short} ativo(s) com histórico curto para alguma condição (sem token brapi o histórico "
                            "gratuito é de ~3 meses: MM200 e máximas de 52 semanas exigem token ou IMPORT do COTAHIST).",
                      "en": f"{short} name(s) with too short a history for some condition (without a brapi token free "
                            "history is ~3 months: the 200-day MA and 52-week highs need a token or a COTAHIST IMPORT)."})
    raw = sum(1 for r in ok if r.get("raw_units"))
    if raw:
        notes.append({"pt": f"{raw} ativo(s) com barras do COTAHIST sem ajuste de desdobramentos (a brapi não informou os "
                            "eventos): um desdobramento no período aparece como gap, nova mínima ou cruzamento.",
                      "en": f"{raw} name(s) with COTAHIST bars not restated for splits (brapi gave no share events): a "
                            "split in the period looks like a gap, a new low or a cross."})
    mixed = sum(1 for r in ok if any("mixed volume sources" in c["missing"] for c in r["conds"]))
    if mixed:
        notes.append({"pt": f"{mixed} ativo(s) com volumes de fontes diferentes na janela (COTAHIST em R$, brapi em "
                            "ações): condição de volume sem resposta até haver N pregões da mesma fonte.",
                      "en": f"{mixed} name(s) with volumes from different sources in the window (COTAHIST in R$, brapi "
                            "in shares): the volume condition is undecided until there are N sessions from one source."})
    gapped = sum(1 for r in ok if r.get("gaps"))
    if gapped:
        notes.append({"pt": f"{gapped} ativo(s) com pregões sem fechamento dentro da janela: ignorados (como no CHART) e "
                            "resultado marcado incompleto.",
                      "en": f"{gapped} name(s) with sessions without a close inside the window: skipped (as on CHART) "
                            "and the result flagged incomplete."})
    rev = sum(1 for r in ok if r["matched"] is True and r.get("reverted"))
    if rev:
        notes.append({"pt": f"{rev} ativo(s) com evento que já reverteu no pregão de referência (marcados 'revertido').",
                      "en": f"{rev} name(s) whose event has already reversed on the as-of session (flagged 'reverted')."})
    warned = sum(1 for r in ok if r.get("warnings"))
    if warned:
        notes.append({"pt": f"{warned} ativo(s) com falha ao atualizar no provedor: avaliados nos preços já guardados.",
                      "en": f"{warned} name(s) failed to refresh at the provider: evaluated on the prices already stored."})
    if uni.get("stale"):
        notes.append({"pt": "Carteira do índice servida do cache (B3 indisponível).", "en": "Index portfolio served from cache (B3 unreachable)."})
    sources = sorted({s for r in ok for s in (r.get("source") or "").split(" + ") if s})
    fetched = [r["ingested_at"] for r in ok if r.get("ingested_at")]
    return {
        "logic": logic, "asof_requested": asof, "session": session,
        "conditions": [{k: c[k] for k in ("id", "code", "kind", "event", "params", "need", "label")} for c in conds],
        "spec": spec_text(logic, conds),
        "universe": {**uni, "count": len(names)}, "counts": counts, "rows": rows,
        "partial": prov > 0, "notes": notes, "assumptions": ASSUMPTIONS,
        "source": ("B3 carteira do dia (membros) + " if uni["kind"] == "index" else "") + "preços do CHART: " + (" + ".join(sources) or "—"),
        "sources": sources, "computed_at": now_iso(), "elapsed_ms": round((time.time() - t0) * 1000),
        # the data's age: the oldest of the names' newest fetch (memo, provider caches and end-of-day files included)
        "ingested_at": min(fetched) if fetched else None,
        "stale": any(r.get("stale") or r.get("warnings") for r in ok),
    }


# ------------------------------------------------------------------ SALT hook

def evaluate_rule(rule: dict, today: str | None = None, prices_fn=None) -> tuple[bool, float | None, str, dict]:
    """SALT technical rule (kind "tech", conditions text in rule["words"], see clean_spec) -> (hit, value, Portuguese
    message, detail), the shape of salt.evaluate. It hits when the conditions hold on the latest bar, that bar is
    today's (Brasília) and — for event conditions — the event happened on it: a cross alerts on the session it
    happens, a state (ABOVE/BELOW) on every session it holds (SALT itself fires at most once a day).
    prices_fn(ticker) -> h_prices payload (SALT's own price path); default app.h_prices. Raises LookupError without
    prices and SpecError on a bad text."""
    ticker = str(rule.get("ticker") or "").upper()
    if not ticker:
        raise SpecError("regra técnica sem ticker / technical rule without a ticker")
    logic, conds = parse_spec(rule.get("words") or "")
    today = today or _today().isoformat()
    d = load(ticker, refresh=True, prices_fn=prices_fn)  # an alert reads fresh bars, never the screen's memo
    r = screen_bars(d["bars"], conds, logic, None)
    if "error" in r:
        raise LookupError(f"{r['error']['pt']} / {r['error']['en']}")
    hit = r["matched"] is True and r["bar_date"] == today and r["date"] == r["bar_date"]
    shown = (" E " if logic == "and" else " OU ").join(c["label"]["pt"] for c in conds)
    shown_en = (" AND " if logic == "and" else " OR ").join(c["label"]["en"] for c in conds)
    state, state_en = {True: ("sim", "yes"), False: ("não", "no"), None: ("indeterminado", "undecided")}[r["matched"]]
    msg = f"{ticker}: {shown} — {state} em {r['bar_date']}" + (f" (evento {r['date']})" if r["date"] else "")
    msg_en = f"{ticker}: {shown_en} — {state_en} on {r['bar_date']}" + (f" (event {r['date']})" if r["date"] else "")
    detail = {"message_en": msg_en, "spec": spec_text(logic, conds), "matched": r["matched"], "date": r["date"], "bar_date": r["bar_date"],
              "close": r["close"], "partial": r["partial"], "missing": r["missing"],
              "conds": [{"id": c["id"], "matched": c["matched"], "date": c["date"],
                         "values": {v["en"]: v["v"] for v in c["values"]}, "reason": c["reason"]} for c in r["conds"]],
              "source": " + ".join(d["sources"])}
    return hit, r["close"], msg, detail


# ------------------------------------------------------------------ routes

def _asof(raw) -> str | None:
    s = str(raw or "").strip()
    if not s:
        return None
    try:
        d = date.fromisoformat(s[:10])
    except ValueError:
        raise SpecError(f"asof deve ser AAAA-MM-DD: {s} / asof must be YYYY-MM-DD: {s}") from None
    if d < date(1990, 1, 1):
        raise SpecError("asof antes de 1990 / asof before 1990")
    return None if d >= _today() else d.isoformat()


def h_tscr(q):
    """TSCR: technical-condition screen.

    q: conds= condition tokens or preset names, comma separated (MA200,VOLX / XA:CLOSE:SMA200:5,VOL:20:2:1);
    logic= and (default) | or; tickers= comma list (a W list; wins over universe) or universe= B3 index code (IBOV, IBRA,
    SMLL…); asof= YYYY-MM-DD (screen as of that date with only data up to it); refresh=1 skips the 10-minute memo."""
    conds = parse_conds(q.get("conds") or "")
    logic = parse_logic(q.get("logic"))
    return run(conds, logic, tickers_raw=q.get("tickers"), index=(q.get("universe") or "").strip() or None,
               asof=_asof(q.get("asof")), refresh=q.get("refresh") == "1")


def h_conditions(q):
    """The condition catalogue (codes, parameters with defaults and bounds, labels) and the presets, for the UI."""
    presets = []
    for key, p in PRESETS.items():
        c = parse_cond(p["token"])
        presets.append({"key": key, "token": c["id"], "pt": p["pt"], "en": p["en"], "label": c["label"]})
    return {"conditions": CATALOGUE, "presets": presets, "headline": ["MA200", "BRK52", "RSI", "VOLX"],
            "max_conditions": MAX_CONDS, "max_tickers": MAX_TICKERS, "assumptions": ASSUMPTIONS}


ROUTES_GET = [
    (r"^/api/tscr$", h_tscr),
    (r"^/api/tscr/conditions$", h_conditions),
]
