"""W formula columns (AF-5.3, docs/ai-columns.md): the formula parser and its errors, missing values, normalisation,
the fields of the real catalogue, storage, the check route, the draft through a scripted model, /api/monitor with
formulas= and the assistant's exposure classes (no network)."""

from _isolation import TMP as _TMP, ai_consent  # noqa: F401  (must come before personalbb_worker)

import json
import unittest
from unittest import mock

from personalbb_worker import admission, ai, ai_exposure as X, aicolumns as C, app, monitorfields, schema, store


def clear():
    C._db().execute("DELETE FROM monitor_formula")
    C._db().commit()


def ev(formula, row=None):
    return C.evaluate(C.parse(formula), row or {})


ROW = {"ticker": "PETR4", "last": 40.0, "r1d": 0.02, "pe": 5.0, "dy": 0.12, "roe": 0.25, "ev_ebitda": 3.0,
       "net_debt_ebitda": 1.2, "target_mean": 50.0, "market_cap": 5e11, "volume": 1000, "name": "Petrobras",
       "sector": "Energia"}


class ParserTest(unittest.TestCase):
    def test_precedence_unary_and_power(self):
        self.assertEqual(ev("last + pe * 2", ROW), 50.0)
        self.assertEqual(ev("(last + pe) * 2", ROW), 90.0)
        self.assertEqual(ev("last - pe - 5", ROW), 30.0)            # left-associative
        self.assertEqual(ev("last / pe / 2", ROW), 4.0)
        self.assertEqual(ev("-pe ^ 2", ROW), -25.0)                 # unary minus binds looser than ^
        self.assertEqual(ev("(-pe) ^ 2", ROW), 25.0)
        self.assertEqual(ev("2 ^ 3 ^ 2 + pe * 0", ROW), 512.0)      # right-associative power
        self.assertEqual(ev("pe ^ -1", ROW), 0.2)
        self.assertEqual(ev("--pe", ROW), 5.0)
        self.assertEqual(ev("pe * -2", ROW), -10.0)
        self.assertEqual(ev("1e2 * dy + .5 - 0.5", ROW), 12.0)
        self.assertEqual(ev("LAST/PE", ROW), 8.0)                    # case-insensitive fields

    def test_functions_and_arity(self):
        self.assertEqual(ev("ABS(-pe)", ROW), 5.0)
        self.assertEqual(ev("min(pe, ev_ebitda, 4)", ROW), 3.0)
        self.assertEqual(ev("MAX(pe, ev_ebitda)", ROW), 5.0)
        self.assertEqual(ev("IF(dy - 0.1, 1, 0) + pe * 0", ROW), 1.0)
        self.assertEqual(ev("IF(dy - 0.2, 1, 0) + pe * 0", ROW), 0.0)
        self.assertEqual(ev("NZ(roic, 0) + pe", ROW), 5.0)
        for bad, word in (("ABS(pe, dy)", "ABS"), ("MIN(pe)", "pelo menos 2"), ("IF(pe, dy)", "IF"),
                          ("NZ(pe)", "NZ"), ("NZ(pe, 1, 2)", "NZ")):
            with self.assertRaises(C.FormulaError, msg=bad) as cm:
                C.parse(bad)
            self.assertIn(word, str(cm.exception))
            self.assertIn("argument", str(cm.exception))

    def test_limits(self):
        C.parse("pe + " + "1 + " * 18 + "1")                          # 39 tokens
        with self.assertRaises(C.FormulaError) as cm:
            C.parse("pe + " + "1 + " * 19 + "1")                      # 41 tokens
        self.assertIn("40", str(cm.exception))
        long = "pe" + " " * 200 + "+ 1"
        with self.assertRaises(C.FormulaError) as cm:
            C.parse(long)
        self.assertIn("200", str(cm.exception))
        self.assertEqual(cm.exception.pos, 200)
        C.parse("(" * 8 + "pe" + ")" * 8)
        with self.assertRaises(C.FormulaError) as cm:
            C.parse("(" * 9 + "pe" + ")" * 9)
        self.assertIn("8", str(cm.exception))
        self.assertEqual(cm.exception.pos, 8)
        with self.assertRaises(C.FormulaError):
            C.parse("ABS(" * 9 + "pe" + ")" * 9)                   # function parentheses count too

    def test_every_error_class_names_position_and_expectation(self):
        cases = [
            ("", None, "vazia"), ("   ", None, "vazia"), (None, None, "texto"), (12, None, "texto"),
            ("pe $ 2", 3, "caractere inválido '$'"),
            ("pe + ", 4, "esperado um número, um campo, uma função ou '('"),
            ("pe + )", 5, "veio ')'"),
            ("pe pe", 3, "esperado um operador"),
            ("(pe + 1", 7, "esperado ')'"),
            ("MIN(pe; 1)", 6, "caractere inválido ';'"),
            ("MIN(pe 1)", 7, "',' ou ')'"),
            ("lucro / pe", 0, "campo desconhecido 'lucro'"),
            ("sector + 1", 0, "não é numérico"),
            ("spark * 2", 0, "não é numérico"),
            ("FOO(pe)", 0, "função desconhecida FOO"),
            ("pe(1)", 0, "é um campo, não uma função"),
            ("abs + pe", 3, "esperado '(' depois da função ABS"),
            ("2 + 3", None, "ao menos um campo"),
            ("pe + 1e999", 5, "fora do intervalo"),
        ]
        for text, pos, word in cases:
            with self.assertRaises(C.FormulaError, msg=repr(text)) as cm:
                C.parse(text)
            e = cm.exception
            self.assertIsInstance(e, ValueError)
            self.assertIn(word, str(e), text)
            self.assertIn(" / ", str(e))                              # Portuguese / English
            self.assertEqual(e.pos, pos, text)
            if pos is not None:
                self.assertIn(f"caractere {pos + 1}:", str(e))
                self.assertIn(f"character {pos + 1}:", str(e))

    def test_unknown_field_suggests_nearest(self):
        with self.assertRaises(C.FormulaError) as cm:
            C.parse("roee * 2")
        self.assertIn("roe", cm.exception.nearest)
        with self.assertRaises(C.FormulaError) as cm:
            C.parse("margin * 2")
        self.assertTrue({"gross_margin", "net_margin", "ebitda_margin"} & set(cm.exception.nearest))
        self.assertTrue(all(k in {f["key"] for f in C.numeric_fields()} for k in C.nearest("yield")))


