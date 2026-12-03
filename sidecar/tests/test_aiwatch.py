"""AI watchers (AF-5.4, docs/ai-watchers.md): the gate and the background consent, filing digests (text vs headline,
48-hour rule, 20 a day, the allowance), due() as a table, scheduled report and workflow runs headless, Run now,
limits, read flags, exposure classes and the alerts hook; workspace checks (deterministic diff, 0 AI calls without
changes), slot and inbox dedupe, and the additive column migration (PBB-15).

Simulated provider only: ai.request_json / ai.open_stream are replaced, nothing leaves the process. The scheduler
thread is never started: tests call due(), tick(), execute() and process_digest() directly."""

from _isolation import TMP as _TMP, ai_consent  # noqa: F401  (must come before personalbb_worker)

import json
import os
import re
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from personalbb_worker import (admission, ai, aibudget, ai_exposure, aireports as rp, aiwatch as aw, aiworkflows,
                               alerts, docviewer, store)

HAIKU, OPUS, SONNET = "claude-haiku-5-5", "claude-opus-5-5", "claude-sonnet-5-5"
TZ = timezone(timedelta(hours=-3))
MON = datetime(2026, 11, 16, 9, 0, tzinfo=TZ)  # a Monday, 09:00 local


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


def report_script(body: dict) -> list[dict]:
    """A report section: a data section reads one route then writes; a text section writes at once."""
    model = body["model"]
    sid = re.search(r'section="(\w+)"', body["messages"][0]["content"][0]["text"]).group(1)
    if "tools" not in body or any(m["role"] == "assistant" for m in body["messages"]):
        return message([{"type": "text", "text": f"Conclusão de {sid}: receita de R$ 1 bi [T1]. Mais texto."}],
                       "end_turn", model)
    return message([{"type": "tool_use", "id": f"{sid}-a", "name": "api_get", "input": {"path": "/api/security/WEGE3"}}],
                   "tool_use", model)


def ask_script(body: dict) -> list[dict]:
    """An ASK step: first a data call and a screen action (which must not run), then the answer."""
    model = body["model"]
    last = body["messages"][-1]
    if last["role"] == "user" and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in last["content"]):
        return message([{"type": "text", "text": "A PETR4 subiu 2% [T1]. Fim."}], "end_turn", model)
    return message([{"type": "tool_use", "id": "t1", "name": "api_get", "input": {"path": "/api/security/PETR4"}},
                    {"type": "tool_use", "id": "t2", "name": "open_panel", "input": {"command": "PETR4 GP"}}],
                   "tool_use", model)


def fake_api_get(path, allow_portfolio, contract=False, how=None):
    return {"source": "FAKE", "as_of": "2026-11-16", "path": path, "value": 1}


def digest_reply(model=HAIKU, text="É um fato relevante sobre a venda de um ativo. O valor é R$ 1 bi.") -> dict:
    return {"model": model, "stop_reason": "end_turn", "content": [{"type": "text", "text": text}],
            "usage": {"input_tokens": 300, "output_tokens": 60}}


class Base(unittest.TestCase):
    def setUp(self):
        conn = aibudget._db()
        conn.execute("DELETE FROM ai_usage")
        conn.execute("DELETE FROM ai_reservation")
        conn.commit()
        c = aw._db()
        c.execute("DELETE FROM ai_inbox")
        c.execute("DELETE FROM ai_schedule")
        c.commit()
        alerts._db().execute("DELETE FROM alert_item")
        alerts._db().execute("DELETE FROM alert_watch")
        alerts._db().commit()
        rp._db().execute("DELETE FROM ai_report")
        rp._db().commit()
        rp._active = None
        for k in (aw.CONSENT_KEY, aw.SETTINGS_KEY, aw.STATE_KEY):
            store.kv_set(k, "null")
        store.kv_set("ai:settings", json.dumps({}))
        aw._pending.clear()
        aw._running = None
        while not aw._queue.empty():
            aw._queue.get_nowait()
        ai_consent()
        aibudget._seen.clear()
        for target, name, kw in ((ai.secrets, "get", {"side_effect": lambda n: "test-key" if n == ai.KEY_NAME else None}),
                                 (ai, "api_get", {"side_effect": fake_api_get}),
                                 (rp, "_catalogue", {"return_value": "- /api/security/{ticker} — profile"})):
            p = mock.patch.object(target, name, **kw)
            p.start()
            self.addCleanup(p.stop)
        self.calls: list[dict] = []
        self.streams: list[dict] = []

    def tearDown(self):
        rp._active = None
        aw._running = None

    def settings(self, **kw):
        store.kv_set("ai:settings", json.dumps({**json.loads(store.kv_get("ai:settings") or "{}"), **kw}))

    def watchers_on(self):
        aw.h_watch({"enabled": True})

    def allow_ai(self):
        """In this (test) profile watchers do not start by themselves unless PERSONALBB_TEST_AI=1."""
        p = mock.patch.dict(os.environ, {"PERSONALBB_TEST_AI": "1"})
        p.start()
        self.addCleanup(p.stop)

    def provider_json(self, answer=None):
        def fake(url, source, headers=None, json_body=None, timeout=None):
            self.calls.append(json_body)
            out = answer(json_body) if callable(answer) else answer
            if isinstance(out, BaseException):
                raise out
            return dict(out if out is not None else digest_reply(json_body["model"])), {}
        p = mock.patch.object(ai, "request_json", side_effect=fake)
        p.start()
        self.addCleanup(p.stop)

    def provider_stream(self, answer):
        def fake(url, source, headers=None, json_body=None, timeout=600):
            self.streams.append(json_body)
            return FakeResp(sse(*answer(json_body)))
        p = mock.patch.object(ai, "open_stream", side_effect=fake)
        p.start()
        self.addCleanup(p.stop)

    def document(self, data: bytes | None = b"<html><body><p>Fato relevante: venda do ativo X por R$ 1 bi.</p></body></html>",
                 kind="html"):
        def fake(url):
            if data is None:
                raise ValueError("offline")
            return {"kind": kind, "url": url}, data
        p = mock.patch.object(docviewer, "fetch_transient", side_effect=fake)
        p.start()
        self.addCleanup(p.stop)

    def alert(self, filed_days_ago=0, ticker="PETR4", subject="Fato relevante: venda de ativo") -> int:
        """One new unread alert (primed entity) through alerts._ingest, so the hook runs."""
        conn = alerts._db()
        conn.execute("INSERT OR IGNORE INTO alert_watch(ticker, market, entity, primed, added_at) VALUES (?,?,?,1,?)",
                     (ticker, "CVM", f"CVM:{ticker}", "2026-11-01T00:00:00+00:00"))
        conn.commit()
        d = (date.today() - timedelta(days=filed_days_ago)).isoformat()
        key = f"CVM:{ticker}:{d}:{subject}:{os.urandom(4).hex()}"
        alerts._ingest([{"key": key, "entity": f"CVM:{ticker}", "ticker": ticker, "company": "PETROBRAS",
                         "source": "CVM", "category": "Fato Relevante", "type": "", "subject": subject, "filed": d,
                         "filed_date": d, "link": "https://www.rad.cvm.gov.br/doc?x=1", "version": "1",
                         "importance": "high"}], {f"CVM:{ticker}"}, date.today())
        return store.one("SELECT id FROM alert_item WHERE key=?", (key,))["id"]

    def background_spent(self, usd: float):
        conn = aibudget._db()
        aibudget._usage_row(conn, ai._today(), "x", HAIKU, None, usd, None, None, aibudget.BACKGROUND)
        conn.commit()


