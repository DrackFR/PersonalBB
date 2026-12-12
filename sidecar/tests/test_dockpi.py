"""KPI / GUID / COV / CL / IFS: the AI reading of a company's documents and its checks (dockpi.py)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import copy
import json
import unittest
from unittest import mock

from personalbb_worker import ai, config, dockpi as D, store

URL = "https://www.rad.cvm.gov.br/ENET/frmDownloadDocumento.aspx?doc=1"
URL2 = "https://www.rad.cvm.gov.br/ENET/frmDownloadDocumento.aspx?doc=2"
DOCS = {"security": {"ticker": "SMFT3", "name": "Smartfit"}, "items": [
    {"url": URL, "date": "2026-11-05", "reference": "2026-09-30", "title": "Press-release 3T26", "kind": "release", "source": "CVM"},
    {"url": URL2, "date": "2026-08-06", "reference": "2026-06-30", "title": "Press-release 2T26", "kind": "release", "source": "CVM"}]}
TEXT2 = "A companhia encerrou o segundo trimestre com 1.698 academias em 14 países, com forte expansão orgânica no período."


def answer(payload: dict, cost: float = 0.004) -> dict:
    return {"content": [{"type": "text", "text": json.dumps(payload)}], "stop_reason": "end_turn", "_cost": cost}


def loaded(text: str) -> dict:
    return {"sha256": "ab" * 32, "chars": len(text), "blocks": [{"id": f"b{i}", "text": p} for i, p in enumerate(text.split("\n")) if p.strip()]}


class Checks(unittest.TestCase):
    def test_numbers_both_notations(self):
        self.assertIn(1743.0, D.numbers_in("com 1.743 academias"))
        self.assertIn(1743.0, D.numbers_in("with 1,743 gyms"))
        self.assertIn(5.2, D.numbers_in("5,2 milhões"))
        self.assertIn(12.5, D.numbers_in("up 12.5% year over year"))
        self.assertEqual(D.numbers_in("sem números"), set())
        self.assertIn(17.0, D.numbers_in("unidades em 1 7 países"))          # a PDF's stray space inside a number
        self.assertIn(2.3, D.numbers_in("Receita líquida atingiu R$2, 3 BI"))
        self.assertNotIn(20252026.0, D.numbers_in("entre 2025 e 2026"))

    def test_stated_only_when_quoted(self):
        nums = D.numbers_in("ficou em 1,8x, abaixo do limite contratual de 3,0x")
        self.assertEqual(D.stated(1.8, nums), 1.8)
        self.assertEqual(D.stated(-1.8, nums), -1.8)      # the sign may be written as words or parentheses
        self.assertIsNone(D.stated(2.5, nums))
        self.assertIsNone(D.stated(None, nums))
        self.assertIsNone(D.stated(True, nums))
        self.assertIsNone(D.stated(float("nan"), nums))

    def test_quote_must_be_in_the_text(self):
        sq = D._dense(D.FIXTURE_TEXT)
        pdf = D._dense("Rede de academias com s ólido crescimento, totalizando 2.259 unidades em 1 7 países")
        self.assertTrue(D.quote_found("sólido crescimento, totalizando 2.259 unidades em 17 países", pdf))   # a PDF's stray spaces
        self.assertTrue(D.quote_found("a companhia ENCERROU o trimestre com 1.743 academias", sq))   # case and punctuation aside
        self.assertTrue(D.quote_found("Iniciamos operacoes no Marrocos", sq))                       # accents aside
        self.assertFalse(D.quote_found("encerrou o trimestre com 1.800 academias", sq))
        self.assertFalse(D.quote_found("1.743", sq))                                                 # too short to prove anything

    def test_period(self):
        for ok in ("2026-Q3", "2026", "2026-H1", "2026-09", "2026-09-30", "2026-q3"):
            self.assertEqual(D.clean_period(ok), ok.upper())
        for bad in ("3T26", "Q3 2026", "", None, "1800", "2026-Q5"):
            self.assertIsNone(D.clean_period(bad))

    def test_verify_keeps_only_what_the_text_states(self):
        facts, dropped = D.verify(D.FIXTURE_ANSWER, D.FIXTURE_TEXT)
        self.assertEqual(dropped, 1)                                 # the Chile row quotes a sentence that is not there
        self.assertEqual([(k["scope"], k["value"]) for k in facts["kpis"] if k["key"] == "units"], [(None, 1743.0), ("Brasil", 812.0), ("México", 421.0)])
        self.assertEqual(facts["guidance"][0]["low"], 280.0)
        self.assertEqual(facts["guidance"][0]["status"], "reiterated")
        self.assertEqual(facts["events"][0]["where"], "Marrocos")
        self.assertEqual((facts["covenants"][0]["limit"], facts["covenants"][0]["actual"]), (3.0, 1.8))
        self.assertEqual(facts["litigation"][0]["amount"], 215.0)
        self.assertEqual(len(facts["takeaways"]), 1)

    def test_verify_drops_numbers_the_quote_does_not_state(self):
        a = copy.deepcopy(D.FIXTURE_ANSWER)
        a["kpis"] = [{**a["kpis"][0], "value": 1800}]                # real quote, invented number: a KPI needs its number
        a["covenants"][0]["limit"] = 4.0                             # real quote, wrong limit: the row stays, the number goes
        a["events"][0]["where"] = "Egito"                            # a place the document never names
        a["litigation"] = [{"matter": "x", "amount": None, "unit": None, "likelihood": "certain", "quote": a["litigation"][0]["quote"]}]
        facts, dropped = D.verify(a, D.FIXTURE_TEXT)
        self.assertEqual(facts["kpis"], [])
        self.assertEqual(dropped, 1)
        self.assertIsNone(facts["covenants"][0]["limit"])
        self.assertEqual(facts["covenants"][0]["actual"], 1.8)
        self.assertIsNone(facts["events"][0]["where"])
        self.assertEqual(facts["litigation"][0]["likelihood"], "unknown")

    def test_verify_survives_a_malformed_answer(self):
        facts, dropped = D.verify({"kpis": "x", "events": [None, 3, {"quote": ""}], "guidance": None}, D.FIXTURE_TEXT)
        self.assertEqual(sum(len(v) for v in facts.values()), 0)
        self.assertEqual(dropped, 3)
        self.assertEqual(D.verify([], D.FIXTURE_TEXT)[1], 0)


class Documents(unittest.TestCase):
    def test_doc_kind(self):
        k = D.doc_kind
        self.assertEqual(k({"category": "Dados Econômico-Financeiros", "type": "Press-release", "subject": "3T26"}), "release")
        self.assertEqual(k({"category": "Dados Econômico-Financeiros", "type": "Apresentações a analistas/agentes do mercado"}), "presentation")
        self.assertEqual(k({"category": "Fato Relevante", "type": "", "subject": "Aquisição"}), "event")
        self.assertEqual(k({"category": "Comunicado ao Mercado", "subject": "Prévia operacional do 3T26"}), "event")
        self.assertIsNone(k({"category": "Comunicado ao Mercado", "subject": "Esclarecimentos sobre questionamentos"}))
        self.assertIsNone(k({"category": "Assembleia", "type": "AGO", "subject": "Edital"}))
        self.assertIsNone(k({"category": "Dados Econômico-Financeiros", "type": "Relatório de Agência de Rating", "subject": "Moody's"}))
        self.assertEqual(k({"category": "10-Q", "type": "10-Q", "src": "SEC"}), "report")
        self.assertEqual(k({"category": "8-K", "type": "8-K", "src": "SEC"}), "event")
        self.assertIsNone(k({"category": "Reuters", "subject": "press release on results", "src": "Finnhub"}))

    def test_latest_prefers_release_or_report(self):
        items = [{"kind": "event", "url": "a"}, {"kind": "presentation", "url": "b"}, {"kind": "release", "url": "c"}]
        self.assertEqual(D.latest(items)["url"], "c")
        self.assertEqual(D.latest(items[:2])["url"], "b")
        self.assertIsNone(D.latest([]))

    def test_documents_from_the_filing_list(self):
        from personalbb_worker import app
        rows = {"": {"security": {"ticker": "SMFT3"}, "year": 2026, "items": [
            {"delivered": "2026-11-05", "reference": "2026-09-30", "category": "Dados Econômico-Financeiros", "type": "Press-release", "subject": "3T26", "link": URL},
            {"delivered": "2026-10-01", "category": "Assembleia", "type": "AGE", "subject": "Ata", "link": URL + "9"},
            {"delivered": "2026-09-01", "category": "Fato Relevante", "type": "", "subject": "x", "link": "http://insecure"}]},
            "2025": {"items": [{"delivered": "2025-11-06", "category": "Dados Econômico-Financeiros", "type": "Press-release", "subject": "3T25", "link": URL2},
                               {"delivered": "2025-11-06", "category": "Dados Econômico-Financeiros", "type": "Press-release", "subject": "dup", "link": URL2}]}}
        with mock.patch.object(app, "h_docs", side_effect=lambda q, t: rows[q.get("year", "")]):
            d = D.documents("smft3")
        self.assertEqual([x["url"] for x in d["items"]], [URL, URL2])
        self.assertEqual(d["items"][0]["source"], "CVM")
        with self.assertRaises(ValueError):
            D.documents("../etc")

    def test_select_text_fits_or_picks_the_relevant_paragraphs(self):
        blocks = [{"text": p} for p in D.FIXTURE_TEXT.split("\n")]
        self.assertIn("Marrocos", D.select_text(blocks))
        filler = [{"text": "Texto institucional sem relação com a operação. " * 20} for _ in range(400)]
        long = [{"text": "Destaques do trimestre"}, *filler, {"text": "Encerramos com 1.743 academias em 15 países."}, *filler]
        out = D.select_text(long, limit=30_000)
        self.assertLessEqual(len(out), 30_000)
        self.assertTrue(out.startswith("Destaques do trimestre"))
        self.assertIn("1.743 academias", out)


class Reading(unittest.TestCase):
    def setUp(self):
        store.db().execute("DELETE FROM kv WHERE k LIKE 'dockpi:%'")
        store.db().commit()
        D._running.clear()

    def run_read(self, payload, text=D.FIXTURE_TEXT, **kw):
        from personalbb_worker import docsearch
        with mock.patch.object(D, "documents", return_value=DOCS), mock.patch.object(docsearch, "load", return_value=loaded(text)), \
                mock.patch.object(ai, "_key", return_value="k"), mock.patch.object(ai, "require_consent"), \
                mock.patch.object(ai, "call", return_value=answer(payload)) as call, mock.patch.object(config, "MODE", "live"):
            return D.read("SMFT3", **kw), call

    def test_read_stores_checked_facts_and_does_not_read_twice(self):
        rec, call = self.run_read(D.FIXTURE_ANSWER)
        self.assertEqual(call.call_count, 1)
        feature, req = call.call_args.args[:2]
        self.assertEqual(feature, "kpi_extract")
        self.assertEqual(req["output_config"]["format"]["type"], "json_schema")
        self.assertIn("1.743 academias", req["messages"][0]["content"])
        self.assertEqual((rec["kept"], rec["dropped"], rec["period"], rec["url"]), (11, 1, "2026-Q3", URL))
        self.assertEqual(rec["cost"], 0.004)
        again, call2 = self.run_read(D.FIXTURE_ANSWER)
        self.assertTrue(again["cached"])
        self.assertEqual(call2.call_count, 0)
        _, call3 = self.run_read(D.FIXTURE_ANSWER, force=True)
        self.assertEqual(call3.call_count, 1)

    def test_view_merges_documents_into_a_history(self):
        self.run_read(D.FIXTURE_ANSWER)
        older = {"period": "2026-Q2", "guidance": [], "events": [], "covenants": [], "litigation": [], "takeaways": [], "kpis": [
            {"key": "units", "label": "Academias", "value": 1698, "unit": "academias", "period": "2026-Q2", "basis": "stock", "scope": None,
             "quote": "A companhia encerrou o segundo trimestre com 1.698 academias em 14 países"},
            {"key": "countries", "label": "Países", "value": 14, "unit": "países", "period": None, "basis": "stock", "scope": None,
             "quote": "A companhia encerrou o segundo trimestre com 1.698 academias em 14 países"}]}
        self.run_read(older, text=TEXT2 + "\n" + "Sem mais informações relevantes neste parágrafo. " * 12, url=URL2)
        with mock.patch.object(D, "documents", return_value=DOCS), mock.patch.object(config, "MODE", "live"), \
                mock.patch.object(ai, "call") as call:
            v = D.view("SMFT3")
        self.assertEqual(call.call_count, 0)                         # the GET never spends
        self.assertEqual(v["readings"], 2)
        self.assertEqual([d["read"] for d in v["documents"]], [True, True])
        self.assertEqual(v["ai"]["state"], "ready")
        units = next(k for k in v["kpis"] if k["key"] == "units" and not k["scope"])
        self.assertEqual([(p["period"], p["value"]) for p in units["series"]], [("2026-Q2", 1698.0), ("2026-Q3", 1743.0)])
        self.assertEqual((units["value"], units["change"], units["source"]["url"]), (1743.0, 45.0, URL))
        ctry = next(k for k in v["kpis"] if k["key"] == "countries")
        self.assertEqual([p["period"] for p in ctry["series"]], ["2026-Q2", "2026-Q3"])   # the document's period fills a missing one
        names = {c["name"]: c for c in v["countries"]}
        self.assertEqual(names["Brasil"]["units"], 812.0)
        self.assertTrue(names["Marrocos"]["new"])
        with mock.patch.object(config, "MODE", "live"):
            ind = D.industry("units")
        self.assertEqual([(r["ticker"], r["value"], r["points"]) for r in ind["rows"]], [("SMFT3", 1743.0, 2)])
        with self.assertRaises(ValueError):
            D.industry("nope")

    def test_disabled_without_key_or_consent(self):
        with mock.patch.object(D, "documents", return_value=DOCS), mock.patch.object(config, "MODE", "live"):
            with mock.patch.object(ai, "_key", side_effect=ValueError("sem chave")), mock.patch.object(ai, "call") as call:
                self.assertEqual(D.read("SMFT3"), {"disabled": "sem chave"})
                self.assertEqual(D.view("SMFT3")["ai"], {"state": "disabled", "reason": "sem chave"})
                self.assertEqual(call.call_count, 0)
            with mock.patch.object(ai, "_key", return_value="k"), mock.patch.object(ai, "consent", return_value={"given": False}):
                self.assertEqual(D.view("SMFT3")["ai"]["state"], "disabled")
            with mock.patch.object(ai, "_key", return_value="k"), mock.patch.object(ai, "consent", return_value={"given": True}):
                self.assertEqual(D.view("SMFT3")["ai"], {"state": "missing"})

    def test_failure_is_recorded_and_refusal_or_bad_json_raise(self):
        from personalbb_worker import docsearch
        with mock.patch.object(D, "documents", return_value=DOCS), mock.patch.object(docsearch, "load", return_value=loaded(D.FIXTURE_TEXT)), \
                mock.patch.object(ai, "_key", return_value="k"), mock.patch.object(ai, "require_consent"), mock.patch.object(config, "MODE", "live"):
            with mock.patch.object(ai, "call", side_effect=ValueError("limite diário")):
                with self.assertRaises(ValueError):
                    D.read("SMFT3")
            self.assertEqual(D._running, {})
            with mock.patch.object(ai, "consent", return_value={"given": True}):
                st = D.view("SMFT3")["ai"]
            self.assertEqual((st["state"], st["error"]), ("error", "limite diário"))
            self.assertEqual(D.records("SMFT3"), [])
            with mock.patch.object(ai, "call", return_value={"content": [], "stop_reason": "refusal"}):
                with self.assertRaises(ValueError):
                    D.read("SMFT3")
            with mock.patch.object(ai, "call", return_value={"content": [{"type": "text", "text": "not json"}]}):
                with self.assertRaises(ValueError):
                    D.read("SMFT3")

    def test_unreadable_document_is_not_sent(self):
        rec, call = self.run_read(D.FIXTURE_ANSWER, text="scan")
        self.assertEqual(call.call_count, 0)
        self.assertEqual((rec["kept"], rec["cost"]), (0, 0))

    def test_unknown_url_and_no_documents(self):
        with mock.patch.object(D, "documents", return_value=DOCS):
            with self.assertRaises(LookupError):
                D.read("SMFT3", url="https://www.sec.gov/other")
        with mock.patch.object(D, "documents", return_value={"security": {}, "items": []}):
            with self.assertRaises(LookupError):
                D.read("SMFT3")


class Figures(unittest.TestCase):
    def setUp(self):
        store.db().execute("DELETE FROM kv WHERE k LIKE 'dockpi:%'")
        store.db().commit()
        D._running.clear()

    def test_verify_figures_marks_checked_and_drops_what_cannot_stand(self):
        items, dropped = D.verify_figures(D.FIXTURE_FIGURES, 3, D.FIXTURE_PAGES)
        self.assertEqual(dropped, 2)                                  # the axis estimate and the page outside the file
        units = {i["period"]: i for i in items if i["key"] == "units"}
        self.assertEqual(units["2025-Q3"]["checked"], "page_text")   # 1.453 is in the text layer of page 2
        self.assertEqual(units["2026-Q3"]["checked"], "figure")      # 1.700 is not
        self.assertTrue(units["2025-Q3"]["title_found"])
        members = next(i for i in items if i["key"] == "members")
        self.assertEqual((members["value"], members["checked"]), (4.9, "figure"))
        obs = next(i for i in items if i["kind"] == "observation")
        self.assertIsNone(obs["value"])
        self.assertEqual(D.verify_figures({"figures": [{"page": True, "figure": "x", "kind": "kpi"}, "junk"]}, 3, {})[1], 2)
        self.assertEqual(D.verify_figures(None, 3, {}), ([], 0))

    def test_text_wins_and_figures_fill_the_history(self):
        m = D.merged([D.fixture_record("SMFT3")])
        units = next(k for k in m["kpis"] if k["key"] == "units" and not k["scope"])
        self.assertEqual([(p["period"], p["value"], p["via"]) for p in units["series"]],
                         [("2025-Q3", 1453.0, "figure"), ("2025-Q4", 1529.0, "figure"), ("2026-Q1", 1611.0, "figure"),
                          ("2026-Q2", 1698.0, "figure"), ("2026-Q3", 1743.0, "text")])    # the figure's 1.700 loses to the text's 1.743
        self.assertEqual((units["via"], units["change"]), ("text", 45.0))
        members = next(k for k in m["kpis"] if k["key"] == "members")
        self.assertEqual([p["via"] for p in members["series"]], ["figure", "text"])
        self.assertEqual(members["series"][0]["checked"], "figure")
        self.assertEqual(len(m["figures"]), 7)

    def run_figures(self, payload, pages=3, data=b"%PDF-1.7 fake", **kw):
        from personalbb_worker import docsearch
        blocks = [{"id": f"b{p}", "text": t, "page": p} for p, t in D.FIXTURE_PAGES.items()]
        with mock.patch.object(D, "documents", return_value=DOCS), mock.patch.object(D, "_pdf", return_value=(data, pages)), \
                mock.patch.object(docsearch, "load", return_value={"blocks": blocks}), mock.patch.object(ai, "_key", return_value="k"), \
                mock.patch.object(ai, "require_consent"), mock.patch.object(ai, "call", return_value=answer(payload, 0.012)) as call, \
                mock.patch.object(config, "MODE", "live"):
            return D.read_figures("SMFT3", URL, **kw), call

    def test_read_figures_sends_the_pdf_once_and_stores_beside_the_text_reading(self):
        rec, call = self.run_figures(D.FIXTURE_FIGURES)
        feature, req = call.call_args.args[:2]
        self.assertEqual(feature, "kpi_figures")
        content = req["messages"][0]["content"]
        self.assertEqual(content[0]["type"], "document")
        self.assertEqual(content[0]["source"]["media_type"], "application/pdf")
        self.assertNotIn("citations", content[0])                     # incompatible with the JSON schema output
        self.assertEqual((rec["kept"], rec["dropped"], rec["cost"], rec["pages"]), (7, 2, 0.012, 3))
        again, call2 = self.run_figures(D.FIXTURE_FIGURES)
        self.assertTrue(again["cached"])
        self.assertEqual(call2.call_count, 0)
        # the figure pass joins the text reading of the same document
        from personalbb_worker import docsearch
        self.assertEqual(D.records("SMFT3"), [])                      # no text reading yet: nothing listed
        with mock.patch.object(D, "documents", return_value=DOCS), mock.patch.object(docsearch, "load", return_value=loaded(D.FIXTURE_TEXT)), \
                mock.patch.object(ai, "_key", return_value="k"), mock.patch.object(ai, "require_consent"), \
                mock.patch.object(ai, "call", return_value=answer(D.FIXTURE_ANSWER)), mock.patch.object(config, "MODE", "live"):
            D.read("SMFT3")
            v = D.view("SMFT3")
        self.assertEqual(v["documents"][0]["figures"]["kept"], 7)
        self.assertEqual(len(v["figures"]), 7)

    def test_too_large_disabled_and_unknown_document(self):
        with self.assertRaises(ValueError):
            self.run_figures(D.FIXTURE_FIGURES, pages=D.FIG_MAX_PAGES + 1)
        st = D._get(D.fig_key(URL))
        self.assertIn("error", st)
        with mock.patch.object(D, "documents", return_value=DOCS), mock.patch.object(ai, "_key", side_effect=ValueError("sem chave")), \
                mock.patch.object(ai, "call") as call:
            self.assertEqual(D.read_figures("SMFT3", URL), {"disabled": "sem chave"})
            self.assertEqual(call.call_count, 0)
        with mock.patch.object(D, "documents", return_value=DOCS):
            with self.assertRaises(LookupError):
                D.read_figures("SMFT3", "https://www.sec.gov/x")

    def test_estimate_spends_nothing(self):
        with mock.patch.object(D, "_pdf", return_value=(b"x" * 1000, 40)), mock.patch.object(ai, "call") as call:
            e = D.figures_estimate("SMFT3", URL)
        self.assertEqual(call.call_count, 0)
        self.assertEqual((e["pages"], e["tokens_est"], e["allowed"]), (40, 40 * D.FIG_TOKENS_PER_PAGE + 2_000, True))
        self.assertGreater(e["usd_max"], 0)
        with mock.patch.object(config, "MODE", "live"), mock.patch.object(D, "figures_estimate", return_value={"pages": 1}) as est:
            self.assertEqual(D.h_figures({"ticker": "SMFT3", "url": URL, "estimate": 1}), {"pages": 1})
            est.assert_called_once()
        with mock.patch.object(config, "MODE", "live"):
            with self.assertRaises(ValueError):
                D.h_figures({"ticker": "SMFT3"})

    def test_failed_rereading_keeps_the_paid_record(self):
        self.run_figures(D.FIXTURE_FIGURES)
        with self.assertRaises(ValueError):
            self.run_figures(D.FIXTURE_FIGURES, pages=D.FIG_MAX_PAGES + 1, force=True)
        st = D._get(D.fig_key(URL))
        self.assertNotIn("error", st)
        self.assertEqual(st["kept"], 7)
        self.assertIn("120", st["last_error"])
        again, call = self.run_figures(D.FIXTURE_FIGURES)
        self.assertTrue(again["cached"])                              # still a good record: no new call
        self.assertEqual(call.call_count, 0)

    def test_figure_without_period_stays_out_of_the_history(self):
        rec = D.fixture_record("SMFT3")
        extra = {"page": 2, "figure": "Academias 9M26", "kind": "kpi", "key": "units_opened", "label": "Aberturas", "value": 210.0,
                 "unit": "academias", "period": None, "basis": "flow", "scope": None, "text": None, "checked": "figure", "title_found": False}
        rec["figures"] = {**rec["figures"], "items": [*rec["figures"]["items"], extra]}
        m = D.merged([rec])
        opened = [p for k in m["kpis"] if k["key"] == "units_opened" for p in k["series"]]
        self.assertNotIn(210.0, [p["value"] for p in opened])
        self.assertIn(210.0, [f["value"] for f in m["figures"]])     # still listed among the figures

    def test_industry_marks_figure_values(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            rows = D.industry("units")["rows"]
        self.assertTrue(rows)
        self.assertTrue(all(r["via"] in ("text", "figure") for r in rows))
        self.assertTrue(all("checked" in r for r in rows if r["via"] == "figure"))


class Fixtures(unittest.TestCase):
    def test_fixture_view_and_routes(self):
        with mock.patch.object(config, "MODE", "fixtures"), mock.patch.object(ai, "call") as call:
            v = D.h_view({}, "smft3")
            self.assertTrue(v["fixture"])
            self.assertEqual(next(k for k in v["kpis"] if k["key"] == "units" and not k["scope"])["value"], 1743.0)
            self.assertEqual(v["guidance"][0]["high"], 300.0)
            self.assertEqual(D.h_read({"ticker": "SMFT3"}), {"disabled": "modo fixtures / fixtures mode"})
            self.assertEqual(D.h_industry({"key": "members"})["rows"][0]["value"], 5.2)
            self.assertEqual(call.call_count, 0)
        json.dumps(v)

    def test_schema_is_closed(self):
        def walk(s):
            if s.get("type") == "object":
                self.assertFalse(s["additionalProperties"])
                self.assertEqual(sorted(s["required"]), sorted(s["properties"]))
                for p in s["properties"].values():
                    walk(p)
            elif s.get("type") == "array":
                walk(s["items"])
        walk(D.SCHEMA)
        self.assertEqual(set(D.SCHEMA["properties"]), {"period", *D.KINDS})


if __name__ == "__main__":
    unittest.main()
