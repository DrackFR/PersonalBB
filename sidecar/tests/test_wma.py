from _isolation import TMP as _TMP  # noqa: F401  (must come before personalbb_worker)

# WMA routes, dataset loaders and source parsers (wma.py, wma_datasets.py, sources/mospi|statjp|onsuk|census_retail).
# No network: every source call is patched with payloads shaped like the published ones (checked live 2026-12-03).

import json
import random
import threading
import time
import types
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import store, wma
from personalbb_worker import wma_datasets as D
from personalbb_worker import wma_engine as E
from personalbb_worker.net import SourceError
from personalbb_worker.sources import census_retail, mospi, onsuk, statjp


def _clear():
    store.db().execute("DELETE FROM kv WHERE k LIKE 'wma:%'")
    store.db().commit()
    wma._jobs.clear()


def _months(first: str, n: int) -> list[str]:
    return [E.month_add(first, k) for k in range(n)]


# ------------------------------------------------------------------ parsers

class SidraTests(unittest.TestCase):
    def test_parse_sidra_skips_header_and_keeps_missing_as_none(self):
        rows = [{"D2C": "Variável (Código)", "D3C": "Mês (Código)", "D4C": "Geral", "V": "Valor"},
                {"D2C": "63", "D3C": "202610", "D4C": "7169", "V": "0.14"},
                {"D2C": "66", "D3C": "202610", "D4C": "7170", "V": "..."},
                {"D2C": "63", "D3C": "202610", "D4C": "7171", "V": "-"}]
        self.assertEqual(D.parse_sidra(rows), [["63", "202610", "7169", 0.14], ["66", "202610", "7170", None],
                                               ["63", "202610", "7171", None]])
        with self.assertRaises(SourceError):
            D.parse_sidra({"erro": "x"})
        self.assertEqual((D.sidra_month("202610"), D.sidra_quarter("202603")), ("2026-10-01", "2026-07-01"))

    def test_ipca_tree_from_name_prefixes(self):
        cats = [["7169", "Índice geral", 0], ["7170", "1.Alimentação e bebidas", 1], ["7171", "11.Alimentação no domicílio", 2],
                ["7172", "1101.Cereais, leguminosas e oleaginosas", 3], ["7173", "1101002.Arroz", 4],
                ["7445", "2.Habitação", 1]]
        nodes = D.ipca_tree(cats, 7060)
        self.assertEqual([(n["id"], n["parent"]) for n in nodes],
                         [("7169", None), ("7170", "7169"), ("7171", "7170"), ("7172", "7171"), ("7445", "7169")])
        self.assertEqual(nodes[1]["label"], ["Alimentação e bebidas", "Food and beverages"])
        self.assertEqual(nodes[1]["ticker"], "SIDRA:7060/7170")
        with self.assertRaises(SourceError):
            D.ipca_tree([["1", "1.Alimentação", 1]], 7060)

    def test_load_ipca_compounds_monthly_contributions(self):
        meta = {"cats": {"315": [["7169", "Índice geral", 0], ["7170", "1.Alimentação e bebidas", 1],
                                 ["7445", "2.Habitação", 1]]}, "first": "202501", "last": "202602"}
        months = [f"{y}{m:02d}" for y in (2025, 2026) for m in range(1, 13)][:14]

        def values(table, variables, period, cls, codes, ttl):
            a, b = period.split("-")
            rows = []
            for per in months:
                if not a <= per <= b:
                    continue
                for code, mom, w in (("7169", 0.5, 100.0), ("7170", 1.0, 40.0), ("7445", 0.1666667, 60.0)):
                    rows += [["63", per, code, mom], ["66", per, code, w]]
                rows.append(["2265", per, "7169", 6.16778 if per >= "202512" else None])
            return rows, "2026-03-01T00:00:00+00:00", False

        with mock.patch.object(D, "sidra_meta", return_value=meta), mock.patch.object(D, "sidra_values", side_effect=values):
            p = D.load_ipca(D.DATASETS["BR.IPCA"], {})
        self.assertEqual((p["family"], p["root"], p["periods"][0], p["periods"][-1]), ("rates", "7169", "2025-01-01", "2026-02-01"))
        out = E.compute(p, "contribution", "yoy")
        self.assertAlmostEqual(out["values"]["7170"][11] + out["values"]["7445"][11], (1.005 ** 12 - 1) * 100, places=3)
        self.assertAlmostEqual(out["values"]["_resid"][11], 0.0, places=3)
        self.assertEqual(p["source_line"][0], "Calculado pelo PersonalBB com dados do IBGE (SIDRA)")


