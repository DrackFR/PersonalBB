"""xlsxw: a small XLSX (Office Open XML spreadsheet) writer on the standard library.

What it writes
  Workbook with several sheets; cells that are numbers, strings (shared-string table by default, or inline), booleans
  or formulas. Formulas are written without a cached value and the workbook asks for a full calculation on load
  (<calcPr fullCalcOnLoad="1"/>), so Excel and LibreOffice compute every formula when the file is opened.
  Styles: number format, bold / italic, font size and colour, solid fill, thin borders, horizontal / vertical
  alignment, wrap and indent — deduplicated into styles.xml. Column widths, frozen panes, merged cells, defined names
  (workbook or sheet scope), sheet tab colour, document properties (docProps/core.xml and app.xml).

Checks
  Sheet names follow Excel's rules (1–31 characters, none of []:*?/\\, no leading/trailing apostrophe, unique ignoring
  case, not "History"). Text with XML-illegal control characters, NaN/±Inf numbers and texts over Excel's 32,767
  characters are refused (ValueError) rather than written into a file Excel would repair.

Output is deterministic: members in a fixed order with a fixed timestamp (1980-01-01), so the same workbook gives the
same bytes (tests compare them). Colours are ARGB/RGB hex strings: they are file content, not UI tokens.

A1 helpers: col_letter(3) == "C", col_index("C") == 3, cell(7, 3) == "C7", cell(7, 3, True, True) == "$C$7",
parse_cell("$C$7") == (7, 3), rng(1, 1, 3, 2) == "A1:B3", ref("Free cash flow", 7, 3) == "'Free cash flow'!C7".
"""

from __future__ import annotations

import io
import math
import re
import zipfile
from dataclasses import dataclass
from datetime import date, datetime, timezone
from xml.sax.saxutils import escape as _xml_escape

MAX_ROWS = 1_048_576
MAX_COLS = 16_384
MAX_TEXT = 32_767
ZIP_TIME = (1980, 1, 1, 0, 0, 0)
EXCEL_EPOCH = date(1899, 12, 30)
_BAD_SHEET_CHARS = set("[]:*?/\\")
# XML 1.0 forbids C0 controls other than tab, LF, CR, lone surrogates and U+FFFE/U+FFFF.
_ILLEGAL_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff￾￿]")
_CELL_RX = re.compile(r"^\$?([A-Za-z]{1,3})\$?([0-9]{1,7})$")
_NAME_RX = re.compile(r"^[A-Za-z_\\][A-Za-z0-9_.\\]{0,254}$")

BUILTIN_FORMATS = {"General": 0, "0": 1, "0.00": 2, "#,##0": 3, "#,##0.00": 4, "0%": 9, "0.00%": 10,
                   "0.00E+00": 11, "mm-dd-yy": 14, "@": 49}

NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
XML_HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'


# ------------------------------------------------------------------ A1 helpers

def col_letter(col: int) -> str:
    """1 → "A", 27 → "AA"."""
    if not isinstance(col, int) or not 1 <= col <= MAX_COLS:
        raise ValueError(f"coluna fora do intervalo: {col} / column out of range: {col}")
    s = ""
    while col:
        col, r = divmod(col - 1, 26)
        s = chr(65 + r) + s
    return s


def col_index(letters: str) -> int:
    """"A" → 1, "AA" → 27."""
    if not letters or not letters.isalpha():
        raise ValueError(f"coluna inválida: {letters!r} / invalid column: {letters!r}")
    n = 0
    for ch in letters.upper():
        n = n * 26 + ord(ch) - 64
    if n > MAX_COLS:
        raise ValueError(f"coluna fora do intervalo: {letters} / column out of range: {letters}")
    return n


def cell(row: int, col: int, abs_row: bool = False, abs_col: bool = False) -> str:
    """(7, 3) → "C7"; absolute parts get a "$"."""
    if not isinstance(row, int) or not 1 <= row <= MAX_ROWS:
        raise ValueError(f"linha fora do intervalo: {row} / row out of range: {row}")
    return f"{'$' if abs_col else ''}{col_letter(col)}{'$' if abs_row else ''}{row}"


