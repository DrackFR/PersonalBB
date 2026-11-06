"""Tabela `papel`: ISIN de ação (ON/PN/PNx/UNT) -> empresa (cd_cvm), classe, tickers, datas e vínculo.

Vínculo, em ordem de precedência:
1. `fca_ticker` (alta): algum ticker do ISIN aparece em `ticker_intervalo` (FCA 2018+) com intervalo que cobre negócios.
2. `emissor_isin` (alta/média): o código do emissor do ISIN (posições 3-6) foi ligado a uma única empresa pelos ISINs
   do item 1; alta se o nome do COTAHIST também confere, média se não, baixa se o registro não cobre as datas.
3. `nome` (média/baixa): `nomres` do COTAHIST x denominação social/comercial, só entre empresas com registro que cobre
   as datas de negócio.
"""
import collections
import difflib

from eventos_base import CADASTRO, ro, norm_txt, tipo_isin

CLASSES = {"ON", "PN", "PNA", "PNB", "PNC", "PND", "PNE", "PNF", "PNG", "PNH", "UNT", "PNR", "PNU"}


def compacto(s):
    return norm_txt(s).replace(" ", "")


STOP = {"SA", "S", "A", "CIA", "COMPANHIA", "DE", "DO", "DA", "DOS", "DAS", "E", "PARTICIPACOES", "PART", "HOLDING",
        "BRASIL", "BRASILEIRA", "INDUSTRIA", "COMERCIO", "IND", "COM", "EMPREENDIMENTOS", "GRUPO", "NOVO", "NM",
        "N1", "N2", "MB", "MA", "ON", "PN", "ED", "EJ"}


def tokens(s):
    return [t for t in norm_txt(s).split() if t not in STOP and len(t) >= 2]


def score_nome(nomres, denoms):
    """Semelhança entre o nome resumido do COTAHIST (12 caracteres) e as denominações da empresa (0 a 1)."""
    a = compacto(nomres)
    if len(a) < 3:
        return 0.0
    best = 0.0
    ta = set(tokens(nomres))
    for d in denoms:
        b = compacto(d)
        if not b:
            continue
        s1 = difflib.SequenceMatcher(None, a, b[:len(a) + 2]).ratio()
        pref = 1.0 if b.startswith(a) or a.startswith(b) else 0.0
        tb = set(tokens(d))
        tj = 0.0
        if ta and tb:
            hit = sum(1 for x in ta if any(x == y or ((y.startswith(x) or x.startswith(y)) and min(len(x), len(y)) >= 3)
                                           for y in tb))
            tj = hit / len(ta)
        best = max(best, s1, pref, 0.9 * tj)
    return best


