"""DEFI — DeFi monitor (keyless): DefiLlama TVL / protocols / stablecoins / DEX volume / fees / yields and the
alternative.me crypto Fear & Greed index.

Routes (GET, all JSON):
  /api/defi/overview            total TVL (history, 1d/7d/30d/1y), top chains, stablecoin supply, DEX & fees totals, F&G
  /api/defi/tvl                 total DeFi TVL history
  /api/defi/chains              chain table (current TVL for all, history-based changes for the largest n)
  /api/defi/chain/<name>        one chain: TVL history, top protocols on it, stablecoins on it
  /api/defi/protocols           protocol ranking (category / chain filters) + TVL by category
  /api/defi/protocol/<slug>     one protocol (child or parent slug): TVL history, by chain, hacks, hallmarks
  /api/defi/stablecoins         coins, supply by peg type and by chain, total supply history, BRL-pegged coins
  /api/defi/stablecoin/<id>     one stablecoin's supply history
  /api/defi/dexs                DEX volume by protocol (optionally one chain)
  /api/defi/fees                fees or revenue by protocol (optionally one chain)
  /api/defi/yields              yield pools (stablecoin-only, chain, TVL floor, IL filters)
  /api/defi/fng                 Fear & Greed: current, D-1/W-1/M-1, history (default 1 year)
  /api/defi/detail/<term>       resolves a command-line term (chain, protocol, parent protocol, stablecoin) → its detail

Sections fail independently: a provider error fills `errors[section]` and the rest still renders. Cached results are
served stale (with stale=True) when DefiLlama is down, as everywhere else (kvcache).
"""

import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import kvcache
from .net import SourceError
from .sources import altme
from .sources import defillama as dl

TTL_TVL = 3600
TTL_CHAINS = 1800
TTL_CHAIN_HIST = 3600
TTL_PROTOCOLS = 1800
TTL_PROTOCOL = 3600
TTL_STABLES = 1800
TTL_STABLE_CHART = 3 * 3600
TTL_OVERVIEW = 1800
TTL_POOLS = 3600
TTL_FNG = 3600

SRC_DL = "DefiLlama (api.llama.fi, stablecoins.llama.fi, yields.llama.fi)"
SRC_FNG = altme.ATTRIBUTION
CAVEATS = [
    "TVL (DefiLlama): valor dos ativos depositados nos contratos, a preço de mercado — sobe e cai com o preço dos tokens, "
    "não só com fluxo. Exclui staking do próprio token, pool2, empréstimos tomados, vesting e tesouraria.",
    "O TVL total e o de cada rede excluem staking líquido e TVL contado em dobro; o TVL de cada protocolo não — "
    "a soma dos protocolos passa do total (um LST depositado num protocolo de empréstimo conta nos dois).",
    "CEX e redes (categoria Chain) ficam fora do ranking de DeFi por padrão.",
]


class Meta:
    """Collects provenance across the cached pieces one response is made of."""

    def __init__(self):
        self.ingested: list[str] = []
        self.stale = False
        self.errors: dict[str, str] = {}

    def get(self, key: str, ttl: float, fetch):
        data, ing, stale = kvcache.cached(key, ttl, fetch)
        if ing:
            self.ingested.append(ing)
        self.stale = self.stale or bool(stale)
        return data

    def guard(self, section: str, fn, default=None):
        try:
            return fn()
        except SourceError as e:
            self.errors[section] = str(e)
            return default

    def out(self, d: dict, sources: list[str] | None = None) -> dict:
        d.update({"source": "DefiLlama" if not sources else " · ".join(sources), "sources": sources or [SRC_DL],
                  "ingested_at": min(self.ingested) if self.ingested else None, "stale": self.stale, "errors": self.errors})
        return d


def _int(q, k, default, lo, hi):
    try:
        v = int(float(q.get(k) or default))
    except (TypeError, ValueError):
        raise ValueError(f"{k} deve ser um número / {k} must be a number") from None
    return max(lo, min(hi, v))


