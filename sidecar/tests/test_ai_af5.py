"""AF-5.0 cost foundations (docs/ask-cost.md): feature classes and run ceilings, quote(), thread compaction and the
consent gate. (The interrupted-stream rule is in test_ai_budget.Streams.)

Simulated provider only: ai.request_json / ai.open_stream are replaced, nothing leaves the process."""

from _isolation import TMP as _TMP, ai_consent  # noqa: F401  (must come before personalbb_worker)

import json
import threading
import time
import unittest
from unittest import mock

from personalbb_worker import ai, aibudget, aidocs, ai_exposure, aiwatch, sear, store
from personalbb_worker.net import SourceError

HAIKU, OPUS = "claude-haiku-5-5", "claude-opus-5-5"
SMALL = 4_000


def body(model=HAIKU, max_tokens=SMALL, text="oi") -> dict:
    return {**ai.base_body(model, "low", max_tokens), "messages": [{"role": "user", "content": text}]}


def reply(model=HAIKU, inp=100, out=50, text="ok") -> dict:
    return {"model": model, "stop_reason": "end_turn", "content": [{"type": "text", "text": text}],
            "usage": {"input_tokens": inp, "output_tokens": out}}


def worst_of(b: dict) -> float:
    base, _, sizes = aibudget._prefixes(b)
    c = aibudget._curve(b, base + sum(sizes) + aibudget.OVERHEAD_TOKENS)
    return c["fixed"] + c["slope"] * b["max_tokens"]


def sse(*events) -> list[bytes]:
    out = []
    for ev in events:
        out += [f"event: {ev['type']}\n".encode(), f"data: {json.dumps(ev)}\n".encode(), b"\n"]
    return out


class FakeResp(list):
    def close(self):
        pass


def text_stream(text="Resposta.", model=OPUS):
    return FakeResp(sse({"type": "message_start", "message": {"model": model, "usage": {"input_tokens": 500}}},
                        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
                        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}},
                        {"type": "content_block_stop", "index": 0},
                        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 20}},
                        {"type": "message_stop"}))


def sql_stream(model=OPUS):
    return FakeResp(sse({"type": "message_start", "message": {"model": model, "usage": {"input_tokens": 500}}},
                        {"type": "content_block_start", "index": 0,
                         "content_block": {"type": "tool_use", "id": "tq", "name": "run_sql", "input": {}}},
                        {"type": "content_block_delta", "index": 0,
                         "delta": {"type": "input_json_delta", "partial_json": '{"sql": "SELECT 1 AS one"}'}},
                        {"type": "content_block_stop", "index": 0},
                        {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 30}}))


class Base(unittest.TestCase):
    def setUp(self):
        conn = aibudget._db()
        conn.execute("DELETE FROM ai_usage")
        conn.execute("DELETE FROM ai_reservation")
        conn.commit()
        store.kv_set("ai:settings", json.dumps({}))
        ai_consent()
        aiwatch.set_consent(True)  # AF-5.4: background calls also need the background consent (budget layer)
        aibudget._seen.clear()
        p = mock.patch.object(ai.secrets, "get", side_effect=lambda n: "test-key" if n == ai.KEY_NAME else None)
        p.start()
        self.addCleanup(p.stop)

    def settings(self, **kw):
        store.kv_set("ai:settings", json.dumps({**json.loads(store.kv_get("ai:settings") or "{}"), **kw}))

    def provider(self, answer=None, calls=None):
        def fake(url, source, headers=None, json_body=None, timeout=None):
            if calls is not None:
                calls.append((url, json_body))
            out = answer(json_body) if callable(answer) else answer
            if isinstance(out, BaseException):
                raise out
            return dict(out if out is not None else reply(json_body["model"])), {}
        p = mock.patch.object(ai, "request_json", side_effect=fake)
        p.start()
        self.addCleanup(p.stop)


# ------------------------------------------------------------------ B. feature classes, runs, quote

