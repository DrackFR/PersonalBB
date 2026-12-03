"""ALTD WP3 spend.py: panel registry, catalogue, ticker map, series (level / y/y / breadth / growth), heatmap, cohorts
and the /api/spend routes. Providers are mocked; no network (net._send is patched to fail in every test)."""

from _isolation import TMP as _TMP  # noqa: F401

import importlib.machinery
import json
import sys
import types
import unittest
import urllib.parse
from datetime import date
from unittest import mock

from personalbb_worker import apidoc, config, net, spend, store
from personalbb_worker.net import SourceError
from personalbb_worker.sources import fred, nyfed_ehi

REAL_CENSUS = spend._census  # the tests below patch spend._census
BASES = {"survey", "card", "card_nowcast", "payments", "receipts"}
KINDS = {"flow", "level", "stock", "rank", "index", "growth"}


def _no_network(*a, **k):
    raise AssertionError("network call in a unit test")


def _months(first: str, last: str, start: float = 100.0, step: float = 0.01) -> list:
    out, ym, v = [], first, start
    while ym <= last:
        out.append([spend._month_end(ym), round(v, 6)])
        v *= 1 + step
        ym = spend._shift_ym(ym, 1)
    return out


def _got(points, **extra) -> dict:
    return {"points": points, "source": "X", "url": "https://example.org/x", "fetched_at": "2026-01-02T00:00:00+00:00",
            "stale": False, "fixture": False, **extra}


def _drop_kv(key: str) -> None:
    store.db().execute("DELETE FROM kv WHERE k=?", (key,))
    store.db().commit()


class _Base(unittest.TestCase):
    def setUp(self):
        for target, attr, value in ((net, "_send", _no_network), (spend, "_census", lambda: None)):
            p = mock.patch.object(target, attr, value)
            p.start()
            self.addCleanup(p.stop)


class MathTest(unittest.TestCase):
    def test_yoy_monthly(self):
        pts = _months("2024-01", "2025-03", 100.0, 0.0) + [["2025-04-30", None]]
        pts[13][1] = 110.0  # 2025-02
        got = dict(map(tuple, spend.yoy_points(pts, "M", "flow")))
        self.assertIsNone(got["2024-12-31"])  # no base
        self.assertEqual(got["2025-01-31"], 0.0)
        self.assertEqual(got["2025-02-28"], 0.1)
        self.assertIsNone(got["2025-04-30"])
        leap = [["2024-02-29", 100.0], ["2025-02-28", 105.0]]
        self.assertEqual(spend.yoy_points(leap, "M")[1], ["2025-02-28", 0.05])

    def test_yoy_weekly_same_day_then_364(self):
        pts = [["2025-10-28", 100.0], ["2026-10-28", 110.0], ["2026-10-30", 120.0], ["2025-10-31", 100.0]]
        got = dict(map(tuple, spend.yoy_points(sorted(pts), "W", "level")))
        self.assertEqual(got["2026-10-28"], 0.1)            # same calendar day (CARTS weeks)
        self.assertEqual(got["2026-10-30"], 0.2)            # 364 days earlier: 2025-10-31
        self.assertIsNone(got["2025-10-28"])

    def test_yoy_growth_and_bad_bases(self):
        growth = [["2025-01-31", 0.02], ["2026-01-31", None]]
        self.assertEqual(spend.yoy_points(growth, "M", "growth"), growth)
        pts = [["2025-01-31", 0.0], ["2025-02-28", -5.0], ["2026-01-31", 1.0], ["2026-02-28", 1.0]]
        self.assertEqual([v for _, v in spend.yoy_points(pts)], [None, None, None, None])

    def test_breadth_mean_trim(self):
        self.assertEqual(spend.breadth_points([["2026-10-31", 100.58], ["2026-11-30", None]]),
                         [["2026-10-31", 0.0058], ["2026-11-30", None]])
        weeks = [["2026-09-07", 1.0], ["2026-09-14", 2.0], ["2026-09-21", 3.0], ["2026-09-28", 4.0], ["2026-10-07", 5.0]]
        self.assertEqual(spend.monthly_mean(weeks), [["2026-09-30", 2.5]])
        pts = _months("2020-01", "2025-12")
        self.assertEqual(spend.trim(pts, 2)[0][0], "2024-01-31")
        self.assertEqual(len(spend.trim(pts, 2)), 24)
        self.assertEqual(spend.trim([], 3), [])

    def test_values_prefers_published_change(self):
        s = {"kind": "flow", "freq": "M", "measure": "yoy", "points": _months("2024-01", "2025-03", 100.0, 0.0),
             "yoy_published": [["2025-02-28", 0.07]]}
        vals, measure = spend.values(s, "yoy")
        got = dict(map(tuple, vals))
        self.assertEqual(measure, "yoy")
        self.assertEqual(got["2025-02-28"], 0.07)           # published
        self.assertEqual(got["2025-03-31"], 0.0)            # computed where nothing is published
        self.assertIsNone(got["2024-06-30"])
        self.assertEqual(spend.values(s, "level")[1], "level")
        self.assertEqual(spend.values({**s, "measure": "breadth"}, "yoy")[1], "breadth")
        self.assertEqual(spend.values({**s, "kind": "growth"}, "yoy")[1], "growth")


