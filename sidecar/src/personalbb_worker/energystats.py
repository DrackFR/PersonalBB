"""DOE: energy statistics the market trades on — EIA Weekly Petroleum Status Report, weekly gas storage, rotary rigs,
refinery utilisation (US) and refinery runs (Brazil, ANP).

There is no free consensus, so each weekly number is compared with the same week of the five previous years (average,
minimum, maximum) and each weekly change with the average change of that week. These are computed here.

Sources (keyless): EIA dnav spreadsheets and NG.zip bulk file; ANP open data. Rig counts are Baker Hughes' as
republished monthly by the EIA. ROUTES_GET: /api/doe/petroleum, /series?id=, /gas, /rigs, /refining, /calendar."""

import calendar
from datetime import date, timedelta

from . import energymath as m
from .sources import eia_bulk, energyfeeds as feeds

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


ROUTES_GET = [
    (r"^/api/doe/petroleum$", h_petroleum),
    (r"^/api/doe/series$", h_series),
    (r"^/api/doe/gas$", h_gas),
    (r"^/api/doe/rigs$", h_rigs),
    (r"^/api/doe/refining$", h_refining),
    (r"^/api/doe/calendar$", h_calendar),
]
