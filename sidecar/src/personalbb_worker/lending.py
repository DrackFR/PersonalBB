"""SI: short interest / securities lending.

Brazil — B3 "Empréstimo de ativos" (BTB) tables of the Boletim Diário do Mercado (free,
no login; sources/b3_bdi.py), D-1, rolling window of about 21 sessions:
  * BTBLendingOpenPosition — open lending positions per instrument and market
    (Neg. Eletrônica D+0 / D+1, Registro, Total): shares, average price, balance in R$;
  * BTBLoanBalance — loans registered that day: contracts, shares, R$ and the donor
    (doadora) / taker (tomadora) rate min / weighted average / max.
    Rates arrive as fractions of a %-a.a. figure (0.0491 = 4.91% a.a.); B3's page shows them ×100.
Every fetch is upserted into sqlite (lending_open / lending_rate), so the history grows
beyond B3's window while the panel is used. Open lending is the stock that is lent — a
proxy for short interest (loans also back other strategies), not a declared short book.
Percent of free float uses the CVM Formulário de Referência (holders.br_holders, ações em
circulação of the ticker's class); percent of the class uses B3's instrument registry
(MktCptlstn = shares of that class). Days to cover = open shares / 20-session average volume.

United States — FINRA consolidated short interest (sources/finra.py): twice-monthly
settlement dates, published ~7 business days later; % of shares outstanding from SEC
companyfacts (dei:EntityCommonStockSharesOutstanding) when available. Float is not free.

Routes are exposed via ROUTES_GET for app.py to mount.
"""

import threading
from datetime import date, timedelta

from . import config, markets, store
from .net import SourceError, now_iso
from .sources import b3_bdi

OPEN = "BTBLendingOpenPosition"
LOANS = "BTBLoanBalance"
INSTR = "InstrumentsEquities"
WINDOW_DAYS = 40   # calendar days asked from B3 (it keeps ~21 sessions)
SOURCE_BR = "B3 BDI — Empréstimo de ativos"

SCHEMA = """
CREATE TABLE IF NOT EXISTS lending_open (
  ticker TEXT NOT NULL, date TEXT NOT NULL, market TEXT NOT NULL,
  qty REAL, avg_price REAL, balance REAL, isin TEXT, company TEXT, kind TEXT,
  source TEXT NOT NULL, ingested_at TEXT NOT NULL,
  PRIMARY KEY (ticker, date, market)
);
CREATE TABLE IF NOT EXISTS lending_rate (
  ticker TEXT NOT NULL, date TEXT NOT NULL,
  contracts REAL, qty REAL, value REAL,
  dnr_min REAL, dnr_avg REAL, dnr_max REAL, tkr_min REAL, tkr_avg REAL, tkr_max REAL,
  source TEXT NOT NULL, ingested_at TEXT NOT NULL,
  PRIMARY KEY (ticker, date)
);
"""
_local = threading.local()


def _db():
    conn = store.db()
    if getattr(_local, "ready", None) is not conn:
        conn.executescript(SCHEMA)
        _local.ready = conn
    return conn


def _f(v) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def market_key(m: str | None) -> str:
    """'Neg. Eletrônica D+1' -> 'D+1', 'Registro' -> 'REG', 'Total' -> 'TOTAL'."""
    s = (m or "").strip().lower()
    if s.startswith("total"):
        return "TOTAL"
    if s.startswith("registro"):
        return "REG"
    if "d+0" in s:
        return "D+0"
    if "d+1" in s:
        return "D+1"
    return (m or "?").strip()


# ------------------------------------------------------------------ parsing (pure)

def parse_open(rows: list[dict], ticker: str) -> list[dict]:
    out = []
    for r in rows:
        if (r.get("TckrSymb") or "").strip().upper() != ticker:
            continue
        d = b3_bdi.day(r.get("RptDt")) or b3_bdi.day(r.get("DtRef"))
        if not d:
            continue
        out.append({"date": d, "market": market_key(r.get("Market")), "qty": _f(r.get("StockBalance")),
                    "avg_price": _f(r.get("AvgPric")), "balance": _f(r.get("Balance")), "isin": r.get("ISIN"),
                    "company": (r.get("Company") or "").strip() or None, "kind": " ".join((r.get("Type") or "").split()) or None})
    return out


