"""EIA data that needs no API key: the natural-gas bulk file and the dnav spreadsheets (checked live 2026-11-25).

  https://www.eia.gov/opendata/bulk/NG.zip              4.5 MB, NG.txt = one JSON series per line (monthly/weekly gas data)
  https://www.eia.gov/dnav/pet/xls/<name>.xls           petroleum tables (BIFF .xls): sheets "Data 1..n", row 2 = series
                                                        keys, row 3 = labels, then one row per month/week (Excel serial)

Only the wanted series are kept, parsed once and cached reduced in kv. Figures are EIA's: volumes in MMcf (gas) or thousand
barrels (petroleum), prices in US$ per thousand cubic feet. The API (sources/eia.py) is the keyed way to the same series."""

import json
import re
import struct
import zipfile
from datetime import date, timedelta

from ..kvcache import cached
from ..net import SourceError, cached_file
from . import nyfed

SOURCE = "EIA"
NG_URL = "https://www.eia.gov/opendata/bulk/NG.zip"
NG_PAGE = "https://www.eia.gov/opendata/v1/bulkfiles.php"
XLS_URL = "https://www.eia.gov/dnav/pet/xls/{name}.xls"
XLS_PAGE = "https://www.eia.gov/dnav/pet/pet_move_top.asp"
TTL = 12 * 3600
FIRST = "201601"          # US LNG exports from the lower 48 start in Feb 2016

# Single series of the bulk file: id -> key used here
TOTALS = {"NG.N9133US2.M": "lng_exports", "NG.N9103US2.M": "lng_imports", "NG.N9132US2.M": "pipe_exports", "NG.N9102US2.M": "pipe_imports",
          "NG.N9132CN2.M": "pipe_exports_CA", "NG.N9132MX2.M": "pipe_exports_MX", "NG.N9102CN2.M": "pipe_imports_CA", "NG.N9102MX2.M": "pipe_imports_MX",
          "NG.N9070US2.M": "dry_production", "NG.N9140US2.M": "consumption", "NG.N9130US2.M": "exports", "NG.N9100US2.M": "imports",
          "NG.N9132CN3.M": "price_pipe_exports_CA", "NG.N9132MX3.M": "price_pipe_exports_MX", "NG.N9102CN3.M": "price_pipe_imports_CA",
          "NG.N9102MX3.M": "price_pipe_imports_MX", "NG.N9133US3.M": "price_lng_exports"}
_DEST = re.compile(r"^NG\.NGM_EPG0_(EVE|ETR)_NUS-N(\w{2})_(MMCF|DMCF)\.M$")
_TERM = re.compile(r"^NG\.N(?:GM|GA|A)_EPG0_ENG_(Y\w+)-(N\w{2}|Z00)_MMCF\.M$")
_IMP = re.compile(r"^NG\.NGM_EPG0_(IVE|ITR)_NUS-N(\w{2})_(MMCF|DMCF)\.M$")
_STO = re.compile(r"^NG\.NW2_EPG0_S(WO|NO|SO)_R(\d{2})_BCF\.W$")
_WANTED = ("_EVE_NUS-N", "_ETR_NUS-N", "EPG0_ENG_Y", "_IVE_NUS-N", "_ITR_NUS-N", "NG.NW2_EPG0_S", *TOTALS)


def _name_after(name: str, words: str) -> str:
    """"Liquefied U.S. Natural Gas Exports by Vessel to Japan, Monthly" -> "Japan"."""
    m = re.search(rf"(?:{words})\s+(?:the\s+)?(.+?)(?:,\s*Monthly)?$", name, re.I)
    return (m.group(1) if m else name).strip()


def _obs(data, first: str) -> dict[str, float]:
    out = {}
    for p, v in data or []:
        if isinstance(v, (int, float)) and not isinstance(v, bool) and str(p) >= first:
            out[str(p)] = v
    return out


