"""SPLC: a company's supply chain map — customers, suppliers, partners, competitors, investors and investees, with
the value of each link where a filing discloses one (user request 2026-11-29; BACKLOG SPLC-1).

Every link names where it comes from; a link without a disclosed figure has no value (never an estimate):

  xbrl      the company's own latest annual report (10-K / 20-F / 40-F) XBRL: customer (or supplier) concentration
            facts on srt:MajorCustomersAxis (or a custom customer / supplier axis) — % of revenue, receivables or
            purchases; value = % × the revenue of the same period and segment. Unnamed members ("Customer A", "One
            Customer") stay unnamed.
  reverse   the other side: EDGAR full-text search finds the annual reports of the last 18 months that mention the
            company next to "accounted for" or "customer"; each filer's own XBRL concentration facts are read and a
            member whose label is this company makes the filer a supplier (or, for supplier concentration, a customer)
            worth % × the filer's revenue.
  13f       the local 13F database (HDSI, thirteenf.py), when built: the company's own 13F (stakes it holds, at their
            reported value) and the largest institutional holders of its shares.
  13dg      without the 13F database: Schedule 13D/13G owners above 5% (holders.py), valued at % × market cap.
  fre       B3 companies, CVM Formulário de Referência (dados abertos): participações em sociedades (investees, book or
            market value), transações com partes relacionadas (amount; the issuer as creditor makes the other party a
            customer, as debtor a supplier, a loan a financing partner) and the shareholder table (controllers and 5%+
            holders, valued at % × market cap).
  peer      companies of the same TradingView industry, largest first (competitor role, marked as an industry peer).
  ai        on top (POST /api/splc/ai, called by the screen on the first open; the user's key within the daily AI
            ceiling): the cheapest configured model reads the business sections of the company's own annual report and
            the passages where other filers mention it, and lists named counterparties with a quote. A relationship is
            kept only when its quote is found word for word in the text it cites; a value only when the quote states it.

Counterparties are resolved to listed securities by name (SEC ticker list, then TradingView's description search) and
described with TradingView's sector, industry, country and US$ market cap. Results are cached per company for a week
(the free layers) and per input set (the AI layer); filings never change once accepted, so each XBRL reading is kept
for a year.

Routes: GET /api/splc/<ticker> (refresh=1 rebuilds past the caches: a side effect), POST /api/splc/ai {ticker}.
"""

import csv
import hashlib
import io
import json
import re
import threading
import time
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import ai, config, kvcache, store
from .net import SourceError, get_bytes, now_iso

V = 1
DAY = 86400
GRAPH_TTL = 7 * DAY
XBRL_TTL = 365 * DAY
XBRL_V = 2                         # parse_instance version (part of its cache key)
NAME_TTL = 30 * DAY
FTS_DAYS = 548                     # ~18 months of annual reports
ANNUAL = ("10-K", "20-F", "40-F", "10-KT")
MAX_CANDIDATES = 24                # filers whose XBRL is read in the reverse scan
MAX_MENTIONS = 12                  # filers whose passages the AI reads
MAX_PEERS = 10
MAX_INVESTEES = 30
MAX_INVESTORS = 15
MAX_FRE_PARTIES = 40
AI_OWN_CHARS = 42_000
AI_SNIPPET_CHARS = 1_500
AI_MAX_TOKENS = 12_000
AI_EFFORT = "low"
ROLES = ("customer", "supplier", "partner", "competitor", "investor", "investee")
BASES = ("xbrl", "reverse", "13f", "13dg", "fre", "peer", "ai")
_B3 = re.compile(r"^[A-Z]{4}\d{1,2}[A-Z]?$")
_ID = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,19}$")

_jobs: dict[str, dict] = {}
_ai_running: dict[str, float] = {}
_lock = threading.Lock()
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="splc")
_net = ThreadPoolExecutor(max_workers=4, thread_name_prefix="splc-net")


# ------------------------------------------------------------------ names

_STOP = {"inc", "incorporated", "corp", "corporation", "co", "company", "ltd", "limited", "plc", "llc", "lp", "llp",
         "ag", "se", "sa", "nv", "bv", "gmbh", "kk", "spa", "ab", "asa", "oyj", "holdings", "holding", "group", "the",
         "com", "class", "ordinary", "shares", "adr", "ads", "sponsored", "de", "cv", "s", "a", "pbc", "pfd", "pref",
         "preferred", "common", "registered", "unit", "units", "on", "pn"}
# Words too common to find a company by in another filer's text.
_GENERIC = {"united", "american", "america", "international", "national", "general", "first", "global", "advanced",
            "applied", "taiwan", "china", "chinese", "brazil", "brasil", "brasileiro", "brasileira", "petroleo", "energy",
            "systems", "semiconductor", "manufacturing", "financial", "industries", "industrial", "electronics",
            "electric", "power", "capital", "partners", "services", "solutions", "products", "precision", "computer",
            "communications", "networks", "health", "pharmaceuticals", "motors", "airlines", "bank", "banco", "trust"}
_TAIL = {"technology", "technologies"}
# Trade names → the listed company's own name (normalised); the model is also asked for the listed parent.
ALIASES = {"tsmc": "taiwan semiconductor manufacturing", "foxconn": "hon hai precision industry",
           "hon hai": "hon hai precision industry", "google": "alphabet", "facebook": "meta platforms",
           "meta": "meta platforms", "aws": "amazon", "amazon web services": "amazon", "samsung": "samsung electronics",
           "hynix": "sk hynix", "hp": "hp", "hpe": "hewlett packard enterprise", "amd": "advanced micro devices",
           "ibm": "international business machines", "tencent": "tencent", "alibaba": "alibaba",
           "microsoft azure": "microsoft", "azure": "microsoft", "oracle cloud": "oracle", "smci": "super micro computer",
           "supermicro": "super micro computer", "ase": "ase technology", "umc": "united microelectronics",
           "smic": "semiconductor manufacturing international", "lg": "lg electronics", "jpmorgan": "jpmorgan chase",
           "nokia": "nokia", "vale": "vale", "petrobras": "petroleo brasileiro petrobras"}
_ANON = re.compile(
    r"^(?:(?:end|direct|indirect|largest|major|significant|other|undisclosed|unnamed|unidentified|individual)\s+)*"
    r"(?:customer|client|company|distributor|reseller|oem|odm|vendor|supplier|partner|counterparty|purchaser|"
    r"wholesaler|retailer|licensee|tenant|payor|payer|lessee)s?"
    r"(?:\s+(?:no\.?\s*)?(?:[a-z]|\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|i{1,3}|iv|v))?$"
    r"|^(?:one|two|three|four|five|first|second|third|fourth|largest|significant|major|top\s+\w+|ten\s+largest|"
    r"five\s+largest|undisclosed|unnamed|other|all\s+other|single)\b.*?(?:customer|client|distributor|reseller|"
    r"oem|vendor|supplier|purchaser)s?$", re.I)


_AGGREGATE = re.compile(r"(?:customers|clients|distributors|resellers|oems|odms|purchasers|vendors|suppliers|others|"
                        r"wholesalers|retailers|licensees|tenants|payors|payers|lessees)$|\bbased\b|\ball other\b|"
                        r"\blargest\b|\btotal\b|\bgroup of\b|\bend customers?\b",
                        re.I)


def _ascii(s: str) -> str:
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()


def _plain(s: str | None) -> list[str]:
    t = _ascii(s or "").lower()
    t = re.sub(r"\[\s*member\s*\]", " ", t).replace("&", " and ")
    t = re.sub(r"[^a-z0-9]+", " ", t)
    return [x for x in t.split() if x not in _STOP]


def norm_name(s: str | None) -> str:
    """'NVIDIA CORP' → 'nvidia'; 'Amazon.com, Inc.' → 'amazon'; 'Micron Technology' → 'micron'; a trade name as written
    → the listed company's name ('Foxconn' → 'hon hai precision industry', but 'Foxconn Technology' stays 'foxconn')."""
    toks = _plain(s)
    base = " ".join(toks)
    if base in ALIASES:
        return ALIASES[base]
    while len(toks) > 1 and toks[-1] in _TAIL:
        toks.pop()
    return " ".join(toks)


def alias_of(name: str | None) -> str | None:
    """The listed company's name when `name` is a known trade name ('TSMC' → 'Taiwan Semiconductor Manufacturing')."""
    base = " ".join(_plain(name))
    a = ALIASES.get(base)
    return a.title() if a and a != base else None


def is_aggregate(label: str | None) -> bool:
    """A group of counterparties, not one: 'Ten Largest Customers', 'United States And Europe Based End Customers'."""
    t = re.sub(r"\[\s*member\s*\]", "", _ascii(label or ""), flags=re.I).strip(" .,")
    return bool(_AGGREGATE.search(t))


