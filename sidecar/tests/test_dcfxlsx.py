import _isolation  # noqa: F401

# dcfxlsx: the DCF workbook reproduces dcf.py. The file is read back from its bytes (zip + XML) and its formulas are
# computed by a small evaluator below (cell references across sheets, + − * / ^, comparisons, parentheses, SUM, MIN,
# MAX, IF, NA, EDATE), then compared with dcf.evaluate for several input sets: value per share, EV and every
# sensitivity cell. Also: no formula points at an empty cell, every hard-coded input is styled as one, the route answers
# bytes with the xlsx type and filename. Offline (toy data, no network).

import io
import json
import math
import re
import unittest
import zipfile
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from personalbb_worker import dcf, dcfxlsx, wacc
from personalbb_worker.docviewer import Raw
from personalbb_worker.xlsxw import NS_MAIN, col_index

NS = {"m": NS_MAIN}
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
WHEN = datetime(2026, 11, 17, tzinfo=timezone.utc)
BLUE, YELLOW = "FF0000FF", "FFFFFF99"


def toy_base(financial: bool = False, shares: float | None = 100.0) -> dict:
    """Seven fiscal years growing 6% a year: EBIT 20%, D&A 5%, capex 7%, NWC 10% of revenue, 30% tax (as test_dcf)."""
    annual, rev = [], 1000.0
    for i, y in enumerate(range(2019, 2026)):
        if i:
            rev *= 1.06
        annual.append({"label": f"FY {y}", "kind": "FY", "doc": "DFP", "end": f"{y}-12-31", "versao": 1,
                       "available_at": f"{y + 1}-03-01", "escala": "MIL", "revenue": rev, "ebit": 0.20 * rev,
                       "da": 0.05 * rev, "capex": 0.07 * rev, "ebt": 0.18 * rev, "tax_exp": 0.18 * rev * 0.30,
                       "ni": 0.12 * rev, "ni_total": 0.12 * rev, "nwc": 0.10 * rev, "net_debt": 300.0, "gross_debt": 400.0,
                       "cash": 100.0, "minorities": 10.0, "nonop": 5.0, "equity": 800.0 * 1.08 ** i, "dividends": 0.06 * rev})
    dcf.derive(annual, None)
    last = annual[-1]
    return {"ticker": "TOY3", "market": "BR", "name": "Toy & <Co>", "sector": "Bancos" if financial else "Máquinas",
            "currency": "BRL", "financial": financial, "financial_reason": "setor CVM: Bancos" if financial else None,
            "annual": annual, "ltm": None, "shares": {"shares": shares, "source": "toy", "dt_refer": "2025-12-31"},
            "filings": [{"label": "FY 2025", "doc": "DFP", "dt_refer": "2025-12-31", "available_at": "2026-03-01"}],
            "units": dcf.msg("R$", "R$"), "sources": ["CVM DFP (toy)"], "notes": [], "errors": {},
            "balance": {"label": last["label"], "date": last["end"], **{k: last[k] for k in
                        ("net_debt", "minorities", "nonop", "equity", "gross_debt", "cash", "nwc")}},
            "asof": None, "built_at": "2026-01-01T00:00:00+00:00"}


def toy_wres() -> dict:
    v = {"rf": 10.5, "beta": 0.9, "erp": 5.5, "crp": 2.0, "kd": 13.0, "tax": 34.0, "e": 1800.0, "d": 400.0}
    res = wacc.compute(v["rf"], v["beta"], v["erp"], v["crp"], v["kd"], v["tax"], v["e"], v["d"], None)
    return {"result": res, "inputs": {k: {"value": x, "source": f"toy {k}", "date": "2026-06-30", "edited": False}
                                      for k, x in v.items()}}


# ------------------------------------------------------------------ reading the workbook back

