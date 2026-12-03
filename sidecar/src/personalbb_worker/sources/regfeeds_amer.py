"""REGS feeds of the Americas: United States, Canada and Mexico (registry entries + their parsers).

United States (public domain, 17 U.S.C. §105: text="show" except FINRA)
- Federal Register API (www.federalregister.gov/api/v1/documents.json, JSON, no key) is the backbone: one feed per
  agency (`fedreg_<agency>`, types RULE + PROPOSED RULE) for SEC, CFTC, FED, OCC, FDIC, CFPB, FinCEN, IRS, OFAC, NCUA,
  FHFA, FSOC (+ its notices) and Treasury's own offices (`fedreg_ust`: Departmental Offices, CFIUS, Fiscal Service;
  documents of a bureau that has its own feed or of an unrelated one, such as TTB, are dropped there), plus
  `fedreg_comments` (every finance-agency document whose comment period is still open: conditions[comment_date][gte]=
  {today}) and `fedreg_sro` (SEC notices of SRO rule filings: term "Self-Regulatory Organizations", type NOTICE; the
  only machine route to FINRA / MSRB / PCAOB / exchange rule filings, whose own sites block scripts; fee-schedule
  filings are dropped). Parser `us_fedreg`: type from the FR type and its `action` (Rule → final, Proposed Rule →
  proposal, ANPRM → proposal, concept release / request for comment / RFI → consultation, interpretation / policy
  statement → guidance, order → decision, withdrawal / publication / hearing notices → notice), `comments_close_on` →
  comment_close, `effective_on` → effective_on only for rules (on proposed rules it is a meaningless copy of the
  publication date), ref = the SEC File No., else the first docket id, else the RIN, else the first release number,
  `significant`, the abstract (lead + official abstract), doc_url = the govinfo HTML text
  (https://www.govinfo.gov/content/pkg/FR-<date>/html/<doc>.htm;
  the federalregister.gov page and full-text URLs answer scripts with a CAPTCHA, the item link still opens it in a
  browser), extra = agencies, docket ids, RIN, action, citation, CFR parts, topics, the govinfo PDF and the
  regulations.gov comment link. A joint rule carries one regulator per row, deterministic: the first finance agency in
  the document's own agency order (Treasury only when no bureau is named), so the copies that the per-agency feeds
  fetch are identical (one key: the federalregister.gov link, also the key of BI's `fedreg` mirror for significant
  final rules). Paperwork-Reduction-Act collections, Sunshine Act and Privacy Act notices are dropped. BI's `fedreg`
  (significant final rules of all agencies) is mirrored, not polled: no URL here repeats it.
- SEC rulemaking activity (www.sec.gov/rules-regulations/rulemaking-activity, HTML table; there is no SEC rulemaking
  RSS any more: /rss/rules/proposed.xml is frozen in 2023, the others are 404). Parser `us_sec_rulemaking` reads the
  Drupal table rows (issue date, File No., title, division, release type and numbers); it leads the FR by 4–14 days.
  A rulemaking page holds every release of one File No. (proposal, then adoption), so each row links the page with a
  `?release=<no>` query (the site ignores it) to keep one item per release; the page answers 403 to clients without a
  declared contact, which research_feeds.download sends for sec.gov (config.SEC_USER_AGENT) when it is set.
- Federal Reserve SR / CA letters (feeds/bankinginfo-rss.xml): the title is only the letter number, the subject is the
  description, the items are not sorted (`us_fed_sr`: "SR 26-10: <subject>", ref "SR 26-10", type guidance).
  Fed enforcement actions (feeds/press_enforcement.xml, rss; also inside BI's mirrored press_all, same links).
- OCC bulletins (rss/occ_bulletins.xml, Windows-1252): `us_occ` adds ref "OCC Bulletin 2026-62" from the link,
  the <category> topics and a comment deadline when the lead states one.
- GovDelivery topic feeds (public.govdelivery.com/topics/<CODE>/feed.rss) stand in for sites without RSS; each item's
  description is the whole e-mail (300–900 KB per 25 items: conditional GET and the size cap matter). `us_govdelivery`
  takes a lead from the e-mail body ("Summary:" of a FIL; the text after the title otherwise), never its boilerplate,
  and links the agency's own page when the e-mail names it, else the public bulletin page (content.govdelivery.com):
  FDIC Financial Institution Letters (USFDIC_19, linked to the fdic.gov FIL page; board and press items cross-posted
  there keep the bulletin link; BI mirrors the FDIC press topic USFDIC_26), Treasury press releases (USTREAS_49: the
  e-mail never carries the release's own home.treasury.gov address, only links to earlier releases, so the bulletin
  is the link), OFAC recent actions (USTREAS_61: the OFAC "recent actions" page is one per day, so the row links the
  bulletin and keeps the OFAC page as doc_url; "URL Correction" repeats are dropped; SDN updates and settlements →
  enforcement, general licences and FAQs → guidance).
- FINRA notices (www.finra.org/rules-guidance/notices/rss: "Nov 30, 2026" dates, generic titles such as "Regulatory
  Notice 26-25" whose subject is the description: `us_finra` titles them "Regulatory Notice 26-25: <first sentence>",
  ref = the notice number, election notices dropped) and FINRA news (rss; the <title> wraps an <a>, the dates have
  two-digit years). FINRA content is copyrighted and its terms refuse bulk copying: title, link and lead only.
- FinCEN news (www.fincen.gov/news/index.xml, a Hugo section feed with the whole history, 1.2 MB: capped by age).
  CFTC enforcement and speeches (cftc.gov/RSS/RSSENF, RSSST; the CFTC says its feeds are "temporarily disabled since
  October 2026" yet these still update — expect breakage; general CFTC press is BI's mirrored `cftc`).

Canada (Government of Canada terms: non-commercial reproduction with attribution → licence CANADA, text "brief")
- Canada Gazette Part I (weekly + extra editions: proposed regulations, notices) and Part II (enacted regulations
  SOR/SI): the RSS is issue-level only (one item per issue, a boilerplate description), and no stable page lists the
  instruments of the newest issue, so `us_cgaz` lists issues as notices (ref "C. Gaz. II, vol. 160, no. 24"); quarterly
  and consolidated indexes are dropped, and only the issues of the last 45 days are kept (10 at most: an issue row
  carries no content of its own). The issue index page (the item link) lists every instrument; an allow regex over
  finance acts cannot work at issue level.
- OSFI (www.osfi-bsif.gc.ca/en/rss.xml, the site's only feed: Drupal debug comments before <?xml, a description that
  holds staff e-mail addresses — never stored — and the section link): `us_osfi` keeps the title, the section link
  (guidance / consultation pages typed as such) and the publication date; the Chief Actuary's public-pension reports
  and "save the date" notes are dropped. Ten mixed items only: polled often.
- Finance Canada news (api.io.canada.ca news API, Atom, dept=departmentfinance): `us_gcnews` drops media advisories,
  types speeches; an allow regex over title + lead keeps the financial-policy items (tax, budget, banking, payments,
  tariffs, consultations…) and drops the regional and industrial programme announcements; the canada.ca pages reset
  scripted connections, so text="none" (the Atom summary is the lead).

Mexico (Diario Oficial de la Federación through the SIDOF JSON API, sidof.segob.gob.mx; licence COPY, text "none")
- SIDOF title search sorted by date (/dof/sidof/buscarNotas/titulo/<words>/1/<n>/fecha/desc), filtered by issuer
  (codOrgaDos): `dof_shcp_disp` ("disposiciones de carácter general": CNBV, CNSF and CONSAR rules are published under
  SHCP), `dof_shcp_res` ("resolución": Resolución Miscelánea Fiscal, foreign-trade rules, amendments; taxpayer-list
  "Oficios" dropped), `dof_banxico` ("circular": Banco de México circulars). `us_dof` links the DOF note page
  (dof.gob.mx/nota_detalle.php; www.dof.gob.mx has a TLS name mismatch) and reads the dd-mm-yyyy dates. The per-day
  endpoint /notas/DD-MM-YYYY needs a dd-mm-yyyy placeholder the registry does not offer, and the DOF RSS
  (dof.gob.mx/sumario.xml) is broken (one item).

Skipped (checked 2026-12-03): CFPB, IRS and MSRB sites (403 to scripts: their rules come through the FR API), PCAOB,
FASB, CSA and CIRO (Cloudflare challenge), NAIC (browser UA only, no RSS), OSC (no RSS, 403), the SEC legacy rule
feeds (frozen or 404), the SEC administrative-proceedings RSS (not well-formed XML; litigation releases are BI's
mirrored `sec_lit`), FinCEN's "Federal Register notices" section feed (the same documents as `fedreg_fincen`, without
dates, dockets or abstracts, under fincen.gov links that would not fold with the FR rows), the FR public-inspection
JSON (all agencies, a one-day head start only), Banxico (statistics RSS only; circulars come through the DOF), the
CNBV press archive (a jQuery fragment, fragile) and federalregister.gov HTML pages (CAPTCHA).
"""

