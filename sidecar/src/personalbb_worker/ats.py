"""ATS: weekly off-exchange volume of a US stock — FINRA OTC Transparency (sources/finra_ats.py).

Per week (Monday date): shares traded on alternative trading systems (ATS, dark pools) with the venues ranked, and
the non-ATS off-exchange volume (OTC: wholesalers / internalisers). Shares of consolidated volume divide by the week's
volume summed from our daily bars (markets.prices: Tiingo, then Polygon / Yahoo; as-traded shares, like FINRA's).
A week whose bars are missing or lack a volume gets volume = null and null shares.

Routes are exposed via ROUTES_GET for app.py to mount.
"""

from datetime import date, timedelta

from . import markets
from .sources import finra_ats

NOTE = ("FINRA OTC Transparency: volume semanal por ação, publicado com 2 (Tier 1) a 4 semanas (Tier 2) de atraso; "
        "ATS = sistemas alternativos (dark pools), OTC = fora de bolsa sem ATS (atacadistas). Participações sobre o "
        "volume consolidado da semana somado das nossas barras diárias. / FINRA OTC Transparency: weekly per stock, "
        "published with a 2 (Tier 1) to 4 week (Tier 2) delay; ATS = alternative trading systems (dark pools), "
        "OTC = non-ATS off-exchange (wholesalers). Shares of consolidated volume use the week's volume summed from "
        "our daily bars.")


def _daily_volume(r) -> tuple[dict[str, float | None], list[str]]:
    """{date: volume} of the security's daily bars (None where a bar has no volume), plus errors."""
    try:
        p = markets.prices(r)
    except Exception as e:  # noqa: BLE001 — consolidated volume is optional context
        return {}, [f"{r.id}: {e}"]
    return {b["date"]: b.get("volume") for b in p.get("bars") or [] if b.get("date")}, list(p.get("errors") or [])


def week_volume(daily: dict[str, float | None], monday: str) -> float | None:
    """Sum of Mon–Fri volumes of the week starting at `monday`; None without bars or when a bar lacks volume."""
    d0 = date.fromisoformat(monday)
    vols = [daily[d] for d in ((d0 + timedelta(days=i)).isoformat() for i in range(5)) if d in daily]
    if not vols or any(v is None for v in vols):
        return None
    return float(sum(vols)) or None


def _share(x, total):
    return x / total if x is not None and total else None


def view(data: dict, daily: dict[str, float | None]) -> list[dict]:
    out = []
    for w in data["weeks"]:
        vol = week_volume(daily, w["week"])
        out.append({**w, "volume": vol, "ats_share": _share(w.get("ats"), vol), "otc_share": _share(w.get("otc"), vol),
                    "venues": [{**v, "share": _share(v.get("shares"), vol)} for v in w.get("venues") or []]})
    return out


def h_ats(q, ticker):
    """Weekly ATS / non-ATS volume for one US stock. q: weeks= (1–26, default 8), refresh=1."""
    r = markets.route(ticker)
    if r is None or r.market != "US":
        raise LookupError("ATS: só ações dos EUA (FINRA) / ATS: US stocks only (FINRA)")
    try:
        n = max(1, min(int(q.get("weeks") or 8), finra_ats.MAX_WEEKS))
    except ValueError:
        raise ValueError("weeks: inteiro de 1 a 26 / weeks: integer from 1 to 26") from None
    data = finra_ats.weekly(r.symbol, n, q.get("refresh") == "1")
    errors = [data["error"]] if data.get("error") else []
    if not data["weeks"]:
        raise LookupError(f"{r.symbol}: sem volume ATS/OTC na FINRA nas últimas semanas / "
                          f"{r.symbol}: no FINRA ATS/OTC volume in recent weeks")
    daily, errs = _daily_volume(r)
    errors += errs
    weeks = view(data, daily)
    return {"market": "US", "ticker": r.id, "symbol": r.symbol, "name": data.get("name"), "latest": weeks[0],
            "weeks": weeks, "source": data["source"], "ingested_at": data.get("ingested_at"),
            "stale": data.get("stale", False), "errors": errors, "notes": [NOTE]}


ROUTES_GET = [
    (r"^/api/ats/([A-Za-z0-9.\-]+)$", h_ats),
]
