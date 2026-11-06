"""Sinais e estratégia da QMOD v3 (especificação 3.0-rc5 + emenda rc6 da revisão externa 7) sobre a camada PIT.

Só biblioteca padrão (Python 3.10+). Os dados vêm só de `pipeline/pit.py` (e de `eventos_sim` através dele); cada
leitura recebe t e só vê o que se sabia em t. Nada aqui calcula retorno, benchmark ou desempenho: a única série de
preços usada é a da trava de confirmação e dos pesos pelo inverso da volatilidade (insumos de sinal, seção 7 e 12.1),
e `monta_mercado` chama `trava.checa_janela` antes de montar qualquer insumo de simulação. Proventos por ação
(eventos) entram só na série de retorno total da trava e da volatilidade, e só os comprovados (decisão da coordenação
que especializa o item 3 da emenda rc6); nos demais sinais, proventos vêm só do DFC.

API:
    cfg = Config.etapa1()                       # ou Config(...), Config.completo(), configs_etapa(...)
    S = Sinais(pit, cfg)
    painel = S.mes("2019-06-28", extras={...})  # Painel: fichas por empresa, notas, elegíveis, motivos
    L = selecao(painel, prev_cds, cfg)          # lista-alvo (seção 8), por código CVM
    strategy = estrategia(cfg, pit)             # callable strategy(dia, sim) -> dict para qmodv3.sim.Sim
    market = monta_mercado(pit, d0, d1)         # insumos de Sim (chama trava.checa_janela)

Fórmulas reutilizadas: qmodv3.valuation (taxas, WACC, VC⁰, VCᵍ, MS, valuation reverso, bloqueio do experimento 8,
estresse, Blume e disparo da trava), qmodv3.scoring (winsorização, percentil no grupo, dimensões, Q, V) e
qmodv3.selection (nota composta, lista com permanência, grupo econômico).
"""
import bisect
import datetime
import math
import os
import statistics
import sys
from dataclasses import dataclass, field, replace

AQUI = os.path.dirname(os.path.abspath(__file__))
V3 = os.path.dirname(AQUI)
_PIPE = os.path.join(V3, "pipeline")
if _PIPE not in sys.path:
    sys.path.insert(0, _PIPE)
if V3 not in sys.path:
    sys.path.insert(0, V3)

from qmodv3 import valuation as va  # noqa: E402
from qmodv3 import scoring as sc  # noqa: E402
from qmodv3 import selection as se  # noqa: E402

# ====================================================================== constantes de classificação
# O mesmo setor CVM aparece com duas grafias (abreviada e por extenso) no mesmo mês; unificadas (relatório, I3).
SETOR_ALIAS = {
    "Const. Civil, Mat. Const. e Decoração": "Construção Civil, Mat. Constr. e Decoração",
    "Máqs., Equip., Veíc. e Peças": "Máquinas, Equipamentos, Veículos e Peças",
}
REGULADOS = {"Energia Elétrica", "Saneamento, Serv. Água e Gás", "Serviços Transporte e Logística", "Telecomunicações"}
COMMODITIES = {"Extração Mineral", "Petróleo e Gás", "Metalurgia e Siderurgia", "Papel e Celulose",
               "Petroquímicos e Borracha", "Agricultura (Açúcar, Álcool e Cana)"}
FINANCEIROS = {"Bancos", "Arrendamento Mercantil", "Bolsas de Valores/Mercadorias e Futuros", "Crédito Imobiliário",
               "Factoring", "Intermediação Financeira", "Securitização de Recebíveis", "Seguradoras e Corretoras",
               "Cooperativas"}

# Grupos econômicos iniciais da seção 8 (códigos CVM). (nome, empresas, válido a partir de, válido até (exclusive)).
GRUPOS = (
    ("itausa_itau", frozenset({7617, 19348}), None, None),
    ("bradespar_vale", frozenset({18724, 4170}), None, None),
    ("gerdau", frozenset({8656, 3980}), None, None),
    ("cosan", frozenset({19836, 17450, 25127, 25917, 23230}), None, None),   # Cosan, Rumo, Compass, Raízen (S.A. e Energia)
    ("bb", frozenset({1023, 23159}), None, None),
    ("simpar", frozenset({25003, 24716, 23825, 25828}), None, None),         # Simpar, Vamos, Movida (part. e locação)
    ("petrobras_br", frozenset({9512, 24295}), None, "2019-07-01"),          # BR Distribuidora antes de jul/2019
    ("eletrobras", frozenset({2437, 15784}), None, None),                    # Eletrobras (Axia), Eletropar
)

# Métricas de qualidade: (nome, maior é melhor, mínimo de observações). A essencial é a primeira; uma tupla é a
# essencial com alternativa (conta como uma métrica). Financeiras têm nomes próprios (prefixo f_): são ranqueadas só
# entre financeiras, inclusive no recurso a "todas as empresas com a métrica".
DIM_NF = {
    "D1": (("roic",), ("lb_ativo",), ("dp_roic",)),
    "D2": ((("fco_lucro", "accruals"),), ("caixa_ebitda_3a",)),
    "D3": (("dl_ebitda",), ("cobertura",), ("liquidez_cp",), ("frac_lucro",)),
    "D4": (("cresc_receita_ps",), ("cresc_lpa",), ("delta_roic",), ("delta_margem",)),
    "D5": (("emissao",), ("ret_incremental",), ("anos_proventos",), ("distrib_excesso",)),
}
DIM_FIN = {
    "D1": (("f_roe",), ("f_rote",), ("f_dp_roe",)),
    "D2": (("f_frac_lucro",), ("f_dp_cresc_lucro",)),
    "D3": (("f_pl_ativo",),),
    "D4": (("f_cresc_pl_ps",), ("f_delta_roe",)),
    "D5": (("f_emissao",), ("f_anos_proventos",)),
}
MENOR_MELHOR = {"dp_roic", "accruals", "dl_ebitda", "emissao", "distrib_excesso", "f_dp_roe", "f_dp_cresc_lucro",
                "f_emissao"}
V_NF = ("ey", "cf3_mc", "ebit_ev", "dy")
V_FIN = ("f_ey", "f_pl_mc", "f_dy")
DIMS = ("D1", "D2", "D3", "D4", "D5")
J_CODIGOS = ("J1", "J2a", "J2b_repetida", "J3", "J4", "J5", "J6", "J7", "J8", "J9")


# ====================================================================== configuração
@dataclass(frozen=True)
class Config:
    """Chaves de camada e parâmetros das seções 12.1 e 13.1. Valores-padrão = etapa 1 (base)."""
    nome: str = "etapa1"
    # Q (seção 5): dimensões ativas e pesos (vizinhos 0,5/1,5 das etapas 2a–2c)
    dims_ativas: tuple = ("D1", "D3")
    pesos_dim: tuple = ()                      # ((dim, peso), ...); ausente = 1
    # seleção (seção 8): N=None = todas as elegíveis; 40, 20 e vizinhos 30, 50, 15, 25
    N: object = None
    q_entrada: float = 0.50
    q_saida: float = 0.40
    peso_q: float = 0.6
    v_min: float = 0.20
    # pesos (seção 9.2, etapa 4)
    pesos: str = "iguais"                      # iguais | inv_vol
    janela_vol: int = 252                      # vizinhos 126 e 504
    # trava de confirmação (seção 7, etapa 5)
    trava: bool = False
    trava_limiar: float = math.log(0.75)       # vizinhos ln(0,80) e ln(0,70)
    trava_janela: int = 63
    beta_janela: int = 252
    beta_min_obs: int = 120
    trava_retorno_total: bool = True           # retorno total com proventos comprovados (coordenação, rc6)
    trava_origem: object = "2017-05-31"        # início da reconstrução do estado da trava (insumo de sinal)
    # reserva (seção 9.5, etapa 6): A sem reserva, B calendário, C gatilhos
    reserva: str = "A"
    etapas: tuple = ((0.15, 0.20), (0.25, 0.25), (0.35, 0.25), (0.45, 0.30))
    ms_extras: bool = True                     # rc5: sempre; False só na comparação informativa da etapa 7
    mu: float = 0.20
    mu_commodities: float = 0.30
    # experimento 8 (seção 6.3)
    bloqueio_absoluto: bool = False
    g_cap_real: float = 0.06                   # vizinhos 0,04 e 0,08
    # taxas (seção 6.3); k ± 2 p.p. desloca k_e e k_d
    k_desloc: float = 0.0
    erp: float = 0.05
    spread: float = 0.02
    aliquota: float = 0.34
    g_real: float = 0.02
    # filtro J (seção 4) e estresse (seção 9.6)
    j4: float = 4.0
    j4_regulados: float = 5.5
    j5: float = 1.0
    j5_base: str = "c"                         # c (rc6, decisão do autor): juros pagos (DFC), com a regra j5_regra;
    #                                            d: resultado financeiro 3.06 líquido (análise complementar);
    #                                            a: |3.06.02| bruta; b: 3.06.02 sem câmbio/deriv. (medição)
    j5_regra: str = "rc6"                      # "rc6": regra da seção 4 da rc6 para c (limite pela bruta; senão
    #                                            inconclusivo, com trava de compras); "medicao": fallback de j5_fallback
    j5_fallback: str = "a"                     # só com j5_regra="medicao": "a" (usa a bruta, marcada) | "nenhum"
    j7: float = 0.05
    # normalização (seção 5)
    min_grupo: int = 8
    janela_anos: int = 8
    janela_norm: int = 5
    permite_itr_comparativo: bool = True       # seção 3.3: coluna comparativa na falta do ITR anterior (marcada)
    # execução (seções 11 e 13.1)
    custo: float = 0.0015
    aporte: float = 1000.0

    # ------------------------------------------------------------- presets
    @classmethod
    def etapa1(cls, **kw):
        return cls(**kw)

    @classmethod
    def completo(cls, **kw):
        """Todas as camadas ligadas (para a construção de sinais e as contagens)."""
        base = dict(nome="completo", dims_ativas=DIMS, trava=True, reserva="C")
        base.update(kw)
        return cls(**base)

    def pesos_dict(self):
        return dict(self.pesos_dim)

    def mu_de(self, commodity):
        return self.mu_commodities if commodity else self.mu


