"""RMS views (RMS-3, docs/rms.md): the idea pipeline (RMSI, image 1), the buyside tearsheet (RMST, image 4), the idea
lifecycle chart, the portfolio-weight chart and missed opportunities — all read from the RMS field history (rms.py)
plus the terminal's own data. Reads, except the quant scores: each new assembly of a universe is stored as a snapshot
(usquant.rms_quant_snap, for the 1-month change) and a US universe is assembled from Yahoo by usquant.py (background,
cached); B3 scores are only read from PLUTO's cache.

Pipeline. Every ticker whose UD_BUYSIDE_EQ_IDEA_STAGE has a current value, grouped by stage in rms.STAGES order
(empty stages listed with count 0). The clock of a stage starts at the as_of of the first row of the latest run of
equal values (rms.since_current), so setting the same stage again never restarts it; the same for the recommendation.
  days_in_stage    = calendar days from stage_since to today (BRT)
  px_at_stage      = rms.close_on(bars, stage_since)   (last close on/before, else the first one after)
  px_chg_in_stage  = last / px_at_stage − 1            (price only, no proceeds)
  px_chg_since_rec = last / close_on(rec_since) − 1
  exp_return       = base_pt / last − 1   (bull_return, bear_return alike)
  risk_reward      = (base_pt − last) / (last − bear_pt), None when a level is missing or last = bear_pt
  flag             = "S" held in the LEDGER, else "d" when the last close is older than the market's last session
                     (B3 calendar for B3 tickers, weekdays otherwise), else ""
  weight           = the position's share of the LEDGER market value (ledger.positions: BRL at PTAX), in %
Prices: the price path TESE / SALT read (thesis.price_path through thesis.prices_for: 4 tickers in parallel, cached
60 s); a ticker without prices is still listed, with `error`.

Tearsheet. Sections computed softly (one failing fills errors[section] and leaves it null); the price path, the company
data and the analyst consensus are read in parallel. Company: security / company tables (CVM cadastro), brapi's asset
list as cached by COMP (no download), SEC company list + profile and Finnhub (with a key) for .US tickers; mcap_usd at
the latest PTAX stored locally. Consensus: analyst.snapshot (Yahoo, ANR). Quant scores: see QUANT_NOTE. Peers:
?peers=, else UD_BUYSIDE_EQ_PEER_GROUP, else comps.select_peers over the cached brapi list (B3 only).

Lifecycle. Price and index closes from `from` (default one year), step lines of the base / bull / bear targets from
the field history (each value carried forward from its as_of, null before the first and after a clear), markers for
notes, stage changes, recommendation changes and target changes. Index: Ibovespa for B3 tickers, S&P 500 otherwise
(?index= overrides), first spelling the price path answers in INDEX_CANDIDATES.

Portfolio weight. The LEDGER replayed day by day (business days, trades before a SPLIT restated to current units as
PERF does), each position at that day's close carried forward (its last trade price before any close), in BRL at the
PTAX of the day for other currencies; weight = position ÷ all positions (cash excluded). One series for all accounts
and one per account when there are several. A target allocation (ALOC, docs/target-allocation.md) is not built yet.

Missed opportunities. Ideas whose stage moved to PASSED or EXITED within the window, and ideas sitting in IDEA / WIP for
more than STALE_DAYS without ever reaching ACTIVE or beyond: price move since then, the best close since then, and
the recommendation and base target in effect on that date (latest non-null value with as_of ≤ that date).

Everything here is personal data (ai_exposure: PERSONAL).
"""

import json
import math
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import rms, store

B3_RE = re.compile(r"^[A-Z]{4}\d{1,2}[A-Z]?$")
STALE_DAYS = 90            # missed: an IDEA / WIP older than this that never reached ACTIVE+
NOTES_CAP = 10             # tearsheet notes
MARKERS_NOTES_CAP = 500    # lifecycle note markers
MISSED_DAYS = (1, 3650)
DEFAULT_UNIVERSE = "IBOV"  # qrank's default preset
GROUP_MIN = 3              # names with cached metrics needed to score a peer group
ACTIVE_PLUS = {"ACTIVE", "APPROVED", "INVESTED", "EXITED"}
EARLY = {"IDEA", "WIP"}
INDEX_CANDIDATES = {
    "BR": [("^BVSP", "Ibovespa"), ("IDX_BVSP.YF", "Ibovespa"), ("BOVA11", "Ibovespa (ETF BOVA11)")],
    "US": [("^GSPC", "S&P 500"), ("IDX_GSPC.YF", "S&P 500"), ("SPY.US", "S&P 500 (ETF SPY)")],
}
UNIVERSE_ALIASES = {"IBOVESPA": "IBOV", "IBRX50": "IBXL", "IBRX-50": "IBXL", "IBRX100": "IBXX", "IBRX-100": "IBXX",
                    "SMALL": "SMLL", "SMALLCAP": "SMLL"}
QUANT_KEYS = [  # key, qrank pillar (None = composite), pt, en
    ("triage", None, "Triagem", "Triage"),
    ("value", "value", "Valor", "Value"),
    ("quality", "quality", "Qualidade", "Quality"),
    ("momentum", "momentum", "Momento", "Momentum"),
    ("revision", "revisions", "Revisões", "Revision"),
]
QUANT_NOTE = (
    "Método do PLUTO (qrank.py): cada métrica winsorizada em 5/95% e padronizada (z-score) dentro do setor quando ele "
    "tem ao menos 5 valores, senão no universo; sinal invertido onde menor é melhor; pilar = média dos z-scores "
    "disponíveis (ao menos metade das métricas aplicáveis); Triagem = média dos cinco pilares (qualidade, valor, "
    "momento, revisões, baixo risco) com pesos iguais. B3: lido do cache da última montagem do PLUTO (CVM DFP, brapi, "
    "consenso do Yahoo; nada é baixado aqui), setor B3 num índice, o próprio grupo num grupo de pares. EUA (usquant.py): "
    "Yahoo (quoteSummary, preços ajustados, fundamentals-timeseries) por nome, no grupo de pares ou no setor GICS do "
    "S&P 500 (Wikipédia), montado em segundo plano e guardado 12 h. Variação 1M = nota de hoje − nota guardada há "
    "28–45 dias (cada montagem nova é registrada); nos EUA, sem esse registro, "
    "o universo é recalculado como estava há 21 pregões: momento, volatilidade, beta e DY exatos pelos preços; "
    "múltiplos ao preço da data com os fundamentos de hoje e revisões pelos LPAs de 30/60/90 dias atrás (aproximações); "
    "qualidade sem variação. / PLUTO's method (qrank.py): each metric winsorised at 5/95% and standardised (z-score) "
    "within the sector when it has at least 5 values, else within the universe; sign flipped where lower is better; "
    "pillar = mean of the available z-scores (at least half of the applicable metrics); Triage = equal-weight mean of "
    "the five pillars (quality, value, momentum, revisions, low risk). B3: read from the cache of PLUTO's latest "
    "assembly (CVM DFP, brapi, Yahoo consensus; nothing is downloaded here), B3 sector in an index, the group itself "
    "for a peer group. US (usquant.py): Yahoo (quoteSummary, adjusted prices, fundamentals-timeseries) per name, within "
    "the peer group or the ticker's GICS sector of the S&P 500 (Wikipedia), assembled in the background and kept 12 h. "
    "1M change = today's score − the score stored 28–45 days earlier (every "
    "new assembly is recorded); for US names without such a record the universe is re-scored as of 21 sessions ago: "
    "momentum, volatility, beta and DY exact from prices; ratios at that day's price with today's fundamentals and "
    "revisions from the 30/60/90-days-ago EPS (approximations); quality not reported.")
WEIGHTS_NOTE = (
    "LEDGER refeito dia a dia (dias úteis B3; operações antes de um SPLIT em unidades atuais, como no PERF): posição × "
    "fechamento do dia (último fechamento anterior; antes de qualquer um, o preço da última operação), em BRL pela "
    "PTAX do dia; peso = posição ÷ soma das posições (caixa fora). Alvo das carteiras-modelo (ALOC): peso no modelo "
    "inteiro (alvo do grupo × peso no grupo), em degraus pelo histórico de alvos. / LEDGER replayed day by day (B3 "
    "business days; trades before a SPLIT in current units, as PERF): position × the day's close (carried forward; "
    "before any close, the last trade price), in BRL at the day's PTAX; weight = position ÷ sum of positions (cash "
    "excluded). Model portfolio targets (ALOC): weight in the whole model (sleeve target × weight in the sleeve), "
    "stepped from the target history.")
