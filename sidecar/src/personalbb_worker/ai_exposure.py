"""What the ASK assistant may read: every GET route and every sqlite table of the worker, classified.

Classes:
  public   — market and other public data (quotes, filings, macro series, caches of them): always available;
  personal — data the user created or that is derived from it (ledger, portfolio analytics, theses, decisions,
             drawings, alerts and watch lists, snapshots, saved DCF / PLAN / CIX cases, paper orders, ALGO strategies
             and jobs…): available only when the user turned on "allow_portfolio" in ASK → Ajustes;
  never    — secrets, account and licence data, settings, diagnostics, backups, cache maintenance, side-effect jobs,
             licensed data and the assistant's own logs: never, whatever the setting.

The policy is an allow-list, so it fails closed: a route or table missing from ROUTES / TABLES (and a kv key outside
KV) is refused with a reason, and test_ai_exposure fails until it is classified. When you add a GET route or a
CREATE TABLE, add it here.

Routes are classified by the pattern of the handler that would run: api_get normalises the path once (percent-
decoding, '//' and trailing '/' collapsed, '.' / '..' segments and leftover escapes refused), finds the handler with
the same first-match rule as the HTTP dispatcher, and checks that handler's class (PUBLIC_WHEN narrows a personal
route by its query, SIDE_EFFECT_WHEN refuses queries that start paid or writing jobs). Without the user's permission
a request naming a CIX custom index (NAME.CIX, CIX:NAME) is refused on any route, and redact() drops the personal
marks a public result may carry (REDACT: watch-list flags, IV read from HIVG's B3 snapshots) and rows naming a
custom index.

Tables are checked by SQLite's authorizer on every table the statement reads (subqueries, CTEs, views, FTS shadow
tables included), so no SQL spelling can reach a table without its class being checked; kv_public also drops rows
whose key or value names a custom index.
"""

import contextlib
import contextvars
import re
import urllib.parse

PUBLIC, PERSONAL, NEVER = "public", "personal", "never"
CLASSES = (PUBLIC, PERSONAL, NEVER)

# ------------------------------------------------------------------ routes