def configs_etapa(corrente, etapa):
    """[(rótulo, Config)] da camada da etapa (seção 12.1) e dos seus vizinhos, a partir do modelo corrente."""
    c, out = corrente, []
    if etapa in ("2a", "2b", "2c"):
        d = {"2a": "D2", "2b": "D4", "2c": "D5"}[etapa]
        ativ = tuple(x for x in DIMS if x in set(c.dims_ativas) | {d})
        out.append(("camada", replace(c, nome="etapa" + etapa, dims_ativas=ativ)))
        for w in (0.5, 1.5):
            pd = dict(c.pesos_dim)
            pd[d] = w
            out.append(("peso_%s_%.1f" % (d, w), replace(c, nome="etapa%s_w%.1f" % (etapa, w), dims_ativas=ativ,
                                                         pesos_dim=tuple(sorted(pd.items())))))
    elif etapa == "3a":
        out += [("camada", replace(c, nome="etapa3a", N=40))] + \
               [("N_%d" % n, replace(c, nome="etapa3a_N%d" % n, N=n)) for n in (30, 50)]
    elif etapa == "3b":
        out += [("camada", replace(c, nome="etapa3b", N=20))] + \
               [("N_%d" % n, replace(c, nome="etapa3b_N%d" % n, N=n)) for n in (15, 25)]
    elif etapa == "4":
        out += [("camada", replace(c, nome="etapa4", pesos="inv_vol", janela_vol=252))] + \
               [("janela_%d" % j, replace(c, nome="etapa4_j%d" % j, pesos="inv_vol", janela_vol=j)) for j in (126, 504)]
    elif etapa == "5":
        out += [("camada", replace(c, nome="etapa5", trava=True))] + \
               [("limiar_%.2f" % x, replace(c, nome="etapa5_%.2f" % x, trava=True, trava_limiar=math.log(x)))
                for x in (0.80, 0.70)]
    elif etapa == "6":
        out.append(("camada", replace(c, nome="etapa6", reserva="C", ms_extras=True)))
        for dlt in (-0.05, 0.05):
            tiers = tuple((round(a + dlt, 4), f) for a, f in c.etapas)
            out.append(("etapas_%+.2f" % dlt, replace(c, nome="etapa6_et%+.2f" % dlt, reserva="C", etapas=tiers)))
        for dlt in (-0.10, 0.10):
            out.append(("mu_%+.2f" % dlt, replace(c, nome="etapa6_mu%+.2f" % dlt, reserva="C",
                                                  mu=c.mu + dlt, mu_commodities=c.mu_commodities + dlt)))
    elif etapa == "6B":
        out.append(("B", replace(c, nome="etapa6_B", reserva="B")))
    elif etapa == "7":
        out.append(("informativa", replace(c, nome="etapa7_sem_ms", reserva="C", ms_extras=False)))
    elif etapa == "8":
        out += [("camada", replace(c, nome="etapa8", bloqueio_absoluto=True, g_cap_real=0.06))] + \
               [("gcap_%.2f" % g, replace(c, nome="etapa8_g%.2f" % g, bloqueio_absoluto=True, g_cap_real=g))
                for g in (0.04, 0.08)]
    elif etapa == "k":
        out += [("k_%+.2f" % k, replace(c, nome="k%+.2f" % k, k_desloc=k)) for k in (-0.02, 0.02)]
    else:
        raise ValueError(etapa)
    return out


def params_sim(cfg, **kw):
    """Params de qmodv3.sim a partir da Config (reserva A/B/C, etapas, custo, V mínimo, aporte)."""
    from qmodv3.sim import Params
    modo = {"A": "none", "B": "calendar", "C": "trigger"}[cfg.reserva]
    base = dict(reserve_mode=modo, tiers=cfg.etapas, cost=cfg.custo, v_min=cfg.v_min, aporte=cfg.aporte)
    base.update(kw)
    return Params(**base)


# ====================================================================== utilidades
def iso(d):
    if d is None:
        return None
    if isinstance(d, (datetime.date, datetime.datetime)):
        return d.strftime("%Y-%m-%d")
    return str(d)[:10]


def _d(s):
    return datetime.date.fromisoformat(iso(s))


def _mais(s, dias):
    return (_d(s) + datetime.timedelta(days=dias)).isoformat()


def _anos_antes(s, n):
    d = _d(s)
    try:
        return d.replace(year=d.year - n).isoformat()
    except ValueError:
        return d.replace(year=d.year - n, day=28).isoformat()


def _num(x):
    if x is None:
        return None
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(x) or math.isinf(x) else x


def _media(v):
    return sum(v) / len(v) if v else None


def _mediana(v):
    return statistics.median(v) if v else None


def _clip(x, a, b):
    return None if x is None else min(max(x, a), b)


def setor_normalizado(s):
    if s is None:
        return None
    return SETOR_ALIAS.get(s, s)


def macro_de(setor):
    if setor is None:
        return None
    if setor in FINANCEIROS:
        return "financeiras"
    if setor in REGULADOS:
        return "reguladas"
    if setor in COMMODITIES:
        return "commodities"
    return "demais"


def grupos_em(t, tabela=GRUPOS):
    t = iso(t)
    out = {}
    for nome, cds, ini, fim in tabela:
        if (ini is None or ini <= t) and (fim is None or t < fim):
            for cd in cds:
                out[cd] = nome
    return out


def identificacao_derivada(mc):
    """Diagnóstico (não decide nada): a classe da emenda rc6 que o `pit.mc` atual implicaria, pelas fontes de preço
    de cada classe. nao_identificado: nenhum instrumento negociou em 21 pregões (todas as classes com preço defasado
    ou sem preço); hipotese: alguma classe sem preço próprio em 21 pregões e outra fonte negociada (unit ou outra
    classe); proprio: todas com preço próprio."""
    if not mc or mc.get("mc") is None:
        return "nao_identificado"
    fontes = {x.get("fonte") for x in (mc.get("partes") or {}).values()}
    if not fontes or fontes <= {"defasado", "sem_preco"}:
        return "nao_identificado"
    return "proprio" if fontes == {"proprio"} else "hipotese"


def _r(v, motivo):
    """(valor, motivo da ausência)."""
    return (v, None) if v is not None else (None, motivo)