def abs_cell(row: int, col: int) -> str:
    return cell(row, col, True, True)


def parse_cell(a1: str) -> tuple[int, int]:
    """"$C$7" → (7, 3)."""
    m = _CELL_RX.match(a1 or "")
    if not m:
        raise ValueError(f"referência inválida: {a1!r} / invalid reference: {a1!r}")
    row = int(m.group(2))
    if not 1 <= row <= MAX_ROWS:
        raise ValueError(f"linha fora do intervalo: {a1} / row out of range: {a1}")
    return row, col_index(m.group(1))


def rng(r1: int, c1: int, r2: int, c2: int, absolute: bool = False) -> str:
    return f"{cell(r1, c1, absolute, absolute)}:{cell(r2, c2, absolute, absolute)}"


def quote_sheet(name: str) -> str:
    """A sheet name as it appears in a reference: quoted when it is not a plain identifier."""
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]*", name) and not re.fullmatch(r"[A-Za-z]{1,3}[0-9]+", name):
        return name
    return "'" + name.replace("'", "''") + "'"


def ref(sheet: str, row: int, col: int, abs_row: bool = False, abs_col: bool = False) -> str:
    """Cross-sheet reference: ("Free cash flow", 7, 3) → "'Free cash flow'!C7"."""
    return f"{quote_sheet(sheet)}!{cell(row, col, abs_row, abs_col)}"


def excel_date(d: date) -> int:
    """Serial day number of a date (1900 date system, as Excel and LibreOffice store it)."""
    if isinstance(d, datetime):
        d = d.date()
    return (d - EXCEL_EPOCH).days


def check_sheet_name(name: str) -> str:
    if not isinstance(name, str) or not 1 <= len(name) <= 31:
        raise ValueError("nome de planilha deve ter de 1 a 31 caracteres / sheet name must be 1 to 31 characters")
    if any(ch in _BAD_SHEET_CHARS for ch in name):
        raise ValueError(f"nome de planilha com caractere proibido ([]:*?/\\): {name!r} / sheet name has a forbidden character ([]:*?/\\): {name!r}")
    if name.startswith("'") or name.endswith("'"):
        raise ValueError("nome de planilha não pode começar nem terminar com apóstrofo / sheet name cannot start or end with an apostrophe")
    if _ILLEGAL_XML.search(name):
        raise ValueError("nome de planilha com caractere de controle / sheet name has a control character")
    if name.lower() == "history":
        raise ValueError("'History' é reservado pelo Excel / 'History' is reserved by Excel")
    return name


def check_text(s: str) -> str:
    if _ILLEGAL_XML.search(s):
        raise ValueError("texto com caractere de controle inválido em XML / text has a control character that is invalid in XML")
    if len(s) > MAX_TEXT:
        raise ValueError(f"texto acima de {MAX_TEXT} caracteres / text longer than {MAX_TEXT} characters")
    return s


def esc(s: str, attr: bool = False) -> str:
    check_text(s)
    out = _xml_escape(s)
    if attr:
        out = out.replace('"', "&quot;").replace("\n", "&#10;").replace("\r", "&#13;").replace("\t", "&#9;")
    return out


def _argb(c: str | None) -> str | None:
    if c is None:
        return None
    h = c.lstrip("#").upper()
    if not re.fullmatch(r"[0-9A-F]{6}|[0-9A-F]{8}", h):
        raise ValueError(f"cor inválida: {c!r} / invalid color: {c!r}")
    return h if len(h) == 8 else "FF" + h


def _num_text(x) -> str:
    if isinstance(x, bool):
        raise TypeError("booleano não é número / boolean is not a number")
    if isinstance(x, int):
        return str(x)
    x = float(x)
    if not math.isfinite(x):
        raise ValueError("número não finito (NaN/Inf) não cabe numa célula / non-finite number (NaN/Inf) does not fit in a cell")
    return repr(x)


# ------------------------------------------------------------------ values and styles

