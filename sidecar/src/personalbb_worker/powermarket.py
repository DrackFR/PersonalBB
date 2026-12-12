"""ELXN: electricity markets — Brazilian prices and system, spark spreads, US hubs, outages and generation cost.

Sources (keyless): CCEE hourly PLD, ONS open data (load and generation by source, reservoirs, marginal cost, thermal
variable cost CVU, load interruptions), EIA wholesale ICE hub prices and Henry Hub, NRC reactor status,
energy-charts day-ahead (Germany), TTF front-month (Yahoo), EEX EUA auctions, IRENA LCOE via Our World in Data.

Spark spreads (computed, gross):
  Brazil   PLD − CVU of each gas-fired plant (R$/MWh). CVU already holds fuel and variable O&M.
  US       hub peak price − heat rate × Henry Hub (default 7.0 MMBtu/MWh, a combined-cycle assumption).
  Germany  day-ahead − TTF/0.50 − (0.202/0.50)·EUA (clean spark, 50 % efficiency, 0.202 tCO2 per MWh of gas).
ROUTES_GET: /api/elxn/br, /spark, /us, /outages, /lcoe."""

from datetime import date, timedelta

from . import energymath as m
from .sources import energyfeeds as feeds

SUBS = (("SE", "Sudeste/Centro-Oeste", "Southeast/Centre-West"), ("S", "Sul", "South"), ("NE", "Nordeste", "Northeast"),
        ("N", "Norte", "North"))
MIX = ("hydro", "thermal", "wind", "solar", "load")
HEAT_RATE = 7.0
EFFICIENCY = 0.50
EMISSION_FACTOR = 0.202  # tCO2 per MWh of gas burnt

# Gas-fired plants of the ONS CVU file (cod_usinaplanejamento), checked against ONS installed capacity by fuel on
# 2026-12-12. A plant missing here is not listed, never guessed.
GAS_PLANTS = frozenset("201 48 63 260 254 211 240 43 97 12 110 54 245 246 715 15 236 90 205 21 212 36 248 46 60 116 239 96 "
                       "249 250 259 251 147 241 223 224 86 4 786 62 47 68 35 58 334 137 238 140 264 209 204 207 203".split())

# EIA AEO2025, "Levelized Costs of New Generation Resources": the values stated in the report's text (US average,
# capacity entering service in 2030, 2024 US$/MWh). The component tables are images, so they are not copied.
AEO = {"report": "EIA Annual Energy Outlook 2025", "entry_year": 2030, "dollars": 2024, "unit": "US$/MWh",
       "url": "https://www.eia.gov/outlooks/aeo/electricity_generation/",
       "rows": [{"name_pt": "Gás natural, ciclo combinado", "name_en": "Natural gas combined cycle", "value": 57},
                {"name_pt": "Eólica em terra", "name_en": "Onshore wind", "value": 27},
                {"name_pt": "Solar fotovoltaica", "name_en": "Solar PV", "value": 29}]}


def daily_average(hours: dict) -> dict:
    """{sub: {day: mean of the published hours}} from {day: {sub: [24]}}."""
    out: dict[str, dict[str, float]] = {}
    for day, by_sub in hours.items():
        for sub, values in by_sub.items():
            have = [v for v in values if v is not None]
            if have:
                out.setdefault(sub, {})[day] = sum(have) / len(have)
    return out


def _pld(errors: list, months: int) -> tuple[dict, str | None, bool]:
    today = date.today()
    hours, when, stale = {}, [], False
    for back in range(months - 1, -1, -1):
        got = feeds.attempt(errors, feeds.ccee_month, m.months_back(back, today).replace("-", ""))
        if got is None:
            continue
        data, ingested, old = got
        hours.update(data)
        if ingested:
            when.append(ingested)
        stale = stale or old
    return daily_average(hours), min(when, default=None), stale


def _months_arg(q, default: int, top: int = 24) -> int:
    try:
        n = int(q.get("months") or default)
    except ValueError:
        raise ValueError("months: número inteiro / an integer") from None
    return max(1, min(n, top))


