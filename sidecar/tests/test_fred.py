"""FRED cache: a wider window than was fetched refetches; rows are cut to the asked window (no network)."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import config, store
from personalbb_worker.sources import fred


class FredCacheTest(unittest.TestCase):
    def test_cache_tracks_window(self):
        today = date.today()
        obs = {"observations": [{"date": (today - timedelta(days=365 * y + 10)).isoformat(), "value": str(y)} for y in range(5)]}
        store.db().execute("DELETE FROM kv WHERE k='fred:DGS10'")
        store.db().execute("DELETE FROM macro_obs WHERE series='FRED:DGS10'")
        store.db().commit()
        with mock.patch.object(config, "FRED_API_KEY", "test"), mock.patch.object(fred, "get_json", return_value=obs) as g:
            two = fred.series("DGS10", 2)
            fred.series("DGS10", 2)
            self.assertEqual(g.call_count, 1)
            self.assertEqual(len(fred.series("DGS10", 5)["obs"]), 5)  # wider than fetched -> refetch
            self.assertEqual(g.call_count, 2)
            self.assertEqual(len(two["obs"]), 2)                       # only rows inside the 2-year window
            self.assertEqual(len(fred.series("DGS10", 3)["obs"]), 3)  # narrower: served from cache, cut to 3 years
            self.assertEqual(g.call_count, 2)


if __name__ == "__main__":
    unittest.main()