class MospiTests(unittest.TestCase):
    def test_parse_2012(self):
        d = {"data": [{"year": 2025, "month": "March", "group": "Food and Beverages", "subgroup": "Food and Beverages-Overall",
                       "index": "190.5", "inflation": "2.69", "status": "F"},
                      {"year": 2025, "month": "Smarch", "group": "x", "subgroup": "y", "index": "1"}]}
        self.assertEqual(mospi.parse_2012(d), [["2025-03-01", "Food and Beverages", "Food and Beverages-Overall", 190.5, 2.69, "F"]])
        self.assertEqual(mospi.parse_2012({"msg": "No Data Found"}), [])
        with self.assertRaises(SourceError):
            mospi.parse_2012({"msg": "Limit cannot be greater than 200"})

    def test_parse_2024_keeps_general_and_divisions(self):
        d = {"data": [{"year": 2026, "month": "October", "code": "", "division": "CPI (General)", "group": None, "index": 110.05,
                       "inflation": 6.09},
                      {"year": 2026, "month": "October", "code": "01", "division": "Food and beverages", "group": "",
                       "index": 112.78, "inflation": 8.51},
                      {"year": 2026, "month": "October", "code": "011", "division": "Food", "group": "Cereals", "index": 1}]}
        self.assertEqual(mospi.parse_2024(d), [["2026-10-01", "", "CPI (General)", 110.05, 6.09],
                                               ["2026-10-01", "01", "Food and beverages", 112.78, 8.51]])

    def test_cpi2012_year_reads_every_page(self):
        _clear()
        pages = {1: {"data": [{"year": 2020, "month": "January", "group": "General", "subgroup": "General-Overall", "index": 150}],
                     "meta_data": {"totalPages": 2}},
                 2: {"data": [{"year": 2020, "month": "February", "group": "General", "subgroup": "General-Overall", "index": 151}],
                     "meta_data": {"totalPages": 2}}}
        urls = []

        def get_json(url, source, timeout=None):
            urls.append(url)
            return pages[int(url.split("page=")[1].split("&")[0])]

        with mock.patch.object(mospi, "get_json", side_effect=get_json):
            rows, _, _ = mospi.cpi2012_year(2020)
        self.assertEqual([r[0] for r in rows], ["2020-01-01", "2020-02-01"])
        self.assertTrue(all("limit=200" in u for u in urls))

    def test_in_cpi_simple_and_exact(self):
        _clear()
        rng = random.Random(7)
        groups = [(g[0], g[1], g[4]) for g in D.IN12]
        idx = {gid: [100.0] for gid, _, _ in groups}
        for _ in range(23):
            for gid in idx:
                idx[gid].append(round(idx[gid][-1] * (1 + rng.gauss(0.4, 0.5) / 100), 1))
        per = _months("2024-01-01", 24)
        tot = [sum(w * idx[g][t] for g, _, w in groups) / 100 for t in range(24)]

        def year(y):
            rows = []
            for t, p in enumerate(per):
                if int(p[:4]) != y:
                    continue
                rows.append([p, "General", "General-Overall", round(tot[t], 1), None, "F" if t < 23 else "P"])
                rows += [[p, name, f"{name}-Overall", idx[g][t], None, "F"] for g, name, _ in groups]
            return rows, "2026-01-12T00:00:00+00:00", False

        with mock.patch.object(mospi, "cpi2012_year", side_effect=year):
            p = D.load_in_cpi(D.DATASETS["IN.CPI"], {})
        self.assertEqual(p["default_method"], "simple")
        simple = E.compute(p, "contribution", "yoy")
        g1 = E.pct(idx["1"][23], idx["1"][11])
        self.assertAlmostEqual(simple["values"]["1"][23], 45.86 * g1 / 100, places=6)
        exact = E.compute(p, "contribution", "yoy", "exact")
        self.assertAlmostEqual(exact["values"]["_resid"][23], 0.0, delta=0.1)    # the headline is published rounded
        self.assertIsNone(exact["values"]["1.01"][23])                               # subgroups not served: blank
        self.assertTrue(any("2025-12" in n[1] for n in p["notes"]))                  # provisional month named


