"""DSET: the datasets themselves — where each comes from, its dimensions and measures, and the loader that builds its cube.

A loader gets (tab, args) and returns cubes: {dims, measures, freq, rows: [[keys], {base measure: {period: value}}], meta}. Base
figures stay in the publisher's unit; other units are measures with a stated factor ("rule"). Nothing is interpolated."""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import cotscreen, dsetgeo, flow, flowpages, gasflows, krns, macroseries, store
from .kvcache import cached
from .net import SourceError, get_json
from .sources import anp, bis, cftc, comexdest, comtrade, cvm, eexeua, eia_bulk, energycharts, entsog, estatgas, gscpi, imfweo, jodi, ons, usda_psd, wbpink

CATEGORIES = {"COMMODITIES": ["Commodities", "Commodities"], "SHIPPING": ["Transporte marítimo", "Shipping"], "MACRO": ["Macro", "Macro"], "ESG": ["ESG", "ESG"],
              "SUPPLY": ["Cadeia de suprimentos", "Supply Chain"], "CONSUMER": ["Consumo", "Consumer"], "FUNDAMENTALS": ["Fundamentos", "Fundamentals"],
              "MARKETS": ["Mercados", "Markets"]}
T_PER_MMCF = 20.83   # 48.0 Bcf per million tonnes of LNG (Energy Institute conversion table)
BCM_PER_MMCF = 2.83168e-5
M3_PER_KB = 158.987e-3  # thousand m3 per thousand barrels


def _meta(source: str, url: str, ingested, stale=False, **kw) -> dict:
    return {"source": source, "url": url, "ingested": ingested, "stale": stale, **kw}


def _m(pt: str, en: str, unit, **kw) -> dict:
    return {"label": [pt, en], "unit": unit if isinstance(unit, list) else [unit, unit], **kw}


def _ym(p: str) -> str:
    return f"{p[:4]}-{p[4:6]}"


def _dim(pt: str, en: str, members: dict, groups=None, **kw) -> dict:
    d = {"label": [pt, en], "members": members, **kw}
    if groups:
        used = {m.get("parent") for m in members.values()}
        d["groups"] = {k: v for k, v in groups.items() if k in used}
    return d


def _mem(pairs) -> dict:
    return {k: {"pt": v[0], "en": v[1]} for k, v in pairs.items()}


def _countries(names: dict[str, str | None]) -> dict:
    """{key: publisher's name} → members ordered by English name."""
    out = {}
    for k, name in names.items():
        iso = dsetgeo.find(name) if name else dsetgeo.find(k)
        out[k] = dsetgeo.member(iso, name or k)
    return dict(sorted(out.items(), key=lambda kv: kv[1]["en"]))


COUNTRY = ("País", "Country")


# ------------------------------------------------------------------ LNGJ, NGTR, NGSTO (EIA bulk)

def _gas_measures(price: bool = False) -> dict:
    rule_t = [f"MMcf × {T_PER_MMCF} (48,0 Bcf por milhão de toneladas de GNL, Energy Institute)", f"MMcf × {T_PER_MMCF} (48.0 Bcf per million tonnes of LNG, Energy Institute)"]
    out = {"t": _m("Quantidade (toneladas)", "Quantity (Metric Tonnes)", "t", of="q", factor=T_PER_MMCF, rule=rule_t),
           "q": _m("Quantidade (MMcf)", "Quantity (MMcf)", "MMcf", rule=["como publicado pela EIA", "as published by the EIA"]),
           "bcfd": _m("Quantidade (Bcf/d)", "Quantity (Bcf/d)", "Bcf/d", of="q", factor=1e-3, perday=True, digits=3, rule=["MMcf ÷ 1000 ÷ dias do período", "MMcf ÷ 1000 ÷ days of the period"]),
           "bcm": _m("Quantidade (bcm)", "Quantity (bcm)", "bcm", of="q", factor=BCM_PER_MMCF, digits=3, rule=["MMcf × 0,0000283168", "MMcf × 0.0000283168"])}
    if price:
        out["usd"] = _m("Valor (US$ mi)", "Value (US$ m)", "US$ m", digits=1, rule=["MMcf × preço (US$/mil pés³) ÷ 1000", "MMcf × price (US$/Mcf) ÷ 1000"])
        out["price"] = _m("Preço médio (US$/Mcf)", "Average price (US$/Mcf)", "US$/Mcf", ratio=("usd", "qp", 1000.0), digits=2, across="mean",
                          rule=["valor ÷ volume com preço publicado (média ponderada)", "value ÷ volume with a published price (weighted mean)"])
    return out


MODES = {"V": ["Navio", "Vessel"], "T": ["Caminhão", "Truck"]}


def _ng_cube(table: dict, pair: tuple[str, str], first: str) -> tuple[dict, list]:
    rows, names, series = [], {}, []
    for cc, d in table.items():
        for mode, code in (("V", pair[0]), ("T", pair[1])):
            obs = {_ym(p): v for p, v in d[code].items() if _ym(p) >= first}
            if not any(obs.values()):
                continue
            price = {_ym(p): v for p, v in d[f"{code}_P"].items()}
            usd = {p: v * price[p] / 1000 for p, v in obs.items() if price.get(p) is not None}
            rows.append([[cc, mode], {"q": obs, "usd": usd, "qp": {p: obs[p] for p in usd}}])
            names[cc] = d["name"]
            series.append({"id": f"NG.NGM_EPG0_{code}_NUS-N{cc}_MMCF.M", "name": d["name"]})
    dims = {"country": _dim(*COUNTRY, _countries(names), dsetgeo.REGIONS), "mode": _dim("Modal", "Mode", _mem(MODES))}
    return {"dims": dims, "measures": _gas_measures(True), "freq": "M", "rows": rows}, series


def _check(label, period, ours, pub, unit) -> dict:
    return {"label": label, "period": period, "ours": ours, "published": pub, "diff": None if ours is None or pub is None else round(ours - pub, 4), "unit": unit}


def load_lngj(tab: str, args: dict) -> list[dict]:
    d, ing, stale = eia_bulk.natural_gas()
    t = d["totals"]
    notes = [["Volumes de gás natural (MMcf) da EIA; toneladas por fator fixo.", "Natural gas volumes (MMcf) of the EIA; tonnes by a fixed factor."],
             ["'Em trânsito', domicílio do comprador e tipo de navio não existem em dados abertos: o destino é o país declarado na exportação.",
              "'In transit', buyer domicile and vessel type do not exist in free data: the destination is the country declared at export."]]
    meta = lambda **kw: _meta("EIA (NG bulk)", eia_bulk.NG_PAGE, ing, stale, published=d.get("updated"), notes=notes, **kw)
    if tab == "import":
        cube, series = _ng_cube(d["imports"], ("IVE", "ITR"), "2016-01")
        last = max(t["lng_imports"])
        ours = sum(vals["q"].get(_ym(last), 0) for _, vals in cube["rows"])
        cube["meta"] = meta(series=series, checks=[_check(["Soma das origens × total de importações de GNL (N9103US2)", "Sum of origins vs total LNG imports (N9103US2)"], _ym(last), ours, t["lng_imports"][last], "MMcf")])
        return [cube]
    if tab == "balance":
        items = {"dry_production": ["Produção seca", "Dry production"], "pipe_imports": ["Importação por gasoduto", "Pipeline imports"], "lng_imports": ["Importação de GNL", "LNG imports"],
                 "consumption": ["Consumo total", "Total consumption"], "pipe_exports": ["Exportação por gasoduto", "Pipeline exports"], "lng_exports": ["Exportação de GNL", "LNG exports"],
                 "net_lng": ["Exportação líquida de GNL", "Net LNG exports"], "net": ["Exportação líquida de gás", "Net gas exports"], "resid": ["Resíduo (estoque, perdas e diferenças)", "Residual (storage, losses and differences)"]}
        s = {k: {_ym(p): v for p, v in t.get(k, {}).items()} for k in items if k in t}
        both = lambda a, b: {p: s[a][p] - s[b][p] for p in s[a] if p in s[b]}
        s["net_lng"] = both("lng_exports", "lng_imports")
        s["net"] = {p: v - t["imports"][p.replace("-", "")] for p, v in ((_ym(k), x) for k, x in t["exports"].items()) if p.replace("-", "") in t["imports"]}
        s["resid"] = {p: s["dry_production"][p] - s["net"][p] - s["consumption"][p] for p in s["dry_production"] if p in s["net"] and p in s["consumption"]}
        ms = _gas_measures()
        cube = {"dims": {"item": _dim("Item", "Item", {k: {"pt": v[0], "en": v[1]} for k, v in items.items()}, additive=False)},
                "measures": {k: ms[k] for k in ("bcfd", "q", "bcm")}, "freq": "M", "rows": [[[k], {"q": obs}] for k, obs in s.items() if obs]}
        last = max(s["net"])
        cube["meta"] = meta(series=[{"id": i, "name": k} for k, i in d["ids"].items()],
                            checks=[_check(["Exportação total × gasoduto + GNL", "Total exports vs pipeline + LNG"], last, s["pipe_exports"].get(last, 0) + s["lng_exports"].get(last, 0), t["exports"][last.replace("-", "")], "MMcf")])
        return [cube]
    cube, series = _ng_cube(d["dest"], ("EVE", "ETR"), "2016-01")
    last = max(t["lng_exports"])
    ours = sum(vals["q"].get(_ym(last), 0) for _, vals in cube["rows"])
    trows, names, tn = [], {}, {}
    for term, v in d["terms"].items():
        for cc, obs in v["dest"].items():
            o = {_ym(p): x for p, x in obs.items()}
            if any(o.values()):
                trows.append([[term, cc], {"q": o}])
                names[cc] = (d["dest"].get(cc) or {}).get("name")
                tn[term] = {"pt": v["name"] or term, "en": v["name"] or term}
    by_t = sum(v["total"].get(last, 0) for v in d["terms"].values())
    cube["meta"] = meta(series=series, checks=[
        _check(["Soma dos destinos (navio + caminhão) × total de exportações (N9133US2)", "Sum of destinations (vessel + truck) vs total exports (N9133US2)"], _ym(last), ours, t["lng_exports"][last], "MMcf"),
        _check(["Soma dos terminais × total de exportações (N9133US2)", "Sum of terminals vs total exports (N9133US2)"], _ym(last), by_t, t["lng_exports"][last], "MMcf")])
    ms = _gas_measures()
    terms = {"dims": {"terminal": _dim("Terminal", "Terminal", dict(sorted(tn.items(), key=lambda kv: kv[1]["en"]))), "country": _dim(*COUNTRY, _countries(names), dsetgeo.REGIONS)},
             "measures": ms, "freq": "M", "rows": trows, "meta": meta(series=[{"id": f"NG.NGM_EPG0_ENG_{k}-Z00_MMCF.M", "name": v["en"]} for k, v in tn.items()])}
    return [cube, terms]


