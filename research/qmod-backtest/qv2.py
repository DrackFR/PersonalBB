"""Modelo quantamental v2: vetos -> qualidade (S, Q) -> valuation (V, filtro) -> carteira-alvo -> aporte.

Referência de implementação, só biblioteca padrão. Os dados de entrada (checks, métricas, preços)
vêm prontos; a coleta é responsabilidade da camada de dados do terminal.
"""

from dataclasses import dataclass, field
from math import floor, sqrt

CRITERIOS = (
    "roe", "dividendos", "crescimento", "setor_centenario", "boa_gestao", "endividamento",
    "blue_chip", "inovacao", "independencia", "lideranca", "idade_empresa",
)


@dataclass(frozen=True)
class Params:
    s_min: int = 1                 # nota mínima para entrar na carteira-alvo (6 de 11 checks)
    max_faltantes: int = 2         # mais que isso -> ficha incompleta, sem alocação
    alpha: float = 0.70            # peso da qualidade em T = alpha*Q + (1-alpha)*V
    v_min: float = 0.30            # filtro relativo: abaixo disso não compra
    ancora_absoluta: bool = False  # True exige preço <= teto de Graham*/Bazin*/DCF (variante do backtest)
    tolerancia_ancora: float = 0.0
    juro_real: float = 0.07        # NTN-B longa (atualizar na data de referência)
    premio_risco: float = 0.04
    pvp_max_graham: float = 1.5
    dy_min_bazin: float = 0.06
    teto_empresa: float = 0.25
    teto_setor: float = 0.40
    folga_alvo: float = 0.50       # a sobra do aporte pode levar uma posição até alvo x 1,5 (e nunca acima do teto)
    ordem_minima: float = 100.0    # R$; ordens menores não são enviadas


@dataclass
class Empresa:
    ticker: str
    setor: str
    preco: float
    checks: dict                   # critério -> True / False / None (sem dado)
    veto_corrupcao: bool | None    # True = vetada, None = não avaliado
    veto_obsoleto: bool | None
    v: float | None = None         # Valuation Score relativo (0 = mais cara, 1 = mais barata)
    lpa_medio_3a: float | None = None
    vpa: float | None = None
    dpa_medio_5a: float | None = None
    preco_dcf: float | None = None
    posicao: float = 0.0           # valor de mercado da posição atual, R$
    out: dict = field(default_factory=dict)


# ------------------------------------------------------------------ camada 1 e 2

def nota(checks: dict) -> tuple[int, int, int]:
    """(S, N, faltantes). Check sem dado conta como negativo."""
    if set(checks) != set(CRITERIOS):
        raise ValueError(f"esperados os 11 critérios, recebidos {sorted(checks)}")
    if any(v not in (True, False, None) for v in checks.values()):
        raise ValueError("cada check deve ser True, False ou None")
    n = sum(v is True for v in checks.values())
    faltantes = sum(v is None for v in checks.values())
    return 2 * n - len(CRITERIOS), n, faltantes


def status(e: Empresa, p: Params) -> str:
    if e.veto_corrupcao is None or e.veto_obsoleto is None:
        return "pendente"
    if e.veto_corrupcao or e.veto_obsoleto:
        return "vetada"
    s, _, faltantes = nota(e.checks)
    if faltantes > p.max_faltantes:
        return "incompleta"
    return "elegivel" if s >= p.s_min else "nota_baixa"


# ------------------------------------------------------------------ camada 3

def percentil_cs(x: float, universo: list[float]) -> float:
    """Posição de x entre os pares (0..1), com empates contando meio."""
    if not universo:
        raise ValueError("universo vazio")
    menores = sum(u < x for u in universo)
    iguais = sum(u == x for u in universo)
    return (menores + 0.5 * iguais) / len(universo)


def percentil_ts(x: float, historico: list[float]) -> float:
    return percentil_cs(x, historico)


def valuation_score(metricas: dict[str, tuple[float, list[float], list[float]]], minimo: int = 2) -> float | None:
    """metricas: nome -> (valor atual, valores dos pares, histórico próprio 5a).
    Todas as métricas devem estar no formato 'maior = mais barato' (yields)."""
    notas = []
    for valor, pares, hist in metricas.values():
        partes = []
        if pares:
            partes.append(percentil_cs(valor, pares))
        if hist:
            partes.append(percentil_ts(valor, hist))
        if partes:
            notas.append(sum(partes) / len(partes))
    return sum(notas) / len(notas) if len(notas) >= minimo else None


def graham_ajustado(lpa: float | None, vpa: float | None, p: Params) -> float | None:
    if not lpa or not vpa or lpa <= 0 or vpa <= 0:
        return None
    k = p.pvp_max_graham / (p.juro_real + p.premio_risco)   # 1,5 x 15 = 22,5 no original
    return sqrt(k * lpa * vpa)


