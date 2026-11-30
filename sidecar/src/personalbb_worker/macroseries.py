"""Non-equity series served as securities, so CHART, DES, CORR, BETA and TRA work on them unchanged.

  INDEX  (.IDX)  CDI, SELIC   accumulated index, base 100 on the first business day of the window: BCB SGS 12 / 11
                              (% a.d. of each business day, accruing into the next one — same convention as PERF)
                 IPCA         accumulated index, one point per month dated on the month's last calendar day (base 100 at
                              the end of the month before the first observation): SGS 433 (% a.m.). The IPCA of a month is
                              published ~10 days after that date, so it is look-ahead for back-tests.
                 IBOV         Ibovespa points: brapi ^BVSP (range=max via stats_api.closes, every 6 h, plus range=5d via
                              brapi.quote on the stocks' 15-min cache, so the latest bar is as fresh as W's stock rows;
                              needs the token)
  CMDTY  (.CMD)  BRENT, WTI   brapi continuous front-month future (BZ=F / CL=F, token) — else EIA spot via FRED's
                              public CSV (no key; "." = missing)
                 GOLD         brapi GC=F only (token)
  FX     (.FX)   USDBRL       BCB PTAX venda, SGS 1 (keyless);  EURBRL: SGS 21619

Bars have the equity shape (open = high = low = close for single-value series, volume None). Ids and aliases are
case-insensitive; "BRENT CMDTY", "CDI INDEX", "USDBRL CURNCY" and "OIL.CMD" map to the canonical id.
"""

import calendar
import csv
import io
import time
import unicodedata
import urllib.parse
from datetime import date, timedelta

from . import config, store
from .kvcache import cached
from .net import SourceError, get_bytes, get_json
from .sources import bcb

YEARS = 10          # default window (CHART 5Y/10Y, CORR/BETA up to 5Y)
YEARS_MONTHLY = 25  # IPCA: one point a month, cheap
TTL = 6 * 3600
MARKETS = {"IDX": "INDEX", "CMD": "CMDTY", "FX": "FX"}
# Suffix / Bloomberg-style yellow-key qualifiers -> canonical suffix
QUALIFIERS = {"IDX": "IDX", "INDEX": "IDX", "CMD": "CMD", "CMDTY": "CMD", "COMDTY": "CMD", "FX": "FX", "CURNCY": "FX"}
MARKET_LABEL = {"INDEX": "índice", "CMDTY": "commodity", "FX": "câmbio"}

