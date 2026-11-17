"""Research reports (AF-5.2, docs/ai-reports.md): the plan and its prompts, the scripted run (event order, storage,
unique [Tn] across parallel sections, cleaned outputs, the summary last in time and first in the document), the run
ceiling, a failing section, a client that goes away, one report at a time, the quote, consent, storage limits, a
stale "running" report and the never class of the table and routes.

Simulated provider only: ai.open_stream is replaced, nothing leaves the process."""

from _isolation import TMP as _TMP, ai_consent  # noqa: F401  (must come before personalbb_worker)

import json
import re
import threading
import time
import unittest
from unittest import mock

from personalbb_worker import admission, ai, aibudget, ai_exposure, aireports as rp, app, store
from personalbb_worker.net import SourceError

OPUS, SONNET = "claude-opus-5-5", "claude-sonnet-5-5"
SEC = "DEMO3"
_PATH = re.compile(r"/api/[A-Za-z0-9_./\-^]+(?:\?[^\s),]*)?")


def sse(*events) -> list[bytes]:
    out = []
    for ev in events:
        out += [f"event: {ev['type']}\n".encode(), f"data: {json.dumps(ev)}\n".encode(), b"\n"]
    return out


class FakeResp(list):
    def close(self):
        pass


def message(blocks: list[dict], stop: str, model: str, inp: int = 500, out: int = 40) -> list[dict]:
    evs = [{"type": "message_start", "message": {"model": model, "usage": {"input_tokens": inp}}}]
    for i, b in enumerate(blocks):
        if b["type"] == "text":
            evs += [{"type": "content_block_start", "index": i, "content_block": {"type": "text", "text": ""}},
                    {"type": "content_block_delta", "index": i, "delta": {"type": "text_delta", "text": b["text"]}}]
        else:
            evs += [{"type": "content_block_start", "index": i,
                     "content_block": {"type": "tool_use", "id": b["id"], "name": b["name"], "input": {}}},
                    {"type": "content_block_delta", "index": i,
                     "delta": {"type": "input_json_delta", "partial_json": json.dumps(b["input"])}}]
        evs.append({"type": "content_block_stop", "index": i})
    evs += [{"type": "message_delta", "delta": {"stop_reason": stop}, "usage": {"output_tokens": out}},
            {"type": "message_stop"}]
    return evs


def section_of(body: dict) -> str:
    first = body["messages"][0]["content"][0]["text"]
    return re.search(r'section="(\w+)"', first).group(1)


def last_tags(body: dict) -> list[int]:
    last = body["messages"][-1]
    text = json.dumps(last.get("content"))
    return [int(x) for x in re.findall(r"\[T(\d+)\]", text)]


TABLE = {"title": "t", "columns": [{"key": "a", "type": "number"}, {"key": "b", "type": "text"}],
         "rows": [{"a": 1, "b": "x", "extra": 5}, {"a": 2.5, "b": "y"}]}


def scripted(body: dict, usage=(500, 40)) -> list[dict]:
    """The default provider: a data section asks api_get + run_sql, then writes with the tags it got and one table;
    a text section writes at once."""
    sid = section_of(body)
    model = body["model"]
    if "tools" not in body:
        return message([{"type": "text", "text": f"{sid}: o argumento [T1]."}], "end_turn", model, *usage)
    step = sum(1 for m in body["messages"] if m["role"] == "assistant")
    if step == 0:
        return message([{"type": "tool_use", "id": f"{sid}-a", "name": "api_get", "input": {"path": f"/api/security/{SEC}"}},
                        {"type": "tool_use", "id": f"{sid}-b", "name": "run_sql", "input": {"sql": "SELECT 1 AS one"}}],
                       "tool_use", model, *usage)
    tags = "".join(f"[T{n}]" for n in last_tags(body))
    return message([{"type": "text", "text": f"#### {sid}\nreceita de R$ 1 bi {tags}."},
                    {"type": "tool_use", "id": f"{sid}-t", "name": "show_table", "input": TABLE}], "tool_use", model, *usage)


def fake_api_get(path, allow_portfolio, contract=False, how=None):
    assert allow_portfolio is False, "reports never read personal data"
    return {"source": "FAKE", "as_of": "2026-11-13", "path": path, "value": 1}


