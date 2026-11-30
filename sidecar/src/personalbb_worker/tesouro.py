"""Tesouro Direto vs the DU/252 engine: VNA (NTN-B, LFT) and repricing of published titles.

VNA rules, verified against the STN "Metodologia de Cálculo dos Títulos Públicos
Federais" (worked examples, liquidação 21/05/2008; cdn.tesouro.gov.br) and the
"Caderno de Fórmulas Selic", then against live data:

  NTN-B   VNA(15/m) = 1000 × IPCA_(m-1) / IPCA_(jun/2000)   — ratio of IBGE index
          numbers (número-índice), factor T-16, VNA T-6. Between the 15ths:
          VNA(s) = VNA(15/m) × (1 + IPCA_proj)^pr, projection A-2 (% a.m.),
          pro-rata exponent T-14, factor T-14, VNA T-6. pr is in CALENDAR days
          for STN / Tesouro Direto (dc/dct, the Caderno and the worked example),
          in BUSINESS days for ANBIMA's published VNA (du/dut). Both are offered
          (basis="dc" | "du"); Tesouro Direto PUs only reproduce with "dc".
          Reproduces STN: VNA 15/05/2008 1.726,926459 → 21/05/2008 1.728,461136,
          and ANBIMA 26/10/2026 4.769,669213 (du, 0,21%).
  LFT     VNA(t) = 1000 × Π(1 + SelicDia_k) over business days 01/07/2000 ≤ k < t
          (SGS 11 is already the daily rate, 8 decimals), factor A-16, VNA T-6.
          Days whose Selic is not known yet are projected with the Meta Selic
          (SGS 432): × (1 + meta)^(n/252). Reproduces STN: VNA 20/05/2008
          3.449,694215 → 21/05/2008 3.451,215345, and ANBIMA 26/10/2026
          20.160,063214.

Index numbers come from IBGE SIDRA table 1737 (variable 2266). When SIDRA is
unreachable the VNA falls back to chaining the rounded monthly % of SGS 433,
which drifts from the official index (≈ R$ 0,07 by 2026) — flagged as an
approximation in the response.

The IPCA projection for the current month is user-overridable; otherwise the
ANBIMA Comitê Macroeconômico projection (scraped from anbima.com.br VNA page)
when it covers the period, else the last published IPCA — the response says
which, and marks anything but a user/ANBIMA value as an assumption.

Routes are exposed via ROUTES_GET for app.py to mount.
"""

import json
import re
import time
from datetime import date, timedelta
from decimal import Decimal, localcontext

from . import brapifirst
from .sources import tesouro_transparente
from . import bonds, config, store
from .bonds import dround, dtrunc
from .calendar_br import add_business_days, business_days, is_business_day
from .net import SourceError, get_bytes, get_json, now_iso
from .sources import bcb, brapi_tesouro

NTNB_BASE = date(2000, 7, 15)
LFT_BASE = date(2000, 7, 1)
IPCA_BASE_MONTH = (2000, 6)       # IPCA of the month before the NTN-B data-base

SIDRA_SERIES = "SIDRA:1737"       # macro_obs key: IPCA número-índice, date YYYY-MM-01
SIDRA_SOURCE = "IBGE SIDRA 1737 (IPCA número-índice)"
SIDRA_URL = "https://apisidra.ibge.gov.br/values/t/1737/n1/all/v/2266/p/all"
CHAIN_SOURCE = "BCB SGS 433 (IPCA % a.m. encadeado — aproximação)"
SELIC_SOURCE = "BCB SGS 11 (Selic diária) / SGS 432 (Meta Selic)"
ANBIMA_SOURCE = "ANBIMA (projeção IPCA do Comitê Macroeconômico)"
ANBIMA_URL = "https://www.anbima.com.br/informacoes/vna/vna.asp"
DATA_TTL = 12 * 3600
ANBIMA_TTL = 6 * 3600


# ------------------------------------------------------------------ data (macro_obs)

def _month_key(d: str) -> tuple[int, int]:
    return int(d[:4]), int(d[5:7])


def _prev_month(y: int, m: int) -> tuple[int, int]:
    return (y - 1, 12) if m == 1 else (y, m - 1)


def _dec(v) -> Decimal:
    return Decimal(repr(v)) if isinstance(v, float) else Decimal(str(v))


