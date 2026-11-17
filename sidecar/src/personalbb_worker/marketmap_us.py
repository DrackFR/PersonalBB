"""IMAP: the intraday market map (MMAP views) for US indices — the S&P 500 and the DJIA by GICS sector.

Members, delayed quotes and share counts come from one TradingView scanner call restricted to the index's
symbol set ("SYML:SP;SPX", "SYML:DJ;DJI"); the index level itself from a second call on its ticker, so the centre of
the map shows the published index move rather than our reconstruction of it. GICS sector and sub-industry come from
Wikipedia's S&P 500 constituents table (every DJIA member is also an S&P 500 member); a member missing there
(added in the last days) falls back to a coarse mapping of TradingView's own sector, and the payload says so.

Weights follow each index's method as closely as free data allows:
  S&P 500  float-adjusted market cap = last price × float shares of that share class (GOOG and GOOGL each with their
           own float, so a dual-class company is not counted twice as it would be with TradingView's company-level
           market cap). S&P's own investable weight factors are licensed, so the weights are close, not exact.
  DJIA     price-weighted: weight = price / sum of prices, which is exact (the Dow divisor cancels out).

Quotes are TradingView's delayed feed (15 min for NYSE/Nasdaq without a subscription); the snapshot is cached
QUOTE_TTL seconds and, when a refresh fails, the last copy is served with every quote marked stale.
"""

import json
import time
from datetime import datetime, timezone

from . import store
from .net import SourceError, now_iso
from .sources import tradingview_scanner as tvs
from .sources import wikipedia_gics

QUOTE_TTL = 60
GICS_TTL = 7 * 86400

INDEXES = {
    "SPX": {"name": "S&P 500", "set": "SYML:SP;SPX", "quote": "SP:SPX", "weighting": "cap"},
    "DJIA": {"name": "DJIA", "set": "SYML:DJ;DJI", "quote": "DJ:DJI", "weighting": "price"},
}
ALIASES = {"SPX": "SPX", "SP500": "SPX", "S&P500": "SPX", "GSPC": "SPX", "^GSPC": "SPX", "INX": "SPX", "SPX.IDX": "SPX",
           "DJIA": "DJIA", "DJI": "DJIA", "^DJI": "DJIA", "DOW": "DJIA", "INDU": "DJIA", "DJI.IDX": "DJIA"}

# GICS sector (English, as Wikipedia writes it) -> (id, pt)
GICS = {
    "Information Technology": ("it", "Tecnologia da Informação"),
    "Financials": ("fin", "Financeiro"),
    "Health Care": ("hc", "Saúde"),
    "Consumer Discretionary": ("cd", "Consumo Discricionário"),
    "Communication Services": ("cs", "Serviços de Comunicação"),
    "Industrials": ("ind", "Industriais"),
    "Consumer Staples": ("stp", "Consumo Básico"),
    "Energy": ("en", "Energia"),
    "Utilities": ("utl", "Utilidade Pública"),
    "Real Estate": ("re", "Imobiliário"),
    "Materials": ("mat", "Materiais"),
}
# TradingView's own sector -> nearest GICS sector, only for members Wikipedia does not list yet.
TV_TO_GICS = {
    "Electronic Technology": "Information Technology", "Technology Services": "Information Technology",
    "Finance": "Financials", "Health Technology": "Health Care", "Health Services": "Health Care",
    "Retail Trade": "Consumer Discretionary", "Consumer Durables": "Consumer Discretionary",
    "Consumer Services": "Consumer Discretionary", "Consumer Non-Durables": "Consumer Staples",
    "Energy Minerals": "Energy", "Utilities": "Utilities", "Communications": "Communication Services",
    "Producer Manufacturing": "Industrials", "Industrial Services": "Industrials", "Transportation": "Industrials",
    "Commercial Services": "Industrials", "Distribution Services": "Industrials",
    "Process Industries": "Materials", "Non-Energy Minerals": "Materials",
}

COLUMNS = ["name", "description", "close", "change", "float_shares_outstanding", "total_shares_outstanding",
           "market_cap_basic", "sector", "industry", "update_mode"]


