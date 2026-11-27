from _isolation import TMP as _TMP  # noqa: F401

# Vintage (temporal) proof of the point-in-time DCF (docs/dcf-point-in-time.md, plan task C07, G2 caveat "flow 4
# temporal proof is metadata-only"). A synthetic world is a list of DATED records (filings with their receipt date,
# share events, dividends, closes, DI settlements, Treasury rows, sector labels). A *snapshot* renders what every
# source would serve to a worker running on day `known`: only what existed by then, and in the shape the source gives
# it then (brapi closes restated to that day's shares, the dividends paid by then, CVM zips holding the last version
# of each filing plus an index of every version, SEC companyfacts listing every filing made by then).
#
#   1. The DCF as of T computed on the snapshot of T and on the snapshot of LATER (a later 10-K/DFP, a restatement of
#      an earlier period, a quarter ending ON T but published after it, later prices x3, later splits and reverse
#      splits, later dividends, later rates, later index points, a later sector label) is the same answer: every
#      value, every declared input, the coverage — FCFF or RIM included: the model is decided by dated evidence and
#      never by today's sector / SIC. The one thing that may differ is the list of later share events a vendor's
#      restated close was converted with (it names what happened since; the converted price is compared).
#   2. The converse: take away an input that existed at T (while LATER has plenty of newer data and today's sources
#      answer with recognisable sentinel values) -> incomplete coverage and no number, never a current value.
#   3. Hybrid mode: each fallback is marked with its own date and source, and nothing else is.
#   4. The detector detects: each injected look-ahead (a patched, leaky data function) makes proof 1 fail.
#   5. Independent arithmetic: the valuation recomputed by hand from the fixture's definitions.
# Offline: no network, temp state dirs.

import json
import math
import os
import re
import statistics
import unittest
import zipfile
from contextlib import ExitStack
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from personalbb_worker import app, contracts, curveanalytics, curves, dcf, markets, net, stats_api, store, wacc
from personalbb_worker.sources import cotahist, cvm, edgar, tesouro_transparente as td

T = "2021-06-30"
LATER = "2024-12-30"
NOW = "2026-11-09"                     # "today" of the hybrid proofs
VOLATILE = ("computed_at", "built_at")
SENTINEL = 777.77                      # every "today" source answers with one of these
SENTINELS = {SENTINEL, SENTINEL / 100, SENTINEL / 1000, SENTINEL / 200, SENTINEL / 50, SENTINEL * 1e6, SENTINEL * 1e7}


def strip(x):
    if isinstance(x, dict):
        return {k: strip(v) for k, v in x.items() if k not in VOLATILE}
    if isinstance(x, list):
        return [strip(v) for v in x]
    return x


def canon(d) -> str:
    return json.dumps(strip(d), sort_keys=True, default=str, ensure_ascii=False)


def bdays(start: str, end: str) -> list[str]:
    d, e, out = date.fromisoformat(start), date.fromisoformat(end), []
    while d <= e:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


DAYS = bdays("2018-06-01", LATER)
IDX = {d: i for i, d in enumerate(DAYS)}


def clear_kv():
    store.db().execute("DELETE FROM kv")
    store.db().commit()


def walk(x, path=()):
    """(path, leaf) of every leaf of a JSON-like value."""
    if isinstance(x, dict):
        for k, v in x.items():
            yield from walk(v, path + (str(k),))
    elif isinstance(x, list):
        for i, v in enumerate(x):
            yield from walk(v, path + (i,))
    else:
        yield path, x


_DATE = re.compile(r"\b(20\d\d-\d\d-\d\d)\b")
# Where a date after asof is legitimate in an as-of answer: the forecast period ends, and the share events used to
# undo a vendor's restatement (they happened later by definition; the price they convert is the one traded at T).
LATE_OK = ("projection", "events", "events_used")


def late_dates(d: dict, asof: str, ok: tuple = ()) -> list[tuple]:
    """Every string leaf carrying a date after asof outside LATE_OK (and the wall-clock stamps)."""
    out = []
    for path, v in walk(strip(d)):
        if isinstance(v, str) and not any(p in LATE_OK + ok for p in path):
            out += [(path, m) for m in _DATE.findall(v) if m > asof]
    return out


def sentinels(d: dict) -> list[tuple]:
    """Leaves that can only come from a "today" source of the fixture."""
    return [(path, v) for path, v in walk(strip(d))
            if (isinstance(v, float) and v in SENTINELS) or (isinstance(v, str) and "SENTINEL" in v)]


def without_labels(d: dict) -> dict:
    """The answer without the one thing allowed to differ between two snapshots: the list of later share events a
    vendor's restated close was multiplied back by (the converted price itself is compared). Sector, model, model
    reason and pit.classification are compared like everything else: nothing of today's labels is in an as-of answer."""
    d = json.loads(canon(d))
    d.pop("_today_calls", None)
    ((d.get("pit") or {}).get("components") or {}).get("price", {}).pop("events", None)
    ((d.get("basis") or {}).get("price") or {}).pop("events_used", None)
    return d


def diff(a, b, path="") -> list[str]:
    """Paths where two JSON-like values differ (for readable failures)."""
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for k in sorted(set(a) | set(b)):
            out += diff(a.get(k, "<absent>"), b.get(k, "<absent>"), f"{path}.{k}")
        return out
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        out = []
        for i, (x, y) in enumerate(zip(a, b)):
            out += diff(x, y, f"{path}[{i}]")
        return out
    return [] if a == b else [f"{path}: {a!r} != {b!r}"]


def follows_contract(d: dict) -> dict:
    """The answer through the dcf.v1 contract in strict mode (raises on a violation)."""
    with mock.patch.dict(os.environ, {"PERSONALBB_CONTRACTS": "strict"}):
        return contracts.respond("/api/dcf/TOY/calc", {k: v for k, v in d.items() if k != "_today_calls"})


def current_defaults(ticker: str, market: str) -> dict:
    """What wacc.defaults ("today") answers in the fixture: sentinel values only."""
    return {"ticker": ticker, "market": market, "name": "SENTINEL", "sector": "SENTINEL", "financial": False,
            "currency": "BRL" if market == "BR" else "USD",
            "inputs": {"rf": {"value": SENTINEL / 100, "source": "SENTINEL rf", "date": NOW, "note": None},
                       "beta": {"value": SENTINEL / 1000, "source": "SENTINEL beta", "date": NOW, "note": None},
                       "infl": {"value": SENTINEL / 200, "source": "SENTINEL infl", "date": NOW, "note": None},
                       "e": {"value": SENTINEL * 1e7, "source": "SENTINEL e", "date": NOW, "note": None}},
            "balance": {"date": "2026-09-30", "label": "SENTINEL", "gross_debt": SENTINEL * 1e6, "cash": 0.0,
                        "net_debt": SENTINEL * 1e6, "source": "SENTINEL balance", "available_at": "2026-11-01"},
            "kd_calc": {"period": "SENTINEL", "date": "2025-12-31", "kd": SENTINEL / 50, "account": "SENTINEL",
                        "available_at": "2026-03-20"},
            "errors": {}, "computed_at": "2026-11-09T12:00:00+00:00"}


def current_security(q, ticker):
    """What app.h_security ("today's quote") answers in the fixture."""
    return {"quote": {"price": SENTINEL, "time": f"{NOW}T17:00:00", "source": "SENTINEL quote", "market_cap": SENTINEL * 1e7}}


def ols_beta(sec: dict, bench: dict, asof: str, days: int = 730) -> float:
    """Weekly OLS beta written from the definition (not the product's code): last close of each ISO week on the days
    both series have, from asof - 730 days, slope = cov(x, y) / var(x)."""
    since = (date.fromisoformat(asof) - timedelta(days=days)).isoformat()
    common = sorted(d for d in sec if d in bench and since <= d <= asof)
    weeks: dict[tuple, str] = {}
    for d in common:
        weeks[tuple(date.fromisoformat(d).isocalendar()[:2])] = d
    pts = sorted(weeks.values())
    x = [bench[b] / bench[a] - 1 for a, b in zip(pts, pts[1:])]
    y = [sec[b] / sec[a] - 1 for a, b in zip(pts, pts[1:])]
    mx, my = sum(x) / len(x), sum(y) / len(y)
    return sum((a - mx) * (b - my) for a, b in zip(x, y)) / sum((a - mx) ** 2 for a in x)


# ====================================================================== Brazil

BR_CD, BR_CNPJ, BR_T = "77777", "33.333.333/0001-33", "TOYV3"
# (last cum date, label, new shares per old). The first one sits between the share count's period end (2021-03-31)
# and T; the other two happen after T. Powers of two, so a vendor's restatement is exact in binary floating point and
# proof 1 can demand byte identity (BrRoundingTest covers factors and cent rounding that are not exact).
BR_EVENTS = [("2021-05-14", "DESDOBRAMENTO", 2.0), ("2023-03-10", "DESDOBRAMENTO", 4.0), ("2024-02-09", "GRUPAMENTO", 0.125)]
# (last cum date, R$ per share as declared, in the shares of that day)
BR_DIVS = [("2019-04-12", 0.30), ("2019-10-11", 0.35), ("2020-04-10", 0.20), ("2020-10-09", 0.40), ("2021-04-09", 0.45),
           ("2021-06-11", 0.11), ("2021-09-10", 0.37), ("2022-04-08", 0.53), ("2023-04-14", 0.19), ("2024-04-12", 0.83)]


def br_value(d: str) -> float:
    """Value of one 2018 share (before every event): what the price would be had no event happened."""
    t = IDX[d]
    return 20.0 * (1 + 0.03 * math.sin(t / 3.0) + 0.0002 * t) * (3.0 if d > T else 1.0)


def br_traded(d: str, events=BR_EVENTS) -> float:
    """The close as traded on d: an event takes effect the session after its last cum date."""
    return br_value(d) / math.prod(k for e, _, k in events if e < d)


def br_ibov(d: str) -> float:
    t = IDX[d]
    return 1e5 * (1 + 0.02 * math.sin(t / 3.0) + 0.01 * math.cos(t / 11.0)) * (3.0 if d > T else 1.0)


def br_di10(d: str) -> float:
    return 9.0 + 0.001 * IDX[d] + (5.0 if d > T else 0.0)


def br_rev(y: int) -> float:
    return 1e9 * 1.06 ** (y - 2015)


def br_filing_rows(f: dict) -> list[tuple]:
    """(statement, ordem, dt_ini, dt_fim, code, label, value) of one filing. A DFP has the fiscal year; an ITR the
    year-to-date column and the same months a year earlier (PENÚLTIMO), as CVM's files do. EPS (3.99.01.01) is the
    parent's income over the true share count ("lot": per lot of a thousand shares)."""
    doc, dt_refer, k = f["doc"], f["dt"], f["k"]
    shares = f["total"] - f["treasury"]
    y, months = int(dt_refer[:4]), int(dt_refer[5:7])
    part = months / 12 * (1.04 if doc == "ITR" else 1.0)        # the quarter runs a little above a flat year
    out = []

    def flows(ordem, year, share_of_year, kk):
        rev = br_rev(year) * share_of_year * kk
        ni = 0.17 * rev * 0.7
        ini, fim = f"{year}-01-01", f"{year}-{dt_refer[5:]}"
        layout = f.get("layout", "commercial")       # the CVM form (chart of accounts) the company files
        top = {"bank": "Receitas da Intermediação Financeira", "insurer": "Receitas das Operações",
               "unknown": "Receitas"}.get(layout, "Receita de Venda de Bens e/ou Serviços")
        rows = [("DRE", "3.01", top, rev),
                *([("DRE", "3.02", "Sinistros e Despesas das Operações", -0.5 * rev)] if layout == "insurer" else []),
                *([("DRE", "3.04.06", "Resultado de Equivalência Patrimonial", 0.15 * rev)] if layout == "holding" else []),
                ("DRE", "3.05", "Resultado Antes do Resultado Financeiro e dos Tributos", 0.2 * rev),
                ("DRE", "3.06.02", "Despesas Financeiras", -0.03 * rev),
                ("DRE", "3.07", "Resultado Antes dos Tributos sobre o Lucro", 0.17 * rev),
                ("DRE", "3.08", "Imposto de Renda e Contribuição Social sobre o Lucro", -0.17 * rev * 0.3),
                ("DRE", "3.11", "Lucro/Prejuízo Consolidado do Período", ni),
                ("DRE", "3.11.01", "Atribuído a Sócios da Empresa Controladora", ni),
                ("DFC_MI", "6.01.01.02", "Depreciação e amortização", 0.05 * rev),
                ("DFC_MI", "6.02.01", "Aquisição de ativo imobilizado", -0.07 * rev),
                ("DFC_MI", "6.03.02", "Dividendos pagos", -0.3 * ni)]
        eps = {"ok": ni / shares, "lot": ni / shares * 1000}.get(f.get("eps", "ok"))
        if eps is not None:
            rows.append(("DRE", "3.99.01.01", "ON", eps))
        out.extend((st, ordem, ini, fim, code, label, v) for st, code, label, v in rows)

    def balance(ordem, fim, year, kk):
        rev = br_rev(year) * kk
        for st, code, label, v in [
                ("BPA", "1.01", "Ativo Circulante", 0.4 * rev), ("BPA", "1.01.01", "Caixa e Equivalentes de Caixa", 1e8 * kk),
                ("BPA", "1.01.02", "Aplicações Financeiras", 5e7),
                ("BPP", "2.01", "Passivo Circulante", 0.25 * rev), ("BPP", "2.01.04", "Empréstimos e Financiamentos", 1e8 * kk),
                ("BPP", "2.02.01", "Empréstimos e Financiamentos", 4e8 * kk),
                ("BPP", "2.03", "Patrimônio Líquido Consolidado", 8e8 * 1.05 ** (year - 2015) * kk * f.get("eq", 1.0))]:
            out.append((st, ordem, None, fim, code, label, v))

    flows("ÚLTIMO", y, part, k)
    balance("ÚLTIMO", dt_refer, y, k)
    if doc == "ITR":
        flows("PENÚLTIMO", y - 1, months / 12, k)
        balance("PENÚLTIMO", f"{y - 1}-12-31", y - 1, k)
    return out


