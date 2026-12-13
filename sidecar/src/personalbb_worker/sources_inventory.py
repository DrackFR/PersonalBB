"""Inventory of the data sources PersonalBB reads (audit task C09, finding A10): one machine-readable entry per source.

Pure data plus small static helpers: importing this module loads neither config.py nor the store, and nothing in the
worker imports it at run time. The tests (sidecar/tests/test_sources_inventory*.py) compare it against facts that can be
checked without a network: connectors.CONNECTORS (a connector without an entry fails), the TTL / rate constants in the
source modules, the ASK class of each route in ai_exposure, the FactSet display-only rule in every channel, the
fixture files and the canary. docs/sources.md is generated from it (`python -m personalbb_worker.sources_inventory
--markdown`); a test fails while the file is out of date.

Entry fields (all required unless marked optional)
  name, kind         what it is: market_data | macro | filings | calendar | alt | news | ai | internal
  registered         True when the id is a connectors.CONNECTORS entry (SOURCES panel); False for a source the worker
                     reads that has no panel row (ECB, US Treasury curve, IBGE calendar…)
  modules            files under personalbb_worker/ that call the source (every sources/*.py must be claimed)
  endpoints          URLs as the code writes them; each host must appear in one of the modules (or connectors.py)
  auth               none | key_optional | key_required — must agree with the connector's secret / required flag
  auth_note          what the credential is and where it travels
  coverage           what the source gives and what it does not
  delay              {kind, note, basis}: realtime | delayed | eod | scheduled | irregular | static | unverified;
                     basis = code (stated in the module) | docs (provider documentation, not re-checked live) | unverified
  revision           how a revised or restated value reaches the data (overwrite, version column, none…)
  fallback           AUTOMATIC fallbacks only: [{to, route, proof: {file, needle}}], what the app itself tries on that route after
                     this source fails (direct, never transitive; per route the graph is acyclic and follows the order of the
                     code line in the needle). alternatives: ids of manual alternatives, never offered as a fallback.
                     fallback_note says when and what else happens (stale cache...)
  cache              [{where: "file.py:NAME", value: seconds, key?: dict key, what}] checked against the constant;
                     cache_note covers TTLs the code writes inline
  rate               {documented, min_interval: {net source name: seconds}, code: [{where, value}]}; min_interval must equal
                     every net.MIN_INTERVAL registration for that net source, and every registration must be declared
  policy             storage | export | ai | ai_routes | note (see below)
  fixtures           family name of sidecar/tests/fixtures/sources/<family>.json (success, empty, revision, error);
                     else existing_tests (partial coverage by older tests) and fixtures_gap (why there is no new fixture)
  canary             id of a sidecar/canary.py check, else canary_gap
  unverified         names of fields written from provider documentation or memory, not from code or a live call

Policy vocabulary
  storage  sqlite_cache (kv / macro_obs / price_bar… rebuilt by a refetch) | raw_file_cache | sqlite_and_raw_cache |
           user_import (the user supplied the file) | live_stream (memory, trail rows) | memory_only (never persisted) |
           timeseries_store (tsstore.py: append-only local partitions kept under a byte budget, not rebuilt) | none
  export   allowed | personal_use (licence says personal use / do not redistribute: the export carries the note) |
           forbidden (never exported) | not_applicable
  ai       the class ai_exposure gives the source's routes: public | personal | never; ai_routes are route patterns
           (exact ai_exposure keys) that must have that class
  licensed True only for FactSet: every channel test in test_sources_inventory_policy.py applies to it
"""

import ast
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHECKED_ON = "2026-11-10"

PUBLIC, PERSONAL, NEVER = "public", "personal", "never"

# ------------------------------------------------------------------ helpers used by the entries below


def _c(where: str, value, what: str = "ttl", key: str | None = None) -> dict:
    d = {"where": where, "value": value, "what": what}
    if key is not None:
        d["key"] = key
    return d


def _p(storage: str, export: str, ai: str, routes: list[str], note: str = "", **kw) -> dict:
    return {"storage": storage, "export": export, "ai": ai, "ai_routes": routes, "note": note, **kw}


def _d(kind: str, note: str, basis: str = "unverified") -> dict:
    return {"kind": kind, "note": note, "basis": basis}


def _r(documented: str | None, min_interval: dict | None = None, code: list | None = None) -> dict:
    return {"documented": documented, "min_interval": min_interval or {}, "code": code or []}


def _fb(to: str, route: str, file: str, needle: str) -> dict:
    """An AUTOMATIC fallback: what the app itself tries, on `route`, after this source fails. `proof` is the code line that
    does it (checked by the tests). Manual alternatives go in `alternatives`, never here."""
    return {"to": to, "route": route, "proof": {"file": file, "needle": needle}}


def _fx(**kw) -> dict:
    return kw


PRICES = r"^/api/prices/([A-Za-z0-9._^=\-]+)$"
FIN = r"^/api/fin/([A-Za-z0-9._^=\-]+)$"
SERIES = r"^/api/series/([A-Za-z0-9:%_.\-]+)$"
MACRO = r"^/api/macro/([A-Za-z]+)$"
QUOTES = r"^/api/quotes$"
ALTD_TREND = r"^/api/altd/([A-Za-z0-9._%\-]+)/trend$"  # ALTD signal series per company (altd.py)
ALTD_KPI = r"^/api/altd/([A-Za-z0-9._%\-]+)/kpi$"  # ALTD reported KPIs vs signals (altd.py)

# Behaviour shared by every request that goes through net.py (checked against the constants in net.py).
COMMON = {
    "retry": "HTTP 429/502/503/504 are retried twice with doubled backoff; a Retry-After above 10 s is not waited for",
    "breaker": "5 consecutive unhealthy answers open a per-source breaker for 60 s (answers 'fonte temporariamente indisponível')",
    "stats": "net.STATS keeps last_ok / last_error_at per source name; the SOURCES panel state and the canary read it",
    "consts": [
        _c("net.py:MAX_RETRIES", 2, "retry"), _c("net.py:RETRY_STATUSES", frozenset({429, 502, 503, 504}), "retry"),
        _c("net.py:RETRY_AFTER_CAP", 10.0, "retry"), _c("net.py:BREAKER_THRESHOLD", 5, "breaker"),
        _c("net.py:BREAKER_COOLDOWN", 60.0, "breaker"),
    ],
}

# ------------------------------------------------------------------ the entries