def _float(q, k, default):
    try:
        return float(q.get(k)) if q.get(k) not in (None, "") else default
    except (TypeError, ValueError):
        raise ValueError(f"{k} deve ser um número / {k} must be a number") from None


def _flag(q, k) -> bool:
    return str(q.get(k) or "").lower() in ("1", "true", "sim", "yes", "on")


# ------------------------------------------------------------------ cached pieces

def total_history(m: Meta) -> list[list]:
    return m.get("defi:tvl:total", TTL_TVL, lambda: dl.parse_history(dl.fetch_total_history()))


def chain_history(m: Meta, chain: str) -> list[list]:
    return m.get(f"defi:tvl:chain:{chain}", TTL_CHAIN_HIST, lambda: dl.parse_history(dl.fetch_chain_history(chain)))


def chain_list(m: Meta) -> list[dict]:
    return m.get("defi:chains", TTL_CHAINS, lambda: dl.parse_chains(dl.fetch_chains()))


def protocol_list(m: Meta) -> list[dict]:
    return m.get("defi:protocols", TTL_PROTOCOLS, lambda: dl.parse_protocols(dl.fetch_protocols()))


def stable_list(m: Meta) -> list[dict]:
    return m.get("defi:stables", TTL_STABLES, lambda: dl.parse_stablecoins(dl.fetch_stablecoins()))


def stable_chart(m: Meta) -> list[list]:
    return m.get("defi:stables:chart", TTL_STABLE_CHART, lambda: dl.parse_stable_chart(dl.fetch_stablecoin_chart()))


def stable_chains(m: Meta) -> list[list]:
    def fetch():
        raw = dl._get(f"{dl.STABLES}/stablecoinchains")
        rows = [[c.get("name"), sum(v for v in (c.get("totalCirculatingUSD") or {}).values() if isinstance(v, (int, float)))]
                for c in raw or [] if c.get("name")]
        return sorted((r for r in rows if r[1] > 0), key=lambda r: -r[1])
    return m.get("defi:stables:chains", TTL_STABLES, fetch)


def overview_data(m: Meta, kind: str, chain: str | None = None, data_type: str | None = None) -> dict:
    key = f"defi:ov:{kind}:{data_type or '-'}:{chain or 'all'}"
    return m.get(key, TTL_OVERVIEW, lambda: dl.parse_overview(dl.fetch_overview(kind, chain, data_type)))


def pool_list(m: Meta) -> list[dict]:
    return m.get("defi:pools", TTL_POOLS, lambda: dl.parse_pools(dl.fetch_pools()))


def fng_data(m: Meta) -> dict:
    return m.get("defi:fng", TTL_FNG, lambda: altme.parse(altme.fetch(0)))


# ------------------------------------------------------------------ computed pieces

def _tail(hist: list[list], days: int | None) -> list[list]:
    if not days or not hist:
        return hist
    cut = (date.fromisoformat(hist[-1][0]) - timedelta(days=days)).isoformat()
    return [h for h in hist if h[0] >= cut]


def chains_with_changes(m: Meta, n_hist: int, limit: int | None = None) -> list[dict]:
    """Chain rows (largest first); the n_hist largest get 1d/7d/30d/1y changes and a 90-day sparkline from their
    own history (fetched in parallel, each cached)."""
    rows = [dict(r) for r in chain_list(m)]
    if limit:
        rows = rows[:limit]
    top = rows[:n_hist]

    def one(r):
        try:
            h = chain_history(m, r["name"])
        except SourceError as e:
            return r, None, str(e)
        return r, h, None

    with ThreadPoolExecutor(max_workers=6) as pool:
        for r, h, err in pool.map(one, top):
            if h:
                c = dl.changes(h)
                r.update({k: c[k] for k in ("chg_1d", "chg_7d", "chg_30d", "chg_1y")})
                r["spark"] = [x[1] for x in _tail(h, 90)][::3]
            elif err:
                m.errors[f"chain:{r['name']}"] = err
    return rows


