"""C12 reproducible manifests: build id in a checkout, a worktree (.git FILE) and the installed bundle (stamp), the
dirty flag, execution manifests of the contracted flows (prices / TR, CALC, DCF / WACC, PERF / RISK, BTST), the
document vs execution fingerprints of a snapshot, and manifests under C11's read-only mode."""

import _isolation  # noqa: F401  (must precede package import)

import contextlib  # noqa: E402
import copy  # noqa: E402
import hashlib  # noqa: E402
import http.client  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import random  # noqa: E402
import shutil  # noqa: E402
import sqlite3  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import unittest  # noqa: E402
from datetime import date, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest import mock  # noqa: E402

import test_dcf_asof as W  # noqa: E402  (synthetic US world of C07)
from personalbb_worker import app, calc, contracts, ledger, manifest, net, snapshots, store, wacc  # noqa: E402
from personalbb_worker import backtest as B  # noqa: E402
from personalbb_worker import quantdata  # noqa: E402

TODAY = date.today()
SHA = "0123456789abcdef0123456789abcdef01234567"
SHA2 = "fedcba9876543210fedcba9876543210fedcba98"
CLEAN = lambda root: (False, None, 0)  # noqa: E731
DIRTY = lambda root: (True, None, 3)  # noqa: E731
NO_GIT = lambda root: (None, "git não encontrado no PATH / git not on the PATH", None)  # noqa: E731


def ago(n: int) -> str:
    return (TODAY - timedelta(days=n)).isoformat()


def strict(path: str, payload: dict) -> dict:
    with mock.patch.dict(os.environ, {"PERSONALBB_CONTRACTS": "strict"}):
        return contracts.respond(path.split("?")[0], payload)


def git_available() -> bool:
    return shutil.which("git") is not None


class Tree:
    """A throwaway folder laid out like the repo (sidecar/src/personalbb_worker) or like the installed app."""

    def __init__(self, test: unittest.TestCase):
        self.root = Path(tempfile.mkdtemp(dir=_isolation.TMP))
        test.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def checkout(self, name="repo") -> tuple[Path, Path]:
        root = self.root / name
        pkg = root / "sidecar" / "src" / "personalbb_worker"
        pkg.mkdir(parents=True)
        return root, pkg

    @staticmethod
    def git(root: Path, head="ref: refs/heads/main", refs=None, packed=None) -> Path:
        g = root / ".git"
        (g / "refs" / "heads").mkdir(parents=True)
        (g / "HEAD").write_text(head + "\n", "utf-8")
        for ref, sha in (refs or {}).items():
            p = g / ref
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(sha + "\n", "utf-8")
        if packed:
            (g / "packed-refs").write_text("# pack-refs with: peeled fully-peeled sorted\n"
                                           + "".join(f"{sha} {ref}\n" for ref, sha in packed.items()), "utf-8")
        return g


