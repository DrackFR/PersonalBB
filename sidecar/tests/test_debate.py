"""ATHENA debate (debate.py): the facts pack (routes from the research report's plan, all public; numbered facts,
gaps kept, fair share), the pass order and what each prompt receives, citation checks and the unsupported mark,
disabled without key or consent, the run ceiling stopping the debate with partial results kept, one debate at a
time, storage and the GET routes, a stale "running" debate, and no personal table read during a run.

Simulated provider only: ai.request_json is replaced, nothing leaves the process."""

from _isolation import TMP as _TMP, ai_consent  # noqa: F401  (must come before personalbb_worker)

import json
import re
import sqlite3
import threading
import unittest
from unittest import mock

from personalbb_worker import ai, aibudget, ai_exposure, debate as D, store

OPUS, SONNET = "claude-opus-5-5", "claude-sonnet-5-5"
SEC = "DEMO3"


def fake_api_get(path, allow_portfolio, contract=False, how=None):
    assert allow_portfolio is False, "debates never read personal data"
    if "/api/opta/" in path:
        raise PermissionError("sem opções líquidas")
    return {"source": "FAKE", "as_of": "2026-11-13", "metadata": {"asof": "2026-11-13"}, "revenue": 100.5, "margin": 0.2,
            "rows": [{"date": f"2026-01-{i + 1:02d}", "close": 10 + i} for i in range(10)]}


BULL = {"thesis": "Revenue keeps growing.", "what_breaks": "Revenue falls.",
        "points": [{"claim": "Revenue grew", "facts": ["F1", "F2"]},
                   {"claim": "Margins widened (F3)", "facts": []},
                   {"claim": "Made-up figure", "facts": ["F999"]}]}
BEAR = {"thesis": "Debt is a risk.", "what_breaks": "Debt falls.",
        "points": [{"claim": "Debt high", "facts": ["[F2]"]}, {"claim": "No evidence here", "facts": []}]}
BULL_R = {"rebuttals": [{"target": "bear.1", "claim": "Debt is falling", "facts": ["F1"], "concede": False}],
          "summary": "Bull holds."}
BEAR_R = {"rebuttals": [{"target": "bull.9", "claim": "Not a real point", "facts": [], "concede": True}],
          "summary": "Bear holds."}
JUDGE = {"verdict": "bear", "confidence": 140, "rationale": "Debt dominates.",
         "strongest": [{"side": "bull", "ref": "bull.1", "why": "cited"},
                       {"side": "bear", "ref": "bear.1", "why": "cited"},
                       {"side": "bear", "ref": "bull.2", "why": "wrong side"}],
         "conceded": [{"side": "bear", "ref": "bull.9", "point": "x"}],
         "open_questions": ["Guidance for 2027?"],
         "would_change": [{"condition": "Net debt falls", "check": "ITR net debt < 2x EBITDA", "favours": "bull",
                           "facts": ["F1", "F9999"]}]}
ANSWERS = {"bull_open": BULL, "bear_open": BEAR, "bull_rebut": BULL_R, "bear_rebut": BEAR_R, "judge": JUDGE}


def pass_of(body: dict) -> str:
    return re.search(r'pass="(\w+)"', body["messages"][0]["content"][0]["text"]).group(1)


def text_of_req(body: dict) -> str:
    return body["messages"][0]["content"][0]["text"]


def reply(obj, model, stop="end_turn", inp=3000, out=500):
    return ({"id": "msg_x", "type": "message", "role": "assistant", "model": model, "stop_reason": stop,
             "content": [{"type": "text", "text": json.dumps(obj)}],
             "usage": {"input_tokens": inp, "output_tokens": out}}, {})


