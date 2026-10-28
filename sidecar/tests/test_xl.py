from _isolation import TMP as _TMP  # noqa: F401
# XL (Excel BDP/BDH/BDS): field catalogue, security/date/number parsing, resampling, the three routes in text,
# CSV and JSON, #N/A errors and the add-in download. Every data function is mocked (offline).

import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import app, comps, curves, focus, members, stats_api, totalreturn, xl
from personalbb_worker.docviewer import Raw
from personalbb_worker.net import SourceError


def body(r) -> str:
    assert isinstance(r, Raw), r
    return r.body.decode("utf-8")


def _bars(start="2024-01-01", n=70, base=10.0):
    """Weekday bars from start; close rises 0.1 a session, volume 100 a session."""
    out, d, i = [], date.fromisoformat(start), 0
    while len(out) < n:
        if d.weekday() < 5:
            c = round(base + 0.1 * i, 2)
            out.append({"date": d.isoformat(), "open": c - 0.05, "high": c + 0.2, "low": c - 0.3, "close": c,
                        "volume": 100, "adj_close": round(c * 0.9, 4), "source": "brapi", "ingested_at": "2024-04-01T00:00:00Z"})
            i += 1
        d += timedelta(days=1)
    return out


SEC_BR = {"ticker": "PETR4", "name": "PETROBRAS", "currency": "BRL"}


def prices(bars=None, sec=SEC_BR):
    return lambda q, t: {"security": sec, "bars": bars if bars is not None else _bars(), "sources": ["brapi"],
                         "dividends": [], "errors": []}


class FormatTest(unittest.TestCase):
    def test_numbers_are_locale_neutral(self):
        self.assertEqual(xl.fmt_num(38.12), "38.12")
        self.assertEqual(xl.fmt_num(38.12, ","), "38,12")
        self.assertEqual(xl.fmt_num(1e-5), "0.00001")
        self.assertEqual(xl.fmt_num(4.5e11), "450000000000")
        self.assertEqual(xl.fmt_num(1234567.5), "1234567.5")  # no thousands separator
        self.assertEqual(xl.fmt_num(-0.0), "0")
        self.assertEqual(xl.fmt_num(0.1 + 0.2), "0.3")
        self.assertEqual(xl.fmt_num(7), "7")
        self.assertEqual(xl.fmt_num(5.0), "5")
        self.assertEqual(xl.fmt_num(float("nan")), "")

    def test_cells_never_break_rows(self):
        self.assertEqual(xl._cell("a\tb\nc", "."), "a b c")
        self.assertEqual(xl._cell(None, ".", "#N/A sem dado"), "#N/A sem dado")


class ParseTest(unittest.TestCase):
    def test_securities(self):
        self.assertEqual(xl.norm_sec("petr4"), "PETR4")
        self.assertEqual(xl.norm_sec("PETR4 BZ Equity"), "PETR4")
        self.assertEqual(xl.norm_sec("aapl us equity"), "AAPL.US")
        self.assertEqual(xl.norm_sec("AAPL.US"), "AAPL.US")
        self.assertEqual(xl.norm_sec("BTC-USD"), "BTC-USD.CRYPTO")
        self.assertEqual(xl.norm_sec("BTC CRYPTO"), "BTC-USD.CRYPTO")
        self.assertEqual(xl.norm_sec("sgs:432"), "SGS:432")
        self.assertEqual(xl.norm_sec("^BVSP"), "^BVSP")
        for bad in ("", "  ", "PETR4;DROP", "A B C"):
            with self.assertRaises(xl.XLError):
                xl.norm_sec(bad)

    def test_classify(self):
        self.assertEqual(xl.classify("PETR4"), "br")
        self.assertEqual(xl.classify("AAPL.US"), "us")
        self.assertEqual(xl.classify("BTC-USD.CRYPTO"), "cr")
        self.assertEqual(xl.classify("^BVSP"), "idx")
        self.assertEqual(xl.classify("SGS:432"), "ser")
        self.assertEqual(xl.classify("PTAX:USD"), "ser")
        self.assertEqual(xl.classify("FOCUS:IPCA"), "foc")
        with self.assertRaises(xl.XLError):
            xl.classify("XYZ:1")

    def test_dates(self):
        today = date(2026, 10, 28)
        self.assertEqual(xl.parse_date("2024-01-02", today), date(2024, 1, 2))
        self.assertEqual(xl.parse_date("20240102", today), date(2024, 1, 2))
        self.assertEqual(xl.parse_date("45292", today), date(2024, 1, 1))  # Excel serial (cell & concatenation)
        self.assertEqual(xl.parse_date("-1Y", today), date(2025, 10, 28))
        self.assertEqual(xl.parse_date("-6m", today), date(2026, 4, 28))
        self.assertEqual(xl.parse_date("-2W", today), date(2026, 10, 14))
        self.assertEqual(xl.parse_date("-30D", today), date(2026, 9, 28))
        self.assertEqual(xl.parse_date("YTD", today), date(2025, 12, 31))
        self.assertEqual(xl.parse_date("", today), None)
        self.assertEqual(xl._add_months(date(2026, 3, 31), -1), date(2026, 2, 28))
        with self.assertRaises(xl.XLError):
            xl.parse_date("31/12/2024", today)

    def test_fields_and_aliases(self):
        f = xl.parse_fields("last, pe_ratio", "bdp")
        self.assertEqual([x["id"] for x in f], ["PX_LAST", "COMP_PE"])
        with self.assertRaisesRegex(xl.XLError, "desconhecido"):
            xl.parse_fields("NOPE", "bdp")
        with self.assertRaisesRegex(xl.XLError, "BDS"):
            xl.parse_fields("DVD_HIST", "bdp")


