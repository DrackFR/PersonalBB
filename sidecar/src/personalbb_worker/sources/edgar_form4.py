"""SEC EDGAR Form 4 (statements of changes in beneficial ownership): US insider transactions for INS.

Listing: the issuer's submissions JSON (edgar.submissions, cached 1 day) lists the Form 4 / 4/A filed by its
insiders under the issuer CIK (filings.recent, ~1000 newest filings of every form). Older filings live in the
filings.files[] pages (https://data.sec.gov/submissions/<name>, arrays at the top level); those pages are read only
when the requested window starts before the oldest recent row, at most MAX_PAGES of them.

Documents: primaryDocument is the XSL-rendered path ("xslF345X06/form4.xml"); the raw XML is the same file name
without the "xslF345X…/" folder. Each XML is cached forever (a filing never changes; an amendment is a new
filing). The issuer's submissions also list the Form 4s the company itself files as a reporting owner of OTHER
issuers (e.g. Berkshire's purchases of OXY); a document whose issuerCik is not the requested CIK is dropped (with a
note). At most MAX_DOCS documents of the issuer per request, newest first, and at most 2 × MAX_DOCS downloads; the
response says when the list was truncated. A document the SEC does not serve (SourceError) is skipped with a note and
the response is marked "partial"; when the source asks to wait (circuit open, rate limit) the loop stops there, and
when no document could be read at all the SourceError propagates.

XML (root ownershipDocument, no namespace): issuer, reportingOwner (repeats for joint filers: the filing is
counted once and the names are joined), nonDerivativeTable/nonDerivativeTransaction and
derivativeTable/derivativeTransaction. Transaction codes: P = purchase -> "buy", S = sale -> "sell"; every other
code (A award, M exercise, F tax withholding, G gift…) and every derivative row is "other", kept out of the sums,
with the code's meaning as the movement text. A price that is empty, absent or given only in a footnote is None,
never 0. 4/A: replaces the rows of the filing it amends — with dateOfOriginalSubmission, the filing made that day
by an overlapping owner CIK (period and joint-filer list may have been corrected; nothing is replaced when that
filing is not loaded); without it, the latest earlier filing with the same owner CIK(s) + periodOfReport.

Parsed with xml.etree (no defusedxml in the stdlib): documents declaring a DTD or entities are refused.

Fixtures mode never touches the network (fixture_transactions for DEMO.US, fictional).
"""

import json
import re
import xml.etree.ElementTree as ET
from datetime import date, timedelta

from .. import fixtures, net
from ..net import SourceError
from . import edgar

SOURCE = edgar.SOURCE
FORMS = ("4", "4/A")
MAX_DOCS = 120           # Form 4 documents parsed per request (newest first)
MAX_PAGES = 3            # older submissions pages read per request
DOC_TTL = 3650 * 86400   # filings never change
PAGE_TTL = 30 * 86400    # older submissions pages only grow when a filing ages out of "recent"
DAY = 86400
FIXTURE_SYMBOL = "DEMO.US"

# role groups for the US (market-neutral labels live in insiders.ROLE_LABELS; "board" reuses the BR label)
ROLE_LABELS = {"officer": ("Diretores executivos (officers)", "Officers"),
               "tenPercent": ("Acionista com 10%+", "10% owner"),
               "other": ("Outro vínculo", "Other")}
ROLE_ORDER = ("officer", "board", "tenPercent", "other")