class Base(unittest.TestCase):
    def setUp(self):
        conn = aibudget._db()
        conn.execute("DELETE FROM ai_usage")
        conn.execute("DELETE FROM ai_reservation")
        conn.commit()
        D._db().execute("DELETE FROM ai_debate")
        D._db().commit()
        D._active = None
        store.kv_set("ai:settings", json.dumps({}))
        ai_consent()
        aibudget._seen.clear()
        self.key = "test-key"
        for target, name, kw in ((ai.secrets, "get", {"side_effect": lambda n: self.key if n == ai.KEY_NAME else None}),
                                 (ai, "api_get", {"side_effect": fake_api_get})):
            p = mock.patch.object(target, name, **kw)
            p.start()
            self.addCleanup(p.stop)
        self.requests: list[dict] = []
        self.lock = threading.Lock()

    def tearDown(self):
        D.join(10)
        D._active = None

    def settings(self, **kw):
        store.kv_set("ai:settings", json.dumps({**json.loads(store.kv_get("ai:settings") or "{}"), **kw}))

    def provider(self, answer=None):
        def fake(url, source, headers=None, json_body=None, timeout=600, **kw):
            with self.lock:
                self.requests.append(json_body)
            if answer is not None:
                return answer(json_body)
            return reply(ANSWERS[pass_of(json_body)], json_body["model"])
        p = mock.patch.object(ai, "request_json", side_effect=fake)
        p.start()
        self.addCleanup(p.stop)

    def run_debate(self, **body) -> dict:
        out = D.start({"ticker": SEC, "lang": "en", **body})
        self.assertEqual(out["status"], "running")
        D.join(30)
        return D.get_run({}, out["id"])


class PackTest(Base):
    def test_routes_come_from_the_report_plan_and_are_all_public(self):
        routes = D.pack_routes(SEC)
        for want in (f"/api/security/{SEC}", f"/api/fin/{SEC}?stmt=KEY", f"/api/dcfmc/{SEC}",
                     f"/api/news?ticker={SEC}&limit=40", f"/api/opta/{SEC}", f"/api/liq/stock/{SEC}"):
            self.assertIn(want, routes)
        self.assertEqual(len(routes), len(set(routes)))
        for r in routes:  # allowed without the portfolio opt-in = class public (personal and never are refused)
            self.assertIsNone(ai.route_allowed(r, {}, False), r)

    def test_pack_numbers_facts_and_keeps_gaps(self):
        pack = D.build_pack(SEC, [f"/api/security/{SEC}", f"/api/opta/{SEC}"])
        ids = [f["id"] for f in pack["facts"]]
        self.assertEqual(ids, [f"F{i + 1}" for i in range(len(ids))])
        self.assertEqual(pack["facts"][0], {"id": "F1", "route": f"/api/security/{SEC}", "key": "revenue",
                                            "value": "100.5", "source": "FAKE", "date": "2026-11-13"})
        keys = [f["key"] for f in pack["facts"]]
        self.assertIn("rows", keys)                             # "10 rows"
        self.assertIn("rows[0].close", keys)
        self.assertIn("rows[9].close", keys)                    # the last row
        self.assertNotIn("rows[5].close", keys)                 # middle rows dropped
        self.assertFalse(any(k.startswith("metadata") or k == "source" for k in keys))
        row9 = next(f for f in pack["facts"] if f["key"] == "rows[9].close")
        self.assertEqual(row9["date"], "2026-01-10")           # the row's own date
        gap = next(b for b in pack["routes"] if b["route"].startswith("/api/opta/"))
        self.assertFalse(gap["ok"])
        self.assertIn("sem opções", gap["error"])
        text = D.pack_text(pack)
        self.assertIn("<unavailable>", text)
        self.assertIn(f"[F1] /api/security/{SEC} · revenue = 100.5", text)

    def test_fair_share_when_the_pack_is_full(self):
        with mock.patch.object(D, "MAX_FACTS", 6):
            pack = D.build_pack(SEC, ["/api/security/A", "/api/prices/A", "/api/news?ticker=A"])
        self.assertEqual([b["facts"] for b in pack["routes"]], [2, 2, 2])
        self.assertTrue(pack["truncated"])
        # statements, scores, dividends and estimates take three facts a round where the others take one
        with mock.patch.object(D, "MAX_FACTS", 8):
            pack = D.build_pack(SEC, ["/api/security/A", "/api/fin/A", "/api/prices/A"])
        self.assertEqual([b["facts"] for b in pack["routes"]], [2, 5, 1])   # 1+3+1, then 1+2 fills the 8
        self.assertEqual(len(pack["facts"]), 8)

    def test_statements_become_one_fact_per_line(self):
        stmt = {"doc": "DFP", "stmt": "KEY", "escala": "MIL", "moeda": "REAL", "dt_refer": "2025-12-31", "security": {"id": "BR:X"},
                "rows": [{"code": "k05", "label": "Receita", "label_en": "Revenue", "unit": "money",
                          "values": {"FY 2025||2025-12-31": 500.0, "FY 2024||2024-12-31": 490.0}},
                         {"code": "sep4", "label": "", "values": {}},
                         {"code": "k17", "label": "Caixa operacional", "label_en": "Cash from operations", "values": {"FY 2025||2025-12-31": 120.5}},
                         {"code": "k19", "label": "FCL", "label_en": "Free cash flow", "values": {"FY 2025||2025-12-31": None}}]}
        leaves = D.statement_leaves(stmt)
        keys = [k for k, _, _ in leaves]
        self.assertEqual(keys, ["doc", "stmt", "escala", "moeda", "k05 Revenue (money)", "k17 Cash from operations"])
        self.assertEqual(leaves[4][1], "FY 2025 = 500; FY 2024 = 490")
        self.assertEqual(leaves[5][2], "2025-12-31")
        self.assertIsNone(D.statement_leaves({"rows": [{"date": "2026-01-02", "close": 10.0}]}))   # a price list is not a statement
        self.assertIsNone(D.statement_leaves([1, 2]))

    def test_citation_check(self):
        valid = {"F1", "F2", "F3"}
        self.assertEqual(D.check_ids(["F1", "[F2]", "3", "F9", "F1"], "see F3 and F4", valid), (["F1", "F2", "F3"], ["F9", "F4"]))
        c = D.clean_opening(BULL, "bull", valid)["points"]
        self.assertEqual([(p["id"], p["facts"], p["bad_facts"], p["supported"]) for p in c],
                         [("bull.1", ["F1", "F2"], [], True), ("bull.2", ["F3"], [], True),
                          ("bull.3", [], ["F999"], False)])


