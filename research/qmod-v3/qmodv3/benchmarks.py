"""Benchmarks da seção 14.3 e métricas da seção 14.4 (especificação 3.0-rc6; definição fixada no registro em
"Fixado depois do registro da rc6 e antes de qualquer resultado"). Só biblioteca padrão.

Fluxos (iguais aos das estratégias e aos do motor da etapa 0, `etapa0/motor.py`, ParamsV21.inicio/fim/aporte): R$ 1.000
em cada fim de mês t de 29/06/2018 a 30/10/2026 (101 fins de mês), patrimônio inicial zero. W_t é o patrimônio depois
do aporte do mês: W_0 = C, W_{t+1} = W_t·(1 + r_{t+1}) + C, NAV⁻_t = W_t − C.

Benchmarks (cada um devolve uma lista de meses {t, r, W, W_pre, aporte, n, flags}; o 1º mês tem r = None):

- `benchmark_ew` (igual-ponderada point-in-time) e `benchmark_cap` (ponderada por valor de mercado): em cada fim de
  mês t, as empresas com `incluida` em `pit.universo(t)`, cada uma pelo instrumento negociado em t (`instrumento`, a
  classe ou unit de maior volume nos 63 pregões). Retorno total do fechamento de t ao do fim de mês seguinte
  (`retorno_empresa`): eventos com data-ex em (t, t1], no primeiro pregão a partir da data-ex, na ordem da seção 3.5
  (proventos e direitos, espécie, desdobramentos, trocas e incorporações), e saídas depois dos eventos do dia;
    * desdobramento/grupamento/bonificação: quantidade × fator;
    * dividendo e JCP: valor por ação de `pit.eventos` (eventos_sim), JCP × 0,85, estimados × 1 / 0,5 / 0 pelo cenário
      de valor, reinvestidos no fechamento da data-ex no próprio papel (último preço se não negociou nesse dia);
    * direitos: vendidos na data-ex pelo valor do carregador (estimados pelo cenário), reinvestidos como provento;
    * espécie: ações recebidas pela relação, mantidas até t1 pelo preço delas;
    * troca de código: posição passa ao novo ISIN pela relação;
    * incorporação em ações: ações da incorporadora pela relação documentada + o dinheiro por ação do próprio evento
      (`cash` de `pit.eventos`, via eventos_sim; a linha de dinheiro da base não chega mais como provento, o que antes
      fazia o dinheiro entrar duas vezes, uma como provento e outra por `saida_papel.dinheiro`), em CDI até t1;
      `saida_papel.dinheiro` só confere (flag `dinheiro_difere_saida_papel`);
    * saída da bolsa (`pit.saidas`): valor documentado, ou o último preço × fração do cenário-base da seção 3.6;
      o restante do mês em CDI (taxas dos dias úteis bancários em [saída, t1));
    * suspensa: último preço (qualquer CODBDI);
    * evento de quantidade não reconciliado (split_unknown, ou troca de código nao_reconciliado) em (t, t1]: a
      empresa-mês sai da média e é contada.
  Instrumento já extinto em t (o universo usa janelas de 252/63 pregões, que atrasam a saída): troca de código com
  data-ex até t e sem negócio do papel antigo depois dela -> segue o novo ISIN (seção 3.2, séries ligadas pelo ISIN);
  incorporação ou saída da bolsa com data até t -> fora da média do mês, contada (o retorno do evento já entrou no mês
  em que ele aconteceu). Sem custos e sem impostos.
- `benchmark_indice`: Ibovespa (`pit.ibov`) e IDIV (`macro.sqlite`, tabela idiv, pela conexão de pit), índices de
  retorno total da B3, nível no fim de mês.
- `benchmark_cdi`: Π(1 + taxa) dos dias úteis bancários em [t, t1) (`pit.cdi_taxas`, regra P18 / seção 9.1).
- `benchmark_exposicao` (D) e `mistura_estatica`: a partir da série de frações em ações de uma estratégia.

Toda função que mede desempenho chama `trava.checa_janela` com o intervalo; a amostra reservada (jul/2012–mai/2018)
nunca entra.

Métricas (`metricas`, `metricas_motor`, `excesso`): definições do relatório da v2.1 (bt/out/relatorio.md, "Métricas de
desempenho"; bt/src/analysis.py), para que os números sejam comparáveis.
"""
import bisect
import json
import math
import os
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta

AQUI = os.path.dirname(os.path.abspath(__file__))
V3 = os.path.dirname(AQUI)
PIPELINE = os.path.join(V3, "pipeline")
if PIPELINE not in sys.path:
    sys.path.insert(0, PIPELINE)
