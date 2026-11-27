from _isolation import TMP as _TMP

from datetime import date, timedelta
import io
import json
from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from personalbb_worker import factorrisk, net, nport, optimiser, packs, portopt_constraints
from personalbb_worker.sources import edgarnport, fama_french, finra_volume


class FinraVolumeTest(unittest.TestCase):
    def test_fractional_shares_exempt_and_trailer(self):
        rows = finra_volume.parse_file(
            "Date|Symbol|ShortVolume|ShortExemptVolume|TotalVolume|Market\n"
            "20261124|BRK B|125.125|5|250.25|B,Q,N\n"
            "20261124|NOPE|45|0|20|Q\n20261123|BRK B|90|7|100|N\n3\n", date(2026, 11, 24))
        self.assertEqual(list(rows), ["BRK.B"])
        self.assertEqual(rows["BRK.B"]["ratio"], 0.5)
        self.assertEqual(rows["BRK.B"]["exempt"], 5)

    def test_averages_require_twenty_observations(self):
        rows = [{"short": n, "exempt": 1, "total": 100, "ratio": n / 100} for n in range(21)]
        calculated = finra_volume.averages(rows)
        self.assertIsNone(calculated[18]["ratio_20"])
        self.assertEqual(calculated[19]["short_20"], 9.5)
        self.assertAlmostEqual(calculated[20]["ratio_20"], 0.105)

    def test_whole_venue_file_has_one_cache_key_for_all_symbols(self):
        day = date(2026, 11, 24)
        with tempfile.TemporaryDirectory(dir=_TMP) as temp:
            path = Path(temp) / "day.txt"
            path.write_text("Date|Symbol|ShortVolume|ShortExemptVolume|TotalVolume|Market\n"
                            "20261124|AAPL|5|1|10|Q\n20261124|AMZN|7|0|10|Q\n2\n", encoding="ascii")
            with patch.object(net, "cached_file", return_value=(path, {"fetched_at": "test"})) as cached:
                records, _ = finra_volume._day("FNSQ", day)
            self.assertEqual(len(records), 2)
            self.assertEqual(cached.call_args.args[2], "FNSQ-20261124.txt")


