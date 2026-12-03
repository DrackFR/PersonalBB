import _isolation  # noqa: F401 — must come first (throwaway state/data dirs, test profile)

import hashlib
import json
import re
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from personalbb_worker import ai_exposure, apidoc, bi_feed, config, newsfeed, newspages, regs, store
from personalbb_worker import regs_classify as C
from personalbb_worker.net import SourceError
from personalbb_worker.sources import regulatory_feeds as R
from personalbb_worker.sources import research_feeds as rf

NOW = datetime.now(timezone.utc).replace(microsecond=0)
TODAY = NOW.date()


def iso(dt: datetime) -> str:
    return rf.iso(dt)


def day(n: int) -> str:
    return (TODAY + timedelta(days=n)).isoformat()


# Small fake registry (the real region modules are written in parallel: the tests never depend on their content).
F_SEC = R.feed("t_sec", "SEC", "Securities and Exchange Commission", "Rulemaking", "https://www.sec.gov/t/rules.rss",
               jurisdiction="US", core=True, text="show", licence=R.PD)
F_SEC_LIT = R.feed("t_sec_lit", "SEC", "Securities and Exchange Commission", "Litigation releases", "https://www.sec.gov/t/lit.rss",
                   jurisdiction="US", type="enforcement", text="show", licence=R.PD)
F_ESMA = R.feed("t_esma", "ESMA", "European Securities and Markets Authority", "Consultations", "https://www.esma.europa.eu/t.rss",
                jurisdiction="EU", type="consultation", text="brief", licence=R.EUREUSE)
F_FCA = R.feed("t_fca", "FCA", "Financial Conduct Authority", "Policy statements", "https://www.fca.org.uk/t.rss", jurisdiction="UK",
               text="show", licence=R.OGL)
F_CVM = R.feed("t_cvm", "CVM", "Comissão de Valores Mobiliários", "Legislação", "https://conteudo.cvm.gov.br/t.rss", jurisdiction="BR",
               lang="pt", type="final", text="show", licence=R.BRPUB, core=True)
F_MAS = R.feed("t_mas", "MAS", "Monetary Authority of Singapore", "Consultations", "https://www.mas.gov.sg/t.rss", jurisdiction="SG",
               type="consultation")
F_FSB = R.feed("t_fsb", "FSB", "Financial Stability Board", "Publications", "https://www.fsb.org/t.rss", jurisdiction="GLOBAL",
               type="report", licence=R.CCBY)
F_FR = R.feed("t_fr", "FR", "Federal Register", "Open comment periods", "https://www.federalregister.gov/t.json", jurisdiction="US",
              text="show", licence=R.PD)
FEEDS = [F_SEC, F_SEC_LIT, F_ESMA, F_FCA, F_CVM, F_MAS, F_FSB, F_FR]
BY_ID = {f["id"]: f for f in FEEDS}

RIT_KEYS = {"key", "title", "summary", "url", "doc_url", "regulator", "publisher", "feed", "feed_name", "jurisdiction", "region", "type",
            "stage", "areas", "ref", "comment_close", "effective_on", "published_at", "first_seen", "updated_at", "significant", "lang",
            "licence", "text"}
PRESS_KEYS = {"key", "title", "url", "summary", "publisher", "code", "group", "kind", "published_at", "collected_at", "outlets", "others",
              "tickers", "topics", "cats", "regulators", "areas", "score", "source"}


def row(feed: dict, title: str, slug: str, summary: str = "", hours_ago: float = 2.0, **kw) -> dict:
    r = R.row(feed, title, f"https://{rf.host_of(feed)}/{slug}", summary, iso(NOW - timedelta(hours=hours_ago)), now=NOW, **kw)
    assert r, title
    return r


def key_of(feed: dict, slug: str) -> str:
    return rf.item_key(f"https://{rf.host_of(feed)}/{slug}")


class _SyncSpawn:
    """regs._spawn stand-in: runs the job in the calling thread (or records it with run=False)."""

    def __init__(self, run: bool = True):
        self.run, self.names = run, []

    def __call__(self, target, name):
        self.names.append(name)
        if self.run:
            target()


class _Base(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(R, "feeds", return_value=FEEDS), mock.patch.object(R, "by_id", side_effect=lambda fid: BY_ID.get(fid)),
                  mock.patch.object(R, "fetch", side_effect=AssertionError("no network in tests")),
                  mock.patch.object(regs, "ensure"), mock.patch.object(regs, "_pause"),
                  mock.patch.object(regs, "connector_off", return_value=False)):
            p.start()
            self.addCleanup(p.stop)
        conn = regs._db()
        bi_feed._db()
        newsfeed._db()
        with regs._write_lock:
            for t in ("regs_item", "regs_feed_state", "regs_sub", "bi_item", "bi_feed_state", "news_item", "news_source_state"):
                conn.execute(f"DELETE FROM {t}")
            conn.commit()
        bi_feed._touch()
        regs._press_cache.clear()
        regs._memo.clear()
        regs._job.update(running=False, done=0, total=0)
        regs._kicked_at = 0.0

    @staticmethod
    def item(key: str) -> dict:
        return regs.get_item(key)

    @staticmethod
    def raw(key: str) -> dict:
        return store.one("SELECT * FROM regs_item WHERE key=?", (key,))


# ------------------------------------------------------------------ store

