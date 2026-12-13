"""World bond and emerging markets screens (docs/worldmkts.md).

GET /api/worldyields?set=all|dm|em        WB / WBX / WBMV / WBI (E = emerging): 10-year and 2-year sovereign yields of
        about 55 countries with 1-day, 1-week, 1-month, year-to-date and 1-year changes in basis points, slope and
        spreads to the US and Germany
GET /api/worldcurve?country=BR            the tenors TradingView carries for one country
GET /api/bondindices                      WBIX: ICE BofA total-return and spread indices (FRED) and bond ETFs
GET /api/indexfutures                     WEIF: front futures of the world's stock indices
GET /api/emmonitor?set=em|dm|all          EMKT / EMG / EMMV: equity index, currency and 10-year yield, live (delayed),
        plus the EM regions (LatAm, Asia, EMEA) as medians of their countries (computed)
GET /api/emvalue?set=em|dm|all            MRV: real yield, carry vs the US, real effective exchange rate vs its own
        10 years, country risk premium and 1-year equity return, with a cross-sectional score
GET /api/emstocks?country=IN|EM           EMEQ: the largest listed companies of one emerging market (or all of them)

Sources: TradingView scanner (yields TVC:<CC>10Y, index, FX and futures quotes, stock screener; unofficial, delayed,
personal use), FRED (ICE BofA indices, public CSV), BIS (CPI, policy rate, real effective exchange rate), Damodaran
(country risk premium). Yield changes in basis points are computed here from the percentage changes the screener
reports on the yield level. ETF returns are price only. A figure a source does not give stays blank. Fixtures mode:
synthetic, labelled FIXTURE.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from statistics import median

from . import config, countryref, eqrp, fixtures, macrofetch
from .kvcache import cached
from .net import SourceError, now_iso, post_json
from .sources import fred, tradingview_scanner as tv

QUOTE_TTL = 600
PERF = ["close", "change", "change_abs", "Perf.W", "Perf.1M", "Perf.YTD", "Perf.Y", "update_mode", "description", "price_52_week_low", "price_52_week_high"]

# Countries beyond countryref (iso2: pt, en, emerging)
EXTRA = {"PT": ("Portugal", "Portugal", False), "NL": ("Holanda", "Netherlands", False), "BE": ("Bélgica", "Belgium", False),
         "AT": ("Áustria", "Austria", False), "IE": ("Irlanda", "Ireland", False), "GR": ("Grécia", "Greece", False),
         "FI": ("Finlândia", "Finland", False), "DK": ("Dinamarca", "Denmark", False),
         "VN": ("Vietnã", "Vietnam", True), "EG": ("Egito", "Egypt", True), "NG": ("Nigéria", "Nigeria", True),
         "KE": ("Quênia", "Kenya", True), "PK": ("Paquistão", "Pakistan", True), "BD": ("Bangladesh", "Bangladesh", True),
         "QA": ("Catar", "Qatar", True), "AE": ("Emirados Árabes", "United Arab Emirates", True)}
INDEX = {"US": "SP:SPX", "CA": "TSX:TSX", "BR": "BMFBOVESPA:IBOV", "MX": "BMV:ME", "CO": "BVC:ICOLCAP", "CN": "SSE:000300",
         "HK": "TVC:HSI", "IN": "NSE:NIFTY", "ID": "IDX:COMPOSITE", "KR": "KRX:KOSPI", "TW": "TWSE:IX0001",
         "TH": "SET:SET", "MY": "FTSEMYX:FBMKLCI", "PH": "PSE:PSEI", "VN": "HOSE:VNINDEX", "PL": "GPW:WIG20",
         "CZ": "PSECZ:PX", "HU": "BET:BUX", "RO": "BVB:BET", "TR": "BIST:XU100", "ZA": "JSE:J200",
         "SA": "TADAWUL:TASI", "AE": "DFM:DFMGI", "QA": "QSE:GNRI", "EG": "EGX:EGX30", "PK": "PSX:KSE100",
         "BD": "DSEBD:DSEX", "DE": "XETR:DAX", "FR": "TVC:CAC40", "GB": "TVC:UKX", "XM": "TVC:SX5E", "JP": "TVC:NI225",
         "IT": "INDEX:FTSEMIB", "ES": "BME:IBC", "CH": "SIX:SMI", "SE": "OMXSTO:OMXS30", "NZ": "NZX:NZ50G",
         "IL": "TASE:TA35", "SG": "TVC:STI"}
# Yahoo symbols for the indices TradingView does not serve
YAHOO_INDEX = {"AR": "^MERV", "CL": "^IPSA", "PE": "^SPBLPGPT", "AU": "^AXJO", "RU": "IMOEX.ME"}
EUR_MEMBERS = {"DE", "FR", "IT", "ES", "PT", "NL", "BE", "AT", "IE", "GR", "FI"}
CCY = {"PT": "EUR", "NL": "EUR", "BE": "EUR", "AT": "EUR", "IE": "EUR", "GR": "EUR", "FI": "EUR", "DK": "DKK", "VN": "VND",
       "EG": "EGP", "NG": "NGN", "KE": "KES", "PK": "PKR", "BD": "BDT", "QA": "QAR", "AE": "AED"}
TENORS = [("1M", "01MY"), ("3M", "03MY"), ("6M", "06MY"), ("1Y", "01Y"), ("2Y", "02Y"), ("3Y", "03Y"), ("5Y", "05Y"),
          ("7Y", "07Y"), ("10Y", "10Y"), ("20Y", "20Y"), ("30Y", "30Y")]
SETS = ("all", "dm", "em")

# (key, FRED total return id, FRED option-adjusted spread id, pt, en)
ICE = (("US_CORP", "BAMLCC0A0CMTRIV", "BAMLC0A0CM", "Crédito IG dos EUA", "US investment grade"),
       ("US_HY", "BAMLHYH0A0HYM2TRIV", "BAMLH0A0HYM2", "High yield dos EUA", "US high yield"),
       ("EU_HY", "BAMLHE00EHYITRIV", "BAMLHE00EHYIOAS", "High yield do euro", "Euro high yield"),
       ("EM_CORP", "BAMLEMCBPITRIV", "BAMLEMCBPIOAS", "Emergentes, empresas (US$)", "EM corporates (USD)"),
       ("EM_HY", "BAMLEMHBHYCRPITRIV", "BAMLEMHBHYCRPIOAS", "Emergentes high yield", "EM high yield"),
       ("EM_LATAM", "BAMLEMRLCRPILATRIV", "BAMLEMRLCRPILAOAS", "América Latina (US$)", "Latin America (USD)"),
       ("EM_ASIA", "BAMLEMRACRPIASIATRIV", "BAMLEMRACRPIASIAOAS", "Ásia (US$)", "Asia (USD)"),
       ("EM_EMEA", "BAMLEMRECRPIEMEATRIV", "BAMLEMRECRPIEMEAOAS", "Europa/Oriente Médio/África (US$)", "EMEA (USD)"),
       ("EM_PUBLIC", "BAMLEMPBPUBSICRPITRIV", "BAMLEMPBPUBSICRPIOAS", "Emergentes, setor público (US$)",
        "EM public sector (USD)"))
# (symbol, group pt, group en, pt, en)
ETFS = (("AMEX:AGG", "Global", "Global", "Agregado dos EUA (AGG)", "US aggregate (AGG)"),
        ("NASDAQ:SHY", "EUA", "US", "Treasuries 1–3 anos (SHY)", "Treasuries 1–3y (SHY)"),
        ("NASDAQ:IEF", "EUA", "US", "Treasuries 7–10 anos (IEF)", "Treasuries 7–10y (IEF)"),
        ("NASDAQ:TLT", "EUA", "US", "Treasuries 20+ anos (TLT)", "Treasuries 20+y (TLT)"),
        ("AMEX:TIP", "EUA", "US", "Treasuries indexados (TIP)", "TIPS (TIP)"),
        ("AMEX:BWX", "Global", "Global", "Governos fora dos EUA (BWX)", "Non-US governments (BWX)"),
        ("NASDAQ:BNDX", "Global", "Global", "Agregado fora dos EUA, hedge (BNDX)", "Non-US aggregate, hedged (BNDX)"),
        ("AMEX:WIP", "Global", "Global", "Indexados globais (WIP)", "Global linkers (WIP)"),
        ("NASDAQ:EMB", "Emergentes", "Emerging", "Soberanos emergentes US$ (EMB)", "EM sovereign USD (EMB)"),
        ("AMEX:EMLC", "Emergentes", "Emerging", "Soberanos emergentes moeda local (EMLC)", "EM sovereign local (EMLC)"),
        ("BMFBOVESPA:IRFM11", "Brasil", "Brazil", "Prefixados (IRFM11)", "Fixed rate (IRFM11)"),
        ("BMFBOVESPA:IMAB11", "Brasil", "Brazil", "Indexados IPCA (IMAB11)", "Inflation linked (IMAB11)"),
        ("BMFBOVESPA:LFTS11", "Brasil", "Brazil", "Tesouro Selic (LFTS11)", "Selic floaters (LFTS11)"))
# (symbol, country, index pt, index en)
FUTURES = (("CME_MINI:ES1!", "US", "S&P 500", "S&P 500"), ("CME_MINI:NQ1!", "US", "Nasdaq 100", "Nasdaq 100"),
           ("CBOT_MINI:YM1!", "US", "Dow Jones", "Dow Jones"), ("CME_MINI:RTY1!", "US", "Russell 2000", "Russell 2000"),
           ("CBOE:VX1!", "US", "VIX", "VIX"), ("TMX:SXF1!", "CA", "S&P/TSX 60", "S&P/TSX 60"),
           ("BMFBOVESPA:IND1!", "BR", "Ibovespa", "Ibovespa"), ("BMFBOVESPA:WIN1!", "BR", "Ibovespa mini", "Mini Ibovespa"),
           ("EUREX:FESX1!", "XM", "Euro Stoxx 50", "Euro Stoxx 50"), ("EUREX:FXXP1!", "XM", "Stoxx Europe 600", "Stoxx Europe 600"),
           ("EUREX:FDAX1!", "DE", "DAX", "DAX"), ("EURONEXT:FCE1!", "FR", "CAC 40", "CAC 40"),
           ("ICEEUR:Z1!", "GB", "FTSE 100", "FTSE 100"), ("EUREX:FSMI1!", "CH", "SMI", "SMI"),
           ("EURONEXT:FTI1!", "NL", "AEX", "AEX"), ("OSE:NK2251!", "JP", "Nikkei 225 (Osaka)", "Nikkei 225 (Osaka)"),
           ("CME:NKD1!", "JP", "Nikkei 225 (CME, US$)", "Nikkei 225 (CME, USD)"), ("SGX:NK1!", "JP", "Nikkei 225 (SGX)", "Nikkei 225 (SGX)"),
           ("HKEX:HSI1!", "HK", "Hang Seng", "Hang Seng"), ("HKEX:HHI1!", "CN", "Hang Seng China (HSCEI)", "Hang Seng China (HSCEI)"),
           ("SGX:CN1!", "CN", "FTSE China A50", "FTSE China A50"), ("CFFEX:IF1!", "CN", "CSI 300", "CSI 300"),
           ("NSE:NIFTY1!", "IN", "Nifty 50", "Nifty 50"), ("NSEIX:NIFTY1!", "IN", "GIFT Nifty", "GIFT Nifty"),
           ("KRX:K2I1!", "KR", "KOSPI 200", "KOSPI 200"), ("TAIFEX:TXF1!", "TW", "TAIEX", "TAIEX"),
           ("TFEX:S501!", "TH", "SET50", "SET50"), ("ASX24:AP1!", "AU", "ASX SPI 200", "ASX SPI 200"))
REGIONS = (("latam", "América Latina", "Latin America", ("BR", "MX", "AR", "CL", "CO", "PE")),
           ("asia", "Ásia emergente", "Emerging Asia", ("CN", "IN", "ID", "KR", "TW", "TH", "MY", "PH", "VN", "PK", "BD")),
           ("emea", "Europa emergente, Oriente Médio e África", "EMEA",
            ("PL", "CZ", "HU", "RO", "TR", "RU", "ZA", "SA", "AE", "QA", "EG", "NG", "KE")))
STOCK_MARKETS = {"BR": "brazil", "MX": "mexico", "AR": "argentina", "CL": "chile", "CO": "colombia", "PE": "peru",
                 "CN": "china", "IN": "india", "ID": "indonesia", "KR": "korea", "TW": "taiwan", "TH": "thailand",
                 "MY": "malaysia", "PH": "philippines", "VN": "vietnam", "PL": "poland", "TR": "turkey", "ZA": "rsa",
                 "SA": "ksa", "AE": "uae", "QA": "qatar", "EG": "egypt", "HU": "hungary", "CZ": "czech", "GR": "greece",
                 "RO": "romania", "HK": "hongkong", "RU": "russia", "PK": "pakistan"}
STOCK_COLS = ["name", "description", "close", "change", "Perf.1M", "Perf.YTD", "Perf.Y", "market_cap_basic",
              "price_earnings_ttm", "price_book_fq", "dividends_yield_current", "volume", "sector", "currency"]


# ------------------------------------------------------------------ countries

def countries(which: str = "all") -> dict[str, dict]:
    out = {}
    for iso, c in countryref.COUNTRIES.items():
        out[iso] = {"code": iso, "name": [c["pt"], c["en"]], "em": c["em"], "ccy": c["ccy"]}
    for iso, (pt, en, em) in EXTRA.items():
        out[iso] = {"code": iso, "name": [pt, en], "em": em, "ccy": CCY[iso]}
    return {k: v for k, v in out.items() if which == "all" or v["em"] == (which == "em")}


def _set(q) -> str:
    v = q.get("set") or "all"
    v = (v[0] if isinstance(v, list) else v).lower()
    v = {"e": "em", "d": "dm"}.get(v, v)
    if v not in SETS:
        raise ValueError(f"set: {', '.join(SETS)}")
    return v


def _param(q, key: str, default: str = "") -> str:
    v = q.get(key)
    v = v[0] if isinstance(v, list) else v
    return (v or default).strip().upper()


# ------------------------------------------------------------------ pure

def num(x) -> float | None:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) and x == x else None


def bp_change(level: float | None, pct: float | None) -> float | None:
    """Change in basis points of a yield now at `level` (%) that moved `pct` percent of its old level."""
    if level is None or pct is None:
        return None
    base = 1 + pct / 100
    return None if base <= 0 else round((level - level / base) * 100, 1)


def yield_quote(row: dict | None) -> dict | None:
    if not row or num(row.get("close")) is None:
        return None
    y = num(row["close"])
    d1 = num(row.get("change_abs"))
    return {"y": round(y, 3), "d1_bp": None if d1 is None else round(d1 * 100, 1), "w1_bp": bp_change(y, num(row.get("Perf.W"))),
            "m1_bp": bp_change(y, num(row.get("Perf.1M"))), "ytd_bp": bp_change(y, num(row.get("Perf.YTD"))),
            "y1_bp": bp_change(y, num(row.get("Perf.Y")))}


def price_quote(row: dict | None) -> dict | None:
    if not row or num(row.get("close")) is None:
        return None
    return {"last": num(row["close"]), "d1_pct": num(row.get("change")), "m1_pct": num(row.get("Perf.1M")),
            "ytd_pct": num(row.get("Perf.YTD")), "y1_pct": num(row.get("Perf.Y"))}


def fx_quote(row: dict | None) -> dict | None:
    """A quote of USDxxx (currency per dollar) turned into the currency's own move against the dollar."""
    q = price_quote(row)
    if q is None:
        return None
    def inverse(p):
        return None if p is None or p <= -100 else round((1 / (1 + p / 100) - 1) * 100, 2)
    return {"last": q["last"], **{k: inverse(q[k]) for k in ("d1_pct", "m1_pct", "ytd_pct", "y1_pct")}}