# Form 4 transaction codes (General Instructions, item 8): code -> (pt, en)
CODES = {
    "P": ("Compra em mercado aberto ou privada", "Open market or private purchase"),
    "S": ("Venda em mercado aberto ou privada", "Open market or private sale"),
    "V": ("Informada voluntariamente antes do prazo", "Voluntarily reported earlier than required"),
    "A": ("Concessão, prêmio ou outra aquisição do emissor", "Grant, award or other acquisition from the issuer"),
    "D": ("Alienação ao emissor", "Disposition to the issuer"),
    "F": ("Pagamento de exercício ou imposto com ações", "Exercise price or tax paid with securities"),
    "I": ("Transação discricionária", "Discretionary transaction"),
    "M": ("Exercício ou conversão de derivativo (isento)", "Exercise or conversion of derivative (exempt)"),
    "C": ("Conversão de derivativo", "Conversion of derivative security"),
    "E": ("Expiração de posição vendida em derivativo", "Expiration of short derivative position"),
    "H": ("Expiração/cancelamento de posição comprada em derivativo", "Expiration or cancellation of long derivative position"),
    "O": ("Exercício de derivativo fora do dinheiro", "Exercise of out-of-the-money derivative"),
    "X": ("Exercício de derivativo no/dentro do dinheiro", "Exercise of in- or at-the-money derivative"),
    "G": ("Doação", "Bona fide gift"),
    "L": ("Pequena aquisição", "Small acquisition"),
    "W": ("Herança ou testamento", "Acquisition or disposition by will or laws of descent"),
    "Z": ("Depósito/saque em voting trust", "Deposit into or withdrawal from voting trust"),
    "J": ("Outra aquisição ou alienação", "Other acquisition or disposition"),
    "K": ("Swap de ações ou similar", "Equity swap or similar"),
    "U": ("Alienação em oferta por troca de controle", "Disposition in a change-of-control tender"),
}
_PRIMARY_DIR = re.compile(r"^xslF345X\d+/")
_UNSAFE = re.compile(rb"<!(DOCTYPE|ENTITY)", re.I)


def kind_of(code: str | None) -> str:
    return {"P": "buy", "S": "sell"}.get((code or "").strip().upper(), "other")


def movement(code: str | None) -> tuple[str | None, str | None]:
    c = (code or "").strip().upper()
    if not c:
        return None, None
    pt, en = CODES.get(c, ("Código não documentado", "Undocumented code"))
    return f"{c} · {pt}", f"{c} · {en}"


# ------------------------------------------------------------------ parser

def _txt(node, path: str) -> str | None:
    """Text at path (…/value for the SEC's value-wrapped fields); None when absent or blank."""
    if node is None:
        return None
    e = node.find(path)
    if e is None or e.text is None:
        return None
    s = e.text.strip()
    return s or None


def _num(node, path: str) -> float | None:
    s = _txt(node, path)
    if s is None:
        return None
    try:
        return float(s.replace(",", ""))
    except ValueError:
        return None


def _bool(node, path: str) -> bool | None:
    s = _txt(node, path)
    if s is None:
        return None
    return s.lower() in ("1", "true")


def _owner(o) -> dict:
    rel = o.find("reportingOwnerRelationship")
    flags = {k: bool(_bool(rel, k)) for k in ("isDirector", "isOfficer", "isTenPercentOwner", "isOther")}
    title, other = _txt(rel, "officerTitle"), _txt(rel, "otherText")
    groups = [g for g, on in (("officer", flags["isOfficer"]), ("board", flags["isDirector"]),
                              ("tenPercent", flags["isTenPercentOwner"]), ("other", flags["isOther"])) if on]
    parts = []
    if flags["isOfficer"]:
        parts.append(title or "Officer")
    if flags["isDirector"]:
        parts.append("Director")
    if flags["isTenPercentOwner"]:
        parts.append("10% Owner")
    if flags["isOther"]:
        parts.append(other or "Other")
    return {"cik": (_txt(o, "reportingOwnerId/rptOwnerCik") or "").lstrip("0") or None,
            "name": _txt(o, "reportingOwnerId/rptOwnerName"), "groups": groups or ["other"],
            "role": "; ".join(parts) or None}


