"""Bank FX forecasts published openly, keyless.

  ING THINK "FX Talking" (monthly, four articles: G10, EMEA, LatAm, Asia) - per pair: spot reference, one-month bias
    and 1M / 3M / 6M / 12M forecasts, in plain HTML. https://think.ing.com/articles/{region}-fx-talking-{month}-{year}/
    (robots.txt disallows only /sign-up, checked 2026-12-12). Horizons count from the article's publication date.
  Scotiabank Economics "Foreign Exchange Outlook" (monthly PDF) - year-end forecasts for three years and nine
    quarter-ends for majors and BRL, MXN, CLP, PEN; the table sits in a PDF Form XObject, read with pdftext.
    https://www.scotiabank.com/content/dam/scotiabank/sub-brands/scotiabank-economics/english/documents/foreign-exchange-outlook/

Only these two: other banks' forecast pages are behind click-through disclaimers or forbid automated reading, so they
are not fetched. Forecasts are the publishers' own; each row keeps its publisher and date. Fetched at most twice a day."""

import html
import math
import re
from datetime import date, timedelta

from .. import config, pdftext
from ..kvcache import cached
from ..net import SourceError, get_bytes

ING = "ING THINK"
SCOTIA = "Scotiabank Economics"
ING_REGIONS = ("g10", "emea", "latam", "asia")
ING_URL = "https://think.ing.com/articles/{region}-fx-talking-{month}-{year}/"
SCOTIA_URL = ("https://www.scotiabank.com/content/dam/scotiabank/sub-brands/scotiabank-economics/english/documents/"
              "foreign-exchange-outlook/fxoutlook{month}{year}.pdf")
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
BACK = 4          # months looked back for the latest issue
TTL = 12 * 3600
HORIZONS = {"1M": 30, "3M": 91, "6M": 183, "12M": 365}


def _issues(today: date) -> list[tuple[str, int]]:
    out, y, m = [], today.year, today.month
    for _ in range(BACK):
        out.append((MONTHS[m - 1], y))
        m -= 1
        if not m:
            y, m = y - 1, 12
    return out


def _num(s: str) -> float | None:
    try:
        v = float(s.replace(",", "").strip())
    except ValueError:
        return None
    return v if math.isfinite(v) and v > 0 else None


def parse_ing(text: str) -> dict:
    """{"published", "title", "rows": [{pair, spot, bias, values}]} of one article."""
    published = re.search(r'"datePublished"\s*:\s*"(\d{4}-\d{2}-\d{2})', text)
    title = re.search(r"<title>(.*?)</title>", text, re.S)
    rows = []
    for body in re.findall(r"<tbody>(.*?)</tbody>", text, re.S):
        pair = re.search(r'class="currencies">\s*([A-Z]{3})\s*/\s*([A-Z]{3})', body)
        if not pair:
            continue
        spot = re.search(r'class="spot_reference">([^<]+)<', body)
        bias = re.search(r'class="ahead_bias">([^<]+)<', body)
        values = {}
        for label, cls in (("1M", "range_1q"), ("3M", "range_2q"), ("6M", "range_3q"), ("12M", "range_year")):
            m = re.search(rf'class="{cls}">([^<]*)<', body)
            v = _num(html.unescape(m.group(1))) if m else None
            if v:
                values[label] = v
        if values:
            rows.append({"pair": pair.group(1) + pair.group(2), "spot": _num(spot.group(1)) if spot else None,
                         "bias": html.unescape(bias.group(1)).strip() if bias else None, "values": values})
    if not rows or not published:
        raise SourceError(ING, "artigo sem a tabela de previsões / article without the forecast table")
    name = html.unescape(title.group(1)).split("|")[0].strip() if title else "FX Talking"
    return {"published": published.group(1), "title": name, "rows": rows}


