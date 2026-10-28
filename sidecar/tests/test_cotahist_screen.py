"""Tests for sources/cotahist.py and screen.py (stdlib unittest only).

Isolation: config.py creates directories and store.py binds its sqlite path at
import time from these env vars, so they MUST be set before importing the
package. Everything lives in a throwaway temp dir.
"""

from _isolation import TMP as _TMP  # noqa: F401  (must precede package import)

import io  # noqa: E402
import json  # noqa: E402
import unittest  # noqa: E402
import zipfile  # noqa: E402

from personalbb_worker import screen, store  # noqa: E402
from personalbb_worker.sources import cotahist  # noqa: E402



def _clear_tables():
    conn = store.db()
    for t in ("price_bar", "security", "screen_metric"):
        conn.execute(f"DELETE FROM {t}")
    conn.commit()


# --------------------------------------------------------------------------
# COTAHIST synthetic records
# --------------------------------------------------------------------------

def make_record(typ="01", date="20240102", codbdi="02", ticker="PETR4", tpmerc="010",
                name="PETROBRAS", especi="PN", open_=3000, high=3100, low=2900, close=3050,
                trades=120, qty=5000, volume=15250000, fatcot=1, isin="BRPETRACNPR6") -> bytes:
    """Build one 245-byte record. Prices/volume are integers (2 implied decimals)."""
    buf = bytearray(b" " * 245)

    def put(a, b, raw):
        data = raw.encode("latin-1")
        assert len(data) == b - a, (a, b, raw)
        buf[a:b] = data

    def txt(v, w):
        return v.ljust(w)[:w]

    def num(v, w):
        s = str(v).zfill(w)
        assert len(s) == w, (v, w)
        return s

    put(0, 2, typ)
    put(2, 10, date)
    put(10, 12, codbdi)
    put(12, 24, txt(ticker, 12))
    put(24, 27, tpmerc)
    put(27, 39, txt(name, 12))
    put(39, 49, txt(especi, 10))
    put(56, 69, num(open_, 13))
    put(69, 82, num(high, 13))
    put(82, 95, num(low, 13))
    put(108, 121, num(close, 13))
    put(147, 152, num(trades, 5))
    put(152, 170, num(qty, 18))
    put(170, 188, num(volume, 18))
    put(210, 217, num(fatcot, 7))
    put(230, 242, txt(isin, 12))
    assert len(buf) == 245
    return bytes(buf)


def make_header() -> bytes:
    buf = bytearray(b" " * 245)
    buf[0:2] = b"00"
    buf[2:15] = b"COTAHIST.2024"
    buf[15:23] = b"B3      "
    buf[23:31] = b"20241230"
    return bytes(buf)


def make_trailer(n=3) -> bytes:
    buf = bytearray(b" " * 245)
    buf[0:2] = b"99"
    buf[2:15] = b"COTAHIST.2024"
    buf[15:23] = b"B3      "
    buf[23:31] = b"20241230"
    buf[31:42] = str(n).zfill(11).encode()
    return bytes(buf)


def make_file(*records: bytes) -> bytes:
    return b"\r\n".join([make_header(), *records, make_trailer(len(records))]) + b"\r\n"


def make_zip(content: bytes, member="COTAHIST_A2024.TXT") -> bytes:
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(member, content)
    return bio.getvalue()