def zscore(series: dict[str, float] | None) -> tuple[float | None, float | None]:
    """(last value, z-score of the last value against the whole series)."""
    if not series or len(series) < 24:
        return None, None
    values = [series[m] for m in sorted(series)]
    mean = sum(values) / len(values)
    sd = (sum((v - mean) ** 2 for v in values) / (len(values) - 1)) ** 0.5
    return values[-1], (None if sd == 0 else round((values[-1] - mean) / sd, 2))


def rank_score(rows: list[dict]) -> None:
    """A cross-sectional score in [-1, 1]: the mean of the ranks of real yield (higher is cheaper), carry (higher),
    REER z-score (lower), country risk premium (higher pays more) and 1-year equity return (lower is cheaper)."""
    keys = (("real_yield", 1), ("carry_bp", 1), ("reer_z", -1), ("crp", 1), ("equity_y1", -1))
    for key, sign in keys:
        have = sorted((r for r in rows if r.get(key) is not None), key=lambda r: r[key] * sign)
        if len(have) < 3:
            continue
        for i, r in enumerate(have):
            r.setdefault("_ranks", []).append(2 * i / (len(have) - 1) - 1)
    for r in rows:
        ranks = r.pop("_ranks", [])
        r["score"] = round(sum(ranks) / len(ranks), 2) if len(ranks) >= 3 else None
        r["score_inputs"] = len(ranks)


