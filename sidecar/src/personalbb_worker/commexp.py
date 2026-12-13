"""AGEX: which B3 and US companies depend on which commodity, and how much of their revenue is tied to it.

Routes (public data):
  GET /api/agex?commodity=&ticker=    the exposure map with the commodity's price change
  GET /api/agex/shares?tickers=…      revenue lines and share per commodity of up to 20 companies

The map is a hand-written, static table of what each company's business is, from its own public description. The shares
are not part of it: B3 companies' come from brapi's revenue-sources (the financial statements' segment note, classified
by activity), US companies' (and any other US ticker) from the product lines tagged in their latest SEC annual report
(secsegments). A line that names more than one commodity (grains, oil and gas) counts for each and is marked `shared`;
lines that name none are not attributed; nothing is estimated. Roles:
  producer   sells the commodity: a higher price raises revenue
  processor  buys it and sells what is made of it: the margin between the two matters, not the level
  consumer   buys it as an input: a higher price raises cost
  volume     earns on tonnes moved, stored or supplied to the crop, more than on the price
The price next to each commodity is the World Bank Pink Sheet monthly average and its 12-month change."""

import re

from . import config, secsegments
from .net import SourceError

MAPPED_AS_OF = "2026-12"
ROLES = {"producer": ("Produtor", "Producer"), "processor": ("Processador (margem)", "Processor (margin)"),
         "consumer": ("Consumidor (custo)", "Consumer (cost)"), "volume": ("Volume (logística, insumos)", "Volume (logistics, inputs)")}