import html
import re
import urllib.parse
from datetime import datetime

from .. import newsfeed
from ..net import SourceError
from . import regulatory_feeds as R
from . import research_feeds as rf

# ------------------------------------------------------------------ Federal Register API

FR_API = "https://www.federalregister.gov/api/v1/documents.json"
GOVINFO = "https://www.govinfo.gov/content/pkg"   # FR-<date>/html/<document number>.htm: the text, no CAPTCHA
FR_FIELDS = ("title", "type", "action", "abstract", "dates", "publication_date", "comments_close_on", "effective_on",
             "docket_ids", "regulation_id_numbers", "significant", "agencies", "topics", "cfr_references",
             "document_number", "html_url", "pdf_url", "citation", "comment_url")

# FR agency slug -> (REGS regulator code, full name). Treasury's own slug is also the parent of OCC, IRS, FinCEN, OFAC.
FR_AGENCIES = {
    "securities-and-exchange-commission": ("SEC", "Securities and Exchange Commission"),
    "commodity-futures-trading-commission": ("CFTC", "Commodity Futures Trading Commission"),
    "federal-reserve-system": ("FED", "Federal Reserve Board"),
    "comptroller-of-the-currency": ("OCC", "Office of the Comptroller of the Currency"),
    "federal-deposit-insurance-corporation": ("FDIC", "Federal Deposit Insurance Corporation"),
    "consumer-financial-protection-bureau": ("CFPB", "Consumer Financial Protection Bureau"),
    "financial-crimes-enforcement-network": ("FINCEN", "Financial Crimes Enforcement Network"),
    "internal-revenue-service": ("IRS", "Internal Revenue Service"),
    "foreign-assets-control-office": ("OFAC", "Office of Foreign Assets Control"),
    "national-credit-union-administration": ("NCUA", "National Credit Union Administration"),
    "federal-housing-finance-agency": ("FHFA", "Federal Housing Finance Agency"),
    "financial-stability-oversight-council": ("FSOC", "Financial Stability Oversight Council"),
    "investment-security-office": ("UST", "Department of the Treasury"),
    "fiscal-service": ("UST", "Department of the Treasury"),
    "financial-research-office": ("UST", "Department of the Treasury"),
    "treasury-department": ("UST", "Department of the Treasury"),
}
# Documents a feed keeps only when every agency of the document is in this set (fedreg_ust: Treasury's own offices).
FR_ONLY = {"fedreg_ust": {"treasury-department", "investment-security-office", "fiscal-service", "financial-research-office"}}
_FR_SKIP = re.compile(r"information collection|proposed collection|paperwork reduction|submission for OMB|\bOMB review"
                      r"|sunshine act|privacy act of 1974|system of records|computer matching", re.I)
