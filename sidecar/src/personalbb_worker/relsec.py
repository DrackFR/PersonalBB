"""RELS: related securities / capital structure of one issuer.

Brazil (e.g. PETR4):
  * share classes (ON / PN / PNA / PNB / UNIT) — every B3 ticker with the same 4-letter root in
    brapi's asset list (movers.universe, read-only; fractional "…F" lots dropped), with the day's
    close / change / volume; ISIN, governance level and shares of the class from B3's
    instrument registry (BDI InstrumentsEquities, one exact-code call per class);
  * ADRs — a small hand-kept map (ADRS below). Each ADR ticker is checked against SEC's
    company_tickers list (current listing) and priced through the worker's own US route
    (h_monitor: Tiingo / Finnhub); the ADR:share ratio is shown only where known, and the
    parity (ADR × PTAX ÷ ratio vs the B3 close) is indicative (different closing times);
  * debentures — active issues of the same CNPJ in the SND file, with ANBIMA's indicative
    rate (debentures.by_cnpj); FIIs do not apply (funds, not companies);
  * listed options — number of brapi expiries per class (brapi Pro token; PETR4 is free).
United States (e.g. AAPL US): other share classes of the same SEC CIK, and B3 BDRs —
candidates from brapi's BDR list by root (AAPL -> AAPL34; irregular roots in BDR_ROOTS),
each confirmed by the issuer name in B3's registry (CrpnNm) against SEC's name.
A US-listed Brazilian ADR (e.g. PBR US) also lists its B3 share classes.

Routes are exposed via ROUTES_GET for app.py to mount.
"""

import re
import unicodedata

from . import config, markets, movers
from .net import SourceError

# B3 root -> [(ADR symbol in SEC's list, B3 class it represents or None, B3 shares per ADR or None)]
ADRS = {
    "PETR": [("PBR", "PETR3", 2), ("PBR-A", "PETR4", 2)],
    "VALE": [("VALE", "VALE3", 1)],
    "ITUB": [("ITUB", "ITUB4", 1)],
    "BBDC": [("BBD", "BBDC4", 1), ("BBDO", "BBDC3", 1)],
    "ABEV": [("ABEV", "ABEV3", 1)],
    "GGBR": [("GGB", "GGBR4", 1)],
    "CSNA": [("SID", "CSNA3", 1)],
    "SBSP": [("SBS", "SBSP3", 1)],
    "EMBJ": [("EMBJ", "EMBJ3", 4)],
    "CMIG": [("CIG", "CMIG4", 1), ("CIG-C", "CMIG3", 1)],
    "CPLE": [("ELPC", None, None)],
    "SUZB": [("SUZ", "SUZB3", 1)],
    "UGPA": [("UGP", "UGPA3", 1)],
    "TIMS": [("TIMB", "TIMS3", 5)],
    "VIVT": [("VIV", "VIVT3", 1)],
    "BRKM": [("BAK", "BRKM5", 2)],
    "SANB": [("BSBR", "SANB11", 1)],
    "AZUL": [("AZUL", None, None)],
    "AXIA": [("AXICY", None, None), ("AXIAY", None, None)],
    "MBRF": [("MBRFY", None, None)],
    "CSAN": [("CSANY", None, None)],
    "ASAI": [("ASAIY", None, None)],
}
ADR_TO_ROOT = {adr: root for root, xs in ADRS.items() for adr, _, _ in xs}
# US symbol -> B3 BDR root where it is not simply the first four letters
BDR_ROOTS = {
    "NVDA": "NVDC", "AMZN": "AMZO", "GOOGL": "GOGL", "GOOG": "GOGL", "META": "M1TA", "JPM": "JPMC", "KO": "COCA",
    "BAC": "BOAC", "WMT": "WALM", "XOM": "EXXO", "DIS": "DISB", "JNJ": "JNJB", "PG": "PGCO", "MA": "MSCD", "V": "VISA",
    "NU": "ROXO", "XP": "XPBR", "INTR": "INBR", "BRK-B": "BERK", "BRK-A": "BERK", "NKE": "NIKE", "PFE": "PFIZ",
    "PEP": "PEPB", "MCD": "MCDC", "HD": "HOME", "IBM": "IBMB", "CVX": "CHVX", "GS": "GSGI", "C": "CTGP", "UNH": "UNHH",
    "LLY": "LILY", "MRK": "MRCK", "T": "ATTB", "VZ": "VERZ", "BA": "BOEI", "CAT": "CATP", "GE": "GEOO", "F": "FDMO",
    "GM": "GMCO", "INTC": "ITLC", "AMD": "A1MD", "TXN": "TEXA", "CRM": "SSFO", "SBUX": "SBUB", "TSM": "TSMC",
    "JD": "JDCO", "UBER": "U1BE", "ABNB": "AIRB", "COIN": "C2OI", "STNE": "STOC", "LMT": "LMTB", "HON": "HONB",
    "HPQ": "HPQB", "MMM": "MMMC", "PM": "PHMO", "UPS": "UPSS", "WFC": "WFCO", "PLTR": "P2LT", "MO": "MOOO",
}
BDR_SUFFIX = re.compile(r"^[A-Z0-9]{4}3[1-9]$")
STOPWORDS = {"THE", "CIA", "CO", "INC", "CORP", "SA", "S", "A", "DE", "DO", "DA", "LTD", "PLC", "HOLDING", "HOLDINGS", "GROUP"}