def parse_loans(rows: list[dict], ticker: str) -> list[dict]:
    """Registered loans per day (markets summed; B3 repeats the day's rates on each market row)."""
    days: dict[str, dict] = {}
    for r in rows:
        if (r.get("TckrSymb") or "").strip().upper() != ticker:
            continue
        d = b3_bdi.day(r.get("RptDt")) or b3_bdi.day(r.get("DtRef"))
        if not d:
            continue
        x = days.setdefault(d, {"date": d, "contracts": 0.0, "qty": 0.0, "value": 0.0, "_w": 0.0,
                                **{k: None for k in ("dnr_min", "dnr_avg", "dnr_max", "tkr_min", "tkr_avg", "tkr_max")}})
        x["contracts"] += _f(r.get("QtyCtrctsDay")) or 0
        q = _f(r.get("ValCtrctsDay")) or 0   # B3 labels this column "Quantidade de ativos"
        x["qty"] += q
        x["value"] += _f(r.get("BRLValue")) or 0
        for k, col in (("dnr_min", "DnrMinRate"), ("dnr_avg", "DnrAvrgRate"), ("dnr_max", "DnrMaxRate"),
                       ("tkr_min", "TkrMinRate"), ("tkr_avg", "TkrAvrgRate"), ("tkr_max", "TkrMaxRate")):
            v = _f(r.get(col))
            if v is None:
                continue
            if k.endswith("min"):
                x[k] = v if x[k] is None else min(x[k], v)
            elif k.endswith("max"):
                x[k] = v if x[k] is None else max(x[k], v)
            elif x[k] is None or q > x["_w"]:
                x[k] = v  # the busiest market's weighted average
        x["_w"] = max(x["_w"], q)
    out = []
    for d in sorted(days):
        x = days[d]
        x.pop("_w")
        out.append(x)
    return out


def merge_history(open_rows: list[dict], rate_rows: list[dict]) -> list[dict]:
    """Daily rows: total open shares/R$ (+ by market) joined with that day's new loans and rates."""
    by: dict[str, dict] = {}
    for r in open_rows:
        x = by.setdefault(r["date"], {"date": r["date"], "markets": {}})
        if r["market"] == "TOTAL":
            x.update(qty=r["qty"], balance=r["balance"])
        else:
            x["markets"][r["market"]] = {"qty": r["qty"], "avg_price": r["avg_price"], "balance": r["balance"]}
    for x in by.values():
        if x.get("qty") is None and x["markets"]:  # no Total row: add the markets up
            x["qty"] = sum(m["qty"] or 0 for m in x["markets"].values())
            x["balance"] = sum(m["balance"] or 0 for m in x["markets"].values())
    for r in rate_rows:
        x = by.setdefault(r["date"], {"date": r["date"], "markets": {}, "qty": None, "balance": None})
        x.update({"new_contracts": r["contracts"], "new_qty": r["qty"], "new_value": r["value"],
                  **{k: r[k] for k in ("dnr_min", "dnr_avg", "dnr_max", "tkr_min", "tkr_avg", "tkr_max")}})
    return [by[d] for d in sorted(by)]


# ------------------------------------------------------------------ storage

def _save(ticker: str, opens: list[dict], loans: list[dict], ingested: str) -> None:
    conn = _db()
    conn.executemany("INSERT OR REPLACE INTO lending_open VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     [(ticker, r["date"], r["market"], r["qty"], r["avg_price"], r["balance"], r["isin"], r["company"],
                       r["kind"], SOURCE_BR, ingested) for r in opens])
    conn.executemany("INSERT OR REPLACE INTO lending_rate VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     [(ticker, r["date"], r["contracts"], r["qty"], r["value"], r["dnr_min"], r["dnr_avg"], r["dnr_max"],
                       r["tkr_min"], r["tkr_avg"], r["tkr_max"], SOURCE_BR, ingested) for r in loans])
    conn.commit()


