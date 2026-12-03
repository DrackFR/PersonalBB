from _isolation import TMP as _TMP  # noqa: F401

# DCF / WACC as of a past date (docs/dcf-point-in-time.md): fully historical by default, every input dated, data
# after asof never changes the answer, missing history -> incomplete coverage (or a user assumption), hybrid only when
# asked and marked. Offline: every source is replaced by synthetic data (no network, temp state dirs).

import copy
import json
import math
import unittest
import zipfile
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from personalbb_worker import curveanalytics, curves, dcf, markets, stats_api, store, wacc
from personalbb_worker.sources import cvm, edgar
from personalbb_worker.sources import tesouro_transparente

ASOF = "2021-06-30"
VOLATILE = ("computed_at", "built_at")


def strip(x):
    """Output without wall-clock stamps (they are the only fields allowed to differ between two runs)."""
    if isinstance(x, dict):
        return {k: strip(v) for k, v in x.items() if k not in VOLATILE}
    if isinstance(x, list):
        return [strip(v) for v in x]
    return x


def clear_kv():
    store.db().execute("DELETE FROM kv")
    store.db().commit()


def bdays(start: str, end: str) -> list[str]:
    d, e, out = date.fromisoformat(start), date.fromisoformat(end), []
    while d <= e:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


# ------------------------------------------------------------------ synthetic US company (SEC XBRL shape)

def _fact(val, end, filed, start=None, form="10-K", fp="FY"):
    return {"val": val, "end": end, "start": start, "filed": filed, "form": form, "fy": int(filed[:4]) - (form == "10-K"), "fp": fp}


def us_facts(after: bool, nofiled: bool = False) -> dict:
    """Six fiscal years 2015-2020 filed each February. after=True adds what only became public after ASOF: the FY2021
    10-K, a restated FY2020 (same period, other values), a Q2 2021 10-Q and a new cover-page share count."""
    g: dict = {}

    def add(c, f):
        g.setdefault(c, {"units": {"USD": []}})["units"]["USD"].append(f)

    def year(i, y, filed, k=1.0):
        rev = 1000.0 * 1.06 ** i * k
        end, start = f"{y}-12-31", f"{y}-01-01"
        for c, v in {"Revenues": rev, "OperatingIncomeLoss": 0.2 * rev, "DepreciationDepletionAndAmortization": 0.05 * rev,
                     "PaymentsToAcquirePropertyPlantAndEquipment": 0.07 * rev, "IncomeTaxExpenseBenefit": 0.18 * rev * 0.25,
                     "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest": 0.18 * rev,
                     "NetIncomeLoss": 0.135 * rev, "InterestExpense": 22.0 * k}.items():
            add(c, _fact(v, end, filed, start))
        for c, v in {"AssetsCurrent": 0.4 * rev, "CashAndCashEquivalentsAtCarryingValue": 100.0 * k, "LiabilitiesCurrent": 0.25 * rev,
                     "LongTermDebtNoncurrent": 400.0 * k, "LongTermDebtCurrent": 50.0, "StockholdersEquity": 800.0 * 1.05 ** i,
                     "Assets": 2000.0, "Liabilities": 1000.0}.items():
            add(c, _fact(v, end, filed))

    for i, y in enumerate(range(2015, 2021)):
        year(i, y, f"{y + 1}-02-15")
    dei = [{"val": 100.0, "end": "2021-01-31", "filed": "2021-02-15", "form": "10-K"}]
    if after:
        year(5, 2020, "2022-02-15", k=1.3)   # FY2020 restated in the FY2021 10-K
        year(6, 2021, "2022-02-15", k=2.0)
        for c, v in {"Revenues": 900.0, "OperatingIncomeLoss": 300.0, "NetIncomeLoss": 200.0}.items():
            add(c, _fact(v, "2021-06-30", "2021-08-05", "2021-01-01", form="10-Q", fp="Q2"))
        add("LongTermDebtNoncurrent", _fact(5000.0, "2021-06-30", "2021-08-05", form="10-Q", fp="Q2"))
        dei.append({"val": 55.0, "end": "2021-07-31", "filed": "2021-08-05", "form": "10-Q"})
    if nofiled:  # facts without a filing date (unknown availability): never used as of a date
        for c, v in {"Revenues": 99999.0, "LongTermDebtNoncurrent": 99999.0}.items():
            f = _fact(v, "2020-12-31", "2021-02-15", "2020-01-01" if c == "Revenues" else None)
            f.pop("filed")
            add(c, f)
        dei.append({"val": 1.0, "end": "2021-05-31", "form": "10-Q"})
    return {"facts": {"us-gaap": g, "dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": dei}}}}}


def series(after: bool, scale: float, f1: float, f2: float) -> dict[str, float]:
    days = bdays("2018-06-01", "2022-06-30" if after else ASOF)
    out = {}
    for t, d in enumerate(days):
        x = scale * (1 + 0.03 * math.sin(t / f1) + 0.02 * math.cos(t / f2) + 0.0002 * t)
        out[d] = x * (3.0 if d > ASOF else 1.0)  # after ASOF the price triples: must not move a historical value
    return out


def ust_table(kind: str, y: int, after: bool) -> dict:
    end = f"{y}-12-31" if after else min(f"{y}-12-31", ASOF)
    rows = {}
    for i, d in enumerate(bdays(f"{y}-01-01", end)):
        base = (1.50 if kind == "nominal" else -0.40) + 0.001 * i + 0.1 * (y - 2020)
        rows[d] = [base - 1.0, base + (5.0 if d > ASOF else 0.0)]  # [2y, 10y]; after ASOF the 10y jumps 500 bp
    return {"tenors": [["2 Yr", 2.0], ["10 Yr", 10.0]], "rows": rows}


class UsWorld:
    """Context manager patching every source the US DCF/WACC reads with one synthetic world."""

    def __init__(self, after: bool, beta_from: str | None = None, nofiled: bool = False):
        self.after, self.beta_from, self.nofiled = after, beta_from, nofiled

    def __enter__(self):
        facts = us_facts(self.after, self.nofiled)
        sec, bench = series(self.after, 10.0, 3.0, 7.0), series(self.after, 100.0, 3.0, 11.0)
        if self.beta_from:
            sec = {d: v for d, v in sec.items() if d >= self.beta_from}
        closes = {"TOY.US": sec, "SPY.US": bench}
        # markets.prices per id: the as-of beta reads the bars of the security and of the benchmark (wacc.closes_asof)
        bars = {t: [{"date": d, "close": c, "source": "toy"} for d, c in sorted(x.items())] for t, x in closes.items()}
        self.p = [
            mock.patch.object(edgar, "lookup", return_value={"cik": 1, "name": "Toy Inc", "ticker": "TOY"}),
            mock.patch.object(edgar, "companyfacts", return_value=(facts, {})),
            mock.patch.object(edgar, "profile", return_value={"sic": "3570", "sector": "Computer"}),
            mock.patch.object(markets, "prices", side_effect=lambda r, years=None: {"bars": bars[r.id]}),
            mock.patch.object(stats_api, "closes", side_effect=lambda t: (closes[t.upper()], "toy")),
            mock.patch.object(curves, "_ust", side_effect=lambda kind, y: (ust_table(kind, y, self.after), None, False)),
        ]
        for x in self.p:
            x.start()
        clear_kv()
        return self

    def __exit__(self, *exc):
        for x in self.p:
            x.stop()
        clear_kv()