# ====================================================================== sinais
class Sinais:
    """Calcula, em cada fim de mês t, as fichas de todas as empresas de U_t (e das `extras`), as notas relativas, a
    cobertura, os elegíveis e o motivo de cada exclusão. Estado: só a trava de confirmação (reconstruída de
    `cfg.trava_origem` em diante, mês a mês, de modo determinístico)."""

    def __init__(self, pit, cfg=None):
        self.p = pit
        self.cfg = cfg or Config()
        if not hasattr(pit, "financeiro_ttm"):          # acessor ainda não anexado a pit.py: o mesmo código, à parte
            import pit_financeiro
            pit_financeiro.instala(type(pit))
        self._den_cob = {}
        self._univ = {}
        self._anuais = {}
        self._n = {}
        self._ib = None
        self._steps = {}
        self._splits = None
        self._prov = None
        self._eps = {}
        self._trava = {}            # limiar -> {fim de mês: {cd: estado}}
        self._fichas = {}

    # ------------------------------------------------------------------ dados básicos
    def universo(self, t):
        t = iso(t)
        if t not in self._univ:
            self._univ[t] = self.p.universo(t)
        return self._univ[t]

    def _anual(self, cd, t):
        """{ano: leitura} dos exercícios L−janela..L conhecidos em t (pit.anual) e L."""
        k = (cd, t)
        if k not in self._anuais:
            L = self.p.ultimo_exercicio(cd, t)
            out = {}
            if L is not None:
                for a in range(L - self.cfg.janela_anos, L + 1):
                    x = self.p.anual(cd, a, t)
                    if x is not None:
                        out[a] = x
            self._anuais[k] = (L, out)
        return self._anuais[k]

    def _balanco_ref(self, cd, t, dref, basis=None):
        """Balanço do documento com dt_refer a até 7 dias de `dref`, recebido antes de t (mesma base, se houver)."""
        alvo = _d(dref)
        cands = [d for d in self.p.documentos(cd, t) if abs((_d(d["dt_refer"]) - alvo).days) <= 7]
        if not cands:
            return None
        cands.sort(key=lambda d: (d.get("basis") == basis, d["doc"] == "DFP", d["dt_receb"]))
        d = cands[-1]
        it = self.p._itens_cd(cd).get(d["id"], {})
        out = {k[0]: v for k, v in it.items() if k[1] == "saldo"}
        out["_dt_refer"] = d["dt_refer"]
        return out

    def _ipca_mes(self, mes, t):
        """Número-índice do mês `mes` se já divulgado em t."""
        u = self.p.ipca(t)
        if u is None or mes > u["mes"]:
            return None
        return self.p.ipca_mes(mes)

    # ------------------------------------------------------------------ ações em circulação comparáveis
    def _split_eventos(self):
        if self._splits is None:
            por = {}
            for e in self.p.eventos("2000-01-01", "2099-12-31"):
                if e["kind"] in ("split", "split_unknown") and e.get("isin"):
                    por.setdefault(e["isin"], []).append(e)
            for v in por.values():
                v.sort(key=lambda e: e["ex"])
            self._splits = por
        return self._splits

    def _fator_classes(self, cd, d0, d1):
        """Fator de desdobramento por classe (ON, PN) com data-ex em (d0, d1]; None se houver evento não reconciliado."""
        f = {"ON": 1.0, "PN": 1.0}
        for isin in self.p.isins_cd.get(cd, ()):
            g = self.p.papel.get(isin, {}).get("grupo")
            if g not in f:
                continue
            for e in self._split_eventos().get(isin, ()):
                if d0 < e["ex"] <= d1:
                    if e["kind"] == "split_unknown":
                        return None
                    f[g] *= e["factor"]
        return f

    def _n_em(self, cd, d):
        k = (cd, d)
        if k not in self._n:
            self._n[k] = self.p.acoes_circulacao(cd, d)
        return self._n[k]

    def acoes_comparaveis(self, cd, d, t):
        """Ações em circulação conhecidas em d (<= t), em unidades de t (desdobramentos com data-ex em (d, t])."""
        n = self._n_em(cd, d)
        if n is None:
            return None, "sem_leitura_de_acoes"
        f = self._fator_classes(cd, d, t)
        if f is None:
            return None, "evento_qtd_nao_reconciliado"
        tot = n["on"] * f["ON"] + n["pn"] * f["PN"]
        return (tot if tot > 0 else None), (None if tot > 0 else "acoes_zero")

    # ------------------------------------------------------------------ preços: só para a trava e a volatilidade
    def _ibov(self):
        if self._ib is None:
            self._ib = [self.p.ibov(d)[0] for d in self.p.sess]
        return self._ib

    def _prov_eventos(self):
        """Dividendos e JCP por ISIN (data-ex, valor por ação documentado, status), só para a série de retorno total."""
        if self._prov is None:
            por = {}
            for e in self.p.eventos("2000-01-01", "2099-12-31"):
                if e["kind"] in ("div", "jcp") and e.get("isin"):
                    por.setdefault(e["isin"], []).append(e)
            for v in por.values():
                v.sort(key=lambda e: e["ex"])
            self._prov = por
        return self._prov

    def _passos(self, isin):
        """Passos de log-retorno entre negócios consecutivos do ISIN (qualquer CODBDI): fator (P_k·f + D)/P_{k−1}, com f
        o fator de desdobramentos/bonificações e D a soma dos dividendos e JCP **comprovados** (valor bruto por ação
        antes do evento de quantidade) com data-ex no intervalo: retorno total, como o Ibovespa (coordenação, rc6).
        Proventos estimados não entram: a queda do preço na data-ex fica sem ajuste e o passo é marcado. Com
        `cfg.trava_retorno_total=False`, só desdobramentos. [(pregão, pregão anterior com negócio, passo ou None,
        marca)], cada passo só com dados das suas duas datas."""
        if isin not in self._steps:
            s = self.p._serie(isin)
            out = []
            if s is not None:
                ev = self._split_eventos().get(isin, [])
                exs = [e["ex"] for e in ev]
                pv = self._prov_eventos().get(isin, []) if self.cfg.trava_retorno_total else []
                pxs = [e["ex"] for e in pv]
                prev_i, prev_p = None, None
                for i, px in zip(s["i"], s["p"]):
                    if math.isnan(px) or px <= 0:
                        continue
                    if prev_i is not None:
                        a, b = self.p.sess[prev_i], self.p.sess[i]
                        f, ok, dv, marca = 1.0, True, 0.0, None
                        for k in range(bisect.bisect_right(exs, a), bisect.bisect_right(exs, b)):
                            if ev[k]["kind"] == "split_unknown":
                                ok = False
                            else:
                                f *= ev[k]["factor"]
                        for k in range(bisect.bisect_right(pxs, a), bisect.bisect_right(pxs, b)):
                            if pv[k].get("status") == "comprovado" and pv[k].get("amount"):
                                dv += pv[k]["amount"]
                            else:
                                marca = "provento_estimado_sem_ajuste"
                        out.append((i, prev_i, math.log((px * f + dv) / prev_p) if ok else None, marca))
                    prev_i, prev_p = i, px
            self._steps[isin] = out
        return self._steps[isin]

    def residuo(self, isin, t, limiar=None):
        """Trava (seção 7): ε = ln(1+R_63) − β ln(1+R_IBOV,63), β de Blume da regressão diária de 252 pregões que
        termina 63 pregões antes de t. Retorno total (proventos comprovados reinvestidos na data-ex; ver _passos); a
        regressão usa a mesma série. A ficha marca proventos estimados na janela de 63 pregões e na do β."""
        limiar = self.cfg.trava_limiar if limiar is None else limiar
        k = (isin, iso(t), limiar)
        if k in self._eps:
            return self._eps[k]
        cfg, out = self.cfg, None
        st = self.p.sessao_ate(t)
        if isin and st is not None:
            jt = self.p.sidx[st]
            ps = self._passos(isin)
            idx = [x[0] for x in ps]
            ib = self._ibov()
            j_end = jt - cfg.trava_janela
            a = bisect.bisect_left(idx, j_end - cfg.beta_janela + 1)
            b = bisect.bisect_right(idx, j_end)
            xs, ys = [], []
            est_beta = 0
            for i, ip, r, mc in ps[a:b]:
                if r is not None and ip == i - 1 and ib[i] and ib[ip]:
                    xs.append(math.log(ib[i] / ib[ip]))
                    ys.append(r)
                    est_beta += mc is not None
            out = {"n_obs": len(xs), "retorno_total": self.cfg.trava_retorno_total,
                   "proventos_estimados_beta": est_beta}
            # retorno de 63 pregões: do último negócio até jt−63 ao último negócio até jt
            e = bisect.bisect_right(idx, jt) - 1
            s0 = bisect.bisect_right(idx, jt - cfg.trava_janela) - 1
            if len(xs) >= cfg.beta_min_obs and e >= 0 and s0 >= 0 and jt - ps[e][0] <= 10:
                mx, my = _media(xs), _media(ys)
                vx = sum((x - mx) ** 2 for x in xs)
                if vx > 0:
                    bh = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / vx
                    seg = ps[s0 + 1:e + 1]
                    out["proventos_estimados_r63"] = sum(1 for x in seg if x[3] is not None)
                    if all(x[2] is not None for x in seg):
                        ri = sum(x[2] for x in seg)
                        i0, i1 = ps[s0][0], ps[e][0]
                        rm = math.log(ib[i1] / ib[i0])
                        beta = va.blume(bh)
                        eps = ri - beta * rm
                        out.update(beta_hat=bh, beta=beta, ln_ri=ri, ln_rm=rm, eps=eps,
                                   dispara=va.guard_trigger(math.exp(ri) - 1, math.exp(rm) - 1, bh, limiar),
                                   de=self.p.sess[i0], ate=self.p.sess[i1])
                    else:
                        out["motivo"] = "evento_qtd_nao_reconciliado_na_janela"
                else:
                    out["motivo"] = "ibov_sem_variancia"
            else:
                out["motivo"] = "historico_insuficiente" if len(xs) < cfg.beta_min_obs else "sem_negocio_recente"
        self._eps[k] = out
        return out

    def volatilidade(self, isin, t, janela=None):
        """Desvio-padrão dos passos de log-retorno (a série da trava) nos `janela` pregões até t."""
        janela = janela or self.cfg.janela_vol
        st = self.p.sessao_ate(t)
        if not isin or st is None:
            return None
        jt = self.p.sidx[st]
        ps = self._passos(isin)
        idx = [x[0] for x in ps]
        a, b = bisect.bisect_left(idx, jt - janela + 1), bisect.bisect_right(idx, jt)
        rs = [x[2] for x in ps[a:b] if x[2] is not None]
        if len(rs) < janela // 2:
            return None
        return statistics.stdev(rs)

    # ------------------------------------------------------------------ filtro J
    # ------------------------------------------------------------------ J5: variantes do denominador
    def _sinal_j5(self, ebit, x):
        if not x["calculavel"] or ebit is None:
            return None
        if x.get("nao_aplicavel") or not x["den"]:
            return False
        return ebit / x["den"] < self.cfg.j5

    def j5_denominadores(self, cd, t, tt, desp_fin):
        """Denominador do J5 (e da cobertura da D3) em cada variante: {v: {"den", "calculavel", "nao_aplicavel",
        "flags"}}. b, c e d vêm só de pit.financeiro_ttm (base/financeiro.sqlite), com o mesmo período, base, método e
        partes do TTM do EBIT.
        a) |despesa financeira 3.06.02| dos 12 meses (pit.ttm);
        b) |3.06.02 − subcontas de câmbio/derivativos/hedge/swap|; sem subcontas ou linha mista, o total (marcado);
        c) juros pagos no DFC (6.01/6.03), sinal normalizado; sem linha identificada em nenhuma parte, não calculável;
        d) |resultado financeiro 3.06| quando negativo; >= 0, não aplicável."""
        out = {"a": {"den": None if desp_fin is None else abs(desp_fin), "calculavel": desp_fin is not None,
                     "flags": []}}
        fin = {k: self.p.financeiro_ttm(cd, t, k, permite_comparativo=self.cfg.permite_itr_comparativo)
               for k in ("rf", "fx", "jp")}
        for v in ("b", "c", "d"):
            out[v] = {"den": None, "calculavel": False, "flags": ["sem_ttm_financeiro"]}
        if fin["rf"] is None:
            return out
        fl = ["comparativo"] if "itr_comparativo" in fin["rf"]["flags"] else []
        partes = fin["rf"]["partes"]
        fx = fin["fx"]["valor"]
        if desp_fin is not None and fx is not None:
            f = fl + (["sem_subcontas"] if not any(p_["n_sub"] for p_ in partes) else []) + \
                (["misto"] if any(p_["misto"] for p_ in partes) else []) + (["fx_removido"] if fx else [])
            out["b"] = {"den": abs(desp_fin - fx), "calculavel": True, "flags": f, "fx": fx}
        else:
            out["b"]["flags"] = fl + ["parte_sem_financeiro"]
        jp = fin["jp"]["valor"]
        njp = [p_["n_jp"] or 0 for p_ in fin["jp"]["partes"]]
        if jp is not None and any(njp):
            f = fl + (["parcial"] if not all(njp) else [])
            if jp <= 0:
                f.append("juros_pagos_ttm_nao_positivo")
            out["c"] = {"den": max(jp, 0.0), "calculavel": True, "flags": f}
        else:
            out["c"]["flags"] = fl + (["sem_linha_juros_pagos"] if jp is not None else ["parte_sem_dfc"])
        rf = fin["rf"]["valor"]
        if rf is not None:
            out["d"] = {"den": abs(rf) if rf < 0 else None, "calculavel": True, "nao_aplicavel": rf >= 0,
                        "flags": fl, "rf": rf}
        else:
            out["d"]["flags"] = fl + ["parte_sem_financeiro"]
        return out

    def _j5_rc6(self, ebit, var, nf):
        """J5 da rc6 (seção 4), decisão do autor: EBIT / juros pagos (DFC) < 1 elimina.
        Dado ausente não vira zero nem aprovação: sem juros pagos identificados, ou com juros pagos zero e dívida bruta
        > 0 (carência ou postergação), a despesa financeira bruta 3.06.02 serve de limite: EBIT / |bruta| >= 1 não
        dispara; senão, ou sem a bruta, J5 inconclusivo (trava de compras, sem venda). Dívida bruta zero e juros pagos
        zero ou ausentes: não aplicável. Devolve (variante usada, escolha) com "estado"."""
        c, a = var["c"], var["a"]
        lim = self.cfg.j5
        jp = c["den"] if c.get("calculavel") else None
        dcp, dlp = nf.get("divida_cp"), nf.get("divida_lp")
        divida = None if dcp is None and dlp is None else (dcp or 0.0) + (dlp or 0.0)
        fl = list(c.get("flags", []))
        if ebit is None:
            return "c", {"sinal": None, "inconclusivo": True, "estado": "inconclusivo_sem_ebit", "calculavel": False,
                         "den": jp, "flags": fl + ["sem_ebit"]}
        if jp is not None and jp > 0:
            return "c", {"sinal": ebit / jp < lim, "estado": "juros_pagos", "calculavel": True, "den": jp, "flags": fl}
        if divida is not None and divida <= 0:
            return "c", {"sinal": False, "estado": "sem_divida", "calculavel": True, "nao_aplicavel": True, "den": 0.0,
                         "flags": fl + ["sem_divida_bruta"]}
        motivo = "juros_pagos_zero_com_divida" if jp is not None else "sem_juros_pagos"
        if divida is None:
            motivo += "_sem_balanco"
        da = a["den"] if a.get("calculavel") else None
        if da is not None and da > 0 and ebit / da >= lim:
            return "a", {"sinal": False, "estado": "limite_bruta_aprova", "calculavel": False, "den": da,
                         "flags": fl + [motivo, "limite_bruta"]}
        return "c", {"sinal": None, "inconclusivo": True, "estado": "inconclusivo", "calculavel": False, "den": da,
                     "flags": fl + [motivo] + (["bruta_ausente_ou_zero"] if not da else ["limite_bruta_reprova"])}

    def sinais_j(self, cd, t, b=None, tt=None, anuais=None, classe=None, setor=None):
        """Filtro de sobrevivência (seção 4) em t. Devolve {código: {"sinal": True/False/None, ...}}, o efeito J2 e
        os insumos usados. None = não avaliável (ausência de dado não reprova)."""
        p, cfg = self.p, self.cfg
        b = p.balanco(cd, t) if b is None else b
        tt = p.ttm(cd, t, permite_comparativo=cfg.permite_itr_comparativo) if tt is None else tt
        if anuais is None:
            anuais = self._anual(cd, t)
        L, an = anuais
        classe = classe or self._classe(b, tt)
        J = {}
        pl_c = _num((b or {}).get("pl_contr"))
        J["J1"] = {"sinal": None if pl_c is None else pl_c <= 0, "pl_contr": pl_c}
        j2 = p.j2(cd, t)
        ef = j2 or {}
        J["J2a"] = {"sinal": None if j2 is None else bool(ef.get("j2a")), "classes": ef.get("classes"),
                    "doc": ef.get("doc"), "dt_refer": ef.get("dt_refer")}
        J["J2b"] = {"sinal": None if j2 is None else bool(ef.get("j2b")), "efeito": "trava_compras"}
        J["J2c"] = {"sinal": None if j2 is None else bool(ef.get("trava_j2c")), "efeito": "trava_compras"}
        J["J2b_repetida"] = {"sinal": None if j2 is None else bool(ef.get("j2b") and ef.get("j2b_repetida")),
                             "efeito": "eliminatorio (venda)"}
        J["alerta_j2"] = {"sinal": bool(ef.get("alerta")), "alertas": ef.get("alertas")}
        # J3: prejuízo dos controladores em >= 2 dos últimos 3 exercícios
        ult3 = [an[a].get("lucro_contr") for a in (L, L - 1, L - 2) if L is not None and a in an]
        ult3 = [x for x in ult3 if x is not None]
        J["J3"] = {"sinal": (sum(1 for x in ult3 if x < 0) >= 2) if ult3 else None, "lucros": ult3}
        fin = classe in ("banco", "seguradora")
        nf = self._nf_basico(b, tt) if not fin else {}
        if not fin:
            dl, ebitda = nf.get("dl"), nf.get("ebitda")
            lim = cfg.j4_regulados if setor in REGULADOS else cfg.j4
            if dl is None or ebitda is None:
                s4 = None
            elif ebitda <= 0:
                s4 = dl > 0
            else:
                s4 = dl / ebitda > lim
            J["J4"] = {"sinal": s4, "dl": dl, "ebitda": ebitda, "limite": lim}
            ebit, df = nf.get("ebit"), nf.get("desp_fin")
            var = self.j5_denominadores(cd, t, tt, df)
            for v, x in var.items():
                x["sinal"] = self._sinal_j5(ebit, x)
            usada, esc = cfg.j5_base, dict(var[cfg.j5_base])
            if cfg.j5_base == "c" and cfg.j5_regra == "rc6":
                usada, esc = self._j5_rc6(ebit, var, nf)
            elif not esc["calculavel"]:
                if cfg.j5_fallback == "a":
                    usada, esc = "a", dict(var["a"], flags=var["a"]["flags"] + ["fallback_a"])
                else:
                    esc = dict(esc, sinal=None)
            self._den_cob[(cd, iso(t))] = esc
            J["J5"] = {"sinal": esc["sinal"], "ebit": ebit, "desp_fin": df, "base": cfg.j5_base, "usada": usada,
                       "den": esc.get("den"), "nao_aplicavel": esc.get("nao_aplicavel", False),
                       "inconclusivo": bool(esc.get("inconclusivo")), "estado": esc.get("estado"),
                       "flags": esc["flags"], "variantes": var}
            cl, fco, dcp = nf.get("caixa_livre"), nf.get("fco"), nf.get("divida_cp")
            J["J6"] = {"sinal": None if None in (cl, fco, dcp) else cl + fco < dcp, "caixa_livre": cl, "fco": fco,
                       "divida_cp": dcp}
            J["J7"] = {"sinal": False, "nota": "nao_aplicavel"}
        else:
            for c in ("J4", "J5", "J6"):
                J[c] = {"sinal": False, "nota": "nao_aplicavel"}
            pl, at, lu = _num((b or {}).get("pl_total")), _num((b or {}).get("ativo_total")), \
                _num((tt or {}).get("lucro_contr"))
            if lu is None and (pl is None or at is None):
                s7 = None
            else:
                s7 = (lu is not None and lu < 0)
                if classe == "banco" and pl is not None and at:
                    s7 = s7 or pl / at < cfg.j7
            J["J7"] = {"sinal": s7, "pl_total": pl, "ativo": at, "lucro_ttm": lu, "classe": classe}
        sit = p.situacao(cd, t)
        J["J8"] = {"sinal": None if sit is None else bool(sit["j8"]), "situacao": (sit or {}).get("situacao")}
        J["J9"] = {"sinal": False, "nota": "vetos manuais só prospectivos: nunca disparam no backtest"}
        return J

    @staticmethod
    def _classe(b, tt):
        plano = (b or {}).get("_tipo_plano") or (tt or {}).get("_tipo_plano")
        return plano if plano in ("banco", "seguradora") else "nf"

    @staticmethod
    def _nf_basico(b, tt):
        """Grandezas das não financeiras em t (balanço mais recente e últimos 12 meses)."""
        b, tt = b or {}, tt or {}
        out = {}
        ativo = _num(b.get("ativo_total"))
        if ativo is not None:
            caixa = (_num(b.get("caixa")) or 0.0) + (_num(b.get("aplic_fin")) or 0.0)
            div_cp, div_lp = _num(b.get("divida_cp")) or 0.0, _num(b.get("divida_lp")) or 0.0
            out.update(ativo=ativo, caixa=caixa, divida_cp=div_cp, divida_lp=div_lp, dl=div_cp + div_lp - caixa,
                       caixa_livre=caixa - (_num(b.get("caixa_restrito")) or 0.0),
                       pl_total=_num(b.get("pl_total")), pl_contr=_num(b.get("pl_contr")),
                       pl_nc=_num(b.get("pl_nc")) or 0.0)
        ebit, da = _num(tt.get("ebit")), _num(tt.get("da"))
        out.update(ebit=ebit, da=None if da is None else abs(da), receita=_num(tt.get("receita")),
                   lucro_bruto=_num(tt.get("lucro_bruto")), desp_fin=_num(tt.get("desp_fin")),
                   lucro=_num(tt.get("lucro_contr")), fco=_num(tt.get("fco")), capex=_num(tt.get("capex")),
                   div=_num(tt.get("dividendos")))
        out["ebitda"] = None if ebit is None or da is None else ebit + abs(da)
        return out

    # ------------------------------------------------------------------ séries anuais derivadas
    def _serie_anual(self, cd, t, an, fin):
        """Por exercício: fluxos (só exercícios de 11 a 13 meses), saldos, capital investido, ROIC/ROE, margem."""
        aliq = self.cfg.aliquota
        out = {}
        for a in sorted(an):
            x = an[a]
            meses = x.get("_meses")
            fl = meses is None or 11 <= meses <= 13
            r = {"dt_refer": x.get("_dt_refer"), "dt_receb": x.get("_dt_receb"), "fluxo_ok": fl}
            for k in ("receita", "ebit", "lucro_contr", "fco", "capex", "da", "dividendos"):
                r[k] = _num(x.get(k)) if fl else None
            for k in ("pl_total", "pl_contr", "pl_nc", "ativo_total", "intangivel"):
                r[k] = _num(x.get(k))
            if not fin and r["ativo_total"] is not None:
                caixa = (_num(x.get("caixa")) or 0.0) + (_num(x.get("aplic_fin")) or 0.0)
                r["dl"] = (_num(x.get("divida_cp")) or 0.0) + (_num(x.get("divida_lp")) or 0.0) - caixa
                r["ic"] = None if r["pl_total"] is None else r["pl_total"] + r["dl"]
            out[a] = r
        for a, r in out.items():
            ant = out.get(a - 1, {})
            if not fin:
                ics = [v for v in (r.get("ic"), ant.get("ic")) if v is not None]
                den = _media(ics) if r.get("ic") is not None else None
                r["roic"] = (r["ebit"] * (1 - aliq) / den) if r["ebit"] is not None and den and den > 0 else None
                r["margem"] = (r["ebit"] / r["receita"]) if r["ebit"] is not None and r["receita"] and \
                    r["receita"] > 0 else None
                r["nopat"] = None if r["ebit"] is None else r["ebit"] * (1 - aliq)
            pls = [v for v in (r.get("pl_contr"), ant.get("pl_contr")) if v is not None]
            den = _media(pls) if r.get("pl_contr") is not None else None
            r["roe"] = (r["lucro_contr"] / den) if r["lucro_contr"] is not None and den and den > 0 else None
        return out

    def _por_acao(self, cd, t, sa):
        """Ações (em unidades de t) na chegada de cada DFP: dia seguinte ao DT_RECEB do exercício."""
        out = {}
        for a, r in sa.items():
            if not r.get("dt_receb"):
                continue
            d = min(_mais(r["dt_receb"], 1), iso(t))
            n, mot = self.acoes_comparaveis(cd, d, iso(t))
            out[a] = (n, mot)
        return out

    def _cresc_real(self, sa, vals, t):
        """Taxas reais anuais de vals[a]/vals[a−1] (ambos > 0), deflacionadas pelo IPCA do mês de encerramento."""
        rates = []
        for a in sorted(vals):
            if a - 1 not in vals:
                continue
            x1, x0 = vals[a], vals[a - 1]
            if x1 is None or x0 is None or x1 <= 0 or x0 <= 0:
                continue
            i1 = self._ipca_mes(sa[a]["dt_refer"][:7], t)
            i0 = self._ipca_mes(sa[a - 1]["dt_refer"][:7], t)
            if not i1 or not i0:
                continue
            rates.append((x1 / x0) / (i1 / i0) - 1)
        return rates

    # ------------------------------------------------------------------ métricas
    def metricas_nf(self, cd, t, b, tt, L, sa, mc, nps):
        cfg, aliq = self.cfg, self.cfg.aliquota
        nf = self._nf_basico(b, tt)
        m = {}
        anos = [a for a in sorted(sa) if L is not None and a > L - cfg.janela_anos]
        # D1
        ic_now = None if nf.get("pl_total") is None or nf.get("dl") is None else nf["pl_total"] + nf["dl"]
        ic_ant = None
        if b and b.get("_dt_refer"):
            ba = self._balanco_ref(cd, t, _anos_antes(b["_dt_refer"], 1), b.get("_basis"))
            if ba is not None:
                ba_nf = self._nf_basico(ba, {})
                if ba_nf.get("pl_total") is not None:
                    ic_ant = ba_nf["pl_total"] + ba_nf["dl"]
        if nf.get("ebit") is None:
            m["roic"] = (None, "ebit_ttm_ausente")
        elif ic_now is None:
            m["roic"] = (None, "balanco_ausente")
        else:
            den = _media([x for x in (ic_now, ic_ant) if x is not None])
            m["roic"] = _r(nf["ebit"] * (1 - aliq) / den if den > 0 else None, "capital_investido_nao_positivo")
        lb, at = nf.get("lucro_bruto"), nf.get("ativo")
        m["lb_ativo"] = _r(lb / at if lb is not None and at else None, "lucro_bruto_ou_ativo_ausente")
        rs = [sa[a]["roic"] for a in anos if sa[a].get("roic") is not None]
        m["dp_roic"] = _r(statistics.stdev(rs) if len(rs) >= 3 else None, "menos_de_3_roic_anuais")
        # D2
        lu, fco = nf.get("lucro"), nf.get("fco")
        m["fco_lucro"] = _r(_clip(fco / lu, -1.0, 3.0) if lu is not None and fco is not None and lu > 0 else None,
                            "lucro_nao_positivo_ou_fco_ausente")
        m["accruals"] = _r((lu - fco) / at if None not in (lu, fco) and at else None, "lucro_fco_ou_ativo_ausente")
        u3 = [sa.get(a) for a in (L, L - 1, L - 2)] if L is not None else []
        if all(r and None not in (r["fco"], r["capex"], r["ebit"], r["da"]) for r in u3) and u3:
            num = sum(r["fco"] + r["capex"] for r in u3)
            den = sum(r["ebit"] + abs(r["da"]) for r in u3)
            m["caixa_ebitda_3a"] = _r(num / den if den > 0 else None, "ebitda_3a_nao_positivo")
        else:
            m["caixa_ebitda_3a"] = (None, "menos_de_3_exercicios_com_fco_capex_ebitda")
        # D3
        dl, eb = nf.get("dl"), nf.get("ebitda")
        if dl is None or eb is None:
            m["dl_ebitda"] = (None, "divida_ou_ebitda_ausente")
        elif dl <= 0:
            m["dl_ebitda"] = (0.0, None)              # caixa líquido: o melhor valor (empatado)
        elif eb <= 0:
            m["dl_ebitda"] = (None, "ebitda_nao_positivo_com_divida")
        else:
            m["dl_ebitda"] = (dl / eb, None)
        ebit = nf.get("ebit")
        esc = self._den_cob.get((cd, iso(t)))               # mesmo denominador do J5 (cfg.j5_base)
        den = None if esc is None or not esc.get("calculavel") else esc.get("den")
        if esc is not None and esc.get("estado") in ("limite_bruta_aprova", "inconclusivo", "inconclusivo_sem_ebit"):
            den = None                                      # rc6: dado ausente não vira 0 nem 20
        if esc is not None and esc.get("calculavel") and esc.get("nao_aplicavel"):
            den = 0.0
        if ebit is None or den is None:
            m["cobertura"] = (None, "ebit_ou_despesa_financeira_ausente")
        elif den == 0:
            m["cobertura"] = (20.0 if ebit > 0 else 0.0, None)
        else:
            m["cobertura"] = (min(ebit / den, 20.0), None)
        cl, dcp = nf.get("caixa_livre"), nf.get("divida_cp")
        if cl is None or fco is None:
            m["liquidez_cp"] = (None, "caixa_ou_fco_ausente")
        elif dcp == 0:
            m["liquidez_cp"] = (5.0 if cl + fco >= 0 else None, None if cl + fco >= 0 else "sem_divida_cp_e_fluxo_negativo")
        else:
            m["liquidez_cp"] = (min((cl + fco) / dcp, 5.0), None)
        ls = [sa[a]["lucro_contr"] for a in anos if sa[a].get("lucro_contr") is not None]
        m["frac_lucro"] = _r(sum(1 for x in ls if x > 0) / len(ls) if len(ls) >= 3 else None, "menos_de_3_exercicios")
        # D4
        rps = {a: (sa[a]["receita"] / nps[a][0]) if sa[a].get("receita") is not None and nps.get(a, (None,))[0]
               else None for a in anos}
        rr = self._cresc_real(sa, rps, t)
        m["cresc_receita_ps"] = _r(_mediana(rr) if len(rr) >= 2 else None, "menos_de_2_taxas_no_dominio_positivo")
        lpa = {a: (sa[a]["lucro_contr"] / nps[a][0]) if sa[a].get("lucro_contr") is not None and nps.get(a, (None,))[0]
               else None for a in sa}
        m["cresc_lpa"] = self._cresc_lpa(sa, lpa, L, t)
        if m["roic"][0] is not None and tt and tt.get("_dt_refer"):
            prev = [a for a in sorted(sa) if sa[a]["dt_refer"] and sa[a]["dt_refer"] < tt["_dt_refer"]][-3:]
            vals = [sa[a]["roic"] for a in prev]
            m["delta_roic"] = _r(m["roic"][0] - _media(vals) if len(prev) == 3 and None not in vals else None,
                                 "menos_de_3_roic_anteriores")
        else:
            m["delta_roic"] = (None, "roic_ttm_ausente")
        if L is not None and sa.get(L, {}).get("margem") is not None and sa.get(L - 3, {}).get("margem") is not None:
            m["delta_margem"] = (sa[L]["margem"] - sa[L - 3]["margem"], None)
        else:
            m["delta_margem"] = (None, "margem_de_L_ou_L-3_ausente")
        # D5
        m["emissao"] = self._emissao(cd, t)
        if L is not None and all(sa.get(a, {}).get(k) is not None for a in (L, L - 3) for k in ("nopat", "ic")):
            dic = sa[L]["ic"] - sa[L - 3]["ic"]
            m["ret_incremental"] = _r((sa[L]["nopat"] - sa[L - 3]["nopat"]) / dic if dic > 0 else None,
                                      "delta_capital_nao_positivo")
        else:
            m["ret_incremental"] = (None, "nopat_ou_capital_de_L_ou_L-3_ausente")
        m["anos_proventos"] = self._anos_proventos(sa, L)
        mcv = (mc or {}).get("mc")
        if L is not None and all(sa.get(a) and None not in (sa[a]["dividendos"], sa[a]["fco"], sa[a]["capex"])
                                 for a in (L, L - 1, L - 2)):
            if mcv and mcv > 0:
                ex = sum(sa[a]["dividendos"] for a in (L, L - 1, L - 2)) - \
                    sum(sa[a]["fco"] + sa[a]["capex"] for a in (L, L - 1, L - 2))
                m["distrib_excesso"] = (max(0.0, ex) / mcv, None)
            else:
                m["distrib_excesso"] = (None, "mc_ausente")
        else:
            m["distrib_excesso"] = (None, "menos_de_3_exercicios_com_proventos_fco_capex")
        return m, nf

    def _cresc_lpa(self, sa, lpa, L, t):
        if L is None or any(lpa.get(a) is None for a in range(L - 5, L + 1)):
            return None, "menos_de_6_exercicios_com_lpa"
        m1 = _media([lpa[a] for a in (L, L - 1, L - 2)])
        m0 = _media([lpa[a] for a in (L - 3, L - 4, L - 5)])
        if m1 <= 0 or m0 <= 0:
            return None, "media_de_lpa_nao_positiva"
        i1 = self._ipca_mes(sa[L - 1]["dt_refer"][:7], t)
        i0 = self._ipca_mes(sa[L - 4]["dt_refer"][:7], t)
        if not i1 or not i0:
            return None, "ipca_ausente"
        return ((m1 / m0) / (i1 / i0)) ** (1 / 3) - 1, None

    def _emissao(self, cd, t):
        """CAGR das ações em circulação conhecidas em t e em t − 3 anos (na falta, t − 2 anos), estas em unidades de t
        (desdobramentos e bonificações com data-ex no intervalo). As duas datas distam >= 2 anos."""
        nt = self._n_em(cd, t)
        if nt is None:
            return None, "sem_leitura_de_acoes"
        tot = nt["on"] + nt["pn"]
        for anos in (3, 2):
            d0 = _anos_antes(t, anos)
            if self._n_em(cd, d0) is None:
                continue
            n0, mot = self.acoes_comparaveis(cd, d0, t)
            if n0 is None:
                return None, mot
            return (tot / n0) ** (1 / anos) - 1, None
        return None, "sem_leitura_ha_2_anos"

    @staticmethod
    def _anos_proventos(sa, L):
        if L is None:
            return None, "sem_exercicio"
        v = [sa[a]["dividendos"] for a in range(L - 4, L + 1) if a in sa and sa[a].get("dividendos") is not None]
        return _r(sum(1 for x in v if x > 0) / len(v) if len(v) >= 3 else None, "menos_de_3_exercicios")

    def metricas_fin(self, cd, t, b, tt, L, sa, mc, nps):
        cfg = self.cfg
        b, tt = b or {}, tt or {}
        m = {}
        anos = [a for a in sorted(sa) if L is not None and a > L - cfg.janela_anos]
        lu, plc, pl, at, intang = (_num(tt.get("lucro_contr")), _num(b.get("pl_contr")), _num(b.get("pl_total")),
                                   _num(b.get("ativo_total")), _num(b.get("intangivel")) or 0.0)
        pl_ant = None
        if b.get("_dt_refer"):
            ba = self._balanco_ref(cd, t, _anos_antes(b["_dt_refer"], 1), b.get("_basis"))
            pl_ant = _num((ba or {}).get("pl_contr"))
        if lu is None or plc is None:
            m["f_roe"] = (None, "lucro_ttm_ou_pl_ausente")
        else:
            den = _media([x for x in (plc, pl_ant) if x is not None])
            m["f_roe"] = _r(lu / den if den > 0 else None, "pl_nao_positivo")
        m["f_rote"] = _r(lu / (plc - intang) if lu is not None and plc is not None and plc - intang > 0 else None,
                         "pl_tangivel_nao_positivo_ou_ausente")
        rs = [sa[a]["roe"] for a in anos if sa[a].get("roe") is not None]
        m["f_dp_roe"] = _r(statistics.stdev(rs) if len(rs) >= 3 else None, "menos_de_3_roe_anuais")
        ls = [sa[a]["lucro_contr"] for a in anos if sa[a].get("lucro_contr") is not None]
        m["f_frac_lucro"] = _r(sum(1 for x in ls if x > 0) / len(ls) if len(ls) >= 3 else None, "menos_de_3_exercicios")
        gs = []
        for a in anos:
            if a - 1 in sa and sa[a].get("lucro_contr") and sa[a - 1].get("lucro_contr"):
                x1, x0 = sa[a]["lucro_contr"], sa[a - 1]["lucro_contr"]
                if x1 > 0 and x0 > 0:
                    gs.append(x1 / x0 - 1)
        m["f_dp_cresc_lucro"] = _r(statistics.stdev(gs) if len(gs) >= 3 else None, "menos_de_3_taxas_no_dominio_positivo")
        m["f_pl_ativo"] = _r(pl / at if pl is not None and at else None, "pl_ou_ativo_ausente")
        bv = {}
        for a in anos:
            n = nps.get(a, (None,))[0]
            r = sa[a]
            if n and r.get("pl_contr") is not None:
                bv[a] = r["pl_contr"] / n
        rates = []
        for a in sorted(bv):
            if a - 1 not in bv or bv[a - 1] <= 0 or bv[a] <= 0:
                continue
            dps = (sa[a]["dividendos"] or 0.0) / nps[a][0] if sa[a].get("dividendos") is not None else None
            if dps is None:
                continue
            i1 = self._ipca_mes(sa[a]["dt_refer"][:7], t)
            i0 = self._ipca_mes(sa[a - 1]["dt_refer"][:7], t)
            if not i1 or not i0:
                continue
            rates.append(((bv[a] + dps) / bv[a - 1]) / (i1 / i0) - 1)
        m["f_cresc_pl_ps"] = _r(_mediana(rates) if len(rates) >= 2 else None, "menos_de_2_taxas_no_dominio_positivo")
        if L is not None and sa.get(L, {}).get("roe") is not None and sa.get(L - 3, {}).get("roe") is not None:
            m["f_delta_roe"] = (sa[L]["roe"] - sa[L - 3]["roe"], None)
        else:
            m["f_delta_roe"] = (None, "roe_de_L_ou_L-3_ausente")
        m["f_emissao"] = self._emissao(cd, t)
        m["f_anos_proventos"] = self._anos_proventos(sa, L)
        return m

    def metricas_v(self, fin, b, tt, sa, L, mc, nf):
        b, tt = b or {}, tt or {}
        mcv = (mc or {}).get("mc")
        v = {}
        if not mcv or mcv <= 0:
            for k in (V_FIN if fin else V_NF):
                v[k] = (None, "mc_ausente")
            return v
        lu, dv = _num(tt.get("lucro_contr")), _num(tt.get("dividendos"))
        if fin:
            plc = _num(b.get("pl_contr"))
            v["f_ey"] = _r(None if lu is None else lu / mcv, "lucro_ttm_ausente")
            v["f_pl_mc"] = _r(None if plc is None else plc / mcv, "pl_ausente")
            v["f_dy"] = _r(None if dv is None else dv / mcv, "proventos_ttm_ausentes")
            return v
        v["ey"] = _r(None if lu is None else lu / mcv, "lucro_ttm_ausente")
        u3 = [sa.get(a) for a in (L, L - 1, L - 2)] if L is not None else []
        if u3 and all(r and r["fco"] is not None and r["capex"] is not None for r in u3):
            v["cf3_mc"] = (_media([r["fco"] + r["capex"] for r in u3]) / mcv, None)
        else:
            v["cf3_mc"] = (None, "menos_de_3_exercicios_com_fco_e_capex")
        ebit, dl = nf.get("ebit"), nf.get("dl")
        if ebit is None or dl is None:
            v["ebit_ev"] = (None, "ebit_ou_divida_ausente")
        else:
            ev = mcv + dl + (nf.get("pl_nc") or 0.0)
            v["ebit_ev"] = _r(ebit / ev if ev > 0 else None, "ev_nao_positivo")
        v["dy"] = _r(None if dv is None else dv / mcv, "proventos_ttm_ausentes")
        return v

    # ------------------------------------------------------------------ valor conservador, MS, reverso, estresse
    def valuation(self, fin, classe, b, tt, sa, L, mc, nf, setor):
        cfg = self.cfg
        out = {"mu": cfg.mu_de(setor in COMMODITIES)}
        tx = self.p.taxas(self._t)
        if tx is None:
            out["motivo"] = "taxas_ausentes"
            return out
        r = va.rates(tx["y_pre"], tx["y_real"], erp=cfg.erp + cfg.k_desloc, spread=cfg.spread + cfg.k_desloc,
                     g_real=cfg.g_real)
        out.update(y_pre=tx["y_pre"], y_real=tx["y_real"], pi=r["pi"], g=r["g"], ke=r["ke"], kd=r["kd"])
        mcv = (mc or {}).get("mc")
        anos5 = [a for a in sorted(sa) if L is not None and a > L - cfg.janela_norm]
        b, tt = b or {}, tt or {}
        if fin:
            roes = [sa[a]["roe"] for a in anos5 if sa[a].get("roe") is not None]
            roe_n = _mediana(roes)
            plc = _num(b.get("pl_contr"))
            out.update(roe_norm=roe_n, n_norm=len(roes), pl=plc)
            out["VC0"] = va.vc_fin_no_growth(plc, roe_n, r["ke"])
            out["VCg"] = va.vc_fin(plc, roe_n, r["ke"], r["g"])
            out["MS"] = va.margin(mcv, out["VCg"])
            if None not in (plc, roe_n, mcv) and plc > 0 and roe_n > 0:
                out["reverso"] = {"caso": "financeira", "roe_req": r["g"] + (mcv / plc) * (r["ke"] - r["g"]),
                                  "roe_norm": roe_n}
            else:
                out["reverso"] = {"caso": "inconclusivo"}
            out["bloqueio8"] = va.block_absolute_fin(mcv, plc, roe_n, r["ke"], r["g"])
            pl, at, lu = _num(b.get("pl_total")), _num(b.get("ativo_total")), _num(tt.get("lucro_contr"))
            if classe == "banco":
                out["estresse"] = va.stress_bank(pl, at, _num(tt.get("pdd")), lu)
                out["estresse_pdd_ausente"] = _num(tt.get("pdd")) is None
            else:
                out["estresse"] = va.stress_insurer(pl, at, lu)
            return out
        margens = [sa[a]["margem"] for a in anos5 if sa[a].get("margem") is not None]
        rois = [sa[a]["roic"] for a in anos5 if sa[a].get("roic") is not None]
        rec = nf.get("receita")
        nopat_n = _media(margens) * rec * (1 - cfg.aliquota) if margens and rec is not None and rec > 0 else None
        roic_n = _mediana(rois)
        dl, nc = nf.get("dl"), nf.get("pl_nc") or 0.0
        w = va.wacc(r["ke"], r["kd"], nf.get("pl_total"), dl, cfg.aliquota) if dl is not None else None
        nopat_ttm = None if nf.get("ebit") is None else nf["ebit"] * (1 - cfg.aliquota)
        ev = None if mcv is None or dl is None else mcv + dl + nc
        out.update(nopat_norm=nopat_n, roic_norm=roic_n, n_margens=len(margens), n_roic=len(rois), wacc=w,
                   nopat_ttm=nopat_ttm, ev=ev, dl=dl, nc=nc)
        out["VC0"] = va.vc_no_growth(nopat_n, w, dl, nc) if dl is not None else None
        out["VCg"] = va.vc_growth(nopat_n, roic_n, w, r["g"], dl, nc) if dl is not None else None
        out["MS"] = va.margin(mcv, out["VCg"])
        out["reverso"] = va.reverse_nonfin(nopat_ttm, ev, w, roic_n, r["g"], r["pi"])
        out["bloqueio8"] = va.block_absolute(nopat_ttm, ev, w, roic_n, r["pi"], cfg.g_cap_real)
        lim = cfg.j4_regulados if setor in REGULADOS else cfg.j4
        out["estresse"] = va.stress_nonfin(nf.get("ebitda"), nf.get("fco"), nf.get("capex"), nf.get("da"),
                                           nf.get("caixa_livre"), nf.get("divida_cp"), dl, lim)
        return out

    # ------------------------------------------------------------------ ficha
    def ficha(self, cd, t, membro=None):
        """Todos os sinais da empresa em t (sem as notas relativas, que dependem do universo: ver Painel)."""
        t = iso(t)
        k = (cd, t)
        if k in self._fichas:
            return self._fichas[k]
        self._t = t
        p, cfg = self.p, self.cfg
        u = membro if membro is not None else self.universo(t).get(cd)
        f = {"cd": cd, "t": t, "no_universo": bool(u and u.get("incluida")),
             "motivo_universo": (u or {}).get("motivo") if u else "sem_negocio_252", "flags": []}
        inst = (u or {}).get("instrumento")
        f.update(instrumento=inst, ticker=(u or {}).get("ticker"), via_unit=(u or {}).get("via_unit"),
                 grupo_instrumento=(u or {}).get("grupo_instrumento"))
        st = p.setor(cd, t)
        setor = setor_normalizado((st or {}).get("setor"))
        b = p.balanco(cd, t)
        tt = p.ttm(cd, t, permite_comparativo=cfg.permite_itr_comparativo)
        classe = self._classe(b, tt)
        fin = classe != "nf"
        macro = macro_de(setor)
        if fin and macro is None:
            macro = "financeiras"
        f.update(setor=setor, setor_bruto=(st or {}).get("setor"), macro=macro, classe=classe, fin=fin,
                 regulado=setor in REGULADOS, commodity=setor in COMMODITIES)
        if setor != (st or {}).get("setor"):
            f["flags"].append("setor_grafia_unificada")
        L, an = self._anual(cd, t)
        f.update(ultimo_exercicio=L, n_exercicios=len(an),
                 dt_refer_balanco=(b or {}).get("_dt_refer"), dt_refer_ttm=(tt or {}).get("_dt_refer"),
                 doc_ttm=(tt or {}).get("_doc"))
        if tt and "itr_comparativo" in (tt.get("_flags") or []):
            f["flags"].append("ttm_itr_comparativo")
        if tt and "capex_contrato" in (tt.get("_flags") or []):
            f["flags"].append("capex_contrato")
        if b and tt and b.get("_dt_refer") != tt.get("_dt_refer"):
            f["flags"].append("ttm_de_outro_periodo")
        # J
        J = self.sinais_j(cd, t, b, tt, (L, an), classe, setor)
        f["J"] = J
        elim = [c for c in J_CODIGOS if J.get(c, {}).get("sinal")]
        f["elim"] = bool(elim)
        f["elim_motivos"] = elim
        f["J_nao_avaliavel"] = [c for c in J_CODIGOS if c in J and J[c].get("sinal") is None]
        # mercado
        mc = p.mc(cd, t)
        f["mc"] = (mc or {}).get("mc")
        f["mc_incerto"] = bool((mc or {}).get("incerto"))
        f["mc_flags"] = (mc or {}).get("flags", [])
        f["mc_identificacao"] = (mc or {}).get("identificacao", "proprio") if mc else "nao_identificado"
        f["mc_ident_derivada"] = identificacao_derivada(mc)
        n = (mc or {}).get("n") or self._n_em(cd, t)
        trava_compra = []
        if J["J2b"]["sinal"]:
            trava_compra.append("J2b")
        if J["J2c"]["sinal"]:
            trava_compra.append("J2c")
        if (J.get("J5") or {}).get("inconclusivo"):
            trava_compra.append("J5_inconclusivo")
        if n and "evento_qtd_nao_reconciliado" in (n.get("flags") or []):
            trava_compra.append("evento_qtd_nao_reconciliado")
        f["trava_compra"] = trava_compra
        f["alerta_j2"] = J["alerta_j2"]["sinal"]
        # informação crítica (seção 4): balanço, lucro dos últimos 12 meses, preço (compra só no lote-padrão)
        faltas = []
        if not b:
            faltas.append("sem_balanco")
        if _num((tt or {}).get("lucro_contr")) is None:
            faltas.append("sem_lucro_ttm")
        if not inst or p.preco(inst, t)[0] is None:
            faltas.append("sem_preco")
        elif p.preco(inst, t, compra=True, max_sessoes=21)[0] is None:
            faltas.append("sem_negocio_lote_padrao_21_pregoes")
        if f["mc"] is None:
            faltas.append("sem_mc")
        f["info_faltas"] = faltas
        f["info_ok"] = not faltas
        # métricas
        sa = self._serie_anual(cd, t, an, fin)
        nps = self._por_acao(cd, t, sa)
        if fin:
            m = self.metricas_fin(cd, t, b, tt, L, sa, mc, nps)
            nf = {}
        else:
            m, nf = self.metricas_nf(cd, t, b, tt, L, sa, mc, nps)
        f["m"] = {k2: v[0] for k2, v in m.items()}
        f["m_motivo"] = {k2: v[1] for k2, v in m.items() if v[0] is None}
        vm = self.metricas_v(fin, b, tt, sa, L, mc, nf)
        f["vm"] = {k2: v[0] for k2, v in vm.items()}
        f["vm_motivo"] = {k2: v[1] for k2, v in vm.items() if v[0] is None}
        val = self.valuation(fin, classe, b, tt, sa, L, mc, nf, setor)
        f["val"] = val
        f["MS"] = val.get("MS")
        f["mu"] = val["mu"]
        f["stress_ok"] = val.get("estresse") is True
        f["bloqueio8"] = val.get("bloqueio8")
        f["insumos"] = {"nf": nf, "anual": sa, "acoes": {a: x[0] for a, x in nps.items()},
                        "acoes_motivo": {a: x[1] for a, x in nps.items() if x[1]}}
        # trava e volatilidade (instrumento negociado)
        f["trava"] = self.residuo(inst, t) if inst else {"motivo": "sem_instrumento"}
        f["vol"] = self.volatilidade(inst, t) if inst else None
        self._fichas[k] = f
        return f

    # ------------------------------------------------------------------ trava: estado
    def _estado_trava(self, t, limiar):
        """Estado da trava em t: {cd: {"G", "disparo", "lucro0", "armada", "liberada_em"}}, reconstruído mês a mês
        desde a origem. Disparo: ε <= limiar com a trava armada; rearmada só quando ε > limiar. Liberação automática:
        documento com DT_RECEB posterior ao disparo, nenhum sinal J (inclusive J2b e J2c), lucro dos 12 meses >= 50%
        do da data do disparo (se aquele era positivo)."""
        t = iso(t)
        hist = self._trava.setdefault(limiar, {})
        if t in hist:
            return hist[t]
        orig = self.cfg.trava_origem
        orig = iso(orig) if orig and iso(orig) <= t else _anos_antes(t, 1)
        meses = self.p.fins_de_mes(orig, t)
        if not meses or meses[-1] != t:
            meses = meses + [t]
        prev, estado = None, {}
        for s in meses:
            if s in hist:
                prev, estado = s, hist[s]
                continue
            novo = {cd: dict(v, disparou_agora=False, liberou_agora=False) for cd, v in estado.items()}
            for cd, v in novo.items():
                if v["G"]:
                    docs = [d for d in self.p.documentos(cd, s) if d["dt_receb"] > v["disparo"]]
                    if docs:
                        st = self.p.setor(cd, s)
                        J = self.sinais_j(cd, s, setor=setor_normalizado((st or {}).get("setor")))
                        algum = any(J[c]["sinal"] for c in J_CODIGOS + ("J2b", "J2c") if c in J)
                        tt = self.p.ttm(cd, s, permite_comparativo=self.cfg.permite_itr_comparativo)
                        lu = _num((tt or {}).get("lucro_contr"))
                        ok_lucro = v["lucro0"] is None or v["lucro0"] <= 0 or (lu is not None and lu >= 0.5 * v["lucro0"])
                        if not algum and ok_lucro:
                            v.update(G=False, liberada_em=s, liberou_agora=True)
            for cd, mb in self.universo(s).items():
                if not isinstance(cd, int) or not mb.get("incluida"):
                    continue
                r = self.residuo(mb.get("instrumento"), s, limiar)
                if not r or r.get("eps") is None:
                    continue
                v = novo.setdefault(cd, {"G": False, "disparo": None, "lucro0": None, "armada": True,
                                         "liberada_em": None, "disparou_agora": False, "liberou_agora": False})
                if r["dispara"]:
                    if not v["G"] and v["armada"]:
                        tt = self.p.ttm(cd, s, permite_comparativo=self.cfg.permite_itr_comparativo)
                        v.update(G=True, disparo=s, lucro0=_num((tt or {}).get("lucro_contr")), armada=False,
                                 disparou_agora=True)
                else:
                    v["armada"] = True
            hist[s] = novo
            prev, estado = s, novo
        return hist[t]

    # ------------------------------------------------------------------ painel do mês
    def mes(self, t, extras=()):
        """Painel de t: fichas de U_t e das extras (lista e carteira), notas relativas, Q, V, elegíveis, motivos."""
        t = iso(t)
        u = self.universo(t)
        cds = {cd for cd, mb in u.items() if isinstance(cd, int) and mb.get("incluida")} | set(extras)
        fichas = {cd: self.ficha(cd, t, u.get(cd)) for cd in sorted(cds)}
        est = self._estado_trava(t, self.cfg.trava_limiar)
        for cd, f in fichas.items():
            e = est.get(cd)
            f["G"] = bool(e and e["G"])
            f["trava_estado"] = e
        return Painel(t, fichas, self.cfg, universo=u)