# ------------------------------------------------------------------ consent and gate

class Consent(Base):
    def test_record_withdraw_and_status(self):
        st = aw.status()
        self.assertEqual((st["enabled"], st["consent"]["given"], st["consent"]["required_version"]), (False, False, 1))
        self.assertEqual(st["auto_off"], aw.AUTO_OFF)                         # test profile
        st = aw.h_watch({"enabled": True, "digests": False, "lang": "en"})
        self.assertTrue(st["enabled"] and st["consent"]["given"])
        self.assertEqual((st["digests"], st["lang"], st["consent"]["version"]), (False, "en", 1))
        self.assertTrue(ai.settings()["background_enabled"])
        st = aw.h_watch({"enabled": False})
        self.assertFalse(st["enabled"] or st["consent"]["given"] or ai.settings()["background_enabled"])
        self.assertEqual(set(st), {"enabled", "consent", "digests", "allowance", "running", "unread", "auto_off", "lang"})
        self.assertEqual(set(st["allowance"]), {"cap_usd", "spent_today", "reserved_now"})

    def test_enabling_needs_the_general_consent_first(self):
        ai_consent(False)
        with self.assertRaises(ai.ConsentRequired):
            aw.h_watch({"enabled": True})
        self.assertFalse(aw.consent()["given"])
        for bad in ({"enabled": "yes"}, {"digests": 1}, {"lang": "fr"}):
            with self.assertRaises(ValueError):
                aw.h_watch(bad)

    def test_version_bump_asks_again_and_the_budget_layer_refuses(self):
        self.watchers_on()
        self.provider_json()
        with mock.patch.object(aw, "WATCH_CONSENT_VERSION", 2):
            self.assertFalse(aw.consent()["given"])
            self.assertFalse(aw.status()["enabled"])
            with self.assertRaises(aibudget.BudgetError) as cm:
                ai.call("watch_digest", {**ai.base_body(HAIKU, "low", 800), "messages": [{"role": "user", "content": "x"}]},
                        feature_class="background")
            self.assertEqual(cm.exception.limit, "background_consent")
        self.assertEqual((self.calls, store.rows("SELECT * FROM ai_reservation")), ([], []))

    def test_each_missing_condition_closes_the_gate_and_sends_nothing(self):
        self.provider_json()
        self.document()
        self.allow_ai()
        self.watchers_on()
        self.assertIsNone(aw.gate())
        cases = [("consent", lambda: ai_consent(False), lambda: ai_consent(True)),
                 ("background_enabled", lambda: self.settings(background_enabled=False),
                  lambda: self.settings(background_enabled=True)),
                 ("background consent", lambda: aw.set_consent(False), lambda: aw.set_consent(True))]
        for name, close, reopen in cases:
            with self.subTest(name):
                i = self.alert()
                close()
                self.assertIsNotNone(aw.gate())
                out = aw.process_digest(i)
                self.assertEqual(out["skipped"], "gate")
                self.assertTrue(out["why"])
                reopen()
        self.assertEqual(self.calls, [])
        self.assertEqual(aw.inbox()["items"], [])

    def test_background_off_is_refused_by_the_budget_layer_too(self):
        aw.set_consent(True)
        self.provider_json()
        with self.assertRaises(aibudget.BudgetError) as cm:
            ai.call("watch_digest", {**ai.base_body(HAIKU, "low", 800), "messages": [{"role": "user", "content": "x"}]},
                    feature_class="background")
        self.assertEqual(cm.exception.limit, "background_off")
        self.assertEqual(self.calls, [])


# ------------------------------------------------------------------ digests