def run_us(q: dict, after: bool, **kw) -> dict:
    with UsWorld(after, **kw):
        return dcf.calc("TOY.US", {"refresh": "1", **q})


class InvarianceTest(unittest.TestCase):
    """Data after asof (a new 10-K, a restatement, a 10-Q, a new share count, prices x3, rf +500 bp) changes nothing."""

    def test_historical_valuation_ignores_everything_after_asof(self):
        q = {"a": json.dumps({"asof": ASOF})}
        before, later = run_us(q, after=False), run_us(q, after=True)
        self.assertIsNotNone(before["valuation"])
        self.assertEqual(json.dumps(strip(before), sort_keys=True, default=str), json.dumps(strip(later), sort_keys=True, default=str))
        pit = before["pit"]
        self.assertEqual((pit["asof"], pit["mode"], pit["coverage"]), (ASOF, "historical", "complete"))
        self.assertEqual(pit["missing"], [])
        # the same data without asof is a current valuation: it does see the later filings and prices (same typed WACC
        # on both sides; today's WACC defaults are stubbed so no source is called)
        hist = run_us({"a": json.dumps({"asof": ASOF, "wacc": 9})}, after=True)
        with mock.patch.object(wacc, "defaults", return_value={**HIST, "ticker": "TOY.US", "market": "US", "asof": None}):
            now = run_us({"a": json.dumps({"wacc": 9})}, after=True)
        self.assertEqual(now["pit"]["mode"], "current")
        self.assertEqual(now["pit"]["components"]["filings"]["value"], "FY 2021")
        self.assertNotEqual(now["valuation"]["per_share"], hist["valuation"]["per_share"])

    def test_every_component_is_dated_on_or_before_asof(self):
        d = run_us({"a": json.dumps({"asof": ASOF})}, after=True)
        comps = d["pit"]["components"]
        for k in ("filings", "net_debt", "shares", "price", "rf", "beta", "e", "d", "kd"):
            self.assertIn(k, comps)
            self.assertTrue(comps[k]["date"], k)
            self.assertLessEqual(comps[k]["date"][:10], ASOF, k)
            self.assertEqual(comps[k]["basis"], "historical", k)
            self.assertTrue(comps[k]["source"], k)
        for k in ("erp", "crp", "tax"):
            self.assertEqual(comps[k]["basis"], "convention", k)
        self.assertEqual(comps["rf"]["date"], ASOF)                        # last Treasury date on or before asof
        self.assertAlmostEqual(comps["rf"]["value"], ust_table("nominal", 2021, False)["rows"][ASOF][1])
        self.assertEqual(comps["shares"]["value"], 100.0)                  # cover page filed 2021-02-15, not the 10-Q one
        self.assertEqual(comps["filings"]["value"], "FY 2020")
        self.assertLessEqual(comps["filings"]["date"], ASOF)
        self.assertAlmostEqual(comps["e"]["value"], comps["price"]["value"] * 100.0)
        self.assertEqual(comps["tax"]["value"], 21.0)
        self.assertEqual(d["basis"]["valuation_date"], ASOF)
        self.assertTrue(all(f["available_at"] <= ASOF for f in d["basis"]["filings"]))

    def test_us_tax_before_tcja(self):
        d = run_us({"a": json.dumps({"asof": "2017-06-30"})}, after=True)
        self.assertEqual(d["pit"]["components"]["tax"]["value"], 35.0)
        self.assertIn("TCJA", d["pit"]["components"]["tax"]["source"])


class CoverageTest(unittest.TestCase):
    def test_missing_history_is_incomplete_not_today(self):
        # prices only from 2021-06-07: no 2-year beta can be estimated as of ASOF
        d = run_us({"a": json.dumps({"asof": ASOF})}, after=True, beta_from="2021-06-07")
        pit = d["pit"]
        self.assertEqual(pit["coverage"], "incomplete")
        self.assertIn("beta", pit["missing"])
        self.assertEqual(pit["components"]["beta"]["basis"], "missing")
        self.assertIsNone(pit["components"]["beta"]["value"])
        self.assertIsNone(d["valuation"])                                  # no number that looks complete
        self.assertIn("incompleta", d["warnings"][0][0])
        self.assertIsNone(d["wacc"]["wacc"])

    def test_user_assumption_completes_and_is_labelled(self):
        d = run_us({"a": json.dumps({"asof": ASOF, "wacc_inputs": {"beta": 1.1}})}, after=True, beta_from="2021-06-07")
        pit = d["pit"]
        self.assertEqual(pit["coverage"], "complete")
        self.assertEqual(pit["components"]["beta"]["basis"], "user")
        self.assertEqual(pit["components"]["beta"]["source"], "premissa do usuário")
        self.assertIn("beta", pit["user"])
        self.assertIsNotNone(d["valuation"])
        # a typed WACC replaces every component
        d = run_us({"a": json.dumps({"asof": ASOF, "wacc": 9.5})}, after=True, beta_from="2021-06-07")
        self.assertEqual(d["pit"]["coverage"], "complete")
        self.assertEqual(d["pit"]["components"]["wacc"]["basis"], "user")
        self.assertEqual(d["valuation"]["wacc"], 9.5)

    def test_hybrid_only_when_asked_and_marked(self):
        current = {"ticker": "TOY.US", "market": "US", "name": "Toy", "sector": "Computer", "currency": "USD", "financial": False,
                   "inputs": {"beta": {"value": 1.4, "source": "BETA vs SPY.US, semanal, 2 anos (MQO)", "date": "2026-11-09", "note": None}},
                   "errors": {}, "computed_at": "2026-11-09T12:00:00+00:00"}
        with mock.patch.object(wacc, "defaults", return_value=current) as cur:
            d = run_us({"a": json.dumps({"asof": ASOF})}, after=True, beta_from="2021-06-07")
            cur.assert_not_called()                                        # historical: never reads today's data
            self.assertEqual(d["pit"]["mode"], "historical")
            h = run_us({"a": json.dumps({"asof": ASOF, "mode": "hybrid"})}, after=True, beta_from="2021-06-07")
        pit = h["pit"]
        self.assertEqual(pit["mode"], "hybrid")
        self.assertEqual(pit["mode_requested"], "hybrid")
        self.assertEqual(pit["coverage"], "complete")
        self.assertEqual(pit["hybrid"], ["beta"])
        b = pit["components"]["beta"]
        self.assertEqual((b["value"], b["date"], b["basis"], b["hybrid"]), (1.4, "2026-11-09", "current", True))
        self.assertIn("HÍBRIDA", h["warnings"][0][0])
        self.assertIsNotNone(h["valuation"])
        # everything that had history stays historical in hybrid mode
        self.assertEqual(pit["components"]["rf"]["basis"], "historical")

    def test_asof_in_the_future_is_refused(self):
        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        with self.assertRaises(ValueError):
            wacc.check_asof(tomorrow)
        with self.assertRaises(ValueError):
            dcf.parse_assumptions({"mode": "mixed"})
        with self.assertRaises(ValueError):
            wacc.check_mode("today")