class Base(unittest.TestCase):
    def setUp(self):
        conn = aibudget._db()
        conn.execute("DELETE FROM ai_usage")
        conn.execute("DELETE FROM ai_reservation")
        conn.commit()
        rp._db().execute("DELETE FROM ai_report")
        rp._db().commit()
        rp._active = None
        rp._DELETED.clear()
        store.kv_set("ai:settings", json.dumps({}))
        ai_consent()
        aibudget._seen.clear()
        for target, name, kw in ((ai.secrets, "get", {"side_effect": lambda n: "test-key" if n == ai.KEY_NAME else None}),
                                 (ai, "api_get", {"side_effect": fake_api_get}),
                                 (rp, "_catalogue", {"return_value": "- /api/security/{ticker} — profile"})):
            p = mock.patch.object(target, name, **kw)
            p.start()
            self.addCleanup(p.stop)
        self.requests: list[dict] = []
        self._req_lock = threading.Lock()

    def tearDown(self):
        rp._active = None

    def settings(self, **kw):
        store.kv_set("ai:settings", json.dumps({**json.loads(store.kv_get("ai:settings") or "{}"), **kw}))

    def provider(self, answer=scripted):
        def fake(url, source, headers=None, json_body=None, timeout=600):
            with self._req_lock:
                self.requests.append(json_body)
            out = answer(json_body)
            if isinstance(out, BaseException):
                raise out
            return out if hasattr(out, "close") else FakeResp(sse(*out))
        p = mock.patch.object(ai, "open_stream", side_effect=fake)
        p.start()
        self.addCleanup(p.stop)

    def run_report(self, **body) -> tuple[list[dict], dict]:
        st = rp.start({"security": SEC, **body})
        evs = list(st.events)
        rid = evs[0]["id"]
        return evs, rp.get({}, rid)


class PlanTest(unittest.TestCase):
    def test_plan_and_prompts_in_both_languages(self):
        self.assertEqual(set(rp.SECTIONS), set(rp.READING_ORDER))
        self.assertEqual([x for ph in rp.PHASES for x in ph], ["fundamentals", "valuation", "news", "market", "risks",
                                                              "bull", "bear", "summary"])
        self.assertEqual(rp.READING_ORDER[0], "summary")
        seen = set()
        for sid, spec in rp.SECTIONS.items():
            for lang in ("pt", "en"):
                p = rp.prompt(sid, lang, "PETR4")
                self.assertNotIn("{SEC}", p)
                self.assertIn("PETR4", p)
                paths = [x.rstrip(".,;:") for x in _PATH.findall(p)]
                if spec["tools"]:
                    self.assertTrue(paths, f"{sid}/{lang}: a data section names its routes")
                else:
                    self.assertEqual(paths, [], f"{sid}/{lang}: no data calls")
                for path in paths:
                    seen.add(path)
                    why = ai.route_allowed(path, {}, False)
                    self.assertIsNone(why, f"{sid}/{lang}: {path} → {why}")
            self.assertEqual(set(spec["title"]), {"pt", "en"})
            self.assertEqual(set(spec["agent"]), {"pt", "en"})
            self.assertEqual(set(_PATH.findall(spec["prompt"]["pt"])), set(_PATH.findall(spec["prompt"]["en"])), sid)
            for dep in spec["inputs"]:
                self.assertLess([x for ph in rp.PHASES for x in ph].index(dep),
                                [x for ph in rp.PHASES for x in ph].index(sid))
        self.assertIn("/api/dcfmc/PETR4", seen)
        self.assertIn("/api/opta/PETR4", seen)
        for lang in ("pt", "en"):
            for data in (True, False):
                r = rp.rules(lang, data)
                self.assertNotIn("{", r)
                self.assertIn("Missing data is not zero", r)
                self.assertIn("never tell the reader to buy or sell", r)
                self.assertEqual("api_get" in r, data)
        self.assertEqual([x["id"] for x in rp.plan("en")], list(rp.READING_ORDER))
        self.assertNotEqual(rp.plan("pt")[1]["agent"], rp.plan("en")[1]["agent"])

    def test_models_and_tools(self):
        self.assertEqual(rp.specialist_model(), SONNET)     # the cheapest one that is not the Fast mode's (Haiku)
        self.assertNotEqual(rp.specialist_model(), ai.cheapest_model())
        self.assertEqual({t["name"] for t in rp.TOOLS}, {"api_get", "run_sql", "show_chart", "show_table"})
        req = rp._request("fundamentals", "pt", SEC, "", {"specialist": SONNET, "synthesis": OPUS,
                                                          "summary_effort": "medium"}, "")
        self.assertNotIn("fallbacks", req)
        self.assertEqual((req["model"], req["output_config"]["effort"], req["max_tokens"]),
                         (SONNET, "medium", rp.SPECIALIST_MAX_TOKENS))
        s = rp._request("summary", "en", SEC, "<sections/>", {"specialist": SONNET, "synthesis": OPUS,
                                                               "summary_effort": "high"}, "")
        self.assertEqual((s["model"], s["output_config"]["effort"]), (OPUS, "high"))
        self.assertNotIn("tools", s)

    def test_security_is_validated_like_ask(self):
        with self.assertRaises(ValueError):
            rp.quote({"security": "não é ticker!"})
        with self.assertRaises(ValueError):
            rp.start({"security": ""})


