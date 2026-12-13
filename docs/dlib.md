# Conventions library and trade pricer: `dlib.py`, `irdd.py`

Functions: **DLIB** (aliases SWDF, IRDL) — the library; **IRDD** (alias DRVD) — one trade's own terms priced on the
day's curve (the PRICE tab of the same screen).

## Routes (GET, public data)

`/api/dlib?q=&family=` (family OIS \| IRS \| INFL \| OPT \| FUT \| BOND; `q` = words that must all appear in id, name,
currency or a field) → `rows [{id, family, currency, name[pt,en], fields {index, fixed, float, day_count, frequency,
fixing, spot, payment_lag, calendar, bdc, contract, tick, quote, expiry, settlement, coupon, yield, lag, exercise,
premium, underlying, note}, source (URL), checked}]`, `families`, `fields` (labels pt/en), `checked`, `note`.

`/api/dlib/price?product=&start=&tenor=|end=&notional=&rate=&side=pay|receive[&fixed_months=&fixed_dc=&lag=&bdc=&date=]`
→ `product, curve, curve_name, curve_date, valuation, start, end, notional, side, terms {fixed_months, fixed_dc,
float_months, float_dc, lag, bdc, cal}, overrides, fixed [{start, end, pay, tau, df, amount, pv}], float [… + rate],
pv_fixed, pv_float, npv, par_rate, fixed_rate, dv01, pv01, conventions` (the DLIB entry), `source`, `method`.
Products: USD SOFR OIS, USD Fed funds OIS, EUR €STR OIS, EUR EURIBOR 6M IRS, GBP SONIA OIS, JPY TONA OIS, CHF SARON
OIS, BRL DI × pré (zero coupon, DU/252).

## Library

About 70 entries: the 21 checked on 2026-12-12 against their source (`checked` = that date) — USD SOFR OIS, EUR €STR
OIS, EUR EURIBOR 6M IRS, GBP SONIA OIS, JPY TONA OIS, CHF SARON OIS, B3 DI × pré, B3 DI × IPCA, B3 DI1, CME SR3, CME ZQ,
CBOT ZN, Eurex FGBL, UST note, UST bill, LTN, NTN-F, NTN-B, Bund, Gilt, JGB — and the entries added the same day with
`checked: null` (UI: "a conferir"): more OIS (Fed funds, CORRA, AONIA, SORA, MIBOR, THOR, Cámara, IBR), IBOR swaps
(BBSW, BKBM, STIBOR, NIBOR, CIBOR, WIBOR, PRIBOR, BUBOR, JIBAR, TIIE, HIBOR, CD, FR007), zero-coupon inflation swaps
(CPI-U, HICPxT, French CPI, RPI), options (SOFR and EURIBOR swaptions, SOFR caps/floors, B3 IDI and Copom options) and
futures (SR1, ZT, ZF, TN, ZB, UB, Schatz, Bobl, Buxl, OAT, BTP, Long Gilt, EURIBOR 3M, SONIA 3M, JGB 10Y, CGB, DAP).
Their terms are the published market standard; the linked page is the authority until someone compares them line by line
and sets `checked`.

## Pricer method (`irdd.py`)

Schedule backward from the unadjusted end (short front stub; a stub under a week merges), dates adjusted with the
product's business-day rule on its currency's rule-based holiday calendar (`fxcal.holidays`; one-off holidays are not
in a rule), payment = end + lag business days. Accruals ACT/360, ACT/365F, 30/360, ACT/ACT ISDA or business days/252.
Single curve from the day's DTCC prints (swapcurves.py): float period rate = (DF(s)/DF(e) − 1)/τ, PVs on DF(pay), par =
PV float / (N·Σ τ·DF), DV01 = NPV(zero curve +1 bp continuous) − NPV, PV01 = N·annuity·1 bp. Curve time = days/365.25.
A trade that started before the curve date is refused (past fixings are not available).

## Limits

The pricer is single-curve (no OIS/IBOR basis, no separate discounting for EURIBOR), has no convexity or
compounding-in-arrears detail beyond the simple period forward, and cannot value seasoned trades. Products without a
DTCC curve on the day answer "not enough prints". Update the library by editing `ENTRIES` (and `checked`).
