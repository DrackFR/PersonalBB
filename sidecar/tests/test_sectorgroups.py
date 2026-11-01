"""W "Setor" grouping: B3 sector classification from index portfolios, other markets by kind (offline)."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from unittest import mock

from personalbb_worker import sectorgroups as sg

PORTFOLIOS = {
    "IBRA": [{"ticker": "PETR4", "sector": "Petróleo, Gás e Biocombustíveis"}, {"ticker": "ITUB4", "sector": "Financ e Outros"},
             {"ticker": "VIVT3", "sector": "Telecomunicação"}],
    "IFIX": [{"ticker": "KNRI11", "sector": "Financ e Outros"}],
    "BDRX": [{"ticker": "AAPL34", "sector": None}],
}


class GroupTest(unittest.TestCase):
    def setUp(self):
        sg._cache.update(epoch=0.0, map={})

    def run_groups(self, tickers):
        with mock.patch.object(sg.members, "members", side_effect=lambda idx: {"rows": PORTFOLIOS[idx]}), \
             mock.patch.object(sg.movers, "universe", side_effect=lambda kind: [{"ticker": "BOVA11"}] if kind == "fund" else []):
            return sg.group_of(tickers)

    def test_b3_sectors_and_other_markets(self):
        g = self.run_groups(["PETR4", "ITUB4", "VIVT3", "KNRI11", "AAPL34", "BOVA11", "ZZZZ3", "AAPL.US", "BTC-USD.CRYPTO", "CDI.IDX"])
        self.assertEqual(g["PETR4"]["pt"], "Petróleo, Gás e Biocombustíveis")
        self.assertEqual(g["ITUB4"]["pt"], "Financeiro")
        self.assertEqual(g["VIVT3"]["pt"], "Comunicações")  # subsector label folded into its sector
        self.assertEqual(g["KNRI11"]["id"], "fii")  # IFIX wins over its "Financ e Outros" label
        self.assertEqual(g["AAPL34"]["id"], "bdr")
        self.assertEqual(g["BOVA11"]["id"], "fund")
        self.assertEqual(g["ZZZZ3"]["id"], "na")
        self.assertEqual([g[t]["id"] for t in ("AAPL.US", "BTC-USD.CRYPTO", "CDI.IDX")], ["us", "cry", "idx"])

    def test_b3_down_falls_back(self):
        with mock.patch.object(sg.members, "members", side_effect=RuntimeError("down")), \
             mock.patch.object(sg.movers, "universe", return_value=[]):
            self.assertEqual(sg.group_of(["PETR4"])["PETR4"]["id"], "na")
        self.assertEqual(sg._cache["map"], {})  # nothing cached: the next call retries B3


if __name__ == "__main__":
    unittest.main()