class BuildIdTest(unittest.TestCase):
    def test_checkout_with_loose_ref_clean_and_dirty(self):
        root, pkg = Tree(self).checkout()
        Tree.git(root, refs={"refs/heads/main": SHA})
        b = manifest.compute_build(pkg, root, CLEAN)
        self.assertEqual((b["source"], b["commit"], b["ref"], b["dirty"], b["worktree"]),
                         ("git", SHA, "refs/heads/main", False, False))
        self.assertEqual(b["id"], SHA[:12])
        self.assertIsNone(b["reason"])
        d = manifest.compute_build(pkg, root, DIRTY)
        self.assertEqual((d["id"], d["dirty"], d["changes"]), (SHA[:12] + "-dirty", True, 3))

    def test_checkout_with_packed_ref(self):
        root, pkg = Tree(self).checkout()
        Tree.git(root, packed={"refs/heads/main": SHA, "refs/tags/v1": SHA2})
        self.assertEqual(manifest.compute_build(pkg, root, CLEAN)["commit"], SHA)

    def test_worktree_whose_git_is_a_file(self):
        t = Tree(self)
        main, _ = t.checkout("main")
        g = Tree.git(main, refs={"refs/heads/main": SHA}, packed={"refs/heads/feature": SHA2})
        wt_git = g / "worktrees" / "wt"
        wt_git.mkdir(parents=True)
        (wt_git / "HEAD").write_text("ref: refs/heads/feature\n", "utf-8")
        (wt_git / "commondir").write_text("../..\n", "utf-8")
        wt, pkg = t.checkout("wt")
        (wt / ".git").write_text(f"gitdir: {wt_git.as_posix()}\n", "utf-8")
        b = manifest.compute_build(pkg, wt, DIRTY)
        self.assertEqual((b["source"], b["commit"], b["worktree"], b["id"]), ("git", SHA2, True, SHA2[:12] + "-dirty"))
        # relative gitdir, detached HEAD
        (wt_git / "HEAD").write_text(SHA + "\n", "utf-8")
        (wt / ".git").write_text("gitdir: " + os.path.relpath(wt_git, wt).replace("\\", "/") + "\n", "utf-8")
        b = manifest.compute_build(pkg, wt, CLEAN)
        self.assertEqual((b["commit"], b["ref"], b["id"]), (SHA, None, SHA[:12]))

    def test_installed_bundle_reads_the_stamp(self):
        app_dir = Tree(self).root / "Programs" / "PersonalBB"
        pkg = app_dir / "sidecar" / "personalbb_worker"
        pkg.mkdir(parents=True)
        (pkg / manifest.STAMP_NAME).write_text(json.dumps({"schema": manifest.BUILD_SCHEMA, "commit": SHA, "dirty": True,
                                                           "version": manifest.__version__,
                                                           "built_at": "2026-11-10T12:00:00Z"}), "utf-8")
        b = manifest.compute_build(pkg, pkg.parents[2], mock.Mock(side_effect=AssertionError("no git here")))
        self.assertEqual((b["source"], b["commit"], b["dirty"], b["id"], b["built_at"]),
                         ("stamp", SHA, True, SHA[:12] + "-dirty", "2026-11-10T12:00:00Z"))
        self.assertIn("not a source checkout", b["reason"])
        # a BOM (PowerShell 5.1 Set-Content) is read too
        (pkg / manifest.STAMP_NAME).write_bytes(b"\xef\xbb\xbf" + json.dumps(
            {"schema": manifest.BUILD_SCHEMA, "commit": SHA, "dirty": False}).encode("utf-8"))
        self.assertEqual(manifest.compute_build(pkg, pkg.parents[2])["id"], SHA[:12])

    def test_checkout_without_git_falls_back_to_the_stamp(self):
        root, pkg = Tree(self).checkout()
        (pkg / manifest.STAMP_NAME).write_text(json.dumps({"schema": manifest.BUILD_SCHEMA, "commit": SHA2,
                                                           "dirty": False}), "utf-8")
        b = manifest.compute_build(pkg, root, CLEAN)
        self.assertEqual((b["source"], b["id"]), ("stamp", SHA2[:12]))
        self.assertIn("no .git", b["reason"])
        # a leftover stamp in a checkout without git is reported as possibly stale (fix round, item 4)
        self.assertTrue(b["stamp_in_checkout"])
        self.assertIn("may be stale", b["reason"])
        # in the installed layout the same stamp is not suspect
        app_pkg = Tree(self).root / "app" / "sidecar" / "personalbb_worker"
        app_pkg.mkdir(parents=True)
        shutil.copy(pkg / manifest.STAMP_NAME, app_pkg / manifest.STAMP_NAME)
        self.assertFalse(manifest.compute_build(app_pkg, app_pkg.parents[2])["stamp_in_checkout"])

    def test_unknown_with_a_reason_never_none(self):
        root, pkg = Tree(self).checkout()
        for stamp in (None, "not json", json.dumps({"schema": "other/1", "commit": SHA}),
                      json.dumps({"schema": manifest.BUILD_SCHEMA, "commit": "xyz"})):
            with self.subTest(stamp=stamp):
                if stamp is not None:
                    (pkg / manifest.STAMP_NAME).write_text(stamp, "utf-8")
                b = manifest.compute_build(pkg, root, CLEAN)
                self.assertEqual((b["id"], b["source"]), ("unknown", "unknown"))
                self.assertIsInstance(b["id"], str)
                self.assertTrue(b["reason"])
        Tree.git(root, head="ref: refs/heads/unborn")  # a repository without commits
        b = manifest.compute_build(pkg, root, CLEAN)
        self.assertEqual(b["id"], "unknown")
        self.assertIn("HEAD", b["reason"])

    def test_dirty_unknown_without_git(self):
        root, pkg = Tree(self).checkout()
        Tree.git(root, refs={"refs/heads/main": SHA})
        b = manifest.compute_build(pkg, root, NO_GIT)
        self.assertEqual((b["id"], b["dirty"]), (SHA[:12] + "-unknown", None))  # never read as clean
        self.assertIn("git", b["dirty_reason"])
        # a stamp that does not say whether the tree was dirty is marked the same way
        app_pkg = Tree(self).root / "app" / "sidecar" / "personalbb_worker"
        app_pkg.mkdir(parents=True)
        (app_pkg / manifest.STAMP_NAME).write_text(json.dumps({"schema": manifest.BUILD_SCHEMA, "commit": SHA}), "utf-8")
        self.assertEqual(manifest.compute_build(app_pkg, app_pkg.parents[2])["id"], SHA[:12] + "-unknown")

    def test_reasons_carry_no_local_path_or_user_name(self):
        root, pkg = Tree(self).checkout()
        Tree.git(root, refs={"refs/heads/main": SHA})
        user = "someone"
        why = (f"git status: código 128 (fatal: detected dubious ownership in repository at "
               f"'C:/Users/{user}/PersonalBB/repo' and /home/{user}/x)")
        with mock.patch.dict(os.environ, {"USERNAME": user, "USER": user}):
            b = manifest.compute_build(pkg, root, lambda r: (None, why, None))
        self.assertNotIn(user, b["dirty_reason"])
        self.assertNotIn("C:/Users", b["dirty_reason"])
        self.assertNotIn("/home/", b["dirty_reason"])
        self.assertIn("dubious ownership", b["dirty_reason"])

    def test_health_reads_the_build_without_waiting(self):
        with mock.patch.dict(manifest._cache, {}, clear=True), mock.patch.object(manifest, "warm") as warm:
            self.assertEqual(manifest.build_id_nowait(), "pending")
            warm.assert_called_once()
        with mock.patch.dict(manifest._cache, {"build": {"id": "abc"}}):
            self.assertEqual(manifest.build_id_nowait(), "abc")
        self.assertEqual(app.h_health({})["build"], manifest.build_id_nowait())

    def test_worker_start_warms_the_build(self):
        from personalbb_worker import surprise
        mods = [getattr(app, n) for n in ("newsfeed", "alerts", "aircraft", "ivhist", "debentures", "salt", "backup",
                                          "cachegc")] + [surprise]
        patches = [mock.patch.object(m, "start_poller") for m in mods] + [mock.patch.object(app, "_warm_universe")]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        # threading.Thread is patched too: the pollers not named above (bi-poller, newspages, nse-boot, aiwatch, hermes…)
        # must not really start here — a live bi-poller thread kept running for the rest of the suite and, every
        # minute, opened whatever database file a later test had put in store._DB_PATH (test_schema_compat's).
        with mock.patch.object(manifest, "warm") as warm, mock.patch.object(threading, "Thread"):
            app._start_pollers()
        warm.assert_called_once_with()

    def test_warm_computes_in_the_background_once(self):
        with mock.patch.dict(manifest._cache, {}, clear=True), mock.patch.dict(manifest._warm, {"started": False}), \
                mock.patch.object(manifest, "compute_build", return_value={"id": "warm-id"}) as cb:
            manifest.warm()
            manifest.warm()
            for _ in range(200):
                if "build" in manifest._cache and any(k[0] == "code" for k in manifest._cache if isinstance(k, tuple)):
                    break
                threading.Event().wait(0.02)
            self.assertEqual(manifest.build_id_nowait(), "warm-id")
            self.assertEqual(cb.call_count, 1)

    @unittest.skipUnless(git_available(), "git not on the PATH")
    def test_git_status_outside_a_repository_is_unknown_not_clean(self):
        dirty, why, n = manifest.git_status(Path(tempfile.mkdtemp(dir=_isolation.TMP)))
        self.assertIsNone(dirty)
        self.assertTrue(why)

    @unittest.skipUnless(git_available() and (manifest.REPO_ROOT / ".git").exists(), "not a git checkout")
    def test_this_checkout(self):
        """The real repository (read-only git commands): commit = rev-parse HEAD, dirty = status --porcelain."""
        b = manifest.build_info(refresh=True)
        head = subprocess.run(["git", "-C", str(manifest.REPO_ROOT), "rev-parse", "HEAD"], capture_output=True,
                              text=True, timeout=30).stdout.strip()
        porcelain = subprocess.run(["git", "-C", str(manifest.REPO_ROOT), "status", "--porcelain", "--",
                                    *manifest.SHIPPED_PATHS], capture_output=True, text=True, timeout=30).stdout.strip()
        self.assertEqual((b["source"], b["commit"]), ("git", head))
        self.assertEqual(b["dirty"], bool(porcelain))
        self.assertEqual(b["id"], head[:12] + ("-dirty" if porcelain else ""))
        self.assertEqual(snapshots.build_id(), b["id"])

    @unittest.skipUnless(git_available() and (manifest.REPO_ROOT / ".git").exists(), "not a git checkout")
    def test_dirty_is_scoped_to_the_shipped_paths(self):
        """git status runs read-only (--no-optional-locks) and only over the shipped paths, so untracked noise
        elsewhere (a stray cache folder at the repo root) cannot make the build dirty."""
        calls = []
        real = subprocess.run

        def spy(cmd, *a, **kw):
            calls.append(cmd)
            return real(cmd, *a, **kw)
        with mock.patch.object(manifest.subprocess, "run", side_effect=spy):
            manifest.git_status(manifest.REPO_ROOT)
        self.assertIn("--no-optional-locks", calls[0])
        self.assertEqual(calls[0][-len(manifest.SHIPPED_PATHS):], list(manifest.SHIPPED_PATHS))

    def test_code_fingerprint_is_stable_and_scoped(self):
        a = manifest.code_sha256()
        self.assertRegex(a, r"^[0-9a-f]{64}$")
        self.assertEqual(manifest.code_sha256(), a)
        # the Python version and the native extension are part of it (fix round, item 6)
        with mock.patch.dict(manifest._cache, {}, clear=True), mock.patch.object(manifest, "python_tag",
                                                                                  return_value="CPython-0.0.0"):
            self.assertNotEqual(manifest.code_sha256(), a)
        t0 = Tree(self).root
        (t0 / "_pbbnative.cp313-win_amd64.pyd").write_bytes(b"one")
        n1 = manifest._native_digest(t0)
        (t0 / "_pbbnative.cp313-win_amd64.pyd").write_bytes(b"two")
        (t0 / "_pbbnative.cp313-win_amd64.pyd.old-1").write_bytes(b"ignored")
        self.assertNotEqual(manifest._native_digest(t0), n1)
        self.assertNotEqual(manifest.code_sha256(("lean",), ("lean/strategies",)), a)
        t = Tree(self).root
        (t / "a.py").write_bytes(b"x = 1\r\n")
        crlf = manifest._hash_tree(t)
        (t / "a.py").write_bytes(b"x = 1\n")
        self.assertEqual(manifest._hash_tree(t), crlf)  # CRLF vs LF checkouts give the same hash
        (t / "a.py").write_bytes(b"x = 2\n")
        self.assertNotEqual(manifest._hash_tree(t), crlf)