class MissingValuesTest(unittest.TestCase):
    def test_missing_propagates_except_through_nz(self):
        row = {"pe": 5.0, "dy": None, "roe": float("nan"), "volume": True, "name": "x"}
        for f in ("pe + dy", "dy * 0", "-dy", "ABS(dy)", "MIN(pe, dy)", "MAX(dy, pe)", "pe + roe", "volume + 1",
                  "IF(dy, 1, 2) + pe", "pe ^ dy", "NZ(dy, roe)"):
            self.assertIsNone(ev(f, row), f)
        self.assertEqual(ev("NZ(dy, 0) + pe", row), 5.0)
        self.assertEqual(ev("NZ(pe, 0)", row), 5.0)
        self.assertEqual(ev("IF(pe, pe, dy)", row), 5.0)              # only the chosen branch counts
        self.assertIsNone(ev("IF(-pe, pe, dy)", row))
        self.assertIsNone(ev("pe", {}))

    def test_division_by_zero_overflow_and_non_real_powers(self):
        row = {"pe": 0.0, "dy": -8.0, "roe": 1e300}
        self.assertIsNone(ev("1 / pe", row))
        self.assertIsNone(ev("dy ^ 0.5", row))
        self.assertIsNone(ev("roe * roe", row))
        self.assertIsNone(ev("roe ^ 10", row))
        self.assertIsNone(ev("pe ^ -1", row))
        self.assertEqual(ev("dy ^ 2", row), 64.0)
        self.assertEqual(ev("pe / 2", row), 0.0)


