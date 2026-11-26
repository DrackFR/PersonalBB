"""ASK exposure policy, round 2: personal data that public routes used to carry — saved CIX custom indices read by
name through market routes, the B3 IV watch list in HIVG (and the B3 IV snapshots VCON / OBT read from it), the AIR
watch flags — stays out unless the user allowed it. Synthetic rows only, no network, no model."""

from _isolation import TMP as _TMP  # noqa: F401  (must come before personalbb_worker)

import json
import time
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import ai, ai_exposure as X, aircraft, app, customindex, ecst, globalseries, ivhist, store

NAME = "ZZPROBE"
DATES = [(date(2024, 1, 2) + timedelta(days=i)).isoformat() for i in range(400)]
LEVELS = [100.0 + i * 0.123456 for i in range(400)]


def _levels(name):
    return {"name": NAME, "version": 1, "dates": DATES, "levels": LEVELS, "label": f"{NAME} (CIX equal)",
            "ingested_at": "2026-11-09T00:00:00Z", "stale": False}


class CustomIndexByName(unittest.TestCase):
    """A saved CIX is a price series every market route can read: NAME.CIX or CIX:NAME."""

    def setUp(self):
        customindex.cases.save(NAME, {"members": ["PETR4", "VALE3"], "method": "equal"})
        self.patch = mock.patch.object(customindex, "levels", _levels)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        customindex.cases.delete(NAME)

    def test_market_routes_naming_a_custom_index_need_permission(self):
        paths = (f"/api/prices/{NAME}.CIX", f"/api/tr/{NAME}.CIX", f"/api/tra?tickers={NAME}.CIX",
                 f"/api/series/CIX:{NAME}", f"/api/series/cix%3A{NAME.lower()}", f"/api/series/CIX%3a{NAME}",
                 f"/api/portopt?tickers={NAME}.CIX,PETR4", f"/api/btst?tickers=PETR4,{NAME}.cix",
                 f"/api/vtgt?tickers={NAME}.CIX:50", f"/api/beta/{NAME}.CIX", f"/api/garch/{NAME}.CIX",
                 f"/api/tra?tickers={NAME}%252ECIX",  # decoded again by a handler
                 f"/api/tra?tickers={NAME}.c%C4%B1x",  # dotless i: str.upper() makes it .CIX, as markets.route does
                 f"/api/tra?tickers=PETR4&bench=CIX%20:{NAME}")
        ran = []
        spy = [(p, (lambda f: (lambda q, *g: ran.append(1) or f(q, *g)))(fn)) for p, fn in app.ROUTES_GET]
        with mock.patch.object(app, "ROUTES_GET", spy):
            for p in paths:
                with self.assertRaises(PermissionError, msg=p) as cm:
                    ai.api_get(p, False)
                self.assertIn("Ajustes", str(cm.exception), p)
                self.assertIsNotNone(ai.route_allowed(p, {}, False), p)
        self.assertEqual(ran, [], "a handler ran for a request naming a custom index")

    def test_with_permission_the_levels_are_readable(self):
        for p in (f"/api/prices/{NAME}.CIX", f"/api/series/CIX:{NAME}"):
            self.assertIn("123.456", json.dumps(ai.api_get(p, True), default=str), p)
        self.assertEqual(ai.api_get(f"/api/tr/{NAME}.CIX", True)["name"], f"{NAME} (CIX equal)")

    def test_econ_search_drops_saved_index_names(self):
        def search(allow):
            with mock.patch.object(ecst, "sgs_search", return_value=[]), \
                    mock.patch.object(ecst, "ipea_search", return_value=[]), \
                    mock.patch.object(ecst, "fred_search", return_value=[]), \
                    mock.patch.object(globalseries, "PROVIDERS", {"CIX": "cix"}), \
                    mock.patch.object(ecst, "curated_search", return_value=[
                        {"id": "SGS:432", "name": "Selic ZZ", "source": "BCB SGS"}]):
                return ai.api_get("/api/econ?q=ZZ", allow)
        opened = search(True)
        self.assertIn(f"CIX:{NAME}", json.dumps(opened))  # the real CIX provider lists the saved index
        closed = search(False)
        self.assertNotIn(NAME, json.dumps(closed))
        self.assertEqual([r["id"] for r in closed["results"]], ["SGS:432"])  # public rows stay

    def test_a_public_result_naming_one_outside_a_list_is_refused(self):
        routes = [(r"^/api/markets/hours$", lambda q: {"top": f"{NAME}.CIX"})] + app.ROUTES_GET
        with mock.patch.object(app, "ROUTES_GET", routes):
            with self.assertRaises(PermissionError):
                ai.api_get("/api/markets/hours", False)
            self.assertEqual(ai.api_get("/api/markets/hours", True), {"top": f"{NAME}.CIX"})

    def test_hint_and_unrelated_text_are_not_custom_indices(self):
        self.assertFalse(X.mentions_custom_index('{"id": "CIX:<NOME>", "pt": "Índice customizado salvo no CIX"}'))
        self.assertFalse(X.references_custom_index("PETR4", "VIX", "^BVSP", "CIXA3", "MAXCIX:1"))
        self.assertTrue(X.references_custom_index("PETR4, x.cix"))

    def test_kv_rows_naming_a_custom_index(self):
        rows = {f"garch:v2:{NAME}.CIX:10": "{}", "regm:v2:abc": json.dumps({"ticker": f"{NAME}.CIX"}),
                "sgs:432": "1|2|3"}
        for k, v in rows.items():
            store.kv_set(k, v)
        try:
            def keys(allow):
                sql = "SELECT k FROM kv_public WHERE k IN (%s)" % ",".join(f"'{k}'" for k in rows)
                return {r[0] for r in ai.run_sql(sql, 300, allow)["rows"]}
            self.assertEqual(keys(False), {"sgs:432"})
            self.assertEqual(keys(True), set(rows))
        finally:
            for k in rows:
                store.db().execute("DELETE FROM kv WHERE k=?", (k,))
            store.db().commit()

    def test_kv_rows_keyed_by_the_users_universe_need_permission(self):
        # anomalies/RRG/ERA keys carry the W list joined by commas; pair scans sign it into the value
        rows = {"anom:v2:ZZW1,ZZW2,PETR4": "{}", "rrg:v1:IBOV:W:52:10:ZZW1,ZZW2": "{}",
                "era:v1:ZZW1,ZZW2:BR:0.2000:ledoit:0": "{}", "pairscan:v1:abc": json.dumps({"sig": "ZZW1"}),
                # the user's own designs: a HYPO run keeps its spec and text, an RBT key its rule set
                "hypo:v3:abc": json.dumps({"data": {"spec": {"subject": "ZZW1"}, "conditions_text": "ZZW2 cai 1%"}}),
                "rbt:v2:ZZW1:cash=1|ma=50": "{}",
                "sgs:432": "1|2|3"}
        for k, v in rows.items():
            store.kv_set(k, v)
        try:
            def keys(allow):
                sql = "SELECT k FROM kv_public WHERE k IN (%s)" % ",".join(f"'{k}'" for k in rows)
                return {r[0] for r in ai.run_sql(sql, 300, allow)["rows"]}
            self.assertEqual(keys(False), {"sgs:432"})
            self.assertEqual(keys(True), set(rows))
            n = ai.run_sql("SELECT count(*) FROM kv_public WHERE k LIKE 'anom:%' OR k LIKE 'rrg:%'", 300, False)
            self.assertEqual(n["rows"][0][0], 0)
        finally:
            for k in rows:
                store.db().execute("DELETE FROM kv WHERE k=?", (k,))
            store.db().commit()

