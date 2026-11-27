"""ATTN: Wikimedia Pageviews attention proxy per company (and ranking across a basket or watch list).

Routes:
  GET /api/attn/rank      — attention z-score ranking: without tickers= uses wikimedia.DEFAULT_BASKET (public);
                            WITH tickers= (watch-list driven @W) is personal in ai_exposure.py (PUBLIC_WHEN).
  GET /api/attn/<ticker>  — daily human Wikipedia views, 7d/30d rolling averages, baseline z-score, optional
                            closing-price overlay (from CHART / app.h_prices).
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import config
from .net import SourceError, now_iso
from .sources import wikimedia

RANK_CAP = 20


def _flag(q: dict, key: str) -> bool:
    return str(q.get(key) or "").strip().lower() in ("1", "true", "yes", "sim", "on")


def _fixture_series(ticker: str, days: int, project: str) -> dict:
    td = date(2026, 11, 25)
    raw = [{"date": (td - timedelta(days=days - 1 - i)).isoformat(),
            "views": 2400 + (i % 7) * 180 + (1800 if i >= days - 3 else 0)}
           for i in range(min(days, 60))]
    stats = wikimedia.compute_attention(raw)
    art = wikimedia.CURATED_EN.get(wikimedia._norm_ticker(ticker), ticker.upper())
    return {
        "ticker": ticker.upper(), "article": art, "project": project,
        "article_url": f"https://{project}.org/wiki/{art}", "mapping_source": "fixture",
        **stats, "source": "FIXTURE", "ingested_at": now_iso(), "stale": False, "fixture": True,
    }


def _attach_prices(ticker: str, rows: list[dict]) -> tuple[list[dict], str | None, str | None]:
    """Attach closing price per calendar day where CHART has a bar (optional overlay)."""
    try:
        from .app import h_prices
        d = h_prices({"years": "2"}, ticker)
        by_date = {b["date"][:10]: b.get("adj_close") or b.get("close") for b in (d.get("bars") or []) if b.get("date")}
        src = " + ".join(d.get("sources") or []) or None
        merged = [{**r, "close": by_date.get(r["date"])} for r in rows]
        return merged, src, None
    except Exception as e:  # noqa: BLE001 — prices are an optional overlay
        return rows, None, str(e)[:160]


def h_attn_ticker(q, ticker):
    days = max(14, min(365, int(q.get("days") or 90)))
    project = (q.get("project") or "en.wikipedia").strip().lower()
    explicit = (q.get("article") or "").strip() or None
    force = _flag(q, "refresh")
    with_prices = str(q.get("prices") or "1").strip() != "0"

    if config.MODE == "fixtures":
        out = _fixture_series(ticker, days, project)
        if with_prices:
            out["rows"], out["price_source"], out["price_error"] = _attach_prices(ticker.upper(), out["rows"])
        return out

    article, mapping_source = wikimedia.resolve_article(ticker, project=project, explicit=explicit)
    res = wikimedia.pageviews(article, days=days, project=project, force=force)
    rows = res["rows"]
    price_source = price_error = None
    if with_prices:
        rows, price_source, price_error = _attach_prices(ticker.upper(), rows)
    return {
        **res,
        "ticker": ticker.upper(),
        "mapping_source": mapping_source,
        "rows": rows,
        "price_source": price_source,
        "price_error": price_error,
        "note": {
            "pt": "Visualizações diárias humanas (agent=user) na Wikipédia via Wikimedia REST API — proxy de atenção pública, não sinal causal.",
            "en": "Daily human pageviews (agent=user) on Wikipedia via Wikimedia REST API — a public attention proxy, not a causal signal.",
        },
    }


def h_attn_rank(q):
    from .corrmap import parse_tickers
    days = max(30, min(365, int(q.get("days") or 90)))
    project = (q.get("project") or "en.wikipedia").strip().lower()
    force = _flag(q, "refresh")
    listed = parse_tickers(q.get("tickers"), RANK_CAP)
    tickers = listed[:RANK_CAP] if listed else list(wikimedia.DEFAULT_BASKET)
    universe = "list" if listed else "default"

    def _one(tk: str) -> dict:
        if config.MODE == "fixtures":
            d = _fixture_series(tk, days, project)
            return {k: d[k] for k in ("ticker", "article", "article_url", "mapping_source", "last_views",
                                      "last_date", "avg_7d", "avg_30d", "avg_base", "z_7d", "ratio_7d",
                                      "peak_date", "peak_views", "spike")}
        try:
            art, msrc = wikimedia.resolve_article(tk, project=project)
            d = wikimedia.pageviews(art, days=days, project=project, force=force)
            return {
                "ticker": tk.upper(), "article": d["article"], "article_url": d["article_url"],
                "mapping_source": msrc,
                **{k: d[k] for k in ("last_views", "last_date", "avg_7d", "avg_30d", "avg_base",
                                     "z_7d", "ratio_7d", "peak_date", "peak_views", "spike")},
                "spark": [r["views"] for r in d["rows"][-21:]],
            }
        except (LookupError, SourceError, ValueError) as e:
            return {"ticker": tk.upper(), "article": None, "error": str(e)}

    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(_one, tickers))
    rows.sort(key=lambda r: (bool(r.get("error")), not r.get("spike"), r.get("z_7d") is None, -(r.get("z_7d") or 0), r["ticker"]))
    return {
        "universe": universe, "project": project, "days": days, "rows": rows,
        "as_of": now_iso(), "source": wikimedia.SOURCE,
    }


ROUTES_GET = [
    (r"^/api/attn/rank$", h_attn_rank),
    (r"^/api/attn/([A-Za-z0-9._^=\-]+)$", h_attn_ticker),
]
