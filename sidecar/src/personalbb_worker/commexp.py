"""AGEX: which B3-listed companies depend on which commodity (the free counterpart of Bloomberg's CRR / IHC exposure
screens).

Route (public data): GET /api/agex?commodity=&ticker=

The mapping is a hand-written, static table of what each company's business is, from its own public description; it is
not computed and carries no revenue share (the structured CVM filings have no revenue-by-commodity field: SEGM shows the
segment revenue brapi has, FIN the statements). Roles:
  producer   sells the commodity: a higher price raises revenue
  processor  buys it and sells what is made of it: the margin between the two matters, not the level
  consumer   buys it as an input: a higher price raises cost
  volume     earns on tonnes moved, stored or supplied to the crop, more than on the price
The price next to each commodity is the World Bank Pink Sheet monthly average and its 12-month change."""

from . import config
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
    ("PETR4", "Petrobras", {"PETROLEO": P}),
    ("PRIO3", "PRIO", {"PETROLEO": P}),
    ("RECV3", "PetroRecôncavo", {"PETROLEO": P}),
    ("BRAV3", "Brava Energia", {"PETROLEO": P}),
    ("VBBR3", "Vibra Energia", {"PETROLEO": X, "ETANOL": X}),
    ("UGPA3", "Ultrapar", {"PETROLEO": X, "ETANOL": X}),
    ("BRKM5", "Braskem", {"NAFTA": X}),
    ("UNIP6", "Unipar", {"NAFTA": X}),
]


def select(commodity: str | None = None, ticker: str | None = None) -> list[dict]:
    out = []
    for t, name, exposures in COMPANIES:
        if ticker and t != ticker:
            continue
        if commodity and commodity not in exposures:
            continue
        out.append({"ticker": t, "name": name, "exposures": [{"commodity": k, "role": r} for k, r in exposures.items()]})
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


ROUTES_GET = [(r"^/api/agex$", overview)]
ROUTES_POST: list = []
