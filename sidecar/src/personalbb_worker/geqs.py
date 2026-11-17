"""GEQS: global equity screener on the TradingView scanner (unofficial — personal use only, never redistributed).

Filters are rows of field / operator / value over a field catalogue (FIELDS: valuation, quality, growth,
performance, technicals) — like the terminal's EQS — on one market or several (global), primary listings only
(common stock; depositary receipts on request). Money fundamentals (market cap, revenue, FCF) are in US$ for every
market, so presets and filters mean the same everywhere; prices stay in the listing currency. Each row carries the
PersonalBB id of the security (B3 ticker, <ticker>.US, or the Yahoo symbol with the exchange suffix: SAP.DE, 7203.T,
HSBA.L), which the command line opens directly. Results are cached for five minutes; saved screens live in the state
database (kv "geqs:saved").
"""

import hashlib
import json
import re

from . import config, store
from .kvcache import cached
from .net import SourceError
from .sources import tradingview_scanner as tvs

TTL = 300
SAVED_KEY = "geqs:saved"
LIMIT_MAX = 500

# key, TradingView column, label pt, label en, kind (text | price | pct | usd | ratio | num | vol | rating)
FIELDS = [
    ("ticker", "name", "Ticker", "Ticker", "text"),
    ("name", "description", "Nome", "Name", "text"),
    ("exchange", "exchange", "Bolsa", "Exchange", "text"),
    ("country", "country", "País", "Country", "text"),
    ("sector", "sector", "Setor", "Sector", "text"),
    ("industry", "industry", "Indústria", "Industry", "text"),
    ("currency", "currency", "Moeda", "Currency", "text"),
    ("close", "close", "Preço", "Price", "price"),
    ("chg", "change", "Var. dia %", "Chg %", "pct"),
    ("volume", "volume", "Volume", "Volume", "vol"),
    ("avg_vol", "average_volume_10d_calc", "Vol. médio 10d", "Avg vol 10d", "vol"),
    ("rel_vol", "relative_volume_10d_calc", "Vol. relativo", "Rel. volume", "ratio"),
    ("mkt_cap", "market_cap_basic", "Valor de mercado US$", "Market cap US$", "usd"),
    ("pe", "price_earnings_ttm", "P/L", "P/E", "ratio"),
    ("pb", "price_book_fq", "P/VP", "P/B", "ratio"),
    ("ps", "price_sales_ratio", "P/Receita", "P/S", "ratio"),
    ("ev_ebitda", "enterprise_value_ebitda_ttm", "EV/EBITDA", "EV/EBITDA", "ratio"),
    ("p_fcf", "price_free_cash_flow_ttm", "P/FCL", "P/FCF", "ratio"),
    ("div_yield", "dividends_yield_current", "Div. yield %", "Div. yield %", "pct"),
    ("payout", "dividend_payout_ratio_ttm", "Payout %", "Payout %", "pct"),
    ("roe", "return_on_equity", "ROE %", "ROE %", "pct"),
    ("roa", "return_on_assets", "ROA %", "ROA %", "pct"),
    ("gross_margin", "gross_margin_ttm", "Margem bruta %", "Gross margin %", "pct"),
    ("oper_margin", "operating_margin_ttm", "Margem operacional %", "Operating margin %", "pct"),
    ("net_margin", "net_margin_ttm", "Margem líquida %", "Net margin %", "pct"),
    ("debt_equity", "debt_to_equity", "Dívida/PL", "Debt/Equity", "ratio"),
    ("current_ratio", "current_ratio_fq", "Liquidez corrente", "Current ratio", "ratio"),
    ("rev_growth", "total_revenue_yoy_growth_ttm", "Cresc. receita %", "Revenue growth %", "pct"),
    ("eps_growth", "earnings_per_share_diluted_yoy_growth_ttm", "Cresc. LPA %", "EPS growth %", "pct"),
    ("revenue", "total_revenue_ttm", "Receita US$", "Revenue US$", "usd"),
    ("fcf", "free_cash_flow_ttm", "FCL US$", "FCF US$", "usd"),
    ("perf_w", "Perf.W", "Var. 1S %", "Perf 1W %", "pct"),
    ("perf_1m", "Perf.1M", "Var. 1M %", "Perf 1M %", "pct"),
    ("perf_3m", "Perf.3M", "Var. 3M %", "Perf 3M %", "pct"),
    ("perf_6m", "Perf.6M", "Var. 6M %", "Perf 6M %", "pct"),
    ("perf_ytd", "Perf.YTD", "Var. ano %", "Perf YTD %", "pct"),
    ("perf_1y", "Perf.Y", "Var. 12M %", "Perf 1Y %", "pct"),
    ("rsi", "RSI", "RSI 14", "RSI 14", "num"),
    ("beta", "beta_1_year", "Beta 1A", "Beta 1Y", "num"),
    ("high_52w", "price_52_week_high", "Máx. 52s", "52w high", "price"),
    ("low_52w", "price_52_week_low", "Mín. 52s", "52w low", "price"),
    ("rating", "Recommend.All", "Rating técnico", "Technical rating", "rating"),
]
BY_KEY = {f[0]: f for f in FIELDS}
OPS = {">": "greater", ">=": "egreater", "<": "less", "<=": "eless", "=": "equal", "!=": "nequal", "between": "in_range",
       "in": "in_range", "match": "match"}
