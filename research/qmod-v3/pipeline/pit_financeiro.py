# ================================================================== resultado financeiro e juros pagos (rc6, J5 c/d)
# Acessor PIT de base/financeiro.sqlite (pipeline/cvm_financeiro.py). Este bloco é anexado ao fim de pit.py sem mudar
# o resto (pipeline/pit_financeiro.patch); até lá, qmodv3/sinais.py o usa por este módulo (instala(PIT)).
import json as _json_fin
import os as _os_fin
import sqlite3 as _sqlite3_fin

try:                                         # anexado a pit.py, iso já existe; como módulo separado, vem de pit
    iso  # noqa: B018
except NameError:
    from pit import iso  # noqa: E402

FIN_ITENS = ("rf", "rec_fin", "desp_fin", "fx", "jp")


def _fin_linhas(self, cd):
    """Linhas acumuladas de financeiro.sqlite da empresa: (doc, dt_refer, versao, basis, ordem) -> linha."""
    c = self._cache["financeiro"]
    if cd not in c:
        if not hasattr(self, "db_fin"):
            path = _os_fin.path.join(self.base, "financeiro.sqlite")
            self.db_fin = _sqlite3_fin.connect("file:%s?mode=ro" % path, uri=True, check_same_thread=False) \
                if _os_fin.path.exists(path) else None
        out = {}
        if self.db_fin is not None:
            cur = self.db_fin.execute("SELECT * FROM documento WHERE cd_cvm=? AND tipo_periodo='acumulado'", (cd,))
            cols = [x[0] for x in cur.description]
            for r in cur:
                d = dict(zip(cols, r))
                out[(d["doc"], d["dt_refer"], d["versao"], d["basis"], d["ordem"])] = d
        c[cd] = out
    return c[cd]


def _fin_partes(txt):
    """'YTD:ITR 2019-03-31 v1 receb 2019-04-24' | 'FY:DFP … base ind' | 'YTD-1 comparativo:ITR …' ->
    (sinal, doc, dt_refer, versao, dt_receb, ordem, base forçada)."""
    out = []
    for p in _json_fin.loads(txt):
        tag, resto = p.split(":", 1)
        w = resto.split()
        doc, dref, ver, receb = w[0], w[1], int(w[2][1:]), w[4]
        base = "ind" if "base ind" in resto else None
        sinal = -1 if tag.startswith("YTD-1") else 1
        out.append((sinal, doc, dref, ver, receb, "pen" if "comparativo" in tag else "ult", base))
    return out


def financeiro_ttm(self, cd, t, item, ancora="ebit", permite_comparativo=True):
    """Últimos 12 meses de um item de financeiro.sqlite (rf, rec_fin, desp_fin, fx, jp) com exatamente as regras de
    ttm(): o mesmo período, documento, base e método do TTM do item `ancora` (padrão: o EBIT do J5), e as mesmas
    partes (DFP; ou acumulado do ITR + exercício anterior − acumulado do ano anterior, este pela coluna comparativa do
    próprio ITR no método itr_comparativo; a parte FY na base individual quando a de ttm() a lê assim). Disponível
    só com dt_disp < t (todas as partes com dt_receb < t).
    Devolve None (sem TTM) ou {"valor", "dt_refer", "doc", "metodo", "basis", "partes": [{doc, dt_refer, versao,
    dt_receb, ordem, basis, valor, n_jp, n_sub, misto}], "flags"}; "valor" é None se faltar o item em alguma parte."""
    if item not in FIN_ITENS:
        raise ValueError(item)
    t = iso(t)
    tt = self.ttm(cd, t, permite_comparativo=permite_comparativo)
    if not tt:
        return None
    met = tt["_metodo"].get(ancora)
    if met is None:
        return None
    row = next((r for r in self._ttm_cd(cd) if r["dt_refer"] == tt["_dt_refer"] and r["doc"] == tt["_doc"]
                and r["item"] == ancora and r["metodo"] == met and r["dt_disp"] < t
                and (r.get("basis") in (tt["_basis"], None))), None)
    if row is None or not row.get("partes"):
        return None
    linhas = self._fin_linhas(cd)
    partes, flags, val = [], [], 0.0
    for sinal, doc, dref, ver, receb, ordem, base in _fin_partes(row["partes"]):
        b = base or row.get("basis") or tt["_basis"]
        x = linhas.get((doc, dref, ver, b, ordem))
        if receb >= t:
            raise AssertionError("parte do TTM recebida em t ou depois: %s %s %s" % (cd, doc, dref))
        v = None if x is None else x.get(item)
        partes.append({"doc": doc, "dt_refer": dref, "versao": ver, "dt_receb": receb, "ordem": ordem, "basis": b,
                       "valor": v, "n_jp": None if x is None else x.get("n_jp"),
                       "n_sub": None if x is None else x.get("n_sub"), "misto": None if x is None else x.get("misto"),
                       "tem_dfc": None if x is None else x.get("tem_dfc")})
        if x is None:
            flags.append("parte_sem_financeiro")
        if val is not None:
            val = None if v is None else val + sinal * v
    if met == "itr_comparativo":
        flags.append("itr_comparativo")
    return {"valor": val, "dt_refer": tt["_dt_refer"], "doc": tt["_doc"], "metodo": met, "basis": tt["_basis"],
            "partes": partes, "flags": flags}


def instala(cls):
    """Liga o acessor à classe PIT (equivale ao bloco anexado a pit.py)."""
    if not hasattr(cls, "financeiro_ttm"):
        cls._fin_linhas = _fin_linhas
        cls.financeiro_ttm = financeiro_ttm
    return cls


try:                                         # anexado a pit.py: liga o acessor à classe definida acima
    instala(PIT)  # noqa: F821
except NameError:
    pass
