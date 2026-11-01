"""FLOW: investor flow on B3 (by investor type, foreigners in particular) and the BCB foreign-exchange flow.

B3 — "Participação dos investidores" (Boletim Diário, arquivos.b3.com.br/bdi, free, no login; checked 2026-10-31):
  SharesInvesVolum          cash equities, MONTH-TO-DATE purchases and sales (R$ thousand) and share of the total
                            (buys + sells) per investor type. The table carries its cut-off in the footnote
                            ("Dados acumulados do início do mês até o dia 28/10/2026"): about 2 sessions behind the
                            bulletin date. Only ~1 month of bulletins is published.
  SharesInvesVolumMonthly   previous complete month (named in the footnote, e.g. "(Setembro)"), buys + sells in R$
                            per investor type and market: cash, forward, options, option exercise, block trades, total.
Daily figures are the difference of consecutive month-to-date cut-offs within the same month (the first cut-off of a
month is that cut-off's own month-to-date, which can span more than one session). Every cut-off seen is stored in kv,
so the history grows beyond the window B3 keeps online.

BCB — fluxo cambial contratado (SGS, daily, US$ million; published weekly with a lag):
  13961 total = 13967 commercial + 13970 financial; 13962 exports, 13966 imports, 13968 financial purchases,
  13969 financial sales (identities checked on live data: 13961 = 13967 + 13970, 13967 = 13962 − 13966,
  13970 = 13968 − 13969). The financial flow is a proxy for portfolio flows (it also includes FDI, loans, etc.).
"""

import json
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import config, kvcache, store
from .net import SourceError, now_iso

CACHE_VERSION = 1
RECENT_TTL = 6 * 3600
PAST_TTL = 60 * 86400
SESSIONS = 24
FX_YEARS = 6
FX_SERIES = {"13961": ("Total", "Total"), "13967": ("Comercial", "Commercial"), "13970": ("Financeiro", "Financial"),
             "13962": ("Exportações", "Exports"), "13966": ("Importações", "Imports"),
             "13968": ("Financeiro — compras", "Financial — purchases"), "13969": ("Financeiro — vendas", "Financial — sales")}
INVESTORS = {  # folded B3 label -> (key, pt, en)
    "investidorestrangeiro": ("foreign", "Estrangeiro", "Foreign"),
    "institucionais": ("institutional", "Institucionais", "Institutional"),
    "investidoresindividuais": ("individual", "Pessoa física", "Individuals"),
    "instituicoesfinanceiras": ("financial", "Instituições financeiras", "Financial institutions"),
    "outros": ("other", "Outros", "Other"),
}
MONTHS_PT = {"janeiro": 1, "fevereiro": 2, "marco": 3, "abril": 4, "maio": 5, "junho": 6, "julho": 7, "agosto": 8,
             "setembro": 9, "outubro": 10, "novembro": 11, "dezembro": 12}
MARKETS = (("Vista", "cash", "À vista", "Cash"), ("Term", "forward", "Termo", "Forward"), ("Options", "options", "Opções", "Options"),
           ("OptionsExercise", "exercise", "Exercício de opções", "Option exercise"), ("Block", "block", "Blocos", "Block trades"),
           ("GeneralTotal", "total", "Total", "Total"))


def fold(s: str) -> str:
    """Accent- and encoding-insensitive key (B3 serves some labels with U+FFFD in place of accented letters)."""
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(ch for ch in s.lower() if ch.isascii() and ch.isalnum())


def investor(label: str):
    f = fold(label)
    if f in INVESTORS:
        return INVESTORS[f]
    # "Institui��es Financeiras" folds to "instituiesfinanceiras": match on the readable parts
    for k, v in INVESTORS.items():
        if f.startswith(k[:6]) and f.endswith(k[-6:]):
            return v
    return None


# ---------------------------------------------------------------- parsing (pure)

CUTOFF_RX = re.compile(r"(\d{2})/(\d{2})/(\d{4})")
MONTH_RX = re.compile(r"\(([^()]+)\)\s*\.?\s*$")


def cutoff_of(texts: list[str]) -> str | None:
    """'... até o dia 28/10/2026.' -> '2026-10-28'."""
    for tx in texts:
        if m := CUTOFF_RX.search(tx or ""):
            return f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    return None