MISSED_NOTE = (
    f"Ideias descartadas (PASSED) ou encerradas (EXITED) dentro da janela e ideias em IDEA/WIP há mais de {STALE_DAYS} "
    "dias sem nunca chegar a ACTIVE ou além. move = último ÷ preço na data − 1; max_move = maior fechamento desde a data "
    "÷ preço na data − 1; recomendação e alvo base = últimos valores não nulos com data ≤ a data; hit_target = algum "
    f"fechamento ≥ alvo base. Só preço. / Ideas passed (PASSED) or exited (EXITED) within the window and ideas in "
    f"IDEA/WIP for more than {STALE_DAYS} days that never reached ACTIVE or beyond. move = last ÷ price on the date − 1; "
    "max_move = highest close since ÷ price on the date − 1; rec and base target = latest non-null values dated on or "
    "before the date; hit_target = some close ≥ base target. Price only.")


# ---------------------------------------------------------------- small helpers

def _f(x) -> float | None:
    """A finite number, else None (missing stays missing)."""
    if x is None or isinstance(x, bool):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _chg(last, base) -> float | None:
    a, b = _f(last), _f(base)
    return a / b - 1 if a is not None and b is not None and b > 0 else None


def risk_reward(base, last, bear) -> float | None:
    """(base − last) / (last − bear); None when a level is missing or last = bear."""
    b, p, r = _f(base), _f(last), _f(bear)
    if b is None or p is None or r is None or p == r:
        return None
    return (b - p) / (p - r)


def _days(a: str | None, b: str | None) -> int | None:
    if not a or not b:
        return None
    return (date.fromisoformat(str(b)[:10]) - date.fromisoformat(str(a)[:10])).days


def _ticker(t) -> str:
    s = str(t or "").strip().upper()
    if not rms.TICKER_RE.match(s):
        raise ValueError(f"ticker inválido / invalid ticker: {t!r}")
    return s


def _list(s, upper: bool = True) -> list[str]:
    out = []
    for x in re.split(r"[\s,;]+", str(s or "")):
        x = x.strip()
        if x:
            x = x.upper() if upper else x
            if x not in out:
                out.append(x)
    return out


def _day_param(s, name: str) -> str | None:
    if s in (None, ""):
        return None
    try:
        return date.fromisoformat(str(s).strip()[:10]).isoformat()
    except ValueError:
        raise ValueError(f"{name}: data AAAA-MM-DD / date YYYY-MM-DD") from None


def is_b3(t: str) -> bool:
    t = t.upper()
    return bool(B3_RE.match(t) or (t.endswith(".SA") and B3_RE.match(t[:-3])))


def us_ticker(t: str) -> str | None:
    """NVDA.US for "NVDA.US" or a plain non-B3 code like "NVDA" (the RMS user types US codes bare); None for B3,
    indices (^…) and other suffixed codes."""
    t = str(t or "").upper()
    if t.endswith(".US"):
        return t
    if is_b3(t) or t.startswith("^") or "." in t or not re.fullmatch(r"[A-Z][A-Z0-9\-]{0,9}", t):
        return None
    return t + ".US"


def _base(t: str) -> str:
    """Ticker without the .SA / .US market suffix (to match ledger and RMS spellings)."""
    t = str(t or "").upper()
    return t[:-3] if t.endswith((".SA", ".US")) else t


def last_session(ticker: str, today_s: str) -> str:
    """The latest trading day on or before today: B3 calendar for B3 tickers, weekdays for the rest."""
    from .calendar_br import is_business_day
    d = date.fromisoformat(today_s)
    b3 = is_b3(ticker)
    for _ in range(15):
        if (is_business_day(d) if b3 else d.weekday() < 5):
            break
        d -= timedelta(days=1)
    return d.isoformat()


CLOSE_UTC = (21, 30)  # after this time (UTC) today's session counts as closed: B3 and NYSE both end by then


def closed_session(ticker: str, today_s: str, now=None) -> str:
    """The latest session whose close should already be in the bars: today's after CLOSE_UTC, else the trading day
    before today (a quote read in the morning is not delayed because today has not traded yet)."""
    from datetime import datetime, timezone
    now = now or datetime.now(timezone.utc)
    d = last_session(ticker, today_s)
    if d == today_s and (now.hour, now.minute) < CLOSE_UTC:
        d = last_session(ticker, (date.fromisoformat(today_s) - timedelta(days=1)).isoformat())
    return d


_NAMES: dict[str, str] = {}
_COUNTRY_ISO = {"United States": "US", "Taiwan": "TW", "Netherlands": "NL", "United Kingdom": "GB", "Canada": "CA",
                "Ireland": "IE", "Switzerland": "CH", "China": "CN", "Japan": "JP", "Israel": "IL", "Brazil": "BR",
                "Germany": "DE", "France": "FR", "Bermuda": "BM", "Cayman Islands": "KY", "Singapore": "SG",
                "Hong Kong": "HK", "Korea": "KR", "South Korea": "KR", "India": "IN", "Australia": "AU", "Mexico": "MX",
                "Luxembourg": "LU", "Denmark": "DK", "Sweden": "SE", "Spain": "ES", "Italy": "IT", "Belgium": "BE",
                "Norway": "NO", "Argentina": "AR", "Chile": "CL", "Uruguay": "UY", "Jersey": "JE"}  # Yahoo country names


def _quote_names(tickers) -> dict[str, str | None]:
    """Names the local caches lack: US tickers from Yahoo's chart meta (usprofile.names, kept 24 h), the others from
    brapi's quote (the price path has just refreshed it: cached there); soft."""
    from .sources import brapi
    tickers = list(tickers)[:60]
    out: dict[str, str | None] = {t: _NAMES[t] for t in tickers if t in _NAMES}
    us = {t: us_ticker(t) for t in tickers if t not in out and us_ticker(t)}
    if us:
        try:
            from . import usprofile
            got = usprofile.names(list(dict.fromkeys(us.values())))
        except Exception:  # noqa: BLE001 — a name is cosmetic: never fails the pipeline
            got = {}
        for t, tu in us.items():
            n = got.get(tu)
            out[t] = n if n and n.upper() != _base(t) else None
            if out[t]:
                _NAMES[t] = out[t]

    def one(t):
        try:
            q = brapi.quote(_base(t)) or {}
            n = q.get("name") or q.get("longName") or q.get("shortName")
        except Exception:  # noqa: BLE001 — a name is cosmetic: never fails the pipeline
            n = None
        if n:
            _NAMES[t] = n
        return t, n
    rest = [t for t in tickers if t not in out]
    if rest:
        with ThreadPoolExecutor(max_workers=4) as pool:
            out.update(pool.map(one, rest))
    return out


def _soft(errors: dict, name: str, fn, *args):
    try:
        return fn(*args)
    except Exception as e:  # noqa: BLE001 — one section failing never fails the call
        errors[name] = f"{e}"[:240] or type(e).__name__
        return None


def _prices(tickers, prices_fn=None) -> dict[str, dict]:
    """{ticker: price_path | {"error"}} — thesis.prices_for (4 at a time; one failing never stops the others)."""
    from .thesis import prices_for
    return prices_for(tickers, prices_fn)


def _value_at(hist: list[dict], day: str):
    """Latest non-null value of a field history dated on or before `day` (the value in effect then)."""
    v = None
    for r in hist:
        if r["as_of"] > day:
            break
        if r["value"] is not None:
            v = r["value"]
    return v


# ---------------------------------------------------------------- local reference data (no network)

def _brapi_list() -> dict[str, dict]:
    """brapi's B3 asset list as COMP cached it (brapi_pro_list), by ticker; {} when it was never read. No download."""
    try:
        row = store.one("SELECT payload_json FROM brapi_pro_list WHERE k='stocks'")
    except Exception:  # noqa: BLE001 — the table exists only after COMP / MOST ran once
        return {}
    if not row:
        return {}
    try:
        return {str(s.get("stock") or "").upper(): s for s in json.loads(row["payload_json"]) if s.get("stock")}
    except (TypeError, ValueError):
        return {}


