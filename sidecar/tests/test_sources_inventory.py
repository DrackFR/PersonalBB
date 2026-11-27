"""Source inventory (C09): sources_inventory.INVENTORY against facts that can be checked without a network.

A connector added to connectors.CONNECTORS without an inventory entry fails here, and so does an entry that contradicts
the code: an auth mode that disagrees with the connector's secret, a cache TTL or pacing gap that differs from the
constant, a host that no module writes, a fallback whose code line is gone, a route whose ASK class differs from the
entry's, a fixture or canary that does not exist, or docs/sources.md out of date. The FactSet display-only rule has its
own file (test_sources_inventory_policy.py).
"""

from _isolation import TMP as _TMP  # noqa: F401  (must stay the first import: pins temp state/data dirs)

import importlib.util
import re
import unittest
import urllib.parse
from pathlib import Path

from personalbb_worker import ai_exposure, connectors, sources_inventory as si
from personalbb_worker.contracts import meta as contract_meta

HERE = Path(si.HERE)
SIDECAR = HERE.parents[1]
ENTRY_KEYS = {"name", "kind", "registered", "modules", "endpoints", "auth", "auth_note", "coverage", "delay", "revision",
              "fallback", "fallback_note", "cache", "rate", "policy", "canary_or_gap", "fixtures_or_gap", "unverified"}
KINDS = {"market_data", "macro", "filings", "calendar", "alt", "news", "ai", "internal"}
AUTH = {"none", "key_optional", "key_required"}
DELAY = {"realtime", "delayed", "eod", "scheduled", "irregular", "static", "unverified"}
BASIS = {"code", "docs", "unverified"}
STORAGE = {"sqlite_cache", "raw_file_cache", "sqlite_and_raw_cache", "user_import", "live_stream", "memory_only", "timeseries_store", "none"}
EXPORT = {"allowed", "personal_use", "forbidden", "not_applicable"}
AI = {ai_exposure.PUBLIC, ai_exposure.PERSONAL, ai_exposure.NEVER}
UNVERIFIABLE_FIELDS = {"coverage", "delay", "revision", "cache", "rate", "policy"}
PERSONAL_MARKERS = ("uso pessoal", "não distribuir", "personal use")


