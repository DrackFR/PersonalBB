"""Eventos de quantidade (desdobramento, grupamento, bonificação) com a regra das cinco concordâncias (seção 3.5).

Candidatos do COTAHIST: mudanças de DISMES com marcador de quantidade no ESPECI (EB, EG e combinações) ou com salto
de preço (razão fechamento/fechamento anterior fora de [0,8; 1,25]). Documentos: brapi (fator e data-com) e FRE
(quantidades antes/depois, data de aprovação). A razão de preço é calculada só nessas datas candidatas.
"""
import collections
import datetime
import math

from eventos_base import CADASTRO, TOL_PRECO, ro, flag_tokens, simples, em_janela

LIM_SALTO = (0.8, 1.25)
QTD_LABELS = ("DESDOBRAMENTO", "GRUPAMENTO", "BONIFICACAO")


def _d(s):
    return datetime.date.fromisoformat(s[:10])


def concorda_preco(r, f):
    return r is not None and f and abs(r * f - 1.0) <= TOL_PRECO


def flag_compat_qtd(flag, f):
    t = flag_tokens(flag)
    return "X" in t or (("B" in t) if f > 1 else ("G" in t))     # EX = ex-direitos diversos


def docs_brapi(P, B, papel):
    """Eventos de quantidade da brapi por ISIN, compostos por data-com. Também devolve os outros rótulos."""
    out = collections.defaultdict(lambda: {"f": 1.0, "labels": [], "approved": None, "tickers": set()})
    outros = []
    for t, d in B.items():
        items = d["events"] or [dict(x, isin=None, approved=None) for x in d["share_events"]]
        vistos = set()
        for x in items:
            key = (x["date"], x["label"], x["factor"])
            if key in vistos:
                continue
            vistos.add(key)
            isin = x.get("isin") or P.isin_do_ticker(t, x["date"])
            if x["label"] in QTD_LABELS:
                if not x["factor"] or x["factor"] <= 0 or x["date"] < "2007-12-01":
                    continue
                if not isin or isin not in papel:
                    continue
                o = out[(isin, x["date"])]
                if (x["label"], x["factor"]) in [(l, f) for l, f in o["labels"]]:
                    continue
                o["f"] *= x["factor"]
                o["labels"].append((x["label"], x["factor"]))
                o["approved"] = x.get("approved") or o["approved"]
                o["tickers"].add(t)
            else:
                outros.append({"ticker": t, "isin": isin, "date": x["date"], "label": x["label"],
                               "factor": x["factor"], "approved": x.get("approved")})
    return out, outros


def docs_fre():
    """Eventos do FRE compostos por (empresa, data de aprovação): razão total, ON e PN (ou por classe de PN)."""
    con = ro(CADASTRO)
    classe = collections.defaultdict(dict)
    for chave, cn, r in con.execute("SELECT chave_evento, classe_norm, razao FROM fre_evento_acoes_classe"):
        if r:
            classe[chave][cn] = r
    vistos = set()
    agg = collections.defaultdict(lambda: {"tot": 1.0, "on": 1.0, "pn": 1.0, "cls": {}, "tipos": [], "consist": 1,
                                           "disp": None})
    for row in con.execute("SELECT cd_cvm, data_aprovacao, tipo_norm, razao_on, razao_pn, razao_total, razao_consistente, "
                           "chave_evento, disponivel_em FROM v_evento_acoes_unico WHERE data_aprovacao >= '2007-01-01' "
                           "AND data_aprovacao <= '2026-12-31'"):
        cd, da, tp, ron, rpn, rt, cons, chave, disp = row
        if not rt and not ron and not rpn:
            continue
        k = (cd, da, tp, round(rt or ron or rpn, 4))
        if k in vistos:
            continue
        vistos.add(k)
        a = agg[(cd, da)]
        a["tot"] *= rt or ron or rpn
        a["on"] *= ron or rt or 1.0
        a["pn"] *= rpn or rt or 1.0
        for cn, r in classe.get(chave, {}).items():
            a["cls"][cn] = a["cls"].get(cn, 1.0) * r
        a["tipos"].append(tp)
        a["consist"] = min(a["consist"], cons if cons is not None else 0)
        a["disp"] = min(a["disp"] or disp, disp) if disp else a["disp"]
    ipe = collections.defaultdict(list)
    for cd, dref, dent, ass in con.execute(
            "SELECT cd_cvm, dt_ref, dt_entrega, assunto FROM ipe WHERE assunto LIKE '%esdobr%' OR assunto LIKE '%rupam%' "
            "OR assunto LIKE '%onifica%'"):
        ipe[cd].append((dent, dref, (ass or "")[:80]))
    con.close()
    return agg, ipe


