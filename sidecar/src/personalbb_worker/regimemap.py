"""RMAP: regime map of many assets — the HMM regime (REGM, regimes.py) and the GARCH vol state (VOLS, garch.py) of each.

For every asset of the list (?tickers=A,B,…; default: a macro basket) this module calls the same handlers REGM and
VOLS use, with the same parameters, so their kv caches are shared both ways (opening REGM / VOLS after RMAP — or the
other way round — does not refit):
  - regimes.h_regm(years, K, freq): current regime = most probable state at the last bar (filtered = smoothed there),
    its probability, the Viterbi segment it is in (start and length in sessions), and the Viterbi path over the last
    ?span (compressed into runs [from, to, state]) for the map's lanes;
  - garch.garch_for(years) + garch.vol_state: σ of the next session (annualised %), its percentile in its own history,
    the Calmo / Transição / Estresse state (p50 / p85 of the vol history) and how many sessions it has lasted.
Both models are fitted on the whole sample (in-sample labels and thresholds): the map describes, it does not forecast.

Bounded work: at most MAX_TICKERS assets, fitted on a ThreadPoolExecutor of WORKERS threads (network fetches overlap;
the fits are CPU-bound Python and mostly serialise on the GIL — the kv caches make reloads instant). One asset failing
(no token, short history, unknown id) becomes an error row; the others still render.
"""

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import garch, regimes

# (id, pt, en): IRFM11 (ETF of the IRF-M, fixed-rate federal bonds) stands in for "DI": the DI1 rate itself is not a
# price series with returns here (DI1 history comes from brapi Pro futures and is a rate, not a price).
DEFAULT_BASKET = [
    ("IBOV.IDX", "Ibovespa", "Ibovespa"),
    ("BOVA11", "BOVA11 (ETF Ibovespa)", "BOVA11 (Ibovespa ETF)"),
    ("SPY.US", "S&P 500 (SPY)", "S&P 500 (SPY)"),
    ("USDBRL.FX", "Dólar (PTAX)", "USD/BRL (PTAX)"),
    ("BRENT.CMD", "Petróleo Brent", "Brent crude"),
    ("GOLD.CMD", "Ouro", "Gold"),
    ("BTC-USD.CRYPTO", "Bitcoin", "Bitcoin"),
    ("IRFM11", "IRFM11 (pré — proxy de juros DI)", "IRFM11 (fixed-rate — DI rates proxy)"),
]
MAX_TICKERS = 24
WORKERS = 4
SPANS = {"3M": 92, "6M": 183, "12M": 366, "24M": 731, "60M": 1827}


def runs(path: list[list], since: str) -> list[list]:
    """[[date, state, prob], …] → [[from, to, state], …] for the dates on/after `since` (consecutive equal states)."""
    out: list[list] = []
    for d, s, _ in path:
        if d < since:
            continue
        if out and out[-1][2] == s:
            out[-1][1] = d
        else:
            out.append([d, d, s])
    return out


def one(ticker: str, years: int, k: int, freq: str, since: str) -> dict:
    """The map row of one asset (raises on failure; the caller turns it into an error row)."""
    t0 = time.perf_counter()
    r = regimes.h_regm({"years": str(years), "k": str(k), "freq": freq}, ticker)
    cur = r["current"]
    st = r["states"][cur["state"]]
    vit = r["states"][cur["viterbi_state"]]
    row = {
        "ticker": r["ticker"], "name": r.get("name"), "source": r.get("source"), "as_of": r["end"], "start": r["start"],
        "regime": {"state": cur["state"], "key": st["key"], "label": st["label"], "label_en": st["label_en"],
                   "prob": cur["prob"], "probs": cur["probs"],
                   "viterbi_state": cur["viterbi_state"], "viterbi_key": vit["key"],
                   "viterbi_label": vit["label"], "viterbi_label_en": vit["label_en"],
                   "since": cur["since"], "periods": cur["periods"], "days": cur["days"], "return": cur["return"],
                   "mu_ann": st["mu_ann"], "sigma_ann": st["sigma_ann"]},
        "states": [{"id": s["id"], "key": s["key"], "label": s["label"], "label_en": s["label_en"],
                    "mu_ann": s["mu_ann"], "sigma_ann": s["sigma_ann"], "share": s["share"]} for s in r["states"]],
        "lane": runs(r["path"], since), "hmm_cached_at": r.get("computed_at"),
    }
    try:
        g = garch.garch_for(ticker, years)
        vs = garch.vol_state(g["dates"], g["vol"])
        row["vol"] = {"now": g["now"], "percentile": g["percentile"], "state": vs["current"],
                      "state_id": garch.STATES[vs["current"]][0], "spell": vs["current_spell"],
                      "delta_pp": vs["delta_pp"], "p50": vs["thresholds"]["p50"], "p85": vs["thresholds"]["p85"],
                      "sigma_inf": g["params"]["sigma_inf"], "as_of": g["as_of"]}
    except (ValueError, LookupError) as e:
        row["vol"] = None
        row["vol_error"] = str(e)
    row["elapsed_ms"] = round((time.perf_counter() - t0) * 1000)
    return row


def _int(q, key, default, lo, hi):
    v = q.get(key)
    if v is None or v == "":
        return default
    if not str(v).isdigit() or not lo <= int(v) <= hi:
        raise ValueError(f"{key} deve ser um inteiro entre {lo} e {hi}")
    return int(v)


def parse_tickers(raw: str | None) -> list[str]:
    out: list[str] = []
    for x in (raw or "").replace(";", ",").replace(" ", ",").split(","):
        x = x.strip().upper()
        if x and x not in out:
            out.append(x)
    return out


def h_rmap(q):
    years = _int(q, "years", 10, 1, 30)
    k = _int(q, "k", regimes.K_DEFAULT, regimes.K_MIN, regimes.K_MAX)
    freq = (q.get("freq") or "D").upper()
    if freq not in regimes.PER_YEAR:
        raise ValueError("freq ∈ D, W")
    span = (q.get("span") or "12M").upper()
    if span not in SPANS:
        raise ValueError(f"span ∈ {list(SPANS)}")
    asked = parse_tickers(q.get("tickers"))
    labels = {t: (pt, en) for t, pt, en in DEFAULT_BASKET}
    tickers = asked or [t for t, _, _ in DEFAULT_BASKET]
    dropped = tickers[MAX_TICKERS:]
    tickers = tickers[:MAX_TICKERS]
    since = (date.today() - timedelta(days=SPANS[span])).isoformat()
    t0 = time.perf_counter()

    def job(t):
        try:
            return one(t, years, k, freq, since)
        except Exception as e:  # noqa: BLE001 — one asset must not sink the map
            return {"ticker": t, "error": str(e)}

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        rows = list(pool.map(job, tickers))
    for r in rows:
        if r["ticker"] in labels:
            r["label"], r["label_en"] = labels[r["ticker"]]
    return {"rows": rows, "years": years, "k": k, "freq": freq, "span": span, "since": since,
            "default_basket": not asked, "dropped": dropped, "max_tickers": MAX_TICKERS,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000), "as_of": date.today().isoformat()}


ROUTES_GET = [(r"^/api/rmap$", h_rmap)]