class RunTest(Base):
    def test_full_scripted_run(self):
        self.provider()
        evs, rep = self.run_report(lang="pt")
        types = [e["type"] for e in evs]
        self.assertEqual(types[0], "report")
        self.assertEqual(types[-1], "done")
        self.assertEqual([s["id"] for s in evs[0]["sections"]], list(rp.READING_ORDER))
        self.assertTrue(all(s["status"] == "queued" for s in evs[0]["sections"]))
        self.assertEqual(evs[-1], {"type": "done", "id": rep["id"], "status": "done", "cost": rep["cost"]})
        self.assertIn("cost", types)

        def at(pred):
            return [i for i, e in enumerate(evs) if pred(e)]

        start = {e["id"]: i for i, e in enumerate(evs) if e["type"] == "section_start"}
        end = {e["section"]["id"]: i for i, e in enumerate(evs) if e["type"] == "section"}
        self.assertEqual(set(start), set(rp.READING_ORDER))
        for sid in rp.READING_ORDER:
            self.assertLess(start[sid], end[sid])
            for i in at(lambda e: e.get("type") in ("tool", "tool_result") and e.get("section") == sid):
                self.assertLess(start[sid], i)
                self.assertLess(i, end[sid])
        for sid in rp.PHASES[0]:
            self.assertLess(end[sid], start["risks"])
        self.assertLess(end["risks"], min(start["bull"], start["bear"]))
        self.assertLess(max(end["bull"], end["bear"]), start["summary"])
        self.assertEqual(max(end.values()), end["summary"])               # the summary is written last…
        self.assertEqual(rep["sections"][0]["id"], "summary")             # …and comes first in the document

        # [Tn] unique across the report although the first four sections ran in parallel; each row has its section
        ns = [e["n"] for e in evs if e["type"] == "tool"]
        self.assertEqual(len(ns), 10)                                     # 5 data sections × 2 calls
        self.assertEqual(sorted(ns), list(range(1, 11)))
        self.assertEqual([t["n"] for t in rep["tools"]], list(range(1, 11)))
        self.assertTrue(all(t["ok"] and t["section"] in rp.SECTIONS for t in rep["tools"]))
        by_sec = {}
        for t in rep["tools"]:
            by_sec.setdefault(t["section"], []).append(t["n"])
        self.assertEqual(set(by_sec), {"fundamentals", "valuation", "news", "market", "risks"})
        api = next(t for t in rep["tools"] if t["name"] == "api_get")
        self.assertEqual((api["source"], api["asof"], api["input"]), ("FAKE", "2026-11-13", {"path": f"/api/security/{SEC}"}))
        res = next(e for e in evs if e["type"] == "tool_result")
        self.assertIn("section", res)
        self.assertIn("n", res)

        self.assertEqual(rep["status"], "done")
        self.assertNotIn("note", rep)
        self.assertEqual((rep["v"], rep["security"], rep["lang"], rep["ceiling"]), (1, SEC, "pt", 3.0))
        self.assertEqual(rep["models"], {"specialist": SONNET, "synthesis": OPUS})
        for s in rep["sections"]:
            self.assertEqual(s["status"], "done", s)
            self.assertTrue(s["markdown"])
            self.assertGreater(s["cost"], 0)
        fund = next(s for s in rep["sections"] if s["id"] == "fundamentals")
        tags = [int(x) for x in re.findall(r"\[T(\d+)\]", fund["markdown"])]
        self.assertEqual(sorted(tags), sorted(by_sec["fundamentals"]))   # cites its own calls
        self.assertEqual(len(fund["outputs"]), 1)                          # cleaned by ai.clean_table
        table = fund["outputs"][0]
        self.assertEqual(table["kind"], "table")
        self.assertEqual(table["rows"][0], {"a": 1, "b": "x"})             # unknown row key dropped
        summary = rep["sections"][0]
        self.assertEqual(summary.get("model"), OPUS)

        # requests: specialists on Sonnet without fallback; the summary on the ASK model; risks/bull/bear/summary
        # get the earlier sections and their sources; bull/bear/summary have no tools; all in one run
        by = {}
        for b in self.requests:
            by.setdefault(section_of(b), []).append(b)
        for sid, bs in by.items():
            for b in bs:
                self.assertNotIn("fallbacks", b)
                self.assertEqual(b["model"], OPUS if sid == "summary" else SONNET)
                self.assertEqual("tools" in b, rp.SECTIONS[sid]["tools"], sid)
        self.assertEqual(len(by["fundamentals"]), 2)
        risks_in = by["risks"][0]["messages"][0]["content"][0]["text"]
        self.assertIn('<section id="fundamentals"', risks_in)
        self.assertIn(f"[T{by_sec['fundamentals'][0]}] /api/security/{SEC}", risks_in)
        summary_in = by["summary"][0]["messages"][0]["content"][0]["text"]
        for sid in ("bull", "bear", "risks", "market"):
            self.assertIn(f'<section id="{sid}"', summary_in)
        self.assertNotIn('<section id="summary"', summary_in)
        rows = store.rows("SELECT feature, run_id, ref FROM ai_usage")
        self.assertEqual(len(rows), len(self.requests))
        self.assertEqual({r["feature"] for r in rows}, {"report", "report_summary"})
        self.assertEqual(len({r["run_id"] for r in rows}), 1)
        self.assertEqual({r["ref"] for r in rows}, {rep["id"]})
        spent = sum(r["cost"] for r in store.rows("SELECT cost FROM ai_usage"))
        self.assertAlmostEqual(rep["cost"], round(spent, 5), places=5)
        self.assertEqual(store.rows("SELECT * FROM ai_reservation WHERE state='open'"), [])
        self.assertIsNone(rp._active)                                      # released: a new report may start

        lst = rp.listing()
        self.assertEqual(lst["max"], 100)
        self.assertEqual(lst["items"][0]["id"], rep["id"])
        self.assertEqual(lst["items"][0]["sections"], 8)
        self.assertEqual(lst["items"][0]["status"], "done")

    def test_english_titles(self):
        self.provider()
        evs, rep = self.run_report(lang="en")
        self.assertEqual(rep["title"], f"{SEC} — research report")
        self.assertEqual(rep["sections"][0]["agent"], "Lead analyst")
        self.assertIn("English", self.requests[0]["system"][0]["text"])

    def test_a_failing_section_does_not_stop_the_report(self):
        def answer(body):
            if section_of(body) == "valuation":
                return SourceError(ai.SOURCE, "boom", 500)
            return scripted(body)
        self.provider(answer)
        evs, rep = self.run_report()
        val = next(s for s in rep["sections"] if s["id"] == "valuation")
        self.assertEqual(val["status"], "failed")
        self.assertIn("indisponível", val["error"])
        self.assertEqual(rep["status"], "partial")
        self.assertIn("1 seção", rep["note"])
        self.assertTrue(all(s["status"] == "done" for s in rep["sections"] if s["id"] != "valuation"))
        summary_in = next(b for b in self.requests if section_of(b) == "summary")["messages"][0]["content"][0]["text"]
        self.assertIn('<section id="valuation" title="Valuation" status="failed">', summary_in)
        self.assertEqual(evs[-1]["status"], "partial")

    def test_a_section_without_text_is_nudged_then_fails(self):
        def answer(body):
            if section_of(body) == "news":
                return message([{"type": "text", "text": ""}], "end_turn", body["model"])
            return scripted(body)
        self.provider(answer)
        _, rep = self.run_report()
        news = next(s for s in rep["sections"] if s["id"] == "news")
        self.assertEqual(news["status"], "failed")
        self.assertEqual(sum(1 for b in self.requests if section_of(b) == "news"), 2)   # once nudged

    def test_the_last_step_cannot_call_tools(self):
        def answer(body):
            if section_of(body) == "market" and body.get("tool_choice") is None:
                return message([{"type": "tool_use", "id": f"m{len(body['messages'])}", "name": "run_sql",
                                 "input": {"sql": "SELECT 1 AS one"}}], "tool_use", body["model"])
            return scripted(body) if section_of(body) != "market" else \
                message([{"type": "text", "text": "mercado [T1]"}], "end_turn", body["model"])
        self.provider(answer)
        _, rep = self.run_report()
        market = [b for b in self.requests if section_of(b) == "market"]
        self.assertEqual(len(market), rp.SECTION_STEPS)
        self.assertEqual(market[-1]["tool_choice"], {"type": "none"})
        self.assertEqual(next(s for s in rep["sections"] if s["id"] == "market")["status"], "done")


