"""TSSTORE (PL-1): local time-series store and collector — fake clock, fake sources, no network.

Covers the file format, partition paths, capture and the due rules (calendar, 1d/5d ranges, 24/7 markets), closing
days with gaps and their reasons (collector off, source error, no data, a holiday is no gap), gaps filled by late data,
closed files never rewritten (a new version supersedes), crash mid-write and recovery, roll-ups, age retention, the
byte budget, the mirror API round trip (list / open / register on another computer), the read path and intraday.py's
hook, settings, the watch set and the poller's gate.
"""

from _isolation import TMP as _TMP  # noqa: F401  (must stay the first import: pins temp state/data dirs)

import gzip
import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from personalbb_worker import config, intraday, store, tsstore
from personalbb_worker.net import SourceError


def ts(s: str) -> int:
    return int(datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp())


class Clock:
    def __init__(self, t):
        self.t = float(t)

    def __call__(self):
        return self.t


class FakeIntraday:
    """1-minute bars of B3 (13:00–21:00 UTC in Nov 2026), US and 24/7 securities, served like the free sources:
    "1d" = the latest session that started, "5d" = the last five, nothing older than `depth` seconds."""

    def __init__(self, clock, depth=7 * 86400):
        self.clock, self.depth = clock, depth
        self.calls: list[tuple[str, str]] = []
        self.down: set[str] = set()
        self.empty: set[str] = set()
        self.price = 10.0

    def bars_for(self, sid, start, end):
        out = []
        for t in range(start, end, 60):
            p = self.price + (t % 3600) / 3600
            out.append({"time": t, "open": p, "high": p + 0.05, "low": p - 0.05, "close": p + 0.01, "volume": 100})
        return out

    def __call__(self, sid, rng):
        self.calls.append((sid, rng))
        if sid in self.down:
            raise SourceError("Yahoo", "HTTP 503")
        if sid in self.empty:
            return [], "Yahoo Finance (não oficial, uso pessoal)"
        now = int(self.clock())
        cal = tsstore.calendar_of(sid)
        if cal == "24x7":
            span = 86400 if rng.startswith("1d") else 5 * 86400
            start = max(now - span, now - self.depth)
            return self.bars_for(sid, start - start % 60, now - now % 60), "Coinbase"
        n = 1 if rng.startswith("1d") else 5
        days = []
        d = datetime.fromtimestamp(now, timezone.utc).date()
        for i in range(0, 20):
            day = (d.toordinal() - i)
            iso = datetime.fromordinal(day).date().isoformat()
            ss = tsstore.sessions(cal, iso)
            if ss and ss[0][0] <= now and ss[0][0] >= now - self.depth:
                days.append(ss[0])
            if len(days) == n:
                break
        bars = []
        for s, e in sorted(days):
            bars += self.bars_for(sid, s, min(e, now - now % 60))
        return bars, "Yahoo Finance (não oficial, uso pessoal)"


class Base(unittest.TestCase):
    T0 = ts("2026-11-16T22:00:00")  # Monday, after B3's close (18:00 BRT = 21:00 UTC; US on standard time)

    def setUp(self):
        tsstore.close()
        self.dir = tempfile.mkdtemp(prefix="tsstore_", dir=_TMP)
        self.p_data = mock.patch.object(config, "DATA_DIR", Path(self.dir))
        self.p_data.start()
        self.clock = Clock(self.T0)
        self.fake = FakeIntraday(self.clock)
        self.eod_rows: dict[str, dict] = {}
        self.patches = [mock.patch.object(tsstore, "_now", self.clock), mock.patch.object(tsstore, "_sleep", lambda s: None),
                        mock.patch.dict(tsstore.FETCH, {"intraday": self.fake, "eod": self.fake_eod}),
                        mock.patch.dict(tsstore._state, {"over_budget": False, "recovered": False})]
        for p in self.patches:
            p.start()
        self.watch = ["PETR4"]
        self.p_watch = mock.patch.object(tsstore, "watch_set", lambda s=None: {
            "ids": list(self.watch), "why": {i: ["extra"] for i in self.watch}, "skipped": [], "excluded": []})
        self.p_watch.start()
        self.set_settings({})

    def tearDown(self):
        self.p_watch.stop()
        for p in reversed(self.patches):
            p.stop()
        tsstore.close()
        self.p_data.stop()
        store.db().execute("DELETE FROM kv WHERE k=?", (tsstore.SETTINGS_KEY,))
        store.db().commit()
        shutil.rmtree(self.dir, ignore_errors=True)

    def set_settings(self, extra):
        s = {**tsstore._default_settings(), "enabled": True, **extra}  # collection is off by default (user, 2026-11-27)
        store.kv_set(tsstore.SETTINGS_KEY, json.dumps(s))

    def fake_eod(self, sid):
        if sid in self.eod_rows:
            return self.eod_rows[sid]
        day = datetime.fromtimestamp(self.clock() - 6 * 3600, timezone.utc).date().isoformat()
        return {"id": sid, "last": 10.5, "prev": 10.0, "chg": 0.5, "pct": 0.05, "open": 10.1, "high": 10.6, "low": 9.9,
                "volume": 1e6, "date": day, "time": None, "currency": "BRL", "source": "brapi"}

    def db(self):
        return tsstore._db()

    def parts(self, dataset=None, state=None):
        sql, args = "SELECT * FROM partition WHERE 1=1", []
        if dataset:
            sql, args = sql + " AND dataset=?", args + [dataset]
        if state:
            sql, args = sql + " AND state=?", args + [state]
        return [dict(r) for r in self.db().execute(sql + " ORDER BY day, part", args)]