class Digests(Base):
    def setUp(self):
        super().setUp()
        self.allow_ai()
        self.watchers_on()
        self.provider_json()

    def test_text_basis(self):
        self.document()
        i = self.alert()
        self.assertEqual(aw._queue.get_nowait(), i)                         # the hook queued it
        out = aw.process_digest(i)
        item = out["done"]
        self.assertEqual((item["kind"], item["basis"], item["link"], item["security"], item["read"]),
                         ("digest", "text", "PETR4 DOCS", "PETR4", False))
        self.assertEqual(item["title"], "PETR4 — Fato relevante: venda de ativo")
        self.assertGreater(item["cost"], 0)
        req = self.calls[0]
        self.assertEqual(req["model"], ai.cheapest_model())
        self.assertNotIn("thinking", req)
        self.assertLessEqual(req["max_tokens"], aw.DIGEST_MAX_TOKENS)
        sent = json.dumps(req["messages"], ensure_ascii=False)
        self.assertIn("venda do ativo X", sent)
        self.assertIn("português", req["system"][0]["text"])
        rows = store.rows("SELECT feature, feature_class, ref FROM ai_usage")
        self.assertEqual(rows, [{"feature": "watch_digest", "feature_class": "background", "ref": f"alert:{i}"}])
        self.assertEqual(aw.process_digest(i), {"skipped": "done_before"})  # never twice
        self.assertEqual(len(self.calls), 1)

    def test_headline_basis_when_the_document_is_unavailable_or_too_big(self):
        self.document(None)
        out = aw.process_digest(self.alert())
        self.assertEqual(out["done"]["basis"], "headline")
        self.assertNotIn("<documento>", json.dumps(self.calls[-1]["messages"]))
        self.assertIn("Só pelo título", self.calls[-1]["system"][0]["text"])
        big = b"<html><body>" + b"x " * (aw.TEXT_MAX_CHARS) + b"</body></html>"
        self.document(big)
        self.assertEqual(aw.process_digest(self.alert(subject="Outro"))["done"]["basis"], "headline")

    def test_english_prompt(self):
        aw.h_watch({"lang": "en"})
        self.document()
        aw.process_digest(self.alert())
        self.assertIn("in English", self.calls[0]["system"][0]["text"])

    def test_older_than_the_age_limit_when_first_seen_is_not_digested(self):
        self.document()
        self.assertNotEqual(aw.process_digest(self.alert(filed_days_ago=4)), {"skipped": "too_old"})  # CVM lag: still digested
        self.calls.clear()
        out = aw.process_digest(self.alert(subject="antigo", filed_days_ago=20))
        self.assertEqual(out, {"skipped": "too_old"})
        self.assertEqual(self.calls, [])

    def test_twenty_a_day_then_one_note(self):
        self.document()
        for _ in range(aw.DIGESTS_PER_DAY):
            aw.add_item("digest", "x", "y")
        self.assertEqual(aw.process_digest(self.alert()), {"skipped": "daily_cap"})
        self.assertEqual(aw.process_digest(self.alert(subject="b")), {"skipped": "daily_cap"})
        notes = [x for x in aw.inbox()["items"] if x["kind"] == "note"]
        self.assertEqual(len(notes), 1)
        self.assertEqual(self.calls, [])

    def test_allowance_used_up_one_note_and_the_queue_dropped(self):
        self.document()
        self.settings(background_usd=0.05)
        self.background_spent(0.05)
        a, b = self.alert(), self.alert(subject="b")
        self.assertEqual(aw._queue.qsize(), 2)
        self.assertEqual(aw.process_digest(a), {"skipped": "allowance"})
        self.assertEqual(aw._queue.qsize(), 0)                               # dropped for the day
        self.assertEqual(aw.process_digest(b), {"skipped": "dropped_today"})
        self.alert(subject="c")
        self.assertEqual(aw._queue.qsize(), 0)                               # new ones not queued today
        notes = [x for x in aw.inbox()["items"] if x["kind"] == "note"]
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["title"], aw.T["allowance_title"]["pt"])
        self.assertEqual(self.calls, [])

    def test_a_refusal_by_the_budget_layer_counts_as_the_allowance(self):
        self.document()
        self.settings(background_usd=0.01)
        self.background_spent(0.0099999)                                     # a tiny bit left: the call is refused
        out = aw.process_digest(self.alert())
        self.assertEqual(out["skipped"], "allowance")
        self.assertEqual(self.calls, [])
        self.assertEqual(len([x for x in aw.inbox()["items"] if x["kind"] == "note"]), 1)

    def test_digests_off(self):
        aw.h_watch({"digests": False})
        self.document()
        i = self.alert()
        self.assertTrue(aw._queue.empty())
        self.assertEqual(aw.process_digest(i), {"skipped": "digests_off"})


class Hook(Base):
    def test_does_nothing_when_watchers_are_off(self):
        self.allow_ai()
        aw.save({"kind": "report", "security": "PETR4", "cadence": {"type": "on_filing"}})
        self.alert()
        self.assertTrue(aw._queue.empty())
        self.assertEqual(aw._pending, set())

    def test_does_nothing_in_a_test_profile(self):
        self.watchers_on()
        self.alert()
        self.assertTrue(aw._queue.empty())

    def test_marks_on_filing_schedules_of_that_security(self):
        self.allow_ai()
        self.watchers_on()
        a = aw.save({"kind": "report", "security": "PETR4", "cadence": {"type": "on_filing"}})
        b = aw.save({"kind": "report", "security": "VALE3", "cadence": {"type": "on_filing"}})
        self.alert(ticker="PETR4")
        self.assertEqual(aw._pending, {a["id"]})
        self.assertNotIn(b["id"], aw._pending)

    def test_a_failing_hook_never_stops_the_poller(self):
        with mock.patch.object(aw, "on_new_items", side_effect=RuntimeError("boom")):
            self.assertIsInstance(self.alert(), int)


# ------------------------------------------------------------------ due(), pure

def sched(cad, next_run=None, last_run=None, enabled=True, sid="a" * 16, security="PETR4"):
    return {"id": sid, "cadence": cad, "next_run": next_run.isoformat() if next_run else None,
            "last_run": last_run.isoformat() if last_run else None, "enabled": enabled, "security": security}


DAILY = {"type": "daily", "time": "08:30"}


