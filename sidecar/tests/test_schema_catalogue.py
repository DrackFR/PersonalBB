"""Schema catalogue (schema.py): every table, index, trigger and ALTER the worker's source creates is catalogued with
the module that owns it, the catalogue matches a fresh database built by every module, and it agrees with
ai_exposure.TABLES and backup.py's table lists. Static source scan + one child process on a throwaway state dir."""

from _isolation import TMP as _TMP  # noqa: F401  (must precede package import)

import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import unittest  # noqa: E402
from pathlib import Path  # noqa: E402

from personalbb_worker import ai_exposure, backup, schema, store  # noqa: E402

PKG = Path(schema.__file__).resolve().parent

_NAME = r"[\"'`\[]?(?!IF\s+NOT\b)([A-Za-z_]\w*)[\"'`\]]?"
_IFNE = r"(?:IF\s+NOT\s+EXISTS\s+)?"
DDL = re.compile(r"\bCREATE\s+(?:UNIQUE\s+)?(TEMP\s+|TEMPORARY\s+)?(VIRTUAL\s+TABLE|TABLE|INDEX|TRIGGER|VIEW)\s+"
                 + _IFNE + _NAME
                 + r"(?:\s+ON\s+" + _NAME
                 + r"|\s+(?:AFTER|BEFORE|INSTEAD\s+OF)\s+(?:INSERT|DELETE|UPDATE(?:\s+OF\s+[\w\s,]+?)?)\s+ON\s+" + _NAME
                 + r")?", re.I)
DYNAMIC = re.compile(r"\bCREATE\s+(?:UNIQUE\s+|TEMP\s+|TEMPORARY\s+|VIRTUAL\s+)*(?:TABLE|INDEX|TRIGGER|VIEW)\s+"
                     + _IFNE + r"\{|\bALTER\s+TABLE\s+\{", re.I)
ALTER = re.compile(r"\bALTER\s+TABLE\s+" + _NAME + r"\s+(\w+)(?:\s+(\w+))?(?:\s+(\w+))?", re.I)
NAMED = re.compile(r"NamedCases\(\s*[\"']([A-Za-z_]\w*)[\"']")

# "memory": outside the state database (an in-memory probe, or a module's own cache file such as thirteenf's)
KIND_OF = {"TABLE": ("table", "temp", "memory"), "VIRTUAL TABLE": ("virtual", "memory"), "INDEX": ("index", "memory"),
           "TRIGGER": ("trigger",), "VIEW": ("view",)}

# Catalogued objects the child process below does not create: made by a function that needs data or a network
# answer (tiingo_extra), or never made for an FTS5 table with external content (nse_fts_content).
NOT_IN_FRESH_PROBE = {"tiingo_extra", "nse_fts_content"}


def _sources():
    for f in sorted(PKG.rglob("*.py")):
        rel = f.relative_to(PKG)
        if {"strategies", "examples"} & set(rel.parts):
            continue  # LEAN algorithm scripts: they run in the engine and create no worker table
        yield ".".join(rel.with_suffix("").parts), f.read_text(encoding="utf-8")


OWN_DATABASE = re.compile(r"^OWN_DATABASE\s*=", re.M)


def _own_database(mod: str, text: str) -> bool:
    """A module whose DDL is for a SQLite file of its own (schema.OWN_DATABASES, or its own OWN_DATABASE line)."""
    return mod in schema.OWN_DATABASES or bool(OWN_DATABASE.search(text))


def _state_sources():
    """The sources whose DDL is for the state database."""
    return ((mod, text) for mod, text in _sources() if not _own_database(mod, text))


def _creators(obj: schema.Obj) -> tuple:
    return (obj.owner, *obj.also)


