"""Proventos em dinheiro: brapi (documentado por ação) + concordância com o COTAHIST, estimativa agregada para os
papéis sem documento por ação e validação dessa estimativa no subconjunto coberto pela brapi.

Semântica do cache brapi do terminal (conferida nos dados):
- `ex_date` e `share_events[].date` = lastDatePrior (última data-com). A data-ex é o pregão seguinte.
- `rate` = rate_declared / share_factor (reexpresso pelo terminal em ações atuais); `rate_declared` é o valor que
  veio da brapi, que JÁ vem reexpresso pela própria brapi pelo fator de ajuste dela (A). Valor na base da data-ex:
  rate_declared x A, com A = fechamento cru COTAHIST / fechamento ajustado brapi na data-com.
"""
import collections
import datetime
import math

from eventos_base import CADASTRO, FUNDAMENTOS, ro, flag_tokens, em_janela, mediana, tipo_isin

CAIXA_LABEL = {"JCP": "jcp", "DIVIDENDO": "div", "RENDIMENTO": "div", "REST CAP DIN": "div"}


def _d(s):
    return datetime.date.fromisoformat(s[:10])


def _soma(d, n):
    return (_d(d) + datetime.timedelta(days=n)).isoformat()


def flag_compat_caixa(flag):
    return bool(flag_tokens(flag) & {"D", "J", "R", "X"})


def fator_A(P, B, tk, isin, dcom):
    """Fator de ajuste da própria brapi na data-com: fechamento cru / fechamento ajustado (mesmo pregão)."""
    bars = B[tk]["bars"]
    px, dd = P.fech_ate(isin, dcom, max_sess=5)
    if px is None or dd not in bars or not bars[dd]:
        return None
    return px / bars[dd]


def build_caixa_brapi(P, B, papel, qtd_rows):
    sem = {(r["isin"], r["ex"]) for r in qtd_rows if r["kind"] == "split_unknown" and r["usar"]}
    rows, stats, vistos = [], collections.Counter(), set()
    lag = []
    for tk, d in B.items():
        for x in d["dividends"]:
            lab = x.get("label")
            if lab not in CAIXA_LABEL or not x.get("ex_date"):
                stats["rotulo_ignorado"] += 1
                continue
            isin = x.get("isin") or P.isin_do_ticker(tk, x["ex_date"])
            dcom = x["ex_date"]
            if dcom < "2008-01-02" or dcom > "2026-10-29":
                stats["fora_do_periodo"] += 1
                continue
            if not isin or isin not in papel:
                stats["isin_fora_do_papel"] += 1
                continue
            p = papel[isin]
            E = P.cal.prox_apos(dcom)
            if E < p["primeiro"]:
                stats["antes_do_isin"] += 1
                continue
            rd = x.get("rate_declared", x["rate"])
            sf = x.get("share_factor", 1.0)
            key = (isin, dcom, x.get("pay_date"), round(rd, 9), lab)
            if key in vistos:
                stats["duplicado"] += 1
                continue
            vistos.add(key)
            A = fator_A(P, B, tk, isin, dcom)
            if A is not None:
                val, adj = rd * A, "rate_declared*A"
                if abs(math.log(A / sf)) > 0.05 if sf else False:
                    stats["A_difere_share_factor"] += 1
            else:
                val, adj = rd * sf, "rate_declared*share_factor"
                stats["sem_A_usa_share_factor"] += 1
            c = P.dm_para(isin, E, max_sess=600)
            row = {"isin": isin, "ticker": P.ticker_em(isin, E), "kind": CAIXA_LABEL[lab], "ex": E,
                   "pay": x.get("pay_date") or None, "value": val, "factor": None, "ratio": None, "to_isin": None,
                   "to_ticker": None, "status": None, "c1": 1, "c2": 0, "c3": 0, "c4": 1, "c5": None,
                   "fontes": "brapi:%s %s data-com %s" % (tk, lab, dcom), "nota": "", "deslocado": 0, "usar": 1,
                   "r_preco": None, "flag": None, "rate_brapi": x["rate"], "adj": A, "label": lab,
                   "chave": "cx|brapi|%s|%s|%s|%.9g|%s" % key, "aprovado": x.get("approved") or None}
            px, _ = P.fech_ate(isin, dcom, max_sess=10)
            if px and val / px > 0.5:
                row["c4"] = 0
                row["nota"] += "valor implausível (%.0f%% do preço); " % (100 * val / px)
            if lab != "DIVIDENDO" and lab != "JCP":
                row["nota"] += "rótulo %s; " % lab
            if c is not None:
                row["ex"] = c["data"]
                row["deslocado"] = int(c["data"] != E)
                row["c3"] = 1
                row["c2"] = int(flag_compat_caixa(c["flag"]))
                row["flag"] = c["flag"]
                row["r_preco"] = c["r"]
                if row["deslocado"]:
                    row["nota"] += "sem negócio na data-ex documentada %s: primeiro pregão seguinte; " % E
            else:
                row["nota"] += "sem mudança de DISMES depois da data-com documentada; "
            # rc6: a data de pagamento só vale se for documentada e não anterior à data-ex documentada (E = pregão
            # seguinte à data-com). pay_date <= data-com (ou num dia sem pregão antes de E) é erro do dado: tratada como
            # ausente. A data final (documentada ou data-limite) é fixada em eventos.momento_pagamento.
            row["ex_doc"], row["data_com"] = E, dcom
            if not row["pay"]:
                row["pay_doc"], row["pay_presumido"] = None, _soma(row["ex"], 30)
                row["nota"] += "sem data de pagamento na brapi (antes: ex + 30 dias); "
            else:
                lag.append((_d(row["pay"]) - _d(row["ex"])).days)
                if row["pay"] >= E:
                    row["pay_doc"], row["pay_presumido"] = row["pay"], None
                else:
                    row["pay_doc"], row["pay_presumido"] = None, row["pay"]
                    row["pay_invalido"] = "pay_date_igual_data_com" if row["pay"] == dcom else \
                        ("pay_date_antes_data_com" if row["pay"] < dcom else "pay_date_dia_sem_pregao_antes_da_ex")
                    row["nota"] += "pay_date da brapi %s anterior à data-ex documentada %s: não usada; " % (row["pay"], E)
            simult = (isin, row["ex"]) in sem
            if row["c1"] and row["c2"] and row["c3"] and row["c4"] and not simult:
                row["status"] = "comprovado"
            else:
                row["status"] = "estimado"
                if simult:
                    row["nota"] += "evento de quantidade não documentado na mesma data; "
            row["nota"] = row["nota"].strip("; ")
            row["c2_estrito"] = int(("J" in flag_tokens(row["flag"])) if lab == "JCP" else
                                    ("D" in flag_tokens(row["flag"]) or "R" in flag_tokens(row["flag"])))
            rows.append(row)
    stats["lag_mediano_dias"] = mediana([x for x in lag if 0 <= x <= 400]) or 0
    return rows, stats