def _norm_words(s: str | None) -> list[str]:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().upper()
    return [w for w in re.split(r"[^A-Z0-9]+", s) if w and w not in STOPWORDS]


def same_issuer(a: str | None, b: str | None) -> bool:
    """First significant word of two issuer names matches ('APPLE INC.' ~ 'Apple Inc.')."""
    wa, wb = _norm_words(a), _norm_words(b)
    return bool(wa and wb and wa[0] == wb[0])


def class_kind(ticker: str, spec: str | None = None) -> str | None:
    s = (spec or "").split()
    if s and s[0] in ("ON", "PN", "PNA", "PNB", "PNC", "UNT", "DRN", "CI"):
        return "UNIT" if s[0] == "UNT" else "BDR" if s[0] == "DRN" else s[0]
    m = re.match(r"^[A-Z0-9]{4}(\d{1,2})$", ticker)
    n = int(m.group(1)) if m else 0
    return {3: "ON", 4: "PN", 5: "PNA", 6: "PNB", 7: "PNC", 8: "PND", 11: "UNIT"}.get(n)


# ------------------------------------------------------------------ helpers (other modules, read-only)

def _registry(ticker: str, errors: list) -> dict | None:
    from .sources import b3_bdi
    try:
        d = b3_bdi.workday()
        t = b3_bdi.table("InstrumentsEquities", d, d, ticker, take=50, max_pages=1)
    except SourceError as e:
        errors.append(f"cadastro B3 {ticker}: {e}")
        return None
    return next((r for r in t["rows"] if (r.get("TckrSymb") or "").upper() == ticker.upper()), None)


def _us_quotes(symbols: list[str], errors: list) -> dict[str, dict]:
    if not symbols:
        return {}
    try:
        from .app import h_monitor  # lazy: app imports this module's routes
        rows = h_monitor({"tickers": ",".join(f"{s}.US" for s in symbols)})["rows"]
    except Exception as e:  # noqa: BLE001 — prices are context
        errors.append(f"cotações EUA: {e}")
        return {}
    return {r["ticker"].removesuffix(".US"): r for r in rows if r.get("ticker")}


def _ptax(errors: list) -> tuple[float | None, str | None]:
    try:
        from .sources import bcb
        obs = [o for o in bcb.series("1", 1)["obs"] if o.get("value")]
        return (obs[-1]["value"], obs[-1]["date"]) if obs else (None, None)
    except Exception as e:  # noqa: BLE001
        errors.append(f"PTAX: {e}")
        return None, None


def _option_expiries(ticker: str) -> int | None:
    try:
        from .sources import brapi_options
        return len(brapi_options.expirations(ticker)["expirations"])
    except Exception:  # noqa: BLE001 — no token / no options: just unknown
        return None


def _sec(symbol: str) -> dict | None:
    try:
        from .sources import edgar
        return edgar.lookup(symbol)
    except Exception:  # noqa: BLE001
        return None


# ------------------------------------------------------------------ Brazil