class FrenchFactorsTest(unittest.TestCase):
    def test_monthly_records_keep_percent_and_ignore_annual_block(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            archive.writestr("factors.CSV", "Notes\n,Rm-Rf,SMB,HML,RF\n"
                             "202402,1.20,-0.40,-99.99,0.25\n202403,0,1,2,0.24\n"
                             "\n Annual Factors\n,RM-RF,SMB,HML,RF\n2024,50,20,5,1\n")
        parsed = fama_french.parse_zip(data, "M", "3F")
        self.assertEqual(parsed["rows"][0], {"date": "2024-02-29", "MKT": 1.2, "SMB": -0.4, "HML": None, "RF": 0.25})
        self.assertEqual(len(parsed["rows"]), 2)

    def test_developed_momentum_uses_wml_header(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            archive.writestr("momentum.csv", "From source\n,WML\n20250103,-2.34\n20250106,-999\n")
        parsed = fama_french.parse_zip(data, "D", "MOM")
        self.assertEqual(parsed["rows"], [{"date": "2025-01-03", "MOM": -2.34}, {"date": "2025-01-06", "MOM": None}])

    def test_required_provider_variants(self):
        expected = {(r, f, m) for r, f, models in (("US", "D", ("3F", "5F", "MOM")), ("US", "M", ("3F", "5F", "MOM")),
                    ("DEV", "D", ("3F", "5F", "MOM")), ("EM", "M", ("5F", "MOM"))) for m in models}
        self.assertEqual(set(fama_french.FILES), expected)


class _Response(io.BytesIO):
    def __init__(self, data, status, headers):
        super().__init__(data)
        self.status = status
        self.headers = headers


class NportTest(unittest.TestCase):
    def test_sec_release_links_and_identifier_fields(self):
        html = ("<a href='/files/dera/data/form-n-port-data-sets/2026q3_nport.zip'>2026Q3</a>"
                "<a href='https://other.example/2026q4_nport.zip'>invalid</a>")
        releases = edgarnport.parse_listing(html)
        self.assertEqual(list(releases), ["2026Q3"])
        self.assertEqual(nport._identifier("BRK/B US", "TICKER"), ("TICKER", "BRK.B"))
        self.assertEqual(nport._identifier("US0378331005", "AUTO"), ("ISIN", "US0378331005"))

    def test_range_resume_and_download_once(self):
        with tempfile.TemporaryDirectory(dir=_TMP) as temp:
            d = Path(temp)
            fixture = d / "fixture.zip"
            edgarnport.fixture(fixture)
            archive = fixture.read_bytes()
            dest = d / "2026Q3.zip"
            part = dest.with_suffix(".zip.part")
            initial = 100
            url = "https://www.sec.gov/files/2026q3_nport.zip"
            part.write_bytes(archive[:initial])
            part.with_suffix(".json").write_text(json.dumps({"url": url, "validator": '"old"', "total": len(archive)}),
                                                encoding="utf-8")
            response = _Response(archive[initial:], 206, {"Content-Range": f"bytes {initial}-{len(archive) - 1}/{len(archive)}",
                                                         "Content-Length": str(len(archive) - initial), "ETag": '"old"'})
            with patch.object(edgarnport.edgar, "_headers", return_value={}), patch.object(
                    net, "open_stream", return_value=response) as network:
                progress = []
                edgarnport.download(url, dest, lambda done, total: progress.append((done, total)))
                edgarnport.download(url, dest, lambda *_: self.fail("already cached"))
            self.assertEqual(network.call_count, 1)
            self.assertEqual(network.call_args.kwargs["headers"]["Range"], "bytes=100-")
            self.assertEqual(network.call_args.kwargs["headers"]["If-Range"], '"old"')
            self.assertEqual(progress[-1], (len(archive), len(archive)))
            self.assertEqual(dest.read_bytes(), archive)
            self.assertFalse(part.exists())

    @unittest.skipUnless("bigdata" in packs.manifest()["packs"] and packs.available("bigdata"), "needs bigdata")
    def test_duckdb_ingestion_amendments_and_reverse_lookup(self):
        with tempfile.TemporaryDirectory(dir=_TMP) as temp:
            p = Path(temp)
            archive, db = p / "data.zip", p / "index.duckdb"
            edgarnport.fixture(archive)
            nport.ingest(archive, db)
            for kind, value in (("CUSIP", "037833100"), ("ISIN", "US0378331005"), ("TICKER", "AAPL")):
                with self.subTest(kind=kind):
                    holding, = nport.query(db, kind, value, 20)["rows"]
                    self.assertEqual(holding["sub_type"], "NPORT-P/A")
                    self.assertEqual(holding["reported"], "2026-06-30")
                    self.assertEqual(holding["series_name"], "Demo Fund")
                    self.assertEqual(holding["shares"], 150)
                    self.assertEqual(holding["value_usd"], 15000)
                    self.assertAlmostEqual(holding["weight"], 0.0225)
            self.assertEqual(nport.query(db, "CUSIP", "000000000", 20)["rows"], [])


def _risk_fixture(n):
    rng = random.Random(12)
    days = [(date(2025, 1, 1) + timedelta(days=i)).isoformat() for i in range(n)]
    noise = [rng.gauss(0, 0.001) for _ in days]
    x = [[rng.gauss(0, 0.008), rng.gauss(0, 0.005)] for _ in days]
    return days, x, noise


class FactorRiskTest(unittest.TestCase):
    @unittest.skipUnless(packs.available("analysis"), "needs analysis")
    def test_hac_and_variance_reconcile(self):
        days, x, noise = _risk_fixture(90)
        y = [1.2 * a - 0.3 * b + err for (a, b), err in zip(x, noise)]
        result = factorrisk.portfolio_fit(days, ["MKT", "SMB"], x, y, 60)
        self.assertAlmostEqual(result["coefficients"][1]["beta"], 1.2, delta=0.05)
        self.assertGreater(result["coefficients"][1]["t"], 20)
        self.assertEqual(result["rolling"][-1]["date"], days[-1])
        self.assertIsNotNone(result["rolling"][-1]["coefficients"][1]["t"])
        variance = result["variance"]
        self.assertAlmostEqual(sum(row["variance"] for row in result["contributions"]), variance["systematic"])
        self.assertAlmostEqual(variance["systematic"] + variance["idiosyncratic"], variance["total"])

    @unittest.skipUnless("panel" in packs.manifest()["packs"] and packs.available("panel"), "needs panel")
    def test_pooled_and_fama_macbeth_hac(self):
        days, x, _ = _risk_fixture(190)
        rng = random.Random(55)
        assets = {f"Asset{i}": {d: a * (0.5 + 0.3 * i) + b * (-1) ** i + rng.gauss(0, 0.001)
                                for d, (a, b) in zip(days, x)} for i in range(8)}
        out = factorrisk.panel_fits(days, ["MKT", "SMB"], x, assets)
        self.assertEqual(out["pooled"]["observations"], 190 * 8)
        self.assertEqual(out["fama_macbeth"]["dates"], 190 - factorrisk.FMB_WINDOW)
        self.assertIsNotNone(out["fama_macbeth"]["coefficients"][1]["t"])

    def test_joint_model_never_bridges_different_us_br_sessions(self):
        data = {
            "BR": (["MKT"], {"2026-01-02": {"MKT": 0.02, "RF": 0.001},
                             "2026-01-05": {"MKT": 0.05, "RF": 0.001},
                             "2026-01-06": {"MKT": 0.06, "RF": 0.002},
                             "2026-01-07": {"MKT": 0.07, "RF": 0.001}}, []),
            "US": (["MKT"], {"2026-01-02": {"MKT": 0.02, "RF": 0.004},
                             "2026-01-06": {"MKT": 0.06, "RF": 0.004},
                             "2026-01-07": {"MKT": 0.07, "RF": 0.004}}, []),
        }
        with patch.object(factorrisk, "_factor_data", side_effect=data.__getitem__):
            factors, periods, _ = factorrisk._factor_intervals("BOTH", "2026-01-05",
                                                               {"2026-01-06": 5, "2026-01-07": 5.1}.get)
        self.assertEqual(factors, ["BR:MKT", "US:MKT", "USD/BRL"])
        self.assertEqual(list(periods), ["2026-01-07"])
        self.assertAlmostEqual(periods["2026-01-07"][1][-1], 0.02)
        self.assertEqual(periods["2026-01-07"][-1], 0.001)


class ConstrainedOptimizerTest(unittest.TestCase):
    def test_percent_syntax_and_required_benchmark(self):
        self.assertEqual(portopt_constraints.percent("1%"), 0.01)
        self.assertEqual(portopt_constraints.percent("100%"), 1)
        with self.assertRaisesRegex(ValueError, "benchmark"):
            portopt_constraints.controls({"tracking_error": "1%"})

    @unittest.skipUnless("optim" in packs.manifest()["packs"] and packs.available("optim"), "needs optim")
    def test_all_objectives_apply_bounds_sector_turnover_tracking_and_cost(self):
        r = random.Random(89)
        market = [r.gauss(0.0004, 0.004) for _ in range(120)]
        a = [m + 0.0007 + r.gauss(0, 0.002) for m in market]
        b = [m + 0.0004 + r.gauss(0, 0.002) for m in market]
        c = [m + 0.0001 + r.gauss(0, 0.002) for m in market]
        for method in portopt_constraints.METHODS:
            with self.subTest(method=method):
                opts = portopt_constraints.controls({"objective": method, "benchmark": "SPY.US", "tracking_error": "5%",
                    "sector_caps": '{"tech":"63%"}', "sectors": '{"A":"tech","B":"tech","C":"fin"}',
                    "turnover": "15%", "cost_bps": "20", "bounds": '{"C":["38%","46%"]}'})
                out = portopt_constraints.response(["A", "B", "C"], [a, b, c], 0.01, 0.1, 0.8, "SAMPLE",
                                                      opts, {"A": 0.35, "B": 0.20, "C": 0.35, "OUT": 0.10}, market)
                self.assertAlmostEqual(sum(out["weights"].values()), 1)
                self.assertGreaterEqual(out["weights"]["C"], 0.38 - 2e-6)
                self.assertLessEqual(out["weights"]["C"], 0.46 + 2e-6)
                self.assertLessEqual(out["sector_weights"]["tech"], 0.63 + 2e-6)
                self.assertLessEqual(out["turnover"], 0.15 + 2e-6)
                self.assertGreaterEqual(out["turnover"], 0.10 - 2e-6)
                self.assertLessEqual(out["tracking_error"], 0.05 + 2e-6)
                self.assertAlmostEqual(out["cost"], out["turnover"] * 2 * 0.002)
                self.assertAlmostEqual(out["net_ret"], out["ret"] - out["cost"])

    @unittest.skipUnless("optim" in packs.manifest()["packs"] and packs.available("optim"), "needs optim")
    def test_infeasible_caps_and_nonpositive_sharpe(self):
        opts = {**portopt_constraints.controls({"objective": "MAXSHARPE"}), "sectors": {}}
        with self.assertRaisesRegex(ValueError, "weight bounds"):
            portopt_constraints.solve(["A", "B"], [0.1, 0.2], [[0.1, 0], [0, 0.2]], 0.03, 0, 0.4, opts)
        with self.assertRaisesRegex(ValueError, "positive net excess"):
            portopt_constraints.solve(["A", "B"], [0.01, 0.02], [[0.1, 0], [0, 0.2]], 0.03, 0, 1, opts)
