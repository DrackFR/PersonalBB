# REITUS: US listed REITs under the FII metric contract

Worker: `sidecar/src/personalbb_worker/reitus.py`. Classes: `reitclass.py`. FII side: `docs/fiireit.md`.

## Sources

| Layer | Source | Calls | Cache |
|---|---|---|---|
| Price, market cap, yield, P/B, debt, assets, EV | TradingView screener (unofficial, personal use) | one for the whole list | kv `reitus:quotes`, 1 h |
| FFO, dividends per share, NOI, book value, debt, cash, shares | SEC XBRL companyfacts | one per company | kv `reitus:sec:<SYM>`, 7 days (a failure: 1 h) |
| S&P 500 REIT sub-industries | Wikipedia (`wikipedia_gics`) | one | kv `reitus:gics`, 7 days |

The list is `reitus.US_REITS` (ticker → GICS sub-industry, hand-kept) plus the S&P 500 members Wikipedia puts in a REIT
sub-industry (which override). A ticker the screener no longer lists drops out.

SEC reads need the user's contact (`SEC_USER_AGENT`, SOURCES). Without it the quote figures still show and the
response says why the rest is missing.

**Bounded loading.** A universe request reads at most `budget` companies (default 8, maximum 25, largest market cap
first) and reports how many are still `pending`; repeating the request fills the rest. `sectors` and `compare` read
none by default. XBRL frames are not used: they give only 91-day and 365-day facts, while 10-Qs report depreciation
year to date.

## Routes (all GET, public)

| Route | Parameters | Returns |
|---|---|---|
| `/api/reitus/universe` | `cls`, `budget`, `refresh=1` (quotes) | `rows` (contract), `n`, `computed`, `pending`, `failed`, `errors`, `source`, `fetched_at`, `stale` |
| `/api/reitus/<symbol>` | `refresh=1` | one contract row plus `gics_sub`, `inputs` (accounting figures, concept and period of each), `sec_error` |
| `/api/reitus/sectors` | `budget` | `sectors`, same shape as `fiireit` sectors: per class (then `ALL`) `cls, pt, en, gics, count, mcap` (sum)`, mcap_n, median{p_nav, dy_12m, p_ffo, ffo_yield, ltv, cap_rate, vacancy_phys}, n{…}` (values per median) |
| `/api/reitus/compare` | `budget` | `rows`, per class (then `ALL`): `cls, pt, en`, `br`, `us` (`n, mcap` and the medians) and `gap` = BR − US for `p_nav, dy_12m, p_ffo, cap_rate, ltv`; `br: false` with `br_note` when `fiireit.sectors` is not there or fails |

## Fields

Every row has all contract keys (`cls_label` in English, plus `cls_label_pt` and `gics` as `fiireit` rows); `method[key] = {source, approx, note}` for the filled ones. Missing is `null`.

| Key | Definition |
|---|---|
| `price`, `mcap` | screener, listing currency (USD) |
| `nav_ps` | **book** equity ÷ shares (not a market NAV). Fallback: price ÷ screener P/B |
| `p_nav` | price ÷ `nav_ps`: price to book. Buildings are at cost less depreciation, so it runs far above a FII's P/VP |
| `dist_ps_ttm` | dividends per share declared, trailing 12 months (fallback: screener) |
| `dy_12m` | `dist_ps_ttm` ÷ price (fallback: screener yield) |
| `ffo_ps_ttm` | (net income to common + D&A − gains on property sales + impairments) ÷ diluted shares |
| `p_ffo`, `ffo_yield`, `payout` | price ÷ FFO/share, its inverse, dividends ÷ FFO |
| `debt` | total debt tag, else the sum of the tagged components; mortgage REITs add repurchase agreements |
| `assets`, `ltv` | book total assets; debt ÷ assets |
| `ev` | market cap + debt − cash (preferred stock ignored) |
| `noi_ttm`, `cap_rate` | rental revenue − direct property costs (needs both tags); NOI ÷ EV |
| `as_of` | end of the latest XBRL period; else the quote date |
| `affo_ps_ttm`, `vacancy_phys`, `vacancy_fin`, `delinquency`, `area_m2`, `rent_m2`, `top_asset_share`, `n_assets`, `investors` | always `null`: not in XBRL |

Trailing twelve months = last fiscal year + this year to date − last year to the same date (`basis: "ytd"`); else the
fiscal year alone (`"fy"`) or four consecutive quarters (`"4q"`).

## Limits

- FFO is an approximation of NAREIT's. Companies publish their own FFO and AFFO in 8-K releases, which differ (joint
  ventures, operating-partnership units, non-real-estate depreciation).
- Mortgage REITs: no FFO, NOI or cap rate (their measure is distributable earnings, not in XBRL).
- Companies tag NOI inputs unevenly: `cap_rate` is often empty.
- The XBRL concept lists were written from the us-gaap taxonomy and tested with synthetic fixtures only; they have not
  been checked against live filings (no test SEC contact on 2026-12-12). The quote layer was checked live (156 names).
- Fixtures mode: five fictional REITs.