def parse_form4(xml: bytes | str, accession: str = "", filing_date: str | None = None, link: str = "") -> dict:
    """One Form 4 / 4/A document -> {"document_type", "period", "original", "owners", "owner_key", "rows", ...}.

    Raises ValueError for documents that are not a parseable ownershipDocument (or declare a DTD/entities)."""
    data = xml.encode("utf-8") if isinstance(xml, str) else xml
    if _UNSAFE.search(data):
        raise ValueError("Form 4 com DTD/entidades recusado / Form 4 with DTD/entities refused")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        raise ValueError(f"Form 4 ilegível: {e} / unreadable Form 4: {e}") from e
    if root.tag != "ownershipDocument":
        raise ValueError(f"não é um ownershipDocument ({root.tag}) / not an ownershipDocument ({root.tag})")
    doc_type = _txt(root, "documentType")
    period = (_txt(root, "periodOfReport") or "")[:10] or None
    owners = [_owner(o) for o in root.findall("reportingOwner")]
    # joint filers: the filing counts once; the role group is the most specific one any filer holds
    group = next((g for g in ROLE_ORDER if any(g in o["groups"] for o in owners)), "other")
    lead = next((o for o in owners if group in o["groups"]), owners[0] if owners else {})
    name = " / ".join(o["name"] for o in owners if o.get("name")) or None
    owner_cik = ",".join(o["cik"] for o in owners if o.get("cik")) or None
    plan = _bool(root, "aff10b5One")
    base = {"name": name, "owner_cik": owner_cik, "role_group": group, "role": lead.get("role"),
            "filing_date": filing_date, "report_date": period, "accession": accession, "link": link,
            "plan_10b5_1": plan, "amendment": (doc_type or "").upper().endswith("/A")}
    rows = []
    tables = (("nonDerivativeTable/nonDerivativeTransaction", False), ("derivativeTable/derivativeTransaction", True))
    for path, derivative in tables:
        for t in root.findall(path):
            code = _txt(t, "transactionCoding/transactionCode")
            qty = _num(t, "transactionAmounts/transactionShares/value")
            price = _num(t, "transactionAmounts/transactionPricePerShare/value")
            kind = "other" if derivative else kind_of(code)
            mv_pt, mv_en = movement(code)
            rows.append({
                **base, "id": f"{accession}:{len(rows) + 1}",
                "date": (_txt(t, "transactionDate/value") or "")[:10] or None, "kind": kind, "code": code,
                "movement": mv_pt, "movement_en": mv_en, "derivative": derivative,
                "security_type": _txt(t, "securityTitle/value"), "security_class": None,
                "acquired_disposed": _txt(t, "transactionAmounts/transactionAcquiredDisposedCode/value"),
                "qty": qty, "price": price, "value": qty * price if qty is not None and price is not None else None,
                "shares_after": _num(t, "postTransactionAmounts/sharesOwnedFollowingTransaction/value"),
                "direct": _txt(t, "ownershipNature/directOrIndirectOwnership/value"),
                "nature": _txt(t, "ownershipNature/natureOfOwnership/value"),
                "underlying": _txt(t, "underlyingSecurity/underlyingSecurityTitle/value") if derivative else None,
            })
    return {"document_type": doc_type, "period": period, "original": (_txt(root, "dateOfOriginalSubmission") or "")[:10] or None,
            "issuer": {"cik": _txt(root, "issuer/issuerCik"), "name": _txt(root, "issuer/issuerName"),
                       "symbol": _txt(root, "issuer/issuerTradingSymbol")},
            "owners": owners, "owner_key": (owner_cik or name or "?", period), "accession": accession,
            "filing_date": filing_date, "rows": rows}