class RunTest(Base):
    def test_order_inputs_citations_storage_and_routes(self):
        self.provider()
        rep = self.run_debate(question="Is the debt a problem?")
        self.assertEqual(rep["status"], "done", rep.get("note"))
        order = [pass_of(b) for b in self.requests]
        self.assertEqual(set(order[:2]), {"bull_open", "bear_open"})
        self.assertEqual(set(order[2:4]), {"bull_rebut", "bear_rebut"})
        self.assertEqual(order[4:], ["judge"])
        by = {pass_of(b): b for b in self.requests}
        # Openings: the same pack, the question, nothing of the other side.
        for pid in ("bull_open", "bear_open"):
            t = text_of_req(by[pid])
            self.assertIn("<facts ticker=\"DEMO3\">", t)
            self.assertIn("Is the debt a problem?", t)
            self.assertNotIn("<opening", t)
            self.assertEqual(by[pid]["model"], SONNET)
            self.assertEqual(by[pid]["output_config"]["format"]["schema"], D.OPENING_SCHEMA)
            self.assertNotIn("fallbacks", by[pid])
        pack_of = lambda pid: text_of_req(by[pid]).split("<facts")[1].split("</facts>")[0]  # noqa: E731
        self.assertEqual(pack_of("bull_open"), pack_of("bear_open"))
        # Rebuttals: the other side's opening.
        self.assertIn('<opening side="bear">', text_of_req(by["bull_rebut"]))
        self.assertIn("[bear.1] Debt high (facts: F2)", text_of_req(by["bull_rebut"]))
        self.assertIn('<opening side="bull">', text_of_req(by["bear_rebut"]))
        self.assertIn("[bull.3] UNSUPPORTED Made-up figure", text_of_req(by["bear_rebut"]))
        # Judge: all four, the unsupported list, the synthesis model.
        jt = text_of_req(by["judge"])
        for tag in ('<opening side="bull">', '<opening side="bear">', '<rebuttal side="bull">', '<rebuttal side="bear">'):
            self.assertIn(tag, jt)
        self.assertIn("[bull.r1 → bear.1] Debt is falling (facts: F1)", jt)
        self.assertIn("<unsupported>bull.3, bear.2, bear.r1</unsupported>", jt)
        self.assertEqual(by["judge"]["model"], OPUS)
        # Outputs as stored.
        p = {x["id"]: x for x in rep["passes"]}
        self.assertEqual([x["supported"] for x in p["bull_open"]["output"]["points"]], [True, True, False])
        self.assertEqual(p["bull_open"]["output"]["points"][2]["bad_facts"], ["F999"])
        self.assertEqual(p["bear_open"]["output"]["points"][0]["facts"], ["F2"])
        r = p["bear_rebut"]["output"]["points"][0]
        self.assertEqual((r["target"], r["target_ok"], r["concede"], r["supported"]), ("bull.9", False, True, False))
        self.assertTrue(p["bull_rebut"]["output"]["points"][0]["target_ok"])
        j = p["judge"]["output"]
        self.assertEqual((j["verdict"], j["confidence"]), ("bear", 100))
        self.assertEqual([(x["ref"], x["known"]) for x in j["strongest"]["bear"]], [("bear.1", True), ("bull.2", False)])
        self.assertEqual(j["strongest"]["bull"][0]["claim"], "Revenue grew")
        self.assertEqual((j["would_change"][0]["facts"], j["would_change"][0]["bad_facts"]), (["F1"], ["F9999"]))
        self.assertEqual(j["unsupported_seen"], ["bull.3", "bear.2", "bear.r1"])
        self.assertIn("not a recommendation", rep["disclaimer"]["en"])
        self.assertGreater(rep["cost"], 0)
        self.assertEqual(rep["stage"], "done")
        # Budget rows: one run, feature "debate".
        rows = aibudget._db().execute("SELECT feature, run_id FROM ai_usage").fetchall()
        self.assertEqual(len(rows), 5)
        self.assertEqual({r[0] for r in rows}, {"debate"})
        self.assertEqual(len({r[1] for r in rows}), 1)
        # GET routes.
        items = D.listing({})["items"]
        self.assertEqual((items[0]["id"], items[0]["verdict"], items[0]["confidence"], items[0]["passes"]),
                         (rep["id"], "bear", 100, 5))
        self.assertEqual(D.last({}, "demo3")["debate"]["id"], rep["id"])
        self.assertIsNone(D.last({}, "OTHER3")["debate"])
        with self.assertRaises(D.NotFound):
            D.get_run({}, "0" * 16)

    def test_disabled_without_key_or_consent(self):
        self.provider()
        self.key = None
        self.assertIn("disabled", D.start({"ticker": SEC}))
        self.key = "test-key"
        ai_consent(False)
        self.assertIn("disabled", D.start({"ticker": SEC}))
        self.assertEqual(self.requests, [])
        self.assertEqual(D.listing({})["items"], [])

    def test_bad_ticker(self):
        with self.assertRaises(ValueError):
            D.start({"ticker": "no spaces allowed"})

    def test_run_ceiling_stops_and_keeps_the_openings(self):
        self.settings(report_usd=0.5)

        def answer(body):
            # Each opening reports far more output than it reserved: the run is over its ceiling afterwards.
            return reply(ANSWERS[pass_of(body)], body["model"], out=30_000)
        self.provider(answer)
        rep = self.run_debate()
        self.assertEqual(sorted(pass_of(b) for b in self.requests), ["bear_open", "bull_open"])
        p = {x["id"]: x for x in rep["passes"]}
        self.assertEqual(rep["status"], "partial")
        self.assertEqual((p["bull_open"]["status"], p["bear_open"]["status"]), ("done", "done"))
        for pid in ("bull_rebut", "bear_rebut", "judge"):
            self.assertEqual(p[pid]["status"], "skipped", pid)
            self.assertIn("run ceiling", p[pid]["error"])
        self.assertIn("Debate ceiling reached", rep["note"])
        self.assertEqual(D.last({}, SEC)["debate"]["id"], rep["id"])  # partial counts as finished

    def test_a_failing_pass_does_not_end_the_debate(self):
        def answer(body):
            if pass_of(body) == "bear_open":  # cut at the token limit: not JSON
                return ({"model": body["model"], "stop_reason": "max_tokens",
                         "content": [{"type": "text", "text": '{"thesis": "cut'}],
                         "usage": {"input_tokens": 10, "output_tokens": 6000}}, {})
            if pass_of(body) == "judge":
                return ({"model": body["model"], "stop_reason": "refusal", "content": [],
                         "usage": {"input_tokens": 10, "output_tokens": 1}}, {})
            return reply(ANSWERS[pass_of(body)], body["model"])
        self.provider(answer)
        rep = self.run_debate()
        p = {x["id"]: x for x in rep["passes"]}
        self.assertEqual((p["bear_open"]["status"], p["bear_open"]["error"]), ("failed", "output cut at the token limit"))
        self.assertEqual(p["bull_open"]["status"], "done")
        self.assertEqual(p["bull_rebut"]["status"], "skipped")   # the bear's opening is missing: nothing to rebut
        self.assertEqual(p["bear_rebut"]["status"], "done")
        self.assertEqual((p["judge"]["status"], p["judge"]["error"]), ("failed", "the model refused this pass"))
        self.assertEqual(rep["status"], "partial")
        self.assertEqual(sorted(pass_of(b) for b in self.requests), ["bear_open", "bear_rebut", "bull_open", "judge"])
        self.assertIn('<bear_open side="bear" status="failed">', text_of_req(self.requests[-1]))

    def test_one_debate_at_a_time(self):
        gate = threading.Event()

        def answer(body):
            gate.wait(10)
            return reply(ANSWERS[pass_of(body)], body["model"])
        self.provider(answer)
        first = D.start({"ticker": SEC})
        try:
            with self.assertRaises(D.Conflict) as cm:
                D.start({"ticker": SEC})
            self.assertEqual(cm.exception.status, 409)
            self.assertEqual(cm.exception.payload["id"], first["id"])
            self.assertEqual(D.get_run({}, first["id"])["status"], "running")
        finally:
            gate.set()
            D.join(30)
        self.assertEqual(D.get_run({}, first["id"])["status"], "done")

    def test_stale_running_reads_as_partial(self):
        rep = {"id": "a" * 16, "v": 1, "ticker": SEC, "lang": "pt", "status": "running", "created": "2026-11-01T00:00:00Z",
               "updated": "2026-11-01T00:00:00Z", "cost": 0.1, "passes": [D._blank(p, "pt") for p in D.PASSES]}
        D._save(rep)
        out = D.get_run({}, "a" * 16)
        self.assertEqual(out["status"], "partial")
        self.assertTrue(all(p["status"] == "skipped" for p in out["passes"]))
        self.assertEqual(D.listing({})["items"][0]["status"], "partial")

    def test_no_personal_table_is_read(self):
        self.provider()
        seen: set[str] = set()
        conns: list = []
        real = store.db

        def auth(action, a1, a2, db, src):
            if action in (sqlite3.SQLITE_READ, sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE) and a1:
                seen.add(a1.lower())
            return sqlite3.SQLITE_OK

        def spy():
            c = real()
            if not any(c is x for _, x in conns):
                c.set_authorizer(auth)
                conns.append((threading.get_ident(), c))
            return c
        with mock.patch.object(store, "db", side_effect=spy):
            rep = self.run_debate()
        for tid, c in conns:  # the debate's own threads are gone with their connections
            if tid == threading.get_ident():
                c.set_authorizer(None)
        self.assertEqual(rep["status"], "done")
        self.assertIn("ai_debate", seen)
        personal = {t for t, c in ai_exposure.TABLES.items() if c == ai_exposure.PERSONAL}
        self.assertEqual(seen & personal, set())
        self.assertNotIn("ledger_txn", seen)

    def test_route_table(self):
        import re as _re
        pats = [p for p, _ in D.ROUTES_GET]
        hit = lambda path: next(fn for p, fn in D.ROUTES_GET if _re.match(p, path))  # noqa: E731
        self.assertIs(hit("/api/debate"), D.listing)
        self.assertIs(hit("/api/debate/run/" + "a" * 16), D.get_run)
        self.assertIs(hit("/api/debate/PETR4"), D.last)
        self.assertEqual(len(pats), 3)
        self.assertEqual([p for p, _ in D.ROUTES_POST], [r"^/api/debate/run$"])


if __name__ == "__main__":
    unittest.main()