def fng_summary(f: dict, days: int | None) -> dict:
    hist = f.get("history") or []
    if not hist:
        return {"current": None, "history": []}

    def at(n):
        target = (date.fromisoformat(hist[-1][0]) - timedelta(days=n)).isoformat()
        prev = [h for h in hist if h[0] <= target]
        return prev[-1][1] if prev else None

    d, v = hist[-1]
    pt, en = altme.band(v)
    win = _tail(hist, 365)
    vals = [x[1] for x in win]
    return {"current": {"date": d, "value": v, "label": pt, "label_en": en, "next_update_s": f.get("next_update_s")},
            "d1": at(1), "w1": at(7), "m1": at(30), "y1": at(365),
            "stats_1y": {"min": min(vals), "max": max(vals), "mean": sum(vals) / len(vals)} if vals else None,
            "bands": [[hi, pt_, en_] for hi, pt_, en_ in altme.BANDS], "history": _tail(hist, days)}


# ------------------------------------------------------------------ handlers

def h_overview(q):
    """DEFI overview: total TVL (history and changes), top chains, stablecoins, DEX volume, fees and Fear & Greed.

    q: chains= rows of the chain table (5–40, default 15); days= TVL history window in days (0 = all, default 0)"""
    n = _int(q, "chains", 15, 5, 40)
    days = _int(q, "days", 0, 0, 20000)
    m = Meta()

    def tvl():
        h = total_history(m)
        return {**dl.changes(h), "history": _tail(h, days or None)}

    def stables():
        rows = stable_list(m)
        tot = sum(r["supply_usd"] or 0 for r in rows)
        hist = stable_chart(m)
        c = dl.changes([[d, t] for d, t, _ in hist])
        return {"total_usd": tot, "chg_1d": c["chg_1d"], "chg_7d": c["chg_7d"], "chg_30d": c["chg_30d"], "chg_1y": c["chg_1y"],
                "pegs": dl.peg_summary(rows)[:6], "top": [{k: r[k] for k in ("symbol", "supply_usd", "chg_7d", "peg_dev_pct")} for r in rows[:6]],
                "spark": [x[1] for x in _tail(hist, 365)][::7]}

    def totals(kind, dt=None):
        o = overview_data(m, kind, None, dt)
        return {k: o[k] for k in ("total24h", "total7d", "total30d", "chg_1d", "chg_7d", "chg_1m", "chg_7dover7d")}

    jobs = {"tvl": tvl, "chains": lambda: chains_with_changes(m, n, n), "stablecoins": stables,
            "dexs": lambda: totals("dexs"), "fees": lambda: totals("fees"), "revenue": lambda: totals("fees", "dailyRevenue"),
            "fng": lambda: fng_summary(fng_data(m), 365)}
    out = {}
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futs = {k: pool.submit(m.guard, k, fn) for k, fn in jobs.items()}
        for k, f in futs.items():
            out[k] = f.result()
    out["caveats"] = CAVEATS
    return m.out(out, [SRC_DL, SRC_FNG])


def h_tvl(q):
    """Total DeFi TVL history (excludes liquid staking and double counting) with 1d/7d/30d/1y changes.

    q: days= window in days (0 = all)"""
    m = Meta()
    h = total_history(m)
    return m.out({**dl.changes(h), "history": _tail(h, _int(q, "days", 0, 0, 20000) or None), "caveats": CAVEATS})


def h_chains(q):
    """Chains by TVL: current TVL and share for all; 1d/7d/30d/1y changes and 90-day sparkline for the largest n.

    q: n= chains with history (5–60, default 30); limit= rows (default 150)"""
    m = Meta()
    rows = chains_with_changes(m, _int(q, "n", 30, 5, 60), _int(q, "limit", 150, 10, 500))
    return m.out({"rows": rows, "count": len(chain_list(m)), "total": sum(r["tvl"] for r in chain_list(m)), "caveats": CAVEATS})


def _find_chain(m: Meta, name: str) -> dict | None:
    k = dl.norm(name)
    alias = next((new for old, new in dl.CHAIN_ALIASES.items() if dl.norm(old) == k), None)
    if alias:
        k = dl.norm(alias)
    return next((c for c in chain_list(m) if dl.norm(c["name"]) == k), None)


