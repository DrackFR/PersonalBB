"""Global macro and market series ported from FinceptTerminal's data connectors (2026-11): SERIES/ECON/CALC id
prefixes beyond the original SGS / FRED / IPEA / IMF / PTAX / ECB.

  WB:      World Bank WDI            (keyless)   WB:NY.GDP.MKTP.KD.ZG.BRA
  DBN:     DBnomics                  (keyless)   DBN:IMF.IFS.M.BR.PCPI_IX  (≈90 providers: IMF, OECD, Eurostat, BIS…)
  ESTAT:   Eurostat                  (keyless)
  OECD:    OECD SDMX                 (keyless)
  BIS:     Bank for Int. Settlements (keyless)   policy rates, property prices, credit gap, EERs
  BLS:     US Bureau of Labor Stats  (key optional)
  BEA:     US Bureau of Econ. Anal.  (key)
  EIA:     US Energy Information Adm (key)
  FISCAL:  US Treasury FiscalData    (keyless)
  CFTC:    Commitments of Traders    (keyless)
  YF:      Yahoo Finance closes      (keyless, unofficial)

Each provider is one module in sources/ with the same contract: SOURCE, PREFIX, KEY (config secret name or None),
EXAMPLES [(id, pt, en)], series(code, years) -> the SERIES dict shape of ecst.ipea_series, search(text, limit) -> rows
of ecst.ipea_search's shape, test() -> str. The caller upper-cases ids, so every module restores case itself.
"""

import importlib
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout

from . import config
from .net import SourceError

# prefix -> module name under sources/. Order = order of results in ECON search and of the help text.
PROVIDERS = {
    "WB": "worldbank", "DBN": "dbnomics", "ESTAT": "eurostat", "OECD": "oecd", "BIS": "bis",
    "BLS": "bls", "BEA": "bea", "EIA": "eia", "FISCAL": "fiscaldata", "CFTC": "cftc", "YF": "yahoo",
    "CIX": "cix",  # custom indices saved in CIX
    "BRAPI": "brapi_mfx",
    "SKPI": "skpi",  # Brazilian regulator sector KPIs (SUSEP, ANAC, ANS, ANATEL, ANP E&P, CONAB)
}
SEARCH_TIMEOUT = 20  # seconds per provider inside one ECON search


def has(prefix: str) -> bool:
    return prefix.upper() in PROVIDERS


def module(prefix: str):
    return importlib.import_module(f".sources.{PROVIDERS[prefix.upper()]}", __package__)


def keyed(m) -> bool:
    """True when the provider needs no key or its key is configured."""
    key = getattr(m, "KEY", None)
    return not key or not getattr(m, "KEY_REQUIRED", True) or bool(getattr(config, key, None))


def series(src: str, code: str, years: int) -> dict:
    m = module(src)
    if not code:
        ex = ", ".join(e[0] for e in getattr(m, "EXAMPLES", [])[:2])
        raise ValueError(f"{src}: informe o código da série{f', ex.: {ex}' if ex else ''}"
                         f" / {src}: provide the series code{f', e.g. {ex}' if ex else ''}")
    return m.series(code, years)


def search(text: str, limit: int = 12) -> tuple[list[dict], dict[str, str]]:
    """Search every provider that has a search and whose key (if required) is set. Returns (rows, {source: error})."""
    mods = []
    for p in PROVIDERS:
        try:
            m = module(p)
        except ImportError as e:  # a provider module missing from a partial install must not break ECON
            mods.append((p, None, str(e)))
            continue
        if hasattr(m, "search") and keyed(m):
            mods.append((p, m, None))
    results: list[dict] = []
    errors: dict[str, str] = {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = [(p, m, pool.submit(m.search, text, limit) if m else None, err) for p, m, err in mods]
        for p, m, f, err in futs:
            name = getattr(m, "SOURCE", p) if m else p
            if err:
                errors[name] = err
                continue
            try:
                results += [r for r in (f.result(timeout=SEARCH_TIMEOUT) or []) if r.get("id")]  # yahoo.search rows without an id broke ecst.search
            except FutureTimeout:
                errors[name] = f"sem resposta em {SEARCH_TIMEOUT} s"
            except (SourceError, ValueError, LookupError, KeyError, TypeError) as e:
                errors[name] = str(e)
    return results, errors


def catalogue() -> list[dict]:
    """Prefixes, sources, key needs and worked examples — for HELP texts, APIDOC and the SOURCES panel."""
    out = []
    for p in PROVIDERS:
        try:
            m = module(p)
        except ImportError:
            continue
        out.append({"prefix": p, "source": getattr(m, "SOURCE", p), "key": getattr(m, "KEY", None),
                    "key_required": bool(getattr(m, "KEY", None)) and getattr(m, "KEY_REQUIRED", True),
                    "key_set": keyed(m),
                    "examples": [{"id": e[0], "pt": e[1], "en": e[2] if len(e) > 2 else e[1]} for e in getattr(m, "EXAMPLES", [])]})
    return out


def h_catalogue(q):
    return {"providers": catalogue()}


ROUTES_GET = [
    (r"^/api/series-catalogue$", h_catalogue),
]
