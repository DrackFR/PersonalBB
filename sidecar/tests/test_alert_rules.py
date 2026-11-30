"""ALRT rules (news / earnings / insider / rate crossing): validation and one evaluation round, offline."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import alerts, monitorfields, store

TODAY = date.today()


class AlertRulesTest(unittest.TestCase):
    def setUp(self):
        conn = alerts._db()
        conn.execute("DELETE FROM alert_item")
        conn.execute("DELETE FROM kv WHERE k LIKE 'alerts:%' OR k LIKE 'RULE:%'")
        alerts._state.pop("rules_next", None)

    def test_validation(self):
        for body in ({"kind": "x", "ticker": "PETR4", "level": 1}, {"kind": "earnings", "ticker": "PORT", "level": 5},
                     {"kind": "earnings", "ticker": "PETR4", "level": 500}, {"kind": "treasury_rate", "ticker": "PETR4", "level": 5},
                     {"kind": "insider", "ticker": "PETR4", "level": -1}, {"kind": "earnings", "ticker": "PETR4"}):
            with self.assertRaises(ValueError, msg=body):
                alerts.change_rule(body)
        self.assertEqual(alerts.change_rule({"kind": "news", "ticker": "port", "level": "4"})["rules"][0]["ticker"], "PORT")

    def test_earnings_rule_alerts_once(self):
        day = (TODAY + timedelta(days=3)).isoformat()
        rule = alerts.change_rule({"kind": "earnings", "ticker": "PETR4", "level": 7})["rules"][0]
        with mock.patch.object(monitorfields, "v2_extras", return_value={"rows": [{"ticker": "PETR4", "next_earnings": day}]}):
            first = alerts._evaluate_rules(alerts._rules(), TODAY)
            alerts._evaluate_rules(alerts._rules(), TODAY)
        self.assertEqual(first["new"], 1)
        shown = alerts.items()
        self.assertEqual(len(shown["items"]), 1)
        self.assertEqual(shown["items"][0]["type"], "earnings")
        alerts.change_rule({"delete": rule["id"]})
        self.assertEqual(alerts.items()["rules"], [])

    def test_rate_rule_fires_on_crossing_only(self):
        alerts.change_rule({"kind": "debenture_rate", "ticker": "ABCD11", "level": 10, "direction": "above"})
        for rate, expected in ((9, 0), (9.5, 0), (11, 1), (12, 0)):
            with mock.patch.object(monitorfields, "v2_extras", return_value={"rows": [{"ticker": "ABCD11", "debenture_rate": rate}]}):
                self.assertEqual(alerts._evaluate_rules(alerts._rules(), TODAY)["new"], expected, rate)


if __name__ == "__main__":
    unittest.main()