# ------------------------------------------------------------------ WACC as of a date (offline defaults)

HIST = {
    "ticker": "TOY3", "market": "BR", "name": "Toy", "sector": "Máquinas", "currency": "BRL", "financial": False, "asof": ASOF,
    "inputs": {
        "rf": {"value": 9.1, "source": "B3 DI1 pré, vértice 10 anos", "date": "2021-06-29", "note": None, "basis": "historical"},
        "beta": {"value": 0.9, "source": "BETA até asof", "date": "2021-06-25", "note": None, "basis": "historical"},
        "e": {"value": 600.0, "source": "fechamento × ações", "date": "2021-06-30", "note": None, "basis": "historical"},
    },
    "balance": {"date": "2021-03-31", "gross_debt": 450.0, "cash": 50.0, "net_debt": 400.0, "source": "CVM", "available_at": "2021-05-10"},
    "kd_calc": {"period": "FY 2020", "date": "2020-12-31", "interest": -40.0, "kd": 10.0, "available_at": "2021-03-20"},
    "errors": {}, "computed_at": "2026-11-10T00:00:00+00:00",
}


class WaccAsofTest(unittest.TestCase):
    def test_historical_inputs_carry_date_source_basis(self):
        d = wacc.wacc("TOY3", {}, copy.deepcopy(HIST), asof=ASOF)
        self.assertEqual((d["asof"], d["mode"], d["as_of"]), (ASOF, "historical", ASOF))
        self.assertEqual(d["coverage"]["status"], "complete")
        i = d["inputs"]
        self.assertEqual({k: i[k]["basis"] for k in wacc.PARAMS},
                         {"rf": "historical", "beta": "historical", "e": "historical", "d": "historical", "kd": "historical",
                          "erp": "convention", "crp": "convention", "tax": "convention", "infl": "missing"})
        self.assertEqual(i["d"]["date"], "2021-03-31")
        self.assertEqual(i["kd"]["date"], "2020-12-31")
        self.assertEqual(d["coverage"]["optional_missing"], ["infl"])
        self.assertAlmostEqual(d["result"]["wacc"], 0.6 * (9.1 + 0.9 * 5) + 0.4 * 10.0 * 0.66)

    def test_future_dated_input_is_refused(self):
        b = copy.deepcopy(HIST)
        b["inputs"]["rf"]["date"] = "2021-07-02"   # a value from after asof sneaked in
        b["balance"]["available_at"] = "2021-08-01"
        d = wacc.wacc("TOY3", {}, b, asof=ASOF)
        self.assertIn("rf", d["coverage"]["future_refused"])
        self.assertIn("balance", d["coverage"]["future_refused"])
        self.assertEqual(d["coverage"]["status"], "incomplete")
        self.assertEqual(set(d["coverage"]["missing"]), {"rf", "d"})
        self.assertIsNone(d["inputs"]["rf"]["value"])
        self.assertIsNone(d["result"]["wacc"])
        self.assertEqual(HIST["inputs"]["rf"]["date"], "2021-06-29")  # the cached defaults are never mutated

    def test_hybrid_fills_from_current_and_marks(self):
        b = copy.deepcopy(HIST)
        b["inputs"].pop("rf")
        b["kd_calc"] = {}
        cur = {"inputs": {"rf": {"value": 14.8, "source": "B3 DI1 pré, 10.0 anos", "date": "2026-11-09", "note": None}},
               "balance": {"date": "2026-09-30", "gross_debt": 1.0, "net_debt": 0.5},
               "kd_calc": {"kd": 12.0, "period": "FY 2025", "date": "2025-12-31"}, "errors": {}}
        with mock.patch.object(wacc, "_cached_defaults", return_value=cur) as m:
            d = wacc.wacc("TOY3", {}, copy.deepcopy(b), asof=ASOF)
            m.assert_not_called()
            self.assertEqual(d["coverage"]["missing"], ["rf", "kd"])  # kd falls back to rf + spread: no rf, no kd
            self.assertEqual(d["mode"], "historical")
            h = wacc.wacc("TOY3", {"mode": "hybrid"}, copy.deepcopy(b), asof=ASOF)
        self.assertEqual(h["mode"], "hybrid")
        self.assertEqual(sorted(h["coverage"]["hybrid"]), ["kd", "rf"])
        self.assertEqual((h["inputs"]["rf"]["basis"], h["inputs"]["rf"]["date"]), ("current", "2026-11-09"))
        self.assertTrue(h["inputs"]["kd"]["hybrid"])
        self.assertEqual(h["inputs"]["d"]["basis"], "historical")        # had history: not replaced
        self.assertEqual(h["coverage"]["status"], "complete")
        self.assertTrue(any("HÍBRIDO" in n for n in h["notes"]))

    def test_user_override_is_user_basis(self):
        b = copy.deepcopy(HIST)
        b["inputs"].pop("beta")
        d = wacc.wacc("TOY3", {"beta": "1.2"}, b, asof=ASOF)
        self.assertEqual(d["inputs"]["beta"]["basis"], "user")
        self.assertEqual(d["inputs"]["beta"]["default_basis"], "missing")
        self.assertEqual(d["coverage"]["user"], ["beta"])
        self.assertEqual(d["coverage"]["status"], "complete")

    def test_current_mode_reports_basis_too(self):
        from test_wacc import BASE
        d = wacc.wacc("PETR4", {}, copy.deepcopy(BASE))
        self.assertEqual((d["mode"], d["asof"]), ("current", None))
        self.assertEqual(d["inputs"]["rf"]["basis"], "current")
        self.assertEqual(d["inputs"]["erp"]["basis"], "convention")
        self.assertEqual(d["inputs"]["d"]["date"], "2026-06-30")
        self.assertEqual(d["coverage"]["status"], "complete")

    def test_stale_market_input_is_flagged(self):
        b = copy.deepcopy(HIST)
        b["inputs"]["rf"]["date"] = "2021-06-10"   # 20 days before asof: still historical, flagged
        d = wacc.wacc("TOY3", {}, b, asof=ASOF)
        self.assertEqual(d["coverage"]["stale"], ["rf"])
        self.assertEqual(d["coverage"]["status"], "complete")

    def test_input_older_than_31_days_is_missing(self):
        b = copy.deepcopy(HIST)
        b["inputs"]["rf"]["date"] = "2021-05-29"   # 32 days before asof: no rf on the date
        b["inputs"]["e"]["date"] = "2021-05-30"    # 31 days: still allowed (stale)
        d = wacc.wacc("TOY3", {}, copy.deepcopy(b), asof=ASOF)
        self.assertEqual(d["coverage"]["too_old"], ["rf"])
        self.assertIn("rf", d["coverage"]["missing"])
        self.assertEqual(d["coverage"]["stale"], ["e"])
        self.assertEqual(d["coverage"]["status"], "incomplete")
        self.assertIsNone(d["result"]["wacc"])
        d = wacc.wacc("TOY3", {"rf": "9.0"}, copy.deepcopy(b), asof=ASOF)      # typed by the user
        self.assertEqual((d["inputs"]["rf"]["basis"], d["coverage"]["status"]), ("user", "complete"))
        cur = {"inputs": {"rf": {"value": 14.8, "source": "B3 DI1", "date": "2026-11-09"}}, "errors": {}}
        with mock.patch.object(wacc, "_cached_defaults", return_value=cur):   # or filled in hybrid mode, marked
            h = wacc.wacc("TOY3", {"mode": "hybrid"}, copy.deepcopy(b), asof=ASOF)
        self.assertEqual((h["inputs"]["rf"]["basis"], h["mode"], h["coverage"]["status"]), ("current", "hybrid", "complete"))

    def test_beta_needs_52_weeks(self):
        s, m = series(False, 10.0, 3.0, 7.0), series(False, 100.0, 3.0, 11.0)
        with self.assertRaises(ValueError):          # 40 weeks of history before asof
            wacc.beta_asof({d: v for d, v in s.items() if d >= "2020-09-20"}, m, ASOF)
        self.assertGreaterEqual(wacc.beta_asof(s, m, ASOF)["n"], wacc.BETA_MIN_WEEKS)

    def test_statutory_tax_follows_tcja_enactment(self):
        self.assertEqual(wacc.statutory_tax("US", "2017-12-21")[0], 35.0)
        self.assertEqual(wacc.statutory_tax("US", "2017-12-22")[0], 21.0)
        self.assertEqual(wacc.statutory_tax("US", "2017-12-22")[2], "2017-12-22")
        self.assertEqual(wacc.statutory_tax("US")[0], 21.0)
        self.assertEqual(wacc.statutory_tax("BR", "2010-01-01")[0], 34.0)

    def test_cache_key_includes_asof(self):
        calls = []
        with mock.patch.object(wacc, "defaults", side_effect=lambda t: (calls.append(("now", t)), {**HIST, "asof": None})[1]), \
                mock.patch.object(wacc, "defaults_asof", side_effect=lambda t, a, f=False, c=None: (calls.append((a, t)), {**HIST, "asof": a})[1]):
            clear_kv()
            wacc._cached_defaults("TOY3", False)
            wacc._cached_defaults("TOY3", False, "2020-12-31")
            wacc._cached_defaults("TOY3", False, ASOF)
            wacc._cached_defaults("TOY3", False, ASOF)   # cache hit
        self.assertEqual(calls, [("now", "TOY3"), ("2020-12-31", "TOY3"), (ASOF, "TOY3")])
        keys = {r["k"] for r in store.rows("SELECT k FROM kv WHERE k LIKE 'wacc:defaults:%'")}
        self.assertEqual(keys, {"wacc:defaults:TOY3", "wacc:defaults:TOY3:asof:2020-12-31", f"wacc:defaults:TOY3:asof:{ASOF}"})
        clear_kv()

    def test_ust_on_and_beta_ignore_later_points(self):
        a = ust_table("nominal", 2021, False)
        b = ust_table("nominal", 2021, True)
        self.assertEqual(wacc.ust_on([a], 10, ASOF), wacc.ust_on([b], 10, ASOF))
        self.assertEqual(wacc.ust_on([b], 10, ASOF)[1], ASOF)
        self.assertEqual(wacc.ust_on([b], 30, ASOF), (None, None))
        s0, s1 = series(False, 10.0, 3.0, 7.0), series(True, 10.0, 3.0, 7.0)
        m0, m1 = series(False, 100.0, 3.0, 11.0), series(True, 100.0, 3.0, 11.0)
        self.assertEqual(wacc.beta_asof(s0, m0, ASOF), wacc.beta_asof(s1, m1, ASOF))
        self.assertLessEqual(wacc.beta_asof(s1, m1, ASOF)["end"], ASOF)

    def test_br_rf_from_stored_di_history(self):
        i10 = [du for du, _ in curveanalytics.VERTICES].index(2520)
        row = lambda d, r: {"date": d, "rates": [None] * i10 + [r] + [None] * (len(curveanalytics.VERTICES) - i10 - 1)}
        hist = [row("2021-06-28", 8.9), row("2021-06-29", 9.0), row("2021-07-01", 19.0)]
        with mock.patch.object(curveanalytics, "_stored_di_bars", return_value=[]), \
                mock.patch.object(curveanalytics, "history", return_value=hist), \
                mock.patch("personalbb_worker.sources.tesouro_transparente.titles",
                           return_value={"titles": {}, "meta": {"source": "test"}}):
            out, errors = {}, {}
            wacc._rates_br_asof(ASOF, out, errors)
            self.assertEqual((out["rf"]["value"], out["rf"]["date"], out["rf"]["basis"]), (9.0, "2021-06-29", "historical"))
            out, errors = {}, {}
            wacc._rates_br_asof("2021-01-01", out, errors)
            self.assertNotIn("rf", out)
            self.assertIn("2021-01-01", errors["rf"])

    def test_br_capital_structure_from_point_in_time_base(self):
        base = {"balance": {"date": "2021-03-31", "label": "LTM 1T21", "loans": 300.0, "cash": 120.0, "available_at": "2021-05-12"},
                "annual": [{"label": "FY 2019", "end": "2019-12-31", "loans": 260.0, "fin_exp": 30.0},
                           {"label": "FY 2020", "end": "2020-12-31", "loans": 340.0, "fin_exp": 33.0, "available_at": "2021-03-25",
                            "fin_exp_account": "3.06.02.01 Despesas financeiras"}]}
        errors, extra = {}, {}
        wacc._fin_br_asof(base, ASOF, errors, extra)
        self.assertEqual(errors, {})
        self.assertEqual(extra["balance"]["net_debt"], 180.0)
        self.assertAlmostEqual(extra["kd_calc"]["kd"], 33.0 / 300.0 * 100)
        self.assertEqual((extra["kd_calc"]["date"], extra["kd_calc"]["available_at"]), ("2020-12-31", "2021-03-25"))
        errors, extra = {}, {}
        wacc._fin_br_asof({"balance": {}, "annual": []}, ASOF, errors, extra)
        self.assertEqual(set(errors), {"d", "kd"})