class StoreTest(_Base):
    def test_schema_creates_tables_and_indexes(self):
        names = {r["name"] for r in store.rows("SELECT name FROM sqlite_master WHERE name LIKE '%regs%'")}
        self.assertTrue({"regs_item", "regs_feed_state", "regs_sub", "ix_regs_item_when", "ix_regs_item_regulator", "ix_regs_item_region_when",
                         "ix_regs_item_close", "ix_regs_item_effective", "ix_regs_item_feed", "ix_regs_item_ref", "ix_regs_item_seen"} <= names, names)
        self.assertNotIn("{", regs.SCHEMA)
        self.assertIs(regs._db(), regs._db())  # one connection per thread; the DDL runs once for it
        cols = [r["name"] for r in store.rows("PRAGMA table_info(regs_item)")]
        self.assertEqual(cols, ["key", "feed", "origin", "regulator", "jurisdiction", "region", "type", "areas", "title", "url", "summary",
                                "abstract", "lang", "published_at", "first_seen", "updated_at", "ref", "comment_close", "effective_on",
                                "doc_url", "significant", "extra", "folded"])

    def test_insert_classify_and_item_shape(self):
        r = row(F_SEC, "SEC Proposes Amendments to Regulation NMS", "p1", "The Commission proposed changes to order routing.",
                ref="File No. S7-2026-40", comment_close=day(10), significant=True, abstract="Official abstract.",
                extra={"docket_ids": ["S7-2026-40"]})
        self.assertEqual(regs.save_rows(F_SEC, [r], now="2026-01-01T00:00:00Z"), 1)
        it = self.item(r["key"])
        self.assertEqual(set(it), RIT_KEYS | {"abstract", "extra"})
        self.assertEqual((it["type"], it["stage"], it["region"], it["jurisdiction"], it["regulator"]), ("proposal", "open", "AMER", "US", "SEC"))
        self.assertIn("market", it["areas"])
        self.assertEqual((it["publisher"], it["feed_name"], it["licence"], it["text"]), (F_SEC["publisher"], "Rulemaking", R.PD, "show"))
        self.assertEqual((it["first_seen"], it["updated_at"], it["significant"]), ("2026-01-01T00:00:00Z", None, True))
        self.assertEqual((it["abstract"], it["extra"]), ("Official abstract.", {"docket_ids": ["S7-2026-40"]}))
        self.assertEqual(self.raw(r["key"])["origin"], "regs")
        folded = self.raw(r["key"])["folded"]
        self.assertIn("file no. s7-2026-40", folded)
        self.assertIn("securities and exchange commission", folded)
        self.assertIsNone(regs.get_item("0" * 20))
        self.assertIsNone(regs.get_item("not-a-key"))
        self.assertEqual(regs.get_item(r["key"].upper())["key"], r["key"])

    def test_upsert_keeps_first_seen_and_updates_edits(self):
        r = row(F_SEC, "SEC proposes custody rule", "p2", "Lead.")
        regs.save_rows(F_SEC, [r], now="2026-01-01T00:00:00Z")
        self.assertEqual(regs.save_rows(F_SEC, [dict(r)], now="2026-01-02T00:00:00Z"), 0)
        it = self.item(r["key"])
        self.assertEqual((it["first_seen"], it["updated_at"]), ("2026-01-01T00:00:00Z", None))  # same content: no edit
        edited = {**r, "title": "SEC proposes revised custody rule", "comment_close": day(30), "summary": None}
        self.assertEqual(regs.save_rows(F_SEC, [edited], now="2026-01-03T00:00:00Z"), 0)
        it = self.item(r["key"])
        self.assertEqual((it["title"], it["comment_close"], it["summary"]), ("SEC proposes revised custody rule", day(30), "Lead."))
        self.assertEqual((it["first_seen"], it["updated_at"]), ("2026-01-01T00:00:00Z", "2026-01-03T00:00:00Z"))
        again = {**edited, "title": "SEC proposes final custody text", "updated_at": "2026-01-02T10:00:00Z"}
        regs.save_rows(F_SEC, [again], now="2026-01-04T00:00:00Z")
        self.assertEqual(self.item(r["key"])["updated_at"], "2026-01-02T10:00:00Z")  # the source's own update time

    def test_another_feed_never_takes_over_a_link(self):
        r = row(F_SEC, "SEC proposes custody rule", "p3")
        regs.save_rows(F_SEC, [r])
        other = {**r, "feed": "t_esma", "title": "Copied title"}
        self.assertEqual(regs.save_rows(F_ESMA, [other]), 0)
        it = self.item(r["key"])
        self.assertEqual((it["feed"], it["title"], it["regulator"]), ("t_sec", "SEC proposes custody rule", "SEC"))

    def test_parser_overrides_regulator_and_jurisdiction(self):
        r = row(F_FR, "Commodity Pool Operators: Proposed Rule", "fr1", extra={"agency_names": ["Commodity Futures Trading Commission"]})
        r["regulator"] = "CFTC"
        r2 = row(F_FR, "Unknown agency notice", "fr2", extra={"agency_names": ["Office of Something"]})
        r2["regulator"] = "XYZA"
        r3 = row(F_FSB, "UK report on resolution", "fsb1")
        r3["jurisdiction"] = "UK"
        r4 = row(F_FSB, "Bogus jurisdiction", "fsb2")
        r4["jurisdiction"] = "ZZ"
        regs.save_rows(F_FR, [r, r2])
        regs.save_rows(F_FSB, [r3, r4])
        it = self.item(r["key"])
        self.assertEqual((it["regulator"], it["jurisdiction"], it["region"]), ("CFTC", "US", "AMER"))
        self.assertEqual(it["publisher"], rf.FEED_BY_ID["cftc"]["publisher"])  # the CFTC mirror names the regulator
        self.assertEqual(self.item(r2["key"])["publisher"], "Office of Something")
        self.assertEqual((self.item(r3["key"])["jurisdiction"], self.item(r3["key"])["region"]), ("UK", "UK"))
        self.assertEqual((self.item(r4["key"])["jurisdiction"], self.item(r4["key"])["region"]), ("GLOBAL", "GLOBAL"))

    def test_cap_drops_the_oldest(self):
        rows = [row(F_FSB, f"FSB report number {i}", f"cap{i}", hours_ago=24 * (5 - i)) for i in range(5)]
        regs.save_rows(F_FSB, rows)
        self.assertEqual(regs.enforce_cap(3), 2)
        left = {r["key"] for r in store.rows("SELECT key FROM regs_item")}
        self.assertEqual(left, {r["key"] for r in rows[2:]})
        self.assertEqual(regs.enforce_cap(3), 0)

    def test_stage_sql_agrees_with_regs_classify(self):
        rows, cases = [], []
        n = 0
        for typ in C.TYPE_LABELS:
            for close in (None, day(-3), day(0), day(5)):
                for eff in (None, day(-2), day(0), day(9)):
                    n += 1
                    r = row(F_FSB, f"Case {n} of the stage grid", f"st{n}")
                    r.update(type=typ, comment_close=close, effective_on=eff)
                    rows.append(r)
                    cases.append((r["key"], typ, close, eff))
        regs.save_rows(F_FSB, rows)
        # the classifier may re-type a row from its words: force the grid's type
        conn = regs._db()
        with regs._write_lock:
            conn.executemany("UPDATE regs_item SET type=? WHERE key=?", [(t, k) for k, t, _, _ in cases])
            conn.commit()
        expr, p = regs._stage_sql(TODAY.isoformat())
        got = {r["key"]: r["s"] for r in store.rows(f"SELECT i.key, {expr} AS s FROM regs_item AS i", tuple(p))}
        for k, typ, close, eff in cases:
            want = C.stage({"type": typ, "comment_close": close, "effective_on": eff}, TODAY)
            self.assertEqual(got[k], want, (typ, close, eff))


# ------------------------------------------------------------------ BI mirrors

def _bi(feed: str, title: str, url: str, summary: str = "", hours_ago: float = 1.0, collected: str | None = None, kind: str = "policy",
        cluster: str | None = None, published: bool = True) -> str:
    k = rf.item_key(url)
    when = NOW - timedelta(hours=hours_ago)
    conn = bi_feed._db()
    with bi_feed._write_lock:
        conn.execute("INSERT INTO bi_item(key, feed, kind, title, url, summary, published_at, collected_at, lang, cluster_key) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?)",
                     (k, feed, kind, title, rf.canonical(url), summary or None, iso(when) if published else None,
                      collected or when.isoformat(), "en", cluster or k))
        conn.commit()
    bi_feed._touch()
    return k