def _stored(ticker: str) -> tuple[list[dict], list[dict]]:
    conn = _db()
    o = [dict(r) for r in conn.execute("SELECT * FROM lending_open WHERE ticker=? ORDER BY date", (ticker,)).fetchall()]
    r = [dict(x) for x in conn.execute("SELECT * FROM lending_rate WHERE ticker=? ORDER BY date", (ticker,)).fetchall()]
    return o, r


# ------------------------------------------------------------------ helpers (other modules, read-only)

def _free_float(ticker: str, errors: list) -> dict | None:
    from . import holders
    cls = holders.share_class(ticker)
    if cls not in ("ON", "PN"):
        return None
    try:
        h = holders.br_holders(ticker)
    except (LookupError, SourceError, OSError, ValueError) as e:
        errors.append(f"free float: {e}")
        return None
    ff = (h.get("summary") or {}).get("free_float") or {}
    q = ff.get("on_qty") if cls == "ON" else ff.get("pn_qty")
    return {"qty": q, "class": cls, "year": h.get("year"), "dt_refer": h.get("dt_refer"),
            "source": "CVM FRE item 15.3 (ações em circulação)"} if q else None


def _class_shares(ticker: str, errors: list) -> dict | None:
    try:
        d = b3_bdi.workday()
        t = b3_bdi.table(INSTR, d, d, ticker, take=50, max_pages=1)
    except SourceError as e:
        errors.append(f"cadastro B3: {e}")
        return None
    row = next((r for r in t["rows"] if (r.get("TckrSymb") or "").upper() == ticker), None)
    q = _f((row or {}).get("MktCptlstn"))
    return {"qty": q, "date": b3_bdi.day(row.get("RptDt")), "source": "B3 cadastro de instrumentos (MktCptlstn)"} if q else None


def _adv(ticker: str, errors: list, n: int = 20) -> float | None:
    """Average daily volume (shares) over the last n sessions with volume."""
    try:
        from .app import h_prices  # lazy: app imports this module's routes
        bars = [b for b in h_prices({}, ticker)["bars"] if b.get("volume")]
    except Exception as e:  # noqa: BLE001 — days-to-cover is optional
        errors.append(f"volume: {e}")
        return None
    vols = [b["volume"] for b in bars[-n:]]
    return sum(vols) / len(vols) if vols else None


# ------------------------------------------------------------------ Brazil