TEXT_OPS = ("=", "!=", "in", "match")
NUM_OPS = (">", ">=", "<", "<=", "=", "!=", "between")
ID_COLUMNS = ("ticker", "name", "exchange", "country", "currency")
DEFAULT_COLUMNS = ["ticker", "name", "sector", "close", "currency", "chg", "mkt_cap", "pe", "pb", "ev_ebitda", "div_yield", "roe",
                   "perf_ytd", "rsi", "rating"]

# market id, label pt, label en
MARKETS = [
    ("global", "Global (19 mercados)", "Global (19 markets)"), ("america", "EUA", "United States"), ("brazil", "Brasil", "Brazil"),
    ("canada", "Canadá", "Canada"), ("mexico", "México", "Mexico"), ("argentina", "Argentina", "Argentina"), ("chile", "Chile", "Chile"),
    ("uk", "Reino Unido", "United Kingdom"), ("germany", "Alemanha", "Germany"), ("france", "França", "France"),
    ("netherlands", "Holanda", "Netherlands"), ("switzerland", "Suíça", "Switzerland"), ("italy", "Itália", "Italy"),
    ("spain", "Espanha", "Spain"), ("belgium", "Bélgica", "Belgium"), ("portugal", "Portugal", "Portugal"),
    ("ireland", "Irlanda", "Ireland"), ("austria", "Áustria", "Austria"), ("sweden", "Suécia", "Sweden"),
    ("norway", "Noruega", "Norway"), ("denmark", "Dinamarca", "Denmark"), ("finland", "Finlândia", "Finland"),
    ("poland", "Polônia", "Poland"), ("turkey", "Turquia", "Turkey"), ("israel", "Israel", "Israel"),
    ("ksa", "Arábia Saudita", "Saudi Arabia"), ("rsa", "África do Sul", "South Africa"), ("japan", "Japão", "Japan"),
    ("china", "China (A-shares)", "China (A-shares)"), ("hongkong", "Hong Kong", "Hong Kong"), ("taiwan", "Taiwan", "Taiwan"),
    ("korea", "Coreia do Sul", "South Korea"), ("india", "Índia", "India"), ("singapore", "Singapura", "Singapore"),
    ("indonesia", "Indonésia", "Indonesia"), ("malaysia", "Malásia", "Malaysia"), ("thailand", "Tailândia", "Thailand"),
    ("australia", "Austrália", "Australia"), ("newzealand", "Nova Zelândia", "New Zealand"),
]
MARKET_IDS = {m[0] for m in MARKETS}

# id, label pt, label en, filters, sort, desc, extra columns
PRESETS = [
    ("value", "Valor", "Value", [("pe", "between", [0, 15]), ("pb", "<", 2), ("mkt_cap", ">", 1e9)], "pe", False,
     ["ev_ebitda", "p_fcf"]),
    ("quality", "Qualidade", "Quality", [("roe", ">", 15), ("net_margin", ">", 10), ("debt_equity", "<", 1), ("mkt_cap", ">", 1e9)],
     "roe", True, ["net_margin", "debt_equity"]),
    ("momentum", "Momentum", "Momentum", [("perf_ytd", ">", 15), ("perf_1m", ">", 0), ("rsi", "between", [50, 75]),
                                          ("mkt_cap", ">", 1e9)], "perf_ytd", True, ["perf_1m", "perf_6m", "perf_1y"]),
    ("dividend", "Dividendos", "Dividend", [("div_yield", ">", 4), ("payout", "between", [0, 90]), ("mkt_cap", ">", 1e9)],
     "div_yield", True, ["payout"]),
    ("oversold", "RSI sobrevendido", "Oversold RSI", [("rsi", "<", 30), ("mkt_cap", ">", 2e9)], "rsi", False, ["perf_1m", "rel_vol"]),
    ("large", "Grandes empresas", "Large caps", [("mkt_cap", ">", 1e10)], "mkt_cap", True, ["revenue", "perf_1y"]),
]

