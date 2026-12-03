"""Public research, policy, data-release and trade-press feeds of BI and BNEF (no key).

FEEDS is the registry: one row per feed with its publisher, poll interval, licence remark and the taxonomy nodes,
regions and coverages its items start from (bi_classify adds the rest from the words of the title and the lead).
fetch(feed) downloads one feed (size-capped, conditional GET) and returns rows; parse(feed, text) is pure.

Only the title, the link, the feed's own lead (≤ 300 characters), the authors and the dates are kept, never the body:
the item opens on the publisher's site. Feeds that answer only to a browser User-Agent, that are frozen, or whose
terms refuse automated reading are not listed: OECD / IRENA / World Bank blogs refuse direct RSS (IMF blogs and the
IEA come as titles through Google News); NY Fed news, Chicago, Cleveland, Richmond, Philadelphia, Minneapolis and
Kansas City Feds have no working feed, Boston's is frozen, FGV IBRE has none; Bloomberg Professional and the insight
blogs of licensed data vendors are left out because of their site terms.

PODCASTS are podcast RSS feeds (enclosures): shows and episodes, newest first; only the RSS text is downloaded.
"""

import hashlib
import html
import json
import re
import urllib.parse
import zlib
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from .. import config, newsfeed
from ..net import SourceError, open_stream, record_ok

MAX_BYTES = 3_000_000      # per feed; what comes after is not read (the newest items come first)
TIMEOUT = 25
FUTURE_SLACK = timedelta(minutes=15)
HOST_PAUSE = {"export.arxiv.org": 3.0, "www.sec.gov": 0.5, "news.google.com": 3.0}  # seconds between two feeds of a host
DEFAULT_PAUSE = 1.0
ACCEPT = "application/rss+xml, application/atom+xml, application/rdf+xml, application/json, application/xml, text/xml, */*;q=0.5"

PD = "Domínio público (governo dos EUA) / Public domain (US government)"
ATT = "Reuso com citação da fonte / Reuse with attribution"
TRADE = "RSS público; uso pessoal: título, link e lead / Public RSS; personal use: title, link and lead"
ACAD = "Metadados públicos; texto sob a licença do autor / Public metadata; text under the author's licence"
GOVBR = "gov.br CC BY-ND 3.0: título, link e descrição / title, link and description"
VIA_G = "Só títulos, via Google News (uso pessoal) / Titles only, through Google News (personal use)"


def _f(fid: str, publisher: str, code: str, name: str, url: str, poll: int, licence: str, nodes: str, regions: str,
       coverages: str, kind: str, lang: str = "en", parser: str = "rss", core: bool = False, group: str = "",
       deny: str | None = None, allow: str | None = None, marque: bool = False, deep: bool = False, broad: bool = False,
       marque_re: str | None = None, max_age_days: int = 120, events: bool = False, cap: int = 60) -> dict:
    """broad: a multi-topic publisher (an item joins another node only with a hit in the title or two in the lead).
    group "bnef": an energy-transition feed. core: polled first when the store is empty. marque / marque_re: flagship
    publications; deep: long-form analysis; events: items dated ahead are kept as calendar events; cap: items per poll."""
    return {"id": fid, "publisher": publisher, "code": code, "name": name, "url": url, "poll": poll, "licence": licence,
            "nodes": nodes.split(), "regions": regions.split(), "coverages": coverages.split(), "kind": kind, "lang": lang,
            "parser": parser, "core": core, "group": group, "deny": re.compile(deny, re.I) if deny else None,
            "allow": re.compile(allow, re.I) if allow else None, "marque": marque, "deep": deep, "broad": broad,
            "marque_re": re.compile(marque_re, re.I) if marque_re else None, "max_age_days": max_age_days, "events": events, "cap": cap}


# Industry Dive titles: one short code each (the Src column of TOP / FIRS tells them apart).
DIVE_CODE = {"utilitydive": "UTD", "retaildive": "RTD", "grocerydive": "GCD", "fooddive": "FOD", "bankingdive": "BKD", "paymentsdive": "PYD",
             "biopharmadive": "BPD", "healthcaredive": "HCD", "medtechdive": "MTD", "manufacturingdive": "MFD", "constructiondive": "CSD",
             "truckingdive": "TRD", "supplychaindive": "SCD", "wastedive": "WSD", "packagingdive": "PKD", "multifamilydive": "MLD",
             "cybersecuritydive": "CYD", "cfodive": "CFD", "esgdive": "ESD"}


def _dive(fid: str, name: str, nodes: str, coverages: str = "industry", group: str = "", core: bool = False) -> dict:
    return _f(fid, name, DIVE_CODE.get(fid, "DIV"), "News", f"https://www.{fid}.com/feeds/news/", 60, TRADE, nodes, "NA", coverages, "news",
              group=group, core=core, deny=r"^(sponsored|webinar|\d+ (ways|tips) )")


def _gov(org: str, publisher: str, code: str, nodes: str, coverages: str) -> dict:
    return _f(f"govbr_{org}", publisher, code, "Notícias e boletins (gov.br)",
              f"https://www.gov.br/{org}/pt-br/@@search_rss?portal_type:list=collective.nitf.content&sort_on=effective&sort_order=reverse",
              120, GOVBR, nodes, "BR", coverages, "policy", "pt", "govbr")


def _gnews(query: str) -> str:
    return "https://news.google.com/rss/search?" + urllib.parse.urlencode({"q": query, "hl": "en-US", "gl": "US", "ceid": "US:en"})


