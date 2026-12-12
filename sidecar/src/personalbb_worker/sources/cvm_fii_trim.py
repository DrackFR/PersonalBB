"""CVM FII quarterly informe (income statement, properties, financial assets) and the monthly balance lines REIT
metrics need, for every FII at once (dados.cvm.gov.br, ODbL, keyless).

Files, checked live on 2026-12-12:
  * FII/DOC/INF_TRIMESTRAL/DADOS/inf_trimestral_fii_YYYY.zip (~2.5 MB, rewritten daily as filings come in), one CSV
    per block, ';'-separated, latin-1, '.' decimals, ISO dates, one row per (fund, quarter, Versao):
      - _geral_: ISIN, name, Segmento_Atuacao, Quantidade_Cotas_Emitidas, Data_Entrega;
      - _resultado_contabil_financeiro_: the quarter's income statement twice, accrual ("_Contabil") and cash
        ("_Financeiro") basis. Rental income, property expenses, property sales (revenue / cost), fair-value
        adjustments (properties, securities, liquidity investments), securities income, fund expenses and
        Resultado_Trimestral_Liquido_* are for the quarter. Rendimentos_Declarados and
        Resultado_Financeiro_Liquido_Acumulado are SEMESTER-TO-DATE (the 95 % payout rule of Lei 8.668 is
        semestral): Q2 and Q4 carry Q1+Q2 and Q3+Q4 (verified on HGLG11, KNRI11, FVPQ11 for 2025);
      - _imovel_: one row per building with Classe, Area, Percentual_Vacancia, Percentual_Inadimplencia,
        Percentual_Receitas_FII (fractions);
      - _ativo_: one row per financial asset (Tipo: CRI/CRA, FII, LCI/LCA, Ações/Cotas de Sociedades…) with Valor.
        The file has no maturity, indexer or rate for CRIs.
    Data_Referencia is the quarter end, with a few odd dates (2025-06-29, 2025-09-01, 2025-12-13): the quarter is
    taken from the month.
  * FII/DOC/INF_MENSAL/DADOS/inf_mensal_fii_YYYY.zip (shared download with FIIM through cvm_funds.open_zip):
    complemento (Valor_Ativo, Patrimonio_Liquido, Cotas_Emitidas) and ativo_passivo (cash, bonds, real estate, CRI,
    LCI, FII units, receivables, and the liabilities: Obrigacoes_Aquisicao_Imoveis, Obrigacoes_Securitizacao_Recebiveis,
    Adiantamento_*, Rendimentos_Distribuir, Total_Passivo). Only each fund's latest month is kept.

Parsed results are cached in kv (`cvmtrim:v1:q:<year>`, `cvmtrim:v1:m:<year>`, 24 h; a failed refresh serves the
previous copy as stale), with the raw zips in the download cache. In a filed informe a blank line means nothing to
report (CVM leaves zero lines blank), so the parsers keep None and the metric layer decides. Fixtures mode builds
fictitious files for the brapi fixture funds (DEMO11…) and runs them through the same parsers.
"""

import io
import re
import unicodedata
import zipfile
from datetime import date

from .. import config, fixtures, kvcache
from ..net import SourceError, cached_file
from . import cvm_funds

SOURCE = "CVM (informe trimestral/mensal de FII)"
TRIM_DIR = "FII/DOC/INF_TRIMESTRAL/DADOS"
TRIM_FILE = "inf_trimestral_fii_{year}.zip"
TTL = 24 * 3600
VERSION = 2
SUSPECT = 0.8           # a building "vacancy" at or above this while earning revenue = occupancy filed

