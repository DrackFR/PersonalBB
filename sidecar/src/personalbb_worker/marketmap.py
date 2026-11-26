"""MMAP: intraday market map — a two-ring sunburst of the day's return by sector or by region.

Sector mode (default): the members of a B3 index (MEMB, members.members) grouped by B3's own sector
classification, which the portfolio of the day carries in its "Setor / Subsetor" field. Wedge size is the
member's weight in the index — B3's published participation, a free-float market-cap proxy, not the full
market cap. The day's return comes from brapi quotes (regularMarketChangePercent, delayed), fetched in
batches of 20 and cached a minute per batch. When a batch fails, its last good copy (whatever its age) is
served instead, each quote marked stale and listed in "stale_quotes", and the error is still reported;
only a batch never fetched is left without quotes. A group's return is the weight-averaged return of its
quoted members; members without a quote are kept (grey wedge) but left out of the averages.
brapi's regularMarketTime is its own refresh stamp for closed markets (a closed Nikkei carries the time
of the last brapi update), so it is reported as "updated", with the range over all quotes (asof_min..asof).

Region mode: the equity indices of WEI (worldmarkets.GROUPS: Brasil, Américas, Europa, Ásia-Pacífico),
equal-weighted — there is no free source for index market caps, and the payload says so.

B3 abbreviates and spells its sectors inconsistently in this feed ("Financ e Outros" and "Financeiro e
Outros", "Cons N Cíclico" and "Cons N  Básico", "Tec.Informação" and "Comput e Equips"), and some rows
carry a subsector in the sector field ("Telecomunicação", "Comput e Equips", "Diversos" — car rental and
education, a Consumo Cíclico subsector); SECTORS folds them into B3's official sector names and NARROW
keeps the narrower label as the subsector. Unknown labels pass through unchanged.
"""

import hashlib
import json
import re
import time
import unicodedata
import urllib.parse
from datetime import datetime, timezone

from . import config, members, store, worldmarkets
from .net import SourceError, get_json, now_iso

QUOTE_TTL = 60
BATCH = 20
EQUITY_GROUPS = ("br", "am", "eu", "as")  # WEI groups that are equity regions (not rates, FX, commodities)


