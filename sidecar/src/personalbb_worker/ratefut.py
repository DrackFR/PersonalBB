"""Rate futures across exchanges (WBF / WIR) and DV01 hedge ratios with futures and swaps (HG, FIHG / FIGH, PDH1).

Futures, keyless, delayed or end of day:
  CME / CBOT  Yahoo Finance (unofficial, delayed): Treasury futures (2Y, 5Y, 10Y, Ultra 10Y, Bond, Ultra Bond, front
              month) and the 3-month SOFR (SR3) and 30-day Fed funds (ZQ) strips by contract month.
  ICE Europe  ICE's public product pages (icefut.py, delayed, personal use): Long Gilt, Medium Gilt, Short Gilt, 3-month
              EURIBOR and 3-month SONIA strips.
  OSE (JPX)   the exchange's daily settlement-price CSV (rfr_feeds.jpx_settlements): 5, 10 and 20-year JGB futures
              and the 3-month TONA strip.
  Eurex       Bund, Bobl, Schatz, Buxl, OAT, long and short BTP: the daily settlement and open interest of the
              product pages' own data call (sources/eurex.py; end of day, personal use, 30 s between requests, so on a
              cold start the products arrive one by one and are listed as pending meanwhile).
Implied rate of a STIR future = 100 − price. Bond futures: implied yield = the yield at which a bond with the contract's
notional coupon and a typical cheapest-to-deliver term is worth the futures price (a CTD proxy: the real CTD, its
conversion factor and the repo carry are not modelled), and DV01 per contract = that bond's price change for −1 bp ×
contract size. For a hedge ratio this is the usual first approximation (DV01_CTD / CF); the result says so.

Hedge (GET /api/ratefut/hedge): a position's DV01 — typed directly, or computed from a bond (face, coupon, maturity,
yield) or a swap (notional, tenor, currency: PV01 on the day's DTCC curve) — against each hedge instrument of that
currency: number of futures contracts = −DV01 / DV01 per contract, and the swap notional with the same DV01. Inputs come
from the query (nothing is stored); the ledger is not read.
"""

import math
from datetime import date

from . import config, swapcurves as SW
from .kvcache import cached
from .net import SourceError, now_iso
from .sources import rfr_feeds as F

TTL = 900
BP = 1e-4

