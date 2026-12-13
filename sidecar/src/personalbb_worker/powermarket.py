"""ELXN: electricity markets — Brazilian prices and system, spark spreads, US hubs, outages and generation cost.

Sources (keyless): CCEE hourly PLD, ONS open data (load and generation by source, reservoirs, marginal cost, thermal
variable cost CVU, load interruptions), EIA wholesale ICE hub prices and Henry Hub, NRC reactor status,
energy-charts day-ahead (Germany), TTF front-month (Yahoo), EEX EUA auctions, IRENA LCOE via Our World in Data.

Spark spreads (computed, gross):
  Brazil   PLD − CVU of each gas-fired plant (R$/MWh). CVU already holds fuel and variable O&M.
  US       hub peak price − heat rate × Henry Hub (default 7.0 MMBtu/MWh, a combined-cycle assumption).
  Germany  day-ahead − TTF/0.50 − (0.202/0.50)·EUA (clean spark, 50 % efficiency, 0.202 tCO2 per MWh of gas).

Hourly day-ahead prices by hub (sources/isoprices.py: CAISO, MISO, ISO-NE, NYISO, Europe, PJM with a test key; PLD for
Brazil). Volatility (VOLT): annualised standard deviation of daily log returns of peak hub prices, PLD, the German
day-ahead and fuel prices (sessions with a price at or below zero are left out of the log returns; PLD has a floor).
Generation cost (LCOE calculator): LCOE = (capex·CRF + fixed O&M) / (CF·8.76) + variable O&M + heat rate·(fuel price
+ emission factor·carbon price); CRF = r(1+r)^n / ((1+r)^n − 1). Default costs: NREL Annual Technology Baseline.
ROUTES_GET: /api/elxn/br, /spark, /us, /outages, /lcoe, /iso, /vol, /lcoecalc."""

import math
from datetime import date, timedelta

from . import energymath as m
from .sources import energyfeeds as feeds
from .sources import isoprices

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


# ------------------------------------------------------------------ hourly day-ahead prices by hub

PEAK_HOURS = range(7, 23)  # hour ending 7..22, the usual on-peak block of the US markets (every day of the week here)


def day_stats(hours: list) -> dict:
    """Average, on-peak, off-peak, minimum, maximum and the hour of each extreme of one day of 24 values."""
    have = [(h, v) for h, v in enumerate(hours, 1) if v is not None]
    if not have:
        return {"avg": None, "peak": None, "off_peak": None, "min": None, "max": None, "min_hour": None, "max_hour": None}
    lo, hi = min(have, key=lambda x: x[1]), max(have, key=lambda x: x[1])
    return {"avg": _mean(v for _, v in have), "peak": _mean(v for h, v in have if h in PEAK_HOURS),
            "off_peak": _mean(v for h, v in have if h not in PEAK_HOURS), "min": lo[1], "max": hi[1],
            "min_hour": lo[0], "max_hour": hi[0]}


def _day_arg(q, default_back: int = 1) -> str:
    raw = str(q.get("day") or "").strip()
    if not raw:
        return (date.today() - timedelta(days=default_back)).isoformat()
    try:
        d = date.fromisoformat(raw)
    except ValueError:
        raise ValueError("day: AAAA-MM-DD / YYYY-MM-DD") from None
    if not date(2018, 1, 1) <= d <= date.today() + timedelta(days=1):
        raise ValueError("day: entre 2018-01-01 e amanhã / between 2018-01-01 and tomorrow")
    return d.isoformat()


def _br_hours(day: str, errors: list) -> tuple[dict, str | None, bool]:
    got = feeds.attempt(errors, feeds.ccee_month, day[:7].replace("-", ""))
    if not got or day not in got[0]:
        return {}, None, False
    by_sub = got[0][day]
    return {sub: list(by_sub[sub]) for sub, _, _ in SUBS if sub in by_sub}, got[1], got[2]