FEEDS: list[dict] = [
    # ---- central banks and official macro research
    _f("fed_press", "Federal Reserve", "FED", "Press releases", "https://www.federalreserve.gov/feeds/press_all.xml", 60, PD,
       "econ_us", "NA", "macro policy", "policy", core=True, broad=True, marque_re=r"economic projections"),
    _f("fed_speeches", "Federal Reserve", "FED", "Speeches", "https://www.federalreserve.gov/feeds/speeches.xml", 60, PD, "econ_us", "NA", "macro", "speech", broad=True),
    _f("feds_notes", "Federal Reserve", "FED", "FEDS Notes", "https://www.federalreserve.gov/feeds/feds_notes.xml", 360, PD, "econ_us", "NA", "macro", "analysis",
       core=True, broad=True, deep=True),
    _f("feds_wp", "Federal Reserve", "FED", "FEDS working papers", "https://www.federalreserve.gov/feeds/feds.xml", 360, PD, "econ_us", "NA", "macro", "paper", broad=True),
    _f("ifdp", "Federal Reserve", "FED", "International Finance discussion papers", "https://www.federalreserve.gov/feeds/ifdp.xml", 360, PD, "econ", "GLOBAL", "macro", "paper", broad=True),
    _f("fed_bcreg", "Federal Reserve", "FED", "Banking regulation", "https://www.federalreserve.gov/feeds/press_bcreg.xml", 60, PD, "banks gov_finreg", "NA", "policy", "policy"),
    _f("liberty", "New York Fed", "NYF", "Liberty Street Economics", "https://libertystreeteconomics.newyorkfed.org/feed/", 120, ATT, "econ_us", "NA", "macro", "analysis",
       core=True, broad=True, deep=True),
    _f("stlouis_oe", "St. Louis Fed", "STL", "On the Economy", "https://www.stlouisfed.org/rss/page%20resources/publications/blog-entries", 120, ATT, "econ_us", "NA", "macro",
       "analysis", broad=True),
    _f("fredblog", "St. Louis Fed", "FRED", "FRED Blog", "https://fred.stlouisfed.org/blog/rss/", 180, ATT, "econ_us", "NA", "data macro", "analysis", broad=True),
    _f("atl_macro", "Atlanta Fed", "ATL", "Macroblog", "https://www.atlantafed.org/rss/macroblog", 360, ATT, "econ_us", "NA", "macro", "analysis", broad=True),
    _f("gdpnow", "Atlanta Fed", "ATL", "GDPNow", "https://www.atlantafed.org/rss/GDPNow", 60, ATT, "econ_us", "NA", "data macro", "data"),
    _f("dallas", "Dallas Fed", "DAL", "Research and indicators", "https://www.dallasfed.org/rss/dallasfed.xml", 120, ATT, "econ_us", "NA", "macro", "analysis", broad=True,
       deny=r"^(event|webcast|registration|save the date)"),
    _f("ofr", "Office of Financial Research", "OFR", "Blog and working papers", "https://www.financialresearch.gov/feed.rss", 360, PD, "credit ficc_funding", "NA", "credit macro",
       "analysis", deep=True),
    _f("ecb_press", "ECB", "ECB", "Press and speeches", "https://www.ecb.europa.eu/rss/press.html", 60, ATT, "econ_ea", "EMEA", "macro policy", "policy", core=True, broad=True),
    _f("ecb_blog", "ECB", "ECB", "The ECB Blog", "https://www.ecb.europa.eu/rss/blog.html", 180, ATT, "econ_ea", "EMEA", "macro", "analysis", broad=True, deep=True),
    _f("ecb_pub", "ECB", "ECB", "Publications", "https://www.ecb.europa.eu/rss/pub.html", 120, ATT, "econ_ea", "EMEA", "macro", "analysis", broad=True,
       marque_re=r"financial stability review|economic bulletin"),
    _f("ecb_wp", "ECB", "ECB", "Working papers", "https://www.ecb.europa.eu/rss/wppub.html", 360, ATT, "econ_ea", "EMEA", "macro", "paper", broad=True),
    _f("ecb_stat", "ECB", "ECB", "Statistics", "https://www.ecb.europa.eu/rss/statpress.html", 120, ATT, "econ_ea", "EMEA", "data macro", "data", broad=True),
    _f("ssm", "ECB Banking Supervision", "SSM", "Press", "https://www.bankingsupervision.europa.eu/rss/press.html", 120, ATT, "banks gov_finreg", "EMEA", "policy", "policy"),
    _f("bis_wp", "BIS", "BIS", "Working papers", "https://www.bis.org/doclist/wppubls.rss", 360, ATT, "econ", "GLOBAL", "macro", "paper", core=True, broad=True),
    _f("bis_speeches", "BIS", "BIS", "Central bankers' speeches", "https://www.bis.org/doclist/cbspeeches.rss", 120, ATT, "econ", "GLOBAL", "macro", "speech", broad=True),
    _f("bis_qr", "BIS", "BIS", "Quarterly Review", "https://www.bis.org/doclist/quarterlyreviews.rss", 720, ATT, "econ ficc", "GLOBAL", "macro ficc", "analysis", broad=True,
       marque=True, deep=True, max_age_days=200),
    _f("bis_bull", "BIS", "BIS", "Bulletins", "https://www.bis.org/doclist/bisbulletins.rss", 720, ATT, "econ", "GLOBAL", "macro", "analysis", broad=True, deep=True, max_age_days=200),
    _f("bis_press", "BIS", "BIS", "Press releases", "https://www.bis.org/doclist/all_pressrels.rss", 360, ATT, "gov_finreg", "GLOBAL", "policy", "policy", broad=True),
    _f("bis_fsi", "BIS", "BIS", "Financial Stability Institute", "https://www.bis.org/doclist/bis_fsi_publs.rss", 720, ATT, "banks gov_finreg", "GLOBAL", "policy", "paper", broad=True),
    _f("boe_news", "Bank of England", "BOE", "News", "https://www.bankofengland.co.uk/rss/news", 120, ATT, "econ_uk", "EMEA", "macro policy", "policy", broad=True,
       deny=r"appointed|appoints|banknote|museum"),
    _f("boe_pub", "Bank of England", "BOE", "Publications", "https://www.bankofengland.co.uk/rss/publications", 180, ATT, "econ_uk", "EMEA", "macro", "paper", core=True, broad=True,
       marque_re=r"monetary policy report|financial stability report"),
    _f("boe_speeches", "Bank of England", "BOE", "Speeches", "https://www.bankofengland.co.uk/rss/speeches", 180, ATT, "econ_uk", "EMEA", "macro", "speech", broad=True),
    _f("boc_press", "Bank of Canada", "BOC", "Press releases", "https://www.bankofcanada.ca/content_type/press-releases/feed/", 180, ATT, "econ", "NA", "macro policy", "policy", broad=True),
    _f("boc_cal", "Bank of Canada", "BOC", "Scheduled publications", "https://www.bankofcanada.ca/feed/", 720, ATT, "econ", "NA", "macro", "policy", broad=True, events=True),
    _f("rba_bulletin", "Reserve Bank of Australia", "RBA", "Bulletin", "https://www.rba.gov.au/rss/rss-cb-bulletin.xml", 720, ATT, "econ", "APAC", "macro", "analysis", broad=True,
       max_age_days=200),
    _f("boj", "Bank of Japan", "BOJ", "What's new", "https://www.boj.or.jp/en/rss/whatsnew.xml", 120, ATT, "econ_jp", "APAC", "macro data", "data", broad=True,
       deny=r"procurement|recruit|holiday|banknote|application form"),
    _f("snb", "Swiss National Bank", "SNB", "News", "https://www.snb.ch/public/en/rss/news", 180, ATT, "econ", "EMEA", "macro policy", "policy", broad=True),
    _f("rbi", "Reserve Bank of India", "RBI", "Press releases", "https://www.rbi.org.in/pressreleases_rss.xml", 240, ATT, "econ", "APAC", "macro policy", "policy", broad=True,
       deny=r"money market operations|penalty|auction|underwriting|reserve money|weekly statistical|cancel|directions under|extension of directions"),
    _f("bcb_rpm", "Banco Central do Brasil", "BCB", "Relatório de Política Monetária", "https://www.bcb.gov.br/api/feed/sitebcb/sitefeeds/ri", 360, ATT, "econ_br", "BR", "macro",
       "analysis", "pt", "atom", core=True, marque=True, deep=True, max_age_days=400),
    _f("bcb_ref", "Banco Central do Brasil", "BCB", "Relatório de Estabilidade Financeira", "https://www.bcb.gov.br/api/feed/sitebcb/sitefeeds/ref", 720, ATT, "econ_br banks credit", "BR",
       "macro credit", "analysis", "pt", "atom", marque=True, deep=True, max_age_days=400),
    _f("bcb_focus", "Banco Central do Brasil", "BCB", "Focus — Relatório de Mercado", "https://www.bcb.gov.br/api/feed/sitebcb/sitefeeds/focus", 240, ATT, "econ_br", "BR", "data macro",
       "data", "pt", "atom"),
    _f("bcb_notas", "Banco Central do Brasil", "BCB", "Notas à imprensa", "https://www.bcb.gov.br/api/feed/sitebcb/sitefeeds/notasImprensa", 120, ATT, "econ_br", "BR", "macro policy",
       "policy", "pt", "atom", broad=True),
    _f("imf_blog", "IMF", "IMF", "IMF Blog (via Google News)", _gnews("site:imf.org/en/blogs when:30d"), 720, VIA_G, "econ", "GLOBAL", "macro", "analysis", parser="gnews", broad=True),
    _f("wb_news", "World Bank", "WB", "News", "https://search.worldbank.org/api/v2/news?format=json&rows=20&lang_exact=English&os=0", 240,
       "Banco Mundial: CC BY 4.0 com citação / World Bank: CC BY 4.0 with attribution", "econ", "GLOBAL", "macro policy", "policy", parser="wb_json", broad=True),
    _f("voxeu", "CEPR", "VOX", "VoxEU columns", "https://cepr.org/rss/vox-content", 180, ACAD, "econ", "GLOBAL", "macro", "analysis", core=True, broad=True, deep=True),
    _f("nber", "NBER", "NBER", "New working papers", "https://back.nber.org/rss/new.xml", 720, ACAD, "econ", "GLOBAL", "macro", "paper", parser="nber", core=True, broad=True),
    _f("arxiv_qfin", "arXiv", "ARX", "Quantitative finance", "https://export.arxiv.org/api/query?search_query=cat:q-fin.*&sortBy=submittedDate&sortOrder=descending&max_results=50",
       720, "arXiv: metadados CC0 / arXiv: CC0 metadata", "eqs_factors", "GLOBAL", "strategy", "paper", parser="atom", broad=True),
    _f("nep_mac", "NEP / RePEc", "NEP", "Macroeconomics papers", "https://nep.repec.org/rss/nep-mac.rss.xml", 720, ACAD, "econ", "GLOBAL", "macro", "paper", broad=True),
    _f("nep_ban", "NEP / RePEc", "NEP", "Banking papers", "https://nep.repec.org/rss/nep-ban.rss.xml", 720, ACAD, "banks", "GLOBAL", "credit macro", "paper", broad=True),
    _f("nep_ene", "NEP / RePEc", "NEP", "Energy economics papers", "https://nep.repec.org/rss/nep-ene.rss.xml", 720, ACAD, "energy", "GLOBAL", "industry", "paper", group="bnef", cap=25),
    _f("nep_agr", "NEP / RePEc", "NEP", "Agricultural economics papers", "https://nep.repec.org/rss/nep-agr.rss.xml", 720, ACAD, "agri", "GLOBAL", "industry", "paper", broad=True, cap=20),
    _f("nep_fmk", "NEP / RePEc", "NEP", "Financial markets papers", "https://nep.repec.org/rss/nep-fmk.rss.xml", 720, ACAD, "eqs", "GLOBAL", "strategy", "paper", broad=True),
    _f("wto", "WTO", "WTO", "News", "https://www.wto.org/library/rss/latest_news_e.xml", 180, ATT, "econ_trade gov_trade", "GLOBAL", "policy macro", "policy", broad=True),
    # ---- United States: data releases, regulators, litigation, Congress
    _f("bea", "BEA", "BEA", "Data releases", "https://apps.bea.gov/rss/rss.xml", 120, PD, "econ_us", "NA", "data macro", "data", core=True, broad=True),
    _f("census", "US Census Bureau", "CEN", "Economic indicators", "https://www.census.gov/economic-indicators/indicator.xml", 120, PD, "econ_us", "NA", "data macro", "data", broad=True),
    _f("sec_press", "SEC", "SEC", "Press releases", "https://www.sec.gov/news/pressreleases.rss", 60, PD, "gov_finreg", "NA", "policy", "policy", core=True),
    _f("sec_speeches", "SEC", "SEC", "Speeches and statements", "https://www.sec.gov/news/speeches-statements.rss", 180, PD, "gov_finreg", "NA", "policy", "speech"),
    _f("sec_lit", "SEC", "SEC", "Litigation releases", "https://www.sec.gov/enforcement-litigation/litigation-releases/rss", 120, PD, "gov_lit", "NA", "policy", "policy"),
    _f("ftc", "FTC", "FTC", "Press releases", "https://www.ftc.gov/feeds/press-release.xml", 120, PD, "gov_antitrust", "NA", "policy", "policy", broad=True),
    _f("doj", "US Department of Justice", "DOJ", "Press releases", "https://www.justice.gov/news/rss?type=press_release&m=1", 120, PD, "gov_lit", "NA", "policy", "policy",
       allow=r"antitrust|merger|tariff|sanction|\bbanks?\b|securit|crypto|price.?fix|cartel|monopol|export control|medicare|medicaid|corrupt|fcpa|huawei|compan(y|ies)\b|corporation|pharma|\binc\b|\bllc\b",
       broad=True),
    _f("cftc", "CFTC", "CFTC", "Press releases", "https://www.cftc.gov/RSS/RSSGP/rssgp.xml", 180, PD, "gov_finreg ficc_commodities", "NA", "policy", "policy"),
    _f("cfpb", "CFPB", "CFPB", "Newsroom", "https://www.consumerfinance.gov/about-us/newsroom/feed/", 180, PD, "consumer_fin gov_finreg", "NA", "policy", "policy"),
    _f("occ", "OCC", "OCC", "News", "https://www.occ.gov/rss/occ_news.xml", 180, PD, "banks gov_finreg", "NA", "policy", "policy"),
    _f("fdic", "FDIC", "FDIC", "Press releases", "https://public.govdelivery.com/topics/USFDIC_26/feed.rss", 180, PD, "banks gov_finreg", "NA", "policy", "policy"),
    _f("cbo", "CBO", "CBO", "Publications", "https://www.cbo.gov/publications/all/rss.xml", 180, PD, "econ_fiscal", "NA", "macro policy", "analysis", broad=True,
       deny=r"^(H\.R\.|S\. ?\d|H\.J|S\.J|H\.Con)"),
    _f("gao", "GAO", "GAO", "Reports", "https://www.gao.gov/rss/reports.xml", 360, PD, "gov", "NA", "policy", "analysis", broad=True),
    _f("crs", "Congressional Research Service", "CRS", "Reports (EveryCRSReport)", "https://www.everycrsreport.com/rss.xml", 360, PD, "gov", "NA", "policy", "analysis", broad=True),
    _f("taxfound", "Tax Foundation", "TAX", "Research and analysis", "https://taxfoundation.org/feed/", 360, TRADE, "gov_tax", "NA", "policy", "analysis"),
    _f("fedreg", "Federal Register", "FR", "Significant final rules",
       "https://www.federalregister.gov/api/v1/documents.json?per_page=40&order=newest&conditions%5Btype%5D%5B%5D=RULE&conditions%5Bsignificant%5D=1"
       "&fields%5B%5D=title&fields%5B%5D=abstract&fields%5B%5D=publication_date&fields%5B%5D=html_url&fields%5B%5D=pdf_url&fields%5B%5D=agencies&fields%5B%5D=document_number",
       240, PD, "gov", "NA", "policy", "policy", parser="fedreg_json", broad=True),
    _f("eu_press", "European Commission", "EC", "Press corner", "https://ec.europa.eu/commission/presscorner/api/rss?language=en", 180, ATT, "gov", "EMEA", "policy", "policy", broad=True,
       deny=r"^(speech by|remarks by|daily news)"),
    _f("esma", "ESMA", "ESMA", "News", "https://www.esma.europa.eu/rss.xml", 360, ATT, "gov_finreg", "EMEA", "policy", "policy"),
    _f("hls", "Harvard Law Forum", "HLS", "Corporate governance", "https://corpgov.law.harvard.edu/feed/", 180, TRADE, "esg_governance", "NA", "esg policy", "analysis", deep=True),
    # ---- Brazil
    _f("ipea_cc", "Ipea", "IPEA", "Carta de Conjuntura", "https://www.ipea.gov.br/cartadeconjuntura/index.php/feed/", 240, ATT, "econ_br", "BR", "macro", "analysis", "pt",
       core=True, deep=True),
    _f("ifi", "IFI — Senado Federal", "IFI", "Publicações", "https://www12.senado.leg.br/ifi/RSS", 360, ATT, "econ_fiscal econ_br", "BR", "macro policy", "analysis", "pt"),
    _f("camara_eco", "Câmara dos Deputados", "CAM", "Economia", "https://www.camara.leg.br/noticias/rss/dinamico/ECONOMIA", 180, ATT, "gov econ_br", "BR", "policy", "policy", "pt", broad=True),
    _gov("anp", "ANP", "ANP", "ogc", "policy industry"),
    _gov("fazenda", "Ministério da Fazenda", "FAZ", "econ_fiscal econ_br", "policy macro"),
    _gov("agricultura", "Ministério da Agricultura", "MAPA", "agri", "policy industry"),
    _gov("cade", "CADE", "CADE", "gov_antitrust", "policy"),
    _gov("conab", "Conab", "CNB", "agri", "data industry"),
    _gov("antt", "ANTT", "ANTT", "transport infra", "policy industry"),
    _gov("mdic", "MDIC", "MDIC", "econ_trade econ_br", "policy macro"),
    _f("ibge", "IBGE", "IBGE", "Releases (do feed NEWS do app)", "local:news_item/ibge", 30,
       "API pública do IBGE; reprodução com citação da fonte / IBGE public API; cite the source",
       "econ_br", "BR", "data macro", "data", "pt", "local", core=True, broad=True),
    # ---- energy transition (BNEF)
    _f("eia_tie", "EIA", "EIA", "Today in Energy", "https://www.eia.gov/rss/todayinenergy.xml", 120, PD, "energy", "NA", "industry data", "analysis", core=True, group="bnef", deep=True),
    _f("eia_press", "EIA", "EIA", "Press releases", "https://www.eia.gov/rss/press_rss.xml", 120, PD, "energy", "NA", "industry data", "data", group="bnef",
       marque_re=r"short.term energy outlook|annual energy outlook|forecast"),
    _f("bnef", "BloombergNEF (public insights)", "NEF", "Insights (public posts)", "https://about.bnef.com/insights/feed/", 180,
       "Posts públicos da BNEF: só título, link e lead / BNEF public posts: title, link and lead only", "renew", "GLOBAL", "industry", "analysis", group="bnef", core=True,
       deny=r"webinar|summit|agenda"),
    _f("iea_news", "IEA", "IEA", "News and reports (via Google News)", _gnews("site:iea.org when:30d"), 360, VIA_G, "energy", "GLOBAL", "industry", "analysis", parser="gnews", group="bnef",
       marque_re=r"^(world energy outlook \d{4}|oil market report.{0,30}|electricity \d{4}|global ev outlook \d{4}|renewables \d{4})$"),
    _f("doe", "US Department of Energy", "DOE", "News", "https://www.energy.gov/rss/energygov/2193718", 180, PD, "energy", "NA", "policy industry", "policy", group="bnef"),
    _f("pvmag", "pv magazine", "PVM", "Global", "https://www.pv-magazine.com/feed/", 60, TRADE, "solar", "GLOBAL", "industry", "news", group="bnef", core=True),
    _f("pvmag_br", "pv magazine Brasil", "PVB", "Brasil", "https://www.pv-magazine-brasil.com/feed/", 60, TRADE, "solar", "BR", "industry", "news", "pt", group="bnef"),
    _dive("utilitydive", "Utility Dive", "electric grid", group="bnef", core=True),
    _f("canary", "Canary Media", "CAN", "Articles", "https://www.canarymedia.com/rss.rss", 120, TRADE, "renew", "NA", "industry", "news", group="bnef"),
    _f("cleantechnica", "CleanTechnica", "CLT", "Articles", "https://cleantechnica.com/feed/", 120, TRADE, "", "GLOBAL", "industry", "news", group="bnef",
       deny=r"opinion|musk|podcast"),
    _f("carbonbrief", "Carbon Brief", "CB", "Articles", "https://www.carbonbrief.org/feed/", 120, "CC BY-NC-ND 4.0: título, link e lead / title, link and lead", "carbon", "GLOBAL",
       "industry esg", "analysis", group="bnef", core=True, deep=True, deny=r"^CB live"),
    _f("electrek", "Electrek", "ELK", "Articles", "https://electrek.co/feed/", 60, TRADE, "ev", "GLOBAL", "industry", "news", group="bnef",
       deny=r"\bdeals?\b|\$\d+ off|\bsale\b|podcast|e-bike|black friday"),
    _f("windeurope", "WindEurope", "WEU", "Newsroom", "https://windeurope.org/feed/", 360, TRADE, "wind", "EMEA", "industry", "news", group="bnef"),
    _f("wnn", "World Nuclear News", "WNN", "News", "https://www.world-nuclear-news.org/rss", 120, TRADE, "nuclear", "GLOBAL", "industry", "news", group="bnef"),
    _f("rtoinsider", "RTO Insider", "RTO", "News", "https://www.rtoinsider.com/feed/", 120, TRADE, "electric grid", "NA", "industry policy", "news", group="bnef"),
    _f("gridstatus", "Grid Status", "GRD", "Blog", "https://blog.gridstatus.io/rss/", 720, TRADE, "grid electric", "NA", "industry", "analysis", group="bnef", deep=True),
    _f("isone", "ISO New England", "ISO", "ISO Newswire", "https://isonewswire.com/feed/", 360, TRADE, "grid electric", "NA", "industry data", "news", group="bnef"),
    _f("heatmap", "Heatmap", "HEAT", "Articles", "https://heatmap.news/feeds/feed.rss", 120, TRADE, "renew", "NA", "industry policy", "news", group="bnef"),
    _f("latitude", "Latitude Media", "LAT", "Articles", "https://www.latitudemedia.com/feed/", 180, TRADE, "grid renew", "NA", "industry", "news", group="bnef", deny=r"webinar|podcast"),
    _f("carboncredits", "CarbonCredits.com", "CCR", "Articles", "https://carboncredits.com/feed/", 180, TRADE, "carbon", "GLOBAL", "industry", "news", group="bnef",
       allow=r"carbon|emission|climate|\bETS\b|net.zero|hydrogen|batter|lithium|nuclear|uranium|solar|renewable|\bEVs?\b", deny=r"stock to|shares soar|best .* stocks"),
    _f("fuelcells", "Fuel Cells Works", "FCW", "News", "https://fuelcellsworks.com/feed", 180, TRADE, "hydrogen", "GLOBAL", "industry", "news", group="bnef"),
    _f("abeeolica", "ABEEólica", "ABE", "Notícias", "https://abeeolica.org.br/feed/", 360, TRADE, "wind", "BR", "industry", "news", "pt", group="bnef"),
    _f("absolar", "ABSOLAR", "ABS", "Notícias", "https://www.absolar.org.br/feed/", 360, TRADE, "solar", "BR", "industry", "news", "pt", group="bnef"),
    _f("megawhat", "MegaWhat", "MWH", "Notícias", "https://megawhat.uol.com.br/feed/", 60, TRADE, "electric grid", "BR", "industry", "news", "pt", group="bnef", core=True),
    _f("eixos", "eixos", "EIX", "Notícias", "https://eixos.com.br/feed/", 60, TRADE, "energy", "BR", "industry policy", "news", "pt", group="bnef", core=True),
    _f("owid", "Our World in Data", "OWID", "Articles and data updates", "https://ourworldindata.org/atom.xml", 720, "CC BY 4.0", "esg", "GLOBAL", "data", "analysis", parser="atom", broad=True),
    _f("cpi", "Climate Policy Initiative", "CPI", "Publications", "https://climatepolicyinitiative.org/feed/", 720, TRADE, "carbon", "GLOBAL", "esg policy", "analysis", group="bnef"),
    # ---- oil and gas
    _f("oilprice", "OilPrice.com", "OIL", "Articles", "https://oilprice.com/rss/main", 60, TRADE, "ogc", "GLOBAL", "industry ficc", "news", core=True),
    # ---- communications and media
    _f("lightreading", "Light Reading", "LR", "News", "https://www.lightreading.com/rss.xml", 120, TRADE, "telecom", "GLOBAL", "industry", "news"),
    _f("fierce_net", "Fierce Network", "FN", "News", "https://www.fierce-network.com/rss/xml", 120, TRADE, "telecom", "NA", "industry", "news"),
    _f("teletime", "Teletime", "TLT", "Notícias", "https://teletime.com.br/feed/", 120, TRADE, "telecom", "BR", "industry policy", "news", "pt", core=True),
    _f("telesintese", "Tele.Síntese", "TLS", "Notícias", "https://telesintese.com.br/feed/", 120, TRADE, "telecom", "BR", "industry policy", "news", "pt"),
    _f("gsma", "GSMA", "GSMA", "Newsroom", "https://www.gsma.com/newsroom/feed/", 360, TRADE, "telecom", "GLOBAL", "industry", "news"),
    # ---- consumer
    _dive("retaildive", "Retail Dive", "ecommerce_retail", core=True),
    _dive("grocerydive", "Grocery Dive", "food_retail_drug"),
    _dive("fooddive", "Food Dive", "food"),
    _f("mercadoeconsumo", "Mercado&Consumo", "M&C", "Notícias", "https://mercadoeconsumo.com.br/feed/", 120, TRADE, "ecommerce_retail", "BR", "industry", "news", "pt"),
    _f("abpa", "ABPA", "ABPA", "Notícias", "https://abpa-br.org/feed/", 720, TRADE, "protein", "BR", "industry data", "news", "pt"),
    _f("farmdoc", "farmdoc daily (Univ. of Illinois)", "FDD", "Articles", "https://farmdocdaily.illinois.edu/feed", 360, TRADE, "agri", "NA", "industry", "analysis", core=True),
    _f("canalrural", "Canal Rural", "CR", "Notícias", "https://www.canalrural.com.br/feed/", 120, TRADE, "agri", "BR", "industry", "news", "pt",
       allow=r"\bsoja|\bmilho|\bboi\b|carne|arroba|\bcaf[eé]|a[cç][uú]car|algod[aã]o|\bsafra|exporta|fertiliz|\btrigo|\bfrango|su[ií]n|etanol|biodiesel|agroneg[oó]cio|cr[eé]dito rural"),
    _f("fao", "FAO", "FAO", "Newsroom", "https://www.fao.org/feeds/fao-newsroom-rss", 360, ATT, "agri", "GLOBAL", "industry data", "news",
       allow=r"price|crop|cereal|market|trade|drought|harvest|production|fertili|livestock|meat|grain|outlook"),
    _f("usda", "USDA", "USDA", "Press releases", "https://www.usda.gov/rss/latest-releases.xml", 360, PD, "agri", "NA", "policy industry", "policy",
       allow=r"\bcrop|\btrade\b|export|\bfarm|\bbeef|cattle|grain|\bcorn\b|\bsoy|wheat|dairy|disease|avian|screwworm|tariff|biofuel|price|market"),
    # ---- autos
    _f("insideevs", "InsideEVs", "IEV", "News", "https://insideevs.com/rss/news/all/", 180, TRADE, "ev autos", "GLOBAL", "industry", "news", group="bnef", deny=r"how to|\bdeals?\b"),
    _f("electrive", "electrive.com", "ELV", "News", "https://www.electrive.com/feed/", 120, TRADE, "ev autos", "EMEA", "industry", "news", group="bnef"),
    # ---- financials
    _dive("bankingdive", "Banking Dive", "banks", core=True),
    _dive("paymentsdive", "Payments Dive", "payments"),
    _f("insjournal", "Insurance Journal", "INSJ", "News", "https://www.insurancejournal.com/rss/news/", 120, TRADE, "insurance", "NA", "industry", "news"),
    # ---- health care
    _f("fda_press", "FDA", "FDA", "Press announcements",
       "https://www.fda.gov/about-fda/contact-fda/stay-informed/rss-feeds/press-releases/rss.xml", 120, PD, "pharma gov_health", "NA", "policy industry", "policy", core=True),
    _f("cms", "CMS", "CMS", "Newsroom", "https://www.cms.gov/newsroom/rss-feeds", 240, PD, "managed_care gov_health", "NA", "policy", "policy"),
    _f("ema", "EMA", "EMA", "News", "https://www.ema.europa.eu/en/news.xml", 360, ATT, "pharma gov_health", "EMEA", "policy", "policy"),
    _f("stat", "STAT", "STAT", "News", "https://www.statnews.com/feed/", 120, TRADE, "hc", "NA", "industry", "news"),
    _f("kff", "KFF", "KFF", "Research and analysis", "https://www.kff.org/feed/", 360, TRADE, "managed_care gov_health", "NA", "policy", "analysis"),
    _dive("biopharmadive", "BioPharma Dive", "biotech pharma"),
    _dive("healthcaredive", "Healthcare Dive", "providers managed_care"),
    _dive("medtechdive", "MedTech Dive", "medtech"),
    # ---- industrials
    _dive("manufacturingdive", "Manufacturing Dive", "machinery"),
    _dive("constructiondive", "Construction Dive", "enc"),
    _dive("truckingdive", "Trucking Dive", "trucking"),
    _dive("supplychaindive", "Supply Chain Dive", "transport"),
    _dive("wastedive", "Waste Dive", "waste"),
    _dive("packagingdive", "Packaging Dive", "paper"),
    _f("gcaptain", "gCaptain", "GCP", "News", "https://gcaptain.com/feed/", 120, TRADE, "shipping", "GLOBAL", "industry", "news", deny=r"press release|built to last"),
    _f("splash247", "Splash247", "SPL", "News", "https://splash247.com/feed/", 120, TRADE, "shipping", "GLOBAL", "industry", "news"),
    # ---- materials
    _f("worldsteel", "World Steel Association", "WSA", "Data releases", "https://worldsteel.org/feed/", 360, TRADE, "steel", "GLOBAL", "data industry", "data", core=True,
       marque_re=r"crude steel production|short range outlook"),
    _f("gmk", "GMK Center", "GMK", "News", "https://gmk.center/en/feed/", 180, TRADE, "steel", "EMEA", "industry", "news"),
    # ---- real estate
    _f("nahb", "NAHB", "NAHB", "Eye on Housing", "https://eyeonhousing.org/feed/", 180, TRADE, "homebuilders re", "NA", "industry data", "analysis", core=True, deep=True),
    _f("calcrisk", "Calculated Risk", "CRK", "Newsletter", "https://calculatedrisk.substack.com/feed", 240, TRADE, "re homebuilders", "NA", "industry data", "analysis"),
    _dive("multifamilydive", "Multifamily Dive", "us_reit"),
    # ---- technology
    _f("semieng", "Semiconductor Engineering", "SEM", "Articles", "https://semiengineering.com/feed/", 180, TRADE, "semis semicap", "GLOBAL", "industry", "news", core=True, deny=r"^(blog review|chip industry week|research bits)"),
    _f("semiwiki", "SemiWiki", "SWK", "Articles", "https://semiwiki.com/feed/", 360, TRADE, "semis", "GLOBAL", "industry", "news", deny=r"interview with|webinar"),
    _f("eetimes", "EE Times", "EET", "Articles", "https://www.eetimes.com/feed/", 180, TRADE, "semis hardware", "GLOBAL", "industry", "news"),
    _dive("cybersecuritydive", "Cybersecurity Dive", "cyber"),
    # ---- equity strategy
    _f("damodaran", "Aswath Damodaran", "DAM", "Musings on Markets", "https://aswathdamodaran.blogspot.com/feeds/posts/default", 720, ACAD, "eqs_valuation", "GLOBAL", "strategy", "analysis",
       parser="atom", deep=True, max_age_days=200),
    _f("alphaarch", "Alpha Architect", "AA", "Research", "https://alphaarchitect.com/feed/", 720, TRADE, "eqs_factors", "GLOBAL", "strategy", "analysis"),
    _f("quantpedia", "Quantpedia", "QP", "Blog", "https://quantpedia.com/feed/", 720, TRADE, "eqs_factors", "GLOBAL", "strategy", "analysis",
       deny=r"black friday|\bdeal\b|discount|contest|update in|newsletter"),
    _f("advisorp", "Advisor Perspectives", "AP", "Market commentaries", "https://www.advisorperspectives.com/commentaries.rss", 180, TRADE, "eqs", "GLOBAL", "strategy macro", "analysis", broad=True),
    _dive("cfodive", "CFO Dive", "eqs_earnings", coverages="strategy"),
    # ---- ESG
    _f("esgtoday", "ESG Today", "ESGT", "News", "https://www.esgtoday.com/feed/", 180, TRADE, "esg", "GLOBAL", "esg", "news"),
    _dive("esgdive", "ESG Dive", "esg", coverages="esg"),
]
FEED_BY_ID = {f["id"]: f for f in FEEDS}
CORE = [f["id"] for f in FEEDS if f["core"]]
# Publishers with no usable public feed, shown by the directory so a gap is explained: (name, reason pt, reason en).
NO_FEED = [
    ("FGV IBRE", "sem feed público (o podcast funciona)", "no public feed (its podcast works)"),
    ("OECD", "RSS recusado (403)", "RSS refused (403)"),
    ("IRENA", "RSS recusado (403)", "RSS refused (403)"),
    ("Ember", "feed vazio; os dados da Ember chegam pela OWID (BNEF)", "empty feed; Ember data come through OWID (BNEF)"),
    ("EPE / CCEE / ONS", "sem feed; os dados estão em BNEF", "no feed; the data are in BNEF"),
    ("Moody's / S&P / Fitch", "sem feed gratuito de relatórios", "no free feed of reports"),
    ("Nareit, IEEFA, RMI", "feeds congelados", "frozen feeds"),
    ("CEPEA, UNICA, CNI, BNDES, ABRAINC, IBP", "sem feed utilizável", "no usable feed"),
]