import trava  # noqa: E402

APORTE = 1000.0
INICIO, FIM = "2018-06-29", "2026-10-30"          # = etapa0/motor.py ParamsV21.inicio / fim
JCP_IR = 0.15
CENARIO_VALOR = {"base": 1.0, "50": 0.5, "zero": 0.0}
# seção 3.6, cenário-base sem documento: fração do último preço por motivo (= EXIT[...][0] de etapa0/motor.py)
SAIDA_BASE = {"voluntario": 1.0, "incorporacao": 1.0, "migracao": 1.0, "falencia": 0.0, "liquidacao": 0.0,
              "extincao": 0.0, "oficio": 0.0, "outros": 1.0}
PRIO = {"div": 0, "jcp": 0, "rights": 0, "inkind": 1, "split": 2, "split_unknown": 2, "convert": 3,
        "merger_shares": 3}
EPS = 1e-12


def _iso(d):
    if d is None:
        return None
    if isinstance(d, date):
        return d.isoformat()
    return str(d)[:10]


def _dt(s):
    return date.fromisoformat(_iso(s))


def checa(d0, d1, hash_modelo_final=None):
    """trava.checa_janela no intervalo [d0, d1] (levanta trava.AmostraReservada se cruzar jul/2012–mai/2018)."""
    return trava.checa_janela(_dt(d0), _dt(d1), hash_modelo_final)


# ====================================================================== fonte de dados
class FontePIT:
    """Adaptador fino de `pipeline/pit.PIT`: delega tudo a pit e acrescenta duas leituras pelas conexões abertas por pit
    (só leitura), que a API de pit não expõe: o dinheiro por ação das incorporações em ações (`saida_papel.dinheiro`) e
    o nível do IDIV (`macro.sqlite`, tabela idiv)."""

    def __init__(self, p):
        self.p = p
        self._din = None
        self._idiv = None
        self._idiv_d = None

    def __getattr__(self, k):
        return getattr(self.p, k)

    def dinheiro_incorporacao(self, isin, ex):
        """(dinheiro por ação, flag) da incorporação em ações do ISIN (saida_papel, tratamento merger_shares).
        flag: None | 'sem_linha' | 'data_diferente' | 'dinheiro_ausente'."""
        if self._din is None:
            self._din = {}
            for i, sess, din, rel in self.p.db_ev.execute(
                    "SELECT isin, sessao_saida, dinheiro, relacao FROM saida_papel WHERE tratamento='merger_shares'"):
                self._din[i] = (sess, din, rel)
        x = self._din.get(isin)
        if x is None:
            return 0.0, "sem_linha"
        sess, din, _ = x
        flag = None if (sess and sess == self.p.sessao_em_ou_depois(ex)) else "data_diferente"
        if din is None:
            return 0.0, "dinheiro_ausente"
        return float(din), flag

    def idiv(self, d):
        """(nível, marcado) do IDIV no pregão d; sem linha nesse dia, o último anterior, marcado."""
        if self._idiv is None:
            rows = self.p.db_macro.execute("SELECT data, nivel FROM idiv ORDER BY data").fetchall()
            self._idiv = dict(rows)
            self._idiv_d = [r[0] for r in rows]
        d = _iso(d)
        if d in self._idiv:
            return self._idiv[d], False
        i = bisect.bisect_left(self._idiv_d, d) - 1
        return (self._idiv[self._idiv_d[i]], True) if i >= 0 else (None, True)


# ====================================================================== auxiliares
def _fator_cdi(fonte, a, b):
    """Π(1 + taxa) dos dias úteis bancários em [a, b) (seção 9.1; mesma regra de pit.cdi_fator)."""
    if b <= a:
        return 1.0
    f = 1.0
    for _, r in fonte.cdi_taxas(a, b):
        f *= 1.0 + r
    return f


def _serie_patrimonio(datas, rets, aportes=None, flags=None, ns=None):
    """W_0 = C_0; W_k = W_{k-1}(1 + r_k) + C_k. rets[0] é ignorado (None)."""
    out, W = [], 0.0
    for k, t in enumerate(datas):
        c = APORTE if aportes is None else aportes[k]
        r = None if k == 0 else rets[k]
        pre = 0.0 if k == 0 else W * (1.0 + r)
        W = pre + c
        out.append({"t": t, "r": r, "W": W, "W_pre": pre, "aporte": c,
                    "n": None if ns is None else ns[k], "flags": {} if flags is None else flags[k]})
    return out


