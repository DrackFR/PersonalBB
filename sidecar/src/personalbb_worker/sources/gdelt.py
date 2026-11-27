"""GDELT DOC 2.0 API (keyless): global news volume, tone and recent headlines per company, theme or country.

Endpoints (api.gdeltproject.org/api/v2/doc/doc):
  * mode=timelinevol   — share of global monitored news volume (back to 2017-01-01)
  * mode=timelinetone  — average tone of matching coverage (back to 2017-01-01; negative < 0 < positive)
  * mode=artlist       — recent articles (~3 months rolling window): titles, links, domain, seen date, country, language

Politeness & licensing:
  * Paced to at most 1 request every 5 seconds per process (net.MIN_INTERVAL["GDELT"] = 5.0) and cached in sqlite kv.
  * Titles, links and metadata only — article bodies / full text are NEVER fetched or stored.
  * GDELT returns HTTP 200 with a plain-text message on query or rate errors; _fetch_json detects non-JSON replies and
    raises SourceError.
"""

import hashlib
import json
import math
import re
import statistics
import urllib.parse
from collections import defaultdict
from datetime import date, datetime, timezone

from .. import kvcache, net, store
from ..net import SourceError

SOURCE = "GDELT"
API = "https://api.gdeltproject.org/api/v2/doc/doc"
DOC_URL = "https://blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/"
TIMELINE_TTL = 6 * 3600
ARTLIST_TTL = 15 * 60
MIN_DATE = "2017-01-01"
DEFAULT_GLOBAL_QUERY = '(economy OR inflation OR "central bank" OR markets OR earnings)'

net.MIN_INTERVAL.setdefault(SOURCE, 5.0)

# ISO-2 -> GDELT FIPS 10-4 country code for sourcecountry: filter.
COUNTRY_FIPS: dict[str, str] = {
    "US": "US", "BR": "BR", "GB": "UK", "UK": "UK", "DE": "GM", "FR": "FR", "JP": "JA", "CN": "CH",
    "CA": "CA", "AU": "AS", "IN": "IN", "MX": "MX", "AR": "AR", "CL": "CI", "CO": "CO", "IT": "IT",
    "ES": "SP", "KR": "KS", "CH": "SZ", "RU": "RS", "ZA": "SF", "TR": "TU", "NL": "NL", "SE": "SW",
    "SG": "SN", "HK": "HK", "TW": "TW", "SA": "SA", "IL": "IS", "PL": "PL", "PT": "PO",
}

# Curated market/macro themes (name -> GDELT query fragment).
THEMES: dict[str, tuple[str, str, str]] = {
    "inflation": ("theme:ECON_INFLATION", "Inflação", "Inflation"),
    "central_bank": ("theme:ECON_CENTRALBANK", "Bancos centrais", "Central banks"),
    "oil": ("theme:ENV_OIL", "Petróleo", "Oil & energy"),
    "trade": ("theme:ECON_TRADE_DISPUTE", "Comércio e tarifas", "Trade & tariffs"),
    "recession": ("theme:ECON_RECESSION", "Recessão", "Recession"),
    "debt": ("theme:ECON_DEBT", "Dívida pública", "Sovereign & public debt"),
    "currency": ("theme:ECON_CURRENCY_EXCHANGE_RATE", "Câmbio", "FX & currencies"),
    "bankruptcy": ("theme:ECON_BANKRUPTCY", "Recuperação / falência", "Bankruptcy & distress"),
    "unemployment": ("theme:ECON_UNEMPLOYMENT", "Desemprego", "Unemployment"),
    "interest_rates": ("theme:ECON_INTEREST_RATES", "Taxa de juros", "Interest rates"),
}

