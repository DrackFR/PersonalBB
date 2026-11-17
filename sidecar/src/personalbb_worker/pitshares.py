"""Point-in-time share counts, fundamentals and the listed universe from CVM open data (PITSH, PITU).

Versions: CVM's open data lists every version of a filing in each zip's index (with DT_RECEB, the day CVM received
  it) but carries the numbers of the LAST version only. A figure is therefore valid from that last version's DT_RECEB
  — a filing restated years later (ITUB's 2011–12 DFPs, refiled in 2020) is unusable until then; the earlier
  version's numbers are not in the data. When several versions are present, each is stored and gated by its own
  receipt date: at a date d the highest version received by d.
Share counts (table pit_shares):
  - 2020 on: DFP/ITR "composição do capital" (…_composicao_capital_YYYY.csv): ON / PN / total shares and treasury
    shares at the period end (DT_REFER), joined on (CNPJ, DT_REFER, VERSAO) to the zip's index for CD_CVM and
    DT_RECEB. The DFP/ITR open data has no composição file before 2020.
  - every year (the only source before 2020): the Formulário de Referência (FRE) capital table (paid-in capital, ON
    and PN, in units) less the shares of its treasury table — one snapshot per company and FRE year, dated by the
    receipt of the FRE's last version (≈ May of the following year).
  shares_asof(x, d): per period the highest version received by d, then the most recent period (a DFP/ITR count is
    kept unless an FRE snapshot is ≥ 200 days newer: it has treasury shares). Older than 550 days → none (stale).
    Units: the composição file has no unit column and many filers report thousands (VALE, ITUB, TAEE…), some
    alternating: a count is ×1000 when another reading available at d (within 3 years; FRE counts are in units) is
    0.4–2.5× of 1000 × it; failing that, ×1000 when book equity per share would exceed R$ 5,000. Counts above
    5×10¹⁰ with a reading ≈ 1/1000 of them are divided.
Fundamentals (table pit_fund): book equity (BPP "Patrimônio Líquido…" less non-controlling interests) and net income
  attributable to the parent (DRE "Lucro/Prejuízo … do Período", year-to-date column), found by description (codes
  differ for banks); consolidated statements, the individual ones when a filing has none; ESCALA_MOEDA applied.
  Trailing-twelve-month income = YTD(latest quarter) + last fiscal year − YTD(same quarter a year before), each piece
  received by then; failing that, the last annual figure. Older than 460 days → none.
Market cap (class level): Σ over ON and PN of outstanding shares × a close of that class's ticker. brapi closes are
  restated to current-share units, so they pair with the count × the share events after the filing's reference date
  (brapi stockDividends DESDOBRAMENTO / GRUPAMENTO / BONIFICACAO only, factor = new shares per old share; mergers,
  subscription-receipt redemptions and capital restructurings in the same list are not share splits) — the same as
  raw price × the count in force that day. A class without a priced ticker borrows the other class's price (or a
  unit's price ÷ shares per unit): flagged approx. Raw COTAHIST closes (delisted names) use the count as filed, times
  the splits detected in the raw prices since. signals() adds B/P and E/P and drops (or ×/÷1000) values whose
  price-to-book or daily turnover is implausible. A brapi close × known events above R$ 500 means brapi adjusted for
  an event its list lacks: that close is not used.
Tickers (table pit_listing): CVM FCA "valor mobiliário" rows (shares and units on the exchange, listing/trading start
  and end dates), per FCA year (latest version in the file). Trading codes exist in the FCA only from 2018: a code
  reported later is used back to its start date. An FCA end date is ignored when a later FCA (beyond the following
  year) still reports the security (C&A's CEAB3: "ended" 2019-10-28, reported through 2026). Filers that leave the
  code blank (CSN, Marfrig, BTG) are matched by exact company name in brapi's stock list. Companies that left before
  2018 get codes only from imported COTAHIST bars whose ISIN issuer prefix (= ticker root) is a known company;
  unmatched COTAHIST stock tickers (ISIN …ACN… / …CDA…) are kept as their own "orphan" members (prices, no CVM data).
Universe as of d (universe_asof): companies registered at CVM on d (cadastro DT_REG ≤ d < DT_CANCEL) with shares
  listed on the exchange on d per the FCA of that year or the year before (listing start ≤ d, no end before d), plus
  orphans trading around d. Priced = a close in the 10 days to d (brapi histories loaded by the caller or bars in
  price_bar, COTAHIST included). Liquidity = mean daily traded value (R$) over the 92 days to d (data up to d only):
  COTAHIST volume is R$; brapi volume is the raw share count of the day while its close is restated, so the value is
  close × later share events × volume (Traded). One ticker per company: the most traded.
Downloads: FCA and FRE yearly zips (≈0.4 MB and ≈8 MB), DFP and ITR yearly zips (≈10–30 MB) into the shared raw cache
  (net.cached_file / cvm._doc_zip), parsed once per download into sqlite (≈80 s for 2010–2026).
"""

import csv
import io
import json
import math
import re
import threading
import time
import unicodedata
import zipfile
from array import array
from bisect import bisect_left, bisect_right
from datetime import date, timedelta

from . import store
from .net import cached_file, now_iso

BASE = "https://dados.cvm.gov.br/dados/CIA_ABERTA"
FIRST_YEAR = 2010            # CVM structured open data starts here (ITR 2011)
COMPOSICAO_FROM = 2020       # first DFP/ITR year with the composição do capital file
MAX_AGE_SHARES = 550
MAX_AGE_FUND = 460
FRE_PREFER_DAYS = 200
PRICE_STALE_DAYS = 10
TRADED_DAYS = 92
RAW_PRICE_MAX = 500.0        # R$: a brapi close × known events above this hides a reverse split brapi does not list
DAY = 86400
EQUITY = ("ON", "PN", "UNIT")

SCHEMA = """
CREATE TABLE IF NOT EXISTS pit_shares (
  cd_cvm TEXT NOT NULL, cnpj TEXT, doc TEXT NOT NULL, dt_refer TEXT NOT NULL, versao INTEGER NOT NULL,
  dt_receb TEXT NOT NULL, qt_on REAL, qt_pn REAL, qt_total REAL, tes_on REAL, tes_pn REAL, tes_total REAL,
  ingested_at TEXT NOT NULL, PRIMARY KEY (cd_cvm, doc, dt_refer, versao));
CREATE TABLE IF NOT EXISTS pit_fund (
  cd_cvm TEXT NOT NULL, doc TEXT NOT NULL, dt_refer TEXT NOT NULL, versao INTEGER NOT NULL, dt_receb TEXT NOT NULL,
  basis TEXT, equity REAL, equity_parent REAL, ni REAL, ni_parent REAL, ni_start TEXT,
  ingested_at TEXT NOT NULL, PRIMARY KEY (cd_cvm, doc, dt_refer, versao));
CREATE TABLE IF NOT EXISTS pit_company (
  cd_cvm TEXT NOT NULL, cnpj TEXT, name TEXT, trade_name TEXT, dt_reg TEXT NOT NULL, dt_cancel TEXT, reason TEXT,
  sit TEXT, tp_merc TEXT, categ TEXT, sector TEXT, PRIMARY KEY (cd_cvm, dt_reg));
CREATE TABLE IF NOT EXISTS pit_listing (
  cnpj TEXT NOT NULL, cd_cvm TEXT, year INTEGER NOT NULL, kind TEXT NOT NULL, pn_class TEXT NOT NULL DEFAULT '',
  ticker TEXT NOT NULL DEFAULT '', start TEXT, end TEXT, unit_on REAL, unit_pn REAL, name TEXT,
  PRIMARY KEY (cnpj, year, kind, pn_class, ticker));
CREATE TABLE IF NOT EXISTS pit_loaded (part TEXT NOT NULL, year INTEGER NOT NULL, fetched_at TEXT NOT NULL,
  rows INTEGER, PRIMARY KEY (part, year));
"""

