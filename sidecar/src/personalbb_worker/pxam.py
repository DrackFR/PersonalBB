"""PXAM: composite fair value of Brazilian bonds from several free price sources, with the spread between them.

Not BVAL (Bloomberg's evaluated price, paid): a transparent composite of what is public, every source shown next to it.

TPF  federal government bonds (LTN, NTN-F, NTN-B, NTN-C, LFT), one row per title:
       ANBIMA     panel buy / sell rates (bid / ask), indicative rate, PU, standard deviation and D0 indicative interval
                  (sources/anbima_tpf.py, msYYMMDD.txt, keyless);
       Tesouro    Tesouro Direto retail buy / sell rates of the same title on its latest base date
                  (sources/tesouro_transparente.py) — a retail quote, wider than the dealer panel;
       Modelo     Nelson-Siegel curve fitted by least squares to the ANBIMA indicative rates of the title's family
                  (prefixados LTN + NTN-F; NTN-B; LFT spreads) on years to maturity (DU/252) — the rate the curve implies,
                  so the residual (indicative − model) shows rich / cheap titles.
     Composite rate = median of the available rates (ANBIMA indicative, ANBIMA mid, Tesouro mid, model). Composite PU:
       LTN / NTN-F from the flows (bonds.price at the composite rate, settlement = ANBIMA reference date); NTN-B / LFT
       as quote × the VNA implied by ANBIMA's own PU and quote at its indicative rate (no outside VNA needed); NTN-C
       rate only.
DEB  debentures with an ANBIMA indicative rate (debentures.anbima_latest, dbYYMMDD.txt): bid / ask / indicative / the
     ANBIMA min–max interval, plus a Nelson-Siegel model of the rate (or DI+ spread) on duration within the same index
     family (DI+, %DI, IPCA+, prefixado). Composite PU approximated by duration: PU × (1 − D_mod × Δrate); %DI rows rate only.
Confidence  alta: ANBIMA interval ≤ 40 bp wide and the sources within 10 bp; média: ≤ 100 bp and ≤ 30 bp; else baixa.
US   per-CUSIP Treasury prices (FedInvest) refuse automated clients and dealer quotes are paid: not covered here.
"""

import math
import statistics
from datetime import date

from . import bonds, config
from .calendar_br import business_days
from .fisearch import kind_of_label
from .net import SourceError, now_iso
from .sources import anbima_tpf
from .sources import tesouro_transparente as tt

LAMBDAS = (0.3, 0.5, 0.75, 1.0, 1.5, 2.0, 3.0, 4.0, 6.0)
FAMILY = {"LTN": "pre", "NTN-F": "pre", "NTN-B": "ipca", "NTN-C": "igpm", "LFT": "lft"}
TD_KIND = {"LTN": "LTN", "NTN-F": "NTN-F", "NTN-B": "NTN-B", "LFT": "LFT"}
MAX_ROWS = 2500


# ------------------------------------------------------------------ pure

def _solve3(a: list[list[float]], b: list[float]) -> list[float] | None:
    """3x3 linear system by Gaussian elimination with partial pivoting."""
    m = [row[:] + [v] for row, v in zip(a, b)]
    n = 3
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(m[r][c]))
        if abs(m[p][c]) < 1e-14:
            return None
        m[c], m[p] = m[p], m[c]
        for r in range(n):
            if r != c:
                f = m[r][c] / m[c][c]
                for k in range(c, n + 1):
                    m[r][k] -= f * m[c][k]
    return [m[i][n] / m[i][i] for i in range(n)]


def ns_basis(t: float, lam: float) -> tuple[float, float, float]:
    x = t / lam
    if x < 1e-9:
        return 1.0, 1.0, 0.0
    e = math.exp(-x)
    f1 = (1 - e) / x
    return 1.0, f1, f1 - e


