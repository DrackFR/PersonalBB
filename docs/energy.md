# Energy screens: NRGP, DOE, ELXN, CARX, OPEC, BIOM, STORM, UNTC

Physical energy prices, energy statistics, power, carbon, production, biofuels, storms and unit conversion, all from
keyless public data. A missing value is null and shows as "—". Computed numbers show in italics.

| Function | Aliases and tab mnemonics | Worker |
| --- | --- | --- |
| `NRGP [PRECOS\|CRACKS\|SPREADS\|GLOBAL\|BRASIL]` | `CRUD`, `NATG`, `NRGB`, `ENRG`, `EGAS`; `CRKS`, `CARC` | `energyprices.py` |
| `DOE [PETROLEO\|GAS\|SONDAS\|REFINO\|CALENDARIO]` | `ENST`, `APIS`, `CMBQ`, `SWPP`, `NRGS`, `NRGF`; `REFO`, `NRGZ` (`BGAS`, `FDM`), `ECO10` | `energystats.py` |
| `ELXN [BRASIL\|SPARK\|EUA\|PARADAS\|LCOE]` | `SPRK`, `UOUT`, `LCOE`, `ISO` | `powermarket.py` |
| `CARX [PRECO\|PAISES\|CDM]` | `ENVR`, `EMIT`; `EMIS` (`EMNA`), `CDM` | `carbonmarket.py` |
| `OPEC` | `OPCA` | `opecmarket.py` |
| `BIOM` | | `biofuels.py` |
| `STORM [EVENTOS\|ATIVOS]` | `GCAS` | `stormwatch.py` |
| `UNTC [value] [unit]` | | none (`functions/untc-core.ts`) |

Fetchers and parsers: `sources/energyfeeds.py` (kv keys `nrg:…`); series arithmetic: `energymath.py`.

## Routes

All GET, all public data. Every answer carries `source`, `url`, `ingested_at`, `stale`, `fixture` and, where a part
can fail on its own, `errors`.

| Route | Parameters | Main fields |
| --- | --- | --- |
| `/api/nrgp/spot` | | `rows[]`: id, group, unit, last, date, d/w/m/ytd/y and `_pct`, spark |
| `/api/nrgp/history` | `ids` (comma list), `from` | `series[]`: id, unit, points |
| `/api/nrgp/cracks` | | `rows[]`: id, legs, last, changes, avg, points |
| `/api/nrgp/spreads` | | `rows[]`: id, unit, basis (spot or futures), last, changes, avg, points |
| `/api/nrgp/global` | | `rows[]`: monthly coal, oil, gas and LNG benchmarks |
| `/api/nrgp/brazil` | | `rows[]` (fuel, Brazil average, cheapest and dearest state), `week`, `parity[]` |
| `/api/doe/petroleum` | | `rows[]`: weekly series with chg_w, chg_y, avg5, min5, max5, vs_avg_pct, chg_w_avg5 |
| `/api/doe/series` | `id` | `rows[]`: [date, value, avg5, min5, max5] |
| `/api/doe/gas` | | `rows[]` (storage by region), `balance[]` (monthly) |
| `/api/doe/rigs` | | `rows[]`: total, oil, gas, onshore, offshore |
| `/api/doe/refining` | | `us` (utilisation with band, capacity, inputs), `br` (refineries, total, feed) |
| `/api/doe/calendar` | | `rows[]`: date, time, name, rule, tab, days |
| `/api/elxn/br` | `months` | `prices[]` (daily PLD by submarket), `system[]` (load, mix, reservoirs, CMO) |
| `/api/elxn/spark` | `hr` (5–15, default 7.0) | `br.rows[]` (plant, CVU, PLD, spread), `us[]`, `eu` |
| `/api/elxn/us` | | `rows[]`: hub peak price, changes, high, low, volume |
| `/api/elxn/outages` | | `nuclear` (NRC), `br` (ONS load interruptions) |
| `/api/elxn/lcoe` | | `world` (IRENA series), `aeo` (static headline values) |
| `/api/carx/price` | | `last`, `points`, `years[]` |
| `/api/carx/countries` | | `rows[]`: CO2 Mt, changes, per capita, priced share |
| `/api/carx/cdm` | | registered, hosts, types, years, issuance, Brazil's projects |
| `/api/opec` | | `totals[]`, `countries[]` (estimate, JODI, required, gap), `quota`, `forecast_from` |
| `/api/biom` | | `weekly[]`, `us_monthly[]`, `br`, `parity[]` |
| `/api/storm` | | `storms[]`, `events[]`, `assets[]`, `counts`, `nhc_ok` |

## Sources

| Source | What | Frequency |
| --- | --- | --- |
| EIA dnav `.xls` | spot prices, weekly petroleum report, gas storage, rigs, refinery utilisation | daily, weekly, monthly |
| EIA `NG.zip` | monthly gas balance | monthly |
| EIA wholesale electricity `.xlsx` | ICE peak prices by hub | every two weeks |
| EIA Monthly Energy Review 10.4a/b | US biodiesel and renewable diesel | monthly |
| EIA STEO 3d | crude production by country, history and forecast | monthly |
| JODI | production reported by countries | monthly |
| Yahoo Finance | TTF, JKM, NYMEX gas futures, EUR/USD | daily |
| World Bank Pink Sheet | coal, LNG, gas benchmarks | monthly |
| ANP open data | pump prices, refinery runs, ethanol and biodiesel | weekly, monthly |
| CCEE, ONS | hourly PLD; load, generation, reservoirs, CMO, CVU, interruptions | daily, weekly |
| NRC | US reactor power status | daily |
| energy-charts | German day-ahead price | daily |
| EEX | EU allowance primary auctions (from 2020) | auction days |
| Our World in Data | CO2 by country, carbon pricing coverage, IRENA LCOE | yearly |
| UNFCCC CDM | projects and issuance | irregular |
| NHC, NASA EONET | cyclones and open natural events | minutes, hours |

## Computations

* **Cracks** (US$/bbl of crude, product US$/gal × 42): 3-2-1 = (2·gasoline + distillate − 3·crude) / 3;
  2-1-1 = (gasoline + distillate − 2·crude) / 2. Gross: no yields, fuel or freight.
* **Band**: the same week (±4 days) of the five previous years: average, minimum, maximum. There is no consensus.
* **Spark spreads**: Brazil = PLD − CVU of each gas plant; US = hub peak price − heat rate × Henry Hub; Germany =
  day-ahead − TTF/0.50 − (0.202/0.50)·EUA.
* **OPEC gap** = EIA estimate − required production. The estimate is usually an earlier month than the requirement;
  both months are in the row.
* **UNTC**: volume, mass and energy meet through typical densities and IPCC 2006 net calorific values; crude density
  from API gravity, 141.5 / (API + 131.5) × 0.999016.
* **STORM**: great-circle distance from a static list of 31 assets to the last reported position.

## Limits

* Static tables, to be updated by hand: OPEC required production (`opecmarket.QUOTA`, published 2026-11-01), gas
  plants for the Brazilian spark spread (`powermarket.GAS_PLANTS`, reviewed 2026-12-12), EIA AEO2025 LCOE headline
  values, energy assets (`stormwatch.ASSETS`), unit and product factors (`untc-core.ts`).
* Not available free and redistributable: consensus, unit-level refinery outages, RIN and CBIO prices, voluntary
  carbon prices, ESG scores, daily physical coal and LNG, hourly ISO prices, Baker Hughes' weekly rig count.
* TTF and JKM are futures; EUA is the primary auction price; PLD is set a day ahead.