# Every registered GET route, by the app.ROUTE_MODULES entry that registers it, keyed by its exact pattern.
ROUTES: dict[str, dict[str, str]] = {
    "brapi_mfx_routes": {
        r"^/api/brapi/macro$": PUBLIC,
        r"^/api/brapi/macro/latest$": PUBLIC,
        r"^/api/brapi/macro/available$": PUBLIC,
        r"^/api/brapi/currency$": PERSONAL,
        r"^/api/brapi/currency/historical$": PUBLIC,
        r"^/api/brapi/currency/available$": PUBLIC,
        r"^/api/brapi/crypto$": PERSONAL,
        r"^/api/brapi/crypto/available$": PUBLIC,
    },
    "ratescredit": {
        r"^/api/banks$": PUBLIC,
        r"^/api/fedm$": PUBLIC,
        r"^/api/trace$": NEVER,  # licensed data and credential availability
    },
    "app:GET": {
        r"^/api/health$": NEVER,
        r"^/api/status$": NEVER,
        r"^/api/search$": PUBLIC,
        r"^/api/security/([A-Za-z0-9._^=\-]+)$": PUBLIC,
        r"^/api/fin/([A-Za-z0-9._^=\-]+)$": PUBLIC,
        r"^/api/prices/([A-Za-z0-9._^=\-]+)$": PUBLIC,
        r"^/api/div/([A-Za-z0-9._^=\-]+)$": PUBLIC,
        r"^/api/docs/([A-Za-z0-9._^=\-]+)$": PUBLIC,
        r"^/api/series/([A-Za-z0-9:%_.\-]+)$": PUBLIC,
        r"^/api/macro/([A-Za-z]+)$": PUBLIC,
        r"^/api/bond$": PUBLIC,
        r"^/api/screen$": PUBLIC,
        r"^/api/ledger$": PERSONAL,
        # W rows are public; formulas=<id>,… adds the user's saved formula columns (AF-5.3): personal, PUBLIC_WHEN
        r"^/api/monitor$": PERSONAL,
        r"^/api/news$": PERSONAL,
        r"^/api/news/market$": PUBLIC,
        r"^/api/news/([A-Za-z0-9_-]+)$": PUBLIC,
        r"^/api/stocks/screener$": PERSONAL,
        r"^/api/connectors$": NEVER,
        r"^/api/crypto/markets$": PUBLIC,
        r"^/api/bars/([A-Za-z0-9._^=\-]+)$": PUBLIC,
    },
    "comps": {
        r"^/api/comps/([A-Za-z0-9.]+)$": PUBLIC,
        r"^/api/pro/([A-Za-z0-9.]+)$": PUBLIC,
        r"^/api/pro-list$": PUBLIC,
    },
    "estimates": {
        r"^/api/estimates/([A-Za-z0-9.]+)$": PUBLIC,
        r"^/api/estimates/([A-Za-z0-9.]+)/history$": PUBLIC,
    },
    "notebook": {
        r"^/api/nb$": NEVER,
    },
    "options": {
        r"^/api/opt/([A-Za-z0-9.]+)$": PUBLIC,
        r"^/api/opt/([A-Za-z0-9.]+)/history$": PUBLIC,
        r"^/api/opt-data/expirations$": PUBLIC,
        r"^/api/opt-data/strikes$": PUBLIC,
        r"^/api/opt-data/chain$": PUBLIC,
        r"^/api/opt-data/historical$": PUBLIC,
        r"^/api/opt-data/analytics$": PUBLIC,
        r"^/api/opt-data/analytics/history$": PUBLIC,
        r"^/api/opt-data/positions$": PUBLIC,
        r"^/api/opt-data/positions/history$": PUBLIC,
        r"^/api/opt-strategy$": PUBLIC,
    },
    "futures": {
        r"^/api/fut-options/expirations$": PUBLIC,
        r"^/api/fut-options/strikes$": PUBLIC,
        r"^/api/fut-options/chain$": PUBLIC,
        r"^/api/fut-options/historical$": PUBLIC,
        r"^/api/fut-options/analytics$": PUBLIC,
        r"^/api/fut-options/analytics/history$": PUBLIC,
        r"^/api/fut-options/positions$": PUBLIC,
        r"^/api/fut-options/positions/history$": PUBLIC,
        r"^/api/derivatives/portfolio$": PERSONAL,
        r"^/api/fut-quotes$": PUBLIC,
        r"^/api/fut-contract-specs$": PUBLIC,
        r"^/api/fut/([A-Za-z0-9]+)$": PUBLIC,
        r"^/api/fut/([A-Za-z0-9]+)/history$": PUBLIC,
        r"^/api/fut/([A-Za-z0-9]+)/specs$": PUBLIC,
    },
    "fii": {
        r"^/api/fii/([A-Za-z0-9]+)$": PUBLIC,
        r"^/api/fii/([A-Za-z0-9]+)/history$": PUBLIC,
        r"^/api/fii/([A-Za-z0-9]+)/portfolio$": PUBLIC,
        r"^/api/fii/([A-Za-z0-9]+)/reports$": PUBLIC,
        r"^/api/fii-list$": PUBLIC,
        **{rf"^/api/v2/fii/{endpoint}$": PERSONAL for endpoint in (
            "list", "indicators", "indicators/history", "historical", "portfolio", "properties",
            "properties/history", "portfolio/history", "reports", "dividends", "financials", "annual-reports",
        )},
    },
    "funds": {
        r"^/api/fund/([A-Za-z0-9]+)$": PUBLIC,
        r"^/api/funds-list$": PUBLIC,
    },
    "insiders": {
        r"^/api/insiders/([A-Za-z0-9.\-]+)$": PERSONAL,  # B3 (CVM via brapi) and .US (SEC Form 4)
    },
    "tesouro": {
        r"^/api/tesouro/indicators$": PERSONAL,
        r"^/api/tesouro/list$": PUBLIC,
        r"^/api/tesouro$": PUBLIC,
        r"^/api/tesouro/history$": PERSONAL,
        r"^/api/vna$": PUBLIC,
    },
    "stats_api": {
        r"^/api/beta/([A-Za-z0-9.\-^]+)$": PUBLIC,
        r"^/api/corr$": PUBLIC,
        r"^/api/corr/pair$": PUBLIC,
        r"^/api/events/([A-Za-z0-9.\-]+)$": PUBLIC,
    },
    "drawings": {
        r"^/api/drawings/([A-Za-z0-9._^=:%\-]+)$": PERSONAL,
    },
    "performance": {
        r"^/api/perf$": PERSONAL,
        r"^/api/perf/stats$": PERSONAL,
    },
    "fx": {
        r"^/api/fx/cross$": PUBLIC,
    },
    "focus": {
        r"^/api/focus/summary$": PUBLIC,
        r"^/api/focus/copom$": PUBLIC,
        r"^/api/focus/monthly$": PUBLIC,
        r"^/api/focus/history/([A-Za-z]+)$": PUBLIC,
        r"^/api/focus/indicators$": PUBLIC,
    },
    "ecst": {
        r"^/api/econ$": PUBLIC,
        r"^/api/econ/weo/([A-Za-z0-9]{2,10})$": PUBLIC,
    },
    "econcal": {
        r"^/api/calendar$": PUBLIC,
    },
    "curves": {
        r"^/api/curve/([A-Za-z]{2})$": PUBLIC,
        r"^/api/yields$": PUBLIC,
        r"^/api/yields/spreads$": PUBLIC,
    },
    "calc": {
        r"^/api/calc$": PUBLIC,
    },
    "curveanalytics": {
        r"^/api/curve/br/analytics$": PUBLIC,
    },
    "totalreturn": {
        r"^/api/tr/([A-Za-z0-9.\-^]+)$": PUBLIC,
        r"^/api/tra$": PUBLIC,
    },
    "fields": {
        r"^/api/fields$": PUBLIC,
    },
    "docviewer": {
        # a document by the URL the caller gives. Without the user's permission the call is history-free (downloaded
        # now, nothing read from or written to the viewer cache: docviewer.fetch_transient) and REDACT drops the
        # stamp's history fields (fetched_at, checked_at, first_sha256, changed) as a second layer
        r"^/api/doc$": PUBLIC,
        r"^/api/doc/text$": PUBLIC,  # text of a document by URL; history-free without permission; report:<id> refused (SIDE_EFFECT_WHEN)
        r"^/api/doc/raw/([0-9a-f]{64})\.([a-z]+)$": NEVER,
    },
    "movers": {
        r"^/api/movers$": PUBLIC,
        r"^/api/movers/markets$": PUBLIC,
    },
    "worldmarkets": {
        r"^/api/wei$": PUBLIC,
    },
    "monitorfields": {
        r"^/api/monitor/fields$": PUBLIC,
    },
    "risk": {
        r"^/api/risk$": PERSONAL,
    },
    "attribution": {
        r"^/api/attr$": PERSONAL,
    },
    "alerts": {
        r"^/api/alerts$": PERSONAL,
    },
    "holders": {
        r"^/api/holders/([A-Za-z0-9.\-]+)$": PUBLIC,
    },
    "members": {
        r"^/api/members$": PUBLIC,
        r"^/api/members/([A-Za-z0-9^\-]+)$": PUBLIC,
    },
    "wacc": {
        r"^/api/wacc/([A-Za-z0-9.\-]+)$": PUBLIC,
    },
    "gmm": {
        r"^/api/gmm$": PUBLIC,
    },
    "marketmap": {
        r"^/api/mmap$": PUBLIC,
    },
    "weather": {
        r"^/api/weather/cities$": PUBLIC,
        r"^/api/weather$": PUBLIC,
    },
    "markethours": {
        r"^/api/markets/hours$": PUBLIC,
    },
    "salt": {
        r"^/api/salt$": PERSONAL,
    },
    "ql": {
        r"^/api/ql$": NEVER,
        r"^/api/ql/schema$": NEVER,
    },
    "nse": {
        # personal=1 adds the personal partition (ALRT log, fetched documents) under "personal": the parameter is
        # stripped (STRIP_UNLESS_PERSONAL) and the key dropped (REDACT) without the user's permission
        r"^/api/nse$": PUBLIC,
        r"^/api/nse/stats$": PUBLIC,  # same personal=1; refresh=1 (a forced reindex, writes) is in SIDE_EFFECT_WHEN
    },
    "snapshots": {
        r"^/api/snapshots$": PERSONAL,
        r"^/api/snapshots/(\d+)$": PERSONAL,
        r"^/api/snapshots/(\d+)/verify$": PERSONAL,
        r"^/api/snapshots/(\d+)\.(json|csv)$": PERSONAL,
    },
    "apidoc": {
        r"^/api/_routes$": NEVER,
    },
    "commodities": {
        r"^/api/glco$": PUBLIC,
    },
    "ratepath": {
        r"^/api/wirp/([A-Za-z]{2})$": PUBLIC,
    },
    "swaps": {
        r"^/api/swap$": PUBLIC,
    },
    "cbank": {
        r"^/api/cenb$": PUBLIC,
        r"^/api/cenb/copom/(comunicado|ata)/(\d{1,4})$": PUBLIC,
    },
    "aircraft": {
        r"^/api/air/aircraft$": PUBLIC,  # each aircraft's "watched" flag (air_watch) is dropped by REDACT
        r"^/api/air/watch$": PERSONAL,
        r"^/api/air/trail/([0-9A-Fa-f]{6})$": PERSONAL,
        r"^/api/air/status$": NEVER,
    },
    "vessels": {
        r"^/api/ship/vessels$": PUBLIC,
        r"^/api/ship/vessel/(\d{9})$": PUBLIC,
        r"^/api/ship/status$": NEVER,
    },
    "optimiser": {
        r"^/api/portopt$": PERSONAL,
        r"^/api/portopt/constrained$": PERSONAL,
    },
    "backtest": {
        r"^/api/btst$": PERSONAL,
    },
    "factors": {
        r"^/api/fact$": PERSONAL,
    },
    "optbacktest": {
        # vol=iv on a B3 name reads HIVG's local snapshots (ivhist.b3_points: only watched underlyings have them),
        # so it is personal; PUBLIC_WHEN lets vol=hv and the Cboe path (TICKER.US) through
        r"^/api/obt/([A-Za-z0-9.\-]+)$": PERSONAL,
    },
    "ivhist": {
        r"^/api/hivg$": PUBLIC,
        # B3 names add the ticker to the watch list (ivhist_watch) and return it: personal; PUBLIC_WHEN lets the
        # other markets (Cboe-index path, no watch list) through; snapshot=1 (a paid brapi call) is in SIDE_EFFECT_WHEN
        r"^/api/hivg/([A-Za-z0-9._^=\-]+)$": PERSONAL,
        r"^/api/hivg/([A-Za-z0-9._^=\-]+)/backfill$": NEVER,
    },
    "ats": {
        r"^/api/ats/([A-Za-z0-9.\-]+)$": PUBLIC,
    },
    "lending": {
        r"^/api/si$": PUBLIC,
        r"^/api/si/([A-Za-z0-9.\-]+)$": PUBLIC,
        r"^/api/si/([A-Za-z0-9.\-]+)/volume$": PUBLIC,
    },
    "relsec": {
        r"^/api/rels/([A-Za-z0-9.\-]+)$": PUBLIC,
    },
    "debentures": {
        r"^/api/debentures/profile$": PERSONAL,
        r"^/api/debentures/list$": PUBLIC,
        r"^/api/income-portfolio$": PERSONAL,
        r"^/api/deb$": PUBLIC,
        r"^/api/deb/([A-Za-z0-9]+)$": PUBLIC,
    },
    "fisearch": {
        r"^/api/srch$": PUBLIC,
        r"^/api/srch/suggest$": PUBLIC,
        r"^/api/comb/([A-Za-z0-9]+)$": PUBLIC,
    },
    "vintages": {
        r"^/api/vint$": PUBLIC,
        r"^/api/vint/([A-Za-z0-9:%_.\-]+)/asof$": PUBLIC,
        r"^/api/vint/([A-Za-z0-9:%_.\-]+)/compare$": PUBLIC,
        r"^/api/vint/([A-Za-z0-9:%_.\-]+)$": PUBLIC,
    },
    "xl": {
        r"^/api/xl/bdp$": PUBLIC,
        r"^/api/xl/bdh$": PUBLIC,
        r"^/api/xl/bds$": PERSONAL,  # ECO_WMA shares WMA's US.SPEND restriction (PUBLIC_WHEN)
        r"^/api/xl/flds$": PUBLIC,
        r"^/api/xl/addin\.bas$": NEVER,
    },
    "events": {
        r"^/api/ern$": PERSONAL,
        r"^/api/ern/([A-Za-z0-9.\-]+)$": PUBLIC,
        r"^/api/evts$": PUBLIC,
    },
    "dcf": {
        r"^/api/dcf/([A-Za-z0-9.\-]+)/calc$": PUBLIC,
        r"^/api/dcf/([A-Za-z0-9.\-]+)/cases$": PERSONAL,
        r"^/api/dcf/([A-Za-z0-9.\-]+)$": PUBLIC,
    },
    "pitshares": {
        r"^/api/pitshares/([A-Za-z0-9]+)$": PUBLIC,
        r"^/api/pitu$": PUBLIC,
    },
    "license": {
        r"^/api/license/status$": NEVER,
        r"^/api/license/users$": NEVER,
        r"^/api/license/keys$": NEVER,
        r"^/api/license/events$": NEVER,
        r"^/api/app/info$": NEVER,
    },
    "vault": {
        r"^/api/vault/status$": NEVER,
    },
    "ai": {
        r"^/api/ai/status$": NEVER,
        r"^/api/ai/conv$": NEVER,
        r"^/api/ai/conv/([0-9a-f]{16})$": NEVER,
        r"^/api/ai/doc/estimate$": NEVER,
        r"^/api/ai/workflows$": NEVER,  # the user's saved ASK workflows (aiworkflows.py, served through ai.ROUTES_GET)
    },
    "paper": {
        r"^/api/paper$": PERSONAL,
    },
    "garch": {
        r"^/api/garch/([A-Za-z0-9._^=\-]+)$": PUBLIC,
        r"^/api/vols/([A-Za-z0-9.\-^]+)$": PUBLIC,
    },
    "regimes": {
        r"^/api/regm/([A-Za-z0-9.\-^]+)$": PUBLIC,
    },
    "quotes": {
        r"^/api/quotes$": PUBLIC,
    },
    "cycles": {
        r"^/api/cycl$": PUBLIC,
    },
    "inflation": {
        r"^/api/infl$": PUBLIC,
        r"^/api/infl/bei$": PUBLIC,
    },
    "credit": {
        r"^/api/credit$": PUBLIC,
    },
    "usdmon": {
        r"^/api/usdmon$": PUBLIC,
    },
    "liquidity": {
        r"^/api/liq/holdings$": PERSONAL,
        r"^/api/liq/market$": PUBLIC,
        r"^/api/liq/global$": PUBLIC,
        r"^/api/liq/stock/([A-Za-z0-9.\-^]+)$": PUBLIC,
    },
    "flow": {
        r"^/api/flow$": PUBLIC,
    },
    "volcones": {
        r"^/api/vcon/([A-Za-z0-9._^=\-]+)$": PUBLIC,  # B3 IV point from HIVG's local snapshots: dropped by REDACT
    },
    "regimemap": {
        r"^/api/rmap$": PUBLIC,
    },
    "exposure": {
        r"^/api/expo$": PERSONAL,
    },
    "scenarios": {
        r"^/api/scen$": PERSONAL,
    },
    "rrg": {
        r"^/api/rrg$": PUBLIC,
    },
    "corrmap": {
        r"^/api/corm$": PUBLIC,
    },
    "anomalies": {
        r"^/api/anom$": PUBLIC,
    },
    "drawsignal": {
        r"^/api/draw$": PUBLIC,
        r"^/api/draw/([A-Za-z0-9.\-^]+)$": PUBLIC,
    },
    "thesis": {
        r"^/api/tese$": PERSONAL,
        r"^/api/tese/(\d+)$": PERSONAL,
        r"^/api/tese/(\d+)/reviews$": PERSONAL,
    },
    "rms": {  # RMS research store (docs/rms.md): documents, custom data fields UD_*, KPI log, saved searches
        r"^/api/rms/docs$": PERSONAL,
        r"^/api/rms/docs/(\d+)$": PERSONAL,
        r"^/api/rms/docs/(\d+)/versions/(\d+)$": PERSONAL,
        r"^/api/rms/attachments/(\d+)$": NEVER,  # raw bytes of a file the user attached (its text is in the doc)
        r"^/api/rms/attachments/(\d+)/text$": PERSONAL,  # the text extracted from it, paged (what ASK reads)
        r"^/api/rms/templates$": PERSONAL,
        r"^/api/rms/fields/defs$": PERSONAL,
        r"^/api/rms/fields/([A-Za-z0-9.\-^=]+)$": PERSONAL,
        r"^/api/rms/fields/([A-Za-z0-9.\-^=]+)/history$": PERSONAL,
        r"^/api/rms/kpi/([A-Za-z0-9.\-^=]+)$": PERSONAL,
        r"^/api/rms/searches$": PERSONAL,
        r"^/api/rms/alerts$": PERSONAL,
        r"^/api/rms/meta$": PERSONAL,
        r"^/api/rms/snapshot/([A-Za-z0-9.\-^=]+)$": PERSONAL,
    },
    "rmssearch": {
        r"^/api/rms/search$": PERSONAL,
        r"^/api/rms/trends$": PERSONAL,
        r"^/api/rms/synonyms$": PERSONAL,
    },
    "rmsoffice": {
        r"^/api/rms/inbox$": PERSONAL,
        r"^/api/rms/docs/(\d+)/export$": NEVER,  # a .docx/.md/.html file of a note: bytes for a download
        r"^/api/rms/xl$": PERSONAL,
    },
    "rmsviews": {
        r"^/api/rms/pipeline$": PERSONAL,
        r"^/api/rms/tearsheet/([A-Za-z0-9.\-^=]+)$": PERSONAL,
        r"^/api/rms/lifecycle/([A-Za-z0-9.\-^=]+)$": PERSONAL,
        r"^/api/rms/weights/([A-Za-z0-9.\-^=]+)$": PERSONAL,
        r"^/api/rms/missed$": PERSONAL,
    },
    "rmsask": {
        r"^/api/rms/pack/([A-Za-z0-9.\-^=]+)$": PERSONAL,
        r"^/api/rms/ask/prompts$": PERSONAL,
    },
    # ALOC model portfolios (allocation.py): the user's sleeves, targets, drift of their LEDGER and rebalance trades
    "allocation": {
        r"^/api/alloc$": PERSONAL,
        r"^/api/alloc/(\d+)$": PERSONAL,
        r"^/api/alloc/(\d+)/rebalance$": PERSONAL,
    },
    "decisions": {
        r"^/api/deci$": PERSONAL,
        r"^/api/deci/stats$": PERSONAL,
        r"^/api/deci/ledger$": PERSONAL,
        r"^/api/deci/(\d+)$": PERSONAL,
    },
    "hypo": {
        r"^/api/hypo$": PUBLIC,
        r"^/api/hypo/grammar$": PUBLIC,
    },
    "rulebt": {
        r"^/api/rbt/([A-Za-z0-9.\-^]+)$": PUBLIC,
    },
    "vtgt": {
        r"^/api/vtgt$": PERSONAL,
    },
    "pairs": {
        r"^/api/pair$": PUBLIC,
        r"^/api/pair/scan$": PUBLIC,
    },
    "brfactors": {
        r"^/api/fctr$": PUBLIC,
    },
    "seasstats": {
        r"^/api/seas/sig/([A-Za-z0-9._^=\-]+)$": PUBLIC,
    },
    "volsurface": {
        r"^/api/ivs/([A-Za-z0-9.]+)$": PUBLIC,
    },
    "backup": {
        r"^/api/backup$": NEVER,
    },
    "cachegc": {
        r"^/api/cache/gc$": NEVER,
    },
    "diag": {
        r"^/api/diag$": NEVER,
    },
    "settingsync": {
        r"^/api/settings/sync$": NEVER,
    },
    "cloudsync": {
        r"^/api/cloud/status$": NEVER,  # account backup/sync state (versions, conflicts)
    },
    "tsmirror": {
        r"^/api/tsmirror/status$": NEVER,  # PL-2: account, budget and sync state of the store mirror
    },
    "dvdcal": {
        r"^/api/dvdcal$": PERSONAL,
    },
    "sectorpanel": {
        r"^/api/sectorpanel$": PUBLIC,
    },
    "cvmfunds": {
        r"^/api/fhld/([A-Za-z0-9]{4,12})$": PUBLIC,
        r"^/api/fflow$": PUBLIC,
        r"^/api/fflow/fund/(\d{14})$": PUBLIC,
        r"^/api/fiim$": PUBLIC,
        r"^/api/fiim/([A-Za-z0-9]{4,14})$": PUBLIC,
    },
    "iperatings": {
        # each filing's cached AI reading ("ai": the user ran it, and when) is dropped by REDACT
        r"^/api/ratg/([A-Za-z0-9.\-]+)$": PUBLIC,
        r"^/api/trns/([A-Za-z0-9.\-]+)$": PUBLIC,
    },
    "globalfactors": {r"^/api/fama-french$": PUBLIC},
    "nport": {r"^/api/fhldu$": PUBLIC, r"^/api/fhldu/status$": NEVER},
    "factorrisk": {r"^/api/factor-risk$": PERSONAL},
    "nefin": {
        r"^/api/nefin$": PERSONAL,
    },
    "altdata": {
        r"^/api/alt/comex$": PUBLIC,
        r"^/api/alt/ons$": PUBLIC,
        r"^/api/alt/anp$": PUBLIC,
        r"^/api/alt/caged$": PUBLIC,
        r"^/api/td/history$": PUBLIC,
        r"^/api/td/curve$": PUBLIC,
    },
    "nowcast": {
        r"^/api/nowcast$": PUBLIC,
    },
    "termprem": {
        r"^/api/termp$": PUBLIC,
    },
    "krns": {
        r"^/api/krns/logistics$": PUBLIC,
        r"^/api/krns/ports$": PUBLIC,
        r"^/api/krns/routes$": PUBLIC,
        r"^/api/krns/listener$": PUBLIC,
        r"^/api/krns/news$": PUBLIC,
        r"^/api/krns/img$": PUBLIC,
        r"^/api/krns/trends$": PUBLIC,
    },
    # KRNS extensions (KA-1): public central-bank texts, IMF PortWatch, public yields; the brief is model output over
    # those same public figures (GET returns today's stored one and never calls the model)
    "krnsx": {
        r"^/api/krns/tone$": PUBLIC,
        r"^/api/krns/redline$": PUBLIC,
        r"^/api/krns/chokepoints$": PUBLIC,
        r"^/api/krns/signals$": PUBLIC,
        r"^/api/krns/brief$": PUBLIC,
    },
    "era": {
        r"^/api/era$": PUBLIC,
    },
    # KRNS AI family, wave 1 (docs/krns-ai-plan.md). THEMIS reads public filings; PLUTO ranks one of five B3 index
    # presets (never a user list); ATLAS matches /api/era (public market data for an index preset or a ticker list).
    "forensic": {
        r"^/api/forensic/([A-Za-z0-9.\-]+)$": PUBLIC,
    },
    "qrank": {
        r"^/api/qrank$": PUBLIC,
    },
    "atlas": {
        r"^/api/atlas$": PUBLIC,
    },
    # KRNS AI wave 2 (docs/krns-ai-plan.md). CLIO: public filings, prices and consensus; own=1 adds the user's own EST
    # records (personal). PHEME: scores of public headlines for typed public tickers. MNEME: public prices, filings and
    # proceeds. DELPHI: the engines' field catalogue, generated from code. GAIA: public data of an index preset.
    "ernnote": {
        r"^/api/ernnote/([A-Za-z0-9.\-]+)$": PERSONAL,
    },
    "sentiment": {
        r"^/api/sentiment$": PUBLIC,
        r"^/api/sentiment/([A-Za-z0-9.\-^]+)$": PUBLIC,
    },
    "analogues": {
        r"^/api/analogues/([A-Za-z0-9.\-^=_]+)$": PUBLIC,
    },
    "screenparse": {
        r"^/api/screenparse/catalogue$": PUBLIC,
    },
    "primer": {
        r"^/api/primer$": PUBLIC,
        r"^/api/primer/([a-z0-9\-]+)$": PUBLIC,
    },
    # HERMES: delivery settings, job status and inbox ids, like /api/ai/watch*
    "hermes": {
        r"^/api/hermes$": NEVER,
    },
    # BENCH: public prices and CVM filings of a liquid-list or point-in-time universe (no ledger, unlike /api/fact)
    "factorbench": {
        r"^/api/bench$": PUBLIC,
    },
    # ARGOS: the user's theses with their signals, and the stored AI checks of them (personal, like /api/tese)
    "argos": {
        r"^/api/argos$": PERSONAL,
        r"^/api/argos/(\d+)$": PERSONAL,
    },
    # ATHENA: the user's stored debates (model output kept in a library), like the research reports
    "debate": {
        r"^/api/debate$": NEVER,
        r"^/api/debate/run/([0-9a-f]{16})$": NEVER,
        r"^/api/debate/([A-Za-z0-9._^=\-]+)$": NEVER,
    },
    # a workbook download for the user (it carries the assumptions typed on screen, which can come from a saved case)
    "dcfxlsx": {
        r"^/api/dcf/([A-Za-z0-9.\-]+)/xlsx$": NEVER,
    },
    "perps": {
        r"^/api/perps$": PUBLIC,
    },
    "globalseries": {
        r"^/api/series-catalogue$": PUBLIC,
    },
    "breadth": {
        r"^/api/breadth$": PUBLIC,  # refresh=1 (forced upstream requests) is in SIDE_EFFECT_WHEN
    },
    "defi": {
        r"^/api/defi/overview$": PUBLIC,
        r"^/api/defi/tvl$": PUBLIC,
        r"^/api/defi/chains$": PUBLIC,
        r"^/api/defi/chain/([^/]+)$": PUBLIC,
        r"^/api/defi/protocols$": PUBLIC,
        r"^/api/defi/protocol/([A-Za-z0-9._%\-]+)$": PUBLIC,
        r"^/api/defi/stablecoins$": PUBLIC,
        r"^/api/defi/stablecoin/([A-Za-z0-9._%\-]+)$": PUBLIC,
        r"^/api/defi/dexs$": PUBLIC,
        r"^/api/defi/fees$": PUBLIC,
        r"^/api/defi/yields$": PUBLIC,
        r"^/api/defi/fng$": PUBLIC,
        r"^/api/defi/detail/([^/]+)$": PUBLIC,
    },
    "predmkt": {
        r"^/api/pred/markets$": PUBLIC,
        r"^/api/pred/event/(kalshi|polymarket)/([A-Za-z0-9._\-]+)$": PUBLIC,
        r"^/api/pred/history$": PUBLIC,
        r"^/api/pred/book$": PUBLIC,
        r"^/api/pred/fomc$": PUBLIC,
        r"^/api/pred/copom$": PUBLIC,
        r"^/api/pred/cpi$": PUBLIC,
    },
    "geqs": {
        r"^/api/geqs/meta$": PUBLIC,
        r"^/api/geqs/saved$": PERSONAL,
    },
    "plan": {
        r"^/api/plan/saved$": PERSONAL,
    },
    "customindex": {
        r"^/api/cix/saved$": PERSONAL,
        r"^/api/cix/calc/([A-Za-z0-9_\-]+)$": PERSONAL,
        r"^/api/cix/levels/([A-Za-z0-9_\-]+)$": PERSONAL,
    },
    "mna": {
        r"^/api/mna$": PUBLIC,
    },
    "forecast": {
        r"^/api/fcst$": PUBLIC,
    },
    "memorystats": {
        r"^/api/mstats$": PUBLIC,  # SDIAG: statistics of a public security / SERIES id / CALC expression (W2-3)
    },
    "algo": {
        r"^/api/algo/catalogue$": PERSONAL,
        r"^/api/algo/strategy$": PERSONAL,
        r"^/api/algo/job/([a-f0-9]{8,32})$": PERSONAL,
        r"^/api/algo/jobs$": PERSONAL,
    },
    "factset": {
        r"^/api/factset/status$": NEVER,
        r"^/api/factset/fh/([A-Za-z0-9.\-]+)$": NEVER,
        r"^/api/factset/consensus/([A-Za-z0-9.\-]+)$": NEVER,
        r"^/api/factset/forward$": NEVER,
    },
    # HDSI: public SEC 13F data sets (read-only queries; the 100 MB download is POST /api/13f/build, not a GET)
    "thirteenf": {
        r"^/api/13f/status$": PUBLIC,
        r"^/api/13f/holders/([A-Za-z0-9.\- ]{1,16})$": PUBLIC,
        r"^/api/13f/manager/(\d{1,10})$": PUBLIC,
        r"^/api/13f/managers$": PUBLIC,
    },
    # The MCP bridge's own endpoints: they run this policy for an external client; the assistant never calls them
    "mcp": {
        r"^/api/mcp/catalogue$": NEVER,
        r"^/api/mcp/get$": NEVER,
        r"^/api/mcp/log$": NEVER,
    },
    # NSIG: built on the public NEWS feed; the ranking restricted to `tickers` (the UI sends a W list) is personal,
    # the whole-feed ranking and a ticker's detail are public (PUBLIC_WHEN)
    "newssignals": {
        r"^/api/nsig$": PERSONAL,
        r"^/api/nsig/([A-Za-z0-9.\-^]+)$": PUBLIC,
    },
    # SURP: consensus snapshots of public calendars, official actuals and public prices around each release
    "surprise": {
        r"^/api/surprise/overview$": PUBLIC,
        r"^/api/surprise/history$": PUBLIC,
        r"^/api/surprise/reaction$": PUBLIC,
    },
    # AUCT: public auction results (FiscalData, TreasuryDirect, BCB Selic) and the MSPD maturity wall
    "auctions": {
        r"^/api/auct/us$": PUBLIC,
        r"^/api/auct/us/maturities$": PUBLIC,
        r"^/api/auct/br$": PUBLIC,
    },
    # OPTUS / VXC: Cboe public delayed option chains and CFE VX settlements (no watch list, no user data)
    "optionsus": {
        r"^/api/optus/([A-Za-z0-9._^\-]+)$": PUBLIC,
        r"^/api/vxc$": PUBLIC,
    },
    # CFTC (W1-1): public COT reports over a fixed, curated universe (cotscreen.UNIVERSE), or one contract by id/code
    "cotscreen": {
        r"^/api/cftc/screen$": PUBLIC,
        r"^/api/cftc/contract/([A-Za-z0-9]{2,8})$": PUBLIC,
        # COTR: every contract of the latest public legacy report, one contract's 52 weeks
        r"^/api/cftc/cot$": PUBLIC,
        r"^/api/cftc/cot/([A-Za-z0-9_]{3,8})$": PUBLIC,
    },
    # SCORE (W1-2): Piotroski/Altman/Beneish from public CVM/SEC filings (and public closes); refresh=1 and the
    # original Z on a B3 ticker are in SIDE_EFFECT_WHEN
    "fscores": {
        r"^/api/fscore/([A-Za-z0-9.\-]+)/summary$": PUBLIC,
        r"^/api/fscore/([A-Za-z0-9.\-]+)$": PUBLIC,
    },
    # TSCR (W1-3): names come only from the query (typed tickers or a public B3 index portfolio); the UI resolves a W
    # list before calling, the route never reads one; no table or kv written
    "techscreen": {
        r"^/api/tscr$": PUBLIC,
        r"^/api/tscr/conditions$": PUBLIC,
    },
    # OPTA (W1-4): brapi B3 option chains of a typed ticker, like /api/opt (same capture tables); refresh=1 is a
    # forced brapi request (SIDE_EFFECT_WHEN)
    "optagg": {
        r"^/api/opta/([A-Za-z0-9.]+)$": PUBLIC,
    },
    # FFLD (W1-5): cases=1 adds the user's saved DCF cases (dcf_case); PUBLIC_WHEN lets the public-only mode through;
    # refresh=1 (paid brapi Pro calls, DCF/WACC rebuild) is in SIDE_EFFECT_WHEN
    "football": {
        r"^/api/ffld/([A-Za-z0-9.\-]+)$": PERSONAL,
    },
    # RTN (W4-4, OB-4.4): the user's command routines and their run log (scripts, arguments, expanded W lists,
    # exported file names) — user-authored automation like the side-effect jobs: the assistant never reads them
    "routines": {
        r"^/api/rtn$": NEVER,
        r"^/api/rtn/runs$": NEVER,
        r"^/api/rtn/runs/(\d+)$": NEVER,
        r"^/api/rtn/(\d+)$": NEVER,
    },
    # Study registry (W3-1): fixed metadata of the CHART studies; no market data, nothing read or written
    "techind": {
        r"^/api/studies$": PUBLIC,
    },
    # OSTR/ERNM (W3-2): public B3 (brapi) or US (Cboe) chains plus ERN dates and public prices; the legs typed in the
    # query are hypothetical and never stored; refresh=1 is a forced brapi request (SIDE_EFFECT_WHEN)
    "optstrat": {
        r"^/api/ostr/([A-Za-z0-9.\-]+)$": PUBLIC,
    },
    "earnmove": {
        r"^/api/ernm/([A-Za-z0-9.\-]+)$": PUBLIC,
    },
    # EEG (EEG-1): Yahoo's public analyst consensus for one ticker, its daily snapshots and public prices;
    # compare=sector reads public peer lists (brapi asset list / S&P 500 GICS); refresh=1 skips the caches
    "eeg": {
        r"^/api/eeg/([A-Za-z0-9.\-]+)$": PUBLIC,
    },
    # EE (EE-1): Yahoo's public consensus, filed statements (SEC/CVM via EM, without the user's EST records) and
    # public prices; /comps reads public peer lists and their consensus; refresh=1 skips the caches
    "ee": {
        r"^/api/ee/([A-Za-z0-9.\-]+)$": PUBLIC,
        r"^/api/ee/([A-Za-z0-9.\-]+)/comps$": PUBLIC,
    },
    # ANR / DES / W / COMP (EE-2): Yahoo's public analyst consensus (one ticker or a list of tickers); refresh=1 skips
    # the cache (SIDE_EFFECT_WHEN)
    "analyst": {
        r"^/api/analyst/([A-Za-z0-9.\-]+)$": PUBLIC,
        r"^/api/analyst$": PUBLIC,
    },
    # DES: the security's public profile (Yahoo quoteSummary, OpenFIGI)
    "desprofile": {
        r"^/api/des/([A-Za-z0-9.\-]+)$": PUBLIC,
    },
    # DCFMC (W5-1): Monte Carlo over dcf.calc with the query's typed assumptions (never the saved cases); refresh=1
    # forces the DCF/WACC rebuild (SIDE_EFFECT_WHEN)
    "dcfmc": {
        r"^/api/dcfmc/([A-Za-z0-9.\-]+)$": PUBLIC,
    },
    # XSCR (W5-2): public SEC XBRL frames; tickers= restricts the universe to a user's list (personal, PUBLIC_WHEN)
    "xbrlscreen": {
        r"^/api/xscr$": PERSONAL,
        r"^/api/xscr/concepts$": PUBLIC,
    },
    # Packs (OB-0.2, W5-4): install state of the optional libraries on this computer (paths, jobs) — not data
    "packs": {
        r"^/api/packs$": NEVER,
    },
    # PBQuant Desktop: the state of the local Jupyter server (port, pid, folders) — not data
    "pbquant": {
        r"^/api/pbq/status$": NEVER,
    },
    # PBQuant Desktop project store: projects, snapshots and published apps are the user's own work; the examples
    # catalogue is shipped text; the preview is image bytes the model cannot use (same as /api/logo)
    "pbq_projects": {
        r"^/api/pbq/projects$": PERSONAL,
        r"^/api/pbq/projects/snapshots$": PERSONAL,
        r"^/api/pbq/examples$": PUBLIC,
        r"^/api/pbq/examples/preview$": NEVER,
        r"^/api/pbq/apps$": PERSONAL,
    },
    # Shared PBQuant apps: account data (colleagues' usernames, who fetched what), read from the accounts server
    "pbq_share": {
        r"^/api/pbq/shares$": NEVER,
    },
    # Economics analyzers (econ worktree, 2026-12-03): public statistics, forecasts, trade and Fed texts; no parameter
    # reads the ledger, a watch list or a saved definition. WMA: contributions to headline indicators — personal only
    # for ds=US.SPEND once the PersonalBB Second Measure module (the user's imported, licensed panel feeds) is
    # installed (PUBLIC_WHEN); every other dataset and the Census proxy are public
    "wma": {
        r"^/api/econ/wma$": PERSONAL,
        r"^/api/econ/wma/datasets$": PUBLIC,
    },
    # ECFC: consensus of official and survey forecasts by country, recession probability, forecast history
    "ecfc": {
        r"^/api/econ/ecfc$": PUBLIC,
        r"^/api/econ/ecfc/countries$": PUBLIC,
        r"^/api/econ/ecfc/history$": PUBLIC,
    },
    # ECTR: goods trade (OECD IMTS/BIMTS, IMF IMTS, US Census, Comex Stat) and value added in trade (OECD TiVA)
    "ectr": {
        r"^/api/econ/trade/meta$": PUBLIC,
        r"^/api/econ/trade/va$": PUBLIC,
        r"^/api/econ/trade/vasectors$": PUBLIC,
        r"^/api/econ/trade/latest$": PUBLIC,
        r"^/api/econ/trade/history$": PUBLIC,
        r"^/api/econ/trade/concentration$": PUBLIC,
    },
    # CAL (ECO): calendar region tree, built-in calendars and one event's release history (reads the SURP tables)
    "ecocal": {
        r"^/api/calendar/regions$": PUBLIC,
        r"^/api/calendar/presets$": PUBLIC,
        r"^/api/calendar/event$": PUBLIC,
    },
    # ECST (WES): per-country concept trees and tables of public statistics (UMich, FRED, BCB, Ipeadata, OECD, IMF, WB)
    "wes": {
        r"^/api/econ/wes/countries$": PUBLIC,
        r"^/api/econ/wes/tree$": PUBLIC,
        r"^/api/econ/wes/table$": PUBLIC,
        r"^/api/econ/wes/search$": PUBLIC,
        r"^/api/econ/wes/series$": PUBLIC,
    },
    # FEDS (lexicon scores of public federalreserve.gov texts) and BECO (Economics hub: public blocks only - Fed
    # sentiment, IBC-Br nowcast, GDPNow, ECFC recession probability, CAL, SURP); backfill=1 is a job (SIDE_EFFECT_WHEN)
    "fedsent": {
        r"^/api/econ/fedsent$": PUBLIC,
        r"^/api/econ/fedsent/doc$": PUBLIC,
        r"^/api/econ/fedsent/lexicon$": PUBLIC,
        r"^/api/econ/beco$": PUBLIC,
    },
    # REG (OB-3.4, W5-4): y and x go through memorystats.load (public prices, SERIES ids, CALC expressions) — same
    # class as /api/mstats; no ledger or portfolio id is accepted
    "regression": {
        r"^/api/reg$": PUBLIC,
    },
    # C13: queue / lane / download-cap state of this worker (diagnostics) — not data
    "admission": {
        r"^/api/admission$": NEVER,
    },
    # HRH / STAT: return distribution and return / risk statistics of one public security, from its public prices
    # (benchmarks and the CDI are public series too); no ledger or list id is accepted
    "retstats": {
        r"^/api/hrh/([A-Za-z0-9._^=\-]+)$": PUBLIC,
        r"^/api/retstat/([A-Za-z0-9._^=\-]+)$": PUBLIC,
    },
    # DOM / TAS: the public Hyperliquid order book and recent prints of one perp (or the DEMO3 fixture); the tape is
    # held in memory only, nothing the user wrote is read; no query option has a side effect
    "orderbook": {
        r"^/api/dom/([A-Za-z0-9._\-]+)$": PUBLIC,
        r"^/api/tas/([A-Za-z0-9._\-]+)$": PUBLIC,
    },
    # Company logo image for the UI marks: image bytes the model cannot use, and a miss fetches and caches a file
    # (a side effect) — never for the assistant
    "logos": {
        r"^/api/logo/([A-Za-z0-9.\-]+)$": NEVER,
    },
    # TV: the channel handle is the user's own choice and each call fetches YouTube — never for the assistant
    "livetv": {
        r"^/api/tv/resolve$": NEVER,
    },
    # AIP (AF-3): the user's saved AI panels — user-authored definitions; /data re-runs their bindings (never for ASK)
    "aipanels": {
        r"^/api/aipanel$": NEVER,
        r"^/api/aipanel/([0-9a-f]{16})$": NEVER,
        r"^/api/aipanel/([0-9a-f]{16})/data$": NEVER,
        r"^/api/aipanel/([0-9a-f]{16})/versions$": NEVER,
        r"^/api/aipanel/draft/([0-9a-f]{16})/([0-9a-f]{16})/data$": NEVER,  # AF-4: a draft read from its conversation
    },
    # LAB: the research lab's catalogue; its versions (forecasts, experiments, blind cases) are the user's own work
    "lab": {
        r"^/api/lab$": NEVER,
    },
    # KPI / GUID / COV / CL: facts the AI read in a company's public releases, each quoted from the document. The
    # company route is public data about the ticker asked for; the industry route lists every company the user read.
    "dockpi": {
        r"^/api/dockpi/industry$": PERSONAL,
        r"^/api/dockpi/([A-Za-z0-9._^=\-]+)$": PUBLIC,
    },
    # IFS: one operating-KPI table across a company's TradingView industry peers, from the AI readings dockpi stored
    # (which peers the user chose to read) and the reading job's state; never calls the model
    "kpisector": {
        r"^/api/kpisector/([A-Za-z0-9._\-]+)$": PERSONAL,
    },
    "ddm": {r"^/api/ddm/([A-Za-z0-9._^=\-]+)$": PUBLIC},
    "pebd": {r"^/api/pebd/([A-Za-z0-9._^=\-]+)$": PUBLIC},
    "pfp": {r"^/api/pfp/([A-Za-z0-9._^=\-]+)$": PUBLIC},
    "mrgc": {r"^/api/mrgc/([A-Za-z0-9._^=\-]+)/([A-Za-z0-9._^=\-]+)$": PUBLIC},
    # LTEC (chart patterns): public prices of a typed ticker; the scan lists only a public index portfolio (B3 /
    # TradingView members), never a W list; no table or kv written (the job only fills the public price caches, as TSCR)
    "chartpat": {
        r"^/api/chartpat/types$": PUBLIC,
        r"^/api/chartpat/scan$": PUBLIC,
        r"^/api/chartpat/([A-Za-z0-9._^=\-]+)$": PUBLIC,
    },
    # FII as REIT (fiireit): public brapi + CVM data of every FII; reitus: public SEC/TradingView data of US REITs;
    # fiidocs: the public fnet listing of a fund and the facts the AI read from it (dockpi's company route is public too)
    "fiireit": {
        r"^/api/fiireit/classes$": PUBLIC,
        r"^/api/fiireit/universe$": PUBLIC,
        r"^/api/fiireit/sectors$": PUBLIC,
        r"^/api/fiireit/spread$": PUBLIC,
        r"^/api/fiireit/([A-Za-z]{4}\d{2}[A-Za-z]?)$": PUBLIC,
    },
    "reitus": {
        r"^/api/reitus/universe$": PUBLIC,
        r"^/api/reitus/sectors$": PUBLIC,
        r"^/api/reitus/compare$": PUBLIC,
        r"^/api/reitus/([A-Za-z0-9.\-]{1,10})$": PUBLIC,
    },
    "fiidocs": {r"^/api/fiidocs/([A-Za-z0-9]{5,7})$": PUBLIC},
    # Agriculture, barge freight, commodity ratios, B3 commodity exposure (a fixed public map), central-bank fixings
    "agri": {r"^/api/agri$": PUBLIC, r"^/api/agri/calendar$": PUBLIC, r"^/api/agri/([A-Z]+)/balance$": PUBLIC,
             r"^/api/agri/([A-Z]+)/brazil$": PUBLIC, r"^/api/agri/([A-Z]+)/market$": PUBLIC},
    "barge": {r"^/api/barg$": PUBLIC, r"^/api/barg/basis$": PUBLIC, r"^/api/barg/brazil$": PUBLIC},
    "commrv": {r"^/api/crvp$": PUBLIC},
    "commexp": {
        r"^/api/agex/shares$": PUBLIC,r"^/api/agex$": PUBLIC},
    "fxfix": {r"^/api/fxfix$": PUBLIC, r"^/api/fxfix/pair$": PUBLIC, r"^/api/fxfix/index$": PUBLIC, r"^/api/fxfix/ndf$": PUBLIC},
    # Free rates (RFR, BTMM, FWCM, GC3D, ICVS, ILBE, COC, SOVM, WIR, DLIB): public fixings, curves and conventions
    "rfr": {
        r"^/api/rfr/term$": PUBLIC,
        r"^/api/rfr/bills$": PUBLIC,
        r"^/api/rfr/em$": PUBLIC,r"^/api/rfr$": PUBLIC, r"^/api/rfr/history$": PUBLIC, r"^/api/rfr/mm$": PUBLIC},
    "fwcm": {r"^/api/fwcm$": PUBLIC, r"^/api/fwcm/surface$": PUBLIC, r"^/api/fwcm/compare$": PUBLIC},
    "ilbe": {
        r"^/api/ilbe/indices$": PUBLIC,r"^/api/ilbe$": PUBLIC},
    "coc": {r"^/api/coc$": PUBLIC, r"^/api/coc/history$": PUBLIC},
    "sovm": {r"^/api/sovm$": PUBLIC, r"^/api/sovm/history$": PUBLIC, r"^/api/sovm/futures$": PUBLIC},
    "dlib": {
        r"^/api/dlib/price$": PUBLIC,r"^/api/dlib$": PUBLIC},
    # Central banks (CBRT…), FOMC diff/votes/dots, conditions, countries, ERP, TIC flows, surveys, commodity forecasts:
    # public statistics and releases only
    "cbpanel": {
        r"^/api/cbrt$": PUBLIC,
        r"^/api/cbrt/([A-Za-z]+)$": PUBLIC,
    },
    "fomsdiff": {
        r"^/api/foms$": PUBLIC,
        r"^/api/foms/diff$": PUBLIC,
        r"^/api/foms/votes$": PUBLIC,
        r"^/api/foms/dots$": PUBLIC,
    },
    "fcicli": {
        r"^/api/fci$": PUBLIC,
        r"^/api/cli$": PUBLIC,
        r"^/api/bizsurvey$": PUBLIC,
    },
    "countrypanel": {
        r"^/api/coun$": PUBLIC,
        r"^/api/coun/([^/]{2,40})$": PUBLIC,
        r"^/api/emrv$": PUBLIC,
    },
    "eqrp": {
        r"^/api/eqrp$": PUBLIC,
    },
    "wfii": {
        r"^/api/wfii/global$": PUBLIC,
        r"^/api/wfii$": PUBLIC,
        r"^/api/wfii/country$": PUBLIC,
    },
    "survfc": {
        r"^/api/surv$": PUBLIC,
    },
    "cpfc": {
        r"^/api/cpfc$": PUBLIC, r"^/api/cpfc/consensus$": PUBLIC,
    },
    # Energy screens (NRGP, DOE, ELXN, CARX, OPEC, BIOM, STORM): public files of official publishers only
    "energyprices": {r"^/api/nrgp/spot$": PUBLIC, r"^/api/nrgp/history$": PUBLIC, r"^/api/nrgp/cracks$": PUBLIC,
                     r"^/api/nrgp/spreads$": PUBLIC, r"^/api/nrgp/global$": PUBLIC, r"^/api/nrgp/brazil$": PUBLIC,
                     r"^/api/nrgp/grades$": PUBLIC, r"^/api/nrgp/hubs$": PUBLIC, r"^/api/nrgp/btu$": PUBLIC, r"^/api/nrgp/coal$": PUBLIC, r"^/api/nrgp/relval$": PUBLIC},
    "energystats": {
        r"^/api/doe/outages$": PUBLIC,r"^/api/doe/petroleum$": PUBLIC, r"^/api/doe/series$": PUBLIC, r"^/api/doe/gas$": PUBLIC,
                    r"^/api/doe/rigs$": PUBLIC, r"^/api/doe/refining$": PUBLIC, r"^/api/doe/calendar$": PUBLIC,
                    r"^/api/doe/releases$": PUBLIC, r"^/api/doe/lng$": PUBLIC, r"^/api/doe/burn$": PUBLIC, r"^/api/doe/world$": PUBLIC},
    "powermarket": {
        r"^/api/elxn/iso$": PUBLIC,
        r"^/api/elxn/vol$": PUBLIC,
        r"^/api/elxn/lcoecalc$": PUBLIC,r"^/api/elxn/br$": PUBLIC, r"^/api/elxn/spark$": PUBLIC, r"^/api/elxn/us$": PUBLIC,
                    r"^/api/elxn/outages$": PUBLIC, r"^/api/elxn/lcoe$": PUBLIC},
    "carbonmarket": {
        r"^/api/carx/markets$": PUBLIC,
        r"^/api/carx/voluntary$": PUBLIC,r"^/api/carx/price$": PUBLIC, r"^/api/carx/countries$": PUBLIC, r"^/api/carx/cdm$": PUBLIC},
    "opecmarket": {r"^/api/opec$": PUBLIC},
    "biofuels": {r"^/api/biom$": PUBLIC, r"^/api/biom/credits$": PUBLIC},
    "powerflows": {
        r"^/api/flsw/br$": PUBLIC,
        r"^/api/flsw/eu$": PUBLIC,
        r"^/api/flsw/us$": PUBLIC,
        r"^/api/elxn/avail$": PUBLIC,
    },
    "solarpv": {
        r"^/api/pvmo$": PUBLIC,
    },
    "emissions": {
        r"^/api/emis/regions$": PUBLIC,
        r"^/api/emis/na$": PUBLIC,
        r"^/api/emit$": PUBLIC,
        r"^/api/emit/([A-Za-z0-9.\-]+(?: US)?)$": PUBLIC,
    },
    "esg": {
        r"^/api/esg/([A-Za-z0-9.\-]+(?: (?:US|BZ))?)/scores$": PUBLIC,
        r"^/api/esg/([A-Za-z0-9.\-]+(?: (?:US|BZ))?)$": PUBLIC,
    },
    "oas": {
        r"^/api/oas$": PUBLIC,
    },
    "pxam": {
        r"^/api/pxam$": PUBLIC,
    },
    "bondrv": {
        r"^/api/bondrv/credit$": PUBLIC,
        r"^/api/bondrv/money$": PUBLIC,
        r"^/api/bondrv/swap$": PUBLIC,
        r"^/api/bondrv/active$": PUBLIC,
    },
    "strnotes": {
        r"^/api/strnotes$": PUBLIC,
    },
    "nim": {
        r"^/api/nim$": PUBLIC,
    },
    "muni": {
        r"^/api/muni/offers$": PUBLIC,
        r"^/api/muni/actions$": PUBLIC,
        r"^/api/muni/calendar$": PUBLIC,
        r"^/api/muni/search$": PUBLIC,
        r"^/api/muni/ratings$": PUBLIC,
        r"^/api/muni/supply$": PUBLIC,
    },
    "fxintraday": {
        r"^/api/fxfix/intraday$": PUBLIC,
        r"^/api/fxfix/intraday/forwards$": PUBLIC,
        r"^/api/fxfix/fixi$": PUBLIC,
    },
    "fxbasis": {
        r"^/api/fxbasis/xccy$": PUBLIC,
        r"^/api/fxbasis/xccy/([A-Za-z]{3})$": PUBLIC,
        r"^/api/fxbasis/fxfa/([A-Za-z]{6})$": PUBLIC,
        r"^/api/fxbasis/efp$": PUBLIC,
    },
    "fxndf": {
        r"^/api/fxndf$": PUBLIC,
        r"^/api/fxndf/([A-Za-z]{3})$": PUBLIC,
    },
    "fxem": {
        r"^/api/fxem$": PUBLIC,
    },
    "fxecr": {
        r"^/api/fxecr$": PUBLIC,
    },
    "indstats": {
        r"^/api/indstats/(air|auto|retail)$": PUBLIC,
    },
    "secsegments": {
        r"^/api/pgeo/([A-Za-z0-9.\-]{1,12})$": PUBLIC,
    },
    "commresearch": {
        r"^/api/commresearch/returns$": PUBLIC,
        r"^/api/commresearch/movers$": PUBLIC,
        r"^/api/commresearch/playbook/([A-Za-z]{3,14})$": PUBLIC,
    },
    "techsummary": {
        r"^/api/techsummary/([A-Za-z0-9.\-^=]{1,20})$": PUBLIC,
    },
    "sovratings": {
        r"^/api/ratinghist$": PUBLIC,
        r"^/api/ratingchanges$": PUBLIC,
        r"^/api/ratingtrends$": PUBLIC,
    },
    "sovrisk": {
        r"^/api/sovcds$": PUBLIC,
        r"^/api/sovcds/history$": PUBLIC,
        r"^/api/sovrisk$": PUBLIC,
    },
    "worldmkts": {
        r"^/api/worldyields$": PUBLIC,
        r"^/api/worldcurve$": PUBLIC,
        r"^/api/bondindices$": PUBLIC,
        r"^/api/indexfutures$": PUBLIC,
        r"^/api/emmonitor$": PUBLIC,
        r"^/api/emvalue$": PUBLIC,
        r"^/api/emstocks$": PUBLIC,
    },
    "pmiboard": {
        r"^/api/pmi$": PUBLIC,
        r"^/api/pmi/history$": PUBLIC,
    },
    "byfc": {
        r"^/api/byfc$": PUBLIC,
    },
    "islm": {
        r"^/api/islm$": PUBLIC,
    },
    "oecdboard": {
        r"^/api/oecd$": PUBLIC,
        r"^/api/oecd/series$": PUBLIC,
    },
    "bbt": {
        r"^/api/bbt$": PUBLIC,
    },
    "ddishist": {
        r"^/api/ddis-hist/([A-Za-z0-9.\-]+)$": PUBLIC,
    },
    "swapcurves": {
        r"^/api/swpc$": PUBLIC,
        r"^/api/swpc/curve$": PUBLIC,
        r"^/api/swpc/history$": PUBLIC,
        r"^/api/swpc/inflation$": PUBLIC,
        r"^/api/swpc/vol$": PUBLIC,
        r"^/api/swpc/policy$": PUBLIC,
    },
    "ratefut": {
        r"^/api/ratefut$": PUBLIC,
        r"^/api/ratefut/hedge$": PUBLIC,
    },
    "countryreport": {
        r"^/api/eiu/([^/]{2,40})$": PUBLIC,
    },
    "energyboard": {
        r"^/api/nrgb$": PUBLIC,
        r"^/api/nrgb/otc$": PUBLIC,
    },
    "stormwatch": {
        r"^/api/gcas$": PUBLIC,
        r"^/api/gcas/([A-Za-z0-9.\-]+(?: (?:US|BZ))?)$": PUBLIC,r"^/api/storm$": PUBLIC},
    # NI: thematic channels over the public feeds; MCN custom channels are the user's own definitions
    "newsthemes": {
        r"^/api/newsthemes/top/([a-z]+)$": PUBLIC,
        r"^/api/newsthemes$": PUBLIC,  # lists custom channels only when personal data is allowed (history_free)
        r"^/api/newsthemes/custom$": PERSONAL,
        r"^/api/newsthemes/custom/([A-Z0-9]{1,10})$": PERSONAL,
        r"^/api/newsthemes/([A-Z][A-Z0-9]{0,11})$": PUBLIC,
    },
    # TNI/MNI/NRR/GPMR rank public feeds by press coverage; reading and search history are the user's own
    "newsread": {
        r"^/api/newsread/top$": PERSONAL,  # public without tickers (PUBLIC_WHEN)
        r"^/api/newsread/stocks$": PUBLIC,
        r"^/api/newsread/rank$": PUBLIC,
        r"^/api/newsread/gpmr$": PUBLIC,
        r"^/api/newsread/reads$": PERSONAL,
        r"^/api/newsread/searches$": PERSONAL,
    },
    # BI VIEW: the data panel and cached AI view include the user's dockpi readings of the node's companies
    "sectorai": {r"^/api/sectorai/([A-Za-z0-9_]+)$": PERSONAL},
    # GFLD/MGR/GR/GRET: public company data for the tickers in the query
    "gfields": {
        r"^/api/gfields$": PUBLIC,
        r"^/api/gfields/([A-Za-z0-9._^=\-]+)$": PUBLIC,
        r"^/api/gfields/([A-Za-z0-9._^=\-]+)/pair$": PUBLIC,
        r"^/api/gret$": PUBLIC,
    },
    # IRR: tickers= is the user's W list (public without it, PUBLIC_WHEN)
    "irr": {r"^/api/irr$": PERSONAL, r"^/api/irr/universes$": PUBLIC},
    # SKEW: same option data as IVS / OPTUS; VCMP: B3 IV history exists only for the names the user watches
    "volskew": {
        r"^/api/skew/([A-Za-z0-9._^=\-]+)$": PUBLIC,
        r"^/api/vcmp/([A-Za-z0-9._^=\-]+)$": PERSONAL,
    },
    "hsxi": {r"^/api/hsxi/([A-Za-z0-9._^=\-]+)/([A-Za-z0-9._^=\-]+)$": PUBLIC},
    "volat": {r"^/api/volat/([A-Za-z0-9._^=\-]+)$": PUBLIC},
    "mgf": {r"^/api/mgf/([A-Za-z0-9._^=\-]+)$": PUBLIC},
    "hsx": {r"^/api/hsx/([A-Za-z0-9._^=\-]+)/([A-Za-z0-9._^=\-]+)$": PUBLIC},
    # RVC/RVH: public peers (industry/sector or a typed list that is not stored), like COMP and compfree
    "rvc": {
        r"^/api/rvc/([A-Za-z0-9._^=\-]+)$": PUBLIC,
        r"^/api/rvh/([A-Za-z0-9._^=\-]+)$": PUBLIC,
    },
    # ASK memory (AF-5.1): the user's own notes — reach the model only as the system prompt's memory block
    "aimemory": {
        r"^/api/ai/memory$": NEVER,
    },
    # Research reports (AF-5.2): the user's report library, written by model calls — never for the assistant
    "aireports": {
        r"^/api/ai/report$": NEVER,
        r"^/api/ai/report/([0-9a-f]{16})$": NEVER,
    },
    # W formula columns (AF-5.3): the user's saved definitions (monitor_formula)
    "aicolumns": {
        r"^/api/monitor/formulas$": PERSONAL,
    },
    # AI watchers (AF-5.4): the user's watcher settings, inbox (model output) and schedules — never for the assistant
    "aiwatch": {
        r"^/api/ai/watch$": NEVER,
        r"^/api/ai/watch/inbox$": NEVER,
        r"^/api/ai/watch/schedules$": NEVER,
        r"^/api/ai/watch/workspace/([A-Za-z0-9._-]{1,64})/diff$": NEVER,
    },
    "earnmatrix": {
        r"^/api/em/([A-Za-z0-9._\-]+)$": PUBLIC,  # filed figures; the user's EST records are redacted (REDACT)
    },
    # HOME (H1): P&L from the ledger, the alert log since the last visit, earnings of the watch list and holdings
    "home": {
        r"^/api/home$": PERSONAL,
    },
    # PBB-01: local task telemetry — never exposed to ASK data tools
    "aitrace": {
        r"^/api/ai/telemetry$": NEVER,
        r"^/api/ai/telemetry/export$": NEVER,
    },
    # PBB-02..04: public semantic catalogue & retriever (never checks user keys or personal data); /check checks keys -> NEVER
    "capabilities": {
        r"^/api/capabilities$": PUBLIC,
        r"^/api/capabilities/retrieve$": PUBLIC,
        r"^/api/capabilities/check$": NEVER,
    },
    # BI: public research feeds, public series and screener data. Feed switches and saved marks are ignored inside a
    # model call without permission (bi_feed.enabled_feeds / saved_keys check history_free); view=saved is refused there
    "bi": {
        r"^/api/bi/taxonomy$": PUBLIC,
        r"^/api/bi/resolve$": PUBLIC,
        r"^/api/bi/home$": PUBLIC,
        r"^/api/bi/research$": PUBLIC,
        r"^/api/bi/search$": PUBLIC,
        r"^/api/bi/keydata$": PUBLIC,
        r"^/api/bi/library$": PUBLIC,
        r"^/api/bi/spotlight$": PUBLIC,
        r"^/api/bi/node/([A-Za-z0-9_]+)$": PUBLIC,
        r"^/api/bi/peers/([A-Za-z0-9_]+)$": PUBLIC,
        r"^/api/bi/events$": PUBLIC,
        r"^/api/bi/themes$": PUBLIC,
        r"^/api/bi/surveys$": PUBLIC,
        r"^/api/bi/coverage$": PUBLIC,
        r"^/api/bi/directory$": PUBLIC,
        r"^/api/bi/podcasts$": PUBLIC,
        r"^/api/bi/feeds$": PERSONAL,  # the user's on/off switch of each research feed
        r"^/api/bi/my$": PERSONAL,     # pins, saved reports, preferences
    },
    # BNEF: public energy-transition data (CCEE, Ember, ONS, ANEEL, EIA outlooks, OWID) and BI research items
    "bnef": {
        r"^/api/bnef/research$": PUBLIC,
        r"^/api/bnef/themes$": PUBLIC,
        r"^/api/bnef/series$": PUBLIC,
        r"^/api/bnef/data$": PUBLIC,
        r"^/api/bnef/evo$": PUBLIC,
        r"^/api/bnef/neo$": PUBLIC,
        r"^/api/bnef/transition$": PUBLIC,
        r"^/api/bnef/grid$": PUBLIC,
    },
    "commcurve": {
        r"^/api/comm/roots$": PUBLIC, r"^/api/comm/energy$": PUBLIC,
        r"^/api/comm/products$": PUBLIC,
        r"^/api/comm/fairvalues$": PUBLIC,
        r"^/api/comm/curve/([A-Za-z0-9.=_\-]+)$": PUBLIC,
    },
    "gasflows": {
        r"^/api/line/pages$": PUBLIC,
        r"^/api/line/page/([A-Za-z0-9]{2,12})$": PUBLIC,
        r"^/api/line/history$": PUBLIC,
        r"^/api/line/hourly$": PUBLIC,
    },
    "datasets": {
        r"^/api/dset$": PUBLIC,
        r"^/api/dset/([A-Za-z0-9]{2,12})$": PUBLIC,
        r"^/api/dset/([A-Za-z0-9]{2,12})/audit$": PUBLIC,
    },
    "fxfc": {
        r"^/api/fx/keydata/([A-Za-z]{3})$": PUBLIC,
        r"^/api/fxfc$": PUBLIC,
        r"^/api/fxfc/ranking$": PUBLIC,
        r"^/api/fxfc/([A-Za-z]{6})$": PUBLIC,
        r"^/api/fxfc/([A-Za-z]{6})/ranking$": PUBLIC,
        r"^/api/fxfm/([A-Za-z]{6})$": PUBLIC,
    },
    "fxvol": {
        r"^/api/fxvol/([A-Za-z]{6})$": PUBLIC,
        r"^/api/fx/quotes/([A-Za-z]{6})$": PUBLIC,
        r"^/api/fx/curve/([A-Za-z]{3})$": PUBLIC,
        r"^/api/fx/forwards/([A-Za-z]{6})$": PUBLIC,
        r"^/api/fx/holidays$": PUBLIC,
    },
    "fxratings": {
        r"^/api/sovereign/ratings$": PUBLIC,
        r"^/api/sovereign/ratings/([A-Za-z]{3})$": PUBLIC,
    },
    # SDRV: public DTCC swap-repository data, read-only queries (downloads are POST /api/sdr/load, never a GET)
    "sdr": {
        r"^/api/sdr/status$": PUBLIC,
        r"^/api/sdr/volumes$": PUBLIC,
        r"^/api/sdr/history$": PUBLIC,
        r"^/api/sdr/intraday$": PUBLIC,
        r"^/api/sdr/trades$": PUBLIC,
    },
    "docsearch": {
        # public sources; personal=1 (opened documents, ALRT log) is stripped, reports=1 and report: documents are refused
        r"^/api/docsearch$": PUBLIC,
        r"^/api/docsearch/trends$": PUBLIC,
        r"^/api/docsearch/topics$": PUBLIC,
        r"^/api/docsearch/excerpts$": PUBLIC,
        r"^/api/docsearch/facts$": PUBLIC,
        r"^/api/docsearch/industries$": PUBLIC,
    },
    "chartfields": {
        r"^/api/chart/lists$": PUBLIC,
        r"^/api/chart/fields/([A-Za-z0-9._^=:%\-]+)$": PUBLIC,
        r"^/api/chart/hist/([A-Za-z0-9._^=:%\-]+)$": PERSONAL,  # public unless it needs HIVG's stored IV or a custom index (PUBLIC_WHEN)
        r"^/api/chart/events/([A-Za-z0-9._^=:%\-]+)$": PUBLIC,
        r"^/api/chart/related/([A-Za-z0-9._^=:%\-]+)$": PUBLIC,
        r"^/api/chart/series/([A-Za-z0-9._^=:%\-]+)$": PUBLIC,
    },
    # TOP / FIRS / NSE facets: public feeds; the user's feed switches are ignored inside a model call without permission
    # (newspages.world_enabled and bi_feed.enabled_feeds check history_free)
    "newspages": {
        r"^/api/top$": PUBLIC,
        r"^/api/top/themes$": PUBLIC,
        r"^/api/newsimg$": NEVER,  # the feed's picture of a story (TOP Spotlight, BRIEF): image bytes the model cannot use, and a miss fetches and caches a file (a side effect), as /api/logo
        r"^/api/firs$": PUBLIC,
        r"^/api/newspages/nse$": PUBLIC,
        r"^/api/newspages/sources$": PERSONAL,  # the user's on/off switch of each feed
    },
    # FIRS Data Wire: stories written from public data; rows generated for a security the user opened (scope personal)
    # are dropped by REDACT (and by datawire.items inside a model call without permission)
    "datawire": {
        r"^/api/datawire$": PUBLIC,
    },
    # BRIEF: editions are built from public news/quotes, but may carry the user's list earnings (include_watch) and follow
    # user-chosen sections/regions
    "briefing": {
        r"^/api/brief$": PERSONAL,
        r"^/api/brief/latest$": PERSONAL,
        r"^/api/brief/archive$": PERSONAL,
        r"^/api/brief/(\d+)$": PERSONAL,
    },
    # NTRD: news trends over the public feed; tickers= restricts it to a user list (PUBLIC_WHEN)
    "newstrends": {
        r"^/api/ntrd$": PERSONAL,
        r"^/api/ntrd/([A-Za-z0-9.\-^]+)$": PUBLIC,
    },
    # AIOD: template summary built only from public data (prices, peer group, estimates, FINRA / B3 lending, headlines).
    # In a history-free call the stored AI paragraphs (ai_note) and personal-scope Data Wire rows are left out (aiod.h_aiod
    # and aiod._news enforce it, REDACT below too); a model call builds under its own kv key aiod:v1:{T}:free.
    "aiod": {
        r"^/api/aiod/([A-Za-z0-9.\-]+)$": PUBLIC,
    },
    # WEI breadth, WSL member lists and tiles, W sanctions column: public data for the ids / names in the query
    "wsboards": {
        r"^/api/wei/breadth$": PUBLIC,
        r"^/api/wsl/members$": PUBLIC,
        r"^/api/wsl/tiles$": PUBLIC,
        r"^/api/w/sanctions$": PUBLIC,
    },
    # bidask.py: best bid / ask of public sources (Coinbase, Hyperliquid book, AwesomeAPI); no personal data
    "bidask": {
        r"^/api/bidask/([A-Za-z0-9._\-=^]{1,40})$": PUBLIC,
    },
    # COMP without brapi Pro: TradingView peers and public filings (peers= is the caller's list, nothing stored)
    "compfree": {
        r"^/api/compfree/([A-Za-z0-9.\-]+)$": PUBLIC,
    },
    # MGMT: CVM FRE open data, Yahoo officers, SEC Form 4
    "mgmt": {
        r"^/api/mgmt/([A-Za-z0-9._\-]+)$": PUBLIC,
    },    # DG-7 QuantLib pricers: pure calculators — the answer depends only on the query and the public DI1 / Treasury /
    # SOFR curves; nothing typed is stored or read back
    "pricing": {
        r"^/api/cdsw$": PUBLIC,
        r"^/api/qlbond$": PUBLIC,
        r"^/api/swpm$": PUBLIC,
        r"^/api/ovx$": PUBLIC,
    },
    # DG-7 pdfplumber: parses of public filings through the viewer (history-free for the model without permission);
    # DDIS lists carry the user's cached parses ("ddis"), dropped by REDACT
    # tsstore.py (PL-1): the local time-series store. What it holds follows the watch lists, ledger and alerts
    # (status lists them by count, stored bars exist only for followed securities): personal.
    "tsstore": {
        r"^/api/tsstore$": PERSONAL,
        r"^/api/tsstore/bars/([A-Za-z0-9._^=\-]+)$": PERSONAL,
    },
    "pdfx": {
        r"^/api/doc/tables$": PUBLIC,
        r"^/api/ddis/doc$": PUBLIC,
        r"^/api/ddis/([A-Za-z0-9.\-]+)$": PUBLIC,
    },
    # mt5feed.py: B3 market data read from the user's own MetaTrader 5 terminal (quotes, book, prints, bars — no account
    # is ever read). Status names the terminal / broker the user runs and its connection state: diagnostics, never.
    "mt5feed": {
        r"^/api/mt5/status$": NEVER,
        r"^/api/mt5/quote/([A-Za-z0-9._$@#\-]{1,24})$": PUBLIC,
        r"^/api/mt5/book/([A-Za-z0-9._$@#\-]{1,24})$": PUBLIC,
        r"^/api/mt5/ticks/([A-Za-z0-9._$@#\-]{1,24})$": PUBLIC,
        r"^/api/mt5/bars/([A-Za-z0-9._$@#\-]{1,24})$": PUBLIC,
    },
    # SKPI (DG-1): public Brazilian regulator open data (SUSEP, ANAC, ANS, ANATEL, ANP E&P, CONAB)
    "sectorkpi": {
        r"^/api/skpi$": PUBLIC,
        r"^/api/skpi/series/([A-Za-z0-9:_.\-]+)$": PUBLIC,
        r"^/api/skpi/([A-Za-z0-9._\-]+)$": PUBLIC,
    },
    # GDELT DOC 2.0 (DG-5): public timelines/articles; signals with tickers= is watch-list driven (PERSONAL, PUBLIC_WHEN)
    "gdelt_api": {
        r"^/api/gdelt/timeline$": PUBLIC,
        r"^/api/gdelt/articles$": PUBLIC,
        r"^/api/gdelt/themes$": PUBLIC,
        r"^/api/gdelt/signals$": PERSONAL,
    },
    # Deribit public API (DG-5): BTC/ETH options, DVOL, futures term structure & IVS (all public market data)
    "deribit_api": {
        r"^/api/deribit/overview/([A-Za-z0-9.\-]+)$": PUBLIC,
        r"^/api/deribit/chain/([A-Za-z0-9.\-]+)$": PUBLIC,
        r"^/api/deribit/ivs/([A-Za-z0-9.\-]+)$": PUBLIC,
    },
    # ATTN / Wikimedia Pageviews (DG-5): single ticker is public; rank with tickers= is watch-list driven (PERSONAL, PUBLIC_WHEN)
    "attention": {
        r"^/api/attn/rank$": PERSONAL,
        r"^/api/attn/([A-Za-z0-9._^=\-]+)$": PUBLIC,
    },
    # IDS (DG-4): identifier map and GLEIF LEI tree of a security — public registries (CVM, B3, OpenFIGI, GLEIF, SEC)
    "secmaster": {
        r"^/api/ids/([A-Za-z0-9.\-:]+)/tree$": PUBLIC,
        r"^/api/ids/([A-Za-z0-9.\-:]+)$": PUBLIC,
    },
    # CNPJ (DG-4): Receita Federal open data of listed companies. Registry, branches and the legal-entity group are
    # public; the QSA route lists natural persons (third parties' personal data, CPF masked by the Receita): shown only
    # for the company the user views and never sent to the model, so it is never-class. status is the load job state.
    "cnpjdb": {
        r"^/api/cnpj/status$": PUBLIC,
        r"^/api/cnpj/([A-Za-z0-9.\-]+)/qsa$": NEVER,
        r"^/api/cnpj/([A-Za-z0-9.\-]+)/group$": PUBLIC,
        r"^/api/cnpj/([A-Za-z0-9.\-]+)$": PUBLIC,
    },
    # GOVC (DG-4): public contracts and payments to a company (PNCP, Portal da Transparência)
    "govcontracts": {
        r"^/api/govc/([A-Za-z0-9.\-]+)$": PUBLIC,
    },
    # CO2 (DG-4): Climate TRACE assets and emissions by owner, country totals
    "co2": {
        r"^/api/co2/country/([A-Za-z]+)$": PUBLIC,
        r"^/api/co2/([A-Za-z0-9.\-]+)$": PUBLIC,
    },
    # SPLC: supply chain map built from public filings (SEC XBRL, 13F, 13D/G, CVM FRE, TradingView peers) and the
    # cached AI reading of those filings; refresh=1 is a side effect (SIDE_EFFECT_WHEN)
    "splc": {
        r"^/api/splc/([A-Za-z0-9.\-]+)$": PUBLIC,
    },
    # PL-3 push channel: a live stream of what the user has on screen (and its connection state) — never for the
    # assistant; the data it carries is reachable through the ordinary routes (/api/quotes) under their own class
    "pushserver": {
        r"^/api/push/stream$": NEVER,
        r"^/api/push/status$": NEVER,
    },
    "company": {
        # brapi v2 company data; scope=portfolio (or tickers/symbols=PORT|CARTEIRA) reads the LEDGER: personal,
        # PUBLIC_WHEN lets the ticker form through
        r"^/api/company/v2/(profile|statistics|financial-data|balance-sheet|income-statement|cash-flow|value-added|shareholders)$": PERSONAL,
        r"^/api/company/statements/([A-Za-z0-9.]+)$": PUBLIC,
        r"^/api/company/control$": PERSONAL,
        r"^/api/company/fundamentals$": PERSONAL,
        r"^/api/company/ownership-network$": PUBLIC,
        r"^/api/revenue-sources$": PERSONAL,
        r"^/api/revenue-sources/compare$": PUBLIC,
        r"^/api/revenue-sources/activities$": PUBLIC,
        r"^/api/revenue-sources/exposure$": PERSONAL,  # always the LEDGER portfolio
    },
    # brapi v2 tickers / dictionary / stocks routes: public data for typed tickers; scope=portfolio (or tickers=PORT)
    # reads the LEDGER (PUBLIC_WHEN). The LEDGER check names the held codes: personal unless tickers= are typed.
    "brapitickers": {
        r"^/api/brapi/tickers$": PUBLIC,
        r"^/api/brapi/tickers/resolve$": PERSONAL,
        r"^/api/brapi/tickers/renames$": PERSONAL,
        r"^/api/brapi/tickers/coverage$": PERSONAL,
        r"^/api/brapi/tickers/check$": PERSONAL,
        r"^/api/brapi/dictionary$": PUBLIC,
        r"^/api/brapi/stocks/quote$": PERSONAL,
        r"^/api/brapi/stocks/historical$": PERSONAL,
        r"^/api/brapi/stocks/dividends$": PERSONAL,
        r"^/api/brapi/stocks/raw-bars/([A-Za-z0-9]+)$": PUBLIC,  # stored as-traded bars of one typed ticker
    },
    # brapi v2 funds / ETFs (public data); scope=portfolio (or symbols=PORT…) reads the LEDGER -> PUBLIC_WHEN below.
    # LOOK (lookthrough) is the LEDGER's look-through exposure: always personal.
    "funds2": {
        **{rf"^/api/fundsv2/{p}$": PERSONAL for p in (
            "holdings", "exposure", "holders", "crowding", "crowding/timeline", "holdings/history", "indexes/composition",
            "screener", "list", "indicators", "nav/history", "dividends", "profile", "portfolio", "fiagro/reports",
            "fiagro/portfolio", "fidc/reports", "fidc/portfolio", "fip/reports")},
        r"^/api/fundsv2/crowding/history$": PUBLIC,
        r"^/api/fundsv2/lookthrough$": PERSONAL,
    },
    # PORT "Visão geral" / HOME "Carteira hoje": summaries of the open LEDGER positions (look-through, events, news…)
    "portview": {
        r"^/api/portview$": PERSONAL,
    },
    # TEV: the LEDGER's (or a saved POPT proposal's) active risk; the PBB-BR1 factor model itself is public data
    "tev": {
        r"^/api/tev$": PERSONAL,
        r"^/api/riskmodel$": PUBLIC,
    },
    # POPT: saved optimization tasks and their proposals (user-authored, run on the LEDGER); the field list is public
    "optask": {
        r"^/api/popt/fields$": PUBLIC,
        r"^/api/popt/tasks$": PERSONAL,
        r"^/api/popt/task/([^/]+)$": PERSONAL,
        r"^/api/popt/proposal/([^/]+)$": PERSONAL,
    },
    # SCEN historical grid: the LEDGER positions under past scenarios
    "scengrid": {
        r"^/api/scengrid$": PERSONAL,
    },
    # BT <GO>: presets catalogue is public; saved user strategy definitions are personal
    "bt_engine": {
        r"^/api/bt/presets$": PUBLIC,
        r"^/api/bt/strategies$": PERSONAL,
    },
    # MAPS <GO>: global geospatial infrastructure, trade flows, chokepoints and hazard layers are public; saved custom
    # maps belong to the user
    "geomap": {
        r"^/api/maps/catalog$": PUBLIC,
        r"^/api/maps/layers$": PUBLIC,
        r"^/api/maps/company/([A-Za-z0-9._^=\-]+)$": PUBLIC,
        r"^/api/maps/series$": PUBLIC,
        r"^/api/maps/news$": PUBLIC,
        r"^/api/maps/saved$": PERSONAL,
    },
    # REGS: public regulatory feeds and BI mirrors. Feed switches and press-outlet switches are ignored inside a model
    # call without permission (regs.enabled_feeds/_hidden/press check history_free); subscriptions are dropped there
    "regs": {
        r"^/api/regs/meta$": PUBLIC,
        r"^/api/regs/home$": PUBLIC,
        r"^/api/regs/items$": PUBLIC,
        r"^/api/regs/news$": PUBLIC,
        r"^/api/regs/item/([0-9a-f]{20})$": PUBLIC,
        r"^/api/regs/calendar$": PUBLIC,
        r"^/api/regs/matrix$": PUBLIC,
        r"^/api/regs/subs$": PERSONAL,   # the user's saved subscriptions and their new counts
        r"^/api/regs/feeds$": PERSONAL,  # the user's on/off switch of each regulatory feed and its poll state
    },
    # REGS document text: the official text of a public notice; history-free without permission (docsearch transient
    # read; the regs:doc: cache is neither read nor written)
    "regs_brief": {
        r"^/api/regs/doc/([0-9a-f]{20})$": PUBLIC,
    },
    # SMF panels (docs/altd.md section 5): public category spending panels (Census / FRED, CARTS, Visa, Stone, IBGE PMC,
    # BCB Pix, NY Fed EHI); no user data
    "spend": {
        r"^/api/spend/catalog$": PUBLIC,
        r"^/api/spend/series$": PUBLIC,
        r"^/api/spend/heatmap$": PUBLIC,
        r"^/api/spend/cohorts$": PUBLIC,
    },
    # SMF feeds (PersonalBB Second Measure): the user's imported licensed panel feeds and their own price rows (own
    # SQLite state/smf/panel.sqlite)
    "smfeeds": {
        r"^/api/smf/feeds$": PERSONAL,
        r"^/api/smf/brands$": PERSONAL,
        r"^/api/smf/observed$": PERSONAL,
        r"^/api/smf/mix$": PERSONAL,
        r"^/api/smf/cohorts$": PERSONAL,
        r"^/api/smf/prices$": PERSONAL,
    },
    # ALTD (docs/altd.md section 10): public signals per company; without the opt-in the handlers read only the
    # curated mapping and public rows, and REDACT strips the user's manual KPI / consensus rows, own mapping and
    # licensed-feed series as a backstop; the capture job state is never shown
    "altd": {
        r"^/api/altd/catalog$": PUBLIC,
        r"^/api/altd/capture/status$": NEVER,
        r"^/api/altd/([A-Za-z0-9._%\-]+)/kpi$": PUBLIC,
        r"^/api/altd/([A-Za-z0-9._%\-]+)/qtd$": PUBLIC,
        r"^/api/altd/([A-Za-z0-9._%\-]+)/trend$": PUBLIC,
        r"^/api/altd/([A-Za-z0-9._%\-]+)/inflection$": PUBLIC,
        r"^/api/altd/([A-Za-z0-9._%\-]+)$": PUBLIC,
    },
}

