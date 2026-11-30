"""GDELT DOC 2.0 routes: global news volume/tone timelines, recent global headlines (titles + links only) and signals.

Routes:
  GET /api/gdelt/timeline  — timelinevol + timelinetone for a ticker, query, theme or country (back to 2017)
  GET /api/gdelt/articles  — recent global articles (titles + links + domain + tone only; never full text)
  GET /api/gdelt/themes    — curated theme & country catalogue
  GET /api/gdelt/signals   — coverage/tone ranking: without tickers= uses public macro themes; WITH tickers=
                             evaluates a watch-list-driven universe (personal in ai_exposure.py, capped politely)
"""

import re

from . import config
from .net import SourceError, now_iso
from .sources import gdelt

WATCH_CAP = 8
PUBLIC_THEMES = ("inflation", "central_bank", "oil", "trade", "recession")


def _flag(q: dict, key: str) -> bool:
    return str(q.get(key) or "").strip().lower() in ("1", "true", "yes", "sim", "on")


def _resolve_q(q: dict) -> tuple[str | None, str | None]:
    """Return (resolved_query, ticker_label)."""
    raw_q = (q.get("q") or "").strip() or None
    ticker = (q.get("ticker") or "").strip().upper() or None
    if raw_q:
        return raw_q, ticker
    if ticker:
        return gdelt.resolve_ticker_query(ticker), ticker
    return None, None


def _fixture_timeline(label: str) -> dict:
    rows = [
        {"date": f"2026-11-{d:02d}", "vol": round(0.05 + (d % 5) * 0.015, 4), "tone": round(-0.8 + (d % 4) * 0.5, 3)}
        for d in range(1, 26)
    ]
    s = gdelt.summarize_vol_tone([{"date": r["date"], "value": r["vol"]} for r in rows],
                                 [{"date": r["date"], "value": r["tone"]} for r in rows])
    return {"query": label, **s, "source": "FIXTURE", "ingested_at": now_iso(), "stale": False, "fixture": True}


def _fixture_articles(label: str) -> dict:
    return {
        "query": label,
        "items": [
            {"title": f"{label}: global markets digest (fixture)", "url": "https://example.com/gdelt-1",
             "domain": "example.com", "date": "2026-11-25", "published_at": "2026-11-25T14:00:00Z",
             "country": "United States", "language": "English", "tone": 0.6},
        ],
        "source": "FIXTURE", "ingested_at": now_iso(), "stale": False, "fixture": True,
    }


def h_timeline(q):
    query, ticker = _resolve_q(q)
    theme = (q.get("theme") or "").strip() or None
    country = (q.get("country") or "").strip().upper() or None
    timespan = (q.get("timespan") or "3m").strip()
    start = (q.get("start") or "").strip() or None
    end = (q.get("end") or "").strip() or None
    force = _flag(q, "refresh")
    if config.MODE == "fixtures":
        out = _fixture_timeline(query or theme or "global")
        return {**out, "ticker": ticker, "theme": theme, "country": country}
    res = gdelt.vol_and_tone(query, timespan=timespan, start=start, end=end, country=country, theme=theme, force=force)
    return {**res, "ticker": ticker, "theme": theme, "country": country,
            "note": {"pt": "GDELT DOC 2.0: intensidade de volume (% da cobertura global monitorada) e tom médio (negativo < 0 < positivo).",
                     "en": "GDELT DOC 2.0: volume intensity (% of monitored global news) and average tone (negative < 0 < positive)."}}


def h_articles(q):
    from . import brapifirst
    from .sources import brapi_news

    ticker = (q.get("ticker") or "").strip().upper()
    country = (q.get("country") or "").strip().upper()
    if (country not in ("", "BR") or q.get("q") or q.get("theme")
            or (not ticker and country != "BR") or (ticker and not re.fullmatch(r"[A-Z]{4}[0-9]{1,2}", ticker))):
        return _legacy_articles(q)
    window = re.fullmatch(r"([1-9][0-9]*)(h|d|w|m)", (q.get("timespan") or "1m").lower())
    if not window:
        return _legacy_articles(q)
    hours = int(window[1]) * {"h": 1, "d": 24, "w": 168, "m": 720}[window[2]]

    def primary():
        result = brapi_news.news({"ticker": ticker, "hours": hours, "limit": q.get("limit") or 30})
        items = [{**g, "date": g["published_at"][:10], "domain": g["publisher"],
                  "country": "Brazil", "language": "Portuguese"} for g in result["groups"]]
        return {"items": items, "ticker": ticker or None, "query": ticker or "BR", "country": country or None,
                "source": "brapi", "ingested_at": result.get("requestedAt"), "stale": False}

    return brapifirst.prefer(primary, lambda: _legacy_articles(q), what="Brazil articles",
                             usable=lambda out: bool(out["items"]))


