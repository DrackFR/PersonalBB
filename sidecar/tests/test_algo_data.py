"""ALGO data adapters (offline): point-in-time fundamentals (no look-ahead, TTM arithmetic, LEAN field mapping),
CVM zip parsing, SEC companyfacts mapping, coarse / fine / fundamental / ETF universes, sector models and B3
options (chains, Black-Scholes marks, fees, exercise / assignment / worthless expiry)."""

from _isolation import TMP as _TMP  # noqa: F401  (throwaway state dir before importing the worker)

import io
import math
import random
import unittest
import zipfile
from datetime import date, datetime, timedelta

from personalbb_worker.lean import feed, fundamentals as F, runner

HEAD = "from AlgorithmImports import *\n"


def bars(n=400, seed=1, p=50.0, d0=date(2022, 1, 3), sd=0.012):
    r = random.Random(seed)
    out, d = [], d0
    while len(out) < n:
        if d.weekday() < 5:
            o = p * math.exp(r.gauss(0, 0.003))
            p = o * math.exp(r.gauss(0.0003, sd))
            out.append((d.isoformat(), o, max(o, p) * 1.004, min(o, p) * 0.996, p, 1e6 * (1 + seed)))
        d += timedelta(days=1)
    return out


def facts(ni_q=10.0, rev_q=100.0, equity=400.0, shares=10.0, lag=45, market="US", sector=311):
    """Quarterly 3-month and YTD flows 2021–2023 published `lag` days after each quarter end."""
    f = F.Facts(market, "USD" if market == "US" else "BRL", "TestCo", sector, None, "NYS")
    for y in (2021, 2022, 2023):
        for q in range(4):
            end = date(y, 3 * q + 3, 28)
            av = (end + timedelta(days=lag)).isoformat()
            f.add_flow("net_income", date(y, 3 * q + 1, 1).isoformat(), end.isoformat(), ni_q * (y - 2020), av)
            f.add_flow("revenue", date(y, 3 * q + 1, 1).isoformat(), end.isoformat(), rev_q, av)
            f.add_flow("revenue", date(y, 1, 1).isoformat(), end.isoformat(), rev_q * (q + 1), av)   # YTD
            f.add_inst("total_equity", end.isoformat(), equity, av)
            f.add_inst("shares", end.isoformat(), shares, av)
    return f


def run(src, data, params=None, **kw):
    prov = feed.StaticProvider(data, kw.pop("currency", None), kw.pop("facts", None), kw.pop("pools", None), kw.pop("etfs", None))
    if "options" in kw:
        prov.options = kw.pop("options")
    return runner.run(HEAD + src, params or {}, prov, "<test>", [], capture_stdout=False, **kw)