def load_ngtr(tab: str, args: dict) -> list[dict]:
    d, ing, stale = eia_bulk.natural_gas()
    t = d["totals"]
    flow_key = {"export": "exports", "import": "imports"}[tab]
    rows, series = [], []
    for cc in ("CA", "MX"):
        obs = {_ym(p): v for p, v in t[f"pipe_{flow_key}_{cc}"].items()}
        price = {_ym(p): v for p, v in t[f"price_pipe_{flow_key}_{cc}"].items()}
        usd = {p: v * price[p] / 1000 for p, v in obs.items() if p in price}
        rows.append([[cc, "P"], {"q": obs, "usd": usd, "qp": {p: obs[p] for p in usd}}])
        series.append({"id": d["ids"][f"pipe_{flow_key}_{cc}"], "name": f"Pipeline {flow_key} {cc}"})
    rows.append([["W", "L"], {"q": {_ym(p): v for p, v in t[f"lng_{flow_key}"].items()}, "usd": {}, "qp": {}}])
    members = {"CA": dsetgeo.member("CA"), "MX": dsetgeo.member("MX"), "W": {"pt": "Mundo (GNL)", "en": "World (LNG)"}}
    for m in members.values():
        m.pop("parent", None)
    last = max(t[flow_key])
    ours = sum(v["q"].get(_ym(last), 0) for _, v in rows)
    return [{"dims": {"country": _dim(*COUNTRY, members), "mode": _dim("Modal", "Mode", _mem({"P": ["Gasoduto", "Pipeline"], "L": ["GNL", "LNG"]}))}, "measures": _gas_measures(True), "freq": "M", "rows": rows,
             "meta": _meta("EIA (NG bulk)", eia_bulk.NG_PAGE, ing, stale, published=d.get("updated"), series=series + [{"id": d["ids"][f"lng_{flow_key}"], "name": f"LNG {flow_key}"}],
                           checks=[_check(["Gasoduto + GNL × total", "Pipeline + LNG vs total"], _ym(last), ours, t[flow_key][last], "MMcf")])}]


def load_ngsto(tab: str, args: dict) -> list[dict]:
    d, ing, stale = eia_bulk.natural_gas()
    names = {"R48": ["EUA (48 estados)", "Lower 48"], "R31": ["Leste", "East"], "R32": ["Meio-Oeste", "Midwest"], "R33": ["Centro-Sul", "South Central"],
             "R33S": ["Centro-Sul · sal", "South Central · salt"], "R33N": ["Centro-Sul · não sal", "South Central · nonsalt"], "R34": ["Montanhas", "Mountain"], "R35": ["Pacífico", "Pacific"]}
    iso = lambda p: f"{p[:4]}-{p[4:6]}-{p[6:8]}"
    stock = {k: {iso(p): v for p, v in s["obs"].items()} for k, s in d["storage"].items()}
    rows = []
    for k, obs in stock.items():
        ps = sorted(obs)
        chg = {b: obs[b] - obs[a] for a, b in zip(ps, ps[1:]) if (date.fromisoformat(b) - date.fromisoformat(a)).days == 7}
        avg = {}
        for p in ps:
            y = date.fromisoformat(p)
            prior = [obs[q] for n in range(1, 6) if (q := min((x for x in (date.fromordinal(y.toordinal() - 364 * n - j).isoformat() for j in range(-3, 4)) if x in obs), default=None))]
            if len(prior) == 5:
                avg[p] = sum(prior) / 5
        rows.append([[k], {"s": obs, "c": chg, "a": avg, "d": {p: obs[p] - avg[p] for p in avg}}])
    last = max(stock["R48"])
    parts = sum(stock[k][last] for k in ("R31", "R32", "R33", "R34", "R35"))
    ms = {"s": _m("Estoque (Bcf)", "Working gas (Bcf)", "Bcf", time="last"), "c": _m("Variação semanal (Bcf)", "Weekly change (Bcf)", "Bcf", rule=["estoque − estoque da semana anterior", "stock − previous week's stock"]),
          "a": _m("Média de 5 anos (Bcf)", "5-year average (Bcf)", "Bcf", time="last", rule=["média das 5 semanas equivalentes (364 dias × n)", "mean of the 5 matching weeks (364 days × n)"]),
          "d": _m("Contra a média de 5 anos (Bcf)", "Versus 5-year average (Bcf)", "Bcf", time="last")}
    return [{"dims": {"region": _dim("Região", "Region", {k: {"pt": names.get(k, [k, k])[0], "en": names.get(k, [k, k])[1]} for k in sorted(stock, key=lambda k: list(names).index(k) if k in names else 99)}, additive=False)},
             "measures": ms, "freq": "W", "rows": rows,
             "meta": _meta("EIA (NG bulk)", eia_bulk.NG_PAGE, ing, stale, published=d.get("updated"), series=[{"id": f"NG.NW2_EPG0_S*O_{k}_BCF.W", "name": names.get(k, [k, k])[1]} for k in stock],
                           checks=[_check(["Soma das 5 regiões × 48 estados", "Sum of the 5 regions vs Lower 48"], last, parts, stock["R48"][last], "Bcf")])}]


# ------------------------------------------------------------------ petroleum (EIA dnav)

def _oil_measures() -> dict:
    return {"kbd": _m("Mil barris/dia", "Thousand barrels/day", "kb/d", of="q", perday=True, digits=0, rule=["mil barris ÷ dias do período", "thousand barrels ÷ days of the period"]),
            "q": _m("Mil barris", "Thousand barrels", "kb", rule=["como publicado pela EIA", "as published by the EIA"]),
            "t": _m("Toneladas (aprox.)", "Tonnes (approx.)", "kt", of="q", factor=1 / 7.33, digits=1, rule=["mil barris ÷ 7,33 barris por tonelada (média mundial)", "thousand barrels ÷ 7.33 barrels per tonne (world average)"])}


def _crude_total(table: dict, words: str) -> dict | None:
    return next((s["obs"] for s in table.values() if s["label"].lower().startswith(words)), None)


def load_crdf(tab: str, args: dict) -> list[dict]:
    flow_ = "X" if tab == "export" else "M"
    table, ing, stale = eia_bulk.xls(gasflows.CRUDE_XLS[flow_], "2015")
    parts = gasflows.crude_partners(table)
    rows = [[[n], {"q": {_ym(p): v for p, v in s["obs"].items()}}] for n, s in parts.items()]
    total = _crude_total(table, "u.s. exports of crude oil" if flow_ == "X" else "u.s. imports of crude oil") or {}
    last = max(total) if total else None
    ours = sum(v["q"].get(last[:7], 0) for _, v in rows) if last else None
    return [{"dims": {"country": _dim(*COUNTRY, _countries({n: n for n in parts}), dsetgeo.REGIONS)}, "measures": _oil_measures(), "freq": "M", "rows": rows,
             "meta": _meta("EIA (dnav)", eia_bulk.XLS_PAGE, ing, stale, series=[{"id": s["key"], "name": n} for n, s in parts.items()],
                           checks=[_check(["Soma dos países × total", "Sum of countries vs total"], last[:7] if last else None, ours, total.get(last), "kb")] if last else [])}]


def load_padd(tab: str, args: dict) -> list[dict]:
    kind = args["product"]
    with ThreadPoolExecutor(max_workers=5) as pool:
        got = dict(zip(gasflows.PADD_PAIRS, pool.map(gasflows._padd, gasflows.PADD_PAIRS)))
    rows, series, ings, stale, missing = [], [], [], False, []
    for (to, frm), r in got.items():
        if isinstance(r, SourceError):
            missing.append(f"R{to}-R{frm}: {r}")
            continue
        ings.append(r[1])
        stale = stale or r[2]
        s = gasflows._padd_series(r[0], kind)
        if s and any(s[1].values()):
            rows.append([[frm, to], {"q": {d[:7]: v for d, v in s[1].items()}}])
            series.append({"id": s[0], "name": f"PADD {frm[0]} → PADD {to[0]}"})
    if not rows:
        raise SourceError(eia_bulk.SOURCE, (missing or ["sem séries / no series"])[0])
    mem = {k: {"pt": v[0][0], "en": v[0][1]} for k, v in gasflows.PADDS.items()}
    return [{"dims": {"frm": _dim("Origem", "From", mem), "to": _dim("Destino", "To", mem)}, "measures": _oil_measures(), "freq": "M", "rows": rows,
             "meta": _meta("EIA (PET_MOVE_PTB)", eia_bulk.XLS_PAGE, min(ings), stale, series=series, missing=missing)}]


STOCK_ROWS = {"WCESTUS1": ["Petróleo comercial (ex-SPR)", "Commercial crude (ex-SPR)"], "WCSSTUS1": ["Reserva estratégica (SPR)", "Strategic reserve (SPR)"], "WGTSTUS1": ["Gasolina", "Gasoline"],
              "WDISTUS1": ["Destilados", "Distillates"], "WKJSTUS1": ["Querosene de aviação", "Jet fuel"], "WRESTUS1": ["Óleo combustível", "Residual fuel oil"],
              "WPRSTUS1": ["Propano/propeno", "Propane/propylene"], "WTTSTUS1": ["Total com SPR", "Total incl. SPR"], "WTESTUS1": ["Total sem SPR", "Total excl. SPR"]}


def load_oilinv(tab: str, args: dict) -> list[dict]:
    table, ing, stale = eia_bulk.xls("PET_STOC_WSTK_DCU_NUS_W", "2015")
    rows, mem = [], {}
    for key, lab in STOCK_ROWS.items():
        s = table.get(key)
        if not s:
            continue
        ps = sorted(s["obs"])
        rows.append([[key], {"s": s["obs"], "c": {b: s["obs"][b] - s["obs"][a] for a, b in zip(ps, ps[1:]) if (date.fromisoformat(b) - date.fromisoformat(a)).days == 7}}])
        mem[key] = {"pt": lab[0], "en": lab[1], "link": "GLCO"}
    if not rows:
        raise SourceError(eia_bulk.SOURCE, "séries de estoque não encontradas / stock series not found")
    last = max(table["WTTSTUS1"]["obs"])
    ours = sum(table[k]["obs"].get(last, 0) for k in ("WTESTUS1", "WCSSTUS1")) if "WTESTUS1" in table and "WCSSTUS1" in table else None
    return [{"dims": {"product": _dim("Produto", "Product", mem, additive=False)},
             "measures": {"s": _m("Estoque (mil barris)", "Stocks (thousand barrels)", "kb", time="last"),
                          "mb": _m("Estoque (milhões de barris)", "Stocks (million barrels)", "mb", of="s", factor=1e-3, time="last", digits=1, rule=["mil barris ÷ 1000", "thousand barrels ÷ 1000"]),
                          "c": _m("Variação semanal (mil barris)", "Weekly change (thousand barrels)", "kb", rule=["estoque − estoque da semana anterior", "stock − previous week's stock"])},
             "freq": "W", "rows": rows, "meta": _meta("EIA (WPSR)", "https://www.eia.gov/dnav/pet/pet_stoc_wstk_dcu_nus_w.htm", ing, stale, series=[{"id": k, "name": table[k]["label"]} for k in mem],
                                                     checks=[_check(["Total sem SPR + SPR × total com SPR", "Total excl. SPR + SPR vs total incl. SPR"], last, ours, table["WTTSTUS1"]["obs"][last], "kb")])}]


# ------------------------------------------------------------------ European gas (Eurostat, ENTSOG)

