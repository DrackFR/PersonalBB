"""European power: energy-charts.info (Fraunhofer ISE, CC BY 4.0; data of ENTSO-E / SMARD) and Elexon BMRS (GB).

  https://api.energy-charts.info/cbpf?country=de[&start=&end=]   cross-border physical flows, GW, 15-min; + = import
  https://api.energy-charts.info/price?bzn=DE-LU[&start=&end=]   day-ahead price, EUR/MWh
  https://data.elexon.co.uk/bmrs/api/v1/generation/outturn/interconnectors   GB interconnectors, MW per half hour; + = import
Keyless, checked live 2026-11-25."""

import urllib.parse
from datetime import date, datetime, timedelta, timezone

from .. import net
from ..kvcache import cached
from ..net import SourceError, get_json

SOURCE = "energy-charts.info"
ELEXON = "Elexon BMRS"
API = "https://api.energy-charts.info"
PAGE = "https://www.energy-charts.info/"
ELEXON_API = "https://data.elexon.co.uk/bmrs/api/v1/generation/outturn/interconnectors"
ELEXON_PAGE = "https://bmrs.elexon.co.uk/interconnectors"
TTL = 1800
net.MIN_INTERVAL.setdefault(SOURCE, 2.0)  # it answers 429 to a burst of ~8 calls


def _day(ts) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).date().isoformat()


def cet_offset(ts: float) -> int:
    """Seconds of Central European time ahead of UTC (EU rule: summer time from the last Sunday of March to the last of
    October, 01:00 UTC); no time-zone database needed."""
    d = datetime.fromtimestamp(ts, timezone.utc)

    def last_sunday(month: int) -> datetime:
        x = datetime(d.year, month, 31, 1, tzinfo=timezone.utc)
        return x - timedelta(days=(x.weekday() + 1) % 7)
    return 7200 if last_sunday(3) <= d < last_sunday(10) else 3600


def parse_cbpf(d) -> dict:
    """{partner: {"daily": {day: mean GW}, "last": GW, "at": iso}} — null points are skipped, never zero."""
    secs = d.get("unix_seconds") or []
    out = {}
    for c in d.get("countries") or []:
        name = c.get("name")
        pts = [(s, v) for s, v in zip(secs, c.get("data") or []) if isinstance(v, (int, float))]
        if not name or name == "sum" or not pts:
            continue
        acc: dict[str, list] = {}
        for s, v in pts:
            acc.setdefault(_day(s), []).append(v)
        out[name] = {"daily": {k: round(sum(v) / len(v), 4) for k, v in acc.items()}, "last": pts[-1][1],
                     "at": datetime.fromtimestamp(pts[-1][0], timezone.utc).isoformat(timespec="minutes")}
    if not out:
        raise SourceError(SOURCE, "sem fluxos / no flows")
    return out


def cbpf(country: str, days: int = 30) -> tuple[dict, str, bool]:
    end = date.today()
    q = {"country": country, "start": (end - timedelta(days=days)).isoformat(), "end": end.isoformat()}
    return cached(f"line:ec:cbpf:{country}:{days}", TTL, lambda: parse_cbpf(get_json(f"{API}/cbpf?{urllib.parse.urlencode(q)}", SOURCE, timeout=40)))


def parse_price(d) -> dict[str, float]:
    """Daily mean of the day-ahead price (days with at least 20 points)."""
    acc: dict[str, list] = {}
    for s, v in zip(d.get("unix_seconds") or [], d.get("price") or []):
        if isinstance(v, (int, float)):
            acc.setdefault(_day(s + cet_offset(s)), []).append(v)  # delivery day
    out = {k: round(sum(v) / len(v), 2) for k, v in sorted(acc.items()) if len(v) >= 20}
    if not out:
        raise SourceError(SOURCE, "sem preços / no prices")
    return out


def price(zone: str, start: str, end: str) -> tuple[dict, str, bool]:
    q = {"bzn": zone, "start": start, "end": end}
    return cached(f"dset:ec:price:{zone}:{start}:{end}", 6 * 3600, lambda: parse_price(get_json(f"{API}/price?{urllib.parse.urlencode(q)}", SOURCE, timeout=40)))


def parse_interconnectors(d) -> dict:
    """{name: {"daily": {day: mean MW}, "last": MW, "at": iso}}."""
    rows = d.get("data") if isinstance(d, dict) else None
    if not rows:
        raise SourceError(ELEXON, "sem dados / no data")
    pts: dict[str, dict[str, float]] = {}
    for r in rows:
        if isinstance(r.get("generation"), (int, float)) and r.get("interconnectorName") and r.get("startTime"):
            pts.setdefault(r["interconnectorName"], {})[r["startTime"]] = float(r["generation"])
    out = {}
    for name, by in pts.items():
        acc: dict[str, list] = {}
        for at, v in by.items():
            acc.setdefault(at[:10], []).append(v)
        last = max(by)
        out[name] = {"daily": {k: round(sum(v) / len(v), 1) for k, v in acc.items()}, "last": by[last], "at": last}
    return out


def interconnectors(days: int = 6) -> tuple[dict, str, bool]:
    end = date.today()
    q = {"settlementDateFrom": (end - timedelta(days=days)).isoformat(), "settlementDateTo": end.isoformat(), "format": "json"}
    return cached(f"line:elexon:ic:{days}", TTL, lambda: parse_interconnectors(get_json(f"{ELEXON_API}?{urllib.parse.urlencode(q)}", ELEXON, timeout=60)))


def test() -> str:
    d, _, _ = cbpf("de", 2)
    k = sorted(d)[0]
    return f"DE / {k} {d[k]['last']:.2f} GW ({d[k]['at']})"