INVENTORY: dict[str, dict] = {

    # ---------------- Brazil
    "cvm": dict(
        name="CVM Dados Abertos", kind="filings", registered=True,
        modules=["sources/cvm.py", "sources/cvm_funds.py", "sources/cvm_events.py", "sources/ipe_feed.py",
                 "sources/cvm_fii_trim.py"],
        endpoints=["https://dados.cvm.gov.br/dados/CIA_ABERTA", "https://dados.cvm.gov.br/dados"],
        auth="none", auth_note="open data, no credential",
        coverage="Listed companies: registry, tickers (FCA), DFP/ITR statements (CON), IPE filings, corporate-events form; "
                 "investment funds (daily reports, portfolios); FII quarterly informe (results, buildings, assets) "
                 "and monthly balance lines",
        delay=_d("scheduled", "files are republished by CVM; a filing shows once CVM's next export contains it (lag not measured)", "unverified"),
        revision="VERSAO column: every resubmission is stored as its own version; periods() uses the highest version and sets "
                 "restated when any column's versao > 1 (code)",
        fallback=[], fallback_note="none: CVM is the only open source for DFP/ITR; the UI reports the failure",
        cache=[_c("sources/ipe_feed.py:TTL", 900), _c("sources/cvm_funds.py:LISTING_TTL", 43200),
               _c("sources/cvm_fii_trim.py:TTL", 86400)],
        cache_note="yearly DFP/ITR zips: 1 day for the current and previous year, 30 days older (cvm._doc_zip, inline); "
                   "cadastro 7 days; parsed facts live in sqlite (fundamental_fact)",
        rate=_r(None),
        policy=_p("sqlite_and_raw_cache", "allowed", PUBLIC, [FIN], "ODbL: cite the source (connectors licence)"),
        fixtures="cvm", canary="cvm_cad",
        unverified=["delay"]),

    "cbfeeds": dict(
        name="Feeds de imprensa dos bancos centrais", kind="news", registered=False,
        modules=["sources/cbfeeds.py"],
        endpoints=["https://www.federalreserve.gov/feeds/press_monetary.xml", "https://www.ecb.europa.eu/rss/press.html",
                   "https://www.bankofengland.co.uk/rss/news", "https://www.boj.or.jp/en/rss/whatsnew.xml",
                   "https://www.bankofcanada.ca/content_type/press-releases/feed/", "https://www.snb.ch/public/en/rss/pressrel",
                   "https://www.rba.gov.au/rss/rss-cb-media-releases.xml", "https://www.cbr.ru/rss/RssPress",
                   "https://www.rbi.org.in/pressreleases_rss.xml",
                   "https://www.cbr.ru/eng/press/keypr/", "https://www.pbc.gov.cn/en/3688006/index.html"],
        auth="none", auth_note="public RSS feeds",
        coverage="title, link and date of each central bank's monetary policy releases (PBoC from its English home page)",
        delay=_d("irregular", "published with the release", "code"),
        revision="the list is replaced on each read",
        fallback=[], fallback_note="none: the panel links the bank's page",
        cache=[_c("sources/cbfeeds.py:TTL", 3600)], rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/cbrt/([A-Za-z]+)$"], "titles and links only"),
        existing_tests=["test_cbank_panels.py"], fixtures_gap="inline RSS in test_cbank_panels.py", canary_gap="no canary yet", unverified=[]),

    "fedsep": dict(
        name="Federal Reserve (projeções SEP)", kind="macro", registered=False,
        modules=["sources/fedsep.py"],
        endpoints=["https://www.federalreserve.gov/monetarypolicy/fomcprojtabl"],
        auth="none", auth_note="public page",
        coverage="FOMC Summary of Economic Projections: medians, ranges and the dot plot of the latest round",
        delay=_d("scheduled", "four times a year with the FOMC statement", "docs"),
        revision="a published round does not change",
        fallback=[], fallback_note="none",
        cache=[_c("sources/fedsep.py:TTL", 2592000)], rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/foms/dots$"], "US government work"),
        existing_tests=["test_cbank_panels.py"], fixtures_gap="inline page in test_cbank_panels.py", canary_gap="no canary yet", unverified=[]),

    "ifo": dict(
        name="ifo Institute (clima de negócios)", kind="macro", registered=False,
        modules=["sources/ifo.py"],
        endpoints=["https://www.ifo.de/sites/default/files/secure/timeseries/gsk-e-{ym}.xlsx"],
        auth="none", auth_note="public spreadsheet",
        coverage="ifo Business Climate Germany: climate, situation and expectations, monthly since 2005",
        delay=_d("scheduled", "monthly, late in the reference month", "docs"),
        revision="the file is replaced whole each month",
        fallback=[], fallback_note="none: an older monthly file is used when the current one is not published",
        cache=[_c("sources/ifo.py:TTL", 43200)], rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/bizsurvey$"], "attribution: ifo Institute"),
        existing_tests=["test_country_panels.py"], fixtures_gap="cells built in test_country_panels.py", canary_gap="no canary yet", unverified=[]),

    "damodaran_erp": dict(
        name="Damodaran Online (prêmio de risco)", kind="macro", registered=False,
        modules=["sources/damodaran_erp.py"],
        endpoints=["https://pages.stern.nyu.edu/~adamodar/New_Home_Page/datafile/histimpl.html"],
        auth="none", auth_note="public spreadsheet and page",
        coverage="equity and country risk premium per country and the implied S&P 500 premium per year since 1960",
        delay=_d("scheduled", "updated once or twice a year", "code"),
        revision="the files are replaced whole",
        fallback=[], fallback_note="none: a stale copy is used when the refresh fails",
        cache=[_c("sources/damodaran.py:TTL", 604800)], rate=_r(None),
        policy=_p("sqlite_and_raw_cache", "personal_use", PUBLIC, [r"^/api/eqrp$"], "dados públicos de Aswath Damodaran (NYU Stern) — uso pessoal, citar a fonte"),
        existing_tests=["test_country_panels.py"], fixtures_gap="cells and page built in test_country_panels.py", canary_gap="none of its own: the damodaran check covers the shared spreadsheet", unverified=[]),

    "tic": dict(
        name="Tesouro dos EUA (TIC)", kind="macro", registered=False,
        modules=["sources/tic.py"],
        endpoints=["https://ticdata.treasury.gov/resource-center/data-chart-center/tic/Documents"],
        auth="none", auth_note="public text files",
        coverage="foreign holders of Treasuries and long-term portfolio positions and flows by country, monthly",
        delay=_d("scheduled", "about two months after the reference month", "docs"),
        revision="the files are replaced whole and revise earlier months",
        fallback=[], fallback_note="none",
        cache=[_c("sources/tic.py:TTL", 86400)], rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/wfii$", r"^/api/wfii/country$"], "US government work"),
        existing_tests=["test_flows_forecasts.py"], fixtures_gap="inline tables in test_flows_forecasts.py", canary_gap="no canary yet", unverified=[]),

    "wbcmo": dict(
        name="Banco Mundial (Commodity Markets Outlook)", kind="macro", registered=False,
        modules=["sources/wbcmo.py"],
        endpoints=["https://www.worldbank.org/en/research/commodity-markets"],
        auth="none", auth_note="public PDF",
        coverage="annual price forecasts of about 46 commodities and 16 indexes, with the previous round",
        delay=_d("scheduled", "April and October", "code"),
        revision="each round replaces the table; the previous round's figures are kept in it",
        fallback=[], fallback_note="none",
        cache=[_c("sources/wbcmo.py:TTL", 604800)], rate=_r(None),
        policy=_p("sqlite_and_raw_cache", "allowed", PUBLIC, [r"^/api/cpfc$"], "CC BY 4.0"),
        existing_tests=["test_flows_forecasts.py"], fixtures_gap="positioned text built in test_flows_forecasts.py", canary_gap="no canary yet", unverified=[]),

    "rfr_feeds": dict(
        name="Overnight RFR administrators (NY Fed, ECB, BoE, BoJ, SNB, BoC)", kind="market_data", registered=False,
        modules=["sources/rfr_feeds.py"],
        endpoints=["https://markets.newyorkfed.org/api/rates/", "https://data-api.ecb.europa.eu/service/data/",
                   "https://www.bankofengland.co.uk/boeapps/database/", "https://www.stat-search.boj.or.jp/api/v1/",
                   "https://data.snb.ch/api/cube/", "https://www.bankofcanada.ca/valet/",
                   "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/",
                   "https://data-api.ecb.europa.eu/service/data/EST/", "https://data-api.ecb.europa.eu/service/data/FM/",
                   "https://www.anbima.com.br/informacoes/ima/arqs/ima_completo.txt",
                   "https://www.jpx.co.jp/english/markets/derivatives/settlement-price/"],
        auth="none", auth_note="keyless public APIs",
        coverage="SOFR/EFFR/OBFR/TGCR/BGCR/SOFR averages, €STR + DFR, SONIA + Bank Rate, TONA, SARON + SNB rate, CORRA + target, CA 2Y/10Y",
        delay=_d("eod", "daily fixing", "unverified"), revision="fixings can be republished the same day",
        fallback=[], alternatives=["fred"], fallback_note="no automatic fallback",
        cache=[_c("rfr.py:TTL", 10800)], rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/rfr$", r"^/api/rfr/history$", r"^/api/rfr/mm$", r"^/api/rfr/term$", r"^/api/rfr/bills$", r"^/api/rfr/em$",
                                                     r"^/api/ilbe$", r"^/api/ilbe/indices$", r"^/api/ratefut$"], "dados públicos"),
        existing_tests=["test_rfr.py"], fixtures_gap="parsers tested on trimmed samples; routes in fixtures mode", canary_gap="no canary yet",
        unverified=["delay"]),

    "energyfeeds": dict(
        name="Energia (EIA, ONS, ANP, NRC, NOAA, NASA, UNFCCC)", kind="alt", registered=False,
        modules=["sources/energyfeeds.py"],
        endpoints=["https://www.eia.gov/dnav/", "https://www.eia.gov/electricity/wholesale/", "https://www.eia.gov/totalenergy/data/browser/csv.php",
                   "https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/", "https://www.gov.br/anp/pt-br/centrais-de-conteudo/dados-abertos/",
                   "https://www.nrc.gov/reading-rm/doc-collections/event-status/reactor-status/", "https://www.nhc.noaa.gov/CurrentStorms.json",
                   "https://eonet.gsfc.nasa.gov/api/v3/events", "https://cdm.unfccc.int/Statistics/Public/files/"],
        auth="none", auth_note="public files",
        coverage="energy spot prices, weekly petroleum and gas statistics, ICE power hubs, reactor status, cyclones and natural events, "
                 "ONS CVU and interruptions, ANP refining and biofuels, CDM projects (NRGP, DOE, ELXN, CARX, OPEC, BIOM, STORM)",
        delay=_d("scheduled", "each publisher's release calendar, from 30 min (NHC) to monthly", "code"),
        revision="files are replaced whole: the cache takes the revised history",
        fallback=[], fallback_note="none; the last cached answer is served marked stale",
        cache=[], cache_note="TTLs inline in energyfeeds.py (30 min to 7 days)",
        rate=_r(None),
        policy=_p("sqlite_and_raw_cache", "allowed", PUBLIC, [r"^/api/nrgp/spot$", r"^/api/doe/petroleum$", r"^/api/elxn/outages$", r"^/api/storm$"],
                  "dados públicos de órgãos oficiais"),
        existing_tests=["test_energyfeeds.py"], fixtures_gap="fixtures mode and workbooks built inside test_energyfeeds.py",
        canary_gap="no canary yet", unverified=[]),

    "energymkts": dict(
        name="Energia física (EIA diário, National Gas, Alberta, B3 CBIO, ICE, DOE GNL, Dallas Fed, BCE SPF)", kind="market_data",
        registered=False,
        modules=["sources/energymkts.py"],
        endpoints=["https://www.eia.gov/todayinenergy/prices.php", "https://www.eia.gov/coal/markets/coal_markets_json.php",
                   "https://data.nationalgas.com/api/find-gas-data-download", "https://api.economicdata.alberta.ca/data",
                   "https://sistemaswebb3-balcao.b3.com.br/historicalSeriesProxy/historicalSeriesCall/",
                   "https://www.energy.gov/hgeo/articles/", "https://www.dallasfed.org/research/surveys/des",
                   "https://www.ecb.europa.eu/stats/prices/indic/forecast/shared/files/SPF_individual_forecasts.zip"],
        auth="none", auth_note="public pages and files, no key",
        coverage="spot crude, products and next-day gas and power by US region, British gas SAP, US weekly coal by basin, WCS, CBIO trades "
                 "and stock, ICE API2 and RIN settlements, US LNG cargoes, producers' and forecasters' oil price expectations, STEO balance, "
                 "API/EIA/rig releases with consensus (NRGP, DOE, BIOM, CPFC)",
        delay=_d("scheduled", "daily pages the next day; weekly files weekly; LNG cargoes about three months late; surveys quarterly", "code"),
        revision="pages and files are replaced whole; the daily readings kept in kv are overwritten by day",
        fallback=[], fallback_note="none; the last cached answer is served marked stale",
        cache=[], cache_note="TTLs inline in energymkts.py (2 h to 30 days)",
        rate=_r("B3 answers an empty body to requests in quick succession", min_interval={"B3 CBIO": 2.0}),
        policy=_p("sqlite_and_raw_cache", "personal_use", PUBLIC, [r"^/api/nrgp/hubs$", r"^/api/biom/credits$", r"^/api/doe/lng$"],
                  "órgãos oficiais; CBIO (B3) e ICE só para uso pessoal, sem redistribuição"),
        existing_tests=["test_energymkts.py"], fixtures_gap="fixtures mode and trimmed samples inside test_energymkts.py",
        canary_gap="no canary yet", unverified=[]),
    "isoprices": dict(
        name="Preços horários por operador (CAISO, MISO, ISO-NE, NYISO, PJM, energy-charts)", kind="market_data", registered=False,
        modules=["sources/isoprices.py"],
        endpoints=["https://docs.misoenergy.org/marketreports/", "https://www.iso-ne.com/histRpts/da-lmp/",
                   "https://mis.nyiso.com/public/csv/damlbmp/", "https://api.pjm.com/api/v1/da_hrl_lmps",
                   "https://api.energy-charts.info/price"],
        auth="key_optional", auth_note="public files; PJM needs a free Data Miner 2 key (PJM_API_KEY)",
        coverage="hourly day-ahead prices by hub or zone (ELXN ISO); NYISO and PJM not checked live, ERCOT and SPP absent",
        delay=_d("scheduled", "day-ahead results are published the day before delivery", "docs"),
        revision="a published day is kept; past days cached 7 days",
        fallback=[], fallback_note="none; an operator or zone that fails is listed as an error",
        cache=[_c("sources/isoprices.py:TTL", 21600), _c("sources/isoprices.py:TTL_PAST", 604800)],
        rate=_r("OASIS and energy-charts answer 429 to bursts", {"CAISO OASIS": 5.0, "energy-charts.info": 2.0}),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/elxn/iso$"], "arquivos públicos dos operadores; CC BY 4.0 (energy-charts)"),
        existing_tests=["test_isoprices.py"], fixtures_gap="fixtures mode and samples inside test_isoprices.py",
        canary_gap="no canary yet", unverified=[]),

    "gridfeeds": dict(
        name="ONS disponibilidade e intercâmbio; EIA-930", kind="alt", registered=False,
        modules=["sources/gridfeeds.py"],
        endpoints=["https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/", "https://www.eia.gov/electricity/gridmonitor/sixMonthFiles/"],
        auth="none", auth_note="public files",
        coverage="hourly plant availability and subsystem interchange (Brazil); balancing-authority balance (US) (FLSW, UOUT)",
        delay=_d("scheduled", "ONS daily files; EIA-930 half-year file updated daily", "docs"),
        revision="files are replaced whole: the cache takes the revised history",
        fallback=[], fallback_note="none; the last cached answer is served marked stale",
        cache=[_c("sources/gridfeeds.py:TTL", 21600)],
        rate=_r(None),
        policy=_p("sqlite_and_raw_cache", "allowed", PUBLIC, [r"^/api/flsw/br$", r"^/api/flsw/us$", r"^/api/elxn/avail$"], "dados públicos"),
        existing_tests=["test_gridfeeds.py"], fixtures_gap="fixtures mode and samples inside test_gridfeeds.py",
        canary_gap="no canary yet", unverified=[]),

    "carbonfeeds": dict(
        name="Carbono: ICAP, Berkeley VROD, tokens BCT/NCT", kind="alt", registered=False,
        modules=["sources/carbonfeeds.py"],
        endpoints=["https://allowancepriceexplorer.icapcarbonaction.com/api/systems", "https://gspp.berkeley.edu/",
                   "https://api.coingecko.com/api/v3/coins/markets"],
        auth="none", auth_note="public files and open APIs",
        coverage="emissions trading systems and allowance prices, voluntary registry projects and credits (CARX, ENVR)",
        delay=_d("irregular", "ICAP and Berkeley update every few months", "docs"),
        revision="files are replaced whole",
        fallback=[], fallback_note="none; the last cached answer is served marked stale",
        cache=[], cache_note="TTLs inline in carbonfeeds.py (6 h tokens, 1 day ICAP, 7 days VROD)",
        rate=_r(None),
        policy=_p("sqlite_and_raw_cache", "personal_use", PUBLIC, [r"^/api/carx/markets$", r"^/api/carx/voluntary$"],
                  "uso pessoal; citar ICAP e Berkeley Carbon Trading Project"),
        existing_tests=["test_carbonfeeds.py"], fixtures_gap="fixtures mode and samples inside test_carbonfeeds.py",
        canary_gap="no canary yet", unverified=[]),

    "ghgrp": dict(
        name="EPA GHGRP (emissões por instalação)", kind="filings", registered=False,
        modules=["sources/ghgrp.py"],
        endpoints=["https://data.epa.gov/efservice"],
        auth="none", auth_note="open API",
        coverage="US facilities above the reporting threshold, with parent companies (EMIT, ESG, GCAS)",
        delay=_d("scheduled", "one reporting year, published the following autumn", "docs"),
        revision="EPA can restate a year",
        fallback=[], fallback_note="none",
        cache=[_c("sources/ghgrp.py:TTL", 2592000)],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/emit$"], "dados públicos do governo dos EUA"),
        existing_tests=["test_emissions.py"], fixtures_gap="fixtures mode (3 facilities)", canary_gap="no canary yet", unverified=[]),

    "geoassets": dict(
        name="NHC previsão (ArcGIS) e WRI Global Power Plant Database", kind="alt", registered=False,
        modules=["sources/geoassets.py"],
        endpoints=["https://mapservices.weather.noaa.gov/tropical/rest/services/tropical/NHC_tropical_weather_summary/MapServer/5/query",
                   "https://raw.githubusercontent.com/wri/global-power-plant-database/master/output_database/global_power_plant_database.csv"],
        auth="none", auth_note="open data",
        coverage="cyclone forecast positions; geolocated power plants of 300 MW or more (STORM, GCAS)",
        delay=_d("scheduled", "NHC advisories every few hours; the WRI database stops in 2021", "docs"),
        revision="NHC replaces each advisory; WRI is no longer updated",
        fallback=[], fallback_note="none",
        cache=[], cache_note="TTLs inline in geoassets.py (30 min NHC, 30 days WRI)",
        rate=_r(None),
        policy=_p("sqlite_and_raw_cache", "allowed", PUBLIC, [r"^/api/gcas$"], "NOAA domínio público; WRI CC BY 4.0"),
        existing_tests=["test_stormwatch.py"], fixtures_gap="fixtures mode; NHC parser not checked with a live storm",
        canary_gap="no canary yet", unverified=[]),

    "anbima_tpf": dict(
        name="ANBIMA títulos públicos (mercado secundário)", kind="market_data", registered=False,
        modules=["sources/anbima_tpf.py"],
        endpoints=["https://www.anbima.com.br/informacoes/merc-sec/arqs/ms{yymmdd}.txt"],
        auth="none", auth_note="public file",
        coverage="Indicative, buy and sell rates, PU, std and intervals of every Brazilian government bond, last business days",
        delay=_d("eod", "published after the close; walks back up to 10 business days", "code"),
        revision="a published day does not change (unverified)",
        fallback=[], fallback_note="none",
        cache=[_c("sources/anbima_tpf.py:TTL", 21600)], rate=_r(None),
        policy=_p("raw_file_cache", "personal_use", PUBLIC, [r"^/api/pxam$", r"^/api/bondrv/credit$"], "dados públicos ANBIMA"),
        existing_tests=["test_pxam.py"], fixtures_gap="inline FIXTURE in sources/anbima_tpf.py", canary_gap="no canary yet",
        unverified=["revision"]),
    "snd_trades": dict(
        name="debentures.com.br (SND) negócios", kind="market_data", registered=False,
        modules=["sources/snd_trades.py"],
        endpoints=["https://www.debentures.com.br/exploreosnd/consultaadados/mercadosecundario/precosdenegociacao_e.asp"],
        auth="none", auth_note="public site",
        coverage="Daily secondary-market debenture trades per bond: quantity, trades, min/avg/max PU",
        delay=_d("eod", "next business day; walks back up to 8 days", "code"),
        revision="a published day may be corrected (unverified)",
        fallback=[], fallback_note="none",
        cache=[_c("sources/snd_trades.py:TTL", 21600)], rate=_r(None),
        policy=_p("raw_file_cache", "personal_use", PUBLIC, [r"^/api/bondrv/active$"], "dados públicos SND"),
        existing_tests=["test_bondrv.py"], fixtures_gap="inline FIXTURE in sources/snd_trades.py", canary_gap="no canary yet",
        unverified=["revision"]),
    "cvm_ofertas": dict(
        name="CVM ofertas públicas (Resolução 160)", kind="filings", registered=False,
        modules=["sources/cvm_ofertas.py"],
        endpoints=["https://dados.cvm.gov.br/dados/OFERTA/DISTRIB/DADOS/oferta_distribuicao.zip"],
        auth="none", auth_note="open data",
        coverage="Public offering registration requests: issuer, security, amount registered, rite, audience, lead manager",
        delay=_d("scheduled", "open-data file refreshed daily (unverified)"),
        revision="status and dates change as offerings progress",
        fallback=[], fallback_note="none",
        cache=[_c("sources/cvm_ofertas.py:TTL", 43200)], rate=_r(None),
        policy=_p("raw_file_cache", "allowed", PUBLIC, [r"^/api/nim$"], "dados abertos CVM"),
        existing_tests=["test_nim.py"], fixtures_gap="synthetic rows in sources/cvm_ofertas.py", canary_gap="no canary yet",
        unverified=["delay"]),
    "us_state_ratings": dict(
        name="Wikipedia (ratings dos estados americanos)", kind="alt", registered=False,
        modules=["sources/us_state_ratings.py"],
        endpoints=["https://en.wikipedia.org/w/api.php?action=parse&page=List_of_U.S._states_by_credit_rating"],
        auth="none", auth_note="public API",
        coverage="S&P, Moody's and Fitch general-obligation ratings of the 50 states + DC, Fitch action dates",
        delay=_d("irregular", "as editors update the page", "docs"),
        revision="community-edited page",
        fallback=[], fallback_note="none",
        cache=[_c("sources/us_state_ratings.py:TTL", 86400)], rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/muni/ratings$"], "CC BY-SA"),
        existing_tests=["test_muni.py"], fixtures_gap="tests/fixtures/bonds/state_ratings.wiki", canary_gap="no canary yet",
        unverified=["coverage"]),

    "fxbanks": dict(
        name="Previsões de câmbio de bancos (ING THINK, Scotiabank)", kind="macro", registered=False, modules=["sources/fxbanks.py"],
        endpoints=["https://think.ing.com/articles/", "https://www.scotiabank.com/content/dam/scotiabank/sub-brands/scotiabank-economics/english/documents/foreign-exchange-outlook/"],
        auth="none", auth_note="keyless", coverage="ING FX Talking (G10, EMEA, LatAm, Asia; 1M-12M) and Scotiabank FX Outlook (quarter-ends, year-ends)",
        delay=_d("scheduled", "monthly publications", "docs"), revision="each edition replaces the last; vintages kept in kv (fxfc.py)",
        fallback=[], fallback_note="a publisher that fails is named in errors",
        cache=[_c("sources/fxbanks.py:TTL", 43200)], rate=_r(None),
        policy=_p("sqlite_cache", "personal_use", PUBLIC, [r"^/api/fxfc$", r"^/api/fxecr$"], "publicações abertas dos bancos, com atribuição e link"),
        existing_tests=["test_fxbanks.py"], fixtures_gap="synthetic issues in fixtures mode, trimmed samples in the test", canary_gap="no canary yet", unverified=[]),

    "industry_stats": dict(
        name="BTS, BCB SGS veículos e ACEA (estatísticas do setor)", kind="macro", registered=False,
        modules=["sources/industry.py"],
        endpoints=["https://data.bts.gov/resource/crem-w557.json",
                   "https://api.bcb.gov.br/dados/serie/bcdata.sgs.{code}/dados",
                   "https://www.acea.auto/files/Press_release_car_registrations_{month}_{year}.pdf"],
        auth="none", auth_note="public files and open APIs",
        coverage="US airline and vehicle series (BTS), Brazil vehicle sales, production and exports (ANFAVEA / Fenabrave "
                 "through SGS) and EU car registrations by country and power source (ACEA press release)",
        delay=_d("scheduled", "monthly, one to three months after the period", "docs"),
        revision="BTS and SGS revise past months; each ACEA release is a new file",
        fallback=[], fallback_note="none; a failing source leaves its block with an error",
        cache=[_c("sources/industry.py:TTL", 43200)],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/indstats/(air|auto|retail)$"], "BTS public domain, BCB open data; ACEA figures quoted with attribution"),
        existing_tests=["test_indstats.py"], fixtures_gap="samples inside test_indstats.py", canary_gap="no canary yet",
        unverified=["delay"]),
    "commsupply": dict(
        name="USGS, USDA PSD, OWID e LME (oferta de commodities)", kind="macro", registered=False,
        modules=["sources/commsupply.py"],
        endpoints=["https://www.sciencebase.gov/catalog/item/696a75d5d4be0228872d3bf8",
                   "https://ourworldindata.org/grapher/{slug}.csv",
                   "https://apps.fas.usda.gov/psdonline/downloads",
                   "https://www.westmetall.com/en/markdaten.php"],
        auth="none", auth_note="public files and pages",
        coverage="world mine and smelter production by country (USGS MCS 2026), oil and gas production (OWID), "
                 "agricultural production and exports (USDA PSD) and LME cash settlements (Westmetall)",
        delay=_d("scheduled", "USGS yearly, PSD monthly, OWID yearly, LME daily", "docs"),
        revision="files are replaced whole on each release",
        fallback=[], fallback_note="none; a failing source leaves its table out with an error",
        cache=[_c("sources/commsupply.py:TTL", 604800)],
        rate=_r(None),
        policy=_p("sqlite_and_raw_cache", "allowed", PUBLIC, [r"^/api/commresearch/playbook/([A-Za-z]{3,14})$"], "USGS and USDA public domain; OWID CC BY 4.0; Westmetall public table, quoted with attribution"),
        existing_tests=["test_commresearch.py"], fixtures_gap="samples inside test_commresearch.py", canary_gap="no canary yet",
        unverified=["delay"]),

    "esma_ratings": dict(
        name="ESMA European Rating Platform", kind="filings", registered=False, modules=["sources/esma_ratings.py"],
        endpoints=["https://registers.esma.europa.eu/solr/esma_registers_radar/select"], auth="none", auth_note="keyless",
        coverage="ratings and rating actions of the agencies registered in the EU, sovereigns and companies, since July 2015",
        delay=_d("irregular", "published by the agencies to ESMA", "docs"), revision="replaced",
        fallback=[], fallback_note="none", cache=[_c("sources/esma_ratings.py:TTL", 43200)], rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/ratinghist$", r"^/api/ratingchanges$", r"^/api/ratingtrends$"],
                  "public register of an EU authority; cite the source"),
        existing_tests=["test_sovereign_screens.py"], fixtures_gap="inline records in test_sovereign_screens.py",
        canary_gap="no canary yet", unverified=[]),
    "sdr_sovcds": dict(
        name="DTCC SDR, CDS soberanos", kind="market_data", registered=False, modules=["sources/sdr_sovcds.py"],
        endpoints=[], auth="none", auth_note="public bucket, no key (same as the DTCC SDR entry)",
        coverage="sovereign single-name CDS trades disseminated in the US (SEC and CFTC daily files)",
        delay=_d("eod", "the day's file appears after midnight UTC", "code"), revision="new trades only are read",
        fallback=[], fallback_note="none: Damodaran's yearly CDS snapshot is shown as such when nothing traded",
        cache=[_c("sources/sdr_sovcds.py:TTL", 2592000)], rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/sovcds$", r"^/api/sovcds/history$", r"^/api/sovrisk$"],
                  "public dissemination required by CFTC part 43 / SEC Regulation SBSR"),
        existing_tests=["test_sovereign_screens.py"], fixtures_gap="inline CSV in test_sovereign_screens.py",
        canary_gap="no canary yet", unverified=[]),
    "bnm": dict(
        name="Bank Negara Malaysia (Open API)", kind="macro", registered=False, modules=["sources/bnm.py"],
        endpoints=["https://api.bnm.gov.my/public"], auth="none", auth_note="keyless open API",
        coverage="Islamic interbank rates by tenor and the overnight policy rate",
        delay=_d("eod", "daily", "docs"), revision="replaced",
        fallback=[], fallback_note="none", cache=[_c("sources/bnm.py:TTL", 21600)], rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/islm$"], "official open data; cite the source"),
        existing_tests=["test_macro_boards.py"], fixtures_gap="inline payloads in test_macro_boards.py",
        canary_gap="no canary yet", unverified=[]),
    "portflows": dict(
        name="Fluxos de carteira (MoF Japão, BCE)", kind="macro", registered=False, modules=["sources/portflows.py"],
        endpoints=["https://www.mof.go.jp/policy/international_policy/reference/itn_transactions_in_securities/week.csv",
                   "https://data-api.ecb.europa.eu/service/data/BPS"],
        auth="none", auth_note="keyless public files",
        coverage="Japan's weekly cross-border securities transactions and the euro area's monthly portfolio investment",
        delay=_d("scheduled", "Japan about one week; euro area about two months", "docs"), revision="replaced, past periods revised",
        fallback=[], fallback_note="none", cache=[_c("sources/portflows.py:TTL", 43200)], rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/wfii/global$"], "official statistics; cite the source"),
        existing_tests=["test_macro_boards.py"], fixtures_gap="inline CSV in test_macro_boards.py",
        canary_gap="no canary yet", unverified=[]),
    "cbr_survey": dict(
        name="Banco da Rússia (pesquisa monetária)", kind="macro", registered=False, modules=["sources/cbr_survey.py"],
        endpoints=["https://www.cbr.ru/vfs/eng/statistics/credit_statistics/survey/survey_cb_e.xlsx"],
        auth="none", auth_note="public file",
        coverage="monthly central bank survey: net foreign assets, claims and monetary base",
        delay=_d("scheduled", "about six weeks after the month", "docs"), revision="replaced whole",
        fallback=[], fallback_note="none", cache=[_c("sources/cbr_survey.py:TTL", 86400)], rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/cbrt/([A-Za-z]+)$"], "official statistics; cite the source"),
        existing_tests=["test_macro_boards.py"], fixtures_gap="workbook built in test_macro_boards.py",
        canary_gap="no canary yet", unverified=[]),

    "muni_debt": dict(
        name="Dívida municipal EUA (CDIAC DebtWatch, Texas BRB, dados abertos de NY, SEC N-PORT)", kind="market_data", registered=False,
        modules=["sources/muni_debt.py"],
        endpoints=["https://debtwatch.treasurer.ca.gov/api/dataset/issues/search", "https://data.texas.gov/resource/3qmf-seku.json",
                   "https://data.ny.gov/resource/83xh-6x8i.json", "https://www.sec.gov/cgi-bin/browse-edgar"],
        auth="none", auth_note="public APIs; the SEC N-PORT part needs the SEC_USER_AGENT of the edgar entry",
        coverage="California muni issues, proposed sales and defaults; Texas local debt; New York authority issues with CUSIP; holdings of 4 muni ETFs; California rating changes by agency between successive sales",
        delay=_d("irregular", "California as issuers report; Texas yearly; New York to fiscal year 2024; N-PORT about two months", "docs"),
        revision="issuers amend their reports", fallback=[], fallback_note="none",
        cache=[_c("sources/muni_debt.py:TTL", 21600), _c("sources/muni_debt.py:NPORT_TTL", 604800), _c("sources/muni_debt.py:CHANGES_TTL", 604800)], rate=_r(None),
        policy=_p("sqlite_and_raw_cache", "allowed", PUBLIC, [r"^/api/muni/calendar$", r"^/api/muni/search$", r"^/api/muni/actions$"], "dados oficiais públicos"),
        existing_tests=["test_muni.py"], fixtures_gap="fixtures mode and trimmed samples inside test_muni.py", canary_gap="no canary yet",
        unverified=[]),

    "refinery_events": dict(
        name="Incidentes em refinarias (US Coast Guard NRC, EIA Refinery Capacity Report, 8-K no SEC EDGAR)", kind="alt", registered=False,
        modules=["sources/refinery_events.py"],
        endpoints=["https://nrc.uscg.mil/FOIAFiles/CY{yy}.xlsx", "https://www.eia.gov/petroleum/refinerycapacity/", "https://efts.sec.gov/LATEST/search-index"],
        auth="none", auth_note="public files; the planned-turnaround part needs the SEC_USER_AGENT of the edgar entry",
        coverage="releases, fires and upsets reported by telephone at US refineries; capacity of each refinery by unit; planned turnarounds the large refiners announce in 8-K releases",
        delay=_d("scheduled", "the NRC file is refreshed weekly; the capacity report is yearly", "docs"),
        revision="initial reports, later updates arrive as new reports", fallback=[], fallback_note="none",
        cache=[_c("sources/refinery_events.py:NRC_TTL", 172800), _c("sources/refinery_events.py:CAP_TTL", 2592000)], rate=_r(None),
        policy=_p("sqlite_and_raw_cache", "allowed", PUBLIC, [r"^/api/doe/outages$"], "dados do governo dos EUA"),
        existing_tests=["test_refinery_events.py"], fixtures_gap="fixtures mode and synthetic workbooks inside test_refinery_events.py",
        canary_gap="no canary yet", unverified=[]),

    "wba_sbti": dict(
        name="World Benchmarking Alliance (Social Benchmark) e SBTi (metas de clima)", kind="alt", registered=False,
        modules=["sources/esgratings.py"],
        endpoints=["https://www.worldbenchmarkingalliance.org/latest/data-set-2024-social-benchmark",
                   "https://files.sciencebasedtargets.org/production/files/companies-excel.xlsx"],
        auth="none", auth_note="public files",
        coverage="social scores of about 2,000 large companies (WBA, 2024) and company climate targets (SBTi)",
        delay=_d("irregular", "WBA yearly; SBTi file updated weekly", "docs"),
        revision="publishers restate", fallback=[], fallback_note="none",
        cache=[_c("sources/esgratings.py:TTL", 2592000)], rate=_r(None, {"WBA": 1.0, "SBTi": 1.0}),
        policy=_p("sqlite_cache", "personal_use", PUBLIC, [r"^/api/esg/([A-Za-z0-9.\-]+(?: (?:US|BZ))?)/scores$"],
                  "WBA CC BY 4.0; SBTi só uso pessoal/não comercial, com crédito"),
        existing_tests=["test_esg.py"], fixtures_gap="fixtures mode and small workbooks inside test_esg.py", canary_gap="no canary yet",
        unverified=[]),

    "infolink": dict(
        name="InfoLink (preços à vista da cadeia solar)", kind="market_data", registered=False,
        modules=["sources/pvspot.py"],
        endpoints=["https://www.infolink-group.com/spot-price/"],
        auth="none", auth_note="public page",
        coverage="weekly spot quotes of polysilicon, wafer, cell and module (visible table only)",
        delay=_d("scheduled", "weekly", "docs"), revision="not revised here", fallback=[], fallback_note="none",
        cache=[_c("sources/pvspot.py:TTL", 43200)], rate=_r(None),
        policy=_p("sqlite_cache", "personal_use", PUBLIC, [r"^/api/pvmo$"], "os termos pedem citação; só uso pessoal"),
        existing_tests=["test_solarpv.py"], fixtures_gap="fixtures mode and a trimmed page inside test_solarpv.py", canary_gap="no canary yet",
        unverified=["delay"]),

    "muni_offers": dict(
        name="FMSbonds (lista pública de ofertas de munis)", kind="market_data", registered=False,
        modules=["sources/muni_offers.py"],
        endpoints=["https://fmbnd.investor.trading2.fast-trade.com/fmsbonds/bondsearch.do?bondfinder=all&listOfferings.x=true"],
        auth="none", auth_note="public page, no login",
        coverage="municipal bonds one dealer offers now: state, ratings, coupon, maturity, price, yields; no CUSIP",
        delay=_d("irregular", "as the dealer updates its list", "docs"), revision="offerings are withdrawn when sold",
        fallback=[], fallback_note="none",
        cache=[_c("sources/muni_offers.py:TTL", 21600)], rate=_r(None),
        policy=_p("sqlite_cache", "personal_use", PUBLIC, [r"^/api/muni/offers$"], "conteúdo da corretora, só uso pessoal"),
        existing_tests=["test_muni.py"], fixtures_gap="fixtures mode and sample rows inside test_muni.py", canary_gap="no canary yet",
        unverified=[]),

    "eurex": dict(
        name="Eurex (estatísticas do dia)", kind="market_data", registered=False, modules=["sources/eurex.py"],
        endpoints=["https://www.eurex.com/api/v1/overallstatistics/{pid}"], auth="none", auth_note="public JSON, no key",
        coverage="daily settlement, volume and open interest of the Bund, Bobl, Schatz, Buxl, BTP and OAT futures",
        delay=_d("eod", "published after the session", "code"), revision="overwrite; the previous day's settlements are kept for the change",
        fallback=[], fallback_note="stale cache is served when a refresh fails",
        cache=[_c("sources/eurex.py:TTL", 21600)], rate=_r("robots.txt Crawl-delay: 30", {"Eurex": 30.0}),
        policy=_p("sqlite_cache", "personal_use", PUBLIC, [r"^/api/ratefut$", r"^/api/ratefut/hedge$"],
                  "termos do site: uso pessoal e não comercial"),
        existing_tests=["test_ratefut.py"], fixtures_gap="fixtures mode and trimmed samples inside test_ratefut.py",
        canary_gap="no canary yet", unverified=[]),

    "muni_calendars": dict(
        name="Calendários de emissões municipais (Ehlers, Fiscal Advisors, Filadélfia)", kind="calendar", registered=False,
        modules=["sources/muni_calendars.py"],
        endpoints=["https://www.ehlers-inc.com/bond-sales/", "https://www.fiscaladvisors.com/bond-and-note-sales/",
                   "https://www.phila.gov/programs/investor-information/bond-calendar/"],
        auth="none", auth_note="public pages, no key",
        coverage="upcoming competitive sales of two municipal advisors' clients and the City of Philadelphia's planned sales",
        delay=_d("irregular", "as each publisher updates its page", "code"), revision="overwrite", fallback=[], fallback_note="none",
        cache=[_c("sources/muni_calendars.py:TTL", 21600)], rate=_r("Ehlers robots.txt Crawl-delay: 10", {"Ehlers": 10.0}),
        policy=_p("sqlite_cache", "personal_use", PUBLIC, [r"^/api/muni/calendar$"], "páginas de terceiros: uso pessoal, com link"),
        existing_tests=["test_muni.py"], fixtures_gap="fixtures mode and trimmed samples inside test_muni.py",
        canary_gap="no canary yet", unverified=[]),

    "fnet": dict(
        name="B3 Fundos.NET (documentos de FIIs)", kind="filings", registered=False,
        modules=["sources/fnet.py", "fiidocs.py"],
        endpoints=["https://fnet.bmfbovespa.com.br/fnet/publico/"],
        auth="none", auth_note="public endpoints the fnet web page itself calls; no key",
        coverage="documents a listed fund files, by CNPJ: management reports, material facts, notices, structured informes",
        delay=_d("irregular", "as the administrator files them (unverified)", "unverified"),
        revision="a replaced or cancelled document changes status and is left out of the list (unverified)",
        fallback=[], alternatives=[], fallback_note="a failed refresh keeps the last listing, marked stale",
        cache=[_c("fiidocs.py:LIST_TTL", 21600), _c("fiidocs.py:ID_TTL", 604800)],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/fiidocs/([A-Za-z0-9]{5,7})$"], "public regulatory filings"),
        existing_tests=["test_fiidocs.py"], fixtures_gap="listing parser and provider shape covered by test_fiidocs.py, no 4-case fixture yet",
        canary_gap="no canary yet",
        unverified=["delay", "revision"]),

    "bcb": dict(
        name="Banco Central SGS", kind="macro", registered=True,
        modules=["sources/bcb.py", "sources/caged.py"],
        endpoints=["https://api.bcb.gov.br/dados/serie/bcdata.sgs.{code}/dados", "https://www3.bcb.gov.br/sgspub/"],
        auth="none", auth_note="open data, no credential",
        coverage="~35 curated SGS series (Selic, IPCA, IGP, PTAX, reserves, credit, debt…) plus any series code a user types",
        delay=_d("scheduled", "daily series after the business day, monthly ones when the institute releases; per series (not measured)"),
        revision="refetch of the last 100 days on expiry catches late prints; rows are INSERT OR REPLACE by (series, date) (code)",
        fallback=[], fallback_note="stale: the cached window is served with stale=True and the error text when a refresh fails",
        cache=[_c("sources/bcb.py:TTL", 21600)],
        cache_note="SGS limits daily series to 10-year windows per request (chunked)",
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [MACRO, SERIES], "dados abertos"),
        fixtures="bcb", canary="bcb_sgs",
        unverified=["delay"]),

    "news": dict(
        name="Notícias Brasil", kind="news", registered=True,
        modules=["newsfeed.py", "news_filter.py"],
        endpoints=["https://servicodados.ibge.gov.br/api/v3/noticias/", "https://www.bcb.gov.br/api/feed/sitebcb/sitefeeds/noticias",
                   "https://www.gov.br/cvm/pt-br/", "https://g1.globo.com/rss/g1/economia/", "https://www.infomoney.com.br/feed/"],
        auth="none", auth_note="public RSS / JSON feeds",
        coverage="IBGE, BCB (news, press notes, Copom), CVM plus 11 outlets; title, link and a lead of at most 300 characters",
        delay=_d("realtime", "as the outlet publishes; polled, not pushed (interval not re-verified)"),
        revision="items are keyed by link; an edited title is not re-ingested (unverified)",
        fallback=[], fallback_note="a feed that fails is listed in the poll notes; the others keep working",
        cache=[], cache_note="items kept RETENTION_DAYS=60 (newsfeed.py); polling cadence unverified",
        rate=_r(None),
        policy=_p("sqlite_cache", "personal_use", PERSONAL, [r"^/api/news$"], "title, link and lead only; personal use (connectors licence)"),
        existing_tests=["test_newsfeed.py"], fixtures_gap="11 RSS dialects; parsing covered by test_newsfeed.py, no 4-case fixture yet",
        canary="news_rss",
        unverified=["delay", "revision", "cache"]),

    "brapi": dict(
        name="brapi", kind="market_data", registered=True,
        modules=["sources/brapi.py", "sources/brapi_debentures.py", "sources/brapi_fii.py", "sources/brapi_funds.py",
                 "sources/brapi_funds2.py", "sources/brapi_futopts.py", "sources/brapi_futures.py",
                 "sources/brapi_insiders.py", "sources/brapi_mfx.py", "sources/brapi_news.py",
                 "sources/brapi_options.py", "sources/brapi_options_hist.py", "sources/brapi_pro.py",
                 "sources/brapi_stocks.py", "sources/brapi_tesouro.py", "logos.py"],
        endpoints=["https://brapi.dev/api/quote/",
                   "https://brapi.dev/api",
                   "https://icons.brapi.dev/icons/",
                   "https://brapi.dev/api/v2/options/",
                   "https://brapi.dev/api/v2/futures/",
                   "https://brapi.dev/api/v2/futures/options/"],
        auth="key_optional", auth_note="BRAPI_TOKEN as the `token` query parameter only (no Bearer header); without it only 4 public test tickers and ~3 months of history",
        coverage="B3 quotes, daily history, dividends and share events; v2 news, earnings calendar and stock screener; Pro: fundamentals, FIIs, funds, futures, options, Tesouro, CVM insiders",
        delay=_d("delayed", "quote latency not measured here; futures/options/FII data are end of day, refreshed by brapi once a night (code comments of brapi_futures / brapi_options)", "unverified"),
        revision="dividend and share-event lists are replaced on each refetch (cache version v4); restated bars follow brapi's events",
        fallback=[_fb('fred', 'preços WTI/BRENT', 'macroseries.py', 'rows, ing, cached_copy = _fred_csv(spec["fred"])')],
        alternatives=["b3"],
        fallback_note="WTI/BRENT only: FRED's public CSV (macroseries.py; not the keyed FRED API); quotes of other tickers have no substitute; "
                      "a cached answer is served stale after a failed refresh (brapi.py stale_error); longer history: see the manual alternatives",
        cache=[_c("sources/brapi.py:TTL", 900), _c("sources/brapi.py:LONG_TTL", 21600), _c("sources/brapi_pro.py:TTL", 43200),
               _c("sources/brapi_pro.py:LIST_TTL", 21600), _c("sources/brapi_fii.py:TTL", 43200),
               _c("sources/brapi_options.py:CHAIN_TTL", 3600), _c("sources/brapi_futures.py:TTL", 21600),
               _c("sources/brapi_tesouro.py:TTL", 10800), _c("sources/brapi_insiders.py:TTL", 86400),
               _c("logos.py:TTL", 2592000), _c("logos.py:MISS_TTL", 21600, "negative cache")],
        cache_note="raw payloads are cached per request in the raw file cache as well; company logos (logos.py, "
                   "GET /api/logo/<ticker>, UI only) are fetched from the icon URL in the cached quote / asset-list "
                   "payloads and kept in the raw cache (brapi_logos)",
        rate=_r("monthly request quota counted per process (net.QUOTA_LIMITS['brapi'], PERSONALBB_BRAPI_QUOTA, default 500000); "
                "Pro: up to 20 tickers per request; sandbox options host 20 requests/min (0.05 s / 3.1 s gaps below)",
                min_interval={"brapi Pro (opções, histórico)": 0.05, "brapi sandbox (opções)": 3.1}),
        policy=_p("sqlite_and_raw_cache", "allowed", PUBLIC, [QUOTES, PRICES], "brapi terms; Pro fields need the user's own plan"),
        existing_tests=["test_brapi_options_hist.py", "test_comps_brapi_pro.py", "test_market_sources.py"],
        fixtures_gap="quote/history parsing is interleaved with the cache; covered by the existing tests, no 4-case fixture yet",
        canary="brapi",
        unverified=["delay"]),

    "b3": dict(
        name="B3 COTAHIST (manual)", kind="market_data", registered=True,
        modules=["sources/cotahist.py"],
        endpoints=["https://www.b3.com.br/pt_br/market-data-e-indices/servicos-de-dados/market-data/historico/mercado-a-vista/cotacoes-historicas/"],
        auth="none", auth_note="the user downloads the file by hand; the app never fetches it (B3 forbids automatic collection)",
        coverage="Full daily history of B3 cash-market instruments from COTAHIST_AAAA.ZIP / COTAHIST_DDDMMAAAA.ZIP",
        delay=_d("eod", "file published after the close; imported when the user drops it into IMPORT", "docs"),
        revision="a re-import replaces rows by (ticker, date); bars are restated to today's shares with brapi share events (docs/contracts.md)",
        fallback=[], alternatives=["brapi"], fallback_note="no automatic fallback: the import is the data; brapi bars cover the last sessions and its events restate the raw bars",
        cache=[], cache_note="no cache: the import is the data",
        rate=_r("none: nothing is requested", None),
        policy=_p("user_import", "allowed", PUBLIC, [PRICES], "B3 data may not be collected automatically: manual import only"),
        existing_tests=["test_cotahist_screen.py"], fixtures_gap="fixed-width 245-byte records; covered by test_cotahist_screen.py",
        canary_gap="manual source, never fetched by the app; a canary would be an automatic collection",
        unverified=[]),

    "b3bdi": dict(
        name="B3 Boletim Diário", kind="market_data", registered=True,
        modules=["sources/b3_bdi.py"],
        endpoints=["https://arquivos.b3.com.br/bdi"],
        auth="none", auth_note="public JSON tables, no login",
        coverage="Securities lending (SI), instrument registry, fixed income (DEB/RELS), flow and liquidity tables",
        delay=_d("eod", "GET /bdi/table/workday gives the last session with published tables", "code"),
        revision="a past date's table is immutable once published (PAST_TTL 30 days); the current one is refreshed every 6 h",
        fallback=[], fallback_note="none",
        cache=[_c("sources/b3_bdi.py:RECENT_TTL", 21600), _c("sources/b3_bdi.py:PAST_TTL", 2592000)],
        rate=_r("take above ~1000 rows answers HTTP 400 (module docstring)"),
        policy=_p("sqlite_and_raw_cache", "personal_use", PUBLIC, [r"^/api/si$", r"^/api/deb$"], "dados públicos B3; uso pessoal"),
        existing_tests=["test_lending.py", "test_debentures.py"], fixtures_gap="table JSON covered by test_lending.py / test_debentures.py",
        canary="b3_bdi",
        unverified=[]),

    "anbima": dict(
        name="ANBIMA debêntures", kind="market_data", registered=True,
        modules=["debentures.py"],
        endpoints=["https://www.anbima.com.br/pt_br/informar/taxas-de-debentures.htm", "https://www.anbima.com.br/informacoes/vna/vna.asp"],
        auth="none", auth_note="public pages / files",
        coverage="Indicative rates and PU of debentures, last 5 business days, history kept locally; VNA of federal bonds",
        delay=_d("eod", "daily indicative values published after the close (not measured)"),
        revision="history is kept locally; a restated indicative value for a past day is not re-fetched (unverified)",
        fallback=[], fallback_note="none",
        cache=[_c("tesouro.py:ANBIMA_TTL", 21600)],
        rate=_r(None),
        policy=_p("sqlite_cache", "personal_use", PUBLIC, [r"^/api/deb$", r"^/api/vna$"], "dados públicos ANBIMA"),
        existing_tests=["test_debentures.py", "test_tesouro.py"], fixtures_gap="covered by the existing tests",
        canary="anbima",
        unverified=["delay", "revision"]),

    "snd": dict(
        name="debentures.com.br (SND)", kind="market_data", registered=True,
        modules=["debentures.py"],
        endpoints=["https://www.debentures.com.br/"],
        auth="none", auth_note="public site",
        coverage="Characteristics of debenture issues",
        delay=_d("irregular", "as issues are registered; 24 h cache"),
        revision="issue characteristics may be amended; refetched when the 24 h cache expires",
        fallback=[], fallback_note="none",
        cache=[_c("debentures.py:SND_TTL", 86400)],
        rate=_r(None),
        policy=_p("sqlite_cache", "personal_use", PUBLIC, [r"^/api/deb/([A-Za-z0-9]+)$"], "dados públicos SND"),
        existing_tests=["test_debentures.py"], fixtures_gap="covered by test_debentures.py",
        canary="snd",
        unverified=["delay"]),

    # ---------------- United States
    "fred": dict(
        name="FRED (St. Louis Fed)", kind="macro", registered=True,
        modules=["sources/fred.py", "vintages.py"],
        endpoints=["https://api.stlouisfed.org/fred/series/observations"],
        auth="key_required", auth_note="FRED_API_KEY as an api_key query parameter (never logged: net redacts it)",
        coverage="US macro and rates; curated 8 series in the MACRO US panel plus any FRED series id; ALFRED vintages in VINT",
        delay=_d("scheduled", "per series: daily rates next business day, monthly series at the agency's release", "docs"),
        revision="rows are INSERT OR REPLACE by (series, date), so a revised value overwrites; real-time vintages via VINT / ALFRED",
        fallback=[], fallback_note="none: only the stale cache of the same source",
        cache=[_c("sources/fred.py:TTL", 21600)],
        rate=_r("120 requests/minute per key (FRED docs, vintages.py comment)", min_interval={"ALFRED": 0.5}),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [SERIES, r"^/api/vint$"], "termos FRED; some series carry third-party copyright (unverified per series)"),
        fixtures="fred", canary="fred",
        unverified=["coverage", "policy"]),

    "edgar": dict(
        name="SEC EDGAR", kind="filings", registered=True,
        modules=["sources/edgar.py", "sources/edgar13f.py", "sources/edgar_form4.py", "sources/edgar_frames.py", "sources/edgar_fts.py",
                 "sources/kpi8k.py"],
        endpoints=["https://data.sec.gov/api/xbrl/companyfacts/CIK{cik 010d}.json", "https://data.sec.gov/submissions/CIK{cik 010d}.json",
                   "https://data.sec.gov/api/xbrl/frames", "https://www.sec.gov/files/company_tickers.json", "https://www.sec.gov/Archives/edgar/data/",
                   "https://efts.sec.gov/LATEST/search-index", "https://www.sec.gov/search-filings/standard-industrial-classification-sic-code-list"],
        auth="key_required", auth_note="SEC_USER_AGENT (name + e-mail) as the User-Agent header, as the SEC requires",
        coverage="US tickers, profiles, 10-K/10-Q XBRL company facts and frames (one concept across filers), filings index, Form 4 insiders, 13F data sets, fails-to-deliver, 8-K item 2.02 earnings releases (EX-99.1 operating KPIs for ALTD, sources/kpi8k.py)",
        delay=_d("scheduled", "XBRL facts appear after the filing is accepted; companyfacts is cached for a day here", "docs"),
        revision="companyfacts keeps every filing of a period: the latest filed value wins and restated=True when values differ (code)",
        fallback=[], fallback_note="none: SEC is the only filings source; stale file cache is served when a refresh fails",
        cache=[_c("sources/edgar_form4.py:DOC_TTL", 315360000), _c("sources/edgar_form4.py:PAGE_TTL", 2592000), _c("sources/edgar_frames.py:SHORT_TTL", 86400), _c("sources/edgar_frames.py:LONG_TTL", 2592000), _c("sources/edgar.py:DAY", 86400, "ttl (companyfacts 1 DAY, tickers 7 DAY, inline)"),
               _c("sources/edgar_fts.py:TTL", 3600), _c("sources/edgar_fts.py:CLOSED_TTL", 604800), _c("sources/edgar_fts.py:SIC_TTL", 2592000),
               _c("sources/kpi8k.py:INDEX_TTL", 315360000, "ttl (8-K filing index pages; the EX-99.1 exhibit is read transiently, never kept)")],
        rate=_r("10 requests/second (SEC fair access)", min_interval={"SEC EDGAR": 0.11}),
        policy=_p("raw_file_cache", "allowed", PUBLIC, [FIN], "domínio público"),
        fixtures="edgar", canary="sec",
        unverified=[]),

    "tiingo": dict(
        name="Tiingo", kind="market_data", registered=True,
        modules=["sources/tiingo.py"],
        endpoints=["https://api.tiingo.com"],
        auth="key_required", auth_note="TIINGO_API_KEY as a Token header",
        coverage="US daily prices (adjusted and raw), dividends and splits; IEX intraday",
        delay=_d("eod", "end-of-day bars; the IEX feed is intraday (not measured)", "docs"),
        revision="adj_close is restated by Tiingo on every corporate action; the refetch overwrites by (ticker, date)",
        fallback=[_fb('polygon', 'barras diárias US', 'markets.py', 'bars, src = polygon.daily(r.symbol, since), polygon.LABEL'),
                  _fb('yahoo', 'barras diárias US', 'markets.py', 'h = yahoo.unadjust(yahoo.history(r.symbol, since))')],
        fallback_note="when Tiingo has no key or fails: Polygon (if keyed), then Yahoo; a 6 h stamp avoids retrying (markets._us_fallback)",
        cache=[_c("sources/tiingo.py:TTL", 21600), _c("sources/tiingo.py:IEX_HIST_TTL", 21600), _c("markets.py:US_FALLBACK_TTL", 21600)],
        rate=_r("free plan: 50 symbols/hour and 1000 requests/day (Tiingo docs, not re-checked)", min_interval={"Tiingo": 0.2}),
        policy=_p("sqlite_cache", "personal_use", PUBLIC, [PRICES], "uso pessoal (plano gratuito)"),
        existing_tests=["test_market_sources.py"], fixtures_gap="keyed source; refresh() writes sqlite directly (covered by test_market_sources.py)",
        canary_gap="keyed: the canary has no Tiingo secret",
        unverified=["rate"]),

    "finnhub": dict(
        name="Finnhub", kind="market_data", registered=True,
        modules=["sources/finnhub.py"],
        endpoints=["https://finnhub.io/api/v1"],
        auth="key_required", auth_note="FINNHUB_API_KEY as a token parameter",
        coverage="US live quote, profile, metrics, analyst recommendations, company and market news",
        delay=_d("realtime", "free plan quotes are real time for US stocks (Finnhub docs); not re-checked", "docs"),
        revision="none stored: live quote and consensus are re-read",
        fallback=[], fallback_note="none",
        cache=[], cache_note="short per-call caches inside finnhub.py (not constants)",
        rate=_r("free plan 60 calls/minute (Finnhub docs, not re-checked)", min_interval={"Finnhub": 0.25}),
        policy=_p("sqlite_cache", "personal_use", PERSONAL, [r"^/api/ern$"], "termos Finnhub (plano gratuito: uso pessoal)"),
        fixtures_gap="keyed source; no pure parse function", canary_gap="keyed: the canary has no Finnhub secret",
        unverified=["rate", "cache", "delay"]),

    "alpaca": dict(
        name="Alpaca Market Data", kind="market_data", registered=True,
        modules=["sources/alpaca.py", "bidask.py"],
        endpoints=["https://data.alpaca.markets/v2/stocks/{symbol}/quotes/latest"],
        auth="key_required", auth_note="ALPACA_API_KEY_ID + ALPACA_API_SECRET_KEY in the APCA-API-KEY-ID / APCA-API-SECRET-KEY headers",
        coverage="latest bid / ask of US stocks for the security header; free plan = IEX feed only (IEX top of book, not the consolidated NBBO)",
        delay=_d("realtime", "IEX quotes in real time on the free Basic plan (Alpaca docs); not re-checked", "docs"),
        revision="none stored: each quote is re-read",
        fallback=[], fallback_note="none: without a key the header shows bid / ask as not given, with a note",
        cache=[_c("bidask.py:MEMO_S", 15, "ttl (memory)")], cache_note="in-memory memo per security (bidask.py)",
        rate=_r("free plan 200 calls/minute (Alpaca docs, not re-checked)"),
        policy=_p("memory_only", "personal_use", PUBLIC, [r"^/api/bidask/([A-Za-z0-9._\-=^]{1,40})$"], "termos Alpaca Market Data (plano gratuito: uso pessoal)"),
        existing_tests=["test_bidask.py"], fixtures_gap="answer shape copied from the Alpaca docs inside test_bidask.py", canary_gap="keyed: the canary has no Alpaca secret",
        unverified=["rate", "delay"]),

    "polygon": dict(
        name="Polygon.io (Massive)", kind="market_data", registered=True,
        modules=["sources/polygon.py"],
        endpoints=["https://api.massive.com", "https://api.polygon.io"],
        auth="key_required", auth_note="POLYGON_API_KEY as a Bearer header",
        coverage="US daily raw bars, dividends and splits (free plan: ~2 years of history, end of day)",
        delay=_d("eod", "end-of-day on the free plan", "code"),
        revision="raw (as-traded) bars only; splits and dividends come as events",
        fallback=[_fb('yahoo', 'barras diárias US', 'markets.py', 'h = yahoo.unadjust(yahoo.history(r.symbol, since))')], fallback_note="in the US bars route Yahoo is tried when Polygon has no key, fails or returns no bars",
        cache=[_c("sources/polygon.py:DAILY_TTL", 21600), _c("sources/polygon.py:REF_TTL", 86400)],
        rate=_r("free plan 5 requests/minute", code=[_c("sources/polygon.py:BLOCK_UP_TO", 2.0, "rate")]),
        policy=_p("sqlite_cache", "personal_use", PUBLIC, [PRICES], "termos Massive/Polygon (plano gratuito)"),
        fixtures="polygon", canary_gap="keyed: the canary has no Polygon secret",
        unverified=[]),

    "yahoo": dict(
        name="Yahoo Finance (não oficial)", kind="market_data", registered=True,
        modules=["sources/yahoo.py", "sources/yahoofut.py"],
        endpoints=["https://query1.finance.yahoo.com", "https://query2.finance.yahoo.com", "https://fc.yahoo.com"],
        auth="none", auth_note="unofficial endpoints, browser-like headers; no key. quoteSummary (EEG) needs an anonymous session: the A3 cookie from fc.yahoo.com and a crumb, memory only",
        coverage="Daily prices of any exchange (<symbol>.YF), dividends and splits, intraday, symbol search; US fallback; analyst consensus (EPS trend 0/7/30/60/90 days, revenue, last 4 quarters actual vs estimate) for EEG",
        delay=_d("delayed", "exchange-dependent (typically 15 min on free quotes); not measured", "unverified"),
        revision="a repeated date keeps the last row; adj_close shifts after each dividend (parse_chart); the refetch overwrites",
        fallback=[], fallback_note="Yahoo is the last-resort fallback for US ids; nothing behind it",
        cache=[_c("sources/yahoo.py:HIST_TTL", 21600), _c("sources/yahoo.py:RECENT_TTL", 900), _c("sources/yahoo.py:SEARCH_TTL", 86400), _c("sources/yahoo.py:SUMMARY_TTL", 21600), _c("sources/yahoo.py:CRUMB_TTL", 3600)],
        rate=_r("none documented (unofficial); 0.3 s gap in code", min_interval={"Yahoo Finance": 0.3}),
        policy=_p("sqlite_cache", "personal_use", PUBLIC, [PRICES, r"^/api/perps$", r"^/api/eeg/([A-Za-z0-9.\-]+)$", r"^/api/ratefut$", r"^/api/swpc/vol$"], "API não oficial; termos do Yahoo restringem uso automatizado; só uso pessoal"),
        fixtures="yahoo", canary="yahoo_qs",
        unverified=["delay"]),

    "cboe": dict(
        name="Cboe índices de volatilidade", kind="market_data", registered=True,
        modules=["sources/cboe.py"],
        endpoints=["https://cdn.cboe.com/api/global/delayed_quotes/options/{sym}.json",
                   "https://cdn.cboe.com/data/us/futures/market_statistics/historical_data/VX/VX_{exp}.csv"],
        auth="none", auth_note="public CDN files",
        coverage="US delayed option chains, VIX-family history, VX futures history",
        delay=_d("delayed", "chains are delayed quotes (Cboe's own label)", "code"),
        revision="a settled VX contract file is immutable (VX_DONE_TTL 1 year)",
        fallback=[], fallback_note="none",
        cache=[_c("sources/cboe.py:CHAIN_TTL", 900), _c("sources/cboe.py:VX_LIVE_TTL", 10800), _c("sources/cboe.py:VX_DONE_TTL", 31536000)],
        rate=_r(None),
        policy=_p("sqlite_and_raw_cache", "personal_use", PUBLIC, [r"^/api/vxc$"], "dados públicos Cboe; uso pessoal"),
        existing_tests=["test_optionsus.py"], fixtures_gap="covered by test_optionsus.py",
        canary="cboe",
        unverified=[]),

    "finra_regsho": dict(
        name="FINRA Reg SHO", kind="market_data", registered=False, modules=["sources/finra_volume.py"],
        endpoints=["https://cdn.finra.org/equity/regsho/daily/{venue}shvol{day}.txt"],
        auth="none", auth_note="public daily volumes, no key",
        coverage="NMS consolidated FINRA-reported off-exchange volume, individual FINRA facilities and OTC equity",
        delay=_d("eod", "FINRA daily files after regular trading hours", "docs"),
        revision="Day files are refreshed when the cache expires", fallback=[], fallback_note="none",
        cache=[_c("sources/finra_volume.py:TTL", 604800)], rate=_r(None),
        policy=_p("raw_file_cache", "personal_use", PUBLIC, [r"^/api/si/([A-Za-z0-9.\-]+)/volume$"],
                  "FINRA public data, personal use"),
        existing_tests=["test_posfactor.py"], fixtures_gap="covered by test_posfactor.py", canary_gap="no scheduled canary",
        unverified=[]),
    "edgar_nport": dict(
        name="SEC Form N-PORT", kind="filings", registered=False, modules=["sources/edgarnport.py"],
        endpoints=["https://www.sec.gov/data-research/sec-markets-data/form-n-port-data-sets",
                   "https://www.sec.gov/files/dera/data/form-n-port-data-sets/"],
        auth="key_required", auth_note="SEC_USER_AGENT identifying the requester, shared with EDGAR",
        coverage="Publicly disseminated holdings filed by US registered funds and ETFs",
        delay=_d("scheduled", "quarterly bulk release; dates are from each filing", "docs"),
        revision="Latest public snapshot by fund series within the release; amendments supersede originals",
        fallback=[], fallback_note="Ticker lookup uses the SEC Fails-to-Deliver mapping when holdings omit the ticker",
        cache=[_c("sources/edgarnport.py:TTL", 43200, "release index")], rate=_r("10 requests/second (SEC fair access)", min_interval={"SEC EDGAR": 0.11}),
        policy=_p("raw_file_cache", "allowed", PUBLIC, [r"^/api/fhldu$"], "SEC public filings cached by release with a DuckDB index"),
        existing_tests=["test_posfactor.py"], fixtures_gap="covered by test_posfactor.py", canary_gap="no scheduled canary",
        unverified=[]),
    "fama_french": dict(
        name="Kenneth R. French Data Library", kind="market_data", registered=False, modules=["sources/fama_french.py"],
        endpoints=["https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/"],
        auth="none", auth_note="public research files, no key",
        coverage="US daily and monthly 3F, 5F and momentum; developed daily and emerging monthly factors",
        delay=_d("scheduled", "current research returns released monthly; daily observations in separate files", "docs"),
        revision="Current research series can incorporate revised underlying return data",
        fallback=[], fallback_note="none", cache=[_c("sources/fama_french.py:TTL", 86400)], rate=_r(None),
        policy=_p("raw_file_cache", "personal_use", PUBLIC, [r"^/api/fama-french$"], "local research with source attribution"),
        existing_tests=["test_posfactor.py"], fixtures_gap="covered by test_posfactor.py", canary_gap="no scheduled canary",
        unverified=[]),

    "finra": dict(
        name="FINRA short interest and OTC (ATS) transparency", kind="market_data", registered=True,
        modules=["sources/finra.py", "sources/finra_ats.py"],
        endpoints=["https://api.finra.org/data/group/otcMarket/name/consolidatedShortInterest",
                   "https://api.finra.org/data/group/otcMarket/name/weeklySummary"],
        auth="none", auth_note="public data API, no key",
        coverage="Semi-monthly consolidated short interest of US equities; weekly ATS (per venue) and non-ATS OTC volume per US stock",
        delay=_d("scheduled", "short interest published twice a month for the settlement date (FINRA calendar); OTC transparency weekly, NMS Tier 1 about 2 weeks and Tier 2 about 4 weeks after the week", "docs"),
        revision="FINRA may restate a settlement date or a week; refetched when the cache expires",
        fallback=[], fallback_note="none",
        cache=[_c("sources/finra.py:TTL", 43200), _c("sources/finra_ats.py:TTL", 43200)],
        rate=_r(None),
        policy=_p("sqlite_cache", "personal_use", PUBLIC, [r"^/api/si/([A-Za-z0-9.\-]+)$", r"^/api/ats/([A-Za-z0-9.\-]+)$"], "termos FINRA (dados públicos)"),
        existing_tests=["test_lending.py", "test_finra_ats.py"], fixtures_gap="covered by test_lending.py and test_finra_ats.py",
        canary="finra",
        unverified=["delay", "revision"]),

    "finra_trace_api": dict(
        name="FINRA TRACE monthly volume and Query API", kind="market_data", registered=True,
        modules=["sources/finra_trace.py"],
        endpoints=["https://cdn.finra.org/trace/volume/monthly/", "https://api.finra.org/data/group/fixedIncomeMarket/name/",
                   "https://ews.fip.finra.org/fip/rest/ews/oauth2/access_token"],
        auth="key_required", auth_note="monthly XLSX keyless; Query API requires FINRA credentials and terms (authenticated calls not live-tested)",
        coverage="monthly corporate, agency and securitized volume; authenticated daily corporate, agency and 144A breadth and Treasury volume",
        delay=_d("scheduled", "monthly report on the third business day; breadth after close; Treasury aggregate next day", "docs"),
        revision="FINRA may correct published numbers",
        fallback=[], fallback_note="FINRA website links for most active corporate bonds and CUSIP lookup",
        cache=[_c("sources/finra_trace.py:TTL", 43200)],
        rate=_r(None),
        policy=_p("sqlite_and_raw_cache", "personal_use", NEVER, [r"^/api/trace$"],
                  "FINRA Data, personal non-commercial use only; no redistribution. Query API data displayed on demand."),
        existing_tests=["test_ratescredit.py"], fixtures_gap="XLSX cell layout and Query API examples",
        canary_gap="no automated canary", unverified=["coverage"]),

    "bcb_ifdata": dict(
        name="BCB IF.data", kind="filings", registered=False,
        modules=["sources/ifdata.py"],
        endpoints=["https://olinda.bcb.gov.br/olinda/servico/IFDATA", "https://www3.bcb.gov.br/ifdata/rest/"],
        auth="none", auth_note="public IF.data portal JSON; Olinda directory online, value functions returned HTTP 500",
        coverage="nine listed Brazilian bank groups since 2023 Q3, prudential statements and capital, SCR ratings and instrument portfolios",
        delay=_d("scheduled", "quarterly following publication by BCB", "docs"),
        revision="BCB updates the last four quarters with December releases and may revise reports",
        fallback=[], fallback_note="official portal JSON is the primary runtime path",
        cache=[_c("sources/ifdata.py:TTL", 86400), _c("sources/ifdata.py:QUARTER_TTL", 604800)],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/banks$"], "public BCB IF.data; cite source and period"),
        existing_tests=["test_ratescredit.py"], fixtures_gap="portal report IDs and storage format verified live",
        canary_gap="no automated canary", unverified=[]),

    "bls": dict(
        name="BLS (Bureau of Labor Statistics)", kind="macro", registered=True,
        modules=["sources/bls.py"],
        endpoints=["https://api.bls.gov/publicAPI/v2/timeseries/data/"],
        auth="key_optional", auth_note="BLS_API_KEY in the POST body (registrationkey); without it 25 queries/day, 10 years per query",
        coverage="CPI/PPI, payrolls, unemployment, JOLTS, wages, productivity (SERIES BLS:<id>)",
        delay=_d("scheduled", "at the BLS release calendar; monthly", "docs"),
        revision="BLS sends the latest revised value for each period; annual averages (M13/Q05/S03) are dropped when sub-annual values exist",
        fallback=[], alternatives=["fred"], fallback_note="no automatic fallback; FRED mirrors many BLS series (manual choice)",
        cache=[_c("sources/bls.py:TTL_DEFAULT", 43200), _c("sources/bls.py:TTL", 604800, key="A")],
        rate=_r("without key 25 queries/day; with key 500/day (module docstring)"),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [SERIES], "domínio público (governo dos EUA)"),
        fixtures="bls", canary_gap="shares a 25/day anonymous quota: a nightly call would eat the user's budget",
        unverified=[]),

    "bea": dict(
        name="BEA (Bureau of Economic Analysis)", kind="macro", registered=True,
        modules=["sources/bea.py"],
        endpoints=["https://apps.bea.gov/api/data"],
        auth="key_required", auth_note="BEA_API_KEY (UserID) as a query parameter",
        coverage="NIPA national accounts: GDP, deflators, PCE and core, personal income and saving",
        delay=_d("scheduled", "at the BEA release calendar; advance/second/third GDP estimates", "docs"),
        revision="GDP and PCE are revised in later releases; the refetch replaces the series (cache by frequency)",
        fallback=[], alternatives=["fred"], fallback_note="no automatic fallback",
        cache=[_c("sources/bea.py:TTL", 43200, key="Q"), _c("sources/bea.py:TTL", 604800, key="A")],
        rate=_r("100 requests/minute, 100 MB/minute (BEA docs, not re-checked)"),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [SERIES], "domínio público (governo dos EUA); termos da API BEA"),
        fixtures_gap="keyed; parse is interleaved with the NIPA table fetch", canary_gap="keyed",
        unverified=["rate"]),

    "eia": dict(
        name="EIA (Energy Information Administration)", kind="macro", registered=True,
        modules=["sources/eia.py"],
        endpoints=["https://api.eia.gov/v2"],
        auth="key_required", auth_note="EIA_API_KEY as an api_key query parameter",
        coverage="WTI/Brent, Henry Hub, weekly stocks, retail gasoline/diesel, electricity",
        delay=_d("scheduled", "weekly petroleum status on Wednesdays; daily spot prices with a lag", "docs"),
        revision="duplicate periods keep the last row; EIA revises weekly and monthly data in later releases",
        fallback=[], fallback_note="none",
        cache=[_c("sources/eia.py:TTL", 21600, key="D"), _c("sources/eia.py:TTL", 43200, key="W")],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [SERIES], "domínio público (governo dos EUA)"),
        fixtures="eia", canary_gap="keyed",
        unverified=[]),

    "fiscaldata": dict(
        name="US Treasury FiscalData", kind="macro", registered=True,
        modules=["sources/fiscaldata.py", "sources/treasury_auctions.py"],
        endpoints=["https://api.fiscaldata.treasury.gov/services/api/fiscal_service", "https://www.treasurydirect.gov/TA_WS/securities"],
        auth="none", auth_note="open API, no key",
        coverage="Debt to the penny, TGA, average interest rates, Monthly Treasury Statement, Treasury auction results",
        delay=_d("scheduled", "debt daily with a business-day lag; auctions list lags 3–4 weeks, merged with TreasuryDirect's recent window", "code"),
        revision="a repeated record_date keeps the last row; MTS is restated month by month",
        fallback=[], fallback_note="auctions: TreasuryDirect covers FiscalData's lag (RECENT_DAYS = 45)",
        cache=[_c("sources/fiscaldata.py:TTL", 21600, key="D"), _c("sources/fiscaldata.py:TTL", 43200, key="M"),
               _c("sources/treasury_auctions.py:TTL_RECENT", 1800), _c("sources/treasury_auctions.py:TTL_HIST", 43200)],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [SERIES, r"^/api/auct/us$"], "domínio público (governo dos EUA)"),
        fixtures="fiscaldata", canary="fiscaldata",
        unverified=[]),

    "cftc": dict(
        name="CFTC Commitments of Traders", kind="macro", registered=True,
        modules=["sources/cftc.py"],
        endpoints=["https://publicreporting.cftc.gov/resource"],
        auth="none", auth_note="Socrata public datasets, no key",
        coverage="Weekly futures-only positions: legacy, disaggregated, TFF; curated contract universe; every legacy contract (COTR)",
        delay=_d("scheduled", "reports dated the Tuesday, released on Friday (CFTC schedule)", "docs"),
        revision="CFTC may re-release a report; the refetch replaces rows by report date",
        fallback=[], fallback_note="none",
        cache=[_c("sources/cftc.py:TTL", 43200)],
        rate=_r("Socrata throttles anonymous clients (unverified)"),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/cftc/screen$", r"^/api/cftc/cot$"], "domínio público (governo dos EUA)"),
        existing_tests=["test_cotscreen.py"], fixtures_gap="covered by test_cotscreen.py", canary="cftc",
        unverified=["rate"]),

    # ---------------- global macro (SERIES providers)
    "worldbank": dict(
        name="Banco Mundial (WDI)", kind="macro", registered=True,
        modules=["sources/worldbank.py"],
        endpoints=["https://api.worldbank.org/v2"],
        auth="none", auth_note="open API",
        coverage="~1 500 annual development indicators by country (SERIES WB:)",
        delay=_d("scheduled", "annual data; the latest year lands months later", "docs"),
        revision="past years are revised silently; the series is cached 7 days and replaced whole",
        fallback=[], alternatives=["dbnomics"], fallback_note="no automatic fallback; DBnomics also carries World Bank data (manual)",
        cache=[_c("sources/worldbank.py:DAY", 86400, "ttl (7 DAY, inline)")],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [SERIES], "CC BY 4.0"),
        fixtures="worldbank", existing_tests=["test_wb_dbn.py"], canary="worldbank",
        unverified=[]),

    "dbnomics": dict(
        name="DBnomics", kind="macro", registered=True,
        modules=["sources/dbnomics.py"],
        endpoints=["https://api.db.nomics.world/v22"],
        auth="none", auth_note="open API",
        coverage="Aggregator of ~90 providers (IMF, OECD, Eurostat, ECB, BIS, ILO…)",
        delay=_d("scheduled", "the provider's own cadence plus DBnomics's crawl lag", "docs"),
        revision="DBnomics keeps provider revisions as new versions; this client reads the latest only",
        fallback=[], fallback_note="none",
        cache=[_c("sources/dbnomics.py:TTL", 21600, key="D"), _c("sources/dbnomics.py:TTL", 43200, key="M")],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [SERIES], "licence of each original provider; cite the source"),
        existing_tests=["test_wb_dbn.py"], fixtures_gap="id resolution is network driven; covered by test_wb_dbn.py", canary="dbnomics",
        unverified=[]),

    "eurostat": dict(
        name="Eurostat", kind="macro", registered=True,
        modules=["sources/eurostat.py", "sources/sdmx.py", "wma_datasets.py"],
        endpoints=["https://ec.europa.eu/eurostat/api/dissemination/sdmx/2.1"],
        auth="none", auth_note="open API",
        coverage="EU and euro-area statistics: HICP, GDP, unemployment, rates, debt (SERIES ESTAT:)",
        delay=_d("scheduled", "Eurostat release calendar", "docs"),
        revision="datasets are revised in place; the client reads the current vintage",
        fallback=[], alternatives=["dbnomics"], fallback_note="no automatic fallback",
        cache=[_c("sources/sdmx.py:TTL", 21600, key="D"), _c("sources/sdmx.py:TTL", 604800, key="A")],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [SERIES], "reuse with citation (Decisão 2011/833/UE)"),
        existing_tests=["test_sdmx_agencies.py"], fixtures_gap="covered by test_sdmx_agencies.py", canary="eurostat",
        unverified=[]),

    "oecd": dict(
        name="OCDE (SDMX)", kind="macro", registered=True,
        modules=["sources/oecd.py", "wes.py"],
        endpoints=["https://sdmx.oecd.org/public/rest"],
        auth="none", auth_note="open API",
        coverage="Composite leading indicators, inflation, quarterly GDP, unemployment, rates, Economic Outlook (SERIES OECD:)",
        delay=_d("scheduled", "OECD release calendar", "docs"),
        revision="Economic Outlook and CLI are revised; the client reads the current vintage",
        fallback=[], alternatives=["dbnomics"], fallback_note="no automatic fallback",
        cache=[_c("sources/sdmx.py:TTL", 43200, key="M")],
        rate=_r("about 20 queries/minute and 60/hour (OECD)", min_interval={"OECD": 3.0}),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [SERIES], "CC BY 4.0 on most data"),
        existing_tests=["test_sdmx_agencies.py"], fixtures_gap="covered by test_sdmx_agencies.py", canary="oecd",
        unverified=[]),

    "bis": dict(
        name="BIS (Banco de Compensações Internacionais)", kind="macro", registered=True,
        modules=["sources/bis.py"],
        endpoints=["https://stats.bis.org/api/v1"],
        auth="none", auth_note="open API (SDMX-JSON via the Accept header)",
        coverage="Policy rates of ~40 central banks, property prices, credit gaps, total credit, effective exchange rates",
        delay=_d("scheduled", "BIS release calendar", "docs"),
        revision="datasets are revised in place; the client reads the current vintage",
        fallback=[], alternatives=["dbnomics"], fallback_note="no automatic fallback",
        cache=[_c("sources/sdmx.py:TTL", 43200, key="Q")],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [SERIES, r"^/api/rfr/em$"], "free reuse with attribution"),
        existing_tests=["test_sdmx_agencies.py"], fixtures_gap="covered by test_sdmx_agencies.py", canary="bis",
        unverified=[]),

    # ---------------- crypto and prediction markets
    "coingecko": dict(
        name="CoinGecko", kind="market_data", registered=True,
        modules=["sources/coingecko.py"],
        endpoints=["https://api.coingecko.com/api/v3", "https://pro-api.coingecko.com/api/v3"],
        auth="key_optional", auth_note="COINGECKO_API_KEY: Demo keys use the public host (x-cg-demo-api-key), Pro keys the pro host",
        coverage="Coin profiles, market caps, crypto monitor, global dominance",
        delay=_d("delayed", "about a minute for prices (CoinGecko docs)", "docs"),
        revision="none: live values are re-read",
        fallback=[], fallback_note="none",
        cache=[], cache_note="global_stats caches 300 s (argument default, not a constant)",
        rate=_r("keyless: low limit; Demo about 30 calls/minute (CoinGecko docs, not re-checked)", min_interval={"CoinGecko": 1.0}),
        policy=_p("sqlite_cache", "personal_use", PUBLIC, [r"^/api/crypto/markets$", r"^/api/perps$"], "free plan: attribution 'Data by CoinGecko'"),
        existing_tests=["test_market_sources.py"], fixtures_gap="no pure parse function", canary_gap="keyless but shares a tiny anonymous quota",
        unverified=["rate", "delay"]),

    "coinbase": dict(
        name="Coinbase Exchange", kind="market_data", registered=True,
        modules=["sources/crypto.py"],
        endpoints=["https://api.exchange.coinbase.com/products/{pair}/candles"],
        auth="none", auth_note="public market data",
        coverage="Daily candles for USD/EUR/GBP/USDC pairs, 300-candle windows",
        delay=_d("realtime", "the current UTC day's candle is partial", "code"),
        revision="the open day's candle is rewritten at every refresh (INSERT OR REPLACE on the last 3 days)",
        fallback=[_fb('kraken', 'candles USD/EUR/GBP/USDC', 'sources/crypto.py', 'order = [("Coinbase", _coinbase), ("Kraken", kraken.candles), ("Binance", _binance)]'),
                  _fb('binance', 'candles USD/EUR/GBP/USDC', 'sources/crypto.py', 'order = [("Coinbase", _coinbase), ("Kraken", kraken.candles), ("Binance", _binance)]')],
        fallback_note="USD/EUR/GBP/USDC pairs: Coinbase, then Kraken, then Binance (crypto.refresh); candles only, not the SOURCES test ticker",
        cache=[_c("sources/crypto.py:TTL", 120)],
        rate=_r("documented public limit 10 requests/second (Coinbase docs, not re-checked)", min_interval={"Coinbase": 0.12}),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [PRICES], "dados públicos de mercado; terms for storing were not reviewed (crypto.py)"),
        fixtures="crypto_exchanges", canary="coinbase",
        unverified=["rate"]),

    "binance": dict(
        name="Binance", kind="market_data", registered=True,
        modules=["sources/crypto.py"],
        endpoints=["https://api.binance.com/api/v3/klines"],
        auth="none", auth_note="public market data",
        coverage="Daily candles for BRL/USDT/other quotes, up to 1000 days per call",
        delay=_d("realtime", "the current UTC day's candle is partial", "code"),
        revision="the open day's candle is rewritten at every refresh",
        fallback=[_fb('kraken', 'candles USDT/CAD/JPY/CHF/AUD', 'sources/crypto.py', 'order = [("Binance", _binance), ("Kraken", kraken.candles), ("Coinbase", _coinbase)]'),
                  _fb('coinbase', 'candles USDT/CAD/JPY/CHF/AUD', 'sources/crypto.py', 'order = [("Binance", _binance), ("Kraken", kraken.candles), ("Coinbase", _coinbase)]'),
                  _fb('coinbase', 'candles BRL e demais', 'sources/crypto.py', 'order = [("Binance", _binance), ("Coinbase", _coinbase)]')],
        fallback_note="BRL/other quotes: Binance, then Coinbase (Kraken lists no BRL pair); USDT/CAD/JPY/CHF/AUD: Binance, Kraken, Coinbase",
        cache=[_c("sources/crypto.py:TTL", 120)],
        rate=_r("request weight limits per IP (Binance docs, not re-checked)", min_interval={"Binance": 0.05}),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [PRICES], "dados públicos de mercado; api.binance.com may be geo-blocked in some countries (unverified)"),
        fixtures="crypto_exchanges", canary_gap="api.binance.com answers HTTP 451 from US-hosted CI runners (unverified); Coinbase is the canary for this route",
        unverified=["rate", "policy"]),

    "kraken": dict(
        name="Kraken", kind="market_data", registered=True,
        modules=["sources/kraken.py"],
        endpoints=["https://api.kraken.com/0/public"],
        auth="none", auth_note="public REST",
        coverage="Daily candles (last 720 days) for USD/EUR/GBP/USDT/USDC/CAD/JPY/CHF/AUD pairs, 24 h ticker",
        delay=_d("realtime", "the current UTC day's candle is partial", "code"),
        revision="the open day's candle is rewritten at every refresh",
        fallback=[_fb('binance', 'candles USD/EUR/GBP/USDC', 'sources/crypto.py', 'order = [("Coinbase", _coinbase), ("Kraken", kraken.candles), ("Binance", _binance)]'),
                  _fb('coinbase', 'candles USDT/CAD/JPY/CHF/AUD', 'sources/crypto.py', 'order = [("Binance", _binance), ("Kraken", kraken.candles), ("Coinbase", _coinbase)]')],
        fallback_note="in the candles route only (crypto.refresh): after Kraken a USD pair tries Binance, a USDT pair tries Coinbase; the ticker has no fallback",
        cache=[_c("sources/kraken.py:PAIRS_TTL", 604800)],
        rate=_r("roughly one call per second (module docstring)", min_interval={"Kraken": 1.0}),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [PRICES], "dados públicos de mercado"),
        fixtures="kraken", canary="kraken",
        unverified=[]),

    "defillama": dict(
        name="DefiLlama", kind="market_data", registered=True,
        modules=["sources/defillama.py", "defi.py"],
        endpoints=["https://api.llama.fi", "https://stablecoins.llama.fi", "https://yields.llama.fi"],
        auth="none", auth_note="free public API; bridges and categories are Pro only (HTTP 402) and not used",
        coverage="DeFi TVL (total and by chain), protocols, stablecoins, DEX volume, fees/revenue, yield pools",
        delay=_d("realtime", "TVL is recomputed hourly or so by DefiLlama (not measured)", "unverified"),
        revision="TVL history is recomputed by the provider; one point per day, the last of the day wins (parse_history)",
        fallback=[], fallback_note="stale cache on failure",
        cache=[_c("defi.py:TTL_TVL", 3600), _c("defi.py:TTL_CHAINS", 1800), _c("defi.py:TTL_PROTOCOLS", 1800), _c("defi.py:TTL_POOLS", 3600)],
        cache_note="/protocols (~10 MB) and /pools (~11 MB) are reduced before caching, never stored raw",
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/defi/tvl$", r"^/api/defi/protocols$"], "API pública gratuita (dados abertos DefiLlama)"),
        existing_tests=["test_defi.py"], fixtures="defillama", canary="defillama",
        unverified=["delay"]),

    "altme": dict(
        name="alternative.me Fear & Greed", kind="market_data", registered=True,
        modules=["sources/altme.py"],
        endpoints=["https://api.alternative.me/fng/"],
        auth="none", auth_note="free API; attribution 'Fonte: alternative.me' next to the data",
        coverage="Daily crypto Fear & Greed index (0–100) since 2018-02",
        delay=_d("realtime", "one value per UTC day, the open day's value moves; time_until_update tells the next change", "code"),
        revision="today's value is overwritten while the day is open (the parser keeps one point per day)",
        fallback=[], fallback_note="none",
        cache=[_c("defi.py:TTL_FNG", 3600)],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/defi/fng$"], "atribuição à alternative.me"),
        fixtures="altme", canary="altme",
        unverified=[]),

    "kalshi": dict(
        name="Kalshi", kind="market_data", registered=True,
        modules=["sources/kalshi.py"],
        endpoints=["https://api.elections.kalshi.com/trade-api/v2"],
        auth="none", auth_note="public market-data API, read only",
        coverage="Prediction markets: Fed/FOMC, CPI, GDP, jobs, Copom, politics, crypto — probabilities, book, history",
        delay=_d("realtime", "live quotes", "code"),
        revision="quotes are overwritten; markets settle and drop out of the active list",
        fallback=[], alternatives=["polymarket"], fallback_note="PRED shows both venues side by side; no automatic substitution",
        cache=[_c("sources/kalshi.py:EVENTS_TTL", 120), _c("sources/kalshi.py:EVENT_TTL", 60), _c("sources/kalshi.py:CATALOG_TTL", 86400),
               _c("sources/kalshi.py:HIST_TTL", 300), _c("sources/kalshi.py:BOOK_TTL", 60)],
        rate=_r("unverified"),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/pred/markets$"], "API pública de dados de mercado"),
        existing_tests=["test_pred.py"], fixtures="kalshi", canary="kalshi",
        unverified=["rate"]),

    "polymarket": dict(
        name="Polymarket (previsões)", kind="market_data", registered=True,
        modules=["sources/polymarket_gamma.py"],
        endpoints=["https://gamma-api.polymarket.com", "https://clob.polymarket.com"],
        auth="none", auth_note="public Gamma / CLOB read APIs",
        coverage="Prediction markets: Fed, inflation, Brazil, politics, geopolitics, crypto — probabilities, book, history",
        delay=_d("realtime", "live quotes", "code"),
        revision="quotes are overwritten; closed markets drop out",
        fallback=[], alternatives=["kalshi"], fallback_note="PRED shows both venues; no automatic substitution",
        cache=[_c("sources/polymarket_gamma.py:LIST_TTL", 120), _c("sources/polymarket_gamma.py:EVENT_TTL", 60),
               _c("sources/polymarket_gamma.py:HIST_TTL", 300), _c("sources/polymarket_gamma.py:BOOK_TTL", 60)],
        rate=_r("unverified"),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/pred/markets$"], "API pública Gamma/CLOB (negociação restrita em algumas jurisdições)"),
        existing_tests=["test_pred.py"], fixtures="polymarket", canary="polymarket",
        unverified=["rate"]),

    "pmperps": dict(
        name="Polymarket Perps", kind="market_data", registered=True,
        modules=["sources/pmperps.py"],
        endpoints=["https://api.perpetuals.polymarket.com/v1"],
        auth="none", auth_note="public market data",
        coverage="Perpetuals: pre-IPO, stocks, indices, commodities, crypto — mark, oracle, funding, open interest, candles",
        delay=_d("realtime", "ticks cached 20 s", "code"),
        revision="quotes are overwritten",
        fallback=[], alternatives=["hyperliquid"], fallback_note="PERP lists both venues; no automatic substitution",
        cache=[_c("sources/pmperps.py:INSTR_TTL", 3600), _c("sources/pmperps.py:TICK_TTL", 20), _c("sources/pmperps.py:BARS_TTL", 120)],
        rate=_r("unverified"),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/perps$"], "API pública de dados de mercado"),
        existing_tests=["test_perps.py"], fixtures_gap="covered by test_perps.py", canary="pmperps",
        unverified=["rate"]),

    "hyperliquid": dict(
        name="Hyperliquid", kind="market_data", registered=True,
        modules=["sources/hyperliquid.py"],
        endpoints=["https://api.hyperliquid.xyz/info"],
        auth="none", auth_note="public info endpoint",
        coverage="Perpetuals on the main DEX and HIP-3 DEXes (stocks, indices, pre-IPO): mark, oracle, funding, candles; live order book (20 levels a side) and recent prints for DOM / TAS",
        delay=_d("realtime", "markets snapshot cached 40 s (the GMM payload polls every 60 s); order book 1 s and recent trades 4 s in memory (DOM / TAS)", "code"),
        revision="quotes are overwritten; delisted markets are flagged",
        fallback=[], alternatives=["pmperps"], fallback_note="PERP lists both venues; a stale snapshot of the same venue is served up to STALE_MAX old",
        cache=[_c("sources/hyperliquid.py:MARKETS_TTL", 40), _c("sources/hyperliquid.py:DEXS_TTL", 3600),
               _c("sources/hyperliquid.py:BOOK_TTL", 1.0), _c("sources/hyperliquid.py:TRADES_TTL", 4.0)],
        rate=_r("1200 weight per minute per IP (Hyperliquid docs)", code=[_c("sources/hyperliquid.py:LIMIT_PER_MIN", 1200, "rate")]),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/perps$", r"^/api/dom/([A-Za-z0-9._\-]+)$", r"^/api/tas/([A-Za-z0-9._\-]+)$"],
                  "API pública (info); livro e negócios só em memória"),
        existing_tests=["test_hyperliquid.py", "test_orderbook.py"], fixtures="hyperliquid", canary="hyperliquid",
        unverified=[]),

    # ---------------- calendars
    "forexfactory": dict(
        name="ForexFactory (não oficial)", kind="calendar", registered=True,
        modules=["sources/forexfactory.py", "globalcal.py"],
        endpoints=["https://nfs.faireconomy.media/ff_calendar_{week}.{ext}", "https://www.forexfactory.com/calendar"],
        auth="none", auth_note="unofficial weekly feed; no key",
        coverage="Weekly economic calendar for the G10 + China: time, impact, forecast, previous (no 'actual' column in the feed)",
        delay=_d("scheduled", "the week's file is published ahead; forecasts are updated by the provider", "docs"),
        revision="'previous' is revised by the provider between weeks; the client keeps no history",
        fallback=[], alternatives=["tradingview"], fallback_note="CAL GLOBAL merges both feeds (globalcal.load): when one fails its rows are missing and the other's are shown; nothing is substituted",
        cache=[_c("globalcal.py:FF_TTL", 3600)],
        rate=_r("hard request limit: at most once an hour, no polling (globalcal.py comment)"),
        policy=_p("sqlite_cache", "personal_use", PUBLIC, [r"^/api/calendar$"], "feed não oficial — uso pessoal, não distribuir"),
        fixtures="forexfactory", canary="forexfactory",
        unverified=[]),

    "tradingview": dict(
        name="TradingView (não oficial)", kind="calendar", registered=True,
        modules=["sources/tradingview_calendar.py", "sources/tradingview_scanner.py", "marketmap_us.py", "wsboards.py", "movers.py",
                 "reitus.py"],
        endpoints=["https://economic-calendar.tradingview.com/events", "https://scanner.tradingview.com/{market}/scan"],
        auth="none", auth_note="unofficial endpoints with Origin/Referer headers",
        coverage="Economic calendar of ~27 countries (actual, forecast, previous); equity screener of ~40 markets (GEQS); "
                 "members of 19 equity indices (S&P 500, Nasdaq-100, DJIA, Russell 2000, 9 European, 6 Asia-Pacific) with delayed quotes, market cap, float shares and sector for IMAP (marketmap_us.py)",
        delay=_d("realtime", "actual values appear within minutes of the release (not measured)", "unverified"),
        revision="'previous' carries the revised prior value; the client keeps no history",
        fallback=[], alternatives=["forexfactory"], fallback_note="CAL GLOBAL merges both feeds (globalcal.load): when one fails its rows are missing and the other's are shown; nothing is substituted",
        cache=[], cache_note="calendar weeks cached in sqlite by globalcal.py; TTL not a constant here (unverified)",
        rate=_r("unverified"),
        policy=_p("sqlite_cache", "personal_use", PUBLIC, [r"^/api/calendar$", r"^/api/geqs/meta$", r"^/api/mmap$"], "endpoints não oficiais — uso pessoal, não distribuir"),
        existing_tests=["test_global_calendar.py", "test_geqs.py", "test_marketmap_us.py", "test_wsboards.py"], fixtures="tradingview", canary="tradingview_cal",
        unverified=["delay", "rate", "cache"]),

    # ---------------- economics analyzers (WMA, ECFC, ECTR, CAL/ECO, ECST, FEDS/BECO; econ worktree 2026-12-03)
    "mospi": dict(
        name="MOSPI (IPC Índia)", kind="macro", registered=False,
        modules=["sources/mospi.py"],
        endpoints=["https://api.mospi.gov.in/api/cpi"],
        auth="none", auth_note="open API, no key",
        coverage="India CPI, All India Combined: 2012 base groups and subgroups (Jan-2013 to Dec-2025, series ended) and "
                 "2024 base COICOP 2018 divisions (from Jan-2025); indices and rates, no weights (hardcoded in wma_datasets.py)",
        delay=_d("scheduled", "monthly, about the 12th of the following month", "docs"),
        revision="the provisional month (status P) is replaced by the final index a month later; recent months are re-read every 12 h",
        fallback=[], fallback_note="none; a failed pull keeps the stale kv copy",
        cache=[_c("sources/mospi.py:TTL", 43200), _c("sources/mospi.py:PAST_TTL", 2592000)],
        rate=_r("at most 200 records per page"),
        policy=_p("sqlite_cache", "allowed", PERSONAL, [r"^/api/econ/wma$"], "Government Open Data License – India; the route is personal only for ds=US.SPEND once the Second Measure panel feeds are installed (ai_exposure PUBLIC_WHEN)"),
        existing_tests=["test_wma.py"], fixtures_gap="payload samples inside test_wma.py", canary_gap="no canary yet",
        unverified=["delay"]),
    "statjp": dict(
        name="Statistics Bureau of Japan (CPI)", kind="macro", registered=False,
        modules=["sources/statjp.py"],
        endpoints=["https://www.stat.go.jp/data/cpi/2020/csv/zmi2020aa.csv",
                   "https://www.stat.go.jp/data/cpi/2025/csv/zmi2025aa.csv"],
        auth="none", auth_note="public files",
        coverage="Japan CPI, all Japan, monthly: indices by group and item with yen weights, 2020 base (from Jan-2020) "
                 "and 2025 base (from Jan-2025)",
        delay=_d("scheduled", "monthly, around the 20th of the following month", "docs"),
        revision="files are replaced whole on each release",
        fallback=[], fallback_note="none; net.cached_file keeps the previous file when a download fails",
        cache=[_c("sources/statjp.py:TTL", 43200)],
        rate=_r(None),
        policy=_p("sqlite_and_raw_cache", "allowed", PERSONAL, [r"^/api/econ/wma$"],
                  "Government of Japan Standard Terms of Use (attribution); the route is personal only for ds=US.SPEND once the "
                  "Second Measure panel feeds are installed (ai_exposure PUBLIC_WHEN)"),
        existing_tests=["test_wma.py"], fixtures_gap="CSV sample inside test_wma.py", canary_gap="no canary yet",
        unverified=["delay"]),
    "onsuk": dict(
        name="ONS UK (MM23, preços ao consumidor)", kind="macro", registered=False,
        modules=["sources/onsuk.py"],
        endpoints=["https://www.ons.gov.uk/file?uri=/economy/inflationandpriceindices/datasets/consumerpriceindices/current/mm23.csv"],
        auth="none", auth_note="public file",
        coverage="UK consumer price indices dataset MM23 (~4 000 series): CPI and CPIH indices, rates, weights and the "
                 "official contributions of each division (with the rounding effect)",
        delay=_d("scheduled", "monthly CPI release, mid-month", "docs"),
        revision="the CSV is replaced whole on each release",
        fallback=[], fallback_note="none; net.cached_file keeps the previous file when a download fails",
        cache=[_c("sources/onsuk.py:TTL", 43200)],
        rate=_r(None),
        policy=_p("sqlite_and_raw_cache", "allowed", PERSONAL, [r"^/api/econ/wma$"], "Open Government Licence v3.0 (attribution); the route is personal only for ds=US.SPEND once the Second Measure panel feeds are installed (ai_exposure PUBLIC_WHEN)"),
        existing_tests=["test_wma.py"], fixtures_gap="CSV sample inside test_wma.py", canary_gap="no canary yet",
        unverified=["delay"]),
    "census_retail": dict(
        name="US Census (varejo MRTS/MARTS)", kind="macro", registered=False,
        modules=["sources/census_retail.py"],
        endpoints=["https://www.census.gov/retail/mrts/www/mrtssales92-present.xlsx",
                   "https://www.census.gov/retail/marts/www/marts_current.xlsx"],
        auth="none", auth_note="public files (api.census.gov needs a key; these files do not)",
        coverage="US monthly retail and food services sales by NAICS, not seasonally adjusted, US$ mn: MRTS history "
                 "from 1992 plus the MARTS advance month",
        delay=_d("scheduled", "advance report about two weeks after the month; MRTS a month later", "docs"),
        revision="advance → preliminary → revised in later reports, annual revision of the history; files are replaced whole",
        fallback=[], fallback_note="none; net.cached_file keeps the previous file when a download fails",
        cache=[_c("sources/census_retail.py:TTL", 43200)],
        rate=_r(None),
        policy=_p("sqlite_and_raw_cache", "allowed", PERSONAL, [r"^/api/econ/wma$"], "public domain (US federal government work); the route is personal only for ds=US.SPEND once the Second Measure panel feeds are installed (ai_exposure PUBLIC_WHEN)"),
        existing_tests=["test_wma.py"], fixtures_gap="workbook cells inside test_wma.py", canary_gap="no canary yet",
        unverified=["delay"]),
    "spf_philly": dict(
        name="Philadelphia Fed (SPF e Livingston)", kind="macro", registered=False,
        modules=["sources/spf_philly.py"],
        endpoints=["https://www.philadelphiafed.org/-/media/frbp/assets/surveys-and-data/survey-of-professional-forecasters/historical-data/medianlevel.xlsx",
                   "https://www.philadelphiafed.org/-/media/frbp/assets/surveys-and-data/livingston-survey/historical-data/medians.xlsx"],
        auth="none", auth_note="public spreadsheets",
        coverage="US Survey of Professional Forecasters medians (real GDP, consumption, CPI, core CPI, unemployment, industrial "
                 "production, housing starts, T-bill, T-bond; quarters and calendar years), mean recession probabilities, and "
                 "Livingston Survey medians",
        delay=_d("scheduled", "SPF in February, May, August and November; Livingston in June and December", "docs"),
        revision="each survey adds a row; the workbooks are replaced whole",
        fallback=[], fallback_note="none",
        cache=[_c("sources/spf_philly.py:TTL", 86400)],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/econ/ecfc$", r"^/api/econ/ecfc/history$"], "dados públicos (Philadelphia Fed)"),
        existing_tests=["test_ecfc.py"], fixtures_gap="sheets built inside test_ecfc.py", canary_gap="no canary yet", unverified=[]),
    "ecb_spf": dict(
        name="BCE (SPF e projeções dos especialistas)", kind="macro", registered=False,
        modules=["sources/ecb_spf.py"],
        endpoints=["https://data-api.ecb.europa.eu/service/data/SPF", "https://data-api.ecb.europa.eu/service/data/MPD"],
        auth="none", auth_note="open ECB Data Portal API",
        coverage="Euro area: ECB Survey of Professional Forecasters means (HICP, core HICP, real GDP, unemployment; point "
                 "forecasts and probability bins) and Eurosystem/ECB staff macroeconomic projections (all exercises)",
        delay=_d("scheduled", "SPF quarterly (January, April, July, October); staff projections in March, June, September, December", "docs"),
        revision="each round or exercise is a new vintage; older ones stay published",
        fallback=[], fallback_note="none",
        cache=[_c("sources/ecb_spf.py:TTL", 43200)],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/econ/ecfc$", r"^/api/econ/ecfc/history$"], "dados públicos (BCE)"),
        existing_tests=["test_ecfc.py"], fixtures_gap="CSV rows inside test_ecfc.py", canary_gap="no canary yet", unverified=[]),
    "oecd_eo": dict(
        name="OCDE (Economic Outlook)", kind="macro", registered=False,
        modules=["sources/oecd_eo.py"],
        endpoints=["https://sdmx.oecd.org/public/rest/data/OECD.ECO.MAD,DSD_EO@DF_EO,"],
        auth="none", auth_note="open OECD SDMX API",
        coverage="OECD Economic Outlook projections and history for about 58 areas (GDP and demand components, inflation, "
                 "unemployment, current account, fiscal balance and debt, policy, short and long rates, exchange rates), "
                 "annual and quarterly",
        delay=_d("scheduled", "two editions a year (June and December)", "docs"),
        revision="each edition replaces the dataflow",
        fallback=[], fallback_note="none",
        cache=[_c("sources/oecd_eo.py:TTL", 86400), _c("sources/oecd_eo.py:COVERAGE_TTL", 604800)],
        rate=_r("about 20 queries a minute and 60 an hour per IP; paced by the OECD gap of sources/oecd.py"),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/econ/ecfc$", r"^/api/econ/ecfc/countries$"], "dados públicos (OCDE)"),
        existing_tests=["test_ecfc.py"], fixtures_gap="CSV inside test_ecfc.py", canary_gap="no canary yet", unverified=[]),
    "ameco": dict(
        name="Comissão Europeia (AMECO)", kind="macro", registered=False,
        modules=["sources/ameco.py"],
        endpoints=["https://ec.europa.eu/economy_finance/db_indicators/ameco/documents/ameco0.zip"],
        auth="none", auth_note="public bulk file",
        coverage="European Commission forecasts and history (EU members, euro area and about 15 other economies): real GDP "
                 "and demand components, CPI/HICP, unemployment, current account, budget balance, government debt",
        delay=_d("scheduled", "spring (May) and autumn (November) forecasts", "docs"),
        revision="each forecast replaces the whole file",
        fallback=[], fallback_note="none",
        cache=[_c("sources/ameco.py:TTL", 604800)],
        rate=_r(None),
        policy=_p("sqlite_and_raw_cache", "allowed", PUBLIC, [r"^/api/econ/ecfc$", r"^/api/econ/ecfc/countries$"], "dados públicos (Comissão Europeia)"),
        existing_tests=["test_ecfc.py"], fixtures_gap="zip built inside test_ecfc.py", canary_gap="no canary yet", unverified=[]),
    "recession": dict(
        name="NY Fed (modelo de recessão)", kind="macro", registered=False,
        modules=["sources/recession.py"],
        endpoints=["https://www.newyorkfed.org/medialibrary/media/research/capital_markets/allmonth.xls"],
        auth="none", auth_note="public spreadsheet",
        coverage="New York Fed yield-curve model: probability of a US recession twelve months ahead (monthly); market lookups "
                 "go through sources/polymarket_gamma.py and sources/kalshi.py",
        delay=_d("scheduled", "monthly, after the month's Treasury yields", "docs"),
        revision="the whole file is replaced; past probabilities follow revised yields",
        fallback=[], fallback_note="none",
        cache=[_c("sources/recession.py:TTL", 86400)],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/econ/ecfc$"], "dados públicos (NY Fed)"),
        existing_tests=["test_ecfc.py"], fixtures_gap="formula and rows inside test_ecfc.py", canary_gap="no canary yet", unverified=[]),
    "oecd_tiva": dict(
        name="OCDE TiVA e comércio de bens (sti-public, BIMTS, IMTS)", kind="macro", registered=False,
        modules=["sources/oecd_tiva.py"],
        endpoints=["https://sdmx.oecd.org/sti-public/rest", "https://sdmx.oecd.org/public/rest/data/OECD.SDD.TPS,DSD_IMTS@DF_IMTS,",
                   "https://sdmx.oecd.org/public/rest/data/OECD.SDD.TPS,DSD_BIMTS@DF_BIMTS_HS2017_2D,"],
        auth="none", auth_note="open API (SDMX-CSV answers)",
        coverage="Trade in Value Added 2026 edition (IMGRVA, EXGRVA, MAINLV: 124 areas x 80 ISIC Rev.4 activities, 1995-2024) from the "
                 "sti-public host; BIMTS HS2 balanced bilateral goods trade 1995-2024 and IMTS monthly goods totals (SA/NSA) from the public host (ECTR)",
        delay=_d("scheduled", "TiVA: one edition a year (2026 edition ends in 2024); BIMTS yearly; IMTS monthly, about 1-2 months after the month", "docs"),
        revision="a TiVA edition replaces the whole history: the kv keys carry the dataflow version; IMTS months are revised and refetched every 12 h",
        fallback=[], fallback_note="none; a stale kv copy is served when a refresh fails",
        cache=[_c("sources/oecd_tiva.py:TTL", 2592000), _c("sources/oecd_tiva.py:STRUCT_TTL", 604800), _c("sources/oecd_tiva.py:IMTS_TTL", 43200)],
        cache_note="cubes stored compactly in kv (ectr:tiva:v<version>:…), about 60-250 KB each; the server itself sends Cache-Control max-age=2592000",
        rate=_r("about 20 queries/minute and 60/hour per IP (OECD); paced 3 s under the same 'OECD' name as sources/oecd.py", {"OECD": 3.0}),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/econ/trade/va$", r"^/api/econ/trade/vasectors$", r"^/api/econ/trade/concentration$"],
                  "OECD terms: CC BY 4.0 for most data, cite the OECD"),
        existing_tests=["test_ectr.py"], fixtures_gap="inline payloads in test_ectr.py", canary_gap="no canary yet", unverified=[]),
    "imf_imts": dict(
        name="FMI IMTS (comércio de bens por parceiro)", kind="macro", registered=False,
        modules=["sources/imf_imts.py"],
        endpoints=["https://api.imf.org/external/sdmx/2.1/data/IMF.STA,IMTS"],
        auth="none", auth_note="open API (SDMX 2.1, CSV answers)",
        coverage="Goods exports FOB / imports CIF by partner for about 227 reporters: annual from 1948, monthly from 1971 (ECTR latest, history, concentration)",
        delay=_d("scheduled", "updated about monthly; the latest month lags about three months (2026-M07 on 2026-12-03)", "docs"),
        revision="months are revised by the reporters; refetched daily (monthly) or weekly (annual)",
        fallback=[], fallback_note="none; a stale kv copy is served when a refresh fails",
        cache=[_c("sources/imf_imts.py:TTL", 86400), _c("sources/imf_imts.py:ANNUAL_TTL", 604800)],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/econ/trade/history$", r"^/api/econ/trade/latest$",
                                                         r"^/api/econ/trade/concentration$"],
                  "IMF copyright: free reuse with citation (imf.org/external/terms.htm)"),
        existing_tests=["test_ectr.py"], fixtures_gap="inline payloads in test_ectr.py", canary_gap="no canary yet", unverified=[]),
    "census_trade": dict(
        name="US Census (comércio de bens por país, country.xlsx)", kind="macro", registered=False,
        modules=["sources/census_trade.py"],
        endpoints=["https://www.census.gov/foreign-trade/balance/country.xlsx"],
        auth="none", auth_note="public workbook (the Census data API needs a key; this file does not)",
        coverage="US goods imports and exports by partner country and group, monthly, USD million, 1985 onwards (ECTR latest)",
        delay=_d("scheduled", "with the monthly FT-900 release, about five weeks after the month", "docs"),
        revision="the workbook is rewritten with each release (annual revisions in June); refetched daily",
        fallback=[], fallback_note="none; a stale kv copy is served when a refresh fails",
        cache=[_c("sources/census_trade.py:TTL", 86400)],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/econ/trade/latest$"], "US government work, public domain"),
        existing_tests=["test_ectr.py"], fixtures_gap="workbook built inside test_ectr.py", canary_gap="no canary yet", unverified=[]),
    "fxstreet": dict(
        name="FXStreet (não oficial)", kind="calendar", registered=False,
        modules=["sources/fxstreet_calendar.py", "globalcal.py", "ecocal.py"],
        endpoints=["https://calendar-api.fxstreet.com/en/api/v1/eventDates/{from}/{to}", "https://calendar-api.fxstreet.com/en/api/v1/events/{id}/historical",
                   "https://calendar-api.fxstreet.com/en/api/v1/events/{id}", "https://www.fxstreet.com/economic-calendar"],
        auth="none", auth_note="unofficial endpoints of the fxstreet.com calendar page; answer only with the www.fxstreet.com Origin/Referer (401 without); no key",
        coverage="Economic calendar of ~49 countries (EMU = euro area, UK), past and future weeks: actual, consensus, previous, revised, "
                 "preliminary flag, reference period and type, 4-level volatility, unit and scale, category, tentative/all-day flags; "
                 "per-indicator release history back to ~2013 with FXStreet's own standardised deviation (ratioDeviation)",
        delay=_d("realtime", "actual values appear within minutes of the release (not measured)", "unverified"),
        revision="'previous' stays the prior as first reported and 'revised' carries its revision by the release; the history keeps both per release",
        fallback=[], alternatives=["tradingview", "forexfactory"],
        fallback_note="CAL with feeds=all merges the three feeds (globalcal.load): when one fails its rows are missing and the others' are shown; nothing is substituted",
        cache=[_c("sources/fxstreet_calendar.py:TTL_META", 604800), _c("sources/fxstreet_calendar.py:TTL_HISTORY", 21600)],
        cache_note="calendar weeks cached in sqlite by globalcal.py with TradingView's rule (20 min current week, 3 h ahead, 24 h past)",
        rate=_r(None),
        policy=_p("sqlite_cache", "personal_use", PUBLIC, [r"^/api/calendar$", r"^/api/calendar/event$"], "endpoints não oficiais — uso pessoal, não distribuir"),
        existing_tests=["test_ecocal.py"], fixtures_gap="inline payloads in test_ecocal.py (trimmed live answers of 2026-12-03)",
        canary_gap="no canary yet", unverified=["delay"]),
    "umich": dict(
        name="University of Michigan Surveys of Consumers", kind="macro", registered=False,
        modules=["sources/umich.py"],
        endpoints=["https://www.sca.isr.umich.edu/files/tbmics.csv", "https://data.sca.isr.umich.edu/data-archive/mine.php",
                   "https://data.sca.isr.umich.edu/subset/output.php"],
        auth="none", auth_note="public CSV files and the survey's own data-archive and subset forms (POST), no key",
        coverage="US consumer sentiment (ICS, ICC, ICE) since 1952, 39 survey variables with every answer share monthly from 1978 "
                 "(quarterly and yearly too), and their main statistic by region, age, income, gender and education (ECST)",
        delay=_d("scheduled", "preliminary on the 2nd Friday of the month, final two weeks later; the data archive and the "
                              "subsets 4 weeks after the final reading (embargo)", "docs"),
        revision="the preliminary month is replaced by the final reading; each refresh re-reads the whole table",
        fallback=[], fallback_note="none automatic; FRED's UMCSENT and MICH copies (one month later) are separate ECST rows",
        cache=[_c("sources/umich.py:TTL", 43200)], rate=_r(None),
        policy=_p("sqlite_and_raw_cache", "personal_use", PUBLIC, [r"^/api/econ/wes/table$", r"^/api/econ/wes/series$"],
                  "Surveys of Consumers agreement: internal, non-commercial use with the attribution, no redistribution"),
        existing_tests=["test_umich.py", "test_wes.py"], fixtures_gap="parsers and fetchers covered by test_umich.py with real rows inline",
        canary_gap="no scheduled canary", unverified=[]),
    "fed_communications": dict(
        name="federalreserve.gov (FOMC statements, minutes, speeches, testimony)", kind="news", registered=False,
        modules=["sources/fedfeeds.py", "fedsent.py"],
        endpoints=["https://www.federalreserve.gov/feeds/press_monetary.xml", "https://www.federalreserve.gov/feeds/speeches.xml",
                   "https://www.federalreserve.gov/feeds/testimony.xml", "https://www.federalreserve.gov/json/ne-speeches.json",
                   "https://www.federalreserve.gov/json/ne-testimony.json", "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm",
                   "https://www.federalreserve.gov/monetarypolicy/fomchistorical{year}.htm"],
        auth="none", auth_note="public pages, RSS feeds and the JSON lists the site's own archive pages read",
        coverage="FOMC statements and minutes (calendar page: about the last 5 years; yearly historical pages before that) and Board speeches and testimony since 2006 (RSS + JSON archive); the text of each page, scored by FEDS' hawkish/dovish lexicon (fedsent_lexicon.py)",
        delay=_d("scheduled", "statements on the last day of an FOMC meeting, minutes three weeks later, speeches and testimony as delivered; lists re-read every 3 h", "code"),
        revision="a published document does not change: its text is kept for good; a new lexicon version re-scores the cached texts without downloading them again",
        fallback=[], fallback_note="stale list when a feed or page fails (named in errors); documents not downloaded yet stay pending (null score), never zero",
        cache=[_c("sources/fedfeeds.py:TTL", 10800, "feeds and the FOMC calendar page"), _c("sources/fedfeeds.py:ARCHIVE_TTL", 43200, "JSON speech / testimony lists"),
               _c("sources/fedfeeds.py:HIST_TTL", 2592000, "a closed year's FOMC historical page"), _c("sources/fedfeeds.py:DOC_TTL", 315360000, "document text"),
               _c("fedsent.py:HUB_CAL_TTL", 1200, "BECO calendar block"), _c("fedsent.py:HUB_NOWCAST_TTL", 10800, "BECO nowcast block")],
        cache_note="kv fedsent:list:* (lists), fedsent:doc:v1:<url> (text), fedsent:sum:<lexicon version>:<url> (scores), beco:* (hub blocks); "
                   "the background download reads at most BACKFILL_WORKERS=3 pages at a time with a 0.25 s pause each",
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/econ/fedsent$", r"^/api/econ/fedsent/doc$", r"^/api/econ/beco$"],
                  "US federal government works, public domain"),
        existing_tests=["test_fedsent.py"], fixtures_gap="trimmed real pages inline in test_fedsent.py (calendar, historical, RSS, JSON, statement, minutes, speech)",
        canary_gap="no canary yet: FEDS shows each list's error and the pending count",
        unverified=[]),

    # ---------------- alternative data (live feeds)
    "adsblol": dict(
        name="adsb.lol", kind="alt", registered=True,
        modules=["sources/adsblol.py", "aircraft.py"],
        endpoints=["https://api.adsb.lol"],
        auth="none", auth_note="free API; the operator warns that keys will be required in the future",
        coverage="Aircraft from volunteer ADS-B/MLAT receivers: only where receivers are",
        delay=_d("realtime", "live positions", "code"),
        revision="positions are overwritten; trails kept up to AIR trail hours",
        fallback=[], alternatives=["opensky"], fallback_note="the user selects the provider (src=); no automatic switch",
        cache=[_c("aircraft.py:TRAIL_GAP", 600, "trail spacing")],
        rate=_r("4/s, 60/min, 500/day (x-ratelimit headers, module docstring)"),
        policy=_p("live_stream", "allowed", PUBLIC, [r"^/api/air/aircraft$"], "ODbL 1.0: attribution; a watched flag is dropped by REDACT"),
        existing_tests=["test_aircraft.py"], fixtures_gap="covered by test_aircraft.py", canary="adsblol",
        unverified=[]),

    "aisstream": dict(
        name="AISStream", kind="alt", registered=True,
        modules=["sources/aisstream.py", "vessels.py"],
        endpoints=["wss://stream.aisstream.io/v0/stream"],
        auth="key_required", auth_note="AISSTREAM_API_KEY sent inside the WebSocket subscription (never to a browser)",
        coverage="Live AIS positions from volunteer receivers: Brazilian ports; no cargo detail, gaps offshore",
        delay=_d("realtime", "live messages, no replay of missed ones", "code"),
        revision="positions are overwritten; trails kept",
        fallback=[], fallback_note="none",
        cache=[_c("vessels.py:VIEW_TTL", 120)],
        rate=_r("3 connections per account and per IP; subscription resend at most 1/s (module docstring)", code=[_c("vessels.py:RESUB_MIN", 5, "rate")]),
        policy=_p("live_stream", "allowed", PUBLIC, [r"^/api/ship/vessels$"], "termos AISStream (grátis, sem garantia)"),
        existing_tests=["test_vessels.py"], fixtures_gap="covered by test_vessels.py", canary_gap="keyed",
        unverified=[]),

    "opensky": dict(
        name="OpenSky Network", kind="alt", registered=True,
        modules=["sources/opensky.py", "aircraft.py"],
        endpoints=["https://opensky-network.org/api", "https://auth.opensky-network.org/auth/realms/opensky-network/protocol/openid-connect/token"],
        auth="key_required", auth_note="OPENSKY_PERMISSION (reference of the written agreement); OAuth client id/secret optional",
        coverage="Aircraft states; use requires the operator's written permission",
        delay=_d("realtime", "live states; anonymous access is rate limited", "docs"),
        revision="positions are overwritten",
        fallback=[], alternatives=["adsblol"], fallback_note="the user selects the provider (src=); no automatic switch",
        cache=[], cache_note="AIR region cache in aircraft.py",
        rate=_r("per-account credit limits (OpenSky docs, not re-checked)"),
        policy=_p("live_stream", "personal_use", PUBLIC, [r"^/api/air/aircraft$"], "termos OpenSky"),
        existing_tests=["test_aircraft.py"], fixtures_gap="covered by test_aircraft.py", canary_gap="keyed / permission required",
        unverified=["rate"]),

    # ---------------- licensed and AI
    "factset": dict(
        name="FactSet (Overview Report Builder)", kind="market_data", registered=True,
        modules=["factset.py"],
        endpoints=["https://api.factset.com/report/overview/v1"],
        auth="key_required", auth_note="FACTSET_USERNAME_SERIAL + FACTSET_API_KEY as HTTP Basic; the key is tied to the user's IP allowlist and never synced into the vault",
        coverage="Annual financial highlights (actuals + broker-majority consensus estimates) for B3 and US stocks; "
                 "only /financial-highlights is licensed to the user (other endpoints answer 403)",
        delay=_d("scheduled", "consensus is refreshed by FactSet; the worker caches 15 minutes in memory", "code"),
        revision="an estimate period becomes an actual when the company reports; the next fetch shows the new column kind and value",
        fallback=[], fallback_note="none: no FactSet-free substitute is offered for the consensus columns (they stay blank)",
        cache=[_c("factset.py:TTL_S", 900), _c("factset.py:MAX_ENTRIES", 200, "memory entries")],
        cache_note="process memory only; it dies with the worker (the only sqlite trace of a call is net.py's per-month request counter, kv quota:FactSet:<month>, a plain number)",
        rate=_r("20 requests/second (factset.py docstring)", code=[_c("factset.py:MAX_TICKERS", 60, "tickers per call")]),
        policy=_p("memory_only", "forbidden", NEVER,
                  [r"^/api/factset/status$", r"^/api/factset/fh/([A-Za-z0-9.\-]+)$", r"^/api/factset/consensus/([A-Za-z0-9.\-]+)$", r"^/api/factset/forward$"],
                  "display only, with the declared exceptions and gaps below: the FactSet routes never store, export or answer ASK or MCP; "
                  "Cache-Control: no-store on every route; the UI keeps FactSet columns out of CSV and SNAP (code review, pinned by the "
                  "list of UI files in test_sources_inventory_policy.py)",
                  exceptions=[
                      {"id": "dcf_consensus_seed",
                       "what": "the DCF 'Consenso' button (valuation.ts) copies FactSet-derived drivers (revenue growth, EBIT margin, D&A and capex "
                               "% of revenue; banks: ROE and payout) into the case's assumption cells. Once copied they are the user's own "
                               "assumptions: they can be saved (dcf_case), exported (CSV/SNAP) and read by ASK with the portfolio consent",
                       "rationale": "user decision 2026-11-10 (allowed; the UI toast says the values are now the user's own assumptions)"}],
                  gaps=[
                      {"id": "local_non_browser_clients",
                       "what": "any local non-browser client (curl, Excel WEBSERVICE, notebooks via pbb.get) can read /api/factset/*: app.refusal "
                               "only refuses a non-loopback Host and cross-site browser requests, so a request without Sec-Fetch-Site passes. "
                               "The routes are still class never for ASK and excluded from the MCP bridge",
                       "rationale": "user decision 2026-11-10 (keep open and document)"},
                      {"id": "snapshots_no_server_filter",
                       "what": "snapshots.save has no server-side licence filter: the UI keeping FactSet columns out of SNAP is the only guard",
                       "rationale": "declared gap (C09); not decided yet"}],
                  licensed=True, http_cache="no-store"),
        existing_tests=["test_factset.py"], fixtures="factset", canary_gap="keyed and licensed: the canary never calls it",
        unverified=[]),

    "anthropic": dict(
        name="Anthropic (Claude)", kind="ai", registered=True,
        modules=["ai.py"],
        endpoints=["https://api.anthropic.com/v1"],
        auth="key_required", auth_note="ANTHROPIC_API_KEY as x-api-key; stays in the worker",
        coverage="ASK assistant, document and news summaries, filing questions, natural-language SQL",
        delay=_d("realtime", "streamed answers", "code"),
        revision="not applicable",
        fallback=[], fallback_note="none: ASK is off without the key",
        cache=[], cache_note="conversations are stored in sqlite (class never for ASK itself)",
        rate=_r("per-key limits of the user's plan; the worker's daily spend ceiling checks past spend only (audit A09)"),
        policy=_p("sqlite_cache", "not_applicable", NEVER, [r"^/api/ai/status$", r"^/api/ai/conv$"],
                  "receives the user's prompts and the tool results ai_exposure allows; never receives never-class data"),
        existing_tests=["test_ai.py", "test_ai_exposure.py"], fixtures_gap="provider, not a data source", canary_gap="keyed, paid",
        unverified=["rate"]),

    "openai": dict(
        name="OpenAI (GPT)", kind="ai", registered=True,
        modules=["ai_openai.py", "ai.py"],
        endpoints=["https://api.openai.com/v1"],
        auth="key_required", auth_note="OPENAI_API_KEY as a Bearer token; stays in the worker",
        coverage="the same AI features as Anthropic when chosen as the provider (ASK, summaries, filing questions, "
                 "natural-language SQL); no web search",
        delay=_d("realtime", "streamed answers", "code"),
        revision="not applicable",
        fallback=[], fallback_note="none: the AI features are off without the active provider's key",
        cache=[], cache_note="requests are sent with store=false; conversations are stored in sqlite (class never for ASK itself)",
        rate=_r("per-key limits of the user's plan; every call reserves its worst-case cost against the worker's daily ceiling"),
        policy=_p("sqlite_cache", "not_applicable", NEVER, [r"^/api/ai/status$", r"^/api/ai/conv$"],
                  "receives the user's prompts and the tool results ai_exposure allows, only after the user's consent "
                  "for this provider; never receives never-class data"),
        existing_tests=["test_ai_openai.py"], fixtures_gap="provider, not a data source", canary_gap="keyed, paid",
        unverified=["rate"]),

    # ---------------- read by the worker, no SOURCES panel row
    "ecb": dict(
        name="ECB (câmbio de referência e curva de juros)", kind="macro", registered=False,
        modules=["sources/ecb.py"],
        endpoints=["https://data-api.ecb.europa.eu/service/data/EXR", "https://data-api.ecb.europa.eu/service/data/YC"],
        auth="none", auth_note="open SDMX API",
        coverage="Euro reference rates (daily fixing) and the euro-area yield curve",
        delay=_d("scheduled", "reference rates at about 16:00 CET on TARGET business days", "docs"),
        revision="fixings are not revised",
        fallback=[], fallback_note="none",
        cache=[], cache_note="cached by the callers (curves.py, fx.py)",
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/curve/([A-Za-z]{2})$"], "free reuse with citation"),
        existing_tests=["test_curves.py", "test_fx.py"], fixtures="ecb", canary="ecb",
        unverified=[]),

    "wikipedia_gics": dict(
        name="Wikipedia (GICS do S&P 500)", kind="market_data", registered=False,
        modules=["sources/wikipedia_gics.py", "marketmap_us.py", "reitus.py"],
        endpoints=["https://en.wikipedia.org/w/api.php"],
        auth="none", auth_note="public MediaWiki API; no key",
        coverage="GICS sector and sub-industry of the S&P 500 members (community-maintained table; no weights, no prices)",
        delay=_d("irregular", "edited by volunteers within days of an index change", "unverified"),
        revision="the table is overwritten on each refresh; members not yet listed fall back to TradingView's sector",
        fallback=[], alternatives=[], fallback_note="a failed refresh keeps the last cached table; with none, sectors come from TradingView's own classification (marketmap_us.TV_TO_GICS)",
        cache=[_c("marketmap_us.py:GICS_TTL", 604800)],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/mmap$"], "CC BY-SA"),
        existing_tests=["test_marketmap_us.py"], fixtures_gap="wikitext table parsing covered by test_marketmap_us.py, no 4-case fixture yet",
        canary="wikipedia_gics",
        unverified=["delay"]),

    "ust": dict(
        name="US Treasury par yield curve", kind="macro", registered=False,
        modules=["sources/ust.py"],
        endpoints=["https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/"],
        auth="none", auth_note="public CSV",
        coverage="Daily par yield curve rates, nominal and real",
        delay=_d("eod", "published each business day around 15:30 ET", "docs"),
        revision="a published daily curve is not revised (unverified)",
        fallback=[], alternatives=["fred"], fallback_note="no automatic fallback; FRED has DGS series",
        cache=[], cache_note="cached by curves.py",
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/curve/([A-Za-z]{2})$"], "domínio público"),
        existing_tests=["test_curves.py"], fixtures="ust", canary="ust",
        unverified=["revision"]),

    "bcb_olinda": dict(
        name="BCB Olinda (PTAX, Focus, leilões)", kind="macro", registered=False,
        modules=["sources/bcb_olinda.py", "sources/selic_leiloes.py", "focus.py"],
        endpoints=["https://olinda.bcb.gov.br/olinda/servico", "https://olinda.bcb.gov.br/olinda/servico/leiloes_selic/versao/v1/odata"],
        auth="none", auth_note="open OData",
        coverage="PTAX bulletins, Focus market expectations, Selic (Tesouro) auction results",
        delay=_d("scheduled", "PTAX four daily bulletins; Focus every Monday; auction results the afternoon of the auction", "docs"),
        revision="Focus keeps every survey date; the client reads by date. Auction results of closed years do not change",
        fallback=[], fallback_note="none",
        cache=[_c("focus.py:TTL", 10800), _c("sources/selic_leiloes.py:TTL_CURRENT", 7200), _c("sources/selic_leiloes.py:TTL_PAST", 604800)],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/focus/summary$"], "dados abertos"),
        existing_tests=["test_focus.py", "test_auctions.py"], fixtures_gap="covered by test_focus.py / test_auctions.py", canary="bcb_focus",
        unverified=[]),

    "bcb_site": dict(
        name="bcb.gov.br (Copom)", kind="calendar", registered=False,
        modules=["sources/bcb_site.py", "sources/fed.py", "sources/boe.py", "sources/boj.py"],
        endpoints=["https://www.bcb.gov.br/api/servico/sitebcb/copom/comunicados", "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm",
                   "https://www.bankofengland.co.uk/rss/news", "https://www.boj.or.jp/en/rss/whatsnew.xml"],
        auth="none", auth_note="public site APIs / page",
        coverage="Copom calendar, statements and minutes; FOMC meeting calendar (page scrape); Bank of England and Bank of Japan policy communication feeds (KRNS listener)",
        delay=_d("scheduled", "Copom calendar published by June of the previous year", "docs"),
        revision="calendar comunicados can be replaced; the client reads the latest",
        fallback=[], fallback_note="none",
        cache=[_c("cbank.py:TTL", 21600), _c("cbank.py:DOC_TTL", 2592000)],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/cenb$"], "dados públicos"),
        existing_tests=["test_cbank.py"], fixtures_gap="covered by test_cbank.py", canary="bcb_site",
        unverified=[]),

    "ibge": dict(
        name="IBGE (calendário de divulgações)", kind="calendar", registered=False,
        modules=["sources/ibge.py"],
        endpoints=["https://servicodados.ibge.gov.br/api/v3/calendario/"],
        auth="none", auth_note="public API",
        coverage="Release calendar of IBGE indicators",
        delay=_d("scheduled", "published ahead of the release", "docs"),
        revision="dates can be rescheduled; the client re-reads the calendar",
        fallback=[], fallback_note="none",
        cache=[_c("econcal.py:TTL", 43200)],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/calendar$"], "dados públicos"),
        existing_tests=["test_econcal.py"], fixtures_gap="covered by test_econcal.py", canary="ibge",
        unverified=[]),

    "ons": dict(
        name="ONS (carga de energia)", kind="alt", registered=False,
        modules=["sources/ons.py"],
        endpoints=["https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/carga_energia_di/CARGA_ENERGIA_{year}.csv"],
        auth="none", auth_note="open S3 files",
        coverage="Daily electricity load by subsystem",
        delay=_d("scheduled", "daily files with a lag (not measured)", "unverified"),
        revision="current-year file is refetched; past years are cached 30 days",
        fallback=[], fallback_note="none",
        cache=[_c("sources/ons.py:TTL_CURRENT", 21600), _c("sources/ons.py:TTL_PAST", 2592000)],
        rate=_r(None),
        policy=_p("raw_file_cache", "allowed", PUBLIC, [r"^/api/alt/ons$"], "dados abertos ONS"),
        existing_tests=["test_altdata.py"], fixtures_gap="covered by test_altdata.py", canary_gap="no canary yet",
        unverified=["delay"]),

    "anp": dict(
        name="ANP (preços de combustíveis)", kind="alt", registered=False,
        modules=["sources/anp.py"],
        endpoints=["https://www.gov.br/anp/pt-br/centrais-de-conteudo/dados-abertos/arquivos/shpc"],
        auth="none", auth_note="open files, no API",
        coverage="Retail fuel prices, weekly averages by product and state",
        delay=_d("scheduled", "weekly survey; last-4-weeks files", "docs"),
        revision="current files are refetched daily",
        fallback=[], fallback_note="none",
        cache=[_c("sources/anp.py:TTL_RECENT", 86400), _c("sources/anp.py:TTL_PAST", 5184000)],
        rate=_r(None),
        policy=_p("raw_file_cache", "allowed", PUBLIC, [r"^/api/alt/anp$"], "dados abertos ANP"),
        existing_tests=["test_altdata.py"], fixtures_gap="covered by test_altdata.py", canary_gap="no canary yet",
        unverified=[]),

    "comexstat": dict(
        name="Comex Stat (MDIC)", kind="alt", registered=False,
        modules=["sources/comexstat.py"],
        endpoints=["https://api-comexstat.mdic.gov.br/general"],
        auth="none", auth_note="open API (POST)",
        coverage="Monthly Brazilian exports and imports by product",
        delay=_d("scheduled", "monthly release", "docs"),
        revision="months are revised; refetched every 12 h",
        fallback=[], fallback_note="none",
        cache=[_c("sources/comexstat.py:TTL", 43200)],
        rate=_r("the host is blocked from this project's CI (comexstat.py docstring)"),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/alt/comex$", r"^/api/econ/trade/latest$"], "dados abertos MDIC"),
        existing_tests=["test_altdata.py"], fixtures_gap="response shape taken from docs, not a live sample",
        canary_gap="host blocked from CI", unverified=[]),

    "nyfed": dict(
        name="NY Fed (ACM and Markets API)", kind="macro", registered=False,
        modules=["sources/nyfed.py"],
        endpoints=["https://www.newyorkfed.org/medialibrary/media/research/data_indicators/ACMTermPremium.xls",
                   "https://markets.newyorkfed.org/api"],
        auth="none", auth_note="public spreadsheet and Markets Data API",
        coverage="ACM term premia; overnight reference rates, reverse repo, SOMA and primary dealer statistics",
        delay=_d("scheduled", "daily and weekly reference data, published by the New York Fed", "docs"),
        revision="the model is re-estimated, so history changes; the whole file is replaced",
        fallback=[], fallback_note="none",
        cache=[_c("sources/nyfed.py:TTL", 86400), _c("sources/nyfed.py:MARKETS_TTL", 3600)],
        rate=_r(None),
        policy=_p("sqlite_and_raw_cache", "allowed", PUBLIC, [r"^/api/termp$", r"^/api/fedm$"], "dados públicos"),
        existing_tests=["test_nyfed.py", "test_ratescredit.py"], fixtures_gap="covered by test_nyfed.py", canary="nyfed",
        unverified=[]),

    "nefin": dict(
        name="NEFIN-USP (fatores de risco)", kind="macro", registered=False,
        modules=["sources/nefin.py"],
        endpoints=["https://nefin.com.br/nefindata/risk-factors/nefin_factors.csv"],
        auth="none", auth_note="public CSV",
        coverage="Brazilian risk factors (market, size, value, momentum, illiquidity…)",
        delay=_d("scheduled", "updated by NEFIN on its own schedule", "unverified"),
        revision="the file is replaced whole",
        fallback=[], fallback_note="none",
        cache=[_c("sources/nefin.py:TTL", 86400)],
        rate=_r(None),
        policy=_p("raw_file_cache", "allowed", PERSONAL, [r"^/api/nefin$"], "the route is personal because ticker=PORT regresses the ledger"),
        existing_tests=["test_nefin.py"], fixtures_gap="covered by test_nefin.py", canary="nefin",
        unverified=["delay"]),

    "jgb_boe": dict(
        name="MoF Japan e Bank of England (curvas)", kind="macro", registered=False,
        modules=["sources/jgb_boe.py"],
        endpoints=["https://www.mof.go.jp/english/policy/jgbs/reference/interest_rate/jgbcme.csv",
                   "https://www.bankofengland.co.uk/boeapps/database/_iadb-fromshowcolumns.asp"],
        auth="none", auth_note="public CSV / CSV export",
        coverage="JGB yield curve; UK gilt curve",
        delay=_d("eod", "daily files", "unverified"),
        revision="unverified",
        fallback=[], fallback_note="none",
        cache=[], cache_note="cached by curves.py / gmm.py",
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/curve/([A-Za-z]{2})$"], "dados públicos"),
        existing_tests=["test_curves.py"], fixtures_gap="covered by test_curves.py", canary="jgb_boe",
        unverified=["delay", "revision"]),

    "tesouro_transparente": dict(
        name="Tesouro Transparente (Tesouro Direto)", kind="market_data", registered=False,
        modules=["sources/tesouro_transparente.py"],
        endpoints=["https://www.tesourotransparente.gov.br/ckan/dataset/"],
        auth="none", auth_note="open CKAD files",
        coverage="Tesouro Direto bond rates and prices, history",
        delay=_d("eod", "daily file", "unverified"),
        revision="the file is replaced whole",
        fallback=[], alternatives=["brapi"], fallback_note="no automatic fallback; TD history can also come from brapi Pro Tesouro",
        cache=[_c("sources/tesouro_transparente.py:TTL", 43200), _c("tesouro.py:DATA_TTL", 43200)],
        rate=_r(None),
        policy=_p("raw_file_cache", "allowed", PUBLIC, [r"^/api/td/history$", r"^/api/tesouro$"], "dados abertos"),
        existing_tests=["test_tesouro.py", "test_altdata.py"], fixtures_gap="covered by test_tesouro.py", canary="tesouro_transparente",
        unverified=["delay"]),

    "cix": dict(
        name="CIX (índices personalizados)", kind="internal", registered=False,
        modules=["sources/cix.py"],
        endpoints=[],
        auth="none", auth_note="computed locally from the members' own prices",
        coverage="Saved custom indices (CIX:<NAME>)",
        delay=_d("static", "as fresh as the members' prices", "code"),
        revision="recomputed from the saved definition",
        fallback=[], fallback_note="none",
        cache=[], cache_note="levels cached 6 h per definition version (customindex.py)",
        rate=_r(None),
        policy=_p("sqlite_cache", "not_applicable", PERSONAL, [r"^/api/cix/saved$"], "the user's own definition: personal for ASK"),
        existing_tests=["test_plan_cix.py"], fixtures_gap="no network", canary_gap="no network",
        unverified=[]),

    # ---------------- hosts read outside sources/ that have no module of their own (coverage is by file, mostly unverified)
    "b3_listed": dict(
        name="B3 sistemaswebb3 e arquivos (composições, fluxo, liquidez)", kind="market_data", registered=False,
        modules=["members.py", "attribution.py", "flow.py", "liquidity.py"],
        endpoints=["https://sistemaswebb3-listados.b3.com.br", "https://arquivos.b3.com.br"],
        auth="none", auth_note="public B3 pages / JSON",
        coverage="Index compositions, foreign flow, liquidity tables",
        delay=_d("eod", "end of day", "unverified"),
        revision="unverified",
        fallback=[], fallback_note="none",
        cache=[_c("flow.py:RECENT_TTL", 21600), _c("flow.py:PAST_TTL", 5184000), _c("liquidity.py:MARKET_TTL", 21600)],
        rate=_r(None),
        policy=_p("sqlite_cache", "personal_use", PUBLIC, [r"^/api/members$", r"^/api/flow$"], "dados públicos B3; uso pessoal"),
        existing_tests=["test_members.py", "test_liquidity_flow.py"], fixtures_gap="covered by the existing tests",
        canary_gap="no canary yet", unverified=["delay", "revision", "rate"]),

    "ibge_sidra": dict(
        name="IBGE SIDRA", kind="macro", registered=False,
        modules=["inflation.py", "tesouro.py", "wma_datasets.py"],
        endpoints=["https://apisidra.ibge.gov.br/values/t/1737/n1/all/v/2266/p/all"],
        auth="none", auth_note="open API",
        coverage="IPCA index (table 1737) for break-even inflation and VNA",
        delay=_d("scheduled", "IBGE release calendar", "docs"),
        revision="IPCA is not revised",
        fallback=[], alternatives=["bcb"], fallback_note="no automatic fallback; SGS carries IPCA too",
        cache=[], cache_note="unverified",
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/infl$"], "dados públicos"),
        existing_tests=["test_cycles_inflation.py"], fixtures_gap="covered by test_cycles_inflation.py", canary="ibge_sidra",
        unverified=["cache"]),

    "ipea_imf": dict(
        name="IPEADATA e IMF (ECON)", kind="macro", registered=False,
        modules=["ecst.py"],
        endpoints=["http://www.ipeadata.gov.br", "https://www.imf.org"],
        auth="none", auth_note="open APIs",
        coverage="IPEA series including discontinued EMBI+ Brazil, and IMF WEO projections for ECON and SERIES",
        delay=_d("scheduled", "IMF WEO twice a year", "docs"),
        revision="WEO is re-issued; projections dated in the future are noted, not used as asof (contracts.md)",
        fallback=[], fallback_note="none",
        cache=[], cache_note="unverified",
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/econ$"], "dados abertos; cite the source"),
        existing_tests=["test_ecst.py", "test_ratescredit.py"], fixtures_gap="covered by test_ecst.py", canary_gap="no canary yet",
        unverified=["cache", "rate"]),

    "sec_search": dict(
        name="SEC full-text search e feeds (M&A, alertas, eventos)", kind="filings", registered=False,
        modules=["mna.py", "events.py", "alerts.py"],
        endpoints=["https://efts.sec.gov", "https://www.sec.gov"],
        auth="none", auth_note="same SEC User-Agent as the EDGAR entry (shares its pacing row: net source 'SEC EDGAR')",
        coverage="8-K / merger filings full-text search for MNA, EVTS and the alert scanner",
        delay=_d("realtime", "as filings are accepted", "docs"),
        revision="amendments (8-K/A) are separate filings",
        fallback=[], fallback_note="none",
        cache=[], cache_note="unverified",
        rate=_r("10 requests/second shared with the EDGAR entry (SEC fair access)"),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/mna$"], "domínio público"),
        existing_tests=["test_events.py"], fixtures_gap="covered by the existing tests", canary_gap="no canary yet",
        unverified=["cache"]),

    "krns_misc": dict(
        name="KRNS (logística, notícias, tendências)", kind="news", registered=False,
        modules=["krns.py"],
        endpoints=["https://news.google.com", "https://www.bing.com", "https://portwatch.imf.org", "https://services9.arcgis.com"],
        auth="none", auth_note="public pages / feeds / ArcGIS services",
        coverage="Port and chokepoint logistics (IMF PortWatch), news and trend feeds for the KRNS screens",
        delay=_d("unverified", "unverified"),
        revision="unverified",
        fallback=[], fallback_note="none",
        cache=[], cache_note="unverified",
        rate=_r("unverified"),
        policy=_p("sqlite_cache", "personal_use", PUBLIC, [r"^/api/krns/news$", r"^/api/krns/logistics$"], "pages of third parties scraped for personal use (unverified terms)"),
        existing_tests=[], fixtures_gap="not read for this inventory", canary_gap="not read for this inventory",
        unverified=["coverage", "delay", "revision", "cache", "rate", "policy"]),

    # ---------------- BF waves (BI, BNEF, COMM, LINE / DSET, FX screens, SDRV, W sanctions, header bid/ask, TOP / FIRS)
    "owid": dict(
        name="Our World in Data (grapher)", kind="alt", registered=False,
        modules=["sources/owid.py"],
        endpoints=["https://ourworldindata.org/grapher/"],
        auth="none", auth_note="public CSV and metadata files",
        coverage="Annual energy, electricity, emissions, electric-car and mineral series by country (owid.CHARTS); OWID processes the original publishers' figures",
        delay=_d("scheduled", "annual, updated when the original publisher updates", "unverified"),
        revision="a refetch overwrites the whole chart (7 days)",
        fallback=[], fallback_note="stale copy of the file",
        cache=[_c("sources/owid.py:TTL", 604800), _c("sources/owid.py:META_TTL", 2592000)],
        rate=_r(None),
        policy=_p("raw_file_cache", "allowed", PUBLIC, [r"^/api/bnef/series$", r"^/api/bnef/data$"], "CC BY 4.0: cite Our World in Data and the original source"),
        existing_tests=["test_bnef.py"], fixtures_gap="covered by test_bnef.py", canary="owid",
        unverified=["delay"]),

    "ember": dict(
        name="Ember (monthly generation, European prices)", kind="alt", registered=False,
        modules=["sources/ember.py"],
        endpoints=["https://files.ember-energy.org/public-downloads/generation/outputs/release_generation_monthly_global.csv",
                   "https://storage.googleapis.com/emb-prod-bkt-publicdata/public-downloads/price/outputs/european_wholesale_electricity_price_data_monthly.csv"],
        auth="none", auth_note="public CSV files; the Ember API (key) is not used",
        coverage="Monthly electricity generation by source of about 35 areas and monthly European wholesale prices",
        delay=_d("scheduled", "monthly", "unverified"),
        revision="a refetch overwrites the reduced table",
        fallback=[], fallback_note="stale copy",
        cache=[_c("sources/ember.py:TTL_GENERATION", 1296000), _c("sources/ember.py:TTL_PRICES", 172800)],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/bnef/series$"], "CC BY 4.0"),
        existing_tests=["test_bnef.py"], fixtures_gap="covered by test_bnef.py", canary_gap="no canary yet",
        unverified=["delay"]),

    "ccee": dict(
        name="CCEE (PLD horário)", kind="alt", registered=False,
        modules=["sources/ccee.py"],
        endpoints=["https://dadosabertos.ccee.org.br/api/3/action/"],
        auth="none", auth_note="open CKAN API",
        coverage="Hourly settlement price (PLD) by submarket since 2021; the weekly PLD before 2021 is not read",
        delay=_d("scheduled", "the 24 hours of a day are published the evening before", "unverified"),
        revision="the current month is refetched every 3 h; past months are cached 30 days",
        fallback=[], fallback_note="stale copy",
        cache=[_c("sources/ccee.py:TTL_INDEX", 86400), _c("sources/ccee.py:TTL_CURRENT", 10800), _c("sources/ccee.py:TTL_PAST", 2592000)],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/bnef/grid$"], "CC BY 4.0"),
        existing_tests=["test_bnef.py"], fixtures_gap="covered by test_bnef.py", canary_gap="no canary yet",
        unverified=["delay"]),

    "aneel": dict(
        name="ANEEL (SIGA)", kind="alt", registered=False,
        modules=["sources/aneel.py"],
        endpoints=["https://dadosabertos.aneel.gov.br/dataset/6d90b77c-c5f5-4d81-bdec-7bc619494bb9/resource/11ec447d-698d-4ab8-977f-b424d5deee6a/download/siga-empreendimentos-geracao.csv"],
        auth="none", auth_note="open file",
        coverage="Brazilian generation projects by technology, phase, state and year; no distributed generation",
        delay=_d("scheduled", "about monthly", "unverified"),
        revision="a refetch overwrites the reduced table (7 days)",
        fallback=[], fallback_note="stale copy",
        cache=[_c("sources/aneel.py:TTL", 604800)],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/bnef/grid$"], "dados abertos ANEEL"),
        existing_tests=["test_bnef.py"], fixtures_gap="covered by test_bnef.py", canary_gap="no canary yet",
        unverified=["delay"]),

    "ons_power": dict(
        name="ONS (reservatórios, CMO, balanço, cortes)", kind="alt", registered=False,
        modules=["sources/ons_power.py"],
        endpoints=["https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/"],
        auth="none", auth_note="open S3 files",
        coverage="Stored energy, weekly marginal cost, hourly balance by source and wind/solar curtailment by subsystem and state",
        delay=_d("scheduled", "daily files with a lag of one to two days", "unverified"),
        revision="current-year files are refetched every 6 h, past years cached 30 days; curtailment months daily (current), every 5 days (last) or 120 days",
        fallback=[], fallback_note="stale copy",
        cache=[_c("sources/ons_power.py:TTL_CURRENT", 21600), _c("sources/ons_power.py:TTL_PAST", 2592000)],
        rate=_r(None),
        policy=_p("sqlite_and_raw_cache", "allowed", PUBLIC, [r"^/api/bnef/grid$", r"^/api/bnef/series$"], "dados abertos ONS"),
        existing_tests=["test_bnef.py"], fixtures_gap="covered by test_bnef.py", canary_gap="no canary yet",
        unverified=["delay"]),

    "eia_outlook": dict(
        name="EIA outlooks (STEO, AEO)", kind="alt", registered=False,
        modules=["sources/eia_outlook.py"],
        endpoints=["https://www.eia.gov/outlooks/steo/xls/STEO_m.xlsx", "https://www.eia.gov/outlooks/aeo/excel/aeotab{n}.xlsx"],
        auth="none", auth_note="public workbooks (the EIA API with a key is the separate entry eia)",
        coverage="Short-Term Energy Outlook series (history and forecast) and Annual Energy Outlook tables 8 and 16 (US, one case, to 2050)",
        delay=_d("scheduled", "STEO monthly, AEO yearly", "unverified"),
        revision="a refetch overwrites the parsed table",
        fallback=[], fallback_note="stale copy",
        cache=[_c("sources/eia_outlook.py:TTL_STEO", 86400), _c("sources/eia_outlook.py:TTL_AEO", 1209600)],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/bnef/neo$"], "US federal government, public domain"),
        existing_tests=["test_bnef.py"], fixtures_gap="covered by test_bnef.py", canary_gap="no canary yet",
        unverified=["delay"]),

    "bi_research": dict(
        name="BI research feeds and podcasts", kind="news", registered=False,
        modules=["sources/research_feeds.py", "bi_feed.py", "bi_rank.py", "bi.py"],
        endpoints=["https://www.federalreserve.gov/feeds/press_all.xml", "https://www.eia.gov/rss/todayinenergy.xml",
                   "https://about.bnef.com/insights/feed/", "https://news.google.com/rss/search"],
        auth="none", auth_note="public RSS / Atom / JSON feeds (SEC requests carry the user's SEC_USER_AGENT when it is set)",
        coverage="158 feeds (central banks, agencies, academic series, trade press; registry with licence remarks in sources/research_feeds.py) and 22 podcast shows; title, link, lead <= 300 characters, authors, dates",
        delay=_d("realtime", "as the publisher posts; polled on each feed's interval (30 min to 12 h)"),
        revision="items are keyed by canonical link; a corrected title, lead or date of the same feed overwrites the stored one",
        fallback=[], fallback_note="a feed that fails is named in meta / BI Settings and its interval doubles (at most 6 h); the others keep working",
        cache=[_c("bi.py:PODCAST_TTL", 10800, "podcast episodes"), _c("bi.py:PEERS_TTL", 1800, "screener rows of a node")],
        cache_note="items kept 60 days (news), 400 (papers, analysis), 180 (others): bi_feed.RETENTION_DAYS; conditional GET with ETag / Last-Modified",
        rate=_r(None),
        policy=_p("sqlite_cache", "personal_use", PUBLIC, [r"^/api/bi/home$", r"^/api/bi/research$", r"^/api/bi/podcasts$"], "title, link and lead only; each feed's licence remark is in the registry"),
        existing_tests=["test_bi.py"], fixtures_gap="many dialects; real excerpts in tests/fixtures/bi_feeds.json, not the 4-case shape",
        canary_gap="158 feeds: BI Settings (/api/bi/feeds) shows each feed's last poll and error",
        unverified=["delay", "rate"]),

    "ice_futures": dict(
        name="ICE (páginas públicas de futuros)", kind="market_data", registered=False,
        modules=["sources/icefut.py", "commcurve.py", "commquotes.py"],
        endpoints=["https://www.ice.com/marketdata/api/productguide/charting"],
        auth="none", auth_note="unofficial JSON of ICE's product pages, browser-like headers, no key",
        coverage="Month contracts with activity (last, change, volume) and two years of daily settlements: Brent, WTI, gasoil, TTF, EUA, plus the ~130 ICE Futures Energy Division / ICE US products of COMM's CFTC list (power, gas basis and index, NGLs, RECs, carbon, RINs, fuel oil, crude diffs, canola; commquotes.ICE_PRODUCTS); no open interest, no expired contracts",
        delay=_d("delayed", "delayed prices as ICE labels them; lag not measured", "unverified"),
        revision="none: each refresh overwrites",
        fallback=[], alternatives=["yahoo"], fallback_note="none automatic; Yahoo has NYMEX Brent and WTI",
        cache=[_c("commcurve.py:ICE_TTL", 300), _c("commcurve.py:ICE_HIST_TTL", 43200), _c("commquotes.py:TTL", 1800)],
        rate=_r("undocumented; about 70 requests in a minute answered HTTP 429 with Retry-After ~45 min", min_interval={"ICE": 0.6}),
        policy=_p("sqlite_cache", "personal_use", PUBLIC, [r"^/api/comm/curve/([A-Za-z0-9.=_\-]+)$", r"^/api/ratefut$", r"^/api/comm/products$"], "páginas públicas não oficiais; só uso pessoal"),
        existing_tests=["test_commcurve.py"], fixtures_gap="parsing covered by small real cuts in test_commcurve.py",
        canary="ice_futures",
        unverified=["delay"]),

    "entsog": dict(
        name="ENTSOG Transparency Platform", kind="alt", registered=False,
        modules=["sources/entsog.py", "gasflows.py"],
        endpoints=["https://transparency.entsog.eu/api/v1/operationalData.json"],
        auth="none", auth_note="open API",
        coverage="European physical gas flows per point, daily (hourly where the operator publishes it); LINE and DSET EUGAS",
        delay=_d("scheduled", "the gas day after it closes (about D+1), provisional until the operators confirm", "docs"),
        revision="provisional values are replaced in place; the newest update of a row wins",
        fallback=[], fallback_note="none",
        cache=[_c("gasflows.py:PAGE_TTL", 1800, "ttl (page window)")], cache_note="closed years of a history: 30 days (inline)",
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/line/page/([A-Za-z0-9]{2,12})$"], "uso livre com citação da ENTSOG TP"),
        existing_tests=["test_gasflows.py"], fixtures_gap="captured rows in tests/fixtures/flows", canary="entsog", unverified=[]),

    "eia_bulk": dict(
        name="EIA (bulk e planilhas, sem chave)", kind="macro", registered=False,
        modules=["sources/eia_bulk.py"],
        endpoints=["https://www.eia.gov/opendata/bulk/NG.zip", "https://www.eia.gov/dnav/pet/xls/PET_STOC_WSTK_DCU_NUS_W.xls"],
        auth="none", auth_note="public files",
        coverage="US gas trade, LNG by destination and terminal, storage; petroleum movements, stocks and crude trade (LINE, DSET)",
        delay=_d("scheduled", "weekly and monthly EIA releases", "docs"),
        revision="EIA revises months in place; DSET's Audit tab records the revisions seen",
        fallback=[], alternatives=["eia"], fallback_note="the same series exist in the keyed API (manual)",
        cache=[_c("sources/eia_bulk.py:TTL", 43200)],
        rate=_r(None),
        policy=_p("sqlite_and_raw_cache", "allowed", PUBLIC, [r"^/api/dset/([A-Za-z0-9]{2,12})$"], "domínio público (governo dos EUA)"),
        existing_tests=["test_gasflows.py", "test_datasets.py"], fixtures_gap="captured lines in tests/fixtures/flows", canary_gap="no canary yet", unverified=[]),

    "comtrade": dict(
        name="UN Comtrade (prévia pública)", kind="alt", registered=False,
        modules=["sources/comtrade.py"],
        endpoints=["https://comtradeapi.un.org/public/v1/preview/C"],
        auth="none", auth_note="keyless preview API",
        coverage="Annual customs imports by reporter and partner, one HS heading (LINE, DSET COMTR)",
        delay=_d("scheduled", "annual returns, months after the year closes", "docs"),
        revision="returns are revised in place; refetched every 7 days",
        fallback=[], fallback_note="none; an answer truncated at 500 rows is refused",
        cache=[_c("sources/comtrade.py:TTL", 604800)],
        rate=_r("answers 429 above about one call every 2 s", {"UN Comtrade": 2.0}, [_c("sources/comtrade.py:CAP", 500, "row cap of the preview")]),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/line/page/([A-Za-z0-9]{2,12})$"], "uso com citação (UN Comtrade)"),
        existing_tests=["test_gasflows.py"], fixtures_gap="captured rows in tests/fixtures/flows", canary="comtrade", unverified=[]),

    "comexdest": dict(
        name="Comex Stat por país", kind="alt", registered=False,
        modules=["sources/comexdest.py", "sources/comexstat.py"],
        endpoints=["https://api-comexstat.mdic.gov.br/general"],
        auth="none", auth_note="open API (POST)",
        coverage="Monthly Brazilian exports and imports of one HS4 heading by partner country (LINE BRAG, DSET COMEX)",
        delay=_d("scheduled", "monthly release; the running month is partial", "docs"),
        revision="months are revised; refetched every 12 h",
        fallback=[], fallback_note="none",
        cache=[_c("sources/comexdest.py:TTL", 43200)],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/dset/([A-Za-z0-9]{2,12})$"], "dados abertos MDIC"),
        existing_tests=["test_gasflows.py"], fixtures_gap="captured rows in tests/fixtures/flows", canary_gap="no canary yet", unverified=[]),

    "energycharts": dict(
        name="energy-charts.info e Elexon", kind="alt", registered=False,
        modules=["sources/energycharts.py"],
        endpoints=["https://api.energy-charts.info/cbpf", "https://data.elexon.co.uk/bmrs/api/v1/generation/outturn/interconnectors"],
        auth="none", auth_note="open APIs",
        coverage="European cross-border power flows and day-ahead prices; GB interconnectors (LINE, DSET EUPOW)",
        delay=_d("delayed", "quarter-hours and half-hours published through the day; LINE uses complete days", "docs"),
        revision="the running day is completed in place",
        fallback=[], fallback_note="none; a country that answers 429 is listed as missing",
        cache=[_c("sources/energycharts.py:TTL", 1800)],
        rate=_r("answers 429 to bursts", {"energy-charts.info": 2.0}),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/line/page/([A-Za-z0-9]{2,12})$"], "CC BY 4.0 (energy-charts); licença BMRS (Elexon)"),
        existing_tests=["test_gasflows.py"], fixtures_gap="captured rows in tests/fixtures/flows", canary="energycharts", unverified=[]),

    "estatgas": dict(
        name="Eurostat (gás)", kind="macro", registered=False,
        modules=["sources/estatgas.py"],
        endpoints=["https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data"],
        auth="none", auth_note="open API",
        coverage="Monthly gas stocks (nrg_stk_gasm) and gas imports by partner (nrg_ti_gasm)",
        delay=_d("scheduled", "1 to 3 months after the month, by country", "docs"),
        revision="datasets are revised in place",
        fallback=[], fallback_note="none",
        cache=[_c("sources/estatgas.py:TTL", 43200)],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/dset/([A-Za-z0-9]{2,12})$"], "reutilização com citação (Decisão 2011/833/UE)"),
        existing_tests=["test_gasflows.py"], fixtures_gap="JSON-stat sample inside test_gasflows.py", canary="estatgas", unverified=[]),

    "jodi": dict(
        name="JODI", kind="macro", registered=False,
        modules=["sources/jodi.py"],
        endpoints=["https://www.jodidata.org/_resources/files/downloads"],
        auth="none", auth_note="public files",
        coverage="World oil (monthly, by country) and gas; the public gas file stopped at April 2025",
        delay=_d("scheduled", "about 2 months", "docs"),
        revision="files are replaced whole",
        fallback=[], fallback_note="none",
        cache=[_c("sources/jodi.py:TTL_NOW", 86400)],
        rate=_r(None),
        policy=_p("sqlite_and_raw_cache", "allowed", PUBLIC, [r"^/api/dset/([A-Za-z0-9]{2,12})$"], "livre com citação (JODI)"),
        existing_tests=["test_datasets.py"], fixtures_gap="captured rows in tests/fixtures/flows", canary_gap="no canary yet", unverified=[]),

    "usda_psd": dict(
        name="USDA FAS PSD", kind="macro", registered=False,
        modules=["sources/usda_psd.py"],
        endpoints=["https://apps.fas.usda.gov/psdonline/downloads"],
        auth="none", auth_note="public files",
        coverage="World grain and oilseed supply and demand by country and marketing year",
        delay=_d("scheduled", "monthly, with WASDE", "docs"),
        revision="files are replaced whole; the current and next years are USDA estimates",
        fallback=[], fallback_note="none",
        cache=[_c("sources/usda_psd.py:TTL", 259200)],
        rate=_r(None),
        policy=_p("sqlite_and_raw_cache", "allowed", PUBLIC, [r"^/api/dset/([A-Za-z0-9]{2,12})$"], "domínio público (governo dos EUA)"),
        existing_tests=["test_datasets.py"], fixtures_gap="captured rows in tests/fixtures/flows", canary_gap="no canary yet", unverified=[]),

    "wbpink": dict(
        name="Banco Mundial (Pink Sheet)", kind="macro", registered=False,
        modules=["sources/wbpink.py"],
        endpoints=["https://www.worldbank.org/en/research/commodity-markets"],
        auth="none", auth_note="public spreadsheet",
        coverage="About 70 monthly commodity prices (DSET PINK)",
        delay=_d("scheduled", "first days of the next month", "docs"),
        revision="the file is replaced whole",
        fallback=[], fallback_note="none",
        cache=[_c("sources/wbpink.py:TTL", 86400)],
        rate=_r(None),
        policy=_p("sqlite_and_raw_cache", "allowed", PUBLIC, [r"^/api/dset/([A-Za-z0-9]{2,12})$"], "CC BY 4.0"),
        existing_tests=["test_datasets.py"], fixtures_gap="workbook built inside test_datasets.py", canary_gap="no canary yet", unverified=[]),

    "damodaran": dict(
        name="Damodaran Online (NYU Stern)", kind="macro", registered=False,
        modules=["sources/damodaran.py", "gmm.py"],
        endpoints=["https://pages.stern.nyu.edu/~adamodar/pc/datasets/ctryprem.xlsx"],
        auth="none", auth_note="public spreadsheet",
        coverage="sovereign 10-year CDS spreads and Moody's ratings of ~80 countries (about as many are NA) at the file's snapshot date: the CDS strip under GMM",
        delay=_d("scheduled", "annual snapshot (January, sometimes a July update); the sheet's header names the date", "code"),
        revision="the file is replaced whole; no history kept",
        fallback=[], fallback_note="none: the strip says the CDS levels are unavailable; the board is unaffected",
        cache=[_c("sources/damodaran.py:TTL", 604800)], cache_note="net.cached_file; a stale copy is used when the refresh fails",
        rate=_r(None),
        policy=_p("raw_file_cache", "personal_use", PUBLIC, [r"^/api/gmm$"], "dados públicos de Aswath Damodaran (NYU Stern) — uso pessoal, citar a fonte"),
        existing_tests=["test_gmm.py"], fixtures_gap="cells shaped like the real sheet inside test_gmm.py", canary="damodaran",
        unverified=[]),

    "imfweo": dict(
        name="FMI (WEO DataMapper)", kind="macro", registered=False,
        modules=["sources/imfweo.py"],
        endpoints=["https://www.imf.org/external/datamapper/api/v1"],
        auth="none", auth_note="open API",
        coverage="World Economic Outlook indicators by country and year, projections included and labelled",
        delay=_d("scheduled", "April and October editions", "docs"),
        revision="each edition replaces the whole history",
        fallback=[], fallback_note="none",
        cache=[_c("sources/imfweo.py:TTL", 604800)],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/dset/([A-Za-z0-9]{2,12})$"], "uso com citação (FMI)"),
        existing_tests=["test_datasets.py"], fixtures_gap="sample inside test_datasets.py", canary="imfweo", unverified=[]),

    "eexeua": dict(
        name="EEX (leilões de EUA)", kind="alt", registered=False,
        modules=["sources/eexeua.py"],
        endpoints=["https://public.eex-group.com/eex/eua-auction-report/"],
        auth="none", auth_note="public report",
        coverage="EU ETS primary auctions: price, volume and bids (DSET CARBON)",
        delay=_d("eod", "on the auction day", "docs"),
        revision="rows are appended; cancelled auctions have no price",
        fallback=[], fallback_note="none",
        cache=[_c("sources/eexeua.py:TTL", 21600)],
        rate=_r(None),
        policy=_p("sqlite_and_raw_cache", "personal_use", PUBLIC, [r"^/api/dset/([A-Za-z0-9]{2,12})$"], "relatório público da EEX, uso pessoal"),
        existing_tests=["test_datasets.py"], fixtures_gap="workbook built inside test_datasets.py", canary_gap="no canary yet", unverified=[]),

    "gscpi": dict(
        name="NY Fed (GSCPI)", kind="macro", registered=False,
        modules=["sources/gscpi.py"],
        endpoints=["https://www.newyorkfed.org/medialibrary/research/interactives/gscpi/downloads/gscpi_data.xlsx"],
        auth="none", auth_note="public spreadsheet",
        coverage="Global Supply Chain Pressure Index, monthly",
        delay=_d("scheduled", "first days of the next month", "docs"),
        revision="re-estimated every month: the whole history changes",
        fallback=[], fallback_note="none",
        cache=[_c("sources/gscpi.py:TTL", 86400)],
        rate=_r(None),
        policy=_p("sqlite_and_raw_cache", "allowed", PUBLIC, [r"^/api/dset/([A-Za-z0-9]{2,12})$"], "uso com citação (NY Fed)"),
        existing_tests=["test_datasets.py"], fixtures_gap="sample inside test_datasets.py", canary="gscpi", unverified=[]),

    "fxfeeds": dict(
        name="Cotações de câmbio ao vivo e fixings", kind="market_data", registered=False, modules=["sources/fxfeeds.py"],
        endpoints=["https://scanner.tradingview.com/forex/scan", "https://forex-data-feed.swissquote.com/public-quotes/bboquotes/instrument/", "https://api.kraken.com/0/public/Ticker", "https://api.nbp.pl/api/exchangerates/tables/c/", "https://fred.stlouisfed.org/graph/fredgraph.csv", "https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/accounting/od/rates_of_exchange"],
        auth="none", auth_note="keyless", coverage="broker bid/ask by feed, Swissquote spread profiles, Kraken FX books, NBP table C, Fed H.10, US Treasury reporting rates",
        delay=_d("realtime", "broker feeds carry no quote time: the time shown is the read", "code"), revision="none", fallback=[], fallback_note="a source that fails is left out and named",
        cache=[], cache_note="live answer shared 8 s in memory; fixings in kv (fxquotes.py)", rate=_r(None),
        policy=_p("sqlite_cache", "personal_use", PUBLIC, [r"^/api/fx/quotes/([A-Za-z]{6})$"], "TradingView/Swissquote: personal use, never redistributed"),
        existing_tests=["test_fx_screens.py"], fixtures_gap="covered by test_fx_screens.py", canary="fxfeeds", unverified=[]),
    "fxsurveys": dict(
        name="Pesquisas e projeções de câmbio (BCE, BCRA, OCDE, FMI)", kind="macro", registered=False, modules=["sources/fxsurveys.py"],
        endpoints=["https://www.ecb.europa.eu/stats/prices/indic/forecast/shared/files/SPF_individual_forecasts.zip", "https://data-api.ecb.europa.eu/service/data/MPD/", "https://www.bcra.gob.ar/archivos/Pdfs/PublicacionesEstadisticas/informes/relevamiento-expectativas-mercado-historico.xlsx", "https://sdmx.oecd.org/public/rest/data/OECD.ECO.MAD", "https://api.imf.org/external/sdmx/2.1/data/IMF.RES"],
        auth="none", auth_note="keyless", coverage="SPF answers (EURUSD), ECB staff assumptions, BCRA REM (USDARS), OECD EO EXCHUD, IMF WEO NGDP/NGDPD/PPPEX, IMF IL reserves",
        delay=_d("scheduled", "quarterly / monthly releases", "code"), revision="OECD and WEO replace the edition: each release is kept in kv (fxfc:vint)", fallback=[], fallback_note="a source that fails is named in errors",
        cache=[], cache_note="1-3 days in kv (fxfc.py)", rate=_r(None), policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/fxfc$"], "dados públicos"),
        existing_tests=["test_fx_screens.py"], fixtures_gap="covered by test_fx_screens.py", canary_gap="no canary yet", unverified=[]),
    "etf_options": dict(
        name="Opções de ETFs (Cboe → Yahoo → Nasdaq)", kind="market_data", registered=False, modules=["sources/etf_options.py"],
        endpoints=["https://api.nasdaq.com/api/quote/", "https://query2.finance.yahoo.com/v7/finance/options/"], auth="none", auth_note="keyless (Yahoo anonymous cookie + crumb)",
        coverage="whole chain of one ETF (FXE, FXY, GLD…): strike, side, bid, ask, open interest", delay=_d("delayed", "about 15 minutes", "docs"), revision="none",
        fallback=[], fallback_note="inside the module: Cboe, else Yahoo, else Nasdaq", cache=[_c("sources/etf_options.py:TTL", 900)], rate=_r(None),
        policy=_p("sqlite_cache", "personal_use", PUBLIC, [r"^/api/fxvol/([A-Za-z]{6})$"], "personal use"),
        existing_tests=["test_fx_screens.py"], fixtures_gap="covered by test_fx_screens.py", canary="etf_options", unverified=["delay"]),
    "sovereign_ratings": dict(
        name="Ratings soberanos (Wikipedia, countryeconomy.com)", kind="alt", registered=False, modules=["sources/sovereign_ratings.py"],
        endpoints=["https://en.wikipedia.org/w/api.php", "https://countryeconomy.com/ratings/"], auth="none", auth_note="keyless",
        coverage="S&P, Fitch and Moody's long-term ratings, outlook and action date; history per country", delay=_d("irregular", "volunteer-edited", "code"), revision="replaced",
        fallback=[], fallback_note="per agency the newer of the two is shown and named", cache=[], cache_note="1 day / 3 days in kv (fxratings.py)", rate=_r(None),
        policy=_p("sqlite_cache", "personal_use", PUBLIC, [r"^/api/sovereign/ratings$"], "CC BY-SA / personal use"),
        existing_tests=["test_fx_screens.py"], fixtures_gap="covered by test_fx_screens.py", canary="sovereign_ratings", unverified=[]),

    "dtcc_sdr": dict(
        name="DTCC SDR (divulgação pública CFTC/SEC)", kind="market_data", registered=False,
        modules=["sources/dtcc_sdr.py", "sources/sdr_fx.py", "sources/sdr_energy.py"],
        endpoints=["https://kgc0418-tdw-data-0.s3.amazonaws.com/cftc/eod/CFTC_CUMULATIVE_RATES_2026_11_24.zip"],
        auth="none", auth_note="public bucket, no key",
        coverage="OTC derivative trades publicly disseminated in the US: credit, rates and FX (end-of-day files and intraday slices); large sizes are capped; deliverable FX forwards are exempt",
        delay=_d("eod", "end-of-day files appear about 00:15 UTC of the next day; intraday slices through the day", "code"),
        revision="corrections and cancellations inside a session's file are applied; those disseminated on later days are not",
        fallback=[], fallback_note="none: DTCC is the only publisher of these files used here",
        cache=[_c("sources/sdr_fx.py:KEEP_TTL", 34560000), _c("sources/sdr_fx.py:MISS_TTL", 7200), _c("sources/sdr_energy.py:TTL", 2592000)],
        rate=_r(None, min_interval={"DTCC SDR": 0.08}),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/sdr/volumes$", r"^/api/swpc$", r"^/api/swpc/curve$", r"^/api/swpc/history$",
                                                     r"^/api/swpc/inflation$", r"^/api/swpc/vol$", r"^/api/swpc/policy$", r"^/api/fwcm$", r"^/api/fwcm/surface$",
                                                     r"^/api/fwcm/compare$", r"^/api/ilbe$", r"^/api/dlib/price$", r"^/api/ratefut/hedge$", r"^/api/rfr/term$",
                                                     r"^/api/rfr/em$", r"^/api/rfr/mm$", r"^/api/nrgb/otc$"], "public dissemination required by CFTC part 43 / SEC Regulation SBSR"),
        existing_tests=["test_sdr.py"], fixtures_gap="covered by test_sdr.py", canary_gap="no canary yet",
        unverified=[]),

    "ofac": dict(
        name="OFAC Sanctions List Service", kind="alt", registered=False,
        modules=["sources/ofac.py", "wsboards.py"],
        endpoints=["https://sanctionslistservice.ofac.treas.gov/api/publicationpreview/exports/"],
        auth="none", auth_note="public US Treasury files",
        coverage="SDN and Consolidated (non-SDN) entities with a.k.a. names (W Sanctions column); individuals, vessels and aircraft dropped; exact normalised-name match only",
        delay=_d("scheduled", "files republished by OFAC on each designation", "unverified"),
        revision="whole files replaced; no history kept",
        fallback=[], fallback_note="none: the Sanctions column says the list is unavailable",
        cache=[_c("sources/ofac.py:TTL", 86400)], cache_note="net.cached_file, parsed index memoised per file version",
        rate=_r(None),
        policy=_p("raw_file_cache", "allowed", PUBLIC, [r"^/api/w/sanctions$"], "domínio público (governo dos EUA)"),
        existing_tests=["test_wsboards.py"], fixtures_gap="lines copied from the real files inside test_wsboards.py", canary="ofac",
        unverified=["delay"]),

    "ishares_ca": dict(
        name="iShares Canada (carteiras de ETF)", kind="alt", registered=False,
        modules=["sources/ishares_ca.py", "wsboards.py"],
        endpoints=["https://www.blackrock.com/ca/investors/en/products/239837/ishares-sptsx-capped-composite-index-etf/1464253357814.ajax"],
        auth="none", auth_note="public holdings CSV of the fund page",
        coverage="daily holdings of iShares XIC: the S&P/TSX Composite member list behind WEI's advancers/decliners (prices come from the TradingView scanner)",
        delay=_d("eod", "holdings dated the previous business day", "code"),
        revision="whole file replaced each day; no history kept",
        fallback=[], fallback_note="none: WEI shows S&P/TSX Adv/Dcl as unavailable",
        cache=[_c("sources/ishares_ca.py:TTL", 86400)], cache_note="net.cached_file; a stale copy is used when the refresh fails",
        rate=_r(None),
        policy=_p("raw_file_cache", "personal_use", PUBLIC, [r"^/api/wei/breadth$"], "arquivo público do site da BlackRock — uso pessoal"),
        existing_tests=["test_wsboards.py"], fixtures_gap="trimmed copy of the real file inside test_wsboards.py", canary="ishares_ca",
        unverified=[]),

    "bidask": dict(
        name="Bid / ask do cabeçalho (Coinbase, AwesomeAPI, Hyperliquid)", kind="market_data", registered=False,
        modules=["bidask.py"],
        endpoints=["https://api.exchange.coinbase.com/products/", "https://economia.awesomeapi.com.br/last/"],
        auth="none", auth_note="public keyless endpoints; perpetuals reuse the Hyperliquid book of the hyperliquid entry (orderbook.py)",
        coverage="best bid / ask of crypto (Coinbase Exchange), perpetuals (Hyperliquid top of book) and currency pairs (AwesomeAPI contributors); US stocks go to the alpaca entry; B3 and the other stocks are refused, nothing is estimated",
        delay=_d("realtime", "15 s memo in memory", "code"),
        revision="none: each read overwrites",
        fallback=[], fallback_note="none: an unsupported or failing id answers an error and the header keeps '—'",
        cache=[_c("bidask.py:MEMO_S", 15, "ttl (memory)")],
        rate=_r(None),
        policy=_p("memory_only", "personal_use", PUBLIC, [r"^/api/bidask/([A-Za-z0-9._\-=^]{1,40})$"], "endpoints públicos; só uso pessoal"),
        existing_tests=["test_bidask.py"], fixtures_gap="captured answers in tests/fixtures/bidask", canary="bidask",
        unverified=[]),

    "world_news": dict(
        name="Imprensa internacional e opinião (RSS: TOP / FIRS)", kind="news", registered=False,
        modules=["newspages.py"],
        endpoints=["https://www.cnbc.com/id/100003114/device/rss/rss.html", "https://feeds.content.dowjones.io/public/rss/mw_topstories",
                   "https://www.ft.com/markets?format=rss", "https://feeds.bbci.co.uk/news/business/rss.xml", "https://www.theguardian.com/uk/business/rss",
                   "https://rss.nytimes.com/services/xml/rss/nyt/Economy.xml", "https://www.coindesk.com/arc/outboundfeeds/rss/", "https://cointelegraph.com/rss",
                   "https://www.project-syndicate.org/rss", "https://feeds.finance.yahoo.com/rss/2.0/headline"],
        auth="none", auth_note="public RSS; the SEC 8-K desk uses the SEC_USER_AGENT of the edgar entry",
        coverage="title, link and lead only (newspages.WORLD_FEEDS lists all 29 feeds); Yahoo per-symbol headlines for FIRS / CN without a Finnhub key",
        delay=_d("realtime", "as the publisher posts; polled every 6 to 60 min per feed", "code"),
        revision="items keyed by canonical link; a refetch overwrites title and lead",
        fallback=[], fallback_note="a failing feed is named in the Sources dialog; the others keep working",
        cache=[_c("newspages.py:IMG_TTL", 86400)],
        cache_note="items kept with the BI research store (bi_feed.RETENTION_DAYS); the picture a feed item names (media:content / thumbnail / image enclosure / first <img>) is fetched by key through /api/newsimg (https, at most 2 MB, images only) and kept 24 h in the raw cache",
        rate=_r(None),
        policy=_p("sqlite_cache", "personal_use", PUBLIC, [r"^/api/top$", r"^/api/firs$"],
                  "só título, link, lead e a foto que o próprio feed indica; paywalled outlets are linked, never fetched (no article page is read)"),
        existing_tests=["test_newspages.py"], fixtures_gap="captured Yahoo RSS in tests/fixtures/newspages_yahoo_aapl.xml", canary="world_news",
        unverified=[]),

    # ---------------- DG-5: GDELT, Deribit, Wikimedia
    "gdelt": dict(
        name="GDELT DOC 2.0", kind="news", registered=True,
        modules=["sources/gdelt.py", "gdelt_api.py"],
        endpoints=["https://api.gdeltproject.org/api/v2/doc/doc"],
        auth="none", auth_note="open API, no key",
        coverage="Global news volume intensity (timelinevol) and average tone (timelinetone) back to 2017; recent headlines (~3 months, artlist: titles, links and metadata only — no full text)",
        delay=_d("realtime", "GDELT indexes monitored web coverage continuously (~15 min updates)", "docs"),
        revision="timeline buckets and article list are refetched when cache expires",
        fallback=[], fallback_note="stale cache on failure; local NEWS Brazil feed is independent",
        cache=[_c("sources/gdelt.py:TIMELINE_TTL", 21600), _c("sources/gdelt.py:ARTLIST_TTL", 900)],
        rate=_r("polite pacing: at most 1 request every 5 s per process", min_interval={"GDELT": 5.0}),
        policy=_p("sqlite_cache", "personal_use", PUBLIC, [r"^/api/gdelt/timeline$", r"^/api/gdelt/articles$"],
                  "titles, links, volume and tone only (no full text); watch-list signals (/api/gdelt/signals?tickers=) are personal"),
        existing_tests=["test_dg5_sources.py"], fixtures_gap="pure parsers covered by fixtures in test_dg5_sources.py", canary="gdelt",
        unverified=[]),

    "deribit": dict(
        name="Deribit (opções e vol cripto)", kind="market_data", registered=True,
        modules=["sources/deribit.py", "deribit_api.py"],
        endpoints=["https://www.deribit.com/api/v2/public"],
        auth="none", auth_note="public JSON-RPC over HTTP, read-only, no key",
        coverage="BTC and ETH option chains (mark_iv, bid/ask/mark, OI, volume), DVOL 30d implied vol index history, historical volatility, perpetual and dated futures term structure / basis",
        delay=_d("realtime", "live exchange mark/book snapshots cached 2 min; DVOL daily candles cached 15 min", "code"),
        revision="live book snapshots overwrite on refresh; closed DVOL daily candles are stable",
        fallback=[], fallback_note="stale cache on failure; if Deribit HV is empty, 30d realized vol is computed from spot candles",
        cache=[_c("sources/deribit.py:BOOK_TTL", 120), _c("sources/deribit.py:DVOL_TTL", 900), _c("sources/deribit.py:HV_TTL", 1800)],
        rate=_r("public REST rate limit ~20 req/s (paced to 4/s in code)", min_interval={"Deribit": 0.25}),
        policy=_p("sqlite_cache", "allowed", PUBLIC,
                  [r"^/api/deribit/overview/([A-Za-z0-9.\-]+)$", r"^/api/deribit/chain/([A-Za-z0-9.\-]+)$", r"^/api/deribit/ivs/([A-Za-z0-9.\-]+)$"],
                  "public market data, read-only"),
        existing_tests=["test_dg5_sources.py"], fixtures_gap="pure parsers covered by fixtures in test_dg5_sources.py", canary="deribit",
        unverified=[]),

    "wikimedia": dict(
        name="Wikimedia Pageviews", kind="alt", registered=True,
        modules=["sources/wikimedia.py", "attention.py", "sources/wikiviews.py"],
        endpoints=["https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article"],
        auth="none", auth_note="open REST API; sends a descriptive User-Agent without personal data",
        coverage="Daily human (agent=user) Wikipedia pageviews per explicitly mapped company article (curated B3/US/crypto table + S&P 500 wikitext links); sources/wikiviews.py reads an article's whole daily history from 2015-07-01 in one call for ALTD (monthly = sum of complete months)",
        delay=_d("eod", "daily pageview counts published for completed UTC days", "docs"),
        revision="daily counts are stable once published; cached 12 h",
        fallback=[], fallback_note="stale cache on failure; unmapped tickers fail explicitly without guessing",
        cache=[_c("sources/wikimedia.py:TTL", 43200), _c("sources/wikimedia.py:MAP_TTL", 604800), _c("sources/wikiviews.py:TTL", 86400)],
        rate=_r("polite pacing (0.2 s gap in code)", min_interval={"Wikimedia": 0.2}),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/attn/([A-Za-z0-9._^=\-]+)$", ALTD_TREND],
                  "CC0 1.0; watch-list ranking (/api/attn/rank?tickers=) is personal"),
        existing_tests=["test_dg5_sources.py", "test_altd_sources.py"], fixtures_gap="pure parsers covered by fixtures in test_dg5_sources.py and test_altd_sources.py", canary="wikimedia",
        unverified=[]),

    "stocktwits": dict(
        name="StockTwits", kind="alt", registered=True,
        modules=["sources/stocktwits.py", "socialfeed.py", "newstrends.py"],
        endpoints=["https://api.stocktwits.com/api/2/streams/symbol/{SYMBOL}.json", "https://api.stocktwits.com/api/2/trending/symbols.json"],
        auth="none", auth_note="public endpoints without a key; the worker's default User-Agent (a browser UA gets a Cloudflare challenge)",
        coverage="Bullish/Bearish labels and message times for a public universe (trending + ApeWisdom top + US news tickers + B3 ADRs, cap 60); only id/time/label stored, never bodies or users",
        delay=_d("realtime", "polled round-robin while an NTRD panel is open (stops 10 min after the last request)", "code"),
        revision="messages can be deleted upstream; stored labels kept 30 days",
        fallback=[], fallback_note="gaps in the polled spans show n/a, never 0",
        cache=[_c("socialfeed.py:RETENTION_S", 2592000)],
        rate=_r("undocumented; ~200/h observed — the poller spends at most 150 calls/h, 24 s apart", min_interval={"StockTwits": 2.0}),
        policy=_p("sqlite_cache", "personal_use", PUBLIC, [r"^/api/ntrd/([A-Za-z0-9.\-^]+)$"],
                  "uso pessoal; only labels/counts are shown; /api/ntrd?tickers= is personal"),
        existing_tests=["test_socialfeed.py"], fixtures="stocktwits", canary="stocktwits",
        unverified=["rate"]),

    "apewisdom": dict(
        name="ApeWisdom", kind="alt", registered=True,
        modules=["sources/apewisdom.py", "socialfeed.py", "newstrends.py"],
        endpoints=["https://apewisdom.io/api/v1.0/filter/all-stocks/page/{N}"],
        auth="none", auth_note="open API, no key",
        coverage="forum mention counts (24 h, with the previous 24 h), upvotes and rank for the top stocks (3 pages)",
        delay=_d("delayed", "rolling 24 h counts, refreshed upstream every few minutes; snapshotted hourly", "docs"),
        revision="rolling counts; hourly snapshots kept 30 days",
        fallback=[], fallback_note="stale cache on failure; tickers outside the top pages show n/a",
        cache=[_c("sources/apewisdom.py:TTL", 900)],
        rate=_r("no documented limit; polite pacing", min_interval={"ApeWisdom": 1.0}),
        policy=_p("sqlite_cache", "personal_use", PUBLIC, [r"^/api/ntrd/([A-Za-z0-9.\-^]+)$"], "uso pessoal; counts only"),
        existing_tests=["test_socialfeed.py"], fixtures="apewisdom", canary="apewisdom",
        unverified=[]),

    "mt5": dict(
        name="MetaTrader 5 da corretora (B3 tempo real)", kind="market_data", registered=True,
        modules=["mt5feed.py", "bidask.py", "orderbook.py", "intraday.py"],
        endpoints=[],
        auth="none", auth_note="no key: the MetaTrader5 package (pack realtime) attaches to the terminal the user opened and logged in; PersonalBB never logs in, never stores broker credentials and never reads the account",
        coverage="B3 (and whatever the broker lists) from the user's MetaTrader 5: last / bid / ask (header), market depth as the broker sends it (DOM), prints with the aggressor side from the tick flags (TAS), M1…H1 bars with up to SPAN_MAX days per request (CHART intraday, /api/mt5/bars); no orders, positions, deals, history or account data",
        delay=_d("realtime", "as the terminal receives it from the broker; quote and book memo 0.5 s in memory", "code"),
        revision="none: each read overwrites; bars as the terminal holds them",
        fallback=[], fallback_note="when MT5 is not installed, closed, logged out or switched off, bidask / DOM / TAS / CHART keep their own sources (B3 header and book stay '—', intraday goes to brapi or Yahoo); a failing MT5 read of a served symbol answers its error",
        cache=[_c("mt5feed.py:QUOTE_TTL", 0.5, "ttl (memory)"), _c("mt5feed.py:BOOK_TTL", 0.5, "ttl (memory)"),
               _c("mt5feed.py:STATUS_TTL", 10.0, "ttl (memory)")],
        cache_note="nothing is persisted: no kv, no sqlite (intraday.py returns MT5 bars before its kv cache)",
        rate=_r(None),
        policy=_p("memory_only", "personal_use", PUBLIC,
                  [r"^/api/mt5/quote/([A-Za-z0-9._$@#\-]{1,24})$", r"^/api/mt5/book/([A-Za-z0-9._$@#\-]{1,24})$",
                   r"^/api/mt5/ticks/([A-Za-z0-9._$@#\-]{1,24})$", r"^/api/mt5/bars/([A-Za-z0-9._$@#\-]{1,24})$"],
                  "dados da corretora do usuário — uso pessoal, não distribuir; /api/mt5/status é diagnóstico (never)"),
        existing_tests=["test_mt5feed.py"], fixtures_gap="a fake MetaTrader5 module with recorded-shape answers inside test_mt5feed.py (no terminal in CI)",
        canary_gap="needs the user's own logged-in terminal; never run unattended",
        unverified=["coverage"]),

    # ---------------- Brazilian regulator sector KPIs (SKPI / DG-1)
    "susep_ses": dict(
        name="SUSEP SES (Estatísticas de Seguros)", kind="alt", registered=False,
        modules=["sources/susep.py", "sources/skpi.py", "sectorkpi.py"],
        endpoints=["https://www2.susep.gov.br/download/estatisticas/BaseCompleta.zip",
                   "https://www2.susep.gov.br/menuestatistica/ses/principal.aspx"],
        auth="none", auth_note="public open-data archive (HTTP Range member fetch), no key",
        coverage="Monthly direct/earned premiums, incurred claims, loss ratio, market share and top lines by insurer (BBSE3, PSSA3, CXSE3, IRBR3 + peers)",
        delay=_d("scheduled", "monthly SES base updated periodically by SUSEP (usually 1–2 months lag)", "code"),
        revision="refetch replaces the reduced monthly table in kvcache",
        fallback=[], fallback_note="stale kvcache copy served when SUSEP is unreachable",
        cache=[_c("sources/susep.py:TTL", 86400)],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/skpi$", r"^/api/skpi/([A-Za-z0-9._\-]+)$", r"^/api/skpi/series/([A-Za-z0-9:_.\-]+)$", SERIES], "dados abertos SUSEP"),
        existing_tests=["test_sectorkpi.py"], fixtures_gap="covered by fixture CSVs in test_sectorkpi.py", canary_gap="no canary yet",
        unverified=[]),

    "anac_air": dict(
        name="ANAC (Dados Estatísticos do Transporte Aéreo)", kind="alt", registered=False,
        modules=["sources/anac.py", "sectorkpi.py"],
        endpoints=["https://sistemas.anac.gov.br/dadosabertos/Voos%20e%20opera%C3%A7%C3%B5es%20a%C3%A9reas/Dados%20Estat%C3%ADsticos%20do%20Transporte%20A%C3%A9reo/Dados_Estatisticos.csv"],
        auth="none", auth_note="public open-data CSV (HTTP Range tail slice), no key",
        coverage="Monthly airline RPK, ASK, load factor, paid passengers, departures and domestic RPK share (AZUL4, GOLL4 + LATAM peer)",
        delay=_d("scheduled", "monthly carrier filings published by ANAC", "code"),
        revision="refetch replaces the reduced monthly table in kvcache",
        fallback=[], fallback_note="stale kvcache copy served when ANAC is unreachable",
        cache=[_c("sources/anac.py:TTL", 86400)],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/skpi$", r"^/api/skpi/([A-Za-z0-9._\-]+)$", SERIES], "dados abertos ANAC"),
        existing_tests=["test_sectorkpi.py"], fixtures_gap="covered by fixture CSV in test_sectorkpi.py", canary_gap="no canary yet",
        unverified=[]),

    "ans_benef": dict(
        name="ANS (Beneficiários por Operadora)", kind="alt", registered=False,
        modules=["sources/ans.py", "sectorkpi.py"],
        endpoints=["https://dadosabertos.ans.gov.br/FTP/PDA/beneficiarios_vinculos_tipo_contratacao_vda/Beneficiarios_operadora_e_carteira.csv",
                   "https://dadosabertos.ans.gov.br/FTP/PDA/operadoras_de_plano_de_saude_ativas/Relatorio_cadop.csv"],
        auth="none", auth_note="public open-data CSV, no key",
        coverage="Monthly medical-hospital and dental beneficiaries and medical market share by operator (HAPV3, RDOR3, PSSA3 + peers)",
        delay=_d("scheduled", "monthly ANS SIB consolidated release", "code"),
        revision="refetch replaces the reduced monthly table in kvcache",
        fallback=[], fallback_note="stale kvcache copy served when ANS is unreachable",
        cache=[_c("sources/ans.py:TTL", 86400)],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/skpi$", r"^/api/skpi/([A-Za-z0-9._\-]+)$", SERIES], "dados abertos ANS"),
        existing_tests=["test_sectorkpi.py"], fixtures_gap="covered by fixture CSV in test_sectorkpi.py", canary_gap="no canary yet",
        unverified=[]),

    "anatel_acessos": dict(
        name="ANATEL (Acessos Móveis e Banda Larga Fixa)", kind="alt", registered=False,
        modules=["sources/anatel.py", "sectorkpi.py"],
        endpoints=["https://www.anatel.gov.br/dadosabertos/paineis_de_dados/acessos/acessos_telefonia_movel.zip",
                   "https://www.anatel.gov.br/dadosabertos/paineis_de_dados/acessos/acessos_banda_larga_fixa.zip"],
        auth="none", auth_note="public open-data ZIPs (HTTP Range *_Colunas.csv fetch), no key",
        coverage="Monthly mobile accesses (total, postpaid/5G mix, share) and fixed broadband (total, fiber mix, share) for VIVT3, TIMS3, BRIT3, DESK3, FIQE3 + Claro peer",
        delay=_d("scheduled", "monthly telecom access files published by ANATEL", "code"),
        revision="refetch replaces the reduced monthly table in kvcache",
        fallback=[], fallback_note="stale kvcache copy served when ANATEL is unreachable",
        cache=[_c("sources/anatel.py:TTL", 86400)],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/skpi$", r"^/api/skpi/([A-Za-z0-9._\-]+)$", SERIES], "dados abertos ANATEL"),
        existing_tests=["test_sectorkpi.py"], fixtures_gap="covered by fixture CSVs in test_sectorkpi.py", canary_gap="no canary yet",
        unverified=[]),

    "anp_prod": dict(
        name="ANP (Produção de Petróleo e Gás por Campo/Concessionário)", kind="alt", registered=False,
        modules=["sources/anp_prod.py", "sectorkpi.py"],
        endpoints=["https://www.gov.br/anp/pt-br/centrais-de-conteudo/dados-abertos/fase-de-desenvolvimento-e-producao",
                   "https://www.gov.br/anp/pt-br/centrais-de-conteudo/dados-abertos/arquivos/arquivos-fase-de-desenvolvimento-e-producao/informacoes-sobre-campos/extracao-campo-concessionarios.csv"],
        auth="none", auth_note="public open-data CSVs, no key",
        coverage="Monthly working-interest oil (kbbl/d), natural gas (MMm3/d), total hydrocarbon (kboe/d) production and Brazil share for PETR4, PRIO3, RECV3, BRAV3",
        delay=_d("scheduled", "monthly well production published by ANP", "code"),
        revision="refetch replaces the reduced monthly table in kvcache",
        fallback=[], fallback_note="stale kvcache copy served when ANP is unreachable",
        cache=[_c("sources/anp_prod.py:TTL", 86400)],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/skpi$", r"^/api/skpi/([A-Za-z0-9._\-]+)$", SERIES], "dados abertos ANP"),
        existing_tests=["test_sectorkpi.py"], fixtures_gap="covered by fixture CSVs in test_sectorkpi.py", canary_gap="no canary yet",
        unverified=[]),

    "conab_safras": dict(
        name="CONAB (Série Histórica de Safras de Grãos)", kind="alt", registered=False,
        modules=["sources/conab.py", "sectorkpi.py"],
        endpoints=["https://portaldeinformacoes.conab.gov.br/downloads/arquivos/SerieHistoricaGraos.txt"],
        auth="none", auth_note="public open-data text file, no key",
        coverage="Brazil crop-year production (Mt), planted area (Mha) and yield (kg/ha) for soybeans, corn, cotton lint, wheat and rice (context for SLCE3, AGRO3, TTEN3, SMTO3)",
        delay=_d("scheduled", "monthly CONAB crop-survey updates per safra", "code"),
        revision="refetch replaces the crop-year summary in kvcache (7 days)",
        fallback=[], fallback_note="stale kvcache copy served when CONAB is unreachable",
        cache=[_c("sources/conab.py:TTL", 604800)],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/skpi$", r"^/api/skpi/([A-Za-z0-9._\-]+)$", SERIES], "dados abertos CONAB"),
        existing_tests=["test_sectorkpi.py"], fixtures_gap="covered by fixture file in test_sectorkpi.py", canary_gap="no canary yet",
        unverified=[]),

    "antt_siade": dict(
        name="ANTT SIADE (Produção Ferroviária por Origem e Destino)", kind="alt", registered=False,
        modules=["lab_data_imports.py"],
        endpoints=["https://dados.antt.gov.br/dataset/438a5184-09db-49a3-88c8-0bad418b4409"],
        auth="none", auth_note="public open-data CSV, no key",
        coverage="Rail cargo of one year (the 2026 file) by month, railway, product, origin and destination station, in tonnes and TKU. "
                 "Read only on the import click of LAB 07; other years are pasted by the user",
        delay=_d("scheduled", "monthly file of the regulator; its publication lag was not measured", "unverified"),
        revision="none kept: every import downloads the whole file again; a LAB version the user saves keeps the text it used",
        fallback=[], fallback_note="no fallback and no cache: when ANTT does not answer the import fails and the user pastes the CSV",
        cache=[], rate=_r(None, min_interval={"ANTT SIADE": 1.0}),
        policy=_p("none", "allowed", NEVER, [r"^/api/lab$"], "dados abertos ANTT; the text goes to the LAB 07 form and is kept only inside a version the user saves (lab.sqlite)"),
        existing_tests=["test_lab_data.py"], fixtures_gap="LAB 07 is tested on a local SIADE sample; the download itself has no fixture", canary_gap="no canary yet",
        unverified=["delay"]),

    # ---------------- research28: agriculture, barge freight and central-bank fixings
    "usda_wasde": dict(
        name="USDA WASDE (CSV mensal) e PSD de café, açúcar e carnes", kind="macro", registered=False,
        modules=["sources/usda_wasde.py"],
        endpoints=["https://www.usda.gov/sites/default/files/documents", "https://apps.fas.usda.gov/psdonline/downloads"],
        auth="none", auth_note="public files",
        coverage="World and US supply and demand from each WASDE report; PSD coffee, sugar, livestock and cotton by country (AGRI)",
        delay=_d("scheduled", "monthly, on the WASDE release day", "docs"),
        revision="one file per report, so revisions are the difference between two files; PSD files are replaced whole",
        fallback=[], fallback_note="stale kvcache copy when unreachable",
        cache=[_c("sources/usda_wasde.py:TTL_LATEST", 21600), _c("sources/usda_wasde.py:PSD_TTL", 259200)],
        rate=_r(None),
        policy=_p("sqlite_and_raw_cache", "allowed", PUBLIC, [r"^/api/agri/([A-Z]+)/balance$"], "domínio público (governo dos EUA)"),
        existing_tests=["test_agri.py"], fixtures_gap="trimmed CSV rows inline in the test", canary_gap="no canary yet", unverified=[]),

    "conab_surveys": dict(
        name="CONAB (levantamentos de safra, balanço e preços por UF)", kind="alt", registered=False,
        modules=["sources/conab_surveys.py"],
        endpoints=["https://portaldeinformacoes.conab.gov.br/downloads/arquivos"],
        auth="none", auth_note="public open-data text files, no key",
        coverage="Brazil grain, coffee and cane surveys by state, supply and demand balance, last 12 months of prices by state (AGRI)",
        delay=_d("scheduled", "monthly crop surveys (coffee and cane a few times a year)", "code"),
        revision="each survey is kept in the file; the price file holds the last 12 months",
        fallback=[], fallback_note="stale kvcache copy when unreachable",
        cache=[_c("sources/conab_surveys.py:TTL", 86400)],
        rate=_r(None),
        policy=_p("sqlite_and_raw_cache", "allowed", PUBLIC, [r"^/api/agri/([A-Z]+)/brazil$", r"^/api/agri/([A-Z]+)/market$"], "dados abertos CONAB"),
        existing_tests=["test_agri.py"], fixtures_gap="trimmed rows inline in the test", canary_gap="no canary yet", unverified=[]),

    "ibge_lspa": dict(
        name="IBGE SIDRA (LSPA, tabela 6588)", kind="macro", registered=False,
        modules=["sources/sidra_lspa.py"],
        endpoints=["https://apisidra.ibge.gov.br/values"],
        auth="none", auth_note="public API, no key",
        coverage="Monthly estimate of Brazil's crop: production, planted and harvested area of the main crops (AGRI)",
        delay=_d("scheduled", "monthly, about five weeks after the reference month", "code"),
        revision="each month revises the year's estimate; the last 13 months are read",
        fallback=[], fallback_note="stale kvcache copy when unreachable",
        cache=[_c("sources/sidra_lspa.py:TTL", 86400)],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/agri/([A-Z]+)/brazil$"], "dados públicos IBGE"),
        existing_tests=["test_agri.py"], fixtures_gap="trimmed rows inline in the test", canary_gap="no canary yet", unverified=[]),

    "usda_ams": dict(
        name="USDA AMS (Grain Transportation, agtransport.usda.gov)", kind="alt", registered=False,
        modules=["sources/ams_transport.py"],
        endpoints=["https://agtransport.usda.gov/resource"],
        auth="none", auth_note="public Socrata API, no app token",
        coverage="US grain barge rates and quotes, cash grain basis, Brazil soybean ocean and truck freight (BARG)",
        delay=_d("scheduled", "weekly (barge, basis), monthly (truck) and quarterly (ocean) report data", "docs"),
        revision="refetch replaces the history",
        fallback=[], fallback_note="stale kvcache copy when unreachable",
        cache=[_c("sources/ams_transport.py:TTL", 43200)],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/barg$", r"^/api/barg/basis$", r"^/api/barg/brazil$"], "dados abertos do governo dos EUA; a base física é coletada pela AMS na GeoGrain"),
        existing_tests=["test_barge.py"], fixtures_gap="synthetic rows in fixtures mode, trimmed rows in the test", canary_gap="no canary yet", unverified=[]),

    "cbank_fixings": dict(
        name="Fixings de bancos centrais (BoC, Norges, Riksbank, NBP, BoE, PBoC/CFETS, TCMB, BoI, CNB, BNR, BNM, BCRA, BanRep, BCCh, BCRP)", kind="macro", registered=False,
        modules=["sources/cbank_fixings.py"],
        endpoints=["https://www.bankofcanada.ca/valet/observations/group/FX_RATES_DAILY/json", "https://data.norges-bank.no/api/data/EXR",
                   "https://api.riksbank.se/swea/v1/Observations/Latest/ByGroup/130", "https://api.nbp.pl/api/exchangerates/tables/A",
                   "https://www.bankofengland.co.uk/boeapps/database/",
                   "https://www.chinamoney.com.cn/ags/ms/cm-u-bk-ccpr/CcprHisNew", "https://www.tcmb.gov.tr/kurlar/", "https://edge.boi.gov.il/FusionEdgeServer/sdmx/v2/data/",
                   "https://api.cnb.cz/cnbapi/exrates/daily", "https://curs.bnr.ro/nbrfxrates10days.xml", "https://api.bnm.gov.my/public/exchange-rate/",
                   "https://api.bcra.gob.ar/estadisticascambiarias/v1.0/", "https://www.datos.gov.co/resource/32sa-8pi3.json", "https://mindicador.cl/api/dolar",
                   "https://estadisticas.bcrp.gob.pe/estadisticas/series/api/"],
        auth="none", auth_note="public APIs, no key (the Fed H.10 series go through the FRED entry)",
        coverage="Daily reference rates of each central bank against its own currency (FXFIX)",
        delay=_d("eod", "published on the business day, at each bank's hour; Riksbank latest day only", "docs"),
        revision="refetch replaces the window",
        fallback=[], fallback_note="a source that fails is reported and left out of the matrix",
        cache=[_c("sources/cbank_fixings.py:TTL", 21600)],
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/fxfix$", r"^/api/fxfix/pair$"], "estatísticas públicas dos bancos centrais, com atribuição"),
        existing_tests=["test_fxfix.py"], fixtures_gap="synthetic rates in fixtures mode, trimmed samples in the test", canary_gap="no canary yet", unverified=[]),

    # ---------------- DG-4: identifiers, corporate graph, government contracts, emissions
    "openfigi": dict(
        name="OpenFIGI mapping API", kind="internal", registered=True,
        modules=["sources/openfigi.py", "secmaster.py"],
        endpoints=["https://api.openfigi.com/v3/mapping"],
        auth="key_optional", auth_note="OPENFIGI_API_KEY in the X-OPENFIGI-APIKEY header; without it 25 requests/min, 10 jobs per request",
        coverage="ISIN / ticker+exchange / FIGI to composite and share-class FIGI, name, listings per exchange (IDS)",
        delay=_d("static", "reference data, changes when a listing is created or retired", "docs"),
        revision="a refetch after the cache week replaces the answer",
        fallback=[], fallback_note="none: IDS shows the other identifiers and names the failure",
        cache=[_c("secmaster.py:TTL", 604800)], cache_note="kv secm:figi:<idType>:<value>:<exch>",
        rate=_r("25 requests/min and 10 jobs/request without a key; 25 per 6 s and 100 jobs with one (OpenFIGI docs)",
                min_interval={"OpenFIGI": 2.5}),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/ids/([A-Za-z0-9.\-:]+)$"], "FIGI: padrão aberto (MIT)"),
        existing_tests=["test_dg4_ids.py"], fixtures_gap="tiny mapping answers inside test_dg4_ids.py", canary_gap="no canary yet",
        unverified=[]),

    "gleif": dict(
        name="GLEIF API (LEI)", kind="internal", registered=False,
        modules=["sources/gleif.py", "secmaster.py"],
        endpoints=["https://api.gleif.org/api/v1"],
        auth="none", auth_note="keyless public API",
        coverage="LEI records (legal name, registeredAs = CNPJ for BR entities, GEM id), ISIN-LEI map, Level 2 direct/ultimate parents "
                 "with reporting exceptions, direct children (IDS tree)",
        delay=_d("scheduled", "golden copy published several times a day", "docs"),
        revision="a refetch after the cache week replaces the record",
        fallback=[], fallback_note="none: IDS shows the other identifiers and names the failure",
        cache=[_c("secmaster.py:TTL", 604800)], cache_note="kv secm:gleif:...",
        rate=_r("60 requests/min (GLEIF API terms)", min_interval={"GLEIF": 1.0}),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/ids/([A-Za-z0-9.\-:]+)/tree$"], "CC0 1.0"),
        existing_tests=["test_dg4_ids.py"], fixtures_gap="tiny lei-records answers inside test_dg4_ids.py", canary_gap="no canary yet",
        unverified=[]),

    "cnpj_rf": dict(
        name="Receita Federal - Dados Abertos CNPJ", kind="filings", registered=False,
        modules=["sources/cnpj_rf.py", "cnpjdb.py"],
        endpoints=["https://arquivos.receitafederal.gov.br/public.php/webdav"],
        auth="none", auth_note="public Nextcloud share; HTTP Basic auth with the share token the Receita publishes (not a credential)",
        coverage="monthly Empresas / Estabelecimentos / Socios zips (about 7.6 GB), filtered to listed companies and their legal-entity "
                 "group; phones and e-mails never read; natural-person partners kept for listed roots only",
        delay=_d("scheduled", "monthly snapshot (folder YYYY-MM)", "code"),
        revision="each month is a full snapshot: the next load replaces the local database",
        fallback=[], fallback_note="none: CNPJ panels say the base is not loaded",
        cache=[], cache_note="own file DATA_DIR/cnpj/cnpj.sqlite rebuilt by POST /api/cnpj/ingest; zips deleted after loading",
        rate=_r(None),
        policy=_p("raw_file_cache", "allowed", PUBLIC, [r"^/api/cnpj/([A-Za-z0-9.\-]+)$"],
                  "dados abertos (Receita Federal); QSA de pessoas fisicas nunca vai para o ASK (/qsa: never)"),
        existing_tests=["test_dg4_cnpj.py"], fixtures_gap="tiny latin-1 zips built inside test_dg4_cnpj.py", canary_gap="monthly multi-GB files",
        unverified=[]),

    "transparencia": dict(
        name="Portal da Transparencia (CGU) - API de dados", kind="alt", registered=True,
        modules=["sources/transparencia.py", "govcontracts.py"],
        endpoints=["https://api.portaldatransparencia.gov.br/api-de-dados"],
        auth="key_required", auth_note="PORTAL_TRANSPARENCIA_KEY in the chave-api-dados header (free, e-mail sign-up)",
        coverage="federal executive contracts by supplier CNPJ, payments (phase 3) by beneficiary and year (GOVC)",
        delay=_d("irregular", "as agencies publish; payments daily", "docs"),
        revision="a refetch after the cache day replaces the rows",
        fallback=[], fallback_note="none: GOVC still shows PNCP and says the key is missing",
        cache=[_c("govcontracts.py:TTL", 86400)], cache_note="kv govc:<root>",
        rate=_r("90 requests/min 06:00-23:59, 300 at night (CGU)", min_interval={"Portal da Transparência": 0.7}),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/govc/([A-Za-z0-9.\-]+)$"], "dados abertos do governo federal"),
        existing_tests=["test_dg4_govc.py"], fixtures_gap="tiny answers inside test_dg4_govc.py", canary_gap="needs a key",
        unverified=[]),

    "pncp": dict(
        name="PNCP - Portal Nacional de Contratacoes Publicas (busca)", kind="alt", registered=False,
        modules=["sources/pncp.py", "govcontracts.py"],
        endpoints=["https://pncp.gov.br/api/search/"],
        auth="none", auth_note="keyless; the portal's own search service (the consultation API has no supplier filter)",
        coverage="contracts of every sphere published under Lei 14.133/2021, matched by supplier CNPJ root (GOVC)",
        delay=_d("irregular", "as agencies publish", "docs"),
        revision="a refetch after the cache day replaces the rows",
        fallback=[], fallback_note="none: GOVC names the failure and shows the CGU half",
        cache=[_c("govcontracts.py:TTL", 86400)], cache_note="kv govc:<root>",
        rate=_r(None, min_interval={"PNCP": 1.0}),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/govc/([A-Za-z0-9.\-]+)$"], "dados abertos (PNCP)"),
        existing_tests=["test_dg4_govc.py"], fixtures_gap="tiny search answers inside test_dg4_govc.py", canary_gap="unofficial search service",
        unverified=["delay"]),

    "climatetrace": dict(
        name="Climate TRACE API (beta)", kind="alt", registered=False,
        modules=["sources/climatetrace.py", "co2.py"],
        endpoints=["https://api.climatetrace.org/v6"],
        auth="none", auth_note="keyless beta API",
        coverage="emitting assets with owners (GEM ids) and t CO2e, owner search, country totals and sectors (CO2)",
        delay=_d("scheduled", "annual estimates; the record carries its year", "docs"),
        revision="model re-runs replace estimates; a refetch after the cache month picks them up",
        fallback=[], fallback_note="none: CO2 names the failure",
        cache=[_c("co2.py:TTL", 2592000)], cache_note="kv co2:...",
        rate=_r("beta API: keep volume low (Climate TRACE)", min_interval={"Climate TRACE": 0.5}),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/co2/([A-Za-z0-9.\-]+)$"], "CC BY 4.0 - cite Climate TRACE"),
        existing_tests=["test_dg4_co2.py"], fixtures_gap="tiny answers inside test_dg4_co2.py", canary_gap="beta API",
        unverified=[]),

    # ---------------- PL-1: the collector that keeps what the sources above will not serve again
    "tsstore_collector": dict(
        name="TSSTORE (coletor local de séries / local time-series collector)", kind="internal", registered=False,
        modules=["tsstore.py"],
        endpoints=[],
        auth="none", auth_note="no source of its own: it calls intraday.fetch (1-minute bars: brapi with a token or Yahoo for B3, Yahoo with pre/post market for the US, Coinbase / Binance, perps, Yahoo for YF / FX / commodities) and quotes.py (end-of-day rows) — never MetaTrader 5 — so those sources' keys, throttles, breakers and the download cap apply",
        coverage="for the securities the user follows (W lists synced to ALRT, open ledger positions, enabled SALT price rules, extra ids): 1-minute bars of each completed session (5 days back after an absence), end-of-day quote rows (B3, US, weekday markets); roll-ups to 5-minute and 1-hour bars; gaps recorded, never filled",
        delay=_d("scheduled", "each security once per completed session (30 min after its capture window: B3 close + 15 min, US 20:00 New York), 24/7 markets every 6 h; the loop wakes every 5 min and yields to interactive downloads", "code"),
        revision="append-only: an open day takes the source's latest value for a bar; a closed day is immutable and rows it lacks make a new file version that supersedes it",
        fallback=[], fallback_note="none of its own: a failed fetch is retried with backoff (30 min doubling to 6 h) and the uncovered session becomes a gap with its reason when the day closes",
        cache=[_c("tsstore.py:LOOP_SECONDS", 300, "poll"), _c("tsstore.py:CRYPTO_EVERY", 21600, "poll (24/7 markets)"),
               _c("tsstore.py:SESSION_MARGIN", 1800, "delay after a capture window")],
        cache_note="files under DATA_DIR/tsstore (docs/tsstore.md), budget 8 GiB by default (settings:tsstore)",
        rate=_r(None, code=[_c("tsstore.py:REQUEST_GAP", 1.0, "seconds between two collector fetches"),
                            _c("tsstore.py:US_PER_HOUR", 30, "US end-of-day rows per hour")]),
        policy=_p("timeseries_store", "personal_use", PERSONAL, [r"^/api/tsstore$", r"^/api/tsstore/bars/([A-Za-z0-9._^=\-]+)$"],
                  "uso pessoal: o arquivo guarda dados de fontes com licença de uso pessoal (Yahoo, brapi) e segue as listas do usuário; não distribuir"),
        existing_tests=["test_tsstore.py"], fixtures_gap="fake sources and a fake clock inside test_tsstore.py (no network)",
        canary_gap="no source of its own: the sources it calls have theirs",
        unverified=[]),

    "regs": dict(
        name="Regulatory feeds (REGS)", kind="news", registered=True,
        modules=["sources/regulatory_feeds.py", "sources/regfeeds_br.py", "sources/regfeeds_amer.py", "sources/regfeeds_eu.py",
                 "sources/regfeeds_apac.py", "regs.py", "regs_brief.py", "regs_classify.py"],
        endpoints=[
            # Brazil
            "https://conteudo.cvm.gov.br/feed/legislacao.xml", "https://www.gov.br/cvm/pt-br",
            "https://www.bcb.gov.br/api/feed/app/normativos/normativos", "https://www.bcb.gov.br/api/search/app/normativos/buscanormativos",
            "https://www.bcb.gov.br/api/conteudo/app/normativos/exibenormativo", "https://www.bcb.gov.br/api/conteudo/app/normativos/exibeoutrasnormas",
            "https://www2.susep.gov.br/safe/scripts/bnweb/bnmapi.exe", "https://previc.bnweb.org/scripts/bnweb/bnmapi.exe",
            "https://normas.receita.fazenda.gov.br/api/indexacao/ato/pesquisar", "https://dadosabertos.camara.leg.br/api/v2/proposicoes",
            "https://legis.senado.leg.br/dadosabertos/processo", "https://www.b3.com.br/pt_br/regulacao/oficios-e-comunicados/oficios-e-comunicados/",
            # Americas
            "https://www.federalregister.gov/api/v1/documents.json", "https://www.sec.gov/rules-regulations/rulemaking-activity",
            "https://www.federalreserve.gov/feeds/bankinginfo-rss.xml", "https://www.federalreserve.gov/feeds/press_enforcement.xml",
            "https://www.occ.gov/rss/occ_bulletins.xml", "https://public.govdelivery.com/topics/USFDIC_19/feed.rss",
            "https://public.govdelivery.com/topics/USTREAS_49/feed.rss", "https://public.govdelivery.com/topics/USTREAS_61/feed.rss",
            "https://www.fincen.gov/news/index.xml", "https://www.cftc.gov/RSS/RSSENF/rssenf.xml", "https://www.cftc.gov/RSS/RSSST/rssst.xml",
            "https://www.finra.org/rules-guidance/notices/rss", "https://www.finra.org/media-center/newsreleases/rss",
            "https://www.osfi-bsif.gc.ca/en/rss.xml", "https://api.io.canada.ca/io-server/gc/news/en/v2", "https://gazette.gc.ca/rss/p1-eng.xml",
            "https://gazette.gc.ca/rss/p2-eng.xml", "https://sidof.segob.gob.mx/dof/sidof/buscarNotas/titulo/",
            # EU, UK, Switzerland
            "https://ec.europa.eu/commission/presscorner/api/rss", "https://ec.europa.eu/info/law/better-regulation/brpapi/searchInitiatives",
            "https://ec.europa.eu/commission/presscorner/api/documents", "https://finance.ec.europa.eu/node/1408/rss_en",
            "https://eur-lex.europa.eu/EN/display-feed.rss", "https://www.eba.europa.eu/news-press/news/rss.xml",
            "https://www.esma.europa.eu/press-news/consultations", "https://www.eiopa.europa.eu/node/3/rss_en",
            "https://www.bankingsupervision.europa.eu/rss/pub.html", "https://www.srb.europa.eu/en/rss",
            "https://www.europarl.europa.eu/rss/committee/econ/en.xml", "https://www.consilium.europa.eu/en/rss/pressreleases.ashx",
            "https://www.fca.org.uk/publications/rss.xml", "https://www.bankofengland.co.uk/rss/prudential-regulation-publications",
            "https://www.gov.uk/api/search.json", "https://www.gov.uk/api/content", "https://www.finma.ch/en/rss/news/",
            # APAC and global standard setters
            "https://www.hkma.gov.hk/eng/other-information/rss/", "https://www.sfc.hk/en/RSS-Feeds/",
            "https://apps.sfc.hk/edistributionWeb/api/circular/content", "https://download.asic.gov.au/asic-nga/data/",
            "https://www.apra.gov.au/news-and-publications", "https://www.rba.gov.au/rss/rss-cb-media-releases.xml",
            "https://www.fsa.go.jp/fsaEnNewsList_rss2.xml", "https://www.rbi.org.in/notifications_rss.xml", "https://www.rbnz.govt.nz/feeds/news",
            "https://www.bis.org/committees/", "https://www.fsb.org/feed/", "https://www.iosco.org/rss/rss.xml", "https://www.ifrs.org/",
            "https://news.google.com/rss/search",
        ],
        auth="none", auth_note="public RSS / Atom / JSON APIs of regulators, gazettes and legislatures, no key (sec.gov requests carry the user's SEC_USER_AGENT when it is set)",
        coverage="about 98 official feeds by region (Brazil, Americas, EU/UK/CH, APAC, global standard setters) plus 22 BI regulator feeds copied from bi_item (MIRRORS): rules, proposals, consultations with comment deadlines, guidance, enforcement, legislation; title, link, lead <= 300 characters, references, deadlines and effective dates; official abstracts <= 2000 characters only where the licence allows reuse",
        delay=_d("realtime", "as each regulator publishes; polled on each feed's interval (60 min to 12 h); the Federal Register lags the agencies' own releases by days", "code"),
        revision="items keyed by canonical link; a feed that re-surfaces an edited item updates title, lead and dates (updated_at) and keeps first_seen",
        fallback=[], fallback_note="a feed that fails shows its error in REGS → Sources and its interval doubles (at most 6 h); the others keep working",
        cache=[_c("sources/regulatory_feeds.py:MAX_BYTES", 3_000_000, "cap"), _c("regs_brief.py:DOC_TTL", 30 * 86_400, "official text of API sources")],
        cache_note="regs_item is the archive (no age pruning; regs.MAX_ITEMS cap); conditional GET with ETag / Last-Modified; AI briefs cached in kv ai:regs:",
        rate=_r(None, code=[_c("regs.py:MIN_HOST_PAUSE", 1.0, "seconds between two requests to one host")]),
        policy=_p("sqlite_cache", "personal_use", PUBLIC, [r"^/api/regs/items$", r"^/api/regs/home$", r"^/api/regs/item/([0-9a-f]{20})$"],
                  "official publications: title, link and lead; each feed's licence remark is in the registry; official text shown only for public-domain / OGL / EU reuse / CC BY / official acts"),
        existing_tests=["test_regs.py", "test_regs_brief.py", "test_regs_classify.py", "test_regfeeds_br.py", "test_regfeeds_amer.py",
                        "test_regfeeds_eu.py", "test_regfeeds_apac.py"],
        fixtures_gap="many dialects: real excerpts per feed in tests/fixtures/regs/, tested by the test_regfeeds_* modules, not the 4-case shape",
        canary_gap="about 98 feeds: REGS → Sources (/api/regs/feeds) shows each feed's last poll and error",
        unverified=["delay"]),

    # ---------------- ALTD / SMF: category spending panels (spend.py, /api/spend/*; docs/altd.md section 5)
    "carts": dict(
        name="Chicago Fed CARTS (varejo semanal)", kind="alt", registered=False,
        modules=["sources/carts.py"],
        endpoints=["https://data.chicagofed.org/cfed-drm-chicago/CARTS",
                   "https://api.data.chicagofed.org/CARTS/retail-and-food-services-sales-ex-auto-csv.csv"],
        auth="none", auth_note="public files behind chicagofed.org's CARTS page (found through the site's JSON manifest), no credential",
        coverage="US retail and food services ex autos (Chicago Fed Advance Retail Trade Summary): weekly index (weeks ending on "
                 "the 7th/14th/21st/28th) and monthly values (Census MARTS/MRTS where published, the CARTS projection for the "
                 "nowcast month); seasonally adjusted US$ millions at a monthly rate; no category split",
        delay=_d("scheduled", "weekly releases after each CARTS week; the lag was not measured", "unverified"),
        revision="every release re-estimates recent weeks and the projection; published Census months replace the projection "
                 "(code: carts.monthly_from)",
        fallback=[_fb("fred", "SPEND varejo semanal", "sources/carts.py", "out = _fred()")],
        fallback_note="FRED series CARTS (the same weekly values, rounded) when the manifest and the CSV fail; the series then "
                      "says origin fred and carries a note; only a fresh FRED answer is used: when FRED too serves just its own "
                      "old copy, the previous CARTS record is served as stale",
        cache=[_c("sources/carts.py:TTL", 43200)],
        cache_note="kv spend:carts:v1 (kvcache: the stale copy is served when a refresh fails)",
        rate=_r(None, min_interval={"Chicago Fed": 1.0}, code=[_c("sources/carts.py:MIN_GAP", 1.0, "pacing")]),
        policy=_p("sqlite_cache", "personal_use", PUBLIC, [r"^/api/spend/series$", r"^/api/spend/heatmap$"],
                  "© Chicago Fed (FRED marks CARTS as copyrighted): uso pessoal com citação, não distribuir"),
        existing_tests=["test_spend_sources.py", "test_spend.py"],
        fixtures_gap="synthetic CARTS-shaped data in fixtures mode; parsers tested offline with inline samples in test_spend_sources.py",
        canary="carts", unverified=["delay"]),

    "stone_ivs": dict(
        name="Stone Índice do Varejo (IVS e Abrasel-Stone)", kind="alt", registered=False,
        modules=["sources/stone_ivs.py"],
        endpoints=["https://conteudo.stone.com.br/indice-do-varejo/", "https://conteudo.stone.com.br/wp-content/uploads"],
        auth="none", auth_note="public page and CSV downloads, no credential",
        coverage="Brazil retail in Stone's merchant base (card, voucher and Pix sales in physical stores): general index (narrow, "
                 "broad, income- and credit-sensitive), 8 activities and restaurants (Abrasel-Stone); deflated volume index, not "
                 "seasonally adjusted, with Stone's own y/y; monthly, Brasil rows only",
        delay=_d("scheduled", "monthly, early in the next month; the lag was not measured", "unverified"),
        revision="a release may restate history; the whole CSV is re-read on every refresh",
        fallback=[], fallback_note="none: the CSV links are scraped from the page, else the usual upload paths of recent months "
                                   "are tried (stone_ivs.guess_links); a failed refresh serves the cached copy; when only the "
                                   "Abrasel-Stone file fails, the previous restaurants series is kept and served as stale with its "
                                   "download time (record key 'kept')",
        cache=[_c("sources/stone_ivs.py:TTL", 43200)],
        cache_note="kv spend:stone:v1",
        rate=_r(None, min_interval={"Stone": 1.0}, code=[_c("sources/stone_ivs.py:MIN_GAP", 1.0, "pacing")]),
        policy=_p("sqlite_cache", "personal_use", PUBLIC, [r"^/api/spend/series$", r"^/api/spend/heatmap$"],
                  "arquivos públicos da Stone sem licença declarada: uso pessoal com citação, não distribuir"),
        existing_tests=["test_spend_sources.py", "test_spend.py"],
        fixtures_gap="synthetic Stone-shaped data in fixtures mode; parsers tested offline with inline samples in test_spend_sources.py",
        canary="stone_ivs", unverified=["delay"]),

    "ibge_pmc": dict(
        name="IBGE PMC por atividade (SIDRA)", kind="macro", registered=False,
        modules=["sources/sidra_pmc.py"],
        endpoints=["https://apisidra.ibge.gov.br/values/t/8882/n1/all/v/7169,11709/p/last%20132/c11046/56734/c85/all"],
        auth="none", auth_note="open API",
        coverage="PMC retail sales volume (2022 = 100, not seasonally adjusted) with IBGE's y/y: narrow and broad totals (tables "
                 "8880 / 8881) and activities (8882, plus vehicles, construction materials and cash & carry from 8883); 132 months",
        delay=_d("scheduled", "IBGE release calendar, about 5-6 weeks after the month", "docs"),
        revision="recent months are revised at each release; the whole window is re-read on refresh",
        fallback=[], fallback_note="none: a failed refresh serves the cached table (stale)",
        cache=[_c("sources/sidra_pmc.py:TTL", 43200)],
        cache_note="kv spend:pmc:<table>:v1",
        rate=_r(None, min_interval={"IBGE SIDRA": 1.0},
                code=[_c("sources/sidra_pmc.py:MIN_GAP", 1.0, "pacing of the net source IBGE SIDRA (shared with inflation.py, tesouro.py)")]),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/spend/series$", r"^/api/spend/heatmap$"], "dados públicos do IBGE, citar a fonte"),
        existing_tests=["test_spend_sources.py", "test_spend.py"],
        fixtures_gap="synthetic PMC-shaped data in fixtures mode; parser tested offline with inline SIDRA rows in test_spend_sources.py",
        canary_gap="the ibge_sidra canary watches the SIDRA API; sidra_pmc.test() reads table 8880",
        unverified=[]),

    "bcb_pix": dict(
        name="BCB Pix por CNAE do recebedor (Olinda)", kind="alt", registered=False,
        modules=["sources/bcb_pix.py"],
        endpoints=["https://olinda.bcb.gov.br/olinda/servico/Pix_DadosAbertos/versao/v1/odata/CnaePorteRecebedor"],
        auth="none", auth_note="open data (Olinda OData), no credential",
        coverage="Pix person-to-business payments (P2B) by the receiver's CNAE section A-U: R$ and transaction counts summed per "
                 "month from 2020-11 (launch of Pix)",
        delay=_d("scheduled", "a month appears a few days after it ends and keeps changing for a while (seen live 2026-12-03); "
                              "the latest month is flagged provisional", "unverified"),
        revision="recent months change: each refresh re-reads the last 3 months, and the whole history every 30 days (code)",
        fallback=[], fallback_note="none: a failed refresh serves the cached monthly sums (stale)",
        cache=[_c("sources/bcb_pix.py:TTL", 43200), _c("sources/bcb_pix.py:FULL_EVERY", 2592000, "full re-read")],
        cache_note="kv spend:pix:v1 holds only the monthly sums per section",
        rate=_r(None, min_interval={"BCB Pix": 1.0}, code=[_c("sources/bcb_pix.py:MIN_GAP", 1.0, "pacing")]),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/spend/series$", r"^/api/spend/heatmap$"],
                  "ODbL (dadosabertos.bcb.gov.br): citar a fonte"),
        existing_tests=["test_spend_sources.py", "test_spend.py"],
        fixtures_gap="synthetic sums in fixtures mode; aggregation tested offline with inline Olinda rows in test_spend_sources.py",
        canary_gap="no canary yet: bcb_pix.test() reads the last complete month", unverified=["delay"]),

    "nyfed_ehi": dict(
        name="NY Fed EHI (gasto por faixa de renda)", kind="alt", registered=False,
        modules=["sources/nyfed_ehi.py"],
        endpoints=["https://www.newyorkfed.org/medialibrary/research/interactives/data/economic-heterogeneity-indicators/downloads/ehi-national-data.xlsx"],
        auth="none", auth_note="public spreadsheet",
        coverage="Economic Heterogeneity Indicators: y/y spending by household income band (<$40k / $40-125k / $125k+) for "
                 "retail, food & beverage and gasoline, nominal and real, monthly (Numerator receipt panel)",
        delay=_d("scheduled", "monthly; the latest month was 3-4 months old on 2026-12-03", "unverified"),
        revision="the workbook is re-read whole on refresh; history may be restated",
        fallback=[], fallback_note="none: a failed refresh serves the cached parse (stale)",
        cache=[_c("sources/nyfed_ehi.py:TTL", 86400)],
        cache_note="kv spend:ehi:v1 (the parsed spending sheets only)",
        rate=_r(None),
        policy=_p("sqlite_cache", "allowed", PUBLIC, [r"^/api/spend/cohorts$", r"^/api/spend/series$"], "uso com citação (NY Fed)"),
        existing_tests=["test_spend_sources.py", "test_spend.py"],
        fixtures_gap="synthetic cohorts in fixtures mode; xlsx reader tested offline with an in-memory workbook in test_spend_sources.py",
        canary_gap="no canary yet: nyfed_ehi.test() checks the six spending sheets", unverified=["delay"]),

    # ---------------- ALTD: digital and store signals per company (altd_capture.py, /api/altd/*; docs/altd.md section 6)
    "tranco": dict(
        name="Tranco (domain popularity rank)", kind="alt", registered=False,
        modules=["sources/tranco.py", "altd_capture.py"],
        endpoints=["https://tranco-list.eu/api/ranks/domain/{domain}"],
        auth="none", auth_note="keyless 'Alpha' API (an account is only needed to create custom lists)",
        coverage="Daily Tranco rank of each mapped domain (top 1M, global, pay-level domains; a 30-day blend of CrUX, Cloudflare Radar, Umbrella, Majestic and Farsight). The API answers about the last 30-40 days: the longer history is what the daily ALTD capture keeps (altd_web_rank). A rank, never visits",
        delay=_d("eod", "a new list every day; the newest rank is the previous day's", "code"),
        revision="a published day's rank never changes; methodology breaks in 2020-04 and 2023-08-01",
        fallback=[], fallback_note="stale cache on failure; the ranks already captured stay in altd_web_rank",
        cache=[_c("sources/tranco.py:TTL", 43200)],
        rate=_r("one query per second (HTTP 429 above); paced 1.1 s in code", min_interval={"Tranco": 1.1}),
        policy=_p("sqlite_cache", "personal_use", PUBLIC, [ALTD_TREND],
                  "the list includes CC BY-NC data (Cloudflare Radar): personal use; the capture table is PERSONAL (its universe includes user-added tickers)"),
        existing_tests=["test_altd_sources.py", "test_altd_capture.py"],
        fixtures_gap="parser, paced fetch and capture covered offline in test_altd_sources.py / test_altd_capture.py", canary="tranco",
        unverified=[]),

    "gtrends": dict(
        name="Google Trends (unofficial web API)", kind="alt", registered=False,
        modules=["sources/gtrends.py"],
        endpoints=["https://trends.google.com/trends/", "https://trends.google.com/trends/api/explore",
                   "https://trends.google.com/trends/api/widgetdata/multiline"],
        auth="none", auth_note="no key: the session cookie (NID) of the public home page, kept in memory for an hour; nothing personal is sent",
        coverage="Search interest 0-100 (relative to each request's peak, sampled) of up to 5 terms per request: weekly over 5 years / 12 months, daily over 3 / 1 months, per country or worldwide; the terms come from the ALTD entity mapping. Search interest, never traffic",
        delay=_d("delayed", "the current week (or day) is included and marked partial (isPartial)", "code"),
        revision="every request is re-sampled and rescaled to its own peak: a refetch can move the whole series by a few points",
        fallback=[], fallback_note="stale cache on failure; an HTTP 429 starts a 60 s back-off and two in a row stop the calls until the next UTC day; a session Google marks as automated (USER_TYPE_SCRAPER, every try from the dev PC on 2026-12-03) gets no data call and stops the calls until the next UTC day too",
        cache=[_c("sources/gtrends.py:TTL", 86400), _c("sources/gtrends.py:COOKIE_TTL", 3600.0, "ttl (memory)")],
        rate=_r("undocumented (unofficial endpoint): one request sequence at a time, >= 8 s apart, at most 30 calls a UTC day",
                min_interval={"Google Trends": 8.0},
                code=[_c("sources/gtrends.py:BACKOFF", 60.0, "back-off after HTTP 429"),
                      _c("sources/gtrends.py:MAX_CALLS_DAY", 30, "calls per UTC day")]),
        policy=_p("sqlite_cache", "personal_use", PUBLIC, [ALTD_TREND],
                  "unofficial Google endpoint (grey-zone terms): personal use, tiny volume, never redistributed"),
        existing_tests=["test_altd_sources.py"],
        fixtures_gap="explore / multiline parsers, cookie flow and 429 back-off covered offline in test_altd_sources.py",
        canary_gap="none: Google marks scripted sessions as automated (USER_TYPE_SCRAPER on every try from the dev PC on "
                   "2026-12-03), so a daily check would only repeat that; the official Google Trends API (alpha, by "
                   "application) would replace this module behind the same interest() shape",
        unverified=[]),

    "appstores": dict(
        name="App stores (iTunes RSS charts, iTunes lookup, Google Play page)", kind="alt", registered=False,
        modules=["sources/appstores.py", "altd_capture.py"],
        endpoints=["https://itunes.apple.com/{cc}/rss/topfreeapplications/limit=100/json",
                   "https://itunes.apple.com/lookup", "https://play.google.com/store/apps/details"],
        auth="none", auth_note="keyless public endpoints; nothing personal is sent",
        coverage="iOS top free / top grossing charts (100 apps, overall and per genre) per storefront; iOS rating count, average rating and version per app and storefront (lookup, up to 200 ids a call); Google Play installs counter (global), ratings, score and reviews of an app page. Rating counts are not downloads; no Google Play chart ranks",
        delay=_d("delayed", "as the stores serve them at capture time; the iTunes lookup sits behind a 24 h CDN cache that its d=<date> parameter defeats", "code"),
        revision="none: counters only grow (a reset is flagged by altd_capture.counter_flows); each daily capture is a new dated row",
        fallback=[], fallback_note="stale cache on failure, never stored as a new capture; a failed app is retried at the next pass",
        cache=[_c("sources/appstores.py:CHART_TTL", 21600), _c("sources/appstores.py:LOOKUP_TTL", 21600),
               _c("sources/appstores.py:PLAY_TTL", 21600)],
        rate=_r("Apple documents about 20 lookup calls a minute; RSS and Play undocumented (1 s / 2 s in code)",
                min_interval={"Apple App Store RSS": 1.0, "Apple iTunes Lookup": 4.0, "Google Play": 2.0}),
        policy=_p("sqlite_cache", "personal_use", PUBLIC, [ALTD_TREND],
                  "unofficial Apple / Google endpoints: personal use, low volume; the capture tables are PERSONAL (user-added tickers)"),
        existing_tests=["test_altd_sources.py", "test_altd_capture.py"],
        fixtures_gap="RSS / lookup / Play parsers covered offline in test_altd_sources.py", canary="itunes_rss",
        unverified=[]),

    "alltheplaces": dict(
        name="All the Places (store-locator listings)", kind="alt", registered=False,
        modules=["sources/alltheplaces.py", "altd_capture.py"],
        endpoints=["https://data.alltheplaces.xyz/runs/latest.json", "https://data.alltheplaces.xyz/runs/history.json",
                   "https://alltheplaces-data.openaddresses.io/runs/{run_id}/stats/_results.json",
                   "https://alltheplaces-data.openaddresses.io/runs/{run_id}/stats/{spider}.json"],
        auth="none", auth_note="open files (S3 / CDN), no key",
        coverage="Weekly runs of thousands of store-locator spiders: listing count per spider since the 2021-11-13 run (_results.json); per-country counts, errors, finish reason and finish time from the 2025-03-22 run (per-spider stats). Store counts (listings), never visits; spiders break and get renamed",
        delay=_d("scheduled", "a run starts every Saturday; each spider finishes 0-8 days later and its finish_time is the as-of date", "code"),
        revision="a finished run never changes; altd_capture keeps one row per run, spider and country (altd_store_count)",
        fallback=[], fallback_note="stale cache on failure; an invalid run (no features, too many errors, not finished) carries the spider's last valid count, flagged",
        cache=[_c("sources/alltheplaces.py:LATEST_TTL", 21600), _c("sources/alltheplaces.py:HISTORY_TTL", 86400)],
        cache_note="run results are not cached: altd_capture stores the mapped spiders' rows once per run (altd_store_count, altd_atp_run)",
        rate=_r("undocumented; paced 1 s in code (the one-off history backfill reads the ~175 runs before 2025-03-22 once for the whole capture universe (_results.json), then the ~90 later runs per spider set (per-spider stats))",
                min_interval={"All the Places": 1.0}),
        policy=_p("sqlite_cache", "personal_use", PUBLIC, [ALTD_TREND],
                  "scraped store-locator data: personal use, never redistributed (docs/altd-plan.md section 6); the capture tables are PERSONAL"),
        existing_tests=["test_altd_sources.py", "test_altd_capture.py"],
        fixtures_gap="run / results / stats parsers and the backfill covered offline in test_altd_sources.py / test_altd_capture.py", canary="atp_latest",
        unverified=[]),
}

