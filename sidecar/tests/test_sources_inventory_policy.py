"""FactSet display-only rule in every channel (C09), with its declared exceptions and gaps.

The rule (factset.py, connectors.py licence text): FactSet data is shown on screen only. It stays in the worker's process
memory for 15 minutes, is never written to sqlite / kv / a file, never cached by the browser, never given to the ASK
assistant or the MCP bridge, never exported and never synced into the account vault. Declared in the inventory entry
(policy.exceptions / policy.gaps), decided by the user on 2026-11-10 and pinned below so that a change is a conscious one:
  exception dcf_consensus_seed    the DCF 'Consenso' button copies FactSet-derived drivers into the case's assumptions, which
                                  then are the user's own (saved, exported, read by ASK with consent);
  gap local_non_browser_clients   curl, Excel WEBSERVICE and notebooks can read /api/factset/* (app.refusal lets a request
                                  without Sec-Fetch-Site through): kept open;
  gap snapshots_no_server_filter  snapshots.save has no server-side licence filter.

What each test actually does (executed = runs worker code; grep = reads source text, so it only notices a mention)
  executed  routes: every GET route the factset module registers is declared and class never; ai.route_allowed / ai.api_get
            refuse it in several spellings; mcp.excluded / _denied_path / mcp.catalogue();
  executed  HTTP: the four handlers answer Cache-Control: no-store;
  executed  storage: the three data functions run through net.get_json with urllib's urlopen replaced; the content of every
            sqlite table (hashes, so an UPDATE or REPLACE shows) and of every file under the state / data dirs is
            identical before and after;
  executed  export flag: contracts.meta.usage turns a FactSet source into export=False; vault.LOCAL_ONLY covers the keys;
  executed  declared gaps: app.refusal and snapshots.build_doc behave as the gaps say;
  static    factset.py imports no storage module and calls no write API (AST);
  grep      the list of worker files, UI files, the Excel add-in and xl.py that mention FactSet: a NEW file that mentions the
            word fails until it is listed, but a new channel that never says "factset" is not noticed; nothing here executes
            the UI, so the CSV / SNAP / CHART exports leaving FactSet columns out is a code-review fact.
"""

from _isolation import TMP as _TMP  # noqa: F401  (must stay the first import: pins temp state/data dirs)

import ast
import hashlib
import json
import re
import unittest
from pathlib import Path
from unittest import mock

from personalbb_worker import ai, ai_exposure, app, config, connectors, factset, mcp, net, snapshots, sources_inventory as si, store, vault
from personalbb_worker.contracts import meta as contract_meta
from personalbb_worker.docviewer import Raw

HERE = Path(si.HERE)
REPO = HERE.parents[2]
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "sources" / "factset.json"

# Files that may mention FactSet at all (case-insensitive), with the reason. A file outside this list that starts
# mentioning it is a new channel: review it, then add it here.
WORKER_MENTIONS = {
    "factset.py": "the module",
    "ai_exposure.py": "routes are class never",
    "mcp.py": "bridge deny list",
    "vault.py": "FACTSET_ credentials are local-only",
    "app.py": "ROUTE_MODULES entry",
    "connectors.py": "SOURCES row and test()",
    "football.py": "comment: FactSet is not used there",
    "ai.py": "comment: licensed data is never classified for the model",
    "contracts/meta.py": "export flag false for a FactSet source",
    "sources_inventory.py": "this inventory",
    "earnmatrix.py": "docstring: FactSet consensus is merged in the browser, never fetched or stored here",
    "capabilities.py": "catalogue metadata describing display-only FactSet connector requirements; never imports or accesses factset data",
}
UI_MENTIONS = {"comps.ts", "des.ts", "estimates.ts", "valuation.ts", "launchpad.ts", "factset.ts", "factsetkit.ts", "mcp.ts",
               "em.ts"}  # em.ts: FactSet consensus display only; exportOf() writes filed figures + EST records
FORBIDDEN_IMPORTS = {"store", "kvcache", "sqlite3", "pathlib", "tempfile", "shutil", "os", "cachegc"}
FORBIDDEN_CALLS = {"open", "cached_file", "get_bytes", "kv_set", "execute", "executemany", "write_text", "write_bytes"}