class WatchLists(unittest.TestCase):
    """HIVG's B3 watch list (ivhist_watch) and AIR's (air_watch) behind public-looking routes."""

    def setUp(self):
        conn = ivhist._db()
        conn.execute("INSERT OR IGNORE INTO ivhist_watch VALUES (?,?)", ("ZZWATCH3", "2026-11-09"))
        conn.commit()
        aconn = aircraft._db()
        aconn.execute("INSERT OR REPLACE INTO air_watch (ident, kind, label, added_at) VALUES (?,?,?,?)",
                      ("abcdef", "icao24", "ZZPLANE", "2026-11-09"))
        aconn.commit()
        aircraft._watch_cache["idx"] = None

    def tearDown(self):
        ivhist._db().execute("DELETE FROM ivhist_watch WHERE underlying='ZZWATCH3'")
        ivhist._db().commit()
        aircraft._db().execute("DELETE FROM air_watch WHERE ident='abcdef'")
        aircraft._db().commit()
        aircraft._watch_cache["idx"] = None
        aircraft._cache.clear()

    def test_hivg_b3_needs_permission_and_never_runs_without_it(self):
        ran = []
        routes = [(p, (lambda q, *g: ran.append(g) or {}) if p == r"^/api/hivg/([A-Za-z0-9._^=\-]+)$" else fn)
                  for p, fn in app.ROUTES_GET]
        with mock.patch.object(app, "ROUTES_GET", routes):
            for p in ("/api/hivg/PETR4", "/api/hivg/ZZWATCH3", "/api/hivg/SPY", "/api/hivg/petr4"):
                with self.assertRaises(PermissionError, msg=p):
                    ai.api_get(p, False)
            self.assertEqual(ran, [])  # nothing added to ivhist_watch, no watch list returned
            for p in ("/api/hivg/SPY.US", "/api/hivg/AAPL.US"):  # the Cboe path: no watch list
                self.assertIsNone(ai.route_allowed(p, {}, False), p)
            for allow in (False, True):  # a paid brapi snapshot is a side effect: never
                self.assertIn("efeito colateral", ai.route_allowed("/api/hivg/PETR4?snapshot=1", {}, allow) or "")
            self.assertIsNone(ai.route_allowed("/api/hivg/PETR4", {}, True))
            self.assertIsNone(ai.route_allowed("/api/hivg", {}, False))

    def test_hivg_result_loses_the_watch_list_without_permission(self):
        out = {"kind": "b3", "ticker": "PETR4", "poller": {"running": True, "watched": ["ZZWATCH3"]}}
        pat = r"^/api/hivg/([A-Za-z0-9._^=\-]+)$"
        self.assertNotIn("ZZWATCH3", json.dumps(X.redact(pat, out, False)))
        self.assertTrue(X.redact(pat, out, False)["poller"]["running"])
        self.assertIn("ZZWATCH3", json.dumps(X.redact(pat, out, True)))

    def test_ivhist_tables_need_permission(self):
        for t in ("ivhist_watch", "ivhist_b3"):
            with self.assertRaises(PermissionError, msg=t):
                ai.run_sql(f"SELECT DISTINCT underlying FROM {t}", 10, False)
        self.assertIn("ZZWATCH3", json.dumps(ai.run_sql("SELECT underlying FROM ivhist_watch", 10, True)))

    def test_air_region_drops_watch_flags_without_permission(self):
        bbox = aircraft._snap(*aircraft._parse_bbox("-24,-47,-23,-46"))
        s, w, n, e = bbox
        rec = lambda ic, cs: {"icao24": ic, "callsign": cs, "lat": (s + n) / 2, "lon": (w + e) / 2,  # noqa: E731
                              "id_kind": "icao", "origin_country": "Brasil"}
        aircraft._cache[("adsblol", bbox)] = {
            "epoch": time.time(), "fetched_at": "2026-11-09T00:00:00Z", "feed_time": None, "bbox": bbox,
            "auth": "public", "aircraft": [rec("abcdef", "ZZ123"), rec("123456", "XX999")], "no_position": 0,
            "truncated": False}
        path = "/api/air/aircraft?bbox=-24,-47,-23,-46&src=adsblol"
        opened = ai.api_get(path, True)
        self.assertEqual({a["icao24"]: a["watched"] for a in opened["aircraft"]}, {"abcdef": True, "123456": False})
        closed = ai.api_get(path, False)
        self.assertEqual(len(closed["aircraft"]), 2)  # the public positions stay
        self.assertTrue(all("watched" not in a for a in closed["aircraft"]))