# Personal routes that read no personal data when the query names it explicitly: {pattern: predicate(q, groups)}.
# Without explicit tickers PORTOPT / BTST / VTGT use the LEDGER portfolio; NEFIN regresses it for ticker=PORT;
# ALGO's strategy route returns the user's own code for "u:" ids, the built-in catalogue's for "b:" ids; HIVG
# touches the B3 watch list only for tickers markets.route() does not know (the B3 path of ivhist.security_view);
# OBT reads HIVG's B3 snapshots (which exist only for watched names) only with vol=iv on that same B3 path.

def _explicit_tickers(q: dict, g: tuple = ()) -> bool:
    toks = [t for t in re.split(r"[\s,;]+", str(q.get("tickers") or "")) if t]
    vals = " ".join(str(v) for v in q.values()).upper()
    return bool(toks) and not any(w in vals for w in ("LEDGER", "CURRENT"))


def _portfolio_scope(q: dict) -> bool:
    """brapifirst.scope_tickers' spellings of "the LEDGER portfolio"."""
    return str(q.get("scope") or "").strip().lower() in ("portfolio", "carteira") or any(
        str(q.get(k) or "").strip().upper() in ("PORT", "CARTEIRA", "LEDGER") for k in ("tickers", "symbols"))
def _brapi_typed(q: dict, g: tuple = ()) -> bool:
    """brapitickers routes: True unless the query asks for the LEDGER portfolio (brapifirst.scope_tickers' spellings)."""
    raw = str(q.get("symbols") or q.get("tickers") or "").strip().upper()
    return str(q.get("scope") or "").strip().lower() not in ("portfolio", "carteira") and raw not in ("PORT", "CARTEIRA")