def names(tickers) -> dict[str, dict]:
    """{ticker: {name, currency}} from the local caches only: security (CVM cadastro), us_security (SEC list),
    brapi's cached asset list."""
    ts = list(dict.fromkeys(tickers))
    out = {t: {"name": None, "currency": "BRL" if is_b3(t) else ("USD" if t.endswith(".US") else None)} for t in ts}
    if not ts:
        return out
    marks = ",".join("?" * len(ts))
    try:
        for r in store.rows(f"SELECT ticker, name, currency FROM security WHERE ticker IN ({marks})", ts):
            o = out.get(r["ticker"])
            if o is not None:
                o["name"] = o["name"] or r["name"]
                o["currency"] = o["currency"] or r["currency"]
    except Exception:  # noqa: BLE001
        pass
    us = [t for t in ts if t.endswith(".US")]
    if us:
        try:
            for r in store.rows(f"SELECT ticker, name FROM us_security WHERE ticker IN ({','.join('?' * len(us))})",
                                [t[:-3] for t in us]):
                o = out.get(r["ticker"] + ".US")
                if o is not None and not o["name"]:
                    o["name"] = r["name"]
        except Exception:  # noqa: BLE001 — the SEC list was never loaded
            pass
    if any(o["name"] is None for o in out.values()):
        bl = _brapi_list()
        for t, o in out.items():
            if o["name"] is None and (s := bl.get(_base(t))):
                o["name"] = s.get("name")
    return out


def holdings() -> tuple[dict[str, dict], str | None]:
    """({base ticker: {qty, mv_brl, weight}}, reason) of the open LEDGER positions (ledger.positions); weight in % of
    the BRL market value, None when it cannot be valued."""
    from . import ledger
    pos = ledger.positions()
    mv = _f(pos.get("market_value"))
    out: dict[str, dict] = {}
    for p in pos.get("positions") or []:
        q = _f(p.get("qty")) or 0.0
        if abs(q) < 1e-9:
            continue
        h = out.setdefault(_base(p["ticker"]), {"qty": 0.0, "mv_brl": 0.0, "valued": True})
        h["qty"] += q
        if _f(p.get("mv_brl")) is None:
            h["valued"] = False
        else:
            h["mv_brl"] += p["mv_brl"]
    for h in out.values():
        h["weight"] = h["mv_brl"] / mv * 100 if mv and mv > 0 and h["valued"] else None
    return out, pos.get("market_value_reason")


def _note_counts() -> dict[str, int]:
    rms.db()
    return {r["ticker"]: r["n"] for r in store.rows(
        "SELECT t.ticker, COUNT(*) AS n FROM rms_doc d JOIN rms_doc_ticker t ON t.doc_id=d.id "
        "WHERE d.status!='archived' GROUP BY t.ticker")}


# ---------------------------------------------------------------- pipeline

def _row(t: str, pp: dict, nm: dict, held: dict, n_notes: int, today_s: str) -> dict:
    cur = rms.field_current(t)

    def val(f):
        return (cur.get(f) or {}).get("value")
    st = rms.since_current(t, rms.F_STAGE)
    rc = rms.since_current(t, rms.F_REC)
    bars = pp.get("bars") or []
    last, last_date = _f(pp.get("last")), pp.get("date")
    px_stage = rms.close_on(bars, st["since"]) if st and bars else None
    px_rec = rms.close_on(bars, rc["since"]) if rc and bars else None
    base, bull, bear = _f(val(rms.F_TARGET)), _f(val(rms.F_BULL)), _f(val(rms.F_BEAR))
    h = held.get(_base(t))
    if h:
        flag = "S"
    elif last_date and last_date < closed_session(t, today_s):
        flag = "d"
    else:
        flag = ""
    notes = rms.docs_for(t, 1) if n_notes else []
    ln = notes[0] if notes else None
    row = {
        "ticker": t, "name": nm.get("name"), "flag": flag, "currency": nm.get("currency"),
        "last": last, "last_date": last_date,
        "stage": st["value"] if st else None, "stage_since": st["since"] if st else None,
        "days_in_stage": max(0, _days(st["since"], today_s)) if st else None,
        "px_at_stage": px_stage[1] if px_stage else None, "px_chg_in_stage": _chg(last, px_stage[1] if px_stage else None),
        "rec": rc["value"] if rc else None, "rec_since": rc["since"] if rc else None,
        "px_at_rec": px_rec[1] if px_rec else None, "px_chg_since_rec": _chg(last, px_rec[1] if px_rec else None),
        "base_pt": base, "bull_pt": bull, "bear_pt": bear,
        "exp_return": _chg(base, last), "bull_return": _chg(bull, last), "bear_return": _chg(bear, last),
        "risk_reward": risk_reward(base, last, bear),
        "theme": val(rms.F_THEME), "analyst": val(rms.F_ANALYST), "conviction": val(rms.F_CONVICTION),
        "weight": h.get("weight") if h else None,
        "last_note": {"id": ln["id"], "title": ln["title"], "doc_date": ln["doc_date"]} if ln else None,
        "n_notes": n_notes,
    }
    if pp.get("error"):
        row["error"] = pp["error"]
    return row


def pipeline_rows(tickers=None, prices_fn=None) -> list[dict]:
    """One Row (docs/rms.md) per ticker — default every ticker with a current idea stage; prices in parallel; a ticker
    without prices still lists, with `error`. Rows keep the order of `tickers` (default: alphabetical)."""
    ts = [_ticker(t) for t in tickers] if tickers is not None else rms.tickers_with(rms.F_STAGE)
    ts = list(dict.fromkeys(ts))
    if not ts:
        return []
    today_s = rms.today()
    px = _prices(ts, prices_fn)
    nm = names(ts)
    if prices_fn is None:  # live path only: tests never reach the network for a name
        missing = [t for t in ts if not (nm.get(t) or {}).get("name") and "error" not in (px.get(t) or {})]
        for t, n in (_quote_names(missing) if missing else {}).items():
            if n:
                nm.setdefault(t, {})["name"] = n
    try:
        held, _why = holdings()
    except Exception:  # noqa: BLE001 — no ledger: no S flag, no weight
        held = {}
    counts = _note_counts()
    return [_row(t, px.get(t) or {"error": "sem preços / no prices"}, nm.get(t) or {}, held, counts.get(t, 0), today_s)
            for t in ts]


def _stage_filter(s) -> list[str] | None:
    vals = _list(s)
    if not vals:
        return None
    by_order = {str(x["order"]): x["value"] for x in rms.STAGES}
    out = []
    for v in vals:
        v = by_order.get(v, v)
        if v not in rms.STAGE_ORDER:
            raise ValueError(f"stages: {', '.join(rms.STAGE_ORDER)}")
        out.append(v)
    return out


def pipeline(stages=None, tickers=None, analyst=None, theme=None, prices_fn=None) -> dict:
    want = _stage_filter(stages) if isinstance(stages, str) or stages is None else [str(x).upper() for x in stages]
    allt = rms.tickers_with(rms.F_STAGE)
    if tickers:
        only = {_base(t) for t in (_list(tickers) if isinstance(tickers, str) else [str(x).upper() for x in tickers])}
        allt = [t for t in allt if t in only or _base(t) in only]
    rows = pipeline_rows(allt, prices_fn) if allt else []

    def match(v, wanted):
        ws = {x.strip().lower() for x in str(wanted).split(",") if x.strip()}
        return not ws or (v is not None and str(v).strip().lower() in ws)
    rows = [r for r in rows if match(r["analyst"], analyst or "") and match(r["theme"], theme or "")]
    groups = []
    for s in rms.STAGES:
        if want and s["value"] not in want:
            continue
        rs = sorted((r for r in rows if r["stage"] == s["value"]),
                    key=lambda r: (r["days_in_stage"] if r["days_in_stage"] is not None else 10 ** 9, r["ticker"]))
        groups.append({"value": s["value"], "order": s["order"], "label": f"{s['order']}. {s['value']}",
                       "label_pt": s["label_pt"], "label_en": s["label_en"], "color": s["color"],
                       "count": len(rs), "rows": rs})
    listed = [r for g in groups for r in g["rows"]]
    return {"field": rms.F_STAGE, "asof": rms.today(), "stages": groups,
            "totals": {"ideas": len(listed), "invested": sum(1 for r in listed if r["stage"] == "INVESTED")},
            "errors": {r["ticker"]: r["error"] for r in listed if r.get("error")}}


