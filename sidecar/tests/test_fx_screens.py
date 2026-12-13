"""FXFC / FXFM / FXIP / FRD / ALLQ / CRPR workers: parsers on captured rows (DTCC 2026-11-24, ECB, Wikipedia, countryeconomy),
curves and parity, implied volatilities, quotes, forecasts and their scores. No network."""

from _isolation import TMP as _TMP  # noqa: F401

import io
import math
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from personalbb_worker import fxcal as C, fxfc as F, fxquotes as Q, fxrates as R, fxratings as RT, fxvol as V
from personalbb_worker.net import SourceError
from personalbb_worker.sources import cboe, etf_options as E, fxfeeds as FF, fxsurveys as S, sdr_fx, sovereign_ratings as SR

FIX = Path(__file__).parent / "fixtures" / "fx"


def fx(name):
    return (FIX / name).read_text("utf-8")


class RepositoryTest(unittest.TestCase):
    def test_numbers_and_tenors(self):
        self.assertEqual(sdr_fx.number("14,631,900"), 14631900)
        self.assertEqual(sdr_fx.number("650,000,000+"), 650000000)
        self.assertIsNone(sdr_fx.number(""))
        self.assertEqual(sdr_fx.tenor_of(92), "3M")
        self.assertEqual(sdr_fx.tenor_of(3653), "10Y")
        self.assertIsNone(sdr_fx.tenor_of(430))

    def test_rates_file(self):
        r = sdr_fx.reduce_rates(io.StringIO(fx("sdr_rates.csv")))
        usd = {u: t for u, t in r["ois"]["USD"].items() if u.startswith("USD-SOFR")}
        one_year = [v["mid"] for t in usd.values() for k, v in t.items() if k == "1Y"]
        self.assertTrue(one_year and all(4.3 < x < 4.8 for x in one_year), one_year)
        self.assertTrue(all(-40 < v["mid"] < 5 for v in r["xccy"].get("EUR", {}).values()))
        self.assertTrue(all(v["mid"] < 0 for v in r["xccy"].get("JPY", {}).values()))  # the sign does not depend on the leg

    def test_late_reports_are_left_out(self):
        self.assertEqual(sdr_fx.reduce_rates(io.StringIO(fx("sdr_rates.csv")), date(2027, 1, 1)), {"ois": {}, "xccy": {}})

    def test_forex_file(self):
        r = sdr_fx.reduce_forex(io.StringIO(fx("sdr_forex.csv")), date(2026, 11, 23))
        ndf = r["ndf"]["USDBRL"]
        self.assertEqual(set(ndf), {"2026-12-02", "2026-12-28", "2027-03-02"})
        x = ndf["2026-12-28"]
        self.assertTrue(5.7 < x["lo"] <= x["mid"] <= x["hi"] < 6.2)
        self.assertEqual(sum(n for _, n in x["hours"].values()), x["n"])
        self.assertTrue(x["last"][0][1] >= x["last"][-1][1])
        self.assertTrue(any({o[1], o[2]} == {"EUR", "USD"} for o in r["options"]))

    def test_missing_columns(self):
        with self.assertRaises(SourceError):
            sdr_fx.reduce_rates(io.StringIO("a,b\n1,2\n"))

    def test_a_day_without_a_file(self):
        with mock.patch.object(sdr_fx.dtcc_sdr.net, "open_stream", side_effect=SourceError("DTCC SDR", "HTTP 403", 403)):
            self.assertIsNone(sdr_fx.eod("FOREX", date(2025, 7, 4)))
        self.assertIsNone(sdr_fx.eod("FOREX", date(2020, 1, 2)))  # before the first file