def _not_b3_watch(q: dict, g: tuple) -> bool:
    from . import markets  # the same call ivhist.security_view makes to pick its path
    return bool(g) and markets.route(str(g[0])) is not None


def _obt_not_b3_iv(q: dict, g: tuple) -> bool:
    """OBT reads HIVG's B3 snapshots only with vol=iv on a name markets.route() does not know (optbacktest.iv_points;
    the same parsing as h_obt)."""
    return (q.get("vol") or "hv").lower() != "iv" or _not_b3_watch(q, g)


def _fscore_side_effect(q: dict, g: tuple) -> bool:
    """SCORE: fscores.side_effect_query decides (refresh, or the original Z on a B3 ticker); imported lazily so this
    policy module keeps loading without the route module."""
    from . import fscores
    return fscores.side_effect_query(q, g[0] if g else "")


def _forensic_side_effect(q) -> bool:
    """THEMIS: forensic.side_effect_query decides (refresh rebuilds SCORE as well); imported lazily like fscores."""
    from . import forensic
    return forensic.side_effect_query(q)


def _chart_personal(q, g):
    from . import chartfields
    return chartfields.personal_query(q, g[0])


def _chart_side_effect(q, g):
    from . import chartfields
    return chartfields.side_effect_query(q, g[0])


def _public_market_scope(q, _):
    return ((q.get("scope") or "").lower() not in ("portfolio", "carteira")
            and (q.get("symbols") or q.get("tickers") or "").strip().upper() not in ("PORT", "CARTEIRA"))


