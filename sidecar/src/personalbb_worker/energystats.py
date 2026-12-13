"""DOE: energy statistics the market trades on — EIA Weekly Petroleum Status Report, weekly gas storage, rotary rigs,
refinery utilisation (US) and refinery runs (Brazil, ANP).

Each weekly number is compared with the same week of the five previous years (average, minimum, maximum) and each
weekly change with the average change of that week; these are computed here. The market consensus, where there is one,
comes with the weekly releases (/releases: API and EIA petroleum figures and Baker Hughes rig counts, as the TradingView
calendar publishes them).

Also: US LNG cargoes (/lng, DOE/FECM export details: date, terminal, destination, tanker, volume), US natural gas burn
and balance by sector with the STEO forecast (/burn) and world oil and gas statistics by country (/world: JODI; STEO
world balance).

And US refinery incidents by refinery and unit (/outages?days=: US Coast Guard National Response Center reports matched
to the EIA Refinery Capacity Report, plus GDELT refinery-outage headlines); see sources/refinery_events.py.

Sources (keyless): EIA dnav spreadsheets and NG.zip bulk file; ANP open data. Rig counts are Baker Hughes' as
republished monthly by the EIA. ROUTES_GET: /api/doe/petroleum, /series?id=, /gas, /rigs, /refining, /calendar,
/releases, /lng, /burn, /world, /outages."""

import calendar
import re
from datetime import date, timedelta

from . import energymath as m
from .sources import eia_bulk, energyfeeds as feeds, energymkts as mkts, gdelt, jodi, refinery_events

FIRST = "2019"
SUMMARY = "PET_SUM_SNDW_DCUS_NUS_W"
STOCKS = "PET_STOC_WSTK_DCU_NUS_W"
UTIL = "PET_PNP_WIUP_DCU_NUS_W"
UTIL_M = "PET_PNP_UNC_DCU_NUS_M"
STORAGE = "NG_STOR_WKLY_S1_W"
RIGS = "NG_ENR_DRILL_S1_M"

# (EIA key, group, unit, name pt, name en)
WPSR = (
    ("WCESTUS1", "stocks", "mil bbl", "Petróleo bruto (sem SPR)", "Crude oil (excl. SPR)"),
    ("WCSSTUS1", "stocks", "mil bbl", "Reserva estratégica (SPR)", "Strategic reserve (SPR)"),
    ("WGTSTUS1", "stocks", "mil bbl", "Gasolina", "Gasoline"),
    ("WDISTUS1", "stocks", "mil bbl", "Destilados (diesel/aquecimento)", "Distillates"),
    ("WKJSTUS1", "stocks", "mil bbl", "Querosene de aviação", "Jet fuel"),
    ("WRESTUS1", "stocks", "mil bbl", "Óleo combustível", "Residual fuel oil"),
    ("WPRSTUS1", "stocks", "mil bbl", "Propano/propileno", "Propane/propylene"),
    ("W_EPOOXE_SAE_NUS_MBBL", "stocks", "mil bbl", "Etanol", "Fuel ethanol"),
    ("WTESTUS1", "stocks", "mil bbl", "Total petróleo e derivados (sem SPR)", "Total crude and products (excl. SPR)"),
    ("WCRFPUS2", "supply", "mil b/d", "Produção de petróleo", "Crude production"),
    ("WCRIMUS2", "supply", "mil b/d", "Importação de petróleo", "Crude imports"),
    ("WCREXUS2", "supply", "mil b/d", "Exportação de petróleo", "Crude exports"),
    ("WCRNTUS2", "supply", "mil b/d", "Importação líquida de petróleo", "Net crude imports"),
    ("WCRRIUS2", "refining", "mil b/d", "Petróleo processado", "Refiner crude input"),
    ("WPULEUS3", "refining", "%", "Utilização das refinarias", "Refinery utilisation"),
    ("WGFRPUS2", "refining", "mil b/d", "Produção de gasolina", "Gasoline production"),
    ("WDIRPUS2", "refining", "mil b/d", "Produção de destilados", "Distillate production"),
    ("WKJRPUS2", "refining", "mil b/d", "Produção de querosene de aviação", "Jet fuel production"),
    ("WRPUPUS2", "demand", "mil b/d", "Produtos fornecidos (demanda total)", "Products supplied (total demand)"),
    ("WGFUPUS2", "demand", "mil b/d", "Demanda de gasolina", "Gasoline demand"),
    ("WDIUPUS2", "demand", "mil b/d", "Demanda de destilados", "Distillate demand"),
    ("WKJUPUS2", "demand", "mil b/d", "Demanda de querosene de aviação", "Jet fuel demand"),
)

