"""Wikimedia Pageviews API (keyless): daily Wikipedia article views as an investor-attention proxy per company.

Endpoint:
  GET https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/{project}/all-access/user/{article}/daily/{start}/{end}

Rules & politeness:
  * Sends a descriptive User-Agent WITHOUT any personal data (Wikimedia REST API policy).
  * Ticker -> Wikipedia article mapping is ALWAYS explicit:
      1. Explicit `article` parameter when supplied by caller
      2. Reviewed curated table (CURATED_EN / CURATED_PT) for B3, major US/global equities and crypto
      3. S&P 500 constituents wikitext links (`[[Article|Label]]`) from Wikipedia's List_of_S&P_500_companies
         (reusing the same MediaWiki endpoint as sources/wikipedia_gics.py)
    Never guesses an unmapped ticker.
  * agent=user filters out crawlers/spiders so views reflect human readers.
"""

import math
import re
import statistics
import urllib.parse
from datetime import date, timedelta

from .. import kvcache, net
from ..net import SourceError
from . import wikipedia_gics

SOURCE = "Wikimedia"
BASE = "https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article"
PAGE = "https://pageviews.wmcloud.org/"
USER_AGENT = "PersonalBB/0.1 (financial research terminal; https://github.com/DrackFR/PersonalBB)"
PROJECTS = ("en.wikipedia", "pt.wikipedia")
TTL = 12 * 3600
MAP_TTL = 7 * 86400

net.MIN_INTERVAL.setdefault(SOURCE, 0.2)

# Reviewed explicit ticker -> English Wikipedia article title.
CURATED_EN: dict[str, str] = {
    # Brazil (B3)
    "PETR4": "Petrobras", "PETR3": "Petrobras", "PETR": "Petrobras",
    "VALE3": "Vale_(company)", "VALE": "Vale_(company)",
    "ITUB4": "Itaú_Unibanco", "ITUB3": "Itaú_Unibanco", "ITUB": "Itaú_Unibanco",
    "BBDC4": "Banco_Bradesco", "BBDC3": "Banco_Bradesco", "BBDC": "Banco_Bradesco",
    "BBAS3": "Banco_do_Brasil", "BBAS": "Banco_do_Brasil",
    "ABEV3": "Ambev", "ABEV": "Ambev",
    "WEGE3": "WEG_Industries", "WEGE": "WEG_Industries",
    "B3SA3": "B3_(stock_exchange)", "B3SA": "B3_(stock_exchange)",
    "ELET3": "Eletrobras", "ELET6": "Eletrobras", "ELET": "Eletrobras",
    "SUZB3": "Suzano_Papel_e_Celulose", "SUZB": "Suzano_Papel_e_Celulose",
    "JBSS3": "JBS_S.A.", "JBSS": "JBS_S.A.",
    "EMBR3": "Embraer", "EMBR": "Embraer",
    "RENT3": "Localiza", "RENT": "Localiza",
    "MGLU3": "Magazine_Luiza", "MGLU": "Magazine_Luiza",
    "RADL3": "Raia_Drogasil", "RADL": "Raia_Drogasil",
    "VIVT3": "Telefônica_Brasil", "VIVT": "Telefônica_Brasil",
    "SBSP3": "Sabesp", "SBSP": "Sabesp",
    "GGBR4": "Gerdau", "GGBR": "Gerdau",
    "CSNA3": "Companhia_Siderúrgica_Nacional", "CSNA": "Companhia_Siderúrgica_Nacional",
    "RDOR3": "Rede_D'Or_São_Luiz", "RDOR": "Rede_D'Or_São_Luiz",
    "NU": "Nubank", "ROXO34": "Nubank",
    "MELI": "Mercado_Libre", "MELI34": "Mercado_Libre",
    # US / Global bellwethers
    "AAPL": "Apple_Inc.", "MSFT": "Microsoft", "NVDA": "Nvidia",
    "GOOGL": "Alphabet_Inc.", "GOOG": "Alphabet_Inc.",
    "AMZN": "Amazon_(company)", "META": "Meta_Platforms", "TSLA": "Tesla,_Inc.",
    "BRK.B": "Berkshire_Hathaway", "BRK-B": "Berkshire_Hathaway",
    "JPM": "JPMorgan_Chase", "BAC": "Bank_of_America", "GS": "Goldman_Sachs",
    "V": "Visa_Inc.", "MA": "Mastercard", "WMT": "Walmart",
    "JNJ": "Johnson_&_Johnson", "LLY": "Eli_Lilly_and_Company", "PFE": "Pfizer",
    "XOM": "ExxonMobil", "CVX": "Chevron_Corporation",
    "AVGO": "Broadcom", "AMD": "AMD", "INTC": "Intel", "TSM": "TSMC",
    "NFLX": "Netflix", "DIS": "The_Walt_Disney_Company", "BA": "Boeing",
    "KO": "The_Coca-Cola_Company", "PEP": "PepsiCo", "MCD": "McDonald's",
    "ORCL": "Oracle_Corporation", "CRM": "Salesforce", "PLTR": "Palantir_Technologies",
    # Crypto
    "BTC": "Bitcoin", "ETH": "Ethereum", "SOL": "Solana_(blockchain_platform)",
}