def canonical(code: str | None) -> str | None:
    return ALIASES.get((code or "").strip().upper())


def _num(x) -> float | None:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None


# ------------------------------------------------------------------ sources (cached)

def _snapshot(code: str, force: bool = False) -> tuple[dict, str | None]:
    """{"epoch", "rows": [...], "index": {...} | None} for an index, cached QUOTE_TTL; on failure the last copy with
    "stale": True and the error text (raises when there is no copy)."""
    key = f"mmap:us:{code}"
    hit = json.loads(store.kv_get(key) or "null")
    if hit and not force and time.time() - hit["epoch"] < QUOTE_TTL:
        return hit, None
    spec = INDEXES[code]
    try:
        _, rows = tvs.scan("america", COLUMNS, [], sort="market_cap_basic", desc=True, limit=1000, usd=False,
                           symbols={"symbolset": [spec["set"]]})
        if not rows:
            raise SourceError(tvs.SOURCE, f"nenhum membro devolvido para {spec['name']} (o conjunto do índice mudou?) / no member returned for {spec['name']} (did the index set change?)")
    except SourceError as e:
        if not hit:
            raise
        return {**hit, "stale": True}, str(e)
    idx = None
    try:
        _, ir = tvs.scan("america", ["name", "description", "close", "change", "update_mode"], [], limit=5, usd=False,
                         symbols={"tickers": [spec["quote"]]})
        if ir:
            idx = {"last": _num(ir[0].get("close")), "ret": (_num(ir[0].get("change")) or 0) / 100 if _num(ir[0].get("change")) is not None else None,
                   "mode": ir[0].get("update_mode")}
    except SourceError:
        idx = (hit or {}).get("index")
    snap = {"epoch": time.time(), "rows": rows, "index": idx}
    store.kv_set(key, json.dumps(snap))
    return snap, None


def _gics() -> tuple[dict[str, dict], str | None, bool]:
    """({ticker: {name, sector, sub}}, error, stale). Cached GICS_TTL; a failed refresh keeps the last copy."""
    hit = json.loads(store.kv_get("mmap:gics") or "null")
    if hit and time.time() - hit["epoch"] < GICS_TTL:
        return hit["map"], None, False
    try:
        m = wikipedia_gics.fetch()
    except SourceError as e:
        return (hit or {}).get("map") or {}, str(e), bool(hit)
    store.kv_set("mmap:gics", json.dumps({"epoch": time.time(), "map": m}))
    return m, None, False


# ------------------------------------------------------------------ map

def members_of(rows: list[dict], gics: dict[str, dict], weighting: str) -> tuple[list[dict], list[str]]:
    """Member dicts with weights normalised to 1 (cap: price × float shares; price: price) -> (members, tickers
    classified by the TradingView fallback)."""
    out, fallback = [], []
    for r in rows:
        tk = (r.get("name") or r.get("symbol", "").split(":")[-1]).upper()
        close = _num(r.get("close"))
        if weighting == "price":
            raw = close
        else:
            shares = _num(r.get("float_shares_outstanding")) or _num(r.get("total_shares_outstanding"))
            raw = close * shares if close and shares else _num(r.get("market_cap_basic"))
        g = gics.get(tk) or gics.get(tk.replace(".", "-")) or gics.get(tk.replace("-", "."))
        if g and g.get("sector") in GICS:
            sector, sub, name = g["sector"], g.get("sub") or g["sector"], g.get("name") or r.get("description") or tk
        else:
            sector = TV_TO_GICS.get(r.get("sector") or "", "")
            sub = r.get("industry") or sector
            name = r.get("description") or tk
            fallback.append(tk)
        chg = _num(r.get("change"))
        out.append({"ticker": tk, "name": name, "raw": raw if raw and raw > 0 else None, "ret": chg / 100 if chg is not None else None,
                    "last": close, "sector": sector, "sub": sub, "tv_sector": r.get("sector"), "tv_industry": r.get("industry")})
    tot = sum(m["raw"] or 0 for m in out)
    for m in out:
        m["weight"] = (m.pop("raw") or 0) / tot if tot > 0 else None
    return out, fallback


