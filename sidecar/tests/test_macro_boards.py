"""PMI, BYFC, ISLM, OECD, BBT, debt history, Japan / euro area flows and the Bank of Russia survey."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import io
import unittest
import zipfile
from datetime import date

from personalbb_worker import bbt, byfc, config, ddishist, islm, oecdboard, pmiboard, wfii
from personalbb_worker.sources import bnm, cbr_survey, portflows


class Fixtures(unittest.TestCase):
    def setUp(self):
        self.mode = config.MODE
        config.MODE = "fixtures"

    def tearDown(self):
        config.MODE = self.mode


def cal_row(day, actual=None, consensus=None, previous=None, title="S&P Global Manufacturing PMI", event="e1"):
    cell = lambda v: {"value": v}
    return {"event_id": event, "country": "BR", "title": title, "date": day, "actual": cell(actual),
            "consensus": cell(consensus), "previous": cell(previous), "revised": cell(None), "preliminary": False}


class Pmi(Fixtures):
    def test_row(self):
        rows = [cal_row("2026-11-03", 49.0, 50.0, 48.0), cal_row("2026-12-01", 51.5, 50.0, 49.0), cal_row("2027-01-04")]
        r = pmiboard.series_row(rows, "2026-12-12")
        self.assertEqual((r["actual"], r["previous"], r["change"], r["surprise"], r["expanding"], r["next_date"]),
                         (51.5, 49.0, 2.5, 1.5, True, "2027-01-04"))
        self.assertEqual(r["publisher"], "S&P Global")
        self.assertIsNone(pmiboard.series_row([cal_row("2026-01-01")], "2026-12-12"))

    def test_board(self):
        d = pmiboard.h_board({})
        self.assertTrue(d["rows"] and d["breadth"])
        self.assertTrue(pmiboard.h_history({"id": d["rows"][0]["id"]})["fixture"])
        with self.assertRaises(ValueError):
            pmiboard.h_history({})


class Byfc(Fixtures):
    def test_periods_and_blocks(self):
        self.assertEqual(byfc.quarter_after("2026Q4", 1), "2026Q3")
        self.assertEqual(byfc.quarter_after("2026Q4", 3), "2027Q1")
        sep = byfc.sep_rate({"years": ["2026", "Longer run"], "variables": [{"name": "Federal funds rate", "median": [3.6, 3.0]}]})
        self.assertEqual(sep, [{"period": "2026", "median": 3.6}, {"period": "LT", "median": 3.0}])
        old = str(date.today().year - 5)
        now = str(date.today().year)
        mpd = byfc.mpd_rates({"latest": "x", "exercises": {"x": {"STN": {old: 1.0, now: 2.0}, "LTN": {now: 3.0}}}})
        self.assertEqual([y["period"] for y in mpd["years"]], [now])
        self.assertEqual(byfc.monthly([("2026-01-02", 1.0), ("2026-01-30", 2.0), ("2026-02-27", None)]), [["2026-01-30", 2.0]])

    def test_route(self):
        d = byfc.h_byfc({})
        self.assertEqual(d["tp_diff_bp"], 0)
        self.assertTrue(d["spf"]["quarters"])


class Islamic(Fixtures):
    def test_bnm_parsing(self):
        rows = bnm.parse_rates({"data": [{"date": "2026-12-02", "overnight": 2.7}, {"date": "2026-12-01", "overnight": 2.8}]})
        self.assertEqual([r["date"] for r in rows], ["2026-12-01", "2026-12-02"])
        self.assertIsNone(rows[0]["1_year"])
        self.assertEqual(bnm.months_back(date(2026, 1, 15), 3), [(2025, 11), (2025, 12), (2026, 1)])
        self.assertEqual(islm.spread_bp([{"date": "d", "overnight": 2.74}], [{"date": "d", "level": 2.75}]), -1.0)

    def test_route(self):
        d = islm.h_islm({})
        self.assertEqual({r["group"] for r in d["rows"]}, {g["id"] for g in d["groups"]})
        self.assertTrue(d["reports"])


class Oecd(Fixtures):
    def test_parse_yoy_and_euro_merge(self):
        text = "MEASURE,REF_AREA,TIME_PERIOD,OBS_VALUE\nLI,BRA,2026-01,99.5\nLI,BRA,2025-12,\nZZ,BRA,2026-01,1\n"
        self.assertEqual(oecdboard.parse(text, "MEASURE", {"cli": "LI"}), {"cli": {"BRA": [["2026-01", 99.5]]}})
        self.assertEqual(oecdboard.yoy_series([["2025-01", 100], ["2026-01", 110]]), [["2026-01", 10.0]])
        data = {"cli": {"EA20": [["2025-12", 1]], "EA21": [["2026-05", 2]]}}
        oecdboard.merge_euro(data)
        self.assertEqual(data["cli"], {"EA20": [["2026-05", 2]]})

    def test_routes(self):
        d = oecdboard.h_board({})
        self.assertTrue(d["rows"] and d["indicators"])
        s = oecdboard.h_series({"area": "bra", "id": "shares"})
        self.assertEqual((s["area"], s["id"]), ("BRA", "shares"))
        with self.assertRaises(ValueError):
            oecdboard.h_series({"area": "BRA", "id": "nope"})


class Bills(Fixtures):
    def test_interpolation(self):
        tenors = [{"weeks": 4, "coupon_eq": 4.0}, {"weeks": 8, "coupon_eq": 4.4}]
        self.assertAlmostEqual(bbt.interpolate(tenors, 42, "coupon_eq"), 4.2)
        self.assertEqual(bbt.interpolate(tenors, 1, "coupon_eq"), 4.0)
        self.assertIsNone(bbt.interpolate([], 10, "coupon_eq"))

    def test_route(self):
        d = bbt.h_bbt({})
        self.assertTrue(d["bills"] and d["results"] and d["upcoming"])
        self.assertEqual(d["total_bn"], round(sum(b["outstanding_bn"] for b in d["bills"]), 1))


class DebtHistory(Fixtures):
    def test_br_rows(self):
        col = "3T26||2026-09-30"
        row = lambda code, v, label="": {"code": code, "label": label, "values": {col: v}}
        bpp = {"columns": [col], "escala": "MIL", "rows": [row("2.01.04", 1000), row("2.02.01", 3000),
                                                          row("2.01.04.02", 400, "Debêntures")]}
        bpp["rows"][2] = row("2.01.04.02.01", 400, "Debêntures")
        got = ddishist.br_rows(bpp, {"rows": [row("1.01.01", 500)]})
        self.assertEqual((got[0]["total"], got[0]["st_share"], got[0]["cash"], got[0]["net_debt"]), (4.0, 25.0, 0.5, 3.5))

    def test_us_rows_restatement_and_interim(self):
        fact = lambda end, val, filed, form="10-K": {"end": end, "val": val, "filed": filed, "form": form}
        name = "LongTermDebtMaturitiesRepaymentsOfPrincipalInNextTwelveMonths"
        facts = {"facts": {"us-gaap": {name: {"units": {"USD": [fact("2025-12-31", 1e9, "2026-02-01"),
                                                                 fact("2025-12-31", 2e9, "2027-02-01"),
                                                                 fact("2026-06-30", 9e9, "2026-08-01", "10-Q")]}}}}}
        got = ddishist.us_rows(facts)
        self.assertEqual([(r["label"], r["y1"], r["complete"]) for r in got], [("FY 2025", 2000.0, False)])

    def test_route_strips_market_suffix(self):
        self.assertEqual(ddishist.h_history({}, "petr4.bz")["market"], "BR")
        self.assertEqual(ddishist.h_history({}, "AAPL.US")["ticker"], "AAPL")


class Flows(Fixtures):
    def test_mof_week_and_ecb(self):
        self.assertEqual(portflows.week_end("2026．11．29〜12．5"), "2026-12-05")
        self.assertEqual(portflows.week_end("2025．12．28〜1．3"), "2026-01-03")
        self.assertIsNone(portflows.week_end("total"))
        text = "ACCOUNTING_ENTRY,INSTR_ASSET,TIME_PERIOD,OBS_VALUE\nA,F5,2026-09,1500\nL,F3,2026-09,\n"
        self.assertEqual(portflows.parse_ecb(text), {"2026-09": {"out_equity": 1.5}})

    def test_rolling_needs_a_full_window(self):
        rows = [{"a": 1.0}, {"a": None}]
        self.assertIsNone(wfii.rolling(rows, ["a"], 2)["a"])
        self.assertIsNone(wfii.rolling(rows, ["a"], 3)["a"])
        self.assertEqual(wfii.rolling([{"a": 1.0}, {"a": 2.0}], ["a"], 2)["a"], 3.0)

    def test_route(self):
        d = wfii.h_global({})
        self.assertEqual(d["japan"]["currency"], "JPY")
        self.assertEqual(len(d["euro"]["rows"]), 24)


def workbook(rows):
    """A minimal .xlsx: strings are shared, numbers are inline values."""
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    strings, body = [], ""
    for n, row in enumerate(rows, 1):
        cells = ""
        for k, v in enumerate(row):
            ref = f"{'ABC'[k]}{n}"
            if isinstance(v, str):
                strings.append(v)
                cells += f'<c r="{ref}" t="s"><v>{len(strings) - 1}</v></c>'
            elif v is not None:
                cells += f'<c r="{ref}"><v>{v}</v></c>'
        body += f"<row r=\"{n}\">{cells}</row>"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/sharedStrings.xml", f"<sst {ns}>" + "".join(f"<si><t>{s}</t></si>" for s in strings) + "</sst>")
        z.writestr("xl/worksheets/sheet1.xml", f"<worksheet {ns}><sheetData>{body}</sheetData></worksheet>")
    return buf.getvalue()


class Survey(unittest.TestCase):
    def test_proxy_assets(self):
        serial = (date(2026, 11, 1) - date(1899, 12, 30)).days
        rows = [["", serial], ["Net foreign assets", 1000], ["Claims on other depository corporations", 2000],
                ["Net claims on general government", -500], ["Claims on other sectors", 100], ["Monetary base", 3000]]
        got = cbr_survey.parse(workbook(rows))
        self.assertEqual(got["assets"], {"2026-10": 2.6})
        self.assertEqual(got["base"], {"2026-10": 3.0})


if __name__ == "__main__":
    unittest.main()