# ------------------------------------------------------------------ text and dates

_TAG_RX: dict[str, re.Pattern] = {}


def _tag(xml: str, name: str) -> str | None:
    """Raw content of the first <name> element (CDATA aware: a closing tag inside CDATA does not end it)."""
    rx = _TAG_RX.get(name)
    if rx is None:
        rx = _TAG_RX[name] = re.compile(rf"<{re.escape(name)}(?:\s[^>]*)?>((?:<!\[CDATA\[[\s\S]*?\]\]>|[^<]|<(?!/?{re.escape(name)}[\s>])(?!!\[CDATA\[))*)</{re.escape(name)}>", re.I)
    m = rx.search(xml)
    return m.group(1) if m else None


def text_of(xml: str, *names: str) -> str:
    """First non-empty of the named tags as plain text (entities and markup removed)."""
    for n in names:
        raw = _tag(xml, n)
        if raw:
            raw = re.sub(r"<!\[CDATA\[([\s\S]*?)\]\]>", r"\1", raw[:60_000])
            raw = re.sub(r"<(img|figure|figcaption|source|picture|script|style)\b(?:[^>\"']|\"[^\"]*\"|'[^']*')*>", " ", raw, flags=re.I)
            t = newsfeed.plain_text(raw)
            if "&" in t:  # double-escaped titles (&amp;#8217;)
                t = re.sub(r"\s+", " ", html.unescape(t)).strip()
            if t:
                return t
    return ""


