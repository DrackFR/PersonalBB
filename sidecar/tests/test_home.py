"""HOME (H1): the start-of-day aggregation route — P&L from the ledger, alerts since the last visit, today's calendar and
earnings, top news — its empty / error states, the ASK exposure, and the demo seeder's guards (offline)."""

import _isolation  # noqa: F401  (must precede package import)

import contextlib  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import sys  # noqa: E402
import unittest  # noqa: E402
from datetime import date, datetime, timedelta, timezone  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest import mock  # noqa: E402

from personalbb_worker import ai, aidocs, alerts, config, home, ledger, newsfeed, salt, store  # noqa: E402

import demo_ledger  # noqa: E402  (this folder; test helper, never shipped)

TODAY = date.today()
TODAY_S = TODAY.isoformat()
HOME_TABLES = ("ledger_txn", "alert_item", "alert_watch", "salt_trigger", "salt_rule", "news_item", "news_ai")


def wipe():
    """Back to an empty state for everything HOME reads (the state dir is shared by every test module of the run)."""
    for fn in (alerts._db, salt._db, newsfeed._db, aidocs._rank_db):
        fn()
    conn = store.db()
    for t in HOME_TABLES:
        conn.execute(f"DELETE FROM {t}")
    conn.execute("DELETE FROM price_bar WHERE source='demo-seed'")
    conn.commit()


class Base(unittest.TestCase):
    def setUp(self):
        wipe()
        self.addCleanup(wipe)


class PnlTest(Base):
    def test_demo_ledger_matches_the_hand_computed_figures(self):
        demo_ledger.seed(TODAY)
        p = home.h_home({"sections": "pnl", "today": TODAY_S})["pnl"]
        x = demo_ledger.EXPECTED
        self.assertEqual(p["state"], "ok")
        self.assertAlmostEqual(p["market_value"], x["market_value"], 6)
        self.assertAlmostEqual(p["cost"], x["cost"], 6)
        self.assertAlmostEqual(p["unrealized"], x["unrealized"], 6)
        self.assertAlmostEqual(p["unrealized_pct"], x["unrealized"] / x["cost"], 9)
        self.assertAlmostEqual(p["realized"], x["realized"], 6)
        self.assertAlmostEqual(p["income"], x["income"], 6)
        self.assertAlmostEqual(p["day"], x["day"], 6)
        self.assertAlmostEqual(p["day_pct"], x["day"] / (x["market_value"] - x["day"]), 9)
        self.assertEqual((p["open"], p["priced"], p["day_covered"]), (x["open"], x["open"], x["open"]))
        self.assertEqual(p["unpriced"], [])
        self.assertEqual(p["held"], sorted(demo_ledger.CLOSES))
        self.assertFalse(p["fx_note"])
        self.assertEqual([r["ticker"] for r in p["positions"]][0], "PETR4")  # largest position first
        self.assertAlmostEqual(sum(r["weight"] for r in p["positions"]), 1.0, 9)
        self.assertEqual([m["ticker"] for m in p["movers"]], ["PETR4", "VALE3", "BBAS3"])  # by |day P&L|: 1275, -780, -320
        self.assertEqual(p["asof"], max(r["last_date"] for r in p["positions"]))

    def test_the_answer_is_strict_json(self):
        demo_ledger.seed(TODAY)
        with mock.patch("personalbb_worker.econcal.h_calendar", return_value={"events": [], "sources": {}}),                 mock.patch("personalbb_worker.events.h_ern", return_value={"rows": [], "errors": {}}):  # offline
            out = home.h_home({"today": TODAY_S})
        json.dumps(out, allow_nan=False)  # no NaN / Infinity anywhere

    def test_no_ledger(self):
        p = home.h_home({"sections": "pnl"})["pnl"]
        self.assertEqual((p["state"], p["reason"]), ("empty", "no_ledger"))

    def test_entries_without_prices(self):
        ledger.add({"kind": "BUY", "trade_date": "2026-01-05", "ticker": "ZZZZ3", "qty": 100, "price": 10})
        p = home.h_home({"sections": "pnl"})["pnl"]
        self.assertEqual((p["state"], p["reason"]), ("empty", "no_prices"))
        self.assertEqual((p["unpriced"], p["held"]), (["ZZZZ3"], ["ZZZZ3"]))   # held: what "Refresh prices" asks W for

    def test_all_positions_closed_still_reports_realized(self):
        ledger.add({"kind": "BUY", "trade_date": "2026-01-05", "ticker": "ZZZZ3", "qty": 100, "price": 10})
        ledger.add({"kind": "SELL", "trade_date": "2026-02-05", "ticker": "ZZZZ3", "qty": 100, "price": 12})
        p = home.h_home({"sections": "pnl"})["pnl"]
        self.assertEqual((p["state"], p["reason"]), ("empty", "no_open_positions"))
        self.assertAlmostEqual(p["realized"], 200.0)

    def test_a_position_without_a_previous_bar_has_no_day_move(self):
        ledger.add({"kind": "BUY", "trade_date": "2026-01-05", "ticker": "ZZZZ3", "qty": 100, "price": 10})
        store.db().execute("INSERT INTO price_bar(ticker, date, close, source, ingested_at) VALUES ('ZZZZ3', ?, 11, 'demo-seed', 't')", (TODAY_S,))
        store.db().commit()
        p = home.h_home({"sections": "pnl"})["pnl"]
        self.assertEqual(p["state"], "ok")
        self.assertIsNone(p["day"])
        self.assertIsNone(p["day_pct"])
        self.assertAlmostEqual(p["unrealized"], 100.0)

    def test_foreign_position_is_converted_at_the_ptax_the_ledger_used(self):
        long_ago = (TODAY - timedelta(days=500)).isoformat()
        ledger.add({"kind": "BUY", "trade_date": "2026-01-05", "ticker": "AAPL.US", "qty": 10, "price": 100, "currency": "USD"})
        store.db().executemany("INSERT INTO price_bar(ticker, date, close, source, ingested_at) VALUES ('AAPL.US', ?, ?, 'demo-seed', 't')",
                               [((TODAY - timedelta(days=3)).isoformat(), 110.0), (TODAY_S, 120.0)])
        store.db().commit()
        with mock.patch.object(ledger, "_ptax", return_value={"USD": ([long_ago], {long_ago: 5.0})}):
            p = home.h_home({"sections": "pnl"})["pnl"]
        self.assertEqual(p["state"], "ok")
        self.assertTrue(p["fx_note"])
        self.assertEqual(p["foreign"], ["USD"])
        self.assertAlmostEqual(p["market_value"], 10 * 120 * 5.0)
        self.assertAlmostEqual(p["unrealized"], 10 * 20 * 5.0)
        self.assertAlmostEqual(p["day"], 10 * 10 * 5.0)

    def test_missing_ptax_leaves_the_position_out_instead_of_summing_currencies(self):
        ledger.add({"kind": "BUY", "trade_date": "2026-01-05", "ticker": "AAPL.US", "qty": 10, "price": 100, "currency": "USD"})
        store.db().execute("INSERT INTO price_bar(ticker, date, close, source, ingested_at) VALUES ('AAPL.US', ?, 120, 'demo-seed', 't')", (TODAY_S,))
        store.db().commit()
        with mock.patch.object(ledger, "_ptax", return_value={"USD": "PTAX USD: sem cotações"}):
            p = home.h_home({"sections": "pnl"})["pnl"]
        self.assertEqual((p["state"], p["reason"]), ("empty", "no_prices"))
        self.assertEqual(p["unconverted"], ["AAPL.US"])