# ------------------------------------------------------------------ Brazil: CVM facts and share count as of a date

class BrPointInTimeTest(unittest.TestCase):
    CD = "099999"

    def _facts(self, doc, dt_refer, versao, available_at, k=1.0):
        rows = [("DRE", "3.01", "Receita de Venda de Bens e/ou Serviços", 1000.0), ("DRE", "3.05", "Resultado Antes do Resultado Financeiro e dos Tributos", 200.0),
                ("DRE", "3.06.02", "Despesas Financeiras", -50.0), ("DRE", "3.06.02.01", "Despesas financeiras", -45.0),
                ("DRE", "3.11", "Lucro/Prejuízo Consolidado do Período", 100.0),
                ("BPP", "2.01.04", "Empréstimos e Financiamentos", 80.0), ("BPP", "2.02.01", "Empréstimos e Financiamentos", 220.0),
                ("BPA", "1.01.01", "Caixa e Equivalentes de Caixa", 60.0)]
        conn = store.db()
        conn.executemany("INSERT INTO fundamental_fact (cd_cvm, doc, statement, dt_refer, versao, ordem, dt_ini, dt_fim, cd_conta, "
                         "ds_conta, value, escala, moeda, available_at, source, ingested_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         [(self.CD, doc, st, dt_refer, versao, "ÚLTIMO", dt_refer[:4] + "-01-01" if st == "DRE" else None, dt_refer,
                           c, lab, v * k, "UNIDADE", "REAL", available_at, "toy", "2026-01-01") for st, c, lab, v in rows])
        conn.commit()

    def setUp(self):
        store.db().execute("DELETE FROM fundamental_fact WHERE cd_cvm=?", (self.CD,))
        store.db().commit()

    def tearDown(self):
        self.setUp()

    def test_br_periods_ignore_later_filings_and_restatements(self):
        self._facts("DFP", "2019-12-31", 1, "2020-03-20")
        self._facts("DFP", "2020-12-31", 1, "2021-03-20")
        before = dcf.br_periods(self.CD, ASOF)
        self._facts("DFP", "2020-12-31", 2, "2021-09-01", k=1.5)   # restated after asof
        self._facts("DFP", "2021-12-31", 1, "2022-03-20", k=2.0)
        self._facts("ITR", "2021-09-30", 1, "2021-11-10", k=0.7)
        self.assertEqual(dcf.br_periods(self.CD, ASOF), before)
        annual = before[0]
        self.assertEqual([p["label"] for p in annual], ["FY 2019", "FY 2020"])
        self.assertEqual(annual[-1]["fin_exp"], 45.0)                  # the split 'despesas financeiras' sub-account
        self.assertEqual(annual[-1]["loans"], 300.0)
        self.assertEqual(dcf.br_periods(self.CD)[0][-1]["label"], "FY 2021")  # without asof the later filings count

    def test_shares_from_filings_received_by_asof(self):
        self._facts("ITR", "2021-03-31", 1, "2021-05-10")
        self._facts("ITR", "2021-06-30", 1, "2021-08-10")  # received after asof
        tmp = Path(_TMP) / "cvm_zips"
        tmp.mkdir(parents=True, exist_ok=True)

        def zip_for(doc, yr):
            path = tmp / f"{doc}_{yr}.zip"
            rows = [("2021-03-31", 1, 1000, 10), ("2021-06-30", 1, 2000, 0)] if doc == "ITR" else []
            body = "CNPJ_CIA;DT_REFER;VERSAO;QT_ACAO_TOTAL_CAP_INTEGR;QT_ACAO_TOTAL_TESOURO\n" + \
                   "".join(f"11.111.111/0001-11;{d};{v};{t};{s}\n" for d, v, t, s in rows)
            with zipfile.ZipFile(path, "w") as z:
                z.writestr(f"{doc.lower()}_cia_aberta_composicao_capital_{yr}.csv", body.encode("latin-1"))
            return path, {}

        with mock.patch.object(cvm, "_doc_zip", side_effect=zip_for):
            pit = dcf._br_shares("11.111.111/0001-11", ASOF, self.CD)
            now = dcf._br_shares("11.111.111/0001-11")
        self.assertEqual((pit["shares"], pit["dt_refer"]), (990.0, "2021-03-31"))
        self.assertEqual((now["shares"], now["dt_refer"]), (2000.0, "2021-06-30"))


