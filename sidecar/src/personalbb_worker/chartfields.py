"""CHART: field catalogue, field history, chart events and macro series as bars.

GET /api/chart/fields/<id>                     what can be charted for this kind of security (code, name, group, unit,
                                               shape, source), its benchmarks
GET /api/chart/hist/<id>?fld=&tenor=&start=    one field's history: {points: [{date, value}], shape, unit, currency,
                                               source, method, pit, note, tenors, loading}
GET /api/chart/events/<id>?type=&start=&end=   dated events (earnings, filings, ratings, insiders, news, macro)
GET /api/chart/related/<id>                    sector peers
GET /api/chart/series/<id>?years=              a macro series (SGS:432, EIA:NGSTORAGE…) in the shape of prices.v1 bars

Shapes: "daily" = a value per session; "step" = a value that holds until the next one (an EPS from the day it was known);
"flow" = amounts of a day or month, added up when bars are longer. The price fields (open, high, low, volume, volatility,
RSI…) are computed by the chart itself from the bars it already has: they are listed here with client = true.

Fundamentals are point in time where the source dates them:
  B3   CVM DFP / ITR statements (dcf.br_fields on the stored facts): each filing is used from the day after CVM received it
       (DT_RECEB); 12 months = year to date + last fiscal year − the same year to date a year earlier. Share counts: the
       "composição do capital" table of the same filings (2020 on), total − treasury, restated by brapi's share events.
       The yearly zips are downloaded and read once, in the background, the first time a fundamental field of a company is
       charted: until then the answer comes from Yahoo and says so ("loading").
  US   SEC XBRL companyfacts (needs the SEC contact of SOURCES): facts as of each filing date.
  else Yahoo's keyless fundamentals-timeseries (US without a contact, other exchanges, B3 while CVM loads): trailing,
       annual and the last five quarters; dated at the release Yahoo reports, else period end + 45 / 75 days (pit = false).
Estimates: the consensus snapshots this app takes (eeg.save_snap: since the first time the name was opened) plus Yahoo's
  7/30/60/90-day trend; before them, the forward P/E Yahoo publishes every few months (labelled as a model: the implied
  EPS is held between two points). Target price: mean of each broker's latest published target not older than a year
  (Yahoo's rating history, own calculation), the last point being today's consensus; B3 has no broker history on Yahoo:
  the local daily snapshots of the consensus target.
No figure is made up: a field without data raises LookupError with the reason, and the chart shows it.
"""

import html
import json
import re
import statistics
import threading
import time
import urllib.parse
import zipfile
from bisect import bisect_right
from datetime import date, datetime, timedelta, timezone

from . import config, fixtures, kvcache, net, store
from .net import SourceError, now_iso

MAX_FUND_YEARS = 10     # statements never go further back than this in one chart
SNAP_TTL = 12 * 3600
TS_TTL = 12 * 3600
EIA_TTL = 6 * 3600
TARGET_MAX_AGE = 365    # days a broker's target stays in the mean
ASSUMED_LAG = {"q": 45, "y": 75}
MAX_POINTS = 12_000


def msg(pt: str, en: str) -> list[str]:
    return [pt, en]


def _both(pt: str, en: str) -> str:
    return f"{pt} / {en}"


def _today() -> date:  # patched in tests
    return date.today()


def _day(x: str, n: int) -> str:
    return (date.fromisoformat(x) + timedelta(days=n)).isoformat()


# ------------------------------------------------------------------ field catalogue

EQ = ("B3", "US", "YF")
PX = ("B3", "B3X", "US", "YF", "INDEX", "FX", "CMDTY", "CRYPTO", "PERP", "CIX")
ANY = (*PX, "RATE", "SERIES")

# code, short (pt, en), name (pt, en), group, unit, shape, kinds, client
# unit: px = the price's currency; money = currency amount; x = multiple; pct; qty; idx; n
_F = [
    ("PR005", ("Últ preço", "Last Px"), ("Último preço", "Last Price"), "price", "px", "daily", ANY, True),
    ("PR006", ("Abertura", "Open Px"), ("Preço de abertura", "Open Price"), "price", "px", "daily", PX, True),
    ("PR007", ("Máxima", "High Px"), ("Preço máximo", "High Price"), "price", "px", "daily", PX, True),
    ("PR008", ("Mínima", "Low Px"), ("Preço mínimo", "Low Price"), "price", "px", "daily", PX, True),
    ("RT114", ("Ret total", "Total Return"), ("Retorno total acumulado (proventos brutos)", "Cumulative Total Return (Gross Dividends)"), "price", "pct", "daily", ("B3", "B3X", "US", "YF"), True),
    ("CHG_PCT_1D", ("Var % 1D", "Chg Pct 1D"), ("Variação % no dia", "Price Change 1 Day Percent"), "price", "pct", "daily", ANY, True),
    ("DRAWDOWN", ("Queda do topo", "Drawdown"), ("Queda desde o topo do período carregado", "Drawdown from the running high"), "price", "pct", "daily", PX, True),
    ("PX_VOLUME", ("Volume", "Volume"), ("Volume", "Volume"), "price", "qty", "flow", PX, True),
    ("TURNOVER", ("Giro", "Turnover"), ("Valor negociado (volume × fechamento)", "Turnover (volume × close)"), "price", "money", "flow", PX, True),
    ("RSI_14D", ("IFR 14", "RSI 14D"), ("IFR 14 dias", "RSI 14 Day"), "price", "idx", "daily", ANY, True),
    ("VOLATILITY_10D", ("Vol 10D", "Vol 10D"), ("Volatilidade realizada 10 dias", "Volatility 10 Day"), "vol", "pct", "daily", PX, True),
    ("VOLATILITY_30D", ("Vol 30D", "Vol 30D"), ("Volatilidade realizada 30 dias", "Volatility 30 Day"), "vol", "pct", "daily", PX, True),
    ("VOLATILITY_90D", ("Vol 90D", "Vol 90D"), ("Volatilidade realizada 90 dias", "Volatility 90 Day"), "vol", "pct", "daily", PX, True),
    ("VOLATILITY_260D", ("Vol 260D", "Vol 260D"), ("Volatilidade realizada 260 dias", "Volatility 260 Day"), "vol", "pct", "daily", PX, True),
    ("GARCH_VOL", ("Vol GARCH", "GARCH Vol"), ("Volatilidade condicional GARCH(1,1) (modelo)", "GARCH(1,1) conditional volatility (model)"), "vol", "pct", "daily", ("B3", "B3X", "US", "YF", "INDEX", "FX", "CMDTY", "CRYPTO"), False),
    ("IMPVOL_30D", ("Vol impl 30D", "30D IVol"), ("Volatilidade implícita 30 dias", "30 Day Implied Volatility"), "vol", "pct", "daily", ("B3", "B3X", "US"), False),
    ("PE_RATIO", ("P/L", "P/E"), ("P/L (12 meses)", "Trailing 12M P/E"), "valuation", "x", "daily", (*EQ, "INDEX"), False),
    ("EARN_YLD", ("L/P", "Earn Yld"), ("Lucro / preço (12 meses)", "Earnings Yield"), "valuation", "pct", "daily", EQ, False),
    ("PX_TO_BOOK_RATIO", ("P/VP", "P/Book"), ("Preço / valor patrimonial", "Price/Book Ratio"), "valuation", "x", "daily", EQ, False),
    ("PX_TO_SALES_RATIO", ("P/Vendas", "P/Sales"), ("Preço / receita (12 meses)", "Price/Sales (12M)"), "valuation", "x", "daily", EQ, False),
    ("EV_TO_T12M_EBIT", ("EV/EBIT", "EV/EBIT"), ("EV / EBIT (12 meses)", "EV/Trailing 12M EBIT"), "valuation", "x", "daily", EQ, False),
    ("EV_TO_T12M_EBITDA", ("EV/EBITDA", "EV/EBITDA"), ("EV / EBITDA (12 meses)", "EV/Trailing 12M EBITDA"), "valuation", "x", "daily", EQ, False),
    ("EQY_DVD_YLD_12M", ("DY 12M", "Dvd Yld"), ("Rendimento de proventos 12 meses", "Dividend 12M Yield (Gross)"), "valuation", "pct", "daily", ("B3", "B3X", "US", "YF"), False),
    ("CUR_MKT_CAP", ("Valor de mercado", "Mkt Cap"), ("Valor de mercado (preço × ações conhecidas)", "Current Market Cap (price × shares known)"), "valuation", "money", "daily", EQ, False),
    ("TRAIL_12M_EPS", ("LPA 12M", "T12M EPS"), ("LPA (12 meses)", "Trailing 12M EPS"), "fund", "px", "step", EQ, False),
    ("TRAIL_12M_NET_SALES", ("Receita 12M", "T12M Sales"), ("Receita (12 meses)", "Trailing 12M Net Sales"), "fund", "money", "step", EQ, False),
    ("TRAIL_12M_EBIT", ("EBIT 12M", "T12M EBIT"), ("EBIT (12 meses)", "Trailing 12M EBIT"), "fund", "money", "step", EQ, False),
    ("TRAIL_12M_EBITDA", ("EBITDA 12M", "T12M EBITDA"), ("EBITDA (12 meses)", "Trailing 12M EBITDA"), "fund", "money", "step", EQ, False),
    ("TRAIL_12M_NET_INC", ("Lucro 12M", "T12M Net Inc"), ("Lucro líquido (12 meses)", "Trailing 12M Net Income"), "fund", "money", "step", EQ, False),
    ("BOOK_VAL_PER_SH", ("VPA", "Book/Sh"), ("Valor patrimonial por ação", "Book Value per Share"), "fund", "px", "step", EQ, False),
    ("GROSS_MARGIN", ("Mg bruta", "Gross Mgn"), ("Margem bruta (12 meses)", "Gross Margin (12M)"), "fund", "pct", "step", EQ, False),
    ("OPER_MARGIN", ("Mg EBIT", "Oper Mgn"), ("Margem operacional (12 meses)", "Operating Margin (12M)"), "fund", "pct", "step", EQ, False),
    ("PROF_MARGIN", ("Mg líquida", "Profit Mgn"), ("Margem líquida (12 meses)", "Profit Margin (12M)"), "fund", "pct", "step", EQ, False),
    ("RETURN_COM_EQY", ("ROE", "ROE"), ("ROE (lucro 12 meses / patrimônio)", "Return on Common Equity (12M)"), "fund", "pct", "step", EQ, False),
    ("NET_DEBT", ("Dív líquida", "Net Debt"), ("Dívida líquida", "Net Debt"), "fund", "money", "step", EQ, False),
    ("NET_DEBT_TO_EBITDA", ("DL/EBITDA", "ND/EBITDA"), ("Dívida líquida / EBITDA (12 meses)", "Net Debt/EBITDA (12M)"), "fund", "x", "step", EQ, False),
    ("BE051", ("BEst P/E", "BEst P/E"), ("BEst P/L (consenso)", "BEst P/E Ratio"), "est", "x", "daily", EQ, False),
    ("BE008", ("BEst EPS", "BEst EPS"), ("BEst LPA (consenso)", "BEst EPS"), "est", "px", "step", EQ, False),
    ("BEST_SALES", ("BEst Sales", "BEst Sales"), ("BEst receita (consenso)", "BEst Sales"), "est", "money", "step", EQ, False),
    ("BE055", ("BEst P/S", "BEst P/S"), ("BEst P/Vendas (consenso)", "BEst P/S"), "est", "x", "daily", EQ, False),
    # Projected EV/EBITDA and P/B (PBQuant equity relative value, 2026-12-12): no free consensus has EBITDA or book
    # estimates, so both are models built from the series above (derived_forward; method in every answer).
    ("BEST_EV_TO_EBITDA", ("EV/EBITDA proj.", "Fwd EV/EBITDA"), ("EV/EBITDA projetado (modelo: margem EBITDA 12M × receita de consenso)",
                                                                 "Forward EV/EBITDA (model: 12M EBITDA margin × consensus sales)"), "est", "x", "daily", EQ, False),
    ("BEST_PX_BPS", ("P/VP proj.", "Fwd P/B"), ("P/VP projetado (modelo: VPA + LPA de consenso × retenção)",
                                                 "Forward P/B (model: book/share + consensus EPS × retention)"), "est", "x", "daily", EQ, False),
    ("BE090", ("BEst Target", "BEst Target"), ("BEst preço-alvo", "BEst Target Price"), "est", "px", "step", EQ, False),
    ("SHORT_INT", ("Short int", "Short Int"), ("Posição vendida (B3: saldo emprestado)", "Short Interest (B3: securities on loan)"), "own", "qty", "step", ("B3", "B3X", "US"), False),
    ("SHORT_INT_RATIO", ("Dias cobrir", "SI Ratio"), ("Dias para cobrir", "Short Interest Ratio (days to cover)"), "own", "x", "step", ("US",), False),
    ("LENDING_RATE", ("Tx aluguel", "Loan Rate"), ("Taxa média do tomador (empréstimo B3)", "Average borrower rate (B3 lending)"), "own", "pct", "step", ("B3", "B3X"), False),
    ("INSIDER_NET", ("Insiders líq", "Insider Net"), ("Compras − vendas de insiders no mês (valor)", "Insider buys − sells in the month (value)"), "own", "money", "flow", ("B3", "US"), False),
    ("NEWS_COUNT", ("Notícias", "News Count"), ("Notícias no dia (feed local)", "News articles of the day (local feed)"), "own", "n", "flow", ("B3", "B3X"), False),
]
GROUPS = {"price": ("Preço", "Price"), "valuation": ("Valuation", "Valuation"), "fund": ("Fundamentos", "Fundamentals"),
          "est": ("Estimativas", "Estimates"), "vol": ("Volatilidade", "Volatility"), "own": ("Fluxo e posição", "Ownership & flow")}