# key -> CVM column of _resultado_contabil_financeiro_ (R$; expenses negative as filed)
RESULT_FIELDS = {
    "rent": "Receita_Aluguel_Investimento_Contabil",
    "prop_expenses": "Despesa_Manutencao_Investimento_Contabil",
    "prop_other": "Outras_Receitas_Despesas_Investimento_Contabil",
    "sale_revenue": "Receita_Venda_Investimento_Contabil",
    "sale_cost": "Custo_Investimento_Contabil",
    "fv_property": "Ajuste_Justo_Investimento_Contabil",
    "fv_securities": "Ajuste_Justo_TVM_Contabil",
    "fv_liquidity": "Ajuste_Justo_Aplicacao_Contabil",
    "inventory_result": "Resultado_Liquido_Estoque_Contabil",
    "securities_interest": "Receita_Juros_TVM_Contabil",
    "securities_sales": "Resultado_Venda_TVM_Contabil",
    "securities_result": "Resultado_Liquido_TVM_Contabil",
    "liquidity_result": "Resultado_Liquido_Recurso_Liquidez_Contabil",
    "fund_expenses": "Total_Receitas_Despesas_Contabil",
    "net_income": "Resultado_Trimestral_Liquido_Contabil",
    "net_cash": "Resultado_Trimestral_Liquido_Financeiro",
    "sale_revenue_cash": "Receita_Venda_Investimento_Financeiro",
    "sale_cost_cash": "Custo_Investimento_Financeiro",
    "dist_std": "Rendimentos_Declarados",                       # semester-to-date
    "cash_result_std": "Resultado_Financeiro_Liquido_Acumulado",  # semester-to-date
}
# key -> CVM columns of the monthly ativo_passivo (summed when several are present)
BALANCE_FIELDS = {
    "cash": ("Disponibilidades",), "gov_bonds": ("Titulos_Publicos",), "private_bonds": ("Titulos_Privados",),
    "fixed_income_funds": ("Fundos_Renda_Fixa",), "real_estate": ("Direitos_Bens_Imoveis",),
    "re_companies": ("Acoes_Sociedades_Atividades_FII", "Cotas_Sociedades_Atividades_FII"),
    "cri": ("CRI", "CRI_CRA"), "lci": ("LCI", "LCI_LCA"), "fii_units": ("FII",), "receivables": ("Valores_Receber",),
    "property_obligations": ("Obrigacoes_Aquisicao_Imoveis",),
    "securitization": ("Obrigacoes_Securitizacao_Recebiveis",),
    "advances": ("Adiantamento_Venda_Imoveis", "Adiantamento_Alugueis"),
    "income_due": ("Rendimentos_Distribuir",), "liabilities": ("Total_Passivo",),
}
COMP_FIELDS = {"assets": "Valor_Ativo", "equity": "Patrimonio_Liquido", "shares": "Cotas_Emitidas"}
RENT_CLASS = "imoveis para renda acabados"


def _plain(s: str | None) -> str:
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower().strip()


def quarter_of(ref: str | None) -> str | None:
    """'2025-06-29' -> '2025Q2' (the quarter is taken from the month: CVM has a few odd reference days)."""
    try:
        d = date.fromisoformat((ref or "").strip()[:10])
    except ValueError:
        return None
    return f"{d.year}Q{(d.month - 1) // 3 + 1}"


def quarter_end(q: str) -> str:
    y, n = int(q[:4]), int(q[-1])
    return {1: f"{y}-03-31", 2: f"{y}-06-30", 3: f"{y}-09-30", 4: f"{y}-12-31"}[n]


def prev_quarter(q: str) -> str:
    y, n = int(q[:4]), int(q[-1])
    return f"{y - 1}Q4" if n == 1 else f"{y}Q{n - 1}"


def _frac(v: float | None) -> float | None:
    """CVM percent columns are fractions; a few funds file 12.5 for 12.5 %: fold those back; > 100 is an error."""
    if v is None or v < 0 or v > 100:
        return None
    return v / 100 if v > 1.0 else v


def _rows(z: zipfile.ZipFile, block: str):
    """(Csv, member) of the block's CSV ('..._fii_<block>_YYYY.csv', exact block name: 'imovel' must not pick
    'alienacao_imovel'), or (None, None)."""
    pat = re.compile(rf"(^|/)inf_(trimestral|mensal)_fii_{block}_\d{{4}}\.csv$", re.I)
    name = next((n for n in z.namelist() if pat.search(n)), None)
    return (cvm_funds.Csv(z, name, cvm_funds.FII_ALIASES), name) if name else (None, None)


