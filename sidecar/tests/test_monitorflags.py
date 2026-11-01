"""W monitor row flags: delayed source, ex-dividend day (data-com + 1 B3 session) and relative volume (offline)."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import time
import unittest
from datetime import date, datetime
from unittest import mock

from personalbb_worker import monitorflags as mf
from personalbb_worker import store


def bars(n, vol=100.0, last_vol=None, last_date="2026-10-29", source="brapi"):
    out = [{"date": f"2026-09-{i + 1:02d}", "close": 10.0, "volume": vol, "source": source} for i in range(n - 1)]
    out.append({"date": last_date, "close": 10.0, "volume": vol if last_vol is None else last_vol, "source": source,
                "ingested_at": "2026-10-29T13:41:00+00:00"})
    return out


class DelayTest(unittest.TestCase):
    def test_sources(self):
        self.assertEqual(mf.delay("brapi"), (True, "delayed"))
        self.assertEqual(mf.delay("brapi ^BVSP"), (True, "delayed"))
        self.assertEqual(mf.delay("B3 COTAHIST (manual)"), (True, "eod"))
        self.assertEqual(mf.delay("Tiingo"), (True, "eod"))
        self.assertEqual(mf.delay("BCB SGS 12"), (True, "daily"))
        self.assertEqual(mf.delay("Finnhub (ao vivo)"), (False, None))
        self.assertEqual(mf.delay("Coinbase"), (False, None))
        self.assertEqual(mf.delay("Binance"), (False, None))
        self.assertEqual(mf.delay(None), (True, None))


class ExDividendTest(unittest.TestCase):
    def test_b3_ex_date_is_next_session_after_data_com(self):
        # Data-com Friday 2026-10-30 -> ex-date Tuesday 2026-11-03 (Monday 2 Nov is Finados).
        self.assertEqual(mf.ex_date({"ex_date": "2026-10-30", "rate": 1.0}, None), date(2026, 11, 3))
        self.assertEqual(mf.ex_date({"ex_date": "2026-10-28", "rate": 1.0}, "B3"), date(2026, 10, 29))
        # US (Tiingo): the date is already the ex-date.
        self.assertEqual(mf.ex_date({"ex_date": "2026-10-28", "rate": 0.2}, "US"), date(2026, 10, 28))
        self.assertIsNone(mf.ex_date({"ex_date": "", "rate": 1.0}, None))
        self.assertIsNone(mf.ex_date({"ex_date": "2026-10-28", "rate": None}, None))

    def test_b3_has_no_session_on_dec_24_or_the_last_business_day(self):
        # Both are ANBIMA business days, but B3 does not trade: the ex session is the next real one.
        self.assertEqual(mf.ex_date({"ex_date": "2026-12-30", "rate": 1.0}, None), date(2027, 1, 4))
        self.assertEqual(mf.ex_date({"ex_date": "2026-12-23", "rate": 1.0}, None), date(2026, 12, 28))
        divs = [{"ex_date": "2026-12-30", "rate": 0.4, "label": "JCP"}]
        # Dec 31 has no session: no pre-open flag on the cum-rights 12-30 row ...
        self.assertIsNone(mf.xd(divs, None, "2026-12-30", today=date(2026, 12, 31)))
        # ... the flag lands on the first 2027 session, whose change includes the drop.
        hit = mf.xd(divs, None, "2027-01-04", today=date(2027, 1, 4))
        self.assertEqual((hit["ex_date"], hit["pending"]), ("2027-01-04", False))

    def test_xd_on_the_ex_date_session_only(self):
        divs = [{"ex_date": "2026-10-28", "rate": 0.5, "label": "JCP", "pay_date": "2026-11-20"},
                {"ex_date": "2026-10-28", "rate": 0.25, "label": "DIVIDENDO"},
                {"ex_date": "2026-06-01", "rate": 1.0, "label": "DIVIDENDO"}]
        hit = mf.xd(divs, None, "2026-10-29", today=date(2026, 10, 29))
        self.assertEqual(hit["ex_date"], "2026-10-29")
        self.assertEqual(hit["data_com"], "2026-10-28")
        self.assertEqual(hit["rate"], 0.75)
        self.assertEqual(hit["label"], "DIVIDENDO + JCP")
        self.assertFalse(hit["pending"])
        # The data-com session itself still trades with rights.
        self.assertIsNone(mf.xd(divs, None, "2026-10-28", today=date(2026, 10, 28)))
        # A day later the flag is gone.
        self.assertIsNone(mf.xd(divs, None, "2026-10-30", today=date(2026, 10, 30)))

    def test_xd_pre_open_on_the_ex_date_is_pending(self):
        # Today is the ex-date but its first bar is not in yet: the change shown is the data-com session's.
        divs = [{"ex_date": "2026-10-28", "rate": 0.5, "label": "JCP"}]
        hit = mf.xd(divs, None, "2026-10-28", today=date(2026, 10, 29))
        self.assertTrue(hit["pending"])
        self.assertEqual(hit["ex_date"], "2026-10-29")

    def test_change_including_the_drop_wins_over_a_pending_one(self):
        divs = [{"ex_date": "2026-10-27", "rate": 0.5, "label": "JCP"},          # ex 10-28 = the last bar
                {"ex_date": "2026-10-28", "rate": 0.1, "label": "DIVIDENDO"}]    # ex 10-29 = today, no bar yet
        hit = mf.xd(divs, None, "2026-10-28", today=date(2026, 10, 29))
        self.assertEqual((hit["label"], hit["pending"]), ("JCP", False))

    def test_bad_inputs(self):
        self.assertIsNone(mf.xd([], None, "2026-10-29"))
        self.assertIsNone(mf.xd([{"ex_date": "x", "rate": 1}], None, "2026-10-29"))
        self.assertIsNone(mf.xd([{"ex_date": "2026-10-28", "rate": 1}], None, ""))


class RvolTest(unittest.TestCase):
    def test_ratio_to_previous_20_sessions(self):
        b = bars(30, vol=100.0, last_vol=250.0)
        self.assertEqual(mf.rvol(b), (2.5, 100.0))

    def test_window_excludes_today_and_older_sessions(self):
        b = bars(25, vol=100.0, last_vol=50.0)
        b[0]["volume"] = 1e9  # outside the 20-session window
        self.assertEqual(mf.rvol(b), (0.5, 100.0))

    def test_needs_five_sessions_with_volume(self):
        self.assertEqual(mf.rvol(bars(5)), (None, None))
        b = bars(10)
        for x in b[:-1]:
            x["volume"] = None
        self.assertEqual(mf.rvol(b), (None, None))
        self.assertEqual(mf.rvol(bars(10, last_vol=0)), (None, 100.0))
        self.assertEqual(mf.rvol([]), (None, None))

    def test_only_sessions_from_the_latest_bars_source(self):
        # COTAHIST stores the financial volume (R$); brapi counts shares. Mixed in one mean, rvol collapses.
        b = bars(30, vol=5e7)
        for x in b[-21:-11]:
            x.update(volume=2e9, source="B3 COTAHIST (manual)")
        self.assertEqual(mf.rvol(b), (1.0, 5e7))
        # Fewer than 5 brapi sessions left in the window: unavailable rather than wrong.
        for x in b[-21:-3]:
            x.update(volume=2e9, source="B3 COTAHIST (manual)")
        self.assertEqual(mf.rvol(b), (None, None))
        # A COTAHIST latest bar compares with COTAHIST sessions only.
        c = bars(30, vol=2e9, last_vol=4e9, source="B3 COTAHIST (manual)")
        c[-5]["source"], c[-5]["volume"] = "brapi", 5e7
        self.assertEqual(mf.rvol(c), (2.0, 2e9))


class ExtraTest(unittest.TestCase):
    def tearDown(self):
        store.db().execute("DELETE FROM kv WHERE k LIKE 'brapi:ZZZZ3:%'")
        store.db().commit()

    def test_merged_fields(self):
        d = {"security": {"ticker": "PETR4"}, "dividends": [{"ex_date": "2026-10-28", "rate": 0.5, "label": "JCP"}]}
        with mock.patch.object(mf, "_today_brt", return_value=date(2026, 10, 29)):
            out = mf.extra(d, bars(25, last_vol=150.0))
        self.assertEqual(out["delayed"], True)
        self.assertEqual(out["delay_kind"], "delayed")
        self.assertEqual(out["as_of"], "2026-10-29T13:41:00+00:00")
        self.assertTrue(out["xd"])
        self.assertFalse(out["xd_pending"])
        self.assertEqual(out["xd_info"]["label"], "JCP")
        self.assertEqual(out["rvol"], 1.5)
        self.assertEqual(out["avg_volume20"], 100.0)

    def test_pending_flag(self):
        d = {"security": {"ticker": "PETR4"}, "dividends": [{"ex_date": "2026-10-29", "rate": 0.5, "label": "JCP"}]}
        with mock.patch.object(mf, "_today_brt", return_value=date(2026, 10, 30)):
            out = mf.extra(d, bars(25))
        self.assertEqual((out["xd"], out["xd_pending"]), (True, True))

    def test_live_us_row_without_dividends(self):
        d = {"security": {"ticker": "AAPL.US", "market": "US"}, "dividends": []}
        out = mf.extra(d, bars(3, source="Finnhub (ao vivo)"))
        self.assertEqual((out["delayed"], out["xd"], out["xd_pending"], out["rvol"]), (False, False, False, None))

    def test_b3_dividends_from_the_brapi_cache_when_h_prices_skipped_brapi(self):
        # Recent COTAHIST import: h_prices does not call brapi and returns no dividends.
        sec = {"id": "BR:ZZZZ3", "ticker": "ZZZZ3", "mic": "BVMF"}
        d = {"security": sec, "dividends": []}
        cot = bars(25, source="B3 COTAHIST (manual)")
        with mock.patch.object(mf, "_today_brt", return_value=date(2026, 10, 29)):
            self.assertFalse(mf.extra(d, cot)["xd"])  # nothing cached: no flag, no network call
            old = {"epoch": time.time() - 86400, "data": {"dividends": [{"ex_date": "2026-06-01", "rate": 1.0, "label": "X"}]}}
            new = {"epoch": time.time() - 60, "data": {"dividends": [{"ex_date": "2026-10-28", "rate": 0.5, "label": "JCP"}]}}
            store.kv_set("brapi:ZZZZ3:max:v3", json.dumps(old))
            store.kv_set("brapi:ZZZZ3:3mo:v3", json.dumps(new))  # the newest cached quote wins
            out = mf.extra(d, cot)
            self.assertTrue(out["xd"])
            self.assertEqual(out["xd_info"]["label"], "JCP")
            # Not for non-B3 rows (US / crypto / macro carry a market).
            self.assertFalse(mf.extra({"security": {**sec, "market": "US"}, "dividends": []}, cot)["xd"])

    def test_no_bars(self):
        self.assertEqual(mf.extra({}, []), {})


class FinalCloseTest(unittest.TestCase):
    def at(self, iso):  # BRT wall clock
        return datetime.fromisoformat(iso).replace(tzinfo=mf.BRT)

    def test_b3_close_follows_us_daylight_time(self):
        self.assertEqual(mf.b3_close(date(2026, 10, 29)).hour, 17)  # US still on daylight time (ends Nov 1)
        self.assertEqual(mf.b3_close(date(2026, 11, 3)).hour, 18)
        self.assertEqual(mf.b3_close(date(2026, 3, 6)).hour, 18)
        self.assertEqual(mf.b3_close(date(2026, 3, 9)).hour, 17)  # second Sunday of March 2026 = Mar 8

    def test_today_needs_a_fetch_after_close_plus_margin(self):
        bar = {"date": "2026-10-29", "ingested_at": "2026-10-29T20:13:00+00:00"}  # 17:13 BRT: brapi still ~16:58
        self.assertFalse(mf.final_close(bar, self.at("2026-10-29T17:14")))
        bar["ingested_at"] = "2026-10-29T20:31:00+00:00"  # 17:31 BRT
        self.assertTrue(mf.final_close(bar, self.at("2026-10-29T17:32")))

    def test_closing_refresh_once_after_the_close(self):
        before = self.at("2026-10-29T17:05").timestamp()
        self.assertFalse(mf.closing_refresh_due(before, self.at("2026-10-29T17:15")))  # not final yet
        self.assertTrue(mf.closing_refresh_due(before, self.at("2026-10-29T17:21")))
        self.assertFalse(mf.closing_refresh_due(self.at("2026-10-29T17:21").timestamp(), self.at("2026-10-29T17:30")))
        self.assertFalse(mf.closing_refresh_due(before, self.at("2026-11-01T12:00")))  # Sunday

    def test_earlier_session_is_final(self):
        self.assertTrue(mf.final_close({"date": "2026-10-28", "ingested_at": "2026-10-28T15:00:00+00:00"},
                                       self.at("2026-10-29T09:00")))

    def test_extra_clears_the_flag_for_b3_only(self):
        b = bars(3)
        b[-1]["ingested_at"] = "2026-10-29T20:40:00+00:00"
        real, now = mf.final_close, self.at("2026-10-29T17:45")
        with mock.patch.object(mf, "final_close", side_effect=lambda last: real(last, now)):
            out = mf.extra({"security": {"ticker": "PETR4", "mic": "BVMF"}, "dividends": []}, b)
            self.assertEqual((out["delayed"], out["delay_kind"]), (False, "close"))
            out = mf.extra({"security": {"ticker": "GOLD.CMD", "market": "CMDTY"}, "dividends": []}, b)
            self.assertEqual((out["delayed"], out["delay_kind"]), (True, "delayed"))


if __name__ == "__main__":
    unittest.main()