def _form_runs(objs: dict, num: int) -> list[tuple[float, float, str]]:
    """(y, x, text) of one Form XObject (pdftext.extract only walks pages)."""
    body, stream = objs[num]
    fonts = pdftext._font_map(objs, body)

    def font(n):
        fbody = objs.get(n, (b"", None))[0]
        two = b"Identity-H" in fbody or b"/Type0" in fbody
        tu = pdftext._ref(fbody, b"ToUnicode")
        return (2 if two else 1, pdftext.cmap(objs[tu][1] or b"") if tu in objs and objs[tu][1] else {})

    cur, lx, ly, tx, ty, lead, out = (1, {}), 0.0, 0.0, 0.0, 0.0, 0.0, []
    for op, a in pdftext.ops(stream):
        if op == "BT":
            lx = ly = tx = ty = 0.0
        elif op == "Tf" and a:
            cur = font(fonts[a[0]]) if a[0] in fonts else (1, {})
        elif op == "Tm":
            lx, ly = a[-2], a[-1]
            tx, ty = lx, ly
        elif op in ("Td", "TD"):
            lx, ly = lx + a[-2], ly + a[-1]
            tx, ty = lx, ly
        elif op == "T*":
            ly -= lead
            tx, ty = lx, ly
        if op in ("Tj", "TJ", "'", '"') and a:
            seq = a[-1] if isinstance(a[-1], list) else [a[-1]]
            text = "".join(pdftext._decode(p, cur) if isinstance(p, (bytes, bytearray)) else (" " if isinstance(p, float) and p < -200 else "")
                           for p in seq)
            if text.strip():
                out.append((round(ty, 1), round(tx, 1), text.strip()))
    return out


def lines_of(runs: list[tuple[float, float, str]]) -> list[str]:
    rows: dict[float, list] = {}
    for y, x, t in runs:
        rows.setdefault(y, []).append((x, t))
    return [" ".join(t for _, t in sorted(rows[y])) for y in sorted(rows, reverse=True)]


ROW = re.compile(r"\b([A-Z]{6})\s+((?:[\d,]*\.?\d+\s+){11}[\d,]*\.?\d+)")


def parse_scotia_table(lines: list[str]) -> list[dict]:
    """Rows "EURUSD a a a q q q q q q q q q": three year-ends, then nine quarter-ends from Q4 of the first year."""
    years = None
    for line in lines:
        got = re.findall(r"\b(20\d{2})f\b", line)
        if len(got) >= 3:
            years = [int(x) for x in got[:3]]
            break
    if not years:
        return []
    quarters = [f"{years[0]}Q4"] + [f"{y}Q{k}" for y in years[1:] for k in range(1, 5)]
    out, seen = [], set()
    for line in lines:
        for m in ROW.finditer(line):
            pair, cells = m.group(1), [_num(c) for c in m.group(2).split()]
            if pair in seen or len(cells) != 12:
                continue
            seen.add(pair)
            out.append({"pair": pair, "annual": {str(y): v for y, v in zip(years, cells[:3]) if v},
                        "quarters": {k: v for k, v in zip(quarters, cells[3:]) if v}})
    return out


def parse_scotia(data: bytes) -> dict:
    try:
        objs = pdftext.objects(data)
    except (ValueError, pdftext.PdfError) as e:
        raise SourceError(SCOTIA, f"PDF ilegível / unreadable PDF: {e}") from e
    rows: list[dict] = []
    for n, (body, stream) in sorted(objs.items()):
        if stream and re.search(rb"/Subtype\s*/Form", body):
            rows = parse_scotia_table(lines_of(_form_runs(objs, n)))
            if rows:
                break
    if not rows:
        raise SourceError(SCOTIA, "tabela de previsões não encontrada no PDF / forecast table not found in the PDF")
    return {"rows": rows}


def quarter_end(label: str) -> date:
    y, q = int(label[:4]), int(label[-1])
    return date(y + (q == 4), (q * 3) % 12 + 1, 1) - timedelta(days=1)


# ------------------------------------------------------------------ fetching

def _ing_issue(region: str, today: date) -> dict:
    last: SourceError | None = None
    for month, year in _issues(today):
        url = ING_URL.format(region=region, month=month.lower(), year=year)
        try:
            got = parse_ing(get_bytes(url, ING, timeout=30).decode("utf-8", "replace"))
        except SourceError as e:
            last = e
            continue
        return {**got, "url": url, "issue": f"{month} {year}", "region": region}
    raise last or SourceError(ING, "sem edição recente / no recent issue")


