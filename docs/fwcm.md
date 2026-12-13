# Forward matrix, curve surface and curve comparison: `fwcm.py`, `ratesmath.py`

Functions: **FWCM** (aliases FWCV, CRVF, FRDN), **GC3D**, **ICVS** (alias FMCI). Curves are read through the modules
that already serve CURVE: US Treasury daily par yields (`curves._ust`), ECB euro-area Svensson spot curve
(`sources/ecb.yield_curve`, AAA by default), B3 DI1 settlements (`curves.br_curve`; history from `curveanalytics`).

## Routes (all GET, public data)

| Route | Query | Result |
| --- | --- | --- |
| `/api/fwcm` | `region` US\|EU\|BR, `kind` par\|zero (BR forced zero) | `region, date, kind, starts [years], tenors [years], matrix [{start, rates[%]}]` (null past the last node), `curve [{years, zero, fwd3m, par}]`, `last_years`, `compounding`, `par_freq`, `method`, `source`, `ingested_at`, `stale`, `fixture` |
| `/api/fwcm/surface` | `region`, `years` 1–10 (BR ≤ 3), `step` D\|W\|M | `dates`, `tenors [[label, years]]`, `values [[%]]` (date × tenor, ≤ 800 dates; W/M = last session of each ISO week / month), `kind` |
| `/api/fwcm/compare` | `region` + `dates` (≤ 6 ISO dates; default latest, −1M, −6M, −1Y) or `regions=US,EU,BR` | `mode` dates\|regions, `series [{label, region, date, points [{tenor, years, rate}]}]` (each date → last session on or before), `spreads [{label, vs, points [{tenor, years, bp}]}]` vs the first series, `errors` |

kv: `fwcm:ecb:<issuers>:<years>` (6 h); the US CSVs and DI1 use the existing curve caches.

## Method (`ratesmath.py`, hand-checked in `test_ratesmath.py`)

- `Curve`: discount factors at nodes, log-linear DF interpolation (= piecewise flat forwards), no extrapolation.
  Zero rate conversions: continuous, annual, m-times compounded.
- US zero curve: `bootstrap_par` — bills (≤ 6M) as semiannual zeros; par yields interpolated linearly on the
  semiannual grid; each coupon date solved in turn (1 = c/2·Σ DF + DF_n). Re-pricing the input par bonds returns the
  input par yields (test).
- EU: ECB spot rates are continuously compounded zero rates (DF = e^(−z·t)), used as published.
- BR: DI1 is a zero curve, DF = (1 + r)^(−DU/252); log-linear DF = B3's flat-forward interpolation.
- Zero forward s→s+T: (DF(s)/DF(s+T))^(1/T) − 1 in the market's compounding (US semiannual BEY, EU annual, BR annual).
- Par forward: (DF(s) − DF(s+T)) / Σ τ·DF over the forward bullet's coupon dates (semiannual US, annual EU).

## Limits

US par interpolation is linear (not the Treasury's monotone convex), so off-node zeros differ by a few bp. No swap
curves (no free SOFR/€STR OIS curve), so FWCM is a government-curve matrix. EU has only AAA/all-issuer Svensson curves,
not per-country curves. BR surface depth = what curveanalytics has stored locally.


## Swap curves as regions (2026-12-12)

Every DTCC swap / OIS curve id of swapcurves.py (USD-SOFR, EUR-ESTR, EUR-EURIBOR, GBP-SONIA, JPY-TONA, … 32 ids) is a
region of FWCM, GC3D and ICVS next to the government curves: FWCM builds forwards from the bootstrapped swap curve (par
forwards with the curve's own fixed-leg τ, `SW.forward_swap`); GC3D draws the stored sessions (at most 1 year, the
answer carries `pending` while older sessions download); ICVS REGIONS takes up to 6 regions mixing government and swap
curves (e.g. `ICVS REGIONS US USD-SOFR` → the swap spread), and ICVS DATES compares stored sessions of one swap curve.
