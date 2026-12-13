"""PGEO: where a company's revenue comes from, read from the XBRL of its latest SEC annual report.

The company facts API has no dimensions, so the breakdown is read from the filing itself: the XBRL instance
(`*_htm.xml`) and the label linkbase (`*_lab.xml`) of the newest 10-K, 20-F or 40-F. Three views, each from the facts
of the report's own fiscal year and the year before that carry exactly that dimension (the "operating segments"
consolidation member aside):

  geography  srt:StatementGeographicalAxis / ifrs-full:GeographicalAreasAxis  (revenue, and non-current assets)
  products   srt:ProductOrServiceAxis / ifrs-full:ProductsAndServicesAxis     (revenue)
  segments   us-gaap:StatementBusinessSegmentsAxis / ifrs-full:SegmentsAxis   (revenue and operating income)

Aggregate members ("Iron solutions" next to "Iron ore" and "Pellets") are dropped only when the members add up to more
than the reported total and the excess is exactly a few members that are each a sum of others; otherwise everything is
kept and the view says `overlapping`. Shares are of the reported total; what the members do not cover is not invented.

B3 companies with an ADR are read through the ADR's filing (ADRS); others answer `available: false`. The SEC needs the
user's contact (SEC_USER_AGENT). Parsed results are cached in kv by accession (`sec:segments:*`). Routes:
GET /api/pgeo/<ticker> (public data only). Fixtures mode: a synthetic company, no network.
"""

import itertools
import json
import re
import xml.etree.ElementTree as ET
from datetime import date
from io import BytesIO

from . import config, net
from .kvcache import cached
from .net import SourceError, now_iso
from .sources import edgar

ADRS = {"VALE3": "VALE", "PETR3": "PBR", "PETR4": "PBR", "SUZB3": "SUZ", "GGBR3": "GGB", "GGBR4": "GGB", "ABEV3": "ABEV",
        "BRKM3": "BAK", "BRKM5": "BAK", "CSNA3": "SID", "ITUB3": "ITUB", "ITUB4": "ITUB", "BBDC3": "BBD", "BBDC4": "BBD",
        "SBSP3": "SBS", "EMBR3": "ERJ", "VIVT3": "VIV", "TIMS3": "TIMB", "CPLE3": "ELP", "CPLE6": "ELP", "CMIG3": "CIG",
        "CMIG4": "CIG", "ELET3": "EBR", "ELET6": "EBR", "UGPA3": "UGP"}
FORMS = ("10-K", "20-F", "40-F")
AXES = {
    "geography": ("StatementGeographicalAxis", "GeographicalAreasAxis"),
    "products": ("ProductOrServiceAxis", "ProductsAndServicesAxis"),
    "segments": ("StatementBusinessSegmentsAxis", "SegmentsAxis"),
}
CONSOLIDATION = "ConsolidationItemsAxis"
REVENUE = ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "Revenue",
           "RevenueFromContractWithCustomerIncludingAssessedTax", "RevenueFromContractsWithCustomers", "SalesRevenueNet",
           "RevenuesNetOfInterestExpense")
ASSETS = ("NoncurrentAssets", "PropertyPlantAndEquipmentNet", "PropertyPlantAndEquipment", "LongLivedAssets")
OPERATING = ("OperatingIncomeLoss", "ProfitLossFromOperatingActivities")
NAMESPACES = ("us-gaap", "ifrs-full")
COUNTRIES = {"US": "United States", "CN": "China", "JP": "Japan", "BR": "Brazil", "DE": "Germany", "GB": "United Kingdom",
             "CA": "Canada", "MX": "Mexico", "IN": "India", "KR": "South Korea", "TW": "Taiwan", "HK": "Hong Kong",
             "SG": "Singapore", "FR": "France", "IT": "Italy", "ES": "Spain", "NL": "Netherlands", "CH": "Switzerland",
             "IE": "Ireland", "AU": "Australia", "AR": "Argentina", "CL": "Chile", "CO": "Colombia", "PE": "Peru",
             "IL": "Israel", "VN": "Vietnam", "TH": "Thailand", "MY": "Malaysia", "ID": "Indonesia", "PH": "Philippines",
             "ZA": "South Africa", "RU": "Russia", "TR": "Turkey", "SA": "Saudi Arabia", "AE": "United Arab Emirates",
             "PL": "Poland", "SE": "Sweden", "NO": "Norway", "DK": "Denmark", "BE": "Belgium", "AT": "Austria",
             "PT": "Portugal", "NZ": "New Zealand", "PY": "Paraguay", "UY": "Uruguay", "PR": "Puerto Rico"}