_ready: set[int] = set()
_lock = threading.Lock()
_cache: dict = {}


def db():
    conn = store.db()
    if id(conn) not in _ready:
        conn.executescript(SCHEMA)
        _ready.add(id(conn))
    return conn


def _stamp() -> str:
    return store.kv_get("pit:stamp") or "0"


def _bump() -> None:
    store.kv_set("pit:stamp", str(time.time()))
    _cache.clear()


# ---------------------------------------------------------------- small helpers

def norm_cvm(v) -> str:
    try:
        return str(int(v))
    except (TypeError, ValueError):
        return (v or "").strip()


_norm_memo: dict[str, str] = {}


def norm_text(s: str) -> str:
    """Lower case without accents (memoised: account descriptions repeat)."""
    out = _norm_memo.get(s)
    if out is None:
        out = "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c)).lower().strip()
        if len(_norm_memo) < 50_000:
            _norm_memo[s] = out
    return out


def norm_name(s: str) -> str:
    """Company name for exact matching: no accents, punctuation or corporate suffixes (S.A., S/A, SA)."""
    t = re.sub(r"[^a-z0-9 ]", " ", norm_text(s).replace("s.a.", " ").replace("s/a", " "))
    return " ".join(w for w in t.split() if w not in ("sa", "s", "a"))


def norm_ticker(code: str) -> str | None:
    """'bsli03' → 'BSLI3'; first code when several are listed; None unless it looks like a B3 share/unit code."""
    for tok in re.split(r"[\s/,;]+", (code or "").upper()):
        m = re.fullmatch(r"([A-Z][A-Z0-9]{3})0*(\d{1,2})", tok)
        if m:
            return m.group(1) + m.group(2)
    return None


def kind_of_ticker(t: str) -> str | None:
    m = re.fullmatch(r"[A-Z][A-Z0-9]{3}(\d{1,2})", t or "")
    if not m:
        return None
    n = int(m.group(1))
    return "ON" if n == 3 else "PN" if 4 <= n <= 8 else "UNIT" if n == 11 else None


def parse_unit(text: str) -> tuple[float, float] | None:
    """'1 ação ordinária e 4 ações preferenciais' / '1 ON / 2 PN' → (ON per unit, PN per unit)."""
    s = norm_text(text)
    on = pn = 0.0
    for num, what in re.findall(r"(\d+)\s*(?:\([^)]*\)\s*)?(?:ac(?:ao|oes)\s+)?(on\b|ordinaria|pna?\b|pnb?\b|pns\b|preferencia)", s):
        if what.startswith(("on", "ordin")):
            on += float(num)
        else:
            pn += float(num)
    return (on, pn) if on + pn > 0 else None


def _num(v) -> float:
    try:
        return float(str(v or "0").replace(",", "."))
    except ValueError:
        return 0.0


def _days(a: str, b: str) -> int:
    return (date.fromisoformat(b[:10]) - date.fromisoformat(a[:10])).days


def _shift(d: str, days: int) -> str:
    return (date.fromisoformat(d[:10]) + timedelta(days=days)).isoformat()


def _reader(z: zipfile.ZipFile, member: str):
    return csv.DictReader(io.TextIOWrapper(z.open(member), encoding="latin-1", newline=""), delimiter=";")


# ---------------------------------------------------------------- pure parsers (tested offline)

def parse_index(rows) -> dict[tuple[str, str, int], tuple[str, str]]:
    """Zip index rows → {(CNPJ, DT_REFER, VERSAO): (CD_CVM, DT_RECEB)}."""
    out = {}
    for r in rows:
        try:
            v = int(r.get("VERSAO") or 1)
        except ValueError:
            continue
        if r.get("DT_RECEB"):
            out[((r.get("CNPJ_CIA") or "").strip(), (r.get("DT_REFER") or "").strip(), v)] = (norm_cvm(r.get("CD_CVM")), r["DT_RECEB"].strip()[:10])
    return out


def parse_composicao(rows, index: dict, doc: str) -> list[dict]:
    """composicao_capital rows (no CD_CVM, no receipt date) joined to the index; rows without a match are dropped."""
    out = []
    for r in rows:
        key = ((r.get("CNPJ_CIA") or "").strip(), (r.get("DT_REFER") or "").strip(), int(r.get("VERSAO") or 1))
        hit = index.get(key)
        if not hit:
            continue
        on, pn = _num(r.get("QT_ACAO_ORDIN_CAP_INTEGR")), _num(r.get("QT_ACAO_PREF_CAP_INTEGR"))
        tot = _num(r.get("QT_ACAO_TOTAL_CAP_INTEGR")) or on + pn
        ton, tpn = _num(r.get("QT_ACAO_ORDIN_TESOURO")), _num(r.get("QT_ACAO_PREF_TESOURO"))
        ttot = _num(r.get("QT_ACAO_TOTAL_TESOURO")) or ton + tpn
        if tot <= 0:
            continue
        out.append({"cd_cvm": hit[0], "cnpj": key[0], "doc": doc, "dt_refer": key[1], "versao": key[2], "dt_receb": hit[1],
                    "qt_on": on, "qt_pn": pn, "qt_total": tot, "tes_on": ton, "tes_pn": tpn, "tes_total": ttot})
    return out


_CAP_PRIORITY = {"capital integralizado": 0, "capital subscrito": 1, "capital emitido": 2}


def parse_fre(cap_rows, treasury_rows, index: dict) -> list[dict]:
    """FRE capital snapshot per (CNPJ, version): paid-in (else subscribed, issued) capital, latest approval; treasury
    shares from the 'tesouraria último exercício' table. Dated by the version's DT_RECEB."""
    best: dict[tuple, tuple] = {}
    for r in cap_rows:
        kind = _CAP_PRIORITY.get(norm_text(r.get("Tipo_Capital") or ""))
        if kind is None:
            continue
        key = ((r.get("CNPJ_Companhia") or "").strip(), (r.get("Data_Referencia") or "").strip(), int(r.get("Versao") or 1))
        rank = (-kind, r.get("Data_Autorizacao_Aprovacao") or "")
        if key not in best or rank > best[key][0]:
            best[key] = (rank, _num(r.get("Quantidade_Acoes_Ordinarias")), _num(r.get("Quantidade_Acoes_Preferenciais")),
                         _num(r.get("Quantidade_Total_Acoes")))
    tes: dict[tuple, list[float]] = {}
    for r in treasury_rows or []:
        key = ((r.get("CNPJ_Companhia") or "").strip(), (r.get("Data_Referencia") or "").strip(), int(r.get("Versao") or 1))
        sp = norm_text(r.get("Especie_Acao") or "")
        q = _num(r.get("Quantidade_Valor_Mobiliario"))
        acc = tes.setdefault(key, [0.0, 0.0])
        acc[0 if sp.startswith("ordin") else 1] += q
    out = []
    for key, (_, on, pn, tot) in best.items():
        hit = index.get(key)
        tot = tot or on + pn
        if not hit or tot <= 0:
            continue
        t_on, t_pn = tes.get(key, [0.0, 0.0])
        out.append({"cd_cvm": hit[0], "cnpj": key[0], "doc": "FRE", "dt_refer": hit[1], "versao": key[2], "dt_receb": hit[1],
                    "qt_on": on, "qt_pn": pn, "qt_total": tot, "tes_on": t_on, "tes_pn": t_pn, "tes_total": t_on + t_pn})
    return out


def _equity_kind(vm: str) -> str | None:
    s = norm_text(vm)
    if s.startswith("acoes ordinarias"):
        return "ON"
    if s.startswith("acoes preferenciais"):
        return "PN"
    if s.startswith("units") or s.startswith("certificados de deposito"):
        return "UNIT"
    return None