class ParseLinesTest(unittest.TestCase):
    def test_skips_header_trailer_short_and_blank(self):
        good = make_record()
        short = make_record()[:244]  # one byte too short, still starts with "01"
        lines = [make_header(), b"", short, good, make_trailer(), b"01"]
        out = list(cotahist.parse_lines(lines))
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["ticker"], "PETR4")

    def test_skips_non_01_type_even_if_long_enough(self):
        self.assertEqual(list(cotahist.parse_lines([make_record(typ="02")])), [])
        self.assertEqual(list(cotahist.parse_lines([make_record(typ="00")])), [])

    def test_market_filter_default_and_custom(self):
        recs = [make_record(ticker="PETR4", tpmerc="010"),
                make_record(ticker="PETR4F", tpmerc="020"),
                make_record(ticker="PETRA100", tpmerc="070")]
        default = [q["ticker"] for q in cotahist.parse_lines(recs)]
        self.assertEqual(default, ["PETR4", "PETR4F"])
        only010 = [q["ticker"] for q in cotahist.parse_lines(recs, markets=("010",))]
        self.assertEqual(only010, ["PETR4"])
        only070 = [q["market"] for q in cotahist.parse_lines(recs, markets=("070",))]
        self.assertEqual(only070, ["070"])

    def test_fields_and_implied_decimals(self):
        q = next(cotahist.parse_lines([make_record(
            date="20240315", codbdi="02", ticker="VALE3", name="VALE", especi="ON NM",
            open_=6850, high=6999, low=6801, close=6925, trades=777, qty=123456,
            volume=987654321, isin="BRVALEACNOR0")]))
        self.assertEqual(q["date"], "2024-03-15")
        self.assertEqual(q["codbdi"], "02")
        self.assertEqual(q["ticker"], "VALE3")
        self.assertEqual(q["market"], "010")
        self.assertEqual(q["name"], "VALE")
        self.assertEqual(q["especi"], "ON NM")
        self.assertAlmostEqual(q["open"], 68.50)
        self.assertAlmostEqual(q["high"], 69.99)
        self.assertAlmostEqual(q["low"], 68.01)
        self.assertAlmostEqual(q["close"], 69.25)
        self.assertEqual(q["trades"], 777)
        self.assertEqual(q["qty"], 123456)
        self.assertAlmostEqual(q["volume"], 9876543.21)
        self.assertEqual(q["isin"], "BRVALEACNOR0")

    def test_fatcot_divides_prices(self):
        q = next(cotahist.parse_lines([make_record(
            open_=123456, high=200000, low=100000, close=150000, fatcot=1000)]))
        self.assertAlmostEqual(q["open"], 1234.56 / 1000)
        self.assertAlmostEqual(q["high"], 2000.0 / 1000)
        self.assertAlmostEqual(q["low"], 1000.0 / 1000)
        self.assertAlmostEqual(q["close"], 1500.0 / 1000)

    def test_fatcot_zero_treated_as_one(self):
        q = next(cotahist.parse_lines([make_record(close=1234, fatcot=0)]))
        self.assertAlmostEqual(q["close"], 12.34)

    def test_fatcot_does_not_scale_volume(self):
        q = next(cotahist.parse_lines([make_record(volume=100000, fatcot=1000)]))
        self.assertAlmostEqual(q["volume"], 1000.0)

    def test_latin1_name_and_strip(self):
        q = next(cotahist.parse_lines([make_record(name="AÇO", ticker="X1")]))
        self.assertEqual(q["name"], "AÇO")
        self.assertEqual(q["ticker"], "X1")  # trailing spaces stripped

    def test_price_helper(self):
        self.assertAlmostEqual(cotahist._price(b"0000000012345", 1), 123.45)
        self.assertAlmostEqual(cotahist._price(b"0000000012345", 100), 1.2345)
        self.assertAlmostEqual(cotahist._price(b"0000000012345", 0), 123.45)