def _keep(out: dict, key: tuple, version: int) -> bool:
    """True when `version` beats what `out` holds for `key` (highest Versao wins)."""
    return key not in out or version > out[key]["_v"]


# ------------------------------------------------------------------ quarterly informe

def parse_quarterly(src) -> dict:
    """Quarterly zip (path or file object) -> {cnpj digits: {"isin", "name", "segment", "q": {"YYYYQn": {...}}}}.

    Per quarter (blank / missing values are left out of the dict: read them with .get): the RESULT_FIELDS, shares and delivery date (geral), a property summary
    (imovel: n_properties, n_rent, area, vacancy area-weighted, delinquency revenue-weighted, top_share) and a
    financial-asset summary (ativo: n_financial, cri_n, cri_value, fii_n, fii_value). Highest Versao per block."""
    funds: dict[str, dict] = {}
    with zipfile.ZipFile(src) as z:
        geral, res, props, assets = {}, {}, {}, {}
        c, _ = _rows(z, "geral")
        if c:
            with c:
                i = {k: c.col(k) for k in ("CNPJ_Fundo_Classe", "Data_Referencia", "Versao", "Codigo_ISIN", "Nome_Fundo_Classe",
                                           "Segmento_Atuacao", "Quantidade_Cotas_Emitidas", "Data_Entrega")}
                for r in c:
                    key = (cvm_funds.digits(r[i["CNPJ_Fundo_Classe"]]), quarter_of(r[i["Data_Referencia"]]))
                    v = int(cvm_funds.num(r[i["Versao"]]) or 0) if i["Versao"] is not None else 0
                    if key[0] and key[1] and _keep(geral, key, v):
                        cell = lambda k: (r[i[k]].strip() or None) if i[k] is not None else None  # noqa: E731
                        geral[key] = {"_v": v, "isin": cell("Codigo_ISIN"), "name": cell("Nome_Fundo_Classe"),
                                      "segment": cell("Segmento_Atuacao"),
                                      "shares": cvm_funds.num(cell("Quantidade_Cotas_Emitidas")),
                                      "delivered": (cell("Data_Entrega") or "")[:10] or None}
        c, name = _rows(z, "resultado_contabil_financeiro")
        if not c:
            raise SourceError(SOURCE, "arquivo de resultado ausente no informe trimestral / result file missing in the quarterly informe")
        with c:
            i_cnpj, i_ref = c.need("CNPJ_Fundo_Classe"), c.need("Data_Referencia")
            i_ver = c.col("Versao")
            idx = {k: c.col(col) for k, col in RESULT_FIELDS.items()}
            if idx["net_income"] is None:
                raise SourceError(SOURCE, f"layout mudou: coluna Resultado_Trimestral_Liquido_Contabil ausente em {name}")
            for r in c:
                key = (cvm_funds.digits(r[i_cnpj]), quarter_of(r[i_ref]))
                v = int(cvm_funds.num(r[i_ver]) or 0) if i_ver is not None else 0
                if key[0] and key[1] and _keep(res, key, v):
                    res[key] = {"_v": v, "ref": r[i_ref].strip()[:10],
                                **{k: cvm_funds.num(r[j]) if j is not None else None for k, j in idx.items()}}
        c, _ = _rows(z, "imovel")
        if c:
            with c:
                g = {k: c.col(k) for k in ("CNPJ_Fundo_Classe", "Data_Referencia", "Versao", "Classe", "Area",
                                           "Percentual_Vacancia", "Percentual_Inadimplencia", "Percentual_Receitas_FII")}
                acc: dict[tuple, dict] = {}
                for r in c:
                    key = (cvm_funds.digits(r[g["CNPJ_Fundo_Classe"]]), quarter_of(r[g["Data_Referencia"]]))
                    v = int(cvm_funds.num(r[g["Versao"]]) or 0) if g["Versao"] is not None else 0
                    if not key[0] or not key[1]:
                        continue
                    cur = acc.get(key)
                    if cur is None or v > cur["_v"]:
                        cur = acc[key] = {"_v": v, "items": []}
                    elif v < cur["_v"]:
                        continue
                    get = lambda k: cvm_funds.num(r[g[k]]) if g[k] is not None else None  # noqa: E731
                    cur["items"].append((_plain(r[g["Classe"]]) if g["Classe"] is not None else "", get("Area"),
                                         _frac(get("Percentual_Vacancia")), _frac(get("Percentual_Inadimplencia")),
                                         _frac(get("Percentual_Receitas_FII"))))
                for key, a in acc.items():
                    props[key] = {"_v": a["_v"], **property_summary(a["items"])}
        c, _ = _rows(z, "ativo")
        if c:
            with c:
                g = {k: c.col(k) for k in ("CNPJ_Fundo_Classe", "Data_Referencia", "Versao", "Tipo", "Valor")}
                acc = {}
                for r in c:
                    key = (cvm_funds.digits(r[g["CNPJ_Fundo_Classe"]]), quarter_of(r[g["Data_Referencia"]]))
                    v = int(cvm_funds.num(r[g["Versao"]]) or 0) if g["Versao"] is not None else 0
                    if not key[0] or not key[1]:
                        continue
                    cur = acc.get(key)
                    if cur is None or v > cur["_v"]:
                        cur = acc[key] = {"_v": v, "n_financial": 0, "cri_n": 0, "cri_value": None, "fii_n": 0,
                                          "fii_value": None}
                    elif v < cur["_v"]:
                        continue
                    tipo = _plain(r[g["Tipo"]]) if g["Tipo"] is not None else ""
                    val = cvm_funds.num(r[g["Valor"]]) if g["Valor"] is not None else None
                    cur["n_financial"] += 1
                    kind = "cri" if tipo.startswith("cri") else "fii" if tipo == "fii" else None
                    if kind:
                        cur[f"{kind}_n"] += 1
                        if val is not None:
                            cur[f"{kind}_value"] = (cur[f"{kind}_value"] or 0.0) + val
                assets = acc
    for key in res.keys() | geral.keys():
        cnpj, q = key
        f = funds.setdefault(cnpj, {"isin": None, "name": None, "segment": None, "q": {}})
        g = geral.get(key, {})
        for k in ("isin", "name", "segment"):
            if g.get(k):
                f[k] = g[k]  # later quarters overwrite (iteration order is arbitrary: fixed below)
        row = {**{k: None for k in RESULT_FIELDS}, "shares": g.get("shares"), "delivered": g.get("delivered")}
        row.update({k: v for k, v in res.get(key, {}).items() if k != "_v"})
        row.update({k: v for k, v in props.get(key, {}).items() if k != "_v"})
        row.update({k: v for k, v in assets.get(key, {}).items() if k != "_v"})
        f["q"][q] = {k: v for k, v in row.items() if v is not None}  # absent key = None (keeps the kv copy small)
    for cnpj, f in funds.items():  # identity from the newest quarter with a geral row
        for q in sorted(f["q"], reverse=True):
            g = geral.get((cnpj, q))
            if g:
                f.update({k: g.get(k) or f[k] for k in ("isin", "name", "segment")})
                break
    return funds