class CatalogueTest(unittest.TestCase):
    def test_reuses_flds_ids(self):
        ids = {f["id"]: f for f in xl.catalogue()}
        for fid in ("PX_LAST", "PX_VOLUME", "TOT_RETURN", "DY_12M", "COMP_PE", "COMP_EV_EBITDA", "RAT_M3", "RAT_V2",
                    "DVD_HIST", "INDX_MEMBERS", "FOCUS_TABLE", "DI1_CURVE"):
            self.assertIn(fid, ids)
        self.assertEqual(ids["COMP_PE"]["flds"], "COMP_PE")
        self.assertIn("PE_RATIO", ids["COMP_PE"]["aliases"])
        self.assertEqual(len([i for i in ids if i.startswith("RAT_") and i != "RAT_TABLE"]), 15)

    def test_flds_search_and_json(self):
        out = body(xl.h_flds({"q": "dividendo"}))
        lines = out.split("\n")
        self.assertTrue(lines[0].startswith("id\troutes\tmarkets"))
        self.assertIn("DY_12M", out)
        d = xl.h_flds({"fmt": "json", "q": "pe_ratio"})
        self.assertEqual([i["id"] for i in d["items"]], ["COMP_PE"])
        self.assertTrue(d["base_url"].startswith("http://127.0.0.1:"))
        self.assertGreater(d["total"], 60)
        self.assertTrue(d["unsupported"])


