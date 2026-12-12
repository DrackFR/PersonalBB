"""Brazilian fixed income for pair relative value: which metrics exist for debentures and Tesouro bonds, what an
ANBIMA indexer label means, the reference NTN-B of an IPCA+ debenture, the spread over its benchmark, and the
all-pairs matrix of A - B differentials with a coverage check. Standard library only.

    from pql import bonds
    bonds.indexer("IPCA + 6,5%")          -> 'ipca'   (the indicative rate is a real rate)
    bonds.ntnb_symbols("2035-05-15")      -> ['tesouro-ipca-com-juros-semestrais-15052035', 'tesouro-ipca-15052035']
    m = bonds.pair_matrix({"A": pts_a, "B": pts_b}, window=60, mode="z")
    m["values"], m["coverage"], m["notes"]

The ANBIMA indicative history of a debenture only grows while the worker reads ANBIMA's daily file (ANBIMA keeps the
last 5 business days online), so pairs are checked for enough common dates before a z-score is computed."""

from __future__ import annotations

import re
import unicodedata

from . import relval

__all__ = ["METRICS", "indexer", "is_tesouro", "ntnb_symbols", "spread", "diff", "coverage", "pair_matrix", "search",
           "tesouro", "years_to", "pick"]

# metric -> (debenture item, Tesouro item, unit, note). None = the metric does not exist for that kind of bond.
METRICS = {
    "rate": {"label": ("Taxa indicativa / de compra (% a.a.)", "Indicative / buy rate (% p.a.)"),
             "deb": "deb_rate", "td": "td_buy_rate", "unit": "% a.a.",
             "note": ("Debêntures: taxa indicativa ANBIMA (IPCA+: taxa real; DI+: spread; %DI: percentual). Tesouro: taxa de compra.",
                      "Debentures: ANBIMA indicative rate (IPCA+: real rate; DI+: spread; %DI: percentage). Tesouro: buy rate.")},
    "spread": {"label": ("Spread sobre o benchmark (p.p.)", "Spread to benchmark (pp)"),
               "deb": "deb_rate", "td": None, "unit": "p.p.",
               "note": ("IPCA+: taxa indicativa − taxa da NTN-B de referência da ANBIMA na mesma data; DI+: o próprio spread; %DI e pré: sem benchmark aqui.",
                        "IPCA+: indicative rate − ANBIMA's reference NTN-B rate on the same date; DI+: the spread itself; %DI and fixed: no benchmark here.")},
    "price": {"label": ("PU (R$)", "Price (R$)"), "deb": "deb_pu", "td": "td_buy_price", "unit": "R$",
              "note": ("Debêntures: PU indicativo ANBIMA. Tesouro: preço de compra.", "Debentures: ANBIMA indicative price. Tesouro: buy price.")},
    "pct_par": {"label": ("% do par", "% of par"), "deb": "deb_pct_par", "td": None, "unit": "%",
                "note": ("PU ÷ valor nominal atualizado (ANBIMA).", "Price ÷ updated nominal value (ANBIMA).")},
    "duration": {"label": ("Duration (dias úteis)", "Duration (business days)"), "deb": "deb_duration", "td": None, "unit": "d.u.",
                 "note": ("Duration ANBIMA em dias úteis.", "ANBIMA duration in business days.")},
    "trade": {"label": ("Preço médio negociado (B3)", "Average traded price (B3)"), "deb": "deb_trade_price", "td": None, "unit": "R$",
              "note": ("Negócios registrados na B3 (cerca de 18 meses); só os dias com negócio.",
                       "Trades registered at B3 (about 18 months); only days with trades.")},
}


def _plain(s) -> str:
    return unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().upper()


def indexer(label) -> str | None:
    """What an ANBIMA (or SND) indexer label means for the indicative rate: 'ipca' (real rate over IPCA), 'igpm',
    'di_spread' (DI + x%), 'di_pct' (x% of DI), 'pre' (fixed rate) or None when unknown."""
    s = _plain(label).replace(" ", "")
    if not s:
        return None
    if "IPCA" in s:
        return "ipca"
    if "IGP" in s:
        return "igpm"
    if "DI" in s:
        if re.match(r"^DI\+|^CDI\+", s) or (s.startswith("100%") and "+" in s):
            return "di_spread"
        if "%" in s:
            return "di_pct"
        return "di_spread"
    if s.startswith("PRE") or "PREFIX" in s or "A.A.(PRE)" in s:
        return "pre"
    return None


def is_tesouro(sid: str) -> bool:
    return str(sid).lower().startswith("tesouro-")


def ntnb_symbols(maturity) -> list[str]:
    """Tesouro symbols of the NTN-B with that maturity (ISO date): with semiannual coupons first (ANBIMA's reference
    is a coupon NTN-B), then the principal-only bond."""
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", str(maturity or ""))
    if not m:
        return []
    y, mo, d = m.groups()
    return [f"tesouro-ipca-com-juros-semestrais-{d}{mo}{y}", f"tesouro-ipca-{d}{mo}{y}"]


