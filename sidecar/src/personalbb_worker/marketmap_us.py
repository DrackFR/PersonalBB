"""IMAP: the intraday market map (MMAP views) for indices outside B3 — the S&P 500, Nasdaq-100, DJIA and
Russell 2000, and the main European and Asia-Pacific benchmarks (Euro Stoxx 50, FTSE 100, DAX, CAC 40, IBEX 35,
FTSE MIB, AEX, SMI, OMXS30, Nikkei 225, Hang Seng, CSI 300, KOSPI 200, Nifty 50, S&P/ASX 200) — by sector.

Members, delayed quotes and share counts come from one TradingView scanner call restricted to the index's symbol
set ("SYML:SP;SPX", "SYML:XETR;DAX", …); the index level itself from a second call on its ticker (the "global" path
with no market list, the only way TVC:/FTSE:/SP: index symbols are found), so the centre of the map shows the
published index move rather than our reconstruction of it.

Sectors: for the S&P 500, Nasdaq-100 and DJIA, GICS sector and sub-industry come from Wikipedia's S&P 500
constituents table; a member missing there (a Nasdaq-100 member outside the S&P 500, or one added in the last days)
falls back to a coarse mapping of TradingView's own sector, and the payload says so. Every other index is classified
that way throughout (sector = nearest GICS sector of TradingView's sector, sub = TradingView's industry): official
GICS is licensed and there is no free copy for those markets.

Weights follow each index's method as closely as free data allows:
  cap      (S&P 500, Nasdaq-100, Russell 2000) float-adjusted market cap = last price × float shares of that share
           class (GOOG and GOOGL each with their own float, so a dual-class company is not counted twice as it
           would be with TradingView's company-level market cap). Providers' investable weight factors and caps are
           licensed, so the weights are close, not exact.
  usdcap   (every non-US index) TradingView's market cap in US$ × float shares / total shares: one currency even
           when the members trade in several (the FTSE 100 has GBX, EUR and USD lines). Per-stock caps (SMI, HSI,
           Nifty…) and the Nikkei's price weighting are not reproduced; the notes say so.
  price    (DJIA) weight = price / sum of prices, which is exact (the Dow divisor cancels out).

Quotes are TradingView's delayed feed (10–20 min without a subscription, end of day for some indices); the snapshot
is cached QUOTE_TTL seconds and, when a refresh fails, the last copy is served with every quote marked stale.
"""

import json
import time
from datetime import datetime, timezone

from . import store
from .geqs import to_id
from .net import SourceError, now_iso
from .sources import tradingview_scanner as tvs
from .sources import wikipedia_gics

QUOTE_TTL = 60
GICS_TTL = 7 * 86400
MAX_MEMBERS = 2500  # the Russell 2000 has ~1 950 lines on TradingView


def _ix(name, symset, quote, weighting="usdcap", market="america", region="eu", gics="tv", markets=None, method=None):
    return {"name": name, "set": symset, "quote": quote, "weighting": weighting, "market": market, "markets": markets,
            "region": region, "gics": gics, "method": method}