def _public_brapi_scope(q, groups):
    from .sources.brapi_news import public_scope
    return public_scope(q) and all(g.upper() not in ("PORT", "CARTEIRA") for g in groups)
def _funds2_public(q) -> bool:
    """funds2.portfolio_public, imported lazily like fscores; exposure without positions= is the LEDGER look-through."""
    from . import funds2
    return funds2.portfolio_public(q)


def _wma_public(q: dict, groups=()) -> bool:
    """WMA reads public statistics, except US.SPEND when personalbb_worker.secondmeasure exists: its daily index is
    built from the panel feeds the user imported (licensed data)."""
    if str(q.get("ds") or "").strip().upper() != "US.SPEND":
        return True
    try:
        import importlib.util
        return importlib.util.find_spec(f"{__package__}.secondmeasure") is None
    except (ImportError, ValueError):
        return False


def _xl_bds_public(q: dict, groups=()) -> bool:
    # Same field spelling as xl.resolve_field; BDS accepts a single field.
    fields = [re.sub(r"\s+", "_", f.strip().upper()) for f in re.split(r"[,;]", q.get("fld") or "") if f.strip()]
    return fields != ["ECO_WMA"] or _wma_public(q, groups)


def _vcmp_public(q: dict, g: tuple) -> bool:
    from . import ivhist, markets
    names = [str(g[0]), str(q.get("vs") or "")]
    return all(n.upper() in ivhist.INDICES or markets.route(n) is not None for n in names if n.strip())


