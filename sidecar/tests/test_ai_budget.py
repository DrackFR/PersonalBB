"""C14 / audit A09 — the daily AI ceiling as an atomic reservation (aibudget.py, docs/ask-cost.md).

Simulated provider only: ai.request_json / ai.open_stream are replaced, nothing leaves the process. Covered here:
the worst-case arithmetic and its estimator, races between threads and between processes for a ceiling that fits
only k calls, settlement (reported usage), conservative spend after a failure, a cancelled or broken stream, release
when nothing can have been billed, stale reservations, the per-call / per-question / output limits, the day
boundary, and that no caller reaches the Messages endpoint without an open reservation."""

from _isolation import TMP as _TMP, ai_consent  # noqa: F401  (must come before personalbb_worker)

import ast
import functools
import json
import os
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from personalbb_worker import ai, aibudget, aidocs, sear, store
from personalbb_worker.net import SourceError

import _subproc

PKG = Path(ai.__file__).resolve().parent


@functools.lru_cache(maxsize=None)
def package_sources() -> tuple:
    """(path, text, ast) of every module of the package, parsed once for the static NoBypass checks."""
    out = []
    for path in sorted(PKG.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        out.append((path, text, ast.parse(text)))
    return tuple(out)
HAIKU, OPUS = "claude-haiku-5-5", "claude-opus-5-5"


def body(model=HAIKU, max_tokens=10_000, text="oi", **extra) -> dict:
    return {**ai.base_body(model, "low", max_tokens), "messages": [{"role": "user", "content": text}], **extra}


def reply(model=HAIKU, inp=100, out=50, **usage) -> dict:
    return {"model": model, "stop_reason": "end_turn", "content": [{"type": "text", "text": "ok"}],
            "usage": {"input_tokens": inp, "output_tokens": out, **usage}}


def cold_tokens(b: dict) -> int:
    """The byte bound of a request (what reserve() uses before any prefix of it was answered)."""
    base, _, sizes = aibudget._prefixes(b)
    return base + sum(sizes) + aibudget.OVERHEAD_TOKENS


def worst_of(b: dict, max_tokens: int | None = None) -> float:
    c = aibudget._curve(b, cold_tokens(b))
    return c["fixed"] + c["slope"] * (b["max_tokens"] if max_tokens is None else max_tokens)


SMALL = 4_000  # an output cap below MIN_OUTPUT_TOKENS: such a call is admitted whole or refused, never lowered


def sse(*events) -> list[bytes]:
    out = []
    for ev in events:
        out += [f"event: {ev['type']}\n".encode(), f"data: {json.dumps(ev)}\n".encode(), b"\n"]
    return out


class FakeResp(list):
    closed = False

    def close(self):
        self.closed = True


START = {"type": "message_start", "message": {"model": OPUS, "usage": {"input_tokens": 1000, "cache_read_input_tokens": 0}}}
TEXT = [{"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Resposta "}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "parcial"}}]
END = [{"type": "content_block_stop", "index": 0},
       {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 200}},
       {"type": "message_stop"}]


def reservations(where="1=1") -> list[dict]:
    return store.rows(f"SELECT * FROM ai_reservation WHERE {where} ORDER BY opened")


class Base(unittest.TestCase):
    def setUp(self):
        conn = aibudget._db()
        conn.execute("DELETE FROM ai_usage")
        conn.execute("DELETE FROM ai_reservation")
        conn.commit()
        store.kv_set("ai:settings", json.dumps({}))
        ai_consent()
        aibudget._seen.clear()
        self.key = mock.patch.object(ai.secrets, "get", side_effect=lambda n: "test-key" if n == ai.KEY_NAME else None)
        self.key.start()
        self.addCleanup(self.key.stop)
        self.addCleanup(self._clear)  # leave no open hold or spend behind for the next module (any run order)

    @staticmethod
    def _clear():
        conn = aibudget._db()
        conn.execute("DELETE FROM ai_usage")
        conn.execute("DELETE FROM ai_reservation")
        conn.commit()
        store.kv_set("ai:settings", json.dumps({}))

    def settings(self, **kw):
        store.kv_set("ai:settings", json.dumps({**json.loads(store.kv_get("ai:settings") or "{}"), **kw}))

    def provider(self, answer=None, calls=None):
        """Replace the non-streaming HTTP call; `answer` is a message, an exception or a function of the body."""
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


