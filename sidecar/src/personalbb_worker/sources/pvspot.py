"""InfoLink Consulting's public weekly spot prices of the solar chain, no key (format checked live on 2026-12-12).

  https://www.infolink-group.com/spot-price/   one page, updated on Wednesdays: a <div class="date"> and one table per
  stage (polysilicon per kg, wafer per piece, cell and module per watt) with item, high, low, average, change % and
  change in price. Items are quoted in USD or RMB as their name says.

Only what the page shows to anyone is read. Rows marked with a padlock are the paid tier and are skipped, and so is the
"Price History" chart, which the page labels premium even though its numbers travel in the HTML: the history here is
the weekly values this app has itself seen. robots.txt allows the page; the terms of use ask that the source be cited.
Fixtures mode returns a small deterministic set."""

import html
import json
import re
from datetime import datetime

from .. import config, store
from ..kvcache import cached
from ..net import SourceError, get_bytes, now_iso

SOURCE = "InfoLink"
URL = "https://www.infolink-group.com/spot-price/"
TTL = 12 * 3600
HISTORY_KEY = "pvmo:spot:history"
KEEP_WEEKS = 520
_NOISE = re.compile(r"<script\b.*?</script>|<style\b.*?</style>|<!--.*?-->", re.S | re.I)
_DATE = re.compile(r'<div class="date[^"]*">\s*([A-Z][a-z]+ \d{1,2}, \d{4})\s*</div>')
_TABLE = re.compile(r"<table\b.*?</table>", re.S)
_STAGE = re.compile(r"<caption\b.*?<strong[^>]*>(.*?)</strong>(?:.*?<small[^>]*>(.*?)</small>)?", re.S)
_ROW = re.compile(r"<tr\b.*?</tr>", re.S)
_CELL = re.compile(r"<t[hd]\b.*?</t[hd]>", re.S)


def _text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment or "")).split())


def _num(s: str) -> float | None:
    try:
        return float(s.replace(",", ""))
    except ValueError:
        return None


def parse(page: str) -> dict:
    """{"date": ISO, "rows": [{stage, unit, item, currency, high, low, avg, chg_pct, chg}]} of the visible tables."""
    clean = _NOISE.sub("", page)
    found = _DATE.search(clean)
    if not found:
        raise SourceError(SOURCE, "página sem data de referência / page without a reference date")
    day = datetime.strptime(found.group(1), "%B %d, %Y").date().isoformat()
    rows = []
    for table in _TABLE.findall(clean):
        head = _STAGE.search(table)
        if not head:
            continue
        stage, unit = _text(head.group(1)), _text(head.group(2) or "").strip("（）() ")
        for tr in _ROW.findall(table):
            cells = [_text(c) for c in _CELL.findall(tr)]
            if len(cells) < 6 or "🔒" in "".join(cells[1:4]):
                continue
            avg = _num(cells[3])
            if avg is None:
                continue
            item = re.sub(r"^Polysilicon Price - ", "", cells[0])
            currency = "USD" if re.search(r"\(USD|USD,|EUR", item) else "RMB" if re.search(r"RMB", item) else ""
            if "EUR" in item:
                currency = "EUR"
            elif not currency and ("project" in item or "BC Module" in item):
                currency = "RMB"  # the Chinese project table quotes in RMB and names no currency
            rows.append({"stage": stage, "unit": unit, "item": item, "currency": currency, "high": _num(cells[1]),
                         "low": _num(cells[2]), "avg": avg, "chg_pct": _num(cells[4]), "chg": _num(cells[5])})
    if not rows:
        raise SourceError(SOURCE, "nenhuma linha de preço visível; o formato mudou? / no visible price row; format changed?")
    return {"date": day, "rows": rows}


def _fetch() -> dict:
    return parse(get_bytes(URL, SOURCE, timeout=60).decode("utf-8", "replace"))


def remember(snapshot: dict) -> dict:
    """Adds this week's averages to the stored history and returns it: {item: [[date, avg], …]} oldest first."""
    try:
        history = json.loads(store.kv_get(HISTORY_KEY) or "{}")
    except ValueError:
        history = {}
    changed = False
    for row in snapshot["rows"]:
        series = dict(history.get(row["item"]) or [])
        if series.get(snapshot["date"]) != row["avg"]:
            series[snapshot["date"]] = row["avg"]
            history[row["item"]] = [list(x) for x in sorted(series.items())][-KEEP_WEEKS:]
            changed = True
    if changed:
        store.kv_set(HISTORY_KEY, json.dumps(history, ensure_ascii=False))
    return history


def _fixture() -> dict:
    def row(stage, unit, item, currency, avg, chg):
        return {"stage": stage, "unit": unit, "item": item, "currency": currency, "high": round(avg * 1.08, 4),
                "low": round(avg * 0.92, 4), "avg": avg, "chg_pct": chg, "chg": round(avg * chg / 100, 4)}
    return {"date": "2026-01-07", "rows": [
        row("Polysilicon", "kg", "Mono-grade polysilicon (USD)", "USD", 18.0, 0.0),
        row("N Type Wafer", "pc", "Mono N Type Wafer - 182-183.75mm / 130µm (USD)", "USD", 0.13, -3.8),
        row("N Type Cell", "W", "TOPCon Cell - China export - 182-183.75mm / 25.4%+ (USD)", "USD", 0.041, -2.4),
        row("N Type Module", "W", "182*182-210mm/210mm Mono TOPCon Module (USD)", "USD", 0.11, -1.8)]}


def spot() -> tuple[dict, dict, str, bool]:
    """(this week's snapshot, history by item, ingested_at, stale)."""
    if config.MODE == "fixtures":
        snap = _fixture()
        return snap, {r["item"]: [["2025-12-31", round(r["avg"] * 1.02, 4)], [snap["date"], r["avg"]]] for r in snap["rows"]}, now_iso(), False
    snap, ingested, stale = cached("pvmo:spot", TTL, _fetch)
    return snap, remember(snap), ingested, stale


def test() -> str:
    snap, _, _, _ = spot()
    return f"{len(snap['rows'])} preços de {snap['date']}"