class _Indices:
    """Índices dos eventos e das saídas por pregão (primeiro pregão a partir da data), para a janela inteira."""

    def __init__(self, fonte, de, ate):
        self.ev_dia = defaultdict(list)
        self.term = defaultdict(list)          # isin -> trocas e incorporações (para o instrumento extinto em t)
        self.sem_isin = 0
        for e in fonte.eventos("2008-01-01", ate):
            if not e.get("isin"):
                self.sem_isin += 1
                continue
            s = fonte.sessao_em_ou_depois(e["ex"])
            if s is None:
                continue
            if e["kind"] in ("convert", "merger_shares"):
                self.term[e["isin"]].append((s, e))
            if s >= de:
                self.ev_dia[s].append(e)
        for v in self.ev_dia.values():
            v.sort(key=lambda e: PRIO.get(e["kind"], 9))
        for v in self.term.values():
            v.sort(key=lambda x: x[0])
        self.saida_dia = defaultdict(list)
        self.saida_isin = {}
        for k, x in fonte.saidas().items():
            isin = x.get("isin") or k
            if not x.get("data"):
                continue
            s = fonte.sessao_em_ou_depois(x["data"])
            if s is None:
                continue
            self.saida_isin[isin] = (s, x)
            self.saida_dia[s].append(dict(x, isin=isin))
        self.dias_ev = sorted(set(self.ev_dia) | set(self.saida_dia))


def instrumento_em(fonte, ind, isin, t):
    """Papel efetivamente mantido em t por quem tem `isin` (instrumento do universo em t).
    Devolve (isin_efetivo | None, flags). None: incorporada ou saída da bolsa até t (fora da média do mês)."""
    flags = []
    for _ in range(10):
        s = ind.saida_isin.get(isin)
        if s is not None and s[0] <= t:
            return None, flags + ["saida_antes_de_t"]
        ult = fonte.preco(isin, t)[1]
        cand = [(se, e) for se, e in ind.term.get(isin, ()) if se <= t and (ult is None or se > ult)]
        if not cand:
            return isin, flags
        se, e = cand[-1]
        if e["kind"] == "merger_shares":
            return None, flags + ["incorporada_antes_de_t"]
        if e.get("status") == "nao_reconciliado" or not e.get("to_isin"):
            return None, flags + ["troca_nao_reconciliada_antes_de_t"]
        isin = e["to_isin"]
        flags.append("troca_de_codigo_antes_de_t")
    return isin, flags