class CeilingTest(Base):
    def test_the_run_ceiling_skips_sections_and_is_never_exceeded(self):
        """Real reservations, a small ceiling and calls that cost much more than the default script: the report
        stops cleanly, the sections not started are skipped, a note says why, and the run never spends more."""
        self.settings(report_usd=0.10)
        self.provider(lambda b: scripted(b, usage=(2_000, 3_000)))
        evs, rep = self.run_report()
        notes = [e for e in evs if e["type"] == "note"]
        self.assertTrue(notes)
        self.assertIn("Teto do relatório atingido", notes[0]["text"])
        skipped = [s for s in rep["sections"] if s["status"] == "skipped"]
        self.assertTrue(skipped)
        self.assertTrue(any("teto da execução" in (s.get("error") or "") for s in skipped))
        self.assertIn(rep["status"], ("partial", "failed"))
        self.assertIn("Teto do relatório", rep["note"])
        run_ids = {r["run_id"] for r in store.rows("SELECT run_id FROM ai_usage")}
        self.assertEqual(len(run_ids), 1)
        spent = sum(r["cost"] for r in store.rows("SELECT cost FROM ai_usage"))
        self.assertLessEqual(spent, 0.10 + 1e-9)
        self.assertEqual(store.rows("SELECT * FROM ai_reservation WHERE state='open'"), [])

    def test_after_the_ceiling_the_summary_is_attempted_with_the_cheaper_model(self):
        """Sequential sections; the run refuses every specialist call after the first section (as a ceiling would)
        and the synthesis model's summary: the summary is written by the specialist model from what exists."""
        self.provider()
        real = aibudget.reserve
        made = []

        def reserve(feature, body, ref=None, turn=None, feature_class=None, run=None):
            made.append((feature, body["model"]))
            if (feature == "report" and len(made) > 2) or (feature == "report_summary" and body["model"] == OPUS):
                raise aibudget.BudgetError("teto da execução atingido / run ceiling reached", "run", 0.01, 0.05)
            return real(feature, body, ref, turn, feature_class, run)

        with mock.patch.object(rp, "PARALLEL", 1), mock.patch.object(aibudget, "reserve", side_effect=reserve):
            evs, rep = self.run_report()
        st = {s["id"]: s["status"] for s in rep["sections"]}
        self.assertEqual(st["fundamentals"], "done")
        self.assertEqual([st[x] for x in ("valuation", "news", "market", "risks", "bull", "bear")], ["skipped"] * 6)
        self.assertEqual(st["summary"], "done")
        self.assertEqual(rep["sections"][0]["model"], SONNET)
        self.assertEqual(made[-2:], [("report_summary", OPUS), ("report_summary", SONNET)])
        self.assertEqual(rep["status"], "partial")
        self.assertEqual(sum(1 for e in evs if e["type"] == "note"), 1)
        summary_in = self.requests[-1]["messages"][0]["content"][0]["text"]
        self.assertIn('status="skipped"', summary_in)

    def test_consent_withdrawn_mid_run_is_fatal(self):
        def answer(body):
            ai_consent(False)
            return scripted(body)
        self.provider(answer)
        with mock.patch.object(rp, "PARALLEL", 1):
            evs, rep = self.run_report()
        err = [e for e in evs if e["type"] == "error"]
        self.assertEqual(len(err), 1)
        self.assertEqual(err[0]["code"], "consent_required")
        self.assertIn(rep["status"], ("partial", "failed"))
        self.assertEqual(len(self.requests), 1)                            # nothing more was sent


