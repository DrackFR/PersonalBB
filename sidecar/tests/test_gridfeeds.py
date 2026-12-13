"""FLSW and unavailable capacity: ONS and EIA-930 files (sources/gridfeeds.py) and the routes (powerflows.py)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import socket
import unittest
from unittest import mock

from personalbb_worker import config, powerflows as F
from personalbb_worker.sources import gridfeeds as G


class Parsers(unittest.TestCase):
    def test_interchange_needs_most_of_a_day(self):
        head = "din_instante;id_subsistema_origem;id_subsistema_destino;val_intercambiomwmed\n"
        full = "".join(f"2026-12-01 {h:02d}:00:00;N;NE;{100 + h % 2}\n" for h in range(24))
        got = G.parse_interchange((head + full + "2026-12-02 00:00:00;N;NE;999\n").encode())
        self.assertEqual(got, {"N>NE": {"2026-12-01": 100.5}})

    def test_interchange_nets_both_directions_of_a_pair(self):
        head = "din_instante;id_subsistema_origem;id_subsistema_destino;val_intercambiomwmed\n"
        # 12 hours N to NE at 300 MW, then 12 hours the other way at 100 MW: one N>NE series, average +100.
        rows = "".join(f"2026-12-01 {h:02d}:00:00;N;NE;300\n" for h in range(12))
        rows += "".join(f"2026-12-01 {h:02d}:00:00;NE;N;100\n" for h in range(12, 24))
        self.assertEqual(G.parse_interchange((head + rows).encode()), {"N>NE": {"2026-12-01": 100.0}})

    def test_availability_is_the_mean_of_the_last_full_day(self):
        head = "din_instante;id_subsistema;id_estado;nom_usina;id_ons;id_tipousina;nom_tipocombustivel;val_potenciainstalada;val_dispoperacional\n"
        rows = "".join(f"2026-12-01 {h:02d}:00:00;SE;SP;Usina A;A;UTE;Gás;1000;600\n" for h in range(24))
        got = G.parse_availability((head + rows).encode())
        self.assertEqual((got["date"], got["plants"][0]["unavailable"]), ("2026-12-01", 400.0))
        summary = F.avail_summary(got)
        self.assertEqual((summary["unavailable"], summary["share"]), (400.0, 40.0))

    def test_eia930_days_and_window(self):
        head = "Balancing Authority,Data Date,Demand (MW),Net Generation (MW),Total Interchange (MW)\n"
        rows = "".join(f'PJM,12/01/2026,"1,000",900,-100\n' for _ in range(24))
        got = G.parse_eia930((head + rows).splitlines())
        self.assertEqual(got["PJM"]["2026-12-01"], [1000, 900, -100])
        self.assertEqual(F.us_rows(got)[0]["interchange"], -100)


class Routes(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(config, "MODE", "fixtures"),
                  mock.patch.object(socket.socket, "connect", side_effect=AssertionError("network used"))):
            p.start()
            self.addCleanup(p.stop)

    def test_every_route_answers_offline(self):
        self.assertTrue(F.h_br({})["links"])
        self.assertTrue(F.h_us({})["rows"])
        eu = F.h_eu({"c": "fr"})
        self.assertEqual(eu["country"], "FR")
        self.assertTrue(eu["rows"])
        self.assertTrue(F.h_avail({})["plants"])

    def test_unknown_country_is_refused(self):
        with self.assertRaises(ValueError):
            F.h_eu({"c": "xx"})


if __name__ == "__main__":
    unittest.main()