def parse_fca(rows, index: dict, year: int) -> list[dict]:
    """FCA 'valor mobiliário' rows → equity listed on the exchange (latest version per company in the file)."""
    rows = list(rows)
    latest: dict[str, int] = {}
    for r in rows:
        c = (r.get("CNPJ_Companhia") or "").strip()
        latest[c] = max(latest.get(c, 0), int(r.get("Versao") or 1))
    cd_of = {k[0]: v[0] for k, v in index.items()}
    out, seen = [], set()
    for r in rows:
        cnpj = (r.get("CNPJ_Companhia") or "").strip()
        if int(r.get("Versao") or 1) != latest[cnpj]:
            continue
        kind = _equity_kind(r.get("Valor_Mobiliario") or "")
        if not kind or norm_text(r.get("Mercado") or "") != "bolsa":
            continue
        tk = norm_ticker(r.get("Codigo_Negociacao") or "") or ""
        if kind == "UNIT" and tk and kind_of_ticker(tk) not in ("UNIT", None):
            kind = kind_of_ticker(tk)
        starts = [x.strip()[:10] for x in (r.get("Data_Inicio_Negociacao"), r.get("Data_Inicio_Listagem")) if x and x.strip()]
        end = next((x.strip()[:10] for x in (r.get("Data_Fim_Negociacao"), r.get("Data_Fim_Listagem")) if x and x.strip()), None)
        unit = parse_unit(r.get("Composicao_BDR_Unit") or "") if kind == "UNIT" else None
        pn_class = (r.get("Sigla_Classe_Acao_Preferencial") or "").strip().upper() if kind == "PN" else ""
        key = (cnpj, year, kind, pn_class, tk)
        if key in seen:
            continue
        seen.add(key)
        out.append({"cnpj": cnpj, "cd_cvm": cd_of.get(cnpj), "year": year, "kind": kind, "pn_class": pn_class, "ticker": tk,
                    "start": min(starts) if starts else None, "end": end, "unit_on": unit[0] if unit else None,
                    "unit_pn": unit[1] if unit else None, "name": (r.get("Nome_Empresarial") or "").strip()})
    return out


def parse_cadastro(rows) -> list[dict]:
    out = {}
    for r in rows:
        cd, reg = norm_cvm(r.get("CD_CVM")), (r.get("DT_REG") or "").strip()[:10]
        if not cd or not reg:
            continue
        key = (cd, reg)
        prev = out.get(key)
        merc = (r.get("TP_MERC") or "").strip()
        if prev:
            prev["tp_merc"] = ",".join(sorted({*filter(None, prev["tp_merc"].split(",")), *([merc] if merc else [])}))
            continue
        out[key] = {"cd_cvm": cd, "cnpj": (r.get("CNPJ_CIA") or "").strip(), "name": (r.get("DENOM_SOCIAL") or "").strip(),
                    "trade_name": (r.get("DENOM_COMERC") or "").strip(), "dt_reg": reg,
                    "dt_cancel": (r.get("DT_CANCEL") or "").strip()[:10] or None, "reason": (r.get("MOTIVO_CANCEL") or "").strip(),
                    "sit": (r.get("SIT") or "").strip(), "tp_merc": merc, "categ": (r.get("CATEG_REG") or "").strip(),
                    "sector": (r.get("SETOR_ATIV") or "").strip()}
    return list(out.values())


# ---------------------------------------------------------------- statements (book equity, net income)

def _eq_flags(desc: str) -> str | None:
    s = norm_text(desc)
    if s.startswith("patrimonio liquido"):
        return "eq"
    return None


def _eq_child(desc: str) -> str | None:
    s = norm_text(desc)
    if "nao controlador" in s or "minoritari" in s:
        return "minority"
    if "controlador" in s:
        return "parent"
    return None


def _ni_flags(desc: str) -> bool:
    s = norm_text(desc)
    return (("lucro" in s or "resultado liquido" in s) and ("periodo" in s or "exercicio" in s)
            and not any(x in s for x in ("antes", "continuad", "por acao", "bruto", "operacional")))


def _ni_child(desc: str) -> bool:
    s = norm_text(desc)
    return "controladora" in s and "nao" not in s


def parse_statement_rows(rows, stmt: str) -> dict[tuple, dict]:
    """BPP or DRE rows (dicts with CD_CVM, DT_REFER, VERSAO, ESCALA_MOEDA, ORDEM_EXERC, DT_INI_EXERC, DT_FIM_EXERC,
    CD_CONTA, DS_CONTA, VL_CONTA) → {(cd_cvm, dt_refer, versao): {equity, equity_parent} | {ni, ni_parent, ni_start}}
    in R$ (ESCALA_MOEDA MIL × 1000). Accounts are found by description: the codes differ (2.03 vs 2.07/2.08 for
    banks; 3.11 vs 3.09)."""
    acc: dict[tuple, dict] = {}
    for r in rows:
        if r.get("ORDEM_EXERC") not in ("ÚLTIMO", "ULTIMO"):
            continue
        code = r.get("CD_CONTA") or ""
        depth = code.count(".") + 1
        if depth not in (2, 3) or code[:1] != ("2" if stmt == "BPP" else "3"):
            continue
        try:
            v = float(r.get("VL_CONTA") or "nan")
        except ValueError:
            continue
        if math.isnan(v):
            continue
        key = (norm_cvm(r.get("CD_CVM")), (r.get("DT_REFER") or "")[:10], int(r.get("VERSAO") or 1))
        a = acc.setdefault(key, {"scale": 1000.0 if (r.get("ESCALA_MOEDA") or "").upper() == "MIL" else 1.0, "rows": []})
        a["rows"].append((code, r.get("DS_CONTA") or "", v, (r.get("DT_INI_EXERC") or "")[:10], (r.get("DT_FIM_EXERC") or "")[:10]))
    out = {}
    for key, a in acc.items():
        k = a["scale"]
        if stmt == "BPP":
            top = [(c, v) for c, d, v, _, _ in a["rows"] if c.count(".") == 1 and _eq_flags(d)]
            if not top:
                continue
            code, total = top[-1]
            kids = {_eq_child(d): v for c, d, v, _, _ in a["rows"] if c.startswith(code + ".") and c.count(".") == 2 and _eq_child(d)}
            parent = kids.get("parent")
            if parent is None:
                parent = total - kids["minority"] if "minority" in kids else total
            out[key] = {"equity": total * k, "equity_parent": parent * k}
        else:
            cand = sorted({c for c, d, *_ in a["rows"] if c.count(".") == 1 and _ni_flags(d)})
            if not cand:
                continue
            code = cand[-1]
            cols = {}
            for c, d, v, ini, fim in a["rows"]:
                if fim != key[1]:
                    continue
                col = cols.setdefault(ini, {})
                if c == code:
                    col["ni"] = v
                elif c.startswith(code + ".") and c.count(".") == 2 and _ni_child(d):
                    col["ni_parent"] = v
            ytd = min((i for i in cols if "ni" in cols[i]), default=None, key=lambda i: i or "9999")
            if ytd is None:
                continue
            col = cols[ytd]
            out[key] = {"ni": col["ni"] * k, "ni_parent": col.get("ni_parent", col["ni"]) * k, "ni_start": ytd or None}
    return out


# ---------------------------------------------------------------- loading (downloads + sqlite)

def _zip(doc: str, year: int):
    if doc in ("DFP", "ITR"):
        from .sources import cvm
        return cvm._doc_zip(doc, year)
    d = doc.lower()
    ttl = 30 * DAY if year < date.today().year else 7 * DAY
    return cached_file(f"{BASE}/DOC/{doc}/DADOS/{d}_cia_aberta_{year}.zip", "CVM", f"{d}_cia_aberta_{year}.zip", ttl)


def _done(part: str, year: int, fetched_at: str) -> bool:
    r = store.one("SELECT fetched_at FROM pit_loaded WHERE part=? AND year=?", (part, year))
    return bool(r and r["fetched_at"] == fetched_at)


