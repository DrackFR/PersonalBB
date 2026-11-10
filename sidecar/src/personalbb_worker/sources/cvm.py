"""CVM open data (dados.cvm.gov.br, ODbL): company registry, tickers (FCA),
financial statements (DFP annual / ITR quarterly) and filings (IPE).

Large ZIPs are downloaded once into the raw cache and parsed on demand for a
single company; parsed facts are kept in SQLite with DT_RECEB as available_at.
"""

import csv
import io
import json
import zipfile
from datetime import date

from .. import store
from ..net import cached_file, now_iso

SOURCE = "CVM"
BASE = "https://dados.cvm.gov.br/dados/CIA_ABERTA"
DAY = 86400
STATEMENTS = ("DRE", "BPA", "BPP", "DFC_MI")


def _norm_cvm(v: str) -> str:
    try:
        return str(int(v))
    except (TypeError, ValueError):
        return (v or "").strip()


def _reader(fh):
    return csv.DictReader(io.TextIOWrapper(fh, encoding="latin-1", newline=""), delimiter=";")


def _pick(row: dict, *names: str) -> str:
    for n in names:
        if n in row and row[n] is not None:
            return row[n].strip()
    return ""


# --------------------------------------------------------------------- registry

def load_cadastro() -> dict:
    path, meta = cached_file(f"{BASE}/CAD/DADOS/cad_cia_aberta.csv", SOURCE, "cad_cia_aberta.csv", 7 * DAY)
    if store.kv_get("cvm:cad") == meta["fetched_at"]:
        return meta
    out = []
    with open(path, "rb") as fh:
        for r in _reader(fh):
            out.append((_norm_cvm(r.get("CD_CVM")), r.get("CNPJ_CIA"), r.get("DENOM_SOCIAL"), r.get("DENOM_COMERC"),
                        r.get("SETOR_ATIV"), r.get("SIT"), r.get("DT_REG"), r.get("CATEG_REG"), r.get("MUN"),
                        r.get("UF"), r.get("CONTROLE_ACIONARIO"), "CVM cadastro", meta["fetched_at"]))
    conn = store.db()
    conn.executemany("INSERT OR REPLACE INTO company VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", out)
    conn.commit()
    store.kv_set("cvm:cad", meta["fetched_at"])
    return meta


def load_tickers() -> dict:
    """Build ticker -> company map from the FCA 'valor mobiliário' table."""
    load_cadastro()
    last_err = None
    for year in (date.today().year, date.today().year - 1):
        try:
            path, meta = cached_file(f"{BASE}/DOC/FCA/DADOS/fca_cia_aberta_{year}.zip", SOURCE,
                                     f"fca_cia_aberta_{year}.zip", 7 * DAY)
            break
        except Exception as e:
            last_err = e
    else:
        raise last_err
    if store.kv_get("cvm:fca") == meta["fetched_at"]:
        return meta
    by_cnpj = {r["cnpj"]: r for r in store.rows("SELECT cd_cvm, cnpj, name, trade_name FROM company")}
    out = {}
    with zipfile.ZipFile(path) as z:
        member = next(n for n in z.namelist() if "valor_mobiliario" in n)
        with z.open(member) as fh:
            for r in _reader(fh):
                ticker = _pick(r, "Codigo_Negociacao").upper()
                if not ticker or len(ticker) > 12:
                    continue
                cnpj = _pick(r, "CNPJ_Companhia")
                co = by_cnpj.get(cnpj, {})
                out[ticker] = (f"BR:{ticker}", ticker, co.get("trade_name") or co.get("name") or _pick(r, "Nome_Empresarial"),
                               cnpj, co.get("cd_cvm"), None, "EQ", "BRL", "BVMF", "CVM FCA", meta["fetched_at"])
    conn = store.db()
    conn.executemany("INSERT OR REPLACE INTO security VALUES (?,?,?,?,?,?,?,?,?,?,?)", list(out.values()))
    conn.commit()
    store.kv_set("cvm:fca", meta["fetched_at"])
    return meta


def company(cd_cvm: str) -> dict | None:
    return store.one("SELECT * FROM company WHERE cd_cvm=?", (_norm_cvm(cd_cvm),))


