"""Sovereign credit default swap trades from the DTCC Data Repository public price dissemination (keyless).

Single-name sovereign CDS are security-based swaps reported under SEC Regulation SBSR
(sec/eod/SEC_CUMULATIVE_CREDITS_*.zip, one file per day, about 100 kB); the CDX.EM index is in the CFTC credit file.
Checked 2026-12-12: about 200 sovereign rows a day, mostly 5-year, USD, 100 bp coupon, with the upfront payment.
The public tape does not say who paid the upfront and caps large notionals ("+"), and the underlying is named by an
ISIN, a Markit RED code or a free text: rows are matched to a country by name, ISIN or RED prefix, and names seen on
one row are carried to the other rows with the same identifier. Unmatched rows are counted, not guessed.
"""
from __future__ import annotations

import csv
import io
import re
import zipfile
from datetime import date, timedelta

from ..kvcache import cached
from ..net import SourceError, get_bytes
from . import dtcc_sdr

SOURCE = dtcc_sdr.SOURCE
URL = dtcc_sdr.URL
TTL = 30 * 86400  # a published day does not change

NAMES = (("BR", "BRAZIL"), ("MX", "MEXIC"), ("TR", "TURK"), ("AR", "ARGENTIN"), ("PH", "PHILIPPIN"),
         ("ID", "INDONESIA"), ("CO", "COLOMBIA"), ("PE", "PERU"), ("CL", "CHILE"), ("PA", "PANAMA"), ("UY", "URUGUAY"),
         ("ZA", "SOUTH AFRICA"), ("SA", "SAUDI"), ("QA", "QATAR"), ("IL", "ISRAEL"), ("IT", "ITAL"),
         ("IT", "REPUBBLICA ITALIANA"), ("FR", "FRENCH REPUBLIC"), ("FR", " OAT"), ("GR", "HELLENIC"), ("GR", "GREECE"),
         ("MY", "MALAYSIA"), ("KR", "KOREA"), ("CN", "PEOPLE'S REPUBLIC OF CHINA"), ("CN", "PEOPLES REPUBLIC OF CHINA"),
         ("PL", "POLAND"), ("HU", "HUNGARY"), ("RO", "ROMANIA"), ("RS", "SERBIA"), ("BG", "BULGARIA"), ("KZ", "KAZAKH"),
         ("EC", "ECUADOR"), ("EG", "EGYPT"), ("NG", "NIGERIA"), ("BH", "BAHRAIN"), ("OM", "OMAN"), ("AE", "ABU DHABI"),
         ("AE", "DUBAI"), ("UA", "UKRAINE"), ("JP", "JAPAN"), ("DE", "GERMANY"), ("DE", "BUNDESREPUBLIK"), ("ES", "SPAIN"),
         ("PT", "PORTUG"), ("IE", "IRELAND"), ("BE", "BELGIUM"), ("AT", "AUSTRIA"), ("GB", "UNITED KINGDOM"),
         ("DO", "DOMINICAN"), ("CR", "COSTA RICA"), ("VN", "VIETNAM"), ("VN", "VIET NAM"), ("TH", "THAILAND"),
         ("IN", "INDIA"), ("RU", "RUSSIA"), ("VE", "VENEZUELA"), ("SK", "SLOVAK"), ("SI", "SLOVENIA"), ("HR", "CROATIA"),
         ("LV", "LATVIA"), ("LT", "LITHUANIA"), ("EE", "ESTONIA"), ("SE", "SWEDEN"), ("NO", "NORWAY"), ("FI", "FINLAND"),
         ("DK", "DENMARK"), ("NL", "NETHERLANDS"), ("AU", "AUSTRALIA"), ("NZ", "NEW ZEALAND"), ("CZ", "CZECH"))
# ISIN issuer prefixes and Markit RED codes (6 characters) seen on the tape
CODES = {"US040114": "AR", "US105756": "BR", "US91087B": "MX", "US900123": "TR", "US718286": "PH", "US195325": "CO",
         "US715638": "PE", "US168863": "CL", "US455780": "ID", "US836205": "ZA", "US698299": "PA", "US760942": "UY",
         "115CCB": "BR", "9A18EC": "MX", "9J0135": "TR", "PP7D7E": "AR", "17EGE9": "CL", "1AE857": "CO", "786B9B": "PE",
         "49ACF8": "ID", "8B9825": "ZA", "4AB951": "IT", "3I68EE": "FR", "4G5656": "GR", "MS999I": "SA"}


