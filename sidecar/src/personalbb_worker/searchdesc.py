"""Readable one-line descriptions for search results (the top-bar search dropdown).

describe(ticker, name, cls) -> {market, kind, kind_en, desc, desc_en}. Only what the ticker code, the stored name and
the security class tell us: B3 share-class suffixes (3 ON, 4 PN, 5 PNA, 6 PNB, 7 PNC, 8 PND, 11 unit/ETF/FII,
31-35 and 39 BDR, 1/2 subscription rights, 9/10 subscription receipts, trailing F = odd lot), option series letters,
and the market suffixes the worker serves (.US, .CRYPTO, .IDX, .CMD, .FX). Nothing is looked up; an ambiguous code
(e.g. "XXXX11" with no name hint) says so instead of guessing.
"""

import re
import unicodedata

# B3 share-class suffix -> (kind pt, kind en, long pt, long en)
_B3_SUFFIX = {
    "1": ("Direito ON", "Right (ON)", "direito de subscrição ON", "subscription right (ON)"),
    "2": ("Direito PN", "Right (PN)", "direito de subscrição PN", "subscription right (PN)"),
    "3": ("Ação ON", "Common share", "ação ordinária (ON)", "common share (ON)"),
    "4": ("Ação PN", "Preferred share", "ação preferencial (PN)", "preferred share (PN)"),
    "5": ("Ação PNA", "Preferred A", "ação preferencial classe A (PNA)", "class A preferred share (PNA)"),
    "6": ("Ação PNB", "Preferred B", "ação preferencial classe B (PNB)", "class B preferred share (PNB)"),
    "7": ("Ação PNC", "Preferred C", "ação preferencial classe C (PNC)", "class C preferred share (PNC)"),
    "8": ("Ação PND", "Preferred D", "ação preferencial classe D (PND)", "class D preferred share (PND)"),
    "9": ("Recibo ON", "Receipt (ON)", "recibo de subscrição ON", "subscription receipt (ON)"),
    "10": ("Recibo PN", "Receipt (PN)", "recibo de subscrição PN", "subscription receipt (PN)"),
}
_BDR = ("BDR", "BDR", "BDR (recibo de ação estrangeira)", "BDR (depositary receipt)")
_BDR_ETF = ("BDR ETF", "BDR ETF", "BDR de ETF", "ETF BDR")
_UNIT = ("Unit", "Unit", "unit (certificado de ações)", "unit (share certificate)")
_FII = ("FII", "REIT (FII)", "fundo imobiliário (FII)", "real estate fund (FII)")
_FIAGRO = ("Fiagro", "Fiagro", "fundo do agronegócio (Fiagro)", "agribusiness fund (Fiagro)")
_ETF = ("ETF", "ETF", "fundo de índice (ETF)", "exchange-traded fund (ETF)")
_CODE11 = ("Unit/ETF/FII", "Unit/ETF/FII", "código 11 (unit, ETF ou FII)", "code 11 (unit, ETF or FII)")

# B3 equity code: 4 letters (+ digit in a few legacy codes) + class number, optional F (odd-lot market). BDR roots
# may carry the digit in the 2nd position instead (A1MD34 AMD, M1TA34 Meta); describe() accepts those for BDRs only.
_B3 = re.compile(r"^([A-Z]{4}|[A-Z]{3}[0-9]|[A-Z][0-9][A-Z]{2})([0-9]{1,2})(F?)$")
_BDR_NUMS = ("31", "32", "33", "34", "35", "39")
# B3 option series: root + month letter (A-L calls, M-X puts) + strike code, optional E/W suffix letters
_OPTION = re.compile(r"^([A-Z]{4})([A-X])([0-9]{1,4})([A-Z]{0,2})$")


def _norm(s: str) -> str:
    """Upper-case, accents stripped (FUNDO DE ÍNDICE -> FUNDO DE INDICE)."""
    return "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c)).upper()


def _clean(name: str | None) -> str:
    """Drop the market tag other searches append to names ("Bitcoin (cripto, USD)", "... (índice)"): chips show it."""
    return re.sub(r"\s*\((cripto[^()]*|índice|commodity|câmbio)\)$", "", (name or "").strip())


def _fund_kind(name: str, cls: str):
    """Code-11 disambiguation from the class column and name hints; None when no hint."""
    c, n = _norm(cls), _norm(name)
    if c in ("FII", "FUND_RE", "REIT") or re.search(r"\bFII\b|IMOBILIARI|REAL ESTATE", n):
        return _FII
    if c == "FIAGRO" or "FIAGRO" in n or "AGROINDUSTRIA" in n:
        return _FIAGRO
    if c == "ETF" or re.search(r"\bETF\b|ISHARES|FUNDO DE INDICE|INDEX FUND|\bIT NOW\b|\bTREND\b", n):
        return _ETF
    if c == "UNIT":
        return _UNIT
    return None