def load_eulng(tab: str, args: dict) -> list[dict]:
    d, ing, stale = estatgas.imports(args["siec"], date.today().year - 3)
    rows = [[[g, p], {"q": s}] for g, p, s in d["rows"] if p != "TOTAL"]
    tot = {(g): s for g, p, s in d["rows"] if p == "TOTAL"}
    last = max((p for s in tot.values() for p in s), default=None)
    ours = sum(v["q"].get(last, 0) for k, v in rows) if last else None
    names = {p: d["partners"].get(p) for p in {r[0][1] for r in rows}}
    pub = sum(s.get(last, 0) for s in tot.values()) if last else None
    return [{"dims": {"country": _dim("Importador", "Importer", _countries({g: None for g in {r[0][0] for r in rows}})), "partner": _dim("Origem", "Origin", _countries(names), dsetgeo.REGIONS)},
             "measures": {"q": _m("Milhões de m³", "Million m³", "Mm³", digits=1, rule=["como publicado pelo Eurostat", "as published by Eurostat"]),
                          "bcm": _m("Bilhões de m³", "Billion m³", "bcm", of="q", factor=1e-3, digits=3, rule=["milhões de m³ ÷ 1000", "million m³ ÷ 1000"])},
             "freq": "M", "rows": rows, "meta": _meta("Eurostat nrg_ti_gasm", estatgas.PAGE.format(ds="nrg_ti_gasm"), ing, stale, published=d.get("updated"),
                                                     series=[{"id": f"nrg_ti_gasm · {args['siec']} · MIO_M3", "name": "Natural gas imports, monthly"}],
                                                     checks=[_check(["Soma das origens × TOTAL declarado (todos os países)", "Sum of origins vs reported TOTAL (all countries)"], last, round(ours, 1), round(pub, 1), "Mm³")] if pub else [],
                                                     notes=[["Países não declaram todos no mesmo mês; o último mês costuma estar incompleto.", "Countries do not all report in the same month; the newest month is usually incomplete."]])}]


def load_eusto(tab: str, args: dict) -> list[dict]:
    d, ing, stale = estatgas.stocks(date.today().year - 5)
    rows = [[[g], {"s": s}] for g, s in d["geo"].items()]
    return [{"dims": {"country": _dim(*COUNTRY, _countries({g: None for g in d["geo"]}))},
             "measures": {"twh": _m("Estoque final (TWh PCS)", "Closing stock (TWh GCV)", "TWh", of="s", factor=1 / 3600, time="last", digits=1, rule=["TJ ÷ 3600", "TJ ÷ 3600"]),
                          "s": _m("Estoque final (TJ PCS)", "Closing stock (TJ GCV)", "TJ", time="last", rule=["como publicado pelo Eurostat", "as published by Eurostat"])},
             "freq": "M", "rows": rows, "meta": _meta("Eurostat nrg_stk_gasm", estatgas.PAGE.format(ds="nrg_stk_gasm"), ing, stale, published=d.get("updated"),
                                                     series=[{"id": "nrg_stk_gasm · STKCL_NAT · G3000 · TJ_GCV", "name": "Closing stock, national territory"}])}]


def load_eugas(tab: str, args: dict) -> list[dict]:
    defs = flowpages.REGIONAL_EDGES if args["page"] == "EUGAS" else flowpages.HUB_EDGES
    nodes = flowpages.REGIONAL_NODES if args["page"] == "EUGAS" else flowpages.HUB_NODES
    end = date.today() - timedelta(days=1)
    legs = sorted({x for e in defs for x in gasflows.ids(e[3])})
    got, ing, stale = gasflows._window(args["page"], legs, end)
    days = sorted({d for x in legs for d in got.get(x, {})})
    rows, mem, series = [], {}, []
    for eid, a, b, lg, _ in defs:
        obs = {}
        for d in days:
            v, miss, _s = gasflows.edge_day(lg, got, d)
            if v is not None and not miss:
                obs[d] = round(v, 4)
        rows.append([[eid], {"q": obs}])
        mem[eid] = {"pt": f"{nodes[a][0]} > {nodes[b][0]}", "en": f"{nodes[a][1]} > {nodes[b][1]}", "link": f"LINE {args['page']}"}
        series.append({"id": " + ".join(lg), "name": mem[eid]["en"]})
    return [{"dims": {"edge": _dim("Fluxo", "Flow", mem, additive=False)},
             "measures": {"q": _m("MCM/d (média)", "MCM/d (average)", "MCM/d", time="mean", digits=2, rule=[f"kWh por dia-gás ÷ 10⁶ ÷ {entsog.GCV} kWh/m³", f"kWh per gas day ÷ 10⁶ ÷ {entsog.GCV} kWh/m³"]),
                          "gwh": _m("GWh/d (média)", "GWh/d (average)", "GWh/d", of="q", factor=entsog.GCV, time="mean", digits=1, rule=["kWh publicado ÷ 10⁶", "published kWh ÷ 10⁶"])},
             "freq": "D", "rows": rows, "meta": _meta("ENTSOG Transparency Platform", entsog.PAGE, ing, stale, series=series,
                                                     notes=[["Dia em que algum ponto do fluxo não foi publicado fica em branco.", "A day on which a point of the flow was not published is left blank."]])}]


# ------------------------------------------------------------------ JODI

JODI_FLOWS = {"INDPROD": ["Produção", "Production"], "TOTIMPSB": ["Importação", "Imports"], "TOTEXPSB": ["Exportação", "Exports"], "REFINOBS": ["Processamento nas refinarias", "Refinery intake"],
              "CLOSTLV": ["Estoque final", "Closing stocks"], "STOCKCH": ["Variação de estoque", "Stock change"], "IMPLNG": ["Importação de GNL", "LNG imports"], "EXPLNG": ["Exportação de GNL", "LNG exports"],
              "IMPPIP": ["Importação por gasoduto", "Pipeline imports"], "EXPPIP": ["Exportação por gasoduto", "Pipeline exports"], "TOTDEMC": ["Demanda bruta", "Gross inland deliveries"]}
JODI_PRODUCTS = {"CRUDEOIL": ["Petróleo bruto", "Crude oil"], "NGL": ["LGN", "NGL"], "TOTCRUDE": ["Petróleo + LGN + outros", "Crude + NGL + other"]}


def _jodi_rows(data: dict) -> list:
    return [[k.split("|"), {("s" if k.endswith(("CLOSTLV", "STOCKCH")) else "q"): obs}] for k, obs in data.items()]


def load_jodioil(tab: str, args: dict) -> list[dict]:
    this, data, ings, stale, missing = date.today().year, {}, [], False, []
    for y in range(this, this - int(args["years"]), -1):
        try:
            got, ing, st = jodi.oil_year(y)
        except SourceError as e:
            missing.append(f"{y}: {e}")
            continue
        ings.append(ing)
        stale = stale or st
        for k, o in got.items():
            data.setdefault(k, {}).update(o)
    if not data:
        raise SourceError(jodi.SOURCE, (missing or ["sem dados / no data"])[0])
    rows = _jodi_rows(data)
    if tab != "stocks":
        rows = [r for r in rows if "q" in r[1]]
    else:
        rows = [r for r in rows if "s" in r[1]]
    flows = [f for f in JODI_FLOWS if any(r[0][2] == f for r in rows)]
    ms = {"q": _m("Mil barris/dia", "Thousand barrels/day", "kb/d", time="mean", rule=["como publicado (KBD)", "as published (KBD)"])} if tab != "stocks" else \
        {"s": _m("Mil barris", "Thousand barrels", "kb", time="last", rule=["como publicado (KBBL)", "as published (KBBL)"])}
    return [{"dims": {"country": _dim(*COUNTRY, _countries({a: None for a in {r[0][0] for r in rows}}), dsetgeo.REGIONS), "product": _dim("Produto", "Product", _mem(JODI_PRODUCTS), single="CRUDEOIL", additive=False),
                      "flow": _dim("Fluxo", "Flow", _mem({f: JODI_FLOWS[f] for f in flows}), single=flows[0], additive=False)},
             "measures": ms, "freq": "M", "rows": rows, "meta": _meta("JODI Oil", jodi.PAGE, min(ings), stale, missing=missing, series=[{"id": "primary (annual csv)", "name": "REF_AREA × ENERGY_PRODUCT × FLOW_BREAKDOWN"}],
                                                                    notes=[["Os países declaram com atrasos diferentes: os últimos 2 meses cobrem menos países, então o total não é comparável com os anteriores.",
                                                                            "Countries report with different lags: the last 2 months cover fewer countries, so the total is not comparable with earlier ones."]])}]


def load_jodigas(tab: str, args: dict) -> list[dict]:
    data, ing, stale = jodi.gas()
    rows = _jodi_rows(data)
    rows = [r for r in rows if "q" in r[1]]
    flows = [f for f in JODI_FLOWS if any(r[0][2] == f for r in rows)]
    rows = [[[k[0], k[2]], v] for k, v in rows]
    return [{"dims": {"country": _dim(*COUNTRY, _countries({a: None for a in {r[0][0] for r in rows}}), dsetgeo.REGIONS), "flow": _dim("Fluxo", "Flow", _mem({f: JODI_FLOWS[f] for f in flows}), single="IMPLNG", additive=False)},
             "measures": {"q": _m("Milhões de m³", "Million m³", "Mm³", rule=["como publicado (M3)", "as published (M3)"]), "bcm": _m("Bilhões de m³", "Billion m³", "bcm", of="q", factor=1e-3, digits=2, rule=["÷ 1000", "÷ 1000"])},
             "freq": "M", "rows": rows, "meta": _meta("JODI Gas", jodi.PAGE, ing, stale, series=[{"id": "GAS_world_NewFormat.zip", "name": "REF_AREA × FLOW_BREAKDOWN (M3)"}],
                                                     notes=[["O arquivo público da JODI parou em abril de 2025.", "JODI's public file stopped in April 2025."]])}]


# ------------------------------------------------------------------ agriculture, metals, trade

def _psd(kind: str):
    def load(tab: str, args: dict) -> list[dict]:
        d, ing, stale = usda_psd.load(kind)
        com = [c for c in usda_psd.COMMODITIES if any(k.startswith(c) for k in d["rows"])]
        rows = [[k.split("|"), {"q": s}] for k, s in d["rows"].items()]
        attrs = [a for a in usda_psd.ATTR if any(r[0][2] == a for r in rows)]
        return [{"dims": {"commodity": _dim("Commodity", "Commodity", _mem({c: usda_psd.COMMODITIES[c] for c in com}), single=com[0], additive=False),
                          "country": _dim(*COUNTRY, _countries(d["names"]), dsetgeo.REGIONS),
                          "attr": _dim("Item", "Item", _mem({a: usda_psd.ATTR[a] for a in attrs}), single="028", additive=False)},
                 "measures": {"q": _m("Mil toneladas", "Thousand tonnes", "kt", digits=0, time="sum", rule=["como publicado (1000 MT)", "as published (1000 MT)"]),
                              "mt": _m("Milhões de toneladas", "Million tonnes", "Mt", of="q", factor=1e-3, digits=2, rule=["÷ 1000", "÷ 1000"])},
                 "freq": "A", "rows": rows, "meta": _meta("USDA FAS PSD", usda_psd.PAGE, ing, stale, published=d["asof"], series=[{"id": usda_psd.FILES[kind], "name": "Commodity × Country × Attribute"}],
                                                         notes=[["Coluna = ano-safra do país (início varia); o ano corrente e o seguinte são estimativas do USDA.", "Column = the country's marketing year (the start varies); the current and next years are USDA estimates."]])}]
    return load


PINK_GROUPS = {"EN": ["Energia", "Energy"], "ME": ["Metais", "Metals"], "AG": ["Agricultura", "Agriculture"], "FE": ["Fertilizantes", "Fertilizers"], "OT": ["Outros", "Other"]}
_PINK = {"EN": ("crude", "coal", "natural gas", "liquefied"), "ME": ("aluminum", "iron ore", "copper", "lead", "tin", "nickel", "zinc", "gold", "platinum", "silver"),
         "FE": ("phosphate", "dap", "tsp", "urea", "potassium")}


def pink_group(name: str) -> str:
    low = name.lower()
    return next((g for g, ws in _PINK.items() if any(low.startswith(w) for w in ws)), "AG")