# id -> spec. kind: acc (daily % compounded), accm (monthly % compounded), ibov, cmd, sgs (level as published)
SPECS: dict[str, dict] = {
    "CDI.IDX": {"kind": "acc", "sgs": "12", "aliases": ("CDI",), "name": "CDI acumulado (base 100)",
                "name_en": "CDI accumulated (base 100)", "unit": "índice (base 100)", "currency": "BRL",
                "keywords": ("CDI", "DI", "RENDA FIXA", "JUROS")},
    "SELIC.IDX": {"kind": "acc", "sgs": "11", "aliases": ("SELIC",), "name": "Selic acumulada (base 100)",
                  "name_en": "Selic accumulated (base 100)", "unit": "índice (base 100)", "currency": "BRL",
                  "keywords": ("SELIC", "JUROS", "RENDA FIXA")},
    "IPCA.IDX": {"kind": "accm", "sgs": "433", "aliases": ("IPCA",), "name": "IPCA acumulado (base 100, mensal)",
                 "name_en": "IPCA accumulated (base 100, monthly)", "unit": "índice (base 100)", "currency": "BRL",
                 "days_per_year": 12, "keywords": ("IPCA", "INFLACAO", "INFLATION")},
    "IBOV.IDX": {"kind": "ibov", "aliases": ("IBOV", "IBOVESPA"), "name": "Ibovespa", "name_en": "Ibovespa",
                 "unit": "pts", "currency": "BRL", "keywords": ("IBOVESPA", "BOLSA", "INDICE")},
    "BRENT.CMD": {"kind": "cmd", "brapi": "BZ=F", "fred": "DCOILBRENTEU", "aliases": ("BRENT", "OIL", "CO1"),
                  "name": "Petróleo Brent", "name_en": "Brent crude", "unit": "US$/bbl", "currency": "USD",
                  "keywords": ("PETROLEO", "BARRIL", "OIL", "CRUDE", "BRENT")},
    "WTI.CMD": {"kind": "cmd", "brapi": "CL=F", "fred": "DCOILWTICO", "aliases": ("WTI", "CL1"),
                "name": "Petróleo WTI", "name_en": "WTI crude", "unit": "US$/bbl", "currency": "USD",
                "keywords": ("PETROLEO", "BARRIL", "OIL", "CRUDE", "WTI")},
    "GOLD.CMD": {"kind": "cmd", "brapi": "GC=F", "aliases": ("GOLD", "OURO"), "name": "Ouro", "name_en": "Gold",
                 "unit": "US$/oz t", "currency": "USD", "keywords": ("OURO", "GOLD")},
    "USDBRL.FX": {"kind": "sgs", "sgs": "1", "aliases": ("USDBRL", "DOLAR", "PTAX"), "name": "Dólar PTAX venda (R$/US$)",
                  "name_en": "US dollar PTAX offer (BRL/USD)", "unit": "R$/US$", "currency": "BRL",
                  "keywords": ("DOLAR", "USD", "CAMBIO", "PTAX")},
    "EURBRL.FX": {"kind": "sgs", "sgs": "21619", "aliases": ("EURBRL", "EURO"), "name": "Euro PTAX venda (R$/€)",
                  "name_en": "Euro PTAX offer (BRL/EUR)", "unit": "R$/€", "currency": "BRL",
                  "keywords": ("EURO", "EUR", "CAMBIO")},
}
ALIASES = {a: sid for sid, s in SPECS.items() for a in (sid.split(".")[0], *s["aliases"])}


def register_ext(sid: str, spec: dict, aliases: tuple = ()) -> None:
    """A series another module owns (LINE gas flows: gasflows.py). spec["load"](start, errors, stale) returns the bars."""
    SPECS[sid] = {**spec, "kind": "ext", "aliases": tuple(aliases)}
    for a in (sid.split(".")[0], *aliases):
        ALIASES.setdefault(a, sid)


def lookup(raw: str) -> str | None:
    """Canonical id for a macro id/alias ("cdi", "BRENT CMDTY", "oil.cmd"); an unknown base with a macro
    suffix ("XYZ.FX") comes back as is so callers can refuse it cleanly; None = not a macro id."""
    s = raw.upper().strip().replace(" ", ".")
    if s in SPECS:
        return s
    if s in ALIASES:
        return ALIASES[s]
    base, dot, suf = s.rpartition(".")
    if not dot or not base or suf not in QUALIFIERS:
        return None
    sfx = QUALIFIERS[suf]
    sid = ALIASES.get(base)
    return sid if sid and sid.endswith("." + sfx) else f"{base}.{sfx}"


def market_of(sid: str) -> str:
    return MARKETS[sid.rsplit(".", 1)[1]]


def security(sid: str) -> dict:
    mkt = market_of(sid)
    spec = SPECS.get(sid)
    if not spec:
        return {"id": f"{mkt}:{sid}", "ticker": sid, "name": None, "class": mkt, "currency": None, "market": mkt, "mic": "—",
                "days_per_year": 252, "unit": None, "unresolved": True,
                "source": f"{MARKET_LABEL[mkt]} desconhecido — disponíveis: {', '.join(k for k in SPECS if market_of(k) == mkt)}"}
    return {"id": f"{mkt}:{sid}", "ticker": sid, "name": spec["name"], "name_en": spec["name_en"], "class": mkt,
            "currency": spec["currency"], "market": mkt, "mic": "—", "days_per_year": spec.get("days_per_year", 252),
            "unit": spec["unit"], "aliases": list(spec["aliases"]), "base100": spec["kind"] in ("acc", "accm"),
            "source": _source_label(spec)}


