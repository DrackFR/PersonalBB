# Bond relative value and spread monitors: `bondrv.py`, `sources/snd_trades.py`

Functions (`functions/bondrv.ts`): **BLRV** (aliases FIRV, CCA), **TED**, **SS**, **MSM**, **MOSB**.

## Routes (GET, public data)

| Route | Query | Result |
| --- | --- | --- |
| `/api/bondrv/credit` | `market` US\|BR; US `ids` (history series, ≤ 6); BR `index`, `q` | US: `rows [{id, group, name [pt,en], unit, last, date, chg_1w, chg_1m, chg_3m, chg_1y, pct_window, z_window, min_window, max_window, url}], diffs [{id, a, b, …stats}], history {id: [[date, bp]]}`; BR: `date, count, rows` (PXAM DEB rows + `spread_bp, benchmark, benchmark_rate, residual_z`), `summary [{family, count, median_spread_bp, p25_spread_bp, p75_spread_bp}], benchmark {source, date, url}, models, errors`; both `notes, source, fixture` |
| `/api/bondrv/money` | `years` 1–20 | `series [{id, region, name, desc, unit, …stats, points [[date, bp]]}], errors, sources {FRED, CDI, SELIC}, notes` |
| `/api/bondrv/swap` | — | `date, td_date, rows [{symbol, name, kind, maturity, du, years, bond_rate, di, swap_spread_bp, breakeven}], sources, notes` |
| `/api/bondrv/active` | `market` BR\|US, `top` 5–200 | BR: `date, items [{date, issuer, code, isin, qty, trades, pu_min, pu_avg, pu_max, pct_curve, volume, index_label, rate, maturity, spread_pu_pct, rank_trades}], totals {instruments, volume, trades, top10_share}`; US: `monthly [{date, category, trades, par_mn, avg_trades, avg_par_mn}], asof, breadth {status, rows}, errors`; both `source, url, notes` |

Stats are in bp: level (× 100 of the FRED percent value), changes over 1w/1m/3m/1y, and the percentile, z-score, min
and max of the last value in the trailing 5 years.

## Sources and method

- Credit US: ICE BofA option-adjusted spread indices on FRED (19 series: IG/HY by rating, IG by maturity, EM, Euro HY);
  differentials BBB−A, BB−BBB, HY−IG, CCC−B, EM−US IG, 15Y+ − 1–3Y.
- Credit BR: ANBIMA debentures (via `pxam.deb`); DI+ spread = the indicative rate; IPCA+ / fixed: rate − Nelson-Siegel
  sovereign curve (ANBIMA NTN-B or LTN/NTN-F, `anbima_tpf`) at the debenture's duration (DU/252). Residual and z-score
  against same-index peers.
- Money (TED-style): DCPF3M − DTB3, SOFR − DTB3, EFFR − SOFR (FRED), 3M EURIBOR (OECD, monthly) − monthly mean €STR,
  CDI − Selic (BCB through `rfr`).
- Swap (BR): DI1 zero at each LTN / NTN-F tenor (`curves.br_curve`) − the bond's Tesouro Direto rate; NTN-B breakeven.
- Most active BR: the SND daily secondary-trade file (`sources/snd_trades.py`, tab-separated latin-1, walks back from
  yesterday up to 8 days, cached 6 h); volume = quantity × average PU; ANBIMA indicative rate joined by code.
  US: FINRA TRACE monthly volumes by category (public workbook) and, with a FINRA key, daily corporate breadth.

## Limits

US credit is index-level (per-bond spreads need per-CUSIP TRACE or paid quotes); there is no free SOFR swap curve, so
no US swap spread; the classic TED (LIBOR) no longer exists; FINRA's per-CUSIP most-active list is not offered to
automated clients. Brazilian credit ratings have no free structured source.