class StatJapanTests(unittest.TestCase):
    CSV = ("類・品目,総合,食料,住居\r\n"
           "Group/Item,All items,Food,Housing\r\n"
           "類・品目符号(Group/Item code),0001,0002,0045\r\n"
           "含類総連番(Serial number),001,002,045\r\n"
           "ウエイト(Weight),1000,300,700\r\n"
           "ウエイト１万分比(Weight per 10000),10000,3000,7000\r\n"
           "202501,100.000,100.000,100.000\r\n"
           "202502,101.000,102.000,100.571\r\n")

    def test_parse_cp932(self):
        d = statjp.parse(self.CSV.encode("cp932"), ["0001", "0002", "0045", "9999"])
        self.assertEqual(d["names"]["0002"], "Food")
        self.assertEqual(d["weights"], {"0001": 1000.0, "0002": 300.0, "0045": 700.0})
        self.assertEqual(d["rows"]["2025-02-01"]["0002"], 102.0)
        with self.assertRaises(SourceError):
            statjp.parse("a,b\r\n1,2\r\n".encode("cp932"), ["0001"])

    def test_jp_splice_switches_base(self):
        n20, n25 = 72, 22
        per20 = _months("2020-01-01", n20)
        per25 = _months("2025-01-01", n25)
        codes = ["0001"] + [g[0] for g in D.JP_GROUPS]

        def mk(per, base_w):
            rows = {p: {c: 100.0 + t * (0.1 if c == "0002" else 0.05) for c in codes} for t, p in enumerate(per)}
            for p in rows:
                rows[p]["0001"] = sum(base_w[c] * rows[p][c] for c in codes[1:]) / sum(base_w.values())
            return {"names": {}, "weights": {c: base_w.get(c, sum(base_w.values())) for c in codes}, "w10000": {}, "rows": rows}

        w20 = {c: 10.0 for c in codes[1:]}
        w25 = dict(w20, **{"0002": 30.0})
        tables = {2020: mk(per20, w20), 2025: mk(per25, w25)}
        with mock.patch.object(statjp, "table", side_effect=lambda base, codes=None: (tables[base], {"fetched_at": "x"})):
            p = D.load_jp_cpi(D.DATASETS["JP.CPI"], {})
        self.assertEqual(p["family"], "splice")
        w = E.compute(p, "weight", "yoy")
        k25 = p["periods"].index("2025-12-01")
        k26 = p["periods"].index("2026-01-01")
        self.assertAlmostEqual(w["values"]["0002"][k25], 10.0)
        self.assertAlmostEqual(w["values"]["0002"][k26], 25.0)   # 30 of 120
        c = E.compute(p, "contribution", "yoy")
        self.assertAlmostEqual(c["values"]["_resid"][k26 + 5], 0.0, places=9)


class OnsTests(unittest.TestCase):
    def test_parse_monthly_and_annual(self):
        text = ('"Title","CPI ANNUAL RATE 00: ALL ITEMS 2015=100","CPI WEIGHTS 01"\n"CDID","D7G7","CHZR"\n'
                '"PreUnit","",""\n"Unit","%","Parts per 1000"\n"Release Date","18-11-2026","18-11-2026"\n'
                '"2025","3.4","112"\n"2025 Q4","3.5",""\n"2025 OCT","3.6",""\n"2025 NOV","",""\n')
        d = onsuk.parse(text, ["D7G7", "CHZR", "NOPE"])
        self.assertEqual(set(d), {"D7G7", "CHZR"})
        self.assertEqual(d["D7G7"]["monthly"], {"2025-10-01": 3.6})
        self.assertEqual(d["CHZR"]["annual"], {"2025": 112.0})
        self.assertEqual(d["CHZR"]["unit"], "Parts per 1000")
        with self.assertRaises(SourceError):
            onsuk.parse('"Title"\n"X"\n', ["D7G7"])

    def test_load_ons_uses_official_contributions(self):
        cfg = D.ONS_CFG["GB.CPI"]
        per = _months("2025-01-01", 14)
        m = {p: 0.3 for p in per}
        data = {cfg["root"][0]: {"monthly": {p: 130.0 for p in per}, "annual": {}},
                cfg["root"][1]: {"monthly": {p: 3.6 for p in per}, "annual": {}},
                cfg["root"][2]: {"monthly": m, "annual": {}},
                cfg["rounding"][0]: {"monthly": {p: 0.0 for p in per}, "annual": {}},
                cfg["rounding"][1]: {"monthly": {p: 0.0 for p in per}, "annual": {}}}
        for k, d in enumerate(cfg["divs"]):
            data[d[6]] = {"monthly": {p: 0.3 for p in per}, "annual": {}}
            data[d[7]] = {"monthly": {p: 0.025 for p in per}, "annual": {}}
            data[d[8]] = {"monthly": {}, "annual": {"2025": 83.0, "2026": 84.0}}
        with mock.patch.object(onsuk, "series", return_value=(data, {"fetched_at": "2026-11-18T07:00:00+00:00"})):
            p = D.load_ons(D.DATASETS["GB.CPI"], {})
        out = E.compute(p, "contribution", "yoy")
        self.assertNotIn(E.RESID_ID, out["values"])           # the ONS rounding effect is the residual row
        self.assertEqual(out["values"]["01"][-1], 0.3)
        self.assertEqual(out["values"]["RND"][-1], 0.0)
        self.assertEqual(E.compute(p, "weight", "yoy")["values"]["01"][-1], 8.4)
        resp = wma.build_response(D.DATASETS["GB.CPI"], p, "contribution", "mom", None, None, None, None)
        rnd = next(n for n in resp["nodes"] if n["id"] == "RND")
        self.assertTrue(rnd["is_residual"])
        self.assertEqual(next(n for n in resp["nodes"] if n["id"] == "01")["ticker"], "ONS:WULE")


def _cells(rows: list[list]) -> dict:
    return {(r, c): v for r, row in enumerate(rows) for c, v in enumerate(row) if v is not None}