# ------------------------------------------------------------------ fetching

def _fixture_rows(tickers: list[str], level_of) -> dict[str, dict]:
    out = {}
    for t in tickers:
        seed = sum((i + 1) * ord(c) for i, c in enumerate(t))
        level = level_of(t, seed)
        out[t] = {"symbol": t, "close": level, "change": (seed % 9 - 4) / 5, "change_abs": (seed % 9 - 4) / 100,
                  "Perf.W": (seed % 7 - 3) / 2, "Perf.1M": (seed % 11 - 5) / 1.5, "Perf.YTD": (seed % 13 - 6) * 1.5,
                  "Perf.Y": (seed % 17 - 8) * 1.7, "update_mode": "FIXTURE", "description": t}
    return out


def quotes(key: str, tickers: list[str], level_of=lambda t, s: 2 + s % 700 / 100) -> tuple[dict, str | None, bool]:
    """{symbol: row} of the screener for a list of symbols; symbols it does not know are absent."""
    if config.MODE == "fixtures":
        return _fixture_rows(tickers, level_of), None, False

    def fetch():
        _, rows = tv.scan("global", PERF, [], limit=len(tickers), usd=False, symbols={"tickers": tickers}, markets=[])
        if not rows:
            raise SourceError(tv.SOURCE, "o screener não devolveu nenhum símbolo / the screener returned no symbol")
        return {r["symbol"]: r for r in rows}

    return cached(f"wmk:{key}", QUOTE_TTL, fetch)


