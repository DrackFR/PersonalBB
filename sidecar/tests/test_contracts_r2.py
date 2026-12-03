"""C08 round 2: contracts of flow 2 (FIN statements, DCF / WACC with C07's point-in-time block, saved DCF cases),
flow 3 (LEDGER, PERF, RISK — personal data) and flow 5 (ASK tools carry contract, source and date), plus the round-1
leftovers (every JSON answer nulls NaN/Inf; structured stale flags in macroseries / Yahoo prices).

Each flow: a valid payload, missing vs zero, NaN rejected, stale / partial with their reason."""

import _isolation  # noqa: F401  (must precede package import)

import copy  # noqa: E402
import http.client  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import threading  # noqa: E402
import unittest  # noqa: E402
from datetime import date, timedelta  # noqa: E402
from unittest import mock  # noqa: E402

import test_dcf_asof as W  # noqa: E402  (synthetic US / BR worlds of C07; it imports _isolation itself)
from personalbb_worker import ai, ai_exposure, app, config, contracts, dcf, fx, ledger, macroseries, markets, mcp, performance, ql, store, wacc  # noqa: E402
from personalbb_worker.contracts import meta, meta_fin, meta_port, schemas  # noqa: E402

TODAY = date.today()
FIN_P = r"^/api/fin/([A-Za-z0-9._^=\-]+)$"


def ago(n: int) -> str:
    return (TODAY - timedelta(days=n)).isoformat()


def strict(path: str, payload: dict) -> dict:
    with mock.patch.dict(os.environ, {"PERSONALBB_CONTRACTS": "strict"}):
        return contracts.respond(path, payload)


def lenient(path: str, payload: dict) -> dict:
    with mock.patch.dict(os.environ, {"PERSONALBB_CONTRACTS": "lenient"}):
        return contracts.respond(path, payload)


class RegistryTest(unittest.TestCase):
    PERSONAL = {"ledger.v1": "/api/ledger", "perf.v1": "/api/perf", "perf_stats.v1": "/api/perf/stats",
                "risk.v1": "/api/risk", "dcf_cases.v1": "/api/dcf/TOY3/cases"}
    PUBLIC = {"fin.v1": "/api/fin/PETR4", "dcf.v1": "/api/dcf/PETR4/calc", "wacc.v1": "/api/wacc/PETR4"}

    def test_paths_and_classes(self):
        for tag, path in {**self.PERSONAL, **self.PUBLIC}.items():
            c, pattern = contracts.find(path)
            self.assertEqual(c.tag, tag)
            cls = ai_exposure.route_class(pattern)
            self.assertEqual(cls, "personal" if tag in self.PERSONAL else "public", tag)
        self.assertEqual(contracts.find("/api/dcf/PETR4")[0].tag, "dcf.v1")
        self.assertEqual(contracts.by_tag("ask_sql.v1").routes, ())

    def test_ledger_kinds_match(self):
        self.assertEqual(meta_port.LEDGER_KINDS, ledger.KINDS)

    def test_generated_types_have_the_new_contracts(self):
        ts = contracts.typescript()
        for name in ("FinV1", "DcfV1", "DcfPointInTimeV1", "WaccV1", "DcfCasesV1", "LedgerV1", "PerfV1", "RiskV1",
                     "AskSqlV1", "PortfolioBasisV1", "StatementMetaV1"):
            self.assertIn(f"export interface {name} ", ts)
        self.assertIn('"ask_sql.v1": never;', ts)


# ------------------------------------------------------------------ flow 2: FIN

def cvm_fin(**over) -> dict:
    cols = ["FY 2025||2025-12-31", "FY 2024||2024-12-31"]
    p = {"security": {"ticker": "PETR4", "cd_cvm": "9512", "name": "Petrobras"}, "doc": "DFP", "stmt": "DRE",
         "year": 2025, "dt_refer": "2025-12-31", "versao": 2, "escala": "MIL", "moeda": "REAL", "available_at": "2026-03-01",
         "columns": cols, "col_meta": {cols[0]: {"available_at": "2026-03-01", "versao": 2, "derived": False},
                                       cols[1]: {"available_at": "2025-03-02", "versao": 1, "derived": False}},
         "rows": [{"code": "3.01", "label": "Receita", "depth": 2, "values": {cols[0]: 500.0, cols[1]: 450.0}},
                  {"code": "3.02", "label": "Custo", "depth": 2, "values": {cols[0]: 0, cols[1]: None}},
                  {"code": "3.99", "label": "Nova conta", "depth": 2, "values": {cols[0]: 7.0}}],
         "meta": {"fetched_at": "2026-11-10T10:00:00Z", "source": "CVM"}, "restated": True, "multi": True}
    p.update(over)
    return p