REGIONS = (
    ("NW2_EPG0_SWO_R48_BCF", "Lower 48", "Lower 48"),
    ("NW2_EPG0_SWO_R31_BCF", "Leste", "East"),
    ("NW2_EPG0_SWO_R32_BCF", "Meio-Oeste", "Midwest"),
    ("NW2_EPG0_SWO_R34_BCF", "Montanhas", "Mountain"),
    ("NW2_EPG0_SWO_R35_BCF", "Pacífico", "Pacific"),
    ("NW2_EPG0_SWO_R33_BCF", "Centro-Sul", "South Central"),
    ("NW2_EPG0_SSO_R33_BCF", "Centro-Sul: cavernas de sal", "South Central: salt"),
    ("NW2_EPG0_SNO_R33_BCF", "Centro-Sul: outros", "South Central: nonsalt"),
)

RIG_ROWS = (("E_ERTRR0_XR0_NUS_C", "total", "Total EUA", "US total"), ("E_ERTRRO_XR0_NUS_C", "oil", "Petróleo", "Oil"),
            ("E_ERTRRG_XR0_NUS_C", "gas", "Gás", "Gas"), ("E_ERTRR0_XR0_RUSON_C", "onshore", "Em terra", "Onshore"),
            ("E_ERTRR0_XR0_RUSOF_C", "offshore", "No mar", "Offshore"))

# monthly US gas balance from NG.zip (MMcf)
GAS_TOTALS = (("dry_production", "Produção seca", "Dry production"), ("consumption", "Consumo", "Consumption"),
              ("lng_exports", "Exportação de GNL", "LNG exports"), ("pipe_exports", "Exportação por duto", "Pipeline exports"),
              ("imports", "Importação total", "Total imports"), ("exports", "Exportação total", "Total exports"))


def _tables(errors: list, db: str, *names: str) -> tuple[dict, str | None, bool]:
    """Series of several dnav tables merged; raises only when none could be read."""
    out, when, stale = {}, [], False
    for name in names:
        got = feeds.attempt(errors, feeds.eia_xls, db, name, FIRST)
        if got is None:
            continue
        data, ingested, old = got
        for k, v in data.items():
            out.setdefault(k, v)
        when.append(ingested)
        stale = stale or old
    if not out:
        raise feeds.SourceError(feeds.EIA, "; ".join(errors) or "sem dados / no data")
    return out, min(when), stale


def week_change(obs: dict) -> dict:
    """{day: value − previous observation} when the previous one is one week before."""
    rows = m.pairs(obs)
    out = {}
    for (d0, v0), (d1, v1) in zip(rows, rows[1:]):
        if 4 <= (date.fromisoformat(d1) - date.fromisoformat(d0)).days <= 10:
            out[d1] = v1 - v0
    return out


def weekly_row(obs: dict) -> dict:
    """Last value, weekly and yearly change and the comparison with the same week of the five previous years."""
    ch = m.changes(obs)
    out = {"date": ch["date"], "last": ch["last"], "chg_w": None, "chg_y": ch["y"], "avg5": None, "min5": None, "max5": None,
           "n5": 0, "vs_avg": None, "vs_avg_pct": None, "chg_w_avg5": None, "spark": [v for _, v in m.pairs(obs)[-52:]]}
    if ch["date"] is None:
        return out
    delta = week_change(obs)
    out["chg_w"] = delta.get(ch["date"])
    band = m.band5(obs, ch["date"])
    out.update(avg5=band["avg"], min5=band["min"], max5=band["max"], n5=band["n"])
    if band["avg"] is not None:
        out["vs_avg"] = ch["last"] - band["avg"]
        out["vs_avg_pct"] = (ch["last"] / band["avg"] - 1) * 100 if band["avg"] else None
    out["chg_w_avg5"] = m.band5(delta, ch["date"])["avg"]
    return out


