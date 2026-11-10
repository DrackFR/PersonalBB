"""SALT alerts: crossings need the other side, one trigger per rule per day unless re-armed, news keywords (offline)."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import unittest
from datetime import date, datetime, timedelta, timezone

from personalbb_worker import newsfeed, salt, store

NOW = datetime(2026, 10, 28, 15, 0, tzinfo=timezone.utc)  # 12:00 in Brasília
TODAY = "2026-10-28"


class Prices:
    """prices_fn stand-in: 60 sessions ending today; tweak .last / .prev / .vol between checks."""

    def __init__(self, prev=9.5, last=9.8, vol=1_000_000, end=TODAY):
        self.prev, self.last, self.vol, self.end = prev, last, vol, end

    def __call__(self, ticker):
        end = date.fromisoformat(self.end)
        bars = [{"date": (end - timedelta(days=60 - i)).isoformat(), "close": 9.0 + (i % 5) * 0.1, "volume": 1_000_000}
                for i in range(58)]
        bars.append({"date": (end - timedelta(days=1)).isoformat(), "close": self.prev, "volume": 1_000_000})
        bars.append({"date": self.end, "close": self.last, "volume": self.vol})
        return {"security": {"ticker": ticker}, "bars": bars, "sources": ["test"]}


def triggers(rule_id=None):
    if rule_id is None:
        return store.rows("SELECT * FROM salt_trigger ORDER BY id")
    return store.rows("SELECT * FROM salt_trigger WHERE rule_id=? ORDER BY id", (rule_id,))


def create(**rule):
    return salt.rules_op({"op": "create", "rule": rule})["rule"]


class SaltTest(unittest.TestCase):
    def setUp(self):
        conn = salt._db()
        newsfeed._db()
        conn.execute("DELETE FROM salt_rule")
        conn.execute("DELETE FROM salt_trigger")
        conn.execute("DELETE FROM news_item WHERE key LIKE 'salttest:%'")
        # items "collected" in the future (left by another test) would move the news cursor past ours
        conn.execute("DELETE FROM news_item WHERE collected_at > ?", ((datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat(),))
        conn.commit()

    def test_cross_above_triggers_once_per_day_and_rearm(self):
        p = Prices(prev=9.5, last=9.8)
        r = create(kind="above", ticker="petr4", value=10)
        self.assertEqual(r["ticker"], "PETR4")
        salt.check(NOW, p)
        self.assertEqual(triggers(), [])                       # below the level: nothing
        p.last = 10.2
        salt.check(NOW + timedelta(minutes=1), p)
        self.assertEqual(len(triggers()), 1)                   # crossed up: one trigger
        self.assertIn("cruzou acima", triggers()[0]["message"])
        p.last = 10.5
        salt.check(NOW + timedelta(minutes=2), p)
        p.last = 9.9
        salt.check(NOW + timedelta(minutes=3), p)
        p.last = 10.3                                          # crosses again the same day…
        salt.check(NOW + timedelta(minutes=4), p)
        self.assertEqual(len(triggers()), 1)                   # …but a rule fires once per day
        salt.rules_op({"op": "rearm", "id": r["id"]})
        salt.check(NOW + timedelta(minutes=5), p)              # re-armed, but no new crossing yet
        self.assertEqual(len(triggers()), 1)
        p.last = 9.7
        salt.check(NOW + timedelta(minutes=6), p)
        p.last = 10.4
        salt.check(NOW + timedelta(minutes=7), p)
        self.assertEqual(len(triggers()), 2)                   # re-armed: fires again
        p.last = 9.6
        salt.check(NOW + timedelta(minutes=8), p)
        p.last = 10.1
        salt.check(NOW + timedelta(minutes=9), p)
        self.assertEqual(len(triggers()), 2)                   # re-arm is used up by the trigger
        p.last, p.end = 9.0, "2026-10-29"
        salt.check(NOW + timedelta(days=1), p)
        p.last = 10.6
        salt.check(NOW + timedelta(days=1, minutes=1), p)
        self.assertEqual([t["day"] for t in triggers()], [TODAY, TODAY, "2026-10-29"])  # next day: fires again

    def test_no_trigger_when_already_beyond_the_level(self):
        create(kind="above", ticker="VALE3", value=10)
        salt.check(NOW, Prices(prev=10.5, last=11))          # already above at creation: not a cross
        salt.check(NOW + timedelta(minutes=1), Prices(prev=10.5, last=11.2))
        self.assertEqual(triggers(), [])
        create(kind="below", ticker="ITUB4", value=10)
        salt.check(NOW, Prices(prev=10.5, last=9.5))         # first check: today's bar crossed under the level
        self.assertEqual(len(triggers()), 1)
        self.assertEqual(triggers()[0]["kind"], "below")

    def test_stale_bar_does_not_fire_on_first_check(self):
        create(kind="above", ticker="BBAS3", value=10)
        salt.check(NOW, Prices(prev=9.5, last=10.5, end="2026-10-24"))  # last session was days ago
        self.assertEqual(triggers(), [])

    def test_day_move_volume_and_52w(self):
        up = create(kind="move", ticker="MGLU3", value=3, dir="up")
        down = create(kind="move", ticker="MGLU3", value=3, dir="down")
        vol = create(kind="volume", ticker="MGLU3", value=2.5)
        high = create(kind="high52", ticker="MGLU3", value=0)
        low = create(kind="low52", ticker="MGLU3", value=5, dir="beyond")
        p = Prices(prev=10.0, last=10.5, vol=3_000_000)      # +5% on 3x volume, new 52-week closing high
        salt.check(NOW, p)
        salt.check(NOW + timedelta(minutes=1), p)
        fired = {t["rule_id"] for t in triggers()}
        self.assertEqual(fired, {up["id"], vol["id"], high["id"], low["id"]})
        self.assertEqual(len(triggers()), 4)                   # second check the same day added nothing
        t = next(x for x in triggers() if x["rule_id"] == vol["id"])
        self.assertAlmostEqual(t["value"], 3.0)
        self.assertNotIn(down["id"], fired)
        # yesterday's bar as the last one: day-move and volume rules stay quiet
        salt._db().execute("DELETE FROM salt_trigger")
        salt._db().execute("UPDATE salt_rule SET fired_day=NULL")
        salt._db().commit()
        salt.check(NOW, Prices(prev=10.0, last=10.5, vol=3_000_000, end="2026-10-27"))
        self.assertEqual({t["rule_id"] for t in triggers()}, {high["id"], low["id"]})

    def test_news_keywords_and_ticker(self):
        r = create(kind="news", words="Petrobras, pré-sal")
        tk = create(kind="news", ticker="VALE3")
        both = create(kind="news", words="dividendos", ticker="ITUB4")
        later = (datetime.now(timezone.utc) + timedelta(seconds=5)).isoformat(timespec="seconds")

        def item(key, title, tickers=(), at=later):
            store.db().execute("INSERT INTO news_item(key, source, category, title, url, summary, published_at, collected_at, topics, tickers) "
                               "VALUES (?,?,?,?,?,?,?,?,?,?)", (f"salttest:{key}", "infomoney", None, title, f"https://x/{key}", None, at, at,
                                                                "[]", json.dumps(list(tickers))))
            store.db().commit()

        item("old", "Petrobras antes da regra", at="2020-01-01T00:00:00+00:00")
        item("a", "Leilão do PRÉ-SAL atrai petroleiras")
        item("b", "Vale anuncia recompra", tickers=["VALE3"])
        item("c", "Itaú eleva dividendos")                         # keyword without the ticker tag
        item("d", "Petrobrasil não é Petrobras?")                  # whole word: 'petrobras' matches the second one
        salt.check(NOW)
        by = {t["rule_id"]: t for t in triggers()}
        self.assertEqual(set(by), {r["id"], tk["id"]})
        self.assertEqual(by[r["id"]]["value"], 2)                  # two matches, one trigger
        self.assertIn("InfoMoney", by[r["id"]]["message"])
        self.assertTrue(by[r["id"]]["link"].startswith("https://x/"))
        item("e", "Petrobras de novo", at=(datetime.now(timezone.utc) + timedelta(seconds=9)).isoformat(timespec="seconds"))
        item("f", "Itaú paga dividendos", tickers=["ITUB4"], at=(datetime.now(timezone.utc) + timedelta(seconds=9)).isoformat(timespec="seconds"))
        salt.check(NOW + timedelta(minutes=1))
        self.assertEqual(len(triggers(r["id"])), 1)                # once per day
        self.assertEqual(len(triggers(both["id"])), 1)             # keyword + ticker both needed
        salt.check(NOW + timedelta(days=1))
        self.assertEqual(len(triggers(r["id"])), 1)                # items already seen do not fire the next day

    def test_prices_fetched_only_while_the_market_is_open(self):
        calls = []
        p = Prices(prev=9.5, last=9.8, end="2026-10-30")
        fn = lambda t: calls.append(t) or p(t)  # noqa: E731
        create(kind="above", ticker="PETR4", value=10)
        create(kind="above", ticker="BTC-USD.CRYPTO", value=10)
        saturday = datetime(2026, 10, 31, 15, 0, tzinfo=timezone.utc)
        salt.check(saturday, fn)                                        # first check: baseline for both
        salt.check(saturday + timedelta(minutes=1), fn)                 # B3 closed: only crypto is fetched
        self.assertEqual(sorted(calls), ["BTC-USD.CRYPTO", "BTC-USD.CRYPTO", "PETR4"])
        salt.check(saturday + timedelta(minutes=2), fn, force=True)     # "check now" fetches regardless
        self.assertEqual(calls.count("PETR4"), 2)
        self.assertTrue(salt.market_open("PETR4", datetime(2026, 10, 30, 13, 0, tzinfo=timezone.utc)))   # Fri 10:00 BRT
        self.assertFalse(salt.market_open("PETR4", datetime(2026, 10, 30, 22, 0, tzinfo=timezone.utc)))  # Fri 19:00 BRT
        self.assertTrue(salt.market_open("AAPL.US", datetime(2026, 10, 30, 20, 30, tzinfo=timezone.utc)))

    def test_validation_update_delete_ack(self):
        for bad in [{"kind": "nope", "ticker": "PETR4", "value": 1}, {"kind": "above", "value": 10},
                    {"kind": "above", "ticker": "PETR4"}, {"kind": "above", "ticker": "PETR4", "value": -1},
                    {"kind": "move", "ticker": "PETR4", "value": 3, "dir": "sideways"}, {"kind": "volume", "ticker": "PETR4", "value": 0.5},
                    {"kind": "news"}, {"kind": "news", "words": "x"}, {"kind": "above", "ticker": "PE TR4", "value": 1},
                    {"kind": "above", "ticker": "PETR4", "value": float("nan")}, "not a dict"]:
            with self.assertRaises(ValueError, msg=str(bad)):
                salt.rules_op({"op": "create", "rule": bad})
        r = create(kind="above", ticker="PETR4", value=10)
        p = Prices(prev=9.5, last=10.2)
        salt.check(NOW, p)
        self.assertEqual(len(triggers()), 1)
        upd = salt.rules_op({"op": "update", "id": r["id"], "rule": {"value": 10.1}})["rule"]
        self.assertIsNone(upd["fired_day"])                        # a new level is a new rule
        upd = salt.rules_op({"op": "update", "id": r["id"], "rule": {"enabled": False}})["rule"]
        self.assertFalse(upd["enabled"])
        self.assertEqual(salt.listing()["unacked_count"], 1)
        salt.ack("all")
        self.assertEqual(salt.listing()["unacked_count"], 0)
        salt.rules_op({"op": "delete", "id": r["id"]})
        self.assertEqual(salt.listing()["rules"], [])
        with self.assertRaises(LookupError):
            salt.rules_op({"op": "rearm", "id": r["id"]})

    def test_technical_rule_from_tscr(self):
        # kind "tech" keeps techscreen's canonical condition text in `words`; a bad text is refused at creation
        for bad in [{"kind": "tech", "ticker": "PETR4", "words": "NOPE"}, {"kind": "tech", "words": "XA:CLOSE:SMA5:1"}]:
            with self.assertRaises(ValueError, msg=str(bad)):
                salt.rules_op({"op": "create", "rule": bad})
        r = create(kind="tech", ticker="PETR4", words="xa:close:sma5:1")
        self.assertIn("XA:CLOSE:SMA5", r["words"])
        p = Prices(prev=8.5, last=8.4)                                 # stays under its 5-session average
        salt.check(NOW, p)
        self.assertEqual(triggers(), [])
        self.assertIsNone(salt.listing()["rules"][0]["last_error"])
        p.last = 10.0                                                  # today's close crosses above SMA5
        salt.check(NOW + timedelta(minutes=1), p)
        self.assertEqual(len(triggers()), 1)
        self.assertEqual(triggers()[0]["kind"], "tech")
        self.assertIn("PETR4", json.loads(triggers()[0]["detail"])["message_en"])
        salt.check(NOW + timedelta(minutes=2), p)
        self.assertEqual(len(triggers()), 1)                           # once per day, as every rule
        p.end = "2026-10-27"                                           # no bar today: never fires, no error
        salt.rules_op({"op": "rearm", "id": r["id"]})
        salt.check(NOW + timedelta(minutes=3), p)
        self.assertEqual(len(triggers()), 1)


if __name__ == "__main__":
    unittest.main()
