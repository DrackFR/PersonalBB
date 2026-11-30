"""FHLD, FFLOW and FIIM: CVM open data on funds (sources/cvm_funds.py), parsed once into sqlite.

FHLD <ticker|ISIN> — the CDA inverted: which CVM-registered funds hold a listed share, unit or BDR at a month end.
  Block 4 rows whose TP_APLIC is a holding (Ações; certificado ou recibo de depósito — units; BDRs) or a lent holding
  (cedidos em empréstimo: still the fund's) add to the position; borrowed-and-sold shares (Obrigações por ações …
  recebidos em empréstimo) are a short. A row reported by ISIN only (CD_ATIVO blank) joins the ticker that carries
  the same ISIN elsewhere in the file. Per fund: shares, market value, % of the fund's net assets (cda_fi_PL), shares
  lent, bought and sold in the month, and the change against the previous month (new, up, down, exited — a split in
  between shows as a change for every holder). Summary: holders, value, top-5 / top-10 share and HHI of the
  fund-held value, totals by manager (registry), shorts; history of holders and value over the months loaded. The
  newest month is set aside as partial while its PL file lists under 90% of the funds of the month before (CVM
  publishes it while late filings still arrive).
FFLOW — net flows (CAPTC_DIA − RESG_DIA of the informe diário) summed per fund and month and grouped by the CVM
  classification (Ações, Renda Fixa, Multimercado, Cambial, others) or by manager through the registry, over the
  last 1, 3 and 12 complete months, with net assets at the end, the flow as % of net assets at the start of the
  window, the month to date and the top funds by inflow and outflow. Fund-of-funds classes (Classe_Cotas = S, or FIC
  in the name) are left out unless fic=1: their money reaches the master fund too and would be counted twice.
  FFLOW <CNPJ>: one fund month by month (net assets, flows, quota return, holders). During the Res. 175 migration a
  fund can be reported twice in a month, under the old (FI) and the new label (CLASSES - FIF): when both cover the
  same days the one with more days is kept (the new one on a tie), otherwise they are joined; an exact repeat of a
  fund-day is dropped. Subclasses are summed into their class (a blank-subclass row equal to their total is taken as
  the total instead); the quota return follows one series throughout, and a monthly quota move beyond ±50% (a split
  or restructuring) gives no return.
FIIM [ticker|CNPJ] — the FII monthly report: net assets, holders (individuals), NAV per unit, the month's
  distribution yield (on NAV, as filed), effective and NAV returns, administration fee and asset mix; the latest
  version (Versao) of each month with its delivery date (Data_Entrega, point in time). DY 12m = Σ of the last 12
  monthly yields; 12-month returns are compounded. The ticker is derived from the ISIN (BR + 4-letter code → code + 11).
Loading: each request parses at most `budget` new or expired files (newest first) and lists the rest in `missing`,
so the UI keeps asking and shows progress instead of one long wait. Raw zips stay in the shared raw cache, parsed
rows in sqlite under a (kind, period) marker holding the raw file's fetch time: a new download is parsed again.
Only the newest KEEP_POSITIONS CDA months keep fund-level positions; older months keep per-ticker totals. Fixtures
mode runs the same pipeline over synthetic files, under markers that never mix with live ones.
Routes are exposed via ROUTES_GET.
"""

import math
import re
import threading
import time
import unicodedata
import zipfile
from collections import defaultdict
from datetime import timedelta
from functools import lru_cache

from . import config, fixtures, store
from .calendar_br import is_business_day
from .net import SourceError
from .sources import cvm_funds as src
from .sources.cvm_funds import digits, fmt_cnpj, num

KEEP_POSITIONS = 3      # CDA months with fund-level positions (current, previous, one spare for a partial month)
HIST_MAX = 13
FLOW_KEYS = 14          # month to date + 12 complete months + the base month of the 12M window
WINDOWS = (1, 3, 12)
PARTIAL_FUNDS = 0.9
MAX_MONTHLY_MOVE = 0.5
DAY = 86400
CLASSES = {"ACOES": ("Ações", "Equity"), "RF": ("Renda fixa", "Fixed income"), "MULTI": ("Multimercado", "Multi-asset"),
           "CAMBIAL": ("Cambial", "FX"), "OUTROS": ("Outros / sem cadastro", "Other / unregistered")}
_TICKER = re.compile(r"^[A-Z0-9]{4}\d{1,2}$")
_ISIN = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}\d$")
_FII_TICKER = re.compile(r"^[A-Z]{4}\d{2}[A-Z]?$")
_FIC_NAME = re.compile(r"\bFIC\b|\bFICFI\b|EM COTAS DE", re.I)
_LOCKS = {k: threading.Lock() for k in ("cda", "diario", "reg", "fii")}

SCHEMA = """
CREATE TABLE IF NOT EXISTS cvmf_loaded (
  kind TEXT NOT NULL, period TEXT NOT NULL, fixture INTEGER NOT NULL, fetched_at TEXT NOT NULL, checked REAL NOT NULL,
  positions INTEGER NOT NULL DEFAULT 0, n_funds INTEGER, last_day TEXT, bad_rows INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (kind, period));
CREATE TABLE IF NOT EXISTS cvmf_cda_pos (
  code TEXT NOT NULL, period TEXT NOT NULL, cnpj TEXT NOT NULL, isin TEXT, qty REAL, value REAL, lent_qty REAL,
  lent_value REAL, short_qty REAL, short_value REAL, buy_value REAL, sell_value REAL, confid INTEGER,
  PRIMARY KEY (code, period, cnpj));
CREATE TABLE IF NOT EXISTS cvmf_cda_fund (
  period TEXT NOT NULL, cnpj TEXT NOT NULL, tp TEXT, name TEXT, pl REAL, PRIMARY KEY (period, cnpj));
CREATE TABLE IF NOT EXISTS cvmf_cda_agg (
  code TEXT NOT NULL, period TEXT NOT NULL, isin TEXT, label TEXT, holders INTEGER, qty REAL, value REAL,
  lent_value REAL, short_holders INTEGER, short_value REAL, PRIMARY KEY (code, period));
CREATE INDEX IF NOT EXISTS ix_cvmf_cda_agg_isin ON cvmf_cda_agg(isin);
CREATE TABLE IF NOT EXISTS cvmf_flow (
  period TEXT NOT NULL, cnpj TEXT NOT NULL, tp TEXT, captc REAL, resg REAL, pl_start REAL, pl_end REAL,
  quota_end REAL, quota_sub TEXT, cotst INTEGER, last_day TEXT, days INTEGER, PRIMARY KEY (period, cnpj));
CREATE INDEX IF NOT EXISTS ix_cvmf_flow_cnpj ON cvmf_flow(cnpj);
CREATE TABLE IF NOT EXISTS cvmf_reg (
  cnpj TEXT PRIMARY KEY, name TEXT, classe TEXT NOT NULL, classe_raw TEXT, anbima TEXT, fic INTEGER NOT NULL,
  gestor TEXT, gestor_doc TEXT, gestor_key TEXT, admin TEXT, admin_cnpj TEXT, situacao TEXT, level TEXT);
CREATE TABLE IF NOT EXISTS cvmf_fii (
  cnpj TEXT NOT NULL, ref TEXT NOT NULL, versao INTEGER, delivered TEXT, name TEXT, isin TEXT, segment TEXT,
  mandate TEXT, gestao TEXT, admin TEXT, admin_cnpj TEXT, publico TEXT, started TEXT, listed INTEGER,
  cotistas INTEGER, cotistas_pf INTEGER, ativo REAL, pl REAL, cotas REAL, nav REAL, fee REAL, ret_eff REAL,
  ret_nav REAL, dy REAL, amort REAL, real_estate REAL, securities REAL, fii_units REAL, liquidity REAL,
  income_due REAL, liabilities REAL, PRIMARY KEY (cnpj, ref));
"""

_ready: set[int] = set()


def db():
    conn = store.db()
    if id(conn) not in _ready:
        conn.executescript(SCHEMA)
        _ready.add(id(conn))
    return conn


def _q(sql: str, params=()) -> list[dict]:
    return [dict(r) for r in db().execute(sql, params).fetchall()]


def _one(sql: str, params=()) -> dict | None:
    r = db().execute(sql, params).fetchone()
    return dict(r) if r else None


# ------------------------------------------------------------------ small helpers

@lru_cache(maxsize=4096)
def fold(s: str) -> str:
    """Accent-free, lower-case, single-spaced (for matching CVM labels and names)."""
    return " ".join(unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower().split())


def _cell(row: list[str], i: int | None) -> str | None:
    return (" ".join(row[i].split()) or None) if i is not None else None


def _int(v: str | None) -> int | None:
    x = num(v)
    return int(x) if x is not None else None


def _sum(xs) -> float | None:
    vals = [x for x in xs if x is not None]
    return sum(vals) if vals else None


def _ym(key: str | None) -> str | None:
    """'202609' -> '2026-09'; a year ('2026') or 'registro' stays as is."""
    return f"{key[:4]}-{key[4:]}" if key and len(key) == 6 else key


def _shift(key: str, months: int) -> str:
    n = int(key[:4]) * 12 + int(key[4:]) - 1 + months
    return f"{n // 12}{n % 12 + 1:02d}"