def _mark(part: str, year: int, fetched_at: str, n: int) -> None:
    db().execute("INSERT OR REPLACE INTO pit_loaded VALUES (?,?,?,?)", (part, year, fetched_at, n))


def store_shares(recs: list[dict]) -> None:
    ing = now_iso()
    db().executemany("INSERT OR REPLACE INTO pit_shares VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     [(r["cd_cvm"], r["cnpj"], r["doc"], r["dt_refer"], r["versao"], r["dt_receb"], r["qt_on"], r["qt_pn"],
                       r["qt_total"], r["tes_on"], r["tes_pn"], r["tes_total"], ing) for r in recs])


def store_fund(recs: dict[tuple, dict], doc: str, received: dict, basis: str) -> int:
    ing, rows = now_iso(), []
    for (cd, dt, v), x in recs.items():
        rec = received.get((cd, dt, v))
        if not rec:
            continue
        rows.append((cd, doc, dt, v, rec, basis, x.get("equity"), x.get("equity_parent"), x.get("ni"), x.get("ni_parent"),
                     x.get("ni_start"), ing))
    # BPP and DRE land in separate passes: merge the columns of the same filing.
    db().executemany("""INSERT INTO pit_fund VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                        ON CONFLICT(cd_cvm, doc, dt_refer, versao) DO UPDATE SET
                          equity=coalesce(excluded.equity, equity), equity_parent=coalesce(excluded.equity_parent, equity_parent),
                          ni=coalesce(excluded.ni, ni), ni_parent=coalesce(excluded.ni_parent, ni_parent),
                          ni_start=coalesce(excluded.ni_start, ni_start), dt_receb=excluded.dt_receb, ingested_at=excluded.ingested_at""",
                     rows)
    return len(rows)


def _load_doc(doc: str, year: int, notes: list[str]) -> None:
    """DFP/ITR of a year: composição do capital (2020 on) and book equity / net income."""
    try:
        path, meta = _zip(doc, year)
    except Exception as e:
        notes.append(f"CVM {doc} {year} indisponível: {e}")
        return
    part = f"{doc}:v1"
    if _done(part, year, meta["fetched_at"]):
        return
    d = doc.lower()
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        idx_rows = list(_reader(z, f"{d}_cia_aberta_{year}.csv")) if f"{d}_cia_aberta_{year}.csv" in names else []
        index = parse_index(idx_rows)
        received = {(v[0], k[1], k[2]): v[1] for k, v in index.items()}
        comp = f"{d}_cia_aberta_composicao_capital_{year}.csv"
        n = 0
        if comp in names:
            recs = parse_composicao(_reader(z, comp), index, doc)
            store_shares(recs)
            n += len(recs)
        for stmt in ("BPP", "DRE"):
            got: dict[tuple, dict] = {}
            for basis in ("con", "ind"):
                member = f"{d}_cia_aberta_{stmt}_{basis}_{year}.csv"
                if member not in names:
                    continue
                parsed = parse_statement_rows(_reader(z, member), stmt)
                fresh = {k: v for k, v in parsed.items() if k not in got}
                got.update(fresh)
                n += store_fund(fresh, doc, received, basis)
    _mark(part, year, meta["fetched_at"], n)
    db().commit()


def _load_fre(year: int, notes: list[str]) -> None:
    try:
        path, meta = _zip("FRE", year)
    except Exception as e:
        notes.append(f"CVM FRE {year} indisponível: {e}")
        return
    if _done("FRE:v1", year, meta["fetched_at"]):
        return
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        index = parse_index(_reader(z, f"fre_cia_aberta_{year}.csv"))
        cap = f"fre_cia_aberta_capital_social_{year}.csv"
        tes = f"fre_cia_aberta_valor_mobiliario_tesouraria_ultimo_exercicio_{year}.csv"
        recs = parse_fre(_reader(z, cap), _reader(z, tes) if tes in names else [], index) if cap in names else []
    store_shares(recs)
    _mark("FRE:v1", year, meta["fetched_at"], len(recs))
    db().commit()


def _load_fca(year: int, notes: list[str]) -> None:
    try:
        path, meta = _zip("FCA", year)
    except Exception as e:
        notes.append(f"CVM FCA {year} indisponível: {e}")
        return
    if _done("FCA:v1", year, meta["fetched_at"]):
        return
    with zipfile.ZipFile(path) as z:
        index = parse_index(_reader(z, f"fca_cia_aberta_{year}.csv"))
        member = next(n for n in z.namelist() if "valor_mobiliario" in n)
        recs = parse_fca(_reader(z, member), index, year)
    conn = db()
    conn.execute("DELETE FROM pit_listing WHERE year=?", (year,))
    conn.executemany("INSERT OR REPLACE INTO pit_listing VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     [(r["cnpj"], r["cd_cvm"], r["year"], r["kind"], r["pn_class"], r["ticker"], r["start"], r["end"],
                       r["unit_on"], r["unit_pn"], r["name"]) for r in recs])
    _mark("FCA:v1", year, meta["fetched_at"], len(recs))
    conn.commit()


def _load_cadastro(notes: list[str]) -> None:
    try:
        path, meta = cached_file(f"{BASE}/CAD/DADOS/cad_cia_aberta.csv", "CVM", "cad_cia_aberta.csv", 7 * DAY)
    except Exception as e:
        notes.append(f"cadastro CVM indisponível: {e}")
        return
    if _done("CAD:v1", 0, meta["fetched_at"]):
        return
    with open(path, "rb") as fh:
        recs = parse_cadastro(csv.DictReader(io.TextIOWrapper(fh, encoding="latin-1", newline=""), delimiter=";"))
    conn = db()
    conn.execute("DELETE FROM pit_company")
    conn.executemany("INSERT OR REPLACE INTO pit_company VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     [(r["cd_cvm"], r["cnpj"], r["name"], r["trade_name"], r["dt_reg"], r["dt_cancel"], r["reason"], r["sit"],
                       r["tp_merc"], r["categ"], r["sector"]) for r in recs])
    _mark("CAD:v1", 0, meta["fetched_at"], len(recs))
    conn.commit()


def ensure(years, fundamentals: bool = True) -> list[str]:
    """Download (once) and parse the CVM files for these years; returns notes on what failed. Serialised."""
    notes: list[str] = []
    this = date.today().year
    years = sorted({y for y in years if FIRST_YEAR <= y <= this})
    db()
    with _lock:
        before = _stamp_rows()
        _load_cadastro(notes)
        for y in years:
            _load_fca(y, notes)
            _load_fre(y, notes)
            if fundamentals or y >= COMPOSICAO_FROM:
                _load_doc("DFP", y, notes)
                if y >= 2011:
                    _load_doc("ITR", y, notes)
        if _stamp_rows() != before:
            _bump()
    return notes


def _stamp_rows() -> tuple:
    return tuple(tuple(r.values()) for r in store.rows("SELECT part, year, fetched_at FROM pit_loaded ORDER BY part, year"))


def years_for(first: str, last: str | None = None) -> list[int]:
    """CVM years needed for signals dated first..last (two years of look-back for TTM income and FRE snapshots)."""
    y1 = int((last or date.today().isoformat())[:4])
    return list(range(max(FIRST_YEAR, int(first[:4]) - 2), y1 + 1))


# ---------------------------------------------------------------- in-memory point-in-time book

def _latest_versions(rows: list[dict], cutoff: str) -> dict[tuple, dict]:
    """{(doc, dt_refer): row} — per period the highest version received on or before cutoff."""
    out: dict[tuple, dict] = {}
    for r in rows:
        if r["dt_receb"] > cutoff:
            continue
        k = (r["doc"], r["dt_refer"])
        if k not in out or r["versao"] > out[k]["versao"]:
            out[k] = r
    return out


