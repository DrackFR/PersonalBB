"""REGS feeds of the EU, the UK and Switzerland, and their parsers (pure: no network).

Every entry was read live through the worker (regulatory_feeds.fetch) on 2026-12-03. Licences: the European
Commission (press corner, DG FISMA, Have your say) and EUR-Lex reuse under Decision 2011/833/EU (EUREUSE, text shown);
the EBA, EIOPA and the European Parliament authorise reproduction with the source acknowledged in their own legal
notices (EUREUSE as for the ESMA mirror, text shown; EIOPA asks for a disclaimer on summaries, which the "✦ IA" label of
the briefing provides); ESMA and the SSM keep the policy of their BI mirrors (EUREUSE, brief); gov.uk (HM Treasury,
CMA, OFSI) is Open Government Licence v3.0 (OGL, shown). The FCA
(© FCA, personal or one-firm use, no redistribution; OGL covers only its data and Handbook), the Bank of England / PRA
(personal or internal non-commercial use), the SRB (no reuse terms found on its site) and the Council of the EU (its
terms page answers scripts with a browser check) keep title, link and lead, and their text is only read for the AI
brief on the user's click (COPY, brief). FINMA requires prior written consent for any reproduction (COPY, none).

EU
- ec_finance: EC press corner RSS filtered to policy area 205 "Banking and financial services" (numeric `policyarea`;
  the code FINSTAB returns nothing) and document types 1 IP, 852 Q&A, 851 infringements, 853 factsheets (`documenttype`;
  speeches and statements of the area are left out: 34 of 50 items were speeches). Leads start with "European
  Commission Press release Brussels, 18 Nov 2026" (stripped); the reference IP/26/2499 comes from the link.
  research_feeds:eu_press polls the unfiltered press corner (a different URL).
- fisma_news, fisma_consult: DG FISMA Drupal "node/N/rss_en" feeds (finance.ec.europa.eu). Categories carry the
  corporate body, the resource type (News article / Statement / Speech) and EuroVoc topics (kept as topics). The
  consultations feed has no deadline (only the page has it) and reaches back to 2022 (max_age drops the old ones).
- ec_hys: "Have your say" search JSON, topic FINANCE: the only EU source with machine-readable feedback windows
  (currentStatuses: OPEN / CLOSED / DISABLED, feedbackStartDate / feedbackEndDate in Brussels time) → comment_close,
  document type from the stage (call for evidence, public consultation, draft act, adoption) and the act type. Ids come
  as floats; titles in 24 languages (the English one is used). The detail JSON (not read) holds staff names and phones.
- eurlex_proposals (predefined RSS 161, Commission proposals: no pubDate, so published_at is None and the store's
  first_seen dates them) and eurlex_ojl (165, acts of the OJ L series, about 100 a week). Titles are
  "CELEX:52026PC0639: Proposal for…" / "OJ:L_202602678: …"; items that do not exist in English and corrigenda
  (CELEX …R(nn)) are dropped; the link has a stray "/./". Only financial-services items are kept: the `allow` regex runs
  over the title and the lead, and the lead names the author (dc:creator: DG FISMA, ECB…). The reference is
  COM(yyyy) n / SWD / JOIN for proposals and "Delegated Regulation (EU) 2026/2617" for acts; the CELLAR id is kept in
  extra.cellar (full text by content negotiation on publications.europa.eu: EUR-Lex HTML is behind an AWS WAF).
- eba_news: EBA news RSS (titles start with U+200B, stripped; references EBA/CP/2026/19 read from the text; staff
  names in dc:creator are not kept). The root /rss.xml is a daily e-mail digest (not listed).
- eba_consult, esma_consult: the EBA and ESMA consultation lists (HTML only: neither has a consultations feed; ESMA's
  rss.xml is the BI mirror `esma`). EBA cards give the window as two day/month pairs plus a year span ("25 Sep | 4 Jan |
  2026 - 2027") and the reference (EBA/CP/2026/19); the ESMA table gives "From 09/10/2026 to 15/01/2027", the section
  and the paper's PDF (whose file name carries the ESMA reference). Dated by the opening day, comment_close = the last
  day. The regexes read only the list markup; a page without it raises SourceError.
- eiopa_news, eiopa_pubs, eiopa_consult: EIOPA Drupal feeds; the "Type (of content document)" category gives the
  document type (Guidelines, Report, Opinion…); /node/N links get "_en". Edited old nodes re-surface with a new date
  (e.g. node/484 "Guidelines on ancillary own funds", revised in the Solvency II review): a node far below the newest
  one is flagged extra.edited and dated in updated_at as well. The consultations feed lists only open consultations.
- ssm_pubs: SSM publications (no descriptions, "//" after the host). SSM press is the BI mirror `ssm`.
- srb_news: SRB news; items without a lead are vacancies and event pages (dropped), procurement notices denied.
- ep_econ: European Parliament ECON committee documents; <category domain="type"> gives the type (draft agendas,
  meeting videos, minutes, newsletters and questions to the ECB are dropped); PE numbers as references.
- council_press: Council press releases (ISO a10:updated dates) kept only when a topic category or the title is about
  finance, the euro, banking, capital markets, payments, AML, tax or economic policy; media advisories are denied.
UK
- fca_pubs, fca_news: FCA RSS. pubDate "Wednesday, December 2, 2026 - 09:35" is London wall-clock time without a zone
  (converted with the UK summer-time rule). The category routes the type (Policy statements → final, Consultation
  papers / Guidance consultations / Discussion papers / Calls for input → consultation, Good and poor practice →
  guidance…); references PS26/27, CP26/41, GC26/9, DP26/4 from the title; deadlines from the lead ("Share your views
  by 20 January 2027"); the PDF link of the description is the doc_url. Data and Blogs items and small-firm
  administration notices are dropped. Per-type FCA feeds do not exist (404) and ?category= is ignored.
- pra_pubs: PRA publications (Bank of England RSS, " Z" zone). The title prefix gives reference and type (CP
  consultation, PS final, SS / SoP guidance, DP consultation, LIAC / LIAF low-impact amendments); the monthly
  Regulatory Digest is denied. Bank of England news/publications are BI's boe_news / boe_pub.
- hmt_consult, hmt_news, ofsi_news, cma_finance: gov.uk Search API JSON (www.gov.uk/api/search.json). It gives the
  content_store_document_type (open / closed consultation, outcome, policy paper, press release…) and, for
  consultations, `end_date` → comment_close; for CMA cases case_state, case_type, opened_date, closed_date. The gov.uk
  Atom feeds have no publication date and no CMA summary, so the JSON is used. HMT news is kept only when about
  financial services (allow regex). OFSI: penalty notices and news (general licences and guidance edits are left out).
Switzerland
- finma_news: FINMA news RSS without the SECO sanctions notices (categories Financial / International sanction, mostly
  in German); "Addresses and specialist articles" are speeches; circular numbers as references.

Not listed (checked 2026-12-03): ESMA (rss.xml), SSM press, ECB press, SNB and Bank of England news are BI feeds
mirrored by REGS (regulatory_feeds.MIRRORS); the ESMA Library facets (one HTML table per document type); EUR-Lex
HTML and legislation.gov.uk (AWS WAF challenge for scripts); the Payment Systems Regulator and The Pensions Regulator (no feed); the Swiss federal newsd feed (370 KB, admin.ch pages 403); the EP
plenary "texts adopted" feed (mostly foreign-affairs resolutions); the UK Parliament committees API.
"""

