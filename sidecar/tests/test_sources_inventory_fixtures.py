"""Source fixtures (C09): for each source family the parsing code is fed a success, an empty, a revision and an error
answer from sidecar/tests/fixtures/sources/<family>.json, offline. Everything is synthetic (invented numbers in the
documented shape of each provider's answer); nothing licensed is stored.

Case meaning
  success   a normal answer;
  empty     a valid answer with no data;
  revision  two successive answers for the same key, the second carrying a revised value (or a restated filing): the
            expectation lists which keys changed, appeared or vanished. {"na": reason} for live quotes that are
            overwritten and have no revision concept;
  error     a provider error or a malformed answer: either the exception the code raises (raises + match) or the
            degraded output it returns instead. Extra cases named error_* are run too.
Cases whose note says "characterisation" pin what the code does today, even where a SourceError would be nicer.
"""

from _isolation import TMP as _TMP  # noqa: F401  (must stay the first import: pins temp state/data dirs)

import builtins
import json
import tempfile
import time
import unittest
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from personalbb_worker import config, factset, net, sources_inventory as si, store
from personalbb_worker.sources import (altme, bcb, bls, cvm, crypto, defillama, ecb, edgar, eia, fiscaldata, forexfactory,
                                       fred, hyperliquid, kalshi, kraken, polygon, polymarket_gamma, tradingview_calendar,
                                       ust, worldbank, yahoo, apewisdom, stocktwits)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "sources"
MANDATORY = ("success", "empty", "revision", "error")


def _fixture_files() -> list[Path]:
    return sorted(FIXTURES.glob("*.json"))


def _load(path: Path) -> dict:
    return json.loads(path.read_text("utf-8"))


# ------------------------------------------------------------------ adapters: fixture input -> comparable output

def a_bls(inp, st):
    s = bls._check(inp["response"], inp["code"])
    freq, obs = bls.parse(s.get("data") or [])
    return {"freq": freq, "obs": obs, "points": {o["date"]: o["value"] for o in obs}}


def a_eia(inp, st):
    resp = eia._response(inp["payload"], inp["code"])
    freq, obs, _ = eia.parse(resp, inp["column"], inp["freq"])
    return {"freq": freq, "obs": obs, "points": {o["date"]: o["value"] for o in obs}}


def a_worldbank(inp, st):
    with mock.patch.object(worldbank, "get_json", return_value=inp["payload"]):
        _, rows = worldbank._wb("country/BRA/indicator/X", per_page=20000)
    out = worldbank.parse(rows)
    out["points"] = {d: v for d, v in out["obs"]}
    return out


def a_fiscaldata(inp, st):
    if inp["mode"] == "rows":
        with mock.patch.object(fiscaldata, "get_json", return_value=inp["payload"]):
            fiscaldata._rows("v2/accounting/od/debt_to_penny", {})
        return {}
    obs = fiscaldata.parse_debt(inp["rows"], inp["column"])
    return {"obs": obs, "points": {o["date"]: o["value"] for o in obs}}


def a_ecb(inp, st):
    rates, names = ecb.parse(inp["payload"])
    return {"rates": rates, "names": names, "points": {f"{c}@{d}": v for c, m in rates.items() for d, v in m.items()}}


def a_ust(inp, st):
    out = ust.parse(inp["text"])
    tenors = [[label, round(y, 6) if y is not None else None] for label, y in out["tenors"]]
    labels = [t[0] for t in tenors]
    return {"tenors": tenors, "rows": out["rows"],
            "points": {f"{d}|{labels[i]}": v for d, vals in out["rows"].items() for i, v in enumerate(vals)}}


def a_kraken(inp, st):
    rows = kraken.parse_ohlc(inp["payload"])
    return {"candles": rows, "points": {r[0]: r[4] for r in rows}}


