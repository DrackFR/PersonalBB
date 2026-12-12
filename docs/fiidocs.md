# FIIDOCS: FII management reports read by the AI

Worker: `sidecar/src/personalbb_worker/fiidocs.py`, listing: `sources/fnet.py`. The reader is dockpi's (`docs/dockpi.md`).

A FII states in its monthly management report what the manager expects: distribution guidance, vacancy, leases,
acquisitions, issues. The reader turns that into checked data: an item is kept only when its quote is in the text and
its number is in the quote.

## Documents

B3 Fundos.NET, keyless, by CNPJ (one listing request per fund, 100 newest filings, cached 6 h):

| fnet filing | Here |
|---|---|
| Relatório Gerencial (PDF) | `kind: release` (the default one to read) |
| Fato Relevante, Comunicado ao Mercado (PDF) | `kind: event` |
| Informes (XML), avisos, regulamento, offering papers | listed in `filings`, not read by the AI |

Which ticker is a FII (stock units and ETFs share the shape): brapi's FII list with a token, else CVM's FII monthly
report (ISIN `BRxxxxCTF`). Cached 7 days, negative answers included.

## Routes

| Route | ASK class | Returns |
|---|---|---|
| `GET /api/fiidocs/<symbol>` | public | `documents` (`url, date, reference, title, kind, source, read, kept, dropped, at, model, cost`), `filings`, the merged `kpis, guidance, events, covenants, litigation, takeaways, figures` of what was read, `readings`, `ai` (state). Never calls the model |
| `POST /api/fiidocs/<symbol>/read` `{url?, refresh?}` | — | `dockpi.read`: the newest management report without `url`; one model call (feature `kpi_extract`), the stored record, or `{disabled}` |

Records are dockpi's (`dockpi:doc:<sha1>`, `dockpi:idx:<TICKER>`), so `KPI <FII>` and `GUID <FII>` show them too.
kv `fiidocs:id:<SYM>` and `fiidocs:list:<SYM>`: personal (they list the funds opened).

## Wiring in dockpi.py and docviewer.py

1. `dockpi.documents`, after `sec = canonical(ticker)`:

       from . import fiidocs  # FIIs file on B3 Fundos.NET, not on CVM IPE
       if fiidocs.matches(sec):
           return fiidocs.dockpi_documents(sec)

2. `dockpi._run`: import `fiidocs` with `docsearch` and send `SYSTEM + fiidocs.hint(sec)` as the system text.
3. `docviewer.HOSTS`: `"fnet.bmfbovespa.com.br": "B3 Fundos.NET"`.
4. `docviewer._download`, after `get_bytes`: `if src == "B3 Fundos.NET": data = fnet.unwrap(data)`.

## The FII hint list

Appended to dockpi's system prompt (`fiidocs.HINT`): physical and financial vacancy, delinquency, distribution per
unit and its guidance, result per unit, accumulated reserve, VP per unit, area, number of assets, WAULT, contracts
under review, CRI LTV and spread, CRI delinquency, unitholders; acquisitions, sales, issues, leases; the manager's
market expectations as takeaways.

## Limits

- The check proves a sentence is in the document and the number is in the sentence, not that the model labelled it
  right: the quote is shown beside every item.
- Tables laid out as graphics lose their text order; `POST /api/dockpi/figures` reads them (it accepts these URLs once
  wired).
- A report over 120,000 characters is cut with dockpi's company keyword list, which has few FII words (monthly reports
  seen are about 30,000).
- FIIs that were read also appear in dockpi's industry view (`/api/dockpi/industry`), under the KPI key each item got.
- Checked live on 2026-12-12 with HGLG11: listing, PDF download and text extraction. No model call was made.