# Hosts the worker talks to that are not data sources and so have no entry: the account backend (license.py,
# settingsync.py), listed so a reader does not look for them here.
NOT_DATA_SOURCES = ["license.py: Supabase project of the account backend (auth, licence, vault sync) — see docs/auth-v2.md",
                    "tsmirror.py: the same project's Storage bucket and Edge Function pbb-tsstore (remote copy of the time-series store) — see docs/tsstore-mirror.md"]

# Sources the canary reaches, mapped to the inventory entry that explains a failure (canary check id -> entry id).
CANARY_TO_ENTRY = {
    "cvm_cad": "cvm", "cvm_ipe": "cvm", "bcb_sgs": "bcb", "bcb_ptax": "bcb_olinda", "bcb_focus": "bcb_olinda",
    "ibge": "ibge", "b3_bdi": "b3bdi", "ust": "ust", "ecb": "ecb", "brapi": "brapi", "fred": "fred", "sec": "edgar",
    "coinbase": "coinbase", "kraken": "kraken", "defillama": "defillama", "altme": "altme", "worldbank": "worldbank",
    "fiscaldata": "fiscaldata",
    # Fragile / unofficial / scraped and keyless canaries (DG-5)
    "yahoo_qs": "yahoo", "yahoo_chart": "yahoo", "forexfactory": "forexfactory",
    "tradingview_cal": "tradingview", "tradingview_scan": "tradingview",
    "ice_futures": "ice_futures", "sovereign_ratings": "sovereign_ratings", "etf_options": "etf_options",
    "fxfeeds": "fxfeeds", "news_rss": "news", "world_news": "world_news", "cboe": "cboe", "finra": "finra",
    "anbima": "anbima", "snd": "snd", "cftc": "cftc", "dbnomics": "dbnomics", "eurostat": "eurostat",
    "oecd": "oecd", "bis": "bis", "kalshi": "kalshi", "polymarket": "polymarket", "pmperps": "pmperps",
    "hyperliquid": "hyperliquid", "adsblol": "adsblol", "wikipedia_gics": "wikipedia_gics",
    "bcb_site": "bcb_site", "nyfed": "nyfed", "nefin": "nefin", "jgb_boe": "jgb_boe",
    "tesouro_transparente": "tesouro_transparente", "ibge_sidra": "ibge_sidra", "owid": "owid",
    "entsog": "entsog", "comtrade": "comtrade", "energycharts": "energycharts", "estatgas": "estatgas",
    "imfweo": "imfweo", "damodaran": "damodaran", "gscpi": "gscpi", "ofac": "ofac",
    "ishares_ca": "ishares_ca", "bidask": "bidask",
    "gdelt": "gdelt", "deribit": "deribit", "wikimedia": "wikimedia", "stocktwits": "stocktwits", "apewisdom": "apewisdom",
    # ALTD / SMF (docs/altd.md): undocumented static files and unofficial endpoints
    "carts": "carts", "stone_ivs": "stone_ivs",
    "itunes_rss": "appstores", "play_details": "appstores", "tranco": "tranco", "atp_latest": "alltheplaces",
}


