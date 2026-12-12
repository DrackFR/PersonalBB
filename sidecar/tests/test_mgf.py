"""MGF: computed fields by hand, TTM with a missing quarter, fiscal-year alignment, field checks, fixtures. No network."""

import _isolation  # noqa: F401

import unittest

from personalbb_worker import earnmatrix as em
from personalbb_worker import mgf

ENDS = ["2023-03-31", "2023-06-30", "2023-09-30", "2023-12-31", "2024-03-31", "2024-06-30", "2024-09-30", "2024-12-31"]


def quarters(ends=ENDS, **cols):
    return [{"end": e, "v": {k: (v[i], False, f"avail-{e}") for k, v in cols.items() if v[i] is not None}}
            for i, e in enumerate(ends)]


def last(out, field):
    return out[field][-1]["value"]


def run(q, fields, freq, annual=()):
    return mgf.series(q, list(annual), fields, freq, "2000-01-01")


class Computed(unittest.TestCase):
    def test_margins_and_fcf(self):
        q = quarters(revenue=[100] * 8, ebitda=[25] * 8, net_income=[-10] * 8, gross_profit=[40] * 8,
                     cfo=[30] * 8, capex=[12] * 8)
        out = run(q, ["ebitda_margin", "net_margin", "gross_margin", "fcf", "fcf_margin"], "Q")
        self.assertEqual(last(out, "ebitda_margin"), 0.25)
        self.assertEqual(last(out, "net_margin"), -0.10)
        self.assertEqual(last(out, "gross_margin"), 0.40)
        self.assertEqual(last(out, "fcf"), 18)
        self.assertEqual(last(out, "fcf_margin"), 0.18)

    def test_growth_on_a_negative_base_uses_its_size(self):
        q = quarters(net_income=[-100, 1, 1, -100, 50, 1, 1, -150])
        out = run(q, ["ni_growth"], "Q")
        by = {p["period_end"]: p["value"] for p in out["ni_growth"]}
        self.assertEqual(by["2024-03-31"], 1.5)    # -100 -> 50: +150%
        self.assertEqual(by["2024-12-31"], -0.5)   # -100 -> -150: -50%

    def test_growth_from_zero_is_empty(self):
        q = quarters(revenue=[0, 1, 1, 1, 5, 2, 2, 2])
        by = {p["period_end"]: p["value"] for p in run(q, ["revenue_growth"], "Q")["revenue_growth"]}
        self.assertNotIn("2024-03-31", by)
        self.assertEqual(by["2024-06-30"], 1.0)

    def test_ttm_and_a_missing_quarter(self):
        q = quarters(revenue=[1, 2, 3, 4, 5, None, 7, 8])
        by = {p["period_end"]: p["value"] for p in run(q, ["revenue"], "TTM")["revenue"]}
        self.assertEqual(by["2023-12-31"], 10)
        self.assertEqual(by["2024-03-31"], 14)
        self.assertIsNone(by["2024-09-30"])
        self.assertIsNone(by["2024-12-31"])
        annual = [{"end": "2024-12-31", "v": {"revenue": (26, False, "a")}}]  # the filed year fills the year end
        self.assertEqual(last(run(q, ["revenue"], "TTM", annual), "revenue"), 26)

    def test_ttm_needs_consecutive_quarters(self):
        ends = ENDS[:2] + ENDS[3:]  # a quarter with nothing at all
        q = quarters(ends, revenue=[1] * len(ends))
        by = {p["period_end"]: p["value"] for p in run(q, ["revenue"], "TTM")["revenue"]}
        self.assertNotIn("2023-12-31", by)

    def test_roe_uses_average_equity(self):
        q = quarters(net_income=[10] * 8, equity=[100, 100, 100, 200, 200, 200, 200, 300])
        by = {p["period_end"]: p["value"] for p in run(q, ["roe"], "Q")["roe"]}
        self.assertEqual(by["2024-12-31"], 40 / 250)  # equity 200 (end 2023) and 300

    def test_roic_leverage_payout(self):
        q = quarters(ebit=[25] * 8, tax=[5] * 8, pretax=[20] * 8, equity=[300] * 8, net_debt=[100] * 8,
                     ebitda=[50] * 8, net_income=[10] * 8, dividends_paid=[4] * 8)
        out = run(q, ["roic", "net_debt_ebitda", "payout"], "Q")
        self.assertAlmostEqual(last(out, "roic"), 100 * 0.75 / 400)
        self.assertEqual(last(out, "net_debt_ebitda"), 0.5)
        self.assertEqual(last(out, "payout"), 0.4)

    def test_negative_denominators_are_empty(self):
        q = quarters(ebitda=[-5] * 8, net_debt=[10] * 8, net_income=[-1] * 8, dividends_paid=[1] * 8)
        out = run(q, ["net_debt_ebitda", "payout"], "Q")
        self.assertEqual(out, {"net_debt_ebitda": [], "payout": []})

    def test_availability_and_derived_follow_the_inputs(self):
        q = [{"end": "2023-03-31", "v": {"ebitda": (1, True, "2023-05-02"), "revenue": (4, False, "2023-05-01")}}]
        p = run(q, ["ebitda_margin"], "Q")["ebitda_margin"][0]
        self.assertEqual((p["available_at"], p["derived"]), ("2023-05-02", True))