def prices_payload(close=10.0, ingested="2026-11-10T12:00:00Z") -> dict:
    bars = [{"date": ago(29 - i), "open": close, "high": close * 1.01, "low": close * 0.99, "close": close + i * 0.1,
             "adj_close": close + i * 0.1, "volume": 1000, "source": "brapi", "ingested_at": ingested} for i in range(30)]
    return {"security": {"ticker": "PETR4", "name": "Petrobras", "currency": "BRL"}, "bars": bars, "sources": ["brapi"],
            "dividends": [{"ex_date": ago(10), "rate": 0.5, "label": "DIVIDENDO"}], "dividends_status": "fetched",
            "errors": [], "ingested_at": ingested}


class ManifestCoreTest(unittest.TestCase):
    def test_fingerprint_is_what_recomputing_needs(self):
        a = manifest.execution("x", module="m", params={"b": 1, "a": [1, 2]}, inputs=[{"name": "s", "sha256": "1"}],
                               result={"v": 1.5, "computed_at": "t1"})
        b = manifest.execution("x", module="m", params={"a": [1, 2], "b": 1}, inputs=[{"name": "s", "sha256": "1"}],
                               result={"v": 1.5, "computed_at": "t2"})
        self.assertEqual(a["fingerprint"], b["fingerprint"])
        self.assertEqual(a["result_sha256"], b["result_sha256"])  # computed_at is volatile
        self.assertTrue(manifest.verify(a)["ok"])
        with mock.patch.object(manifest, "provenance", return_value={"id": "other-build"}):
            c = manifest.execution("x", module="m", params={"a": [1, 2], "b": 1}, inputs=[{"name": "s", "sha256": "1"}])
        self.assertEqual(c["fingerprint"], a["fingerprint"])  # the build is provenance, not part of the recipe
        for key, value in (("params", {"b": 2}), ("inputs", [{"name": "s", "sha256": "2"}]), ("seed", 7)):
            t = copy.deepcopy(a)
            t[key] = value
            self.assertFalse(manifest.verify(t)["ok"], key)
        self.assertFalse(manifest.verify({"x": 1})["ok"])
        self.assertEqual(manifest.digest({"a": float("nan")}), manifest.digest({"a": None}))

    def test_prices_manifest_follows_the_data_not_the_fetch_time(self):
        p1 = strict("/api/prices/PETR4", prices_payload())
        p2 = strict("/api/prices/PETR4", prices_payload(ingested="2026-11-10T15:00:00Z"))
        m1, m2 = manifest.for_response("/api/prices/PETR4?years=5&_=123", p1), manifest.for_response("/api/prices/PETR4?years=5", p2)
        self.assertEqual((m1["flow"], m1["contract"], m1["engine"]["module"]), ("prices", "prices.v1", "app.h_prices"))
        self.assertEqual(m1["params"], {"path": "/api/prices/PETR4", "query": {"years": "5"}})
        bars = next(i for i in m1["inputs"] if i["name"] == "bars")
        self.assertEqual((bars["rows"], bars["first"], bars["last"]), (30, ago(29), ago(0)))
        self.assertEqual(m1["fingerprint"], m2["fingerprint"])
        self.assertEqual(m1["result_sha256"], m2["result_sha256"])
        self.assertEqual(m1["coverage"]["asof"], ago(0))
        changed = prices_payload()
        changed["bars"][5]["close"] += 0.01
        m3 = manifest.for_response("/api/prices/PETR4?years=5", strict("/api/prices/PETR4", changed))
        self.assertNotEqual(m3["fingerprint"], m1["fingerprint"])
        self.assertIsNone(manifest.for_response("/api/div/PETR4", {"a": 1}))
        self.assertEqual(manifest.attach("/api/div/PETR4", {"a": 1}), {"a": 1})

    def test_total_return_and_tra(self):
        from personalbb_worker import totalreturn
        n = 600
        rec = {"ticker": "PETR4", "dates": [ago(n - 1 - i) for i in range(n)], "closes": [10 + i * 0.01 for i in range(n)],
               "divs": {500: 0.3}, "splits": {}, "sources": ["brapi"], "notes": [], "name": "PETR4", "kind": "br",
               "basis": "teste", "currency": "BRL", "errors": [], "ingested_at": "2026-11-10T12:00:00Z",
               "dividends_status": "fetched"}

        def tr(r, today=TODAY):
            with mock.patch.object(totalreturn, "record", return_value=copy.deepcopy(r)), \
                    mock.patch.object(totalreturn, "date", fixed_date(today)):
                out = totalreturn.h_tr({"period": "1Y"}, "PETR4")
            return manifest.for_response("/api/tr/PETR4?period=1Y", strict("/api/tr/PETR4", out))
        m = tr(rec)
        self.assertEqual((m["flow"], m["params"]["clock"], m["params"]["resolved"]), ("total_return", TODAY.isoformat(),
                                                                                       {"period": "1Y"}))
        self.assertEqual(tr(rec)["fingerprint"], m["fingerprint"])
        old = copy.deepcopy(rec)
        old["closes"][10] *= 1.05  # corrected history before the 1Y window: it moves the 3Y/5Y periods, not dates/pr
        m_old = tr(old)
        self.assertNotEqual(m_old["fingerprint"], m["fingerprint"])
        self.assertNotEqual(m_old["result_sha256"], m["result_sha256"])
        moved = tr(rec, TODAY + timedelta(days=40))  # the same record read on another day
        self.assertNotEqual(moved["fingerprint"], m["fingerprint"])
        rec2 = copy.deepcopy(rec)
        rec2["divs"] = {500: 0.31}  # a corrected proceed
        self.assertNotEqual(tr(rec2)["fingerprint"], m["fingerprint"])
        with mock.patch.object(totalreturn, "record", side_effect=lambda t: copy.deepcopy({**rec, "ticker": t})):
            out = strict("/api/tra", totalreturn.h_tra({"tickers": "PETR4,VALE3", "period": "1Y"}))
        mt = manifest.for_response("/api/tra?tickers=PETR4,VALE3&period=1Y", out)
        self.assertEqual([i["name"] for i in mt["inputs"]][-2:], ["PETR4", "VALE3"])

    def test_calc_inputs_are_hashed(self):
        series = {"SGS:432": {"id": "SGS:432", "label": "Selic", "unit": "% a.a.", "freq": "D", "source": "BCB SGS",
                              "ingested_at": "2026-11-10T12:00:00Z", "stale": False, "error": None,
                              "obs": [{"date": ago(400 - i), "value": 10.5} for i in range(400)]}}

        def run():
            with mock.patch.object(app, "_series", side_effect=lambda sid, years: copy.deepcopy(series[sid])):
                out = strict("/api/calc", calc.h_calc({"expr": "SGS:432 * 2", "years": "1"}))
            return manifest.for_response("/api/calc?expr=SGS:432+*+2&years=1", out)
        m1, m2 = run(), run()
        inp = m1["inputs"][0]
        self.assertEqual((inp["name"], inp["rows"], inp["first"], inp["last"]), ("SGS:432", 400, ago(400), ago(1)))
        self.assertEqual((m1["fingerprint"], m1["result_sha256"]), (m2["fingerprint"], m2["result_sha256"]))
        series["SGS:432"]["obs"][10]["value"] = 10.75  # a revised observation outside the result window
        self.assertNotEqual(run()["fingerprint"], m1["fingerprint"])

    def test_result_hash_ignores_age_derived_fields(self):
        p = prices_payload()
        a = strict("/api/prices/PETR4", copy.deepcopy(p))
        b = copy.deepcopy(a)
        b["metadata"]["stale"], b["metadata"]["stale_reason"] = True, "último valor de 9 dias atrás"
        b["stale_reason"] = "brapi respondeu do cache"
        ma, mb = manifest.for_response("/api/prices/PETR4", a), manifest.for_response("/api/prices/PETR4", b)
        self.assertEqual((ma["result_sha256"], ma["fingerprint"]), (mb["result_sha256"], mb["fingerprint"]))
        b["bars"][3]["close"] += 0.5
        self.assertNotEqual(manifest.for_response("/api/prices/PETR4", b)["result_sha256"], ma["result_sha256"])
        # the documented rule: an array already hashed as an input enters the result hash as {"sha256": …}
        sha = {i["name"]: i["sha256"] for i in ma["inputs"]}
        expected = manifest.digest(manifest.strip_volatile(
            {**a, "bars": {"sha256": sha["bars"]}, "dividends": {"sha256": sha["dividends"]}}, manifest.RESULT_EXCLUDED))
        self.assertEqual(ma["result_sha256"], expected)

    def test_contracts_declare_the_manifest_envelope(self):
        from personalbb_worker.contracts import core
        m = manifest.for_response("/api/prices/PETR4", strict("/api/prices/PETR4", prices_payload()))
        out = strict("/api/prices/PETR4", {**prices_payload(), "manifest": m})  # a full manifest validates
        self.assertEqual(out["manifest"]["fingerprint"], m["fingerprint"])
        rec = manifest.recipe("x", "y", inputs=[{"name": "a", "sha256": "0"}], clock=TODAY)
        strict("/api/prices/PETR4", {**prices_payload(), "manifest": rec})  # and so does a handler's recipe
        with self.assertRaises(contracts.ContractViolation):
            strict("/api/prices/PETR4", {**prices_payload(), "manifest": {"schema": "other/1"}})
        self.assertIn("manifest", core.MANIFEST.name and contracts.by_tag("risk.v1").body.fields)
        self.assertIn("ExecutionManifestV1", contracts.typescript())

    def test_dcf_and_wacc_record_the_point_in_time_inputs(self):
        q = {"a": json.dumps({"asof": W.ASOF})}
        d1 = strict("/api/dcf/TOY/calc", W.run_us(q, after=True))
        d2 = strict("/api/dcf/TOY/calc", W.run_us(q, after=True))
        m1 = manifest.for_response("/api/dcf/TOY/calc?a=" + q["a"], d1)
        m2 = manifest.for_response("/api/dcf/TOY/calc?a=" + q["a"], d2)
        self.assertEqual((m1["flow"], m1["contract"]), ("dcf", "dcf.v1"))
        self.assertEqual(m1["fingerprint"], m2["fingerprint"])
        self.assertEqual(m1["result_sha256"], m2["result_sha256"])
        self.assertEqual(m1["coverage"]["point_in_time"]["asof"], W.ASOF)
        comps = next(i for i in m1["inputs"] if i["name"] == "pit.components")["items"]
        self.assertTrue(comps and all("basis" in c for c in comps if isinstance(c, dict) and "date" in c))
        w = strict("/api/wacc/TOY3", wacc.wacc("TOY3", {}, copy.deepcopy(W.HIST), asof=W.ASOF))
        mw = manifest.for_response(f"/api/wacc/TOY3?asof={W.ASOF}", w)
        names = [c["name"] for c in mw["inputs"][0]["items"]]
        self.assertIn("rf", names)
        bad = copy.deepcopy(w)
        bad["inputs"]["rf"]["value"] = (bad["inputs"]["rf"]["value"] or 0) + 0.001
        self.assertNotEqual(manifest.for_response(f"/api/wacc/TOY3?asof={W.ASOF}", bad)["fingerprint"], mw["fingerprint"])