def _mean(values) -> float | None:
    have = [v for v in values if v is not None]
    return sum(have) / len(have) if have else None


def system_block(balance: dict, ear: dict, cmo: dict) -> list[dict]:
    """Per submarket: 7-day average of load and generation by source, reservoirs (now and one year before) and CMO."""
    out = []
    for sub, pt, en in SUBS:
        row = {"id": sub, "name_pt": pt, "name_en": en, "mix_date": None, "ear": None, "ear_date": None, "ear_year_ago": None, "cmo": None}
        days = balance.get(sub) or {}
        last = sorted(days)[-7:]
        for i, key in enumerate(MIX):
            row[key] = _mean(days[d][i] for d in last)
        if last:
            row["mix_date"] = last[-1]
        res = {d: v.get(sub) for d, v in ear.items() if v.get(sub) is not None}
        if res:
            day = max(res)
            ago = (date.fromisoformat(day) - timedelta(days=365)).isoformat()
            row.update(ear=res[day], ear_date=day, ear_year_ago=next((res[d] for d in sorted(res, reverse=True) if d <= ago), None))
        price = {d: v.get(sub) for d, v in cmo.items() if v.get(sub) is not None}
        if price:
            row["cmo"] = price[max(price)]
        out.append(row)
    return out


def h_br(q):
    errors: list = []
    pld, ingested, stale = _pld(errors, _months_arg(q, 2, 12))
    balance, ear, cmo = {}, {}, {}
    got = feeds.attempt(errors, feeds.ons_balance, 1)
    if got:
        balance, meta = got
        ingested = ingested or meta["fetched_at"]
        stale = stale or meta["stale"]
    for kind, target in (("ear", ear), ("cmo", cmo)):
        got = feeds.attempt(errors, feeds.ons_table, kind, 2)
        if got:
            target.update(got[0])
            stale = stale or got[1]["stale"]
    prices = []
    for sub, pt, en in SUBS:
        obs = pld.get(sub) or {}
        rows = m.pairs(obs)
        if not rows:
            continue
        month = rows[-1][0][:7]
        prices.append({"id": sub, "name_pt": pt, "name_en": en, "date": rows[-1][0], "last": rows[-1][1],
                       "month": month, "mtd": _mean(v for d, v in rows if d.startswith(month)),
                       "prev_month": _mean(v for d, v in rows if d.startswith(m.months_back(1, date.fromisoformat(rows[-1][0])))),
                       "points": m.points(obs, "", 2)})
    system = system_block(balance, ear, cmo)
    if not prices and not balance:
        raise feeds.SourceError("CCEE · ONS", "; ".join(errors) or "sem dados / no data")
    return {"prices": prices, "system": system, "unit": "R$/MWh", "errors": errors,
            **feeds.prov("CCEE (PLD) · ONS dados abertos", "https://dadosabertos.ccee.org.br/dataset/pld_horario", ingested, stale)}


def br_spark(plants: dict, pld: dict) -> list[dict]:
    """PLD − CVU of every gas plant: on the last PLD day, on the month average, and the share of the last 30 days in
    which the daily PLD paid its variable cost. CVU 0 means not declared and is left blank."""
    out = []
    for code, (name, sub, cvu) in plants.items():
        if code not in GAS_PLANTS:
            continue
        rows = m.pairs(pld.get(sub) or {})
        cost = cvu if cvu and cvu > 0 else None
        last = rows[-1] if rows else None
        month = [v for d, v in rows if last and d[:7] == last[0][:7]]
        recent = [v for _, v in rows[-30:]]
        out.append({"code": code, "name": name, "sub": sub, "cvu": cost,
                    "pld": last[1] if last else None,
                    "spark": last[1] - cost if last and cost is not None else None,
                    "spark_month": _mean(month) - cost if month and cost is not None else None,
                    "days_above": sum(1 for v in recent if v > cost) / len(recent) * 100 if recent and cost is not None else None})
    return sorted(out, key=lambda x: (x["spark"] is None, -(x["spark"] or 0), x["name"]))