TTL = 30 * 86400


# ------------------------------------------------------------------ parsing (pure)

def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_instance(data: bytes) -> dict:
    """XBRL instance -> {contexts: {id: {start, end, dims: {axis local name: member qname}}}, facts: [(prefix, concept,
    context id, value, unit)], units: {id: currency}, meta: {period_end, currency}} for the concepts PGEO reads."""
    prefixes: dict[str, str] = {}
    contexts: dict[str, dict] = {}
    units: dict[str, str] = {}
    facts = []
    meta = {"period_end": None}
    wanted = set(REVENUE) | set(ASSETS) | set(OPERATING)
    depth = 0
    for event, node in ET.iterparse(BytesIO(data), events=("start-ns", "start", "end")):
        if event == "start-ns":
            prefixes.setdefault(node[1], node[0])
            continue
        if event == "start":
            depth += 1
            continue
        depth -= 1
        if depth != 1:  # only the children of the root are read (and then freed)
            continue
        tag = _local(node.tag)
        if tag == "context":
            ctx = {"start": None, "end": None, "dims": {}}
            for sub in node.iter():
                name = _local(sub.tag)
                if name in ("startDate", "endDate", "instant"):
                    ctx["start" if name == "startDate" else "end"] = (sub.text or "").strip()[:10]
                elif name == "explicitMember":
                    ctx["dims"][sub.get("dimension", "").split(":")[-1]] = (sub.text or "").strip()
                elif name == "typedMember":
                    ctx["dims"][sub.get("dimension", "").split(":")[-1]] = "typed"
            contexts[node.get("id")] = ctx
        elif tag == "unit":
            measure = next((s.text for s in node.iter() if _local(s.tag) == "measure"), None)
            if measure and measure.startswith("iso4217:"):
                units[node.get("id")] = measure.split(":", 1)[1]
        elif tag == "DocumentPeriodEndDate":
            meta["period_end"] = (node.text or "").strip()[:10]
        elif tag in wanted:
            ns = node.tag[1:].split("}", 1)[0] if node.tag.startswith("{") else ""
            prefix = prefixes.get(ns, "")
            if prefix in NAMESPACES and (node.text or "").strip():
                try:
                    facts.append((prefix, tag, node.get("contextRef"), float(node.text), node.get("unitRef")))
                except ValueError:
                    pass
        node.clear()
    return {"contexts": contexts, "facts": facts, "units": units, "meta": meta}


def parse_labels(data: bytes) -> dict[str, str]:
    """Label linkbase -> {element id ("vale_IronOreMember"): standard label without the "[Member]" suffix}."""
    xl = "{http://www.w3.org/1999/xlink}"
    locs: dict[str, str] = {}
    arcs: dict[str, list] = {}
    labels: dict[str, dict] = {}
    for _event, node in ET.iterparse(BytesIO(data), events=("end",)):
        tag = _local(node.tag)
        if tag == "loc":
            locs[node.get(f"{xl}label")] = node.get(f"{xl}href", "").split("#")[-1]
        elif tag == "labelArc":
            arcs.setdefault(node.get(f"{xl}from"), []).append(node.get(f"{xl}to"))
        elif tag == "label" and node.get(f"{xl}label"):
            role = (node.get(f"{xl}role") or "").rsplit("/", 1)[-1]
            labels.setdefault(node.get(f"{xl}label"), {})[role] = (node.text or "").strip()
    out = {}
    for loc, element in locs.items():
        for to in arcs.get(loc, []):
            roles = labels.get(to) or {}
            text = roles.get("terseLabel") or roles.get("label")
            if text:
                out[element] = re.sub(r"\s*\[(?:Member|Domain)\]$", "", text)
    return out