def _meta(ingested, stale, source=tv.SOURCE, url=tv.URL) -> dict:
    fix = config.MODE == "fixtures"
    return {"source": fixtures.SOURCE if fix else source, "url": None if fix else url, "ingested_at": ingested,
            "stale": stale, "fixture": fix, "fetched_at": now_iso()}


def world_yields(which: str, tenor: str = "10Y") -> tuple[list[dict], str | None, bool]:
    ctry = countries("all")
    ctry = {k: v for k, v in ctry.items() if k != "XM"}
    if tenor not in ("02Y", "05Y", "10Y", "30Y"):
        raise ValueError("tenor: 02Y, 05Y, 10Y, 30Y")
    symbols = dict.fromkeys((tenor, tenor[:-1], "10Y", "02Y"))
    tickers = [f"TVC:{iso}{t}" for iso in ctry for t in symbols]
    got, ingested, stale = quotes(f"benchmarks:{tenor}", tickers)
    us, de = (yield_quote(got.get(f"TVC:{iso}{tenor}")) for iso in ("US", "DE"))
    rows = []
    for iso, c in ctry.items():
        ten, two = yield_quote(got.get(f"TVC:{iso}10Y")), yield_quote(got.get(f"TVC:{iso}02Y"))
        symbol = f"TVC:{iso}{tenor}"
        raw = got.get(symbol) or {}
        price = got.get(symbol[:-1]) or {}
        current = yield_quote(raw)
        if current is None or not (which == "all" or c["em"] == (which == "em")):
            continue
        rows.append({**c, **current, "symbol": symbol, "description": raw.get("description"),
                     "price": num(price.get("close")), "price_change": num(price.get("change_abs")),
                     "low": num(raw.get("price_52_week_low")), "high": num(raw.get("price_52_week_high")),
                     "y10": ten["y"] if ten else None, "y2": two["y"] if two else None,
                     "slope_bp": round((ten["y"] - two["y"]) * 100, 1) if ten and two else None,
                     "vs_us_bp": None if us is None or iso == "US" else round((current["y"] - us["y"]) * 100, 1),
                     "vs_de_bp": None if de is None or iso == "DE" else round((current["y"] - de["y"]) * 100, 1)})
    rows.sort(key=lambda r: -r["y"])
    return rows, ingested, stale