class FinTest(unittest.TestCase):
    def test_valid_cvm_payload(self):
        m = strict("/api/fin/PETR4", cvm_fin())["metadata"]
        self.assertEqual((m["currency"], m["unit"], m["frequency"]), ("BRL", "BRL mil", "A"))
        s = m["statement"]
        self.assertEqual((s["scale"], s["scale_factor"], s["period_basis"]), ("thousands", 1000.0, "annual"))
        c0 = s["columns"][0]
        self.assertEqual((c0["period_end"], c0["available_at"], c0["version"], c0["restated"]), ("2025-12-31", "2026-03-01", 2, True))
        self.assertEqual((m["asof"], m["published_at"]), ("2025-12-31", "2026-03-01"))
        self.assertEqual(m["usage"]["ai_class"], "public")
        self.assertTrue(any("reapresentadas" in n for n in m["notes"]))

    def test_absent_and_null_are_missing_zero_is_a_value(self):
        out = strict("/api/fin/PETR4", cvm_fin())
        self.assertEqual(out["rows"][1]["values"]["FY 2025||2025-12-31"], 0)  # a reported zero stays 0
        self.assertEqual(out["metadata"]["missing_values"], 2)  # 3.02 null in 2024, 3.99 absent in 2024
        self.assertIn("ausente ≠ zero", out["metadata"]["missing_reason"])

    def test_nan_is_rejected_and_nulled_when_lenient(self):
        bad = cvm_fin()
        bad["rows"][0]["values"]["FY 2024||2024-12-31"] = float("nan")
        with self.assertRaises(contracts.ContractViolation) as cm:
            strict("/api/fin/PETR4", bad)
        self.assertIn("rows[0].values.FY 2024||2024-12-31", str(cm.exception))
        out = lenient("/api/fin/PETR4", bad)
        self.assertIsNone(out["rows"][0]["values"]["FY 2024||2024-12-31"])
        self.assertEqual(out["metadata"]["missing_values"], 3)
        self.assertEqual(out["contract_violation"]["contract"], "fin.v1")
        self.assertEqual(bad["rows"][0]["values"]["FY 2024||2024-12-31"] != bad["rows"][0]["values"]["FY 2024||2024-12-31"], True)  # untouched

    def test_period_basis_quarter_vs_ytd(self):
        cols = ["ÚLTIMO|2025-04-01|2025-06-30", "ÚLTIMO|2025-01-01|2025-06-30"]
        p = cvm_fin(doc="ITR", columns=cols, col_meta=None, available_at="2025-08-10", versao=1,
                    rows=[{"code": "3.01", "label": "Receita", "values": {cols[0]: 100.0, cols[1]: 190.0}}])
        p.pop("col_meta")
        m = strict("/api/fin/PETR4", p)["metadata"]
        self.assertEqual([c["basis"] for c in m["statement"]["columns"]], ["quarter", "ytd"])
        self.assertEqual((m["statement"]["period_basis"], m["frequency"]), ("mixed", "Q"))
        self.assertTrue(any("acumulado" in n for n in m["notes"]))
        bal = strict("/api/fin/PETR4", cvm_fin(stmt="BPA", columns=["ÚLTIMO||2025-06-30"], col_meta={},
                                               rows=[{"code": "1", "label": "Ativo", "values": {"ÚLTIMO||2025-06-30": 9.0}}]))
        self.assertEqual(bal["metadata"]["statement"]["columns"][0]["basis"], "instant")
        q = strict("/api/fin/PETR4", cvm_fin(doc="ITR", columns=["4T24*||2024-12-31", "3T24||2024-09-30"], col_meta={
            "4T24*||2024-12-31": {"available_at": "2025-03-01", "versao": 1, "derived": True},
            "3T24||2024-09-30": {"available_at": "2024-11-10", "versao": 1, "derived": False}}, rows=[]))
        cols_m = q["metadata"]["statement"]["columns"]
        self.assertEqual([(c["basis"], c["derived"]) for c in cols_m], [("quarter", True), ("quarter", False)])

    def test_sec_scale_and_currency(self):
        cols = ["FY2025|2024-10-01|2025-09-30"]
        m = strict("/api/fin/AAPL.US", cvm_fin(doc="10-K", escala="MI", moeda="USD", columns=cols,
                                               col_meta={cols[0]: {"available_at": "2025-11-01", "versao": 1, "derived": False}},
                                               rows=[{"code": "1", "label": "Revenue", "values": {cols[0]: 400_000.0}}],
                                               meta={"source": "SEC EDGAR"}))["metadata"]
        self.assertEqual((m["currency"], m["unit"], m["statement"]["scale_factor"]), ("USD", "USD mi", 1e6))
        self.assertEqual(m["statement"]["columns"][0]["basis"], "annual")

    def test_stale_copy_and_empty_answer(self):
        m = strict("/api/fin/PETR4", cvm_fin(meta={"fetched_at": "2026-01-01T00:00:00Z", "stale": True}))["metadata"]
        self.assertTrue(m["stale"])
        self.assertIn("2026-01-01", m["stale_reason"])
        e = strict("/api/fin/PETR4", cvm_fin(columns=[], rows=[], col_meta={}, dt_refer=None, available_at=None))["metadata"]
        self.assertTrue(e["partial"])
        self.assertIsNone(e["asof"])
        self.assertIn("asof", e["null_reasons"])

    def test_zero_market_cap_is_rejected(self):
        with self.assertRaises(contracts.ContractViolation):
            strict("/api/fin/PETR4", cvm_fin(stmt="RAT", market_cap=0))
        m = strict("/api/fin/PETR4", cvm_fin(stmt="RAT", market_cap=None))["metadata"]
        self.assertIn("valor de mercado", m["partial_reason"])
        self.assertIsNone(m["unit"])

    def test_ratios_and_highlights_follow_the_contract(self):  # B1: RAT/KEY copy None flags from the DRE answer
        for q in ({"stmt": "RAT"}, {"stmt": "KEY"}, {"stmt": "RAT", "view": "filed"}, {"stmt": "KEY", "doc": "ITR"}):
            with self.subTest(**q):
                out = strict("/api/fin/DEMO3", app.h_fin(q, "DEMO3"))
                self.assertEqual(out["contract"], "fin.v1")
                self.assertIn(out["metadata"]["statement"]["period_basis"], ("annual", "quarter", "mixed", None))
        with self.assertRaises(contracts.ContractViolation):  # still not any type: a string flag is refused
            strict("/api/fin/PETR4", cvm_fin(stmt="RAT", col_meta="x"))

    def test_fixture_statement_through_the_handler(self):
        out = strict("/api/fin/DEMO3", app.h_fin({}, "DEMO3"))
        self.assertEqual(out["contract"], "fin.v1")
        self.assertEqual(out["metadata"]["statement"]["scale"], "thousands")


# ------------------------------------------------------------------ flow 2: DCF / WACC / cases