class MirrorTest(_Base):
    def test_ingest_by_watermark(self):
        k1 = _bi("sec_press", "SEC Charges Investment Adviser With Fraud", "https://www.sec.gov/news/press-release/2026-1",
                 "The SEC today charged…", collected="2026-12-01T10:00:00+00:00")
        out = regs.ingest_mirrors()
        self.assertEqual(out["bi:sec_press"], 1)
        it = self.item(k1)
        self.assertEqual((it["feed"], it["regulator"], it["region"], it["jurisdiction"], it["type"]), ("sec_press", "SEC", "AMER", "US", "enforcement"))
        self.assertEqual((it["licence"], it["text"], it["feed_name"]), (R.PD, "show", rf.FEED_BY_ID["sec_press"]["name"]))
        self.assertEqual(self.raw(k1)["origin"], "bi")
        st = regs.state()["bi:sec_press"]
        self.assertEqual(st["watermark"], f"2026-12-01T10:00:00+00:00|{k1}")
        self.assertEqual(regs.ingest_mirrors().get("bi:sec_press"), 0)
        k2 = _bi("sec_press", "SEC Adopts Final Rule on Treasury Clearing", "https://www.sec.gov/news/press-release/2026-2",
                 collected="2026-12-02T10:00:00+00:00")
        self.assertEqual(regs.ingest_mirrors()["bi:sec_press"], 1)
        self.assertEqual(self.item(k2)["type"], "final")
        self.assertEqual(bi_feed.state(), {})  # BI's tables are only read

    def test_date_only_mirror_rows_keep_the_day(self):
        # BI stores the Federal Register's publication_date as midnight UTC; the mirror keeps the day it stands for.
        self.assertEqual(regs._mirror_day("2026-12-02T00:00:00Z"), "2026-12-02")
        self.assertEqual(regs._mirror_day("2026-12-02T00:00:00+00:00"), "2026-12-02")
        for keep in ("2026-12-02T15:00:00Z", None, ""):
            self.assertEqual(regs._mirror_day(keep), keep)
        k = _bi("fedreg", "Custody Rule; Final Rule (day only)", "https://www.federalregister.gov/d/2026-1", hours_ago=0.5)
        conn = bi_feed._db()
        with bi_feed._write_lock:
            conn.execute("UPDATE bi_item SET published_at='2026-12-02T00:00:00Z' WHERE key=?", (k,))
            conn.commit()
        regs.ingest_mirrors()
        self.assertEqual(self.raw(k)["published_at"], "2026-12-02")

    def test_a_regs_feed_takes_over_a_mirrored_link(self):
        # BI's fedreg / fed_press mirrors share links with the agency feeds: the REGS feed's copy has the regulator,
        # reference, dates and document link the mirror lacks, so it takes the row over (first_seen stays).
        r = row(F_SEC, "SEC Adopts Custody Rule Amendments", "custody-final", ref="File No. S7-2026-41", effective_on=day(30))
        k = _bi("sec_press", "SEC Adopts Custody Rule Amendments", r["url"], collected="2026-12-01T10:00:00+00:00")
        self.assertEqual(r["key"], k)
        regs.ingest_mirrors()
        seen = self.raw(k)["first_seen"]
        self.assertEqual(regs.save_rows(F_SEC, [r]), 0)
        raw = self.raw(k)
        self.assertEqual((raw["feed"], raw["origin"], raw["regulator"], raw["ref"], raw["effective_on"], raw["first_seen"], raw["updated_at"]),
                         ("t_sec", "regs", "SEC", "File No. S7-2026-41", day(30), seen, None))
        # Once a REGS feed owns it, neither the mirror nor another REGS feed takes it back.
        # Reclassified by the takeover (the Federal Register mirror names no agency): first_seen becomes the takeover time,
        # so a subscription that only matches the agency's row counts it as new.
        fr = row(F_SEC, "Custody Rule; Final Rule", "custody-fr")
        kf = _bi("fedreg", "Custody Rule; Final Rule", fr["url"], collected="2026-12-01T10:00:00+00:00")
        regs.ingest_mirrors()
        self.assertEqual(self.raw(kf)["regulator"], "FR")
        regs.save_rows(F_SEC, [fr], now="2030-01-01T00:00:00Z")
        self.assertEqual((self.raw(kf)["regulator"], self.raw(kf)["first_seen"]), ("SEC", "2030-01-01T00:00:00Z"))
        mirror = next(f for f in regs.mirror_feeds() if f["bi"] == "sec_press")
        for feed in (mirror, F_SEC_LIT):
            self.assertEqual(regs.save_rows(feed, [{**r, "title": "Other"}]), 0)
        self.assertEqual((self.raw(k)["feed"], self.raw(k)["title"]), ("t_sec", "SEC Adopts Custody Rule Amendments"))

    def test_rows_with_the_same_collection_time_are_not_skipped(self):
        keys = [_bi("esma", f"ESMA publishes guidelines number {i}", f"https://www.esma.europa.eu/n/{i}", collected="2026-12-01T10:00:00+00:00")
                for i in range(3)]
        for _ in range(3):
            regs.ingest_mirrors(limit=1)
        self.assertTrue(all(self.item(k) for k in keys))

    def test_disabled_mirror_is_not_copied_and_hidden(self):
        k = _bi("esma", "ESMA consults on MiFID II transparency", "https://www.esma.europa.eu/n/x")
        regs.ingest_mirrors()
        regs.set_enabled("bi:esma", False)
        self.assertEqual(regs.h_items({"reg": "ESMA"})["total"], 0)
        k2 = _bi("esma", "ESMA second item", "https://www.esma.europa.eu/n/y")
        self.assertNotIn("bi:esma", regs.ingest_mirrors())
        self.assertIsNone(self.item(k2))
        with ai_exposure.model_call(False):  # the assistant without permission: the user's switches are ignored
            self.assertEqual([i["key"] for i in regs.h_items({"reg": "ESMA"})["items"]], [k])

    def test_mirror_rows_in_the_feed_list(self):
        _bi("sec_press", "SEC Charges Adviser", "https://www.sec.gov/news/press-release/2026-9")
        regs.ingest_mirrors()
        feeds = {f["id"]: f for f in regs.feeds_answer()["feeds"]}
        m = feeds["bi:sec_press"]
        self.assertTrue(m["mirror"])
        self.assertEqual((m["regulator"], m["items"], m["enabled"], m["region"]), ("SEC", 1, True, "AMER"))
        # The regulator's full name (its REGS feeds', else the mirror's own), not BI's short label: a full-name search finds the rows.
        self.assertEqual((m["publisher"], feeds["bi:ecb_press"]["publisher"]), (F_SEC["publisher"], "European Central Bank"))
        self.assertEqual(regs.h_items({"q": "securities and exchange commission"})["total"], 1)
        self.assertEqual(len([f for f in feeds.values() if f["mirror"]]), len([i for i in R.MIRRORS if i in rf.FEED_BY_ID]))


# ------------------------------------------------------------------ poller