class ImportBytesTest(unittest.TestCase):
    def setUp(self):
        _clear_tables()

    def _sample(self) -> bytes:
        return make_file(
            make_record(date="20240102", ticker="PETR4", close=3050, isin="BRPETRACNPR6"),
            make_record(date="20240103", ticker="PETR4", close=3100, isin="BRPETRACNPR6"),
            make_record(date="20240103", ticker="VALE3", close=6925, isin="BRVALEACNOR0"),
            make_record(date="20240103", ticker="PETR4F", tpmerc="020", isin="BRPETRACNPR6"),
            make_record(date="20240104", ticker="PETRA100", tpmerc="070", isin="BRPETRACNPR6"),
            make_record(date="20240105", ticker="PETR4", typ="02"),
        )

    def _bars(self):
        return store.rows("SELECT * FROM price_bar ORDER BY ticker, date")

    def test_raw_bytes_writes_only_market_010(self):
        res = cotahist.import_bytes(self._sample(), "COTAHIST_A2024.TXT")
        self.assertEqual(res["file"], "COTAHIST_A2024.TXT")
        self.assertEqual(res["rows"], 3)
        self.assertEqual(res["tickers"], 2)
        self.assertEqual(res["first"], "2024-01-02")
        self.assertEqual(res["last"], "2024-01-03")
        self.assertTrue(res["ingested_at"])
        bars = self._bars()
        self.assertEqual([(b["ticker"], b["date"]) for b in bars],
                         [("PETR4", "2024-01-02"), ("PETR4", "2024-01-03"), ("VALE3", "2024-01-03")])
        self.assertNotIn("PETR4F", [b["ticker"] for b in bars])
        self.assertNotIn("PETRA100", [b["ticker"] for b in bars])

    def test_row_values(self):
        cotahist.import_bytes(make_file(make_record(
            date="20240102", ticker="PETR4", open_=3000, high=3100, low=2900, close=3050,
            trades=120, volume=15250000, isin="BRPETRACNPR6")))
        (b,) = self._bars()
        self.assertAlmostEqual(b["open"], 30.0)
        self.assertAlmostEqual(b["high"], 31.0)
        self.assertAlmostEqual(b["low"], 29.0)
        self.assertAlmostEqual(b["close"], 30.5)
        self.assertAlmostEqual(b["volume"], 152500.0)
        self.assertEqual(b["trades"], 120)
        self.assertEqual(b["isin"], "BRPETRACNPR6")
        self.assertEqual(b["source"], cotahist.SOURCE)
        self.assertTrue(b["ingested_at"])

    def test_zip_input(self):
        res = cotahist.import_bytes(make_zip(self._sample()), "COTAHIST_A2024.ZIP")
        self.assertEqual(res["file"], "COTAHIST_A2024.ZIP")
        self.assertEqual((res["rows"], res["tickers"]), (3, 2))
        self.assertEqual((res["first"], res["last"]), ("2024-01-02", "2024-01-03"))
        self.assertEqual(len(self._bars()), 3)

    def test_zip_and_raw_give_identical_rows(self):
        data = self._sample()
        cotahist.import_bytes(data)
        raw_rows = [{k: v for k, v in b.items() if k != "ingested_at"} for b in self._bars()]
        _clear_tables()
        cotahist.import_bytes(make_zip(data))
        zip_rows = [{k: v for k, v in b.items() if k != "ingested_at"} for b in self._bars()]
        self.assertEqual(raw_rows, zip_rows)

    def test_isin_backfill_only_where_null(self):
        conn = store.db()
        conn.execute("INSERT INTO security(id, ticker, isin, source, ingested_at) VALUES (?,?,?,?,?)",
                     ("BR:PETR4", "PETR4", None, "t", "now"))
        conn.execute("INSERT INTO security(id, ticker, isin, source, ingested_at) VALUES (?,?,?,?,?)",
                     ("BR:VALE3", "VALE3", "EXISTING0000", "t", "now"))
        conn.commit()
        cotahist.import_bytes(self._sample())
        isin = {r["ticker"]: r["isin"] for r in store.rows("SELECT ticker, isin FROM security")}
        self.assertEqual(isin["PETR4"], "BRPETRACNPR6")  # NULL -> filled
        self.assertEqual(isin["VALE3"], "EXISTING0000")  # existing preserved

    def test_backfill_does_not_create_securities(self):
        cotahist.import_bytes(self._sample())
        self.assertEqual(store.rows("SELECT * FROM security"), [])

    def test_blank_isin_does_not_overwrite_null(self):
        conn = store.db()
        conn.execute("INSERT INTO security(id, ticker, isin, source, ingested_at) VALUES (?,?,?,?,?)",
                     ("BR:ABCD3", "ABCD3", None, "t", "now"))
        conn.commit()
        cotahist.import_bytes(make_file(make_record(ticker="ABCD3", isin="")))
        row = store.one("SELECT isin FROM security WHERE ticker='ABCD3'")
        self.assertIsNone(row["isin"])

    def test_reimport_is_idempotent(self):
        data = self._sample()
        r1 = cotahist.import_bytes(data)
        r2 = cotahist.import_bytes(data)
        self.assertEqual(len(self._bars()), 3)
        self.assertEqual((r1["rows"], r1["tickers"]), (r2["rows"], r2["tickers"]))

    def test_reimport_replaces_values(self):
        cotahist.import_bytes(make_file(make_record(date="20240102", ticker="PETR4", close=3050)))
        cotahist.import_bytes(make_file(make_record(date="20240102", ticker="PETR4", close=3333)))
        bars = self._bars()
        self.assertEqual(len(bars), 1)
        self.assertAlmostEqual(bars[0]["close"], 33.33)

    def test_no_010_rows(self):
        res = cotahist.import_bytes(make_file(make_record(tpmerc="070")), "x.txt")
        self.assertEqual(res["rows"], 0)
        self.assertEqual(res["tickers"], 0)
        self.assertIsNone(res["first"])
        self.assertIsNone(res["last"])
        self.assertEqual(self._bars(), [])

    def test_empty_input(self):
        res = cotahist.import_bytes(b"")
        self.assertEqual(res["rows"], 0)
        self.assertEqual(res["file"], "")

    def test_lf_only_line_endings(self):
        data = b"\n".join([make_header(), make_record(), make_trailer()])
        self.assertEqual(cotahist.import_bytes(data)["rows"], 1)