# ------------------------------------------------------------------ TradingView symbol -> PersonalBB id

US_EXCHANGES = {"NASDAQ", "NYSE", "AMEX", "NYSE ARCA", "ARCA", "CBOE", "BATS", "OTC"}
B3_EXCHANGES = {"BMFBOVESPA", "BOVESPA", "B3"}
# TradingView exchange -> Yahoo suffix (every value is in sources/yahoo.SUFFIXES; test_geqs checks it).
EXCHANGE_SUFFIX = {
    "TSX": "TO", "TSXV": "V", "NEO": "NE", "CSE": "CN", "BMV": "MX", "BCBA": "BA", "BCS": "SN",
    "LSE": "L", "LSIN": "IL", "XETR": "DE", "FWB": "F", "BER": "BE", "DUS": "DU", "HAM": "HM", "HAN": "HA", "MUN": "MU",
    "SWB": "SG", "MIL": "MI", "BME": "MC", "SIX": "SW", "VIE": "VI", "OMXSTO": "ST", "OSL": "OL", "OMXCOP": "CO",
    "OMXHEX": "HE", "OMXICE": "IC", "OMXTSE": "TL", "OMXRSE": "RG", "OMXVSE": "VS", "ATHEX": "AT", "GPW": "WA",
    "PSECZ": "PR", "BET": "BD", "BVB": "RO", "BIST": "IS",
    "TSE": "T", "HKEX": "HK", "SSE": "SS", "SZSE": "SZ", "KRX": "KS", "TWSE": "TW", "TPEX": "TWO", "SGX": "SI", "ASX": "AX",
    "NZX": "NZ", "NSE": "NS", "BSE": "BO", "IDX": "JK", "MYX": "KL", "SET": "BK",
    "TASE": "TA", "JSE": "JO", "TADAWUL": "SR", "QSE": "QA", "KSE": "KW", "EGX": "CA",
}
# Euronext is one TradingView exchange for five markets: the suffix comes from the market scanned or the country.
EURONEXT = {"france": "PA", "netherlands": "AS", "belgium": "BR", "portugal": "LS", "ireland": "IR"}
_B3 = re.compile(r"^[A-Z]{4}\d{1,2}[A-Z]?$")
_YAHOO_BASE = re.compile(r"^[A-Z0-9][A-Z0-9&-]*$")


def to_id(symbol: str, market: str | None = None, country: str | None = None) -> str | None:
    """'BMFBOVESPA:PETR4' -> 'PETR4'; 'NASDAQ:AAPL' -> 'AAPL.US'; 'XETR:SAP' -> 'SAP.DE'; 'TSE:7203' -> '7203.T';
    'HKEX:700' -> '0700.HK'; 'BMV:AMX/B' -> 'AMXB.MX'; 'OMXCOP:NOVO_B' -> 'NOVO-B.CO'. None when unmapped."""
    exch, _, tk = (symbol or "").upper().partition(":")
    if not tk:
        return None
    if exch in B3_EXCHANGES:
        return tk if _B3.match(tk) else None
    if exch in US_EXCHANGES:
        base = re.sub(r"[./_ ]", "-", tk)
        return f"{base}.US" if re.fullmatch(r"[A-Z0-9][A-Z0-9-]*", base) else None
    if exch == "EURONEXT":
        sfx = EURONEXT.get((market or "").lower()) or EURONEXT.get((country or "").lower()) or "PA"
    else:
        sfx = EXCHANGE_SUFFIX.get(exch)
    if not sfx:
        return None
    if exch == "BMV":
        base = tk.replace("/", "").replace("*", "")
    elif exch == "HKEX" and tk.isdigit():
        base = tk.zfill(4)
    else:
        base = re.sub(r"[./_ ]", "-", tk)
    return f"{base}.{sfx}" if _YAHOO_BASE.match(base) else None


def tv_url(symbol: str) -> str:
    return f"https://www.tradingview.com/symbols/{symbol.replace(':', '-')}/"


def rating_label(x: float | None) -> str | None:
    """TradingView's technical rating buckets for Recommend.All (-1 … 1)."""
    if x is None:
        return None
    return ("Venda forte" if x < -0.5 else "Venda" if x < -0.1 else "Neutro" if x <= 0.1 else "Compra" if x <= 0.5
            else "Compra forte")


# ------------------------------------------------------------------ request building