def banded(obs: dict, weeks: int = 104) -> list:
    """[[day, value, avg5, min5, max5]] of the last `weeks` observations."""
    out = []
    for d, v in m.pairs(obs)[-weeks:]:
        b = m.band5(obs, d)
        out.append([d, v, None if b["avg"] is None else round(b["avg"], 2), b["min"], b["max"]])
    return out


def _rows(data: dict, spec) -> list[dict]:
    out = []
    for key, group, unit, pt, en in spec:
        if key in data:
            out.append({"id": key, "group": group, "unit": unit, "name_pt": pt, "name_en": en, **weekly_row(data[key]["obs"])})
    return out


def _latest(rows: list[dict]) -> str | None:
    return max((r["date"] for r in rows if r["date"]), default=None)


def h_petroleum(q):
    errors: list = []
    data, ingested, stale = _tables(errors, "pet", SUMMARY, STOCKS, UTIL)
    rows = _rows(data, WPSR)
    return {"rows": rows, "week": _latest(rows), "errors": errors,
            **feeds.prov("EIA Weekly Petroleum Status Report", "https://www.eia.gov/petroleum/supply/weekly/", ingested, stale)}


def h_series(q):
    sid = (q.get("id") or "").strip().upper()
    gas = {r[0] for r in REGIONS}
    oil = {r[0]: r for r in WPSR}
    errors: list = []
    if sid in gas:
        data, ingested, stale = _tables(errors, "ng", STORAGE)
        _, pt, en = next(r for r in REGIONS if r[0] == sid)
        unit, url = "Bcf", "https://ir.eia.gov/ngs/ngs.html"
    elif sid in oil:
        data, ingested, stale = _tables(errors, "pet", SUMMARY, STOCKS, UTIL)
        _, _, unit, pt, en = oil[sid]
        url = "https://www.eia.gov/petroleum/supply/weekly/"
    else:
        raise ValueError("id: série semanal desconhecida / unknown weekly series")
    if sid not in data:
        raise LookupError(f"{sid}: série sem dados / series without data")
    return {"id": sid, "name_pt": pt, "name_en": en, "unit": unit, "rows": banded(data[sid]["obs"]), "errors": errors,
            **feeds.prov("EIA", url, ingested, stale)}


def _bulk_ng() -> tuple[dict, str, bool]:
    if feeds.fixture_mode():
        months = [f"{y}{mo:02d}" for y in (date.today().year - 1, date.today().year) for mo in range(1, 10)]
        level = {"dry_production": 3.1e6, "consumption": 2.6e6, "lng_exports": 4.3e5, "pipe_exports": 2.8e5,
                 "imports": 2.6e5, "exports": 7.1e5}
        return {"totals": {k: {p: v * (1 + i * 0.004) for i, p in enumerate(months)} for k, v in level.items()},
                "updated": None}, feeds.now_iso(), False
    return eia_bulk.natural_gas()


def gas_balance(totals: dict, months: int = 25) -> list[dict]:
    out = []
    for key, pt, en in GAS_TOTALS:
        obs = totals.get(key) or {}
        rows = m.pairs(obs)
        if not rows:
            continue
        p, v = rows[-1]
        ago = obs.get(f"{int(p[:4]) - 1}{p[4:]}")
        out.append({"id": key, "name_pt": pt, "name_en": en, "unit": "MMcf", "period": f"{p[:4]}-{p[4:6]}", "last": v,
                    "y_pct": (v / ago - 1) * 100 if ago else None,
                    "points": [[f"{k[:4]}-{k[4:6]}", x] for k, x in rows[-months:]]})
    return out


def h_gas(q):
    errors: list = []
    data, ingested, stale = _tables(errors, "ng", STORAGE)
    rows = [{"id": key, "unit": "Bcf", "name_pt": pt, "name_en": en, **weekly_row(data[key]["obs"])}
            for key, pt, en in REGIONS if key in data]
    balance = []
    got = feeds.attempt(errors, _bulk_ng)
    if got:
        balance = gas_balance(got[0]["totals"])
        stale = stale or got[2]
    return {"rows": rows, "week": _latest(rows), "balance": balance, "errors": errors,
            **feeds.prov("EIA (Weekly Natural Gas Storage Report · NG bulk)", "https://ir.eia.gov/ngs/ngs.html", ingested, stale)}