class CensusTests(unittest.TestCase):
    def test_code_of(self):
        self.assertEqual(census_retail.code_of("441.0"), "441")
        self.assertEqual(census_retail.code_of("4411, 4412"), "4411,4412")
        self.assertEqual(census_retail.code_of(None), "")

    def test_parse_marts_wrapped_labels_and_advance_column(self):
        rows = [["Table 1.  Estimated Monthly Sales"], [], [None, None, "Not Adjusted", None, None, None, "Adjusted2"],
                ["NAICS1", "Kind of Business", 2026.0, None, 2025.0, None, 2026.0],
                ["code", None, "Oct.3", "Sep.", "Oct.", None, "Oct.3"],
                [None, None, "(a)", "(p)", "(r)"],
                [None, "Retail & food services, "],
                [None, "  total ....", 761378.0, 728961.0, 712145.0, None, 748220.0],
                [None, "  Total (excl. motor vehicle &", 625226.0, 591586.0, 577544.0],
                ["441", "Motor vehicle & parts dealers", 136152.0, 137375.0, 134601.0],
                ["4413.0", "Auto parts", "(*)", 12277.0, 11635.0],
                ["444.0", "Building material & garden eq. &", " "],
                [None, "  supplies dealers....", 45914.0, 43898.0, 44245.0],
                [None, " "],
                ["448.0", "Clothing & clothing accessories", " "],
                [None, "  stores ....", 25724.0, 23723.0, 24528.0]]
        with mock.patch.object(census_retail, "xlsx_sheets", return_value=({"Table 1": _cells(rows)}, False)):
            out, adv = census_retail.parse_marts(b"")
        self.assertEqual(adv, "2026-10-01")
        self.assertEqual(out["44X72"], {"2026-10-01": 761378.0, "2026-09-01": 728961.0, "2025-10-01": 712145.0})
        self.assertEqual(out["444"]["2026-10-01"], 45914.0)
        self.assertEqual(out["448"]["2025-10-01"], 24528.0)
        self.assertEqual(out["4413"], {"2026-09-01": 12277.0, "2025-10-01": 11635.0})   # no advance estimate: absent

    def test_parse_mrts_not_adjusted_block(self):
        rows = [["Estimated Monthly Retail"], [None, None, "Jan. 2026", "Feb. 2026", "Mar. 2026(p)"],
                [None, "NOT ADJUSTED"], [None, "Retail and food services sales, total", 700000.0, 690000.0, 720000.0],
                ["441.0", "Motor vehicle and parts dealers", 130000.0, 129000.0, 131000.0],
                [None, "ADJUSTED(2)"], [None, "Retail and food services sales, total", 740000.0, 741000.0, 742000.0],
                ["441.0", "Motor vehicle and parts dealers", 140000.0, 141000.0, 142000.0]]
        with mock.patch.object(census_retail, "xlsx_sheets", return_value=({"2026": _cells(rows), "Notes": {}}, False)):
            nsa = census_retail.parse_mrts(b"")
            sa = census_retail.parse_mrts(b"", adjusted=True)
        self.assertEqual(nsa["44X72"]["2026-03-01"], 720000.0)
        self.assertEqual(nsa["441"]["2026-01-01"], 130000.0)
        self.assertEqual(sa["441"]["2026-01-01"], 140000.0)


# ------------------------------------------------------------------ loaders on patched sources

def _fred_cpi(gap="2025-10-01"):
    """Synthetic CPI-U groups and an all-items index chain-linked with the BLS December weights."""
    rng = random.Random(11)
    per = E.period_range("2013-01-01", "2026-10-01", "M")
    grp = [g[0] for g in D.US_CPI_GROUPS]
    idx = {g: [100.0] for g in grp}
    for _ in per[1:]:
        for g in grp:
            idx[g].append(idx[g][-1] * (1 + rng.gauss(0.25, 0.4) / 100))
    tot, link = [], None
    for t, p in enumerate(per):
        y = int(p[:4])
        if p <= "2014-12-01":
            tot.append(100.0 + t * 0.2)
            continue
        ri = D.US_CPI_RI[y - 1 if p[5:7] != "12" else y - 1]
        if p[5:7] == "01" or link is None:
            link = per.index(f"{y - 1}-12-01")
        tot.append(tot[link] * sum(ri[k] / 100 * idx[g][t] / idx[g][link] for k, g in enumerate(grp)))
    data = {"CPIAUCNS": [(p, round(v, 6)) for p, v in zip(per, tot) if p != gap]}
    data.update({g: [(p, round(v, 6)) for p, v in zip(per, idx[g]) if p != gap] for g in grp})
    return data, per, tot