def chain_detail(m: Meta, name: str) -> dict:
    c = _find_chain(m, name)
    if not c:
        raise LookupError(f"{name}: rede não encontrada no DefiLlama / {name}: chain not found on DefiLlama")
    h = chain_history(m, c["name"])
    head = dl.changes(h)
    prots = []
    for p in m.guard("protocols", lambda: protocol_list(m), []) or []:
        v = (p.get("chain_tvls") or {}).get(c["name"])
        if v and p["category"] not in dl.NON_DEFI:
            prots.append({"slug": p["slug"], "name": p["name"], "category": p["category"], "chain_tvl": v, "tvl": p["tvl"],
                          "chg_1d": p["chg_1d"], "chg_7d": p["chg_7d"], "share_of_protocol": v / p["tvl"] * 100 if p["tvl"] else None})
    prots.sort(key=lambda r: -r["chain_tvl"])
    for r in prots:
        r["share_of_chain"] = r["chain_tvl"] / head["tvl"] * 100 if head["tvl"] else None
    st = m.guard("stablecoins", lambda: stable_chains(m), []) or []
    st_here = next((v for n, v in st if dl.norm(n) == dl.norm(c["name"])), None)
    return {"kind": "chain", "name": c["name"], "token": c.get("token"), "share": c.get("share"), **head,
            "history": h, "protocols": prots[:60], "n_protocols": len(prots), "stablecoins_usd": st_here}


def h_chain(q, name):
    """One chain: TVL history and changes, top protocols on it (TVL on that chain), stablecoin supply on it."""
    m = Meta()
    return m.out({**chain_detail(m, urllib.parse.unquote(name)), "caveats": CAVEATS})


def h_protocols(q):
    """Protocol ranking by TVL, with TVL by category. CEX and Chain categories excluded unless cex=1.

    q: category= exact category (e.g. Lending); chain= rank by TVL on that chain; n= rows (10–1000, default 200);
    cex=1 includes CEX/Chain; min_tvl= US$ floor"""
    m = Meta()
    rows = protocol_list(m)
    cat = (q.get("category") or "").strip()
    chain = (q.get("chain") or "").strip()
    n = _int(q, "n", 200, 10, 1000)
    floor = _float(q, "min_tvl", 0.0)
    cex = _flag(q, "cex")
    base = [r for r in rows if (cex or r["category"] not in dl.NON_DEFI) and not r["deprecated"]]
    cats: dict[str, dict] = {}
    for r in base:
        g = cats.setdefault(r["category"], {"category": r["category"], "tvl": 0.0, "n": 0})
        g["tvl"] += r["tvl"]
        g["n"] += 1 if r["tvl"] > 0 else 0
    sel = base
    if cat:
        sel = [r for r in sel if dl.norm(r["category"]) == dl.norm(cat)]
    if chain:
        cn = (_find_chain(m, chain) or {}).get("name") or chain
        sel = [dict(r, chain_tvl=(r.get("chain_tvls") or {}).get(cn)) for r in sel]
        sel = [r for r in sel if r["chain_tvl"]]
        sel.sort(key=lambda r: -r["chain_tvl"])
    sel = [r for r in sel if (r.get("chain_tvl") if chain else r["tvl"]) and (r.get("chain_tvl") if chain else r["tvl"]) >= floor]
    out_rows = [{k: v for k, v in r.items() if k != "chain_tvls"} | {"n_chains": len(r["chains"])} for r in sel[:n]]
    return m.out({"rows": out_rows, "count": len(sel), "category": cat or None, "chain": chain or None,
                  "categories": sorted((c for c in cats.values() if c["tvl"] > 0), key=lambda c: -c["tvl"]),
                  "caveats": CAVEATS})