class SourceScan(unittest.TestCase):
    def test_every_ddl_statement_in_the_source_is_catalogued(self):
        problems, seen = [], 0
        for mod, text in _state_sources():
            for m in DDL.finditer(text):
                seen += 1
                temp, kind, name, on = m.group(1), re.sub(r"\s+", " ", m.group(2).upper()), m.group(3), \
                    m.group(4) or m.group(5)
                obj = schema.CATALOGUE.get(name)
                if obj is None:
                    problems.append(f"{mod}: CREATE {kind} {name} is not in schema.CATALOGUE")
                    continue
                if mod not in _creators(obj):
                    problems.append(f"{mod}: creates {name}, catalogued under {_creators(obj)}")
                if obj.kind not in KIND_OF[kind] or (temp and obj.kind != "temp"):
                    problems.append(f"{mod}: CREATE {temp or ''}{kind} {name}, catalogued as {obj.kind}")
                if on and obj.table != on:
                    problems.append(f"{mod}: {name} is ON {on}, catalogued on {obj.table}")
            for m in NAMED.finditer(text):
                obj = schema.CATALOGUE.get(m.group(1))
                if obj is None or obj.kind != "table" or mod != obj.owner or "namedcases" not in obj.also:
                    problems.append(f"{mod}: NamedCases({m.group(1)!r}) needs a table entry owned by {mod}, "
                                    f"also=('namedcases',)")
        self.assertGreater(seen, 100)
        self.assertEqual(problems, [], "catalogue these in schema.CATALOGUE (docs/schema-compat.md)")

    def test_every_alter_table_is_catalogued(self):
        problems, seen = [], set()
        for mod, text in _state_sources():
            for m in ALTER.finditer(text):
                table, verb, w2, w3 = m.group(1), m.group(2).upper(), m.group(3), m.group(4)
                if verb == "ADD":
                    col = w3 if (w2 or "").upper() == "COLUMN" else w2
                    key, kind = f"{table}.{col}", "column"
                elif verb == "RENAME" and (w2 or "").upper() == "TO":
                    key, kind = w3, "transient"
                else:
                    problems.append(f"{mod}: ALTER TABLE {table} {verb} … has no catalogue kind yet: add one to "
                                    f"schema.py and to this test, and decide its MIN_WRITER")
                    continue
                seen.add(key)
                obj = schema.CATALOGUE.get(key)
                if obj is None or obj.kind != kind or obj.table != table or mod not in _creators(obj):
                    problems.append(f"{mod}: ALTER TABLE {table} {verb} … needs CATALOGUE[{key!r}] = "
                                    f"Obj({kind!r}, {mod!r}, {table!r}, since=<new {mod} version>)")
        self.assertTrue({"ai_conv.fncat", "news_ai.src", "fundamental_fact_old"} <= seen, seen)
        self.assertEqual(problems, [])

    def test_placeholders_in_ddl_only_where_catalogued(self):
        found = sorted({mod for mod, text in _state_sources() if DYNAMIC.search(text)})
        self.assertEqual(found, sorted(schema.DYNAMIC_DDL),
                         "a CREATE/ALTER whose name is an f-string placeholder: catalogue what it creates and list "
                         "the module in schema.DYNAMIC_DDL")

    def test_own_database_line_exempts_a_module(self):
        text = 'OWN_DATABASE = "sec13f/x.sqlite"  # schema.py: DDL here is for that file\nDDL = "CREATE TABLE zz (a)"\n'
        self.assertTrue(_own_database("anymodule", text))
        self.assertFalse(_own_database("anymodule", 'X = "CREATE TABLE zz (a)"  # OWN_DATABASE = no\n'))
        self.assertTrue(_own_database("thirteenf", ""))                     # listed in schema.OWN_DATABASES
        self.assertNotIn("thirteenf", {m for m, _ in _state_sources()})

    def test_no_stale_entries(self):
        texts = dict(_sources())
        stale = []
        for name, obj in schema.CATALOGUE.items():
            if obj.kind == "shadow":
                continue  # FTS5 makes them from the virtual table's name
            word = name.split(".")[-1]
            if not any(re.search(rf"\b{re.escape(word)}\b", texts.get(m, "")) for m in _creators(obj)):
                stale.append(f"{name} ({obj.owner})")
            if obj.owner not in texts and obj.owner != "schema":
                stale.append(f"{name}: no module {obj.owner}")
        self.assertEqual(stale, [], "schema.CATALOGUE lists objects their module no longer creates")