class NormaliseTest(unittest.TestCase):
    def test_spellings_of_one_formula_compare_equal(self):
        groups = [
            ("target_mean/last-1", "  (TARGET_MEAN / LAST) - 1 ", "((target_mean)/(last)) - 1.0"),
            ("dy-0.10", "DY - .1", "dy-(0.1)"),
            ("nz(roic,0)*100", "NZ( roic , 0 ) * 1e2", "(NZ(roic, 0)) * 100.0"),
            ("-pe^2", "-(pe^2)", "- (pe ^ 2)"),
        ]
        for g in groups:
            self.assertEqual(len({C.normalize(s) for s in g}), 1, g)
        self.assertEqual(C.normalize("target_mean/last-1"), "target_mean / last - 1")
        self.assertEqual(C.normalize("nz(roic,0)*100"), "NZ(roic, 0) * 100")
        self.assertEqual(C.normalize("a1"[0:0] + "pe*(dy+roe)"), "pe * (dy + roe)")
        self.assertEqual(C.normalize("pe-(dy-roe)"), "pe - (dy - roe)")          # needed parentheses kept
        self.assertEqual(C.normalize("pe/(dy*roe)"), "pe / (dy * roe)")
        self.assertEqual(C.normalize("(-pe)^2"), "(-pe) ^ 2")
        self.assertEqual(C.normalize("(pe^2)^3"), "(pe ^ 2) ^ 3")
        self.assertEqual(C.normalize("pe^(2^3)"), "pe ^ 2 ^ 3")
        self.assertEqual(C.normalize("pe*0.000001"), "pe * 1e-06")

    def test_render_round_trips(self):
        for s in ("-pe ^ -2", "(-pe) ^ (dy + 1)", "pe - -dy", "--pe", "MIN(pe, -dy, ABS(roe - 1)) / (1 + dy)",
                  "IF(dy - 0.1, pe * 2, NZ(roe, 0)) ^ 0.5", "pe * 123456789012345678"):
            node = C.parse(s)
            self.assertEqual(C.parse(C.render(node)), node, s)
            self.assertEqual(C.normalize(C.render(node)), C.render(node))

    def test_fields_of(self):
        self.assertEqual(C.fields_of("dy - NZ(roe, dy) + PE * dy"), ["dy", "roe", "pe"])


class CatalogueTest(unittest.TestCase):
    def test_numeric_fields_of_the_real_catalogue(self):
        cat = monitorfields.catalogue()
        nums = C.numeric_fields()
        self.assertEqual({f["kind"] for f in nums} & set(C.NON_NUMERIC), set())
        self.assertEqual(len(nums), len([f for f in cat if f["kind"] not in ("text", "date", "spark")]))
        for f in nums:
            self.assertEqual(C.normalize(f"{f['key'].upper()} * 1"), f"{f['key']} * 1")
        for f in cat:
            if f["kind"] in C.NON_NUMERIC:
                with self.assertRaises(C.FormulaError):
                    C.parse(f["key"])
        block = C.catalogue_block()
        for f in nums:
            self.assertIn(f"{f['key']} | {f['name']} | {f['name_en']} | {f['kind']} | {f['group']}", block)
        self.assertNotIn("sector |", block)
        self.assertNotIn("recommendation |", block)