_SRO = re.compile(r"^Self-Regulatory Organizations;\s*([^;]+);\s*(.*)$", re.S)


def fr_url(agencies: list[str], types: list[str], *conditions: tuple[str, str], per_page: int = 40) -> str:
    """A documents.json query: newest first, the REGS fields, the given agencies / types / extra conditions."""
    q = [("per_page", str(per_page)), ("order", "newest")]
    q += [("conditions[agencies][]", a) for a in agencies]
    q += [("conditions[type][]", t) for t in types]
    q += list(conditions)
    q += [("fields[]", f) for f in FR_FIELDS]
    return FR_API + "?" + urllib.parse.urlencode(q, safe="{}")


_CONSULT = re.compile(r"request for (public )?(comment|information)|proposed .*guidance")


def _fr_type(doc_type: str, action: str, title: str) -> str:
    """REGS document type of a Federal Register document from its FR type and the first clause of its action."""
    a = (action or "").lower().strip() if len(action or "") < 200 else ""
    c = re.split(r"[;.]", a)[0].strip()
    # withdrawals, "Publication of list of rules scheduled for review", "Notification of ..." are notices of any FR type
    if "withdraw" in a or re.match(r"(publication|notification|list)\b", c):
        return "notice"
    if doc_type == "Proposed Rule":
        if re.search(r"proposed rul|rulemaking", c):
            return "proposal"
        if _CONSULT.search(c) or re.match(r"concept release", c) or re.match(r"request for information", title, re.I):
            return "consultation"
        if "hearing" in c:
            return "notice"
        return "proposal"
    if doc_type == "Rule":
        if re.search(r"\brules?\b", c) and "interpretive rule" not in c:  # "Final rules and official interpretations."
            return "final"
        if re.search(r"interpret|policy statement|guidance", c):
            return "guidance"
        if re.match(r"orders?\b", c):
            return "decision"
        return "final"
    if _CONSULT.search(c) or re.match(r"request for information", title, re.I):
        return "consultation"
    if re.match(r"orders?\b", c) or re.match(r"Order (Approving|Disapproving|Granting)\b", title):
        return "decision"
    return "notice"


def _fr_ref(dockets: list[str], rins: list[str]) -> str | None:
    """File No. (SEC) > docket > another id > RIN > first release number. The FR splits "Release Nos. 33-11431,
    34-105923" into two docket ids, so bare ids next to a release number are release numbers too."""
    for d in dockets:
        if re.match(r"File N(o|umber)", d, re.I):
            return re.sub(r"^File N(os?|umbers?)\.?\s*", "File No. ", d.strip(), flags=re.I)
    for d in dockets:
        if re.search(r"docket", d, re.I):
            return d.strip()
    releases = [d for d in dockets if re.match(r"Release Nos?\.?\s*\S", d, re.I)]
    for d in dockets:
        if not releases and re.search(r"\d", d):
            return d.strip()
    if rins:
        return f"RIN {rins[0]}"
    return re.sub(r"^Release Nos?\.?\s*", "Release No. ", releases[0].strip(), flags=re.I) if releases else None


def parse_fedreg(feed: dict, text: str, now: datetime | None = None) -> list[dict]:
    """Federal Register documents.json (FR_FIELDS): per-row regulator, type, deadlines, references."""
    data = R.json_of(text, feed)
    if not isinstance(data, dict):
        raise SourceError(R.SOURCE, f"{feed['id']}: resposta inesperada / unexpected response")
    only = FR_ONLY.get(feed["id"])
    rows = []
    for d in data.get("results") or []:
        if not isinstance(d, dict):
            continue
        title = re.sub(r"\s+", " ", str(d.get("title") or "")).strip()
        action = str(d.get("action") or "")
        if len(action) > 200:  # SRO notices: the FR parser puts a sentence of the body there
            action = ""
        if _FR_SKIP.search(title) or (d.get("type") == "Notice" and _FR_SKIP.search(action)):
            continue
        ags = [a for a in d.get("agencies") or [] if isinstance(a, dict)]
        slugs = [a.get("slug") or "" for a in ags]
        if only is not None and not set(slugs) <= only:
            continue
        codes = []
        for s in slugs:
            code = FR_AGENCIES.get(s, (None,))[0]
            if code and code not in codes:
                codes.append(code)
        if len(codes) > 1 and "UST" in codes:
            codes.remove("UST")
        names = [a.get("name") or a.get("raw_name") or "" for a in ags]
        dockets = [str(x) for x in d.get("docket_ids") or [] if x]
        rins = [str(x) for x in d.get("regulation_id_numbers") or [] if x]
        doc_type = str(d.get("type") or "")
        pub = str(d.get("publication_date") or "")
        num = str(d.get("document_number") or "")
        sro = _SRO.match(title)
        extra = {"via": "Federal Register", "agencies": codes, "agency_names": [n for n in names if n][:6],
                 "docket_ids": dockets[:8], "rin": rins[:4], "action": action.strip() or None,
                 "citation": d.get("citation"), "document_number": num or None,
                 "cfr": [f"{c.get('title')} CFR {c.get('part')}" for c in d.get("cfr_references") or []
                         if isinstance(c, dict) and c.get("title") and c.get("part")][:8],
                 "topics": [str(t) for t in d.get("topics") or []][:10],
                 "pdf": d.get("pdf_url"), "comment_url": d.get("comment_url"),
                 "dates": R.clip(d.get("dates"), 300)}
        regulator = codes[0] if codes else None
        if sro:
            extra["sro"] = sro[1].strip()
            approved = re.match(r"(Order|Notice of Filing [^;]*and Order) (Approving|Disapproving|Granting)", sro[2])
            kind = "decision" if approved else "notice"
            if any(re.search(r"\bSR-FINRA-", x) for x in dockets):
                regulator = "FINRA"
        else:
            kind = _fr_type(doc_type, action, title)
        abstract = newsfeed_text(d.get("abstract"))
        lead = abstract or " ".join(x for x in (action.strip(), str(d.get("dates") or "").strip()) if x)
        r = R.row(feed, title, str(d.get("html_url") or ""), lead, pub, now=now, cats=[n for n in names if n],
                  type=kind, ref=_fr_ref(dockets, rins), comment_close=d.get("comments_close_on"),
                  effective_on=d.get("effective_on") if doc_type == "Rule" else None,
                  doc_url=f"{GOVINFO}/FR-{pub}/html/{num}.htm" if re.match(r"\d{4}-\d{2}-\d{2}$", pub) and num else None,
                  significant=d.get("significant") is True, abstract=abstract, extra=extra)
        if r:
            if regulator:
                r["regulator"] = regulator
            r["jurisdiction"] = "US"
            rows.append(r)
    return rows