class CatalogueConsistency(unittest.TestCase):
    def test_tables_agree_with_ai_exposure(self):
        ours = schema.state_tables() | {n for n, o in schema.CATALOGUE.items() if o.kind == "temp"}
        theirs = {t for t in ai_exposure.TABLES if not t.startswith("sqlite_")}
        self.assertEqual(sorted(ours - theirs), [], "classify these tables in ai_exposure.TABLES")
        self.assertEqual(sorted(theirs - ours), [], "ai_exposure.TABLES lists tables schema.CATALOGUE does not know")

    def test_backup_lists_name_catalogued_tables(self):
        tables = schema.state_tables()
        self.assertEqual(sorted(set(backup.DERIVED_TABLES) - tables), [])
        for name, expected in backup.EXPECTED_TABLES.items():
            self.assertEqual(sorted(set(expected) - tables), [], name)

    def test_entries_are_well_formed(self):
        kinds = set(schema.STATE_KINDS) | {"column", "temp", "transient", "memory", "view"}
        for name, obj in schema.CATALOGUE.items():
            self.assertIn(obj.kind, kinds, name)
            self.assertGreaterEqual(obj.since, 1, name)
            if obj.kind == "table":
                self.assertEqual(obj.table, name)
            elif obj.kind in ("index", "trigger", "column", "shadow", "transient"):
                self.assertIn(obj.table, schema.CATALOGUE, name)
                self.assertNotEqual(obj.table, name)
            if obj.kind == "column":
                self.assertEqual(name.split(".")[0], obj.table)

    def test_capabilities(self):
        self.assertEqual(schema.CAPABILITIES["schema"], schema.FORMAT)
        self.assertEqual(schema.CAPABILITIES["ai"], 2)       # ai_conv.fncat
        self.assertEqual(schema.CAPABILITIES["aidocs"], 2)   # news_ai.src
        self.assertEqual(schema.CAPABILITIES["store"], 1)
        self.assertEqual(schema.CAPABILITIES["dcf"], 1)
        for owner, v in schema.MIN_WRITER.items():
            self.assertIn(owner, schema.CAPABILITIES)
            self.assertLessEqual(v, schema.CAPABILITIES[owner])  # never ahead of the code that declares it
        self.assertEqual(schema.CATALOGUE[schema.CAPABILITY_TABLE].owner, "store")
        self.assertIn(f"CREATE TABLE IF NOT EXISTS {schema.CAPABILITY_TABLE}", store.SCHEMA)


# A fresh state dir in a child process: import every worker module, run every schema it declares, list sqlite_master
# and the columns of each table.
_FRESH_PROBE = r"""
import importlib, json, os, pkgutil, re, sqlite3
from pathlib import Path
state = Path(os.environ["PERSONALBB_STATE_DIR"]).resolve()
assert Path(os.environ["PERSONALBB_TEST_TMP"]).resolve() in state.parents, state
from personalbb_worker import config, schema, store
assert Path(config.STATE_DIR).resolve() == state, config.STATE_DIR
from personalbb_worker.namedcases import NamedCases
names = []
for sub in ("", ".sources", ".lean"):
    pkg = importlib.import_module("personalbb_worker" + sub)
    names += [f"personalbb_worker{sub}.{m.name}" for m in pkgutil.iter_modules(pkg.__path__)
              if not m.ispkg and m.name != "__main__"]
errors, skipped, conn = [], [], store.db()
for name in names:
    try:
        mod = importlib.import_module(name)
    except Exception as e:
        errors.append(f"import {name}: {e!r}")
        continue
    if name.split(".", 1)[1] in schema.OWN_DATABASES or getattr(mod, "OWN_DATABASE", None):
        skipped.append(name)  # its DDL is for a file of its own, never for the state database
        continue
    for attr, v in list(vars(mod).items()):
        if attr.startswith("__"):
            continue
        try:
            if isinstance(v, str) and re.search(r"CREATE\s+(VIRTUAL\s+)?TABLE", v, re.I) and "{" not in v:
                conn.executescript(v)
            elif isinstance(v, NamedCases):
                v._db()
            elif attr in ("_db", "_rank_db", "db") and callable(v) and getattr(v, "__module__", "") == name:
                v()
        except Exception as e:
            errors.append(f"{name}.{attr}: {e!r}")
conn.commit()
store.close()
c = sqlite3.connect(store._DB_PATH)
objects = [list(r) for r in c.execute("SELECT type, name, tbl_name FROM sqlite_master")]
columns = {t: [r[1] for r in c.execute(f'PRAGMA table_xinfo("{t}")')] for k, t, _ in objects if k == "table"}
print(json.dumps({"objects": objects, "columns": columns, "errors": errors, "skipped": skipped,
                  "compat": store.compat()["state"]}))
"""