def _in(keys) -> str:
    """SQL list of period keys (validated digits only, so they can be inlined)."""
    keys = list(keys)
    assert all(re.fullmatch(r"\d{4,6}", k) for k in keys)
    return "(" + ",".join(f"'{k}'" for k in keys) + ")" if keys else "('')"


def _budget(v) -> int:
    return max(1, min(int(v or 2), 6))


def _public_doc(doc: str | None) -> str | None:
    """A manager's CNPJ for display; a natural person's CPF is personal data and is never returned."""
    return fmt_cnpj(doc) if doc and len(doc) == 14 else None


def _note(pt: str, en: str) -> dict:
    return {"pt": pt, "en": en}


# ------------------------------------------------------------------ loading (markers, budget)

def _ttl(kind: str, rank: int) -> float:
    """Re-check age of a parsed file by kind and recency (rank 0 = newest): recent CDA months and the open informe
    diário month are rewritten by CVM as filings arrive; old months and years rarely change."""
    if kind == "cda":
        return 3 * DAY if rank < KEEP_POSITIONS else 60 * DAY
    if kind == "diario":
        return DAY / 2 if rank == 0 else 3 * DAY if rank == 1 else 30 * DAY
    if kind == "fii":
        return 3 * DAY if rank == 0 else 30 * DAY
    return 7 * DAY


def _marks(kind: str) -> dict[str, dict]:
    return {r["period"]: r for r in _q("SELECT * FROM cvmf_loaded WHERE kind=? AND fixture=?",
                                       (kind, int(config.MODE == "fixtures")))}


def _save_mark(conn, kind: str, key: str, meta: dict, positions: int = 0, n_funds: int | None = None,
               last_day: str | None = None, bad_rows: int = 0) -> dict:
    mark = {"kind": kind, "period": key, "fixture": int(config.MODE == "fixtures"), "fetched_at": meta["fetched_at"],
            "checked": time.time(), "positions": positions, "n_funds": n_funds, "last_day": last_day, "bad_rows": bad_rows}
    conn.execute("INSERT OR REPLACE INTO cvmf_loaded VALUES (:kind,:period,:fixture,:fetched_at,:checked,:positions,"
                 ":n_funds,:last_day,:bad_rows)", mark)
    return mark


def _ensure(kind: str, keys: list[str], ingest, budget: int, force: bool = False, usable=lambda key, mark: True,
            files: dict[str, str] | None = None) -> dict:
    """Bring `keys` (newest first) up to date. A usable marker younger than its TTL is kept as is; otherwise the file
    is fetched (by its listed name in `files`; net.cached_file, same TTL; force re-downloads the newest) and parsed
    again if it changed — at most
    `budget` fetches. Returns {"marks": usable markers by key, "missing": keys left for a later call, "errors":
    {key: message}, "spent": fetches made, "stale": a refresh failed and an older copy is in use}."""
    out = {"marks": {}, "missing": [], "errors": {}, "spent": 0, "stale": False}
    with _LOCKS[kind]:
        marks = _marks(kind)
        for rank, key in enumerate(keys):
            m = marks.get(key)
            ok = m is not None and usable(key, m)
            renew = force and rank == 0
            if ok and not renew and time.time() - m["checked"] < _ttl(kind, rank):
                out["marks"][key] = m
                continue
            if out["spent"] >= budget:
                if ok:
                    out["marks"][key] = m
                else:
                    out["missing"].append(key)
                continue
            out["spent"] += 1
            try:
                zsrc, meta = src.open_zip(kind, key, 0 if renew else _ttl(kind, rank), (files or {}).get(key))
                out["stale"] |= bool(meta.get("stale"))
                if ok and m["fetched_at"] == meta["fetched_at"]:
                    conn = db()
                    with conn:
                        conn.execute("UPDATE cvmf_loaded SET checked=? WHERE kind=? AND period=?", (time.time(), kind, key))
                    out["marks"][key] = m
                    continue
                out["marks"][key] = ingest(key, zsrc, meta)
            except (SourceError, zipfile.BadZipFile) as e:
                out["errors"][key] = str(e) if isinstance(e, SourceError) else f"{src.SOURCE}: arquivo corrompido"
                if ok:
                    out["marks"][key], out["stale"] = m, True
    return out


def _with_registry(st: dict, budget: int) -> dict:
    """Load the fund registry with what is left of the budget; its key joins `missing` / `errors` when not loaded."""
    reg = _ensure("reg", ["registro"], _ingest_reg, max(0, budget - st["spent"]))
    st["missing"] += reg["missing"]
    st["errors"].update(reg["errors"])
    st["stale"] |= reg["stale"]
    st["registry"] = reg["marks"].get("registro")
    return st


def _status_fields(st: dict) -> dict:
    return {"missing": [_ym(k) for k in st["missing"]], "errors": [f"{_ym(k)}: {e}" for k, e in st["errors"].items()]}


def _provenance(st: dict, key: str | None, label: str) -> dict:
    fx = config.MODE == "fixtures"
    m = st["marks"].get(key) if key else None
    return {"source": fixtures.SOURCE if fx else f"CVM — {label}", "ingested_at": None if fx or not m else m["fetched_at"],
            "stale": st["stale"], "fixture": fx}


# ------------------------------------------------------------------ registry (registro_fundo_classe)

def class_key(raw: str | None) -> str:
    s = fold(raw or "")
    if "acoes" in s:
        return "ACOES"
    if "renda fixa" in s or "referenciado" in s or "curto prazo" in s:
        return "RF"
    if "multimercado" in s:
        return "MULTI"
    if "cambial" in s:
        return "CAMBIAL"
    return "OUTROS"


def _manager_doc(doc: str | None, kind: str | None) -> str | None:
    d = digits(doc)
    if not d:
        return None
    return d.zfill(11 if (kind or "").strip().upper() == "PF" else 14)


def _reg_row(name: str | None, fund: dict, classe_raw: str | None, anbima: str | None, fic: bool, situacao: str | None,
             level: str) -> tuple:
    gestor = fund.get("gestor")
    return (name, class_key(classe_raw), classe_raw, anbima, int(fic or bool(_FIC_NAME.search(name or ""))), gestor,
            fund.get("gestor_doc"), fold(gestor) if gestor else None, fund.get("admin"), fund.get("admin_cnpj"), situacao, level)


def _reg_funds(z: zipfile.ZipFile, name: str) -> tuple[dict, dict]:
    """registro_fundo.csv: one row per fund and co-manager — the first manager listed is kept."""
    rows, by_id = {}, {}
    with src.Csv(z, name) as c:
        i_id, i_cnpj = c.need("ID_Registro_Fundo"), c.need("CNPJ_Fundo")
        i_name, i_sit, i_adm, i_admc = c.col("Denominacao_Social"), c.col("Situacao"), c.col("Administrador"), c.col("CNPJ_Administrador")
        i_gk, i_gd, i_g = c.col("Tipo_Pessoa_Gestor"), c.col("CPF_CNPJ_Gestor"), c.col("Gestor")
        for r in c:
            fid = r[i_id].strip()
            if fid in by_id:
                continue
            fund = {"name": _cell(r, i_name), "gestor": _cell(r, i_g), "gestor_doc": _manager_doc(_cell(r, i_gd), _cell(r, i_gk)),
                    "admin": _cell(r, i_adm), "admin_cnpj": digits(_cell(r, i_admc)) or None}
            by_id[fid] = fund
            rows[digits(r[i_cnpj])] = _reg_row(fund["name"], fund, None, None, False, _cell(r, i_sit), "fundo")
    return rows, by_id


def _reg_classes(z: zipfile.ZipFile, name: str, by_id: dict) -> dict:
    rows = {}
    with src.Csv(z, name) as c:
        i_fid, i_cnpj = c.need("ID_Registro_Fundo"), c.need("CNPJ_Classe")
        i_name, i_sit, i_cls = c.col("Denominacao_Social"), c.col("Situacao"), c.col("Classificacao")
        i_anb, i_cot = c.col("Classificacao_Anbima"), c.col("Classe_Cotas")
        for r in c:
            fund = by_id.get(r[i_fid].strip(), {})
            fic = fold(_cell(r, i_cot) or "") in ("s", "sim")
            rows[digits(r[i_cnpj])] = _reg_row(_cell(r, i_name) or fund.get("name"), fund, _cell(r, i_cls), _cell(r, i_anb),
                                               fic, _cell(r, i_sit), "classe")
    return rows


def _ingest_reg(key: str, zsrc, meta: dict) -> dict:
    with zipfile.ZipFile(zsrc) as z:
        fundo, classe = src.member(z, "registro_fundo"), src.member(z, "registro_classe")
        if not fundo or not classe:
            raise SourceError(src.SOURCE, "cadastro de fundos sem registro_fundo/registro_classe / fund registry without registro_fundo/registro_classe")
        funds, by_id = _reg_funds(z, fundo)
        rows = {**funds, **_reg_classes(z, classe, by_id)}   # a class row is more specific than its fund's
    conn = db()
    with conn:
        conn.execute("DELETE FROM cvmf_reg")
        conn.executemany("INSERT INTO cvmf_reg VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", [(k, *v) for k, v in rows.items() if k])
        return _save_mark(conn, "reg", key, meta, n_funds=len(rows))