def retorno_empresa(fonte, ind, isin, t, t1, cenario="base", detalhe=False, excluir_qtd_estimada=False):
    """Retorno total de uma unidade de valor no papel `isin` do fechamento de t ao de t1 (ver o cabeçalho).
    excluir_qtd_estimada (sensibilidade, não é o caso-base, definida depois de ver os extremos do caso-base): empresa-mês
    com evento de quantidade estimado que muda a quantidade ou o papel (desdobramento, espécie, incorporação, ou troca de
    código com relação diferente de 1, todos com status estimado) fica fora da média. Trocas de código estimadas com
    relação 1 não entram (só o ISIN muda). Devolve {r (None = fora da média), excluida (motivo), flags (lista), passos (se detalhe)}."""
    mult = CENARIO_VALOR[cenario]
    flags, passos = [], []
    P0, d0 = fonte.preco(isin, t)
    if not P0:
        return {"r": None, "excluida": "sem_preco_em_t", "flags": flags}
    if d0 != t:
        flags.append("sem_negocio_em_t")
    cesta = {isin: 1.0 / P0}
    px_aux = {}                              # preço de recurso de papel recebido ainda sem negócio
    caixa, ult_dia = 0.0, t
    if detalhe:
        passos.append(("inicio", t, isin, P0, 1.0 / P0))

    def px(i, d):
        p = fonte.preco(i, d)[0]
        if p:
            return p
        if i in px_aux:
            if "preco_de_recurso" not in flags:
                flags.append("preco_de_recurso")
            return px_aux[i]
        return None

    a = bisect.bisect_right(ind.dias_ev, t)
    b = bisect.bisect_right(ind.dias_ev, t1)
    for d in ind.dias_ev[a:b]:
        evs = ind.ev_dia.get(d, ())
        sas = ind.saida_dia.get(d, ())
        if not any(cesta.get(e["isin"], 0.0) > EPS for e in evs) and \
                not any(cesta.get(x["isin"], 0.0) > EPS for x in sas):
            continue
        if caixa:
            caixa *= _fator_cdi(fonte, ult_dia, d)
        ult_dia = d
        prov = defaultdict(float)
        for e in evs:
            i, k = e["isin"], e["kind"]
            q = cesta.get(i, 0.0)
            if q <= EPS:
                continue
            est = e.get("status") != "comprovado"
            if est and "evento_estimado" not in flags:
                flags.append("evento_estimado")
            if est and (k in ("split", "inkind", "merger_shares") or
                        (k == "convert" and abs((e.get("ratio") or 1.0) - 1.0) > 1e-9)):
                flags.append("quantidade_estimada")
                if excluir_qtd_estimada:
                    return {"r": None, "excluida": "quantidade_estimada", "flags": flags, "evento": (d, i)}
            if k in ("div", "jcp"):
                v = q * (e.get("amount") or 0.0) * ((1 - JCP_IR) if k == "jcp" else 1.0) * (mult if est else 1.0)
                prov[i] += v
                flags.append("provento")
                if detalhe:
                    passos.append((k, d, i, e.get("amount"), e.get("status"), v))
            elif k == "rights":
                v = q * (e.get("ratio") or 0.0) * (e.get("value") or 0.0) * (mult if est else 1.0)
                prov[i] += v
            elif k == "split":
                cesta[i] = q * e["factor"]
                flags.append("desdobramento")
                if detalhe:
                    passos.append(("split", d, i, e["factor"], cesta[i]))
            elif k == "split_unknown":
                return {"r": None, "excluida": "nao_reconciliado", "flags": flags + ["nao_reconciliado"],
                        "evento": (d, i)}
            elif k in ("convert", "merger_shares", "inkind"):
                to, ratio = e.get("to_isin"), e.get("ratio") or 1.0
                if k == "convert" and e.get("status") == "nao_reconciliado":
                    return {"r": None, "excluida": "nao_reconciliado", "flags": flags + ["nao_reconciliado"],
                            "evento": (d, i)}
                if not to:
                    return {"r": None, "excluida": "evento_sem_destino", "flags": flags + ["evento_sem_destino"]}
                if not fonte.preco(to, d)[0]:
                    pi = px(i, d)
                    if pi and ratio:
                        px_aux[to] = pi / ratio
                cesta[to] = cesta.get(to, 0.0) + q * ratio
                if k != "inkind":
                    cesta[i] = 0.0
                if k == "merger_shares":
                    din = e.get("cash") or 0.0
                    caixa += q * din
                    flags.append("incorporacao")
                    ref, fl = fonte.dinheiro_incorporacao(i, e["ex"])
                    if fl and fl != "sem_linha":
                        flags.append("dinheiro_" + fl)
                    if abs(ref - din) > 1e-9:
                        flags.append("dinheiro_difere_saida_papel")
                elif k == "convert":
                    flags.append("troca_de_codigo")
                else:
                    flags.append("especie")
                if detalhe:
                    passos.append((k, d, i, to, ratio, q * ratio,
                                   (e.get("cash") or 0.0) if k == "merger_shares" else None))
        for i, v in prov.items():
            p = px(i, d)
            if cesta.get(i, 0.0) > EPS and p:
                cesta[i] += v / p
                if fonte.negocio(i, d) is None:
                    flags.append("reinvestido_ultimo_preco")
                if detalhe:
                    passos.append(("reinveste", d, i, v, p, cesta[i]))
            else:
                caixa += v
        for x in sas:
            i = x["isin"]
            q = cesta.get(i, 0.0)
            if q <= EPS:
                continue
            if x.get("valor_documentado") is not None:
                vps = x["valor_documentado"]
                flags.append("saida_documentada")
            else:
                vps = (px(i, d) or 0.0) * SAIDA_BASE.get(x.get("categoria"), SAIDA_BASE["outros"])
                flags.append("saida_cenario_base")
            caixa += q * vps
            cesta[i] = 0.0
            flags.append("saida")
            if detalhe:
                passos.append(("saida", d, i, x.get("categoria"), vps, q * vps))
    if caixa:
        caixa *= _fator_cdi(fonte, ult_dia, t1)
    V1 = caixa
    for i, q in cesta.items():
        if q <= EPS:
            continue
        p = px(i, t1)
        if p is None:
            return {"r": None, "excluida": "sem_preco_em_t1", "flags": flags}
        V1 += q * p
        if fonte.negocio(i, t1) is None:
            flags.append("ultimo_preco_em_t1")
    if detalhe:
        passos.append(("fim", t1, {i: (q, px(i, t1)) for i, q in cesta.items() if q > EPS}, caixa, V1))
    out = {"r": V1 - 1.0, "excluida": None, "flags": sorted(set(flags))}
    if detalhe:
        out["passos"] = passos
    return out


