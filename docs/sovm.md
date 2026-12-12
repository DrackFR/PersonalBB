# Sovereign panel and rate futures: `sovm.py`

Functions: **SOVM** (aliases WBX, WBMV, WBIX, WCDM, SRSK, CSDR) and **WIR** (alias WBF).

## Routes (GET, public data)

| Route | Query | Result |
| --- | --- | --- |
| `/api/sovm` | — | `rows` (30 countries, sorted by spread vs US): `iso, name, month, y10, d1m_bp, d12m_bp, vs_de_bp, vs_us_bp, daily {date, y10, curve, vs_us_bp}` (US, GB, JP, CA, BR), `ratings {SP, MOODYS, FITCH: {rating, outlook, date}}`, `rating_score` (avg, 1 = AAA … 22 = D), `debt_gdp, debt_year, debt_estimate`; `errors`, `weo_edition`, `sources` |
| `/api/sovm/history` | `country` (ISO2, not BR), `years` 1–30 | `points [{date, y10, vs_de_bp, vs_us_bp}]`, `id` (FRED series) |
| `/api/sovm/futures` | — | `rows [{symbol, name, exchange, last, prev, chg, date, expiry, oi, volume, delay_min, implied_rate (SR3 = 100 − price)}]`, `unavailable` (Eurex FGBL/FGBM/FGBS/FBTP, ICE Long Gilt, OSE JGB), `note` |

Sources: OECD MEI long-term rates `IRLTLT01<CC>M156N` via FRED's keyless graph CSV (`fred.public_many`, 12 h);
ratings from the existing `sources/sovereign_ratings` (Wikipedia, kv `sovm:ratings`, 24 h); debt/GDP from IMF WEO
`GGXWDG_NGDP` (`imfweo`); daily 10Y from `rfr._mm_rows`; futures from `sources/yahoofut` (kv `sovm:futures`, 15 min,
delayed, unofficial).

## Limits

Monthly averages, not daily closes, for most countries (no free daily 10Y set across countries); Brazil is outside the
OECD set (daily only). No CDS (no free source: CSDR / SRSK show rating and debt instead). No Eurex/ICE/OSE futures.
