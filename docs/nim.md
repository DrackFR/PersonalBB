# New issue monitor: `nim.py`, `sources/cvm_ofertas.py`

Function: **NIM** (`functions/nim.ts`); tail `2` (or `SOV`) opens the sovereign tab ("NIM 2").

## Route (GET, public data)

| Route | Query | Result |
| --- | --- | --- |
| `/api/nim` | `market` BR\|US\|SOV\|2, `days` (BR ≤ 365, default 30; US ≤ 90, default 7), BR `scope` debt\|all, `q` | BR: `rows [{id, rite, process, requested, registered, closed, status, security, request_type, bookbuilding, issuer_cnpj, issuer, lead_cnpj, lead, offer_type, emission, quantity, amount, audience, sustainable, incentivized, regime, trustee, rating_agency, market, date}], count, total_amount, by_security, by_week, since`; US: `q, forms, total, capped, rows [{company, cik, tickers, form, date, desc, url}], issuers [{company, cik, tickers, filings, forms, last}]`; SOV: `us_upcoming, us_recent, us_source, br_last, br_last_date, br_source, errors`; all `source, notes, fixture` |

## Sources

- CVM open data, offering registrations under Resolution 160 (`oferta_distribuicao.zip`, member
  `oferta_resolucao_160.csv`, `;`, latin-1; cached 12 h). `scope=debt` keeps debentures, notes, CRI, CRA, FIDC, CCB,
  CPR and other debt securities.
- SEC EDGAR full-text search (`edgar_fts`), forms 424B2, 424B5 and FWP; needs the SEC contact (user agent).
- Sovereign: `auctions.us_view` (TreasuryDirect + FiscalData) and `auctions.br_view` (Tesouro Nacional via BCB).

## Limits

BR amounts are registered, not placed; pricing (spread, final rate) is not in the CVM file. US shows the search's first
page (100 filings) and no structured terms.