def risk_payload() -> dict:
    return {"value": 10_000.0, "value_modelled": 9_000.0, "coverage": 0.9, "since": ago(365), "until": ago(1),
            "metrics": {"var_hist": 0.02, "beta": None},
            "positions": [{"ticker": "PETR4", "currency": "BRL", "qty": 100.0, "price": 35.0, "price_date": ago(1),
                           "mv": 3500.0, "weight": 0.35, "modelled": True}],
            "unpriced": [], "short_history": [], "excluded": [], "errors": {}, "fx_note": "USD convertido pela PTAX",
            "as_of": TODAY.isoformat(), "window": "1Y"}


class PortfolioTest(unittest.TestCase):
    def setUp(self):
        self._clear()
        self.addCleanup(self._clear)

    def _clear(self):
        conn = store.db()
        conn.execute("DELETE FROM ledger_txn")
        conn.commit()

    def test_ledger_revision_is_an_input(self):
        ledger.add({"kind": "DEPOSIT", "trade_date": ago(40), "amount": 10_000})
        r = strict("/api/risk", risk_payload())
        m1 = manifest.for_response("/api/risk?window=1Y", r)
        rev = m1["inputs"][0]
        self.assertEqual((rev["name"], rev["rows"]), ("ledger_txn", 1))
        self.assertEqual(manifest.for_response("/api/risk?window=1Y", r)["fingerprint"], m1["fingerprint"])
        ledger.add({"kind": "BUY", "trade_date": ago(30), "ticker": "PETR4", "qty": 100, "price": 30})
        m2 = manifest.for_response("/api/risk?window=1Y", r)
        self.assertEqual(m2["inputs"][0]["rows"], 2)
        self.assertNotEqual(m2["fingerprint"], m1["fingerprint"])  # a new entry changes what PERF/RISK compute from
        # LEDGER reads PTAX per proceed / flow without hashing it: said, not hidden
        led = manifest.for_response("/api/ledger", {"contract": "ledger.v1", "positions": []})
        self.assertFalse(led["complete"])
        self.assertTrue(led["not_fingerprinted"])


