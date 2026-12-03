from _isolation import TMP as _TMP  # noqa: F401
# XL economics (xl_econ): ECO:<country>:<indicator> release and surprise fields, the ECO_* tables and the SERIES_*
# metadata fields, through the /api/xl handlers. SURP's store is seeded directly; CAL and the series are mocked.

import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from personalbb_worker import app, config, surprise, xl, xl_econ
from personalbb_worker.docviewer import Raw

TODAY = date.today()
IND = "BR:XLT"
SEC = "ECO:BR:XLT"


def iso(d: date, hh: int = 12) -> str:
    return datetime(d.year, d.month, d.day, hh, tzinfo=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def body(r) -> str:
    assert isinstance(r, Raw), r
    return r.body.decode("utf-8")


def event(key, day: date, country="BR", title=None, **kw):
    title = title or [f"{key} pt", f"{key} en"]
    return {"id": f"t:{key}:{day}", "key": key, "country": country, "date": day.isoformat(), "at": iso(day), "time_known": True,
            "title": title, "kind": "release", "importance": 2, "source": "TradingView", "ref": None, "consensus": None,
            "actual": None, "prior": None, **kw}


class Seeded(unittest.TestCase):
    """Twelve monthly releases of BR:XLT (30 days apart, the last one 30 days ago) and one in five days."""

    def setUp(self):
        self.conn = surprise._db()
        self.conn.execute("DELETE FROM surprise_consensus")
        self.conn.execute("DELETE FROM surprise_release")
        self.days = [TODAY - timedelta(days=30 * k) for k in range(12, 0, -1)]
        for i, d in enumerate(self.days):
            actual = 0.30 + 0.01 * i + (0.05 if i % 2 else -0.03)   # consensus 0.30 + 0.01 i: surprise +0.05 / −0.03
            prior = None if i == 0 else round(0.30 + 0.01 * (i - 1) + (0.05 if (i - 1) % 2 else -0.03) + (0.02 if i == 11 else 0), 6)
            self.release(d, round(actual, 6), prior, 0.30 + 0.01 * i, f"{d.month:02d}/{d.year}")
        self.next_day = TODAY + timedelta(days=5)
        self.release(self.next_day, None, round(0.30 + 0.11 + 0.05, 6), 0.47, "next", origin="capture")
        self.conn.commit()

    def release(self, d: date, actual, prior, consensus, ref, origin="backfill:focus"):
        rid = f"{IND}@{d.isoformat()}"
        self.conn.execute(
            "INSERT INTO surprise_release (rid, indicator, country, title_pt, title_en, date, release_at, cutoff_at, ref, importance, "
            "cal_id, actual, actual_unit, prior, prior_unit, first_seen, last_seen) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (rid, IND, "BR", "Teste XL", "XL test", d.isoformat(), iso(d), iso(d), ref, 3, None, actual, "% a.m.", prior, "% a.m.",
             iso(d), iso(d)))
        seen = iso(d - timedelta(days=2))
        self.conn.execute("INSERT INTO surprise_consensus VALUES (?,?,?,?,?,?,?,?,?,?)",
                          (rid, "Focus", consensus, "% a.m.", seen, seen, 1, origin, None, None))

    def bdp(self, fld, **q):
        return xl.h_bdp({"sec": SEC, "fld": fld, "fmt": "json", **q})


