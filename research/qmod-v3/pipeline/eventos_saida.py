"""Saídas da bolsa (seção 3.6), incorporações pagas em ações, trocas de código/ISIN (convert) e direitos de subscrição."""
import collections
import datetime
import math

from eventos_base import CADASTRO, ro, norm_txt, flag_tokens, tipo_isin, em_janela, mediana
from eventos_papel import STOP

ULTIMO_DIA = "2026-10-30"


def _d(s):
    return datetime.date.fromisoformat(s[:10])


def _soma(d, n):
    return (_d(d) + datetime.timedelta(days=n)).isoformat()


def categoria(grupo, motivo, sit):
    """MOTIVO_CANCEL (grupo) + SIT_EMISSOR -> categorias da seção 3.6 (chaves de EXIT em qmodv3/sim.py)."""
    s = sit or ""
    if s == "FALENCIA":
        return "falencia"
    if s.startswith("LIQUIDACAO"):
        return "liquidacao"
    m = norm_txt(motivo)
    if grupo in ("VOLUNTARIO", "OPA_CVM361"):
        return "voluntario"
    if grupo == "INCORPORACAO":
        return "incorporacao"
    if grupo == "MIGRACAO_RES60":
        return "migracao"
    if grupo == "DE_OFICIO":
        return "oficio"
    if grupo == "EXTINCAO_LIQUIDACAO_TRANSFORMACAO":
        if "EXTIN" in m:
            return "extincao"
        if "LIQUIDA" in m:
            return "liquidacao"
        return "outros"
    return "outros"