def parse_ng(lines, first: str = FIRST) -> dict:
    """The wanted series of NG.txt: {dest, terms, imports, totals, storage, updated, ids}."""
    out: dict = {"dest": {}, "terms": {}, "imports": {}, "totals": {}, "storage": {}, "updated": None, "ids": {}}
    for line in lines:
        if isinstance(line, bytes):
            line = line.decode("utf-8", "replace")
        if not any(w in line[:60] for w in _WANTED):
            continue
        try:
            s = json.loads(line)
        except ValueError:
            continue
        sid, name = str(s.get("series_id") or ""), str(s.get("name") or "")
        upd = str(s.get("last_updated") or "")
        if sid in TOTALS:
            out["totals"][TOTALS[sid]] = _obs(s.get("data"), first)
            out["ids"][TOTALS[sid]] = sid
        elif m := _DEST.match(sid):
            mode, cc, unit = m.groups()
            d = out["dest"].setdefault(cc, {"name": _name_after(name, "Exports by (?:Vessels?|Truck) (?:to|from)"), "EVE": {}, "ETR": {}, "EVE_P": {}, "ETR_P": {}})
            d[mode if unit == "MMCF" else f"{mode}_P"] = _obs(s.get("data"), first)
            if unit == "MMCF":
                d["name"] = _name_after(name, "Exports by (?:Vessels?|Truck) (?:to|from)")
        elif m := _TERM.match(sid):
            t, dest = m.groups()
            v = out["terms"].setdefault(t, {"name": None, "total": {}, "dest": {}})
            if dest == "Z00":
                v["total"] = _obs(s.get("data"), first)
                v["name"] = re.sub(r"\s+", " ", re.split(r"\s+Liquefied|\s+Exports", name)[0]).strip(" ,")
            else:
                v["dest"][dest[1:]] = _obs(s.get("data"), first)
        elif m := _IMP.match(sid):
            mode, cc, unit = m.groups()
            d = out["imports"].setdefault(cc, {"name": cc, "IVE": {}, "ITR": {}, "IVE_P": {}, "ITR_P": {}})
            d[mode if unit == "MMCF" else f"{mode}_P"] = _obs(s.get("data"), first)
            if unit == "MMCF":
                d["name"] = _name_after(name, "Imports by (?:Vessel|Truck) from")
        elif m := _STO.match(sid):
            out["storage"][{"NO": "R33N", "SO": "R33S"}.get(m.group(1), f"R{m.group(2)}")] = {
                "name": re.sub(r"\s+", " ", name.replace(" Natural Gas Working Underground Storage", "").replace("Weekly ", "").replace(", Weekly", "")).strip(),
                "obs": _obs(s.get("data"), "20150101")}
        else:
            continue
        out["updated"] = max(out["updated"] or "", upd) or None
    out["terms"] = {k: v for k, v in out["terms"].items() if v["total"] or v["dest"]}
    if not out["dest"] or "lng_exports" not in out["totals"]:
        raise SourceError(SOURCE, "formato de NG.zip mudou / NG.zip format changed")
    return out


def natural_gas() -> tuple[dict, str, bool]:
    """(parsed bulk data, ingested_at, stale)."""
    def fetch():
        path, _ = cached_file(NG_URL, SOURCE, "NG.zip", TTL)
        try:
            with zipfile.ZipFile(path) as z, z.open("NG.txt") as f:
                return parse_ng(f)
        except (zipfile.BadZipFile, KeyError) as e:
            raise SourceError(SOURCE, f"NG.zip ilegível ({type(e).__name__}) / NG.zip unreadable ({type(e).__name__})") from None
    return cached("dset:eiang:v1", TTL, fetch)


def _serial(v) -> str | None:
    return (date(1899, 12, 30) + timedelta(days=int(v))).isoformat() if isinstance(v, float) and 1 < v < 80000 else None


def parse_xls(data: bytes, first: str = "2010") -> dict[str, dict]:
    """{series key: {label, obs: {YYYY-MM-DD: value}}} over the "Data n" sheets."""
    try:
        sheets, _ = nyfed.biff_sheets(nyfed.cfb_stream(data, ("Workbook", "Book")))
    except (nyfed.FormatError, struct.error, KeyError, IndexError) as e:
        raise SourceError(SOURCE, f"planilha ilegível ({type(e).__name__}) / spreadsheet unreadable ({type(e).__name__})") from None
    out: dict[str, dict] = {}
    for name, cells in sheets.items():
        if not name.lower().startswith("data"):
            continue
        cols = {c: (str(v).strip(), str(cells.get((2, c)) or "").strip()) for (r, c), v in cells.items() if r == 1 and c > 0 and v}
        last = max((r for r, _ in cells), default=0)
        for r in range(3, last + 1):
            d = _serial(cells.get((r, 0)))
            if not d or d < first:
                continue
            for c, (key, label) in cols.items():
                v = cells.get((r, c))
                if isinstance(v, float):
                    out.setdefault(key, {"label": re.sub(r"\s+", " ", label), "obs": {}})["obs"][d] = v
    if not out:
        raise SourceError(SOURCE, "planilha sem dados / spreadsheet without data")
    return out


def xls(name: str, first: str = "2010") -> tuple[dict, str, bool]:
    """A dnav petroleum table by its file name."""
    if not re.fullmatch(r"PET_[A-Z0-9_\-]+", name):
        raise ValueError("nome de planilha EIA inválido / invalid EIA spreadsheet name")

    def fetch():
        path, _ = cached_file(XLS_URL.format(name=name), SOURCE, f"{name}.xls", TTL)
        return parse_xls(path.read_bytes(), first)
    return cached(f"dset:eiaxls:v1:{name}", TTL, fetch)


def test() -> str:
    d, _, _ = natural_gas()
    t = d["totals"]["lng_exports"]
    p = max(t)
    return f"LNG EUA {t[p]:.0f} MMcf em {p}"
