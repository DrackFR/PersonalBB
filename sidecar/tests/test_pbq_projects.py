import _isolation  # noqa: F401  (must come first: pins state/data dirs to a temp folder)

import json
import os
import shutil
import stat
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from personalbb_worker import config, pbq_projects as pp
from personalbb_worker.docviewer import Raw

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def nb(kernel="pbquant", outputs=None):
    cell = {"cell_type": "code", "execution_count": None, "id": "c1", "metadata": {}, "outputs": outputs or [],
            "source": ["1+1"]}
    return {"cells": [cell], "metadata": {"kernelspec": {"name": kernel, "display_name": "x", "language": "python"}},
            "nbformat": 4, "nbformat_minor": 5}


def example(eid="ex-one", **kw):
    e = {"id": eid, "title": ["Ação um", "Stock one"], "asset_class": "equity", "workflow": None,
         "summary": ["s", "s"], "description": ["d", "d"], "results": [["r", "r"]], "features": [["f", "f"]],
         "notebook": "main.ipynb", "preview": "preview.png", "level": "beginner"}
    e.update(kw)
    return e


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(dir=_isolation.TMP))
        self.state = self.tmp / "state"
        self.state.mkdir()
        p = mock.patch.object(config, "STATE_DIR", self.state)
        p.start()
        self.addCleanup(p.stop)
        # a private examples catalogue
        self.ex = self.tmp / "examples"
        self.write_catalog([example()])
        p2 = mock.patch.object(pp, "EXAMPLES_DIR", self.ex)
        p2.start()
        self.addCleanup(p2.stop)
        pp._cat_cache.clear()
        self.addCleanup(pp._cat_cache.clear)
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def write_catalog(self, examples, notebooks=None):
        self.ex.mkdir(exist_ok=True)
        for e in examples:
            d = self.ex / e["id"]
            d.mkdir(exist_ok=True)
            if isinstance(e.get("notebook"), str) and "/" not in e["notebook"]:
                (d / e["notebook"]).write_text(json.dumps((notebooks or {}).get(e["id"], nb())), encoding="utf-8")
            if isinstance(e.get("preview"), str) and "/" not in e["preview"]:
                (d / e["preview"]).write_bytes(PNG)
            (d / "data.csv").write_text("a,b\n1,2\n", encoding="utf-8")
        (self.ex / "catalog.json").write_text(json.dumps({"examples": examples}), encoding="utf-8")
        pp._cat_cache.clear()

    def new(self, name="Alpha"):
        return pp.h_new({"name": name})["project"]

    def pdir(self, pid):
        return pp.projects_dir() / pid

    def names(self):
        return [p["id"] for p in pp.h_projects({})["projects"]]


class TestIds(unittest.TestCase):
    def test_valid(self):
        for ok in ("a", "Alpha 1", "x_y-z.(2)", "A" * 80, "Exemplo - Teste (3)", "CONSOLE", "com10", "nul1"):
            self.assertEqual(pp.check_id(ok), ok)

    def test_invalid(self):
        bad = ["", " a", "-a", ".a", "a.", "a ", "A" * 81, "a/b", "a\\b", "..", "a:b", "a*", "C:", "a\nb",
               "CON", "con", "Nul", "COM1", "lpt9", "CON.txt", "aux .x", "conin$", None, 5, ["a"], "é"]
        for b in bad:
            with self.assertRaises(ValueError, msg=repr(b)):
                pp.check_id(b)