def fixed_date(today: date):
    class _Date(date):
        @classmethod
        def today(cls):
            return cls(today.year, today.month, today.day)
    return _Date


def risk_world(seed=3, ptax=5.0):
    from test_risk import _bdays, _closes
    dates = _bdays(TODAY - timedelta(days=500), 330)
    rng = random.Random(seed)
    rb = [rng.gauss(0, 0.01) for _ in dates[1:]]
    series = {"^BVSP": _closes(dates, rb, 100_000.0), "AAAA3": _closes(dates, rb, 10.0),
              "SPY.US": _closes(dates, [rng.gauss(0, 0.01) for _ in dates[1:]], 400.0)}
    pos = {"positions": [{"ticker": "AAAA3", "qty": 100, "currency": "BRL"}, {"ticker": "SPY.US", "qty": 2, "currency": "USD"}]}
    return dates, series, pos, {"obs": [{"date": d, "value": ptax} for d in dates]}


class RiskPerfHandlerTest(unittest.TestCase):
    """B1: RISK and PERF hash the series they read and pin the day they took as today."""

    def run_risk(self, series, pos, ptax, today=TODAY, q=None):
        from personalbb_worker import fx, risk, stats, stats_api
        with mock.patch.object(ledger, "positions", return_value=pos), \
                mock.patch.object(stats_api, "closes", side_effect=lambda t: (copy.deepcopy(series[t]), "test")), \
                mock.patch.object(fx, "series", return_value=ptax), \
                mock.patch.object(risk, "date", fixed_date(today)), mock.patch.object(stats, "date", fixed_date(today)):
            out = strict("/api/risk", risk.h_risk(dict(q or {"window": "1Y"})))
        return out, manifest.for_response("/api/risk?window=1Y", out)

    def test_risk(self):
        dates, series, pos, ptax = risk_world()
        out, m = self.run_risk(series, pos, ptax)
        names = [i["name"] for i in m["inputs"]]
        for n in ("holdings", "AAAA3", "SPY.US", "bench:^BVSP", "garch:AAAA3"):
            self.assertIn(n, names)
        self.assertEqual((m["params"]["clock"], m["params"]["resolved"]["window"]), (TODAY.isoformat(), "1Y"))
        self.assertTrue(m["complete"], m["not_fingerprinted"])
        _, again = self.run_risk(series, pos, ptax)
        self.assertEqual((again["fingerprint"], again["result_sha256"]), (m["fingerprint"], m["result_sha256"]))
        # corrected history, another PTAX, a moved clock: each changes the fingerprint (and here the result too)
        fixed = copy.deepcopy(series)
        fixed["AAAA3"][dates[-50]] *= 1.03
        for label, (s2, p2, t2) in {"history": (fixed, ptax, TODAY), "ptax": (series, risk_world(ptax=5.2)[3], TODAY),
                                    "clock": (series, ptax, TODAY + timedelta(days=60))}.items():
            with self.subTest(label):
                _, m2 = self.run_risk(s2, pos, p2, t2)
                self.assertNotEqual(m2["fingerprint"], m["fingerprint"])
                self.assertNotEqual(m2["result_sha256"], m["result_sha256"])

    def test_perf(self):
        from personalbb_worker import performance, stats_api, totalreturn
        from personalbb_worker.sources import bcb
        conn = store.db()
        conn.execute("DELETE FROM ledger_txn")
        conn.commit()
        self.addCleanup(lambda: (store.db().execute("DELETE FROM ledger_txn"), store.db().commit()))
        ledger.add({"kind": "BUY", "trade_date": ago(60), "ticker": "PETR4", "qty": 100, "price": 30})
        days = performance.business_days(TODAY - timedelta(days=90), TODAY)
        rec = {"dates": [d.isoformat() for d in days], "closes": [30.0 + i * 0.1 for i in range(len(days))]}
        cdi = {"obs": [{"date": d.isoformat(), "value": 0.04} for d in days]}

        def run(r, today=TODAY):
            with mock.patch.object(totalreturn, "record", return_value=copy.deepcopy(r)), \
                    mock.patch.object(bcb, "series", return_value=cdi), \
                    mock.patch.object(stats_api, "closes", side_effect=LookupError("sem ^BVSP")), \
                    mock.patch.object(stats_api, "label", return_value="Ibovespa"), \
                    mock.patch.object(performance, "date", fixed_date(today)), \
                    mock.patch.object(ledger, "_last_price", return_value=None):
                out = strict("/api/perf", performance.h_perf({"period": "ALL"}))
            return manifest.for_response("/api/perf?period=ALL", out)
        m = run(rec)
        self.assertIn("PETR4", [i["name"] for i in m["inputs"]])
        self.assertEqual(m["params"]["clock"], TODAY.isoformat())
        self.assertFalse(m["complete"])  # metrics.mwr reads last prices / PTAX it does not hash
        self.assertTrue(any("mwr" in x for x in m["not_fingerprinted"]))
        self.assertEqual(run(rec)["fingerprint"], m["fingerprint"])
        fixed = copy.deepcopy(rec)
        fixed["closes"][-5] *= 1.02  # a close while the position is held
        m2 = run(fixed)
        self.assertNotEqual(m2["fingerprint"], m["fingerprint"])
        self.assertNotEqual(m2["result_sha256"], m["result_sha256"])