import html
import re
from datetime import date, timedelta

from .. import newsfeed
from ..net import SourceError
from . import regulatory_feeds as R
from . import research_feeds as rf

EU, UK, CH = "EU", "UK", "CH"

_GOVUK = "https://www.gov.uk/api/search.json?"
_GOVUK_FIELDS = "&order=-public_timestamp&fields=title,link,public_timestamp,description,content_store_document_type,end_date"
_TYPES_Q = "filter_content_store_document_type%5B%5D="

# Financial-services filters (title + lead; the EUR-Lex lead is the author line).
_FIN_ACTS = (r"Financial Stability, Financial Services|European Central Bank|Economic and Financial Affairs|"
             r"\b(credit institutions?|investment (firms?|funds?|services)|financial (services|instruments|markets?|entities|sector|"
             r"conglomerates|stability|supervision|reporting|collateral)|banks?|banking|insurance|reinsurance|insurers?|"
             r"payment (services|systems?|accounts?)|instant payments|crypto-?assets?|electronic money|securiti[sz]ation|derivatives|"
             r"central (counterpart(y|ies)|securities depositor(y|ies))|money laundering|terrorist financing|prudential|own funds|"
             r"capital requirements|solvency|MiFI[DR]|EMIR|UCITS|AIFM|PRIIPs?|benchmarks?|prospectus(es)?|market abuse|"
             r"short selling|credit rating|occupational retirement|pension products?|sustainability[- ]related disclosures?|"
             r"taxonomy|savings and investments union|capital markets union|deposit guarantee|bank resolution|resolution (authorit\w+|funds?|board)|digital operational "
             r"resilience|DORA|MiCA|575/2013|2013/36|648/2012|600/2014|2014/65|2009/138|2015/2366|2023/1114|2019/2088|2020/852|"
             r"2022/2554|909/2014|806/2014|2014/59)\b")
_FIN_NEWS = (r"\b(financial (services|stability|markets?|sector|system|policy|conduct|inclusion|advice|regulation|regulators?|"
             r"sanctions|crime)|fintech|banks?|banking|building societ(y|ies)|insur\w+|pensions?|investors?|investment "
             r"(firms?|funds?|managers?|accounts?|platforms?)|capital markets?|payments? (services|systems?)|crypto\w*|stablecoins?|"
             r"digital (pound|securities|gilts?)|ISAs?|savings|mortgages?|FCA|PRA|Bank of England|Mansion House|listings?|"
             r"stock (market|exchange)|bonds?|gilts?|sanctions?|money laundering|economic crime|critical third parties|"
             r"Financial Policy Committee|PISCES)\b")
_COUNCIL_TITLES = (r"\b(bank\w*|financ\w*|capital markets?|securit(ies|isation)|investment|payments?|crypto\w*|money laundering|"
                   r"anti-money|insur\w+|pensions?|euro area|eurogroup|ecofin|digital euro|savings|deposit|stablecoins?|tax\w*|"
                   r"fiscal|economic governance|stability and growth)\b")
_COUNCIL_CATS = re.compile(r"capital markets|banking|financ|the euro\b|economic and monetary|economic (governance|policies)|"
                           r"tax|money laundering|payment|insurance|pension|digital euro|savings", re.I)