# id, name pt/en, exchange, currency, source spec, contract size, notional coupon %, coupon freq, CTD-proxy years
BONDS = [
    ("ZT", "Treasury 2 anos", "2-Year T-Note", "CBOT", "USD", ("yahoo", "ZT=F"), 200_000, 6.0, 2, 1.9),
    ("ZF", "Treasury 5 anos", "5-Year T-Note", "CBOT", "USD", ("yahoo", "ZF=F"), 100_000, 6.0, 2, 4.2),
    ("ZN", "Treasury 10 anos", "10-Year T-Note", "CBOT", "USD", ("yahoo", "ZN=F"), 100_000, 6.0, 2, 6.6),
    ("TN", "Ultra 10 anos", "Ultra 10-Year T-Note", "CBOT", "USD", ("yahoo", "TN=F"), 100_000, 6.0, 2, 9.5),
    ("ZB", "T-Bond", "T-Bond", "CBOT", "USD", ("yahoo", "ZB=F"), 100_000, 6.0, 2, 15.5),
    ("UB", "Ultra T-Bond", "Ultra T-Bond", "CBOT", "USD", ("yahoo", "UB=F"), 100_000, 6.0, 2, 25.5),
    ("G-SHORT", "Short Gilt", "Short Gilt", "ICE", "GBP", ("ice", 6441, 9836), 100_000, 4.0, 2, 1.6),
    ("G-MED", "Medium Gilt", "Medium Gilt", "ICE", "GBP", ("ice", 6442, 9837), 100_000, 4.0, 2, 4.2),
    ("G-LONG", "Long Gilt", "Long Gilt", "ICE", "GBP", ("ice", 6446, 9841), 100_000, 4.0, 2, 8.9),
    ("JB5", "JGB 5 anos", "5-Year JGB", "OSE", "JPY", ("jpx", "JBM"), 100_000_000, 3.0, 2, 4.1),
    ("JB10", "JGB 10 anos", "10-Year JGB", "OSE", "JPY", ("jpx", "JBL"), 100_000_000, 6.0, 2, 7.1),
    ("JB20", "JGB 20 anos (super longo)", "20-Year JGB (super-long)", "OSE", "JPY", ("jpx", "JBS"), 100_000_000, None, 2, None),
    ("FGBS", "Euro-Schatz", "Euro-Schatz", "Eurex", "EUR", ("eurex", "FGBS"), 100_000, 6.0, 1, 1.9),
    ("FGBM", "Euro-Bobl", "Euro-Bobl", "Eurex", "EUR", ("eurex", "FGBM"), 100_000, 6.0, 1, 4.7),
    ("FGBL", "Euro-Bund", "Euro-Bund", "Eurex", "EUR", ("eurex", "FGBL"), 100_000, 6.0, 1, 9.0),
    ("FGBX", "Euro-Buxl", "Euro-Buxl", "Eurex", "EUR", ("eurex", "FGBX"), 100_000, 4.0, 1, 25.0),
    ("FBTS", "Euro-BTP curto", "Short-Term Euro-BTP", "Eurex", "EUR", ("eurex", "FBTS"), 100_000, 6.0, 1, 2.5),
    ("FBTP", "Euro-BTP longo", "Long-Term Euro-BTP", "Eurex", "EUR", ("eurex", "FBTP"), 100_000, 6.0, 1, 9.0),
    ("FOAT", "Euro-OAT", "Euro-OAT", "Eurex", "EUR", ("eurex", "FOAT"), 100_000, 6.0, 1, 9.5),
]
# id, name pt/en, exchange, currency, source spec, value of 1 bp per contract
STIRS = [
    ("SR3", "SOFR 3 meses", "3-Month SOFR", "CME", "USD", ("yahoo_strip", "SR3", "CME", (3, 6, 9, 12), 12), 25.0),
    ("ZQ", "Fed funds 30 dias", "30-Day Fed Funds", "CBOT", "USD", ("yahoo_strip", "ZQ", "CBT", tuple(range(1, 13)), 12), 41.67),
    ("EURIBOR", "EURIBOR 3 meses", "3-Month EURIBOR", "ICE", "EUR", ("ice", 15275, 17455), 25.0),
    ("SONIA", "SONIA 3 meses", "3-Month SONIA", "ICE", "GBP", ("ice", 20484, 23565), 12.5),
    ("TONA", "TONA 3 meses", "3-Month TONA", "OSE", "JPY", ("jpx", "TOA3M"), 2500.0),
]
UNAVAILABLE = [("CGB", "CGB 10Y (Montréal)")]
SWAP_OF = {"USD": "USD-SOFR", "EUR": "EUR-ESTR", "GBP": "GBP-SONIA", "JPY": "JPY-TONA", "CHF": "CHF-SARON", "BRL": "BRL-CDI"}


# ------------------------------------------------------------------ bond maths (pure)

def bond_price(y: float, coupon: float, years: float, freq: int = 2) -> float:
    """Price per 100 of a bullet bond with `years` to maturity on a coupon date (y and coupon in %)."""
    n = max(1, round(years * freq))
    c, r = coupon / freq, y / 100 / freq
    if abs(r) < 1e-12:
        return c * n + 100
    v = (1 + r) ** -n
    return c * (1 - v) / r + 100 * v


def implied_yield(price: float, coupon: float, years: float, freq: int = 2) -> float | None:
    """Yield (%) at which bond_price equals `price`; None outside −5 % … 40 %."""
    lo, hi = -5.0, 40.0
    if not (bond_price(hi, coupon, years, freq) <= price <= bond_price(lo, coupon, years, freq)):
        return None
    for _ in range(100):
        mid = (lo + hi) / 2
        if bond_price(mid, coupon, years, freq) > price:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def bond_dv01(y: float, coupon: float, years: float, freq: int = 2) -> float:
    """Price change per 100 face for a 1 bp fall in yield (central difference)."""
    return (bond_price(y - 0.005, coupon, years, freq) - bond_price(y + 0.005, coupon, years, freq)) / 1.0