def fix_scale(v: float, others: list[float]) -> float:
    """Factor (1, 1000 or 1/1000) for a share count given the other counts available (units vs thousands): ×1000 when
    another reading is within 0.4–2.5× of 1000 × it (issuance moves counts, never by ~1000×)."""
    if any(o and 0.4 < v * 1000 / o < 2.5 for o in others):
        return 1000.0
    if v > 5e10 and any(o and 0.4 < v / 1000 / o < 2.5 for o in others):
        return 0.001
    return 1.0


def _factor(events: list | None, since: str, until: str | None = None) -> float:
    """Product of share-event factors with last cum date ≥ since (and < until, for raw prices)."""
    f = 1.0
    for d, k in events or []:
        if d >= since and (until is None or d < until) and k:
            f *= k
    return f


class Pit:
    """Snapshot of the pit_* tables with point-in-time lookups (load once per computation)."""

    def __init__(self):
        db()
        self.shares: dict[str, list[dict]] = {}
        for r in store.rows("SELECT * FROM pit_shares"):
            self.shares.setdefault(r["cd_cvm"], []).append(r)
        self.fund: dict[str, list[dict]] = {}
        for r in store.rows("SELECT * FROM pit_fund"):
            self.fund.setdefault(r["cd_cvm"], []).append(r)
        self.company: dict[str, list[dict]] = {}
        for r in store.rows("SELECT * FROM pit_company"):
            self.company.setdefault(r["cd_cvm"], []).append(r)
        self.listing = store.rows("SELECT * FROM pit_listing")
        last_year: dict[tuple, int] = {}
        for r in self.listing:
            for k in ((r["cnpj"], r["kind"], r["pn_class"]), ("T", r["ticker"])):
                last_year[k] = max(last_year.get(k, 0), r["year"])
        for r in self.listing:                 # FCA end dates are sometimes stale (C&A: 2019-10-28 reported through 2026)
            key = ("T", r["ticker"]) if r["ticker"] else (r["cnpj"], r["kind"], r["pn_class"])
            if r["end"] and last_year[key] > int(r["end"][:4]) + 1:
                r["end"] = None
        self._build_tickers()
        self.orphans: dict[str, dict] = {}
        self.add_cotahist(cotahist_tickers())

    # -- tickers -------------------------------------------------------------
    def _build_tickers(self):
        cd_of_cnpj: dict[str, str] = {}
        company_years: dict[str, set[int]] = {}
        for r in self.listing:
            if r["cd_cvm"]:
                cd_of_cnpj[r["cnpj"]] = r["cd_cvm"]
            company_years.setdefault(r["cnpj"], set()).add(r["year"])
        for rows in self.company.values():
            for c in rows:
                cd_of_cnpj.setdefault(c["cnpj"], c["cd_cvm"])
        self.cd_of_cnpj = cd_of_cnpj
        tk: dict[str, dict] = {}
        for r in sorted(self.listing, key=lambda r: r["year"]):
            t = r["ticker"]
            if not t:
                continue
            e = tk.setdefault(t, {"ticker": t, "cnpj": r["cnpj"], "years": set(), "start": None, "end": None})
            e["years"].add(r["year"])
            e.update(cnpj=r["cnpj"], cd_cvm=r["cd_cvm"] or cd_of_cnpj.get(r["cnpj"]), kind=r["kind"], pn_class=r["pn_class"],
                     unit_on=r["unit_on"], unit_pn=r["unit_pn"], end=r["end"], name=r["name"])
            if r["start"] and (not e["start"] or r["start"] < e["start"]):
                e["start"] = r["start"]
        for e in tk.values():
            last = max(e["years"])
            if max(company_years.get(e["cnpj"], {last})) > last:           # dropped from a later FCA: renamed/delisted
                implicit = f"{last + 1}-12-31"
                e["end"] = min(e["end"], implicit) if e["end"] else implicit
        # security master (current FCA via cvm.load_tickers) for anything the pit tables miss
        for s in store.rows("SELECT ticker, cd_cvm, cnpj FROM security WHERE cd_cvm IS NOT NULL"):
            t = norm_ticker(s["ticker"])
            if t and t not in tk and kind_of_ticker(t):
                tk[t] = {"ticker": t, "cnpj": s["cnpj"], "cd_cvm": norm_cvm(s["cd_cvm"]), "kind": kind_of_ticker(t), "pn_class": "",
                         "years": set(), "start": None, "end": None, "unit_on": None, "unit_pn": None, "name": None, "source": "security"}
        self.roots: dict[str, str] = {}
        for t, e in sorted(tk.items(), key=lambda x: max(x[1]["years"] or {0})):
            if e.get("cd_cvm"):
                self.roots[t[:4]] = e["cd_cvm"]
        self.tickers = tk
        self.by_cd: dict[str, list[dict]] = {}
        for e in tk.values():
            if e.get("cd_cvm"):
                self.by_cd.setdefault(e["cd_cvm"], []).append(e)

    def add_names(self, rows: list[dict]) -> int:
        """Tickers missing from the FCA (some filers leave the trading code blank — CSN, Marfrig, BTG) matched by the
        exact normalised company name in brapi's list ({ticker, name}) against CVM names; unique matches only."""
        if not hasattr(self, "_names"):
            idx: dict[str, set[str]] = {}
            for cd, rows_ in self.company.items():
                for c in rows_:
                    for n in (c["name"], c["trade_name"]):
                        if n:
                            idx.setdefault(norm_name(n), set()).add(cd)
            for r in self.listing:
                cd = r["cd_cvm"] or self.cd_of_cnpj.get(r["cnpj"])
                if r["name"] and cd:
                    idx.setdefault(norm_name(r["name"]), set()).add(cd)
            self._names = idx
        n = 0
        for r in rows:
            t = norm_ticker(r.get("ticker") or "")
            if not t or t in self.tickers or not kind_of_ticker(t) or (r.get("ticker") or "").endswith("F"):
                continue
            cds = self._names.get(norm_name(r.get("name") or ""))
            if not cds or len(cds) != 1:
                continue
            cd = next(iter(cds))
            e = {"ticker": t, "cnpj": None, "cd_cvm": cd, "kind": kind_of_ticker(t), "pn_class": "", "years": set(),
                 "start": None, "end": None, "unit_on": None, "unit_pn": None, "name": r.get("name"), "source": "nome brapi"}
            self.tickers[t] = e
            self.by_cd.setdefault(cd, []).append(e)
            self.roots.setdefault(t[:4], cd)
            n += 1
        return n

    def add_cotahist(self, rows: list[dict]) -> None:
        """COTAHIST stock tickers (ticker, isin, first, last): map by ISIN issuer prefix / ticker root, else orphan."""
        for r in rows:
            t = norm_ticker(r["ticker"])
            if not t or not kind_of_ticker(t):
                continue
            root = (r.get("isin") or "")[2:6] or t[:4]
            cd = self.roots.get(root) or self.roots.get(t[:4])
            if t in self.tickers:
                e = self.tickers[t]
                if not e.get("start") or r["first"] < e["start"]:
                    e["start"] = r["first"] if not e.get("start") else min(e["start"], r["first"])
                continue
            e = {"ticker": t, "cnpj": None, "cd_cvm": cd, "kind": kind_of_ticker(t), "pn_class": "", "years": set(),
                 "start": r["first"], "end": r["last"], "unit_on": None, "unit_pn": None, "name": None, "source": "COTAHIST"}
            if cd:
                self.tickers[t] = e
                self.by_cd.setdefault(cd, []).append(e)
            else:
                self.orphans[t] = e

    def cd_of(self, x: str) -> str | None:
        x = (x or "").strip().upper()
        if x.isdigit():
            return norm_cvm(x)
        t = norm_ticker(x) or x
        e = self.tickers.get(t)
        if e and e.get("cd_cvm"):
            return e["cd_cvm"]
        return self.roots.get(t[:4])

    def valid(self, e: dict, d: str) -> bool:
        return (not e.get("start") or e["start"] <= d) and (not e.get("end") or d <= e["end"])

    def tickers_of(self, cd: str, d: str) -> list[dict]:
        return [e for e in self.by_cd.get(cd, []) if self.valid(e, d)]

    def name(self, cd: str) -> str | None:
        rows = self.company.get(cd) or []
        if rows:
            r = max(rows, key=lambda r: r["dt_reg"])
            return r["trade_name"] or r["name"]
        return next((e.get("name") for e in self.by_cd.get(cd, []) if e.get("name")), None)

    # -- membership ----------------------------------------------------------
    def registered(self, cd: str, d: str) -> bool:
        rows = self.company.get(cd)
        if not rows:
            return True                     # not in the cadastro snapshot: trust the FCA
        return any(r["dt_reg"] <= d and (not r["dt_cancel"] or d < r["dt_cancel"]) for r in rows)

    def members(self, d: str) -> dict[str, dict]:
        """{cd_cvm: {name, tickers}} — registered on d with shares listed on d (FCA of year(d) or the year before)."""
        y = int(d[:4])
        out: dict[str, dict] = {}
        for r in self.listing:
            if r["year"] not in (y, y - 1) or r["kind"] not in EQUITY:
                continue
            if (r["start"] and r["start"] > d) or (r["end"] and r["end"] < d):
                continue
            cd = r["cd_cvm"] or self.cd_of_cnpj.get(r["cnpj"])
            if not cd or not self.registered(cd, d):
                continue
            out.setdefault(cd, {"cd_cvm": cd, "name": self.name(cd) or r["name"]})
        for cd, m in out.items():
            m["tickers"] = [e["ticker"] for e in self.tickers_of(cd, d)]
        return out

    # -- shares --------------------------------------------------------------
    def shares_asof(self, cd: str, cutoff: str) -> dict | None:
        rows = self.shares.get(cd)
        if not rows:
            return None
        lv = _latest_versions(rows, cutoff)
        if not lv:
            return None
        filings = [r for (doc, _), r in lv.items() if doc != "FRE"]
        fre = [r for (doc, _), r in lv.items() if doc == "FRE"]
        a = max(filings, key=lambda r: r["dt_refer"]) if filings else None
        b = max(fre, key=lambda r: r["dt_refer"]) if fre else None
        pick = a if a and (not b or _days(a["dt_refer"], b["dt_refer"]) < FRE_PREFER_DAYS) else b
        age = _days(pick["dt_refer"], cutoff)
        if age > MAX_AGE_SHARES:
            return None
        three = _shift(cutoff, -3 * 366)
        others = [r["qt_total"] for r in lv.values() if r is not pick and r["dt_refer"] >= three]
        k = fix_scale(pick["qt_total"], others)
        if k == 1.0:                       # no other reading: book value per share above R$ 5,000 → thousands
            bk = self.book_asof(cd, cutoff)
            if bk and bk["value"] > 0 and bk["value"] / pick["qt_total"] > 5000:
                k = 1000.0
        on, pn = pick["qt_on"] * k, pick["qt_pn"] * k
        tot = pick["qt_total"] * k
        if on + pn <= 0:
            on = tot
        t_on, t_pn = (pick["tes_on"] or 0) * k, (pick["tes_pn"] or 0) * k
        out_on, out_pn = max(0.0, on - t_on), max(0.0, pn - t_pn)
        return {"cd_cvm": cd, "doc": pick["doc"], "dt_refer": pick["dt_refer"], "versao": pick["versao"], "dt_receb": pick["dt_receb"],
                "on": on, "pn": pn, "total": tot, "treasury_on": t_on, "treasury_pn": t_pn, "treasury": t_on + t_pn,
                "out_on": out_on, "out_pn": out_pn, "outstanding": out_on + out_pn, "scale": k, "age_days": age}

    # -- fundamentals --------------------------------------------------------
    def _periods(self, cd: str, cutoff: str, field: str) -> list[dict]:
        rows = [r for r in self.fund.get(cd, []) if r.get(field) is not None]
        return sorted(_latest_versions(rows, cutoff).values(), key=lambda r: r["dt_refer"])

    def book_asof(self, cd: str, cutoff: str) -> dict | None:
        ps = self._periods(cd, cutoff, "equity")
        if not ps or _days(ps[-1]["dt_refer"], cutoff) > MAX_AGE_FUND:
            return None
        p = ps[-1]
        v = p["equity_parent"] if p["equity_parent"] is not None else p["equity"]
        return {"value": v, "dt_refer": p["dt_refer"], "doc": p["doc"], "versao": p["versao"], "dt_receb": p["dt_receb"], "basis": p["basis"]}

    def ttm_asof(self, cd: str, cutoff: str) -> dict | None:
        ps = self._periods(cd, cutoff, "ni")
        if not ps or _days(ps[-1]["dt_refer"], cutoff) > MAX_AGE_FUND:
            return None

        def val(r):
            return r["ni_parent"] if r["ni_parent"] is not None else r["ni"]

        def span(r):
            return _days(r["ni_start"], r["dt_refer"]) if r.get("ni_start") else 365

        p = ps[-1]
        if span(p) >= 330:
            return {"value": val(p), "basis": "anual", "dt_refer": p["dt_refer"], "dt_receb": p["dt_receb"], "doc": p["doc"]}
        fy_end = _shift(p["ni_start"], -1)
        annual = next((r for r in reversed(ps) if abs(_days(r["dt_refer"], fy_end)) <= 5 and span(r) >= 330), None)
        year_ago = _shift(p["dt_refer"], -365)
        prior = next((r for r in reversed(ps) if abs(_days(r["dt_refer"], year_ago)) <= 5 and abs(span(r) - span(p)) <= 20), None)
        if annual and prior:
            return {"value": val(p) + val(annual) - val(prior), "basis": "12m", "dt_refer": p["dt_refer"],
                    "dt_receb": max(p["dt_receb"], annual["dt_receb"], prior["dt_receb"]), "doc": p["doc"]}
        last_annual = next((r for r in reversed(ps) if span(r) >= 330), None)
        if last_annual and _days(last_annual["dt_refer"], cutoff) <= MAX_AGE_FUND:
            return {"value": val(last_annual), "basis": "anual (sem trimestres para 12m)", "dt_refer": last_annual["dt_refer"],
                    "dt_receb": last_annual["dt_receb"], "doc": last_annual["doc"]}
        return None

    # -- market cap ----------------------------------------------------------
    def market_cap(self, cd: str, cutoff: str, price_day: str, price_of) -> dict | None:
        """Σ class outstanding × class close. price_of(ticker) → (close, events, raw) or None, close on price_day.
        Share counts known by cutoff; adjusted closes pair with counts × events after the filing date."""
        sh = self.shares_asof(cd, cutoff)
        if not sh:
            return None
        tks = self.tickers_of(cd, price_day)
        px: dict[str, tuple] = {}
        for e in tks:
            got = price_of(e["ticker"])
            if got and got[0]:
                px[e["ticker"]] = (e, *got)

        def per_share(kind: str):
            for t, (e, close, events, raw) in px.items():
                if e["kind"] == kind:
                    if not raw and close * _factor(events, price_day) > RAW_PRICE_MAX:
                        continue          # implied raw price implausible: brapi's adjustment includes an unlisted event
                    f = _factor(events, sh["dt_refer"], price_day if raw else None)
                    return close * f, t
            return None

        on_p, pn_p = per_share("ON"), per_share("PN")
        approx = []
        if not on_p and not pn_p:
            for t, (e, close, events, raw) in px.items():
                if e["kind"] == "UNIT":
                    n = (e.get("unit_on") or 0) + (e.get("unit_pn") or 0)
                    if n:
                        on_p = pn_p = (close / n * _factor(events, sh["dt_refer"], price_day if raw else None), t)
                        approx.append(f"{t} ÷ {n:g}")
                        break
        if not on_p and not pn_p:
            return None
        if sh["out_on"] and not on_p:
            on_p = pn_p
            approx.append("ON ≈ PN")
        if sh["out_pn"] and not pn_p:
            pn_p = on_p
            approx.append("PN ≈ ON")
        mc = (sh["out_on"] * on_p[0] if sh["out_on"] else 0.0) + (sh["out_pn"] * pn_p[0] if sh["out_pn"] else 0.0)
        return {"value": mc, "shares": sh, "on_ticker": on_p[1] if on_p else None, "pn_ticker": pn_p[1] if pn_p else None,
                "approx": approx}

    def signals(self, cd: str, cutoff: str, price_day: str, price_of, traded: float | None = None) -> dict | None:
        """Market cap, B/P and E/P with information received by cutoff. Sanity checks (data known on the day): price
        to book outside 0.01–1000 and, when the mean daily traded value is given, a daily turnover above 100% or
        below 0.0001% of the market cap point to counts filed in thousands (×1000 or ÷1000 when that makes it
        plausible); otherwise the stock is dropped rather than mis-ranked."""
        mc = self.market_cap(cd, cutoff, price_day, price_of)
        if not mc or mc["value"] <= 0:
            return None
        book, ttm = self.book_asof(cd, cutoff), self.ttm_asof(cd, cutoff)
        m = mc["value"]
        unit_fix = 1.0
        if book and book["value"] > 0:
            pb = m / book["value"]
            if pb < 0.01 and 0.05 <= pb * 1000 <= 50:
                unit_fix = 1000.0             # counts filed in thousands with no unit reading to compare against
            elif pb > 1000 and 0.05 <= pb / 1000 <= 50:
                unit_fix = 0.001
            elif not 0.005 <= pb <= 1000:
                return None                   # implausible: drop rather than mis-rank
        if traded and unit_fix == 1.0:
            turn = traded / m
            if turn > 1.0:
                if traded / (m * 1000) > 0.2:
                    return None
                unit_fix = 1000.0
            elif turn < 1e-6:
                if traded / (m / 1000) < 1e-5:
                    return None
                unit_fix = 0.001
        m *= unit_fix
        return {"mcap": m, "bp": book["value"] / m if book else None, "ep": ttm["value"] / m if ttm else None,
                "book": book, "ttm": ttm, "approx": mc["approx"], "unit_fix": unit_fix, "scale": mc["shares"]["scale"],
                "shares": mc["shares"]}