# ------------------------------------------------------------------ estimativa agregada
RECONC = (0.67, 1.5)          # seção 3.4: variação de N entre leituras sem evento registrado
PRI_CAPITAL = {"Capital Integralizado": 3, "Capital Subscrito": 2, "Capital Emitido": 1}


def carrega_totais(fatores=None, diag=None):
    """Totais documentados e leituras de ações em circulação (rc6).

    DFC: dividendos/JCP pagos no exercício (caixa), com o período (dt_ini, dt_fim) do próprio DFP.
    FRE (rc6): por (empresa, exercício), só as linhas da versão MAIS RECENTE do FRE que traz o exercício (antes as
    versões se misturavam: a mesma linha aparecia de novo com outra data de pagamento e era contada duas vezes);
    linhas com a mesma (classe, tipo, data de pagamento) na versão são SOMADAS (antes uma sobrescrevia a outra).
    Exercício cujo total do FRE é ~1000x o DFC pago no ano ou no seguinte (escala incompatível) fica de fora.
    Capital (rc6): ver leituras_acoes. Devolve (dfc, fre, capl, acoes)."""
    diag = diag if diag is not None else {}
    fu = ro(FUNDAMENTOS)
    dfc = {}
    for cd, dt, v, ini, fim in fu.execute(
            "SELECT i.cd_cvm, i.dt_refer, i.valor, i.dt_ini, i.dt_fim FROM item i WHERE i.doc='DFP' "
            "AND i.item='dividendos_pagos' AND i.tipo_periodo='acumulado'"):
        if v is not None:
            dfc[(cd, dt[:4])] = (-v, ini or dt[:4] + "-01-01", fim or dt)
    acoes = collections.defaultdict(list)
    for cd, dt, on, pn, tot, ton, tpn, tt, esc in fu.execute(
            "SELECT cd_cvm, dt_refer, qt_on, qt_pn, qt_total, tes_on, tes_pn, tes_total, escala_suspeita FROM acoes"):
        acoes[cd].append((dt, on or 0, pn or 0, tot or 0, ton or 0, tpn or 0, esc))
    fu.close()
    cad = ro(CADASTRO)
    linhas = list(cad.execute(
        "SELECT cd_cvm, dt_fim_exercicio, dt_refer, versao, dt_receb, especie_acao, classe_norm, tipo_norm, montante, "
        "dt_pagamento, disponivel_em FROM fre_dividendos WHERE montante > 0"))
    ver = {}
    for cd, fim, dr, v, rec, *_ in linhas:
        k, x = (cd, fim), (dr or "", v or 0, rec or "")
        if k not in ver or x > ver[k]:
            ver[k] = x
    fre = collections.defaultdict(dict)
    tot_ex = collections.defaultdict(float)
    st = collections.Counter()
    for cd, fim, dr, v, rec, esp, cn, tp, mont, pag, disp in linhas:
        if ver[(cd, fim)] != (dr or "", v or 0, rec or ""):
            st["fre_linha_versao_antiga"] += 1
            continue
        cls = cn or ("ON" if (esp or "").startswith("Ord") else "PN" if esp else None)
        if cls is None:
            st["fre_linha_sem_classe"] += 1
            continue
        tot_ex[(cd, fim)] += mont
        if not pag:
            st["fre_linha_sem_pagamento"] += 1
        k = (cd, fim, cls, tp, pag)
        if k in fre[cd]:
            st["fre_linha_somada_mesma_chave"] += 1
            fre[cd][k] = (fre[cd][k][0] + mont, max(fre[cd][k][1], disp or ""))
        else:
            fre[cd][k] = (mont, disp or "")
    # mesma (exercício, tipo, data de pagamento) com montante idêntico em ON e numa classe PN: o total repetido em cada
    # linha (marcado; em estima_agregado, se N_on/N_pn sair de [0,9; 1,1], divide pelo total de ações)
    grp = collections.defaultdict(list)
    for cd, m in fre.items():
        for k, v in m.items():
            grp[(cd, k[1], k[3], k[4])].append((k, v[0]))
    for g, lst in grp.items():
        on = [m for k, m in lst if k[2] == "ON"]
        for k, m in lst:
            if k[2] != "ON" and any(abs(m - x) <= 1e-6 * max(m, x) for x in on):
                for k2, m2 in lst:
                    if abs(m2 - m) <= 1e-6 * max(m, m2):
                        fre[g[0]][k2] = fre[g[0]][k2][:2] + (True,)
                st["fre_total_repetido_nas_classes"] += 1
    for (cd, fim), T in tot_ex.items():
        Y = fim[:4]
        d0, d1 = dfc.get((cd, Y), (0.0,))[0], dfc.get((cd, str(int(Y) + 1)), (0.0,))[0]
        ref = max(d0, d1)
        if ref > 0 and (T / ref > 300 or T / (d0 + d1) < 1 / 300.0):
            st["fre_exercicio_escala_incompativel_dfc"] += 1
            for k in [k for k in fre[cd] if k[1] == fim]:
                del fre[cd][k]
    capl = leituras_acoes(cad, acoes, fatores or {}, st)
    cad.close()
    for k, v in st.items():
        diag["agregado_" + k] = v
    return dfc, fre, capl, acoes