def _join(name: str, *parts: str) -> str:
    """name · parts; without a name the first part is capitalised (names keep their own case: "iShares")."""
    s = " · ".join(p for p in parts if p)
    return f"{name} · {s}" if name and s else name or s[:1].upper() + s[1:]


def _out(market: str, kind: tuple, name: str, where_pt: str, where_en: str) -> dict:
    return {"market": market, "kind": kind[0], "kind_en": kind[1],
            "desc": _join(name, kind[2], where_pt), "desc_en": _join(name, kind[3], where_en)}


def describe(ticker: str, name: str | None = None, cls: str | None = None) -> dict:
    """Market chip, kind chip and a readable one-liner (pt + en) for one search result."""
    t = (ticker or "").upper().strip()
    nm = _clean(name)
    cls = (cls or "").upper()
    sfx = t.rpartition(".")[2] if "." in t else ""

    from .sources import yahoo  # SAP.DE, 7203.T, ^N225, EURUSD=X, IDX_N225.YF: any exchange, from Yahoo
    if sfx == "YF" or yahoo.is_symbol(t):
        sym = yahoo.unescape(t[:-3] if sfx == "YF" else t)
        ex = yahoo.exchange_of(sym)
        n = _norm(nm)
        if sym.startswith("^") or cls == "INDEX":
            kind = ("Índice", "Index", "índice", "index")
        elif sym.endswith("=X") or cls == "FX":
            kind = ("Câmbio", "FX", "taxa de câmbio", "exchange rate")
        elif sym.endswith("=F") or cls == "FUT":
            kind = ("Futuro", "Future", "contrato futuro", "futures contract")
        elif cls == "ETF" or re.search(r"\bETF\b|UCITS|ISHARES|XTRACKERS|AMUNDI|LYXOR", n):
            kind = ("ETF", "ETF", "ETF", "ETF")
        else:
            kind = ("Ação", "Stock", "ação", "stock")
        if ex in ("Índice", "Câmbio", "Futuro"):
            ex = "Yahoo"
        return _out(ex, kind, nm, f"{ex} · Yahoo", f"{ex} · Yahoo")
    if sfx == "CRYPTO" or cls == "CRYPTO":
        quote = t.split(".")[0].partition("-")[2]
        return _out("Cripto", ("Cripto", "Crypto", "criptoativo" + (f" em {quote}" if quote else ""),
                               "crypto asset" + (f" in {quote}" if quote else "")), nm, "", "")
    if sfx == "IDX" or cls == "INDEX":
        return _out("Índice", ("Índice", "Index", "índice / taxa", "index / rate"), nm, "", "")
    if sfx == "CMD" or cls == "CMDTY":
        return _out("Commodity", ("Commodity", "Commodity", "commodity", "commodity"), nm, "", "")
    if sfx == "FX" or cls == "FX":
        return _out("Moeda", ("Câmbio", "FX", "taxa de câmbio", "exchange rate"), nm, "", "")
    if sfx == "US":
        n = _norm(nm)
        etf = cls == "ETF" or re.search(r"\bETF\b|ISHARES|SPDR|VANGUARD .*(INDEX|ETF)|INVESCO QQQ", n)
        kind = ("ETF", "ETF", "ETF", "ETF") if etf else ("Ação", "Stock", "ação", "stock")
        return _out("US", kind, nm, "EUA", "US")

    m = _B3.match(t)
    if m and m.group(1)[1].isdigit() and m.group(2) not in _BDR_NUMS:
        m = None  # "A1MD3": a digit in the 2nd root position is a BDR form only
    if m:
        num, odd = m.group(2), m.group(3)
        if num == "11":
            kind = _fund_kind(nm, cls) or (_UNIT if cls == "EQ" and nm and "FUND" not in _norm(nm) else _CODE11)
        elif num == "39":
            kind = _BDR_ETF
        elif num in ("31", "32", "33", "34", "35"):
            kind = _BDR
        else:
            kind = _B3_SUFFIX.get(num)
        if kind:
            if odd:
                kind = (kind[0] + " fr.", kind[1] + " odd lot", kind[2] + ", fracionário", kind[3] + ", odd lot")
            return _out("B3", kind, nm, "B3", "B3")

    m = _OPTION.match(t)
    if m and t[:4].isalpha() and len(t) >= 6:
        call = m.group(2) <= "L"
        kind = ("Opção de compra", "Call option", f"opção de compra sobre {m.group(1)}", f"call option on {m.group(1)}") if call \
            else ("Opção de venda", "Put option", f"opção de venda sobre {m.group(1)}", f"put option on {m.group(1)}")
        return _out("B3", kind, nm, "B3", "B3")

    # Unknown shape (bare macro alias, other code): the name alone, no invented class.
    return {"market": "", "kind": "", "kind_en": "", "desc": _join(nm), "desc_en": _join(nm)}