def pit() -> Pit:
    """Cached snapshot (rebuilt after any CVM load or COTAHIST import)."""
    key = (_stamp(), (store.one("SELECT MAX(rowid) AS m FROM price_bar") or {}).get("m"))
    hit = _cache.get("pit")
    if hit and hit[0] == key:
        return hit[1]
    p = Pit()
    _cache["pit"] = (key, p)
    return p


# ---------------------------------------------------------------- prices and liquidity from price_bar

def cotahist_source() -> str:
    from .sources import cotahist
    return cotahist.SOURCE


def cotahist_tickers() -> list[dict]:
    """Stock and unit tickers in imported COTAHIST bars (ISIN type ACN / CDA): [{ticker, isin, first, last}]."""
    rows = store.rows("SELECT ticker, MAX(isin) AS isin, MIN(date) AS first, MAX(date) AS last FROM price_bar "
                      "WHERE source=? GROUP BY ticker", (cotahist_source(),))
    return [r for r in rows if (r["isin"] or "")[6:9] in ("ACN", "CDA") or (not r["isin"] and kind_of_ticker(r["ticker"]))]


def cotahist_years() -> dict[int, int]:
    """{year: sessions} of imported COTAHIST bars."""
    rows = store.rows("SELECT substr(date,1,4) AS y, COUNT(DISTINCT date) AS n FROM price_bar WHERE source=? GROUP BY y",
                      (cotahist_source(),))
    return {int(r["y"]): r["n"] for r in rows}