def us_spark(hubs: dict, gas: dict, heat_rate: float) -> list[dict]:
    """Hub peak price minus heat_rate × the last Henry Hub price on or before the delivery day."""
    gas_rows = m.pairs(gas)
    keys = [d for d, _ in gas_rows]
    out = []
    for hub, pt, en in feeds.HUBS.values():
        obs = {}
        for day, row in (hubs.get(hub) or {}).items():
            g = m.at_or_before(keys, gas_rows, day)
            if g and (date.fromisoformat(day) - date.fromisoformat(g[0])).days <= 7:
                obs[day] = row[0] - heat_rate * g[1]
        rows = m.pairs(obs)
        if not rows:
            continue
        out.append({"id": hub, "name_pt": pt, "name_en": en, "date": rows[-1][0], "last": rows[-1][1],
                    "avg30": _mean(v for _, v in rows[-30:]), "points": m.points(obs, "", 2)[-250:]})
    return out


def eu_spark(power: dict, ttf: dict, eua: dict) -> dict:
    """German clean spark spread per delivery day; gas and carbon are the last price on or before the day."""
    gas, co2 = m.pairs(ttf), m.pairs(eua)
    gk, ck = [d for d, _ in gas], [d for d, _ in co2]
    out = {}
    for day, price in m.pairs(power):
        g, c = m.at_or_before(gk, gas, day), m.at_or_before(ck, co2, day)
        if g and c:
            out[day] = price - g[1] / EFFICIENCY - EMISSION_FACTOR / EFFICIENCY * c[1]
    return out


def _ice(errors: list) -> tuple[dict, str | None, bool]:
    hubs: dict = {}
    when, stale = [], False
    year = date.today().year
    for y in (year - 1, year):
        got = feeds.attempt(errors, feeds.ice_electric, y)
        if got is None:
            continue
        data, ingested, old = got
        for hub, days in data.items():
            hubs.setdefault(hub, {}).update(days)
        when.append(ingested)
        stale = stale or old
    return hubs, min(when, default=None), stale


def _henry(errors: list) -> dict:
    got = feeds.attempt(errors, feeds.eia_xls, "ng", "NG_PRI_FUT_S1_D", "2019")
    return got[0].get("RNGWHHD", {}).get("obs", {}) if got else {}


def h_spark(q):
    try:
        heat = float(q.get("hr") or HEAT_RATE)
    except ValueError:
        raise ValueError("hr: número (MMBtu/MWh) / a number (MMBtu/MWh)") from None
    if not 5 <= heat <= 15:
        raise ValueError("hr: entre 5 e 15 / between 5 and 15")
    errors: list = []
    pld, ingested, stale = _pld(errors, 2)
    br = {"rows": [], "cvu_start": None, "cvu_end": None}
    got = feeds.attempt(errors, feeds.cvu)
    if got:
        data, when, old = got
        br = {"rows": br_spark(data["plants"], pld), "cvu_start": data["start"], "cvu_end": data["end"]}
        stale, ingested = stale or old, ingested or when
    hubs, _, old = _ice(errors)
    us = us_spark(hubs, _henry(errors), heat)
    stale = stale or old
    eu = None
    power = feeds.attempt(errors, feeds.dayahead, "DE-LU", 180)
    fut = feeds.attempt(errors, feeds.yahoo_bars, ("TTF=F",))
    auctions: dict = {}
    for y in (date.today().year - 1, date.today().year):
        a = feeds.attempt(errors, feeds.eua_auctions, y)
        if a:
            auctions.update({r["date"]: r["price"] for r in a[0] if r.get("price") is not None})
    if power and fut and auctions:
        obs = eu_spark(power[0], fut[0].get("TTF=F", {}), auctions)
        rows = m.pairs(obs)
        if rows:
            eu = {"date": rows[-1][0], "last": rows[-1][1], "avg30": _mean(v for _, v in rows[-30:]), "points": m.points(obs, "", 2),
                  "efficiency": EFFICIENCY, "ef": EMISSION_FACTOR, "unit": "EUR/MWh"}
    if not br["rows"] and not us and not eu:
        raise feeds.SourceError("CCEE · ONS · EIA", "; ".join(errors) or "sem dados / no data")
    return {"br": br, "us": us, "eu": eu, "heat_rate": heat, "computed": True, "errors": errors,
            **feeds.prov("CCEE · ONS (CVU) · EIA · energy-charts · EEX", feeds.CVU_PAGE, ingested, stale)}