# ====================================================================== painel: notas relativas e seleção
class Painel:
    """Notas relativas de um fim de mês. Pode ser montado à mão (testes) a partir de fichas com os campos usados:
    no_universo, elim, fin, setor, macro, m, vm, e os de compra (info_ok, trava_compra, G, MS, mu, stress_ok...)."""

    def __init__(self, t, fichas, cfg, universo=None):
        self.t, self.fichas, self.cfg = iso(t), fichas, cfg
        self.universo = universo or {}
        self.P = {cd for cd, f in fichas.items() if f.get("no_universo") and not f.get("elim")}
        self.grupo = {cd: f.get("setor") for cd, f in fichas.items()}
        self.macrog = {cd: f.get("macro") for cd, f in fichas.items()}
        self.ranks = {}
        for tab in (DIM_NF, DIM_FIN):
            for dim, ms in tab.items():
                for mm in ms:
                    for nome in (mm[0] if isinstance(mm[0], tuple) else mm):
                        self._rank(nome, "m")
        for nome in V_NF + V_FIN:
            self._rank(nome, "vm")
        self.dims = {}
        for cd in self.P:
            f = fichas[cd]
            tab = DIM_FIN if f.get("fin") else DIM_NF
            dd = {}
            for dim, ms in tab.items():
                rk = {}
                ess = ms[0][0]
                for mm in ms:
                    for nome in (mm[0] if isinstance(mm[0], tuple) else mm):
                        rk[nome] = self.ranks[nome].get(cd)
                dd[dim] = sc.dimension(rk, ess, len(ms))
            self.dims[cd] = dd
        self.Q_raw, self.Q = self.q_para(cfg.dims_ativas, cfg.pesos_dict())
        self.V_raw = {}
        for cd in self.P:
            f = fichas[cd]
            names = V_FIN if f.get("fin") else V_NF
            self.V_raw[cd] = sc.v_raw({n: self.ranks[n].get(cd) for n in names})
        self.V = sc.universe_percentile(self.V_raw)
        self.E = {cd for cd in self.P if self.Q.get(cd) is not None and self.Q[cd] >= cfg.q_entrada
                  and self.V.get(cd) is not None}
        self.C = {cd: se.composite(self.Q.get(cd), self.V.get(cd), cfg.peso_q) for cd in fichas}
        self._motivos()

    def _rank(self, nome, campo):
        vals = {cd: self.fichas[cd].get(campo, {}).get(nome) for cd in self.P if nome in self.fichas[cd].get(campo, {})}
        if not vals:
            self.ranks[nome] = {}
            return
        self.ranks[nome] = sc.rank_metric(vals, self.grupo, self.macrog, nome not in MENOR_MELHOR,
                                          min_group=self.cfg.min_grupo)

    def q_para(self, ativas, pesos=None):
        ativas = tuple(ativas)
        raw = {cd: sc.q_raw(self.dims[cd], ativas, pesos) for cd in self.P}
        return raw, sc.universe_percentile(raw)

    def grupo_rank(self, cd, nome):
        """Grupo de comparação usado no percentil (setor, macrogrupo ou todos), como em scoring.rank_metric."""
        f = self.fichas[cd]
        campo = "vm" if nome in V_NF + V_FIN else "m"
        have = [c for c in self.P if self.fichas[c].get(campo, {}).get(nome) is not None]
        g = f.get("setor")
        if g is not None and sum(1 for c in have if self.grupo.get(c) == g) >= self.cfg.min_grupo:
            return "setor", g
        if f.get("macro") is not None:
            return "macro", f.get("macro")
        return "todas", None

    def _motivos(self):
        cfg = self.cfg
        for cd, f in self.fichas.items():
            mot = []
            if not f.get("no_universo"):
                mot.append("fora_do_universo:%s" % f.get("motivo_universo"))
            mot += ["eliminatorio:" + c for c in f.get("elim_motivos", [])]
            if cd in self.P:
                if self.Q.get(cd) is None:
                    tab = DIM_FIN if f.get("fin") else DIM_NF
                    det = []
                    for dim in cfg.dims_ativas:
                        if self.dims[cd].get(dim) is None:
                            ms = tab[dim]
                            ess = ms[0][0] if isinstance(ms[0][0], tuple) else (ms[0][0],)
                            if all(f["m"].get(e) is None for e in ess):
                                det.append("%s:essencial_ausente(%s)" % (
                                    dim, ",".join("%s=%s" % (e, f.get("m_motivo", {}).get(e)) for e in ess)))
                            else:
                                pres = sum(1 for mm in ms if any(
                                    f["m"].get(x) is not None for x in (mm[0] if isinstance(mm[0], tuple) else mm)))
                                det.append("%s:cobertura_%d_de_%d" % (dim, pres, len(ms)))
                    mot.append("Q_indefinido:" + ";".join(det))
                elif self.Q[cd] < cfg.q_entrada:
                    mot.append("Q<%.2f" % cfg.q_entrada)
                if self.V.get(cd) is None:
                    names = V_FIN if f.get("fin") else V_NF
                    mot.append("V_indefinido:%d_de_%d_metricas" % (
                        sum(1 for n in names if f["vm"].get(n) is not None), len(names)))
            f["exclusao"] = mot if cd not in self.E else []
            f["Q"], f["V"] = self.Q.get(cd), self.V.get(cd)
            f["Q_raw"], f["V_raw"] = self.Q_raw.get(cd), self.V_raw.get(cd)
            f["dims"] = self.dims.get(cd)
            f["cobertura"] = None if cd not in self.P else {
                "dims_validas": [d for d in DIMS if self.dims[cd].get(d) is not None],
                "metricas": [n for n, v in f["m"].items() if v is not None]}

    def elim(self):
        return {cd for cd, f in self.fichas.items() if f.get("elim")}