def h_rigs(q):
    errors: list = []
    data, ingested, stale = _tables(errors, "ng", RIGS)
    rows = []
    for key, rid, pt, en in RIG_ROWS:
        if key not in data:
            continue
        obs = data[key]["obs"]
        ch = m.changes(obs)
        series = m.pairs(obs)
        rows.append({"id": rid, "name_pt": pt, "name_en": en, "month": (ch["date"] or "")[:7] or None, "last": ch["last"],
                     "chg_m": ch["last"] - series[-2][1] if len(series) > 1 else None, "chg_y": ch["y"], "y_pct": ch["y_pct"],
                     "points": [[k[:7], v] for k, v in series]})
    return {"rows": rows, "errors": errors,
            **feeds.prov("EIA (contagem Baker Hughes / Baker Hughes count)", feeds.xls_page("ng", RIGS), ingested, stale)}


def refinery_rows(data: dict) -> list[dict]:
    """ANP crude processed per refinery: last month (m³ and thousand b/d), year on year and the 12-month average."""
    out = []
    for name, r in data.items():
        rows = m.pairs(r["obs"])
        if not rows:
            continue
        p, v = rows[-1]
        y, mo = int(p[:4]), int(p[5:7])
        ago = r["obs"].get(f"{y - 1}-{mo:02d}")
        last12 = [x for _, x in rows[-12:]]
        out.append({"name": name, "uf": r["uf"], "month": p, "m3": v, "kbd": m3_to_kbd(v, p),
                    "y_pct": (v / ago - 1) * 100 if ago else None, "avg12_kbd": sum(last12) / len(last12) * 6.28981 / 30.4375 / 1000,
                    "spark": [x for _, x in rows[-36:]]})
    return sorted(out, key=lambda x: -(x["kbd"] or 0))


def m3_to_kbd(volume_m3: float, month: str) -> float:
    """Monthly volume in m³ to thousand barrels per day."""
    days = calendar.monthrange(int(month[:4]), int(month[5:7]))[1]
    return volume_m3 * 6.28981 / days / 1000


def h_refining(q):
    errors: list = []
    us, when, stale = {}, [], False
    got = feeds.attempt(errors, _tables, errors, "pet", UTIL, UTIL_M)
    if got:
        data, ingested, old = got
        when.append(ingested)
        stale = old
        weekly = data.get("WPULEUS3")
        monthly = data.get("MOPUEUS2")
        us = {"weekly": banded(weekly["obs"], 156) if weekly else [],
              "monthly": [[k[:7], v] for k, v in m.pairs(monthly["obs"])] if monthly else [],
              "capacity_kbd": m.changes(data["MOCLEUS2"]["obs"])["last"] if "MOCLEUS2" in data else None,
              "input_kbd": m.changes(data["WGIRIUS2"]["obs"])["last"] if "WGIRIUS2" in data else None}
    br = None
    anp = feeds.attempt(errors, feeds.anp_refining)
    if anp:
        data, ingested, old = anp
        when.append(ingested)
        stale = stale or old
        total: dict[str, float] = {}
        for r in data["refineries"].values():
            for k, v in r["obs"].items():
                total[k] = total.get(k, 0.0) + v
        br = {"refineries": refinery_rows(data["refineries"]), "total": [[k, round(m3_to_kbd(v, k), 1)] for k, v in m.pairs(total)],
              "feed": {kind: [[k, round(m3_to_kbd(v, k), 1)] for k, v in m.pairs(obs)] for kind, obs in data["feed"].items()},
              "url": None if feeds.fixture_mode() else feeds.ANP_PPPD}
    if not us and not br:
        raise feeds.SourceError(feeds.EIA, "; ".join(errors) or "sem dados / no data")
    return {"us": us, "br": br, "errors": errors,
            **feeds.prov("EIA · ANP", "https://www.eia.gov/petroleum/supply/weekly/", min(when), stale)}


def next_weekday(today: date, weekday: int) -> date:
    return today + timedelta(days=(weekday - today.weekday()) % 7)