class VolTest(unittest.TestCase):
    def test_inversion(self):
        p = V.black(1.1, 1.12, 0.0723, 0.5, True)
        self.assertAlmostEqual(V.implied(p, 1.1, 1.12, 0.5, True), 0.0723, 6)
        self.assertIsNone(V.implied(0.0, 1.1, 1.12, 0.5, True))
        self.assertIsNone(V.implied(0.2, 1.3, 1.1, 0.5, True))  # below intrinsic

    def test_normalise(self):
        row = ["2026-11-24T07:27:34Z", "EUR", "USD", 10e6, 11e6, "EUR", "USD", 1.1, 16390.0, "USD", "2026-12-08", "BILT", 0]
        o = V.normalise(row, "EUR", "USD")
        self.assertEqual((o["call"], o["strike"], o["n"]), (True, 1.1, 10e6))
        self.assertIsNone(V.normalise([*row[:12], 1], "EUR", "USD"))            # a package leg
        self.assertIsNone(V.normalise(row, "USD", "JPY"))
        brl = ["2026-11-24T16:28:24Z", "USD", "BRL", 30e6, 174e6, "BRL", "USD", 5.8, 101250.0, "USD", "2026-11-30", "BILT", 0]
        o = V.normalise(brl, "USD", "BRL")
        self.assertFalse(o["call"])                                             # a BRL call is a put on the dollar
        inv = [*row[:7], 1 / 1.1, *row[8:]]
        self.assertAlmostEqual(V.normalise(inv, "EUR", "USD")["strike"], 1.1)   # strike quoted the other way

    def test_trade_vol_from_a_captured_option(self):
        o = {"at": "2026-11-24T09:29:07Z", "expiry": "2026-12-23", "call": False, "strike": 1.0935, "n": 14631900.0, "prem": 114128.82, "prem_ccy": "USD", "base": "EUR"}
        x = V.trade_vol(o, 1.0945, lambda t: 1 + 0.0164 * t, lambda t: 1 / (1 + 0.041 * t))
        self.assertTrue(0.05 < x["vol"] < 0.08, x)
        self.assertTrue(x["otm"])

    def test_summary(self):
        base = {"at": "2026-11-24T10:00:00Z", "expiry": "2026-12-24", "strike": 1, "f": 1, "n": 1e6, "days": 30}
        rows = [{**base, "vol": 0.06 + 0.02 * z * z * 0.1 - 0.004 * z, "x": z * 0.06, "call": z >= 0, "otm": True} for z in (-1.2, -0.7, -0.2, 0.1, 0.6, 1.1)]
        s = V.summarize(rows)[0]
        self.assertEqual((s["tenor"], s["trades"]), ("1M", 6))
        self.assertTrue(5.8 < s["atm"] < 6.3)
        self.assertAlmostEqual(s["rr"], -0.8 * 0.6745, 1)
        self.assertEqual(V.summarize([rows[0]]), [])  # one far strike is not a volatility

    def test_no_smile_from_one_side(self):
        base = {"at": "2026-11-24T10:00:00Z", "expiry": "2026-12-24", "strike": 1, "f": 1, "n": 1e6, "days": 30, "call": True, "otm": True}
        s = V.summarize([{**base, "vol": 0.06 + i * 1e-4, "x": 0.004 * i} for i in range(8)])[0]
        self.assertIsNone(s["rr"])

    def test_outlier_maturities(self):
        rows = [{"days": 91, "atm": 5.1, "n": 9}, {"days": 122, "atm": 9.85, "n": 1}, {"days": 183, "atm": 5.3, "n": 5}]
        self.assertEqual([r["days"] for r in V.drop_vol_outliers(rows)], [91, 183])
        rows[1]["n"] = 12
        self.assertEqual(len(V.drop_vol_outliers(rows)), 3)  # twelve trades are not a bad report

    def test_history_vols(self):
        cl = [100 * math.exp(0.01 * (1 if i % 2 else 0)) for i in range(300)]
        self.assertAlmostEqual(V.realized(cl, 252), 100 * 0.01 * math.sqrt(252), 0)
        self.assertIsNone(V.ewma(cl[:40], 0.5))
        self.assertIsNone(V.intraday_vol([], 24, 0))

    def test_etf_chains(self):
        d = {"optionChain": {"result": [{"expirationDates": [1797552000], "quote": {"regularMarketPrice": 101.4, "regularMarketTime": 1795600000},
                                         "options": [{"expirationDate": 1797552000, "calls": [{"strike": 102, "bid": 0.9, "ask": 1.1, "openInterest": 5}], "puts": [{"strike": 100, "bid": 0.8, "ask": 1.0}]}]}]}}
        _, legs, exp = E.parse_yahoo(d)
        self.assertEqual((legs, exp), ([[102.0, "call", 0.9, 1.1, 5.0], [100.0, "put", 0.8, 1.0, 0.0]], "2026-12-18"))
        with self.assertRaises(LookupError):
            E.parse_yahoo({"optionChain": {"result": []}})
        n = {"data": {"lastTrade": "LAST TRADE: $101.465 (AS OF NOV 25, 2026 1:26 PM ET)", "table": {"rows": [{"expiryDate": None, "strike": None}, {"strike": "95.00", "c_Bid": "5.20", "c_Ask": "7.30", "c_Openinterest": "14", "p_Bid": "--", "p_Ask": "1.50",
             "drillDownURL": "/market-activity/etf/fxe/option-chain/call-put-options/fxe---261218c00095000"}]}}}
        p = E.parse_nasdaq(n)
        self.assertEqual((p["spot"], p["date"]), (101.465, "2026-11-25"))
        self.assertEqual(p["expiries"]["2026-12-18"][0], [95.0, "call", 5.2, 7.3, 14.0])
        self.assertEqual(len(E.spread_expiries([1_000_000 + 86400 * i for i in range(1, 400)], 1_000_000)), 8)

    def test_etf_vols_of_a_pair_without_one(self):
        self.assertIsNone(V.etf_vols("USD", "BRL", date.today()))
        self.assertIsNone(V.etf_vols("EUR", "USD", date(2026, 1, 5)))  # the chains have no history