def feeds() -> list[dict]:
    F = R.feed
    return [
        # ------------------------------------------------------------------ EU: Commission, EUR-Lex
        F("ec_finance", "EC", "European Commission", "Press corner: banking and financial services",
          "https://ec.europa.eu/commission/presscorner/api/rss?language=en&policyarea=205&documenttype=1,852,851,853&pagesize=50",
          jurisdiction=EU, parser="eu_presscorner", poll=120, licence=R.EUREUSE, text="show", core=True),
        F("ec_hys", "EC", "European Commission", "Have your say: financial services initiatives",
          "https://ec.europa.eu/info/law/better-regulation/brpapi/searchInitiatives?topic=FINANCE&page=0&size=50&language=EN",
          jurisdiction=EU, parser="eu_hys", poll=360, licence=R.EUREUSE, text="show", core=True),
        F("fisma_news", "FISMA", "European Commission, DG FISMA", "Financial services news",
          "https://finance.ec.europa.eu/node/1408/rss_en", jurisdiction=EU, parser="eu_drupal", poll=240, licence=R.EUREUSE,
          text="show"),
        F("fisma_consult", "FISMA", "European Commission, DG FISMA", "Financial services consultations",
          "https://finance.ec.europa.eu/node/1066/rss_en", jurisdiction=EU, parser="eu_drupal", poll=360, licence=R.EUREUSE,
          text="show", type="consultation"),
        F("eurlex_proposals", "EURLEX", "EUR-Lex (Publications Office of the EU)", "Commission proposals (financial services)",
          "https://eur-lex.europa.eu/EN/display-feed.rss?rssId=161", jurisdiction=EU, parser="eu_eurlex", poll=360,
          licence=R.EUREUSE, text="show", type="proposal", allow=_FIN_ACTS),
        F("eurlex_ojl", "EURLEX", "EUR-Lex (Publications Office of the EU)", "Official Journal L: financial services acts",
          "https://eur-lex.europa.eu/EN/display-feed.rss?rssId=165", jurisdiction=EU, parser="eu_eurlex", poll=240,
          licence=R.EUREUSE, text="show", type="final", allow=_FIN_ACTS, deny=r"restrictive measures|\(CFSP\)"),
        # ------------------------------------------------------------------ EU: supervisors and authorities
        F("eba_news", "EBA", "European Banking Authority", "News and press releases",
          "https://www.eba.europa.eu/news-press/news/rss.xml", jurisdiction=EU, parser="eu_rss", poll=120, licence=R.EUREUSE,
          text="show", core=True),
        F("eba_consult", "EBA", "European Banking Authority", "Consultations",
          "https://www.eba.europa.eu/publications-and-media/consultations", jurisdiction=EU, parser="eu_eba_cp", poll=720,
          licence=R.EUREUSE, text="show", type="consultation"),
        F("esma_consult", "ESMA", "European Securities and Markets Authority", "Consultations",
          "https://www.esma.europa.eu/press-news/consultations", jurisdiction=EU, parser="eu_esma_cp", poll=720,
          licence=R.EUREUSE, text="brief", type="consultation"),
        F("eiopa_pubs", "EIOPA", "European Insurance and Occupational Pensions Authority", "Publications",
          "https://www.eiopa.europa.eu/node/3/rss_en", jurisdiction=EU, parser="eu_drupal", poll=180, licence=R.EUREUSE,
          text="show", deny=r"^minutes of|meeting conclusions"),
        F("eiopa_news", "EIOPA", "European Insurance and Occupational Pensions Authority", "News",
          "https://www.eiopa.europa.eu/node/4816/rss_en", jurisdiction=EU, parser="eu_drupal", poll=180, licence=R.EUREUSE,
          text="show"),
        F("eiopa_consult", "EIOPA", "European Insurance and Occupational Pensions Authority", "Open consultations",
          "https://www.eiopa.europa.eu/node/8/rss_en", jurisdiction=EU, parser="eu_drupal", poll=720, licence=R.EUREUSE,
          text="show", type="consultation"),
        F("ssm_pubs", "SSM", "ECB Banking Supervision", "Supervisory publications",
          "https://www.bankingsupervision.europa.eu/rss/pub.html", jurisdiction=EU, parser="eu_rss", poll=360,
          licence=R.EUREUSE, text="brief", deny=r"^list of supervised entities|^letter from .{0,80}\bto (mr|ms|mrs)\b|^written overview"),
        F("srb_news", "SRB", "Single Resolution Board", "News", "https://www.srb.europa.eu/en/rss", jurisdiction=EU,
          parser="eu_srb", poll=360, licence=R.COPY, text="brief",
          deny=r"\b(specialist|officer|assistant|vacanc\w*|procurement|ex-ante publicity|call for tenders?|traineeships?)\b"),
        F("ep_econ", "EP", "European Parliament, ECON committee", "Economic and Monetary Affairs committee documents",
          "https://www.europarl.europa.eu/rss/committee/econ/en.xml", jurisdiction=EU, parser="eu_ep", poll=180,
          licence=R.EUREUSE, text="show"),
        F("council_press", "COUNCIL", "Council of the European Union", "Press releases (economy and finance)",
          "https://www.consilium.europa.eu/en/rss/pressreleases.ashx", jurisdiction=EU, parser="eu_council", poll=120,
          licence=R.COPY, text="brief", deny=r"^(media advisory|press briefing|forward look|agenda highlights|main results)\b"),
        # ------------------------------------------------------------------ UK
        F("fca_pubs", "FCA", "Financial Conduct Authority", "Publications (policy, consultations, guidance)",
          "https://www.fca.org.uk/publications/rss.xml", jurisdiction=UK, parser="eu_fca", poll=60, licence=R.COPY,
          text="brief", core=True),
        F("fca_news", "FCA", "Financial Conduct Authority", "News, statements and speeches",
          "https://www.fca.org.uk/news/rss.xml", jurisdiction=UK, parser="eu_fca", poll=60, licence=R.COPY, text="brief",
          deny=r"\benters? (into )?administration\b"),
        F("pra_pubs", "PRA", "Bank of England, Prudential Regulation Authority", "Prudential regulation publications",
          "https://www.bankofengland.co.uk/rss/prudential-regulation-publications", jurisdiction=UK, parser="eu_pra",
          poll=120, licence=R.COPY, text="brief", core=True, deny=r"^PRA Regulatory Digest"),
        F("hmt_consult", "HMT", "HM Treasury", "Consultations and policy papers",
          _GOVUK + "filter_organisations=hm-treasury&" + "&".join(_TYPES_Q + t for t in (
              "open_consultation", "closed_consultation", "consultation_outcome", "policy_paper")) + "&count=40" + _GOVUK_FIELDS,
          jurisdiction=UK, parser="eu_govuk", poll=180, licence=R.OGL, text="show", core=True,
          deny=r"^(meeting minutes|treasury minutes|.*summary minutes)\b"),
        F("hmt_news", "HMT", "HM Treasury", "News and statements (financial services)",
          _GOVUK + "filter_organisations=hm-treasury&" + "&".join(_TYPES_Q + t for t in (
              "press_release", "news_story", "speech", "written_statement")) + "&count=40" + _GOVUK_FIELDS,
          jurisdiction=UK, parser="eu_govuk", poll=180, licence=R.OGL, text="show", allow=_FIN_NEWS),
        F("ofsi_news", "OFSI", "Office of Financial Sanctions Implementation (HM Treasury)", "Penalties and news",
          _GOVUK + "filter_organisations=office-of-financial-sanctions-implementation&" + "&".join(_TYPES_Q + t for t in (
              "notice", "press_release", "news_story")) + "&count=20" + _GOVUK_FIELDS,
          jurisdiction=UK, parser="eu_govuk", poll=720, licence=R.OGL, text="show", deny=r"^\d+$"),
        F("cma_finance", "CMA", "Competition and Markets Authority", "Cases: financial services sector",
          _GOVUK + "filter_format=cma_case&filter_market_sector=financial-services&count=40&order=-public_timestamp"
          "&fields=title,link,public_timestamp,description,case_state,case_type,opened_date,closed_date",
          jurisdiction=UK, parser="eu_govuk", poll=360, licence=R.OGL, text="show"),
        # ------------------------------------------------------------------ Switzerland
        F("finma_news", "FINMA", "Swiss Financial Market Supervisory Authority", "News",
          "https://www.finma.ch/en/rss/news/", jurisdiction=CH, parser="eu_finma", poll=120, licence=R.COPY, text="none",
          core=True),
    ]


# ------------------------------------------------------------------ helpers (pure)

_MON = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|"
        r"nov(?:ember)?|dec(?:ember)?)")
_DATE_NC = (rf"(?:\d{{1,2}}(?:st|nd|rd|th)?\s+{_MON}\.?,?\s+\d{{4}}|{_MON}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}}"
            r"|\d{1,2}/\d{1,2}/\d{4})")