def br_filings(**every) -> list[dict]:
    """Every filing of the company's life: doc, period end, version, receipt date, value scale, shares as they are
    (total, treasury). `every` sets a field on all of them: eq (book equity multiplier), unit (the count as written
    in composição do capital = true count x unit: 0.001 = thousands), eps (see br_filing_rows; None = not reported),
    layout (the CVM form: commercial, bank, insurer, unknown, or "holding" = commercial with EBIT mostly equity income)."""
    f = [{"doc": "DFP", "dt": f"{y}-12-31", "v": 1, "rec": f"{y + 1}-03-20", "k": 1.0, "total": 1e8, "treasury": 0.0}
         for y in range(2015, 2021)]
    f += [
        {"doc": "ITR", "dt": "2020-09-30", "v": 1, "rec": "2020-11-10", "k": 1.0, "total": 1e8, "treasury": 0.0},
        {"doc": "ITR", "dt": "2021-03-31", "v": 1, "rec": "2021-05-12", "k": 1.0, "total": 1e8, "treasury": 2e6},
        # ---- everything below only became public after T
        {"doc": "ITR", "dt": "2021-06-30", "v": 1, "rec": "2021-08-10", "k": 1.7, "total": 2e8, "treasury": 9e6},   # ends ON T
        {"doc": "DFP", "dt": "2020-12-31", "v": 2, "rec": "2021-09-01", "k": 1.5, "total": 1.3e8, "treasury": 0.0},  # restated
        {"doc": "ITR", "dt": "2021-09-30", "v": 1, "rec": "2021-11-10", "k": 1.8, "total": 2e8, "treasury": 9e6},
        {"doc": "DFP", "dt": "2021-12-31", "v": 1, "rec": "2022-03-20", "k": 2.0, "total": 2e8, "treasury": 9e6},
        {"doc": "DFP", "dt": "2022-12-31", "v": 1, "rec": "2023-03-20", "k": 2.2, "total": 2e8, "treasury": 9e6},
        {"doc": "DFP", "dt": "2023-12-31", "v": 1, "rec": "2024-03-20", "k": 2.4, "total": 8e8, "treasury": 0.0},
        {"doc": "ITR", "dt": "2024-09-30", "v": 1, "rec": "2024-11-10", "k": 2.5, "total": 1e8, "treasury": 0.0},
        {"doc": "ITR", "dt": "2026-06-30", "v": 1, "rec": "2026-08-10", "k": 2.6, "total": 5e8, "treasury": 0.0},
    ]
    return [{**x, **every} for x in f]