class RatesTest(unittest.TestCase):
    def test_bootstrap(self):
        self.assertEqual(R.bootstrap([(0.5, 4.0)]), [(0.5, 4.0)])
        z = dict(R.bootstrap([(1, 5.0), (2, 5.0), (5, 5.0)]))
        self.assertAlmostEqual(z[5], 5.0, 6)        # a flat par curve is a flat zero curve
        z = dict(R.bootstrap([(1, 4.0), (2, 5.0), (3, 6.0)]))
        self.assertGreater(z[3], 6.0)               # and a steep one has higher zeros

    def test_outliers_and_index(self):
        pts = [[1, 2.9, 9, "d"], [2, 2.35, 3, "d"], [3, 2.98, 9, "d"]]
        self.assertEqual([p[0] for p in R.drop_outliers(pts)], [1, 3])
        day = {"date": "2026-11-24", "ois": {"AUD": {"AUD-BBSW": {t: {"mid": 4.7, "n": 2} for t in ("1Y", "2Y", "3Y")}, "AUD-AONIA-OIS Compound": {"3M": {"mid": 4.86, "n": 1}}}}, "xccy": {}}
        old = {**day, "date": "2026-11-23", "ois": {"AUD": {"AUD-BBSW": {"5Y": {"mid": 4.8, "n": 1}, "1Y": {"mid": 9.9, "n": 1}}}}}
        pts, name = R.ois_points([day, old], "AUD")
        self.assertEqual(name, "AUD-BBSW")          # never mixed with the overnight index
        self.assertEqual({round(p[0]): (p[1], p[3]) for p in pts}, {1: (4.7, "2026-11-24"), 2: (4.7, "2026-11-24"), 3: (4.7, "2026-11-24"), 5: (4.8, "2026-11-23")})

    def test_parity_with_basis(self):
        mk = lambda c, r, basis: {"ccy": c, "families": {"OIS": {"pts": [[0.25, r, r, 1, "d"], [1, r, r, 1, "d"], [5, r, r, 1, "d"]], "source": "s", "index": None, "asof": "d"}}, "basis": basis}  # noqa: E731
        usd, eur = mk("USD", 4.6, []), mk("EUR", 2.9, [[1, -25.0, 1, "d"]])
        self.assertEqual(R.pick_family(eur, usd), "OIS")
        f = R.cip(1.10, eur, usd, 1.0)
        self.assertAlmostEqual(f, 1.10 * 1.046 / (1.029 - 0.0025), 9)
        self.assertIsNone(R.pick_family(eur, {"ccy": "X", "families": {"MM": {"pts": [[0, 1, 1, None, "d"]]}}, "basis": []}))

    def test_contracts(self):
        self.assertEqual(R.third_wednesday(2026, 12), date(2026, 12, 16))
        self.assertEqual([s for s, _ in R.cme_contracts("6E", date(2026, 11, 25), 3)], ["6EZ26.CME", "6EH27.CME", "6EM27.CME"])
        self.assertEqual(R.cme_contracts("6E", date(2026, 12, 15), 1)[0][0], "6EH27.CME")  # too close to delivery

    def test_smooth_and_knots(self):
        rows = [{"date": "2026-12-07", "points": 0.005, "n": 500}, {"date": "2026-12-08", "points": -0.038, "n": 31}, {"date": "2026-12-16", "points": 0.0245, "n": 795}]
        self.assertEqual([r["date"] for r in R.smooth(rows, 5.82)], ["2026-12-07", "2026-12-16"])
        self.assertEqual(R.weighted_median([1, 2, 3], [1, 1, 10]), 3)
        self.assertAlmostEqual(R.forward_at({"knots": [[30, 5.9, "x"], [60, 6.0, "x"]]}, 5.8, 15), 5.85)
        self.assertIsNone(R.forward_at({"knots": [[30, 5.9, "x"]]}, 5.8, 365))

    def test_spikes_and_lookups(self):
        bars = [("2026-01-01", 5.0, 5, 5), ("2026-01-02", 6.0, 6, 6), ("2026-01-05", 5.01, 5, 5), ("2026-01-06", 5.02, 5, 5)]
        self.assertEqual([b[0] for b in R._despike(bars)], ["2026-01-01", "2026-01-05", "2026-01-06"])
        self.assertEqual(R.close_at(bars, "2026-01-03")[0], "2026-01-02")
        self.assertIsNone(R.close_at(bars, "2025-12-31"))
        self.assertEqual(R.spot_at([(100, 1.0), (400, 2.0)], 350), 1.0)
        self.assertIsNone(R.spot_at([(100, 1.0)], 99999, 5400))
        self.assertEqual(R.month_value({"2026-09": 2.5, "2026-10": 2.6}, date(2026, 10, 15)), ("2026-09", 2.5))  # October is not known in October
        with self.assertRaises(ValueError):
            R.check_pair("EURXXX")

    def test_brl_basis(self):
        usd = {"families": {"OIS": {"pts": [[0.25, 4.2, 4.2, 1, "d"], [1, 4.6, 4.6, 1, "d"]]}}}
        fwd = {"date": "2026-11-24", "spot": 5.90, "rows": [{"days": 90, "mid": 5.9950}]}
        b = R.brl_basis(fwd, [[0.25, 12.64, 13.76, None, "d"], [1, 14.2, 14.5, None, "d"]], usd)[0]
        self.assertTrue(-230 < b[1] < -130, b)     # onshore dollars cost about two points over SOFR

    def test_finmark(self):
        t = "DATAFLOW,REF_AREA,FREQ,MEASURE,TIME_PERIOD,OBS_VALUE\nx,JPN,M,IR3TIB,2026-09,1.68127\nx,JPN,M,IRLT,2026-10,\n"
        self.assertEqual(R.parse_finmark(t), {"JPN": {"IR3TIB": {"2026-09": 1.68127}}})