# key -> (pt, en, Pink Sheet series or None, AGRI crop or None)
COMMODITIES: dict[str, tuple[str, str, str | None, str | None]] = {
    "SOJA": ("Soja", "Soybeans", "Soybeans", "SOJA"), "MILHO": ("Milho", "Corn", "Maize", "MILHO"),
    "TRIGO": ("Trigo", "Wheat", "Wheat, US HRW", "TRIGO"), "ARROZ": ("Arroz", "Rice", "Rice, Thai 5%", "ARROZ"),
    "ALGODAO": ("Algodão", "Cotton", "Cotton, A Index", "ALGODAO"), "CAFE": ("Café", "Coffee", "Coffee, Arabica", "CAFE"),
    "ACUCAR": ("Açúcar", "Sugar", "Sugar, world", "ACUCAR"), "ETANOL": ("Etanol", "Ethanol", None, "ETANOL"),
    "BOI": ("Boi / carne bovina", "Cattle / beef", "Beef", "BOI"), "FRANGO": ("Frango", "Poultry", "Chicken", "FRANGO"),
    "SUINO": ("Suíno", "Pork", None, "SUINO"), "CEVADA": ("Cevada", "Barley", None, None),  # the Pink Sheet barley series stops in 2020
    "PETROLEO": ("Petróleo", "Crude oil", "Crude oil, Brent", None), "NAFTA": ("Nafta / petroquímicos", "Naphtha / petrochemicals", None, None),
    "MINERIO": ("Minério de ferro", "Iron ore", "Iron ore, cfr spot", None), "ACO": ("Aço", "Steel", None, None),
    "ALUMINIO": ("Alumínio", "Aluminium", "Aluminum", None), "COBRE": ("Cobre", "Copper", "Copper", None),
    "NIQUEL": ("Níquel", "Nickel", "Nickel", None), "OURO": ("Ouro", "Gold", "Gold", None),
    "CELULOSE": ("Celulose / papel", "Pulp / paper", None, None), "FERTILIZANTE": ("Fertilizantes", "Fertilisers", "Urea", None),
    "GAS": ("Gás natural", "Natural gas", "Natural gas, US", None),
}
P, X, C, V = "producer", "processor", "consumer", "volume"
# ticker, name, {commodity: role}
COMPANIES: list[tuple[str, str, dict[str, str]]] = [
    ("SLCE3", "SLC Agrícola", {"SOJA": P, "ALGODAO": P, "MILHO": P, "FERTILIZANTE": C}),
    ("AGRO3", "BrasilAgro", {"SOJA": P, "MILHO": P, "ACUCAR": P, "ALGODAO": P, "FERTILIZANTE": C}),
    ("TTEN3", "3tentos", {"SOJA": X, "MILHO": X, "TRIGO": X, "FERTILIZANTE": V}),
    ("SOJA3", "Boa Safra Sementes", {"SOJA": V}),
    ("SMTO3", "São Martinho", {"ACUCAR": P, "ETANOL": P, "MILHO": X}),
    ("JALL3", "Jalles Machado", {"ACUCAR": P, "ETANOL": P}),
    ("RAIZ55", "Raízen", {"ACUCAR": P, "ETANOL": P, "PETROLEO": X}),
    ("CSAN3", "Cosan", {"ACUCAR": P, "ETANOL": P, "PETROLEO": X}),
    ("BEEF3", "Minerva Foods", {"BOI": X}),
    ("MBRF3", "MBRF (Marfrig + BRF)", {"BOI": X, "FRANGO": P, "SUINO": P, "MILHO": C, "SOJA": C}),
    ("JBSS32", "JBS N.V. (BDR)", {"BOI": X, "FRANGO": P, "SUINO": P, "MILHO": C, "SOJA": C}),
    ("CAML3", "Camil Alimentos", {"ARROZ": X, "ACUCAR": X, "CAFE": X, "TRIGO": X}),
    ("MDIA3", "M. Dias Branco", {"TRIGO": C, "SOJA": C, "ACUCAR": C}),
    ("ABEV3", "Ambev", {"CEVADA": C, "ALUMINIO": C, "ACUCAR": C, "MILHO": C}),
    ("KEPL3", "Kepler Weber", {"SOJA": V, "MILHO": V, "ACO": C}),
    ("RAIL3", "Rumo", {"SOJA": V, "MILHO": V, "ACUCAR": V, "PETROLEO": C}),
    ("HBSA3", "Hidrovias do Brasil", {"SOJA": V, "MILHO": V, "PETROLEO": C}),
    ("FHER3", "Fertilizantes Heringer", {"FERTILIZANTE": X}),
    ("SUZB3", "Suzano", {"CELULOSE": P}),
    ("KLBN11", "Klabin", {"CELULOSE": P}),
    ("VALE3", "Vale", {"MINERIO": P, "COBRE": P, "NIQUEL": P}),
    ("BRAP4", "Bradespar (holding Vale)", {"MINERIO": P}),
    ("CMIN3", "CSN Mineração", {"MINERIO": P}),
    ("CSNA3", "CSN", {"ACO": P, "MINERIO": P}),
    ("GGBR4", "Gerdau", {"ACO": P}),
    ("USIM5", "Usiminas", {"ACO": X, "MINERIO": P}),
    ("CBAV3", "CBA", {"ALUMINIO": P}),
    ("AURA33", "Aura Minerals (BDR)", {"OURO": P, "COBRE": P}),
    ("PETR4", "Petrobras", {"PETROLEO": P, "GAS": P}),
    ("ENEV3", "Eneva", {"GAS": P}),
    ("PRIO3", "PRIO", {"PETROLEO": P}),
    ("RECV3", "PetroRecôncavo", {"PETROLEO": P}),
    ("BRAV3", "Brava Energia", {"PETROLEO": P}),
    ("VBBR3", "Vibra Energia", {"PETROLEO": X, "ETANOL": X}),
    ("UGPA3", "Ultrapar", {"PETROLEO": X, "ETANOL": X}),
    ("BRKM5", "Braskem", {"NAFTA": X}),
    ("UNIP6", "Unipar", {"NAFTA": X}),
]