FIELDS = {f[0]: {"code": f[0], "short": list(f[1]), "name": list(f[2]), "group": f[3], "unit": f[4], "shape": f[5],
                 "kinds": f[6], "client": f[7]} for f in _F}
FROM_STATEMENTS = {"PE_RATIO", "EARN_YLD", "PX_TO_BOOK_RATIO", "PX_TO_SALES_RATIO", "EV_TO_T12M_EBIT", "EV_TO_T12M_EBITDA", "CUR_MKT_CAP",
                   "TRAIL_12M_EPS", "TRAIL_12M_NET_SALES", "TRAIL_12M_EBIT", "TRAIL_12M_EBITDA", "TRAIL_12M_NET_INC", "BOOK_VAL_PER_SH",
                   "GROSS_MARGIN", "OPER_MARGIN", "PROF_MARGIN", "RETURN_COM_EQY", "NET_DEBT", "NET_DEBT_TO_EBITDA"}
BENCH = {"B3": ["IBOV.IDX", "CDI.IDX", "USDBRL.FX", "BRENT.CMD"], "B3X": ["IBOV.IDX", "CDI.IDX", "USDBRL.FX"],
         "US": ["IDX_GSPC.YF", "IDX_IXIC.YF", "SPY.US", "IBOV.IDX"], "YF": ["IDX_GSPC.YF", "IDX_STOXX50E.YF", "EURUSD_X.YF"],
         "CRYPTO": ["BTC-USD.CRYPTO", "ETH-USD.CRYPTO", "IDX_GSPC.YF"], "PERP": ["BTC-USD.CRYPTO", "IDX_GSPC.YF"],
         "INDEX": ["IDX_GSPC.YF", "IBOV.IDX", "CDI.IDX", "USDBRL.FX"], "FX": ["DX-Y.NYB.YF", "USDBRL.FX", "EURUSD_X.YF"],
         "CMDTY": ["BRENT.CMD", "GOLD.CMD", "DX-Y.NYB.YF", "IDX_GSPC.YF"], "RATE": ["CDI.IDX", "IPCA.IDX", "IBOV.IDX"],
         "CIX": ["IBOV.IDX", "IDX_GSPC.YF"], "SERIES": []}


def kind_of(raw: str) -> tuple[str, str]:
    """(kind, canonical id) of a chart subject."""
    from . import markets
    s = urllib.parse.unquote(raw or "").strip().upper()
    if not s:
        raise LookupError(_both("informe um ativo", "provide a security"))
    if ":" in s:
        return "SERIES", s
    r = markets.route(s)
    if r is None:
        if s.startswith("^"):
            return "INDEX", s
        if s == fixtures.TICKER:
            return "B3X", s
        try:
            from .app import resolve
            return ("B3" if resolve(s).get("cd_cvm") else "B3X"), s
        except Exception:  # registry not reachable: the statement fields explain it when they are asked for
            return "B3", s
    if r.market == "YF":
        sym = r.symbol
        return ("INDEX" if sym.startswith("^") else "FX" if sym.endswith("=X") else "CMDTY" if sym.endswith("=F") else "YF"), r.id
    if r.market == "INDEX":
        return ("RATE" if r.id in ("CDI.IDX", "SELIC.IDX", "IPCA.IDX") else "INDEX"), r.id
    return r.market, r.id


def _source_of(code: str, kind: str) -> list[str]:
    if FIELDS[code]["client"]:
        return msg("calculado das barras do gráfico", "computed from the chart's bars")
    if code in FROM_STATEMENTS:
        if kind == "INDEX":
            return msg("carteira B3 × CVM (cálculo próprio)", "B3 portfolio × CVM (own calculation)")
        return (msg("CVM DFP/ITR, ponto no tempo (Yahoo enquanto carrega)", "CVM DFP/ITR, point in time (Yahoo while loading)") if kind == "B3"
                else msg("SEC XBRL, ponto no tempo (sem contato SEC: Yahoo)", "SEC XBRL, point in time (no SEC contact: Yahoo)") if kind == "US"
                else msg("Yahoo fundamentals-timeseries", "Yahoo fundamentals-timeseries"))
    return {"GARCH_VOL": msg("GARCH(1,1) próprio sobre os fechamentos", "own GARCH(1,1) on the closes"),
            "IMPVOL_30D": msg("B3: retratos locais da IV · EUA: índices Cboe", "B3: local IV snapshots · US: Cboe indices"),
            "EQY_DVD_YLD_12M": msg("proventos / preço", "dividends / price"),
            "SHORT_INT": msg("B3 empréstimos · FINRA", "B3 lending · FINRA"), "SHORT_INT_RATIO": msg("FINRA", "FINRA"),
            "LENDING_RATE": msg("B3 empréstimos", "B3 lending"), "INSIDER_NET": msg("CVM via brapi · SEC Form 4", "CVM via brapi · SEC Form 4"),
            "NEWS_COUNT": msg("feed local do NEWS (60 dias)", "local NEWS feed (60 days)")}.get(
                code, msg("consenso Yahoo + retratos locais", "Yahoo consensus + local snapshots"))


def fields_of(raw: str) -> dict:
    kind, sid = kind_of(raw)
    rows = []
    for code, f in FIELDS.items():
        if kind not in f["kinds"]:
            continue
        if kind == "INDEX" and code == "PE_RATIO" and _b3_index(sid) is None:
            continue  # only B3 index portfolios have free members and weights
        rows.append({k: f[k] for k in ("code", "short", "name", "group", "unit", "shape", "client")} | {"source": _source_of(code, kind)})
    return {"ticker": sid, "kind": kind, "fields": rows, "groups": {k: list(v) for k, v in GROUPS.items()},
            "benchmarks": [b for b in BENCH.get(kind, []) if b != sid], "intraday": kind not in ("RATE", "SERIES", "CIX")}


# ------------------------------------------------------------------ small helpers

class AsOf:
    """asof() over a list searched many times."""

    def __init__(self, rows: list[tuple[str, object]]):
        self.rows = sorted(rows, key=lambda r: r[0])
        self.keys = [r[0] for r in self.rows]

    def __call__(self, day: str):
        i = bisect_right(self.keys, day)
        return self.rows[i - 1][1] if i else None


def _pts(rows) -> list[dict]:
    return [{"date": d, "value": v} for d, v in rows if v is not None][-MAX_POINTS:]


def _prices(sid: str, start: str) -> dict:
    """{bars: [(date, close in today's shares)], currency, source, dividends, splits} from the chart's own price answer."""
    from .app import h_prices
    years = max(1, int((_today() - date.fromisoformat(start)).days / 365.25) + 2)
    d = h_prices({"years": str(years)}, sid)
    bars = [(b["date"], b["close"] / (b.get("split_adj") or 1.0)) for b in d["bars"] if b.get("close")]
    splits, prev = [], None
    for b in d["bars"]:
        f = b.get("split_adj") or 1.0
        if prev is not None and abs(prev / f - 1) > 1e-9:
            splits.append((b["date"], prev / f))
        prev = f
    ev = [(e["date"], float(e["factor"])) for e in d.get("share_events") or []]
    return {"bars": bars, "currency": d["security"].get("currency"), "source": " + ".join(d.get("sources") or []),
            "dividends": d.get("dividends") or [], "splits": splits, "share_events": ev, "ingested": d.get("ingested_at")}


def _b3_prices(sid: str, start: str) -> dict:
    """_prices, with Yahoo's split-adjusted closes before the first local bar (a clean install has ~3 months of brapi)."""
    from .sources import yahoo
    p = _prices(sid, start)
    first = p["bars"][0][0] if p["bars"] else "9999"
    if first > _day(start, 10) and config.MODE != "fixtures":
        try:
            h = yahoo.history(f"{sid}.SA", date.fromisoformat(start))
            older = [(b[0], b[4]) for b in h["bars"] if b[0] < first]
            if older:
                p["bars"] = older + p["bars"]
                p["source"] = " + ".join(x for x in (p["source"], f"{yahoo.LABEL} < {first}") if x)
                p["currency"] = p["currency"] or "BRL"
        except (SourceError, LookupError, ValueError):
            pass
    return p


def fx_asof(src: str | None, dst: str | None, start: str):
    """day -> units of dst per unit of src (None when unknown); raises LookupError when no history is free."""
    if not src or not dst or src == dst:
        return lambda day: 1.0
    from .app import h_prices
    from .sources import yahoo
    years = str(max(1, int((_today() - date.fromisoformat(start)).days / 365.25) + 2))

    def brl(ccy):
        if ccy == "BRL":
            return lambda day: 1.0
        d = h_prices({"years": years}, f"{ccy}BRL.FX")
        return AsOf([(b["date"], b["close"]) for b in d["bars"] if b.get("close")])
    if {src, dst} <= {"BRL", "USD", "EUR"}:
        a, b = brl(src), brl(dst)
        return lambda day: (a(day) / b(day)) if a(day) and b(day) else None
    h = yahoo.history(f"{src}{dst}=X", date.fromisoformat(start))
    rows = AsOf([(b[0], b[4]) for b in h["bars"]])
    if not rows.rows:
        raise LookupError(_both(f"sem histórico de câmbio {src}/{dst}", f"no {src}/{dst} FX history"))
    return rows


# ------------------------------------------------------------------ statement snapshots: one row per date something became known

# a snapshot: {avail, end, revenue, gross, ebit, ebitda, ni, equity, net_debt, minorities, shares (today's basis), eps, currency}

def _latest_by(rows: list[dict], day: str) -> dict[tuple[str, str], dict]:
    """{(doc, dt_refer): row} with the highest version received by day."""
    out: dict[tuple[str, str], dict] = {}
    for r in rows:
        if r["avail"] <= day:
            k = (r["doc"], r["end"])
            if k not in out or r["versao"] > out[k]["versao"]:
                out[k] = r
    return out


FLOWS = ("revenue", "gross", "ebit", "ebitda", "ni")


def ttm_from(filings: list[dict], day: str) -> dict | None:
    """12-month view of the CVM filings known on `day`: each filing is {doc: ITR|DFP, end, versao, avail, cur: fields,
    prior: fields of the same year to date a year earlier (ITR), start}. Pure."""
    lv = sorted(_latest_by(filings, day).values(), key=lambda r: r["end"])
    if not lv:
        return None
    p = lv[-1]
    out = {"end": p["end"], "doc": p["doc"], "avail": p["avail"]}
    for k in ("equity", "net_debt", "minorities", "shares"):
        out[k] = p["cur"].get(k)
    if p["doc"] == "DFP":
        out.update({k: p["cur"].get(k) for k in FLOWS})
        return out
    fy = next((r for r in reversed(lv) if r["doc"] == "DFP" and r["end"] < p["end"]
               and (date.fromisoformat(p["end"]) - date.fromisoformat(r["end"])).days <= 300), None)
    for k in FLOWS:
        a, b, c = p["cur"].get(k), (fy["cur"] if fy else {}).get(k), (p.get("prior") or {}).get(k)
        out[k] = a + b - c if None not in (a, b, c) else None
    if fy:
        out["avail"] = max(p["avail"], fy["avail"])
    return out


def parent_income(dre: dict, f: dict) -> float | None:
    """Income of the parent's holders; the period's total when the filer left the split blank (parent 0 and minorities 0
    under a non-zero total: TAEE ITR Sep-2026). Pure."""
    if f.get("ni") == 0 and f.get("ni_total"):
        code = next((c for c in dre if c.count(".") == 1 and "consolidado do per" in (dre[c][1] or "").lower()), None)
        if code and not any(v[0] for c, v in dre.items() if c.startswith(code + ".")):
            return f["ni_total"]
    return f.get("ni")


def _cvm_filings(cd: str) -> list[dict]:
    from . import dcf
    heads = store.rows("SELECT doc, dt_refer, versao, MAX(available_at) AS av FROM fundamental_fact WHERE cd_cvm=? "
                       "GROUP BY doc, dt_refer, versao", (cd,))
    out = []
    for h in heads:
        if not h["av"]:
            continue  # no receipt date: not usable as of a date
        rows = dcf._br_rows(cd, h["doc"], h["dt_refer"], h["versao"])

        def flds(ordem, rows=rows):
            st = dcf.fact_set(rows, ordem)
            f = dcf.br_fields(st)
            f["ni"] = parent_income(st.get("DRE") or {}, f)
            gross = (st.get("DRE") or {}).get("3.03")
            f["gross"] = gross[0] if gross and f.get("layout") != "bank" and "bruto" in dcf._norm(gross[1]) else None
            f["ebitda"] = f["ebit"] + f["da"] if f.get("ebit") is not None and f.get("da") is not None else None
            return f
        out.append({"doc": h["doc"], "end": h["dt_refer"], "versao": int(h["versao"]), "avail": h["av"][:10],
                    "cur": flds("ÚLTIMO"), "prior": flds("PENÚLTIMO") if h["doc"] == "ITR" else None,
                    "eps": dcf.eps_shares(rows)})
    return out


def _capital(cnpj: str, doc: str, year: int) -> dict[str, dict]:
    """{"dt_refer|versao": {total, treasury}} of one company in a year's composição do capital table (cached)."""
    from . import dcf
    from .sources import cvm

    def read():
        out: dict[str, dict] = {}
        path, _ = cvm._doc_zip(doc, year)
        with zipfile.ZipFile(path) as z:
            member = next((n for n in z.namelist() if "composicao_capital" in n), None)
            if member:
                with z.open(member) as fh:
                    for r in cvm._reader(fh):
                        if (r.get("CNPJ_CIA") or "").strip() == cnpj:
                            out[f"{r.get('DT_REFER')}|{int(r.get('VERSAO') or 1)}"] = {
                                "total": dcf._num(r.get("QT_ACAO_TOTAL_CAP_INTEGR")), "treasury": dcf._num(r.get("QT_ACAO_TOTAL_TESOURO")) or 0.0}
        return out
    data, _, _ = kvcache.cached(f"chart:cap:{cnpj}:{doc}:{year}", 7 * 86400, read)
    return data