class Book:
    def __init__(self, data: bytes):
        z = zipfile.ZipFile(io.BytesIO(data))
        wbx = ET.fromstring(z.read("xl/workbook.xml"))
        rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
        sst = []
        if "xl/sharedStrings.xml" in z.namelist():
            sst = ["".join(t.text or "" for t in si.iter(f"{{{NS_MAIN}}}t")) for si in ET.fromstring(z.read("xl/sharedStrings.xml"))]
        st = ET.fromstring(z.read("xl/styles.xml"))
        fonts = [(f.find("m:color", NS).get("rgb") if f.find("m:color", NS) is not None else None) for f in st.find("m:fonts", NS)]
        fills = []
        for f in st.find("m:fills", NS):
            fg = f.find("m:patternFill/m:fgColor", NS)
            fills.append(fg.get("rgb") if fg is not None else None)
        xfs = [(fonts[int(x.get("fontId"))], fills[int(x.get("fillId"))]) for x in st.find("m:cellXfs", NS)]
        self.names = {n.get("name"): n.text for n in (wbx.find("m:definedNames", NS) or [])}
        self.cells: dict[str, dict[tuple[int, int], tuple[str, object]]] = {}
        self.style: dict[str, dict[tuple[int, int], tuple]] = {}
        for s in wbx.find("m:sheets", NS):
            name = s.get("name")
            x = ET.fromstring(z.read("xl/" + rels[s.get(f"{{{R_NS}}}id")]))
            cells, styles = {}, {}
            for c in x.iter(f"{{{NS_MAIN}}}c"):
                m = re.match(r"([A-Z]+)(\d+)$", c.get("r"))
                rc = (int(m.group(2)), col_index(m.group(1)))
                styles[rc] = xfs[int(c.get("s") or 0)]
                f, v, t = c.find("m:f", NS), c.find("m:v", NS), c.get("t")
                if f is not None:
                    cells[rc] = ("f", f.text)
                elif t == "s":
                    cells[rc] = ("v", sst[int(v.text)])
                elif t == "inlineStr":
                    cells[rc] = ("v", c.find("m:is/m:t", NS).text)
                elif t == "b":
                    cells[rc] = ("v", v.text == "1")
                elif v is not None:
                    cells[rc] = ("v", float(v.text))
            self.cells[name], self.style[name] = cells, styles


class NA(Exception):
    pass


class EmptyRef(Exception):
    pass


TOKEN = re.compile(r"""\s*(?:
    (?P<num>\d+(?:\.\d*)?(?:[eE][+-]?\d+)?)
  | (?P<str>"(?:[^"]|"")*")
  | (?P<func>[A-Z][A-Z0-9.]*)\(
  | (?P<ref>(?:(?:'(?:[^']|'')+'|[A-Za-z_][A-Za-z0-9_.]*)!)?\$?[A-Z]{1,3}\$?\d+(?::\$?[A-Z]{1,3}\$?\d+)?)
  | (?P<bool>TRUE|FALSE)
  | (?P<op><>|<=|>=|[-+*/^=<>&(),])
)""", re.X)


def tokenize(s: str) -> list[tuple[str, str]]:
    out, i = [], 0
    while i < len(s):
        if s[i].isspace():
            i += 1
            continue
        m = TOKEN.match(s, i)
        if not m or m.end() == i:
            raise SyntaxError(f"token at {s[i:]!r}")
        kind = m.lastgroup
        out.append((kind, m.group(kind)))
        i = m.end()
    return out


class Parser:
    """Excel precedence: comparison < & < + − < * / < ^ < unary minus."""

    def __init__(self, text: str, sheet: str):
        self.toks, self.i, self.sheet = tokenize(text), 0, sheet

    def peek(self):
        return self.toks[self.i] if self.i < len(self.toks) else (None, None)

    def take(self, val=None):
        t = self.peek()
        if val is not None and t[1] != val:
            raise SyntaxError(f"expected {val}, got {t}")
        self.i += 1
        return t

    def parse(self):
        e = self.comparison()
        if self.i != len(self.toks):
            raise SyntaxError(f"trailing {self.toks[self.i:]}")
        return e

    def _binary(self, sub, ops):
        left = sub()
        while self.peek()[0] == "op" and self.peek()[1] in ops:
            op = self.take()[1]
            left = ("bin", op, left, sub())
        return left

    def comparison(self):
        return self._binary(self.concat, ("=", "<>", "<", ">", "<=", ">="))

    def concat(self):
        return self._binary(self.additive, ("&",))

    def additive(self):
        return self._binary(self.mult, ("+", "-"))

    def mult(self):
        return self._binary(self.power, ("*", "/"))

    def power(self):
        return self._binary(self.unary, ("^",))

    def unary(self):
        if self.peek() in (("op", "-"), ("op", "+")):
            op = self.take()[1]
            return ("neg", self.unary()) if op == "-" else self.unary()
        return self.primary()

    def primary(self):
        kind, val = self.take()
        if kind == "num":
            return ("const", float(val))
        if kind == "str":
            return ("const", val[1:-1].replace('""', '"'))
        if kind == "bool":
            return ("const", val == "TRUE")
        if kind == "ref":
            return ("ref", *split_ref(val, self.sheet))
        if kind == "func":
            args = []
            if self.peek() != ("op", ")"):
                args.append(self.comparison())
                while self.peek() == ("op", ","):
                    self.take()
                    args.append(self.comparison())
            self.take(")")
            return ("call", val, args)
        if (kind, val) == ("op", "("):
            e = self.comparison()
            self.take(")")
            return e
        raise SyntaxError(f"unexpected {kind} {val}")