def load_pink(tab: str, args: dict) -> list[dict]:
    d, ing, stale = wbpink.monthly()
    mem = {n: {"pt": f"{n} ({s['unit']})", "en": f"{n} ({s['unit']})", "parent": pink_group(n)} for n, s in d.items()}
    return [{"dims": {"commodity": _dim("Commodity", "Commodity", mem, PINK_GROUPS, additive=False)},
             "measures": {"p": _m("Preço médio mensal (unidade da linha)", "Monthly average price (row's unit)", ["unidade da linha", "row's unit"], time="mean", across="none", digits=2, rule=["como publicado; períodos maiores = média", "as published; longer periods = mean"])},
             "freq": "M", "rows": [[[n], {"p": s["obs"]}] for n, s in d.items()], "meta": _meta("World Bank Pink Sheet", wbpink.PAGE, ing, stale, series=[{"id": n, "name": s["unit"]} for n, s in d.items()])}]


COMEX_HEADINGS = {"1201": ["Soja em grão", "Soybeans"], "2709": ["Petróleo bruto", "Crude oil"], "2601": ["Minério de ferro", "Iron ore"], "1005": ["Milho", "Corn"], "1701": ["Açúcar", "Sugar"], "0901": ["Café", "Coffee"],
                  "0202": ["Carne bovina congelada", "Frozen beef"], "0207": ["Carne de frango", "Poultry"], "4703": ["Celulose", "Wood pulp"], "2304": ["Farelo de soja", "Soybean meal"], "2711": ["Gás natural e GLP", "Natural gas and LPG"],
                  "2710": ["Derivados de petróleo", "Refined products"], "3102": ["Fertilizantes nitrogenados", "Nitrogen fertilizers"], "3104": ["Fertilizantes potássicos", "Potash"], "8703": ["Automóveis", "Cars"]}


def load_comex(tab: str, args: dict) -> list[dict]:
    first = date.today().year - 3
    flows = {"export": ("export",), "import": ("import",), "balance": ("export", "import")}[tab]
    rows, names, ings, stale, totals = [], {}, [], False, {}
    for f in flows:
        got, ing, st = comexdest.by_country(args["heading"], f, first)
        ings.append(ing)
        stale = stale or st
        for n, by in got.items():
            names[n] = n
            rows.append([[n, f], {"usd": {p: v[0] for p, v in by.items()}, "kg": {p: v[1] for p, v in by.items()}, "bal": {p: v[0] * (1 if f == "export" else -1) for p, v in by.items()}}])
    ms = {"usd": _m("FOB (US$ mi)", "FOB (US$ m)", "US$ m", factor=1e-6, digits=1, rule=["US$ ÷ 10⁶", "US$ ÷ 10⁶"]), "t": _m("Peso líquido (mil t)", "Net weight (kt)", "kt", of="kg", factor=1e-6, digits=1, rule=["kg ÷ 10⁶", "kg ÷ 10⁶"]),
          "price": _m("Preço médio (US$/t)", "Average price (US$/t)", "US$/t", ratio=("usd", "kg", 1000.0), digits=1, across="mean", rule=["FOB ÷ peso líquido", "FOB ÷ net weight"])}
    if tab == "balance":
        ms = {"bal": _m("Saldo FOB (US$ mi)", "FOB balance (US$ m)", "US$ m", factor=1e-6, digits=1, rule=["exportação − importação", "exports − imports"])}
    dims = {"country": _dim(*COUNTRY, _countries(names), dsetgeo.REGIONS)}
    if tab == "balance":
        dims["flow"] = _dim("Fluxo", "Flow", _mem({"export": ["Exportação", "Exports"], "import": ["Importação (−)", "Imports (−)"]}))
    else:
        rows = [[k[:1], v] for k, v in rows]
    return [{"dims": dims, "measures": ms, "freq": "M", "rows": rows, "meta": _meta("Comex Stat (MDIC/SECEX)", comexdest.PAGE, min(ings), stale, series=[{"id": f"SH4 {args['heading']}", "name": COMEX_HEADINGS[args["heading"]][1]}],
                                                                                   notes=[["O mês corrente é parcial até o fechamento da SECEX.", "The current month is partial until SECEX closes it."]])}]


COMTR = {"CRUDE": ["Petróleo bruto (2709)", "Crude oil (2709)"], "LNG": ["GNL (271111)", "LNG (271111)"], "REFINED": ["Derivados (2710)", "Refined products (2710)"], "COAL": ["Carvão (2701)", "Coal (2701)"],
         "IRON": ["Minério de ferro (2601)", "Iron ore (2601)"], "COPPER": ["Concentrado de cobre (2603)", "Copper concentrate (2603)"], "SOY": ["Soja (1201)", "Soybeans (1201)"], "CORN": ["Milho (1005)", "Corn (1005)"],
         "WHEAT": ["Trigo (1001)", "Wheat (1001)"]}


def load_comtr(tab: str, args: dict) -> list[dict]:
    pid, this = args["product"], date.today().year
    acc: dict[tuple, dict] = {}
    ings, stale, missing, checks, world = [], False, [], [], {}
    for y in range(this - 1, this - 4, -1):
        rows, ig, st, errs = gasflows._trade_year(pid, y)
        missing += [f"{y}: {e}" for e in errs]
        ings += ig
        stale = stale or st
        for (par, rep), v in rows.items():
            if par == "W00":
                world[(rep, str(y))] = v["kg"]
                continue
            c = acc.setdefault((par, rep), {"kg": {}, "usd": {}})
            if v["kg"] is not None:
                c["kg"][str(y)] = v["kg"]
            if v["usd"] is not None:
                c["usd"][str(y)] = v["usd"]
    if not acc:
        raise SourceError(comtrade.SOURCE, (missing or ["sem dados / no data"])[0])
    last = max(p for c in acc.values() for p in c["kg"])
    for rep in sorted({r for _, r in acc}):
        ours = sum(c["kg"].get(last, 0) for (p, r), c in acc.items() if r == rep)
        pub = world.get((rep, last))
        if pub:
            checks.append(_check([f"{dsetgeo.label(rep)[0]}: soma das origens × Mundo", f"{dsetgeo.label(rep)[1]}: sum of origins vs World"], last, round(ours / 1e9, 3), round(pub / 1e9, 3), "Mt"))
    names = {k: None for pair in acc for k in pair}
    mem = _countries(names)
    return [{"dims": {"partner": _dim("Origem", "Origin", mem, dsetgeo.REGIONS), "importer": _dim("Importador", "Importer", {k: v for k, v in mem.items() if k in {r for _, r in acc}})},
             "measures": {"mt": _m("Milhões de toneladas", "Million tonnes", "Mt", of="kg", factor=1e-9, digits=2, rule=["kg ÷ 10⁹", "kg ÷ 10⁹"]), "usd": _m("Valor (US$ bi)", "Value (US$ bn)", "US$ bn", factor=1e-9, digits=2, rule=["US$ ÷ 10⁹", "US$ ÷ 10⁹"]),
                          "price": _m("Valor unitário (US$/t)", "Unit value (US$/t)", "US$/t", ratio=("usd", "kg", 1000.0), digits=1, across="mean", rule=["valor ÷ peso", "value ÷ weight"])},
             "freq": "A", "rows": [[[p, r], c] for (p, r), c in acc.items()], "meta": _meta("UN Comtrade", comtrade.PAGE, min(ings), stale, missing=missing, checks=checks,
                                                                                         series=[{"id": f"HS {gasflows.TRADE[pid][0]} · M", "name": "reporter × partner"}],
                                                                                         notes=[["Só os grandes importadores listados; o ano mais recente pode não ter todas as declarações.", "Only the large importers listed; the newest year may lack some returns."]])}]


# ------------------------------------------------------------------ shipping (IMF PortWatch), supply

VESSEL = {"container": ["Contêiner", "Container"], "dry_bulk": ["Granel seco", "Dry bulk"], "general_cargo": ["Carga geral", "General cargo"], "roro": ["Ro-ro", "Ro-ro"], "tanker": ["Tanque", "Tanker"]}


def _stats(fields: dict[str, str]) -> str:
    return json.dumps([{"statisticType": "sum", "onStatisticField": f, "outStatisticFieldName": n} for n, f in fields.items()], separators=(",", ":"))


PORT_WHAT = {"portcalls": ["Escalas", "Port calls"], "import": ["Importação", "Imports"], "export": ["Exportação", "Exports"]}
PORT_MONTHS = 13
PORT_BUDGET = 14.0


def _port_month(what: str, m: str) -> tuple[list, str, bool]:
    """One month of one measure by country (PortWatch's own country table), summed by the service."""
    y, mm = int(m[:4]), int(m[5:7])
    nxt = f"{y + mm // 12:04d}-{mm % 12 + 1:02d}-01"
    fields = {f"v{i}": f"{what}_{v}" for i, v in enumerate(VESSEL)}
    fields["total"] = what

    def fetch():
        out = krns._pw_rows("Daily_Trade_Data_REG", {"where": f"date >= DATE '{m}-01' AND date < DATE '{nxt}'", "groupByFieldsForStatistics": "ISO3,country",
                                                     "outStatistics": _stats(fields), "returnGeometry": "false"}, max_pages=1)
        return [a for a in out if a.get("ISO3")]
    closed = (date.today() - date.fromisoformat(nxt)).days > 45
    return cached(f"dset:portq:v2:{what}:{m}", 60 * 86400 if closed else krns.PW_TTL, fetch)


def load_portq(tab: str, args: dict) -> list[dict]:
    what, today = args["what"], date.today()
    months = [f"{(i := today.year * 12 + today.month - 1 - k) // 12:04d}-{i % 12 + 1:02d}" for k in range(PORT_MONTHS)]
    started = time.monotonic()

    def one(m):
        try:  # a pool thread: its own store connection, closed when done
            if time.monotonic() - started > PORT_BUDGET:
                return None
            return _port_month(what, m)
        except SourceError as e:
            return e
        finally:
            store.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        got = dict(zip(months, pool.map(one, months)))
    rows, names, ings, stale, missing, world = {}, {}, [], False, [], {}
    late = [m for m, r in got.items() if r is None]
    if late:
        missing.append(f"{min(late)} – {max(late)}: ainda baixando, abra de novo / still loading, open again")
    for m, r in got.items():
        if r is None:
            continue
        if isinstance(r, SourceError):
            missing.append(f"{m}: {r}")
            continue
        ings.append(r[1])
        stale = stale or r[2]
        for a in r[0]:
            iso = str(a["ISO3"]).strip()
            if iso == "WLD":
                world[m] = a.get("total")
                continue
            if not iso.isalpha() or len(iso) != 3:  # the numbered rows are PortWatch groups (advanced economies…)
                continue
            names[iso] = a.get("country")
            for i, v in enumerate(VESSEL):
                if isinstance(a.get(f"v{i}"), (int, float)):
                    rows.setdefault((iso, v), {"v": {}})["v"][m] = a[f"v{i}"]
    if not rows:
        raise SourceError(krns.PW_SOURCE, (missing or ["sem dados / no data"])[0])
    last = sorted(world)[-2] if len(world) > 1 else max(world, default=None)
    ours = sum(c["v"].get(last, 0) for c in rows.values())
    calls = what == "portcalls"
    ms = {"v": _m("Escalas", "Port calls", ["escalas", "calls"])} if calls else         {"v": _m("Mil toneladas (estimativa)", "Thousand tonnes (estimate)", "kt", factor=1e-3, digits=0, rule=["toneladas estimadas pelo PortWatch ÷ 1000", "tonnes estimated by PortWatch ÷ 1000"])}
    mem = {k: dsetgeo.member(dsetgeo.BY_ISO3.get(k), n) for k, n in sorted(names.items(), key=lambda kv: str(kv[1]))}
    return [{"dims": {"country": _dim(*COUNTRY, mem, dsetgeo.REGIONS), "vessel": _dim("Tipo de navio", "Vessel type", _mem(VESSEL))}, "measures": ms, "freq": "M",
             "rows": [[list(k), v] for k, v in rows.items()],
             "meta": _meta(krns.PW_SOURCE, krns.PW_URL, min(ings), stale, missing=missing, series=[{"id": "Daily_Trade_Data_REG", "name": f"sum of {what} by ISO3 and month"}],
                           checks=[_check(["Soma dos países × Mundo", "Sum of countries vs World"], last, round(ours), world.get(last), "calls" if calls else "t")] if last else [],
                           notes=[["Estimativas do PortWatch por AIS (cerca de uma semana de atraso); o mês corrente é parcial.", "PortWatch estimates from AIS (about a week behind); the current month is partial."]])}]