def bazin_ajustado(dpa: float | None, p: Params) -> float | None:
    if not dpa or dpa <= 0:
        return None
    return dpa / max(p.dy_min_bazin, p.juro_real)


def preco_teto(e: Empresa, p: Params) -> float | None:
    tetos = [t for t in (graham_ajustado(e.lpa_medio_3a, e.vpa, p), bazin_ajustado(e.dpa_medio_5a, p), e.preco_dcf)
             if t is not None]
    return max(tetos) if tetos else None


def pode_comprar(e: Empresa, p: Params) -> tuple[bool, str]:
    if e.v is None:
        return False, "valuation indisponível"
    if e.v < p.v_min:
        return False, f"V={e.v:.2f} < {p.v_min:.2f}"
    if p.ancora_absoluta:
        teto = preco_teto(e, p)
        if teto is not None and e.preco > teto * (1 + p.tolerancia_ancora):
            return False, f"preço {e.preco:.2f} > teto {teto:.2f}"
    return True, "ok"


# ------------------------------------------------------------------ camada 4 e 5

def water_fill(score: dict[str, float], cap_nome: dict[str, float], grupo: dict[str, str],
               cap_grupo: dict[str, float], orcamento: float, tol: float = 1e-12) -> dict[str, float]:
    """Distribui `orcamento` proporcionalmente a `score`, respeitando teto por nome e por grupo.
    O que não couber fica sem alocar (caixa)."""
    w = {k: 0.0 for k in score}
    livres = {k for k, s in score.items() if s > 0 and cap_nome[k] > tol and cap_grupo[grupo[k]] > tol}
    restante = orcamento
    while restante > tol and livres:
        soma = sum(score[k] for k in livres)
        lam = restante / soma
        for k in livres:
            lam = min(lam, (cap_nome[k] - w[k]) / score[k])
        for g in {grupo[k] for k in livres}:
            usado = sum(w[k] for k in w if grupo[k] == g)
            s_g = sum(score[k] for k in livres if grupo[k] == g)
            lam = min(lam, (cap_grupo[g] - usado) / s_g)
        for k in livres:
            w[k] += lam * score[k]
        restante -= lam * soma
        cheios_g = {g for g in cap_grupo if cap_grupo[g] - sum(w[k] for k in w if grupo[k] == g) <= tol}
        livres = {k for k in livres if cap_nome[k] - w[k] > tol and grupo[k] not in cheios_g}
    return w


def carteira_alvo(empresas: list[Empresa], p: Params) -> dict[str, float]:
    t = {}
    for e in empresas:
        e.out["status"] = status(e, p)
        s, n, _ = nota(e.checks)
        e.out.update(S=s, N=n, Q=max(0, s) / len(CRITERIOS))
        e.out["T"] = p.alpha * e.out["Q"] + (1 - p.alpha) * (e.v if e.v is not None else 0.0)
        if e.out["status"] == "elegivel":
            t[e.ticker] = e.out["T"]
    setor = {e.ticker: e.setor for e in empresas if e.ticker in t}
    return water_fill(t, {k: p.teto_empresa for k in t}, setor, {g: p.teto_setor for g in set(setor.values())}, 1.0)


def aporte(empresas: list[Empresa], capital: float, p: Params) -> dict:
    alvo = carteira_alvo(empresas, p)
    por = {e.ticker: e for e in empresas}
    patrimonio = sum(e.posicao for e in empresas) + capital
    compravel = {}
    for e in empresas:
        ok, motivo = pode_comprar(e, p)
        e.out["compra"] = motivo
        compravel[e.ticker] = ok and e.ticker in alvo
    # 1) preencher a distância até o alvo
    gap = {k: max(0.0, alvo[k] * patrimonio - por[k].posicao) for k in alvo if compravel[k]}
    for g in {por[k].setor for k in gap}:          # o teto do setor vale já nesta etapa
        folga_g = max(0.0, p.teto_setor * patrimonio - sum(e.posicao for e in empresas if e.setor == g))
        do_setor = [k for k in gap if por[k].setor == g]
        soma_g = sum(gap[k] for k in do_setor)
        if soma_g > folga_g:
            for k in do_setor:
                gap[k] *= folga_g / soma_g
    soma_gap = sum(gap.values())
    a = {k: (capital * g / soma_gap if soma_gap > capital else g) for k, g in gap.items()}
    # 2) sobra: proporcional ao alvo, até alvo x (1 + folga), teto por empresa e teto por setor; o resto fica em caixa
    sobra = capital - sum(a.values())
    if sobra > 1e-9 and a:
        setor = {k: por[k].setor for k in a}
        lim = {k: min(p.teto_empresa, alvo[k] * (1 + p.folga_alvo)) for k in a}
        cap_n = {k: max(0.0, lim[k] * patrimonio - por[k].posicao - a[k]) for k in a}
        cap_g = {}
        for g in set(setor.values()):
            ocupado = sum(e.posicao for e in empresas if e.setor == g) + sum(a[k] for k in a if setor[k] == g)
            cap_g[g] = max(0.0, p.teto_setor * patrimonio - ocupado)
        extra = water_fill({k: alvo[k] for k in a}, cap_n, setor, cap_g, sobra)
        a = {k: a[k] + extra[k] for k in a}
    # 3) arredondar para ações inteiras e respeitar a ordem mínima
    ordens = {}
    for k, valor in a.items():
        q = floor(valor / por[k].preco)
        if q * por[k].preco >= p.ordem_minima:
            ordens[k] = (q, q * por[k].preco)
    gasto = sum(v for _, v in ordens.values())
    return {"alvo": alvo, "aporte_teorico": a, "ordens": ordens, "caixa": capital - gasto, "patrimonio": patrimonio,
            "sobra_nao_alocada": capital - sum(a.values())}