class BrSnapshot:
    """The Brazilian sources as a worker running on `known` sees them. Options model how the same history can reach
    the worker: cvm_replaces (a fresh install: CVM's files carry only the last version of a filing — the default
    keeps the versions loaded earlier, as fundamental_fact does); prices from brapi (restated to the shares of the day
    each bar was fetched: `ingested`, default `known`) or from COTAHIST ("current": restated by app.h_prices with
    close_raw; "raw": as traded); cents (brapi rounds its restated closes); listed_ahead (brapi lists an event before
    its last cum date); drop_* remove something that did exist at T (the converse proofs)."""

    def __init__(self, known: str, *, cvm_replaces: bool = False, prices: str = "brapi", cents: bool = False,
                 events=BR_EVENTS, sector: str | None = None, filings: list[dict] | None = None, ingested=None,
                 listed_ahead: bool = False, drop_rf_until: str | None = None, drop_prices_from: str | None = None,
                 drop_shares: bool = False, drop_events: bool = False, drop_index_before: str | None = None,
                 fca: list[tuple] | None = None):
        self.known, self.cvm_replaces, self.prices, self.cents = known, cvm_replaces, prices, cents
        self.all_events = events
        ahead = (date.fromisoformat(known) + timedelta(days=30)).isoformat() if listed_ahead else known
        self.events = [e for e in events if e[0] <= ahead]                    # what brapi's list shows
        self.ingested = ingested or (lambda d: known)
        self.sector = sector or ("Máquinas e Equipamentos" if known <= T else "Comércio")
        src = filings if filings is not None else br_filings()
        self.filings = [f for f in src if not f["rec"] or f["rec"] <= known]
        self.drop_rf_until, self.drop_prices_from, self.drop_shares = drop_rf_until, drop_prices_from, drop_shares
        self.drop_events, self.drop_index_before = drop_events, drop_index_before
        # Formulário Cadastral versions (year, reference date, version, received, sector) the worker has in its raw
        # cache (pitshares downloads the yearly FCA zips): the dated sector. None = never downloaded.
        self.fca = None if fca is None else [x for x in fca if x[3] <= known]
        self._fca_files: list[Path] = []

    def write_fca(self):
        folder = net.raw_root() / "cvm"
        folder.mkdir(parents=True, exist_ok=True)
        for yr in sorted({x[0] for x in self.fca or []}):
            rows = [x for x in self.fca if x[0] == yr]
            path = folder / f"fca_cia_aberta_{yr}.zip"
            with zipfile.ZipFile(path, "w") as z:
                z.writestr(f"fca_cia_aberta_{yr}.csv", ("CNPJ_CIA;CD_CVM;DT_REFER;VERSAO;DT_RECEB\n" + "".join(
                    f"{BR_CNPJ};{BR_CD};{ref};{v};{rec}\n" for _, ref, v, rec, _ in rows)).encode("latin-1"))
                z.writestr(f"fca_cia_aberta_geral_{yr}.csv", ("CNPJ_Companhia;Data_Referencia;Versao;Codigo_CVM;Setor_Atividade\n" + "".join(
                    f"{BR_CNPJ};{ref};{v};{BR_CD};{sector}\n" for _, ref, v, _, sector in rows)).encode("latin-1"))
            self._fca_files.append(path)

    # ---- what each source serves
    def _latest(self) -> list[dict]:
        """Per (doc, period) the last version received by `known`: all CVM's files carry."""
        best: dict[tuple, dict] = {}
        for f in self.filings:
            k = (f["doc"], f["dt"])
            if f["rec"] and (k not in best or f["v"] > best[k]["v"]):
                best[k] = f
        return list(best.values())

    def facts(self) -> list[tuple]:
        out = []
        for f in (self._latest() if self.cvm_replaces else self.filings):
            for st, ordem, ini, fim, code, label, v in br_filing_rows(f):
                out.append((BR_CD, f["doc"], st, f["dt"], f["v"], ordem, ini, fim, code, label, v, "UNIDADE", "REAL",
                            f["rec"], "toy", "2026-01-01"))
        return out

    def zip_for(self, doc: str, yr: int):
        tmp = Path(_TMP) / "vintage_zips"
        tmp.mkdir(parents=True, exist_ok=True)
        path = tmp / f"{doc}_{yr}_{id(self)}.zip"
        rows = [] if self.drop_shares else [f for f in self._latest() if f["doc"] == doc and f["dt"][:4] == str(yr)]
        body = "CNPJ_CIA;DT_REFER;VERSAO;QT_ACAO_ORDIN_CAP_INTEGR;QT_ACAO_PREF_CAP_INTEGR;QT_ACAO_TOTAL_CAP_INTEGR;QT_ACAO_TOTAL_TESOURO\n" + \
               "".join(f"{BR_CNPJ};{f['dt']};{f['v']};{f['total'] * f.get('unit', 1.0):.0f};0;{f['total'] * f.get('unit', 1.0):.0f};"
                       f"{f['treasury'] * f.get('unit', 1.0):.0f}\n" for f in rows)
        # the yearly index names every version received so far, each with its receipt date
        index = "CNPJ_CIA;CD_CVM;DT_REFER;VERSAO;DT_RECEB\n" + "".join(
            f"{BR_CNPJ};{BR_CD};{f['dt']};{f['v']};{f['rec']}\n" for f in self.filings
            if f["doc"] == doc and f["dt"][:4] == str(yr) and f["rec"])
        with zipfile.ZipFile(path, "w") as z:
            z.writestr(f"{doc.lower()}_cia_aberta_composicao_capital_{yr}.csv", body.encode("latin-1"))
            z.writestr(f"{doc.lower()}_cia_aberta_{yr}.csv", index.encode("latin-1"))
        return path, {"fetched_at": "2026-01-01T00:00:00+00:00"}

    def _restate(self, d: str, fetched: str | None = None) -> float:
        """brapi's factor on a bar: every event in effect when the bar was fetched (last cum date before that day)
        whose last cum date is on or after the bar. An event brapi lists ahead of its date restates nothing yet."""
        return math.prod(k for e, _, k in self.all_events if d <= e < (fetched or self.known))

    def dividends(self) -> list[dict]:
        out = []
        for ex, amount in BR_DIVS:
            if ex <= self.known:
                f = self._restate(ex)
                out.append({"ex_date": ex, "pay_date": "", "approved": "", "label": "DIVIDENDO", "rate": amount / f,
                            "rate_declared": amount, "share_factor": f})
        return sorted(out, key=lambda x: x["ex_date"], reverse=True)

    def h_prices(self, q, ticker):
        days = [d for d in DAYS if d <= self.known and not (self.drop_prices_from and self.drop_prices_from <= d <= T)]
        divs, extra = self.dividends(), {}
        bars = []
        for d in days:
            raw = br_traded(d, self.all_events)
            if self.prices == "brapi":
                fetched = self.ingested(d)
                c = raw / self._restate(d, fetched)
                bars.append({"date": d, "close": round(c, 2) if self.cents else c, "source": "brapi", "ingested_at": f"{fetched}T21:00:00+00:00"})
            elif self.prices == "current":   # app._current_units: restated, the as-traded close kept in close_raw
                f = self._restate(d)
                b = {"date": d, "close": raw / f, "source": cotahist.SOURCE, "ingested_at": f"{self.known}T21:00:00+00:00"}
                bars.append({**b, "close_raw": raw} if f != 1.0 else b)
                extra["cotahist_units"] = "current"
            else:                             # raw COTAHIST (h_prices had no share events): as traded
                bars.append({"date": d, "close": raw, "source": cotahist.SOURCE, "ingested_at": f"{self.known}T21:00:00+00:00"})
                extra["cotahist_units"] = "raw"
        adj = divs if self.prices != "raw" else [{**x, "rate": x["rate_declared"]} for x in divs]
        return {"security": {"ticker": BR_T}, "bars": app.adjusted(bars, adj), "sources": sorted({b["source"] for b in bars}),
                "dividends": divs, "dividends_status": "fetched", "errors": [], **extra}

    def h_events(self, q, ticker):
        if self.drop_events:
            raise LookupError("brapi indisponível")
        return {"items": [{"date": e, "label": lab, "factor": k} for e, lab, k in sorted(self.events, reverse=True)], "source": "brapi"}

    def closes(self, ticker):
        if ticker.upper() == "^BVSP":
            return {d: br_ibov(d) for d in DAYS if d <= self.known
                    and not (self.drop_index_before and d < self.drop_index_before)}, "brapi"
        return self._real_closes(ticker)

    def di_history(self, bars):
        i10 = [du for du, _ in curveanalytics.VERTICES].index(2520)
        return [{"date": d, "rates": [None] * i10 + [br_di10(d)] + [None] * (len(curveanalytics.VERTICES) - i10 - 1), "n": 8}
                for d in DAYS if "2021-01-04" <= d <= self.known and not (self.drop_rf_until and d <= self.drop_rf_until)]

    # ---- install
    def __enter__(self):
        conn = store.db()
        conn.execute("DELETE FROM fundamental_fact WHERE cd_cvm=?", (BR_CD,))
        conn.executemany("INSERT INTO fundamental_fact (cd_cvm, doc, statement, dt_refer, versao, ordem, dt_ini, dt_fim, cd_conta, "
                         "ds_conta, value, escala, moeda, available_at, source, ingested_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         self.facts())
        conn.commit()
        self.write_fca()
        self._real_closes = stats_api.closes
        self.today_wacc = mock.Mock(side_effect=lambda t: current_defaults(t.upper(), "BR"))
        self.today_quote = mock.Mock(side_effect=current_security)
        self.stack = ExitStack()
        for target, name, kw in [
                (app, "resolve", {"return_value": {"ticker": BR_T, "cd_cvm": BR_CD, "cnpj": BR_CNPJ, "name": "Toy SA", "source": "CVM"}}),
                (app, "_need_cvm", {"return_value": None}),
                (app, "h_prices", {"side_effect": self.h_prices}),
                (app, "h_security", {"new": self.today_quote}),
                (cvm, "load_facts", {"return_value": {}}),
                (cvm, "company", {"return_value": {"sector": self.sector, "cnpj": BR_CNPJ}}),
                (cvm, "_doc_zip", {"side_effect": self.zip_for}),
                (stats_api, "closes", {"side_effect": self.closes}),
                (stats_api, "h_events", {"side_effect": self.h_events}),
                (curveanalytics, "_stored_di_bars", {"return_value": []}),
                (curveanalytics, "history", {"side_effect": self.di_history}),
                (td, "titles", {"return_value": {"titles": {}, "meta": {"source": td.SOURCE}}}),
                (wacc, "defaults", {"new": self.today_wacc})]:
            self.stack.enter_context(mock.patch.object(target, name, **kw))
        clear_kv()
        return self

    def __exit__(self, *exc):
        self.stack.close()
        for path in self._fca_files:
            path.unlink(missing_ok=True)
        store.db().execute("DELETE FROM fundamental_fact WHERE cd_cvm=?", (BR_CD,))
        store.db().commit()
        clear_kv()


def run_br(known: str, a: dict | None = None, asof: str | None = T, **kw) -> dict:
    with BrSnapshot(known, **kw) as w:
        d = dcf.calc(BR_T, {"refresh": "1", "a": json.dumps({**({"asof": asof} if asof else {}), **(a or {})})})
        d["_today_calls"] = {"wacc": w.today_wacc.call_count, "quote": w.today_quote.call_count}
        return d


V1_ONLY = [f for f in br_filings() if f["v"] == 1]     # the same life without the restatement of FY 2020


class BrVintageTest(unittest.TestCase):
    """Brazil: the valuation as of T is the same on the day itself and three and a half years later."""

    @classmethod
    def setUpClass(cls):
        cls.at_t = run_br(T)
        cls.later = run_br(LATER)

    def test_the_world_at_t_is_valued_from_what_existed_at_t(self):
        d, p = self.at_t, self.at_t["pit"]
        c = p["components"]
        self.assertEqual((p["asof"], p["mode"], p["coverage"], p["missing"]), (T, "historical", "complete", []))
        self.assertIsNotNone(d["valuation"]["per_share"])
        # statements: FY 2020 as first filed, and the twelve months to the quarter received on 2021-05-12
        self.assertEqual([f["label"] for f in d["basis"]["filings"]][-2:], ["FY 2020", "LTM 1T21"])
        self.assertEqual({f["versao"] for f in d["basis"]["filings"]}, {1})
        ltm = d["history"][-1]
        self.assertAlmostEqual(ltm["revenue"], br_rev(2021) * 0.25 * 1.04 + br_rev(2020) - br_rev(2020) * 0.25, places=2)
        # price: the close traded on T (after the 2:1 split of May 2021), not brapi's restated one
        self.assertEqual(c["price"]["value"], br_traded(T))
        self.assertEqual((c["price"]["date"], c["price"]["events"]), (T, []))
        # shares: the count filed for 2021-03-31 (received 2021-05-12), x2 for the split between it and T
        self.assertEqual(c["shares"]["value"], (1e8 - 2e6) * 2)
        self.assertEqual(c["shares"]["events"], [{"date": "2021-05-14", "type": "DESDOBRAMENTO", "factor": 2.0}])
        self.assertEqual(c["shares"]["unit_check"]["basis"], "pb+eps")
        self.assertEqual(c["e"]["value"], br_traded(T) * (1e8 - 2e6) * 2)
        self.assertEqual((c["rf"]["value"], c["rf"]["date"]), (br_di10(T), T))
        self.assertEqual(c["net_debt"]["date"], "2021-03-31")
        self.assertEqual(d["basis"]["valuation_date"], T)
        for k in ("filings", "net_debt", "shares", "price", "rf", "beta", "e", "d", "kd"):
            self.assertEqual(c[k]["basis"], "historical", k)
            self.assertLessEqual(c[k]["date"][:10], T, k)
        self.assertEqual(d["_today_calls"], {"wacc": 0, "quote": 0})          # today's sources are never asked
        follows_contract(d)

    def test_nothing_that_happened_later_changes_the_answer(self):
        a, b = without_labels(self.at_t), without_labels(self.later)
        self.assertEqual(diff(a, b), [])
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))     # byte for byte
        self.assertEqual(self.later["_today_calls"], {"wacc": 0, "quote": 0})
        self.assertEqual(self.later["pit"]["superseded"], [])       # FY 2020 as first filed is still in the store
        follows_contract(self.later)

    def test_what_differs_is_declared(self):
        # today's CVM sector ("Máquinas e Equipamentos" on T, "Comércio" later) is in neither answer: FCFF was decided
        # by the commercial form of the statements received by T, dated with the FY 2020 filing
        for d in (self.at_t, self.later):
            self.assertIsNone(d["sector"])
            self.assertEqual(d["pit"]["classification"], {
                "model": "fcff", "financial": False, "basis": "statements", "date": "2021-03-20", "sector": None, "sector_basis": None,
                "source": "DRE no formato de empresa comercial/industrial (receita de venda de bens e/ou serviços) (FY 2020)"})
            m = d["pit"]["components"]["model"]
            self.assertEqual((m["value"], m["basis"], m["date"], m["evidence"]), ("fcff", "historical", "2021-03-20", "statements"))
            self.assertNotIn("Máquinas", canon(d))
            self.assertNotIn("Comércio", canon(d))
        # the later events brapi's closes were restated for are shown with the price; the price is the one of T
        self.assertEqual(self.at_t["pit"]["components"]["price"]["events"], [])
        self.assertEqual(self.later["pit"]["components"]["price"]["events"],
                         [{"date": "2023-03-10", "type": "DESDOBRAMENTO", "factor": 4.0},
                          {"date": "2024-02-09", "type": "GRUPAMENTO", "factor": 0.125}])
        self.assertEqual(self.later["pit"]["components"]["price"]["value"], br_traded(T))

    def test_no_date_after_asof_and_no_current_value_anywhere(self):
        for d in (self.at_t, self.later):
            self.assertEqual(late_dates(d, T), [])
            self.assertEqual(sentinels(d), [])

    def test_same_answer_whatever_the_price_source(self):
        def neutral(d):   # the source label of the close is the one thing that names the provider
            x = without_labels(d)
            for k in ("price", "e", "exit"):
                x["pit"]["components"][k]["source"] = None
            x["basis"]["price"]["source"] = x["inputs"]["price"]["source"] = x["inputs"]["exit"]["source"] = None
            x["wacc"]["inputs"]["e"]["source"] = None
            return x
        ref = neutral(self.at_t)
        for kind in ("current", "raw"):       # COTAHIST restated by app.h_prices, or left as traded
            for known in (T, LATER):
                self.assertEqual(diff(ref, neutral(run_br(known, prices=kind))), [], (kind, known))

    def test_other_asof_dates_are_invariant_too(self):
        for asof in ("2021-05-14", "2021-05-17", "2021-03-19", "2021-03-22"):   # around the split and the DFP receipt
            a, b = run_br(asof, asof=asof, filings=V1_ONLY), run_br(LATER, asof=asof, filings=V1_ONLY)
            self.assertEqual(diff(without_labels(a), without_labels(b)), [], asof)
            self.assertEqual((b["pit"]["coverage"], late_dates(b, asof), sentinels(b)), ("complete", [], []), asof)
        at = lambda asof: run_br(LATER, asof=asof, filings=V1_ONLY)["pit"]["components"]
        # on the last cum day the count is still the filed one; the next session it doubles and the price halves
        self.assertEqual((at("2021-05-14")["shares"]["value"], at("2021-05-17")["shares"]["value"]), (9.8e7, 1.96e8))
        self.assertEqual(at("2021-05-14")["price"]["value"], br_traded("2021-05-14"))
        self.assertEqual(at("2021-05-17")["price"]["value"], br_traded("2021-05-17"))
        self.assertAlmostEqual(at("2021-05-17")["price"]["value"] / at("2021-05-14")["price"]["value"], 0.5, delta=0.03)
        # the day before the FY 2020 DFP arrives it is not used (the 9 months of 2020 are); once received, it is
        self.assertEqual(at("2021-03-19")["filings"]["value"], "LTM 3T20")
        self.assertEqual(at("2021-03-22")["filings"]["value"], "FY 2020")

    def test_cached_current_run_does_not_reach_a_historical_one(self):
        with BrSnapshot(LATER) as w:
            now = dcf.calc(BR_T, {})                                        # today's data: fills every cache
            self.assertEqual((now["pit"]["mode"], now["pit"]["components"]["filings"]["value"]), ("current", "LTM 3T24"))
            self.assertGreater(w.today_wacc.call_count + w.today_quote.call_count, 0)
            calls = (w.today_wacc.call_count, w.today_quote.call_count)
            hist = dcf.calc(BR_T, {"a": json.dumps({"asof": T})})            # no refresh: caches are in play
            again = dcf.calc(BR_T, {"a": json.dumps({"asof": T})})
            self.assertEqual((w.today_wacc.call_count, w.today_quote.call_count), calls)
        self.assertEqual(diff(without_labels(self.at_t), without_labels(hist)), [])
        self.assertEqual(diff(without_labels(hist), without_labels(again)), [])
        keys = {r["k"] for r in store.rows("SELECT k FROM kv")}
        self.assertEqual(keys, set())                                        # (the snapshot cleared them on exit)

    def test_bars_kept_from_an_older_download_and_events_listed_ahead(self):
        # free brapi plan: only the last three months are refreshed, so the bars up to mid-2022 still carry the units
        # of the day they were fetched (before the 2023 split and the 2024 reverse split)
        d = run_br(LATER, ingested=lambda day: "2022-07-01" if day <= "2022-06-30" else LATER)
        c = d["pit"]["components"]
        self.assertEqual((c["price"]["value"], c["price"]["events"]), (br_traded(T), []))
        self.assertEqual((c["shares"]["value"], c["e"]["value"]), (1.96e8, br_traded(T) * 1.96e8))
        # brapi lists the March 2023 split two days before its last cum date: no close is restated for it yet
        d = run_br("2023-03-08", listed_ahead=True)
        self.assertEqual(d["pit"]["components"]["price"]["value"], br_traded(T))
        self.assertEqual(diff(without_labels(self.at_t), without_labels(d)), [])


class BrReclassifiedLaterTest(unittest.TestCase):
    """The company is filed under a financial sector after T (or was under one and no longer is): the answer as of T
    does not move. It used to flip FCFF -> RIM, because today's CVM sector decided the model."""

    def test_a_later_financial_sector_does_not_flip_the_model(self):
        a = run_br(T)
        for label in ("Bancos", "Seguradoras e Corretoras", "Emp. Adm. Part. - Sem Setor Principal"):
            b = run_br(LATER, sector=label)
            self.assertEqual(diff(without_labels(a), without_labels(b)), [], label)
            self.assertEqual((b["model"], b["pit"]["classification"]["basis"]), ("fcff", "statements"), label)
            self.assertNotIn(label, canon(b))

    def test_a_bank_at_t_stays_a_bank_whatever_the_label_today(self):
        bank = br_filings(layout="bank")
        a = run_br(T, filings=bank, sector="Bancos")
        b = run_br(LATER, filings=bank, sector="Comércio")
        self.assertEqual(diff(without_labels(a), without_labels(b)), [])
        self.assertEqual((a["model"], a["pit"]["classification"]["basis"], a["pit"]["coverage"]), ("rim", "statements", "complete"))


