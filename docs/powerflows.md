# Power flows and unavailable capacity

Module `powerflows.py`, fetchers `sources/gridfeeds.py` and `sources/energycharts.py`, screen ELXN (`functions/elxntabs.ts`).

| Route | Main fields | Source |
| --- | --- | --- |
| `/api/flsw/br` | `links[]`: from, to, last, avg7, avg30, points (average MW of the day) | ONS `intercambio_nacional_ho` |
| `/api/flsw/us` | `rows[]`: balancing authority, demand, generation, net export (7-day average MW) | EIA-930 balance file |
| `/api/flsw/eu?c=DE` | `rows[]`: partner, avg7, avg30, now (GW); `net_avg7` | energy-charts (ENTSO-E, CC BY 4.0) |
| `/api/elxn/avail` | `date`, `installed`, `unavailable`, `share`, `fuels[]`, `plants[]` (150 largest), `days[]` | ONS `disponibilidade_usina_ho` |

Public data; KV `nrg:ons:avail`, `nrg:ons:interchange`, `nrg:eia930`.

ONS writes each hour under the direction the power flowed; the two directions of a pair are netted into one link
(oriented N, NE, SE, S) and a day needs 20 distinct hours.

Signs: Brazil positive from the first subsystem to the second; US positive when the area exports; Europe positive when
the country imports. "Unavailable" is installed capacity less ONS operational availability: not an outage notice and
with no cause. The EIA-930 file is about 43 MB per half year.