# --------------------------------------------------------------------------
# screen
# --------------------------------------------------------------------------

YEAR = 2023


def add_metric(cd, name, metrics, year=YEAR, available_at="2024-03-01"):
    conn = store.db()
    conn.execute("INSERT INTO screen_metric(year, cd_cvm, name, metrics_json, available_at, source, ingested_at) "
                 "VALUES (?,?,?,?,?,?,?)", (year, cd, name, json.dumps(metrics), available_at, "t", "now"))
    conn.commit()


class TokenizeTest(unittest.TestCase):
    def test_basic(self):
        self.assertEqual(screen.tokenize("roe > 10"), ["roe", ">", "10"])

    def test_percent_and_decimals(self):
        self.assertEqual(screen.tokenize("roe>=10%"), ["roe", ">=", "10%"])
        self.assertEqual(screen.tokenize("x = 12.5"), ["x", "=", "12.5"])
        self.assertEqual(screen.tokenize("x = 12.5%"), ["x", "=", "12.5%"])

    def test_two_char_operators(self):
        self.assertEqual(screen.tokenize("a<=b"), ["a", "<=", "b"])
        self.assertEqual(screen.tokenize("a>=b"), ["a", ">=", "b"])
        self.assertEqual(screen.tokenize("a!=b"), ["a", "!=", "b"])
        self.assertEqual(screen.tokenize("a<b"), ["a", "<", "b"])

    def test_arith_and_parens_and_names(self):
        self.assertEqual(screen.tokenize("(a_1+b)*c/d-1"),
                         ["(", "a_1", "+", "b", ")", "*", "c", "/", "d", "-", "1"])

    def test_whitespace_and_keywords(self):
        self.assertEqual(screen.tokenize("  a   AND  not  b  "), ["a", "AND", "not", "b"])
        self.assertEqual(screen.tokenize(""), [])
        self.assertEqual(screen.tokenize("   "), [])

    def test_bad_characters(self):
        for bad in ("a $ b", "a ! b", "a & b", "1.5.2", "10 %", "a @ b"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                screen.tokenize(bad)


class ParserTest(unittest.TestCase):
    def parse(self, s):
        return screen.Parser(screen.tokenize(s)).parse()

    def test_percent_number(self):
        self.assertEqual(self.parse("10%"), ("num", 0.1))
        self.assertEqual(self.parse("7"), ("num", 7.0))

    def test_name_is_lowercased(self):
        self.assertEqual(self.parse("ROE"), ("name", "roe"))

    def test_and_binds_tighter_than_or(self):
        self.assertEqual(self.parse("a or b and c"),
                         ("or", ("name", "a"), ("and", ("name", "b"), ("name", "c"))))

    def test_parens_override(self):
        self.assertEqual(self.parse("(a or b) and c"),
                         ("and", ("or", ("name", "a"), ("name", "b")), ("name", "c")))

    def test_not_binds_tighter_than_and(self):
        self.assertEqual(self.parse("not a and b"),
                         ("and", ("not", ("name", "a")), ("name", "b")))
        self.assertEqual(self.parse("not not a"), ("not", ("not", ("name", "a"))))

    def test_mul_binds_tighter_than_add(self):
        self.assertEqual(self.parse("1 + 2 * 3"),
                         ("arith", "+", ("num", 1.0), ("arith", "*", ("num", 2.0), ("num", 3.0))))

    def test_left_assoc_subtraction(self):
        self.assertEqual(self.parse("8 - 3 - 2"),
                         ("arith", "-", ("arith", "-", ("num", 8.0), ("num", 3.0)), ("num", 2.0)))

    def test_unary_minus(self):
        self.assertEqual(self.parse("--a"), ("neg", ("neg", ("name", "a"))))

    def test_keyword_case_insensitive(self):
        self.assertEqual(self.parse("a AND b OR NOT c")[0], "or")

    def test_comparisons_collected_with_text(self):
        p = screen.Parser(screen.tokenize("roe > 10% and pl < 20"))
        p.parse()
        self.assertEqual([c[4] for c in p.comparisons], ["roe > 10%", "pl < 20"])

    def test_syntax_errors(self):
        for bad in ("", "roe >", "> 5", "(roe > 1", "roe > 1)", "roe > 1 > 2", "roe 1", "5x",
                    "roe and", "not", "()", "roe > 1 and and pl < 2", "a +"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.parse(bad)

    def test_names(self):
        self.assertEqual(screen.names(self.parse("a + 2 * b > c / 3 and not d")), {"a", "b", "c", "d"})
        self.assertEqual(screen.names(self.parse("1 < 2")), set())

    def test_evaluate_direct(self):
        t = self.parse("a + 2 * b > 10 and not c = 0")
        self.assertTrue(screen.evaluate(t, {"a": 4, "b": 4, "c": 1}))
        self.assertFalse(screen.evaluate(t, {"a": 4, "b": 4, "c": 0}))
        self.assertFalse(screen.evaluate(t, {"a": 1, "b": 1, "c": 1}))
        with self.assertRaises(screen.Missing):
            screen.evaluate(t, {"a": 4, "b": None, "c": 1})
        with self.assertRaises(screen.Missing):
            screen.evaluate(self.parse("1 / a > 0"), {"a": 0})

    def test_all_comparison_operators(self):
        m = {"x": 5}
        cases = {"x < 6": True, "x < 5": False, "x <= 5": True, "x > 4": True, "x > 5": False,
                 "x >= 5": True, "x = 5": True, "x = 6": False, "x != 6": True, "x != 5": False}
        for expr, want in cases.items():
            with self.subTest(expr=expr):
                self.assertEqual(screen.evaluate(self.parse(expr), m), want)


class RunTest(unittest.TestCase):
    def setUp(self):
        _clear_tables()
        add_metric("A", "Alfa", {"roe": 0.20, "pl": 10, "div": 0.05})
        add_metric("B", "Beta", {"roe": 0.05, "pl": 5, "div": 0.10})
        add_metric("C", "Gama", {"roe": None, "pl": 8, "div": 0.02})  # roe missing
        add_metric("D", "Delta", {"roe": 0.30, "pl": 0, "div": 0.0})
        add_metric("Z", "Other year", {"roe": 0.99, "pl": 1, "div": 0.5}, year=2022)

    def cds(self, res):
        return sorted(r["cd_cvm"] for r in res["results"])

    def test_basic_percent_comparison_exclude(self):
        res = screen.run("roe > 10%", YEAR)
        self.assertEqual(self.cds(res), ["A", "D"])
        self.assertEqual(res["universe"], 4)  # other year not counted
        self.assertEqual(res["matches"], 2)
        self.assertEqual(res["excluded_missing"], 1)  # C
        self.assertEqual(res["policy"], "exclude")
        self.assertEqual(res["year"], YEAR)
        self.assertEqual(res["expr"], "roe > 10%")
        self.assertEqual(res["coverage"], [{"criterion": "roe > 10%", "available": 3, "total": 4}])
        self.assertEqual(res["metrics"], ["div", "pl", "roe"])

    def test_basic_percent_comparison_fail(self):
        res = screen.run("roe > 10%", YEAR, policy="fail")
        self.assertEqual(self.cds(res), ["A", "D"])
        self.assertEqual(res["excluded_missing"], 0)  # C counted as failing, not excluded
        self.assertEqual(res["universe"], 4)
        self.assertEqual(res["coverage"][0]["available"], 3)

    def test_fail_policy_not_does_not_flip_missing_to_true(self):
        # With "fail" the missing company must not match even through `not`.
        res = screen.run("not roe > 10%", YEAR, policy="fail")
        self.assertEqual(self.cds(res), ["B"])
        res = screen.run("not roe > 10%", YEAR, policy="exclude")
        self.assertEqual(self.cds(res), ["B"])
        self.assertEqual(res["excluded_missing"], 1)

    def test_result_row_contents(self):
        res = screen.run("pl = 10", YEAR)
        (r,) = res["results"]
        self.assertEqual(r["cd_cvm"], "A")
        self.assertEqual(r["name"], "Alfa")
        self.assertEqual(r["available_at"], "2024-03-01")
        self.assertEqual(r["roe"], 0.20)

    def test_and_or_precedence(self):
        # roe>10% or (pl<6 and div>0.2): A,D true; B false (div .10); C -> missing roe.
        res = screen.run("roe > 10% or pl < 6 and div > 0.2", YEAR)
        self.assertEqual(self.cds(res), ["A", "D"])
        # (roe>10% or pl<6) and div>0.2 -> nobody has div > 0.2
        res = screen.run("(roe > 10% or pl < 6) and div > 0.2", YEAR)
        self.assertEqual(self.cds(res), [])

    def test_and_or_not_keywords_case_insensitive(self):
        res = screen.run("ROE > 10% AND NOT pl = 0", YEAR)
        self.assertEqual(self.cds(res), ["A"])

    def test_arithmetic_precedence_and_parens(self):
        self.assertEqual(self.cds(screen.run("pl + 2 * 3 = 16", YEAR)), ["A"])
        self.assertEqual(self.cds(screen.run("(pl + 2) * 3 = 36", YEAR)), ["A"])
        self.assertEqual(self.cds(screen.run("pl / 2 = 5", YEAR)), ["A"])
        self.assertEqual(self.cds(screen.run("-pl < -9", YEAR)), ["A"])
        self.assertEqual(self.cds(screen.run("pl - 2 - 3 = 5", YEAR)), ["A"])

    def test_division_by_zero_is_missing(self):
        res = screen.run("10 / pl > 1", YEAR)  # D has pl=0
        self.assertEqual(self.cds(res), ["B", "C"])
        self.assertEqual(res["excluded_missing"], 1)
        res = screen.run("10 / pl > 1", YEAR, policy="fail")
        self.assertEqual(self.cds(res), ["B", "C"])
        self.assertEqual(res["excluded_missing"], 0)

    def test_coverage_per_comparison(self):
        res = screen.run("roe > 10% and pl < 20 and div + roe > 0", YEAR)
        self.assertEqual(res["coverage"], [
            {"criterion": "roe > 10%", "available": 3, "total": 4},
            {"criterion": "pl < 20", "available": 4, "total": 4},
            {"criterion": "div + roe > 0", "available": 3, "total": 4},
        ])

    def test_coverage_unaffected_by_policy(self):
        a = screen.run("roe > 10%", YEAR, policy="exclude")["coverage"]
        b = screen.run("roe > 10%", YEAR, policy="fail")["coverage"]
        self.assertEqual(a, b)

    def test_coverage_for_constant_comparison(self):
        res = screen.run("1 < 2", YEAR)
        self.assertEqual(res["coverage"], [{"criterion": "1 < 2", "available": 4, "total": 4}])
        self.assertEqual(res["matches"], 4)

    def test_unknown_metric_raises(self):
        with self.assertRaises(ValueError) as cm:
            screen.run("foo > 1", YEAR)
        self.assertIn("foo", str(cm.exception))

    def test_syntax_errors_raise_value_error(self):
        for bad in ("roe >", "(roe > 1", "roe > 1 > 2", "roe $ 1", ""):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                screen.run(bad, YEAR)

    def test_empty_universe(self):
        res = screen.run("anything > 1", 1999)  # no rows -> unknown-metric check is skipped
        self.assertEqual(res["universe"], 0)
        self.assertEqual(res["results"], [])
        self.assertEqual(res["matches"], 0)
        self.assertEqual(res["metrics"], [])
        self.assertEqual(res["coverage"], [{"criterion": "anything > 1", "available": 0, "total": 0}])

    def test_year_filter(self):
        res = screen.run("roe > 90%", 2022)
        self.assertEqual(self.cds(res), ["Z"])

    def test_sort_ascending_descending_missing_last(self):
        res = screen.run("pl >= 0", YEAR, sort="-pl")
        self.assertEqual([r["cd_cvm"] for r in res["results"]], ["A", "C", "B", "D"])
        res = screen.run("pl >= 0", YEAR, sort="pl")
        self.assertEqual([r["cd_cvm"] for r in res["results"]], ["D", "B", "C", "A"])
        res = screen.run("pl >= 0", YEAR, sort="roe")  # ascending; None (C) last
        self.assertEqual([r["cd_cvm"] for r in res["results"]], ["B", "A", "D", "C"])
        res = screen.run("pl >= 0", YEAR, sort="-roe")  # descending; None (C) still last
        self.assertEqual([r["cd_cvm"] for r in res["results"]], ["D", "A", "B", "C"])

    def test_limit(self):
        res = screen.run("pl >= 0", YEAR, sort="-pl", limit=2)
        self.assertEqual([r["cd_cvm"] for r in res["results"]], ["A", "C"])
        self.assertEqual(res["matches"], 4)  # matches counts pre-limit

    def test_bare_metric_expression_truthiness(self):
        # No comparison: just truthiness of the value; no coverage entries.
        res = screen.run("div", YEAR, policy="fail")
        self.assertEqual(self.cds(res), ["A", "B", "C"])  # D has div=0.0
        self.assertEqual(res["coverage"], [])

    def test_fail_policy_or_uses_other_branch(self):
        res = screen.run("roe > 10% or div > 0.01", YEAR, policy="fail")
        self.assertIn("C", self.cds(res))

    def test_missing_handling_independent_of_operand_order(self):
        a = screen.run("pl < 0 and roe > 10%", YEAR, policy="exclude")["excluded_missing"]
        b = screen.run("roe > 10% and pl < 0", YEAR, policy="exclude")["excluded_missing"]
        self.assertEqual(a, b)


if __name__ == "__main__":
    unittest.main()