def apply_amendments(docs: list[dict]) -> list[dict]:
    """Rows of every document after 4/A replacements, newest filing first.

    With dateOfOriginalSubmission, a 4/A replaces the earlier filing made on that date by an overlapping owner CIK
    (a 4/A often corrects the transaction date, hence periodOfReport, or adds/drops a joint filer), preferring one
    with the same owner CIK(s) + periodOfReport; when no loaded filing matches that date (original filed before the
    window or cut by the cap) nothing is replaced. Without the date it replaces the latest earlier filing with the
    same owner CIK(s) + periodOfReport. Originals never replace each other (an insider may file several Form 4s for
    one period)."""
    kept: list[dict] = []
    for d in sorted(docs, key=lambda d: (d.get("filing_date") or "", d.get("accession") or "")):
        if (d.get("document_type") or "").upper().endswith("/A"):
            key = d["owner_key"]
            if d.get("original"):
                ids = set((key[0] or "").split(","))
                hit = [i for i, k in enumerate(kept) if k.get("filing_date") == d["original"]
                       and ids & set((k["owner_key"][0] or "").split(","))]
                hit = [i for i in hit if kept[i]["owner_key"] == key] or hit[-1:]
            else:
                hit = [i for i, k in enumerate(kept) if k["owner_key"] == key][-1:]
            for i in reversed(hit):
                kept.pop(i)
        kept.append(d)
    kept.reverse()
    return [r for d in kept for r in d["rows"]]


# ------------------------------------------------------------------ listing

def window(months: int, today: date | None = None) -> tuple[str, str]:
    end = today or date.today()
    return (end - timedelta(days=round(months * 30.44))).isoformat(), end.isoformat()


def _submissions(cik: int, force: bool = False) -> tuple[dict, dict]:
    if not force:
        return edgar.submissions(cik)
    path, meta = net.cached_file(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", SOURCE, f"submissions_{cik}.json",
                                 60, headers=edgar._headers())
    return json.loads(path.read_text("utf-8")), meta


def _page(name: str) -> dict:
    if not re.fullmatch(r"[A-Za-z0-9_\-]+\.json", name or ""):
        raise SourceError(SOURCE, f"página de submissions inesperada: {name!r} / unexpected submissions page: {name!r}")
    path, _ = net.cached_file(f"https://data.sec.gov/submissions/{name}", SOURCE, f"submissions_page_{name}", PAGE_TTL,
                              headers=edgar._headers())
    return json.loads(path.read_text("utf-8"))


def _rows(cols: dict) -> list[dict]:
    forms = cols.get("form") or []

    def col(k, i):
        v = cols.get(k) or []
        return (v[i] if i < len(v) else "") or ""

    return [{"accession": col("accessionNumber", i), "filing_date": col("filingDate", i), "form": f,
             "report_date": col("reportDate", i), "primary": col("primaryDocument", i)}
            for i, f in enumerate(forms)]


def list_filings(cik: int, start: str, end: str, force: bool = False) -> dict:
    """Form 4 / 4/A filed in [start, end], newest first: {"name", "filings", "pages_read", "complete_from", "meta"}."""
    sub, meta = _submissions(cik, force)
    filings = sub.get("filings") or {}
    rows = _rows(filings.get("recent") or {})
    oldest = min((r["filing_date"] for r in rows if r["filing_date"]), default=None)
    pages_read, complete_from = 0, None
    if oldest and start < oldest:
        files = sorted(filings.get("files") or [], key=lambda f: f.get("filingTo") or "", reverse=True)
        needed = [f for f in files if (f.get("filingTo") or "9999") >= start]
        for f in needed[:MAX_PAGES]:
            rows += _rows(_page(f.get("name") or ""))
            pages_read += 1
        if len(needed) > MAX_PAGES:  # older pages left unread: history only from the last page read
            complete_from = needed[MAX_PAGES - 1].get("filingFrom") or oldest
    seen, out = set(), []
    for r in rows:
        if r["form"] in FORMS and start <= r["filing_date"] <= end and r["accession"] not in seen:
            seen.add(r["accession"])
            out.append(r)
    out.sort(key=lambda r: (r["filing_date"], r["accession"]), reverse=True)
    return {"name": sub.get("name"), "filings": out, "pages_read": pages_read, "complete_from": complete_from,
            "meta": meta}