class Due(unittest.TestCase):
    def one(self, s, now=MON, pending=()):
        out = aw.due([s], now, {"pending": set(pending)})
        return out[0] if out else None

    def test_daily(self):
        a = self.one(sched(DAILY, MON.replace(hour=8, minute=30)))
        self.assertEqual((a["action"], a["slot"], a["next_run"]),
                         ("run", MON.replace(hour=8, minute=30), MON.replace(hour=8, minute=30) + timedelta(days=1)))
        self.assertIsNone(self.one(sched(DAILY, MON.replace(hour=8, minute=30) + timedelta(days=1))))
        self.assertEqual(self.one(sched({"type": "daily", "time": "09:00"}, MON))["action"], "run")  # at the slot

    def test_plan_when_no_next_run(self):
        a = self.one(sched(DAILY))
        self.assertEqual((a["action"], a["next_run"]), ("plan", MON.replace(hour=8, minute=30) + timedelta(days=1)))

    def test_catch_up_once_after_days_closed(self):
        a = self.one(sched(DAILY, MON.replace(hour=8, minute=30) - timedelta(days=3)))
        self.assertEqual((a["action"], a["slot"]), ("run", MON.replace(hour=8, minute=30)))
        self.assertGreater(a["next_run"], MON)                                # one run, next slot after now

    def test_weekly(self):
        mon = {"type": "weekly", "time": "08:30", "weekday": 0}
        self.assertEqual(self.one(sched(mon, MON.replace(hour=8, minute=30)))["action"], "run")
        self.assertEqual(aw.next_slot(mon, MON), MON.replace(hour=8, minute=30) + timedelta(days=7))
        wed = {"type": "weekly", "time": "07:00", "weekday": 2}
        self.assertEqual(aw.next_slot(wed, MON), datetime(2026, 11, 18, 7, 0, tzinfo=TZ))
        self.assertEqual(aw.latest_slot(wed, MON), datetime(2026, 11, 11, 7, 0, tzinfo=TZ))
        late = {"type": "weekly", "time": "10:00", "weekday": 0}
        self.assertEqual(aw.next_slot(late, MON), MON.replace(hour=10))    # later today

    def test_36_hour_rule(self):
        fri = {"type": "weekly", "time": "08:30", "weekday": 4}
        a = self.one(sched(fri, datetime(2026, 11, 13, 8, 30, tzinfo=TZ)))   # 72.5 h late
        self.assertEqual((a["action"], a["next_run"]), ("skip", datetime(2026, 11, 20, 8, 30, tzinfo=TZ)))
        self.assertIn("36 h", a["note"])
        sun = {"type": "weekly", "time": "21:00", "weekday": 6}
        self.assertEqual(self.one(sched(sun, datetime(2026, 11, 15, 21, 0, tzinfo=TZ)))["action"], "run")  # 12 h
        sat = {"type": "weekly", "time": "21:00", "weekday": 5}            # exactly 36 h: still runs
        self.assertEqual(self.one(sched(sat, datetime(2026, 11, 14, 21, 0, tzinfo=TZ)))["action"], "run")
        sat2 = {"type": "weekly", "time": "20:59", "weekday": 5}           # 36 h 01 min: skipped
        self.assertEqual(self.one(sched(sat2, datetime(2026, 11, 14, 20, 59, tzinfo=TZ)))["action"], "skip")

    def test_local_time_is_the_offset_of_now(self):
        utc_now = MON.astimezone(timezone.utc)                               # 12:00 UTC
        a = aw.due([sched(DAILY, MON.replace(hour=8, minute=30))], utc_now, {})[0]
        self.assertEqual(a["slot"], datetime(2026, 11, 16, 8, 30, tzinfo=timezone.utc))  # 08:30 in now's own offset
        self.assertEqual(aw.next_slot(DAILY, MON).utcoffset(), timedelta(hours=-3))

    def test_on_filing_once_a_day(self):
        of = {"type": "on_filing"}
        self.assertIsNone(self.one(sched(of)))                               # nothing pending
        self.assertEqual(self.one(sched(of), pending={"a" * 16})["action"], "run")
        self.assertEqual(self.one(sched(of, last_run=MON - timedelta(hours=2)), pending={"a" * 16})["action"], "drop")
        self.assertEqual(self.one(sched(of, last_run=MON - timedelta(days=1)), pending={"a" * 16})["action"], "run")

    def test_disabled_never_due(self):
        self.assertIsNone(self.one(sched(DAILY, MON - timedelta(days=1), enabled=False)))
        self.assertIsNone(self.one(sched({"type": "on_filing"}, enabled=False), pending={"a" * 16}))


# ------------------------------------------------------------------ schedules

class Schedules(Base):
    def test_save_validate_limits_delete(self):
        s = aw.save({"kind": "report", "security": "wege3", "cadence": {"type": "weekly", "time": "08:30", "weekday": 0}})
        self.assertEqual((s["kind"], s["security"], s["title"], s["enabled"], s["last_status"]),
                         ("report", "WEGE3", "WEGE3 — relatório de pesquisa", True, None))
        self.assertEqual(s["cadence"], {"type": "weekly", "time": "08:30", "weekday": 0})
        self.assertIsNotNone(aw._parse(s["next_run"]))
        self.assertEqual(set(s), {"id", "kind", "security", "workflow_id", "params", "title", "cadence", "enabled",
                                  "created", "last_run", "last_status", "last_note", "next_run"})
        off = aw.save({"id": s["id"], "kind": "report", "security": "WEGE3", "cadence": s["cadence"], "enabled": False})
        self.assertEqual((off["id"], off["enabled"], off["next_run"]), (s["id"], False, None))
        for bad in ({"kind": "x"}, {"kind": "report", "security": "WEGE3", "cadence": {"type": "daily", "time": "25:00"}},
                    {"kind": "report", "security": "WEGE3", "cadence": {"type": "weekly", "time": "08:00", "weekday": 7}},
                    {"kind": "report", "security": "WEGE3", "cadence": {"type": "hourly"}},
                    {"kind": "workflow", "workflow_id": "nope", "cadence": {"type": "daily", "time": "08:00"}}):
            with self.subTest(bad=bad), self.assertRaises((ValueError, LookupError)):
                aw.save(bad)
        with self.assertRaises(LookupError):
            aw.save({"id": "f" * 16, "kind": "report", "security": "WEGE3", "cadence": {"type": "on_filing"}})
        for i in range(aw.MAX_SCHEDULES - 1):
            aw.save({"kind": "report", "security": "PETR4", "cadence": {"type": "daily", "time": "08:00"}})
        with self.assertRaises(ValueError):
            aw.save({"kind": "report", "security": "PETR4", "cadence": {"type": "daily", "time": "08:00"}})
        self.assertEqual(aw.schedules()["max"], 10)
        self.assertEqual(aw.delete({}, s["id"]), {"ok": True})
        with self.assertRaises(LookupError):
            aw.delete({}, s["id"])

    def test_workflow_on_filing_refused(self):
        with self.assertRaises(ValueError):
            aw.clean_cadence({"type": "on_filing"}, "workflow")

    def test_run_now_409_while_running(self):
        s = aw.save({"kind": "report", "security": "WEGE3", "cadence": {"type": "daily", "time": "08:00"}})
        aw._running = {"schedule": "b" * 16, "since": "x"}
        with self.assertRaises(aw.Busy) as cm:
            aw.run_now({}, s["id"])
        self.assertEqual((cm.exception.status, cm.exception.payload["code"]), (409, "watch_running"))
        aw._running = None
        with self.assertRaises(LookupError):
            aw.run_now({}, "c" * 16)

    def test_gate_closed_run_is_skipped_with_the_reason(self):
        self.provider_stream(report_script)
        s = aw.save({"kind": "report", "security": "WEGE3", "cadence": {"type": "daily", "time": "08:00"}})
        out = aw.execute(s["id"])
        self.assertEqual(out["status"], "skipped")
        got = aw._get(s["id"])
        self.assertEqual((got["last_status"], got["last_run"]), ("skipped", None))
        self.assertIn("background", got["last_note"])
        self.assertEqual(self.streams, [])

    def test_tick_skips_a_late_slot_and_runs_nothing_in_a_test_profile(self):
        s = aw.save({"kind": "report", "security": "WEGE3", "cadence": {"type": "weekly", "time": "08:30", "weekday": 4}})
        aw._update(s["id"], next_run=datetime(2026, 11, 13, 8, 30, tzinfo=TZ).isoformat())
        self.assertEqual(aw.tick(MON), [])                                   # auto_off
        self.allow_ai()
        acts = aw.tick(MON)
        self.assertEqual([a["action"] for a in acts], ["skip"])
        got = aw._get(s["id"])
        self.assertEqual((got["last_status"], got["next_run"]),
                         ("skipped", datetime(2026, 11, 20, 8, 30, tzinfo=TZ).isoformat()))