class Alignment(unittest.TestCase):
    def test_slot_is_the_calendar_period_holding_the_middle(self):
        self.assertEqual(mgf.slot("2023-12-30", "Q"), "2023Q4")
        self.assertEqual(mgf.slot("2024-01-31", "Q"), "2023Q4")
        self.assertEqual(mgf.slot("2024-02-29", "Q"), "2024Q1")
        self.assertEqual(mgf.slot("2025-01-31", "A"), "2024")
        self.assertEqual(mgf.slot("2024-06-30", "A"), "2023")
        self.assertEqual(mgf.slot("2024-09-28", "A"), "2024")

    def test_fx_flows_at_average_balances_at_end(self):
        obs = [("2022-12-28", 9.0), ("2023-01-02", 4.0), ("2023-03-30", 6.0)]
        p = [{"end": "2023-03-31", "v": {"revenue": (100, False, None), "equity": (100, False, None)}}]
        v = mgf.convert(p, obs, True, 92)[0]["v"]
        self.assertEqual((v["revenue"][0], v["equity"][0]), (500, 600))


class _Src:
    """A company with quarters filed year to date, as em.build reads them."""

    def __init__(self, fy_end_year=2023):
        self.y = fy_end_year

    def calendar(self):
        return {self.y: {"s0": f"{self.y}-01-01", "ends": [f"{self.y}-03-31", f"{self.y}-06-30", f"{self.y}-09-30",
                                                           f"{self.y}-12-31"]}}

    def avail(self, end):
        return "filed " + end

    def dur(self, fig, start, end):
        if start == f"{self.y}-01-01" and fig in ("SALES", "CAPEX", "CFO"):
            months = int(end[5:7])
            return months * {"SALES": 10, "CAPEX": 1, "CFO": 3}[fig]
        return None

    def inst(self, fig, end):
        return None


class Periods(unittest.TestCase):
    def test_extra_lines_are_quarterised_like_em(self):
        q, a = mgf.periods(_Src(), 5)
        self.assertEqual([p["v"]["capex"][:2] for p in q], [(3, False), (3, True), (3, True), (3, True)])
        self.assertEqual(a[0]["v"]["revenue"][0], 120)

    def test_graph_peers_fail_softly_and_fields_are_checked(self):
        def loader(name, years):
            if name == "BAD":
                raise LookupError("no filings")
            return _Src(), {"ticker": name, "name": name, "currency": "BRL", "source": "t", "fetched_at": None}

        d = mgf.graph("AAA", ["revenue", "fcf"], "A", ["BAD", "BBB"], 10, loader=loader)
        self.assertEqual([c["ticker"] for c in d["companies"]], ["AAA", "BBB"])
        self.assertEqual(d["errors"][0]["ticker"], "BAD")
        self.assertEqual(d["companies"][0]["series"]["fcf"][0]["value"], 24)
        with self.assertRaises(ValueError):
            mgf.graph("AAA", ["nope"], loader=loader)
        with self.assertRaises(ValueError):
            mgf.graph("AAA", freq="M", loader=loader)
        with self.assertRaises(ValueError):
            mgf.graph("AAA", peers=list("BCDEFG"), loader=loader)


class Fixtures(unittest.TestCase):
    def test_demo_company(self):
        d = mgf.h_mgf({"freq": "A", "fields": "revenue,ebit_margin,equity,net_margin"}, "DEMO3")
        s = d["companies"][0]["series"]
        self.assertEqual(s["revenue"][-1]["value"], 125_400_000)
        self.assertAlmostEqual(s["ebit_margin"][-1]["value"], 27_300 / 125_400)
        self.assertEqual(s["equity"][-1]["value"], 170_000_000)
        self.assertEqual(d["meta"]["source"], "FIXTURE")

    def test_every_figure_name_is_known(self):
        self.assertTrue({f for f, _ in mgf._BASE.values()} >= set(em.FIGURES) - {"CFI", "CFF"})


if __name__ == "__main__":
    unittest.main()