def h_worldyields(q):
    which = _set(q)
    rows, ingested, stale = world_yields(which, _param(q, "tenor", "10Y"))
    return {"set": which, "rows": rows, **_meta(ingested, stale)}


def h_worldcurve(q):
    iso = countryref.resolve(_param(q, "country", "US")) or _param(q, "country", "US")[:2]
    tickers = [f"TVC:{iso}{sym}" for _, sym in TENORS]
    got, ingested, stale = quotes(f"curve:{iso}", tickers, lambda t, s: 3 + len(t) % 3 + s % 100 / 200)
    points = [{"tenor": label, **yq} for label, sym in TENORS if (yq := yield_quote(got.get(f"TVC:{iso}{sym}")))]
    if not points:
        raise LookupError(f"sem curva para {iso} / no curve for {iso}")
    c = countries().get(iso)
    return {"country": iso, "name": c["name"] if c else [iso, iso], "points": points, **_meta(ingested, stale)}


def _returns(series: list[tuple[str, float]]) -> dict:
    """Last value and changes over 1 day, 1 month, year to date and 1 year of a daily series."""
    if not series:
        return {"last": None, "date": None, "d1": None, "m1": None, "ytd": None, "y1": None}
    day, last = series[-1]

    def before(limit: str):
        got = [v for d, v in series if d <= limit]
        return got[-1] if got else None

    d = date.fromisoformat(day)
    return {"date": day, "last": last, "d1": series[-2][1] if len(series) > 1 else None,
            "m1": before((d - timedelta(days=30)).isoformat()), "ytd": before(f"{d.year - 1}-12-31"),
            "y1": before((d - timedelta(days=365)).isoformat())}