def month_of(texts: list[str], bulletin: str) -> str | None:
    """'... do mês anterior (Setembro).' on bulletin 2026-10-05 -> '2026-09' (a December name in January → last year)."""
    for tx in texts:
        m = MONTH_RX.search((tx or "").strip())
        if not m:
            continue
        name = fold(m.group(1))
        # "Mar�o" folds to "maro"
        num = MONTHS_PT.get(name) or next((v for k, v in MONTHS_PT.items() if k[:2] == name[:2] and k[-1] == name[-1] and abs(len(k) - len(name)) <= 1), None)
        if not num:
            continue
        b = date.fromisoformat(bulletin)
        y = b.year if num <= b.month else b.year - 1
        return f"{y}-{num:02d}"
    return None


def parse_daily(rows: list[list]) -> dict:
    """SharesInvesVolum values -> {key: {"buy", "sell", "buy_share", "sell_share"}} in R$ (month to date)."""
    out = {}
    for r in rows:
        if not isinstance(r, list) or len(r) < 5:
            continue
        inv = investor(str(r[0]))
        if not inv or r[1] is None or r[3] is None:
            continue
        out[inv[0]] = {"buy": float(r[1]) * 1000, "sell": float(r[3]) * 1000,
                       "buy_share": r[2], "sell_share": r[4]}
    return out


def parse_monthly(columns: list[str], rows: list[list]) -> dict:
    """SharesInvesVolumMonthly -> {key: {market: {"value" (R$, buys + sells), "share" (%)}}}."""
    idx = {c: i for i, c in enumerate(columns)}
    out = {}
    for r in rows:
        inv = investor(str(r[0])) if isinstance(r, list) and r else None
        if not inv:
            continue
        m = {}
        for col, key, _, _ in MARKETS:
            iv, ip = idx.get(f"{col}RS"), idx.get(f"{col}Part")
            if iv is not None and iv < len(r) and r[iv] is not None:
                m[key] = {"value": float(r[iv]), "share": r[ip] if ip is not None and ip < len(r) else None}
        out[inv[0]] = m
    return out


def daily_flows(cutoffs: dict[str, dict]) -> list[dict]:
    """Month-to-date snapshots keyed by cut-off date -> per-cut-off flows (difference within a month).

    Returns [{"date", "since", "mtd_start", "foreign_net", "by": {key: {"buy","sell","net"}}}] oldest first. A cut-off
    with an earlier cut-off of the same month is the difference to it (since = the day after that cut-off); the first
    cut-off seen in a month is its own month-to-date (since = the 1st, mtd_start = True)."""
    out = []
    prev_d, prev = None, None
    for d in sorted(cutoffs):
        cur = cutoffs[d]
        same_month = prev_d is not None and prev_d[:7] == d[:7]
        by = {}
        for k, v in cur.items():
            b0 = prev.get(k) if same_month and prev else None
            buy = v["buy"] - (b0["buy"] if b0 else 0.0)
            sell = v["sell"] - (b0["sell"] if b0 else 0.0)
            by[k] = {"buy": buy, "sell": sell, "net": buy - sell}
        since = (date.fromisoformat(prev_d) + timedelta(days=1)).isoformat() if same_month else d[:8] + "01"
        out.append({"date": d, "since": since, "mtd_start": not same_month,
                    "foreign_net": by.get("foreign", {}).get("net"), "by": by})
        prev_d, prev = d, cur
    return out


def resample(obs: list[tuple[str, float]], freq: str) -> list[tuple[str, float, int]]:
    """Sum of daily values per ISO week (key = Monday) or month (YYYY-MM): [(key, sum, n days)]."""
    acc: dict[str, list[float]] = {}
    for d, v in obs:
        dd = date.fromisoformat(d)
        k = (dd - timedelta(days=dd.weekday())).isoformat() if freq == "W" else d[:7]
        acc.setdefault(k, []).append(v)
    return [(k, sum(vs), len(vs)) for k, vs in sorted(acc.items())]


def full_periods(obs: list[tuple[str, float]], cut: date) -> tuple[list, list]:
    """(obs for the weekly bars, obs for the monthly bars) without the week / month cut short by the start of the
    fetched window `cut` (bcb.series returns dates ≥ today − 365·years, usually mid-month)."""
    w0 = (cut + timedelta(days=(7 - cut.weekday()) % 7)).isoformat()
    m0 = cut.isoformat() if cut.day == 1 else (date(cut.year + 1, 1, 1) if cut.month == 12 else date(cut.year, cut.month + 1, 1)).isoformat()
    return [o for o in obs if o[0] >= w0], [o for o in obs if o[0] >= m0]