def _ipca_index() -> dict[tuple[int, int], Decimal]:
    return {_month_key(r["date"]): _dec(r["value"])
            for r in store.rows("SELECT date, value FROM macro_obs WHERE series=? AND value IS NOT NULL", (SIDRA_SERIES,))}


def _ipca_monthly() -> dict[tuple[int, int], Decimal]:
    return {_month_key(r["date"]): _dec(r["value"])
            for r in store.rows("SELECT date, value FROM macro_obs WHERE series='SGS:433' AND value IS NOT NULL")}


def _selic_daily(before: date) -> list[tuple[date, Decimal]]:
    rows = store.rows("SELECT date, value FROM macro_obs WHERE series='SGS:11' AND value IS NOT NULL AND date>=? AND date<?"
                      " ORDER BY date", (LFT_BASE.isoformat(), before.isoformat()))
    return [(date.fromisoformat(r["date"]), _dec(r["value"])) for r in rows]


def _selic_meta(on_or_before: date) -> Decimal | None:
    r = store.one("SELECT value FROM macro_obs WHERE series='SGS:432' AND value IS NOT NULL AND date<=? ORDER BY date DESC LIMIT 1",
                  (on_or_before.isoformat(),))
    return _dec(r["value"]) if r else None


def _fresh(key: str, ttl: float) -> bool:
    v = store.kv_get(key)
    return bool(v) and time.time() - float(v.split("|")[0]) < ttl


def _years_since(d: date) -> int:
    return (date.today() - d).days // 365 + 2


def _ensure_sgs(code: str, since: date) -> None:
    """Make sure macro_obs holds SGS `code` back to `since` (BCB windows are 10 years)."""
    first = store.one("SELECT min(date) AS d FROM macro_obs WHERE series=?", (f"SGS:{code}",))["d"]
    if first is None or first > since.isoformat():
        bcb._fetch(code, _years_since(since))
    else:
        bcb.series(code, 1)  # TTL-governed refresh of the recent window


def refresh_ipca() -> list[str]:
    """Fetch IPCA index numbers (SIDRA) or, failing that, SGS 433. Returns notes on failures."""
    if config.MODE == "fixtures":
        return []
    notes = []
    if not _fresh("tesouro:sidra1737", DATA_TTL):
        try:
            data = get_json(SIDRA_URL, "IBGE SIDRA", timeout=60)
            ingested = now_iso()
            out = []
            for row in data[1:]:  # first row is the header
                p, v = row.get("D3C") or "", row.get("V")
                try:
                    out.append((SIDRA_SERIES, f"{p[:4]}-{p[4:6]}-01", float(v), SIDRA_SOURCE, ingested))
                except (TypeError, ValueError):
                    continue
            if out:
                conn = store.db()
                conn.executemany("INSERT OR REPLACE INTO macro_obs VALUES (?,?,?,?,?)", out)
                conn.commit()
                store.kv_set("tesouro:sidra1737", f"{time.time()}|{ingested}")
        except SourceError as e:
            notes.append(f"SIDRA: {e}")
    if not _ipca_index():
        try:
            _ensure_sgs("433", date(2000, 7, 1))
        except SourceError as e:
            notes.append(str(e))
    return notes


def refresh_selic() -> list[str]:
    if config.MODE == "fixtures":
        return []
    notes = []
    for code in ("11", "432"):
        try:
            _ensure_sgs(code, date(2000, 7, 3) if code == "11" else date.today() - timedelta(days=400))
        except SourceError as e:
            notes.append(str(e))
    return notes


