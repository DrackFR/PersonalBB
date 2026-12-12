"""REIT-style classes shared by Brazilian FIIs and listed real-estate companies abroad.

Bloomberg reclassified Brazilian FIIs (Dec 2026) to follow the international convention for listed real-estate
companies and REITs. This module is that convention here: one code per property type, the same for an FII (from
brapi's segmentoAtuacao / segmentType) and for a US REIT (from its GICS sub-industry), so both can sit in one
comparison table. Pure functions, no I/O; the mapping is keyword-based and documented in docs/fiireit.md.
"""
from __future__ import annotations

import unicodedata

# code -> (pt, en, GICS-style sub-industry)
CLASSES: dict[str, tuple[str, str, str]] = {
    "IND": ("Logístico e industrial", "Industrial & logistics", "Industrial REITs"),
    "OFF": ("Lajes corporativas", "Office", "Office REITs"),
    "RET": ("Shoppings e varejo", "Retail", "Retail REITs"),
    "RES": ("Residencial", "Residential", "Residential REITs"),
    "HOT": ("Hotéis", "Hotel & resort", "Hotel & Resort REITs"),
    "HLT": ("Saúde e hospitais", "Health care", "Health Care REITs"),
    "EDU": ("Educacional", "Education", "Other Specialized REITs"),
    "AGR": ("Agro e terras", "Farmland & agribusiness", "Other Specialized REITs"),
    "DC": ("Data centers", "Data centers", "Data Center REITs"),
    "STO": ("Autoarmazenagem", "Self-storage", "Self-Storage REITs"),
    "TWR": ("Torres e infraestrutura", "Towers & infrastructure", "Telecom Tower REITs"),
    "TIM": ("Florestas", "Timber", "Timber REITs"),
    "BNK": ("Agências bancárias", "Bank branches (net lease)", "Other Specialized REITs"),
    "MTG": ("Papel (recebíveis imobiliários)", "Mortgage REIT", "Mortgage REITs"),
    "DEV": ("Desenvolvimento", "Development", "Real Estate Development"),
    "DIV": ("Híbrido / diversificado", "Diversified", "Diversified REITs"),
    "FOF": ("Fundo de fundos", "Fund of REITs", "Fund of REITs"),
    "OTH": ("Outros", "Other", "Other Specialized REITs"),
}

# Ordered: the first keyword found wins (more specific property types before generic words).
_KEYWORDS: tuple[tuple[str, str], ...] = (
    ("fundo de fundos", "FOF"), ("fof", "FOF"),
    ("titulos e val", "MTG"), ("recebiveis", "MTG"), ("cri", "MTG"), ("papel", "MTG"), ("mortgage", "MTG"),
    ("logist", "IND"), ("industrial", "IND"), ("galpo", "IND"), ("galpa", "IND"),
    ("laje", "OFF"), ("escritorio", "OFF"), ("corporativ", "OFF"), ("office", "OFF"),
    ("shopping", "RET"), ("varejo", "RET"), ("retail", "RET"), ("renda urbana", "RET"),
    ("residencial", "RES"), ("residential", "RES"), ("multi-family", "RES"), ("single-family", "RES"),
    ("hotel", "HOT"), ("hospedag", "HOT"), ("resort", "HOT"),
    ("hospital", "HLT"), ("saude", "HLT"), ("health", "HLT"),
    ("educacion", "EDU"), ("educacao", "EDU"), ("ensino", "EDU"),
    ("agro", "AGR"), ("terra", "AGR"), ("farm", "AGR"),
    ("data center", "DC"),
    ("self-storage", "STO"), ("self storage", "STO"), ("autoarmazen", "STO"),
    ("tower", "TWR"), ("torre", "TWR"), ("infraestrutura", "TWR"),
    ("timber", "TIM"), ("florest", "TIM"),
    ("agencia", "BNK"), ("banc", "BNK"),
    ("desenvolvimento", "DEV"), ("development", "DEV"), ("incorpora", "DEV"),
    ("hibrido", "DIV"), ("diversified", "DIV"), ("multicategoria", "DIV"), ("misto", "DIV"),
)

_TYPE = {"papel": "MTG", "fof": "FOF", "hibrido": "DIV"}


def _norm(s: str | None) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return " ".join(s.replace("_", " ").split())


def classify(segment: str | None, segment_type: str | None = None) -> str:
    """FII segment (brapi segmentoAtuacao) and type (papel/tijolo/hibrido/fof), or a GICS sub-industry -> class code.

    A 'papel' or 'fof' type wins over the segment (brapi files many paper funds under "Logística" or
    "Multicategoria"; their segment names the debtors' sector, not what the fund owns). Otherwise the segment decides
    when it names a property type, then 'hibrido' -> DIV; a 'tijolo' fund with an unknown segment, or nothing, is OTH.
    """
    t = _norm(segment_type)
    if t in ("papel", "fof"):
        return _TYPE[t]
    s = f" {_norm(segment)} "
    for word, code in _KEYWORDS:
        w = _norm(word)
        if (f" {w} " in s) if len(w) <= 3 else (w in s):
            return code
    return _TYPE.get(t, "OTH")


def label(code: str, lang: str = "pt") -> str:
    pt, en, _ = CLASSES.get(code, CLASSES["OTH"])
    return pt if lang == "pt" else en


def gics(code: str) -> str:
    return CLASSES.get(code, CLASSES["OTH"])[2]


def table() -> list[dict]:
    return [{"code": c, "pt": pt, "en": en, "gics": g} for c, (pt, en, g) in CLASSES.items()]