class StopTest(Base):
    def test_disconnect_stops_everything_and_books_the_call_in_flight(self):
        in_flight, release = threading.Event(), threading.Event()

        class Blocking:
            def __init__(self, body):
                self.lines = sse(*scripted(body))

            def __iter__(self):
                for i, line in enumerate(self.lines):
                    if i == 9:                     # after message_start and the first block's start / delta
                        in_flight.set()
                        release.wait(5)
                    yield line

            def close(self):
                pass

        def answer(body):
            return Blocking(body) if section_of(body) == "fundamentals" else scripted(body)

        self.provider(answer)
        with mock.patch.object(rp, "PARALLEL", 1):
            st = rp.start({"security": SEC})

            def stopper():
                if in_flight.wait(5):
                    st.cancel()                     # what the HTTP layer does when the client goes away
                release.set()

            t = threading.Thread(target=stopper)
            t.start()
            evs = list(st.events)
            t.join()
        rep = rp.get({}, evs[0]["id"])
        self.assertEqual(evs[-1]["status"], "partial")
        self.assertEqual(rep["status"], "partial")  # a stopped run is partial, even with nothing finished
        self.assertEqual(rep["note"], rp._t("stopped_note", "pt"))
        self.assertEqual({s["status"] for s in rep["sections"]}, {"skipped"})
        res = store.rows("SELECT state, basis FROM ai_reservation")
        self.assertEqual([(r["state"], r["basis"]) for r in res], [("estimated", "streamed")])
        self.assertIsNone(rp._active)

    def test_closing_the_stream_mid_run_saves_a_partial_report(self):
        self.provider()
        st = rp.start({"security": SEC})
        rid = None
        for ev in st.events:
            rid = rid or ev.get("id")
            if ev["type"] == "section" and ev["section"]["status"] == "done":
                break
        st.events.close()                                                  # GeneratorExit: the client is gone
        rep = rp.get({}, rid)
        self.assertEqual(rep["status"], "partial")
        self.assertTrue(any(s["status"] == "done" for s in rep["sections"]))
        self.assertFalse(any(s["status"] in ("queued", "working") for s in rep["sections"]))
        self.assertEqual(store.rows("SELECT * FROM ai_reservation WHERE state='open'"), [])
        self.assertIsNone(rp._active)
        list(rp.start({"security": SEC}).events)                          # the next report may start

    def test_the_http_layer_dropping_the_stream_saves_at_once(self):
        """app._send_stream: a write fails → stream.cancel(), then the handler returns and drops the Stream. No
        reference cycle keeps the generator: its finally runs right then (no gc needed)."""
        import gc
        self.provider()
        gc.disable()
        try:
            st = rp.start({"security": SEC})
            it = st.events
            rid = next(it)["id"]
            next(it)
            st.cancel()
            del st, it
            rep = rp.get({}, rid)
            self.assertEqual(rep["status"], "partial")
            self.assertNotEqual(json.loads(rp._db().execute("SELECT body FROM ai_report WHERE id=?",
                                                            (rid,)).fetchone()[0])["status"], "running")
            self.assertIsNone(rp._active)
        finally:
            gc.enable()

    def test_one_report_at_a_time(self):
        self.provider()
        st = rp.start({"security": SEC})
        with self.assertRaises(rp.Conflict) as cm:
            rp.start({"security": SEC})
        self.assertEqual(cm.exception.status, 409)
        self.assertEqual(cm.exception.payload["code"], "report_running")
        evs = list(st.events)
        self.assertEqual(evs[-1]["type"], "done")
        list(rp.start({"security": SEC}).events)                          # finished: free again
        st3 = rp.start({"security": SEC})
        st3.cancel()                                                       # cancelled before it ran: not alive
        evs = list(rp.start({"security": SEC}).events)                     # (the Stream object not kept: still runs)
        self.assertEqual(evs[-1]["status"], "done")
        st3.events.close()
        st4 = rp.start({"security": SEC})                                  # never iterated by the HTTP layer…
        with self.assertRaises(rp.Conflict):
            rp.start({"security": SEC})
        rp._active.touched -= rp.IDLE_DEAD_S + 1                           # …and abandoned: no longer blocks
        list(rp.start({"security": SEC}).events)
        st4.events.close()