FCA = [(2020, "2020-01-01", 1, "2020-05-29", "Máquinas, Equipamentos, Veículos e Peças"),
       (2021, "2021-01-01", 1, "2021-01-20", "Máquinas, Equipamentos, Veículos e Peças"),
       (2021, "2021-01-01", 2, "2021-05-28", "Comércio (Atacado e Varejo)"),
       # ---- received after T
       (2021, "2021-01-01", 3, "2021-11-03", "Bancos"),
       (2022, "2022-01-01", 1, "2022-05-30", "Bancos"),
       (2024, "2024-01-01", 1, "2024-05-30", "Bancos")]


class ClassificationTest(unittest.TestCase):
    """FCFF or RIM as of a date (user rule of C07 applied to the classification): a dated register entry, else the
    as-of statements' own evidence, else nothing — then no number, an explicit model= or a marked hybrid fallback.
    Today's sector / SIC is never read in historical mode."""

    HOLDING = br_filings(layout="holding")

    # ---- 1. a dated source
    def test_dated_fca_sector_decides_and_is_declared(self):
        a, b = run_br(T, fca=FCA), run_br(LATER, fca=FCA, sector="Bancos")
        self.assertEqual(diff(without_labels(a), without_labels(b)), [])
        cls = a["pit"]["classification"]
        self.assertEqual((cls["basis"], cls["date"], cls["sector"], cls["sector_basis"], cls["model"]),
                         ("asof", "2021-05-28", "Comércio (Atacado e Varejo)", "asof", "fcff"))      # the last version received by T
        self.assertIn("FCA v2", cls["source"])
        self.assertEqual(a["sector"], "Comércio (Atacado e Varejo)")
        m = a["pit"]["components"]["model"]
        self.assertEqual((m["value"], m["basis"], m["date"], m["evidence"]), ("fcff", "historical", "2021-05-28", "asof"))
        self.assertEqual(late_dates(b, T), [])
        self.assertNotIn("Bancos", canon(b))
        follows_contract(b)
        # each version from its own receipt day
        at = lambda asof: run_br(LATER, asof=asof, fca=FCA, filings=V1_ONLY)["pit"]["classification"]
        self.assertEqual((at("2021-05-27")["sector"], at("2021-05-28")["sector"]),
                         ("Máquinas, Equipamentos, Veículos e Peças", "Comércio (Atacado e Varejo)"))

    def test_dated_financial_sector_settles_a_holding_with_a_commercial_dre(self):
        fca = [(2021, "2021-01-01", 1, "2021-01-20", "Seguradoras e Corretoras"), (2023, "2023-01-01", 1, "2023-05-30", "Comércio")]
        a = run_br(T, filings=self.HOLDING, fca=fca)
        b = run_br(LATER, filings=self.HOLDING, fca=fca, sector="Comércio")
        self.assertEqual(diff(without_labels(a), without_labels(b)), [])
        cls = a["pit"]["classification"]
        self.assertEqual((a["model"], cls["basis"], cls["financial"], cls["sector"], a["pit"]["coverage"]),
                         ("rim", "asof", True, "Seguradoras e Corretoras", "complete"))
        self.assertIsNotNone(a["valuation"]["per_share"])

    def test_bank_form_makes_it_financial_even_under_a_non_financial_dated_sector(self):
        d = run_br(T, filings=br_filings(layout="bank"), fca=FCA)
        cls = d["pit"]["classification"]
        self.assertEqual((d["model"], cls["basis"], cls["financial"]), ("rim", "asof", True))
        self.assertIn("DRE no formato de instituição financeira", cls["source"])

    # ---- 2. the statements' own evidence
    def test_statement_layouts(self):
        for layout, model in (("commercial", "fcff"), ("bank", "rim"), ("insurer", "rim")):
            d = run_br(T, filings=br_filings(layout=layout))
            cls = d["pit"]["classification"]
            self.assertEqual((d["model"], cls["basis"], cls["date"], d["pit"]["coverage"]), (model, "statements", "2021-03-20", "complete"), layout)
            self.assertIsNotNone(d["valuation"]["per_share"], layout)
            self.assertEqual(d["financial"], model == "rim")
            follows_contract(d)

    def test_pure_evidence_rules(self):
        self.assertEqual(dcf.br_evidence({"layout": "bank"})[0], "financial")
        self.assertEqual(dcf.br_evidence({"layout": "insurer"})[0], "financial")
        self.assertEqual(dcf.br_evidence({"layout": "commercial", "ebit": 100.0, "equity_income": 10.0})[0], "non_financial")
        self.assertEqual(dcf.br_evidence({"layout": "commercial", "ebit": 100.0, "equity_income": None})[0], "non_financial")
        self.assertIsNone(dcf.br_evidence({"layout": "commercial", "ebit": 100.0, "equity_income": 50.0})[0])   # a holding
        self.assertIsNone(dcf.br_evidence({"layout": None})[0])
        self.assertIsNone(dcf.br_evidence(None)[0])
        fact = lambda end="2020-12-31", form="10-K": {"units": {"USD": [{"end": end, "form": form, "val": 1.0, "filed": "2021-02-15"}]}}
        classified = {"AssetsCurrent": fact(), "LiabilitiesCurrent": fact()}
        self.assertEqual(dcf.us_evidence(classified, "2020-12-31")[0], "non_financial")
        self.assertEqual(dcf.us_evidence({"Deposits": fact(), "Assets": fact()}, "2020-12-31")[0], "financial")
        self.assertEqual(dcf.us_evidence({"PremiumsEarnedNet": fact()}, "2020-12-31")[0], "financial")
        self.assertIsNone(dcf.us_evidence({"Deposits": fact(), "InventoryNet": fact()}, "2020-12-31")[0])      # finance arm of a manufacturer
        self.assertIsNone(dcf.us_evidence({**classified, "Deposits": fact()}, "2020-12-31")[0])
        self.assertIsNone(dcf.us_evidence({"Assets": fact()}, "2020-12-31")[0])                              # unclassified, nothing else
        self.assertIsNone(dcf.us_evidence({"Deposits": fact("2019-12-31")}, "2020-12-31")[0])                # another year's facts
        self.assertIsNone(dcf.us_evidence(classified, None)[0])
        c = dcf.classify_asof({"sector": "Bancos", "date": "2021-01-20", "versao": 1}, ("non_financial", "x"), {"label": "FY 2020"})
        self.assertEqual((c["basis"], c["financial"], c["date"]), ("asof", True, "2021-01-20"))
        c = dcf.classify_asof(None, (None, "sem evidência"), {"label": "FY 2020"})
        self.assertEqual((c["basis"], c["financial"], c["date"]), ("missing", None, None))

    def test_fca_reader_uses_only_the_cache_and_only_versions_received_by_asof(self):
        self.assertIsNone(dcf.br_sector_asof(BR_CD, BR_CNPJ, T))                 # nothing cached: no dated sector, no download
        with BrSnapshot(LATER, fca=FCA):
            self.assertEqual(dcf.br_sector_asof(BR_CD, BR_CNPJ, T), {"sector": "Comércio (Atacado e Varejo)", "date": "2021-05-28", "versao": 2, "year": 2021})
            self.assertEqual(dcf.br_sector_asof(BR_CD, BR_CNPJ, "2020-12-31")["date"], "2020-05-29")
            self.assertEqual(dcf.br_sector_asof(BR_CD, BR_CNPJ, "2022-12-31")["sector"], "Bancos")
            self.assertIsNone(dcf.br_sector_asof("12345", "00.000.000/0001-00", T))
            self.assertIsNone(dcf.br_sector_asof(BR_CD, BR_CNPJ, "2018-06-30"))  # no FCA of 2016-2018 in the cache
        self.assertIsNone(dcf.br_sector_asof(BR_CD, BR_CNPJ, T))

    # ---- 3. nothing decides: no number, the user is asked
    def undecided(self, d):
        p = d["pit"]
        self.assertEqual((p["coverage"], p["mode"], p["hybrid"]), ("incomplete", "historical", []))
        self.assertIn("model", p["missing"])
        self.assertIn("model", d["missing"])
        self.assertEqual((p["classification"]["basis"], p["classification"]["model"], p["classification"]["financial"]), ("missing", None, None))
        self.assertEqual((p["components"]["model"]["value"], p["components"]["model"]["basis"]), (None, "missing"))
        self.assertEqual((d["valuation"], d["projection"], d["scenarios"], d["sensitivity"], d["reverse"]), (None, [], {}, {}, {}))
        self.assertNotIn("drivers_used", d)
        self.assertIn("model=fcff", d["warnings"][0][0])
        self.assertIn("model=rim", d["warnings"][0][1])
        self.assertIn("não determinado", d["model_reason"][0])
        self.assertIsNone(d["sector"])
        self.assertEqual((sentinels(d), late_dates(d, T), d["_today_calls"]), ([], [], {"wacc": 0, "quote": 0}))
        follows_contract(d)

    def test_holding_with_a_commercial_dre_asks_for_the_model(self):
        a = run_br(T, filings=self.HOLDING, sector="Seguradoras e Corretoras")
        self.undecided(a)
        self.assertIn("equivalência patrimonial", a["pit"]["classification"]["source"])
        # whatever the register says today — an insurer, a bank, a retailer — the answer is the same
        for label in ("Seguradoras e Corretoras", "Bancos", "Comércio"):
            b = run_br(LATER, filings=self.HOLDING, sector=label)
            self.assertEqual(diff(without_labels(a), without_labels(b)), [], label)
            self.assertNotIn(label, canon(b))

    def test_unrecognised_form_asks_for_the_model(self):
        d = run_br(LATER, filings=br_filings(layout="unknown"), sector="Bancos")
        self.undecided(d)
        self.assertIn("não reconhecido", d["pit"]["classification"]["source"])

    # ---- explicit model=: the user's
    def test_explicit_model_is_honoured_and_marked_as_the_users(self):
        for model in ("rim", "fcff"):
            d = run_br(LATER, a={"model": model}, filings=self.HOLDING, sector="Seguradoras e Corretoras")
            p = d["pit"]
            self.assertEqual((d["model"], p["coverage"], p["missing"]), (model, "complete", []), model)
            self.assertEqual((p["classification"]["basis"], p["classification"]["model"], p["classification"]["source"]),
                             ("user", model, "premissa do usuário (model=)"))
            m = p["components"]["model"]
            self.assertEqual((m["value"], m["basis"], m["date"]), (model, "user", None))
            self.assertIn("model", p["user"])
            self.assertIsNotNone(d["valuation"]["per_share"], model)
            self.assertFalse(any("forçado" in w[0] for w in d["warnings"]))        # there was no automatic model to override
            self.assertEqual((sentinels(d), d["_today_calls"]), ([], {"wacc": 0, "quote": 0}))
            follows_contract(d)
        # with as-of evidence a forced model is still the user's, and says what the evidence would give
        d = run_br(T, a={"model": "rim"})
        self.assertEqual((d["model"], d["pit"]["classification"]["basis"]), ("rim", "user"))
        self.assertTrue(any("forçado" in w[0] and "FCFF" in w[0] for w in d["warnings"]))

    # ---- 4. hybrid: today's label, marked
    def test_hybrid_uses_todays_label_marked(self):
        today = date.today().isoformat()
        for label, model in (("Seguradoras e Corretoras", "rim"), ("Comércio", "fcff")):
            d = run_br(NOW, a={"mode": "hybrid"}, filings=self.HOLDING, sector=label)
            p = d["pit"]
            self.assertEqual((d["model"], p["mode"], p["coverage"]), (model, "hybrid", "complete"), label)
            self.assertIn("model", p["hybrid"])
            m = p["components"]["model"]
            self.assertEqual((m["value"], m["basis"], m["hybrid"], m["date"]), (model, "current", True, today))
            self.assertEqual(m["source"], f"setor do cadastro CVM de hoje: {label}")
            cls = p["classification"]
            self.assertEqual((cls["basis"], cls["sector"], cls["sector_basis"], cls["date"]), ("current", label, "current", today))
            self.assertEqual(d["sector"], label)
            self.assertIn("model", d["warnings"][0][0])
            self.assertIsNotNone(d["valuation"]["per_share"])
            follows_contract(d)
        # hybrid fills only what the date lacks: with as-of evidence the model is not today's
        d = run_br(NOW, a={"mode": "hybrid"}, sector="Bancos")
        self.assertEqual((d["model"], d["pit"]["classification"]["basis"]), ("fcff", "statements"))
        self.assertNotIn("model", d["pit"]["hybrid"])
        self.assertNotIn("Bancos", canon(d))

    def test_a_hybrid_run_does_not_leave_todays_label_for_a_historical_one(self):
        with BrSnapshot(NOW, filings=self.HOLDING, sector="Bancos"):
            h = dcf.calc(BR_T, {"a": json.dumps({"asof": T, "mode": "hybrid"})})
            self.assertEqual(h["model"], "rim")
            d = dcf.calc(BR_T, {"a": json.dumps({"asof": T})})          # same caches (base, price, WACC as of T)
            w = wacc.wacc(BR_T, {"asof": T})
        self.assertEqual((d["pit"]["classification"]["basis"], d["valuation"]), ("missing", None))
        self.assertNotIn("Bancos", canon(d))
        self.assertFalse(w["financial"])
        self.assertTrue(any("não há evidência datada" in n for n in w["notes"]))

    # ---- 5. without asof nothing changes
    def test_without_asof_todays_label_decides_as_before(self):
        d = run_br(LATER, asof=None, sector="Bancos")
        self.assertEqual((d["model"], d["pit"]["mode"], d["sector"], d["financial"]), ("rim", "current", "Bancos", True))
        self.assertNotIn("model", d["pit"]["components"])
        self.assertIn("setor CVM: Bancos", d["model_reason"][0])
        d = run_br(LATER, asof=None, filings=self.HOLDING, sector="Comércio")
        self.assertEqual((d["model"], d["pit"]["mode"], d["sector"]), ("fcff", "current", "Comércio"))
        self.assertIsNotNone(d["valuation"])

    # ---- US: no dated SIC in the stored data, the statements decide
    def test_us_statements_decide_and_todays_sic_is_never_read(self):
        a = run_us(T)
        self.assertEqual((a["model"], a["pit"]["classification"]["basis"], a["pit"]["classification"]["date"]), ("fcff", "statements", "2021-02-15"))
        for sic in ("7372", "6021", "6311"):                        # software, a national bank, a life insurer — today
            b = run_us(LATER, sic=sic)
            self.assertEqual(diff(without_labels(a), without_labels(b)), [], sic)
            self.assertIsNone(b["sector"])
        bank = run_us(T, kind="bank", sic="3570")
        self.assertEqual((bank["model"], bank["pit"]["classification"]["basis"], bank["pit"]["coverage"]), ("rim", "statements", "complete"))
        self.assertIn("Deposits", bank["pit"]["classification"]["source"])
        self.assertEqual(diff(without_labels(bank), without_labels(run_us(LATER, kind="bank", sic="6021"))), [])
        for kind in ("mixed", "unclassified"):
            a = run_us(T, kind=kind, sic="6021")
            self.undecided(a)
            self.assertEqual(diff(without_labels(a), without_labels(run_us(LATER, kind=kind, sic="3570"))), [], kind)
            forced = run_us(LATER, kind=kind, a={"model": "rim"}, sic="3570")
            self.assertEqual((forced["model"], forced["pit"]["classification"]["basis"], "model" in forced["pit"]["user"]), ("rim", "user", True))
        with UsSnapshot(LATER, kind="unclassified", sic="6021"):
            h = dcf.calc(US_T, {"refresh": "1", "a": json.dumps({"asof": T, "mode": "hybrid"})})
        m = h["pit"]["components"]["model"]
        self.assertEqual((h["model"], m["basis"], m["hybrid"], "model" in h["pit"]["hybrid"]), ("rim", "current", True, True))
        self.assertIn("SIC de hoje: 6021", m["source"])
        with UsSnapshot(LATER, sic="6021"):
            now = dcf.calc(US_T, {"refresh": "1"})                      # without asof: today's SIC, as before
        self.assertEqual((now["model"], now["pit"]["mode"]), ("rim", "current"))