class Background(Base):
    def test_refused_while_disabled_and_nothing_sent(self):
        calls = []
        self.provider(calls=calls)
        with self.assertRaises(aibudget.BudgetError) as cm:
            ai.call("watch", body(), feature_class="background")
        self.assertEqual(cm.exception.limit, "background_off")
        self.assertIn("background AI calls are turned off", str(cm.exception))
        self.assertEqual((calls, store.rows("SELECT * FROM ai_reservation")), ([], []))
        ai.call("ask_like", body())                                            # interactive: unaffected
        self.assertEqual(len(calls), 1)

    def test_capped_by_its_allowance_and_counted_in_the_day(self):
        calls = []
        self.provider(calls=calls)
        b = body()
        w = worst_of(b)
        self.settings(background_enabled=True, background_usd=max(0.01, w * 2.5))
        cap = max(0.01, w * 2.5)
        n = int(cap // w)
        for _ in range(n + 3):
            try:
                ai.call("watch", b, feature_class="background")
            except aibudget.BudgetError as e:
                self.assertEqual(e.limit, "background")
                break
        p = ai.status()["policy"]["allowances"]
        self.assertTrue(p["background"]["enabled"])
        self.assertAlmostEqual(p["background"]["cap_usd"], cap)
        self.assertGreater(p["background"]["spent_today"], 0)
        self.assertLessEqual(p["background"]["spent_today"], cap)
        rows = store.rows("SELECT feature_class FROM ai_usage")
        self.assertEqual({r["feature_class"] for r in rows}, {"background"})
        self.assertAlmostEqual(ai.spent(), sum(r["cost"] for r in store.rows("SELECT cost FROM ai_usage")))

    def test_threads_racing_for_the_background_allowance(self):
        b = body(OPUS)                                                          # worst case inside the 0.01–100 range
        w = worst_of(b)
        k, n = 3, 12
        self.settings(background_enabled=True, background_usd=k * w + w / 2, budget_usd=100.0)
        start, go, lock = threading.Barrier(n), threading.Event(), threading.Lock()
        sent, refused, errors = [], [], []

        def fake(url, source, headers=None, json_body=None, timeout=None):
            with lock:
                sent.append(1)
            go.wait(20)
            return reply(), {}

        def worker():
            try:
                start.wait(20)
                try:
                    ai.call("watch", body(OPUS), feature_class="background")
                except aibudget.BudgetError as e:
                    with lock:
                        refused.append(e.limit)
            except Exception as e:  # noqa: BLE001
                errors.append(repr(e))
            finally:
                store.close()

        with mock.patch.object(ai, "request_json", side_effect=fake):
            ts = [threading.Thread(target=worker) for _ in range(n)]
            for t in ts:
                t.start()
            deadline = time.time() + 20
            while len(sent) + len(refused) < n and time.time() < deadline and not errors:
                time.sleep(0.01)
            go.set()
            for t in ts:
                t.join(20)
        self.assertEqual(errors, [])
        self.assertEqual(len(sent), k)
        self.assertEqual(refused, ["background"] * (n - k))

    def test_settings_validation_and_defaults(self):
        s = ai.status()
        self.assertEqual((s["settings"]["background_enabled"], s["settings"]["background_usd"], s["settings"]["report_usd"]),
                         (False, 3.0, 3.0))
        self.assertEqual(s["policy"]["allowances"], {"background": {"enabled": False, "cap_usd": 3.0, "spent_today": 0.0,
                                                                    "reserved_now": 0.0}, "report_usd": 3.0})
        out = ai.save_settings({"background_enabled": True, "background_usd": 1.25, "report_usd": 7})
        self.assertEqual((out["settings"]["background_enabled"], out["settings"]["background_usd"],
                          out["settings"]["report_usd"]), (True, 1.25, 7.0))
        for bad in ({"background_usd": 0}, {"background_usd": 101}, {"report_usd": 0.05}, {"report_usd": "x"},
                    {"background_enabled": "yes"}):
            with self.assertRaises(ValueError, msg=bad):
                ai.save_settings(bad)


class Runs(Base):
    def test_run_ceiling_refuses_and_reports(self):
        calls = []
        self.provider(reply(inp=100, out=50), calls)
        b = body()
        w = worst_of(b)
        run = aibudget.Run(w * 2.5, "relatório teste")
        ai.call("report", b, run=run)
        ai.call("report", b, run=run)
        t = run.totals()
        spent2 = 2 * ai.cost_of(HAIKU, {"input_tokens": 100, "output_tokens": 50})
        self.assertAlmostEqual(t["spent"], spent2, places=6)
        self.assertEqual(t["reserved"], 0.0)
        # The run's left is ceiling − spent: the next call fits (settled cost ≪ worst case)
        ai.call("report", b, run=run)
        # Hold one open reservation of the run and shrink what is left below one worst case
        held = aibudget.reserve("report", b, run=run)
        self.assertAlmostEqual(run.totals()["reserved"], held.worst, places=6)
        run2 = aibudget.Run(w * 1.5, "outro")
        r = aibudget.reserve("report", b, run=run2)
        with self.assertRaises(aibudget.BudgetError) as cm:
            ai.call("report", b, run=run2)
        self.assertEqual(cm.exception.limit, "run")
        self.assertIn("run ceiling reached", str(cm.exception))
        self.assertEqual(len(calls), 3)
        r.release()
        held.release()
        ids = {x["run_id"] for x in store.rows("SELECT run_id FROM ai_usage")}
        self.assertEqual(ids, {run.id})
        self.assertEqual({x["run_id"] for x in store.rows("SELECT run_id FROM ai_reservation")}, {run.id, run2.id})

    def test_run_inside_the_day(self):
        self.provider()
        b = body()
        self.settings(budget_usd=worst_of(b) * 0.9)
        with self.assertRaises(aibudget.BudgetError) as cm:
            ai.call("report", b, run=aibudget.Run(100.0, "big run"))
        self.assertEqual(cm.exception.limit, "day")

    def test_invalid_runs(self):
        for bad in (0, -1, float("nan")):
            with self.assertRaises(ValueError):
                aibudget.Run(bad)
        with self.assertRaises(ValueError):
            aibudget.Run(1.0, feature_class="batch")


class Quote(Base):
    def test_worst_and_typical(self):
        q = aibudget.quote([{"model": HAIKU, "effort": "low", "input_tokens_est": 10_000, "max_output_tokens": 8_000,
                             "web_searches": 0},
                            {"model": OPUS, "effort": "medium", "input_tokens_est": 20_000, "max_output_tokens": 16_000,
                             "web_searches": 2}])
        h_worst = (10_000 * 0.10 + 8_000 * 0.50) / 1e6
        h_typ = (10_000 * 0.10 + 2_000 * 0.50) / 1e6
        o_in = 20_000 + 2 * aibudget.WEB_SEARCH_INPUT_TOKENS
        o_worst = (o_in * 4.0 + 16_000 * 20.0) / 1e6 + 2 * ai.WEB_SEARCH_USD + (o_in * 5.0 + 16_000 * 25.0) / 1e6 \
            + 2 * ai.WEB_SEARCH_USD                                            # + the fallback attempt
        o_typ = (o_in * 4.0 + 4_000 * 20.0) / 1e6 + 2 * ai.WEB_SEARCH_USD
        self.assertAlmostEqual(q["worst_usd"], h_worst + o_worst, places=5)
        self.assertAlmostEqual(q["typical_usd"], h_typ + o_typ, places=5)
        self.assertEqual(q["items"][0]["basis"], "default")
        self.assertLess(q["typical_usd"], q["worst_usd"])

    def test_typical_uses_the_observed_ratio(self):
        self.provider(reply(inp=100, out=1_000))
        for _ in range(aibudget.QUOTE_MIN_ROWS):
            ai.call("news", body(max_tokens=SMALL))
        q = aibudget.quote([{"model": HAIKU, "input_tokens_est": 0, "max_output_tokens": SMALL, "feature": "news"}])
        self.assertAlmostEqual(q["items"][0]["output_fraction"], 1_000 / SMALL)
        self.assertTrue(q["items"][0]["basis"].startswith("observed"))


# ------------------------------------------------------------------ C. thread compaction

BIG = "x" * 20_000


def question(i: int) -> dict:
    return {"role": "user", "content": [{"type": "text", "text": f"<contexto_do_terminal>c</contexto_do_terminal>\n\nPergunta {i}"}]}


def turn_msgs(i: int, n: int) -> list:
    return [question(i),
            {"role": "assistant", "content": [{"type": "tool_use", "id": f"t{n}", "name": "run_sql",
                                               "input": {"sql": f"SELECT {n}"}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"t{n}",
                                          "content": f"[T{n}] fonte: cache local (QL) · data: 2026-11-10\n{BIG}"}]},
            {"role": "assistant", "content": [{"type": "text", "text": f"Resposta {i} [T{n}]"}]}]


def thread(k: int) -> list:
    out = []
    for i in range(1, k + 1):
        out += turn_msgs(i, i)
    return out


class Compaction(Base):
    def compact_provider(self, text="Resumo: perguntou 1 e 2; valor 42 [T1].", calls=None):
        def answer(b):
            return reply(HAIKU, inp=1_000, out=100, text=text)
        self.provider(answer, calls)

    def test_triggers_cuts_at_a_turn_and_keeps_pairs_valid(self):
        calls = []
        self.compact_provider(calls=calls)
        conv = {"id": "c" * 16, "messages": thread(4)}
        self.assertGreater(ai._msg_tokens(conv["messages"]), ai.COMPACT_TOKENS)
        out = ai._compact(conv, {})
        self.assertEqual(out[0], 2)                                            # questions 1 and 2 summarised
        m = conv["messages"]
        self.assertTrue(ai._is_summary(m[0]))
        self.assertEqual(m[1], question(3))                                    # the cut is a question boundary
        self.assertEqual(m[2:], thread(4)[9:])
        self.assertEqual(ai.repair_tool_pairs(m), m)
        self.assertIn("[T1] SQL: SELECT 1 · fonte: cache local (QL) · data: 2026-11-10", m[0]["content"][0]["text"])
        self.assertIn("[T2] SQL: SELECT 2", m[0]["content"][0]["text"])
        self.assertNotIn("[T3]", m[0]["content"][0]["text"])
        sent = calls[0][1]
        self.assertEqual(sent["model"], ai.cheapest_model())
        self.assertLessEqual(sent["max_tokens"], ai.COMPACT_MAX_TOKENS)
        r, = store.rows("SELECT feature, state FROM ai_reservation")
        self.assertEqual((r["feature"], r["state"]), ("compact", "settled"))

    def test_below_threshold_or_few_turns_does_nothing(self):
        calls = []
        self.compact_provider(calls=calls)
        small = {"messages": [m if m["role"] != "user" or m["content"][0].get("type") != "tool_result" else
                              {**m, "content": [{**m["content"][0], "content": "[T1] fonte: x · data: y"}]}
                              for m in thread(4)]}
        self.assertIsNone(ai._compact(small, {}))
        two = {"messages": thread(2) + [{"role": "assistant", "content": [{"type": "text", "text": BIG * 3}]}]}
        self.assertGreater(ai._msg_tokens(two["messages"]), ai.COMPACT_TOKENS)  # long, but only 2 questions
        self.assertIsNone(ai._compact(two, {}))
        self.assertEqual(calls, [])

    def test_no_double_compaction_until_the_thread_grows(self):
        self.compact_provider()
        conv = {"id": "d" * 16, "messages": thread(4)}
        ai._compact(conv, {})
        conv["messages"] += turn_msgs(5, 5)                                     # one more question: 3 after the summary
        self.assertGreater(ai._msg_tokens(conv["messages"][1:]), ai.COMPACT_TOKENS)
        before = list(conv["messages"])
        self.assertIsNone(ai._compact(conv, {}))
        self.assertEqual(conv["messages"], before)
        conv["messages"] += turn_msgs(6, 6)                                     # 4 after it: compacts again
        out = ai._compact(conv, {})
        self.assertEqual(out[0], 2)
        text = conv["messages"][0]["content"][0]["text"]
        self.assertIn('perguntas="4"', text)
        for n in (1, 2, 3, 4):                                                  # earlier data calls stay citable
            self.assertIn(f"[T{n}] SQL: SELECT {n}", text)
        self.assertEqual(ai.repair_tool_pairs(conv["messages"]), conv["messages"])

    def test_failure_budget_or_oversized_summary_keep_the_thread(self):
        conv = {"id": "e" * 16, "messages": thread(4)}
        orig = list(conv["messages"])
        self.provider(SourceError("Anthropic", "HTTP 500", 500))
        self.assertIsNone(ai._compact(conv, {}))
        with mock.patch.object(ai, "call", side_effect=aibudget.BudgetError("x", "day", 0, 1)):
            self.assertIsNone(ai._compact(conv, {}))
        self.compact_provider(text="y" * 200_000)
        self.assertEqual(ai._compact(conv, {})[0], 0)
        self.assertEqual(conv["messages"], orig)

    def test_tool_results_repaired_into_the_cut_question_are_dropped(self):
        self.compact_provider()
        msgs = thread(4)
        msgs[8] = {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t2", "is_error": True,
                                                 "content": ai.INTERRUPTED}] + question(3)["content"]}
        conv = {"id": "f" * 16, "messages": msgs}
        ai._compact(conv, {})
        self.assertEqual(conv["messages"][1], question(3))
        self.assertEqual(ai.repair_tool_pairs(conv["messages"]), conv["messages"])

    def test_ask_emits_the_note_and_numbering_continues(self):
        cid = "a1b2c3d4e5f60718"
        transcript = []
        for i in range(1, 5):
            transcript += [{"role": "user", "text": f"Pergunta {i}", "ctx": {}},
                           {"role": "assistant", "text": f"Resposta {i}", "tools": [{"name": "run_sql", "n": i}]}]
        ai._save_conv({"id": cid, "title": "t", "messages": thread(4), "transcript": transcript,
                       "created": "2026-11-12T00:00:00Z", "fncat": None}, {})
        self.compact_provider()
        streams = iter([sql_stream(), text_stream()])
        with mock.patch.object(ai, "open_stream", side_effect=lambda *a, **k: next(streams)), \
                mock.patch.object(ai, "_catalogue", return_value=""):
            events = list(ai.ask({"conv_id": cid, "text": "E agora?", "ctx": {"lang": "en"}}).events)
        note = [e for e in events if e["type"] == "note" and e.get("kind") == "compacted"]
        self.assertEqual(len(note), 1)
        self.assertEqual(note[0]["turns"], 2)
        self.assertIn("long conversation", note[0]["text"])
        tool = [e for e in events if e["type"] == "tool"][0]
        self.assertEqual(tool["n"], 5)                                          # follows [T4]
        conv = ai._load_conv(cid)
        self.assertTrue(ai._is_summary(conv["messages"][0]))
        self.assertEqual(len(conv["transcript"]), len(transcript) + 2)          # the UI transcript is untouched
        self.assertEqual(conv["transcript"][:len(transcript)], transcript)
        done = events[-1]
        compact_cost = store.rows("SELECT cost FROM ai_usage WHERE feature='compact'")[0]["cost"]
        self.assertGreaterEqual(done["cost"], round(compact_cost, 5))           # part of this question's cost