def br_lending(ticker: str, force: bool = False) -> dict:
    t = ticker.upper()
    errors: list[str] = []
    end = b3_bdi.workday()
    start = (date.fromisoformat(end) - timedelta(days=WINDOW_DAYS)).isoformat()
    meta = {"source": SOURCE_BR, "ingested_at": None, "stale": False}
    try:
        o = b3_bdi.table(OPEN, start, end, t, force=force)
        lo = b3_bdi.table(LOANS, start, end, t, force=force)
        opens, loans = parse_open(o["rows"], t), parse_loans(lo["rows"], t)
        meta = {"source": SOURCE_BR, "ingested_at": o["ingested_at"], "stale": o["stale"] or lo["stale"]}
        errors += [e for e in (o.get("error"), lo.get("error")) if e]
        if opens or loans:
            _save(t, opens, loans, o["ingested_at"] or now_iso())
    except SourceError as e:
        errors.append(str(e))
    so, sr = _stored(t)
    if not so and not sr:
        det = f" ({'; '.join(errors).replace(' / ', ' | ')})" if errors else ""
        raise LookupError(f"{t}: sem posições de empréstimo na B3 nas últimas sessões{det} / "
                          f"{t}: no B3 lending positions in the last sessions{det}")
    hist = merge_history(so, sr)
    last_open = next((h for h in reversed(hist) if h.get("qty") is not None), None)
    last_rate = next((h for h in reversed(hist) if h.get("tkr_avg") is not None), None)
    info = next((r for r in reversed(so) if r.get("company")), {})
    ff = _free_float(t, errors)
    cls = _class_shares(t, errors)
    adv = _adv(t, errors)
    qty = (last_open or {}).get("qty")
    latest = {
        "date": (last_open or {}).get("date"), "qty": qty, "balance": (last_open or {}).get("balance"),
        "markets": (last_open or {}).get("markets") or {},
        "pct_free_float": qty / ff["qty"] if qty and ff and ff.get("qty") else None,
        "pct_class": qty / cls["qty"] if qty and cls and cls.get("qty") else None,
        "adv": adv, "days_to_cover": qty / adv if qty and adv else None,
        "rate_date": (last_rate or {}).get("date"),
        **{k: (last_rate or {}).get(k) for k in ("tkr_min", "tkr_avg", "tkr_max", "dnr_min", "dnr_avg", "dnr_max")},
    }
    first = hist[0]["date"] if hist else None
    ago = next((h for h in hist if h.get("qty") is not None), None)
    latest["chg_since"] = ago["date"] if ago and ago is not last_open else None
    latest["chg"] = (qty / ago["qty"] - 1) if qty and latest["chg_since"] and ago.get("qty") else None
    return {
        "market": "BR", "ticker": t, "name": info.get("company"), "isin": info.get("isin"), "kind": info.get("kind"),
        "latest": latest, "history": hist, "free_float": ff, "class_shares": cls,
        "window": {"from": start, "to": end}, "local_since": first, **meta, "errors": errors,
        "notes": [
            "Posição em aberto de empréstimo (BTB) é a quantidade de ações emprestadas — proxy de posição vendida, não o "
            "livro vendido declarado (empréstimos também cobrem arbitragens e liquidações).",
            "B3 publica D-1 e mantém ~21 pregões; cada consulta grava os dados localmente, então o histórico cresce com o uso.",
            "Taxas em % a.a. sobre o valor emprestado (média ponderada do dia nos empréstimos registrados).",
        ],
    }


def br_ranking(n: int = 30, force: bool = False) -> dict:
    """Market-wide: largest open lending balances and highest taker rates on the last session."""
    d = b3_bdi.workday()
    o = b3_bdi.table(OPEN, d, d, None, force=force, max_pages=8)
    lo = b3_bdi.table(LOANS, d, d, None, force=force, max_pages=8)
    totals = {}
    for r in o["rows"]:
        if market_key(r.get("Market")) != "TOTAL":
            continue
        tk = (r.get("TckrSymb") or "").strip().upper()
        totals[tk] = {"ticker": tk, "company": (r.get("Company") or "").strip(), "kind": " ".join((r.get("Type") or "").split()),
                      "qty": _f(r.get("StockBalance")), "balance": _f(r.get("Balance"))}
    rates = {}
    for tk in {(r.get("TckrSymb") or "").strip().upper() for r in lo["rows"]}:
        days = parse_loans(lo["rows"], tk)
        if days:
            rates[tk] = days[-1]
    rows = []
    for tk, x in totals.items():
        rr = rates.get(tk) or {}
        rows.append({**x, "tkr_avg": rr.get("tkr_avg"), "tkr_max": rr.get("tkr_max"), "new_value": rr.get("value")})
    by_balance = sorted((r for r in rows if r["balance"]), key=lambda r: -r["balance"])[:n]
    by_rate = sorted((r for r in rows if r["tkr_avg"] is not None and (r["balance"] or 0) >= 1e6),
                     key=lambda r: -r["tkr_avg"])[:n]
    return {"market": "BR", "date": d, "by_balance": by_balance, "by_rate": by_rate, "universe": len(rows),
            "truncated": bool(o.get("truncated") or lo.get("truncated")), "source": SOURCE_BR,
            "ingested_at": o["ingested_at"], "stale": o["stale"] or lo["stale"],
            "errors": [e for e in (o.get("error"), lo.get("error")) if e],
            "notes": ["Ranking de taxa: só papéis com saldo emprestado ≥ R$ 1 mi (evita taxas de contratos isolados)."]}