def ns_fit(points: list[tuple[float, float]]) -> dict | None:
    """Nelson-Siegel (β0, β1, β2, λ) by least squares on a λ grid; None with fewer than 4 points (then a straight
    line in t is used when there are 2 or 3 points)."""
    pts = [(t, y) for t, y in points if t is not None and y is not None and t > 0]
    if len(pts) < 2:
        return None
    if len(pts) < 4:
        n = len(pts)
        mt, my = sum(t for t, _ in pts) / n, sum(y for _, y in pts) / n
        sxx = sum((t - mt) ** 2 for t, _ in pts)
        slope = sum((t - mt) * (y - my) for t, y in pts) / sxx if sxx else 0.0
        return {"kind": "linear", "a": my - slope * mt, "b": slope, "rmse": None, "n": n}
    best = None
    for lam in LAMBDAS:
        rows = [ns_basis(t, lam) for t, _ in pts]
        ata = [[sum(r[i] * r[j] for r in rows) for j in range(3)] for i in range(3)]
        aty = [sum(r[i] * y for r, (_, y) in zip(rows, pts)) for i in range(3)]
        beta = _solve3(ata, aty)
        if beta is None:
            continue
        sse = sum((sum(bi * ri for bi, ri in zip(beta, r)) - y) ** 2 for r, (_, y) in zip(rows, pts))
        if best is None or sse < best[0]:
            best = (sse, lam, beta)
    if best is None:
        return None
    sse, lam, beta = best
    return {"kind": "nelson-siegel", "beta": beta, "lambda": lam, "rmse": math.sqrt(sse / len(pts)), "n": len(pts)}


def ns_eval(fit: dict | None, t: float | None) -> float | None:
    if fit is None or t is None:
        return None
    if fit["kind"] == "linear":
        return fit["a"] + fit["b"] * t
    return sum(b * f for b, f in zip(fit["beta"], ns_basis(t, fit["lambda"])))


def mid(a: float | None, b: float | None) -> float | None:
    return (a + b) / 2 if a is not None and b is not None else None


def composite(rates: list[float | None]) -> float | None:
    xs = [x for x in rates if x is not None]
    return statistics.median(xs) if xs else None


def confidence(width_bp: float | None, disp_bp: float | None) -> str | None:
    if width_bp is None and disp_bp is None:
        return None
    w, d = width_bp if width_bp is not None else 0.0, disp_bp if disp_bp is not None else 0.0
    if w <= 40 and d <= 10:
        return "alta"
    if w <= 100 and d <= 30:
        return "media"
    return "baixa"


def _bp(a: float | None, b: float | None) -> float | None:
    return (a - b) * 100 if a is not None and b is not None else None


# ------------------------------------------------------------------ TPF

def _td_latest() -> tuple[dict[tuple[str, str], dict], dict]:
    """(kind, maturity) -> {buy_rate, sell_rate, buy_price, sell_price, date} on Tesouro Direto's latest base date."""
    try:
        data = tt.titles()
    except (SourceError, LookupError, OSError) as e:
        return {}, {"source": tt.SOURCE, "error": str(e)}
    out = {}
    for t in data["titles"].values():
        if not t["rows"] or t["kind"] not in TD_KIND.values():
            continue
        d = max(t["rows"])
        r = t["rows"][d]
        out[(t["kind"], t["maturity"])] = {"buy_rate": r[0], "sell_rate": r[1], "buy_price": r[2], "sell_price": r[3], "date": d,
                                           "name": t["name"]}
    return out, {"source": data["meta"]["source"], "url": data["meta"].get("url"), "ingested_at": data["meta"].get("fetched_at"),
                 "stale": data["meta"].get("stale"), "fixture": data.get("fixture", False)}


def _price_at(kind: str, maturity: date, settle: date, rate: float | None, vna: float | None) -> float | None:
    if rate is None or kind not in bonds.KINDS:
        return None
    r = bonds.price(kind, maturity, rate / 100, settle)
    if kind in ("LTN", "NTN-F"):
        return r["pu"]
    return r["quote"] * vna / 100 if vna and r.get("quote") is not None else None