# Curated company names for common tickers (clean unambiguous GDELT query terms).
TICKER_QUERY: dict[str, str] = {
    "PETR4": "Petrobras", "PETR3": "Petrobras", "PETR": "Petrobras",
    "VALE3": '"Vale S.A." OR (Vale mining)', "VALE": '"Vale S.A." OR (Vale mining)',
    "ITUB4": '"Itau Unibanco"', "ITUB3": '"Itau Unibanco"', "ITUB": '"Itau Unibanco"',
    "BBDC4": "Bradesco", "BBDC3": "Bradesco", "BBDC": "Bradesco",
    "BBAS3": '"Banco do Brasil"', "BBAS": '"Banco do Brasil"',
    "ABEV3": "Ambev", "ABEV": "Ambev",
    "WEGE3": '"WEG" Brazil', "WEGE": '"WEG" Brazil',
    "B3SA3": '"B3" Brasil Bolsa', "B3SA": '"B3" Brasil Bolsa',
    "ELET3": "Eletrobras", "ELET6": "Eletrobras", "ELET": "Eletrobras",
    "SUZB3": "Suzano", "SUZB": "Suzano",
    "JBSS3": '"JBS" meat OR beef', "JBSS": '"JBS" meat OR beef',
    "EMBR3": "Embraer", "EMBR": "Embraer",
    "RENT3": "Localiza", "RENT": "Localiza",
    "MGLU3": '"Magazine Luiza"', "MGLU": '"Magazine Luiza"',
    "SBSP3": "Sabesp", "SBSP": "Sabesp",
    "GGBR4": "Gerdau", "GGBR": "Gerdau",
    "PRIO3": '"PRIO" oil Brazil', "PRIO": '"PRIO" oil Brazil',
    "NU": "Nubank", "ROXO34": "Nubank",
    "AAPL": '"Apple Inc" OR (Apple iPhone)', "MSFT": "Microsoft", "NVDA": "Nvidia",
    "GOOGL": '"Alphabet Inc" OR Google', "GOOG": '"Alphabet Inc" OR Google',
    "AMZN": '"Amazon.com" OR "Amazon Web Services"', "META": '"Meta Platforms"',
    "TSLA": "Tesla", "JPM": '"JPMorgan"', "BAC": '"Bank of America"',
    "GS": '"Goldman Sachs"', "MS": '"Morgan Stanley"', "WMT": "Walmart",
    "XOM": "ExxonMobil", "CVX": "Chevron", "LLY": '"Eli Lilly"',
    "AVGO": "Broadcom", "NFLX": "Netflix", "AMD": '"Advanced Micro Devices" OR (AMD chip)',
    "INTC": "Intel", "BA": "Boeing", "DIS": "Disney", "PFE": "Pfizer",
    "BTC": "Bitcoin", "ETH": "Ethereum", "SOL": "Solana",
}

_CORP_SUFFIX = re.compile(
    r"\b(S\.?A\.?|S/A|INC\.?|CORP\.?|CORPORATION|LTD\.?|LTDA\.?|PLC|N\.?V\.?|HOLDINGS?|PARTICIPACOES|PARTICIPAÇÕES|CIA\.?|COMPANHIA)\b",
    re.I,
)
_GDELT_DT = re.compile(r"^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})Z?$")


def _norm_ticker(ticker: str) -> str:
    s = (ticker or "").strip().upper()
    for suf in ("-USD.CRYPTO", ".CRYPTO", ".US", ".YF", ".SA", ".BZ"):
        if s.endswith(suf):
            s = s[: -len(suf)]
            break
    return s


def resolve_ticker_query(ticker: str) -> str:
    """Resolve a ticker to a GDELT query string (curated table, else local security registry, else ticker)."""
    sym = _norm_ticker(ticker)
    if sym in TICKER_QUERY:
        return TICKER_QUERY[sym]
    stem = sym[:4] if re.fullmatch(r"[A-Z]{4}\d{1,2}", sym) else sym
    if stem in TICKER_QUERY:
        return TICKER_QUERY[stem]
    # Try local security / us_security registry without touching network
    try:
        row = store.one("SELECT name FROM security WHERE ticker=?", (sym,))
        if not row:
            row = store.one("SELECT name FROM us_security WHERE ticker=?", (sym,))
        if row and row.get("name"):
            cleaned = _CORP_SUFFIX.sub("", str(row["name"])).strip(" ,.-/")
            cleaned = re.sub(r"\s+", " ", cleaned).strip()
            if len(cleaned) >= 3:
                return f'"{cleaned}"' if " " in cleaned else cleaned
    except Exception:  # noqa: BLE001 — DB may not be initialised in pure unit tests
        pass
    return sym


