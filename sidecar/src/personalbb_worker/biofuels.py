"""BIOM: biofuels — US fuel ethanol and biodiesel, Brazilian ethanol and biodiesel, pump parity.

Sources (keyless): EIA Weekly Petroleum Status Report (ethanol production, stocks, exports and blender input), EIA
Monthly Energy Review (biodiesel and renewable diesel), ANP monthly production of ethanol and biodiesel and ANP pump
prices.

RIN and CBIO prices are not shown: EPA only offers a dashboard and B3's CBIO data is not redistributable.
ROUTES_GET: /api/biom."""

from . import energymath as m
from .energyprices import parity
from .energystats import weekly_row
from .sources import energyfeeds as feeds

SUMMARY = "PET_SUM_SNDW_DCUS_NUS_W"
US_MONTHLY = (("biodiesel", "Produção de biodiesel", "Biodiesel production"),
              ("biodiesel_use", "Consumo de biodiesel", "Biodiesel consumption"),
              ("renewable", "Produção de diesel renovável", "Renewable diesel production"),
              ("renewable_use", "Consumo de diesel renovável", "Renewable diesel consumption"))
WEEKLY = (("W_EPOOXE_YOP_NUS_MBBLD", "mil b/d", "Produção de etanol", "Ethanol production"),
          ("W_EPOOXE_SAE_NUS_MBBL", "mil bbl", "Estoques de etanol", "Ethanol stocks"),
          ("W_EPOOXE_YIR_NUS_MBBLD", "mil b/d", "Etanol misturado (refino/blenders)", "Ethanol blended (refiners/blenders)"),
          ("W_EPOOXE_EEX_NUS-Z00_MBBLD", "mil b/d", "Exportação de etanol", "Ethanol exports"))


def monthly_block(obs: dict, months: int = 48) -> dict | None:
    """Last month, year on year, 12-month sum (and against the 12 months before) and the recent points."""
    rows = m.pairs(obs)
    if not rows:
        return None
    p, v = rows[-1]
    ago = obs.get(f"{int(p[:4]) - 1}{p[4:]}")
    last12, prior = [x for _, x in rows[-12:]], [x for _, x in rows[-24:-12]]
    total = sum(last12) if len(last12) == 12 else None
    return {"month": p, "last": v, "y_pct": (v / ago - 1) * 100 if ago else None, "sum12": total,
            "sum12_pct": (total / sum(prior) - 1) * 100 if total is not None and len(prior) == 12 and sum(prior) else None,
            "points": m.points(obs, m.months_back(months), 1)}


def brazil_ethanol(ethanol: dict) -> dict:
    """Totals per product (m³) and the regional split of the last 12 months."""
    anhydrous = {p: c.get("ANIDRO") for p, c in ethanol.items()}
    hydrous = {p: c.get("HIDRATADO") for p, c in ethanol.items()}
    total = {p: (c.get("ANIDRO") or 0) + (c.get("HIDRATADO") or 0) for p, c in ethanol.items() if "ANIDRO" in c or "HIDRATADO" in c}
    regions: dict[str, float] = {}
    for p in sorted(ethanol)[-12:]:
        for key, v in ethanol[p].items():
            if key.startswith("R:"):
                regions[key[2:]] = regions.get(key[2:], 0.0) + v
    return {"total": monthly_block(total), "anhydrous": monthly_block(anhydrous), "hydrous": monthly_block(hydrous),
            "regions": [{"name": k, "m3_12m": v} for k, v in sorted(regions.items(), key=lambda x: -x[1])]}


def h_biom(q):
    errors: list = []
    weekly, when, stale = [], [], False
    got = feeds.attempt(errors, feeds.eia_xls, "pet", SUMMARY, "2019")
    if got:
        data, ingested, old = got
        when.append(ingested)
        stale = old
        for key, unit, pt, en in WEEKLY:
            if key in data:
                obs = data[key]["obs"]
                weekly.append({"id": key, "unit": unit, "name_pt": pt, "name_en": en, **weekly_row(obs),
                               "points": m.points(obs, m.months_back(36) + "-01", 1)})
    us_monthly = []
    got = feeds.attempt(errors, feeds.mer_biofuels)
    if got:
        data, ingested, old = got
        when.append(ingested)
        stale = stale or old
        for key, pt, en in US_MONTHLY:
            block = monthly_block(data.get(key) or {})
            if block:
                us_monthly.append({"id": key, "name_pt": pt, "name_en": en, "unit": "mil gal", **block})
    br = None
    got = feeds.attempt(errors, feeds.anp_biofuels)
    if got:
        data, ingested, old = got
        when.append(ingested)
        stale = stale or old
        br = {"ethanol": brazil_ethanol(data["ethanol"]), "biodiesel": monthly_block(data["biodiesel"])}
    pumps = feeds.attempt(errors, feeds.anp_pumps)
    ratios, week = [], None
    if pumps:
        weeks = sorted((pumps["cells"].get("ETANOL") or {}))
        if weeks:
            week = weeks[-1]
            ratios = parity(pumps["cells"], week)
    if not weekly and not br and not us_monthly:
        raise feeds.SourceError("EIA · ANP", "; ".join(errors) or "sem dados / no data")
    return {"weekly": weekly, "us_monthly": us_monthly, "br": br, "parity": ratios, "parity_week": week, "errors": errors,
            **feeds.prov("EIA · ANP", feeds.ANP_BIO, min(when, default=None), stale)}


ROUTES_GET = [(r"^/api/biom$", h_biom)]