def _fator(fat, cd, cls, a, b):
    """Produto dos fatores de desdobramento/grupamento da classe com data-ex em (a, b] (a < b) ou o inverso de
    (b, a] (b < a)."""
    f = 1.0
    if a == b:
        return f
    lo, hi, inv = (a, b, False) if a < b else (b, a, True)
    for ex, x in fat.get(cd, {}).get(cls, ()):
        if lo < ex <= hi:
            f *= x
    return 1.0 / f if inv else f


def _ajusta(fat, cd, x, d):
    return x["on"] * _fator(fat, cd, "ON", x["ref"], d), x["pn"] * _fator(fat, cd, "PN", x["ref"], d)


def leituras_acoes(cad, acoes, fat, st):
    """Leituras de ações emitidas por empresa (rc6), reconciliadas como na seção 3.4.

    Fontes: FRE (capital por data de aprovação: só o tipo de maior prioridade que a empresa informa, Integralizado >
    Subscrito > Emitido, e para cada data de aprovação a versão MAIS RECENTE do FRE; antes valia a primeira linha lida,
    que podia ser a de um aumento de capital isolado: QGEP/Enauta 10,4 mi em vez de 265,8 mi) e composição do capital
    (DFP/ITR 2020+, sem as linhas de escala suspeita). Composição ~1000x abaixo/acima do FRE: corrigida para a escala
    do FRE. Sequência: cada leitura é comparada com a última aceita levada à sua data pelos desdobramentos e grupamentos
    registrados (fatores); fora de [0,67; 1,5] ela só é aceita se já contiver um desdobramento com data-ex nos 180 dias
    seguintes (capital aprovado antes da data-ex) ou se a leitura seguinte confirmar a nova base; senão é descartada."""
    rows = collections.defaultdict(dict)
    tipo_max = collections.defaultdict(int)
    for cd, dr, v, da, on, pn, tot, tipo in cad.execute(
            "SELECT cd_cvm, dt_refer, versao, dt_aprovacao, qtd_on, qtd_pn, qtd_total, tipo_capital FROM fre_capital_total "
            "WHERE qtd_total > 0 AND dt_aprovacao IS NOT NULL AND dt_aprovacao BETWEEN '1990-01-01' AND '2026-12-31'"):
        pri = PRI_CAPITAL.get(tipo, 0)
        if pri == 0:
            continue
        tipo_max[cd] = max(tipo_max[cd], pri)
        k = (da, pri)
        x = (dr or "", v or 0)
        if k not in rows[cd] or x > rows[cd][k][0]:
            on, pn = on or 0.0, pn or 0.0
            if on + pn <= 0:
                on, pn = tot, 0.0
            rows[cd][k] = (x, on, pn)
    out = {}
    for cd in set(rows) | set(acoes):
        fre_l = [{"ref": da, "on": on, "pn": pn, "fonte": "fre"} for (da, pri), (_, on, pn) in rows.get(cd, {}).items()
                 if pri == tipo_max[cd]]
        comp = [{"ref": a[0], "on": float(a[1]), "pn": float(a[2]), "fonte": "comp"} for a in acoes.get(cd, [])
                if not a[6] and a[1] + a[2] > 0]
        if fre_l and comp:
            for c in comp:                 # escala da composição pela leitura do FRE anterior mais próxima (ou a seguinte)
                antes = [x for x in fre_l if x["ref"] <= c["ref"]]
                f = max(antes, key=lambda x: x["ref"]) if antes else min(fre_l, key=lambda x: x["ref"])
                nf = sum(_ajusta(fat, cd, f, c["ref"]))
                r = (c["on"] + c["pn"]) / nf if nf > 0 else None
                for k in (1000.0, 0.001):
                    if r and abs(math.log10(r * k)) < 0.5:
                        c["on"], c["pn"] = c["on"] * k, c["pn"] * k
                        c["escala"] = k
                        st["composicao_escala_corrigida"] += 1
                        break
        lst = sorted(fre_l + comp, key=lambda x: (x["ref"], x["fonte"] == "comp"))
        acc = []
        for i, x in enumerate(lst):
            if not acc:
                acc.append(x)
                continue
            a = acc[-1]
            esperado = sum(_ajusta(fat, cd, a, x["ref"]))
            ok = False
            for k in (1.0, 1000.0, 0.001):         # composição informada em milhares (ou o inverso) nesta leitura
                r = k * (x["on"] + x["pn"]) / esperado if esperado > 0 else None
                if r is not None and RECONC[0] <= r <= RECONC[1]:
                    if k != 1.0:
                        x = dict(x, on=x["on"] * k, pn=x["pn"] * k, escala=k)
                        st["leitura_escala_corrigida_na_sequencia"] += 1
                    acc.append(x)
                    ok = True
                    break
            if ok:
                continue
            # capital aprovado já com um desdobramento cuja data-ex vem depois (até 180 dias)
            lim = _soma(x["ref"], 180)
            pend = sorted({ex for c in ("ON", "PN") for ex, _ in fat.get(cd, {}).get(c, ()) if x["ref"] < ex <= lim})
            for ex in pend:
                esp2 = sum(_ajusta(fat, cd, a, ex))
                if esp2 > 0 and RECONC[0] <= (x["on"] + x["pn"]) / esp2 <= RECONC[1]:
                    acc.append(dict(x, ref=ex, nota="capital já com o evento de %s" % ex))
                    st["leitura_ja_com_desdobramento"] += 1
                    ok = True
                    break
            if ok:
                continue
            # nova base: a leitura seguinte confirma (salvo salto de ~1000x, que é escala, não evento)
            r = (x["on"] + x["pn"]) / esperado if esperado > 0 else None
            nxt = lst[i + 1] if i + 1 < len(lst) else None
            escala = r is not None and r > 0 and min(abs(abs(math.log10(r)) - 3), 9) < 0.5
            if nxt is not None and not escala:
                e3 = sum(_ajusta(fat, cd, x, nxt["ref"]))
                if e3 > 0 and RECONC[0] <= (nxt["on"] + nxt["pn"]) / e3 <= RECONC[1]:
                    acc.append(dict(x, nota="nova base confirmada pela leitura seguinte"))
                    st["leitura_nova_base"] += 1
                    continue
            st["leitura_descartada"] += 1
        out[cd] = acc
    return out