def _source_label(spec: dict) -> str:
    k = spec["kind"]
    if k in ("acc", "accm", "sgs"):
        return f"BCB SGS {spec['sgs']}"
    if k == "ibov":
        return "brapi ^BVSP"
    if k == "ext":
        return spec["source"]
    return f"brapi {spec['brapi']}" + (f" / FRED {spec['fred']} (EIA spot)" if spec.get("fred") else "")


def need(sid: str) -> dict:
    spec = SPECS.get(sid)
    if not spec:
        raise LookupError(security(sid)["source"])
    return spec


# ------------------------------------------------------------------ pure helpers (unit-tested)

def accumulate(obs: list[tuple[str, float | None]], base: float = 100.0) -> list[tuple[str, float]]:
    """Daily rate (% a.d.) of each business day accrues into the next: v(d_i) = v(d_{i-1}) × (1 + r(d_{i-1})/100).
    The first day is the base; days without a value are skipped."""
    out, x, prev = [], base, None
    for d, r in obs:
        if r is None:
            continue
        if prev is not None:
            x *= 1 + prev / 100
        out.append((d, round(x, 8)))
        prev = r
    return out


def month_end(y: int, m: int) -> date:
    return date(y, m, calendar.monthrange(y, m)[1])


def accumulate_monthly(obs: list[tuple[str, float | None]], base: float = 100.0) -> list[tuple[str, float]]:
    """Monthly % (SGS dates them on the 1st) -> index at each month end; the first point is the base at the end of the
    month before the first observation."""
    out, x = [], base
    for d, r in obs:
        if r is None:
            continue
        y, m = int(d[:4]), int(d[5:7])
        if not out:
            out.append(((date(y, m, 1) - timedelta(days=1)).isoformat(), base))
        x *= 1 + r / 100
        out.append((month_end(y, m).isoformat(), round(x, 8)))
    return out


def parse_fred_csv(text: str) -> list[tuple[str, float]]:
    """fredgraph.csv: header (DATE or observation_date, <id>) then date,value; "." or blank = missing."""
    out = []
    for row in csv.reader(io.StringIO(text)):
        if len(row) < 2 or len(row[0]) != 10 or row[0][4] != "-":
            continue
        v = row[1].strip()
        if v in (".", ""):
            continue
        try:
            out.append((row[0], float(v)))
        except ValueError:
            continue
    return out


def dedupe_days(hist: list[dict]) -> list[list]:
    """brapi historicalDataPrice -> [[date, open, high, low, close]], one row per UTC date (the latest bar wins: the
    live bar can repeat the last session's date, and charts reject duplicate times)."""
    by_day = {time.strftime("%Y-%m-%d", time.gmtime(b["date"])): [b.get("open"), b.get("high"), b.get("low"), b["close"]]
              for b in sorted(hist, key=lambda b: b["date"]) if b.get("close") is not None}
    return [[d, *by_day[d]] for d in sorted(by_day)]


def _bar(d: str, v: float, src: str, ing: str | None, o=None, h=None, lo=None) -> dict:
    return {"date": d, "open": o if o is not None else v, "high": h if h is not None else v, "low": lo if lo is not None else v,
            "close": v, "adj_close": v, "volume": None, "source": src, "ingested_at": ing}


def _norm(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s.upper()) if not unicodedata.combining(c))


# ------------------------------------------------------------------ sources

def _cache(msg: str, errors: list, stale: list | None) -> None:
    """A cached copy was served after a failed refresh: an error line, and the structured stale_reason (C08)."""
    errors.append(msg)
    if stale is not None:
        stale.append(msg)