def build_saida(P, papel, emp, outros_brapi):
    cad = ro(CADASTRO)
    sitpit = collections.defaultdict(list)
    for cd, a, b, s in cad.execute("SELECT cd_cvm, disp_ini, disp_fim, sit_emissor_norm FROM sit_emissor_pit"):
        sitpit[cd].append((a or "", b or "9999", s))
    motivo = {cd: m for cd, m in cad.execute("SELECT cd_cvm, motivo_cancel FROM empresa")}
    ipe = collections.defaultdict(list)
    for cd, dent, ass in cad.execute("SELECT cd_cvm, dt_entrega, assunto FROM ipe WHERE assunto LIKE '%ncorpora%'"):
        ipe[dent[:4]].append((cd, dent, norm_txt(ass)))
    cad.close()
    corte = P.cal.desloc(ULTIMO_DIA, -10)
    grupos = collections.defaultdict(list)
    for isin, p in papel.items():
        grupos[p["cd_cvm"] if p["cd_cvm"] is not None else "emissor:" + p["emissor"]].append(p)
    ativos_em = lambda d: [p for p in papel.values() if p["primeiro"] <= d <= p["ultimo"]]
    brapi_inc = {}
    for o in outros_brapi:
        if o["label"] == "INCORPORACAO" and o["isin"]:
            brapi_inc[o["isin"]] = o
    rows, merger_ev = [], []
    for key, ps in grupos.items():
        last = max(p["ultimo"] for p in ps)
        cd = key if not isinstance(key, str) else None
        e = emp.get(cd, {}) if cd is not None else {}
        dc = e.get("dt_cancel")
        parou = last < corte
        if not parou and not (dc and dc <= ULTIMO_DIA and dc >= "2008-01-01"):
            continue
        sit = None
        if cd is not None:
            ref = dc or last
            for a, b, s in sitpit.get(cd, []):
                if a <= ref < b:
                    sit = s
            sit = sit or e.get("sit")
        cat = categoria(e.get("grupo"), motivo.get(cd), sit) if dc else ("sem_cancelamento" if cd is not None else "sem_vinculo")
        sess = P.cal.em_ou_apos(dc) if dc else None
        principal = max(ps, key=lambda p: p["volume"])
        row = {"cd_cvm": cd, "chave": str(key), "nome": (e.get("denoms") or [principal["nomres"]])[0],
               "isins": ",".join(p["isin"] for p in ps), "tickers": ",".join(p["tickers"] for p in ps),
               "isin_principal": principal["isin"], "ticker_principal": principal["ticker_ult"],
               "ultimo_negocio": last, "ultimo_negocio_c02": max((p["ultimo_c02"] or "") for p in ps) or None,
               "ultimo_fech": P.close[principal["isin"]].get(principal["ultimo"]),
               "dt_cancel": dc, "sessao_cancel": sess, "motivo_cancel": motivo.get(cd), "motivo_grupo": e.get("grupo"),
               "categoria": cat, "sit_emissor": sit, "valor_documentado": None, "status": None,
               "adquirente_cd": None, "adquirente_isin": None, "adquirente_fonte": None, "relacao": None, "nota": ""}
        if not parou:
            row["status"] = "cancelado_negociando"
            row["nota"] = "registro cancelado em %s, mas ainda negocia até %s" % (dc, last)
        elif dc:
            row["status"] = "cancelado"
            if dc > ULTIMO_DIA:
                row["status"] = "cancelado_apos_dados"
            gap = P.cal.dist(last, sess) if sess else None
            if gap is not None and gap > 250:
                row["nota"] += "cancelamento %d pregões depois do último negócio (carregado como suspenso); " % gap
            if sess and sess < last:
                row["nota"] += "cancelamento antes do último negócio; "
        else:
            row["status"] = "sem_cancelamento" if cd is not None else "sem_vinculo"
            row["nota"] += "parou de negociar sem cancelamento do registro: carregado como suspenso (seção 3.6); "
        if row["categoria"] == "incorporacao" or any(p["isin"] in brapi_inc for p in ps):
            adq = None
            for p in ps:
                o = brapi_inc.get(p["isin"])
                if o:
                    to = P.isin_do_ticker(o["ticker"], P.cal.prox_apos(o["date"]) or o["date"])
                    if to and to != p["isin"]:
                        adq = (papel.get(to, {}).get("cd_cvm"), to, "brapi:INCORPORACAO", o["factor"] / 100.0, p, o)
            if adq is None and cd is not None:
                adq = acha_adquirente(P, papel, e, cd, dc or last, ipe)
            if adq:
                row["adquirente_cd"], row["adquirente_isin"], row["adquirente_fonte"] = adq[0], adq[1], adq[2]
                row["relacao"] = adq[3]
                if adq[2].startswith("brapi") and adq[3]:
                    p, o = adq[4], adq[5]
                    ex = P.cal.prox_apos(o["date"])
                    pa, _ = P.fech_ate(p["isin"], o["date"], 10)
                    pb, _ = P.fech_apos(adq[1], ex, 10) if ex else (None, None)
                    r5 = (pa / pb) / adq[3] if pa and pb else None
                    ok5 = r5 is not None and abs(r5 - 1) <= 0.15
                    merger_ev.append({"isin": p["isin"], "ticker": P.ticker_em(p["isin"], o["date"]), "kind": "merger_shares",
                                      "ex": ex, "pay": None, "value": None, "factor": None, "ratio": adq[3],
                                      "to_isin": adq[1], "to_ticker": P.ticker_em(adq[1], ex) if ex else None,
                                      "status": "comprovado" if ok5 and abs(P.cal.dist(p["ultimo"], ex)) <= 1 else "estimado",
                                      "c1": 1, "c2": None, "c3": int(abs(P.cal.dist(p["ultimo"], ex)) <= 1), "c4": 1,
                                      "c5": int(ok5) if r5 is not None else None,
                                      "fontes": "brapi:%s INCORPORACAO %g (fator/100)" % (o["ticker"], o["factor"]),
                                      "nota": "relação pela brapi; preço alvo/adquirente / relação = %s" % (
                                          "%.3f" % r5 if r5 else "n/d"), "deslocado": 0, "usar": 1,
                                      "r_preco": r5, "flag": None, "rate_brapi": None, "adj": None, "label": "INCORPORACAO",
                                      "chave": "fus|%s|%s" % (p["isin"], adq[1])})
            else:
                row["nota"] += "incorporação sem adquirente identificado: tratar como saída (seção 3.6); "
        row["nota"] = row["nota"].strip("; ")
        # papéis (classes) ativos na saída: último negócio até 60 pregões antes do último negócio da empresa
        row["papeis"] = []
        for p in sorted(ps, key=lambda p: -p["volume"]):
            if P.cal.dist(p["ultimo"], last) > 60:
                continue
            row["papeis"].append({
                "isin": p["isin"], "ticker": p["ticker_ult"], "classe": p["classe"], "cd_cvm": cd,
                "ultimo_negocio": p["ultimo"], "ultimo_fech": P.close[p["isin"]].get(p["ultimo"]),
                "sessao_saida": sess if row["status"] in ("cancelado",) else None,
                "categoria": cat, "valor_documentado": None,
                "tratamento": "cenario_3.6" if row["status"] == "cancelado" else
                ("suspenso" if row["status"] in ("sem_cancelamento", "sem_vinculo") else "negociando"),
                "status": "cenario" if row["status"] == "cancelado" else
                ("suspenso" if row["status"] in ("sem_cancelamento", "sem_vinculo") else row["status"]),
                "relacao": None, "to_isin": None, "dinheiro": None, "razao_gate": None, "doc_ref": None, "nota": ""})
        rows.append(row)
    return rows, merger_ev