_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
_US_ZONES = {"EST": -5, "EDT": -4, "ET": -5, "CST": -6, "CDT": -5, "MST": -7, "MDT": -6, "PST": -8, "PDT": -7, "BRT": -3, "CET": 1, "CEST": 2, "BST": 1, "JST": 9, "IST": 5.5}


def parse_date(raw: str) -> datetime | None:
    """Date of a feed item, aware UTC. Understands RFC 822 (double blanks, named zones), ISO, 'Mon, 11/23/2026 - 16:33'
    (CMS), 'Nov 24, 2026 5:59pm' (Fierce), 'November 24, 2026 20:49:24' (Tax Foundation), '2026/11/24 19:29:30 GMT-3'."""
    s = re.sub(r"\s+", " ", html.unescape(raw or "")).strip()
    if not s:
        return None
    tz = timezone.utc
    try:
        m = re.match(r"(\d{4})[-/](\d{2})[-/](\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?)?\s*(Z|GMT ?[+-]\d{1,2}|[+-]\d{2}:?\d{2})?", s)
        if m:
            y, mo, d, h, mi, se, z = m.groups()
            if z and z != "Z":
                zz = re.match(r"(?:GMT ?)?([+-])(\d{1,2}):?(\d{2})?", z)
                tz = timezone((1 if zz[1] == "+" else -1) * timedelta(hours=int(zz[2]), minutes=int(zz[3] or 0)))
            return datetime(int(y), int(mo), int(d), int(h or 0), int(mi or 0), int(se or 0), tzinfo=tz).astimezone(timezone.utc)
        m = re.match(r"(?:\w{3}, )?(\d{1,2})/(\d{1,2})/(\d{4})(?: -)?(?: (\d{1,2}):(\d{2}))?", s)
        if m:
            return datetime(int(m[3]), int(m[1]), int(m[2]), int(m[4] or 0), int(m[5] or 0), tzinfo=timezone(timedelta(hours=-5))).astimezone(timezone.utc)
        m = re.match(r"([A-Za-z]{3,9})\.? (\d{1,2}),? (\d{4})(?:,? (\d{1,2}):(\d{2})(?::(\d{2}))? ?(am|pm)?)?", s, re.I)
        if m and m[1][:3].lower() in _MONTHS:
            h = int(m[4] or 0)
            if m[7]:
                h = h % 12 + (12 if m[7].lower() == "pm" else 0)
            return datetime(int(m[3]), _MONTHS[m[1][:3].lower()], int(m[2]), h, int(m[5] or 0), int(m[6] or 0),
                            tzinfo=timezone(timedelta(hours=-5)) if m[4] else timezone.utc).astimezone(timezone.utc)
        z = re.search(r"\b([A-Z]{2,4})$", s)
        if z and z[1] in _US_ZONES:
            s, tz = s[:z.start()].strip(), timezone(timedelta(hours=_US_ZONES[z[1]]))
        dt = parsedate_to_datetime(s)
    except (ValueError, TypeError, IndexError):
        return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=tz)).astimezone(timezone.utc)


