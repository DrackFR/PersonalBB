"""SURV: what forecasters expect, side by side, for the US, the euro area and Brazil (docs/survfc.md).

GET /api/surv    per area and variable, one line per source with the value for each calendar year and the longer run

* US: Philadelphia Fed Survey of Professional Forecasters (median) and the FOMC's projections (median).
* Euro area: ECB Survey of Professional Forecasters (mean) and the ECB/Eurosystem staff projections.
* Brazil: BCB Focus (median).
* All three: IMF World Economic Outlook, shown as a reference; it is a projection, not a survey.

Definitions differ between sources (the US SPF's inflation is fourth quarter on fourth quarter, the FOMC's GDP too;
Focus, ECB and IMF use calendar-year or year-end measures), so each line carries its own definition. US SPF real GDP
growth is computed here from the forecast levels, only from next year on; computed values are flagged. A source that
fails or does not cover a year leaves it blank. Fixtures mode: synthetic.
"""
from __future__ import annotations

from . import config, countrypanel, focus, fomsdiff, fixtures, macrofetch
from .net import SourceError
from .sources import ecb_spf, spf_philly

LT = "LT"
VARIABLES = {
    "gdp": ("PIB real (var. %)", "Real GDP growth (%)"),
    "inflation": ("Inflação (%)", "Inflation (%)"),
    "core": ("Inflação subjacente (%)", "Core inflation (%)"),
    "unemployment": ("Desemprego (%)", "Unemployment (%)"),
    "rate": ("Juro básico (%)", "Policy rate (%)"),
    "fx": ("Câmbio (R$/US$)", "Exchange rate (BRL/USD)"),
}
AREAS = {"US": ("Estados Unidos", "United States"), "XM": ("Zona do euro", "Euro area"), "BR": ("Brasil", "Brazil")}


def _line(source: str, definition_pt: str, definition_en: str, round_label: str | None, values: dict,
          computed: list | None = None) -> dict:
    return {"source": source, "def_pt": definition_pt, "def_en": definition_en, "round": round_label,
            "values": {k: v for k, v in values.items() if v is not None}, "computed": computed or []}


# ------------------------------------------------------------------ one builder per source: {(area, variable): [lines]}

def from_spf_us(levels: dict) -> dict:
    """US SPF medians of the latest round. Year columns A..D are the survey year and the next three."""
    rnd = spf_philly.latest_round(levels)
    if not rnd:
        return {}
    year = int(rnd[:4])
    label = f"{year} T{rnd[5]}"
    years = {"A": str(year), "B": str(year + 1), "C": str(year + 2), "D": str(year + 3)}
    out: dict = {}

    def add(variable: str, var: str, pt: str, en: str):
        row = (levels.get(var) or {}).get(rnd) or {}
        values = {years[k]: round(row[k], 2) for k in years if k in row}
        if values:
            out.setdefault(("US", variable), []).append(_line("SPF (Philadelphia Fed)", pt, en, label, values))

    gdp = (levels.get("RGDP") or {}).get(rnd) or {}
    growth = {years[k]: round((gdp[k] / gdp[p] - 1) * 100, 2) for p, k in (("A", "B"), ("B", "C"), ("C", "D"))
              if k in gdp and p in gdp and gdp[p]}
    if growth:
        out[("US", "gdp")] = [_line("SPF (Philadelphia Fed)", "Média anual, calculada dos níveis",
                                    "Annual average, computed from levels", label, growth, sorted(growth))]
    add("inflation", "CPI", "CPI, 4º tri/4º tri", "CPI, Q4/Q4")
    add("inflation", "PCE", "PCE, 4º tri/4º tri", "PCE, Q4/Q4")
    add("core", "COREPCE", "PCE núcleo, 4º tri/4º tri", "Core PCE, Q4/Q4")
    add("unemployment", "UNEMP", "Média anual", "Annual average")
    add("rate", "TBILL", "T-bill 3 meses, média anual", "3-month T-bill, annual average")
    return out