def load_choke(tab: str, args: dict) -> list[dict]:
    def fetch():
        fields = {f"{k}_{i}": f"{p}_{v}" for i, v in enumerate(VESSEL) for k, p in (("n", "n"), ("k", "capacity"))}
        out = krns._pw_rows("Daily_Chokepoints_Data", {"where": f"year>={date.today().year - 2}", "groupByFieldsForStatistics": "portid,portname,year,month", "outStatistics": _stats(fields),
                                                       "orderByFields": "portid,year,month", "returnGeometry": "false"}, max_pages=3)
        if not out:
            raise SourceError(krns.PW_SOURCE, "chokepoints: sem dados / chokepoints: no data")
        return out
    got, ing, stale = cached("dset:choke:v1", krns.PW_TTL, fetch)
    rows, mem = {}, {}
    for a in got:
        p = f"{int(a['year']):04d}-{int(a['month']):02d}"
        mem[a["portid"]] = {"pt": a["portname"], "en": a["portname"], "link": "LINE CHOKE"}
        for i, v in enumerate(VESSEL):
            c = rows.setdefault((a["portid"], v), {"n": {}, "k": {}})
            for k in "nk":
                if isinstance(a.get(f"{k}_{i}"), (int, float)):
                    c[k][p] = a[f"{k}_{i}"]
    return [{"dims": {"choke": _dim("Passagem", "Chokepoint", dict(sorted(mem.items(), key=lambda kv: kv[1]["en"])), additive=False), "vessel": _dim("Tipo de navio", "Vessel type", _mem(VESSEL))},
             "measures": {"n": _m("Travessias", "Transits", ["navios", "ships"]), "nd": _m("Travessias por dia", "Transits per day", ["navios/dia", "ships/day"], of="n", perday=True, digits=1, rule=["travessias ÷ dias do mês (mês corrente: subestima até fechar)", "transits ÷ days of the month (current month: understated until it closes)"]),
                          "k": _m("Capacidade (mi t)", "Capacity (m t)", "Mt", factor=1e-6, digits=1, rule=["toneladas de porte ÷ 10⁶", "deadweight tonnes ÷ 10⁶"])},
             "freq": "M", "rows": [[list(k), v] for k, v in rows.items()], "meta": _meta(krns.PW_SOURCE, krns.PW_URL, ing, stale, series=[{"id": "Daily_Chokepoints_Data", "name": "sum by chokepoint, year, month"}],
                                                                                       notes=[["O mês corrente é parcial.", "The current month is partial."]])}]


def load_gscpi(tab: str, args: dict) -> list[dict]:
    d, ing, stale = gscpi.monthly()
    return [{"dims": {"index": _dim("Índice", "Index", _mem({"GSCPI": ["Pressão nas cadeias globais (GSCPI)", "Global Supply Chain Pressure Index"]}), additive=False)},
             "measures": {"v": _m("Desvios-padrão da média", "Standard deviations from mean", "σ", time="mean", across="none", digits=2)}, "freq": "M", "rows": [[["GSCPI"], {"v": d}]],
             "meta": _meta("NY Fed", gscpi.PAGE, ing, stale, series=[{"id": "GSCPI", "name": "monthly"}], notes=[["Reestimado todo mês: o histórico inteiro muda.", "Re-estimated every month: the whole history changes."]])}]


# ------------------------------------------------------------------ power, carbon, consumer Brazil

ZONES = {"DE-LU": "DE", "FR": "FR", "ES": "ES", "IT-North": "IT", "PL": "PL", "NO2": "NO", "HU": "HU", "DK1": "DK"}


def load_eupow(tab: str, args: dict) -> list[dict]:
    end = date.today()
    start = (end - timedelta(days=365)).isoformat()
    rows, mem, ings, stale, missing = [], {}, [], False, []
    for z, cc in ZONES.items():
        try:
            d, ing, st = energycharts.price(z, start, end.isoformat())
        except SourceError as e:
            missing.append(f"{z}: {e}")
            continue
        ings.append(ing)
        stale = stale or st
        rows.append([[z], {"p": d}])
        lab = dsetgeo.label(cc)
        mem[z] = {"pt": f"{z} · {lab[0]}", "en": f"{z} · {lab[1]}", "link": "LINE EUPOWER"}
    if not rows:
        raise SourceError(energycharts.SOURCE, (missing or ["sem preços / no prices"])[0])
    return [{"dims": {"zone": _dim("Zona de preço", "Bidding zone", mem, additive=False)}, "measures": {"p": _m("Dia seguinte, média (EUR/MWh)", "Day-ahead, average (EUR/MWh)", "EUR/MWh", time="mean", across="none", digits=2, rule=["média simples das horas/quartos de hora do dia", "simple mean of the day's hours / quarter-hours"])},
             "freq": "D", "rows": rows, "meta": _meta("energy-charts.info (ENTSO-E / SMARD, CC BY 4.0)", energycharts.PAGE, min(ings), stale, missing=missing, series=[{"id": z, "name": "day-ahead"} for z in mem])}]


def load_carbon(tab: str, args: dict) -> list[dict]:
    this, acc, ings, stale, missing, canc = date.today().year, {}, [], False, [], 0
    for y in (this, this - 1):
        try:
            got, ing, st = eexeua.auctions(y)
        except SourceError as e:
            missing.append(f"{y}: {e}")
            continue
        ings.append(ing)
        stale = stale or st
        for r in got:
            if r["price"] is None:
                canc += 1
                continue
            who = r["name"].split()[-1].upper()
            k = who if who in ("EU", "DE", "PL") else "XX"
            c = acc.setdefault(k, {"v": {}, "pv": {}, "b": {}})
            c["v"][r["date"]] = c["v"].get(r["date"], 0) + (r["volume"] or 0)
            c["pv"][r["date"]] = c["pv"].get(r["date"], 0) + (r["volume"] or 0) * r["price"]
            if r["bids"] is not None:
                c["b"][r["date"]] = c["b"].get(r["date"], 0) + r["bids"]
    if not acc:
        raise SourceError(eexeua.SOURCE, (missing or ["sem leilões / no auctions"])[0])
    names = {"EU": ["Plataforma comum (UE)", "Common platform (EU)"], "DE": ["Alemanha", "Germany"], "PL": ["Polônia", "Poland"], "XX": ["Outros leilões", "Other auctions"]}
    return [{"dims": {"auction": _dim("Leilão", "Auction", _mem({k: v for k, v in names.items() if k in acc}))},
             "measures": {"p": _m("Preço médio (EUR/t)", "Average price (EUR/t)", "EUR/tCO2", ratio=("pv", "v", 1.0), digits=2, across="mean", rule=["Σ preço × volume ÷ Σ volume", "Σ price × volume ÷ Σ volume"]),
                          "v": _m("Volume leiloado (mil t)", "Volume auctioned (kt)", "ktCO2", factor=1e-3, digits=1, rule=["t ÷ 1000", "t ÷ 1000"]), "b": _m("Lances (mil t)", "Bids (kt)", "ktCO2", factor=1e-3, digits=1, rule=["t ÷ 1000", "t ÷ 1000"]),
                          "cover": _m("Cobertura (lances ÷ volume)", "Cover ratio (bids ÷ volume)", "x", ratio=("b", "v", 1.0), digits=2, across="mean")},
             "freq": "D", "rows": [[[k], c] for k, c in acc.items()], "meta": _meta("EEX", eexeua.PAGE, min(ings), stale, missing=missing, series=[{"id": "EU ETS1", "name": "EUA primary auctions"}],
                                                                                 notes=[[f"{canc} leilões cancelados ficam fora.", f"{canc} cancelled auctions are left out."]])}]


def load_anp(tab: str, args: dict) -> list[dict]:
    got = anp.weekly(2)
    rows = []
    for prod, weeks in got["cells"].items():
        ufs: dict[str, dict] = {}
        for w, by in weeks.items():
            for uf, (s, n) in by.items():
                if n:
                    c = ufs.setdefault(uf, {"s": {}, "n": {}})
                    c["s"][w], c["n"][w] = s, n
        rows += [[[uf, prod], c] for uf, c in ufs.items()]
    prods = {k: list(v) for k, v in anp.PRODUCTS.items() if any(r[0][1] == k for r in rows)}
    ufs = [u for u in (anp.BR, *anp.UFS) if any(r[0][0] == u for r in rows)]
    meta = got["meta"]
    return [{"dims": {"uf": _dim("Estado", "State", {u: {"pt": "Brasil" if u == anp.BR else u, "en": "Brazil" if u == anp.BR else u} for u in ufs}, additive=False, single=anp.BR),
                      "product": _dim("Combustível", "Fuel", _mem(prods), additive=False, single="GASOLINA" if "GASOLINA" in prods else next(iter(prods)))},
             "measures": {"p": _m("Preço médio ao consumidor", "Average pump price", ["R$/l (GNV R$/m³)", "BRL/l (CNG BRL/m³)"], ratio=("s", "n", 1.0), digits=3, across="mean", rule=["Σ preços ÷ postos pesquisados", "Σ prices ÷ stations surveyed"]),
                          "n": _m("Postos pesquisados", "Stations surveyed", ["postos", "stations"])},
             "freq": "W", "rows": rows, "meta": _meta(meta["source"], meta["url"], meta["fetched_at"], meta.get("stale"), missing=got["errors"], series=[{"id": "LPC semanal", "name": "ANP survey"}])}]


def load_onsload(tab: str, args: dict) -> list[dict]:
    d = ons.load(2)
    keys = [k for k in d if k not in ("dates", "fixture", "meta")]
    names = {"SE": ["Sudeste/Centro-Oeste", "Southeast/Midwest"], "S": ["Sul", "South"], "NE": ["Nordeste", "Northeast"], "N": ["Norte", "North"], "SIN": ["SIN (total)", "SIN (total)"]}
    rows = [[[k], {"q": {a: b for a, b in zip(d["dates"], d[k]) if b is not None}}] for k in keys]
    m = d["meta"]
    last = max(rows[0][1]["q"])
    parts = sum(r[1]["q"].get(last, 0) for r in rows if r[0][0] != "SIN")
    sin = next((r[1]["q"].get(last) for r in rows if r[0][0] == "SIN"), None)
    return [{"dims": {"sub": _dim("Subsistema", "Subsystem", {k: {"pt": names.get(k, [k, k])[0], "en": names.get(k, [k, k])[1]} for k in keys}, additive=False)},
             "measures": {"q": _m("Carga média (MWmed)", "Average load (MW avg)", "MWmed", time="mean", digits=0)}, "freq": "D", "rows": rows,
             "meta": _meta(m["source"], m["url"], m["fetched_at"], m.get("stale"), series=[{"id": "carga_energia", "name": "daily load"}],
                           checks=[_check(["Soma dos subsistemas × SIN", "Sum of subsystems vs SIN"], last, round(parts, 1), round(sin, 1) if sin is not None else None, "MWmed")])}]