def a_polygon(inp, st):
    if inp["mode"] == "get":
        with mock.patch.object(polygon, "_key", return_value="k"), mock.patch.object(polygon, "_slot"), \
                mock.patch.object(polygon, "get_json", return_value=inp["payload"]):
            polygon._get("/v2/aggs/ticker/X/range/1/day/2026-11-01/2026-11-30")
        return {}
    bars = polygon.parse_aggs(inp["payload"])
    return {"bars": bars, "points": {b[0]: b[4] for b in bars}}


def a_yahoo(inp, st):
    h = yahoo.parse_chart(inp["payload"], inp["symbol"])
    m = h["meta"]
    return {"bars": h["bars"], "dividends": h["dividends"], "splits": h["splits"], "currency": m["currency"],
            "price": m["price"], "price_date": m["price_date"], "points": {b[0]: b[6] for b in h["bars"]}}


def a_crypto(inp, st):
    since = datetime.now(timezone.utc) - timedelta(days=5)
    if inp["mode"] == "fetch":
        fn = crypto._coinbase if inp["venue"] == "coinbase" else crypto._binance
        with mock.patch.object(crypto, "get_json", return_value=inp["rows"]):
            rows = fn(inp["pair"], since)
        return {"candles": rows, "points": {r[0]: r[4] for r in rows}}
    sec_id = f"FIXTURE-{inp['pair']}.CRYPTO"
    conn = store.db()
    conn.execute("DELETE FROM price_bar WHERE ticker=?", (sec_id,))
    conn.execute("DELETE FROM kv WHERE k=?", (f"crypto:{inp['pair']}",))
    conn.commit()

    def venue(name):
        def fn(pair, since):
            if name in inp.get("fail", {}):
                raise net.SourceError(name, inp["fail"][name])
            return [tuple(r) for r in inp.get("serve", {}).get(name, [])]
        return fn
    with mock.patch.object(crypto, "_coinbase", venue("Coinbase")), mock.patch.object(crypto, "_binance", venue("Binance")), \
            mock.patch.object(crypto.kraken, "candles", venue("Kraken")):
        used = crypto.refresh(sec_id, inp["pair"])
    stored = [[r["date"], r["close"], r["source"]] for r in store.rows(
        "SELECT date, close, source FROM price_bar WHERE ticker=? ORDER BY date", (sec_id,))]
    return {"venue": used, "stored": stored}


def a_altme(inp, st):
    out = altme.parse(inp["raw"])
    return {**out, "points": {d: v for d, v in out["history"]}}


def a_defillama(inp, st):
    h = defillama.parse_history(inp["raw"])
    return {"history": h, "points": {d: v for d, v in h}}


def _val(x):
    return x["value"] if isinstance(x, dict) else x


def a_forexfactory(inp, st):
    evs = forexfactory.parse_xml(inp["xml"])
    return {"events": [{"at": e["at"], "date": e["date"], "country": e["country"], "title": e["title"], "impact": e["impact"],
                        "forecast": _val(e["forecast"]), "previous": _val(e["previous"]), "holiday": e["holiday"]} for e in evs],
            "points": {f"{e['title']}|{e['currency']}|{e['date']}|previous": _val(e["previous"]) for e in evs}}


def a_tradingview(inp, st):
    evs = tradingview_calendar.parse(inp["payload"])
    pts = {}
    for e in evs:
        pts[f"{e['id']}|actual"], pts[f"{e['id']}|previous"] = _val(e["actual"]), _val(e["previous"])
    return {"events": [{"id": e["id"], "at": e["at"], "country": e["country"], "title": e["title"], "importance": e["importance"],
                        "actual": _val(e["actual"]), "forecast": _val(e["forecast"]), "previous": _val(e["previous"]),
                        "unit": e["unit"]} for e in evs], "points": pts}


def a_kalshi(inp, st):
    e = kalshi.event(inp["event"])
    return {"question": e["question"], "series": e["series"], "kind": e["kind"], "volume": e["volume"],
            "outcomes": [{k: o[k] for k in ("id", "name", "price", "bid", "ask", "last", "change24")} for o in e["outcomes"]]}