def br_classes(root: str, errors: list, with_options: bool = True) -> list[dict]:
    try:
        uni = movers.universe("stock")
    except SourceError as e:
        errors.append(f"lista brapi: {e}")
        uni = []
    rows = [r for r in uni if re.match(rf"^{root}\d{{1,2}}$", r.get("ticker") or "")]
    out = []
    for r in sorted(rows, key=lambda x: int(re.sub(r"\D", "", x["ticker"][4:]) or 0)):
        reg = _registry(r["ticker"], errors) or {}
        shares = reg.get("MktCptlstn")
        out.append({
            "ticker": r["ticker"], "type": "share", "kind": class_kind(r["ticker"], reg.get("SpcfctnCd")),
            "name": r.get("name"), "isin": reg.get("ISIN"), "spec": " ".join((reg.get("SpcfctnCd") or "").split()) or None,
            "governance": reg.get("CorpGovnLvlNm"), "close": r.get("close"), "change_pct": r.get("change_pct"),
            "volume": r.get("volume"), "traded": (r.get("volume") or 0) * (r.get("close") or 0) or None,
            "shares": shares, "class_value": shares * r["close"] if shares and r.get("close") else None,
            "currency": "BRL", "option_expiries": _option_expiries(r["ticker"]) if with_options else None,
            "source": "brapi (lista) + B3 cadastro",
        })
    return out


def br_rels(ticker: str) -> dict:
    from . import debentures
    t = ticker.upper()
    root = t[:4]
    errors: list[str] = []
    classes = br_classes(root, errors)
    if not classes:
        raise LookupError(f"{t}: nenhuma classe de ação com raiz {root} na lista da B3 (brapi) / {t}: no stock class with root {root} in the B3 list (brapi)")
    cnpj, name = debentures.cnpj_for(t)
    # ADRs
    adrs = []
    maps = ADRS.get(root, [])
    if maps:
        quotes = _us_quotes([a for a, _, _ in maps], errors)
        ptax, ptax_date = _ptax(errors)
        local = {c["ticker"]: c for c in classes}
        for adr, cls, ratio in maps:
            sec = _sec(adr)
            q = quotes.get(adr) or {}
            last = q.get("last")
            implied = last * ptax / ratio if last and ptax and ratio else None
            base = (local.get(cls) or {}).get("close") if cls else None
            adrs.append({"ticker": f"{adr}.US", "symbol": adr, "type": "adr", "kind": "ADR", "underlying_class": cls,
                         "ratio": ratio, "name": sec["name"] if sec else None, "sec_listed": bool(sec),
                         "close": last, "change_pct": q.get("r1d"), "volume": q.get("volume"), "date": q.get("date"),
                         "currency": "USD", "implied_brl": implied, "parity": implied / base - 1 if implied and base else None,
                         "ptax": ptax, "ptax_date": ptax_date, "error": q.get("error"),
                         "source": "SEC company_tickers + " + (q.get("source") or "—")})
    debs = []
    if cnpj:
        try:
            anb, anb_date, aerr = debentures.anbima_latest()
            errors += aerr
            for r in debentures.by_cnpj(cnpj):
                a = anb.get(r["code"]) or {}
                debs.append({"ticker": r["code"], "type": "debenture", "kind": "DEB", "indexer": a.get("index_label") or r["indexer"],
                             "maturity": r["maturity"], "issue_date": r["issue_date"], "outstanding": r["outstanding"],
                             "issue_size": r["issue_size"], "incentivized": r["incentivized"], "rate": a.get("rate"),
                             "pu": a.get("pu"), "pct_par": a.get("pct_par"), "anbima_date": anb_date if a else None,
                             "series": r["series"], "issue_no": r["issue_no"]})
            debs.sort(key=lambda x: x["maturity"] or "")
        except (SourceError, LookupError, OSError, ValueError) as e:
            errors.append(f"debêntures: {e}")
    notes = ["Classes de ação: mesma raiz de 4 letras na lista da B3 (brapi); ações/ISIN/governança do cadastro de "
             "instrumentos da B3 (BDI). Cotações com atraso.",
             "ADRs: mapa mantido à mão, conferido na lista de empresas da SEC (company_tickers); a razão ADR:ação e a "
             "paridade (ADR × PTAX ÷ razão vs fechamento na B3) são indicativas — horários de fechamento diferentes.",
             "Debêntures: emissões ativas do mesmo CNPJ no SND (debentures.com.br) com a taxa indicativa ANBIMA do "
             "último dia publicado. FIIs não se aplicam (são fundos, não emissões da companhia)."]
    if not maps:
        notes.append(f"Sem ADR conhecido para a raiz {root} no mapa interno.")
    return {"market": "BR", "ticker": t, "root": root, "name": name or classes[0].get("name"), "cnpj": cnpj,
            "classes": classes, "adrs": adrs, "bdrs": [], "debentures": debs, "errors": errors, "notes": notes,
            "source": "brapi + B3 BDI + SEC + SND/ANBIMA", "ingested_at": None}