def anbima_projection(force: bool = False) -> dict | None:
    """ANBIMA's IPCA projection for the current NTN-B period (None when unavailable)."""
    if config.MODE == "fixtures":
        return None
    cached = store.kv_get("tesouro:anbima_vna")
    if cached and not force and time.time() - float(cached.split("|", 1)[0]) < ANBIMA_TTL:
        return json.loads(cached.split("|", 1)[1]) or None
    try:
        html = get_bytes(ANBIMA_URL, "ANBIMA", timeout=30).decode("latin-1")
    except SourceError:
        return None
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "|", html).replace("&nbsp;", " "))
    text = re.sub(r"(\|\s*)+", "|", text)
    # NTN-B row: |760199|4.769,669213|0,21|P|26/10/2026|  (código Selic, VNA, IPCA %, P/F, válido a partir de)
    m = re.search(r"\|760199\|([\d.]+,\d+)\|(-?\d+,\d+)\|([PF])\|(\d{2}/\d{2}/\d{4})", text)
    out = None
    if m:
        d, mo, y = m.group(4).split("/")
        out = {"vna": float(m.group(1).replace(".", "").replace(",", ".")),
               "ipca_pct": float(m.group(2).replace(",", ".")), "flag": m.group(3),
               "valid_from": f"{y}-{mo}-{d}", "source": ANBIMA_SOURCE, "ingested_at": now_iso()}
    store.kv_set("tesouro:anbima_vna", f"{time.time()}|{json.dumps(out)}")
    return out


# ------------------------------------------------------------------ VNA

def project_ntnb(vna_anchor, ipca_pct, num: int, den: int) -> Decimal:
    """VNA(15th) × (1 + IPCA%)^(num/den): projection A-2, exponent T-14, factor T-14, VNA T-6."""
    with localcontext() as ctx:
        ctx.prec = 40
        if not num:
            return dtrunc(_dec(vna_anchor), 6)
        fac = dtrunc((1 + dround(_dec(ipca_pct), 2) / 100) ** dtrunc(Decimal(num) / den, 14), 14)
        return dtrunc(dtrunc(_dec(vna_anchor), 6) * fac, 6)


def project_lft(vna_known, selic_pct_aa, n: int) -> Decimal:
    """VNA × (1 + Selic a.a.)^(n/252): exponent T-14, factor A-16, VNA T-6."""
    with localcontext() as ctx:
        ctx.prec = 40
        if not n:
            return dtrunc(_dec(vna_known), 6)
        fac = dround((1 + _dec(selic_pct_aa) / 100) ** dtrunc(Decimal(n) / 252, 14), 16)
        return dtrunc(dtrunc(_dec(vna_known), 6) * fac, 6)


def _anchor(settle: date) -> tuple[date, date]:
    """The 15th on/before settle and the following 15th (NTN-B update dates)."""
    a = date(settle.year, settle.month, 15)
    if settle.day < 15:
        y, m = _prev_month(settle.year, settle.month)
        a = date(y, m, 15)
    y, m = (a.year + 1, 1) if a.month == 12 else (a.year, a.month + 1)
    return a, date(y, m, 15)