# ------------------------------------------------------------------ static facts (used by the tests, the doc generator
# and the canary's alert text; stdlib only, nothing is imported from the worker)

def _file(rel: str) -> Path:
    return HERE / rel


def _eval(node, env: dict):
    """Evaluate the small constant expressions the TTL constants use: numbers, strings, + - * / //, tuples, dicts,
    sets, frozenset(...), int(...), and names bound earlier in the same file."""
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        return env[node.id]
    if isinstance(node, ast.BinOp):
        a, b = _eval(node.left, env), _eval(node.right, env)
        ops = {ast.Add: lambda: a + b, ast.Sub: lambda: a - b, ast.Mult: lambda: a * b, ast.Div: lambda: a / b,
               ast.FloorDiv: lambda: a // b}
        return ops[type(node.op)]()
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_eval(node.operand, env)
    if isinstance(node, (ast.Tuple, ast.List)):
        return tuple(_eval(e, env) for e in node.elts)
    if isinstance(node, ast.Set):
        return {_eval(e, env) for e in node.elts}
    if isinstance(node, ast.Dict):
        return {_eval(k, env): _eval(v, env) for k, v in zip(node.keys, node.values)}
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("frozenset", "int", "float") and len(node.args) == 1:
        arg = _eval(node.args[0], env)
        return {"frozenset": frozenset, "int": int, "float": float}[node.func.id](arg)
    raise ValueError(f"not a constant expression: {ast.dump(node)[:80]}")


_CONST_CACHE: dict[str, dict] = {}


def module_constants(rel: str) -> dict:
    """Module-level NAME = <constant expression> assignments of a source file, evaluated without importing it."""
    if rel in _CONST_CACHE:
        return _CONST_CACHE[rel]
    tree = ast.parse(_file(rel).read_text("utf-8"))
    env: dict = {}
    for node in tree.body:
        targets = []
        if isinstance(node, ast.Assign):
            targets, value = [t for t in node.targets if isinstance(t, ast.Name)], node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            targets, value = [node.target], node.value
        else:
            continue
        try:
            v = _eval(value, env)
        except (ValueError, KeyError, TypeError, ZeroDivisionError):
            continue
        for t in targets:
            env[t.id] = v
    _CONST_CACHE[rel] = env
    return env


def const_value(where: str, key=None):
    """`file.py:NAME` (optionally [key]) -> the constant's value, or raises KeyError."""
    rel, _, name = where.partition(":")
    v = module_constants(rel)[name]
    return v[key] if key is not None else v


def min_interval_registrations() -> dict[str, float]:
    """Every pacing gap the worker registers in net.MIN_INTERVAL: net.py's own table plus the `MIN_INTERVAL.setdefault`
    calls of the source modules, keyed by the net source name."""
    out = dict(module_constants("net.py").get("MIN_INTERVAL", {}))
    for path in sorted(HERE.rglob("*.py")):
        rel = path.relative_to(HERE).as_posix()
        if rel.startswith(("contracts/", "lean/")) or "__pycache__" in rel:
            continue
        text = path.read_text("utf-8")
        if "MIN_INTERVAL.setdefault" not in text:
            continue
        env = module_constants(rel)
        for node in ast.walk(ast.parse(text)):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "setdefault"
                    and (getattr(node.func.value, "attr", None) == "MIN_INTERVAL" or getattr(node.func.value, "id", None) == "MIN_INTERVAL")
                    and len(node.args) == 2):
                try:
                    out[_eval(node.args[0], env)] = _eval(node.args[1], env)
                except (ValueError, KeyError):
                    pass
    return out