class StorageTest(unittest.TestCase):
    def setUp(self):
        clear()

    tearDown = setUp

    def test_save_update_list_delete_and_limit(self):
        a = C.save({"name": "  Potencial  ", "formula": "TARGET_MEAN/LAST-1", "kind": "pct", "decimals": 1,
                    "text": "upside to the consensus target"})
        self.assertRegex(a["id"], r"^[0-9a-f]{16}$")
        self.assertEqual(set(a), {"id", "name", "formula", "kind", "decimals", "text", "fields", "created", "updated"})
        self.assertEqual((a["name"], a["formula"], a["kind"], a["decimals"], a["fields"]),
                         ("Potencial", "target_mean / last - 1", "pct", 1, ["target_mean", "last"]))
        b = C.save({"name": "Dív/EBITDA", "formula": "net_debt_ebitda", "kind": "ratio"})
        self.assertEqual((b["kind"], b["decimals"], b["text"]), ("multiple", 2, None))   # alias and defaults
        same = C.save({"id": a["id"], "name": "Potencial"})
        self.assertEqual(same["updated"], a["updated"])                                    # nothing changed
        up = C.save({"id": a["id"], "formula": "target_mean / last - 1 + 0", "decimals": 2})
        self.assertEqual((up["formula"], up["decimals"], up["name"], up["kind"], up["text"], up["created"]),
                         ("target_mean / last - 1 + 0", 2, "Potencial", "pct", a["text"], a["created"]))
        self.assertEqual([x["id"] for x in C.listing()["items"]], [a["id"], b["id"]])
        self.assertEqual(C.listing()["max"], 60)
        for bad in ({"name": "x"}, {"formula": "pe"}, {"name": "", "formula": "pe"}, {"name": "x", "formula": "pe$"},
                    {"name": "x", "formula": "pe", "kind": "weird"}, {"name": "x", "formula": "pe", "decimals": 9},
                    {"name": "x", "formula": "pe", "decimals": 1.5}, {"name": "x" * 61, "formula": "pe"},
                    {"name": "x", "formula": "pe", "text": "t" * 301}, {"name": "x", "formula": "sector"}):
            with self.assertRaises(ValueError, msg=str(bad)):
                C.save(bad)
        for bad in ({"id": "f" * 16, "name": "y"}, {"id": "../x", "name": "y"}):
            with self.assertRaises(LookupError):
                C.save(bad)
        for i in range(C.MAX_COLUMNS - 2):
            C.save({"name": f"c{i}", "formula": f"pe + {i}"})
        with self.assertRaises(ValueError) as cm:
            C.save({"name": "one too many", "formula": "pe"})
        self.assertIn("60", str(cm.exception))
        self.assertEqual(C.delete({}, b["id"]), {"ok": True})
        with self.assertRaises(LookupError):
            C.delete({}, b["id"])
        self.assertEqual(len(C.listing()["items"]), 59)

    def test_first_use_creates_the_table_without_deadlock(self):
        import threading
        C._ready = False  # as in a fresh worker whose first formula request is a save
        t = threading.Thread(target=C.save, args=({"name": "x", "formula": "pe"},), daemon=True)
        t.start()
        t.join(10)
        self.assertFalse(t.is_alive(), "save() deadlocked creating the table")
        self.assertEqual(len(C.listing()["items"]), 1)

    def test_routes_are_registered(self):
        post = {p for p, _ in app.ROUTES_POST}
        for p in (r"^/api/monitor/formulas$", r"^/api/monitor/formulas/check$",
                  r"^/api/monitor/formulas/([0-9a-f]{16})/delete$", r"^/api/ai/column$"):
            self.assertIn(p, post)
        self.assertIn(r"^/api/monitor/formulas$", {p for p, _ in app.ROUTES_GET})
        self.assertEqual(schema.CATALOGUE["monitor_formula"].owner, "aicolumns")


def fake_row(ticker):
    if ticker == "BAD3":
        return {"ticker": ticker, "error": "sem preços"}
    return {"ticker": ticker, "name": ticker, "last": 10.0 if ticker != "AAPL.US" else 200.0, "r1d": 0.01,
            "volume": 100, "spark": [1, 2]}


EXTRAS = {"PETR4": {"pe": 5.0, "target_mean": 12.0, "dy": 0.1, "sector": "Energia"},
          "VALE3": {"pe": None, "target_mean": 15.0, "dy": 0.08, "sector": "Mineração"}}


def fake_extras(tickers, fields):
    return {t: {k: v for k, v in EXTRAS.get(t, {}).items() if k in fields} for t in tickers if "." not in t}


class MonitorBase(unittest.TestCase):
    def setUp(self):
        clear()
        self.p = [mock.patch.object(app, "_monitor_row", side_effect=fake_row),
                  mock.patch.object(monitorfields, "extras", side_effect=fake_extras)]
        self.extras = self.p[1].start()
        self.p[0].start()

    def tearDown(self):
        for p in self.p:
            p.stop()
        clear()