def acoes_em(capl, acoes, cd, d, fatores=None):
    """(N_on, N_pn) em circulação na data d (rc6): a última leitura reconciliada com referência até d (ou, sem ela, a
    primeira depois de d), levada a d pelos desdobramentos/grupamentos registrados entre a referência e d, menos a
    fração em tesouraria da composição do capital mais recente até d (2020+; razão sem escala). None sem leitura."""
    lst = capl.get(cd)
    if not lst:
        return None
    best = None
    for x in lst:
        if x["ref"] <= d:
            best = x
    if best is None:
        best = lst[0]
    on, pn = _ajusta(fatores or {}, cd, best, d)
    ac = [x for x in acoes.get(cd, []) if x[0] <= d and not x[6]]
    if ac:
        a = max(ac)
        fon = a[4] / a[1] if a[1] else 0.0
        fpn = a[5] / a[2] if a[2] else 0.0
        if 0 <= fon < 0.5:
            on *= 1 - fon
        if 0 <= fpn < 0.5:
            pn *= 1 - fpn
    return on, pn


def fatores_qtd(papel, qtd_rows):
    """{cd: {'ON'|'PN': [(data-ex, fator)]}} dos desdobramentos/grupamentos com razão (split usado no simulador)."""
    out = collections.defaultdict(lambda: collections.defaultdict(set))
    for r in qtd_rows:
        if r["kind"] != "split" or not r.get("factor") or not r.get("usar") or not r.get("ex"):
            continue
        p = papel.get(r["isin"])
        if not p or p["cd_cvm"] is None or p["classe"] == "UNT":
            continue
        cls = "ON" if p["classe"] == "ON" else "PN" if (p["classe"] or "").startswith("PN") else None
        if cls:
            out[p["cd_cvm"]][cls].add((r["ex"], round(r["factor"], 9)))
    return {cd: {c: sorted(v) for c, v in m.items()} for cd, m in out.items()}