def bond_dv01_dated(face: float, coupon: float, maturity: date, y: float, today: date, freq: int = 2) -> float:
    """DV01 in currency of `face` of a bond (accrued ignored: the clean-price sensitivity of the remaining flows)."""
    years = (maturity - today).days / 365.25
    if years <= 0:
        raise ValueError("vencimento no passado / maturity in the past")
    k = math.ceil(years * freq - 1e-9)
    stub = years * freq - (k - 1)  # periods to the first coupon, in (0, 1]

    def price(yy):
        r = yy / 100 / freq
        return sum(((coupon / freq) + (100 if i == k - 1 else 0)) / (1 + r) ** (stub + i) for i in range(k))
    return (price(y - 0.005) - price(y + 0.005)) * face / 100


def contracts(position_dv01: float, per_contract: float | None) -> float | None:
    """Futures to trade so the hedged DV01 is zero (negative = sell)."""
    return -position_dv01 / per_contract if per_contract else None


# ------------------------------------------------------------------ fetch

def _yahoo_strip_symbols(root: str, sfx: str, months: tuple, n: int, today: date) -> list[str]:
    from .sources import yahoofut
    out, y, m = [], today.year, today.month
    while len(out) < n:
        if m in months:
            out.append(yahoofut.symbol(root, sfx, y, m))
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def _fixture() -> dict:
    today = date.today()
    bonds = {b[0]: {"last": p, "prev": p - 0.1, "date": today.isoformat(), "month": None}
             for b, p in zip(BONDS, (103.5, 107.9, 111.2, 114.0, 117.5, 121.0, 99.0, 95.7, 88.0, 104.1, 129.2, 92.5,
                                     105.2, 113.5, 124.6, 108.0, 105.2, 114.5, 112.6))}
    stirs = {s[0]: [{"month": f"{today.year + (today.month - 1 + k * 3) // 12}-{(today.month - 1 + k * 3) % 12 + 1:02d}",
                     "last": 96.0 + 0.05 * k, "prev": 96.0 + 0.05 * k - 0.01, "date": today.isoformat()} for k in range(8)] for s in STIRS}
    return {"bonds": bonds, "stirs": stirs, "errors": {}, "jpx_date": today.isoformat()}