class BdpTest(unittest.TestCase):
    def test_single_value_is_bare_text(self):
        with mock.patch.object(app, "h_prices", prices()):
            r = xl.h_bdp({"sec": "PETR4", "fld": "LAST"})
        self.assertEqual(r.content_type, "text/plain; charset=utf-8")
        self.assertEqual(body(r), "16.9")  # 70th session: 10 + 0.1 × 69

    def test_comma_decimal(self):
        with mock.patch.object(app, "h_prices", prices()):
            self.assertEqual(body(xl.h_bdp({"sec": "PETR4", "fld": "PX_LAST", "dec": ","})), "16,9")

    def test_several_fields_one_tsv_row(self):
        rec = comps._fixture_record(comps._FIX[0])
        with mock.patch.object(app, "h_prices", prices()), mock.patch.object(comps, "h_pro", return_value=rec) as pro:
            out = body(xl.h_bdp({"sec": "PETR4", "fld": "LAST,PE_RATIO,NAME,CRNCY,PX_DATE", "hdr": "1"}))
        head, row = out.split("\n")
        self.assertEqual(head, "PX_LAST\tCOMP_PE\tNAME\tCRNCY\tPX_DATE")
        cells = row.split("\t")
        self.assertEqual(cells[0], "16.9")
        self.assertAlmostEqual(float(cells[1]), 24.5 * 5000 / 16000)  # fixture mcap / net income
        self.assertEqual(cells[2:], ["PETROBRAS", "BRL", "2024-04-05"])
        pro.assert_called_once_with({}, "PETR4")

    def test_price_fields(self):
        bars = _bars()
        with mock.patch.object(app, "h_prices", prices(bars)):
            out = body(xl.h_bdp({"sec": "PETR4", "fld": "PX_OPEN,PX_HIGH,PX_LOW,PX_VOLUME,PX_ADJ,CHG_NET_1D,CHG_PCT_1D,HIGH_52WEEK,LOW_52WEEK"}))
        v = [float(x) for x in out.split("\t")]
        self.assertAlmostEqual(v[0], 16.85)
        self.assertAlmostEqual(v[1], 17.1)
        self.assertAlmostEqual(v[2], 16.6)
        self.assertEqual(v[3], 100)
        self.assertAlmostEqual(v[4], 15.21)
        self.assertAlmostEqual(v[5], 0.1)
        self.assertAlmostEqual(v[6], (16.9 / 16.8 - 1) * 100)
        self.assertAlmostEqual(v[7], 17.1)
        self.assertAlmostEqual(v[8], 9.7)

    def test_errors_are_readable_na_text(self):
        self.assertEqual(body(xl.h_bdp({"sec": "PETR4", "fld": "XYZ"})), "#N/A campo desconhecido: XYZ (veja /api/xl/flds)")
        with mock.patch.object(app, "h_prices", side_effect=SourceError("brapi", "HTTP 429\nslow down")):
            out = body(xl.h_bdp({"sec": "PETR4", "fld": "PX_LAST"}))
        self.assertTrue(out.startswith("#N/A "))
        self.assertNotIn("\n", out)
        with mock.patch.object(app, "h_prices", prices([])):
            self.assertIn("sem preços", body(xl.h_bdp({"sec": "XXXX3", "fld": "PX_LAST"})))
        self.assertIn("não se aplica", body(xl.h_bdp({"sec": "SGS:432", "fld": "PX_OPEN"})))
        self.assertIn("não se aplica a EUA", body(xl.h_bdp({"sec": "AAPL.US", "fld": "COMP_PE"})))

    def test_partial_failure_keeps_other_cells(self):
        with mock.patch.object(app, "h_prices", prices()), \
                mock.patch.object(comps, "h_pro", side_effect=LookupError("PETR4: sem dados na brapi Pro")):
            cells = body(xl.h_bdp({"sec": "PETR4", "fld": "PX_LAST,COMP_PE"})).split("\t")
        self.assertEqual(cells[0], "16.9")
        self.assertEqual(cells[1], "#N/A PETR4: sem dados na brapi Pro")
        with mock.patch.object(app, "h_prices", prices()):
            out = body(xl.h_bdp({"sec": "PETR4", "fld": "LAST,NOPE,DVD_HIST", "hdr": "1"}))
        self.assertEqual(out.split("\n"), ["PX_LAST\tNOPE\tDVD_HIST",
                                           "16.9\t#N/A campo desconhecido: NOPE (veja /api/xl/flds)\t#N/A DVD_HIST não vale em BDP (use BDS)"])

    def test_missing_value_and_json(self):
        rec = comps._fixture_record(comps._FIX[1])  # a peer: no third-party target price
        with mock.patch.object(app, "h_prices", prices()), mock.patch.object(comps, "h_pro", return_value=rec):
            self.assertEqual(body(xl.h_bdp({"sec": "PETR4", "fld": "COMP_TARGET_MEAN"})), "#N/A sem dado")
            d = xl.h_bdp({"sec": "PETR4", "fld": "PX_LAST,COMP_PE", "fmt": "json"})
        self.assertEqual(d["values"]["PX_LAST"], 16.9)
        self.assertEqual(d["kind"], "br")
        with self.assertRaises(LookupError):  # json keeps the normal 400 path
            xl.h_bdp({"sec": "PETR4", "fld": "XYZ", "fmt": "json"})

    def test_macro_series_last_value_skips_future_dates(self):
        s = {"id": "SGS:432", "label": "Selic meta", "unit": "% a.a.",
             "obs": [{"date": "2024-12-11", "value": 12.25}, {"date": "2024-12-12", "value": 12.25},
                     {"date": "2025-01-30", "value": 13.25}, {"date": "2999-01-01", "value": 99.0}]}
        with mock.patch.object(app, "_series", return_value=s) as ser:
            out = body(xl.h_bdp({"sec": "sgs:432", "fld": "VALUE,PX_DATE,NAME,UNIT,CHG_NET_1D"}))
        self.assertEqual(out, "13.25\t2025-01-30\tSelic meta\t% a.a.\t1")
        ser.assert_called_with("SGS:432", 5)

    def test_focus_index_and_total_return(self):
        hist = {"key": "IPCA", "label": ["IPCA (variação %)", "IPCA (% change)"], "unit": "%", "ref": "2027",
                "obs": [{"date": "2026-10-23", "median": 4.34, "mean": 4.38, "sd": 0.43, "min": 3.2, "max": 6.0, "resp": 142},
                        {"date": "2026-10-16", "median": 4.32, "mean": 4.3, "sd": 0.4, "min": 3.1, "max": 6.0, "resp": 137}]}
        with mock.patch.object(focus, "h_history", return_value=hist) as h:
            out = body(xl.h_bdp({"sec": "FOCUS:IPCA", "fld": "PX_LAST,FOCUS_RESP,PX_DATE,NAME", "ref": "2027"}))
        self.assertEqual(out, "4.34\t142\t2026-10-23\tIPCA (variação %) — 2027")
        self.assertEqual(h.call_args[0], ({"ref": "2027", "base": "0"}, "IPCA"))
        with mock.patch.object(stats_api, "closes", return_value=({"2026-10-27": 170000.5, "2026-10-28": 171400.86}, "brapi")):
            self.assertEqual(body(xl.h_bdp({"sec": "^BVSP", "fld": "PX_LAST,PX_DATE"})), "171400.86\t2026-10-28")
        res = {"metrics": {"tr": 0.25, "pr": 0.2, "div_contrib": 0.05, "tr_ann": None, "vol": 0.3, "max_drawdown": -0.12,
                           "dy_12m": 0.07}}
        with mock.patch.object(totalreturn, "record", return_value={}) as rec, \
                mock.patch.object(totalreturn, "analyse", return_value=res) as an:
            out = body(xl.h_bdp({"sec": "PETR4", "fld": "TOT_RETURN,DVD_CONTRIB,MAX_DRAWDOWN,DY_12M,TOT_RETURN_ANN", "period": "ytd"}))
        self.assertEqual(out, "0.25\t0.05\t-0.12\t0.07\t#N/A sem dado")
        rec.assert_called_once_with("PETR4")
        self.assertEqual(an.call_args[0][1], "YTD")
        self.assertIn("period", body(xl.h_bdp({"sec": "PETR4", "fld": "TOT_RETURN", "period": "7Y"})))

    def test_ratios_latest_period_and_money_in_units(self):
        fin = {"escala": "MIL", "columns": ["DFP|2025-12-31", "DFP|2024-12-31"],
               "rows": [{"code": "m3", "unit": "pct", "label": "Margem líquida", "values": {"DFP|2025-12-31": None, "DFP|2024-12-31": 0.11}},
                        {"code": "d3", "unit": "money", "label": "Dívida líquida", "values": {"DFP|2025-12-31": 5000.0}}]}
        with mock.patch.object(app, "h_fin", return_value=fin) as h:
            out = body(xl.h_bdp({"sec": "VALE3", "fld": "RAT_M3,RAT_D3,RAT_V2"}))
            self.assertEqual(out, "0.11\t5000000\t#N/A sem dado")
            self.assertEqual(h.call_args[0], ({"stmt": "RAT", "doc": "DFP"}, "VALE3"))
            out = body(xl.h_bds({"sec": "VALE3", "fld": "RAT_TABLE", "doc": "itr"}))
        self.assertEqual(h.call_args[0][0]["doc"], "ITR")
        lines = out.split("\n")
        self.assertEqual(lines[0], "field\tlabel\tlabel_en\tunit\t2025-12-31\t2024-12-31")
        self.assertTrue(lines[2].startswith("RAT_D3\tDívida líquida\t\tmoeda"))
        self.assertTrue(lines[2].endswith("\t5000000\t"))

    def test_fixture_security_end_to_end(self):
        # DEMO3 runs through the real app.h_prices fixture path (no network, no mocks)
        from personalbb_worker import fixtures
        self.assertEqual(body(xl.h_bdp({"sec": "DEMO3", "fld": "PX_LAST"})), xl.fmt_num(fixtures.bars()[-1]["close"]))