def build_query(query: str | None = None, *, theme: str | None = None, country: str | None = None,
                sourcelang: str | None = None) -> str:
    """Assemble a valid GDELT DOC 2.0 query string."""
    parts: list[str] = []
    q = (query or "").strip()
    if q:
        # Wrap plain multi-word phrases without operators in quotes for GDELT precision
        if " " in q and not any(op in q for op in ('"', " OR ", " AND ", "(", ":")):
            parts.append(f'"{q}"')
        else:
            parts.append(q)
    if theme:
        tk = theme.strip().lower()
        if tk in THEMES:
            parts.append(THEMES[tk][0])
        elif tk.startswith("theme:"):
            parts.append(theme.strip())
        else:
            parts.append(f"theme:{theme.strip().upper()}")
    if not parts:
        parts.append(DEFAULT_GLOBAL_QUERY)
    if country:
        cc = country.strip().upper()
        fips = COUNTRY_FIPS.get(cc, cc if len(cc) == 2 else None)
        if fips:
            parts.append(f"sourcecountry:{fips}")
    if sourcelang:
        lang = re.sub(r"[^a-z]", "", sourcelang.strip().lower())
        if lang:
            parts.append(f"sourcelang:{lang}")
    return " ".join(parts)


def _gdelt_dt(iso: str, end: bool = False) -> str:
    d = date.fromisoformat(iso[:10])
    if d.isoformat() < MIN_DATE:
        d = date.fromisoformat(MIN_DATE)
    return d.strftime("%Y%m%d") + ("235959" if end else "000000")


def _parse_seen_date(raw: str | None) -> tuple[str | None, str | None]:
    """'20261120T143000Z' -> ('2026-11-20', '2026-11-20T14:30:00Z')."""
    m = _GDELT_DT.match((raw or "").strip())
    if not m:
        return None, None
    y, mo, da, hh, mm, ss = m.groups()
    day = f"{y}-{mo}-{da}"
    return day, f"{day}T{hh}:{mm}:{ss}Z"


def _fetch_json(params: dict) -> dict:
    url = f"{API}?{urllib.parse.urlencode(params)}"
    raw = net.get_bytes(url, SOURCE, timeout=25, headers={"Accept": "application/json"})
    text = raw.decode("utf-8", "replace").strip()
    if not text:
        return {}
    try:
        data = json.loads(text)
    except ValueError:
        snippet = re.sub(r"\s+", " ", text)[:200]
        if "limit" in snippet.lower() or "rate" in snippet.lower() or "5 seconds" in snippet.lower():
            raise SourceError(SOURCE, f"limite de taxa GDELT: {snippet}", 429) from None
        raise SourceError(SOURCE, f"resposta não-JSON do GDELT: {snippet}") from None
    if not isinstance(data, dict):
        raise SourceError(SOURCE, "formato inesperado da resposta GDELT (não é objeto JSON)")
    return data


# ------------------------------------------------------------------ pure parsers

def parse_timeline(payload) -> list[dict]:
    """Parse GDELT timelinevol / timelinetone JSON -> [{"date": "YYYY-MM-DD", "value": float}] ascending.
    Intraday buckets on the same UTC day are averaged."""
    if not isinstance(payload, dict):
        raise SourceError(SOURCE, "formato da série GDELT mudou (esperado objeto JSON) / GDELT timeline format changed")
    if not payload or payload == {"timeline": []}:
        return []
    tl = payload.get("timeline")
    if not isinstance(tl, list):
        raise SourceError(SOURCE, "formato da série GDELT mudou (sem 'timeline') / GDELT timeline format changed (no 'timeline')")
    if not tl:
        return []
    first = tl[0]
    if not isinstance(first, dict) or not isinstance(first.get("data"), list):
        raise SourceError(SOURCE, "formato da série GDELT mudou (sem 'timeline[0].data') / GDELT timeline format changed")
    by_day: dict[str, list[float]] = defaultdict(list)
    for pt in first["data"]:
        if not isinstance(pt, dict):
            continue
        day, _ = _parse_seen_date(str(pt.get("date") or ""))
        val = pt.get("value")
        if not day or val is None or isinstance(val, bool):
            continue
        try:
            f = float(val)
        except (TypeError, ValueError):
            continue
        if math.isfinite(f):
            by_day[day].append(f)
    return [{"date": d, "value": round(sum(vs) / len(vs), 6)} for d, vs in sorted(by_day.items())]


