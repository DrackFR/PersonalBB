"""OTC energy swap trades of DTCC's U.S. swap data repository: the public price dissemination the CFTC requires.

One cumulative file a day (cftc/eod/CFTC_CUMULATIVE_COMMODITIES_YYYY_MM_DD.zip, about 0.3 MB and 5,000 rows, checked
live on 2026-12-12), downloaded through dtcc_sdr (same repository, same request limit). Only new, negotiated swap
trades of energy products enter; corrections and errors remove the trade they replace. A row is left out when its price
cannot be compared: package legs, prices quoted as an amount of currency (unit ACCY or blank), no currency, not
positive, post-priced, or two legs naming different underliers (a spread). Products are grouped by underlier name as
reported, unit, currency and maturity month; the underlier names are free text written by the reporting party.

This is one repository (DTCC), not the whole market: trades reported to ICE Trade Vault or other repositories are not
here, and sizes above the block thresholds are capped."""

import csv
import io
import statistics
import zipfile
from datetime import date, datetime, timedelta, timezone

from .. import config
from ..kvcache import cached
from ..net import SourceError, now_iso
from . import dtcc_sdr

SOURCE = dtcc_sdr.SOURCE
PAGE = dtcc_sdr.URL
FILE = dtcc_sdr.BASE + "/cftc/eod/CFTC_CUMULATIVE_COMMODITIES_{day:%Y_%m_%d}.zip"
TTL = 30 * 86400
LOOKBACK = 8  # calendar days searched back for the newest files
FAMILIES = {"oil": "Oil", "natgas": "NatGas", "elec": "Elec", "coal": "Coal"}
UNITS = {"BARL": "bbl", "USGA": "gal", "MBTU": "MMBtu", "THMS": "therm", "MWHO": "MWh", "TONE": "t"}
_UNDER1 = "Underlying asset subtype or underlying contract subtype-Leg 1"
_UNDER2 = "Underlying asset subtype or underlying contract subtype-Leg 2"
_GENERIC = {"", "OTHER", "OTHER COMMODITIES,", "GAS"}


def _num(s: str | None) -> float | None:
    return dtcc_sdr.amount(s or "")[0]


def trades(rows) -> tuple[list[dict], dict]:
    """(comparable trades, {kept, left_out}) of the csv rows (dicts by column name) of one day."""
    rows = list(rows)
    replaced = {r.get("Original Dissemination Identifier") for r in rows if r.get("Action type") in ("CORR", "EROR")} - {"", None}
    out, left = [], 0
    for r in rows:
        product = (r.get("Product name") or "").split(":")
        if len(product) < 4 or product[1] != "Energy" or product[3].lower() != "swap":
            continue
        family = FAMILIES.get(product[2].lower())
        if not family or r.get("Action type") != "NEWT" or r.get("Event type") != "TRAD" or r.get("Dissemination Identifier") in replaced:
            continue
        price, unit, currency = _num(r.get("Price")), UNITS.get(r.get("Price unit of measure") or ""), r.get("Price currency") or ""
        leg1, leg2 = (r.get(_UNDER1) or "").strip(), (r.get(_UNDER2) or "").strip()
        label = leg1 if leg1.upper() not in _GENERIC else (leg2 if leg2.upper() not in _GENERIC else (r.get("Underlier ID-Leg 1") or "").strip())
        spread = leg1.upper() not in _GENERIC and leg2.upper() not in _GENERIC and leg1 != leg2
        expiry = (r.get("Expiration Date") or "")[:7]
        if (price is None or price <= 0 or not unit or not currency or not label or not expiry or spread
                or (r.get("Package indicator") or "").upper() == "TRUE" or (r.get("Post-priced swap indicator") or "").lower() == "true"):
            left += 1
            continue
        qty, capped = dtcc_sdr.amount(r.get("Total notional quantity-Leg 1") or "")
        qty_unit = UNITS.get(r.get("Quantity unit of measure-Leg 1") or "")
        out.append({"family": family, "product": label, "unit": unit, "currency": currency, "month": expiry, "price": price,
                    "qty": qty if qty_unit == unit else None, "capped": capped, "time": r.get("Execution Timestamp") or "",
                    "venue": r.get("Platform identifier") or ""})
    return out, {"kept": len(out), "left_out": left}