def split_ref(text: str, sheet: str) -> tuple[str, tuple[int, int], tuple[int, int]]:
    if "!" in text:
        sheet, text = text.rsplit("!", 1)
        if sheet.startswith("'"):
            sheet = sheet[1:-1].replace("''", "'")
    a, _, b = text.replace("$", "").partition(":")
    b = b or a
    p = lambda s: (int(re.search(r"\d+", s).group()), col_index(re.match(r"[A-Z]+", s).group()))  # noqa: E731
    return sheet, p(a), p(b)


def refs_of(node):
    if node[0] == "ref":
        yield node[1:]
    elif node[0] == "bin":
        yield from refs_of(node[2])
        yield from refs_of(node[3])
    elif node[0] == "neg":
        yield from refs_of(node[1])
    elif node[0] == "call":
        for a in node[2]:
            yield from refs_of(a)


def cells_in(rng_):
    _, (r1, c1), (r2, c2) = rng_
    return [(r, c) for r in range(r1, r2 + 1) for c in range(c1, c2 + 1)]


EPOCH = date(1899, 12, 30)


def edate(serial: float, months: float) -> float:
    d = EPOCH + timedelta(days=int(serial))
    m = d.month - 1 + int(months)
    y, m = d.year + m // 12, m % 12 + 1
    last = (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)).day
    return float((date(y, m, min(d.day, last)) - EPOCH).days)


class Evaluator:
    def __init__(self, book: Book):
        self.book, self.memo, self.ast = book, {}, {}

    def node(self, sheet, rc):
        key = (sheet, rc)
        if key not in self.ast:
            self.ast[key] = Parser(self.book.cells[sheet][rc][1], sheet).parse()
        return self.ast[key]

    def cell(self, sheet: str, rc: tuple[int, int]):
        key = (sheet, rc)
        if key in self.memo:
            if isinstance(self.memo[key], Exception):
                raise self.memo[key]
            return self.memo[key]
        kind, v = self.book.cells.get(sheet, {}).get(rc, (None, None))
        if kind is None:
            raise EmptyRef(f"{sheet}!{rc}")
        try:
            out = self.eval(self.node(sheet, rc), sheet) if kind == "f" else v
        except NA as e:
            self.memo[key] = e
            raise
        self.memo[key] = out
        return out

    def at(self, sheet: str, a1: str):
        m = re.match(r"\$?([A-Z]+)\$?(\d+)$", a1)
        return self.cell(sheet, (int(m.group(2)), col_index(m.group(1))))

    def values(self, node, sheet):
        if node[0] == "ref":
            return [self.cell(node[1], rc) for rc in cells_in(node[1:])]
        return [self.eval(node, sheet)]

    def eval(self, node, sheet):
        k = node[0]
        if k == "const":
            return node[1]
        if k == "ref":
            if node[2] != node[3]:
                raise SyntaxError("range outside a function")
            return self.cell(node[1], node[2])
        if k == "neg":
            return -num(self.eval(node[1], sheet))
        if k == "bin":
            op, a, b = node[1], self.eval(node[2], sheet), self.eval(node[3], sheet)
            if op in ("=", "<>", "<", ">", "<=", ">="):
                if isinstance(a, str) and isinstance(b, str):
                    a, b = a.lower(), b.lower()
                return {"=": a == b, "<>": a != b, "<": a < b, ">": a > b, "<=": a <= b, ">=": a >= b}[op]
            if op == "&":
                return f"{a}{b}"
            a, b = num(a), num(b)
            if op == "+":
                return a + b
            if op == "-":
                return a - b
            if op == "*":
                return a * b
            if op == "/":
                if b == 0:
                    raise ZeroDivisionError("#DIV/0!")
                return a / b
            if op == "^":
                return a ** b
        if k == "call":
            fn, args = node[1], node[2]
            if fn == "IF":  # lazy, like Excel
                cond = self.eval(args[0], sheet)
                if cond:
                    return self.eval(args[1], sheet)
                return self.eval(args[2], sheet) if len(args) > 2 else False
            if fn == "NA":
                raise NA("#N/A")
            vals = [v for a in args for v in self.values(a, sheet)]
            if fn == "SUM":
                return sum(num(v) for v in vals)
            if fn == "MIN":
                return min(num(v) for v in vals)
            if fn == "MAX":
                return max(num(v) for v in vals)
            if fn == "ABS":
                return abs(num(vals[0]))
            if fn == "EDATE":
                return edate(num(vals[0]), num(vals[1]))
            raise NotImplementedError(fn)
        raise SyntaxError(node)