def declared_min_intervals() -> dict[str, float]:
    out: dict[str, float] = {}
    for e in INVENTORY.values():
        out.update(e["rate"]["min_interval"])
    return out


def automatic_fallbacks(entry_id: str) -> list[dict]:
    """What the app itself tries after this source fails: the entry's own `fallback` edges, never followed further."""
    return list(INVENTORY.get(entry_id, {}).get("fallback", []))


def alternatives(entry_id: str) -> list[str]:
    """Other sources a user could pick by hand; never presented as a fallback."""
    return list(INVENTORY.get(entry_id, {}).get("alternatives", []))


# ------------------------------------------------------------------ doc generation

def _ttl(seconds) -> str:
    if not isinstance(seconds, (int, float)):
        return str(seconds)
    s = int(seconds)
    for unit, n in (("d", 86400), ("h", 3600), ("min", 60)):
        if s >= n and s % n == 0:
            return f"{s // n}{unit}"
    return f"{s}s"


def render_markdown() -> str:
    """docs/sources.md: generated, never edited by hand (a test compares it with this output)."""
    L = ["# Data sources (inventory)", "",
         f"Generated from `sidecar/src/personalbb_worker/sources_inventory.py` (task C09, checked {CHECKED_ON}); do not edit by hand:",
         "`python sidecar/src/personalbb_worker/sources_inventory.py --markdown > docs/sources.md`. `test_sources_inventory*.py` fails when a connector",
         "has no entry, when an entry contradicts a constant in the code, when a route's ASK class differs from the entry,",
         "when the FactSet display-only rule is broken in any channel, or when this file is out of date.", "",
         "Fields marked *unverified* were written from provider documentation or memory, not from the code or a live call.",
         "`basis` of a delay: code = stated in the module, docs = provider documentation not re-checked, unverified = not known.", "",
         "## Common behaviour (net.py)", "",
         f"- Retry: {COMMON['retry']}.", f"- Breaker: {COMMON['breaker']}.", f"- Stats: {COMMON['stats']}.", "",
         "## Summary", "",
         "| id | source | auth | export | ASK | storage | fixtures | canary |", "|---|---|---|---|---|---|---|---|"]
    for sid, e in INVENTORY.items():
        p = e["policy"]
        fx = e.get("fixtures") or ("tests: " + ", ".join(e["existing_tests"]) if e.get("existing_tests") else "gap")
        cn = e.get("canary") or "gap"
        L.append(f"| `{sid}` | {e['name']}{'' if e['registered'] else ' *(no panel row)*'} | {e['auth']} | {p['export']} | {p['ai']} | {p['storage']} | {fx} | {cn} |")
    L.append("")
    for sid, e in INVENTORY.items():
        p, r = e["policy"], e["rate"]
        L += [f"## {e['name']} (`{sid}`)", "",
              f"- **Kind**: {e['kind']}; {'SOURCES panel connector' if e['registered'] else 'read by the worker, no SOURCES panel row'}",
              f"- **Endpoints**: " + (", ".join(f"`{u}`" for u in e["endpoints"]) or "none (local)"),
              f"- **Auth**: {e['auth']} — {e['auth_note']}",
              f"- **Coverage**: {e['coverage']}",
              f"- **Delay**: {e['delay']['kind']} — {e['delay']['note']} (basis: {e['delay']['basis']})",
              f"- **Revisions**: {e['revision']}",
              "- **Automatic fallback**: " + ("; ".join(f"`{f['to']}` ({f['route']})" for f in e["fallback"]) if e["fallback"] else "none")
              + f" — {e['fallback_note']}",
              "- **Manual alternatives**: " + (", ".join(f"`{a}`" for a in e.get("alternatives", [])) or "none"),
              "- **Cache**: " + ("; ".join(f"{_ttl(c['value'])} `{c['where']}`" + (f"[{c['key']}]" if "key" in c else "") + f" ({c['what']})" for c in e["cache"]) or "none declared")
              + (f"; {e['cache_note']}" if e.get("cache_note") else ""),
              f"- **Rate limits**: {r['documented'] or 'none documented'}"
              + ("; code gaps " + ", ".join(f"`{k}` {v}s" for k, v in r["min_interval"].items()) if r["min_interval"] else ""),
              f"- **Storage / export / ASK**: {p['storage']} / {p['export']} / {p['ai']}" + (f" — {p['note']}" if p.get("note") else ""),
              "- **Declared exceptions**: " + ("; ".join(f"`{x['id']}`: {x['what']} — {x['rationale']}" for x in p.get("exceptions", [])) or "none"),
              "- **Declared gaps**: " + ("; ".join(f"`{x['id']}`: {x['what']} — {x['rationale']}" for x in p.get("gaps", [])) or "none"),
              "- **Routes checked against ai_exposure**: " + (", ".join(f"`{x}`" for x in p["ai_routes"]) or "none"),
              "- **Fixtures**: " + (f"`{e['fixtures']}` (success, empty, revision, error)" if e.get("fixtures") else "none")
              + (f"; older tests: {', '.join(e['existing_tests'])}" if e.get("existing_tests") else "")
              + (f"; gap: {e['fixtures_gap']}" if e.get("fixtures_gap") else ""),
              "- **Canary**: " + (f"`{e['canary']}`" if e.get("canary") else f"none — {e.get('canary_gap', '')}"),
              "- **Unverified**: " + (", ".join(e["unverified"]) or "nothing flagged"), ""]
    L += ["## Not data sources", ""] + [f"- {x}" for x in NOT_DATA_SOURCES] + [""]
    return "\n".join(L)


if __name__ == "__main__":
    import sys
    if "--markdown" in sys.argv:
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
        sys.stdout.write(render_markdown())
    else:
        print(f"{len(INVENTORY)} sources inventoried; use --markdown to render docs/sources.md")
