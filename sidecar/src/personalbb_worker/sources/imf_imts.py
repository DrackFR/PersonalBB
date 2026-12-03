"""IMF International Trade in Goods by partner country (IMTS, formerly DOTS) through the keyless SDMX 2.1 API of
api.imf.org (checked live 2026-12-03; the old dataservices.imf.org no longer answers).

  https://api.imf.org/external/sdmx/2.1/data/IMF.STA,IMTS/USA.XG_FOB_USD+MG_CIF_USD..M?startPeriod=2025-01&detail=dataonly
      (Accept: application/vnd.sdmx.data+csv;version=1.0.0)

Key COUNTRY.INDICATOR.COUNTERPART_COUNTRY.FREQUENCY. Indicators: XG_FOB_USD (exports FOB), MG_CIF_USD (imports CIF),
MG_FOB_USD (imports FOB, few reporters), TBG_USD (goods balance). Countries are ISO3 codes; groups have other codes
(G001 World, G998 EU, G163 euro area, G110/G200 advanced/emerging, GX…/TX… and U… regions). Values are in plain US
dollars even though a SCALE=6 attribute travels with them (US imports from China 2024: 438,947,386,145). Monthly data
from 1971, annual from 1948; the latest month lags about three months (2026-M07 on 2026-12-03, updated 2026-10-31).
Countries that do not report are partly estimated by the IMF from partner data (DERIVATION_TYPE; not shown here).
Pitfall avoided: the 3.0 API ignores c[TIME_PERIOD] on annual data (90 MB answer) — 2.1 with startPeriod is used.
Licence: IMF copyright, free reuse with citation (imf.org/external/terms.htm).
"""

import csv
import io
import re
import urllib.parse

from ..kvcache import cached
from ..net import SourceError, get_bytes

SOURCE = "IMF"
API = "https://api.imf.org/external/sdmx/2.1/data/IMF.STA,IMTS"
PAGE = "https://data.imf.org/en/datasets/IMF.STA:IMTS"
ACCEPT = "application/vnd.sdmx.data+csv;version=1.0.0"
TTL = 86400            # monthly answers (the IMF updates IMTS about once a month)
ANNUAL_TTL = 7 * 86400
WORLD = "G001"
EXPORTS, IMPORTS_CIF, IMPORTS_FOB, BALANCE = "XG_FOB_USD", "MG_CIF_USD", "MG_FOB_USD", "TBG_USD"
INDICATORS = (EXPORTS, IMPORTS_CIF, IMPORTS_FOB)
ISO3 = re.compile(r"^[A-Z]{3}$")


def is_country(code: str) -> bool:
    """ISO3 economies; G001, G998, GX…, TX…, U… groups are not."""
    return bool(ISO3.match(code or ""))


def period_key(p: str) -> str:
    """2026-M07 → 2026-07, 2026-Q3 → 2026-Q3, 2024 → 2024."""
    m = re.fullmatch(r"(\d{4})-M(\d{2})", p)
    return f"{m.group(1)}-{m.group(2)}" if m else p


def parse(data: bytes) -> list[tuple[str, str, str, str, float]]:
    """SDMX-CSV answer → [(country, indicator, counterpart, period, USD)]. Not SDMX-CSV → SourceError."""
    text = data.decode("utf-8-sig", "replace")
    if not text.strip():
        return []
    rows = csv.reader(io.StringIO(text))
    head = next(rows, [])
    need = ("COUNTRY", "INDICATOR", "COUNTERPART_COUNTRY", "TIME_PERIOD", "OBS_VALUE")
    if any(n not in head for n in need):
        raise SourceError(SOURCE, "resposta do IMTS não é SDMX-CSV / IMTS answer is not SDMX-CSV")
    ix = [head.index(n) for n in need]
    out = []
    for r in rows:
        if len(r) <= max(ix):
            continue
        raw = r[ix[4]].strip()
        if not raw or raw.upper() == "NAN":
            continue
        try:
            v = float(raw)
        except ValueError:
            continue
        out.append((r[ix[0]].strip(), r[ix[1]].strip(), r[ix[2]].strip(), period_key(r[ix[3]].strip()), v))
    return out


def fetch(countries: str, indicators: tuple[str, ...], partners: str, freq: str, start: str | None = None,
          end: str | None = None) -> list:
    q = {"detail": "dataonly"}
    if start:
        q["startPeriod"] = start
    if end:
        q["endPeriod"] = end
    url = f"{API}/{countries}.{'+'.join(indicators)}.{partners}.{freq}?{urllib.parse.urlencode(q)}"
    try:
        raw = get_bytes(url, SOURCE, timeout=120, headers={"Accept": ACCEPT, "Accept-Encoding": "gzip"})
    except SourceError as e:
        if e.status == 404:
            return []
        raise
    return parse(raw)


def _compact(rows: list) -> dict:
    """{indicator: {counterpart: {period: USD mn}}}."""
    out: dict = {}
    for _c, ind, cp, p, v in rows:
        out.setdefault(ind, {}).setdefault(cp, {})[p] = round(v / 1e6, 6)
    return out


def pair(reporter: str, partner: str, freq: str) -> tuple[dict, str, bool]:
    """Full history of one reporter-partner pair: {indicator: {period: USD mn}} (exports, imports CIF/FOB, balance)."""
    if freq not in ("A", "Q", "M"):
        raise ValueError("freq: A | Q | M")

    def go():
        got = _compact(fetch(reporter, INDICATORS + (BALANCE,), partner, freq))
        return {ind: by.get(partner, {}) for ind, by in got.items()}
    return cached(f"ectr:imf:pair:{reporter}:{partner}:{freq}", ANNUAL_TTL if freq == "A" else TTL, go)


def partners(reporter: str, freq: str, start: str, end: str | None = None) -> tuple[dict, str, bool]:
    """Every partner of one reporter: {indicator: {partner: {period: USD mn}}} (groups included, see is_country)."""
    ttl = ANNUAL_TTL if freq == "A" else TTL

    def go():
        return _compact(fetch(reporter, INDICATORS, "", freq, start, end))
    return cached(f"ectr:imf:partners:{reporter}:{freq}:{start}:{end or ''}", ttl, go)


def totals(reporters: list[str], freq: str, start: str) -> tuple[dict, str, bool]:
    """Exports/imports against the world (G001) for several reporters: {indicator: {reporter: {period: USD mn}}}."""
    def go():
        out: dict = {}
        for c, ind, _cp, p, v in fetch("+".join(reporters), INDICATORS, WORLD, freq, start):
            out.setdefault(ind, {}).setdefault(c, {})[p] = round(v / 1e6, 6)
        return out
    return cached(f"ectr:imf:world:{'+'.join(sorted(reporters))}:{freq}:{start}", TTL, go)


def imports_of(by_ind: dict) -> tuple[dict, str]:
    """The imports block to use and its indicator: CIF when published, else FOB."""
    cif = by_ind.get(IMPORTS_CIF) or {}
    if cif:
        return cif, IMPORTS_CIF
    return by_ind.get(IMPORTS_FOB) or {}, IMPORTS_FOB


def test() -> str:
    rows = fetch("USA", (IMPORTS_CIF,), "CHN", "M", start="2026-01")
    if not rows:
        raise SourceError(SOURCE, "IMTS sem observações / IMTS without observations")
    p, v = max((r[3], r[4]) for r in rows)
    return f"EUA importações da China {p}: US$ {v / 1e9:,.1f} bi"