def a_polymarket(inp, st):
    e = polymarket_gamma.event(inp["event"])
    return {"question": e["question"], "kind": e["kind"], "volume": e["volume"],
            "outcomes": [{k: o[k] for k in ("id", "name", "price", "bid", "ask", "token")} for o in e["outcomes"]]}


def a_hyperliquid(inp, st):
    out = {}
    if "markets" in inp:
        rows = hyperliquid.parse_markets(inp.get("dex", ""), inp["markets"])
        out["markets"] = [{k: r[k] for k in ("coin", "symbol", "mark", "funding_1h", "oi_usd", "delisted")} for r in rows]
    if "candles" in inp:
        out["candles"] = hyperliquid.parse_candles(inp["candles"])
    return out


def a_factset(inp, st):
    if inp["mode"] == "explain":
        raise factset._explain(net.SourceError(factset.SOURCE, f"HTTP {inp['status']}", inp["status"]))
    d = factset.parse_highlights(inp["body"])
    pts = {}
    for r in d["rows"]:
        for p, v in zip(d["periods"], r["values"]):
            pts[f"{r['key']}@{p['label']}"] = v
    for p in d["periods"]:
        pts[f"{p['label']}|kind"] = p["kind"]
    return {"currency": d["currency"], "no_coverage": d["no_coverage"],
            "periods": [{k: p[k] for k in ("label", "fy", "kind")} for p in d["periods"]],
            "rows": [{k: r[k] for k in ("key", "unit", "values")} for r in d["rows"]], "points": pts}


def _stored_series(module, prefix, inp, st, kv_key, fetch_patch):
    """Run module.series() for a store-backed source with its HTTP call replaced; the first call of a case starts from a
    clean series, the second finds the first one's rows and an expired cache (so the refetch path runs)."""
    sid = inp["series"]
    conn = store.db()
    if st["n"] == 0:
        conn.execute("DELETE FROM macro_obs WHERE series=?", (f"{prefix}:{sid}",))
        conn.execute("DELETE FROM kv WHERE k=?", (kv_key,))
        conn.commit()
    else:
        cur = store.kv_get(kv_key)
        parts = cur.split("|")
        store.kv_set(kv_key, "|".join([str(time.time() - 7 * 3600)] + parts[1:]))
    fail = inp.get("fail")
    if fail:
        patch = mock.patch.object(module, "get_json", side_effect=net.SourceError(module.SOURCE, fail["message"], fail["status"]))
    else:
        patch = mock.patch.object(module, "get_json", return_value=fetch_patch(inp["responses"][0]))
    with patch:
        out = module.series(sid, 30)
    return {"obs": out["obs"], "stale": out["stale"], "error": out["error"], "points": {o["date"]: o["value"] for o in out["obs"]}}


def a_fred(inp, st):
    with mock.patch.object(config, "FRED_API_KEY", "fixture-key"):
        return _stored_series(fred, "FRED", inp, st, f"fred:{inp['series']}", lambda r: r)


def a_bcb(inp, st):
    return _stored_series(bcb, "SGS", inp, st, f"sgs:{inp['series']}", lambda r: r)


def a_edgar(inp, st):
    if inp.get("fail"):
        side = net.SourceError(edgar.SOURCE, inp["fail"]["message"], inp["fail"]["status"])
        patch = mock.patch.object(edgar, "companyfacts", side_effect=side)
    else:
        patch = mock.patch.object(edgar, "companyfacts", return_value=(inp["facts"], {"fetched_at": "2026-11-10T00:00:00Z"}))
    with patch:
        s = edgar.statement(320193, inp["stmt"])
    values = {r["label"]: r["values"] for r in s["rows"]}
    pts = {f"{label}@{col}": v for label, vals in values.items() for col, v in vals.items()}
    if s["columns"]:
        pts["restated"] = s.get("restated")
    return {"columns": s["columns"], "restated": s.get("restated"), "values": values, "points": pts}