# ------------------------------------------------------------------ United States

def us_rels(r) -> dict:
    sym = r.symbol
    errors: list[str] = []
    sec = _sec(sym)
    classes = []
    if sec:
        from . import store
        try:
            sibs = [x["ticker"] for x in store.rows("SELECT ticker FROM us_security WHERE cik=? ORDER BY ticker", (sec["cik"],))]
        except Exception:  # noqa: BLE001 — SEC list not loaded in this state dir
            sibs = []
        sibs = sibs or [sym]
        quotes = _us_quotes(sibs[:8], errors)
        for s in sibs[:8]:
            q = quotes.get(s) or {}
            classes.append({"ticker": f"{s}.US", "symbol": s, "type": "share", "kind": "classe EUA", "name": sec["name"],
                            "close": q.get("last"), "change_pct": q.get("r1d"), "volume": q.get("volume"),
                            "currency": "USD", "error": q.get("error"), "self": s == sym})
    root = BDR_ROOTS.get(sym) or (sym[:4] if len(sym) >= 4 and sym.isalnum() else None)
    bdrs = []
    if root:
        try:
            uni = movers.universe("bdr")
        except SourceError as e:
            errors.append(f"lista brapi: {e}")
            uni = []
        for b in uni:
            tk = b.get("ticker") or ""
            if tk[:4] != root or not BDR_SUFFIX.match(tk):
                continue
            reg = _registry(tk, errors) or {}
            ok = same_issuer(reg.get("CrpnNm"), sec["name"] if sec else sym)
            bdrs.append({"ticker": tk, "type": "bdr", "kind": "BDR", "name": reg.get("CrpnNm") or b.get("name"),
                         "isin": reg.get("ISIN"), "confirmed": ok, "close": b.get("close"), "change_pct": b.get("change_pct"),
                         "volume": b.get("volume"), "traded": (b.get("volume") or 0) * (b.get("close") or 0) or None,
                         "currency": "BRL", "spec": " ".join((reg.get("SpcfctnCd") or "").split()) or None})
    out = {"market": "US", "ticker": r.id, "root": root, "name": sec["name"] if sec else None, "classes": classes,
           "adrs": [], "bdrs": bdrs, "debentures": [], "errors": errors, "source": "SEC + brapi + B3 BDI",
           "ingested_at": None,
           "notes": ["Classes nos EUA: tickers com o mesmo CIK na lista da SEC (pode incluir títulos que não são ações).",
                     "BDRs: candidatos pela raiz do código na lista de BDRs da B3 (brapi), confirmados pelo nome do emissor "
                     "no cadastro da B3 (CrpnNm) comparado ao nome na SEC; 'não confirmado' = nome diferente ou sem cadastro."
                     + ("" if root else " Símbolo sem raiz de BDR conhecida.")]}
    b3root = ADR_TO_ROOT.get(sym)
    if b3root:  # a Brazilian ADR: list the B3 classes behind it
        out["b3_classes"] = br_classes(b3root, errors, with_options=False)
        out["adr_of"] = next(((cls, ratio) for a, cls, ratio in ADRS[b3root] if a == sym), None)
    return out


# ------------------------------------------------------------------ routes

def h_rels(q, ticker):
    if config.MODE == "fixtures":
        raise LookupError("RELS: modo fixtures não tem a lista de ativos da B3 (fonte online) / RELS: fixtures mode does not have the B3 asset list (online source)")
    r = markets.route(ticker)
    if r is not None:
        if r.market != "US":
            raise LookupError("RELS: ações da B3 e dos EUA / RELS: B3 and US stocks")
        return us_rels(r)
    return br_rels(ticker)


ROUTES_GET = [(r"^/api/rels/([A-Za-z0-9.\-]+)$", h_rels)]