class LoaderTests(unittest.TestCase):
    def setUp(self):
        _clear()

    def test_us_cpi_chain_linked_with_shutdown_gap(self):
        data, per, tot = _fred_cpi()
        with mock.patch.object(D.fred, "public_many", return_value=(data, "2026-11-13T13:30:00+00:00", False)):
            p = D.load_us_cpi(D.DATASETS["US.CPI"], {})
        out = E.compute(p, "contribution", "yoy")
        k = p["periods"].index("2026-09-01")
        self.assertAlmostEqual(sum(out["values"][g[0]][k] for g in D.US_CPI_GROUPS), out["total"][k], places=3)
        self.assertAlmostEqual(out["values"]["_resid"][k], 0.0, places=3)
        for gap_dep in ("2025-10-01", "2026-10-01"):
            self.assertIsNone(out["values"]["CPIFABNS"][p["periods"].index(gap_dep)])
        self.assertIsNone(out["values"]["CPIFABNS"][p["periods"].index("2015-06-01")])  # no Dec-2013 weights
        self.assertTrue(any("2025-10" in n[1] for n in p["notes"]))
        w = E.compute(p, "weight", "yoy")["values"]["CPIHOSNS"]
        self.assertAlmostEqual(w[p["periods"].index("2026-03-01")], 44.469)
        # t-lag = Dec-2014, the first link: computable (only the 2015 regime is needed) and exact
        mom = E.compute(p, "contribution", "mom")
        for o, at in ((out, "2015-12-01"), (mom, "2015-01-01")):
            k = p["periods"].index(at)
            self.assertIsNotNone(o["values"]["CPIFABNS"][k])
            self.assertAlmostEqual(sum(o["values"][g[0]][k] for g in D.US_CPI_GROUPS), o["total"][k], delta=0.005)  # RI sum 99.999
        self.assertFalse(any("relative importance table has no" in n[1] for n in p["notes"]))

    def test_us_cpi_after_the_last_weight_year_is_blank(self):
        """Months after December of the last BLS weight year get no contributions or weights (never last year's
        weights carried forward), and a note says the table needs its new row."""
        data, per, tot = _fred_cpi()
        ri = {y: v for y, v in D.US_CPI_RI.items() if y < 2025}   # table without Dec-2025: 2026 weights missing
        with mock.patch.object(D.fred, "public_many", return_value=(data, "2026-11-13T13:30:00+00:00", False)), \
                mock.patch.object(D, "US_CPI_RI", ri):
            p = D.load_us_cpi(D.DATASETS["US.CPI"], {})
        for tr in ("mom", "yoy"):
            out = E.compute(p, "contribution", tr)
            self.assertIsNotNone(out["values"]["CPIFABNS"][p["periods"].index("2025-12-01")])
            self.assertIsNone(out["values"]["CPIFABNS"][p["periods"].index("2026-03-01")])
            self.assertIsNotNone(out["total"][p["periods"].index("2026-03-01")])   # the headline line stays
        w = E.compute(p, "weight", "yoy")["values"]["CPIHOSNS"]
        self.assertAlmostEqual(w[p["periods"].index("2025-12-01")], 44.201)
        self.assertIsNone(w[p["periods"].index("2026-01-01")])
        self.assertTrue(any("no 2026 weights" in n[1] for n in p["notes"]))

    def test_us_nfp_levels(self):
        data = _nfp()
        with mock.patch.object(D.fred, "public_many", return_value=(data, "2026-11-06T13:30:00+00:00", False)):
            p = D.load_us_nfp(D.DATASETS["US.NFP"], {})
        out = E.compute(p, "contribution", "chg")
        self.assertEqual(out["unit"], "thous.")
        self.assertAlmostEqual(out["values"]["USPRIV"][-1] + out["values"]["USGOVT"][-1], out["total"][-1])

    def test_spend_monthly_sector_and_channel(self):
        data, info = _census()
        with mock.patch.object(census_retail, "levels", return_value=(data, info)), \
                mock.patch.object(D, "second_measure", return_value=None):
            sec = D.load_us_spend(D.DATASETS["US.SPEND"], {"group": "sector"})
            ch = D.load_us_spend(D.DATASETS["US.SPEND"], {"group": "channel"})
        for p in (sec, ch):
            top = [n["id"] for n in p["nodes"] if n["parent"] == p["root"]]
            for tr in ("yoy", "t3m", "qoq", "mom"):
                out = E.compute(p, "contribution", tr)
                self.assertAlmostEqual(sum(out["values"][i][-1] for i in top), out["total"][-1], places=9)
        self.assertEqual({n["id"] for n in ch["nodes"] if n["parent"] == "44X72"}, {"ONLINE", "INSTORE"})
        self.assertEqual(sec["advance"], "2026-10-01")
        self.assertTrue(any("advance estimate" in n[1] for n in sec["notes"]))
        self.assertEqual(sec["tr"]["t3m"], [3, 12, "pct"])

    def test_spend_drill_into_a_partly_covered_sector_has_a_residual(self):
        """Sub-sectors that do not cover their parent (e.g. 448 without 4483): drilling shows parent − Σ children as
        the residual row; the exact top level has none."""
        data, info = _census()
        with mock.patch.object(census_retail, "levels", return_value=(data, info)), \
                mock.patch.object(D, "second_measure", return_value=None):
            p = D.load_us_spend(D.DATASETS["US.SPEND"], {"group": "sector"})
        spec = D.DATASETS["US.SPEND"]
        top = wma.build_response(spec, p, "contribution", "yoy", None, None, None, None)
        self.assertNotIn(E.RESID_ID, [n["id"] for n in top["nodes"]])
        sub = wma.build_response(spec, p, "contribution", "yoy", None, "448", None, None)
        res = next(n for n in sub["nodes"] if n["id"] == E.RESID_ID)
        self.assertEqual((res["parent"], res["is_residual"]), ("448", True))
        k = len(sub["periods"]) - 2   # the last month before the advance month (no sub-sector estimate)
        kids = [n["values"][k] for n in sub["nodes"] if n["parent"] == "448" and not n["is_residual"]]
        self.assertEqual(len(kids), 2)
        self.assertAlmostEqual(sum(kids) + res["values"][k], sub["total"]["values"][k], places=4)
        self.assertGreater(abs(res["values"][k]), 1e-3)
        self.assertIsNone(res["values"][-1])