PUBLIC_WHEN = {
    r"^/api/irr$": lambda q, g: not str(q.get("tickers") or "").strip(),
    r"^/api/vcmp/([A-Za-z0-9._^=\-]+)$": _vcmp_public,
    r"^/api/newsread/top$": lambda q, g: not str(q.get("tickers") or q.get("ticker") or "").strip(),
    r"^/api/ntrd$": lambda q, g: not str(q.get("tickers") or "").strip(),
    r"^/api/econ/wma$": _wma_public,
    r"^/api/xl/bds$": _xl_bds_public,
    **{route: _public_market_scope for route in ROUTES["fii"] if route.startswith(r"^/api/v2/fii/")},
    r"^/api/tesouro/indicators$": _public_market_scope,
    r"^/api/tesouro/history$": _public_market_scope,
    r"^/api/debentures/profile$": _public_market_scope,
    r"^/api/news$": _public_brapi_scope,
    r"^/api/ern$": _public_brapi_scope,
    r"^/api/stocks/screener$": _public_brapi_scope,
    r"^/api/insiders/([A-Za-z0-9.\-]+)$": _public_brapi_scope,
    r"^/api/brapi/currency$": lambda q, groups: (q.get("scope") or "").lower() not in ("portfolio", "carteira"),
    r"^/api/brapi/crypto$": lambda q, groups: (q.get("scope") or "").lower() not in ("portfolio", "carteira"),
    r"^/api/ernnote/([A-Za-z0-9.\-]+)$": lambda q, g: str(q.get("own") or "").strip() in ("", "0"),   # CLIO without the user's own estimates
    r"^/api/portopt$": _explicit_tickers,
    r"^/api/btst$": _explicit_tickers,
    r"^/api/vtgt$": _explicit_tickers,
    r"^/api/nefin$": lambda q, g: str(q.get("ticker") or "").strip().upper() not in ("PORT", "LEDGER"),
    r"^/api/algo/strategy$": lambda q, g: str(q.get("id") or "").startswith("b:"),
    r"^/api/hivg/([A-Za-z0-9._^=\-]+)$": _not_b3_watch,
    r"^/api/obt/([A-Za-z0-9.\-]+)$": _obt_not_b3_iv,
    r"^/api/nsig$": lambda q, g: not str(q.get("tickers") or "").strip(),
    # the same parsing as football._opts: only these spellings turn the saved-cases bar on
    r"^/api/ffld/([A-Za-z0-9.\-]+)$": lambda q, g: (str(q.get("cases") or "").strip().lower()
                                                    not in ("1", "true", "yes", "sim", "on")),
    r"^/api/xscr$": lambda q, g: not str(q.get("tickers") or "").strip(),
    # W (AF-5.3): formulas= evaluates the user's saved formula columns (monitor_formula) on the rows
    r"^/api/monitor$": lambda q, g: not str(q.get("formulas") or "").strip(),
    # CHART: public unless the field needs HIVG's stored IV or the id is a custom index (chartfields.personal_query)
    r"^/api/chart/hist/([A-Za-z0-9._^=:%\-]+)$": lambda q, g: not _chart_personal(q, g),
    # GDELT signals / ATTN rank: public when no user watch-list tickers= are supplied
    r"^/api/gdelt/signals$": lambda q, g: not str(q.get("tickers") or "").strip(),
    r"^/api/attn/rank$": lambda q, g: not str(q.get("tickers") or "").strip(),
    # company.py: public unless the query names the LEDGER portfolio (scope=portfolio, tickers/symbols=PORT|CARTEIRA)
    r"^/api/company/v2/(profile|statistics|financial-data|balance-sheet|income-statement|cash-flow|value-added|shareholders)$":
        lambda q, g: not _portfolio_scope(q),
    r"^/api/company/control$": lambda q, g: not _portfolio_scope(q),
    r"^/api/company/fundamentals$": lambda q, g: not _portfolio_scope(q),
    r"^/api/revenue-sources$": lambda q, g: not _portfolio_scope(q),
    # brapitickers: the typed-ticker form is public, scope=portfolio / tickers=PORT reads the LEDGER
    **{p: _brapi_typed for p in (r"^/api/brapi/tickers/resolve$", r"^/api/brapi/tickers/renames$",
                                 r"^/api/brapi/tickers/coverage$", r"^/api/brapi/stocks/quote$",
                                 r"^/api/brapi/stocks/historical$", r"^/api/brapi/stocks/dividends$")},
    r"^/api/brapi/tickers/check$": lambda q, g: _brapi_typed(q, g) and bool(str(q.get("tickers") or q.get("symbols") or "").strip()),
    # brapi v2 funds (funds2.portfolio_public): public with explicit tickers / CNPJs / positions, personal on the LEDGER
    **{rf"^/api/fundsv2/{p}$": (lambda q, g: _funds2_public(q)) for p in (
        "holdings", "exposure", "holders", "crowding", "crowding/timeline", "holdings/history", "indexes/composition",
        "screener", "list", "indicators", "nav/history", "dividends", "profile", "portfolio", "fiagro/reports",
        "fiagro/portfolio", "fidc/reports", "fidc/portfolio", "fip/reports")},
}

# Refusal text for a PUBLIC_WHEN route whose predicate failed, when the default one does not fit.
PUBLIC_WHEN_REASON = {
    r"^/api/newsread/top$": "newsread/top com 'tickers' restringe a uma lista escolhida pelo usuário (dado pessoal): use sem tickers",
    r"^/api/ntrd$": ("NTRD com 'tickers' restringe as tendências a uma lista do W do usuário (dados pessoais, desativado em "
                     "ASK → Ajustes): use /api/ntrd sem tickers (feed inteiro) ou /api/ntrd/<TICKER>"),
    r"^/api/econ/wma$": ("WMA US.SPEND lê o índice diário do PersonalBB Second Measure, feito dos feeds de painel que o "
                         "usuário importou (dados licenciados, desativado em ASK → Ajustes): use os outros conjuntos"),
    r"^/api/nsig$": ("NSIG com 'tickers' restringe o ranking a uma lista do W do usuário (dados pessoais, desativado em "
                     "ASK → Ajustes): use /api/nsig sem tickers (feed inteiro) ou /api/nsig/<TICKER>"),
    r"^/api/gdelt/signals$": ("GDELT signals com 'tickers' consulta uma lista de acompanhamento do usuário (dados pessoais, "
                              "desativado em ASK → Ajustes): omita tickers para temas públicos ou use /api/gdelt/timeline"),
    r"^/api/attn/rank$": ("ATTN rank com 'tickers' consulta uma lista de acompanhamento do usuário (dados pessoais, "
                          "desativado em ASK → Ajustes): omita tickers para a cesta padrão ou use /api/attn/<TICKER>"),
    r"^/api/obt/([A-Za-z0-9.\-]+)$": ("vol=iv num ativo da B3 usa as séries de IV gravadas pelo HIVG (dados pessoais do "
                                      "usuário, desativado em ASK → Ajustes): use vol=hv, ou TICKER.US nos EUA"),
    r"^/api/ffld/([A-Za-z0-9.\-]+)$": ("cases=1 usa os casos DCF salvos pelo usuário (dados pessoais, desativado em "
                                       "ASK → Ajustes): omita cases para o football field só com dados públicos"),
    r"^/api/xscr$": ("XSCR com 'tickers' restringe a triagem a uma lista do usuário (dados pessoais, desativado em "
                     "ASK → Ajustes): use /api/xscr sem tickers (todas as empresas dos frames da SEC)"),
    r"^/api/monitor$": ("formulas= calcula as colunas de fórmula salvas pelo usuário no W (dados pessoais, desativado "
                        "em ASK → Ajustes): omita formulas para as linhas do monitor só com dados públicos"),
}

# Queries that turn a readable route into a job with side effects (paid upstream calls, writes): refused always.
SIDE_EFFECT_WHEN = {
    # ILBE BR: each call downloads up to 8 missing B3 swap files
    r"^/api/ilbe$": lambda q, g: str(q.get("region") or "").strip().upper() == "BR",
    # FII as REIT: refresh=1 re-downloads the brapi list and CVM files; fill=1 makes up to 6 paid brapi calls
    **{p: (lambda q, g: str(q.get("refresh") or "").strip() not in ("", "0"))
       for p in (r"^/api/fiireit/classes$", r"^/api/fiireit/universe$", r"^/api/fiireit/([A-Za-z]{4}\d{2}[A-Za-z]?)$",
                 r"^/api/reitus/universe$", r"^/api/reitus/([A-Za-z0-9.\-]{1,10})$")},
    **{p: (lambda q, g: any(str(q.get(k) or "").strip() not in ("", "0") for k in ("refresh", "fill")))
       for p in (r"^/api/fiireit/sectors$", r"^/api/fiireit/spread$")},
    # LTEC: refresh=1 forces a new scan job (up to 100 price downloads)
    r"^/api/chartpat/scan$": lambda q, g: str(q.get("refresh") or "").strip() not in ("", "0"),
    # NTRD: poll=1 starts the StockTwits poller; refresh=1 forces upstream calls
    r"^/api/ntrd$": lambda q, g: str(q.get("poll") or "").strip() not in ("", "0") or str(q.get("refresh") or "").strip() not in ("", "0"),
    # AIOD: refresh=1 rebuilds the summary past its 5-minute cache
    r"^/api/aiod/([A-Za-z0-9.\-]+)$": lambda q, g: str(q.get("refresh") or "").strip() not in ("", "0"),
    r"^/api/chart/hist/([A-Za-z0-9._^=:%\-]+)$": lambda q, g: _chart_side_effect(q, g),
    # SPLC: refresh=1 rebuilds every layer past its caches (EDGAR search, up to 24 filers' XBRL, 13D/G, FRE, TradingView)
    r"^/api/splc/([A-Za-z0-9.\-]+)$": lambda q, g: str(q.get("refresh") or "").strip() not in ("", "0"),
    # DS / DOCV: AI reports are never-class (reports=1 lists them, report:<id> reads one)
    r"^/api/docsearch$": lambda q, g: str(q.get("reports") or "").strip() not in ("", "0"),
    r"^/api/doc/text$": lambda q, g: str(q.get("url") or "").startswith("report:"),
    r"^/api/docsearch/excerpts$": lambda q, g: str(q.get("url") or "").startswith("report:"),
    r"^/api/docsearch/facts$": lambda q, g: str(q.get("url") or "").startswith("report:"),
    # ALOC: refresh=1 asks the price path for every unpriced position of the model before valuing it
    r"^/api/alloc/(\d+)$": lambda q, g: str(q.get("refresh") or "").strip() not in ("", "0"),
    r"^/api/hivg/([A-Za-z0-9._^=\-]+)$": lambda q, g: str(q.get("snapshot") or "").strip() not in ("", "0"),
    # mode=market prices every roll with real B3 premiums: up to ~500 paid brapi Pro calls per run (mode=model is free)
    r"^/api/obt/([A-Za-z0-9.\-]+)$": lambda q, g: (q.get("mode") or "model").lower() == "market",
    # SCORE: refresh rebuilds up to 12 DFP scans; variant=z on a B3 ticker downloads CVM FCA/FRE zips per year
    # (pitshares) and asks brapi for each class's price history (can be paid)
    r"^/api/fscore/([A-Za-z0-9.\-]+)$": lambda q, g: _fscore_side_effect(q, g),
    # OPTA: refresh=1 skips brapi's caches (2 requests per expiry, up to 12 expiries)
    r"^/api/opta/([A-Za-z0-9.]+)$": lambda q, g: str(q.get("refresh") or "").strip() not in ("", "0"),
    # FFLD: refresh=1 forces the DCF/WACC rebuild and the comps' brapi Pro quotes past their caches
    r"^/api/ffld/([A-Za-z0-9.\-]+)$": lambda q, g: str(q.get("refresh") or "").strip() not in ("", "0"),
    # OSTR/ERNM (W3-2): refresh=1 skips brapi's caches through optagg.load (paid requests)
    r"^/api/ostr/([A-Za-z0-9.\-]+)$": lambda q, g: str(q.get("refresh") or "").strip() not in ("", "0"),
    r"^/api/ernm/([A-Za-z0-9.\-]+)$": lambda q, g: str(q.get("refresh") or "").strip() not in ("", "0"),
    # EEG: refresh=1 forces Yahoo consensus fetches past the cache (up to 11 with compare=sector)
    r"^/api/eeg/([A-Za-z0-9.\-]+)$": lambda q, g: str(q.get("refresh") or "").strip() not in ("", "0"),
    # EE: refresh=1 forces the Yahoo consensus fetch past the cache (/comps: up to 11)
    r"^/api/ee/([A-Za-z0-9.\-]+)$": lambda q, g: str(q.get("refresh") or "").strip() not in ("", "0"),
    r"^/api/ee/([A-Za-z0-9.\-]+)/comps$": lambda q, g: str(q.get("refresh") or "").strip() not in ("", "0"),
    # ANR: refresh=1 forces Yahoo consensus fetches past the cache (the list form: up to 60)
    r"^/api/analyst/([A-Za-z0-9.\-]+)$": lambda q, g: str(q.get("refresh") or "").strip() not in ("", "0"),
    # PLUTO: refresh=1 rebuilds every input of the universe; THEMIS: refresh=1 rebuilds SCORE too (up to 12 DFP scans)
    r"^/api/qrank$": lambda q, g: str(q.get("refresh") or "").strip() not in ("", "0"),
    # GAIA: refresh=1 re-runs PLUTO's full loader (prices, CVM DFP, consensus)
    r"^/api/primer/([a-z0-9\-]+)$": lambda q, g: str(q.get("refresh") or "").strip() not in ("", "0"),
    # KRNS tone: backfill=1 starts the download of the bank's old statements into krns_reading (a job, not a read)
    r"^/api/krns/tone$": lambda q, g: str(q.get("backfill") or "").strip() not in ("", "0"),
    # FEDS / BECO: backfill=1 starts the background download of the window's Fed documents (a job, not a read)
    r"^/api/econ/fedsent$": lambda q, g: str(q.get("backfill") or "").strip() not in ("", "0"),
    r"^/api/econ/beco$": lambda q, g: str(q.get("backfill") or "").strip() not in ("", "0"),
    r"^/api/forensic/([A-Za-z0-9.\-]+)$": lambda q, g: _forensic_side_effect(q),
    r"^/api/analyst$": lambda q, g: str(q.get("refresh") or "").strip() not in ("", "0"),
    # DCFMC (W5-1): refresh=1 is passed to dcf.calc (DCF/WACC rebuild past the caches)
    r"^/api/dcfmc/([A-Za-z0-9.\-]+)$": lambda q, g: str(q.get("refresh") or "").strip() not in ("", "0"),
    # XSCR (W5-2): refresh=1 re-downloads every SEC frame of the query (1–5 MB each)
    r"^/api/xscr$": lambda q, g: str(q.get("refresh") or "").strip() not in ("", "0"),
    # REGS: refresh=1 starts a background poll of every enabled regulatory feed not polled in the last 15 minutes
    r"^/api/regs/items$": lambda q, g: str(q.get("refresh") or "").strip() not in ("", "0"),
    # BRDTH: refresh=1 rebuilds the breadth panel past its caches (upstream price requests for the whole universe)
    r"^/api/breadth$": lambda q, g: str(q.get("refresh") or "").strip() not in ("", "0"),
    # NSE: refresh=1 forces a reindex (reads every cached source, writes the index)
    r"^/api/nse/stats$": lambda q, g: str(q.get("refresh") or "").strip() not in ("", "0"),
    # DG-5: refresh=1 bypasses caches on GDELT (5s paced), Deribit and Wikimedia
    r"^/api/gdelt/timeline$": lambda q, g: str(q.get("refresh") or "").strip() not in ("", "0"),
    r"^/api/gdelt/articles$": lambda q, g: str(q.get("refresh") or "").strip() not in ("", "0"),
    r"^/api/gdelt/signals$": lambda q, g: str(q.get("refresh") or "").strip() not in ("", "0"),
    r"^/api/deribit/overview/([A-Za-z0-9.\-]+)$": lambda q, g: str(q.get("refresh") or "").strip() not in ("", "0"),
    r"^/api/deribit/chain/([A-Za-z0-9.\-]+)$": lambda q, g: str(q.get("refresh") or "").strip() not in ("", "0"),
    r"^/api/deribit/ivs/([A-Za-z0-9.\-]+)$": lambda q, g: str(q.get("refresh") or "").strip() not in ("", "0"),
    r"^/api/attn/rank$": lambda q, g: str(q.get("refresh") or "").strip() not in ("", "0"),
    r"^/api/attn/([A-Za-z0-9._^=\-]+)$": lambda q, g: str(q.get("refresh") or "").strip() not in ("", "0"),
}

# Saved CIX custom indices are personal, but any market route reads one by name: NAME.CIX (markets.route) or
# CIX:NAME (SERIES, sources/cix.py). Without the user's permission a request naming one is refused, whatever the
# route, and results are cleaned of rows that name one (e.g. ECON search lists the saved indices).
_CIX_REF = re.compile(r"\.CIX(?![A-Z0-9])|(?<![A-Z0-9])CIX\s*:")  # on upper-cased text, as markets.route reads it
_CIX_ID = re.compile(r"[A-Z0-9_\-]\.CIX(?![A-Z0-9])|(?<![A-Z0-9])CIX\s*:\s*[A-Z0-9_\-]", re.I)  # a concrete id


def references_custom_index(*values) -> bool:
    """True when any value names a CIX custom index, also after up to two more rounds of percent-decoding (some
    handlers decode their argument again)."""
    for v in values:
        s = str(v if v is not None else "")
        for _ in range(3):
            if _CIX_REF.search(s.upper()):
                return True
            u = urllib.parse.unquote(s)
            if u == s:
                break
            s = u
    return False


def mentions_custom_index(text) -> bool:
    """True when stored or returned text carries a concrete CIX id (NAME.CIX, CIX:NAME; not the CIX:<NOME> hint)."""
    return bool(_CIX_ID.search(str(text or "")))


_CIX_REASON = "índices customizados (CIX) são dados pessoais do usuário: desativado em ASK → Ajustes"

_ROUTE_CLASS: dict[str, str] = {p: c for routes in ROUTES.values() for p, c in routes.items()}


def route_class(pattern: str) -> str | None:
    """The class of a registered GET pattern, or None when it is not classified."""
    return _ROUTE_CLASS.get(pattern)


_PERSONAL_REASON = ("dados pessoais do usuário (carteira, casos salvos, estratégias, alertas…): "
                    "desativado em ASK → Ajustes")


def route_reason(pattern: str, q: dict, allow_personal: bool, groups: tuple = ()) -> str | None:
    """None when ASK may call the route with this query and these path groups, else the reason it may not."""
    cls = _ROUTE_CLASS.get(pattern)
    if cls is None:
        return "rota sem classificação de privacidade: bloqueada para a IA (ai_exposure.ROUTES)"
    if cls == NEVER:
        return "rota não disponível para a IA"
    if pattern in SIDE_EFFECT_WHEN and SIDE_EFFECT_WHEN[pattern](q, groups):
        return ("esta consulta dispara uma tarefa com efeito colateral (chamada paga ou gravação): "
                "não disponível para a IA")
    if not allow_personal and references_custom_index(*groups, *q.keys(), *q.values()):
        return _CIX_REASON
    if cls == PERSONAL and not allow_personal:
        if pattern in PUBLIC_WHEN and PUBLIC_WHEN[pattern](q, groups):
            return None
        if pattern in PUBLIC_WHEN_REASON:
            return PUBLIC_WHEN_REASON[pattern]
        if pattern in PUBLIC_WHEN:
            return ("com estes parâmetros (ex.: sem 'tickers' explícitos; no HIVG, um ativo da B3, que entra na "
                    "lista de acompanhamento — EUA: use TICKER.US) esta rota usa dados pessoais do usuário "
                    "(desativado em ASK → Ajustes)")
        return _PERSONAL_REASON
    return None