def ice_row(key: str, pt: str, en: str, tr: list, oas: list) -> dict:
    t, o = _returns(tr), _returns(oas)
    pct = lambda base: None if not base or t["last"] is None else round((t["last"] / base - 1) * 100, 2)
    bp = lambda base: None if base is None or o["last"] is None else round((o["last"] - base) * 100, 0)
    return {"key": key, "name": [pt, en], "date": t["date"], "level": t["last"], "d1_pct": pct(t["d1"]), "m1_pct": pct(t["m1"]),
            "ytd_pct": pct(t["ytd"]), "y1_pct": pct(t["y1"]), "oas_bp": None if o["last"] is None else round(o["last"] * 100, 0),
            "oas_m1_bp": bp(o["m1"]), "oas_y1_bp": bp(o["y1"])}


def credit_monitor():
    from .credit import US_OAS

    specs = list(US_OAS) + [(oas, pt, en, "em") for key, _, oas, pt, en in ICE
                            if key.startswith("EM_") and key != "EM_CORP"]
    start = date.today() - timedelta(days=365)
    ids = [sid for sid, *_ in specs]
    if config.MODE == "fixtures":
        series = {sid: [((start + timedelta(days=k)).isoformat(), 1 + i + k / 100)
                        for k in range(366)] for i, sid in enumerate(ids)}
        ingested, stale = None, False
    else:
        series, ingested, stale = fred.public_many(ids, start.isoformat())
    rows = [{"id": sid, "name": [pt, en], "group": group,
             "points": [[d, round(value * 100, 2)] for d, value in series.get(sid, [])]}
            for sid, pt, en, group in specs]
    return {"rows": rows, **_meta(ingested, stale, "ICE BofA / FRED", "https://fred.stlouisfed.org/")}


def h_bondindices(q):
    mode = _param(q, "mode")
    if mode == "FICM":
        return credit_monitor()
    if mode == "ETF":
        got, ingested, stale = quotes("credit-etf", ["AMEX:LQD", "AMEX:HYG", "NASDAQ:EMB"])
        return {"rows": [{"symbol": symbol, **pq, "low": num(row.get("price_52_week_low")),
                          "high": num(row.get("price_52_week_high"))}
                         for symbol, row in got.items() if (pq := price_quote(row))],
                **_meta(ingested, stale)}
    errors: dict[str, str] = {}
    series, ingested, stale = {}, None, False
    ids = [i for _, tr, oas, *_ in ICE for i in (tr, oas)]
    if config.MODE == "fixtures":
        start = date.today() - timedelta(days=420)
        series = {sid: [((start + timedelta(days=k)).isoformat(), round((100 if sid.endswith("TRIV") else 2) *
                                                                       (1 + (n % 5 - 2) * k / 20000), 3))
                        for k in range(420)] for n, sid in enumerate(ids)}
    else:
        try:
            series, ingested, stale = fred.public_many(ids, (date.today() - timedelta(days=420)).isoformat())
        except SourceError as e:
            errors["fred"] = str(e)
    indices = [r for key, tr, oas, pt, en in ICE
               if (r := ice_row(key, pt, en, series.get(tr) or [], series.get(oas) or []))["level"] is not None or r["oas_bp"] is not None]
    etfs, e_ing, e_stale = [], None, False
    try:
        got, e_ing, e_stale = quotes("bondetf", [s for s, *_ in ETFS], lambda t, s: 20 + s % 90)
        etfs = [{"symbol": s, "group": [gp, ge], "name": [pt, en], **pq}
                for s, gp, ge, pt, en in ETFS if (pq := price_quote(got.get(s)))]
    except SourceError as e:
        errors["etfs"] = str(e)
    if not indices and not etfs:
        raise SourceError("FRED / TradingView", "; ".join(errors.values()) or "sem dados / no data")
    return {"indices": indices, "etfs": etfs, "errors": errors, "ice_ingested_at": ingested, "ice_stale": stale,
            **_meta(e_ing, e_stale)}