# Order = the order of the index buttons and menu. region: us | eu | apac. Symbol sets checked live on 2026-11-29.
INDEXES = {
    "SPX": _ix("S&P 500", "SYML:SP;SPX", "SP:SPX", "cap", region="us", gics="wiki"),
    "NDX": _ix("Nasdaq-100", "SYML:NASDAQ;NDX", "NASDAQ:NDX", "cap", region="us", gics="wiki"),
    "DJIA": _ix("DJIA", "SYML:DJ;DJI", "DJ:DJI", "price", region="us", gics="wiki"),
    "RUT": _ix("Russell 2000", "SYML:TVC;RUT", "TVC:RUT", "cap", region="us"),
    "SX5E": _ix("Euro Stoxx 50", "SYML:TVC;SX5E", "TVC:SX5E", market="global",
                markets=list(tvs.GLOBAL_MARKETS) + ["belgium", "finland", "ireland", "portugal"]),
    "UKX": _ix("FTSE 100", "SYML:TVC;UKX", "FTSE:UKX", market="uk"),
    "DAX": _ix("DAX", "SYML:XETR;DAX", "XETR:DAX", market="germany"),
    "PX1": _ix("CAC 40", "SYML:EURONEXT;PX1", "EURONEXT:PX1", market="france"),
    "IBEX": _ix("IBEX 35", "SYML:BME;IBC", "BME:IBC", market="spain"),
    "FTSEMIB": _ix("FTSE MIB", "SYML:INDEX;FTSEMIB", "INDEX:FTSEMIB", market="italy"),
    "AEX": _ix("AEX", "SYML:EURONEXT;AEX", "EURONEXT:AEX", market="netherlands"),
    "SMI": _ix("SMI", "SYML:SIX;SMI", "SIX:SMI", market="switzerland"),
    "OMXS30": _ix("OMX Stockholm 30", "SYML:OMXSTO;OMXS30", "OMXSTO:OMXS30", market="sweden"),
    "NI225": _ix("Nikkei 225", "SYML:TVC;NI225", "TVC:NI225", market="japan", region="apac", method={
        "pt": "O Nikkei 225 é ponderado por preço (com os fatores de ajuste da Nikkei); aqui o tamanho é o valor de mercado em free float, então os pesos diferem bastante dos oficiais.",
        "en": "The Nikkei 225 is price-weighted (with Nikkei's adjustment factors); here size is the float-adjusted market cap, so weights differ markedly from the official ones."}),
    "HSI": _ix("Hang Seng", "SYML:HSI;HSI", "HSI:HSI", market="hongkong", region="apac"),
    "CSI300": _ix("CSI 300", "SYML:SSE;000300", "SSE:000300", market="china", region="apac"),
    "KOSPI200": _ix("KOSPI 200", "SYML:KRX;KOSPI200", "KRX:KOSPI200", market="korea", region="apac"),
    "NIFTY": _ix("Nifty 50", "SYML:NSE;NIFTY", "NSE:NIFTY", market="india", region="apac"),
    "XJO": _ix("S&P/ASX 200", "SYML:ASX;XJO", "SP:XJO", market="australia", region="apac"),
}
ALIASES = {c: c for c in INDEXES} | {
    "SP500": "SPX", "S&P500": "SPX", "GSPC": "SPX", "^GSPC": "SPX", "INX": "SPX", "SPX.IDX": "SPX",
    "DJI": "DJIA", "^DJI": "DJIA", "DOW": "DJIA", "INDU": "DJIA", "DJI.IDX": "DJIA",
    "NASDAQ100": "NDX", "^NDX": "NDX", "NQ100": "NDX",
    "R2000": "RUT", "RUSSELL2000": "RUT", "RTY": "RUT", "^RUT": "RUT",
    "STOXX50": "SX5E", "STOXX50E": "SX5E", "^STOXX50E": "SX5E", "EUROSTOXX50": "SX5E", "ESTX50": "SX5E",
    "FTSE": "UKX", "FTSE100": "UKX", "^FTSE": "UKX", "UK100": "UKX",
    "DAX40": "DAX", "^GDAXI": "DAX", "GDAXI": "DAX", "DE40": "DAX",
    "CAC": "PX1", "CAC40": "PX1", "^FCHI": "PX1", "FCHI": "PX1", "FR40": "PX1",
    "IBEX35": "IBEX", "IBC": "IBEX", "^IBEX": "IBEX",
    "MIB": "FTSEMIB", "FTMIB": "FTSEMIB", "IT40": "FTSEMIB",
    "^AEX": "AEX", "^SSMI": "SMI", "SSMI": "SMI", "OMX": "OMXS30", "^OMX": "OMXS30",
    "NIKKEI": "NI225", "N225": "NI225", "^N225": "NI225", "NKY": "NI225", "JP225": "NI225",
    "HANGSENG": "HSI", "^HSI": "HSI", "HK50": "HSI",
    "CSI": "CSI300", "000300": "CSI300",
    "KOSPI": "KOSPI200", "KS200": "KOSPI200", "^KS200": "KOSPI200",
    "NIFTY50": "NIFTY", "^NSEI": "NIFTY", "NSEI": "NIFTY",
    "ASX200": "XJO", "^AXJO": "XJO", "AXJO": "XJO", "AU200": "XJO",
}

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
# TradingView's own sector -> nearest GICS sector: members Wikipedia does not list, and every index outside the US.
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
# TradingView industries whose GICS sector differs from their TradingView sector's (checked first): REITs and real
# estate developers sit in "Finance", investment trusts (FTSE 100, ASX) in "Miscellaneous".
TV_INDUSTRY_TO_GICS = {
    "Real Estate Investment Trusts": "Real Estate", "Real Estate Development": "Real Estate",
    "Investment Trusts/Mutual Funds": "Financials",
}