def tpf_rows(anb: list[dict], td: dict) -> list[dict]:
    ref = {}
    for r in anb:
        ref.setdefault(r["date"], date.fromisoformat(r["date"]))
    by_family: dict[str, list[tuple[float, float]]] = {}
    for r in anb:
        settle = ref[r["date"]]
        r["_years"] = business_days(settle, date.fromisoformat(r["maturity"])) / 252
        if r["rate"] is not None:
            by_family.setdefault(FAMILY.get(r["kind"], r["kind"]), []).append((r["_years"], r["rate"]))
    fits = {f: ns_fit(p) for f, p in by_family.items()}
    rows = []
    for r in anb:
        settle, mat = ref[r["date"]], date.fromisoformat(r["maturity"])
        fam = FAMILY.get(r["kind"], r["kind"])
        model = ns_eval(fits.get(fam), r["_years"])
        t = td.get((TD_KIND.get(r["kind"], ""), r["maturity"])) or {}
        td_mid = mid(t.get("buy_rate"), t.get("sell_rate"))
        amid = mid(r["bid_rate"], r["ask_rate"])
        srcs = {"anbima_ind": r["rate"], "anbima_mid": amid, "td_mid": td_mid, "model": model}
        comp = composite(list(srcs.values()))
        vna = None
        if r["kind"] in ("NTN-B", "LFT") and r["pu"] and r["rate"] is not None:
            q = bonds.price(r["kind"], mat, r["rate"] / 100, settle).get("quote")
            vna = r["pu"] / q * 100 if q else None
        price = lambda x: _price_at(r["kind"], mat, settle, x, vna)  # noqa: E731
        avail = [x for x in srcs.values() if x is not None]
        disp = (max(avail) - min(avail)) * 100 if len(avail) > 1 else None
        width = _bp(r["high_d0"], r["low_d0"])
        rows.append({
            "kind": r["kind"], "maturity": r["maturity"], "selic_code": r["selic_code"], "years": r["_years"], "date": r["date"],
            "bid_rate": r["bid_rate"], "ask_rate": r["ask_rate"], "rate": r["rate"], "pu": r["pu"], "std": r["std"],
            "low_d0": r["low_d0"], "high_d0": r["high_d0"], "interval_bp": width, "bid_ask_bp": _bp(r["bid_rate"], r["ask_rate"]),
            "td_buy_rate": t.get("buy_rate"), "td_sell_rate": t.get("sell_rate"), "td_buy_price": t.get("buy_price"),
            "td_sell_price": t.get("sell_price"), "td_date": t.get("date"), "td_name": t.get("name"),
            "model_rate": model, "residual_bp": _bp(r["rate"], model), "composite_rate": comp,
            "composite_pu": price(comp), "bid_pu": price(r["bid_rate"]), "ask_pu": price(r["ask_rate"]), "vna_implied": vna,
            "dispersion_bp": disp, "sources_used": len(avail), "confidence": confidence(width, disp),
            "computed": ["model_rate", "residual_bp", "composite_rate", "composite_pu", "bid_pu", "ask_pu", "vna_implied",
                         "dispersion_bp", "confidence"],
        })
    rows.sort(key=lambda x: (list(FAMILY).index(x["kind"]) if x["kind"] in FAMILY else 9, x["maturity"]))
    return rows, {f: ({**v, "beta": v.get("beta")} if v else None) for f, v in fits.items()}


def tpf() -> dict:
    a = anbima_tpf.latest()
    td, td_meta = _td_latest()
    rows, fits = tpf_rows(a["rows"], td)
    return {"kind": "TPF", "date": a["date"], "rows": rows, "models": fits,
            "sources": [{"id": "anbima", "source": a["source"], "url": a["url"], "ingested_at": a["ingested_at"], "stale": a["stale"],
                         "fields": "bid_rate, ask_rate, rate, pu, std, low_d0, high_d0"},
                        {"id": "td", **td_meta, "fields": "td_buy_rate, td_sell_rate, td_buy_price, td_sell_price"},
                        {"id": "model", "source": "Nelson-Siegel (calculado / computed)", "fields": "model_rate, residual_bp"}],
            "source": f"{a['source']} + {td_meta.get('source')}", "url": a["url"], "ingested_at": a["ingested_at"],
            "stale": a["stale"], "fixture": a["fixture"]}


# ------------------------------------------------------------------ DEB