# ------------------------------------------------------------------ shared text helpers (pure)

def newsfeed_text(raw) -> str:
    """Plain text of an HTML/XML fragment: CDATA, comments, scripts and styles removed, entities decoded."""
    if not raw:
        return ""
    s = re.sub(r"<!\[CDATA\[([\s\S]*?)\]\]>", r"\1", str(raw))
    s = re.sub(r"<!--[\s\S]*?-->", " ", s)
    s = re.sub(r"<(script|style|head)\b[\s\S]*?</\1>", " ", s, flags=re.I)
    s = re.sub(r"<br\s*/?>|</p>|</div>|</li>|</h\d>|</td>", " ", s, flags=re.I)
    return newsfeed.plain_text(s)


_MONTH_DATE = (r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sept?(?:ember)?|"
               r"Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.? \d{1,2},? \d{4}")
_DEADLINE = re.compile(rf"\bcomment(?:s|ary)?\b[^.]{{0,120}}?\b(?:by|on or before|no later than|until|through|due|"
                       rf"expires?|deadline|ends?|closes?)\b:?\s+(?:on\s+)?({_MONTH_DATE})", re.I)


def deadline(text: str, published: str | None = None) -> str | None:
    """A comment deadline stated in prose ("Comments must be received by January 25, 2027") as YYYY-MM-DD; only a
    date after the publication date counts."""
    for m in _DEADLINE.finditer(text or ""):
        d = R.day(m[1])
        if d and (not published or d > published[:10]):
            return d
    return None


def _items(xml: str, tag: str = "item") -> list[str]:
    return [it.split(f"</{tag}>")[0] for it in re.split(rf"<{tag}[\s>]", xml)[1:]]


def _xml_head(text: str, feed: dict) -> str:
    """The feed from its first XML token on (OSFI prints Drupal debug comments before <?xml)."""
    i = text.find("<?xml")
    text = text[i:] if i > 0 else text
    head = text[:3000].lower()
    if "<html" in head and not re.search(r"<(rss|feed|rdf:rdf|channel)\b", head):
        raise SourceError(R.SOURCE, f"{feed['id']}: a resposta é HTML, não um feed / the response is HTML, not a feed")
    return text


def _date_of(it: str) -> str:
    return rf.text_of(it, "pubDate", "dc:date", "date", "published", "updated")


# ------------------------------------------------------------------ SEC rulemaking activity (HTML table)

_SEC_KIND = {"proposed rule": "proposal", "final rule": "final", "interim final temporary rule": "final",
             "interpretive release": "guidance", "concept release": "consultation", "policy statement": "guidance",
             "other release": "notice"}


def parse_sec_rulemaking(feed: dict, text: str, now: datetime | None = None) -> list[dict]:
    """sec.gov/rules-regulations/rulemaking-activity: one table row per release (date, File No., title, division,
    release type and numbers); the row links its rulemaking page with ?release=<first release no>."""
    m = re.search(r"<tbody[\s>]([\s\S]*?)</tbody>", text)
    if not m or "rulemaking" not in text[:200_000].lower():
        raise SourceError(R.SOURCE, f"{feed['id']}: tabela de normas não encontrada / rulemaking table not found")
    rows = []
    for tr in re.split(r"<tr[\s>]", m[1])[1:]:
        tds = re.findall(r"<td\b[^>]*>([\s\S]*?)</td>", tr)
        a = re.search(r'<a\b[^>]*href="([^"]+)"', tr)
        dt = re.search(r'<time\b[^>]*datetime="([^"]+)"', tr)
        if len(tds) < 4 or not a:
            continue
        file_no = newsfeed_text(tds[1])
        division = newsfeed_text((re.search(r'<div class="division">([\s\S]*?)</div>', tds[2]) or [None, ""])[1])
        title = newsfeed_text(re.sub(r'<div class="division">[\s\S]*?</div>', "", tds[2]))
        status = newsfeed_text((re.search(r'info-button__top">([\s\S]*?)</span>', tds[3]) or [None, ""])[1])
        rel = re.search(r'release-number">([\s\S]*?)</span>\s*</div>', tds[3])
        releases = [x.strip() for x in newsfeed_text(rel[1] if rel else "").split(",") if x.strip()]
        page = html.unescape(a[1]).split("#")[0]
        url = page + ("?" + urllib.parse.urlencode({"release": releases[0]}) if releases else "")
        ref = f"File No. {file_no}" if file_no else (f"Release No. {releases[0]}" if releases else None)
        lead = " · ".join(x for x in (status, ", ".join(releases), division) if x)
        r = R.row(feed, title, url, lead, dt[1] if dt else "", now=now, type=_SEC_KIND.get(status.lower()), ref=ref,
                  extra={"status": status, "releases": releases, "division": division, "file_no": file_no})
        if r:
            rows.append(r)
    return rows