# ------------------------------------------------------------------ CDA (FHLD)

Q, V, LQ, LV, SQ, SV, BUY, SELL, CONF = range(9)


@lru_cache(maxsize=256)
def holding_kind(tp_aplic: str) -> str | None:
    """CDA block 4 TP_APLIC -> 'long' | 'lent' | 'short' | None (options, futures, debentures, subscription rights…)."""
    s = fold(tp_aplic)
    if s.startswith("obrigacoes por acoes"):
        return "short"
    if s.startswith("acoes e outros tvm cedidos"):
        return "lent"
    if s == "acoes" or s.startswith("certificado ou recibo de deposito") or "depositary receipt" in s or "depository receipt" in s:
        return "long"
    return None


def _cda_funds(z: zipfile.ZipFile) -> tuple[dict, int]:
    """Net assets of every fund in the PL members (cda_fi_PL_ and cda_fie_PL_); the first member listing a fund wins."""
    funds, bad = {}, 0
    for name in src.members(z, "_PL_"):
        with src.Csv(z, name, src.FI_ALIASES) as c:
            i_tp, i_cnpj, i_name, i_pl = c.col("TP_FUNDO_CLASSE"), c.need("CNPJ_FUNDO_CLASSE"), c.col("DENOM_SOCIAL"), c.need("VL_PATRIM_LIQ")
            seen = set(funds)
            for r in c:
                cnpj = digits(r[i_cnpj])
                if cnpj not in seen:
                    funds[cnpj] = [_cell(r, i_tp), _cell(r, i_name), num(r[i_pl])]
            bad += c.bad
    return funds, bad


def _cda_scan(z: zipfile.ZipFile) -> dict:
    """PL files → funds; block 4 files → sums per (ticker, ISIN, fund) of [qty, value, lent qty/value, short
    qty/value, bought, sold, confidential flag]. A fund already read from one block-4 member is skipped in the next,
    so a month carried under both the cda_fi_ and the cda_fie_ names is not counted twice."""
    funds, bad = _cda_funds(z)
    n_funds = len(funds)
    names = src.members(z, "_BLC_4_")
    if not names:
        raise SourceError(src.SOURCE, "CDA sem o bloco 4 (ações) / CDA without block 4 (equities)")
    acc: dict[tuple[str, str, str], list[float]] = {}
    labels: dict[str, str] = {}
    owner: dict[str, str] = {}
    when = None
    for name in names:
        when, bad = _blc4_scan(z, name, funds, acc, labels, owner, when, bad)
    return {"funds": funds, "n_funds": n_funds, "acc": acc, "labels": labels, "date": when, "bad": bad}


def _blc4_scan(z: zipfile.ZipFile, name: str, funds: dict, acc: dict, labels: dict, owner: dict, when: str | None,
               bad: int) -> tuple[str | None, int]:
    with src.Csv(z, name, src.FI_ALIASES) as c:
        i_tp, i_cnpj, i_name, i_dt = c.col("TP_FUNDO_CLASSE"), c.need("CNPJ_FUNDO_CLASSE"), c.col("DENOM_SOCIAL"), c.col("DT_COMPTC")
        i_ap, i_code, i_isin, i_desc = c.need("TP_APLIC"), c.col("CD_ATIVO"), c.col("CD_ISIN"), c.col("DS_ATIVO")
        i_qty, i_val, i_buy, i_sell = c.need("QT_POS_FINAL"), c.need("VL_MERC_POS_FINAL"), c.col("VL_AQUIS_NEGOC"), c.col("VL_VENDA_NEGOC")
        i_conf = c.col("DT_CONFID_APLIC")
        for r in c:
            kind = holding_kind(r[i_ap])
            if kind is None:
                continue
            ticker = r[i_code].strip().upper() if i_code is not None else ""
            isin = r[i_isin].strip().upper() if i_isin is not None else ""
            ticker, isin = (ticker if _TICKER.match(ticker) else ""), (isin if _ISIN.match(isin) else "")
            if not (ticker or isin):
                continue
            cnpj = digits(r[i_cnpj])
            if owner.setdefault(cnpj, name) != name:
                continue
            if cnpj not in funds:
                funds[cnpj] = [_cell(r, i_tp), _cell(r, i_name), None]
            if when is None and i_dt is not None:
                when = r[i_dt].strip() or None
            if i_desc is not None and (ticker or isin) not in labels:
                labels[ticker or isin] = " ".join(r[i_desc].split())
            qty, val = abs(num(r[i_qty]) or 0.0), abs(num(r[i_val]) or 0.0)
            a = acc.get((ticker, isin, cnpj))
            if a is None:
                a = acc[(ticker, isin, cnpj)] = [0.0] * 9
            if kind == "short":
                a[SQ] += qty
                a[SV] += val
            else:
                a[Q] += qty
                a[V] += val
                if kind == "lent":
                    a[LQ] += qty
                    a[LV] += val
                else:
                    a[BUY] += (num(r[i_buy]) or 0.0) if i_buy is not None else 0.0
                    a[SELL] += (num(r[i_sell]) or 0.0) if i_sell is not None else 0.0
            if i_conf is not None and r[i_conf].strip():
                a[CONF] = 1.0
        bad += c.bad
    return when, bad


def canonical(acc: dict) -> tuple[dict, dict, dict]:
    """Fold rows reported by ISIN only into the ticker that carries the same ISIN elsewhere in the file (the most
    valuable one). Returns positions {(code, cnpj): sums}, their ISIN {(code, cnpj): isin} and each code's ISIN."""
    weight: dict[tuple[str, str], float] = defaultdict(float)
    for (ticker, isin, _cnpj), a in acc.items():
        if ticker and isin:
            weight[(isin, ticker)] += a[V] + a[SV]
    ticker_of = {isin: ticker for (isin, ticker), _w in sorted(weight.items(), key=lambda kv: kv[1])}
    pos: dict[tuple[str, str], list[float]] = {}
    pos_isin: dict[tuple[str, str], str] = {}
    isin_weight: dict[tuple[str, str], float] = defaultdict(float)
    for (ticker, isin, cnpj), a in acc.items():
        code = ticker or ticker_of.get(isin) or isin
        p = pos.get((code, cnpj))
        if p is None:
            pos[(code, cnpj)] = list(a)
        else:
            for i in range(CONF):
                p[i] += a[i]
            p[CONF] = max(p[CONF], a[CONF])
        if isin:
            pos_isin.setdefault((code, cnpj), isin)
            isin_weight[(code, isin)] += a[V] + a[SV]
    code_isin = {code: isin for (code, isin), _w in sorted(isin_weight.items(), key=lambda kv: kv[1])}
    return pos, pos_isin, code_isin


def _cda_totals(pos: dict) -> dict[str, list]:
    """Per code: [holders, qty, value, lent value, short holders, short value]."""
    agg: dict[str, list] = {}
    for (code, _cnpj), a in pos.items():
        g = agg.setdefault(code, [0, 0.0, 0.0, 0.0, 0, 0.0])
        g[0] += a[Q] > 0
        g[1] += a[Q]
        g[2] += a[V]
        g[3] += a[LV]
        g[4] += a[SQ] > 0
        g[5] += a[SV]
    return agg


def _ingest_cda(key: str, zsrc, meta: dict, positions: bool) -> dict:
    with zipfile.ZipFile(zsrc) as z:
        scan = _cda_scan(z)
    pos, pos_isin, code_isin = canonical(scan["acc"])
    labels = scan["labels"]
    conn = db()
    with conn:
        for table in ("cvmf_cda_agg", "cvmf_cda_pos", "cvmf_cda_fund"):
            conn.execute(f"DELETE FROM {table} WHERE period=?", (key,))
        conn.executemany("INSERT INTO cvmf_cda_agg VALUES (?,?,?,?,?,?,?,?,?,?)",
                         [(code, key, code_isin.get(code), labels.get(code) or labels.get(code_isin.get(code, "")), *g)
                          for code, g in _cda_totals(pos).items()])
        if positions:
            conn.executemany("INSERT INTO cvmf_cda_pos VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                             [(code, key, cnpj, pos_isin.get((code, cnpj)), *a[:CONF], int(a[CONF] > 0))
                              for (code, cnpj), a in pos.items()])
            conn.executemany("INSERT INTO cvmf_cda_fund VALUES (?,?,?,?,?)", [(key, k, *f) for k, f in scan["funds"].items()])
        return _save_mark(conn, "cda", key, meta, positions=int(positions), n_funds=scan["n_funds"],
                          last_day=scan["date"], bad_rows=scan["bad"])


def _prune_cda(keep: set[str]) -> None:
    """Fund-level positions only for the newest months (and only for the current mode's markers)."""
    fx = int(config.MODE == "fixtures")
    conn = db()
    with _LOCKS["cda"], conn:
        drop = [r["period"] for r in _q("SELECT period, fixture FROM cvmf_loaded WHERE kind='cda' AND positions=1")
                if r["period"] not in keep or r["fixture"] != fx]
        for p in drop:
            conn.execute("DELETE FROM cvmf_cda_pos WHERE period=?", (p,))
            conn.execute("DELETE FROM cvmf_cda_fund WHERE period=?", (p,))
            conn.execute("UPDATE cvmf_loaded SET positions=0 WHERE kind='cda' AND period=?", (p,))