def _closes(ticker):
    """Synthetic adjusted closes for every ticker (weekdays up to yesterday, ~1.4 years)."""
    out, d, i = {}, date.today() - timedelta(days=520), 0
    while d < date.today():
        if d.weekday() < 5:
            out[d.isoformat()] = 20.0 * (1 + 0.01 * ((i * 7919) % 13 - 6) / 6) * (1 + i * 0.0004)
            i += 1
        d += timedelta(days=1)
    return out, "SYNTH"


class B3IVSnapshots(unittest.TestCase):
    """HIVG's B3 ATM-IV snapshots (ivhist_b3) exist only for watched underlyings, so whatever reads them (VCON's
    implied point, OBT vol=iv) must not tell a watched B3 name from an unwatched one without the user's permission."""

    WATCHED, OTHER = "ZZWATCH3", "ZZOTHER3"
    VCON = r"^/api/vcon/([A-Za-z0-9._^=\-]+)$"
    OBT = r"^/api/obt/([A-Za-z0-9.\-]+)$"

    def setUp(self):
        conn = ivhist._db()
        conn.execute("INSERT OR IGNORE INTO ivhist_watch VALUES (?,?)", (self.WATCHED, "2026-11-09"))
        self.snap_day = (date.today() - timedelta(days=3)).isoformat()
        conn.execute("INSERT OR REPLACE INTO ivhist_b3 (underlying, trade_date, spot, iv_front, du_front, iv_cm, method, "
                     "source, ingested_at) VALUES (?,?,?,?,?,?,?,?,?)",
                     (self.WATCHED, self.snap_day, 20.0, 0.4321, 15, 0.4321, "snapshot", "synthetic", "2026-11-09"))
        conn.commit()
        self.patch = mock.patch("personalbb_worker.stats_api.closes", _closes)
        self.patch.start()
        # VCON reads OHLC bars since W2-3 (range estimators); closes only here: flat bars, close-to-close cone
        self.patch_bars = mock.patch("personalbb_worker.volcones.ohlc_bars",
                                     lambda t: ([(d, None, None, None, c) for d, c in sorted(_closes(t)[0].items())], "test"))
        self.patch_bars.start()

    def tearDown(self):
        self.patch.stop()
        self.patch_bars.stop()
        conn = ivhist._db()
        conn.execute("DELETE FROM ivhist_watch WHERE underlying=?", (self.WATCHED,))
        conn.execute("DELETE FROM ivhist_b3 WHERE underlying=?", (self.WATCHED,))
        conn.commit()
        for t in (self.WATCHED, self.OTHER):
            store.db().execute("DELETE FROM kv WHERE k LIKE ?", (f"vcon:%:{t}:%",))
        store.db().commit()

    @staticmethod
    def _comparable(out):
        return {k: v for k, v in out.items() if k not in ("ticker", "computed_at", "cached")}

    def test_vcon_watched_and_unwatched_b3_names_look_alike_without_permission(self):
        closed = {t: ai.api_get(f"/api/vcon/{t}", False) for t in (self.WATCHED, self.OTHER)}
        self.assertEqual(self._comparable(closed[self.WATCHED]), self._comparable(closed[self.OTHER]))
        for out in closed.values():
            text = json.dumps(out, ensure_ascii=False)
            self.assertNotIn("HIVG (B3)", text)
            self.assertNotIn("43.21", text)
            self.assertNotIn("abra HIVG", text)
            self.assertEqual(out["implied"], [])
            self.assertTrue(out["windows"])  # the realised-vol cone stays public
        # lower case goes through the same B3 path
        self.assertEqual(self._comparable(ai.api_get(f"/api/vcon/{self.WATCHED.lower()}", False)),
                         self._comparable(closed[self.OTHER]))

    def test_vcon_shows_the_b3_iv_with_permission(self):
        opened = ai.api_get(f"/api/vcon/{self.WATCHED}", True)
        self.assertEqual([(p["source"], round(p["iv"], 2), p["date"]) for p in opened["implied"]],
                         [("HIVG (B3)", 43.21, self.snap_day)])
        other = ai.api_get(f"/api/vcon/{self.OTHER}", True)
        self.assertEqual(other["implied"], [])
        self.assertTrue(any("abra HIVG" in n for n in other["implied_notes"]))

    def test_vcon_redact_keeps_public_cboe_points_and_other_markets(self):
        out = {"ticker": "BOVA11", "implied": [{"source": "HIVG (B3)", "iv": 30.0}, {"source": "Cboe", "index": "VXEWZ"}],
               "implied_notes": [], "errors": ["IV: x"]}
        red = X.redact(self.VCON, out, False, ("BOVA11",))
        self.assertEqual(red["implied"], [{"source": "Cboe", "index": "VXEWZ"}])
        self.assertEqual(red["errors"], [])
        for t in ("SPY.US", "^BVSP"):  # Cboe / index paths never read HIVG's snapshots: unchanged
            us = {"ticker": t, "implied": [{"source": "Cboe", "index": "VIX"}], "implied_notes": ["n"], "errors": []}
            self.assertEqual(X.redact(self.VCON, us, False, (t,)), us)
        self.assertEqual(X.redact(self.VCON, out, True, ("BOVA11",)), out)

    def test_obt_vol_iv_on_b3_needs_permission_and_never_runs_without_it(self):
        ran = []
        routes = [(p, (lambda q, *g: ran.append(g) or {}) if p == self.OBT else fn) for p, fn in app.ROUTES_GET]
        with mock.patch.object(app, "ROUTES_GET", routes):
            reasons = set()
            for p in (f"/api/obt/{self.WATCHED}?vol=iv", f"/api/obt/{self.OTHER}?vol=iv",
                      f"/api/obt/{self.WATCHED.lower()}?vol=IV&strategy=straddle", f"/api/obt/{self.WATCHED}?vol=Iv"):
                with self.assertRaises(PermissionError, msg=p) as cm:
                    ai.api_get(p, False)
                reasons.add(str(cm.exception))
            self.assertEqual(len(reasons), 1, reasons)  # one refusal text: watched and unwatched look alike
            self.assertIn("vol=hv", reasons.pop())
            self.assertEqual(ran, [])
            for p in (f"/api/obt/{self.WATCHED}", f"/api/obt/{self.WATCHED}?vol=hv", "/api/obt/SPY.US?vol=iv"):
                self.assertIsNone(ai.route_allowed(p, {}, False), p)
            self.assertIsNone(ai.route_allowed(f"/api/obt/{self.WATCHED}?vol=iv", {}, True))
        self.assertTrue(X.listed(self.OBT, False))  # still in the catalogue (vol=hv is public)

    def test_obt_reads_the_b3_snapshots_with_permission(self):
        out = ai.api_get(f"/api/obt/{self.WATCHED}?vol=iv&r=0.1&period=1Y", True)
        self.assertEqual(out["vol_source"], "snapshots ATM IV locais (HIVG)")
        self.assertIn(0.4321, out["sigma"])
        hv = ai.api_get(f"/api/obt/{self.WATCHED}?vol=hv&r=0.1&period=1Y", False)  # public path still works
        self.assertNotIn(0.4321, hv["sigma"])
        self.assertNotIn("HIVG", json.dumps(hv, ensure_ascii=False))


