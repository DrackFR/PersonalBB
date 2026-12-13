# Overnight reference rates and money markets: `rfr.py`, `sources/rfr_feeds.py`

Functions: **RFR** (aliases FEDL, MMR, OLR, GTMM), **BTMM**, **BBAM** (term rates), **BBTI** (US T-bills) and
**EMMR** (emerging-market policy rates vs swaps); the last three open the TERM, BILLS and EM tabs. Every rate comes keyless from its own
administrator; the compounded averages are computed here. Worker math in `ratesmath.compounded_average`.

## Sources (`sources/rfr_feeds.py`, all keyless)

| Rate | Administrator / feed | Basis | Policy rate shown |
| --- | --- | --- | --- |
| SOFR, EFFR, OBFR (+ TGCR, BGCR, SOFRAI) | NY Fed Markets API `markets.newyorkfed.org/api/rates/...` | ACT/360 | Fed funds target range (EFFR row: `target_from`/`target_to`; spread vs the top) |
| €STR | ECB Data API `EST/B.EU000A2X2A25.WT` | ACT/360 | ECB deposit facility `FM/B.U2.EUR.4F.KR.DFR.LEV` (step series) |
| SONIA | BoE IADB `IUDSOIA` | ACT/365 | Bank Rate `IUDBEDR` |
| TONA | BoJ time-series API `FM01 / STRDCLUCON` | ACT/365 | — (none published in the same API) |
| SARON | SNB data portal cube `snbgwdzid` (SARON, LZ) | ACT/360 | SNB policy rate `LZ` |
| CORRA | BoC Valet `AVG.INTWO` | ACT/365 | target `V39079` |
| CDI, Selic over | BCB SGS 4389 / 1178 | DU/252 | Selic target SGS 432 |
| AONIA | — | — | unavailable: the RBA site refuses automated clients (HTTP 403) |

Term-rate and bill feeds (keyless): US Treasury daily bill rates CSV (`daily-treasury-rates.csv/{year}/all?type=daily_treasury_bill_rates`,
4–52 weeks, bank discount and coupon equivalent; `parse_ust_bills`), ECB compounded €STR average rates `EST/B..CR`
(ISINs EU000A2QQF16/24/32/40/57 = 1W/1M/3M/6M/12M; `parse_ecb_by`), ECB EURIBOR monthly averages
`FM/M.U2.EUR.RT.MM.EURIBOR*D_.HSTA` (daily EURIBOR is EMMI's licensed data: 404 on the ECB portal), ANBIMA
`ima_completo.txt` (IMA family, used by ILBI; `parse_anbima_ima`), BIS `WS_CBPOL` daily policy rates (EMMR), JPX daily
settlement CSV (used by ratefut.py; `parse_jpx_link`, `parse_jpx_settle`). Forward-looking term rates come from the DTCC
OIS prints (swapcurves.py).

Parsers are pure (`parse_ecb_csv`, `parse_iadb`, `parse_snb_cube`, `parse_valet`, `parse_boj`, `parse_nyfed`) and
tested on trimmed real samples. kv caches: `rfr:<ID>:<years>` (3 h), `rfr:SOFRAI`, `rfr:boc:2y`, `rfr:boc:10y`;
BTMM also reads the existing `curve:jgb` / `curve:boe` caches. Fixtures mode: synthetic series, no network.

## Routes (all GET, public data)

| Route | Query | Result |
| --- | --- | --- |
| `/api/rfr` | `ids` (comma list, default all) | `rows`: `id, name[pt,en], country, country_name, admin, basis, date, last, prev_date, d1D, d1W, d1M, d3M, d1Y` (bp), `avg1M, avg3M, avg6M` (computed, %), `policy, policy_name, spread_bp`, `published` (SOFR only: NY Fed SOFR averages for the cross-check), `available`, `note`, `source`, `ingested_at`, `stale`; `errors`; `method` |
| `/api/rfr/history` | `id`, `years` 1–10 | `id, name, years, points [{date, value}], policy [{date, value}]` (step line), `source`, `ingested_at`, `stale` |
| `/api/rfr/mm` | — | `rows` per US, EA, UK, JP, CH, CA, BR: `policy, overnight, overnight_id, overnight_date, on_vs_policy_bp, m3, y2, y10, slope_2s10s_bp, curve, curve_date`, `m3_src` / `y2_src` when the value is not the government curve (OIS from DTCC, or the compounded overnight rate for 3M); `errors`; `note` |
| `/api/rfr/term` | — | `tenors` (1W…12M), `rows [{ccy, index, kind, date, rates{tenor: %}, n?, source, url}]` with kind `backward_published` (NY Fed SOFR averages, ECB €STR averages), `backward_computed` (SONIA, TONA, SARON, CORRA, CDI), `forward_ois` (DTCC OIS 1W–1Y), `ibor_monthly` (EURIBOR), `bill` (T-bill coupon equivalent); `kinds` labels; `errors`; `note` |
| `/api/rfr/bills` | `years` 1–5 | `date`, `rows [{weeks, discount, coupon_eq, d1D, d1W, d1M, d1Y}]` (bp), `history {4,13,26,52: [{date, value}]}`, `source`, `url`, `note` |
| `/api/rfr/em` | — | `rows [{country, name, curve, policy, policy_date, policy_chg_1y_bp, m3, y1, y2, n, y1_vs_policy_bp, slope_2y_3m_bp}]` for 19 EM economies; `swap_date`; `errors`; `note` |

## Method

Compounded in arrears over the calendar window [start, end): each fixing r_i applies to d_i calendar days until the
next fixing (weekends/holidays carry the previous fixing), R = (Π(1 + r_i·d_i/B) − 1)·B/D with B = 360 or 365 and D the
window length. CDI/Selic: Π(1 + r_i)^(1/252) over business days, annualised on 252. Changes are vs the fixing on or
before date − n. Missing values stay `null`, never 0. Checked live 2026-12-12: computed SOFR 30/90/180-day averages
3.9457 / 3.9132 / 3.7981 vs NY Fed 3.94574 / 3.91317 / 3.79806.

## Limits

TONA has no policy line (BoJ publishes it elsewhere). The UK, Swiss and Japanese 3M/2Y in BTMM come from OIS prints on
DTCC (labelled), not from bills; where no 3M OIS traded (CHF, CAD on most days) the 3M is the compounded overnight rate
of the last three months — backward-looking, marked. The BoC 3M T-bill series (V39065) returns 404. EMMR: Peru,
Indonesia, the Philippines and Türkiye have no swap curve on DTCC; Brazil's BRL swaps on DTCC are sparse (DI1 in BTMM
and the B3 curves are the reference). BIS policy rates may lag a few days for some central banks. CME Term SOFR is
licensed and BSBY ceased in November 2024: the term OIS is the open equivalent. kv: `rfr:estr_avg`, `rfr:euribor_m`,
`rfr:bills:<year>`, `rfr:em_policy`.
