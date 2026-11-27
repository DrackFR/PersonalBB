"""Tesouro Direto historical prices and rates, keyless, from Tesouro Transparente (STN open data, CKAN).

One CSV with the whole history (dataset "Taxas dos Títulos Ofertados pelo Tesouro Direto", from 2002; daily since
December 2004): `;`-separated, Brazilian number format, header
  Tipo Titulo;Data Vencimento;Data Base;Taxa Compra Manha;Taxa Venda Manha;PU Compra Manha;PU Venda Manha;PU Base Manha
dates DD/MM/AAAA, rates in % a.a., PUs in R$. A title is (Tipo Titulo, Data Vencimento); a title's slug is the brapi
style "tesouro-prefixado-01012029" (lower-case name, accents and "+" dropped, words joined by "-", then the maturity
DDMMAAAA), so BOND/CURVE can ask for the same symbol they use with brapi.

The file (~15 MB) sits in the download cache for 12 h (STN updates it each business day) and is parsed once per
download. Fixtures mode serves a few synthetic titles (FIXTURE).
"""

import csv
import io
import math
import random
import re
import unicodedata
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

from .. import config, fixtures
from ..calendar_br import is_business_day
from ..net import SourceError, cached_file

SOURCE = "Tesouro Transparente"
URL = ("https://www.tesourotransparente.gov.br/ckan/dataset/df56aa42-484a-4a59-8184-7676580c81e3/resource/"
       "796d2059-14e9-44e3-80c9-2d9e30b405c1/download/PrecoTaxaTesouroDireto.csv")
PAGE = "https://www.tesourotransparente.gov.br/ckan/dataset/taxas-dos-titulos-ofertados-pelo-tesouro-direto"
TTL = 12 * 3600
FIRST_NOMINAL_QUOTE = "2004-12-31"
HEADER = ("tipo titulo", "data vencimento", "data base", "taxa compra manha", "taxa venda manha", "pu compra manha",
          "pu venda manha", "pu base manha")
FIELDS = ("buy_rate", "sell_rate", "buy_price", "sell_price", "base_price")
# Public name prefix (lower-case, accent-free) -> engine kind, longest first so "com juros semestrais" wins.
KINDS = (("tesouro prefixado com juros semestrais", "NTN-F"), ("tesouro ipca+ com juros semestrais", "NTN-B"),
         ("tesouro igpm+ com juros semestrais", "NTN-C"), ("tesouro renda+", "NTN-B1"), ("tesouro educa+", "NTN-B1"),
         ("tesouro prefixado", "LTN"), ("tesouro ipca+", "NTN-B-P"), ("tesouro selic", "LFT"))