def same_company(a: str | None, b: str | None) -> bool:
    """Equal normalised names, or one a whole-word prefix of the other ('micron' ~ 'micron', 'meta platforms' ~
    'meta platforms'; 'apple' ≁ 'applied materials')."""
    na, nb = norm_name(a), norm_name(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    ta, tb = na.split(), nb.split()
    short, long_ = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    return long_[:len(short)] == short and len(" ".join(short)) >= 4 and not short[0].isdigit()


def is_anonymous(label: str | None) -> bool:
    """'Customer A', 'One Customer', 'Company A', 'Ten Largest Customers', 'Undisclosed Customer' → True."""
    t = re.sub(r"\[\s*member\s*\]", "", _ascii(label or ""), flags=re.I).strip(" .,")
    return not t or bool(_ANON.match(t))


def short_name(name: str) -> str:
    """The words a filing would use for the company: 'NVIDIA CORP' → 'NVIDIA', 'Taiwan Semiconductor Manufacturing
    Co Ltd' → 'Taiwan Semiconductor Manufacturing' (at most three words, no legal suffix)."""
    words = [w for w in re.split(r"[\s,]+", _ascii(name or "").replace("/", " ")) if w]
    keep = [w for w in words if re.sub(r"[^a-z0-9]", "", w.lower()) not in _STOP]
    keep = [w.strip(".") for w in keep if w.strip(".")]
    return " ".join(keep[:3]) or (name or "").strip()


def mention_terms(name: str) -> list[str]:
    """How other filers' text names the company: its short name, its distinctive words and its trade names
    ('PETROLEO BRASILEIRO S.A. PETROBRAS' → ['PETROLEO BRASILEIRO PETROBRAS', 'PETROBRAS']; 'Taiwan Semiconductor
    Manufacturing' → [..., 'TSMC'])."""
    short = short_name(name)
    out = [short]
    out += [w for w in short.split() if len(w) >= 5 and w.lower() not in _GENERIC and not w.isdigit()]
    target = norm_name(name)
    out += [k.upper() if len(k) <= 5 else k.title() for k, v in ALIASES.items() if v == target and k != target and len(k) >= 3]
    return list(dict.fromkeys(x for x in out if x))


def display_name(name: str | None) -> str | None:
    """A listing description without its share class: 'Petroleo Brasileiro SA Pfd' → 'Petroleo Brasileiro SA'."""
    if not name:
        return name
    return re.sub(r"[\s,]+(?:Pfd|Pref\.?|Preferred|ON|PN|Units?|Class\s+[A-Z0-9]+|Ord(?:inary)?(?:\s+Shares)?|"
                  r"Registered\s+Shares.*|Sponsored\s+ADR.*|ADR)\s*$", "", name, flags=re.I).strip() or name


def node_id(ticker: str | None, name: str | None) -> str:
    return ticker if ticker else "n:" + (norm_name(name) or "unknown").replace(" ", "-")


def canonical(raw: str) -> str:
    """'nvda', 'NVDA US', 'nvda.us' → 'NVDA.US'; 'petr4' → 'PETR4'; '2330.TW' stays."""
    s = (raw or "").strip().upper().replace(" ", ".").removesuffix(".EQUITY").removesuffix(".YF")
    if not _ID.match(s):
        raise ValueError(f"ticker inválido: {raw} / invalid ticker: {raw}")
    if "." not in s and not _B3.match(s):
        return f"{s}.US"
    return s


def market(sec: str) -> str:
    return "BR" if _B3.match(sec) else "US" if sec.endswith(".US") else "OTHER"


# ------------------------------------------------------------------ XBRL (instance + label linkbase)

PCT_CONCEPTS = {"ConcentrationRiskPercentage1", "ConcentrationRiskPercentage"}
REV_CONCEPTS = ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
                "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet", "Revenue",
                "RevenueFromContractsWithCustomers", "RevenueFromSaleOfGoods")
_CP_AXIS = re.compile(r"^(?:Major(?:Customers?|Suppliers?|Vendors?)|(?:Significant)?(?:Customer|Supplier|Vendor|"
                      r"Counterparty)(?:Name)?s?)Axis$", re.I)
_LABEL_ROLES = ("terseLabel", "label", "verboseLabel")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].rsplit(":", 1)[-1]


def camel_words(member: str) -> str:
    """'crus:AppleIncMember' → 'Apple Inc'; 'fn:Amazon.comInc.Member' → 'Amazon.com Inc.'."""
    loc = member.split(":", 1)[-1]
    loc = re.sub(r"Member$", "", loc)
    return re.sub(r"(?<=[a-z0-9.])(?=[A-Z])", " ", loc).strip()


def parse_labels(lab: bytes) -> dict[str, str]:
    """Label linkbase → {'prefix_Local': label} (terse label first, '[Member]' dropped)."""
    root = ET.fromstring(lab)
    XL = "{http://www.w3.org/1999/xlink}"
    locs, texts, arcs = {}, {}, []
    for el in root.iter():
        t = _local(el.tag)
        if t == "loc":
            href = el.get(XL + "href") or ""
            locs[el.get(XL + "label")] = href.rsplit("#", 1)[-1]
        elif t == "label" and el.get(XL + "label"):
            role = (el.get(XL + "role") or "").rsplit("/", 1)[-1]
            texts.setdefault(el.get(XL + "label"), []).append((role, (el.text or "").strip()))
        elif t == "labelArc":
            arcs.append((el.get(XL + "from"), el.get(XL + "to")))
    out: dict[str, str] = {}
    for frm, to in arcs:
        frag = locs.get(frm)
        if not frag or frag in out:
            continue
        opts = texts.get(to) or []
        best = sorted(opts, key=lambda o: _LABEL_ROLES.index(o[0]) if o[0] in _LABEL_ROLES else 9)
        if best and best[0][1]:
            out[frag] = re.sub(r"\s*\[\s*member\s*\]\s*$", "", best[0][1], flags=re.I).strip()
    return out


def _label(member: str, labels: dict[str, str]) -> str:
    return labels.get(member.replace(":", "_", 1)) or camel_words(member)


def _days(a: str | None, b: str | None) -> int:
    try:
        return (date.fromisoformat(b) - date.fromisoformat(a)).days if a and b else 0
    except ValueError:
        return 0


def parse_instance(inst: bytes, labels: dict[str, str] | None = None) -> dict:
    """XBRL instance → {revenue: {amount, ccy, start, end}, items: [{member, name, anonymous, kind, basis, pct,
    amount, ccy, start, end, scope}]} for the latest period of each counterparty (annual periods first)."""
    labels = labels or {}
    root = ET.fromstring(inst)
    ctx, units, facts = {}, {}, []
    for el in root:
        t = _local(el.tag)
        if t == "context":
            dims = {}
            for m in el.iter():
                if _local(m.tag) == "explicitMember" and m.get("dimension"):
                    dims[m.get("dimension")] = (m.text or "").strip()
            per = {_local(p.tag): (p.text or "").strip()[:10] for p in el.iter() if _local(p.tag) in ("startDate", "endDate", "instant")}
            ctx[el.get("id")] = {"dims": dims, "start": per.get("startDate"), "end": per.get("endDate") or per.get("instant")}
        elif t == "unit":
            ms = [(m.text or "").strip() for m in el.iter() if _local(m.tag) == "measure"]
            if len(ms) == 1:
                units[el.get("id")] = ms[0].rsplit(":", 1)[-1].upper()
        elif el.get("contextRef"):
            facts.append((t, el.get("contextRef"), el.get("unitRef"), (el.text or "").strip()))

    def num(v: str) -> float | None:
        try:
            return float(v)
        except ValueError:
            return None

    revenue: dict[tuple, tuple] = {}   # (scope dims, start, end) -> (amount, ccy, priority)
    items: dict[tuple, dict] = {}
    for concept, cref, uref, val in facts:
        c = ctx.get(cref)
        x = num(val)
        if not c or x is None:
            continue
        dims = c["dims"]
        cp_axis = next((a for a in dims if _CP_AXIS.match(_local(a))), None)
        if concept in REV_CONCEPTS and not cp_axis:
            scope = tuple(sorted(dims.items()))
            key = (scope, c["start"], c["end"])
            pri = REV_CONCEPTS.index(concept)
            if key not in revenue or pri < revenue[key][2]:
                revenue[key] = (x, units.get(uref), pri)
            continue
        if not cp_axis or (concept not in PCT_CONCEPTS and concept not in REV_CONCEPTS):
            continue
        member = dims[cp_axis]
        bench = next((v for a, v in dims.items() if _local(a) == "ConcentrationRiskByBenchmarkAxis"), "")
        ctype = next((v for a, v in dims.items() if _local(a) == "ConcentrationRiskByTypeAxis"), "")
        bl = _local(bench)
        supplier = bool(re.search(r"Supplier|Vendor", _local(cp_axis) + _local(ctype))) or bool(re.search(r"Purchase|CostOf|Inventor", bl))
        basis = ("purchases" if re.search(r"Purchase|CostOf|Inventor", bl) else "receivables" if "Receivable" in bl
                 else "revenue" if (re.search(r"Revenue|Sales", bl) or (concept in REV_CONCEPTS and not bl)) else "other")
        scope = tuple(sorted((a, v) for a, v in dims.items()
                             if a != cp_axis and _local(a) not in ("ConcentrationRiskByBenchmarkAxis", "ConcentrationRiskByTypeAxis")))
        kind = "supplier" if supplier else "customer"
        key = (member, kind, basis, scope)
        rec = items.get(key) or {"member": member, "name": _label(member, labels), "kind": kind, "basis": basis,
                                 "scope": scope, "pct": None, "amount": None, "ccy": None, "start": None, "end": None}
        annual = _days(c["start"], c["end"]) > 300
        newer = (c["end"] or "") > (rec["end"] or "") or ((c["end"] or "") == (rec["end"] or "") and annual)
        if concept in PCT_CONCEPTS:
            if rec["pct"] is None or newer:
                if newer and rec["end"] and (c["end"] or "") > rec["end"]:
                    rec["amount"] = None
                rec.update(pct=x if x <= 1.5 else x / 100.0, start=c["start"], end=c["end"])
        else:
            if rec["amount"] is None or newer:
                rec.update(amount=x, ccy=units.get(uref), start=c["start"] or rec["start"], end=c["end"])
        items[key] = rec

    total = None
    plain = [(k, v) for k, v in revenue.items() if not k[0] and _days(k[1], k[2]) > 300]
    if plain:
        (_, s, e), (amt, ccy, _) = max(plain, key=lambda kv: (kv[0][2] or "", kv[1][0]))
        total = {"amount": amt, "ccy": ccy, "start": s, "end": e}
    def base_of(scope: tuple, start, end):
        """Revenue of the same period and scope; a segment's revenue may carry one more axis (ConsolidationItems)."""
        hit = revenue.get((scope, start, end))
        if hit or not scope:
            return hit
        want = set(scope)
        for (sc, s, e), v in revenue.items():
            extra = [a for a, _ in set(sc) - want]
            if s == start and e == end and want <= set(sc) and len(extra) == 1 and "Consolidation" in _local(extra[0]):
                return v
        return None

    out = []
    for rec in items.values():
        if is_aggregate(rec["name"]):
            continue
        if rec["amount"] is None and rec["pct"] is not None and rec["basis"] == "revenue":
            base = base_of(rec["scope"], rec["start"], rec["end"])
            if base:
                rec["amount"], rec["ccy"] = rec["pct"] * base[0], base[1]
        scope_label = ", ".join(_label(v, labels) for _, v in rec["scope"]) or None
        out.append({**rec, "scope": scope_label, "anonymous": is_anonymous(rec["name"])})
    # one row per counterparty and kind: revenue basis first, the whole company before a segment, latest period
    best: dict[tuple, dict] = {}
    order = {"revenue": 0, "purchases": 1, "receivables": 2, "other": 3}
    for r in sorted(out, key=lambda r: (order[r["basis"]], r["scope"] is not None, "" if r["end"] is None else "~" + r["end"]), reverse=False):
        k = (r["member"], r["kind"])
        if k not in best or ((r["end"] or "") > (best[k]["end"] or "") and order[r["basis"]] <= order[best[k]["basis"]]):
            best[k] = r
    return {"revenue": total, "items": sorted(best.values(), key=lambda r: -(r["pct"] or 0))}