# ------------------------------------------------------------------ macro

def load_weo(tab: str, args: dict) -> list[dict]:
    ind = args["indicator"]
    d, ing, stale = imfweo.indicator(ind)
    ed = imfweo.edition()
    groups = {"WEOWORLD": ["Mundo", "World"], "ADVEC": ["Economias avançadas", "Advanced economies"], "OEMDC": ["Emergentes e em desenvolvimento", "Emerging and developing"], "EURO": ["Zona do euro", "Euro area"], "EU": ["União Europeia", "European Union"]}
    mem = {}
    for k in d:
        iso = dsetgeo.BY_ISO3.get(k)
        if iso:
            mem[k] = dsetgeo.member(iso)
        elif k in groups:
            mem[k] = {"pt": groups[k][0], "en": groups[k][1], "parent": "AGG"}
    mem = dict(sorted(mem.items(), key=lambda kv: (kv[1]["parent"] != "AGG", kv[1]["en"])))
    lab = imfweo.INDICATORS[ind]
    year = int(ed[-5:-1]) if ed and ed[-5:-1].isdigit() else date.today().year
    return [{"dims": {"country": _dim(*COUNTRY, mem, {"AGG": ["Agregados do FMI", "IMF aggregates"], **dsetgeo.REGIONS}, additive=False)},
             "measures": {"v": _m(lab[0], lab[1], lab[2], time="mean", across="none", digits=1)}, "freq": "A", "forecast": str(year), "rows": [[[k], {"v": s}] for k, s in d.items() if k in mem],
             "meta": _meta("IMF World Economic Outlook", imfweo.PAGE, ing, stale, published=ed, series=[{"id": ind, "name": lab[1]}],
                           notes=[[f"De {year} em diante: estimativas e projeções do FMI ({ed or 'edição não informada'}).", f"From {year} on: IMF estimates and projections ({ed or 'edition not stated'})."]])}]


def parse_bis(msg: dict) -> dict[str, dict[str, float]]:
    """SDMX-JSON (data message) of one flow with the reference area as second series dimension → {area: {period: value}}."""
    body = msg.get("data") or msg
    st = body.get("structure") or (body.get("structures") or [{}])[0]
    dims = st["dimensions"]["series"]
    at = next((i for i, d in enumerate(dims) if d["id"] == "REF_AREA"), None)
    times = [v["id"] for v in st["dimensions"]["observation"][0]["values"]]
    if at is None:
        raise SourceError("BIS", "formato mudou / format changed")
    out = {}
    for key, s in body["dataSets"][0]["series"].items():
        area = dims[at]["values"][int(key.split(":")[at])]["id"]
        obs = {}
        for i, v in (s.get("observations") or {}).items():
            try:
                obs[times[int(i)]] = float(v[0])
            except (TypeError, ValueError, IndexError):
                continue
        if obs:
            out[area] = obs
    if not out:
        raise SourceError("BIS", "sem observações / no observations")
    return out


def load_policy(tab: str, args: dict) -> list[dict]:
    start = date.today().year - 10
    d, ing, stale = cached(f"dset:bis:cbpol:v1:{start}", 43200, lambda: parse_bis(get_json(f"{bis.API}/data/WS_CBPOL/M../all?startPeriod={start}-01&detail=dataonly", bis.SOURCE, timeout=60, headers=bis.DATA_ACCEPT)))
    mem = {}
    for k in sorted(d):
        mem[k] = {"pt": "Zona do euro", "en": "Euro area", "link": "CENB"} if k == "XM" else {**{x: y for x, y in dsetgeo.member(dsetgeo.find(k), k).items() if x != "parent"}, "link": "CENB"}
    return [{"dims": {"economy": _dim("Economia", "Economy", dict(sorted(mem.items(), key=lambda kv: kv[1]["en"])), additive=False)},
             "measures": {"v": _m("Juro básico (% a.a., fim do mês)", "Policy rate (% p.a., end of month)", "%", time="last", across="none", digits=2)}, "freq": "M", "rows": [[[k], {"v": o}] for k, o in d.items()],
             "meta": _meta("BIS (WS_CBPOL)", "https://data.bis.org/topics/CBPOL", ing, stale, series=[{"id": f"WS_CBPOL.M.{k}", "name": v["en"]} for k, v in mem.items()])}]


USMAC = {"CPIAUCSL": ["IPC", "CPI"], "CPILFESL": ["IPC núcleo", "Core CPI"], "PCEPILFE": ["PCE núcleo", "Core PCE"], "UNRATE": ["Desemprego (%)", "Unemployment rate (%)"], "PAYEMS": ["Folha de pagamento (mil)", "Payrolls (thousand)"],
         "INDPRO": ["Produção industrial", "Industrial production"], "RSAFS": ["Vendas no varejo (US$ mi)", "Retail sales (US$ m)"], "HOUST": ["Início de obras (mil)", "Housing starts (thousand)"], "UMCSENT": ["Confiança Michigan", "Michigan sentiment"],
         "M2SL": ["M2 (US$ bi)", "M2 (US$ bn)"], "FEDFUNDS": ["Fed funds (%)", "Fed funds (%)"], "GS10": ["Treasury 10 anos (%)", "10-year Treasury (%)"]}


def load_usmac(tab: str, args: dict) -> list[dict]:
    def one(sid):
        try:
            return macroseries._fred_csv(sid)
        except SourceError as e:
            return e
        finally:
            store.close()
    with ThreadPoolExecutor(max_workers=3) as pool:
        got = dict(zip(USMAC, pool.map(one, USMAC)))
    rows, ings, stale, missing = [], [], False, []
    for sid, r in got.items():
        if isinstance(r, SourceError):
            missing.append(f"{sid}: {r}")
            continue
        ings.append(r[1])
        stale = stale or r[2]
        obs = {d[:7]: v for d, v in r[0] if d >= "2010"}
        yoy = {p: (v / obs[q] - 1) * 100 for p, v in obs.items() if (q := f"{int(p[:4]) - 1}{p[4:]}") in obs and obs[q] > 0 and sid not in ("UNRATE", "FEDFUNDS", "GS10")}
        rows.append([[sid], {"v": obs, "y": yoy}])
    if not rows:
        raise SourceError("FRED", (missing or ["sem dados / no data"])[0])
    return [{"dims": {"series": _dim("Série", "Series", {k: {"pt": USMAC[k][0], "en": USMAC[k][1], "link": f"SERIES FRED:{k}"} for k in USMAC if k in {r[0][0] for r in rows}}, additive=False)},
             "measures": {"v": _m("Nível (unidade da linha)", "Level (row's unit)", ["unidade da linha", "row's unit"], time="mean", across="none", digits=2), "y": _m("Variação em 12 meses (%)", "Change over 12 months (%)", "%", time="last", across="none", digits=1, rule=["nível ÷ nível 12 meses antes − 1", "level ÷ level 12 months earlier − 1"])},
             "freq": "M", "rows": rows, "meta": _meta("FRED (CSV público)", "https://fred.stlouisfed.org/", min(ings), stale, missing=missing, series=[{"id": r[0][0], "name": USMAC[r[0][0]][1]} for r in rows])}]


# ------------------------------------------------------------------ markets and fundamentals

COT_WEEKS = 26
COT_CLASSES = {"noncomm": ["Especuladores (não comerciais)", "Speculators (non-commercial)"], "comm": ["Comerciais", "Commercials"], "nonrept": ["Não reportáveis", "Non-reportable"]}


def parse_cot(rows: list[dict]) -> dict:
    """Legacy COT rows → {code: {name, cat, oi: {date}, <class>: {"l": {date}, "s": {date}}}}."""
    out: dict[str, dict] = {}
    for r in rows:
        d = str(r.get(cotscreen.DATE) or "")[:10]
        it = cotscreen.cot_item(r)
        if len(d) != 10 or not it:
            continue
        c = out.setdefault(it["code"], {"name": it["label"], "cat": it["cat"], "oi": {}, **{k: {"l": {}, "s": {}} for k in COT_CLASSES}})
        oi = cftc._num(r.get("open_interest_all"))
        if oi is not None:
            c["oi"][d] = oi
        for k in COT_CLASSES:
            for side, f in (("l", "long"), ("s", "short")):
                v = cftc._num(r.get(f"{k}_positions_{f}_all"))
                if v is not None:
                    c[k][side][d] = v
    if not out:
        raise SourceError("CFTC", "relatório sem linhas / report without rows")
    return out


def load_cot(tab: str, args: dict) -> list[dict]:
    start = (date.today() - timedelta(days=7 * (COT_WEEKS + 2))).isoformat()
    cols = [*cotscreen._COT_COLS]

    def fetch():
        rows: list[dict] = []
        while True:
            page = cotscreen._query("L", **{"$select": ",".join([cotscreen.DATE, *cols]), "$where": f"{cotscreen.DATE} >= '{start}'", "$order": f"{cotscreen.DATE},cftc_contract_market_code", "$limit": 5000, "$offset": len(rows)})
            rows += page
            if len(page) < 5000:
                return parse_cot(rows)
    d, ing, stale = cached(f"dset:cot:v1:{start[:8]}{int(start[8:]) // 4}", 6 * 3600, fetch)
    rows = []
    for code, c in d.items():
        for k in COT_CLASSES:
            lo, sh = c[k]["l"], c[k]["s"]
            rows.append([[code, k], {"net": {p: lo[p] - sh[p] for p in lo if p in sh}, "l": lo, "s": sh, "oi": c["oi"] if k == "noncomm" else {}, "n2": {p: lo[p] - sh[p] for p in lo if p in sh}, "oi2": c["oi"]}])
    mem = {code: {"pt": c["name"], "en": c["name"], "parent": c["cat"], "link": "COTR"} for code, c in sorted(d.items(), key=lambda kv: -max(kv[1]["oi"].values(), default=0))}
    groups = {k: list(v) for k, v in cotscreen.COT_CATS.items()}
    ms = {"net": _m("Posição líquida (contratos)", "Net position (contracts)", ["contratos", "contracts"], time="last", rule=["compras − vendas", "long − short"]), "l": _m("Compras", "Long", ["contratos", "contracts"], time="last"),
          "s": _m("Vendas", "Short", ["contratos", "contracts"], time="last"), "pct": _m("Líquida ÷ contratos em aberto (%)", "Net ÷ open interest (%)", "%", ratio=("n2", "oi2", 100.0), time="last", digits=1, across="mean"),
          "oi": _m("Contratos em aberto", "Open interest", ["contratos", "contracts"], time="last", rule=["uma vez por contrato (linha dos especuladores)", "once per contract (speculators' row)"])}
    return [{"dims": {"contract": _dim("Contrato", "Contract", mem, groups, additive=False), "cls": _dim("Classe", "Class", _mem(COT_CLASSES), additive=False, single="noncomm")}, "measures": ms, "freq": "W", "rows": rows,
             "meta": _meta("CFTC (COT legado)", cftc.PAGE if hasattr(cftc, "PAGE") else "https://www.cftc.gov/MarketReports/CommitmentsofTraders/index.htm", ing, stale, series=[{"id": "6dca-aqww", "name": "Legacy futures only"}],
                           notes=[["Posições de terça-feira, publicadas na sexta.", "Tuesday positions, published on Friday."]])}]


