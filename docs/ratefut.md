# Rate futures and DV01 hedge: `ratefut.py`

Functions: **WBF** (futures, tab FUT) and **HG** (hedge, tab HEDGE). Keyless sources:

| Exchange | Feed | Contracts |
| --- | --- | --- |
| CME / CBOT | Yahoo Finance quotes (`sources/yahoofut.py`, unofficial, delayed) | ZT, ZF, ZN, TN, ZB, UB (front), SR3 strip (12 quarterly), ZQ strip (12 monthly) |
| ICE Futures Europe | ICE public product pages (`sources/icefut.py`, delayed, personal use) | Short / Medium / Long Gilt (product 6441/6442/6446, hubs 9836/9837/9841), 3M EURIBOR (15275/17455), 3M SONIA (20484/23565) |
| OSE (JPX) | daily settlement-price CSV (`rfr_feeds.jpx_settlements`; page `jpx.co.jp/english/markets/derivatives/settlement-price/`, file `rb_e<YYYYMMDD>.csv`, ~3.7 MB, only the JGB and TONA rows are kept) | 5Y (JBM), 10Y (JBL), 20Y (JBS) JGB futures, 3M TONA strip |
| Eurex | the product pages' data call `https://www.eurex.com/api/v1/overallstatistics/<productId>?filtertype=overview` (`sources/eurex.py`, keyless JSON; settlement, OHLC, volume, open interest per month, last trading day) | Schatz 34678, Bobl 34670, Bund 34656, Buxl 42066, OAT 34684, short BTP 42076, long BTP 34680 |
| Montréal | — | CGB: not probed further; unavailable |

## Routes (GET, public data — the hedge inputs come in the query; nothing is stored, the ledger is not read)

| Route | Query | Result |
| --- | --- | --- |
| `/api/ratefut` | — | `bonds [{id, name, exchange, currency, last, prev, chg, date, month, size, coupon, ctd_years, implied_yield, dv01, source}]`, `stirs [{id, name, exchange, currency, bp_value, source, strip [{month, last, prev, date, implied, chg_bp}]}]`, `unavailable`, `pending`, `jpx_date`, `errors`, `note` |
| `/api/ratefut/hedge` | `ccy`, `kind` dv01\|bond\|swap; `dv01=` / `face, coupon, maturity, yield` / `tenor, notional, side` | `position`, `dv01`, `futures [{instrument, name, kind, exchange, per_contract, contracts, price, implied_yield}]`, `swaps [{tenor, par, pv01_per_mm, notional, side}]`, `swap_curve`, `errors`, `method` |

Eurex: robots.txt asks for `Crawl-delay: 30`, so requests are 30 s apart (`net.MIN_INTERVAL["Eurex"]`); a cold start
reads the Bund at once and the other six in a background thread (`pending` lists them meanwhile), 6 h cache
(`eurex:<root>`). The website's terms allow a copy on the user's computer for personal, non-commercial use only. The
Δ (`prev`) is the settlement of the same month on the last earlier day this app read.

kv: `eurex:<root>` (6 h), `ratefut:yahoo`, `ratefut:ice:<product>` (15 min), `ratefut:jpx` (6 h), `ratefut:all` (15 min).

## Method

STIR implied rate = 100 − price; DV01 per contract: SR3 $25, ZQ $41.67, EURIBOR €25, SONIA £12.50, TONA ¥2,500.
Bond futures: implied yield = yield of a bond with the contract's notional coupon (6 % CBOT/JGB 10Y, 3 % JGB 5Y, 4 %
gilts) and a typical cheapest-to-deliver term (ZT 1.9y, ZF 4.2y, ZN 6.6y, TN 9.5y, ZB 15.5y, UB 25.5y, gilts 1.6/4.2/8.9y,
JGB 4.1/7.1y; Eurex, annual coupon: Schatz 6 % 1.9y, Bobl 6 % 4.7y, Bund 6 % 9y, Buxl 4 % 25y, BTP 6 % 2.5y / 9y,
OAT 6 % 9.5y) priced at the futures price; DV01 per contract = that bond's change for 1 bp × contract size. This is the
usual first approximation of DV01_CTD / CF without the actual basket, conversion factors or carry: checked live
2026-12-11 it gives ZT $38, ZN $58, ZB $110, UB $148 per contract (long-end contracts understated where the real CTD is
longer). The 20-year JGB future shows its price only. Hedge: contracts = −position DV01 / DV01 per contract (negative =
sell); STIR strips split the DV01 equally over the first 8 contracts; swap notional = |DV01| / (annuity × 1 bp) on the
day's DTCC curve (USD SOFR, EUR €STR, GBP SONIA, JPY TONA, CHF SARON, BRL CDI), paying fixed for a long-duration position.