class BrRestatementTest(unittest.TestCase):
    """CVM's files keep the numbers of the last version only. A worker that never loaded the original FY 2020 cannot
    know what the market had on T: it must say so, and never use the restated numbers."""

    def test_fresh_install_after_the_restatement(self):
        d = run_br(LATER, cvm_replaces=True)
        p = d["pit"]
        self.assertEqual(p["coverage"], "incomplete")
        self.assertIn("filings", p["missing"])
        self.assertEqual(len(p["superseded"]), 1)
        self.assertIn("DFP 2020-12-31 v1 (recebida em 2021-03-20; os números nos dados são da v2, de 2021-09-01)", p["superseded"][0])
        self.assertTrue(any("não estão mais nos dados" in w[0] for w in d["warnings"]))
        # what is left is older and dated: FY 2019 (no LTM: the quarter cannot be bridged without FY 2020)
        self.assertEqual(p["components"]["filings"]["value"], "FY 2019")
        self.assertEqual({f["versao"] for f in d["basis"]["filings"]}, {1})
        restated = br_rev(2020) * 1.5
        self.assertFalse([path for path, v in walk(d) if isinstance(v, float) and abs(v - restated) < 1.0])
        self.assertEqual(late_dates(d, T, ok=("superseded", "warnings")), [])
        self.assertEqual((sentinels(d), d["_today_calls"]), ([], {"wacc": 0, "quote": 0}))
        follows_contract(d)

    def test_share_count_row_replaced_by_a_later_version(self):
        # the worker has the original statements (loaded then), but the composição file now carries the restated
        # filing's row: the count of 2020-12-31 known on 2021-03-22 is gone -> said, and the older count is dated
        a, b = run_br("2021-03-22", asof="2021-03-22"), run_br(LATER, asof="2021-03-22")
        self.assertEqual((a["pit"]["coverage"], a["pit"]["components"]["shares"]["date"]), ("complete", "2020-12-31"))
        p = b["pit"]
        self.assertEqual((p["coverage"], p["components"]["shares"]["date"]), ("incomplete", "2020-09-30"))
        self.assertIn("composição do capital DFP 2020-12-31", p["superseded"][0])
        self.assertEqual(p["components"]["shares"]["value"], 1e8)        # the Q3 2020 count, not the restated 1.3e8
        self.assertEqual(sentinels(b), [])

    def test_history_with_a_hole_has_no_two_year_growth(self):
        hole = [f for f in V1_ONLY if f["dt"] != "2018-12-31"]
        d = run_br(T, filings=hole)
        by = {h["label"]: h for h in d["history"]}
        self.assertNotIn("FY 2018", by)
        self.assertIsNone(by["FY 2019"]["growth"])                      # 2017 -> 2019 is not one year of growth
        self.assertAlmostEqual(by["FY 2020"]["growth"], 6.0)
        self.assertAlmostEqual(d["medians"]["growth"], 6.0)


class BrConverseTest(unittest.TestCase):
    """An input that existed at T is taken away while later data and today's sources (sentinels) are there for the
    taking: the answer is incomplete, has no number, and holds nothing of today."""

    def check(self, d, missing, valuation_none=True):
        p = d["pit"]
        self.assertEqual(p["coverage"], "incomplete")
        for k in missing:
            self.assertIn(k, p["missing"])
            self.assertEqual((p["components"][k]["value"], p["components"][k]["basis"]), (None, "missing"), k)
        if valuation_none:
            self.assertIsNone(d["valuation"])
        self.assertEqual((p["mode"], p["hybrid"]), ("historical", []))
        self.assertEqual(sentinels(d), [])
        self.assertEqual(late_dates(d, T), [])
        self.assertEqual(d["_today_calls"], {"wacc": 0, "quote": 0})
        self.assertIn("incompleta", d["warnings"][0][0])
        follows_contract(d)

    def test_no_risk_free_rate_at_t(self):
        d = run_br(LATER, drop_rf_until=T)            # settlements stored only from the day after T (rate + 500 bp)
        self.check(d, ["rf"])
        self.assertIsNone(d["wacc"]["wacc"])

    def test_no_recent_price_at_t(self):
        d = run_br(LATER, drop_prices_from="2021-05-25")   # last close 37 days before T; closes resume after T (x3)
        self.check(d, ["price", "e"])
        self.assertIn("price", d["pit"]["too_old"])
        self.assertEqual(d["pit"]["unverified_reason"], "price_missing")
        self.assertIn("shares", d["pit"]["missing"])

    def test_no_share_count_at_t(self):
        self.check(run_br(LATER, drop_shares=True), ["shares", "e"])

    def test_not_enough_index_history_for_beta(self):
        self.check(run_br(LATER, drop_index_before="2021-01-04"), ["beta"])

    def test_no_event_list_means_no_price_from_restated_closes(self):
        d = run_br(LATER, drop_events=True)
        self.check(d, ["price", "e"])
        self.assertIn("eventos", d["errors"]["price"])

    def test_no_event_list_with_as_traded_closes_leaves_the_count_unconverted(self):
        d = run_br(LATER, drop_events=True, prices="raw")
        p = d["pit"]
        self.assertEqual(p["components"]["price"]["value"], br_traded(T))      # an as-traded close needs no list …
        self.assertEqual((p["unverified"], p["unverified_reason"]), (["shares"], "events_missing"))   # … the count does
        self.assertEqual((p["coverage"], d["valuation"], sentinels(d)), ("incomplete", None, []))
        self.assertIsNone(p["components"]["shares"]["value"])
        self.assertEqual(d["inputs"]["shares"]["filed"], 9.8e7)

    def test_no_statement_received_by_t(self):
        undated = [{**f, "rec": None} for f in br_filings() if f["rec"] <= T] + [f for f in br_filings() if f["rec"] > T]
        with self.assertRaises(LookupError) as e:
            run_br(LATER, filings=undated)
        self.assertIn("cobertura incompleta", str(e.exception))

    def test_typed_wacc_without_a_price_gives_no_per_share_value(self):
        d = run_br(LATER, a={"wacc": 12}, drop_prices_from="2021-05-25")
        self.check(d, ["price"], valuation_none=False)
        v = d["valuation"]
        self.assertIsNotNone(v["ev"])
        self.assertEqual((v["per_share"], v["upside"], v["market_cap"]), (None, None, None))   # the count is unverified
        self.assertEqual(d["pit"]["components"]["exit"]["basis"], "convention")                 # no EV/EBITDA from it


class BrHybridTest(unittest.TestCase):
    """mode=hybrid: what T lacks comes from today, each one marked with its own date and source; the rest stays."""

    def marks(self, d, expected: list[str]):
        p = d["pit"]
        self.assertEqual((p["mode"], p["mode_requested"]), ("hybrid", "hybrid"))
        self.assertEqual(sorted(p["hybrid"]), sorted(expected))
        for k, c in p["components"].items():
            if k in expected:
                self.assertEqual((c["basis"], c["hybrid"]), ("current", True), k)
                self.assertGreater(c["date"][:10], T, k)
                self.assertTrue(c["source"], k)
            else:
                self.assertNotEqual(c["basis"], "current", k)
                self.assertFalse(c.get("hybrid"), k)
                if c["basis"] == "historical":
                    self.assertLessEqual(c["date"][:10], T, k)
        self.assertIn("HÍBRIDA", d["warnings"][0][0])
        for k in expected:
            self.assertIn(k, d["warnings"][0][0])
        follows_contract(d)

    def test_rate_fallbacks_are_marked(self):
        d = run_br(NOW, a={"mode": "hybrid"}, drop_rf_until=T)
        self.marks(d, ["rf", "infl", "g"])          # no rf at T; Brazil has no historical implied inflation (g rests on it)
        c = d["pit"]["components"]
        self.assertEqual((c["rf"]["value"], c["rf"]["date"], c["rf"]["source"]), (SENTINEL / 100, NOW, "SENTINEL rf"))
        self.assertEqual((c["beta"]["basis"], c["e"]["basis"], c["kd"]["basis"]), ("historical",) * 3)
        self.assertEqual(d["pit"]["coverage"], "complete")
        # every value of today in the answer sits under a marked component (or is the g / rf it feeds)
        loose = [path for path, v in sentinels(d) if not any(k in path for k in ("rf", "infl", "g", "wacc_g", "growth", "drivers_used", "sensitivity"))
                 and "warnings" not in path and "notes" not in path]
        self.assertEqual(loose, [])
        # without the opt-in the same world is incomplete and asks nobody
        h = run_br(NOW, drop_rf_until=T)
        self.assertEqual((h["pit"]["mode"], h["pit"]["coverage"], h["_today_calls"]), ("historical", "incomplete", {"wacc": 0, "quote": 0}))

    def test_price_fallback_is_marked_and_cannot_check_the_count(self):
        d = run_br(NOW, a={"mode": "hybrid"}, drop_prices_from="2021-05-25")
        self.marks(d, ["price", "e", "infl", "g", "exit"] if d["pit"]["components"]["exit"]["basis"] == "current" else ["price", "e", "infl", "g"])
        p = d["pit"]
        self.assertEqual((p["components"]["price"]["value"], p["components"]["price"]["date"]), (SENTINEL, NOW))
        # today's price and market cap do not convert or check a count filed in 2021: still unverified, not used
        self.assertEqual((p["unverified"], p["unverified_reason"], p["coverage"]), (["shares"], "price_missing", "incomplete"))
        self.assertIsNone(p["components"]["shares"]["value"])
        self.assertEqual(d["inputs"]["shares"]["filed"], 9.8e7)          # as filed: not x1000 by today's market cap
        self.assertEqual((d["valuation"]["per_share"], d["valuation"]["upside"]), (None, None))

    def test_share_count_fallback_is_marked(self):
        d = run_br(NOW, a={"mode": "hybrid"}, drop_shares=True)
        # (the fixture's composição files are empty for every year, so today's count is missing too: nothing to mark)
        self.assertEqual(d["pit"]["components"]["shares"]["basis"], "missing")
        with BrSnapshot(NOW) as w:
            w.drop_shares = True
            orig = dcf._br_shares
            with mock.patch.object(dcf, "_br_shares", side_effect=lambda cnpj, asof=None, cd=None, lost=None:
                                   None if asof else {"shares": 5e8, "dt_refer": "2026-06-30", "doc": "ITR", "versao": 1,
                                                      "total": 5e8, "treasury": 0.0, "source": "CVM ITR composição do capital (2026-06-30)"}):
                d = dcf.calc(BR_T, {"refresh": "1", "a": json.dumps({"asof": T, "mode": "hybrid"})})
            self.assertIsNotNone(orig)
        c = d["pit"]["components"]["shares"]
        self.assertEqual((c["value"], c["date"], c["basis"], c["hybrid"]), (5e8, "2026-06-30", "current", True))
        self.assertIn("shares", d["pit"]["hybrid"])