class Formula(str):
    """A formula, with or without the leading "=" (stored without it)."""

    def __new__(cls, text: str):
        text = str(text)
        if text.startswith("="):
            text = text[1:]
        if not text:
            raise ValueError("fórmula vazia / empty formula")
        check_text(text)
        return super().__new__(cls, text)


@dataclass(frozen=True)
class Style:
    num_fmt: str = "General"
    bold: bool = False
    italic: bool = False
    size: float | None = None
    color: str | None = None        # font colour, RGB or ARGB hex
    fill: str | None = None         # solid fill colour
    border: str | None = None       # None | "thin" (all sides) | "bottom" | "top" | "box-bottom-double"
    halign: str | None = None       # left | center | right
    valign: str | None = None       # top | center | bottom
    wrap: bool = False
    indent: int = 0

    def but(self, **kw) -> "Style":
        return Style(**{**self.__dict__, **kw})


DEFAULT = Style()


class _Styles:
    def __init__(self):
        self.fmts: dict[str, int] = {}
        self.fonts: list[tuple] = [(False, False, None, None)]
        self.fills: list[str | None] = [None, "gray125"]
        self.borders: list[str | None] = [None]
        self.xfs: list[tuple] = [(0, 0, 0, 0, None, None, False, 0)]
        self.index: dict[Style, int] = {DEFAULT: 0}

    def _fmt(self, f: str) -> int:
        if f in BUILTIN_FORMATS:
            return BUILTIN_FORMATS[f]
        if f not in self.fmts:
            check_text(f)
            self.fmts[f] = 164 + len(self.fmts)
        return self.fmts[f]

    @staticmethod
    def _slot(lst: list, item) -> int:
        if item not in lst:
            lst.append(item)
        return lst.index(item)

    def xf(self, s: Style | None) -> int:
        s = s or DEFAULT
        if s in self.index:
            return self.index[s]
        if s.halign not in (None, "left", "center", "right", "general", "fill", "justify"):
            raise ValueError(f"alinhamento inválido: {s.halign} / invalid alignment: {s.halign}")
        if s.valign not in (None, "top", "center", "bottom"):
            raise ValueError(f"alinhamento vertical inválido: {s.valign} / invalid vertical alignment: {s.valign}")
        if s.border not in (None, "thin", "bottom", "top", "box-bottom-double"):
            raise ValueError(f"borda inválida: {s.border} / invalid border: {s.border}")
        font = self._slot(self.fonts, (s.bold, s.italic, s.size, _argb(s.color)))
        fill = self._slot(self.fills, _argb(s.fill)) if s.fill else 0
        border = self._slot(self.borders, s.border) if s.border else 0
        key = (self._fmt(s.num_fmt), font, fill, border, s.halign, s.valign, s.wrap, int(s.indent))
        if key not in self.xfs:  # the same look spelled differently ("#0000ff" / "0000FF") shares one xf
            self.xfs.append(key)
        self.index[s] = self.xfs.index(key)
        return self.index[s]

    def xml(self) -> str:
        p = [XML_HEAD, f'<styleSheet xmlns="{NS_MAIN}">']
        if self.fmts:
            p.append(f'<numFmts count="{len(self.fmts)}">')
            p += [f'<numFmt numFmtId="{i}" formatCode="{esc(f, True)}"/>' for f, i in self.fmts.items()]
            p.append("</numFmts>")
        p.append(f'<fonts count="{len(self.fonts)}">')
        for bold, italic, size, color in self.fonts:
            p.append("<font>" + ("<b/>" if bold else "") + ("<i/>" if italic else "")
                     + f'<sz val="{_num_text(size or 11)}"/>' + (f'<color rgb="{color}"/>' if color else '<color theme="1"/>')
                     + '<name val="Calibri"/><family val="2"/><scheme val="minor"/></font>')
        p.append("</fonts>")
        p.append(f'<fills count="{len(self.fills)}">')
        for f in self.fills:
            if f is None:
                p.append('<fill><patternFill patternType="none"/></fill>')
            elif f == "gray125":
                p.append('<fill><patternFill patternType="gray125"/></fill>')
            else:
                p.append(f'<fill><patternFill patternType="solid"><fgColor rgb="{f}"/><bgColor indexed="64"/></patternFill></fill>')
        p.append("</fills>")
        p.append(f'<borders count="{len(self.borders)}">')
        for b in self.borders:
            sides = {"left": None, "right": None, "top": None, "bottom": None}
            if b == "thin":
                sides = {k: "thin" for k in sides}
            elif b == "bottom":
                sides["bottom"] = "thin"
            elif b == "top":
                sides["top"] = "thin"
            elif b == "box-bottom-double":
                sides.update(top="thin", bottom="double")
            p.append("<border>" + "".join(f'<{k} style="{v}"><color auto="1"/></{k}>' if v else f"<{k}/>"
                                          for k, v in sides.items()) + "<diagonal/></border>")
        p.append("</borders>")
        p.append('<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>')
        p.append(f'<cellXfs count="{len(self.xfs)}">')
        for fmt, font, fill, border, ha, va, wrap, indent in self.xfs:
            al = ""
            if ha or va or wrap or indent:
                al = ("<alignment" + (f' horizontal="{ha}"' if ha else "") + (f' vertical="{va}"' if va else "")
                      + (' wrapText="1"' if wrap else "") + (f' indent="{indent}"' if indent else "") + "/>")
            p.append(f'<xf numFmtId="{fmt}" fontId="{font}" fillId="{fill}" borderId="{border}" xfId="0"'
                     + (' applyNumberFormat="1"' if fmt else "") + (' applyFont="1"' if font else "")
                     + (' applyFill="1"' if fill else "") + (' applyBorder="1"' if border else "")
                     + (' applyAlignment="1">' + al + "</xf>" if al else "/>"))
        p.append("</cellXfs>")
        p.append('<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>')
        p.append('<dxfs count="0"/><tableStyles count="0" defaultTableStyle="TableStyleMedium2" defaultPivotStyle="PivotStyleLight16"/>')
        p.append("</styleSheet>")
        return "".join(p)