# Reviewed explicit ticker -> Portuguese Wikipedia article title (B3 & major global names).
CURATED_PT: dict[str, str] = {
    "PETR4": "Petrobras", "PETR3": "Petrobras", "PETR": "Petrobras",
    "VALE3": "Vale_S.A.", "VALE": "Vale_S.A.",
    "ITUB4": "Itaú_Unibanco", "ITUB3": "Itaú_Unibanco", "ITUB": "Itaú_Unibanco",
    "BBDC4": "Banco_Bradesco", "BBDC3": "Banco_Bradesco", "BBDC": "Banco_Bradesco",
    "BBAS3": "Banco_do_Brasil", "BBAS": "Banco_do_Brasil",
    "ABEV3": "Ambev", "ABEV": "Ambev",
    "WEGE3": "WEG", "WEGE": "WEG",
    "B3SA3": "B3_(bolsa_de_valores)", "B3SA": "B3_(bolsa_de_valores)",
    "ELET3": "Eletrobras", "ELET6": "Eletrobras", "ELET": "Eletrobras",
    "SUZB3": "Suzano_S.A.", "SUZB": "Suzano_S.A.",
    "JBSS3": "JBS", "JBSS": "JBS",
    "EMBR3": "Embraer", "EMBR": "Embraer",
    "RENT3": "Localiza", "RENT": "Localiza",
    "MGLU3": "Magazine_Luiza", "MGLU": "Magazine_Luiza",
    "RADL3": "Raia_Drogasil", "RADL": "Raia_Drogasil",
    "SBSP3": "Sabesp", "SBSP": "Sabesp",
    "GGBR4": "Gerdau", "GGBR": "Gerdau",
    "CSNA3": "Companhia_Siderúrgica_Nacional", "CSNA": "Companhia_Siderúrgica_Nacional",
    "NU": "Nubank", "ROXO34": "Nubank",
    "MELI": "Mercado_Livre", "MELI34": "Mercado_Livre",
    "AAPL": "Apple", "MSFT": "Microsoft", "NVDA": "Nvidia", "TSLA": "Tesla,_Inc.",
    "AMZN": "Amazon", "GOOGL": "Alphabet_Inc.", "META": "Meta_Platforms",
    "BTC": "Bitcoin", "ETH": "Ethereum",
}

DEFAULT_BASKET = ("PETR4", "VALE3", "ITUB4", "BBAS3", "WEGE3", "EMBR3", "NU",
                  "AAPL.US", "NVDA.US", "MSFT.US", "TSLA.US", "BTC-USD.CRYPTO")

_WIKILINK = re.compile(r"\[\[([^\]|#]+)")


def _norm_ticker(ticker: str) -> str:
    s = (ticker or "").strip().upper()
    for suf in ("-USD.CRYPTO", "-USDT.CRYPTO", ".CRYPTO", ".US", ".YF", ".SA", ".BZ"):
        if s.endswith(suf):
            s = s[: -len(suf)]
            break
    return s