# ------------------------------------------------------------------ Brazil end to end (CVM facts in the test store)

BR_ASOF = ASOF
CD, CNPJ = "88888", "22.222.222/0001-22"


def br_rows(y: int, k: float = 1.0) -> list[tuple]:
    i = y - 2015
    rev = 1e9 * 1.06 ** i * k
    return [("DRE", "3.01", "Receita de Venda de Bens e/ou Serviços", rev),
            ("DRE", "3.05", "Resultado Antes do Resultado Financeiro e dos Tributos", 0.2 * rev),
            ("DRE", "3.06.02", "Despesas Financeiras", -0.03 * rev),
            ("DRE", "3.07", "Resultado Antes dos Tributos sobre o Lucro", 0.17 * rev),
            ("DRE", "3.08", "Imposto de Renda e Contribuição Social sobre o Lucro", -0.17 * rev * 0.3),
            ("DRE", "3.11", "Lucro/Prejuízo Consolidado do Período", 0.12 * rev),
            ("DFC_MI", "6.01.01.02", "Depreciação e amortização", 0.05 * rev),
            ("DFC_MI", "6.02.01", "Aquisição de ativo imobilizado", -0.07 * rev),
            ("BPA", "1.01", "Ativo Circulante", 0.4 * rev), ("BPA", "1.01.01", "Caixa e Equivalentes de Caixa", 1e8 * k),
            ("BPA", "1.01.02", "Aplicações Financeiras", 5e7),
            ("BPP", "2.01", "Passivo Circulante", 0.25 * rev), ("BPP", "2.01.04", "Empréstimos e Financiamentos", 1e8 * k),
            ("BPP", "2.02.01", "Empréstimos e Financiamentos", 4e8 * k),
            ("BPP", "2.03", "Patrimônio Líquido Consolidado", 8e8 * 1.05 ** i * k)]