def h_pipeline(q):
    """RMSI idea pipeline: every ticker with a current UD_BUYSIDE_EQ_IDEA_STAGE grouped by stage (IDEA … PASSED), with
    days in stage, price change in stage and since the recommendation, base / bull / bear targets, expected return,
    risk/reward, theme, analyst, ledger weight and the latest note.

    stages: comma list of stage values or orders (default all; empty stages listed with count 0); tickers: comma
    list; analyst: analyst name(s); theme: investment theme(s)."""
    return pipeline(q.get("stages"), q.get("tickers"), q.get("analyst"), q.get("theme"))


# ---------------------------------------------------------------- tearsheet: company, consensus, quant, peers

def _ptax_usd() -> tuple[float, str] | None:
    """Latest USD PTAX stored locally (fx.series' macro_obs rows); None when never read. No download."""
    try:
        r = store.one("SELECT date, value FROM macro_obs WHERE series='PTAX:USD' AND value > 0 ORDER BY date DESC LIMIT 1")
    except Exception:  # noqa: BLE001
        return None
    return (float(r["value"]), r["date"]) if r else None


def company_info(t: str) -> dict:
    """Name, country, currency, market cap, sector, industry from the cached reference data (B3: CVM cadastro +
    brapi's cached list; .US: Yahoo profile + Wikipedia GICS (usprofile, keyless), SEC list and SIC, Finnhub profile
    with a key)."""
    from . import config
    out = {"name": None, "country": None, "currency": None, "mcap": None, "mcap_usd": None, "sector": None,
           "industry": None, "sub_industry": None}
    src = []
    nm = names([t]).get(t) or {}
    out["name"], out["currency"] = nm.get("name"), nm.get("currency")
    tu = us_ticker(t)
    if not tu:
        b = _base(t)
        sec = None
        try:
            sec = store.one("SELECT * FROM security WHERE ticker=?", (b,))
        except Exception:  # noqa: BLE001
            pass
        if sec:
            src.append("cadastro CVM")
            out["country"] = "BR"
            out["currency"] = out["currency"] or sec.get("currency")
            if sec.get("cd_cvm"):
                try:
                    co = store.one("SELECT sector, name, trade_name FROM company WHERE cd_cvm=?", (sec["cd_cvm"],))
                except Exception:  # noqa: BLE001
                    co = None
                if co:
                    out["industry"] = co.get("sector")
                    out["name"] = out["name"] or co.get("name")
        s = _brapi_list().get(b)
        if s:
            src.append("brapi (lista de ativos, cache)")
            out["country"] = "BR"
            out["name"] = out["name"] or s.get("name")
            out["sector"] = s.get("sector")
            out["sub_industry"] = s.get("subsector")
            out["mcap"] = _f(s.get("market_cap"))
            out["currency"] = out["currency"] or "BRL"
        if out["mcap"] is not None:
            fx = _ptax_usd()
            if fx:
                out["mcap_usd"] = out["mcap"] / fx[0]
                src.append(f"PTAX USD {fx[1]}")
    else:
        from .sources import edgar
        from . import usprofile
        t = tu
        out["country"], out["currency"] = "US", "USD"
        try:
            p = usprofile.profile(tu)
        except ValueError:
            p = {}
        if p:
            out["name"] = out["name"] or p.get("name")
            out["currency"] = p.get("currency") or out["currency"]
            out["country"] = _COUNTRY_ISO.get(p.get("country") or "", p.get("country")) or out["country"]
            out["sector"] = p.get("gics_sector") or p.get("sector")
            out["industry"] = p.get("industry")
            out["sub_industry"] = p.get("gics_sub_industry")
            if _f(p.get("market_cap")) is not None:
                out["mcap"] = float(p["market_cap"])
                out["mcap_usd"] = out["mcap"] if out["currency"] == "USD" else None
            src.extend(dict.fromkeys((p.get("sources") or {}).values()))
        try:
            row = edgar.lookup(t[:-3])
        except Exception:  # noqa: BLE001 — the SEC list needs the user agent and the network; the rest stands
            row = None
        if row:
            src.append("SEC company_tickers")
            out["name"] = out["name"] or row.get("name")
            if not out["industry"]:
                try:
                    sic = edgar.profile(row["cik"])
                    out["industry"] = sic.get("sector")  # SEC SIC description (e.g. Semiconductors & Related Devices)
                    src.append("SEC EDGAR (SIC)")
                except Exception:  # noqa: BLE001 — needs the SEC user agent; Yahoo's industry covers it
                    pass
        if config.FINNHUB_API_KEY:
            from .sources import finnhub
            prof = finnhub.profile(t[:-3]) or {}
            if prof:
                src.append("Finnhub")
                out["name"] = out["name"] or prof.get("name")
                out["sector"] = out["sector"] or prof.get("finnhubIndustry")
                out["country"] = prof.get("country") or out["country"]
                if out["mcap"] is None and _f(prof.get("marketCapitalization")) is not None:
                    out["mcap"] = out["mcap_usd"] = prof["marketCapitalization"] * 1e6
    if not out["name"]:  # no reference data cached (SEC list, CVM cadastro): the quote's name, as the pipeline does
        n = _quote_names([t]).get(t)
        if n and n.upper() != _base(t):
            out["name"] = n
            src.append("Yahoo Finance (gráfico)" if tu else "brapi (cotação)")
    out["source"] = " + ".join(src) or None
    return out


def consensus(t: str) -> dict:
    """{price, n, rec, source, asof}: the analyst consensus target of ANR (analyst.snapshot, Yahoo, cached)."""
    from . import analyst
    s = analyst.snapshot(us_ticker(t) or t)
    return {"price": _f((s.get("target") or {}).get("mean")), "n": (s.get("rec") or {}).get("n"),
            "rec": (s.get("rec") or {}).get("key"), "source": s.get("source"), "asof": s.get("ingested_at")}


def peers_for(t: str, peers=None, cur: dict | None = None) -> dict:
    """{tickers, source}: ?peers=, else the UD peer group, else COMP's same-sector selection over the cached list."""
    if peers:
        return {"tickers": [p for p in (_list(peers) if isinstance(peers, str) else peers) if p != t], "source": "query"}
    cur = rms.field_current(t, [rms.F_PEERS]) if cur is None else cur
    v = (cur.get(rms.F_PEERS) or {}).get("value")
    if v:
        return {"tickers": [p for p in v if p != t], "source": rms.F_PEERS}
    if is_b3(t):
        stocks = list(_brapi_list().values())
        if not stocks:
            return {"tickers": [], "source": None,
                    "note": "lista brapi nunca lida (COMP a preenche) / brapi list never read (COMP fills it)"}
        from .comps import select_peers
        try:
            ps, _info = select_peers(_base(t), stocks)
        except LookupError as e:
            return {"tickers": [], "source": None, "note": f"{e}"[:240]}
        return {"tickers": ps, "source": "comps.select_peers (brapi, mesmo setor / same sector, cache)"}
    return {"tickers": [], "source": None}


def _qrank_cache(code: str) -> dict | None:
    """The cached qrank assembly of a preset ({epoch, ingested_at, data}) or None — read only, never assembled here."""
    from . import qrank
    raw = store.kv_get(qrank._key(code))
    if not raw:
        return None
    try:
        rec = json.loads(raw)
    except ValueError:
        return None
    return rec if isinstance(rec, dict) and isinstance(rec.get("data"), dict) else None


def _preset(s: str | None) -> str | None:
    from . import qrank
    k = re.sub(r"\s+", "", str(s or "").upper())
    k = UNIVERSE_ALIASES.get(k, k)
    return k if k in qrank.PRESETS else None


def zscore_rows(stocks: list[dict], min_metric: int, neutral: bool) -> dict[str, dict]:
    """{ticker: {triage, value, quality, momentum, revisions, lowrisk}} — qrank's pure steps (winsorise, z-score,
    pillar coverage rule, equal-weight composite) over `stocks` with PLUTO's B3 metrics (usquant.zscore_rows does the
    work for both markets); a metric with fewer than min_metric values is not scored."""
    from . import qrank, usquant
    return usquant.zscore_rows(stocks, qrank.METRICS, min_metric, neutral)[0]