class BdhTest(unittest.TestCase):
    def test_weekly_resample_and_window(self):
        with mock.patch.object(app, "h_prices", prices()):
            out = body(xl.h_bdh({"sec": "PETR4", "fld": "PX_LAST,PX_VOLUME,PX_HIGH,PX_OPEN", "start": "2024-01-03",
                                 "end": "2024-01-19", "per": "W"}))
        lines = out.split("\n")
        self.assertEqual(lines[0], "date\tPX_LAST\tPX_VOLUME\tPX_HIGH\tPX_OPEN")
        self.assertEqual(lines[1:], ["2024-01-05\t10.4\t300\t10.6\t10.15",   # Wed–Fri of week 1: volume summed, first open
                                     "2024-01-12\t10.9\t500\t11.1\t10.45",
                                     "2024-01-19\t11.4\t500\t11.6\t10.95"])

    def test_monthly_csv_comma_and_points(self):
        with mock.patch.object(app, "h_prices", prices()):
            r = xl.h_bdh({"sec": "PETR4", "fld": "PX_LAST", "start": "20240101", "end": "2024-12-31", "per": "M",
                          "fmt": "csv", "dec": ",", "points": "2"})
        self.assertEqual(r.content_type, "text/csv; charset=utf-8")
        self.assertEqual(body(r), "date;PX_LAST\n2024-03-29;16,4\n2024-04-05;16,9")

    def test_no_header_and_json(self):
        with mock.patch.object(app, "h_prices", prices()):
            out = body(xl.h_bdh({"sec": "PETR4", "fld": "PX_LAST", "start": "2024-01-01", "end": "2024-01-02", "hdr": "0"}))
            d = xl.h_bdh({"sec": "PETR4", "fld": "PX_LAST", "start": "2024-01-01", "end": "2024-01-02", "fmt": "json"})
        self.assertEqual(out, "2024-01-01\t10\n2024-01-02\t10.1")
        self.assertEqual(d["columns"], ["date", "PX_LAST"])
        self.assertEqual(d["rows"], [["2024-01-01", 10.0], ["2024-01-02", 10.1]])
        self.assertEqual(d["per"], "D")

    def test_series_years_follow_start(self):
        s = {"obs": [{"date": "2010-01-29", "value": 8.75}, {"date": "2024-01-31", "value": 11.75}]}
        with mock.patch.object(app, "_series", return_value=s) as ser:
            out = body(xl.h_bdh({"sec": "SGS:432", "fld": "PX_LAST", "start": "2010-01-01", "end": "2024-12-31"}))
        self.assertEqual(out, "date\tPX_LAST\n2010-01-29\t8.75\n2024-01-31\t11.75")
        years = ser.call_args[0][1]
        self.assertGreaterEqual(years, (date.today().year - 2010))
        self.assertLessEqual(years, xl.MAX_YEARS)

    def test_total_return_index_rebased_to_100(self):
        rec = {"dates": ["2024-01-01", "2024-01-02", "2024-01-03", "2024-01-04"], "closes": [10.0, 11.0, 9.0, 9.9],
               "divs": {2: 1.0}, "splits": {}}
        with mock.patch.object(totalreturn, "record", return_value=rec):
            out = body(xl.h_bdh({"sec": "PETR4", "fld": "TOT_RETURN_INDEX", "start": "2024-01-02", "end": "2024-01-04"}))
        rows = [line.split("\t") for line in out.split("\n")[1:]]
        self.assertEqual([r[0] for r in rows], ["2024-01-02", "2024-01-03", "2024-01-04"])
        self.assertEqual(float(rows[0][1]), 100)
        self.assertAlmostEqual(float(rows[1][1]), 100 * (9 + 1) / 11)
        self.assertAlmostEqual(float(rows[2][1]), 100 * (9 + 1) / 11 * 1.1)

    def test_focus_history(self):
        hist = {"label": ["IPCA", "IPCA"], "unit": "%", "ref": "2026",
                "obs": [{"date": "2026-10-16", "median": 5.219, "resp": 137}, {"date": "2026-10-23", "median": 5.1891, "resp": 142}]}
        with mock.patch.object(focus, "h_history", return_value=hist):
            out = body(xl.h_bdh({"sec": "FOCUS:IPCA", "fld": "PX_LAST,FOCUS_RESP", "start": "2026-10-01", "end": "2026-10-28"}))
        self.assertEqual(out, "date\tPX_LAST\tFOCUS_RESP\n2026-10-16\t5.219\t137\n2026-10-23\t5.1891\t142")

    def test_errors(self):
        self.assertIn("per", body(xl.h_bdh({"sec": "PETR4", "fld": "PX_LAST", "per": "X"})))
        self.assertIn("data inválida", body(xl.h_bdh({"sec": "PETR4", "fld": "PX_LAST", "start": "ontem"})))
        self.assertIn("depois de end", body(xl.h_bdh({"sec": "PETR4", "fld": "PX_LAST", "start": "2025-01-02", "end": "2025-01-01"})))
        self.assertIn("BDP", body(xl.h_bdh({"sec": "PETR4", "fld": "COMP_PE"})))
        with mock.patch.object(app, "h_prices", prices()):
            self.assertTrue(body(xl.h_bdh({"sec": "PETR4", "fld": "PX_LAST", "start": "2030-01-01", "end": "2030-02-01"}))
                            .startswith("#N/A sem dados"))