# ------------------------------------------------------------------ D. consent

class Consent(Base):
    def setUp(self):
        super().setUp()
        ai_consent(False)
        self.calls = []
        self.provider(calls=self.calls)
        p = mock.patch.object(ai, "open_stream", side_effect=lambda *a, **k: self.calls.append(a) or text_stream())
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(ai, "_catalogue", return_value="")
        p.start()
        self.addCleanup(p.stop)

    def assertRefused(self, fn):
        with self.assertRaises(ai.ConsentRequired) as cm:
            out = fn()
            if isinstance(out, ai.Stream):
                list(out.events)
        e = cm.exception
        self.assertEqual((e.status, e.payload["code"]), (403, "consent_required"))
        self.assertEqual(e.payload["error"], str(e))
        return e

    def test_every_entry_point_is_refused_without_consent(self):
        doc = ({"type": "document", "source": {"type": "text", "media_type": "text/plain", "data": "texto"}}, {"pages": 1})
        with mock.patch.object(aidocs, "_doc", return_value=doc):
            self.assertRefused(lambda: ai.ask({"text": "Qual a Selic?"}))       # before the stream starts: HTTP 403
            self.assertRefused(lambda: ai.optimize({"text": "lucro petro"}))
            self.assertRefused(lambda: sear.sear({"q": "juros hoje", "refresh": True}))
            self.assertRefused(lambda: aidocs.summary({"sha": "a" * 64, "kind": "pdf", "refresh": True}))
            self.assertRefused(lambda: aidocs.ask_doc({"sha": "a" * 64, "kind": "pdf", "question": "q?"}))
            self.assertRefused(lambda: aidocs.estimate({"sha": "a" * 64, "kind": "pdf"}))
            self.assertRefused(lambda: aidocs.nl_sql({"question": "quantas barras?"}))
            self.assertRefused(lambda: ai.count_tokens(body()))
            self.assertRefused(lambda: ai.call("x", body()))
            self.assertRefused(lambda: next(ai.stream("x", body())))
        self.assertEqual(self.calls, [])
        self.assertEqual(store.rows("SELECT * FROM ai_reservation"), [])
        out = aidocs.news_rank({"items": [{"id": "n1", "title": "Petrobras sobe"}], "lang": "pt"})
        self.assertIn("Anthropic", out.get("disabled") or "")

    def test_accept_withdraw_and_version_bump(self):
        c = ai.status()["consent"]
        self.assertEqual(c, {"given": False, "at": None, "version": None, "required_version": 1})
        c = ai.h_consent({"accept": True})
        self.assertTrue(c["given"])
        self.assertEqual((c["version"], c["required_version"]), (1, 1))
        self.assertIsInstance(c["at"], str)
        self.assertEqual(ai.status()["consent"], c)
        list(ai.ask({"text": "Qual a Selic?"}).events)
        self.assertEqual(len(self.calls), 1)
        c = ai.h_consent({"accept": False})
        self.assertEqual((c["given"], c["at"], c["version"]), (False, None, None))
        self.assertRefused(lambda: ai.optimize({"text": "x"}))
        ai.h_consent({"accept": True})
        with mock.patch.object(ai, "CONSENT_VERSION", 2):
            c = ai.status()["consent"]
            self.assertEqual((c["given"], c["version"], c["required_version"]), (False, 1, 2))
            self.assertRefused(lambda: ai.optimize({"text": "x"}))
        for bad in ({}, {"accept": "yes"}, {"accept": 1}):
            with self.assertRaises(ValueError):
                ai.h_consent(bad)

    def test_withdrawn_mid_answer_is_an_error_event_with_the_code(self):
        ai_consent(True)
        st = ai.ask({"text": "Qual a Selic?"})
        ai_consent(False)
        events = list(st.events)
        err = [e for e in events if e["type"] == "error"]
        self.assertEqual(err[0].get("code"), "consent_required")
        self.assertEqual(events[-1]["type"], "done")

    def test_classification(self):
        self.assertEqual(ai_exposure.kv_class(ai.CONSENT_KEY), ai_exposure.NEVER)
        self.assertIn((r"^/api/ai/consent$", ai.h_consent), ai.ROUTES_POST)
        self.assertNotIn("/api/ai/consent", [p for p, _ in ai.ROUTES_GET])