def h_us(q):
    errors: list = []
    hubs, ingested, stale = _ice(errors)
    if not hubs:
        raise feeds.SourceError(feeds.EIA, "; ".join(errors) or "sem preços / no prices")
    rows = []
    for hub, pt, en in feeds.HUBS.values():
        obs = {d: v[0] for d, v in (hubs.get(hub) or {}).items()}
        series = m.pairs(obs)
        if not series:
            continue
        last = hubs[hub][series[-1][0]]
        rows.append({"id": hub, "name_pt": pt, "name_en": en, **m.changes(obs), "high": last[1], "low": last[2], "mwh": last[3],
                     "avg30": _mean(v for _, v in series[-30:]), "points": m.points(obs, "", 2)[-250:]})
    return {"rows": rows, "unit": "US$/MWh", "errors": errors, **feeds.prov("EIA · ICE", feeds.ICE_PAGE, ingested, stale)}


def h_outages(q):
    errors: list = []
    when, stale = [], False
    nuclear = br = None
    got = feeds.attempt(errors, feeds.nrc_status)
    if got:
        data, ingested, old = got
        when.append(ingested)
        stale = old
        below = [u for u in data["units"] if u["power"] < 100]
        nuclear = {"date": data["date"], "units": len(data["units"]), "offline": sum(1 for u in data["units"] if u["power"] == 0),
                   "mean_power": _mean(u["power"] for u in data["units"]), "below": below,
                   "history": [[d, v[1], v[2]] for d, v in data["days"].items()]}
    got = feeds.attempt(errors, feeds.interruptions)
    if got:
        data, ingested, old = got
        when.append(ingested)
        stale = stale or old
        br = {"events": data["events"][:150], "total": len(data["events"]), "months": [[k, *v] for k, v in data["months"].items()]}
    if nuclear is None and br is None:
        raise feeds.SourceError("NRC · ONS", "; ".join(errors) or "sem dados / no data")
    return {"nuclear": nuclear, "br": br, "errors": errors,
            **feeds.prov("NRC (reatores dos EUA / US reactors) · ONS (interrupções / interruptions)", feeds.NRC_PAGE, min(when), stale)}


def lcoe_rows(chart: dict) -> dict:
    """IRENA LCOE of the world by technology, US$/kWh → US$/MWh."""
    world = chart["rows"].get("OWID_WRL") or {}
    years = sorted(world, key=int)
    series = []
    for i, name in enumerate(chart["columns"]):
        pts = [[int(y), round(world[y][i] * 1000, 1)] for y in years if i < len(world[y]) and world[y][i] is not None]
        if pts:
            series.append({"name": name, "points": pts, "last": pts[-1][1], "year": pts[-1][0],
                           "change_pct": (pts[-1][1] / pts[0][1] - 1) * 100 if pts[0][1] else None, "from": pts[0][0]})
    return {"series": sorted(series, key=lambda s: s["last"]), "unit": "US$/MWh"}


def h_lcoe(q):
    errors: list = []
    world, meta = None, {"url": None, "fetched_at": None, "stale": False}
    chart = feeds.attempt(errors, feeds.owid_chart, "levelized-cost-of-energy")
    if chart:
        world, meta = lcoe_rows(chart), chart["meta"]
    return {"world": world, "aeo": AEO, "errors": errors,
            **feeds.prov("IRENA (via Our World in Data) · EIA AEO2025", meta["url"], meta["fetched_at"], meta["stale"])}


ROUTES_GET = [
    (r"^/api/elxn/br$", h_br),
    (r"^/api/elxn/spark$", h_spark),
    (r"^/api/elxn/us$", h_us),
    (r"^/api/elxn/outages$", h_outages),
    (r"^/api/elxn/lcoe$", h_lcoe),
]