def selecao(painel, prev, cfg=None, N="cfg"):
    """Lista-alvo L_t (seção 8) por código CVM: permanência + entradas + grupo econômico."""
    cfg = cfg or painel.cfg
    N = cfg.N if N == "cfg" else N
    return se.build_list(set(prev), set(painel.P), painel.Q, painel.V, painel.elim(), N=N,
                         group_of=grupos_em(painel.t), q_out=cfg.q_saida, q_in=cfg.q_entrada, wq=cfg.peso_q)


# ====================================================================== estratégia para qmodv3.sim
def sinais_para_sim(painel, L_cd, cfg, instrumento_de, isins_de):
    """Converte o painel e a lista (por empresa) no dicionário de sinais de Sim.run (chaves = ISIN).

    - elim: todos os ISINs das empresas com sinal eliminatório (inclusive J2b repetida): vendidos.
    - j2b (conjunto de bloqueio de compras do Sim): J2b, J2c (emenda rc6, 1) e evento de quantidade não reconciliado;
      não força venda.
    - V: V da compra; None quando o valor de mercado não é identificado (emenda rc6, 2), o que bloqueia compras
      ordinárias e extras e mantém a posição; com o experimento 8, −1 (abaixo de V mínimo) quando bloqueado ou
      inconclusivo, o que bloqueia só a compra ordinária.
    - MS e mu: sem a exigência de MS (etapa 7, informativa), MS inconclusivo vira 0 e mu = −∞."""
    sig = {"L": set(), "elim": set(), "j2b": set(), "G": set(), "info_ok": set(), "stress_ok": set(), "V": {},
           "C": {}, "MS": {}, "mu": {}, "setor": {}, "mapa": {}}
    for cd, f in painel.fichas.items():
        if f.get("elim"):
            sig["elim"] |= set(isins_de(cd))
    vols = {}
    for cd in L_cd:
        f = painel.fichas.get(cd)
        inst = instrumento_de(cd)
        if f is None or not inst:
            continue
        sig["L"].add(inst)
        sig["mapa"][inst] = cd
        sig["setor"][inst] = f.get("setor")
        if f.get("trava_compra"):
            sig["j2b"].add(inst)
        if cfg.trava and f.get("G"):
            sig["G"].add(inst)
        if f.get("info_ok"):
            sig["info_ok"].add(inst)
        ident = f.get("mc_identificacao", "proprio")
        if f.get("stress_ok") and ident not in ("hipotese", "nao_identificado"):
            sig["stress_ok"].add(inst)                # MC por hipótese: sem compras extras (emenda rc6, 2)
        v = painel.V.get(cd)
        if ident == "nao_identificado":
            v = None
        elif v is not None and cfg.bloqueio_absoluto and f.get("bloqueio8") is not False:
            v = -1.0
        sig["V"][inst] = v
        sig["C"][inst] = painel.C.get(cd)
        ms = f.get("MS") if ident not in ("hipotese", "nao_identificado") else None
        if cfg.ms_extras:
            sig["MS"][inst], sig["mu"][inst] = ms, f.get("mu", cfg.mu)
        else:
            sig["MS"][inst], sig["mu"][inst] = (ms if ms is not None else 0.0), -float("inf")
        if cfg.pesos == "inv_vol":
            vols[inst] = f.get("vol")
    if cfg.pesos == "inv_vol" and sig["L"]:
        ok = [v for v in vols.values() if v and v > 0]
        med = _mediana(ok) if ok else 1.0
        sig["weights"] = {i: 1.0 / (vols.get(i) if vols.get(i) and vols[i] > 0 else med) for i in sig["L"]}
    return sig