class DcfTest(unittest.TestCase):
    def test_real_valuations_follow_the_contract(self):
        cases = {
            "us_historical": W.run_us({"a": json.dumps({"asof": W.ASOF})}, after=True),
            "us_incomplete": W.run_us({"a": json.dumps({"asof": W.ASOF})}, after=True, beta_from="2021-06-07"),
            "us_hybrid": W.run_us({"a": json.dumps({"asof": W.ASOF, "mode": "hybrid"})}, after=True, beta_from="2021-06-07"),
            "br_historical": W.run_br({}),
        }
        for name, d in cases.items():
            with self.subTest(name):
                out = strict("/api/dcf/TOY/calc", d)
                m, pit = out["metadata"], d["pit"]
                self.assertEqual(m["point_in_time"]["mode"], pit["mode"])
                self.assertEqual(m["point_in_time"]["coverage"], pit["coverage"])
                self.assertEqual(m["partial"], pit["coverage"] == "incomplete")
                self.assertEqual(m["asof"], pit["asof"])
        inc = strict("/api/dcf/TOY/calc", cases["us_incomplete"])["metadata"]
        self.assertIn("beta", inc["partial_reason"])

    def test_component_after_asof_is_a_violation(self):
        d = W.run_us({"a": json.dumps({"asof": W.ASOF})}, after=True)
        bad = copy.deepcopy(d)
        bad["pit"]["components"]["rf"]["date"] = "2022-01-03"
        with self.assertRaises(contracts.ContractViolation) as cm:
            strict("/api/dcf/TOY/calc", bad)
        self.assertIn("after asof", str(cm.exception))
        bad = copy.deepcopy(d)
        bad["pit"]["components"]["beta"]["value"] = None  # a missing value must say basis missing
        with self.assertRaises(contracts.ContractViolation):
            strict("/api/dcf/TOY/calc", bad)
        bad = copy.deepcopy(d)
        bad["basis"]["filings"][-1]["available_at"] = "2021-07-15"
        with self.assertRaises(contracts.ContractViolation):
            strict("/api/dcf/TOY/calc", bad)

    def test_nan_and_zero_price(self):
        d = W.run_us({"a": json.dumps({"asof": W.ASOF})}, after=True)
        bad = copy.deepcopy(d)
        bad["valuation"]["per_share"] = float("inf")
        with self.assertRaises(contracts.ContractViolation):
            strict("/api/dcf/TOY/calc", bad)
        bad = copy.deepcopy(d)
        bad["valuation"]["price"] = 0
        with self.assertRaises(contracts.ContractViolation):
            strict("/api/dcf/TOY/calc", bad)

    def test_wacc_rules(self):
        d = wacc.wacc("TOY3", {}, copy.deepcopy(W.HIST), asof=W.ASOF)
        m = strict("/api/wacc/TOY3", d)["metadata"]
        self.assertEqual((m["point_in_time"]["mode"], m["partial"], m["unit"]), ("historical", False, "% a.a."))
        bad = copy.deepcopy(d)
        bad["coverage"] = {**bad["coverage"], "status": "incomplete", "missing": ["beta"]}
        with self.assertRaises(contracts.ContractViolation) as cm:  # a number while a component is missing
            strict("/api/wacc/TOY3", bad)
        self.assertIn("result.wacc", str(cm.exception))
        bad = copy.deepcopy(d)
        bad["inputs"]["rf"]["date"] = "2021-07-01"
        with self.assertRaises(contracts.ContractViolation):
            strict("/api/wacc/TOY3", bad)
        bad = copy.deepcopy(d)
        bad["inputs"]["kd"]["value"] = float("nan")
        with self.assertRaises(contracts.ContractViolation):
            strict("/api/wacc/TOY3", bad)
        stale = copy.deepcopy(d)
        stale["coverage"]["stale"] = ["rf"]
        sm = strict("/api/wacc/TOY3", stale)["metadata"]
        self.assertTrue(sm["stale"])
        self.assertIn("rf", sm["stale_reason"])

    def violates(self, path, payload, needle):
        with self.assertRaises(contracts.ContractViolation) as cm:
            strict(path, payload)
        self.assertIn(needle, str(cm.exception))

    def test_point_in_time_mutations_are_violations(self):  # B2
        d = W.run_us({"a": json.dumps({"asof": W.ASOF})}, after=True)
        self.assertEqual((d["pit"]["mode"], d["pit"]["coverage"]), ("historical", "complete"))
        strict("/api/dcf/TOY/calc", d)

        def mut(fn):
            x = copy.deepcopy(d)
            fn(x)
            return x
        P = "/api/dcf/TOY/calc"
        self.violates(P, mut(lambda x: x["pit"]["components"]["rf"].update(basis="current")), "historical mode")
        self.violates(P, mut(lambda x: x["pit"]["components"]["rf"].update(hybrid=True)), "historical mode")
        self.violates(P, mut(lambda x: x["pit"].update(mode="hybrid", hybrid=[])), "empty hybrid list")
        self.violates(P, mut(lambda x: (x["pit"].update(mode="hybrid", hybrid=["beta"]),
                                        x["pit"]["components"]["rf"].update(basis="current", hybrid=True))),
                      "differs from the hybrid list")
        self.violates(P, mut(lambda x: x["pit"]["components"]["beta"].update(value=None, basis="missing")),
                      "required component missing while coverage is complete")
        self.violates(P, mut(lambda x: x["pit"]["components"].pop("e")), "components.e")
        self.violates(P, mut(lambda x: x["basis"]["filings"][-1].update(dt_refer="2021-09-30")), "dt_refer")
        self.violates(P, mut(lambda x: x["basis"]["price"].update(date="2021-07-02")), "basis.price.date")
        self.violates(P, mut(lambda x: x["basis"].update(shares={**(x["basis"]["shares"] or {}), "available_at": "2021-08-01"})),
                      "basis.shares.available_at")
        self.violates(P, mut(lambda x: x["pit"]["components"]["net_debt"].update(available_at="2021-08-01")),
                      "components.net_debt.available_at")
        ok = mut(lambda x: (x["basis"]["price"].update(date="2026-11-09", hybrid=True),
                            x["pit"]["components"]["price"].update(basis="current", hybrid=True, date="2026-11-09"),
                            x["pit"].update(mode="hybrid", hybrid=["price"])))
        strict(P, ok)  # a marked hybrid fallback may be dated today

    def test_wacc_mutations_are_violations(self):  # B2
        d = wacc.wacc("TOY3", {}, copy.deepcopy(W.HIST), asof=W.ASOF)
        P = "/api/wacc/TOY3"

        def mut(fn):
            x = copy.deepcopy(d)
            fn(x)
            return x
        self.violates(P, mut(lambda x: x["inputs"]["rf"].update(basis="current")), "historical mode")
        self.violates(P, mut(lambda x: x["inputs"]["beta"].update(value=None, basis="missing")), "without beta")
        self.violates(P, mut(lambda x: x["inputs"]["e"].update(value=None, basis="missing")),
                      "required input missing while coverage is complete")
        self.violates(P, mut(lambda x: (x.update(mode="hybrid"), x["coverage"].update(hybrid=[]))), "empty hybrid list")
        self.violates(P, mut(lambda x: x.update(mode="current")), "mode current with asof")
        fin = mut(lambda x: (x["inputs"]["d"].update(value=0.0, basis="convention"),
                             x["inputs"]["kd"].update(value=None, basis="missing")))
        strict(P, fin)  # D = 0 (a bank): kd is not required

    def test_unreported_minorities_are_an_assumed_zero(self):  # lead decision 5
        x = dcf._assumed_zero({"value": 0.0, "edited": False, "date": "2020-12-31", "note": None}, None)
        self.assertEqual((x["value"], x["assumed_zero"], x["note"], x["date"]), (0.0, True, dcf.ZERO_ASSUMED, None))
        self.assertNotIn("assumed_zero", dcf._assumed_zero({"value": 0.0, "edited": False}, 0.0))  # a reported 0
        for d in (W.run_us({"a": json.dumps({"asof": W.ASOF})}, after=True), W.run_br({})):
            comps = d["pit"]["components"]
            for k in ("minorities", "nonop"):
                c = comps[k]
                if c["basis"] == "convention":
                    self.assertEqual((c["value"], c["note"]), (0.0, dcf.ZERO_ASSUMED))
                else:
                    self.assertEqual(c["basis"], "historical")
            strict("/api/dcf/TOY/calc", d)

    def test_typed_zero_price_shares_or_exit_is_refused(self):
        for k in ("price", "shares", "exit"):
            with self.subTest(k):
                with self.assertRaises(ValueError):
                    dcf.parse_assumptions({"a": json.dumps({k: 0})})
                with self.assertRaises(ValueError):
                    dcf.parse_assumptions({k: "-1"})
        self.assertEqual(dcf.parse_assumptions({"a": json.dumps({"price": 12.5})})["price"], 12.5)

    def test_wacc_metadata_has_no_currency(self):
        m = strict("/api/wacc/TOY3", wacc.wacc("TOY3", {}, copy.deepcopy(W.HIST), asof=W.ASOF))["metadata"]
        self.assertIsNone(m["currency"])
        self.assertIn("currency", m["null_reasons"])

    def test_saved_summary_never_keeps_nan(self):
        conn = store.db()
        try:
            dcf.save_case("TOYR3", {"name": "nan case", "assumptions": {}}, {"per_share": float("nan"), "upside": float("inf")})
            out = strict("/api/dcf/TOYR3/cases", dcf.h_cases({}, "TOYR3"))
            self.assertEqual((out["cases"][0]["summary"]["per_share"], out["cases"][0]["summary"]["upside"]), (None, None))
        finally:
            conn.execute("DELETE FROM dcf_case WHERE ticker='TOYR3'")
            conn.commit()

    def test_saved_cases_are_personal_and_restorable(self):
        conn = store.db()
        try:
            d = W.run_us({"a": json.dumps({"asof": W.ASOF})}, after=True)
            dcf.save_case("TOYR2", {"name": "c08 case", "assumptions": {"asof": W.ASOF}}, {"per_share": 1.0, **dcf.case_record(d)})
            dcf.save_case("TOYR2", {"name": "old case", "assumptions": {}}, {"per_share": 2.0})
            out = strict("/api/dcf/TOYR2/cases", dcf.h_cases({}, "TOYR2"))
            m = out["metadata"]
            self.assertEqual(m["usage"]["ai_class"], "personal")
            self.assertEqual(m["usage"]["export_note"], meta.PERSONAL_NOTE)
            self.assertTrue(any("antes da data-base" in n for n in m["notes"]))
            new = next(c for c in out["cases"] if c["name"] == "c08 case")
            self.assertEqual(new["summary"]["restore"], {"asof": W.ASOF, "mode": "historical"})
            one = strict("/api/dcf/TOYR2/cases", dcf.h_cases({"id": str(new["id"])}, "TOYR2"))
            self.assertEqual(one["case"]["assumptions"], {"asof": W.ASOF})
        finally:
            conn.execute("DELETE FROM dcf_case WHERE ticker='TOYR2'")
            conn.commit()