def rolling_sum(monthly: list[tuple[str, float, int]], n: int = 12) -> list[tuple[str, float]]:
    out = []
    for i in range(n - 1, len(monthly)):
        out.append((monthly[i][0], sum(m[1] for m in monthly[i - n + 1: i + 1])))
    return out


# ---------------------------------------------------------------- B3 fetch (own, to keep the footnote with the cut-off)

def _bdi_page(name: str, d: str) -> dict:
    """One BDI table for a bulletin date, with its footnote texts; cached in kv (past bulletins long, recent 6 h)."""
    from .sources import b3_bdi
    from .net import post_json

    def fetch():
        if config.MODE == "fixtures":
            raise SourceError(b3_bdi.SOURCE, "offline (fixtures mode)")
        p = post_json(b3_bdi._url(name, d, d, 1, 200, None), {}, b3_bdi.SOURCE)
        t = (p or {}).get("table") or {}
        return {"columns": [c.get("name") for c in t.get("columns") or []],
                "values": [v for v in t.get("values") or [] if isinstance(v, list)],
                "texts": [x.get("textPt") or "" for x in t.get("texts") or []]}
    recent = d >= (date.today() - timedelta(days=4)).isoformat()
    data, ing, stale = kvcache.cached(f"flow:bdi:{name}:{d}", RECENT_TTL if recent else PAST_TTL, fetch)
    return {**data, "ingested_at": ing, "stale": stale}


def b3_participation() -> dict:
    from .sources import b3_bdi
    from .liquidity import _sessions_back
    wd = date.fromisoformat(b3_bdi.workday())
    days = [d.isoformat() for d in _sessions_back(wd, SESSIONS)]
    errors: dict[str, str] = {}

    def one(d):
        try:
            return d, _bdi_page("SharesInvesVolum", d)
        except SourceError as e:
            return d, e
    with ThreadPoolExecutor(max_workers=4) as pool:
        pages = list(pool.map(one, days))
    hist_key = "flow:b3:cutoffs"
    hist = json.loads(store.kv_get(hist_key) or "{}")
    ingested = []
    latest_bulletin = None
    for d, p in pages:
        if isinstance(p, Exception):
            errors[d] = str(p)
            continue
        cut = cutoff_of(p["texts"])
        parsed = parse_daily(p["values"])
        if not cut or not parsed:
            continue
        ingested.append(p["ingested_at"] or "")
        hist[cut] = parsed
        if latest_bulletin is None or d > latest_bulletin[0]:
            latest_bulletin = (d, cut)
    store.kv_set(hist_key, json.dumps(hist))

    monthly_key = "flow:b3:months"
    months = json.loads(store.kv_get(monthly_key) or "{}")
    # previous-month table: the latest bulletin, plus the first sessions of the window (they may still show an older month)
    for d in sorted({days[0], days[-1], *days[-4:]}):
        try:
            p = _bdi_page("SharesInvesVolumMonthly", d)
        except SourceError as e:
            errors[f"monthly {d}"] = str(e)
            continue
        mo = month_of(p["texts"], d)
        parsed = parse_monthly(p["columns"], p["values"])
        if mo and parsed:
            months[mo] = parsed
    store.kv_set(monthly_key, json.dumps(months))

    flows = daily_flows(hist)
    last_cut = max(hist) if hist else None
    mtd = None
    if last_cut:
        cur = hist[last_cut]
        tot = sum(v["buy"] + v["sell"] for v in cur.values()) or None
        mtd = {"cutoff": last_cut, "bulletin": latest_bulletin[0] if latest_bulletin else None,
               "rows": [{"key": k, "label": INVESTORS_BY_KEY[k][0], "label_en": INVESTORS_BY_KEY[k][1], **v,
                         "net": v["buy"] - v["sell"], "share": (v["buy"] + v["sell"]) / tot if tot else None}
                        for k, v in sorted(cur.items(), key=lambda kv: -(kv[1]["buy"] + kv[1]["sell"]))]}
    # foreign net per month: complete months from the monthly table cannot give a net (buys + sells only); use the
    # last cut-off of each month seen in the daily history
    month_net = {}
    for d in sorted(hist):
        month_net[d[:7]] = {"cutoff": d, **{k: v["buy"] - v["sell"] for k, v in hist[d].items()}}
    return {"workday": wd.isoformat(), "mtd": mtd, "daily": flows, "month_net": [{"month": k, **v} for k, v in sorted(month_net.items())],
            "months": [{"month": k, "by": v} for k, v in sorted(months.items())],
            "errors": errors, "source": "B3 BDI — Participação dos investidores",
            "url": "https://arquivos.b3.com.br/bdi/", "ingested_at": max(ingested, default=None)}