def parse_artlist(payload) -> list[dict]:
    """Parse GDELT artlist JSON -> titles + links + metadata only (never full text)."""
    if not isinstance(payload, dict):
        raise SourceError(SOURCE, "formato do artlist GDELT mudou (esperado objeto JSON) / GDELT artlist format changed")
    if not payload or "articles" not in payload:
        if not payload:
            return []
        raise SourceError(SOURCE, "formato do artlist GDELT mudou (sem 'articles') / GDELT artlist format changed (no 'articles')")
    arts = payload.get("articles")
    if not isinstance(arts, list):
        raise SourceError(SOURCE, "formato do artlist GDELT mudou ('articles' não é lista) / GDELT artlist format changed")
    out: list[dict] = []
    seen_urls: set[str] = set()
    for a in arts:
        if not isinstance(a, dict):
            continue
        title = re.sub(r"\s+", " ", str(a.get("title") or "")).strip()
        url = str(a.get("url") or "").strip()
        if not title or not url or url in seen_urls:
            continue
        seen_urls.add(url)
        day, iso = _parse_seen_date(str(a.get("seendate") or ""))
        tone = a.get("tone")
        try:
            tone_f = round(float(tone), 3) if tone is not None and not isinstance(tone, bool) else None
        except (TypeError, ValueError):
            tone_f = None
        out.append({
            "title": title,
            "url": url,
            "domain": str(a.get("domain") or "").strip() or urllib.parse.urlsplit(url).hostname or "GDELT",
            "date": day,
            "published_at": iso,
            "country": str(a.get("sourcecountry") or "").strip() or None,
            "language": str(a.get("language") or "").strip() or None,
            "tone": tone_f,
        })
    return out


# ------------------------------------------------------------------ cached fetchers

def _cache_key(prefix: str, params: dict) -> str:
    raw = json.dumps(params, sort_keys=True, ensure_ascii=False)
    return f"gdelt:{prefix}:{hashlib.sha1(raw.encode('utf-8')).hexdigest()[:16]}"


def timeline(query: str | None = None, *, mode: str = "timelinevol", timespan: str | None = "3m",
             start: str | None = None, end: str | None = None, country: str | None = None,
             theme: str | None = None, force: bool = False) -> dict:
    """Cached GDELT timelinevol or timelinetone series."""
    if mode not in ("timelinevol", "timelinetone"):
        raise ValueError(f"modo GDELT inválido: {mode} / invalid GDELT mode: {mode}")
    q = build_query(query, theme=theme, country=country)
    params: dict[str, str] = {"query": q, "mode": mode, "format": "json"}
    if start:
        params["startdatetime"] = _gdelt_dt(start, end=False)
        params["enddatetime"] = _gdelt_dt(end or date.today().isoformat(), end=True)
    else:
        params["timespan"] = (timespan or "3m").strip()
    key = _cache_key(mode, params)
    rows, ingested, stale = kvcache.cached(key, 0 if force else TIMELINE_TTL, lambda: parse_timeline(_fetch_json(params)))
    return {"query": q, "mode": mode, "series": rows, "source": SOURCE, "ingested_at": ingested, "stale": stale}


def articles(query: str | None = None, *, timespan: str = "1m", maxrecords: int = 50,
             country: str | None = None, theme: str | None = None, force: bool = False) -> dict:
    """Cached GDELT artlist (titles + links + metadata only; ~3 months rolling window)."""
    q = build_query(query, theme=theme, country=country)
    cap = max(1, min(250, int(maxrecords)))
    params = {"query": q, "mode": "artlist", "maxrecords": str(cap), "sort": "DateDesc",
              "timespan": (timespan or "1m").strip(), "format": "json"}
    key = _cache_key("artlist", params)
    rows, ingested, stale = kvcache.cached(key, 0 if force else ARTLIST_TTL, lambda: parse_artlist(_fetch_json(params)))
    return {"query": q, "items": rows, "source": SOURCE, "ingested_at": ingested, "stale": stale}


