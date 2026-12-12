"""CHART fields: catalogue per kind of security, 12-month statements point in time (CVM, SEC), Yahoo timeseries, estimates
(rollover, blend, implied forward), target history, index P/E, EIA public pages, events — on small captured answers."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from personalbb_worker import chartfields as cf

FIX = Path(__file__).parent / "fixtures" / "chart"


def _load(name):
    return json.loads((FIX / name).read_text("utf-8"))


class CatalogueTest(unittest.TestCase):
    def test_kinds(self):
        for raw, kind in (("AAPL.US", "US"), ("SAP.DE", "YF"), ("IBOV.IDX", "INDEX"), ("CDI.IDX", "RATE"), ("USDBRL.FX", "FX"),
                          ("BRENT.CMD", "CMDTY"), ("SGS:432", "SERIES"), ("SGS%3A432", "SERIES"), ("IDX_N225.YF", "INDEX"), ("EURUSD_X.YF", "FX")):
            self.assertEqual(cf.kind_of(raw)[0], kind, raw)

    def test_every_listed_field_is_unique_and_typed(self):
        self.assertEqual(len(cf._F), len(cf.FIELDS))
        for f in cf.FIELDS.values():
            self.assertIn(f["shape"], ("daily", "step", "flow"))
            self.assertIn(f["unit"], ("px", "x", "pct", "money", "qty", "idx", "n"))
            self.assertIn(f["group"], cf.GROUPS)

    def test_no_bid_ask_and_only_what_the_kind_has(self):
        codes = {f["code"] for f in cf.fields_of("AAPL.US")["fields"]}
        self.assertTrue({"PR005", "PE_RATIO", "BE051", "SHORT_INT", "RT114"} <= codes)
        self.assertFalse({"PR002", "PR004", "YL016", "BE052"} & codes)
        rate = {f["code"] for f in cf.fields_of("CDI.IDX")["fields"]}
        self.assertEqual(rate, {"PR005", "CHG_PCT_1D", "RSI_14D"})
        self.assertIn("PE_RATIO", {f["code"] for f in cf.fields_of("IBOV.IDX")["fields"]})
        self.assertNotIn("PE_RATIO", {f["code"] for f in cf.fields_of("IDX_N225.YF")["fields"]})

    def test_unknown_or_client_field_is_refused(self):
        with self.assertRaises(ValueError):
            cf.hist("AAPL.US", {"fld": "NOPE"})
        with self.assertRaises(ValueError):
            cf.hist("AAPL.US", {"fld": "PR006"})
        with self.assertRaises(LookupError):
            cf.hist("CDI.IDX", {"fld": "PE_RATIO"})


def _filing(doc, end, avail, cur, prior=None, versao=1):
    return {"doc": doc, "end": end, "versao": versao, "avail": avail, "cur": cur, "prior": prior}


class CvmTest(unittest.TestCase):
    F = [_filing("DFP", "2024-12-31", "2025-03-20", {"revenue": 100.0, "ni": 10.0, "equity": 50.0, "shares": 10.0}),
         _filing("ITR", "2025-03-31", "2025-05-10", {"revenue": 30.0, "ni": 4.0, "equity": 53.0, "shares": 10.0}, {"revenue": 20.0, "ni": 2.0}),
         _filing("ITR", "2025-06-30", "2025-08-10", {"revenue": 66.0, "ni": 9.0, "equity": 58.0, "shares": None}, {"revenue": 45.0, "ni": 5.0})]

    def test_ttm_is_ytd_plus_year_minus_prior(self):
        self.assertIsNone(cf.ttm_from(self.F, "2025-03-19"))
        self.assertEqual(cf.ttm_from(self.F, "2025-04-30")["ni"], 10.0)
        t = cf.ttm_from(self.F, "2025-05-10")
        self.assertEqual((t["revenue"], t["ni"], t["equity"]), (110.0, 12.0, 53.0))
        self.assertEqual(cf.ttm_from(self.F, "2025-12-31")["ni"], 14.0)

    def test_a_restatement_counts_only_from_its_receipt(self):
        f = [*self.F, _filing("DFP", "2024-12-31", "2025-06-01", {"revenue": 90.0, "ni": 8.0, "equity": 50.0, "shares": 10.0}, versao=2)]
        self.assertEqual(cf.ttm_from(f, "2025-05-31")["ni"], 12.0)
        self.assertEqual(cf.ttm_from(f, "2025-06-01")["ni"], 10.0)

    def test_missing_prior_year_gives_none_not_a_partial_sum(self):
        f = [_filing("ITR", "2025-03-31", "2025-05-10", {"revenue": 30.0, "ni": 4.0}, {"revenue": 20.0, "ni": 2.0})]
        self.assertIsNone(cf.ttm_from(f, "2025-06-01")["ni"])

    def test_snapshots_restate_shares_by_later_events_and_keep_the_last_count(self):
        s = cf.snaps_of_filings(self.F, [("2025-07-15", 2.0)])
        self.assertEqual([x["avail"] for x in s], ["2025-03-20", "2025-05-10", "2025-08-10"])
        self.assertEqual([x["shares"] for x in s], [20.0, 20.0, 20.0])   # 10 filed before a 2:1 split = 20 today; kept after
        self.assertAlmostEqual(s[-1]["eps"], 14 / 20)

    def test_blank_parent_split_uses_the_total(self):
        dre = {"3.11": (1281.5, "Lucro/Prejuízo Consolidado do Período"), "3.11.01": (0.0, "Atribuído a Sócios da Empresa Controladora"),
               "3.11.02": (0.0, "Atribuído a Sócios Não Controladores")}
        self.assertEqual(cf.parent_income(dre, {"ni": 0.0, "ni_total": 1281.5}), 1281.5)
        dre["3.11.02"] = (1281.5, "Atribuído a Sócios Não Controladores")          # really all of the minorities
        self.assertEqual(cf.parent_income(dre, {"ni": 0.0, "ni_total": 1281.5}), 0.0)
        self.assertEqual(cf.parent_income({}, {"ni": 5.0, "ni_total": 6.0}), 5.0)

    def test_share_counts_in_thousands(self):
        mk = lambda n, how, eq=1e9: {"cur": {"shares": n, "equity": eq}, "how": how}  # noqa: E731
        f = [mk(344_000.0, (1000.0, "scaled")), mk(345_000.0, (1.0, None)), mk(344_500_000.0, (1.0, "ok")), mk(None, None)]
        cf.scale_shares(f)
        self.assertEqual([x["cur"]["shares"] for x in f], [344e6, 345e6, 344.5e6, None])
        g = [mk(344_000.0, (1.0, None), 7.6e9), mk(4.2e9, (1.0, None), 2e11)]   # nothing to compare with: book per share
        cf.scale_shares(g)
        self.assertEqual([x["cur"]["shares"] for x in g], [344e6, 4.2e9])

    def test_daily_ratio_uses_what_was_known_the_day_before(self):
        s = cf.snaps_of_filings(self.F, [])
        bars = [("2025-05-09", 12.0), ("2025-05-10", 12.0), ("2025-05-11", 12.0)]
        pe = cf.ratio_points("PE_RATIO", s, bars, lambda d: 1.0)
        self.assertEqual([round(v, 6) for _, v in pe], [12.0, 12.0, 10.0])
        self.assertEqual(cf.ratio_points("TRAIL_12M_EPS", s, [], lambda d: 2.0)[0], ("2025-03-20", 2.0))
        unit = cf.ratio_points("PE_RATIO", s, [("2025-05-09", 36.0)], lambda d: 1.0, 3.0)
        self.assertAlmostEqual(unit[0][1], 12.0)  # a unit of three shares

    def test_a_loss_has_no_pe_but_has_a_yield(self):
        s = [{"avail": "2025-01-01", "eps": -2.0, "shares": 1.0}]
        self.assertEqual(cf.ratio_points("PE_RATIO", s, [("2025-01-03", 10.0)], lambda d: 1.0), [])
        self.assertEqual(cf.ratio_points("EARN_YLD", s, [("2025-01-03", 10.0)], lambda d: 1.0), [("2025-01-03", -20.0)])


def _fact(start, end, val, filed, form="10-Q"):
    return {"start": start, "end": end, "val": val, "filed": filed, "form": form}


class SecTest(unittest.TestCase):
    FACTS = [_fact("2024-01-01", "2024-03-31", 10, "2024-05-01"), _fact("2024-01-01", "2024-12-31", 50, "2025-02-01", "10-K"),
             _fact("2025-01-01", "2025-03-31", 14, "2025-05-01"), _fact("2024-01-01", "2024-03-31", 10, "2025-05-01")]

    def test_ttm_by_filing_date(self):
        self.assertIsNone(cf.ttm_facts(self.FACTS, "2024-06-01"))
        self.assertEqual(cf.ttm_facts(self.FACTS, "2025-03-01"), (50.0, "2024-12-31"))
        self.assertEqual(cf.ttm_facts(self.FACTS, "2025-05-01"), (54.0, "2025-03-31"))

    def test_four_quarters_when_there_is_no_year_to_date_base(self):
        q = [_fact(s, e, v, f) for s, e, v, f in (("2024-04-01", "2024-06-30", 1, "2024-08-01"), ("2024-07-01", "2024-09-30", 2, "2024-11-01"),
                                                   ("2024-10-01", "2024-12-31", 3, "2025-02-01"), ("2025-01-01", "2025-03-31", 4, "2025-05-01"))]
        self.assertEqual(cf.ttm_facts(q, "2025-06-01"), (10.0, "2025-03-31"))

    def test_snapshots_put_shares_on_todays_basis(self):
        g = {"NetIncomeLoss": {"units": {"USD": self.FACTS}},
             "WeightedAverageNumberOfDilutedSharesOutstanding": {"units": {"shares": [_fact("2024-01-01", "2024-12-31", 100, "2025-02-01", "10-K")]}}}
        s = cf.sec_snaps(g, [("2025-06-10", 4.0)], "2025-01-01")
        self.assertEqual([x["avail"] for x in s], ["2025-02-01", "2025-05-01"])
        self.assertEqual(s[0]["shares"], 400.0)
        self.assertAlmostEqual(s[0]["eps"], 50 / 400)


class YahooTest(unittest.TestCase):
    def test_timeseries_and_snapshots(self):
        ts = cf.parse_timeseries(_load("yahoo_timeseries_AAPL.json"))
        self.assertEqual(ts["trailingDilutedEPS"][-1][:2], ["2026-06-30", 8.72])
        s = cf._carry(cf.yahoo_snaps(ts, {"2026-09-26": "2026-11-02"}))
        last = s[-1]
        self.assertEqual((last["end"], last["avail"], last["assumed"]), ("2026-09-30", "2026-11-02", False))
        self.assertEqual(last["eps"], 8.98)               # the fiscal year's figure: Yahoo's trailing one stops a quarter earlier
        self.assertEqual(last["revenue"], 478834000000.0)
        self.assertEqual(last["currency"], "USD")
        self.assertEqual(s[0]["avail"], "2023-12-14")     # no release date: period end + 75 days (fiscal year)
        self.assertTrue(s[0]["assumed"])

    def test_news_keeps_only_the_symbols_stories(self):
        d = _load("yahoo_news_AAPL.json")
        rows = cf.parse_news(d, "AAPL")
        self.assertTrue(rows and all(r["title"] and r["at"] for r in rows))
        self.assertEqual(cf.parse_news(d, "ZZZZ"), [])

    def test_implied_forward_holds_eps_between_points(self):
        bars = [("2025-01-01", 100.0), ("2025-01-02", 110.0), ("2025-02-01", 120.0), ("2025-03-01", 130.0)]
        out = cf.implied_forward([["2025-01-01", 20.0, None], ["2025-02-01", 30.0, None]], bars, "2025-03-01")
        self.assertEqual([(d, round(v, 6)) for d, v in out], [("2025-01-01", 20.0), ("2025-01-02", 22.0), ("2025-02-01", 30.0)])


class EstimateTest(unittest.TestCase):
    VIEW = {"currency": "USD", "fye_month": 12, "last_fy_end": "2025-12-31",
            "actuals": [{"end": "2025-12-31", "reported": "2026-02-10"}],
            "periods": [{"key": "2026-12-31y", "rel": "0y", "end": "2026-12-31", "label": "FY26", "currency": "USD",
                         "eps": {"points": [{"date": "2026-01-20", "value": 4.0, "kind": "trend"}, {"date": "2026-03-01", "value": 5.0, "kind": "trend"}]}},
                        {"key": "2027-12-31y", "rel": "+1y", "end": "2027-12-31", "label": "FY27", "currency": "USD",
                         "eps": {"points": [{"date": "2026-03-01", "value": 6.0, "kind": "trend"}]}}]}

    def test_rollover_gives_fy2_its_earlier_points(self):
        r = cf.rolling_with_rollover(self.VIEW, {"days": {}}, "eps")
        self.assertEqual([(p["date"], p["value"]) for p in r["FY1"]], [("2026-03-01", 5.0)])
        self.assertEqual([(p["date"], p["value"], p["key"]) for p in r["FY2"]], [("2026-01-20", 4.0, "2026-12-31y"), ("2026-03-01", 6.0, "2027-12-31y")])

    def test_tenors_and_blend(self):
        self.assertEqual([t["key"] for t in cf.tenors_of(self.VIEW, "eps")], ["1FY", "2FY", "2026-12-31Y", "2027-12-31Y", "1BF"])
        bf = cf.est_series(self.VIEW, {"days": {}}, "eps", "1BF", ["2026-03-01", "2026-12-31"])
        self.assertAlmostEqual(bf[1][1]["value"], 6.0)
        self.assertTrue(5.0 < bf[0][1]["value"] < 6.0)
        fixed = cf.est_series(self.VIEW, {"days": {"2026-04-01": {"2026-12-31y": {"rel": "0y", "eps": 5.5}}}}, "eps", "2026-12-31Y")
        self.assertEqual([(d, x["value"]) for d, x in fixed], [("2026-01-20", 4.0), ("2026-03-01", 5.0), ("2026-04-01", 5.5)])
        with self.assertRaises(LookupError):
            cf.est_series(self.VIEW, {"days": {}}, "eps", "2BF")

    def test_forward_ev_ebitda_scales_by_the_sales_ratio(self):
        evx = [("2026-01-01", 6.0), ("2026-02-01", 8.0)]
        ps_ttm = [("2026-01-01", 2.0)]
        ps_fwd = [("2025-12-31", 1.0), ("2026-01-15", 1.6), ("2026-02-10", 1.8), ("2026-02-11", -1.0)]
        out = cf.forward_ev_ebitda(evx, ps_fwd, ps_ttm)
        # before the first 12M value: nothing; then 6 × 1.6 / 2 and 8 × 1.8 / 2; a negative forward P/S: nothing
        self.assertEqual([(d, round(v, 6)) for d, v in out], [("2026-01-15", 4.8), ("2026-02-10", 7.2)])
        self.assertEqual(cf.forward_ev_ebitda([("2026-01-01", -3.0)], ps_fwd, ps_ttm), [])

    def test_forward_pb_retains_the_unpaid_earnings(self):
        pb, pe_fwd = [("2026-01-01", 2.0)], [("2026-01-02", 10.0), ("2026-01-03", 10.0), ("2026-01-04", -5.0)]
        # payout = 5% × 10 = 50%: book grows by EPS/BVPS × 0.5 = (2/10) × 0.5 = 10% -> 2 / 1.1
        out = cf.forward_pb(pb, pe_fwd, [("2026-01-02", 5.0)], [("2026-01-02", 10.0)])
        self.assertAlmostEqual(out[0][1], 2 / 1.1)
        self.assertEqual(len(out), 2)  # the loss day gives no point
        # no dividend yield: the 25% minimum payout -> book grows by 0.2 × 0.75
        self.assertAlmostEqual(cf.forward_pb(pb, pe_fwd[:1], [], [])[0][1], 2 / 1.15)
        # a payout above 100% is capped: book does not shrink
        self.assertAlmostEqual(cf.forward_pb(pb, pe_fwd[:1], [("2026-01-01", 20.0)], [("2026-01-01", 10.0)])[0][1], 2.0)

    def test_the_derived_forward_fields_are_listed_for_equities(self):
        for code in cf.DERIVED_FORWARD:
            self.assertEqual(cf.FIELDS[code]["group"], "est")
            self.assertEqual(cf.FIELDS[code]["kinds"], cf.EQ)

    def test_target_history(self):
        h = [{"date": "2025-01-10", "firm": "A", "target": 100.0}, {"date": "2025-02-01", "firm": "B", "target": 200.0},
             {"date": "2025-03-01", "firm": "A", "target": 140.0}, {"date": "2025-03-02", "firm": "C", "target": None}]
        out = cf.target_history(h, [("2025-02-15", 2.0)], "2026-02-20")
        self.assertEqual(out[:3], [("2025-01-10", 50.0, 1), ("2025-02-01", 75.0, 2), ("2025-03-01", 120.0, 2)])
        self.assertEqual(out[-1], ("2026-02-02", 140.0, 1))   # B's target left the mean after a year
        self.assertEqual(cf.target_history([], [], "2026-01-01"), [])

    def test_harmonic_index_pe(self):
        pe, cov = cf.harmonic_pe([(0.5, 0.10), (0.3, 0.05), (0.2, None)])
        self.assertAlmostEqual(cov, 0.8)
        self.assertAlmostEqual(pe, 1 / ((0.5 * 0.10 + 0.3 * 0.05) / 0.8))
        self.assertEqual(cf.harmonic_pe([(1.0, None)]), (None, 0.0))


class EiaTest(unittest.TestCase):
    def test_weekly_page(self):
        label, unit, obs = cf.parse_dnav((FIX / "eia_ng_weekly.htm").read_text("utf-8"))
        self.assertEqual((label, unit), ("Lower 48 States Natural Gas Working Underground Storage", "Billion Cubic Feet"))
        self.assertEqual(obs[-1], {"date": "2026-11-20", "value": 3858.0})
        self.assertIn({"date": "2026-11-13", "value": 3882.0}, obs)

    def test_daily_page(self):
        _, unit, obs = cf.parse_dnav((FIX / "eia_wti_daily.htm").read_text("utf-8"))
        self.assertEqual(unit, "Dollars per Barrel")
        self.assertEqual([o for o in obs if o["date"] >= "2026-11-23"], [{"date": "2026-11-23", "value": 81.42}, {"date": "2026-11-24", "value": 82.24}])

    def test_series_falls_back_to_the_public_page_without_a_key(self):
        page = (FIX / "eia_ng_weekly.htm").read_bytes()
        with mock.patch.object(cf.net, "get_bytes", return_value=page) as g, mock.patch.object(cf.config, "EIA_API_KEY", ""), \
             mock.patch.object(cf, "_today", return_value=date(2026, 11, 25)):
            d = cf.series_bars("EIA:NGSTORAGE", {"years": "1"})
        self.assertIn("nw2_epg0_swo_r48_bcfw.htm", g.call_args[0][0])
        self.assertEqual((d["freq"], d["bar"], d["security"]["market"], d["bars"][-1]["close"]), ("W", "WEEKLY", "SERIES", 3858.0))

    def test_frequency_guess(self):
        self.assertEqual(cf.guess_freq(["2026-01-01", "2026-02-01", "2026-03-01"]), "M")
        self.assertEqual(cf.guess_freq(["2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08"]), "D")


class EventsTest(unittest.TestCase):
    def test_types_and_kinds(self):
        with self.assertRaises(ValueError):
            cf.events_of("AAPL.US", {"type": "x"})
        self.assertFalse(cf.events_of("CDI.IDX", {"type": "earnings"})["applies"])
        self.assertFalse(cf.events_of("SGS:432", {"type": "filings"})["applies"])

    def test_filings_read_every_year_of_the_range_and_keep_the_moving_kinds(self):
        def fake(cd, y, limit):
            return {"items": [{"delivered": f"{y}-05-02", "category": "Fato Relevante", "type": "", "subject": "x", "link": "l"},
                              {"delivered": f"{y}-05-03", "category": "Valores Mobiliários Negociados e Detidos", "type": "", "subject": "y", "link": "m"}]}
        from personalbb_worker.sources import cvm
        with mock.patch.object(cvm, "filings", side_effect=fake), mock.patch("personalbb_worker.app.resolve", return_value={"cd_cvm": "9512"}), \
             mock.patch.object(cf, "_today", return_value=date(2026, 11, 25)):
            evs, src, notes = cf.filing_events("B3", "PETR4", "2024-01-01", "2026-11-25")
        self.assertEqual([e["date"] for e in evs], ["2024-05-02", "2025-05-02", "2026-05-02"])
        self.assertTrue(all(e["alert"] for e in evs))
        self.assertEqual((src, notes), ("CVM IPE", []))

class ExposureTest(unittest.TestCase):
    def test_what_the_assistant_may_not_ask(self):
        with mock.patch("personalbb_worker.app.resolve", return_value={"cd_cvm": "9512"}):
            self.assertTrue(cf.side_effect_query({"fld": "PE_RATIO"}, "PETR4"))     # nothing loaded in a fresh database
            self.assertFalse(cf.side_effect_query({"fld": "SHORT_INT"}, "PETR4"))
        self.assertFalse(cf.side_effect_query({"fld": "PE_RATIO"}, "AAPL.US"))
        self.assertTrue(cf.personal_query({"fld": "IMPVOL_30D"}, "PETR4"))
        self.assertFalse(cf.personal_query({"fld": "IMPVOL_30D"}, "AAPL.US"))
        self.assertTrue(cf.personal_query({}, "CIX:MINE"))
        self.assertFalse(cf.personal_query({"fld": "PE_RATIO"}, "PETR4"))


if __name__ == "__main__":
    unittest.main()