def h_indexfutures(q):
    got, ingested, stale = quotes("futures", [s for s, *_ in FUTURES], lambda t, s: 1000 + s * 7 % 30000)
    spot, _, _ = quotes("futures-spot", sorted({INDEX[c] for _, c, *_ in FUTURES if c in INDEX}), lambda t, s: 1000 + s % 900)
    rows = []
    for sym, country, pt, en in FUTURES:
        pq = price_quote(got.get(sym))
        if pq is None:
            continue
        exchange = sym.split(":")[0]
        rows.append({"symbol": sym, "exchange": exchange, "country": country, "name": [pt, en], **pq,
                     "delayed": str((got.get(sym) or {}).get("update_mode") or "").startswith("delayed")})
    if not rows:
        raise SourceError(tv.SOURCE, "sem cotações de futuros / no futures quotes")
    return {"rows": rows, "spot": {k: price_quote(v) for k, v in spot.items()}, **_meta(ingested, stale)}


def _yahoo_index(iso: str) -> dict | None:
    from .countrypanel import equity
    row, _ = equity(YAHOO_INDEX[iso])
    return None if not row else {"last": row["last"], "d1_pct": None, "m1_pct": None, "ytd_pct": row["ytd_pct"], "y1_pct": row["y1_pct"]}


def market_board(which: str) -> tuple[list[dict], str | None, bool]:
    ctry = countries(which)
    index_t = [INDEX[i] for i in ctry if i in INDEX]
    fx_t = sorted({f"FX_IDC:USD{c['ccy']}" for c in ctry.values() if c["ccy"] != "USD"})
    y_t = [f"TVC:{i}10Y" for i in ctry if i != "XM"]
    got, ingested, stale = quotes(f"board:{which}", index_t + fx_t + y_t,
                                  lambda t, s: 2 + s % 800 / 100 if t.startswith("TVC:") and t.endswith("10Y") else 10 + s % 5000)
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {i: pool.submit(_yahoo_index, i) for i in ctry if i in YAHOO_INDEX}
    rows = []
    for iso, c in ctry.items():
        eq = price_quote(got.get(INDEX[iso])) if iso in INDEX else (jobs[iso].result() if iso in jobs else None)
        rows.append({**c, "index": INDEX.get(iso) or YAHOO_INDEX.get(iso), "equity": eq,
                     "fx": fx_quote(got.get(f"FX_IDC:USD{c['ccy']}")), "y10": yield_quote(got.get(f"TVC:{iso}10Y"))})
    return [r for r in rows if r["equity"] or r["fx"] or r["y10"]], ingested, stale


def region_of(code: str) -> str | None:
    """The EM region of a country (LatAm, Asia or EMEA); None for a developed market."""
    return next((key for key, _, _, members in REGIONS if code in members), None)


def _median(values) -> float | None:
    have = [v for v in values if v is not None]
    return round(median(have), 2) if have else None


def region_rows(rows: list[dict]) -> list[dict]:
    """Regional view of the EM rows: the median of each measure across the countries of a region that have it
    (computed; equal weight, not a market-cap index), with the number of countries behind it."""
    out = []
    for key, pt, en, members in REGIONS:
        got = [r for r in rows if r["code"] in members]
        if not got:
            continue
        out.append({"region": key, "name": [pt, en], "n": len(got), "computed": True,
                    **{block: {k: _median((r[block] or {}).get(k) for r in got) for k in ("d1_pct", "m1_pct", "ytd_pct", "y1_pct")}
                       for block in ("equity", "fx")},
                    "y10": {k: _median((r["y10"] or {}).get(k) for r in got) for k in ("y", "d1_bp", "m1_bp", "ytd_bp", "y1_bp")}})
    return out


def h_emmonitor(q):
    which = _set(q) if q.get("set") else "em"
    rows, ingested, stale = market_board(which)
    rows = [{**r, "region": region_of(r["code"])} for r in rows]
    return {"set": which, "rows": rows, "regions": region_rows(rows), **_meta(ingested, stale)}