def _canary():
    spec = importlib.util.spec_from_file_location("pbb_canary_under_test", SIDECAR / "canary.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class SchemaTest(unittest.TestCase):
    def test_entries_are_complete_and_use_the_vocabulary(self):
        for sid, e in si.INVENTORY.items():
            with self.subTest(source=sid):
                self.assertTrue(re.fullmatch(r"[a-z0-9_]+", sid))
                missing = {k for k in ENTRY_KEYS if k not in e and k not in ("canary_or_gap", "fixtures_or_gap")}
                self.assertFalse(missing, f"missing fields {missing}")
                self.assertTrue(e.get("canary") or e.get("canary_gap"), "a canary id or the reason for none")
                self.assertTrue(e.get("fixtures") or e.get("fixtures_gap"), "a fixture family or the reason for none")
                self.assertIn(e["kind"], KINDS)
                self.assertIn(e["auth"], AUTH)
                self.assertIsInstance(e["registered"], bool)
                self.assertTrue(e["modules"], "every source names the module that calls it")
                self.assertIn(e["delay"]["kind"], DELAY)
                self.assertIn(e["delay"]["basis"], BASIS)
                for f in ("name", "auth_note", "coverage", "revision", "fallback_note"):
                    self.assertTrue(str(e[f]).strip(), f"{f} is empty")
                p = e["policy"]
                self.assertIn(p["storage"], STORAGE)
                self.assertIn(p["export"], EXPORT)
                self.assertIn(p["ai"], AI)
                self.assertIsInstance(p["ai_routes"], list)
                self.assertTrue(p["ai_routes"], "name at least one route the ASK class is checked on")
                self.assertTrue(set(e["unverified"]) <= UNVERIFIABLE_FIELDS)
                for c in e["cache"] + e["rate"]["code"]:
                    self.assertTrue({"where", "value", "what"} <= c.keys())
                self.assertEqual(set(e["rate"]), {"documented", "min_interval", "code"})

    def test_unverified_is_declared_honestly(self):
        """A field that says 'unverified' must be listed in `unverified`, and a delay with basis unverified too."""
        for sid, e in si.INVENTORY.items():
            with self.subTest(source=sid):
                declared = set(e["unverified"])
                said = {"coverage": e["coverage"], "delay": e["delay"]["note"], "revision": e["revision"],
                        "cache": e.get("cache_note", ""), "rate": e["rate"]["documented"] or "",
                        "policy": e["policy"]["note"]}
                for field, text in said.items():
                    if any(m in text.lower() for m in ("unverified", "not re-checked")):
                        self.assertIn(field, declared, f"{field} says unverified / not re-checked but is not listed")
                if e["delay"]["basis"] == "unverified":
                    self.assertIn("delay", declared)

    def test_ids_have_one_job(self):
        names = [e["name"] for e in si.INVENTORY.values()]
        self.assertEqual(len(names), len(set(names)), "two entries share a display name")


class ConnectorsTest(unittest.TestCase):
    def test_every_connector_has_an_entry_and_nothing_else_claims_to_be_one(self):
        cids = {c["id"] for c in connectors.CONNECTORS}
        registered = {sid for sid, e in si.INVENTORY.items() if e["registered"]}
        self.assertFalse(cids - registered, f"connectors without an inventory entry: {sorted(cids - registered)} — add them to sources_inventory.py")
        self.assertFalse(registered - cids, f"entries marked registered that are not connectors: {sorted(registered - cids)}")

    def test_auth_agrees_with_the_connector_secret(self):
        for c in connectors.CONNECTORS:
            want = "none" if not c["secret"] else ("key_required" if c.get("required") else "key_optional")
            with self.subTest(source=c["id"]):
                self.assertEqual(si.INVENTORY[c["id"]]["auth"], want, f"connector says secret={c['secret']} required={c.get('required')}")

    def test_personal_use_licences_are_not_exported_as_free(self):
        for c in connectors.CONNECTORS:
            lic = (c.get("licence") or "").lower()
            if any(m in lic for m in PERSONAL_MARKERS):
                with self.subTest(source=c["id"]):
                    self.assertIn(si.INVENTORY[c["id"]]["policy"]["export"], ("personal_use", "forbidden"),
                                  f"licence says: {c['licence']}")

    def test_export_flag_matches_what_the_contract_metadata_computes(self):
        """contracts/meta.usage turns the SOURCES licence and the route's ASK class into the export flag the UI obeys."""
        for c in connectors.CONNECTORS:
            e = si.INVENTORY[c["id"]]
            p = e["policy"]
            if p["export"] == "not_applicable" or p["ai"] == ai_exposure.NEVER and p["export"] != "forbidden":
                continue
            with self.subTest(source=c["id"]):
                u = contract_meta.usage(p["ai_routes"][0], [c["source"]])
                self.assertEqual(u["export"], p["export"] != "forbidden", u)
                if any(m in (c.get("licence") or "").lower() for m in PERSONAL_MARKERS) and p["export"] != "forbidden":
                    self.assertTrue(u["export_note"], "personal-use licence must show an export note")


class CodeFactsTest(unittest.TestCase):
    def test_every_source_module_is_claimed(self):
        claimed = {m for e in si.INVENTORY.values() for m in e["modules"]}
        for m in claimed:
            self.assertTrue((HERE / m).is_file(), f"{m} does not exist")
        on_disk = {f"sources/{p.name}" for p in (HERE / "sources").glob("*.py") if p.name != "__init__.py"}
        self.assertFalse(on_disk - claimed, f"source modules no inventory entry claims: {sorted(on_disk - claimed)}")

    def test_endpoint_hosts_appear_in_the_code(self):
        conn_text = (HERE / "connectors.py").read_text("utf-8")
        for sid, e in si.INVENTORY.items():
            text = "".join((HERE / m).read_text("utf-8") for m in e["modules"]) + conn_text
            for url in e["endpoints"]:
                host = urllib.parse.urlsplit(url.replace("{", "x").replace("}", "")).hostname
                with self.subTest(source=sid, endpoint=url):
                    self.assertIsNotNone(host)
                    self.assertIn(host, text, f"no module of {sid} writes {host}")

    def test_cache_and_rate_constants_match_the_code(self):
        for sid, e in si.INVENTORY.items():
            for c in e["cache"] + e["rate"]["code"]:
                with self.subTest(source=sid, where=c["where"], key=c.get("key")):
                    try:
                        got = si.const_value(c["where"], c.get("key"))
                    except KeyError:
                        self.fail(f"{c['where']} is not a module-level constant any more")
                    self.assertEqual(got, c["value"], f"{c['where']} is {got}, the inventory says {c['value']}")

    def test_common_net_behaviour_matches_net_py(self):
        for c in si.COMMON["consts"]:
            with self.subTest(where=c["where"]):
                self.assertEqual(si.const_value(c["where"]), c["value"])

    def test_pacing_gaps_are_declared_and_declared_gaps_exist(self):
        code, declared = si.min_interval_registrations(), si.declared_min_intervals()
        self.assertEqual(code, declared, "net.MIN_INTERVAL registrations and the inventory's rate.min_interval must agree")

    def test_automatic_fallbacks_are_proven_in_the_code(self):
        """`fallback` lists only what the app itself tries; each edge names the code line that does it."""
        for sid, e in si.INVENTORY.items():
            with self.subTest(source=sid):
                seen = set()
                for f in e["fallback"]:
                    self.assertEqual(set(f), {"to", "route", "proof"})
                    self.assertIn(f["to"], si.INVENTORY, f"fallback {f['to']} is not an entry")
                    self.assertNotEqual(f["to"], sid)
                    self.assertNotIn((f["to"], f["route"]), seen, "duplicate edge")
                    seen.add((f["to"], f["route"]))
                    text = (HERE / f["proof"]["file"]).read_text("utf-8")
                    self.assertIn(f["proof"]["needle"], text, f"{f['proof']['file']} no longer says the fallback the inventory describes")
                if e["fallback"]:
                    self.assertTrue(e["fallback_note"].strip())
                targets = {f["to"] for f in e["fallback"]}
                for alt in e.get("alternatives", []):
                    self.assertIn(alt, si.INVENTORY)
                    self.assertNotEqual(alt, sid)
                    self.assertNotIn(alt, targets, "a manual alternative is also listed as automatic fallback of the same source")
                self.assertEqual(si.automatic_fallbacks(sid), e["fallback"], "the chain is direct, never transitive")

    def test_fallback_graph_is_acyclic_per_route(self):
        routes: dict[str, dict[str, list[str]]] = {}
        for sid, e in si.INVENTORY.items():
            for f in e["fallback"]:
                routes.setdefault(f["route"], {}).setdefault(sid, []).append(f["to"])

        def cyclic(graph) -> bool:
            state: dict[str, int] = {}

            def visit(n) -> bool:
                if state.get(n) == 1:
                    return True
                if state.get(n) == 2:
                    return False
                state[n] = 1
                if any(visit(m) for m in graph.get(n, [])):
                    return True
                state[n] = 2
                return False
            return any(visit(n) for n in list(graph))
        for route, graph in routes.items():
            with self.subTest(route=route):
                self.assertFalse(cyclic(graph), f"fallback cycle on route {route}: {graph}")

    def test_fallback_edges_follow_the_order_of_the_code(self):
        """Where the proof is a venue-order list (crypto.refresh), the edges are exactly 'every later venue' on that route."""
        by_route: dict[str, dict] = {}
        for sid, e in si.INVENTORY.items():
            for f in e["fallback"]:
                needle = f["proof"]["needle"]
                if needle.startswith("order = ["):
                    venues = [v.lower() for v in re.findall(r'\("(\w+)", ', needle)]
                    r = by_route.setdefault(f["route"], {"order": venues, "edges": set()})
                    self.assertEqual(r["order"], venues, f"route {f['route']} cites two different orders")
                    r["edges"].add((sid, f["to"]))
        self.assertTrue(by_route)
        for route, r in by_route.items():
            want = {(a, b) for i, a in enumerate(r["order"]) for b in r["order"][i + 1:]}
            self.assertEqual(r["edges"], want, f"route {route}: edges differ from the venue order {r['order']}")

    def test_us_bars_order_in_code(self):
        markets = (HERE / "markets.py").read_text("utf-8")
        self.assertLess(markets.index("polygon.daily(r.symbol, since)"), markets.index("yahoo.history(r.symbol, since)"))
        self.assertEqual([(f["to"], f["route"]) for f in si.INVENTORY["tiingo"]["fallback"]],
                         [("polygon", "barras diárias US"), ("yahoo", "barras diárias US")])
        self.assertEqual([f["to"] for f in si.INVENTORY["polygon"]["fallback"]], ["yahoo"])
        self.assertEqual(si.INVENTORY["yahoo"]["fallback"], [])

    def test_wti_brent_fallback_is_the_public_fred_csv(self):
        """brapi -> FRED for WTI/BRENT is macroseries' fredgraph.csv path (no key), reached when brapi has no token or fails."""
        text = (HERE / "macroseries.py").read_text("utf-8")
        self.assertIn("fredgraph.csv", text)
        self.assertIn('rows, ing, cached_copy = _fred_csv(spec["fred"])', text)
        self.assertEqual([(f["to"], f["route"]) for f in si.INVENTORY["brapi"]["fallback"]], [("fred", "preços WTI/BRENT")])
        self.assertEqual(si.INVENTORY["fred"]["fallback"], [], "FRED is not backed by brapi")

    def test_routes_have_the_asked_ask_class(self):
        for sid, e in si.INVENTORY.items():
            p = e["policy"]
            for pat in p["ai_routes"]:
                with self.subTest(source=sid, route=pat):
                    self.assertEqual(ai_exposure.route_class(pat), p["ai"], f"ai_exposure classifies {pat} as {ai_exposure.route_class(pat)}")

    def test_existing_tests_exist(self):
        for sid, e in si.INVENTORY.items():
            for t in e.get("existing_tests", []):
                self.assertTrue((SIDECAR / "tests" / t).is_file(), f"{sid}: {t} does not exist")


class CanaryTest(unittest.TestCase):
    def test_canary_ids_and_inventory_agree(self):
        canary = _canary()
        ids = [c[0] for c in canary.CHECKS]
        self.assertEqual(sorted(ids), sorted(si.CANARY_TO_ENTRY), "every canary check maps to an inventory entry and vice versa")
        for cid, sid in si.CANARY_TO_ENTRY.items():
            self.assertIn(sid, si.INVENTORY)
        for sid, e in si.INVENTORY.items():
            if e.get("canary"):
                with self.subTest(source=sid):
                    self.assertEqual(si.CANARY_TO_ENTRY.get(e["canary"]), sid, f"{e['canary']} is not a check of {sid}")


class DocsTest(unittest.TestCase):
    def test_sources_md_is_generated_from_the_inventory(self):
        path = HERE.parents[2] / "docs" / "sources.md"
        self.assertTrue(path.is_file(), "docs/sources.md is missing: python sidecar/src/personalbb_worker/sources_inventory.py --markdown > docs/sources.md")
        have = path.read_text("utf-8").replace("\r\n", "\n")
        self.assertEqual(have, si.render_markdown(), "docs/sources.md is out of date: regenerate it (see its header)")


if __name__ == "__main__":
    unittest.main()