DEB_FIXTURE = [
    ("AAAA11", "EMPRESA A S.A.", 3, "DI + 1,2000%", 1.25, 1.15, 1.20, 1.10, 1.30, 1010.5, 101.0, 600),
    ("BBBB12", "EMPRESA B S.A.", 5, "DI + 1,6500%", 1.70, 1.60, 1.66, 1.50, 1.80, 998.2, 99.8, 950),
    ("CCCC13", "EMPRESA C S.A.", 7, "DI + 2,1000%", 2.15, 2.05, 2.09, 1.95, 2.25, 1003.0, 100.3, 1250),
    ("DDDD14", "EMPRESA D S.A.", 2, "DI + 0,9500%", 1.00, 0.90, 0.95, 0.85, 1.05, 1001.0, 100.1, 420),
    ("EEEE15", "EMPRESA E S.A.", 9, "IPCA + 6,8000%", 7.05, 6.95, 7.00, 6.80, 7.20, 1205.0, 98.5, 1500),
    ("FFFF16", "EMPRESA F S.A.", 6, "IPCA + 6,5000%", 6.75, 6.65, 6.70, 6.50, 6.90, 1150.0, 99.2, 1100),
    ("GGGG17", "EMPRESA G S.A.", 4, "IPCA + 6,2000%", 6.55, 6.45, 6.50, 6.30, 6.70, 1100.0, 99.6, 780),
    ("HHHH18", "EMPRESA H S.A.", 12, "IPCA + 7,0000%", 7.25, 7.15, 7.20, 7.00, 7.40, 1300.0, 97.9, 1800),
    ("IIII19", "EMPRESA I S.A.", 3, "106,0000% do DI", 106.5, 105.5, 106.0, 105.0, 107.0, 1005.0, 100.5, 620),
]


def _deb_fixture() -> tuple[dict[str, dict], str]:
    today = date.today()
    out = {}
    for code, name, y, label, bid, ask, rate, lo, hi, pu, pct, dur in DEB_FIXTURE:
        out[code] = {"code": code, "date": today.isoformat(), "name": name, "maturity": date(today.year + y, 6, 15).isoformat(),
                     "index_label": label, "bid": bid, "ask": ask, "rate": rate, "std": 0.01, "rate_min": lo, "rate_max": hi,
                     "pu": pu, "pct_par": pct, "duration": dur, "pct_reune": None, "ntnb_ref": None}
    return out, today.isoformat()


def deb_rows(anb: dict[str, dict], q: str = "", family: str | None = None, limit: int = MAX_ROWS) -> tuple[list[dict], dict]:
    recs = []
    for r in anb.values():
        fam = kind_of_label(r.get("index_label"))
        if fam is None or r.get("rate") is None:
            continue
        recs.append((r, fam, (r.get("duration") or 0) / 252 or None))
    by_fam: dict[str, list[tuple[float, float]]] = {}
    for r, fam, d in recs:
        if d:
            by_fam.setdefault(fam, []).append((d, r["rate"]))
    fits = {f: ns_fit(p) for f, p in by_fam.items()}
    qq = (q or "").strip().upper()
    out = []
    for r, fam, d in recs:
        if family and fam != family:
            continue
        if qq and qq not in r["code"].upper() and qq not in (r.get("name") or "").upper():
            continue
        model = ns_eval(fits.get(fam), d)
        amid = mid(r.get("bid"), r.get("ask"))
        comp = composite([r["rate"], amid, model])
        avail = [x for x in (r["rate"], amid, model) if x is not None]
        disp = (max(avail) - min(avail)) * 100 if len(avail) > 1 else None
        width = _bp(r.get("rate_max"), r.get("rate_min"))
        pu_c = None
        if fam != "di_pct" and r.get("pu") and d and comp is not None:
            base = r["rate"] / 100 if fam in ("ipca", "pre", "igpm") else 0.0
            dmod = d / (1 + base)
            pu_c = r["pu"] * (1 - dmod * (comp - r["rate"]) / 100)
        out.append({"code": r["code"], "name": r.get("name"), "maturity": r.get("maturity"), "index_label": r.get("index_label"),
                    "family": fam, "duration": d, "date": r.get("date"), "bid_rate": r.get("bid"), "ask_rate": r.get("ask"),
                    "rate": r["rate"], "rate_min": r.get("rate_min"), "rate_max": r.get("rate_max"), "pu": r.get("pu"),
                    "pct_par": r.get("pct_par"), "interval_bp": width,
                    "bid_ask_bp": _bp(r.get("bid"), r.get("ask")) if fam != "di_pct" else None,
                    "model_rate": model, "residual_bp": _bp(r["rate"], model) if fam != "di_pct" else None,
                    "composite_rate": comp, "composite_pu": pu_c, "dispersion_bp": disp if fam != "di_pct" else None,
                    "confidence": confidence(width, disp) if fam != "di_pct" else None,
                    "computed": ["model_rate", "residual_bp", "composite_rate", "composite_pu", "dispersion_bp", "confidence"]})
    out.sort(key=lambda x: (x["family"], x["duration"] is None, x["duration"] or 0))
    return out[:limit], fits