# ------------------------------------------------------------------ sheet and workbook

class Sheet:
    def __init__(self, wb: "Workbook", name: str, tab_color: str | None = None):
        self.wb, self.name, self.tab_color = wb, name, _argb(tab_color)
        self.cells: dict[tuple[int, int], tuple[object, int]] = {}
        self.widths: dict[int, float] = {}
        self.freeze_at: tuple[int, int] | None = None
        self.merges: list[str] = []

    # writing
    def set(self, row: int, col: int, value, style: Style | None = None) -> str:
        """Writes one cell (1-based row/col); returns its A1 address. None leaves the cell empty (style only)."""
        a1 = cell(row, col)
        if value is not None and not isinstance(value, (bool, int, float, str)):
            if isinstance(value, (date, datetime)):
                value = excel_date(value)
            else:
                raise TypeError(f"tipo de célula não suportado: {type(value).__name__} / unsupported cell type: {type(value).__name__}")
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError(f"{self.name}!{a1}: número não finito / {self.name}!{a1}: non-finite number")
        if isinstance(value, str):
            check_text(value)
        self.cells[(row, col)] = (value, self.wb.styles.xf(style))
        return a1

    def write(self, a1: str, value, style: Style | None = None) -> str:
        r, c = parse_cell(a1)
        return self.set(r, c, value, style)

    def get(self, row: int, col: int):
        v = self.cells.get((row, col))
        return v[0] if v else None

    def width(self, col: int, w: float) -> None:
        col_letter(col)
        if not 0 <= w <= 255:
            raise ValueError("largura de coluna entre 0 e 255 / column width must be between 0 and 255")
        self.widths[col] = float(w)

    def freeze(self, row: int, col: int) -> None:
        """Freezes the rows above `row` and the columns left of `col` (freeze(2, 1) keeps row 1 visible)."""
        cell(row, col)
        self.freeze_at = (row, col)

    def merge(self, r1: int, c1: int, r2: int, c2: int) -> None:
        if r2 < r1 or c2 < c1 or (r1, c1) == (r2, c2):
            raise ValueError("intervalo de mesclagem inválido / invalid merge range")
        new = (r1, c1, r2, c2)
        for m in self.merges:
            a, b = m.split(":")
            (ra, ca), (rb, cb) = parse_cell(a), parse_cell(b)
            if not (r2 < ra or rb < r1 or c2 < ca or cb < c1):
                raise ValueError(f"mesclagem sobreposta a {m} / merge overlaps {m}")
        self.merges.append(rng(*new))

    # serialising
    def _cell_xml(self, r: int, c: int, value, s: int) -> str:
        a = f'<c r="{cell(r, c)}"' + (f' s="{s}"' if s else "")
        if value is None:
            return a + "/>"
        if isinstance(value, Formula):
            return a + f"><f>{esc(value)}</f></c>"
        if isinstance(value, bool):
            return a + f' t="b"><v>{int(value)}</v></c>'
        if isinstance(value, (int, float)):
            return a + f"><v>{_num_text(value)}</v></c>"
        if self.wb.inline_strings:
            sp = ' xml:space="preserve"' if value != value.strip() or "\n" in value else ""
            return a + f' t="inlineStr"><is><t{sp}>{esc(value)}</t></is></c>'
        return a + f' t="s"><v>{self.wb.sst_index(value)}</v></c>'

    def xml(self, selected: bool) -> str:
        p = [XML_HEAD, f'<worksheet xmlns="{NS_MAIN}" xmlns:r="{NS_REL}">']
        if self.tab_color:
            p.append(f'<sheetPr><tabColor rgb="{self.tab_color}"/></sheetPr>')
        if self.cells:
            rows = [k[0] for k in self.cells]
            cols = [k[1] for k in self.cells]
            p.append(f'<dimension ref="{rng(min(rows), min(cols), max(rows), max(cols))}"/>')
        else:
            p.append('<dimension ref="A1"/>')
        view = '<sheetView workbookViewId="0"' + (' tabSelected="1"' if selected else "") + ">"
        if self.freeze_at and self.freeze_at != (1, 1):
            fr, fc = self.freeze_at
            xs, ys = fc - 1, fr - 1
            pane = "bottomRight" if xs and ys else ("bottomLeft" if ys else "topRight")
            view += ("<pane" + (f' xSplit="{xs}"' if xs else "") + (f' ySplit="{ys}"' if ys else "")
                     + f' topLeftCell="{cell(fr, fc)}" activePane="{pane}" state="frozen"/>'
                     + f'<selection pane="{pane}" activeCell="{cell(fr, fc)}" sqref="{cell(fr, fc)}"/>')
        p.append(f"<sheetViews>{view}</sheetView></sheetViews>")
        p.append('<sheetFormatPr defaultRowHeight="15"/>')
        if self.widths:
            p.append("<cols>" + "".join(f'<col min="{c}" max="{c}" width="{_num_text(w)}" customWidth="1"/>'
                                        for c, w in sorted(self.widths.items())) + "</cols>")
        p.append("<sheetData>")
        by_row: dict[int, list[int]] = {}
        for r, c in self.cells:
            by_row.setdefault(r, []).append(c)
        for r in sorted(by_row):
            p.append(f'<row r="{r}">' + "".join(self._cell_xml(r, c, *self.cells[(r, c)]) for c in sorted(by_row[r])) + "</row>")
        p.append("</sheetData>")
        if self.merges:
            p.append(f'<mergeCells count="{len(self.merges)}">' + "".join(f'<mergeCell ref="{m}"/>' for m in self.merges)
                     + "</mergeCells>")
        p.append('<pageMargins left="0.7" right="0.7" top="0.75" bottom="0.75" header="0.3" footer="0.3"/>')
        p.append("</worksheet>")
        return "".join(p)