def marcadores_caixa(P, papel):
    """Mudanças de DISMES com marcador de provento em dinheiro (ED, EJ, EDJ, ER, EX...) por ISIN do papel."""
    m = collections.defaultdict(list)
    for isin in papel:
        for c in P.dm.get(isin, []):
            if flag_compat_caixa(c["flag"]):
                m[isin].append(c)
    return m


def estima_agregado(P, papel, metodo, lag, dfc, fre, capl, acoes, marc, anos=None, fatores=None):
    """Valor por ação estimado em cada marcador do COTAHIST.

    metodo 'dfc': caixa pago no período do DFP do ano Y ([dt_ini, dt_fim], normalmente o ano civil; rc6: o período do
    próprio DFP, não o ano civil, para exercícios não civis) / ações em circulação, repartido igualmente entre os
    marcadores do ISIN no período (deslocado por lag = defasagem típica data-ex -> pagamento, só no diagnóstico).
    Mesmo valor por ação para ON e PN; unit = (ON + PN da composição) x valor por ação. Data-limite do caixa: último
    pregão até dt_fim (o DFC registra caixa pago no período).
    metodo 'fre': cada linha do FRE (exercício, classe, data de pagamento) / ações da classe, lançada no último
    marcador do ISIN até 180 dias antes do pagamento. Pagamento documentado: a data do FRE (a maior entre as linhas
    lançadas no mesmo marcador).
    Devolve {(isin, data): (valor, origem, pagamento_documentado, data_limite)} e as sobras (total sem marcador)."""
    out = {}
    sobra = collections.Counter()
    by_cd = collections.defaultdict(list)
    for isin, p in papel.items():
        if p["cd_cvm"] is not None:
            by_cd[p["cd_cvm"]].append(isin)
    dfc_cd = collections.defaultdict(list)
    for (c2, Y), v in dfc.items():
        dfc_cd[c2].append((Y, v))
    for cd, isins in by_cd.items():
        if metodo == "dfc":
            for Y, (T, ini, fim) in dfc_cd.get(cd, []):
                if T <= 0 or (anos and Y not in anos):
                    continue
                a, b = _soma(ini, -lag), _soma(fim, -lag)
                lim = P.cal.limite_pagamento(fim)      # R1: primeiro pregão >= último dia útil bancário do período
                for isin in isins:
                    p = papel[isin]
                    ms = [c for c in marc.get(isin, []) if a <= c["data"] <= b]
                    if not ms:
                        if p["primeiro"] <= b and p["ultimo"] >= a:
                            sobra["dfc_sem_marcador"] += 1
                        continue
                    for c in ms:
                        n = acoes_em(capl, acoes, cd, c["data"], fatores)
                        if not n or n[0] + n[1] <= 0:
                            sobra["sem_acoes"] += 1
                            continue
                        dps = T / (n[0] + n[1])
                        mult = 1.0
                        if p["classe"] == "UNT":
                            mult = (p["unit_on"] or 0) + (p["unit_pn"] or 0) or 1.0
                        out[(isin, c["data"])] = (dps * mult / len(ms), "dfc:%s" % Y, None, max(lim, c["data"]))
        else:
            for (c2, fimx, cls, tp, pag), v in fre.get(cd, {}).items():
                mont, rep_tot = v[0], len(v) > 2 and v[2]
                if not pag or not ("2007-06-01" <= pag <= "2026-12-31"):
                    continue
                if anos and fimx[:4] not in anos:
                    continue
                for isin in isins:
                    p = papel[isin]
                    pcls = p["classe"]
                    if pcls == "UNT":
                        continue
                    if not (cls == pcls or (cls == "PN" and pcls.startswith("PN")) or
                            (pcls == "PN" and cls.startswith("PN"))):
                        continue
                    ms = [c for c in marc.get(isin, []) if _soma(pag, -180) <= c["data"] <= pag]
                    if not ms:
                        sobra["fre_sem_marcador"] += 1
                        continue
                    c = ms[-1]
                    n = acoes_em(capl, acoes, cd, c["data"], fatores)
                    if not n:
                        continue
                    nc = n[0] if cls == "ON" else n[1]
                    if rep_tot and n[1] > 0 and not (0.9 <= n[0] / n[1] <= 1.1):
                        nc = n[0] + n[1]                     # total repetido em cada classe (rc6)
                        sobra["fre_total_repetido_dividido_pelo_total"] += 1
                    if nc <= 0:
                        continue
                    k = (isin, c["data"])
                    v0, _, p0, _ = out.get(k, (0.0, "", "", None))
                    out[k] = (v0 + mont / nc, "fre:%s" % fimx[:4], max(p0 or "", pag), None)
    return out, sobra