def acha_adquirente(P, papel, e, cd, data, ipe):
    """Adquirente provável: outra companhia listada que, em até 1 ano antes (ou 30 dias depois) da saída, arquivou IPE
    com assunto de incorporação citando um termo distintivo do nome da incorporada."""
    toks = set()
    for d in e.get("denoms", []):
        for t in norm_txt(d).split():
            if len(t) >= 5 and t not in STOP and t not in ("INCORPORACAO", "SOCIEDADE", "ANONIMA", "ENERGIA", "SERVICOS",
                                                            "INVESTIMENTOS", "TELECOMUNICACOES", "ADMINISTRACAO"):
                toks.add(t)
    if not toks:
        return None
    a, b = _soma(data, -365), _soma(data, 30)
    votos = collections.Counter()
    for y in {a[:4], b[:4]}:
        for c2, dent, ass in ipe.get(y, []):
            if c2 == cd or not (a <= dent <= b):
                continue
            if any(t in ass.split() for t in toks):
                votos[c2] += 1
    for c2, n in votos.most_common():
        listados = [p for p in papel.values() if p["cd_cvm"] == c2 and p["primeiro"] <= data <= p["ultimo"]]
        if listados:
            prin = max(listados, key=lambda p: p["volume"])
            return (c2, prin["isin"], "ipe:%d menções" % n, None)
    return None