# ------------------------------------------------------------------ RSS feeds with quirks

def parse_fed_sr(feed: dict, text: str, now: datetime | None = None) -> list[dict]:
    """Fed SR / CA letters: the title is the letter number, the subject is the description."""
    rows = []
    for it in _items(_xml_head(text, feed)):
        letter, subject = rf.text_of(it, "title"), rf.text_of(it, "description")
        cat = rf.text_of(it, "category")
        r = R.row(feed, f"{letter}: {subject}" if subject else letter, rf.text_of(it, "link", "guid"), "", _date_of(it), now=now,
                  cats=[cat] if cat else None, ref=letter or None, extra={"letter": letter, "series": cat})
        if r:
            rows.append(r)
    return rows


def parse_occ(feed: dict, text: str, now: datetime | None = None) -> list[dict]:
    """OCC bulletins: ref from the link (bulletin-2026-62), topics from <category>, a deadline from the lead."""
    rows = []
    for it in _items(_xml_head(text, feed)):
        link, lead, date = rf.text_of(it, "link"), rf.text_of(it, "description"), _date_of(it)
        topics = [t.strip() for t in re.split(r",", rf.text_of(it, "category")) if t.strip()]
        m = re.search(r"bulletin-(\d{4})-(\d+)", link)
        pub = rf.iso(rf.parse_date(date))
        r = R.row(feed, rf.text_of(it, "title"), link, lead, date, now=now, cats=topics,
                  ref=f"OCC Bulletin {m[1]}-{m[2]}" if m else None, comment_close=deadline(lead, pub), extra={"topics": topics})
        if r:
            rows.append(r)
    return rows


_FINRA_GENERIC = re.compile(r"^(Regulatory|Information|Special|Election) Notice\b", re.I)


def parse_finra(feed: dict, text: str, now: datetime | None = None) -> list[dict]:
    """FINRA notices: "Regulatory Notice 26-25" titles get the first sentence of the summary; ref = the notice."""
    rows = []
    for it in _items(_xml_head(text, feed)):
        title, date = rf.text_of(it, "title"), _date_of(it)
        lead = re.sub(r"^(Executive )?Summary\s+", "", newsfeed_text(rf._tag(it, "description")))
        ref = title if re.match(r"Regulatory Notice \d", title) else None
        if _FINRA_GENERIC.match(title) and lead:
            first = re.split(r"(?<=[a-z0-9)])\.\s", lead, maxsplit=1)[0]
            title = f"{title}: {R.clip(first, 160)}"
        consult = re.search(r"\b(requests? comments?|request for comment|seeks? comment)", lead, re.I)
        kind = ("consultation" if consult else "guidance") if ref else ("notice" if title.startswith("Information Notice") else None)
        pub = rf.iso(rf.parse_date(date))
        r = R.row(feed, title, rf.text_of(it, "link", "guid"), lead, date, now=now, type=kind, ref=ref,
                  comment_close=deadline(lead, pub))
        if r:
            rows.append(r)
    return rows


# GovDelivery: the agency's own page inside the e-mail (feed id -> link pattern); None = link the bulletin itself.
GD_LINK = {"fdic_fils": r"https?://www\.fdic\.gov/news/financial-institution-letters/\d{4}/[\w%./-]+"}
GD_DOC = {"ofac_actions": r"https?://ofac\.treasury\.gov/recent-actions/[\w-]+"}
_GD_PREFIX = re.compile(r"^(Financial Institution Letter|Press Release|FIL)\s*:\s*", re.I)
_GD_START = re.compile(r"Summary:\s*|updates for the U\.S\. Department of the Treasury\.\s*", re.I)
_GD_END = re.compile(r"\s*(Statement of Applicability:|Distribution:|Read the FILs?\b|Please visit this (page|link)|To update your "
                     r"preferences|The FDIC does not send|Having trouble viewing|###|CONNECT WITH US).*$", re.I | re.S)


def _ofac_type(title: str) -> str | None:
    if re.search(r"settlement agreement|civil (monetary )?penalt|enforcement", title, re.I):
        return "enforcement"
    if re.search(r"\b(SDN|SSI|NS-MBS)\b.*list update|designation", title, re.I):
        return "enforcement"
    if re.search(r"general licen[cs]e|frequently asked|guidance|advisory|alert", title, re.I):
        return "guidance"
    return None