def suggest_years(first: str, last: str) -> list[int]:
    """Years in [first, last] without (≥ 200 sessions of) imported COTAHIST — what to download from B3."""
    have = cotahist_years()
    return [y for y in range(int(first[:4]), int(last[:4]) + 1) if have.get(y, 0) < 200 and y < date.today().year] + \
        ([date.today().year] if have.get(date.today().year, 0) < 20 and int(last[:4]) >= date.today().year else [])


class Traded:
    """Daily traded value (R$) per ticker from price_bar: COTAHIST volume (already R$), else brapi close × volume.
    brapi closes are restated to current-share units but its volumes are the raw share counts of each day (PETR4's
    and BBAS3's volumes double at their 2:1 splits), so a brapi bar's value is close × Π(share events with last
    cum date on or after the bar) × volume — `events` {ticker: [(date, factor)]}; a ticker with no events entry is
    taken as having none. A restated close above RAW_PRICE_MAX means brapi adjusted for an event its list lacks
    (PDG's 2023 100:1 reverse split): that bar counts as zero rather than a huge value. Cumulative sums for O(log n)
    window queries."""

    def __init__(self, tickers, events: dict[str, list] | None = None):
        src = cotahist_source()
        events = events or {}
        self.d: dict[str, array] = {}
        self.c: dict[str, array] = {}
        tickers = sorted(set(tickers))
        for i in range(0, len(tickers), 400):
            chunk = tickers[i:i + 400]
            rows = store.db().execute(
                f"SELECT ticker, date, source, close, volume FROM price_bar WHERE ticker IN ({','.join('?' * len(chunk))}) "
                "ORDER BY ticker, date, CASE WHEN source=? THEN 0 ELSE 1 END", (*chunk, src)).fetchall()
            cur, last_d, ds, cs, acc, evs = None, None, None, None, 0.0, []
            for t, d, s, close, vol in rows:
                if t != cur:
                    cur, last_d, acc = t, None, 0.0
                    ds, cs = self.d.setdefault(t, array("i")), self.c.setdefault(t, array("d"))
                    evs = sorted(events.get(t) or [])
                if d == last_d:
                    continue                                   # COTAHIST first on the same date
                last_d = d
                if s == src:
                    v = vol or 0.0
                else:
                    raw_px = (close or 0.0) * (_factor(evs, d) if evs else 1.0)
                    v = raw_px * (vol or 0.0) if raw_px <= RAW_PRICE_MAX else 0.0   # unlisted reverse split: unknown
                acc += v
                ds.append(date.fromisoformat(d).toordinal())
                cs.append(acc)

    def window(self, t: str, d0: str, d1: str) -> tuple[float, int, str | None]:
        """(Σ traded, sessions, last session) over d0 < date ≤ d1."""
        ds = self.d.get(t)
        if not ds:
            return 0.0, 0, None
        a, b = bisect_right(ds, date.fromisoformat(d0).toordinal()), bisect_right(ds, date.fromisoformat(d1).toordinal())
        if b <= a:
            return 0.0, 0, None
        cs = self.c[t]
        tot = cs[b - 1] - (cs[a - 1] if a > 0 else 0.0)
        return tot, b - a, date.fromordinal(ds[b - 1]).isoformat()


def despike(dates: list[str], closes: list[float]) -> tuple[list[float], list[tuple[str, float]]]:
    """Raw closes → price index with split-like jumps (ratio within 3% of an integer k ≥ 2 or 1/k) neutralised, and
    the detected events [(last cum date, new shares per old share)]."""
    idx, events = [1.0], []
    for i in range(1, len(closes)):
        a, b = closes[i - 1], closes[i]
        r = b / a if a else 1.0
        k = round(1 / r) if 0 < r < 0.55 else round(r) if r > 1.8 else 0
        if k >= 2 and abs((1 / r if r < 1 else r) / k - 1) < 0.03:
            events.append((dates[i - 1], float(k) if r < 1 else 1.0 / k))
            idx.append(idx[-1])
            continue
        idx.append(idx[-1] * r)
    return idx, events