class AlertsTest(Base):
    def test_default_window_is_the_last_24_hours_and_skips_backfill(self):
        demo_ledger.seed(TODAY)
        a = home.h_home({"sections": "alerts"})["alerts"]
        self.assertEqual((a["state"], a["since_source"]), ("ok", "default"))
        self.assertEqual({f["ticker"] for f in a["filings"]}, {"PETR4", "VALE3"})   # not the 4-day-old one, not the backfill
        self.assertEqual(a["filings"][0]["ticker"], "PETR4")                         # high importance first
        self.assertEqual(a["high"], 1)
        self.assertEqual([t["ticker"] for t in a["triggers"]], ["PETR4"])
        self.assertEqual(a["watch"], 5)
        self.assertEqual(a["rules"], 1)

    def test_since_from_the_client_narrows_and_widens(self):
        demo_ledger.seed(TODAY)
        now = datetime.now(timezone.utc)
        iso = lambda h: (now - timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
        a = home.h_home({"sections": "alerts", "since": iso(4)})["alerts"]
        self.assertEqual((a["since_source"], [f["ticker"] for f in a["filings"]]), ("client", ["PETR4"]))
        a = home.h_home({"sections": "alerts", "since": iso(24 * 5)})["alerts"]
        self.assertEqual({f["ticker"] for f in a["filings"]}, {"PETR4", "VALE3", "ITUB4"})
        a = home.h_home({"sections": "alerts", "since": iso(0.5)})["alerts"]        # after everything but nothing since
        self.assertEqual((a["state"], a["reason"], a["triggers_total"]), ("empty", "none_new", 0))

    def test_since_is_clamped_ignored_when_bad_or_in_the_future(self):
        now = datetime.now(timezone.utc)
        t, src = home._parse_since((now - timedelta(days=90)).isoformat(), now)
        self.assertEqual(src, "clamped")
        self.assertEqual(t, now - timedelta(days=home.MAX_SINCE_DAYS))
        for bad in ("yesterday", "", None, (now + timedelta(days=1)).isoformat()):
            self.assertEqual(home._parse_since(bad, now)[1], "default")
        naive, src = home._parse_since((now - timedelta(hours=2)).replace(tzinfo=None).isoformat(), now)  # no zone = UTC
        self.assertEqual(src, "client")

    def test_no_watch_list_and_no_rules(self):
        a = home.h_home({"sections": "alerts"})["alerts"]
        self.assertEqual((a["state"], a["reason"], a["watch"]), ("empty", "no_watch", 0))


class CalendarTest(Base):
    ECON = {"from": TODAY_S, "to": TODAY_S, "events": [
        {"key": "IPCA", "at": f"{TODAY_S}T11:00:00Z", "date": TODAY_S, "country": "BR", "title": ["IPCA", "CPI (BR)"], "importance": 3,
         "ref": "10/2026", "time_known": True, "prior": {"value": 0.4, "unit": "% a.m."}, "actual": None, "consensus": None, "cmd": None},
        {"key": "X", "at": f"{TODAY_S}T09:00:00Z", "date": TODAY_S, "country": "US", "title": ["Minor", "Minor"], "importance": 1},
        {"key": "TOMORROW", "at": "x", "date": (TODAY + timedelta(days=1)).isoformat(), "country": "US", "title": ["t", "t"], "importance": 3},
    ], "sources": {"IBGE": {"error": None}, "FRED": {"error": "FRED_API_KEY ausente"}}, "fixture": False}

    def ern(self, rows, errors=None):
        return {"rows": rows, "errors": errors or {}}

    def row(self, tk, days, **kw):
        d = (TODAY + timedelta(days=days)).isoformat()
        return {"ticker": tk, "name": tk, "market": "BR", "date": d, "days": days, "kind": "ITR", "status": "ok", **kw}

    def test_econ_today_only_and_earnings_for_watch_and_holdings(self):
        demo_ledger.seed(TODAY)  # holds PETR4 VALE3 ITUB4 WEGE3 BBAS3
        seen = {}

        def h_ern(q):
            seen.update(q)
            return self.ern([self.row("MGLU3", 3), self.row("VALE3", 0), self.row("PETR4", 0), self.row("OLD3", -1)], {"BTC": "não é ação"})

        with mock.patch("personalbb_worker.econcal.h_calendar", return_value=self.ECON), mock.patch("personalbb_worker.events.h_ern", side_effect=h_ern):
            c = home.h_home({"sections": "calendar", "today": TODAY_S, "tickers": "MGLU3,BTC.CRYPTO,aapl.us,MGLU3"})["calendar"]
        self.assertEqual(c["state"], "ok")
        self.assertEqual([e["key"] for e in c["econ"]["items"]], ["X", "IPCA"])               # today's two, by time
        self.assertEqual(c["econ"]["source_errors"], ["FRED_API_KEY ausente"])
        self.assertEqual(c["econ"]["needs_key"], ["fred"])                                     # the UI offers SOURCES for it
        self.assertEqual(seen["tickers"].split(",")[:5], sorted(demo_ledger.CLOSES))  # holdings first (ledger order: by ticker)
        self.assertIn("MGLU3", seen["tickers"])
        self.assertIn("AAPL.US", seen["tickers"])
        self.assertNotIn("BTC", seen["tickers"])                                               # not an equity ALRT knows
        self.assertEqual(seen["days"], "7")
        self.assertEqual([(r["ticker"], r["days"], r["held"]) for r in c["earnings"]["items"]],
                         [("PETR4", 0, True), ("VALE3", 0, True), ("MGLU3", 3, False)])        # past dates dropped, held first on a tie
        self.assertEqual(c["earnings"]["skipped"], 1)

    def test_an_econ_failure_does_not_hide_the_earnings(self):
        with mock.patch("personalbb_worker.econcal.h_calendar", side_effect=RuntimeError("boom")), \
                mock.patch("personalbb_worker.events.h_ern", return_value=self.ern([self.row("MGLU3", 2)])):
            c = home.h_home({"sections": "calendar", "tickers": "MGLU3"})["calendar"]
        self.assertEqual(c["state"], "ok")
        self.assertEqual((c["econ"]["state"], c["earnings"]["state"]), ("error", "ok"))
        self.assertIn("boom", c["econ"]["error"])

    def test_both_halves_failing_is_an_error_card(self):
        with mock.patch("personalbb_worker.econcal.h_calendar", side_effect=RuntimeError("a")), \
                mock.patch("personalbb_worker.events.h_ern", side_effect=ValueError("b")):
            c = home.h_home({"sections": "calendar", "tickers": "MGLU3"})["calendar"]
        self.assertEqual((c["state"], c["reason"]), ("error", "error"))

    def test_nothing_today_and_no_watch_is_empty_not_an_error(self):
        with mock.patch("personalbb_worker.econcal.h_calendar", return_value={"events": [], "sources": {}}):
            c = home.h_home({"sections": "calendar", "today": TODAY_S})["calendar"]
        self.assertEqual((c["state"], c["reason"]), ("empty", "no_events"))
        self.assertEqual((c["econ"]["reason"], c["earnings"]["reason"]), ("no_events", "no_watch"))

    def test_watch_falls_back_to_the_set_synced_to_alrt(self):
        demo_ledger.seed(TODAY)
        ctx = home._Ctx({})
        self.assertEqual(ctx.watch(), sorted(demo_ledger.CLOSES))   # alert_watch order: by ticker
        self.assertFalse(ctx.watch_given)


class NewsTest(Base):
    def test_ai_verdicts_rank_and_two_outlets_count(self):
        demo_ledger.seed(TODAY)
        n = home.h_home({"sections": "news", "lang": "pt"})["news"]
        self.assertEqual((n["state"], n["by"], n["ranked"]), ("ok", "ai", 3))
        self.assertEqual([r["key"] for r in n["items"]], ["demo:n1", "demo:n2", "demo:n4", "demo:n5"])  # 5, 4, 3, unrated
        two = n["items"][1]
        self.assertEqual((two["outlets"], two["watch"], two["tickers"]), (2, True, ["PETR4"]))
        self.assertTrue(n["items"][0]["alert"])
        self.assertIsNone(n["items"][3]["score"])

    def test_without_verdicts_alerts_then_watch_names_then_outlets(self):
        demo_ledger.seed(TODAY)
        store.db().execute("DELETE FROM news_ai")
        store.db().commit()
        n = home.h_home({"sections": "news"})["news"]
        self.assertEqual((n["by"], n["ranked"]), ("plain", 0))
        self.assertEqual([r["key"] for r in n["items"]][:2], ["demo:n2", "demo:n1"])   # a holding's story (2 outlets) before the Copom one
        self.assertEqual({r["key"] for r in n["items"]}, {"demo:n1", "demo:n2", "demo:n4", "demo:n5"})

    def test_verdicts_of_the_other_language_are_not_used(self):
        demo_ledger.seed(TODAY)
        n = home.h_home({"sections": "news", "lang": "en"})["news"]
        self.assertEqual((n["by"], n["ranked"]), ("plain", 0))

    def test_a_broken_ledger_does_not_take_the_news_card_down(self):
        demo_ledger.seed(TODAY)
        with mock.patch.object(ledger, "positions", side_effect=RuntimeError("ledger broke")):
            out = home.h_home({"sections": "pnl,news"})
        self.assertEqual(out["pnl"]["state"], "error")
        self.assertEqual(out["news"]["state"], "ok")

    def test_empty_feed(self):
        n = home.h_home({"sections": "news"})["news"]
        self.assertEqual((n["state"], n["reason"], n["total"]), ("empty", "no_stories", 0))

    def test_at_most_six_stories(self):
        conn = newsfeed._db()
        now = datetime.now(timezone.utc)
        for i in range(10):
            when = (now - timedelta(hours=i + 1)).isoformat(timespec="seconds").replace("+00:00", "Z")
            conn.execute("INSERT INTO news_item(key, source, category, title, url, published_at, collected_at, topics, tickers, cluster_key) "
                         "VALUES (?,?,?,?,?,?,?,?,?,?)", (f"k{i}", "infomoney", "Mercados", f"Manchete {i}", f"https://example.invalid/{i}", when, when, "[]", "[]", f"c{i}"))
        conn.commit()
        n = home.h_home({"sections": "news"})["news"]
        self.assertEqual((len(n["items"]), n["total"]), (home.NEWS_SHOWN, 10))
        self.assertEqual(n["items"][0]["key"], "k0")   # latest first when nothing else ranks them


class RouteTest(Base):
    def test_all_sections_together_and_each_alone(self):
        demo_ledger.seed(TODAY)
        with mock.patch("personalbb_worker.econcal.h_calendar", return_value={"events": [], "sources": {}}), \
                mock.patch("personalbb_worker.events.h_ern", return_value={"rows": [], "errors": {}}):
            out = home.h_home({"today": TODAY_S})
        self.assertEqual(out["sections"], ["pnl", "alerts", "calendar", "news"])
        self.assertEqual([out[s]["state"] for s in out["sections"]], ["ok", "ok", "empty", "ok"])
        one = home.h_home({"sections": "alerts"})
        self.assertEqual(one["sections"], ["alerts"])
        self.assertNotIn("pnl", one)

    def test_one_section_failing_leaves_the_others(self):
        demo_ledger.seed(TODAY)

        def boom(ctx):
            raise RuntimeError("feed down")

        with mock.patch.dict(home._BUILD, {"news": boom}):
            out = home.h_home({"sections": "pnl,news"})
        self.assertEqual(out["news"]["state"], "error")
        self.assertIn("feed down", out["news"]["error"])
        self.assertEqual(out["pnl"]["state"], "ok")

    def test_unknown_section_is_refused(self):
        with self.assertRaises(ValueError):
            home.h_home({"sections": "pnl,weather"})

    def test_registered_and_dispatched(self):
        from personalbb_worker import app
        hit = app.RouteTable(app.ROUTES_GET).match("/api/home")
        self.assertIsNotNone(hit)
        self.assertIs(hit[0], home.h_home)

    def test_tickers_are_validated(self):
        self.assertEqual(home._tickers("petr4, VALE3;aapl.us ../x PETR4 <script>"), ["PETR4", "VALE3", "AAPL.US"])


class ExposureTest(unittest.TestCase):
    def test_route_is_personal(self):
        self.assertIsNotNone(ai.route_allowed("/api/home", {}, False))
        self.assertIsNone(ai.route_allowed("/api/home", {}, True))
        self.assertIsNotNone(ai.route_allowed("/api/home?sections=news", {}, False))   # one personal route, whatever the sections

    def test_home_panel_is_hidden_without_the_opt_in_and_readable_with_it(self):
        self.assertIn("HOME", ai.PERSONAL_FNS)
        self.assertEqual(ai.panel_routes("HOME", None, []), ["/api/home"])
        panels = [{"slot": 1, "fn": "HOME"}]
        self.assertEqual(ai.screen_panels(panels, False), [{"slot": 1, "hidden": "personal"}])
        shown = ai.screen_panels(panels, True)
        self.assertEqual((shown[0]["fn"], shown[0]["routes"]), ("HOME", ["/api/home"]))

    def test_ui_personal_list_is_in_step(self):
        src = (Path(__file__).resolve().parents[2] / "apps" / "desktop" / "src" / "functions" / "aichart.ts").read_text(encoding="utf-8")
        self.assertIn('"HOME"', src.split("export const PERSONAL_FNS")[1].split("]);")[0])


class SeederGuardTest(Base):
    def test_refuses_a_ledger_that_has_entries(self):
        ledger.add({"kind": "DEPOSIT", "trade_date": "2026-01-05", "amount": 10})
        with self.assertRaises(SystemExit):
            demo_ledger.seed(TODAY)

    def test_refuses_the_real_folder_and_non_test_profiles(self):
        real = config.REAL_ROOT / "state"
        with mock.patch.object(config, "STATE_DIR", real):
            with self.assertRaises(SystemExit):
                demo_ledger.seed(TODAY)
        with mock.patch.object(config, "DATA_DIR", config.REAL_ROOT / "data"):
            with self.assertRaises(SystemExit):
                demo_ledger.seed(TODAY)
        with mock.patch.object(config, "PROFILE", ""):
            with self.assertRaises(SystemExit):
                demo_ledger.seed(TODAY)
        self.assertEqual(store.one("SELECT COUNT(*) AS n FROM ledger_txn")["n"], 0)   # nothing was written

    def test_cli_takes_a_folder_name_only(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
        try:
            import seed_demo_ledger as cli
        finally:
            sys.path.pop(0)
        for bad in ([], ["a", "b"], ["..\\x"], ["../x"], ["C:\\x"], [""], ["-x"]):
            with contextlib.redirect_stderr(io.StringIO()):  # main() prints its usage
                self.assertEqual(cli.main(bad), 2, bad)
        self.assertIn("PersonalBB-Dev", str(cli.DEV_ROOT))
        self.assertNotEqual(cli.DEV_ROOT.name, "PersonalBB")
        self.assertTrue(os.path.isabs(cli.DEV_ROOT))


if __name__ == "__main__":
    unittest.main()
