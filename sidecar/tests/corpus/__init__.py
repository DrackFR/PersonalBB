"""Financial corpus (C10) helpers: load a corpus file and compare a value with the tolerance its case declares.

Every corpus comparison goes through check(), so the tolerance a test applies is the one written in the JSON (the
meta test, test_corpus_meta.py, verifies that every case is passed to check() somewhere). Pure stdlib; imports nothing
from personalbb_worker.
"""

import json
import math
from pathlib import Path

HERE = Path(__file__).parent


def load(name: str) -> dict[str, dict]:
    """{case id: case} of corpus/<name>.json."""
    doc = json.loads((HERE / f"{name}.json").read_text(encoding="utf-8"))
    return {c["id"]: c for c in doc["cases"]}


def fixture(name: str) -> dict:
    """corpus/fixtures/<name>.json: values fetched from an official publisher and stored with their provenance
    (publisher, exact URL, retrieval date). Tests read them offline; nothing is fetched at test time."""
    return json.loads((HERE / "fixtures" / f"{name}.json").read_text(encoding="utf-8"))


def tolerance(case: dict, metric: str | None = None) -> dict:
    if metric is not None and "tolerances" in case:
        return {"abs": case["tolerances"][metric]}
    return case["tolerance"]


def check(test, got, want, case: dict, metric: str | None = None, msg=None) -> None:
    """Assert got ≈ want under the case's tolerance: exact, abs, rel (× max(1, |want|)) or abs_scaled (same scaling)."""
    t = tolerance(case, metric)
    label = f"{case['id']}{'/' + metric if metric else ''}{': ' + str(msg) if msg is not None else ''}"
    if t.get("exact"):
        test.assertEqual(got, want, label)
        return
    test.assertIsNotNone(got, label)
    test.assertTrue(math.isfinite(got), label)
    if "abs" in t:
        bound = t["abs"]
    elif "rel" in t:
        bound = t["rel"] * max(1.0, abs(want))
    elif "abs_scaled" in t:
        bound = t["abs_scaled"] * max(1.0, abs(want))
    else:
        raise AssertionError(f"{label}: tolerance {t} has no abs/rel/abs_scaled/exact")
    test.assertLessEqual(abs(got - want), bound, f"{label}: {got!r} vs {want!r} (bound {bound:g})")


def check_all(test, got, want, case: dict, metric: str | None = None, msg=None) -> None:
    """check() element by element; the lengths must match."""
    got, want = list(got), list(want)
    test.assertEqual(len(got), len(want), f"{case['id']}: length")
    for k, (g, w) in enumerate(zip(got, want)):
        check(test, g, w, case, metric, f"[{k}]" if msg is None else f"{msg}[{k}]")