def _brapi_hist(symbol: str, rng: str, token: bool) -> tuple[list, str, bool]:
    """[[date, open, high, low, close]] from brapi daily history (cached TTL)."""
    def fetch():
        q = {"range": rng, "interval": "1d", **({"token": config.BRAPI_TOKEN} if token else {})}
        r = (get_json(f"https://brapi.dev/api/quote/{urllib.parse.quote(symbol)}?{urllib.parse.urlencode(q)}", "brapi")
             .get("results") or [{}])[0]
        rows = dedupe_days(r.get("historicalDataPrice") or [])
        if not rows:
            raise SourceError("brapi", f"{symbol}: histórico vazio / {symbol}: empty history")
        return rows
    return cached(f"macro:brapi:{symbol}:{rng}:{int(token)}", TTL, fetch)


def _fred_csv(series_id: str) -> tuple[list, str, bool]:
    def fetch():
        text = get_bytes(f"https://fred.stlouisfed.org/graph/fredgraph.csv?{urllib.parse.urlencode({'id': series_id})}", "FRED").decode("utf-8", "replace")
        rows = parse_fred_csv(text)
        if not rows:
            raise SourceError("FRED", f"{series_id}: CSV sem observações / {series_id}: CSV without observations")
        return rows
    return cached(f"macro:fredcsv:{series_id}", TTL, fetch)


def _ohlc(rows: list, start: str, src: str, ing: str | None) -> list[dict]:
    return [_bar(d, c, src, ing, o, h, lo) for d, o, h, lo, c in rows if d >= start]


def _cmd(spec: dict, start: str, errors: list, stale: list | None = None) -> list[dict]:
    if config.BRAPI_TOKEN:
        try:
            rows, ing, cached_copy = _brapi_hist(spec["brapi"], "max", True)
            if cached_copy:
                _cache("brapi indisponível: servindo cache", errors, stale)
            return _ohlc(rows, start, f"brapi {spec['brapi']} (futuro contínuo)", ing)
        except SourceError as e:
            errors.append(str(e))
    else:
        errors.append(f"sem token brapi: {spec['brapi']} indisponível")
    if not spec.get("fred"):
        det = f" — {errors[0]}".replace(" / ", " | ") if errors else ""
        raise LookupError(f"{spec['name']}: exige token brapi (salve em SOURCES){det} / {spec['name']}: requires a brapi token (save it in SOURCES){det}")
    rows, ing, cached_copy = _fred_csv(spec["fred"])
    if cached_copy:
        _cache("FRED indisponível: servindo cache", errors, stale)
    return [_bar(d, v, f"FRED {spec['fred']} (EIA spot)", ing) for d, v in rows if d >= start]


def _ibov(start: str, errors: list, stale: list | None = None) -> list[dict]:
    if not config.BRAPI_TOKEN:  # brapi answers 401 for ^BVSP without a token; SGS 7 (Ibovespa) stopped in 2019
        raise LookupError("IBOV exige token brapi (salve em SOURCES) — sem token use BOVA11 como aproximação / IBOV requires a brapi token (save it in SOURCES); without a token use BOVA11 as an approximation")
    from . import stats_api  # lazy: stats_api -> app -> markets -> here
    from .sources import brapi
    try:
        stats_api.closes("^BVSP")  # refreshes the ^BVSP rows in price_bar (brapi range=max, 6 h)
    except SourceError as e:
        _cache(str(e) + " (servindo cache)", errors, stale)
    try:
        # The latest bars on the stock cadence (range=5d, cached 15 min, upserted into the same price_bar rows):
        # without it today's level would only move with the 6-hour full-history refresh above.
        brapi.quote("^BVSP", "5d")
    except Exception as e:  # best effort: the stored bars are still served
        msg = f"{e} (servindo cache)"
        if msg not in errors:
            _cache(msg, errors, stale)
    rows = store.rows("SELECT date, open, high, low, close, ingested_at FROM price_bar WHERE ticker='^BVSP' "
                      "AND date>=? AND close IS NOT NULL ORDER BY date", (start,))
    return [_bar(r["date"], r["close"], "brapi ^BVSP", r["ingested_at"], r["open"], r["high"], r["low"]) for r in rows]