_DATE = f"({_DATE_NC})"
_WD = r"(?:(?:mon|tues|wednes|thurs|fri|satur|sun)day,?\s+)?"
_CLOSE_RX = (
    re.compile(rf"\b(?:comments?|responses?|views|feedback|submissions?|consultation|input|evidence|repl(?:y|ies))\b[^.;:]{{0,100}}?"
               rf"\b(?:by|until|till|before|no later than|close[sd]? on|closing on|ends? on|runs? until|open until)\s+{_WD}{_DATE}", re.I),
    re.compile(rf"\b(?:deadline|closing date)\b[^.;]{{0,60}}?\b(?:is|of|on|:)\s+{_WD}{_DATE}", re.I),
    re.compile(rf"\bconsultation (?:period )?(?:runs|is open|will run|will be open)\s+(?:from\s+{_DATE_NC}\s+)?(?:to|until|till)\s+{_WD}{_DATE}", re.I),
)
_EFFECTIVE_RX = re.compile(
    rf"\b(?:(?:come|comes|coming|came|enter|enters|entering|entered|entry)\s+into\s+(?:force|effect|application)"
    rf"|apply|applies|applying|take effect|takes effect|effective|in force|go live|goes live)\s+(?:on|from|as of|as from)\s+{_WD}{_DATE}",
    re.I)
_REFS = re.compile(r"\b(EBA/[A-Za-z]{2,4}/\d{4}/\d{1,3}|JC/[A-Za-z]{2,4}/\d{4}/\d{1,3}|ESMA\d{2}-\d{2,}-\d+|EIOPA-BoS-\d{2}[-/]\d{2,4})\b")


def _in_window(day: str | None, raw_date: str) -> str | None:
    """A deadline or effective date only when it is plausible for an item published at raw_date."""
    if not day:
        return None
    d = date.fromisoformat(day)
    pub = rf.parse_date(raw_date) if raw_date else None
    if pub:
        return day if pub.date() - timedelta(days=1) <= d <= pub.date() + timedelta(days=4 * 366) else None
    return day if 2000 <= d.year <= 2100 else None


def deadline(text: str, raw_date: str = "") -> str | None:
    """The comment deadline a lead states ("Share your views by 20 January 2027", "The consultation will close on
    Friday 26 February 2027", "deadline for comments is 4 January 2027"), as YYYY-MM-DD."""
    for rx in _CLOSE_RX:
        m = rx.search(text or "")
        if m:
            return _in_window(R.day(m.groups()[-1]), raw_date)
    return None


def effective(text: str, raw_date: str = "") -> str | None:
    """The date a text says rules apply from ("enter into force on 1 July 2027", "to apply from 30 January 2027")."""
    m = _EFFECTIVE_RX.search(text or "")
    return _in_window(R.day(m[1]), raw_date) if m else None


def _summer(d: date) -> bool:
    """EU and UK summer time: last Sunday of March to last Sunday of October."""
    def last_sunday(month: int) -> date:
        x = date(d.year, month, 31)
        return x - timedelta(days=(x.weekday() + 1) % 7)
    return last_sunday(3) <= d < last_sunday(10)


def wall_clock(y: int, mo: int, d: int, h: int = 0, mi: int = 0, s: int = 0, *, base: int = 0) -> str:
    """ISO time of a European wall-clock time without a zone: base 0 = London, 1 = Brussels / Zurich."""
    off = base + (1 if _summer(date(y, mo, d)) else 0)
    return f"{y:04d}-{mo:02d}-{d:02d}T{h:02d}:{mi:02d}:{s:02d}+{off:02d}:00"


def brussels_midnight(raw: str) -> str:
    """A GMT instant that is midnight in Brussels ('Tue, 01 Dec 2026 23:00:00 GMT', 22:00 in summer: how the European
    Parliament and the press corner write a day) as that Brussels midnight, which R.row keeps as the bare day; any
    other date unchanged."""
    dt = rf.parse_date(raw)
    if dt is None:
        return raw
    local = dt + timedelta(hours=1)
    if _summer(local.date()):
        local = dt + timedelta(hours=2)
    if (local.hour, local.minute, local.second) != (0, 0, 0):
        return raw
    return wall_clock(local.year, local.month, local.day, base=1)


def _uk_date(raw: str) -> str:
    """FCA 'Wednesday, December 2, 2026 - 09:35' (London time, no zone) → ISO; other formats unchanged."""
    m = re.match(r"\s*(?:[A-Za-z]+,\s*)?([A-Za-z]{3,9})\s+(\d{1,2}),\s*(\d{4})(?:\s*-\s*(\d{1,2}):(\d{2}))?\s*$", raw or "")
    if not m or m[1][:3].lower() not in rf._MONTHS:
        return raw
    try:
        return wall_clock(int(m[3]), rf._MONTHS[m[1][:3].lower()], int(m[2]), int(m[4] or 0), int(m[5] or 0), base=0)
    except ValueError:
        return raw


def _link(url: str) -> str:
    """Stray '/./' (EUR-Lex) and '//' after the host (ECB, SSM, FCA) removed; press corner ids lower-cased."""
    url = (url or "").strip().replace("/./", "/")
    url = re.sub(r"^(https?://[^/]+)//+", r"\1/", url)
    return re.sub(r"(/presscorner/detail/[a-z]{2}/)(\w+)$", lambda m: m[1] + m[2].lower(), url)


def _items(feed: dict, text: str) -> list[dict]:
    """Raw fields of each RSS <item> (title and text as plain text; the description also as unescaped HTML)."""
    head = text[:3000].lower()
    if "<item" not in text and not re.search(r"<(rss|channel)\b", head):
        raise SourceError(R.SOURCE, f"{feed['id']}: a resposta não é um feed RSS / the response is not an RSS feed")
    out = []
    for it in re.split(r"<item[\s>]", text)[1:]:
        it = it.split("</item>")[0]
        raw = rf._tag(it, "description") or ""
        raw = html.unescape(re.sub(r"<!\[CDATA\[([\s\S]*?)\]\]>", r"\1", raw[:60_000]))
        cats = []
        for attrs, val in re.findall(r"<category\b([^>]*)>([\s\S]*?)</category>", it):
            dom = re.search(r'domain="([^"]*)"', attrs)
            v = newsfeed.plain_text(val)
            if v:
                cats.append(((dom[1] if dom else "").rsplit("/", 1)[-1].lower(), v))
        node = re.search(r"/node/(\d+)", rf.text_of(it, "atom:id"))
        out.append({"title": rf.text_of(it, "title"), "link": _link(rf.text_of(it, "link")), "guid": rf.text_of(it, "guid"),
                    "text": rf.text_of(it, "description", "content:encoded"), "html": raw,
                    "date": rf.text_of(it, "pubDate", "dc:date", "a10:updated", "published", "updated"),
                    "cats": cats, "creator": rf.text_of(it, "dc:creator"), "node": int(node[1]) if node else None})
    return out


def _row(feed: dict, now, title: str, url: str, lead: str, raw_date: str, *, text: str = "", cats: list[str] | None = None,
         **regs) -> dict | None:
    """R.row with the deadline / effective date read from the lead and text when the parser did not set them, and the
    whole description as the official abstract when it is longer than the lead."""
    body = f"{lead} {text}" if text and text != lead else lead
    if not regs.get("comment_close"):
        regs["comment_close"] = deadline(body, raw_date)
    if not regs.get("effective_on"):
        regs["effective_on"] = effective(body, raw_date)
    if "abstract" not in regs and text and len(text) > 300:
        regs["abstract"] = text
    return R.row(feed, title, url, lead, raw_date, now=now, cats=cats, **regs)