class StreamedFloor(unittest.TestCase):
    """Hidden reasoning: with no output count from the provider, an interrupted stream is booked for at least the
    tokens the model could have generated since message_start (aibudget.STREAM_TOKENS_PER_SECOND)."""

    def book(self, **prog):
        base = {"started": True, "usage": {"input_tokens": 1000}, "output_tokens": None, "bytes": 0, "searches": 0,
                "fallback": False, "seconds": 0.0}
        return aibudget._streamed("claude-opus-5-5", None, 1000, {**base, **prog})[2]

    def test_time_floor_and_precedence(self):
        margin = lambda n: n + max(aibudget.STREAM_MARGIN_MIN, -(-n * aibudget.STREAM_MARGIN // 1))  # noqa: E731
        self.assertEqual(self.book(bytes=400), margin(400))                      # no time elapsed: the bytes
        floor = 20 * aibudget.STREAM_TOKENS_PER_SECOND
        self.assertEqual(self.book(bytes=400, seconds=20.0), margin(floor))      # 20 s of silent thinking
        self.assertEqual(self.book(bytes=9000, seconds=20.0), margin(9000))      # more was streamed than the floor
        self.assertEqual(self.book(bytes=400, seconds=20.0, output_tokens=700), margin(700))  # the provider's count wins
        acc = ai._Acc()
        self.assertEqual(acc.progress()["seconds"], 0.0)
        acc.event({"type": "message_start", "message": {"model": "claude-opus-5-5", "usage": {"input_tokens": 5}}})
        time.sleep(0.02)
        self.assertGreater(acc.progress()["seconds"], 0.0)


if __name__ == "__main__":
    unittest.main()