def property_summary(items: list[tuple]) -> dict:
    """[(class, area, vacancy, delinquency, revenue share)] -> property block of one quarter.

    vacancy = area-weighted over finished rental buildings with area and vacancy; delinquency = revenue-share
    weighted (simple mean when no building reports a revenue share); top_share = largest revenue share.

    Plausibility (CVM data has filing errors, seen in the 2026 files): when buildings reporting a vacancy of SUSPECT
    or more still carry over half of the revenue share, the fund filed occupancy in the vacancy column (vacancy
    -> None, quality 'vacancy_suspect'); a fund-level delinquency above 50 % is a paid share filed as delinquency
    (-> None, 'delinquency_suspect')."""
    rent = [it for it in items if it[0].startswith(RENT_CLASS)]
    va = [(a, v) for _, a, v, _, _ in rent if a and a > 0 and v is not None]
    de = [(d, s) for _, _, _, d, s in rent if d is not None]
    weighted = [(d, s) for d, s in de if s is not None and s > 0]
    shares = [it[4] for it in items if it[4] is not None]
    area = sum(it[1] for it in rent if it[1] is not None and it[1] > 0) if rent else None
    if weighted:
        delinquency = sum(d * s for d, s in weighted) / sum(s for _, s in weighted)
    else:
        delinquency = sum(d for d, _ in de) / len(de) if de else None
    vacancy = sum(a * v for a, v in va) / sum(a for a, _ in va) if va else None
    earning = [(v, s) for _, _, v, _, s in rent if v is not None and s is not None and s > 0]
    total = sum(s for _, s in earning)
    quality = []
    if total and sum(s for v, s in earning if v >= SUSPECT) / total > 0.5:
        vacancy = None
        quality.append("vacancy_suspect")
    if delinquency is not None and delinquency > 0.5:
        delinquency = None
        quality.append("delinquency_suspect")
    return {"n_properties": len(items), "n_rent": len(rent), "area": area or None, "vacancy": vacancy,
            "delinquency": delinquency, "top_share": max(shares) if shares else None, "quality": quality or None}


