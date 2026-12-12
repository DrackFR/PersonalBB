"""BARG: U.S. grain barge rates and the related AMS transport series (sources/ams_transport.py, keyless).

Routes (public data):
  GET /api/barg?years=               downbound barge rates by location (% of tariff, spot / 1 month / 3 months), US$ per
                                     short ton by river segment, Columbia–Snake rates
  GET /api/barg/basis?commodity=     cash grain basis by market (Gulf, PNW, interior), with history
  GET /api/barg/brazil               Brazil → China / Germany ocean freight and the truck rate for exported soybeans

Method: week-on-week = latest minus the previous observation; "year ago" = the observation closest to 52 weeks before
(within 10 days); 3-year average = mean of the observations within 10 days of the same date in each of the three prior
years (computed here, AMS publishes its own on the report). Percentile = share of the loaded history at or below the
latest value. Nothing is filled: a week without a quote stays blank."""

from datetime import date, timedelta
from statistics import mean

from . import config
from .net import SourceError
from .sources import ams_transport as ams

WINDOW = 10  # days around a target date
COMMODITIES = ("Corn", "Soybeans", "Soft Red Winter Wheat", "Hard Red Winter Wheat", "Hard Red Spring Wheat", "Sorghum")


def _years(q: dict, default: int = 4, top: int = 10) -> int:
    try:
        n = int(q.get("years") or default)
    except ValueError:
        raise ValueError("years: 1-10") from None
    if not 1 <= n <= top:
        raise ValueError(f"years: 1-{top}")
    return n


def near(series: list[tuple[str, float]], target: date, window: int = WINDOW) -> float | None:
    """The value closest to `target`, if within `window` days."""
    best = None
    for d, v in series:
        gap = abs((date.fromisoformat(d) - target).days)
        if gap <= window and (best is None or gap < best[0]):
            best = (gap, v)
    return best[1] if best else None


def percentile(values: list[float], x: float) -> float | None:
    return sum(v <= x for v in values) / len(values) if values else None


def stats(series: list[tuple[str, float]]) -> dict | None:
    if not series:
        return None
    last_date, last = series[-1]
    day = date.fromisoformat(last_date)
    prev = series[-2][1] if len(series) > 1 else None
    year_ago = near(series, day - timedelta(days=364))
    past = [v for k in (1, 2, 3) if (v := near(series, day - timedelta(days=364 * k))) is not None]
    avg3 = mean(past) if len(past) == 3 else None
    return {"date": last_date, "last": last, "prev": prev, "change": last - prev if prev is not None else None,
            "year_ago": year_ago, "yoy": last / year_ago - 1 if year_ago else None, "avg3": avg3,
            "vs_avg3": last / avg3 - 1 if avg3 else None, "percentile": percentile([v for _, v in series], last)}


def _table(series: dict[str, list]) -> list[dict]:
    return [{"name": name, **stats(s), "series": s} for name, s in sorted(series.items()) if s]


def _load(out: dict, label: str, dataset: str, years: int, key: str, value: str, date_col: str = "date", extra: str = "") -> list[dict]:
    try:
        data, ingested, stale = ams.rows(dataset, years, extra)
    except SourceError as e:
        out["errors"].append(f"{label}: {e}")
        return []
    out["ingested_at"] = min(filter(None, (out.get("ingested_at"), ingested)), default=None)
    out["stale"] = out.get("stale") or stale
    return _table(ams.series(data, key, value, date_col))


def _envelope() -> dict:
    return {"errors": [], "ingested_at": None, "stale": False, "source": ams.SOURCE, "url": ams.PAGE,
            "fixture": config.MODE == "fixtures"}