class BdsTest(unittest.TestCase):
    def test_dividends_b3_ex_date_is_next_session(self):
        items = [{"ex_date": "2025-04-17", "pay_date": "2025-05-20", "approved": "2025-04-01", "rate": 0.5, "label": "JCP"},
                 {"ex_date": "2025-08-21", "pay_date": "", "approved": "", "rate": 0.2, "label": "DIVIDENDO"}]
        with mock.patch.object(app, "h_div", return_value={"items": items, "source": "brapi"}):
            out = body(xl.h_bds({"sec": "PETR4", "fld": "DVD_HIST_ALL"}))
        self.assertEqual(out.split("\n"), [
            "cum_date\tex_date\tpay_date\tapproved\tamount\ttype",
            "2025-08-21\t2025-08-22\t\t\t0.2\tDIVIDENDO",
            "2025-04-17\t2025-04-22\t2025-05-20\t2025-04-01\t0.5\tJCP"])  # Good Friday 18/04 and the weekend skipped

    def test_dividends_us_and_crypto(self):
        with mock.patch.object(app, "h_div", return_value={"items": [{"ex_date": "2026-08-10", "rate": 0.27, "label": "CASH"}]}):
            self.assertEqual(body(xl.h_bds({"sec": "AAPL US", "fld": "DVD_HIST"})).split("\n")[1], "\t2026-08-10\t\t\t0.27\tCASH")
        self.assertIn("não se aplica", body(xl.h_bds({"sec": "BTC-USD", "fld": "DVD_HIST"})))

    def test_index_members(self):
        d = {"index": "IBOV", "date": "2026-10-28", "source": "B3", "rows": [
            {"ticker": "PETR4", "name": "PETROBRAS", "weight": 0.09466, "qty": 4410957710.0, "sector": "Petróleo", "subsector": None,
             "type": "PN N2"}]}
        with mock.patch.object(members, "members", return_value=d) as m:
            out = body(xl.h_bds({"sec": "ibov", "fld": "INDX_MWEIGHT"}))
        m.assert_called_once_with("IBOV")
        self.assertEqual(out, "ticker\tname\tweight\tqty\tsector\tsubsector\ttype\nPETR4\tPETROBRAS\t0.09466\t4410957710\tPetróleo\t\tPN N2")

    def test_focus_table_copom_and_curves(self):
        summ = {"date": "2026-10-23", "years": ["2026", "2027"], "rows": [
            {"key": "IPCA", "label": ["IPCA (variação %)", "IPCA"], "unit": "%", "cells": {
                "2026": {"now": 5.19, "w1": 5.22, "w4": 4.99, "streak": {"dir": -1, "n": 1}, "mean": 5.18, "sd": 0.15, "min": 4.8,
                         "max": 5.75, "resp": 142, "now5": 5.2, "resp5": 107, "date": "2026-10-23"}}}]}
        with mock.patch.object(focus, "h_summary", return_value=summ):
            lines = body(xl.h_bds({"fld": "FOCUS_TABLE"})).split("\n")
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[1].split("\t")[:9], ["IPCA", "IPCA (variação %)", "%", "2026", "5.19", "5.22", "4.99", "-1", "1"])
        with mock.patch.object(focus, "h_copom", return_value={"meetings": [{"meeting": "R8/2026", "median": 13.25, "w4": 13.5}]}) as c:
            self.assertEqual(body(xl.h_bds({"fld": "FOCUS_COPOM", "base": "1"})).split("\n")[1], "R8/2026\t13.25\t13.5\t\t\t\t\t")
        self.assertEqual(c.call_args[0][0], {"base": "1"})
        curve = {"date": "2026-10-27", "td_date": "2026-10-28", "sources": {"DI1": {"source": "brapi"}},
                 "di": [{"symbol": "DI1F27", "expiry": "2027-01-04", "du": 45, "years": 45 / 252, "rate": 13.659, "chg_bp": None,
                         "forward": 13.7175, "date": "2026-10-27"}],
                 "titles": [{"symbol": "LTN-2028", "name": "Tesouro Prefixado", "kind": "LTN", "maturity": "2028-01-01", "du": 296,
                             "years": 296 / 252, "rate": 14.44, "sell_rate": 14.56, "di": 14.381, "spread_bp": 5.9}]}
        with mock.patch.object(curves, "br_curve", return_value=curve):
            di = body(xl.h_bds({"sec": "DI1", "fld": "DI1_CURVE"})).split("\n")
            td = body(xl.h_bds({"fld": "TD_CURVE", "fmt": "csv"})).split("\n")
            dj = xl.h_bds({"fld": "DI1_CURVE", "fmt": "json"})
        self.assertEqual(di[1], "DI1F27\t2027-01-04\t45\t0.1785714286\t13.659\t\t13.7175\t2026-10-27")
        self.assertEqual(td[1], "LTN-2028,Tesouro Prefixado,LTN,2028-01-01,296,1.1746031746,14.44,14.56,14.381,,5.9")
        self.assertEqual(dj["field"], "DI1_CURVE")
        self.assertEqual(dj["count"], 1)

    def test_one_field_only(self):
        self.assertIn("um campo", body(xl.h_bds({"fld": "DI1_CURVE,TD_CURVE"})))