def releases(today: date) -> list[dict]:
    """The next usual release day of each statistic (rule of the publisher; US holidays can push it a day)."""
    def monthly(day: int) -> date:
        if today.day <= day:
            return today.replace(day=day)
        y, mo = divmod(today.year * 12 + today.month, 12)
        return date(y, mo + 1, day)

    rows = (
        (next_weekday(today, 2), "10:30 ET", "EIA Weekly Petroleum Status Report", "quarta / Wednesday", "petroleum"),
        (next_weekday(today, 3), "10:30 ET", "EIA Weekly Natural Gas Storage Report", "quinta / Thursday", "gas"),
        (next_weekday(today, 4), "13:00 ET", "Baker Hughes Rig Count", "sexta / Friday", "rigs"),
        (monthly(9), "12:00 ET", "EIA Short-Term Energy Outlook", "~2ª terça do mês / ~second Tuesday", "opec"),
        (monthly(13), "—", "OPEC Monthly Oil Market Report", "meados do mês / mid-month", "opec"),
        (monthly(20), "—", "JODI Oil & Gas", "por volta do dia 20 / around the 20th", "opec"),
    )
    return [{"date": d.isoformat(), "time": t, "name": n, "rule": r, "tab": tab, "days": (d - today).days}
            for d, t, n, r, tab in sorted(rows)]


def h_calendar(q):
    today = date.today()
    return {"rows": releases(today), "computed": True,
            **feeds.prov("Regra de publicação de cada órgão / publisher's usual schedule", "https://www.eia.gov/petroleum/supply/weekly/schedule.php", feeds.now_iso(), False)}


# ------------------------------------------------------------------ weekly releases with consensus

GROUP_META = {"api": ("API (boletim semanal, terça)", "API (weekly bulletin, Tuesday)"),
              "eia": ("EIA (semanal)", "EIA (weekly)"),
              "rigs": ("Sondas Baker Hughes (sexta)", "Baker Hughes rigs (Friday)")}


def release_row(wid: str, meta: tuple, obs: dict, today: str) -> dict:
    """Last published figure (with consensus and surprise), the next release and the history of one weekly series."""
    days = sorted(obs)
    done = [d for d in days if obs[d][0] is not None]
    ahead = [d for d in days if d >= today and obs[d][0] is None]
    last = None
    if done:
        d = done[-1]
        actual, consensus, previous = obs[d]
        last = {"date": d, "actual": actual, "consensus": consensus, "previous": previous,
                "surprise": actual - consensus if consensus is not None else None}
    nxt = {"date": ahead[0], "consensus": obs[ahead[0]][1], "previous": obs[ahead[0]][2]} if ahead else None
    return {"id": wid, "name_pt": meta[2], "name_en": meta[3], "unit": meta[4], "last": last, "next": nxt,
            "points": [[d, obs[d][0], obs[d][1]] for d in done[-104:]]}


def h_releases(q):
    data, ingested, stale = mkts.weekly_releases()
    today = date.today().isoformat()
    groups = []
    for gid, (pt, en) in GROUP_META.items():
        rows = [release_row(meta[0], meta, data[meta[0]], today) for meta in mkts.WEEKLY.values() if meta[1] == gid and data.get(meta[0])]
        groups.append({"id": gid, "name_pt": pt, "name_en": en, "rows": rows})
    return {"groups": groups, "errors": [],
            **feeds.prov("Calendário TradingView (API, EIA, Baker Hughes) / TradingView calendar", "https://www.tradingview.com/economic-calendar/",
                         ingested, stale)}


# ------------------------------------------------------------------ US LNG cargoes

MMCF_PER_BCF = 1000


def lng_summary(rows: list[list]) -> dict:
    """Monthly totals, destinations and terminals of the last 12 months of data, and the latest cargoes."""
    cols = {k: i for i, k in enumerate(mkts.LNG_COLS)}
    exports = [r for r in rows if r[cols["activity"]].lower().startswith(("export", "re-export"))]
    if not exports:
        return {"months": [], "countries": [], "terminals": [], "cargoes": [], "last_month": None}
    last_month = max(r[0] for r in exports)[:7]
    y, mo = int(last_month[:4]), int(last_month[5:7])
    cut = f"{y - 1}-{mo:02d}"
    months: dict = {}
    countries: dict = {}
    terminals: dict = {}
    for r in exports:
        month = r[0][:7]
        vol = r[cols["mmcf"]] / MMCF_PER_BCF
        vessel = r[cols["mode"]].lower().startswith("vessel")
        cell = months.setdefault(month, [0.0, 0])
        cell[0] += vol
        cell[1] += 1 if vessel else 0
        if month > cut:
            for table, key in ((countries, r[cols["country"]]), (terminals, r[cols["terminal"]])):
                c = table.setdefault(key or "—", [0.0, 0])
                c[0] += vol
                c[1] += 1 if vessel else 0
    total = sum(v[0] for v in countries.values()) or 1.0

    def ranked(table: dict) -> list:
        return [{"name": k, "bcf": round(v[0], 1), "cargoes": v[1], "share": round(100 * v[0] / total, 1)}
                for k, v in sorted(table.items(), key=lambda kv: -kv[1][0])]

    latest = [{"date": r[0], "terminal": r[cols["terminal"]], "country": r[cols["country"]], "tanker": r[cols["tanker"]] or None,
               "mode": r[cols["mode"]], "company": r[cols["company"]], "bcf": round(r[cols["mmcf"]] / MMCF_PER_BCF, 3)}
              for r in exports if r[cols["mode"]].lower().startswith("vessel")]
    return {"months": [[k, round(v[0], 1), v[1]] for k, v in sorted(months.items())], "countries": ranked(countries),
            "terminals": ranked(terminals), "cargoes": latest[::-1][:400], "last_month": last_month}


