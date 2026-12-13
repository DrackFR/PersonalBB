# Bond fair value (composite): `pxam.py`, `sources/anbima_tpf.py`

Function: **PXAM** (`functions/pxam.ts`), tabs TPF (government bonds) and DEB (debentures).

## Route (GET, public data)

| Route | Query | Result |
| --- | --- | --- |
| `/api/pxam` | `kind` TPF\|DEB; DEB: `index` di_spread\|di_pct\|ipca\|pre\|igpm, `q` (code or issuer) | TPF: `date, rows [{kind, maturity, selic_code, years, date, bid_rate, ask_rate, rate, pu, std, low_d0, high_d0, interval_bp, bid_ask_bp, td_buy_rate, td_sell_rate, td_buy_price, td_sell_price, td_date, td_name, model_rate, residual_bp, composite_rate, composite_pu, bid_pu, ask_pu, vna_implied, dispersion_bp, sources_used, confidence, computed}], models {family: fit}, sources [{id, source, url, ingested_at, stale, fields}]`; DEB: `date, count, rows [{code, name, maturity, index_label, family, duration, bid_rate, ask_rate, rate, rate_min, rate_max, pu, pct_par, interval_bp, bid_ask_bp, model_rate, residual_bp, composite_rate, composite_pu, dispersion_bp, confidence, computed}], models, errors, sources`; both `notes, source, url, fixture` |

## Sources

- ANBIMA secondary-market government bond file `ms{yymmdd}.txt` (`sources/anbima_tpf.py`: '@'-separated, latin-1,
  decimal comma; walks back up to 10 business days; cached 6 h through `net.cached_file`).
- Tesouro Direto prices and rates (`tesouro_transparente.titles`).
- ANBIMA debenture file (`debentures.anbima_latest`, which writes the existing `anbima_deb` table).

## Method

- Model: Nelson-Siegel fit per family (prefixado, IPCA+, IGP-M+, Selic; debentures by index family) by least squares
  over a λ grid; a straight line with 2–3 bonds. Residual = rate − curve (positive = cheap).
- Composite = median of the available rates (ANBIMA indicative, ANBIMA buy/sell mid, Tesouro Direto mid, model).
  Composite PU: LTN/NTN-F priced on their flows (`bonds.price`); NTN-B / LFT = quote × VNA implied from ANBIMA PU / quote;
  debentures by duration, PU × (1 − D_mod × Δrate). %DI debentures: rate only.
- Confidence: alta (ANBIMA interval ≤ 40 bp and dispersion ≤ 10 bp), média (≤ 100 and ≤ 30 bp), baixa otherwise.

## Limits

Not BVAL and not a firm quote. US per-CUSIP prices (FedInvest) refuse automated clients and dealer quotes are paid, so
PXAM covers Brazil only.
