"""DEFI (defi.py, sources/defillama.py, sources/altme.py): parsers on trimmed real payload shapes and the handlers
with the fetchers patched — no network."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from personalbb_worker import defi, store
from personalbb_worker.net import SourceError
from personalbb_worker.sources import altme
from personalbb_worker.sources import defillama as dl


def ts(d: str) -> int:
    return int(datetime.fromisoformat(d).replace(tzinfo=timezone.utc).timestamp())


def series(end: str, n: int, start: float, step: float, key="tvl"):
    """n daily points ending on `end`, value start + i*step."""
    e = date.fromisoformat(end)
    return [{"date": ts((e - timedelta(days=n - 1 - i)).isoformat()), key: start + i * step} for i in range(n)]


TOTAL = series("2026-11-09", 400, 100.0, 1.0)  # 100 … 499
CHAINS = [{"name": "Ethereum", "tvl": 60.0, "tokenSymbol": "ETH", "gecko_id": "ethereum", "chainId": 1},
          {"name": "OP Mainnet", "tvl": 30.0, "tokenSymbol": "OP", "chainId": 10},
          {"name": "Optimism", "tvl": 0, "tokenSymbol": None},  # old name lingering with TVL 0
          {"name": "Solana", "tvl": 10.0, "tokenSymbol": "SOL"}]
PROTOCOLS = [
    {"id": "1", "name": "Aave V3", "slug": "aave-v3", "symbol": "AAVE", "category": "Lending", "chains": ["Ethereum", "Optimism"],
     "tvl": 50e6, "mcap": 100e6, "change_1h": 0.1, "change_1d": -1.0, "change_7d": 2.0, "parentProtocol": "parent#aave",
     "chainTvls": {"Ethereum": 40e6, "Optimism": 10e6, "Ethereum-borrowed": 30e6, "borrowed": 30e6, "staking": 5e6}},
    {"id": "2", "name": "Aave V2", "slug": "aave-v2", "symbol": "AAVE", "category": "Lending", "chains": ["Ethereum"],
     "tvl": 5e6, "mcap": 100e6, "change_1d": 1.0, "parentProtocol": "parent#aave", "chainTvls": {"Ethereum": 5e6}},
    {"id": "3", "name": "Lido", "slug": "lido", "symbol": "LDO", "category": "Liquid Staking", "chains": ["Ethereum"],
     "tvl": 80e6, "mcap": None, "change_1d": -4.0, "chainTvls": {"Ethereum": 80e6}},
    {"id": "4", "name": "Binance CEX", "slug": "binance-cex", "symbol": "BNB", "category": "CEX", "chains": ["Binance"],
     "tvl": 900e6, "chainTvls": {"Binance": 900e6}},
    {"id": "5", "name": "Dead Swap", "slug": "dead-swap", "symbol": "-", "category": "Dexs", "chains": ["Solana"],
     "tvl": 0, "chainTvls": {}},
    {"id": "6", "name": "Velodrome V2", "slug": "velodrome-v2", "symbol": "VELO", "category": "Dexs", "chains": ["Optimism"],
     "tvl": 3e6, "chainTvls": {"Optimism": 3e6}},
]
PROTOCOL_AAVE = {
    "id": "parent#aave", "name": "Aave", "symbol": "AAVE", "isParentProtocol": True, "url": "https://aave.com", "chains": [],
    "mcap": 2e9, "otherProtocols": ["Aave", "Aave V3", "Aave V2"],
    "currentChainTvls": {"Ethereum": 40e6, "OP Mainnet": 10e6, "Ethereum-borrowed": 30e6, "borrowed": 30e6, "staking": 5e6, "pool2": 0},
    "tvl": [{"date": ts("2026-11-07"), "totalLiquidityUSD": 40e6}, {"date": ts("2026-11-08"), "totalLiquidityUSD": 45e6},
            {"date": ts("2026-11-09") + 3600, "totalLiquidityUSD": 50e6}],
    "hacks": [{"date": ts("2026-03-12"), "name": "Aave V3", "classification": "Oracle Manipulation", "amount": 0.862}],
    "hallmarks": [[ts("2022-05-07"), "UST depeg"], ["bad"]],
}
STABLES = {"peggedAssets": [
    {"id": "1", "name": "Tether", "symbol": "USDT", "pegType": "peggedUSD", "pegMechanism": "fiat-backed", "price": 0.999,
     "circulating": {"peggedUSD": 1000.0}, "circulatingPrevDay": {"peggedUSD": 990.0}, "circulatingPrevWeek": {"peggedUSD": 800.0},
     "circulatingPrevMonth": {"peggedUSD": 500.0},
     "chainCirculating": {"Tron": {"current": {"peggedUSD": 600.0}}, "Ethereum": {"current": {"peggedUSD": 400.0}}}},
    {"id": "170", "name": "BRLA Digital", "symbol": "BRLA", "pegType": "peggedREAL", "pegMechanism": "fiat-backed", "price": 0.2,
     "circulating": {"peggedREAL": 100.0}, "circulatingPrevWeek": {"peggedREAL": 50.0},
     "chainCirculating": {"Polygon": {"current": {"peggedREAL": 100.0}}}},
    {"id": "9", "name": "No Price Euro", "symbol": "EURX", "pegType": "peggedEUR", "pegMechanism": "crytpo-backed", "price": None,
     "circulating": {"peggedEUR": 10.0}},
    {"id": "10", "name": "No Price Dollar", "symbol": "USDX", "pegType": "peggedUSD", "pegMechanism": "algorithmic", "price": None,
     "circulating": {"peggedUSD": 5.0}},
]}
STABLE_CHART = [{"date": str(ts("2026-11-08")), "totalCirculatingUSD": {"peggedUSD": 900.0, "peggedREAL": 10.0}},
                {"date": str(ts("2026-11-09")), "totalCirculatingUSD": {"peggedUSD": 1000.0, "peggedREAL": 20.0}}]
STABLE_CHAINS = [{"name": "Ethereum", "totalCirculatingUSD": {"peggedUSD": 400.0}}, {"name": "Tron", "totalCirculatingUSD": {"peggedUSD": 600.0}},
                 {"name": "Dead", "totalCirculatingUSD": {"peggedUSD": 0}}]
OVERVIEW = {"total24h": 100.0, "total7d": 700.0, "total30d": 3000.0, "change_1d": 5.0, "change_7d": -2.0, "allChains": ["Ethereum", "Solana"],
            "protocols": [{"name": "Uniswap V3", "displayName": "Uniswap V3", "slug": "uniswap-v3", "category": "Dexs", "chains": ["Ethereum"],
                           "total24h": 60.0, "total7d": 400.0, "total30d": 2000.0, "change_1d": 10.0, "parentProtocol": "parent#uniswap"},
                          {"name": "Orca", "slug": "orca", "category": "Dexs", "chains": ["Solana"], "total24h": 40.0, "total30d": 1000.0},
                          {"name": "Idle", "slug": "idle", "total24h": None, "total30d": 0}]}
POOLS = {"status": "success", "data": [
    {"pool": "a", "project": "aave-v3", "symbol": "USDC", "chain": "Ethereum", "tvlUsd": 50e6, "apy": 4.0, "apyBase": 4.0,
     "stablecoin": True, "ilRisk": "no", "exposure": "single", "outlier": False, "apyPct7D": 0.5,
     "predictions": {"predictedClass": "Stable/Up", "predictedProbability": 70}},
    {"pool": "b", "project": "curve", "symbol": "USDC-USDT", "chain": "Ethereum", "tvlUsd": 20e6, "apy": 6.0, "stablecoin": True,
     "ilRisk": "yes", "exposure": "multi", "outlier": False},
    {"pool": "c", "project": "pump", "symbol": "MEME-SOL", "chain": "Solana", "tvlUsd": 2e6, "apy": 900.0, "stablecoin": False,
     "ilRisk": "yes", "exposure": "multi", "outlier": True},
    {"pool": "d", "project": "lido", "symbol": "STETH", "chain": "Ethereum", "tvlUsd": 5e9, "apy": 2.5, "stablecoin": False,
     "ilRisk": "no", "exposure": "single", "outlier": False},
    {"pool": "e", "project": "tiny", "symbol": "USDC", "chain": "Base", "tvlUsd": 1000, "apy": 50.0, "stablecoin": True},
]}
FNG = {"name": "Fear and Greed Index", "metadata": {"error": None},
       "data": [{"value": "29", "value_classification": "Fear", "timestamp": str(ts("2026-11-09")), "time_until_update": "8111"},
                {"value": "28", "value_classification": "Fear", "timestamp": str(ts("2026-11-08"))},
                {"value": "64", "value_classification": "Greed", "timestamp": str(ts("2026-10-10"))},
                {"value": "x", "timestamp": str(ts("2026-10-09"))}]}


def fake_overview(kind, chain=None, data_type=None):
    if chain == "Nowhere":
        raise SourceError(dl.SOURCE, "HTTP 500", 500)
    return OVERVIEW


class Patched(unittest.TestCase):
    """Every DefiLlama / alternative.me fetch patched; the kv cache emptied of DEFI keys before each test."""

    def setUp(self):
        store.db().execute("DELETE FROM kv WHERE k LIKE 'defi:%'")
        store.db().commit()
        self.patches = [
            mock.patch.object(dl, "fetch_total_history", return_value=TOTAL),
            mock.patch.object(dl, "fetch_chain_history", side_effect=lambda c: series("2026-11-09", 40, 10.0, 1.0)),
            mock.patch.object(dl, "fetch_chains", return_value=CHAINS),
            mock.patch.object(dl, "fetch_protocols", return_value=PROTOCOLS),
            mock.patch.object(dl, "fetch_protocol", side_effect=self._protocol),
            mock.patch.object(dl, "fetch_stablecoins", return_value=STABLES),
            mock.patch.object(dl, "fetch_stablecoin_chart", return_value=STABLE_CHART),
            mock.patch.object(dl, "_get", return_value=STABLE_CHAINS),  # stablecoinchains (the only direct _get)
            mock.patch.object(dl, "fetch_overview", side_effect=fake_overview),
            mock.patch.object(dl, "fetch_pools", return_value=POOLS),
            mock.patch.object(altme, "fetch", return_value=FNG),
        ]
        self.mocks = [p.start() for p in self.patches]
        self.addCleanup(mock.patch.stopall)

    @staticmethod
    def _protocol(slug):
        if slug in ("aave", "aave-v3", "lido", "velodrome-v2"):
            return dict(PROTOCOL_AAVE, name={"aave": "Aave", "aave-v3": "Aave V3", "lido": "Lido", "velodrome-v2": "Velodrome V2"}[slug])
        raise SourceError(dl.SOURCE, "HTTP 400", 400)


# ------------------------------------------------------------------ parsers

class ParserTest(unittest.TestCase):
    def test_history_and_changes(self):
        h = dl.parse_history(TOTAL)
        self.assertEqual(len(h), 400)
        self.assertEqual(h[-1], ["2026-11-09", 499.0])
        c = dl.changes(h)
        self.assertAlmostEqual(c["chg_1d"], (499 / 498 - 1) * 100)
        self.assertAlmostEqual(c["chg_7d"], (499 / 492 - 1) * 100)
        self.assertAlmostEqual(c["chg_30d"], (499 / 469 - 1) * 100)
        self.assertAlmostEqual(c["chg_1y"], (499 / 134 - 1) * 100)
        short = dl.changes([["2026-11-08", 10.0], ["2026-11-09", 11.0]])
        self.assertIsNone(short["chg_7d"])                       # no point that far back
        self.assertIsNone(dl.changes([])["tvl"])

    def test_history_keeps_last_point_of_a_day(self):
        h = dl.parse_history(PROTOCOL_AAVE["tvl"] + [{"date": ts("2026-11-09") + 7200, "totalLiquidityUSD": 51e6},
                                                    {"date": None, "tvl": 1}, {"date": ts("2026-11-01"), "tvl": "nan"}])
        self.assertEqual(h[-1], ["2026-11-09", 51e6])
        self.assertEqual(len(h), 3)

    def test_chains(self):
        rows = dl.parse_chains(CHAINS)
        self.assertEqual([r["name"] for r in rows], ["Ethereum", "OP Mainnet", "Solana"])  # zero-TVL old name dropped
        self.assertAlmostEqual(rows[0]["share"], 60.0)

    def test_protocols(self):
        rows = dl.parse_protocols(PROTOCOLS)
        a = next(r for r in rows if r["slug"] == "aave-v3")
        self.assertEqual(a["chain_tvls"], {"Ethereum": 40e6, "OP Mainnet": 10e6})  # buckets out, old name mapped
        self.assertEqual(a["chains"], ["Ethereum", "OP Mainnet"])
        self.assertEqual(a["parent"], "aave")
        self.assertAlmostEqual(a["mcap_tvl"], 2.0)
        self.assertNotIn("chain_tvls", next(r for r in rows if r["slug"] == "dead-swap"))  # below US$ 1 mi
        self.assertIsNone(next(r for r in rows if r["slug"] == "dead-swap")["symbol"])
        self.assertIsNone(next(r for r in rows if r["slug"] == "lido")["mcap_tvl"])
        self.assertEqual(rows[0]["slug"], "binance-cex")  # sorted by TVL; CEX filtering is the handler's job

    def test_protocol_detail(self):
        d = dl.parse_protocol(PROTOCOL_AAVE)
        self.assertEqual(d["by_chain"], [["Ethereum", 40e6], ["OP Mainnet", 10e6]])
        self.assertEqual(d["extras"], {"borrowed": 30e6, "staking": 5e6})
        self.assertEqual(d["tvl"], 50e6)
        self.assertAlmostEqual(d["chg_1d"], (50 / 45 - 1) * 100)
        self.assertEqual(d["hacks"][0]["date"], "2026-03-12")
        self.assertEqual(d["hallmarks"], [["2022-05-07", "UST depeg"]])
        self.assertTrue(d["parent"])
        self.assertAlmostEqual(d["mcap_tvl"], 2e9 / 50e6)

    def test_stablecoins(self):
        rows = dl.parse_stablecoins(STABLES)
        usdt = rows[0]
        self.assertEqual(usdt["symbol"], "USDT")
        self.assertAlmostEqual(usdt["supply_usd"], 999.0)
        self.assertAlmostEqual(usdt["peg_dev_pct"], -0.1)
        self.assertAlmostEqual(usdt["chg_7d"], 25.0)
        self.assertEqual(usdt["top_chains"][0][0], "Tron")
        brla = next(r for r in rows if r["symbol"] == "BRLA")
        self.assertTrue(brla["brl"])
        self.assertEqual(brla["peg"], "REAL")
        self.assertAlmostEqual(brla["supply_usd"], 20.0)        # 100 BRL × 0.20
        self.assertIsNone(brla["peg_dev_pct"])                 # only for USD pegs
        self.assertIsNone(brla["chg_1d"])
        eur = next(r for r in rows if r["symbol"] == "EURX")
        self.assertIsNone(eur["supply_usd"])                   # no price, not USD: unknown, not 1:1
        self.assertEqual(eur["mechanism"], "crypto-backed")    # provider typo fixed
        self.assertEqual(next(r for r in rows if r["symbol"] == "USDX")["supply_usd"], 5.0)
        pegs = dl.peg_summary(rows)
        self.assertEqual(pegs[0]["peg"], "USD")
        self.assertEqual(pegs[0]["n"], 2)
        self.assertAlmostEqual(sum(p["share"] for p in pegs), 100.0)

    def test_stable_chart(self):
        self.assertEqual(dl.parse_stable_chart(STABLE_CHART), [["2026-11-08", 910.0, 900.0], ["2026-11-09", 1020.0, 1000.0]])

    def test_overview(self):
        o = dl.parse_overview(OVERVIEW)
        self.assertEqual([r["name"] for r in o["rows"]], ["Uniswap V3", "Orca"])  # no-data row dropped
        self.assertEqual(o["rows"][0]["parent"], "uniswap")
        self.assertEqual(o["total24h"], 100.0)

    def test_pools(self):
        rows = dl.parse_pools(POOLS)
        self.assertEqual({r["pool"] for r in rows}, {"a", "b", "c", "d"})  # below the floor dropped
        a = next(r for r in rows if r["pool"] == "a")
        self.assertTrue(a["stable"])
        self.assertFalse(a["il_risk"])
        self.assertEqual(a["prediction"], "Stable/Up")

    def test_norm_and_aliases(self):
        self.assertEqual(dl.norm("OP MAINNET"), dl.norm("op_mainnet"))
        self.assertEqual(dl.chain_name("Binance"), "BSC")
        self.assertTrue(dl.is_extra_bucket("Ethereum-staking"))
        self.assertTrue(dl.is_extra_bucket("borrowed"))
        self.assertFalse(dl.is_extra_bucket("Ethereum"))

    def test_fng(self):
        f = altme.parse(FNG)
        self.assertEqual(f["history"][-1], ["2026-11-09", 29])
        self.assertEqual(len(f["history"]), 3)                 # the bad value skipped
        self.assertEqual(f["next_update_s"], 8111)
        self.assertEqual(altme.band(29), ("Medo", "Fear"))
        self.assertEqual(altme.band(24), ("Medo extremo", "Extreme Fear"))
        self.assertEqual(altme.band(100), ("Ganância extrema", "Extreme Greed"))
        self.assertEqual(altme.band(50)[1], "Neutral")
        with self.assertRaises(SourceError):
            altme.parse({"metadata": {"error": "limit"}})


# ------------------------------------------------------------------ handlers

class HandlerTest(Patched):
    def test_overview(self):
        o = defi.h_overview({"chains": "5"})
        self.assertEqual(o["errors"], {})
        self.assertEqual(o["tvl"]["tvl"], 499.0)
        self.assertEqual(len(o["tvl"]["history"]), 400)
        self.assertEqual([c["name"] for c in o["chains"]], ["Ethereum", "OP Mainnet", "Solana"])
        self.assertAlmostEqual(o["chains"][0]["chg_1d"], (49 / 48 - 1) * 100)
        self.assertTrue(o["chains"][0]["spark"])
        self.assertAlmostEqual(o["stablecoins"]["total_usd"], 999.0 + 20.0 + 5.0)
        self.assertEqual(o["dexs"]["total24h"], 100.0)
        self.assertEqual(o["fng"]["current"]["value"], 29)
        self.assertEqual(o["fng"]["d1"], 28)
        self.assertEqual(o["fng"]["m1"], 64)
        self.assertTrue(o["caveats"])
        self.assertIsNotNone(o["ingested_at"])
        self.assertFalse(o["stale"])

    def test_overview_sections_fail_independently(self):
        with mock.patch.object(altme, "fetch", side_effect=SourceError(altme.SOURCE, "fora do ar")):
            o = defi.h_overview({})
        self.assertIsNone(o["fng"])
        self.assertIn("fng", o["errors"])
        self.assertEqual(o["tvl"]["tvl"], 499.0)

    def test_stale_copy_when_source_down(self):
        defi.h_tvl({})
        store.db().execute("UPDATE kv SET v = replace(v, '\"epoch\": ', '\"epoch\": -1') WHERE k = 'defi:tvl:total'")
        store.db().commit()
        with mock.patch.object(dl, "fetch_total_history", side_effect=SourceError(dl.SOURCE, "HTTP 503", 503)):
            d = defi.h_tvl({"days": "7"})
        self.assertTrue(d["stale"])
        self.assertEqual(len(d["history"]), 8)

    def test_chains(self):
        d = defi.h_chains({"n": "5"})
        self.assertEqual(d["count"], 3)
        self.assertAlmostEqual(d["total"], 100.0)
        self.assertIn("chg_30d", d["rows"][2])

    def test_chain_detail_maps_old_names(self):
        for term in ("OP%20Mainnet", "optimism", "OP_MAINNET"):
            d = defi.h_chain({}, term)
            self.assertEqual(d["name"], "OP Mainnet")
            self.assertEqual([p["slug"] for p in d["protocols"]], ["aave-v3", "velodrome-v2"])
            self.assertAlmostEqual(d["protocols"][0]["share_of_protocol"], 20.0)
        eth = defi.h_chain({}, "Ethereum")
        self.assertNotIn("binance-cex", [p["slug"] for p in eth["protocols"]])
        self.assertEqual(eth["stablecoins_usd"], 400.0)
        with self.assertRaises(LookupError):
            defi.h_chain({}, "Atlantis")

    def test_protocols_filters(self):
        d = defi.h_protocols({})
        slugs = [r["slug"] for r in d["rows"]]
        self.assertEqual(slugs, ["lido", "aave-v3", "aave-v2", "velodrome-v2"])  # no CEX, no zero TVL
        self.assertNotIn("chain_tvls", d["rows"][0])
        self.assertEqual(d["categories"][0]["category"], "Liquid Staking")
        self.assertIn("binance-cex", [r["slug"] for r in defi.h_protocols({"cex": "1"})["rows"]])
        lend = defi.h_protocols({"category": "lending"})
        self.assertEqual([r["slug"] for r in lend["rows"]], ["aave-v3", "aave-v2"])
        op = defi.h_protocols({"chain": "optimism"})
        self.assertEqual([(r["slug"], r["chain_tvl"]) for r in op["rows"]], [("aave-v3", 10e6), ("velodrome-v2", 3e6)])
        self.assertEqual(len(defi.h_protocols({"min_tvl": "10000000"})["rows"]), 2)
        with self.assertRaises(ValueError):
            defi.h_protocols({"n": "x"})

    def test_protocol(self):
        d = defi.h_protocol({}, "aave-v3")
        self.assertEqual(d["name"], "Aave V3")
        self.assertAlmostEqual(d["share_of_defi"], 50e6 / 499 * 100)
        with self.assertRaises(LookupError):
            defi.h_protocol({}, "nope")

    def test_stablecoins(self):
        d = defi.h_stablecoins({})
        self.assertEqual([r["symbol"] for r in d["brl"]], ["BRLA"])
        self.assertEqual(d["chains"], [["Tron", 600.0], ["Ethereum", 400.0]])
        self.assertAlmostEqual(d["chg_1d"], (1020 / 910 - 1) * 100)
        self.assertEqual([r["symbol"] for r in defi.h_stablecoins({"peg": "real"})["rows"]], ["BRLA"])
        s = defi.h_stablecoin({}, "brla")
        self.assertEqual(s["kind"], "stablecoin")
        self.assertEqual(s["history"][-1], ["2026-11-09", 1020.0])
        with self.assertRaises(LookupError):
            defi.h_stablecoin({}, "ZZZ")

    def test_dexs_and_fees(self):
        d = defi.h_dexs({})
        self.assertEqual(d["type"], "volume")
        self.assertAlmostEqual(d["rows"][0]["share"], 60.0)
        self.assertEqual(defi.h_fees({"type": "revenue"})["type"], "revenue")
        self.assertEqual(self.mocks[8].call_args.args, ("fees", None, "dailyRevenue"))
        defi.h_dexs({"chain": "optimism"})
        self.assertEqual(self.mocks[8].call_args.args, ("dexs", "OP Mainnet", None))
        with self.assertRaises(ValueError):
            defi.h_fees({"type": "tips"})
        with self.assertRaises(LookupError):
            defi.h_dexs({"chain": "Nowhere"})

    def test_yields(self):
        d = defi.h_yields({})
        self.assertEqual([r["pool"] for r in d["rows"]], ["b", "a", "d"])  # outlier and sub-floor out, APY order
        self.assertEqual([r["pool"] for r in defi.h_yields({"stable": "1", "no_il": "1"})["rows"]], ["a"])
        self.assertEqual([r["pool"] for r in defi.h_yields({"sort": "tvl"})["rows"]], ["d", "a", "b"])
        self.assertEqual([r["pool"] for r in defi.h_yields({"chain": "solana", "outliers": "1"})["rows"]], ["c"])
        self.assertEqual([r["pool"] for r in defi.h_yields({"single": "1", "min_tvl": "100000000"})["rows"]], ["d"])
        self.assertEqual(d["chains"][0], "Ethereum")
        with self.assertRaises(ValueError):
            defi.h_yields({"sort": "hype"})

    def test_fng(self):
        d = defi.h_fng({"days": "0"})
        self.assertEqual(d["current"]["label"], "Medo")
        self.assertEqual(len(d["history"]), 3)
        self.assertEqual(d["stats_1y"]["max"], 64)
        self.assertEqual(d["sources"], [defi.SRC_FNG])

    def test_detail_resolution(self):
        self.assertEqual(defi.h_detail({}, "ETHEREUM")["kind"], "chain")
        self.assertEqual(defi.h_detail({}, "OPTIMISM")["name"], "OP Mainnet")
        aave = defi.h_detail({}, "AAVE")                       # a parent slug, not a listed child
        self.assertEqual((aave["kind"], aave["slug"]), ("protocol", "aave"))
        self.assertEqual(defi.h_detail({}, "AAVE-V3")["slug"], "aave-v3")
        self.assertEqual(defi.h_detail({}, "LDO")["slug"], "lido")    # token symbol
        self.assertEqual(defi.h_detail({}, "BRLA")["kind"], "stablecoin")
        self.assertEqual(defi.h_detail({}, "VELO%20DROME")["slug"], "velodrome-v2")  # name prefix
        with self.assertRaises(LookupError):
            defi.h_detail({}, "ATLANTIS")
        with self.assertRaises(ValueError):
            defi.h_detail({}, "%20")

    def test_routes_match(self):
        import re
        paths = {"/api/defi/overview": "h_overview", "/api/defi/chain/OP%20Mainnet": "h_chain", "/api/defi/protocol/aave-v3": "h_protocol",
                 "/api/defi/stablecoin/170": "h_stablecoin", "/api/defi/fng": "h_fng", "/api/defi/detail/AAVE": "h_detail",
                 "/api/defi/yields": "h_yields", "/api/defi/fees": "h_fees", "/api/defi/dexs": "h_dexs"}
        for path, name in paths.items():
            hit = next((fn for pat, fn in defi.ROUTES_GET if re.match(pat, path)), None)
            self.assertIsNotNone(hit, path)
            self.assertEqual(hit.__name__, name)
            self.assertTrue(hit.__doc__)


if __name__ == "__main__":
    unittest.main()
