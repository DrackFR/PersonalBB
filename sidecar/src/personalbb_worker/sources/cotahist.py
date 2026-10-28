"""B3 COTAHIST parser for MANUALLY downloaded files (never scraped).

B3 states its site data may not be collected automatically, so the user
downloads COTAHIST_AAAA.ZIP / COTAHIST_DDDMMAAAA.ZIP by hand and drops it into
the terminal (IMPORT). Layout: fixed-width 245-byte records, type 01 = quotes,
prices with 2 implied decimals divided by FATCOT.
"""

import io
import zipfile

from .. import store
from ..net import now_iso

SOURCE = "B3 COTAHIST (manual)"


def _price(s: bytes, fatcot: int) -> float:
    return int(s) / 100.0 / (fatcot or 1)


def parse_lines(lines, markets=("010", "020")):
    for line in lines:
        if len(line) < 245 or line[:2] != b"01":
            continue
        tpmerc = line[24:27].decode()
        if tpmerc not in markets:
            continue
        fatcot = int(line[210:217] or b"1") or 1
        d = line[2:10].decode()
        yield {
            "date": f"{d[:4]}-{d[4:6]}-{d[6:]}",
            "codbdi": line[10:12].decode(),
            "ticker": line[12:24].decode("latin-1").strip(),
            "market": tpmerc,
            "name": line[27:39].decode("latin-1").strip(),
            "especi": line[39:49].decode("latin-1").strip(),
            "open": _price(line[56:69], fatcot),
            "high": _price(line[69:82], fatcot),
            "low": _price(line[82:95], fatcot),
            "close": _price(line[108:121], fatcot),
            "trades": int(line[147:152]),
            "qty": int(line[152:170]),
            "volume": int(line[170:188]) / 100.0,
            "isin": line[230:242].decode().strip(),
        }


def import_bytes(data: bytes, filename: str = "") -> dict:
    if data[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            member = z.namelist()[0]
            text = z.read(member)
    else:
        text = data
    ingested = now_iso()
    rows = []
    tickers = set()
    for q in parse_lines(text.splitlines()):
        if q["market"] != "010":  # keep the round-lot cash market only
            continue
        tickers.add(q["ticker"])
        rows.append((q["ticker"], q["date"], q["open"], q["high"], q["low"], q["close"], q["volume"], q["trades"],
                     q["isin"], SOURCE, ingested))
    conn = store.db()
    conn.executemany("INSERT OR REPLACE INTO price_bar VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
    # Back-fill ISINs on known securities.
    conn.executemany("UPDATE security SET isin=? WHERE ticker=? AND isin IS NULL",
                     list({(r[8], r[0]) for r in rows if r[8]}))
    conn.commit()
    dates = sorted({r[1] for r in rows})
    return {"file": filename, "rows": len(rows), "tickers": len(tickers),
            "first": dates[0] if dates else None, "last": dates[-1] if dates else None, "ingested_at": ingested}