_MULT = {"K": 1e3, "M": 1e6, "B": 1e9, "BI": 1e9, "T": 1e12, "TRI": 1e12, "MI": 1e6, "MIL": 1e3}


def number(v) -> float:
    """12, '12,5', '10B', '2.5 tri', '15%' -> float."""
    if isinstance(v, bool):
        raise ValueError("valor numérico inválido / invalid numeric value")
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().upper().replace("%", "").replace(" ", "")
    try:
        return float(s.replace(",", "."))
    except ValueError:
        pass
    m = re.fullmatch(r"(-?\d+(?:[.,]\d+)?)([A-Z]*)", s)
    if not m or (m.group(2) and m.group(2) not in _MULT):
        raise ValueError(f"valor numérico inválido: {v!r} / invalid numeric value: {v!r}")
    return float(m.group(1).replace(",", ".")) * _MULT.get(m.group(2), 1.0)


def tv_filter(field: str, op: str, value) -> dict:
    spec = BY_KEY.get(field)
    if not spec:
        raise ValueError(f"campo desconhecido: {field} / unknown field: {field}")
    if op not in OPS:
        raise ValueError(f"operador desconhecido: {op} / unknown operator: {op}")
    text = spec[4] == "text"
    if text and op not in TEXT_OPS:
        raise ValueError(f"operador {op} não vale para o campo de texto {field} / operator {op} does not apply to text field {field}")
    if not text and op not in NUM_OPS:
        raise ValueError(f"operador {op} não vale para o campo numérico {field} / operator {op} does not apply to numeric field {field}")
    if op == "between":
        parts = value if isinstance(value, (list, tuple)) else re.split(r"\s*(?:;|\.\.|–|a)\s*", str(value).strip())
        if len(parts) != 2:
            raise ValueError(f"'entre' precisa de dois valores (ex.: 10;20) em {field} / 'entre' (between) needs two values (e.g. 10;20) in {field}")
        lo, hi = sorted((number(parts[0]), number(parts[1])))
        right = [lo, hi]
    elif op == "in":
        right = [x.strip() for x in (value if isinstance(value, (list, tuple)) else str(value).split(",")) if str(x).strip()]
        if not right:
            raise ValueError(f"lista vazia em {field} / empty list in {field}")
    elif text:
        right = str(value).strip()
        if not right:
            raise ValueError(f"valor vazio em {field} / empty value in {field}")
    else:
        right = number(value)
    return {"left": spec[1], "operation": OPS[op], "right": right}


def build(req: dict) -> tuple[str, list[str], list[dict], str | None, bool, int]:
    """(market, field keys, TradingView filters, sort column, desc, limit) from a GEQS request."""
    market = str(req.get("market") or "america").lower()
    if market not in MARKET_IDS:
        raise ValueError(f"mercado desconhecido: {market} / unknown market: {market}")
    cols = [c for c in (req.get("columns") or DEFAULT_COLUMNS) if c in BY_KEY]
    keys = list(dict.fromkeys([*ID_COLUMNS, *cols]))
    filters = [{"left": "is_primary", "operation": "equal", "right": True},
               {"left": "type", "operation": "in_range", "right": ["stock", "dr"] if req.get("include_dr") else ["stock"]}]
    if market == "america":  # US preferreds and depositary units of preferreds (ZIONP, TXCP/PB) crowd every screen
        filters.append({"left": "subtype", "operation": "not_in_range", "right": ["preferred"]})
    for f in req.get("filters") or []:
        if not isinstance(f, dict) or not f.get("field"):
            continue
        if f.get("value") in (None, "") and f.get("op") != "in":
            continue  # a row being typed
        filters.append(tv_filter(str(f["field"]), str(f.get("op") or ">"), f.get("value")))
        if f["field"] not in keys:
            keys.append(f["field"])  # filtered fields are always shown
    sort = req.get("sort") or "mkt_cap"
    if sort not in BY_KEY:
        raise ValueError(f"campo de ordenação desconhecido: {sort} / unknown sort field: {sort}")
    if sort not in keys:
        keys.append(sort)
    try:
        limit = max(1, min(LIMIT_MAX, int(req.get("limit") or 100)))
    except (TypeError, ValueError):
        raise ValueError("limite inválido / invalid limit") from None
    return market, keys, filters, BY_KEY[sort][1], bool(req.get("desc", True)), limit


def rows_out(rows: list[dict], keys: list[str], market: str) -> list[dict]:
    out = []
    for r in rows:
        row = {"tv": r["symbol"], "url": tv_url(r["symbol"])}
        for k in keys:
            row[k] = r.get(BY_KEY[k][1])
        row["id"] = to_id(r["symbol"], market, row.get("country"))
        row["rating_label"] = rating_label(row.get("rating"))
        out.append(row)
    return out