# ------------------------------------------------------------------ SEC filings

def _sec():
    from .sources import edgar
    return edgar


def annual_filing(cik: int) -> dict | None:
    """The latest annual report of a SEC filer: {adsh, form, filed, report, doc, url}."""
    subs, _ = _sec().submissions(cik)
    r = (subs.get("filings") or {}).get("recent") or {}
    for i, form in enumerate(r.get("form") or []):
        if form in ANNUAL:
            adsh, doc = r["accessionNumber"][i], r["primaryDocument"][i]
            return {"cik": cik, "adsh": adsh, "form": form, "filed": r["filingDate"][i], "report": r.get("reportDate", [None] * (i + 1))[i],
                    "doc": doc, "url": f"https://www.sec.gov/Archives/edgar/data/{cik}/{adsh.replace('-', '')}/{doc}" if doc else None,
                    "name": subs.get("name")}
    return None


def _fetch_xbrl(cik: int, adsh: str) -> dict:
    ed = _sec()
    base = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{adsh.replace('-', '')}/"
    idx = json.loads(get_bytes(base + "index.json", ed.SOURCE, timeout=30, headers=ed._headers()))
    names = [f.get("name") or "" for f in (idx.get("directory") or {}).get("item") or []]
    inst = next((n for n in names if n.endswith("_htm.xml")), None) or next(
        (n for n in names if n.endswith(".xml") and not re.search(r"_(cal|def|lab|pre)\.xml$|FilingSummary|MetaLinks", n)), None)
    if not inst:
        return {"revenue": None, "items": [], "xbrl": False}
    lab = next((n for n in names if n.endswith("_lab.xml")), None)
    labels = {}
    if lab:
        try:
            labels = parse_labels(get_bytes(base + lab, ed.SOURCE, timeout=60, headers=ed._headers()))
        except (SourceError, ET.ParseError):
            labels = {}
    data = get_bytes(base + inst, ed.SOURCE, timeout=90, headers=ed._headers())
    try:
        return {**parse_instance(data, labels), "xbrl": True}
    except ET.ParseError:
        return {"revenue": None, "items": [], "xbrl": False}


def xbrl_concentration(cik: int, adsh: str) -> dict:
    """parse_instance of one filing, kept for a year (an accepted filing never changes)."""
    data, _, _ = kvcache.cached(f"splc:xbrl:{XBRL_V}:{adsh}", XBRL_TTL, lambda: _fetch_xbrl(cik, adsh))
    return data


def reverse_candidates(name: str, own_cik: int | None) -> tuple[list[dict], list[str]]:
    """Filers whose annual report of the last 18 months names the company next to 'accounted for' or 'customer',
    best first (found by both searches, then rank): [{cik, company, tickers, adsh, form, date, url}]."""
    from .sources import edgar_fts
    short = short_name(name)
    since = (date.today() - timedelta(days=FTS_DAYS)).isoformat()
    score: dict[int, float] = {}
    best: dict[int, dict] = {}
    errors = []
    for q in (f'"{short}" "accounted for"', f'"{short}" customer'):
        try:
            page, _, _ = edgar_fts.search(q=q, forms=ANNUAL, since=since)
        except SourceError as e:
            errors.append(f"EDGAR FTS: {e}")
            continue
        for i, it in enumerate(page.get("items") or []):
            try:
                cik = int(it["cik"])
            except (TypeError, ValueError):
                continue
            if cik == own_cik or it.get("file_type") not in ANNUAL or same_company(it.get("company"), name):
                continue
            score[cik] = score.get(cik, 0.0) + 1.0 / (i + 2)
            if cik not in best or (it.get("date") or "") > (best[cik].get("date") or ""):
                best[cik] = {"cik": cik, "company": it.get("company"), "tickers": it.get("tickers") or [], "adsh": it["adsh"],
                             "form": it.get("form"), "date": it.get("date"), "url": it.get("url")}
    order = sorted(best, key=lambda c: -score[c])
    return [best[c] for c in order[:MAX_CANDIDATES]], errors


# ------------------------------------------------------------------ resolution and enrichment

def _tv_rows_by_id(ids: list[str]) -> dict[str, dict]:
    """{PersonalBB id: {name, sector, industry, country, iso2, mcap_usd, revenue_usd, symbol}} from TradingView."""
    from . import compfree
    ids = [i for i in dict.fromkeys(ids) if i and compfree.market_of(i)]
    if not ids:
        return {}
    out: dict[str, dict] = {}
    for i in range(0, len(ids), 60):
        part = ids[i:i + 60]
        try:
            rows, _, _ = compfree.lookup(part)
            usd = compfree.usd_values(list(rows), rows) if rows else {}
        except (SourceError, ValueError, LookupError):
            continue
        for k, r in rows.items():
            out[k] = _describe(r, usd.get(k, (None, None))[0])
    return out


def _describe(r: dict, mcap_usd: float | None = None) -> dict:
    from . import dsetgeo
    country = r.get("country")
    return {"name": r.get("description") or r.get("name"), "symbol": r.get("symbol"), "sector": r.get("sector"),
            "industry": r.get("industry"), "country": country, "iso2": dsetgeo.find(country) if country else None,
            "mcap_usd": mcap_usd if mcap_usd is not None else (r.get("market_cap_basic") if r.get("currency") in (None, "USD") else None),
            "revenue_usd": r.get("total_revenue_ttm") if r.get("currency") in (None, "USD") else None}


_sec_index: dict[str, tuple[str, int, str]] = {}


def _sec_by_name(name: str) -> tuple[str, int, str] | None:
    """(ticker, cik, title) of the SEC filer with this normalised name (shortest ticker wins)."""
    if not _sec_index:
        try:
            ed = _sec()
            ed._db()
            rows = store.rows("SELECT ticker, cik, name FROM us_security")
            if not rows and config.SEC_USER_AGENT:
                ed.load_tickers()
                rows = store.rows("SELECT ticker, cik, name FROM us_security")
        except (SourceError, Exception):  # noqa: BLE001 — resolution falls back to TradingView
            rows = []
        idx: dict[str, tuple[str, int, str]] = {}
        for r in rows:
            k = norm_name(r["name"])
            if k and (k not in idx or len(r["ticker"]) < len(idx[k][0]) or ("-" in idx[k][0] and "-" not in r["ticker"])):
                idx[k] = (r["ticker"], int(r["cik"]), r["name"])
        _sec_index.update(idx)
    return _sec_index.get(norm_name(name))


def _tv_search(name: str) -> dict | None:
    """The primary listing whose description is this company (TradingView description search, largest first)."""
    from . import geqs
    from .sources import tradingview_scanner as tvs
    words = alias_of(name) or short_name(name)
    if len(words) < 2:
        return None
    cols = ["name", "description", "exchange", "country", "sector", "industry", "market_cap_basic", "total_revenue_ttm"]
    filters = [{"left": "description", "operation": "match", "right": words},
               {"left": "is_primary", "operation": "equal", "right": True},
               {"left": "type", "operation": "in_range", "right": ["stock"]}]
    try:
        _, rows = tvs.scan("global", cols, filters, "market_cap_basic", True, 8, True)
    except (SourceError, ValueError):
        return None
    for r in rows:
        if same_company(r.get("description"), name) or same_company(r.get("name"), name):
            sid = geqs.to_id(r["symbol"], None, r.get("country"))
            d = _describe({**r, "currency": "USD"})
            return {**d, "ticker": sid}
    return None


