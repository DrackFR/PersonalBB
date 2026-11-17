"""DELPHI (screenparse.py): the catalogue built from the engines, strict validation, the AI draft (model stubbed:
unknown fields and wrong operators are rejected, never mapped), the kv cache, and the run through the engines (stubbed:
no network)."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import unittest
from datetime import date
from unittest import mock

from personalbb_worker import ai, geqs, store, xbrlscreen
from personalbb_worker import screenparse as S

TODAY = date(2026, 11, 17)


def msg(answer: dict, cost=0.0012, stop="end_turn"):
    return {"content": [{"type": "text", "text": json.dumps(answer)}], "stop_reason": stop, "model": "claude-haiku-5-5", "_cost": cost}


def crit(field, op, value=0, value2=0, text=""):
    return {"field": field, "op": op, "value": value, "value2": value2, "text": text}


B3_ANSWER = {"engine": "geqs", "market": "brazil", "period": "", "sort": "div_yield", "desc": True, "limit": 50,
             "criteria": [crit("roe", ">", 15), crit("div_yield", ">", 6)],
             "explanation": "Li como ações da B3...", "unsupported": ["dívida líquida/EBITDA abaixo de 2: o GEQS não tem esse campo"]}


class CatalogueTest(unittest.TestCase):
    def test_fields_come_from_the_engines(self):
        c = S.catalogue(TODAY)
        g, x = c["engines"]
        self.assertEqual([f["key"] for f in g["fields"]], [f[0] for f in geqs.FIELDS])
        self.assertEqual({f["key"] for f in x["fields"]}, set(xbrlscreen.METRICS) | set(xbrlscreen.DERIVED))
        self.assertEqual(x["default_period"], "CY2025")
        self.assertEqual(S.default_period(date(2026, 3, 31)), "CY2024")
        roe = next(f for f in g["fields"] if f["key"] == "roe")
        self.assertEqual(roe["fmt"], "pct100")
        self.assertEqual(next(f for f in x["fields"] if f["key"] == "roe")["fmt"], "pct1")
        self.assertIn("net_income / equity", next(f for f in x["fields"] if f["key"] == "roe")["meaning"])
        text = S.catalogue_text(TODAY)
        for k in ("div_yield", "debt_equity", "revenue_growth", "brazil"):
            self.assertIn(k, text)

    def test_examples_are_valid(self):
        for ex in S.examples(TODAY):
            spec = S.normalize_spec(ex["spec"])
            self.assertEqual(spec["engine"], ex["spec"]["engine"], ex["id"])
            self.assertEqual(S.unit_warnings(spec), [], ex["id"])
            self.assertTrue(S.describe(spec, "pt"))

    def test_schema_enums_cover_every_field_and_op(self):
        sch = S._ai_schema()["properties"]["criteria"]["items"]["properties"]
        self.assertIn("div_yield", sch["field"]["enum"])
        self.assertIn("revenue_growth", sch["field"]["enum"])
        self.assertEqual(set(sch["op"]["enum"]), set(geqs.NUM_OPS) | set(geqs.TEXT_OPS) | set(xbrlscreen.OPS))


class NormalizeTest(unittest.TestCase):
    def test_geqs_values_parsed(self):
        s = S.normalize_spec({"engine": "geqs", "market": "Brazil", "filters": [
            {"field": "mkt_cap", "op": ">", "value": "1,5B"}, {"field": "pe", "op": "between", "value": "12;4"},
            {"field": "sector", "op": "in", "value": "Finance, Utilities"}, {"field": "roe", "op": ">", "value": "15%"}],
            "sort": "roe", "desc": "false", "limit": 9999})
        self.assertEqual(s["market"], "brazil")
        self.assertEqual(s["filters"][0]["value"], 1.5e9)
        self.assertEqual(s["filters"][1]["value"], [4.0, 12.0])
        self.assertEqual(s["filters"][2]["value"], ["Finance", "Utilities"])
        self.assertEqual(s["filters"][3]["value"], 15.0)
        self.assertFalse(s["desc"])
        self.assertEqual(s["limit"], geqs.LIMIT_MAX)

    def test_xscr_values_parsed(self):
        s = S.normalize_spec({"engine": "xscr", "period": "cy2024", "where": [
            {"metric": "net_margin", "op": ">", "value": "20%"}, {"metric": "revenue", "op": ">=", "value": "10B"}], "sort": "roe"})
        self.assertEqual(s["period"], "CY2024")
        self.assertAlmostEqual(s["where"][0]["value"], 0.2)
        self.assertEqual(s["where"][1]["value"], 1e10)
        self.assertEqual(s["dir"], "desc")

    def test_every_problem_is_listed(self):
        with self.assertRaises(S.ScreenSpecError) as cm:
            S.normalize_spec({"engine": "geqs", "market": "mars", "filters": [
                {"field": "net_debt_ebitda", "op": "<", "value": 2}, {"field": "roe", "op": "match", "value": "x"},
                {"field": "sector", "op": ">", "value": 1}, {"field": "pe", "op": "between", "value": [1]}], "sort": "nope"})
        m = str(cm.exception)
        for part in ("mars", "net_debt_ebitda", "match", "sector", "between", "nope"):
            self.assertIn(part, m)

    def test_xscr_rejects_what_it_cannot_do(self):
        for bad in ({"engine": "xscr", "period": "2024", "where": [{"metric": "roe", "op": ">", "value": 0.1}]},
                    {"engine": "xscr", "where": [{"metric": "div_yield", "op": ">", "value": 0.05}]},
                    {"engine": "xscr", "where": [{"metric": "roe", "op": "=", "value": 0.1}]},
                    {"engine": "xscr", "where": []},
                    {"engine": "xscr", "where": [{"metric": "roe", "op": ">", "value": 0.1}] * 9},
                    {"engine": "tv"}, None):
            with self.assertRaises(ValueError, msg=repr(bad)):
                S.normalize_spec(bad)

    def test_unit_warnings(self):
        w = S.unit_warnings(S.normalize_spec({"engine": "geqs", "market": "brazil", "filters": [{"field": "roe", "op": ">", "value": 0.15}]}))
        self.assertEqual([x["field"] for x in w], ["roe"])
        w = S.unit_warnings(S.normalize_spec({"engine": "xscr", "where": [{"metric": "roe", "op": ">", "value": 15}]}))
        self.assertEqual([x["field"] for x in w], ["roe"])
        self.assertEqual(S.unit_warnings(S.normalize_spec({"engine": "xscr", "where": [{"metric": "revenue", "op": ">", "value": 1e9}]})), [])

    def test_describe(self):
        s = S.normalize_spec({"engine": "geqs", "market": "brazil", "filters": [{"field": "div_yield", "op": ">", "value": 6},
                                                                             {"field": "mkt_cap", "op": ">", "value": 1e9}]})
        self.assertEqual(S.describe(s, "en"), ["Div. yield % > 6 %", "Market cap US$ > 1B"])
        x = S.normalize_spec({"engine": "xscr", "where": [{"metric": "net_margin", "op": ">", "value": 0.2}]})
        self.assertEqual(S.describe(x, "pt"), ["Margem líquida > 0.2 (20 %)"])


class DraftTest(unittest.TestCase):
    def test_unknown_or_misplaced_fields_are_rejected_not_mapped(self):
        d, rej = S.draft_from_ai({"engine": "xscr", "period": "CY2024", "sort": "div_yield", "desc": True, "limit": 20,
                                  "criteria": [crit("roe", ">", 0.15), crit("div_yield", ">", 0.06), crit("roe", "=", 0.1),
                                               crit("net_margin", "between", 0.3, 0.1)]}, TODAY)
        self.assertEqual([w["metric"] for w in d["where"]], ["roe", "net_margin", "net_margin"])
        self.assertEqual([(w["op"], w["value"]) for w in d["where"][1:]], [(">=", 0.1), ("<=", 0.3)])
        self.assertEqual([r["field"] for r in rej], ["div_yield", "roe", "div_yield"])
        self.assertIsNone(d["sort"])
        self.assertEqual(S.normalize_spec(d)["engine"], "xscr")

    def test_geqs_shapes(self):
        d, rej = S.draft_from_ai({"engine": "geqs", "market": "brazil", "sort": "", "desc": False, "limit": 0,
                                  "criteria": [crit("pe", "between", 0, 10), crit("sector", "in", text="Finance, Utilities"),
                                               crit("name", "match", text="banco"), crit("revenue_growth", ">", 10)]}, TODAY)
        self.assertEqual(rej[0]["field"], "revenue_growth")  # an xscr metric: not a GEQS field
        self.assertEqual(d["filters"][0]["value"], [0, 10])
        self.assertEqual(d["filters"][1]["value"], ["Finance", "Utilities"])
        self.assertEqual(d["filters"][2]["value"], "banco")
        self.assertEqual((d["sort"], d["desc"], d["limit"]), ("mkt_cap", False, 100))
        self.assertTrue(S.normalize_spec(d))


class ParseTest(unittest.TestCase):
    def setUp(self):
        store.db()
        store.db().execute("DELETE FROM kv WHERE k LIKE 'screenparse:%'")
        store.db().commit()

    def keyed(self):
        return [mock.patch.object(ai, "_key", return_value="k"), mock.patch.object(ai, "require_consent")]

    def test_disabled_sends_nothing(self):
        with mock.patch.object(ai, "call") as call:
            with mock.patch.object(ai, "_key", side_effect=ValueError("sem chave de teste")):
                self.assertIn("disabled", S.parse("B3 com ROE > 15%", today=TODAY))
            with mock.patch.object(ai, "_key", return_value="k"), mock.patch.object(ai, "require_consent", side_effect=ai.ConsentRequired()):
                self.assertIn("disabled", S.parse("B3 com ROE > 15%", today=TODAY))
        call.assert_not_called()

    def test_input_checks(self):
        with self.assertRaises(ValueError):
            S.parse("   ")
        with self.assertRaises(ValueError):
            S.parse("x" * (S.MAX_TEXT + 1))

    def test_parse_then_cache(self):
        p = self.keyed()
        with p[0], p[1], mock.patch.object(ai, "call", return_value=msg(B3_ANSWER)) as call:
            text = "B3 com ROE acima de 15%, dívida líquida/EBITDA abaixo de 2 e dividend yield acima de 6%, por yield"
            r = S.parse(text, "pt", TODAY)
            self.assertTrue(r["valid"], r)
            self.assertEqual(r["spec"]["market"], "brazil")
            self.assertEqual([f["field"] for f in r["spec"]["filters"]], ["roe", "div_yield"])
            self.assertEqual(r["unsupported"], B3_ANSWER["unsupported"])
            self.assertEqual(r["criteria_text"], ["ROE % > 15 %", "Div. yield % > 6 %"])
            self.assertFalse(r["cached"])
            self.assertEqual(call.call_args[0][0], "screen_parse")
            req = call.call_args[0][1]
            self.assertEqual(req["output_config"]["format"]["type"], "json_schema")
            self.assertIn("<screen_request", req["messages"][0]["content"])
            self.assertIn("div_yield", req["system"][0]["text"])
            again = S.parse(text, "pt", TODAY)
            self.assertTrue(again["cached"])
            self.assertEqual(again["spec"], r["spec"])
            self.assertEqual(call.call_count, 1)

    def test_invalid_answer_is_shown_not_run(self):
        bad = {**B3_ANSWER, "market": "mars"}
        p = self.keyed()
        with p[0], p[1], mock.patch.object(ai, "call", return_value=msg(bad)):
            r = S.parse("algo em marte", "pt", TODAY)
        self.assertFalse(r["valid"])
        self.assertTrue(any("mars" in e for e in r["errors"]))
        self.assertEqual(r["spec"]["market"], "mars")

    def test_refusal_and_bad_json(self):
        p = self.keyed()
        with p[0], p[1]:
            with mock.patch.object(ai, "call", return_value=msg(B3_ANSWER, stop="refusal")), self.assertRaises(ValueError):
                S.parse("pedido 1", today=TODAY)
            with mock.patch.object(ai, "call", return_value={"content": [{"type": "text", "text": "nope"}]}), self.assertRaises(ValueError):
                S.parse("pedido 2", today=TODAY)


class RunTest(unittest.TestCase):
    def test_geqs_run_calls_the_engine(self):
        res = {"market": "brazil", "total": 2, "columns": ["ticker", "name", "exchange", "country", "currency", "sector", "close",
                                                           "mkt_cap", "roe", "div_yield"],
               "rows": [{"tv": "BMFBOVESPA:TAEE11", "url": "https://www.tradingview.com/symbols/BMFBOVESPA-TAEE11/", "ticker": "TAEE11",
                         "name": "Taesa", "exchange": "BMFBOVESPA", "country": "Brazil", "currency": "BRL", "sector": "Utilities",
                         "close": 35.0, "mkt_cap": 2e9, "roe": 18.0, "div_yield": None, "id": "TAEE11"}],
               "empty_fields": ["div_yield"], "source": "TradingView", "ingested_at": "2026-11-17T10:00:00+00:00", "stale": False}
        with mock.patch.object(geqs, "h_scan", return_value=res) as scan:
            out = S.run(S.examples(TODAY)[0]["spec"], "en")
        body = scan.call_args[0][0]
        self.assertEqual(body["market"], "brazil")
        self.assertEqual(body["sort"], "div_yield")
        self.assertIn("div_yield", body["columns"])
        self.assertEqual(out["rows"][0]["id"], "TAEE11")
        self.assertIsNone(out["rows"][0]["values"]["div_yield"])  # missing stays None
        self.assertEqual([c["key"] for c in out["columns"]], ["sector", "close", "mkt_cap", "roe", "div_yield"])
        self.assertTrue(out["notes"])
        self.assertEqual(out["total"], 2)

    def test_xscr_run_calls_the_engine(self):
        res = {"metrics": {"revenue": {"pt": "Receita", "en": "Revenue", "fmt": "usd"}, "net_margin": {"pt": "M", "en": "M", "fmt": "pct"}},
               "rows": [{"cik": 320193, "ticker": "AAPL", "name": "Apple Inc.", "metrics": {
                   "revenue": {"v": 3.9e11, "url": "https://www.sec.gov/x"}, "net_margin": None}}],
               "counts": {"universe": 5000, "matched": 1, "missing": {}, "invalid": {}, "misaligned": {}},
               "notes": [{"pt": "n", "en": "n"}], "caveats": [], "source": xbrlscreen.SOURCE, "ingested_at": "x", "stale": False}
        with mock.patch.object(xbrlscreen, "screen", return_value=res) as scr:
            out = S.run({"engine": "xscr", "period": "CY2024", "where": [{"metric": "revenue", "op": ">", "value": "10B"}], "sort": "net_margin"})
        self.assertEqual(scr.call_args[0][:5], ("CY2024", [{"metric": "revenue", "op": ">", "value": 1e10}], "net_margin", "desc", 100))
        self.assertEqual(out["rows"][0]["id"], "AAPL.US")
        self.assertEqual(out["rows"][0]["url"], "https://www.sec.gov/x")
        self.assertIsNone(out["rows"][0]["values"]["net_margin"])
        self.assertEqual(out["columns"][1]["fmt"], "pct1")
        self.assertEqual(out["universe"], 5000)

    def test_invalid_spec_never_reaches_an_engine(self):
        with mock.patch.object(geqs, "h_scan") as scan, mock.patch.object(xbrlscreen, "screen") as scr, self.assertRaises(ValueError):
            S.h_run({"spec": {"engine": "geqs", "market": "brazil", "filters": [{"field": "net_debt_ebitda", "op": "<", "value": 2}]}})
        scan.assert_not_called()
        scr.assert_not_called()

    def test_routes(self):
        self.assertEqual([p for p, _ in S.ROUTES_GET], [r"^/api/screenparse/catalogue$"])
        self.assertEqual([p for p, _ in S.ROUTES_POST], [r"^/api/screenparse$", r"^/api/screenparse/run$"])
        self.assertIn("engines", S.h_catalogue({}))


if __name__ == "__main__":
    unittest.main()