class CalendarTest(unittest.TestCase):
    def test_rules(self):
        self.assertIn(date(2026, 11, 26), C.holidays("USD", 2026))   # Thanksgiving
        self.assertNotIn(date(2026, 4, 3), C.holidays("USD", 2026))  # Good Friday is not a Federal Reserve holiday
        self.assertIn(date(2026, 4, 3), C.holidays("EUR", 2026))
        self.assertIn(date(2026, 12, 28), C.holidays("GBP", 2026))   # 26 December is a Saturday
        self.assertIn(date(2026, 9, 22), C.holidays("JPY", 2026))    # a day between two holidays
        self.assertTrue(C.is_off(date(2026, 11, 28), ("EUR",)))
        self.assertEqual(C.add_business(date(2026, 11, 25), 1, ("EUR", "USD")), date(2026, 11, 27))
        h = C.h_holidays({"ccys": "EUR,KRW"})
        self.assertEqual((h["calendars"], h["missing"]), (["EUR"], ["KRW"]))
        with self.assertRaises(ValueError):
            C.h_holidays({})


class QuotesTest(unittest.TestCase):
    def test_parsers(self):
        tv = {"totalCount": 2, "data": [{"s": "OANDA:EURUSD", "d": ["EURUSD", "OANDA", 1.09831, 1.09846, 1.09839, "x"]}, {"s": "IG:EURUSD", "d": ["EURUSD", "IG", 1.0990, 1.0980, 1.0985, "x"]}]}
        a, b = FF.parse_tv(tv, "EURUSD")
        self.assertEqual((a["name"], a["bid"], a["ask"]), ("OANDA", 1.09831, 1.09846))
        self.assertIsNone(b["bid"])                                               # a crossed quote is not a quote
        sw = [{"topo": {"platform": "AT"}, "spreadProfilePrices": [{"spreadProfile": "standard", "bid": 1.0986, "ask": 1.09879}, {"spreadProfile": "prime", "bid": 1.09863, "ask": 1.09876}], "ts": 1795631092972},
              {"topo": {"platform": "SCM"}, "spreadProfilePrices": [{"spreadProfile": "elite", "bid": 1.09868, "ask": 1.0987}], "ts": 1795631092972}]
        self.assertEqual([x["profile"] for x in FF.parse_swissquote(sw)], ["standard", "prime", "elite"])
        k = FF.parse_kraken({"error": [], "result": {"ZEURZUSD": {"a": ["1.09844", "890", "890.000"], "b": ["1.09842", "70", "70.000"], "c": ["1.09839", "1"], "v": ["3", "4"]}}})
        self.assertEqual((k["bid"], k["ask"], k["ask_size"]), (1.09842, 1.09844, 890.0))
        with self.assertRaises(SourceError):
            FF.parse_kraken({"error": ["EQuery:Unknown asset pair"]})
        self.assertEqual(FF.parse_nbp([{"no": "229/C/NBP/2026", "effectiveDate": "2026-11-25", "rates": [{"code": "EUR", "bid": 4.4113, "ask": 4.5005}]}])["rates"]["EUR"], (4.4113, 4.5005))
        self.assertEqual(FF.parse_h10("observation_date,DEXUSEU\n2026-11-19,1.0981\n2026-11-20,.\n"), [("2026-11-19", 1.0981)])
        self.assertEqual(FF.parse_treasury({"data": [{"record_date": "2026-09-30", "country_currency_desc": "Brazil-Real", "exchange_rate": "5.205"}, {"record_date": "2026-06-30", "country_currency_desc": "Brazil-Real", "exchange_rate": "5.1"}]})["BRL"]["rate"], 5.205)

    def test_composite_leaves_out_forward_cfds(self):
        mk = lambda c, b, a, kind="broker", **kw: {"code": c, "kind": kind, "bid": b, "ask": a, "last": None, **kw}  # noqa: E731
        rows = [mk("FX_IDC", 5.8190, 5.8195), mk("CFD", 5.8571, 5.8612), mk("LOCK", 5.8180, 5.8180), mk("WIDE", 5.79, 5.84), mk("SWQ.x", 5.8189, 5.8196, parent="SWQ"), {"code": "YHOO", "kind": "last", "bid": None, "ask": None, "last": 5.8166}]
        out, comp = Q.mark(rows, 5.8166)
        self.assertEqual({r["code"]: r["flag"] for r in out}, {"FX_IDC": None, "CFD": "away", "LOCK": "locked", "WIDE": "wide", "SWQ.x": None, "YHOO": None})
        self.assertEqual((comp["bid"], comp["ask"], comp["n"]), (5.8190, 5.8195, 1))
        self.assertIsNone(Q.mark(rows[1:2], 5.8166)[1])                           # nothing usable: no composite, no invented spread
        self.assertEqual(Q._flip({"bid": 2.0, "ask": 4.0, "last": 2.5}), {"bid": 0.25, "ask": 0.5, "last": 0.4})