def h_lng(q):
    data, ingested, stale = mkts.lng_cargoes(date.today().year - 3)
    return {**lng_summary(data["rows"]), "computed": True, "errors": [],
            **feeds.prov("DOE / FECM Natural Gas Imports and Exports Monthly", data.get("url") or "https://www.energy.gov/hgeo/listings/natural-gas-imports-and-exports-monthly-reports",
                         ingested, stale)}


# ------------------------------------------------------------------ gas burn and balance (STEO)

BURN_ROWS = ("ngtcpus", "ngepcon", "nginx", "ngrcpus", "ngccpus", "nglppus", "ngacpus", "ngexpus_lng", "ngexpus_pipe", "ngprpus")


def balance_row(code: str, series: dict, forecast_from: str | None) -> dict | None:
    """Last historical month of one STEO series, its change on a year, and the history plus forecast."""
    obs = series.get(code)
    if not obs:
        return None
    months = sorted(obs)
    hist = [k for k in months if not forecast_from or k < forecast_from]
    last = hist[-1] if hist else months[-1]
    ago = obs.get(f"{int(last[:4]) - 1}{last[4:]}")
    ahead = obs.get(f"{int(last[:4]) + 1}{last[4:]}")
    meta = mkts.BALANCE[code]
    return {"id": code, "name_pt": meta[1], "name_en": meta[2], "unit": meta[3], "month": last, "last": obs[last],
            "y_chg": obs[last] - ago if ago is not None else None, "next_year": ahead, "forecast_from": forecast_from,
            "points": [[k, round(obs[k], 3)] for k in months]}


def _balance(codes) -> dict:
    data, ingested, stale = mkts.steo_balance()
    rows = [r for r in (balance_row(c, data["series"], data["forecast_from"]) for c in codes) if r]
    return {"rows": rows, "issue": data["issue"], "forecast_from": data["forecast_from"], "errors": [],
            **feeds.prov("EIA Short-Term Energy Outlook", "https://www.eia.gov/outlooks/steo/", ingested, stale)}


def h_burn(q):
    return _balance(BURN_ROWS)


# ------------------------------------------------------------------ world statistics (JODI + STEO)

WORLD_ROWS = ("papr_world", "patc_world", "t3_stchange_world", "papr_opec", "papr_nonopec", "patc_oecd", "patc_non_oecd", "patc_us",
              "patc_ch", "pasc_oecd_t3", "papr_us", "papr_br", "papr_ca", "papr_gy", "papr_rs", "papr_ch")
OIL_FLOWS = (("INDPROD", "production"), ("TOTEXPSB", "exports"), ("TOTIMPSB", "imports"), ("REFINOBS", "refinery_intake"),
             ("CLOSTLV", "stocks"))
GAS_FLOWS = (("INDPROD", "production"), ("TOTDEMC", "demand"), ("EXPLNG", "lng_exports"), ("IMPLNG", "lng_imports"),
             ("EXPPIP", "pipe_exports"), ("IMPPIP", "pipe_imports"))