def parse_sp500_articles(payload) -> dict[str, str]:
    """Extract {SYMBOL: Wikipedia_Article_Title} from the S&P 500 constituents wikitext (wikipedia_gics endpoint)."""
    text = ((payload or {}).get("parse") or {}).get("wikitext") if isinstance(payload, dict) else None
    if not isinstance(text, str):
        raise SourceError(SOURCE, "resposta sem wikitext do S&P 500 / response has no S&P 500 wikitext")
    start = text.find('id="constituents"')
    if start < 0:
        raise SourceError(SOURCE, "tabela de constituintes não encontrada / constituents table not found")
    start = text.rfind("{|", 0, start)
    end = text.find("\n|}", start)
    rows = text[start:end if end > 0 else len(text)].split("\n|-")
    head = None
    out: dict[str, str] = {}
    for block in rows[1:]:
        if head is None:
            names = [wikipedia_gics._clean(c).lower() for c in wikipedia_gics._cells(block)]
            if any("symbol" in n for n in names):
                head = names
                continue
        if head is None:
            continue
        cells = wikipedia_gics._cells(block)
        i_sym = next((i for i, n in enumerate(head) if "symbol" in n), None)
        i_sec = next((i for i, n in enumerate(head) if "security" in n), None)
        if i_sym is None or i_sec is None or max(i_sym, i_sec) >= len(cells):
            continue
        ms = wikipedia_gics._SYMBOL.search(cells[i_sym])
        sym = (ms.group(1) if ms else wikipedia_gics._clean(cells[i_sym])).strip().upper()
        ml = _WIKILINK.search(cells[i_sec])
        if sym and ml:
            title = ml.group(1).strip().replace(" ", "_")
            if title:
                out[sym] = title
    return out


def sp500_article_map(force: bool = False) -> dict[str, str]:
    """Cached {SYMBOL: Article_Title} for S&P 500 members from Wikipedia."""
    data, _, _ = kvcache.cached(
        "wiki:sp500_articles", 0 if force else MAP_TTL,
        lambda: parse_sp500_articles(net.get_json(wikipedia_gics.url(), SOURCE, timeout=30, headers={"User-Agent": USER_AGENT})),
    )
    return data


def resolve_article(ticker: str, project: str = "en.wikipedia", explicit: str | None = None,
                    allow_sp500_fetch: bool = True) -> tuple[str, str]:
    """Return (article_title, mapping_source). Raises LookupError when the ticker is not mapped."""
    if explicit and explicit.strip():
        art = explicit.strip().replace(" ", "_")
        return art, "explicit"
    sym = _norm_ticker(ticker)
    stem = sym[:4] if re.fullmatch(r"[A-Z]{4}\d{1,2}", sym) else sym
    table = CURATED_PT if project == "pt.wikipedia" else CURATED_EN
    if sym in table:
        return table[sym], "curated"
    if stem in table:
        return table[stem], "curated"
    if project == "en.wikipedia" and allow_sp500_fetch:
        try:
            sp = sp500_article_map()
            for k in (sym, sym.replace("-", "."), sym.replace(".", "-")):
                if k in sp:
                    return sp[k], "sp500_wiki"
        except Exception:  # noqa: BLE001 — offline or Wikipedia unavailable: fall through to unmapped
            pass
    raise LookupError(
        f"{ticker}: sem artigo Wikipedia mapeado em {project} (informe article= explicitamente) / "
        f"{ticker}: no mapped Wikipedia article on {project} (pass article= explicitly)"
    )


# ------------------------------------------------------------------ pure parser & analytics

def parse_pageviews(payload) -> list[dict]:
    """Parse Wikimedia pageviews JSON -> [{"date": "YYYY-MM-DD", "views": int}] ascending."""
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        raise SourceError(SOURCE, "formato do Wikimedia Pageviews mudou (sem 'items') / Wikimedia Pageviews format changed (no 'items')")
    by_day: dict[str, int] = {}
    for it in payload["items"]:
        if not isinstance(it, dict):
            continue
        ts = str(it.get("timestamp") or "")
        views = it.get("views")
        if len(ts) < 8 or not ts[:8].isdigit() or not isinstance(views, (int, float)) or isinstance(views, bool):
            continue
        day = f"{ts[:4]}-{ts[4:6]}-{ts[6:8]}"
        by_day[day] = int(views)
    return [{"date": d, "views": v} for d, v in sorted(by_day.items())]