class FreshDatabase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        state = Path(_TMP) / "schema-catalogue-probe" / "state"
        env = {**os.environ, "PERSONALBB_STATE_DIR": str(state), "PERSONALBB_DATA_DIR": str(state.parent / "data"),
               "PERSONALBB_TEST_TMP": _TMP, "PERSONALBB_PROFILE": "test",
               "PYTHONPATH": str(PKG.parent) + os.pathsep + os.environ.get("PYTHONPATH", "")}
        res = subprocess.run([sys.executable, "-c", _FRESH_PROBE], env=env, capture_output=True, text=True,
                             timeout=300, cwd=str(PKG.parent))
        if res.returncode != 0:
            raise AssertionError(res.stderr[-3000:])
        cls.out = json.loads(res.stdout.strip().splitlines()[-1])
        cls.objects = {name: (kind, table) for kind, name, table in cls.out["objects"]
                       if not name.startswith("sqlite_")}

    def test_probe_built_the_module_schemas(self):
        self.assertTrue({"ledger_txn", "dcf_case", "plan_case", "cix_def", "paper_order", "thesis", "decision",
                         "chart_drawing", "ai_conv", "news_ai", "nse_doc", "kv", schema.CAPABILITY_TABLE}
                        <= set(self.objects), (sorted(self.objects), self.out["errors"]))
        self.assertEqual(self.out["compat"], "ok")

    def test_every_object_of_a_fresh_database_is_catalogued(self):
        problems = []
        for name, (kind, table) in sorted(self.objects.items()):
            obj = schema.CATALOGUE.get(name)
            if obj is None or obj.kind not in schema.STATE_KINDS:
                problems.append(f"{kind} {name} (on {table}) is not catalogued")
                continue
            want = {"table": ("table", "virtual", "shadow"), "index": ("index",), "trigger": ("trigger",)}[kind]
            if obj.kind not in want or (kind != "table" and obj.table != table):
                problems.append(f"{kind} {name} on {table}: catalogued as {obj.kind} on {obj.table}")
        self.assertEqual(problems, [], "catalogue these in schema.CATALOGUE")

    def test_every_catalogued_object_is_in_a_fresh_database(self):
        missing = {n for n in schema.state_objects() if n not in self.objects}
        self.assertEqual(sorted(missing - NOT_IN_FRESH_PROBE), [], self.out["errors"])

    def test_own_database_modules_are_not_run_against_the_state_database(self):
        present = {m for m, _ in _sources()}
        expected = {f"personalbb_worker.{m}" for m in schema.OWN_DATABASES if m in present}
        self.assertTrue(expected <= set(self.out["skipped"]), self.out["skipped"])
        self.assertFalse([n for n in self.objects if n.startswith("f13_")])  # thirteenf's own tables stay out

    def test_added_columns_exist(self):
        for name, obj in schema.CATALOGUE.items():
            if obj.kind == "column":
                self.assertIn(name.split(".", 1)[1], self.out["columns"].get(obj.table, []), name)


if __name__ == "__main__":
    unittest.main()