def protocol_detail(m: Meta, slug: str) -> dict:
    slug = slug.strip().lower()

    def fetch():
        try:
            raw = dl.fetch_protocol(slug)
        except SourceError as e:
            if e.status in (400, 404):
                raise LookupError(f"{slug}: protocolo não encontrado no DefiLlama / {slug}: protocol not found on DefiLlama") from None
            raise
        if not isinstance(raw, dict) or not raw.get("name"):
            raise LookupError(f"{slug}: protocolo não encontrado no DefiLlama / {slug}: protocol not found on DefiLlama")
        d = dl.parse_protocol(raw)
        d["slug"] = d["slug"] or slug
        return d

    d = m.get(f"defi:protocol:{slug}", TTL_PROTOCOL, fetch)
    total = None
    try:
        th = total_history(m)
        total = th[-1][1] if th else None
    except SourceError:
        pass
    d["share_of_defi"] = d["tvl"] / total * 100 if total and d.get("tvl") else None
    return d


def h_protocol(q, slug):
    """One protocol by DefiLlama slug (aave-v3) or parent slug (aave): TVL history, changes, TVL by chain, extra
    buckets (staking, borrowed…), hacks and hallmarks.

    q: days= history window in days (0 = all)"""
    m = Meta()
    d = protocol_detail(m, urllib.parse.unquote(slug))
    d = dict(d, history=_tail(d["history"], _int(q, "days", 0, 0, 20000) or None))
    return m.out({**d, "caveats": CAVEATS})


def h_stablecoins(q):
    """Stablecoins: coins by supply (US$), supply by peg type and by chain, total supply history, BRL-pegged coins.

    q: n= coin rows (10–500, default 100); peg= USD|EUR|REAL|… only that peg; days= history window (0 = all)"""
    m = Meta()
    rows = stable_list(m)
    n = _int(q, "n", 100, 10, 500)
    peg = (q.get("peg") or "").upper().replace("PEGGED", "")
    sel = [r for r in rows if not peg or r["peg"].upper() == peg]
    hist = m.guard("history", lambda: stable_chart(m), []) or []
    c = dl.changes([[d, t] for d, t, _ in hist]) if hist else {}
    total = sum(r["supply_usd"] or 0 for r in rows)
    out = {"rows": sel[:n], "count": len(sel), "total_usd": total,
           "chg_1d": c.get("chg_1d"), "chg_7d": c.get("chg_7d"), "chg_30d": c.get("chg_30d"), "chg_1y": c.get("chg_1y"),
           "pegs": dl.peg_summary(rows), "brl": [r for r in rows if r["brl"]],
           "chains": (m.guard("chains", lambda: stable_chains(m), []) or [])[:25],
           "history": _tail(hist, _int(q, "days", 0, 0, 20000) or None),
           "notes": ["Oferta em US$: moedas atreladas a outras moedas (EUR, BRL…) convertidas pelo preço do token. "
                     "Desvio de paridade só para moedas em US$ (preço − 1).",
                     "BRL: moedas com pegType peggedREAL no DefiLlama (BRLA, BRL1, WBRL…); a BRZ não aparece na lista atual."]}
    return m.out(out)


def h_stablecoin(q, sid):
    """One stablecoin (DefiLlama id, or symbol): supply history in US$ and its row (price, peg, chains)."""
    m = Meta()
    rows = stable_list(m)
    key = urllib.parse.unquote(sid)
    row = next((r for r in rows if r["id"] == key), None) or next((r for r in rows if dl.norm(r["symbol"]) == dl.norm(key)), None)
    if not row:
        raise LookupError(f"{key}: stablecoin não encontrada no DefiLlama / {key}: stablecoin not found on DefiLlama")
    return m.out(stable_detail(m, row))


def stable_detail(m: Meta, row: dict) -> dict:
    hist = m.get(f"defi:stables:chart:{row['id']}", TTL_STABLE_CHART,
                 lambda: dl.parse_stable_chart(dl.fetch_stablecoin_chart(row["id"])))
    head = dl.changes([[d, t] for d, t, _ in hist])
    return {"kind": "stablecoin", **row, "history": [[d, t] for d, t, _ in hist],
            "hist_chg_30d": head["chg_30d"], "hist_chg_1y": head["chg_1y"]}