def _nfp():
    rng = random.Random(13)
    per = E.period_range("2020-01-01", "2026-10-01", "M")
    leaves = ["USMINE", "USCONS", "MANEMP", "USTPU", "USINFO", "USFIRE", "USPBS", "USEHS", "USLAH", "USSERV", "USGOVT"]
    lv = {k: [1000.0 + 500 * i] for i, k in enumerate(leaves)}
    for _ in per[1:]:
        for k in leaves:
            lv[k].append(round(lv[k][-1] + rng.gauss(2, 5), 0))
    s = lambda ks: [sum(lv[k][t] for k in ks) for t in range(len(per))]  # noqa: E731
    lv["USGOOD"] = s(["USMINE", "USCONS", "MANEMP"])
    lv["CES0800000001"] = s(["USTPU", "USINFO", "USFIRE", "USPBS", "USEHS", "USLAH", "USSERV"])
    lv["USPRIV"] = s(["USGOOD", "CES0800000001"])
    lv["PAYEMS"] = s(["USPRIV", "USGOVT"])
    return {k: list(zip(per, v)) for k, v in lv.items()}


def _census():
    rng = random.Random(17)
    per = E.period_range("2020-01-01", "2026-10-01", "M")
    top = [c for c, parent, _, _ in D.SPEND_SECTORS if parent is None]
    data = {c: {p: 1000.0 + 100 * i + rng.random() * 50 for p in per} for i, c in enumerate(top)}
    for c, parent, _, _ in D.SPEND_SECTORS:
        if parent:
            data[c] = {p: data[parent][p] * 0.6 for p in per[:-1]}   # sub-sectors without the advance month
    data["44X72"] = {p: sum(data[c][p] for c in top) for p in per}
    return data, {"advance": "2026-10-01", "mrts_last": "2026-09-01", "fetched_at": "2026-11-14T13:30:00+00:00", "stale": False}


# ------------------------------------------------------------------ routes

