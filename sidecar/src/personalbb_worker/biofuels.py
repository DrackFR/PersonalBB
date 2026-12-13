"""BIOM: biofuels — US fuel ethanol and biodiesel, Brazilian ethanol and biodiesel, pump parity.

Sources (keyless): EIA Weekly Petroleum Status Report (ethanol production, stocks, exports and blender input), EIA
Monthly Energy Review (biodiesel and renewable diesel), ANP monthly production of ethanol and biodiesel and ANP pump
prices.

Credits (/credits):
- CBIO, Brazil's RenovaBio carbon credit: daily definitive trades (volume, low/average/high price, value), retirements
  and custody stock from B3's historical series. B3 states the data are its property, for information only: personal use.
- RIN, the US renewable fuel credit: daily settlements of the nearest listed ICE futures (D4 and D6 OPIS, D5 ICE),
  from ICE's public product pages (delayed, personal use). EPA's own RIN price reports are only on a dashboard.
ROUTES_GET: /api/biom, /api/biom/credits."""

from datetime import date


from . import energymath as m
from .energyprices import parity
from .energystats import weekly_row
from .sources import energyfeeds as feeds, energymkts as mkts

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


def cbio_block(trades: dict, retired: dict | None, stock: dict | None) -> dict:
    """Last session, price history, volume-weighted averages by month, retirements and stock of the CBIO."""
    days = sorted(trades)
    avg = {d: trades[d].get("avg") for d in days if trades[d].get("avg") is not None}
    volume = {d: trades[d].get("volume") for d in days if trades[d].get("volume") is not None}
    months: dict = {}
    for d in days:
        row = trades[d]
        v, price = row.get("volume"), row.get("avg")
        if v is None or price is None:
            continue
        cell = months.setdefault(d[:7], [0.0, 0.0, 0])
        cell[0] += v
        cell[1] += v * price
        cell[2] += 1
    year = date.today().year
    ret_year = sum(v for d, v in (retired or {}).items() if d.startswith(str(year)))
    ch = m.changes(avg)
    return {"unit": "R$/CBIO", "price": ch, "last_session": {"date": days[-1], **trades[days[-1]]} if days else None,
            "points": m.thin(m.points(avg, days[0] if days else "2000")), "volume_points": m.thin(m.points(volume, days[0] if days else "2000")),
            "months": [{"month": k, "volume": v[0], "vwap": v[1] / v[0] if v[0] else None, "sessions": v[2]} for k, v in sorted(months.items())],
            "retired_ytd": ret_year if retired else None, "retired_year": year,
            "stock": m.changes(stock)["last"] if stock else None, "stock_date": max(stock) if stock else None}


def h_credits(q):
    errors: list = []
    since = date(date.today().year - 1, 1, 1)
    cbio, when, stale = None, [], False
    got = feeds.attempt(errors, mkts.cbio_trades, since)
    if got:
        trades, ingested, old = got
        when.append(ingested)
        stale = old
        retired = feeds.attempt(errors, mkts.cbio_totals, "retired", since)
        stock = feeds.attempt(errors, mkts.cbio_totals, "stock", since)
        cbio = cbio_block(trades, retired[0] if retired else None, stock[0] if stock else None)
    rins = []
    for sid in ("RIN_D4", "RIN_D5", "RIN_D6"):
        got = feeds.attempt(errors, mkts.ice_series, sid)
        if not got:
            continue
        data, ingested, old = got
        when.append(ingested)
        stale = stale or old
        _, _, pt, en, unit = mkts.ICE_SERIES[sid]
        rins.append({"id": sid, "name_pt": pt, "name_en": en, "unit": unit, "contract": data["contract"], **m.changes(data["history"]),
                     "points": m.thin(m.points(data["history"], f"{date.today().year - 2}-01-01"))})
    if not cbio and not rins:
        raise feeds.SourceError("B3 · ICE", "; ".join(errors) or "sem dados / no data")
    return {"cbio": cbio, "rins": rins, "errors": errors, "computed": True,
            **feeds.prov("B3 (CBIO, dados da B3, uso informativo) · ICE (RIN)", mkts.CBIO_PAGE, min(when), stale)}


ROUTES_GET = [(r"^/api/biom$", h_biom), (r"^/api/biom/credits$", h_credits)]