def iso(dt: datetime | None) -> str | None:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z") if dt else None


_UTM = re.compile(r"^(utm_|mc_|fbclid|gclid|cmpid|source$|ref$|ncid)", re.I)


def canonical(url: str) -> str:
    """The link without tracking parameters and fragment, https, no trailing slash; "" when it is not a web link."""
    try:
        p = urllib.parse.urlsplit(html.unescape((url or "").strip()))
    except ValueError:
        return ""
    if p.scheme not in ("http", "https") or not p.netloc:
        return ""
    qs = [(k, v) for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=True) if not _UTM.match(k)]
    return urllib.parse.urlunsplit(("https", p.netloc.lower(), p.path.rstrip("/") or "/", urllib.parse.urlencode(qs), ""))


def item_key(url: str) -> str:
    return hashlib.sha1(canonical(url).encode()).hexdigest()[:20]


_NAME_SPLIT = re.compile(r"\s*(?:;|,|\||\s(?:and|e|&)\s)\s*")
_NOT_AUTHOR = re.compile(r"@|https?:|\b(newswire|releases|office|department|staff|team|desk|reda[cç][aã]o|assessoria|comunica[cç][aã]o|press|news)\b"
                         r"|^(admin|editor|guest|author|unknown|by)\b", re.I)


def authors_of(raw: list[str], publisher: str) -> list[str]:
    """People named by the feed (dc:creator, author); desks, e-mails and the publisher itself are dropped."""
    out: list[str] = []
    for s in raw:
        s = re.sub(r"^\s*(by|por)\s+", "", s or "", flags=re.I)
        m = re.match(r"\S+@\S+\s*\((.+)\)$", s)  # RSS <author>mail (Name)</author>
        s = m[1] if m else s
        lf = re.fullmatch(r"([^\s,]+), ([^,]+)", s.strip())  # "Brown, Lucy Yasmin"
        for a in [f"{lf[2]} {lf[1]}"] if lf else _NAME_SPLIT.split(s):
            a = re.sub(r"^(and|e) ", "", re.sub(r"\s+", " ", a).strip(" .-"))
            if not (3 <= len(a) <= 60) or " " not in a or re.search(r"\d", a) or _NOT_AUTHOR.search(a) or a.lower() in publisher.lower():
                continue
            if a not in out:
                out.append(a)
    return out[:12]


