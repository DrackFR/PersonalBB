"""UN Comtrade preview API (keyless): customs trade, reporter x partner, one HS heading (checked live 2026-11-25).

  https://comtradeapi.un.org/public/v1/preview/C/A/HS?period=2025&reporterCode=156,699&cmdCode=2709&flowCode=M

The preview answers at most 500 rows per call (about 5 reporters of one heading fit; a truncated answer is refused, never
used in part) and limits the rate (429 above ~1 call / 2 s). netWgt is kg, primaryValue US$; partner 0 = World. The figures
are what the reporter's customs published for that year: importers' side here, since several exporters hide partners."""

import urllib.parse

from .. import net
from ..kvcache import cached
from ..net import SourceError, get_json

SOURCE = "UN Comtrade"
API = "https://comtradeapi.un.org/public/v1/preview/C"
PAGE = "https://comtradeplus.un.org/"
TTL = 7 * 86400
CAP = 500
net.MIN_INTERVAL.setdefault(SOURCE, 2.0)


def parse(d) -> list[dict]:
    rows = d.get("data") if isinstance(d, dict) else None
    if rows is None:
        raise SourceError(SOURCE, "resposta sem data / response without data")
    if len(rows) >= CAP:
        raise SourceError(SOURCE, "resposta truncada em 500 linhas / answer truncated at 500 rows")
    out = []
    for r in rows:
        if r.get("partner2Code") not in (0, None) or r.get("motCode") not in (0, None) or r.get("customsCode") not in ("C00", None):
            continue  # only the all-modes, all-procedures total of each partner
        out.append({"reporter": r["reporterCode"], "partner": r["partnerCode"], "kg": r.get("netWgt") or None, "usd": r.get("primaryValue"),
                    "est": bool(r.get("isNetWgtEstimated")), "period": str(r.get("period") or "")})
    return out


def trade(hs: str, flow: str, period: str, reporters: tuple[int, ...], freq: str = "A") -> tuple[list[dict], str, bool]:
    if flow not in ("M", "X"):
        raise ValueError("flow: M | X")
    q = {"period": period, "reporterCode": ",".join(map(str, reporters)), "cmdCode": hs, "flowCode": flow}
    key = f"dset:comtrade:v1:{freq}:{hs}:{flow}:{period}:{'-'.join(map(str, reporters))}"
    return cached(key, TTL, lambda: parse(get_json(f"{API}/{freq}/HS?{urllib.parse.urlencode(q, safe=',')}", SOURCE, timeout=40)))


def test() -> str:
    rows, _, _ = trade("2709", "M", "2024", (392,))
    if not rows:
        raise SourceError(SOURCE, "sem linhas / no rows")
    return f"Japão, petróleo 2024: {len(rows)} parceiros"