class TestProjects(Base):
    def test_new_lists_and_kernel(self):
        p = self.new("Alpha")
        self.assertEqual(p["id"], "Alpha")
        self.assertEqual(p["name"], "Alpha")
        self.assertEqual(p["main"], "Alpha.ipynb")
        self.assertEqual(p["files"], 1)
        self.assertGreater(p["bytes"], 0)
        self.assertIsNone(p["origin"])
        self.assertIsNone(p["published"])
        self.assertFalse(p["received"])
        self.assertEqual(p["snapshots"], 0)
        doc = json.loads((self.pdir("Alpha") / "Alpha.ipynb").read_text(encoding="utf-8"))
        self.assertEqual(doc["nbformat"], 4)
        self.assertEqual(doc["metadata"]["kernelspec"],
                         {"name": "pbquant", "display_name": "PBQuant Python 3", "language": "python"})
        out = pp.h_projects({})
        self.assertEqual(out["dir"], str(pp.projects_dir()))
        self.assertEqual([x["id"] for x in out["projects"]], ["Alpha"])
        self.assertTrue(str(pp.root()).startswith(str(self.state)))

    def test_new_collision_case_insensitive(self):
        self.new("Alpha")
        with self.assertRaises(pp.Conflict) as cm:
            self.new("ALPHA")
        self.assertEqual(cm.exception.status, 409)
        self.assertTrue(cm.exception.payload["conflict"])

    def test_new_bad_names(self):
        for bad in ("../x", "..", "a/../../b", "C:\\x", "\\\\srv\\x", "CON", "a.", "/abs"):
            with self.assertRaises(ValueError, msg=bad):
                pp.h_new({"name": bad})
        self.assertEqual(os.listdir(pp.projects_dir()) if pp.projects_dir().exists() else [], [])

    def test_body_must_be_object(self):
        with self.assertRaises(ValueError):
            pp.h_new(["x"])

    def test_main_and_modified(self):
        self.new("A")
        d = self.pdir("A")
        (d / "A.ipynb").unlink()
        self.assertIsNone(pp.h_projects({})["projects"][0]["main"])
        (d / "sub").mkdir()
        (d / "sub" / "a.ipynb").write_text("{}", encoding="utf-8")
        (d / "z.ipynb").write_text("{}", encoding="utf-8")
        (d / "b.ipynb").write_text("{}", encoding="utf-8")
        p = pp.h_projects({})["projects"][0]
        self.assertEqual(p["main"], "b.ipynb")  # top level first, then by name
        os.utime(d / "z.ipynb", (2_000_000_000, 2_000_000_000))
        self.assertEqual(pp.h_projects({})["projects"][0]["modified"], 2_000_000_000)

    def test_checkpoints_not_counted(self):
        self.new("A")
        ck = self.pdir("A") / ".ipynb_checkpoints"
        ck.mkdir()
        (ck / "A-checkpoint.ipynb").write_text("{}" * 1000, encoding="utf-8")
        self.assertEqual(pp.h_projects({})["projects"][0]["files"], 1)

    def test_folder_without_meta_and_meta_without_folder(self):
        self.new("A")
        (pp.projects_dir() / "Hand made").mkdir()
        (pp.projects_dir() / "Hand made" / "n.ipynb").write_text("{}", encoding="utf-8")
        (pp.projects_dir() / "bad.").mkdir() if os.name != "nt" else None
        meta = json.loads((pp.meta_dir() / "projects.json").read_text(encoding="utf-8"))
        meta["Ghost"] = {"created": 1}
        (pp.meta_dir() / "projects.json").write_text(json.dumps(meta), encoding="utf-8")
        self.assertEqual(sorted(self.names()), ["A", "Hand made"])
        meta = json.loads((pp.meta_dir() / "projects.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(meta), ["A", "Hand made"])
        self.assertEqual(pp.h_projects({})["projects"][1]["main"], "n.ipynb")

    def test_corrupt_projects_json(self):
        self.new("A")
        pp.h_snapshot({"id": "A"})
        (pp.meta_dir() / "projects.json").write_text("{not json", encoding="utf-8")
        out = pp.h_projects({})
        self.assertEqual([p["id"] for p in out["projects"]], ["A"])
        self.assertEqual(out["projects"][0]["snapshots"], 1)
        kept = [p.name for p in pp.meta_dir().iterdir() if p.name.startswith("projects.json.corrupt-")]
        self.assertEqual(len(kept), 1)  # kept aside, not deleted
        json.loads((pp.meta_dir() / "projects.json").read_text(encoding="utf-8"))
        # wrong shape and corrupt apps.json / index.json too
        (pp.meta_dir() / "projects.json").write_text("[1,2]", encoding="utf-8")
        (pp.meta_dir() / "apps.json").write_text("{{", encoding="utf-8")
        (pp.meta_dir() / "snapshots" / "A" / "index.json").write_text("nope", encoding="utf-8")
        out = pp.h_projects({})
        self.assertEqual(out["projects"][0]["snapshots"], 1)
        self.assertEqual(pp.h_apps({}), {"apps": []})

    def test_rebuild_restores_published_from_apps(self):
        self.new("A")
        app = pp.h_publish({"project": "A"})["app"]
        (pp.meta_dir() / "projects.json").unlink()
        self.assertEqual(pp.h_projects({})["projects"][0]["published"]["app_id"], app["id"])

    def test_rename(self):
        self.new("A")
        pp.h_snapshot({"id": "A", "label": "one"})
        pp.h_publish({"project": "A"})
        p = pp.h_rename({"id": "A", "name": "B"})["project"]
        self.assertEqual(p["id"], "B")
        self.assertEqual(p["snapshots"], 1)  # snapshots follow
        self.assertIsNotNone(p["published"])
        self.assertEqual(self.names(), ["B"])
        self.assertEqual(pp.h_apps({})["apps"][0]["project"], "B")
        self.assertFalse((pp.meta_dir() / "snapshots" / "A").exists())

    def test_rename_case_only(self):
        self.new("abc")
        pp.h_snapshot({"id": "abc"})
        p = pp.h_rename({"id": "abc", "name": "ABC"})["project"]
        self.assertEqual(p["id"], "ABC")
        self.assertEqual(p["snapshots"], 1)
        self.assertEqual(self.names(), ["ABC"])

    def test_rename_collisions(self):
        self.new("A")
        self.new("B")
        before = sorted(os.listdir(pp.projects_dir()))
        for target in ("B", "b"):
            with self.assertRaises(pp.Conflict):
                pp.h_rename({"id": "A", "name": target})
        for bad in ("..", "../A2", "x/y", "CON", "A."):
            with self.assertRaises(ValueError):
                pp.h_rename({"id": "A", "name": bad})
        self.assertEqual(sorted(os.listdir(pp.projects_dir())), before)

    def test_missing_and_traversal_ids(self):
        self.new("A")
        for pid in ("Nope", "a"):  # exact id only: "a" is not "A"
            with self.assertRaises(LookupError):
                pp.h_rename({"id": pid, "name": "Z"})
        for pid in ("..", "../A", "A/..", "", None, ".", "..\\..", "C:\\Windows", "/etc"):
            for call in (lambda: pp.h_rename({"id": pid, "name": "Z"}),
                         lambda: pp.h_duplicate({"id": pid}),
                         lambda: pp.h_delete({"id": pid, "confirm": True}),
                         lambda: pp.h_snapshot({"id": pid}),
                         lambda: pp.h_snapshots({"id": pid}),
                         lambda: pp.h_export({"id": pid}),
                         lambda: pp.h_accept({"id": pid}),
                         lambda: pp.h_publish({"project": pid})):
                with self.assertRaises((ValueError, LookupError), msg=repr(pid)):
                    call()
        self.assertTrue(self.pdir("A").is_dir())

    def test_duplicate(self):
        self.new("A")
        (self.pdir("A") / "__pycache__").mkdir()
        (self.pdir("A") / "__pycache__" / "x.pyc").write_bytes(b"x")
        d1 = pp.h_duplicate({"id": "A"})["project"]
        d2 = pp.h_duplicate({"id": "A"})["project"]
        self.assertEqual((d1["id"], d2["id"]), ("A (2)", "A (3)"))
        self.assertFalse((self.pdir("A (2)") / "__pycache__").exists())
        self.assertEqual(d1["main"], "A.ipynb")
        with self.assertRaises(pp.Conflict):
            pp.h_duplicate({"id": "A", "name": "a (2)"})
        d3 = pp.h_duplicate({"id": "A", "name": "Copy"})["project"]
        self.assertEqual(d3["id"], "Copy")
        self.assertEqual(d3["snapshots"], 0)

    def test_delete_moves_to_trash(self):
        self.new("A")
        pp.h_snapshot({"id": "A"})
        with self.assertRaises(ValueError):
            pp.h_delete({"id": "A"})
        with self.assertRaises(ValueError):
            pp.h_delete({"id": "A", "confirm": "yes"})
        out = pp.h_delete({"id": "A", "confirm": True})
        self.assertEqual(out["deleted"], "A")
        trash = Path(out["trash"])
        self.assertTrue((trash / "A.ipynb").is_file())
        self.assertTrue(trash.parent == pp.meta_dir() / "trash")
        self.assertTrue(Path(str(trash) + ".snapshots").is_dir())
        self.assertEqual(self.names(), [])
        # a new project with the same name starts without the old snapshots
        self.assertEqual(self.new("A")["snapshots"], 0)

    def test_snapshot_revert_round_trip(self):
        self.new("A")
        d = self.pdir("A")
        (d / "data").mkdir()
        (d / "data" / "x.csv").write_text("1\n", encoding="utf-8")
        (d / "empty").mkdir()
        original = {p.relative_to(d).as_posix(): p.read_bytes() for p in d.rglob("*") if p.is_file()}
        snap = pp.h_snapshot({"id": "A", "label": "v1"})["snapshot"]
        self.assertRegex(snap["id"], pp.SNAPSHOT_ID_RE)
        self.assertEqual(snap["label"], "v1")
        self.assertGreater(snap["bytes"], 0)
        (d / "data" / "x.csv").write_text("changed\n", encoding="utf-8")
        (d / "new.txt").write_text("new", encoding="utf-8")
        with self.assertRaises(ValueError):
            pp.h_revert({"id": "A", "snapshot": snap["id"]})
        out = pp.h_revert({"id": "A", "snapshot": snap["id"], "confirm": True})
        now = {p.relative_to(d).as_posix(): p.read_bytes() for p in d.rglob("*") if p.is_file()}
        self.assertEqual(now, original)
        self.assertTrue((d / "empty").is_dir())
        saved = out["saved"]
        ids = [s["id"] for s in pp.h_snapshots({"id": "A"})["snapshots"]]
        self.assertEqual(ids, [snap["id"], saved["id"]])
        with zipfile.ZipFile(pp.meta_dir() / "snapshots" / "A" / f"{saved['id']}.zip") as zf:
            self.assertEqual(zf.read("new.txt"), b"new")
        self.assertEqual(out["project"]["snapshots"], 2)
        for bad in ("../x", "nope", "20260101T000000Z-zzzzzz", None):
            with self.assertRaises(ValueError):
                pp.h_revert({"id": "A", "snapshot": bad, "confirm": True})
        with self.assertRaises(LookupError):
            pp.h_revert({"id": "A", "snapshot": "20260101T000000Z-abcdef", "confirm": True})

    def test_revert_rejects_tampered_snapshot(self):
        self.new("A")
        snap = pp.h_snapshot({"id": "A"})["snapshot"]
        z = pp.meta_dir() / "snapshots" / "A" / f"{snap['id']}.zip"
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr("../evil.txt", "x")
        with self.assertRaises(ValueError):
            pp.h_revert({"id": "A", "snapshot": snap["id"], "confirm": True})
        self.assertTrue((self.pdir("A") / "A.ipynb").is_file())
        self.assertFalse((pp.projects_dir() / "evil.txt").exists())

    def test_rename_in_use_is_409(self):
        self.new("A")
        with mock.patch.object(pp.os, "rename", side_effect=PermissionError(13, "in use")):
            with self.assertRaises(pp.Conflict) as cm:
                pp.h_rename({"id": "A", "name": "B"})
        self.assertEqual(cm.exception.status, 409)
        self.assertIn("in use", cm.exception.payload["error"])
        self.assertEqual(self.names(), ["A"])

    def test_revert_failure_keeps_state(self):
        self.new("A")
        snap = pp.h_snapshot({"id": "A"})["snapshot"]
        (self.pdir("A") / "keep.txt").write_text("k", encoding="utf-8")
        real = os.rename
        calls = []

        def flaky(src, dst):
            calls.append((src, dst))
            if len(calls) == 2:  # moving the restored copy into place fails
                raise PermissionError(13, "in use")
            return real(src, dst)

        with mock.patch.object(pp.os, "rename", side_effect=flaky):
            with self.assertRaises(pp.Conflict):
                pp.h_revert({"id": "A", "snapshot": snap["id"], "confirm": True})
        self.assertEqual((self.pdir("A") / "keep.txt").read_text(encoding="utf-8"), "k")
        self.assertEqual(list(pp._tmp_dir().iterdir()), [])

    def test_export_import_accept(self):
        self.new("A")
        (self.pdir("A") / ".ipynb_checkpoints").mkdir()
        (self.pdir("A") / ".ipynb_checkpoints" / "c.ipynb").write_text("{}", encoding="utf-8")
        out = pp.h_export({"id": "A"})
        path = Path(out["path"])
        self.assertEqual(path.parent, pp.outbox_dir())
        self.assertTrue(path.name.startswith("A-") and path.name.endswith(".pbqz"))
        self.assertEqual(out["bytes"], path.stat().st_size)
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            self.assertIn(pp.MANIFEST_NAME, names)
            self.assertFalse(any(".ipynb_checkpoints" in n for n in names))
            self.assertEqual(json.loads(zf.read(pp.MANIFEST_NAME))["id"], "A")
        p = pp.h_import({"path": str(path)})["project"]
        self.assertEqual(p["id"], "A (2)")
        self.assertTrue(p["received"])
        self.assertEqual(p["main"], "A.ipynb")
        self.assertFalse((self.pdir("A (2)") / pp.MANIFEST_NAME).exists())
        self.assertTrue(path.is_file())  # source only read
        p = pp.h_accept({"id": "A (2)"})["project"]
        self.assertFalse(p["received"])

    def test_import_without_manifest_uses_file_name(self):
        z = self.tmp / "Minha Análise.zip"
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr("n.ipynb", json.dumps(nb()))
            zf.writestr("sub/", b"")
        p = pp.h_import({"path": str(z)})["project"]
        self.assertEqual(p["id"], "Minha Analise")
        self.assertEqual(p["main"], "n.ipynb")

    def test_import_missing_or_not_zip(self):
        with self.assertRaises(LookupError):
            pp.h_import({"path": str(self.tmp / "nope.pbqz")})
        with self.assertRaises(LookupError):
            pp.h_import({"path": str(self.tmp)})
        with self.assertRaises(ValueError):
            pp.h_import({})
        f = self.tmp / "x.pbqz"
        f.write_bytes(b"not a zip")
        with self.assertRaises(ValueError):
            pp.h_import({"path": str(f)})

    def _bad_zip(self, build):
        z = self.tmp / f"bad{len(list(self.tmp.glob('bad*')))}.pbqz"
        with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
            build(zf)
        before = sorted(os.listdir(pp.projects_dir())) if pp.projects_dir().exists() else []
        with self.assertRaises(ValueError):
            pp.h_import({"path": str(z)})
        after = sorted(os.listdir(pp.projects_dir())) if pp.projects_dir().exists() else []
        self.assertEqual(before, after)
        if pp._tmp_dir().exists():
            self.assertEqual(list(pp._tmp_dir().iterdir()), [])

    def test_import_rejects_zip_slip(self):
        for name in ("../evil.txt", "a/../../evil.txt", "/abs.txt", "C:/x.txt", "C:x.txt", "a\\..\\..\\x.txt",
                     "\\\\srv\\share\\x", "a/./b.txt", "a//b.txt", "CON", "a/NUL.txt", "a./b", "x:stream",
                     "dir /f.txt", "a\x01b", "a|b", "a?b"):  # (a NUL is cut by zipfile itself when reading)
            self._bad_zip(lambda zf, n=name: zf.writestr(zipfile.ZipInfo(n), "x"))
        self.assertFalse((self.tmp / "evil.txt").exists())
        self.assertFalse((pp.root() / "evil.txt").exists())

    def test_import_rejects_symlink_and_special(self):
        def link(zf):
            i = zipfile.ZipInfo("link")
            i.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(i, "/etc/passwd")

        def fifo(zf):
            i = zipfile.ZipInfo("fifo")
            i.external_attr = (stat.S_IFIFO | 0o644) << 16
            zf.writestr(i, "")
        self._bad_zip(link)
        self._bad_zip(fifo)

    def test_import_rejects_duplicates_and_clashes(self):
        def dup(zf):
            zf.writestr("a.txt", "1")
            with self.assertWarns(UserWarning):
                zf.writestr("a.txt", "2")
        self._bad_zip(dup)
        self._bad_zip(lambda zf: (zf.writestr("A.txt", "1"), zf.writestr("a.TXT", "2")))
        self._bad_zip(lambda zf: (zf.writestr("a", "1"), zf.writestr("a/b", "2")))

    def test_import_rejects_bombs(self):
        with mock.patch.object(pp, "MAX_IMPORT_ENTRIES", 10):
            self._bad_zip(lambda zf: [zf.writestr(f"f{i}.txt", "x") for i in range(11)])
        with mock.patch.object(pp, "MAX_IMPORT_BYTES", 1000):
            self._bad_zip(lambda zf: [zf.writestr(f"f{i}.txt", "x" * 400) for i in range(3)])
        self._bad_zip(lambda zf: zf.writestr("bomb.bin", b"\0" * (4 * 1024 * 1024)))  # ratio >> 200

    def test_import_lying_sizes(self):
        z = self.tmp / "liar.pbqz"
        with zipfile.ZipFile(z, "w", zipfile.ZIP_STORED) as zf:
            zf.writestr("a.txt", "x" * 5000)
        data = bytearray(z.read_bytes())
        # shrink the declared size in the central directory and local header (5000 -> 10)
        old = (5000).to_bytes(4, "little")
        data = data.replace(old + old, (10).to_bytes(4, "little") * 2)
        z.write_bytes(bytes(data))
        with self.assertRaises(Exception):
            pp.h_import({"path": str(z)})
        self.assertEqual(sorted(os.listdir(pp.projects_dir())) if pp.projects_dir().exists() else [], [])

    def test_import_skips_checkpoints(self):
        z = self.tmp / "ok.pbqz"
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr("n.ipynb", "{}")
            zf.writestr(".ipynb_checkpoints/n-checkpoint.ipynb", "{}")
            zf.writestr("__pycache__/m.pyc", "x")
        p = pp.h_import({"path": str(z)})["project"]
        self.assertEqual(sorted(os.listdir(self.pdir(p["id"]))), ["n.ipynb"])

    @unittest.skipUnless(hasattr(os, "symlink"), "no symlinks")
    def test_links_not_followed(self):
        self.new("A")
        outside = self.tmp / "outside"
        outside.mkdir()
        (outside / "secret.txt").write_text("s", encoding="utf-8")
        try:
            os.symlink(outside, self.pdir("A") / "lnk", target_is_directory=True)
            os.symlink(outside / "secret.txt", self.pdir("A") / "f.txt")
        except OSError:
            self.skipTest("symlinks not permitted")
        self.assertEqual(pp.h_projects({})["projects"][0]["files"], 1)
        d = pp.h_duplicate({"id": "A"})["project"]
        self.assertEqual(sorted(os.listdir(self.pdir(d["id"]))), ["A.ipynb"])
        with zipfile.ZipFile(pp.h_export({"id": "A"})["path"]) as zf:
            self.assertNotIn("secret.txt", " ".join(zf.namelist()))
        os.symlink(outside, pp.projects_dir() / "Linked", target_is_directory=True)
        self.assertNotIn("Linked", self.names())
        with self.assertRaises(LookupError):
            pp.h_delete({"id": "Linked", "confirm": True})
        self.assertTrue((outside / "secret.txt").exists())

    @unittest.skipUnless(os.name == "nt", "junctions are Windows-only")
    def test_junction_not_followed(self):
        import subprocess
        self.new("A")
        outside = self.tmp / "outside"
        outside.mkdir()
        (outside / "secret.txt").write_text("s", encoding="utf-8")
        r = subprocess.run(["cmd", "/c", "mklink", "/J", str(self.pdir("A") / "j"), str(outside)],
                           capture_output=True)
        if r.returncode:
            self.skipTest("mklink /J failed")
        try:
            self.assertEqual(pp.h_projects({})["projects"][0]["files"], 1)
            snap = pp.h_snapshot({"id": "A"})["snapshot"]
            with zipfile.ZipFile(pp.meta_dir() / "snapshots" / "A" / f"{snap['id']}.zip") as zf:
                self.assertEqual(zf.namelist(), ["A.ipynb"])
            pp.h_publish({"project": "A"})
            self.assertEqual(os.listdir(pp.apps_dir() / "a"), ["A.ipynb"])
        finally:
            os.rmdir(self.pdir("A") / "j")  # removes the junction only
        self.assertTrue((outside / "secret.txt").exists())


class TestExamples(Base):
    def test_list(self):
        out = pp.h_examples({})
        self.assertEqual([e["id"] for e in out["examples"]], ["ex-one"])
        self.assertEqual([a["id"] for a in out["asset_classes"]],
                         ["equity", "fixed_income", "funds", "fx", "macro", "portfolio"])
        self.assertEqual([w["id"] for w in out["workflows"]],
                         ["security_selection", "portfolio_construction", "risk_management", "trade_execution"])
        for item in out["asset_classes"] + out["workflows"]:
            self.assertEqual(len(item["label"]), 2)

    def test_preview(self):
        r = pp.h_preview({"id": "ex-one"})
        self.assertIsInstance(r, Raw)
        self.assertEqual(r.content_type, "image/png")
        self.assertEqual(r.body, PNG)
        for bad in ("../ex-one", "..", "EX-ONE", "", None, "ex-one/../x"):
            with self.assertRaises(ValueError):
                pp.h_preview({"id": bad} if bad is not None else {})
        with self.assertRaises(LookupError):
            pp.h_preview({"id": "nope"})
        self.write_catalog([example(preview=None)])
        with self.assertRaises(LookupError):
            pp.h_preview({"id": "ex-one"})

    def test_add_twice_numbered(self):
        p1 = pp.h_example_add({"id": "ex-one"})["project"]
        p2 = pp.h_example_add({"id": "ex-one"})["project"]
        p3 = pp.h_example_add({"id": "ex-one", "lang": "en"})["project"]
        self.assertEqual(p1["id"], "Exemplo - Acao um")
        self.assertEqual(p2["id"], "Exemplo - Acao um (2)")
        self.assertEqual(p3["id"], "Sample Notebook - Stock one")
        self.assertEqual(p1["origin"], {"example": "ex-one"})
        self.assertEqual(p1["main"], "main.ipynb")
        self.assertEqual(sorted(os.listdir(self.pdir(p1["id"]))), ["data.csv", "main.ipynb"])  # no preview
        with self.assertRaises(ValueError):
            pp.h_example_add({"id": "ex-one", "lang": "fr"})
        with self.assertRaises(LookupError):
            pp.h_example_add({"id": "nope"})
        with self.assertRaises(ValueError):
            pp.h_example_add({"id": "../ex-one"})

    def test_new_from_example(self):
        p = pp.h_new({"name": "Mine", "example": "ex-one"})["project"]
        self.assertEqual(p["id"], "Mine")
        self.assertEqual(p["origin"], {"example": "ex-one"})
        self.assertEqual(p["main"], "main.ipynb")

    def test_validate_ok(self):
        self.assertEqual(len(pp.validate_catalog(self.ex)), 1)

    def test_validate_failures(self):
        cases = [
            ([example(), example()], None, "duplicate"),
            ([example(eid="Bad_Id")], None, "invalid id"),
            ([example(asset_class="stocks")], None, "asset_class"),
            ([example(workflow="trading")], None, "workflow"),
            ([example(level="expert")], None, "level"),
            ([example(title="only one")], None, "title"),
            ([example(results=[["a"]])], None, "results"),
            ([example(notebook="../x.ipynb")], None, "invalid notebook"),
            ([example(notebook="missing.ipynb", preview=None)], "skip", "missing"),
            ([example(preview="p.jpg")], None, "invalid preview"),
            ([example()], {"ex-one": nb(kernel="python3")}, "kernelspec"),
            ([example()], {"ex-one": {"nbformat": 3, "cells": []}}, "nbformat"),
            ([example()], {"ex-one": nb(outputs=[{"output_type": "stream", "name": "stdout",
                                                    "text": "x" * (300 * 1024)}])}, "outputs too large"),
        ]
        for examples, notebooks, needle in cases:
            shutil.rmtree(self.ex)
            if notebooks == "skip":
                self.write_catalog(examples)
                (self.ex / "ex-one" / "missing.ipynb").unlink()
            else:
                self.write_catalog(examples, notebooks)
            with self.assertRaises(ValueError, msg=needle) as cm:
                pp.validate_catalog(self.ex)
            self.assertIn(needle, str(cm.exception))
        # extra / missing fields, non-PNG preview, missing folder, unreadable catalogue
        shutil.rmtree(self.ex)
        e = example()
        e["extra"] = 1
        self.write_catalog([e])
        with self.assertRaises(ValueError):
            pp.validate_catalog(self.ex)
        shutil.rmtree(self.ex)
        self.write_catalog([example()])
        (self.ex / "ex-one" / "preview.png").write_bytes(b"GIF89a")
        with self.assertRaisesRegex(ValueError, "not a PNG"):
            pp.validate_catalog(self.ex)
        shutil.rmtree(self.ex / "ex-one")
        with self.assertRaisesRegex(ValueError, "folder missing"):
            pp.validate_catalog(self.ex)
        (self.ex / "catalog.json").write_text("{", encoding="utf-8")
        with self.assertRaises(ValueError):
            pp.validate_catalog(self.ex)
        (self.ex / "catalog.json").write_text("[]", encoding="utf-8")
        with self.assertRaises(ValueError):
            pp.validate_catalog(self.ex)

    def test_counts_survive_broken_catalog(self):
        (self.ex / "catalog.json").write_text("{", encoding="utf-8")
        pp._cat_cache.clear()
        self.assertEqual(pp.counts()["examples"], 0)


class TestShippedCatalog(unittest.TestCase):
    def test_shipped_catalog_valid(self):
        examples = pp.validate_catalog()
        self.assertIn("intro-pql", [e["id"] for e in examples])
        intro = next(e for e in examples if e["id"] == "intro-pql")
        doc = json.loads((pp.EXAMPLES_DIR / "intro-pql" / intro["notebook"]).read_text(encoding="utf-8"))
        self.assertTrue(any("import pql" in "".join(c["source"]) for c in doc["cells"]))


class TestApps(Base):
    def test_publish_cycle(self):
        self.new("My Study (v2)")
        d = self.pdir("My Study (v2)")
        (d / ".ipynb_checkpoints").mkdir()
        (d / ".ipynb_checkpoints" / "x.ipynb").write_text("{}", encoding="utf-8")
        app = pp.h_publish({"project": "My Study (v2)", "title": "Study"})["app"]
        self.assertEqual(app["id"], "my-study-v2")
        self.assertEqual(app["notebook"], "My Study (v2).ipynb")
        self.assertEqual(app["title"], "Study")
        self.assertEqual(app["description"], "")
        dest = pp.apps_dir() / "my-study-v2"
        self.assertEqual(os.listdir(dest), ["My Study (v2).ipynb"])
        p = pp.h_projects({})["projects"][0]
        self.assertEqual(p["published"]["app_id"], "my-study-v2")
        # republish replaces the copy, keeps id and title
        (d / "extra.txt").write_text("e", encoding="utf-8")
        app2 = pp.h_publish({"project": "My Study (v2)", "description": "D"})["app"]
        self.assertEqual(app2["id"], "my-study-v2")
        self.assertEqual(app2["title"], "Study")
        self.assertEqual(app2["description"], "D")
        self.assertEqual(sorted(os.listdir(dest)), ["My Study (v2).ipynb", "extra.txt"])
        self.assertEqual(len(pp.h_apps({})["apps"]), 1)
        self.assertEqual(list(pp._tmp_dir().iterdir()), [])
        # unpublish
        with self.assertRaises(ValueError):
            pp.h_unpublish({"id": "my-study-v2"})
        for bad in ("../x", "MY-STUDY", "", "a/b"):
            with self.assertRaises(ValueError):
                pp.h_unpublish({"id": bad, "confirm": True})
        with self.assertRaises(LookupError):
            pp.h_unpublish({"id": "nope", "confirm": True})
        self.assertEqual(pp.h_unpublish({"id": "my-study-v2", "confirm": True}), {"unpublished": "my-study-v2"})
        self.assertFalse(dest.exists())
        self.assertTrue(any(p.name.startswith("app-my-study-v2-") for p in (pp.meta_dir() / "trash").iterdir()))
        self.assertEqual(pp.h_apps({}), {"apps": []})
        self.assertIsNone(pp.h_projects({})["projects"][0]["published"])

    def test_slug_unique_across_projects(self):
        self.new("Alpha Beta")
        self.new("alpha-beta")
        a1 = pp.h_publish({"project": "Alpha Beta"})["app"]
        a2 = pp.h_publish({"project": "alpha-beta"})["app"]
        self.assertEqual((a1["id"], a2["id"]), ("alpha-beta", "alpha-beta-2"))
        self.assertEqual(pp.h_publish({"project": "alpha-beta"})["app"]["id"], "alpha-beta-2")  # stable
        self.assertEqual(pp.counts(), {"projects": 2, "apps": 2, "examples": 1})

    def test_publish_notebook_rules(self):
        self.new("A")
        (self.pdir("A") / "A.ipynb").unlink()
        with self.assertRaisesRegex(ValueError, "no notebook"):
            pp.h_publish({"project": "A"})
        (self.pdir("A") / "sub").mkdir()
        (self.pdir("A") / "sub" / "n.ipynb").write_text("{}", encoding="utf-8")
        (self.pdir("A") / "t.txt").write_text("x", encoding="utf-8")
        for bad in ("../A/sub/n.ipynb", "/etc/passwd", "sub\\n.ipynb", "C:/x.ipynb", "sub/../../x.ipynb"):
            with self.assertRaises(ValueError, msg=bad):
                pp.h_publish({"project": "A", "notebook": bad})
        for missing in ("t.txt", "nope.ipynb"):
            with self.assertRaises(LookupError):
                pp.h_publish({"project": "A", "notebook": missing})
        self.assertEqual(pp.h_publish({"project": "A", "notebook": "sub/n.ipynb"})["app"]["notebook"], "sub/n.ipynb")
        self.assertEqual(pp.h_publish({"project": "A"})["app"]["notebook"], "sub/n.ipynb")  # main fallback

    def test_apps_json_rebuilt(self):
        self.new("A")
        pp.h_publish({"project": "A"})
        (pp.meta_dir() / "apps.json").write_text("garbage", encoding="utf-8")
        apps = pp.h_apps({})["apps"]
        self.assertEqual([a["id"] for a in apps], ["a"])
        self.assertEqual(apps[0]["notebook"], "A.ipynb")


class TestCounts(Base):
    def test_counts_and_work_dir(self):
        self.assertEqual(pp.counts(), {"projects": 0, "apps": 0, "examples": 1})
        self.new("A")
        self.assertEqual(pp.counts()["projects"], 1)
        self.assertEqual(pp.work_dir(), self.state / "pbquant" / "work")


class TestRoutes(unittest.TestCase):
    def test_route_tables(self):
        get = {p for p, _ in pp.ROUTES_GET}
        post = {p for p, _ in pp.ROUTES_POST}
        self.assertEqual(get, {r"^/api/pbq/projects$", r"^/api/pbq/projects/snapshots$", r"^/api/pbq/examples$",
                               r"^/api/pbq/examples/preview$", r"^/api/pbq/apps$"})
        self.assertEqual(len(post), 12)
        for p in get | post:
            self.assertTrue(p.startswith(r"^/api/pbq/"))


if __name__ == "__main__":
    unittest.main()