# ------------------------------------------------------------------ monthly informe (latest month per fund)

def parse_monthly(src) -> dict:
    """Monthly zip -> {cnpj digits: {"ref" 'YYYY-MM', "isin", "assets", "equity", "shares", BALANCE_FIELDS…}} for
    each fund's newest month (highest Versao of that month)."""
    with zipfile.ZipFile(src) as z:
        def part(name: str, cols: dict, numeric: bool) -> dict:
            out: dict = {}
            c, _ = _rows(z, name)
            if not c:
                return out
            with c:
                i_cnpj, i_ref, i_ver = c.need("CNPJ_Fundo_Classe"), c.need("Data_Referencia"), c.col("Versao")
                idx = {k: [c.col(x) for x in (v if isinstance(v, tuple) else (v,)) if c.col(x) is not None]
                       for k, v in cols.items()}
                for r in c:
                    cnpj, ref = cvm_funds.digits(r[i_cnpj]), r[i_ref].strip()[:7]
                    v = int(cvm_funds.num(r[i_ver]) or 0) if i_ver is not None else 0
                    if not cnpj or not ref:
                        continue
                    cur = out.get(cnpj)
                    if cur and (cur["ref"], cur["_v"]) >= (ref, v):
                        continue
                    row = {"ref": ref, "_v": v}
                    for k, ii in idx.items():
                        if numeric:
                            vals = [cvm_funds.num(r[j]) for j in ii]
                            vals = [x for x in vals if x is not None]
                            row[k] = sum(vals) if vals else None
                        else:
                            row[k] = next((r[j].strip() for j in ii if r[j].strip()), None)
                    out[cnpj] = row
            return out
        geral = part("geral", {"isin": "Codigo_ISIN", "name": "Nome_Fundo_Classe", "delivered": "Data_Entrega"}, False)
        comp = part("complemento", COMP_FIELDS, True)
        bal = part("ativo_passivo", BALANCE_FIELDS, True)
    out = {}
    for cnpj in comp.keys() | bal.keys():
        c, b, g = comp.get(cnpj, {}), bal.get(cnpj, {}), geral.get(cnpj, {})
        ref = max(x["ref"] for x in (c, b) if x)
        row = {"ref": ref, "isin": g.get("isin"), "name": g.get("name"),
               "delivered": (g.get("delivered") or "")[:10] or None}
        row.update({k: c.get(k) if c.get("ref") == ref else None for k in COMP_FIELDS})
        row.update({k: b.get(k) if b.get("ref") == ref else None for k in BALANCE_FIELDS})
        row["balance_filed"] = b.get("ref") == ref
        out[cnpj] = row
    return out


# ------------------------------------------------------------------ fetch + cache

