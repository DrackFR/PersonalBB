"""World Bank Commodity Price Data (Pink Sheet), monthly prices, keyless xlsx (checked live 2026-11-25). The URL of the file
carries a yearly id, read from the page https://www.worldbank.org/en/research/commodity-markets. Sheet "Monthly Prices": names
and units above the first month row, then one row per month ("1960M01"); "…" = not available."""

import io
import re
import zipfile
from xml.etree import ElementTree

from ..kvcache import cached
from ..net import SourceError, cached_file, get_bytes

SOURCE = "World Bank"
PAGE = "https://www.worldbank.org/en/research/commodity-markets"
TTL = 86400
FIRST = "2000"
_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def sheet(data: bytes, *wanted: str, source: str = SOURCE) -> dict[tuple[int, int], object]:
    """Cells {(row, col): float | str} of the first sheet with one of the names; error cells (t="e") are skipped."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            shared = ["".join(t.text or "" for t in si.iter(f"{{{_NS['m']}}}t")) for si in ElementTree.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", _NS)]
        rels = {r.get("Id"): r.get("Target") for r in ElementTree.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
        for sh in ElementTree.fromstring(z.read("xl/workbook.xml")).find("m:sheets", _NS):
            if sh.get("name") not in wanted:
                continue
            target = rels[sh.get(_REL)].lstrip("/")
            cells = {}
            for c in ElementTree.fromstring(z.read(target if target.startswith("xl/") else f"xl/{target}")).iter(f"{{{_NS['m']}}}c"):
                m, v, t = re.match(r"([A-Z]+)(\d+)", c.get("r") or ""), c.find("m:v", _NS), c.get("t")
                if not m or v is None or v.text is None or t == "e":
                    continue
                col = 0
                for ch in m.group(1):
                    col = col * 26 + ord(ch) - 64
                try:
                    cells[(int(m.group(2)) - 1, col - 1)] = shared[int(v.text)] if t == "s" else v.text if t in ("str", "inlineStr") else float(v.text)
                except (ValueError, IndexError):
                    continue
            return cells
    raise SourceError(source, f"planilha {wanted[0]} não encontrada / sheet {wanted[0]} not found")


def parse(data: bytes, first: str = FIRST) -> dict[str, dict]:
    """{commodity: {unit, obs: {"YYYY-MM": price}}}."""
    cells = sheet(data, "Monthly Prices")
    months = {r: f"{m.group(1)}-{m.group(2)}" for (r, c), v in cells.items() if c == 0 and isinstance(v, str) and (m := re.fullmatch(r"(\d{4})M(\d{2})", v.strip()))}
    if not months:
        raise SourceError(SOURCE, "formato do Pink Sheet mudou / Pink Sheet format changed")
    top = min(months)
    out: dict[str, dict] = {}
    for c in range(1, max(k for _, k in cells) + 1):
        heads = [cells.get((r, c)) for r in range(top)]
        texts = [str(h).strip() for h in heads if isinstance(h, str) and h.strip()]
        if not texts:
            continue
        unit = next((x for x in texts if x.startswith("(")), "")
        name = next((x for x in texts if not x.startswith("(")), "").rstrip("* ").strip()
        obs = {p: cells[(r, c)] for r, p in months.items() if p >= first and isinstance(cells.get((r, c)), float)}
        if name and obs:
            out[name] = {"unit": unit.strip("()"), "obs": obs}
    if not out:
        raise SourceError(SOURCE, "Pink Sheet sem preços / Pink Sheet without prices")
    return out


def monthly() -> tuple[dict, str, bool]:
    def fetch():
        html = get_bytes(PAGE, SOURCE, timeout=40).decode("utf-8", "replace")
        m = re.search(r"https://thedocs\.worldbank\.org/[^\"']+CMO-Historical-Data-Monthly\.xlsx", html)
        if not m:
            raise SourceError(SOURCE, "link do Pink Sheet não encontrado / Pink Sheet link not found")
        path, _ = cached_file(m.group(0), SOURCE, "cmo-monthly.xlsx", TTL)
        try:
            return parse(path.read_bytes())
        except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as e:
            raise SourceError(SOURCE, f"Pink Sheet ilegível ({type(e).__name__}) / Pink Sheet unreadable ({type(e).__name__})") from None
    return cached("dset:pink:v1", TTL, fetch)