def painel_mes(fonte, ind, t, t1, cenario="base", com_mc=False, detalhe=False, excluir_qtd_estimada=False):
    """Uma linha por empresa incluída em U_t: cd, instrumento, instrumento efetivo, r, motivo de exclusão, flags e, com
    com_mc, o valor de mercado em t (pit.mc)."""
    linhas = []
    for cd, m in sorted(fonte.universo(t, detalhar=False).items(), key=lambda kv: str(kv[0])):
        if not m.get("incluida"):
            continue
        isin = m.get("instrumento")
        lin = {"cd": cd, "instrumento": isin, "ticker": m.get("ticker"), "grupo": m.get("grupo_instrumento")}
        ef, fl = instrumento_em(fonte, ind, isin, t) if isin else (None, ["sem_instrumento"])
        lin["efetivo"] = ef
        if ef is None:
            lin.update(r=None, excluida=fl[-1], flags=fl)
        else:
            res = retorno_empresa(fonte, ind, ef, t, t1, cenario, detalhe, excluir_qtd_estimada)
            lin.update(r=res["r"], excluida=res["excluida"], flags=fl + res["flags"])
            if detalhe:
                lin["passos"] = res.get("passos")
        if com_mc:
            x = fonte.mc(cd, t)
            lin["mc"] = x.get("mc") if x else None
            lin["mc_ident"] = x.get("identificacao") if x else None
        linhas.append(lin)
    return linhas


def _agrega(linhas, pesos):
    """(r do mês, n na média, contagens). pesos: 'ew' | 'cap'."""
    cont = Counter()
    rs, ws = [], []
    for x in linhas:
        cont["membros"] += 1
        if x["excluida"]:
            cont["excl_" + x["excluida"]] += 1
            continue
        if pesos == "cap":
            if x.get("mc_ident") == "nao_identificado":
                cont["excl_mc_nao_identificado"] += 1
                continue
            if not x.get("mc") or x["mc"] <= 0:
                cont["excl_mc_ausente"] += 1
                continue
            if x.get("mc_ident") == "hipotese":
                cont["mc_hipotese"] += 1
            w = x["mc"]
        else:
            w = 1.0
        for f in x["flags"]:
            cont[f] += 1
        rs.append(x["r"])
        ws.append(w)
    sw = sum(ws)
    r = sum(a * b for a, b in zip(rs, ws)) / sw if sw > 0 else 0.0
    if sw <= 0:
        cont["mes_sem_membros"] += 1
    return r, len(rs), dict(cont)


def meses(fonte, inicio=INICIO, fim=FIM):
    return fonte.fins_de_mes(inicio, fim)


def benchmark_universo(fonte, pesos="ew", cenario="base", inicio=INICIO, fim=FIM, paineis=None,
                       hash_modelo_final=None, excluir_qtd_estimada=False):
    """EW (pesos='ew') ou cap-weighted (pesos='cap') point-in-time. paineis: {t: linhas de painel_mes} já calculados
    (com mc para 'cap'); senão calcula. Devolve (série, paineis)."""
    ds = meses(fonte, inicio, fim)
    checa(ds[0], ds[-1], hash_modelo_final)
    ind = None
    paineis = {} if paineis is None else paineis
    rets, ns, fls = [None], [None], [{}]
    for t, t1 in zip(ds, ds[1:]):
        if t not in paineis:
            if ind is None:
                ind = _Indices(fonte, ds[0], ds[-1])
            paineis[t] = painel_mes(fonte, ind, t, t1, cenario, com_mc=(pesos == "cap"),
                                    excluir_qtd_estimada=excluir_qtd_estimada)
        r, n, c = _agrega(paineis[t], pesos)
        rets.append(r)
        ns.append(n)
        fls.append(c)
    return _serie_patrimonio(ds, rets, flags=fls, ns=ns), paineis


def benchmark_ew(fonte, cenario="base", **kw):
    return benchmark_universo(fonte, "ew", cenario, **kw)[0]


def benchmark_cap(fonte, cenario="base", **kw):
    return benchmark_universo(fonte, "cap", cenario, **kw)[0]


def benchmark_indice(fonte, nome="ibov", inicio=INICIO, fim=FIM, hash_modelo_final=None):
    """Índice de retorno total (nome 'ibov' -> fonte.ibov, 'idiv' -> fonte.idiv) no fim de cada mês."""
    ds = meses(fonte, inicio, fim)
    checa(ds[0], ds[-1], hash_modelo_final)
    f = getattr(fonte, nome)
    niv, fls = [], []
    for t in ds:
        v, marc = f(t)
        if v is None:
            raise ValueError("%s sem nível em %s" % (nome, t))
        niv.append(v)
        fls.append({"nivel": v, "marcado": bool(marc)})
    rets = [None] + [b / a - 1.0 for a, b in zip(niv, niv[1:])]
    return _serie_patrimonio(ds, rets, flags=fls)