def vna_ntnb(settle: date, ipca_proj: float | None = None, basis: str = "dc", as_of: date | None = None,
             anbima: dict | None = None) -> dict:
    """NTN-B / NTN-B Principal VNA on `settle` (pure: reads macro_obs, no network).

    ipca_proj: % a.m. for the current period (user override). Otherwise the
    closed IPCA if already in the data (and released by `as_of`), else ANBIMA's
    projection (`anbima`, when it covers this period), else the last IPCA.
    """
    if basis not in ("dc", "du"):
        raise ValueError("basis deve ser dc (Tesouro/STN) ou du (ANBIMA) / basis must be dc (Tesouro/STN) or du (ANBIMA)")
    if settle < NTNB_BASE:
        raise ValueError("liquidação anterior à data-base da NTN-B (15/07/2000) / settlement before the NTN-B base date (15/07/2000)")
    anchor, nxt = _anchor(settle)
    base_m = _prev_month(anchor.year, anchor.month)      # IPCA embedded in VNA(anchor)
    cur_m = (anchor.year, anchor.month)                  # IPCA accruing between the 15ths
    notes = []
    with localcontext() as ctx:
        ctx.prec = 40
        ni = _ipca_index()
        if ni.get(IPCA_BASE_MONTH) and ni.get(base_m):
            index_source = SIDRA_SOURCE
            factor = dtrunc(ni[base_m] / ni[IPCA_BASE_MONTH], 16)
            closed = (ni[cur_m] / ni[base_m]) if cur_m in ni else None
            last = (ni[base_m] / ni[_prev_month(*base_m)] - 1) * 100 if _prev_month(*base_m) in ni \
                else _ipca_monthly().get(base_m)
        else:
            monthly = _ipca_monthly()
            months = []
            y, m = 2000, 7
            while (y, m) <= base_m:
                months.append((y, m))
                y, m = (y + 1, 1) if m == 12 else (y, m + 1)
            missing = [f"{y}-{m:02d}" for y, m in months if (y, m) not in monthly]
            if missing:
                if config.MODE == "fixtures" and not monthly:
                    return _fixture_vna("NTN-B", settle)
                raise LookupError(f"IPCA ausente para {', '.join(missing[:3])}{'…' if len(missing) > 3 else ''}"
                                  " (SIDRA 1737 / SGS 433)")
            index_source = CHAIN_SOURCE
            notes.append("VNA aproximado: variações mensais SGS 433 (2 casas) encadeadas, não o número-índice IBGE")
            f = Decimal(1)
            for k in months:
                f *= 1 + monthly[k] / 100
            factor = dtrunc(f, 16)
            closed = (1 + monthly[cur_m] / 100) if cur_m in monthly else None
            last = monthly[base_m]
        vna_anchor = dtrunc(1000 * factor, 6)

        if basis == "dc":
            num, den = (settle - anchor).days, (nxt - anchor).days
        else:
            num, den = business_days(anchor, settle), business_days(anchor, nxt)
        pr = dtrunc(Decimal(num) / den, 14)

        # IBGE publishes month m around the 10th of m+1: a closed index is only "known" from then.
        released = closed is not None and (as_of is None or as_of >= date(nxt.year, nxt.month, 10))
        if ipca_proj is not None:
            proj = {"pct": float(ipca_proj), "kind": "user", "label": "projeção informada pelo usuário", "assumption": False}
            vna = project_ntnb(vna_anchor, ipca_proj, num, den)
        elif released:
            # Closed month: the exact index ratio, not a 2-decimal %, carries the pro rata (STN Fator).
            proj = {"pct": float(dround((closed - 1) * 100, 4)), "kind": "closed", "label": "IPCA fechado do mês", "assumption": False}
            vna = dtrunc(vna_anchor * dtrunc(dtrunc(closed, 16) ** pr, 14), 6) if num else vna_anchor
        elif anbima and anbima.get("ipca_pct") is not None and anbima.get("valid_from") and \
                _anchor(date.fromisoformat(anbima["valid_from"]))[0] == anchor:
            proj = {"pct": anbima["ipca_pct"], "kind": "anbima", "label": f"projeção ANBIMA ({anbima.get('flag')})", "assumption": False}
            vna = project_ntnb(vna_anchor, anbima["ipca_pct"], num, den)
        elif last is not None:
            p = dround(last, 2)
            proj = {"pct": float(p), "kind": "last", "assumption": True,
                    "label": "PREMISSA: último IPCA publicado repetido como projeção do mês"}
            vna = project_ntnb(vna_anchor, p, num, den)
        else:
            raise LookupError("sem IPCA para projetar o mês corrente / no IPCA to project the current month")
    return {"kind": "NTN-B", "settle": settle.isoformat(), "vna": float(vna),
            "anchor": {"date": anchor.isoformat(), "vna": float(vna_anchor), "ipca_month": f"{base_m[0]}-{base_m[1]:02d}"},
            "next_anchor": nxt.isoformat(), "projection": {**proj, "month": f"{cur_m[0]}-{cur_m[1]:02d}"},
            "pro_rata": {"basis": basis, "num": num, "den": den, "exponent": float(pr)},
            "index_source": index_source, "base": {"date": NTNB_BASE.isoformat(), "vna": 1000.0},
            "truncation": "fator T-16 · pro rata T-14 · projeção A-2 · VNA T-6", "notes": notes,
            "method_ref": "STN Metodologia de Cálculo (2024) / Caderno de Fórmulas Selic"}