class RouteTests(unittest.TestCase):
    def setUp(self):
        _clear()

    def tearDown(self):
        for job in list(wma._jobs.values()):
            job["done"].wait(5)
        _clear()

    def _nfp_loader(self):
        data = _nfp()

        def loader(spec, opts):
            with mock.patch.object(D.fred, "public_many", return_value=(data, "2026-11-06T13:30:00+00:00", False)):
                return D.load_us_nfp(spec, opts)
        return loader

    def test_datasets_catalogue(self):
        with mock.patch.object(D, "second_measure", return_value=None):
            out = wma.h_datasets({})
        ids = [d["id"] for d in out["datasets"]]
        for want in ("BR.IPCA", "BR.IPCA15", "BR.INPC", "US.CPI", "EA.HICP", "DE.HICP", "FR.HICP", "IT.HICP", "ES.HICP",
                     "GB.CPI", "GB.CPIH", "IN.CPI", "IN.CPI24", "JP.CPI", "US.GDP", "US.NFP", "BR.GDP", "EA.GDP", "US.SPEND"):
            self.assertIn(want, ids)
        spend = next(d for d in out["datasets"] if d["id"] == "US.SPEND")
        self.assertEqual((spend["freq"], spend["transforms"]), ("M", ["mom", "qoq", "yoy", "t3m"]))
        self.assertNotIn("loader", spend)
        json.dumps(out)
        with mock.patch.object(D, "second_measure", return_value=types.SimpleNamespace(spend_index=lambda *a: {})):
            spend = next(d for d in wma.h_datasets({})["datasets"] if d["id"] == "US.SPEND")
        self.assertEqual((spend["freq"], spend["default_transform"]), ("D", "t91d"))
        self.assertIn("t28d", spend["transforms"])

    def test_bad_parameters(self):
        for q in ({"ds": "XX.CPI"}, {"ds": "US.NFP", "dim": "volume"}, {"ds": "US.SPEND", "group": "tier"},
                  {"ds": "US.CPI", "method": "simple"}, {"ds": "US.NFP", "from": "Oct 2025"}):
            with self.assertRaises(ValueError, msg=str(q)):
                wma.h_wma(q)
        with mock.patch.dict(D.DATASETS["US.NFP"], {"loader": self._nfp_loader()}):
            with self.assertRaises(ValueError):
                wma.h_wma({"ds": "US.NFP", "tr": "saar"})

    def test_contributions_shape_and_drill_down(self):
        with mock.patch.dict(D.DATASETS["US.NFP"], {"loader": self._nfp_loader()}):
            r = wma.h_wma({"ds": "us.nfp", "tr": "chg"})
            sub = wma.h_wma({"ds": "US.NFP", "tr": "chg", "node": "USPRIV", "from": "2026-01-01", "to": "2026-06-30"})
        for k in ("id", "title", "subtitle", "source_line", "freq", "unit", "transform", "dim", "method", "periods", "total",
                  "nodes", "last", "notes", "source", "ingested_at", "stale", "error"):
            self.assertIn(k, r)
        self.assertEqual((r["status"], r["unit"], r["transform"], len(r["periods"])), ("ok", "thous.", "chg", 60))
        self.assertEqual(r["title"][1], "Contributions to the change in US Nonfarm Payrolls (thous.) SA")
        self.assertEqual(r["source_line"][1], "Computed by PersonalBB using data from the BLS (via FRED)")
        self.assertEqual(r["total"]["ticker"], "FRED:PAYEMS")
        lvl1 = [n for n in r["nodes"] if n["level"] == 1]
        self.assertEqual({n["id"] for n in lvl1}, {"USPRIV", "USGOVT"})
        self.assertAlmostEqual(sum(r["last"]["values"][n["id"]] for n in lvl1), r["last"]["total"], places=4)
        self.assertEqual(r["last"]["period"], "2026-10-01")
        priv = next(n for n in r["nodes"] if n["id"] == "USPRIV")
        self.assertEqual((priv["children_count"], priv["is_residual"]), (2, False))
        self.assertEqual((sub["node"], sub["periods"][0], sub["periods"][-1]), ("USPRIV", "2026-01-01", "2026-06-01"))
        self.assertEqual({n["id"] for n in sub["nodes"] if n["level"] == 1}, {"USGOOD", "CES0800000001"})
        self.assertEqual(sub["total"]["values"], next(n for n in r["nodes"] if n["id"] == "USPRIV")["values"][-10:-4])
        with mock.patch.dict(D.DATASETS["US.NFP"], {"loader": self._nfp_loader()}):
            with self.assertRaises(ValueError):
                wma.h_wma({"ds": "US.NFP", "node": "NOPE"})

    def test_residual_row_for_a_subtree(self):
        p, _, _ = _index_like()
        r = wma.build_response(D.DATASETS["US.CPI"], p, "contribution", "yoy", None, "a", None, None)
        res = next(n for n in r["nodes"] if n["id"] == E.RESID_ID)
        self.assertTrue(res["is_residual"])
        self.assertEqual(res["parent"], "a")

    def test_kick_and_poll(self):
        gate = threading.Event()
        loader = self._nfp_loader()

        def slow(spec, opts):
            gate.wait(5)
            return loader(spec, opts)

        with mock.patch.dict(D.DATASETS["US.NFP"], {"loader": slow}), mock.patch.object(wma, "BUDGET", 0.05):
            r = wma.h_wma({"ds": "US.NFP"})
            self.assertEqual((r["status"], r["retry_after"], r["nodes"]), ("loading", 3, []))
            gate.set()
            wma._jobs[wma._key("US.NFP", {"group": None, "tier": None})]["done"].wait(5)
            r = wma.h_wma({"ds": "US.NFP"})
        self.assertEqual((r["status"], r["stale"]), ("ok", False))

    def test_failure_then_stale_copy(self):
        calls = []

        def broken(spec, opts):
            calls.append(1)
            raise SourceError("FRED", "fora do ar / down")

        with mock.patch.dict(D.DATASETS["US.NFP"], {"loader": broken}):
            r = wma.h_wma({"ds": "US.NFP"})
            self.assertEqual(r["status"], "error")
            self.assertIn("down", r["error"])
            wma.h_wma({"ds": "US.NFP"})
            self.assertEqual(len(calls), 1)            # not retried before RETRY_AFTER
        _clear()
        key = wma._key("US.NFP", {})
        good = self._nfp_loader()(D.DATASETS["US.NFP"], {})
        store.kv_set(key, json.dumps({"epoch": time.time() - 7 * 3600, "ingested_at": "2026-11-06T13:30:00+00:00", "data": good}))
        with mock.patch.dict(D.DATASETS["US.NFP"], {"loader": broken}):
            r = wma.h_wma({"ds": "US.NFP"})
        self.assertEqual((r["status"], r["stale"]), ("ok", True))

    def test_fixtures_mode_does_not_fetch(self):
        with mock.patch.object(wma.config, "MODE", "fixtures"), \
                mock.patch.dict(D.DATASETS["US.NFP"], {"loader": mock.Mock(side_effect=AssertionError)}):
            r = wma.h_wma({"ds": "US.NFP"})
        self.assertEqual(r["status"], "error")

    def test_second_measure_daily_path(self):
        start = date(2023, 6, 1)
        days = [(start + timedelta(days=k)).isoformat() for k in range(900)]
        rng = random.Random(19)
        a1 = [100 + rng.random() * 10 for _ in days]
        a2 = [50 + rng.random() * 10 for _ in days]
        b = [80 + rng.random() * 10 for _ in days]
        gap = days[-40]
        seen = {}

        def spend_index(group_by, tier, start):
            seen.update(group_by=group_by, tier=tier, start=start)
            rows = lambda xs, skip=None: [[d, v, d >= days[-3]] for d, v in zip(days, xs) if d != skip]  # noqa: E731
            return {"nodes": [{"id": "ALL", "parent": None, "label": ["Total", "Total"]},
                              {"id": "A", "parent": "ALL", "label": ["Online", "Online"], "channel": "online"},
                              {"id": "A1", "parent": "A", "label": "Marketplaces"},
                              {"id": "A2", "parent": "A", "label": "Delivery"},
                              {"id": "B", "parent": "ALL", "label": ["Lojas", "Stores"], "channel": "in-store"}],
                    "daily": {"ALL": rows([x + y + z for x, y, z in zip(a1, a2, b)]), "A": rows([x + y for x, y in zip(a1, a2)]),
                              "A1": rows(a1), "A2": rows(a2), "B": rows(b, skip=gap)},
                    "tiers": ["all", "top"], "tier": tier or "all", "ingested_at": "2026-12-02T10:00:00+00:00"}

        sm = types.SimpleNamespace(spend_index=spend_index)
        with mock.patch.object(D, "second_measure", return_value=sm):
            r = wma.h_wma({"ds": "US.SPEND", "group": "channel", "tier": "top"})
            wow = wma.h_wma({"ds": "US.SPEND", "tr": "wow", "group": "channel", "tier": "top"})
        self.assertIsNotNone(store.kv_get("wma:sm:panel:v1:US.SPEND:channel:top"))   # own kv namespace for ASK
        self.assertIsNone(store.kv_get("wma:panel:v1:US.SPEND:channel:top"))
        self.assertEqual(seen["group_by"], "channel")
        self.assertEqual(seen["tier"], "top")
        self.assertEqual((r["freq"], r["transform"], len(r["periods"]), r["periods"][-1]), ("D", "t91d", 180, days[-1]))
        self.assertEqual(set(r["transforms"]), {"wow", "mom", "qoq", "yoy", "t28d", "t91d"})
        self.assertEqual(r["provisional_from"], days[-3])
        self.assertEqual((r["tier"], r["tiers"]), ("top", ["all", "top"]))
        self.assertTrue(r["source_line"][1].startswith("Computed by PersonalBB using data from consumer transactions"))
        nb = next(n for n in r["nodes"] if n["id"] == "B")
        na = next(n for n in r["nodes"] if n["id"] == "A")
        self.assertIsNone(nb["values"][-1])                     # the 91-day window holds the missing day
        self.assertAlmostEqual(na["values"][-1], E.contrib_levels(
            [x + y for x, y in zip(a1, a2)], [x + y + z for x, y, z in zip(a1, a2, b)], 91, 364)[-1], places=4)
        k = len(wow["periods"]) - 1
        self.assertAlmostEqual(wow["last"]["values"]["A"] + wow["last"]["values"]["B"], wow["last"]["total"], places=4)
        self.assertEqual(wow["last"]["period"], wow["periods"][k])