def rates(q: dict) -> dict:
    years = _years(q)
    out = _envelope()
    out["years"] = years
    out["spot"] = _load(out, "spot", "spot", years, "location", "rate")
    # forward curve: only the latest quote per location matters next to the spot rate
    out["fwd1"] = _load(out, "1 mês / 1 month", "fwd1", 1, "location", "rate")
    out["fwd3"] = _load(out, "3 meses / 3 months", "fwd3", 1, "location", "rate")
    out["ton"] = _load(out, "US$/t", "ton", years, "river_system_location", "price_per_ton")
    out["pnw"] = _load(out, "Columbia–Snake", "pnw", years, "ports", "price_per_ton")
    curve = []
    ahead = {name: {r["name"]: r["last"] for r in out[name]} for name in ("fwd1", "fwd3")}
    for r in out["spot"]:
        curve.append({"name": r["name"], "spot": r["last"], "fwd1": ahead["fwd1"].get(r["name"]), "fwd3": ahead["fwd3"].get(r["name"])})
    out["curve"] = curve
    if not out["spot"] and not out["ton"]:
        raise LookupError("; ".join(out["errors"]) or "sem cotações de barcaça / no barge rates")
    return out


def basis_series(data: list[dict]) -> dict[str, list[tuple[str, float]]]:
    """{market: [(date, average basis in US$/bu)]}: several bids of a market in a week are averaged."""
    acc: dict = {}
    for r in data:
        market, d = str(r.get("market_name") or "").strip(), str(r.get("date") or "")[:10]
        try:
            v = float(r.get("basis"))
        except (TypeError, ValueError):
            continue
        if market and d:
            cell = acc.setdefault(market, {}).setdefault(d, [0.0, 0])
            cell[0] += v
            cell[1] += 1
    return {m: sorted((d, round(t / n, 4)) for d, (t, n) in days.items()) for m, days in acc.items()}


def basis(q: dict) -> dict:
    commodity = q.get("commodity") or "Soybeans"
    if commodity not in COMMODITIES:
        raise ValueError(f"commodity: {' | '.join(COMMODITIES)}")
    years = _years(q, 3, 5)
    out = _envelope()
    out.update(commodity=commodity, commodities=list(COMMODITIES), unit="US$/bu")
    try:
        data, ingested, stale = ams.rows("basis", years, f"commodity = '{commodity}'")
    except SourceError as e:
        raise LookupError(str(e)) from None
    if config.MODE == "fixtures":
        data = [r for r in data if r.get("commodity") == commodity]
    out.update(ingested_at=ingested, stale=stale, markets=_table(basis_series(data)))
    if not out["markets"]:
        raise LookupError(f"sem base para {commodity} / no basis for {commodity}")
    return out


def brazil(q: dict) -> dict:
    years = _years(q, 5)
    out = _envelope()
    acc: dict = {}
    try:
        data, ingested, stale = ams.rows("ocean_br", years)
        out.update(ingested_at=ingested, stale=stale)
        for r in data:
            d, rate = str(r.get("quarter_ending_date") or "")[:10], r.get("rate")
            route = f"{r.get('port') or '?'} → {r.get('destination') or '?'}"
            try:
                acc.setdefault(route, {})[d] = float(rate)
            except (TypeError, ValueError):
                continue
    except SourceError as e:
        out["errors"].append(f"frete marítimo / ocean freight: {e}")
    out["ocean"] = _table({k: sorted(v.items()) for k, v in acc.items()})
    truck: list = []
    try:
        data, _, _ = ams.rows("truck_br", years)
        series = sorted((str(r.get("month_year") or "")[:10], float(r["freight_price"])) for r in data if r.get("freight_price"))
        truck = _table({"Brasil (soja exportada / exported soybeans)": series}) if series else []
    except SourceError as e:
        out["errors"].append(f"caminhão / truck: {e}")
    except (TypeError, ValueError):
        out["errors"].append("caminhão: formato inesperado / truck: unexpected format")
    out["truck"] = truck
    out["units"] = {"ocean": "US$/t", "truck": "US$/t por 100 milhas / per metric ton per 100 miles"}
    if not out["ocean"] and not out["truck"]:
        raise LookupError("; ".join(out["errors"]) or "sem frete do Brasil / no Brazil freight")
    return out


ROUTES_GET = [
    (r"^/api/barg$", rates),
    (r"^/api/barg/basis$", basis),
    (r"^/api/barg/brazil$", brazil),
]
ROUTES_POST: list = []