def summarize_vol_tone(vol_rows: list[dict], tone_rows: list[dict]) -> dict:
    """Merge daily volume intensity and tone series and compute coverage/tone summary stats. Pure."""
    by_day: dict[str, dict] = {}
    for r in vol_rows:
        by_day.setdefault(r["date"], {"date": r["date"], "vol": None, "tone": None})["vol"] = r["value"]
    for r in tone_rows:
        by_day.setdefault(r["date"], {"date": r["date"], "vol": None, "tone": None})["tone"] = r["value"]
    merged = [by_day[d] for d in sorted(by_day)]
    vols = [r["vol"] for r in merged if r["vol"] is not None]
    tones = [r["tone"] for r in merged if r["tone"] is not None]

    vol_now = vols[-1] if vols else None
    vol_7d = sum(vols[-7:]) / len(vols[-7:]) if vols else None
    base_vols = vols[:-7] if len(vols) >= 21 else vols
    vol_mean = sum(base_vols) / len(base_vols) if base_vols else None
    vol_sd = statistics.stdev(base_vols) if len(base_vols) >= 2 else None
    vol_z = None
    if vol_7d is not None and vol_mean is not None and vol_sd is not None and len(base_vols) >= 14:
        vol_z = round((vol_7d - vol_mean) / max(vol_sd, 1e-6), 2)
    vol_ratio = round(vol_7d / vol_mean, 2) if vol_7d is not None and vol_mean and vol_mean > 0 else None

    tone_now = tones[-1] if tones else None
    tone_7d = round(sum(tones[-7:]) / len(tones[-7:]), 3) if tones else None
    base_tones = tones[:-7] if len(tones) >= 21 else tones
    tone_mean = round(sum(base_tones) / len(base_tones), 3) if base_tones else None
    tone_delta = round(tone_7d - tone_mean, 3) if tone_7d is not None and tone_mean is not None else None

    return {
        "rows": merged,
        "n_days": len(merged),
        "vol_now": round(vol_now, 4) if vol_now is not None else None,
        "vol_7d": round(vol_7d, 4) if vol_7d is not None else None,
        "vol_mean": round(vol_mean, 4) if vol_mean is not None else None,
        "vol_z": vol_z,
        "vol_ratio": vol_ratio,
        "tone_now": round(tone_now, 3) if tone_now is not None else None,
        "tone_7d": tone_7d,
        "tone_mean": tone_mean,
        "tone_delta": tone_delta,
        "signal": bool(vol_z is not None and vol_z >= 2.0 and (vol_ratio or 0) >= 1.5),
    }


def vol_and_tone(query: str | None = None, *, timespan: str | None = "3m", start: str | None = None,
                 end: str | None = None, country: str | None = None, theme: str | None = None,
                 force: bool = False) -> dict:
    """Combined volume intensity + average tone timeline and stats."""
    v = timeline(query, mode="timelinevol", timespan=timespan, start=start, end=end, country=country, theme=theme, force=force)
    t_res = timeline(query, mode="timelinetone", timespan=timespan, start=start, end=end, country=country, theme=theme, force=force)
    summary = summarize_vol_tone(v["series"], t_res["series"])
    return {
        "query": v["query"],
        **summary,
        "source": SOURCE,
        "ingested_at": max(filter(None, (v["ingested_at"], t_res["ingested_at"])), default=None),
        "stale": bool(v["stale"] or t_res["stale"]),
    }


def test() -> str:
    """Small live check for SOURCES and canary."""
    res = timeline("Petrobras", mode="timelinevol", timespan="1w", force=True)
    pts = res["series"]
    if not pts:
        raise SourceError(SOURCE, "timelinevol sem observações para Petrobras (1w)")
    last = pts[-1]
    return f"GDELT timelinevol Petrobras: {len(pts)} dias, último {last['date']} ({last['value']:.4f})"