def _find(stocks_by: dict[str, dict], t: str) -> str | None:
    """The stock key for `t`: itself, else another share class of the same company (qrank keeps one per company)."""
    from .comps import root
    b = _base(t)
    if b in stocks_by:
        return b
    r = root(b) if is_b3(b) else None
    return next((k for k in stocks_by if r and root(k) == r), None)


def _scores_out(sc: dict | None, chg: dict | None = None) -> list[dict]:
    return [{"key": k, "label": en, "label_pt": pt, "value": (sc or {}).get(pil or "triage"),
             "chg_1m": (chg or {}).get(pil or "triage")} for k, pil, pt, en in QUANT_KEYS]


def _rank(scores: dict[str, dict], key: str) -> tuple[int | None, int]:
    xs = {t: v["triage"] for t, v in scores.items() if v.get("triage") is not None}
    if key not in xs:
        return None, len(xs)
    return 1 + sum(1 for v in xs.values() if v > xs[key]), len(xs)


def _change(ukey: str, epoch, ingested_at, scores: dict[str, dict], key: str, recon: dict | None = None,
            recon_date: str | None = None) -> tuple[dict | None, dict, str | None]:
    """({pillar: change} | None, {chg_1m_basis, chg_1m_from}, note). Every new assembly of a universe is stored first
    (usquant.save_snapshot); the change is today's pillars minus the newest stored ones 28–45 days older, else (US)
    minus the universe re-scored one month back (`recon`; quality not reported), else None until a month of snapshots."""
    from . import usquant
    now = scores.get(key) or {}
    base, first = None, None
    if epoch is not None:
        try:
            usquant.save_snapshot(ukey, float(epoch), ingested_at, scores)
            base = usquant.snapshot_base(ukey, key, float(epoch))
            first = None if base else usquant.first_snapshot(ukey)
        except Exception:  # noqa: BLE001 — a read-only or busy database never hides the scores
            base = None

    def diff(prev: dict, skip=()) -> dict:
        return {p: now[p] - prev[p] if p not in skip and now.get(p) is not None and prev.get(p) is not None else None
                for p in usquant.SNAP_COLS}
    if base:
        day = str(base.get("ingested_at") or "")[:10] or None
        return diff(base), {"chg_1m_basis": "snapshot", "chg_1m_from": day}, None
    if recon:
        return diff(recon, ("quality",)), {"chg_1m_basis": "reconstructed", "chg_1m_from": recon_date}, (
            f"variação 1M recalculada como em {recon_date} (aproximação até haver um mês de registros; qualidade sem "
            f"variação) / 1M change re-scored as of {recon_date} (approximation until a month of snapshots exists; "
            "quality not reported)")
    first = first or rms.today()
    return None, {"chg_1m_basis": None, "chg_1m_from": None}, (
        f"variação 1M aparece após um mês de registros das notas (primeiro em {first}) / the 1M change appears after a "
        f"month of score snapshots (first on {first})")


def _no_scores(universe, how, notes: list[str], **extra) -> dict:
    return {"universe": universe, "universe_source": how, "scores": _scores_out(None), "source": None, "asof": None,
            "rank": None, "n": None, **extra, "note": " ".join(notes + [QUANT_NOTE])}


def _is_group(chosen: str) -> list[str] | None:
    lst = _list(chosen)
    if len(lst) >= 2 and all(rms.TICKER_RE.match(x) for x in lst) and not re.search(r"[&]|\s\d", chosen):
        return lst
    return None


def _quant_us(tu: str, chosen: str | None, how: str | None, peers, notes: list[str]) -> dict:
    """Quant scores of a .US ticker (usquant.py): a ticker-list universe or the peer group, else (and as the fallback
    of a group without enough data) its GICS sector of the S&P 500."""
    from . import usquant
    group = None
    label = "S&P 500"
    if chosen:
        if usquant.is_spx(chosen):
            pass
        elif _preset(chosen):
            return _no_scores(chosen, how, notes + [
                f"{_preset(chosen)} é um universo B3 (PLUTO); para {tu} use S&P 500 ou uma lista de tickers / "
                f"{_preset(chosen)} is a B3 universe (PLUTO); for {tu} use S&P 500 or a ticker list"])
        elif (lst := _is_group(chosen)) is not None:
            group, label = lst, chosen
        else:
            return _no_scores(chosen, how, notes + [
                f"universo '{chosen}' sem scores para {tu}: use S&P 500 (setor GICS) ou uma lista de tickers / universe "
                f"'{chosen}' has no scores for {tu}: use S&P 500 (GICS sector) or a ticker list"])
    elif peers:
        group, how, label = list(peers), "peer group", "PEER GROUP"
    else:
        how = "default"
    if group is not None:
        dropped = [p for p in group if not us_ticker(p)]
        if dropped:
            notes.append(f"fora do universo EUA / outside the US universe: {', '.join(dropped)}")
        members = [m for m in dict.fromkeys(us_ticker(p) for p in group if us_ticker(p)) if m != tu]
        r = usquant.universe(tu, [tu, *members]) if members else None
        if r is not None and (r["pending"] and not r["ok"] or r["ok"] and r["n_scored"] >= GROUP_MIN):
            return _us_out(tu, r, label, how, notes)
        notes += (r or {}).get("notes") or []
        notes.append(f"grupo de pares sem dados suficientes (precisa de {GROUP_MIN} nomes com notas); usando o setor "
                     f"GICS no S&P 500 / peer group lacks data (needs {GROUP_MIN} names with scores); using the GICS "
                     "sector in the S&P 500")
        label, how = "S&P 500", "fallback"
    return _us_out(tu, usquant.universe(tu, None), label, how, notes)


def _us_out(tu: str, r: dict, label: str, how: str | None, notes: list[str]) -> dict:
    from . import usquant
    extra = {"members": r.get("members") if r.get("ok") else None, "sector": r.get("sector"),
             "pending": r.get("pending", False), "progress": r.get("progress")}
    if r.get("kind") == "spx" and r.get("sector"):
        s = r["sector"]
        notes.append(f"setor GICS {s['pt']} ({len(r.get('members') or [])} nomes) / GICS sector {s['en']} "
                     f"({len(r.get('members') or [])} names)")
    if not r.get("ok"):
        return _no_scores(label, how, notes + (r.get("notes") or []), **extra, chg_1m_basis=None, chg_1m_from=None)
    sc = r["scores"]
    rank, n = _rank(sc, tu)
    chg, ch, cnote = _change(r["key"], r["epoch"], r["ingested_at"], sc, tu, (r.get("then") or {}).get(tu),
                             r.get("then_date"))
    if sc.get(tu, {}).get("triage") is None and all(v is None for v in (sc.get(tu) or {}).values()):
        notes.append(f"{tu} sem notas: dados do Yahoo ausentes / {tu} has no scores: Yahoo data missing")
    return {"universe": label, "universe_source": how, **extra, "scores": _scores_out(sc.get(tu), chg),
            "source": usquant.SOURCE, "asof": r.get("ingested_at"), "rank": rank, "n": n, **ch,
            "note": " ".join(notes + (r.get("notes") or []) + ([cnote] if cnote else []) + [QUANT_NOTE])}