# ------------------------------------------------------------------ flow 3: ledger, performance, risk

def ptax(rates: dict[str, float]):
    """fx.series stand-in: PTAX USD with the given {date: rate} (never the network)."""
    return mock.patch.object(fx, "series", side_effect=lambda src, cur, years: {"obs": [
        {"date": d, "value": v} for d, v in sorted(rates.items())]})


FLAT = {ago(n): 5.0 for n in range(0, 60)}


class LedgerTest(unittest.TestCase):
    def setUp(self):
        self._clear()
        self.fx = ptax(FLAT)
        self.fx.start()

    def tearDown(self):
        self.fx.stop()
        self._clear()

    def _clear(self):
        conn = store.db()
        conn.execute("DELETE FROM ledger_txn")
        conn.commit()

    def _book(self):
        ledger.add({"kind": "DEPOSIT", "trade_date": ago(40), "amount": 10_000})
        ledger.add({"kind": "BUY", "trade_date": ago(30), "ticker": "PETR4", "qty": 100, "price": 30})
        ledger.add({"kind": "BUY", "trade_date": ago(30), "ticker": "AAPL.US", "qty": 10, "price": 150, "currency": "USD"})
        ledger.add({"kind": "BUY", "trade_date": ago(20), "ticker": "NOPX3", "qty": 5, "price": 10})
        ledger.add({"kind": "DIVIDEND", "trade_date": ago(10), "ticker": "PETR4", "amount": 50})

    def last(self, prices):
        return mock.patch.object(ledger, "_last_price", side_effect=lambda t: prices.get(t))

    def test_valid_ledger_is_personal_with_its_portfolio_basis(self):
        self._book()
        px = {"PETR4": {"date": ago(1), "close": 35.0, "source": "brapi"},
              "AAPL.US": {"date": ago(1), "close": 155.0, "source": "Tiingo"}}
        with self.last(px):
            out = strict("/api/ledger", app.h_ledger({}))
        m = out["metadata"]
        self.assertEqual(m["usage"]["ai_class"], "personal")
        self.assertEqual(m["usage"]["export_note"], meta.PERSONAL_NOTE)
        self.assertEqual(out["market_value_by_currency"], {"BRL": 3500.0, "USD": 1550.0})
        self.assertEqual(out["market_value"], 3500.0 + 1550.0 * 5.0)  # USD at PTAX 5.0, never an unconverted sum
        self.assertEqual(out["fx"], {"USD": {"rate": 5.0, "date": ago(1), "source": ledger.FX_SOURCE}})
        self.assertEqual(out["income"], 50.0)
        self.assertIsNotNone(out["mwr"])
        self.assertEqual(m["missing_values"], 1)  # NOPX3: no price, never valued at 0
        self.assertIn("NOPX3", m["partial_reason"])
        p = m["portfolio"]
        self.assertEqual((p["base_currency"], p["currencies"], p["missing_prices"]), ("BRL", ["BRL", "USD"], ["NOPX3"]))
        self.assertEqual(p["returns"], {"mwr": "MWR"})
        self.assertIn("PTAX", p["fx_basis"])
        self.assertEqual(m["currency"], "BRL")
        self.assertFalse(m["stale"])

    def test_mixed_book_converts_at_each_date(self):  # lead decision 1
        rates = {ago(40): 4.0, ago(30): 4.5, ago(5): 5.0, ago(3): 5.2, ago(0): 5.5}
        ledger.add({"kind": "BUY", "trade_date": ago(30), "ticker": "PETR4", "qty": 100, "price": 30})
        ledger.add({"kind": "BUY", "trade_date": ago(30), "ticker": "AAPL.US", "qty": 10, "price": 150, "currency": "USD"})
        ledger.add({"kind": "DIVIDEND", "trade_date": ago(5), "ticker": "AAPL.US", "amount": 10, "currency": "USD"})
        ledger.add({"kind": "DIVIDEND", "trade_date": ago(4), "ticker": "PETR4", "amount": 50})
        px = {"PETR4": {"date": ago(1), "close": 31.0, "source": "brapi"},
              "AAPL.US": {"date": ago(2), "close": 152.0, "source": "Tiingo"}}
        with ptax(rates), self.last(px):
            out = strict("/api/ledger", app.h_ledger({}))
        aapl = next(x for x in out["positions"] if x["ticker"] == "AAPL.US")
        self.assertEqual((aapl["fx_rate"], aapl["fx_date"]), (5.2, ago(3)))  # the latest PTAX on/before its ago(2) price
        self.assertAlmostEqual(aapl["mv_brl"], 1520.0 * 5.2)
        self.assertAlmostEqual(out["market_value"], 3100.0 + 1520.0 * 5.2)
        self.assertAlmostEqual(out["income"], 10 * 5.0 + 50.0)  # the USD dividend at its own date's PTAX
        flows = [(date.fromisoformat(ago(30)), -3000.0), (date.fromisoformat(ago(30)), -1500.0 * 4.5),
                 (date.fromisoformat(ago(5)), 50.0), (date.fromisoformat(ago(4)), 50.0),
                 (TODAY, 3100.0 + 1520.0 * 5.2)]
        self.assertIsNotNone(out["mwr"])
        self.assertAlmostEqual(out["mwr"], ledger.xirr(sorted(flows)))

    def test_missing_rate_makes_the_brl_totals_null_with_a_reason(self):
        ledger.add({"kind": "BUY", "trade_date": ago(30), "ticker": "PETR4", "qty": 100, "price": 30})
        ledger.add({"kind": "BUY", "trade_date": ago(30), "ticker": "AAPL.US", "qty": 10, "price": 150, "currency": "USD"})
        ledger.add({"kind": "DIVIDEND", "trade_date": ago(5), "ticker": "AAPL.US", "amount": 10, "currency": "USD"})
        px = {"PETR4": {"date": ago(1), "close": 35.0, "source": "brapi"},
              "AAPL.US": {"date": ago(1), "close": 200.0, "source": "Tiingo"}}
        with mock.patch.object(fx, "series", side_effect=LookupError("BCB fora do ar")), self.last(px):
            out = strict("/api/ledger", app.h_ledger({}))
        for k in ("market_value", "income", "mwr"):
            self.assertIsNone(out[k], k)
            self.assertIn("PTAX USD", out[f"{k}_reason"])
        self.assertIn("valor de mercado em BRL indisponível", out["metadata"]["partial_reason"])
        self.assertEqual(out["market_value_by_currency"], {"BRL": 3500.0, "USD": 2000.0})
        with self.assertRaises(contracts.ContractViolation):  # an unconverted total is a violation
            strict("/api/ledger", {**out, "market_value": 5500.0, "metadata": None})
        with self.assertRaises(contracts.ContractViolation):  # a null total needs its reason
            strict("/api/ledger", {**out, "market_value_reason": None, "metadata": None})

    def test_trade_date_is_normalised(self):
        ledger.add({"kind": "DEPOSIT", "trade_date": "20260105", "amount": 1})
        self.assertEqual(ledger.entries()[-1]["trade_date"], "2026-01-05")
        with self.assertRaises(ValueError):
            ledger.add({"kind": "DEPOSIT", "trade_date": "2026-13-01", "amount": 1})

    def test_mwr_out_of_the_search_range_says_so(self):  # LEDGER and PERF
        ledger.add({"kind": "BUY", "trade_date": ago(30), "ticker": "PETR4", "qty": 100, "price": 30})
        with self.last({"PETR4": {"date": ago(1), "close": 90.0, "source": "brapi"}}):  # +200% in a month
            out = strict("/api/ledger", app.h_ledger({}))
        self.assertIsNone(out["mwr"])
        self.assertEqual(out["mwr_reason"], ledger.XIRR_OUT_OF_RANGE)
        self.assertTrue(any("fora do intervalo de busca" in n for n in out["metadata"]["notes"]))
        days = performance.business_days(TODAY - timedelta(days=45), TODAY)
        rec = {"dates": [d.isoformat() for d in days], "closes": [30.0 + i * 2 for i in range(len(days))]}
        from personalbb_worker import stats_api, totalreturn
        from personalbb_worker.sources import bcb
        with mock.patch.object(totalreturn, "record", return_value=rec), \
                mock.patch.object(bcb, "series", return_value={"obs": []}), \
                mock.patch.object(stats_api, "closes", side_effect=LookupError("sem ^BVSP")), \
                mock.patch.object(stats_api, "label", return_value="Ibovespa"), \
                self.last({"PETR4": {"date": ago(1), "close": 90.0, "source": "brapi"}}):
            perf = strict("/api/perf", performance.h_perf({"period": "ALL"}))
        self.assertEqual(perf["metrics"]["mwr_reason"], ledger.XIRR_OUT_OF_RANGE)
        with self.last({"PETR4": {"date": ago(1), "close": 31.0, "source": "brapi"}}):  # solvable: no reason
            ok = app.h_ledger({})
        self.assertIsNotNone(ok["mwr"])
        self.assertIsNone(ok["mwr_reason"])

    def test_zero_or_null_close_is_not_a_price(self):
        conn = store.db()
        try:
            conn.execute("INSERT INTO price_bar(ticker, date, close, source, ingested_at) VALUES "
                         "('C08LP', ?, 10.0, 's', 'x'), ('C08LP', ?, 0.0, 's', 'x'), ('C08LP', ?, NULL, 's', 'x')",
                         (ago(3), ago(2), ago(1)))
            conn.commit()
            self.assertEqual(ledger._last_price("C08LP")["date"], ago(3))
        finally:
            conn.execute("DELETE FROM price_bar WHERE ticker='C08LP'")
            conn.commit()

    def test_old_price_is_stale_and_zero_price_rejected(self):
        self._book()
        with self.last({"PETR4": {"date": ago(30), "close": 35.0, "source": "brapi"}}):
            m = strict("/api/ledger", app.h_ledger({}))["metadata"]
        self.assertTrue(m["stale"])
        self.assertIn("PETR4", m["stale_reason"])
        with self.last({"PETR4": {"date": ago(1), "close": 0.0, "source": "brapi"}}):
            with self.assertRaises(contracts.ContractViolation):
                strict("/api/ledger", app.h_ledger({}))

    def test_nan_is_rejected(self):
        with self.assertRaises(contracts.ContractViolation):
            strict("/api/ledger", {"entries": [], "positions": [], "cash": [], "market_value": float("nan"), "income": 0.0,
                                   "mwr": None, "basis": "x", "note": "y"})

    def test_empty_ledger(self):
        m = strict("/api/ledger", app.h_ledger({}))["metadata"]
        self.assertFalse(m["partial"])
        self.assertEqual(m["portfolio"]["currencies"], [])

    def test_performance_from_the_ledger(self):
        self._book()
        days = performance.business_days(TODAY - timedelta(days=45), TODAY)
        rec = {"dates": [d.isoformat() for d in days], "closes": [30.0 + i * 0.1 for i in range(len(days))]}
        cdi = {"obs": [{"date": d.isoformat(), "value": 0.04} for d in days]}

        def record(t):
            if t == "PETR4":
                return rec
            raise LookupError(f"{t}: sem histórico")
        from personalbb_worker import stats_api, totalreturn
        from personalbb_worker.sources import bcb
        with mock.patch.object(totalreturn, "record", side_effect=record), \
                mock.patch.object(bcb, "series", return_value=cdi), \
                mock.patch.object(stats_api, "closes", side_effect=LookupError("sem ^BVSP")), \
                mock.patch.object(stats_api, "label", return_value="Ibovespa"), self.last({}):
            out = strict("/api/perf", performance.h_perf({"period": "ALL"}))
            brl_only = strict("/api/perf", performance.h_perf({"period": "ALL", "currency_mode": "brl_only"}))
        m = out["metadata"]
        self.assertEqual(out["contract"], "perf.v1")
        self.assertEqual(m["usage"]["ai_class"], "personal")
        self.assertEqual(m["portfolio"]["returns"]["metrics.twr"], "TWR")
        self.assertEqual(m["portfolio"]["returns"]["metrics.mwr"], "MWR")
        self.assertIn("NOPX3", m["partial_reason"])  # valued at its trade price: said, not silent
        self.assertIn("USD", m["portfolio"]["currencies"])  # multi-currency converts USD via PTAX
        self.assertNotIn("AAPL.US", m["portfolio"]["excluded"])
        self.assertIn("AAPL.US", brl_only["metadata"]["portfolio"]["excluded"])  # brl_only mode excludes USD entries
        self.assertTrue(any("não contam como retorno" in n for n in m["notes"]))
        self.assertEqual(m["asof"], out["dates"][-1])
        # USD flows converted at PTAX (lead decision 1); without prices the MWR is below the search range, not a rate gap
        self.assertEqual(out["metrics"].get("mwr_reason"), ledger.XIRR_BELOW_RANGE)
        with mock.patch.object(fx, "series", side_effect=LookupError("sem PTAX")), \
                mock.patch.object(totalreturn, "record", side_effect=record), \
                mock.patch.object(bcb, "series", return_value=cdi), \
                mock.patch.object(stats_api, "closes", side_effect=LookupError("sem ^BVSP")), \
                mock.patch.object(stats_api, "label", return_value="Ibovespa"), self.last({}):
            out = strict("/api/perf", performance.h_perf({"period": "ALL"}))
        self.assertIsNone(out["metrics"]["mwr"])
        self.assertIn("PTAX USD", out["metrics"]["mwr_reason"])
        self.assertTrue(any(n.startswith("MWR indisponível") for n in out["metadata"]["notes"]))

    def test_perf_empty_and_length_mismatch(self):
        m = strict("/api/perf", {"empty": True})["metadata"]
        self.assertEqual((m["partial"], m["partial_reason"]), (True, "nenhum lançamento no LEDGER"))
        with self.assertRaises(contracts.ContractViolation):
            strict("/api/perf", {"dates": [ago(2), ago(1)], "port": [1.0], "cdi": [1.0, 1.0], "bench": [None, None]})
        with self.assertRaises(contracts.ContractViolation):
            strict("/api/perf", {"dates": [ago(2), ago(1)], "port": [1.0, float("nan")], "cdi": [1.0, 1.0]})