class IdsTest(unittest.TestCase):
    def test_parse_and_back(self):
        self.assertEqual(xl_econ.parse("ECO:BR"), ("BR", None))
        self.assertEqual(xl_econ.parse("eco:br:ipca"), ("BR", "BR:IPCA"))
        self.assertEqual(xl_econ.parse("ECO:US:TV:NONFARM-PAYROLLS"), ("US", "US:tv:nonfarm-payrolls"))
        self.assertEqual(xl_econ.sec_of("US:tv:nonfarm-payrolls"), "ECO:US:TV:NONFARM-PAYROLLS")
        self.assertEqual(xl_econ.parse(xl_econ.sec_of("BR:COPOM_X")), ("BR", "BR:COPOM_X"))
        for bad in ("ECO", "ECO:", "ECO:US:TV", "SGS:1"):
            with self.assertRaises(xl.XLError):
                xl_econ.parse(bad)

    def test_securities_and_kinds(self):
        self.assertEqual(xl.classify(xl.norm_sec("eco:br:ipca")), "eco")
        long = "ECO:US:TV:" + "A-" * 29 + "B"   # a 59-character title slug
        self.assertEqual(xl.norm_sec(long.lower()), long)
        self.assertEqual(xl.norm_sec("dbn:imf/weo:2024-04/bra.ngdp_rpch"), "DBN:IMF/WEO:2024-04/BRA.NGDP_RPCH")
        self.assertEqual(xl.classify("DBN:IMF/WEO:2024-04/BRA.NGDP_RPCH"), "ser")
        self.assertEqual(xl.classify("WB:NY.GDP.MKTP.CD.BRA"), "ser")
        for bad in ("PETR4/X", "XYZ:A/B", "SGS:4 3;2"):
            with self.assertRaises(xl.XLError):
                xl.classify(xl.norm_sec(bad))

    def test_future_relative_dates(self):
        t = date(2026, 1, 31)
        self.assertEqual(xl.parse_date("+30D", t), date(2026, 3, 2))
        self.assertEqual(xl.parse_date("+1M", t), xl._add_months(t, 1))
        self.assertEqual(xl.parse_date("-2W", t), date(2026, 1, 17))

    def test_catalogue(self):
        by_id, alias = xl._index()
        for fid in xl_econ.FIELDS:
            self.assertTrue(by_id[fid]["bdp"], fid)
            self.assertEqual(by_id[fid]["kinds"], ["eco"])
        for fid in ("ECO_RELEASES", "ECO_CALENDAR", "ECO_INDICATORS"):
            self.assertTrue(by_id[fid]["bds"] and not by_id[fid]["bdp"], fid)
        self.assertEqual({f for f in by_id if by_id[f]["bdh"] and f.startswith("ECO_")},
                         {"ECO_SURVEY", "ECO_ACTUAL", "ECO_PRIOR", "ECO_REVISED", "ECO_SURPRISE", "ECO_SURPRISE_Z"})
        self.assertEqual((alias["SURPRISE"], alias["SERIES_TITLE"], alias["SERIES_LAST_DT"], alias["FREQ"]),
                         ("ECO_SURPRISE", "NAME", "PX_DATE", "SERIES_FREQ"))
        ids = [f["id"] for f in xl.catalogue()]
        names = ids + [a for f in xl.catalogue() for a in f["aliases"]]
        self.assertEqual(len(names), len(set(names)), "a field id or alias is defined twice")
        self.assertIn("ECO_SURPRISE", body(xl.h_flds({"q": "surpresa"})))