def doc_urls(cik: int, accession: str, primary: str) -> tuple[str, str]:
    """(raw XML URL, rendered document URL)."""
    folder = f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-', '')}/"
    return folder + _PRIMARY_DIR.sub("", primary), folder + primary


def fetch_doc(cik: int, f: dict) -> dict:
    raw, rendered = doc_urls(cik, f["accession"], f["primary"])
    path, _ = net.cached_file(raw, SOURCE, f"form4_{f['accession']}.xml", DOC_TTL, headers=edgar._headers())
    return parse_form4(path.read_bytes(), f["accession"], f["filing_date"], rendered)


# ------------------------------------------------------------------ public

def _cik(symbol: str) -> dict:
    row = edgar.lookup(symbol) or (edgar.lookup(symbol.replace(".", "-")) if "." in symbol else None)
    if not row:
        raise LookupError(f"{symbol}: não encontrado na lista da SEC (defina SEC_USER_AGENT em SOURCES) / {symbol}: not found in the SEC list (set SEC_USER_AGENT in SOURCES)")
    return row


def _issuer_cik(d: dict) -> int | None:
    try:
        return int((d.get("issuer") or {}).get("cik") or "")
    except ValueError:
        return None


def transactions(symbol: str, months: int = 12, force: bool = False, today: date | None = None) -> dict:
    """Insider transactions (Form 4) of the US issuer `symbol` (no ".US") over the last `months` months.

    Rows are kept when the transaction date falls in the window (a Form 4 is due 2 business days after the trade,
    so the listing goes by filing date and the rows by transaction date)."""
    row = _cik(symbol)
    cik = int(row["cik"])
    start, end = window(months, today)
    lst = list_filings(cik, start, end, force)
    filings = lst["filings"]
    use = [f for f in filings if f["primary"].lower().endswith(".xml")]
    notes = []
    docs, bad, foreign, missing, fetched, stopped, err = [], 0, 0, 0, 0, False, None
    ceiling = 2 * MAX_DOCS  # downloads per request, other issuers' filings included
    for f in use:
        if len(docs) >= MAX_DOCS or fetched >= ceiling:
            break
        fetched += 1
        try:
            d = fetch_doc(cik, f)
        except ValueError:
            bad += 1
            continue
        except SourceError as e:
            missing += 1
            err = e
            if e.retry_after is not None:  # circuit open / server asked to wait: stop hammering
                stopped = True
                break
            continue
        if _issuer_cik(d) == cik:
            docs.append(d)
        else:
            foreign += 1
    if not docs and missing:  # nothing usable: the source error stands (502 the UI already handles)
        raise err
    capped = fetched < len(use) and not stopped
    if capped:
        notes.append(f"lista truncada: {fetched} de {len(use)} Form 4 do período lidos (limite de {MAX_DOCS} documentos "
                     f"do emissor, {ceiling} downloads); reduza o período")
    if foreign:
        notes.append(f"{foreign} Form 4 de outros emissores (a empresa como insider/reporting owner) ignorados")
    if bad:
        notes.append(f"{bad} Form 4 ilegíveis ignorados")
    if missing:
        notes.append(f"{missing} Form 4 indisponíveis na SEC"
                     + (f"; fonte indisponível, {len(use) - fetched} não lidos (dados parciais)" if stopped else ""))
    if len(use) < len(filings):
        notes.append(f"{len(filings) - len(use)} Form 4 sem XML (papel/HTML) ignorados")
    if lst["complete_from"]:
        notes.append(f"histórico da SEC lido só a partir de {lst['complete_from']} (limite de {MAX_PAGES} páginas)")
    rows = [r for r in apply_amendments(docs) if not r["date"] or start <= r["date"] <= end]
    rows.sort(key=lambda r: (r["date"] or "", r["filing_date"] or ""), reverse=True)
    meta = lst["meta"]
    return {"company": lst["name"] or row.get("name"), "cik": cik, "disclosure_level": "individual",
            "first_report": None, "latest_report": max((d["period"] for d in docs if d["period"]), default=None),
            "latest_filing": filings[0]["filing_date"] if filings else None, "total": len(use) - foreign,
            "documents": len(docs), "truncated": capped, "partial": bool(missing), "start": start, "end": end,
            "transactions": rows, "notes": notes, "source": SOURCE, "ingested_at": meta.get("fetched_at"),
            "stale": bool(meta.get("stale"))}