def _overview_handler(kind: str, q) -> dict:
    m = Meta()
    chain = (q.get("chain") or "").strip() or None
    if chain:
        chain = (_find_chain(m, chain) or {}).get("name") or chain
    dt = None
    if kind == "fees":
        typ = (q.get("type") or "fees").lower()
        if typ not in ("fees", "revenue"):
            raise ValueError("type deve ser fees ou revenue / type must be fees or revenue")
        dt = "dailyRevenue" if typ == "revenue" else None
    try:
        o = overview_data(m, kind, chain, dt)
    except SourceError as e:
        if chain and e.status in (400, 404, 500):
            raise LookupError(f"{chain}: DefiLlama não tem {('volume de DEX' if kind == 'dexs' else 'taxas')} para esta rede / {chain}: DefiLlama has no {('DEX volume' if kind == 'dexs' else 'fees')} for this chain") from None
        raise
    n = _int(q, "n", 150, 10, 1000)
    rows = o["rows"]
    tot = o["total24h"] or None
    rows = [dict(r, share=(r["v24h"] or 0) / tot * 100 if tot else None, n_chains=len(r["chains"])) for r in rows[:n]]
    return m.out({**{k: v for k, v in o.items() if k != "rows"}, "rows": rows, "count": len(o["rows"]), "chain": chain,
                  "type": "revenue" if dt else ("fees" if kind == "fees" else "volume")})


def h_dexs(q):
    """DEX spot volume by protocol: 24h, 7d, 30d, 1y and changes; totals.

    q: chain= one chain; n= rows (default 150)"""
    return _overview_handler("dexs", q)


def h_fees(q):
    """Fees (paid by users) or revenue (kept by the protocol/holders) by protocol: 24h, 7d, 30d, 1y and changes.

    q: type= fees|revenue (default fees); chain= one chain; n= rows (default 150)"""
    return _overview_handler("fees", q)


SORTS = {"apy": lambda r: -(r["apy"] or 0), "tvl": lambda r: -r["tvl"], "chg_7d": lambda r: -(r["chg_7d"] or -1e9),
         "mean_30d": lambda r: -(r["mean_30d"] or 0)}