def h_emvalue(q):
    which = _set(q) if q.get("set") else "em"
    board, ingested, stale = market_board(which)
    errors: dict[str, str] = {}
    areas = sorted({countryref.policy_area(r["code"]) if r["code"] in EUR_MEMBERS else r["code"]
                    for r in board if r["code"] in countryref.COUNTRIES or r["code"] in EUR_MEMBERS} | {"US"})
    blocks = {}
    for key, fn in (("cpi", macrofetch.cpi), ("rates", macrofetch.policy_rates), ("reer", macrofetch.reer)):
        try:
            blocks[key], _ = fn(areas)
        except (SourceError, ValueError, KeyError) as e:
            blocks[key], errors[key] = {}, str(e)
    premium, meta = eqrp.countries_table()
    if meta.get("error"):
        errors["premium"] = meta["error"]
    premiums = eqrp.by_iso2(premium)
    us_rate = ((blocks["rates"].get("US") or {}).get("last") or [None, None])[1]
    rows = []
    for r in board:
        iso = r["code"]
        area = countryref.policy_area(iso) if iso in EUR_MEMBERS else iso
        month, cpi = macrofetch.latest(blocks["cpi"].get(iso) or blocks["cpi"].get(area))
        rate = ((blocks["rates"].get(area) or {}).get("last") or [None, None])[1]
        reer, z = zscore(blocks["reer"].get(iso))
        y10 = (r["y10"] or {}).get("y")
        rows.append({"code": iso, "name": r["name"], "em": r["em"], "y10": y10, "cpi": None if cpi is None else round(cpi, 2),
                     "cpi_month": month, "real_yield": None if y10 is None or cpi is None else round(y10 - cpi, 2),
                     "rate": rate, "carry_bp": None if rate is None or us_rate is None else round((rate - us_rate) * 100, 0),
                     "reer": reer, "reer_z": z, "crp": (premiums.get(iso) or {}).get("crp"),
                     "equity_y1": (r["equity"] or {}).get("y1_pct"), "fx_y1": (r["fx"] or {}).get("y1_pct")})
    rank_score(rows)
    rows.sort(key=lambda r: (r["score"] is None, -(r["score"] or 0)))
    return {"set": which, "rows": rows, "errors": errors, **_meta(ingested, stale)}


def _scan_stocks(markets: list[str], limit: int) -> list[dict]:
    body = tv.body(STOCK_COLS, [{"left": "is_primary", "operation": "equal", "right": True},
                                {"left": "type", "operation": "equal", "right": "stock"}], "market_cap_basic", True, limit,
                   "global", True, None, markets)
    payload = post_json(tv.API.format(market="global"), body, tv.SOURCE, timeout=30, headers=tv.HEADERS, idempotent=True)
    return tv.parse(payload, STOCK_COLS)[1]


def h_emstocks(q):
    code = _param(q, "country", "EM")
    iso = None if code == "EM" else countryref.resolve(code) or code[:2]
    if iso and iso not in STOCK_MARKETS:
        raise ValueError(f"país sem tela de ações: {code} (use {', '.join(STOCK_MARKETS)} ou EM) / no stock screen for {code}")
    markets = [STOCK_MARKETS[iso]] if iso else [m for k, m in STOCK_MARKETS.items() if countries("em").get(k)]
    if config.MODE == "fixtures":
        rows = [{"symbol": f"X:FIX{i}", "name": f"FIX{i}", "description": f"Fixture company {i}", "close": 10.0 + i,
                 "change": i % 3 - 1, "Perf.1M": i % 5 - 2, "Perf.YTD": i % 7 - 3, "Perf.Y": i % 9 - 4,
                 "market_cap_basic": 1e11 - i * 1e9, "price_earnings_ttm": 8 + i % 10, "price_book_fq": 1.2,
                 "dividends_yield_current": 3.0, "volume": 1e6, "sector": "Finance", "currency": "USD"} for i in range(20)]
        ingested, stale = None, False
    else:
        rows, ingested, stale = cached(f"wmk:stocks:{iso or 'EM'}", QUOTE_TTL, lambda: _scan_stocks(markets, 100))
    return {"country": iso or "EM", "countries": sorted(STOCK_MARKETS), "rows": rows, **_meta(ingested, stale),
            "note_pt": "Valor de mercado em US$; preços na moeda de listagem.",
            "note_en": "Market value in USD; prices in the listing currency."}


ROUTES_GET = [(r"^/api/worldyields$", h_worldyields), (r"^/api/worldcurve$", h_worldcurve), (r"^/api/bondindices$", h_bondindices),
              (r"^/api/indexfutures$", h_indexfutures), (r"^/api/emmonitor$", h_emmonitor), (r"^/api/emvalue$", h_emvalue),
              (r"^/api/emstocks$", h_emstocks)]