def resolve(name: str, hint: str | None = None) -> dict:
    """A counterparty name (and the model's listed-parent hint) → {ticker, name, sector, industry, country, iso2,
    mcap_usd, cik}; ticker None for a private or unknown company. Cached a month per name."""
    key = f"splc:name:{XBRL_V}:{norm_name(hint or name)[:80]}"

    def fetch():
        for n in [x for x in (hint, name) if x]:
            hit = _sec_by_name(n)
            if hit:
                return {"ticker": f"{hit[0]}.US", "cik": hit[1], "name": n if n == name else hit[2]}
            tv = _tv_search(n)
            if tv and tv.get("ticker"):
                return tv
        return {"ticker": None}
    try:
        data, _, _ = kvcache.cached(key, NAME_TTL, fetch)
    except SourceError:
        data = {"ticker": None}
    return dict(data or {"ticker": None})


# ------------------------------------------------------------------ graph pieces

def _link(node: str, role: str, basis: str, evidence: dict, value_usd=None, pct=None, pct_of=None, scope=None,
          period=None, anonymous=False, what=None, value=None, ccy=None) -> dict:
    return {"node": node, "role": role, "basis": basis, "value_usd": value_usd, "value": value, "ccy": ccy, "pct": pct,
            "pct_of": pct_of, "scope": scope, "period": period, "anonymous": anonymous, "what": what, "evidence": [evidence]}


def _node(nodes: dict, nid: str, **kw) -> None:
    cur = nodes.setdefault(nid, {"id": nid, "name": None, "ticker": None, "sector": None, "industry": None, "country": None,
                                 "iso2": None, "mcap_usd": None, "revenue_usd": None, "cik": None, "anonymous": False})
    for k, v in kw.items():
        if v is not None and (cur.get(k) in (None, False, "") or k == "anonymous"):
            cur[k] = v


def _usd(amount: float | None, ccy: str | None, brl: float | None) -> float | None:
    if amount is None:
        return None
    if ccy in (None, "USD"):
        return amount
    if ccy == "BRL" and brl:
        return amount / brl
    return None


def _evidence_filing(f: dict, what: str) -> dict:
    return {"kind": "filing", "label": f"{f.get('name') or ''} {f.get('form') or ''} {str(f.get('report') or f.get('filed') or '')[:10]}".strip(),
            "url": f.get("url"), "date": f.get("filed"), "detail": what}


def own_xbrl(target: dict, filing: dict, nodes: dict, links: list, notes: list) -> dict | None:
    """Customer (and supplier) concentration in the company's own latest annual report."""
    x = xbrl_concentration(filing["cik"], filing["adsh"])
    if not x.get("xbrl"):
        notes.append(["O relatório anual não tem XBRL legível.", "The annual report has no readable XBRL."])
        return x.get("revenue")
    for it in x["items"]:
        if it["basis"] == "other":
            continue
        anon = it["anonymous"]
        nid = ("anon:" + re.sub(r"[^a-z0-9]+", "-", it["name"].lower()).strip("-")) if anon else None
        info = {} if anon else resolve(it["name"])
        if not anon and same_company(it["name"], target["name"]):
            continue
        nid = nid or node_id(info.get("ticker"), it["name"])
        _node(nodes, nid, name=it["name"] if anon else (info.get("name") or it["name"]), ticker=info.get("ticker"),
              cik=info.get("cik"), anonymous=anon, **{k: info.get(k) for k in ("sector", "industry", "country", "iso2", "mcap_usd")})
        role = "customer" if it["kind"] == "customer" else "supplier"
        pct_of = {"revenue": "target_revenue" if not it["scope"] else "target_segment", "receivables": "target_receivables",
                  "purchases": "target_purchases"}[it["basis"]]
        amount = it["amount"] if it["basis"] == "revenue" else None
        pct_txt = f"{it['pct'] * 100:.0f}%" if it["pct"] is not None else "—"
        what = {"revenue": f"{pct_txt} da receita{' (' + it['scope'] + ')' if it['scope'] else ''} / {pct_txt} of revenue{' (' + it['scope'] + ')' if it['scope'] else ''}",
                "receivables": f"{pct_txt} das contas a receber / {pct_txt} of receivables",
                "purchases": f"{pct_txt} das compras / {pct_txt} of purchases"}[it["basis"]]
        links.append(_link(nid, role, "xbrl", _evidence_filing(filing, what), value_usd=_usd(amount, it["ccy"], None),
                           value=amount, ccy=it["ccy"], pct=it["pct"], pct_of=pct_of, scope=it["scope"], period=it["end"],
                           anonymous=anon, what=what))
    return x.get("revenue")


def reverse_xbrl(target: dict, cands: list[dict], nodes: dict, links: list, progress) -> list[dict]:
    """Candidates whose own XBRL names the company: suppliers (or customers) with their value. Returns the candidates
    that did not, for the AI layer."""
    def one(c):
        try:
            return c, xbrl_concentration(c["cik"], c["adsh"]), None
        except (SourceError, ValueError) as e:
            return c, None, str(e)
    rest = []
    futs = [_net.submit(one, c) for c in cands]
    for i, f in enumerate(futs):
        c, x, err = f.result()
        progress("reverse", i + 1, len(cands))
        hits = [it for it in (x or {}).get("items") or [] if not it["anonymous"] and same_company(it["name"], target["name"])]
        if not hits:
            rest.append({**c, "xbrl_error": err})
            continue
        tick = f"{c['tickers'][0]}.US" if c.get("tickers") else None
        info = {} if tick else resolve(c["company"])
        tick = tick or info.get("ticker")
        nid = node_id(tick, c["company"])
        _node(nodes, nid, name=info.get("name") or c["company"], ticker=tick, cik=c["cik"],
              **{k: info.get(k) for k in ("sector", "industry", "country", "iso2", "mcap_usd")})
        for it in hits:
            if it["basis"] == "other":
                continue
            role = "supplier" if it["kind"] == "customer" else "customer"
            amount = it["amount"] if it["basis"] == "revenue" else None
            pct_txt = f"{it['pct'] * 100:.0f}%" if it["pct"] is not None else "—"
            what = (f"{target['short']} = {pct_txt} da receita de {c['company']} / {pct_txt} of {c['company']}'s revenue"
                    if it["basis"] == "revenue" else
                    f"{target['short']} = {pct_txt} ({it['basis']}) de {c['company']} / {pct_txt} of {c['company']}'s {it['basis']}")
            f = {"name": c["company"], "form": c.get("form"), "filed": c.get("date"), "report": it.get("end"), "url": c.get("url")}
            links.append(_link(nid, role, "reverse", _evidence_filing(f, what), value_usd=_usd(amount, it["ccy"], None),
                               value=amount, ccy=it["ccy"], pct=it["pct"],
                               pct_of={"revenue": "counterparty_revenue", "receivables": "counterparty_receivables",
                                       "purchases": "counterparty_purchases"}.get(it["basis"]),
                               scope=it["scope"], period=it["end"], what=what))
    return rest


def holdings_13f(target: dict, nodes: dict, links: list, notes: list) -> bool:
    """13F: the company's own portfolio (investees) and its largest institutional holders. False when the local 13F
    database is not built."""
    from . import thirteenf
    try:
        st = thirteenf.status()
    except Exception:  # noqa: BLE001
        st = {}
    if (st or {}).get("state") != "ready":
        notes.append(["Base 13F não construída (HDSI → Construir): sem participações e detentores institucionais.",
                      "13F database not built (HDSI → Build): no stakes or institutional holders."])
        return False
    if target.get("cik"):
        try:
            m = thirteenf.manager(int(target["cik"]), limit=MAX_INVESTEES)
            for r in m.get("rows") or []:
                if not r.get("value_usd"):
                    continue
                tick = f"{r['ticker']}.US" if r.get("ticker") else None
                info = {} if tick else resolve(r.get("issuer") or "")
                tick = tick or info.get("ticker")
                nid = node_id(tick, r.get("issuer"))
                if tick == target["ticker"]:
                    continue
                _node(nodes, nid, name=r.get("issuer"), ticker=tick)
                links.append(_link(nid, "investee", "13f", {"kind": "13f", "label": f"13F {m.get('period')}", "url": (m.get("filings") or [{}])[-1].get("link"),
                                                           "date": m.get("filed"), "detail": f"{r.get('shares') or 0:,.0f} ações / shares"},
                                   value_usd=r["value_usd"], value=r["value_usd"], ccy="USD", pct=r.get("pct_of_portfolio"),
                                   pct_of="target_portfolio", period=m.get("period")))
        except LookupError:
            pass
    try:
        h = thirteenf.holders(target["ticker"].removesuffix(".US"), limit=MAX_INVESTORS)
    except (LookupError, ValueError):
        h = {}
    for r in (h or {}).get("rows") or []:
        info = resolve(r.get("manager") or "")
        nid = node_id(info.get("ticker"), r.get("manager"))
        _node(nodes, nid, name=r.get("manager"), ticker=info.get("ticker"), cik=r.get("cik"),
              **{k: info.get(k) for k in ("sector", "industry", "country", "iso2", "mcap_usd")})
        links.append(_link(nid, "investor", "13f", {"kind": "13f", "label": f"13F {r.get('period')}", "url": r.get("link"), "date": r.get("filed"),
                                                   "detail": f"{r.get('shares') or 0:,.0f} ações / shares"},
                           value_usd=r.get("value_usd"), value=r.get("value_usd"), ccy="USD", pct=r.get("pct_of_reported"),
                           pct_of="reported_13f_holdings", period=r.get("period")))
    return True


