"""Quarterly BCB IF.data portal files. The resource list at
https://olinda.bcb.gov.br/olinda/servico/IFDATA is public, but its
data functions returned 500 in live tests. The portal exposes the same reports
as split JSON files. Its report definitions map labels (id) to storage ids (lid).
Amounts in the raw files are BRL; the portal divides by 1000 for display.
"""

import calendar
import math
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from .. import config, fixtures
from ..kvcache import cached
from ..net import SourceError, get_json

SOURCE = "BCB IF.data"
PAGE = "https://www3.bcb.gov.br/ifdata/"
REST = PAGE + "rest/"
TTL = 86400
QUARTER_TTL = 7 * TTL
FIRST_PRUDENTIAL = 202309
# Each pair is the prudential and financial conglomerate portal key, verified
# against both the 1009 and 1005 IF.data registers. ROXO34 covers Nu Brazil.
BANKS = {
    "ITUB4": ("Itaú", 1000080099, 10069),
    "BBDC4": ("Bradesco", 1000080075, 10045),
    "BBAS3": ("Banco do Brasil", 1000080329, 49906),
    "SANB11": ("Santander Brasil", 1000080185, 30379),
    "BPAC11": ("BTG Pactual", 1000080336, 49944),
    "BRSR6": ("Banrisul", 1000080154, 30173),
    "ABCB4": ("ABC Brasil", 1000080312, 41856),
    "BMGB4": ("BMG", 1000080178, 30290),
    "ROXO34": ("Nu Brasil", 1000084693, 52058),
}
# Storage ids (lid) from the portal's Resumo, Ativo, Passivo, DRE and Capital definitions.
LEGACY = {"assets": 78182, "credit": 78183, "liabilities": 78184, "funding": 78185,
          "equity": 78186, "income": 78187}
COSIF_2025 = {"assets": 140220, "credit": 141873, "liabilities": 140244, "funding": 140239,
              "equity": 140246, "income": 141870}
CAPITAL = {"capital": 79649, "rwa": 79665, "cet1": 79659, "tier1": 79660, "basel": 79664}
RISK_AA_H = {"AA": 23350, "A": 23349, **dict(zip("BCDEFGH", range(23351, 23358)))}
RISK_C1_C5 = {f"C{i}": 148834 + i for i in range(1, 6)}
SCR_TOTAL = 24454
SCR_DEFAULT = 148834
SCR_PROBLEM = 148833


def quarter_date(period: int) -> str:
    year, month = divmod(period, 100)
    return date(year, month, calendar.monthrange(year, month)[1]).isoformat()


def _amount(data: dict, key: int) -> float | None:
    v = data.get(key)
    return v if isinstance(v, (float, int)) and not isinstance(v, bool) and math.isfinite(v) else None


def _ratio(numerator, denominator):
    return 100 * numerator / denominator if numerator is not None and denominator and denominator > 0 else None


def parse_quarter(period: int, areas: list[dict]) -> list[dict]:
    codes = {code for _, prudential, financial in BANKS.values() for code in (prudential, financial)}
    data = {}
    for area in areas:
        for entity in area["values"]:
            if entity["e"] in codes:
                data.setdefault(entity["e"], {}).update((cell["i"], cell.get("v")) for cell in entity["v"])
    modern = period >= 202503
    rows = []
    for ticker, (name, prudential, financial) in BANKS.items():
        balances = data.get(prudential, {})
        credit = data.get(prudential if modern else financial, {})
        vals = {name: _amount(balances, lid) for name, lid in (COSIF_2025 if modern else LEGACY).items()}
        capital = {name: _amount(balances, lid) for name, lid in CAPITAL.items()}
        for key in ("cet1", "tier1", "basel"):
            v = capital[key]
            capital[key] = 100 * v if v is not None else None
        risks = {name: _amount(credit, lid) for name, lid in (RISK_C1_C5 if modern else RISK_AA_H).items()}
        if vals["assets"] is None or vals["assets"] <= 0:
            # Empty templates include zeros for unreleased balance statements.
            vals = dict.fromkeys(vals)
        total = _amount(credit, SCR_TOTAL)
        if not total or total <= 0:
            total = None
            risks = dict.fromkeys(risks)
        high_risk = [risks.get(k) for k in "EFGH"]
        default = _amount(credit, SCR_DEFAULT) if modern else None
        problem = _amount(credit, SCR_PROBLEM) if modern else None
        proxy = default if modern else sum(high_risk) if all(x is not None for x in high_risk) else None
        rows.append({"date": quarter_date(period), "period": period, "ticker": ticker, "name": name,
                     "bcb_code": f"C{prudential - 1000000000:07d}",
                     "credit_code": f"C{(prudential - 1000000000 if modern else financial):07d}",
                     "credit_scope": "prudential" if modern else "financial", "risk_buckets": risks,
                     "scr_total": total, "default_balance": default, "problem_balance": problem,
                     "npl_proxy": _ratio(proxy, total), "problem_pct": _ratio(problem, total),
                     "npl_basis": "scr_default" if modern else "risk_e_h",
                     **vals, **capital})
    return rows