class PollTest(_Base):
    def test_poll_saves_rows_and_state(self):
        r = row(F_SEC, "SEC proposes custody rule", "poll1")
        with mock.patch.object(R, "fetch", return_value=([r], {"etag": "e1", "modified": "m1"})) as f:
            out = regs.poll([F_SEC])
        f.assert_called_once_with(F_SEC, None, None)
        self.assertEqual((out["polled"], out["new"], out["errors"]), (1, 1, {}))
        st = regs.state()["t_sec"]
        self.assertEqual((st["etag"], st["modified"], st["last_count"], st["fails"], st["last_error"]), ("e1", "m1", 1, 0, None))
        self.assertIsNotNone(st["last_ok"])
        with mock.patch.object(R, "fetch", return_value=(None, {"etag": "e1", "modified": "m1"})) as f:  # 304
            regs.poll([F_SEC])
        f.assert_called_once_with(F_SEC, "e1", "m1")
        st = regs.state()["t_sec"]
        self.assertEqual((st["last_count"], st["last_error"]), (1, None))

    def test_failures_back_off_and_keep_validators(self):
        with mock.patch.object(R, "fetch", return_value=([], {"etag": "e1", "modified": None})):
            regs.poll([F_ESMA])
        with mock.patch.object(R, "fetch", side_effect=SourceError("Regulatory feeds", "HTTP 503", 503)):
            out = regs.poll([F_ESMA])
            regs.poll([F_ESMA])
        self.assertIn("t_esma", out["errors"])
        st = regs.state()["t_esma"]
        self.assertEqual((st["fails"], st["etag"]), (2, "e1"))
        self.assertIn("503", st["last_error"])
        base = F_ESMA["poll"] * 60
        self.assertEqual(regs.interval_s(F_ESMA, st), max(base, min(base * 4, bi_feed.MAX_BACKOFF)))
        self.assertNotIn(F_ESMA, regs.due_feeds())  # polled just now, interval doubled twice

    def test_due_feeds_core_first_and_switches(self):
        due = regs.due_feeds()
        self.assertEqual({f["id"] for f in due[:2]}, {"t_sec", "t_cvm"})
        self.assertEqual(len(due), len(FEEDS))
        regs.set_enabled("t_mas", False)
        self.assertNotIn("t_mas", [f["id"] for f in regs.due_feeds()])
        with ai_exposure.model_call(False):
            self.assertIn("t_mas", [f["id"] for f in regs.enabled_feeds()])

    def test_one_host_at_a_time_with_a_pause(self):
        calls = []

        def fetch(feed, etag=None, modified=None):
            calls.append(feed["id"])
            return [], {}

        with mock.patch.object(R, "fetch", side_effect=fetch):
            regs.poll([F_SEC, F_SEC_LIT, F_ESMA])
        self.assertEqual(sorted(calls), ["t_esma", "t_sec", "t_sec_lit"])
        self.assertLess(calls.index("t_sec"), calls.index("t_sec_lit"))  # same host: in order, one after the other
        self.assertEqual(regs._pause.call_count, 1)
        self.assertGreaterEqual(regs._pause.call_args[0][0], 1.0)

    def test_fixtures_mode_and_connector_off_do_nothing(self):
        spawn = _SyncSpawn(run=False)
        with mock.patch.object(config, "MODE", "fixtures"), mock.patch.object(regs, "_spawn", spawn):
            self.assertEqual(regs.poll([F_SEC])["polled"], 0)
            self.assertFalse(regs.kick_if_empty())
            self.assertFalse(regs.start_poll())
            self.assertFalse(regs.start_refresh())
            regs.start_poller(0)
        self.assertEqual(spawn.names, [])
        with mock.patch.object(regs, "connector_off", return_value=True), mock.patch.object(regs, "_spawn", spawn):
            self.assertEqual(regs.poll([F_SEC])["polled"], 0)
            self.assertFalse(regs.kick_if_empty())
            self.assertFalse(regs.start_poll("t_sec"))
        self.assertEqual(spawn.names, [])

    def test_kick_polls_the_core_feeds_once(self):
        seen = []

        def fetch(feed, etag=None, modified=None):
            seen.append(feed["id"])
            return [row(feed, f"{feed['regulator']} proposes a rule on custody", f"kick-{feed['id']}")], {}

        with mock.patch.object(R, "fetch", side_effect=fetch), mock.patch.object(regs, "_spawn", _SyncSpawn()):
            self.assertTrue(regs.kick_if_empty())
            self.assertFalse(regs.kick_if_empty())  # cooldown, and the store is no longer empty
        self.assertEqual(sorted(seen), ["t_cvm", "t_sec"])
        self.assertEqual(store.one("SELECT count(*) AS n FROM regs_item")["n"], 2)
        j = regs.job()
        self.assertEqual((j["running"], j["what"], j["total"], j["done"]), (False, "first", 2, 2))
        regs._kicked_at = 0.0
        self.assertFalse(regs.kick_if_empty())  # not empty

    def test_collecting_while_a_job_runs(self):
        regs._job.update(running=True, done=3, total=7)
        self.assertEqual(regs.h_items({})["collecting"], {"done": 3, "total": 7})
        self.assertEqual(regs.h_home({})["collecting"], {"done": 3, "total": 7})
        self.assertTrue(regs.h_feeds({})["polling"])
        regs._job.update(running=False)
        self.assertIsNone(regs.h_items({})["collecting"])

    def test_poll_route(self):
        spawn = _SyncSpawn(run=False)
        with mock.patch.object(regs, "_spawn", spawn):
            self.assertEqual(regs.h_poll({}), {"started": True})
            self.assertEqual(regs.h_poll({"feed": "t_sec"}), {"started": False})  # one job at a time
            regs._job.update(running=False)
            self.assertEqual(regs.h_poll({"feed": "bi:sec_press"}), {"started": True})
            with self.assertRaises(LookupError):
                regs.h_poll({"feed": "nope"})
            with self.assertRaises(LookupError):
                regs.h_poll({"feed": "bi:nope"})
        self.assertEqual(spawn.names, ["regs-poll-job", "regs-poll-job"])

    def test_one_feed_poll_now(self):
        r = row(F_FCA, "FCA publishes PS26/3 on consumer duty", "now1")
        with mock.patch.object(R, "fetch", return_value=([r], {})) as f, mock.patch.object(regs, "_spawn", _SyncSpawn()):
            self.assertTrue(regs.start_poll("t_fca"))
        f.assert_called_once()
        self.assertTrue(self.item(r["key"]))

    def test_refresh_param_starts_a_refresh(self):
        with mock.patch.object(regs, "start_refresh") as s:
            regs.h_items({"refresh": "1"})
            regs.h_items({})
        s.assert_called_once_with()
        spawn = _SyncSpawn(run=False)
        with mock.patch.object(regs, "_spawn", spawn):
            self.assertTrue(regs.start_refresh())
        self.assertEqual(regs.job()["total"], len(FEEDS))

    def test_poller_thread_starts_once(self):
        spawn = _SyncSpawn(run=False)
        on = dict(regs._poller)
        self.addCleanup(regs._poller.update, on)
        regs._poller["on"] = False
        with mock.patch.object(regs, "_spawn", spawn):
            regs.start_poller(0)
            regs.start_poller(0)
        self.assertEqual(spawn.names, ["regs-poller"])


# ------------------------------------------------------------------ routes over a filled store

class _Filled(_Base):
    def setUp(self):
        super().setUp()
        self.k = {}
        add = self.add
        add("sec_prop", F_SEC, "SEC Proposes Amendments to Regulation NMS Order Routing", "p", "The Commission proposed changes.",
            hours_ago=2, ref="File No. S7-2026-40", comment_close=day(10), significant=True, extra={"docket_ids": ["S7-2026-40"]})
        add("sec_final", F_SEC, "SEC Adopts Final Rule on Market Data Infrastructure", "f", "Final rule.", hours_ago=24 * 5,
            ref="File No. S7-2026-40", effective_on=day(30))
        add("sec_lit", F_SEC_LIT, "SEC Charges Adviser With Fraud", "l", "Litigation release.", hours_ago=24)
        add("esma", F_ESMA, "ESMA consults on MiFID II transparency for trading venues", "c", "Consultation paper.", hours_ago=72,
            comment_close=day(40))
        add("fca", F_FCA, "PS26/3: Policy statement on cryptoasset custody", "ps", "Final rules for crypto custody.", hours_ago=24 * 10,
            effective_on=day(20))
        add("cvm", F_CVM, "Resolução CVM 230 altera regras de fundos de investimento", "r", "Altera a Resolução CVM 175.", hours_ago=24 * 20)
        add("mas", F_MAS, "Consultation Paper on capital requirements for banks", "m", "", hours_ago=24 * 200, comment_close=day(-150))
        add("fsb", F_FSB, "FSB report on stablecoin arrangements", "s", "Report.", hours_ago=30)

    def add(self, name, feed, title, slug, summary="", **kw):
        r = row(feed, title, slug, summary, **kw)
        regs.save_rows(feed, [r])
        self.k[name] = r["key"]
        return r["key"]

    def keys(self, out) -> list[str]:
        names = {v: k for k, v in self.k.items()}
        return [names.get(i["key"], i["key"]) for i in out["items"]]