def num(v):
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    if isinstance(v, (int, float)):
        return float(v)
    raise TypeError(f"#VALUE! ({v!r})")


# ------------------------------------------------------------------ the tests

def close(a, b, rel=1e-9):
    return math.isclose(a, b, rel_tol=rel, abs_tol=1e-9 * max(1.0, abs(b)))


class WorkbookCase(unittest.TestCase):
    def check(self, d: dict, lang: str = "pt"):
        wb, layout = dcfxlsx.build_workbook(d, lang, created=WHEN)
        book = Book(wb.save())
        ev = Evaluator(book)
        V = layout["valuation"]
        val = d["valuation"]
        self.assertTrue(close(ev.at("Valuation", V["ps"]), val["per_share"]), (ev.at("Valuation", V["ps"]), val["per_share"]))
        self.assertTrue(abs(ev.at("Valuation", V["diff"])) < 1e-9 * max(1, abs(val["per_share"])))
        if d["model"] == "fcff":
            self.assertTrue(close(ev.at("Valuation", V["ev"]), val["ev"]))
            self.assertTrue(close(ev.at("Valuation", V["equity"]), val["equity"]))
            self.assertTrue(close(ev.at("Valuation", V["sum_pv"]), val["sum_pv"]))
            self.assertTrue(close(ev.at("Valuation", V["pv_tv"]), val["pv_tv"]))
            self.assertTrue(close(ev.at("Valuation", V["upside"]) * 100, val["upside"]))
            # each projected FCFF and PV, year by year
            R, cols = layout["fcf_rows"], layout["fcf_cols"]
            for p, col in zip(d["projection"], cols):
                self.assertTrue(close(ev.cell("FCF", (R["fcff"], col)), p["fcff"]))
                self.assertTrue(close(ev.cell("FCF", (R["pv"], col)), p["pv"]))
                self.assertTrue(close(ev.cell("FCF", (R["frac"], col)), p["frac"]))
        else:
            self.assertTrue(close(ev.at("Valuation", V["value"]), val["value"]))
            self.assertTrue(close(ev.at("Valuation", V["ddm_ps"]), val["ddm_per_share"]))
        # sensitivity grids: every cell the app computed
        checked = 0
        for key, (r0, c0, _hdr) in layout["grids"].items():
            grid = d["sensitivity"][key]["values"]
            for i, row in enumerate(grid):
                for j, x in enumerate(row):
                    got = ev.cell("Sensitivity", (r0 + i, c0 + j))
                    if x is None:
                        self.assertEqual(got, "n/a")
                    else:
                        self.assertTrue(close(got, x), (key, i, j, got, x))
                        checked += 1
        self.assertGreaterEqual(checked, 3)
        self.no_empty_refs(book)
        self.inputs_styled(book)
        return book, layout, ev

    def no_empty_refs(self, book: Book):
        n = 0
        for sheet, cells in book.cells.items():
            for rc, (kind, text) in cells.items():
                if kind != "f":
                    continue
                for r in refs_of(Parser(text, sheet).parse()):
                    for x in cells_in(r):
                        self.assertIn(x, book.cells.get(r[0], {}), f"{sheet}!{rc} → {r[0]}!{x} is empty")
                        n += 1
        self.assertGreater(n, 50)

    def inputs_styled(self, book: Book):
        # every hard-coded value a formula reads is an input: blue font (sourced data), yellow fill when an assumption
        for sheet, cells in book.cells.items():
            for rc, (kind, text) in cells.items():
                if kind != "f":
                    continue
                for r in refs_of(Parser(text, sheet).parse()):
                    for x in cells_in(r):
                        if book.cells[r[0]][x][0] == "v":
                            self.assertEqual(book.style[r[0]][x][0], BLUE, f"{r[0]}!{x} read by {sheet}!{rc} is not styled as an input")
        a = book.cells["Assumptions"]
        yellow = 0
        for rc, (kind, v) in a.items():
            font, fill = book.style["Assumptions"][rc]
            if kind == "f":
                self.assertNotEqual(font, BLUE, f"formula Assumptions!{rc} styled as an input")
                self.assertNotEqual(fill, YELLOW)
            elif isinstance(v, (float, bool)):
                self.assertEqual(font, BLUE, f"Assumptions!{rc} = {v} is not styled as an input")
            if fill == YELLOW:
                self.assertEqual(kind, "v")
                yellow += 1
        self.assertGreater(yellow, 10)