class RegistryTest(_Base):
    def test_static_panels(self):
        reg = spend.panels()
        self.assertEqual(len(reg), len(spend.STATIC))
        for pid, p in reg.items():
            self.assertEqual(pid, p["id"])
            self.assertIn(p["basis"], BASES, pid)
            self.assertIn(p["kind"], KINDS, pid)
            self.assertIn(p["freq"], ("M", "W"), pid)
            self.assertIn(p["category"], spend.CATEGORIES, pid)
            self.assertIn(p["region"], spend.REGIONS, pid)
            self.assertEqual(len(p["label"]), 2, pid)
            self.assertTrue(p["unit"])
        for pid in ("US.CARTS.W", "US.CARTS.M", "US.FRED.RSFSDP", "US.FRED.MRTSSM4541USS", "US.VISA.VISASMIHSA",
                    "BR.STONE.vestuario", "BR.PMC.90673", "BR.PMC.56741", "BR.PIX.G", "COHORT.EHI.retail.low",
                    "COHORT.EHI.gas.high.real"):
            self.assertIn(pid, reg)
        self.assertNotIn("BR.PIX.R", reg)  # betting flows: not a leisure panel
        self.assertFalse(any(p.startswith("US.CENSUS.") for p in reg))
        self.assertEqual(reg["US.VISA.VISASMIDSA"]["measure"], "breadth")
        self.assertEqual(reg["COHORT.EHI.food.middle.real"]["basis"], "receipts")
        self.assertFalse(reg["COHORT.EHI.food.middle"]["heatmap"])

    def test_census_panels_only_with_the_module(self):
        fake = types.SimpleNamespace(monthly=lambda codes, adjusted=False, years=10: {})
        with mock.patch.object(spend, "_census", return_value=fake):
            reg = spend.panels()
            self.assertIn("US.CENSUS.722", reg)
            self.assertIn("US.CENSUS.722", spend.for_ticker("WING.US"))
        self.assertNotIn("US.CENSUS.722", spend.for_ticker("WING.US"))
        with self.assertRaisesRegex(LookupError, "Census"):
            spend.series("US.CENSUS.722")

    def test_census_module_lookup(self):
        with mock.patch("importlib.util.find_spec", return_value=None):
            self.assertIsNone(REAL_CENSUS())
        spec = object()
        with mock.patch("importlib.util.find_spec", return_value=spec),                 mock.patch("importlib.import_module", return_value=types.SimpleNamespace(levels=lambda: None)):
            self.assertIsNone(REAL_CENSUS())                     # an older module without the agreed API
        mod = types.SimpleNamespace(monthly=lambda codes, adjusted=False, years=10: {})
        with mock.patch("importlib.util.find_spec", return_value=spec),                 mock.patch("importlib.import_module", return_value=mod):
            self.assertIs(REAL_CENSUS(), mod)
        with mock.patch("importlib.util.find_spec", return_value=spec),                 mock.patch("importlib.import_module", side_effect=SyntaxError("half-landed")):
            self.assertIsNone(REAL_CENSUS())

    def test_catalog(self):
        c = spend.catalog()
        self.assertEqual([r["id"] for r in c["regions"]], ["US", "BR"])
        self.assertFalse({"contract", "manifest"} & set(c))
        self.assertFalse(c["fixture"])
        ids = [p["id"] for p in c["panels"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertFalse(any(i.startswith("COHORT.") for i in ids))
        for p in c["panels"]:
            for k in ("id", "region", "label", "basis", "freq", "unit", "tickers", "source"):
                self.assertIn(k, p)
        wing = next(p for p in c["panels"] if p["id"] == "US.FRED.MRTSSM7225USN")
        self.assertIn("WING.US", wing["tickers"])
        cohort = c["cohorts"][0]
        self.assertEqual(cohort["sectors"], ["retail", "food", "gas"])
        self.assertEqual(cohort["bands"], ["low", "middle", "high"])
        self.assertEqual(cohort["band_def"], nyfed_ehi.BAND_DEF)
        self.assertTrue(all(n.keys() == {"pt", "en"} for n in c["notes"]))
        json.dumps(c)

    def test_for_ticker(self):
        self.assertEqual(spend.for_ticker("WING.US")[0], "US.FRED.MRTSSM7225USN")
        self.assertEqual(spend.for_ticker("wing"), spend.for_ticker("WING.US"))
        self.assertEqual(spend.for_ticker("NASDAQ:WING"), spend.for_ticker("WING.US"))
        self.assertEqual(spend.for_ticker("COST.US")[0], "US.FRED.RSGMS")
        self.assertEqual(spend.for_ticker("AMZN.US")[0], "US.FRED.MRTSSM4541USS")
        self.assertEqual(spend.for_ticker("CVS.US")[0], "US.FRED.MRTSSM44611USS")
        self.assertEqual(spend.for_ticker("MGLU3")[0], "BR.PMC.2759")
        self.assertEqual(spend.for_ticker("MGLU3.SA"), spend.for_ticker("MGLU3"))
        self.assertIn("BR.STONE.vestuario", spend.for_ticker("LREN3"))
        self.assertEqual(spend.for_ticker("ARCO.US")[0], "BR.STONE.restaurantes")
        self.assertEqual(spend.for_ticker("XYZ.US"), [])
        self.assertEqual(spend.for_ticker(""), [])
        reg = spend.panels()
        for t, ids in spend.TICKERS.items():
            self.assertTrue(set(spend.for_ticker(t)) <= set(reg), t)
            self.assertTrue(all(i in reg or i.startswith("US.CENSUS.") for i in ids), t)


class SeriesTest(_Base):
    def test_fred_panel(self):
        obs = [{"date": f"{y}-{m:02d}-01", "value": 100.0 + i} for i, (y, m) in
               enumerate((y, m) for y in (2024, 2025) for m in range(1, 13))] + [{"date": "2026-01-01", "value": None}]
        with mock.patch.object(fred, "series", return_value={"obs": obs, "source": "FRED (CSV)", "ingested_at": "t",
                                                             "stale": True, "error": None}) as fs:
            s = spend.series("US.FRED.RSFSDP", 1)
        fs.assert_called_once_with("RSFSDP", spend.FRED_YEARS)
        self.assertEqual(s["points"][0], ["2025-02-28", 113.0])
        self.assertEqual(s["points"][-1], ["2026-01-31", None])
        for k, v in (("freq", "M"), ("kind", "flow"), ("basis", "survey"), ("unit", "usd_mn"), ("region", "US"),
                     ("stale", True), ("fixture", False), ("url", "https://fred.stlouisfed.org/series/RSFSDP")):
            self.assertEqual(s[k], v, k)
        self.assertTrue(all(n.keys() == {"pt", "en"} for n in s["notes"]))
        self.assertIn("WING.US", s["tickers"])

    def test_fred_without_observations(self):
        with mock.patch.object(fred, "series", return_value={"obs": [], "error": "HTTP 500"}):
            with self.assertRaisesRegex(SourceError, "HTTP 500"):
                spend.series("US.FRED.RSGMS")

    def test_fred_window_reaches_the_base_of_a_ten_year_yoy(self):
        """A 10Y y/y window is counted back from the last observation (1-3 months before today) and its first month
        needs the month a year earlier: the keyless FRED request (cosd from FRED_YEARS) must reach back past it."""
        today = date.today()
        last = spend._shift_ym(f"{today.year:04d}-{today.month:02d}", -3)  # the MRTS* publication lag

        def get_bytes(url, source, timeout=60, headers=None):
            cosd = date.fromisoformat(urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["cosd"][0])
            ym, v, rows = spend._shift_ym(cosd.isoformat()[:7], int(cosd.day > 1)), 400000.0, ["observation_date,RSAFS"]
            while ym <= last:  # FRED answers the monthly observations (dated the 1st) on or after cosd
                rows.append(f"{ym}-01,{v:.1f}")
                ym, v = spend._shift_ym(ym, 1), v * 1.003
            return ("\n".join(rows) + "\n").encode()
        key = f"fred:csv:RSAFS:{spend.FRED_YEARS}"
        self.addCleanup(_drop_kv, key)
        _drop_kv(key)
        with mock.patch.object(config, "FRED_API_KEY", ""), mock.patch.object(fred, "get_bytes", side_effect=get_bytes):
            vals = spend.h_series({"ids": "US.FRED.RSAFS", "years": "10"})["series"][0]["values"]
        self.assertGreaterEqual(len(vals), 120)
        self.assertEqual([d for d, v in vals if v is None], [])

    def test_bad_ids_and_years(self):
        with self.assertRaises(LookupError):
            spend.series("US.FRED.NOPE")
        with self.assertRaises(LookupError):
            spend.series("")
        for years in (0, 21, "x", None):
            with self.assertRaises(ValueError):
                spend.series("US.FRED.RSGMS", years)

    def test_census_adapter(self):
        calls = []

        def monthly(codes, adjusted=False, years=10):
            calls.append((codes, adjusted, years))
            return {"722": [["2025-09", 100.0], ["2026-09", 110.0], ["bad", 1.0]]}
        fake = types.SimpleNamespace(monthly=monthly)
        with mock.patch.object(spend, "_census", return_value=fake):
            s = spend.series("US.CENSUS.722")
            self.assertEqual(s["points"], [["2025-09-30", 100.0], ["2026-09-30", 110.0]])
            self.assertEqual(s["basis"], "survey")
            self.assertEqual(calls, [(["722"], False, spend.FRED_YEARS)])
            self.assertEqual(spend.values(s, "yoy")[0][-1], ["2026-09-30", 0.1])
            with mock.patch.object(fake, "monthly", return_value={}):
                with self.assertRaises(LookupError):
                    spend.series("US.CENSUS.452")

    def test_a_broken_census_module_fails_only_its_panels(self):
        """census_retail half-landed (a stub monthly(), a parse bug, an answer of another shape): the US.CENSUS panels
        fail as a provider error; the rest of the heatmap and of a series request still answers."""
        def stub(codes=None, adjusted=False, years=10):
            raise NotImplementedError("census_retail.monthly: not wired yet")
        real_load = spend._load

        def load(spec):  # every other provider answers
            return real_load(spec) if spec["provider"] == "census" else _got(_months("2024-01", "2025-12"))
        for case, monthly in (("stub", stub),
                              ("TypeError", lambda codes=None, adjusted=False, years=10: {"722": [["2026-09", object()]]}),
                              ("not a dict", lambda codes=None, adjusted=False, years=10: [["2026-09", 1.0]])):
            fake = types.SimpleNamespace(monthly=monthly)
            with self.subTest(case), mock.patch.object(spend, "_census", return_value=fake), \
                    mock.patch.object(spend, "_load", side_effect=load):
                with self.assertRaisesRegex(SourceError, "Census"):
                    spend._load_census("722")
                h = spend.heatmap("US", 13)
                census = [r for r in h["rows"] if r["id"].startswith("US.CENSUS.")]
                self.assertEqual(len(census), len(spend.CENSUS_PANELS))
                self.assertTrue(all("Census" in r["error"] for r in census))
                self.assertIsNotNone(next(r for r in h["rows"] if r["id"] == "US.FRED.RSAFS")["latest"])
                got = spend.h_series({"ids": "US.FRED.RSAFS,US.CENSUS.722"})
                self.assertEqual([s["id"] for s in got["series"]], ["US.FRED.RSAFS"])
                self.assertEqual([e["id"] for e in got["errors"]], ["US.CENSUS.722"])

    def test_a_census_answer_not_a_dict_is_a_provider_error(self):
        """monthly() answering None, [] or "" (a stub whose body is `pass`) means the module failed: SourceError
        "Census", not "Census has no data for this code"; a dict whose code maps to [] stays LookupError (no data)."""
        for answer in (None, [], "", 0):
            fake = types.SimpleNamespace(monthly=lambda codes=None, adjusted=False, years=10, answer=answer: answer)
            with self.subTest(answer=answer), mock.patch.object(spend, "_census", return_value=fake):
                with self.assertRaisesRegex(SourceError, "^Census: census_retail: monthly"):
                    spend._load_census("722")
                got = spend.h_series({"ids": "US.CENSUS.722"})
                self.assertEqual([e["id"] for e in got["errors"]], ["US.CENSUS.722"])
                self.assertIn("not a dict", got["errors"][0]["error"])
        fake = types.SimpleNamespace(monthly=lambda codes=None, adjusted=False, years=10: {c: [] for c in codes})
        with mock.patch.object(spend, "_census", return_value=fake):
            with self.assertRaisesRegex(LookupError, "Census 722: sem dados / no data"):
                spend._load_census("722")

    def test_census_provenance_from_levels(self):
        """census_retail (a module found in sys.modules, main's API) serves its old MRTS / MARTS copy when census.gov
        fails: levels() says stale, with the download time. The US.CENSUS panels carry both, as series and as the
        "census" sources entry; a module without levels(), or failing there, leaves them unknown (None / False)."""
        name = spend.CENSUS_MODULE
        info = {"advance": "2026-10-01", "mrts_last": "2026-09-01", "fetched_at": "2026-11-20T00:00:00+00:00",
                "stale": True}

        def module(**attrs):
            mod = types.ModuleType(name)
            mod.__spec__ = importlib.machinery.ModuleSpec(name, None)
            mod.monthly = lambda codes=None, adjusted=False, years=10: {c: [["2025-09", 100.0], ["2026-09", 110.0]]
                                                                         for c in codes or []}
            for k, v in attrs.items():
                setattr(mod, k, v)
            return mod

        def failing():
            raise SourceError("Census", "HTTP 503")
        with mock.patch.object(spend, "_census", REAL_CENSUS):
            with mock.patch.dict(sys.modules, {name: module(levels=lambda: ({}, dict(info)))}):
                self.assertIs(spend._census(), sys.modules[name])
                got = spend._load_census("722")
                self.assertEqual((got["stale"], got["fetched_at"]), (True, "2026-11-20T00:00:00+00:00"))
                s = spend.h_series({"ids": "US.CENSUS.722,US.CENSUS.44X72", "years": "5"})
                self.assertEqual([(x["id"], x["stale"], x["fetched_at"]) for x in s["series"]],
                                 [("US.CENSUS.722", True, "2026-11-20T00:00:00+00:00"),
                                  ("US.CENSUS.44X72", True, "2026-11-20T00:00:00+00:00")])
                self.assertEqual([(x["id"], x["stale"], x["fetched_at"]) for x in s["sources"]],
                                 [("census", True, "2026-11-20T00:00:00+00:00")])
            fresh = {**info, "stale": False, "fetched_at": "2026-12-03T08:00:00+00:00"}
            with mock.patch.dict(sys.modules, {name: module(levels=lambda: ({}, dict(fresh)))}):
                got = spend._load_census("722")
                self.assertEqual((got["stale"], got["fetched_at"]), (False, "2026-12-03T08:00:00+00:00"))
            for case, mod in (("no levels", module()), ("levels fails", module(levels=failing)),
                              ("levels of another shape", module(levels=lambda: None))):
                with self.subTest(case), mock.patch.dict(sys.modules, {name: mod}):
                    got = spend._load_census("722")
                    self.assertEqual((got["stale"], got["fetched_at"], len(got["points"])), (False, None, 2))

    def test_a_kept_stone_activity_is_served_stale(self):
        """stone_ivs keeps the previous restaurants series when only the Abrasel-Stone file failed: that panel is
        stale, with the time it was downloaded and its own file; the activities of the fresh IVS file are not."""
        got = {"activities": {"restaurantes": {"points": [["2026-09-30", 92.0]], "yoy": []},
                              "geral_restrito": {"points": [["2026-10-31", 88.3]], "yoy": []}},
               "files": {"ivs": "u1", "abrasel": "u2"}, "kept": {"restaurantes": "2026-11-01T10:00:00+00:00"},
               "fetched_at": "2026-12-03T10:00:00+00:00", "stale": False, "fixture": False, "source": "Stone"}
        with mock.patch.object(spend.stone_ivs, "data", return_value=got):
            rest, total = spend.series("BR.STONE.restaurantes"), spend.series("BR.STONE.geral_restrito")
        self.assertEqual((rest["stale"], rest["fetched_at"], rest["url"]), (True, "2026-11-01T10:00:00+00:00", "u2"))
        self.assertEqual((total["stale"], total["fetched_at"], total["url"]), (False, "2026-12-03T10:00:00+00:00", "u1"))

    def test_provider_shapes(self):
        cases = {
            "US.CARTS.M": ("carts", "data", {"weekly": [["2026-10-28", 1.0]], "monthly": [["2026-10-31", 2.0]],
                                             "nowcast_from": "2026-10-31", "origin": "fred", "url": "u", "source": "S",
                                             "fetched_at": None, "stale": False, "fixture": False}),
            "BR.PIX.G": ("bcb_pix", "series", {"points": [["2026-10-31", 5.0]], "provisional_from": "2026-10-31",
                                               "source": "S", "url": "u", "fetched_at": None, "stale": False,
                                               "fixture": False}),
            "BR.PMC.90673": ("sidra_pmc", "series", {"points": [["2026-09-30", 99.0]], "yoy": [["2026-09-30", 0.029]],
                                                     "source": "S", "url": "u", "fetched_at": None, "stale": False,
                                                     "fixture": False}),
        }
        for pid, (mod, fn, ret) in cases.items():
            with mock.patch.object(getattr(spend, mod), fn, return_value=ret):
                s = spend.series(pid)
            self.assertTrue(s["points"], pid)
        with mock.patch.object(spend.carts, "data", return_value=cases["US.CARTS.M"][2]):
            s = spend.series("US.CARTS.M")
        self.assertEqual(s["nowcast_from"], "2026-10-31")
        self.assertTrue(any("Chicago Fed file unavailable" in n["en"] for n in s["notes"]))  # fallback origin noted
        with mock.patch.object(spend.sidra_pmc, "series", return_value=cases["BR.PMC.90673"][2]):
            s = spend.series("BR.PMC.90673")
        self.assertEqual(s["yoy_published"], [["2026-09-30", 0.029]])
        with mock.patch.object(spend.bcb_pix, "series", return_value=cases["BR.PIX.G"][2]):
            self.assertEqual(spend.series("BR.PIX.G")["provisional_from"], "2026-10-31")

    def test_fixtures_mode_every_provider(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            for pid in ("US.FRED.RSAFS", "US.VISA.VISASMINSA", "US.CARTS.W", "US.CARTS.M", "BR.STONE.restaurantes",
                        "BR.PMC.TOTAL", "BR.PIX.TOTAL", "COHORT.EHI.food.low.real"):
                s = spend.series(pid, 3)
                self.assertTrue(s["fixture"], pid)
                self.assertTrue(s["points"], pid)
                dates = [d for d, _ in s["points"]]
                self.assertEqual(dates, sorted(set(dates)), pid)
            vis = spend.series("US.VISA.VISASMIHSA")
            self.assertTrue(all(90 < v < 110 for _, v in vis["points"]))


def _fake_load(spec):
    if spec["id"] == "US.FRED.RSDBS":
        raise SourceError("FRED", "HTTP 500")
    pts = _months("2024-01", "2025-12")
    if spec["provider"] == "visa":
        return _got([[d, 101.0] for d, _ in pts])
    if spec["provider"] == "pmc":
        return _got(pts[:-1], yoy_published=[[d, 0.5] for d, _ in pts[12:-1]])
    if spec["provider"] == "pix":
        return _got(pts, provisional_from=pts[-1][0])
    return _got(pts)


class HeatmapTest(_Base):
    def test_us(self):
        with mock.patch.object(spend, "_load", side_effect=_fake_load):
            h = spend.heatmap("US", 13)
        self.assertEqual(h["months"][0], "2024-12")
        self.assertEqual(h["months"][-1], "2025-12")
        ids = [r["id"] for r in h["rows"]]
        self.assertNotIn("US.CARTS.W", ids)
        self.assertIn("US.CARTS.M", ids)
        self.assertEqual(h["rows"][0]["category"], "total")
        cats = [r["category"] for r in h["rows"]]
        order = list(spend.CATEGORIES)
        self.assertEqual(cats, sorted(cats, key=order.index))
        row = next(r for r in h["rows"] if r["id"] == "US.FRED.RSAFS")
        self.assertIsNone(row["yoy"][0])                      # 2024-12 has no base
        self.assertAlmostEqual(row["latest"], 1.01 ** 12 - 1, places=5)
        self.assertEqual(row["latest_month"], "2025-12")
        self.assertIn("COST.US", next(r for r in h["rows"] if r["id"] == "US.FRED.RSGMS")["tickers"])
        visa = next(r for r in h["rows"] if r["id"] == "US.VISA.VISASMIHSA")
        self.assertEqual((visa["measure"], visa["latest"]), ("breadth", 0.01))
        bad = next(r for r in h["rows"] if r["id"] == "US.FRED.RSDBS")
        self.assertIn("HTTP 500", bad["error"])
        self.assertEqual(bad["yoy"], [None] * 13)
        self.assertEqual(h["errors"], [{"id": "US.FRED.RSDBS", "error": "FRED: HTTP 500"}])
        self.assertEqual({s["id"] for s in h["sources"]}, {"fred", "carts", "visa"})
        self.assertTrue(all(n.keys() == {"pt", "en"} for n in h["notes"]))
        self.assertFalse(h["fixture"])
        json.dumps(h)

    def test_br_uses_published_change(self):
        with mock.patch.object(spend, "_load", side_effect=_fake_load):
            h = spend.heatmap("BR", 6)
        self.assertEqual(len(h["months"]), 6)
        pmc = next(r for r in h["rows"] if r["id"] == "BR.PMC.90673")
        self.assertEqual(pmc["yoy"][:-1], [0.5] * 5)
        self.assertIsNone(pmc["yoy"][-1])                     # PMC one month behind
        self.assertEqual(pmc["latest_month"], h["months"][-2])
        pix = next(r for r in h["rows"] if r["id"] == "BR.PIX.G")
        self.assertEqual(pix["provisional_from"], "2025-12")
        self.assertFalse(any(r["id"].startswith(("US.", "COHORT.")) for r in h["rows"]))

    def test_nothing_answers(self):
        with mock.patch.object(spend, "_load", side_effect=SourceError("X", "down")):
            with self.assertRaisesRegex(SourceError, "down"):
                spend.heatmap("BR")

    def test_validation(self):
        for region, months in (("EU", 13), ("US", 0), ("US", 37)):
            with self.assertRaises(ValueError):
                spend.heatmap(region, months)

    def test_fixtures_mode(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            for region in ("US", "BR"):
                h = spend.heatmap(region)
                self.assertTrue(h["fixture"])
                self.assertEqual(h["errors"], [])
                self.assertEqual(len(h["months"]), 13)
                self.assertTrue(all(any(v is not None for v in r["yoy"]) for r in h["rows"]), region)


class RoutesTest(_Base):
    def test_routes_table(self):
        self.assertEqual([p for p, _ in spend.ROUTES_GET],
                         [r"^/api/spend/catalog$", r"^/api/spend/series$", r"^/api/spend/heatmap$", r"^/api/spend/cohorts$"])
        self.assertEqual(spend.ROUTES_POST, [])
        self.assertEqual(apidoc.audit([spend]), [])
        it = apidoc.describe("GET", r"^/api/spend/series$", spend.h_series)
        self.assertEqual(set(it["query"]), {"ids", "growth", "years"})

    def test_series_route(self):
        with mock.patch.object(spend, "_load", side_effect=_fake_load):
            got = spend.h_series({"ids": "US.FRED.RSAFS, US.VISA.VISASMIDSA,US.FRED.RSDBS,NOPE,US.FRED.RSAFS", "years": "1"})
            level = spend.h_series({"ids": "BR.PMC.90673", "growth": "level", "years": "2"})
        self.assertEqual([s["id"] for s in got["series"]], ["US.FRED.RSAFS", "US.VISA.VISASMIDSA"])
        self.assertEqual([e["id"] for e in got["errors"]], ["US.FRED.RSDBS", "NOPE"])
        rsafs = got["series"][0]
        self.assertEqual(len(rsafs["points"]), 12)
        self.assertEqual(len(rsafs["values"]), 12)
        self.assertAlmostEqual(rsafs["values"][0][1], 1.01 ** 12 - 1, places=5)  # the first year keeps its base
        self.assertEqual(rsafs["values_measure"], "yoy")
        self.assertEqual(got["series"][1]["values_measure"], "breadth")
        self.assertEqual(level["series"][0]["values"], level["series"][0]["points"])
        self.assertEqual({s["id"] for s in got["sources"]}, {"fred", "visa"})
        self.assertFalse({"contract", "manifest"} & set(got))
        json.dumps(got)

    def test_series_route_validation(self):
        for q in ({}, {"ids": " , "}, {"ids": ",".join(f"US.FRED.X{i}" for i in range(13))},
                  {"ids": "US.FRED.RSAFS", "growth": "mom"}, {"ids": "US.FRED.RSAFS", "years": "11"},
                  {"ids": "US.FRED.RSAFS", "years": "abc"}):
            with self.assertRaises(ValueError, msg=q):
                spend.h_series(q)

    def test_heatmap_and_cohorts_routes(self):
        with mock.patch.object(spend, "heatmap", return_value={"ok": 1}) as hm:
            spend.h_heatmap({})
            spend.h_heatmap({"region": "br", "months": "6"})
        self.assertEqual(hm.call_args_list[0][0], ("US", 13))
        self.assertEqual(hm.call_args_list[1][0], ("BR", 6))
        for q in ({"region": "EU"}, {"months": "0"}, {"months": "x"}):
            with self.assertRaises(ValueError):
                spend.h_heatmap(q)
        with mock.patch.object(config, "MODE", "fixtures"):
            got = spend.h_cohorts({"sector": "food", "real": "1"})
        self.assertEqual((got["sector"], got["measure"]), ("food", "real"))
        self.assertEqual([s["band"] for s in got["series"]], ["low", "middle", "high"])
        for k in ("band_def", "series", "source", "through", "notes", "sources", "fixture"):
            self.assertIn(k, got)
        for q in ({"sector": "cars"}, {"real": "2"}, {"real": "yes"}):
            with self.assertRaises(ValueError):
                spend.h_cohorts(q)

    def test_catalog_route_needs_no_network(self):
        got = spend.h_catalog({})
        self.assertTrue(got["panels"])


if __name__ == "__main__":
    unittest.main()