# ------------------------------------------------------------------ United States

def _shares_outstanding(symbol: str, errors: list) -> dict | None:
    try:
        from .sources import edgar
        row = edgar.lookup(symbol)
        if not row:
            return None
        facts, _ = edgar.companyfacts(int(row["cik"]))
        pts = (((facts.get("facts") or {}).get("dei") or {}).get("EntityCommonStockSharesOutstanding") or {}).get("units", {}).get("shares") or []
        if not pts:
            return None
        last = max(pts, key=lambda p: (p.get("end") or "", p.get("filed") or ""))
        return {"qty": float(last["val"]), "date": last.get("end"), "form": last.get("form"),
                "source": "SEC companyfacts (dei:EntityCommonStockSharesOutstanding)"}
    except Exception as e:  # noqa: BLE001 — optional context
        errors.append(f"SEC: {e}")
        return None


def us_short_interest(r, force: bool = False) -> dict:
    from .sources import finra
    errors: list[str] = []
    si = finra.short_interest(r.symbol, 2, force)
    if si.get("error"):
        errors.append(si["error"])
    rows = si["rows"]
    if not rows:
        raise LookupError(f"{r.symbol}: sem short interest na FINRA nos últimos 2 anos / {r.symbol}: no FINRA short interest in the last 2 years")
    so = _shares_outstanding(r.symbol, errors)
    last = rows[-1]
    for x in rows:
        x["pct_shares"] = x["short_qty"] / so["qty"] if so and x.get("short_qty") else None
    return {"market": "US", "ticker": r.id, "symbol": r.symbol, "name": last.get("name"), "latest": last,
            "history": rows, "shares_outstanding": so, "source": "FINRA consolidated short interest",
            "ingested_at": si.get("ingested_at"), "stale": si.get("stale", False), "errors": errors,
            "notes": ["FINRA: posições vendidas reportadas pelas corretoras (Regra 4560), datas de liquidação no meio e no fim "
                      "do mês, publicadas ~7 dias úteis depois. % sobre ações em circulação da SEC (não sobre o free float, "
                      "que não tem fonte gratuita). Dias para cobrir = posição ÷ volume médio diário (FINRA)."]}


# ------------------------------------------------------------------ routes

def h_si(q, ticker):
    """SI for one security. q: refresh=1."""
    force = q.get("refresh") == "1"
    r = markets.route(ticker)
    if r is not None:
        if r.market != "US":
            raise LookupError("SI: disponível para ações da B3 e dos EUA / SI: available for B3 and US stocks")
        return us_short_interest(r, force)
    if config.MODE == "fixtures":
        raise LookupError("SI: modo fixtures não tem dados de empréstimo (fonte B3 online) / SI: fixtures mode has no lending data (B3 source is online)")
    return br_lending(ticker, force)


def h_si_rank(q):
    """B3 market-wide lending ranking. q: n=, refresh=1."""
    if config.MODE == "fixtures":
        raise LookupError("SI: modo fixtures não tem dados de empréstimo (fonte B3 online) / SI: fixtures mode has no lending data (B3 source is online)")
    return br_ranking(max(5, min(int(q.get("n") or 30), 100)), q.get("refresh") == "1")


def h_si_volume(q, ticker):
    from .sources import finra_volume

    route = markets.route(ticker)
    if route is None or route.market != "US":
        raise ValueError("Reg SHO: informe um ticker US / enter a US ticker")
    end = date.fromisoformat(q["end"]) if q.get("end") else None
    if end and end > date.today():
        raise ValueError("data posterior a hoje / date is in the future")
    sessions = max(1, min(int(q.get("sessions") or 30), 60))
    return finra_volume.history(route.symbol, (q.get("venue") or "CNMS").upper(), end, sessions)


ROUTES_GET = [
    (r"^/api/si/([A-Za-z0-9.\-]+)/volume$", h_si_volume),
    (r"^/api/si$", h_si_rank),
    (r"^/api/si/([A-Za-z0-9.\-]+)$", h_si),
]