def estrategia(cfg, pit=None, sinais=None):
    """strategy(dia, sim) -> dict, no contrato de qmodv3.sim.Sim.run. As chaves de Sim são ISINs (ver monta_mercado).
    Uma empresa, uma posição: se a empresa já tem posição num instrumento, ele é o seu instrumento na lista (troca da
    classe negociada não força venda); senão, a classe negociada de U_t."""
    S = sinais or Sinais(pit, cfg)
    p = S.p

    def strategy(dia, sim):
        t = iso(dia)
        held = {i for i, q in sim.qty.items() if q > 0}
        cd_de = {i: p.empresa_do_isin(i) for i in held | set(sim.L)}
        prev = {cd_de[i] for i in sim.L if cd_de.get(i) is not None}
        extras = prev | {cd_de[i] for i in held if cd_de.get(i) is not None}
        painel = S.mes(t, extras=extras)
        L_cd = selecao(painel, prev, cfg)

        def instrumento_de(cd):
            em_l = [i for i in sim.L if cd_de.get(i) == cd and i in held]
            if em_l:
                return sorted(em_l)[0]
            h = [i for i in held if cd_de.get(i) == cd]
            if h:
                return max(h, key=lambda i: (sim.qty[i] * (sim.last.get(i) or 0.0), i))
            return painel.fichas[cd].get("instrumento") if cd in painel.fichas else None

        sig = sinais_para_sim(painel, L_cd, cfg, instrumento_de, lambda cd: p.isins_cd.get(cd, ()))
        for i in held:                                    # setor PIT de todas as posições (limites da seção 9.3)
            cd = cd_de.get(i)
            if cd is not None and cd in painel.fichas:
                sim.sector[i] = painel.fichas[cd].get("setor")
        sim.sector.update({i: s for i, s in sig["setor"].items()})
        strategy.ultimo_painel = painel
        return sig

    strategy.sinais = S
    return strategy