class FundamentalsTest(unittest.TestCase):
    def test_point_in_time_gating(self):
        f = facts()
        # Q3-2022 (end 09-28) is public on 11-12: the day before, the latest known quarter is Q2
        before, after = f.flow_at("net_income", "2022-11-11"), f.flow_at("net_income", "2022-11-12")
        self.assertEqual(before["end"], "2022-06-28")
        self.assertEqual(after["end"], "2022-09-28")
        self.assertEqual(after["three_months"], 20.0)
        # TTM over four quarters (two of 2021 at 10, two of 2022 at 20 … as of Q2-2022)
        self.assertAlmostEqual(before["twelve_months"], 10 + 10 + 20 + 20)
        self.assertIsNone(f.inst_at("total_equity", "2021-01-15"))

    def test_ytd_ttm_and_growth(self):
        f = F.Facts("US", "USD")
        f.add_flow("revenue", "2021-01-01", "2021-12-31", 400.0, "2022-02-20")      # FY
        f.add_flow("revenue", "2021-01-01", "2021-06-30", 180.0, "2021-08-10")      # H1 2021 YTD
        f.add_flow("revenue", "2022-01-01", "2022-06-30", 240.0, "2022-08-10")      # H1 2022 YTD
        x = f.flow_at("revenue", "2022-09-01")
        self.assertAlmostEqual(x["twelve_months"], 240 + 400 - 180)
        self.assertEqual(x["one_year"], 400.0)

    def test_lean_fields_and_nan(self):
        fu = F.Fundamental("AAA", datetime(2023, 12, 1), price=20.0, volume=1000, facts=facts())
        self.assertAlmostEqual(fu.market_cap, 200.0)            # shares × price
        ttm = 20.0 + 3 * 30.0                                   # Q4-2022 + Q1–Q3-2023 (Q3 public on 11-12)
        self.assertAlmostEqual(fu.valuation_ratios.pe_ratio, 200.0 / ttm)
        self.assertAlmostEqual(fu.valuation_ratios.pb_ratio, 200.0 / 400.0)
        self.assertAlmostEqual(fu.operation_ratios.roe.one_year, ttm / 400.0)
        self.assertAlmostEqual(fu.earning_reports.basic_eps.twelve_months, ttm / 10.0)
        self.assertAlmostEqual(fu.ValuationRatios.PERatio, fu.valuation_ratios.pe_ratio)
        self.assertEqual(fu.asset_classification.morningstar_sector_code, 311)
        self.assertTrue(math.isnan(fu.valuation_ratios.ev_to_ebitda))
        self.assertTrue(math.isnan(fu.operation_ratios.some_unmapped_field.one_year))
        self.assertEqual(fu.dollar_volume, 20000.0)

    def test_cvm_zip_parser(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("itr_cia_aberta_2023.csv", "CD_CVM;DT_REFER;VERSAO;DT_RECEB\n9512;2023-06-30;2;2023-08-14\n".encode("latin-1"))
            z.writestr("itr_cia_aberta_DRE_con_2023.csv", (
                "CD_CVM;DT_REFER;VERSAO;ORDEM_EXERC;DT_INI_EXERC;DT_FIM_EXERC;CD_CONTA;DS_CONTA;VL_CONTA;ESCALA_MOEDA\n"
                "9512;2023-06-30;2;ÚLTIMO;2023-04-01;2023-06-30;3.01;Receita;1500;MIL\n"
                "9512;2023-06-30;2;PENÚLTIMO;2022-04-01;2022-06-30;3.01;Receita;1400;MIL\n"
                "9512;2023-06-30;2;ÚLTIMO;2023-01-01;2023-06-30;3.01;Receita;2900;MIL\n").encode("latin-1"))
        with zipfile.ZipFile(io.BytesIO(buf.getvalue())) as z:
            rows = F.parse_cvm_zip(z, "ITR", 2023)
        vals = sorted((r[6], r[7], r[4]) for r in rows)
        self.assertEqual(vals, [("2023-01-01", 2900000.0, "2023-08-14"), ("2023-04-01", 1500000.0, "2023-08-14")])

    def test_sec_companyfacts_mapping(self):
        data = {"entityName": "X", "facts": {"us-gaap": {
            "Revenues": {"units": {"USD": [{"start": "2023-01-01", "end": "2023-12-31", "val": 100, "filed": "2024-02-10", "form": "10-K"},
                                           {"start": "2023-01-01", "end": "2023-12-31", "val": 101, "filed": "2025-02-10", "form": "10-K"}]}},
            "NetIncomeLoss": {"units": {"USD": [{"start": "2023-01-01", "end": "2023-12-31", "val": 9, "filed": "2024-02-10", "form": "10-K"}]}}},
            "dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": [{"end": "2024-01-31", "val": 3, "filed": "2024-02-10"}]}}}}}
        f = F.us_facts_from_companyfacts(data, sic=7372, exchanges=["Nasdaq"])
        self.assertEqual(f.flow_at("revenue", "2024-06-01")["twelve_months"], 100.0)   # restatement not known yet
        self.assertEqual(f.flow_at("revenue", "2025-03-01")["twelve_months"], 101.0)
        self.assertEqual((f.sector_code, f.exchange), (311, "NAS"))
        self.assertEqual(f.inst_at("shares", "2024-03-01")[1], 3.0)