class FcffTest(WorkbookCase):
    def test_whole_years_explicit_wacc(self):
        A = dcf.parse_assumptions({"a": json.dumps({"wacc": 12, "g": 4})})
        d = dcf.evaluate(toy_base(), A, None, {"price": 10.0, "source": "toy", "date": "2025-12-30"}, today=date(2025, 12, 31))
        book, layout, ev = self.check(d)
        self.assertEqual(len(d["sensitivity"]["wacc_exit"]["values"][0]), 5)
        # the explicit WACC is one input cell, and the defined names point at real cells
        self.assertIn("WACC", book.names)
        for name in ("WACC", "TerminalGrowth", "ExitMultiple", "NetDebt", "Shares", "SharePrice", "ValuePerShare", "EnterpriseValue"):
            sheet, a1 = book.names[name].split("!")
            self.assertIsNotNone(ev.at(sheet, a1))
        sheet, a1 = book.names["WACC"].split("!")
        self.assertTrue(close(ev.at(sheet, a1), 0.12))
        notes = [v for (k, v) in book.cells["Notes"].values()]
        self.assertTrue(any("Não é recomendação" in str(x) for x in notes))
        self.assertTrue(any("PersonalBB" in str(x) and "2026-11-17" in str(x) for x in notes))

    def test_stub_components_scenario_exit(self):
        """WACC built from its components, a stub first year, the bull scenario's shifts, exit-multiple terminal value,
        no mid-year, 7 years, a typed growth fade and a base year without reported working capital."""
        b = toy_base()
        b["annual"][-1]["nwc"] = None
        A = dcf.parse_assumptions({"a": json.dumps({"scenario": "bull", "tv": "exit", "mid": False, "years": 7,
                                                     "growth": "12:5", "shifts": {"bull": {"wacc": -0.5, "exit": 1.0}}})})
        d = dcf.evaluate(b, A, toy_wres(), {"price": 25.0, "source": "toy", "date": "2026-08-14"}, today=date(2026, 8, 14))
        self.assertTrue(0 < d["projection"][0]["frac"] < 1)
        self.assertFalse(d["inputs"]["wacc"]["edited"])
        book, layout, ev = self.check(d, "en")
        # WACC is a formula of its components on Assumptions
        sheet, a1 = book.names["WACC"].split("!")
        self.assertEqual(book.cells[sheet][(int(a1.split("$")[2]), 2)][0], "f")
        self.assertTrue(close(ev.at(sheet, a1), d["valuation"]["wacc"] / 100))
        self.assertEqual(ev.at("Valuation", layout["valuation"]["method"]), "exit")

    def test_ltm_base_and_gordon_mid(self):
        b = toy_base()
        ltm = {**b["annual"][-1], "label": "LTM 2T26", "kind": "LTM", "doc": "ITR", "end": "2026-06-30",
               "revenue": b["annual"][-1]["revenue"] * 1.04, "nwc": b["annual"][-1]["nwc"] * 1.1}
        b["ltm"] = ltm
        dcf.derive(b["annual"], ltm)
        A = dcf.parse_assumptions({"a": json.dumps({"g": 3.5, "scenario": "bear"})})
        d = dcf.evaluate(b, A, toy_wres(), {"price": 12.0, "source": "toy", "date": "2026-11-03"}, today=date(2026, 11, 3))
        self.assertEqual(d["settings"]["base"], "ltm")
        self.check(d)

    def test_missing_valuation_refused(self):
        b = toy_base(shares=None)
        A = dcf.parse_assumptions({"a": json.dumps({"g": 4})})
        d = dcf.evaluate(b, A, None, {"price": 10.0}, today=date(2025, 12, 31))  # no WACC → no valuation
        with self.assertRaises(LookupError):
            dcfxlsx.build(d)