def _index(years: str) -> dict:
    def fetch():
        try:
            rows = get_json(REST + f"relatorios{years}", SOURCE, timeout=18)
            return {str(r["dt"]): {entry["f"].rsplit("/", 1)[-1]: entry["f"] for entry in r["files"]}
                    for r in rows if FIRST_PRUDENTIAL <= r["dt"] and r["dt"] % 100 in (3, 6, 9, 12)}
        except (KeyError, TypeError, ValueError):
            raise SourceError(SOURCE, "índice IF.data inválido / invalid IF.data index") from None
    return cached(f"banks:index:{years}", TTL, fetch)


def _quarter(period: int, paths: dict):
    def fetch():
        try:
            areas = [get_json(REST + "arquivos?" + urllib.parse.urlencode({"nomeArquivo": paths[f"dados{period}_{i}.json"]}),
                              SOURCE, timeout=25) for i in (1, 3, 5)]
            return parse_quarter(period, areas)
        except (KeyError, TypeError, ValueError):
            raise SourceError(SOURCE, f"{period}: arquivo IF.data inválido / invalid IF.data file") from None
    return cached(f"banks:quarter:{period}", QUARTER_TTL, fetch)


def roe(row: dict, by_period: dict[int, dict]) -> float | None:
    """Four-quarter income / average book equity. The DRE resets in January and July."""
    period = row["period"]
    year, month = divmod(period, 100)
    previous = by_period.get(period - 100, {})
    start, end = previous.get("equity"), row.get("equity")
    if start is None or end is None or start <= 0 or end <= 0:
        return None
    periods = {
        3: [(period, 1), (year * 100 - 88, 1), (year * 100 - 94, 1), (period - 100, -1)],
        6: [(period, 1), (year * 100 - 88, 1)],
        9: [(period, 1), (year * 100 + 6, 1), (year * 100 - 88, 1), (period - 100, -1)],
        12: [(period, 1), (year * 100 + 6, 1)],
    }[month]
    incomes = [(by_period.get(p, {}).get("income"), weight) for p, weight in periods]
    if any(x is None for x, _ in incomes):
        return None
    return _ratio(sum(x * weight for x, weight in incomes), (start + end) / 2)


def board(ticker: str = "", period: str = "") -> dict:
    if ticker and ticker not in BANKS:
        raise ValueError("ticker sem mapeamento IF.data / ticker has no IF.data mapping")
    if period and (len(period) != 6 or not period.isascii() or not period.isdecimal()
                   or int(period) < FIRST_PRUDENTIAL or int(period) % 100 not in (3, 6, 9, 12)):
        raise ValueError("period: YYYYMM (quarter-end)")
    if config.MODE == "fixtures":
        return {"rows": [], "periods": [], "source": fixtures.SOURCE, "url": PAGE, "asof": None, "errors": {}}

    index, errors, stale = {}, {}, False
    for era in ("2025a2030", "2000a2024"):
        try:
            section, _, section_stale = _index(era)
            index.update(section)
            stale |= section_stale
        except SourceError as e:
            errors[era] = str(e)
    periods = sorted(index, reverse=True)
    target = period or next(iter(periods), None)
    if target not in index:
        if errors:
            raise SourceError(SOURCE, " / ".join(errors.values()))
        raise LookupError("trimestre não publicado / unpublished quarter")
    if ticker:
        display = [p for p in periods if p <= target][:8]
        # Extra quarters supply the four-quarter ROE for visible periods.
        needed = [p for p in periods if p <= target][:12]
    else:
        display = [target]
        year = int(target[:4])
        needed = [p for p in periods if p <= target and int(p) in
                  {int(target), int(target) - 100, year * 100 + 6, (year - 1) * 100 + 6, (year - 1) * 100 + 12}]
    by_ticker = {sym: {} for sym in BANKS}

    def read(p):
        try:
            return _quarter(int(p), index[p]), None
        except SourceError as e:
            return None, str(e)

    stamps = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for p, (result, err) in zip(needed, pool.map(read, needed)):
            if err:
                errors[p] = err
                continue
            rows, stamp, old = result
            stale |= old
            stamps.append(stamp)
            for row in rows:
                by_ticker[row["ticker"]][int(p)] = row
    if target in errors:
        raise SourceError(SOURCE, errors[target])
    shown = []
    for p in display:
        for sym in (ticker,) if ticker else BANKS:
            rows = by_ticker[sym]
            row = rows.get(int(p))
            if row:
                shown.append({**row, "roe": roe(row, rows)})
    return {"rows": shown, "periods": periods, "source": SOURCE, "url": PAGE, "asof": quarter_date(int(target)),
            "ingested_at": min(stamps, default=None), "stale": stale, "errors": errors}