def diff(a, b, max_gap: int | None = 3) -> list[tuple[str, float]]:
    """A − B on A's dates, B's last value on or before each date (no older than max_gap days)."""
    return [(d, va - vb) for d, va, vb in relval.align(a, b, max_gap)]


def spread(rate, kind: str | None, benchmark=None, max_gap: int | None = 3) -> list[tuple[str, float]]:
    """Spread over the benchmark: IPCA+ = rate − benchmark (the reference NTN-B rate), DI+ = the rate itself (it is the
    spread), other indexers [] (no benchmark)."""
    if kind == "di_spread":
        return relval.series(rate)
    if kind == "ipca" and benchmark is not None:
        return diff(rate, benchmark, max_gap)
    return []


def coverage(a, b, window: int | None = None, end=None, max_gap: int | None = 3) -> dict:
    """How much history a pair has: observations of A and of B in the window and dates in common (A's dates with a
    B value no older than max_gap days)."""
    pa, pb = relval.last_n(a, None, end), relval.last_n(b, None, end)
    common = diff(pa, pb, max_gap)
    if window:
        common = common[-int(window):]
    return {"a": len(pa), "b": len(pb), "common": len(common), "first": common[0][0] if common else None,
            "last": common[-1][0] if common else None}


def pair_matrix(series: dict, window: int | None = None, end=None, mode: str = "diff", min_obs: int = 20,
                max_gap: int | None = 3) -> dict:
    """All pairs of a set of series: values[i][j] = latest A_i − B_j (mode 'diff') or the z-score of A_i − B_j in the
    window (mode 'z'); None on the diagonal, for pairs without data and, for 'z', for pairs with fewer than min_obs
    common dates. coverage[i][j] = common dates. notes: one line per id without data, then the count of pairs left
    out for coverage."""
    ids = list(series)
    pts = {k: relval.series(v) for k, v in series.items()}
    values = [[None] * len(ids) for _ in ids]
    cov = [[0] * len(ids) for _ in ids]
    short = 0
    notes = [f"{k}: sem dados / no data" for k in ids if not pts[k]]
    for i, a in enumerate(ids):
        for j, b in enumerate(ids):
            if i == j or not pts[a] or not pts[b]:
                continue
            d = relval.last_n(diff(pts[a], pts[b], max_gap), window, end)
            cov[i][j] = len(d)
            if not d:
                continue
            if mode == "z":
                z = relval.zscore(d, None, None, min_obs)["z"]
                if z is None and len(d) < min_obs and i < j:
                    short += 1
                values[i][j] = z
            else:
                values[i][j] = d[-1][1]
    if short:
        notes.append(f"{short} pares com menos de {min_obs} datas em comum (z não calculado) / "
                     f"pairs with fewer than {min_obs} common dates (no z)")
    return {"ids": ids, "values": values, "coverage": cov, "notes": notes, "mode": mode, "window": window,
            "min_obs": min_obs}


# ------------------------------------------------------------------ building a bond list

def search(svc, q: str = "", index: str | None = None, all: bool = False) -> list[dict]:
    """Debentures matching an issuer name, code, ISIN, B3 share ticker or CNPJ (the DEB search): rows with code,
    issuer, isin, maturity, index, indexer, outstanding, active and the latest ANBIMA rate / duration (anbima_rate,
    anbima_duration, anbima_label). At most 300 rows."""
    query = {k: v for k, v in (("q", q or None), ("index", index), ("all", "1" if all else None)) if v}
    d = svc.transport.get("/api/deb", query, svc.timeout) or {}
    return [r for r in d.get("rows") or [] if isinstance(r, dict) and r.get("code")]


def tesouro(svc, indexer: str | None = None) -> list[dict]:
    """Tesouro Direto bonds on sale (symbol, name, kind, indexer, maturity, buy_rate…), optionally of one indexer
    (prefixado, ipca, selic)."""
    d = svc.transport.get("/api/tesouro", {}, svc.timeout) or {}
    rows = [r for r in d.get("titles") or [] if isinstance(r, dict) and r.get("symbol")]
    return [r for r in rows if not indexer or str(r.get("indexer") or "").lower() == indexer.lower()]


def years_to(maturity, today=None) -> float | None:
    from datetime import date
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", str(maturity or ""))
    if not m:
        return None
    t = today or date.today()
    return (date(*map(int, m.groups())) - t).days / 365.25


def pick(rows: list[dict], *, years: tuple | None = None, with_rate: bool = False, kinds: set | None = None,
         limit: int | None = None, today=None) -> list[dict]:
    """Filter search() rows: maturity between years[0] and years[1] from today, only those with an ANBIMA rate,
    only some indexer kinds (indexer()), at most `limit` (largest amount outstanding first)."""
    out = []
    for r in rows:
        y = years_to(r.get("maturity"), today)
        if years and (y is None or not years[0] <= y <= years[1]):
            continue
        if with_rate and r.get("anbima_rate") is None:
            continue
        if kinds and indexer(r.get("anbima_label") or r.get("indexer")) not in kinds:
            continue
        out.append(r)
    out.sort(key=lambda r: -(r.get("outstanding") or 0))
    return out[:limit] if limit else out