def _legacy_articles(q):
    query, ticker = _resolve_q(q)
    theme = (q.get("theme") or "").strip() or None
    country = (q.get("country") or "").strip().upper() or None
    timespan = (q.get("timespan") or "1m").strip()
    limit = max(1, min(100, int(q.get("limit") or 30)))
    force = _flag(q, "refresh")
    if config.MODE == "fixtures":
        out = _fixture_articles(query or theme or "global")
        return {**out, "ticker": ticker, "theme": theme, "country": country}
    res = gdelt.articles(query, timespan=timespan, maxrecords=limit, country=country, theme=theme, force=force)
    return {**res, "ticker": ticker, "theme": theme, "country": country,
            "licence_note": "GDELT DOC 2.0: apenas títulos, links e metadados (sem texto completo) / titles, links and metadata only (no full text)"}


def h_themes(q):
    return {
        "themes": [{"id": k, "query": v[0], "pt": v[1], "en": v[2]} for k, v in gdelt.THEMES.items()],
        "countries": sorted(gdelt.COUNTRY_FIPS.keys()),
        "min_date": gdelt.MIN_DATE,
    }


def h_signals(q):
    from .corrmap import parse_tickers
    listed = parse_tickers(q.get("tickers"), WATCH_CAP)
    timespan = (q.get("timespan") or "3m").strip()
    country = (q.get("country") or "").strip().upper() or None
    force = _flag(q, "refresh")
    rows = []
    if listed:
        for tk in listed[:WATCH_CAP]:
            gq = gdelt.resolve_ticker_query(tk)
            if config.MODE == "fixtures":
                d = _fixture_timeline(gq)
                rows.append({"label": tk, "ticker": tk, "query": gq, **{k: d[k] for k in ("vol_now", "vol_7d", "vol_mean", "vol_z", "vol_ratio", "tone_now", "tone_7d", "tone_mean", "tone_delta", "signal", "n_days")}})
                continue
            try:
                d = gdelt.vol_and_tone(gq, timespan=timespan, country=country, force=force)
                rows.append({"label": tk, "ticker": tk, "query": d["query"],
                             **{k: d[k] for k in ("vol_now", "vol_7d", "vol_mean", "vol_z", "vol_ratio", "tone_now", "tone_7d", "tone_mean", "tone_delta", "signal", "n_days")}})
            except SourceError as e:
                rows.append({"label": tk, "ticker": tk, "query": gq, "error": str(e)})
        universe = "list"
    else:
        for tid in PUBLIC_THEMES:
            meta = gdelt.THEMES[tid]
            if config.MODE == "fixtures":
                d = _fixture_timeline(meta[0])
                rows.append({"label": meta[2], "label_pt": meta[1], "theme": tid, "query": meta[0],
                             **{k: d[k] for k in ("vol_now", "vol_7d", "vol_mean", "vol_z", "vol_ratio", "tone_now", "tone_7d", "tone_mean", "tone_delta", "signal", "n_days")}})
                continue
            try:
                d = gdelt.vol_and_tone(None, theme=tid, timespan=timespan, country=country, force=force)
                rows.append({"label": meta[2], "label_pt": meta[1], "theme": tid, "query": d["query"],
                             **{k: d[k] for k in ("vol_now", "vol_7d", "vol_mean", "vol_z", "vol_ratio", "tone_now", "tone_7d", "tone_mean", "tone_delta", "signal", "n_days")}})
            except SourceError as e:
                rows.append({"label": meta[2], "label_pt": meta[1], "theme": tid, "query": meta[0], "error": str(e)})
        universe = "themes"
    rows.sort(key=lambda r: (bool(r.get("error")), r.get("vol_z") is None, -(r.get("vol_z") or 0)))
    return {"universe": universe, "timespan": timespan, "country": country, "rows": rows, "as_of": now_iso(),
            "source": gdelt.SOURCE, "cap": WATCH_CAP}


ROUTES_GET = [
    (r"^/api/gdelt/timeline$", h_timeline),
    (r"^/api/gdelt/articles$", h_articles),
    (r"^/api/gdelt/themes$", h_themes),
    (r"^/api/gdelt/signals$", h_signals),
]