class FormatTest(Base):
    def test_round_trip_and_deterministic_bytes(self):
        ds = tsstore.DATASETS["bars_1m"]
        rows = [{"sec_id": "B", "ts": 120, "open": 1.5, "high": 2, "low": 1, "close": 1.25, "volume": None, "n": 1,
                 "src": "yahoo", "cap": 5},
                {"sec_id": "A", "ts": 60, "open": 0.1 + 0.2, "high": 1e20, "low": -3, "close": float("nan"),
                 "volume": 3, "n": 1, "src": "x,y", "cap": 5}]
        a, b = tsstore.encode(ds, rows), tsstore.encode(ds, list(reversed(rows)))
        self.assertEqual(a, b)  # sorted rows + gzip mtime 0: same content, same bytes, same sha256
        back = tsstore.decode(ds, a)
        self.assertEqual([r["sec_id"] for r in back], ["A", "B"])
        self.assertEqual(back[0]["open"], 0.1 + 0.2)   # repr round-trips floats exactly
        self.assertIsNone(back[0]["close"])           # NaN is never stored as a number
        self.assertIsNone(back[1]["volume"])
        self.assertEqual(back[0]["src"], "x,y")
        self.assertTrue(gzip.decompress(a).decode().startswith("sec_id,ts,open,high,low,close,volume,n,src,cap\n"))
        self.assertEqual(tsstore.decode(ds, a, "B")[0]["ts"], 120)

    def test_paths(self):
        self.assertEqual(tsstore.partition_path("bars_1m", "2026-11-27"), "bars_1m/2026/11/bars_1m-2026-11-27.csv.gz")
        self.assertEqual(tsstore.partition_path("bars_1m", "2026-11-27", 3), "bars_1m/2026/11/bars_1m-2026-11-27-3.csv.gz")
        self.assertEqual(tsstore.parse_path("bars_5m/2026/01/bars_5m-2026-01-02-2.parquet"),
                         ("bars_5m", "2026-01-02", 2, "parquet"))
        for bad in ("../x/2026/11/x-2026-11-27.csv.gz", "bars_1m/2026/12/bars_1m-2026-11-27.csv.gz",
                    "bars_1m/2026/11/eod_quote-2026-11-27.csv.gz", "bars_1m/2026/11/bars_1m-2026-11-27.csv"):
            self.assertIsNone(tsstore.parse_path(bad), bad)

    def test_catalogue_tables_and_datasets(self):
        names = {r[0] for r in self.db().execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue({"partition", "dataset", "coverage", "gap", "id_map", "retention_log"} <= names)
        cols = {r[1] for r in self.db().execute("PRAGMA table_info(partition)")}
        self.assertTrue({"path", "dataset", "day", "state", "format", "bytes", "rows", "sha256", "min_ts", "max_ts",
                         "closed_at", "schema_version"} <= cols)
        ds = {d["id"]: d for d in tsstore.datasets()}
        self.assertEqual(set(ds), set(tsstore.DATASETS))
        self.assertEqual(ds["bars_1m"]["retention"], {"keep_days": 365, "then": "rollup", "into": "bars_5m"})
        self.assertEqual(ds["eod_quote"]["personal"], 1)
        self.assertEqual(tsstore.db_path(), Path(self.dir) / "tsstore" / "catalogue.sqlite")


class CaptureTest(Base):
    def test_first_capture_backfills_five_sessions_then_one_per_session(self):
        r = tsstore.capture_pass()
        self.assertEqual(self.fake.calls, [("PETR4", "5d")])
        self.assertEqual(r["ok"], 2)  # bars + EOD row
        days = [p["day"] for p in self.parts("bars_1m")]
        self.assertEqual(days, ["2026-11-10", "2026-11-11", "2026-11-12", "2026-11-13", "2026-11-16"])
        self.assertTrue(all(p["state"] == "open" for p in self.parts("bars_1m")))
        self.assertEqual(sum(p["rows"] for p in self.parts("bars_1m")), 5 * 480)
        # settled until the next session ends: nothing asked again the same evening
        self.clock.t += 3600
        tsstore.capture_pass()
        self.assertEqual(len(self.fake.calls), 1)
        # Tuesday after the close: the latest session only
        self.clock.t = ts("2026-11-17T22:00:00")
        tsstore.capture_pass()
        self.assertEqual(self.fake.calls[-1], ("PETR4", "1d"))
        self.assertEqual(self.parts("bars_1m")[-1]["day"], "2026-11-17")
        # ids recorded at capture time
        self.assertEqual([r["sec_id"] for r in tsstore.id_map()], ["PETR4"])

    def test_missed_session_during_the_next_one_asks_five_days(self):
        tsstore.capture_pass()
        self.clock.t = ts("2026-11-18T15:00:00")  # Tuesday's session was missed; Wednesday's is running
        tsstore.capture_pass()
        self.assertEqual(self.fake.calls[-1], ("PETR4", "5d"))
        self.assertIn("2026-11-17", [p["day"] for p in self.parts("bars_1m")])

    def test_holiday_is_no_gap_and_is_not_asked_again(self):
        tsstore.capture_pass()
        self.clock.t = ts("2026-11-19T22:00:00")
        tsstore.capture_pass()
        n = len(self.fake.calls)
        self.clock.t = ts("2026-11-20T22:00:00")  # Dia da Consciência Negra: no B3 session
        tsstore.capture_pass()
        self.assertEqual(len(self.fake.calls), n)

    def test_us_is_asked_with_extended_hours_and_crypto_every_six_hours(self):
        self.watch = ["AAPL.US", "BTC-USD.CRYPTO"]
        self.clock.t = ts("2026-11-17T02:00:00")  # 21:00 New York: after-hours done
        tsstore.capture_pass()
        self.assertIn(("AAPL.US", "5dx"), self.fake.calls)
        self.assertIn(("BTC-USD.CRYPTO", "5d"), self.fake.calls)
        n = len(self.fake.calls)
        self.clock.t += 3 * 3600
        tsstore.capture_pass()
        self.assertEqual(len(self.fake.calls), n)
        self.clock.t += 3 * 3600 + 60
        tsstore.capture_pass()
        self.assertEqual(self.fake.calls[-1], ("BTC-USD.CRYPTO", "1d"))
        # crypto has no EOD row; the US one is captured
        eod = {r["sec_id"] for r in self.db().execute("SELECT sec_id FROM coverage WHERE dataset='eod_quote'")}
        self.assertEqual(eod, {"AAPL.US"})

    def test_failure_backs_off_then_retries(self):
        self.fake.down.add("PETR4")
        r = tsstore.capture_pass()
        self.assertEqual(r["failed"], 1)
        a = dict(self.db().execute("SELECT * FROM attempt WHERE dataset='bars_1m'").fetchone())
        self.assertEqual(a["fails"], 1)
        self.assertIn("503", a["last_error"])
        self.clock.t += 600
        tsstore.capture_pass()
        self.assertEqual(len(self.fake.calls), 1)  # backoff: 30 min
        self.fake.down.clear()
        self.clock.t += 1300
        tsstore.capture_pass()
        self.assertEqual(len(self.fake.calls), 2)

    def test_yields_to_interactive_downloads(self):
        from personalbb_worker import admission
        with mock.patch.object(admission.DOWNLOADS, "snapshot", return_value={"active": 3}):
            r = tsstore.capture_pass()
        self.assertEqual(self.fake.calls, [])
        self.assertEqual(r["deferred"], 2)
        self.assertFalse(r["complete"])

    def test_eod_lagging_source_is_retried_a_few_times(self):
        self.eod_rows["PETR4"] = {**self.fake_eod("PETR4"), "date": "2026-11-13"}  # the source still shows Friday
        for i in range(5):
            tsstore.capture_pass()
            self.clock.t += 600
        a = dict(self.db().execute("SELECT * FROM attempt WHERE dataset='eod_quote'").fetchone())
        self.assertEqual((a["target"], a["tries"]), ("2026-11-16", tsstore.EOD_MAX_TRIES))
        rows = tsstore.decode(tsstore.DATASETS["eod_quote"], tsstore._read_bytes(self.parts("eod_quote")[0]["path"]))
        self.assertEqual([r["session"] for r in rows], ["2026-11-13"])  # stored with its own date, once


class CloseAndGapTest(Base):
    def test_app_closed_for_two_weeks(self):
        tsstore.capture_pass()                       # Mon 16th: backfills 10th..16th
        self.clock.t = ts("2026-11-30T22:00:00")      # back two weeks later; the source keeps 7 days
        tsstore.run_once()
        closed = {p["day"]: p for p in self.parts("bars_1m", "closed")}
        self.assertTrue({"2026-11-16", "2026-11-24", "2026-11-27"} <= set(closed))
        for p in closed.values():
            self.assertEqual(p["sha256"], tsstore._sha(tsstore._read_bytes(p["path"])))
            self.assertIsNotNone(p["closed_at"])
        g = {(r["day"], r["reason"]) for r in self.db().execute("SELECT * FROM gap WHERE dataset='bars_1m'")}
        self.assertEqual(g, {("2026-11-17", "collector_off"), ("2026-11-18", "collector_off"),
                             ("2026-11-19", "collector_off"), ("2026-11-23", "collector_off")})  # 20th: holiday
        gap = dict(self.db().execute("SELECT * FROM gap WHERE day='2026-11-18' AND dataset='bars_1m'").fetchone())
        self.assertEqual((gap["start_ts"], gap["end_ts"]), (ts("2026-11-18T13:00:00"), ts("2026-11-18T21:00:00")))
        # no bar was invented for a gap day
        self.assertNotIn("2026-11-18", {p["day"] for p in self.parts("bars_1m")})
        self.assertEqual(tsstore.read_bars("PETR4", "1m", ts("2026-11-18T00:00:00"), ts("2026-11-19T00:00:00"))["bars"], [])

    def test_source_error_and_no_data_reasons(self):
        self.watch = ["PETR4", "VALE3", "ITUB4"]
        tsstore.capture_pass()
        self.fake.down.add("VALE3")
        self.fake.empty.add("ITUB4")
        for h in range(0, 60, 2):  # Tue 17th evening to Thu: the collector keeps running
            self.clock.t = ts("2026-11-17T22:00:00") + h * 3600
            tsstore.run_once()
        reasons = {(r["sec_id"], r["day"]): r["reason"] for r in self.db().execute(
            "SELECT * FROM gap WHERE dataset='bars_1m' AND day='2026-11-17'")}
        self.assertEqual(reasons, {("VALE3", "2026-11-17"): "source_error", ("ITUB4", "2026-11-17"): "no_data"})

    def test_late_rows_make_a_new_version_and_fill_the_gap(self):
        tsstore.capture_pass()
        self.clock.t = ts("2026-11-30T22:00:00")
        tsstore.run_once()
        before = {p["path"]: tsstore._read_bytes(p["path"]) for p in self.parts("bars_1m", "closed")}
        # a stream (say a broker terminal later) delivers the 23rd and the 16th's session again plus one new minute
        s23 = tsstore.sessions("B3", "2026-11-23")[0]
        rows = [{"sec_id": "PETR4", "ts": t, "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1, "n": 1}
                for t in range(s23[0], s23[1], 60)]
        res = tsstore.append("bars_1m", rows, coverage=[("PETR4", s23[0], s23[1], len(rows))], source="mt5")
        self.assertEqual(res["rows"], 480)
        p23 = self.parts("bars_1m")
        p23 = [p for p in p23 if p["day"] == "2026-11-23"]
        self.assertEqual([(p["state"], p["origin"]) for p in p23], [("closed", "capture")])  # a closed day: closed file
        g = dict(self.db().execute("SELECT * FROM gap WHERE day='2026-11-23'").fetchone())
        self.assertIsNotNone(g["filled_at"])
        self.assertEqual(g["reason"], "collector_off")  # the record of the gap stays
        # a closed day that gains a row: new version, old one superseded, its bytes untouched
        old = [p for p in self.parts("bars_1m", "closed") if p["day"] == "2026-11-16"][0]
        tsstore.append("bars_1m", [{"sec_id": "VALE3", "ts": ts("2026-11-16T14:00:00"), "close": 2}], source="mt5")
        vers = [p for p in self.parts("bars_1m") if p["day"] == "2026-11-16"]
        self.assertEqual([(p["part"], p["state"]) for p in vers], [(1, "superseded"), (2, "closed")])
        self.assertEqual(vers[0]["superseded_by"], vers[1]["path"])
        self.assertEqual(tsstore._read_bytes(old["path"]), before[old["path"]])
        self.assertEqual(vers[1]["rows"], old["rows"] + 1)
        # nothing new: no version
        tsstore.append("bars_1m", [{"sec_id": "VALE3", "ts": ts("2026-11-16T14:00:00"), "close": 2}], source="mt5")
        self.assertEqual(len([p for p in self.parts("bars_1m") if p["day"] == "2026-11-16"]), 2)


class CrashTest(Base):
    def test_crash_between_rename_and_catalogue_is_completed(self):
        real = tsstore._apply_written
        boom = {"n": 0}

        def crash(*a, **k):
            boom["n"] += 1
            if boom["n"] == 1:
                raise KeyboardInterrupt("killed")
            return real(*a, **k)
        with mock.patch.object(tsstore, "_apply_written", crash):
            with self.assertRaises(KeyboardInterrupt):
                tsstore.capture_pass()
        pend = [dict(r) for r in self.db().execute("SELECT * FROM pending_write")]
        self.assertEqual(len(pend), 1)
        self.assertTrue(tsstore._abs(pend[0]["path"]).is_file())
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM coverage").fetchone()[0], 0)  # rows not vouched for
        out = tsstore.recover()
        self.assertEqual(out["completed"], 1)
        p = self.db().execute("SELECT * FROM partition WHERE path=?", (pend[0]["path"],)).fetchone()
        self.assertEqual(p["rows"], 480)
        self.assertEqual(p["bytes"], tsstore._abs(p["path"]).stat().st_size)
        # still due: the next pass asks again and merges without duplicates
        tsstore.capture_pass()
        self.assertEqual(sum(q["rows"] for q in self.parts("bars_1m")), 5 * 480)

    def test_crash_before_rename_leaves_old_file_and_temp_is_removed(self):
        tsstore.capture_pass()
        p = self.parts("bars_1m")[-1]
        good = tsstore._read_bytes(p["path"])
        self.clock.t = ts("2026-11-17T22:00:00")
        with mock.patch.object(tsstore.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                tsstore.capture_pass()
        self.assertEqual(tsstore._read_bytes(p["path"]), good)  # untouched
        stray = tsstore._abs(p["path"]).with_name(".stray.part")
        stray.write_bytes(b"half")
        out = tsstore.recover()
        self.assertFalse(stray.exists())
        self.assertGreaterEqual(out["temp_removed"], 1)
        self.assertEqual(out["abandoned"], 1)
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM pending_write").fetchone()[0], 0)
        tsstore.capture_pass()  # the 17th is still due and arrives now
        self.assertIn("2026-11-17", [q["day"] for q in self.parts("bars_1m")])

    def test_open_partition_remeasured_after_a_torn_catalogue(self):
        tsstore.capture_pass()
        p = self.parts("bars_1m")[-1]
        self.db().execute("UPDATE partition SET bytes=1, rows=1 WHERE path=?", (p["path"],))
        self.assertEqual(tsstore.recover()["remeasured"], 1)
        q = self.db().execute("SELECT * FROM partition WHERE path=?", (p["path"],)).fetchone()
        self.assertEqual(q["rows"], 480)


class RollupRetentionBudgetTest(Base):
    def test_rollup_values(self):
        rows = [{"sec_id": "A", "ts": 600 + 60 * i, "open": 10 + i, "high": 11 + i, "low": 9 + i, "close": 10.5 + i,
                 "volume": 100 if i != 2 else None, "n": 1, "src": "yahoo", "cap": 1} for i in range(7)]
        out = sorted(tsstore.rollup_rows(rows, 300), key=lambda r: r["ts"])
        self.assertEqual([r["ts"] for r in out], [600, 900])
        a, b = out
        self.assertEqual((a["open"], a["high"], a["low"], a["close"], a["volume"], a["n"]), (10, 15, 9, 14.5, 400, 5))
        self.assertEqual((b["open"], b["high"], b["low"], b["close"], b["volume"], b["n"]), (15, 17, 14, 16.5, 200, 2))
        self.assertEqual(tsstore.rollup_rows([{"sec_id": "A", "ts": 0, "open": 1, "high": 1, "low": 1, "close": 1,
                                               "volume": None, "n": 1}], 300)[0]["volume"], None)

    def test_age_rollup_is_logged_and_reads_the_same(self):
        tsstore.capture_pass()
        self.clock.t = ts("2026-11-18T22:00:00")
        tsstore.run_once()
        want = tsstore.read_bars("PETR4", "5m", ts("2026-11-10T00:00:00"), ts("2026-11-11T00:00:00"))["bars"]
        self.assertEqual(len(want), 96)
        self.clock.t = ts("2026-11-19T22:00:00")
        self.set_settings({"retention_days": {"bars_1m": 7}})
        res = tsstore.retention_pass()
        rolled = [a for a in res["actions"] if a["action"] == "rollup"]
        self.assertEqual([a["path"] for a in rolled], ["bars_1m/2026/11/bars_1m-2026-11-10.csv.gz",
                                                       "bars_1m/2026/11/bars_1m-2026-11-11.csv.gz"])
        p = self.db().execute("SELECT * FROM partition WHERE path=?", (rolled[0]["path"],)).fetchone()
        self.assertEqual((p["state"], p["file_present"]), ("dropped", 0))
        self.assertFalse(tsstore._abs(rolled[0]["path"]).exists())
        log = [dict(r) for r in self.db().execute("SELECT * FROM retention_log ORDER BY id")]
        self.assertEqual([(r["action"], r["reason"], r["day"]) for r in log],
                         [("rollup", "age", "2026-11-10"), ("rollup", "age", "2026-11-11")])
        self.assertEqual(log[0]["rows"], 480)
        self.assertEqual(log[0]["into_path"], "bars_5m/2026/11/bars_5m-2026-11-10.csv.gz")
        p5 = self.db().execute("SELECT * FROM partition WHERE path=?", (log[0]["into_path"],)).fetchone()
        self.assertEqual((p5["state"], p5["origin"], p5["rows"]), ("closed", "rollup", 96))
        got = tsstore.read_bars("PETR4", "5m", ts("2026-11-10T00:00:00"), ts("2026-11-11T00:00:00"))["bars"]
        strip = lambda bs: [{k: b[k] for k in ("ts", "open", "high", "low", "close", "volume", "n")} for b in bs]  # noqa: E731
        self.assertEqual(strip(got), strip(want))
        self.assertEqual({b["dataset"] for b in got}, {"bars_5m"})
        # the 1-minute history of a rolled day is gone: a 1-minute read returns nothing for it (never 5-minute bars)
        self.assertEqual(tsstore.read_bars("PETR4", "1m", ts("2026-11-10T00:00:00"), ts("2026-11-11T00:00:00"))["bars"], [])

    def test_budget_rolls_up_oldest_first_and_logs_it(self):
        tsstore.capture_pass()
        self.clock.t = ts("2026-11-30T22:00:00")
        tsstore.run_once()
        total = tsstore.total_bytes()
        self.set_settings({"budget_bytes": int(total * 0.6)})
        res = tsstore.retention_pass()
        self.assertLessEqual(res["bytes"], int(total * 0.6 * tsstore.BUDGET_TARGET))
        log = [dict(r) for r in self.db().execute("SELECT * FROM retention_log ORDER BY id")]
        self.assertTrue(log and all(r["reason"] == "budget" for r in log))
        days = [r["day"] for r in log if r["dataset"] == "bars_1m"]
        self.assertEqual(days, sorted(days))
        self.assertEqual(days[0], "2026-11-10")  # oldest first
        self.assertFalse(res["over_budget"])
        # an impossible budget: everything coarsened, still over, and capture of 1-minute bars pauses
        self.set_settings({"budget_bytes": 1})
        res = tsstore.retention_pass()
        self.assertTrue(res["over_budget"])
        self.assertEqual(self.parts("bars_1m", "closed"), [])
        self.clock.t = ts("2026-12-01T22:00:00")
        n = len(self.fake.calls)
        r = tsstore.capture_pass()
        self.assertEqual(len(self.fake.calls), n)
        self.assertGreater(r["deferred"], 0)

    def test_superseded_files_are_removed_after_a_week(self):
        tsstore.capture_pass()
        self.clock.t = ts("2026-11-30T22:00:00")
        tsstore.run_once()
        tsstore.append("bars_1m", [{"sec_id": "X", "ts": ts("2026-11-16T15:00:00"), "close": 1}])
        sup = self.parts("bars_1m", "superseded")[0]
        self.clock.t += 8 * 86400
        tsstore.retention_pass()
        p = self.db().execute("SELECT * FROM partition WHERE path=?", (sup["path"],)).fetchone()
        self.assertEqual((p["state"], p["file_present"]), ("superseded", 0))
        self.assertFalse(tsstore._abs(sup["path"]).exists())
        self.assertEqual(self.db().execute("SELECT action FROM retention_log").fetchone()[0], "delete_superseded")


class MirrorTest(Base):
    def test_the_mirror_adapter_over_this_store(self):
        """tsmirror.LocalStore (what the PL-2 mirror talks to) against the real store: list with the seq cursor, read,
        row, dataset, bytes, and restore into an empty store on another computer."""
        from personalbb_worker import tsmirror
        self.assertIsInstance(tsmirror.default_store(), tsmirror.LocalStore)
        st = tsmirror.LocalStore(tsstore)
        tsstore.capture_pass()
        self.clock.t = ts("2026-11-18T22:00:00")
        tsstore.run_once()
        rows, cur = st.changed_since(None, 500)
        closed = [r for r in rows if r["state"] == "closed"]
        self.assertTrue(closed)
        self.assertEqual(st.changed_since(cur, 500), ([], cur))
        self.assertEqual(st.changed_since("not-a-number", 500)[0], rows)
        for r in closed:
            self.assertRegex(r["path"], tsmirror.PATH_RE)
            self.assertRegex(r["sha256"], tsmirror.SHA_RE)
            self.assertEqual(tsstore._sha(st.read_partition(r["path"])), r["sha256"])
            self.assertEqual(st.partition(r["path"])["sha256"], r["sha256"])
        self.assertIsNone(st.partition("bars_1m/1999/01/bars_1m-1999-01-01.csv.gz"))
        with self.assertRaises(ValueError):
            st.read_partition("bars_1m/1999/01/bars_1m-1999-01-01.csv.gz")
        self.assertEqual(st.dataset("bars_1m")["personal"], 1)
        self.assertIsNone(st.dataset("nope"))
        by = st.bytes_by_dataset()
        self.assertGreaterEqual(sum(by.values()), sum(r["bytes"] for r in closed))  # files on disk, the open day included
        files = [({k: r.get(k) for k in tsmirror.META_KEYS} | {"state": "closed"}, st.read_partition(r["path"])) for r in closed]
        want = tsstore.read_bars("PETR4", "1m", ts("2026-11-10T00:00:00"), ts("2026-11-17T00:00:00"))["bars"]
        tsstore.close()
        other = tempfile.mkdtemp(prefix="tsstore_adapter_", dir=_TMP)
        with mock.patch.object(config, "DATA_DIR", Path(other)):
            try:
                self.assertEqual(sum(st.bytes_by_dataset().values()), 0)
                for meta, data in files:
                    st.register_partition(meta, data)
                    st.register_partition(meta, data)  # again: no-op
                    with self.assertRaises(ValueError):
                        st.register_partition(meta, data + b"x")
                self.assertEqual(sum(st.bytes_by_dataset().values()), sum(len(d) for _, d in files))
                self.assertEqual(tsstore.read_bars("PETR4", "1m", ts("2026-11-10T00:00:00"), ts("2026-11-17T00:00:00"))["bars"], want)
            finally:
                tsstore.close()
                shutil.rmtree(other, ignore_errors=True)

    def test_list_open_register_round_trip(self):
        tsstore.capture_pass()
        self.clock.t = ts("2026-11-18T22:00:00")
        tsstore.run_once()
        ch = tsstore.changed_partitions(0)
        self.assertTrue(ch["partitions"])
        self.assertTrue(all(p["state"] != "open" for p in ch["partitions"]))
        self.assertEqual(tsstore.changed_partitions(ch["cursor"])["partitions"], [])
        files = {p["path"]: (tsstore.open_partition(p["path"]), p) for p in ch["partitions"] if p["state"] == "closed"}
        want = tsstore.read_bars("PETR4", "1m", ts("2026-11-10T00:00:00"), ts("2026-11-17T00:00:00"))["bars"]
        by = tsstore.bytes_by_dataset()
        self.assertEqual(by["bars_1m"]["closed"], len([p for p in files if p.startswith("bars_1m")]))
        # another computer: an empty store
        tsstore.close()
        other = tempfile.mkdtemp(prefix="tsstore_other_", dir=_TMP)
        with mock.patch.object(config, "DATA_DIR", Path(other)):
            try:
                for path, (data, meta) in files.items():
                    self.assertEqual(tsstore.register_partition(path, data, meta)["status"], "registered")
                    self.assertEqual(tsstore.register_partition(path, data, meta)["status"], "same")
                got = tsstore.read_bars("PETR4", "1m", ts("2026-11-10T00:00:00"), ts("2026-11-17T00:00:00"))["bars"]
                self.assertEqual([(b["ts"], b["close"]) for b in got], [(b["ts"], b["close"]) for b in want])
                path, (data, meta) = next(iter(files.items()))
                with self.assertRaises(ValueError):
                    tsstore.register_partition(path, data + b"x", meta)
                with self.assertRaises(ValueError):
                    tsstore.register_partition(path, data, {**meta, "sha256": tsstore._sha(b"other")})
                with self.assertRaises(ValueError):
                    tsstore.register_partition("../evil/2026/11/evil-2026-11-10.csv.gz", data, meta)
                self.assertEqual({p["origin"] for p in tsstore.changed_partitions(0)["partitions"]}, {"mirror"})
            finally:
                tsstore.close()
                shutil.rmtree(other, ignore_errors=True)

    def test_open_partition_checks_the_hash(self):
        tsstore.capture_pass()
        self.clock.t = ts("2026-11-18T22:00:00")
        tsstore.run_once()
        p = self.parts("bars_1m", "closed")[0]
        with self.assertRaises(LookupError):
            tsstore.open_partition(self.parts("bars_1m", "open")[0]["path"])
        tsstore._abs(p["path"]).write_bytes(b"tampered")
        with self.assertRaises(ValueError):
            tsstore.open_partition(p["path"])


class ReadHookTest(Base):
    def test_extend_intraday_labels_each_bar(self):
        tsstore.capture_pass()
        self.clock.t = ts("2026-11-17T15:00:00")
        live = [{"time": t, "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1}
                for t in range(ts("2026-11-17T13:00:00"), ts("2026-11-17T15:00:00"), 60)]
        out = tsstore.extend_intraday({"security": "PETR4", "interval": "1m", "bars": live, "source": "Yahoo"}, 5 * 86400)
        self.assertEqual(out["bars"][-1]["origin"], "source")
        old = [b for b in out["bars"] if b["origin"] == "store"]
        self.assertTrue(old and all(b["time"] < live[0]["time"] for b in old))
        self.assertEqual({b["dataset"] for b in old}, {"bars_1m"})
        self.assertEqual(out["stored"]["bars"], len(old))
        times = [b["time"] for b in out["bars"]]
        self.assertEqual(times, sorted(set(times)))

    def test_intraday_bars_switch(self):
        tsstore.capture_pass()
        src = {"security": "PETR4", "interval": "5m", "range": "5d", "bars": [], "source": "Yahoo"}
        with mock.patch.object(intraday, "fetch", return_value=src):
            self.assertNotIn("stored", intraday.bars("PETR4", "5m", "5d"))
            out = intraday.bars("PETR4", "5m", "5d", stored=True)
            self.assertGreater(out["stored"]["bars"], 0)
            self.assertEqual({b["origin"] for b in out["bars"]}, {"store"})
            with mock.patch.object(intraday, "STORE_HOOK", False):
                self.assertNotIn("stored", intraday.bars("PETR4", "5m", "5d", stored=True))
            self.set_settings({"read_hook": False})
            self.assertNotIn("stored", intraday.bars("PETR4", "5m", "5d", stored=True))

    def test_fetch_never_uses_mt5_nor_writes_kv_for_the_collector(self):
        with mock.patch("personalbb_worker.mt5feed.intraday", side_effect=AssertionError("mt5 asked")), \
                mock.patch.object(intraday, "_brazil", return_value=([{"time": 1, "close": 1}], "Yahoo", None)) as y, \
                mock.patch.object(intraday.store, "kv_set") as kv:
            out = intraday.fetch("PETR4", "1m", "1d", mt5=False, keep=False)
        self.assertEqual(out["bars"], [{"time": 1, "close": 1}])
        y.assert_called_once()
        kv.assert_not_called()

    def test_route_read_limits(self):
        with self.assertRaises(ValueError):
            tsstore.read_bars("PETR4", "1m", ts("2026-01-01T00:00:00"), ts("2026-03-01T00:00:00"))
        with self.assertRaises(ValueError):
            tsstore.read_bars("PETR4", "7x")
        out = tsstore.h_bars({"interval": "1h", "from": "2026-11-01", "to": "2026-11-17"}, "petr4")
        self.assertEqual(out["security"], "PETR4")


def _bigdata() -> bool:
    from personalbb_worker import packs
    try:
        return packs.available("bigdata")
    except Exception:  # noqa: BLE001
        return False


@unittest.skipUnless(_bigdata(), "pack bigdata (duckdb) not installed")
class ParquetTest(Base):
    def test_compaction_supersedes_and_reads_the_same(self):
        tsstore.capture_pass()
        self.clock.t = ts("2026-11-18T22:00:00")
        tsstore.run_once()
        p = self.parts("bars_1m", "closed")[0]
        want = tsstore.read_bars("PETR4", "1m", ts(p["day"] + "T00:00:00"), ts(p["day"] + "T23:59:00"))["bars"]
        out = tsstore.compact_partition(p["path"])
        self.assertTrue(out["into"].endswith("-2.parquet"))
        q = self.db().execute("SELECT * FROM partition WHERE path=?", (p["path"],)).fetchone()
        self.assertEqual(q["state"], "superseded")
        got = tsstore.read_bars("PETR4", "1m", ts(p["day"] + "T00:00:00"), ts(p["day"] + "T23:59:00"))["bars"]
        self.assertEqual([(b["ts"], b["close"]) for b in got], [(b["ts"], b["close"]) for b in want])


class SettingsWatchGateTest(Base):
    def test_settings_validation(self):
        s = tsstore.save_settings({"enabled": False, "budget_gib": 2, "retention_days": {"bars_1m": 90},
                                   "extra": "petr4, BTC-USD.CRYPTO bad/id"})
        self.assertFalse(s["enabled"])
        self.assertEqual(s["budget_bytes"], 2 * tsstore.GIB)
        self.assertEqual(s["retention_days"], {"bars_1m": 90})
        self.assertEqual(s["extra"], ["BTC-USD.CRYPTO", "PETR4"])
        for bad in ({"budget_gib": 0.01}, {"retention_days": {"eod_quote": 30}}, {"retention_days": {"bars_1m": 1}},
                    {"max_securities": 0}):
            with self.assertRaises(ValueError):
                tsstore.save_settings(bad)
        self.assertEqual(tsstore.run_once(), {"enabled": False})
        self.assertEqual(self.fake.calls, [])

    def test_watch_set_sources_and_order(self):
        self.p_watch.stop()
        try:
            tables = {"alert_watch": ["VALE3", "AAPL.US", "X.CIX"], "salt_rule": ["ITUB4"]}
            with mock.patch.object(tsstore, "_ledger_held", return_value=["PETR4", "VALE3"]), \
                    mock.patch.object(tsstore, "_table_ids",
                                      side_effect=lambda sql: tables["alert_watch" if "alert_watch" in sql else "salt_rule"]):
                w = tsstore.watch_set({**tsstore._default_settings(), "extra": ["btc-usd.crypto"], "exclude": ["ITUB4"],
                                       "max_securities": 3})
        finally:
            self.p_watch.start()
        self.assertEqual(w["ids"], ["PETR4", "VALE3", "AAPL.US"])
        self.assertEqual(w["skipped"], ["BTC-USD.CRYPTO"])
        self.assertEqual(w["excluded"], ["ITUB4"])
        self.assertEqual(w["why"]["VALE3"], ["holding", "watchlist"])
        self.assertNotIn("X.CIX", w["why"])

    def test_ledger_quantities_only(self):
        entries = [{"kind": "BUY", "ticker": "PETR4", "qty": 100, "price": 30}, {"kind": "SELL", "ticker": "PETR4", "qty": 100},
                   {"kind": "BUY", "ticker": "VALE3", "qty": 10, "price": 60}, {"kind": "SPLIT", "ticker": "VALE3", "price": 2},
                   {"kind": "DEPOSIT", "ticker": None}]
        with mock.patch("personalbb_worker.ledger._active", return_value=entries):
            self.assertEqual(tsstore._ledger_held(), ["VALE3"])

    def test_gate_and_routes(self):
        self.assertIsNotNone(tsstore.auto_off())  # unit tests run under the test profile
        with mock.patch.object(tsstore.threading, "Thread") as th:
            tsstore.start_poller()
        th.assert_not_called()
        with mock.patch.dict(os.environ, {"PERSONALBB_TEST_TSSTORE": "1"}):
            self.assertIsNone(tsstore.auto_off())
            with mock.patch.object(config, "MODE", "fixtures"):
                self.assertIsNotNone(tsstore.auto_off())
        tsstore.capture_pass()
        st = tsstore.h_status({})
        self.assertEqual(st["budget_bytes"], tsstore.DEFAULT_BUDGET)
        self.assertEqual({d["id"] for d in st["datasets"]}, set(tsstore.DATASETS))
        self.assertEqual(st["last_capture"]["ok"], 2)
        json.dumps(st)
        from personalbb_worker import ai_exposure, app
        pats = {p for p, _ in app.ROUTES_GET}
        for p, _ in tsstore.ROUTES_GET:
            self.assertIn(p, pats)
            self.assertEqual(ai_exposure.route_class(p), ai_exposure.PERSONAL)
        self.assertEqual(ai_exposure.STRIP_UNLESS_PERSONAL[r"^/api/bars/([A-Za-z0-9._^=\-]+)$"], ("stored",))
        self.assertEqual(tsstore.h_run({})["started"], False)


if __name__ == "__main__":
    unittest.main()