def _plain(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower().strip()


def kind_of(name: str) -> str | None:
    p = _plain(name)
    return next((k for prefix, k in KINDS if p.startswith(prefix)), None)


def slug(name: str, maturity: str) -> str:
    """("Tesouro IPCA+ com Juros Semestrais", "2035-05-15") -> "tesouro-ipca-com-juros-semestrais-15052035"."""
    y, m, d = maturity.split("-")
    return "-".join(re.findall(r"[a-z0-9]+", _plain(name))) + f"-{d}{m}{y}"


def _day(s: str) -> str:
    d, m, y = s.strip().split("/")
    return date(int(y), int(m), int(d)).isoformat()


def _num(s: str) -> float | None:
    s = s.strip()
    if not s:
        return None
    try:
        x = float(s.replace(".", "").replace(",", ".") if "," in s else s)
    except ValueError:
        raise SourceError(SOURCE, f"valor não numérico no arquivo: {s[:20]!r} / non-numeric value in the file: {s[:20]!r}") from None
    return x if math.isfinite(x) else None


def parse(data: bytes) -> dict[str, dict]:
    """{slug: {"name", "kind", "maturity", "rows": {base date: [buy_rate, sell_rate, buy_pu, sell_pu, base_pu]}}}."""
    text = data.decode("utf-8-sig", "replace")
    reader = csv.reader(io.StringIO(text), delimiter=";")
    header = [_plain(h) for h in next(reader, [])]
    if any(h not in header for h in HEADER):
        raise SourceError(SOURCE, "formato do arquivo de preços e taxas mudou: faltam colunas / prices and rates file format changed: columns missing")
    idx = [header.index(h) for h in HEADER]
    top = max(idx)
    out: dict[str, dict] = {}
    for row in reader:
        if len(row) <= top or not row[idx[0]].strip():
            continue
        name = row[idx[0]].strip()
        try:
            maturity, base = _day(row[idx[1]]), _day(row[idx[2]])
        except ValueError:
            raise SourceError(SOURCE, f"data inválida no arquivo: {row[idx[2]][:12]!r} / invalid date in the file: {row[idx[2]][:12]!r}") from None
        key = slug(name, maturity)
        title = out.setdefault(key, {"name": name, "kind": kind_of(name), "maturity": maturity, "rows": {}})
        title["rows"][base] = [_num(row[i]) for i in idx[3:]]
    if not out:
        raise SourceError(SOURCE, "arquivo de preços e taxas vazio / prices and rates file is empty")
    return out


@lru_cache(maxsize=2)
def _parsed(path: str, fetched_at: str) -> dict:
    return parse(Path(path).read_bytes())


def synthetic() -> dict[str, dict]:
    rng = random.Random(2002)
    today = date.today()
    specs = [("Tesouro Prefixado", date(today.year + 3, 1, 1), 11.5), ("Tesouro IPCA+", date(today.year + 9, 5, 15), 6.2),
             ("Tesouro IPCA+ com Juros Semestrais", date(today.year + 14, 8, 15), 6.3),
             ("Tesouro Selic", date(today.year + 4, 3, 1), 0.08)]
    out = {}
    for name, mat, rate in specs:
        rows, d, r = {}, today - timedelta(days=365 * 6), rate
        while d < today:
            if is_business_day(d):
                r = max(0.0, r + rng.gauss(0, 0.04 if rate > 1 else 0.002))
                years = (mat - d).days / 365.25
                pu = 1000 / (1 + r / 100) ** years if "Prefixado" in name else 4000 / (1 + r / 100) ** years
                rows[d.isoformat()] = [round(r, 2), round(r + 0.12, 2), round(pu, 2), round(pu * 0.998, 2), round(pu * 0.998, 2)]
            d += timedelta(days=1)
        out[slug(name, mat.isoformat())] = {"name": name, "kind": kind_of(name), "maturity": mat.isoformat(), "rows": rows}
    return out


def titles() -> dict:
    """Every title in the file plus provenance: {"titles": {slug: …}, "fixture", "meta"}."""
    if config.MODE == "fixtures":
        return {"titles": synthetic(), "fixture": True,
                "meta": {"source": fixtures.SOURCE, "url": None, "fetched_at": None, "stale": False}}
    path, meta = cached_file(URL, SOURCE, "PrecoTaxaTesouroDireto.csv", TTL)
    return {"titles": _parsed(str(path), meta["fetched_at"]), "fixture": False,
            "meta": {"source": SOURCE, "url": PAGE, "fetched_at": meta["fetched_at"], "stale": bool(meta.get("stale"))}}



def yields_asof(titles_by_id: dict, asof: str, kinds: tuple[str, ...], max_age: int = 7) -> list[dict]:
    """Quoted buy yields on or before the date, for still-live maturities, latest session first."""
    cutoff = date.fromisoformat(asof)
    start = (cutoff - timedelta(days=max_age)).isoformat()
    candidates = []
    for title in titles_by_id.values():
        if title["kind"] not in kinds or title["maturity"] <= asof:
            continue
        for day, row in title["rows"].items():
            if start <= day <= asof and row[0] is not None:
                candidates.append({"date": day, "rate": row[0], "name": title["name"], "kind": title["kind"],
                                   "maturity": title["maturity"],
                                   "tenor": (date.fromisoformat(title["maturity"]) - date.fromisoformat(day)).days / 365.25})
    return sorted(candidates, key=lambda r: (r["date"], -abs(r["tenor"] - 10), r["name"]), reverse=True)