class BrLeakDetectorTest(unittest.TestCase):
    """Proof 1 can fail: each look-ahead injected into the data path shows up in the comparison of the two snapshots
    (or is refused by the assembler's guard)."""

    def shows(self, *patches) -> list[str]:
        def outcome(known):
            try:
                return run_br(known)
            except Exception as e:
                return {"refused": f"{type(e).__name__}: {e}"}
        with ExitStack() as st:
            for p in patches:
                st.enter_context(p)
            a, b = outcome(T), outcome(LATER)
        return diff(without_labels(a), without_labels(b)) + [str(x) for x in late_dates(b, T)]

    def test_no_injection_no_difference(self):
        self.assertEqual(self.shows(), [])

    def test_statements_ignoring_the_receipt_date(self):
        orig = dcf._pit_versions
        leak = mock.patch.object(dcf, "_pit_versions", side_effect=lambda cd, doc, asof, excluded: orig(cd, doc, None, excluded))
        found = self.shows(leak)
        self.assertTrue(any("refused" in x and "posteriores" in x for x in found), found[:3])     # the guard refuses it
        # … and without the guard the comparison still catches it
        leak = mock.patch.object(dcf, "_pit_versions", side_effect=lambda cd, doc, asof, excluded: orig(cd, doc, None, excluded))
        found = self.shows(leak, mock.patch.object(dcf, "_guard_base", side_effect=lambda base, asof: (base, [])))
        self.assertTrue(any(x.startswith(".history") for x in found), found[:3])
        self.assertTrue(any(x.startswith(".valuation") for x in found))

    def test_restated_version_preferred_over_the_one_known_at_t(self):
        orig = dcf._pit_versions

        def latest_version_of_past_periods(cd, doc, asof, excluded):
            rows = orig(cd, doc, asof, excluded)
            newest = {r["dt_refer"]: r["versao"] for r in orig(cd, doc, None, None)}
            return [{**r, "versao": newest.get(r["dt_refer"], r["versao"])} for r in rows]
        found = self.shows(mock.patch.object(dcf, "_pit_versions", side_effect=latest_version_of_past_periods),
                           mock.patch.object(dcf, "_guard_base", side_effect=lambda base, asof: (base, [])))
        self.assertTrue(any(x.startswith(".valuation.per_share") for x in found), found[:3])

    def test_price_of_the_latest_bar(self):
        orig = dcf._price

        def leaky(ticker, asof):
            d = orig(ticker, asof)
            return {**d, "price": app.h_prices({}, ticker)["bars"][-1]["close"]} if asof else d
        found = self.shows(mock.patch.object(dcf, "_price", side_effect=leaky))
        self.assertTrue(any(x.startswith(".pit.components.price.value") for x in found), found[:3])

    def test_restated_close_not_taken_back_to_as_traded(self):
        found = self.shows(mock.patch.object(dcf, "as_traded", side_effect=lambda close, day, source, events, known=None: (close, 1.0, None)))
        self.assertTrue(any(x.startswith(".pit.components.price.value") for x in found), found[:3])

    def test_share_count_of_a_later_filing(self):
        real = store.rows      # the "received by asof" filter of the share count taken away

        def rows(sql, args=()):
            if sql.startswith("SELECT DISTINCT doc, dt_refer, versao FROM fundamental_fact"):
                return real("SELECT DISTINCT doc, dt_refer, versao FROM fundamental_fact WHERE cd_cvm=?", (args[0],))
            return real(sql, args)
        found = self.shows(mock.patch.object(store, "rows", side_effect=rows))
        self.assertTrue(any(x.startswith(".pit.components.shares") for x in found), found[:3])

    def test_risk_free_rate_of_the_last_stored_settlement(self):
        def leaky(asof, out, errors):
            h = curveanalytics.history([])[-1]
            out["rf"] = wacc._hist(asof, next(x for x in h["rates"] if x is not None), "B3 DI1")
        found = self.shows(mock.patch.object(wacc, "_rates_br_asof", side_effect=leaky))
        self.assertTrue(any(x.startswith(".pit.components.rf.value") for x in found), found[:3])

    def test_beta_on_the_adjusted_series_served_today(self):
        # the leak this review found and fixed: app.adjusted folds every later dividend into each close and rounds to
        # four decimals, so the 2-year beta as of T moved in the 6th digit after each dividend paid since
        served = mock.patch.object(wacc, "closes_asof", side_effect=lambda t, asof: stats_api.closes(t)[0])
        found = self.shows(served)
        self.assertTrue(any(x.startswith(".pit.components.beta.value") for x in found), found[:3])
        self.assertTrue(any(x.startswith(".valuation.per_share") for x in found))

    def test_todays_sector_passed_off_as_the_sector_of_t(self):
        def shows(*patches):
            with ExitStack() as st:
                for p in patches:
                    st.enter_context(p)
                a, b = run_br(T), run_br(LATER, sector="Bancos")
            return diff(without_labels(a), without_labels(b))
        self.assertEqual(shows(), [])
        leak = mock.patch.object(dcf, "br_sector_asof", side_effect=lambda cd, cnpj, asof: {
            "sector": cvm.company(cd)["sector"], "date": asof, "versao": 1, "year": int(asof[:4])})
        found = shows(leak)
        self.assertTrue(any(x.startswith(".model: 'fcff' != 'rim'") for x in found), found[:3])

    def test_beta_window_running_past_t(self):
        orig = wacc.beta_asof      # the two years ending at the last close there is, whatever asof says
        found = self.shows(mock.patch.object(wacc, "closes_asof", side_effect=lambda t, asof: stats_api.closes(t)[0]),
                           mock.patch.object(wacc, "beta_asof", side_effect=lambda sec, bench, asof, period="2Y": orig(sec, bench, max(sec))))
        self.assertTrue(any(x.startswith(".pit.components.beta") for x in found), found[:3])


class BrRoundingTest(unittest.TestCase):
    """What cannot be byte-identical: brapi rounds its restated closes to the cent, and a 3:1 split or a 10% bonus is
    not exact in binary. The declared inputs and the coverage are still the same, and the values agree to the size of
    that rounding (half a cent of a restated close, times the factor)."""

    EVENTS = [("2021-05-14", "DESDOBRAMENTO", 2.0), ("2022-03-11", "BONIFICACAO", 1.1), ("2023-03-10", "DESDOBRAMENTO", 3.0)]

    def test_values_agree_within_the_vendor_rounding(self):
        a, b = run_br(T, events=self.EVENTS, cents=True), run_br(LATER, events=self.EVENTS, cents=True)
        ca, cb = a["pit"]["components"], b["pit"]["components"]
        self.assertEqual({k: (c["basis"], c["date"]) for k, c in ca.items()}, {k: (c["basis"], c["date"]) for k, c in cb.items()})
        self.assertEqual((a["pit"]["coverage"], a["pit"]["missing"]), (b["pit"]["coverage"], b["pit"]["missing"]))
        true = br_traded(T, self.EVENTS)
        self.assertAlmostEqual(ca["price"]["value"], true, delta=0.005)                 # as traded, rounded to the cent
        self.assertAlmostEqual(cb["price"]["value"], true, delta=0.005 * 3.3)           # restated ÷3.3, rounded, × 3.3
        self.assertAlmostEqual(cb["beta"]["value"], ca["beta"]["value"], delta=0.02)
        self.assertAlmostEqual(b["valuation"]["per_share"] / a["valuation"]["per_share"], 1.0, delta=0.01)
        self.assertEqual(ca["shares"]["value"], cb["shares"]["value"])
        self.assertEqual((late_dates(b, T), sentinels(b)), ([], []))


class BrShareUnitTest(unittest.TestCase):
    """The unit of the CVM share count (units or thousands) checked by the filing's own earnings per share: it needs
    no book equity, so zero/negative-equity names and genuinely tiny P/B are settled too."""

    def unit(self, **every):
        d = run_br(T, filings=br_filings(**every))
        p = d["pit"]
        return d, p, p["components"]["shares"].get("unit_check") or {}

    def test_pure_functions(self):
        rows = [{"statement": "DRE", "ordem": "ÚLTIMO", "dt_ini": "2021-01-01", "dt_fim": "2021-03-31", "cd_conta": c, "ds_conta": lab,
                 "value": v, "escala": "MIL"} for c, lab, v in [
            ("3.11", "Lucro/Prejuízo Consolidado do Período", 1100.0), ("3.11.01", "Atribuído a Sócios da Empresa Controladora", 1000.0),
            ("3.99.01.01", "ON", 1.0), ("3.99.01.02", "PN", 1.1), ("3.99.02.01", "ON", 0.9)]]
        e = dcf.eps_shares(rows)
        self.assertEqual((e["ni"], e["eps"]), (1_000_000.0, [1.0, 1.1]))          # parent's income x1000 (MIL); basic EPS, unscaled
        self.assertAlmostEqual(e["low"], 1e6 / 1.1)
        self.assertEqual(e["high"], 1e6)
        self.assertEqual(dcf.eps_scale(950_000.0, e), (1.0, "ok"))
        self.assertEqual(dcf.eps_scale(950.0, e), (1000.0, "scaled"))
        self.assertEqual(dcf.eps_scale(950_000_000.0, e), (1.0, None))            # e.g. EPS per lot of a thousand
        self.assertEqual(dcf.eps_scale(950.0, None), (1.0, None))
        # the quarter column of an ITR is not mixed with the year-to-date one
        q = [{**r, "dt_ini": "2021-07-01", "value": r["value"] / 3} for r in rows[:2]] + \
            [{**r, "dt_ini": "2021-01-01"} for r in rows]
        self.assertEqual(dcf.eps_shares(q)["ni"], 1_000_000.0)
        loss = [{**r, "value": -r["value"]} for r in rows]
        self.assertEqual(dcf.eps_scale(950_000.0, dcf.eps_shares(loss)), (1.0, "ok"))    # a loss with a negative EPS works
        self.assertIsNone(dcf.eps_shares([{**r, "value": -r["value"]} if r["cd_conta"].startswith("3.99") else r for r in rows]))
        self.assertIsNone(dcf.eps_shares([{**r, "value": 0.001} if r["cd_conta"].startswith("3.99") else r for r in rows]))
        self.assertIsNone(dcf.eps_shares([r for r in rows if not r["cd_conta"].startswith("3.99")]))

    def test_count_dated_after_a_stale_close_goes_back_through_the_events(self):
        ev = {"date": "2021-06-15", "type": "DESDOBRAMENTO", "factor": 2.0}
        base = {"market": "BR", "balance": {"equity": 1000.0},
                "shares": {"shares": 200.0, "dt_refer": "2021-06-20", "doc": "ITR", "versao": 1, "source": "CVM"}}
        px = {"price": 10.0, "date": "2021-06-10", "events": [("2021-06-15", 2.0)], "events_detail": [ev]}
        sh = dcf.shares_asof(base, px)["shares"]            # 200 shares after the split = 100 of the close's shares
        self.assertEqual((sh["shares"], sh["share_factor"], sh["scale_status"], sh["events_used"]), (100.0, 0.5, "ok", [ev]))
        sh = dcf.shares_asof(base, {**px, "events": None, "events_detail": []})["shares"]
        self.assertEqual((sh["scale_status"], sh["unverified_reason"]), ("unverified", "events_missing"))

    def test_negative_equity_is_settled_by_eps(self):
        d, p, u = self.unit(eq=-1.0)
        self.assertEqual((p["share_scale"], u["basis"], p["coverage"]), ("ok", "eps", "complete"))
        self.assertEqual(p["components"]["shares"]["value"], 1.96e8)
        self.assertIsNotNone(d["valuation"]["per_share"])
        self.assertEqual(u["eps"]["filing"], "ITR 2021-03-31 v1")
        follows_contract(d)

    def test_negative_equity_and_a_count_in_thousands(self):
        d, p, u = self.unit(eq=-1.0, unit=0.001)
        self.assertEqual((p["share_scale"], u["basis"], p["coverage"]), ("scaled", "eps", "complete"))
        self.assertEqual(p["components"]["shares"]["value"], 1.96e8)
        self.assertTrue(any("lucro ÷ lucro por ação" in w[0] for w in d["warnings"]))
        units = self.unit(eq=-1.0)[0]
        self.assertAlmostEqual(d["valuation"]["per_share"], units["valuation"]["per_share"])

    def test_tiny_true_price_to_book_is_settled_by_eps(self):
        d, p, u = self.unit(eq=60.0)                 # P/B 0.037 in units, 37 if it were thousands: equity says nothing
        self.assertEqual(u["pb"] is not None and u["pb"] < 0.05, True)
        self.assertEqual((p["share_scale"], u["basis"], p["coverage"]), ("ok", "eps", "complete"))

    def test_both_checks_agree(self):
        self.assertEqual(self.unit()[2]["basis"], "pb+eps")
        d, p, u = self.unit(unit=0.001)
        self.assertEqual((p["share_scale"], u["basis"], p["components"]["shares"]["value"]), ("scaled", "pb+eps", 1.96e8))

    def test_without_eps_the_old_rule_stands(self):
        d, p, u = self.unit(eps=None)
        self.assertEqual((p["share_scale"], u["basis"], u["eps"]), ("ok", "pb", None))
        d, p, u = self.unit(eps=None, eq=-1.0)
        self.assertEqual((p["share_scale"], p["unverified_reason"], p["coverage"], d["valuation"]), ("unverified", "unit", "incomplete", None))

    def test_eps_that_says_nothing_is_ignored(self):
        d, p, u = self.unit(eps="lot")               # per lot of a thousand shares: neither units nor thousands
        self.assertEqual((p["share_scale"], u["basis"], u["eps"]["status"]), ("ok", "pb", None))

    def test_checks_that_disagree_leave_the_count_unverified(self):
        # a count written in thousands (P/B says x1000) whose filing reports EPS per lot of a thousand (EPS says units)
        d, p, u = self.unit(unit=0.001, eps="lot")
        self.assertEqual((p["share_scale"], p["unverified_reason"], p["coverage"]), ("unverified", "unit_conflict", "incomplete"))
        self.assertIsNone(d["valuation"])
        self.assertTrue(any("discordam" in w[0] for w in d["warnings"]))