def doc_kind(url: str, enclosure_type: str = "") -> str | None:
    path = urllib.parse.urlsplit(url).path.lower()
    if path.endswith(".pdf") or "application/pdf" in enclosure_type:
        return "pdf"
    if enclosure_type.startswith("audio/") or path.endswith((".mp3", ".m4a")):
        return "audio"
    if path.endswith((".csv", ".xlsx", ".xls", ".zip")):
        return "data"
    return None


_IMG_ATTR = re.compile(r'\b(url|src|href|type|medium|width|height)\s*=\s*("([^"]*)"|\'([^\']*)\')', re.I)


def _attrs(tag: str) -> dict[str, str]:
    return {m[1].lower(): html.unescape(m[3] if m[3] is not None else m[4] or "").strip() for m in _IMG_ATTR.finditer(tag)}


def _https(u: str | None) -> str | None:
    u = (u or "").strip()
    if u.startswith("//"):
        u = "https:" + u
    if not re.match(r"https://[^\s/]+\.[^\s/]+/", u) or len(u) > 1000 or re.search(r"[\s<>\"']", u):
        return None
    return u


def image_of(item: str) -> str | None:
    """The picture the feed gives for an item (never the article's page): the widest <media:content> image, then
    <media:thumbnail>, an <enclosure> of type image/*, and the first <img src> of the description or content:encoded.
    https only; None when the item has no picture."""
    try:
        best, width = None, -1
        for tag in re.findall(r"<media:content\b[^>]*>", item, re.I):
            a = _attrs(tag)
            u = _https(a.get("url"))
            is_img = a.get("medium", "").lower() == "image" or a.get("type", "").lower().startswith("image/") \
                or (not a.get("medium") and not a.get("type") and re.search(r"\.(jpe?g|png|webp|gif)(\?|$)", u or "", re.I))
            if u and is_img:
                w = int(a["width"]) if a.get("width", "").isdigit() else 0
                if w > width:
                    best, width = u, w
        if best:
            return best
        for tag in re.findall(r"<media:thumbnail\b[^>]*>", item, re.I):
            if u := _https(_attrs(tag).get("url")):
                return u
        for tag in re.findall(r"<enclosure\b[^>]*>", item, re.I):
            a = _attrs(tag)
            if a.get("type", "").lower().startswith("image/") and (u := _https(a.get("url"))):
                return u
        for name in ("description", "content:encoded", "summary", "content"):
            raw = _tag(item, name)
            if not raw:
                continue
            raw = html.unescape(re.sub(r"<!\[CDATA\[([\s\S]*?)\]\]>", r"\1", raw[:60_000]))
            for tag in re.findall(r"<img\b[^>]*>", raw, re.I):
                a = _attrs(tag)
                if a.get("width") in ("0", "1") or a.get("height") in ("0", "1"):  # tracking pixels
                    continue
                if u := _https(a.get("src")):
                    return u
    except (ValueError, TypeError, re.error):
        return None
    return None


# ------------------------------------------------------------------ parsers (pure)

_TITLE_FIX = {"snb": (re.compile(r"^\d{4}-\d{2}-\d{2}\s*-\s*[^-]{4,40}-\s*"), ""), "bcb_rpm": (re.compile(r"^(BC - )?RPM:"), "Relatório de Política Monetária:"),
              "bcb_ref": (re.compile(r"^(BC - )?REF:"), "Relatório de Estabilidade Financeira:")}


def _row(feed: dict, title: str, url: str, summary: str, raw_date: str, authors: list[str], cats: list[str] | None = None,
         doc: str | None = None, media: str | None = None, now: datetime | None = None, image: str | None = None) -> dict | None:
    url = canonical(urllib.parse.urljoin(feed["url"], (url or "").strip()) if url else "")
    title = re.sub(r"\s+", " ", title or "").strip()
    if feed["id"] in _TITLE_FIX:
        rx, sub = _TITLE_FIX[feed["id"]]
        title = rx.sub(sub, title)
    if len(title) < 4 or not url:
        return None
    now = now or datetime.now(timezone.utc)
    dt = parse_date(raw_date)
    future = bool(dt and dt > now + FUTURE_SLACK)
    if future and not feed["events"]:  # a wrong date, not a calendar feed
        return None
    if dt and not future and now - dt > timedelta(days=feed["max_age_days"]):
        return None
    if feed["deny"] and feed["deny"].search(title):
        return None
    if feed["allow"] and not feed["allow"].search(f"{title} {summary or ''}"):
        return None
    summary = re.sub(r"\s*(The post|O post) .{0,300}(appeared first on|apareceu primeiro em) .*$", "", summary or "", flags=re.I)
    summary = re.sub(r"\s*\[(…|\.\.\.)\]\s*$", "…", summary).strip()
    if summary.lower() == title.lower():
        summary = ""
    return {"key": item_key(url), "feed": feed["id"], "kind": feed["kind"], "title": title[:300], "url": url, "summary": newsfeed.lead(summary),
            "authors": authors, "published_at": iso(dt), "lang": feed["lang"], "doc": doc or doc_kind(url), "media": media, "image": _https(image), "future": future,
            "cats": [c for c in (cats or []) if c][:8]}