def quarterly_year(year: int, force: bool = False) -> dict:
    """{"funds": parse_quarterly(...), "ingested_at", "stale", "file"} of one year (kv 24 h)."""
    name = TRIM_FILE.format(year=year)
    if config.MODE == "fixtures":
        return {"funds": parse_quarterly(io.BytesIO(fixture_quarterly_zip(year))), "ingested_at": None, "stale": False,
                "file": name, "source": fixtures.SOURCE}

    def fetch():
        path, _ = cached_file(f"{cvm_funds.BASE}/{TRIM_DIR}/{name}", cvm_funds.SOURCE, name, 0 if force else TTL)
        return parse_quarterly(path)
    data, at, stale = kvcache.cached(f"cvmtrim:v{VERSION}:q:{year}", 0 if force else TTL, fetch)
    return {"funds": data, "ingested_at": at, "stale": stale, "file": name, "source": SOURCE}


def monthly_year(year: int, force: bool = False) -> dict:
    name = cvm_funds.FILES["fii"].format(key=year)
    if config.MODE == "fixtures":
        return {"funds": parse_monthly(io.BytesIO(fixture_monthly_zip(year))), "ingested_at": None, "stale": False,
                "file": name, "source": fixtures.SOURCE}

    def fetch():
        path, _ = cvm_funds.open_zip("fii", str(year), 0 if force else TTL)
        return parse_monthly(path)
    data, at, stale = kvcache.cached(f"cvmtrim:v{VERSION}:m:{year}", 0 if force else TTL, fetch)
    return {"funds": data, "ingested_at": at, "stale": stale, "file": name, "source": SOURCE}


def _years(today: date | None) -> list[int]:
    y = (today or date.today()).year
    return [y - 1, y]


def quarterly(force: bool = False, today: date | None = None) -> dict:
    """Two years merged ({cnpj: {..., "q": {...}}}) + provenance; a year that fails is listed in errors.

    Two years always cover the 4 quarters of a TTM window plus the quarter before it (needed to undo the
    semester-to-date distributions). The current year's file may not exist yet in January."""
    merged: dict[str, dict] = {}
    meta, errors = [], []
    for y in _years(today):
        try:
            r = quarterly_year(y, force)
        except (SourceError, zipfile.BadZipFile, OSError) as e:
            errors.append(f"{TRIM_FILE.format(year=y)}: {e}")
            continue
        meta.append({k: r[k] for k in ("file", "ingested_at", "stale", "source")})
        for cnpj, f in r["funds"].items():
            m = merged.setdefault(cnpj, {"isin": None, "name": None, "segment": None, "q": {}})
            m["q"].update(f["q"])
            for k in ("isin", "name", "segment"):
                m[k] = f.get(k) or m[k]
    if not meta:
        raise SourceError(SOURCE, "; ".join(errors) or "informe trimestral indisponível / quarterly informe unavailable")
    return {"funds": merged, "files": meta, "errors": errors}


def monthly(force: bool = False, today: date | None = None) -> dict:
    """Each fund's newest monthly balance across the last two yearly files (the newer month wins)."""
    merged: dict[str, dict] = {}
    meta, errors = [], []
    for y in _years(today):
        try:
            r = monthly_year(y, force)
        except (SourceError, zipfile.BadZipFile, OSError) as e:
            errors.append(f"{cvm_funds.FILES['fii'].format(key=y)}: {e}")
            continue
        meta.append({k: r[k] for k in ("file", "ingested_at", "stale", "source")})
        for cnpj, row in r["funds"].items():
            if cnpj not in merged or row["ref"] >= merged[cnpj]["ref"]:
                merged[cnpj] = row
    if not meta:
        raise SourceError(SOURCE, "; ".join(errors) or "informe mensal indisponível / monthly informe unavailable")
    return {"funds": merged, "files": meta, "errors": errors}


# ------------------------------------------------------------------ fixtures (FICTIONAL funds = brapi_fii._FIX)

# symbol -> (cnpj digits, quarterly rent R$ mn, fund kind) ; DEMP11 is a paper fund, DEMC11 files no result
_FX = {"DEMO11": ("90000000000101", 26.0, "brick"), "DEMA11": ("90000000000202", 30.0, "brick"),
       "DEMB11": ("90000000000303", 23.0, "brick"), "DEMC11": ("90000000000404", None, "brick"),
       "DEMP11": ("90000000000505", 0.0, "paper"), "DEMS11": ("90000000000606", 18.0, "brick")}
