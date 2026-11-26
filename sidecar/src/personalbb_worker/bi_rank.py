"""BI: classification of research items (no AI) and the ranking formula (pure functions).

classify(feed, row, ticker_dict): nodes = the feed's defaults plus the taxonomy nodes whose dictionary matches the
title (one match) or the lead (two matches, or one inside the feed's own sector for a single-topic feed); country
nodes of Economics come only from macro publishers. Regions, coverages, themes and tickers work the same way.

score(item, ...): kind weight (paper/analysis 3, data/policy 2, speech 1.5, news 1) + 2·e^(−age/48 h) + outlets (other outlets with the same story, at most 3) + node match +
0.5·(language preference). The parts are returned, so the order on screen can be explained. There is no "most read".
"""

import math
import re
from datetime import datetime, timezone

from . import bi_taxonomy as tax
from . import newsfeed

KIND_WEIGHT = {"paper": 3.0, "analysis": 3.0, "data": 2.0, "policy": 2.0, "speech": 1.5, "news": 1.0, "podcast": 1.0}
MAX_EXTRA_NODES = 4
COUNTRY_NODES = {"econ_us", "econ_br", "econ_ea", "econ_uk", "econ_jp", "econ_cn", "econ_latam"}
UNDATED_AGE_H = 48.0  # an item without a date is never treated as fresher than two days

COVERAGE_WORDS = {
    "credit": "credit spread*;corporate bond*;corporate debt;high.yield;leveraged loan*;private credit;default rate*;debenture*;securiti*;delinquen*;inadimplencia",
    "ficc": "treasury yield*;yield curve;exchange rate*;oil price*;gold price*;commodit*;juros futuros;dolar;cambio;crude;copper;iron ore;minerio de ferro",
    "esg": "esg;climate;sustainab*;net.zero;emission*;governance;sustentab*;carbon",
    "policy": "regulat*;legislation;lawsuit*;antitrust;tariff*;congress;senate;regulac*;projeto de lei;leilao;decreto;rulemaking;supreme court;court",
    "strategy": "stock market*;equities;valuation*;factor investing;portfolio*;ibovespa;s&p 500",
    "macro": "inflation;gdp;unemployment;monetary policy;central bank*;interest rate*;inflacao;pib;selic;copom;recession",
}