_mem: dict = {}
_jobs: dict[str, dict] = {}
_jobs_lock = threading.Lock()


def _need_cvm(cd: str, years: list[int]) -> list[tuple[str, int]]:
    have = {(r["doc"], r["year"]) for r in store.rows("SELECT doc, year FROM fact_loaded WHERE cd_cvm=?", (cd,))}
    want = [(d, y) for y in sorted(years, reverse=True) for d in ("ITR", "DFP")]
    return [w for w in want if w not in have]


def load_cvm(cd: str, years: list[int]) -> dict | None:
    """Progress of the background load of a company's statements ({done, total, error, years}); None when all there."""
    need = _need_cvm(cd, years)
    with _jobs_lock:
        job = _jobs.get(cd)
        if job and not job["finished"]:
            return dict(job)
        if not need:
            return None
        if job and job["finished"] and job["years"] == tuple(years) and time.time() - job["at"] < 1800:
            return None  # just tried: what is missing is not published (a DFP of this year) or failed; job["error"] says it
        job = _jobs[cd] = {"done": 0, "total": len(need), "error": None, "finished": False, "years": tuple(years), "at": time.time()}

    def work():
        from .sources import cvm
        for doc, y in need:
            try:
                cvm.load_facts(cd, doc, y)
            except Exception as e:  # a year not published yet, or a download that failed: the others still count
                if y < _today().year:
                    job["error"] = f"{doc} {y}: {e}"[:200]
            job["done"] += 1
        job["finished"], job["at"] = True, time.time()
        store.close()
    threading.Thread(target=work, daemon=True, name=f"chart-cvm-{cd}").start()
    return dict(job)


def _unit_shares(sid: str) -> float:
    """Shares in one unit (TAEE11 = 3); 1 for a share class."""
    from . import pitshares
    if pitshares.kind_of_ticker(sid) != "UNIT":
        return 1.0
    pitshares.db()
    q = "SELECT unit_on, unit_pn FROM pit_listing WHERE ticker=? AND kind='UNIT' ORDER BY year DESC LIMIT 1"
    row = store.one(q, (sid,))
    if row is None:
        pitshares._load_fca(_today().year, [])
        row = store.one(q, (sid,)) or {}
    n = (row.get("unit_on") or 0) + (row.get("unit_pn") or 0)
    if not n:
        raise LookupError(_both(f"{sid}: composição da unit não encontrada no FCA da CVM", f"{sid}: unit composition not found in CVM's FCA"))
    return float(n)


def cvm_snaps(sid: str, years: list[int]) -> tuple[list[dict], dict | None]:
    """(snapshots of a B3 company from the facts already stored, progress of the load)."""
    from . import dcf
    from .app import resolve
    from .sources import cvm
    sec = resolve(sid)
    if not sec.get("cd_cvm"):
        raise LookupError(_both(f"{sid} não é companhia registrada na CVM: sem demonstrações", f"{sid} is not a CVM-registered company: no statements"))
    cd = cvm._norm_cvm(sec["cd_cvm"])
    job = load_cvm(cd, years)
    n = (store.one("SELECT COUNT(*) AS n FROM fact_loaded WHERE cd_cvm=?", (cd,)) or {}).get("n")
    key = ("cvm", cd)
    hit = _mem.get(key)
    if hit and hit[0] == n and time.time() - hit[2] < SNAP_TTL:
        filings = hit[1]
    else:
        filings = _cvm_filings(cd)
        cnpj = sec.get("cnpj") or (cvm.company(cd) or {}).get("cnpj")
        for f in filings:
            f["cur"]["shares"] = None
            y = int(f["end"][:4])
            if not cnpj or y < 2020:
                continue
            try:
                cap = _capital(cnpj, f["doc"], y)
            except (SourceError, OSError, zipfile.BadZipFile):
                continue
            c = cap.get(f"{f['end']}|{f['versao']}")
            if c and c["total"]:
                f["cur"]["shares"] = c["total"] - (c["treasury"] or 0)
                f["how"] = dcf.eps_scale(f["cur"]["shares"], f["eps"])
        scale_shares(filings)
        _mem[key] = (n, filings, time.time())
    return filings, job


def scale_shares(filings: list[dict]) -> None:
    """Puts the share counts of the filings in units (many filers report thousands, some alternate): the count the filing's
    own EPS implies decides; without it, the counts of the other filings (a count about 1/1000 of them is in thousands);
    failing that, a book value above R$ 5 000 per share. Pure (in place)."""
    sure = [f["cur"]["shares"] * f["how"][0] for f in filings if f["cur"].get("shares") and f.get("how") and f["how"][1]]
    for f in filings:
        n = f["cur"].get("shares")
        if not n:
            continue
        k, why = f.get("how") or (1.0, None)
        if not why:
            k = 1.0
            if any(0.4 < n * 1000 / o < 2.5 for o in sure):
                k = 1000.0
            elif not sure and (f["cur"].get("equity") or 0) / n > 5000:
                k = 1000.0
        f["cur"]["shares"] = n * k


def snaps_of_filings(filings: list[dict], events: list[tuple[str, float]], currency: str = "BRL") -> list[dict]:
    """One snapshot per date something was received, oldest first. Share counts are put on today's basis by the share
    events after the filing's date; a filing without a count keeps the last known one."""
    out, shares = [], None
    for day in sorted({f["avail"] for f in filings}):
        s = ttm_from(filings, day)
        if not s:
            continue
        if s.get("shares"):
            f = 1.0
            for d, k in events:
                if d >= s["end"] and k:
                    f *= k
            shares = s["shares"] * f
        s = {**s, "shares": shares, "avail": day, "currency": currency}
        s["eps"] = s["ni"] / shares if s.get("ni") is not None and shares else None
        out.append(s)
    return out


# ---- SEC

def _span(f) -> int:
    return (date.fromisoformat(f["end"]) - date.fromisoformat(f["start"])).days


def ttm_facts(facts: list[dict], day: str) -> tuple[float, str] | None:
    """(12-month value, period end) of a flow concept from the SEC facts filed by `day`. Pure."""
    fs = [f for f in facts if f.get("start") and f.get("filed") and f["filed"][:10] <= day and f.get("form") in SEC_FORMS]
    if not fs:
        return None
    end = max(f["end"] for f in fs)
    latest = lambda xs: max(xs, key=lambda f: f["filed"]) if xs else None  # noqa: E731
    at = [f for f in fs if f["end"] == end]
    fy = latest([f for f in at if 350 <= _span(f) <= 380])
    if fy:
        return float(fy["val"]), end
    cur = max((f for f in at if _span(f) <= 290), key=lambda f: (_span(f), f["filed"]), default=None)
    if not cur:
        return None
    before = _day(cur["start"], -1)
    near = lambda a, b, n: abs((date.fromisoformat(a) - date.fromisoformat(b)).days) <= n  # noqa: E731
    annual = latest([f for f in fs if 350 <= _span(f) <= 380 and near(f["end"], before, 7)])
    prior = latest([f for f in fs if near(f["end"], _day(end, -365), 10) and abs(_span(f) - _span(cur)) <= 10])
    if annual and prior:
        return float(cur["val"]) + float(annual["val"]) - float(prior["val"]), end
    q = sorted({f["end"]: f for f in sorted(fs, key=lambda f: f["filed"]) if 80 <= _span(f) <= 100}.values(), key=lambda f: f["end"])[-4:]
    if len(q) == 4 and q[-1]["end"] == end and 260 <= (date.fromisoformat(end) - date.fromisoformat(q[0]["end"])).days <= 285:
        return sum(float(f["val"]) for f in q), end
    return None


def inst_facts(facts: list[dict], day: str) -> tuple[float, str, str] | None:
    """(value, period end, filed) of the newest instant (or average) known on `day`."""
    fs = [f for f in facts if f.get("filed") and f["filed"][:10] <= day and f.get("form") in SEC_FORMS]
    if not fs:
        return None
    f = max(fs, key=lambda x: (x["end"], x["filed"]))
    return float(f["val"]), f["end"], f["filed"][:10]


SEC_FORMS = ("10-K", "10-K/A", "10-Q", "10-Q/A", "20-F", "40-F")
SEC_FLOW = {"revenue": ["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet",
                        "RevenueFromContractWithCustomerIncludingAssessedTax"],
            "gross": ["GrossProfit"], "ebit": ["OperatingIncomeLoss"], "ni": ["NetIncomeLoss"],
            "da": ["DepreciationDepletionAndAmortization", "DepreciationAmortizationAndAccretionNet", "DepreciationAndAmortization"]}
SEC_INST = {"equity": ["StockholdersEquity"], "cash": ["CashAndCashEquivalentsAtCarryingValue"],
            "stfi": ["MarketableSecuritiesCurrent", "ShortTermInvestments"], "ltd": ["LongTermDebtNoncurrent", "LongTermDebt"],
            "std": ["LongTermDebtCurrent", "DebtCurrent"], "cp": ["CommercialPaper", "ShortTermBorrowings"]}


def sec_snaps(gaap: dict, splits: list[tuple[str, float]], since: str) -> list[dict]:
    """Snapshots from a companyfacts us-gaap tree: one per 10-K / 10-Q filing date from `since`. Pure."""
    def unit(concept, u):
        return ((gaap.get(concept) or {}).get("units") or {}).get(u) or []
    days = sorted({f["filed"][:10] for c in ("NetIncomeLoss", "Assets", "StockholdersEquity") for f in unit(c, "USD")
                   if f.get("filed") and f.get("form") in SEC_FORMS and f["filed"][:10] >= since})
    out = []
    for day in days:
        s: dict = {"avail": day, "currency": "USD"}
        ends = []
        for k, concepts in SEC_FLOW.items():
            got = [g for g in (ttm_facts(unit(c, "USD"), day) for c in concepts) if g]
            best = max(got, key=lambda g: g[1], default=None)
            s[k], e = (best[0], best[1]) if best else (None, None)
            if e:
                ends.append(e)
        if not ends:
            continue
        s["end"] = max(ends)
        inst = {}
        for k, concepts in SEC_INST.items():
            got = [g for g in (inst_facts(unit(c, "USD"), day) for c in concepts) if g and g[1] >= _day(s["end"], -200)]
            inst[k] = max(got, key=lambda g: g[1])[0] if got else None
        s["equity"] = inst["equity"]
        debt = [x for x in (inst["ltd"], inst["std"], inst["cp"]) if x is not None]
        s["net_debt"] = sum(debt) - (inst["cash"] or 0) - (inst["stfi"] or 0) if debt and inst["cash"] is not None else None
        s["ebitda"] = s["ebit"] + s["da"] if s.get("ebit") is not None and s.get("da") is not None else None
        sh = inst_facts(unit("WeightedAverageNumberOfDilutedSharesOutstanding", "shares"), day)
        if sh:
            f = 1.0
            for d, k in splits:
                if d > sh[2]:
                    f *= k
            s["shares"] = sh[0] * f
        else:
            s["shares"] = None
        s["eps"] = s["ni"] / s["shares"] if s.get("ni") is not None and s["shares"] else None
        out.append(s)
    return out


# ---- Yahoo

YT = ("trailingDilutedEPS", "trailingTotalRevenue", "trailingGrossProfit", "trailingOperatingIncome", "trailingEBIT", "trailingEBITDA",
      "trailingNetIncomeCommonStockholders", "quarterlyTotalRevenue", "quarterlyGrossProfit", "quarterlyOperatingIncome",
      "quarterlyEBITDA", "quarterlyNetIncomeCommonStockholders", "annualTotalRevenue", "annualGrossProfit", "annualOperatingIncome",
      "annualEBITDA", "annualNetIncomeCommonStockholders", "annualDilutedEPS", "quarterlyStockholdersEquity", "annualStockholdersEquity",
      "quarterlyOrdinarySharesNumber", "annualOrdinarySharesNumber", "quarterlyNetDebt", "annualNetDebt",
      "quarterlyTotalDebt", "annualTotalDebt", "quarterlyCashCashEquivalentsAndShortTermInvestments",
      "annualCashCashEquivalentsAndShortTermInvestments", "trailingForwardPeRatio", "trailingPeRatio")


def timeseries(symbol: str, types: tuple[str, ...] = YT) -> tuple[dict, str, bool]:
    """Yahoo's keyless fundamentals-timeseries: {type: [[asOfDate, value, currency]]}, ingested_at, stale."""
    from .sources import yahoo

    def fetch():
        q = urllib.parse.urlencode({"symbol": symbol, "type": ",".join(types), "period1": 1262304000,
                                    "period2": int(time.time()) + 86400})
        url = f"https://query2.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/{urllib.parse.quote(symbol, safe='')}?{q}"
        return parse_timeseries(net.get_json(url, yahoo.SOURCE, headers=yahoo._headers()))
    return kvcache.cached(f"chart:yts:{symbol.upper()}", TS_TTL, fetch)


def parse_timeseries(d: dict) -> dict:
    out: dict[str, list] = {}
    for r in ((d or {}).get("timeseries") or {}).get("result") or []:
        for t in (r.get("meta") or {}).get("type") or []:
            rows = [[x["asOfDate"], float(x["reportedValue"]["raw"]), x.get("currencyCode")]
                    for x in r.get(t) or [] if x and x.get("asOfDate") and (x.get("reportedValue") or {}).get("raw") is not None]
            if rows:
                out[t] = sorted(rows)
    return out


