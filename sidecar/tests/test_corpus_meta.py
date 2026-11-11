from _isolation import TMP as _TMP  # noqa: F401

# Financial corpus (C10): the corpus files themselves. Every case says where its expected value comes from, whether it
# is a synthetic sample or a validation against official / published data, and why its tolerance is what it is; every
# case is looked up in code (CASES["ID"], not a comment) and passed to corpus.check / check_all, so the tolerance a test
# applies is the one its JSON declares.

import ast
import json
import unittest
from pathlib import Path

HERE = Path(__file__).parent
CORPUS = HERE / "corpus"
FIXTURES = CORPUS / "fixtures"
CLASSES = {"synthetic", "official", "published_reference"}
TOL_KEYS = {"abs", "rel", "exact", "abs_scaled", "per_metric", "min_vega"}
CHECKS = {"check", "check_all"}


def cases() -> list[tuple[str, dict]]:
    out = []
    for p in sorted(CORPUS.glob("*.json")):
        doc = json.loads(p.read_text(encoding="utf-8"))
        assert doc["corpus"] == p.stem, p
        out += [(p.name, c) for c in doc["cases"]]
    return out


def test_modules() -> list[tuple[str, ast.Module]]:
    return [(p.name, ast.parse(p.read_text(encoding="utf-8"))) for p in sorted(HERE.glob("test_corpus_*.py"))
            if p.name != Path(__file__).name]


def _ids_in(node, ids: set[str]) -> set[str]:
    """Case ids used as a subscript key anywhere under node (CASES["X"], load("…")["X"])."""
    return {n.slice.value for n in ast.walk(node) if isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant)
            and n.slice.value in ids}


def _target_names(t) -> set[str]:
    if isinstance(t, ast.Name):
        return {t.id}
    if isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id == "self":
        return {"self." + t.attr}
    if isinstance(t, (ast.Tuple, ast.List)):
        return set().union(*(_target_names(e) for e in t.elts)) if t.elts else set()
    return set()


def _expr_name(e) -> str | None:
    if isinstance(e, ast.Name):
        return e.id
    if isinstance(e, ast.Attribute) and isinstance(e.value, ast.Name) and e.value.id == "self":
        return "self." + e.attr
    return None


def checked_ids(tree: ast.Module, ids: set[str]) -> set[str]:
    """Ids of the cases passed (directly or through a variable bound to CASES["X"]) as the case argument of check()."""
    out: set[str] = set()
    scopes = [n for n in ast.walk(tree) if isinstance(n, (ast.ClassDef, ast.FunctionDef))] + [tree]
    for scope in scopes:
        bound: dict[str, set[str]] = {}
        for n in ast.walk(scope):
            if isinstance(n, ast.Assign):
                for t in n.targets:
                    for name in _target_names(t):
                        bound.setdefault(name, set()).update(_ids_in(n.value, ids))
            elif isinstance(n, ast.For):
                for name in _target_names(n.target):
                    bound.setdefault(name, set()).update(_ids_in(n.iter, ids))
        for n in ast.walk(scope):
            if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in CHECKS):
                continue
            arg = n.args[3] if len(n.args) > 3 else next((k.value for k in n.keywords if k.arg == "case"), None)
            if arg is None:
                continue
            out |= _ids_in(arg, ids)
            name = _expr_name(arg)
            if name:
                out |= bound.get(name, set())
    return out


class CorpusMetadataTest(unittest.TestCase):
    def test_files_exist(self):
        self.assertGreaterEqual(len(list(CORPUS.glob("*.json"))), 7)

    def test_every_case_is_documented(self):
        seen = set()
        for name, c in cases():
            with self.subTest(case=c.get("id"), file=name):
                self.assertNotIn(c["id"], seen)
                seen.add(c["id"])
                self.assertIn(c["class"], CLASSES)
                for k in ("target", "derivation", "tolerance_reason"):
                    self.assertTrue(str(c.get(k) or "").strip(), k)
                self.assertTrue(c["tolerance"] and set(c["tolerance"]) <= TOL_KEYS, c["tolerance"])
                if c["tolerance"].get("per_metric"):
                    self.assertTrue(c.get("tolerances"), "per_metric needs a 'tolerances' map")
                if c["class"] != "synthetic":
                    self.assertTrue(c.get("source"), "official/published cases name their source")
                    self.assertTrue(c.get("source_date"), "and when it was published or consulted")
                self.assertNotIn("known_product_gap", c, "an open product gap belongs in the docs and an expectedFailure")

    def test_every_case_is_looked_up_in_code(self):
        ids = {c["id"] for _, c in cases()}
        used = set().union(*(_ids_in(tree, ids) for _, tree in test_modules()))
        self.assertEqual(sorted(ids - used), [])

    def test_every_case_tolerance_is_applied_through_check(self):
        ids = {c["id"] for _, c in cases()}
        used = set().union(*(checked_ids(tree, ids) for _, tree in test_modules()))
        self.assertEqual(sorted(ids - used), [], "pass these cases to corpus.check so their JSON tolerance is the one applied")

    def test_live_claims_are_backed_by_a_stored_answer(self):
        """A case may say it was checked against a live source only if the fetched answer is stored: 'retrieved' names
        the day, 'fixtures' the files of corpus/fixtures holding the answer with its publisher, URL and the same day.
        Anything else is 'recalled offline' and says so."""
        used = set()
        for name, c in cases():
            with self.subTest(case=c["id"], file=name):
                claims = any(w in str(c.get("source_date", "")).lower() for w in ("live official source", "live published source", "retrieved"))
                self.assertEqual(claims, "retrieved" in c, "source_date and 'retrieved' must agree")
                if name == "official.json":
                    self.assertIn("retrieved", c, "official.json holds fetched cases only")
                    self.assertEqual(c["class"], "official")
                    self.assertTrue((c.get("product") or {}).get("checked"), "record what the product computed, and when")
                if "retrieved" not in c:
                    self.assertNotIn("fixtures", c)
                    continue
                self.assertNotEqual(c["class"], "synthetic")
                self.assertRegex(c["retrieved"], r"^\d{4}-\d{2}-\d{2}$")
                self.assertIn("http", c["source"], "the exact URL of the publisher")
                self.assertTrue(c.get("fixtures"), "name the stored answer")
                for f in c["fixtures"]:
                    path = FIXTURES / f"{f}.json"
                    self.assertTrue(path.is_file(), path)
                    text = path.read_text(encoding="utf-8")
                    doc = json.loads(text)
                    self.assertEqual(doc.get("retrieved"), c["retrieved"], f)
                    self.assertIn("publisher", text, f)
                    self.assertIn("http", text, f)
                    used.add(f)
        self.assertEqual(sorted(p.stem for p in FIXTURES.glob("*.json")), sorted(used), "every stored answer belongs to a case")

    def test_both_kinds_are_present(self):
        kinds = {c["class"] for _, c in cases()}
        self.assertTrue({"synthetic", "official", "published_reference"} <= kinds)


if __name__ == "__main__":
    unittest.main()