class WorstCase(Base):
    def test_output_cap_and_fallback_attempt(self):
        b = body(HAIKU, 10_000)
        c = aibudget._curve(b, 1_000)
        self.assertAlmostEqual(c["slope"] * 1e6, 0.50)                      # Haiku: no fallback, its own output price
        self.assertAlmostEqual(c["fixed"], 1_000 * 0.10 / 1e6)
        c = aibudget._curve(body(OPUS, 32_000), 1_000)
        self.assertEqual(aibudget.dearest(), "claude-fable-5-1")
        self.assertEqual(aibudget.dearest_fallback(), "claude-opus-5")       # published price of the dearest target
        self.assertAlmostEqual(c["slope"] * 1e6, 20.0 + 25.0)                # + one fallback attempt at that price
        self.assertAlmostEqual(c["fixed"], 1_000 * (4.0 + 5.0) / 1e6)
        self.assertTrue(c["fallback"])

    def test_cache_write_multiplier_and_web_fees(self):
        cached = body(HAIKU, 1_000, cache_control={"type": "ephemeral"})
        self.assertAlmostEqual(aibudget._curve(cached, 10_000)["fixed"], 10_000 * 0.10 * 1.25 / 1e6)
        hour = body(HAIKU, 1_000, system=[{"type": "text", "text": "s", "cache_control": {"type": "ephemeral", "ttl": "1h"}}])
        self.assertAlmostEqual(aibudget._curve(hour, 10_000)["fixed"], 10_000 * 0.10 * 2.0 / 1e6)
        web = body(HAIKU, 1_000, tools=[dict(ai.WEB_SEARCH_TOOL)])
        c = aibudget._curve(web, 10_000)
        tokens = 10_000 + 5 * aibudget.WEB_SEARCH_INPUT_TOKENS
        self.assertEqual(c["web"], 5)
        self.assertAlmostEqual(c["fixed"], tokens * 0.10 / 1e6 + 5 * ai.WEB_SEARCH_USD)

    def test_haiku_long_prompt_rate(self):
        c = aibudget._curve(body(HAIKU, 1_000), 150_000)
        self.assertAlmostEqual(c["fixed"], 150_000 * 0.50 / 1e6)
        self.assertAlmostEqual(c["slope"] * 1e6, 2.50)

    def test_unknown_model_is_priced_at_the_dearest(self):
        self.assertAlmostEqual(ai.cost_of("claude-new-9", {"input_tokens": 1_000_000, "output_tokens": 1_000_000}), 10.0 + 50.0)
        c = aibudget._curve({"model": "claude-new-9", "max_tokens": 100, "messages": []}, 0)
        self.assertEqual(c["priced_as"], "claude-fable-5-1")
        self.assertAlmostEqual(c["slope"] * 1e6, 50.0)

    def test_fallback_attempts_are_charged_from_usage_iterations(self):
        msg = {"model": "claude-opus-5", "usage": {"input_tokens": 100, "output_tokens": 100, "iterations": [
            {"type": "message", "input_tokens": 1_000, "output_tokens": 500},
            {"type": "fallback_message", "input_tokens": 100, "output_tokens": 100}]}}
        cost, note = aibudget.actual_cost(OPUS, msg)
        self.assertAlmostEqual(cost, ai.cost_of(OPUS, {"input_tokens": 1_000, "output_tokens": 500})
                               + (100 * 5.0 + 100 * 25.0) / 1e6)             # Claude Opus 5 at its published price
        self.assertIsNone(note)
        msg["model"] = "claude-new-9"                                        # served by a model with no price at all
        cost, note = aibudget.actual_cost(OPUS, msg)
        self.assertAlmostEqual(cost, ai.cost_of(OPUS, {"input_tokens": 1_000, "output_tokens": 500})
                               + ai.cost_of("claude-fable-5-1", {"input_tokens": 100, "output_tokens": 100}))
        self.assertIn("claude-new-9", note)
        self.assertIn("claude-fable-5-1", note)