def benchmark_cdi(fonte, inicio=INICIO, fim=FIM, hash_modelo_final=None):
    ds = meses(fonte, inicio, fim)
    checa(ds[0], ds[-1], hash_modelo_final)
    rets = [None] + [_fator_cdi(fonte, a, b) - 1.0 for a, b in zip(ds, ds[1:])]
    fls = [{}] + [{"dias_cdi": len(fonte.cdi_taxas(a, b))} for a, b in zip(ds, ds[1:])]
    return _serie_patrimonio(ds, rets, flags=fls)


def benchmark_exposicao(ew, cdi, frac, hash_modelo_final=None):
    """Benchmark de exposição (D, seção 14.3): r^D_t = f_{t-1}·r^EW_t + (1 − f_{t-1})·r^CDI_t, com f_{t-1} a fração em
    ações da estratégia no fim do mês anterior. frac: {t: fração} com todos os fins de mês da série menos o último."""
    ds = [x["t"] for x in ew]
    checa(ds[0], ds[-1], hash_modelo_final)
    if [x["t"] for x in cdi] != ds:
        raise ValueError("EW e CDI com datas diferentes")
    rets, fls = [None], [{}]
    for k in range(1, len(ds)):
        f = frac[ds[k - 1]]
        rets.append(f * ew[k]["r"] + (1.0 - f) * cdi[k]["r"])
        fls.append({"frac": f})
    return _serie_patrimonio(ds, rets, flags=fls)


def mistura_estatica(ew, cdi, frac=None, f_medio=None, hash_modelo_final=None):
    """Mistura estática (seção 14.3): f̄ em EW e 1 − f̄ em CDI, rebalanceada todo mês. f̄ = f_medio, ou a média das
    frações usadas por D (fins de mês t_0 .. t_{n−1})."""
    ds = [x["t"] for x in ew]
    if f_medio is None:
        fs = [frac[t] for t in ds[:-1]]
        f_medio = sum(fs) / len(fs)
    s = benchmark_exposicao(ew, cdi, {t: f_medio for t in ds[:-1]}, hash_modelo_final)
    for x in s[1:]:
        x["flags"]["f_medio"] = f_medio
    return s


# ====================================================================== métricas (definições da v2.1)
def _media(x):
    return sum(x) / len(x)


def _dp(x):
    """Desvio-padrão amostral (n − 1), como pandas .std() na v2.1."""
    if len(x) < 2:
        return float("nan")
    m = _media(x)
    return math.sqrt(sum((a - m) ** 2 for a in x) / (len(x) - 1))


def tir(fluxos):
    """TIR mensal anualizada por bisseção (como bt/src/analysis.py irr). fluxos: [(mês, valor)]."""
    def f(r):
        return sum(v / (1 + r) ** t for t, v in fluxos)
    lo, hi = -0.99, 1.0
    if f(lo) * f(hi) > 0:
        return float("nan")
    mid = lo
    for _ in range(200):
        mid = (lo + hi) / 2
        if f(lo) * f(mid) <= 0:
            hi = mid
        else:
            lo = mid
    return (1 + mid) ** 12 - 1


def excesso(a, b):
    """Excesso mensal de a sobre b nas datas comuns: média × 12, t = média/(dp/√n), erro de acompanhamento e acerto."""
    rb = {x["t"]: x["r"] for x in b if x["r"] is not None}
    d = [x["r"] - rb[x["t"]] for x in a if x["r"] is not None and x["t"] in rb]
    if len(d) < 2:
        return {"meses": len(d), "excesso_aa": float("nan"), "t": float("nan")}
    m, s = _media(d), _dp(d)
    te = s * math.sqrt(12)
    return {"meses": len(d), "excesso_aa": m * 12, "t": m / (s / math.sqrt(len(d))) if s > 0 else float("nan"),
            "te": te, "ir": m * 12 / te if te else float("nan"), "acerto": sum(1 for x in d if x > 0) / len(d)}