def _load() -> dict:
    if config.MODE == "fixtures":
        return _fixture()
    errors: dict[str, str] = {}
    today = date.today()
    bonds: dict[str, dict] = {}
    stirs: dict[str, list] = {}
    # Yahoo: bond fronts and the two strips in one batch
    try:
        from .sources import yahoofut
        syms = [b[5][1] for b in BONDS if b[5][0] == "yahoo"]
        strip_syms = {s[0]: _yahoo_strip_symbols(*s[5][1:], today) for s in STIRS if s[5][0] == "yahoo_strip"}
        got, _, _ = cached("ratefut:yahoo", TTL, lambda: yahoofut.quotes(syms + [x for v in strip_syms.values() for x in v]))
        for b in BONDS:
            if b[5][0] == "yahoo" and b[5][1] in got:
                q = got[b[5][1]]
                bonds[b[0]] = {"last": q.get("last"), "prev": q.get("prev"), "date": q.get("date"), "month": q.get("expiry")}
        for sid, ss in strip_syms.items():
            stirs[sid] = [{"month": yahoofut.month_of(x), "last": got[x]["last"], "prev": got[x].get("prev"), "date": got[x].get("date")}
                          for x in ss if x in got and got[x].get("last") is not None]
    except SourceError as e:
        errors["CME"] = str(e)
    # ICE
    from .sources import icefut
    for spec_id, spec, is_bond in [(b[0], b[5], True) for b in BONDS if b[5][0] == "ice"] + [(s[0], s[5], False) for s in STIRS if s[5][0] == "ice"]:
        try:
            rows, _, _ = cached(f"ratefut:ice:{spec[1]}", TTL, lambda spec=spec: icefut.strip(spec[1], spec[2]))
            rows = [r for r in rows if r.get("last") is not None]
            if is_bond:
                if rows:
                    front = max(rows, key=lambda r: r.get("volume") or 0)
                    bonds[spec_id] = {"last": front["last"], "prev": front.get("prev"), "date": front.get("date"), "month": front["month"]}
            else:
                stirs[spec_id] = [{"month": r["month"], "last": r["last"], "prev": r.get("prev"), "date": r.get("date")} for r in rows]
        except SourceError as e:
            errors[spec_id] = str(e)
    # JPX
    jpx_date = None
    try:
        j, _, _ = cached("ratefut:jpx", 6 * 3600, F.jpx_settlements)
        jpx_date = j["date"]
        by: dict[str, list] = {}
        for r in j["rows"]:
            by.setdefault(r["product"], []).append(r)
        for b in BONDS:
            if b[5][0] == "jpx" and by.get(b[5][1]):
                front = min(by[b[5][1]], key=lambda r: r["days"] if r["days"] is not None else 9999)
                bonds[b[0]] = {"last": front["settle"], "prev": None, "date": jpx_date, "month": front["month"]}
        for s in STIRS:
            if s[5][0] == "jpx":
                stirs[s[0]] = [{"month": r["month"], "last": r["settle"], "prev": None, "date": jpx_date}
                               for r in sorted(by.get(s[5][1], []), key=lambda r: r["month"])]
    except SourceError as e:
        errors["OSE"] = str(e)
    return {"bonds": bonds, "stirs": stirs, "errors": errors, "jpx_date": jpx_date}


def eurex_quotes(records: dict) -> dict:
    """{root: quote} of the month with the most volume (else the nearest) in each Eurex record."""
    out = {}
    for root, rec in records.items():
        months = rec.get("months") or []
        if not months:
            continue
        m = max(months, key=lambda x: x.get("volume") or 0) if any(x.get("volume") for x in months) else months[0]
        prev = ((rec.get("prev") or {}).get("settle") or {}).get(m["month"])
        out[root] = {"last": m["settle"], "prev": prev, "date": rec["date"], "month": m["month"], "volume": m.get("volume"), "oi": m.get("oi")}
    return out


def _with_eurex(data: dict) -> dict:
    """`data` plus the Eurex futures, read from their own cache on every call (they may still be arriving)."""
    if config.MODE == "fixtures":
        return data
    from .sources import eurex
    errors = dict(data.get("errors") or {})
    try:
        records, pending = eurex.snapshot()
    except (SourceError, OSError) as e:
        records, pending = {}, list(eurex.PRODUCTS)
        errors["Eurex"] = str(e)
    errors.update({f"Eurex {k}": v for k, v in eurex.errors.items()})
    return {**data, "bonds": {**data["bonds"], **eurex_quotes(records)}, "errors": errors, "pending": pending}


def bond_rows(data: dict) -> list[dict]:
    out = []
    for bid, pt, en, exch, ccy, spec, size, cpn, freq, ctd in BONDS:
        q = data["bonds"].get(bid) or {}
        last = q.get("last")
        y = implied_yield(last, cpn, ctd, freq) if last is not None and cpn is not None and ctd else None
        dv = bond_dv01(y, cpn, ctd, freq) * size / 100 if y is not None else None
        out.append({"id": bid, "name": [pt, en], "exchange": exch, "currency": ccy, "last": last, "prev": q.get("prev"),
                    "chg": last - q["prev"] if last is not None and q.get("prev") is not None else None, "date": q.get("date"),
                    "month": q.get("month"), "size": size, "coupon": cpn, "ctd_years": ctd, "implied_yield": y, "dv01": dv,
                    "volume": q.get("volume"), "oi": q.get("oi"),
                    "source": {"yahoo": "Yahoo Finance", "ice": "ICE", "jpx": "JPX", "eurex": "Eurex"}[spec[0]]})
    return out