UNI = """
class U(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2023, 3, 1)
        self.set_end_date(2023, 6, 30)
        self.universe_settings.resolution = Resolution.DAILY
        self.add_universe(self.coarse, self.fine)
        self.changes = None
    def coarse(self, coarse):
        return [c.symbol for c in sorted(coarse, key=lambda c: c.dollar_volume, reverse=True)[:3]]
    def fine(self, fine):
        return [f.symbol for f in sorted(fine, key=lambda f: f.valuation_ratios.pe_ratio)[:1]]
    def on_securities_changed(self, changes):
        for s in changes.added_securities:
            self.set_holdings(s.symbol, 0.9)
            self.debug(f"added {s.symbol} pe {s.fundamentals.valuation_ratios.pe_ratio:.3f}")
"""


class UniverseTest(unittest.TestCase):
    def data(self):
        ids = {f"T{i}.US": bars(400, i) for i in range(1, 6)}
        fx = {f"T{i}.US": facts(ni_q=i * 2.0) for i in range(1, 6)}
        pool = {"US100": [(f"T{i}", f"T{i}.US") for i in range(1, 6)]}
        return ids, fx, pool

    def test_coarse_fine_selection(self):
        ids, fx, pool = self.data()
        res = run(UNI, ids, facts=fx, pools=pool)
        self.assertEqual(res["status"], "completed", res.get("error"))
        added = [l["msg"] for l in res["logs"] if l["msg"].startswith("added")]
        # coarse: the 3 largest dollar volumes are T5, T4, T3 (volume grows with i); fine: lowest PE = most income = T5
        self.assertTrue(added and added[0].startswith("added T5"), added)
        self.assertEqual(res["orders"][0]["symbol"], "T5")
        self.assertTrue(any("survivorship" in n for n in res["notes"]))

    def test_fundamental_selector_and_etf(self):
        ids, fx, pool = self.data()
        src = """
class E(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2023, 3, 1)
        self.set_end_date(2023, 5, 1)
        self.add_universe(self.universe.etf("BOVA11", self.universe_settings, self.pick))
    def pick(self, constituents):
        return [c.symbol for c in sorted(constituents, key=lambda c: c.weight, reverse=True)[:2]]
    def on_securities_changed(self, changes):
        self.debug(" ".join(sorted(str(s.symbol) for s in changes.added_securities)))
"""
        b3 = {"PETR4": bars(400, 7), "VALE3": bars(400, 8), "ITUB4": bars(400, 9), "IBOV.IDX": bars(400, 10)}
        res = run(src, b3, etfs={"IBOV": [("PETR4", 0.1), ("VALE3", 0.12), ("ITUB4", 0.05)]})
        self.assertEqual(res["status"], "completed", res.get("error"))
        self.assertIn("PETR4 VALE3", [l["msg"] for l in res["logs"]])
        self.assertEqual(res["currency"], "BRL")

    def test_sector_weighting(self):
        ids, fx, pool = self.data()
        fx["T1.US"].sector_code = 103
        src = """
class S(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2023, 3, 1)
        self.set_end_date(2023, 5, 1)
        for t in ["T1", "T2", "T3"]:
            self.add_equity(t)
        self.add_alpha(ConstantAlphaModel(InsightType.PRICE, InsightDirection.UP, timedelta(days=30)))
        self.set_portfolio_construction(SectorWeightingPortfolioConstructionModel())
"""
        res = run(src, ids, facts=fx)
        self.assertEqual(res["status"], "completed", res.get("error"))
        w = {k: v[-1] for k, v in res["holdings"].items() if k != "cash"}
        self.assertAlmostEqual(w["T1"], 0.5, delta=0.06)   # its own sector: half the book
        self.assertAlmostEqual(w["T2"], 0.25, delta=0.04)


