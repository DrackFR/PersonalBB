"""iShares Canada fund holdings (BlackRock, keyless CSV): the member list of an index that no free index feed publishes.

XIC (iShares Core S&P/TSX Capped Composite) holds every member of the S&P/TSX Composite (the capped index has the same
constituents, only the weights are capped), so its holdings file is the S&P/TSX member list WEI counts advancers and
decliners over. The file is the fund's daily holdings ("Fund Holdings as of" line, a blank line, then a header row);
only equity lines listed on the Toronto Stock Exchange are kept, and warrants, rights or placeholder lines that a
corporate action leaves in the fund for a few days are dropped (they are not index members). Kept a day (net.cached_file).
"""

import csv
import io
import re

from ..net import SourceError, cached_file

SOURCE = "iShares Canada"
URL = "https://www.blackrock.com/ca/investors/en/products/239837/ishares-sptsx-capped-composite-index-etf"
FILES = {"XIC": URL + "/1464253357814.ajax?fileType=csv&fileName=XIC_holdings&dataType=fund"}
TTL = 86400
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/130.0 Safari/537.36")
_TICKER = re.compile(r"^[A-Z][A-Z0-9]*(\.[A-Z]{1,2})?$")
_NOT_SHARES = {"WT", "RT", "WS", "R"}


def parse(text: str) -> tuple[list[dict], str | None]:
    """(rows, as_of) of a holdings CSV: [{ticker, name, weight}] in file order (largest weight first)."""
    lines = text.lstrip("﻿").splitlines()
    as_of = None
    head = None
    for i, line in enumerate(lines):
        if line.startswith("Fund Holdings as of"):
            m = re.search(r'"([^"]+)"', line)
            as_of = m.group(1) if m else None
        if line.startswith("Ticker,"):
            head = i
            break
    if head is None:
        raise SourceError(SOURCE, "arquivo de carteira sem cabeçalho (o formato mudou?) / holdings file without a header row (did the format change?)")
    out, seen = [], set()
    for r in csv.DictReader(io.StringIO("\n".join(lines[head:]))):
        tk = (r.get("Ticker") or "").strip().upper().replace(" ", ".")
        if r.get("Asset Class") != "Equity" or r.get("Exchange") != "Toronto Stock Exchange":
            continue
        if not _TICKER.match(tk) or tk.rpartition(".")[2] in _NOT_SHARES and "." in tk or tk in seen:
            continue
        seen.add(tk)
        try:
            w = float((r.get("Weight (%)") or "").replace(",", ""))
        except ValueError:
            w = None
        out.append({"ticker": tk, "name": (r.get("Name") or "").strip(), "weight": w})
    return out, as_of


def holdings(fund: str) -> dict:
    """{"rows": [...], "as_of": "Nov 25, 2026", "stale": bool} of one fund of FILES."""
    path, meta = cached_file(FILES[fund], SOURCE, f"{fund.lower()}_holdings.csv", TTL, headers={"User-Agent": UA})
    rows, as_of = parse(path.read_text(encoding="utf-8-sig", errors="replace"))
    if len(rows) < 50:
        raise SourceError(SOURCE, f"carteira do {fund} com só {len(rows)} ações / {fund} holdings with only {len(rows)} shares")
    return {"rows": rows, "as_of": as_of, "stale": bool(meta.get("stale"))}


def tsx_composite() -> list[str]:
    """S&P/TSX Composite members as TradingView symbols ('TSX:RY', 'TSX:TECK.B')."""
    return [f"TSX:{r['ticker']}" for r in holdings("XIC")["rows"]]
