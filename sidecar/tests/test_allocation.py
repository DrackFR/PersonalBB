"""ALOC (allocation.py): model storage and validation, drift and bands, tagging, read-only rebalance (contrib / full,
lots, tax flag), optimiser recalc, target history for the research tearsheet. Offline: prices are price_bar rows, the
PTAX series and the price path for members not held are stubbed."""

from _isolation import TMP as _TMP  # noqa: F401  (must precede package import)

import unittest  # noqa: E402
from unittest import mock  # noqa: E402

from personalbb_worker import allocation as al  # noqa: E402
from personalbb_worker import ledger, store  # noqa: E402

TODAY = "2026-06-30"
PTAX = {"USD": (["2026-01-02"], {"2026-01-02": 5.0})}


def _clear():
    al._db()
    conn = store.db()
    for t in ("ledger_txn", "price_bar", *al.TABLES):
        conn.execute(f"DELETE FROM {t}")
    conn.commit()


def _price(ticker, close, day="2026-06-29"):
    conn = store.db()
    conn.execute("INSERT OR REPLACE INTO price_bar(ticker, date, close, source, ingested_at) VALUES (?,?,?,?,?)",
                 (ticker, day, close, "test", "2026-06-29T00:00:00Z"))
    conn.commit()


def _buy(ticker, qty, price, currency="BRL", account="PRINCIPAL", day="2026-02-02"):
    ledger.add({"kind": "BUY", "ticker": ticker, "qty": qty, "price": price, "currency": currency, "account": account,
                "trade_date": day})


def _no_network(*_a, **_k):
    raise AssertionError("network path called")