class MonitorTest(MonitorBase):
    def test_formulas_merged_inputs_fetched_and_hidden(self):
        up = C.save({"name": "Upside", "formula": "target_mean / last - 1", "kind": "pct"})
        ey = C.save({"name": "Earnings yield", "formula": "1 / pe", "kind": "pct"})
        mom = C.save({"name": "Price × day", "formula": "last * (1 + r1d)", "kind": "price"})
        q = {"tickers": "PETR4,VALE3,AAPL.US,BAD3", "fields": "sector,pe",
             "formulas": f"{up['id']},{ey['id']},{mom['id']},{'0' * 16},junk"}
        rows = {r["ticker"]: r for r in app.h_monitor(q)["rows"]}
        _, fields = self.extras.call_args.args
        self.assertEqual(fields, ["sector", "pe", "target_mean", "last", "r1d"])  # one extras call, inputs added
        self.assertEqual(self.extras.call_count, 1)
        p = rows["PETR4"]
        self.assertEqual(p[f"f_{up['id']}"], 0.2)                                  # rounded to 12 digits
        self.assertAlmostEqual(p[f"f_{ey['id']}"], 0.2)
        self.assertAlmostEqual(p[f"f_{mom['id']}"], 10.1)
        self.assertEqual((p["sector"], p["pe"]), ("Energia", 5.0))               # shown fields kept
        self.assertNotIn("target_mean", p)                                         # input only: dropped again
        self.assertNotIn("f_" + "0" * 16, p)                                       # unknown id ignored
        self.assertIsNone(rows["VALE3"][f"f_{ey['id']}"])                          # missing pe → null, not 0
        us = rows["AAPL.US"]                                                       # no B3 extras outside B3
        self.assertIsNone(us[f"f_{up['id']}"])
        self.assertAlmostEqual(us[f"f_{mom['id']}"], 202.0)                         # price fields work everywhere
        self.assertIsNone(rows["BAD3"][f"f_{mom['id']}"])                          # error row
        self.example_row = p

    def test_formulas_without_fields_and_unknown_ids_only(self):
        up = C.save({"name": "Upside", "formula": "target_mean / last - 1", "kind": "pct"})
        rows = app.h_monitor({"tickers": "PETR4", "formulas": up["id"]})["rows"]
        self.assertEqual(set(rows[0]) - set(fake_row("PETR4")), {f"f_{up['id']}"})
        self.assertAlmostEqual(rows[0][f"f_{up['id']}"], 0.2)
        rows = app.h_monitor({"tickers": "PETR4", "formulas": "f" * 16})["rows"]
        self.assertEqual(rows[0], fake_row("PETR4"))
        rows = app.h_monitor({"tickers": "PETR4"})["rows"]
        self.assertEqual(rows[0], fake_row("PETR4"))

    def test_more_inputs_than_the_column_cap(self):
        keys = [f["key"] for f in C.numeric_fields() if f["key"] in monitorfields.EXTRA]
        self.assertGreater(len(keys), 14)
        ids = [C.save({"name": f"Sum{i}", "formula": " + ".join(keys[i:i + 5]), "kind": "number"})["id"]
               for i in range(0, len(keys), 5)]
        app.h_monitor({"tickers": "PETR4", "fields": "pe", "formulas": ",".join(ids)})
        self.assertGreater(len(self.extras.call_args.args[1]), 14)

    def test_stored_formula_that_no_longer_parses_is_null(self):
        col = C.save({"name": "x", "formula": "pe * 2"})
        C._db().execute("UPDATE monitor_formula SET formula='gone_field * 2' WHERE id=?", (col["id"],))
        C._db().commit()
        rows = app.h_monitor({"tickers": "PETR4", "formulas": col["id"]})["rows"]
        self.assertIsNone(rows[0][f"f_{col['id']}"])
        self.assertEqual(C.listing()["items"][0]["fields"], [])

    def test_check_route(self):
        out = C.check({"formula": "TARGET_MEAN/LAST - 1", "tickers": ["petr4", "VALE3", "AAPL.US", "BAD3", "x y"]})
        self.assertEqual((out["ok"], out["formula"], out["fields"]), (True, "target_mean / last - 1",
                                                                     ["target_mean", "last"]))
        self.assertEqual([p["ticker"] for p in out["preview"]], ["PETR4", "VALE3", "AAPL.US", "BAD3"])  # "x y" is no ticker
        vals = {p["ticker"]: p["value"] for p in out["preview"]}
        self.assertAlmostEqual(vals["PETR4"], 0.2)
        self.assertAlmostEqual(vals["VALE3"], 0.5)
        self.assertIsNone(vals["AAPL.US"])
        self.assertIsNone(vals["BAD3"])
        self.assertEqual(self.extras.call_args.args[1], ["target_mean"])          # only what the formula needs
        many = C.check({"formula": "last", "tickers": [f"T{i:03d}" for i in range(40)]})
        self.assertEqual(len(many["preview"]), 30)
        self.assertEqual(C.check({"formula": "last"})["preview"], [])
        bad = C.check({"formula": "lucro / pe", "tickers": ["PETR4"]})
        self.assertEqual((bad["ok"], bad["formula"], bad["fields"], bad["preview"], bad["pos"]),
                         (False, "lucro / pe", [], [], 0))
        self.assertIn("campo desconhecido", bad["error"])
        self.assertIsInstance(bad["nearest"], list)


def reply(obj, inp=600, out=60, stop="end_turn", model=None):
    text = obj if isinstance(obj, str) else json.dumps(obj)
    return {"model": model or ai.cheapest_model(), "stop_reason": stop,
            "usage": {"input_tokens": inp, "output_tokens": out}, "content": [{"type": "text", "text": text}]}


