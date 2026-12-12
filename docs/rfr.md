# Overnight reference rates and money markets: `rfr.py`, `sources/rfr_feeds.py`

Functions: **RFR** (aliases BBAM, BBTI, FEDL, MMR, EMMR, OLR, GTMM) and **BTMM**. Every rate comes keyless from its own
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

Parsers are pure (`parse_ecb_csv`, `parse_iadb`, `parse_snb_cube`, `parse_valet`, `parse_boj`, `parse_nyfed`) and
tested on trimmed real samples. kv caches: `rfr:<ID>:<years>` (3 h), `rfr:SOFRAI`, `rfr:boc:2y`, `rfr:boc:10y`;
BTMM also reads the existing `curve:jgb` / `curve:boe` caches. Fixtures mode: synthetic series, no network.

## Routes (all GET, public data)

| Route | Query | Result |
| --- | --- | --- |
| `/api/rfr` | `ids` (comma list, default all) | `rows`: `id, name[pt,en], country, country_name, admin, basis, date, last, prev_date, d1D, d1W, d1M, d3M, d1Y` (bp), `avg1M, avg3M, avg6M` (computed, %), `policy, policy_name, spread_bp`, `published` (SOFR only: NY Fed SOFR averages for the cross-check), `available`, `note`, `source`, `ingested_at`, `stale`; `errors`; `method` |
| `/api/rfr/history` | `id`, `years` 1–10 | `id, name, years, points [{date, value}], policy [{date, value}]` (step line), `source`, `ingested_at`, `stale` |
| `/api/rfr/mm` | — | `rows` per US, EA, UK, JP, CH, CA, BR: `policy, overnight, overnight_id, overnight_date, on_vs_policy_bp, m3, y2, y10, slope_2s10s_bp, curve, curve_date`; `errors`; `note` |

## Method

Compounded in arrears over the calendar window [start, end): each fixing r_i applies to d_i calendar days until the
next fixing (weekends/holidays carry the previous fixing), R = (Π(1 + r_i·d_i/B) − 1)·B/D with B = 360 or 365 and D the
window length. CDI/Selic: Π(1 + r_i)^(1/252) over business days, annualised on 252. Changes are vs the fixing on or
before date − n. Missing values stay `null`, never 0. Checked live 2026-12-12: computed SOFR 30/90/180-day averages
3.9457 / 3.9132 / 3.7981 vs NY Fed 3.94574 / 3.91317 / 3.79806.

## Limits

TONA has no policy line (BoJ publishes it elsewhere); CH and UK money-market rows lack a free 3M/2Y bill rate; the BoC
3M T-bill series (V39065) returns 404. BBTI's per-bill auction detail is not here (see AUCT).