def yahoo_snaps(ts: dict, released: dict[str, str]) -> list[dict]:
    """Snapshots from a timeseries answer: 12-month flows = Yahoo's trailing value, else the fiscal year, else four
    quarters. `released`: {period end: date Yahoo says it was reported}; without one the period end + an assumed lag.
    Pure."""
    def rows(t):
        return {r[0]: (r[1], r[2]) for r in ts.get(t) or []}

    def flow(name):
        out = dict(rows(f"annual{name}"))
        q = sorted(rows(f"quarterly{name}").items())
        for i in range(3, len(q)):
            e, w = q[i][0], q[i - 3:i + 1]
            if 260 <= (date.fromisoformat(e) - date.fromisoformat(w[0][0])).days <= 285:
                out.setdefault(e, (sum(x[1][0] for x in w), w[-1][1][1]))
        out.update(rows(f"trailing{name}"))
        return out

    def inst(name):
        return {**rows(f"annual{name}"), **rows(f"quarterly{name}")}
    fl = {"revenue": flow("TotalRevenue"), "gross": flow("GrossProfit"), "ebit": flow("OperatingIncome"), "ebitda": flow("EBITDA"),
          "ni": flow("NetIncomeCommonStockholders"), "eps": {**rows("annualDilutedEPS"), **rows("trailingDilutedEPS")}}
    ins = {"equity": inst("StockholdersEquity"), "shares": inst("OrdinarySharesNumber"), "net_debt": inst("NetDebt"),
           "debt": inst("TotalDebt"), "cash": inst("CashCashEquivalentsAndShortTermInvestments")}
    annual_ends = set(rows("annualTotalRevenue")) | set(rows("annualDilutedEPS"))
    out = []
    for end in sorted(set().union(*fl.values(), *ins.values())):
        rel = next((v for k, v in released.items() if abs((date.fromisoformat(k) - date.fromisoformat(end)).days) <= 10), None)
        s = {"end": end, "avail": rel or _day(end, ASSUMED_LAG["y" if end in annual_ends else "q"]), "assumed": rel is None}
        ccy = None
        for k, m in fl.items():
            s[k] = m[end][0] if end in m else None
            ccy = ccy or (m[end][1] if end in m else None)
        for k, m in ins.items():
            got = AsOf([(d, v) for d, v in m.items() if d >= _day(end, -200)])(end)
            s[k] = got[0] if got else None
            ccy = ccy or (got[1] if got else None)
        if s["net_debt"] is None and s["debt"] is not None and s["cash"] is not None:
            s["net_debt"] = s["debt"] - s["cash"]
        s["currency"], s["minorities"] = ccy, None
        if s["eps"] is None and s["ni"] is not None and s["shares"]:
            s["eps"] = s["ni"] / s["shares"]
        out.append(s)
    out.sort(key=lambda s: (s["avail"], s["end"]))
    return out


def _carry(snaps: list[dict]) -> list[dict]:
    """Each missing item keeps its last known value (a quarter Yahoo gives an EPS but no balance sheet for), at most 400
    days old."""
    out, last = [], {}
    for s in snaps:
        s = dict(s)
        for k in ("revenue", "gross", "ebit", "ebitda", "ni", "eps", "equity", "net_debt", "minorities", "shares"):
            if s.get(k) is not None:
                last[k] = (s["end"], s[k])
            elif k in last and last[k][0] >= _day(s["end"], -400):
                s[k] = last[k][1]
        out.append(s)
    return out


# ------------------------------------------------------------------ fields on snapshots

def ratio_points(code: str, snaps: list[dict], bars: list[tuple[str, float]], fx, unit: float = 1.0) -> list[tuple[str, float | None]]:
    """(date, value) of a statement field. Daily fields: each close with the snapshot known the day before; step fields: one
    point per snapshot (the session after it was known). `fx(day)`: statement currency -> price currency; `unit`: shares in
    the security quoted (units). Pure."""
    def step(s, day):
        def f(a, b, k=1.0):
            return a / b * k if a is not None and b else None
        r = fx(day)
        per = lambda x: x * r * unit if x is not None and r else None  # noqa: E731
        return {"TRAIL_12M_EPS": lambda: per(s.get("eps")), "BOOK_VAL_PER_SH": lambda: per(f(s.get("equity"), s.get("shares"))),
                "TRAIL_12M_NET_SALES": lambda: s.get("revenue"), "TRAIL_12M_EBIT": lambda: s.get("ebit"),
                "TRAIL_12M_EBITDA": lambda: s.get("ebitda"), "TRAIL_12M_NET_INC": lambda: s.get("ni"), "NET_DEBT": lambda: s.get("net_debt"),
                "GROSS_MARGIN": lambda: f(s.get("gross"), s.get("revenue"), 100), "OPER_MARGIN": lambda: f(s.get("ebit"), s.get("revenue"), 100),
                "PROF_MARGIN": lambda: f(s.get("ni"), s.get("revenue"), 100),
                "RETURN_COM_EQY": lambda: f(s.get("ni"), s.get("equity"), 100) if (s.get("equity") or 0) > 0 else None,
                "NET_DEBT_TO_EBITDA": lambda: f(s.get("net_debt"), s.get("ebitda")) if (s.get("ebitda") or 0) > 0 else None}[code]()
    if FIELDS[code]["shape"] == "step":
        out: dict[str, float | None] = {}
        for s in snaps:
            v = step(s, s["avail"])
            if v is not None:
                out[s["avail"]] = v
        return sorted(out.items())
    known = AsOf([(s["avail"], s) for s in snaps])
    rows: list[tuple[str, float | None]] = []
    for day, close in bars:
        s = known(_day(day, -1))  # received on D (often after the close): known from D+1
        if not s:
            continue
        r = fx(day)
        sh = s.get("shares")
        px = close / unit / r if r else None   # the price in the statement's currency, per share
        v = None
        if px is not None:
            if code in ("PE_RATIO", "EARN_YLD"):
                e = s.get("eps")
                v = None if e is None else (px / e if e > 0 else None) if code == "PE_RATIO" else e / px * 100
            elif code == "PX_TO_BOOK_RATIO":
                v = px / (s["equity"] / sh) if sh and (s.get("equity") or 0) > 0 else None
            elif code == "PX_TO_SALES_RATIO":
                v = px / (s["revenue"] / sh) if sh and (s.get("revenue") or 0) > 0 else None
            elif code == "CUR_MKT_CAP":
                v = px * sh * r if sh else None
            elif code in ("EV_TO_T12M_EBIT", "EV_TO_T12M_EBITDA"):
                base = s.get("ebit" if code == "EV_TO_T12M_EBIT" else "ebitda")
                v = ((px * sh + s["net_debt"] + (s.get("minorities") or 0)) / base
                     if sh and base and base > 0 and s.get("net_debt") is not None else None)
        rows.append((day, v))
    return [(d, v) for d, v in rows if v is not None]


def _released(symbol: str) -> dict[str, str]:
    """{period end: reported date} of the last quarters, from the consensus answer EEG caches."""
    from . import ee, eeg
    from .sources import yahoo
    try:
        res, fetched, _ = yahoo.summary_cached(symbol, ee.MODULES)
        return {a["end"]: a["reported"] for a in eeg.parse(res, fetched)["actuals"] if a.get("reported")}
    except (SourceError, LookupError, ValueError):
        return {}


def statement_field(code: str, kind: str, sid: str, start: str) -> dict:
    from . import eeg
    from .sources import yahoo
    start = max(start, _day(_today().isoformat(), -int(365.25 * MAX_FUND_YEARS)))  # one CVM zip is ~20 MB a year
    years = list(range(max(2011, int(start[:4]) - 2), _today().year + 1))
    note, loading, pit, unit = None, None, True, 1.0
    src, snaps, ingested = "", [], None
    if kind == "B3":
        filings, job = cvm_snaps(sid, years)
        unit = _unit_shares(sid)
        px = _b3_prices(sid, start)
        snaps = snaps_of_filings(filings, px["share_events"])
        src = "CVM DFP/ITR (DT_RECEB)"
        if job and not job["finished"]:
            loading = {"done": job["done"], "total": job["total"]}
        have = [s for s in snaps if s.get("revenue") is not None or s.get("ni") is not None]
        if loading and len(have) < 4:
            snaps = []  # too little read so far: Yahoo below, until the statements are in
        elif loading:
            note = msg(f"lendo demonstrações da CVM: {loading['done']}/{loading['total']}", f"reading CVM statements: {loading['done']}/{loading['total']}")
    else:
        px = _prices(sid, start)
        if kind == "US" and config.SEC_USER_AGENT and config.MODE != "fixtures":
            from .sources import edgar
            try:
                row = edgar.lookup(sid.removesuffix(".US"))
                if row:
                    facts, meta = edgar.companyfacts(int(row["cik"]))
                    snaps = sec_snaps((facts.get("facts") or {}).get("us-gaap") or {}, px["splits"], _day(start, -500))
                    src, ingested = "SEC EDGAR XBRL", meta.get("fetched_at")
            except (SourceError, LookupError, ValueError, OSError) as e:
                note = msg(f"SEC indisponível ({e}): Yahoo", f"SEC unavailable ({e}): Yahoo")
    if not snaps:
        symbol, _, _ = eeg.yahoo_symbol(sid)
        ts, ingested, _ = timeseries(symbol)
        snaps = _carry(yahoo_snaps(ts, _released(symbol)))
        src, pit = f"{yahoo.LABEL} fundamentals-timeseries", False
        more = (msg("CVM ainda carregando: datas supostas (fim do período + 45/75 dias) onde o Yahoo não diz a divulgação",
                    "CVM still loading: assumed dates (period end + 45/75 days) where Yahoo gives no release date") if kind == "B3" else
                msg("datas supostas (fim do período + 45/75 dias) onde o Yahoo não diz a divulgação" + ("; com contato SEC em SOURCES: SEC, ponto no tempo" if kind == "US" else ""),
                    "assumed dates (period end + 45/75 days) where Yahoo gives no release date" + ("; with a SEC contact in SOURCES: SEC, point in time" if kind == "US" else "")))
        note = msg("; ".join(x for x in ((note or ["", ""])[0], more[0]) if x), "; ".join(x for x in ((note or ["", ""])[1], more[1]) if x))
        if loading and not snaps:
            return _out(code, sid, [], src, loading=loading, note=note)
    snaps = _carry(snaps)
    ccy = next((s["currency"] for s in snaps if s.get("currency")), None)
    shape, u = FIELDS[code]["shape"], FIELDS[code]["unit"]
    fx = fx_asof(ccy, px["currency"], _day(start, -400)) if ccy and px["currency"] and ccy != px["currency"] else (lambda d: 1.0)
    if ccy and px["currency"] and ccy != px["currency"]:
        note = msg("; ".join(x for x in ((note or ["", ""])[0], f"demonstrações em {ccy}, convertidas pelo câmbio de cada dia") if x),
                   "; ".join(x for x in ((note or ["", ""])[1], f"statements in {ccy}, converted at each day's FX") if x))
    rows = ratio_points(code, snaps, [b for b in px["bars"] if b[0] >= start] if shape == "daily" else [], fx, unit)
    if not rows and not loading:
        raise LookupError(_both(f"{sid}: sem dados para {FIELDS[code]['name'][0]} ({src})", f"{sid}: no data for {FIELDS[code]['name'][1]} ({src})"))
    out_ccy = px["currency"] if u in ("px",) or code == "CUR_MKT_CAP" else ccy if u == "money" else None
    meth = (msg("12 meses = acumulado do ano + exercício anterior − mesmo período do ano anterior; cada entrega vale a partir do dia seguinte ao recebimento",
                "12 months = year to date + last fiscal year − same period a year earlier; each filing counts from the day after it was received")
            if pit else msg("12 meses do Yahoo (trailing, anual ou 4 trimestres)", "Yahoo 12 months (trailing, annual or 4 quarters)"))
    return _out(code, sid, rows, f"{src} + {px['source']}" if shape == "daily" else src, currency=out_ccy, method=meth, pit=pit, note=note,
                ingested=ingested or px["ingested"], loading=loading)


def _out(code: str, sid: str, rows, source: str, *, currency=None, method=None, pit=None, note=None, ingested=None, loading=None,
         tenors=None, tenor=None, shape=None) -> dict:
    f = FIELDS[code]
    return {"ticker": sid, "field": code, "name": f["name"], "short": f["short"], "unit": f["unit"], "shape": shape or f["shape"],
            "points": _pts(rows), "currency": currency, "source": source, "method": method, "pit": pit, "note": note,
            "ingested_at": ingested or now_iso(), "loading": loading, "tenors": tenors, "tenor": tenor}


# ------------------------------------------------------------------ B3 index P/E

def _b3_index(sid: str) -> str | None:
    from . import members
    base = sid.removesuffix(".IDX").lstrip("^")
    base = {"BVSP": "IBOV"}.get(base, base)
    codes = getattr(members, "INDEXES", {})
    return base if base in codes else None


def harmonic_pe(rows: list[tuple[float, float | None]]) -> tuple[float | None, float]:
    """(weighted harmonic P/E = 1 / Σ w·E/P, share of the weight with a value) from [(weight, earnings yield)]. Pure."""
    tot = sum(w for w, _ in rows)
    ok = [(w, e) for w, e in rows if e is not None]
    cov = sum(w for w, _ in ok) / tot if tot else 0.0
    ey = sum(w * e for w, e in ok) / sum(w for w, _ in ok) if ok else 0.0
    return (1 / ey if ey > 0 else None), cov


MIN_COVERAGE = 0.5