def identifiers(row: dict) -> list[str]:
    raw = (row.get("Underlier ID-Leg 1") or "").upper()
    return [p.strip() for p in raw.split(";") if p.strip()]


def country_of_text(text: str) -> str | None:
    up = f" {(text or '').upper()}"
    return next((iso for iso, needle in NAMES if needle in up), None)


def country_of_ids(ids: list[str], learned: dict[str, str]) -> str | None:
    for i in ids:
        for key in (i, i[:8], i[:6]):
            if key in learned:
                return learned[key]
            if key in CODES:
                return CODES[key]
    return None


def _float(text: str | None) -> float | None:
    try:
        return float((text or "").replace(",", "").replace("+", "").strip())
    except ValueError:
        return None


def trade(row: dict, day: str) -> dict | None:
    """One new negotiated sovereign CDS trade as {day, ids, text, tenor, coupon, upfront, spread_bp, notional…}."""
    fisn = row.get("UPI FISN") or ""
    index = (row.get("UPI Underlier Name") or "").upper() == "CDX.EM"
    if "CDS Sov SN" not in fisn and not index:
        return None
    if row.get("Action type") != "NEWT" or row.get("Event type") != "TRAD":
        return None
    notional = _float(row.get("Notional amount-Leg 1"))
    expiry = row.get("Expiration Date") or ""
    coupon = _float(row.get("Fixed rate-Leg 1"))
    if not notional or len(expiry) != 10:
        return None
    try:
        years = (date.fromisoformat(expiry) - date.fromisoformat(day)).days / 365.25
    except ValueError:
        return None
    upfront = _float(row.get("Other payment amount")) if (row.get("Other payment type") or "") == "UFRO" else None
    spread, price = _float(row.get("Spread-Leg 1")), _float(row.get("Price"))
    if spread is not None:
        code = row.get("Spread notation-Leg 1")
        spread = spread * 10000 if code == "3" else spread  # 3 = decimal fraction; 4 = basis points
        if index and code == "1":  # the index quotes in price terms
            price, spread = price or _float(row.get("Spread-Leg 1")), None
    return {"day": day, "index": index, "ids": identifiers(row), "text": f"{row.get('Underlying Asset Name') or ''} | {row.get('UPI Underlier Name') or ''}",
            "seniority": "junior" if "SN Jr" in fisn else "senior", "years": round(years, 2), "coupon": coupon,
            "upfront": None if upfront is None else upfront / notional, "spread_bp": spread, "price": price,
            "notional": notional, "capped": "+" in (row.get("Notional amount-Leg 1") or ""),
            "ccy": row.get("Notional currency-Leg 1")}


def parse(blob: bytes, day: str) -> list[dict]:
    try:
        z = zipfile.ZipFile(io.BytesIO(blob))
        reader = csv.DictReader(io.TextIOWrapper(z.open(z.namelist()[0]), encoding="utf-8-sig", errors="replace"))
        return [t for row in reader if (t := trade(row, day))]
    except (zipfile.BadZipFile, IndexError, csv.Error) as e:
        raise SourceError(SOURCE, "arquivo do dia ilegível / unreadable daily file") from e


def assign(trades: list[dict]) -> tuple[list[dict], int]:
    """Give every trade its country (ISO-2, or "EM" for the CDX.EM index); returns (matched, unmatched count)."""
    learned: dict[str, str] = {}
    for t in trades:
        iso = country_of_text(t["text"])
        if iso:
            for i in t["ids"]:
                learned.setdefault(i, iso)
                learned.setdefault(i[:6] if not re.match(r"[A-Z]{2}[0-9A-Z]{9}[0-9]$", i) else i[:8], iso)
    out, unmatched = [], 0
    for t in trades:
        iso = "EM" if t["index"] else country_of_text(t["text"]) or country_of_ids(t["ids"], learned)
        if iso:
            out.append({**t, "country": iso})
        else:
            unmatched += 1
    return out, unmatched


def day_trades(dataset: str, day: date) -> list[dict]:
    """The sovereign CDS trades of one day ([] for a day without a file)."""
    def fetch():
        try:
            blob = get_bytes(dtcc_sdr.file_url(dataset, day), SOURCE, timeout=90)
        except SourceError as e:
            if e.status in (403, 404):
                return []
            raise
        return parse(blob, day.isoformat())

    ttl = TTL if day < date.today() - timedelta(days=2) else 3600
    data, _, _ = cached(f"sovcds:{dataset}:{day.isoformat()}", ttl, fetch)
    return data


def business_days(end: date, n: int) -> list[date]:
    out, d = [], end
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return out[::-1]