# ------------------------------------------------------------------ fixtures (FICTIONAL)

_FIX_OWNERS = [  # cik, name, director, officer, ten%, title
    ("9000001", "EXEMPLO ANA (FICTÍCIA)", False, True, False, "Chief Executive Officer"),
    ("9000002", "MODELO BRUNO (FICTÍCIO)", True, False, False, None),
    ("9000003", "FUNDO DEMONSTRAÇÃO LP (FICTÍCIO)", False, False, True, None),
    ("9000004", "TESTE CARLA (FICTÍCIA)", False, True, False, "Chief Financial Officer"),
]


def _fix_xml(owners: list[int], period: str, txs: list[tuple], doc_type: str = "4", original: str | None = None,
             plan: bool = False) -> str:
    own = "".join(
        f"<reportingOwner><reportingOwnerId><rptOwnerCik>{_FIX_OWNERS[i][0]}</rptOwnerCik><rptOwnerName>{_FIX_OWNERS[i][1]}"
        f"</rptOwnerName></reportingOwnerId><reportingOwnerRelationship><isDirector>{int(_FIX_OWNERS[i][2])}</isDirector>"
        f"<isOfficer>{int(_FIX_OWNERS[i][3])}</isOfficer><isTenPercentOwner>{int(_FIX_OWNERS[i][4])}</isTenPercentOwner>"
        f"<officerTitle>{_FIX_OWNERS[i][5] or ''}</officerTitle></reportingOwnerRelationship></reportingOwner>" for i in owners)
    nd, dv = "", ""
    for d, code, qty, px, ad, after, deriv in txs:
        price = f"<value>{px}</value>" if px is not None else '<footnoteId id="F1"/>'
        body = (f"<securityTitle><value>{'Stock Option (Right to Buy)' if deriv else 'Common Stock'}</value></securityTitle>"
                f"<transactionDate><value>{d}</value></transactionDate><transactionCoding><transactionFormType>4"
                f"</transactionFormType><transactionCode>{code}</transactionCode></transactionCoding><transactionAmounts>"
                f"<transactionShares><value>{qty}</value></transactionShares><transactionPricePerShare>{price}"
                f"</transactionPricePerShare><transactionAcquiredDisposedCode><value>{ad}</value>"
                f"</transactionAcquiredDisposedCode></transactionAmounts><postTransactionAmounts>"
                f"<sharesOwnedFollowingTransaction><value>{after}</value></sharesOwnedFollowingTransaction>"
                f"</postTransactionAmounts><ownershipNature><directOrIndirectOwnership><value>D</value>"
                f"</directOrIndirectOwnership></ownershipNature>")
        if deriv:
            dv += f"<derivativeTransaction>{body}</derivativeTransaction>"
        else:
            nd += f"<nonDerivativeTransaction>{body}</nonDerivativeTransaction>"
    orig = f"<dateOfOriginalSubmission>{original}</dateOfOriginalSubmission>" if original else ""
    return (f"<?xml version=\"1.0\"?><ownershipDocument><schemaVersion>X0508</schemaVersion><documentType>{doc_type}"
            f"</documentType><periodOfReport>{period}</periodOfReport>{orig}<aff10b5One>{int(plan)}</aff10b5One>"
            f"<issuer><issuerCik>0009999999</issuerCik><issuerName>DEMONSTRACAO INC (FICTICIA)</issuerName>"
            f"<issuerTradingSymbol>DEMO</issuerTradingSymbol></issuer>{own}"
            f"<nonDerivativeTable>{nd}</nonDerivativeTable><derivativeTable>{dv}</derivativeTable></ownershipDocument>")