# US-listed commodity companies (revenue shares come from the product lines of their SEC filings)
US_COMPANIES: list[tuple[str, str, dict[str, str]]] = [
    ("XOM", "Exxon Mobil", {"PETROLEO": P, "GAS": P, "NAFTA": X}),
    ("CVX", "Chevron", {"PETROLEO": P, "GAS": P}),
    ("COP", "ConocoPhillips", {"PETROLEO": P, "GAS": P}),
    ("OXY", "Occidental", {"PETROLEO": P, "GAS": P}),
    ("EOG", "EOG Resources", {"PETROLEO": P, "GAS": P}),
    ("EQT", "EQT", {"GAS": P}),
    ("MPC", "Marathon Petroleum", {"PETROLEO": X}),
    ("VLO", "Valero", {"PETROLEO": X, "ETANOL": P, "MILHO": C}),
    ("FCX", "Freeport-McMoRan", {"COBRE": P, "OURO": P}),
    ("SCCO", "Southern Copper", {"COBRE": P}),
    ("NEM", "Newmont", {"OURO": P, "COBRE": P}),
    ("AA", "Alcoa", {"ALUMINIO": P}),
    ("NUE", "Nucor", {"ACO": P}),
    ("STLD", "Steel Dynamics", {"ACO": P, "ALUMINIO": P}),
    ("ADM", "Archer-Daniels-Midland", {"SOJA": X, "MILHO": X, "ETANOL": P, "TRIGO": X}),
    ("BG", "Bunge", {"SOJA": X, "MILHO": V, "TRIGO": X, "ACUCAR": X}),
    ("TSN", "Tyson Foods", {"BOI": X, "FRANGO": P, "SUINO": X, "MILHO": C, "SOJA": C}),
    ("CF", "CF Industries", {"FERTILIZANTE": P, "GAS": C}),
    ("MOS", "Mosaic", {"FERTILIZANTE": P}),
    ("NTR", "Nutrien", {"FERTILIZANTE": P}),
    ("IP", "International Paper", {"CELULOSE": X}),
]

# brapi revenue activity code -> the commodities its revenue is tied to
ACTIVITY_COMMODITIES: dict[str, tuple] = {
    "agro.grains": ("SOJA", "MILHO", "TRIGO", "ARROZ"), "agro.sugar_ethanol": ("ACUCAR", "ETANOL"), "agro.cotton": ("ALGODAO",),
    "agro.livestock": ("BOI",), "agro.inputs": ("FERTILIZANTE",), "oil_gas.upstream": ("PETROLEO", "GAS"),
    "oil_gas.refining": ("PETROLEO",), "oil_gas.gas_power": ("GAS",), "fuel.distribution": ("PETROLEO", "ETANOL"),
    "fuel.renewables": ("ETANOL",), "mining.iron_ore": ("MINERIO",), "mining.iron_ore_pellets": ("MINERIO",),
    "mining.nickel": ("NIQUEL",), "mining.copper": ("COBRE",), "mining.gold": ("OURO",), "materials.steel": ("ACO",),
    "materials.aluminum": ("ALUMINIO",), "materials.pulp": ("CELULOSE",), "materials.chemicals.petrochemicals": ("NAFTA",),
    "materials.chemicals.fertilizers": ("FERTILIZANTE",), "food_bev.beef": ("BOI",), "food_bev.poultry_pork": ("FRANGO", "SUINO"),
    "food_bev.grain_milling": ("TRIGO", "ARROZ"), "food_bev.coffee": ("CAFE",),
}
# words of a SEC product line -> commodities (English, as filers label them)
LINE_WORDS: list[tuple[str, tuple]] = [
    (r"iron ore|pellets?|ferrous products", ("MINERIO",)), (r"nickel", ("NIQUEL",)), (r"copper", ("COBRE",)),
    (r"gold", ("OURO",)), (r"alumin(?:i)?um|alumina|bauxite", ("ALUMINIO",)), (r"steel", ("ACO",)), (r"pulp", ("CELULOSE",)),
    (r"natural gas|lng|liquefied natural", ("GAS",)),
    (r"crude|oil|refined|gasolines?|distillates?|diesel|petroleum|jet fuel|upstream|refining", ("PETROLEO",)),
    (r"ethanol", ("ETANOL",)), (r"soybeans?|oilseeds?", ("SOJA",)), (r"corn|maize", ("MILHO",)), (r"wheat|milling", ("TRIGO",)),
    (r"sugar", ("ACUCAR",)), (r"cotton", ("ALGODAO",)), (r"coffee", ("CAFE",)), (r"beef|cattle", ("BOI",)),
    (r"chicken|poultry", ("FRANGO",)), (r"pork|hogs?", ("SUINO",)),
    (r"fertilizers?|potash|phosphates?|nitrogen|ammonia|urea|UAN", ("FERTILIZANTE",)),
    (r"petrochemicals?|chemicals?|polyethylene|polymers?", ("NAFTA",)),
]
SHARE_MAX = 20
_B3 = re.compile(r"^[A-Z]{4}\d{1,2}$")