def holders_13dg(target: dict, mcap_usd: float | None, nodes: dict, links: list, errors: list) -> None:
    from . import holders, markets
    try:
        h = holders.us_holders(markets.route(target["ticker"]))
    except (LookupError, SourceError, ValueError) as e:
        errors.append(f"13D/G: {e}")
        return
    for r in h.get("rows") or []:
        # the filer's own 13D/G about stakes it holds elsewhere sit in the same submissions list: not an owner of it
        if not r.get("above_5") or same_company(r["name"], target["name"]) or same_company(r["name"], target.get("display")):
            continue
        info = resolve(r["name"])
        nid = node_id(info.get("ticker"), r["name"])
        _node(nodes, nid, name=r["name"], ticker=info.get("ticker"), **{k: info.get(k) for k in ("sector", "industry", "country", "iso2", "mcap_usd")})
        links.append(_link(nid, "investor", "13dg", {"kind": "13dg", "label": f"{r.get('form')} {r.get('filed')}", "url": r.get("link"), "date": r.get("filed")},
                           value_usd=(r["pct"] * mcap_usd) if (r.get("pct") and mcap_usd) else None, pct=r.get("pct"), pct_of="shares",
                           period=r.get("event_date")))


def _brl_rate(errors: list) -> float | None:
    """The latest PTAX (R$ per US$): BCB Olinda (fx.series), else the SGS series 1."""
    from . import fx
    from .sources import bcb
    why = []
    for name, get in (("Olinda", lambda: fx.series("PTAX", "USD", 1)["obs"]), ("SGS", lambda: bcb.series("1", 1)["obs"])):
        try:
            obs = [o for o in get() if isinstance(o.get("value"), (int, float)) and o["value"] > 0]
            if obs:
                return float(obs[-1]["value"])
            why.append(f"{name}: sem cotação / no quote")
        except Exception as e:  # noqa: BLE001 — the values stay in R$ with the reason
            why.append(f"{name}: {e}")
    errors.append("PTAX: " + "; ".join(why) + " — valores em R$ sem conversão / R$ amounts not converted")
    return None


def _f(v) -> float | None:
    try:
        x = float(str(v).strip().replace(",", ".")) if v not in (None, "") else None
        return x
    except ValueError:
        return None


def parse_fre_links(z: zipfile.ZipFile, year: int, cnpj: str) -> dict:
    """participacao_sociedade and transacao_parte_relacionada rows of one company (latest version)."""
    from . import holders
    names = set(z.namelist())

    def rows(table: str) -> list[dict]:
        member = f"fre_cia_aberta_{table}_{year}.csv"
        if member not in names:
            return []
        with z.open(member) as fh:
            got = [r for r in holders._reader(fh) if (r.get("CNPJ_Companhia") or "").strip() == cnpj]
        if not got:
            return []
        top = max(int(r.get("Versao") or 0) for r in got)
        return [r for r in got if int(r.get("Versao") or 0) == top]

    parts = [{"name": (r.get("Razao_Social") or "").strip(), "cnpj": (r.get("CNPJ") or "").strip(), "type": (r.get("Tipo_Sociedade") or "").strip(),
              "pct": _f(r.get("Participacao_Emissor")), "book": _f(r.get("Valor_Contabil")), "market": _f(r.get("Valor_Mercado")),
              "country": (r.get("Pais_Sede") or "").strip() or None, "activity": (r.get("Descricao_Atividades") or "").strip()[:200],
              "date": (r.get("Data_Valor_Contabil") or r.get("Data_Referencia") or "").strip()[:10]}
             for r in rows("participacao_sociedade") if (r.get("Razao_Social") or "").strip()]
    deals: dict[str, dict] = {}
    for r in rows("transacao_parte_relacionada"):
        name = (r.get("Parte_Relacionada") or "").strip()
        if not name:
            continue
        pos = (r.get("Posicao_Contratual_Emissor") or "").strip().lower()
        loan = (r.get("Emprestimo_Divida") or "").strip().upper() == "S"
        role = "partner" if loan else "customer" if pos.startswith("credor") else "supplier" if pos.startswith("devedor") else "partner"
        k = f"{norm_name(name)}|{role}"
        d = deals.setdefault(k, {"name": name, "doc": (r.get("Documento_Parte_Relacionada") or "").strip(), "role": role,
                                 "relation": (r.get("Relacao_Emissor") or "").strip()[:120], "amount": 0.0, "n": 0, "objects": [],
                                 "date": None, "loan": loan})
        d["amount"] += _f(r.get("Montante_Envolvido")) or 0.0
        d["n"] += 1
        obj = (r.get("Objeto_Contrato") or "").strip()
        if obj and len(d["objects"]) < 3:
            d["objects"].append(obj[:220])
        dt = (r.get("Data_Transacao") or "").strip()[:10]
        d["date"] = max(d["date"] or "", dt) or None
    return {"participations": parts, "deals": sorted(deals.values(), key=lambda d: -d["amount"])[:MAX_FRE_PARTIES]}


def fre_layers(target: dict, nodes: dict, links: list, notes: list, errors: list) -> None:
    from . import holders
    try:
        sec = holders._security(target["ticker"])
    except LookupError as e:
        errors.append(str(e))
        return
    cnpj = sec["cnpj"].strip()
    brl = _brl_rate(errors)
    for y in (date.today().year, date.today().year - 1, date.today().year - 2):
        try:
            path, meta = holders._fre_zip(y)
        except SourceError as e:
            errors.append(f"FRE {y}: {e}")
            continue
        key = f"splc:fre:{cnpj}:{y}"
        hit = store.kv_get(key)
        cached = json.loads(hit) if hit else None
        if cached and cached.get("fetched_at") == meta["fetched_at"]:
            data = cached["data"]
        else:
            with zipfile.ZipFile(path) as z:
                data = {"links": parse_fre_links(z, y, cnpj), "holders": holders.parse_fre(z, y, cnpj)}
            store.kv_set(key, json.dumps({"fetched_at": meta["fetched_at"], "data": data}, ensure_ascii=False))
        if not data["holders"] and not data["links"]["participations"] and not data["links"]["deals"]:
            continue
        label = f"CVM FRE {y}"
        link = (data["holders"] or {}).get("link")
        for p in data["links"]["participations"]:
            val = p["market"] or p["book"]
            nid = node_id(None, p["name"])
            info = resolve(p["name"])
            nid = node_id(info.get("ticker"), p["name"])
            _node(nodes, nid, name=p["name"], ticker=info.get("ticker"), country=p["country"] or info.get("country"),
                  **{k: info.get(k) for k in ("sector", "industry", "iso2", "mcap_usd")})
            what = f"{p['type']} · {p['pct']:.1f}%" if p.get("pct") is not None else p["type"]
            links.append(_link(nid, "investee", "fre", {"kind": "fre", "label": f"{label} · participações", "url": link, "date": p["date"], "detail": p["activity"]},
                               value_usd=_usd(val, "BRL", brl), value=val, ccy="BRL", pct=(p["pct"] / 100.0) if p.get("pct") is not None else None,
                               pct_of="investee_capital", period=p["date"], what=what))
        for d in data["links"]["deals"]:
            info = resolve(d["name"])
            nid = node_id(info.get("ticker"), d["name"])
            _node(nodes, nid, name=d["name"], ticker=info.get("ticker"), **{k: info.get(k) for k in ("sector", "industry", "country", "iso2", "mcap_usd")})
            what = ((d["objects"][0][:90] if d["objects"] else d["relation"][:90]) + (" · empréstimo / loan" if d["loan"] else "")
                    + (f" · {d['n']}×" if d["n"] > 1 else ""))
            links.append(_link(nid, d["role"], "fre", {"kind": "fre", "label": f"{label} · partes relacionadas", "url": link, "date": d["date"],
                                                      "detail": " | ".join([d["relation"], *d["objects"]]),
                                                      "note": "montante do contrato, não receita anual / contract amount, not annual revenue"},
                               value_usd=_usd(d["amount"] or None, "BRL", brl), value=d["amount"] or None, ccy="BRL", period=d["date"], what=what))
        for h in ((data["holders"] or {}).get("rows") or []):
            if h.get("depth") != 0 or h.get("kind") != "holder" or not (h.get("controller") or (h.get("total_pct") or 0) >= 0.05):
                continue
            info = resolve(h["name"]) if h.get("person") != "PF" else {}
            nid = node_id(info.get("ticker"), h["name"])
            _node(nodes, nid, name=h["name"], ticker=info.get("ticker"), **{k: info.get(k) for k in ("sector", "industry", "country", "iso2", "mcap_usd")})
            pct = h.get("total_pct")
            links.append(_link(nid, "investor", "fre", {"kind": "fre", "label": f"{label} · posição acionária", "url": link, "date": h.get("updated")},
                               value_usd=(pct * target["mcap_usd"]) if (pct and target.get("mcap_usd")) else None, pct=pct, pct_of="shares",
                               period=h.get("updated"), what="controlador / controller" if h.get("controller") else None))
        notes.append([f"CVM: Formulário de Referência {y} (versão mais recente nos dados abertos); valores em R$ convertidos pela PTAX.",
                      f"CVM: Reference Form {y} (latest version in the open data); R$ amounts converted at PTAX."])
        return
    notes.append(["Nenhum Formulário de Referência nos dados abertos da CVM nos últimos 3 anos.",
                  "No Reference Form in CVM's open data for the last 3 years."])