class ForecastTest(unittest.TestCase):
    def test_surveys(self):
        spf = S.parse_spf_round(fx("spf_2026Q3.csv"))
        self.assertEqual(spf["5"]["2026Q3"], 1.14)
        self.assertNotIn("1", spf)                                                # forecaster 1 gave no dollar
        mpd = S.parse_mpd(fx("mpd.csv"))
        self.assertEqual((mpd["S26"]["2027"], mpd["S26"]["2026Q4"]), (1.16, 1.16))
        self.assertEqual(S.mpd_date("S26"), "2026-09-10")
        self.assertEqual(S.mpd_date("W26"), "2026-03-10")
        eo = S.parse_eo("DATAFLOW,REF_AREA,TIME_PERIOD,OBS_VALUE\nOECD.ECO.MAD:DSD_EO@DF_EO(1.5),JPN,2026-Q3,156.83\n")
        self.assertEqual(eo, {"edition": "1.5", "areas": {"JPN": {"2026Q3": 156.83}}})
        x = '<a PUBLICATION_DATE="2026-10-13T02:00:00Z"><Series COUNTRY="BRA" INDICATOR="NGDP"><Obs TIME_PERIOD="2026" OBS_VALUE="13681731174000"/></Series></a>'
        self.assertEqual(S.parse_weo(x)["areas"]["BRA"]["NGDP"]["2026"], 13681731174000.0)
        il = '<m><Series COUNTRY="JPN" INDICATOR="RXF11_REVS" UNIT="USD" FREQUENCY="M"><Obs TIME_PERIOD="2026-M10" OBS_VALUE="1072873079228.263"/></Series></m>'
        self.assertEqual(S.parse_il(il), {"RXF11_REVS": {"2026-10": 1072873079228.263}})
        self.assertEqual(S.excel_day("46021"), "2025-12-30")

    def test_periods(self):
        h = F.horizons(date(2026, 11, 25))
        self.assertEqual([x["label"] for x in h], ["Q4 26", "Q1 27", "Q2 27", "Q3 27", "2027", "2028", "2029", "2030"])
        self.assertEqual(h[0]["end"], "2026-12-31")
        self.assertEqual((F.focus_key("2026Q4"), F.focus_key("2027"), F.shift("2026Q1", -1)), ("12/2026", "2027", "2025Q4"))
        self.assertEqual(F.quarter_end("2026Q2"), date(2026, 6, 30))

    def test_models(self):
        cl = [5.0] * 261 + [5.5]
        self.assertEqual(F.model_value("RW", 5.5, cl, 1, None), 5.5)
        self.assertAlmostEqual(F.model_value("MOM12", 5.5, cl, 1, None), 5.5 * math.sqrt(1.1), 6)
        self.assertAlmostEqual(F.model_value("PPP", 5.5, cl, 3, 2.75), math.sqrt(5.5 * 2.75), 6)  # half way in three years
        self.assertIsNone(F.model_value("PPP", 5.5, cl, 3, None))
        self.assertIsNone(F.model_value("MEAN12", 5.5, cl[:50], 1, None))

    def test_composite(self):
        mk = lambda kind, v: {"kind": kind, "values": v}  # noqa: E731
        vals, n, kind = F.composite([mk("survey", [1.0, None]), mk("survey", [2.0, 5.0]), mk("official", [9.0, None]), mk("model", [100.0, 100.0])], 2)
        self.assertEqual((vals, n, kind), ([2.0, 5.0], [3, 1], "published"))
        vals, n, kind = F.composite([mk("official", [1.0]), mk("model", [3.0])], 1)
        self.assertEqual((vals, kind), ([2.0], "all"))
        self.assertEqual(F.summary([mk("survey", [1.0]), mk("survey", [3.0])], 1), {"median": [2.0], "mean": [2.0], "high": [3.0], "low": [1.0], "n": [2]})

    def test_score(self):
        s = F.score([["2026-01-01", 1.10], ["2026-04-01", 1.10]], 1.10, lambda d: 1.05)
        self.assertEqual((s["score"], s["hit"], s["mape"]), (100.0, 1.0, 0.0))
        s = F.score([["2026-01-01", 1.05], ["2026-04-01", 1.05]], 1.10, lambda d: 1.05)
        self.assertEqual(s["hit"], 0.5)                                           # a forecast equal to the spot has no direction
        s = F.score([["2026-01-01", 1.00], ["2026-04-01", 1.00]], 1.10, lambda d: 1.05)
        self.assertEqual(s["hit"], 0.0)
        self.assertIsNone(F.score([["2026-01-01", 1.0]], 1.1, lambda d: 1.0))     # two forecasts at least

    def test_actuals_by_basis(self):
        bars = [(f"2026-{m:02d}-{d:02d}", float(m), 0, 0) for m in (7, 8, 9) for d in range(1, 29)]
        self.assertEqual(F.actual(bars, "2026Q3", "eop", date(2026, 12, 1)), 9.0)
        self.assertEqual(F.actual(bars, "2026Q3", "avg", date(2026, 12, 1)), 8.0)
        self.assertEqual(F.actual(bars, "2026Q3", "month", date(2026, 12, 1)), 9.0)
        self.assertIsNone(F.actual(bars, "2026Q3", "eop", date(2026, 8, 1)))       # not over yet

    def test_focus_lookup_and_consensus(self):
        rows = [["2026-10-01", 5.4], ["2026-11-19", 5.5]]
        self.assertEqual(F.last_before(rows, "2026-11-25"), rows[1])
        self.assertEqual(F.last_before(rows, "2026-10-05"), rows[0])
        self.assertIsNone(F.last_before(rows, "2027-06-01"))                       # too old to be a current forecast
        v = {"A": {"kind": "survey", "points": [["2026-01-10", 1.0], ["2026-04-10", 1.2]]}, "M": {"kind": "model", "points": [["2026-01-10", 9.0]]}}
        c = F.consensus_points(v, date(2026, 6, 30), 6)
        self.assertEqual(c[0], ["2026-01-31", 1.0])
        self.assertEqual(c[-1], ["2026-05-31", 1.2])

    def test_contributors_are_only_real_sources(self):
        bars = [(f"{y}-{m:02d}-15", 5.0, 5, 5) for y in (2024, 2025, 2026) for m in range(1, 12)] * 8
        fail = mock.Mock(side_effect=SourceError("x", "offline"))
        with mock.patch.multiple(F, spf_rounds=fail, mpd_exercises=fail, eo_latest=fail, weo_latest=fail, focus_series=fail, top5_series=fail,
                                 bank_issues=fail):
            errors = {}
            cs = F.contributors("USD", "BRL", date(2026, 11, 25), F.horizons(date(2026, 11, 25)), sorted(bars), errors)
        self.assertEqual({c["kind"] for c in cs}, {"model"})                       # nothing stands in for a source that failed
        self.assertIn("BCB Focus", errors)


