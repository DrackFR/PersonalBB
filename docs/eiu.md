# EIU — country report

`EIU <country>` (ISO-2, ISO-3 or name; `EIU EMU` for the euro area). Worker `countryreport.py`,
route `GET /api/eiu/<country>`, screen `functions/eiu.ts`. Checked live on 2026-12-12 with BR, CHN, EMU and NG.

It has the shape of an Economist Intelligence Unit country summary: a short summary, forecasts side by side, a
medium-term outlook and indicators by risk area. It holds no analyst text and no composite score: every summary
sentence is a template filled with numbers that are on the screen.

## Sources

| Block | Source | Terms |
|---|---|---|
| Forecasts side by side | the ECFC grid (`ecfc.py`): IMF WEO, OECD Economic Outlook, European Commission AMECO, ECB, Fed SEP, Philadelphia Fed SPF, BCB Focus | as for ECFC |
| World Bank GDP forecast | World Bank API, source 27 (Global Economic Prospects), `NYGDPMKTPKDZ` | CC BY 4.0 |
| Outlook to four years ahead | IMF WEO DataMapper | as for COUN |
| Agency ratings | Wikipedia's list | CC BY-SA 4.0 |
| Country risk premium | Damodaran (NYU) | free, cited |
| Policy rate, CPI, currency | BIS data portal | free with attribution |
| Reserves, banking, debt, structure | World Bank indicators API | CC BY 4.0 |
| Governance | World Bank Worldwide Governance Indicators | CC BY 4.0 |
| Electoral democracy | V-Dem, through Our World in Data (`electoral-democracy-index.csv?csvType=full`) | CC BY 4.0 |

The median of the side-by-side table is computed here (italic on screen). A year already finished shows the observed
figure. The World Bank forecast is added to the GDP cells of the current and later years only. Which forecasters
appear depends on the country: the grid has the OECD for members and key partners, the EC and ECB for Europe, the Fed
and SPF for the US, Focus for Brazil.

Banking and external indicators from the World Bank are annual and often one to three years old; each row carries
its year. BIS policy rate, CPI and currency are shown only for the countries the app tracks (`countryref.py`).
Neither WGI nor V-Dem has a euro-area aggregate.

## Not read (checked 2026-12-12)

| Source | Why |
|---|---|
| Economist Intelligence Unit | paid (forecasts, analyst narrative, risk ratings) |
| Coface country risk assessment | terms forbid any extraction or reproduction (personal viewing only) |
| Allianz Trade country risk | page answers 403 to automated requests |
| OECD country risk classification (export credits) | page answers 403; the document path is disallowed by robots.txt |

What stays paid-only: the EIU's own analyst narrative, its proprietary risk scores (a letter grade per risk area) and
its forecasts of series no official forecaster publishes.