def member_label(qname: str, labels: dict) -> str:
    prefix, _, local = qname.partition(":")
    text = labels.get(f"{prefix}_{local}")
    if text:
        return text
    if prefix == "country" and local in COUNTRIES:
        return COUNTRIES[local]
    words = re.sub(r"(?:Segment)?Member$", "", local)
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", words) or qname


def drop_aggregates(values: dict[str, float], total: float | None) -> tuple[list[str], bool]:
    """(members to drop, still overlapping): when the members add up to more than the total, find a few members that
    add up to the excess and are each a sum of members that stay."""
    if not total or total <= 0 or sum(values.values()) <= total * 1.02:
        return [], False
    excess = sum(values.values()) - total
    tol = max(total * 0.001, 1.0)
    order = sorted((m for m, v in values.items() if v > 0), key=lambda m: -values[m])[:30]

    def is_sum(member: str, pool: list[str]) -> bool:
        target = values[member]
        parts = [p for p in pool if 0 < values[p] <= target + tol][:18]
        return any(abs(sum(values[p] for p in c) - target) <= tol
                   for n in range(2, len(parts) + 1) for c in itertools.combinations(parts, n))

    for size in range(1, 5):
        for combo in itertools.combinations(order, size):
            if abs(sum(values[m] for m in combo) - excess) <= tol:
                rest = [m for m in order if m not in combo]
                if all(is_sum(m, rest) for m in combo):
                    return list(combo), False
    return [], True


def _years(contexts: dict, period_end: str) -> dict[str, str]:
    """{context id: "cur" | "prior"} for annual durations and instants of the report's fiscal year and the one before."""
    end = date.fromisoformat(period_end)
    out = {}
    for cid, c in contexts.items():
        if not c["end"]:
            continue
        if c["start"] and not 340 <= (date.fromisoformat(c["end"]) - date.fromisoformat(c["start"])).days <= 390:
            continue
        gap = (end - date.fromisoformat(c["end"])).days
        if abs(gap) <= 7:
            out[cid] = "cur"
        elif 357 <= gap <= 373:
            out[cid] = "prior"
    return out


def _axis_of(dims: dict) -> tuple[str | None, str | None]:
    """(view, member) when the context carries exactly one of the three axes (operating-segments consolidation aside)."""
    rest = {a: m for a, m in dims.items() if not (a == CONSOLIDATION and m.endswith(":OperatingSegmentsMember"))}
    if len(rest) != 1:
        return None, None
    (axis, member), = rest.items()
    view = next((v for v, axes in AXES.items() if axis in axes), None)
    return view, member if view else None