# ------------------------------------------------------------------ public

def default_years(sid: str) -> int:
    """Default history window of a macro id (prices() without years)."""
    return YEARS_MONTHLY if SPECS[sid]["kind"] == "accm" else YEARS


def prices(sid: str, years: int | None = None) -> dict:
    """Same shape as markets.prices / app.h_prices: security, bars, sources, dividends, errors, ingested_at."""
    spec = need(sid)
    sec = security(sid)
    errors: list[str] = []
    stale: list[str] = []  # cached copies served after a failed refresh -> stale_reason
    k = spec["kind"]
    yrs = max(1, min(int(years or (YEARS_MONTHLY if k == "accm" else YEARS)), 40))
    start = (date.today() - timedelta(days=int(365.25 * yrs))).isoformat()
    if k in ("acc", "accm", "sgs"):
        data = bcb.market_series(spec["sgs"], yrs)
        obs = [(r["date"], r["value"]) for r in data["obs"]]
        ing = data["ingested_at"]
        src = "brapi" if data["source_used"] == "brapi" else f"BCB SGS {spec['sgs']}"
        if data.get("error"):
            message = f"BCB SGS {spec['sgs']}: {data['error']}"
            _cache(f"{message} (servindo cache)" if obs else message, errors, stale if obs else None)
        pts = accumulate(obs) if k == "acc" else accumulate_monthly(obs) if k == "accm" else [(d, v) for d, v in obs if v is not None]
        bars = [_bar(d, v, src, ing) for d, v in pts]
    elif k == "ibov":
        bars = _ibov(start, errors, stale)
    elif k == "ext":
        bars = spec["load"](start, errors, stale)
    else:
        bars = _cmd(spec, start, errors, stale)
    if not bars and not errors:
        errors.append(f"{sid}: sem observações")
    return {"security": sec, "bars": bars, "sources": sorted({b["source"] for b in bars}), "dividends": [], "errors": errors,
            "ingested_at": max((b["ingested_at"] for b in bars if b["ingested_at"]), default=None),
            "notes": notes(sid), "stale_reason": stale[0] if stale else None,
            **({key: data[key] for key in ("source_used", "brapi_error") if key in data}
               if k in ("acc", "accm", "sgs") else {})}


def notes(sid: str) -> list[str]:
    k = SPECS[sid]["kind"]
    if k == "ext":
        return list(SPECS[sid].get("notes") or [])
    if k == "acc":
        return ["Índice acumulado, base 100 no primeiro dia útil da janela; a taxa diária de cada dia útil rende até o "
                "dia útil seguinte (SGS publica % a.d.)."]
    if k == "accm":
        return ["Um ponto por mês, datado no último dia do mês de referência (o IPCA sai ~10 dias depois); base 100 no "
                "fim do mês anterior à primeira observação."]
    if k == "cmd":
        return ["brapi: futuro contínuo (1º vencimento) com token; sem token, preço spot EIA via FRED (defasado alguns dias)."]
    if k == "sgs":
        return ["PTAX de venda (BCB), um valor por dia útil."]
    return []


def search(term: str) -> list[dict]:
    t = _norm(term).strip()
    if len(t) < 2:
        return []
    out = []
    for sid, s in SPECS.items():
        names = (sid, *s["aliases"], *s["keywords"])
        if any(_norm(n).startswith(t) for n in names) or (len(t) >= 3 and t in _norm(s["name"])):
            out.append({"ticker": sid, "name": f"{s['name']} ({MARKET_LABEL[market_of(sid)]})", "market": market_of(sid)})
    return out