class Runs(Base):
    def setUp(self):
        super().setUp()
        self.allow_ai()
        self.watchers_on()
        self.settings(background_usd=20.0, budget_usd=50.0, report_usd=10.0)

    def test_scheduled_report_headless(self):
        self.provider_stream(report_script)
        s = aw.save({"kind": "report", "security": "WEGE3", "cadence": {"type": "daily", "time": "08:30"}})
        aw._update(s["id"], next_run=MON.replace(hour=8, minute=30).isoformat())
        acts = aw.tick(MON)
        self.assertEqual([a["action"] for a in acts], ["run"])
        got = aw._get(s["id"])
        self.assertEqual(got["last_status"], "ok")
        self.assertEqual(got["next_run"], (MON.replace(hour=8, minute=30) + timedelta(days=1)).isoformat())
        self.assertIsNotNone(got["last_run"])
        item = aw.inbox()["items"][0]
        rid = item["ref"]
        self.assertEqual((item["kind"], item["link"], item["security"], item["title"]),
                         ("report", f"RPT {rid}", "WEGE3", "WEGE3 — relatório de pesquisa"))
        self.assertGreater(item["cost"], 0)
        self.assertIn("Conclusão de summary", item["text"])
        self.assertEqual(rp.get({}, rid)["status"], "done")
        rows = store.rows("SELECT feature, feature_class, run_id FROM ai_usage")
        self.assertEqual({r["feature_class"] for r in rows}, {"background"})
        self.assertEqual({r["feature"] for r in rows}, {"report", "report_summary"})
        self.assertEqual(len({r["run_id"] for r in rows}), 1)
        self.assertAlmostEqual(item["cost"], sum(r["cost"] for r in store.rows("SELECT cost FROM ai_usage")), places=4)
        self.assertIsNone(aw._running)

    def test_report_stopped_by_the_allowance(self):
        self.provider_stream(report_script)
        self.settings(background_usd=0.02)                                    # the first Sonnet calls do not fit
        s = aw.save({"kind": "report", "security": "WEGE3", "cadence": {"type": "daily", "time": "08:30"}})
        out = aw.execute(s["id"], "manual")
        self.assertEqual(out["status"], "failed")
        self.assertTrue(out["allowance"])
        self.assertEqual(len([x for x in aw.inbox()["items"] if x["kind"] == "note"]), 1)
        self.assertEqual(self.streams, [])

    def test_scheduled_workflow_headless_no_screen_action(self):
        self.provider_stream(ask_script)
        wf = aiworkflows.save({"title": "Resumo rápido", "params": [{"name": "TICKER", "type": "ticker", "default": "PETR4"}],
                               "steps": ["Como foi $TICKER hoje?", "E os riscos de $TICKER?"]})["item"]
        s = aw.save({"kind": "workflow", "workflow_id": wf["id"], "params": {"TICKER": "PETR4"},
                     "cadence": {"type": "daily", "time": "07:00"}})
        self.assertEqual(s["title"], "Resumo rápido · PETR4")
        out = aw.execute(s["id"], "manual")
        self.assertEqual(out["status"], "ok")
        item = out["item"]
        conv = ai.conversation({}, item["ref"])
        self.assertEqual((item["kind"], item["link"]), ("workflow", "ASK"))
        self.assertEqual([t["text"] for t in conv["transcript"] if t["role"] == "user"],
                         ["Como foi PETR4 hoje?", "E os riscos de PETR4?"])
        self.assertIn("PETR4 subiu", item["text"])
        for req in self.streams:                                              # action tools never offered
            self.assertFalse({t["name"] for t in req["tools"]} & ai.ACTION_TOOLS)
        actions = [a for t in conv["transcript"] if t["role"] == "assistant" for a in t.get("actions") or []]
        self.assertTrue(all(a["auto"] is False for a in actions))
        rows = store.rows("SELECT feature, feature_class FROM ai_usage")
        self.assertEqual({(r["feature"], r["feature_class"]) for r in rows}, {("ask", "background")})
        self.assertGreater(item["cost"], 0)
        self.assertEqual(aw._get(s["id"])["last_status"], "ok")

    def test_run_now_goes_through_the_same_path(self):
        self.provider_stream(report_script)
        s = aw.save({"kind": "report", "security": "WEGE3", "cadence": {"type": "daily", "time": "08:30"}})
        self.assertEqual(aw.run_now({}, s["id"]), {"ok": True})
        aw._threads["last"].join(60)
        self.assertEqual(aw._get(s["id"])["last_status"], "ok")
        self.assertIsNone(aw.status()["running"])
        self.assertEqual(aw.inbox()["items"][0]["kind"], "report")

    def test_on_filing_runs_once_a_day(self):
        self.provider_stream(report_script)
        s = aw.save({"kind": "report", "security": "PETR4", "cadence": {"type": "on_filing"}})
        aw._pending.add(s["id"])
        now = datetime.now().astimezone()
        self.assertEqual([a["action"] for a in aw.tick(now)], ["run"])
        self.assertEqual(aw._pending, set())
        aw._pending.add(s["id"])
        self.assertEqual([a["action"] for a in aw.tick(now)], ["drop"])
        self.assertEqual(len([x for x in aw.inbox()["items"] if x["kind"] == "report"]), 1)


# ------------------------------------------------------------------ inbox, exposure, lanes