def _resolve_code(q: str, periods: list[str]) -> tuple[str, str | None, str | None]:
    """(code, ISIN, label) of a ticker or ISIN query among the loaded months."""
    col = "isin" if _ISIN.match(q) else "code"
    r = _one(f"SELECT code, isin, label FROM cvmf_cda_agg WHERE {col}=? AND period IN {_in(periods)} "
             "ORDER BY period DESC, value DESC LIMIT 1", (q,))
    if not r:
        return q, (q if col == "isin" else None), None
    return r["code"], r["isin"], r["label"]


_POS_SQL = """SELECT p.cnpj, p.qty, p.value, p.lent_qty, p.lent_value, p.short_qty, p.short_value, p.buy_value,
  p.sell_value, p.confid, f.name, f.tp, f.pl, r.name AS reg_name, r.gestor, r.gestor_doc, r.admin, r.classe
  FROM cvmf_cda_pos p LEFT JOIN cvmf_cda_fund f ON f.period = p.period AND f.cnpj = p.cnpj
  LEFT JOIN cvmf_reg r ON r.cnpj = p.cnpj WHERE p.code = ? AND p.period = ?"""


def _status(qty: float, prev: float) -> str:
    if prev <= 0 < qty:
        return "new"
    if qty <= 0 < prev:
        return "exited"
    return "up" if qty > prev else "down" if qty < prev else "same"


def holder_rows(now: dict, before: dict | None) -> list[dict]:
    """One row per fund long the code this month or last month (exits included), largest position first."""
    out = []
    for cnpj in now.keys() | (before or {}).keys():
        n, b = now.get(cnpj), (before or {}).get(cnpj)
        qty, pq = (n or {}).get("qty") or 0.0, (b or {}).get("qty") or 0.0
        if qty <= 0 and pq <= 0:
            continue
        info = n or b
        value = (n or {}).get("value") or 0.0
        pl = (n or {}).get("pl")
        out.append({
            "cnpj": fmt_cnpj(cnpj), "name": info["name"] or info["reg_name"], "tp": info["tp"], "classe": info["classe"],
            "gestor": info["gestor"], "gestor_doc": _public_doc(info["gestor_doc"]), "admin": info["admin"],
            "qty": qty, "value": value, "pct_pl": value / pl if pl and pl > 0 and qty > 0 else None,
            "prev_qty": pq if before is not None else None, "prev_value": (b or {}).get("value") if before is not None else None,
            "chg_qty": qty - pq if before is not None else None,
            "chg_pct": (qty - pq) / pq if before is not None and pq > 0 else None,
            "status": _status(qty, pq) if before is not None else None,
            "lent_qty": (n or {}).get("lent_qty") or None, "lent_value": (n or {}).get("lent_value") or None,
            "buy_value": (n or {}).get("buy_value") or None,
            "sell_value": (n or {}).get("sell_value") or None, "confid": bool((n or {}).get("confid")),
            "_doc": info["gestor_doc"] or ""})
    out.sort(key=lambda r: (-r["value"], -(r["prev_value"] or 0.0)))
    return out


def concentration(values: list[float]) -> dict:
    total = sum(values)
    if total <= 0:
        return {"top5": None, "top10": None, "hhi": None}
    shares = sorted((v / total for v in values), reverse=True)
    return {"top5": sum(shares[:5]), "top10": sum(shares[:10]), "hhi": sum(s * s for s in shares) * 10_000}


def by_manager(rows: list[dict], with_prev: bool) -> list[dict]:
    total = sum(r["value"] for r in rows)
    groups: dict[str, dict] = {}
    for r in rows:
        g = groups.setdefault(r["_doc"], {"gestor": r["gestor"], "gestor_doc": r["gestor_doc"], "funds": 0, "value": 0.0,
                                          "qty": 0.0, "chg_qty": 0.0 if with_prev else None})
        g["funds"] += r["qty"] > 0
        g["value"] += r["value"]
        g["qty"] += r["qty"]
        if with_prev:
            g["chg_qty"] += r["chg_qty"]
    out = sorted(groups.values(), key=lambda g: -g["value"])
    for g in out:
        g["share"] = g["value"] / total if total > 0 else None
    return out


def _short_rows(now: dict, before: dict | None) -> list[dict]:
    rows = [{"cnpj": fmt_cnpj(k), "name": n["name"] or n["reg_name"], "gestor": n["gestor"], "short_qty": n["short_qty"],
             "short_value": n["short_value"],
             "prev_short_qty": ((before or {}).get(k) or {}).get("short_qty") if before is not None else None}
            for k, n in now.items() if (n["short_qty"] or 0) > 0]
    return sorted(rows, key=lambda r: -(r["short_value"] or 0.0))


def _summary(rows: list[dict], shorts: list[dict], managers: list[dict], with_prev: bool) -> dict:
    held = [r for r in rows if r["qty"] > 0]

    def count(status: str) -> int | None:
        return sum(1 for r in rows if r["status"] == status) if with_prev else None
    return {"holders": len(held), "holders_prev": sum(1 for r in rows if (r["prev_qty"] or 0) > 0) if with_prev else None,
            "value": sum(r["value"] for r in held), "qty": sum(r["qty"] for r in held),
            "value_prev": sum(r["prev_value"] or 0.0 for r in rows) if with_prev else None,
            "qty_prev": sum(r["prev_qty"] or 0.0 for r in rows) if with_prev else None,
            "new": count("new"), "exited": count("exited"), "up": count("up"), "down": count("down"),
            "lent_value": _sum(r["lent_value"] for r in held), "buy_value": _sum(r["buy_value"] for r in held),
            "sell_value": _sum(r["sell_value"] for r in held), "managers": sum(1 for g in managers if g["funds"]),
            "short_holders": len(shorts), "short_value": sum(s["short_value"] or 0.0 for s in shorts),
            **concentration([r["value"] for r in held])}


def holders(query: str, period: str | None = None, months: int = KEEP_POSITIONS, budget: int = 2, force: bool = False) -> dict:
    q = query.strip().upper()
    if not (_TICKER.match(q) or _ISIN.match(q)):
        raise ValueError(f"{query}: informe um ticker (PETR4, TAEE11) ou um ISIN (BRPETRACNPR6) / {query}: enter a ticker (PETR4, TAEE11) or an ISIN (BRPETRACNPR6)")
    pub = src.published("cda", force)
    keys = pub["keys"]
    months = max(KEEP_POSITIONS, min(int(months), HIST_MAX))
    keep = set(keys[-KEEP_POSITIONS:])
    budget = _budget(budget)
    st = _ensure("cda", keys[-months:][::-1], lambda k, z, m: _ingest_cda(k, z, m, k in keep), budget, force,
                 usable=lambda k, m: k not in keep or bool(m["positions"]), files=pub["files"])
    _prune_cda(keep)
    _with_registry(st, budget)
    held = sorted((k for k, m in st["marks"].items() if m["positions"]), reverse=True)
    base = {"query": q, **_status_fields(st), "notes": _fhld_notes()}
    if not held:
        if st["errors"] and not st["missing"]:
            raise SourceError(src.SOURCE, next(iter(st["errors"].values())))
        return {**base, "loading": True, "holders": [], **_provenance(st, None, "CDA")}
    marks = st["marks"]
    partial = held[0] if len(held) > 1 and (marks[held[0]]["n_funds"] or 0) < PARTIAL_FUNDS * (marks[held[1]]["n_funds"] or 0) else None
    cur = (period or "").replace("-", "") or (held[1] if partial else held[0])
    if cur not in held:
        raise ValueError(f"mês {period} não carregado; disponíveis: {', '.join(_ym(k) for k in held)} / month {period} not loaded; available: {', '.join(_ym(k) for k in held)}")
    prev = next((k for k in held if k < cur), None)
    code, isin, label = _resolve_code(q, sorted(marks))
    now = {r["cnpj"]: r for r in _q(_POS_SQL, (code, cur))}
    before = {r["cnpj"]: r for r in _q(_POS_SQL, (code, prev))} if prev else None
    rows = holder_rows(now, before)
    shorts = _short_rows(now, before)
    managers = by_manager(rows, prev is not None)
    summary = _summary(rows, shorts, managers, prev is not None)
    for r in rows:
        del r["_doc"]
    hist = {r["period"]: r for r in _q(f"SELECT period, holders, qty, value, short_holders, short_value FROM cvmf_cda_agg "
                                       f"WHERE code=? AND period IN {_in(marks)}", (code,))}
    history = [{"period": _ym(k), **{c: (hist.get(k) or {}).get(c, 0) for c in ("holders", "qty", "value", "short_holders", "short_value")}}
               for k in sorted(marks)]
    notes = base["notes"] + ([_note(f"{_ym(partial)} ainda incompleto na CVM ({marks[partial]['n_funds']} fundos contra "
                                     f"{marks[held[1]]['n_funds']} no mês anterior): mostrando {_ym(cur)}.",
                                     f"{_ym(partial)} is still incomplete at CVM ({marks[partial]['n_funds']} funds against "
                                     f"{marks[held[1]]['n_funds']} the month before): showing {_ym(cur)}.")] if partial else [])
    return {**base, "notes": notes, "code": code, "isin": isin, "label": label, "period": _ym(cur), "prev_period": _ym(prev),
            "date": marks[cur]["last_day"], "periods": [_ym(k) for k in held], "partial_period": _ym(partial),
            "summary": summary, "holders": rows, "shorts": shorts, "by_manager": managers, "history": history,
            "registry": st["registry"] is not None, "bad_rows": marks[cur]["bad_rows"],
            **_provenance(st, cur, f"CDA (cda_fi_{cur}.zip)")}