class BtstTest(unittest.TestCase):
    QUERY = {"tickers": "AAA3,BBB3", "method": "EW", "period": "3Y", "bench": "CDI", "cost": "10", "rebal": "Q"}

    def world(self):
        from test_backtest import TODAY as T, _bdays, _series
        dates = _bdays(T - timedelta(days=4 * 365), 1000)
        rng = random.Random(8)
        data = {"AAA3": _series("AAA3", dates, [rng.gauss(0.0005, 0.012) for _ in dates[1:]]),
                "BBB3": _series("BBB3", dates[100:], [rng.gauss(0.0003, 0.015) for _ in dates[101:]])}
        return T, dates, data, {d: 0.0004 for d in dates}

    def run_btst(self, data, cdi, today=None, q=None, weights=None):
        from test_backtest import TODAY as T, _clock
        q = dict(q or self.QUERY)
        with _clock(today or T), mock.patch.object(quantdata, "load", return_value=(copy.deepcopy(data), {}, [])), \
                mock.patch.object(quantdata, "cdi_rates", return_value=dict(cdi)), \
                mock.patch.object(quantdata, "ledger_weights", return_value={"weights": weights or {}, "excluded": []}):
            out = B.h_btst(q)
        return out, manifest.attach("/api/btst?" + "&".join(f"{k}={v}" for k, v in q.items()), out)["manifest"]

    def test_same_input_same_metrics_and_manifest(self):
        T, dates, data, cdi = self.world()
        (r1, m1), (r2, m2) = self.run_btst(data, cdi), self.run_btst(data, cdi)
        self.assertEqual(manifest.strip_volatile(r1), manifest.strip_volatile(r2))
        self.assertEqual((m1["fingerprint"], m1["result_sha256"]), (m2["fingerprint"], m2["result_sha256"]))
        self.assertEqual((m1["flow"], m1["contract"], m1["complete"]), ("btst", None, True))
        self.assertEqual([i["name"] for i in m1["inputs"]], ["tickers", "AAA3", "BBB3", "CDI"])
        self.assertEqual((m1["params"]["clock"], m1["params"]["resolved"]["start"]),
                         (T.isoformat(), (T - timedelta(days=round(365.25 * 3))).isoformat()))
        self.assertTrue(manifest.verify(m1)["ok"])
        data2 = copy.deepcopy(data)
        data2["BBB3"]["tr"][500] *= 1.01  # a corrected price
        _, m3 = self.run_btst(data2, cdi)
        self.assertNotEqual(m3["fingerprint"], m1["fingerprint"])
        self.assertNotEqual(m3["result_sha256"], m1["result_sha256"])

    def test_moved_clock_never_shares_a_fingerprint_with_another_result(self):
        """The reviewer's case: start = today − period. Same fingerprint ⇒ same result_sha256, over several days."""
        T, dates, data, cdi = self.world()
        seen: dict[str, str] = {}
        for shift in (0, 0, 1, 7, 30, 90, 180):
            _, m = self.run_btst(data, cdi, today=T - timedelta(days=shift))
            self.assertEqual(seen.setdefault(m["fingerprint"], m["result_sha256"]), m["result_sha256"])
        self.assertEqual(len(seen), 6)

    def test_ledger_weights_are_hashed(self):
        T, dates, data, cdi = self.world()
        q = {"method": "CURRENT", "period": "3Y", "bench": "CDI", "rebal": "Q"}
        _, m1 = self.run_btst(data, cdi, q=q, weights={"AAA3": 0.5, "BBB3": 0.5})
        _, m2 = self.run_btst(data, cdi, q=q, weights={"AAA3": 0.7, "BBB3": 0.3})
        self.assertIn("ledger_weights", [i["name"] for i in m1["inputs"]])
        self.assertNotEqual(m1["fingerprint"], m2["fingerprint"])
        self.assertNotEqual(m1["result_sha256"], m2["result_sha256"])

    def test_a_manifest_bug_never_fails_btst(self):
        T, dates, data, cdi = self.world()
        with mock.patch.object(manifest, "recipe", side_effect=RuntimeError("boom")):
            out, m = self.run_btst(data, cdi)
        self.assertIn("metrics", out)
        self.assertFalse(m["complete"])
        self.assertTrue(any("boom" in x for x in m["not_fingerprinted"]))
        with mock.patch.object(manifest, "execution", side_effect=RuntimeError("boom")):
            m = manifest.attach("/api/btst", out)["manifest"]
        self.assertEqual((m["complete"], m["error"]), (False, "RuntimeError: boom"))