def parse_govdelivery(feed: dict, text: str, now: datetime | None = None) -> list[dict]:
    """GovDelivery topic RSS: the e-mail body is the description; the agency's link and a lead come out of it."""
    link_rx, doc_rx = GD_LINK.get(feed["id"]), GD_DOC.get(feed["id"])
    rows = []
    for it in _items(text):
        title = _GD_PREFIX.sub("", rf.text_of(it, "title")).strip()
        raw = rf._tag(it, "description") or ""
        raw = re.sub(r"<!\[CDATA\[([\s\S]*?)\]\]>", r"\1", raw)
        if "&lt;" in raw[:2000]:
            raw = html.unescape(raw)
        hrefs = [html.unescape(h) for h in re.findall(r'href="([^"]+)"', raw)]
        own = next((h for h in hrefs if link_rx and re.match(link_rx, h)), None)
        doc = next((h for h in hrefs if doc_rx and re.match(doc_rx, h)), None)
        body = newsfeed_text(raw)
        m = _GD_START.search(body)
        if m:
            body = body[m.end():]
        else:
            i = body.find(title[:60]) if title else -1
            body = body[i + len(title):] if i >= 0 and title else body
        body = _GD_END.sub("", body).strip(" -—–")
        date = _date_of(it)
        ref = re.search(r"\bFIL-\d{1,3}-\d{4}\b", body)
        kind = _ofac_type(title) if feed["id"] == "ofac_actions" else None
        r = R.row(feed, title, own or rf.text_of(it, "link"), body, date, now=now, type=kind, ref=ref[0] if ref else None,
                  comment_close=deadline(body, rf.iso(rf.parse_date(date))), doc_url=doc,
                  extra={"bulletin": rf.text_of(it, "link")} if own or doc else None)
        if r:
            rows.append(r)
    return rows


# ------------------------------------------------------------------ Canada

def parse_osfi(feed: dict, text: str, now: datetime | None = None) -> list[dict]:
    """OSFI site feed: title, the section link of the description, the publication date (never the e-mails)."""
    rows = []
    for it in _items(_xml_head(text, feed)):
        desc = html.unescape(rf._tag(it, "description") or "")
        sec = re.search(r'field--name-field-link[\s\S]*?<a href="([^"]+)"', desc)
        when = re.search(r'field--name-field-date[\s\S]*?<time datetime="([^"]+)"', desc)
        link = sec[1] if sec else rf.text_of(it, "link")
        link = urllib.parse.urljoin("https://www.osfi-bsif.gc.ca/", link)
        title = rf.text_of(it, "title")
        kind = ("consultation" if re.search(r"consultation", f"{link} {title}", re.I) else
                "guidance" if "/guidance" in link or re.match(r"(revised |draft |final )?guideline\b", title, re.I) else None)
        r = R.row(feed, title, link, "", when[1] if when else _date_of(it), now=now, type=kind)
        if r:
            rows.append(r)
    return rows


def parse_gcnews(feed: dict, text: str, now: datetime | None = None) -> list[dict]:
    """canada.ca news API (Atom): media advisories dropped, speeches typed, the summary is the lead."""
    rows = []
    for e in _items(_xml_head(text, feed), "entry"):
        cat = (re.search(r'<category\b[^>]*term="([^"]+)"', e) or [None, ""])[1].lower()
        if cat == "media advisories":
            continue
        link = next((html.unescape(h) for h in re.findall(r'<link\b[^>]*href="([^"]+)"', e) if "localhost" not in h), "")
        r = R.row(feed, rf.text_of(e, "title"), link or rf.text_of(e, "id"), rf.text_of(e, "summary", "content"),
                  rf.text_of(e, "published", "updated"), now=now, cats=[cat] if cat else None,
                  type="speech" if cat == "speeches" else None)
        if r:
            rows.append(r)
    return rows


def parse_cgaz(feed: dict, text: str, now: datetime | None = None) -> list[dict]:
    """Canada Gazette issue RSS: one notice per issue (indexes dropped), ref "C. Gaz. I, vol. 160, no. 48"."""
    rows = []
    for it in _items(_xml_head(text, feed)):
        title = rf.text_of(it, "title").replace(" - Part", ", Part")
        if re.search(r"\bindex\b", title, re.I):
            continue
        m = re.search(r"Part (I{1,3}),.*volume (\d+),\s*(extra )?number (\d+)", title, re.I)
        ref = f"C. Gaz. {m[1]}, vol. {m[2]}, {'extra ' if m[3] else ''}no. {m[4]}" if m else None
        r = R.row(feed, title, rf.text_of(it, "link", "guid"), "", _date_of(it), now=now, type="notice", ref=ref)
        if r:
            rows.append(r)
    return rows


# ------------------------------------------------------------------ Mexico (DOF through SIDOF)

DOF_ISSUERS = {  # SIDOF codOrgaDos -> (REGS regulator code, name)
    "SECRETARIA DE HACIENDA Y CREDITO PUBLICO": ("SHCP", "Secretaría de Hacienda y Crédito Público"),
    "BANCO DE MEXICO": ("BANXICO", "Banco de México"),
}
DOF_ONLY = {"dof_shcp_disp": {"SHCP", "BANXICO"}, "dof_shcp_res": {"SHCP"}, "dof_banxico": {"BANXICO"}}