# US-listed names -> ticker, for titles and leads (whole words, case-sensitive first letter). Ambiguous words stay out.
US_ALIASES = {
    "Exxon": "XOM", "ExxonMobil": "XOM", "Chevron": "CVX", "ConocoPhillips": "COP", "Occidental Petroleum": "OXY", "Diamondback": "FANG", "SLB": "SLB", "Halliburton": "HAL", "Baker Hughes": "BKR",
    "Kinder Morgan": "KMI", "Cheniere": "LNG", "Venture Global": "VG", "Valero": "VLO", "Marathon Petroleum": "MPC", "Phillips 66": "PSX", "NextEra": "NEE", "Duke Energy": "DUK", "Dominion Energy": "D",
    "Constellation Energy": "CEG", "Vistra": "VST", "First Solar": "FSLR", "Enphase": "ENPH", "Sunrun": "RUN", "GE Vernova": "GEV", "Plug Power": "PLUG", "Bloom Energy": "BE", "Fluence": "FLNC", "Oklo": "OKLO",
    "Cameco": "CCJ", "Tesla": "TSLA", "General Motors": "GM", "Rivian": "RIVN", "Lucid": "LCID", "Amazon": "AMZN", "Walmart": "WMT", "Costco": "COST", "Target Corp": "TGT", "Home Depot": "HD", "Best Buy": "BBY",
    "Kohl's": "KSS", "Macy's": "M", "Nike": "NKE", "Lululemon": "LULU", "McDonald's": "MCD", "Starbucks": "SBUX", "Chipotle": "CMG", "Marriott": "MAR", "Hilton": "HLT", "PepsiCo": "PEP", "Coca-Cola": "KO",
    "Kraft Heinz": "KHC", "General Mills": "GIS", "Mondelez": "MDLZ", "J.M. Smucker": "SJM", "JM Smucker": "SJM", "Tyson Foods": "TSN", "Procter & Gamble": "PG", "Estee Lauder": "EL", "Kroger": "KR", "Albertsons": "ACI",
    "Philip Morris": "PM", "Altria": "MO", "JPMorgan": "JPM", "JP Morgan": "JPM", "Bank of America": "BAC", "Wells Fargo": "WFC", "Citigroup": "C", "Goldman Sachs": "GS", "Morgan Stanley": "MS", "PNC": "PNC",
    "Capital One": "COF", "American Express": "AXP", "Mastercard": "MA", "PayPal": "PYPL", "BlackRock": "BLK", "Blackstone": "BX", "KKR": "KKR", "Progressive Corp": "PGR", "Allstate": "ALL", "Chubb": "CB",
    "Eli Lilly": "LLY", "Pfizer": "PFE", "Merck": "MRK", "AbbVie": "ABBV", "Johnson & Johnson": "JNJ", "Bristol Myers": "BMY", "Amgen": "AMGN", "Gilead": "GILD", "Regeneron": "REGN", "Vertex": "VRTX", "Moderna": "MRNA",
    "Medtronic": "MDT", "Abbott": "ABT", "Boston Scientific": "BSX", "Intuitive Surgical": "ISRG", "Stryker": "SYK", "UnitedHealth": "UNH", "Humana": "HUM", "Elevance": "ELV", "Cigna": "CI", "CVS": "CVS", "HCA": "HCA",
    "Boeing": "BA", "Lockheed Martin": "LMT", "Northrop Grumman": "NOC", "Caterpillar": "CAT", "Deere": "DE", "FedEx": "FDX", "UPS": "UPS", "Union Pacific": "UNP", "CSX": "CSX", "Norfolk Southern": "NSC",
    "Delta Air Lines": "DAL", "United Airlines": "UAL", "Southwest Airlines": "LUV", "Waste Management": "WM", "Republic Services": "RSG", "Nucor": "NUE", "Cleveland-Cliffs": "CLF", "Freeport": "FCX", "Alcoa": "AA",
    "Newmont": "NEM", "International Paper": "IP", "Dow Inc": "DOW", "LyondellBasell": "LYB", "Nutrien": "NTR", "Mosaic": "MOS", "Lennar": "LEN", "D.R. Horton": "DHI", "PulteGroup": "PHM", "Prologis": "PLD",
    "Equinix": "EQIX", "Nvidia": "NVDA", "NVIDIA": "NVDA", "Broadcom": "AVGO", "AMD": "AMD", "Intel": "INTC", "TSMC": "TSM", "Micron": "MU", "Qualcomm": "QCOM", "ASML": "ASML", "Applied Materials": "AMAT",
    "Microsoft": "MSFT", "Oracle": "ORCL", "Salesforce": "CRM", "Apple": "AAPL", "Dell": "DELL", "IBM": "IBM", "Accenture": "ACN", "Alphabet": "GOOGL", "Google": "GOOGL", "Meta Platforms": "META", "Netflix": "NFLX",
    "Disney": "DIS", "Comcast": "CMCSA", "Verizon": "VZ", "AT&T": "T", "T-Mobile": "TMUS", "Palo Alto Networks": "PANW", "CrowdStrike": "CRWD", "Fortinet": "FTNT", "Uber": "UBER", "Palantir": "PLTR", "Anthropic": "ANT",
}
_US_RX = re.compile(r"(?<![A-Za-z0-9])(" + "|".join(sorted((re.escape(a) for a in US_ALIASES), key=len, reverse=True)) + r")(?![A-Za-z0-9])")
_US_SYM = re.compile(r"(?:\$|\b(?:NYSE|NASDAQ|Nasdaq):\s?)([A-Z]{1,5})\b")
_US_KNOWN = {t for v in tax.NODES.values() for t in v["us"]} | set(US_ALIASES.values())


def _hits(rx, text: str) -> int:
    return len(set(rx.findall(text))) if rx is not None and text else 0


def match_nodes(feed: dict, title: str, lead: str) -> list[str]:
    """Taxonomy nodes of an item (accent-folded title and lead): the feed's defaults, then the best dictionary matches."""
    out = list(feed["nodes"])
    roots = {tax.path(n)[1] if len(tax.path(n)) > 1 else n for n in out}
    scored = []
    for nid, node in tax.NODES.items():
        rx = tax.node_rx(nid)
        if rx is None or nid in out:
            continue
        if nid in COUNTRY_NODES and (feed["kind"] == "news" or "macro" not in feed["coverages"]):
            continue
        ht, hl = _hits(rx, title), _hits(rx, lead)
        if not ht and not hl:
            continue
        top = tax.path(nid)[1] if len(tax.path(nid)) > 1 else nid
        ok = ht >= 1 or hl >= 2 or (hl == 1 and not feed["broad"] and top in roots)
        # generic words of macro and market nodes ("inflation", "liquidity") in a trade story need the title
        if feed["kind"] == "news" and tax.path(nid)[0] in ("econ", "eqs", "ficc", "credit", "gov") and not ht:
            ok = False
        if ok:
            # leaves of the feed's own sector first, then the strongest
            scored.append((3 * ht + hl + (0.5 if top in roots else 0) + 0.1 * len(tax.path(nid)), nid))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return out + [n for _, n in scored[:MAX_EXTRA_NODES]]