class QuoteTest(Base):
    def test_quote_makes_no_model_call_and_is_capped(self):
        self.provider(lambda b: self.fail("no model call"))
        q = rp.quote({"security": "demo3", "lang": "en"})
        self.assertEqual(self.requests, [])
        self.assertEqual(q["security"], SEC)
        self.assertEqual(q["title"], f"{SEC} — research report")
        self.assertEqual([x["id"] for x in q["sections"]], list(rp.READING_ORDER))
        self.assertEqual(q["calls"], 5 * rp.SECTION_STEPS + 3)
        self.assertEqual(q["ceiling_usd"], 3.0)
        self.assertEqual(q["models"], {"specialist": SONNET, "synthesis": OPUS})
        self.assertLessEqual(q["worst_usd"], q["ceiling_usd"])
        self.assertGreaterEqual(q["worst_uncapped_usd"], q["worst_usd"])
        self.assertGreater(q["typical_usd"], 0)
        self.assertLessEqual(q["typical_usd"], q["worst_usd"])
        self.assertTrue(q["consent"])
        self.settings(report_usd=0.5)
        q2 = rp.quote({"security": SEC})
        self.assertEqual((q2["worst_usd"], q2["ceiling_usd"]), (0.5, 0.5))
        self.assertGreater(q2["worst_uncapped_usd"], 0.5)
        self.assertEqual(store.rows("SELECT * FROM ai_reservation"), [])

    def test_no_fallback_attempt_in_the_quote(self):
        with_fb = aibudget.quote([{"model": SONNET, "input_tokens_est": 10_000, "max_output_tokens": 8_000}])
        without = aibudget.quote([{"model": SONNET, "input_tokens_est": 10_000, "max_output_tokens": 8_000,
                                   "fallback": False}])
        self.assertLess(without["worst_usd"], with_fb["worst_usd"])
        self.assertEqual(without["typical_usd"], with_fb["typical_usd"])