def build(instance: dict, labels: dict, period_end: str | None = None) -> dict:
    """The three views from a parsed instance. Missing figures stay None."""
    end = period_end or instance["meta"]["period_end"]
    if not end:
        ends = [c["end"] for c in instance["contexts"].values() if c["end"] and c["start"]]
        if not ends:
            raise SourceError(edgar.SOURCE, "XBRL sem períodos / XBRL without periods")
        end = max(ends)
    years = _years(instance["contexts"], end)
    totals: dict[str, dict] = {}                  # concept -> {cur, prior}
    cells: dict[tuple, dict] = {}                 # (concept, view, member) -> {cur, prior}
    currency: dict[str, int] = {}
    for _prefix, concept, cid, value, unit in instance["facts"]:
        when = years.get(cid)
        if not when or unit not in instance["units"]:
            continue
        ctx = instance["contexts"][cid]
        currency[instance["units"][unit]] = currency.get(instance["units"][unit], 0) + 1
        if not ctx["dims"]:
            totals.setdefault(concept, {}).setdefault(when, value)
            continue
        view, member = _axis_of(ctx["dims"])
        if view:
            cells.setdefault((concept, view, member), {}).setdefault(when, value)
    cur_ccy = max(currency, key=currency.get) if currency else None

    def pick(view: str, concepts: tuple) -> tuple[str | None, dict]:
        best, got = None, {}
        for concept in concepts:  # the concept with the most members wins; ties follow the list's order
            rows = {m: v for (c, w, m), v in cells.items() if c == concept and w == view and "cur" in v}
            if len(rows) > len(got):
                best, got = concept, rows
        return best, got

    def total_of(concept: str | None, concepts: tuple) -> dict:
        if concept in totals and "cur" in totals[concept]:
            return totals[concept]
        return next((totals[c] for c in concepts if "cur" in totals.get(c, {})), {})

    def view_rows(view: str, concepts: tuple) -> dict:
        concept, rows = pick(view, concepts)
        total = total_of(concept, concepts)
        drop, overlapping = drop_aggregates({m: v["cur"] for m, v in rows.items()}, total.get("cur"))
        out = []
        for member, v in rows.items():
            if member in drop:
                continue
            cur, prior = v["cur"], v.get("prior")
            out.append({"member": member, "label": member_label(member, labels), "value": cur, "prior": prior,
                        "share": round(cur / total["cur"], 6) if total.get("cur") else None,
                        "growth": round(cur / prior - 1, 6) if prior and prior > 0 else None})
        out.sort(key=lambda r: -r["value"])
        return {"rows": out, "total": total.get("cur"), "total_prior": total.get("prior"), "concept": concept,
                "overlapping": overlapping, "dropped": [member_label(m, labels) for m in drop]}

    revenue = total_of(None, REVENUE)
    geography = view_rows("geography", REVENUE)
    segments = view_rows("segments", REVENUE)
    op = pick("segments", OPERATING)[1]
    for row in segments["rows"]:
        row["operating_income"] = (op.get(row["member"]) or {}).get("cur")
    return {"period_end": end, "currency": cur_ccy, "revenue": revenue.get("cur"), "revenue_prior": revenue.get("prior"),
            "geography": geography, "products": view_rows("products", REVENUE), "segments": segments,
            "assets": view_rows("geography", ASSETS)}


# ------------------------------------------------------------------ fetch

def sec_ticker(ticker: str) -> str | None:
    t = ticker.upper().removesuffix(".US").removesuffix(".SA")
    if re.match(r"^[A-Z]{4}\d{1,2}$", t):
        return ADRS.get(t)
    return t


def latest_annual(cik: int) -> dict | None:
    sub, _meta = edgar.submissions(cik)
    recent = (sub.get("filings") or {}).get("recent") or {}
    for i, form in enumerate(recent.get("form") or []):
        if form in FORMS:
            return {"form": form, "accession": recent["accessionNumber"][i], "filed": recent["filingDate"][i],
                    "period_end": recent["reportDate"][i], "document": recent["primaryDocument"][i]}
    return None


def filing_files(names: list[str]) -> tuple[str | None, str | None]:
    """(instance, label linkbase) among a filing's file names."""
    xml = [n for n in names if n.lower().endswith(".xml")]
    instance = next((n for n in xml if n.lower().endswith("_htm.xml")), None)
    if not instance:  # filings before inline XBRL: <ticker>-<date>.xml next to _cal/_def/_lab/_pre
        instance = next((n for n in xml if re.match(r"^[a-z0-9]+-\d{8}\.xml$", n.lower())), None)
    return instance, next((n for n in xml if n.lower().endswith("_lab.xml")), None)


