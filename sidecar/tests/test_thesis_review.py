"""PBB-07: thesis reviews (thesis.py) — the deterministic invalidation checks, pending reviews that never touch the
thesis or the decision journal, and apply_review behind an explicit confirmation. Offline, stand-in price path."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import re
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import ai_exposure, decisions, salt, store, thesis

TODAY = "2026-10-28"


class Prices:
    """prices_fn stand-in: 30 daily bars ending TODAY at `last`."""

    def __init__(self, last=16.0):
        self.last = last

    def __call__(self, ticker):
        end = date.fromisoformat(TODAY)
        bars = [{"date": (end - timedelta(days=30 - i)).isoformat(), "close": 15.0, "adj_close": 15.0} for i in range(30)]
        bars.append({"date": TODAY, "close": self.last, "adj_close": self.last})
        return {"bars": bars, "sources": ["test"]}


def thesis_row(tid):
    return store.one("SELECT * FROM thesis WHERE id=?", (tid,))


class Base(unittest.TestCase):
    def setUp(self):
        self.p = Prices()
        conn = store.db()
        salt._db(), thesis._db(), decisions._db()
        for tbl in ("salt_rule", "salt_trigger", "thesis_review", "thesis", "decision"):
            conn.execute(f"DELETE FROM {tbl}")
        conn.commit()
        patcher = mock.patch.object(thesis, "today", return_value=TODAY)
        patcher.start()
        self.addCleanup(patcher.stop)

    def mk(self, **kw):
        th = {"ticker": "PETR4", "title": "Petro barata", "side": "long", "target": 20, "inval_price": 14,
              "horizon": "2027-06-30", "conviction": 3, "inval_text": "Se o governo mudar a política de preços",
              "catalysts": [{"date": "2026-10-10", "text": "Resultado 3T"}, {"date": "2026-12-01", "text": "Investor day"}],
              **kw}
        return thesis.op({"op": "create", "thesis": th}, self.p)["thesis"]

    def save(self, tid, **kw):
        args = {"calculable_invalidation": thesis.build_calculable_invalidation(thesis.card(tid, self.p)),
                "textual_evidence": [{"kind": "news", "title": "Petrobras muda preços", "date": "2026-10-27",
                                      "url": "https://example.invalid/n1", "source": "Valor", "route": "/api/news?ticker=PETR4"}],
                "ai_interpretation": {"status": "weakened", "summary": "texto da IA"},
                "proposed_change": {"status": "invalidada", "conviction": 1, "decision_note": "Tese invalidada: saída",
                                    "decision_action": "venda"},
                "sources": [{"route": "/api/tese/%d" % tid, "asof": TODAY}, {"route": "/api/news?ticker=PETR4", "asof": TODAY}]}
        args.update(kw)
        return thesis.save_review(tid, **args)["review"]


class SchemaTest(Base):
    def test_table_and_index(self):
        cols = {r[1]: r for r in store.db().execute("PRAGMA table_info(thesis_review)")}
        self.assertEqual(list(cols), ["id", "thesis_id", "created_at", "calculable_invalidation", "textual_evidence",
                                      "ai_interpretation", "proposed_change", "sources", "status", "applied_at"])
        self.assertEqual(cols["id"][5], 1)  # primary key
        for c in ("thesis_id", "created_at", "calculable_invalidation", "textual_evidence", "sources", "status"):
            self.assertEqual(cols[c][3], 1, c)  # NOT NULL
        self.assertEqual(cols["status"][4], "'pending'")
        idx = {r[1] for r in store.db().execute("PRAGMA index_list(thesis_review)")}
        self.assertIn("ix_thesis_review_thesis", idx)

    def test_routes_registered(self):
        def hit(routes, path):
            return any(re.match(p, path) for p, _ in routes)
        self.assertTrue(hit(thesis.ROUTES_GET, "/api/tese/3/reviews"))
        self.assertTrue(hit(thesis.ROUTES_POST, "/api/tese/3/review"))
        self.assertTrue(hit(thesis.ROUTES_POST, "/api/tese/3/review/0123456789abcdef/apply"))
        self.assertFalse(hit(thesis.ROUTES_POST, "/api/tese/3/review/xyz/apply"))


class CalculableTest(Base):
    def test_long_invalidation_triggered(self):
        r = thesis.build_calculable_invalidation({"id": 1, "side": "long", "inval_price": 14, "target": 20,
                                                  "horizon": "2027-01-01"}, {"last": 13.5, "date": TODAY, "source": "b3"})
        by = {c["id"]: c for c in r["checks"]}
        self.assertEqual(by["inval_price"]["status"], "triggered")
        self.assertEqual(by["inval_price"]["source"], "b3")
        self.assertAlmostEqual(by["inval_price"]["distance"], 14 / 13.5 - 1)
        self.assertEqual(by["target"]["status"], "ok")
        self.assertEqual(r["verdict"], "invalidation_triggered")
        self.assertTrue(r["deterministic"])

    def test_short_side_and_target(self):
        r = thesis.build_calculable_invalidation({"side": "short", "inval_price": 30, "target": 20}, {"last": 19.0})
        by = {c["id"]: c["status"] for c in r["checks"]}
        self.assertEqual(by["inval_price"], "ok")
        self.assertEqual(by["target"], "reached")
        self.assertEqual(r["verdict"], "target_reached")

    def test_missing_price_is_unknown_never_zero(self):
        r = thesis.build_calculable_invalidation({"side": "long", "inval_price": 14, "target": 20}, None)
        by = {c["id"]: c for c in r["checks"]}
        self.assertEqual(by["inval_price"]["status"], "unknown")
        self.assertIsNone(by["inval_price"]["value"])
        self.assertIsNone(r["price"]["value"])
        self.assertEqual(r["verdict"], "unknown")
        r = thesis.build_calculable_invalidation({"side": "long", "inval_price": 14}, {"last": 0})  # 0 is not a price
        self.assertEqual({c["id"]: c["status"] for c in r["checks"]}["inval_price"], "unknown")

    def test_horizon_catalysts_and_signals(self):
        r = thesis.build_calculable_invalidation(
            {"side": "long", "horizon": "2026-10-01", "catalysts": json.dumps([{"date": "2026-10-10", "text": "3T"},
                                                                             {"date": "2026-10-11", "text": "x", "done": True},
                                                                             {"date": "2026-12-01", "text": "futuro"}]),
             "inval_text": "texto do usuário"},
            {"last": 15.0}, [{"id": "drop5", "level": "watch", "pt": "queda", "en": "drop", "weight": 2}])
        by = {c["id"]: c for c in r["checks"]}
        self.assertEqual(by["horizon"]["status"], "expired")
        self.assertEqual(by["horizon"]["value"], -27)
        self.assertEqual(by["catalysts"]["status"], "overdue")
        self.assertEqual(by["catalysts"]["overdue"], [{"date": "2026-10-10", "text": "3T"}])
        self.assertEqual(by["inval_price"]["status"], "not_set")
        self.assertEqual(r["verdict"], "attention")
        self.assertEqual(r["signals"], [{"id": "drop5", "level": "watch", "pt": "queda", "en": "drop"}])
        self.assertEqual(r["textual_condition"], "texto do usuário")  # carried, not evaluated

    def test_card_price_fields_are_used(self):
        tid = self.mk()["id"]
        self.p.last = 13.0
        r = thesis.build_calculable_invalidation(thesis.card(tid, self.p))
        self.assertEqual(r["verdict"], "invalidation_triggered")
        self.assertEqual(r["price"]["value"], 13.0)
        self.assertEqual(r["price"]["date"], TODAY)


class SaveTest(Base):
    def test_save_never_touches_thesis_or_decisions(self):
        tid = self.mk()["id"]
        before = thesis_row(tid)
        rules_before = store.rows("SELECT * FROM salt_rule ORDER BY id")
        rv = self.save(tid)
        self.assertRegex(rv["id"], r"^[0-9a-f]{16}$")
        self.assertEqual(rv["status"], "pending")
        self.assertIsNone(rv["applied_at"])
        self.assertTrue(rv["requires_confirmation"])
        self.assertEqual(rv["ai_label"], thesis.AI_LABEL)
        self.assertEqual(thesis_row(tid), before)
        self.assertEqual(store.one("SELECT COUNT(*) AS n FROM decision")["n"], 0)
        self.assertEqual(store.rows("SELECT * FROM salt_rule ORDER BY id"), rules_before)

    def test_three_parts_and_sources_preserved(self):
        tid = self.mk()["id"]
        rv = self.save(tid)
        items = thesis.list_reviews(tid)
        self.assertEqual(len(items), 1)
        got = items[0]
        self.assertEqual(got["id"], rv["id"])
        self.assertTrue(got["calculable_invalidation"]["deterministic"])
        self.assertEqual(got["textual_evidence"][0]["source"], "Valor")
        self.assertEqual(got["ai_interpretation"], {"status": "weakened", "summary": "texto da IA"})
        self.assertEqual(got["sources"], [{"route": f"/api/tese/{tid}", "asof": TODAY},
                                          {"route": "/api/news?ticker=PETR4", "asof": TODAY}])
        self.assertEqual(got["proposed_change"], {"status": "invalidada", "conviction": 1,
                                                  "decision_note": "Tese invalidada: saída", "decision_action": "venda"})
        self.assertNotIn("summary", json.dumps(got["calculable_invalidation"]))  # no AI text in the calculable part

    def test_validation(self):
        tid = self.mk()["id"]
        with self.assertRaises(LookupError):
            self.save(9999)
        for bad in ({"ticker": "VALE3"}, {"body": "x"}, {"status": "talvez"}, {"inval_price": 25},  # 25 ≥ target (long)
                    {"conviction": 9}, {"decision_action": "venda"}, {"decision_note": "x", "decision_action": "pular"}):
            with self.assertRaises(ValueError, msg=bad):
                self.save(tid, proposed_change=bad)
        with self.assertRaises(ValueError):
            self.save(tid, sources="não é lista")
        with self.assertRaises(ValueError):
            self.save(tid, calculable_invalidation={"x": float("nan")})
        self.assertEqual(thesis.list_reviews(tid), [])
        rv = self.save(tid, proposed_change=None, ai_interpretation=None)  # evidence only: nothing to confirm
        self.assertFalse(rv["requires_confirmation"])
        self.assertIsNone(rv["ai_label"])


class ApplyTest(Base):
    def test_apply_without_confirmation_raises_and_changes_nothing(self):
        tid = self.mk()["id"]
        rv = self.save(tid)
        before = thesis_row(tid)
        for confirm in (False, None, "true", 1, "sim"):
            with self.assertRaises(ValueError) as cm:
                thesis.apply_review(tid, rv["id"], confirm=confirm)
            self.assertEqual(str(cm.exception), "confirmação explícita obrigatória / explicit confirmation required")
        self.assertEqual(thesis_row(tid), before)
        self.assertEqual(thesis.list_reviews(tid)[0]["status"], "pending")
        self.assertEqual(store.one("SELECT COUNT(*) AS n FROM decision")["n"], 0)

    def test_apply_confirmed_updates_thesis_logs_decision_and_marks_applied(self):
        tid = self.mk()["id"]
        rv = self.save(tid)
        self.p.last = 13.0
        out = thesis.apply_review(tid, rv["id"], confirm=True, prices_fn=self.p)
        row = thesis_row(tid)
        self.assertEqual(row["status"], "invalidada")
        self.assertEqual(row["conviction"], 1)
        self.assertEqual(row["exit_price"], 13.0)
        self.assertEqual(row["exit_date"], TODAY)
        self.assertEqual(row["target"], 20)  # not in the proposal: unchanged
        self.assertEqual(out["applied_fields"], ["conviction", "status"])
        self.assertEqual(out["review"]["status"], "applied")
        self.assertTrue(out["review"]["applied_at"])
        self.assertFalse(out["review"]["requires_confirmation"])
        dec = store.one("SELECT * FROM decision WHERE id=?", (out["decision_id"],))
        self.assertEqual((dec["thesis_id"], dec["ticker"], dec["action"], dec["reason"], dec["day"]),
                         (tid, "PETR4", "venda", "Tese invalidada: saída", TODAY))
        for r in store.rows("SELECT * FROM salt_rule"):  # closed thesis: its alert rules are switched off
            self.assertEqual(r["enabled"], 0)
        got = thesis.list_reviews(tid)[0]
        self.assertEqual(len(got["sources"]), 2)  # sources survive the apply
        with self.assertRaises(ValueError):
            thesis.apply_review(tid, rv["id"], confirm=True, prices_fn=self.p)  # no double apply
        self.assertEqual(store.one("SELECT COUNT(*) AS n FROM decision")["n"], 1)

    def test_apply_levels_without_decision(self):
        tid = self.mk()["id"]
        rv = self.save(tid, proposed_change={"target": 22, "inval_price": 15, "inval_text": "nova condição"})
        out = thesis.apply_review(tid, rv["id"], confirm=True, prices_fn=self.p)
        row = thesis_row(tid)
        self.assertEqual((row["target"], row["inval_price"], row["inval_text"], row["status"]), (22, 15, "nova condição", "ativa"))
        self.assertIsNone(out["decision_id"])
        vals = sorted(r["value"] for r in store.rows("SELECT value FROM salt_rule"))
        self.assertEqual(vals, [15, 22])  # the linked SALT rules follow the new levels

    def test_stale_proposal_is_revalidated(self):
        tid = self.mk()["id"]
        rv = self.save(tid, proposed_change={"inval_price": 18})  # valid now (target 20)
        thesis.op({"op": "update", "id": tid, "thesis": {"target": 17, "inval_price": 12}}, self.p)
        with self.assertRaises(ValueError):  # 18 ≥ the new target 17: refused, nothing written
            thesis.apply_review(tid, rv["id"], confirm=True, prices_fn=self.p)
        self.assertEqual(thesis.list_reviews(tid)[0]["status"], "pending")
        self.assertEqual(thesis_row(tid)["inval_price"], 12)

    def test_unknown_or_foreign_review(self):
        a, b = self.mk()["id"], self.mk(ticker="VALE3")["id"]
        rv = self.save(a)
        with self.assertRaises(LookupError):
            thesis.apply_review(b, rv["id"], confirm=True)
        with self.assertRaises(ValueError):
            thesis.apply_review(a, "not-an-id", confirm=True)

    def test_delete_thesis_drops_its_reviews(self):
        tid = self.mk()["id"]
        self.save(tid)
        thesis.op({"op": "delete", "id": tid})
        self.assertEqual(store.one("SELECT COUNT(*) AS n FROM thesis_review WHERE thesis_id=?", (tid,))["n"], 0)


class HandlerTest(Base):
    def test_save_handler_recomputes_the_calculable_part(self):
        tid = self.mk()["id"]
        self.p.last = 13.0
        real_prices_for = thesis.prices_for
        with mock.patch.object(thesis, "prices_for", lambda tickers, prices_fn=None: real_prices_for(tickers, self.p)):
            out = thesis.h_review_save({"calculable_invalidation": {"verdict": "intact", "forged": True},
                                        "textual_evidence": [], "sources": [{"route": f"/api/tese/{tid}"}],
                                        "proposed_change": {"status": "invalidada"}}, str(tid))
        calc = out["review"]["calculable_invalidation"]
        self.assertNotIn("forged", calc)
        self.assertEqual(calc["verdict"], "invalidation_triggered")
        self.assertEqual(thesis_row(tid)["status"], "ativa")
        rid = out["review"]["id"]
        with self.assertRaises(ValueError):
            thesis.h_review_apply({"confirm": "true"}, str(tid), rid)  # only the JSON literal true confirms
        with self.assertRaises(ValueError):
            thesis.h_review_apply({}, str(tid), rid)
        with mock.patch.object(thesis, "price_path", lambda t, prices_fn=None: real_price_path(t, self.p)):
            thesis.h_review_apply({"confirm": True}, str(tid), rid)
        self.assertEqual(thesis_row(tid)["status"], "invalidada")
        self.assertEqual(thesis.h_reviews({}, str(tid))["items"][0]["status"], "applied")


real_price_path = thesis.price_path


class ExposureNoteTest(unittest.TestCase):
    def test_new_get_route_is_personal_when_classified(self):
        """The lead classifies /api/tese/<id>/reviews in ai_exposure (personal, like /api/tese/<id>). Until then the
        route is unclassified = refused for the AI — never public."""
        cls = ai_exposure.route_class(r"^/api/tese/(\d+)/reviews$")
        self.assertIn(cls, (None, ai_exposure.PERSONAL))


if __name__ == "__main__":
    unittest.main()
