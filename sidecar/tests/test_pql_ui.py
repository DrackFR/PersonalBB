import _isolation  # noqa: F401  (must come first: pins state/data dirs to a temp folder)

"""pql.lists and pql.ui (pbq/lib/pql): list text, id shapes, identification against a fake worker, and the HTML of
grids and matrices with the click protocol of pbqwidgets.js. The widget classes need ipywidgets and are skipped
without it; everything else is stdlib."""

import html
import json
import re
import sys
import unittest
from pathlib import Path

LIB = Path(__file__).resolve().parents[1] / "src" / "personalbb_worker" / "pbq" / "lib"
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))

import pql  # noqa: E402
from pql import lists, ui  # noqa: E402

try:
    import ipywidgets  # noqa: F401
    HAVE_WIDGETS = True
except ImportError:
    HAVE_WIDGETS = False


class FakeTransport:
    def __init__(self, names):
        self.names, self.timeout, self.calls = names, 5, []

    def get(self, path, query=None, timeout=None):
        q = dict(query or {})
        self.calls.append((path, q))
        assert path == "/api/xl/bdp", path
        sec = q["sec"]
        if sec not in self.names:
            raise pql.PQLError(f"HTTP 400 on {path}: sem dados para {sec}", 400, path, {"error": f"sem dados para {sec}"})
        flds = q["fld"].split(",")
        return {"sec": sec, "fields": flds, "values": {f: self.names[sec] for f in flds}, "errors": {}, "params": {}}


class ListsTest(unittest.TestCase):
    def test_parse_matches_the_terminal(self):
        self.assertEqual(lists.parse("PETR4\nVALE3, ITUB4; BBDC4  ABEV3"), ["PETR4", "VALE3", "ITUB4", "BBDC4", "ABEV3"])
        self.assertEqual(lists.parse("PETR4\tPetrobras\t1\nVALE3\tVale\t2"), ["PETR4", "VALE3"])
        self.assertEqual(lists.parse("X1\nx1\nX2"), ["X1", "X2"])
        self.assertEqual(lists.parse(["A1", " B2 ", "A1"]), ["A1", "B2"])
        self.assertEqual(lists.parse(""), [])
        self.assertEqual(lists.rejected("PETR4 (ok) VALE3"), ["(ok)"])

    def test_kind_of(self):
        cases = {"US0378331005": "isin", "BRPETRDBS001": "isin", "BRPETRDBS002": "unknown", "037833100": "cusip",
                 "38259P508": "cusip", "BBG000B9XRY4": "figi", "PETR4": "b3", "TAEE11": "b3", "PETR16": "b3",
                 "AAPL.US": "us", "BTC-USD": "crypto", "^BVSP": "index", "SGS:432": "series", "ECO:BR:IPCA": "eco",
                 "33.000.167/0001-01": "cnpj", "33000167000101": "cnpj", "???": "unknown"}
        for sid, kind in cases.items():
            self.assertEqual(lists.kind_of(sid), kind, sid)

    def test_identify_asks_the_worker_once_per_id_and_keeps_the_order(self):
        t = FakeTransport({"PETR4": "Petrobras PN", "VALE3": "Vale ON"})
        pq = pql.Service(transport=t)
        rows = lists.identify(pq, "VALE3\nXPTO3\nPETR4", "equity")
        self.assertEqual([r["id"] for r in rows], ["VALE3", "XPTO3", "PETR4"])
        self.assertEqual([r["ok"] for r in rows], [True, False, True])
        self.assertEqual(rows[0]["name"], "Vale ON")
        self.assertIn("sem dados", rows[1]["note"])
        self.assertEqual(lists.summary(rows), "2 identificados · 1 não encontrado: XPTO3")
        self.assertEqual(lists.summary(rows, "en"), "2 identified · 1 not found: XPTO3")
        self.assertEqual({q["fld"] for _, q in t.calls}, {"NAME"})

    def test_identify_items_exist_in_the_catalogue(self):
        names = {i["name"] for i in pql.catalog_data()["items"]}
        self.assertTrue({"name", "deb_issuer", "fund_name"} <= names)