def listed(pattern: str, allow_personal: bool) -> bool:
    """Whether the route goes into the API catalogue shown to the model."""
    cls = _ROUTE_CLASS.get(pattern)
    return cls == PUBLIC or (cls == PERSONAL and (allow_personal or pattern in PUBLIC_WHEN))


# Public routes whose result carries a personal mark: {pattern: fn(result, path groups) -> result without it}, applied
# when the user has not allowed personal data.

def _drop_watched_flag(out, g=()):
    """AIR: each aircraft says whether it is on the user's watch list (air_watch)."""
    if isinstance(out, dict) and isinstance(out.get("aircraft"), list):
        out = {**out, "aircraft": [{k: v for k, v in a.items() if k != "watched"} if isinstance(a, dict) else a
                                   for a in out["aircraft"]]}
    return out


def _drop_watch_list(out, g=()):
    """HIVG: the B3 poller state lists the watched underlyings (ivhist_watch)."""
    if isinstance(out, dict) and isinstance(out.get("poller"), dict):
        out = {**out, "poller": {k: v for k, v in out["poller"].items() if k != "watched"}}
    return out


_VCON_B3_NOTE = ("IV da B3 (séries gravadas pelo HIVG) omitida: dados pessoais do usuário, desativado em "
                 "ASK → Ajustes")


def _drop_b3_iv(out, g=()):
    """VCON: on the B3 path (volcones.implied_points: markets.route() is None, no '^') the implied point and its notes
    come from HIVG's local snapshots, which exist only for watched underlyings — a watched and an unwatched name must
    look alike. Only the public Cboe points are kept (allow-list: a new source is dropped too), the notes and IV
    errors are replaced by one fixed note."""
    if not isinstance(out, dict):
        return out
    from . import markets
    t = str(g[0] if g else out.get("ticker") or "").upper()
    if markets.route(t) is not None or t.startswith("^"):
        return out
    implied = out.get("implied") if isinstance(out.get("implied"), list) else []
    return {**out, "implied": [p for p in implied if isinstance(p, dict) and p.get("source") == "Cboe"],
            "implied_notes": [_VCON_B3_NOTE],
            "errors": [e for e in (out.get("errors") or []) if not str(e).startswith("IV")]}


def _drop_local_path(out, groups=()):
    """A strategy's absolute file path names the Windows user folder: the model gets the code, not where it lives."""
    return {k: v for k, v in out.items() if k != "path"} if isinstance(out, dict) else out


def _drop_nse_personal(out, g=()):
    """NSE (search and stats): "personal" holds the personal partition — hits / counts of the user's ALRT log and
    fetched documents. The public part is computed apart from it, so dropping the key leaves no trace. (Without the
    user's permission the handler is not even asked for it: STRIP_UNLESS_PERSONAL.)"""
    if not isinstance(out, dict):
        return out
    out = {k: v for k, v in out.items() if k != "personal"}
    if isinstance(out.get("stats"), dict) and "personal" in out["stats"]:
        out["stats"] = {k: v for k, v in out["stats"].items() if k != "personal"}
    return out


_DOC_HISTORY = ("fetched_at", "checked_at", "first_sha256", "changed")


def _drop_user_estimates(out, g=()):
    """EM: the figure's estimates the user recorded in EST (user-written) travel beside the filed matrix."""
    if isinstance(out, dict):
        out = {k: v for k, v in out.items() if k not in ("estimates", "estimates_fwd")}
    return out


def _drop_doc_history(out, g=()):
    """DOC: the viewer's stamp says when the user first fetched the document and whether it changed since — reading
    history. The model keeps what identifies the document (url, source, sha256, kind, size)."""
    return {k: v for k, v in out.items() if k not in _DOC_HISTORY} if isinstance(out, dict) else out


def _drop_doc_text_history(out, g=()):
    """DOCV text: the same stamp as DOC travels inside it."""
    if isinstance(out, dict) and isinstance(out.get("stamp"), dict):
        out = {**out, "fetched_at": None, "stamp": {k: v for k, v in out["stamp"].items() if k not in _DOC_HISTORY}}
    return out


def _drop_docsearch_personal(out, g=()):
    """DS: items from the user's opened documents / ALRT log (personal=1) and their status rows."""
    if isinstance(out, dict) and isinstance(out.get("items"), list):
        out = {**out, "items": [i for i in out["items"] if not (isinstance(i, dict) and i.get("personal"))],
               "status": [s for s in out.get("status") or [] if not (isinstance(s, dict) and s.get("id") in ("doc", "rep"))]}
    return out


def _drop_ipe_ai_readings(out, g=()):
    """RATG / TRNS: each filing carries the user's cached AI reading of it (when it was run, the model, the fields)."""
    if isinstance(out, dict) and isinstance(out.get("items"), list):
        out = {**out, "items": [{**i, "ai": None} if isinstance(i, dict) and "ai" in i else i for i in out["items"]]}
    if isinstance(out, dict) and isinstance(out.get("items"), list):  # RATG: the layout parse the user ran (DG-7)
        out = {**out, "items": [{**i, "pdf": None} if isinstance(i, dict) and "pdf" in i else i for i in out["items"]]}
    return out


def _drop_ddis_parses(out, g=()):
    """DDIS: each filing carries the user's cached parse of it (when it was run, what it found)."""
    if isinstance(out, dict) and isinstance(out.get("items"), list):
        out = {**out, "items": [{**i, "ddis": None} if isinstance(i, dict) and "ddis" in i else i for i in out["items"]]}
    return out


_NEWS_SOURCE_STATE = ("enabled", "last_ok", "last_error", "last_count", "last_polled_at")


def _drop_news_source_state(out, g=()):
    """NEWS (BR feed): each source's on/off toggle and poll state come from news_source_state (the user's choices),
    and "publishers" lists only the enabled outlets. The model gets the catalogue without them: every source, and
    every publisher of the catalogue."""
    if not (isinstance(out, dict) and isinstance(out.get("sources"), list)):
        return out
    sources = [{k: v for k, v in s.items() if k not in _NEWS_SOURCE_STATE} if isinstance(s, dict) else s
               for s in out["sources"]]
    res = {**out, "sources": sources}
    if "publishers" in out:
        res["publishers"] = sorted({s["publisher"] for s in sources if isinstance(s, dict) and s.get("publisher")})
    return res


def _drop_datawire_personal(out, g=()):
    """FIRS / Data Wire: stories generated because the user opened a security outside the public universe (scope personal)."""
    if isinstance(out, dict) and isinstance(out.get("items"), list):
        out = {**out, "items": [i for i in out["items"] if not (isinstance(i, dict) and i.get("scope") == "personal")]}
    return out


def _drop_aiod_ai_notes(out, g=()):
    """AIOD: the AI paragraphs the user ran on this security (text, model, cost, when) come from the personal 'aiod' kv."""
    if isinstance(out, dict) and "ai_note" in out:
        out = {**out, "ai_note": {"pt": None, "en": None}}
    return out


def _drop_regs_doc_history(out, g=()):
    """REGS doc: when the user's copy of the official text was fetched is reading history."""
    return {**out, "fetched_at": None} if isinstance(out, dict) else out


def _drop_altd_personal(out, g=()):
    """ALTD: rows the user typed (manual KPIs / consensus, manual: true), the user's own mapping (custom_mapping) and
    every value an imported feed gave (feed_* rows, a KPI table or headline on a feed metric, smf: sources). Inside a
    history-free call the handlers already read only the curated mapping and public rows; this is the backstop.
    Imported lazily (altd imports the whole ALTD stack)."""
    from . import altd
    return altd.redact_public(out, g)


REDACT = {
    r"^/api/datawire$": _drop_datawire_personal,
    r"^/api/aiod/([A-Za-z0-9.\-]+)$": _drop_aiod_ai_notes,
    r"^/api/firs$": _drop_datawire_personal,
    r"^/api/air/aircraft$": _drop_watched_flag,
    r"^/api/algo/strategy$": _drop_local_path,
    r"^/api/hivg/([A-Za-z0-9._^=\-]+)$": _drop_watch_list,
    r"^/api/vcon/([A-Za-z0-9._^=\-]+)$": _drop_b3_iv,
    r"^/api/nse$": _drop_nse_personal,
    r"^/api/nse/stats$": _drop_nse_personal,
    r"^/api/news$": _drop_news_source_state,
    r"^/api/news/market$": _drop_news_source_state,
    r"^/api/doc$": _drop_doc_history,
    r"^/api/doc/text$": _drop_doc_text_history,
    r"^/api/docsearch$": _drop_docsearch_personal,
    r"^/api/ratg/([A-Za-z0-9.\-]+)$": _drop_ipe_ai_readings,
    r"^/api/trns/([A-Za-z0-9.\-]+)$": _drop_ipe_ai_readings,
    r"^/api/em/([A-Za-z0-9._\-]+)$": _drop_user_estimates,
    r"^/api/ddis/([A-Za-z0-9.\-]+)$": _drop_ddis_parses,
    r"^/api/regs/doc/([0-9a-f]{20})$": _drop_regs_doc_history,
    r"^/api/altd/catalog$": _drop_altd_personal,
    r"^/api/altd/([A-Za-z0-9._%\-]+)$": _drop_altd_personal,
    r"^/api/altd/([A-Za-z0-9._%\-]+)/kpi$": _drop_altd_personal,
    r"^/api/altd/([A-Za-z0-9._%\-]+)/qtd$": _drop_altd_personal,
    r"^/api/altd/([A-Za-z0-9._%\-]+)/trend$": _drop_altd_personal,
    r"^/api/altd/([A-Za-z0-9._%\-]+)/inflection$": _drop_altd_personal,
}

# Query parameters with which a public route adds the user's own data to its answer: removed from the query before
# the handler runs unless the user allowed personal data (so no personal query runs at all — not even its timing).
STRIP_UNLESS_PERSONAL = {
    # CHART intraday: stored=1 extends the source's bars with the local store (TSSTORE), which holds only the
    # securities the user follows
    r"^/api/bars/([A-Za-z0-9._^=\-]+)$": ("stored",),
    r"^/api/nse$": ("personal",),
    r"^/api/nse/stats$": ("personal",),
    r"^/api/docsearch$": ("personal",),
    # REGS: sub=<id> filters the archive by one of the user's saved subscriptions
    r"^/api/regs/items$": ("sub",),
}


# A call made for the model (ASK, the MCP bridge) without the user's permission is "history-free": what it reads must
# not depend on, nor add to, what the user read — the document viewer's cache and stamps (docviewer.fetch), ERN's
# calendar parse cache and the AI extractions the user ran (events.read_calendar). ai.api_get sets it around the
# handler; it is a context variable, so it reaches nothing else (the UI's requests never set it) and a handler's
# thread pool passes it on only by copying the context (events._calendars does).
_HISTORY_FREE: contextvars.ContextVar[bool] = contextvars.ContextVar("pbb_history_free", default=False)


def history_free() -> bool:
    """True inside a model call without the user's permission (see _HISTORY_FREE)."""
    return _HISTORY_FREE.get()


@contextlib.contextmanager
def model_call(allow_personal: bool):
    """The scope of one handler run for the model: history-free unless the user allowed personal data."""
    token = _HISTORY_FREE.set(not allow_personal)
    try:
        yield
    finally:
        _HISTORY_FREE.reset(token)


def strip_query(pattern: str, q: dict, allow_personal: bool) -> dict:
    """The query the handler gets: without the STRIP_UNLESS_PERSONAL parameters unless the user allowed personal
    data."""
    drop = STRIP_UNLESS_PERSONAL.get(pattern)
    if allow_personal or not drop:
        return q
    return {k: v for k, v in q.items() if k not in drop}


def _json(x) -> str:
    import json
    return json.dumps(x, ensure_ascii=False, default=str)


def _drop_custom_index_rows(x):
    if isinstance(x, list):
        return [_drop_custom_index_rows(v) for v in x if not mentions_custom_index(_json(v))]
    if isinstance(x, dict):
        return {k: _drop_custom_index_rows(v) for k, v in x.items()}
    return x


def redact(pattern: str, out, allow_personal: bool, groups: tuple = ()):
    """The handler's result as the model may see it. Without the user's permission: the route's REDACT step (given
    the path groups the handler got), then list rows naming a CIX custom index are dropped; a CIX id still left
    anywhere refuses the whole result."""
    if allow_personal:
        return out
    if pattern in REDACT:
        out = REDACT[pattern](out, groups)
    if mentions_custom_index(_json(out)):
        out = _drop_custom_index_rows(out)
        if mentions_custom_index(_json(out)):
            raise PermissionError(_CIX_REASON)
    return out


_PCT_LEFT = re.compile(r"%[0-9A-Fa-f]{2}")
_BAD_CHARS = re.compile(r"[\x00-\x20\x7f\\?#]")


def normalize(raw: str) -> tuple[str, dict]:
    """(path, query) of a local API path the model asked for, decoded and canonical, or ValueError.

    The path is percent-decoded once; an escape still left after that (double encoding), whitespace, control
    characters, backslashes, '?' or '#' inside the path and '.' / '..' segments are refused; empty segments ('//',
    a trailing '/') are dropped. The query string is parsed separately and never becomes part of the path."""
    s = str(raw or "").strip()
    u = urllib.parse.urlsplit(s)
    if u.scheme or u.netloc or not u.path.startswith("/"):
        raise ValueError("use um caminho local começando com /api/ / use a local path starting with /api/")
    try:
        path = urllib.parse.unquote(u.path, errors="strict")
    except UnicodeDecodeError:
        raise ValueError("caminho com codificação inválida / path with invalid encoding") from None
    if _PCT_LEFT.search(path):
        raise ValueError("caminho com codificação dupla não é aceito / double-encoded path is not accepted")
    if _BAD_CHARS.search(path):
        raise ValueError("caminho com caracteres não aceitos (espaço, controle, '\\', '?' ou '#') / path with unaccepted characters (space, control, '\\', '?' or '#')")
    parts = [x for x in path.split("/") if x]
    if any(x in (".", "..") for x in parts):
        raise ValueError("segmentos '.' e '..' não são aceitos no caminho / segments '.' and '..' are not accepted in the path")
    path = "/" + "/".join(parts)
    if not path.lower().startswith("/api/"):  # '/API/…' is refused later by the class of what it would match
        raise ValueError("use um caminho local começando com /api/ / use a local path starting with /api/")
    return path, dict(urllib.parse.parse_qsl(u.query))


def resolve(path: str, routes: list) -> tuple[str, object, tuple] | None:
    """(pattern, handler, groups) of the route the HTTP dispatcher would run for a normalised path: the first
    pattern in ROUTES_GET order that matches."""
    for pattern, fn in routes:
        m = re.match(pattern, path)
        if m:
            return pattern, fn, m.groups()
    return None


def resolve_any_case(path: str, routes: list) -> str | None:
    """The first pattern that matches the path ignoring case: used only to refuse, never to run."""
    for pattern, _ in routes:
        if re.match(pattern, path, re.IGNORECASE):
            return pattern
    return None


# ------------------------------------------------------------------ sqlite tables