_SEP = {"Change in real GDP": ("gdp", "4º tri/4º tri", "Q4/Q4"), "PCE inflation": ("inflation", "PCE, 4º tri/4º tri", "PCE, Q4/Q4"),
        "Core PCE inflation": ("core", "PCE núcleo, 4º tri/4º tri", "Core PCE, Q4/Q4"),
        "Unemployment rate": ("unemployment", "Média do 4º tri", "Q4 average"),
        "Federal funds rate": ("rate", "Meio da faixa no fim do ano", "Mid-range at year end")}


def from_sep(sep: dict, day: str) -> dict:
    table = sep.get("table")
    if not table:
        return {}
    years = [LT if y.lower().startswith("longer") else y for y in table["years"]]
    out: dict = {}
    for var in table["variables"]:
        spec = _SEP.get(var["name"])
        if not spec:
            continue
        variable, pt, en = spec
        out[("US", variable)] = [_line("FOMC (SEP)", pt, en, day, dict(zip(years, var["median"])))]
    return out


def from_spf_ea(points: dict) -> dict:
    rnd = ecb_spf.latest_spf_round(points)
    if not rnd:
        return {}
    label = f"{rnd[:4]} T{rnd[-1]}"
    out: dict = {}
    for topic, variable, pt, en in (("RGDP", "gdp", "Média anual", "Annual average"),
                                    ("HICP", "inflation", "HICP, média anual", "HICP, annual average"),
                                    ("CORE", "core", "HICP núcleo, média anual", "Core HICP, annual average"),
                                    ("UNEM", "unemployment", "Média anual", "Annual average")):
        values = {h: round(per[rnd], 2) for h, per in (points.get(topic) or {}).items()
                  if rnd in per and (h == LT or (len(h) == 4 and h.isdigit()))}
        if values:
            out[("XM", variable)] = [_line("SPF (BCE)", pt, en, label, values)]
    return out


def from_mpd(data: dict) -> dict:
    ex = data.get("latest")
    items = (data.get("exercises") or {}).get(ex) or {}
    if not items:
        return {}
    day = ecb_spf.mpd_date(ex)
    out: dict = {}
    for item, variable, pt, en in (("YER", "gdp", "Média anual", "Annual average"),
                                   ("HIC", "inflation", "HICP, média anual", "HICP, annual average"),
                                   ("HEF", "core", "HICP ex-energia e alimentos", "HICP excluding energy and food"),
                                   ("URX", "unemployment", "Média anual", "Annual average"),
                                   ("STN", "rate", "Juro curto de mercado (premissa)", "Short market rate (assumption)")):
        values = {y: round(v, 2) for y, v in (items.get(item) or {}).items()}
        if values:
            out[("XM", variable)] = [_line("Projeções do BCE", pt, en, day, values)]
    return out


def from_focus(summary: dict) -> dict:
    rows = {r["key"]: r for r in summary.get("rows") or []}
    out: dict = {}
    for key, variable, pt, en in (("PIB", "gdp", "PIB total, ano", "Total GDP, year"),
                                  ("IPCA", "inflation", "IPCA, acumulado no ano", "IPCA, year to December"),
                                  ("SELIC", "rate", "Selic no fim do ano", "Selic at year end"),
                                  ("DESOC", "unemployment", "Taxa de desocupação", "Unemployment rate"),
                                  ("CAMBIO", "fx", "Fim do ano", "Year end")):
        cells = (rows.get(key) or {}).get("cells") or {}
        values = {y: c["now"] for y, c in cells.items() if c.get("now") is not None}
        if values:
            out[("BR", variable)] = [_line("Focus (BCB)", pt, en, summary.get("date"), values)]
    return out