def build_papel(P):
    cad = ro(CADASTRO)
    emp = {}
    for row in cad.execute("SELECT cd_cvm, denom_social, denom_comerc, dt_reg, dt_cancel, tp_merc, motivo_cancel_grupo, "
                           "sit_emissor_norm FROM empresa"):
        emp[row[0]] = {"denoms": [row[1] or "", row[2] or ""], "dt_reg": row[3], "dt_cancel": row[4],
                       "tp_merc": row[5] or "", "grupo": row[6], "sit": row[7]}
    bolsa_fca = set(r[0] for r in cad.execute("SELECT DISTINCT cd_cvm FROM listagem WHERE mercado='BOLSA' AND equity_like=1"))
    ti = collections.defaultdict(list)
    for tk, cd, de, fim, unit_on, unit_pn in cad.execute(
            "SELECT ticker, cd_cvm, valido_de, fim_provavel, unit_on, unit_pn FROM ticker_intervalo"):
        ti[tk].append((cd, de or "1900-01-01", fim or "9999-12-31", unit_on, unit_pn))
    nomes_hist = collections.defaultdict(list)
    for cd, a, b in cad.execute("SELECT DISTINCT cd_cvm, nome_empresarial, nome_anterior FROM fca_geral"):
        for x in (a, b):
            if x and x not in nomes_hist[cd]:
                nomes_hist[cd].append(x)
    listag = collections.defaultdict(list)
    for cd, tt, ini, fim in cad.execute("SELECT DISTINCT cd_cvm, tipo_titulo, dt_ini_negociacao, dt_fim_negociacao "
                                        "FROM listagem WHERE mercado='BOLSA' AND equity_like=1"):
        listag[cd].append((tt, ini, fim))
    cad.close()

    papel = {}
    excl = collections.Counter()
    for isin, inf in P.info.items():
        tp = tipo_isin(isin)
        classe = inf["classe"].most_common(1)[0][0]
        if tp == "outro" and isin[6] == "A" and isin[7:9].isdigit() and classe in CLASSES and \
                inf["codbdi"].most_common(1)[0][0] in ("02", "58") and inf["n"] >= 60:
            tp = "acao"         # nova série de ações com ISIN 'A0x' (ex.: GOLL54, BRGOLLA01PR5, 2025-26)
        if tp not in ("acao", "unit") or classe not in CLASSES:
            excl[(tp, classe if tp in ("acao", "unit") else "-")] += 1
            continue
        if tp == "unit" and inf["codbdi"].most_common(1)[0][0] not in ("02", "05", "06", "07", "08", "58"):
            excl[("unit_bdr", inf["codbdi"].most_common(1)[0][0])] += 1     # ex.: units de BDR em CODBDI 35
            continue
        tks = sorted(P.isin_tickers.get(isin, []), key=lambda x: x[1])
        papel[isin] = {"isin": isin, "classe": classe, "emissor": isin[2:6], "tipo": tp,
                       "tickers": ",".join(t[0] for t in tks), "ticker_ult": tks[-1][0] if tks else None,
                       "primeiro": inf["first"], "ultimo": inf["last"], "ultimo_c02": inf["last02"],
                       "sessoes": inf["n"], "volume": inf["vol"], "volume_desenv": inf["vol_dev"],
                       "nomres": inf["nomres"], "cd_cvm": None, "fonte": None, "confianca": None,
                       "score_nome": None, "unit_on": None, "unit_pn": None, "nota": ""}

    # 1. FCA 2018+: ticker do ISIN dentro do intervalo FCA
    for isin, p in papel.items():
        votos = collections.Counter()
        for tk, a, b, n in P.isin_tickers.get(isin, []):
            for cd, de, fim, uo, up in ti.get(tk, []):
                lo, hi = max(a, de, "2018-01-01"), min(b, fim)
                if lo <= hi:
                    votos[cd] += n
                    if uo or up:
                        p["unit_on"], p["unit_pn"] = uo, up
        if votos:
            cd, _ = votos.most_common(1)[0]
            p["cd_cvm"], p["fonte"], p["confianca"] = cd, "fca_ticker", "alta"
            if len(votos) > 1:
                p["nota"] += "fca com %d empresas; " % len(votos)

    # 2. código do emissor ligado pelos ISINs do item 1
    por_emissor = collections.defaultdict(collections.Counter)
    for p in papel.values():
        if p["fonte"] == "fca_ticker":
            por_emissor[p["emissor"]][p["cd_cvm"]] += 1
    emissor_cd = {e: c.most_common(1)[0][0] for e, c in por_emissor.items() if len(c) == 1}
    emissor_amb = {e for e, c in por_emissor.items() if len(c) > 1}

    def cobre(cd, p, folga="0000-00-00"):
        e = emp.get(cd)
        if not e:
            return False
        ok_ini = not e["dt_reg"] or e["dt_reg"] <= p["ultimo"]
        ok_fim = not e["dt_cancel"] or e["dt_cancel"] >= _menos_dias(p["primeiro"], 400)
        return ok_ini and ok_fim

    for p in papel.values():
        if p["cd_cvm"] is not None:
            p["score_nome"] = round(score_nome(p["nomres"], emp.get(p["cd_cvm"], {}).get("denoms", [])), 3)
            continue
        cd = emissor_cd.get(p["emissor"])
        if cd is not None:
            s = score_nome(p["nomres"], emp[cd]["denoms"])
            p["cd_cvm"], p["fonte"], p["score_nome"] = cd, "emissor_isin", round(s, 3)
            if not cobre(cd, p):
                p["confianca"] = "baixa"
                p["nota"] += "registro CVM não cobre as datas de negócio; "
            else:
                p["confianca"] = "alta" if s >= 0.6 else "media"
        elif p["emissor"] in emissor_amb:
            p["nota"] += "emissor com mais de uma empresa no FCA; "

    # 3. nome + datas da listagem FCA 2010-2017, entre empresas com registro cobrindo as datas de negócio.
    #    Processado por volume decrescente; uma empresa já ligada a outro código de emissor é penalizada.
    ja = collections.defaultdict(set)
    for p in papel.values():
        if p["cd_cvm"] is not None:
            ja[p["cd_cvm"]].add(p["emissor"])
    cands = [cd for cd, e in emp.items() if "BOLSA" in e["tp_merc"] or cd in bolsa_fca
             or (not e["tp_merc"] and "2007-01-01" <= (e["dt_cancel"] or "") <= "2012-12-31")]
    sucessao(P, papel)
    for p in sorted(papel.values(), key=lambda x: -x["volume"]):
        if p["cd_cvm"] is not None:
            continue
        sc = []
        for cd in cands:
            if not cobre(cd, p):
                continue
            s = score_nome(p["nomres"], emp[cd]["denoms"] + nomes_hist.get(cd, []))
            if s < 0.5:
                continue
            ev = []
            if ja.get(cd) and p["emissor"] not in ja[cd]:
                s -= 0.05
                ev.append("outro_emissor")
            lst = listag.get(cd, [])
            if lst:
                cl = [x for x in lst if x[0] == p["classe"] or (p["tipo"] == "unit" and x[0] in ("UNIT", "CDVM"))]
                if not cl:
                    s -= 0.2
                    ev.append("classe_ausente_fca")
                else:
                    s += 0.05
                    if any(x[2] and abs(_dias(x[2], p["ultimo"])) <= 7 for x in cl):
                        s += 0.3
                        ev.append("fim_negociacao_fca")
                    if p["primeiro"] > "2008-01-15" and any(x[1] and abs(_dias(x[1], p["primeiro"])) <= 10 for x in cl):
                        s += 0.2
                        ev.append("ini_negociacao_fca")
            dc = emp[cd]["dt_cancel"]
            if dc and p["ultimo"] < "2026-10-01" and abs(_dias(dc, p["ultimo"])) <= 120:
                s += 0.1
                ev.append("cancel_perto_ult_negocio")
            sc.append((round(s, 3), cd, ev))
        sc.sort(key=lambda x: -x[0])
        if not sc:
            continue
        s, cd, ev = sc[0]
        margem = s - (sc[1][0] if len(sc) > 1 else 0.0)
        if s >= 0.8 and margem >= 0.1:
            conf = "media"
        elif s >= 0.65 and margem >= 0.05:
            conf = "baixa"
        else:
            p["nota"] += "nome ambíguo (%s); " % ", ".join("%d:%.2f" % (c, x) for x, c, _ in sc[:3])
            continue
        p["cd_cvm"], p["fonte"], p["confianca"], p["score_nome"] = cd, "nome", conf, s
        if ev:
            p["nota"] += "evidência: %s; " % ",".join(ev)
        ja[cd].add(p["emissor"])
    # emissor sem FCA ligado pelo nome: propaga para os outros ISINs do mesmo emissor sem vínculo
    por_emissor2 = collections.defaultdict(collections.Counter)
    for p in papel.values():
        if p["fonte"] == "nome":
            por_emissor2[p["emissor"]][p["cd_cvm"]] += 1
    for p in papel.values():
        if p["cd_cvm"] is None:
            c = por_emissor2.get(p["emissor"])
            if c and len(c) == 1:
                cd = next(iter(c))
                p["cd_cvm"], p["fonte"], p["confianca"] = cd, "emissor_nome", "baixa"
    for p in papel.values():
        p["nota"] = p["nota"].strip("; ")
    return papel, excl, emp


def _dias(a, b):
    import datetime
    return (datetime.date.fromisoformat(b[:10]) - datetime.date.fromisoformat(a[:10])).days


def _menos_dias(d, n):
    import datetime
    return (datetime.date.fromisoformat(d) - datetime.timedelta(days=n)).isoformat()


def sucessao(P, papel):
    """ISIN sem vínculo cujo último negócio é seguido, em até 5 pregões, pelo primeiro negócio de um ISIN ligado, da
    mesma classe e com o mesmo nome resumido (troca de ISIN/código da mesma empresa)."""
    for p in papel.values():
        if p["cd_cvm"] is not None or p["ultimo"] >= "2026-10-01":
            continue
        for q in papel.values():
            if q["cd_cvm"] is None or q["classe"] != p["classe"] or q["isin"] == p["isin"]:
                continue
            if 0 < P.cal.dist(p["ultimo"], q["primeiro"]) <= 5 and compacto(q["nomres"])[:8] == compacto(p["nomres"])[:8]:
                p["cd_cvm"], p["fonte"], p["confianca"] = q["cd_cvm"], "sucessao_isin", "media"
                p["sucessor"] = q["isin"]
                p["nota"] += "sucedido por %s; " % q["isin"]
                break