def vna_lft(settle: date, selic_proj: float | None = None, as_of: date | None = None) -> dict:
    """LFT VNA on `settle` (pure). Selic of days ≥ as_of (or missing) is projected with the Meta Selic."""
    if settle <= LFT_BASE:
        raise ValueError("liquidação anterior à data-base da LFT (01/07/2000) / settlement before the LFT base date (01/07/2000)")
    cutoff = min(settle, as_of) if as_of else settle
    days = _selic_daily(cutoff)
    if not days:
        if config.MODE == "fixtures":
            return _fixture_vna("LFT", settle)
        raise LookupError("Selic diária (SGS 11) ausente / daily Selic (SGS 11) missing")
    if days[0][0] > add_business_days(LFT_BASE - timedelta(days=1), 1):
        raise LookupError(f"Selic diária (SGS 11) começa em {days[0][0]}, precisa desde 01/07/2000 / daily Selic (SGS 11) starts on {days[0][0]}, needed from 01/07/2000")
    with localcontext() as ctx:
        ctx.prec = 40
        c = Decimal(1)
        for _, v in days:
            c *= 1 + v / 100
        known = dtrunc(1000 * dround(c, 16), 6)
        known_at = add_business_days(days[-1][0], 1)   # VNA including the last known Selic
        n = business_days(known_at, settle)
        proj = None
        vna = known
        if n > 0:
            meta = _dec(selic_proj) if selic_proj is not None else _selic_meta(cutoff)
            if meta is None:
                raise LookupError("Meta Selic (SGS 432) ausente para projetar / Selic target (SGS 432) missing for the projection")
            vna = project_lft(known, meta, n)
            proj = {"pct_aa": float(meta), "days": n, "kind": "user" if selic_proj is not None else "meta",
                    "label": "Selic informada pelo usuário" if selic_proj is not None else "Meta Selic (SGS 432) nos dias sem Selic divulgada"}
    return {"kind": "LFT", "settle": settle.isoformat(), "vna": float(vna),
            "known": {"date": known_at.isoformat(), "vna": float(known), "last_selic_day": days[-1][0].isoformat()},
            "projection": proj, "index_source": SELIC_SOURCE, "base": {"date": LFT_BASE.isoformat(), "vna": 1000.0},
            "truncation": "fator acumulado A-16 · VNA T-6", "notes": [],
            "method_ref": "STN Metodologia de Cálculo (2024) / Caderno de Fórmulas Selic"}


def _fixture_vna(kind: str, settle: date) -> dict:
    return {"kind": kind, "settle": settle.isoformat(), "vna": brapi_tesouro.FIXTURE_VNA[kind], "projection": None,
            "index_source": brapi_tesouro.FIXTURE_SOURCE, "notes": ["FIXTURE: VNA sintético constante"],
            "truncation": None, "method_ref": None}


def vna(kind: str, settle: date, ipca_proj: float | None = None, selic_proj: float | None = None,
        basis: str = "dc", as_of: date | None = None, anbima: dict | None = None) -> dict:
    kind = kind.upper()
    if kind in ("NTN-B", "NTN-B-P"):
        return {**vna_ntnb(settle, ipca_proj, basis, as_of, anbima), "kind": kind}
    if kind == "LFT":
        return vna_lft(settle, selic_proj, as_of)
    raise ValueError("kind deve ser NTN-B, NTN-B-P ou LFT / kind must be NTN-B, NTN-B-P or LFT")


# ------------------------------------------------------------------ comparison

def _side(kind: str, maturity: date, rate_pct, published, settle: date, vna_value) -> dict:
    """Engine PU (STN method) at the published rate vs the published PU."""
    if rate_pct is None or published is None:
        return {"settle": settle.isoformat(), "engine_pu": None, "published_pu": published, "diff": None, "diff_bp": None}
    r = bonds.price(kind, maturity, rate_pct / 100, settle, vna_value, method="stn")
    simple = bonds.price(kind, maturity, rate_pct / 100, settle, vna_value)["pu"]
    pu = r["pu"]
    diff = round(pu - published, 6) if pu is not None else None
    out = {"settle": settle.isoformat(), "engine_pu": pu, "engine_pu_simple": simple, "quote": r["quote"],
           "published_pu": published, "diff": diff, "diff_bp": round(diff / published * 1e4, 4) if diff is not None else None,
           # Tesouro Direto PUs are the engine PU truncated to cents: 0 ≤ engine − published < 0.01.
           "within_truncation": diff is not None and -1e-9 <= diff < 0.01 - 1e-9}
    if kind == "LFT" and r["quote"] and vna_value:
        # Selic spreads are published with 2 decimals but priced with more: back out the rate instead.
        implied = bonds.yield_from_price(kind, maturity, published / vna_value * 100, settle) * 100
        out["implied_rate"] = round(implied, 4)
        out["rate_consistent"] = abs(implied - rate_pct) <= 0.005 + 1e-6
    return out


