# Rate futures and DV01 hedge: `ratefut.py`

Functions: **WBF** (futures, tab FUT) and **HG** (hedge, tab HEDGE). Keyless sources:

| Exchange | Feed | Contracts |
| --- | --- | --- |
| CME / CBOT | Yahoo Finance quotes (`sources/yahoofut.py`, unofficial, delayed) | ZT, ZF, ZN, TN, ZB, UB (front), SR3 strip (12 quarterly), ZQ strip (12 monthly) |
| ICE Futures Europe | ICE public product pages (`sources/icefut.py`, delayed, personal use) | Short / Medium / Long Gilt (product 6441/6442/6446, hubs 9836/9837/9841), 3M EURIBOR (15275/17455), 3M SONIA (20484/23565) |
| OSE (JPX) | daily settlement-price CSV (`rfr_feeds.jpx_settlements`; page `jpx.co.jp/english/markets/derivatives/settlement-price/`, file `rb_e<YYYYMMDD>.csv`, ~3.7 MB, only the JGB and TONA rows are kept) | 5Y (JBM), 10Y (JBL), 20Y (JBS) JGB futures, 3M TONA strip |
| Eurex | — | Bund, Bobl, Schatz, Buxl, OAT, BTP: the product pages load quotes from a token-gated vendor widget; no open file → listed as unavailable |
| Montréal | — | CGB: not probed further; unavailable |

## Routes (GET, public data — the hedge inputs come in the query; nothing is stored, the ledger is not read)

| Route | Query | Result |
| --- | --- | --- |
| `/api/ratefut` | — | `bonds [{id, name, exchange, currency, last, prev, chg, date, month, size, coupon, ctd_years, implied_yield, dv01, source}]`, `stirs [{id, name, exchange, currency, bp_value, source, strip [{month, last, prev, date, implied, chg_bp}]}]`, `unavailable`, `jpx_date`, `errors`, `note` |
| `/api/ratefut/hedge` | `ccy`, `kind` dv01\|bond\|swap; `dv01=` / `face, coupon, maturity, yield` / `tenor, notional, side` | `position`, `dv01`, `futures [{instrument, name, kind, exchange, per_contract, contracts, price, implied_yield}]`, `swaps [{tenor, par, pv01_per_mm, notional, side}]`, `swap_curve`, `errors`, `method` |

kv: `ratefut:yahoo`, `ratefut:ice:<product>` (15 min), `ratefut:jpx` (6 h), `ratefut:all` (15 min).

## Method

STIR implied rate = 100 − price; DV01 per contract: SR3 $25, ZQ $41.67, EURIBOR €25, SONIA £12.50, TONA ¥2,500.
Bond futures: implied yield = yield of a bond with the contract's notional coupon (6 % CBOT/JGB 10Y, 3 % JGB 5Y, 4 %
gilts) and a typical cheapest-to-deliver term (ZT 1.9y, ZF 4.2y, ZN 6.6y, TN 9.5y, ZB 15.5y, UB 25.5y, gilts 1.6/4.2/8.9y,
JGB 4.1/7.1y) priced at the futures price; DV01 per contract = that bond's change for 1 bp × contract size. This is the
usual first approximation of DV01_CTD / CF without the actual basket, conversion factors or carry: checked live
2026-12-11 it gives ZT $38, ZN $58, ZB $110, UB $148 per contract (long-end contracts understated where the real CTD is
longer). The 20-year JGB future shows its price only. Hedge: contracts = −position DV01 / DV01 per contract (negative =
sell); STIR strips split the DV01 equally over the first 8 contracts; swap notional = |DV01| / (annuity × 1 bp) on the
day's DTCC curve (USD SOFR, EUR €STR, GBP SONIA, JPY TONA, CHF SARON, BRL CDI), paying fixed for a long-duration position.