def jodi_table(data: dict, product: str, flows) -> list[dict]:
    """One row per country: the latest month of each flow (kept with its own month) and production a year before."""
    areas: dict = {}
    for flow, key in flows:
        suffix = f"|{product}|{flow}"
        for k, obs in data.items():
            if k.endswith(suffix) and obs:
                area = k.split("|", 1)[0]
                month = max(obs)
                row = areas.setdefault(area, {"area": area, "month": month})
                row[key] = obs[month]
                row["month"] = max(row["month"], month)
                if key == "production":
                    row["prod_prev"] = obs.get(f"{int(month[:4]) - 1}{month[4:]}")
    for row in areas.values():
        a, b = row.get("production"), row.get("prod_prev")
        row["prod_y_pct"] = (a / b - 1) * 100 if a is not None and b else None
    return sorted(areas.values(), key=lambda r: -(r.get("production") or 0))


def _fixture_jodi(product: str, flows) -> dict:
    year = date.today().year
    out = {}
    for area, level in (("US", 13500.0), ("SA", 9900.0), ("BR", 3600.0), ("NO", 1800.0), ("CN", 4300.0)):
        for flow, _ in flows:
            out[f"{area}|{product}|{flow}"] = {f"{year - 1}-{m:02d}": level for m in range(1, 13)} | {f"{year}-{m:02d}": level * 1.02 for m in range(1, 9)}
    return out


def h_world(q):
    errors: list = []
    year = date.today().year
    oil, gas, ingested, stale = [], [], None, False
    if feeds.fixture_mode():
        oil = jodi_table(_fixture_jodi("CRUDEOIL", OIL_FLOWS), "CRUDEOIL", OIL_FLOWS)
        gas = jodi_table(_fixture_jodi("NATGAS", GAS_FLOWS), "NATGAS", GAS_FLOWS)
    else:
        merged: dict = {}
        for y in (year - 1, year):
            got = feeds.attempt(errors, jodi.oil_year, y)
            if got:
                for k, v in got[0].items():
                    merged.setdefault(k, {}).update(v)
                ingested, stale = got[1], stale or got[2]
        oil = jodi_table(merged, "CRUDEOIL", OIL_FLOWS)
        got = feeds.attempt(errors, jodi.gas)
        if got:
            gas = jodi_table(got[0], "NATGAS", GAS_FLOWS)
            ingested = ingested or got[1]
    balance = feeds.attempt(errors, _balance, WORLD_ROWS)
    if not (oil or gas or balance):
        raise feeds.SourceError("JODI", "; ".join(errors) or "sem dados / no data")
    gas_month = max((r["month"] for r in gas), default=None)
    return {"oil": oil, "gas": gas, "gas_month": gas_month, "balance": balance["rows"] if balance else [],
            "forecast_from": balance["forecast_from"] if balance else None, "errors": errors,
            **feeds.prov("JODI · EIA STEO", jodi.PAGE, ingested or (balance or {}).get("ingested_at"), stale)}


# ------------------------------------------------------------------ refinery incidents (REFO)

OUTAGE_QUERY = "refinery (fire OR outage OR shutdown OR turnaround OR maintenance OR flaring)"
_OUTAGE_TITLE = re.compile(r"\b(?:fire|blaze|outage|shut|shuts|shutdown|turnaround|maintenance|flaring|explosion|upset|restart|"
                           r"repairs?|halts?|offline)\b", re.I)


def by_refinery(rows: list[dict]) -> list[dict]:
    """One line per EIA refinery with the number of reports, the units named and the latest one; `rows` newest first."""
    out: dict[str, dict] = {}
    for r in rows:
        if not r["refinery"]:
            continue
        got = out.setdefault(r["refinery"], {"refinery": r["refinery"], "state": r["state"], "padd": r["padd"],
                                             "crude_bpd": r["crude_bpd"], "n": 0, "fires": 0, "units": [],
                                             "last": r["date"], "last_kind": r["kind"]})
        got["n"] += 1
        got["fires"] += 1 if r["kind"] == "fire" else 0
        if r["unit"] and r["unit"] not in got["units"]:
            got["units"].append(r["unit"])
    return sorted(out.values(), key=lambda x: (x["last"] or "", x["n"]), reverse=True)


RESTART_QUERY = "refinery (restart OR restarts OR resume OR \"back online\") sourcelang:english"


def _restart_headlines() -> list[dict]:
    """Restart news of the last three months (any title naming a refinery or a unit), for the incidents' return."""
    if feeds.fixture_mode():
        return [{"date": date.today().isoformat(), "title": "Sample refinery in Port Arthur expects to restart coker in two weeks (fixture)",
                 "url": None, "domain": "example.com"}]
    return gdelt.articles(RESTART_QUERY, timespan="3months", maxrecords=250)["items"]


