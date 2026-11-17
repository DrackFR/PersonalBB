"""HERMES: the daily KRNS brief in the inbox (hermes.py). No network, no model: the strip and h_brief are stubbed."""

import _isolation  # noqa: F401  (throwaway state dir before importing the worker)

import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from personalbb_worker import aiwatch, hermes as H, store

TZ = timezone(timedelta(hours=-3))


def tile(tid, value, unit, group="logistics", note=None, error=None, label=None, chg=None, chg_unit="", stale=False):
    return {"id": tid, "group": group, "label": label or [tid, tid], "value": value, "unit": unit, "chg": chg, "chg_unit": chg_unit,
            "dir": None, "note": note, "asof": "2026-11-16", "stale": stale, "error": error, "spark": [1, 2, 3]}


PREV = [tile("tone:FED", 0.10, "tone", "policy", note="neutral", label=["Fed", "Fed"]),
        tile("calls:CHN", 1000, "calls/d", label=["Portos China", "China ports"]),
        tile("ust2y", 4.00, "%", "macro", label=["Treasury 2A", "UST 2Y"]),
        tile("wti", 70.0, "US$", "macro"),
        tile("jobs", 150, "k/m", "macro"),
        tile("cycle", 10, "", "macro", note="/20")]
CUR = [tile("tone:FED", 0.30, "tone", "policy", note="hawkish", label=["Fed", "Fed"]),
       tile("calls:CHN", 1100, "calls/d", label=["Portos China", "China ports"]),     # +10 % > 3 %
       tile("ust2y", 4.02, "%", "macro", label=["Treasury 2A", "UST 2Y"]),              # 2 bp < 5 bp: flat
       tile("wti", None, "US$", "macro", error="HTTP 503"),                             # gone
       tile("jobs", 100, "k/m", "macro"),                                               # −50 k: down
       tile("cycle", 10, "", "macro", note="/20"),                                      # flat
       tile("choke:x", 50, "transits/d")]                                               # new


def reset():
    conn = H._db()
    conn.execute("DELETE FROM hermes_brief")
    aiwatch._db().execute("DELETE FROM ai_inbox")
    conn.commit()
    for k in (H.SETTINGS_KEY, H.STATE_KEY):
        store.db().execute("DELETE FROM kv WHERE k=?", (k,))
    store.db().commit()


class Kernels(unittest.TestCase):
    def test_move_scores(self):
        s = H.move_scores([1.0, None, 100.0, 4.0], [1.2, 3.0, 101.0, 4.02], [0.05, 0, 0, 0.05], [0, 0, 0.03, 0])
        self.assertAlmostEqual(s[0], 4.0)
        self.assertIsNone(s[1])
        self.assertEqual(s[2], 0.0)            # 1 % inside a 3 % band
        self.assertEqual(s[3], 0.0)            # 2 bp inside 5 bp

    def test_rank(self):
        self.assertEqual(H.rank_moves([0.0, -3.0, None, 2.0, 3.0]), [1, 4, 3])

    def test_is_due(self):
        self.assertFalse(H.is_due(False, 8, 9, False, 0, None))
        self.assertFalse(H.is_due(True, 8, 7, False, 0, None))
        self.assertTrue(H.is_due(True, 8, 8, False, 0, None))
        self.assertFalse(H.is_due(True, 8, 9, True, 0, None))
        self.assertFalse(H.is_due(True, 8, 9, False, 1, 10))
        self.assertTrue(H.is_due(True, 8, 9, False, 1, 31))
        self.assertFalse(H.is_due(True, 8, 9, False, H.MAX_ATTEMPTS, 999))