class Base(unittest.TestCase):
    def setUp(self):
        _clear()
        self.addCleanup(_clear)  # leave no ledger / price rows for the next module on this worker
        patches = [mock.patch.object(al, "today", lambda: TODAY),
                   mock.patch.object(ledger, "_ptax", lambda curs, since: {c: PTAX[c] for c in curs if c in PTAX}),
                   mock.patch.object(al, "_price_lookup", _no_network)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def model(self, sleeves, **kw):
        return al.create_model({"name": kw.pop("name", "Aposentadoria"), "sleeves": sleeves, **kw})


class TickerTest(unittest.TestCase):
    def test_norm_ticker(self):
        self.assertEqual(al.norm_ticker("nvda"), "NVDA.US")
        self.assertEqual(al.norm_ticker("PETR4.SA"), "PETR4")
        self.assertEqual(al.norm_ticker(" petr4 "), "PETR4")
        self.assertEqual(al.norm_ticker("btcbrl.cr"), "BTC-BRL.CRYPTO")
        self.assertEqual(al.norm_ticker("IVVB11"), "IVVB11")
        with self.assertRaises(ValueError):
            al.norm_ticker("!!")

    def test_base_and_class(self):
        self.assertEqual(al.base("NVDA.US"), "NVDA")
        self.assertEqual(al.base("petr4.sa"), "PETR4")
        self.assertEqual(al.class_of("ITUB4"), "ACOES_BR")
        self.assertEqual(al.class_of("AAPL34"), "ACOES_US")
        self.assertEqual(al.class_of("NVDA.US"), "ACOES_US")
        self.assertEqual(al.class_of("BTC-BRL.CRYPTO"), "CRIPTO")
        self.assertIsNone(al.class_of("BOVA11"))  # units, FIIs and ETFs all end in 11: no guess

    def test_currency_of(self):
        self.assertEqual(al.currency_of("NVDA.US"), "USD")
        self.assertEqual(al.currency_of("PETR4"), "BRL")
        self.assertEqual(al.currency_of("BTC-BRL.CRYPTO"), "BRL")
        self.assertEqual(al.currency_of("BTC-USDT.CRYPTO"), "USD")
        self.assertIsNone(al.currency_of("SAP.DE.YF"))

    def test_waterfill(self):
        self.assertEqual(al.waterfill([100, 50, -20], 60), [55.0, 5.0, 0.0])
        self.assertEqual(al.waterfill([100, 50, -20], 500), [100, 50, 0.0])
        self.assertEqual(al.waterfill([10, 10], 0), [0.0, 0.0])
        got = al.waterfill([30, 30, 30], 30)
        self.assertAlmostEqual(sum(got), 30)
        self.assertTrue(all(abs(x - 10) < 1e-9 for x in got))


class ValidationTest(Base):
    def test_targets_must_add_to_100(self):
        with self.assertRaisesRegex(ValueError, "somam 90"):
            self.model([{"name": "A", "target_pct": 50}, {"name": "B", "target_pct": 40}])
        m = self.model([{"name": "A", "target_pct": 50}, {"name": "B", "target_pct": 50.005}])
        self.assertTrue(m["valid"])

    def test_empty_model_is_saved_but_not_valid(self):
        m = self.model([])
        self.assertFalse(m["valid"])
        self.assertTrue(m["problems"])
        with self.assertRaisesRegex(ValueError, "incompleto"):
            al.rebalance(m["id"], 1000, "contrib")

    def test_bad_inputs(self):
        cases = [
            ([{"name": "A", "target_pct": 50}, {"name": "a", "target_pct": 50}], "repetida"),
            ([{"name": "A", "target_pct": 50, "members": [{"ticker": "PETR4", "weight_pct": 50}]},
              {"name": "B", "target_pct": 50, "members": [{"ticker": "PETR4.SA", "weight_pct": 50}]}], "duas classes"),
            ([{"name": "A", "target_pct": 100, "members": [{"ticker": "PETR4", "weight_pct": 70},
                                                           {"ticker": "VALE3", "weight_pct": 40}]}], "mais de 100"),
            ([{"name": "A", "target_pct": 100, "members": [{"ticker": "PETR4"}]}], "obrigatório"),
            ([{"name": "A", "target_pct": 100, "method": "MAGIC"}], "método"),
            ([{"name": "A", "target_pct": 100, "asset_class": "OURO"}], "classe de ativo"),
            ([{"name": "A", "target_pct": 100, "band_pct": 80}], "banda"),
            ([{"name": "", "target_pct": 100}], "obrigatório"),
            ([{"name": "A", "target_pct": "abc"}], "inválido"),
            ([{"name": "A", "target_pct": 100, "members": [{"ticker": "PETR4", "weight_pct": 50},
                                                           {"ticker": "petr4", "weight_pct": 50}]}], "repetido"),
        ]
        for sleeves, msg in cases:
            with self.subTest(msg=msg), self.assertRaisesRegex(ValueError, msg):
                self.model(sleeves)
        with self.assertRaisesRegex(ValueError, "nome"):
            al.create_model({"sleeves": []})
        with self.assertRaisesRegex(ValueError, "futura"):
            self.model([], as_of="2026-07-01")

    def test_op_dispatch(self):
        with self.assertRaisesRegex(ValueError, "op deve ser"):
            al.op({"op": "explode"})
        with self.assertRaisesRegex(ValueError, "objeto"):
            al.op([1])
        out = al.op({"op": "create", "model": {"name": "X", "sleeves": [{"name": "Tudo", "target_pct": 100}]}})
        self.assertTrue(out["ok"])
        self.assertEqual(out["model"]["sleeves"][0]["rest_pct"], 100.0)  # class-only sleeve

    def test_not_found(self):
        with self.assertRaises(al.NotFound) as cm:
            al.h_model({}, "999")
        self.assertEqual(cm.exception.status, 404)
        m = self.model([{"name": "A", "target_pct": 100}])
        with self.assertRaises(al.NotFound):
            al.update_model(m["id"], {"sleeves": [{"id": 12345, "name": "A", "target_pct": 100}]})
        with self.assertRaises(al.NotFound):
            al.set_tags(m["id"], [{"ticker": "PETR4", "sleeve_id": 12345}])
        al.delete_model(m["id"])
        with self.assertRaises(al.NotFound):
            al.load_model(m["id"])


class DriftTest(Base):
    def setUp(self):
        super().setUp()
        _buy("PETR4", 100, 30)
        _price("PETR4", 40)            # 4 000
        _buy("VALE3", 100, 60)
        _price("VALE3", 60)            # 6 000
        _buy("NVDA.US", 10, 90, "USD")
        _price("NVDA.US", 100)         # 1 000 USD × 5 = 5 000
        _buy("ITUB4", 100, 25)
        _price("ITUB4", 30)            # 3 000, not a member: untagged
        _buy("BTC-BRL.CRYPTO", 0.01, 300000)  # no price_bar row: unpriced
        self.m = self.model([
            {"name": "Ações", "asset_class": "ACOES_BR", "target_pct": 60,
             "members": [{"ticker": "PETR4", "weight_pct": 50}, {"ticker": "VALE3", "weight_pct": 50}]},
            {"name": "EUA", "target_pct": 30, "method": "EW", "members": [{"ticker": "NVDA"}]},
            {"name": "Cripto", "asset_class": "CRIPTO", "target_pct": 10, "band_pct": 2},
        ])
        self.sid = {s["name"]: s["id"] for s in self.m["sleeves"]}

    def test_current_vs_target(self):
        d = al.h_model({}, str(self.m["id"]))
        self.assertEqual(d["total"], 18000.0)
        acoes, eua, cripto = d["sleeves"]
        self.assertAlmostEqual(acoes["current_pct"], 10000 / 18000 * 100, places=6)
        self.assertAlmostEqual(acoes["drift_pp"], 10000 / 18000 * 100 - 60, places=6)
        self.assertAlmostEqual(acoes["drift_value"], 10000 - 0.6 * 18000, places=2)
        self.assertFalse(acoes["out_of_band"])            # −4.4 p.p. inside 5
        self.assertEqual(eua["members"][0]["ticker"], "NVDA.US")
        self.assertEqual(eua["members"][0]["value"], 5000.0)   # USD at the ledger's PTAX
        self.assertTrue(eua["members"][0]["held"])
        self.assertEqual(cripto["value"], 0.0)
        self.assertTrue(cripto["out_of_band"])            # −10 p.p. outside 2
        self.assertEqual(cripto["rest"]["target_pct"], 10.0)
        # member level: PETR4 target 30 %, at 22.2 %, band 5 × 50 % = 2.5 p.p.
        petr = acoes["members"][0]
        self.assertEqual(petr["target_pct"], 30.0)
        self.assertEqual(petr["band_pp"], 2.5)
        self.assertTrue(petr["out_of_band"])
        # untagged ITUB4 with a suggestion from the sleeve's class; BTC without a price
        self.assertEqual([u["ticker"] for u in d["untagged"]], ["ITUB4"])
        self.assertEqual(d["untagged"][0]["suggest"], {"sleeve_id": self.sid["Ações"], "name": "Ações"})
        self.assertAlmostEqual(d["untagged_pct"], 3000 / 18000 * 100, places=6)
        self.assertEqual([u["ticker"] for u in d["unpriced"]], ["BTC-BRL.CRYPTO"])
        self.assertIsNone(d["unpriced"][0]["sleeve_id"])
        self.assertEqual(d["flags"], {"out_of_band": 1, "untagged": 1, "unpriced": 1, "needs_recalc": 0})
        self.assertEqual(d["history"][0]["reason"], "create")

    def test_tag_exclude_untag(self):
        mid = self.m["id"]
        out = al.op({"op": "tag", "id": mid, "tags": [{"ticker": "ITUB4", "sleeve_id": self.sid["Ações"]},
                                                       {"ticker": "BTC-BRL.CRYPTO", "sleeve_id": self.sid["Cripto"]}]})
        self.assertEqual(out["tags"], {"BTC-BRL.CRYPTO": self.sid["Cripto"], "ITUB4": self.sid["Ações"]})
        d = al.valued(mid)
        acoes = d["sleeves"][0]
        self.assertEqual(acoes["value"], 13000.0)
        self.assertEqual([o["ticker"] for o in acoes["others"]], ["ITUB4"])
        self.assertEqual(d["untagged"], [])
        self.assertEqual(d["sleeves"][2]["unpriced"], ["BTC-BRL.CRYPTO"])
        self.assertEqual(d["unpriced"][0]["sleeve_id"], self.sid["Cripto"])
        al.set_tags(mid, {"ticker": "ITUB4", "exclude": True})
        d = al.valued(mid)
        self.assertEqual(d["total"], 15000.0)
        self.assertEqual([e["ticker"] for e in d["excluded"]], ["ITUB4"])
        al.set_tags(mid, {"ticker": "ITUB4"})
        self.assertEqual([u["ticker"] for u in al.valued(mid)["untagged"]], ["ITUB4"])

    def test_refresh_asks_the_price_path_for_unpriced(self):
        calls = []

        def lookup(tickers):
            calls.append(list(tickers))
            _price("BTC-BRL.CRYPTO", 400000)   # the price path fills price_bar, as app.h_prices does
            return {t: {"last": 400000, "date": "2026-06-29", "source": "test"} for t in tickers}
        with mock.patch.object(al, "_price_lookup", lookup):
            d = al.h_model({"refresh": "1"}, str(self.m["id"]))
        self.assertEqual(calls, [["BTC-BRL.CRYPTO"]])
        self.assertEqual(d["refreshed"], {"BTC-BRL.CRYPTO": "ok"})
        self.assertEqual(d["unpriced"], [])
        self.assertEqual(d["total"], 22000.0)

    def test_account_scope(self):
        _buy("WEGE3", 100, 40, account="OUTRA")
        _price("WEGE3", 40)
        al.update_model(self.m["id"], {"account": "OUTRA"})
        d = al.valued(self.m["id"])
        self.assertEqual(d["total"], 4000.0)
        self.assertEqual([u["ticker"] for u in d["untagged"]], ["WEGE3"])
        self.assertEqual(d["accounts"], ["OUTRA", "PRINCIPAL"])

    def test_deleting_a_sleeve_drops_its_tags(self):
        mid = self.m["id"]
        al.set_tags(mid, {"ticker": "ITUB4", "sleeve_id": self.sid["Ações"]})
        al.update_model(mid, {"sleeves": [
            {"id": self.sid["EUA"], "name": "EUA", "target_pct": 50, "method": "EW", "members": [{"ticker": "NVDA.US"}]},
            {"id": self.sid["Cripto"], "name": "Cripto", "target_pct": 50}]})
        m = al.load_model(mid)
        self.assertEqual(m["tags"], {})
        self.assertEqual([s["id"] for s in m["sleeves"]], [self.sid["EUA"], self.sid["Cripto"]])

    def test_list_and_duplicate(self):
        al.set_tags(self.m["id"], {"ticker": "ITUB4", "sleeve_id": self.sid["Ações"]})
        cp = al.op({"op": "duplicate", "id": self.m["id"]})["model"]
        self.assertEqual(cp["name"], "Aposentadoria (cópia)")
        self.assertEqual([s["name"] for s in cp["sleeves"]], ["Ações", "EUA", "Cripto"])
        self.assertEqual(cp["sleeves"][1]["method"], "EW")
        self.assertEqual(cp["tags"], {"ITUB4": cp["sleeves"][0]["id"]})
        lst = al.h_list({})
        self.assertEqual([m["name"] for m in lst["models"]], ["Aposentadoria", "Aposentadoria (cópia)"])
        self.assertEqual(lst["models"][0]["n_sleeves"], 3)
        self.assertEqual(lst["models"][0]["n_members"], 3)
        self.assertTrue(lst["models"][0]["valid"])
        self.assertIn("PRINCIPAL", lst["accounts"])
        self.assertEqual(lst["default_band"], 5.0)


class RebalanceTest(Base):
    def setUp(self):
        super().setUp()
        _buy("PETR4", 100, 30)
        _price("PETR4", 40)            # 4 000
        self.m = self.model([
            {"name": "A", "target_pct": 50, "members": [{"ticker": "PETR4", "weight_pct": 100}]},
            {"name": "B", "target_pct": 50, "members": [{"ticker": "VALE3", "weight_pct": 100}]},
        ])

    def test_contrib_buys_the_gap_with_lots(self):
        _price("VALE3", 60)            # stored price: no network
        std = al.h_rebalance({"cash": "4000", "mode": "contrib"}, str(self.m["id"]))
        self.assertTrue(std["read_only"])
        self.assertEqual(std["rows"], [])          # a standard lot of VALE3 (6 000) does not fit in 4 000
        self.assertEqual(std["summary"]["leftover"], 4000.0)
        self.assertTrue(any("fracionário" in n for n in std["notes"]))
        frac = al.h_rebalance({"cash": "4000", "mode": "contrib", "frac": "1"}, str(self.m["id"]))
        (row,) = frac["rows"]
        self.assertEqual((row["action"], row["ticker"], row["qty"], row["lot"]), ("BUY", "VALE3", 66, 1.0))
        self.assertEqual(row["value"], 3960.0)
        self.assertEqual(frac["summary"]["leftover"], 40.0)
        self.assertEqual(frac["summary"]["sells"], 0)
        self.assertEqual(ledger.entries()[-1]["ticker"], "PETR4")  # nothing written to the ledger

    def test_contrib_never_sells(self):
        _price("VALE3", 10)
        _buy("VALE3", 100, 10)          # 1 000 vs 4 000: PETR4 over target
        d = al.rebalance(self.m["id"], 1000, "contrib", frac=True)
        self.assertEqual({r["action"] for r in d["rows"]}, {"BUY"})
        self.assertEqual([r["ticker"] for r in d["rows"]], ["VALE3"])
        self.assertEqual(d["rows"][0]["qty"], 100)

    def test_full_sells_rounded_and_flags_gain(self):
        _buy("VALE3", 50, 20)
        _price("VALE3", 20)             # 1 000; total 5 000, targets 2 500 each
        d = al.rebalance(self.m["id"], 0, "full", frac=True)
        sell, buy = d["rows"]
        self.assertEqual((sell["action"], sell["ticker"], sell["qty"]), ("SELL", "PETR4", 37))
        self.assertEqual(sell["value"], -1480.0)
        self.assertEqual(sell["gain_est"], 370.0)        # (40 − 30) × 37
        self.assertTrue(sell["ir_flag"])
        self.assertEqual((buy["action"], buy["ticker"], buy["qty"]), ("BUY", "VALE3", 74))
        self.assertEqual(d["summary"]["proceeds"], 1480.0)
        self.assertEqual(d["summary"]["leftover"], 0.0)
        self.assertEqual(d["summary"]["ir_flags"], 1)
        a, b = d["sleeves"]
        self.assertAlmostEqual(a["after_pct"], 2520 / 5000 * 100, places=6)
        self.assertLess(d["summary"]["max_drift_after_pp"], d["summary"]["max_drift_before_pp"])
        std = al.rebalance(self.m["id"], 0, "full", frac=False)
        self.assertEqual(std["rows"], [])               # 1 500 to trim < one lot of 100 PETR4 (4 000)

    def test_full_sells_everything_at_target_zero(self):
        al.update_model(self.m["id"], {"sleeves": [
            {"id": self.m["sleeves"][0]["id"], "name": "A", "target_pct": 50,
             "members": [{"ticker": "PETR4", "weight_pct": 0}]},
            {"id": self.m["sleeves"][1]["id"], "name": "B", "target_pct": 50,
             "members": [{"ticker": "VALE3", "weight_pct": 100}]}]})
        _price("VALE3", 40)
        d = al.rebalance(self.m["id"], 0, "full", frac=False)
        sells = [r for r in d["rows"] if r["action"] == "SELL"]
        self.assertEqual((sells[0]["ticker"], sells[0]["qty"]), ("PETR4", 100))
        classes = [r for r in d["rows"] if r["action"] == "CLASS_BUY"]
        self.assertEqual(classes[0]["sleeve"], "A")      # the rest of sleeve A (100 % − 0 %) is class-level money

    def test_usd_member_priced_by_the_price_path_and_ptax(self):
        al.update_model(self.m["id"], {"sleeves": [
            {"id": self.m["sleeves"][0]["id"], "name": "A", "target_pct": 50,
             "members": [{"ticker": "PETR4", "weight_pct": 100}]},
            {"id": self.m["sleeves"][1]["id"], "name": "B", "target_pct": 50, "method": "EW",
             "members": [{"ticker": "NVDA"}]}]})
        with mock.patch.object(al, "_price_lookup",
                               lambda ts: {t: {"last": 100.0, "date": "2026-06-29", "source": "stub"} for t in ts}):
            d = al.rebalance(self.m["id"], 4000, "contrib")
        (row,) = d["rows"]
        self.assertEqual((row["ticker"], row["currency"], row["price"], row["price_brl"]), ("NVDA.US", "USD", 100.0, 500.0))
        self.assertEqual(row["qty"], 8)                 # US lot 1: 4 000 / 500
        self.assertEqual(d["prices"]["NVDA.US"]["source"], "stub")

    def test_no_price_is_reported_not_guessed(self):
        with mock.patch.object(al, "_price_lookup", lambda ts: {t: {"error": "sem preços"} for t in ts}):
            d = al.rebalance(self.m["id"], 4000, "contrib")
        (row,) = d["rows"]
        self.assertEqual((row["action"], row["ticker"]), ("NO_PRICE", "VALE3"))
        self.assertIn("sem preços", row["reason"])
        self.assertEqual(d["summary"]["leftover"], 4000.0)

    def test_held_without_a_price_is_not_traded_nor_fetched(self):
        _buy("BTC-BRL.CRYPTO", 0.01, 300000)          # no price_bar row: unpriced in the LEDGER
        al.update_model(self.m["id"], {"sleeves": [
            {"id": self.m["sleeves"][0]["id"], "name": "A", "target_pct": 50,
             "members": [{"ticker": "PETR4", "weight_pct": 100}]},
            {"id": self.m["sleeves"][1]["id"], "name": "B", "target_pct": 50,
             "members": [{"ticker": "BTC-BRL.CRYPTO", "weight_pct": 100}]}]})
        ev = al.valued(self.m["id"])
        self.assertTrue(ev["sleeves"][1]["members"][0]["unpriced"])
        self.assertFalse(ev["sleeves"][1]["members"][0]["held"])
        d = al.rebalance(self.m["id"], 1000, "contrib")      # _price_lookup is _no_network here
        (row,) = d["rows"]
        self.assertEqual((row["action"], row["ticker"]), ("NO_PRICE", "BTC-BRL.CRYPTO"))
        self.assertIn("posição sem preço", row["reason"])

    def test_class_only_sleeve_gets_an_amount(self):
        m = self.model([{"name": "Ações", "target_pct": 60, "members": [{"ticker": "PETR4", "weight_pct": 100}]},
                        {"name": "Renda fixa", "target_pct": 40}], name="Classes")
        d = al.rebalance(m["id"], 6000, "contrib", frac=True)
        by = {r["action"]: r for r in d["rows"]}
        self.assertEqual(by["CLASS_BUY"]["sleeve"], "Renda fixa")
        self.assertEqual(by["CLASS_BUY"]["value"], 4000.0)     # 40 % of 10 000
        self.assertEqual(by["BUY"]["qty"], 50)                 # PETR4: 6 000 − 4 000 = 2 000 / 40

    def test_input_errors(self):
        with self.assertRaisesRegex(ValueError, "aporte"):
            al.rebalance(self.m["id"], 0, "contrib")
        with self.assertRaisesRegex(ValueError, "mode"):
            al.rebalance(self.m["id"], 100, "yolo")
        with self.assertRaisesRegex(ValueError, "cash"):
            al.rebalance(self.m["id"], -5, "full")


class RecalcTest(Base):
    def test_recalc_stores_optimiser_weights(self):
        m = self.model([{"name": "Ações", "target_pct": 100, "method": "MINVAR",
                         "members": [{"ticker": "PETR4", "weight_pct": 99}, {"ticker": "VALE3"}]}])
        s = m["sleeves"][0]
        self.assertTrue(s["needs_recalc"])
        self.assertEqual([x["weight_set"] for x in s["members"]], [None, None])   # client weights ignored
        fake = {"weights": {"PETR4": 0.25, "VALE3": 0.75}, "since": "2023-06-30", "until": "2026-06-29",
                "n_obs": 740, "excluded": {}, "notes": [], "window": "3Y", "method": "MINVAR"}
        with mock.patch.object(al, "_optimise", lambda tickers, window, method: fake) as _:
            out = al.op({"op": "recalc", "id": m["id"], "sleeve_id": s["id"]})
        s = out["model"]["sleeves"][0]
        self.assertFalse(s["needs_recalc"])
        self.assertEqual([x["target_pct"] for x in s["members"]], [25.0, 75.0])
        self.assertTrue(out["model"]["valid"])
        self.assertEqual(out["model"]["problems"], [])
        # same members kept on save: weights and time stay; a new member waits for the next recalc
        keep = al.update_model(m["id"], {"sleeves": [{"id": s["id"], "name": "Ações", "target_pct": 100,
                                                      "method": "MINVAR", "members": [{"ticker": "PETR4"},
                                                                                       {"ticker": "VALE3"}]}]})
        self.assertFalse(keep["sleeves"][0]["needs_recalc"])
        grow = al.update_model(m["id"], {"sleeves": [{"id": s["id"], "name": "Ações", "target_pct": 100,
                                                      "method": "MINVAR", "members": [{"ticker": "PETR4"},
                                                                                       {"ticker": "VALE3"},
                                                                                       {"ticker": "WEGE3"}]}]})
        self.assertTrue(grow["sleeves"][0]["needs_recalc"])
        self.assertEqual([x["weight_set"] for x in grow["sleeves"][0]["members"]], [25.0, 75.0, None])

    def test_recalc_refuses_fixed_and_single_member(self):
        m = self.model([{"name": "A", "target_pct": 50, "members": [{"ticker": "PETR4", "weight_pct": 100}]},
                        {"name": "B", "target_pct": 50, "method": "RP", "members": [{"ticker": "VALE3"}]}])
        with self.assertRaisesRegex(ValueError, "otimizador"):
            al.recalc(m["id"], m["sleeves"][0]["id"])
        with self.assertRaisesRegex(ValueError, "2 ativos"):
            al.recalc(m["id"], m["sleeves"][1]["id"])


class TargetHistoryTest(Base):
    def setUp(self):
        super().setUp()
        self.m = self.model([
            {"name": "Ações", "target_pct": 60, "members": [{"ticker": "PETR4", "weight_pct": 50},
                                                            {"ticker": "VALE3", "weight_pct": 50}]},
            {"name": "EUA", "target_pct": 40, "method": "EW", "members": [{"ticker": "NVDA.US"}]}],
            as_of="2026-01-05")
        s = self.m["sleeves"]
        self.ids = [x["id"] for x in s]
        al.update_model(self.m["id"], {"as_of": "2026-03-02", "sleeves": [
            {"id": self.ids[0], "name": "Ações", "target_pct": 40,
             "members": [{"ticker": "PETR4", "weight_pct": 50}, {"ticker": "VALE3", "weight_pct": 50}]},
            {"id": self.ids[1], "name": "EUA", "target_pct": 60, "method": "EW", "members": [{"ticker": "NVDA.US"}]}]})

    def test_step_series(self):
        (w,) = al.target_weights("PETR4", "2026-01-01", "2026-03-31")
        self.assertEqual(w["key"], f"model:{self.m['id']}")
        self.assertEqual(w["name"], "Aposentadoria (alvo / target)")
        self.assertEqual(w["kind"], "target")
        s = dict(w["series"])
        self.assertNotIn("2026-01-01", s)                 # holiday: business days only
        self.assertIsNone(s["2026-01-02"])                # before the model's first target
        self.assertEqual(s["2026-01-05"], 30.0)
        self.assertEqual(s["2026-02-27"], 30.0)
        self.assertEqual(s["2026-03-02"], 20.0)
        self.assertEqual(w["last"], 20.0)
        self.assertEqual(al.target_weights("petr4.sa", "2026-01-01", "2026-03-31")[0]["last"], 20.0)
        self.assertEqual(al.target_weights("NVDA", "2026-01-05", "2026-01-09")[0]["series"][0], ["2026-01-05", 40.0])
        self.assertEqual(al.target_weights("ITUB4", "2026-01-01", "2026-03-31"), [])

    def test_renames_do_not_log_and_backdating_is_refused(self):
        n = len(al.valued(self.m["id"])["history"])
        al.update_model(self.m["id"], {"name": "Renomeado"})
        self.assertEqual(len(al.valued(self.m["id"])["history"]), n)
        with self.assertRaisesRegex(ValueError, "anterior"):
            al.update_model(self.m["id"], {"as_of": "2026-02-01", "sleeves": []})

    def test_removed_before_the_window_is_left_out(self):
        al.update_model(self.m["id"], {"as_of": "2026-04-01", "sleeves": [
            {"id": self.ids[0], "name": "Ações", "target_pct": 40, "members": [{"ticker": "VALE3", "weight_pct": 100}]},
            {"id": self.ids[1], "name": "EUA", "target_pct": 60, "method": "EW", "members": [{"ticker": "NVDA.US"}]}]})
        self.assertEqual(al.target_weights("PETR4", "2026-05-01", "2026-05-29"), [])
        (w,) = al.target_weights("PETR4", "2026-03-30", "2026-04-02")
        self.assertEqual(w["series"], [["2026-03-30", 20.0], ["2026-03-31", 20.0], ["2026-04-01", 0.0],
                                       ["2026-04-02", 0.0]])
        self.assertEqual(w["last"], 0.0)

    def test_deleted_model_has_no_history(self):
        al.delete_model(self.m["id"])
        self.assertEqual(al.target_weights("PETR4", "2026-01-01", "2026-03-31"), [])
        self.assertEqual(store.rows("SELECT * FROM alloc_target_log"), [])

    def test_bad_range(self):
        with self.assertRaisesRegex(ValueError, "from"):
            al.target_weights("PETR4", "2026-03-01", "2026-01-01")


if __name__ == "__main__":
    unittest.main()