GOOD = {"ok": True, "name": "Potencial", "formula": "TARGET_MEAN/LAST-1", "kind": "pct", "decimals": 1,
        "explanation": "Alvo médio sobre o preço, menos 1.", "reason": "", "nearest": []}


class DraftTest(MonitorBase):
    def setUp(self):
        super().setUp()
        store.kv_set("ai:settings", json.dumps({}))
        ai_consent()
        ai._db().execute("DELETE FROM ai_usage")
        ai._db().commit()
        self.key = mock.patch.object(ai.secrets, "get", side_effect=lambda n: "test-key" if n == ai.KEY_NAME else None)
        self.key.start()
        self.sent = []

    def tearDown(self):
        self.key.stop()
        super().tearDown()

    def run_draft(self, replies, body=None):
        replies = list(replies)

        def fake(url, source, headers=None, json_body=None, timeout=600):
            self.sent.append(json_body)
            return replies.pop(0), {}

        with mock.patch.object(ai, "request_json", side_effect=fake):
            return C.draft(body if body is not None else {"text": "potencial até o preço-alvo", "tickers": ["PETR4", "VALE3"]})

    def features(self):
        return [r[0] for r in ai._db().execute("SELECT feature FROM ai_usage")]

    def test_ok_draft(self):
        d = self.run_draft([reply(GOOD)])
        self.assertEqual(d["ok"], True)
        self.assertEqual((d["name"], d["formula"], d["kind"], d["decimals"], d["fields"]),
                         ("Potencial", "target_mean / last - 1", "pct", 1, ["target_mean", "last"]))
        self.assertEqual([(p["ticker"], p["value"]) for p in d["preview"]], [("PETR4", 0.2), ("VALE3", 0.5)])
        self.assertGreater(d["cost"], 0)
        self.assertEqual(set(d), {"ok", "name", "formula", "kind", "decimals", "explanation", "fields", "preview",
                                  "cost", "model"})
        self.assertEqual(self.features(), ["column"])
        self.assertEqual(C.listing()["items"], [])                                 # a draft is never saved
        body = self.sent[0]
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(body["model"], ai.cheapest_model())
        self.assertEqual(body["output_config"]["effort"], "low")
        self.assertEqual(body["output_config"]["format"]["type"], "json_schema")
        self.assertNotIn("tool_choice", body)
        self.assertNotIn("tools", body)
        self.assertNotIn("thinking", body)
        self.assertLessEqual(body["max_tokens"], C.DRAFT_MAX_TOKENS)
        raw = json.dumps(body, ensure_ascii=False)
        for t in ("PETR4", "VALE3"):
            self.assertNotIn(t, raw)                                               # no tickers, no values
        self.assertIn("potencial até o preço-alvo", raw)
        self.assertIn("target_upside | Potencial vs alvo (terceiros)", raw)       # the catalogue goes along
        self.assertNotIn("sector |", raw)
        self.assertIn("Brazilian Portuguese", body["messages"][0]["content"])
        self.example = d

    def test_english_and_no_tickers_means_empty_preview(self):
        d = self.run_draft([reply(GOOD)], {"text": "upside to target", "lang": "en"})
        self.assertEqual(d["preview"], [])
        self.assertIn('lang="en"', self.sent[0]["messages"][0]["content"])
        self.assertIn("Answer in English", self.sent[0]["messages"][0]["content"])

    def test_not_ok_draft(self):
        d = self.run_draft([reply({"ok": False, "name": "", "formula": "", "kind": "number", "decimals": 0,
                                   "explanation": "", "reason": "O monitor não tem o lucro líquido em reais.",
                                   "nearest": ["net_margin", "pe", "made_up"]})])
        self.assertEqual(set(d), {"ok", "reason", "nearest", "cost", "model"})
        self.assertEqual((d["ok"], d["reason"], d["nearest"]),
                         (False, "O monitor não tem o lucro líquido em reais.", ["net_margin", "pe"]))
        self.assertEqual(self.features(), ["column"])
        self.example = d

    def test_invalid_formula_gets_one_cheap_retry(self):
        bad = {**GOOD, "formula": "net_debt / ebitda"}
        d = self.run_draft([reply(bad), reply({**GOOD, "formula": "net_debt_ebitda", "kind": "multiple"})])
        self.assertTrue(d["ok"])
        self.assertEqual(d["formula"], "net_debt_ebitda")
        self.assertEqual(len(self.sent), 2)
        retry = self.sent[1]["messages"]
        self.assertEqual([m["role"] for m in retry], ["user", "assistant", "user"])
        self.assertIn("campo desconhecido 'net_debt'", retry[2]["content"])
        self.assertEqual(self.features(), ["column", "column"])
        cost1 = ai.cost_of(ai.cheapest_model(), {"input_tokens": 600, "output_tokens": 60})
        self.assertLess(cost1, C.RETRY_BELOW_USD)
        self.assertAlmostEqual(d["cost"], round(2 * cost1, 5), places=5)

    def test_invalid_twice_is_not_ok_with_the_parser_message(self):
        bad = {**GOOD, "formula": "net_debt / ebitda"}
        d = self.run_draft([reply(bad), reply(bad)])
        self.assertFalse(d["ok"])
        self.assertIn("campo desconhecido 'net_debt'", d["reason"])
        self.assertIn("net_debt_ebitda", d["nearest"])
        self.assertEqual(len(self.sent), 2)                                        # never a third call
        self.example = d

    def test_no_retry_when_the_first_call_was_not_cheap(self):
        bad = {**GOOD, "formula": "pe +"}
        d = self.run_draft([reply(bad, inp=60_000)])
        self.assertFalse(d["ok"])
        self.assertEqual(len(self.sent), 1)
        self.assertIn("esperado", d["reason"])

    def test_garbled_and_refused_answers(self):
        d = self.run_draft([reply("Claro! ```json\n" + json.dumps(GOOD) + "\n```")])
        self.assertTrue(d["ok"])                                                  # JSON inside prose still read
        d = self.run_draft([reply("not json at all")])
        self.assertEqual((d["ok"], d["nearest"]), (False, []))
        d = self.run_draft([reply("", stop="refusal")])
        self.assertFalse(d["ok"])
        self.assertIn("recusou", d["reason"])
        d = self.run_draft([reply({**GOOD, "kind": "weird", "decimals": 99, "name": ""})])
        self.assertEqual((d["kind"], d["decimals"], d["name"]), ("number", 2, "potencial até o preço-alvo"))

    def test_input_errors_and_consent(self):
        for body in ({}, {"text": "   "}, {"text": "x" * 301}):
            with self.assertRaises(ValueError):
                self.run_draft([], body)
        ai_consent(False)
        try:
            with self.assertRaises(ai.ConsentRequired):
                self.run_draft([reply(GOOD)])
        finally:
            ai_consent()
        self.assertEqual(self.sent, [])
        self.assertEqual(self.features(), [])