def _index_like():
    rng = random.Random(23)
    n = 30
    periods = E.period_range("2024-01-01", E.month_add("2024-01-01", n - 1), "M")
    w = {"a1": 0.3, "a2": 0.2, "b": 0.5}
    idx = {k: [100.0 * (1 + rng.random() / 50) ** t for t in range(n)] for k in w}
    idx["a"] = [(0.3 * idx["a1"][t] + 0.2 * idx["a2"][t]) / 0.5 for t in range(n)]
    tot = [sum(w[k] * idx[k][t] for k in w) for t in range(n)]
    wa = dict(w, a=0.5)
    p = {"family": "index", "freq": "M", "periods": periods, "root": "T",
         "nodes": [{"id": "T", "parent": None, "label": ["T", "T"]}, {"id": "a", "parent": "T", "label": ["a", "a"]},
                   {"id": "a1", "parent": "a", "label": ["a1", "a1"]}, {"id": "a2", "parent": "a", "label": ["a2", "a2"]},
                   {"id": "b", "parent": "T", "label": ["b", "b"]}],
         "s": {"level": {"T": tot, **idx}},
         "regimes": [{"start": -10 ** 9, "w": wa, "link_tot": 100.0, "link": {k: 100.0 for k in wa}}],
         "lags": {"mom": 1, "yoy": 12}, "residual": True}
    return p, idx, tot


if __name__ == "__main__":
    unittest.main()