def parse_dof(feed: dict, text: str, now: datetime | None = None) -> list[dict]:
    """SIDOF buscarNotas JSON: notes of the wanted issuers, linked to the DOF note page, dates dd-mm-yyyy."""
    data = R.json_of(text, feed)
    notes = (data.get("Notas") if isinstance(data, dict) else None) or []
    only = DOF_ONLY.get(feed["id"])
    rows = []
    for n in notes:
        if not isinstance(n, dict) or not n.get("titulo") or not n.get("codNota"):
            continue
        issuer = str(n.get("codOrgaDos") or "").strip()
        code, name = DOF_ISSUERS.get(issuer, (None, ""))
        if only is not None and code not in only:
            continue
        m = re.match(r"(\d{2})-(\d{2})-(\d{4})$", str(n.get("fecha") or ""))
        if not m:
            continue
        title = re.sub(r"\s+", " ", str(n["titulo"])).strip()
        ref = re.match(r"(Circular(?: Modificatoria)? (?:No\. )?[\w/.-]+\d)", title)
        kind = "proposal" if re.match(r"Proyecto\b", title) else "notice" if re.match(r"Aviso\b", title) else "final"
        url = f"https://dof.gob.mx/nota_detalle.php?codigo={int(n['codNota'])}&fecha={m[1]}/{m[2]}/{m[3]}"
        r = R.row(feed, title, url, f"DOF · {name}" if name else "", f"{m[3]}-{m[2]}-{m[1]}", now=now, type=kind,
                  ref=ref[1] if ref else None, extra={"issuer": issuer, "cod_nota": n.get("codNota")})
        if r:
            if code:
                r["regulator"] = code
            r["jurisdiction"] = "MX"
            rows.append(r)
    return rows


PARSERS = {
    "us_fedreg": parse_fedreg, "us_sec_rulemaking": parse_sec_rulemaking, "us_fed_sr": parse_fed_sr, "us_occ": parse_occ,
    "us_finra": parse_finra, "us_govdelivery": parse_govdelivery, "us_osfi": parse_osfi, "us_gcnews": parse_gcnews,
    "us_cgaz": parse_cgaz, "us_dof": parse_dof,
}


# ------------------------------------------------------------------ registry

_RP = ("RULE", "PRORULE")


def _fr_feed(fid: str, slug: str, poll: int, *, types=_RP, per_page: int = 40, core: bool = False, name: str = "Rules and proposed rules (Federal Register)") -> dict:
    code, full = FR_AGENCIES[slug]
    return R.feed(fid, code, full, name, fr_url([slug], list(types), per_page=per_page), jurisdiction="US",
                  parser="us_fedreg", poll=poll, licence=R.PD, text="show", core=core, cap=max(60, per_page))


_FINANCE_SLUGS = [s for s in FR_AGENCIES if s not in ("investment-security-office", "fiscal-service", "financial-research-office")]
_SIDOF = "https://sidof.segob.gob.mx/dof/sidof/buscarNotas/titulo/"
# Finance Canada also announces regional and industrial programmes: keep the financial-policy items (title + lead).
_FIN_CA_ALLOW = (r"financial (sector|institution|system|market|services|crime|consumer|stability|data)|economic and financial"
                 r"|financial(,| and) trade|\bbank(s|ing)?\b|\btax|budget|legislat|regulat|consult|capital market|insur"
                 r"|pension|securities|payment|crypto|stablecoin|\bdebt\b|\bbonds?\b|monetary|tariff|surtax|safeguard|sanction|money laundering|competition|mortgage|deposit"
                 r"|credit union|fiscal|economic statement")