def quant(t: str, universe=None, peers: list[str] | None = None, field_universe=None) -> dict:
    """Quant scores of `t` within its universe: ?universe= / UD FACTOR_UNIVERSE (a qrank preset, a ticker list or, for
    .US names, S&P 500), else the peer group, else the default (B3: qrank's IBOV, read from its cache only; US: the
    GICS sector of the S&P 500, usquant.py), each with its 1-month change (_change)."""
    from . import qrank
    notes = []
    chosen, how = None, None
    if universe:
        chosen, how = str(universe).strip(), "query"
    elif field_universe:
        chosen, how = str(field_universe).strip(), rms.F_UNIVERSE
    tu = us_ticker(t)
    if tu:
        return _quant_us(tu, chosen, how, peers, notes)
    group = None
    if chosen and not _preset(chosen):
        group = _is_group(chosen)
        if group is None:
            return _no_scores(chosen, how, [
                f"universo '{chosen}' sem scores no app: o PLUTO cobre {', '.join(qrank.PRESETS)} / universe "
                f"'{chosen}' has no scores in the app: PLUTO covers {', '.join(qrank.PRESETS)}."])
    if not chosen and peers:
        group, how = list(peers), "peer group"
    if group:
        stocks_by: dict[str, dict] = {}
        asof, epochs = [], []
        for code in qrank.PRESETS:
            rec = _qrank_cache(code)
            if not rec:
                continue
            asof.append(rec.get("ingested_at"))
            epochs.append(rec.get("epoch"))
            for s in rec["data"].get("stocks") or []:
                stocks_by.setdefault(s["ticker"], s)
        key = _find(stocks_by, t)
        members = []
        for p in [t, *group]:
            k = _find(stocks_by, p)
            if k and k not in members:
                members.append(k)
        if key and len(members) >= GROUP_MIN:
            sc = zscore_rows([stocks_by[k] for k in members], GROUP_MIN, False)
            rank, n = _rank(sc, key)
            missing = [p for p in group if not _find(stocks_by, p)]
            if missing:
                notes.append(f"sem métricas em cache / no cached metrics: {', '.join(missing)}")
            if key != _base(t):
                notes.append(f"pontuado como / scored as {key}")
            label = chosen if chosen else "PEER GROUP"
            ing = max((a for a in asof if a), default=None)
            chg, ch, cnote = _change("GRP:" + ",".join(sorted(members)), max((e for e in epochs if e), default=None),
                                     ing, sc, key)
            return {"universe": label, "universe_source": how, "members": members, "scores": _scores_out(sc[key], chg),
                    "source": "PLUTO (qrank.py) cache", "asof": ing, "rank": rank, "n": n, **ch,
                    "note": " ".join(notes + ([cnote] if cnote else []) + [QUANT_NOTE])}
        notes.append(f"grupo de pares sem dados suficientes em cache (precisa de {GROUP_MIN} nomes com métricas); usando "
                     f"{DEFAULT_UNIVERSE} / peer group lacks cached data (needs {GROUP_MIN} names with metrics); using "
                     f"{DEFAULT_UNIVERSE}")
        chosen, how = None, None
    code = _preset(chosen) if chosen else DEFAULT_UNIVERSE
    how = how or "default"
    rec = _qrank_cache(code)
    if not rec:
        notes.append(f"cache do PLUTO vazio para {code}: rode QRANK (GET /api/qrank?universe={code}, qrank.raw) para "
                     f"preenchê-lo / PLUTO cache empty for {code}: run QRANK (GET /api/qrank?universe={code}, qrank.raw) "
                     "to fill it")
        return _no_scores(code, how, notes)
    stocks = rec["data"].get("stocks") or []
    by = {s["ticker"]: s for s in stocks}
    key = _find(by, t)
    if not key:
        notes.append(f"{t} não é membro de {code} no cache do PLUTO (só ações B3 de índices) / {t} is not a member of "
                     f"{code} in PLUTO's cache (B3 index members only)")
        return {**_no_scores(code, how, notes), "source": "PLUTO (qrank.py) cache", "asof": rec.get("ingested_at")}
    if key != _base(t):
        notes.append(f"pontuado como / scored as {key}")
    sc = zscore_rows(stocks, qrank.MIN_METRIC, True)
    rank, n = _rank(sc, key)
    chg, ch, cnote = _change(code, rec.get("epoch"), rec.get("ingested_at"), sc, key)
    return {"universe": code, "universe_source": how, "scores": _scores_out(sc[key], chg),
            "source": "PLUTO (qrank.py) cache", "asof": rec.get("ingested_at"), "rank": rank, "n": n, **ch,
            "note": " ".join(notes + ([cnote] if cnote else []) + [QUANT_NOTE])}


def kpis(t: str) -> list[dict]:
    rms.db()
    rows = store.rows("SELECT id, name, period, expected, actual, consensus, unit, comment, doc_id FROM rms_kpi "
                      "WHERE ticker=? ORDER BY period DESC, id DESC", (t,))
    for r in rows:
        e, a = _f(r["expected"]), _f(r["actual"])
        r["surprise"] = (a - e) / abs(e) if a is not None and e not in (None, 0) else None
    return rows


def _last_update(t: str) -> str | None:
    rms.db()
    days = []
    r = store.one("SELECT MAX(set_at) AS s, MAX(as_of) AS a FROM rms_field_value WHERE ticker=?", (t,))
    if r and r["s"]:
        days.append(str(r["s"])[:10])
    d = store.one("SELECT MAX(d.doc_date) AS d FROM rms_doc d JOIN rms_doc_ticker t ON t.doc_id=d.id "
                  "WHERE t.ticker=? AND d.status!='archived'", (t,))
    if d and d["d"]:
        days.append(str(d["d"])[:10])
    return max(days) if days else None


def tearsheet(ticker, peers=None, universe=None, prices_fn=None) -> dict:
    """The buyside tearsheet of one ticker (docs/rms.md); every section soft."""
    t = _ticker(ticker)
    errors: dict[str, str] = {}
    cur = rms.field_current(t)

    def val(f):
        return (cur.get(f) or {}).get("value")
    with ThreadPoolExecutor(max_workers=3) as pool:
        f_px = pool.submit(rms.price_path, t, prices_fn)
        f_co = pool.submit(company_info, t)
        f_cn = pool.submit(consensus, t)
        pp = _soft(errors, "price", f_px.result)
        co = _soft(errors, "company", f_co.result)
        cn = _soft(errors, "consensus", f_cn.result)
    last = _f(pp["last"]) if pp else None
    out = {"ticker": t, "asof": rms.today()}
    if co is not None:
        out["company"] = {"name": co.get("name"), "country": co.get("country"), "last": last,
                          "last_date": pp["date"] if pp else None, "currency": co.get("currency"),
                          "mcap": co.get("mcap"), "mcap_usd": co.get("mcap_usd"), "sector": co.get("sector"),
                          "industry": co.get("industry"), "sub_industry": co.get("sub_industry"),
                          "source": " · ".join(x for x in (co.get("source"), (pp or {}).get("source")) if x) or None}
    else:
        out["company"] = None
    base, bull, bear = _f(val(rms.F_TARGET)), _f(val(rms.F_BULL)), _f(val(rms.F_BEAR))

    def research():
        st, rc = rms.since_current(t, rms.F_STAGE), rms.since_current(t, rms.F_REC)
        return {"rec": val(rms.F_REC), "rec_since": rc["since"] if rc else None,
                "risk_reward": risk_reward(base, last, bear), "stage": val(rms.F_STAGE),
                "stage_since": st["since"] if st else None, "theme": val(rms.F_THEME), "analyst": val(rms.F_ANALYST),
                "last_update": _last_update(t), "last_model_date": val(rms.F_MODEL_DATE),
                "init_date": val(rms.F_INIT_DATE), "conviction": val(rms.F_CONVICTION)}
    out["research"] = _soft(errors, "research", research)
    pe = _soft(errors, "peers", peers_for, t, peers, cur)
    out["quant"] = _soft(errors, "quant", quant, t, universe, (pe or {}).get("tickers") or None, val(rms.F_UNIVERSE))

    def esg():
        labels = [(rms.F_ESG_INTERNAL, "internal", "Interno", "Internal"), (rms.F_ESG_MSCI, "msci", "MSCI", "MSCI"),
                  (rms.F_ESG_SUST, "sustainalytics", "Sustainalytics", "Sustainalytics"),
                  (rms.F_ESG_OTHER, "other", "Terceiro", "3rd party")]
        return [{"key": k, "label": en, "label_pt": pt, "field": f, "value": val(f),
                 "as_of": (cur.get(f) or {}).get("as_of")} for f, k, pt, en in labels]
    out["esg"] = _soft(errors, "esg", esg)

    def targets():
        rows = []
        for key, f, pt, en in (("base", rms.F_TARGET, "Base", "Base"), ("bull", rms.F_BULL, "Otimista", "Bull"),
                               ("bear", rms.F_BEAR, "Pessimista", "Bear")):
            p = _f(val(f))
            rows.append({"key": key, "label": en, "label_pt": pt, "price": p, "exp_return": _chg(p, last),
                         "as_of": (cur.get(f) or {}).get("as_of"), "source": "RMS"})
        c = cn or {}
        rows.append({"key": "consensus", "label": "Consensus", "label_pt": "Consenso", "price": c.get("price"),
                     "exp_return": _chg(c.get("price"), last), "n": c.get("n"), "source": c.get("source"),
                     "as_of": c.get("asof")})
        return rows
    out["targets"] = _soft(errors, "targets", targets)

    def thesis_hist():
        hist = rms.field_history(t, rms.F_THESIS)
        return [{"value": r["value"], "as_of": r["as_of"], "author": r["author"], "doc_id": r["doc_id"]}
                for r in reversed(hist)]
    th = _soft(errors, "thesis_history", thesis_hist)
    out["thesis"] = None
    if (c := cur.get(rms.F_THESIS)) is not None:
        out["thesis"] = {"text": c["value"], "as_of": c["as_of"], "author": c["author"], "doc_id": c["doc_id"],
                         "versions": sum(1 for r in th or [] if r["value"] is not None)}
    out["thesis_history"] = th

    def longtext(f):
        c = cur.get(f)
        return {"text": c["value"], "as_of": c["as_of"], "author": c["author"]} if c else None
    out["catalysts"] = _soft(errors, "catalysts", longtext, rms.F_CATALYSTS)
    out["risks"] = _soft(errors, "risks", longtext, rms.F_RISKS)
    out["peers"] = pe
    out["notes"] = _soft(errors, "notes", rms.docs_for, t, NOTES_CAP)
    out["kpis"] = _soft(errors, "kpis", kpis, t)
    out["errors"] = errors
    return out