class OptionsTest(Base):
    """RQ-1: the quote screen sets this report's ceiling, models, efforts and sections."""

    def test_quote_offers_the_choices_and_prices_the_options(self):
        self.provider(lambda b: self.fail("no model call"))
        q = rp.quote({"security": SEC, "lang": "en"})
        self.assertEqual(q["options"]["sections"], list(rp.OPTIONAL))
        self.assertEqual(q["options"]["ceiling_usd"], 3.0)
        self.assertEqual(q["options"]["specialist_effort"], rp.EFFORT)
        ch = q["choices"]
        self.assertEqual({m["id"] for m in ch["models"]}, set(ai.PRICES))
        self.assertEqual(ch["efforts"], list(ai.EFFORTS))
        self.assertEqual((ch["ceiling_min"], ch["ceiling_max"]), aibudget.LIMIT_RANGES["report_usd"])
        self.assertIn("Bull and bear", [x["title"] for x in ch["sections"]])
        small = rp.quote({"security": SEC, "options": {"sections": ["fundamentals"], "ceiling_usd": 10,
                                                        "specialist": "claude-haiku-5-5", "specialist_effort": "low"}})
        self.assertEqual([x["id"] for x in small["sections"]], ["summary", "fundamentals"])
        self.assertEqual(small["calls"], rp.SECTION_STEPS + 1)
        self.assertEqual(small["ceiling_usd"], 10.0)
        self.assertEqual(small["models"]["specialist"], "claude-haiku-5-5")
        self.assertLess(small["worst_uncapped_usd"], q["worst_uncapped_usd"])
        self.assertEqual(self.requests, [])

    def test_bad_options_are_refused(self):
        for o in ({"ceiling_usd": 0}, {"ceiling_usd": 1000}, {"ceiling_usd": "x"}, {"specialist": "gpt-4"},
                  {"summary_effort": "huge"}, {"sections": ["risks"]}, {"sections": ["nope"]}, {"sections": "news"}):
            with self.subTest(o=o), self.assertRaises(ValueError):
                rp.quote({"security": SEC, "options": o})

    def test_the_run_uses_the_options(self):
        self.provider()
        evs, rep = self.run_report(options={"sections": ["news", "debate"], "ceiling_usd": 7.5,
                                            "specialist": "claude-haiku-5-5", "specialist_effort": "high",
                                            "synthesis": SONNET, "summary_effort": "low"})
        self.assertEqual([s["id"] for s in evs[0]["sections"]], ["summary", "news", "bull", "bear"])
        self.assertEqual(rep["status"], "done")
        self.assertEqual(rep["ceiling"], 7.5)
        self.assertEqual(rep["options"]["sections"], ["news", "debate"])
        by = {section_of(b): b for b in self.requests}
        self.assertEqual(set(by), {"news", "bull", "bear", "summary"})
        self.assertEqual((by["news"]["model"], by["news"]["output_config"]["effort"]), ("claude-haiku-5-5", "high"))
        self.assertEqual(by["bull"]["model"], "claude-haiku-5-5")
        self.assertEqual((by["summary"]["model"], by["summary"]["output_config"]["effort"]), (SONNET, "low"))
        summary_text = by["summary"]["messages"][0]["content"][0]["text"]
        self.assertIn('id="news"', summary_text)
        self.assertNotIn('id="fundamentals"', summary_text)                # a section left out is not read


class WebTest(Base):
    """RQ-2: web research is off by default; on, the data sections get web_search and the quote prices it."""

    def test_off_by_default_and_priced_when_on(self):
        self.provider(lambda b: self.fail("no model call"))
        off = rp.quote({"security": SEC})
        self.assertFalse(off["options"]["web"])
        on = rp.quote({"security": SEC, "options": {"web": True}})
        self.assertTrue(on["options"]["web"])
        self.assertGreater(on["worst_uncapped_usd"], off["worst_uncapped_usd"])
        self.assertGreater(on["typical_usd"], off["typical_usd"])
        with self.assertRaises(ValueError):
            rp.quote({"security": SEC, "options": {"web": "yes"}})

    def test_the_run_offers_web_search_to_data_sections_only(self):
        self.provider()
        evs, rep = self.run_report(options={"web": True})
        self.assertEqual(rep["status"], "done")
        self.assertTrue(rep["options"]["web"])
        for b in self.requests:
            names = [x.get("name") for x in b.get("tools") or []]
            sid = section_of(b)
            if rp.SECTIONS[sid]["tools"]:
                self.assertIn("web_search", names, sid)
                self.assertEqual(next(x for x in b["tools"] if x.get("name") == "web_search")["max_uses"], rp.WEB_USES)
                self.assertIn("Web research is on", b["system"][0]["text"])
            else:
                self.assertNotIn("web_search", names, sid)
        self.requests.clear()
        self.run_report()
        self.assertFalse(any("web_search" in [x.get("name") for x in b.get("tools") or []] for b in self.requests))


class ConsentTest(Base):
    def test_consent_required_before_the_stream(self):
        self.provider()
        ai_consent(False)
        with self.assertRaises(ai.ConsentRequired) as cm:
            rp.start({"security": SEC})
        self.assertEqual(cm.exception.status, 403)
        self.assertEqual(self.requests, [])
        self.assertIsNone(rp._active)
        self.assertFalse(rp.quote({"security": SEC})["consent"])          # the quote itself needs no consent