class Compare(unittest.TestCase):
    def test_kinds_and_order(self):
        ch = H.compare(PREV, CUR)
        kinds = {c["id"]: c["kind"] for c in ch}
        self.assertEqual(kinds, {"tone:FED": "stance", "calls:CHN": "up", "ust2y": "flat", "wti": "gone", "jobs": "down",
                                 "cycle": "flat", "choke:x": "new"})
        self.assertEqual(ch[0]["id"], "tone:FED")
        # calls +10 % → score 0.1/0.03 = 3.3; jobs −50/20 = −2.5: calls first
        self.assertEqual([c["id"] for c in ch[1:3]], ["calls:CHN", "jobs"])
        calls = next(c for c in ch if c["id"] == "calls:CHN")
        self.assertEqual(calls["pct"], 10.0)

    def test_pure(self):
        a, b = json.dumps(PREV), json.dumps(CUR)
        H.compare(PREV, CUR)
        self.assertEqual((json.dumps(PREV), json.dumps(CUR)), (a, b))

    def test_no_previous_and_errors(self):
        ch = H.compare([], [tile("a", 1.0, "tone", error="x"), tile("b", None, "tone")])
        self.assertEqual([c["kind"] for c in ch], ["missing", "missing"])


class Digest(unittest.TestCase):
    def test_sentences_pt(self):
        d = H.digest(H.compare(PREV, CUR), "2026-11-16", "pt")
        self.assertIn("4 de 6 sinais mudaram desde 16/11/2026", d["headline"])
        texts = [p["text"] for p in d["points"]]
        self.assertIn("Fed: postura mudou de neutral para hawkish (tom +0,10 → +0,30)", texts)
        self.assertIn("Portos China: subiu de 1.000 calls/d para 1.100 calls/d (+10,0%)", texts)
        self.assertTrue(any(w.startswith("Sem dado hoje: wti") for w in d["watch"]))
        self.assertEqual(next(p for p in d["points"] if p["signal"] == "jobs")["direction"], "down")

    def test_nothing_moved_en(self):
        d = H.digest(H.compare(PREV, PREV), "2026-11-16", "en")
        self.assertTrue(d["headline"].startswith("Nothing moved beyond the noise since 2026-11-16"))
        self.assertTrue(all(p["direction"] == "neutral" for p in d["points"]))

    def test_first_delivery(self):
        d = H.digest(H.compare([], [tile("wti", 70.5, "US$", chg=-2.3, chg_unit="% 1M")]), None, "en")
        self.assertIn("first delivery", d["headline"])
        self.assertEqual(d["points"][0]["text"], "wti: 70.50 US$ (-2.3 over % 1M)")

    def test_bp(self):
        ch = H.compare([tile("u", 4.0, "%")], [tile("u", 4.2, "%")])
        self.assertIn("(+20 bp)", H.sentence(ch[0], "en"))


class Settings(unittest.TestCase):
    def setUp(self):
        reset()

    def test_defaults_and_validation(self):
        self.assertEqual(H.settings(), {"enabled": False, "hour": 8, "lang": "pt", "content": "digest"})
        for bad in ({"hour": 24}, {"hour": True}, {"lang": "es"}, {"content": "x"}, {"enabled": 1}):
            with self.assertRaises(ValueError):
                H.h_settings(bad)
        with mock.patch.object(aiwatch, "allowance", return_value={"cap_usd": 0.5, "spent_today": 0, "reserved_now": 0}):
            out = H.h_settings({"enabled": True, "hour": 7, "content": "ai", "lang": "en"})
        self.assertEqual(out["settings"], {"enabled": True, "hour": 7, "lang": "en", "content": "ai"})


NOW = datetime(2026, 11, 17, 9, 0, tzinfo=TZ)