class RoutesTest(_Filled):
    def test_meta(self):
        m = regs.h_meta({})
        self.assertEqual(set(m), {"regions", "jurisdictions", "types", "areas", "stages", "regulators"})
        self.assertEqual(list(m["regions"]), list(R.REGIONS))
        self.assertEqual(m["types"]["proposal"], ["Proposta", "Proposal"])
        sec = m["regulators"]["SEC"]
        self.assertEqual((sec["name"], sec["jurisdiction"], sec["region"]), (F_SEC["publisher"], "US", "AMER"))
        mirrors = len([i for i, v in R.MIRRORS.items() if v["regulator"] == "SEC" and i in rf.FEED_BY_ID])
        self.assertEqual(sec["feeds"], 2 + mirrors)
        self.assertEqual(m["regulators"]["CVM"]["region"], "BR")

    def test_home_empty_store(self):
        conn = regs._db()
        conn.execute("DELETE FROM regs_item")
        conn.commit()
        h = regs.h_home({})
        self.assertEqual(set(h), {"as_of", "collecting", "top", "regions", "spotlight", "deadlines", "effective", "areas", "stats", "subs"})
        self.assertEqual(h["regions"], {r: [] for r in R.REGIONS})
        self.assertEqual((h["top"], h["spotlight"], h["deadlines"], h["effective"], h["areas"], h["subs"], h["collecting"]),
                         ([], None, [], [], [], [], None))
        self.assertEqual(set(h["stats"]), {"items_7d", "items_total", "regulators", "feeds_ok", "feeds_total", "mirrors"})
        self.assertEqual((h["stats"]["items_total"], h["stats"]["feeds_ok"]), (0, 0))
        self.assertEqual(h["stats"]["feeds_total"], len(FEEDS) + h["stats"]["mirrors"])
        regs.ensure.assert_called()

    def test_home_filled(self):
        regs._save_state("t_sec", err=None, count=3)
        h = regs.h_home({})
        names = {v: k for k, v in self.k.items()}
        self.assertEqual([names[i["key"]] for i in h["regions"]["AMER"]], ["sec_prop", "sec_lit", "sec_final"])
        self.assertEqual([names[i["key"]] for i in h["regions"]["BR"]], ["cvm"])
        self.assertEqual([names[i["key"]] for i in h["regions"]["APAC"]], ["mas"])
        self.assertTrue(all(set(i) == RIT_KEYS for r in h["regions"].values() for i in r))
        sp = h["spotlight"]
        self.assertEqual(names[sp["key"]], "sec_prop")  # top-tier regulator, proposal, significant, deadline, fresh
        self.assertIn(sp["type"], regs.SPOTLIGHT_TYPES)
        self.assertGreater(sp["score"], 0)
        self.assertTrue(sp["why"] and all(isinstance(w, list) and len(w) == 2 for w in sp["why"]))
        self.assertEqual([names[i["key"]] for i in h["deadlines"]], ["sec_prop", "esma"])
        self.assertEqual([names[i["key"]] for i in h["effective"]], ["fca", "sec_final"])
        self.assertTrue(h["areas"] and all(set(a) == {"id", "n"} for a in h["areas"]))
        self.assertEqual((h["stats"]["items_total"], h["stats"]["items_7d"], h["stats"]["feeds_ok"]), (8, 5, 1))
        self.assertIsNotNone(h["as_of"])

    def test_home_skips_closed_and_repeats(self):
        # a fresh, significant consultation whose comment period already closed is no spotlight
        closed = self.add("closed", F_SEC, "SEC Requests Comment on Market Structure Concept Release", "cr", "Concept release.",
                          hours_ago=1, ref="File No. S7-2026-50", comment_close=day(-1), significant=True)
        # a Federal Register correction repeats the original's deadline: one row, the original
        fix = self.add("fix", F_SEC, "SEC Proposes Amendments to Regulation NMS Order Routing; Correction", "pfix", "Correction.",
                       hours_ago=1, ref="File No. S7-2026-40", comment_close=day(10))
        h = regs.h_home({})
        self.assertNotEqual(h["spotlight"]["key"], closed)
        self.assertEqual(h["spotlight"]["key"], self.k["sec_prop"])
        self.assertEqual([i["key"] for i in h["deadlines"]], [self.k["sec_prop"], self.k["esma"]])
        self.assertNotIn(fix, [i["key"] for i in regs.h_calendar({})["deadlines"]])
        self.assertIn(self.k["sec_prop"], [i["key"] for i in regs.h_calendar({})["deadlines"]])

    def test_one_per_act_and_diverse(self):
        def it(key, reg, title, ref=None, close=None, pub="2026-10-05T00:00:00Z"):
            return {"key": key, "regulator": reg, "title": title, "ref": ref, "comment_close": close, "published_at": pub, "first_seen": pub}
        corr = it("c", "SEC", "Interval Fund Modernization; Correction", "File No. S7-2026-34", "2026-12-04", "2026-10-20T00:00:00Z")
        orig = it("o", "SEC", "Interval Fund Modernization", "File No. S7-2026-34", "2026-12-04")
        cs = it("x", "ASIC", "CS 68 Proposed guidance", None, "2026-12-04")
        later = it("y", "ASIC", "CS 68 Proposed guidance", None, "2026-12-11")     # same act, another date: kept
        self.assertEqual([i["key"] for i in regs._one_per_act([corr, cs, orig, later], "comment_close")], ["o", "x", "y"])
        rows = [it(k, r, k) for k, r in (("a", "CAM"), ("b", "CAM"), ("c", "CAM"), ("d", "BCB"), ("e", "CVM"), ("f", "CVM"))]
        self.assertEqual([i["key"] for i in regs._diverse(rows, 3)], ["a", "d", "e"])
        self.assertEqual([i["key"] for i in regs._diverse(rows[:4], 3)], ["a", "b", "d"])
        self.assertEqual([i["key"] for i in regs._diverse(rows[:3], 3)], ["a", "b", "c"])

    def test_items_filters(self):
        q = regs.h_items
        self.assertEqual(self.keys(q({})), ["sec_prop", "sec_lit", "fsb", "esma", "sec_final", "fca", "cvm", "mas"])
        out = q({"limit": "2", "offset": "1"})
        self.assertEqual((self.keys(out), out["total"], out["window_days"]), (["sec_lit", "fsb"], 8, None))
        self.assertEqual(set(out), {"items", "total", "window_days", "as_of", "collecting"})
        self.assertEqual(self.keys(q({"region": "EU"})), ["esma"])
        self.assertEqual(self.keys(q({"region": "eu,uk"})), ["esma", "fca"])
        self.assertEqual(self.keys(q({"jur": "BR"})), ["cvm"])
        self.assertEqual(self.keys(q({"reg": "fca,cvm"})), ["fca", "cvm"])
        self.assertEqual(set(self.keys(q({"type": "consultation"}))), {"esma", "mas"})
        self.assertEqual(self.keys(q({"area": "funds"})), ["cvm"])
        self.assertEqual(self.keys(q({"stage": "open"})), ["sec_prop", "esma"])
        self.assertEqual(self.keys(q({"stage": "closed"})), ["mas"])
        out = q({"days": "7"})
        self.assertEqual((self.keys(out), out["window_days"]), (["sec_prop", "sec_lit", "fsb", "esma", "sec_final"], 7))
        self.assertEqual(self.keys(q({"from": day(-25), "to": day(-15)})), ["cvm"])
        self.assertEqual(self.keys(q({"sort": "close"})), ["sec_prop", "esma", "mas", "sec_lit", "fsb", "sec_final", "fca", "cvm"])
        self.assertEqual(self.keys(q({"sort": "effective"}))[:2], ["fca", "sec_final"])
        ranked = q({"sort": "rank"})
        self.assertEqual(self.keys(ranked)[0], "sec_prop")
        self.assertTrue(all("score" in i and "why" in i for i in ranked["items"]))
        self.assertEqual([i["score"] for i in ranked["items"]], sorted((i["score"] for i in ranked["items"]), reverse=True))
        self.assertEqual(len(q({"limit": "999"})["items"]), 8)
        for bad in ({"region": "MARS"}, {"jur": "ZZ"}, {"type": "memo"}, {"area": "sports"}, {"stage": "done"}, {"sort": "old"},
                    {"from": "2026-13-01"}, {"limit": "x"}, {"reg": "S E C"}, {"from": day(0), "to": day(-1)}):
            with self.assertRaises(ValueError, msg=bad):
                q(bad)

    def test_facets_each_ignore_their_own_filter(self):
        out = regs.h_items({"region": "EU", "facets": "1"})
        f = out["facets"]
        self.assertEqual(set(f), {"region", "jurisdiction", "regulator", "type", "area", "stage", "year"})
        self.assertEqual(f["region"], {"AMER": 3, "EU": 1, "UK": 1, "BR": 1, "APAC": 1, "GLOBAL": 1})
        self.assertEqual(f["regulator"], {"ESMA": 1})
        self.assertEqual(f["type"], {"consultation": 1})
        self.assertEqual(f["stage"], {"open": 1})
        self.assertIn("market", f["area"])
        self.assertEqual(sum(f["year"].values()), 1)
        out = regs.h_items({"stage": "open", "facets": "1"})
        self.assertEqual(out["facets"]["stage"]["open"], 2)
        self.assertEqual(out["facets"]["stage"].get("closed"), 1)
        self.assertNotIn("facets", regs.h_items({}))

    def test_facets_are_kept_until_the_items_change(self):
        new = row(F_FCA, "FCA publishes policy statement on consumer duty", "ps-new")
        regs.save_rows(F_FCA, [new])
        first = regs.h_items({"facets": "1"})["facets"]
        v = regs._version
        with mock.patch.object(regs, "_facets", side_effect=AssertionError("recounted")):
            self.assertEqual(regs.h_items({"facets": "1"})["facets"], first)
            regs.save_rows(F_FCA, [dict(new)])  # a poll with nothing new
        self.assertEqual(regs._version, v)
        regs.save_rows(F_FCA, [row(F_FCA, "FCA publishes second policy statement", "ps-new-2")])
        self.assertEqual(regs.h_items({"facets": "1"})["facets"]["region"]["UK"], first["region"]["UK"] + 1)

    def test_search_words_phrases_and_exclusion(self):
        q = regs.h_items
        self.assertEqual(self.keys(q({"q": '"policy statement"'})), ["fca"])
        self.assertEqual(self.keys(q({"q": "commission -fraud"})), ["sec_prop", "sec_final"])  # the publisher is searchable
        self.assertIn("esma", self.keys(q({"q": "sec"})))  # substring semantics: "European Securities…"
        self.assertEqual(self.keys(q({"q": "resolucao fundos"})), ["cvm"])  # accents folded
        self.assertEqual(self.keys(q({"q": "s7-2026-40"})), ["sec_prop", "sec_final"])  # the reference is searchable
        self.assertEqual(self.keys(q({"q": "Monetary Authority"})), ["mas"])  # and the publisher
        self.assertEqual(q({"q": "100%_off"})["total"], 0)

    def test_calendar(self):
        c = regs.h_calendar({})
        self.assertEqual(c["today"], TODAY.isoformat())
        names = {v: k for k, v in self.k.items()}
        self.assertEqual([names[i["key"]] for i in c["deadlines"]], ["sec_prop", "esma"])
        self.assertEqual([names[i["key"]] for i in c["effective"]], ["fca", "sec_final"])
        c = regs.h_calendar({"back": "365", "ahead": "15", "region": "APAC,AMER"})
        self.assertEqual([names[i["key"]] for i in c["deadlines"]], ["mas", "sec_prop"])
        self.assertEqual(c["effective"], [])
        self.assertEqual(regs.h_calendar({"reg": "FCA"})["deadlines"], [])
        with self.assertRaises(ValueError):
            regs.h_calendar({"area": "nope"})

    def test_today_is_the_screens_day_within_one_day_of_utc(self):
        # A user west of Greenwich in the evening is still on the previous day: the worker counts stages from it.
        self.assertEqual(regs.h_calendar({"today": day(-1)})["today"], day(-1))
        self.assertEqual(regs.h_calendar({"today": day(1)})["today"], day(1))
        for far in (day(-2), day(5), "2026-13-40", "x", ""):
            self.assertEqual(regs.h_calendar({"today": far})["today"], TODAY.isoformat(), far)
        r = row(F_ESMA, "ESMA consults on closing-day rules", "closing", comment_close=day(-1))
        regs.save_rows(F_ESMA, [r])
        self.assertEqual(regs.h_item({}, r["key"])["item"]["stage"], "closed")
        self.assertEqual(regs.h_item({"today": day(-1)}, r["key"])["item"]["stage"], "open")
        self.assertIn(r["key"], [i["key"] for i in regs.h_items({"stage": "open", "today": day(-1)})["items"]])
        self.assertIn(r["key"], [i["key"] for i in regs.h_home({"today": day(-1)})["deadlines"]])
        # The score counts the deadline from the same day: "closes today", not "closed".
        ranked = {i["key"]: i for i in regs.h_items({"sort": "rank", "today": day(-1)})["items"]}
        self.assertIn("Comment period closes today", " ".join(w[1] for w in ranked[r["key"]]["why"]))
        self.assertNotIn("Comment period", " ".join(w[1] for w in {i["key"]: i for i in regs.h_items({"sort": "rank"})["items"]}[r["key"]]["why"]))
        # ...and so do the newest items of a subscription.
        sid = regs.h_subs_post({"action": "save", "sub": {"name": "Closing", "query": {"q": "closing-day"}}})["subs"][0]["id"]
        latest = {s["id"]: s for s in regs.h_subs({"today": day(-1)})["subs"]}[sid]["latest"]
        self.assertEqual([(i["key"], i["stage"]) for i in latest], [(r["key"], "open")])
        self.assertEqual({s["id"]: s for s in regs.h_subs({})["subs"]}[sid]["latest"][0]["stage"], "closed")

    def test_matrix(self):
        m = regs.h_matrix({"days": "365"})
        self.assertEqual((m["days"], m["by"], m["total"]), (365, "jurisdiction", 8))
        rows = {r["id"]: r for r in m["rows"]}
        self.assertEqual(rows["US"]["total"], 3)
        self.assertEqual(rows["US"]["label"], ["Estados Unidos", "United States"])
        self.assertEqual({c["id"] for c in m["cols"]}, set(C.AREA_LABELS))
        self.assertTrue(all(re.fullmatch(r"[A-Z]+\|[a-z]+", k) for k in m["cells"]))
        self.assertEqual(m["cells"].get("BR|funds"), 1)
        cols = {c["id"]: c["total"] for c in m["cols"]}
        self.assertEqual(sum(v for k, v in m["cells"].items() if k.endswith("|funds")), cols["funds"])
        m = regs.h_matrix({"days": "30", "by": "region", "type": "consultation"})
        self.assertEqual(({r["id"] for r in m["rows"]}, m["total"]), ({"EU"}, 1))
        self.assertEqual(m["rows"][0]["label"], list(R.REGION_LABELS["EU"]))
        with self.assertRaises(ValueError):
            regs.h_matrix({"by": "regulator"})

    def test_item_detail_related_and_unknown(self):
        d = regs.h_item({}, self.k["sec_prop"])
        self.assertEqual(set(d), {"item", "related", "coverage"})
        self.assertEqual(set(d["item"]), RIT_KEYS | {"abstract", "extra"})
        names = {v: k for k, v in self.k.items()}
        rel = [names[i["key"]] for i in d["related"]]
        self.assertEqual(rel[0], "sec_final")  # same reference first
        self.assertNotIn("sec_prop", rel)
        self.assertLessEqual(len(rel), 8)
        self.assertEqual(d["coverage"], [])
        with self.assertRaises(LookupError):
            regs.h_item({}, "0" * 20)

    def test_related_by_docket(self):
        k = self.add("docket", F_FR, "Notice on S7-2026-40 comment period extension", "dk", extra={"docket_ids": ["S7-2026-40"]})
        conn = regs._db()
        conn.execute("UPDATE regs_item SET regulator='SEC' WHERE key=?", (k,))
        conn.commit()
        rel = [i["key"] for i in regs.h_item({}, self.k["sec_prop"])["related"]]
        self.assertIn(k, rel)

    def test_feeds_route_and_switch(self):
        a = regs.h_feeds({})
        self.assertEqual(set(a), {"feeds", "polling", "as_of"})
        row_ = next(f for f in a["feeds"] if f["id"] == "t_sec")
        self.assertEqual(set(row_), {"id", "regulator", "publisher", "name", "url", "region", "jurisdiction", "parser", "poll", "licence",
                                     "text", "core", "enabled", "mirror", "last_ok", "last_error", "last_count", "items", "fails"})
        self.assertEqual((row_["items"], row_["enabled"], row_["mirror"], row_["core"]), (2, True, False, True))
        a = regs.h_feed_set({"enabled": False}, "t_sec")
        self.assertFalse(next(f for f in a["feeds"] if f["id"] == "t_sec")["enabled"])
        self.assertEqual(self.keys(regs.h_items({"reg": "SEC"})), ["sec_lit"])  # items of a switched-off feed are hidden
        self.assertNotIn(self.k["sec_prop"], [i["key"] for i in regs.h_home({})["regions"]["AMER"]])
        with ai_exposure.model_call(False):
            self.assertEqual(len(regs.h_items({"reg": "SEC"})["items"]), 3)
            self.assertTrue(next(f for f in regs.h_feeds({})["feeds"] if f["id"] == "t_sec")["enabled"])
        regs.h_feed_set({"enabled": True}, "t_sec")
        self.assertEqual(len(regs.h_items({"reg": "SEC"})["items"]), 3)
        self.assertFalse(next(f for f in regs.h_feed_set({"enabled": False}, "bi:sec_press")["feeds"] if f["id"] == "bi:sec_press")["enabled"])
        with self.assertRaises(LookupError):
            regs.h_feed_set({"enabled": False}, "nope")
        with self.assertRaises(ValueError):
            regs.h_feed_set({"enabled": "no"}, "t_sec")