# ====================================================================== insumos de Sim
def monta_mercado(pit, d0, d1, hash_modelo_final=None, isins=None):
    """Market de qmodv3.sim para [d0, d1], com chaves = ISIN: pregões, fechamentos (todos os CODBDI: avaliação e
    vendas), Ibovespa (dias ausentes da fonte com o fechamento anterior), CDI por pregão (taxa composta dos dias úteis
    bancários até o pregão seguinte, inclusive feriados só da B3), eventos e saídas (eventos_sim via pit) e fins de mês.
    Chama trava.checa_janela(d0, d1): nada é montado num intervalo que cruze a amostra reservada sem o hash do modelo
    final. Também devolve `close_compra` (só CODBDI 02) em market.close_compra, para a regra de compra da seção 3.1."""
    import trava
    from qmodv3.sim import Market
    trava.checa_janela(_d(d0), _d(d1), hash_modelo_final)
    d0, d1 = iso(d0), iso(d1)
    ses = pit.sessoes(d0, d1)
    days = [_d(s) for s in ses]
    alvo = set(isins) if isins is not None else (set(pit.papel) | pit.isins_destino())
    close, close02 = {}, {}
    j0, j1 = pit.sidx[ses[0]], pit.sidx[ses[-1]]
    for isin in alvo:
        s = pit._serie(isin)
        if s is None:
            continue
        a, b = bisect.bisect_left(s["i"], j0), bisect.bisect_right(s["i"], j1)
        c, c2 = {}, {}
        for k in range(a, b):
            px = s["p"][k]
            if math.isnan(px) or px <= 0:
                continue
            dd = days[s["i"][k] - j0]
            c[dd] = px
            if s["c02"][k]:
                c2[dd] = px
        if c:
            close[isin], close02[isin] = c, c2
    ibov = {dd: pit.ibov(s)[0] for dd, s in zip(days, ses)}
    cdi = {}
    nxt = ses[1:] + [pit.proxima_sessao(ses[-1]) or _mais(ses[-1], 1)]
    for dd, s, s2 in zip(days, ses, nxt):
        f = 1.0
        for _, r in pit.cdi_taxas(s, s2):
            f *= 1.0 + r
        cdi[dd] = f - 1.0
    events = []
    for e in pit.eventos(d0, d1):
        k = e.get("isin") or e["ticker"]
        if isins is not None and k not in alvo:
            continue
        x = {kk: v for kk, v in e.items() if kk not in ("isin", "cd_cvm", "to_isin")}
        x["ticker"] = k
        x["ex"] = _d(e["ex"])
        if e.get("pay"):
            x["pay"] = _d(e["pay"])
        if e.get("to_ticker"):
            x["to_ticker"] = e.get("to_isin") or e["to_ticker"]
        events.append(x)
    delist = {}
    for k, v in pit.saidas(d1).items():
        if v["data"] and d0 <= v["data"] <= d1 and (isins is None or k in alvo):
            delist[k] = (_d(v["data"]), v["categoria"] or "outros", v["valor_documentado"])
    m = Market(days=days, close=close, ibov=ibov, cdi=cdi, events=events, delist=delist,
               month_ends={_d(x) for x in pit.fins_de_mes(d0, d1)})
    m.close_compra = close02
    return m