def h_yields(q):
    """Yield pools (DefiLlama yields): APY = base (fees/interest) + reward (token incentives), in % a.a.

    q: stable=1 stablecoin pools only; chain= one chain; project= one project slug; min_tvl= US$ (default 1000000);
    no_il=1 without impermanent-loss risk; single=1 single-asset exposure; outliers=1 keep APY outliers;
    sort= apy|tvl|chg_7d|mean_30d (default apy); n= rows (10–1000, default 200)"""
    m = Meta()
    pools = pool_list(m)
    floor = max(dl.POOL_TVL_FLOOR, _float(q, "min_tvl", 1e6))
    chain = dl.norm(q.get("chain") or "")
    proj = (q.get("project") or "").strip().lower()
    sort = (q.get("sort") or "apy").lower()
    if sort not in SORTS:
        raise ValueError("sort deve ser apy, tvl, chg_7d ou mean_30d / sort must be apy, tvl, chg_7d or mean_30d")
    sel = [r for r in pools if r["tvl"] >= floor and r["apy"] is not None
           and (not _flag(q, "stable") or r["stable"]) and (not chain or dl.norm(r["chain"]) == chain)
           and (not proj or (r["project"] or "").lower() == proj) and (not _flag(q, "no_il") or not r["il_risk"])
           and (not _flag(q, "single") or r["exposure"] == "single") and (_flag(q, "outliers") or not r["outlier"])]
    sel.sort(key=SORTS[sort])
    chains: dict[str, float] = {}
    for r in pools:
        chains[r["chain"]] = chains.get(r["chain"], 0.0) + r["tvl"]
    n = _int(q, "n", 200, 10, 1000)
    apys = sorted(r["apy"] for r in sel)
    med = apys[len(apys) // 2] if apys else None
    return m.out({"rows": sel[:n], "count": len(sel), "median_apy": med, "tvl": sum(r["tvl"] for r in sel),
                  "chains": [c for c, _ in sorted(chains.items(), key=lambda x: -x[1])][:40],
                  "notes": ["APY anualizado do último dia (base + recompensa em tokens); recompensas mudam e o token pode cair. "
                            "Pools marcados como outlier pelo DefiLlama ficam fora salvo outliers=1.",
                            "Risco de perda impermanente (IL) e exposição (single/multi) segundo o DefiLlama; previsão "
                            "(Stable/Up, Down) é o modelo do próprio DefiLlama, não recomendação."]})


def h_fng(q):
    """Crypto Fear & Greed index (alternative.me): current value and band, D-1 / W-1 / M-1 / Y-1, 1-year range,
    history (default 365 days).

    q: days= history window (0 = all since 2018)"""
    m = Meta()
    s = fng_summary(fng_data(m), _int(q, "days", 365, 0, 20000) or None)
    return m.out({**s, "attribution": altme.ATTRIBUTION}, [SRC_FNG])


def h_detail(q, term):
    """Resolves a DEFI command-line term to a chain, a protocol (slug, name, parent or token symbol) or a stablecoin
    (symbol) and returns its detail (kind = chain | protocol | stablecoin)."""
    m = Meta()
    raw = urllib.parse.unquote(term).strip()
    k = dl.norm(raw)
    if not k:
        raise ValueError("termo vazio / empty term")
    if _find_chain(m, raw):
        return m.out({**chain_detail(m, raw), "caveats": CAVEATS})
    prots = m.guard("protocols", lambda: protocol_list(m), []) or []
    hit = next((p for p in prots if p["slug"] == raw.lower() or dl.norm(p["slug"]) == k or dl.norm(p["name"]) == k), None)
    slug = hit["slug"] if hit else None
    if not slug:
        parent = next((p["parent"] for p in prots if p.get("parent") and dl.norm(p["parent"]) == k), None)
        slug = parent
    if not slug:
        stables = m.guard("stablecoins", lambda: stable_list(m), []) or []
        st = next((r for r in stables if dl.norm(r["symbol"]) == k), None)
        if st:
            return m.out(stable_detail(m, st))
        by_sym = [p for p in prots if p.get("symbol") and dl.norm(p["symbol"]) == k]
        if by_sym:
            best = max(by_sym, key=lambda p: p["tvl"])
            slug = best.get("parent") or best["slug"]
    if not slug:
        pref = [p for p in prots if dl.norm(p["name"]).startswith(k) and p["tvl"] > 0]
        if pref:
            best = max(pref, key=lambda p: p["tvl"])
            slug = best.get("parent") or best["slug"]
    if not slug:
        try:
            d = protocol_detail(m, raw.lower().replace(" ", "-"))
            return m.out({**d, "caveats": CAVEATS})
        except LookupError:
            raise LookupError(f"{raw}: não é rede, protocolo nem stablecoin conhecida do DefiLlama / {raw}: not a known chain, protocol or stablecoin on DefiLlama") from None
    d = protocol_detail(m, slug)
    return m.out({**d, "caveats": CAVEATS})


ROUTES_GET = [
    (r"^/api/defi/overview$", h_overview),
    (r"^/api/defi/tvl$", h_tvl),
    (r"^/api/defi/chains$", h_chains),
    (r"^/api/defi/chain/([^/]+)$", h_chain),
    (r"^/api/defi/protocols$", h_protocols),
    (r"^/api/defi/protocol/([A-Za-z0-9._%\-]+)$", h_protocol),
    (r"^/api/defi/stablecoins$", h_stablecoins),
    (r"^/api/defi/stablecoin/([A-Za-z0-9._%\-]+)$", h_stablecoin),
    (r"^/api/defi/dexs$", h_dexs),
    (r"^/api/defi/fees$", h_fees),
    (r"^/api/defi/yields$", h_yields),
    (r"^/api/defi/fng$", h_fng),
    (r"^/api/defi/detail/([^/]+)$", h_detail),
]