class ExposureTest(unittest.TestCase):
    def setUp(self):
        clear()

    def test_classes(self):
        self.assertEqual(X.table_class("monitor_formula"), X.PERSONAL)
        self.assertEqual(X.route_class(r"^/api/monitor/formulas$"), X.PERSONAL)
        self.assertEqual(X.route_class(r"^/api/monitor$"), X.PERSONAL)
        self.assertIsNotNone(ai.route_allowed("/api/monitor/formulas", {}, False))
        self.assertIsNone(ai.route_allowed("/api/monitor/formulas", {}, True))
        self.assertIsNone(ai.route_allowed("/api/monitor?tickers=PETR4&fields=pe", {}, False))  # public form
        why = ai.route_allowed("/api/monitor?tickers=PETR4&formulas=0123456789abcdef", {}, False)
        self.assertIn("formulas", why)
        self.assertIsNone(ai.route_allowed("/api/monitor?tickers=PETR4&formulas=0123456789abcdef", {}, True))
        self.assertTrue(X.listed(r"^/api/monitor$", False))
        self.assertFalse(X.listed(r"^/api/monitor/formulas$", False))

    def test_lanes(self):
        self.assertEqual(admission.classify("POST", "/api/ai/column"), admission.STREAM)
        self.assertEqual(admission.classify("POST", "/api/ai/optimize"), admission.STREAM)
        self.assertEqual(admission.classify("POST", "/api/monitor/formulas/check"), admission.GENERAL)
        self.assertEqual(admission.classify("POST", "/api/monitor/formulas"), admission.GENERAL)


if __name__ == "__main__":
    unittest.main()