class AddinTest(unittest.TestCase):
    def test_bas_exists_is_ascii_and_has_the_udfs(self):
        raw = xl.ADDIN.read_bytes()
        raw.decode("ascii")  # the VBA editor imports ANSI; keep it ASCII
        src = raw.decode("ascii")
        self.assertTrue(src.startswith('Attribute VB_Name = "PersonalBB"'))
        for name in ("Function PBDP(", "Function PBDH(", "Function PBDS(", "Public Const PBB_PORT As Long = 18100",
                     "MSXML2.ServerXMLHTTP.6.0", "WinHttp.WinHttpRequest.5.1", "setTimeouts"):
            self.assertIn(name, src)

    def test_download_sets_port_and_crlf(self):
        r = xl.h_addin({"port": "18112"})
        self.assertIn("attachment", r.headers["Content-Disposition"])
        text = r.body.decode("ascii")
        self.assertIn("Public Const PBB_PORT As Long = 18112", text)
        self.assertNotIn("\r\r", text)
        self.assertEqual(text.count("\n"), text.count("\r\n"))
        with self.assertRaises(ValueError):
            xl.h_addin({"port": "99999"})

    def test_routes(self):
        import re
        paths = ["/api/xl/bdp", "/api/xl/bdh", "/api/xl/bds", "/api/xl/flds", "/api/xl/addin.bas"]
        for p in paths:
            self.assertTrue(any(re.match(pat, p) for pat, _ in xl.ROUTES_GET), p)
        self.assertEqual(xl.h_bdp.__name__, "h_bdp")  # apidoc introspection sees the real handler


if __name__ == "__main__":
    unittest.main()