FEEDS: list[dict] = [
    # ---- United States: Federal Register API (one feed per agency, then cross-agency views)
    _fr_feed("fedreg_sec", "securities-and-exchange-commission", 120, core=True),
    _fr_feed("fedreg_cftc", "commodity-futures-trading-commission", 120),
    _fr_feed("fedreg_fed", "federal-reserve-system", 120),
    _fr_feed("fedreg_occ", "comptroller-of-the-currency", 180),
    _fr_feed("fedreg_fdic", "federal-deposit-insurance-corporation", 180),
    _fr_feed("fedreg_cfpb", "consumer-financial-protection-bureau", 180),
    _fr_feed("fedreg_fincen", "financial-crimes-enforcement-network", 180),
    _fr_feed("fedreg_ust", "treasury-department", 360, per_page=200, name="Rules and proposed rules of Treasury's own offices (Federal Register)"),
    _fr_feed("fedreg_irs", "internal-revenue-service", 360),
    _fr_feed("fedreg_ofac", "foreign-assets-control-office", 360),
    _fr_feed("fedreg_ncua", "national-credit-union-administration", 720),
    _fr_feed("fedreg_fhfa", "federal-housing-finance-agency", 720),
    _fr_feed("fedreg_fsoc", "financial-stability-oversight-council", 720, types=("RULE", "PRORULE", "NOTICE"),
             name="Rules, proposals and notices (Federal Register)"),
    R.feed("fedreg_comments", "FR", "Federal Register", "Open comment periods of the finance agencies",
           fr_url(_FINANCE_SLUGS, ["RULE", "PRORULE", "NOTICE"], ("conditions[comment_date][gte]", "{today}"), per_page=100),
           jurisdiction="US", parser="us_fedreg", poll=180, licence=R.PD, text="show", core=True, cap=100),
    R.feed("fedreg_sro", "SEC", "Securities and Exchange Commission", "SRO rule filings (Federal Register notices)",
           fr_url(["securities-and-exchange-commission"], ["NOTICE"], ("conditions[term]", '"Self-Regulatory Organizations"')),
           jurisdiction="US", parser="us_fedreg", poll=120, licence=R.PD, text="show", type="notice",
           deny=r"\b(fees?|fee schedule|pricing schedule|price list|rebates?)\b"),
    # ---- United States: agencies' own lists and feeds
    R.feed("sec_rulemaking", "SEC", "Securities and Exchange Commission", "Rulemaking activity (proposed, final, interpretive, concept releases)",
           "https://www.sec.gov/rules-regulations/rulemaking-activity", jurisdiction="US", parser="us_sec_rulemaking", poll=120,
           licence=R.PD, text="show", core=True),
    R.feed("fed_sr_letters", "FED", "Federal Reserve Board", "Supervision and regulation letters (SR / CA)",
           "https://www.federalreserve.gov/feeds/bankinginfo-rss.xml", jurisdiction="US", parser="us_fed_sr", poll=360,
           licence=R.PD, text="show", type="guidance"),
    R.feed("fed_enforcement", "FED", "Federal Reserve Board", "Enforcement actions",
           "https://www.federalreserve.gov/feeds/press_enforcement.xml", jurisdiction="US", poll=360, licence=R.PD,
           text="show", type="enforcement"),
    R.feed("occ_bulletins", "OCC", "Office of the Comptroller of the Currency", "OCC bulletins",
           "https://www.occ.gov/rss/occ_bulletins.xml", jurisdiction="US", parser="us_occ", poll=180, licence=R.PD, text="show"),
    R.feed("fdic_fils", "FDIC", "Federal Deposit Insurance Corporation", "Financial Institution Letters (FILs)",
           "https://public.govdelivery.com/topics/USFDIC_19/feed.rss", jurisdiction="US", parser="us_govdelivery", poll=180,
           licence=R.PD, text="show"),
    R.feed("ust_press", "UST", "Department of the Treasury", "Press releases",
           "https://public.govdelivery.com/topics/USTREAS_49/feed.rss", jurisdiction="US", parser="us_govdelivery", poll=120,
           licence=R.PD, text="show"),
    R.feed("ofac_actions", "OFAC", "Office of Foreign Assets Control", "Recent actions (sanctions, general licences)",
           "https://public.govdelivery.com/topics/USTREAS_61/feed.rss", jurisdiction="US", parser="us_govdelivery", poll=120,
           licence=R.PD, text="show", deny=r"^URL Correction"),
    R.feed("fincen_news", "FINCEN", "Financial Crimes Enforcement Network", "News (releases, advisories, alerts)",
           "https://www.fincen.gov/news/index.xml", jurisdiction="US", poll=180, licence=R.PD, text="show"),
    R.feed("cftc_enforcement", "CFTC", "Commodity Futures Trading Commission", "Enforcement press releases",
           "https://www.cftc.gov/RSS/RSSENF/rssenf.xml", jurisdiction="US", poll=360, licence=R.PD, text="show", type="enforcement"),
    R.feed("cftc_speeches", "CFTC", "Commodity Futures Trading Commission", "Speeches and testimony",
           "https://www.cftc.gov/RSS/RSSST/rssst.xml", jurisdiction="US", poll=360, licence=R.PD, text="show", type="speech"),
    R.feed("finra_notices", "FINRA", "FINRA", "Regulatory and information notices",
           "https://www.finra.org/rules-guidance/notices/rss", jurisdiction="US", parser="us_finra", poll=180,
           deny=r"^Election Notice"),
    R.feed("finra_news", "FINRA", "FINRA", "News releases (incl. disciplinary actions)",
           "https://www.finra.org/media-center/newsreleases/rss", jurisdiction="US", poll=360),
    # ---- Canada
    R.feed("osfi_news", "OSFI", "Office of the Superintendent of Financial Institutions", "News, guidance and consultations",
           "https://www.osfi-bsif.gc.ca/en/rss.xml", jurisdiction="CA", parser="us_osfi", poll=180, licence=R.CANADA,
           text="brief", core=True,
           deny=r"^(pension plans? for|.*\bdeath benefit account\b|.*\bas at \d{1,2} \w+ \d{4}$|chief actuary|save the date)"),
    R.feed("fin_canada", "FINCA", "Department of Finance Canada", "News releases and statements",
           "https://api.io.canada.ca/io-server/gc/news/en/v2?dept=departmentfinance&sort=publishedDate&orderBy=desc&pick=30&format=atom",
           jurisdiction="CA", parser="us_gcnews", poll=180, licence=R.CANADA, text="none", allow=_FIN_CA_ALLOW),
    R.feed("cgaz_p1", "CGAZ", "Canada Gazette", "Part I issues (proposed regulations, notices)",
           "https://gazette.gc.ca/rss/p1-eng.xml", jurisdiction="CA", parser="us_cgaz", poll=720, licence=R.CANADA, text="brief",
           max_age_days=45, cap=10),
    R.feed("cgaz_p2", "CGAZ", "Canada Gazette", "Part II issues (enacted regulations SOR/SI)",
           "https://gazette.gc.ca/rss/p2-eng.xml", jurisdiction="CA", parser="us_cgaz", poll=720, licence=R.CANADA, text="brief",
           max_age_days=45, cap=10),
    # ---- Mexico: Diario Oficial de la Federación (SIDOF search, newest first)
    R.feed("dof_shcp_disp", "SHCP", "Secretaría de Hacienda y Crédito Público", "DOF: general provisions (disposiciones de carácter general: CNBV, CNSF, CONSAR, SHCP)",
           _SIDOF + urllib.parse.quote("disposiciones de carácter general") + "/1/50/fecha/desc", jurisdiction="MX", parser="us_dof",
           poll=360, lang="es", core=True),
    R.feed("dof_shcp_res", "SHCP", "Secretaría de Hacienda y Crédito Público", "DOF: resolutions (Resolución Miscelánea Fiscal, foreign-trade rules, amendments)",
           _SIDOF + urllib.parse.quote("resolución") + "/1/30/fecha/desc", jurisdiction="MX", parser="us_dof", poll=360, lang="es",
           deny=r"^(Oficio|Acuerdo por el que se da a conocer el listado)\b"),
    R.feed("dof_banxico", "BANXICO", "Banco de México", "DOF: Banco de México circulars",
           _SIDOF + "circular/1/30/fecha/desc", jurisdiction="MX", parser="us_dof", poll=360, lang="es"),
]