# ------------------------------------------------------------------ subscriptions

class SubsTest(_Filled):
    def save(self, **sub):
        return regs.h_subs_post({"action": "save", "sub": sub})["subs"]

    def test_save_new_seen_delete(self):
        t0 = datetime.now(timezone.utc).replace(microsecond=0)        # created_at is the clock now (NOW is import time)
        subs = self.save(name="  SEC   market ", query={"reg": ["sec"], "q": "  regulation  "})
        self.assertEqual(len(subs), 1)
        s = subs[0]
        self.assertEqual(set(s), {"id", "name", "query", "created_at", "seen_at", "new", "total", "latest"})
        self.assertRegex(s["id"], r"^[0-9a-f]{12}$")
        self.assertEqual((s["name"], s["query"], s["new"], s["seen_at"]), ("SEC market", {"q": "regulation", "reg": ["SEC"]}, 0, None))
        self.assertEqual(s["total"], 1)
        self.assertTrue(all(set(i) == RIT_KEYS for i in s["latest"]))
        later = iso(t0 + timedelta(minutes=5))
        r = row(F_SEC, "SEC proposes regulation of prediction markets", "new1")
        regs.save_rows(F_SEC, [r], now=later)
        s = regs.h_subs({})["subs"][0]
        self.assertEqual((s["new"], s["total"], s["latest"][0]["key"]), (1, 2, r["key"]))
        self.assertEqual(regs.h_home({})["subs"], [{"id": s["id"], "name": "SEC market", "new": 1}])
        with mock.patch.object(regs, "_now", return_value=t0 + timedelta(minutes=10)):
            s = regs.h_subs_post({"action": "seen", "id": s["id"]})["subs"][0]
        self.assertEqual(s["new"], 0)
        self.assertIsNotNone(s["seen_at"])
        s2 = self.save(id=s["id"], name="Renamed", query={"region": "EU,UK"})
        self.assertEqual((len(s2), s2[0]["name"], s2[0]["query"], s2[0]["total"]), (1, "Renamed", {"region": ["EU", "UK"]}, 2))
        self.save(name="Crypto", query={"area": ["CRYPTO"]})
        self.assertEqual(len(regs.h_subs_post({"action": "seen_all"})["subs"]), 2)
        self.assertEqual(len(regs.h_subs_post({"action": "delete", "id": s["id"]})["subs"]), 1)
        with self.assertRaises(LookupError):
            regs.h_subs_post({"action": "delete", "id": s["id"]})
        with self.assertRaises(LookupError):
            regs.h_subs_post({"action": "seen", "id": "zzz"})
        with self.assertRaises(LookupError):
            self.save(id="abc123", name="x", query={"q": "x"})

    def test_bad_subscriptions(self):
        for sub in ({"name": "", "query": {"q": "x"}}, {"name": "x", "query": {}}, {"name": "x", "query": {"region": ["MARS"]}},
                    {"name": "x", "query": {"type": ["memo"]}}, {"name": "x", "query": "sec"}):
            with self.assertRaises(ValueError, msg=sub):
                self.save(**sub)
        for body in ({"action": "nope"}, {"action": "save", "sub": "x"}, {"action": "delete"}):
            with self.assertRaises(ValueError, msg=body):
                regs.h_subs_post(body)

    def test_items_of_a_subscription(self):
        s = self.save(name="Open SEC", query={"reg": ["SEC"]})[0]
        out = regs.h_items({"sub": s["id"], "facets": "1"})
        self.assertEqual(self.keys(out), ["sec_prop", "sec_lit", "sec_final"])
        self.assertEqual(out["facets"]["region"], {"AMER": 3})  # facets count inside the subscription
        self.assertEqual(self.keys(regs.h_items({"sub": s["id"], "type": "final"})), ["sec_final"])
        with self.assertRaises(LookupError):
            regs.h_items({"sub": "doesnotexist"})

    def test_history_free_lists_no_subscription(self):
        s = self.save(name="Open SEC", query={"reg": ["SEC"]})[0]
        with ai_exposure.model_call(False):
            self.assertEqual(regs.h_subs({}), {"subs": []})
            self.assertEqual(regs.h_home({})["subs"], [])
            with self.assertRaises(LookupError):
                regs.h_items({"sub": s["id"]})
        with ai_exposure.model_call(True):
            self.assertEqual(len(regs.h_subs({})["subs"]), 1)