def stir_rows(data: dict) -> list[dict]:
    out = []
    for sid, pt, en, exch, ccy, spec, bpv in STIRS:
        strip = data["stirs"].get(sid) or []
        out.append({"id": sid, "name": [pt, en], "exchange": exch, "currency": ccy, "bp_value": bpv,
                    "source": {"yahoo_strip": "Yahoo Finance", "ice": "ICE", "jpx": "JPX"}[spec[0]],
                    "strip": [{**r, "implied": 100 - r["last"], "chg_bp": (r["prev"] - r["last"]) * 100 if r.get("prev") is not None else None}
                              for r in strip]})
    return out


def h_futures(q):
    """GET /api/ratefut — bond futures (implied yield, DV01) and STIR strips (implied rates) across exchanges."""
    data, _, _ = (_load(), None, None) if config.MODE == "fixtures" else cached("ratefut:all", TTL, _load)
    data = _with_eurex(data)
    return {"bonds": bond_rows(data), "stirs": stir_rows(data), "errors": data.get("errors") or {}, "jpx_date": data.get("jpx_date"),
            "unavailable": [{"id": i, "name": n} for i, n in UNAVAILABLE], "pending": data.get("pending") or [], "fixture": config.MODE == "fixtures", "fetched_at": now_iso(),
            "source": "Yahoo Finance (CME/CBOT) · ICE · Eurex · JPX",
            "note": {"pt": "Yahoo e ICE com atraso (uso pessoal); JPX = ajuste do dia anterior. Rendimento implícito e DV01 dos futuros de "
                           "títulos por um título nocional (cupom do contrato, prazo típico do mais barato para entregar): aproximação, sem "
                           "fator de conversão nem carrego. Eurex: ajuste do último pregão (uso pessoal); o Δ aparece a partir do 2º pregão lido.",
                     "en": "Yahoo and ICE delayed (personal use); JPX = previous settlement. Bond-futures implied yield and DV01 from a "
                           "notional bond (contract coupon, typical cheapest-to-deliver term): an approximation, without conversion factor "
                           "or carry. Eurex: last trading day's settlement (personal use); Δ shows from the second day read."}}


# ------------------------------------------------------------------ hedge

def _num(q, key, default=None):
    raw = (q.get(key) or "").strip().replace(",", ".")
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        raise ValueError(f"{key}: número / {key}: a number") from None


def position_dv01(q, today: date) -> tuple[float, str, dict]:
    """(DV01 in currency, currency, description) from the query: dv01=, or bond (face, coupon, maturity, yield), or swap
    (notional, tenor, side) on the day's curve."""
    ccy = (q.get("ccy") or "USD").upper()
    kind = (q.get("kind") or ("dv01" if q.get("dv01") else "bond")).lower()
    if kind == "dv01":
        dv = _num(q, "dv01")
        if dv is None:
            raise ValueError("dv01: informe o DV01 da posição / dv01: give the position's DV01")
        return dv, ccy, {"kind": "dv01", "dv01": dv}
    if kind == "bond":
        face, cpn, y = _num(q, "face", 1_000_000.0), _num(q, "coupon", 4.0), _num(q, "yield")
        mat = date.fromisoformat((q.get("maturity") or "").strip() or date(today.year + 10, today.month, min(today.day, 28)).isoformat())
        if y is None:
            raise ValueError("yield: taxa do título em % / yield: the bond's yield in %")
        dv = bond_dv01_dated(face, cpn, mat, y, today)
        return dv, ccy, {"kind": "bond", "face": face, "coupon": cpn, "maturity": mat.isoformat(), "yield": y, "dv01": dv}
    if kind == "swap":
        cid = SWAP_OF.get(ccy)
        if not cid:
            raise ValueError(f"ccy: {', '.join(SWAP_OF)}")
        s = SW.latest()
        curve = SW.built_curve(s, cid)
        tenor = (q.get("tenor") or "10Y").upper()
        if tenor not in SW.YEARS or curve is None:
            raise ValueError(f"tenor: {', '.join(t for t in SW.YEARS if SW.YEARS[t] >= 1)}")
        _, ann = SW.forward_swap(curve, 0, SW.YEARS[tenor], SW.tau_of(cid))
        if ann is None:
            raise ValueError("a curva do dia não cobre o prazo / the day's curve does not reach the tenor")
        notional = _num(q, "notional", 10_000_000.0)
        side = (q.get("side") or "receive").lower()
        dv = notional * ann * BP * (1 if side == "receive" else -1)  # receiver gains when rates fall: long duration
        return dv, ccy, {"kind": "swap", "curve": cid, "tenor": tenor, "notional": notional, "side": side, "dv01": dv, "curve_date": s["date"]}
    raise ValueError("kind: dv01, bond, swap")