class HandArithmeticTest(unittest.TestCase):
    """The valuation of the Brazilian world as of T recomputed from the fixture's definitions with plain arithmetic
    (no function of the product): beta, WACC, FCFF projection, terminal value, equity bridge, value per share."""

    def test_brazil_as_of_t(self):
        d = run_br(T)
        rev = br_rev
        # ---- statements known at T: FY 2016-2020 (medians), LTM to 2021-03-31 (base), balance of 2021-03-31
        ltm_rev = rev(2021) * 0.25 * 1.04 + rev(2020) - rev(2020) * 0.25
        nwc = lambda r: (0.4 * r - 1e8 - 5e7) - (0.25 * r - 1e8)                # (CA − cash − investments) − (CL − short-term debt)
        nwc_pct = statistics.median(nwc(rev(y)) / rev(y) for y in range(2016, 2021))
        nwc0 = nwc(rev(2021))
        net_debt = (1e8 + 4e8) - (1e8 + 5e7)
        shares = (1e8 - 2e6) * 2                                                 # filed 2021-03-31, 2:1 split on 2021-05-14
        price = br_value(T) / 2
        # ---- cost of capital
        in_t_shares = {dd: br_value(dd) / 2 for dd in DAYS if dd <= T}          # every close in the shares of T
        adj = dict(in_t_shares)
        for ex, amount in BR_DIVS:                                              # proceeds with rights up to T, back-adjusted
            if ex <= T:
                k = 1 - (amount / (2 if ex <= "2021-05-14" else 1)) / in_t_shares[ex]
                for dd in adj:
                    if dd <= ex:
                        adj[dd] *= k
        beta = ols_beta(adj, {dd: br_ibov(dd) for dd in DAYS if dd <= T}, T)
        rf = br_di10(T)
        ke = rf + beta * 5.0
        kd = 0.03 * rev(2020) / ((5e8 + 5e8) / 2) * 100
        e = price * shares
        w = (e / (e + net_debt) * ke + net_debt / (e + net_debt) * kd * (1 - 0.34)) / 100
        c = d["pit"]["components"]
        self.assertAlmostEqual(c["beta"]["value"], beta, places=9)
        self.assertAlmostEqual(c["kd"]["value"], kd, places=9)
        self.assertAlmostEqual(d["wacc"]["ke"], ke, places=9)
        self.assertAlmostEqual(d["valuation"]["wacc"], w * 100, places=9)
        # ---- projection: 5 years from the LTM; growth fades 6% -> g; margin 20%, D&A 5%, capex 7%, tax 30%
        g = 0.04                                                                 # Brazil has no implied inflation at T: convention
        growth = [0.06 + (g - 0.06) * i / 4 for i in range(5)]
        fcff, r_prev, n_prev = [], ltm_rev, nwc0
        for gi in growth:
            r = r_prev * (1 + gi)
            n = r * nwc_pct
            fcff.append(0.2 * r * (1 - 0.3) + 0.05 * r - 0.07 * r - (n - n_prev))
            r_prev, n_prev = r, n
        # ---- timing: periods end each 31 March; on T, 274 of the first period's 365 days are still ahead; mid-period
        frac1 = (date(2022, 3, 31) - date(2021, 6, 30)).days / (date(2022, 3, 31) - date(2021, 3, 31)).days
        self.assertAlmostEqual(frac1, 274 / 365)
        t_end = [frac1 + i for i in range(5)]
        fracs = [frac1, 1, 1, 1, 1]
        pv = sum(f * fr * (1 + w) ** -(te - fr / 2) for f, fr, te in zip(fcff, fracs, t_end))
        tv = fcff[-1] * (1 + g) / (w - g) * (1 + w) ** 0.5
        ev = pv + tv * (1 + w) ** -t_end[-1]
        equity = ev - net_debt
        v = d["valuation"]
        for got, want in [(v["sum_pv"], pv), (v["tv"], tv), (v["ev"], ev), (v["equity"], equity), (v["per_share"], equity / shares),
                          (v["upside"], (equity / shares / price - 1) * 100), (d["projection"][0]["fcff"], fcff[0]),
                          (d["projection"][4]["fcff"], fcff[4])]:
            self.assertAlmostEqual(got / want, 1.0, places=9)
        self.assertEqual((d["settings"]["base_label"], d["settings"]["tv"], d["settings"]["mid"]), ("LTM 1T21", "gordon", True))


# ====================================================================== United States

US_T, US_BENCH = "TOYV.US", "SPY.US"
US_SPLITS = {US_T: [("2021-06-01", 2.0), ("2022-08-25", 4.0)], US_BENCH: []}     # (ex-date, new shares per old)
US_DIVS = {US_T: [("2019-03-08", 0.20), ("2019-09-06", 0.20), ("2020-03-06", 0.22), ("2020-09-04", 0.22), ("2021-03-05", 0.24),
                  ("2021-06-10", 0.13), ("2021-09-03", 0.13), ("2022-09-02", 0.04), ("2023-03-03", 0.05)],
           US_BENCH: [("2019-06-21", 1.4), ("2020-06-19", 1.4), ("2021-06-18", 1.5), ("2022-06-17", 4.8), ("2023-06-16", 5.0)]}
US_DEI = [(100e6, "2021-01-29", "2021-02-15", "10-K"), (101e6, "2021-04-23", "2021-05-05", "10-Q"),
          (203e6, "2021-07-23", "2021-08-05", "10-Q"), (820e6, "2023-01-27", "2023-02-15", "10-K")]


def us_value(sym: str, d: str) -> float:
    t = IDX[d]
    base, f2 = (12.0, 7.0) if sym == US_T else (300.0, 11.0)
    return base * (1 + 0.03 * math.sin(t / 3.0) + 0.02 * math.cos(t / f2) + 0.0002 * t) * (3.0 if d > T else 1.0)


def us_traded(sym: str, d: str) -> float:
    """Raw close: a split takes effect on its ex-date."""
    return us_value(sym, d) / math.prod(k for s, k in US_SPLITS[sym] if s <= d)


def us_rev(y: int) -> float:
    return 1e9 * 1.06 ** (y - 2015)


def us_ust(kind: str, y: int, d: str, i: int) -> list:
    b = (1.50 if kind == "nominal" else -0.40) + 0.001 * i + 0.1 * (y - 2020)
    return [b - 1.0, b + (5.0 if d > T else 0.0)]        # [2y, 10y]; after T the 10-year jumps 500 bp


