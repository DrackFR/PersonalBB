"""SND (debentures.com.br) "Mercado Secundário — Preços de Negociação": the day's debenture trades per ticker (keyless).

precosdenegociacao_e.asp?dt_ini=DD/MM/AAAA&dt_fim=DD/MM/AAAA returns a tab-separated text (latin-1) with one line per
debenture traded that day: issuer, code, ISIN, quantity, number of trades, minimum / average / maximum PU and the
average PU as % of the PU on the issue curve ("% PU da Curva"). Covers the debentures registered at B3 (balcão), the
market ANBIMA's indicative rates are taken from. The date column is printed MM/DD/YYYY; we keep the requested day.
"""

from datetime import date, timedelta

from .. import config, fixtures
from ..calendar_br import is_business_day
from ..net import SourceError, cached_file

SOURCE = "debentures.com.br (SND)"
URL = ("https://www.debentures.com.br/exploreosnd/consultaadados/mercadosecundario/precosdenegociacao_e.asp"
       "?op_exc=False&emissor=&isin=&ativo=&dt_ini={d}&dt_fim={d}")
PAGE = "https://www.debentures.com.br/exploreosnd/consultaadados/mercadosecundario/precosdenegociacao_f.asp"
TTL = 6 * 3600


def _num(s: str) -> float | None:
    s = (s or "").strip().replace(".", "").replace(",", ".")
    try:
        return float(s) if s else None
    except ValueError:
        return None


def parse(text: str, day: str) -> list[dict]:
    out = []
    for line in text.splitlines():
        p = line.split("\t")
        if len(p) < 10 or not p[2].strip():
            continue
        qty, trades = _num(p[4]), _num(p[5])
        if qty is None:  # title and header lines
            continue
        avg = _num(p[7])
        out.append({"date": day, "issuer": p[1].strip(), "code": p[2].strip(), "isin": p[3].strip(), "qty": qty,
                    "trades": int(trades) if trades is not None else None, "pu_min": _num(p[6]), "pu_avg": avg,
                    "pu_max": _num(p[8]), "pct_curve": _num(p[9]), "volume": qty * avg if avg is not None else None})
    return out


def day(d: date) -> list[dict]:
    name = d.strftime("%Y%m%d")
    ttl = TTL if d >= date.today() - timedelta(days=2) else 30 * 86400
    path, meta = cached_file(URL.format(d=d.strftime("%d/%m/%Y")), SOURCE, f"precos_{name}.txt", ttl)
    return parse(path.read_bytes().decode("latin-1"), d.isoformat()), meta


FIXTURE = [("EMPRESA A S.A.", "AAAA11", 5000, 40, 1010.0), ("EMPRESA B S.A.", "BBBB12", 2500, 25, 995.5),
           ("EMPRESA C S.A.", "CCCC13", 12000, 12, 1001.2), ("EMPRESA D S.A.", "DDDD14", 300, 3, 870.0)]


def latest(max_back: int = 8) -> dict:
    """The newest business day with trades: {"date", "rows", "source", "url", "ingested_at", "stale", "fixture"}."""
    if config.MODE == "fixtures":
        d = date.today().isoformat()
        rows = [{"date": d, "issuer": i, "code": c, "isin": None, "qty": q, "trades": n, "pu_min": p * 0.999, "pu_avg": p,
                 "pu_max": p * 1.001, "pct_curve": 100.0, "volume": q * p} for i, c, q, n, p in FIXTURE]
        return {"date": d, "rows": rows, "source": fixtures.SOURCE, "url": PAGE, "ingested_at": None, "stale": False, "fixture": True}
    d = date.today() - timedelta(days=1)
    for _ in range(max_back):
        if is_business_day(d):
            try:
                rows, meta = day(d)
            except SourceError:
                rows, meta = [], {}
            if rows:
                return {"date": d.isoformat(), "rows": rows, "source": SOURCE, "url": PAGE, "ingested_at": meta.get("fetched_at"),
                        "stale": bool(meta.get("stale")), "fixture": False}
        d -= timedelta(days=1)
    raise SourceError(SOURCE, "sem negócios de debêntures nos últimos dias / no debenture trades in the last days")


def test() -> str:
    d = latest()
    return f"{len(d['rows'])} debêntures negociadas em {d['date']}"
