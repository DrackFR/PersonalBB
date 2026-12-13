# NRGB — energy prices by contributor, and public OTC swaps

`NRGB [PRECOS | OTC [OIL | GAS | POWER | COAL]]`. Worker `energyboard.py` (`GET /api/nrgb`, `GET /api/nrgb/otc`),
reader `sources/sdr_energy.py`, screen `functions/nrgb.ts`. Checked live on 2026-12-12.

Bloomberg's NRGB is a menu of the energy price pages that brokers and publishers contribute. The free counterpart here:

## By contributor

| Contributor | What | Read through |
|---|---|---|
| EIA | physical spot: crude, products, propane, Henry Hub | NRGP (`energyprices.h_spot`) |
| EIA Daily Prices | next-day gas and power for ten US regions | NRGP hubs |
| NYMEX (Yahoo) | front-month WTI, Brent, heating oil, RBOB, gas, TTF, JKM; delayed | `energyfeeds.yahoo_bars` |
| ICE public pages | API2 coal and D4/D5/D6 RINs; delayed, personal use | `energymkts.ice_series` |
| National Gas | Britain's System Average Price | NRGP hubs |
| B3 | CBIO day's average | `energymkts.cbio_trades` |
| CCEE | PLD day average by submarket | `bnef.pld_days` |
| ANP | Brazil pump averages | NRGP Brazil |

## OTC swaps (DTCC Data Repository)

The CFTC requires swap repositories to publish every reported trade. DTCC's repository (already used by SDRV and the
credit screens) has a daily cumulative file for commodities
(`cftc/eod/CFTC_CUMULATIVE_COMMODITIES_YYYY_MM_DD.zip`, about 5,000 rows; on 2026-12-11, 1,301 comparable energy
swap trades). These are trade prices, not broker quotes.

Method: new negotiated energy swap trades only; a correction or cancellation removes the trade it replaces. Left out:
package legs, post-priced trades, prices quoted as an amount of currency (unit `ACCY` or blank), rows without a
currency, non-positive prices (basis differentials) and two legs naming different underliers. Grouped by underlier
name (free text written by the reporting party), unit, currency and maturity month; median (computed), low, high,
last, volume (capped sizes marked ≥) and change of the median against the previous file's same group. The two newest
files within eight days are read and cached for 30 days.

Limits: one repository only (ICE Trade Vault and others are not read), maturity month is the expiry month of the swap
(a multi-month strip shows its last month), venues are almost always "off-facility", and the underlier names are not
standardised, so one product can appear under more than one name.

## Not available free (checked 2026-12-12)

| Source | Why |
|---|---|
| Broker screens (ICAP, PVM, Marex, Amerex…) | paid |
| Platts, Argus, OPIS assessments | paid |
| CME / NYMEX settlement files and OTC-cleared swap settlements | cmegroup.com refuses automated access (explicit block message); not used |