OPT = """
class C(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2023, 1, 2)
        self.set_end_date(2023, 3, 1)
        self.set_cash(100000)
        self.eq = self.add_equity("PETR4").symbol
        opt = self.add_option("PETR4")
        opt.set_filter(-3, 3, timedelta(0), timedelta(60))
        self.sym = opt.symbol
        self.done = False
    def on_data(self, data):
        if self.done:
            return
        chain = data.option_chains.get(self.sym)
        if not chain:
            return
        calls = [c for c in chain if c.right == OptionRight.CALL]
        if not calls:
            return
        c = min(calls, key=lambda c: abs(c.strike - c.underlying_last_price))
        self.debug(f"pick {c.symbol} K={c.strike} iv={c.implied_volatility:.2f} delta={c.greeks.delta:.2f} src={c.mark_source}")
        self.market_order(c.symbol, 1)
        self.done = True
"""


def flat(n, px, d0=date(2023, 1, 2)):
    out, d = [], d0
    while len(out) < n:
        if d.weekday() < 5:
            out.append((d.isoformat(), px, px + 0.2, px - 0.2, px, 1e6))
        d += timedelta(days=1)
    return out


class OptionsTest(unittest.TestCase):
    def test_chain_order_fee_and_exercise(self):
        data = {"PETR4": flat(60, 30.0), "IBOV.IDX": flat(60, 100.0)}
        series = [{"symbol": f"PETRB{k}", "side": "call", "strike": float(k), "close": max(0.3, 30 - k + 0.5), "bid": None,
                   "ask": None, "volume": 1000, "quote_date": "2023-01-02"} for k in (28, 29, 30, 31, 32)]
        opts = {"expirations": {"PETR4": ["2023-02-17", "2023-03-17"]}, "chains": {("PETR4", "2023-02-17", "2023-01-02"): series},
                "history": {"PETRB29": [{"date": "2023-01-03", "close": 1.40}]}}
        res = run(OPT, data, options=opts)
        self.assertEqual(res["status"], "completed", res.get("error"))
        pick = [l["msg"] for l in res["logs"] if l["msg"].startswith("pick")]
        self.assertTrue(pick and "PETRB30" in pick[0] and "src=market" in pick[0], pick)
        orders = {o["type"]: o for o in res["orders"]}
        mo = orders["Market"]
        self.assertAlmostEqual(mo["fee"], mo["quantity"] * mo["price"] * 100 * 0.00134)
        # 30 strike, spot 30 at expiry: OTM / ATM → worthless (intrinsic 0); position closed
        self.assertIn("Expired", orders)
        self.assertEqual(res["final_holdings"], [])

    def test_itm_call_is_exercised_into_shares(self):
        data = {"PETR4": flat(10, 30.0) + [(d, 35.0, 35.2, 34.8, 35.0, 1e6) for d, *_ in flat(40, 0, date(2023, 1, 16))],
                "IBOV.IDX": flat(60, 100.0)}
        series = [{"symbol": "PETRB30", "side": "call", "strike": 30.0, "close": 0.8, "volume": 1000, "quote_date": "2023-01-02"}]
        opts = {"expirations": {"PETR4": ["2023-02-17"]}, "chains": {("PETR4", "2023-02-17", "2023-01-02"): series}}
        res = run(OPT, data, options=opts)
        self.assertEqual(res["status"], "completed", res.get("error"))
        types = [o["type"] for o in res["orders"]]
        self.assertIn("OptionExercise", types)
        held = {h["symbol"]: h for h in res["final_holdings"]}
        self.assertEqual(held["PETR4"]["quantity"], 100.0)        # 1 contract × 100 shares at the strike
        self.assertAlmostEqual(held["PETR4"]["average_price"], 30.0)

    def test_us_options_refused(self):
        res = run("class X(QCAlgorithm):\n    def initialize(self):\n        self.add_option('GOOG')\n", {"GOOG.US": flat(10, 1.0)})
        self.assertEqual(res["error_kind"], "unsupported")
        self.assertIn("B3", res["error"])


if __name__ == "__main__":
    unittest.main()