def h_tearsheet(q, ticker):
    """RMST buyside tearsheet of one ticker: company overview, internal recommendation (rec, risk/reward, stage, theme,
    analyst, dates), quant scores (triage, value, quality, momentum, revision z-scores), ESG fields, base / bull /
    bear / consensus targets with expected return, investment thesis and its history, catalysts, risks, peers,
    latest notes and the KPI log; each section soft (errors[section]).

    peers: comma list overriding the UD peer group; universe: factor universe for the quant scores (IBOV, IBXL, IBXX,
    IDIV, SMLL, S&P 500 = the US ticker's GICS sector of the S&P 500, or a ticker list; default UD FACTOR_UNIVERSE,
    else the peer group, else IBOV for B3 and the S&P 500 sector for a US ticker)."""
    return tearsheet(ticker, q.get("peers") or None, q.get("universe") or None)


# ---------------------------------------------------------------- lifecycle

INDEX_RE = re.compile(r"^[A-Z0-9^][A-Z0-9.\-^=_]{0,30}$")


def _index_choice(t: str, index: str | None) -> list[tuple[str, str]]:
    if index:
        i = str(index).strip().upper()
        if not INDEX_RE.match(i):
            raise ValueError(f"index inválido / invalid index: {index!r}")
        return [(i, i)]
    return INDEX_CANDIDATES["BR" if is_b3(t) else "US"]


def step_line(hist: list[dict], dates: list[str]) -> list[list]:
    """[[date, value]] on `dates`: each history value carried forward from its as_of (null before the first and after
    a clear)."""
    out, i, v = [], 0, None
    for d in dates:
        while i < len(hist) and hist[i]["as_of"] <= d:
            v = _f(hist[i]["value"])
            i += 1
        out.append([d, v])
    return out


def _changes(hist: list[dict]) -> list[dict]:
    """Rows of a field history where the value differs from the previous row (the first row counts)."""
    out, prev, first = [], None, True
    for r in hist:
        if first or r["value"] != prev:
            out.append(r)
        prev, first = r["value"], False
    return out


def lifecycle(ticker, frm=None, index=None, prices_fn=None) -> dict:
    t = _ticker(ticker)
    today_s = rms.today()
    frm = frm or (date.fromisoformat(today_s) - timedelta(days=365)).isoformat()
    errors: dict[str, str] = {}
    cands = _index_choice(t, index)

    def index_path():
        last_err = None
        for it, name in cands:
            try:
                return it, name, rms.price_path(it, prices_fn)
            except Exception as e:  # noqa: BLE001 — try the next spelling
                last_err = e
        raise LookupError(f"índice sem preços / index without prices ({', '.join(c[0] for c in cands)}): {last_err}")
    with ThreadPoolExecutor(max_workers=2) as pool:
        f_px, f_ix = pool.submit(rms.price_path, t, prices_fn), pool.submit(index_path)
        pp = _soft(errors, "price", f_px.result)
        ix = _soft(errors, "index", f_ix.result)
    price = [[d, c] for d, c, _a in (pp or {}).get("bars") or [] if d >= frm]
    idx = [[d, c] for d, c, _a in (ix[2] if ix else {}).get("bars") or [] if d >= frm]
    hist = {k: rms.field_history(t, f) for k, f in (("base", rms.F_TARGET), ("bull", rms.F_BULL), ("bear", rms.F_BEAR))}
    dates = [d for d, _c in price]
    if not dates:
        dates = sorted({frm, today_s} | {r["as_of"] for h in hist.values() for r in h if frm <= r["as_of"] <= today_s})
    lines = {k: step_line(h, dates) for k, h in hist.items()}
    markers = []
    for d in rms.docs_for(t, MARKERS_NOTES_CAP):
        if d["doc_date"] >= frm:
            markers.append({"date": d["doc_date"], "kind": "note", "label": d["title"], "doc_id": d["id"],
                            "doc_type": d["doc_type"]})
    for kind, f in (("stage", rms.F_STAGE), ("rec", rms.F_REC)):
        for r in _changes(rms.field_history(t, f)):
            if r["as_of"] >= frm:
                markers.append({"date": r["as_of"], "kind": kind, "label": r["value"] if r["value"] is not None else "—",
                                "value": r["value"], "doc_id": r["doc_id"]})
    for key, label in (("base", "Base"), ("bull", "Bull"), ("bear", "Bear")):
        for r in _changes(hist[key]):
            if r["as_of"] >= frm:
                v = _f(r["value"])
                markers.append({"date": r["as_of"], "kind": "target", "line": key,
                                "label": f"{label} {v:g}" if v is not None else f"{label} —", "value": v,
                                "doc_id": r["doc_id"]})
    order = {"stage": 0, "rec": 1, "target": 2, "note": 3}
    markers.sort(key=lambda m: (m["date"], order[m["kind"]]))
    cur = rms.field_current(t, [rms.F_TARGET, rms.F_BULL, rms.F_BEAR])
    return {"ticker": t, "from": frm, "index": {"ticker": ix[0] if ix else cands[0][0], "name": ix[1] if ix else cands[0][1]},
            "price": price, "index_series": idx, "lines": lines, "markers": markers,
            "last": {"price": _f(pp["last"]) if pp else None, "index": _f(ix[2]["last"]) if ix else None,
                     "base": _f((cur.get(rms.F_TARGET) or {}).get("value")),
                     "bull": _f((cur.get(rms.F_BULL) or {}).get("value")),
                     "bear": _f((cur.get(rms.F_BEAR) or {}).get("value"))},
            "source": {"price": (pp or {}).get("source"), "index": ix[2].get("source") if ix else None,
                       "lines": "RMS field history"},
            "errors": errors}


def h_lifecycle(q, ticker):
    """Idea lifecycle chart of one ticker: price, relative index (Ibovespa for B3, S&P 500 otherwise), base / bull /
    bear target step lines from the field history, and markers for notes, stage, recommendation and target changes.

    from: first date (YYYY-MM-DD, default one year ago); index: index ticker overriding the default."""
    return lifecycle(ticker, _day_param(q.get("from"), "from"), q.get("index") or None)


# ---------------------------------------------------------------- portfolio weights