class RimTest(WorkbookCase):
    def test_bank(self):
        A = dcf.parse_assumptions({"a": json.dumps({"ke": 14, "g": 5, "roe": "18:15"})})
        d = dcf.evaluate(toy_base(financial=True), A, None, {"price": 9.0, "source": "toy"}, today=date(2025, 12, 31))
        self.assertEqual(d["model"], "rim")
        self.check(d)

    def test_bank_components_and_scenario(self):
        A = dcf.parse_assumptions({"a": json.dumps({"g": 4.5, "scenario": "bull", "years": 6})})
        d = dcf.evaluate(toy_base(financial=True), A, toy_wres(), {"price": 9.0, "source": "toy"}, today=date(2025, 12, 31))
        self.assertFalse(d["inputs"]["ke"]["edited"])
        book, _, _ = self.check(d, "en")
        sheet, a1 = book.names["CostOfEquity"].split("!")
        self.assertTrue(close(Evaluator(book).at(sheet, a1), d["valuation"]["ke"] / 100))


class RouteTest(unittest.TestCase):
    def test_route_returns_xlsx(self):
        A = dcf.parse_assumptions({"a": json.dumps({"wacc": 12, "g": 4})})
        d = dcf.evaluate(toy_base(), A, None, {"price": 10.0, "source": "toy"}, today=date(2025, 12, 31))
        with mock.patch.object(dcf, "calc", return_value=d) as calc:
            out = dcfxlsx.h_xlsx({"a": json.dumps({"wacc": 12}), "lang": "en"}, "toy3")
        calc.assert_called_once()
        self.assertIsInstance(out, Raw)
        self.assertEqual(out.content_type, dcfxlsx.XLSX_CT)
        self.assertEqual(out.headers["Content-Disposition"], 'attachment; filename="dcf_model_TOY3.xlsx"')
        self.assertTrue(out.body.startswith(b"PK"))
        Book(out.body)
        import re as _re
        pat = dcfxlsx.ROUTES_GET[0][0]
        self.assertTrue(_re.match(pat, "/api/dcf/PETR4/xlsx"))
        for other in (r"^/api/dcf/([A-Za-z0-9.\-]+)/calc$", r"^/api/dcf/([A-Za-z0-9.\-]+)/cases$", r"^/api/dcf/([A-Za-z0-9.\-]+)$"):
            self.assertIsNone(_re.match(other, "/api/dcf/PETR4/xlsx"))
        self.assertEqual(dcfxlsx.filename("brk.b"), "dcf_model_BRK.B.xlsx")


class EvaluatorSelfTest(unittest.TestCase):
    def test_precedence(self):
        b = Book.__new__(Book)
        b.cells = {"S": {(1, 1): ("v", 2.0), (1, 2): ("f", "-A1^2"), (1, 3): ("f", "2^-A1*3"), (1, 4): ("f", "1+2*3-4/2"),
                         (1, 5): ("f", 'IF(A1>1,"y",NA())'), (1, 6): ("f", "EDATE(46022,12)"), (1, 7): ("f", "SUM(A1:A1,3)")}}
        ev = Evaluator(b)
        self.assertEqual(ev.cell("S", (1, 2)), 4.0)   # Excel: unary minus binds before ^
        self.assertEqual(ev.cell("S", (1, 3)), 0.75)
        self.assertEqual(ev.cell("S", (1, 4)), 5.0)
        self.assertEqual(ev.cell("S", (1, 5)), "y")
        self.assertEqual(ev.cell("S", (1, 6)), float((date(2026, 12, 31) - EPOCH).days))
        self.assertEqual(ev.cell("S", (1, 7)), 5.0)
        self.assertEqual(edate((date(2024, 2, 29) - EPOCH).days, 12), float((date(2025, 2, 28) - EPOCH).days))


if __name__ == "__main__":
    unittest.main()