# ------------------------------------------------------------------ press: TOP Regulation News

def _nf(source: str, title: str, url: str, summary: str = "", hours_ago: float = 1.0, topics=("regulacao",), cluster: str | None = None) -> str:
    k = "nf:" + hashlib.sha1(url.encode()).hexdigest()[:16]
    when = NOW - timedelta(hours=hours_ago)
    conn = newsfeed._db()
    conn.execute("INSERT INTO news_item(key, source, category, title, url, summary, published_at, collected_at, topics, tickers, cluster_key, off_topic) "
                 "VALUES (?,?,?,?,?,?,?,?,?,?,?,NULL)",
                 (k, source, None, title, url, summary or None, iso(when), when.isoformat(), json.dumps(list(topics)), "[]", cluster or k))
    conn.commit()
    return k


class PressTest(_Base):
    def setUp(self):
        super().setUp()
        trade = next(f for f in rf.FEEDS if f["kind"] == "news")
        self.trade = trade
        self.sec1 = _bi("w_cnbc_top", "SEC proposes new rules for crypto custody", "https://www.cnbc.com/2026/12/sec-crypto.html",
                        "The Securities and Exchange Commission proposed rules.", hours_ago=3, kind="news", cluster="c1")
        self.sec2 = _bi("w_bbc_biz", "SEC proposes crypto custody rules for advisers", "https://www.bbc.co.uk/news/business-1",
                        hours_ago=2, kind="news", cluster="c1")
        _bi("w_cnbc_top", "Apple shares rise after earnings beat", "https://www.cnbc.com/2026/12/apple.html", hours_ago=1, kind="news")
        self.eiopa = _bi(trade["id"], "EIOPA consults on insurance capital requirements", "https://example.org/eiopa", hours_ago=5, kind="news")
        _bi("sec_press", "SEC Charges Adviser With Fraud", "https://www.sec.gov/news/press-release/2026-77", hours_ago=1, kind="policy")
        self.old = _bi("w_cnbc_fin", "FCA fines bank over anti-money laundering failings", "https://www.cnbc.com/2026/11/fca.html",
                       hours_ago=100, kind="news")
        self.cvm = _nf("valor", "CVM abre consulta pública sobre fundos de investimento", "https://valor.globo.com/x/cvm-consulta",
                       "A Comissão de Valores Mobiliários abriu audiência.", hours_ago=4)
        _nf("bcb_notas", "BC divulga nota sobre regulação de pagamentos", "https://www.bcb.gov.br/nota/1", hours_ago=4)

    def test_news_rows_are_story_shaped_and_ranked(self):
        out = regs.h_news({})
        self.assertEqual(set(out), {"items", "as_of", "hours"})
        self.assertEqual(out["hours"], 48)
        items = out["items"]
        keys = [i["key"] for i in items]
        self.assertEqual(set(keys), {self.sec1, self.eiopa, self.cvm})  # one row per story; no non-regulatory, official or old row
        for i in items:
            self.assertTrue(PRESS_KEYS <= set(i), i)
            self.assertEqual(i["cats"][0], "regulation")
            self.assertTrue(i["regulators"])
            self.assertFalse(any(k.startswith("_") for k in i))
        sec = next(i for i in items if i["key"] == self.sec1)
        self.assertEqual((sec["publisher"], sec["code"], sec["group"], sec["source"], sec["outlets"]), ("CNBC", "CNBC", "press", "bi", 2))
        self.assertEqual(sec["others"], [{"publisher": "BBC", "title": "SEC proposes crypto custody rules for advisers",
                                          "url": "https://www.bbc.co.uk/news/business-1"}])
        self.assertEqual(sec["regulators"], ["SEC"])
        self.assertIn("crypto", sec["areas"])
        self.assertTrue(sec["published_at"].endswith("Z") and sec["collected_at"].endswith("Z"))
        cvm = next(i for i in items if i["key"] == self.cvm)
        self.assertEqual((cvm["publisher"], cvm["code"], cvm["source"], cvm["topics"]), ("Valor", "VE", "news", ["regulacao"]))
        trade = next(i for i in items if i["key"] == self.eiopa)
        self.assertEqual((trade["group"], trade["code"]), ("trade", self.trade["code"]))
        self.assertEqual([i["score"] for i in items], sorted((i["score"] for i in items), reverse=True))
        self.assertIsNotNone(out["as_of"])

    def test_window_query_and_limit(self):
        self.assertIn(self.old, [i["key"] for i in regs.h_news({"hours": "168"})["items"]])
        self.assertEqual(regs.h_news({"hours": "9999"})["hours"], 168)
        self.assertEqual([i["key"] for i in regs.h_news({"q": "cvm"})["items"]], [self.cvm])
        self.assertNotIn(self.sec1, [i["key"] for i in regs.h_news({"q": "-crypto"})["items"]])
        self.assertEqual(len(regs.h_news({"limit": "1"})["items"]), 1)

    def test_switched_off_outlet_and_history_free(self):
        newspages.set_enabled("w_bbc_biz", False)
        regs._press_cache.clear()
        sec = next(i for i in regs.h_news({})["items"] if i["key"] == self.sec1)
        self.assertEqual(sec["outlets"], 1)
        with ai_exposure.model_call(False):
            sec = next(i for i in regs.h_news({})["items"] if i["key"] == self.sec1)
            self.assertEqual(sec["outlets"], 2)

    def test_home_top_and_coverage(self):
        h = regs.h_home({})
        self.assertEqual({p["key"] for p in h["top"]}, {self.sec1, self.eiopa, self.cvm})
        r = row(F_SEC, "SEC proposes rules on crypto custody of client assets", "cov1", hours_ago=5)
        regs.save_rows(F_SEC, [r])
        cov = regs.h_item({}, r["key"])["coverage"]
        self.assertEqual([c["key"] for c in cov], [self.sec1])
        self.assertEqual(cov[0]["outlets"], 2)
        r2 = row(F_ESMA, "ESMA statement on crypto custody", "cov2", hours_ago=5)
        regs.save_rows(F_ESMA, [r2])
        self.assertEqual(regs.h_item({}, r2["key"])["coverage"], [])  # the stories name the SEC, not ESMA