def h_iso(q):
    op = str(q.get("op") or "ALL").upper()
    ops = [*isoprices.OPERATORS, "BR"]
    if op != "ALL" and op not in ops:
        raise ValueError(f"op: ALL {' '.join(ops)}")
    day = _day_arg(q)
    errors: list = []
    groups, stamps, stale = [], [], False
    for code in ([op] if op != "ALL" else ops):
        if code == "BR":
            data, ingested, old = _br_hours(day, errors)
            meta = {"source": "CCEE (PLD)", "page": "https://dadosabertos.ccee.org.br/dataset/pld_horario", "tz": "Brasília", "unit": "R$/MWh"}
            names = {sub: (pt, en) for sub, pt, en in SUBS}
            failed = [] if data else ["CCEE: sem PLD para o dia / no PLD for the day"]
        else:
            data, ingested, old, failed = isoprices.day(code, day)
            meta = isoprices.OPERATORS[code]
            names = {hub: (pt, en) for hub, (_, pt, en) in isoprices.HUBS[code].items()}
        errors.extend(failed)
        hubs = [{"id": hub, "name_pt": names[hub][0], "name_en": names[hub][1], "hours": [None if v is None else round(v, 2) for v in values],
                 **day_stats(values)} for hub, values in data.items() if hub in names]
        groups.append({"op": code, "source": meta["source"], "url": meta["page"], "tz": meta["tz"], "unit": meta["unit"], "hubs": hubs,
                       "error": failed[0] if failed and not hubs else None})
        if ingested:
            stamps.append(ingested)
        stale = stale or old
    if not any(g["hubs"] for g in groups):
        raise feeds.SourceError("ISO", "; ".join(errors) or "sem preços / no prices")
    return {"day": day, "groups": groups, "errors": errors,
            **feeds.prov("CAISO · MISO · ISO-NE · NYISO · energy-charts · CCEE", "https://www.energy-charts.info/", min(stamps, default=None), stale)}


# ------------------------------------------------------------------ volatility (VOLT)

WINDOWS = (30, 90, 250)


def returns(obs: dict) -> list[tuple[str, float]]:
    """Daily log returns between consecutive observations; pairs with a price ≤ 0 are skipped (power can be negative)."""
    rows = m.pairs(obs)
    return [(d, math.log(v / prev)) for (_, prev), (d, v) in zip(rows, rows[1:]) if v > 0 and prev > 0]


def stdev(values: list[float]) -> float | None:
    if len(values) < 2:
        return None
    mean = sum(values) / len(values)
    return math.sqrt(sum((v - mean) ** 2 for v in values) / (len(values) - 1))


def vol_block(obs: dict, per_year: int = 252) -> dict:
    """Annualised volatility (%) over the last 30/90/250 returns, its rolling 30-return series, the percentile of the
    latest value in that series and the largest daily move of the last 250 returns."""
    ret = returns(obs)
    out: dict = {f"vol{w}": None for w in WINDOWS}
    out.update(points=[], percentile=None, max_move=None, max_move_date=None, n=len(ret))
    for w in WINDOWS:
        if len(ret) >= w:
            out[f"vol{w}"] = stdev([r for _, r in ret[-w:]]) * math.sqrt(per_year) * 100
    rolling = []
    for i in range(30, len(ret) + 1):
        s = stdev([r for _, r in ret[i - 30:i]])
        rolling.append((ret[i - 1][0], s * math.sqrt(per_year) * 100))
    if rolling:
        last = rolling[-1][1]
        out["percentile"] = sum(1 for _, v in rolling if v <= last) / len(rolling) * 100
        out["points"] = [[d, round(v, 1)] for d, v in rolling[-500:]]
    if ret:
        d, r = max(ret[-250:], key=lambda x: abs(x[1]))
        out.update(max_move=(math.exp(r) - 1) * 100, max_move_date=d)
    return out


def h_vol(q):
    errors: list = []
    series: list = []  # (id, pt, en, group, unit, per_year, {day: price})
    hubs, ingested, stale = _ice(errors)
    for hub, pt, en in feeds.HUBS.values():
        obs = {d: v[0] for d, v in (hubs.get(hub) or {}).items()}
        if obs:
            series.append((hub, pt, en, "power", "US$/MWh", 252, obs))
    pld, when, old = _pld(errors, 14)
    stale = stale or old
    for sub, pt, en in SUBS:
        if pld.get(sub):
            series.append((f"PLD_{sub}", f"PLD {pt}", f"PLD {en}", "power", "R$/MWh", 365, pld[sub]))
    got = feeds.attempt(errors, feeds.dayahead, "DE-LU", 540)
    if got:
        series.append(("DE_DA", "Alemanha (dia seguinte)", "Germany day-ahead", "power", "EUR/MWh", 365, got[0]))
        stale = stale or got[2]
    spot = feeds.attempt(errors, feeds.eia_xls, "pet", "PET_PRI_SPT_S1_D", "2023")
    for key, pt, en, unit in (("RWTC", "Petróleo WTI", "WTI crude", "US$/bbl"), ("RBRTE", "Petróleo Brent", "Brent crude", "US$/bbl")):
        obs = (spot[0].get(key, {}).get("obs") if spot else None) or {}
        if obs:
            series.append((key, pt, en, "fuel", unit, 252, obs))
    henry = _henry(errors)
    if henry:
        series.append(("HH", "Gás Henry Hub", "Henry Hub gas", "fuel", "US$/MMBtu", 252, henry))
    fut = feeds.attempt(errors, feeds.yahoo_bars, ("TTF=F",))
    if fut and fut[0].get("TTF=F"):
        series.append(("TTF", "Gás TTF (1º futuro)", "TTF gas (front month)", "fuel", "EUR/MWh", 252, fut[0]["TTF=F"]))
    rows = []
    for sid, pt, en, group, unit, per_year, obs in series:
        latest = m.pairs(obs)
        if not latest:
            continue
        rows.append({"id": sid, "name_pt": pt, "name_en": en, "group": group, "unit": unit, "last": latest[-1][1], "date": latest[-1][0],
                     "days_per_year": per_year, **vol_block(obs, per_year)})
    if not rows:
        raise feeds.SourceError("EIA · CCEE", "; ".join(errors) or "sem séries / no series")
    return {"rows": rows, "computed": True, "errors": errors,
            **feeds.prov("EIA · ICE · CCEE · energy-charts · Yahoo", feeds.ICE_PAGE, ingested or when, stale)}