def weights(ticker, frm=None, prices_fn=None) -> dict:
    from . import ledger, performance, portfx
    t = _ticker(ticker)
    today_s = rms.today()
    frm = frm or (date.fromisoformat(today_s) - timedelta(days=365)).isoformat()
    out = {"ticker": t, "from": frm, "portfolios": [], "source": "LEDGER (ledger_txn) + fechamentos / closes",
           "note": WEIGHTS_NOTE, "errors": {}}
    trades = [e for e in ledger._active() if e["ticker"] and e["kind"] in ("BUY", "SELL", "SPLIT")]
    if not trades:
        out["note"] = "LEDGER sem operações / LEDGER has no trades. " + WEIGHTS_NOTE
        return _targets(out, t, frm, today_s)
    accounts = sorted({e["account"] for e in trades})
    keys = [("ALL", "LEDGER — todas as contas / all accounts", None)]
    if len(accounts) > 1:
        keys += [(f"account:{a}", f"LEDGER — {a}", a) for a in accounts]
    mine = {e["ticker"] for e in trades if _base(e["ticker"]) == _base(t)}
    if not mine:
        out["portfolios"] = [{"key": k, "name": n, "series": [], "last": 0.0} for k, n, _a in keys]
        out["note"] = "não está no LEDGER / not held in the LEDGER. " + WEIGHTS_NOTE
        return _targets(out, t, frm, today_s)
    first = min(e["trade_date"] for e in trades)
    days = performance.business_days(date.fromisoformat(first), date.fromisoformat(today_s))
    tickers = sorted({e["ticker"] for e in trades})
    px = _prices(tickers, prices_fn)
    close = {}
    for tk, p in px.items():
        if p.get("bars"):
            close[tk] = performance.carry_forward({d: c for d, c, _a in p["bars"]})
        else:
            out["errors"][tk] = p.get("error") or "sem preços / no prices"
    ccy = {}
    for e in trades:
        ccy.setdefault(e["ticker"], (e.get("currency") or "BRL").upper())
    fx = portfx.fx_series_loader(set(ccy.values()), first) if set(ccy.values()) - {"BRL"} else {}
    splits = [e for e in trades if e["kind"] == "SPLIT"]

    def later(e):
        return math.prod(float(s["price"] or 1) for s in splits
                         if s["ticker"] == e["ticker"] and s["trade_date"] > e["trade_date"])
    seq = sorted((e for e in trades if e["kind"] != "SPLIT"), key=lambda e: (e["trade_date"], e.get("id") or 0))
    qty: dict[tuple, float] = {}
    last_px: dict[str, float] = {}
    series = {k: [] for k, _n, _a in keys}
    i = 0
    for d in days:
        iso = d.isoformat()
        while i < len(seq) and seq[i]["trade_date"] <= iso:
            e = seq[i]
            f = later(e)
            k = (e["account"], e["ticker"])
            qty[k] = qty.get(k, 0.0) + float(e["qty"] or 0) * f * (1 if e["kind"] == "BUY" else -1)
            if _f(e["price"]):
                last_px[e["ticker"]] = float(e["price"]) / f
            i += 1
        if iso < frm:
            continue
        mv: dict[tuple, float | None] = {}
        for (acct, tk), q in qty.items():
            if abs(q) < 1e-9:
                continue
            p = close[tk](d) if tk in close else None
            p = p if p is not None else last_px.get(tk)
            r = portfx.fx_on(fx, ccy[tk], d) if ccy[tk] != "BRL" else (1.0, iso, 0)
            mv[(acct, tk)] = q * p * r[0] if p is not None and r else None
        for k, _n, acct in keys:
            vals = [(tk, v) for (a, tk), v in mv.items() if acct is None or a == acct]
            if not vals:
                series[k].append([iso, None])
                continue
            if any(v is None for _tk, v in vals):
                series[k].append([iso, None])
                continue
            tot = sum(v for _tk, v in vals)
            w = sum(v for tk, v in vals if tk in mine) / tot * 100 if tot > 0 else None
            series[k].append([iso, round(w, 4) if w is not None else None])
    for k, n, _a in keys:
        s = series[k]
        out["portfolios"].append({"key": k, "name": n, "series": s,
                                  "last": next((v for _d, v in reversed(s) if v is not None), None)})
    return _targets(out, t, frm, today_s)


def _targets(out: dict, t: str, frm: str, today_s: str) -> dict:
    """Append the ALOC model targets of `t` (allocation.target_weights: kind "target", one per model) to a weights
    answer; soft (errors["target"])."""
    from . import allocation
    got = _soft(out["errors"], "target", allocation.target_weights, t, frm, today_s)
    out["portfolios"] += got or []
    return out


def h_weights(q, ticker):
    """Portfolio weight chart of one ticker: its daily weight (%) in the LEDGER portfolio (all accounts, and each
    account when there are several), rebuilt from the transactions and the closes.

    from: first date (YYYY-MM-DD, default one year ago)."""
    return weights(ticker, _day_param(q.get("from"), "from"))


# ---------------------------------------------------------------- missed opportunities

def _missed_candidates(days: int, today_s: str) -> list[dict]:
    rms.db()
    cutoff = (date.fromisoformat(today_s) - timedelta(days=days)).isoformat()
    out = []
    for r in store.rows("SELECT DISTINCT ticker FROM rms_field_value WHERE field=? ORDER BY ticker", (rms.F_STAGE,)):
        t = r["ticker"]
        hist = [h for h in rms.field_history(t, rms.F_STAGE)]
        if not hist or hist[-1]["value"] is None:
            continue
        sc = rms.since_current(t, rms.F_STAGE)
        stage = sc["value"]
        if stage in ("PASSED", "EXITED"):
            if sc["since"] >= cutoff:
                out.append({"ticker": t, "stage": stage, "since": sc["since"],
                            "reason": "passed" if stage == "PASSED" else "exited"})
        elif stage in EARLY:
            if any(h["value"] in ACTIVE_PLUS for h in hist):
                continue
            since = hist[-1]["as_of"]
            for h in reversed(hist):
                if h["value"] not in EARLY:
                    break
                since = h["as_of"]
            if _days(since, today_s) > STALE_DAYS:
                out.append({"ticker": t, "stage": stage, "since": since, "reason": "stale idea"})
    return out


def missed(days: int = 365, prices_fn=None) -> dict:
    today_s = rms.today()
    cands = _missed_candidates(days, today_s)
    px = _prices([c["ticker"] for c in cands], prices_fn) if cands else {}
    nm = names([c["ticker"] for c in cands])
    rows, errors = [], {}
    for c in cands:
        t, since = c["ticker"], c["since"]
        p = px.get(t) or {}
        bars = p.get("bars") or []
        at = rms.close_on(bars, since) if bars else None
        px_at = at[1] if at else None
        last = _f(p.get("last"))
        after = [cl for d, cl, _a in bars if at and d >= at[0]]
        hi = max(after) if after else None
        base_at = _f(_value_at(rms.field_history(t, rms.F_TARGET), since))
        row = {"ticker": t, "name": (nm.get(t) or {}).get("name"), "stage": c["stage"], "since": since,
               "days": _days(since, today_s), "px_at": px_at, "px_at_date": at[0] if at else None, "last": last,
               "last_date": p.get("date"), "move": _chg(last, px_at), "max_move": _chg(hi, px_at),
               "rec_at": _value_at(rms.field_history(t, rms.F_REC), since), "base_pt_at": base_at,
               "hit_target": (hi >= base_at) if hi is not None and base_at is not None else None,
               "reason": c["reason"]}
        if p.get("error"):
            row["error"] = errors[t] = p["error"]
        rows.append(row)
    rows.sort(key=lambda r: (r["since"], r["ticker"]), reverse=True)
    return {"rows": rows, "days": days, "stale_days": STALE_DAYS, "asof": today_s, "note": MISSED_NOTE,
            "errors": errors}


def h_missed(q):
    """Missed opportunities: ideas passed or exited within the window and ideas left in IDEA / WIP for more than 90
    days, with the price move since then, the best move, the recommendation and base target in effect then and
    whether the target was hit.

    days: window in days for passed / exited ideas (default 365, 1–3650)."""
    raw = str(q.get("days") or "365").strip()
    if not raw.isdigit() or not MISSED_DAYS[0] <= int(raw) <= MISSED_DAYS[1]:
        raise ValueError(f"days entre {MISSED_DAYS[0]} e {MISSED_DAYS[1]} / days between {MISSED_DAYS[0]} and {MISSED_DAYS[1]}")
    return missed(int(raw))


ROUTES_GET = [
    (r"^/api/rms/pipeline$", h_pipeline),
    (r"^/api/rms/tearsheet/([A-Za-z0-9.\-^=]+)$", h_tearsheet),
    (r"^/api/rms/lifecycle/([A-Za-z0-9.\-^=]+)$", h_lifecycle),
    (r"^/api/rms/weights/([A-Za-z0-9.\-^=]+)$", h_weights),
    (r"^/api/rms/missed$", h_missed),
]