# Every table a worker module creates in the state database (plus SQLite's own), by class.
TABLES: dict[str, str] = {
    # store.py — public market data and the user's ledger
    "security": PUBLIC, "company": PUBLIC, "fundamental_fact": PUBLIC, "fact_loaded": PUBLIC, "price_bar": PUBLIC,
    "macro_obs": PUBLIC, "screen_metric": PUBLIC,
    "ledger_txn": PERSONAL,
    "kv": NEVER,  # QL reads it only through the filtered kv_public copy (below, and KV)
    "kv_public": PUBLIC,  # ql.py's TEMP copy of kv, filtered by key class (KV) and credential patterns
    "kv_access": NEVER,  # kvcache.py: cache access times (maintenance)
    "schema_capability": NEVER,  # store.py: schema compatibility record (schema.py, C11)
    # the assistant's own usage log and conversations (ai.OWN_TABLES)
    "ai_usage": NEVER, "ai_conv": NEVER,
    "ai_workflow": NEVER,  # aiworkflows.py: the user's saved ASK workflows (user-written; ASK never reads them via QL)
    "ai_panel": NEVER, "ai_panel_version": NEVER,  # aipanels.py (AF-3): the user's saved AI panels and their versions
    "ai_memory": NEVER,  # aimemory.py (AF-5.1): the user's ASK memory notes (sent only as the prompt's memory block)
    "ai_report": NEVER,  # aireports.py (AF-5.2): the user's research reports (model output kept in a library)
    "hermes_brief": NEVER,  # hermes.py: the briefs delivered to the inbox (settings-driven job output, like ai_inbox)
    "ai_debate": NEVER,  # debate.py (ATHENA): the user's stored debates (model output), like ai_report
    "ai_inbox": NEVER, "ai_schedule": NEVER,  # aiwatch.py (AF-5.4): watcher inbox (model output) and the user's schedules
    "monitor_formula": PERSONAL,  # aicolumns.py (AF-5.3): the user's saved W formula columns (definitions)
    "ai_reservation": NEVER,  # aibudget.py (C14): cost reservations of the model calls (the spend ledger's other half)
    "ai_task_event": NEVER,  # aitrace.py (PBB-01): local task telemetry events (sanitised, never for ASK)
    # routines.py: the user's command routines and their run log (side-effect automation: never for ASK)
    "routine": NEVER, "routine_run": NEVER,
    "news_ai": PUBLIC,  # aidocs.py: cached AI briefs of public news
    # user-authored or derived from the user's data
    "snapshot": PERSONAL, "salt_rule": PERSONAL, "salt_trigger": PERSONAL, "alert_watch": PERSONAL,
    "alert_item": PERSONAL, "air_watch": PERSONAL, "air_track": PERSONAL, "chart_drawing": PERSONAL,
    # RMS research store (rms.py): documents, versions, attachments, comments, fields and their history, KPIs,
    # saved searches, and the FTS5 index of the documents with its shadow tables
    "rms_doc": PERSONAL, "rms_doc_ticker": PERSONAL, "rms_doc_version": PERSONAL, "rms_attachment": PERSONAL,
    "rms_comment": PERSONAL, "rms_field_def": PERSONAL, "rms_field_value": PERSONAL, "rms_kpi": PERSONAL,
    "rms_search": PERSONAL, "rms_fts": PERSONAL, "rms_fts_data": PERSONAL, "rms_fts_idx": PERSONAL,
    "rms_fts_content": PERSONAL, "rms_fts_docsize": PERSONAL, "rms_fts_config": PERSONAL,
    # ALOC model portfolios (allocation.py): models, sleeves, members, position tags, target history
    "alloc_model": PERSONAL, "alloc_sleeve": PERSONAL, "alloc_member": PERSONAL, "alloc_tag": PERSONAL,
    "alloc_target_log": PERSONAL,
    "rms_quant_snap": PERSONAL,  # usquant.py: quant-score snapshots of the user's peer groups / universes (1M change)
    "thesis": PERSONAL, "thesis_review": PERSONAL, "decision": PERSONAL, "dcf_case": PERSONAL, "plan_case": PERSONAL, "cix_def": PERSONAL,
    "opt_task": PERSONAL,  # optask.py: POPT saved optimization tasks (goals, universes, constraints)
    "paper_order": PERSONAL, "ivhist_watch": PERSONAL, "news_source_state": PERSONAL,
    "bi_feed_state": PERSONAL,  # bi_feed.py: the user's on/off switch of each research feed and its poll state
    "bi_item": PUBLIC,          # bi_feed.py: public research items (title, link, lead)
    "news_item_image": PUBLIC,  # newsfeed.py: the picture URL the feed gave for a public news item
    "ivhist_b3": PERSONAL,  # B3 IV snapshots exist only for the watched underlyings: its tickers are the watch list
    # public data caches
    "algo_cvm_fact": PUBLIC, "algo_cvm_loaded": PUBLIC, "anbima_deb": PUBLIC, "bdi_raw": PUBLIC,
    "brapi_fii_data": PUBLIC, "brapi_fii_list": PUBLIC, "brapi_fund_data": PUBLIC, "brapi_fund_list": PUBLIC,
    "brapi_funds2_cache": PUBLIC,  # public queries only: exposure answers (the user's positions) are never written
    "brapi_fut_bar": PUBLIC, "brapi_fut_snapshot": PUBLIC, "brapi_insider": PUBLIC, "brapi_opt_capture": PUBLIC,
    "brapi_opt_hist": PUBLIC, "brapi_opt_raw": PUBLIC, "brapi_pro_list": PUBLIC, "brapi_pro_quote": PUBLIC,
    "brapi_v2_stock": PUBLIC, "brapi_v2_doc": PUBLIC,  # company.py / brapi_stocks: public brapi v2 company data
    "brapi_td_fetch": PUBLIC, "brapi_td_price": PUBLIC, "brapi_td_title": PUBLIC,
    "brapi_bar_raw": PUBLIC,  # sources/brapi.py: as-traded daily prices of brapi v2 includeRaw, next to price_bar
    # brapitickers.py: public answers, but keyed by the tickers the LEDGER check looked up (the held codes)
    "brapi_ticker_cache": PERSONAL,
    "brapi_opt_hist_usage": NEVER,  # request budget bookkeeping
    "cvmf_cda_agg": PUBLIC, "cvmf_cda_fund": PUBLIC, "cvmf_cda_pos": PUBLIC, "cvmf_fii": PUBLIC, "cvmf_flow": PUBLIC,
    "cvmf_loaded": PUBLIC, "cvmf_reg": PUBLIC,
    "estimate": PUBLIC, "lending_open": PUBLIC, "lending_rate": PUBLIC,
    "mna_doc": PUBLIC, "mna_filing": PUBLIC, "news_item": PUBLIC,
    "nse_doc": PUBLIC, "nse_fts": PUBLIC,
    "nse_fts_data": PUBLIC, "nse_fts_idx": PUBLIC, "nse_fts_content": PUBLIC, "nse_fts_docsize": PUBLIC,
    "nse_fts_config": PUBLIC,
    # NSE's personal partition: the ALRT log indexed for the NSE panel (its tickers are the watch list)
    "nse_pdoc": PERSONAL, "nse_pfts": PERSONAL, "nse_pfts_data": PERSONAL, "nse_pfts_idx": PERSONAL,
    "nse_pfts_docsize": PERSONAL, "nse_pfts_config": PERSONAL,
    "nse_state": NEVER,  # index bookkeeping (one row per indexed source file): maintenance
    "pit_company": PUBLIC, "pit_fund": PUBLIC, "pit_listing": PUBLIC, "pit_loaded": PUBLIC, "pit_shares": PUBLIC,
    "tiingo_extra": PUBLIC, "us_security": PUBLIC, "vintage_capture": PUBLIC, "vintage_obs": PUBLIC,
    "datawire_story": PERSONAL,  # FIRS Data Wire: public-data stories, but rows of securities the user opened are scope personal
    "datawire_state": NEVER,  # Data Wire generators' run state (maintenance)
    "brief_edition": PERSONAL,  # BRIEF: stored editions (user-chosen sections/regions, optional watch-list earnings)
    "social_msg": PUBLIC, "social_mention": PUBLIC, "social_poll": PUBLIC,  # socialfeed: public-universe StockTwits labels (no bodies/users) + ApeWisdom counts
    "surprise_release": PUBLIC, "surprise_consensus": PUBLIC,  # SURP: public calendars' consensus captured over time
    "sentiment_item": PUBLIC, "sentiment_tag": PUBLIC,  # sentiment.py (PHEME): lexicon scores of public headlines and their ticker tags
    "krns_reading": PUBLIC,  # krnsx.py: lexicon scores of public central-bank texts (Fed, ECB, Copom) kept over time
    "regs_item": PUBLIC,          # regs.py: public regulatory items (title, link, lead, dates, official abstracts)
    "regs_feed_state": PERSONAL,  # regs.py: the user's on/off switch of each regulatory feed and its poll state
    "regs_sub": PERSONAL,         # regs.py: the user's saved REGS subscriptions
    # ALTD (docs/altd.md section 10): 8-K KPIs read for the tickers the user opened plus the user's manual entries
    # (altd_truth.py), consensus snapshots of the followed tickers, and the daily captures whose universe includes
    # the user's own mappings (altd_capture.py)
    "altd_kpi": PERSONAL, "altd_consensus": PERSONAL,
    "altd_app_rank": PERSONAL, "altd_app_stat": PERSONAL, "altd_web_rank": PERSONAL, "altd_store_count": PERSONAL,
    "altd_atp_run": PERSONAL,
    # SQLite's own: the schema is public, counters and statistics are not needed
    "sqlite_master": PUBLIC, "sqlite_schema": PUBLIC, "sqlite_temp_master": PUBLIC, "sqlite_temp_schema": PUBLIC,
    "sqlite_sequence": NEVER, "sqlite_stat1": NEVER, "sqlite_stat2": NEVER, "sqlite_stat3": NEVER,
    "sqlite_stat4": NEVER,
}


def table_class(name: str) -> str | None:
    return TABLES.get((name or "").lower())


def _nse_stale(name: str) -> bool:
    """An nse_* table while the NSE index in the database is not of the current version (nse.index_current): an index
    built before the watch-list fix may still hold watch-list rows in its public tables, until the worker drops it
    (at boot when the database is writable, or on first use). Read only; imported lazily."""
    if not str(name or "").lower().startswith("nse_"):
        return False
    from . import nse
    return not nse.index_current()


def table_allowed(name: str, allow_personal: bool) -> bool:
    cls = table_class(name)
    if not (cls == PUBLIC or (cls == PERSONAL and allow_personal)):
        return False
    return not _nse_stale(name)


def table_reason(name: str) -> str:
    if _nse_stale(name) and table_class(name) in (PUBLIC, PERSONAL):
        return (f"tabela {name}: o índice da busca NSE é de uma versão antiga e aguarda reconstrução — não disponível "
                "para a IA até lá (abra NSE ou reinicie o terminal)")
    cls = table_class(name)
    if cls is None:
        return f"tabela {name}: sem classificação de privacidade, bloqueada para a IA (ai_exposure.TABLES)"
    if cls == NEVER:
        return f"tabela {name}: não disponível para a IA"
    return f"tabela {name}: dados pessoais do usuário — desativado em ASK → Ajustes"


# ------------------------------------------------------------------ kv keys (kv_public)

# kv namespaces (the key up to its first ':'; a longer entry such as "geqs:saved" wins over "geqs"). A key in no
# listed namespace stays out of kv_public for the assistant.
KV: dict[str, str] = {
    # user's data, or results derived from the ledger / saved definitions
    "alerts": PERSONAL, "algo": PERSONAL, "cix": PERSONAL, "geqs:saved": PERSONAL, "riskgarch": PERSONAL,
    "scen": PERSONAL, "vtgt": PERSONAL,
    "popt": PERSONAL,       # POPT: the last proposal of each saved task (weights of the user's optimised portfolio)
    "riskmodel": PUBLIC,    # TEV: the PBB-BR1 factor model built from public prices and fundamentals
    "rms.defaults": PERSONAL, "rms.synonyms": PERSONAL,  # RMS: default owner/team, the user's synonym groups
    "usquant": PERSONAL,    # RMST US quant assemblies: the cache keys name the user's peer group
    "usprofile": PUBLIC,    # US company names (chart meta), public data
    # analytics caches keyed (or signed) by a user-chosen universe, by default the W list: anomalies, RRG, ERA,
    # pair scans. The key alone would tell the model which names the user follows.
    "anom": PERSONAL, "era": PERSONAL, "pairscan": PERSONAL, "rrg": PERSONAL,
    "atlas": PERSONAL,     # ATLAS caches one key per universe or typed ticker list, like ERA
    "primer:ai": PERSONAL,   # GAIA's AI primers: the key says which sectors the user asked about (the inputs, "primer", are public)
    "screenparse": PERSONAL, # DELPHI caches the model's reading keyed by the sentence the user typed, like the hypo caches
    "hermes": NEVER,         # HERMES: delivery settings and job state
    "brief": NEVER,          # BRIEF: delivery settings and job state (brief:settings, brief:state)
    "apewisdom": PUBLIC, "stocktwits": PUBLIC,  # NTRD social sources' caches
    "aiod": PERSONAL,  # AIOD: summaries / scans / AI paragraphs keyed by the securities the user opened
    "bi:prefs": PERSONAL, "bi:pin": PERSONAL,  # BI: pins, saved reports and preferences; series the user pinned outside the library
    "newspages:yrss": PERSONAL,  # Yahoo per-symbol RSS: the key names the securities the user opened in FIRS / CN
    "ernnote": PUBLIC, "mneme": PUBLIC, "primer": PUBLIC, "btcritic": PUBLIC,   # wave 2 caches of public data
    "argos": PERSONAL,     # ARGOS: evidence cached per ticker of a thesis, and the AI checks of the theses
    "qrank:ai": PERSONAL,  # PLUTO's AI notes: the key says which names the user asked about (the inputs, "qrank", are public)
    # BRDTH's state lists every ticker of the universes asked for (tickers= can be a W list); DVDCAL caches one key
    # per ticker of the user's portfolio / list (DVDCAL is a personal route)
    "brdth": PERSONAL, "dvdcal": PERSONAL,
    "portview": PERSONAL,  # PORT / HOME portfolio overview: one key per part and positions signature (portview.py)
    # DG-4 caches keyed by the security / company the user opened (IDS, GOVC, CO2), like newspages:yrss
    "secm": PERSONAL, "govc": PERSONAL, "co2": PERSONAL,
    # SPLC: chains, AI readings, name resolutions and XBRL readings keyed by the companies the user opened
    "splc": PERSONAL,
    # KPI / GUID / COV / CL / IFS: the AI readings of the documents of the companies the user opened (dockpi.py)
    "dockpi": PERSONAL,
    "sectorai": PERSONAL,
    # FII as REIT: parsed public CVM FII informes and brapi history batches of every fund (not chosen by the user)
    "cvmtrim": PUBLIC, "fiireit": PUBLIC,
    # US REITs and FII documents: cached per REIT / fund the user opened
    "reitus": PERSONAL, "fiidocs": PERSONAL,
    "rfr": PUBLIC, "fwcm": PUBLIC, "sovm": PUBLIC,  # free rates: caches of public fixings and curves
    "nrg": PUBLIC, "eurex": PUBLIC, "eiu": PUBLIC, "nrgb": PUBLIC, "pvmo": PUBLIC, "swpc": PUBLIC, "ratefut": PUBLIC, "cbrt": PUBLIC, "esma": PUBLIC, "wmk": PUBLIC, "sovcds": PUBLIC, "pmi": PUBLIC, "bnm": PUBLIC, "flows": PUBLIC, "oecdboard": PUBLIC, "bbt": PUBLIC, "muni": PUBLIC, "esg": PUBLIC,  # energy screens' caches of public files (sources/energyfeeds.py)
    "newsthemes:custom": PERSONAL,  # MCN: the user's custom news channels  # BI VIEW: cached AI views and daily multiples snapshots, built with the user's KPI readings
    # ALTD: the user's mapping overrides (altd:map:<SEC>) and the 8-K read marks of the tickers opened (altd:kpi8k:);
    # its signal caches are keyed by the articles, search terms, domains and apps of the companies opened or mapped
    # (like secm / co2). The App Store charts too (appstores:chart:<cc>:<chart>:<genre>): the daily capture adds the
    # storefronts and genres of the user's own mappings. Only the All the Places run list is keyed by nothing the
    # user chose.
    "altd": PERSONAL, "wikiviews": PERSONAL, "gtrends": PERSONAL, "tranco": PERSONAL, "appstores": PERSONAL,
    "alltheplaces": PUBLIC,
    "altdcap": NEVER,  # ALTD capture job state and All the Places backfill progress (altd_capture.py)
    # caches of the user's own designs: HYPO runs keep the hypothesis spec and its text, RBT keys carry the rule set,
    # BT keeps saved strategy definitions and cached strategy runs, MAPS keeps saved custom maps
    "hypo": PERSONAL, "rbt": PERSONAL, "bt_saved": PERSONAL, "bt_run": PERSONAL, "maps_saved": PERSONAL,
    # reading history: the document viewer's stamps (doc:<url>, with when each was fetched — ERN fetches every W-list
    # company's calendar), ERN's parse / AI caches of those documents (by SHA-256) and the AI readings of IPE filings
    # the user ran in RATG / TRNS (by link)
    "regs:doc": PERSONAL,  # regs_brief: official texts the user opened in REGS (keys name the acts read)
    "doc": PERSONAL, "ern:cal": PERSONAL, "ern:calai": PERSONAL, "ipe:ai": PERSONAL,
    # DG-7: pdfplumber parses of the documents the user opened (tables / rating / ddis, by SHA-256)
    "pdfx": PERSONAL,
    # settings, account, licence, the assistant's own data, provider budgets and maintenance
    "ai": NEVER, "air": NEVER, "cachegc": NEVER, "license": NEVER, "vault": NEVER, "session": NEVER,
    "settings": NEVER, "sync": NEVER, "cloud": NEVER,
    # public data caches and their freshness stamps
    **{ns: PUBLIC for ns in (
        "alfred-info", "alfred-vd", "anp", "bdi", "bea", "bench", "bis", "bls", "brapi", "brapi-mfx", "cal", "cenb", "cftc",
        "ckan", "coingecko", "comex", "crypto", "curve", "curveanalytics", "cvm", "cvmfunds", "cycl", "dbn", "dcf",
        "defi", "draw", "ecb", "edgar", "eeg", "eia", "ern", "estat", "events", "fact", "finnhub",
        "finra", "fiscal", "flow", "focus", "fred", "fredsearch", "forensic", "fscore", "fxh", "garch", "geqs", "glco", "gmm",
        "hds", "hl", "ibov", "index", "infl", "intraday", "ipe", "ipea", "krns", "liq", "memb", "mmap", "mna", "movers",
        "news", "nowcast", "obt", "oecd", "perp", "pit", "pmp", "pred", "quant", "regm",
        "screen", "seas", "sgs", "sgs-title", "swap", "termprem", "tesouro", "tiingo", "usfb", "vcon", "wacc", "wb",
        "weather", "wei", "wirp", "yf",
        # BF wave caches of public data (BI, BNEF, COMM, CHART, COMP, DSET / LINE, FX screens, DS, TOP / FIRS)
        "bi:kd", "bi:peers", "bi:spot", "bi:pod", "bnef", "chart", "commcurve", "compfree", "dset", "line",
        "fxfc", "fxfix", "fxq", "fxr", "fxi", "etfopt", "optus", "fts", "newspages:8k", "skpi",
        # economics analyzers (WMA, ECFC, ECTR, ECST, FEDS, BECO): caches of public statistics, forecasts and Fed texts
        "wma", "ecfc", "ectr", "wes", "fedsent", "beco",
        # SMF category spending panels (spend.py sources): CARTS, Stone, IBGE PMC, BCB Pix, NY Fed EHI
        "spend:carts", "spend:stone", "spend:pmc", "spend:pix", "spend:ehi")},
    "wma:sm": PERSONAL,  # WMA US.SPEND panels built from the user's imported Second Measure panel feeds
}


def kv_class(key: str) -> str | None:
    k = str(key or "")
    best = None
    for ns in KV:
        if (k == ns or k.startswith(ns + ":")) and (best is None or len(ns) > len(best)):
            best = ns
    return KV[best] if best else None


def kv_allowed(key: str, allow_personal: bool, value=None) -> bool:
    """Whether a kv row goes into kv_public for the model. Without permission a public-namespace row whose key or
    value names a CIX custom index (an analytics cache of NAME.CIX, say) stays out too."""
    cls = kv_class(key)
    if allow_personal:
        return cls in (PUBLIC, PERSONAL)
    if cls != PUBLIC or references_custom_index(key):
        return False
    return value is None or not mentions_custom_index(value if isinstance(value, str) else str(value))