def _first_ref(*texts: str) -> str | None:
    for t in texts:
        m = _REFS.search(t or "")
        if m:
            return m[1]
    return None


# ------------------------------------------------------------------ parsers

_PC_TYPES = {"inf": "enforcement", "speech": "speech"}
_PC_LEAD = re.compile(r"^European Commission\s+(?:Press release|Questions and answers|Factsheet|Speech|Statement|Daily News|"
                      r"Infringement decisions?|Read-out|News|Joint press release|\S+)\s+[^,]{2,40},\s+\d{1,2} \w{3,9} \d{4}\s*", re.I)


def parse_presscorner(feed: dict, text: str, now=None) -> list[dict]:
    """EC press corner RSS: reference IP/26/2499 from the link, the 'European Commission Press release Brussels, date'
    prefix removed from the lead, infringement packages as enforcement."""
    rows = []
    for it in _items(feed, text):
        m = re.search(r"/presscorner/detail/[a-z]{2}/([a-z]+)_(\d{2})_(\d+)$", it["link"])
        kind = m[1] if m else ""
        lead = _PC_LEAD.sub("", it["text"]).strip()
        r = _row(feed, now, it["title"], it["link"], lead, brussels_midnight(it["date"]), text="",
                 type=_PC_TYPES.get(kind), ref=f"{kind.upper()}/{m[2]}/{m[3]}" if m else None,
                 extra={"policy_areas": [c for _, v in it["cats"] for c in v.replace("POLICY_AREA=", "").split(",") if c]})
        if r:
            rows.append(r)
    return rows


_DRUPAL_TYPES = {
    "speech": "speech", "guidelines": "guidance", "supervisory statement": "guidance", "q&a": "guidance",
    "consultation": "consultation", "report": "report", "fact sheet": "report", "insurance overview report": "report",
    "advice": "report", "shg advice": "report", "peer review": "report", "discussion paper": "report",
    "opinions addressed to european institutions": "report", "opinion": "report", "publication": "report",
    "letter": "notice", "minutes": "notice", "decision": "decision",
}
_EDITED_GAP = 1500   # a node id this far below the newest one in the feed is an old page that re-surfaced after an edit


def parse_drupal(feed: dict, text: str, now=None) -> list[dict]:
    """Europa Drupal 'node/N/rss_en' feeds (DG FISMA, EIOPA): type from the content-type category, topics from the
    Topics / EuroVoc categories, '_en' appended to bare node links, re-surfaced old nodes flagged as edited."""
    items = _items(feed, text)
    newest = max([it["node"] for it in items if it["node"]] or [0])
    rows = []
    for it in items:
        url = it["link"] + "_en" if re.search(r"/node/\d+$", it["link"]) else it["link"]
        kinds = [v.lower() for d, v in it["cats"] if d in ("type (of content document)", "resource-type")]
        typ = next((_DRUPAL_TYPES[k] for k in kinds if k in _DRUPAL_TYPES), None)
        topics = list(dict.fromkeys(v for d, v in it["cats"] if d in ("topics", "det")))[:8]
        edited = bool(it["node"] and newest - it["node"] > _EDITED_GAP)
        extra = {"node": it["node"], "topics": topics, "content_type": next((v for d, v in it["cats"]
                                                                              if d == "type (of content document)"), None)}
        if edited:
            extra["edited"] = True
        r = _row(feed, now, it["title"], url, it["text"], it["date"], cats=topics, type=typ,
                 ref=_first_ref(it["title"], it["text"]), updated_at=rf.parse_date(it["date"]) if edited else None, extra=extra)
        if r:
            rows.append(r)
    return rows


_HYS_ACTS = {
    "REG_DEL": "Delegated regulation", "REG_IMPL": "Implementing regulation", "DEC_DEL": "Delegated decision",
    "DEC_IMPL": "Implementing decision", "DIR_DEL": "Delegated directive", "DIR_IMPL": "Implementing directive",
    "PROP_REG": "Proposal for a regulation", "PROP_DIR": "Proposal for a directive", "PROP_DEC": "Proposal for a decision",
    "COMMUNIC": "Communication", "COMMUNIC_POSIT": "Communication", "REPORT": "Report / evaluation", "REC": "Recommendation",
    "ACT": "Legislative act", "STAFF_WORK": "Staff working document",
}
_HYS_STAGES = {
    "INIT_PLANNED": "Planned initiative", "PLANNING_WORKFLOW": "Call for evidence", "OPC_LAUNCHED": "Public consultation",
    "ISC_WORKFLOW": "Draft act", "ADOPTION_WORKFLOW": "Commission adoption",
}
_HYS_FINAL = {"REG_DEL", "REG_IMPL", "DEC_DEL", "DEC_IMPL", "DIR_DEL", "DIR_IMPL"}


def _hys_type(stage: str, act: str) -> str | None:
    if stage in ("PLANNING_WORKFLOW", "OPC_LAUNCHED"):
        return "consultation"
    if stage == "ISC_WORKFLOW":
        return "proposal"
    if stage == "ADOPTION_WORKFLOW":
        return "proposal" if act.startswith("PROP_") else "final" if act in _HYS_FINAL else "report"
    if stage == "INIT_PLANNED":
        return "notice"
    return None


def _brussels(raw: str | None) -> str:
    m = re.match(r"(\d{4})[/-](\d{2})[/-](\d{2})(?:[ T](\d{2}):(\d{2})(?::(\d{2}))?)?", raw or "")
    if not m:
        return ""
    try:
        return wall_clock(int(m[1]), int(m[2]), int(m[3]), int(m[4] or 0), int(m[5] or 0), int(m[6] or 0), base=1)
    except ValueError:
        return ""


