"""IFS: industry statistics read by the AI across a company's peers (kpisector.py)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import json
import unittest
from unittest import mock

from personalbb_worker import ai, aibudget, compfree, config, dockpi as D, kpisector as K, store


def kpi(key, value, unit, quote, scope=None, basis="stock", period="2026-Q3", label="x"):
    return {"key": key, "label": label, "value": value, "unit": unit, "period": period, "basis": basis, "scope": scope, "quote": quote}


def record(sec: str, text: str, kpis: list[dict], url: str | None = None, date="2026-11-05") -> dict:
    facts, dropped = D.verify({"kpis": kpis}, text)
    return {"v": D.V, "ticker": sec, "name": f"{sec} SA", "url": url or f"https://www.rad.cvm.gov.br/doc?{sec}", "title": f"Release {sec}",
            "date": date, "kind": "release", "source": "CVM", "facts": facts, "period": "2026-Q3", "model": "m", "cost": 0.003,
            "at": "2026-11-06T10:00:00Z", "kept": sum(len(v) for v in facts.values()), "dropped": dropped}


def stored(rec: dict) -> dict:
    D._put(D.doc_key(rec["url"]), rec)
    D._index_add(rec["ticker"], rec["url"])
    return rec


TA = "A companhia encerrou o trimestre com 1.743 academias em 15 países e 5,2 milhões de membros. No Brasil eram 812 academias."
TB = "A rede terminou setembro com 962 unidades em 6 países e 2,4 milhões de membros, além de 1.200 funcionários próprios."
TC = "Encerramos o 3T26 com 388 academias próprias e 1,1 milhão de alunos matriculados nas unidades da rede."


def rec_a():
    return record("SMFT3", TA, [kpi("units", 1743, "academias", "encerrou o trimestre com 1.743 academias em 15 países"),
                                kpi("countries", 15, "países", "encerrou o trimestre com 1.743 academias em 15 países"),
                                kpi("members", 5.2, "milhões", "academias em 15 países e 5,2 milhões de membros"),
                                kpi("units", 812, "academias", "No Brasil eram 812 academias", scope="Brasil"),
                                kpi("other", 3, "x", "encerrou o trimestre com 1.743 academias em 15 países", label="Marcas")])


def rec_b():
    return record("BLUE3", TB, [kpi("units", 962, "unidades", "terminou setembro com 962 unidades em 6 países"),
                                kpi("countries", 6, "países", "terminou setembro com 962 unidades em 6 países"),
                                kpi("members", 2.4, "milhões", "em 6 países e 2,4 milhões de membros"),
                                kpi("employees", 1200, "funcionários", "além de 1.200 funcionários próprios"),
                                kpi("other", 3, "x", "terminou setembro com 962 unidades em 6 países", label="Marcas")])


def rec_c():
    return record("CCCC3", TC, [kpi("units", 388, "academias", "Encerramos o 3T26 com 388 academias próprias"),
                                kpi("students", 1.1, "milhão", "1,1 milhão de alunos matriculados")])


PEERS = {"ticker": "SMFT3", "industry": "Other Consumer Services", "level": "industry", "sector": "Consumer Services", "currency": "BRL",
         "source": "TradingView", "as_of": None, "errors": [],
         "peers": [{"ticker": "SMFT3", "name": "Smartfit", "mcap": 14e9, "currency": "BRL", "self": True},
                   {"ticker": "BLUE3", "name": "Blue", "mcap": 6e9, "currency": "BRL", "self": False},
                   {"ticker": "CCCC3", "name": "Cee", "mcap": 2e9, "currency": "BRL", "self": False},
                   {"ticker": "DDDD3", "name": "Dee", "mcap": 1e9, "currency": "BRL", "self": False},
                   {"ticker": "EEEE3", "name": "Eee", "mcap": 5e8, "currency": "BRL", "self": False}]}


class Base(unittest.TestCase):
    def setUp(self):
        store.db().execute("DELETE FROM kv WHERE k LIKE 'dockpi:%'")
        store.db().commit()
        K._job = None
        D._running.clear()
        self.addCleanup(setattr, K, "_job", None)
        p = mock.patch.object(config, "MODE", "live")
        p.start()
        self.addCleanup(p.stop)


class Peers(Base):
    def test_canonical(self):
        self.assertEqual(K.canonical("aapl"), "AAPL.US")
        self.assertEqual(K.canonical("petr4"), "PETR4")
        self.assertEqual(K.canonical("MSFT.US"), "MSFT.US")
        for bad in ("SAP.DE", "../x", ""):
            with self.assertRaises(ValueError):
                K.canonical(bad)

    def test_peers_from_the_tradingview_industry_largest_first(self):
        rows = {"SMFT3": {"description": "Smartfit", "market_cap_basic": 14e9, "currency": "BRL", "industry": "Other Consumer Services", "sector": "Consumer Services"},
                "BLUE3": {"description": "Blue", "market_cap_basic": 30e9, "currency": "BRL"},
                "CCCC3": {"description": "Cee", "market_cap_basic": None, "currency": "BRL"}}
        lookup = lambda ids: ({i: rows[i] for i in ids if i in rows}, "2026-12-01T00:00:00Z", False)
        info = {"level": "industry", "sector": "Other Consumer Services", "list_ingested_at": "2026-12-01T00:00:00Z"}
        with mock.patch.object(compfree, "lookup", side_effect=lookup), \
                mock.patch.object(compfree, "find_peers", return_value=(["CCCC3", "BLUE3"], info)) as fp:
            p = K.peers("smft3", 5)
        self.assertEqual(fp.call_args.args[2:], (4, "industry", "market"))     # n-1 peers, same market
        self.assertEqual([x["ticker"] for x in p["peers"]], ["BLUE3", "SMFT3", "CCCC3"])
        self.assertEqual([x["self"] for x in p["peers"]], [False, True, False])
        self.assertIsNone(p["peers"][2]["mcap"])                                # missing, never 0
        self.assertEqual((p["industry"], p["level"], p["as_of"]), ("Other Consumer Services", "industry", "2026-12-01T00:00:00Z"))
        with mock.patch.object(compfree, "lookup", side_effect=lookup), \
                mock.patch.object(compfree, "find_peers", side_effect=LookupError("nenhum par")):
            p = K.peers("SMFT3")
        self.assertEqual([x["ticker"] for x in p["peers"]], ["SMFT3"])
        self.assertEqual(p["errors"], ["nenhum par"])
        with mock.patch.object(compfree, "lookup", return_value=({}, "", False)):
            with self.assertRaises(LookupError):
                K.peers("ZZZZ3")


class Table(Base):
    def test_table_from_stored_records(self):
        for r in (rec_a(), rec_b(), rec_c()):
            stored(r)
        companies = [(p, D.records(p["ticker"])) for p in PEERS["peers"][:4]]
        t = K.build_table(companies)
        ids = [k["id"] for k in t["keys"]]
        self.assertEqual(ids, ["units|stock", "countries|stock", "members|stock"])   # students and employees: one company each
        self.assertNotIn("other|stock", ids)                                           # free labels are never compared
        cols = {k["id"]: k for k in t["keys"]}
        self.assertFalse(cols["units|stock"]["same_unit"])                             # academias vs unidades
        self.assertIsNone(cols["units|stock"]["total"])
        self.assertEqual(cols["units|stock"]["companies"], 3)
        self.assertTrue(cols["members|stock"]["same_unit"])
        self.assertAlmostEqual(cols["members|stock"]["total"], 7.6)
        self.assertIsNone(cols["countries|stock"]["total"])                            # countries never add up
        self.assertEqual(cols["units|stock"]["label"], list(D.KPI_KEYS["units"]))
        rows = {r["ticker"]: r for r in t["rows"]}
        self.assertEqual(rows["SMFT3"]["values"]["units|stock"]["value"], 1743.0)      # company-wide, not the Brasil scope
        self.assertEqual(rows["SMFT3"]["values"]["units|stock"]["unit"], "academias")
        self.assertIn("1.743", rows["SMFT3"]["values"]["units|stock"]["quote"])
        self.assertEqual(rows["SMFT3"]["countries"], [{"name": "Brasil", "units": 812.0, "period": "2026-Q3", "new": False}])
        self.assertEqual(rows["DDDD3"]["values"], {})                                  # nothing read: no value, no zero
        self.assertNotIn("students|stock", rows["CCCC3"]["values"])

    def test_newest_period_wins(self):
        old = record("BLUE3", TB, [kpi("units", 962, "unidades", "terminou setembro com 962 unidades em 6 países", period="2026-Q2")],
                     url="https://x/old", date="2026-08-01")
        new = record("BLUE3", TA, [kpi("units", 1743, "unidades", "encerrou o trimestre com 1.743 academias em 15 países", period="2026-Q3")],
                     url="https://x/new")
        vals, _ = K.company_values([new, old])
        self.assertEqual((vals["units|stock"]["value"], vals["units|stock"]["period"]), (1743.0, "2026-Q3"))


class View(Base):
    def test_get_never_calls_the_model(self):
        stored(rec_a())
        stored(rec_b())
        with mock.patch.object(K, "peers", return_value=json.loads(json.dumps(PEERS))), mock.patch.object(ai, "call") as call, \
                mock.patch.object(D, "read") as read, mock.patch.object(ai, "_key", return_value="k"), \
                mock.patch.object(ai, "consent", return_value={"given": True}):
            v = K.h_view({"n": "5"}, "smft3")
        self.assertEqual((call.call_count, read.call_count), (0, 0))
        self.assertEqual(v["coverage"], {"read": 2, "total": 5})
        self.assertEqual(v["plan"]["unread"], 3)
        self.assertEqual(v["plan"]["calls"], 3)
        self.assertEqual(v["ai"], {"state": "ready"})
        self.assertEqual(v["job"], {"state": "idle"})
        p = {x["ticker"]: x for x in v["peers"]}
        self.assertTrue(p["SMFT3"]["read"])
        self.assertEqual(p["SMFT3"]["documents_read"], 1)
        self.assertEqual(p["SMFT3"]["latest"]["title"], "Release SMFT3")
        self.assertIsNone(p["DDDD3"]["latest"])
        self.assertEqual([k["id"] for k in v["table"]["keys"]], ["units|stock", "countries|stock", "members|stock"])
        json.dumps(v)

    def test_peer_source_failure_still_answers(self):
        with mock.patch.object(K, "peers", side_effect=LookupError("TradingView fora")), mock.patch.object(ai, "_key", side_effect=ValueError("sem chave")):
            v = K.view("SMFT3")
        self.assertEqual([x["ticker"] for x in v["peers"]], ["SMFT3"])
        self.assertEqual(v["errors"], ["TradingView fora"])
        self.assertEqual(v["ai"], {"state": "disabled", "reason": "sem chave"})


class Job(Base):
    def setUp(self):
        super().setUp()
        for target, kw in ((K, {"peers": mock.DEFAULT}), (ai, {"_key": mock.DEFAULT, "require_consent": mock.DEFAULT})):
            p = mock.patch.multiple(target, **kw)
            m = p.start()
            self.addCleanup(p.stop)
            if target is K:
                m["peers"].side_effect = lambda *a, **k: json.loads(json.dumps(PEERS))
            else:
                m["_key"].return_value = "k"

    def start(self, max_calls, read, spawn=lambda fn: fn()):
        with mock.patch.object(D, "read", side_effect=read) as r, mock.patch.object(K, "_spawn", side_effect=spawn) as sp, \
                mock.patch.object(ai, "call") as call:
            out = K.start("SMFT3", max_calls)
        self.assertEqual(call.call_count, 0)   # the job reaches the model only through dockpi.read
        return out, r, sp

    def test_reads_at_most_max_unread_largest_first_and_records_costs(self):
        stored(rec_a())                                       # SMFT3 already read: not a call
        out, read, _ = self.start(2, lambda t: {"ticker": t, "cost": 0.0125, "kept": 7, "title": f"R {t}", "date": "2026-11-05"})
        self.assertTrue(out["started"])
        self.assertEqual([c.args[0] for c in read.call_args_list], ["BLUE3", "CCCC3"])
        j = K.job_state()
        self.assertEqual((j["state"], j["done"], j["total"], j["max"]), ("done", 2, 2, 2))
        self.assertAlmostEqual(j["cost"], 0.025)
        self.assertEqual([i["outcome"] for i in j["items"]], ["read", "read"])
        self.assertIsNotNone(j["finished_at"])
        self.assertEqual(D._get(K.JOB_KEY)["cost"], j["cost"])   # stored for a restarted worker

    def test_max_is_capped(self):
        out, read, _ = self.start(99, lambda t: {"cost": 0.001})
        self.assertEqual(out["job"]["max"], K.MAX_CAP)
        self.assertEqual(read.call_count, 5)                  # only five peers here, all unread

    def test_stops_at_the_first_budget_refusal(self):
        def read(t):
            if t == "BLUE3":
                raise aibudget.BudgetError("limite diário de IA atingido", "day", 0.0, 0.05)
            return {"cost": 0.01, "kept": 3}
        self.start(6, read)
        j = K.job_state()
        self.assertEqual(j["stopped"], "budget")
        self.assertEqual([(i["ticker"], i["outcome"]) for i in j["items"]],
                         [("SMFT3", "read"), ("BLUE3", "skipped"), ("CCCC3", "skipped"), ("DDDD3", "skipped"), ("EEEE3", "skipped")])
        self.assertIn("limite", j["items"][1]["reason"])
        self.assertAlmostEqual(j["cost"], 0.01)

    def test_outcomes_cached_skipped_error(self):
        def read(t):
            return {"SMFT3": lambda: {"cached": True, "cost": 0.02},
                    "BLUE3": lambda: (_ for _ in ()).throw(LookupError("nenhum release")),
                    "CCCC3": lambda: (_ for _ in ()).throw(RuntimeError("boom"))}.get(t, lambda: {"cost": None})()
        self.start(4, read)
        j = K.job_state()
        self.assertEqual([i["outcome"] for i in j["items"]], ["cached", "skipped", "error", "read"])
        self.assertEqual(j["cost"], 0.0)                     # cached costs nothing; a missing cost is not invented
        self.assertIsNone(j["stopped"])

    def test_never_runs_twice_at_once(self):
        out, _, sp = self.start(3, lambda t: {"cost": 0}, spawn=lambda fn: None)   # the thread never ends
        self.assertTrue(out["started"])
        again, read, sp2 = self.start(3, lambda t: {"cost": 0})
        self.assertTrue(again["already_running"])
        self.assertEqual((sp2.call_count, read.call_count), (0, 0))
        self.assertEqual(K.job_state()["state"], "running")

    def test_disabled_without_key_or_consent(self):
        with mock.patch.object(ai, "_key", side_effect=ValueError("sem chave")), mock.patch.object(K, "_spawn") as sp:
            self.assertEqual(K.start("SMFT3"), {"disabled": "sem chave"})
        with mock.patch.object(ai, "require_consent", side_effect=ai.ConsentRequired()), mock.patch.object(K, "_spawn") as sp2:
            self.assertIn("disabled", K.start("SMFT3"))
        self.assertEqual((sp.call_count, sp2.call_count), (0, 0))
        self.assertEqual(K.job_state(), {"state": "idle"})

    def test_nothing_to_read(self):
        for r in (rec_a(), rec_b(), rec_c()):
            stored(r)
        stored(record("DDDD3", TC, [kpi("units", 388, "academias", "Encerramos o 3T26 com 388 academias próprias")]))
        stored(record("EEEE3", TC, [kpi("units", 388, "academias", "Encerramos o 3T26 com 388 academias próprias")]))
        out, read, sp = self.start(6, lambda t: {})
        self.assertFalse(out["started"])
        self.assertEqual((read.call_count, sp.call_count), (0, 0))
        self.assertEqual(K.job_state()["state"], "done")

    def test_a_job_left_running_by_a_stopped_worker_shows_interrupted(self):
        D._put(K.JOB_KEY, {"state": "running", "ticker": "SMFT3", "done": 1, "total": 3, "items": [], "cost": 0.01})
        K._job = None                                         # a fresh process
        j = K.job_state()
        self.assertEqual((j["state"], j["done"]), ("interrupted", 1))
        out, _, _ = self.start(1, lambda t: {"cost": 0})      # and a new job may start
        self.assertTrue(out["started"])


class Fixtures(Base):
    def test_fixture_payload_and_post(self):
        with mock.patch.object(config, "MODE", "fixtures"), mock.patch.object(ai, "call") as call, mock.patch.object(K, "peers") as peers:
            v = K.h_view({}, "fixt3")
            self.assertEqual(K.h_read({"ticker": "FIXT3"}), {"disabled": "modo fixtures / fixtures mode"})
        self.assertEqual((call.call_count, peers.call_count), (0, 0))
        self.assertTrue(v["fixture"])
        self.assertEqual([p["ticker"] for p in v["peers"]], ["FIXT3", "FIXB3", "FIXC3"])
        self.assertEqual(v["coverage"], {"read": 3, "total": 3})
        ids = [k["id"] for k in v["table"]["keys"]]
        self.assertIn("units|stock", ids)
        self.assertNotIn("students|stock", ids)                # FIXC3 alone reports it
        rows = {r["ticker"]: r for r in v["table"]["rows"]}
        self.assertEqual(rows["FIXB3"]["values"]["units|stock"]["value"], 962.0)
        self.assertEqual(rows["FIXC3"]["values"]["units|stock"]["value"], 388.0)
        members = next(k for k in v["table"]["keys"] if k["id"] == "members|stock")
        self.assertAlmostEqual(members["total"], 7.6)
        json.dumps(v)


if __name__ == "__main__":
    unittest.main()