def _fhld_notes() -> list[dict]:
    return [
        _note("Carteiras de fim de mês informadas à CVM (CDA, bloco 4: ações, units, BDRs, ações emprestadas e vendidas "
              "com aluguel). O arquivo sai cerca de 40 dias após o mês; posições em sigilo (até 90 dias, prorrogável) só "
              "aparecem quando o sigilo acaba e a CVM republica o mês.",
              "Month-end portfolios filed with CVM (CDA, block 4: shares, units, BDRs, lent shares and borrowed-and-sold "
              "shares). The file comes out about 40 days after the month; confidential positions (up to 90 days, "
              "extendable) appear only when confidentiality ends and CVM republishes the month."),
        _note("Só fundos registrados na CVM: ficam de fora investidores estrangeiros diretos, pessoas físicas, tesourarias "
              "e fundos de pensão fora de fundos. Posições informadas só no bloco 8 (sem código de negociação) não entram.",
              "CVM-registered funds only: foreign investors holding directly, individuals, bank treasuries and pension "
              "plans outside funds are not included. Positions reported only in block 8 (no trading code) are left out."),
        _note("Variação em quantidade de ações contra o mês anterior: um desdobramento ou grupamento no intervalo aparece "
              "como variação em todos os detentores. % do PL = valor da posição ÷ patrimônio do fundo no mês (cda_fi_PL).",
              "Change in shares against the month before: a split or reverse split in between shows as a change for "
              "every holder. % of NAV = position value ÷ the fund's net assets that month (cda_fi_PL)."),
    ]


# ------------------------------------------------------------------ informe diário (FFLOW)

# per (cnpj, subclass, new label): day mask, subscriptions, redemptions, first day, its net assets, last day, its net
# assets, quota and holders, days, label
M, CAP, RES, D0, PL0, D1, PL1, QT1, COT1, DAYS, TP = range(11)


@lru_cache(maxsize=64)
def new_label(tp: str) -> bool:
    """Res. 175 label (CLASSES - FIF, FIF, CLASSE FIF/FAPI…) as opposed to the old one (FI, FAPI, FMP-FGTS…)."""
    s = fold(tp)
    return "classe" in s or s == "fif"


def _diario_scan(c: src.Csv, key: str) -> tuple[dict, str | None]:
    i_tp, i_cnpj, i_sub, i_dt = c.col("TP_FUNDO_CLASSE"), c.need("CNPJ_FUNDO_CLASSE"), c.col("ID_SUBCLASSE"), c.need("DT_COMPTC")
    i_q, i_pl, i_cap, i_res, i_cot = c.need("VL_QUOTA"), c.need("VL_PATRIM_LIQ"), c.need("CAPTC_DIA"), c.need("RESG_DIA"), c.col("NR_COTST")
    month, acc, last = _ym(key), {}, None
    for r in c:
        day = r[i_dt].strip()
        if day[:7] != month:
            continue
        tp = r[i_tp].strip() if i_tp is not None else ""
        k = (digits(r[i_cnpj]), r[i_sub].strip() if i_sub is not None else "", new_label(tp))
        bit = 1 << int(day[8:10])
        a = acc.get(k)
        if a is None:
            a = acc[k] = [0, 0.0, 0.0, None, None, None, None, None, None, 0, tp]
        elif a[M] & bit:
            continue
        pl = num(r[i_pl])
        a[M] |= bit
        a[CAP] += num(r[i_cap]) or 0.0
        a[RES] += num(r[i_res]) or 0.0
        a[DAYS] += 1
        if a[D0] is None or day < a[D0]:
            a[D0], a[PL0] = day, pl
        if a[D1] is None or day > a[D1]:
            a[D1], a[PL1], a[QT1], a[COT1] = day, pl, num(r[i_q]), _int(r[i_cot]) if i_cot is not None else None
        if last is None or day > last:
            last = day
    return acc, last


def join_labels(new: list, old: list) -> list:
    """One fund-month reported under both the new and the old label of the Res. 175 migration."""
    if new[M] & old[M]:
        return new if new[DAYS] >= old[DAYS] else old
    first, second = (old, new) if old[D0] < new[D0] else (new, old)
    return [first[M] | second[M], first[CAP] + second[CAP], first[RES] + second[RES], first[D0], first[PL0],
            second[D1], second[PL1], second[QT1], second[COT1], first[DAYS] + second[DAYS], second[TP]]


def class_total(subs: dict[str, list]) -> tuple:
    """(label, subscriptions, redemptions, net assets first/last day, quota, quota series id, holders, last day, days)
    of a class from its subclass entries: summed, unless a blank-subclass row already equals their total."""
    blank = subs.get("")
    named = sorted(((s, a) for s, a in subs.items() if s), key=lambda x: x[0])
    total = sum(a[PL1] or 0.0 for _, a in named)
    if blank is not None and (not named or (total and abs((blank[PL1] or 0.0) - total) <= 0.01 * abs(total))):
        parts = [("", blank)]
    else:
        parts = ([("", blank)] if blank is not None else []) + named
    sub, q = parts[0]
    return (q[TP], sum(a[CAP] for _, a in parts), sum(a[RES] for _, a in parts), _sum(a[PL0] for _, a in parts),
            _sum(a[PL1] for _, a in parts), q[QT1], sub, _sum(a[COT1] for _, a in parts), max(a[D1] for _, a in parts),
            max(a[DAYS] for _, a in parts))


def fund_months(acc: dict) -> dict[str, tuple]:
    by_sub: dict[tuple[str, str], list] = {}
    for (cnpj, sub, new), a in acc.items():
        other = by_sub.pop((cnpj, sub), None)
        by_sub[(cnpj, sub)] = a if other is None else join_labels(a, other) if new else join_labels(other, a)
    classes: dict[str, dict[str, list]] = {}
    for (cnpj, sub), a in by_sub.items():
        classes.setdefault(cnpj, {})[sub] = a
    return {cnpj: class_total(subs) for cnpj, subs in classes.items()}


def _ingest_diario(key: str, zsrc, meta: dict) -> dict:
    with zipfile.ZipFile(zsrc) as z:
        name = src.member(z, "inf_diario_fi")
        if not name:
            raise SourceError(src.SOURCE, f"inf_diario_fi_{key}.zip sem o CSV do informe / inf_diario_fi_{key}.zip without the report CSV")
        with src.Csv(z, name, src.FI_ALIASES) as c:
            acc, last = _diario_scan(c, key)
            bad = c.bad
    funds = fund_months(acc)
    conn = db()
    with conn:
        conn.execute("DELETE FROM cvmf_flow WHERE period=?", (key,))
        conn.executemany("INSERT INTO cvmf_flow VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", [(key, k, *v) for k, v in funds.items() if k])
        return _save_mark(conn, "diario", key, meta, n_funds=len(funds), last_day=last, bad_rows=bad)


def _month_open(key: str, mark: dict) -> bool:
    """The month's file stops before its last business day (the informe diário of the month in progress)."""
    d = src.month_end(key)
    while not is_business_day(d):
        d -= timedelta(days=1)
    return not mark["last_day"] or mark["last_day"] < d.isoformat()


def _flow_state(budget: int, force: bool) -> dict:
    pub = src.published("diario", force)
    budget = _budget(budget)
    st = _with_registry(_ensure("diario", pub["keys"][-FLOW_KEYS:][::-1], _ingest_diario, budget, force, files=pub["files"]),
                        budget)
    loaded = sorted(st["marks"])
    if not loaded and st["errors"] and not st["missing"]:
        raise SourceError(src.SOURCE, next(iter(st["errors"].values())))
    st["partial"] = loaded[-1] if loaded and _month_open(loaded[-1], st["marks"][loaded[-1]]) else None
    complete = [k for k in loaded if k != st["partial"]]
    st["last"] = complete[-1] if complete else None
    st["windows"] = {w: [_shift(st["last"], -i) for i in range(w)][::-1] for w in WINDOWS} if st["last"] else {}
    st["base"] = {w: _shift(st["last"], -w) for w in WINDOWS} if st["last"] else {}
    return st


def _flow_cols(st: dict) -> str:
    last, part = st["last"], st["partial"]
    cols = [f"SUM(CASE WHEN f.period IN {_in(st['windows'][w])} THEN f.captc - f.resg END) AS net{w}" for w in WINDOWS]
    cols += [f"SUM(CASE WHEN f.period = '{st['base'][w]}' THEN f.pl_end END) AS base{w}" for w in WINDOWS]
    cols += [f"SUM(CASE WHEN f.period = '{last}' THEN f.pl_end END) AS pl",
             f"SUM(CASE WHEN f.period = '{last}' THEN f.cotst END) AS cotistas",
             f"COUNT(CASE WHEN f.period = '{last}' AND f.pl_end > 0 THEN 1 END) AS funds",
             f"SUM(CASE WHEN f.period = '{part}' THEN f.captc - f.resg END) AS mtd" if part else "NULL AS mtd"]
    return ", ".join(cols)


