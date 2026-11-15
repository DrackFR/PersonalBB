"""COTR (cotscreen.cot_list / cot_contract): every contract of the legacy report — nets, the CFTC's weekly change and
its %, long share, categories, labels, '+' codes and nulls (never zeros) for missing fields — no network."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from personalbb_worker import cotscreen as W

NOW = datetime(2026, 11, 6, 22, 0, tzinfo=timezone.utc)  # after the 3 Nov report's Friday release


def passthrough(key, ttl, fetch):
    return fetch(), "2026-11-06T22:00:00Z", False


def row(code, d="2026-11-03", *, name="AUSTRALIAN DOLLAR - CHICAGO MERCANTILE EXCHANGE", short="AUSTRALIAN DOLLAR",
        group="FINANCIAL INSTRUMENTS", sub="CURRENCY", oi=325008, d_oi=-8000, nc=(101100, 229400, 1300),
        c=(190300, 79100), nr=(32300, 15300), d_nc=(-1000, 0), d_c=(0, 3700), d_nr=(4700, 0)):
    r = {W.DATE: f"{d}T00:00:00.000", "cftc_contract_market_code": code, "market_and_exchange_names": name,
         "contract_market_name": short, "commodity_group_name": group, "commodity_subgroup_name": sub,
         "contract_units": "(CONTRACTS OF AUD 100,000)", "open_interest_all": str(oi),
         "change_in_open_interest_all": str(d_oi),
         "noncomm_positions_long_all": str(nc[0]), "noncomm_positions_short_all": str(nc[1]),
         "noncomm_postions_spread_all": str(nc[2]), "comm_positions_long_all": str(c[0]),
         "comm_positions_short_all": str(c[1]), "nonrept_positions_long_all": str(nr[0]),
         "nonrept_positions_short_all": str(nr[1]),
         "change_in_noncomm_long_all": str(d_nc[0]), "change_in_noncomm_short_all": str(d_nc[1]),
         "change_in_comm_long_all": str(d_c[0]), "change_in_comm_short_all": str(d_c[1]),
         "change_in_nonrept_long_all": str(d_nr[0]), "change_in_nonrept_short_all": str(d_nr[1])}
    return r


class ClassTest(unittest.TestCase):
    def test_hand_computed(self):
        r = row("232741")
        spec = W.cot_class(r, "noncomm")
        self.assertEqual(spec["net"], 101100 - 229400)                      # −128 300
        self.assertEqual(spec["spread"], 1300)
        self.assertEqual(spec["chg"], -1000)                                 # Δlong − Δshort
        self.assertAlmostEqual(spec["chg_pct"], round(100 * -1000 / 127300, 2))  # vs |last week's net| = 127 300
        self.assertAlmostEqual(spec["long_share"], round(100 * 101100 / 330500, 2))  # ≈ 30.59 (spreads excluded)
        comm = W.cot_class(r, "comm")
        self.assertEqual(comm["net"], 111200)
        self.assertIsNone(comm["spread"])                                    # legacy commercials have no spread
        self.assertAlmostEqual(comm["chg_pct"], round(100 * -3700 / 114900, 2))

    def test_missing_is_null_not_zero(self):
        r = row("232741")
        del r["noncomm_positions_short_all"], r["change_in_comm_short_all"]
        spec = W.cot_class(r, "noncomm")
        self.assertIsNone(spec["net"])
        self.assertIsNone(spec["long_share"])
        self.assertIsNone(spec["chg_pct"])
        self.assertIsNone(W.cot_class(r, "comm")["chg"])

    def test_change_from_zero_has_no_percent(self):
        r = row("232741", nr=(600, 500), d_nr=(0, 0))      # no change
        self.assertEqual(W.cot_class(r, "nonrept")["chg_pct"], 0.0)
        r = row("232741", nr=(600, 500), d_nr=(100, 0))                   # last week's net was 0
        self.assertIsNone(W.cot_class(r, "nonrept")["chg_pct"])
        self.assertIsNone(W.cot_class(row("232741", nr=(0, 0)), "nonrept")["long_share"])


class CategoryTest(unittest.TestCase):
    def test_mapping(self):
        cases = [("FINANCIAL INSTRUMENTS", "CURRENCY", "FX"), ("FINANCIAL INSTRUMENTS", "CURRENCY(NON-MAJOR)", "FX"),
                 ("NATURAL RESOURCES", "ELECTRICITY AND SOURCES", "ENERGY"), ("NATURAL RESOURCES", "PETROLEUM AND PRODUCTS", "ENERGY"),
                 ("NATURAL RESOURCES", "PRECIOUS METALS", "METALS"), ("NATURAL RESOURCES", "BASE METALS", "METALS"),
                 ("FINANCIAL INSTRUMENTS", "Interest Rates - U.S. Treasury", "RATES"),
                 ("FINANCIAL INSTRUMENTS", "Interest Rates - non U.S. Treasury", "RATES"),
                 ("FINANCIAL INSTRUMENTS", "INTEREST RATE SWAPS", "RATES"), ("AGRICULTURE", "GRAINS", "AGS"),
                 ("AGRICULTURE", "DAIRY PRODUCTS", "AGS"), ("FINANCIAL INSTRUMENTS", "STOCK INDICES", "OTHER"),
                 ("NATURAL RESOURCES", "EMISSIONS", "OTHER"), (None, None, "OTHER")]
        for g, s, want in cases:
            self.assertEqual(W.cot_category(g, s), want, (g, s))


class ListTest(unittest.TestCase):
    def test_list(self):
        rows = [row("232741"),
                row("06439L", name="MISO IN. REAL-TIME OFF-PEAK - NODAL EXCHANGE", short="MISO IN. REAL-TIME OFF-PEAK",
                    group="NATURAL RESOURCES", sub="ELECTRICITY AND SOURCES", oi=900000),
                row("13874+", name="S&P 500 Consolidated - CHICAGO MERCANTILE EXCHANGE", short="S&P 500 Consolidated",
                    sub="STOCK INDICES", oi=2000000),
                row("BAD CODE")]
        seen = []

        def q(rep, **params):
            seen.append(params)
            if params["$select"].startswith("max("):
                return [{"last": "2026-11-03T00:00:00.000"}]
            return rows

        with mock.patch.object(W, "cached", passthrough), mock.patch.object(W, "_query", q):
            d = W.cot_list(NOW)
        self.assertEqual(d["as_of"], "2026-11-03")
        self.assertFalse(d["report"]["stale"])
        self.assertIn("2026-11-03T00:00:00.000", seen[1]["$where"])
        codes = [it["code"] for it in d["items"]]
        self.assertEqual(codes, ["13874+", "232741", "06439L"])               # known first, then by open interest
        aud = d["items"][1]
        self.assertEqual((aud["label"], aud["en"], aud["cat"]), ("AUD/USD", "Australian Dollar", "FX"))
        self.assertEqual((aud["spec"], aud["comm"], aud["retail"]), (-128300, 111200, 17000))
        miso = d["items"][2]
        self.assertEqual((miso["label"], miso["en"], miso["cat"], miso["exchange"]),
                         ("MISO IN. REAL-TIME OFF-PEAK", None, "ENERGY", "NODAL EXCHANGE"))
        counts = {c["key"]: c["count"] for c in d["categories"]}
        self.assertEqual(counts, {"FX": 1, "ENERGY": 1, "METALS": 0, "RATES": 0, "AGS": 0, "OTHER": 1})


class ContractTest(unittest.TestCase):
    def test_contract(self):
        d0 = date(2025, 10, 7)
        rows = [row("232741", (d0 + timedelta(days=7 * i)).isoformat(), nc=(100000 + i, 200000, 0)) for i in range(57)]
        captured = {}

        def q(rep, **params):
            captured.update(params)
            return rows

        with mock.patch.object(W, "cached", passthrough), mock.patch.object(W, "_query", q):
            d = W.cot_contract("232741", NOW)
        self.assertIn("cftc_contract_market_code='232741'", captured["$where"])
        self.assertEqual(len(d["history"]["dates"]), 52)                      # the last 52 weeks only
        self.assertEqual(d["as_of"], rows[-1][W.DATE][:10])
        self.assertEqual(d["history"]["spec"][-1], 100056 - 200000)
        self.assertEqual([c["key"] for c in d["classes"]], ["spec", "comm", "retail"])
        self.assertEqual(d["oi"], 325008)
        self.assertEqual(d["oi_chg"], -8000)
        self.assertAlmostEqual(d["oi_chg_pct"], round(100 * -8000 / 333008, 2))
        self.assertEqual((d["label"], d["cat_en"]), ("AUD/USD", "Currencies"))

    def test_plus_code_and_errors(self):
        with mock.patch.object(W, "cached", passthrough), \
             mock.patch.object(W, "_query", lambda rep, **p: [row("13874+", sub="STOCK INDICES")] if "'13874+'" in p["$where"] else []):
            self.assertEqual(W.cot_contract("13874_", NOW)["code"], "13874+")
            with self.assertRaises(LookupError):
                W.cot_contract("999999", NOW)                               # no reports
        with self.assertRaises(LookupError):
            W.cot_contract("x'or'1", NOW)                                   # never reaches SoQL

    def test_routes_registered(self):
        pats = [p for p, _ in W.ROUTES_GET]
        self.assertIn(r"^/api/cftc/cot$", pats)
        self.assertIn(r"^/api/cftc/cot/([A-Za-z0-9_]{3,8})$", pats)


if __name__ == "__main__":
    unittest.main()