def prepara_simulacao(cfg, pit, d0, d1, hash_modelo_final=None, sinais=None, **params):
    """Monta Sim(market, estrategia(cfg), params_sim(cfg)) sem rodar. Rodar é decisão separada (seção 12).
    Exige a liberação conferida pelo registro (trava.checa_liberacao: especificação em vigor, rc6 ou posterior, com o
    SHA-256 do arquivo), como a etapa 0."""
    from qmodv3.sim import Sim
    import trava
    trava.checa_liberacao()
    m = monta_mercado(pit, d0, d1, hash_modelo_final)
    return Sim(m, estrategia(cfg, pit, sinais), params_sim(cfg, **params), sector={})


# ====================================================================== contagens
def contagens(painel):
    """Contagens de um fim de mês (só sinais)."""
    fs = painel.fichas
    U = [cd for cd, f in fs.items() if f.get("no_universo")]
    out = {"t": painel.t, "universo": len(U)}
    for c in J_CODIGOS + ("J2b", "J2c"):
        out[c] = sum(1 for cd in U if fs[cd]["J"].get(c, {}).get("sinal"))
    out["alerta_j2"] = sum(1 for cd in U if fs[cd].get("alerta_j2"))
    out["elim"] = sum(1 for cd in U if fs[cd]["elim"])
    out["J_nao_avaliavel"] = sum(1 for cd in U if fs[cd]["J_nao_avaliavel"])
    out["P"] = len(painel.P)
    out["fin"] = sum(1 for cd in painel.P if fs[cd]["fin"])
    for d in DIMS:
        out["dim_" + d] = sum(1 for cd in painel.P if painel.dims[cd].get(d) is not None)
    out["Q_base"] = sum(1 for v in painel.q_para(("D1", "D3"))[0].values() if v is not None)
    out["Q_completo"] = sum(1 for v in painel.q_para(DIMS)[0].values() if v is not None)
    out["Q_cfg"] = sum(1 for v in painel.Q_raw.values() if v is not None)
    out["V_def"] = sum(1 for v in painel.V.values() if v is not None)
    out["E"] = len(painel.E)
    out["VCg_adm"] = sum(1 for cd in painel.P if fs[cd]["val"].get("VCg") is not None)
    out["MS_def"] = sum(1 for cd in painel.P if fs[cd].get("MS") is not None)
    out["MS_ge_mu"] = sum(1 for cd in painel.P if fs[cd].get("MS") is not None and fs[cd]["MS"] >= fs[cd]["mu"])
    out["estresse_ok"] = sum(1 for cd in painel.P if fs[cd].get("stress_ok"))
    out["bloqueio8"] = sum(1 for cd in painel.P if fs[cd].get("bloqueio8") is not False)
    out["info_falta"] = sum(1 for cd in U if not fs[cd]["info_ok"])
    out["trava_compra"] = sum(1 for cd in U if fs[cd]["trava_compra"])
    out["G"] = sum(1 for cd in U if fs[cd].get("G"))
    out["G_em_P"] = sum(1 for cd in painel.P if fs[cd].get("G"))
    out["G_em_E"] = sum(1 for cd in painel.E if fs[cd].get("G"))
    out["G_disparos"] = sum(1 for cd in U if (fs[cd].get("trava_estado") or {}).get("disparou_agora"))
    out["G_liberacoes"] = sum(1 for cd in U if (fs[cd].get("trava_estado") or {}).get("liberou_agora"))
    out["eps_def"] = sum(1 for cd in U if fs[cd]["trava"].get("eps") is not None)
    for k in ("hipotese", "nao_identificado"):
        out["mc_" + k] = sum(1 for cd in U if fs[cd]["mc_identificacao"] == k)
        out["mc_deriv_" + k] = sum(1 for cd in U if fs[cd]["mc_ident_derivada"] == k)
    out["mc_incerto"] = sum(1 for cd in U if fs[cd]["mc_incerto"])
    return out


__all__ = ["Config", "configs_etapa", "params_sim", "Sinais", "Painel", "selecao", "sinais_para_sim", "estrategia",
           "monta_mercado", "prepara_simulacao", "contagens", "grupos_em", "GRUPOS", "setor_normalizado", "macro_de"]