class HtmlTest(unittest.TestCase):
    ROWS = [{"ID": "PETR4", "name": "Petrobras", "z": 1.2, "pl": 4.5},
            {"ID": "VALE3", "name": "Vale <b>", "z": -2.5, "pl": None},
            {"ID": "bad id", "name": "x", "z": 0.0, "pl": 10.0}]

    def test_table_marks_rows_for_the_click_protocol(self):
        h = ui.render_table(self.ROWS, ["ID", "name", "z", "pl"], "ID", sec="ID", heat={"z": 3}, selected="VALE3",
                            formats={"pl": "x"}, title="Ações")
        self.assertEqual(re.findall(r'data-key="([^"]*)"', h), ["PETR4", "VALE3", "bad id"])
        # only valid ids are draggable
        self.assertEqual(re.findall(r'data-sec="([^"]*)"', h), ["PETR4", "VALE3"])
        self.assertEqual(re.findall(r'data-col="([^"]*)"', h), ["ID", "name", "z", "pl"])
        self.assertIn('data-key="VALE3" data-sec="VALE3" class="pbq-row-on"', h)
        self.assertIn("Vale &lt;b&gt;", h)          # text is escaped
        self.assertIn(">4,5x<", h)                  # format preset
        self.assertIn(">—<", h)                     # empty value
        self.assertIn("rgba(218,54,51,", h)         # negative z: red
        handle = re.search(r'class="pbq-listhandle"[^>]*data-list="([^"]*)"', h)
        payload = json.loads(html.unescape(handle.group(1)))
        self.assertEqual(payload["v"], 1)
        self.assertEqual([x["id"] for x in payload["items"]], ["PETR4", "VALE3"])
        self.assertEqual(payload["title"], "Ações")

    def test_matrix_cells_carry_their_position(self):
        h = ui.render_matrix([[None, 1.5], [-1.5, None]], ["A", "B"], ["A", "B"], selected=(1, 0), title="z")
        self.assertEqual(re.findall(r'data-cell="([^"]*)"', h), ["0,0", "0,1", "1,0", "1,1"])
        self.assertIn('data-cell="1,0" class="num pbq-cell-on"', h)
        self.assertIn(">1,50<", h)
        self.assertIn(">-1,50<", h)

    def test_messages_from_the_page(self):
        self.assertEqual(ui.parse_message("select|PETR4|3"), ("select", "PETR4"))
        self.assertEqual(ui.parse_message('click|{"x": 1}|12'), ("click", '{"x": 1}'))
        for bad in ("evil|x|1", "select|a|b", "select|a", None, 3, "select|" + "x" * 30000 + "|1"):
            self.assertIsNone(ui.parse_message(bad), bad)

    def test_sort_and_filter(self):
        rows = self.ROWS + [{"ID": "X", "z": None}]
        self.assertEqual([r["ID"] for r in ui.sort_rows(rows, "z", True)], ["PETR4", "bad id", "VALE3", "X"])
        self.assertEqual([r["ID"] for r in ui.sort_rows(rows, "z", False)], ["VALE3", "bad id", "PETR4", "X"])
        self.assertEqual([r["ID"] for r in ui.sort_rows(rows, "name", True)], ["bad id", "VALE3", "PETR4", "X"])
        self.assertEqual([r["ID"] for r in ui.filter_rows(self.ROWS, ["ID", "name"], "vale")], ["VALE3"])
        self.assertEqual([r["ID"] for r in ui.filter_rows(self.ROWS, ["ID", "z"], "-2,50")], ["VALE3"])

    def test_formats_and_colours(self):
        self.assertEqual(ui.fmt_value(1234.5), "1.234,50")
        self.assertEqual(ui.fmt_value(12), "12")
        self.assertEqual(ui.fmt_value(0.1234, "pct"), "12,3%")
        self.assertEqual(ui.fmt_value(2.5e9, "big"), "2,50 bi")
        self.assertEqual(ui.fmt_value(float("nan")), "—")
        self.assertEqual(ui.fmt_value(3.14159, "{:.1f}"), "3.1")
        self.assertIsNone(ui.heat_color(None))
        self.assertIsNone(ui.heat_color(0.0))
        self.assertTrue(ui.heat_color(5).startswith("rgba(46,160,67,"))
        self.assertTrue(ui.heat_color(5, reverse=True).startswith("rgba(218,54,51,"))
        self.assertEqual(ui.heat_color(10), ui.heat_color(3))  # capped at the span


@unittest.skipUnless(HAVE_WIDGETS, "ipywidgets not installed (pbquant pack)")
class WidgetTest(unittest.TestCase):
    def test_grid_select_and_sort_through_the_channel(self):
        g = ui.Grid(HtmlTest.ROWS, key="ID", sec="ID")
        got = []
        g.on_select(lambda r: got.append(r["ID"]))
        g.channel.widget.value = "select|VALE3|1"
        g.channel.widget.value = "select|nope|2"
        g.channel.widget.value = "sort|z|3"
        self.assertEqual(got, ["VALE3"])
        self.assertEqual(g.sort_state, ("z", True))
        self.assertEqual(g.ids()[0], "PETR4")

    def test_list_field_reads_drops(self):
        f = ui.ListField("Lista")
        seen = []
        f.on_change(seen.append)
        f.text.value = "PETR4\nVALE3"
        f.channel.widget.value = 'drop|{"source": "EQS", "title": "EQS roe", "kind": "equity", "count": 2}|1'
        self.assertEqual(f.ids, ["PETR4", "VALE3"])
        self.assertEqual(f.meta["source"], "EQS")
        self.assertEqual(seen, [["PETR4", "VALE3"]])


if __name__ == "__main__":
    unittest.main()