class HttpTest(unittest.TestCase):
    """The hook in app.Handler._run over loopback: a contracted answer carries its manifest."""

    def setUp(self):
        self.srv = app.Server(("127.0.0.1", 0), app.Handler, threads=2)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def get(self, path):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            c.request("GET", path, headers={"Host": f"127.0.0.1:{self.port}"})
            r = c.getresponse()
            return r.status, json.loads(r.read().decode("utf-8"))
        finally:
            c.close()

    def test_prices_answer_carries_a_verifiable_manifest(self):
        s1, b1 = self.get("/api/prices/DEMO3")
        s2, b2 = self.get("/api/prices/DEMO3")
        self.assertEqual((s1, s2), (200, 200))
        m1, m2 = b1["manifest"], b2["manifest"]
        self.assertEqual((m1["schema"], m1["flow"], m1["contract"]), (manifest.SCHEMA, "prices", "prices.v1"))
        self.assertTrue(manifest.verify(m1)["ok"])
        self.assertEqual((m1["fingerprint"], m1["result_sha256"]), (m2["fingerprint"], m2["result_sha256"]))
        self.assertEqual(m1["build"]["id"], manifest.build_id())
        self.assertIsInstance(m1["build"]["id"], str)


class SnapshotTest(unittest.TestCase):
    BODY = {"fn": "CHART", "security": "PETR4", "header": ["date", "close"], "rows": [[ago(1), 10.0], [ago(0), 10.5]],
            "status": {"source": "brapi", "ingested": "2026-11-10T12:00:00Z"}}

    def test_snapshot_carries_document_and_execution_fingerprints(self):
        m = manifest.for_response("/api/prices/PETR4", strict("/api/prices/PETR4", prices_payload()))
        saved = snapshots.save({**self.BODY, "manifest": m})
        one = snapshots.h_one({}, saved["id"])
        doc = one["document"]
        self.assertEqual(doc["execution"]["fingerprint"], m["fingerprint"])
        self.assertIsInstance(doc["build"], str)
        self.assertEqual(doc["build"], manifest.build_id())
        self.assertEqual(doc["build_info"]["id"], doc["build"])
        v = one["verify"]
        self.assertTrue(v["ok"])
        self.assertTrue(v["execution"]["ok"])
        raw = snapshots._row(saved["id"])["doc"].encode("utf-8")
        self.assertEqual(hashlib.sha256(raw).hexdigest(), saved["sha256"])  # the document hash is over the bytes
        self.assertNotEqual(saved["sha256"], m["fingerprint"])

    def test_several_manifests_are_stored_as_executions(self):
        """FIN BS-style: the exported table comes from two answers (BPA + BPP): both stored, each verified."""
        ma = manifest.for_response("/api/prices/PETR4?stmt=BPA", strict("/api/prices/PETR4", prices_payload()))
        mb = manifest.for_response("/api/prices/PETR4?stmt=BPP", strict("/api/prices/PETR4", prices_payload(close=11.0)))
        saved = snapshots.save({**self.BODY, "manifests": [ma, mb]})
        one = snapshots.h_one({}, saved["id"])
        doc = one["document"]
        self.assertNotIn("execution", doc)
        self.assertEqual([m["fingerprint"] for m in doc["executions"]], [ma["fingerprint"], mb["fingerprint"]])
        self.assertTrue(one["verify"]["ok"])
        self.assertEqual([v["ok"] for v in one["verify"]["executions"]], [True, True])
        # one manifest in the list is stored as `execution`
        single = snapshots.h_one({}, snapshots.save({**self.BODY, "manifests": [ma]})["id"])["document"]
        self.assertEqual((single["execution"]["fingerprint"], "executions" in single), (ma["fingerprint"], False))
        # an empty list: the minimal, incomplete manifest
        none = snapshots.h_one({}, snapshots.save({**self.BODY, "manifests": []})["id"])["document"]
        self.assertFalse(none["execution"]["complete"])
        # tampering: a bad manifest in the list is refused; a stored one edited afterwards fails its check
        bad = copy.deepcopy(mb)
        bad["inputs"][0]["sha256"] = "0" * 64
        with self.assertRaises(ValueError):
            snapshots.save({**self.BODY, "manifests": [ma, bad]})
        with self.assertRaises(ValueError):
            snapshots.save({**self.BODY, "manifests": {"x": ma}})
        with self.assertRaises(ValueError):
            snapshots.save({**self.BODY, "manifests": [ma] * (snapshots.MAX_MANIFESTS + 1)})
        row = snapshots._row(saved["id"])
        stored = json.loads(row["doc"])
        stored["executions"][1]["params"]["query"]["stmt"] = "DRE"
        edited = {**row, "doc": snapshots.canonical(stored).decode("utf-8")}
        v = snapshots.verify(edited)
        self.assertFalse(v["ok"])  # the bytes changed
        self.assertEqual([x["ok"] for x in v["executions"]], [True, False])

    def test_tampered_or_missing_manifest(self):
        m = manifest.for_response("/api/prices/PETR4", strict("/api/prices/PETR4", prices_payload()))
        bad = copy.deepcopy(m)
        bad["inputs"][0]["sha256"] = "0" * 64
        with self.assertRaises(ValueError):
            snapshots.save({**self.BODY, "manifest": bad})
        with self.assertRaises(ValueError):
            snapshots.save({**self.BODY, "manifest": "x"})
        nan = copy.deepcopy(m)
        nan["coverage"]["x"] = float("nan")
        with self.assertRaises(ValueError) as cm:  # a clear 400, not a JSON encoder message
            snapshots.save({**self.BODY, "manifest": nan})
        self.assertIn("NaN", str(cm.exception))
        saved = snapshots.save(dict(self.BODY))
        one = snapshots.h_one({}, saved["id"])
        ex = one["document"]["execution"]
        self.assertFalse(ex["complete"])
        self.assertEqual(ex["coverage"]["rows"], 2)
        self.assertTrue(one["verify"]["ok"] and one["verify"]["execution"]["ok"])
        # a stored document edited afterwards fails the byte check
        conn = store.db()
        conn.execute("UPDATE snapshot SET doc = replace(doc, '10.5', '10.6') WHERE id=?", (saved["id"],))
        conn.commit()
        self.assertFalse(snapshots.h_verify({}, saved["id"])["ok"])