def load_flowb3(tab: str, args: dict) -> list[dict]:
    d = flow.b3_participation()
    if not d["daily"]:
        raise SourceError("B3", "; ".join(f"{k}: {v}" for k, v in list(d["errors"].items())[:2]) or "sem dados / no data")
    acc: dict[str, dict] = {}
    for day in d["daily"]:
        if day["mtd_start"] and day["since"][8:] == "01" and int(day["date"][8:]) > 3:
            continue  # a first cut-off covering several sessions is not a day
        for k, v in day["by"].items():
            c = acc.setdefault(k, {"net": {}, "buy": {}, "sell": {}})
            for m in c:
                c[m][day["date"]] = v[m]
    mem = {k: {"pt": v[0], "en": v[1], "link": "FLOW"} for k, v in flow.INVESTORS_BY_KEY.items() if k in acc}
    last = max(x["date"] for x in d["daily"])
    net = sum(c["net"].get(last, 0) for c in acc.values())
    return [{"dims": {"investor": _dim("Investidor", "Investor", mem, additive=False)}, "measures": {"net": _m("Saldo (R$ mi)", "Net (BRL m)", "R$ mi", factor=1e-6, digits=1, rule=["compras − vendas", "buys − sells"]),
                                                                                              "buy": _m("Compras (R$ mi)", "Buys (BRL m)", "R$ mi", factor=1e-6, digits=1), "sell": _m("Vendas (R$ mi)", "Sells (BRL m)", "R$ mi", factor=1e-6, digits=1)},
             "freq": "D", "rows": [[[k], c] for k, c in acc.items() if k in mem],
             "meta": _meta("B3 BDI", d["url"], d["ingested_at"], False, missing=[f"{k}: {v}" for k, v in d["errors"].items()], series=[{"id": "SharesInvesVolum", "name": "month-to-date, differenced"}],
                           checks=[_check(["Soma dos saldos de todos os investidores (deve ser ~0)", "Sum of every investor's net (should be ~0)"], last, round(net / 1e6, 3), 0.0, "R$ mi")],
                           notes=[["Diferença entre cortes do acumulado do mês; um corte pode cobrir mais de um pregão.", "Difference between month-to-date cut-offs; a cut-off may cover more than one session."]])}]


ISQ_ISSUERS = {"PETR4": "PETROBRAS", "VALE3": "VALE", "ITUB4": "ITAU UNIBANCO", "BBDC4": "BRADESCO", "BBAS3": "BANCO DO BRASIL", "ABEV3": "AMBEV", "WEGE3": "WEG", "SUZB3": "SUZANO", "GGBR4": "GERDAU", "RENT3": "LOCALIZA", "EQTL3": "EQUATORIAL", "B3SA3": "B3"}
ISQ_STMT = {"DRE": ["Resultado", "Income statement"], "BPA": ["Ativo", "Assets"], "BPP": ["Passivo", "Liabilities"], "DFC_MI": ["Fluxo de caixa", "Cash flow"]}


def load_isq(tab: str, args: dict) -> list[dict]:
    cvm.load_tickers()
    tk = args["issuer"]
    row = store.one("SELECT cd_cvm FROM security WHERE ticker=?", (tk,))
    if not row or not row["cd_cvm"]:
        raise LookupError(f"{tk}: sem código CVM / {tk}: no CVM code")
    d = cvm.periods(row["cd_cvm"], "ITR", args["stmt"], date.today().year, 8, 3)
    scale = {"MIL": 1e-3, "UNIDADE": 1e-6}.get(str(d.get("escala") or "").upper(), 1.0)
    period = lambda k: (lambda x: f"{x[:4]}-Q{(int(x[5:7]) + 2) // 3}")(k.split("|")[2])
    rows, mem = [], {}
    for r in d["rows"]:
        mem[r["code"]] = {"pt": f"{r['code']} {r['label']}", "en": f"{r['code']} {r['label']}", "link": f"{tk} FIN"}
        obs = {period(k): v for k, v in r["values"].items() if v is not None}
        if obs:
            rows.append([[r["code"]], {"v": obs}])
    if not rows:
        raise SourceError("CVM", f"{tk}: sem demonstrações / {tk}: no statements")
    instant = args["stmt"] in ("BPA", "BPP")
    return [{"dims": {"account": _dim("Conta", "Account", mem, additive=False)}, "measures": {"v": _m("R$ milhões", "BRL million", "R$ mi", factor=scale, digits=1, time="last" if instant else "sum", rule=[f"escala da CVM: {d.get('escala')}", f"CVM scale: {d.get('escala')}"])},
             "freq": "Q", "rows": rows, "meta": _meta("CVM (ITR/DFP)", "https://dados.cvm.gov.br/", (d.get("meta") or {}).get("fetched_at"), bool((d.get("meta") or {}).get("stale")), published=d.get("available_at"),
                                                     series=[{"id": f"{k} v{d['col_meta'][k]['versao']}", "name": f"{k.split('|')[2]} · recebido {d['col_meta'][k]['available_at']}" + (" · 4T = DFP − 9M" if d["col_meta"][k]["derived"] else "")} for k in d["columns"]],
                                                     notes=[["4º trimestre de resultado = DFP anual − 9 meses do ITR.", "Fourth quarter of a flow = annual DFP − nine-month ITR."]])}]


# ------------------------------------------------------------------ catalogue

def _t(i: str, pt: str, en: str, rows: str, **kw) -> dict:
    return {"id": i, "label": [pt, en], "rows": rows, **kw}


EXP, IMP, BAL = ("Exportação", "Export"), ("Importação", "Import"), ("Balanço", "Balance")
_PD = ["dados públicos do governo dos EUA (domínio público)", "US government public data (public domain)"]


def _opts(d: dict) -> list:
    return [[k, v] for k, v in d.items()]


def _s(title, category, source, url, freq, about, lag, license_, tabs, load, **kw) -> dict:
    return {"title": title, "category": category, "source": source, "url": url, "freq": freq, "about": about, "lag": lag, "license": license_, "tabs": tabs, "load": load, **kw}