def metricas(serie, cdi_serie, bench=None, hash_modelo_final=None):
    """Métricas do relatório da v2.1 sobre uma série {t, r, W, W_pre, aporte}:
    TWR mensal r_t = NAV⁻_t / NAV⁺_{t−1} − 1 (já em `r`); CAGR = Π(1+r)^{12/n} − 1; volatilidade σ(r)√12 (amostral);
    Sharpe = média(r − r^CDI)/σ(r)·√12; queda máxima sobre Π(1+r) com base 1 antes do 1º mês; TIR do investidor com
    os aportes de t_0 a t_{n−1} e o patrimônio final NAV⁻ em t_n (= aportes até t_n e W⁺ em t_n); patrimônio final =
    NAV⁻ no último fim de mês (antes do último aporte, como na v2.1); W⁺ final também relatado. bench: série para o
    excesso (média × 12 e t)."""
    ds = [x["t"] for x in serie]
    checa(ds[0], ds[-1], hash_modelo_final)
    rr = [(x["t"], x["r"]) for x in serie if x["r"] is not None]
    r = [v for _, v in rr]
    cm = {x["t"]: x["r"] for x in cdi_serie}
    c = [cm[t] for t, _ in rr]
    n = len(r)
    tw = 1.0
    nivel, pico, dd = 1.0, 1.0, 0.0
    for v in r:
        tw *= 1 + v
        nivel *= 1 + v
        pico = max(pico, nivel)
        dd = min(dd, nivel / pico - 1)
    s = _dp(r)
    ex = [a - b for a, b in zip(r, c)]
    fluxos = [(k, -x["aporte"]) for k, x in enumerate(serie[:-1])] + [(len(serie) - 1, serie[-1]["W_pre"])]
    out = {"meses": n, "inicio": ds[0], "fim": ds[-1], "twr_total": tw - 1, "cagr": tw ** (12 / n) - 1,
           "vol": s * math.sqrt(12), "sharpe": _media(ex) / s * math.sqrt(12) if s > 0 else float("nan"),
           "maxdd": dd, "tir": tir(fluxos), "patrimonio_final": serie[-1]["W_pre"],
           "patrimonio_final_pos_aporte": serie[-1]["W"], "investido": sum(x["aporte"] for x in serie[:-1]),
           "investido_total": sum(x["aporte"] for x in serie)}
    if bench is not None:
        out["excesso"] = excesso(serie, bench)
    return out


def serie_motor(motor_log):
    """Série {t, r, W, W_pre, aporte} a partir de `Motor.log` (etapa0/motor.py). Em `_fim_de_mes`, o log é gravado
    depois de `K += aporte` e antes das execuções do próprio fim de mês: W do log = NAV⁺_t (depois do aporte, antes
    dos custos das ordens de t, que caem no mês seguinte). NAV⁻_t = W_t − aporte_t; r_t = NAV⁻_t / W_{t−1} − 1."""
    out = []
    for k, x in enumerate(motor_log):
        W, c = x["W"], x.get("aporte", APORTE)
        pre = W - c
        r = None if k == 0 or out[-1]["W"] == 0 else pre / out[-1]["W"] - 1
        out.append({"t": x["data"], "r": r, "W": W, "W_pre": pre, "aporte": c, "n": x.get("n"),
                    "flags": {"K": x.get("K"), "drec": x.get("drec")}})
    return out


def fracao_acoes_motor(motor_log):
    """Fração em ações no log do motor: (W − K − D^rec)/W. No log, K já tem o aporte de t e as ordens de t ainda não
    executaram (ver serie_motor): é a fração antes das compras do mês."""
    return {x["data"]: (x["W"] - x["K"] - x.get("drec", 0.0)) / x["W"] if x["W"] else 0.0 for x in motor_log}


def metricas_motor(motor_log, cdi_serie, bench=None, hash_modelo_final=None):
    return metricas(serie_motor(motor_log), cdi_serie, bench, hash_modelo_final)


# ====================================================================== execução sobre a base real
def contagens(paineis, pesos="ew"):
    """Contagens do período: membros por mês, empresas-mês na média e fora dela por motivo, saídas, incorporações."""
    tot = Counter()
    por_mes = []
    for t in sorted(paineis):
        r, n, c = _agrega(paineis[t], pesos)
        por_mes.append((t, c.get("membros", 0), n))
        tot.update(c)
    return {"total": dict(tot), "por_mes": por_mes}


def _resumo(m):
    keys = ("meses", "cagr", "vol", "sharpe", "maxdd", "tir", "patrimonio_final", "patrimonio_final_pos_aporte",
            "investido")
    out = {k: m[k] for k in keys}
    if "excesso" in m:
        out["excesso_aa"], out["excesso_t"] = m["excesso"]["excesso_aa"], m["excesso"]["t"]
    return out