def risk_payload(**over) -> dict:
    p = {"value": 10_000.0, "value_modelled": 9_000.0, "coverage": 0.9, "since": ago(365), "until": ago(1),
         "metrics": {"var_hist": 0.02, "beta": None},
         "positions": [{"ticker": "PETR4", "currency": "BRL", "qty": 100.0, "price": 35.0, "price_date": ago(1),
                        "mv": 3500.0, "weight": 0.35, "modelled": True},
                       {"ticker": "AAPL.US", "currency": "USD", "qty": 10.0, "price": 1000.0, "price_date": ago(1),
                        "mv": 10000.0, "weight": 0.65, "modelled": True}],
         "unpriced": [], "short_history": [], "excluded": [], "errors": {}, "fx_note": "USD convertido pela PTAX de venda (fechamento)",
         "as_of": TODAY.isoformat(), "window": "1Y"}
    p.update(over)
    return p


class RiskTest(unittest.TestCase):
    def test_valid_risk(self):
        m = strict("/api/risk", risk_payload())["metadata"]
        self.assertEqual(m["usage"]["ai_class"], "personal")
        self.assertIn("PTAX", m["portfolio"]["fx_basis"])
        self.assertEqual(m["portfolio"]["currencies"], ["BRL", "USD"])
        self.assertFalse(m["partial"])

    def test_unpriced_and_excluded_are_partial(self):
        m = strict("/api/risk", risk_payload(unpriced=["NOPX3"], excluded=["EURX"]))["metadata"]
        self.assertEqual(m["missing_values"], 1)
        self.assertIn("NOPX3", m["partial_reason"])
        self.assertIn("EURX", m["partial_reason"])
        self.assertTrue(strict("/api/risk", {"empty": True, "excluded": []})["metadata"]["partial"])

    def test_zero_price_and_nan(self):
        bad = risk_payload()
        bad["positions"][0]["price"] = 0
        with self.assertRaises(contracts.ContractViolation):
            strict("/api/risk", bad)
        with self.assertRaises(contracts.ContractViolation):
            strict("/api/risk", risk_payload(metrics={"var_hist": float("nan")}))

    def test_old_price_is_stale(self):
        p = risk_payload()
        p["positions"][0]["price_date"] = ago(20)
        self.assertTrue(strict("/api/risk", p)["metadata"]["stale"])