def valida(P, papel, brapi_rows, est, qtd_rows):
    """Compara, por (ISIN, ano da data-ex), a soma por ação da brapi com a soma da estimativa agregada.

    Só ISIN-anos sem evento de quantidade no ano (a soma por ação é comparável) e com algum provento na brapi."""
    split_ano = {(r["isin"], r["ex"][:4]) for r in qtd_rows if r["ex"] and r["kind"] in ("split", "split_unknown")}
    verdade = collections.defaultdict(float)
    for r in brapi_rows:
        if r["c4"]:
            verdade[(r["isin"], r["ex"][:4])] += r["value"]
    estv = collections.defaultdict(float)
    for (isin, d), x in est.items():
        estv[(isin, d[:4])] += x[0]
    res = collections.defaultdict(list)
    for k, v in verdade.items():
        if k in split_ano or v <= 0 or k[1] < "2009" or k[1] > "2025":
            continue
        e = estv.get(k, 0.0)
        res[k[1]].append((e - v) / v)
    return res


def resumo_validacao(res):
    linhas = []
    tudo = []
    for Y in sorted(res):
        v = res[Y]
        tudo += v
        linhas.append(_resumo(Y, v))
    return linhas, _resumo("total", tudo)


def _resumo(Y, v):
    n = len(v)
    if not n:
        return (Y, 0, None, None, None, None)
    a = [abs(x) for x in v]
    return (Y, n, mediana(a), sum(x <= 0.10 for x in a) / n, sum(x <= 0.25 for x in a) / n, mediana(v))