def match_regions(feed: dict, title: str, lead: str) -> list[str]:
    base = list(feed["regions"])
    found = []
    for r, words in tax.REGION_WORDS.items():
        rx = tax.words_rx(words)
        t, d = title, lead
        if r == "NA":
            t, d = re.sub(r"latin american?", " ", title), re.sub(r"latin american?", " ", lead)
        if _hits(rx, t) >= 1 or _hits(rx, d) >= 2:
            found.append(r)
    if base == ["GLOBAL"]:
        return found or base
    return list(dict.fromkeys(base + found))


def match_coverages(feed: dict, title: str, lead: str, tickers: list[str]) -> list[str]:
    out = list(feed["coverages"])
    for c, words in COVERAGE_WORDS.items():
        rx = tax.words_rx(words)
        if c not in out and (_hits(rx, title) >= 1 or _hits(rx, lead) >= 2):
            out.append(c)
    if tickers and "company" not in out:
        out.append("company")
    return out


def match_themes(title: str, lead: str) -> list[str]:
    return [t["id"] for t in tax.THEMES if _hits(tax.words_rx(t["words"]), title) >= 1 or _hits(tax.words_rx(t["words"]), lead) >= 2]


def match_tickers(text: str, ticker_dict: dict | None) -> list[str]:
    """B3 tickers (newsfeed's dictionary) and US-listed names; US codes carry .US, as the terminal's commands expect."""
    out = list(newsfeed.tickers_of(text, ticker_dict)) if ticker_dict else []
    us = {US_ALIASES[m] for m in _US_RX.findall(text)} | {m for m in _US_SYM.findall(text) if m in _US_KNOWN}
    return out[:6] + [f"{t}.US" for t in sorted(us)][:6]


def classify(feed: dict, row: dict, ticker_dict: dict | None = None) -> dict:
    """{nodes, regions, coverages, themes, tickers} of a feed row."""
    title, lead = tax.fold(row["title"]), tax.fold(" ".join([row.get("summary") or "", " ".join(row.get("cats") or [])]))
    tickers = match_tickers(f"{row['title']} {row.get('summary') or ''}", ticker_dict)
    return {"nodes": match_nodes(feed, title, lead), "regions": match_regions(feed, title, lead),
            "coverages": match_coverages(feed, title, lead, tickers), "themes": match_themes(title, lead), "tickers": tickers}


# ------------------------------------------------------------------ ranking

def age_hours(item: dict, now: datetime) -> float:
    raw = item.get("published_at") or item.get("collected_at")
    try:
        dt = datetime.fromisoformat((raw or "").replace("Z", "+00:00"))
    except ValueError:
        return 24.0 * 30
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    age = max(0.0, (now - dt).total_seconds() / 3600)
    return age if item.get("published_at") else max(age, UNDATED_AGE_H)


def score(item: dict, now: datetime, node_set: set[str] | None = None, lang: str | None = None, outlets: int = 1) -> dict:
    """{score, parts}: the published formula (module docstring)."""
    parts = {"kind": KIND_WEIGHT.get(item["kind"], 1.0), "recency": 2.0 * math.exp(-age_hours(item, now) / 48.0),
             "outlets": float(min(max(outlets - 1, 0), 3)), "node": 1.0 if (bool(node_set & set(item["nodes"])) if node_set else bool(item["nodes"])) else 0.0,
             "lang": 0.5 if lang and item.get("lang") == lang else 0.0}
    parts = {k: round(v, 3) for k, v in parts.items()}
    return {"score": round(sum(parts.values()), 3), "parts": parts}


def diversify(ranked: list[dict], limit: int, per_feed: int | None, per_publisher: int | None = None) -> list[dict]:
    """The first `limit` items with at most per_feed items of one feed (and per_publisher of one publisher); short lists
    are topped up with the rest."""
    out, rest, seen, pubs = [], [], {}, {}
    for it in ranked:
        if len(out) >= limit:
            break
        if (per_feed and seen.get(it["feed"], 0) >= per_feed) or (per_publisher and pubs.get(it["publisher"], 0) >= per_publisher):
            rest.append(it)
            continue
        seen[it["feed"]] = seen.get(it["feed"], 0) + 1
        pubs[it["publisher"]] = pubs.get(it["publisher"], 0) + 1
        out.append(it)
    return out + rest[: max(0, limit - len(out))]