# ------------------------------------------------------------------ flow 5: ASK tools

class AskToolsTest(unittest.TestCase):
    def tearDown(self):
        conn = store.db()
        conn.execute("DELETE FROM ledger_txn")
        conn.execute("DELETE FROM price_bar WHERE ticker='C08R2'")
        conn.commit()

    def test_api_get_carries_contract_and_metadata_first(self):
        out = ai.api_get("/api/fin/DEMO3", False, contract=True)
        self.assertEqual(list(out)[:2], ["contract", "metadata"])
        self.assertEqual(out["contract"], "fin.v1")
        mine = ai.api_get("/api/ledger", True, contract=True)
        self.assertEqual((mine["contract"], mine["metadata"]["usage"]["ai_class"]), ("ledger.v1", "personal"))
        with self.assertRaises(PermissionError):  # the exposure policy is unchanged
            ai.api_get("/api/ledger", False, contract=True)
        plain = ai.api_get("/api/div/DEMO3", False, contract=True)
        self.assertNotIn("contract", plain)
        self.assertNotIn("contract", ai.api_get("/api/fin/DEMO3", False))  # MCP bridge path: payload as before

    def test_tool_result_cites_contract_date_and_flags(self):
        res, ev = ai._exec_tool({"name": "api_get", "id": "t1", "input": {"path": "/api/fin/DEMO3"}},
                                {"allow_portfolio": False}, 1)
        self.assertTrue(ev["ok"], ev)
        self.assertEqual(ev["contract"], "fin.v1")
        head = res["content"].split("\n", 1)[0]
        self.assertTrue(head.startswith("[T1] fonte: "), head)
        self.assertIn("contrato: fin.v1", head)
        self.assertIn(f"data: {date.today().year - 1}-12-31", head)  # the statement's period end (metadata.asof)
        self.assertIn('"contract":"fin.v1"', res["content"])
        stale = {"contract": "x.v1", "stale": True, "stale_reason": "cache de ontem", "partial": True, "partial_reason": "sem X"}
        self.assertEqual(ai.flag_line(stale), " · contrato: x.v1 · DESATUALIZADO: cache de ontem · PARCIAL: sem X")
        self.assertEqual(ai.flag_line({}), "")

    def test_run_sql_carries_tables_and_newest_date(self):
        store.db().execute("INSERT INTO price_bar(ticker, date, close, source, ingested_at) VALUES "
                           "('C08R2', '2026-01-02', 1.0, 's', '2026-01-03T00:00:00Z'), "
                           "('C08R2', '2026-01-05', 1.1, 's', '2026-01-06T00:00:00Z')")
        store.db().commit()
        out = ai.run_sql("SELECT date, close, ingested_at FROM price_bar WHERE ticker='C08R2' ORDER BY date", 10, False)
        self.assertEqual(out["contract"], "ask_sql.v1")
        m = out["metadata"]
        self.assertEqual((m["asof"], m["ingested_at"]), ("2026-01-05", "2026-01-06T00:00:00Z"))
        self.assertEqual(out["tables"], ["price_bar"])
        self.assertEqual(m["usage"]["ai_class"], "public")
        res, ev = ai._exec_tool({"name": "run_sql", "id": "s1", "input": {"sql": "SELECT 1 AS x"}}, {"allow_portfolio": False}, 2)
        self.assertEqual((ev["contract"], ev["rows"]), ("ask_sql.v1", 1))
        self.assertIn("contrato: ask_sql.v1", res["content"].split("\n", 1)[0])
        ledger.add({"kind": "DEPOSIT", "amount": 5})
        own = ai.run_sql("SELECT trade_date FROM ledger_txn", 10, True)
        self.assertEqual(own["metadata"]["usage"]["ai_class"], "personal")

    def test_compact_never_writes_nan(self):
        text = ai.compact({"a": float("nan"), "b": [float("inf"), 1.0]})
        self.assertEqual(json.loads(text), {"a": None, "b": [None, 1.0]})