def _flow_where(st: dict, classe: str | None, gestor: str | None, fic: bool) -> tuple[str, list]:
    where, params = [f"f.period IN {_in(st['marks'])}"], []
    if not fic:
        where.append("COALESCE(r.fic, 0) = 0")
    if classe:
        where.append("COALESCE(r.classe, 'OUTROS') = ?")
        params.append(classe)
    if gestor:
        where.append("r.gestor_key LIKE ?")
        params.append(f"%{fold(gestor)}%")
    return " AND ".join(where), params


_NUMS = ("pl", "cotistas", "mtd", *(f"net{w}" for w in WINDOWS), *(f"base{w}" for w in WINDOWS))


def group_totals(funds: list[dict], key, label) -> list[dict]:
    """Sum fund rows into groups; growth{w} = net flow over the window ÷ net assets at its start."""
    groups: dict[str, dict] = {}
    for f in funds:
        g = groups.setdefault(key(f), {"key": key(f), "label": label(f), "funds": 0, **dict.fromkeys(_NUMS)})
        g["funds"] += f["funds"]
        for c in _NUMS:
            if f[c] is not None:
                g[c] = (g[c] or 0) + f[c]
    for g in groups.values():
        for w in WINDOWS:
            g[f"growth{w}"] = g[f"net{w}"] / g[f"base{w}"] if g[f"net{w}"] is not None and (g[f"base{w}"] or 0) > 0 else None
    return list(groups.values())


def monthly_returns(points: dict[str, tuple]) -> dict[str, float]:
    """{period: quota return} from {period: (quota at the month's end, quota series id)}; same series only."""
    out = {}
    for k, (quota, sub) in points.items():
        p = points.get(_shift(k, -1))
        if p and quota and p[0] and p[1] == sub:
            r = quota / p[0] - 1
            if abs(r) <= MAX_MONTHLY_MOVE:
                out[k] = r
    return out


def compound(rets: dict[str, float], keys: list[str]) -> float | None:
    return math.prod(1 + rets[k] for k in keys) - 1 if keys and all(k in rets for k in keys) else None


def _quota_points(cnpjs: list[str], st: dict) -> dict[str, dict[str, tuple]]:
    if not cnpjs:
        return {}
    out: dict[str, dict[str, tuple]] = defaultdict(dict)
    for r in _q(f"SELECT cnpj, period, quota_end, quota_sub FROM cvmf_flow WHERE period IN {_in(st['marks'])} "
                f"AND cnpj IN ({','.join('?' * len(cnpjs))})", cnpjs):
        out[r["cnpj"]][r["period"]] = (r["quota_end"], r["quota_sub"])
    return out


def _fund_view(f: dict, window: int, ret: float | None) -> dict:
    net, start = f[f"net{window}"], f[f"base{window}"]
    return {"cnpj": fmt_cnpj(f["cnpj"]), "name": f["name"], "classe": f["classe"] or "OUTROS", "gestor": f["gestor"],
            "pl": f["pl"], "net": net, "growth": net / start if net is not None and (start or 0) > 0 else None,
            "mtd": f["mtd"], "ret": ret}


def flows(group: str = "classe", classe: str | None = None, gestor: str | None = None, window: int = 3, fic: bool = False,
          n: int = 30, budget: int = 3, force: bool = False) -> dict:
    group = (group or "classe").lower()
    if group not in ("classe", "gestora"):
        raise ValueError("group deve ser classe ou gestora / group must be classe or gestora")
    classe = classe.upper() if classe else None
    if classe and classe not in CLASSES:
        raise ValueError(f"classe deve ser uma de {', '.join(CLASSES)} / classe must be one of {', '.join(CLASSES)}")
    window = int(window)
    if window not in WINDOWS:
        raise ValueError("window deve ser 1, 3 ou 12 / window must be 1, 3 or 12")
    st = _flow_state(budget, force)
    base = {"group": group, "classe": classe, "gestor": gestor or None, "window": window, "fic": fic,
            "classes": [{"key": k, "pt": v[0], "en": v[1]} for k, v in CLASSES.items()], **_status_fields(st),
            "notes": _fflow_notes(), **_provenance(st, st["last"] or st["partial"], "informe diário de fundos")}
    if not st["last"]:
        return {**base, "loading": bool(st["missing"]), "groups": [], "top_in": [], "top_out": [], "series": []}
    where, params = _flow_where(st, classe, gestor, fic)
    funds = _q(f"SELECT f.cnpj, MAX(r.name) AS name, MAX(r.classe) AS classe, MAX(r.gestor) AS gestor, "
               f"MAX(r.gestor_doc) AS gestor_doc, {_flow_cols(st)} FROM cvmf_flow f LEFT JOIN cvmf_reg r ON r.cnpj = f.cnpj "
               f"WHERE {where} GROUP BY f.cnpj", params)
    if group == "classe":
        groups = group_totals(funds, lambda f: f["classe"] or "OUTROS", lambda f: None)
        groups.sort(key=lambda g: list(CLASSES).index(g["key"]))
    else:
        groups = group_totals(funds, lambda f: f["gestor_doc"] or "", lambda f: f["gestor"])
        groups.sort(key=lambda g: -(g["pl"] or 0))
        groups = groups[:max(5, min(int(n), 200))]
        for g in groups:
            g["key"] = _public_doc(g["key"])
    net = f"net{window}"
    ranked = sorted((f for f in funds if f[net] is not None), key=lambda f: f[net])
    top_in, top_out = [f for f in ranked[::-1][:15] if f[net] > 0], [f for f in ranked[:15] if f[net] < 0]
    points = _quota_points([f["cnpj"] for f in top_in + top_out], st)

    def view(f: dict) -> dict:
        return _fund_view(f, window, compound(monthly_returns(points.get(f["cnpj"], {})), st["windows"][window]))
    series = [{"period": _ym(r["period"]), "captc": r["captc"], "resg": r["resg"], "net": r["net"], "pl": r["pl"],
               "partial": r["period"] == st["partial"]}
              for r in _q(f"SELECT f.period, SUM(f.captc) AS captc, SUM(f.resg) AS resg, SUM(f.captc - f.resg) AS net, "
                          f"SUM(f.pl_end) AS pl FROM cvmf_flow f LEFT JOIN cvmf_reg r ON r.cnpj = f.cnpj WHERE {where} "
                          f"GROUP BY f.period ORDER BY f.period", params)]
    total = group_totals(funds, lambda f: "", lambda f: None)
    marks = st["marks"]
    return {**base, "last_month": _ym(st["last"]),
            "partial": {"month": _ym(st["partial"]), "through": marks[st["partial"]]["last_day"]} if st["partial"] else None,
            "coverage": {str(w): {"months": w, "loaded": sum(1 for k in st["windows"][w] if k in marks),
                                  "base": st["base"][w] in marks} for w in WINDOWS},
            "groups": groups, "total": total[0] if total else None, "series": series, "registry": st["registry"] is not None,
            "top_in": [view(f) for f in top_in], "top_out": [view(f) for f in top_out]}


def fund_flow(cnpj: str, budget: int = 3, force: bool = False) -> dict:
    d = digits(cnpj)
    if len(d) != 14:
        raise ValueError(f"{cnpj}: CNPJ deve ter 14 dígitos / {cnpj}: CNPJ must have 14 digits")
    st = _flow_state(budget, force)
    marks = st["marks"]
    rows = _q(f"SELECT * FROM cvmf_flow WHERE cnpj=? AND period IN {_in(marks)} ORDER BY period", (d,))
    reg = _one("SELECT * FROM cvmf_reg WHERE cnpj=?", (d,))
    if not rows and not st["missing"]:
        raise LookupError(f"{fmt_cnpj(d)}: sem informe diário nos meses carregados / {fmt_cnpj(d)}: no daily report in the loaded months")
    rets = monthly_returns({r["period"]: (r["quota_end"], r["quota_sub"]) for r in rows})
    by = {r["period"]: r for r in rows}
    windows = {str(w): {"net": _sum(by[k]["captc"] - by[k]["resg"] for k in ks if k in by), "ret": compound(rets, ks),
                        "months": sum(1 for k in ks if k in by), "of": w} for w, ks in st["windows"].items()}
    last = by.get(st["last"]) or (rows[-1] if rows else {})
    registry = None
    if reg:
        registry = {"name": reg["name"], "classe": reg["classe"], "classe_raw": reg["classe_raw"], "anbima": reg["anbima"],
                    "fic": bool(reg["fic"]), "gestor": reg["gestor"], "gestor_doc": _public_doc(reg["gestor_doc"]),
                    "admin": reg["admin"], "admin_cnpj": _public_doc(reg["admin_cnpj"]), "situacao": reg["situacao"]}
    return {"cnpj": fmt_cnpj(d), "name": (registry or {}).get("name"), "registry": registry, **_status_fields(st),
            "last_month": _ym(st["last"]), "pl": last.get("pl_end"), "cotistas": last.get("cotst"), "windows": windows,
            "months": [{"period": _ym(r["period"]), "pl": r["pl_end"], "captc": r["captc"], "resg": r["resg"],
                        "net": r["captc"] - r["resg"], "ret": rets.get(r["period"]), "cotistas": r["cotst"],
                        "through": r["last_day"], "days": r["days"], "label": r["tp"], "partial": r["period"] == st["partial"]}
                       for r in rows],
            "notes": _fflow_notes(), **_provenance(st, st["last"] or st["partial"], "informe diário de fundos")}