def _stn_snapshot(symbols=None):
    out = tesouro_transparente.titles()
    rows = []
    for item in out["titles"].values():
        base = max(item["rows"])
        if symbols is None and (date.today() - date.fromisoformat(base)).days > 7:
            continue
        symbol = tesouro_transparente.slug(item["name"], item["maturity"])
        if symbols is not None and symbol not in symbols:
            continue
        buy_rate, sell_rate, buy_price, sell_price, base_price = item["rows"][base]
        rows.append(brapi_tesouro._title({
            "symbol": symbol, "bondType": item["name"], "maturityDate": item["maturity"],
            "indexer": {"LFT": "selic", "LTN": "prefixado", "NTN-F": "prefixado", "NTN-B": "ipca",
                        "NTN-B-P": "ipca", "NTN-B1": "ipca", "NTN-C": "igpm"}.get(item["kind"]),
            "couponType": "semestral" if "Juros Semestrais" in item["name"] else "zero",
            "baseDate": base, "durationDays": (date.fromisoformat(item["maturity"]) - date.fromisoformat(base)).days,
            "buyRate": buy_rate, "sellRate": sell_rate, "buyPrice": buy_price,
            "sellPrice": sell_price, "basePrice": base_price,
        }))
    return {"titles": rows, "base_date": max((r["base_date"] for r in rows), default=None),
            "source": out["meta"]["source"], "ingested_at": out["meta"]["fetched_at"],
            "stale": out["meta"]["stale"]}


def current(symbols=None, force=False, filters=None):
    B = brapi_tesouro
    listing = None

    def brapi_catalog():
        if not filters:
            return B.titles(force)
        rows = [B._title(row) for row in B._fetch_list(filters)]
        return {"titles": rows, "base_date": max((r["base_date"] or "" for r in rows), default=None),
                "source": B.SOURCE, "ingested_at": None, "stale": False}

    def original_catalog():
        out = B.fixture_titles() if config.MODE == "fixtures" else _stn_snapshot(symbols)
        if filters:
            rows = [r for r in out["titles"] if
                    (not filters.get("search") or filters["search"].casefold() in r["name"].casefold()) and
                    (not filters.get("indexer") or r["indexer"] == filters["indexer"]) and
                    (not filters.get("couponType") or r["coupon_type"] == filters["couponType"])]
            fields = {"symbol": "symbol", "bondType": "name", "maturityDate": "maturity", "durationDays": "duration_days",
                      "baseDate": "base_date", **{k: v for k, v in B.PRICE_FIELDS.items() if k != "baseDate"}}
            field = fields.get(filters.get("sortBy"), "maturity")
            rows.sort(key=lambda r: (r[field] is not None, r[field]), reverse=filters.get("sortOrder") == "desc")
            out["titles"] = rows
        return out

    def catalog():
        nonlocal listing
        if listing is None:
            listing = brapifirst.prefer(brapi_catalog, original_catalog, "Tesouro list",
                                        usable=lambda d: (filters or bool(d["titles"])) and not d["stale"])
        return listing

    def primary():
        wanted = symbols or [r["symbol"] for r in catalog()["titles"]]
        if not wanted:
            return catalog()
        results = {row["symbol"]: row for row in B.indicators(wanted)}
        if any(symbol not in results for symbol in wanted):
            return {"titles": []}
        rows = [results[symbol] for symbol in wanted]
        if not rows:
            return {"titles": []}
        return {"titles": rows, "base_date": max((r["base_date"] or "" for r in rows), default=None),
                "source": B.SOURCE, "ingested_at": None, "stale": False}

    def fallback():
        out = catalog()
        if symbols is None:
            return out
        rows = [r for r in out["titles"] if r["symbol"] in symbols]
        missing = set(symbols) - {r["symbol"] for r in rows}
        if missing and config.MODE != "fixtures" and out["source"] != tesouro_transparente.SOURCE:
            try:
                original = _stn_snapshot(missing)
            except SourceError:
                if not rows:
                    raise
            else:
                rows.extend(original["titles"])
                if original["titles"]:
                    out = {**out, "source": f"{out['source']} + {original['source']}"}
        return {**out, "titles": rows, "base_date": max((r["base_date"] for r in rows if r["base_date"]), default=None)}

    return brapifirst.prefer(primary, fallback, "Tesouro indicators", usable=lambda d: bool(d["titles"]))