def parse_hys(feed: dict, text: str, now=None) -> list[dict]:
    """'Have your say' searchInitiatives JSON: one row per initiative, dated by the start of its current stage, with
    the feedback window (comment_close = feedbackEndDate) and the type from the stage and the act."""
    data = R.json_of(text, feed)
    page = data.get("initiativeResultDtoPage") if isinstance(data, dict) else None
    if not isinstance(page, dict) or not isinstance(page.get("content"), list):
        raise SourceError(R.SOURCE, f"{feed['id']}: JSON sem initiativeResultDtoPage / JSON without initiativeResultDtoPage")
    rows = []
    for it in page["content"]:
        try:
            iid = int(float(it.get("id")))
        except (TypeError, ValueError):
            continue
        en = [t.get("value") for t in it.get("initiativeTranslations") or []
              if t.get("language") == "EN" and t.get("field") == "SHORT_TITLE" and t.get("value")]
        title = (en[0] if en else it.get("shortTitle") or "").strip()
        sts = [s for s in it.get("currentStatuses") or [] if isinstance(s, dict)]
        cur = [s for s in sts if s.get("isCurrent")] or sts
        st = max(cur, key=lambda s: s.get("feedbackStartDate") or "") if cur else {}
        stage, fb, act = st.get("frontEndStage") or "", st.get("receivingFeedbackStatus") or "", it.get("foreseenActType") or ""
        start, end = st.get("feedbackStartDate"), st.get("feedbackEndDate")
        window = f" · feedback {fb.lower()} {R.day(start)} – {R.day(end)}" if fb in ("OPEN", "CLOSED", "UPCOMING") and end else ""
        lead = f"{_HYS_ACTS.get(act, act.replace('_', ' ').lower() or 'Initiative')} · {_HYS_STAGES.get(stage, stage.replace('_', ' ').lower())}{window}"
        topics = [t.get("label") for t in it.get("topics") or [] if isinstance(t, dict) and t.get("label")]
        r = R.row(feed, title, f"https://ec.europa.eu/info/law/better-regulation/have-your-say/initiatives/{iid}_en", lead,
                  _brussels(start), now=now, cats=topics, type=_hys_type(stage, act), ref=it.get("reference"),
                  comment_close=end if fb in ("OPEN", "CLOSED", "UPCOMING") else None, significant=act.startswith("PROP_"),
                  extra={"initiative": iid, "act": act, "stage": stage, "feedback": fb, "feedback_start": R.day(start),
                         "status": it.get("initiativeStatus"), "topics": topics})
        if r:
            rows.append(r)
    return rows


_CELEX = re.compile(r"^(\d)(\d{4})([A-Z]{1,2})(\d{1,4})")
_COM_DOCS = {"PC": "COM", "DC": "COM", "SC": "SWD", "JC": "JOIN"}
_ACT_NO = re.compile(r"\b((?:Delegated |Implementing )?(?:Regulation|Directive|Decision|Guideline|Recommendation)"
                     r"(?: \((?:EU|EU, Euratom|CFSP)\))? (?:No )?\d{2,4}/\d{1,4})\b")


def parse_eurlex(feed: dict, text: str, now=None) -> list[dict]:
    """EUR-Lex predefined RSS: 'CELEX:<id>: title' split, corrigenda and untranslated items dropped, the author line
    (dc:creator) as the lead (so the feed's allow regex can keep DG FISMA / ECB items), references COM(yyyy) n or the
    act number, EN page and PDF links, CELLAR id in extra."""
    rows = []
    for it in _items(feed, text):
        m = re.match(r"\s*(CELEX|OJ):\s*([^:\s]+)\s*:?\s*([\s\S]*)$", it["title"])
        if not m or len(m[3].strip()) < 8 or re.search(r"does not (exist in|concern the) English", it["text"], re.I):
            continue
        celex = m[2] if m[1] == "CELEX" else ""
        if re.search(r"R\(\d+\)$", celex) or re.match(r"corrigendum\b", m[3].strip(), re.I):
            continue
        title = m[3].strip()
        typ, ref = None, None
        c = _CELEX.match(celex)
        if c:
            if c[1] == "5":
                typ = "proposal" if c[3] == "PC" else "report"
                ref = f"{_COM_DOCS[c[3]]}({c[2]}) {int(c[4])}" if c[3] in _COM_DOCS else None
            elif c[1] == "3":
                typ = "final"
        a = _ACT_NO.search(title)
        ref = ref or (a[1] if a else None) or celex or m[2]
        uri = f"CELEX:{celex}" if celex else f"{m[1]}:{m[2]}"
        cellar = re.search(r"CELLAR:([0-9a-f-]{36})", it["guid"])
        lead = f"Author: {it['creator']}" if it["creator"] else ""
        r = R.row(feed, title, f"https://eur-lex.europa.eu/legal-content/EN/TXT/?uri={uri}", lead, it["date"], now=now,
                  type=typ, ref=ref, doc_url=f"https://eur-lex.europa.eu/legal-content/EN/TXT/PDF/?uri={uri}",
                  extra={"celex": celex or None, "oj": m[2] if m[1] == "OJ" else None, "cellar": cellar[1] if cellar else None,
                         "author": it["creator"] or None})
        if r:
            rows.append(r)
    return rows


_SPEECH = re.compile(r"^((keynote|opening|closing|welcome|introductory) )?(speech|remarks|address)\b", re.I)


def _generic(feed: dict, text: str, now, *, need_lead: bool = False) -> list[dict]:
    rows = []
    for it in _items(feed, text):
        if need_lead and not it["text"]:
            continue
        r = _row(feed, now, it["title"], it["link"], it["text"], it["date"], text=it["text"],
                 type="speech" if _SPEECH.match(it["title"]) else None, ref=_first_ref(it["title"], it["text"]))
        if r:
            rows.append(r)
    return rows


def parse_rss(feed: dict, text: str, now=None) -> list[dict]:
    """Plain RSS of an EU body (EBA, SSM): zero-width characters and '//' links fixed, staff names not kept,
    references (EBA/CP/2026/19, JC/…, ESMA…), comment deadlines and application dates read from the lead."""
    return _generic(feed, text, now)


def parse_srb(feed: dict, text: str, now=None) -> list[dict]:
    """SRB news: like eu_rss, without the items that have no lead (vacancies and event pages)."""
    return _generic(feed, text, now, need_lead=True)


_EP_TYPES = {"report": "legislation", "amendments": "legislation", "opinion": "legislation", "briefing": "report",
             "study": "report", "at a glance": "report", "in-depth analysis": "report", "highlights": "press",
             "press release": "press", "news": "press"}
_EP_DENY = re.compile(r"^(draft agenda|agenda|video of|minutes|newsletters?|question to the ecb|calendar)", re.I)


def parse_ep(feed: dict, text: str, now=None) -> list[dict]:
    """European Parliament committee RSS: <category domain="type"> routes the type (agendas, videos, minutes,
    newsletters and questions to the ECB dropped), PE numbers as references, the '© European Union' line removed."""
    rows = []
    for it in _items(feed, text):
        kind = next((v for d, v in it["cats"] if d == "type"), "")
        if _EP_DENY.match(kind) or _EP_DENY.match(it["title"]):
            continue
        k = kind.lower()
        typ = _EP_TYPES.get(k)
        if k == "draft report":
            typ = "legislation" if re.search(r"\(COD\)|\bCOM\(\d{4}\)|proposal for a", f"{it['title']} {it['text']}", re.I) else "report"
        lead = re.sub(r"\s*Source\s*:\s*©\s*European Union,?\s*\d{4}\s*-\s*EP\b\s*", " ", it["text"]).strip()
        pe = re.search(r"\bPE ?(\d{3}\.\d{3})(?:v\d{2}-\d{2})?\b", it["title"])
        r = _row(feed, now, it["title"], it["link"], lead, brussels_midnight(it["date"]), type=typ, ref=f"PE {pe[1]}" if pe else None,
                 extra={"ep_type": kind or None})
        if r:
            rows.append(r)
    return rows