class Inbox(Base):
    def test_read_flags_and_limit(self):
        a = aw.add_item("note", "a", "x")
        b = aw.add_item("digest", "b", "y", link="PETR4 DOCS", security="PETR4", cost=0.001, ref="alert:1", basis="text")
        self.assertEqual(aw.inbox()["unread"], 2)
        self.assertEqual(aw.mark_read({"ids": [a["id"]], "read": True}), {"unread": 1})
        self.assertEqual([x["id"] for x in aw.inbox({"unread": "1"})["items"]], [b["id"]])
        self.assertEqual(aw.mark_read({"ids": "all", "read": True}), {"unread": 0})
        self.assertEqual(aw.mark_read({"ids": [b["id"]], "read": False}), {"unread": 1})
        with self.assertRaises(ValueError):
            aw.mark_read({"ids": 3})
        for i in range(aw.MAX_INBOX + 5):
            aw.add_item("note", f"n{i}", "x")
        self.assertEqual(aw._db().execute("SELECT count(*) FROM ai_inbox").fetchone()[0], aw.MAX_INBOX)
        self.assertEqual(len(aw.inbox({"limit": "1000"})["items"]), aw.MAX_INBOX)
        self.assertEqual(len(aw.inbox()["items"]), 100)

    def test_exposure_and_lanes(self):
        self.assertEqual((ai_exposure.TABLES["ai_inbox"], ai_exposure.TABLES["ai_schedule"]),
                         (ai_exposure.NEVER, ai_exposure.NEVER))
        self.assertEqual(set(ai_exposure.ROUTES["aiwatch"].values()), {ai_exposure.NEVER})
        for path in ("/api/ai/watch", "/api/ai/watch/inbox", "/api/ai/watch/schedules"):
            self.assertIsNotNone(ai.route_allowed(path, {}, True))
        for path in ("/api/ai/watch", "/api/ai/watch/inbox/read", "/api/ai/watch/schedules",
                     "/api/ai/watch/schedules/0123456789abcdef/run", "/api/ai/watch/schedules/0123456789abcdef/delete"):
            self.assertEqual(admission.classify("POST", path), admission.GENERAL, path)
        self.assertEqual(admission.classify("POST", "/api/ai/ask"), admission.STREAM)


# ------------------------------------------------------------------ workspace checks and catch-up dedupe (PBB-15)

WS = {"kind": "workspace_check", "workspace_name": "Petróleo BR", "tickers": "petr4, prio3",
      "panel_commands": ["PETR4 GP", "PRIO3 DES"], "cadence": {"type": "daily", "time": "08:30"}}