def _fflow_notes() -> list[dict]:
    return [
        _note("Captação líquida = aplicações − resgates do informe diário (CAPTC_DIA − RESG_DIA), somados por fundo e mês. "
              "1M, 3M e 12M = últimos meses completos; o mês em curso aparece à parte (no mês). Crescimento = captação "
              "líquida ÷ patrimônio no início da janela.",
              "Net flow = subscriptions − redemptions from the daily report (CAPTC_DIA − RESG_DIA), summed per fund and "
              "month. 1M, 3M and 12M = the last complete months; the month in progress is shown apart (MTD). Growth = "
              "net flow ÷ net assets at the start of the window."),
        _note("Fundos de cotas (FIC) ficam de fora por padrão: o dinheiro deles chega também ao fundo investido e seria "
              "contado duas vezes. Classe e gestora vêm do cadastro de fundos da CVM; sem cadastro → Outros.",
              "Funds of funds (FIC) are left out by default: their money also reaches the fund they invest in and would "
              "be counted twice. Class and manager come from CVM's fund registry; unregistered → Other."),
        _note("Resolução 175: no período de migração um fundo pode aparecer com o rótulo antigo (FI) e o novo "
              "(CLASSES - FIF) no mesmo mês; cada dia conta uma vez. Subclasses são somadas na classe.",
              "Resolution 175: during the migration a fund can appear under the old (FI) and the new label "
              "(CLASSES - FIF) in the same month; each day counts once. Subclasses are summed into their class."),
        _note("O informe diário cobre só fundos FIF (ex-ICVM 555: ações, renda fixa, multimercado, cambial). FII, FIDC, "
              "FIP e FIAGRO entregam outros informes e não entram nestes fluxos.",
              "The daily report covers FIF funds only (ex-ICVM 555: equity, fixed income, multi-asset, FX). FII, FIDC, "
              "FIP and FIAGRO file other reports and are not part of these flows."),
    ]


# ------------------------------------------------------------------ FII informe mensal (FIIM)

_FII_GERAL = {"versao": ("Versao",), "delivered": ("Data_Entrega",), "name": ("Nome_Fundo_Classe",), "isin": ("Codigo_ISIN",),
              "segment": ("Segmento_Atuacao",), "mandate": ("Mandato",), "gestao": ("Tipo_Gestao",),
              "admin": ("Nome_Administrador",), "admin_cnpj": ("CNPJ_Administrador",), "publico": ("Publico_Alvo",),
              "started": ("Data_Funcionamento",), "listed": ("Mercado_Negociacao_Bolsa",)}
_FII_COMP = {"versao": ("Versao",), "cotistas": ("Total_Numero_Cotistas",), "cotistas_pf": ("Numero_Cotistas_Pessoa_Fisica",),
             "ativo": ("Valor_Ativo",), "pl": ("Patrimonio_Liquido",), "cotas": ("Cotas_Emitidas",),
             "nav": ("Valor_Patrimonial_Cotas",), "fee": ("Percentual_Despesas_Taxa_Administracao",),
             "ret_eff": ("Percentual_Rentabilidade_Efetiva_Mes",), "ret_nav": ("Percentual_Rentabilidade_Patrimonial_Mes",),
             "dy": ("Percentual_Dividend_Yield_Mes",), "amort": ("Percentual_Amortizacao_Cotas_Mes",)}
_FII_AP = {"versao": ("Versao",),
           "real_estate": ("Direitos_Bens_Imoveis", "Acoes_Sociedades_Atividades_FII", "Cotas_Sociedades_Atividades_FII"),
           "securities": ("CRI", "CRI_CRA", "LCI", "LCI_LCA"), "fii_units": ("FII",), "liquidity": ("Total_Necessidades_Liquidez",),
           "income_due": ("Rendimentos_Distribuir",), "liabilities": ("Total_Passivo",)}
_FII_COLS = ("versao", "delivered", "name", "isin", "segment", "mandate", "gestao", "admin", "admin_cnpj", "publico", "started",
             "listed", "cotistas", "cotistas_pf", "ativo", "pl", "cotas", "nav", "fee", "ret_eff", "ret_nav", "dy", "amort",
             "real_estate", "securities", "fii_units", "liquidity", "income_due", "liabilities")


def _fii_part(z: zipfile.ZipFile, part: str, spec: dict, numeric: bool) -> dict:
    """{(cnpj, YYYY-MM): fields} of one informe CSV, highest Versao of each month. Numeric fields sum their columns."""
    out: dict[tuple[str, str], dict] = {}
    name = src.member(z, part)
    if not name:
        return out
    with src.Csv(z, name, src.FII_ALIASES) as c:
        i_cnpj, i_ref = c.need("CNPJ_Fundo_Classe"), c.need("Data_Referencia")
        idx = {f: [c.col(x) for x in cols if c.col(x) is not None] for f, cols in spec.items()}
        for r in c:
            key = (digits(r[i_cnpj]), r[i_ref].strip()[:7])
            versao = (_int(r[idx["versao"][0]]) or 0) if idx["versao"] else 0
            if key in out and out[key]["versao"] >= versao:
                continue
            row = {"versao": versao}
            for f, ii in idx.items():
                if f != "versao":
                    row[f] = _sum(num(r[i]) for i in ii) if numeric else next((_cell(r, i) for i in ii), None)
            out[key] = row
    return out


def _ingest_fii(key: str, zsrc, meta: dict) -> dict:
    with zipfile.ZipFile(zsrc) as z:
        geral = _fii_part(z, "_geral_", _FII_GERAL, False)
        comp = _fii_part(z, "_complemento_", _FII_COMP, True)
        ap = _fii_part(z, "_ativo_passivo_", _FII_AP, True)
    rows = []
    for k in geral.keys() | comp.keys():
        g, c, a = geral.get(k, {}), comp.get(k, {}), ap.get(k, {})
        merged = {**a, **c, **g, "versao": g.get("versao") or c.get("versao")}
        merged["listed"] = {"S": 1, "N": 0}.get((g.get("listed") or "").upper())
        merged["admin_cnpj"] = digits(g.get("admin_cnpj")) or None
        for f in ("cotistas", "cotistas_pf"):
            merged[f] = int(c[f]) if c.get(f) is not None else None
        rows.append((*k, *(merged.get(f) for f in _FII_COLS)))
    conn = db()
    with conn:
        conn.execute("DELETE FROM cvmf_fii WHERE substr(ref, 1, 4) = ?", (key,))
        conn.executemany(f"INSERT OR REPLACE INTO cvmf_fii VALUES ({','.join('?' * (2 + len(_FII_COLS)))})", [r for r in rows if r[0]])
        return _save_mark(conn, "fii", key, meta, n_funds=len({r[0] for r in rows}))


def _fii_state(force: bool) -> dict:
    pub = src.published("fii", force)
    st = _ensure("fii", pub["keys"][-2:][::-1], _ingest_fii, 2, force, files=pub["files"])
    if not st["marks"]:
        raise SourceError(src.SOURCE, next(iter(st["errors"].values()), "informe mensal de FII indisponível / FII monthly report unavailable"))
    return st


def fii_ticker(isin: str | None) -> str | None:
    """B3 ticker of a FII quota from its ISIN (BRHGLGCTF004 → HGLG11); classes and receipts may trade under 12, 13…"""
    s = (isin or "").upper()
    return f"{s[2:6]}11" if re.match(r"^BR[A-Z]{4}CTF", s) else None


def _months_back(ref: str, n: int) -> str:
    """YYYY-MM n months before `ref`."""
    k = _shift(ref.replace("-", ""), -n)
    return f"{k[:4]}-{k[4:]}"