def peer_layer(target: dict, nodes: dict, links: list, errors: list) -> dict | None:
    """Industry peers (TradingView, same market, closest market cap first) as competitors; returns the target's row."""
    from . import compfree
    tid = target["ticker"]
    try:
        me, _, _ = compfree.lookup([tid])
    except (SourceError, ValueError) as e:
        errors.append(f"TradingView: {e}")
        return None
    if tid not in me:
        return None
    try:
        ids, info = compfree.find_peers(tid, me[tid], MAX_PEERS, "industry", "market")
    except (LookupError, SourceError, ValueError) as e:
        errors.append(f"peers: {e}")
        return me[tid]
    for pid in ids:
        _node(nodes, pid, ticker=pid)
        links.append(_link(pid, "competitor", "peer", {"kind": "peer", "label": f"TradingView · {info.get('level')}: {info.get('sector')}",
                                                      "url": None, "date": info.get("list_ingested_at")},
                           what=f"{info.get('sector')}"))
    return me[tid]


# ------------------------------------------------------------------ build (the free layers)

def target_profile(sec: str) -> dict:
    """{ticker, market, name, short, cik, cnpj, sec_cik (SEC filer for text: the ADR of a B3 company), filing}."""
    mk = market(sec)
    t = {"ticker": sec, "market": mk, "name": sec, "cik": None, "text_cik": None}
    if mk == "US":
        row = _sec().lookup(sec.removesuffix(".US"))
        if row:
            t.update(name=row.get("name") or sec, cik=int(row["cik"]), text_cik=int(row["cik"]))
    elif mk == "BR":
        from . import holders, relsec
        try:
            s = holders._security(sec)
            t.update(name=s.get("name") or sec, cnpj=s.get("cnpj"))
        except LookupError:
            pass
        root = re.match(r"^[A-Z]{4}", sec).group(0)
        adr = next((a for a, cls, _ in relsec.ADRS.get(root, []) if cls in (None, sec)), None) or next(
            (a for a, _, _ in relsec.ADRS.get(root, [])), None)
        if adr:
            row = _sec().lookup(adr)
            if row:
                t["text_cik"] = int(row["cik"])
                t["adr"] = adr
    t["short"] = short_name(t["name"])
    return t


def _progress(sec: str):
    def step(name: str, done: int = 0, total: int = 0):
        with _lock:
            j = _jobs.get(sec)
            if j is not None:
                j.update(step=name, done=done, total=total)
    return step


def build(sec: str) -> dict:
    """The free layers of one company (see the module text)."""
    progress = _progress(sec)
    nodes: dict[str, dict] = {}
    links: list[dict] = []
    notes: list[list[str]] = []
    errors: list[str] = []
    progress("profile")
    t = target_profile(sec)
    progress("market")
    tv = _tv_rows_by_id([sec]).get(sec) or {}
    t.update({k: tv.get(k) for k in ("sector", "industry", "country", "iso2", "mcap_usd", "revenue_usd")})
    if tv.get("name") and t["name"] == sec:
        t["name"] = display_name(tv["name"])
        t["short"] = short_name(t["name"])
    t["display"] = display_name(tv.get("name")) or t["name"]
    filing = None
    if t.get("text_cik"):
        try:
            filing = annual_filing(t["text_cik"])
        except SourceError as e:
            errors.append(f"SEC: {e}")
    revenue = None
    if filing and t["market"] == "US":
        progress("xbrl")
        try:
            revenue = own_xbrl(t, filing, nodes, links, notes)
        except (SourceError, ValueError) as e:
            errors.append(f"XBRL: {e}")
    if revenue and revenue.get("ccy") in (None, "USD"):
        t["revenue_usd"] = revenue["amount"]
    t["filing"] = filing
    mention = []
    if config.SEC_USER_AGENT:
        progress("search")
        cands, errs = reverse_candidates(t["name"], t.get("text_cik"))
        errors += errs
        progress("reverse", 0, len(cands))
        mention = reverse_xbrl(t, cands, nodes, links, progress)
    else:
        notes.append(["Sem contato da SEC (SOURCES → SEC_USER_AGENT): sem relatórios anuais nem varredura reversa.",
                      "No SEC contact (SOURCES → SEC_USER_AGENT): no annual reports and no reverse scan."])
    if t["market"] == "US":
        progress("holders")
        if not holdings_13f(t, nodes, links, notes) and config.SEC_USER_AGENT:
            holders_13dg(t, t.get("mcap_usd"), nodes, links, errors)
    elif t["market"] == "BR":
        progress("fre")
        fre_layers(t, nodes, links, notes, errors)
    progress("peers")
    peer_layer(t, nodes, links, errors)
    progress("enrich")
    enrich(nodes)
    sig = hashlib.sha1(json.dumps([(filing or {}).get("adsh"), sorted(c["adsh"] for c in mention)]).encode()).hexdigest()[:16]
    return {"v": V, "target": t, "nodes": nodes, "links": links, "notes": notes, "errors": errors[:20],
            "mentions": [{k: c.get(k) for k in ("cik", "company", "tickers", "adsh", "form", "date", "url")} for c in mention[:MAX_MENTIONS * 2]],
            "sig": sig, "built_at": now_iso(), "epoch": time.time()}


def enrich(nodes: dict) -> None:
    """Sector, industry, country and US$ market cap of the listed counterparties (TradingView), in batches."""
    want = [n["ticker"] for n in nodes.values() if n.get("ticker") and (not n.get("sector") or n.get("mcap_usd") is None)]
    got = _tv_rows_by_id(want)
    for n in nodes.values():
        d = got.get(n.get("ticker") or "")
        if d:
            for k in ("sector", "industry", "country", "iso2", "mcap_usd", "revenue_usd"):
                if n.get(k) in (None, ""):
                    n[k] = d.get(k)
            if not n.get("name") or n["name"] == n.get("ticker"):
                n["name"] = d.get("name")
        if not n.get("name"):
            n["name"] = n.get("ticker") or n["id"]


def _graph_key(sec: str) -> str:
    return f"splc:g:{sec}"


def _load(sec: str) -> dict | None:
    hit = store.kv_get(_graph_key(sec))
    if not hit:
        return None
    try:
        d = json.loads(hit)
    except ValueError:
        return None
    if not isinstance(d, dict) or d.get("v") != V:
        return None
    kvcache.touch(_graph_key(sec))
    return d


def _run(sec: str) -> None:
    try:
        d = build(sec)
        store.kv_set(_graph_key(sec), json.dumps(d, ensure_ascii=False))
        with _lock:
            _jobs.pop(sec, None)
    except Exception as e:  # noqa: BLE001 — reported to the screen
        with _lock:
            j = _jobs.get(sec) or {}
            j.update(state="error", error=str(e) or type(e).__name__, ended=time.time())
            _jobs[sec] = j


def start(sec: str) -> dict:
    with _lock:
        j = _jobs.get(sec)
        if j and j.get("state") == "running":
            return j
        j = {"state": "running", "step": "queued", "done": 0, "total": 0, "started": time.time()}
        _jobs[sec] = j
    _pool.submit(_run, sec)
    return j


# ------------------------------------------------------------------ AI layer

AI_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["relationships"],
    "properties": {"relationships": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["name", "role", "source", "quote", "what", "listed_name", "ticker_hint", "country", "pct_revenue", "value_usd"],
        "properties": {
            "name": {"type": "string"}, "role": {"type": "string", "enum": list(ROLES)}, "source": {"type": "string"},
            "quote": {"type": "string"}, "what": {"type": "string"}, "listed_name": {"type": ["string", "null"]},
            "ticker_hint": {"type": ["string", "null"]}, "country": {"type": ["string", "null"]},
            "pct_revenue": {"type": ["number", "null"]}, "value_usd": {"type": ["number", "null"]}}}}}}

AI_SYSTEM = """You map the business relationships of one company (the TARGET) for a market terminal's supply chain screen.
You get numbered sources: S0 is passages of the TARGET's own annual report; the other sources are passages of OTHER
companies' annual reports that mention the TARGET (the filer is named in the source tag).

List every relationship between the TARGET and a NAMED company that the text states, with the role of that company
relative to the TARGET:
  supplier   sells goods or services to the TARGET (foundry, components, memory, contract manufacturing, cloud, licences…)
  customer   buys from the TARGET (including distributors, OEMs/ODMs, cloud providers buying its products)
  partner    collaboration, joint development, alliance, ecosystem or strategic agreement without a clear buy/sell side
  competitor competes with the TARGET (named in a competition section or as a rival)
  investor   holds shares in the TARGET; investee: the TARGET holds shares in it or invested in it

Rules:
- Only what the text states. No outside knowledge, no guesses, no relationships between two other companies.
- In a source other than S0 the counterparty is ALWAYS that source's filer, and only its relationship with the TARGET
  counts (e.g. "NVIDIA accounted for 30% of our revenue" in Fabrinet's report → Fabrinet is a supplier of NVIDIA).
- quote: copy one short sentence or clause EXACTLY as written in the source (it is checked word for word), at most
  300 characters, that shows the relationship.
- what: 2-6 words on what the relationship is about (e.g. "wafer foundry", "HBM memory", "GPU cloud capacity").
- listed_name: the listed company (or listed parent) the name refers to, if the text or common usage makes it
  unambiguous (TSMC → Taiwan Semiconductor Manufacturing; Foxconn → Hon Hai Precision Industry); else null.
  ticker_hint: its main exchange ticker if you are sure (e.g. "2330.TW", "AAPL"), else null. country: HQ country if
  stated or unambiguous, else null.
- pct_revenue / value_usd: only when the quote itself states the percentage of revenue or the amount in US$ (as a
  fraction for pct: 22% → 0.22); else null.
- Skip generic categories ("cloud service providers", "a customer"), governments' agencies are allowed, people are not.
- One entry per company and role; at most 120 entries; most important first."""