class RatingsTest(unittest.TestCase):
    def test_wikipedia(self):
        t = SR.parse_wiki(fx("ratings.wikitext"))
        self.assertEqual({k: t["SP"]["Brazil"][k] for k in ("rating", "outlook", "date")}, {"rating": "BB", "outlook": "Stable", "date": "2023-12-19"})
        self.assertEqual(t["MOODYS"]["Brazil"]["rating"], "Ba1")
        self.assertTrue(t["FITCH"]["Brazil"]["ref"].startswith("https://www.fitchratings.com/"))
        self.assertEqual(t["FITCH"]["European Union"]["rating"], "AAA")
        with self.assertRaises(SourceError):
            SR.parse_wiki("\n==Standard & Poor's==\nempty")

    def test_history(self):
        h = SR.parse_ce(fx("countryeconomy_brazil.html"))
        self.assertEqual(h["MOODYS"][0], {"date": "2025-05-30", "rating": "Ba1", "outlook": "Stable"})
        self.assertTrue(len(h["MOODYS"]) > 25 and "SP" in h)

    def test_the_newer_source_wins_and_is_named(self):
        row = {"agency": "Moody's", "key": "MOODYS", "rating": "Ba1", "outlook": "Positive", "date": "2024-10-07", "ref": "u", "source": "Wikipedia"}
        n = RT.newer(row, [{"date": "2025-05-30", "rating": "Ba1", "outlook": "Stable"}])
        self.assertEqual((n["outlook"], n["date"], n["source"]), ("Stable", "2025-05-30", "countryeconomy.com"))
        self.assertEqual(RT.newer(row, [{"date": "2020-01-01", "rating": "Ba2", "outlook": None}]), row)

    def test_dates(self):
        self.assertEqual(SR.parse_date("{{date|25.05.2025|DMY}}"), "2025-05-25")
        self.assertEqual(SR.parse_date("7 October 2024"), "2024-10-07")
        self.assertIsNone(SR.parse_date("n/a"))


class CboeBlockedTest(unittest.TestCase):
    def test_a_block_is_not_a_missing_chain(self):
        blocked = SourceError("Cboe", "HTTP 403", 403)
        cboe._probe.update(at=0.0, blocked=False)
        with mock.patch.object(cboe.config, "MODE", "live"), mock.patch.object(cboe, "cached_file", side_effect=blocked), mock.patch.object(cboe, "get_bytes", side_effect=blocked):
            with self.assertRaises(SourceError):
                cboe.raw_chain("SPY")
        cboe._probe.update(at=0.0, blocked=False)
        with mock.patch.object(cboe.config, "MODE", "live"), mock.patch.object(cboe, "cached_file", side_effect=blocked), mock.patch.object(cboe, "get_bytes", return_value=b"{}"):
            with self.assertRaises(LookupError):
                cboe.raw_chain("ZZZZ")
        cboe._probe.update(at=0.0, blocked=False)


if __name__ == "__main__":
    unittest.main()