# ------------------------------------------------------------------ generation cost calculator

# NREL Annual Technology Baseline 2025 v2.0 (ATBe.csv, read on 2026-12-12): scenario Moderate, case R&D (no tax credit),
# 30-year recovery, default detail of each technology, base year 2025; constant 2023 US$. capex US$/kW, fixed O&M
# US$/kW-year, variable O&M US$/MWh, heat rate MMBtu/MWh. `cf` is ATB's where it gives one; for dispatchable gas and coal
# ATB leaves it to the system, so the value here is an editable assumption (flagged cf_assumed).
ATB_PAGE = "https://atb.nlr.gov/electricity/2025/data"
TECHS: dict[str, dict] = {
    "solar": {"pt": "Solar fotovoltaica (usina)", "en": "Utility-scale solar PV", "capex": 1465, "fom": 23.9, "vom": 0.0, "hr": 0.0, "cf": 26.35, "fuel": None},
    "solar_bess": {"pt": "Solar + bateria", "en": "Solar PV + storage", "capex": 2079, "fom": 56.9, "vom": 0.0, "hr": 0.0, "cf": 27.73, "fuel": None},
    "wind": {"pt": "Eólica em terra", "en": "Land-based wind", "capex": 1872, "fom": 40.7, "vom": 0.0, "hr": 0.0, "cf": 44.1, "fuel": None},
    "offshore": {"pt": "Eólica no mar (fixa)", "en": "Offshore wind (fixed)", "capex": 6058, "fom": 87.0, "vom": 0.0, "hr": 0.0, "cf": 46.38, "fuel": None},
    "hydro": {"pt": "Hidrelétrica (barragem existente)", "en": "Hydropower (existing dam)", "capex": 9780, "fom": 168.0, "vom": 0.0, "hr": 0.0, "cf": 47.0, "fuel": None},
    "geothermal": {"pt": "Geotérmica", "en": "Geothermal", "capex": 8995, "fom": 157.9, "vom": 0.0, "hr": 0.0, "cf": 80.0, "fuel": None},
    "nuclear": {"pt": "Nuclear (grande, 2030)", "en": "Large nuclear (2030)", "capex": 7508, "fom": 143.9, "vom": 2.8, "hr": 10.497, "cf": 93.0, "fuel": "uranium"},
    "ccgt": {"pt": "Gás, ciclo combinado", "en": "Gas combined cycle", "capex": 1354, "fom": 30.2, "vom": 2.0, "hr": 6.1, "cf": 55.0, "fuel": "gas", "cf_assumed": True},
    "ccgt_ccs": {"pt": "Gás, ciclo combinado com captura (95%)", "en": "Gas combined cycle with 95% capture", "capex": 2829, "fom": 64.1, "vom": 4.86,
                 "hr": 6.857, "cf": 55.0, "fuel": "gas", "cf_assumed": True, "capture": 0.95},
    "coal": {"pt": "Carvão (usina nova)", "en": "New coal plant", "capex": 4013, "fom": 88.0, "vom": 9.3, "hr": 8.438, "cf": 50.0, "fuel": "coal", "cf_assumed": True},
    "biomass": {"pt": "Biomassa dedicada", "en": "Dedicated biomass", "capex": 5484, "fom": 174.6, "vom": 5.59, "hr": 13.3, "cf": 60.0, "fuel": "biomass"},
}
# fuel prices, US$/MMBtu: gas is the latest Henry Hub (EIA); the others are editable assumptions (ATB fuel cost per MWh
# divided by the heat rate for uranium and biomass; a round delivered coal price)
FUEL_PRICE = {"uranium": 0.97, "coal": 2.5, "biomass": 5.84}
CO2_PER_MMBTU = {"gas": 0.0531, "coal": 0.0953}  # tCO2 per MMBtu (EPA emission factors)