def put_br(doc, dt_refer, versao, available_at, rows):
    conn = store.db()
    conn.executemany("INSERT INTO fundamental_fact (cd_cvm, doc, statement, dt_refer, versao, ordem, dt_ini, dt_fim, cd_conta, "
                     "ds_conta, value, escala, moeda, available_at, source, ingested_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     [(CD, doc, st, dt_refer, versao, "ÚLTIMO", dt_refer[:4] + "-01-01" if st in ("DRE", "DFC_MI") else None, dt_refer,
                       c, lab, v, "UNIDADE", "REAL", available_at, "toy", "2026-01-01") for st, c, lab, v in rows])
    conn.commit()


class BrWorld:
    """A Brazilian company whose filings live in fundamental_fact; every network source patched.
    extra(): filings added on top; split: a 2:1 DESDOBRAMENTO with last cum date 2024-05-10 (brapi restates every
    close before it ÷ 2); shares_k: composição do capital reported in units (1) or thousands (0.001)."""

    def __init__(self, extra=(), split: bool = False, shares_k: float = 1.0, equity_k: float = 1.0, cotahist: str | None = None):
        """cotahist: bars from B3 COTAHIST as app.h_prices serves them — "current" (restated to today's shares, the
        as-traded close in close_raw, cotahist_units "current") or "raw" (older payloads: close as traded)."""
        self.extra, self.split, self.shares_k, self.equity_k, self.cotahist = extra, split, shares_k, equity_k, cotahist

    def __enter__(self):
        store.db().execute("DELETE FROM fundamental_fact WHERE cd_cvm=?", (CD,))
        for y in range(2015, 2021):
            rows = br_rows(y)
            if self.equity_k != 1.0:
                rows = [(st, c, lab, v * self.equity_k if c == "2.03" else v) for st, c, lab, v in rows]
            put_br("DFP", f"{y}-12-31", 1, f"{y + 1}-03-20", rows)
        for doc, dt, v, av, rows in self.extra:
            put_br(doc, dt, v, av, rows)
        end = "2024-12-30" if self.split else BR_ASOF
        raw = {d: 10.0 * (1 + 0.03 * math.sin(t / 3.0) + 0.0002 * t) for t, d in enumerate(bdays("2018-06-01", end))}
        ev = "2024-05-10"
        f = (lambda d: 2.0 if self.split and d <= ev else 1.0)
        restated = {d: c / f(d) for d, c in raw.items()}                    # brapi: current-share units
        ibov = {d: 1e5 * (1 + 0.02 * math.sin(t / 3.0) + 0.01 * math.cos(t / 11.0)) for t, d in enumerate(bdays("2018-06-01", end))}
        bars = [{"date": d, "close": c, "source": "brapi"} for d, c in sorted(restated.items())]
        if self.cotahist == "current":
            bars = [{"date": d, "close": c / f(d), "close_raw": c, "split_adj": f(d), "source": "B3 COTAHIST (manual)"}
                    for d, c in sorted(raw.items())]
        elif self.cotahist == "raw":
            bars = [{"date": d, "close": c, "source": "B3 COTAHIST (manual)"} for d, c in sorted(raw.items())]
        events = [{"date": ev, "label": "DESDOBRAMENTO", "factor": 2.0}] if self.split else []
        tmp = Path(_TMP) / "br_world"
        tmp.mkdir(parents=True, exist_ok=True)
        shares = 1e8 * self.shares_k

        def zip_for(doc, yr):
            path = tmp / f"{doc}_{yr}_{self.shares_k}.zip"
            rows = [(f"{yr}-12-31", 1, shares, 0)] if doc == "DFP" else []
            body = "CNPJ_CIA;DT_REFER;VERSAO;QT_ACAO_TOTAL_CAP_INTEGR;QT_ACAO_TOTAL_TESOURO\n" + \
                   "".join(f"{CNPJ};{d};{v};{t:.0f};{s}\n" for d, v, t, s in rows)
            with zipfile.ZipFile(path, "w") as z:
                z.writestr(f"{doc.lower()}_cia_aberta_composicao_capital_{yr}.csv", body.encode("latin-1"))
            return path, {}

        i10 = [du for du, _ in curveanalytics.VERTICES].index(2520)
        di = [{"date": d, "rates": [None] * i10 + [9.0 + 0.001 * t] + [None] * (len(curveanalytics.VERTICES) - i10 - 1)}
              for t, d in enumerate(bdays("2021-01-04", end))]
        ntnb = {d: [4.0 + 0.001 * t, 4.1 + 0.001 * t, 3900.0, 3890.0, 3890.0] for t, d in enumerate(bdays("2021-01-04", end))}
        td = {"titles": {"ntn-b-20300815": {"name": "Tesouro IPCA+ com Juros Semestrais", "kind": "NTN-B",
                                            "maturity": "2030-08-15", "rows": ntnb}},
              "fixture": False, "meta": {"source": "Tesouro Transparente (toy)", "url": None, "fetched_at": None,
                                         "stale": False}}
        from personalbb_worker import app
        closes = {"TOYB3": restated, "^BVSP": ibov}
        self.p = [
            mock.patch.object(app, "resolve", return_value={"ticker": "TOYB3", "cd_cvm": CD, "cnpj": CNPJ, "name": "Toy SA", "source": "CVM"}),
            mock.patch.object(app, "_need_cvm", return_value=None),
            mock.patch.object(app, "h_prices", return_value={"bars": bars, "sources": ["brapi"]}),
            mock.patch.object(cvm, "load_facts", return_value={}),
            mock.patch.object(cvm, "company", return_value={"sector": "Máquinas", "cnpj": CNPJ}),
            mock.patch.object(cvm, "_doc_zip", side_effect=zip_for),
            mock.patch.object(stats_api, "closes", side_effect=lambda t: (closes[t.upper()], "toy")),
            mock.patch.object(stats_api, "h_events", return_value={"items": events, "source": "brapi"}),
            mock.patch.object(curveanalytics, "_stored_di_bars", return_value=[]),
            mock.patch.object(curveanalytics, "history", return_value=di),
            # wacc's real rate / breakeven: Tesouro Direto quotes (the real call downloads and parses a ~15 MB CSV)
            mock.patch.object(tesouro_transparente, "titles", return_value=td),
        ]
        for x in self.p:
            x.start()
        clear_kv()
        return self

    def __exit__(self, *exc):
        for x in self.p:
            x.stop()
        store.db().execute("DELETE FROM fundamental_fact WHERE cd_cvm=?", (CD,))
        store.db().commit()
        clear_kv()


