"""Statistics Bureau of Japan — CPI, all Japan, monthly CSV files (keyless).

  2020 base: https://www.stat.go.jp/data/cpi/2020/csv/zmi2020aa.csv   (Jan-2020 …, still updated, ≈ 540 KB)
  2025 base: https://www.stat.go.jp/data/cpi/2025/csv/zmi2025aa.csv   (Jan-2025 …, ≈ 175 KB)
Layout (cp932): one row per month (YYYYMM), one column per group/item. Header rows: Japanese name, English name,
group/item code, serial number, weight (yen), weight per 10 000. Indices with 3 decimals. Checked live 2026-12-03:
the 10 groups rebuild the all-items YoY within 0.001 pp (fixed-base Laspeyres). Reuse: Government of Japan
Standard Terms of Use (attribution).
"""

import csv
import io

from ..net import SourceError, cached_file

SOURCE = "Stat Japan"
URLS = {2020: "https://www.stat.go.jp/data/cpi/2020/csv/zmi2020aa.csv",
        2025: "https://www.stat.go.jp/data/cpi/2025/csv/zmi2025aa.csv"}
TTL = 12 * 3600
_mem: dict = {}


def parse(data: bytes, codes: list[str] | None = None) -> dict:
    """→ {"names": {code: English name}, "weights": {code: yen weight}, "w10000": {code: weight per 10 000},
    "rows": {YYYY-MM-01: {code: index}}} for the requested codes (all when None)."""
    try:
        text = data.decode("cp932")
    except UnicodeDecodeError:
        text = data.decode("cp932", "replace")
    rows = list(csv.reader(io.StringIO(text)))
    head = {}
    for r in rows[:10]:
        if not r:
            continue
        k = r[0]
        if "Group/Item code" in k or "符号" in k:
            head["code"] = r
        elif k.startswith("Group/Item") or k.lower().startswith("group/item"):
            head["en"] = r
        elif "Weight per" in k or "１万分比" in k:
            head["w10000"] = r
        elif "Weight" in k or "ウエイト" in k:
            head.setdefault("weight", r)
    if "code" not in head:
        raise SourceError(SOURCE, "CSV sem linha de códigos / CSV without the code row")
    cols = {c.strip(): i for i, c in enumerate(head["code"]) if i > 0 and c.strip()}
    want = [c for c in (codes or list(cols)) if c in cols]
    if not want:
        raise SourceError(SOURCE, "CSV sem os grupos pedidos / CSV without the requested groups")

    def num(row, i):
        try:
            return float(row[i])
        except (IndexError, ValueError):
            return None

    out = {"names": {c: (head.get("en") or [""] * (cols[c] + 1))[cols[c]].strip() for c in want},
           "weights": {c: num(head.get("weight") or [], cols[c]) for c in want},
           "w10000": {c: num(head.get("w10000") or [], cols[c]) for c in want}, "rows": {}}
    for r in rows:
        k = (r[0] if r else "").strip()
        if len(k) == 6 and k.isdigit():
            out["rows"][f"{k[:4]}-{k[4:]}-01"] = {c: num(r, cols[c]) for c in want}
    if not out["rows"]:
        raise SourceError(SOURCE, "CSV sem meses / CSV without monthly rows")
    return out


def table(base: int, codes: list[str] | None = None) -> tuple[dict, dict]:
    """Parsed CSV of a base year (2020 or 2025), raw file cached 12 h; (data, meta with fetched_at/stale)."""
    url = URLS[base]
    path, meta = cached_file(url, SOURCE, f"zmi{base}aa.csv", TTL)
    key = (base, tuple(codes or ()), meta.get("fetched_epoch"))
    if _mem.get(base, (None,))[0] != key:
        _mem[base] = (key, parse(path.read_bytes(), codes))
    return _mem[base][1], meta


def test() -> str:
    d, _ = table(2025, ["0001"])
    last = max(d["rows"])
    return f"IPC Japão (base 2025) {last[:7]}: {d['rows'][last]['0001']}"
