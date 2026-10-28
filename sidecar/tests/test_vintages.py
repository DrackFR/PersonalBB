"""VINT: local vintage capture (BCB/IBGE/Ipeadata), ALFRED real-time history (FRED mocked), views and routes."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import re
import unittest
import urllib.parse
from unittest import mock

from personalbb_worker import config, net, store
from personalbb_worker import vintages as V
from personalbb_worker.net import SourceError

T1, T2, T3 = "2026-01-10T12:00:00+00:00", "2026-02-10T12:00:00+00:00", "2026-03-10T12:00:00+00:00"
_no_net = mock.patch.object(net, "get_bytes", side_effect=AssertionError("test_vintages must not touch the network"))


def setUpModule():
    _no_net.start()


def tearDownModule():
    _no_net.stop()


def _reset():
    V._memo.clear()
    V._backfilled.clear()


def _offline(sid, years):  # stands in for app._series: no network, nothing new to capture
    return {"id": sid, "label": sid, "freq": "M", "source": "BCB SGS", "ingested_at": None, "obs": []}


def _d(sid, years=40):
    with mock.patch.object(V, "_series_fn", return_value=_offline):
        return V.load(sid, years)


# ------------------------------------------------------------------ fake ALFRED

VD = ["2020-01-30", "2020-02-27", "2020-03-26", "2020-04-29"]
# date, value, realtime_start, realtime_end (inclusive)
RUNS = [
    ("2019-07-01", "99", "2020-01-30", "9999-12-31"),     # already in the first archived vintage
    ("2019-10-01", "100", "2020-01-30", "2020-02-26"),
    ("2019-10-01", "101", "2020-02-27", "2020-03-25"),
    ("2019-10-01", "102", "2020-03-26", "9999-12-31"),
    ("2020-01-01", "105", "2020-04-29", "9999-12-31"),
    ("2020-01-01", ".", "2020-01-30", "2020-01-30"),       # missing values are skipped
]


class FakeFred:
    """Answers series/vintagedates, series/observations (clipping real-time periods like ALFRED) and series."""

    def __init__(self, vd=VD, runs=RUNS):
        self.vd, self.runs, self.calls = list(vd), list(runs), []

    def __call__(self, url, source, timeout=30, headers=None):
        assert source == V.SOURCE
        path = url.split("/fred/", 1)[1].split("?", 1)[0]
        p = dict(urllib.parse.parse_qsl(url.split("?", 1)[1]))
        self.calls.append((path, p))
        if path == "series/vintagedates":
            return {"count": len(self.vd), "vintage_dates": self.vd}
        if path == "series":
            return {"seriess": [{"title": "Test series", "units_short": "u", "frequency_short": "Q"}]}
        assert path == "series/observations"
        qs, qe = p["realtime_start"], p["realtime_end"]
        out = [{"date": d, "value": v, "realtime_start": max(rs, qs), "realtime_end": min(re_, qe)}
               for d, v, rs, re_ in self.runs if rs <= qe and re_ >= qs and d >= p.get("observation_start", "")]
        return {"count": len(out), "observations": out}


class AlfredTest(unittest.TestCase):
    def setUp(self):
        _reset()

    def _load(self, code, fake, **kw):
        with mock.patch.object(config, "FRED_API_KEY", "k" * 32), mock.patch.object(V, "get_json", fake):
            return V.load(f"FRED:{code}", kw.get("years", 10))

    def test_realtime_history_chunked_and_merged(self):
        fake = FakeFred()
        with mock.patch.object(V, "MAX_VINTAGES", 2):  # 4 vintages -> two real-time chunks
            d = self._load("TESTA", fake)
        obs_calls = [p for path, p in fake.calls if path == "series/observations"]
        self.assertEqual(len(obs_calls), 2)
        self.assertEqual((obs_calls[0]["realtime_start"], obs_calls[0]["realtime_end"]), ("2020-01-30", "2020-03-25"))
        self.assertEqual((obs_calls[1]["realtime_start"], obs_calls[1]["realtime_end"]), ("2020-03-26", "9999-12-31"))
        self.assertTrue(all(p["file_type"] == "json" and "observation_start" in p for p in obs_calls))
        self.assertEqual(d["kind"], "alfred")
        # The 2019-07-01 run was split at the chunk border and must be merged back into one.
        self.assertEqual([(r["value"], r["first_seen"], r["last_seen"]) for r in d["runs"]["2019-07-01"]],
                         [(99.0, "2020-01-30", "9999-12-31")])
        revs = {r["date"]: r for r in V.revisions(d)}
        r = revs["2019-10-01"]
        self.assertEqual((r["first"], r["first_seen"], r["latest"], r["n_revisions"], r["last_revised"]),
                         (100.0, "2020-01-30", 102.0, 2, "2020-03-26"))
        self.assertAlmostEqual(r["delta"], 2.0)
        self.assertFalse(r["seen_at_release"])                 # present in the first archived vintage
        self.assertTrue(revs["2020-01-01"]["seen_at_release"])  # published later: exact first release
        self.assertEqual(revs["2020-01-01"]["n_revisions"], 0)
        self.assertEqual(r["path"], [["2020-01-30", 100.0], ["2020-02-27", 101.0], ["2020-03-26", 102.0]])

    def test_as_of_and_compare(self):
        d = self._load("TESTB", FakeFred())
        val = lambda day: {o["date"]: o["value"] for o in V.as_of(d, day)}
        self.assertEqual(val("2019-12-31"), {})
        self.assertEqual(val("2020-02-01"), {"2019-07-01": 99.0, "2019-10-01": 100.0})
        self.assertEqual(val("2020-02-26"), {"2019-07-01": 99.0, "2019-10-01": 100.0})  # realtime_end is inclusive
        self.assertEqual(val("2020-03-01")["2019-10-01"], 101.0)
        self.assertEqual(val("2020-05-01"), {"2019-07-01": 99.0, "2019-10-01": 102.0, "2020-01-01": 105.0})
        with mock.patch.object(config, "FRED_API_KEY", "k" * 32), mock.patch.object(V, "get_json", FakeFred()):
            c = V.h_compare({"a": "2020-02-01", "b": "2020-05-01"}, "FRED:TESTB")
            self.assertEqual((c["a_vintage"], c["b_vintage"]), ("2020-01-30", "2020-04-29"))
            rows = {r["date"]: r for r in c["rows"]}
            self.assertAlmostEqual(rows["2019-10-01"]["diff"], 2.0)
            self.assertIsNone(rows["2020-01-01"]["a"])
            self.assertEqual((c["stats"]["n_changed"], c["stats"]["only_b"]), (1, 1))
            a = V.h_asof({"date": "2020-03-01"}, "FRED:TESTB")
            self.assertEqual((a["vintage"], len(a["obs"]), a["known"]), ("2020-02-27", 2, True))
            v = V.h_vint({"asof": "2020-02-01,@2020-05-01"}, "FRED:TESTB")
            self.assertEqual(sorted(v["curves"]), ["2020-02-01", "2020-05-01"])
            self.assertEqual(v["coverage"]["first_vintage"], "2020-01-30")
            self.assertEqual(v["stats"]["n_revised"], 1)

    def test_cache_and_polite_refresh(self):
        fake = FakeFred()
        self._load("TESTC", fake)
        self._load("TESTC", fake)
        self.assertEqual(len([c for c in fake.calls if c[0] != "series"]), 2)  # second load served from cache
        meta = json.loads(store.kv_get("alfred:TESTC"))
        meta["epoch"] -= V.TTL + 1
        store.kv_set("alfred:TESTC", json.dumps(meta))
        fake.calls.clear()
        self._load("TESTC", fake)  # expired, but no new vintage: only the vintage list is re-read
        self.assertEqual([c[0] for c in fake.calls], ["series/vintagedates"])
        meta = json.loads(store.kv_get("alfred:TESTC"))
        meta["epoch"] -= V.TTL + 1
        store.kv_set("alfred:TESTC", json.dumps(meta))
        fake.calls.clear()
        fake.vd.append("2020-05-28")
        fake.runs = [*RUNS, ("2020-01-01", "106", "2020-05-28", "9999-12-31")]
        fake.runs[4] = ("2020-01-01", "105", "2020-04-29", "2020-05-27")
        d = self._load("TESTC", fake)
        self.assertIn("series/observations", [c[0] for c in fake.calls])
        self.assertEqual([r["value"] for r in d["runs"]["2020-01-01"]], [105.0, 106.0])

    def test_errors_keep_key_out_and_serve_cache(self):
        self._load("TESTD", FakeFred())
        meta = json.loads(store.kv_get("alfred:TESTD"))
        meta["epoch"] -= V.TTL + 1
        store.kv_set("alfred:TESTD", json.dumps(meta))
        boom = mock.Mock(side_effect=SourceError(V.SOURCE, "HTTP 429", 429))
        d = self._load("TESTD", boom)
        self.assertTrue(d["stale"])
        self.assertIn("120", d["error"])
        self.assertEqual(len(d["runs"]), 3)  # cached history still served
        with mock.patch.object(config, "FRED_API_KEY", "secretkey123"), \
                mock.patch.object(V, "get_json", side_effect=SourceError(V.SOURCE, "HTTP 400", 400)):
            with self.assertRaises(SourceError) as cm:
                V.vintage_dates("NOPE")
        self.assertIn("NOPE", str(cm.exception))
        self.assertNotIn("secretkey123", str(cm.exception))

    def test_missing_key_explained(self):
        with mock.patch.object(config, "FRED_API_KEY", None):
            with self.assertRaises(SourceError) as cm:
                V.alfred_refresh("NOKEY", 10)
            self.assertIn("FRED_API_KEY", str(cm.exception))
            d = V.h_vint({}, "FRED:NOKEY2")
        self.assertEqual((d["kind"], d["revisions"]), ("alfred", []))
        self.assertIn("FRED_API_KEY", d["error"])

    def test_throttle_registered(self):
        self.assertEqual(net.MIN_INTERVAL[V.SOURCE], 0.5)  # 120 requests/minute per key


# ------------------------------------------------------------------ local capture

class CaptureTest(unittest.TestCase):
    def setUp(self):
        _reset()

    def test_record_runs_revisions_and_as_of(self):
        sid = "SGS:90001"
        s1 = V.record_vintage(sid, [{"date": "2025-10-01", "value": 1.0}, {"date": "2025-11-01", "value": 2.0}], T1)
        self.assertEqual((s1["new"], s1["revised"]), (2, 0))
        s2 = V.record_vintage(sid, [("2025-10-01", 1.0), ("2025-11-01", "2.5"), ("2025-12-01", 3.0)], T2)
        self.assertEqual((s2["new"], s2["revised"], s2["unchanged"]), (1, 1, 1))
        s3 = V.record_vintage(sid, [("2025-11-01", 2.0), ("2025-12-01", 3.0), ("2026-01-01", None)], T3)
        self.assertEqual((s3["revised"], s3["unchanged"], s3["n_obs"]), (1, 1, 2))  # reverted value = new run
        old = V.record_vintage(sid, [("2025-11-01", 9.0)], "2026-01-01T00:00:00+00:00")
        self.assertEqual(old["ignored"], 1)  # older than what is known
        d = _d(sid)
        self.assertEqual(d["kind"], "capture")
        self.assertEqual([r["value"] for r in d["runs"]["2025-11-01"]], [2.0, 2.5, 2.0])
        self.assertEqual(d["runs"]["2025-10-01"][0]["last_seen"], T2)  # unchanged value: last_seen moved
        revs = {r["date"]: r for r in V.revisions(d)}
        self.assertEqual((revs["2025-11-01"]["n_revisions"], revs["2025-11-01"]["last_revised"]), (2, "2026-03-10"))
        self.assertAlmostEqual(revs["2025-11-01"]["delta"], 0.0)
        self.assertFalse(revs["2025-10-01"]["seen_at_release"])  # in the very first capture
        self.assertTrue(revs["2025-12-01"]["seen_at_release"])   # newer than the previous capture, 31 days later
        self.assertEqual(d["vintages"], ["2026-01-10", "2026-02-10", "2026-03-10"])
        val = lambda day: {o["date"]: o["value"] for o in V.as_of(d, day)}
        self.assertEqual(val("2026-01-09"), {})
        self.assertEqual(val("2026-01-10"), {"2025-10-01": 1.0, "2025-11-01": 2.0})
        self.assertEqual(val("2026-02-15"), {"2025-10-01": 1.0, "2025-11-01": 2.5, "2025-12-01": 3.0})
        self.assertEqual(val("2026-12-31")["2025-11-01"], 2.0)
        caps = V._captures(sid)
        self.assertEqual([(c["n_new"], c["n_revised"]) for c in caps], [(2, 0), (1, 1), (0, 1)])  # the stale fetch is not a capture

    def test_release_needs_recent_previous_capture(self):
        sid = "SGS:90002"
        V.record_vintage(sid, [("2025-01-01", 1.0)], T1)
        V.record_vintage(sid, [("2025-01-01", 1.0), ("2025-02-01", 2.0)], "2026-06-10T12:00:00+00:00")  # 5 months later
        revs = {r["date"]: r for r in V.revisions(_d(sid))}
        self.assertFalse(revs["2025-02-01"]["seen_at_release"])

    def test_wrap_backfills_then_captures_revision(self):
        sid, conn = "SGS:90003", store.db()
        conn.executemany("INSERT OR REPLACE INTO macro_obs VALUES (?,?,?,?,?)",
                         [(sid, f"2025-{m:02d}-01", float(m), "BCB SGS", T1) for m in range(1, 7)])
        conn.commit()

        def fetch(s, years):  # what bcb.series does: overwrite the cache, return the fresh window
            c = store.db()
            c.executemany("INSERT OR REPLACE INTO macro_obs VALUES (?,?,?,?,?)",
                          [(s, f"2025-{m:02d}-01", float(m) + (0.5 if m == 6 else 0), "BCB SGS", T2) for m in range(1, 8)])
            c.commit()
            return {"id": s, "freq": "M", "source": "BCB SGS", "ingested_at": T2,
                    "obs": store.rows("SELECT date, value FROM macro_obs WHERE series=? ORDER BY date", (s,))}

        wrapped = V.wrap(fetch)
        self.assertIs(V.wrap(wrapped), wrapped)
        out = wrapped(sid, 5)
        self.assertEqual(out["id"], sid)
        d = _d(sid)
        self.assertEqual([r["value"] for r in d["runs"]["2025-06-01"]], [6.0, 6.5])  # cached value kept as first vintage
        self.assertEqual([(c["origin"], c["fetched_at"]) for c in d["captures"]], [("cache", T1), ("capture", T2)])
        with mock.patch.object(V, "record_vintage", wraps=V.record_vintage) as rec:
            wrapped(sid, 5)
            V._memo.clear()
            wrapped(sid, 5)  # also skipped after a restart: the capture log knows this fetch
        rec.assert_not_called()

    def test_skips_fixings_daily_fixtures_and_never_raises(self):
        V.capture({"id": "FRED:XYZ", "freq": "M", "ingested_at": T1, "obs": [{"date": "2025-01-01", "value": 1}]})
        V.capture({"id": "SGS:90004", "freq": "D", "ingested_at": T1, "obs": [{"date": "2025-01-01", "value": 1}]})
        V.capture({"id": "PTAX:EUR", "ingested_at": T1, "obs": [{"date": "2025-01-01", "value": 1}]})
        for sid in ("FRED:XYZ", "SGS:90004", "PTAX:EUR"):
            self.assertIsNone(store.one("SELECT 1 AS x FROM vintage_obs WHERE sid=?", (sid,)))
        with mock.patch.object(config, "MODE", "fixtures"):
            V.capture({"id": "SGS:90005", "freq": "M", "ingested_at": T1, "obs": [{"date": "2025-01-01", "value": 1}]})
        self.assertIsNone(store.one("SELECT 1 AS x FROM vintage_obs WHERE sid='SGS:90005'"))
        bad = {"id": "SGS:90006", "freq": "M", "ingested_at": T1, "obs": [{"value": 1}]}
        with mock.patch("traceback.print_exc"):
            self.assertIs(V.capture(bad), bad)  # malformed input is logged, not raised

    def test_handler_capture_series(self):
        sid = "SGS:90007"
        V.record_vintage(sid, [("2025-01-01", 1.0), ("2025-02-01", 2.0)], T1)

        def fake(s, years):
            return {"id": s, "label": "Teste", "unit": "%", "freq": "M", "source": "BCB SGS", "ingested_at": T2,
                    "obs": [{"date": "2025-01-01", "value": 1.2}, {"date": "2025-02-01", "value": 2.0}, {"date": "2025-03-01", "value": 3.0}]}

        with mock.patch.object(V, "_series_fn", return_value=fake):
            d = V.h_vint({"years": "40", "asof": "2026-01-31"}, "sgs%3A90007")
            self.assertEqual((d["id"], d["kind"], d["label"], d["unit"]), (sid, "capture", "Teste", "%"))
            self.assertEqual(d["coverage"]["since"], "2026-01-10")
            self.assertEqual(d["coverage"]["n_captures"], 2)
            self.assertIn("2026-01-10", d["note"][0])
            r = {x["date"]: x for x in d["revisions"]}
            self.assertEqual((r["2025-01-01"]["first"], r["2025-01-01"]["latest"], r["2025-01-01"]["n_revisions"]), (1.0, 1.2, 1))
            self.assertAlmostEqual(r["2025-01-01"]["delta_pct"], 20.0)
            self.assertEqual(len(d["curves"]["2026-01-31"]["obs"]), 2)
            self.assertEqual(d["stats"]["n_revised"], 1)
            s = V.series_asof(sid, "2026-01-31", 40)
            self.assertEqual(([o["value"] for o in s["obs"]], s["vintage"]), ([1.0, 2.0], "2026-01-10"))
            self.assertEqual(V.series_asof(sid, "2020-01-01", 40)["obs"], [])
            self.assertIn("2026-01-10", V.series_asof(sid, "2020-01-01", 40)["error"])

        def fake_daily(s, years):
            return {"id": s, "label": "Selic", "freq": "D", "source": "BCB SGS", "ingested_at": T2,
                    "obs": [{"date": f"2025-01-{d:02d}", "value": 10.0} for d in range(1, 20)]}

        with mock.patch.object(V, "_series_fn", return_value=fake_daily):
            daily = V.h_vint({}, "SGS:90008")
        self.assertEqual((daily["kind"], daily["revisions"]), ("none", []))
        self.assertIn("diária", daily["note"][0])
        self.assertEqual(V.h_vint({}, "PTAX:EUR")["kind"], "none")

    def test_validation_and_index(self):
        self.assertRaises(ValueError, V.h_asof, {"date": "31/01/2026"}, "SGS:433")
        self.assertRaises(ValueError, V.norm_sid, "GDPC1")
        self.assertRaises(ValueError, V._years, {"years": "abc"})
        self.assertEqual((V._years({"years": "MAX"}), V._years({"years": "5Y"}), V._years({})), (80, 5, 10))
        V.record_vintage("SGS:90009", [("2025-01-01", 1.0)], T1)
        idx = V.h_index({})
        self.assertIn("SGS:90009", [r["sid"] for r in idx["captured"]])
        self.assertIn("fred_key", idx)


class RoutesTest(unittest.TestCase):
    def test_patterns(self):
        def match(path):
            for pat, fn in V.ROUTES_GET:
                m = re.match(pat, path)
                if m:
                    return fn, m.groups()
            return None, ()
        self.assertEqual(match("/api/vint")[0], V.h_index)
        self.assertEqual(match("/api/vint/FRED:GDPC1"), (V.h_vint, ("FRED:GDPC1",)))
        self.assertEqual(match("/api/vint/SGS%3A433/asof"), (V.h_asof, ("SGS%3A433",)))
        self.assertEqual(match("/api/vint/IMF:NGDP_RPCH.BRA/compare"), (V.h_compare, ("IMF:NGDP_RPCH.BRA",)))


if __name__ == "__main__":
    unittest.main()