def fii_summary(series: list[dict]) -> dict:
    """Latest month of one FII with trailing-12-month yield (Σ), compounded returns and mean fee (× 12)."""
    last = series[-1]
    m12 = [r for r in series if r["ref"] > _months_back(last["ref"], 12)]
    ativo = last["ativo"]
    mix = {f: last[f] / ativo if last[f] is not None and ativo else None for f in ("real_estate", "securities", "fii_units", "liquidity")}
    fees = [r["fee"] for r in m12 if r["fee"] is not None]

    def rets(field: str) -> float | None:
        return math.prod(1 + r[field] for r in m12) - 1 if all(r[field] is not None for r in m12) else None
    return {"cnpj": fmt_cnpj(last["cnpj"]), "ticker": fii_ticker(last["isin"]), "name": last["name"], "isin": last["isin"],
            "segment": last["segment"], "mandate": last["mandate"], "gestao": last["gestao"], "admin": last["admin"],
            "ref": last["ref"], "delivered": last["delivered"], "versao": last["versao"], "pl": last["pl"], "ativo": ativo,
            "cotistas": last["cotistas"], "pf_share": last["cotistas_pf"] / last["cotistas"] if last["cotistas_pf"] is not None
            and last["cotistas"] else None, "nav": last["nav"], "cotas": last["cotas"], "dy": last["dy"],
            "dy_12m": _sum(r["dy"] for r in m12), "dy_months": sum(1 for r in m12 if r["dy"] is not None),
            "ret_eff_12m": rets("ret_eff"), "ret_nav_12m": rets("ret_nav"), "fee_aa": sum(fees) / len(fees) * 12 if fees else None,
            "leverage": 1 - last["pl"] / ativo if last["pl"] is not None and ativo else None, **{f"mix_{k}": v for k, v in mix.items()}}


def _fii_rows(years, where: str = "", params=()) -> list[dict]:
    return _q(f"SELECT * FROM cvmf_fii WHERE substr(ref, 1, 4) IN {_in(years)} {where} ORDER BY cnpj, ref", params)


def fii_list(segment: str | None = None, force: bool = False) -> dict:
    st = _fii_state(force)
    rows = _fii_rows(st["marks"])
    newest = max((r["ref"] for r in rows), default=None)
    out, series = [], []
    for i, r in enumerate(rows):
        series.append(r)
        if i + 1 == len(rows) or rows[i + 1]["cnpj"] != r["cnpj"]:
            if series[-1]["ref"] > _months_back(newest, 3):     # funds that stopped reporting are left out
                out.append(fii_summary(series))
            series = []
    segments = sorted({x["segment"] for x in out if x["segment"]})
    if segment:
        out = [x for x in out if fold(x["segment"] or "") == fold(segment)]
    out.sort(key=lambda x: -(x["pl"] or 0))
    year = max(st["marks"])
    return {"funds": out, "segments": segments, "segment": segment or None, "newest": newest, **_status_fields(st),
            "notes": _fiim_notes(), **_provenance(st, year, f"informe mensal de FII (inf_mensal_fii_{year}.zip)")}


def fii_detail(query: str, force: bool = False) -> dict:
    q = query.strip().upper()
    d = digits(q)
    if len(d) != 14 and not _FII_TICKER.match(q):
        raise ValueError(f"{query}: informe o ticker (HGLG11) ou o CNPJ do FII / {query}: enter the ticker (HGLG11) or the FII CNPJ")
    st = _fii_state(force)
    years = st["marks"]
    if len(d) != 14:
        hit = _one(f"SELECT cnpj FROM cvmf_fii WHERE isin LIKE ? AND substr(ref, 1, 4) IN {_in(years)} "
                   "ORDER BY ref DESC, pl DESC LIMIT 1", (f"BR{q[:4]}%",))
        if not hit:
            raise LookupError(f"{q}: nenhum FII com ISIN BR{q[:4]}… no informe mensal da CVM / {q}: no FII with ISIN BR{q[:4]}… in the CVM monthly report")
        d = hit["cnpj"]
    series = _fii_rows(years, "AND cnpj = ?", (d,))
    if not series:
        raise LookupError(f"{fmt_cnpj(d)}: sem informe mensal de FII em {', '.join(sorted(years))} / {fmt_cnpj(d)}: no FII monthly report in {', '.join(sorted(years))}")
    summary = fii_summary(series)
    last = series[-1]
    return {**summary, "query": q, "publico": last["publico"], "started": last["started"], "listed": last["listed"],
            "admin_cnpj": _public_doc(last["admin_cnpj"]),
            "composition": {f: last[f] for f in ("real_estate", "securities", "fii_units", "liquidity", "income_due", "liabilities")},
            "series": [{k: r[k] for k in ("ref", "versao", "delivered", "pl", "ativo", "cotistas", "cotistas_pf", "cotas", "nav",
                                          "dy", "ret_eff", "ret_nav", "amort", "fee")} for r in series],
            **_status_fields(st), "notes": _fiim_notes(),
            **_provenance(st, last["ref"][:4], f"informe mensal de FII (inf_mensal_fii_{last['ref'][:4]}.zip)")}


def _fiim_notes() -> list[dict]:
    return [
        _note("Informe mensal entregue pelo administrador à CVM: vale a versão mais recente de cada mês; a data de entrega "
              "mostra quando o dado ficou público.",
              "Monthly report filed by the administrator with CVM: the latest version of each month counts; the delivery "
              "date shows when the figure became public."),
        _note("DY do informe = rendimento do mês ÷ valor patrimonial da cota (não o preço em bolsa). DY 12m = soma dos "
              "últimos 12 meses; rentabilidades de 12 meses são compostas; taxa de administração a.a. = média mensal × 12.",
              "The report's yield = the month's distribution ÷ NAV per unit (not the market price). 12m yield = sum of the "
              "last 12 months; 12-month returns are compounded; administration fee p.a. = monthly mean × 12."),
        _note("Ticker derivado do ISIN (código de 4 letras + 11); fundos com mais de uma classe ou recibos negociam com "
              "outros sufixos.",
              "Ticker derived from the ISIN (4-letter code + 11); funds with several classes or receipts trade under other "
              "suffixes."),
    ]


# ------------------------------------------------------------------ routes

def h_fhld(q, code):
    """FHLD: funds holding a listed share, unit or BDR (CVM CDA, inverted) — holders, change vs the month before,
    managers, concentration, shorts, history.

    q: period= YYYYMM of a loaded month (default the newest complete one); months= history length 3–13 (default 3);
    budget= files to load in this call, 1–6 (default 2; the rest is listed in `missing`); refresh=1;
    scope= direct|indirect|all (brapi only: funds holding it through other funds); source=cvm skips brapi.
    brapi first (funds2.fhld_brapi, /api/v2/funds/holders), this CVM pipeline on failure, for an ISIN and for months>3."""
    from . import brapifirst, funds2
    months = int(q.get("months") or KEEP_POSITIONS)
    force = q.get("refresh") == "1"

    def cvm():
        return holders(code, q.get("period"), months, q.get("budget") or 2, force)

    def brapi():
        if months > KEEP_POSITIONS:
            raise brapifirst.BrapiUnusable("brapi: histórico de 13 meses só pela CVM / 13-month history: CVM only")
        if (q.get("source") or "").lower() == "cvm":
            raise brapifirst.BrapiUnusable("brapi: pulada (source=cvm) / skipped (source=cvm)")
        return funds2.fhld_brapi(code, q.get("period"), q.get("scope"), force)
    return brapifirst.prefer(brapi, cvm, what=f"FHLD {code}", usable=lambda d: bool(d.get("holders")))


def h_fflow(q):
    """FFLOW: fund net flows (CVM informe diário) by class or manager over 1/3/12 complete months, top funds.

    q: group= classe|gestora; classe= ACOES|RF|MULTI|CAMBIAL|OUTROS; gestor= text in the manager's name; window= 1|3|12
    (default 3, for the rankings); fic=1 includes funds of funds; n= managers listed (default 30); budget= 1–6; refresh=1"""
    return flows(q.get("group") or "classe", q.get("classe"), q.get("gestor"), int(q.get("window") or 3), q.get("fic") == "1",
                 int(q.get("n") or 30), q.get("budget") or 3, q.get("refresh") == "1")


def h_fflow_fund(q, cnpj):
    """FFLOW <CNPJ>: one fund month by month — net assets, subscriptions, redemptions, quota return, holders.

    q: budget= 1–6; refresh=1; source=cvm skips brapi.
    brapi first (funds2.fund_flow_brapi, /api/v2/funds/nav/history by CNPJ), this CVM informe diário on failure."""
    from . import brapifirst, funds2
    force = q.get("refresh") == "1"

    def brapi():
        if (q.get("source") or "").lower() == "cvm":
            raise brapifirst.BrapiUnusable("brapi: pulada (source=cvm) / skipped (source=cvm)")
        return funds2.fund_flow_brapi(cnpj, force)
    return brapifirst.prefer(brapi, lambda: fund_flow(cnpj, q.get("budget") or 3, force), what=f"FFLOW {cnpj}",
                             usable=lambda d: bool(d.get("months")))


def h_fiim_list(q):
    """FIIM: every FII in the CVM monthly report — net assets, holders, NAV per unit, yield, returns, fee, asset mix.

    q: segment= Segmento_Atuacao to filter on; refresh=1"""
    return fii_list(q.get("segment"), q.get("refresh") == "1")


def h_fiim(q, query):
    """FIIM <ticker|CNPJ>: one FII's monthly report history with delivery dates and its latest asset mix.

    q: refresh=1"""
    return fii_detail(query, q.get("refresh") == "1")


ROUTES_GET = [
    (r"^/api/fhld/([A-Za-z0-9]{4,12})$", h_fhld),
    (r"^/api/fflow$", h_fflow),
    (r"^/api/fflow/fund/(\d{14})$", h_fflow_fund),
    (r"^/api/fiim$", h_fiim_list),
    (r"^/api/fiim/([A-Za-z0-9]{4,14})$", h_fiim),
]