class ReadOnlyTest(unittest.TestCase):
    """C11: a worker that opened the database read-only still computes manifests (no write needed)."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(dir=_isolation.TMP))
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.path = self.dir / "personalbb.sqlite"
        with contextlib.closing(sqlite3.connect(self.path)) as c:
            c.executescript(store.SCHEMA)
            c.execute("INSERT INTO ledger_txn(trade_date, account, kind, amount, created_at) "
                      "VALUES ('2026-01-05', 'main', 'DEPOSIT', 1000, '2026-01-05T00:00:00Z')")
            c.execute(f"PRAGMA user_version = {len(store.MIGRATIONS) + 1}")  # a newer worker wrote it
            c.commit()
        store.close()
        for patch in (mock.patch.object(net, "_side_writers", []), mock.patch.object(store, "_DB_PATH", self.path)):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(self.restart)
        self.restart()
        out = io.StringIO()
        redirect = contextlib.redirect_stdout(out)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)

    def restart(self):
        store.close()
        store._initialized.discard(str(self.path))
        store._compat.pop(str(self.path), None)

    def test_manifest_without_writing(self):
        before = self.path.read_bytes()
        self.assertFalse(store.writable())
        m = manifest.for_response("/api/risk", strict("/api/risk", risk_payload()))
        self.assertEqual((m["inputs"][0]["name"], m["inputs"][0]["rows"]), ("ledger_txn", 1))
        self.assertTrue(manifest.verify(m)["ok"])
        self.assertIsInstance(manifest.build_id(), str)
        with self.assertRaises(store.SchemaReadOnly):
            store.kv_set("x", "y")
        store.close()
        self.assertEqual(self.path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