def index_pe(sid: str, start: str) -> dict:
    """P/E of a B3 index: today's portfolio weights, each member's earnings yield of the week from the local point-in-time
    tables (pitshares) and the closes already in price_bar (no download): weeks where less than half of the weight has both
    are left out."""
    from . import members, pitshares
    code = _b3_index(sid)
    if not code:
        raise LookupError(_both(f"{sid}: sem composição gratuita para o P/L do índice", f"{sid}: no free portfolio for the index P/E"))
    w = members.weights(code)
    book = pitshares.pit()
    if not book.fund:
        raise LookupError(_both("P/L do índice exige as tabelas ponto-no-tempo da CVM: abra PITU uma vez para carregá-las",
                                "the index P/E needs CVM's point-in-time tables: open PITU once to load them"))
    cot = pitshares.cotahist_source()
    tickers = sorted({t for x in w if (cd := book.cd_of(x)) for t in (x, *(e["ticker"] for e in book.by_cd.get(cd, [])))})
    closes: dict[str, AsOf] = {}
    for t in tickers:
        rows = store.rows("SELECT date, close, source FROM price_bar WHERE ticker=? AND date>=? AND close IS NOT NULL ORDER BY date",
                          (t, _day(start, -15)))
        if rows:
            closes[t] = AsOf([(r["date"], (r["date"], r["close"], r["source"] == cot)) for r in rows])
    days, d = [], date.fromisoformat(start)
    while d <= _today():
        days.append(d.isoformat())
        d += timedelta(days=7)
    out, cov_last, best = [], 0.0, 0.0
    for day in days:
        def price_of(t, day=day):
            got = closes[t](day) if t in closes else None
            return (got[1], [], got[2]) if got and got[0] >= _day(day, -pitshares.PRICE_STALE_DAYS) else None
        rows = []
        for t, wt in w.items():
            cd = book.cd_of(t)
            sig = book.signals(cd, day, day, price_of) if cd else None
            rows.append((wt, sig["ep"] if sig else None))
        pe, cov = harmonic_pe(rows)
        best = max(best, cov)
        if pe is not None and cov >= MIN_COVERAGE:
            out.append((day, pe))
            cov_last = cov
    if not out:
        raise LookupError(_both(f"P/L de {code}: só {best:.0%} do peso tem preço e lucro no banco local (mínimo 50%) — importe o COTAHIST (IMPORT)",
                                f"{code} P/E: only {best:.0%} of the weight has price and earnings in the local database (minimum 50%) — import COTAHIST (IMPORT)"))
    return _out("PE_RATIO", sid, out, "B3 + CVM (ponto no tempo) + price_bar", pit=True, shape="daily",
                method=msg("P/L = 1 / Σ peso de hoje × lucro/preço de cada ação (semanal, cálculo próprio)",
                           "P/E = 1 / Σ today's weight × each stock's earnings yield (weekly, own calculation)"),
                note=msg(f"pesos da carteira de hoje; cobertura {cov_last:.0%} do peso no último ponto", f"today's portfolio weights; coverage {cov_last:.0%} of the weight at the last point"))


# ------------------------------------------------------------------ estimates

def _consensus(sid: str) -> tuple[str, dict, dict, dict, str]:
    """(yahoo symbol, quoteSummary answer, parsed view, snapshots, fetched at)."""
    from . import ee, eeg
    from .sources import yahoo
    symbol, _, _ = eeg.yahoo_symbol(sid)
    res, fetched, _ = yahoo.summary_cached(symbol, ee.MODULES)
    v = eeg.parse(res, fetched)
    return symbol, res, v, eeg.save_snap(symbol, v), fetched


def rolling_with_rollover(view: dict, snaps: dict, metric: str) -> dict[str, list[dict]]:
    """eeg.rolling, plus: today's 0y trend points dated before the last fiscal year's release belong to the year that was
    +1y then (FY2), not to nobody. Pure."""
    from . import eeg
    roll, _ = eeg.rolling(view, snaps, metric)
    last_q, last_y = eeg._release_dates(view)
    cut = last_y or last_q
    p0 = next((p for p in view["periods"] if p["rel"] == "0y"), None)
    if p0 and cut:
        have = {p["date"] for p in roll["FY2"]}
        roll["FY2"] = sorted([*roll["FY2"], *({**pt, "key": p0["key"], "label": p0["label"]} for pt in p0[metric]["points"]
                                              if pt["kind"] == "trend" and pt["date"] < cut and pt["date"] not in have)], key=lambda x: x["date"])
    return roll


def blend(first: dict, second: dict, ends: dict[str, str], day: str) -> float | None:
    """1BF: FY1 and FY2 weighted by the part of the next 12 months that falls in each. Pure."""
    end = ends.get(first.get("key"))
    if not end:
        return None
    w = min(1.0, max(0.0, (date.fromisoformat(end) - date.fromisoformat(day)).days / 365))
    return first["value"] * w + second["value"] * (1 - w)


def est_series(view: dict, snaps: dict, metric: str, tenor: str, days: list[str] | None = None) -> list[tuple[str, dict]]:
    """[(date, {value, currency})] of the estimate of a tenor: 1FY, 2FY, 1BF, 1Q, 2Q or a fixed period key (2027-12-31Y)."""
    from . import eeg
    ccy = {p["key"]: p.get("currency") or view.get("currency") for p in view["periods"]}
    ends = {p["key"]: p["end"] for p in view["periods"]}
    t = tenor.upper()
    roll = rolling_with_rollover(view, snaps, metric)
    name = {"1FY": "FY1", "2FY": "FY2", "1Q": "Q1", "2Q": "Q2"}.get(t)
    if name:
        return [(p["date"], {"value": p["value"], "currency": ccy.get(p.get("key"))}) for p in roll[name]]
    if t == "1BF":
        a, b = AsOf([(p["date"], p) for p in roll["FY1"]]), AsOf([(p["date"], p) for p in roll["FY2"]])
        dates = days if days is not None else sorted({p["date"] for k in ("FY1", "FY2") for p in roll[k]})
        out = []
        for d in dates:
            x, y = a(d), b(d)
            v = blend(x, y, ends, d) if x and y else None
            if v is not None:
                out.append((d, {"value": v, "currency": ccy.get(x.get("key"))}))
        return out
    per = next((p for p in view["periods"] if p["key"].upper() == t), None)
    if not per:
        raise LookupError(_both(f"prazo {tenor} não existe para este ativo", f"tenor {tenor} does not exist for this security"))
    return [(p["date"], {"value": p["value"], "currency": ccy.get(per["key"])})
            for p in eeg.merge_points(per[metric]["points"], snaps, per["key"], metric)]


def tenors_of(view: dict, metric: str) -> list[dict]:
    out = []
    by = {p["rel"]: p for p in view["periods"] if p[metric]["points"]}
    if "0y" in by:
        out.append({"key": "1FY", "label": msg("Ano fiscal 1 (relativo)", "Fixed Relative 1FY")})
    if "+1y" in by:
        out.append({"key": "2FY", "label": msg("Ano fiscal 2 (relativo)", "Fixed Relative 2FY")})
    for p in view["periods"]:
        if p[metric]["points"]:
            out.append({"key": p["key"].upper(), "label": msg(f"Revisões {p['label']}", f"Revisions {p['label']}")})
    if "0y" in by and "+1y" in by:
        out.append({"key": "1BF", "label": msg("Próximos 12 meses (ponderado)", "Blended Forward 12M")})
    return out


def implied_forward(pe: list[list], bars: list[tuple[str, float]], until: str) -> list[tuple[str, float]]:
    """Daily P/E from Yahoo's periodic forward P/E: the EPS each point implies (close ÷ P/E) is held until the next
    one; up to the session before `until`. Model. Pure."""
    px = AsOf(bars)
    eps = [(d, px(d) / v) for d, v, *_ in pe if v and v > 0 and px(d)]
    at = AsOf(eps)
    return [(d, c / e) for d, c in bars if d < until and (e := at(d))]


def estimate_field(code: str, sid: str, start: str, tenor: str) -> dict:
    from .sources import yahoo
    if config.MODE == "fixtures":
        raise LookupError(_both("estimativas não existem no modo fixtures", "no estimates in fixtures mode"))
    symbol, res, v, snaps, fetched = _consensus(sid)
    metric = "revenue" if code in ("BEST_SALES", "BE055") else "eps"
    tenors = tenors_of(v, metric)
    tenor = (tenor or "1FY").upper()
    if not any(x["key"] == tenor for x in tenors):
        tenor = tenors[0]["key"] if tenors else tenor
    if not tenors:
        raise LookupError(_both(f"{symbol}: o Yahoo não tem estimativas deste ativo", f"{symbol}: Yahoo has no estimates for this security"))
    kind = "B3" if symbol.endswith(".SA") else "X"
    px = _b3_prices(sid, start) if kind == "B3" else _prices(sid, start)
    bars = [b for b in px["bars"] if b[0] >= start]
    est = est_series(v, snaps, metric, tenor, [d for d, _ in bars] if code in ("BE051", "BE055") else None)
    if not est:
        raise LookupError(_both(f"{symbol}: sem histórico de estimativas para {tenor}", f"{symbol}: no estimate history for {tenor}"))
    ccy = est[-1][1]["currency"] or px["currency"]
    fx = fx_asof(ccy, px["currency"], min(start, est[0][0])) if ccy and px["currency"] and ccy != px["currency"] else (lambda d: 1.0)
    n_snap = len(snaps.get("days", {}))
    since = est[0][0]
    note = msg(f"{n_snap} retratos locais; estimativas desde {since}", f"{n_snap} local snapshots; estimates since {since}")
    src = yahoo.LABEL
    shares = None
    if code == "BE055":
        cap = _cap_shares(res)
        if not cap:
            raise LookupError(_both(f"{symbol}: sem contagem de ações no Yahoo", f"{symbol}: no share count on Yahoo"))
        shares = cap
    if code == "BE008":
        rows = [(d, x["value"] * (fx(d) or 0) or None) for d, x in est]
        return _out(code, sid, rows, src, currency=px["currency"], tenors=tenors, tenor=tenor, note=note, ingested=fetched, pit=True,
                    method=msg("média do consenso em cada data", "consensus mean on each date"))
    if code == "BEST_SALES":
        return _out(code, sid, [(d, x["value"]) for d, x in est], src, currency=ccy, tenors=tenors, tenor=tenor, note=note,
                    ingested=fetched, pit=True, method=msg("média do consenso em cada data", "consensus mean on each date"))
    at = AsOf([(d, x["value"]) for d, x in est])
    rows = []
    for d, c in bars:
        e, r = at(d), fx(d)
        if e and e > 0 and r:
            rows.append((d, c / (e * r) if code == "BE051" else c * shares / (e * r)))
    method = (msg("fechamento ÷ LPA de consenso do dia", "close ÷ the day's consensus EPS") if code == "BE051"
              else msg("fechamento × ações de hoje ÷ receita de consenso do dia", "close × today's shares ÷ the day's consensus sales"))
    if code == "BE051" and tenor == "1FY":
        try:
            ts, _, _ = timeseries(symbol)
            first = rows[0][0] if rows else "9999"
            old = implied_forward(ts.get("trailingForwardPeRatio") or [], bars, first)
            if old:
                rows = old + rows
                note = msg(f"antes de {first}: P/L projetado periódico do Yahoo, LPA implícito mantido entre os pontos (modelo); depois: consenso diário ({n_snap} retratos)",
                           f"before {first}: Yahoo's periodic forward P/E, implied EPS held between points (model); after: daily consensus ({n_snap} snapshots)")
        except (SourceError, LookupError, ValueError):
            pass
    if not rows:
        raise LookupError(_both(f"{symbol}: estimativa ≤ 0 ou sem preços no período", f"{symbol}: estimate ≤ 0 or no prices in the period"))
    return _out(code, sid, rows, f"{src} + {px['source']}", tenors=tenors, tenor=tenor, note=note, method=method, pit=True, ingested=fetched)


DERIVED_FORWARD = ("BEST_EV_TO_EBITDA", "BEST_PX_BPS")
DEFAULT_PAYOUT = 0.25  # Brazil's minimum mandatory dividend (Lei 6.404, art. 202) when the 12M payout is unknown


def _rows_of(ans: dict) -> list[tuple[str, float]]:
    return [(p["date"], p["value"]) for p in ans.get("points") or [] if p.get("value") is not None]


def forward_ev_ebitda(ev_ebitda_ttm, ps_fwd, ps_ttm) -> list[tuple[str, float]]:
    """EV/EBITDA on the consensus sales with today's 12M EBITDA margin: EV/EBITDA(12M) × sales(12M) ÷ sales(fwd), and
    sales(12M) ÷ sales(fwd) = P/S(fwd) ÷ P/S(12M). Dated by the forward series; a negative EBITDA gives no point. Pure."""
    evx, pst = AsOf(list(ev_ebitda_ttm)), AsOf(list(ps_ttm))
    out = []
    for d, f in ps_fwd:
        a, c = evx(d), pst(d)
        if a and a > 0 and f and f > 0 and c and c > 0:
            out.append((d, a * f / c))
    return out


def forward_pb(pb, pe_fwd, dy_pct, pe_ttm, default_payout: float = DEFAULT_PAYOUT) -> list[tuple[str, float]]:
    """P/B on the book a year ahead: book(fwd) = book + EPS(fwd) × (1 − payout), so
    P/B(fwd) = P/B ÷ (1 + P/B ÷ P/E(fwd) × (1 − payout)); payout = DY(12M) × P/E(12M) (dividends ÷ earnings), capped to
    0..1, or `default_payout` when the company has no dividend yield or no positive earnings. Dated by the forward P/E;
    a negative forward P/E (a loss) gives no point. Pure."""
    pbx, dyx, pet = AsOf(list(pb)), AsOf(list(dy_pct)), AsOf(list(pe_ttm))
    out = []
    for d, pf in pe_fwd:
        b = pbx(d)
        if not (b and b > 0 and pf and pf > 0):
            continue
        dy, pe = dyx(d), pet(d)
        payout = min(1.0, max(0.0, dy / 100 * pe)) if dy is not None and pe and pe > 0 else default_payout
        out.append((d, b / (1 + b / pf * (1 - payout))))
    return out