def razao_classe(a, classe):
    if classe == "ON":
        return a["on"]
    if classe == "UNT":
        return a["tot"]
    if classe in a["cls"]:
        return a["cls"][classe]
    return a["pn"]


def build_qtd(P, papel, B):
    db, outros = docs_brapi(P, B, papel)
    fre, ipe = docs_fre()
    ev = []                      # eventos de quantidade (linhas do `evento`)
    usados = set()               # (isin, data DISMES) já explicados por documento
    stats = collections.Counter()
    exemplos = collections.defaultdict(list)
    by_cd = collections.defaultdict(list)
    for isin, p in papel.items():
        if p["cd_cvm"] is not None:
            by_cd[p["cd_cvm"]].append(isin)

    # ---- 1. brapi
    for (isin, dcom), o in sorted(db.items()):
        f = o["f"]
        E = P.cal.prox_apos(dcom)
        if E is None:
            continue
        c = P.dm_para(isin, E, max_sess=600)
        p = papel[isin]
        row = base_row(isin, P.ticker_em(isin, E), "split", E, None)
        row["chave"] = "qtd|brapi|%s|%s" % (isin, dcom)
        row["factor"] = f
        row["fontes"] = "brapi:%s %s" % ("+".join("%s %g" % x for x in o["labels"]), ",".join(sorted(o["tickers"])))
        row["c1"] = 1
        row["c4"] = 1
        cd = p["cd_cvm"]
        fre_m = fre_para(fre, cd, E, p["classe"])
        if abs(f - 1.0) < 1e-9:
            stats["brapi_fator_1"] += 1
            continue
        if E < p["primeiro"]:
            stats["brapi_antes_do_isin"] += 1     # histórico de outro ISIN/ticker anterior (ex.: AMBV3 -> ABEV3)
            continue
        if c is None:
            row.update(status="nao_reconciliado", kind="split_unknown", c2=0, c3=0, c5=None,
                       nota="sem mudança de DISMES depois da data documentada (papel sem negócio?)")
            stats["brapi_sem_registro"] += 1
            ev.append(row)
            continue
        row["ex"] = c["data"]
        row["deslocado"] = int(c["data"] != E)
        row["c3"] = 1
        row["c2"] = int(flag_compat_qtd(c["flag"], f))
        row["r_preco"] = c["r"]
        row["c5"] = int(concorda_preco(c["r"], f))
        row["flag"] = c["flag"]
        usados.add((isin, c["data"]))
        if not row["c5"] and fre_m and concorda_preco(c["r"], fre_m[1]):
            # brapi incompleto (ex.: grupamento seguido de desdobramento no mesmo ato): vale a razão composta do FRE
            row["factor"] = fre_m[1]
            row["fontes"] += "; fre:%s %s" % (fre_m[0], "+".join(fre_m[2]))
            row["c5"] = 1
            row["c2"] = int(abs(fre_m[1] - 1) < 1e-6 or flag_compat_qtd(c["flag"], fre_m[1]))
            row["nota"] = "razão da brapi (%g) contrariada pelo preço; vale a composta do FRE" % f
            stats["brapi_corrigido_fre"] += 1
            if abs(fre_m[1] - 1.0) < 1e-6:
                row["kind"], row["status"], row["usar"] = "split", "comprovado", 0
                row["nota"] += " (fator líquido 1: nada a aplicar)"
                ev.append(row)
                continue
        elif fre_m:
            row["fontes"] += "; fre:%s %s" % (fre_m[0], "+".join(fre_m[2]))
        if not row["c5"] and fre_m and abs(fre_m[1] / f - 1) <= 0.01 and row["c2"] and row["c3"]:
            # rc5: dois documentos independentes (brapi e FRE) com a mesma razão + DISMES na data + marcador
            row["status"], row["kind"] = "comprovado", "split"
            row["nota"] = ("brapi e FRE concordam na razão %g; razão do preço %.3f fora de ±15%% (movimento de mercado "
                           "no dia), aceito por dois documentos (rc5)" % (f, c["r"] or float("nan")))
            stats["brapi_dois_documentos"] += 1
            ev.append(row)
            continue
        classif(row, c, stats, "brapi", exemplos)
        ev.append(row)

    # ---- 2. FRE para os ISINs/datas que a brapi não cobre
    for (cd, da), a in sorted(fre.items()):
        if abs(a["tot"] - 1.0) < 1e-9 and abs(a["on"] - 1) < 1e-9 and abs(a["pn"] - 1) < 1e-9:
            continue
        for isin in by_cd.get(cd, []):
            p = papel[isin]
            f = razao_classe(a, p["classe"])
            if abs(f - 1.0) < 1e-9 or not (p["primeiro"] <= da and p["ultimo"] >= da):
                continue
            # já coberto pela brapi?
            if any(r["isin"] == isin and r["ex"] and da <= r["ex"] <= _soma(da, 400) and "brapi" in r["fontes"]
                   for r in ev):
                stats["fre_ja_brapi"] += 1
                continue
            # primeira mudança de DISMES depois da aprovação (até 400 dias) com razão de preço concordante
            cands = [c for c in P.dm.get(isin, []) if da <= c["data"] <= _soma(da, 400) and (isin, c["data"]) not in usados]
            ok = [c for c in cands if concorda_preco(c["r"], f)]
            okf = [c for c in ok if flag_compat_qtd(c["flag"], f)]
            okf180 = [c for c in okf if c["data"] <= _soma(da, 180)]
            c = (okf180 or okf or ok or [None])[0]
            row = base_row(isin, P.ticker_em(isin, c["data"]) if c else p["ticker_ult"], "split", c["data"] if c else None, None)
            row["chave"] = "qtd|fre|%s|%s" % (isin, da)
            row["factor"] = f
            row["fontes"] = "fre:%s %s%s" % (da, "+".join(a["tipos"]), "" if a["consist"] else " (razão incoerente no FRE)")
            row["c1"], row["c4"] = 1, 1
            if c is None:
                if da < "2007-12-01":
                    stats["fre_antes_dos_dados"] += 1
                    continue
                # sem registro: não se aplica; a empresa fica sem compras a partir da aprovação (seção 3.5)
                ex = P.cal.prox_apos(da)
                antes, _ = P.fech_ate(isin, da, max_sess=30)      # negociava na aprovação (não é pré-IPO)
                depois, _ = P.fech_apos(isin, da, max_sess=60)
                negociou = antes is not None and depois is not None
                row.update(kind="split_unknown", status="nao_reconciliado", c2=0, c3=0, c5=0, ex=ex,
                           ticker=P.ticker_em(isin, ex) if ex else row["ticker"],
                           nota="FRE (aprovação %s) sem registro concordante na B3 em até 400 dias; data = aprovação" % da)
                row["usar"] = int(bool(a["consist"]) and negociou)
                if not a["consist"]:
                    row["nota"] += "; razão incoerente com o tipo no FRE: não aplicado"
                elif not negociou:
                    row["nota"] += "; papel sem negócio no período: não aplicado"
                stats["fre_sem_registro_" + ("usado" if row["usar"] else "nao_usado")] += 1
                ev.append(row)
                continue
            usados.add((isin, c["data"]))
            defas = (_d(c["data"]) - _d(da)).days
            row.update(c3=1, c2=int(flag_compat_qtd(c["flag"], f)), c5=1, r_preco=c["r"], flag=c["flag"])
            row["nota"] = "data-ex pela B3 (o FRE só tem a aprovação, %s); defasagem aprovação -> ex: %d dias" % (da, defas)
            stats["fre_defasagem_%s" % ("ate_180" if defas <= 180 else "acima_180")] += 1
            if defas > 180:
                # rc5: registro da B3 aceito como data-ex só até 180 dias depois da aprovação
                row.update(c3=0, status="estimado", kind="split")
                row["nota"] += "; acima de 180 dias: estimado (rc5)"
                stats["fre_estimado_acima_180"] += 1
                ev.append(row)
                continue
            classif(row, c, stats, "fre", exemplos)
            ev.append(row)

    # ---- 3. candidatos do COTAHIST sem documento
    for isin, lst in P.dm.items():
        if isin not in papel:
            continue
        for c in lst:
            if (isin, c["data"]) in usados or c["r"] is None:
                continue
            t = flag_tokens(c["flag"])
            novo = t - flag_tokens((c["especi_ant"] or "")[4:8])      # o ESPECI carrega o estado anterior (ex.: EB -> EDB)
            qtdf = "B" in novo or "G" in novo
            r = c["r"]
            kind_hint = "qtd" if qtdf else ("caixa" if t & {"D", "J", "R", "X"} else "subscricao" if "S" in t else
                                           "cisao" if "C" in t else "sem_marcador")
            lim = {"qtd": (9, 0), "cisao": LIM_SALTO, "caixa": (0.7, 1.43), "subscricao": (0.7, 1.43),
                   "sem_marcador": (0.67, 1.5)}[kind_hint]
            salto = r < lim[0] or r > lim[1]
            if not (qtdf or salto):
                if ("B" in t or "G" in t) and not qtdf:
                    stats["marcador_qtd_herdado"] += 1
                continue
            if kind_hint == "subscricao":
                stats["cand_sem_doc_subscricao"] += 1      # direito de subscrição: tratado em eventos_saida
                continue
            # documento do FRE sem registro casado nos 400 dias anteriores: o candidato o substitui (uma linha só)
            fre_ref = [x for x in ev if x["isin"] == isin and x["kind"] == "split_unknown" and x["fontes"].startswith("fre")
                       and x["usar"] and x["ex"] and _soma(c["data"], -400) <= x["ex"] <= c["data"]]
            row = base_row(isin, c["ticker"], "split_unknown", c["data"], None)
            row["chave"] = "qtd|dismes|%s|%s" % (isin, c["data"])
            row.update(status="nao_reconciliado", c1=1, c2=int(qtdf), c3=1, c4=0, c5=None,
                       r_preco=c["r"], flag=c["flag"], fontes="cotahist:dismes")
            inv = 1 / c["r"]
            s = simples(inv, 0.05)
            row["nota"] = "salto %.3f, marcador '%s' (%s); razão redonda próxima %s; lacuna %s pregões" % (
                c["r"], c["flag"], kind_hint, ("%g" % s) if s else "nenhuma", c["lacuna"])
            row["hint"] = kind_hint
            for x in fre_ref:
                x["usar"] = 0
                x["nota"] += "; substituído pelo salto de %s (razão do preço %.3f x fator FRE %g fora de ±15%%)" % (
                    c["data"], r, x["factor"])
                row["nota"] += "; FRE documenta fator %g (aprovação), mas o preço não confere" % x["factor"]
                row["fontes"] += "; " + x["fontes"]
                stats["fre_sem_registro_substituido"] += 1
            cd = papel[isin]["cd_cvm"]
            ips = [x for x in ipe.get(cd, []) if x[0] and _soma(c["data"], -400) <= x[0] <= _soma(c["data"], 15)]
            if ips:
                row["nota"] += "; IPE: " + " | ".join("%s %s" % (x[0], x[2]) for x in ips[:2])
                row["ipe"] = 1
            ev.append(row)
            stats["cand_sem_doc_" + kind_hint] += 1
    return ev, outros, stats, usados