def cotahist_series(tickers) -> dict[str, dict]:
    """Price-only series from imported COTAHIST bars (raw closes, splits neutralised; no proceeds)."""
    out = {}
    for t in tickers:
        rows = store.rows("SELECT date, close FROM price_bar WHERE ticker=? AND source=? AND close>0 ORDER BY date",
                          (t, cotahist_source()))
        if len(rows) < 2:
            continue
        ds, cl = [r["date"] for r in rows], [r["close"] for r in rows]
        tr, events = despike(ds, cl)
        out[t] = {"ticker": t, "kind": "br", "currency": "BRL", "name": None, "dates": ds, "close": cl, "tr": tr, "divs": [],
                  "sources": [cotahist_source()], "raw": True, "events": events,
                  "notes": ["COTAHIST bruto: sem proventos (retorno = preço); saltos de desdobramento neutralizados"]}
    return out


SHARE_EVENTS = ("DESDOBRAMENTO", "GRUPAMENTO", "BONIFICACAO")


def events_of(ticker: str) -> list[tuple[str, float]]:
    """Share events (last cum date, new shares per old share) from brapi (cached 12 h); [] when unavailable. Only
    splits, reverse splits and bonus shares: brapi's list also carries mergers (INCORPORACAO), redemptions of
    subscription receipts (RESG TOTAL RV) and capital restructurings whose 'factor' is not a share split of this
    ticker — brapi's own adjusted closes ignore them."""
    from . import stats_api
    try:
        items = stats_api.h_events({}, ticker)["items"]
    except Exception:
        return []
    return [(e["date"], float(e["factor"])) for e in items
            if e.get("date") and e.get("factor") and (e.get("label") or "").upper() in SHARE_EVENTS]


# ---------------------------------------------------------------- universe as of a date

def close_on(s: dict, d: str) -> tuple[float, str] | None:
    """Last close on or before d within PRICE_STALE_DAYS."""
    i = bisect_right(s["dates"], d) - 1
    if i < 0 or s["dates"][i] < _shift(d, -PRICE_STALE_DAYS):
        return None
    return s["close"][i], s["dates"][i]


def universe_asof(day: str, n: int | None = None, min_traded: float = 0.0, series: dict | None = None,
                  traded: "Traded | None" = None, book: "Pit | None" = None, window_days: int = TRADED_DAYS) -> dict:
    """Listed companies on `day` with coverage: members (CVM), with a known ticker, priced (a close within 10 days),
    ranked by mean daily traded value over the window to `day` (no later data); one ticker per company."""
    p = book or pit()
    series = series or {}
    mem = p.members(day)
    orphans = {t: e for t, e in p.orphans.items() if p.valid(e, day)}
    all_tk = {t for m in mem.values() for t in m["tickers"]} | set(orphans)
    tr = traded or Traded(all_tk)
    d0 = _shift(day, -window_days)
    rows, missing, with_ticker = [], [], 0
    groups = [(cd, m["name"], m["tickers"]) for cd, m in mem.items()] + [(f"B3:{t}", None, [t]) for t in orphans]
    for cd, name, tks in groups:
        if tks:
            with_ticker += 1
        best = None
        for t in tks:
            s = series.get(t)
            got = close_on(s, day) if s else None
            tot, k, last = tr.window(t, d0, day)
            if not got and last and last >= _shift(day, -PRICE_STALE_DAYS):
                got = (None, last)
            if not got:
                continue
            cand = {"ticker": t, "traded": tot / k if k else None, "days": k, "last": got[1]}
            if best is None or (cand["traded"] or -1) > (best["traded"] or -1):
                best = cand
        if best:
            rows.append({"cd_cvm": None if cd.startswith("B3:") else cd, "name": name, **best, "orphan": cd.startswith("B3:")})
        else:
            missing.append({"cd_cvm": None if cd.startswith("B3:") else cd, "name": name, "tickers": tks})
    rows.sort(key=lambda r: (-(r["traded"] or -1), r["ticker"]))
    elig = [r for r in rows if (r["traded"] or 0) >= min_traded]
    return {"date": day, "members": len(mem), "orphans": len(orphans), "with_ticker": with_ticker, "priced": len(rows),
            "eligible": len(elig), "no_volume": sum(1 for r in rows if r["traded"] is None),
            "rows": elig[:n] if n else elig, "missing": sorted(missing, key=lambda m: m["name"] or "")}


# ---------------------------------------------------------------- HTTP handlers

def _brapi_names(p: "Pit") -> None:
    """Map tickers the FCA leaves blank by company name in brapi's stock list (cached by movers)."""
    try:
        from . import movers
        p.add_names(movers.universe("stock"))
    except Exception:
        pass


def _date(q) -> str:
    d = (q.get("date") or date.today().isoformat())[:10]
    date.fromisoformat(d)
    return d


def h_shares(q, x):
    """Point-in-time share count of a company or ticker on a date (CVM ITR/DFP composição do capital; FRE before 2020),
    with every filing version and its receipt date."""
    d = _date(q)
    since = (q.get("since") or str(int(d[:4]) - 6))[:4]
    notes = ensure(range(int(since), int(d[:4]) + 1), fundamentals=(q.get("fund") == "1"))
    p = pit()
    _brapi_names(p)
    cd = p.cd_of(x)
    if not cd:
        raise LookupError(f"{x}: empresa não encontrada nos dados da CVM (FCA) / {x}: company not found in the CVM data (FCA)")
    sh = p.shares_asof(cd, d)
    t = norm_ticker(x) if not x.isdigit() else None
    e = p.tickers.get(t) if t else None
    if sh and e:
        sh["class"] = e["kind"]
        sh["class_outstanding"] = sh["out_on"] if e["kind"] == "ON" else sh["out_pn"] if e["kind"] == "PN" else None
    hist = sorted(p.shares.get(cd, []), key=lambda r: (r["dt_receb"], r["dt_refer"], r["versao"]))
    return {"cd_cvm": cd, "name": p.name(cd), "date": d, "shares": sh, "tickers": [
        {k: v for k, v in e.items() if k != "years"} for e in p.by_cd.get(cd, [])],
        "book": p.book_asof(cd, d), "ttm": p.ttm_asof(cd, d),
        "history": [{k: r[k] for k in ("doc", "dt_refer", "versao", "dt_receb", "qt_on", "qt_pn", "qt_total", "tes_total")} for r in hist],
        "notes": notes}


def h_pitu(q):
    """Listed universe on a date including companies that left later (CVM cadastro + FCA), with price coverage
    (stored bars only: imported COTAHIST and brapi histories already downloaded) and the COTAHIST years to import."""
    d = _date(q)
    n = int(q.get("n") or 0) or None
    notes = ensure(range(int(d[:4]) - 1, int(d[:4]) + 1), fundamentals=False)
    series, events = {}, {}
    p = pit()
    _brapi_names(p)
    for cd, m in p.members(d).items():
        for t in m["tickers"]:
            hit = store.kv_get(f"quant:series2:{t}")
            if hit:
                series[t] = json.loads(hit)["data"]
            ev = store.kv_get(f"events:{t}")
            if ev:
                events[t] = [(e["date"], float(e["factor"])) for e in json.loads(ev)["data"]["items"]
                             if e.get("date") and e.get("factor") and (e.get("label") or "").upper() in SHARE_EVENTS]
    tickers = {t for m in p.members(d).values() for t in m["tickers"]} | set(p.orphans)
    u = universe_asof(d, n, float(q.get("min") or 0), series, traded=Traded(tickers, events), book=p)
    return {**u, "cotahist_years": cotahist_years(), "suggest": suggest_years(d, d), "notes": notes,
            "price_sources": "COTAHIST importado (IMPORT) e históricos brapi já baixados (cache)"}


ROUTES_GET = [
    (r"^/api/pitshares/([A-Za-z0-9]+)$", h_shares),
    (r"^/api/pitu$", h_pitu),
]