def line_commodities(label: str) -> tuple:
    """The commodities a SEC product line names (first matching group wins for gas before oil; several allowed)."""
    found: list[str] = []
    for words, keys in LINE_WORDS:
        if re.search(rf"\b(?:{words})\b", label, re.I):
            found += [k for k in keys if k not in found]
    if "GAS" in found and re.search(r"\bnatural gas\b", label, re.I) and not re.search(r"\b(?:crude|oil)\b", label, re.I):
        found = [k for k in found if k != "PETROLEO"]
    return tuple(found)


def shares_of(lines: list[dict]) -> dict:
    """{"by_commodity": {key: share}, "covered": share of lines tied to any commodity, "shared": keys counted in a line
    that also names another commodity}. A line without a share is left out (never zero)."""
    by: dict[str, float] = {}
    shared: set[str] = set()
    covered = 0.0
    for line in lines:
        share, keys = line.get("share"), line.get("commodities") or ()
        if share is None or not keys:
            continue
        covered += share
        for k in keys:
            by[k] = by.get(k, 0.0) + share
            if len(keys) > 1:
                shared.add(k)
    return {"by_commodity": {k: round(v, 6) for k, v in sorted(by.items(), key=lambda x: -x[1])},
            "covered": round(covered, 6) if by else None, "shared": sorted(shared)}


def b3_lines(result: dict) -> dict | None:
    """One company of brapi's revenue-sources answer -> its latest fiscal year by activity."""
    years = [y for y in result.get("years") or [] if y.get("activities")]
    if not years:
        return None
    y = max(years, key=lambda r: str(r.get("periodEnd") or r.get("fiscalYear")))
    labels = {s.get("activity"): s.get("activityLabel") for s in y.get("segments") or []}
    lines = [{"label": labels.get(a["activity"]) or a["activity"], "activity": a["activity"], "value": a.get("value"),
              "share": a.get("share"), "commodities": list(ACTIVITY_COMMODITIES.get(a["activity"], ()))}
             for a in y["activities"]]
    url = next((s["source"]["url"] for s in y.get("segments") or [] if (s.get("source") or {}).get("url")), None)
    return {"period_end": y.get("periodEnd"), "fiscal_year": y.get("fiscalYear"), "currency": y.get("currency"),
            "lines": lines, "url": url, "basis": "activities (brapi, from the company's financial statements)"}


def sec_lines(report: dict) -> dict | None:
    """A secsegments.read answer -> revenue lines by product (by segment when the filing has no product breakdown)."""
    view = report["products"] if report["products"]["rows"] else report["segments"]
    if not view["rows"]:
        return None
    lines = [{"label": r["label"], "activity": None, "value": r["value"], "share": r["share"],
              "commodities": list(line_commodities(r["label"]))} for r in view["rows"]]
    return {"period_end": report["period_end"], "fiscal_year": int(report["period_end"][:4]), "currency": report["currency"],
            "lines": lines, "url": report.get("url"), "basis": f"XBRL {report['form']} (SEC)"}


def _fixture_share(ticker: str) -> dict:
    lines = [{"label": "Iron ore", "activity": "mining.iron_ore", "value": 700.0, "share": 0.7, "commodities": ["MINERIO"]},
             {"label": "Other", "activity": "other", "value": 300.0, "share": 0.3, "commodities": []}]
    return {"ticker": ticker, "period_end": "2025-12-31", "fiscal_year": 2025, "currency": "BRL", "lines": lines,
            "url": None, "basis": "fixture", "source": "FIXTURE"}