def parse_council(feed: dict, text: str, now=None) -> list[dict]:
    """Council press releases: only those whose topic categories or title concern finance and the economy."""
    title_rx = re.compile(_COUNCIL_TITLES, re.I)
    rows = []
    for it in _items(feed, text):
        topics = [v for _, v in it["cats"]]
        if not (any(_COUNCIL_CATS.search(t) for t in topics) or title_rx.search(it["title"])):
            continue
        r = _row(feed, now, it["title"], it["link"], it["text"], it["date"], cats=topics,
                 type="speech" if _SPEECH.match(it["title"]) else None, extra={"topics": topics[:8]})
        if r:
            rows.append(r)
    return rows


_FCA_TYPES = {
    "policy statements": "final", "consultation papers": "consultation", "guidance consultations": "consultation",
    "discussion papers": "consultation", "calls for input": "consultation", "feedback statements": "final",
    "finalised guidance": "guidance", "good and poor practice": "guidance", "dear ceo letters": "guidance",
    "portfolio letters": "guidance", "market studies": "report", "multi-firm reviews": "report", "thematic reviews": "report",
    "corporate documents": "report", "external research": "report", "research": "report", "occasional papers": "report",
    "speeches": "speech",
}
_FCA_DENY = {"data", "blogs"}
_FCA_REF = re.compile(r"\b(PS|CP|GC|DP|FG|FS|TR|MS|CS)\s?(\d{2})/(\d{1,3})\b")
_FCA_REF_TYPES = {"PS": "final", "CP": "consultation", "GC": "consultation", "DP": "consultation", "FG": "guidance",
                  "FS": "final", "TR": "report", "MS": "report"}


def parse_fca(feed: dict, text: str, now=None) -> list[dict]:
    """FCA RSS: London wall-clock dates, type by category (then by the reference prefix of the title), references
    PS26/27 / CP26/41 / GC26/9, the standfirst (text before the first '...') as the lead, deadlines from the text,
    the first PDF of the description as doc_url; Data and Blogs items dropped."""
    rows = []
    for it in _items(feed, text):
        cats = [v for _, v in it["cats"]]
        cl = [c.lower() for c in cats]
        if any(c in _FCA_DENY for c in cl) or "/data/" in it["link"]:
            continue
        ref = _FCA_REF.search(it["title"])
        typ = next((_FCA_TYPES[c] for c in cl if c in _FCA_TYPES), None) or (_FCA_REF_TYPES.get(ref[1]) if ref else None)
        lead = re.split(r"\.\.\.(?=\s|$)", it["text"], maxsplit=1)[0].strip()
        pdf = re.search(r'href="([^"]+?\.pdf)(?:[?#][^"]*)?"', it["html"], re.I)
        r = _row(feed, now, it["title"], it["link"], lead, _uk_date(it["date"]), text=it["text"], cats=cats, type=typ,
                 ref=f"{ref[1]}{ref[2]}/{ref[3]}" if ref else None, doc_url=pdf[1] if pdf else None,
                 extra={"category": cats[0] if cats else None})
        if r:
            rows.append(r)
    return rows


_PRA_REF = re.compile(r"^\s*((CP|PS|SS|DP|SoP|LIAC|LIAF)\d{1,2}/\d{2})\b")
_PRA_TYPES = {"CP": "consultation", "PS": "final", "SS": "guidance", "DP": "consultation", "SoP": "guidance",
              "LIAC": "consultation", "LIAF": "final"}


def parse_pra(feed: dict, text: str, now=None) -> list[dict]:
    """PRA publications: reference and type from the title prefix (CP17/26, PS22/26, SS2/26, DP3/26, SoP, LIAC/LIAF);
    'Letter from …' (Dear CEO letters) as guidance."""
    rows = []
    for it in _items(feed, text):
        m = _PRA_REF.match(it["title"])
        typ = _PRA_TYPES.get(m[2]) if m else ("guidance" if re.match(r"letter from\b", it["title"], re.I) else None)
        others = re.findall(r"\b((?:CP|PS|SS|DP|GC)\d{1,2}/\d{1,2})\b", it["title"])   # GC26/9: FCA-style year/number
        r = _row(feed, now, it["title"], it["link"], it["text"], it["date"], type=typ, ref=m[1] if m else None,
                 extra={"refs": others if len(others) > 1 else None})
        if r:
            rows.append(r)
    return rows


_GOVUK_TYPES = {"open_consultation": "consultation", "closed_consultation": "consultation", "consultation_outcome": "final",
                "speech": "speech", "guidance": "guidance", "statutory_guidance": "guidance"}
_CMA_TYPES = {"mergers": "decision", "markets": "report", "market-investigations": "report", "market-studies": "report",
              "ca98-and-civil-cartels": "enforcement", "consumer-enforcement": "enforcement", "criminal-cartels": "enforcement",
              "review-of-orders-and-undertakings": "decision", "regulatory-references-and-appeals": "decision",
              "sau-referral": "report", "digital-markets-unit": "decision"}


def parse_govuk(feed: dict, text: str, now=None) -> list[dict]:
    """gov.uk Search API JSON (HM Treasury, OFSI, CMA): type from content_store_document_type or the CMA case_type,
    end_date of consultations → comment_close, CMA case state / dates in extra (a case dated by its last update
    carries it in updated_at too)."""
    data = R.json_of(text, feed)
    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        raise SourceError(R.SOURCE, f"{feed['id']}: JSON sem results / JSON without results")
    rows = []
    for it in data["results"]:
        link = it.get("link") or ""
        if not link:
            continue
        url = link if link.startswith("http") else "https://www.gov.uk" + link
        dt = it.get("content_store_document_type") or it.get("document_type") or ""
        when = it.get("public_timestamp") or ""
        typ, extra, upd, close = _GOVUK_TYPES.get(dt), {"document_type": dt or None}, None, None
        if dt in ("open_consultation", "closed_consultation", "consultation_outcome"):
            close = it.get("end_date")
        if dt == "cma_case" or "case_type" in it:
            ctype = (it.get("case_type") or [None])[0]
            state = (it.get("case_state") or [None])[0]
            typ = _CMA_TYPES.get(ctype or "")
            extra.update(case_type=ctype, case_state=state, opened=R.day(it.get("opened_date")), closed=R.day(it.get("closed_date")))
            opened = R.day(it.get("opened_date"))
            if opened and R.day(when) and R.day(when) > opened:
                upd = when
        if re.search(r"\b(monetary penalty|penalty (issued|notice)|fined)\b", it.get("title") or "", re.I):
            typ = "enforcement"
        lead = (it.get("description") or "").strip()
        if extra.get("case_state"):
            lead = f"{lead} (case {extra['case_state']})".strip()
        r = _row(feed, now, it.get("title") or "", url, lead, when, type=typ, comment_close=close, updated_at=upd, extra=extra)
        if r:
            rows.append(r)
    return rows