class Workbook:
    def __init__(self, title: str | None = None, creator: str = "PersonalBB", subject: str | None = None,
                 description: str | None = None, created: datetime | None = None, application: str = "PersonalBB",
                 inline_strings: bool = False):
        self.title, self.creator, self.subject, self.description = title, creator, subject, description
        self.created = created or datetime(2000, 1, 1, tzinfo=timezone.utc)
        self.application = application
        self.inline_strings = inline_strings
        self.sheets: list[Sheet] = []
        self.styles = _Styles()
        self.names: list[tuple[str, str, int | None]] = []
        self._sst: dict[str, int] = {}
        self._sst_refs = 0

    def add_sheet(self, name: str, tab_color: str | None = None) -> Sheet:
        check_sheet_name(name)
        if any(s.name.lower() == name.lower() for s in self.sheets):
            raise ValueError(f"planilha repetida: {name} / duplicate sheet: {name}")
        s = Sheet(self, name, tab_color)
        self.sheets.append(s)
        return s

    def sheet(self, name: str) -> Sheet:
        for s in self.sheets:
            if s.name == name:
                return s
        raise KeyError(name)

    def define_name(self, name: str, target: str, sheet: str | None = None) -> None:
        """A defined name: define_name("WACC", "Assumptions!$C$5"); sheet= scopes it to that sheet."""
        if not _NAME_RX.match(name) or re.fullmatch(r"[A-Za-z]{1,3}[0-9]+", name) or name.upper() in ("R", "C", "TRUE", "FALSE"):
            raise ValueError(f"nome definido inválido: {name!r} / invalid defined name: {name!r}")
        scope = None
        if sheet is not None:
            scope = next((i for i, s in enumerate(self.sheets) if s.name == sheet), None)
            if scope is None:
                raise ValueError(f"planilha inexistente: {sheet} / sheet does not exist: {sheet}")
        if any(n.lower() == name.lower() and sc == scope for n, _, sc in self.names):
            raise ValueError(f"nome definido repetido: {name} / duplicate defined name: {name}")
        check_text(target)
        self.names.append((name, target, scope))

    def sst_index(self, s: str) -> int:
        self._sst_refs += 1
        if s not in self._sst:
            self._sst[s] = len(self._sst)
        return self._sst[s]

    # parts
    def _workbook_xml(self) -> str:
        p = [XML_HEAD, f'<workbook xmlns="{NS_MAIN}" xmlns:r="{NS_REL}">',
             '<workbookPr defaultThemeVersion="124226"/>',
             '<bookViews><workbookView xWindow="0" yWindow="0" windowWidth="28800" windowHeight="15000" activeTab="0"/></bookViews>',
             "<sheets>"]
        p += [f'<sheet name="{esc(s.name, True)}" sheetId="{i}" r:id="rId{i}"/>' for i, s in enumerate(self.sheets, 1)]
        p.append("</sheets>")
        if self.names:
            p.append("<definedNames>")
            for n, target, scope in sorted(self.names, key=lambda x: (x[0].lower(), -1 if x[2] is None else x[2])):
                p.append(f'<definedName name="{esc(n, True)}"' + (f' localSheetId="{scope}"' if scope is not None else "")
                         + f">{esc(target)}</definedName>")
            p.append("</definedNames>")
        p.append('<calcPr calcId="191029" fullCalcOnLoad="1"/>')
        p.append("</workbook>")
        return "".join(p)

    def _content_types(self, with_sst: bool) -> str:
        p = [XML_HEAD, '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
             '<Default Extension="xml" ContentType="application/xml"/>',
             '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>']
        p += [f'<Override PartName="/xl/worksheets/sheet{i}.xml" '
              'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
              for i in range(1, len(self.sheets) + 1)]
        p.append('<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>')
        if with_sst:
            p.append('<Override PartName="/xl/sharedStrings.xml" '
                     'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>')
        p.append('<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>')
        p.append('<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>')
        p.append("</Types>")
        return "".join(p)

    @staticmethod
    def _root_rels() -> str:
        return (XML_HEAD + f'<Relationships xmlns="{NS_PKG_REL}">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
                '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
                '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>'
                "</Relationships>")

    def _workbook_rels(self, with_sst: bool) -> str:
        n = len(self.sheets)
        p = [XML_HEAD, f'<Relationships xmlns="{NS_PKG_REL}">']
        p += [f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
              f'Target="worksheets/sheet{i}.xml"/>' for i in range(1, n + 1)]
        p.append(f'<Relationship Id="rId{n + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>')
        if with_sst:
            p.append(f'<Relationship Id="rId{n + 2}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>')
        p.append("</Relationships>")
        return "".join(p)

    def _sst_xml(self) -> str:
        p = [XML_HEAD, f'<sst xmlns="{NS_MAIN}" count="{self._sst_refs}" uniqueCount="{len(self._sst)}">']
        for s in self._sst:  # insertion order == index order
            sp = ' xml:space="preserve"' if s != s.strip() or "\n" in s else ""
            p.append(f"<si><t{sp}>{esc(s)}</t></si>")
        p.append("</sst>")
        return "".join(p)

    def _core_xml(self) -> str:
        when = self.created.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if self.created.tzinfo else \
            self.created.strftime("%Y-%m-%dT%H:%M:%SZ")
        opt = lambda tag, v: f"<{tag}>{esc(v)}</{tag}>" if v else ""  # noqa: E731
        return (XML_HEAD + '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
                'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
                'xmlns:dcmitype="http://purl.org/dc/dcmitype/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
                + opt("dc:title", self.title) + opt("dc:subject", self.subject) + opt("dc:creator", self.creator)
                + opt("dc:description", self.description) + opt("cp:lastModifiedBy", self.creator)
                + f'<dcterms:created xsi:type="dcterms:W3CDTF">{when}</dcterms:created>'
                + f'<dcterms:modified xsi:type="dcterms:W3CDTF">{when}</dcterms:modified>'
                + "</cp:coreProperties>")

    def _app_xml(self) -> str:
        names = "".join(f"<vt:lpstr>{esc(s.name)}</vt:lpstr>" for s in self.sheets)
        return (XML_HEAD + '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties" '
                'xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes">'
                f"<Application>{esc(self.application)}</Application><DocSecurity>0</DocSecurity><ScaleCrop>false</ScaleCrop>"
                '<HeadingPairs><vt:vector size="2" baseType="variant"><vt:variant><vt:lpstr>Worksheets</vt:lpstr></vt:variant>'
                f'<vt:variant><vt:i4>{len(self.sheets)}</vt:i4></vt:variant></vt:vector></HeadingPairs>'
                f'<TitlesOfParts><vt:vector size="{len(self.sheets)}" baseType="lpstr">{names}</vt:vector></TitlesOfParts>'
                "<LinksUpToDate>false</LinksUpToDate><SharedDoc>false</SharedDoc><HyperlinksChanged>false</HyperlinksChanged>"
                "<AppVersion>16.0300</AppVersion></Properties>")

    def parts(self) -> list[tuple[str, str]]:
        """(member name, XML text) in the order they are zipped."""
        if not self.sheets:
            raise ValueError("pasta de trabalho sem planilhas / workbook has no sheets")
        self._sst, self._sst_refs = {}, 0
        sheets = [(f"xl/worksheets/sheet{i}.xml", s.xml(i == 1)) for i, s in enumerate(self.sheets, 1)]
        with_sst = bool(self._sst)
        out = [("[Content_Types].xml", self._content_types(with_sst)), ("_rels/.rels", self._root_rels()),
               ("docProps/app.xml", self._app_xml()), ("docProps/core.xml", self._core_xml()),
               ("xl/workbook.xml", self._workbook_xml()), ("xl/_rels/workbook.xml.rels", self._workbook_rels(with_sst)),
               ("xl/styles.xml", self.styles.xml())]
        out += sheets
        if with_sst:
            out.append(("xl/sharedStrings.xml", self._sst_xml()))
        return out

    def save(self) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for name, text in self.parts():
                info = zipfile.ZipInfo(name, date_time=ZIP_TIME)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o600 << 16
                z.writestr(info, text.encode("utf-8"))
        return buf.getvalue()