def run_br(a: dict, **kw) -> dict:
    with BrWorld(**kw):
        return dcf.calc("TOYB3", {"refresh": "1", "a": json.dumps({"asof": BR_ASOF, **a})})


def dump(d) -> str:
    return json.dumps(strip(d), sort_keys=True, default=str)


class BrAsOfTest(unittest.TestCase):
    def test_baseline_is_complete_and_historical(self):
        d = run_br({})
        p = d["pit"]
        self.assertEqual((p["mode"], p["coverage"], p["share_scale"]), ("historical", "complete", "ok"))
        self.assertIsNotNone(d["valuation"]["per_share"])
        self.assertEqual(p["components"]["filings"]["value"], "FY 2020")
        self.assertEqual(p["components"]["rf"]["date"], "2021-06-30")

    def test_undated_restatement_does_not_move_the_value(self):  # reviewer case B
        base = run_br({})
        later = run_br({}, extra=[("DFP", "2020-12-31", 2, None, br_rows(2020, k=1.5))])
        self.assertEqual(later["pit"]["undated_excluded"], ["DFP 2020-12-31 v2"])
        later["pit"]["undated_excluded"] = []
        later["warnings"] = [w for w in later["warnings"] if "DT_RECEB" not in w[0]]
        self.assertEqual(dump(base), dump(later))

    def test_undated_future_filing_is_excluded_with_typed_wacc(self):  # reviewer case C
        base = run_br({"wacc": 11})
        later = run_br({"wacc": 11}, extra=[("DFP", "2022-12-31", 1, None, br_rows(2022, k=3.0)),
                                            ("DFP", "2021-12-31", 1, "2022-03-20", br_rows(2021, k=2.0)),
                                            ("ITR", "2021-09-30", 1, None, br_rows(2021, k=2.5))])
        self.assertEqual(later["pit"]["components"]["net_debt"]["date"], "2020-12-31")
        self.assertLessEqual(later["basis"]["balance"]["date"], BR_ASOF)
        self.assertEqual(later["pit"]["undated_excluded"], [])  # periods after asof are not even candidates
        self.assertEqual(dump(base), dump(later))
        self.assertEqual(later["pit"]["coverage"], "complete")

    def test_no_dated_filing_left_is_refused(self):
        with BrWorld():
            store.db().execute("UPDATE fundamental_fact SET available_at=NULL WHERE cd_cvm=?", (CD,))
            store.db().commit()
            with self.assertRaises(LookupError) as e:
                dcf.calc("TOYB3", {"refresh": "1", "a": json.dumps({"asof": BR_ASOF})})
        self.assertIn("cobertura incompleta", str(e.exception))
        self.assertIn("sem data de recebimento", str(e.exception))

    def test_split_after_asof_changes_nothing(self):  # B2: brapi restates closes for a 2024 split
        base, later = run_br({}), run_br({}, split=True)
        # the event the close was multiplied by is shown with the price (date, type, factor) …
        self.assertEqual(later["pit"]["components"]["price"]["events"],
                         [{"date": "2024-05-10", "type": "DESDOBRAMENTO", "factor": 2.0}])
        self.assertEqual(base["pit"]["components"]["price"]["events"], [])
        self.assertEqual(later["pit"]["components"]["shares"]["events"], [])  # none between 2020-12-31 and asof
        # … and apart from that display, nothing changes
        later["pit"]["components"]["price"]["events"] = []
        later["basis"]["price"]["events_used"] = []
        self.assertEqual(dump(base), dump(later))
        self.assertAlmostEqual(later["pit"]["components"]["price"]["value"], base["pit"]["components"]["price"]["value"])

    def test_cotahist_bars_restated_or_raw(self):  # C08: COTAHIST restated to current shares keeps close_raw
        base = run_br({})
        for kind in ("current", "raw"):
            d = run_br({}, split=True, cotahist=kind)
            self.assertEqual(d["pit"]["components"]["price"]["events"], [], kind)   # as traded already: no factor
            self.assertEqual(d["pit"]["components"]["price"]["value"], base["pit"]["components"]["price"]["value"], kind)
            self.assertEqual(d["valuation"]["per_share"], base["valuation"]["per_share"], kind)

    def test_low_true_pb_is_not_scaled(self):  # round-3 repro: real P/B ~0.03 with the count in units
        d = run_br({}, equity_k=33)
        p = d["pit"]
        self.assertEqual((p["share_scale"], p["unverified_reason"], p["coverage"]), ("unverified", "unit", "incomplete"))
        self.assertIn("shares", p["missing"])
        self.assertIsNone(d["valuation"])
        self.assertEqual(dcf.verify_share_scale(1e8, 10.0, 3e10)[:2], (1.0, "unverified"))   # ×1000 would be P/B 33
        self.assertEqual(dcf.verify_share_scale(1e5, 10.0, 1e9)[:2], (1000.0, "scaled"))      # ×1000 gives P/B 1

    def test_as_traded_rules(self):
        evs = [("2024-05-10", 2.0), ("2019-03-01", 0.1)]
        self.assertEqual(dcf.as_traded(5.0, "2021-06-30", "brapi", evs)[:2], (10.0, 2.0))
        self.assertEqual(dcf.as_traded(5.0, "2024-05-10", "brapi", evs)[:2], (10.0, 2.0))   # last cum day: pre-split
        self.assertEqual(dcf.as_traded(5.0, "2024-05-13", "brapi", evs)[:2], (5.0, 1.0))
        self.assertEqual(dcf.as_traded(5.0, "2018-01-02", "B3 COTAHIST (manual)", evs)[:2], (5.0, 1.0))  # raw stays
        self.assertIsNone(dcf.as_traded(300.0, "2021-06-30", "brapi", evs)[0])     # 600 > RAW_PRICE_MAX: unlisted event
        self.assertIsNone(dcf.as_traded(5.0, "2021-06-30", "brapi", None)[0])      # events unknown: units unverifiable
        self.assertEqual(dcf.event_factor(evs, "2018-12-31", "2021-06-30"), 0.1)   # between a count and a price

    def test_shares_in_thousands_are_scaled(self):  # B3
        units, thousands = run_br({}), run_br({}, shares_k=0.001)
        self.assertEqual(thousands["pit"]["share_scale"], "scaled")
        self.assertEqual(thousands["pit"]["coverage"], "complete")
        self.assertAlmostEqual(thousands["valuation"]["per_share"], units["valuation"]["per_share"])
        self.assertAlmostEqual(thousands["pit"]["components"]["e"]["value"], units["pit"]["components"]["e"]["value"])
        self.assertTrue(any("milhares" in w[0] for w in thousands["warnings"]))

    def test_unverifiable_share_unit_is_incomplete(self):
        d = run_br({}, equity_k=-1.0)   # negative book equity: P/B cannot check the unit
        p = d["pit"]
        self.assertEqual(p["share_scale"], "unverified")
        self.assertIn("shares", p["missing"])
        self.assertEqual(p["coverage"], "incomplete")
        self.assertIsNone(d["valuation"])                 # E (hence the WACC) is missing too
        self.assertEqual(dcf.verify_share_scale(1e8, 10.0, 8e8)[:2], (1.0, "ok"))
        self.assertEqual(dcf.verify_share_scale(1e5, 10.0, 8e8)[:2], (1000.0, "scaled"))
        self.assertEqual(dcf.verify_share_scale(1e11, 10.0, 8e8)[:2], (1.0, "unverified"))
        self.assertEqual(dcf.verify_share_scale(1e8, 10.0, None)[:2], (1.0, "unverified"))

    def test_price_older_than_31_days_is_missing(self):
        with BrWorld():
            from personalbb_worker import app
            bars = [b for b in app.h_prices({}, "TOYB3")["bars"] if b["date"] <= "2021-05-20"]
            with mock.patch.object(app, "h_prices", return_value={"bars": bars}):
                d = dcf.calc("TOYB3", {"refresh": "1", "a": json.dumps({"asof": BR_ASOF})})
        self.assertIn("price", d["pit"]["too_old"])
        self.assertIn("price", d["pit"]["missing"])
        self.assertEqual(d["pit"]["unverified_reason"], "price_missing")   # the share count's reason says why
        self.assertTrue(any("sem preço em" in w[0] for w in d["warnings"]))
        self.assertEqual(d["pit"]["coverage"], "incomplete")
        self.assertIsNone(d["valuation"])