def compute_attention(rows: list[dict], *, daily: bool = False) -> dict:
    """Rolling 7d/30d averages, z-score of recent 7d against prior baseline, ratio and peak. Pure.

    daily=True (NTRD, newstrends.py) adds the last day against the DAILY_BASE days before it: avg_base_1d, z_1d =
    (last − μ) / max(σ, √μ, 1) and ratio_1d = last / μ (null with fewer than 14 base days or a zero base)."""
    out_rows: list[dict] = []
    vals = [r["views"] for r in rows]
    for i, r in enumerate(rows):
        w7 = vals[max(0, i - 6): i + 1]
        w30 = vals[max(0, i - 29): i + 1]
        out_rows.append({
            "date": r["date"],
            "views": r["views"],
            "ma7": round(sum(w7) / len(w7), 1) if len(w7) >= 3 else None,
            "ma30": round(sum(w30) / len(w30), 1) if len(w30) >= 10 else None,
        })
    if not vals:
        return {"rows": [], "n_days": 0, "last_views": None, "last_date": None, "avg_7d": None, "avg_30d": None,
                "avg_base": None, "z_7d": None, "ratio_7d": None, "peak_date": None, "peak_views": None, "spike": False}
    last_views = vals[-1]
    last_date = rows[-1]["date"]
    avg_7d = sum(vals[-7:]) / len(vals[-7:])
    avg_30d = sum(vals[-30:]) / len(vals[-30:])
    base = vals[:-7] if len(vals) >= 21 else vals
    avg_base = sum(base) / len(base) if base else None
    sd_base = statistics.stdev(base) if len(base) >= 2 else None
    z_7d = None
    if avg_base is not None and sd_base is not None and len(base) >= 14:
        # Compare 7d mean against daily baseline (floor sd by sqrt(mean) to avoid tiny-count spikes)
        denom = max(sd_base, math.sqrt(max(avg_base, 1.0)), 1.0)
        z_7d = round((avg_7d - avg_base) / denom, 2)
    ratio_7d = round(avg_7d / avg_base, 2) if avg_base and avg_base > 0 else None
    peak_row = max(rows, key=lambda r: r["views"])
    extra = _daily_stats(vals) if daily else {}
    return {
        **extra,
        "rows": out_rows,
        "n_days": len(out_rows),
        "last_views": last_views,
        "last_date": last_date,
        "avg_7d": round(avg_7d, 1),
        "avg_30d": round(avg_30d, 1),
        "avg_base": round(avg_base, 1) if avg_base is not None else None,
        "z_7d": z_7d,
        "ratio_7d": ratio_7d,
        "peak_date": peak_row["date"],
        "peak_views": peak_row["views"],
        "spike": bool(z_7d is not None and z_7d >= 2.0 and (ratio_7d or 0) >= 1.5),
    }


DAILY_BASE = 28


def _daily_stats(vals: list) -> dict:
    """The last day's views against the DAILY_BASE days before it (compute_attention(daily=True))."""
    base = vals[-1 - DAILY_BASE:-1]
    out = {"avg_base_1d": None, "z_1d": None, "ratio_1d": None}
    if len(base) < 14:
        return out
    mu = sum(base) / len(base)
    sd = statistics.stdev(base)
    out["avg_base_1d"] = round(mu, 1)
    out["z_1d"] = round((vals[-1] - mu) / max(sd, math.sqrt(max(mu, 1.0)), 1.0), 2)
    out["ratio_1d"] = round(vals[-1] / mu, 3) if mu > 0 else None
    return out


# ------------------------------------------------------------------ cached fetcher

def pageviews(article: str, days: int = 90, project: str = "en.wikipedia", force: bool = False) -> dict:
    """Fetch daily human pageviews for an explicit Wikipedia article (cached 12 h)."""
    if project not in PROJECTS:
        raise ValueError(f"projeto Wikimedia inválido: {project} / invalid Wikimedia project: {project}")
    days = max(7, min(730, int(days)))
    art = article.strip().replace(" ", "_")
    end = date.today() - timedelta(days=1)
    start = end - timedelta(days=days - 1)
    enc = urllib.parse.quote(art, safe="")
    url = f"{BASE}/{project}/all-access/user/{enc}/daily/{start.strftime('%Y%m%d00')}/{end.strftime('%Y%m%d00')}"

    def _fetch():
        try:
            d = net.get_json(url, SOURCE, timeout=20, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        except SourceError as e:
            if e.status == 404:
                raise LookupError(f"Artigo '{art}' não encontrado em {project} / Article '{art}' not found on {project}") from None
            raise
        return parse_pageviews(d)

    rows, ingested, stale = kvcache.cached(f"wiki:pv:{project}:{art}:{days}", 0 if force else TTL, _fetch)
    stats = compute_attention(rows)
    return {
        "article": art,
        "project": project,
        "article_url": f"https://{project}.org/wiki/{urllib.parse.quote(art, safe='():_/')}",
        **stats,
        "source": SOURCE,
        "ingested_at": ingested,
        "stale": stale,
    }


def test() -> str:
    """Small live check for SOURCES and canary."""
    res = pageviews("Apple_Inc.", days=10, project="en.wikipedia", force=True)
    if not res["rows"]:
        raise SourceError(SOURCE, "sem visualizações para Apple_Inc. / no pageviews for Apple_Inc.")
    last = res["rows"][-1]
    return f"Apple_Inc. {last['views']} views em {last['date']} (média 7d: {res['avg_7d']})"