def deb(q: str = "", family: str | None = None) -> dict:
    if config.MODE == "fixtures":
        anb, d = _deb_fixture()
        errors, src = [], {"source": "FIXTURE (sintético)", "fixture": True}
    else:
        from . import debentures
        anb, d, errors = debentures.anbima_latest()
        src = {"source": debentures.ANBIMA, "url": debentures.ANBIMA_URL.format(d=(d or "").replace("-", "")[2:]), "fixture": False}
        if not anb:
            raise LookupError("ANBIMA: sem arquivo de debêntures recente / no recent debenture file" + (f" ({errors[0]})" if errors else ""))
    rows, fits = deb_rows(anb, q, family)
    return {"kind": "DEB", "date": d, "rows": rows, "count": len(rows), "models": fits, "errors": errors,
            "sources": [{"id": "anbima", **src, "fields": "bid_rate, ask_rate, rate, rate_min, rate_max, pu, pct_par, duration"},
                        {"id": "model", "source": "Nelson-Siegel por família de indexador (calculado / computed)", "fields": "model_rate, residual_bp"}],
            "source": src["source"], "url": src.get("url"), "fixture": src["fixture"]}


NOTES = [
    {"pt": "Composto = mediana das taxas disponíveis (ANBIMA indicativa, meio do bid/ask ANBIMA, meio do Tesouro Direto, modelo). Não é BVAL nem cotação firme.",
     "en": "Composite = median of the available rates (ANBIMA indicative, ANBIMA bid/ask mid, Tesouro Direto mid, model). Not BVAL nor a firm quote."},
    {"pt": "Taxa de compra/venda ANBIMA = taxas a que o painel compra e vende (compra é a taxa mais alta). Tesouro Direto é cotação de varejo.",
     "en": "ANBIMA buy/sell = rates at which the panel buys and sells (buy is the higher rate). Tesouro Direto is a retail quote."},
    {"pt": "Modelo: curva Nelson-Siegel ajustada às taxas indicativas da mesma família; resíduo positivo = título com taxa acima da curva (barato).",
     "en": "Model: Nelson-Siegel curve fitted to the same family's indicative rates; positive residual = yield above the curve (cheap)."},
    {"pt": "Confiança: alta (intervalo ANBIMA ≤ 40 bp e fontes a ≤ 10 bp), média (≤ 100 e ≤ 30 bp), baixa (resto).",
     "en": "Confidence: high (ANBIMA interval ≤ 40 bp and sources within 10 bp), medium (≤ 100 and ≤ 30 bp), low (otherwise)."},
    {"pt": "EUA: preços por CUSIP do Treasury (FedInvest) recusam clientes automáticos e cotações de dealers são pagas.",
     "en": "US: per-CUSIP Treasury prices (FedInvest) refuse automated clients and dealer quotes are paid."},
]


def h_pxam(q):
    kind = (q.get("kind") or "TPF").upper()
    if kind == "TPF":
        out = tpf()
    elif kind == "DEB":
        fam = (q.get("index") or "").lower() or None
        if fam and fam not in ("di_spread", "di_pct", "ipca", "pre", "igpm"):
            raise ValueError("index: di_spread, di_pct, ipca, pre ou igpm / index: di_spread, di_pct, ipca, pre or igpm")
        out = deb(q.get("q") or "", fam)
    else:
        raise ValueError("kind: TPF ou DEB / kind: TPF or DEB")
    out["notes"] = NOTES
    out["fetched_at"] = now_iso()
    return out


ROUTES_GET = [(r"^/api/pxam$", h_pxam)]