def parse_rss(feed: dict, xml: str, now: datetime | None = None) -> list[dict]:
    """RSS 2.0 and RDF / RSS 1.0 (also with <rss:item> prefixes, as NEP writes it)."""
    rows = []
    xml = re.sub(r"<(/?)rss:(item|title|link|description)\b", r"<\1\2", xml)
    for it in re.split(r"<item[\s>]", xml)[1:]:
        it = it.split("</item>")[0]
        guid = text_of(it, "guid")
        link = text_of(it, "link") or (guid if re.match(r"(https?:)?/", guid) else "")
        anchor = re.search(r'<a\b[^>]*\bhref="([^"]+)"', _tag(it, "title") or "")  # Drupal feeds: the title is a link (CMS's own <link> is broken)
        if anchor and ("%3Ca" in link or not link):
            link = html.unescape(anchor[1])
        raw_auth = [newsfeed.plain_text(a) for a in re.findall(r"<(?:dc:creator|author)[^>]*>([\s\S]*?)</(?:dc:creator|author)>", it)][:8]
        cats = [newsfeed.plain_text(c) for c in re.findall(r"<category[^>]*>([\s\S]*?)</category>", it)][:8]
        media = doc = None
        m = re.search(r"<enclosure\b[^>]*>", it)
        if m:
            u, t = re.search(r'url="([^"]+)"', m[0]), re.search(r'type="([^"]+)"', m[0])
            k = doc_kind(html.unescape(u[1]), (t[1] if t else "").lower()) if u else None
            if k:
                doc, media = k, html.unescape(u[1])
        r = _row(feed, text_of(it, "title"), link, text_of(it, "description", "content:encoded", "summary"),
                 text_of(it, "pubDate", "dc:date", "date", "a10:updated", "published"),
                 authors_of(raw_auth, feed["publisher"]), cats, doc, media if media and media.startswith("https://") else None, now=now, image=image_of(it))
        if r:
            rows.append(r)
    return rows


def parse_atom(feed: dict, xml: str, now: datetime | None = None) -> list[dict]:
    rows = []
    for e in re.split(r"<entry[\s>]", xml)[1:]:
        e = e.split("</entry>")[0]
        href, first, pdf = "", "", None
        for ln in re.findall(r"<link\b[^>]*>", e):
            u, rel, typ = (re.search(rf'\b{a}=["\']([^"\']+)', ln) for a in ("href", "rel", "type"))
            if not u:
                continue
            first = first or html.unescape(u[1])
            if typ and "pdf" in typ[1]:
                pdf = html.unescape(u[1]).replace("http://", "https://", 1)
            elif not rel or rel[1] == "alternate":
                href = href or html.unescape(u[1])
        raw_auth = [newsfeed.plain_text(a) for a in re.findall(r"<author[^>]*>[\s\S]*?<name>([\s\S]*?)</name>", e)][:8]
        title = text_of(e, "title")
        if feed["id"] in ("bcb_focus", "bcb_notas"):
            title = re.sub(r"^BC - ", "", title)
        r = _row(feed, title, href or first or text_of(e, "id"), text_of(e, "summary", "content"), text_of(e, "published", "updated"),
                 authors_of(raw_auth, feed["publisher"]), doc="pdf" if pdf else None, media=pdf, now=now, image=image_of(e))
        if r:
            rows.append(r)
    return rows


def parse_nber(feed: dict, xml: str, now: datetime | None = None) -> list[dict]:
    """NBER: no dates; the authors come in the title after ' -- by '."""
    rows = []
    for r in parse_rss(feed, xml, now):
        t, _, by = r["title"].partition(" -- by ")
        rows.append({**r, "title": t.strip(), "authors": authors_of([by], "NBER") if by else r["authors"]})
    return rows


def parse_gnews(feed: dict, xml: str, now: datetime | None = None) -> list[dict]:
    rows, seen = [], set()
    for it in re.split(r"<item[\s>]", xml)[1:]:
        title, src = text_of(it, "title"), text_of(it, "source")
        if src and title.endswith(f" - {src}"):
            title = title[: -len(src) - 3]
        if len(title) < 16 or title.lower() in seen:  # section pages ("News", "Oil"), or the same page under two links
            continue
        seen.add(title.lower())
        r = _row(feed, title, text_of(it, "link"), "", text_of(it, "pubDate"), [], now=now)
        if r:
            rows.append(r)
    return rows


_GOVBR_PDF = re.compile(r"boletim|relat[oó]rio[ -](mensal|trimestral|semestral|anual|de mercado)|panorama|nota t[eé]cnica|conjuntura|resenha|levantamento|s[ií]ntese[ -](de )?pre[cç]os", re.I)
_GOVBR_FILE = re.compile(r"\.(png|jpe?g|gif|csv|xlsx?|zip|docx?|pdf|mp4|json|odt|pptx?)(/view)?$", re.I)


def parse_govbr(feed: dict, xml: str, now: datetime | None = None) -> list[dict]:
    """gov.br Plone search RSS lists every site change; news pages, and PDFs named as bulletins or reports, stay."""
    rows = []
    for it in re.split(r"<item[\s>]", xml)[1:]:
        link, title, typ = text_of(it, "link"), text_of(it, "title"), text_of(it, "dc:type")
        pdf = bool(re.search(r"\.pdf(/view)?$", link, re.I))
        news = typ in ("Notícia", "News Item") and not _GOVBR_FILE.search(link)
        if not news and not (pdf and _GOVBR_PDF.search(title)):
            continue
        if pdf:
            title = re.sub(r"\.pdf$", "", title, flags=re.I)
            if " " not in title:
                title = re.sub(r"[-_]+", " ", title)
        if len(title) < 15 or re.match(r"(imagem|montagem|foto|banner)\b", title, re.I):
            continue
        r = _row(feed, title, link, text_of(it, "description"), text_of(it, "dc:date"), [], doc="pdf" if pdf else None, now=now)
        if r:
            rows.append(r)
    return rows


def _json(text: str, feed: dict) -> dict:
    try:
        j = json.loads(text)
    except ValueError:
        j = None
    if not isinstance(j, dict):
        raise SourceError(source_name(feed), "resposta não é JSON / response is not JSON")
    return j


def parse_wb(feed: dict, text: str, now: datetime | None = None) -> list[dict]:
    """World Bank search API (news): {documents: {id: {title: {cdata!}, url, descr: {cdata!}, lnchdt}}}."""
    def cd(x):
        return str((x.get("cdata!") if isinstance(x, dict) else x) or "")
    rows = []
    for k, d in (_json(text, feed).get("documents") or {}).items():
        if not isinstance(d, dict) or k == "facets":
            continue
        r = _row(feed, newsfeed.plain_text(cd(d.get("title")) or cd(d.get("display_title"))), cd(d.get("url")), newsfeed.plain_text(cd(d.get("descr"))),
                 cd(d.get("lnchdt")) or cd(d.get("docdt")), [], now=now)
        if r:
            rows.append(r)
    return rows


def parse_fedreg(feed: dict, text: str, now: datetime | None = None) -> list[dict]:
    rows = []
    for d in _json(text, feed).get("results") or []:
        agencies = [a.get("name") or a.get("raw_name") for a in d.get("agencies") or [] if isinstance(a, dict)]
        pdf = d.get("pdf_url") if str(d.get("pdf_url") or "").startswith("https://") else None
        r = _row(feed, d.get("title") or "", d.get("html_url") or "", newsfeed.plain_text(d.get("abstract")), d.get("publication_date") or "", [],
                 [a for a in agencies if a], doc="pdf" if pdf else None, media=pdf, now=now)
        if r:
            rows.append(r)
    return rows


PARSERS = {"rss": parse_rss, "atom": parse_atom, "nber": parse_nber, "gnews": parse_gnews, "govbr": parse_govbr, "wb_json": parse_wb, "fedreg_json": parse_fedreg}


def parse(feed: dict, text: str, now: datetime | None = None) -> list[dict]:
    """Rows of one feed, newest first, at most feed["cap"], one per link."""
    head = text[:3000].lower()
    parser = feed["parser"]
    if parser == "rss" and "<item" not in text and "<rss:item" not in text and "<entry" in text:
        parser = "atom"
    if parser not in ("wb_json", "fedreg_json") and "<html" in head and not re.search(r"<(rss|feed|rdf:rdf|channel)\b", head):
        raise SourceError(source_name(feed), "a resposta é HTML, não um feed / the response is HTML, not a feed")
    rows, seen = [], set()
    for r in PARSERS[parser](feed, text, now):
        if r["key"] not in seen:
            seen.add(r["key"])
            rows.append(r)
    rows.sort(key=lambda r: r["published_at"] or "", reverse=True)
    return rows[:feed["cap"]]