INVESTORS_BY_KEY = {v[0]: (v[1], v[2]) for v in INVESTORS.values()}


# ---------------------------------------------------------------- BCB foreign-exchange flow

def fx_flow(years: int = FX_YEARS) -> dict:
    from .sources import bcb
    errors: dict[str, str] = {}
    out: dict[str, dict] = {}

    def get(code):
        try:
            return code, bcb.series(code, years)
        except SourceError as e:
            return code, e
    with ThreadPoolExecutor(max_workers=4) as pool:
        res = dict(pool.map(get, list(FX_SERIES)))
    ingested = []
    for code, d in res.items():
        if isinstance(d, Exception):
            errors[code] = str(d)
            continue
        if d.get("error"):
            errors[code] = d["error"]
        ingested.append(d.get("ingested_at") or "")
        obs = [(o["date"], o["value"]) for o in d.get("obs") or [] if o.get("value") is not None]
        w_obs, m_obs = full_periods(obs, date.today() - timedelta(days=365 * years))
        monthly = resample(m_obs, "M")
        out[code] = {"label": FX_SERIES[code][0], "label_en": FX_SERIES[code][1], "last_date": obs[-1][0] if obs else None,
                     "weekly": [[k, v, n] for k, v, n in resample(w_obs, "W")[-60:]],
                     "monthly": [[k, v, n] for k, v, n in monthly],
                     "sum12m": rolling_sum(monthly, 12),
                     "ytd": sum(v for dd, v in obs if obs and dd[:4] == obs[-1][0][:4]) if obs else None,
                     "last12m": sum(v for dd, v in obs if obs and dd > (date.fromisoformat(obs[-1][0]) - timedelta(days=365)).isoformat()) if obs else None,
                     "daily": obs[-30:]}
    return {"series": out, "errors": errors, "unit": "US$ mi", "source": "BCB SGS",
            "ingested_at": max(ingested, default=None),
            "codes": {"total": "13961", "commercial": "13967", "financial": "13970", "exports": "13962", "imports": "13966",
                      "fin_buy": "13968", "fin_sell": "13969"}}


def h_flow(q):
    force = bool(q.get("refresh"))
    b3, b3_err = None, None
    with ThreadPoolExecutor(max_workers=1) as pool:  # BCB series load while the B3 bulletins are fetched
        fx_job = pool.submit(fx_flow)
        try:
            b3, ing, stale = kvcache.cached(f"flow:b3:v{CACHE_VERSION}", 0 if force else RECENT_TTL, b3_participation)
            b3 = {**b3, "stale": stale}
        except SourceError as e:
            b3_err = str(e)
        fx = fx_job.result()
    return {"b3": b3, "b3_error": b3_err, "fx": fx, "computed_at": now_iso(),
            "note": {"pt": "B3: participação dos investidores no mercado à vista (Boletim Diário), acumulada no mês até a data de "
                           "corte informada pela B3 (~2 pregões antes do boletim); o fluxo diário é a diferença entre cortes "
                           "consecutivos do mesmo mês. Saldo = compras − vendas. A B3 mantém só ~1 mês de boletins: o histórico "
                           "cresce a cada consulta. BCB: fluxo cambial contratado (SGS 13961 total = 13967 comercial + 13970 "
                           "financeiro), US$ mi, publicado semanalmente com defasagem; o financeiro é só um indicador aproximado "
                           "do fluxo de portfólio (inclui investimento direto, empréstimos etc.).",
                     "en": "B3: investor participation in the cash equity market (daily bulletin), month to date up to the cut-off "
                           "date B3 states (~2 sessions before the bulletin); the daily flow is the difference between consecutive "
                           "cut-offs in the same month. Net = buys − sells. B3 keeps only ~1 month of bulletins online: the history "
                           "grows with each visit. BCB: contracted FX flow (SGS 13961 total = 13967 commercial + 13970 financial), "
                           "US$ mn, published weekly with a lag; the financial flow is only a rough proxy for portfolio flows (it "
                           "also includes direct investment, loans, etc.)."}}


ROUTES_GET = [
    (r"^/api/flow$", h_flow),
]
