"""DSET: the pivot arithmetic, filters, revisions, the loaders' parsers and the catalogue. No network: captured rows in
fixtures/flows, loaders fed with them."""

from _isolation import TMP as _TMP  # noqa: F401

import io
import json
import unittest
import zipfile
from datetime import date
from pathlib import Path
from unittest import mock

from personalbb_worker import datasets as D, dsetcubes as C, store
from personalbb_worker.net import SourceError
from personalbb_worker.sources import eia_bulk, eexeua, gscpi, imfweo, jodi, usda_psd, wbpink

FIX = Path(__file__).parent / "fixtures" / "flows"


def _json(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def _cube(**kw):
    c = {"dims": {"country": {"label": ["País", "Country"], "members": {"NL": {"pt": "NL", "en": "NL", "parent": "EUR"}, "FR": {"pt": "FR", "en": "FR", "parent": "EUR"}, "JP": {"pt": "JP", "en": "JP", "parent": "ASI"}},
                             "groups": {"EUR": ["Europa", "Europe"], "ASI": ["Ásia", "Asia"]}},
                  "mode": {"label": ["Modal", "Mode"], "members": {"V": {"pt": "V", "en": "V"}, "T": {"pt": "T", "en": "T"}}}},
         "measures": {"q": {"label": ["q", "q"], "unit": ["u", "u"]}, "t": {"label": ["t", "t"], "unit": ["t", "t"], "of": "q", "factor": 2.0}, "pd": {"label": ["d", "d"], "unit": ["d", "d"], "of": "q", "perday": True, "digits": 3},
                      "price": {"label": ["p", "p"], "unit": ["p", "p"], "ratio": ("usd", "qp", 10.0), "across": "mean"}, "lvl": {"label": ["l", "l"], "unit": ["l", "l"], "of": "q", "time": "last"},
                      "avg": {"label": ["a", "a"], "unit": ["a", "a"], "of": "q", "time": "mean", "across": "none"}},
         "freq": "M", "rows": [[["NL", "V"], {"q": {"2026-07": 10.0, "2026-08": 20.0}, "usd": {"2026-08": 40.0}, "qp": {"2026-08": 20.0}}], [["NL", "T"], {"q": {"2026-08": 1.0}}],
                               [["FR", "V"], {"q": {"2026-08": 4.0}, "usd": {"2026-08": 4.0}, "qp": {"2026-08": 4.0}}], [["JP", "V"], {"q": {"2026-07": 5.0}}]],
         "meta": {"source": "s", "url": "u", "ingested": "t1", "stale": False}}
    c.update(kw)
    return c


def _row(p, key):
    return next(r for r in p["rows"] if r["key"] == key)


class PivotTest(unittest.TestCase):
    def test_tree_totals_and_gaps(self):
        p = D.pivot(_cube(), "q", "country")
        self.assertEqual([c["key"] for c in p["columns"]], ["2026-07", "2026-08"])
        self.assertEqual(p["total"]["values"], [15.0, 25.0])
        self.assertEqual(_row(p, "g:EUR")["values"], [10.0, 25.0])
        self.assertEqual(_row(p, "NL")["values"], [10.0, 21.0])
        self.assertEqual(_row(p, "JP")["values"], [5.0, None])  # nothing published: not zero
        self.assertEqual(_row(p, "JP")["parent"], "g:ASI")
        self.assertEqual(p["total"]["sum"], 40.0)

    def test_units_ratio_and_per_day(self):
        self.assertEqual(D.pivot(_cube(), "t", "country")["total"]["values"], [30.0, 50.0])
        self.assertEqual(_row(D.pivot(_cube(), "pd", "country"), "FR")["values"], [None, round(4 / 31, 5)])
        pr = D.pivot(_cube(), "price", "country")
        self.assertEqual(_row(pr, "NL")["values"], [20.0])             # only the volume with a price weighs
        self.assertEqual(pr["total"]["values"], [round(44 / 24 * 10, 2)])
        self.assertIsNone(pr["total"]["sum"])

    def test_filters_and_second_dimension(self):
        p = D.pivot(_cube(), "q", "country", filters={"mode": {"T"}})
        self.assertEqual([r["key"] for r in p["rows"]], ["g:EUR", "NL"])
        c = D.pivot(_cube(), "q", "country", cols="mode")
        self.assertEqual([x["key"] for x in c["columns"]], ["V", "T"])
        self.assertEqual(_row(c, "NL")["values"], [30.0, 1.0])
        with self.assertRaises(ValueError):
            D.pivot(_cube(), "q", "country", filters={"x": {"1"}})
        with self.assertRaises(ValueError):
            D.pivot(_cube(), "q", "country", cols="country")

    def test_frequency(self):
        q = D.pivot(_cube(), "q", "country", freq="Q")
        self.assertEqual([c["key"] for c in q["columns"]], ["2026-Q3"])
        self.assertTrue(q["columns"][0]["partial"])                     # two of three months
        self.assertEqual(q["total"]["values"], [40.0])
        self.assertEqual(_row(D.pivot(_cube(), "lvl", "country", freq="Q"), "NL")["values"], [21.0])  # last of each series, then added
        self.assertEqual(_row(D.pivot(_cube(), "avg", "country", freq="Q", filters={"mode": {"V"}}), "NL")["values"], [15.0])
        self.assertIsNone(D.pivot(_cube(), "avg", "country")["total"])   # an average has no total
        with self.assertRaises(ValueError):
            D.pivot(_cube(), "q", "country", freq="D")

    def test_dates(self):
        self.assertEqual([c["key"] for c in D.pivot(_cube(), "q", "country", start="2026-08")["columns"]], ["2026-08"])
        self.assertEqual([c["key"] for c in D.pivot(_cube(), "q", "country", end="2026-07-31")["columns"]], ["2026-07"])
        self.assertEqual([c["key"] for c in D.pivot(_cube(), "q", "country", ncols=1)["columns"]], ["2026-08"])
        with self.assertRaises(ValueError):
            D.pivot(_cube(), "q", "country", start="08/2026")
        self.assertEqual(D.bucket("2026-11-25", "D", "W"), "2026-11-29")
        self.assertEqual((D.bucket("2026-11-25", "D", "Q"), D.bucket("2026-Q3", "Q", "A")), ("2026-Q4", "2026"))
        self.assertEqual([D.days_of(*x) for x in (("2026-02", "M"), ("2024-Q1", "Q"), ("2024", "A"), ("2026-12", "M"), ("2026-Q4", "Q"))], [28, 91, 366, 31, 92])

    def test_non_additive_rows_have_no_total(self):
        c = _cube()
        c["dims"]["mode"]["additive"] = False
        self.assertIsNone(D.pivot(c, "q", "mode")["total"])

    def test_forecast_columns(self):
        c = _cube(freq="A", forecast="2026", rows=[[["NL", "V"], {"q": {"2025": 1.0, "2026": 2.0}}]])
        self.assertEqual([x["forecast"] for x in D.pivot(c, "q", "country")["columns"]], [False, True])


class BookkeepingTest(unittest.TestCase):
    def test_revisions(self):
        self.assertEqual(D.diff_revisions({"a": 1.0, "b": 2.0, "c": 3.0}, {"a": 1.0, "b": 2.5, "d": 1.0}, "now"), [{"period": "b", "old": 2.0, "new": 2.5, "seen": "now"}])
        D.note_load("TST", "x", _cube())
        c2 = _cube()
        c2["rows"][0][1]["q"]["2026-07"] = 11.0
        c2["meta"]["ingested"] = "t2"
        D.note_load("TST", "x", c2)
        rec = json.loads(store.kv_get("dset:rev:TST:x"))
        self.assertEqual([(r["period"], r["old"], r["new"]) for r in rec["revisions"]], [("2026-07", 15.0, 16.0)])
        self.assertEqual(json.loads(store.kv_get("dset:info:TST"))["last"], "2026-08")

    def test_lag(self):
        self.assertIsNone(D.lag_days("2090", "A"))
        self.assertEqual(D.lag_days(date.today().isoformat(), "D"), 0)
        self.assertIsNone(D.lag_days(None, "M"))

    def test_filters_accept_typed_capitals(self):
        got = D._filters({"f": "COUNTRY:g:eur;MODE:v"}, _cube(), {})
        self.assertEqual(got, {"country": {"NL", "FR"}, "mode": {"V"}})
        with self.assertRaises(ValueError):
            D._filters({"f": "country:XX"}, _cube(), {})
        with self.assertRaises(ValueError):
            D._filters({"f": "country:g:ZZZ"}, _cube(), {})


class CatalogueTest(unittest.TestCase):
    def test_specs(self):
        cat = D.h_catalogue({})
        self.assertEqual(len(cat["datasets"]), len(C.SPECS))
        for c in cat["datasets"]:
            self.assertIn(c["category"], C.CATEGORIES)
            self.assertIn(c["freq"], D.FREQ_NAME)
            self.assertTrue(c["url"].startswith("https://"), c["id"])
            self.assertEqual(c["tabs"][-1]["id"], "audit")
            for pair in (c["title"], c["about"], c["lag_text"], c["license"]):
                self.assertTrue(len(pair) == 2 and all(pair), c["id"])
            for a in c["args"]:
                self.assertIn(a["default"], [o[0] for o in a["options"]])

    def test_unknown(self):
        with self.assertRaises(LookupError):
            D.h_dataset({}, "NOPE")
        with self.assertRaises(ValueError):
            D.h_dataset({"tab": "zzz"}, "LNGJ")
        with self.assertRaises(ValueError):
            D.h_dataset({"product": "ZZZ"}, "PADD")


class LngTest(unittest.TestCase):
    """The flagship dataset end to end over captured EIA lines."""

    def setUp(self):
        with open(FIX / "eia_ng.txt", "rb") as f:
            self.bulk = eia_bulk.parse_ng(f, "202601")
        self.patch = mock.patch.object(C.eia_bulk, "natural_gas", return_value=(self.bulk, "t", False))
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_export_pivot(self):
        p = D.h_dataset({"tab": "export", "measure": "q"}, "lngj")
        jp = next(r for r in p["rows"] if r["label"][1] == "Japan")
        self.assertEqual(jp["values"][-1], 32848)
        self.assertEqual(jp["parent"], "g:ASI")
        self.assertEqual(p["last"], "2026-08")
        t = D.h_dataset({"tab": "export", "measure": "t"}, "LNGJ")
        self.assertAlmostEqual(next(r for r in t["rows"] if r["label"][1] == "Japan")["values"][-1], 32848 * C.T_PER_MMCF, places=0)
        price = D.h_dataset({"measure": "price"}, "LNGJ")
        self.assertGreater(next(r for r in price["rows"] if r["label"][1] == "Japan")["values"][-1], 1)

    def test_rows_by_terminal_uses_the_terminal_cube(self):
        p = D.h_dataset({"rows": "terminal", "measure": "q"}, "LNGJ")
        self.assertEqual(p["rows"][0]["label"][1], "Sabine Pass, LA")
        self.assertIn("terminal", p["row_dims"])

    def test_region_filter_and_audit(self):
        p = D.h_dataset({"f": "country:g:EUR", "measure": "q"}, "LNGJ")
        self.assertEqual({r["label"][1] for r in p["rows"] if not r["group"]}, {"Netherlands"})
        a = D.h_audit({"tab": "export"}, "LNGJ")
        self.assertEqual(a["checks"][0]["published"], 514617)
        self.assertEqual(a["checks"][0]["diff"], a["checks"][0]["ours"] - 514617)
        self.assertTrue(any("20.83" in c["rule"][1] for c in a["conversions"]))


class SourceParsersTest(unittest.TestCase):
    def test_jodi(self):
        d = jodi.parse((FIX / "jodi_oil.csv").read_text(encoding="utf-8").splitlines(), "KBD", jodi.OIL_FLOWS, jodi.OIL_PRODUCTS)
        self.assertEqual(d["SA|CRUDEOIL|TOTEXPSB"], {"2026-08": 4450.71})
        self.assertEqual(d["US|CRUDEOIL|CLOSTLV"], {"2026-08": 557279.0})   # stocks come in KBBL
        self.assertNotIn("XX|CRUDEOIL|INDPROD", d)                          # "-" is not a number
        with self.assertRaises(SourceError):
            jodi.parse(["A,B", "1,2"], "KBD", jodi.OIL_FLOWS)

    def test_psd(self):
        d = usda_psd.parse((FIX / "psd.csv").read_text(encoding="utf-8").splitlines())
        self.assertIn("0440000|BR|028", d["rows"])
        self.assertNotIn("2014", d["rows"]["0440000|BR|028"])
        self.assertEqual(d["names"], {"BR": "Brazil", "US": "United States"})
        self.assertRegex(d["asof"], r"^\d{4}-\d{2}$")

    def test_weo_and_bis(self):
        self.assertEqual(imfweo.parse({"values": {"LUR": {"BRA": {"1999": 1, "2025": 6.1, "2026": None}}}}, "LUR"), {"BRA": {"2025": 6.1}})
        with self.assertRaises(SourceError):
            imfweo.parse({}, "LUR")
        d = C.parse_bis(_json("bis_cbpol.json"))
        self.assertTrue(all(len(k) == 2 for k in d))
        self.assertTrue(all(isinstance(v, float) for s in d.values() for v in s.values()))

    def test_pink_groups(self):
        self.assertEqual([C.pink_group(x) for x in ("Crude oil, Brent", "Copper", "Urea", "Soybeans")], ["EN", "ME", "FE", "AG"])

    @staticmethod
    def _xlsx(name: str, rows: list[list]) -> bytes:
        cells = []
        for r, row in enumerate(rows, 1):
            xs = []
            for c, v in enumerate(row):
                ref = f"{chr(65 + c)}{r}"
                if v is None:
                    continue
                xs.append(f'<c r="{ref}" t="e"><v>#VALUE!</v></c>' if v == "#" else f'<c r="{ref}"><v>{v}</v></c>' if isinstance(v, (int, float)) else f'<c r="{ref}" t="str"><v>{v}</v></c>')
            cells.append(f"<row>{''.join(xs)}</row>")
        ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("xl/workbook.xml", f'<workbook {ns} xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="{name}" r:id="r1"/></sheets></workbook>')
            z.writestr("xl/_rels/workbook.xml.rels", '<Relationships><Relationship Id="r1" Target="worksheets/s1.xml"/></Relationships>')
            z.writestr("xl/worksheets/s1.xml", f"<worksheet {ns}><sheetData>{''.join(cells)}</sheetData></worksheet>")
        return buf.getvalue()

    def test_pink_sheet(self):
        data = self._xlsx("Monthly Prices", [["World Bank"], [None, "Crude oil, Brent", "Gold **"], [None, "($/bbl)", "($/troy oz)"], ["1999M12", 25, 290], ["2026M09", 91.5, "#"], ["2026M10", 90.0, 4000]])
        d = wbpink.parse(data)
        self.assertEqual(d["Crude oil, Brent"], {"unit": "$/bbl", "obs": {"2026-09": 91.5, "2026-10": 90.0}})
        self.assertEqual(d["Gold"]["obs"], {"2026-10": 4000.0})  # the error cell is missing
        with self.assertRaises(SourceError):
            wbpink.parse(self._xlsx("Other", [["x"]]))

    def test_eua(self):
        rows = eexeua.parse(self._xlsx("EU ETS1", [[None], [None, "Date", "Time", "Auction Name", "Contract", "Status", "Auction Price €/tCO2", "Auction Volume tCO2", "Total Amount of Bids"],
                                                   [None, 46351, 0.5, "Auction 4. Period CAP3 PL", "T3PA", "successful", 82.41, 1945000, 3330000], [None, 46350, 0.5, "Auction 4. Period CAP3 EU", "T3PA", "cancelled", None, 2791500, 3553500]]))
        self.assertEqual((rows[0]["date"], rows[0]["price"], rows[1]["price"]), ("2026-11-25", 82.41, None))
        with mock.patch.object(C.eexeua, "auctions", side_effect=lambda y: (rows if y == date.today().year else [], "t", False)):
            p = D.h_dataset({"measure": "p", "n": "5"}, "CARBON")
        self.assertEqual(p["rows"][0]["label"][1], "Poland")

    def test_gscpi(self):
        sheets = {"GSCPI Monthly Data": {(0, 0): "Date", (0, 1): "GSCPI", (5, 0): "31-Jan-1998", (5, 1): -1.17908, (6, 0): "28-Feb-1998"}}
        with mock.patch.object(gscpi.nyfed, "xlsx_sheets", return_value=(sheets, False)):
            self.assertEqual(gscpi.parse(b"PK"), {"1998-01": -1.1791})


if __name__ == "__main__":
    unittest.main()