class StorageTest(Base):
    def _rep(self, i: int, status="done") -> dict:
        rid = f"{i:016x}"
        return {"id": rid, "v": 1, "title": f"R{i}", "security": SEC, "lang": "pt", "status": status,
                "created": f"2026-11-01T00:00:{i:02d}.{i:03d}Z" if i < 60 else f"2026-11-02T00:{i - 60:02d}:00Z",
                "updated": "", "cost": 0.1, "ceiling": 3.0, "models": {},
                "sections": [rp._blank(sid, "pt") for sid in rp.READING_ORDER], "tools": []}

    def test_at_most_100_kept_oldest_dropped(self):
        for i in range(1, 106):
            rp._save(self._rep(i))
        lst = rp.listing()
        self.assertEqual(len(lst["items"]), 100)
        ids = {x["id"] for x in lst["items"]}
        self.assertNotIn(f"{1:016x}", ids)
        self.assertIn(f"{105:016x}", ids)
        self.assertEqual(lst["items"][0]["id"], f"{105:016x}")             # newest first

    def test_stale_running_report_reads_as_partial(self):
        rep = self._rep(7, status="running")
        rep["sections"][1]["status"] = "done"
        rep["sections"][2]["status"] = "working"
        rp._save(rep)
        got = rp.get({}, rep["id"])
        self.assertEqual(got["status"], "partial")
        self.assertEqual(got["note"], rp._t("interrupted", "pt"))
        self.assertEqual([s["status"] for s in got["sections"]][:3], ["skipped", "done", "skipped"])
        self.assertEqual(rp.listing()["items"][0]["status"], "partial")
        self.assertEqual(rp.listing()["items"][0]["sections"], 1)

    def test_get_and_delete(self):
        rep = self._rep(3)
        rp._save(rep)
        self.assertEqual(rp.get({}, rep["id"])["title"], "R3")
        self.assertEqual(rp.delete({}, rep["id"]), {"ok": True})
        with self.assertRaises(rp.NotFound) as cm:
            rp.get({}, rep["id"])
        self.assertEqual(cm.exception.status, 404)
        with self.assertRaises(rp.NotFound):
            rp.delete({}, rep["id"])
        rp._save(rep)                                                      # a late save of a deleted report
        self.assertEqual(rp.listing()["items"], [])

    def test_the_running_report_cannot_be_deleted(self):
        self.provider()
        st = rp.start({"security": SEC})
        first = next(st.events)
        with self.assertRaises(rp.Conflict):
            rp.delete({}, first["id"])
        list(st.events)
        self.assertEqual(rp.delete({}, first["id"]), {"ok": True})


class RegistryTest(unittest.TestCase):
    def handler(self, routes, path):
        for pat, fn in routes:
            m = re.match(pat, path)
            if m:
                return pat, fn, m.groups()
        return None

    def test_routes_registered(self):
        self.assertIn("aireports", app.ROUTE_MODULES)  # appended after aimemory (aicolumns came later)
        rid = "0123456789abcdef"
        self.assertIs(self.handler(app.ROUTES_GET, "/api/ai/report")[1], rp.listing)
        self.assertIs(self.handler(app.ROUTES_GET, f"/api/ai/report/{rid}")[1], rp.get)
        self.assertIs(self.handler(app.ROUTES_POST, "/api/ai/report")[1], rp.start)
        self.assertIs(self.handler(app.ROUTES_POST, "/api/ai/report/quote")[1], rp.quote)
        self.assertIs(self.handler(app.ROUTES_POST, f"/api/ai/report/{rid}/delete")[1], rp.delete)

    def test_never_for_the_model(self):
        self.assertEqual(ai_exposure.TABLES["ai_report"], ai_exposure.NEVER)
        self.assertIn("ai_report", ai.OWN_TABLES)
        for pat in (r"^/api/ai/report$", r"^/api/ai/report/([0-9a-f]{16})$"):
            self.assertEqual(ai_exposure.ROUTES["aireports"][pat], ai_exposure.NEVER)
            self.assertFalse(ai_exposure.listed(pat, True))
        self.assertIsNotNone(ai.route_allowed("/api/ai/report", {}, True))
        self.assertIsNotNone(ai.route_allowed("/api/ai/report/0123456789abcdef", {}, True))
        rp._db()
        with self.assertRaises(PermissionError):
            ai.run_sql("SELECT * FROM ai_report", 10, True)

    def test_admission_lanes(self):
        self.assertEqual(admission.classify("POST", "/api/ai/report"), admission.STREAM)
        for method, path in (("POST", "/api/ai/report/quote"), ("POST", "/api/ai/report/0123456789abcdef/delete"),
                             ("GET", "/api/ai/report"), ("GET", "/api/ai/report/0123456789abcdef")):
            self.assertNotEqual(admission.classify(method, path), admission.STREAM, path)


if __name__ == "__main__":
    unittest.main()