# ------------------------------------------------------------------ API documentation and route table

class RouteTableTest(unittest.TestCase):
    def test_apidoc_audit(self):
        self.assertEqual(apidoc.audit([regs]), [])
        it = apidoc.describe("GET", r"^/api/regs/items$", regs.h_items)
        self.assertTrue({"region", "jur", "reg", "type", "area", "stage", "q", "from", "to", "days", "sort", "limit", "offset", "facets",
                         "sub", "refresh"} <= set(it["query"]), it["query"])

    def test_patterns(self):
        get = {p: fn for p, fn in regs.ROUTES_GET}
        self.assertEqual(set(get), {r"^/api/regs/meta$", r"^/api/regs/home$", r"^/api/regs/items$", r"^/api/regs/news$",
                                    r"^/api/regs/item/([0-9a-f]{20})$", r"^/api/regs/calendar$", r"^/api/regs/matrix$",
                                    r"^/api/regs/subs$", r"^/api/regs/feeds$"})
        self.assertTrue(re.match(r"^/api/regs/item/([0-9a-f]{20})$", "/api/regs/item/" + "a1" * 10))
        post = dict(regs.ROUTES_POST)
        self.assertTrue(re.match(next(p for p in post if "feeds" in p), "/api/regs/feeds/bi:sec_press"))
        for fn in [*get.values(), *post.values()]:
            self.assertTrue((fn.__doc__ or "").strip(), fn.__name__)


if __name__ == "__main__":
    unittest.main()