# ------------------------------------------------------------------ round-1 leftovers

class InProcessModeTest(unittest.TestCase):
    """Lead decision 4: in-process validation is lenient except under the test profile; decision 2: the MCP bridge
    carries contracts and is always lenient."""

    def test_modes(self):
        with mock.patch.dict(os.environ, {"PERSONALBB_CONTRACTS": ""}):
            self.assertEqual(contracts.in_process_mode(), "strict")  # _isolation: PERSONALBB_PROFILE=test
            for prof in ("", "dev"):
                with mock.patch.object(config, "PROFILE", prof):
                    self.assertEqual(contracts.in_process_mode(), "lenient")
                    self.assertEqual(contracts.mode(), "strict" if prof == "dev" else "lenient")  # HTTP unchanged
        with mock.patch.dict(os.environ, {"PERSONALBB_CONTRACTS": "off"}):
            self.assertEqual(contracts.in_process_mode(), "off")

    def test_degraded_tool_result_is_flagged(self):
        bad = cvm_fin()
        bad["rows"][0]["values"]["FY 2024||2024-12-31"] = float("nan")
        with mock.patch.object(contracts, "in_process_mode", return_value="lenient"):
            out = contracts.in_process(FIN_P, "/api/fin/PETR4", bad)
        self.assertEqual(out["contract_violation"]["contract"], "fin.v1")
        flags = ai.data_flags(out)
        self.assertTrue(flags["degraded"])
        self.assertIn("DEGRADADO", ai.flag_line(flags))
        with self.assertRaises(contracts.ContractViolation):  # test profile: strict
            contracts.in_process(FIN_P, "/api/fin/PETR4", bad)

    def test_mcp_bridge_carries_contracts_leniently(self):
        out = mcp.h_get({"path": "/api/fin/DEMO3"})
        body = json.loads(out["text"])
        self.assertEqual(list(body)[:2], ["contract", "metadata"])
        self.assertEqual(body["contract"], "fin.v1")
        routes = [(FIN_P, lambda q, t: {"toy": float("nan")}), *app.ROUTES_GET]
        with mock.patch.object(app, "ROUTES_GET", routes):  # a broken payload: degraded, never a 500 — even under test
            body = json.loads(mcp.h_get({"path": "/api/fin/X"})["text"])
        self.assertEqual(body["contract_violation"]["contract"], "fin.v1")
        self.assertIsNone(body["toy"])

    def test_mcp_text_of_an_uncontracted_route_has_no_nan(self):
        routes = [(r"^/api/div/([A-Za-z0-9._^=\-]+)$", lambda q, t: {"v": float("nan"), "w": [float("inf"), 1.5]}),
                  *app.ROUTES_GET]
        before = contracts.violations().get("json", 0)
        with mock.patch.object(app, "ROUTES_GET", routes), mock.patch.object(mcp, "served", return_value=True):
            out = mcp.h_get({"path": "/api/div/X"})
        text = out["text"]
        self.assertEqual(json.loads(text, parse_constant=lambda tok: self.fail(f"invalid token {tok}")),
                         {"v": None, "w": [None, 1.5]})
        self.assertEqual(out["chars"], len(text))
        self.assertEqual(contracts.violations().get("json", 0), before + 1)

    def test_ql_cells_are_finite(self):
        for v in (float("nan"), float("inf"), float("-inf")):
            self.assertEqual(ql._cell(v, []), (None, False, False))
        self.assertEqual(ql._cell(1.5, []), (1.5, False, False))