# ------------------------------------------------------------------ exemplo

def _checks(n: int, falta: int = 0) -> dict:
    vals = [True] * n + [None] * falta + [False] * (11 - n - falta)
    return dict(zip(CRITERIOS, vals))


EXEMPLO = [
    Empresa("ALFA3", "Utilidade pública", 36.0, _checks(10), False, False, v=0.60,
            lpa_medio_3a=4.0, vpa=25.0, dpa_medio_5a=2.8, posicao=2000),
    Empresa("BETA4", "Utilidade pública", 22.0, _checks(9), False, False, v=0.45,
            lpa_medio_3a=2.2, vpa=14.0, dpa_medio_5a=1.6, posicao=2500),
    Empresa("GAMA3", "Utilidade pública", 15.0, _checks(8), False, False, v=0.70,
            lpa_medio_3a=1.6, vpa=11.0, dpa_medio_5a=1.1, posicao=0),
    Empresa("DELT3", "Financeiro", 30.0, _checks(9), False, False, v=0.55,
            lpa_medio_3a=3.5, vpa=24.0, dpa_medio_5a=2.4, posicao=2000),
    Empresa("EPSI3", "Bens industriais", 50.0, _checks(8), False, False, v=0.20,
            lpa_medio_3a=2.0, vpa=10.0, dpa_medio_5a=0.9, posicao=1500),
    Empresa("ZETA3", "Consumo", 12.0, _checks(7), False, False, v=0.80,
            lpa_medio_3a=1.3, vpa=9.0, dpa_medio_5a=0.85, posicao=0),
    Empresa("ETA3", "Petróleo e gás", 35.0, _checks(10), True, False, v=0.90,
            lpa_medio_3a=6.0, vpa=30.0, dpa_medio_5a=4.0, posicao=0),
    Empresa("TETA3", "Consumo", 18.0, _checks(5), False, False, v=0.75,
            lpa_medio_3a=1.0, vpa=8.0, dpa_medio_5a=0.6, posicao=0),
]

if __name__ == "__main__":
    p = Params()
    r = aporte(EXEMPLO, 10_000.0, p)
    print(f"Patrimônio após aporte: R$ {r['patrimonio']:,.2f}")
    print(f"{'Ticker':6} {'Setor':17} {'N':>2} {'S':>3} {'Q':>5} {'V':>5} {'T':>5} {'Status':10} {'Teto':>7} {'Alvo':>6}"
          f" {'Atual':>7} {'Aporte':>8} {'Ordem':>12}  Compra")
    for e in EXEMPLO:
        o = e.out
        teto = preco_teto(e, p)
        q, val = r["ordens"].get(e.ticker, (0, 0.0))
        print(f"{e.ticker:6} {e.setor:17} {o['N']:>2} {o['S']:+3d} {o['Q']:5.3f} {e.v:5.2f} {o['T']:5.3f} {o['status']:10}"
              f" {teto:7.2f} {r['alvo'].get(e.ticker, 0):6.1%} {e.posicao:7.0f} {r['aporte_teorico'].get(e.ticker, 0):8.2f}"
              f" {q:>4} x {e.preco:5.2f}  {o['compra']}")
    print(f"Soma do alvo: {sum(r['alvo'].values()):.4f} | sobra não alocada: R$ {r['sobra_nao_alocada']:,.2f}"
          f" | caixa após ordens: R$ {r['caixa']:,.2f}")