# --------------------------------------------------------------------- statements

def _doc_zip(doc: str, year: int):
    d = doc.lower()
    ttl = 30 * DAY if year < date.today().year - 1 else DAY
    return cached_file(f"{BASE}/DOC/{doc}/DADOS/{d}_cia_aberta_{year}.zip", SOURCE, f"{d}_cia_aberta_{year}.zip", ttl)


def load_facts(cd_cvm: str, doc: str, year: int) -> dict:
    cd_cvm = _norm_cvm(cd_cvm)
    path, meta = _doc_zip(doc, year)
    done = store.one("SELECT ingested_at FROM fact_loaded WHERE cd_cvm=? AND doc=? AND year=?", (cd_cvm, doc, year))
    if done and done["ingested_at"] >= meta["fetched_at"]:
        return meta
    d = doc.lower()
    out = []
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        # DT_RECEB (receipt by CVM) per (dt_refer, versao) from the index file.
        received = {}
        index = next((n for n in names if n == f"{d}_cia_aberta_{year}.csv"), None)
        if index:
            with z.open(index) as fh:
                for r in _reader(fh):
                    if _norm_cvm(r.get("CD_CVM")) == cd_cvm:
                        received[(r.get("DT_REFER"), r.get("VERSAO"))] = r.get("DT_RECEB")
        for stmt in STATEMENTS:
            member = f"{d}_cia_aberta_{stmt}_con_{year}.csv"
            if member not in names:
                continue
            with z.open(member) as fh:
                for r in _reader(fh):
                    if _norm_cvm(r.get("CD_CVM")) != cd_cvm:
                        continue
                    try:
                        v = float(r.get("VL_CONTA") or "nan")
                    except ValueError:
                        v = None
                    out.append((cd_cvm, doc, stmt, r.get("DT_REFER"), int(r.get("VERSAO") or 1), r.get("ORDEM_EXERC"),
                                r.get("DT_INI_EXERC") or None, r.get("DT_FIM_EXERC"), r.get("CD_CONTA"), r.get("DS_CONTA"),
                                v, r.get("ESCALA_MOEDA"), r.get("MOEDA"),
                                received.get((r.get("DT_REFER"), r.get("VERSAO"))), f"CVM {doc}", meta["fetched_at"]))
    conn = store.db()
    conn.executemany("INSERT OR REPLACE INTO fundamental_fact VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", out)
    conn.execute("INSERT OR REPLACE INTO fact_loaded VALUES (?,?,?,?)", (cd_cvm, doc, year, meta["fetched_at"]))
    conn.commit()
    return meta


def statement(cd_cvm: str, doc: str, stmt: str, year: int, max_depth: int = 3) -> dict:
    cd_cvm = _norm_cvm(cd_cvm)
    meta = load_facts(cd_cvm, doc, year)
    latest = store.one("""SELECT dt_refer, MAX(versao) AS versao FROM fundamental_fact
                          WHERE cd_cvm=? AND doc=? AND statement=? AND substr(dt_refer,1,4)=?
                          GROUP BY dt_refer ORDER BY dt_refer DESC LIMIT 1""",
                       (cd_cvm, doc, stmt, str(year)))
    if not latest:
        return {"rows": [], "columns": [], "meta": meta, "dt_refer": None}
    facts = store.rows("""SELECT * FROM fundamental_fact WHERE cd_cvm=? AND doc=? AND statement=?
                          AND dt_refer=? AND versao=? ORDER BY cd_conta""",
                       (cd_cvm, doc, stmt, latest["dt_refer"], latest["versao"]))
    cols = []
    for f in facts:
        key = f"{f['ordem']}|{f['dt_ini'] or ''}|{f['dt_fim']}"
        if key not in cols:
            cols.append(key)
    cols.sort(key=lambda k: (k.split("|")[0] != "ÚLTIMO", k.split("|")[2]), reverse=False)
    rows = {}
    for f in facts:
        depth = f["cd_conta"].count(".") + 1
        if depth > max_depth:
            continue
        row = rows.setdefault(f["cd_conta"], {"code": f["cd_conta"], "label": f["ds_conta"], "depth": depth, "values": {}})
        row["values"][f"{f['ordem']}|{f['dt_ini'] or ''}|{f['dt_fim']}"] = f["value"]
    first = facts[0]
    return {
        "dt_refer": latest["dt_refer"], "versao": latest["versao"], "escala": first["escala"], "moeda": first["moeda"],
        "available_at": first["available_at"], "columns": cols,
        "rows": sorted(rows.values(), key=lambda r: [int(p) if p.isdigit() else p for p in r["code"].split(".")]),
        "meta": meta, "restated": latest["versao"] > 1,
    }


