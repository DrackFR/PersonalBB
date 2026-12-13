"""OPEC: crude oil production of OPEC and OPEC+, EIA's estimate and forecast, required production and reported data.

Sources (keyless): EIA Short-Term Energy Outlook table 3d (crude production by country, history and forecast, and
OPEC spare capacity); JODI (production reported by the countries themselves); OPEC press release of 1 November 2026 for
the required production of December 2026 (static table below, copied with its date — OPEC publishes it as a document,
not as data, so it must be updated by hand when a new table comes out).

Gap = estimate − required, computed here; the estimate is EIA's, not OPEC's secondary sources (the OPEC monthly report
is a PDF and is not read). EIA forecasts only the group totals, so a country's estimate is usually an earlier month than
the required production: the row carries both months and the screen shows them.

`compare` puts the sources side by side by member and month, the way the monthly report's secondary-source table does:
EIA's estimate (one of those secondary sources) against what each country reports to JODI, the difference, and each
against the required production. The other secondary sources (Argus, S&P Global Platts, Energy Intelligence, Wood
Mackenzie, Rystad, IHS) are paid, and OPEC's own table refuses automated reading. ROUTES_GET: /api/opec."""

from datetime import date

from . import energymath as m
from .sources import energyfeeds as feeds

QUOTA = {
    "month": "2026-12", "published": "2026-11-01",
    "source": "OPEC, comunicado de 1º nov 2026 / press release of 1 Nov 2026",
    "url": "https://www.opec.org/pr-detail/620-1-november-2026.html",
    "kbd": {"DZ": 1007, "IQ": 4431, "KW": 2676, "SA": 10478, "KZ": 1628, "OM": 841, "RU": 9949},
}

# (ISO2 used by JODI and the quota table, STEO code, OPEC member, name pt, name en)
COUNTRIES = (
    ("SA", "copr_sa", True, "Arábia Saudita", "Saudi Arabia"), ("IQ", "copr_iz", True, "Iraque", "Iraq"),
    ("IR", "copr_ir", True, "Irã", "Iran"), ("KW", "copr_ku", True, "Kuwait", "Kuwait"),
    ("VE", "copr_ve", True, "Venezuela", "Venezuela"), ("NG", "copr_ni", True, "Nigéria", "Nigeria"),
    ("LY", "copr_ly", True, "Líbia", "Libya"), ("DZ", "copr_ag", True, "Argélia", "Algeria"),
    ("CG", "copr_cf", True, "Congo", "Congo"), ("GA", "copr_gb", True, "Gabão", "Gabon"),
    ("GQ", "copr_ek", True, "Guiné Equatorial", "Equatorial Guinea"),
    ("RU", "copr_rs", False, "Rússia", "Russia"), ("KZ", "copr_kz", False, "Cazaquistão", "Kazakhstan"),
    ("MX", "copr_mx", False, "México", "Mexico"), ("OM", "copr_mu", False, "Omã", "Oman"),
    ("AZ", "copr_aj", False, "Azerbaijão", "Azerbaijan"), ("MY", "copr_my", False, "Malásia", "Malaysia"),
    ("BH", "copr_ba", False, "Bahrein", "Bahrain"), ("BN", "copr_bx", False, "Brunei", "Brunei"),
    ("SD", "copr_su", False, "Sudão", "Sudan"), ("SS", "copr_od", False, "Sudão do Sul", "South Sudan"),
)

TOTALS = (("copr_opec", "OPEP", "OPEC"), ("copr_opecplus", "OPEP+", "OPEC+"), ("copr_world", "Mundo", "World"),
          ("coprpus", "Estados Unidos", "United States"), ("copc_opec", "Capacidade da OPEP", "OPEC capacity"),
          ("cops_opec", "Capacidade ociosa da OPEP", "OPEC spare capacity"),
          ("padi_opec", "Interrupções não planejadas (OPEP)", "Unplanned outages (OPEC)"))


def last_actual(series: dict, forecast_from: str | None) -> tuple[str | None, float | None]:
    """Newest month before the forecast starts."""
    rows = [(k, v) for k, v in m.pairs(series) if not forecast_from or k < forecast_from]
    return rows[-1] if rows else (None, None)