def by_index(code: str, force: bool = False) -> dict:
    from .marketmap import aggregate  # shared aggregation (marketmap imports this module lazily too)

    code = canonical(code) or code
    spec = INDEXES[code]
    snap, err = _snapshot(code, force)
    gics, gerr, gstale = _gics()
    ms, fallback = members_of(snap["rows"], gics, spec["weighting"])
    stale = bool(snap.get("stale"))
    groups: dict[str, dict] = {}
    for m in ms:
        sid, pt = GICS.get(m["sector"], ("na", "Sem setor"))
        g = groups.setdefault(sid, {"id": sid, "name": pt, "name_en": m["sector"] or "No sector", "members": []})
        g["members"].append({"ticker": m["ticker"], "name": m["name"], "weight": m["weight"], "ret": m["ret"], "last": m["last"],
                             "time": None, "stale": stale, "sub": m["sub"], "sector_raw": m["tv_sector"]})
    out_groups, total = aggregate(list(groups.values()))
    asof = datetime.fromtimestamp(snap["epoch"], timezone.utc).isoformat(timespec="seconds")
    missing = [m["ticker"] for g in out_groups for m in g["members"] if m["ret"] is None]
    idx = snap.get("index") or {}
    weights_note = (
        {"pt": "Tamanho = valor de mercado ajustado ao free float (último × ações em circulação livre da classe, TradingView): perto do peso S&P, não idêntico.",
         "en": "Size = float-adjusted market cap (last × float shares of the class, TradingView): close to S&P's weight, not identical."}
        if spec["weighting"] == "cap" else
        {"pt": "Tamanho = peso por preço, como o próprio índice (preço ÷ soma dos preços).",
         "en": "Size = price weight, as the index itself (price ÷ sum of prices)."})
    notes = [
        weights_note,
        {"pt": "Setor e subindústria GICS pela tabela de constituintes do S&P 500 na Wikipédia; retorno do dia pelo TradingView (atraso de ~15 min); setores = média ponderada pelo peso.",
         "en": "GICS sector and sub-industry from Wikipedia's S&P 500 constituents table; day's return from TradingView (~15 min delay); sectors = weight-averaged."},
        {"pt": "Centro = variação publicada do índice; quando indisponível, a média ponderada dos membros.",
         "en": "Centre = the index's published move; when unavailable, the weight-averaged members."},
    ]
    if fallback:
        notes.append({"pt": f"Sem GICS na Wikipédia ({len(fallback)}): {', '.join(fallback[:10])}{'…' if len(fallback) > 10 else ''} — setor aproximado pelo do TradingView.",
                      "en": f"No GICS on Wikipedia ({len(fallback)}): {', '.join(fallback[:10])}{'…' if len(fallback) > 10 else ''} — sector approximated from TradingView's."})
    if stale:
        notes.append({"pt": "Falha no TradingView: mapa da última leitura em cache (desatualizado).",
                      "en": "TradingView failed: map from the last cached read (stale)."})
    if gstale:
        notes.append({"pt": "Falha na Wikipédia: classificação GICS da última cópia em cache.",
                      "en": "Wikipedia failed: GICS classification from the last cached copy."})
    errors = [e for e in (err, gerr) if e]
    return {"mode": "sector", "market": "us", "index": code, "index_name": spec["name"], "weighting": spec["weighting"],
            "index_ret": idx.get("ret"), "index_last": idx.get("last"),
            "groups": out_groups, "total": total, "asof": asof, "asof_min": asof, "fetched_at": now_iso(),
            "stale_quotes": [m["ticker"] for g in out_groups for m in g["members"]] if stale else [],
            "quotes_cached_at": asof if stale else None,
            "portfolio_date": None, "stale": False, "gics_fallback": fallback,
            "source": "TradingView (membros, cotações com atraso, ações em free float) + Wikipédia (GICS)",
            "notes": notes, "missing": missing, "errors": errors, "limited": False,
            "indexes": [{"code": c, "name": s["name"]} for c, s in INDEXES.items()]}