def _fixture(keys: list[str]) -> list[dict]:
    base = [("NASDAQ:AAPL", "AAPL", "Apple Inc. (FIXTURE)", "NASDAQ", "United States", "USD", 3.1e12),
            ("XETR:SAP", "SAP", "SAP SE (FIXTURE)", "XETR", "Germany", "EUR", 2.5e11),
            ("TSE:7203", "7203", "Toyota Motor Corp. (FIXTURE)", "TSE", "Japan", "JPY", 2.4e11)]
    return [{"symbol": s, "name": tk, "description": nm, "exchange": ex, "country": c, "currency": cur, "market_cap_basic": cap}
            for s, tk, nm, ex, c, cur, cap in base]


def h_scan(body):
    market, keys, filters, sort, desc, limit = build(body or {})
    columns = [BY_KEY[k][1] for k in keys]
    if config.MODE == "fixtures":
        return {"market": market, "total": 3, "rows": rows_out(_fixture(keys), keys, market), "columns": keys, "empty_fields": [],
                "source": "FIXTURE", "ingested_at": None, "stale": False, "fixture": True}
    req = tvs.body(columns, filters, sort, desc, limit, market)
    key = "geqs:" + hashlib.sha1(json.dumps(req, sort_keys=True).encode("utf-8")).hexdigest()[:20]
    store.db()
    (total, rows), ingested, stale = cached(key, TTL, lambda: tvs.scan(market, columns, filters, sort, desc, limit))
    out = rows_out(rows, keys, market)
    if out and all(r.get("ticker") is None for r in out):
        raise SourceError(tvs.SOURCE, "a coluna 'name' veio vazia em todas as linhas — o endpoint mudou / the 'name' column came back empty on every row — the endpoint changed")
    empty = [k for k in keys if out and all(r.get(k) is None for r in out) and k not in ("ticker", "name")]
    return {"market": market, "total": total, "rows": out, "columns": keys, "empty_fields": empty, "source": tvs.SOURCE,
            "ingested_at": ingested, "stale": stale, "fixture": False}


def h_meta(_q):
    return {
        "markets": [{"id": m, "pt": pt, "en": en} for m, pt, en in MARKETS],
        "fields": [{"key": k, "pt": pt, "en": en, "kind": kind} for k, _, pt, en, kind in FIELDS],
        "ops": {"text": list(TEXT_OPS), "num": list(NUM_OPS)},
        "presets": [{"id": i, "pt": pt, "en": en, "filters": [{"field": f, "op": o, "value": v} for f, o, v in fl],
                     "sort": s, "desc": d, "columns": list(dict.fromkeys([*DEFAULT_COLUMNS, *extra]))}
                    for i, pt, en, fl, s, d, extra in PRESETS],
        "default_columns": DEFAULT_COLUMNS,
        "source": tvs.SOURCE, "licence": "API não oficial do TradingView — uso pessoal, não distribuir",
    }


# ------------------------------------------------------------------ saved screens (state database)

def _saved() -> list[dict]:
    raw = store.kv_get(SAVED_KEY)
    try:
        data = json.loads(raw) if raw else []
    except ValueError:
        data = []
    return data if isinstance(data, list) else []


def h_saved(_q):
    return {"screens": _saved()}


def h_save(body):
    name = str((body or {}).get("name") or "").strip()[:60]
    if not name:
        raise ValueError("dê um nome à tela / give the screen a name")
    screen = (body or {}).get("screen") or {}
    build(screen)  # validate before keeping it
    keep = {k: screen.get(k) for k in ("market", "filters", "columns", "sort", "desc", "limit", "include_dr") if k in screen}
    items = [s for s in _saved() if s.get("name") != name] + [{"name": name, "screen": keep}]
    store.kv_set(SAVED_KEY, json.dumps(items, ensure_ascii=False))
    return {"screens": items}


def h_delete(body):
    name = str((body or {}).get("name") or "")
    items = [s for s in _saved() if s.get("name") != name]
    store.kv_set(SAVED_KEY, json.dumps(items, ensure_ascii=False))
    return {"screens": items}


ROUTES_GET = [
    (r"^/api/geqs/meta$", h_meta),
    (r"^/api/geqs/saved$", h_saved),
]
ROUTES_POST = [
    (r"^/api/geqs/scan$", h_scan),
    (r"^/api/geqs/saved$", h_save),
    (r"^/api/geqs/saved/delete$", h_delete),
]