_REL_RX = re.compile(r"customer|client|supplier|vendor|foundr|manufactur|partner|collaborat|compet|invest|acqui|agreement|"
                     r"subcontract|licens|joint venture|alliance|ecosystem|distribut|\bodm|\boem|hyperscal|cloud service|"
                     r"purchase|procure|sourc|wafer|memory|depend on|rely on|relies on", re.I)
_CAPS = re.compile(r"\b[A-Z][A-Za-z0-9&.\-]{2,}(?:\s+[A-Z][A-Za-z0-9&.\-]+)*")


def own_passages(url: str, limit: int = AI_OWN_CHARS) -> str:
    """Paragraphs of an annual report that speak of relationships and name companies, in document order."""
    from . import docsearch
    d = docsearch.load(url)
    scored = []
    for i, b in enumerate(d.get("blocks") or []):
        txt = (b.get("text") or "").strip()
        if len(txt) < 80 or "rows" in b or b.get("h"):
            continue
        rel = len(_REL_RX.findall(txt))
        if not rel:
            continue
        caps = len({m for m in _CAPS.findall(txt) if not m.isupper() or len(m) <= 6})
        scored.append((rel + min(caps, 8) * 0.7, i, txt[:2200]))
    keep, used = [], 0
    for s, i, txt in sorted(scored, reverse=True):
        if used + len(txt) > limit:
            continue
        keep.append((i, txt))
        used += len(txt)
    return "\n\n".join(txt for _, txt in sorted(keep))


def mention_passages(url: str, name: str, limit: int = AI_SNIPPET_CHARS) -> str:
    """The paragraphs of another filer's report that name the company (up to `limit` characters)."""
    from . import docsearch
    d = docsearch.load(url)
    terms = mention_terms(name)
    rx = re.compile(r"\b(?:" + "|".join(re.escape(x) for x in sorted(terms, key=len, reverse=True)) + r")\b", re.I)
    hits = []
    for i, b in enumerate(d.get("blocks") or []):
        txt = (b.get("text") or "").strip()
        if "rows" in b or not rx.search(txt):
            continue
        hits.append((len(_REL_RX.findall(txt)), -i, txt))
    out, used = [], 0
    for _, _, txt in sorted(hits, reverse=True)[:4]:
        m = rx.search(txt)
        lo = max(0, m.start() - 500) if len(txt) > 900 else 0
        piece = txt[lo:lo + 900]
        if used + len(piece) > limit:
            break
        out.append(piece)
        used += len(piece)
    return "\n…\n".join(out)


def _squash(s: str) -> str:
    s = _ascii(s).lower().replace("’", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"[^a-z0-9%$.]+", " ", s).strip()


def quote_found(quote: str, text: str) -> bool:
    """The quote appears in the text, ignoring case, punctuation and spacing (at least 25 characters of it)."""
    q = _squash(quote)
    return len(q) >= 25 and q in _squash(text)


def _number_in(quote: str, pct: float | None, value: float | None) -> tuple[float | None, float | None]:
    """Keep the model's % / US$ only when the quote states that number."""
    digits = re.sub(r"[^0-9.]", " ", quote)
    nums = {float(x) for x in re.findall(r"\d+(?:\.\d+)?", digits)}
    p = pct if (pct is not None and 0 < pct <= 1 and any(abs(n - pct * 100) < 0.6 for n in nums)) else None
    v = None
    if value is not None and value > 0:
        for scale in (1, 1e3, 1e6, 1e9, 1e12):
            if any(abs(n * scale - value) <= 0.02 * value for n in nums):
                v = value
                break
    return p, v


def ai_inputs(g: dict) -> list[dict]:
    """[{id, kind, filer, form, date, url, text}] for the model: S0 the own report, S1… the mentions."""
    t = g["target"]
    srcs = []
    f = t.get("filing")
    if f and f.get("url"):
        try:
            txt = own_passages(f["url"])
            if txt:
                srcs.append({"id": "S0", "kind": "own", "filer": t.get("display") or t["name"], "form": f.get("form"), "date": f.get("filed"),
                             "url": f["url"], "text": txt})
        except (SourceError, LookupError, ValueError):
            pass
    n = 1
    for c in g.get("mentions") or []:
        if n > MAX_MENTIONS or not c.get("url"):
            continue
        try:
            txt = mention_passages(c["url"], t["name"])
        except (SourceError, LookupError, ValueError):
            continue
        if txt:
            srcs.append({"id": f"S{n}", "kind": "mention", "filer": c["company"], "cik": c.get("cik"), "tickers": c.get("tickers") or [],
                         "form": c.get("form"), "date": c.get("date"), "url": c["url"], "text": txt})
            n += 1
    return srcs


def _ai_key(sec: str) -> str:
    return f"splc:ai:{sec}"


def ai_state(sec: str, g: dict | None) -> dict:
    """What the screen shows about the AI layer, without spending anything."""
    if sec in _ai_running:
        return {"state": "running"}
    hit = store.kv_get(_ai_key(sec))
    rec = json.loads(hit) if hit else None
    if rec and g and rec.get("sig") == g.get("sig"):
        if rec.get("error"):
            return {"state": "error", "error": rec["error"], "at": rec.get("at")}
        return {"state": "ready", **{k: rec.get(k) for k in ("model", "cost", "at", "kept", "dropped", "sources")}}
    try:
        ai._key()
    except ValueError as e:
        return {"state": "disabled", "reason": str(e)}
    if not ai.consent()["given"]:
        return {"state": "disabled", "reason": str(ai.ConsentRequired())}
    return {"state": "missing"}


def ai_extract(sec: str, force: bool = False) -> dict:
    """Run the AI layer for a built company (see the module text). {disabled: reason} without a key or the consent."""
    g = _load(sec)
    if not g:
        raise LookupError("a cadeia ainda está sendo montada / the chain is still being built")
    hit = store.kv_get(_ai_key(sec))
    rec = json.loads(hit) if hit else None
    if rec and rec.get("sig") == g["sig"] and not rec.get("error") and not force:
        return {**rec, "cached": True}
    try:
        ai._key()
        ai.require_consent()
    except ValueError as e:
        return {"disabled": str(e)}
    with _lock:
        if sec in _ai_running:
            raise ValueError("a leitura por IA já está rodando / the AI reading is already running")
        _ai_running[sec] = time.time()
    try:
        return _ai_run(sec, g)
    except Exception as e:
        store.kv_set(_ai_key(sec), json.dumps({"sig": g["sig"], "error": str(e) or type(e).__name__, "at": now_iso()}))
        raise
    finally:
        with _lock:
            _ai_running.pop(sec, None)


def _ai_run(sec: str, g: dict) -> dict:
    t = g["target"]
    srcs = ai_inputs(g)
    if not srcs:
        rec = {"sig": g["sig"], "links": [], "nodes": {}, "model": None, "cost": 0, "at": now_iso(), "kept": 0, "dropped": 0, "sources": 0,
               "note": ["Nenhum texto de relatório anual disponível (SEC) para a IA ler.", "No annual report text (SEC) for the AI to read."]}
        store.kv_set(_ai_key(sec), json.dumps(rec, ensure_ascii=False))
        return rec
    model = ai.cheapest_model()
    body = "\n\n".join(
        f'<source id="{s["id"]}" kind="{s["kind"]}" filer="{s["filer"]}" form="{s.get("form") or ""}" date="{s.get("date") or ""}">\n{s["text"]}\n</source>'
        for s in srcs)
    req = {**ai.base_body(model, AI_EFFORT, AI_MAX_TOKENS),
           "system": [{"type": "text", "text": AI_SYSTEM}],
           "messages": [{"role": "user", "content": f'<target name="{t.get("display") or t["name"]}" ticker="{sec}"/>\n\n{body}'}]}
    req["output_config"] = {**req["output_config"], "format": {"type": "json_schema", "schema": AI_SCHEMA}}
    msg = ai.call("splc_extract", req, ref=sec)   # a literal: test_ai_budget lists every caller of the model by it
    if msg.get("stop_reason") == "refusal":
        raise ValueError("a IA recusou esta leitura / the AI refused this reading")
    try:
        out = json.loads(ai.text_of(msg))
        rels = out.get("relationships") if isinstance(out, dict) else None
    except ValueError:
        rels = None
    if not isinstance(rels, list):
        raise ValueError("a IA devolveu uma resposta inválida / the AI returned an invalid answer")
    by_id = {s["id"]: s for s in srcs}
    nodes: dict[str, dict] = {}
    links: list[dict] = []
    dropped = 0
    seen = set()
    for r in rels[:160]:
        if not isinstance(r, dict) or r.get("role") not in ROLES:
            dropped += 1
            continue
        s = by_id.get(str(r.get("source") or "").strip())
        quote = str(r.get("quote") or "").strip()[:400]
        if not s or not quote_found(quote, s["text"]):
            dropped += 1
            continue
        if s["kind"] == "mention":
            name, hint = s["filer"], None
            tick = f"{s['tickers'][0]}.US" if s.get("tickers") else None
        else:
            name = str(r.get("name") or "").strip()[:120]
            hint = (str(r.get("listed_name") or "").strip() or None)
            tick = None
        if not name or same_company(name, t["name"]) or same_company(name, t.get("display")) or is_anonymous(name):
            dropped += 1
            continue
        info = {"ticker": tick} if tick else resolve(name, hint)
        if not info.get("ticker") and r.get("ticker_hint"):
            th = str(r["ticker_hint"]).strip().upper()
            try:
                cand = canonical(th)
                rows = _tv_rows_by_id([cand])
                if cand in rows and same_company(rows[cand].get("name"), hint or name):
                    info = {**rows[cand], "ticker": cand}
            except ValueError:
                pass
        if info.get("ticker") == sec:
            dropped += 1
            continue
        nid = node_id(info.get("ticker"), hint or name)
        if (nid, r["role"]) in seen:
            continue
        seen.add((nid, r["role"]))
        country = info.get("country") or (str(r.get("country")).strip() if r.get("country") else None)
        from . import dsetgeo
        _node(nodes, nid, name=info.get("name") or hint or name, ticker=info.get("ticker"), cik=info.get("cik") or s.get("cik"),
              country=country, iso2=info.get("iso2") or (dsetgeo.find(country) if country else None),
              **{k: info.get(k) for k in ("sector", "industry", "mcap_usd")})
        pct, val = _number_in(quote, r.get("pct_revenue"), r.get("value_usd"))
        links.append(_link(nid, r["role"], "ai",
                           {"kind": "ai", "label": f"{s['filer']} {s.get('form') or ''} {str(s.get('date') or '')[:10]}".strip(), "url": s.get("url"),
                            "date": s.get("date"), "quote": quote, "source": s["id"]},
                           value_usd=val, value=val, ccy="USD" if val else None, pct=pct,
                           pct_of=("counterparty_revenue" if s["kind"] == "mention" and r["role"] == "supplier" else "target_revenue") if pct else None,
                           what=str(r.get("what") or "").strip()[:80] or None))
    enrich(nodes)
    rec = {"sig": g["sig"], "links": links, "nodes": nodes, "model": model, "cost": msg.get("_cost"), "at": now_iso(),
           "kept": len(links), "dropped": dropped, "sources": len(srcs), "note": ai.NOTE_AI}
    store.kv_set(_ai_key(sec), json.dumps(rec, ensure_ascii=False))
    return rec


