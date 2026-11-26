"""COMM / CT / CCRV / CFVL: Yahoo and ICE month-contract parsing, curve vertices, past sessions, the swap matrix, the product
catalogue and its classification (no network; the payloads are small cuts of real answers of 2026-11-25)."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import unittest
from datetime import date
from unittest import mock

from personalbb_worker import commcatalog as K
from personalbb_worker import commcurve as C
from personalbb_worker import store
from personalbb_worker.net import SourceError
from personalbb_worker.sources import icefut, yahoofut

TODAY = date(2026, 11, 25)


def _q(sym, last, prev, ts, expiry, oi=1000.0, **kw):
    return {"symbol": sym, "regularMarketPrice": last, "regularMarketPreviousClose": prev, "regularMarketTime": ts,
            "expireIsoDate": f"{expiry}T00:00:00Z", "openInterest": oi, "regularMarketVolume": 10, "currency": "USD", "shortName": sym,
            "gmtOffSetMilliseconds": -18000000, **kw}


TS_25 = 1795630450  # 2026-11-25 14:14 New York
TS_23_OCT = 1792759500
QUOTE = {"quoteResponse": {"result": [
    _q("CLF27.NYM", 83.7, 82.05, TS_25, "2026-12-21", 272346, bid=83.69, ask=83.7, regularMarketOpen=81.68),
    _q("CLG27.NYM", 82.34, 81.07, TS_25, "2027-01-20"),
    _q("CLN28.NYM", 76.13, 76.22, TS_23_OCT, "2028-06-20"),
    {"symbol": "CLV99.NYM"}]}}
# midnight New York timestamps of 2026-11-20, 23, 24, 25
DAYS = [1795150800, 1795410000, 1795496400, 1795582800]
SPARK = {"spark": {"result": [
    {"symbol": s, "response": [{"meta": {"symbol": s, "gmtoffset": -18000, "regularMarketTime": t, "regularMarketPrice": p, "currency": "USD"},
                                "timestamp": DAYS, "indicators": {"quote": [{"close": cl}]}}]}
    for s, t, p, cl in (("CLF27.NYM", TS_25, 83.7, [83.41, 80.17, 82.05, 83.7]), ("CLG27.NYM", TS_25, 82.34, [82.26, 79.07, 81.07, 82.34]),
                        ("CLN28.NYM", TS_23_OCT, 76.13, [69.6, 67.91, 68.68, None]))]}}
ICE = [{"marketId": 6227609, "marketStrip": "Dec26", "endDate": 1798693200000, "lastPrice": 1133.25, "volume": 54911,
        "lastTime": "11/25/2026 06:12 PM GMT", "change": 2.859087814840027},
       {"marketId": 1, "marketStrip": "Q1 27", "lastPrice": 1.0, "volume": 1, "lastTime": "11/25/2026 06:12 PM GMT", "change": 0.0},
       {"marketId": 6540998, "marketStrip": "Jan27", "lastPrice": 1094.0, "volume": 88305, "lastTime": "11/25/2026 12:05 AM GMT", "change": 2.3865231633130555},
       {"marketId": 2, "marketStrip": "Dec30", "lastPrice": None, "volume": 1, "lastTime": None, "change": 0.0}]
ICE_HIST = {"marketId": 6540998, "bars": [["Tue Nov 26 00:00:00 2024", 658.25], ["Mon Nov 23 00:00:00 2026", 1084.75], ["Tue Nov 24 00:00:00 2026", 1068.5]]}


class SourcesTest(unittest.TestCase):
    def test_quotes(self):
        q = yahoofut.parse_quotes(QUOTE)
        self.assertEqual(set(q), {"CLF27.NYM", "CLG27.NYM", "CLN28.NYM"})  # a symbol with no price is not a quote
        f = q["CLF27.NYM"]
        self.assertEqual((f["last"], f["prev"], f["date"], f["expiry"], f["oi"], f["bid"]), (83.7, 82.05, "2026-11-25", "2026-12-21", 272346.0, 83.69))
        self.assertEqual(q["CLN28.NYM"]["date"], "2026-10-23")

    def test_spark_drops_null_closes(self):
        s = yahoofut.parse_spark(SPARK)
        self.assertEqual(s["CLN28.NYM"]["bars"][-1], ("2026-11-24", 68.68))
        self.assertEqual(s["CLF27.NYM"]["bars"][0], ("2026-11-20", 83.41))

    def test_symbols(self):
        self.assertEqual(yahoofut.symbol("CL", "NYM", 2027, 1), "CLF27.NYM")
        self.assertEqual(yahoofut.month_of("HRCX27.CMX"), "2027-11")
        self.assertIsNone(yahoofut.month_of("CL=F"))

    def test_ice(self):
        rows = icefut.parse_strip(ICE)
        self.assertEqual([r["month"] for r in rows], ["2026-12", "2027-01"])  # strips and unpriced contracts are left out
        self.assertAlmostEqual(rows[0]["prev"], 1101.75, places=2)
        self.assertEqual(rows[0]["date"], "2026-11-25")
        self.assertEqual(icefut.parse_time("11/25/2026 12:05 AM GMT").hour, 0)
        self.assertEqual(icefut.parse_time("11/25/2026 06:12 PM GMT").hour, 18)
        self.assertIsNone(icefut.parse_time(None))
        self.assertEqual(icefut.parse_history(ICE_HIST), [("2024-11-26", 658.25), ("2026-11-23", 1084.75), ("2026-11-24", 1068.5)])


class CurveTest(unittest.TestCase):
    def setUp(self):
        conn = store.db()
        conn.execute("DELETE FROM kv WHERE k LIKE 'commcurve:%'")
        conn.commit()
        for target, value in ((C, {"_today": mock.Mock(return_value=TODAY)}),
                              (C.yahoofut, {"quotes": mock.Mock(side_effect=lambda s: yahoofut.parse_quotes(QUOTE)),
                                            "spark": mock.Mock(side_effect=lambda s, r="1y", i="1d": yahoofut.parse_spark(SPARK))}),
                              (C.icefut, {"strip": mock.Mock(side_effect=lambda p, h: icefut.parse_strip(ICE)),
                                          "history": mock.Mock(side_effect=lambda m: icefut.parse_history(ICE_HIST))})):
            p = mock.patch.multiple(target, **value)
            p.start()
            self.addCleanup(p.stop)

    def test_last_or_settlement(self):
        d = C.curve("CL")
        pts = {p["symbol"]: p for p in d["points"]}
        self.assertEqual((pts["CLF27.NYM"]["value"], pts["CLF27.NYM"]["kind"], pts["CLF27.NYM"]["prev"]), (83.7, "last", 82.05))
        # a contract whose last trade is a month old shows its latest settlement, not that trade
        n28 = pts["CLN28.NYM"]
        self.assertEqual((n28["value"], n28["kind"], n28["date"], n28["prev"], n28["volume"]), (68.68, "settle", "2026-11-24", 67.91, None))
        self.assertEqual(d["asOf"], "2026-11-25")
        self.assertEqual(pts["CLF27.NYM"]["sec"], "CLF27.NYM.YF")
        self.assertEqual(d["sec"], "CL_F.YF")

    def test_past_session(self):
        d = C.curve("CL", date(2026, 11, 22))  # a Sunday: the Friday before
        self.assertEqual(d["asOf"], "2026-11-20")
        self.assertEqual([p["value"] for p in d["points"]], [83.41, 82.26, 69.6])
        self.assertTrue(d["only_listed"])

    def test_snapshots_bring_back_expired_contracts(self):
        C.curve("CL")
        kept = json.loads(store.kv_get("commcurve:snap:CL:2026-11-24"))
        self.assertEqual(kept["CLG27.NYM"], 81.07)
        store.kv_set("commcurve:snap:CL:2026-11-20", json.dumps({"CLZ26.NYM": 85.5}))
        d = C.curve("CL", date(2026, 11, 20))
        self.assertEqual(d["points"][0]["symbol"], "CLZ26.NYM")
        self.assertEqual(d["points"][0]["value"], 85.5)

    def test_weekly_bars_are_dated_on_friday(self):
        h = {"dates": ["2025-11-24", "2025-12-01"], "c": {"A": [1.0, 2.0]}}
        session, got = C.closes_at(h, "2025-12-03", weekly=True)
        self.assertEqual((session, got["A"]), ("2025-11-28", ("2025-11-28", 1.0)))

    def test_ice_curve_and_history(self):
        d = C.curve("G")
        self.assertEqual([p["month"] for p in d["points"]], ["2026-12", "2027-01"])
        self.assertTrue(d["points"][0]["expiry_rule"])
        h = C.curve("G", date(2026, 11, 24))
        self.assertEqual(h["asOf"], "2026-11-24")

    def test_ice_refusal_keeps_what_was_fetched(self):
        calls = []

        def hist(mid):
            calls.append(mid)
            if len(calls) > 1:
                raise SourceError("ICE", "HTTP 429", 429)
            return icefut.parse_history(ICE_HIST)
        with mock.patch.object(C.icefut, "history", side_effect=hist):
            d = C.curve("G", date(2026, 11, 24))
        self.assertEqual(len(d["points"]), 1)
        self.assertIn("429", d["errors"][0])

    def test_handler_refuses_unknown_and_bad_dates(self):
        with self.assertRaises(LookupError):
            C.h_curve({}, "JKM")
        with self.assertRaises(ValueError):
            C.h_curve({"date": "2027-01-01"}, "CL")
        with self.assertRaises(ValueError):
            C.h_curve({"date": "soon"}, "CL")

    def test_no_quote_session_falls_back_to_closes(self):
        with mock.patch.object(C.yahoofut, "quotes", side_effect=SourceError("Yahoo Finance", "sessão")):
            d = C.curve("CL")
        self.assertEqual(d["points"][0]["value"], 83.7)
        self.assertTrue(d["errors"])


class B3Test(unittest.TestCase):
    def test_rates_in_percent_and_expired_out(self):
        spec = K.FINANCIAL["DI1"]
        rows = C.b3_rows(spec, [
            {"symbol": "DI1X26", "expiry": "2026-11-03", "date": "2026-11-24", "settle_rate": 0.1365, "high": None, "low": None, "volume": 1},
            {"symbol": "DI1F27", "expiry": "2027-01-04", "date": "2026-11-24", "settle_rate": 0.13684, "high": 0.137, "low": 0.136, "volume": 5}],
            lambda s, d: {"settle_rate": 0.1367, "date": "2026-11-23"})
        self.assertEqual([r["symbol"] for r in rows], ["DI1F27"])
        self.assertAlmostEqual(rows[0]["value"], 13.684)
        self.assertAlmostEqual(rows[0]["prev"], 13.67)


def _p(month, value, expiry, prev=None):
    return {"symbol": month, "month": month, "expiry": expiry, "value": value, "prev": prev}


class SwapTest(unittest.TestCase):
    def test_calendar_month_blends_at_the_roll(self):
        # WTI December 2026: January until its last day (21st), February after it
        pr = C.Pricer(K.ROOTS["CL"], [_p("2027-01", 80.0, "2026-12-21", 79.0), _p("2027-02", 70.0, "2027-01-20", 70.0)])
        days = C._month_days("2026-12")
        a = pr.average(days)
        n = sum(1 for d in days if d.isoformat() <= "2026-12-21")
        self.assertEqual(len(days), 22)  # 23 weekdays without Christmas
        self.assertAlmostEqual(a["value"], (80 * n + 70 * (len(days) - n)) / len(days))
        self.assertEqual(a["main"], "2027-01")

    def test_gas_is_priced_by_its_own_month(self):
        pr = C.Pricer(K.ROOTS["NG"], [_p("2026-12", 3.3, "2026-11-25"), _p("2027-01", 3.7, "2026-12-29")])
        self.assertAlmostEqual(pr.average(C._month_days("2027-01"))["value"], 3.7)
        self.assertIsNone(pr.average(C._month_days("2027-02")))

    def test_holes_stay_empty(self):
        # only June 2028 listed: January is not priced by a contract five months away
        pr = C.Pricer(K.ROOTS["CL"], [_p("2028-06", 69.0, "2028-05-22")])
        self.assertIsNone(pr.average(C._month_days("2028-01")))
        # a past date whose reference contract has expired since is empty too, not the next contract's price
        pr = C.Pricer(K.ROOTS["CL"], [_p("2027-01", 99.5, "2026-12-21")])
        self.assertIsNone(pr.average(C._month_days("2026-11")))

    def test_tenors(self):
        rows = C.tenor_rows(date(2026, 11, 25), "specific", 2, 2, 1)
        self.assertEqual([(r["sec"], r["en"], len(r["months"])) for r in rows], [("M", "Dec-26", 1), ("M", "Jan-27", 1), ("Q", "Q4-26", 1), ("Q", "Q1-27", 3), ("Y", "Cal-27", 12)])
        self.assertTrue(rows[2]["partial"])
        rows = C.tenor_rows(date(2026, 11, 30), "rolling", 2, 1, 1)
        self.assertEqual([r["en"] for r in rows], ["1M", "2M", "1Q", "1Y"])
        self.assertEqual((rows[0]["days"][0], rows[0]["days"][-1]), (date(2026, 12, 1), date(2026, 12, 30)))

    def test_cracks_and_units(self):
        # the terminal's own screen (Jun-24): WTI 81.34, HO 252.55 ¢/gal, gasoil 785.75 $/t → HO-WTI 24.73, HOGO 1.44
        cols = {c[0]: c for c in C.FAMILIES["OIL"]["cols"]}
        cells = {r: {"value": v, "prev": v, "main": r, "legs": []} for r, v in
                 (("CL", 81.34), ("BZ", 85.61), ("HO", 2.5255), ("RB", 2.5139), ("G", 785.75))}
        self.assertAlmostEqual(C.column_value(cols["HO-WTI"], cells, {})["v"], 24.73, places=2)
        self.assertAlmostEqual(C.column_value(cols["RBOB-WTI"], cells, {})["v"], 24.24, places=2)
        self.assertAlmostEqual(C.column_value(cols["RBOB-HO"], cells, {})["v"], -1.16, places=2)
        self.assertAlmostEqual(C.column_value(cols["HOGO"], cells, {})["v"], 1.44, places=1)
        self.assertAlmostEqual(C.column_value(cols["BRENT-WTI"], cells, {})["v"], 4.27, places=2)
        self.assertIsNone(C.column_value(cols["HOGO"], {**cells, "G": None}, {}))

    def test_fx(self):
        fx = {"EURUSD": 1.1, "USDBRL": 5.5}
        self.assertAlmostEqual(C.fx_factor("USX", "BRL", fx), 0.055)
        self.assertAlmostEqual(C.fx_factor("EUR", "USD", fx), 1.1)
        self.assertEqual(C.fx_factor("USD", "DEFAULT", {}), 1.0)
        self.assertEqual(C.fx_factor(None, "EUR", {}), 1.0)  # a ratio has no currency
        self.assertIsNone(C.fx_factor("USD", "EUR", {}))

    def test_insights(self):
        cols = [{"id": "A", "label": "A", "unit": "u"}]
        rows = [{"pt": "x", "en": x, "cells": {"A": {"v": v, "p": p, "main": "m"}}} for x, v, p in (("up", -1.0, -2.0), ("down", 9.0, 10.0), ("same", 5.0, 5.0), ("none", 5.0, None))]
        got = C.insights(cols, rows)
        self.assertEqual([i["en"] for i in got["up"]], ["up"])
        self.assertAlmostEqual(got["up"][0]["pct"], 0.5)  # −2 → −1 is a rise of 50%
        self.assertEqual([i["en"] for i in got["down"]], ["down"])


class CatalogTest(unittest.TestCase):
    def test_roots(self):
        for raw, root in (("WTI", "CL"), ("BRENT.CMD", "BZ"), ("CL=F", "CL"), ("HG_F.YF", "HG"), ("CLF27.NYM.YF", "CL"), ("ttf", "TTF"), ("DI1F27", "DI1"), ("USDBRL.FX", "DOL"), ("CT=F", "CT")):
            self.assertEqual(K.root_of(raw), root, raw)
        self.assertIsNone(K.root_of("JKM"))
        self.assertEqual(len(K._ALIAS), sum(len(s["alias"]) for s in K.CURVES.values()), "an alias is used twice")
        self.assertFalse(set(K._ALIAS) & set(K.CURVES))

    def test_expiry_rules(self):
        self.assertEqual(K.rule_expiry("cl", "2027-01"), "2026-12-21")  # as Yahoo states for CLF27
        self.assertEqual(K.rule_expiry("ng", "2027-01"), "2026-12-29")
        self.assertEqual(K.rule_expiry("cbot", "2027-03"), "2027-03-12")
        self.assertEqual(K.rule_expiry("gasoil", "2026-12"), "2026-12-10")
        self.assertEqual(K.rule_expiry("eua", "2026-12"), "2026-12-28")

    def test_classification(self):
        rows = [("CRUDE DIFF-WCS HOUSTON/WTI 1ST - ICE FUTURES ENERGY DIV", "PETROLEUM AND PRODUCTS", ("CRUDE", "SPREAD", "LOCATION", "US", "ICEE")),
                ("GULF # 6 FUEL OIL CRACK - NEW YORK MERCANTILE EXCHANGE", "PETROLEUM AND PRODUCTS", ("PRODUCTS", "SPREAD", "PRODUCT", "US", "NYMEX")),
                ("AECO FIN BASIS - ICE FUTURES ENERGY DIV", "NATURAL GAS AND PRODUCTS", ("GAS", "SPREAD", "LOCATION", "CAN", "ICEE")),
                ("PROPANE ARGUS CIF ARA MINI - ICE FUTURES ENERGY DIV", "NATURAL GAS AND PRODUCTS", ("NGL", "OUTRIGHT", None, "NWE", "ICEE")),
                ("RGGI V2026 - ICE FUTURES ENERGY DIV", "EMISSIONS", ("CARBON", "OUTRIGHT", None, "US", "ICEE")),
                ("LITHIUM HYDROXIDE - COMMODITY EXCHANGE INC.", "BASE METALS", ("BATTERY", "OUTRIGHT", None, "GL", "COMEX"))]
        for name, sub, want in rows:
            p = K.cftc_product({"cftc_contract_market_code": "1", "market_and_exchange_names": name, "commodity_group_name": "NATURAL RESOURCES",
                                "commodity_subgroup_name": sub, "contract_units": "(CONTRACTS OF 1,000 BARRELS)", "open_interest_all": "10"})
            self.assertEqual((p["cls"], p["type"], p["spread"], p["loc"], p["src"]), want, name)
        self.assertEqual(p["size"], "1,000 barrels")
        self.assertIsNone(K.cftc_product({"cftc_contract_market_code": "1", "market_and_exchange_names": "BITCOIN - CME", "commodity_subgroup_name": "DIGITAL ASSET"}))
        self.assertEqual(K.pretty("PJM.WESTERN HUB_month_off_dap"), "PJM Western Hub Off-Peak Day-Ahead")
        self.assertEqual(K.pretty("USGC HSFO (PLATTS)"), "USGC HSFO (Platts)")

    def test_facets_cover_every_product(self):
        labels = K.facet_labels()
        for s in K.ROOTS.values():
            self.assertIn(s["cls"], labels["cls"])
            self.assertIn(s["ex"], labels["src"])
            self.assertIn(s["loc"], labels["loc"])
        for s in K.SPREAD_SPECS:
            self.assertIn(s[3], labels["cls"])
            self.assertIn(s[4], labels["spread"])
            self.assertIn(s[6], labels["loc"])

    def test_spreads_from_real_legs(self):
        syms, specs = C.spread_symbols(TODAY)
        crack = next(x for x in specs if x[0][0] == "CRACK321")
        self.assertEqual([leg[3] for leg in crack[2]], ["RBF27.NYM", "HOF27.NYM", "CLF27.NYM"])
        brent = next(x for x in specs if x[0][0] == "BRENTWTI")
        self.assertEqual(brent[1], "2027-02")  # January Brent stops trading in November
        self.assertIn("CLG27.NYM", syms)
        q = {"RBF27.NYM": 2.4389, "HOF27.NYM": 3.6718, "CLF27.NYM": 83.5}
        got = C.spread_value("sum", crack[2], lambda r, m, s: {"last": q[s]}, "last")
        self.assertAlmostEqual(got, (2 * 2.4389 + 3.6718) * 14 - 83.5)
        self.assertIsNone(C.spread_value("sum", crack[2], lambda r, m, s: None, "last"))

    def test_products(self):
        q = yahoofut.parse_quotes({"quoteResponse": {"result": [_q("CL=F", 83.5, 82.05, TS_25, "2026-12-21"), _q("TIO=F", 161.91, 160, 1628600000, "2021-08-31"),
                                                               _q("HG=F", 4.0, 4.0, 1628600000, "2021-08-31")]}})
        cot = [{"cftc_contract_market_code": "067651", "market_and_exchange_names": "WTI-PHYSICAL - NEW YORK MERCANTILE EXCHANGE", "commodity_subgroup_name": "PETROLEUM AND PRODUCTS", "open_interest_all": "1869789"},
               {"cftc_contract_market_code": "064391", "market_and_exchange_names": "MID-C DAY-AHEAD PEAK - ICE FUTURES ENERGY DIV", "commodity_subgroup_name": "ELECTRICITY AND SOURCES", "open_interest_all": "0"}]
        items = {p["id"]: p for p in C.build_products(TODAY, q, {"G": icefut.parse_strip(ICE)}, {}, cot, {})}
        self.assertEqual((items["CL"]["last"], items["CL"]["oi"]), (83.5, 1869789))
        self.assertIsNone(items["HG"]["last"])  # a 2021 price is not a quote
        self.assertEqual(items["G"]["last"], 1133.25)
        self.assertNotIn("COT:067651", items)  # the WTI contract is the CL product
        self.assertFalse(items["COT:064391"]["active"])
        self.assertIsNone(items["CRACK321"]["last"])


if __name__ == "__main__":
    unittest.main()