def _qlabel(dt_fim: str) -> str:
    return f"{int(dt_fim[5:7]) // 3}T{dt_fim[2:4]}"


def periods(cd_cvm: str, doc: str, stmt: str, last_year: int, n: int = 6, max_depth: int = 3) -> dict:
    """Several periods side by side, newest first.

    ITR: 3-month columns (1T…3T) from each quarter's latest version; 4T comes from the
    DFP balance (instants) or as DFP full year minus 9-month YTD (flows, marked derived).
    DFP: one fiscal-year column per DFP file (ÚLTIMO of its latest version).
    Each column keeps its own CVM receipt date (DT_RECEB) as point-in-time availability.
    """
    cd_cvm = _norm_cvm(cd_cvm)
    instant = stmt in ("BPA", "BPP")
    years = range(last_year, last_year - (max(2, (n + 3) // 4) if doc == "ITR" else n) - 1, -1)
    metas, cols = [], {}
    for y in years:
        for d in (("ITR", "DFP") if doc == "ITR" else ("DFP",)):
            try:
                metas.append(load_facts(cd_cvm, d, y))
            except Exception:
                continue
    def latest_versions(d: str):
        return store.rows("""SELECT dt_refer, MAX(versao) AS versao FROM fundamental_fact WHERE cd_cvm=? AND doc=?
                             AND statement=? GROUP BY dt_refer ORDER BY dt_refer DESC""", (cd_cvm, d, stmt))

    def facts(d: str, dt_refer: str, versao: int):
        return store.rows("""SELECT * FROM fundamental_fact WHERE cd_cvm=? AND doc=? AND statement=? AND dt_refer=?
                             AND versao=? AND ordem='ÚLTIMO'""", (cd_cvm, d, stmt, dt_refer, versao))

    def span(f) -> int:
        if not f["dt_ini"]:
            return 0
        return (date.fromisoformat(f["dt_fim"]) - date.fromisoformat(f["dt_ini"])).days

    if doc == "ITR":
        ytd9: dict[str, dict[str, float]] = {}
        for lv in latest_versions("ITR"):
            fs = facts("ITR", lv["dt_refer"], lv["versao"])
            key = f"{_qlabel(lv['dt_refer'])}|{'' if instant else ''}|{lv['dt_refer']}"
            vals = {f["cd_conta"]: (f["value"], f["ds_conta"]) for f in fs if instant or span(f) <= 100}
            if lv["dt_refer"][5:7] == "09":
                ytd9[lv["dt_refer"][:4]] = {f["cd_conta"]: f["value"] for f in fs if span(f) > 100}
            if vals:
                cols[key] = {"vals": vals, "available_at": fs[0]["available_at"], "versao": lv["versao"], "derived": False}
        for lv in latest_versions("DFP"):
            y = lv["dt_refer"][:4]
            fs = facts("DFP", lv["dt_refer"], lv["versao"])
            if instant:
                vals = {f["cd_conta"]: (f["value"], f["ds_conta"]) for f in fs}
                derived = False
            else:
                nine = ytd9.get(y)
                if not nine:
                    continue
                vals = {f["cd_conta"]: (f["value"] - nine[f["cd_conta"]], f["ds_conta"])
                        for f in fs if f["value"] is not None and nine.get(f["cd_conta"]) is not None}
                derived = True
            cols[f"{_qlabel(lv['dt_refer'])}{'*' if derived else ''}||{lv['dt_refer']}"] = {
                "vals": vals, "available_at": fs[0]["available_at"] if fs else None, "versao": lv["versao"], "derived": derived}
    else:
        for lv in latest_versions("DFP"):
            fs = facts("DFP", lv["dt_refer"], lv["versao"])
            cols[f"FY {lv['dt_refer'][:4]}||{lv['dt_refer']}"] = {
                "vals": {f["cd_conta"]: (f["value"], f["ds_conta"]) for f in fs},
                "available_at": fs[0]["available_at"] if fs else None, "versao": lv["versao"], "derived": False}
    # The store holds every year ever loaded; keep only periods up to the year asked for.
    keys = sorted((k for k in cols if k.split("|")[2][:4] <= str(last_year)), key=lambda k: k.split("|")[2], reverse=True)[:n]
    rows: dict[str, dict] = {}
    for k in keys:
        for code, (v, label) in cols[k]["vals"].items():
            depth = code.count(".") + 1
            if depth > max_depth:
                continue
            rows.setdefault(code, {"code": code, "label": label, "depth": depth, "values": {}})["values"][k] = v
    first = store.one("SELECT escala, moeda FROM fundamental_fact WHERE cd_cvm=? AND statement=? LIMIT 1", (cd_cvm, stmt)) or {}
    newest = cols[keys[0]] if keys else {}
    return {
        "dt_refer": keys[0].split("|")[2] if keys else None, "versao": newest.get("versao"),
        "escala": first.get("escala"), "moeda": first.get("moeda"), "available_at": newest.get("available_at"),
        "columns": keys, "col_meta": {k: {x: cols[k][x] for x in ("available_at", "versao", "derived")} for k in keys},
        "rows": sorted(rows.values(), key=lambda r: [int(p) if p.isdigit() else p for p in r["code"].split(".")]),
        "meta": metas[0] if metas else {}, "restated": any(cols[k]["versao"] > 1 for k in keys),
        "multi": True,
    }


# --------------------------------------------------------------------- filings

def filings(cd_cvm: str, year: int, limit: int = 200) -> dict:
    cd_cvm = _norm_cvm(cd_cvm)
    path, meta = cached_file(f"{BASE}/DOC/IPE/DADOS/ipe_cia_aberta_{year}.zip", SOURCE,
                             f"ipe_cia_aberta_{year}.zip", DAY if year >= date.today().year else 30 * DAY)
    out = []
    with zipfile.ZipFile(path) as z:
        member = next(n for n in z.namelist() if n.endswith(".csv"))
        with z.open(member) as fh:
            for r in _reader(fh):
                if _norm_cvm(_pick(r, "Codigo_CVM", "CD_CVM")) != cd_cvm:
                    continue
                out.append({
                    "delivered": _pick(r, "Data_Entrega"), "reference": _pick(r, "Data_Referencia"),
                    "category": _pick(r, "Categoria"), "type": _pick(r, "Tipo"), "kind": _pick(r, "Especie"),
                    "subject": _pick(r, "Assunto"), "version": _pick(r, "Versao"), "link": _pick(r, "Link_Download"),
                })
    out.sort(key=lambda r: r["delivered"], reverse=True)
    return {"items": out[:limit], "meta": meta}


# --------------------------------------------------------------------- screening metrics

_NEEDED = {
    "DRE": {"3.01": "receita", "3.03": "lucro_bruto", "3.05": "ebit", "3.11": "lucro_liq"},
    "BPA": {"1": "ativo", "1.01.01": "caixa", "1.01.02": "aplic"},
    "BPP": {"2.03": "pl", "2.01.04": "div_cp", "2.02.01": "div_lp"},
}


def build_screen_metrics(year: int) -> dict:
    """Compute per-company annual metrics from the DFP of `year` (latest version, ÚLTIMO)."""
    path, meta = _doc_zip("DFP", year)
    if store.kv_get(f"screen:v4:{year}") == meta["fetched_at"]:  # v2: SCORE metrics added (W1-2); v3: F7 materiality; v4: Piotroski parent NI
        return meta
    raw: dict[str, dict] = {}
    names: dict[str, str] = {}
    versions: dict[str, int] = {}
    received: dict[str, str] = {}
    with zipfile.ZipFile(path) as z:
        with z.open(f"dfp_cia_aberta_{year}.csv") as fh:
            for r in _reader(fh):
                cd = _norm_cvm(r.get("CD_CVM"))
                v = int(r.get("VERSAO") or 1)
                if v >= versions.get(cd, 0):
                    versions[cd] = v
                    received[cd] = r.get("DT_RECEB")
        for stmt, accounts in _NEEDED.items():
            with z.open(f"dfp_cia_aberta_{stmt}_con_{year}.csv") as fh:
                for r in _reader(fh):
                    if r.get("ORDEM_EXERC") != "ÚLTIMO" or r.get("CD_CONTA") not in accounts:
                        continue
                    cd = _norm_cvm(r.get("CD_CVM"))
                    if int(r.get("VERSAO") or 1) != versions.get(cd):
                        continue
                    scale = 1000.0 if r.get("ESCALA_MOEDA") == "MIL" else 1.0
                    try:
                        raw.setdefault(cd, {})[accounts[r["CD_CONTA"]]] = float(r["VL_CONTA"]) * scale
                    except (TypeError, ValueError):
                        pass
                    names[cd] = r.get("DENOM_CIA")
    from .. import fscores  # SCORE metrics (Piotroski, Altman Z''-EMS, Beneish) from the same DFP rows
    try:
        fs_cur = fscores.dfp_rows(path, year)
    except Exception:  # noqa: BLE001 — the other SCREEN metrics must not depend on SCORE: its metrics stay None
        fs_cur = {}
    try:
        prev_path, _ = _doc_zip("DFP", year - 1)  # its PENÚLTIMO column = t−2 (ΔROA, ΔLEVER, ΔTURN)
        fs_old = fscores.dfp_rows(prev_path, year - 1)
    except Exception:  # noqa: BLE001 — without it those 3 tests are missing; piotroski_max says how many were computed
        fs_old = {}
    sectors = {r["cd_cvm"]: r["sector"] for r in store.rows("SELECT cd_cvm, sector FROM company")}
    out = []
    for cd, m in raw.items():
        def ratio(a, b):
            return m[a] / m[b] if a in m and b in m and m[b] not in (0, None) else None
        debt = m.get("div_cp", 0) + m.get("div_lp", 0) if ("div_cp" in m or "div_lp" in m) else None
        cash = m.get("caixa", 0) + m.get("aplic", 0) if ("caixa" in m or "aplic" in m) else None
        net_debt = debt - cash if debt is not None and cash is not None else None
        metrics = {
            **m,
            "margem_bruta": ratio("lucro_bruto", "receita"),
            "margem_ebit": ratio("ebit", "receita"),
            "margem_liq": ratio("lucro_liq", "receita"),
            "roe": ratio("lucro_liq", "pl"),
            "roa": ratio("lucro_liq", "ativo"),
            "divida_liq": net_debt,
            "dl_pl": net_debt / m["pl"] if net_debt is not None and m.get("pl") else None,
            "dl_ebit": net_debt / m["ebit"] if net_debt is not None and m.get("ebit") else None,
        }
        rs = fs_cur.get(cd) or {}
        try:
            fsm = fscores.screen_metrics(rs.get("ÚLTIMO") or [], rs.get("PENÚLTIMO"),
                                         (fs_old.get(cd) or {}).get("PENÚLTIMO"), sectors.get(cd))
        except Exception:  # noqa: BLE001 — one company's odd statements leave its scores missing (None), never 0
            fsm = {}
        metrics.update({k: fsm.get(k) for k in fscores.SCREEN_KEYS})
        out.append((year, cd, names.get(cd), json.dumps(metrics), received.get(cd), "CVM DFP", now_iso()))
    conn = store.db()
    conn.execute("DELETE FROM screen_metric WHERE year=?", (year,))
    conn.executemany("INSERT INTO screen_metric VALUES (?,?,?,?,?,?,?)", out)
    conn.commit()
    store.kv_set(f"screen:v4:{year}", meta["fetched_at"])
    return meta
