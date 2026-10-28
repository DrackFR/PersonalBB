# Notebooks

Starter marimo notebooks for `NB` (the terminal launches marimo or JupyterLab here, on 127.0.0.1):

- `price_returns.py`: price chart and returns for one ticker (through `pbb`, falling back to the local store)
- `pit_fundamentals.py`: point-in-time CVM fundamentals
- `screen_factor.py`: a screen plus a single-factor sketch

Two ways to read data from a notebook or script:

- `personalbb_worker.research` reads the sqlite store directly, read-only. It works with the worker stopped, but sees only what is already stored.
- `pbb` (`notebooks/pbb.py`) calls the running worker's HTTP API. It returns what the terminal panels show, fetches missing data from the providers, and reaches every route.

## `pbb`: the API client

`pbb` uses only the Python standard library. NB notebooks run with `notebooks/` as the working directory, so `import pbb` works there. Elsewhere, add the folder to `sys.path` first.

```python
import sys; sys.path.insert(0, r"C:\Users\hypir\PersonalBB\repo\notebooks")
import pbb

pbb.prices("PETR4", start="2024-01-01")            # [{date, open, high, low, close, adj_close, volume, source}, ...]
pbb.series("SGS:432", years=5)                     # [{date, value}]
pbb.fin("PETR4", "annual")                         # DRE: one dict per account, one key per period end
pbb.fin("PETR4", "quarterly", stmt="BPA")
pbb.ratios("PETR4")                                # FIN RAT
pbb.comp("PETR4")                                  # target + peers
pbb.bdh("PETR4", "PX_LAST,PX_VOLUME", "2024-01-01", "2024-12-31", per="W")
pbb.bdp("PETR4", "PX_LAST,COMP_PE")
pbb.ql("SELECT ticker, COUNT(*) AS n FROM price_bar GROUP BY ticker", limit=50)
pbb.vint("SGS:433", asof="2024-06-30")             # as known on that day
pbb.get("/api/obt/PETR4", strategy="covered_call", mode="market", timeout=300)  # any route, raw JSON
```

- **Results:** each helper returns a list of plain dicts. `.meta` holds the source, `ingested_at` and any errors.
- **DataFrames:** `.to_df()`, or `df=True`, returns a pandas DataFrame indexed by date. This needs pandas, which `pbb` never requires.
- **Address:** `PERSONALBB_URL`, else `PERSONALBB_WORKER_URL`, else `http://127.0.0.1:$PERSONALBB_PORT` (default 18100).
- **Errors:**
  - `pbb.WorkerNotRunning`: nothing is listening at that address.
  - `pbb.PBBError`: the worker's own message, with `.status` (400 bad input, 404 unknown route, 502 a provider failed).
- **Timeout:** `pbb.TIMEOUT = 60` seconds. Pass `timeout=` for long calls such as a first OBT market run.