def _outage_headlines() -> list[dict]:
    if feeds.fixture_mode():
        return [{"date": date.today().isoformat(), "title": "Sample refinery shuts unit for maintenance (fixture)",
                 "url": None, "domain": "example.com"}]
    got = gdelt.articles(OUTAGE_QUERY, timespan="1m", maxrecords=150, country="US")
    out, seen = [], set()
    for a in got.get("items", []):
        title = (a.get("title") or "").strip()
        low = title.lower()
        if "refiner" not in low or low in seen or not _OUTAGE_TITLE.search(title):
            continue
        seen.add(low)
        out.append({"date": a.get("date"), "title": title, "url": a.get("url"), "domain": a.get("domain")})
    return sorted(out, key=lambda x: x["date"] or "", reverse=True)[:60]


def h_outages(q):
    try:
        days = max(7, min(365, int(q.get("days") or 90)))
    except ValueError:
        raise ValueError("days: número de dias / number of days") from None
    errors: list = []
    data, ingested, stale = refinery_events.reports(date.today(), days)
    errors += data["errors"]
    cap = feeds.attempt(errors, refinery_events.capacity)
    refineries = cap[0]["refineries"] if cap else []
    rows = refinery_events.enrich(data["rows"], refineries)
    matched = [r for r in rows if r["refinery"]]
    headlines = feeds.attempt(errors, _outage_headlines)
    restarts = feeds.attempt(errors, _restart_headlines)
    items = refinery_events.incidents(rows, (headlines or []) + (restarts or []), date.today())
    plan = feeds.attempt(errors, refinery_events.planned, date.today(), refineries) if refineries else None
    turnarounds = plan[0]["rows"] if plan else []
    today = date.today().isoformat()
    under_way = [r for r in turnarounds if r["status"] != "completed" and r["start"] <= today <= r["end"]]
    return {"incidents": items[:300], "offline": refinery_events.offline_summary(items),
            "turnarounds": turnarounds, "turnaround_filings": plan[0]["filings"] if plan else None,
            "turnaround_now_bpd": sum(r["capacity_bpd"] or 0 for r in under_way),
            "days": days, "rows": matched[:500], "unmatched": [r for r in rows if not r["refinery"]][:100],
            "refineries": by_refinery(matched), "headlines": headlines or [],
            "capacity_year": cap[0]["year"] if cap else None, "computed": True, "errors": errors,
            "notes": {
                "pt": "Relatos iniciais, não verificados, feitos por telefone ao National Response Center. Unidade, tipo e "
                      "refinaria são lidos do texto (aproximado). Volume fora = capacidade nominal (EIA) da unidade após "
                      "incêndio ou parada: um teto estimado, não medido. Retorno: relato posterior de partida ou manchete; "
                      "sem nada disso, conta como fora por 21 dias. Paradas programadas: o que as refinadoras publicam "
                      "(8-K, pede o contato SEC). Volume medido por unidade só em serviços pagos (IIR, Genscape).",
                "en": "Initial, unverified telephone reports to the National Response Center. Unit, kind and refinery are read "
                      "from the text (approximate). Offline = the EIA nameplate of the unit after a fire or shutdown: an "
                      "estimated upper bound, not measured. Return: a later start-up report or a headline; with neither, it "
                      "counts as offline for 21 days. Planned turnarounds: what the refiners publish (8-K, needs the SEC "
                      "contact). Metered offline volume per unit is only sold (IIR, Genscape)."},
            **feeds.prov("US Coast Guard NRC · EIA Refinery Capacity Report · GDELT · SEC EDGAR", refinery_events.NRC_PAGE, ingested, stale)}


ROUTES_GET = [
    (r"^/api/doe/petroleum$", h_petroleum),
    (r"^/api/doe/series$", h_series),
    (r"^/api/doe/gas$", h_gas),
    (r"^/api/doe/rigs$", h_rigs),
    (r"^/api/doe/refining$", h_refining),
    (r"^/api/doe/calendar$", h_calendar),
    (r"^/api/doe/releases$", h_releases),
    (r"^/api/doe/lng$", h_lng),
    (r"^/api/doe/burn$", h_burn),
    (r"^/api/doe/world$", h_world),
    (r"^/api/doe/outages$", h_outages),
]