def compare(symbol: str | None = None, ipca_proj: float | None = None, force: bool = False, filters: dict | None = None) -> dict:
    """Reprice every Tesouro Direto title with bonds.price (STN method) at its published rates."""
    td = current([symbol] if symbol else None, force, filters)
    notes = []
    fixtures = config.MODE == "fixtures"
    if not fixtures:
        notes += refresh_ipca() + refresh_selic()
    anbima = anbima_projection() if not fixtures and ipca_proj is None else None
    rows = []
    vna_cache: dict[tuple, dict] = {}

    def vna_for(kind, settle, base):
        key = (kind, settle)
        if key not in vna_cache:
            try:
                if fixtures:
                    vna_cache[key] = _fixture_vna("NTN-B" if kind.startswith("NTN-B") else kind, settle)
                else:
                    vna_cache[key] = vna(kind, settle, ipca_proj, None, "dc", base, anbima)
            except LookupError as e:
                vna_cache[key] = {"vna": None, "error": str(e)}
        return vna_cache[key]

    for t in td["titles"]:
        if symbol and t["symbol"] != symbol:
            continue
        row = {**t, "buy": None, "sell": None}
        if t["supported"] and t["maturity"] and t["base_date"]:
            kind, mat, base = t["kind"], date.fromisoformat(t["maturity"]), date.fromisoformat(t["base_date"])
            # Verified on live data: compra liquida D+1, venda (resgate) em D+0.
            s_buy, s_sell = add_business_days(base, 1), base if is_business_day(base) else add_business_days(base, 1)
            vb = vs = None
            if kind not in ("LTN", "NTN-F"):
                vb, vs = vna_for(kind, s_buy, base), vna_for(kind, s_sell, base)
            row["buy"] = {**_side(kind, mat, t["buy_rate"], t["buy_price"], s_buy, vb and vb["vna"]),
                          "vna": vb and vb["vna"]}
            row["sell"] = {**_side(kind, mat, t["sell_rate"], t["sell_price"], s_sell, vs and vs["vna"]),
                           "vna": vs and vs["vna"]}
        rows.append(row)

    summary = {}
    for r in rows:
        for side in ("buy", "sell"):
            s = r.get(side)
            if not s or s.get("diff") is None:
                continue
            k = summary.setdefault(r["kind"], {"n": 0, "max_abs_diff": 0.0, "max_abs_bp": 0.0, "within_truncation": 0})
            k["n"] += 1
            k["max_abs_diff"] = max(k["max_abs_diff"], abs(s["diff"]))
            k["max_abs_bp"] = max(k["max_abs_bp"], abs(s["diff_bp"]))
            k["within_truncation"] += bool(s["within_truncation"])
            if "rate_consistent" in s:
                k["rate_consistent"] = k.get("rate_consistent", 0) + bool(s["rate_consistent"])
    vnas = {f"{k[0]}@{k[1].isoformat()}": v for k, v in vna_cache.items()}
    return {"titles": rows, "summary": summary, "vna": vnas, "base_date": td["base_date"],
            "settlement": {"buy": "D+1 (compra)", "sell": "D+0 (venda/resgate)"},
            "method": "bonds.price(method='stn') — STN Tabela 3; PU publicado = PU motor truncado em centavos",
            "lft_note": "Tesouro Selic: taxas publicadas com 2 casas (o PU usa mais) — validar pela taxa implícita (implied_rate)",
            "anbima": anbima, "source": td["source"], "ingested_at": td["ingested_at"], "stale": td["stale"],
            "error": td.get("error"), "notes": notes,
            **{k: td[k] for k in ("source_used", "brapi_error") if k in td}}


# ------------------------------------------------------------------ routes

def _float(q: dict, key: str) -> float | None:
    v = q.get(key)
    return float(v.replace(",", ".")) if v not in (None, "") else None


def h_tesouro(q):
    filters = {k: q[k] for k in brapi_tesouro.LIST_FILTERS if q.get(k) and k not in ("page", "limit")}
    return compare(q.get("title") or None, _float(q, "ipca_proj"), q.get("refresh") == "1", filters)