class ReleaseFieldsTest(Seeded):
    def test_latest_release(self):
        d = self.bdp("ECO_NAME,ECO_COUNTRY,ECO_RELEASE_DT,ECO_RELEASE_TIME,ECO_PERIOD,ECO_SURVEY,ECO_SURVEY_SOURCE,ECO_ACTUAL,"
                     "ECO_PRIOR,ECO_SURPRISE,ECO_RELEVANCE,ECO_UNIT")
        v, last = d["values"], self.days[-1]
        self.assertEqual((d["kind"], d["errors"]), ("eco", {}))
        self.assertEqual((v["ECO_NAME"], v["ECO_COUNTRY"], v["ECO_RELEASE_DT"]), ("Teste XL", "BR", last.isoformat()))
        self.assertEqual((v["ECO_RELEASE_TIME"], v["ECO_PERIOD"]), (iso(last), f"{last.month:02d}/{last.year}"))
        self.assertEqual((v["ECO_SURVEY_SOURCE"], v["ECO_RELEVANCE"], v["ECO_UNIT"]), ("Focus", 4, "% a.m."))
        self.assertAlmostEqual(v["ECO_SURVEY"], 0.41)
        self.assertAlmostEqual(v["ECO_ACTUAL"], 0.46)
        self.assertAlmostEqual(v["ECO_SURPRISE"], 0.05)
        self.assertAlmostEqual(v["ECO_PRIOR"], 0.39)   # the previous actual (0.37) as revised when this one came out
        self.assertEqual(self.bdp("ECO_NAME", lang="en")["values"]["ECO_NAME"], "XL test")

    def test_standardised_surprise_uses_earlier_releases_only(self):
        rows = surprise.history(self.conn, IND)
        z = self.bdp("ECO_SURPRISE_Z")["values"]["ECO_SURPRISE_Z"]
        self.assertAlmostEqual(z, rows[11]["z"])
        earlier = [0.05 if i % 2 else -0.03 for i in range(11)]
        self.assertAlmostEqual(z, 0.05 / surprise.sample_sd(earlier))
        self.assertIsNone(rows[7]["z"])  # fewer than MIN_N earlier surprises
        self.assertEqual(self.bdp("ECO_SURPRISE_Z", asof=self.days[7].isoformat())["values"]["ECO_SURPRISE_Z"], None)

    def test_revised_is_the_prior_of_the_next_release(self):
        v = self.bdp("ECO_ACTUAL,ECO_REVISED", asof=self.days[10].isoformat())["values"]
        self.assertAlmostEqual(v["ECO_ACTUAL"], 0.37)
        self.assertAlmostEqual(v["ECO_REVISED"], 0.39)
        self.assertAlmostEqual(self.bdp("ECO_REVISED")["values"]["ECO_REVISED"], 0.46)  # unrevised: next prior = actual
        rows = [{"date": "2026-01-10", "actual": 1.0, "actual_unit": "%"},
                {"date": "2026-09-10", "actual": 2.0, "actual_unit": "%", "prior": 1.5, "prior_unit": "%"},
                {"date": "2026-09-20", "actual": 3.0, "actual_unit": "mil", "prior": 2.5, "prior_unit": "%"}]
        xl_econ.add_revised(rows)
        self.assertEqual([r["revised"] for r in rows], [None, 2.5, None])  # a missed release is not a revision

    def test_revised_prefers_the_revised_prior_of_the_next_release(self):
        # SURP keeps the pre-release prior and a later revision apart; the calendar event carries `revised`
        rows = [{"date": "2026-08-10", "actual": 1.0, "actual_unit": "%"},
                {"date": "2026-09-10", "actual": 2.0, "actual_unit": "%", "prior": 1.0, "prior_unit": "%",
                 "prior_revised": 1.2, "prior_revised_unit": "%"},
                {"date": "2026-10-10", "actual": 3.0, "actual_unit": "%", "prior": 2.0, "prior_unit": "%",
                 "prior_revised": 2100.0, "prior_revised_unit": "mil"},   # another unit: the prior answers
                {"date": "2026-11-10", "actual": None, "actual_unit": None, "prior": 3.0, "prior_unit": "%",
                 "prior_revised": None, "prior_revised_unit": None}]
        xl_econ.add_revised(rows)
        self.assertEqual([r["revised"] for r in rows], [1.2, 2.0, 3.0, None])
        e = event("XLT", TODAY, prior={"value": 0.4, "unit": "% a.m."}, revised={"value": 0.42, "unit": "% a.m."})
        row = xl_econ.event_row(e)
        self.assertEqual((row["prior"], row["prior_revised"], row["prior_revised_unit"]), (0.4, 0.42, row["prior_unit"]))
        self.assertIsNone(xl_econ.event_row(event("XLT", TODAY))["prior_revised"])

    def test_relevance_preserves_calendar_bars_in_surp(self):
        release = event("XLT", self.days[-1], importance=3, relevance=1)
        surprise._upsert_release(self.conn, release, iso(TODAY))
        release.pop("relevance")
        surprise._upsert_release(self.conn, release, iso(TODAY))
        self.conn.commit()
        self.assertEqual(self.bdp("ECO_RELEVANCE")["values"]["ECO_RELEVANCE"], 1)

    def test_next_release_from_the_store_without_reading_cal(self):
        with mock.patch.object(xl_econ, "calendar", side_effect=AssertionError("CAL must not be read")):
            v = self.bdp("ECO_NEXT_DT,ECO_NEXT_TIME,ECO_NEXT_LOCAL,ECO_NEXT_SURVEY,ECO_NEXT_PERIOD")["values"]
        self.assertEqual((v["ECO_NEXT_DT"], v["ECO_NEXT_TIME"], v["ECO_NEXT_PERIOD"]),
                         (self.next_day.isoformat(), iso(self.next_day), "next"))
        self.assertAlmostEqual(v["ECO_NEXT_SURVEY"], 0.47)
        local = datetime.fromisoformat(iso(self.next_day).replace("Z", "+00:00")).astimezone()
        self.assertEqual(v["ECO_NEXT_LOCAL"], local.strftime("%Y-%m-%d %H:%M"))

    def test_next_release_comes_from_cal_when_the_store_has_none(self):
        self.conn.execute("DELETE FROM surprise_release WHERE date>?", (TODAY.isoformat(),))
        self.conn.commit()
        nxt = TODAY + timedelta(days=9)
        cal = {"events": [event("XLT", nxt, consensus={"value": 0.5, "unit": "%", "source": "TradingView"}),
                          event("OTHER", nxt)]}
        with mock.patch.object(xl_econ, "calendar", return_value=cal) as c:
            v = self.bdp("ECO_NEXT_DT,ECO_NEXT_SURVEY,ECO_ACTUAL")["values"]
        self.assertEqual((v["ECO_NEXT_DT"], v["ECO_NEXT_SURVEY"]), (nxt.isoformat(), 0.5))
        self.assertAlmostEqual(v["ECO_ACTUAL"], 0.46)
        self.assertEqual(c.call_args[0], ("BR", TODAY - timedelta(days=xl_econ.CAL_BACK), TODAY + timedelta(days=xl_econ.CAL_AHEAD)))
        old = TODAY - timedelta(days=45)  # a past CAL row never rewrites the stored history
        with mock.patch.object(xl_econ, "calendar", return_value={"events": [event("XLT", old, actual={"value": 9, "unit": "% a.m."})]}):
            d = xl.h_bds({"sec": SEC, "fld": "ECO_RELEASES", "fmt": "json"})
        self.assertEqual((d["count"], d["from_calendar_only"]), (12, 0))
        with mock.patch.object(xl_econ, "calendar", side_effect=RuntimeError("fonte fora do ar")):
            self.assertEqual(self.bdp("ECO_NEXT_DT,ECO_ACTUAL")["values"]["ECO_NEXT_DT"], None)

    def test_indicator_only_in_cal(self):
        past, nxt = TODAY - timedelta(days=4), TODAY + timedelta(days=3)
        cal = {"events": [
            event(None, past, "JP", ["Tankan", "Tankan"], actual={"value": 12, "unit": "pts"}, prior={"value": 10, "unit": "pts"},
                  consensus={"value": 11, "unit": "pts", "source": "TradingView"}, ref="Q3"),
            event(None, nxt, "JP", ["Tankan", "Tankan"], consensus={"value": 13, "unit": "pts", "source": "TradingView"})]}
        with mock.patch.object(xl_econ, "calendar", return_value=cal) as c:
            d = xl.h_bdp({"sec": "ECO:JP:TV:TANKAN", "fmt": "json",
                          "fld": "ECO_ACTUAL,ECO_SURVEY,ECO_SURPRISE,ECO_SURPRISE_Z,ECO_PERIOD,ECO_NEXT_DT,ECO_UNIT"})
        self.assertEqual(c.call_args[0][0], "JP")
        self.assertEqual(d["values"], {"ECO_ACTUAL": 12.0, "ECO_SURVEY": 11.0, "ECO_SURPRISE": 1.0, "ECO_SURPRISE_Z": None,
                                       "ECO_PERIOD": "Q3", "ECO_NEXT_DT": nxt.isoformat(), "ECO_UNIT": "pts"})
        with mock.patch.object(xl_econ, "calendar", return_value={"events": []}):
            self.assertTrue(body(xl.h_bdp({"sec": "ECO:JP:TV:NADA", "fld": "ECO_ACTUAL"})).startswith("#N/A sem divulgações de ECO:JP:TV:NADA"))

    def test_units_must_agree_for_a_surprise(self):
        e = event("X", TODAY - timedelta(days=1), actual={"value": 210, "unit": "mil"}, consensus={"value": 0.2, "unit": "%"})
        self.assertIsNone(xl_econ.event_row(e)["s"])
        e = event("X", TODAY - timedelta(days=1), actual={"value": 0.14, "unit": "%"}, consensus={"value": 0.25, "unit": "% m/m"})
        self.assertEqual(xl_econ.event_row(e)["s"], -0.11)  # no binary-fraction noise in the cell

    def test_us_official_release_without_the_fred_key(self):
        with mock.patch.object(xl_econ, "calendar", return_value={"events": []}), mock.patch.object(config, "FRED_API_KEY", ""):
            out = body(xl.h_bdp({"sec": "ECO:US:CPI", "fld": "ECO_ACTUAL"}))
        self.assertIn("chave gratuita do FRED", out)
        self.assertIn("ECO:US:TV:", out)

    def test_calendar_window_is_shared_for_a_short_time(self):
        from personalbb_worker import econcal
        xl_econ._cal_memo.clear()
        a, b = TODAY - timedelta(days=1), TODAY + timedelta(days=1)
        with mock.patch.object(econcal, "h_calendar", side_effect=lambda q: {"events": [], "q": q}) as h:
            first = xl_econ.calendar("JP", a, b)
            self.assertIs(xl_econ.calendar("JP", a, b), first)
            xl_econ.calendar("BR", a, b)
            self.assertEqual(h.call_count, 2)
            self.assertEqual(first["q"], {"from": a.isoformat(), "to": b.isoformat(), "region": "GLOBAL", "countries": "JP", "feeds": "1"})
            with mock.patch.object(xl_econ, "CAL_TTL", -1):
                self.assertIsNot(xl_econ.calendar("JP", a, b), first)
        xl_econ._cal_memo.clear()

    def test_text_cells_and_errors(self):
        self.assertEqual(body(xl.h_bdp({"sec": SEC, "fld": "SURPRISE"})), "0.05")
        self.assertEqual(body(xl.h_bdp({"sec": SEC, "fld": "ECO_RELEASE_DT,ACTUAL", "dec": ","})), f"{self.days[-1]}\t0,46")
        self.assertIn("país ou região", body(xl.h_bdp({"sec": "ECO:BR", "fld": "ECO_ACTUAL"})))
        self.assertIn("não se aplica", body(xl.h_bdp({"sec": SEC, "fld": "PX_LAST"})))
        self.assertIn("não se aplica", body(xl.h_bdp({"sec": "PETR4", "fld": "ECO_ACTUAL"})))

    def test_history(self):
        d = xl.h_bdh({"sec": SEC, "fld": "ECO_ACTUAL,ECO_SURVEY,ECO_SURPRISE", "start": "-100D", "fmt": "json"})
        self.assertEqual(d["columns"], ["date", "ECO_ACTUAL", "ECO_SURVEY", "ECO_SURPRISE"])
        self.assertEqual([r[0] for r in d["rows"]], [x.isoformat() for x in self.days[-3:]])
        self.assertAlmostEqual(d["rows"][-1][3], 0.05)
        out = body(xl.h_bdh({"sec": SEC, "fld": "ECO_SURVEY", "start": "-10D", "end": "+30D"}))
        self.assertEqual(out, f"date\tECO_SURVEY\n{self.next_day}\t0.47")