class JsonSafetyTest(unittest.TestCase):
    def test_dumps_nulls_non_finite_numbers_and_counts_them(self):
        before = contracts.violations().get("json", 0)
        self.assertEqual(json.loads(contracts.dumps({"x": float("nan"), "y": [1, float("-inf")]}, "/api/x?token=s")),
                         {"x": None, "y": [1, None]})
        self.assertEqual(contracts.violations().get("json", 0), before + 1)
        self.assertEqual(contracts.dumps({"d": date(2026, 1, 2)}), '{"d": "2026-01-02"}')  # default=str kept
        circular: list = []
        circular.append(circular)
        with self.assertRaises(ValueError):
            contracts.dumps(circular)

    def test_uncontracted_route_answers_valid_json(self):
        srv = app.Server(("127.0.0.1", 0), app.Handler, threads=2)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        routes = [(r"^/api/div/([A-Za-z0-9._^=\-]+)$", lambda q, t: {"v": float("nan"), "w": 2.5}), *app.ROUTES_GET]
        try:
            with mock.patch.object(app, "ROUTES_GET", routes):
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                c.request("GET", "/api/div/X", headers={"Host": f"127.0.0.1:{port}"})
                r = c.getresponse()
                raw = r.read().decode("utf-8")
                c.close()
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertEqual(r.status, 200)
        self.assertEqual(json.loads(raw, parse_constant=lambda tok: self.fail(f"invalid token {tok}")), {"v": None, "w": 2.5})


class StructuredStaleTest(unittest.TestCase):
    def test_macroseries_cache_sets_stale_reason(self):
        from personalbb_worker.sources import bcb
        obs = {"obs": [{"date": ago(2), "value": 5.0}, {"date": ago(1), "value": 5.1}], "error": "HTTP 503",
               "ingested_at": "2026-11-09T00:00:00Z"}
        with mock.patch.object(bcb, "series", return_value=obs):
            d = macroseries.prices("USDBRL.FX")
        self.assertIn("servindo cache", d["stale_reason"])
        m = strict("/api/prices/USDBRL.FX", d)["metadata"]
        self.assertEqual(m["stale_reason"], d["stale_reason"])
        with mock.patch.object(bcb, "series", return_value={**obs, "error": None}):
            self.assertIsNone(macroseries.prices("USDBRL.FX")["stale_reason"])

    def test_yahoo_cached_copy_sets_stale_reason(self):
        from personalbb_worker.sources import yahoo
        h = {"bars": [(ago(1), 1.0, 1.0, 1.0, 1.0, 10, 1.0)], "dividends": [], "stale": True, "ingested_at": "2026-11-01",
             "source": "Yahoo"}
        r = markets.route("SAP.DE")
        self.assertIsNotNone(r)
        with mock.patch.object(yahoo, "history", return_value=h), \
                mock.patch.object(markets, "security", return_value={"ticker": "SAP.DE", "market": "YF", "class": "EQ"}):
            d = markets.prices(r)
        self.assertIn("dados em cache", d["stale_reason"])


if __name__ == "__main__":
    unittest.main()