def from_weo(tables: dict[str, dict], years: list[str]) -> dict:
    out: dict = {}
    for ind, variable, pt, en in (("NGDP_RPCH", "gdp", "Média anual", "Annual average"),
                                  ("PCPIPCH", "inflation", "IPC, média anual", "CPI, annual average"),
                                  ("LUR", "unemployment", "Média anual", "Annual average")):
        for area in AREAS:
            code = countrypanel.WEO_CODE.get(area, {"US": "USA", "BR": "BRA"}.get(area))
            series = (tables.get(ind) or {}).get(code) or {}
            values = {y: round(series[y], 2) for y in years if series.get(y) is not None}
            if values:
                out[(area, variable)] = [_line("FMI (WEO)", pt, en, None, values)]
    return out


# ------------------------------------------------------------------ route

def _fixture_parts(year: int) -> dict:
    years = [str(year + i) for i in range(3)]
    out: dict = {}
    for i, area in enumerate(AREAS):
        for j, variable in enumerate(("gdp", "inflation", "rate")):
            out[(area, variable)] = [_line(fixtures.SOURCE, "Exemplo sintético", "Synthetic sample", "2030",
                                           {y: round(1.5 + i + j + k / 10, 2) for k, y in enumerate(years)})]
    return out


def h_surv(q):
    year = macrofetch._today().year
    years = [str(year + i) for i in range(4)]
    parts: list[dict] = []
    sources: dict = {}

    def take(name: str, fn):
        try:
            built, ingested, stale = fn()
            parts.append(built)
            sources[name] = {"ingested_at": ingested, "stale": stale, "error": None}
        except (SourceError, ValueError, KeyError, LookupError) as e:
            sources[name] = {"ingested_at": None, "stale": True, "error": str(e)}

    if config.MODE == "fixtures":
        parts.append(_fixture_parts(year))
        sources["fixture"] = {"ingested_at": None, "stale": False, "error": None}
    else:
        def spf_us():
            data, ingested, stale = spf_philly.spf_levels()
            return from_spf_us(data), ingested, stale

        def sep():
            data, meta = fomsdiff.latest_projections()
            return from_sep(data, meta["date"]), meta["ingested_at"], meta["stale"]

        def spf_ea():
            data, ingested, stale = ecb_spf.spf_points()
            return from_spf_ea(data), ingested, stale

        def mpd():
            data, ingested, stale = ecb_spf.mpd()
            return from_mpd(data), ingested, stale

        def focus_br():
            s = focus.h_summary({})
            return from_focus(s), s.get("ingested_at"), bool(s.get("stale"))

        for name, fn in (("SPF (Philadelphia Fed)", spf_us), ("FOMC (SEP)", sep), ("SPF (BCE)", spf_ea),
                         ("Projeções do BCE", mpd), ("Focus (BCB)", focus_br)):
            take(name, fn)
        tables, errors = {}, []
        for ind in ("NGDP_RPCH", "PCPIPCH", "LUR"):
            tables[ind], meta = countrypanel.weo(ind)
            errors.append(meta)
        parts.append(from_weo(tables, years))
        sources["FMI (WEO)"] = next((m for m in errors if m.get("error")), errors[0])

    merged: dict = {}
    for part in parts:
        for key, lines in part.items():
            merged.setdefault(key, []).extend(lines)
    areas = []
    for code, (pt, en) in AREAS.items():
        variables = []
        for vid, (vpt, ven) in VARIABLES.items():
            lines = merged.get((code, vid))
            if lines:
                variables.append({"id": vid, "pt": vpt, "en": ven, "rows": lines})
        areas.append({"code": code, "name_pt": pt, "name_en": en, "variables": variables})
    if not merged:
        raise SourceError("SURV", next((s["error"] for s in sources.values() if s.get("error")), "sem dados / no data"))
    return {"years": years, "long_run": LT, "areas": areas, "sources": sources, "fixture": config.MODE == "fixtures"}


ROUTES_GET = [(r"^/api/surv$", h_surv)]
