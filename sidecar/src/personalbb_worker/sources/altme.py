"""alternative.me Crypto Fear & Greed Index (keyless): one value 0–100 per UTC day since 2018-02.

The index blends BTC volatility and drawdown, momentum/volume, social media, dominance and search trends (the
provider's own weights; surveys paused). It is about Bitcoin-led crypto sentiment, not DeFi in particular.
Free API; the provider asks for attribution next to the data ("Fonte: alternative.me").
"""

import json

from ..net import SourceError, get_bytes

SOURCE = "alternative.me"
URL = "https://api.alternative.me/fng/"
ATTRIBUTION = "Crypto Fear & Greed Index — alternative.me"

# The provider's bands (value → label), in Portuguese for the UI.
BANDS = [(25, "Medo extremo", "Extreme Fear"), (46, "Medo", "Fear"), (55, "Neutro", "Neutral"),
         (76, "Ganância", "Greed"), (101, "Ganância extrema", "Extreme Greed")]


def band(v: float | None) -> tuple[str | None, str | None]:
    if v is None:
        return None, None
    for hi, pt, en in BANDS:
        if v < hi:
            return pt, en
    return BANDS[-1][1], BANDS[-1][2]


def fetch(limit: int = 0):
    """limit=0 → the whole history (~3 000 days, ~300 KB)."""
    try:
        return json.loads(get_bytes(f"{URL}?limit={int(limit)}&format=json", SOURCE, timeout=30).decode("utf-8"))
    except ValueError as e:
        raise SourceError(SOURCE, f"resposta inválida ({e.__class__.__name__}) / invalid response ({e.__class__.__name__})") from None


def parse(raw: dict) -> dict:
    """→ {"history": [[YYYY-MM-DD, value]] oldest first, "next_update_s"}. Raises SourceError on an API error."""
    from .defillama import day
    raw = raw or {}
    err = (raw.get("metadata") or {}).get("error")
    if err:
        raise SourceError(SOURCE, str(err))
    pts: dict[str, int] = {}
    nxt = None
    for p in raw.get("data") or []:
        try:
            v = int(p["value"])
            d = day(p["timestamp"])
        except (KeyError, TypeError, ValueError):
            continue
        pts[d] = v
        if p.get("time_until_update") is not None and nxt is None:
            try:
                nxt = int(p["time_until_update"])
            except (TypeError, ValueError):
                pass
    return {"history": [[d, pts[d]] for d in sorted(pts)], "next_update_s": nxt}