def extremos(fonte, paineis, lim=0.5):
    """Empresas-mês da EW do caso-base com |r| > lim (rc6, antes da etapa 0: varredura de erros de eventos; antes o
    critério era r > 100% ou r < −60%). Cada item: [t, ticker, r, flags, t1, eventos do papel efetivo com data-ex em
    (t, t1] (data-ex, tipo, status, valor/fator/relação, destino, dinheiro), saídas do papel em (t, t1]]."""
    ds = sorted(paineis)
    prox = dict(zip(ds, ds[1:] + [None]))
    tudo = meses(fonte)
    seg = dict(zip(tudo, tudo[1:]))
    sai = {}
    for k, x in fonte.saidas().items():
        sai[x.get("isin") or k] = x
    out = []
    for t in ds:
        t1 = seg.get(t) or prox.get(t)
        for x in paineis[t]:
            if x["r"] is None or abs(x["r"]) <= lim:
                continue
            i = x.get("efetivo")
            de = (_dt(t) + timedelta(days=1)).isoformat()
            evs = [[e["ex"], e["kind"], e.get("status"),
                    e.get("amount") if e["kind"] in ("div", "jcp") else e.get("factor") if e["kind"] == "split"
                    else e.get("value") if e["kind"] == "rights" else e.get("ratio"),
                    e.get("to_ticker"), e.get("cash")] for e in fonte.eventos(de, t1) if e.get("isin") == i]
            s = sai.get(i)
            sas = [[s.get("data"), s.get("categoria"), s.get("valor_documentado")]] if s and s.get("data") and \
                t < s["data"] <= t1 else []
            out.append([t, x["ticker"], x["r"], x["flags"], t1, evs, sas])
    return sorted(out, key=lambda z: (z[0], z[1]))


def rodar(saida_json=None):
    """Roda todos os benchmarks no período de desenvolvimento e imprime a tabela. Devolve o dicionário de resultados."""
    import time
    from pit import PIT
    ver = trava.checa_liberacao()
    t0 = time.time()
    p = PIT()
    f = FontePIT(p)
    cap, pain = benchmark_universo(f, "cap", "base")                 # painel com o valor de mercado em t
    ew = benchmark_universo(f, "ew", "base", paineis=pain)[0]         # mesmo painel, pesos iguais
    ew50 = benchmark_universo(f, "ew", "50")[0]
    ew0 = benchmark_universo(f, "ew", "zero")[0]
    ewq, pain_q = benchmark_universo(f, "ew", "base", excluir_qtd_estimada=True)
    pp = PIT(momento_pagamento="presumido")
    fp = FontePIT(pp)
    ewp = benchmark_universo(fp, "ew", "base")[0]
    ibov = benchmark_indice(f, "ibov")
    idiv = benchmark_indice(f, "idiv")
    cdi = benchmark_cdi(f)
    series = {"EW PIT (base)": ew, "EW PIT (estimados 50%)": ew50, "EW PIT (estimados zero)": ew0,
              "EW PIT (pagamento presumido)": ewp, "EW PIT (sem qtd. estimada)": ewq, "Cap PIT (base)": cap, "Ibovespa": ibov, "IDIV": idiv, "CDI": cdi}
    res = {"versao": ver, "momento_presumido_efetivo": pp.momento_pagamento_efetivo,
           "metricas": {k: _resumo(metricas(s, cdi, bench=ew if k != "EW PIT (base)" else None))
                        for k, s in series.items()},
           "contagens_ew": contagens(pain, "ew"), "contagens_cap": contagens(pain, "cap"),
           "contagens_ew_sem_qtd_estimada": contagens(pain_q, "ew"),
           "extremos": extremos(f, pain),
           "series": {k: [{"t": x["t"], "r": x["r"], "W": x["W"], "n": x["n"]} for x in s] for k, s in series.items()},
           "segundos": time.time() - t0}
    print("versão", ver, "| %.0fs" % res["segundos"])
    print("%-30s %6s %8s %7s %7s %8s %8s %12s %9s %6s" % ("benchmark", "meses", "CAGR", "vol", "Sharpe", "maxDD",
                                                           "TIR", "pat. final", "exc.EW", "t"))
    for k, m in res["metricas"].items():
        print("%-30s %6d %8.4f %7.4f %7.3f %8.4f %8.4f %12.2f %9s %6s" % (
            k, m["meses"], m["cagr"], m["vol"], m["sharpe"], m["maxdd"], m["tir"], m["patrimonio_final"],
            "%.4f" % m["excesso_aa"] if "excesso_aa" in m else "-", "%.2f" % m["excesso_t"] if "excesso_t" in m else "-"))
    if saida_json:
        with open(saida_json, "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=1, default=str)
    return res


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "rodar":
        rodar(sys.argv[2] if len(sys.argv) > 2 else None)
    else:
        print(__doc__)