def h_hedge(q):
    """GET /api/ratefut/hedge?ccy=&kind=dv01|bond|swap&… — futures contracts and swap notional that offset the DV01.
    DV01 sign: currency gained when yields fall 1 bp (a long bond is positive)."""
    today = date.today()
    dv, ccy, pos = position_dv01(q, today)
    fut = h_futures({})
    rows = []
    for b in fut["bonds"]:
        if b["currency"] == ccy and b["dv01"]:
            rows.append({"instrument": b["id"], "name": b["name"], "kind": "bond future", "exchange": b["exchange"], "per_contract": b["dv01"],
                         "contracts": contracts(dv, b["dv01"]), "price": b["last"], "implied_yield": b["implied_yield"]})
    for s in fut["stirs"]:
        if s["currency"] == ccy and s["strip"]:
            n = len(s["strip"][:8])
            rows.append({"instrument": f"{s['id']} strip ×{n}", "name": s["name"], "kind": "STIR strip", "exchange": s["exchange"],
                         "per_contract": s["bp_value"], "contracts": contracts(dv, s["bp_value"] * n) if n else None,
                         "per_strip_contracts": n, "price": None, "implied_yield": None})
    swap = None
    cid = SWAP_OF.get(ccy)
    if cid:
        try:
            s = SW.latest()
            curve = SW.built_curve(s, cid)
            swap = []
            for tenor in ("2Y", "5Y", "10Y", "30Y"):
                par, ann = SW.forward_swap(curve, 0, SW.YEARS[tenor], SW.tau_of(cid)) if curve else (None, None)
                if ann:
                    swap.append({"tenor": tenor, "par": par * 100, "pv01_per_mm": ann * BP * 1e6,
                                 "notional": abs(dv) / (ann * BP), "side": "pay" if dv > 0 else "receive"})
        except (SourceError, LookupError) as e:
            swap = None
            fut["errors"]["swap"] = str(e)
    return {"position": pos, "currency": ccy, "dv01": dv, "futures": rows, "swaps": swap, "swap_curve": cid,
            "futures_date": {"jpx": fut.get("jpx_date")}, "errors": fut["errors"], "fixture": fut["fixture"], "fetched_at": now_iso(),
            "method": {"pt": "Contratos = −DV01 da posição / DV01 por contrato (negativo = vender). Futuros de títulos: DV01 do título nocional "
                             "(aproximação do mais barato para entregar). Strip de STIR: o DV01 dividido igualmente pelos contratos listados. "
                             "Swap: nocional com a mesma PV01 na curva do dia (DTCC); pagar fixo protege uma posição comprada em duration.",
                       "en": "Contracts = −position DV01 / DV01 per contract (negative = sell). Bond futures: DV01 of the notional bond "
                             "(cheapest-to-deliver approximation). STIR strip: the DV01 split equally across the listed contracts. Swap: "
                             "notional with the same PV01 on the day's curve (DTCC); paying fixed hedges a long-duration position."}}


ROUTES_GET = [(r"^/api/ratefut$", h_futures), (r"^/api/ratefut/hedge$", h_hedge)]