def groups(found: list[dict]) -> list[dict]:
    """One row per product × unit × currency × maturity month: trades, median, low, high, last, volume, venues."""
    by: dict[tuple, list] = {}
    for t in found:
        by.setdefault((t["family"], t["product"], t["unit"], t["currency"], t["month"]), []).append(t)
    out = []
    for (family, product, unit, currency, month), ts in by.items():
        ts.sort(key=lambda t: t["time"])
        prices = [t["price"] for t in ts]
        sizes = [t["qty"] for t in ts if t["qty"] is not None]
        out.append({"family": family, "product": product, "unit": unit, "currency": currency, "month": month, "trades": len(ts),
                    "median": round(statistics.median(prices), 4), "low": min(prices), "high": max(prices), "last": prices[-1],
                    "last_time": ts[-1]["time"], "volume": sum(sizes) if sizes else None, "capped": any(t["capped"] for t in ts),
                    "venues": sorted({t["venue"] for t in ts if t["venue"]})})
    out.sort(key=lambda g: (list(FAMILIES.values()).index(g["family"]), -g["trades"], g["product"], g["month"]))
    return out


def parse(data: bytes) -> dict:
    """{groups, kept, left_out} of one day's zip."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            member = next(m for m in z.infolist() if m.filename.lower().endswith(".csv"))
            if member.file_size > dtcc_sdr.MAX_CSV:
                raise SourceError(SOURCE, "csv maior que o esperado / csv larger than expected")
            with z.open(member) as fh:
                reader = csv.DictReader(io.TextIOWrapper(fh, "utf-8-sig", errors="replace", newline=""))
                if "Price unit of measure" not in (reader.fieldnames or []):
                    raise SourceError(SOURCE, "cabeçalho inesperado / unexpected header")
                found, counts = trades(reader)
    except (zipfile.BadZipFile, StopIteration) as e:
        raise SourceError(SOURCE, "zip inválido / bad zip") from e
    return {"groups": groups(found), **counts}


def day(d: date) -> tuple[dict, str, bool]:
    """The groups of one day; SourceError when the repository has no file for it (weekend, holiday, not yet written)."""
    def fetch():
        blob = dtcc_sdr.fetch(FILE.format(day=d))
        if blob is None:
            raise SourceError(SOURCE, f"sem arquivo de commodities de {d.isoformat()} / no commodity file for {d.isoformat()}", 404)
        return parse(blob)
    return cached(f"nrgb:sdr:{d.isoformat()}", TTL, fetch)


def _fixture(d: date, bump: float) -> dict:
    rows = [("Oil", "HO NMX", "gal", "USD", 3.15), ("NatGas", "NATURAL GAS-NYMEX", "MMBtu", "USD", 3.6),
            ("Elec", "Electricity, Western Europe", "MWh", "EUR", 180.0), ("Coal", "Coal", "t", "CNY", 1350.0)]
    month = (d.replace(day=1) + timedelta(days=62)).strftime("%Y-%m")
    found = [{"family": f, "product": p, "unit": u, "currency": c, "month": month, "price": round(v * (1 + bump + i / 1000), 4),
              "qty": 1000.0, "capped": False, "time": f"{d.isoformat()}T1{i}:00:00Z", "venue": "XOFF"}
             for f, p, u, c, v in rows for i in range(3)]
    return {"groups": groups(found), "kept": len(found), "left_out": 2}


def latest(today: date | None = None) -> dict:
    """The newest day with a file and the one before it: {date, previous_date, groups (with median change), kept,
    left_out, ingested_at, stale}."""
    today = today or datetime.now(timezone.utc).date()
    got: list = []
    for back in range(1, LOOKBACK + 1):
        d = today - timedelta(days=back)
        if d.weekday() >= 5:
            continue
        if config.MODE == "fixtures":
            got.append((d, _fixture(d, -0.01 * len(got)), now_iso(), False))
        else:
            try:
                data, at, stale = day(d)
            except SourceError as e:
                if e.status == 404:
                    continue
                if got:
                    break
                raise
            got.append((d, data, at, stale))
        if len(got) == 2:
            break
    if not got:
        raise SourceError(SOURCE, f"nenhum arquivo de commodities nos últimos {LOOKBACK} dias / no commodity file in the last {LOOKBACK} days")
    d, data, at, stale = got[0]
    before = {(g["family"], g["product"], g["unit"], g["currency"], g["month"]): g["median"] for g in got[1][1]["groups"]} if len(got) > 1 else {}
    for g in data["groups"]:
        old = before.get((g["family"], g["product"], g["unit"], g["currency"], g["month"]))
        g["chg_pct"] = round((g["median"] / old - 1) * 100, 2) if old else None
    return {"date": d.isoformat(), "previous_date": got[1][0].isoformat() if len(got) > 1 else None, **data, "ingested_at": at, "stale": stale}


def test() -> str:
    got = latest()
    return f"{got['date']}: {got['kept']} energy swap trades, {len(got['groups'])} groups"
