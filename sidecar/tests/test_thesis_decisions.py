"""TESE (theses linked to SALT rules) and DECI (decision journal) — offline, with a stand-in price path."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from personalbb_worker import decisions, ledger, salt, store, thesis

NOW = datetime(2026, 10, 28, 15, 0, tzinfo=timezone.utc)  # 12:00 in Brasília
TODAY = "2026-10-28"


class Prices:
    """prices_fn stand-in: 60 daily bars ending TODAY, close 10 → 10 + 0.1·i, then .last; proceeds of 2 % paid
    after 2026-10-01 (adj_close = 0.98 × close before it). .fail makes every ticker raise."""

    def __init__(self, last=16.0):
        self.last, self.fail, self.calls = last, False, 0

    def bars(self):
        end = date.fromisoformat(TODAY)
        out = []
        for i in range(59):
            d = (end - timedelta(days=59 - i)).isoformat()
            c = round(10 + 0.1 * i, 4)
            out.append({"date": d, "close": c, "adj_close": round(c * 0.98, 4) if d <= "2026-10-01" else c, "volume": 1e6})
        out.append({"date": TODAY, "close": self.last, "adj_close": self.last, "volume": 1e6})
        return out

    def __call__(self, ticker):
        self.calls += 1
        if self.fail:
            raise LookupError("sem preços")
        return {"security": {"ticker": ticker}, "bars": self.bars(), "sources": ["test"]}


def rules():
    return {r["id"]: r for r in store.rows("SELECT * FROM salt_rule ORDER BY id")}


class Base(unittest.TestCase):
    def setUp(self):
        self.p = Prices()
        conn = store.db()
        salt._db(), thesis._db(), decisions._db()
        for tbl in ("salt_rule", "salt_trigger", "thesis", "decision", "ledger_txn"):
            conn.execute(f"DELETE FROM {tbl}")
        conn.commit()
        patcher = mock.patch.object(thesis, "today", return_value=TODAY)
        patcher.start()
        self.addCleanup(patcher.stop)

    def mk(self, **kw):
        th = {"ticker": "petr4", "title": "Petro barata", "side": "long", "target": 20, "inval_price": 14,
              "horizon": "2027-06-30", "conviction": 4, "body": "## Tese\n- **FCF** alto",
              "catalysts": [{"date": "2026-11-10", "text": "Resultado 3T"}, {"date": "2026-10-01", "text": "Passado", "done": True}], **kw}
        return thesis.op({"op": "create", "thesis": th}, self.p)


class ThesisTest(Base):
    def test_create_links_salt_rules_and_entry_price(self):
        r = self.mk()
        th = r["thesis"]
        self.assertEqual(r["warnings"], [])
        self.assertEqual(th["ticker"], "PETR4")
        self.assertEqual(th["entry_price"], 16.0)
        self.assertEqual(th["entry_date"], TODAY)
        rs = rules()
        self.assertEqual(rs[th["target_rule"]]["kind"], "above")
        self.assertEqual(rs[th["target_rule"]]["value"], 20)
        self.assertEqual(rs[th["inval_rule"]]["kind"], "below")
        self.assertEqual(rs[th["inval_rule"]]["value"], 14)
        self.assertIn(f"TESE #{th['id']}", rs[th["target_rule"]]["note"])
        self.assertEqual(th["rules"]["target"]["state"], "armada")
        self.assertEqual([c["text"] for c in th["catalysts"]], ["Passado", "Resultado 3T"])  # sorted by date

    def test_validation(self):
        for bad in ({"ticker": "pe tr"}, {"title": " "}, {"side": "flat"}, {"conviction": 6}, {"target": -1},
                    {"target": 14, "inval_price": 20}, {"horizon": "30/06/2027"}, {"catalysts": [{"date": "2026-11-01"}]}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.mk(**bad)
        with self.assertRaises(ValueError):  # short: invalidation must sit above the target
            self.mk(side="short", target=12, inval_price=10)

    def test_card_prices_distances_and_pnl(self):
        tid = self.mk()["thesis"]["id"]
        self.p.last = 17.6
        c = thesis.card(tid, self.p)
        self.assertAlmostEqual(c["last"], 17.6)
        self.assertAlmostEqual(c["pnl"], 0.1)                  # 17.6 / 16 − 1
        self.assertAlmostEqual(c["to_target"], 20 / 17.6 - 1)
        self.assertAlmostEqual(c["to_inval"], 14 / 17.6 - 1)
        self.assertAlmostEqual(c["progress"], 1.6 / 4)
        self.assertEqual(c["days_to_horizon"], (date(2027, 6, 30) - date(2026, 10, 28)).days)
        self.assertEqual(c["next_catalyst"]["text"], "Resultado 3T")
        self.assertEqual(c["flags"], [])
        self.p.last = 13.5
        self.assertEqual(thesis.card(tid, self.p)["flags"], ["invalidacao"])

    def test_short_side_swaps_rules_and_sign(self):
        th = self.mk(side="short", target=12, inval_price=18)["thesis"]
        rs = rules()
        self.assertEqual((rs[th["target_rule"]]["kind"], rs[th["inval_rule"]]["kind"]), ("below", "above"))
        self.p.last = 14.4
        c = thesis.card(th["id"], self.p)
        self.assertAlmostEqual(c["pnl"], -(14.4 / 16 - 1))     # price fell 10 %: a short gains 10 %

    def test_update_levels_alerts_off_and_missing_rule(self):
        th = self.mk()["thesis"]
        tid, tr, ir = th["id"], th["target_rule"], th["inval_rule"]
        th = thesis.op({"op": "update", "id": tid, "thesis": {"target": 22, "inval_price": None}}, self.p)["thesis"]
        rs = rules()
        self.assertEqual(rs[tr]["value"], 22)
        self.assertNotIn(ir, rs)
        self.assertIsNone(th["inval_rule"])
        salt.rules_op({"op": "delete", "id": tr})              # deleted in SALT by hand
        self.assertEqual(thesis.card(tid, self.p)["rules"]["target"]["state"], "ausente")
        th = thesis.op({"op": "update", "id": tid, "thesis": {"title": "Petro barata (rev.)"}}, self.p)["thesis"]
        self.assertNotEqual(th["target_rule"], tr)             # recreated on save
        self.assertEqual(rules()[th["target_rule"]]["value"], 22)
        thesis.op({"op": "update", "id": tid, "thesis": {"alerts": False}}, self.p)
        self.assertEqual(rules(), {})

    def test_status_disables_rules_and_freezes_exit(self):
        th = self.mk()["thesis"]
        self.p.last = 20.8
        c = thesis.op({"op": "status", "id": th["id"], "status": "realizada"}, self.p)["thesis"]
        self.assertEqual(c["status"], "realizada")
        self.assertEqual(c["exit_price"], 20.8)
        self.assertTrue(all(not r["enabled"] for r in rules().values()))
        self.p.last = 25
        c = thesis.card(th["id"], self.p)
        self.assertAlmostEqual(c["pnl"], 20.8 / 16 - 1)        # frozen at the exit price
        self.assertEqual(c["rules"]["target"]["state"], "desligada")
        c = thesis.op({"op": "status", "id": th["id"], "status": "ativa"}, self.p)["thesis"]
        self.assertIsNone(c["exit_price"])
        self.assertTrue(all(r["enabled"] for r in rules().values()))
        with self.assertRaises(ValueError):
            thesis.op({"op": "status", "id": th["id"], "status": "talvez"}, self.p)

    def test_closed_total_return_ignores_proceeds_after_exit(self):
        # entry and exit both before the 2 % proceeds of 2026-10-01: the total return equals the price move
        th = self.mk()["thesis"]
        p = thesis.price_path("PETR4", self.p)
        e, x = thesis.bar_on(p, "2026-09-10"), thesis.bar_on(p, "2026-09-25")
        m = thesis.moves(p, e[1], e[0], 1, x[1], x[0])
        self.assertAlmostEqual(m["move_tr"], m["move"])
        conn = store.db()
        with conn:
            conn.execute("UPDATE thesis SET status='encerrada', entry_price=?, entry_date=?, exit_price=?, exit_date=?, "
                         "closed_at=? WHERE id=?", (e[1], e[0], x[1], x[0], x[0] + "T18:00:00+00:00", th["id"]))
        c = thesis.card(th["id"], self.p)
        self.assertAlmostEqual(c["pnl"], x[1] / e[1] - 1)
        self.assertAlmostEqual(c["pnl_tr"], c["pnl"])
        # still open across the payout: the proceeds count (entry scaled by 0.98)
        m = thesis.moves(p, e[1], e[0], 1)
        self.assertAlmostEqual(m["move_tr"], p["last"] / (e[1] * 0.98) - 1, places=3)

    def test_salt_trigger_shows_as_fired(self):
        th = self.mk()["thesis"]
        self.p.last = 19.0
        salt.check(NOW, self.p)
        self.p.last = 20.5
        salt.check(NOW + timedelta(minutes=1), self.p)
        c = thesis.card(th["id"], self.p)
        tgt = c["rules"]["target"]
        self.assertEqual(tgt["state"], "disparou")
        self.assertTrue(tgt["fired_today"])
        self.assertFalse(tgt["armed"])
        self.assertIn("cruzou acima", tgt["last_trigger"]["message"])
        self.assertEqual(c["rules"]["inval"]["state"], "armada")
        self.assertEqual(c["flags"], ["alvo"])

    def test_listing_filters_upcoming_and_price_errors(self):
        self.mk()
        self.mk(ticker="VALE3", title="Minério", side="short", target=12, inval_price=18)
        tid = self.mk(ticker="ITUB4", title="Banco", catalysts=[])["thesis"]["id"]
        thesis.op({"op": "status", "id": tid, "status": "encerrada"}, self.p)
        d = thesis.listing(prices_fn=self.p)
        self.assertEqual(d["count"], 3)
        self.assertEqual(d["theses"][-1]["status"], "encerrada")   # open ones first
        self.assertEqual(d["counts"]["ativa"], 2)
        self.assertEqual(thesis.listing(status="ativa", side="short", prices_fn=self.p)["count"], 1)
        self.assertEqual(thesis.listing(text="minério", prices_fn=self.p)["theses"][0]["ticker"], "VALE3")
        self.assertEqual([c["text"] for c in d["upcoming_catalysts"]], ["Resultado 3T", "Resultado 3T"])
        self.p.fail = True
        d = thesis.listing(prices_fn=self.p)
        self.assertTrue(all(o["price_error"] and o["last"] is None for o in d["theses"]))
        self.assertNotIn("body", d["theses"][0])

    def test_entry_filled_later_when_prices_were_missing(self):
        self.p.fail = True
        th = self.mk()["thesis"]
        self.assertIsNone(th["entry_price"])
        self.p.fail = False
        c = thesis.card(th["id"], self.p)
        self.assertEqual(c["entry_price"], 16.0)               # close on/before the creation day (today here)

    def test_delete_removes_rules_and_unlinks_decisions(self):
        tid = self.mk()["thesis"]["id"]
        did = decisions.op({"op": "create", "decision": {"ticker": "PETR4", "action": "compra", "reason": "tese", "thesis_id": tid}}, self.p)["decision"]["id"]
        self.assertEqual(thesis.card(tid, self.p)["decisions"][0]["id"], did)
        r = thesis.op({"op": "delete", "id": tid}, self.p)
        self.assertEqual(r["decisions_unlinked"], 1)
        self.assertEqual(rules(), {})
        self.assertIsNone(decisions.detail(did, self.p)["thesis_id"])
        with self.assertRaises(LookupError):
            thesis.card(tid, self.p)


class DecisionTest(Base):
    def dec(self, **kw):
        d = {"ticker": "PETR4", "action": "compra", "reason": "barata", "day": "2026-10-08", **kw}
        return decisions.op({"op": "create", "decision": d}, self.p)["decision"]

    def test_price_from_bar_close_and_signed_move(self):
        d = self.dec()
        # 2026-10-08 is bar i = 39 (TODAY − 20 days): close 13.9
        self.assertAlmostEqual(d["price"], 13.9)
        self.assertEqual(d["price_day"], "2026-10-08")
        self.assertAlmostEqual(d["move"], 16 / 13.9 - 1)
        self.assertAlmostEqual(d["signed"], d["move"])
        s = self.dec(action="venda")
        self.assertAlmostEqual(s["signed"], -(16 / 13.9 - 1))
        old = self.dec(day="2026-09-20")                       # before the proceeds: total return > price return
        self.assertGreater(old["move_tr"], old["move"])
        self.assertEqual(self.dec(action="não fazer")["action"], "nao_fazer")

    def test_ledger_link_price_and_validation(self):
        buy = ledger.add({"kind": "BUY", "ticker": "PETR4", "qty": 100, "price": 13.5, "trade_date": "2026-10-08"})["id"]
        other = ledger.add({"kind": "BUY", "ticker": "VALE3", "qty": 10, "price": 60, "trade_date": "2026-10-08"})["id"]
        gone = ledger.add({"kind": "BUY", "ticker": "PETR4", "qty": 1, "price": 1, "trade_date": "2026-10-08"})["id"]
        rev = ledger.reverse(gone)["id"]
        d = self.dec(ledger_ids=[buy])
        self.assertEqual(d["price"], 13.5)
        self.assertEqual(d["price_basis"], f"ledger #{buy}")
        self.assertEqual(d["ledger"][0]["id"], buy)
        self.assertEqual(self.dec(ledger_ids=[buy], price=13.0)["price_basis"], "manual")
        # an edit that does not touch the price re-derives it (still the ledger's, not "manual")
        u = decisions.op({"op": "update", "id": d["id"], "decision": {"reason": "outra"}}, self.p)["decision"]
        self.assertEqual((u["price"], u["price_basis"]), (13.5, f"ledger #{buy}"))
        u = decisions.op({"op": "update", "id": d["id"], "decision": {"ledger_ids": []}}, self.p)["decision"]
        self.assertNotEqual(u["price_basis"], "manual")
        self.assertNotEqual(u["price"], 13.5)                  # unlinked: back to the day's close
        m = decisions.op({"op": "update", "id": d["id"], "decision": {"price": 12.0}}, self.p)["decision"]
        m = decisions.op({"op": "update", "id": d["id"], "decision": {"reason": "mais uma"}}, self.p)["decision"]
        self.assertEqual((m["price"], m["price_basis"]), (12.0, "manual"))   # a typed price is kept
        for bad in ([other], [rev], [99999], ["x"]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.dec(ledger_ids=bad)
        picks = decisions.ledger_pick("PETR4")["entries"]
        self.assertEqual([e["id"] for e in picks], [buy])      # the reversed one and the reversal are left out

    def test_validation(self):
        for bad in ({"action": "comprar muito"}, {"reason": ""}, {"confidence": 0}, {"day": "2030-01-01"},
                    {"size": -1}, {"size_unit": "lots"}, {"thesis_id": 999}, {"tags": [f"t{i}" for i in range(13)]}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.dec(**bad)

    def test_review_freezes_move_and_stats(self):
        a = self.dec(tags=["Dividendos", "#valor"], emotions=["fomo"], confidence=4, review_date="2026-10-20")
        b = self.dec(action="venda", tags="valor", confidence=2, review_date="2026-10-20")
        self.dec(action="manter", confidence=4, review_date="2026-12-01")
        self.assertEqual(a["tags"], ["dividendos", "valor"])
        d = decisions.listing(prices_fn=self.p)
        self.assertEqual([x["id"] for x in d["stats"]["due"]], [a["id"], b["id"]])
        r = decisions.op({"op": "review", "id": a["id"], "review": {"outcome": "bom", "right": "comprou barato", "grade": 5}}, self.p)["decision"]
        self.assertAlmostEqual(r["review"]["move"], 16 / 13.9 - 1)
        self.assertEqual(r["review"]["price"], 16.0)
        decisions.op({"op": "review", "id": b["id"], "review": {"outcome": "ruim", "wrong": "vendeu cedo", "grade": 2}}, self.p)
        self.p.last = 30                                       # later prices do not move a frozen review
        r = decisions.op({"op": "review", "id": a["id"], "review": {"outcome": "bom", "right": "texto novo", "grade": 5}}, self.p)["decision"]
        self.assertAlmostEqual(r["review"]["move"], 16 / 13.9 - 1)
        self.assertAlmostEqual(r["move"], 30 / 13.9 - 1)       # the live move still follows the price
        d = decisions.listing(prices_fn=self.p)
        o = d["stats"]["overall"]
        self.assertEqual((o["n"], o["reviewed"], o["good"], o["bad"]), (3, 2, 1, 1))
        self.assertAlmostEqual(o["hit_rate"], 0.5)
        self.assertAlmostEqual(o["price_hit_rate"], 2 / 3)    # a (+ frozen), b (− frozen), manter (+ live)
        self.assertEqual(o["avg_grade"], 3.5)
        self.assertEqual(o["due"], 0)
        tags = {(g["kind"], g["label"]): g for g in d["stats"]["by_tag"]}
        self.assertEqual(tags[("tag", "valor")]["n"], 2)
        self.assertEqual(tags[("emoção", "fomo")]["good"], 1)
        acts = {g["action"]: g for g in d["stats"]["by_action"]}
        self.assertEqual(set(acts), {"compra", "venda", "manter"})
        self.assertEqual({g["confidence"]: g["n"] for g in d["stats"]["by_confidence"]}, {2: 1, 4: 2})
        self.assertEqual(decisions.listing(only="reviewed", prices_fn=self.p)["count"], 2)
        self.assertEqual(decisions.listing(tag="fomo", prices_fn=self.p)["count"], 1)
        r = decisions.op({"op": "review", "id": a["id"], "review": None}, self.p)["decision"]
        self.assertIsNone(r["review"])
        with self.assertRaises(ValueError):
            decisions.op({"op": "review", "id": a["id"], "review": {"outcome": "ótimo"}}, self.p)

    def test_update_delete_and_no_prices(self):
        d = self.dec()
        u = decisions.op({"op": "update", "id": d["id"], "decision": {"plan_stop": 15, "plan_exit": 20, "reason": "nova razão"}}, self.p)["decision"]
        self.assertEqual(u["reason"], "nova razão")
        self.assertEqual(u["ticker"], "PETR4")
        self.assertFalse(u["stop_hit"])
        self.p.fail = True
        x = decisions.detail(d["id"], self.p)
        self.assertIsNone(x["move"])
        self.assertTrue(x["price_error"])
        decisions.op({"op": "delete", "id": d["id"]}, self.p)
        with self.assertRaises(LookupError):
            decisions.detail(d["id"], self.p)


class RoutesTest(unittest.TestCase):
    def test_route_patterns_and_docstrings(self):
        import re
        paths = {"/api/tese": thesis.h_list, "/api/tese/12": thesis.h_card, "/api/tese/12/reviews": thesis.h_reviews,
                 "/api/deci": decisions.h_list, "/api/deci/stats": decisions.h_stats,
                 "/api/deci/ledger": decisions.h_ledger, "/api/deci/7": decisions.h_detail}
        routes = thesis.ROUTES_GET + decisions.ROUTES_GET
        for path, fn in paths.items():
            hit = [f for p, f in routes if re.match(p, path)]
            self.assertEqual(hit, [fn], path)
            self.assertTrue(fn.__doc__, path)
        posts = thesis.ROUTES_POST + decisions.ROUTES_POST
        self.assertEqual(sorted(p for p, _ in posts), [
            r"^/api/deci$",
            r"^/api/tese$",
            r"^/api/tese/(\d+)/review$",
            r"^/api/tese/(\d+)/review/([0-9a-f]+)/apply$",
        ])


if __name__ == "__main__":
    unittest.main()