class TerminalAndTaxTest(unittest.TestCase):
    def test_g_and_exit_are_components(self):
        d = run_us({"a": json.dumps({"asof": ASOF})}, after=True)
        c = d["pit"]["components"]
        self.assertEqual((c["g"]["basis"], c["g"]["date"]), ("historical", ASOF))   # implied inflation of the date
        self.assertIn(c["exit"]["basis"], ("historical", "convention"))
        if c["exit"]["basis"] == "historical":
            self.assertEqual(c["exit"]["date"], c["price"]["date"])
        d = run_us({"a": json.dumps({"asof": ASOF, "g": 3, "exit": 9})}, after=True)
        c = d["pit"]["components"]
        self.assertEqual((c["g"]["basis"], c["exit"]["basis"]), ("user", "user"))

    def test_nopat_tax_fallback_before_tcja(self):  # B4
        from test_dcf import toy_base
        b = toy_base()
        b["market"] = "US"
        for p in b["annual"]:
            p["tax_exp"] = None
        dcf.derive(b["annual"], None)
        A = dcf.parse_assumptions({"a": json.dumps({"wacc": 12, "g": 4})})
        before = dcf.evaluate(b, A, None, {"price": 10.0}, today=date(2017, 6, 30))
        after = dcf.evaluate(b, A, None, {"price": 10.0}, today=date(2018, 6, 30))
        self.assertEqual(set(before["drivers"]["tax"]["values"]), {35.0})
        self.assertIn("TCJA", before["drivers"]["tax"]["source"])
        self.assertEqual(set(after["drivers"]["tax"]["values"]), {21.0})

    def test_us_facts_without_filing_date_are_ignored(self):
        q = {"a": json.dumps({"asof": ASOF})}
        self.assertEqual(dump(run_us(q, after=False)), dump(run_us(q, after=False, nofiled=True)))


class CaseRecordTest(unittest.TestCase):
    def test_saved_case_keeps_asof_mode_inputs_and_coverage(self):
        from test_dcf import AT_BASE, toy_base
        base = toy_base()
        A = dcf.parse_assumptions({"a": json.dumps({"wacc": 12, "g": 4})})
        d = dcf.evaluate(base, A, None, {"price": 10.0, "source": "toy", "date": "2025-12-30"}, today=AT_BASE)
        d["pit"] = dcf.point_in_time(d, base, A, None, None, "historical")
        rec = dcf.case_record(d)
        self.assertEqual((rec["asof"], rec["mode"], rec["coverage"]), (None, "current", "complete"))
        self.assertEqual(rec["restore"], {"asof": AT_BASE.isoformat(), "mode": "historical"})  # reopen as of the save date
        self.assertEqual(rec["inputs"]["wacc"]["basis"], "user")
        self.assertEqual(rec["inputs"]["price"]["date"], "2025-12-30")
        self.assertEqual(rec["price_date"], "2025-12-30")

    def test_save_case_end_to_end_as_of(self):
        a = {"asof": ASOF, "scenario": "base"}
        with UsWorld(after=True):
            r = dcf.h_save_case({"name": "Hist", "assumptions": a}, "TOY.US")
        s = r["summary"]
        self.assertEqual((s["asof"], s["mode"], s["coverage"], s["valuation_date"]), (ASOF, "historical", "complete", ASOF))
        self.assertLessEqual(s["price_date"], ASOF)
        self.assertEqual(s["inputs"]["rf"]["date"], ASOF)
        self.assertTrue(all(f["available_at"] <= ASOF for f in s["filings"]))
        one = dcf.list_cases("TOY.US", {"id": str(r["id"])})["case"]
        self.assertEqual(one["assumptions"]["asof"], ASOF)               # reopening recomputes as of the same date
        self.assertEqual(one["summary"]["inputs"]["beta"]["basis"], "historical")
        with UsWorld(after=True):
            again = dcf.calc("TOY.US", {"a": json.dumps(one["assumptions"])})
        self.assertAlmostEqual(again["valuation"]["per_share"], s["per_share"])


if __name__ == "__main__":
    unittest.main()