def _fetch(cik: int, filing: dict) -> dict:
    base = f"https://www.sec.gov/Archives/edgar/data/{cik}/{filing['accession'].replace('-', '')}"
    get = lambda name: net.get_bytes(f"{base}/{name}", edgar.SOURCE, timeout=120, headers=edgar._headers())
    try:
        index = json.loads(get("index.json"))
        instance, lab = filing_files([i.get("name", "") for i in index["directory"]["item"]])
        if not instance:
            raise SourceError(edgar.SOURCE, "o relatório não traz XBRL / the report carries no XBRL")
        labels = parse_labels(get(lab)) if lab else {}
        got = build(parse_instance(get(instance)), labels, filing.get("period_end") or None)
    except (ValueError, KeyError, ET.ParseError):
        raise SourceError(edgar.SOURCE, "XBRL do relatório ilegível / unreadable filing XBRL") from None
    return {**got, "form": filing["form"], "filed": filing["filed"], "accession": filing["accession"],
            "url": f"{base}/{filing['document']}"}


def read(ticker: str) -> dict:
    """The parsed latest annual report of a US ticker or a B3 company with an ADR. LookupError when there is none."""
    us = sec_ticker(ticker)
    if not us:
        raise LookupError(f"{ticker}: sem ADR registrado na SEC (10-K/20-F) / no SEC-registered ADR")
    row = edgar.lookup(us)
    if not row:
        if not config.SEC_USER_AGENT:
            raise SourceError(edgar.SOURCE, "defina seu contato em SOURCES (SEC_USER_AGENT) / set SEC_USER_AGENT in SOURCES")
        raise LookupError(f"{us}: não registrado na SEC / not an SEC registrant")
    filing = latest_annual(row["cik"])
    if not filing:
        raise LookupError(f"{us}: sem 10-K, 20-F ou 40-F recente / no recent 10-K, 20-F or 40-F")
    data, at, stale = cached(f"sec:segments:{row['cik']}:{filing['accession']}:v1", TTL, lambda: _fetch(row["cik"], filing))
    return {**data, "ticker": ticker.upper(), "sec_ticker": us, "cik": row["cik"], "name": row.get("name"),
            "source": f"SEC EDGAR {filing['form']} (XBRL)", "ingested_at": at, "stale": stale}


def _synthetic(ticker: str) -> dict:
    def view(rows, total):
        return {"rows": [{"member": f"x:{n}Member", "label": n, "value": v, "prior": p, "share": round(v / total, 6),
                          "growth": round(v / p - 1, 6) if p else None, "operating_income": None} for n, v, p in rows],
                "total": total, "total_prior": sum(p or 0 for _, _, p in rows), "concept": "Revenue", "overlapping": False, "dropped": []}
    return {"ticker": ticker.upper(), "sec_ticker": sec_ticker(ticker), "cik": 0, "name": "Fixture Co", "form": "20-F",
            "filed": "2026-03-01", "accession": "0", "url": None, "period_end": "2025-12-31", "currency": "USD",
            "revenue": 1000e6, "revenue_prior": 900e6,
            "geography": view([("China", 500e6, 430e6), ("Brazil", 300e6, 280e6), ("Europe", 200e6, 190e6)], 1000e6),
            "products": view([("Iron ore", 700e6, 650e6), ("Copper", 300e6, 250e6)], 1000e6),
            "segments": view([("Iron solutions", 700e6, 650e6), ("Energy transition metals", 300e6, 250e6)], 1000e6),
            "assets": view([("Brazil", 800e6, 790e6), ("Canada", 200e6, 210e6)], 1000e6),
            "source": "FIXTURE", "ingested_at": now_iso(), "stale": False}


def h_pgeo(q, ticker):
    """GET /api/pgeo/<ticker> -> {available, ...geography, products, segments, assets} of the latest annual report."""
    if config.MODE == "fixtures":
        return {**_synthetic(ticker), "available": True, "fixture": True}
    try:
        return {**read(ticker), "available": True, "fixture": False}
    except LookupError as e:
        return {"ticker": ticker.upper(), "available": False, "reason": str(e), "fixture": False}


ROUTES_GET = [(r"^/api/pgeo/([A-Za-z0-9.\-]{1,12})$", h_pgeo)]
ROUTES_POST: list = []