# ------------------------------------------------------------------ payload

_PRIORITY = {b: i for i, b in enumerate(BASES)}


def merge(links: list[dict]) -> list[dict]:
    """One link per counterparty and role: evidence from every source; the value and % from the most direct one
    (filing data before 13F, FRE and the AI). An industry peer that a filing ties to the company in another role
    (TSMC: a supplier) is not also listed as a competitor."""
    other = {ln["node"] for ln in links if ln["basis"] != "peer" and ln["role"] != "competitor"}
    links = [ln for ln in links if ln["basis"] != "peer" or ln["node"] not in other]
    out: dict[tuple, dict] = {}
    for ln in sorted(links, key=lambda x: _PRIORITY.get(x["basis"], 9)):
        k = (ln["node"], ln["role"])
        cur = out.get(k)
        if not cur:
            out[k] = {**ln, "evidence": list(ln["evidence"]), "bases": [ln["basis"]]}
            continue
        cur["evidence"] += ln["evidence"]
        if ln["basis"] not in cur["bases"]:
            cur["bases"].append(ln["basis"])
        for f in ("value_usd", "value", "ccy", "pct", "pct_of", "scope", "period", "what"):
            if cur.get(f) in (None, "") and ln.get(f) not in (None, ""):
                cur[f] = ln[f]
    return list(out.values())


def payload(sec: str, g: dict, building: dict | None = None) -> dict:
    links = list(g["links"])
    nodes = {k: dict(v) for k, v in g["nodes"].items()}
    ai_st = ai_state(sec, g)
    ai_note = None
    if ai_st["state"] == "ready":
        rec = json.loads(store.kv_get(_ai_key(sec)) or "{}")
        links += rec.get("links") or []
        for k, v in (rec.get("nodes") or {}).items():
            if k in nodes:
                for f, x in v.items():
                    if nodes[k].get(f) in (None, "") and x not in (None, ""):
                        nodes[k][f] = x
            else:
                nodes[k] = v
        ai_note = rec.get("note")
    merged = merge(links)
    used = {ln["node"] for ln in merged}
    counts = {r: sum(1 for ln in merged if ln["role"] == r) for r in ROLES}
    t = g["target"]
    return {"ticker": sec, "state": "ready", "target": {k: t.get(k) for k in ("ticker", "market", "name", "display", "short", "cik", "cnpj", "adr",
                                                                         "sector", "industry", "country", "iso2", "mcap_usd", "revenue_usd", "filing")},
            "nodes": [nodes[k] for k in nodes if k in used], "links": merged, "counts": counts, "total": len(merged),
            "valued": sum(1 for ln in merged if ln.get("value_usd")), "notes": g.get("notes") or [], "errors": g.get("errors") or [],
            "ai": {**ai_st, "note": ai_note}, "built_at": g.get("built_at"), "stale": (time.time() - g.get("epoch", 0)) > GRAPH_TTL,
            "building": building, "fixture": bool(g.get("fixture"))}


def view(raw: str, q: dict | None = None) -> dict:
    q = q or {}
    sec = canonical(raw)
    if config.MODE == "fixtures":
        return payload(sec, fixture_graph(sec))
    refresh = str(q.get("refresh") or "").strip() not in ("", "0")
    g = _load(sec)
    with _lock:
        j = dict(_jobs.get(sec) or {})
    if j.get("state") == "error" and not refresh:
        if g:
            return {**payload(sec, g), "build_error": j.get("error")}
        raise LookupError(f"{sec}: {j.get('error')}")
    if refresh or not g or (time.time() - g.get("epoch", 0)) > GRAPH_TTL:
        j = start(sec) if (refresh or j.get("state") != "running") else j
    building = {k: j.get(k) for k in ("step", "done", "total", "started")} if j.get("state") == "running" else None
    if g:
        return payload(sec, g, building)
    return {"ticker": sec, "state": "building", "building": building}


def fixture_graph(sec: str) -> dict:
    """Fixtures mode: an obviously synthetic chain (no real company data), so the screen can be exercised offline."""
    nodes, links = {}, []
    roles = [("customer", 6), ("supplier", 5), ("partner", 4), ("competitor", 4), ("investor", 3), ("investee", 2)]
    countries = [("United States", "US"), ("Taiwan", "TW"), ("South Korea", "KR"), ("Japan", "JP"), ("Germany", "DE"), ("Brazil", "BR"), ("China", "CN")]
    sectors = ["Electronic Technology", "Technology Services", "Retail Trade", "Finance", "Producer Manufacturing"]
    i = 0
    for role, n in roles:
        for k in range(n):
            i += 1
            nid = f"n:fixture-{role}-{k + 1}"
            c = countries[i % len(countries)]
            nodes[nid] = {"id": nid, "name": f"Fixture {role.title()} {chr(65 + k)}", "ticker": None, "sector": sectors[i % len(sectors)],
                          "industry": None, "country": c[0], "iso2": c[1], "mcap_usd": 1e9 * (20 - i % 17), "revenue_usd": None, "cik": None,
                          "anonymous": False}
            val = None if role == "competitor" or k == n - 1 else 1e8 * (n - k) * (3 if role == "customer" else 1)
            links.append(_link(nid, role, "xbrl" if role in ("customer", "supplier") else "13f" if role in ("investor", "investee") else "peer",
                               {"kind": "fixture", "label": "fixture", "url": None, "date": "2026-01-31"}, value_usd=val, value=val, ccy="USD",
                               pct=(0.05 * (n - k)) if role == "customer" else None, pct_of="target_revenue" if role == "customer" else None,
                               what="fixture"))
    t = {"ticker": sec, "market": market(sec), "name": f"{sec} (fixture)", "display": f"{sec} (fixture)", "short": sec, "sector": "Electronic Technology",
         "industry": "Semiconductors", "country": "United States", "iso2": "US", "mcap_usd": 1e11, "revenue_usd": 1e10, "filing": None}
    return {"v": V, "target": t, "nodes": nodes, "links": links, "notes": [["Modo fixtures: cadeia sintética.", "Fixtures mode: synthetic chain."]],
            "errors": [], "mentions": [], "sig": "fixture", "built_at": now_iso(), "epoch": time.time(), "fixture": True}


# ------------------------------------------------------------------ routes

def h_splc(q, ticker):
    """SPLC: supply chain map of a company — customers, suppliers, partners, competitors, investors and investees with
    the disclosed value of each link (SEC XBRL customer concentration, the reverse scan of other filers' XBRL, 13F,
    13D/G, CVM FRE, TradingView industry peers, and the cached AI reading of the filings). state=building with the
    step while the free layers are first built (poll again); refresh=1 rebuilds them past the caches."""
    return view(ticker, q)


def h_splc_ai(body):
    """SPLC: the AI reading of the company's annual report and of the passages where other filers mention it (on the
    first open, the user's key within the daily AI ceiling; public data only). Body: {ticker, refresh}. Every kept
    relationship quotes its source word for word. {disabled: reason} without a key or the AI consent."""
    body = body or {}
    sec = canonical(str(body.get("ticker") or ""))
    if config.MODE == "fixtures":
        return {"disabled": "modo fixtures / fixtures mode"}
    return ai_extract(sec, force=bool(body.get("refresh")))


ROUTES_GET = [(r"^/api/splc/([A-Za-z0-9.\-]+)$", h_splc)]
ROUTES_POST = [(r"^/api/splc/ai$", h_splc_ai)]