def fixture_transactions(symbol: str, months: int = 12) -> dict:
    """Deterministic synthetic Form 4s for DEMO.US (fictional people and company), parsed by the real parser."""
    if symbol.upper() not in (FIXTURE_SYMBOL, FIXTURE_SYMBOL[:-3]):
        raise LookupError(f"modo fixtures: INS EUA disponível só para {FIXTURE_SYMBOL} / fixtures mode: US INS available only for {FIXTURE_SYMBOL}")
    today = date.today()
    start, end = window(months, today)

    def ago(m: int, day: int) -> str:
        y, mo = today.year, today.month - m
        while mo < 1:
            y, mo = y - 1, mo + 12
        return date(y, mo, min(day, 28)).isoformat()

    def plus(d: str, n: int) -> str:
        return (date.fromisoformat(d) + timedelta(days=n)).isoformat()

    plan = [  # months ago, day, owner idx, transactions (code, qty, price, A/D, after, derivative), plan 10b5-1
        (1, 6, [0], [("S", 12_000, 187.25, "D", 410_000, False)], True),
        (1, 14, [1], [("P", 2_500, 181.10, "A", 18_500, False)], False),
        (2, 3, [3], [("M", 8_000, 95.00, "A", 52_000, False), ("M", 8_000, 95.00, "D", 0, True),
                     ("F", 3_100, 176.40, "D", 48_900, False)], False),
        (3, 18, [2], [("P", 150_000, 170.05, "A", 9_150_000, False)], False),
        (4, 9, [0], [("S", 10_000, None, "D", 422_000, False)], True),           # price only in a footnote
        (6, 21, [1], [("A", 1_200, 0, "A", 16_000, False)], False),
        (8, 2, [0, 3], [("G", 5_000, None, "D", 432_000, False)], False),       # joint filers
        (10, 11, [3], [("S", 4_000, 160.00, "D", 44_000, False)], True),
    ]
    docs = []
    for n, (m, day, owners, txs, p10) in enumerate(plan):
        d = ago(m, day)
        acc = f"0009999999-{d[2:4]}-{n:06d}"
        x = _fix_xml(owners, d, [(d, *t) for t in txs], plan=p10)
        docs.append(parse_form4(x, acc, plus(d, 2), "https://www.sec.gov/ (FICTÍCIO)"))
    # an amendment correcting the CFO's sale (same owner + period): the original's row is replaced
    d = ago(10, 11)
    docs.append(parse_form4(_fix_xml([3], d, [(d, "S", 4_000, 161.50, "D", 44_000, False)], "4/A", plus(d, 2), True),
                            f"0009999999-{d[2:4]}-{len(plan):06d}", plus(d, 9), "https://www.sec.gov/ (FICTÍCIO)"))
    rows = [r for r in apply_amendments(docs) if start <= (r["date"] or "") <= end]
    rows.sort(key=lambda r: (r["date"] or "", r["filing_date"] or ""), reverse=True)
    kept = [d for d in docs if any(start <= (r["date"] or "") <= end for r in d["rows"])]
    return {"company": "Demonstração Inc. (fictícia)", "cik": None, "disclosure_level": "individual", "first_report": None,
            "latest_report": max((d["period"] for d in kept), default=None),
            "latest_filing": max((d["filing_date"] for d in kept), default=None), "total": len(kept),
            "documents": len(kept), "truncated": False, "partial": False, "start": start, "end": end, "transactions": rows,
            "notes": [], "source": fixtures.SOURCE, "ingested_at": None, "stale": False}