def classif(row, c, stats, fonte, exemplos):
    if row["c2"] and row["c3"] and row["c4"] and row["c5"]:
        row["status"], row["kind"] = "comprovado", "split"
        stats[fonte + "_comprovado"] += 1
    elif row["c3"] and row["c4"] and row["c5"]:
        row["status"], row["kind"] = "estimado", "split"          # razão e data concordam; falta o marcador
        row["nota"] = (row.get("nota") or "") + "; marcador ESPECI '%s' não indica quantidade" % c["flag"]
        stats[fonte + "_estimado_sem_marcador"] += 1
    else:
        jump = c["r"] is not None and (c["r"] < LIM_SALTO[0] or c["r"] > LIM_SALTO[1]) or \
            bool(flag_tokens(c["flag"]) & {"B", "G"})
        if jump:
            row["status"], row["kind"] = "nao_reconciliado", "split_unknown"
            row["nota"] = (row.get("nota") or "") + "; razão do preço %.3f não confere com o fator %g" % (
                c["r"] or float("nan"), row["factor"])
            stats[fonte + "_conflito_razao"] += 1
        else:
            row["status"], row["kind"], row["usar"] = "nao_reconciliado", "split", 0
            row["nota"] = (row.get("nota") or "") + "; documento sem salto de preço nem marcador (razão %.3f): não aplicado" % (
                c["r"] or float("nan"))
            stats[fonte + "_doc_sem_salto"] += 1
    row["nota"] = (row.get("nota") or "").strip("; ")


def fre_para(fre, cd, E, classe):
    """Evento FRE da empresa aprovado até 400 dias antes da data-ex E: (data, razão da classe, tipos)."""
    if cd is None:
        return None
    best = None
    for (c, da), a in fre.items():
        if c == cd and _soma(E, -400) <= da <= E:
            if best is None or da > best[0]:
                best = (da, razao_classe(a, classe), a["tipos"])
    return best


def _soma(d, n):
    return (_d(d) + datetime.timedelta(days=n)).isoformat()


def base_row(isin, ticker, kind, ex, pay):
    return {"isin": isin, "ticker": ticker, "kind": kind, "ex": ex, "pay": pay, "value": None, "factor": None,
            "ratio": None, "to_isin": None, "to_ticker": None, "status": None, "c1": None, "c2": None, "c3": None,
            "c4": None, "c5": None, "fontes": "", "nota": "", "deslocado": 0, "usar": 1, "r_preco": None, "flag": None,
            "rate_brapi": None, "adj": None, "label": None}