def a_cvm(inp, st):
    cd = cvm._norm_cvm(inp["cd_cvm"])
    conn = store.db()
    if st["n"] == 0:
        conn.execute("DELETE FROM fundamental_fact WHERE cd_cvm=?", (cd,))
        conn.execute("DELETE FROM fact_loaded WHERE cd_cvm=?", (cd,))
        conn.commit()
    fail = inp.get("fail")

    def doc_zip(doc, year):
        if fail or year != 2025:
            err = fail or {"status": 404, "message": "HTTP 404: Not Found"}
            raise net.SourceError("CVM", err["message"], err["status"])
        return zpath, {"fetched_at": f"2026-11-10T00:00:0{st['n']}Z"}

    with tempfile.TemporaryDirectory() as td:
        zpath = Path(td) / "dfp_cia_aberta_2025.zip"
        if not fail:
            with zipfile.ZipFile(zpath, "w") as z:
                z.writestr("dfp_cia_aberta_2025.csv", inp["files"]["index"].encode("latin-1"))
                z.writestr("dfp_cia_aberta_BPA_con_2025.csv", inp["files"]["BPA"].encode("latin-1"))
        with mock.patch.object(cvm, "_doc_zip", side_effect=doc_zip):
            if inp["mode"] == "load":
                cvm.load_facts(inp["cd_cvm"], "DFP", 2025)
                return {}
            r = cvm.periods(inp["cd_cvm"], "DFP", "BPA", 2025, n=2)
    values = {row["code"]: row["values"] for row in r["rows"]}
    pts = {f"{code}@{col}": v for code, vals in values.items() for col, v in vals.items()}
    pts.update({"versao": r["versao"], "restated": r["restated"], "available_at": r["available_at"]})
    return {"columns": r["columns"], "versao": r["versao"], "restated": r["restated"], "available_at": r["available_at"],
            "escala": r["escala"], "moeda": r["moeda"], "values": values, "points": pts}


def a_stocktwits(inp, st):
    if "trending" in inp:
        return {"trending": stocktwits.parse_trending(inp["trending"])}
    d = stocktwits.parse_stream(inp["payload"], inp.get("symbol"))
    return {"symbol": d["symbol"], "messages": d["messages"], "cursor": d["cursor"]}


def a_apewisdom(inp, st):
    d = apewisdom.parse_page(inp["payload"])
    return {"pages": d["pages"], "rows": d["rows"], "points": {r["ticker"]: r["mentions"] for r in d["rows"]}}


ADAPTERS = {
    "stocktwits": a_stocktwits, "apewisdom": a_apewisdom,
    "bls": a_bls, "eia": a_eia, "worldbank": a_worldbank, "fiscaldata": a_fiscaldata, "ecb": a_ecb, "ust": a_ust,
    "kraken": a_kraken, "polygon": a_polygon, "yahoo": a_yahoo, "crypto_exchanges": a_crypto, "altme": a_altme,
    "defillama": a_defillama, "forexfactory": a_forexfactory, "tradingview": a_tradingview, "kalshi": a_kalshi,
    "polymarket": a_polymarket, "hyperliquid": a_hyperliquid, "factset": a_factset, "fred": a_fred, "bcb": a_bcb,
    "edgar": a_edgar, "cvm": a_cvm,
}


# ------------------------------------------------------------------ driver

def _norm(x):
    """JSON round trip: tuples become lists, so adapter output compares with the fixture's JSON."""
    return json.loads(json.dumps(x))


def _same(a, b) -> bool:
    if isinstance(a, float) or isinstance(b, float):
        try:
            return a == b or abs(float(a) - float(b)) <= 1e-9 * max(1.0, abs(float(b)))
        except (TypeError, ValueError):
            return False
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    return a == b


def revision_diff(a: dict, b: dict) -> dict:
    return {"changed": {k: [a[k], b[k]] for k in a if k in b and a[k] != b[k]},
            "added": sorted(k for k in b if k not in a), "dropped": sorted(k for k in a if k not in b)}