def shares(q: dict) -> dict:
    """GET /api/agex/shares?tickers=VALE3,XOM → {results: {ticker: revenue lines and share per commodity}, errors}."""
    words = [t.strip().upper().removesuffix(".SA").removesuffix(".US") for t in str(q.get("tickers") or "").split(",")]
    tickers = list(dict.fromkeys(t for t in words if re.match(r"^[A-Z0-9.\-]{1,10}$", t)))[:SHARE_MAX]
    if not tickers:
        raise ValueError("informe tickers=VALE3,XOM / enter tickers=VALE3,XOM")
    results, errors = {}, []
    if config.MODE == "fixtures":
        got = {t: _fixture_share(t) for t in tickers}
        return {"results": {t: {**v, **shares_of(v["lines"])} for t, v in got.items()}, "errors": [], "fixture": True, "max": SHARE_MAX}
    b3 = [t for t in tickers if _B3.match(t)]
    if b3:
        try:
            from .sources import brapi_stocks
            answer = brapi_stocks.revenue_sources(b3)
            for r in answer["results"]:
                symbol = (r.get("requestedSymbol") or r.get("symbol") or "").upper()
                found = b3_lines(r)
                if symbol in b3 and found:
                    results[symbol] = {"ticker": symbol, "source": answer["source"], **found}
        except Exception as e:  # no test/brapi token, or brapi down: the map still shows
            errors.append(f"brapi: {e}")
    for t in (t for t in tickers if not _B3.match(t)):
        try:
            report = secsegments.read(t)
            found = sec_lines(report)
            if found:
                results[t] = {"ticker": t, "source": report["source"], **found}
            else:
                errors.append(f"{t}: o relatório não quebra a receita / the report has no revenue breakdown")
        except (LookupError, SourceError) as e:
            errors.append(f"{t}: {e}")
    for t, v in results.items():
        v.update(shares_of(v["lines"]))
    return {"results": results, "errors": errors, "fixture": False, "max": SHARE_MAX}


def select(commodity: str | None = None, ticker: str | None = None) -> list[dict]:
    out = []
    for t, name, exposures in COMPANIES + US_COMPANIES:
        if ticker and t != ticker:
            continue
        if commodity and commodity not in exposures:
            continue
        out.append({"ticker": t, "name": name, "market": "BR" if _B3.match(t) else "US",
                    "exposures": [{"commodity": k, "role": r} for k, r in exposures.items()]})
    return out


def price_marks(data: dict) -> dict[str, dict]:
    """{commodity: {price, unit, month, change_1y}} from the Pink Sheet (blank when the series is missing)."""
    out = {}
    for key, (_, _, series, _) in COMMODITIES.items():
        obs = (data.get(series) or {}).get("obs") if series else None
        if not obs:
            continue
        month = max(obs)
        before = obs.get(f"{int(month[:4]) - 1}{month[4:]}")
        out[key] = {"series": series, "price": obs[month], "unit": data[series].get("unit"), "month": month,
                    "change_1y": obs[month] / before - 1 if before else None}
    return out


def overview(q: dict) -> dict:
    commodity = (q.get("commodity") or "").upper() or None
    ticker = (q.get("ticker") or "").upper().removesuffix(".SA") or None
    if commodity and commodity not in COMMODITIES:
        raise ValueError(f"commodity: {' '.join(COMMODITIES)}")
    companies = select(commodity, ticker)
    if ticker and not companies:
        raise LookupError(f"{ticker} fora do mapa de exposição / {ticker} is not in the exposure map")
    out: dict = {"companies": companies, "roles": {k: {"pt": v[0], "en": v[1]} for k, v in ROLES.items()},
                 "commodities": [{"key": k, "pt": v[0], "en": v[1], "crop": v[3], "companies": len(select(k))}
                                 for k, v in COMMODITIES.items()],
                 "prices": {}, "as_of": MAPPED_AS_OF, "errors": [], "fixture": config.MODE == "fixtures",
                 "price_source": None}
    if config.MODE == "fixtures":
        return out
    try:
        from .sources import wbpink
        data, ingested, stale = wbpink.monthly()
        out["prices"] = price_marks(data)
        out["price_source"] = {"source": wbpink.SOURCE, "url": wbpink.PAGE, "ingested_at": ingested, "stale": stale}
    except SourceError as e:
        out["errors"].append(f"Banco Mundial / World Bank: {e}")
    return out


ROUTES_GET = [(r"^/api/agex$", overview), (r"^/api/agex/shares$", shares)]
ROUTES_POST: list = []