class TablesTest(Seeded):
    def test_releases_table(self):
        d = xl.h_bds({"sec": SEC, "fld": "ECO_RELEASES", "fmt": "json"})
        self.assertEqual(d["columns"], xl_econ.REL_COLS)
        self.assertEqual((d["count"], d["sec"], d["name"], d["from_calendar_only"]), (13, SEC, "Teste XL", 0))
        last = dict(zip(d["columns"], d["rows"][-2]))
        self.assertEqual((last["date"], last["time_utc"], last["survey_source"], last["relevance"]),
                         (self.days[-1].isoformat(), iso(self.days[-1]), "Focus", 4))
        self.assertAlmostEqual(last["surprise"], 0.05)
        self.assertIsNotNone(last["surprise_z"])
        self.assertEqual(d["rows"][-1][5], None)  # the upcoming release has no actual
        cut = xl.h_bds({"sec": "br:xlt", "fld": "ECO_HISTORY", "start": "-70D", "end": "0", "fmt": "json"})
        self.assertEqual([r[0] for r in cut["rows"]], [x.isoformat() for x in self.days[-2:]])
        self.assertIn("pede um indicador", body(xl.h_bds({"sec": "ECO:BR", "fld": "ECO_RELEASES"})))

    def cal(self):
        last = self.days[-1]
        return {"countries": ["BR", "JP"], "sources": {"TradingView": {"error": None}, "ForexFactory": {"error": "HTTP 429"}},
                "events": [
                    event("XLT", last, actual={"value": 0.46, "unit": "% a.m."}, importance=3,
                          consensus={"value": 0.99, "unit": "% a.m.", "source": "TradingView"}),
                    event(None, last, "JP", ["Tankan", "Tankan"], actual={"value": 12, "unit": "pts"}, importance=1,
                          consensus={"value": 11, "unit": "pts", "source": "TradingView"}),
                    {**event("COPOM_ATA", last, importance=2), "kind": "minutes"}]}

    def test_calendar_table(self):
        with mock.patch.object(xl_econ, "calendar", return_value=self.cal()) as c:
            d = xl.h_bds({"sec": "ECO:GLOBAL", "fld": "ECO_CALENDAR", "start": "-40D", "end": "+5D", "fmt": "json"})
            self.assertEqual(c.call_args[0], ("GLOBAL", TODAY - timedelta(days=40), TODAY + timedelta(days=5)))
            high = xl.h_bds({"sec": "BR", "fld": "ECO_CALENDAR", "relevance": "3", "all": "1", "fmt": "json"})
            self.assertEqual(c.call_args[0], ("BR", TODAY - timedelta(days=3), TODAY + timedelta(days=21)))
            top = xl.h_bds({"sec": "BR", "fld": "ECO_CALENDAR", "relevance": "4", "all": "1", "fmt": "json"})
        self.assertEqual((d["columns"], d["count"], d["source_errors"]), (xl_econ.CAL_COLS, 2, {"ForexFactory": "HTTP 429"}))
        a, b = (dict(zip(d["columns"], r)) for r in d["rows"])
        self.assertEqual((a["indicator"], a["event"], a["relevance"], a["kind"]), (SEC, "XLT pt", 4, "release"))
        self.assertAlmostEqual(a["survey"], 0.41)      # SURP's pre-release snapshot, not the calendar's current figure
        self.assertAlmostEqual(a["surprise"], 0.05)
        self.assertIsNotNone(a["surprise_z"])
        self.assertEqual((b["indicator"], b["country"], b["surprise"], b["surprise_z"]), ("ECO:JP:TV:TANKAN", "JP", 1.0, None))
        self.assertEqual([r[d["columns"].index("kind")] for r in high["rows"]], ["release", "minutes"])
        self.assertEqual(top["count"], 1)
        with self.assertRaises(xl.XLError):
            xl_econ.bds_calendar({"sec": SEC})
        with self.assertRaises(xl.XLError):
            xl_econ.bds_calendar({"sec": "ECO:BR", "relevance": "9"})

    def test_calendar_fixture_end_to_end(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            d = xl.h_bds({"sec": "ECO:ALL", "fld": "ECO_CALENDAR", "fmt": "json"})
        self.assertTrue(d["fixture"] and d["rows"])
        self.assertTrue({r[4] for r in d["rows"]} <= {"ECO:BR:IPCA", "ECO:US:CPI"})

    def test_indicators(self):
        with mock.patch.object(xl_econ, "calendar", side_effect=AssertionError("CAL is not read for BR / US")):
            d = xl.h_bds({"sec": "ECO:ALL", "fld": "ECO_INDICATORS", "fmt": "json"})
        rows = {r[0]: dict(zip(d["columns"], r)) for r in d["rows"]}
        self.assertEqual(d["columns"], xl_econ.IND_COLS)
        self.assertEqual((rows["ECO:BR:IPCA"]["series"], rows["ECO:US:PAYROLL"]["series"], rows["ECO:BR:COPOM"]["series"]),
                         ("SGS:433", "FRED:PAYEMS", "SGS:432"))
        mine = rows[SEC]
        self.assertEqual((mine["releases"], mine["with_survey"], mine["first"], mine["last"], mine["name_en"]),
                         (13, 13, self.days[0].isoformat(), self.next_day.isoformat(), "XL test"))
        self.assertEqual([r[1] for r in d["rows"]], sorted(r[1] for r in d["rows"]))
        with mock.patch.object(xl_econ, "calendar", side_effect=AssertionError("CAL is not read for BR / US")):
            us = xl.h_bds({"sec": "us", "fld": "ECO_LIST", "relevance": "4", "fmt": "json"})
        self.assertTrue(us["rows"] and all(r[1] == "US" and r[4] == 4 for r in us["rows"]))
        with mock.patch.object(xl_econ, "calendar", return_value=self.cal()), \
                mock.patch.object(xl_econ, "countries", return_value=("JP",)):
            jp = xl.h_bds({"sec": "ECO:JP", "fld": "ECO_INDICATORS", "fmt": "json"})
        self.assertEqual([r[0] for r in jp["rows"]], ["ECO:JP:TV:TANKAN"])
        with mock.patch.object(xl_econ, "calendar", side_effect=RuntimeError("x")), \
                mock.patch.object(xl_econ, "countries", return_value=("JP",)), self.assertRaises(RuntimeError):
            xl.h_bds({"sec": "ECO:JP", "fld": "ECO_INDICATORS", "fmt": "json"})


class AddinTest(unittest.TestCase):
    def test_udfs(self):
        src = xl.ADDIN.read_bytes().decode("ascii")  # the VBA editor imports ANSI: the module stays ASCII
        for name in ("Function PBECO(", "Function PBECOH(", "Function PBECOCAL(", "Function PBECOLIST(", "Function PBECODATA(", "Function PBSERIES(",
                     "Function EcoSec(", 'Like "####-##-## ##:##"'):
            self.assertIn(name, src)
        by_id, alias = xl._index()
        default = "TITLE,SOURCE,UNIT,FREQ,SEASONAL_ADJ,LAST_OBS_DT,LAST_UPDATE,NEXT_RELEASE"
        self.assertIn(f'f = "{default}"', src)
        self.assertEqual([alias.get(n, n) for n in default.split(",")],
                         ["NAME", "SERIES_SOURCE", "UNIT", "SERIES_FREQ", "SERIES_SA", "PX_DATE", "SERIES_LAST_UPDATE", "SERIES_NEXT_RELEASE"])
        for n in ("SURVEY", "ACTUAL", "PRIOR", "REVISED", "SURPRISE", "SURPRISE_Z", "RELEASE_DT", "RELEASE_TIME", "RELEASE_LOCAL",
                  "REF_PERIOD", "RELEVANCE", "NEXT_DT", "NEXT_LOCAL", "NEXT_SURVEY"):  # the short names the module documents
            self.assertTrue(by_id[alias[n]]["bdp"], n)
        self.assertLess(max(len(line) for line in src.splitlines()), 200)


def monthly(n=8, label="IPCA mensal", **kw):
    obs = [{"date": xl._add_months(date(2026, 1, 1), i).isoformat(), "value": 0.3 + i / 100} for i in range(n)]
    return {"id": "SGS:433", "label": label, "unit": "% a.m.", "obs": obs, "source": "BCB SGS",
            "ingested_at": "2026-12-01T10:00:00Z", **kw}


class SeriesMetadataTest(Seeded):
    def meta(self, sec, fld, series):
        with mock.patch.object(app, "_series", return_value=series):
            return xl.h_bdp({"sec": sec, "fld": fld, "fmt": "json"})

    def test_title_source_unit_frequency_dates(self):
        d = self.meta("SGS:433", "SERIES_TITLE,SERIES_SOURCE,SERIES_UNIT,SERIES_FREQ,SERIES_LAST_DT,SERIES_FETCHED_AT,"
                                 "SERIES_SA,SERIES_LAST_UPDATE", monthly())
        self.assertEqual(d["errors"], {})
        self.assertEqual(d["values"], {"NAME": "IPCA mensal", "SERIES_SOURCE": "BCB SGS", "UNIT": "% a.m.", "SERIES_FREQ": "M",
                                       "PX_DATE": "2026-08-01", "SERIES_FETCHED_AT": "2026-12-01T10:00:00Z", "SERIES_SA": None,
                                       "SERIES_LAST_UPDATE": None})
        self.assertEqual(self.meta("SGS:1", "FREQ", monthly(freq="Trimestral"))["values"]["SERIES_FREQ"], "Q")
        self.assertEqual(self.meta("DBN:X/Y/Z", "FREQ,LAST_UPDATE", monthly(freq="a", indexed_at="2026-11-30T08:00:00Z"))["values"],
                         {"SERIES_FREQ": "A", "SERIES_LAST_UPDATE": "2026-11-30"})
        self.assertIn("não se aplica", body(xl.h_bdp({"sec": "PETR4", "fld": "SERIES_FREQ"})))

    def test_inferred_frequency(self):
        def dates(step, n=6):
            return [(date(2026, 1, 5) + timedelta(days=step * i)).isoformat() for i in range(n)]
        self.assertEqual([xl_econ.infer_freq(dates(s)) for s in (1, 7, 30, 91, 182, 365)], ["D", "W", "M", "Q", "S", "A"])
        self.assertIsNone(xl_econ.infer_freq(dates(30, 2)))

    def test_seasonal_adjustment(self):
        self.assertEqual(xl_econ.seasonal("PIB trimestral dessazonalizado"), "SA")
        self.assertEqual(xl_econ.seasonal("Unemployment rate, seasonally adjusted"), "SA")
        self.assertEqual(xl_econ.seasonal("Taxa de desocupação - sem ajuste sazonal"), "NSA")
        self.assertEqual(xl_econ.seasonal("Retail sales, not seasonally adjusted"), "NSA")
        self.assertIsNone(xl_econ.seasonal("Petrobras S.A. - produção"))
        self.assertEqual(self.meta("SGS:1", "SERIES_SA", monthly(label="Índice com ajuste sazonal"))["values"]["SERIES_SA"], "SA")

    def test_fred_needs_the_key_for_what_only_fred_knows(self):
        s = {**monthly(), "id": "FRED:CPIAUCSL", "source": "FRED"}
        info = {"frequency_short": "M", "seasonal_adjustment_short": "SA", "last_updated": "2026-11-13 07:44:03-06"}
        with mock.patch.object(config, "MODE", "live"), mock.patch.object(config, "FRED_API_KEY", ""), \
                mock.patch.object(xl_econ, "fred_info", side_effect=AssertionError("no key, no call")):
            d = self.meta("FRED:CPIAUCSL", "SERIES_SA,SERIES_LAST_UPDATE,SERIES_FREQ", s)
        self.assertEqual(d["values"]["SERIES_FREQ"], "M")
        self.assertEqual(set(d["errors"]), {"SERIES_SA", "SERIES_LAST_UPDATE"})
        self.assertIn("chave gratuita do FRED", d["errors"]["SERIES_SA"])
        with mock.patch.object(config, "MODE", "live"), mock.patch.object(config, "FRED_API_KEY", "k"), \
                mock.patch.object(xl_econ, "fred_info", return_value=info):
            d = self.meta("FRED:CPIAUCSL", "SERIES_SA,SERIES_LAST_UPDATE,SERIES_FREQ", {**s, "obs": s["obs"][:1]})
        self.assertEqual(d["values"], {"SERIES_SA": "SA", "SERIES_LAST_UPDATE": "2026-11-13", "SERIES_FREQ": "M"})

    def test_next_release(self):
        self.assertEqual((xl_econ.indicator_of("SGS:433"), xl_econ.indicator_of("FRED:CPIAUCSL"), xl_econ.indicator_of("SGS:432"),
                          xl_econ.indicator_of("SGS:99999")), ("BR:IPCA", "US:CPI", "BR:COPOM", None))
        nxt = TODAY + timedelta(days=6)
        cal = {"events": [event("IPCA", TODAY - timedelta(days=20)), event("IPCA", nxt), event("IPCA", nxt + timedelta(days=30))]}
        with mock.patch.object(xl_econ, "calendar", return_value=cal):
            d = self.meta("SGS:433", "SERIES_NEXT_RELEASE", monthly())
        self.assertEqual(d["values"]["SERIES_NEXT_RELEASE"], nxt.isoformat())
        with mock.patch.object(xl_econ, "calendar", side_effect=AssertionError("not a CAL series")):
            self.assertIsNone(self.meta("SGS:99999", "NEXT_RELEASE", monthly())["values"]["SERIES_NEXT_RELEASE"])
        with mock.patch.object(config, "MODE", "live"), mock.patch.object(config, "FRED_API_KEY", "k"), \
                mock.patch.object(xl_econ, "fred_next_release", return_value="2027-01-15") as f:
            d = self.meta("FRED:GDPC1", "NEXT_RELEASE", {**monthly(), "id": "FRED:GDPC1"})
        self.assertEqual(d["values"]["SERIES_NEXT_RELEASE"], "2027-01-15")
        f.assert_called_once_with("GDPC1", TODAY)

    def test_fred_release_lookup(self):
        from personalbb_worker import econcal, vintages
        day = date(2026, 12, 3)
        with mock.patch.object(vintages, "_fred", return_value={"releases": [{"id": 10}]}) as api, \
                mock.patch.object(econcal, "_fred_dates", return_value=["2026-12-10", "2027-01-13"]) as dates:
            self.assertEqual(xl_econ.fred_next_release("XLTESTSERIES", day), "2026-12-10")
            self.assertEqual(xl_econ.fred_next_release("XLTESTSERIES", day), "2026-12-10")  # cached: one call each
        api.assert_called_once_with("series/release", series_id="XLTESTSERIES")
        dates.assert_called_once_with(10, day, day + timedelta(days=200))


if __name__ == "__main__":
    unittest.main()