class Deliver(unittest.TestCase):
    def setUp(self):
        reset()

    def seed_previous(self):
        H._save({"day": "2026-11-16", "lang": "pt", "content": "digest", "trigger": "schedule", "ts": "2026-11-16T12:00:00+00:00",
                 "headline": "x", "points": [], "watch": [], "since": None, "tiles": H._snap(PREV), "inbox_id": None, "cost": None, "model": None})

    def test_digest_delivery_writes_inbox_and_history(self):
        self.seed_previous()
        with mock.patch.object(H.krnsx, "h_signals", return_value={"tiles": CUR}), mock.patch.object(H.krnsx, "h_brief") as hb:
            r = H.deliver("manual", now=NOW)
        hb.assert_not_called()
        self.assertEqual(r["status"], "delivered")
        self.assertEqual(r["brief"]["since"], "2026-11-16")
        item = aiwatch.inbox({})["items"][0]
        self.assertEqual(item["link"], "KRNS")
        self.assertEqual(item["kind"], H.inbox_kind())
        self.assertTrue(item["title"].startswith("Hermes · 4 de 6 sinais mudaram"))
        self.assertIn("• Portos China: subiu", item["text"])
        self.assertEqual(item["basis"], "digest")
        self.assertIsNone(item["cost"])
        hist = H.history()
        self.assertEqual(len(hist), 2)
        self.assertEqual(hist[0]["inbox_id"], item["id"])
        self.assertNotIn("tiles", hist[0])
        self.assertEqual(H.previous("2026-11-18")["tiles"][0]["id"], "tone:FED")

    def test_strip_failure(self):
        with mock.patch.object(H.krnsx, "h_signals", side_effect=ValueError("down")):
            r = H.deliver("schedule", now=NOW)
        self.assertEqual(r["status"], "failed")
        self.assertEqual(aiwatch.inbox({})["items"], [])
        self.assertEqual(json.loads(store.kv_get(H.STATE_KEY))["attempts"], 1)

    def test_ai_click_disabled(self):
        H.h_settings({"content": "ai"})
        with mock.patch.object(H.krnsx, "h_signals", return_value={"tiles": CUR}), \
                mock.patch.object(H.krnsx, "h_brief", return_value={"disabled": "sem chave"}):
            r = H.deliver("manual", now=NOW)
        self.assertEqual(r, {"status": "skipped", "note": "sem chave"})
        self.assertEqual(aiwatch.inbox({})["items"], [])
        self.assertEqual(H.history(), [])

    def test_ai_click_delivers(self):
        H.h_settings({"content": "ai", "lang": "en"})
        brief = {"date": "2026-11-17", "lang": "en", "headline": "Fed turns hawkish", "points": [{"signal": "Fed", "text": "Tone at +0.30.", "direction": "down"}],
                 "watch": ["CPI"], "model": "claude-haiku-5-5", "cost": 0.004, "cached": False}
        with mock.patch.object(H.krnsx, "h_signals", return_value={"tiles": CUR}), mock.patch.object(H.krnsx, "h_brief", return_value=brief) as hb:
            r = H.deliver("manual", now=NOW)
        self.assertEqual(hb.call_args[0][0], {"lang": "en"})          # a click: interactive class
        self.assertEqual(r["status"], "delivered")
        item = aiwatch.inbox({})["items"][0]
        self.assertEqual(item["title"], "Hermes · Fed turns hawkish")
        self.assertIn("• Fed: Tone at +0.30.", item["text"])
        self.assertIn("Watch: CPI", item["text"])
        self.assertEqual((item["cost"], item["basis"]), (0.004, "ai"))

    def test_ai_scheduled_respects_background_gate(self):
        H.h_settings({"content": "ai", "enabled": True})
        with mock.patch.object(H.aiwatch, "auto_off", return_value=None), mock.patch.object(H.aiwatch, "gate", return_value="background AI is off"), \
                mock.patch.object(H.krnsx, "h_signals") as sig, mock.patch.object(H.krnsx, "h_brief") as hb:
            r = H.deliver("schedule", now=NOW)
        self.assertEqual(r, {"status": "skipped", "note": "background AI is off"})
        sig.assert_not_called()
        hb.assert_not_called()
        self.assertEqual(aiwatch.inbox({})["items"], [])

    def test_ai_scheduled_allowance_and_class(self):
        H.h_settings({"content": "ai", "enabled": True})
        common = [mock.patch.object(H.aiwatch, "auto_off", return_value=None), mock.patch.object(H.aiwatch, "gate", return_value=None),
                  mock.patch.object(H, "ai_ready", return_value=None),
                  mock.patch.object(H.aiwatch, "allowance", return_value={"cap_usd": 0.5, "spent_today": 0.49, "reserved_now": 0.0})]
        for p in common:
            p.start()
        try:
            with mock.patch.object(H.aiwatch, "_allowance_left", return_value=0.01), mock.patch.object(H.krnsx, "h_brief") as hb:
                r = H.deliver("schedule", now=NOW)
            self.assertEqual(r["status"], "skipped")
            self.assertIn("allowance", r["note"])
            hb.assert_not_called()
            brief = {"headline": "H", "points": [], "watch": [], "model": "m", "cost": 0.003, "cached": True}
            with mock.patch.object(H.aiwatch, "_allowance_left", return_value=0.4), \
                    mock.patch.object(H.krnsx, "h_signals", return_value={"tiles": CUR}), mock.patch.object(H.krnsx, "h_brief", return_value=brief) as hb:
                r = H.deliver("schedule", now=NOW)
            self.assertEqual(hb.call_args[0][0], {"lang": "pt", "feature_class": "background"})
            self.assertEqual(r["status"], "delivered")
            self.assertIsNone(r["brief"]["cost"])                    # a cached brief costs nothing new
        finally:
            for p in common:
                p.stop()

    def test_busy(self):
        H._run_lock.acquire()
        try:
            with self.assertRaises(H.Busy):
                H.deliver("manual", now=NOW)
        finally:
            H._run_lock.release()