def h_history(q):
    if q.get("symbols") or q.get("scope") or q.get("tickers"):
        key = "symbols" if q.get("symbols") else "tickers"
        symbols, scope = brapifirst.scope_tickers(q, key)
        if scope == "portfolio":
            symbols = [symbol for symbol in symbols if symbol.startswith("TESOURO-")]
        results, errors = {}, {}
        for symbol in symbols:
            try:
                results[symbol.lower()] = h_history({
                    k: v for k, v in {**q, "title": symbol, "start": q.get("startDate") or q.get("start"),
                                       "end": q.get("endDate") or q.get("end")}.items()
                    if k not in ("symbols", "scope", "tickers")
                })
            except (SourceError, LookupError) as error:
                errors[symbol] = str(error)
        return {"results": results, "scope": scope, "errors": errors}
    if not q.get("title"):
        raise ValueError("informe title=<símbolo do título> (ex.: tesouro-prefixado-01012029) / provide title=<bond symbol> (e.g. tesouro-prefixado-01012029)")
    sort_by, sort_order = q.get("sortBy") or "baseDate", q.get("sortOrder") or "asc"
    if sort_by not in brapi_tesouro.PRICE_FIELDS or sort_order not in ("asc", "desc"):
        raise ValueError("sortBy/sortOrder inválidos")
    symbol = q["title"].strip().lower()
    start = q.get("start") or (date.today() - timedelta(days=365)).isoformat()
    end = q.get("end") or date.today().isoformat()
    if date.fromisoformat(start) > date.fromisoformat(end):
        raise ValueError("start posterior a end")

    def primary():
        return brapi_tesouro.history(symbol, start, end, q.get("refresh") == "1", sort_by, sort_order)

    def fallback():
        if config.MODE == "fixtures":
            return primary()
        out = tesouro_transparente.titles()
        item = out["titles"].get(symbol)
        if not item:
            raise LookupError(f"{symbol}: título não encontrado no Tesouro Transparente")
        keys = ("buy_rate", "sell_rate", "buy_price", "sell_price", "base_price")
        points = [{"date": day, **dict(zip(keys, values)), "source": out["meta"]["source"],
                   "ingested_at": out["meta"]["fetched_at"]} for day, values in item["rows"].items()
                  if start <= day <= end]
        brapi_tesouro.sort_points(points, sort_by, sort_order)
        return {"symbol": symbol, "name": item["name"], "kind": item["kind"], "maturity": item["maturity"],
                "points": points, "start": start, "end": end, "source": out["meta"]["source"],
                "ingested_at": out["meta"]["fetched_at"], "stale": out["meta"]["stale"]}

    return brapifirst.prefer(primary, fallback, "Tesouro history", usable=lambda d: bool(d["points"]) and not d["stale"])


def h_listing(q):
    return brapifirst.prefer(lambda: brapi_tesouro.listing(q), None)


def h_indicators(q):
    key = "symbols" if q.get("symbols") else "tickers"
    symbols, scope = brapifirst.scope_tickers(q, key)
    if scope == "portfolio":
        symbols = [symbol for symbol in symbols if symbol.startswith("TESOURO-")]
        if not symbols:
            return {"scope": scope, "titles": []}
    return {**current([symbol.lower() for symbol in symbols], q.get("refresh") == "1"), "scope": scope}


def h_vna(q):
    kind = (q.get("kind") or "NTN-B").upper()
    settle = date.fromisoformat(q["settle"]) if q.get("settle") else add_business_days(date.today(), 1)
    ipca_proj, selic_proj = _float(q, "ipca_proj"), _float(q, "selic_proj")
    notes, anbima = [], None
    if kind in ("NTN-B", "NTN-B-P"):
        notes = refresh_ipca()
        anbima = anbima_projection() if ipca_proj is None else None
    elif kind == "LFT":
        notes = refresh_selic()
    out = vna(kind, settle, ipca_proj, selic_proj, q.get("basis") or "dc", None, anbima)
    out["notes"] = out.get("notes", []) + notes
    return out


ROUTES_GET = [
    (r"^/api/tesouro/list$", h_listing),
    (r"^/api/tesouro/indicators$", h_indicators),
    (r"^/api/tesouro$", h_tesouro),
    (r"^/api/tesouro/history$", h_history),
    (r"^/api/vna$", h_vna),
]