def _scotia_issue(today: date) -> dict:
    last: SourceError | None = None
    for month, year in _issues(today):
        url = SCOTIA_URL.format(month=month, year=year)
        try:
            got = parse_scotia(get_bytes(url, SCOTIA, timeout=40))
        except SourceError as e:
            last = e
            continue
        # the issue date is printed on page 1 as vector text on some months: the month of the file is what is certain
        return {**got, "url": url, "issue": f"{month} {year}", "published": date(year, MONTHS.index(month) + 1, 5).isoformat(),
                "published_approx": True}
    raise last or SourceError(SCOTIA, "sem edição recente / no recent issue")


def synthetic_ing(region: str) -> dict:
    pairs = {"g10": ["EURUSD", "USDJPY"], "emea": ["EURPLN", "USDZAR", "USDTRY"], "latam": ["USDBRL", "USDMXN", "USDCLP"],
             "asia": ["USDCNY", "USDKRW", "USDINR"]}[region]
    base = {"EURUSD": 1.12, "USDJPY": 158.0, "EURPLN": 4.36, "USDZAR": 17.5, "USDTRY": 52.0, "USDBRL": 5.7, "USDMXN": 19.8,
            "USDCLP": 1000.0, "USDCNY": 6.7, "USDKRW": 1300.0, "USDINR": 92.0}
    today = date.today()
    return {"published": (today - timedelta(days=20)).isoformat(), "title": f"{region.upper()} FX Talking", "url": "", "issue": "fixture",
            "region": region, "rows": [{"pair": p, "spot": base[p], "bias": "Neutral",
                                        "values": {h: round(base[p] * (1 + 0.004 * i), 4) for i, h in enumerate(HORIZONS, 1)}} for p in pairs]}


def synthetic_scotia() -> dict:
    y = date.today().year
    quarters = [f"{y}Q4"] + [f"{a}Q{k}" for a in (y + 1, y + 2) for k in range(1, 5)]
    base = {"USDBRL": 5.4, "EURUSD": 1.17, "USDMXN": 19.0, "USDCLP": 950.0}
    return {"issue": "fixture", "published": date.today().replace(day=1).isoformat(), "published_approx": True, "url": "",
            "rows": [{"pair": p, "annual": {str(y + i): round(v * (1 + 0.01 * i), 2) for i in range(3)},
                      "quarters": {k: round(v * (1 + 0.003 * i), 2) for i, k in enumerate(quarters)}} for p, v in base.items()]}


def ing(region: str) -> tuple[dict, str | None, bool]:
    if config.MODE == "fixtures":
        return synthetic_ing(region), None, False
    return cached(f"fxfc:ing:{region}", TTL, lambda: _ing_issue(region, date.today()))


def scotia() -> tuple[dict, str | None, bool]:
    if config.MODE == "fixtures":
        return synthetic_scotia(), None, False
    return cached("fxfc:scotia", TTL, lambda: _scotia_issue(date.today()))


def all_issues(errors: list[str]) -> list[dict]:
    """[{source, region, published, issue, url, stale, ingested_at, rows}] of every publication that answered."""
    out = []
    for region in ING_REGIONS:
        try:
            got, ingested, stale = ing(region)
            out.append({**got, "source": ING, "ingested_at": ingested, "stale": stale})
        except SourceError as e:
            errors.append(f"{ING} {region}: {e}")
    try:
        got, ingested, stale = scotia()
        out.append({**got, "source": SCOTIA, "region": "majors", "ingested_at": ingested, "stale": stale})
    except SourceError as e:
        errors.append(f"{SCOTIA}: {e}")
    return out


def horizon_points(issue: dict, row: dict) -> list[tuple[str, float, str]]:
    """[(date the forecast is for, value, label)] of one row."""
    if issue["source"] == ING:
        base = date.fromisoformat(issue["published"])
        return [((base + timedelta(days=HORIZONS[h])).isoformat(), v, h) for h, v in row["values"].items()]
    points = [(quarter_end(k).isoformat(), v, f"Q{k[-1]}-{k[2:4]}") for k, v in row["quarters"].items()]
    quarter_dates = {d for d, _, _ in points}
    points += [(f"{y}-12-31", v, y) for y, v in row["annual"].items() if f"{y}-12-31" not in quarter_dates]
    return sorted(points)