def country_rows(series: dict, forecast_from: str | None, jodi: dict, quota: dict = QUOTA) -> list[dict]:
    out = []
    for iso, code, member, pt, en in COUNTRIES:
        s = series.get(code)
        if not s:
            continue
        month, value = last_actual(s, forecast_from)
        ago = s.get(f"{int(month[:4]) - 1}{month[4:]}") if month else None
        reported = m.pairs(jodi.get(f"{iso}|CRUDEOIL|INDPROD") or {})
        req = quota["kbd"].get(iso)
        est_month = quota["month"] if quota["month"] in s else month
        est_q = s.get(est_month) if req and est_month else None
        rep = reported[-1] if reported else (None, None)
        out.append({"id": iso, "name_pt": pt, "name_en": en, "member": member, "month": month,
                    "mbd": value, "y_mbd": value - ago if value is not None and ago is not None else None,
                    "jodi_month": rep[0], "jodi_mbd": rep[1] / 1000 if rep[1] is not None else None,
                    "quota_mbd": req / 1000 if req else None,
                    "quota_estimate_mbd": est_q, "quota_estimate_month": est_month if est_q is not None else None,
                    "gap_mbd": est_q - req / 1000 if est_q is not None else None,
                    "points": m.points(s, "", 3)})
    return sorted(out, key=lambda r: (not r["member"], -(r["mbd"] or 0)))


def _pct(value: float | None, required: float | None) -> float | None:
    return value / required * 100 if value is not None and required else None


def compare(series: dict, forecast_from: str | None, jodi: dict, quota: dict = QUOTA, months: int = 6) -> dict:
    """EIA estimate and JODI report of each member (and each partner with a required production) over the last `months`
    months before the forecast, in mb/d. A member total is only summed when every member listed has that month."""
    known = sorted({k for _, code, *_ in COUNTRIES for k, v in m.pairs(series.get(code) or {})
                    if not forecast_from or k < forecast_from})[-months:]
    rows = []
    for iso, code, member, pt, en in COUNTRIES:
        s = series.get(code)
        req = quota["kbd"].get(iso)
        if not s or not (member or req):
            continue
        reported = dict(m.pairs(jodi.get(f"{iso}|CRUDEOIL|INDPROD") or {}))
        eia = [s.get(k) for k in known]
        rep = [reported[k] / 1000 if reported.get(k) is not None else None for k in known]
        month, value = last_actual(s, forecast_from)
        common = [(k, a, b) for k, a, b in zip(known, eia, rep) if a is not None and b is not None]
        jodi_month = max(reported) if reported else None
        jodi_last = reported[jodi_month] / 1000 if jodi_month and reported[jodi_month] is not None else None
        required = req / 1000 if req else None
        rows.append({"id": iso, "name_pt": pt, "name_en": en, "member": member, "eia": eia, "jodi": rep,
                     "diff_mbd": common[-1][1] - common[-1][2] if common else None,
                     "diff_month": common[-1][0] if common else None, "required_mbd": required,
                     "eia_month": month, "eia_pct": _pct(value, required),
                     "jodi_month": jodi_month, "jodi_pct": _pct(jodi_last, required)})
    rows.sort(key=lambda r: (not r["member"], -max([v or 0 for v in r["eia"]] or [0])))
    members = [r for r in rows if r["member"]]

    def total(key: str) -> list[float | None]:
        return [sum(r[key][i] for r in members) if members and all(r[key][i] is not None for r in members) else None
                for i in range(len(known))]

    return {"months": known, "rows": rows, "members_eia": total("eia"), "members_jodi": total("jodi"),
            "members_reporting": [sum(1 for r in members if r["jodi"][i] is not None) for i in range(len(known))],
            "members": len(members)}


def h_opec(q):
    errors: list = []
    data, ingested, stale = feeds.steo_oil()
    series, start = data["series"], data["forecast_from"]
    jodi: dict = {}
    year = date.today().year
    for y in (year - 1, year):
        got = feeds.attempt(errors, feeds.jodi_crude, y)
        if got:
            for key, obs in got[0].items():
                if key.endswith("|CRUDEOIL|INDPROD"):
                    jodi.setdefault(key, {}).update(obs)
    totals = []
    for code, pt, en in TOTALS:
        s = series.get(code)
        if not s:
            continue
        month, value = last_actual(s, start)
        totals.append({"id": code, "name_pt": pt, "name_en": en, "month": month, "mbd": value, "points": m.points(s, "", 3)})
    return {"totals": totals, "countries": country_rows(series, start, jodi), "compare": compare(series, start, jodi),
            "computed": True, "forecast_from": start, "issue": data["issue"],
            "quota": {k: v for k, v in QUOTA.items() if k != "kbd"}, "unit": "mb/d", "errors": errors,
            **feeds.prov("EIA STEO (estimativa/estimate) · JODI (declarado/reported)", "https://www.eia.gov/outlooks/steo/", ingested, stale)}


ROUTES_GET = [(r"^/api/opec$", h_opec)]