# ------------------------------------------------------------------ download

def source_name(feed: dict) -> str:
    return f"Feed: {feed['publisher']}"[:60]


def host_of(feed: dict) -> str:
    return urllib.parse.urlsplit(feed["url"]).netloc.lower()


def decode(buf: bytes) -> str:
    m = re.search(r"encoding=[\"']([\w-]+)[\"']", buf[:200].decode("latin-1"), re.I)
    if m and m.group(1).lower() in ("iso-8859-1", "latin1", "windows-1252"):
        return buf.decode("cp1252", errors="replace")
    try:
        return buf.decode("utf-8-sig")
    except UnicodeDecodeError:  # a size-capped body may end inside a character
        return buf.decode("utf-8", errors="replace")


def _inflate(buf: bytes) -> bytes:
    if buf[:2] != b"\x1f\x8b":
        return buf
    return zlib.decompressobj(31).decompress(buf, MAX_BYTES * 3)


def download(url: str, source: str, headers: dict | None = None, cap: int = MAX_BYTES) -> tuple[bytes | None, dict]:
    """(body up to `cap` bytes, or None on 304 Not Modified; lower-cased response headers)."""
    h = {"Accept": ACCEPT, "Accept-Encoding": "gzip", **(headers or {})}
    if urllib.parse.urlsplit(url).netloc.endswith("sec.gov") and config.SEC_USER_AGENT:
        h["User-Agent"] = config.SEC_USER_AGENT  # the SEC asks automated readers to identify themselves
    try:
        resp = open_stream(url, source, headers=h, timeout=TIMEOUT)
    except SourceError as e:
        if e.status == 304:
            record_ok(source)
            return None, {}
        raise
    try:
        with resp:
            body = resp.read(cap)
            hdr = {k.lower(): v for k, v in resp.headers.items()}
        body = _inflate(body)
    except Exception as e:  # noqa: BLE001 — a connection cut (or a broken gzip body) while reading
        record_ok(source, False, "network error")
        raise SourceError(source, f"network error: {type(e).__name__}") from e
    record_ok(source)
    return body, hdr


def fetch(feed: dict, etag: str | None = None, modified: str | None = None) -> tuple[list[dict] | None, dict]:
    """(rows, {etag, modified}); rows None when the feed did not change since the stored validators."""
    cond = {}
    if etag:
        cond["If-None-Match"] = etag
    if modified:
        cond["If-Modified-Since"] = modified
    body, hdr = download(feed["url"], source_name(feed), cond)
    if body is None:
        return None, {"etag": etag, "modified": modified}
    return parse(feed, decode(body)), {"etag": hdr.get("etag"), "modified": hdr.get("last-modified")}


# ------------------------------------------------------------------ podcasts

def _p(pid: str, host: str, name: str, url: str, nodes: str, lang: str = "en", bnef: bool = False) -> dict:
    return {"id": pid, "host": host, "name": name, "url": url, "nodes": nodes.split(), "lang": lang, "bnef": bnef}


PODCASTS: list[dict] = [
    _p("bi_ficc", "Bloomberg Intelligence", "FICC Focus", "https://feeds.megaphone.fm/BLM4409767076", "ficc credit eqs"),
    _p("nef_on", "BloombergNEF", "Switched On",
       "https://www.omnycontent.com/d/playlist/e73c998e-6e60-432f-8610-ae210140c5b1/01a10738-3608-4dec-883c-ae3c00026b36/6d114f63-833d-4b78-bbf5-ae3c00026b44/podcast.rss",
       "renew energy", bnef=True),
    _p("imf", "IMF", "IMF Podcasts", "https://rss.libsyn.com/shows/78322/destinations/355221.xml", "econ"),
    _p("rich", "Richmond Fed", "Speaking of the Economy", "https://rss.libsyn.com/shows/383153/destinations/3150782.xml", "econ_us econ"),
    _p("atl", "Atlanta Fed", "Economy Matters", "https://frbatlanta.libsyn.com/rss", "econ_us econ"),
    _p("boston", "Boston Fed", "Six Hundred Atlantic", "https://sixhundredatlantic.libsyn.com/rss", "econ_us econ"),
    _p("vox", "CEPR", "VoxTalks Economics", "https://audioboom.com/channels/4966228.rss", "econ"),
    _p("bruegel", "Bruegel", "The Sound of Economics", "https://audioboom.com/channels/4903959.rss", "econ_ea econ"),
    _p("oecd", "OECD", "OECD Podcasts", "https://feeds.soundcloud.com/users/soundcloud:users:496983930/sounds.rss", "econ"),
    _p("ibre", "FGV IBRE", "Economia em 15", "https://anchor.fm/s/110494bdc/podcast/rss", "econ_br econ", "pt"),
    _p("gs", "Goldman Sachs", "Exchanges", "https://feeds.megaphone.fm/GLD9218176758", "eqs econ"),
    _p("ms", "Morgan Stanley", "Thoughts on the Market", "https://rss.art19.com/thoughts-on-the-market", "eqs ficc"),
    _p("jpm", "J.P. Morgan", "Market Matters", "https://feed.podbean.com/marketmatters/feed.xml", "ficc eqs"),
    _p("mm", "Mercatus Center", "Macro Musings", "https://rss.libsyn.com/shows/138806/destinations/865793.xml", "econ_us econ"),
    _p("iea", "IEA", "Everything Energy", "https://feeds.transistor.fm/everything-energy", "energy renew", bnef=True),
    _p("epe", "EPE", "EPE Podcast", "https://anchor.fm/s/34c3f06c/podcast/rss", "energy util", "pt", True),
    _p("eixos", "eixos", "Podcast eixos", "https://feeds.soundcloud.com/users/soundcloud:users:301601281/sounds.rss", "energy", "pt", True),
    _p("mwh", "MegaWhat", "MinutoMega", "https://rss.buzzsprout.com/1793509.rss", "util electric", "pt", True),
    _p("cee", "Columbia University", "Columbia Energy Exchange", "https://columbiaenergyexchange.libsyn.com/rss", "energy renew", bnef=True),
    _p("gang", "Wood Mackenzie", "The Energy Gang", "https://rss.art19.com/the-energy-gang", "renew energy", bnef=True),
    _p("catalyst", "Latitude Media", "Catalyst", "https://feeds.megaphone.fm/catalyst", "renew grid", bnef=True),
]
PODCAST_BY_ID = {p["id"]: p for p in PODCASTS}


def duration_s(raw: str) -> int | None:
    """itunes:duration as seconds: '1234', '20:34', '1:02:03'."""
    raw = (raw or "").strip()
    if re.fullmatch(r"\d+(\.\d+)?", raw):
        return int(float(raw)) or None
    if re.fullmatch(r"\d{1,3}(:\d{1,2}){1,2}", raw):
        out = 0
        for part in raw.split(":"):
            out = out * 60 + int(part)
        return out or None
    return None


def parse_podcast(show: dict, xml: str, limit: int = 30, now: datetime | None = None) -> list[dict]:
    """Episodes with an https audio enclosure, newest first (video shows and cut items are skipped)."""
    out = []
    now = now or datetime.now(timezone.utc)
    for it in re.split(r"<item[\s>]", xml)[1:]:
        if "</item>" not in it:  # the last item of a size-capped download may be cut
            continue
        m = re.search(r"<enclosure\b[^>]*>", it)
        u = re.search(r'url=["\']([^"\']+)', m[0]) if m else None
        t = re.search(r'type=["\']([^"\']+)', m[0]) if m else None
        if not u or (t and not t[1].lower().startswith("audio/")):
            continue
        url, title, dt = html.unescape(u[1]), text_of(it, "title"), parse_date(text_of(it, "pubDate"))
        if not title or not url.startswith("https://") or (dt and dt > now + FUTURE_SLACK):
            continue
        out.append({"title": title[:300], "url": url, "duration_s": duration_s(text_of(it, "itunes:duration")), "published_at": iso(dt),
                    "show": show["id"], "show_name": show["name"], "host": show["host"], "lang": show["lang"],
                    "summary": newsfeed.lead(text_of(it, "itunes:summary", "description")), "link": canonical(text_of(it, "link")) or None})
    out.sort(key=lambda e: e["published_at"] or "", reverse=True)
    return out[:limit]


def fetch_podcast(show: dict) -> list[dict]:
    source = f"Feed: {show['host']}"
    body, _ = download(show["url"], source, cap=2_500_000)
    eps = parse_podcast(show, decode(body or b""))
    if not eps:
        raise SourceError(source, "feed sem episódios de áudio / feed without audio episodes")
    return eps