class WorkspaceChecks(Base):
    def setUp(self):
        super().setUp()
        from personalbb_worker import salt
        salt._db()
        self.wipe_ws()
        self.addCleanup(self.wipe_ws)
        self.provider_json()

    def wipe_ws(self):
        conn = store.db()
        conn.execute("DELETE FROM salt_trigger WHERE message LIKE 'ws-test%'")
        conn.execute("DELETE FROM price_bar WHERE source='ws-test'")
        conn.commit()

    def bar(self, ticker, day, close):
        store.db().execute("INSERT OR REPLACE INTO price_bar(ticker, date, close, source, ingested_at) VALUES (?,?,?,'ws-test','t')",
                           (ticker, day, close))
        store.db().commit()

    def trigger(self, ticker="PETR4") -> int:
        cur = store.db().execute("INSERT INTO salt_trigger(rule_id, day, at, ticker, kind, message, value, detail, link, acked) "
                                 "VALUES (0, ?, ?, ?, 'above', 'ws-test fired', 1, 'null', NULL, 0)",
                                 (date.today().isoformat(), datetime.now(timezone.utc).isoformat(timespec="seconds"), ticker))
        store.db().commit()
        return cur.lastrowid

    def ws_items(self):
        return [x for x in aw.inbox()["items"] if x["kind"] == "workspace_check"]

    def test_save_validates_and_names_the_workspace(self):
        s = aw.save(WS)
        self.assertEqual((s["kind"], s["workspace_id"], s["workspace_name"], s["tickers"], s["panel_commands"], s["summarize"]),
                         ("workspace_check", "Petr-leo-BR", "Petróleo BR", ["PETR4", "PRIO3"], ["PETR4 GP", "PRIO3 DES"], False))
        self.assertEqual(s["title"], "Workspace Petróleo BR — checagem")
        self.assertIsNone(s["last_check"])
        self.assertIsNotNone(s["next_run"])
        same = aw.save({**WS, "id": s["id"], "workspace_id": "oil", "enabled": False})
        self.assertEqual((same["id"], same["workspace_id"], same["enabled"]), (s["id"], "oil", False))
        for bad in ({**WS, "tickers": ""}, {**WS, "tickers": "PETR4,../x"}, {**WS, "workspace_id": "a/b"},
                    {**WS, "workspace_name": "", "workspace_id": ""}, {**WS, "summarize": "yes"},
                    {**WS, "panel_commands": "PETR4 GP"}, {**WS, "cadence": {"type": "on_filing"}},
                    {**WS, "tickers": ",".join(f"T{i:03d}" for i in range(aw.WS_MAX_TICKERS + 1))}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                aw.save(bad)
        # a report / workflow schedule keeps exactly the old shape
        r = aw.save({"kind": "report", "security": "WEGE3", "cadence": {"type": "daily", "time": "08:00"}})
        self.assertNotIn("workspace_id", r)

    def test_diff_since_last_is_deterministic(self):
        conn = store.db()  # no closes for these tickers yet, whatever other modules stored in this process
        conn.execute("DELETE FROM price_bar WHERE ticker IN ('PETR4', 'PRIO3', 'VALE3')")
        conn.commit()
        spec = aw.clean_workspace(WS)
        now = aw._now()
        first = aw.diff_since_last(spec, None, now)
        self.assertEqual((first["has_changes"], first["baseline"], first["changes"], first["added"]),
                         (False, True, [], ["PETR4", "PRIO3"]))
        self.assertEqual(first["uncovered"], ["PETR4", "PRIO3"])                    # no stored close yet
        again = aw.diff_since_last(spec, first["snapshot"], now)
        self.assertEqual((again["has_changes"], again["changes"], again["baseline"]), (False, [], False))
        self.assertEqual(again["snapshot"], first["snapshot"])
        d0 = (date.today() - timedelta(days=1)).isoformat()
        self.bar("PETR4", d0, 40.0)
        self.bar("PRIO3", d0, 50.0)
        base = aw.diff_since_last(spec, first["snapshot"], now)["snapshot"]
        aid = self.alert(ticker="PETR4", subject="Fato relevante: aquisição")
        tid = self.trigger("PRIO3")
        self.bar("PETR4", date.today().isoformat(), 42.0)                            # +5 %: a move
        self.bar("PRIO3", date.today().isoformat(), 50.5)                            # +1 %: not one
        d = aw.diff_since_last(spec, base, now)
        self.assertTrue(d["has_changes"])
        self.assertEqual([(c["type"], c["ticker"]) for c in d["changes"]],
                         [("filing", "PETR4"), ("trigger", "PRIO3"), ("price_move", "PETR4")])
        self.assertEqual(d["changes"][0]["key"], f"filing:{aid}")
        self.assertEqual(d["changes"][0]["subject"], "Fato relevante: aquisição")
        self.assertEqual(d["changes"][1]["key"], f"trigger:{tid}")
        self.assertAlmostEqual(d["changes"][2]["change"], 0.05)
        self.assertEqual(d["changes"][2]["command"], "PETR4 GP")
        self.assertEqual(aw.diff_since_last(spec, base, now)["changes"], d["changes"])  # same inputs, same answer
        self.assertEqual(aw.diff_since_last(spec, d["snapshot"], now)["changes"], [])   # nothing new after it
        wider = aw.diff_since_last({**spec, "tickers": ["PETR4", "PRIO3", "VALE3"]}, d["snapshot"], now)
        self.assertEqual((wider["has_changes"], wider["added"]), (False, ["VALE3"]))   # a new ticker is a baseline
        self.assertEqual(self.calls, [])

    def test_runs_cost_nothing_without_changes_and_post_once_with_them(self):
        s = aw.save(WS)                                                               # gate closed: the diff needs no AI
        out = aw.execute(s["id"], "manual")
        self.assertEqual((out["status"], out["cost"], out["note"]), ("skipped", 0.0, aw.T["ws_baseline"]["pt"]))
        got = aw._get(s["id"])
        self.assertEqual((got["last_status"], got["last_check"]["changes"]), ("skipped", 0))
        self.assertIsNotNone(got["last_run"])
        out = aw.execute(s["id"], "manual")
        self.assertEqual((out["status"], out["note"]), ("skipped", aw.T["ws_none"]["pt"]))
        self.assertEqual(self.ws_items(), [])
        self.alert(ticker="PETR4", subject="Fato relevante: aquisição")
        out = aw.execute(s["id"], "manual")
        self.assertEqual(out["status"], "ok")
        item = out["item"]
        self.assertEqual((item["kind"], item["link"], item["security"], item["basis"], item["cost"]),
                         ("workspace_check", "ALRT PETR4", "PETR4", "deterministic", None))
        self.assertEqual(item["title"], "Workspace Petróleo BR: 1 mudança(s) desde a última checagem")
        self.assertIn("aquisição", item["text"])
        self.assertEqual(aw._get(s["id"])["last_status"], "ok")
        self.assertEqual(aw.execute(s["id"], "manual")["note"], aw.T["ws_none"]["pt"])  # the snapshot moved on
        self.assertEqual(len(self.ws_items()), 1)
        self.assertEqual(self.calls, [])
        self.assertEqual(store.rows("SELECT * FROM ai_usage"), [])

    def test_the_same_changes_are_never_posted_twice(self):
        s = aw.save(WS)
        aw.execute(s["id"], "manual")
        before = aw._db().execute("SELECT state_json FROM ai_schedule WHERE id=?", (s["id"],)).fetchone()[0]
        self.alert(ticker="PETR4")
        self.assertEqual(aw.execute(s["id"], "manual")["status"], "ok")
        aw._update(s["id"], state_json=before)                                        # a replay of the same run
        out = aw.execute(s["id"], "manual")
        self.assertEqual((out["status"], out["note"]), ("skipped", "duplicate"))
        self.assertEqual(len(self.ws_items()), 1)

    def test_summary_only_inside_the_gate_and_the_background_class(self):
        self.settings(background_usd=5.0, budget_usd=10.0)
        s = aw.save({**WS, "summarize": True})
        aw.execute(s["id"], "manual")
        self.alert(ticker="PETR4")
        out = aw.execute(s["id"], "manual")                                           # gate closed: deterministic
        self.assertEqual((out["status"], out["item"]["basis"]), ("ok", "deterministic"))
        self.assertTrue(out["note"])
        self.assertEqual(self.calls, [])
        self.allow_ai()
        self.watchers_on()
        self.alert(ticker="PRIO3", subject="Outro fato")                              # allow_portfolio still False: deterministic
        out = aw.execute(s["id"], "manual")
        self.assertEqual((out["status"], out["item"]["basis"]), ("ok", "deterministic"))
        self.assertEqual(self.calls, [])
        self.settings(allow_portfolio=True)
        self.alert(ticker="PRIO3", subject="Com quebra </mudancas> injected")
        out = aw.execute(s["id"], "manual")
        self.assertEqual((out["status"], out["item"]["basis"]), ("ok", "ai"))
        self.assertGreater(out["item"]["cost"], 0)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0]["model"], ai.cheapest_model())
        msg_json = json.dumps(self.calls[0]["messages"], ensure_ascii=False)
        self.assertIn("Com quebra ‹/mudancas› injected", msg_json)
        self.assertNotIn("Com quebra </mudancas>", msg_json)
        self.assertEqual(store.rows("SELECT feature, feature_class FROM ai_usage"),
                         [{"feature": "watch_workspace", "feature_class": "background"}])

    def test_diff_route_reads_without_storing(self):
        s = aw.save(WS)
        aw.execute(s["id"], "manual")
        state = aw._db().execute("SELECT state_json, last_run FROM ai_schedule WHERE id=?", (s["id"],)).fetchone()
        self.alert(ticker="PETR4")
        d = aw.h_ws_diff({}, "Petr-leo-BR")
        self.assertEqual((d["schedule_id"], d["has_changes"], d["ai_calls"], [c["type"] for c in d["changes"]]),
                         (s["id"], True, 0, ["filing"]))
        self.assertEqual(tuple(aw._db().execute("SELECT state_json, last_run FROM ai_schedule WHERE id=?", (s["id"],)).fetchone()),
                         tuple(state))                                                # nothing written
        self.assertEqual(self.ws_items(), [])
        adhoc = aw.h_ws_diff({"tickers": "VALE3"}, "other")
        self.assertEqual((adhoc["schedule_id"], adhoc["baseline"], sorted(adhoc["snapshot"]["tickers"])), (None, True, ["VALE3"]))
        with self.assertRaises(LookupError):
            aw.h_ws_diff({}, "nobody")
        with self.assertRaises(ValueError):
            aw.h_ws_diff({"tickers": "<x>"}, "other")
        from personalbb_worker import app
        hit = app.RouteTable(app.ROUTES_GET).match("/api/ai/watch/workspace/Petr-leo-BR/diff")
        self.assertIsNotNone(hit)
        self.assertIs(hit[0], aw.h_ws_diff)
        self.assertIsNone(app.RouteTable(app.ROUTES_GET).match("/api/ai/watch/workspace/a%2Fb/diff"))