_FINMA_DENY = re.compile(r"\bsanction", re.I)


def parse_finma(feed: dict, text: str, now=None) -> list[dict]:
    """FINMA news: SECO sanctions notices dropped (category Financial / International sanction), addresses as
    speeches, consultations opened as consultation, circular numbers (Circular 2019/2) as references, consultation
    deadlines from the lead."""
    rows = []
    for it in _items(feed, text):
        cats = [v for _, v in it["cats"]]
        if any(_FINMA_DENY.search(c) for c in cats):
            continue
        typ = "speech" if any(c.lower().startswith("addresses") for c in cats) else None
        if not typ and re.search(r"\bconsultation\b", it["title"], re.I) and not re.search(r"\b(results?|report|conclude[sd]?)\b",
                                                                                            it["title"], re.I):
            typ = "consultation"
        circ =re.search(r"\bCircular (\d{4}/\d{1,2})\b", f"{it['title']} {it['text']}")
        r = _row(feed, now, it["title"], it["link"], it["text"], it["date"], text=it["text"], cats=cats, type=typ,
                 ref=f"FINMA Circular {circ[1]}" if circ else None)
        if r:
            rows.append(r)
    return rows


_MONTH_NO = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}


def _html_text(fragment: str) -> str:
    return newsfeed.plain_text(re.sub(r"<(script|style)\b[\s\S]*?</\1>", " ", fragment or ""))


def _not_list(feed: dict, what: str) -> SourceError:
    return SourceError(R.SOURCE, f"{feed['id']}: a página não tem a lista de {what} / the page has no list of {what}")


def parse_eba_cp(feed: dict, text: str, now=None) -> list[dict]:
    """EBA consultations page (HTML cards): window from the two day/month pairs and the year span, reference
    EBA/CP/yyyy/n from the <small> tag."""
    blocks = re.split(r'<article class="teaser-event-calendar\b', text)[1:]
    if not blocks:
        raise _not_list(feed, "consultas / consultations")
    rows = []
    for b in blocks:
        b = b.split("</article>")[0]
        days = re.findall(r'calendar-day">\s*(\d{1,2})\s*</span>\s*<span class="teaser-event-calendar__calendar-month">\s*([A-Za-z]{3})', b)
        years = re.findall(r"\d{4}", (re.search(r'calendar-year"[^>]*>([\s\S]*?)</div>', b) or [None, ""])[1])
        a = re.search(r'__title"[^>]*>\s*<a href="([^"]+)"[^>]*>([\s\S]*?)</a>', b)
        if not (a and days and years):
            continue
        y1, y2 = int(years[0]), int(years[-1])
        try:
            start = date(y1, _MONTH_NO[days[0][1].lower()], int(days[0][0]))
            end = date(y2, _MONTH_NO[days[-1][1].lower()], int(days[-1][0])) if len(days) > 1 else None
        except (KeyError, ValueError):
            continue
        if end and end < start and y1 == y2:
            end = end.replace(year=y1 + 1)
        ref = re.search(r"\b((?:EBA|JC)/[A-Za-z]{2,4}/\d{4}/\d{1,3})\b", b)
        r = R.row(feed, _html_text(a[2]), a[1], "", wall_clock(start.year, start.month, start.day, base=1), now=now,
                  ref=ref[1] if ref else None, comment_close=end, extra={"opens": start.isoformat()})
        if r:
            rows.append(r)
    return rows


def parse_esma_cp(feed: dict, text: str, now=None) -> list[dict]:
    """ESMA consultations page (HTML table): 'From dd/mm/yyyy to dd/mm/yyyy', title link, section, the paper's PDF
    (doc_url; its file name carries the ESMA reference) and the summary cell as the lead."""
    parts = re.split(r'<td headers="view-field-consultation-date-1-table-column"', text)[1:]
    if not parts:
        raise _not_list(feed, "consultas / consultations")
    rows = []
    for p in parts:
        m = re.search(r">\s*(?:From\s+)?(\d{1,2}/\d{1,2}/\d{4})(?:\s+to\s+(\d{1,2}/\d{1,2}/\d{4}))?", p)
        a = re.search(r'views-field-title"[^>]*>\s*<a href="([^"]+)"[^>]*>([\s\S]*?)</a>', p)
        if not (m and a):
            continue
        start = R.day(m[1])
        if not start:
            continue  # an impossible date: skip the row, not the whole page
        section = _html_text((re.search(r'consultation-section"[^>]*>([\s\S]*?)</td>', p) or [None, ""])[1])
        summ = re.search(r"<b>Summary</b>\s*</td>\s*<td>([\s\S]*?)</td>", p)
        lead = re.sub(r"^Responding to this paper\s*", "", _html_text(summ[1])) if summ else ""
        if re.match(r"ESMA invites comments on all matters", lead):  # the standard reply instructions, not a summary
            lead = ""
        pdf = re.search(r'href="([^"]+\.pdf)"', p)
        ref = re.search(r"(ESMA\d{2}-\d{2,}-\d+)", pdf[1]) if pdf else None
        y, mo, d = (int(x) for x in start.split("-"))
        r = R.row(feed, _html_text(a[2]), a[1], lead, wall_clock(y, mo, d, base=1), now=now, cats=[section] if section else None,
                  ref=ref[1] if ref else None, comment_close=m[2], doc_url=pdf[1] if pdf else None,
                  extra={"opens": start, "section": section or None, "respond": "RESPOND" in p or None})
        if r:
            rows.append(r)
    return rows


FEEDS: list[dict] = feeds()
PARSERS: dict = {
    "eu_presscorner": parse_presscorner, "eu_drupal": parse_drupal, "eu_hys": parse_hys, "eu_eurlex": parse_eurlex,
    "eu_rss": parse_rss, "eu_srb": parse_srb, "eu_ep": parse_ep, "eu_council": parse_council, "eu_fca": parse_fca,
    "eu_pra": parse_pra, "eu_govuk": parse_govuk, "eu_finma": parse_finma, "eu_eba_cp": parse_eba_cp,
    "eu_esma_cp": parse_esma_cp,
}