def build_convert(P, papel):
    """Troca de ticker no mesmo ISIN (relação 1, comprovada pela identidade do ISIN) e troca de ISIN da mesma empresa
    (sucessão em até 5 pregões; relação pelo preço, estimada)."""
    ev = []
    for isin, p in papel.items():
        tks = sorted(P.isin_tickers.get(isin, []), key=lambda x: x[1])
        for (ta, a1, a2, na), (tb, b1, b2, nb) in zip(tks, tks[1:]):
            if a2 < b1 and na >= 5 and nb >= 5:
                ex = P.cal.em_ou_apos(b1)
                ev.append(_conv(isin, ta, isin, tb, ex, 1.0, "comprovado", "cotahist:ticker_isin",
                                "troca de código no mesmo ISIN (%s -> %s)" % (ta, tb), c5=None))
    by_cd = collections.defaultdict(list)
    for p in papel.values():
        if p["cd_cvm"] is not None:
            by_cd[p["cd_cvm"]].append(p)
    for cd, ps in by_cd.items():
        for a in ps:
            if a["ultimo"] >= P.cal.desloc(ULTIMO_DIA, -10):
                continue
            bs = [b for b in ps if b is not a and b["primeiro"] > a["ultimo"] and P.cal.dist(a["ultimo"], b["primeiro"]) <= 5
                  and (b["classe"] == a["classe"] or (a["classe"].startswith("PN") and b["classe"] == "ON"))]
            if not bs:
                continue
            b = sorted(bs, key=lambda b: (b["classe"] != a["classe"], -b["volume"]))[0]   # mesma classe primeiro
            pa = P.close[a["isin"]][a["ultimo"]]
            pb = P.close[b["isin"]][b["primeiro"]]
            r = pa / pb if pb else None
            ok = r is not None and abs(r - 1) <= 0.15
            ev.append(_conv(a["isin"], a["ticker_ult"], b["isin"], P.ticker_em(b["isin"], b["primeiro"]),
                            P.cal.prox_apos(a["ultimo"]), 1.0 if ok else r, "estimado" if ok else "nao_reconciliado",
                            "cotahist:sucessao_isin", "troca de ISIN %s -> %s (%s -> %s), razão de preço %.3f%s" % (
                                a["isin"], b["isin"], a["classe"], b["classe"], r or float("nan"),
                                "" if ok else ": relação não documentada"), c5=int(ok)))
    return ev


def _conv(isin, tk, to_isin, to_tk, ex, ratio, status, fonte, nota, c5):
    return {"isin": isin, "ticker": tk, "kind": "convert", "ex": ex, "pay": None, "value": None, "factor": None,
            "ratio": ratio, "to_isin": to_isin, "to_ticker": to_tk, "status": status, "c1": 1, "c2": None, "c3": 1,
            "c4": 1 if status == "comprovado" else 0, "c5": c5, "fontes": fonte, "nota": nota, "deslocado": 0,
            "usar": 1, "r_preco": None, "flag": None, "rate_brapi": None, "adj": None, "label": None,
            "chave": "conv|%s|%s|%s" % (isin, to_isin, ex)}


def build_direitos(P, papel):
    """Direito de subscrição: mudança de DISMES com marcador S. Valor = mediana do fechamento do direito (ISIN tipo D0x
    do mesmo emissor) que começa a negociar até 20 pregões depois; relação de subscrição não documentada."""
    dirs = collections.defaultdict(list)
    for isin, inf in P.info.items():
        if tipo_isin(isin) == "direito":
            dirs[isin[2:6]].append((inf["first"], isin))
    ev = []
    for isin, p in papel.items():
        for c in P.dm.get(isin, []):
            if "S" not in flag_tokens(c["flag"]):
                continue
            cand = [x for x in dirs.get(p["emissor"], []) if 0 <= P.cal.dist(c["data"], x[0]) <= 20 or
                    -5 <= P.cal.dist(c["data"], x[0]) <= 0]
            val, fonte = None, "cotahist:dismes ES"
            if cand:
                di = min(cand)[1]
                v = sorted(P.close[di].values())
                val = mediana(v)
                fonte += "; direito %s" % di
            ev.append({"isin": isin, "ticker": c["ticker"], "kind": "rights", "ex": c["data"], "pay": None, "value": val,
                       "factor": None, "ratio": None, "to_isin": None, "to_ticker": None, "status": "estimado",
                       "c1": 1, "c2": 1, "c3": 1, "c4": 0, "c5": None, "fontes": fonte,
                       "nota": "relação de subscrição não documentada: não aplicável no simulador sem 'ratio'",
                       "deslocado": 0, "usar": 0, "r_preco": c["r"], "flag": c["flag"], "rate_brapi": None,
                       "adj": None, "label": None, "chave": "dir|%s|%s" % (isin, c["data"])})
    return ev