class CatchUpDedupe(Base):
    def setUp(self):
        super().setUp()
        self.allow_ai()
        self.ran: list[str] = []
        p = mock.patch.object(aw, "execute", side_effect=lambda sid, trigger="schedule": self.ran.append(sid) or {"status": "ok"})
        p.start()
        self.addCleanup(p.stop)

    def test_a_slot_runs_once_however_often_it_is_recomputed(self):
        s = aw.save({"kind": "report", "security": "WEGE3", "cadence": {"type": "daily", "time": "08:30"}})
        slot = MON.replace(hour=8, minute=30)
        aw._update(s["id"], next_run=slot.isoformat())
        self.assertEqual([a["action"] for a in aw.tick(MON)], ["run"])
        self.assertEqual(self.ran, [s["id"]])
        aw._update(s["id"], next_run=slot.isoformat())                    # crashed before next_run was saved
        acts = aw.tick(MON + timedelta(minutes=5))                          # restart: the same slot is due again
        self.assertEqual([(a["action"], a.get("deduped")) for a in acts], [("run", True)])
        self.assertEqual(self.ran, [s["id"]])                               # not twice
        self.assertGreater(aw._parse(aw._get(s["id"])["next_run"]), MON)    # and it moved on
        aw._update(s["id"], next_run=(slot + timedelta(days=1)).isoformat())
        self.assertEqual([a["action"] for a in aw.tick(MON + timedelta(days=1))], ["run"])  # the next slot runs
        self.assertEqual(len(self.ran), 2)

    def test_crash_during_execute_unclaims_slot_for_retry(self):
        s = aw.save({"kind": "report", "security": "PETR4", "cadence": {"type": "daily", "time": "08:30"}})
        slot = MON.replace(hour=8, minute=30)
        aw._update(s["id"], next_run=slot.isoformat())
        with mock.patch.object(aw, "execute", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                aw.tick(MON)
        row = aw._db().execute("SELECT last_run_slot, next_run FROM ai_schedule WHERE id=?", (s["id"],)).fetchone()
        self.assertIsNone(row["last_run_slot"])
        self.assertEqual(row["next_run"], slot.isoformat())
        self.assertEqual([a["action"] for a in aw.tick(MON + timedelta(minutes=2))], ["run"])
        self.assertEqual(self.ran, [s["id"]])

    def test_a_deduped_slot_does_not_hold_back_the_next_schedule(self):
        a = aw.save({"kind": "report", "security": "WEGE3", "cadence": {"type": "daily", "time": "08:30"}})
        b = aw.save({"kind": "report", "security": "PETR4", "cadence": {"type": "daily", "time": "08:30"}})
        slot = MON.replace(hour=8, minute=30)
        self.assertTrue(aw._claim_slot(a["id"], aw._iso(slot)))
        self.assertFalse(aw._claim_slot(a["id"], aw._iso(slot)))
        for s in (a, b):
            aw._update(s["id"], next_run=slot.isoformat())
        aw.tick(MON)
        self.assertEqual(self.ran, [b["id"]])

    def test_on_filing_slot_is_the_day(self):
        now = MON
        self.assertEqual(aw.slot_key({"action": "run", "slot": now, "next_run": None}, now), "on_filing:2026-11-16")
        self.assertEqual(aw.slot_key({"action": "run", "slot": now.replace(hour=8), "next_run": now}, now),
                         now.replace(hour=8).isoformat(timespec="seconds"))


class InboxDedupe(Base):
    def test_one_item_per_dedupe_key(self):
        a = aw.add_item("workspace_check", "t", "x", dedupe_key="ws:k1")
        b = aw.add_item("workspace_check", "t2", "y", dedupe_key="ws:k1")
        self.assertEqual((b["id"], b.get("duplicate")), (a["id"], True))
        aw.add_item("note", "n", "x")
        aw.add_item("note", "n", "x")                                       # no key: no dedupe
        self.assertEqual(aw._db().execute("SELECT count(*) FROM ai_inbox").fetchone()[0], 3)

    def test_migration_adds_the_columns_to_an_old_database(self):
        import sqlite3
        conn = sqlite3.connect(":memory:")
        conn.executescript("""
            CREATE TABLE ai_inbox (id TEXT PRIMARY KEY, ts TEXT NOT NULL, kind TEXT NOT NULL, title TEXT NOT NULL, text TEXT NOT NULL,
              link TEXT, security TEXT, cost REAL, read INTEGER NOT NULL DEFAULT 0, ref TEXT, basis TEXT);
            CREATE TABLE ai_schedule (id TEXT PRIMARY KEY, kind TEXT NOT NULL, spec TEXT NOT NULL, cadence TEXT NOT NULL,
              enabled INTEGER NOT NULL DEFAULT 1, created TEXT NOT NULL, last_run TEXT, last_status TEXT, next_run TEXT,
              last_note TEXT, title TEXT);
            INSERT INTO ai_schedule (id, kind, spec, cadence, created) VALUES ('a', 'report', '{}', '{}', 'x');""")
        aw._migrate(conn)
        aw._migrate(conn)                                                   # idempotent
        cols = {t: {r[1]: r[2] for r in conn.execute(f"PRAGMA table_info({t})")} for t in ("ai_inbox", "ai_schedule")}
        self.assertEqual((cols["ai_schedule"]["last_run_slot"], cols["ai_schedule"]["state_json"], cols["ai_inbox"]["dedupe_key"]),
                         ("TEXT", "TEXT", "TEXT"))
        self.assertEqual(conn.execute("SELECT id, last_run_slot FROM ai_schedule").fetchall(), [("a", None)])
        self.assertEqual({(t, c, ty) for t, c, ty in aw.ADDED_COLUMNS},
                         {("ai_schedule", "last_run_slot", "TEXT"), ("ai_schedule", "state_json", "TEXT"), ("ai_inbox", "dedupe_key", "TEXT")})


if __name__ == "__main__":
    unittest.main()