class PaidJobsAndLocalPaths(unittest.TestCase):
    def test_obt_market_mode_is_refused_with_or_without_permission(self):
        for allow in (False, True):
            for p in ("/api/obt/PETR4?mode=market", "/api/obt/PETR4?mode=MARKET&vol=hv"):
                self.assertIsNotNone(ai.route_allowed(p, {}, allow), (p, allow))
        self.assertIsNone(ai.route_allowed("/api/obt/PETR4?mode=model", {}, False))
        self.assertIsNone(ai.route_allowed("/api/obt/PETR4", {}, False))

    def test_strategy_result_loses_its_local_path(self):
        out = {"strategy": {"id": "b:x"}, "code": "class A: pass", "path": "C:\\Users\\someone\\x.py"}
        seen = X.redact(r"^/api/algo/strategy$", out, False)
        self.assertNotIn("path", seen)
        self.assertEqual(seen["code"], out["code"])


class Registry(unittest.TestCase):
    def test_side_effect_and_redact_entries_are_registered_routes(self):
        registered = {p for p, _ in app.ROUTES_GET}
        for table in (X.SIDE_EFFECT_WHEN, X.REDACT, X.PUBLIC_WHEN):
            self.assertEqual([p for p in table if p not in registered], [])


if __name__ == "__main__":
    unittest.main()