def _fold(s: str | None) -> str:
    """Accent-free, lower-case, single-spaced, without dots: "Tec.Informação" -> "tec informacao"."""
    s = unicodedata.normalize("NFD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).lower().replace(".", " ")
    return " ".join(s.split())


# canonical id, pt, en  <-  folded labels seen in the B3 feed (2026-10-29) and the official names
_CANON = [
    ("oil", "Petróleo, Gás e Biocombustíveis", "Oil, Gas & Biofuels", ["petroleo, gas e biocombustiveis"]),
    ("mat", "Materiais Básicos", "Basic Materials", ["mats basicos", "materiais basicos"]),
    ("fin", "Financeiro", "Financials", ["financ e outros", "financeiro e outros", "financeiro"]),
    ("utl", "Utilidade Pública", "Utilities", ["utilidade publ", "utilidade publica"]),
    ("ind", "Bens Industriais", "Industrials", ["bens indls", "bens industriais"]),
    ("ncy", "Consumo não Cíclico", "Consumer Non-Cyclical",
     ["cons n ciclico", "cons n basico", "consumo nao ciclico", "consumo n ciclico"]),
    # "Diversos" (car rental, education: RENT3, COGN3, YDUQ3…) is a Consumo Cíclico subsector in B3's classification
    ("cyc", "Consumo Cíclico", "Consumer Cyclical", ["consumo ciclico", "cons ciclico", "diversos"]),
    ("hea", "Saúde", "Health Care", ["saude"]),
    ("tec", "Tecnologia da Informação", "Information Technology",
     ["tec informacao", "tecnologia da informacao", "comput e equips"]),
    ("com", "Comunicações", "Communications", ["telecomunicacao", "comunicacoes", "telecomunicacoes"]),
    ("oth", "Outros", "Other", ["outros"]),
    ("ncl", "Não classificados", "Unclassified", ["n classificados", "nao classificados"]),
]
SECTORS = {k: (cid, pt, en) for cid, pt, en, keys in _CANON for k in keys}
# Labels that are really a subsector of the canonical sector (the feed then leaves the subsector empty).
NARROW = {"telecomunicacao": "Telecomunicações", "telecomunicacoes": "Telecomunicações",
          "comput e equips": "Computadores e Equipamentos", "diversos": "Diversos"}


def sector(raw: str | None) -> tuple[str, str, str]:
    """(id, pt, en) of a B3 sector label; unknown labels keep their text, a missing one is "Sem setor"."""
    if not raw or not raw.strip():
        return "na", "Sem setor", "No sector"
    hit = SECTORS.get(_fold(raw))
    if hit:
        return hit
    label = " ".join(raw.split())
    return "x-" + re.sub(r"[^a-z0-9]+", "-", _fold(raw)).strip("-"), label, label


# ------------------------------------------------------------------ quotes

def _tok() -> dict:
    return {"token": config.BRAPI_TOKEN} if config.BRAPI_TOKEN else {}


def _batch(symbols: list[str]) -> tuple[dict[str, dict], SourceError | None]:
    """One brapi multi-ticker request (≤ BATCH symbols), cached QUOTE_TTL seconds even when brapi leaves a
    symbol out (unknown tickers would otherwise force a refetch on every refresh) -> (quotes, error).

    When brapi fails, the last good copy of the batch is returned whatever its age, each quote marked
    stale with the time it was fetched, together with the error; with no copy the error is raised."""
    key = "mmap:q:" + hashlib.sha1(",".join(sorted(symbols)).encode()).hexdigest()[:16]
    hit = json.loads(store.kv_get(key) or "null")
    if hit and time.time() - hit["epoch"] < QUOTE_TTL:
        return hit["q"], None
    joined = urllib.parse.quote(",".join(symbols), safe=",")
    try:
        d = get_json(f"https://brapi.dev/api/quote/{joined}?{urllib.parse.urlencode(_tok())}", "brapi")
    except SourceError as e:
        if not hit:
            raise
        cached_at = datetime.fromtimestamp(hit["epoch"], timezone.utc).isoformat(timespec="seconds")
        return {s: {**q, "stale": True, "cached_at": cached_at} for s, q in hit["q"].items()}, e
    out: dict[str, dict] = {}
    for r in d.get("results") or []:
        pct = r.get("regularMarketChangePercent")
        out[(r.get("symbol") or "").upper()] = {
            "ret": pct / 100 if isinstance(pct, (int, float)) else None, "last": r.get("regularMarketPrice"),
            "prev": r.get("regularMarketPreviousClose"), "time": r.get("regularMarketTime"),
            "currency": r.get("currency")}
    store.kv_set(key, json.dumps({"epoch": time.time(), "q": out}))
    return out, None


def quotes(symbols: list[str]) -> tuple[dict[str, dict], list[str]]:
    """({symbol: quote}, [batch errors]). A failed batch falls back to its last cached copy (quotes marked
    stale) or, with none, blanks its own symbols; when nothing at all could be quoted the first
    SourceError is raised so the panel shows the provider error instead of an all-grey chart."""
    out: dict[str, dict] = {}
    errors: list[SourceError] = []
    for i in range(0, len(symbols), BATCH):
        try:
            q, err = _batch(symbols[i:i + BATCH])
        except SourceError as e:
            errors.append(e)
            continue
        out.update(q)
        if err:
            errors.append(err)
    if errors and not out:
        raise errors[0]
    return out, [str(e) for e in errors]


def _stale_info(qs: dict[str, dict], symbols: list[str]) -> tuple[list[str], str | None]:
    """(symbols served from an old cached batch, the oldest such fetch time)."""
    stale = [s for s in symbols if (qs.get(s.upper()) or {}).get("stale")]
    since = [qs[s.upper()]["cached_at"] for s in stale if qs[s.upper()].get("cached_at")]
    return stale, min(since) if since else None


def _stale_note(stale: list[str]) -> dict:
    return {"pt": f"Falha na brapi: {len(stale)} cotações vêm do último lote em cache (desatualizadas) e entram nas médias.",
            "en": f"brapi failed: {len(stale)} quotes come from the last cached batch (stale) and are kept in the averages."}


_TIME_NOTE = {"pt": "Horário = última atualização da brapi, não do último negócio: com o pregão fechado, preço e retorno são os do último pregão.",
              "en": "Time = brapi's last update, not the last trade: when a market is closed, price and return are its last session's."}


# ------------------------------------------------------------------ aggregation

def aggregate(groups: list[dict]) -> tuple[list[dict], dict]:
    """Fill each group's weight (sum of member weights), quoted weight (the averages' basis), weight-averaged
    return over the quoted members and counts; sort groups and members by weight (largest first).
    Returns (groups, total)."""
    tw = twr = 0.0
    n = nq = 0
    for g in groups:
        ms = g["members"]
        ms.sort(key=lambda m: (-(m.get("weight") or 0), m["ticker"]))
        quoted = [m for m in ms if m.get("ret") is not None and (m.get("weight") or 0) > 0]
        w = sum(m["weight"] for m in quoted)
        g["weight"] = sum(m.get("weight") or 0 for m in ms)
        g["weight_quoted"] = w
        g["ret"] = sum(m["weight"] * m["ret"] for m in quoted) / w if w > 0 else None
        g["n"], g["n_quoted"] = len(ms), len(quoted)
        tw += w
        twr += sum(m["weight"] * m["ret"] for m in quoted)
        n += len(ms)
        nq += len(quoted)
    groups = [g for g in groups if g["members"]]
    groups.sort(key=lambda g: (-g["weight"], g["name"]))
    total = {"ret": twr / tw if tw > 0 else None, "n": n, "n_quoted": nq,
             "weight": sum(g["weight"] for g in groups), "weight_quoted": tw}
    return groups, total


def _asof(qs: dict[str, dict]) -> tuple[str | None, str | None]:
    """(oldest, newest) brapi update stamp over the quotes — a range, since one stamp hides older quotes."""
    times = [q["time"] for q in qs.values() if q.get("time")]
    return (min(times), max(times)) if times else (None, None)


def by_sector(index: str = "IBOV", force: bool = False) -> dict:
    memb = members.members(index, force=force)
    rows = memb["rows"]
    qs, errors = quotes([r["ticker"] for r in rows])
    groups: dict[str, dict] = {}
    for r in rows:
        sid, pt, en = sector(r.get("sector"))
        g = groups.setdefault(sid, {"id": sid, "name": pt, "name_en": en, "members": []})
        q = qs.get(r["ticker"]) or {}
        g["members"].append({
            "ticker": r["ticker"], "name": r.get("name") or r["ticker"], "weight": r.get("weight"),
            "ret": q.get("ret"), "last": q.get("last"), "time": q.get("time"), "stale": bool(q.get("stale")),
            # zoom ring: B3's subsector, else the narrower label some rows carry instead of the sector
            "sub": " ".join((r.get("subsector") or "").split()) or NARROW.get(_fold(r.get("sector"))) or pt,
            "sector_raw": r.get("sector")})
    out_groups, total = aggregate(list(groups.values()))
    missing = [m["ticker"] for g in out_groups for m in g["members"] if m["ret"] is None]
    stale, stale_since = _stale_info(qs, [r["ticker"] for r in rows])
    asof_min, asof = _asof(qs)
    idx = memb["index"]
    notes = [
        {"pt": "Tamanho = peso do ativo na carteira do dia da B3 (participação %, proxy de valor de mercado free float).",
         "en": "Size = the stock's weight in B3's portfolio of the day (participation %, a free-float market-cap proxy)."},
        {"pt": "Retorno do dia pela cotação brapi (atraso de ~15 min); setores = média ponderada pelo peso.",
         "en": "Day's return from brapi quotes (~15 min delay); sectors = weight-averaged."},
        _TIME_NOTE,
    ]
    if missing:
        notes.append({"pt": f"Sem cotação ({len(missing)}): {', '.join(missing[:12])}{'…' if len(missing) > 12 else ''} — fora das médias.",
                      "en": f"No quote ({len(missing)}): {', '.join(missing[:12])}{'…' if len(missing) > 12 else ''} — left out of the averages."})
    if stale:
        notes.append(_stale_note(stale))
    if not config.BRAPI_TOKEN:
        notes.append({"pt": "Sem token brapi: só os tickers de teste têm cotação. Configure em SOURCES.",
                      "en": "No brapi token: only the test tickers are quoted. Set it in SOURCES."})
    return {"mode": "sector", "index": idx, "index_name": memb.get("name") or idx,
            "groups": out_groups, "total": total, "asof": asof, "asof_min": asof_min, "fetched_at": now_iso(),
            "stale_quotes": stale, "quotes_cached_at": stale_since,
            "portfolio_date": memb.get("date"), "members_ingested_at": memb.get("ingested_at"), "stale": bool(memb.get("stale")),
            "source": "B3 carteira do dia (pesos, setores) + brapi (cotações)", "notes": notes, "missing": missing,
            "errors": errors, "limited": not config.BRAPI_TOKEN,
            "indexes": [{"code": c, "name": n} for c, n in members.INDEXES.items()]}


def by_region(weighting: str = "equal") -> dict:
    """`weighting` "cap": each index by the market value of its members (wsboards, US$); "equal": one share each."""
    items = [(gid, pt, en, sym, lpt, len_, cur) for gid, pt, en, its in worldmarkets.GROUPS if gid in EQUITY_GROUPS
             for sym, lpt, len_, cur in its]
    if not config.BRAPI_TOKEN:
        items = [it for it in items if it[3] in worldmarkets.FREE]
    qs, errors = quotes([it[3] for it in items])
    w = 1 / len(items) if items else 0
    caps: dict[str, float] = {}
    if weighting == "cap":
        from . import wsboards
        caps = {sym: c for sym, c in wsboards.weights().items() if sym in {it[3] for it in items}}
        if not caps:
            errors = [*errors, "valor de mercado dos índices indisponível: pesos iguais / index market values unavailable: equal weights"]
    cap_total = sum(caps.values())
    groups: dict[str, dict] = {}
    for gid, pt, en, sym, lpt, len_, cur in items:
        g = groups.setdefault(gid, {"id": gid, "name": pt, "name_en": en, "members": []})
        q = qs.get(sym.upper()) or {}
        g["members"].append({"ticker": sym, "name": lpt, "name_en": len_, "weight": (caps.get(sym, 0.0) / cap_total if cap_total else w), "ret": q.get("ret"),
                             "last": q.get("last"), "time": q.get("time"), "stale": bool(q.get("stale")), "currency": cur, "sub": None,
                             "mcap_usd": caps.get(sym)})
    out_groups, total = aggregate(list(groups.values()))
    missing = [m["ticker"] for g in out_groups for m in g["members"] if m["ret"] is None]
    stale, stale_since = _stale_info(qs, [it[3] for it in items])
    asof_min, asof = _asof(qs)
    no_cap = [it[3] for it in items if it[3] not in caps] if cap_total else []
    notes = [
        *([{"pt": "Modelo: peso = soma do valor de mercado (US$) das empresas membros de cada índice (TradingView), sem ajuste de free float; empresa em dois índices conta nos dois."
                  + (f" Fora do mapa por falta da lista de membros: {', '.join(no_cap)}." if no_cap else ""),
            "en": "Model: weight = sum of the market value (US$) of each index's member companies (TradingView), not float-adjusted; a company in two indices counts in both."
                  + (f" Left out for lack of a member list: {', '.join(no_cap)}." if no_cap else "")}] if cap_total else
          [{"pt": "Pesos iguais por índice: o valor de mercado dos índices é uma opção (Configurações → pesos).",
            "en": "Equal weight per index: the indices' market value is an option (Settings → weights)."}]),
        {"pt": "Índices de ações do WEI; retorno do dia pela brapi (com atraso). Regiões = média " + ("ponderada." if cap_total else "simples."),
         "en": "WEI equity indices; day's return from brapi (delayed). Regions = " + ("weighted" if cap_total else "simple") + " average."},
        _TIME_NOTE,
    ]
    if missing:
        notes.append({"pt": f"Sem cotação: {', '.join(missing)} — fora das médias.",
                      "en": f"No quote: {', '.join(missing)} — left out of the averages."})
    if stale:
        notes.append(_stale_note(stale))
    if not config.BRAPI_TOKEN:
        notes.append({"pt": "Sem token brapi: só o Ibovespa. Configure em SOURCES.",
                      "en": "No brapi token: Ibovespa only. Set it in SOURCES."})
    return {"mode": "region", "region_weights": "cap" if cap_total else "equal", "index": None, "index_name": "Global", "groups": out_groups, "total": total,
            "asof": asof, "asof_min": asof_min, "fetched_at": now_iso(), "portfolio_date": None, "stale": False,
            "stale_quotes": stale, "quotes_cached_at": stale_since,
            "source": "brapi (índices de ações do WEI, com atraso)", "notes": notes, "missing": missing,
            "errors": errors, "limited": not config.BRAPI_TOKEN,
            "indexes": [{"code": c, "name": n} for c, n in members.INDEXES.items()]}


# ------------------------------------------------------------------ routes

def h_mmap(q):
    mode = (q.get("mode") or "sector").lower()
    from . import marketmap_us  # US indices (IMAP): TradingView + Wikipedia GICS
    us = marketmap_us.canonical(q.get("index"))
    if us and mode in ("sector", "setor"):
        return marketmap_us.by_index(us, force=q.get("refresh") == "1")
    if mode in ("sector", "setor"):
        return by_sector(q.get("index") or "IBOV", force=q.get("refresh") == "1")
    if mode in ("region", "regiao", "região"):
        return by_region("cap" if (q.get("weights") or "").lower() == "cap" else "equal")
    raise ValueError("mode deve ser sector ou region")


ROUTES_GET = [(r"^/api/mmap$", h_mmap)]