def derived_forward(code: str, kind: str, sid: str, start: str, tenor: str) -> dict:
    """BEST_EV_TO_EBITDA / BEST_PX_BPS from the other fields' answers (each may come from CVM, SEC or Yahoo)."""
    q = {"start": start, "tenor": tenor}
    if code == "BEST_EV_TO_EBITDA":
        fwd = hist(sid, {**q, "fld": "BE055"})
        evx, pst = (statement_field(c, kind, sid, start) for c in ("EV_TO_T12M_EBITDA", "PX_TO_SALES_RATIO"))
        rows = forward_ev_ebitda(_rows_of(evx), _rows_of(fwd), _rows_of(pst))
        method = msg("modelo: EV/EBITDA 12M × P/Vendas projetado ÷ P/Vendas 12M (margem EBITDA de 12 meses aplicada à receita de consenso)",
                     "model: 12M EV/EBITDA × forward P/S ÷ 12M P/S (12-month EBITDA margin applied to consensus sales)")
        parts = (evx, fwd, pst)
    else:
        fwd = hist(sid, {**q, "fld": "BE051"})
        pb, pet = (statement_field(c, kind, sid, start) for c in ("PX_TO_BOOK_RATIO", "PE_RATIO"))
        try:
            dy = _rows_of(_dividend_yield(sid, kind, start))
        except (LookupError, SourceError):
            dy = []
        rows = forward_pb(_rows_of(pb), _rows_of(fwd), dy, _rows_of(pet))
        method = msg(f"modelo: VPA + LPA de consenso × (1 − payout de 12 meses; {DEFAULT_PAYOUT:.0%} sem proventos ou lucro)",
                     f"model: book/share + consensus EPS × (1 − 12-month payout; {DEFAULT_PAYOUT:.0%} without dividends or earnings)")
        parts = (pb, fwd, pet)
    if not rows:
        raise LookupError(_both(f"{sid}: sem dados para {FIELDS[code]['name'][0]} (estimativa ou demonstrações ausentes)",
                                f"{sid}: no data for {FIELDS[code]['name'][1]} (estimates or statements missing)"))
    loading = next((p.get("loading") for p in parts if p.get("loading")), None)
    sources = " + ".join(dict.fromkeys(str(p.get("source")) for p in parts if p.get("source")))
    return _out(code, sid, rows, sources, tenors=fwd.get("tenors"), tenor=fwd.get("tenor"), note=fwd.get("note"), method=method,
                pit=all(p.get("pit") for p in parts), loading=loading,
                ingested=max(str(p.get("ingested_at") or "") for p in parts) or None)


def _cap_shares(res: dict) -> float | None:
    from . import eeg
    p = res.get("price") or {}
    cap, last = eeg._raw(p.get("marketCap")), eeg._raw(p.get("regularMarketPrice"))
    return cap / last if cap and last else None


def target_history(history: list[dict], splits: list[tuple[str, float]], today: str, max_age: int = TARGET_MAX_AGE) -> list[tuple[str, float, int]]:
    """[(date, mean target, firms)] from broker actions [{date, firm, target}] (any order): on each action date, the mean
    of every firm's latest target not older than max_age days, in today's shares. Pure."""
    acts = sorted((a for a in history if a.get("target") and a.get("firm") and a.get("date")), key=lambda a: a["date"])

    def adj(a):
        f = 1.0
        for d, k in splits:
            if d > a["date"]:
                f *= k
        return a["target"] / f
    last: dict[str, tuple[str, float]] = {}
    out: list[tuple[str, float, int]] = []
    days = sorted({a["date"] for a in acts})
    # a target also leaves the mean the day it turns max_age days old
    exits = sorted({_day(a["date"], max_age + 1) for a in acts})
    marks = [d for d in sorted({*days, *exits}) if d <= today]
    i = 0
    for d in marks:
        while i < len(acts) and acts[i]["date"] <= d:
            last[acts[i]["firm"]] = (acts[i]["date"], adj(acts[i]))
            i += 1
        cut = _day(d, -max_age)
        live = [v for dt, v in last.values() if dt >= cut]
        if live:
            out.append((d, sum(live) / len(live), len(live)))
    return out


def target_field(sid: str, start: str) -> dict:
    from . import analyst, ee, eeg
    from .sources import yahoo
    if config.MODE == "fixtures":
        raise LookupError(_both("preço-alvo não existe no modo fixtures", "no target price in fixtures mode"))
    symbol, _, _ = eeg.yahoo_symbol(sid)
    res, fetched, _ = yahoo.summary_cached(symbol, ee.MODULES)
    mean = ee.coverage(res)["target_mean"]
    today = fetched[:10]
    acts = analyst.actions(res, 100_000)
    splits = []
    if any(a.get("target") for a in acts):
        try:
            splits = [tuple(x) for x in yahoo.history(symbol, date.fromisoformat(start))["splits"]]
        except (SourceError, LookupError, ValueError):
            splits = []
    hist = target_history(acts, splits, today)
    rows = [(d, v) for d, v, _ in hist if d >= start and d < today]
    # local snapshots of the consensus mean (the only history a B3 name has)
    key = f"chart:target:{symbol.upper()}"
    snaps = json.loads(store.kv_get(key) or "{}")
    if mean:
        if snaps.get(today) != mean:
            snaps[today] = mean
            store.kv_set(key, json.dumps(snaps))
        rows = [r for r in rows if r[0] < today] + [(today, mean)]
    if not hist:
        rows = sorted((d, v) for d, v in snaps.items() if d >= start)
    if not rows:
        raise LookupError(_both(f"{symbol}: o Yahoo não tem preço-alvo deste ativo", f"{symbol}: Yahoo has no target price for this security"))
    note = (msg(f"{hist[-1][2]} corretoras no último dia do histórico; último ponto = consenso de hoje", f"{hist[-1][2]} brokers on the last day of the history; last point = today's consensus")
            if hist else msg(f"o Yahoo não publica o histórico de alvos desta bolsa: retratos locais desde {rows[0][0]}", f"Yahoo publishes no target history for this exchange: local snapshots since {rows[0][0]}"))
    ccy = (res.get("financialData") or {}).get("financialCurrency") if not hist else None
    pccy = (res.get("price") or {}).get("currency")
    return _out("BE090", sid, rows, yahoo.LABEL, currency=pccy or ccy, pit=True, ingested=fetched, note=note,
                method=msg("média dos alvos publicados por corretora com até 365 dias (cálculo próprio)", "mean of the published broker targets up to 365 days old (own calculation)"))


# ------------------------------------------------------------------ other fields

def _dividend_yield(sid: str, kind: str, start: str) -> dict:
    px = _b3_prices(sid, start) if kind in ("B3", "B3X") else _prices(sid, start)
    f = AsOf([("0000-00-00", 1.0)])
    if kind == "US" and px["splits"]:
        prod, rows = 1.0, []
        for d, k in reversed(px["splits"]):
            rows.append((d, prod))
            prod *= k
        f = AsOf([("0000-00-00", prod), *reversed(rows)])
    divs = sorted((d["ex_date"], d["rate"] / (f(d["ex_date"]) or 1.0)) for d in px["dividends"] if d.get("ex_date") and d.get("rate"))
    if not divs:
        raise LookupError(_both(f"{sid}: sem proventos na fonte de preços", f"{sid}: no dividends from the price source"))
    first = min(px["dividends"], key=lambda d: d.get("ex_date") or "9999")["ex_date"]
    rows = []
    for day, close in px["bars"]:
        if day < start or day < _day(first, 365):
            continue
        cut = _day(day, -365)
        rows.append((day, sum(v for d, v in divs if cut < d <= day) / close * 100))
    return _out("EQY_DVD_YLD_12M", sid, rows, px["source"], pit=True, ingested=px["ingested"],
                method=msg("proventos brutos com data-ex nos 12 meses ÷ fechamento", "gross dividends with ex-date in the last 12 months ÷ close"))


def _short_interest(code: str, sid: str, kind: str, start: str) -> dict:
    from . import lending
    d = lending.h_si({}, sid)
    if d["market"] == "US":
        rows = [(r.get("date") or r.get("settlement"), r.get("short_qty") if code == "SHORT_INT" else r.get("days_to_cover")) for r in d["history"]]
    else:
        rows = [(r["date"], r.get("qty") if code == "SHORT_INT" else r["tkr_avg"] * 100 if r.get("tkr_avg") is not None else None)
                for r in d["history"]]
    rows = [(a, b) for a, b in rows if a and b is not None and a >= start]
    if not rows:
        raise LookupError(_both(f"{sid}: sem histórico de posição vendida no período", f"{sid}: no short interest history in this period"))
    note = (msg("datas de liquidação, publicadas ~7 dias úteis depois", "settlement dates, published ~7 business days later") if d["market"] == "US"
            else msg(f"saldo de empréstimos da B3 guardado localmente desde {d.get('local_since')}", f"B3 securities on loan, stored locally since {d.get('local_since')}"))
    return _out(code, sid, rows, d["source"], pit=d["market"] != "US", note=note, ingested=d.get("ingested_at"))


def _implied_vol(sid: str, kind: str, start: str) -> dict:
    from . import ivhist
    if kind == "US":
        idx = ivhist.SECURITY_INDEX.get(sid.removesuffix(".US"))
        if not idx:
            raise LookupError(_both(f"{sid}: sem índice de volatilidade gratuito (a Cboe publica VIX por ação só para AAPL, AMZN, GOOG, GS e IBM, e para alguns ETFs)",
                                    f"{sid}: no free volatility index (Cboe publishes per-stock VIX only for AAPL, AMZN, GOOG, GS and IBM, and for some ETFs)"))
        s = ivhist.cboe_series(idx)
        return _out("IMPVOL_30D", sid, [(d, v * 100) for d, v in s["points"] if d >= start], f"Cboe {idx}", pit=True, ingested=s.get("ingested_at"),
                    method=msg("índice Cboe de volatilidade implícita de 30 dias", "Cboe 30-day implied volatility index"))
    pts = ivhist.b3_points(sid)  # what HIVG stored: reading it here never adds the name to the watch list
    rows = [(p["trade_date"], (p.get("iv_cm") or p.get("iv_front"))) for p in pts if p["trade_date"] >= start]
    rows = [(d, v * 100) for d, v in rows if v is not None]  # stored as a fraction
    if not rows:
        raise LookupError(_both(f"{sid}: nenhuma IV guardada ainda — abra HIVG {sid} uma vez (retratos diários; backfill com token brapi)",
                                f"{sid}: no implied vol stored yet — open HIVG {sid} once (daily snapshots; backfill with a brapi token)"))
    return _out("IMPVOL_30D", sid, rows, "HIVG (brapi Pro + Black-Scholes)", pit=True, ingested=pts[-1].get("ingested_at"),
                method=msg("IV no dinheiro, prazo constante ~21 DU", "at-the-money IV, constant ~21 business days"))


def _garch(sid: str, start: str) -> dict:
    from . import garch
    years = max(10, int((_today() - date.fromisoformat(start)).days / 365.25) + 1)
    g = garch.garch_for(sid, min(30, years))
    rows = [(d, v) for d, v in zip(g["dates"], g["vol"]) if v is not None and d >= start]
    return _out("GARCH_VOL", sid, rows, g.get("source") or "GARCH", pit=False,
                method=msg("GARCH(1,1) ajustado a toda a janela (modelo), vol anualizada da sessão seguinte", "GARCH(1,1) fitted on the whole window (model), next-session annualised vol"))