def tv_sector(r: dict) -> str:
    """Nearest GICS sector of a TradingView row ("" when unmapped)."""
    return TV_INDUSTRY_TO_GICS.get(r.get("industry") or "") or TV_TO_GICS.get(r.get("sector") or "", "")

COLUMNS = ["name", "description", "close", "change", "float_shares_outstanding", "total_shares_outstanding",
           "market_cap_basic", "sector", "industry", "update_mode", "currency", "country"]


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
        _, rows = tvs.scan(spec["market"], COLUMNS, [], sort="market_cap_basic", desc=True, limit=MAX_MEMBERS,
                           usd=spec["weighting"] == "usdcap", symbols={"symbolset": [spec["set"]]}, markets=spec["markets"])
        if not rows:
            raise SourceError(tvs.SOURCE, f"nenhum membro devolvido para {spec['name']} (o conjunto do índice mudou?) / no member returned for {spec['name']} (did the index set change?)")
    except SourceError as e:
        if not hit:
            raise
        return {**hit, "stale": True}, str(e)
    idx = None
    try:
        _, ir = tvs.scan("global", ["name", "description", "close", "change", "update_mode"], [], limit=5, usd=False,
                         symbols={"tickers": [spec["quote"]]}, markets=[])
        if ir:
            chg = _num(ir[0].get("change"))
            idx = {"last": _num(ir[0].get("close")), "ret": chg / 100 if chg is not None else None, "mode": ir[0].get("update_mode")}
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

def members_of(rows: list[dict], gics: dict[str, dict], weighting: str, market: str | None = None,
               classify: str = "wiki") -> tuple[list[dict], list[str]]:
    """Member dicts with weights normalised to 1 (cap: price × float shares; usdcap: US$ market cap × float / total
    shares; price: price) -> (members, tickers classified by the TradingView fallback). classify="tv" classifies
    every member by TradingView's sector and reports none as a fallback."""
    out, fallback = [], []
    for r in rows:
        tk = (r.get("name") or r.get("symbol", "").split(":")[-1]).upper()
        close = _num(r.get("close"))
        flt, tot_sh, mcap = _num(r.get("float_shares_outstanding")), _num(r.get("total_shares_outstanding")), _num(r.get("market_cap_basic"))
        if weighting == "price":
            raw = close
        elif weighting == "usdcap":
            raw = mcap * min(1.0, flt / tot_sh) if mcap and flt and tot_sh else mcap
        else:
            shares = flt or tot_sh
            raw = close * shares if close and shares else mcap
        g = (gics.get(tk) or gics.get(tk.replace(".", "-")) or gics.get(tk.replace("-", "."))) if classify == "wiki" else None
        if g and g.get("sector") in GICS:
            sector, sub, name = g["sector"], g.get("sub") or g["sector"], g.get("name") or r.get("description") or tk
        else:
            sector = tv_sector(r)
            sub = r.get("industry") or sector
            name = r.get("description") or tk
            if classify == "wiki":
                fallback.append(tk)
        chg = _num(r.get("change"))
        out.append({"ticker": tk, "id": to_id(r.get("symbol") or "", market, r.get("country")), "name": name,
                    "raw": raw if raw and raw > 0 else None, "ret": chg / 100 if chg is not None else None,
                    "last": close, "currency": r.get("currency"), "sector": sector, "sub": sub,
                    "tv_sector": r.get("sector"), "tv_industry": r.get("industry")})
    tot = sum(m["raw"] or 0 for m in out)
    for m in out:
        m["weight"] = (m.pop("raw") or 0) / tot if tot > 0 else None
    return out, fallback