class Estimator(Base):
    def test_bytes_bound_text_from_above(self):
        text = "Lucro líquido da ação — variação de 12,5% no trimestre; dívida/EBITDA 2,1×. " * 40
        est = aibudget.estimate_input(body(text=text))
        self.assertEqual(est["how"], "bytes")
        self.assertGreaterEqual(est["tokens"], len(text.encode("utf-8")) + aibudget.OVERHEAD_TOKENS)

    def test_answered_prefix_is_exact_and_the_rest_is_bytes(self):
        first = body(text="primeira pergunta")
        self.provider(reply(inp=500, cache_read_input_tokens=200, cache_creation_input_tokens=50))
        ai.call("t", first)
        more = [{"role": "assistant", "content": "resposta"}, {"role": "user", "content": "segunda pergunta"}]
        nxt = {**first, "messages": first["messages"] + more}
        est = aibudget.estimate_input(nxt)
        self.assertEqual(est["how"], "prefix")
        rest = sum(len(aibudget._dumps(m)) for m in more)
        self.assertEqual(est["tokens"], 750 + rest + 2 * aibudget.PER_MESSAGE_TOKENS)
        changed = {**nxt, "system": "outro prompt"}                           # another system prompt: nothing known
        self.assertEqual(aibudget.estimate_input(changed)["how"], "bytes")

    def test_documents_are_counted_by_the_api(self):
        doc = {"type": "document", "source": {"type": "text", "media_type": "text/plain", "data": "x" * 50_000}}
        b = body(text=[doc, {"type": "text", "text": "resuma"}])
        with mock.patch.object(ai, "count_tokens", return_value=12_345) as ct:
            est = aibudget.estimate_input(b)
        ct.assert_called_once()
        self.assertEqual((est["how"], est["tokens"]), ("count", 12_345))

    def test_a_pdf_that_cannot_be_counted_is_refused_before_any_call(self):
        pdf = {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": "JVBERi0="}}
        b = body(text=[pdf, {"type": "text", "text": "resuma"}])
        calls = []
        self.provider(calls=calls)
        with mock.patch.object(ai, "count_tokens", return_value=0), self.assertRaises(ValueError):
            ai.call("doc_summary", b)
        with mock.patch.object(ai, "count_tokens", side_effect=SourceError("Anthropic", "HTTP 429", 429)), \
                self.assertRaises(SourceError):
            ai.call("doc_summary", b)
        self.assertEqual(calls, [])
        self.assertEqual(reservations(), [])


class Settle(Base):
    def test_success_replaces_the_reservation_by_the_reported_usage(self):
        calls = []
        self.provider(reply(inp=1_000, out=400), calls)
        b = body()
        msg = ai.call("feat", b, ref="r1")
        expected = ai.cost_of(HAIKU, {"input_tokens": 1_000, "output_tokens": 400})
        self.assertAlmostEqual(msg["_cost"], expected)
        self.assertNotIn("_limited", msg)
        r, = reservations()
        self.assertEqual((r["state"], r["feature"], r["ref"], r["how"]), ("settled", "feat", "r1", "bytes"))
        self.assertAlmostEqual(r["worst"], worst_of(b))
        self.assertGreater(r["worst"], expected)
        u, = store.rows("SELECT * FROM ai_usage")
        self.assertEqual((u["id"], u["feature"], u["input"], u["output"]), (r["usage_id"], "feat", 1_000, 400))
        self.assertAlmostEqual(ai.spent(), expected)
        self.assertEqual(aibudget.held(), 0.0)

    def test_failure_after_the_request_went_out_keeps_the_worst_case(self):
        timeout = SourceError("Anthropic", "network error: timed out")
        timeout.__cause__ = TimeoutError("timed out")
        self.provider(timeout)
        b = body()
        with self.assertRaises(SourceError):
            ai.call("feat", b)
        r, = reservations()
        self.assertEqual((r["state"], r["basis"]), ("estimated", "worst"))    # non-streamed: nothing known, worst case
        self.assertAlmostEqual(r["cost"], worst_of(b))
        self.assertAlmostEqual(ai.spent(), worst_of(b))                      # counted in the day, as an estimate
        self.assertIsNone(store.rows("SELECT output FROM ai_usage")[0]["output"])
        self.assertEqual(ai.status()["policy"]["estimated_today"]["calls"], 1)

    def test_unknown_exception_and_reply_without_usage_keep_the_worst_case(self):
        self.provider(RuntimeError("boom"))
        with self.assertRaises(RuntimeError):
            ai.call("feat", body())
        self.assertEqual(reservations()[0]["state"], "estimated")
        self.provider({"model": HAIKU, "content": []})                       # HTTP 200 without usage
        msg = ai.call("feat", body())
        self.assertAlmostEqual(msg["_cost"], worst_of(body()))
        self.assertEqual([r["state"] for r in reservations()], ["estimated", "estimated"])

    def test_released_when_nothing_can_have_been_billed(self):
        refused = SourceError("Anthropic", "network error: refused")
        refused.__cause__ = urllib.error.URLError(ConnectionRefusedError(10061, "refused"))
        offline = SourceError("Anthropic", "offline (fixtures mode)")        # raised before any connection
        for err in (refused, offline, SourceError("Anthropic", "HTTP 529", 529), SourceError("Anthropic", "HTTP 400", 400)):
            self.provider(err)
            with self.assertRaises(SourceError):
                ai.call("feat", body())
        self.assertEqual([r["state"] for r in reservations()], ["released"] * 4)
        self.assertEqual(store.rows("SELECT * FROM ai_usage"), [])
        self.assertEqual((ai.spent(), aibudget.held()), (0.0, 0.0))

    def test_no_key_reserves_nothing(self):
        self.key.stop()
        with mock.patch.object(ai.secrets, "get", return_value=None), self.assertRaises(ValueError):
            ai.call("feat", body())
        self.key.start()
        self.assertEqual(reservations(), [])

    def test_usage_above_the_reservation_is_recorded_in_full_and_flagged(self):
        self.provider(reply(inp=50_000_000, out=10))
        msg = ai.call("feat", body())
        self.assertAlmostEqual(msg["_cost"], ai.cost_of(HAIKU, {"input_tokens": 50_000_000, "output_tokens": 10}))
        self.assertIn("acima da reserva", reservations()[0]["note"])
        self.assertEqual(ai.status()["policy"]["over_reservation_today"], 1)


class Streams(Base):
    def _open(self, resp):
        p = mock.patch.object(ai, "open_stream", side_effect=lambda *a, **k: resp)
        p.start()
        self.addCleanup(p.stop)

    def _drain(self, gen):
        while True:
            try:
                next(gen)
            except StopIteration as fin:
                return fin.value

    def test_complete_stream_settles_at_the_reported_usage(self):
        self._open(FakeResp(sse(START, *TEXT, *END)))
        msg = self._drain(ai.stream("ask", body(OPUS, 32_000)))
        self.assertAlmostEqual(msg["_cost"], ai.cost_of(OPUS, {"input_tokens": 1_000, "output_tokens": 200}))
        self.assertNotIn("_estimated", msg)
        self.assertEqual(reservations()[0]["state"], "settled")

    @staticmethod
    def booked(streamed_tokens: int) -> int:
        """AF-5.0 output side of an interrupted stream: what was streamed + 25 %, at least 256 tokens."""
        return streamed_tokens + max(aibudget.STREAM_MARGIN_MIN, -(-streamed_tokens * 25 // 100))

    TEXT_BYTES = len(json.dumps(TEXT[0]["content_block"]).encode()) + len("Resposta ") + len("parcial")

    def test_broken_stream_is_booked_at_what_was_streamed(self):
        resp = FakeResp(sse(START, *TEXT))                                   # ends without message_delta
        self._open(resp)
        b = body(OPUS, 32_000)
        msg = self._drain(ai.stream("ask", b))
        self.assertTrue(msg["_estimated"])
        r, = reservations()
        self.assertEqual((r["state"], r["basis"]), ("estimated", "streamed"))
        # AF-5.0 ("relax it", 2026-11-12): the prompt as message_start reported it (1,000 tokens at the model's price)
        # + the bytes streamed so far as tokens + margin; no fallback attempt (none started).
        expected = ai.cost_of(OPUS, {"input_tokens": 1_000, "output_tokens": self.booked(self.TEXT_BYTES)})
        self.assertAlmostEqual(r["cost"], expected)
        self.assertLess(r["cost"], r["worst"])
        self.assertIn("transmitido", r["note"])
        self.assertAlmostEqual(ai.spent(), expected)
        u, = store.rows("SELECT input, output FROM ai_usage")
        self.assertEqual((u["input"], u["output"]), (1_000, None))           # the output is an estimate, not a count
        self.assertTrue(resp.closed)
        p = ai.status()["policy"]["estimated_today"]
        self.assertEqual((p["calls"], p["streamed"]), (1, 1))                 # still "estimates, not bills"

    def test_cancelled_stream_is_booked_at_what_was_streamed(self):
        resp = FakeResp(sse(START, *TEXT, *END))
        self._open(resp)
        gen = ai.stream("ask", body(OPUS, 32_000))
        self.assertEqual(next(gen)[0], "start")
        gen.close()                                                          # the consumer went away mid-answer
        r, = reservations()
        self.assertEqual((r["state"], r["basis"]), ("estimated", "streamed"))
        started = len(json.dumps(TEXT[0]["content_block"]).encode())
        self.assertAlmostEqual(r["cost"], ai.cost_of(OPUS, {"input_tokens": 1_000, "output_tokens": self.booked(started)}))
        self.assertEqual(aibudget.held(), 0.0)
        self.assertTrue(resp.closed)

    def test_reported_output_wins_over_bytes_and_the_margin_is_a_quarter(self):
        big = "x" * 8_000
        events = [START, TEXT[0], {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": big}}]
        self._open(FakeResp(sse(*events)))
        self._drain(ai.stream("ask", body(OPUS, 32_000)))
        n = len(json.dumps(TEXT[0]["content_block"]).encode()) + 8_000
        self.assertEqual(self.booked(n), n + n // 4)                          # above 1,024 tokens: 25 %
        self.assertAlmostEqual(reservations()[0]["cost"], ai.cost_of(OPUS, {"input_tokens": 1_000, "output_tokens": self.booked(n)}))
        aibudget._db().execute("DELETE FROM ai_reservation")
        aibudget._db().execute("DELETE FROM ai_usage")
        aibudget._db().commit()
        reported = {"type": "message_delta", "delta": {}, "usage": {"output_tokens": 3_000}}  # usage, no stop_reason yet
        self._open(FakeResp(sse(*events, reported)))
        self._drain(ai.stream("ask", body(OPUS, 32_000)))
        self.assertAlmostEqual(reservations()[0]["cost"], ai.cost_of(OPUS, {"input_tokens": 1_000, "output_tokens": self.booked(3_000)}))

    def test_reported_cache_classes_and_started_searches_are_priced(self):
        start = {"type": "message_start", "message": {"model": OPUS, "usage": {
            "input_tokens": 50, "cache_read_input_tokens": 20_000, "cache_creation_input_tokens": 3_000}}}
        search = {"type": "content_block_start", "index": 1,
                  "content_block": {"type": "server_tool_use", "id": "s1", "name": "web_search", "input": {}}}
        self._open(FakeResp(sse(start, *TEXT, search)))
        self._drain(ai.stream("ask", body(OPUS, 32_000, tools=[dict(ai.WEB_SEARCH_TOOL)])))
        r, = reservations()
        n = self.TEXT_BYTES + len(json.dumps(search["content_block"]).encode())
        expected = ai.cost_of(OPUS, {"input_tokens": 50, "cache_read_input_tokens": 20_000,
                                     "cache_creation_input_tokens": 3_000 + aibudget.WEB_SEARCH_INPUT_TOKENS,
                                     "output_tokens": self.booked(n), "server_tool_use": {"web_search_requests": 1}})
        self.assertAlmostEqual(r["cost"], expected)
        self.assertEqual(r["basis"], "streamed")

    def test_never_more_than_the_reservation(self):
        events = [START, TEXT[0], {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "y" * 50_000}}]
        self._open(FakeResp(sse(*events)))
        b = body(HAIKU, SMALL)                                                # a 4,000-token cap, 50 kB streamed
        self._drain(ai.stream("ask", b))
        r, = reservations()
        self.assertAlmostEqual(r["cost"], r["worst"])
        self.assertEqual(r["basis"], "streamed")

    def test_a_fallback_mid_stream_keeps_the_old_rule(self):
        fb = {"type": "content_block_start", "index": 1, "content_block": {"type": "fallback"}}
        self._open(FakeResp(sse(START, *TEXT, fb)))
        b = body(OPUS, 32_000)
        self._drain(ai.stream("ask", b))
        r, = reservations()
        expected = ai.cost_of(OPUS, {"input_tokens": 1_000, "output_tokens": 32_000}) \
            + ai.cost_of("claude-opus-5", {"input_tokens": cold_tokens(b), "output_tokens": 32_000})
        self.assertAlmostEqual(r["cost"], expected)                          # prompt known, output at the cap
        self.assertEqual(r["basis"], "worst")

    def test_connection_lost_while_reading(self):
        class Dropping(FakeResp):
            def __iter__(self):
                yield from list.__iter__(self)
                raise ConnectionResetError("reset by peer")

        self._open(Dropping(sse(START, *TEXT)))
        with self.assertRaises(ConnectionResetError):
            self._drain(ai.stream("ask", body(OPUS, 32_000)))
        self.assertEqual(reservations()[0]["state"], "estimated")

    def test_error_event_before_any_output(self):
        self._open(FakeResp(sse({"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}})))
        b = body(OPUS, 32_000)
        with self.assertRaises(SourceError):
            self._drain(ai.stream("ask", b))
        r, = reservations()
        self.assertEqual(r["state"], "estimated")                            # HTTP 200 was answered: not provably free
        self.assertAlmostEqual(r["cost"], worst_of(b))                       # no message_start: the worst case
        self.assertEqual(r["basis"], "worst")

    def test_stream_refused_by_the_api_is_released(self):
        p = mock.patch.object(ai, "open_stream", side_effect=SourceError("Anthropic", "HTTP 429", 429))
        p.start()
        self.addCleanup(p.stop)
        with self.assertRaises(SourceError):
            self._drain(ai.stream("ask", body(OPUS, 32_000)))
        self.assertEqual(reservations()[0]["state"], "released")

    def test_cancelled_ask_answer_leaves_no_open_reservation(self):
        self._open(FakeResp(sse(START, *TEXT, *END)))
        with mock.patch.object(ai, "_catalogue", return_value=""):
            st = ai.ask({"text": "Qual a Selic?"})
            conv_id = None
            for ev in st.events:
                if ev["type"] == "conv":
                    conv_id = ev["id"]
                if ev["type"] == "text":
                    break
            st.cancel()
            st.events.close()                                                # what dropping the HTTP response does
        r, = reservations()
        self.assertEqual((r["state"], r["feature"]), ("estimated", "ask"))
        self.assertEqual(aibudget.held(), 0.0)
        self.assertAlmostEqual(ai.spent(), r["cost"])
        # The partial answer was still saved (looked up by id: other modules' conversations share the database).
        self.assertEqual(ai.conversation({}, conv_id)["transcript"][-1]["text"], "Resposta ")


class Limits(Base):
    def test_per_call_limit_refuses_before_calling(self):
        calls = []
        self.provider(calls=calls)
        self.settings(call_usd=0.01)
        with self.assertRaises(aibudget.BudgetError) as cm:
            ai.call("feat", body(OPUS, 32_000))
        self.assertEqual(cm.exception.limit, "call")
        self.assertIn("limite por chamada", str(cm.exception))
        self.assertIn("per-call AI limit", str(cm.exception))
        self.assertEqual((calls, reservations()), ([], []))

    def test_output_cap_setting_is_enforced_on_the_request(self):
        calls = []
        self.provider(calls=calls)
        self.settings(max_output_tokens=2_048)
        msg = ai.call("feat", body(HAIKU, 10_000))
        self.assertEqual(calls[0][1]["max_tokens"], 2_048)
        self.assertEqual(msg["_limited"], 2_048)
        self.assertEqual(reservations()[0]["max_output"], 2_048)

    def test_output_is_lowered_to_what_the_day_still_allows(self):
        calls = []
        self.provider(calls=calls)
        b = body(HAIKU, 10_000)
        self.settings(budget_usd=worst_of(b, 6_000))
        msg = ai.call("feat", b)
        sent = calls[0][1]["max_tokens"]
        self.assertTrue(aibudget.MIN_OUTPUT_TOKENS <= sent <= 6_000, sent)
        self.assertEqual(msg["_limited"], sent)
        self.assertLessEqual(reservations()[0]["worst"], worst_of(b, 6_000) + 1e-9)
        self.assertEqual(b["max_tokens"], 10_000)                            # the caller's request is not mutated

    def test_refused_when_not_even_the_minimum_output_fits(self):
        calls = []
        self.provider(calls=calls)
        b = body(HAIKU, 10_000)
        self.settings(budget_usd=worst_of(b, 3_000))
        with self.assertRaises(aibudget.BudgetError) as cm:
            ai.call("feat", b)
        e = cm.exception
        self.assertEqual(e.limit, "day")
        self.assertAlmostEqual(e.left, worst_of(b, 3_000))
        self.assertAlmostEqual(e.need, worst_of(b, aibudget.MIN_OUTPUT_TOKENS))
        self.assertIn("restam", str(e))
        self.assertIn("left of", str(e))
        self.assertEqual(calls, [])
        small = body(HAIKU, 2_000)                                           # asks for less than the minimum: all or nothing
        ai.call("feat", small)
        self.assertEqual(calls[-1][1]["max_tokens"], 2_000)

    def test_per_question_limit_counts_what_the_question_already_spent(self):
        calls = []
        self.provider(calls=calls)
        b = body(HAIKU, 10_000)
        self.settings(turn_usd=0.01)
        ai.call("sear", b, turn=0.0)
        with self.assertRaises(aibudget.BudgetError) as cm:
            ai.call("sear", b, turn=0.0099)
        self.assertEqual(cm.exception.limit, "turn")
        self.assertIn("limite por pergunta", str(cm.exception))
        self.assertEqual(len(calls), 1)

    def test_precheck_counts_open_reservations(self):
        b = body()
        self.settings(budget_usd=worst_of(b))
        ai._check_budget()
        res = aibudget.reserve("feat", b)
        with self.assertRaises(ValueError) as cm:
            ai._check_budget()
        self.assertIn("orçamento diário de IA atingido", str(cm.exception))
        res.release()
        ai._check_budget()

    def test_zero_budget_refuses_everything(self):
        self.settings(budget_usd=0)
        with self.assertRaises(aibudget.BudgetError):
            aibudget.reserve("feat", body(HAIKU, 16))

    def test_settings_validation_and_policy_fields(self):
        out = ai.save_settings({"call_usd": 1.5, "turn_usd": 2, "max_output_tokens": 8000})
        self.assertEqual((out["settings"]["call_usd"], out["settings"]["turn_usd"], out["settings"]["max_output_tokens"]),
                         (1.5, 2.0, 8000))
        for bad in ({"call_usd": 0}, {"turn_usd": 501}, {"max_output_tokens": 100}, {"max_output_tokens": "muito"},
                    {"call_usd": float("nan")}):
            with self.assertRaises(ValueError, msg=bad):
                ai.save_settings(bad)
        p = ai.status()["policy"]
        for k in ("day", "clock", "budget_usd", "spent_today", "reserved_now", "left_usd", "estimated_today", "call_usd",
                  "turn_usd", "max_output_tokens", "min_output_tokens", "stale_after_s", "prices_checked",
                  "fallback_priced_as", "output_reserve_usd", "open_calls", "over_reservation_today"):
            self.assertIn(k, p)
        self.assertEqual((p["call_usd"], p["max_output_tokens"], p["prices_checked"]), (1.5, 8000, ai.PRICES_CHECKED))
        self.assertAlmostEqual(p["output_reserve_usd"], 8000 * (20.0 + 25.0) / 1e6)
        self.assertEqual(p["fallback_priced_as"], "claude-opus-5")
        defaults = ai.DEFAULTS
        self.assertEqual((defaults["call_usd"], defaults["turn_usd"], defaults["max_output_tokens"]), (3.5, 4.0, 32_000))

    def test_reserved_now_is_visible_while_a_call_runs(self):
        seen = {}
        self.provider(lambda b: seen.update(ai.status()["policy"]) or reply())
        b = body()
        ai.call("feat", b)
        self.assertAlmostEqual(seen["reserved_now"], round(worst_of(b), 4))
        self.assertEqual(seen["open_calls"], 1)
        self.assertEqual(ai.status()["policy"]["reserved_now"], 0.0)


class Stale(Base):
    def test_stale_reservation_becomes_spend_and_a_late_settle_corrects_it(self):
        b = body(max_tokens=SMALL)
        self.settings(budget_usd=worst_of(b) * 1.5)
        res = aibudget.reserve("feat", b, ref="dead")
        conn = store.db()
        conn.execute("UPDATE ai_reservation SET opened=? WHERE id=?", (time.time() - aibudget.STALE_S - 5, res.id))
        conn.commit()
        with self.assertRaises(aibudget.BudgetError):                        # still held: a second call does not fit…
            aibudget.reserve("feat", b)
        r, = reservations()                                                  # …and that attempt swept the dead one
        self.assertEqual(r["state"], "estimated")
        self.assertTrue(r["note"].startswith("stale"))
        self.assertAlmostEqual(ai.spent(), worst_of(b))                      # never forgotten: spend of its day
        self.assertEqual(aibudget.held(), 0.0)
        cost = res.settle(reply(inp=100, out=50))                            # the call was alive after all
        self.assertAlmostEqual(ai.spent(), cost)
        self.assertEqual(len(store.rows("SELECT * FROM ai_usage")), 1)
        self.assertEqual(reservations()[0]["state"], "settled")
        aibudget.reserve("feat", b).release()                                # and the ceiling is free again

    def test_sweep_keeps_young_reservations_and_prunes_old_closed_ones(self):
        res = aibudget.reserve("feat", body())
        old = aibudget.reserve("feat", body())
        old.release()
        conn = store.db()
        conn.execute("UPDATE ai_reservation SET opened=? WHERE id=?", (time.time() - (aibudget.KEEP_DAYS + 1) * 86400, old.id))
        conn.commit()
        self.assertEqual(aibudget.sweep(), 0)
        aibudget.reserve("feat", body()).release()                           # reserve() prunes
        ids = {r["id"] for r in reservations()}
        self.assertIn(res.id, ids)
        self.assertNotIn(old.id, ids)
        self.assertEqual(reservations(f"id='{res.id}'")[0]["state"], "open")


class DayBoundary(Base):
    def test_a_call_belongs_to_the_day_it_was_admitted(self):
        b = body()
        self.settings(budget_usd=worst_of(b) * 1.2)
        with mock.patch.object(ai, "_today", return_value="2026-11-10"):
            res = aibudget.reserve("feat", b)
            self.assertAlmostEqual(aibudget.held(), worst_of(b))
        with mock.patch.object(ai, "_today", return_value="2026-11-11"):     # midnight (BRT) passes mid-call
            self.assertEqual(aibudget.held(), 0.0)                           # the new day starts with its whole ceiling
            other = aibudget.reserve("feat", b)
            cost = res.settle(reply())
            self.assertEqual(ai.spent(), 0.0)
            other.release()
        u, = store.rows("SELECT day, cost FROM ai_usage")
        self.assertEqual(u["day"], "2026-11-10")
        self.assertAlmostEqual(ai.spent("2026-11-10"), cost)

    def test_today_is_the_brt_calendar_day(self):
        from datetime import datetime, timedelta, timezone
        self.assertEqual(ai._today(), datetime.now(timezone(timedelta(hours=-3))).date().isoformat())
        self.assertEqual(ai.status()["policy"]["clock"], "BRT (UTC−3)")


class Race(Base):
    N, K = 16, 4

    def test_threads_racing_for_a_ceiling_that_fits_k_calls(self):
        b = body(max_tokens=SMALL)
        w = worst_of(b)
        budget = self.K * w + w / 2
        self.settings(budget_usd=budget)
        start, go, lock = threading.Barrier(self.N), threading.Event(), threading.Lock()
        sent, refused, errors, peak = [], [], [], []

        def fake(url, source, headers=None, json_body=None, timeout=None):
            with lock:
                sent.append(1)
            go.wait(20)                                                      # every admitted call is in flight at once
            return reply(), {}

        def worker():
            try:
                start.wait(20)
                try:
                    ai.call("race", body(max_tokens=SMALL))
                except aibudget.BudgetError as e:
                    with lock:
                        refused.append(e.limit)
            except Exception as e:  # noqa: BLE001
                errors.append(repr(e))
            finally:
                store.close()

        with mock.patch.object(ai, "request_json", side_effect=fake):
            threads = [threading.Thread(target=worker) for _ in range(self.N)]
            for t in threads:
                t.start()
            deadline = time.time() + 20
            while len(sent) + len(refused) < self.N and time.time() < deadline and not errors:
                time.sleep(0.01)
            peak.append(aibudget.held())
            go.set()
            for t in threads:
                t.join(20)
        self.assertEqual(errors, [])
        self.assertEqual(len(sent), self.K)                                  # exactly k reached the provider
        self.assertEqual(refused, ["day"] * (self.N - self.K))
        self.assertAlmostEqual(peak[0], self.K * w)
        self.assertLessEqual(peak[0], budget)
        self.assertEqual(len(reservations("state='settled'")), self.K)
        self.assertEqual(aibudget.held(), 0.0)
        self.assertLessEqual(ai.spent(), budget)

    CHILD = r"""
import sys
import _isolation  # the parent's throwaway dirs (PERSONALBB_TEST_TMP is inherited)
import json, os
from pathlib import Path
from personalbb_worker import ai, aibudget, config
assert Path(os.environ["PERSONALBB_TEST_TMP"]).resolve() in Path(config.STATE_DIR).resolve().parents, config.STATE_DIR
body = {**ai.base_body("claude-haiku-5-5", "low", 4_000), "messages": [{"role": "user", "content": "oi"}]}
aibudget._db()
print("ready", flush=True)
sys.stdin.readline()
admitted = 0
for _ in range(int(sys.argv[1])):
    try:
        aibudget.reserve("race", body)   # left open on purpose: the worst moment for the ceiling
        admitted += 1
    except aibudget.BudgetError:
        pass
print(json.dumps({"admitted": admitted, "pid": os.getpid()}), flush=True)
"""

    def test_processes_racing_for_the_same_ceiling(self):
        b = body(max_tokens=SMALL)
        w = worst_of(b)
        k, procs_n, tries = 5, 3, 6
        budget = k * w + w / 2
        self.settings(budget_usd=budget)
        store.db().commit()
        # _subproc puts sidecar/src and sidecar/tests on each child's sys.path (the bundled Python ignores PYTHONPATH)
        procs = [_subproc.popen_python(self.CHILD, str(tries), tests=True, stdin=_subproc.PIPE,
                                       stdout=_subproc.PIPE, stderr=_subproc.PIPE)
                 for _ in range(procs_n)]
        try:
            for p in procs:
                self.assertEqual(p.stdout.readline().strip(), "ready", p.stderr.read() if p.poll() is not None else "")
            for p in procs:                                                  # all three start reserving together
                p.stdin.write("go\n")
                p.stdin.flush()
            outs = [json.loads(p.communicate(timeout=120)[0].strip().splitlines()[-1]) for p in procs]
        finally:
            for p in procs:
                if p.poll() is None:
                    p.kill()
        self.assertEqual(sum(o["admitted"] for o in outs), k)                # never k + 1, whoever got them
        self.assertEqual(len({o["pid"] for o in outs}), procs_n)
        rows = reservations("state='open'")
        self.assertEqual(len(rows), k)
        self.assertEqual({r["pid"] for r in rows} <= {o["pid"] for o in outs}, True)
        self.assertLessEqual(aibudget.held(), budget)
        with self.assertRaises(aibudget.BudgetError):                        # this process sees their holds too
            aibudget.reserve("race", b)

    def test_two_connections_cannot_both_take_the_last_slot(self):
        b = body(max_tokens=SMALL)
        w = worst_of(b)
        self.settings(budget_usd=w * 1.5)
        results = []

        def worker(barrier):
            try:
                barrier.wait(10)
                results.append(aibudget.reserve("race", b))
            except aibudget.BudgetError:
                results.append(None)
            finally:
                store.close()

        for _ in range(10):                                                  # a few rounds: the race is timing-dependent
            barrier = threading.Barrier(2)
            ts = [threading.Thread(target=worker, args=(barrier,)) for _ in range(2)]
            for t in ts:
                t.start()
            for t in ts:
                t.join(20)
            got = [r for r in results if r is not None]
            self.assertEqual(len(got), 1, results)
            got[0].release()
            results.clear()


class NoBypass(Base):
    """Nothing reaches POST /v1/messages without an open reservation for that very request."""

    def _guard(self, hits):
        def check(url, json_body):
            if not url.endswith("/messages"):
                return
            rows = reservations("state='open'")
            match = [r for r in rows if r["model"] == json_body["model"] and r["max_output"] == json_body["max_tokens"]]
            if not match:
                raise AssertionError(f"model call without a reservation: {json_body.get('model')}")
            hits.append(match[0]["feature"])

        def fake_request(url, source, headers=None, json_body=None, timeout=None):
            check(url, json_body)
            if "render_page" in json.dumps(json_body.get("tools") or []):
                content = [{"type": "tool_use", "id": "r1", "name": "render_page", "input": {"title": "t", "sections": []}}]
                return {"model": json_body["model"], "stop_reason": "tool_use", "content": content,
                        "usage": {"input_tokens": 10, "output_tokens": 5}}, {}
            text = json.dumps({"sql": "SELECT 1", "explanation": "x"}) if "output_config" in json_body \
                and "format" in json_body["output_config"] else "Pergunta reescrita."
            return {"model": json_body["model"], "stop_reason": "end_turn", "content": [{"type": "text", "text": text}],
                    "usage": {"input_tokens": 10, "output_tokens": 5}}, {}

        def fake_open(url, source, headers=None, json_body=None, timeout=600):
            check(url, json_body)
            return FakeResp(sse(START, *TEXT, *END))

        for name, fake in (("request_json", fake_request), ("open_stream", fake_open)):
            p = mock.patch.object(ai, name, side_effect=fake)
            p.start()
            self.addCleanup(p.stop)

    def test_every_driven_caller_holds_a_reservation_while_the_request_is_out(self):
        hits = []
        self._guard(hits)
        with mock.patch.object(ai, "_catalogue", return_value=""):
            ai.optimize({"text": "lucro petro"})
            aidocs.nl_sql({"question": "quantas barras de preço existem?"})
            list(sear.sear({"q": "juros no brasil hoje", "refresh": True}).events)
            list(ai.ask({"text": "Qual a Selic?"}).events)
        self.assertEqual(hits, ["optimize", "sql", "sear", "ask"])
        self.assertEqual(reservations("state='open'"), [])
        self.assertEqual(len(reservations("state='settled'")), 4)

    def test_the_guard_itself_fails_a_call_without_reservation(self):
        self._guard([])
        with self.assertRaises(AssertionError):
            ai.request_json(f"{ai.API}/messages", ai.SOURCE, json_body=body())

    def test_only_call_and_stream_post_to_the_messages_endpoint(self):
        """Static: the API base URL is used by four functions of ai.py and nowhere else; the two that post a
        Messages request reserve before they send. Every other module spends through ai.call / ai.stream."""
        src = (PKG / "ai.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        users = {}
        for fn in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
            if any(isinstance(n, ast.Name) and n.id == "API" for n in ast.walk(fn)):
                users[fn.name] = ast.get_source_segment(src, fn)
        self.assertEqual(set(users), {"call", "stream", "count_tokens", "ping"})
        for name, send in (("call", "request_json("), ("stream", "open_stream(")):
            code = users[name]
            self.assertIn("/messages\"", code)
            self.assertLess(code.index("aibudget.reserve("), code.index(send), name)
        for name in ("count_tokens", "ping"):                                # these two spend no tokens
            self.assertNotIn("/messages\"", users[name])
        offenders = []
        for path, text, tree in package_sources():
            if path.name == "ai.py":
                continue
            if "api.anthropic.com" in text and path.name != "sources_inventory.py":  # the inventory lists endpoints
                offenders.append(f"{path.name}: names the API host")
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "ai" \
                        and node.attr in ("API", "_headers", "request_json", "open_stream", "record"):
                    offenders.append(f"{path.name}:{node.lineno}: ai.{node.attr}")
        self.assertEqual(offenders, [])

    def test_callers_of_the_model_are_the_known_features(self):
        """A new ai.call / ai.stream site shows up here, so its feature gets listed in docs/ask-cost.md."""
        found = set()
        for path, _, tree in package_sources():
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call) or not node.args or not isinstance(node.args[0], ast.Constant):
                    continue
                f = node.func
                name = f.attr if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id == "ai" \
                    else f.id if isinstance(f, ast.Name) and path.name == "ai.py" else None
                if name in ("call", "stream") and isinstance(node.args[0].value, str):
                    found.add(node.args[0].value)
        self.assertEqual(found, {"ask", "optimize", "sear", "workflow", "doc_summary", "doc_qa", "news", "news_rank",
                                 "news_translate", "sql", "ern_calendar", "hypo_parse", "krns_listener", "compact",
                                 "report", "report_summary", "column", "watch_digest", "watch_workspace",
                                 "krns_redline", "krns_brief", "forensic", "debate", "qrank_note", "argos",
                                 "ern_note", "bt_critique", "screen_parse", "sector_primer",  # KRNS AI wave 1
                                 "bi_brief", "doc_translate",  # BI's on-click AI brief; DOCV's on-click translation
                                 "splc_extract",  # SPLC: the reading of the filings on a company's first open
                                 "brief_edition",  # BRIEF: the optional AI rewrite of an edition (click, or scheduled with content=ai)
                                 "aiod_note",  # AIOD: the on-click AI paragraph over the summary's numbered sentences
                                 "regs_brief",  # REGS: the on-click briefing note of one regulatory item
                                 "lab_designer",  # LAB 25: a panel draft from a typed request, on click with consent
                                 "kpi_extract",  # KPI/GUID/COV/LITI: one reading per company document, first open or click
                                 "kpi_figures",  # KPI: the opt-in reading of a PDF's charts and maps, on click
                                 "sector_view",
                                 "news_themes",  # NI: one opt-in batch of unclassified headlines, on click
                                 "news_theme_brief"})  # NI/MCN: the on-click channel digest  # BI VIEW: the on-click AI analyst view of an industry


class AskBetweenSteps(Base):
    def test_a_step_that_no_longer_fits_stops_the_answer_cleanly(self):
        """Another call takes the rest of the ceiling while the first step runs: the next step is refused before it
        is sent, the answer ends with the reason and the conversation is saved."""
        tool = sse({"type": "message_start", "message": {"model": OPUS, "usage": {"input_tokens": 2000}}},
                   {"type": "content_block_start", "index": 0, "content_block": {"type": "tool_use", "id": "t1", "name": "run_sql", "input": {}}},
                   {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": '{"sql": "SELECT 1 AS one"}'}},
                   {"type": "content_block_stop", "index": 0},
                   {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 50}})
        opened = []

        def fake_open(url, source, headers=None, json_body=None, timeout=600):
            opened.append(json_body)
            if len(opened) == 1:                                             # someone else's hold, mid-step
                conn = store.db()
                conn.execute("INSERT INTO ai_reservation (id, ts, opened, day, feature, worst, state, pid) VALUES "
                             "('other', '', ?, ?, 'news', ?, 'open', 1)", (time.time(), ai._today(), 4.9))
                conn.commit()
            return FakeResp(tool)

        self.settings(budget_usd=5.0)
        with mock.patch.object(ai, "open_stream", side_effect=fake_open), mock.patch.object(ai, "_catalogue", return_value=""):
            events = list(ai.ask({"text": "conte as barras"}).events)
        self.assertEqual(len(opened), 1)                                     # the second step never left
        errors = [e["error"] for e in events if e["type"] == "error"]
        self.assertEqual(len(errors), 1)
        self.assertIn("orçamento diário de IA", errors[0])
        self.assertEqual(events[-1]["type"], "done")
        self.assertEqual([r["state"] for r in reservations("feature='ask'")], ["settled"])
        conv = ai.conversation({}, events[-1]["id"])
        self.assertEqual(conv["transcript"][-1]["tools"][0]["name"], "run_sql")


if __name__ == "__main__":
    unittest.main()