def teste_ajuste(P, B, papel, dfc, capl, acoes):
    """Confirmação empírica da base do `rate` brapi, só fora da amostra reservada.

    (a) Caixa: soma por ano de pagamento das hipóteses x (DFC dividendos pagos / ações em circulação), em anos sem
        evento de quantidade (A constante no ano), separando A ~ 1 (controle) e A != 1.
    (b) Salto do COTAHIST na data-ex (fechamento anterior - abertura) antes de desdobramentos/bonificações
        posteriores (A >= 1,3), com o provento da hipótese >= 2% do preço (a hipótese certa tem mediana ~0)."""
    H = {"rate": lambda x, A, sf: x["rate"],
         "rate_declared": lambda x, A, sf: x.get("rate_declared", x["rate"]),
         "rate*share_factor^2": lambda x, A, sf: x["rate"] * sf * sf,
         "rate_declared*A": lambda x, A, sf: x.get("rate_declared", x["rate"]) * A}
    tick_cd = {}
    for isin, p in papel.items():
        if p["cd_cvm"] is not None:
            for tk in (p["tickers"] or "").split(","):
                tick_cd.setdefault(tk, p["cd_cvm"])
    caixa = collections.defaultdict(list)
    gaps = collections.defaultdict(list)
    for tk, d in B.items():
        cd = tick_cd.get(tk)
        bars = d["bars"]
        anoA = {}
        soma = collections.defaultdict(lambda: collections.defaultdict(float))
        for x in d["dividends"]:
            if x.get("label") not in CAIXA_LABEL or not x.get("ex_date") or x["ex_date"] < "2008":
                continue
            isin = x.get("isin") or P.isin_do_ticker(tk, x["ex_date"])
            if not isin:
                continue
            dcom = x["ex_date"]
            E = P.cal.prox_apos(dcom)
            if E is None or em_janela(dcom) or em_janela(E):
                continue
            A = fator_A(P, B, tk, isin, dcom)
            if A is None:
                continue
            sf = x.get("share_factor", 1.0)
            Y = (x.get("pay_date") or dcom)[:4]
            for h, f in H.items():
                soma[Y][h] += f(x, A, sf)
            anoA.setdefault(Y, []).append(A)
            c = P.dm_para(isin, E, 5)
            if c and c["fech_ant"] and c["abertura"] and A >= 1.3 and not em_janela(c["data"]):
                g = max(c["fech_ant"] - c["abertura"], 0.002 * c["fech_ant"])
                for h, f in H.items():          # seleção pelo próprio valor da hipótese (>= 2% do preço)
                    v = f(x, A, sf)
                    if 0.02 <= v / c["fech_ant"] <= 0.5:
                        gaps[h].append(math.log(v / g))
        if cd is None:
            continue
        for Y, s in soma.items():
            if Y < "2009" or ("2012" <= Y <= "2018") or Y > "2025":
                continue
            As = anoA[Y]
            if max(As) / min(As) > 1.01:
                continue
            T = dfc.get((cd, Y))
            n = acoes_em(capl, acoes, cd, Y + "-06-30")
            if not T or T[0] <= 0 or not n or sum(n) <= 0:
                continue
            dps = T[0] / sum(n)
            grp = "A~1" if abs(math.log(As[0])) < 0.02 else "A!=1"
            for h in H:
                if s[h] > 0:
                    caixa[(grp, h)].append(math.log(s[h] / dps))
    out = []
    for (grp, h), v in sorted(caixa.items()):
        a = [abs(x) for x in v]
        out.append(("caixa", grp, h, len(v), mediana(v), mediana(a), sum(x <= math.log(1.10) for x in a) / len(a),
                    sum(x <= math.log(1.25) for x in a) / len(a)))
    for h, v in gaps.items():
        a = [abs(x) for x in v]
        out.append(("salto", "A>=1.3", h, len(v), mediana(v), mediana(a), sum(x <= math.log(1.10) for x in a) / len(a),
                    sum(x <= math.log(1.25) for x in a) / len(a)))
    return out
