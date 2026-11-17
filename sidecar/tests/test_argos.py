"""ARGOS (argos.py): the thesis monitor's signals, evidence counts and the AI check — offline, prices, public routes
and the model stubbed."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import math
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import ai, apidoc, app, argos as A, decisions, salt, store, thesis

TODAY = "2026-10-28"


class Prices:
    """prices_fn stand-in: 200 daily bars ending TODAY around `base` with a small zig-zag, the last `tail` closes set
    by hand."""

    def __init__(self, base=16.0, tail=()):
        self.base, self.tail = base, list(tail)

    def __call__(self, ticker):
        end = date.fromisoformat(TODAY)
        closes = [self.base * (1 + 0.004 * (1 if i % 2 else -1)) for i in range(200)]
        if self.tail:
            closes[-len(self.tail):] = self.tail
        bars = [{"date": (end - timedelta(days=199 - i)).isoformat(), "close": c, "adj_close": c, "volume": 1e6} for i, c in enumerate(closes)]
        return {"security": {"ticker": ticker}, "bars": bars, "sources": ["test"]}


def ev(news=(), docs=()):
    return lambda t: {"news": [{"date": d, "title": x, "publisher": "Valor", "url": f"https://n/{i}"} for i, (d, x) in enumerate(news)],
                      "docs": [{"date": d, "category": "Fato Relevante", "title": x, "url": f"https://d/{i}"} for i, (d, x) in enumerate(docs)],
                      "errors": []}


class Base(unittest.TestCase):
    def setUp(self):
        conn = store.db()
        salt._db(), thesis._db(), decisions._db()
        for tbl in ("salt_rule", "salt_trigger", "thesis", "decision"):
            conn.execute(f"DELETE FROM {tbl}")
        conn.execute("DELETE FROM kv WHERE k LIKE 'argos:%'")
        conn.commit()
        for target in ((thesis, "today"),):
            p = mock.patch.object(*target, return_value=TODAY)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(A.kvcache, "cached", side_effect=lambda key, ttl, fetch: (fetch(), "2026-10-28T12:00:00+00:00", False))
        p.start()
        self.addCleanup(p.stop)
        self.p = Prices()

    def mk(self, prices=None, **kw):
        th = {"ticker": "petr4", "title": "Petro barata", "side": "long", "target": 20, "inval_price": 14, "horizon": "2027-06-30",
              "conviction": 4, "body": "FCF alto; dividendos sustentados pelo caixa.", "inval_text": "corte do dividendo",
              "catalysts": [{"date": "2026-11-05", "text": "Resultado 3T"}], **kw}
        return thesis.op({"op": "create", "thesis": th}, prices or self.p)["thesis"]

    def row(self, prices=None, evidence_fn=None):
        d = A.monitor(prices or self.p, evidence_fn or ev())
        return d["theses"][0], d


class PriceFacts(unittest.TestCase):
    def test_changes_volatility_and_z(self):
        bars = [("d", 0, 100.0 * (1.01 if i % 2 else 1.0)) for i in range(150)] + [("d", 0, 100.0), ("d", 0, 90.0)]
        pf = A.price_facts(bars, "long")
        self.assertAlmostEqual(pf["chg5"], 90.0 / bars[-6][2] - 1)
        self.assertTrue(0.009 < pf["vol_d"] < 0.02)
        self.assertLess(pf["z5"], -3)
        self.assertAlmostEqual(pf["off_high"], 90.0 / 101.0 - 1)
        self.assertEqual(A.price_facts(bars[:4], "long")["chg5"], None)        # too short: nothing invented
        flat = [("d", 0, 50.0)] * 60
        self.assertIsNone(A.price_facts(flat, "long")["z5"])                    # no volatility, no z


class Signals(Base):
    def test_quiet_thesis_has_only_what_is_due(self):
        self.mk()
        r, d = self.row()
        self.assertEqual([s["id"] for s in r["signals"]], ["catalyst_soon"])
        self.assertEqual((r["level"], d["counts"]["info"], d["count"]), ("info", 1, 1))
        self.assertIsNone(r["check"])

    def test_levels_near_and_breached(self):
        self.mk(target=16.5, inval_price=15.5)
        ids = {s["id"]: s for s in self.row()[0]["signals"]}
        self.assertEqual((ids["inval_near"]["level"], ids["target_near"]["level"]), ("alert", "watch"))
        low = Prices(tail=[13.0])
        ids = {s["id"]: s for s in self.row(low)[0]["signals"]}
        self.assertIn("inval_hit", ids)
        self.assertNotIn("inval_near", ids)
        high = Prices(tail=[17.0])
        self.assertIn("target_hit", {s["id"] for s in self.row(high)[0]["signals"]})

    def test_short_side_reads_moves_the_other_way(self):
        self.mk(side="short", target=10, inval_price=25)
        up = Prices(tail=[16.0, 16.4, 16.9, 17.5, 18.2, 19.0])
        sig = next(s for s in self.row(up)[0]["signals"] if s["id"].startswith("move"))
        self.assertEqual(sig["level"], "alert")                 # a sharp rise is against a short
        self.assertIn("against", sig["en"])
        self.assertIn("against", {s["id"] for s in self.row(up)[0]["signals"]})   # and it is -10% or worse since entry

    def test_horizon_catalysts_and_staleness(self):
        self.mk(horizon="2026-11-10", catalysts=[{"date": "2026-10-01", "text": "Atrasado"}, {"date": "2026-10-30", "text": "Perto"}])
        ids = {s["id"] for s in self.row()[0]["signals"]}
        self.assertTrue({"horizon_soon", "catalyst_late", "catalyst_soon"} <= ids)
        store.db().execute("UPDATE thesis SET horizon='2026-10-01', updated_at='2026-05-01T00:00:00+00:00'")
        store.db().commit()
        ids = {s["id"] for s in self.row()[0]["signals"]}
        self.assertTrue({"horizon_past", "stale"} <= ids)

    def test_evidence_counts_start_at_the_last_touch(self):
        self.mk()
        store.db().execute("UPDATE thesis SET updated_at='2026-10-20T00:00:00+00:00'")
        store.db().commit()
        r, _ = self.row(evidence_fn=ev(news=[("2026-10-27", "novo"), ("2026-10-10", "velho")],
                                       docs=[("2026-10-21", "a"), ("2026-10-22", "b"), ("2026-10-23", "c"), ("2026-09-01", "z")]))
        self.assertEqual((r["evidence"]["since"], r["evidence"]["news_new"], r["evidence"]["filings_new"]), ("2026-10-20", 1, 3))
        ids = {s["id"]: s["level"] for s in r["signals"]}
        self.assertEqual((ids["filings"], ids["news"]), ("watch", "info"))
        # a stored check moves the start to its day
        store.kv_set(A._ai_key(r["id"]), json.dumps({"at": "2026-10-26T10:00:00+00:00", "status": "intact", "thesis_updated_at": "2026-10-20T00:00:00+00:00"}))
        r, _ = self.row(evidence_fn=ev(news=[("2026-10-27", "novo")], docs=[("2026-10-21", "a")]))
        self.assertEqual((r["evidence"]["since"], r["evidence"]["news_new"], r["evidence"]["filings_new"]), ("2026-10-26", 1, 0))
        self.assertFalse(r["check"]["outdated"])

    def test_order_closed_theses_and_failing_prices(self):
        a = self.mk(ticker="AAAA3")
        b = self.mk(ticker="BBBB3", target=16.2, inval_price=15.8)
        c = self.mk(ticker="CCCC3")
        thesis.op({"op": "status", "id": c["id"], "status": "encerrada"}, self.p)
        d = A.monitor(self.p, ev())
        self.assertEqual([r["id"] for r in d["theses"]], [b["id"], a["id"]])       # most attention first; closed ones are out
        self.assertGreater(d["theses"][0]["attention"], d["theses"][1]["attention"])

        def boom(t):
            raise LookupError("sem preços")
        r = A.monitor(boom, ev())["theses"][0]
        self.assertIn("no_price", {s["id"] for s in A.monitor(boom, ev())["theses"][0]["signals"]})
        self.assertIsNone(r["price"])

    def test_evidence_failure_is_a_gap_not_an_error(self):
        self.mk()

        def boom(t):
            raise RuntimeError("feed fora")
        r, _ = self.row(evidence_fn=boom)
        self.assertEqual(r["evidence"]["news_new"], 0)
        self.assertTrue(r["evidence"]["errors"])


REPLY = {"status": "weakened", "summary": "s", "invalidation_met": "no", "invalidation_why": "w",
         "points_for": [{"text": "caixa", "cites": ["E1", "e3", "E99"]}],
         "points_against": [{"text": "sem fonte", "cites": ["E77"]}, {"text": "", "cites": ["E1"]}],
         "catalysts": [{"catalyst": "Resultado 3T", "happened": "maybe", "cites": ["E2"]}],
         "unknowns": ["payout"], "next_check": "ler o release"}


class Check(Base):
    def setUp(self):
        super().setUp()
        self.th = self.mk()
        self.msg = {"content": [{"type": "text", "text": json.dumps(REPLY)}], "_cost": 0.02, "stop_reason": "end_turn"}

    def allow(self, on=True):
        return mock.patch.object(A.ai, "settings", return_value={**ai.DEFAULTS, "allow_portfolio": on})

    def test_disabled_without_key_consent_or_permission(self):
        with mock.patch.object(A.ai, "call") as call:
            with mock.patch.object(A.ai, "_key", side_effect=ValueError("sem chave de teste")):
                self.assertIn("sem chave", A.check(self.th["id"])["disabled"])
            with mock.patch.object(A.ai, "_key", return_value="k"), mock.patch.object(A.ai, "require_consent", side_effect=ai.ConsentRequired()):
                self.assertIn("disabled", A.check(self.th["id"]))
            with mock.patch.object(A.ai, "_key", return_value="k"), mock.patch.object(A.ai, "require_consent"), self.allow(False):
                out = A.check(self.th["id"], prices_fn=self.p, evidence_fn=ev(news=[("2026-10-27", "x")]))
                self.assertEqual(out["needs"], "allow_portfolio")
            call.assert_not_called()                                   # the thesis text never left

    def test_check_sends_thesis_and_evidence_and_cleans_citations(self):
        with mock.patch.object(A.ai, "_key", return_value="k"), mock.patch.object(A.ai, "require_consent"), self.allow(), \
                mock.patch.object(A.ai, "call", return_value=self.msg) as call:
            out = A.check(self.th["id"], "en", self.p, ev(news=[("2026-10-27", "Petrobras mantém dividendo")], docs=[("2026-10-26", "Resultado")]))
        feature, req = call.call_args.args[:2]
        self.assertEqual(feature, "argos")
        user = req["messages"][0]["content"]
        self.assertIn("dividendos sustentados pelo caixa", user)       # the thesis text
        self.assertIn("corte do dividendo", user)                      # its invalidation condition
        self.assertIn("[E3] news 2026-10-27", user)                  # newest first, after the two price lines
        self.assertIn("[E4] filing 2026-10-26", user)
        self.assertIn("English", req["system"][0]["text"])
        self.assertEqual(req["output_config"]["format"]["type"], "json_schema")
        self.assertEqual(out["status"], "weakened")
        self.assertEqual(out["points_for"], [{"text": "caixa", "cites": ["E1", "E3"], "unsupported": False}])
        self.assertEqual(out["points_against"], [{"text": "sem fonte", "cites": [], "unsupported": True}])
        self.assertEqual(out["catalysts"][0]["happened"], "unknown")
        self.assertEqual([x["id"] for x in out["evidence"]][:4], ["E1", "E2", "E3", "E4"])
        self.assertEqual(out["cost"], 0.02)
        # stored, shown by the monitor, and outdated once the thesis is edited
        r, _ = self.row()
        self.assertEqual((r["check"]["status"], r["check"]["outdated"]), ("weakened", False))
        store.db().execute("UPDATE thesis SET updated_at='2099-01-01T00:00:00+00:00'")   # an edit after the check
        store.db().commit()
        self.assertTrue(A.h_check_get({}, str(self.th["id"]))["check"]["outdated"])

    def test_refusal_bad_json_closed_thesis_and_no_evidence(self):
        base = [mock.patch.object(A.ai, "_key", return_value="k"), mock.patch.object(A.ai, "require_consent"), self.allow()]
        for p in base:
            p.start()
            self.addCleanup(p.stop)
        with mock.patch.object(A.ai, "call", return_value={**self.msg, "stop_reason": "refusal"}), self.assertRaises(ValueError):
            A.check(self.th["id"], prices_fn=self.p, evidence_fn=ev())
        with mock.patch.object(A.ai, "call", return_value={"content": [{"type": "text", "text": "not json"}]}), self.assertRaises(ValueError):
            A.check(self.th["id"], prices_fn=self.p, evidence_fn=ev())
        self.assertIsNone(A.stored_check(self.th["id"]))                # nothing stored from a bad answer

        def boom(t):
            raise LookupError("sem preços")
        with mock.patch.object(A.ai, "call") as call, self.assertRaises(LookupError):
            A.check(self.th["id"], prices_fn=boom, evidence_fn=ev())
        call.assert_not_called()
        thesis.op({"op": "status", "id": self.th["id"], "status": "encerrada"}, self.p)
        with self.assertRaises(ValueError):
            A.check(self.th["id"], prices_fn=self.p, evidence_fn=ev())

    def test_body_and_evidence_are_bounded(self):
        long = self.mk(ticker="LONG3", body="x" * 20000)
        full = thesis.card(long["id"], self.p)
        self.assertLessEqual(len(A.thesis_text(full)), A.BODY_MAX + 600)
        lines = A.evidence_lines(full, None, ev(news=[("2026-10-01", f"n{i}") for i in range(80)])("LONG3"))
        self.assertEqual(len(lines), A.EVIDENCE_MAX)
        self.assertTrue(math.isfinite(A.attention(A.signals(full, None, None))))


class FilingText(Base):
    DOC = ("Petrobras - Comunicado ao Mercado sobre a remuneracao aos acionistas referente ao terceiro trimestre.\n\n"
           "A companhia informa que o Conselho aprovou o pagamento de dividendos ordinarios de R$ 1,20 por acao, sem corte em relacao ao trimestre anterior.\n\n"
           "O plano de investimentos (capex) do ano foi mantido em US$ 18,5 bilhoes, dentro da faixa divulgada anteriormente.\n\n"
           "Este paragrafo trata de assuntos administrativos sem relacao com a tese e existe apenas para ocupar espaco no documento.\n\n"
           "Informacoes adicionais sobre a assembleia geral e os procedimentos de voto a distancia estao no manual do acionista.")

    def test_terms_and_excerpt(self):
        th = {"title": "Dividendo sustentado pelo caixa", "inval_text": "corte do dividendo ou capex acima de US$ 20 bi",
              "catalysts": [{"text": "Resultado 3T"}]}
        terms = A.thesis_terms(th)
        self.assertIn("dividendo", terms)
        self.assertIn("capex", terms)
        self.assertIn("corte", terms)
        self.assertNotIn("pelo", terms)                       # stop word
        self.assertNotIn("3t", terms)                         # too short
        ex = A.excerpt(self.DOC, terms, 600)
        self.assertTrue(ex.startswith("Petrobras - Comunicado"))
        self.assertIn("sem corte", ex)                        # the paragraph that mentions the thesis's words
        self.assertIn("capex", ex)
        self.assertNotIn("assembleia geral", ex)              # an unrelated paragraph is left out
        self.assertLessEqual(len(ex), 600 + 20)
        self.assertEqual(A.excerpt("curto", terms), "curto")
        lines = "\n".join(f"linha {i} com texto suficiente para contar como conteudo do documento" for i in range(30))
        self.assertTrue(A.excerpt(lines, ["nada"], 400))      # a PDF text layer without blank lines still yields text

    def test_read_filings_picks_the_new_ones_and_reports_the_unread(self):
        th = self.mk()
        full = thesis.card(th["id"], self.p)
        e = ev(docs=[("2026-10-27", "Remuneracao"), ("2026-10-26", "Digitalizado"), ("2026-09-01", "Antigo")])("PETR4")

        def doc_fn(url):
            if url.endswith("/1"):
                return {"ok": False, "why": "sem camada de texto", "kind": "pdf"}
            return {"ok": True, "kind": "pdf", "chars": len(self.DOC), "text": self.DOC}
        read = A.read_filings(full, e, "2026-10-20", doc_fn)
        self.assertEqual([r["date"] for r in read], ["2026-10-27", "2026-10-26"])      # only those since the last touch
        self.assertEqual([r["ok"] for r in read], [True, False])
        self.assertIn("dividendos ordinarios", read[0]["excerpt"])
        self.assertEqual(read[1]["why"], "sem camada de texto")
        older = A.read_filings(full, e, "2027-01-01", doc_fn)                           # nothing new: the newest ones
        self.assertEqual(len(older), 3)
        lines = A.evidence_lines(full, None, e, read)
        kinds = [x["kind"] for x in lines]
        self.assertEqual(kinds[:2], ["price", "filing_text"])                            # the text comes before the titles
        self.assertEqual(kinds.count("filing_text"), 1)
        self.assertEqual(A.read_filings(full, ev()("PETR4"), "2026-10-20", doc_fn), [])

    def test_a_failing_download_is_an_unread_document_not_an_error(self):
        def boom(url):
            raise RuntimeError("fora do ar")
        self.assertEqual(A.doc_text("https://www.rad.cvm.gov.br/x", boom)["ok"], False)
        self.assertEqual(A.doc_text("https://evil.example/x")["ok"], False)             # not a regulator host: never fetched

    def test_check_sends_the_excerpt_and_lists_the_documents(self):
        th = self.mk()
        msg = {"content": [{"type": "text", "text": json.dumps(REPLY)}], "_cost": 0.02, "stop_reason": "end_turn"}
        with mock.patch.object(A.ai, "_key", return_value="k"), mock.patch.object(A.ai, "require_consent"), \
                mock.patch.object(A.ai, "settings", return_value={**ai.DEFAULTS, "allow_portfolio": True}), \
                mock.patch.object(A.ai, "call", return_value=msg) as call:
            out = A.check(th["id"], "en", self.p, ev(docs=[("2026-10-27", "Remuneracao")]),
                          lambda url: {"ok": True, "kind": "pdf", "chars": len(self.DOC), "text": self.DOC})
        user = call.call_args.args[1]["messages"][0]["content"]
        self.assertIn("filing_text 2026-10-27: excerpt of", user)
        self.assertIn("dividendos ordinarios de R$ 1,20", user)
        self.assertIn("filing_text", call.call_args.args[1]["system"][0]["text"])
        self.assertEqual(out["docs_read"], [{"date": "2026-10-27", "title": "Fato Relevante: Remuneracao", "url": "https://d/0", "ok": True,
                                             "chars": len(self.DOC), "why": None}])


class Routes(unittest.TestCase):
    def test_routes_are_registered_and_documented(self):
        self.assertEqual(apidoc.audit([A]), [])
        if "argos" in app.ROUTE_MODULES:
            paths = [p for p, _ in app.ROUTES_GET]
            self.assertIn(r"^/api/argos$", paths)

    def test_bad_id(self):
        with self.assertRaises(ValueError):
            A.h_argos_ai({"id": "x"})


if __name__ == "__main__":
    unittest.main()