def _exc(name: str):
    return net.SourceError if name == "SourceError" else getattr(builtins, name)


class FixtureStructureTest(unittest.TestCase):
    def test_every_file_is_complete(self):
        files = _fixture_files()
        self.assertGreaterEqual(len(files), 20, "the fixture families disappeared")
        for p in files:
            with self.subTest(family=p.stem):
                f = _load(p)
                self.assertEqual(f["family"], p.stem)
                self.assertTrue(f["origin"].startswith("synthetic"), "fixtures are synthetic or trimmed public samples")
                self.assertIn(p.stem, ADAPTERS, "a fixture family without an adapter is never run")
                for case in MANDATORY:
                    self.assertIn(case, f["cases"], f"{p.stem} has no {case} case")
                rev = f["cases"]["revision"]
                if "na" in rev:
                    self.assertGreater(len(rev["na"]), 20, "say why there is no revision case")
                else:
                    self.assertTrue({"first", "second", "expect"} <= rev.keys())
                for name, case in f["cases"].items():
                    if "na" in case:
                        continue
                    if name == "revision":
                        continue
                    self.assertIn("input", case, f"{p.stem}/{name}")
                    self.assertTrue("expect" in case or "raises" in case, f"{p.stem}/{name} asserts nothing")
                text = p.read_text("utf-8")
                for bad in ("api_key=", "apikey", "Authorization", "sk-ant-", "Bearer "):
                    self.assertNotIn(bad, text, f"{p.stem} looks like it holds a credential")

    def test_sources_and_functions_exist(self):
        for p in _fixture_files():
            f = _load(p)
            for sid in f["sources"]:
                self.assertIn(sid, si.INVENTORY, f"{p.stem}: unknown source {sid}")
                self.assertEqual(si.INVENTORY[sid].get("fixtures"), p.stem, f"inventory entry {sid} must name fixtures={p.stem}")
            import ast
            for fn in f["functions"]:
                rel, _, name = fn.partition(":")
                tree = ast.parse((Path(si.HERE) / rel).read_text("utf-8"))
                names = {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
                self.assertIn(name, names, f"{p.stem}: {fn} no longer exists")

    def test_inventory_fixture_claims_have_files(self):
        stems = {p.stem for p in _fixture_files()}
        for sid, e in si.INVENTORY.items():
            if e.get("fixtures"):
                self.assertIn(e["fixtures"], stems, f"{sid} claims fixtures that do not exist")
                self.assertIn(sid, _load(FIXTURES / f"{e['fixtures']}.json")["sources"])


class FixtureCasesTest(unittest.TestCase):
    def _run(self, family: str, name: str, case: dict):
        adapter = ADAPTERS[family]
        if "na" in case:
            return
        if name == "revision":
            st = {"n": 0}
            first = _norm(adapter(case["first"], st))
            st["n"] = 1
            second = _norm(adapter(case["second"], st))
            got = revision_diff(first["points"], second["points"])
            self.assertTrue(_same(got, case["expect"]), f"{family}/revision: {got} != {case['expect']}")
            return
        st = {"n": 0}
        if "raises" in case:
            with self.assertRaises(_exc(case["raises"]), msg=f"{family}/{name}") as cm:
                adapter(case["input"], st)
            self.assertIn(case["match"], str(cm.exception), f"{family}/{name}: wrong message")
            return
        out = _norm(adapter(case["input"], st))
        for key, want in case["expect"].items():
            self.assertIn(key, out, f"{family}/{name}: output has no {key}")
            self.assertTrue(_same(out[key], want), f"{family}/{name}/{key}: {out[key]!r} != {want!r}")

    def test_all_cases(self):
        for p in _fixture_files():
            f = _load(p)
            for name, case in f["cases"].items():
                with self.subTest(family=p.stem, case=name):
                    self._run(p.stem, name, case)


if __name__ == "__main__":
    unittest.main()