WEIGHT_NOTES = {
    "cap": {"pt": "Tamanho = valor de mercado ajustado ao free float (último × ações em circulação livre da classe, TradingView): perto do peso oficial, não idêntico.",
            "en": "Size = float-adjusted market cap (last × float shares of the class, TradingView): close to the official weight, not identical."},
    "usdcap": {"pt": "Tamanho = valor de mercado em US$ × fração em free float (TradingView): perto do peso oficial, sem os tetos por ativo do índice.",
               "en": "Size = market cap in US$ × float fraction (TradingView): close to the official weight, without the index's per-stock caps."},
    "price": {"pt": "Tamanho = peso por preço, como o próprio índice (preço ÷ soma dos preços).",
              "en": "Size = price weight, as the index itself (price ÷ sum of prices)."},
}


def by_index(code: str, force: bool = False) -> dict:
    from .marketmap import aggregate  # shared aggregation (marketmap imports this module lazily too)

    code = canonical(code) or code
    spec = INDEXES[code]
    wiki = spec["gics"] == "wiki"
    snap, err = _snapshot(code, force)
    gics, gerr, gstale = _gics() if wiki else ({}, None, False)
    ms, fallback = members_of(snap["rows"], gics, spec["weighting"], spec["market"], "wiki" if wiki else "tv")
    stale = bool(snap.get("stale"))
    groups: dict[str, dict] = {}
    for m in ms:
        sid, pt = GICS.get(m["sector"], ("na", "Sem setor"))
        g = groups.setdefault(sid, {"id": sid, "name": pt, "name_en": m["sector"] or "No sector", "members": []})
        g["members"].append({"ticker": m["ticker"], "id": m["id"], "name": m["name"], "weight": m["weight"], "ret": m["ret"],
                             "last": m["last"], "currency": m["currency"], "time": None, "stale": stale, "sub": m["sub"],
                             "sector_raw": m["tv_sector"]})
    out_groups, total = aggregate(list(groups.values()))
    asof = datetime.fromtimestamp(snap["epoch"], timezone.utc).isoformat(timespec="seconds")
    missing = [m["ticker"] for g in out_groups for m in g["members"] if m["ret"] is None]
    idx = snap.get("index") or {}
    notes = [WEIGHT_NOTES[spec["weighting"]]]
    if spec["method"]:
        notes.append(spec["method"])
    if wiki:
        notes.append({"pt": "Setor e subindústria GICS pela tabela de constituintes do S&P 500 na Wikipédia; retorno do dia pelo TradingView (atraso de ~15 min); setores = média ponderada pelo peso.",
                      "en": "GICS sector and sub-industry from Wikipedia's S&P 500 constituents table; day's return from TradingView (~15 min delay); sectors = weight-averaged."})
    else:
        notes.append({"pt": "Setor = o setor GICS mais próximo da classificação do TradingView (o GICS oficial é licenciado); subsetor = indústria do TradingView; retorno do dia pelo TradingView (com atraso); setores = média ponderada pelo peso.",
                      "en": "Sector = the nearest GICS sector to TradingView's classification (official GICS is licensed); sub-sector = TradingView's industry; day's return from TradingView (delayed); sectors = weight-averaged."})
    notes.append({"pt": "Centro = variação publicada do índice; quando indisponível, a média ponderada dos membros.",
                  "en": "Centre = the index's published move; when unavailable, the weight-averaged members."})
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
    return {"mode": "sector", "market": "us" if spec["region"] == "us" else "world", "region": spec["region"],
            "index": code, "index_name": spec["name"], "weighting": spec["weighting"], "classification": spec["gics"],
            "index_ret": idx.get("ret"), "index_last": idx.get("last"),
            "groups": out_groups, "total": total, "asof": asof, "asof_min": asof, "fetched_at": now_iso(),
            "stale_quotes": [m["ticker"] for g in out_groups for m in g["members"]] if stale else [],
            "quotes_cached_at": asof if stale else None,
            "portfolio_date": None, "stale": False, "gics_fallback": fallback,
            "source": "TradingView (membros, cotações com atraso, ações em free float) + Wikipédia (GICS)" if wiki
            else "TradingView (membros, cotações com atraso, valor de mercado, ações em free float, setor)",
            "notes": notes, "missing": missing, "errors": errors, "limited": False,
            "indexes": [{"code": c, "name": s["name"], "region": s["region"]} for c, s in INDEXES.items()]}