def _insider_net(sid: str, start: str) -> dict:
    from . import insiders
    months = min(96, max(12, int((_today() - date.fromisoformat(start)).days / 30.4) + 1))
    d = insiders.insiders(sid, months)
    rows = []
    for r in d["by_month"]:
        net_v = r.get("net_value")
        if net_v is None and (r.get("buy_value") is not None or r.get("sell_value") is not None):
            net_v = (r.get("buy_value") or 0) - (r.get("sell_value") or 0)
        m = r.get("month")
        if m and net_v is not None:
            y, mo = int(m[:4]), int(m[5:7])
            end = (date(y + mo // 12, mo % 12 + 1, 1) - timedelta(days=1)).isoformat()
            rows.append((min(end, _today().isoformat()), net_v))
    rows = sorted(r for r in rows if r[0] >= start)
    if not rows:
        raise LookupError(_both(f"{sid}: sem negociações de insiders no período", f"{sid}: no insider trades in this period"))
    return _out("INSIDER_NET", sid, rows, d.get("source") or "INS", currency=d.get("currency"), pit=False, ingested=d.get("ingested_at"),
                method=msg("compras − vendas do mês, na data do fim do mês", "month's buys − sells, dated at the month end"))


def _news_count(sid: str, start: str) -> dict:
    from . import newssignals
    d = newssignals.h_nsig_ticker({"prices": "0", "days": "60"}, sid)
    rows = [(r["date"], r["articles"]) for r in d["daily"] if r["articles"] is not None and r["date"] >= start]
    if not rows:
        raise LookupError(_both("o feed local do NEWS ainda não cobre nenhum dia", "the local NEWS feed covers no day yet"))
    return _out("NEWS_COUNT", sid, rows, "NEWS (feed local)", pit=True,
                note=msg(f"feed local desde {rows[0][0]} (guarda 60 dias)", f"local feed since {rows[0][0]} (keeps 60 days)"),
                method=msg("artigos independentes por dia (um por matéria e veículo)", "independent articles a day (one per story and outlet)"))


def hist(raw: str, q: dict) -> dict:
    kind, sid = kind_of(raw)
    code = str(q.get("fld") or "").upper()
    f = FIELDS.get(code)
    if not f:
        raise ValueError(_both(f"campo desconhecido: {code}", f"unknown field: {code}"))
    if f["client"]:
        raise ValueError(_both(f"{code} é calculado no próprio gráfico", f"{code} is computed by the chart itself"))
    if kind not in f["kinds"]:
        raise LookupError(_both(f"{f['name'][0]} não se aplica a {sid}", f"{f['name'][1]} does not apply to {sid}"))
    start = q.get("start") or ""
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", start):
        start = (_today() - timedelta(days=int(365.25 * 5))).isoformat()
    start = max(start, "2000-01-01")
    if code in FROM_STATEMENTS:
        return index_pe(sid, start) if kind == "INDEX" else statement_field(code, kind, sid, start)
    if code == "BE090":
        return target_field(sid, start)
    if code in DERIVED_FORWARD:
        return derived_forward(code, kind, sid, start, str(q.get("tenor") or ""))
    if f["group"] == "est":
        return estimate_field(code, sid, start, str(q.get("tenor") or ""))
    if code == "EQY_DVD_YLD_12M":
        return _dividend_yield(sid, kind, start)
    if code in ("SHORT_INT", "SHORT_INT_RATIO", "LENDING_RATE"):
        return _short_interest(code, sid, kind, start)
    if code == "IMPVOL_30D":
        return _implied_vol(sid, kind, start)
    if code == "GARCH_VOL":
        return _garch(sid, start)
    if code == "INSIDER_NET":
        return _insider_net(sid, start)
    return _news_count(sid, start)


# ------------------------------------------------------------------ events

EVENT_TYPES = ("earnings", "filings", "ratings", "insiders", "news", "macro")
_FILING_KINDS = re.compile(r"fato relevante|comunicado ao mercado|aviso aos acionistas|press-release|^8-k|^10-q|^10-k", re.I)
_ALERT = re.compile(r"fato relevante|^8-k", re.I)


def _ev(d: str, typ: str, title: str, **x) -> dict:
    return {"date": d, "type": typ, "title": title, **x}


def earnings_events(kind: str, sid: str, start: str, end: str) -> tuple[list[dict], str, list[str]]:
    from . import eeg, events
    from .sources import yahoo
    notes: list[str] = []
    out: list[dict] = []
    src = ""
    years = max(1, min(10, _today().year - int(start[:4]) + 1))
    if kind == "B3" or (kind == "US" and config.SEC_USER_AGENT):
        try:
            d = events.h_ern_ticker({"years": str(years), "days": "200"}, sid)
            for r in d.get("history") or []:
                out.append(_ev(r["release"], "earnings", f"{r.get('period') or r.get('kind')}", detail={
                    "period_end": r.get("period_end"), "eps": r.get("eps_actual"), "est": r.get("eps_est"), "day0": r.get("r0"), "x0": r.get("x0")},
                    link=r.get("link")))
            for r in d.get("upcoming") or []:
                if r.get("kind") in ("DF", "ITR", "DFP", "EARN", "RES") or "RESULT" in str(r.get("kind")):
                    out.append(_ev(r["date"], "earnings", r.get("period") or r.get("label") or r["kind"], upcoming=True, status=r.get("status")))
            src = "CVM" if kind == "B3" else "SEC EDGAR"
            notes += d.get("errors") or []
        except (SourceError, LookupError, ValueError) as e:
            notes.append(str(e))
    if not out and kind in EQ and config.MODE != "fixtures":
        symbol, res, v, _, fetched = _consensus(sid)
        for a in v["actuals"]:
            if a.get("reported"):
                out.append(_ev(a["reported"], "earnings", a["label"], detail={"period_end": a["end"], "eps": a["actual"], "est": a["estimate"], "surprise": a["surprise"]}))
        for x in ((res.get("calendarEvents") or {}).get("earnings") or {}).get("earningsDate") or []:
            d = eeg._ts_date(x)
            if d and d >= _today().isoformat():
                out.append(_ev(d, "earnings", "—", upcoming=True, status="Yahoo"))
        src = yahoo.LABEL
        if out:
            notes.append(_both(f"Yahoo: só os últimos trimestres (desde {min(e['date'] for e in out)})", f"Yahoo: last quarters only (since {min(e['date'] for e in out)})"))
    return [e for e in out if start <= e["date"] <= max(end, _day(_today().isoformat(), 200))], src, notes


def filing_events(kind: str, sid: str, start: str, end: str) -> tuple[list[dict], str, list[str]]:
    from .sources import cvm, yahoo
    from . import eeg, markets
    out, notes, src = [], [], ""
    if kind == "B3":
        from .app import resolve
        sec = resolve(sid)
        if not sec.get("cd_cvm"):
            raise LookupError(_both(f"{sid} sem código CVM", f"{sid} has no CVM code"))
        src = "CVM IPE"
        for y in range(max(int(start[:4]), 2003), min(int(end[:4]), _today().year) + 1):
            try:
                for r in cvm.filings(sec["cd_cvm"], y, 100_000)["items"]:
                    if _FILING_KINDS.search(r.get("category") or "") or _FILING_KINDS.search(r.get("type") or ""):
                        out.append(_ev(r["delivered"][:10], "filings", r.get("subject") or r.get("type") or r.get("category") or "",
                                       category=r.get("category"), alert=bool(_ALERT.search(r.get("category") or "")), link=r.get("link")))
            except SourceError as e:
                notes.append(f"{y}: {e}")
    elif kind in ("US", "YF"):
        if kind == "US" and config.SEC_USER_AGENT:
            try:
                src = "SEC EDGAR"
                for r in markets.docs(markets.route(sid))["items"]:
                    if _FILING_KINDS.search(r.get("category") or ""):
                        out.append(_ev(r["delivered"][:10], "filings", r.get("subject") or r["category"], category=r["category"], alert=bool(r.get("alert")), link=r.get("link")))
            except (SourceError, LookupError) as e:
                notes.append(str(e))
        if not out:
            symbol, _, _ = eeg.yahoo_symbol(sid)
            res, _, _ = yahoo.summary_cached(symbol, ("secFilings",))
            src = f"{yahoo.LABEL} secFilings"
            for r in (res.get("secFilings") or {}).get("filings") or []:
                if r.get("date") and _FILING_KINDS.search(r.get("type") or ""):
                    out.append(_ev(r["date"][:10], "filings", r.get("title") or r["type"], category=r["type"], alert=bool(_ALERT.search(r["type"])), link=r.get("edgarUrl")))
    return [e for e in out if start <= e["date"] <= end], src, notes


def rating_events(sid: str, start: str, end: str) -> tuple[list[dict], str, list[str]]:
    from . import analyst, ee, eeg
    from .sources import yahoo
    symbol, _, _ = eeg.yahoo_symbol(sid)
    res, _, _ = yahoo.summary_cached(symbol, ee.MODULES)
    out = []
    for a in analyst.actions(res, 100_000):
        if not (start <= a["date"] <= end) or a.get("action") not in ("up", "down", "init"):
            continue  # reiterations are not changes
        arrow = {"up": "▲", "down": "▼"}.get(a["action"], "")
        out.append(_ev(a["date"], "ratings", f"{arrow} {a['firm']}: {a.get('from') or '—'} → {a.get('to') or '—'}".strip(),
                       detail={"target": a.get("target"), "prior_target": a.get("prior_target"), "action": a["action"]}))
    notes = [] if out else [_both("o Yahoo não lista mudanças de recomendação deste ativo no período", "Yahoo lists no rating changes for this security in the period")]
    return out, yahoo.LABEL, notes


def insider_events(sid: str, start: str, end: str) -> tuple[list[dict], str, list[str]]:
    from . import insiders
    months = min(96, max(6, int((_today() - date.fromisoformat(start)).days / 30.4) + 1))
    d = insiders.insiders(sid, months)
    out = []
    for r in d["by_month"]:
        b, s = r.get("buy_value"), r.get("sell_value")
        if not b and not s:
            continue
        y, mo = int(r["month"][:4]), int(r["month"][5:7])
        day = min((date(y + mo // 12, mo % 12 + 1, 1) - timedelta(days=1)), _today()).isoformat()
        out.append(_ev(day, "insiders", r["month"], detail={"buy": b, "sell": s, "currency": d.get("currency")}))
    return [e for e in out if start <= e["date"] <= end], d.get("source") or "INS", []


def yahoo_news(symbol: str) -> list[dict]:
    """Headlines Yahoo tags with a symbol: [{at, title, publisher, link}], newest first (keyless search endpoint)."""
    from .sources import yahoo

    def fetch():
        d = yahoo._get("/v1/finance/search", {"q": symbol, "quotesCount": 0, "newsCount": 40}, symbol)
        return parse_news(d, symbol)
    return kvcache.cached(f"chart:ynews:{symbol.upper()}", 15 * 60, fetch)[0]


def parse_news(d: dict, symbol: str) -> list[dict]:
    out = []
    for x in (d or {}).get("news") or []:
        if x.get("title") and x.get("providerPublishTime") and symbol.upper() in [str(t).upper() for t in x.get("relatedTickers") or []]:
            out.append({"at": datetime.fromtimestamp(int(x["providerPublishTime"]), timezone.utc).isoformat(), "title": x["title"],
                        "publisher": x.get("publisher"), "link": x.get("link")})
    return sorted(out, key=lambda r: r["at"], reverse=True)


NEWS_MIN_IMPORTANCE = 3  # brapi news importance (1-5) shown as chart markers by default


def brapi_news_events(sid: str, start: str, end: str, min_importance: int = NEWS_MIN_IMPORTANCE) -> tuple[list[dict], list[str]]:
    """brapi v2 news of one B3 ticker with importance >= min_importance, as chart events of type "news" (detail:
    importance, event type, sentiment; alert = importance >= 4). One request per ticker / window / threshold, cached
    30 min (brapi's monthly quota). ([], [note]) when brapi is not ready (no token, fixtures) or fails."""
    from . import brapifirst
    from .sources import brapi_news
    why = brapifirst.brapi_ready()
    if why is not None:
        return [], []

    def fetch():
        d = brapi_news.request("news", {"tickers": sid, "minImportance": min_importance, "from": start, "to": end,
                                        "limit": 100}, [*brapi_news.NEWS, "tickers"])
        return [{"at": r.get("publishedAt"), "title": r.get("title"), "url": r.get("url"),
                 "publisher": ((r.get("sources") or [{}])[0] or {}).get("name") or "brapi",
                 "importance": r.get("importance"), "event_type": r.get("eventType"),
                 "sentiment": (r.get("sentiment") or {}).get("label") if isinstance(r.get("sentiment"), dict) else r.get("sentiment")}
                for r in d.get("results") or [] if r.get("publishedAt") and r.get("title")]
    try:
        rows = kvcache.cached(f"chart:bnews:{sid}:{start}:{end}:{min_importance}", 30 * 60, fetch)[0]
    except (SourceError, LookupError, KeyError, TypeError, ValueError) as e:
        return [], [_both(f"notícias brapi indisponíveis: {e}", f"brapi news unavailable: {e}")]
    out = [_ev(r["at"][:10], "news", r["title"], at=r["at"], publisher=r["publisher"], link=r["url"], also=0,
               alert=(r.get("importance") or 0) >= 4,
               detail={"importance": r.get("importance"), "event_type": r.get("event_type"), "sentiment": r.get("sentiment"),
                       "source": "brapi"}) for r in rows]
    return out, [_both(f"brapi: {len(out)} notícias com importância ≥ {min_importance}",
                       f"brapi: {len(out)} stories with importance ≥ {min_importance}")]


def news_events(kind: str, sid: str, start: str, end: str, min_importance: int = NEWS_MIN_IMPORTANCE) -> tuple[list[dict], str, list[str]]:
    from . import eeg, newsfeed
    from .sources import yahoo
    out, notes, srcs = [], [], []
    if kind in ("B3", "B3X"):
        hours = min(24 * 400, max(24, int((_today() - date.fromisoformat(start)).days * 24) + 48))
        d = newsfeed.feed(ticker=sid, hours=hours, limit=600)
        for g in d["groups"]:
            at = g["published_at"] or g["collected_at"]
            out.append(_ev(at[:10], "news", g["title"], at=at, publisher=g["publisher"], link=g["url"], also=len(g["others"])))
        srcs.append("NEWS (feed local)")
        if kind == "B3":  # brapi's ranked stories (importance, event type); same title as a feed story = one marker
            bevs, bnotes = brapi_news_events(sid, start, end, min_importance)
            seen = {(e["date"], (e["title"] or "").strip().lower()) for e in out}
            fresh = [e for e in bevs if (e["date"], (e["title"] or "").strip().lower()) not in seen]
            out.extend(fresh)
            notes.extend(bnotes)
            if bevs:
                srcs.append("brapi v2")
        first = (store.one("SELECT MIN(coalesce(published_at, collected_at)) AS m FROM news_item") or {}).get("m")
        notes.append(_both(f"notícias do feed local desde {first[:10]}", f"news from the local feed since {first[:10]}") if first
                     else _both("feed local do NEWS ainda vazio", "local NEWS feed still empty"))
    if kind in ("US", "YF", "INDEX", "FX", "CMDTY", "CRYPTO") and config.MODE != "fixtures":
        try:
            from . import markets
            r = markets.route(sid)
            symbol = (eeg.yahoo_symbol(sid)[0] if kind in ("US", "YF") else r.symbol if r and r.market in ("YF", "CRYPTO") else None)
            if symbol:
                rows = yahoo_news(symbol)
                for n in rows:
                    out.append(_ev(n["at"][:10], "news", n["title"], at=n["at"], publisher=n["publisher"], link=n["link"], also=0))
                srcs.append(yahoo.LABEL)
                notes.append(_both(f"Yahoo: {len(rows)} manchetes mais recentes", f"Yahoo: {len(rows)} most recent headlines"))
            else:
                notes.append(_both("sem notícias por ativo para este mercado", "no news by security for this market"))
        except (SourceError, LookupError) as e:
            notes.append(str(e))
    return [e for e in out if start <= e["date"] <= end], " + ".join(srcs), notes


def macro_events(kind: str, sid: str, start: str, end: str) -> tuple[list[dict], str, list[str]]:
    from . import econcal
    region = "US" if kind == "US" or sid.startswith(("FRED:", "BLS:", "BEA:", "EIA:", "FISCAL:")) or sid in ("GOLD.CMD", "WTI.CMD") else "BR"
    lo = max(start, _day(_today().isoformat(), -90))
    hi = min(max(end, _today().isoformat()), _day(_today().isoformat(), 60))
    d = econcal.h_calendar({"region": region, "from": lo, "to": hi, "feeds": "0"})
    out = [_ev(e["date"], "macro", e.get("name") or e.get("title") or e.get("event") or "", at=e.get("time"),
               detail={"actual": e.get("actual"), "consensus": e.get("consensus"), "prior": e.get("prior")})
           for e in d["events"] if (e.get("importance") or 3) >= 3 or e.get("imp") == 3]
    notes = [f"{k}: {s['error']}" for k, s in (d.get("sources") or {}).items() if isinstance(s, dict) and s.get("error")]
    return out, f"CAL {region}", [*notes, _both("agenda dos últimos 90 dias", "calendar of the last 90 days")]


def _importance(q: dict) -> int:
    """minImportance= of /api/chart/events?type=news (brapi importance 1-5; default NEWS_MIN_IMPORTANCE)."""
    try:
        return max(1, min(5, int(q.get("minImportance") or NEWS_MIN_IMPORTANCE)))
    except (TypeError, ValueError):
        raise ValueError("minImportance entre 1 e 5 / minImportance between 1 and 5") from None


def events_of(raw: str, q: dict) -> dict:
    kind, sid = kind_of(raw)
    typ = str(q.get("type") or "").lower()
    if typ not in EVENT_TYPES:
        raise ValueError(f"type ∈ {', '.join(EVENT_TYPES)}")
    rx = re.compile(r"^\d{4}-\d{2}-\d{2}$")
    end = q.get("end") if rx.match(q.get("end") or "") else _today().isoformat()
    start = q.get("start") if rx.match(q.get("start") or "") else (_today() - timedelta(days=365)).isoformat()
    if typ in ("earnings", "ratings") and kind not in EQ or typ == "insiders" and kind not in ("B3", "US") or typ == "filings" and kind not in EQ:
        return {"ticker": sid, "type": typ, "events": [], "source": "", "notes": [], "applies": False}
    fn = {"earnings": lambda: earnings_events(kind, sid, start, end), "filings": lambda: filing_events(kind, sid, start, end),
          "ratings": lambda: rating_events(sid, start, end), "insiders": lambda: insider_events(sid, start, end),
          "news": lambda: news_events(kind, sid, start, end, _importance(q)), "macro": lambda: macro_events(kind, sid, start, end)}[typ]
    evs, src, notes = fn()
    evs.sort(key=lambda e: (e["date"], e.get("at") or ""))
    return {"ticker": sid, "type": typ, "events": evs[-2000:], "source": src, "notes": notes[:6], "applies": True, "ingested_at": now_iso()}


# ------------------------------------------------------------------ related

def related(raw: str) -> dict:
    from . import eeg
    kind, sid = kind_of(raw)
    out = {"ticker": sid, "kind": kind, "peers": [], "group": None, "error": None, "benchmarks": [b for b in BENCH.get(kind, []) if b != sid]}
    if kind in ("B3", "US"):
        try:
            peers, sel = eeg._peers(sid, kind)
            out["group"] = sel.get("group")
            out["peers"] = [p.removesuffix(".SA") if kind == "B3" else f"{p.replace('-', '.')}.US" for p in peers][:10]
        except (LookupError, SourceError, ValueError) as e:
            out["error"] = str(e)
    return out


# ------------------------------------------------------------------ macro series as bars (SERIES on the GP screen)

_MON = {m: i for i, m in enumerate(("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"), 1)}


def parse_dnav(page: str) -> tuple[str, str, list[dict]]:
    """(label, unit, observations oldest first) of an EIA dnav history page (LeafHandler.ashx / hist/<id>.htm): weekly
    pages list pairs (MM/DD, value) per month; daily pages five values per "YYYY Mon-DD to Mon-DD" week."""
    m = re.search(r"<title>(.*?)</title>", page, re.S | re.I)
    title = html.unescape(re.sub(r"\s+", " ", m.group(1))).strip() if m else ""
    lu = re.match(r"^(.*?)\s*\(([^()]*)\)\s*$", title)
    label, unit = (lu.group(1).strip(), lu.group(2).strip()) if lu else (title, "")
    num = lambda s: None if not s or s in ("-", "--", "NA", "W") else float(s.replace(",", ""))  # noqa: E731
    out: dict[str, float] = {}
    for row in re.findall(r"<tr>\s*<td class='B6'>.*?</tr>", page, re.S):
        cells = [(c, html.unescape(x).replace("\xa0", " ").strip()) for c, x in re.findall(r"<td class='(B\d)'>(.*?)</td>", row, re.S)]
        head = cells[0][1]
        if wk := re.match(r"^(\d{4})-([A-Z][a-z]{2})$", head):
            y = int(wk.group(1))
            for i in range(1, len(cells) - 1, 2):
                if (d := re.match(r"^(\d{2})/(\d{2})$", cells[i][1])) and (v := num(cells[i + 1][1])) is not None:
                    out[f"{y}-{d.group(1)}-{d.group(2)}"] = v
        elif dy := re.match(r"^(\d{4})\s+([A-Z][a-z]{2})-\s*(\d{1,2})\s+to", head):
            first = date(int(dy.group(1)), _MON[dy.group(2)], int(dy.group(3)))
            for k, (_, x) in enumerate(cells[1:6]):
                if (v := num(x)) is not None:
                    out[(first + timedelta(days=k)).isoformat()] = v
    return label, unit, [{"date": d, "value": out[d]} for d in sorted(out)]


def eia_keyless(code: str) -> dict | None:
    """An EIA alias read from its public history page (no API key): the SERIES dict, or None for an alias without one."""
    from .sources import eia
    a = eia.ALIASES.get(code)
    sid = (a[3] or {}).get("series") if a else None
    if not a or not sid or a[1] not in ("D", "W") or not a[7]:
        return None
    db = a[7].split(":")[0].lower()
    url = f"https://www.eia.gov/dnav/{db}/hist/{sid.lower()}{a[1].lower()}.htm" if db == "ng" else eia.DNAV.format(db=db, db_up=db.upper(), s=sid, f=a[1])

    def fetch():
        label, unit, obs = parse_dnav(net.get_bytes(url, eia.SOURCE, timeout=20, headers={"User-Agent": "Mozilla/5.0"}).decode("latin-1"))
        if not obs:
            raise SourceError(eia.SOURCE, _both(f"página pública da EIA sem observações ({sid})", f"EIA's public page has no observations ({sid})"))
        return {"label": label, "unit": unit, "obs": obs}
    data, ingested, stale = kvcache.cached(f"chart:eia:{code}", EIA_TTL, fetch)
    return {"id": f"EIA:{code}", "label": a[5], "label_pt": a[4], "unit": data["unit"] or a[6], "freq": a[1], "obs": data["obs"],
            "source": "EIA (página pública / public page)", "url": url, "ingested_at": ingested, "stale": stale, "error": None}


_FREQ_BAR = {"D": "DAILY", "W": "WEEKLY", "M": "MONTHLY", "Q": "QUARTERLY", "S": "SEMI", "A": "YEARLY", "Y": "YEARLY"}


def guess_freq(dates: list[str]) -> str:
    """Bar size of a series from the median gap of its last dates (for sources that do not say). Pure."""
    ds = [date.fromisoformat(d) for d in dates[-40:]]
    gaps = [(b - a).days for a, b in zip(ds, ds[1:])]
    g = statistics.median(gaps) if gaps else 1
    return "D" if g <= 4 else "W" if g <= 11 else "M" if g <= 45 else "Q" if g <= 120 else "S" if g <= 220 else "A"


def series_bars(raw: str, q: dict) -> dict:
    """A macro series in the shape CHART reads: close-only bars, its unit, its own frequency."""
    from .app import _series
    from .contracts.meta import usage
    sid = urllib.parse.unquote(raw).strip().upper()
    if ":" not in sid:
        raise ValueError(_both("informe a série como FONTE:código", "give the series as SOURCE:code"))
    years = max(1, min(100, int(q.get("years") or 10)))
    prefix, code = sid.split(":", 1)
    s, note = None, None
    if prefix == "EIA" and not config.EIA_API_KEY:
        s = eia_keyless(code)
        if s:
            cut = (_today() - timedelta(days=round(365.25 * years))).isoformat()
            s = {**s, "obs": [o for o in s["obs"] if o["date"] >= cut]}
            note = msg("lido da página pública da EIA (sem chave)", "read from EIA's public page (no key)")
    if s is None:
        for n in sorted({years, *(x for x in (25, 10) if x < years)}, reverse=True):
            try:
                s = _series(sid, n)
                if not s.get("error") or n <= 10:
                    break
            except SourceError:  # some sources (BCB) refuse a window older than the series: the longest one they take
                if n <= 10:
                    raise
    if s.get("error") and not s.get("obs"):
        raise SourceError(s.get("source") or prefix, s["error"])
    obs = sorted({o["date"][:10]: o["value"] for o in s["obs"] if o.get("value") is not None}.items())
    today = _today().isoformat()
    freq = (s.get("freq") or "").upper()[:1]
    freq = freq if freq in _FREQ_BAR else guess_freq([d for d, _ in obs]) if obs else "D"
    src = s.get("source") or prefix
    bars = [{"date": d, "open": None, "high": None, "low": None, "close": v, "adj_close": None, "volume": None, "source": src,
             "ingested_at": s.get("ingested_at")} for d, v in obs]
    return {"security": {"id": sid, "ticker": sid, "name": s.get("label_pt") or s.get("label"), "name_en": s.get("label"), "market": "SERIES",
                         "currency": None, "unit": s.get("unit")},
            "bars": bars, "sources": [src], "dividends": [], "errors": [s["error"]] if s.get("error") else [], "ingested_at": s.get("ingested_at"),
            "stale": bool(s.get("stale")), "freq": freq, "bar": _FREQ_BAR[freq], "url": s.get("url"), "note": note,
            "projected": next((d for d, _ in obs if d > today), None),
            "usage": usage(r"^/api/series/([A-Za-z0-9:%_.\-]+)$", [src], (sid,))}  # the series' own export rules


def lists(q: dict) -> dict:
    """Ready-made lists of securities for CGRID: the S&P 500 by GICS sector (Wikipedia, cached by MMAP) and the world
    indices of WEI as Yahoo ids."""
    from . import marketmap_us, worldmarkets
    from .sources import yahoo
    out: dict = {"gics": {}, "world": [], "error": None}
    try:
        gics, err, _ = marketmap_us._gics()
        for t, r in sorted(gics.items()):
            if r.get("sector"):
                out["gics"].setdefault(r["sector"], []).append(f"{t}.US")
        out["error"] = err
    except (SourceError, LookupError, OSError) as e:
        out["error"] = str(e)
    for gid, pt, en, items in worldmarkets.GROUPS:
        for sym, lpt, len_, *_ in items:
            if sym.startswith("^"):
                out["world"].append({"id": "IBOV.IDX" if sym == "^BVSP" else f"{yahoo.escape(sym)}.YF", "name": lpt, "name_en": len_, "group": pt, "group_en": en})
    return out


# ------------------------------------------------------------------ exposure (ai_exposure.py asks)

def side_effect_query(q: dict, ticker: str) -> bool:
    """True when answering would start the background download of a B3 company's CVM zips (up to ~20 MB a year)."""
    try:
        kind, sid = kind_of(ticker)
        if kind != "B3" or str(q.get("fld") or "").upper() not in FROM_STATEMENTS:
            return False
        from .app import resolve
        from .sources import cvm
        cd = resolve(sid).get("cd_cvm")
        return bool(cd and _need_cvm(cvm._norm_cvm(cd), [_today().year - 1]))
    except Exception:  # cannot tell: refuse
        return True


def personal_query(q: dict, ticker: str) -> bool:
    """True when the answer comes from something the user keeps: HIVG's stored IV of a B3 name (the watch list), a custom
    index (CIX)."""
    from . import markets
    s = urllib.parse.unquote(str(ticker or "")).upper()
    if s.startswith("CIX:") or s.endswith(".CIX"):
        return True
    return str(q.get("fld") or "").upper() == "IMPVOL_30D" and markets.route(s) is None


# ------------------------------------------------------------------ routes

def h_lists(q):
    return lists(q)


def h_fields(q, ticker):
    return fields_of(ticker)


def h_hist(q, ticker):
    return hist(ticker, q)


def h_events(q, ticker):
    return events_of(ticker, q)


def h_related(q, ticker):
    return related(ticker)


def h_series(q, sid):
    return series_bars(sid, q)


_ID = r"([A-Za-z0-9._^=:%\-]+)"
ROUTES_GET: list = [
    (rf"^/api/chart/fields/{_ID}$", h_fields),
    (rf"^/api/chart/hist/{_ID}$", h_hist),
    (rf"^/api/chart/events/{_ID}$", h_events),
    (rf"^/api/chart/related/{_ID}$", h_related),
    (rf"^/api/chart/series/{_ID}$", h_series),
    (r"^/api/chart/lists$", h_lists),
]
ROUTES_POST: list = []