NGTR_M = ["bcfd", "q", "bcm", "usd", "price"]
SPECS: dict[str, dict] = {
    "LNGJ": _s(["Fluxo comercial de GNL dos EUA e balanços", "US LNG Trade Flow (Journey) Analysis and Balances"], "SHIPPING", "EIA", eia_bulk.NG_PAGE, "M",
               ["Exportações de GNL dos EUA por país de destino e terminal, com preço; importações por origem e balanço de gás.", "US LNG exports by destination country and terminal, with price; imports by origin and the gas balance."],
               ["cerca de 2 meses após o mês de referência", "about 2 months after the reference month"], _PD,
               [_t("export", *EXP, "country"), _t("import", *IMP, "country"), _t("balance", *BAL, "item")], load_lngj, link="LINE USLNG", keywords=["LNG", "GNL", "gas"]),
    "NGTR": _s(["Comércio de gás natural dos EUA", "US Natural Gas Trade"], "COMMODITIES", "EIA", eia_bulk.NG_PAGE, "M", ["Gasoduto (Canadá, México) e GNL, volume e preço.", "Pipeline (Canada, Mexico) and LNG, volume and price."],
               ["cerca de 2 meses", "about 2 months"], _PD, [_t("export", *EXP, "country", measures=NGTR_M), _t("import", *IMP, "country", measures=NGTR_M)], load_ngtr, link="LINE USGAS"),
    "NGSTO": _s(["Estoques semanais de gás dos EUA", "US Weekly Natural Gas Storage"], "COMMODITIES", "EIA", eia_bulk.NG_PAGE, "W", ["Gás em estoque por região, variação e média de 5 anos.", "Working gas by region, change and 5-year average."],
                ["quinta-feira seguinte à semana", "Thursday after the week"], _PD, [_t("data", "Dados", "Data", "region")], load_ngsto, link="GLCO"),
    "CRDF": _s(["Petróleo dos EUA por destino e origem", "US Crude by Destination and Origin"], "SHIPPING", "EIA", eia_bulk.XLS_PAGE, "M", ["Exportações por destino e importações por origem de petróleo bruto.", "Crude oil exports by destination and imports by origin."],
               ["cerca de 2 meses", "about 2 months"], _PD, [_t("export", *EXP, "country"), _t("import", *IMP, "country")], load_crdf, link="LINE USCRUDE"),
    "PADD": _s(["Movimentos de petróleo entre PADDs", "Petroleum Movements between PADDs"], "COMMODITIES", "EIA", eia_bulk.XLS_PAGE, "M", ["Duto, navio, barcaça e trem entre os cinco distritos dos EUA.", "Pipeline, tanker, barge and rail between the five US districts."],
               ["cerca de 2 meses", "about 2 months"], _PD, [_t("data", "Dados", "Data", "frm")], load_padd, link="LINE PADD",
               args=[{"id": "product", "label": ["Produto", "Product"], "default": "ALL", "options": [["ALL", ["Petróleo e derivados", "Crude and products"]], ["CRU", ["Petróleo bruto", "Crude oil"]], ["PRO", ["Derivados", "Products"]]]}]),
    "OILINV": _s(["Estoques de petróleo e derivados dos EUA", "US Petroleum Inventories"], "COMMODITIES", "EIA", "https://www.eia.gov/petroleum/supply/weekly/", "W", ["Estoques semanais (WPSR) por produto.", "Weekly stocks (WPSR) by product."],
                 ["quarta-feira seguinte à semana", "Wednesday after the week"], _PD, [_t("data", "Dados", "Data", "product")], load_oilinv, link="GLCO"),
    "JODIOIL": _s(["Petróleo mundial (JODI)", "World Oil (JODI)"], "COMMODITIES", "JODI", jodi.PAGE, "M", ["Produção, comércio, refino e estoques declarados por mais de 90 países.", "Production, trade, refinery intake and stocks reported by over 90 countries."],
                  ["cerca de 2 meses", "about 2 months"], ["livre com citação (JODI)", "free with attribution (JODI)"],
                  [_t("export", *EXP, "country", set={"flow": "TOTEXPSB"}), _t("import", *IMP, "country", set={"flow": "TOTIMPSB"}), _t("balance", *BAL, "flow"), _t("stocks", "Estoques", "Stocks", "country", set={"flow": "CLOSTLV"})], load_jodioil, link="LINE CRUDE",
                  args=[{"id": "years", "label": ["Histórico", "History"], "default": "2", "options": [["2", ["2 anos", "2 years"]], ["4", ["4 anos", "4 years"]], ["6", ["6 anos", "6 years"]]]}]),
    "JODIGAS": _s(["Gás mundial (JODI)", "World Gas (JODI)"], "COMMODITIES", "JODI", jodi.PAGE, "M", ["GNL e gás por país; o arquivo público parou em abril de 2025.", "LNG and gas by country; the public file stopped in April 2025."], ["parado em 2025-04", "stopped at 2025-04"],
                  ["livre com citação (JODI)", "free with attribution (JODI)"], [_t("export", *EXP, "country", set={"flow": "EXPLNG"}), _t("import", *IMP, "country", set={"flow": "IMPLNG"}), _t("balance", *BAL, "flow")], load_jodigas, link="LINE LNG"),
    "EULNG": _s(["Importações de gás da Europa por origem", "European Gas Imports by Origin"], "COMMODITIES", "Eurostat", estatgas.PAGE.format(ds="nrg_ti_gasm"), "M", ["GNL ou gás total: país importador × país de origem.", "LNG or all gas: importer × country of origin."],
                ["2 a 3 meses", "2 to 3 months"], ["reutilização livre com citação (Eurostat)", "free reuse with attribution (Eurostat)"], [_t("import", *IMP, "partner")], load_eulng, link="LINE EULNG",
                args=[{"id": "siec", "label": ["Produto", "Product"], "default": "G3200", "options": [["G3200", ["GNL", "LNG"]], ["G3000", ["Gás natural total", "All natural gas"]]]}]),
    "EUSTO": _s(["Estoques de gás da Europa", "European Gas Stocks"], "COMMODITIES", "Eurostat", estatgas.PAGE.format(ds="nrg_stk_gasm"), "M", ["Estoque final em território nacional.", "Closing stock on national territory."], ["1 a 2 meses", "1 to 2 months"],
                ["reutilização livre com citação (Eurostat)", "free reuse with attribution (Eurostat)"], [_t("data", "Dados", "Data", "country")], load_eusto, link="LINE EUSTOR"),
    "EUGAS": _s(["Fluxos diários de gás na Europa", "European Daily Gas Flows"], "COMMODITIES", "ENTSOG", entsog.PAGE, "D", ["Fluxos físicos líquidos entre regiões ou hubs, últimos 31 dias-gás.", "Net physical flows between regions or hubs, last 31 gas days."],
                ["1 a 2 dias (provisório)", "1 to 2 days (provisional)"], ["uso livre com citação (ENTSOG TP)", "free use with attribution (ENTSOG TP)"], [_t("data", "Dados", "Data", "edge")], load_eugas, link="LINE EUGAS",
                args=[{"id": "page", "label": ["Recorte", "Cut"], "default": "EUGAS", "options": [["EUGAS", ["Regiões", "Regions"]], ["EUHUBS", ["Hubs", "Hubs"]]]}]),
    "GRAINS": _s(["Balanço mundial de grãos", "World Grain Balances"], "COMMODITIES", "USDA FAS", usda_psd.PAGE, "A", ["Produção, comércio, consumo e estoques por país e ano-safra.", "Production, trade, use and stocks by country and marketing year."], ["mensal, com o WASDE", "monthly, with WASDE"], _PD,
                 [_t("export", *EXP, "country", set={"attr": "088"}), _t("import", *IMP, "country", set={"attr": "057"}), _t("balance", *BAL, "attr")], _psd("grains"), link="LINE CORN"),
    "OILSEEDS": _s(["Balanço mundial de oleaginosas", "World Oilseed Balances"], "COMMODITIES", "USDA FAS", usda_psd.PAGE, "A", ["Soja, farelo, óleos: oferta e demanda por país.", "Soybeans, meal, oils: supply and demand by country."], ["mensal, com o WASDE", "monthly, with WASDE"], _PD,
                   [_t("export", *EXP, "country", set={"attr": "088"}), _t("import", *IMP, "country", set={"attr": "057"}), _t("balance", *BAL, "attr")], _psd("oilseeds"), link="LINE SOY"),
    "PINK": _s(["Preços de commodities (Banco Mundial)", "Commodity Prices (World Bank)"], "COMMODITIES", "World Bank", wbpink.PAGE, "M", ["Cerca de 70 preços médios mensais desde 2000.", "About 70 monthly average prices since 2000."], ["início do mês seguinte", "early next month"],
               ["CC BY 4.0 (Banco Mundial)", "CC BY 4.0 (World Bank)"], [_t("data", "Dados", "Data", "commodity")], load_pink, link="GLCO"),
    "COMEX": _s(["Comércio exterior do Brasil por país", "Brazil Foreign Trade by Country"], "SHIPPING", "Comex Stat", comexdest.PAGE, "M", ["Exportação e importação por país parceiro, por posição SH4.", "Exports and imports by partner country, by HS4 heading."], ["primeiros dias do mês seguinte", "first days of the next month"],
                ["dados abertos MDIC", "MDIC open data"], [_t("export", *EXP, "country"), _t("import", *IMP, "country"), _t("balance", *BAL, "country")], load_comex, link="LINE BRAG",
                args=[{"id": "heading", "label": ["Produto (SH4)", "Product (HS4)"], "default": "1201", "options": [[k, [f"{k} {v[0]}", f"{k} {v[1]}"]] for k, v in COMEX_HEADINGS.items()]}]),
    "COMTR": _s(["Comércio mundial de commodities (ONU)", "World Commodity Trade (UN)"], "SHIPPING", "UN Comtrade", comtrade.PAGE, "A", ["Importações dos grandes compradores por origem, 3 anos.", "Imports of the large buyers by origin, 3 years."], ["anual, 3 a 12 meses", "annual, 3 to 12 months"],
                ["uso com citação (UN Comtrade, prévia pública)", "use with attribution (UN Comtrade public preview)"], [_t("import", *IMP, "partner"), _t("export", "Importadores", "Importers", "importer")], load_comtr, link="LINE CRUDE",
                args=[{"id": "product", "label": ["Produto", "Product"], "default": "CRUDE", "options": _opts(COMTR)}]),
    "PORTQ": _s(["Movimento portuário por país", "Port Activity by Country"], "SHIPPING", "IMF PortWatch", krns.PW_URL, "M", ["Escalas e toneladas estimadas por tipo de navio.", "Port calls and estimated tonnes by vessel type."], ["cerca de uma semana", "about a week"],
                ["uso com citação (FMI PortWatch)", "use with attribution (IMF PortWatch)"], [_t("data", "Dados", "Data", "country")], load_portq, link="KRNS",
                args=[{"id": "what", "label": ["Medida", "Measure"], "default": "portcalls", "options": _opts(PORT_WHAT)}]),
    "CHOKE": _s(["Travessias em estreitos e canais", "Chokepoint Transits"], "SHIPPING", "IMF PortWatch", krns.PW_URL, "M", ["Navios e capacidade por passagem e tipo.", "Ships and capacity by chokepoint and type."], ["cerca de uma semana", "about a week"], ["uso com citação (FMI PortWatch)", "use with attribution (IMF PortWatch)"],
                [_t("data", "Dados", "Data", "choke")], load_choke, link="LINE CHOKE"),
    "GSCPI": _s(["Pressão nas cadeias globais (GSCPI)", "Global Supply Chain Pressure (GSCPI)"], "SUPPLY", "NY Fed", gscpi.PAGE, "M", ["Índice do Fed de Nova York.", "New York Fed index."], ["início do mês seguinte", "early next month"], ["uso com citação (NY Fed)", "use with attribution (NY Fed)"],
                [_t("data", "Dados", "Data", "index")], load_gscpi),
    "EUPOW": _s(["Preços de energia elétrica na Europa", "European Power Prices"], "COMMODITIES", "energy-charts.info", energycharts.PAGE, "D", ["Preço do dia seguinte por zona, 12 meses.", "Day-ahead price by bidding zone, 12 months."], ["no mesmo dia", "same day"], ["CC BY 4.0", "CC BY 4.0"],
                [_t("data", "Dados", "Data", "zone")], load_eupow, link="LINE EUPOWER"),
    "CARBON": _s(["Leilões de permissões de carbono (EUA)", "EU Carbon Allowance Auctions (EUA)"], "ESG", "EEX", eexeua.PAGE, "D", ["Preço, volume e cobertura dos leilões primários do EU ETS.", "Price, volume and cover of the EU ETS primary auctions."], ["no dia do leilão", "on the auction day"],
                 ["relatório público da EEX, uso pessoal", "EEX public report, personal use"], [_t("data", "Dados", "Data", "auction")], load_carbon, link="COMM EUA"),
    "ANPFUEL": _s(["Preços de combustíveis no Brasil", "Brazil Pump Prices"], "CONSUMER", "ANP", "https://www.gov.br/anp/", "W", ["Média semanal por estado e combustível.", "Weekly average by state and fuel."], ["cerca de uma semana", "about a week"], ["dados abertos ANP", "ANP open data"],
                  [_t("data", "Dados", "Data", "product")], load_anp, link="ALT ANP"),
    "ONSLOAD": _s(["Carga elétrica do Brasil", "Brazil Power Load"], "CONSUMER", "ONS", "https://dados.ons.org.br/", "D", ["Carga média diária por subsistema.", "Daily average load by subsystem."], ["1 a 2 dias", "1 to 2 days"], ["CC BY 4.0 (ONS)", "CC BY 4.0 (ONS)"],
                  [_t("data", "Dados", "Data", "sub")], load_onsload, link="ALT"),
    "WEO": _s(["Perspectivas econômicas do FMI (WEO)", "IMF World Economic Outlook"], "MACRO", "IMF", imfweo.PAGE, "A", ["PIB, inflação, dívida e outros por país, com projeções.", "GDP, inflation, debt and others by country, with projections."], ["abril e outubro", "April and October"], ["uso com citação (FMI)", "use with attribution (IMF)"],
              [_t("data", "Dados", "Data", "country")], load_weo, link="ECST", args=[{"id": "indicator", "label": ["Indicador", "Indicator"], "default": "NGDP_RPCH", "options": [[k, [v[0], v[1]]] for k, v in imfweo.INDICATORS.items()]}]),
    "POLICY": _s(["Taxas de política monetária", "Monetary Policy Rates"], "MACRO", "BIS", "https://data.bis.org/topics/CBPOL", "M", ["Juro básico de cerca de 50 bancos centrais, fim do mês.", "Policy rate of about 50 central banks, end of month."], ["cerca de 1 mês", "about 1 month"],
                 ["uso livre com citação (BIS)", "free use with attribution (BIS)"], [_t("data", "Dados", "Data", "economy")], load_policy, link="CENB"),
    "USMAC": _s(["Macro dos EUA (FRED)", "US Macro (FRED)"], "MACRO", "FRED", "https://fred.stlouisfed.org/", "M", ["Doze séries mensais: inflação, emprego, atividade, moeda e juros.", "Twelve monthly series: inflation, jobs, activity, money and rates."], ["conforme a série", "varies by series"],
                ["FRED: uso com citação da fonte", "FRED: use with attribution"], [_t("data", "Dados", "Data", "series")], load_usmac, link="ECON"),
    "COT": _s(["Posições em futuros (CFTC)", "Futures Positioning (CFTC)"], "MARKETS", "CFTC", "https://www.cftc.gov/MarketReports/CommitmentsofTraders/index.htm", "W", ["Todos os contratos do relatório legado, 26 semanas.", "Every contract of the legacy report, 26 weeks."], ["terça publicada na sexta", "Tuesday, published Friday"], _PD,
              [_t("data", "Dados", "Data", "contract")], load_cot, link="COTR"),
    "FLOWB3": _s(["Fluxo por tipo de investidor na B3", "B3 Flow by Investor Type"], "MARKETS", "B3", "https://arquivos.b3.com.br/bdi/", "D", ["Compras, vendas e saldo à vista por investidor.", "Cash buys, sells and net by investor."], ["cerca de 2 pregões", "about 2 sessions"], ["boletim público da B3, uso pessoal", "B3 public bulletin, personal use"],
                 [_t("data", "Dados", "Data", "investor")], load_flowb3, link="FLOW"),
    "ISQ": _s(["Demonstrações trimestrais (CVM)", "Quarterly Statements (CVM)"], "FUNDAMENTALS", "CVM", "https://dados.cvm.gov.br/", "Q", ["Contas consolidadas do ITR/DFP, 8 trimestres, por emissor. A primeira abertura baixa os arquivos anuais da CVM.", "Consolidated ITR/DFP accounts, 8 quarters, by issuer. The first opening downloads the CVM yearly files."],
              ["45 dias após o trimestre", "45 days after the quarter"], ["dados abertos CVM", "CVM open data"], [_t("data", "Dados", "Data", "account")], load_isq,
              args=[{"id": "issuer", "label": ["Emissor", "Issuer"], "default": "PETR4", "options": [[k, [f"{k} {v}", f"{k} {v}"]] for k, v in ISQ_ISSUERS.items()]},
                    {"id": "stmt", "label": ["Demonstração", "Statement"], "default": "DRE", "options": _opts(ISQ_STMT)}]),
}