def crf(rate: float, years: int) -> float:
    return 1 / years if rate == 0 else rate * (1 + rate) ** years / ((1 + rate) ** years - 1)


def lcoe(t: dict, rate: float, life: int, fuel_price: float, carbon: float) -> dict:
    """US$/MWh and its parts (capital, fixed O&M, variable O&M, fuel, carbon)."""
    mwh = t["cf"] / 100 * 8.76  # MWh per kW and year
    capital = t["capex"] * crf(rate, life) / mwh
    fixed = t["fom"] / mwh
    fuel = t["hr"] * fuel_price
    co2 = t["hr"] * CO2_PER_MMBTU.get(t["fuel"] or "", 0.0) * (1 - t.get("capture", 0.0)) * carbon
    parts = {"capital": capital, "fixed": fixed, "variable": t["vom"], "fuel": fuel, "carbon": co2}
    return {**{k: round(v, 2) for k, v in parts.items()}, "lcoe": round(sum(parts.values()), 2)}


def _num_arg(q, name: str, default: float, lo: float, hi: float) -> float:
    raw = str(q.get(name) or "").strip().replace(",", ".")
    if not raw:
        return default
    try:
        v = float(raw)
    except ValueError:
        raise ValueError(f"{name}: número / a number") from None
    if not lo <= v <= hi:
        raise ValueError(f"{name}: {lo} a {hi} / {lo} to {hi}")
    return v


def h_lcoecalc(q):
    errors: list = []
    henry = m.pairs(_henry(errors))
    gas_default = henry[-1][1] if henry else None
    wacc = _num_arg(q, "wacc", 6.0, 0.0, 30.0)
    life = int(_num_arg(q, "life", 30, 1, 80))
    gas = _num_arg(q, "gas", gas_default if gas_default is not None else 3.0, 0.0, 100.0)
    coal = _num_arg(q, "coal", FUEL_PRICE["coal"], 0.0, 100.0)
    carbon = _num_arg(q, "co2", 0.0, 0.0, 1000.0)
    tech = str(q.get("tech") or "").strip().lower()
    if tech and tech not in TECHS:
        raise ValueError(f"tech: {' '.join(TECHS)}")
    prices = {**FUEL_PRICE, "gas": gas, "coal": coal}
    rows = []
    for key, base in TECHS.items():
        t = dict(base)
        if key == tech:  # overrides apply to the chosen technology only
            t["capex"] = _num_arg(q, "capex", t["capex"], 0, 100000)
            t["fom"] = _num_arg(q, "fom", t["fom"], 0, 10000)
            t["vom"] = _num_arg(q, "vom", t["vom"], 0, 10000)
            t["hr"] = _num_arg(q, "hr", t["hr"], 0, 30)
            t["cf"] = _num_arg(q, "cf", t["cf"], 0.1, 100)
        fuel = prices.get(t["fuel"] or "", 0.0)
        rows.append({"id": key, "name_pt": t["pt"], "name_en": t["en"], "capex": t["capex"], "fom": t["fom"], "vom": t["vom"], "hr": t["hr"],
                     "cf": t["cf"], "cf_assumed": bool(t.get("cf_assumed")), "fuel": t["fuel"], "fuel_price": fuel if t["fuel"] else None,
                     **lcoe(t, wacc / 100, life, fuel, carbon)})
    return {"rows": sorted(rows, key=lambda r: r["lcoe"]), "wacc": wacc, "life": life, "gas": gas, "coal": coal, "co2": carbon, "tech": tech or None,
            "gas_date": henry[-1][0] if henry else None, "computed": True, "unit": "US$/MWh", "dollars": 2023, "errors": errors,
            **feeds.prov("NREL ATB 2025 v2.0 (custos) · EIA (Henry Hub)", ATB_PAGE, None, False)}


ROUTES_GET = [
    (r"^/api/elxn/iso$", h_iso),
    (r"^/api/elxn/vol$", h_vol),
    (r"^/api/elxn/lcoecalc$", h_lcoecalc),
    (r"^/api/elxn/br$", h_br),
    (r"^/api/elxn/spark$", h_spark),
    (r"^/api/elxn/us$", h_us),
    (r"^/api/elxn/outages$", h_outages),
    (r"^/api/elxn/lcoe$", h_lcoe),
]