class Tick(unittest.TestCase):
    def setUp(self):
        reset()

    def test_tick_once_a_day(self):
        with mock.patch.object(H.krnsx, "h_signals", return_value={"tiles": CUR}):
            self.assertIsNone(H.tick(NOW))                                  # off by default
            H.h_settings({"enabled": True, "hour": 10})
            self.assertIsNone(H.tick(NOW))                                  # before the hour
            H.h_settings({"hour": 9})
            self.assertEqual(H.tick(NOW)["status"], "delivered")
            self.assertIsNone(H.tick(NOW + timedelta(hours=1)))             # done today
        self.assertEqual(len(aiwatch.inbox({})["items"]), 1)

    def test_tick_retries_spaced(self):
        H.h_settings({"enabled": True, "hour": 9})
        def state(minutes_ago, attempts):
            store.kv_set(H.STATE_KEY, json.dumps({"day": "2026-11-17", "attempts": attempts, "trigger": "schedule", "status": "failed",
                                                  "last_at": (NOW - timedelta(minutes=minutes_ago)).isoformat()}))
        with mock.patch.object(H.krnsx, "h_signals", side_effect=ValueError("down")) as sig:
            self.assertEqual(H.tick(NOW)["status"], "failed")
            self.assertEqual(json.loads(store.kv_get(H.STATE_KEY))["attempts"], 1)
            state(10, 1)
            self.assertIsNone(H.tick(NOW))                                  # too soon
            state(40, 1)
            self.assertEqual(H.tick(NOW)["status"], "failed")
            self.assertEqual(json.loads(store.kv_get(H.STATE_KEY))["attempts"], 2)
            state(40, H.MAX_ATTEMPTS)
            self.assertIsNone(H.tick(NOW))                                  # gave up for today
            self.assertEqual(sig.call_count, 2)

    def test_get_reads_only(self):
        with mock.patch.object(H.krnsx, "h_signals") as sig, mock.patch.object(H.krnsx, "h_brief") as hb:
            d = H.h_get({})
        sig.assert_not_called()
        hb.assert_not_called()
        self.assertEqual(d["history"], [])
        self.assertIsNone(d["today"])
        self.assertIsNone(d["status"]["next_at"])


class Routes(unittest.TestCase):
    def test_routes(self):
        self.assertEqual([r for r, _ in H.ROUTES_GET], [r"^/api/hermes$"])
        self.assertEqual([r for r, _ in H.ROUTES_POST], [r"^/api/hermes/settings$", r"^/api/hermes/run$"])


if __name__ == "__main__":
    unittest.main()