def _concrete(pattern: str) -> str:
    """A path a route pattern matches: groups become PETR4."""
    return re.sub(r"\([^)]*\)", "PETR4", pattern).lstrip("^").rstrip("$")


def _body() -> dict:
    return json.loads(FIXTURE.read_text("utf-8"))["cases"]["success"]["input"]["body"]


def _footprint() -> tuple[dict, dict]:
    """(sha256 of every sqlite table's rows, sha256 of every file under the state / data dirs): an UPDATE or REPLACE of a
    row changes the hash, a created file changes the second dict. The sqlite files themselves are left out (journal pages)."""
    net.flush_side_writes()
    tables = [r["name"] for r in store.rows("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    sums = {}
    for t in tables:
        h = hashlib.sha256()
        # net.py counts every request per source and month in kv ("quota:FactSet:2026-11" = a number): a counter, no data;
        # test_only_a_request_counter_is_persisted checks that nothing else of FactSet's is in kv.
        where = " WHERE k NOT LIKE 'quota:FactSet:%'" if t == "kv" else ""
        for text in sorted(repr(tuple(row)) for row in store.db().execute(f'SELECT * FROM "{t}"{where}')):  # WITHOUT ROWID tables exist
            h.update(text.encode("utf-8", "replace"))
        sums[t] = h.hexdigest()
    files = {}
    for root in (Path(config.STATE_DIR), Path(config.DATA_DIR)):
        if not root.exists():
            continue
        for p in root.rglob("*"):
            if p.is_file() and not p.name.endswith((".sqlite", "-wal", "-shm", "-journal")):
                files[f"{root.name}/{p.relative_to(root).as_posix()}"] = hashlib.sha256(p.read_bytes()).hexdigest()
    return sums, files


class _FakeResponse:
    """What urllib.request.urlopen returns, for net._send / _read_all."""

    def __init__(self, body: bytes):
        self._body, self.headers = body, {"Content-Type": "application/json"}

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _urlopen_returning(body: dict):
    return mock.patch.object(net.urllib.request, "urlopen", side_effect=lambda *a, **k: _FakeResponse(json.dumps(body).encode()))


def _keys():
    return mock.patch.object(factset.secrets, "get", side_effect=lambda n: {factset.USER: "serial-1", factset.KEY: "k" * 32}.get(n, ""))


class InventoryDeclaresTheRule(unittest.TestCase):
    def test_entry_and_connector_say_the_same(self):
        e = si.INVENTORY["factset"]
        p = e["policy"]
        self.assertEqual((p["storage"], p["export"], p["ai"], p["licensed"], p["http_cache"]),
                         ("memory_only", "forbidden", "never", True, "no-store"))
        lic = connectors._find("factset")["licence"]
        for phrase in ("nunca gravados", "fora da IA", "exportações"):
            self.assertIn(phrase, lic)

    def test_only_factset_is_licensed_and_no_other_licence_claims_the_rule(self):
        self.assertEqual([k for k, e in si.INVENTORY.items() if e["policy"].get("licensed")], ["factset"])
        for c in connectors.CONNECTORS:
            if c["id"] != "factset":
                self.assertNotIn("nunca gravados", (c.get("licence") or ""), c["id"])

    def test_cache_constants_are_the_memory_cache(self):
        consts = {c["where"]: c["value"] for c in si.INVENTORY["factset"]["cache"]}
        self.assertEqual(consts, {"factset.py:TTL_S": factset.TTL_S, "factset.py:MAX_ENTRIES": factset.MAX_ENTRIES})
        self.assertEqual(factset.TTL_S, 15 * 60)


class Routes(unittest.TestCase):
    def test_every_factset_route_is_declared_and_never(self):
        registered = [pat for pat, fn in app.ROUTES_GET if getattr(fn, "__module__", "").endswith(".factset")]
        self.assertTrue(registered, "the factset module registers no GET route any more?")
        self.assertEqual(sorted(registered), sorted(si.INVENTORY["factset"]["policy"]["ai_routes"]))
        self.assertEqual(sorted(registered), sorted(ai_exposure.ROUTES["factset"]))
        for pat in registered:
            self.assertEqual(ai_exposure.route_class(pat), ai_exposure.NEVER, pat)
        self.assertEqual({pat for pat, _ in factset.ROUTES_GET}, set(registered))

    def test_ask_refuses_every_spelling(self):
        paths = [_concrete(p) for p in ai_exposure.ROUTES["factset"]]
        paths += ["/API/FACTSET/forward", "/api//factset/forward", "/api/factset/forward/", "/api/./factset/forward",
                  "/api/factset/fh/PETR4?actual=5", "/api/Factset/consensus/PETR4"]
        for path in paths:
            for allow in (False, True):  # the opt-in for personal data must not unlock it
                with self.subTest(path=path, allow_portfolio=allow):
                    try:
                        reason = ai.route_allowed(path, {}, allow)
                    except (ValueError, LookupError, PermissionError):
                        continue  # malformed or unknown: refused by raising
                    self.assertIsNotNone(reason, "the assistant could call a FactSet route")
                    with self.assertRaises((PermissionError, ValueError, LookupError)):
                        ai.api_get(path, allow)

    def test_no_table_or_kv_namespace_is_factsets(self):
        for name in list(ai_exposure.TABLES) + list(ai_exposure.KV):
            self.assertNotIn("factset", name.lower())

    def test_ask_panel_reading_has_no_factset_route(self):
        """read_panel re-runs only routes the function table names; a FH / COMP panel never names a /api/factset path."""
        src = (HERE / "ai.py").read_text("utf-8")
        self.assertNotIn("/api/factset", src)


class McpBridge(unittest.TestCase):
    def test_excluded_denied_and_not_in_the_catalogue(self):
        for pat in ai_exposure.ROUTES["factset"]:
            with self.subTest(pattern=pat):
                self.assertTrue(mcp.excluded(pat))
                self.assertTrue(mcp._denied_path(_concrete(pat)))
        for spelling in ("/API/FACTSET/forward", "/api//factset/forward", "%2Fapi%2Ffactset%2Fforward", "%252Fapi%252Ffactset%252Fforward",
                         "/api/./factset/fh/PETR4", "/api/factset/forward?x=1"):
            self.assertTrue(mcp._denied_path(spelling), spelling)
        cat = mcp.catalogue()
        blob = json.dumps(cat).lower()
        self.assertNotIn("factset", blob.replace("factset.py", ""), "the MCP catalogue mentions FactSet")


class HttpAndStorage(unittest.TestCase):
    def setUp(self):
        factset.clear()

    def test_every_route_answers_no_store(self):
        with _keys(), mock.patch.object(factset, "get_json", return_value=_body()):
            outs = [factset.h_status({}), factset.h_highlights({}, "PETR4"), factset.h_consensus({}, "PETR4"),
                    factset.h_forward({"tickers": "PETR4,VALE3"})]
        for out in outs:
            self.assertIsInstance(out, Raw)
            cc = out.headers["Cache-Control"].lower()
            self.assertIn("no-store", cc)
            self.assertNotIn("max-age=1", cc)
        sender = (HERE / "app.py").read_text("utf-8").split("def _send_raw", 1)[1].split("def _send_stream", 1)[0]
        self.assertIn("raw.headers.items()", sender, "app._send_raw must pass the route's own headers")
        self.assertNotIn("max-age", sender)
        self.assertNotIn("ETag", sender)

    def test_nothing_is_written_to_sqlite_kv_or_disk(self):
        """Through net.get_json for real (only urlopen is replaced), so net's own side writes are covered too."""
        store.db()
        before = _footprint()
        with _keys(), _urlopen_returning(_body()) as opened:
            factset.highlights("PETR4", 2, 1)
            factset.consensus("VALE3")
            factset.forward(["PETR4", "ITUB4"])
            self.assertGreaterEqual(opened.call_count, 3, "the calls did not go through net")
            self.assertGreater(len(factset._cache), 0, "the memory cache is the only place the data lives")
        self.assertEqual(_footprint(), before, "a FactSet call changed the content of a table or created/changed a file")
        factset.clear()
        self.assertEqual(len(factset._cache), 0)

    def test_only_a_request_counter_is_persisted(self):
        """The one trace of a FactSet call in sqlite is net's per-month request counter: a plain integer, no data."""
        with _keys(), _urlopen_returning(_body()):
            factset.highlights("PETR4", 2, 1)
        net.flush_side_writes()
        rows = store.rows("SELECT k, v FROM kv WHERE lower(k) LIKE '%factset%' OR lower(v) LIKE '%factset%'")
        for r in rows:
            self.assertRegex(r["k"], r"^quota:FactSet:\d{4}-\d{2}$", f"FactSet-named kv row: {r['k']}")
            self.assertRegex(str(r["v"]), r"^\d+$", "the counter holds a number, never a payload")

    def test_the_footprint_check_sees_an_update(self):
        """The check above is not blind to REPLACE / UPDATE: change one kv row and the hash moves."""
        store.db()
        store.kv_set("c09:probe", "a")
        before = _footprint()
        store.kv_set("c09:probe", "b")
        try:
            self.assertNotEqual(_footprint()[0], before[0])
        finally:
            store.db().execute("DELETE FROM kv WHERE k='c09:probe'")
            store.db().commit()

    def test_the_module_has_no_way_to_persist(self):
        tree = ast.parse((HERE / "factset.py").read_text("utf-8"))
        imported = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                imported |= {a.name.split(".")[0] for a in n.names}
            elif isinstance(n, ast.ImportFrom):
                imported |= {(n.module or "").split(".")[0]} | {a.name for a in n.names}
        self.assertFalse(imported & FORBIDDEN_IMPORTS, f"factset.py imports {imported & FORBIDDEN_IMPORTS}")
        for n in ast.walk(tree):
            if isinstance(n, ast.Call):
                f = n.func
                name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None
                self.assertNotIn(name, FORBIDDEN_CALLS, f"factset.py line {n.lineno} calls {name}")


class Export(unittest.TestCase):
    def test_contract_metadata_forbids_export(self):
        u = contract_meta.usage(r"^/api/factset/fh/([A-Za-z0-9.\-]+)$", ["FactSet"])
        self.assertFalse(u["export"])
        self.assertEqual(u["ai_class"], ai_exposure.NEVER)
        mixed = contract_meta.usage(r"^/api/prices/([A-Za-z0-9._^=\-]+)$", ["Tiingo", "FactSet"])
        self.assertFalse(mixed["export"], "a response that blends a FactSet source must not be exportable")
        self.assertIn("FactSet", mixed["export_note"])

    def test_no_worker_module_outside_the_reviewed_list_mentions_factset(self):
        found = {}
        for p in sorted(HERE.rglob("*.py")):
            rel = p.relative_to(HERE).as_posix()
            if "__pycache__" in rel or "factset" not in p.read_text("utf-8").lower():
                continue
            found[rel] = True
        extra = set(found) - set(WORKER_MENTIONS)
        self.assertFalse(extra, f"new worker files mention FactSet — a new export/AI channel? review, then list them: {sorted(extra)}")

    def test_only_connectors_imports_the_module(self):
        for p in sorted(HERE.rglob("*.py")):
            rel = p.relative_to(HERE).as_posix()
            if rel in ("factset.py",) or "__pycache__" in rel:
                continue
            text = p.read_text("utf-8")
            if "factset" not in text:  # an import of it names it in the source: nothing to parse (same check)
                continue
            for n in ast.walk(ast.parse(text)):
                if isinstance(n, ast.ImportFrom) and ((n.module or "").split(".")[-1] == "factset" or any(a.name == "factset" for a in n.names)):
                    self.assertEqual(rel, "connectors.py", f"{rel} imports factset: FactSet values would leave the display channel")
                if isinstance(n, ast.Import) and any(a.name.split(".")[-1] == "factset" for a in n.names):
                    self.fail(f"{rel} imports factset")

    def test_excel_add_in_has_no_factset(self):
        d = REPO / "excel"
        if not d.is_dir():
            self.skipTest("excel/ not in this checkout")
        for p in d.rglob("*"):
            if p.is_file():
                self.assertNotIn("factset", p.read_bytes().decode("utf-8", "ignore").lower(), p.name)
        xl = (HERE / "xl.py").read_text("utf-8").lower()
        self.assertNotIn("factset", xl)  # BDP / BDH / BDS / FLDS read the public routes' payloads in process

    def test_ui_files_that_touch_factset_are_the_reviewed_ones(self):
        src = REPO / "apps" / "desktop" / "src"
        if not src.is_dir():
            self.skipTest("apps/desktop/src not in this checkout")
        found = {p.name for p in src.rglob("*.ts") if "factset" in p.read_text("utf-8").lower()}
        self.assertEqual(found - UI_MENTIONS, set(), f"new UI files touch FactSet — check their CSV/SNAP/export paths, then list them: {sorted(found - UI_MENTIONS)}")
        kit = (src / "functions" / "factsetkit.ts").read_text("utf-8")
        for api in ("localStorage", "sessionStorage", "indexedDB", "caches."):
            self.assertNotIn(api, kit, "the FactSet helper must keep values in memory only")
        self.assertIn("display only", kit.lower())


class DeclaredExceptionsAndGaps(unittest.TestCase):
    """User decisions of 2026-11-10, pinned. Changing one of these tests is changing the licence policy: do it on purpose."""

    def test_inventory_names_them_with_the_decision(self):
        p = si.INVENTORY["factset"]["policy"]
        self.assertEqual([x["id"] for x in p["exceptions"]], ["dcf_consensus_seed"])
        self.assertEqual([x["id"] for x in p["gaps"]], ["local_non_browser_clients", "snapshots_no_server_filter"])
        for x in p["exceptions"] + p["gaps"][:1]:
            self.assertIn("user decision 2026-11-10", x["rationale"])
        self.assertIn("declared exceptions and gaps", p["note"])

    def test_dcf_consensus_seed_is_the_only_place_a_factset_number_is_written_to_the_case(self):
        src = REPO / "apps" / "desktop" / "src" / "functions"
        if not src.is_dir():
            self.skipTest("apps/desktop/src not in this checkout")
        val = (src / "valuation.ts").read_text("utf-8")
        self.assertIn("fsHighlights(sec, 1, 5", val, "the DCF seed is gone or changed: update the declared exception")
        self.assertIn("agora são premissas suas", val, "the user-facing statement that the seeded values are the user's own")
        callers = {p.name for p in src.glob("*.ts") if "fsHighlights(" in p.read_text("utf-8")}
        self.assertEqual(callers, {"factset.ts", "valuation.ts"},
                         "a new caller of the FactSet highlights: is it another way into saved cases? declare it or keep it display-only")
        # the copied values land in dcf_case, which ASK may read only with the portfolio consent
        self.assertEqual(ai_exposure.table_class("dcf_case"), ai_exposure.PERSONAL)
        self.assertEqual(ai_exposure.route_class(r"^/api/dcf/([A-Za-z0-9.\-]+)/cases$"), ai_exposure.PERSONAL)

    def test_local_non_browser_clients_can_reach_factset_routes(self):
        """app.refusal turns away a foreign Host and cross-site browser requests; a request without Sec-Fetch-Site (curl,
        Excel WEBSERVICE, notebooks) passes, including for /api/factset (declared gap)."""
        loopback = {"Host": "127.0.0.1:18100"}
        self.assertIsNone(app.refusal(loopback))
        self.assertIsNone(app.refusal({**loopback, "Sec-Fetch-Site": "same-origin"}))
        self.assertIsNotNone(app.refusal({**loopback, "Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example"}))
        self.assertIsNotNone(app.refusal({"Host": "evil.example"}))
        self.assertTrue(any(pat in dict(app.ROUTES_GET) for pat in ai_exposure.ROUTES["factset"]), "the routes are registered")
        for pat in ai_exposure.ROUTES["factset"]:
            self.assertEqual(ai_exposure.route_class(pat), ai_exposure.NEVER, "still closed to ASK and MCP")

    def test_snapshots_have_no_server_side_licence_filter(self):
        doc = snapshots.build_doc({"fn": "COMP", "security": "PETR4", "header": ["ticker", "FactSet P/L FY1"], "rows": [["PETR4", 4.2]],
                                   "status": {"source": "FactSet"}, "meta": {"licensed": "FactSet"}})
        self.assertEqual(doc["rows"], [["PETR4", 4.2]], "build_doc now filters: update the declared gap snapshots_no_server_filter")


class Vault(unittest.TestCase):
    def test_credentials_stay_local(self):
        c = connectors._find("factset")
        names = [c["secret"]] + [x["secret"] for x in c["extra"]]
        for n in names:
            self.assertTrue(n.startswith(vault.LOCAL_ONLY), n)
        self.assertEqual({factset.USER, factset.KEY}, set(names))


if __name__ == "__main__":
    unittest.main()