class UsSnapshot:
    """The US sources as a worker running on `known` sees them: SEC companyfacts with every filing made by then, raw
    closes with the splits and dividends that had happened (split_adj and a vendor's adjusted close restated with
    them), Treasury files up to that day, today's SIC code."""

    def __init__(self, known: str, *, sic: str | None = None, drop_rf_from: str | None = None, drop_dei: bool = False,
                 kind: str = "industrial"):
        """kind: what the XBRL facts look like — "industrial" (classified balance sheet), "bank" (unclassified, with
        deposits), "mixed" (unclassified, deposits and inventory: a manufacturer with a finance arm), "unclassified"."""
        self.known, self.drop_rf_from, self.drop_dei, self.kind = known, drop_rf_from, drop_dei, kind
        self.sic = sic or ("3570" if known <= T else "7372")

    def facts(self) -> dict:
        g: dict = {}
        known = self.known

        def add(c, val, end, filed, start, form, fy, fp):
            if filed <= known:
                g.setdefault(c, {"units": {"USD": []}})["units"]["USD"].append(
                    {"val": val, "end": end, "start": start, "filed": filed, "form": form, "fy": fy, "fp": fp})

        def flows(y, share, k, start, end, filed, form, fy, fp):
            rev = us_rev(y) * share * k
            for c, v in {"Revenues": rev, "OperatingIncomeLoss": 0.2 * rev, "DepreciationDepletionAndAmortization": 0.05 * rev,
                         "PaymentsToAcquirePropertyPlantAndEquipment": 0.07 * rev, "IncomeTaxExpenseBenefit": 0.18 * rev * 0.25,
                         "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest": 0.18 * rev,
                         "NetIncomeLoss": 0.135 * rev, "InterestExpense": 22e6 * share * k,
                         "PaymentsOfDividendsCommonStock": 0.04 * rev}.items():
                add(c, v, end, filed, start, form, fy, fp)

        def balance(y, end, k, filed, form, fy, fp):
            rev = us_rev(y) * k
            facts = {"AssetsCurrent": 0.4 * rev, "CashAndCashEquivalentsAtCarryingValue": 100e6 * k, "LiabilitiesCurrent": 0.25 * rev,
                     "LongTermDebtNoncurrent": 400e6 * k, "LongTermDebtCurrent": 50e6,
                     "StockholdersEquity": 800e6 * 1.05 ** (y - 2015) * k, "Assets": 2000e6, "Liabilities": 1000e6}
            if self.kind != "industrial":
                del facts["AssetsCurrent"], facts["LiabilitiesCurrent"]
            if self.kind in ("bank", "mixed"):
                facts["Deposits"] = 900e6 * k
            if self.kind == "mixed":
                facts["InventoryNet"] = 150e6 * k
            for c, v in facts.items():
                add(c, v, end, filed, None, form, fy, fp)

        def year(y, filed, k=1.0, fy=None):
            flows(y, 1.0, k, f"{y}-01-01", f"{y}-12-31", filed, "10-K", fy or y, "FY")
            balance(y, f"{y}-12-31", k, filed, "10-K", fy or y, "FY")

        for y in range(2015, 2021):
            year(y, f"{y + 1}-02-15")
        flows(2020, 0.25, 1.0, "2020-01-01", "2020-03-31", "2020-05-06", "10-Q", 2020, "Q1")
        flows(2021, 0.26, 1.0, "2021-01-01", "2021-03-31", "2021-05-05", "10-Q", 2021, "Q1")
        flows(2020, 0.25, 1.0, "2020-01-01", "2020-03-31", "2021-05-05", "10-Q", 2021, "Q1")       # comparative column
        balance(2021, "2021-03-31", 1.0, "2021-05-05", "10-Q", 2021, "Q1")
        # ---- only public after T
        flows(2021, 0.55, 1.7, "2021-01-01", "2021-06-30", "2021-08-05", "10-Q", 2021, "Q2")       # ends ON T
        flows(2020, 0.50, 1.2, "2020-01-01", "2020-06-30", "2021-08-05", "10-Q", 2021, "Q2")
        balance(2021, "2021-06-30", 1.7, "2021-08-05", "10-Q", 2021, "Q2")
        year(2020, "2022-02-15", k=1.3, fy=2021)                                                    # FY 2020 restated
        year(2021, "2022-02-15", k=2.0)
        year(2022, "2023-02-15", k=2.2)
        year(2023, "2024-02-15", k=2.4)
        dei = [] if self.drop_dei else [{"val": v, "end": end, "filed": filed, "form": form} for v, end, filed, form in US_DEI if filed <= known]
        return {"facts": {"us-gaap": g, "dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": dei}}}}}

    def prices(self, r, years=None):
        sym = r.id
        splits = [(s, k) for s, k in US_SPLITS[sym] if s <= self.known]
        divs = [(ex, a) for ex, a in US_DIVS[sym] if ex <= self.known]
        days = [d for d in DAYS if d <= self.known]
        raw = {d: us_traded(sym, d) for d in days}
        bars = []
        for i, d in enumerate(days):
            f = math.prod(k for s, k in splits if s > d)
            vendor = raw[d] / f                              # a vendor's adjusted close: every later split and dividend
            for ex, a in divs:
                if ex > d and ex in IDX:
                    prev = days[IDX[ex] - 1]
                    vendor *= 1 - a / raw[prev]
            b = {"date": d, "close": raw[d], "adj_close": vendor, "source": "Tiingo", "ingested_at": f"{self.known}T22:00:00+00:00"}
            bars.append({**b, "split_adj": f} if f != 1.0 else b)
        return {"security": {"ticker": sym}, "bars": bars, "sources": ["Tiingo"], "errors": [],
                "dividends": [{"ex_date": ex, "pay_date": "", "approved": "", "rate": a, "label": "CASH"} for ex, a in sorted(divs, reverse=True)]}

    def ust(self, kind, y):
        rows = {d: us_ust(kind, y, d, i) for i, d in enumerate(bdays(f"{y}-01-01", f"{y}-12-31"))
                if d <= self.known and not (self.drop_rf_from and self.drop_rf_from <= d <= T)}
        return {"tenors": [["2 Yr", 2.0], ["10 Yr", 10.0]], "rows": rows}, None, False

    def __enter__(self):
        self.today_wacc = mock.Mock(side_effect=lambda t: current_defaults(t.upper(), "US"))
        self.today_quote = mock.Mock(side_effect=current_security)
        label = {"3570": "Computer & Office Equipment", "7372": "Services-Prepackaged Software", "6021": "National Commercial Banks",
                 "6311": "Life Insurance"}[self.sic]
        self.stack = ExitStack()
        for target, name, kw in [
                (edgar, "lookup", {"return_value": {"cik": 7, "name": "Toy Inc", "ticker": "TOYV"}}),
                (edgar, "companyfacts", {"side_effect": lambda cik: (self.facts(), {})}),
                (edgar, "profile", {"return_value": {"sic": self.sic, "sector": label}}),
                (markets, "prices", {"side_effect": self.prices}),
                (curves, "_ust", {"side_effect": self.ust}),
                (app, "h_security", {"new": self.today_quote}),
                (wacc, "defaults", {"new": self.today_wacc})]:
            self.stack.enter_context(mock.patch.object(target, name, **kw))
        clear_kv()
        return self

    def __exit__(self, *exc):
        self.stack.close()
        clear_kv()


def run_us(known: str, a: dict | None = None, asof: str = T, **kw) -> dict:
    with UsSnapshot(known, **kw) as w:
        d = dcf.calc(US_T, {"refresh": "1", "a": json.dumps({"asof": asof, **(a or {})})})
        d["_today_calls"] = {"wacc": w.today_wacc.call_count, "quote": w.today_quote.call_count}
        return d


class UsVintageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.at_t = run_us(T)
        cls.later = run_us(LATER)

    def test_the_world_at_t_is_valued_from_what_existed_at_t(self):
        d, p = self.at_t, self.at_t["pit"]
        c = p["components"]
        self.assertEqual((p["mode"], p["coverage"], p["missing"]), ("historical", "complete", []))
        self.assertEqual([f["label"] for f in d["basis"]["filings"]][-2:], ["FY 2020", "LTM 03/21"])
        self.assertAlmostEqual(d["history"][-1]["revenue"], us_rev(2021) * 0.26 + us_rev(2020) - us_rev(2020) * 0.25, places=2)
        self.assertAlmostEqual(d["history"][-2]["revenue"], us_rev(2020), places=2)           # as first filed, not x1.3
        self.assertEqual(c["price"]["value"], us_traded(US_T, T))                             # raw close, after the 2:1 split
        # cover page of the 10-Q filed 2021-05-05: 101 M shares on 2021-04-23; the 2:1 split took effect on 2021-06-01
        self.assertEqual(c["shares"]["value"], 202e6)
        self.assertEqual(c["shares"]["events"], [{"date": "2021-06-01", "type": "DESDOBRAMENTO", "factor": 2.0}])
        self.assertEqual(c["e"]["value"], us_traded(US_T, T) * 202e6)
        self.assertEqual((c["rf"]["date"], c["rf"]["value"]), (T, us_ust("nominal", 2021, T, bdays("2021-01-01", T).index(T))[1]))
        self.assertEqual((c["tax"]["value"], c["g"]["basis"], c["g"]["date"]), (21.0, "historical", T))
        for k in ("filings", "net_debt", "shares", "price", "rf", "beta", "e", "d", "kd"):
            self.assertEqual(c[k]["basis"], "historical", k)
            self.assertLessEqual(c[k]["date"][:10], T, k)
        self.assertEqual(d["_today_calls"], {"wacc": 0, "quote": 0})
        follows_contract(d)
        # beta: from the definition, on raw closes put in the shares of T and the dividends gone ex by T
        days = [x for x in DAYS if x <= T]

        def adjusted(sym):
            px = {x: us_value(sym, x) / (2 if sym == US_T else 1) for x in days}
            out = dict(px)
            for ex, a in US_DIVS[sym]:
                if ex <= T:
                    a_t = a / (2 if sym == US_T and ex < "2021-06-01" else 1)
                    k = 1 - a_t / px[days[IDX[ex] - 1]]
                    for x in out:
                        if x < ex:
                            out[x] *= k
            return out
        self.assertAlmostEqual(c["beta"]["value"], ols_beta(adjusted(US_T), adjusted(US_BENCH), T), places=9)

    def test_nothing_that_happened_later_changes_the_answer(self):
        a, b = without_labels(self.at_t), without_labels(self.later)
        self.assertEqual(diff(a, b), [])
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))
        self.assertEqual((late_dates(self.later, T), sentinels(self.later)), ([], []))
        self.assertEqual(self.later["_today_calls"], {"wacc": 0, "quote": 0})
        follows_contract(self.later)

    def test_todays_sic_is_in_neither_answer(self):
        for d in (self.at_t, self.later):                       # SIC 3570 on T, 7372 later: neither is read
            cls = d["pit"]["classification"]
            self.assertEqual((d["sector"], cls["sector"], cls["sector_basis"], cls["basis"], cls["model"], cls["date"]),
                             (None, None, None, "statements", "fcff", "2021-02-15"))
            self.assertIn("balanço classificado", cls["source"])
            self.assertNotIn("SIC", canon(d))

    def test_other_asof_dates(self):
        for asof in ("2021-05-28", "2021-06-01", "2021-05-04", "2021-05-05", "2017-06-30"):
            a, b = run_us(asof, asof=asof), run_us(LATER, asof=asof)
            self.assertEqual(diff(without_labels(a), without_labels(b)), [], asof)
            self.assertEqual((late_dates(b, asof), sentinels(b)), ([], []), asof)
        at = lambda asof: run_us(LATER, asof=asof)["pit"]["components"]
        self.assertEqual((at("2021-05-28")["shares"]["value"], at("2021-06-01")["shares"]["value"]), (101e6, 202e6))   # the split's ex-date
        self.assertEqual((at("2021-05-04")["shares"]["value"], at("2021-05-05")["shares"]["value"]), (100e6, 101e6))   # the 10-Q's filing day
        self.assertEqual((at("2021-05-04")["filings"]["value"], at("2021-05-05")["filings"]["value"]), ("FY 2020", "LTM 03/21"))
        self.assertEqual(at("2017-06-30")["tax"]["value"], 35.0)                                                   # before the TCJA

    def test_wacc_route_on_its_own_gives_the_same_rate(self):
        for snap, ticker, ref in ((UsSnapshot, US_T, self.at_t), (BrSnapshot, BR_T, run_br(T))):
            for known in (T, LATER):
                with snap(known):
                    w = wacc.wacc(ticker, {"asof": T, "refresh": "1"})
                self.assertEqual((w["mode"], w["coverage"]["status"]), ("historical", "complete"), (ticker, known))
                self.assertEqual(w["result"]["wacc"], ref["wacc"]["wacc"], (ticker, known))
                self.assertEqual(w["inputs"]["e"]["value"], ref["pit"]["components"]["e"]["value"], (ticker, known))

    def test_converse_no_treasury_rate_and_no_cover_page(self):
        d = run_us(LATER, drop_rf_from="2021-05-20")              # last Treasury row 42 days before T
        p = d["pit"]
        self.assertEqual((p["coverage"], d["valuation"]), ("incomplete", None))
        self.assertIn("rf", p["missing"])
        self.assertEqual((sentinels(d), late_dates(d, T), d["_today_calls"]), ([], [], {"wacc": 0, "quote": 0}))
        d = run_us(LATER, drop_dei=True)
        self.assertEqual((d["pit"]["coverage"], d["valuation"]), ("incomplete", None))
        self.assertEqual({"shares", "e"} - set(d["pit"]["missing"]), set())
        self.assertEqual(sentinels(d), [])

    def test_the_detector_detects(self):
        def shows(*patches):
            def outcome(known):
                try:
                    return run_us(known)
                except Exception as e:
                    return {"refused": f"{type(e).__name__}: {e}"}
            with ExitStack() as st:
                for p in patches:
                    st.enter_context(p)
                a, b = outcome(T), outcome(LATER)
            return diff(without_labels(a), without_labels(b))
        no_guard = lambda: mock.patch.object(dcf, "_guard_base", side_effect=lambda base, asof: (base, []))
        self.assertEqual(shows(), [])
        found = shows(mock.patch.object(wacc, "filed_by", side_effect=lambda gaap, asof: gaap))              # facts filed later
        self.assertTrue(any("refused" in x for x in found), found[:2])
        found = shows(mock.patch.object(wacc, "filed_by", side_effect=lambda gaap, asof: gaap), no_guard())
        self.assertTrue(any(x.startswith(".valuation") for x in found), found[:2])
        found = shows(mock.patch.object(wacc, "ust_on", side_effect=lambda tables, years, asof: (               # the latest rate
            lambda rows: (rows[max(rows)][1], asof))(tables[-1]["rows"])))
        self.assertTrue(any(x.startswith(".pit.components.rf.value") for x in found), found[:2])
        orig = dcf._us_shares_asof
        found = shows(mock.patch.object(dcf, "_us_shares_asof", side_effect=lambda base, px: base))            # count not converted
        self.assertEqual(found, [])                                    # (not a look-ahead: wrong on both days, see below)
        with mock.patch.object(dcf, "_us_shares_asof", side_effect=lambda base, px: base):
            self.assertEqual(run_us(T)["pit"]["components"]["shares"]["value"], 101e6)       # half the shares of the close
        self.assertIsNotNone(orig)
        served = mock.patch.object(wacc, "closes_asof", side_effect=lambda t, asof: stats_api.closes(t)[0])    # vendor-adjusted closes
        found = shows(served)
        self.assertTrue(all("beta" in x or "wacc" in x.lower() or "valuation" in x or "projection" in x or "sensitivity" in x
                            or "scenarios" in x or "reverse" in x or ".ke" in x for x in found), found[:3])


if __name__ == "__main__":
    unittest.main()
