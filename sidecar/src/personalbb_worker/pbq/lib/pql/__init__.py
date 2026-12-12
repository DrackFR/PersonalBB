"""pql — PersonalBB query library for notebooks.

Describe what you want (data items), for which securities (a universe) and with which parameters; get tidy pandas
DataFrames back. Talks to the PersonalBB worker over HTTP only (PERSONALBB_URL); pandas is imported only when a
DataFrame or a calculation is needed.

    import pql
    pq = pql.Service()
    univ = pq.univ.members("IBOV")
    req = pql.Request(univ, {"Price": pq.data.px_last(), "P/E": pq.data.pe_ratio()})
    res = pq.execute(req)
    res[0].df()
    pql.combined_df(res)
    pq.execute("get(px_last, pe_ratio) for(members('IBOV'))")

Interactive pieces (list fields that take lists dragged from the terminal, grids, clickable matrices and charts):
pql.ui (docs/pbquant-lists.md); lists of ids: pql.lists; z-scores and sector aggregates of multiples: pql.relval;
Brazilian bond metrics and pair matrices: pql.bonds.

Reference: docs/pql.md. Help: pql.describe("px_last"), pql.search("dividend"), help(pq.data.px_last).
"""

from __future__ import annotations

from . import catalog as _catalog
from . import bonds, lists, relval, ui
from .dates import DateRange
from .errors import PandasMissing, PQLError, QueryError, WorkerNotRunning
from .model import Request, Universe
from .result import ItemResult, Response, combined_df
from .service import Service
from .transport import HttpTransport, base_url

__version__ = "1.0.0"
__all__ = ["Service", "Request", "Response", "ItemResult", "Universe", "DateRange", "combined_df", "describe",
           "search", "catalog_data", "bonds", "lists", "relval", "ui", "PQLError", "WorkerNotRunning", "QueryError", "PandasMissing", "HttpTransport",
           "base_url"]


def describe(name: str, lang: str = "en") -> str:
    """Catalogue text of a data item, a function or a universe (printed and returned). lang: 'en' or 'pt'."""
    text = _catalog.help_text(name, lang)
    print(text)
    return text


def search(text: str = "", lang: str = "en") -> list[dict]:
    """Data items, functions and universes matching every word (accent-insensitive, Portuguese and English)."""
    return _catalog.search(text, lang)


def catalog_data() -> dict:
    """The whole catalogue (catalog.json) as a dict."""
    return _catalog.load()