_FX_SHARES = 10_000_000


def _fx_isin(sym: str) -> str:
    return f"BR{sym[:4]}CTF00{list(_FX).index(sym)}"


def _fx_quarters(year: int) -> list[str]:
    today = date.today()
    last = f"{today.year}Q{(today.month - 1) // 3}" if today.month > 3 else f"{today.year - 1}Q4"
    return [q for q in (f"{year}Q{n}" for n in range(1, 5)) if q <= last]


def _zip(files: dict[str, list[str]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, lines in files.items():
            z.writestr(name, ("\n".join(lines) + "\n").encode("latin-1"))
    return buf.getvalue()


def fixture_quarterly_zip(year: int) -> bytes:
    """Deterministic quarterly informe for the fixture funds. DEMO11 revalues its buildings in Q4 (+R$ 30 mn) and
    sells one in Q2 (gain R$ 4 mn), so FFO differs from net income; distributions are filed semester-to-date."""
    from .brapi_fii import _FIX
    navs = {r[0]: r[5] for r in _FIX}
    rates = {r[0]: r[7] for r in _FIX}
    cols = list(RESULT_FIELDS.values())
    geral = ["Tipo_Fundo_Classe;CNPJ_Fundo_Classe;Data_Referencia;Versao;Data_Entrega;Nome_Fundo_Classe;Codigo_ISIN;"
             "Quantidade_Cotas_Emitidas;Segmento_Atuacao"]
    res = ["CNPJ_Fundo_Classe;Data_Referencia;Versao;" + ";".join(cols)]
    imovel = ["CNPJ_Fundo_Classe;Data_Referencia;Versao;Classe;Nome_Imovel;Area;Percentual_Vacancia;"
              "Percentual_Inadimplencia;Percentual_Receitas_FII"]
    ativo = ["CNPJ_Fundo_Classe;Data_Referencia;Versao;Tipo;Emissor;Nome_Ativo;Valor"]
    for sym, (cnpj, rent, kind) in _FX.items():
        cn = cvm_funds.fmt_cnpj(cnpj)
        sem = 0.0
        for q in _fx_quarters(year):
            ref, n = quarter_end(q), int(q[-1])
            geral.append(f"Fundo;{cn};{ref};1;{ref[:8]}28;{sym} FII (fictício);{_fx_isin(sym)};{_FX_SHARES};"
                         f"{'Títulos e Val. Mob.' if kind == 'paper' else 'Logística'}")
            if rent is None:
                continue
            m = 1e6
            dist_q = 3 * (rates[sym] or 0) * _FX_SHARES
            sem = dist_q if n in (1, 3) else sem + dist_q
            interest = (4.5 if kind == "paper" else 0.4) * m
            fv = 30 * m if (sym == "DEMO11" and n == 4) else 0.0
            sale_rev, sale_cost = (24 * m, -20 * m) if (sym == "DEMO11" and n == 2) else (0.0, 0.0)
            expenses = -0.9 * m
            prop_exp = -0.05 * rent * m
            net = rent * m + prop_exp + sale_rev + sale_cost + fv + interest + expenses
            cash = rent * m * 0.97 + prop_exp + sale_rev + sale_cost + interest + expenses
            vals = {"rent": rent * m, "prop_expenses": prop_exp, "prop_other": 0.0, "sale_revenue": sale_rev,
                    "sale_cost": sale_cost, "fv_property": fv, "fv_securities": None, "fv_liquidity": None,
                    "inventory_result": None, "securities_interest": interest, "securities_sales": None,
                    "securities_result": interest, "liquidity_result": None, "fund_expenses": expenses,
                    "net_income": net, "net_cash": cash, "sale_revenue_cash": sale_rev, "sale_cost_cash": sale_cost,
                    "dist_std": sem, "cash_result_std": None}
            res.append(f"{cn};{ref};1;" + ";".join("" if vals[k] is None else f"{vals[k]:.2f}" for k in RESULT_FIELDS))
            if kind == "brick":
                for j, (area, vac, inad, share) in enumerate(((52_000, 0.0, 0.0, 0.42), (38_000, 0.12, 0.02, 0.31),
                                                              (25_000, 0.0, 0.0, 0.27))):
                    imovel.append(f"{cn};{ref};1;Imóveis para renda acabados;Imóvel {j} (fictício);{area};{vac};{inad};{share}")
                ativo.append(f"{cn};{ref};1;FII;Gestora Exemplo (fictícia);DEMP11;{0.04 * navs[sym] * _FX_SHARES:.2f}")
            else:
                for j in range(6):
                    ativo.append(f"{cn};{ref};1;CRI/CRA;Securitizadora Exemplo (fictícia);CRI_{j};{15e6 + j * 1e6:.2f}")
            # a superseded version that must be ignored
            res.append(f"{cn};{ref};0;" + ";".join("1" for _ in RESULT_FIELDS))
    return _zip({f"inf_trimestral_fii_geral_{year}.csv": geral,
                 f"inf_trimestral_fii_resultado_contabil_financeiro_{year}.csv": res,
                 f"inf_trimestral_fii_imovel_{year}.csv": imovel, f"inf_trimestral_fii_ativo_{year}.csv": ativo})


def fixture_monthly_zip(year: int) -> bytes:
    """Deterministic monthly informe (newest month only) for the fixture funds, with debt on DEMO11 and DEMS11."""
    from .brapi_fii import _FIX
    navs = {r[0]: r[5] for r in _FIX}
    today = date.today()
    month = 12 if year < today.year else max(1, today.month - 1)
    ref = f"{year}-{month:02d}-01"
    geral = ["CNPJ_Fundo_Classe;Data_Referencia;Versao;Codigo_ISIN;Nome_Fundo_Classe;Data_Entrega"]
    comp = ["CNPJ_Fundo_Classe;Data_Referencia;Versao;" + ";".join(COMP_FIELDS.values())]
    bal_cols = [c for cols in BALANCE_FIELDS.values() for c in cols]
    bal = ["CNPJ_Fundo_Classe;Data_Referencia;Versao;" + ";".join(bal_cols)]
    for sym, (cnpj, rent, kind) in _FX.items():
        cn = cvm_funds.fmt_cnpj(cnpj)
        eq = navs[sym] * _FX_SHARES
        debt = {"DEMO11": 0.10, "DEMS11": 0.25}.get(sym, 0.0) * eq
        geral.append(f"{cn};{ref};1;{_fx_isin(sym)};{sym} FII (fictício);{ref[:8]}15")
        assets = eq + debt + 0.01 * eq
        comp.append(f"{cn};{ref};1;{assets:.2f};{eq:.2f};{_FX_SHARES}")
        row = dict.fromkeys(bal_cols, "")
        row["Disponibilidades"] = f"{0.02 * eq:.2f}"
        row["Fundos_Renda_Fixa"] = f"{0.03 * eq:.2f}"
        if kind == "paper":
            row["CRI"] = f"{0.92 * eq:.2f}"
        else:
            row["Direitos_Bens_Imoveis"] = f"{(0.91 * eq + debt):.2f}"
            row["FII"] = f"{0.04 * eq:.2f}"
        if debt:
            row["Obrigacoes_Aquisicao_Imoveis"] = f"{0.6 * debt:.2f}"
            row["Obrigacoes_Securitizacao_Recebiveis"] = f"{0.4 * debt:.2f}"
        row["Rendimentos_Distribuir"] = f"{0.008 * eq:.2f}"
        row["Total_Passivo"] = f"{debt + 0.01 * eq:.2f}"
        bal.append(f"{cn};{ref};1;" + ";".join(row[c] for c in bal_cols))
    return _zip({f"inf_mensal_fii_geral_{year}.csv": geral, f"inf_mensal_fii_complemento_{year}.csv": comp,
                 f"inf_mensal_fii_ativo_passivo_{year}.csv": bal})
