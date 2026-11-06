"""Etapa 0 (seção 12.1, rc6): "v2.1 adaptada à base histórica corrigida". Sinais da v2.1 alimentados pela camada PIT
(pipeline/pit.py).

Decomposição (rc6): `Adaptacoes` desfaz, uma a uma, as quatro adaptações da v2.1 à base corrigida:
  (a) codigo_periodo_inteiro: código de cada empresa pelo volume médio do período de desenvolvimento inteiro
      (jun/2018–out/2026), como a v2.1 fazia (olha à frente de propósito; só para decomposição, marcado);
  (b) capex_zero: capex ausente = 0, como a v2.1;
  (c) bancos_v21: checks 3 e 10 dos bancos pela receita, como o código da v2.1 (bt/src/backtest.py) tratava receita
      ausente: check 3 só pelo lucro e indefinido sem comparação de lucro; check 10 indefinido; banco fora da
      liderança (a base PIT não extrai receita de bancos; a v2.1 usava a conta 3.01 de intermediação financeira);
  (d) sem_units: universo sem units (não contam para a liquidez nem podem ser a classe negociada).
  `Adaptacoes.literal()` = as quatro.
Valor de mercado (emenda rc6, 1): `pit.mc`; com identificação 'nao_identificado', o MC é tratado como ausente (V e o
check 7 indefinidos); 'hipotese' entra normalmente (a etapa 0 não tem compras extras).

O que muda em relação a /home/claude/bt/src/backtest.py são só os dados (seção 1.8, ponto 21):
- universo: U_t da seção 3.2 (com units) em vez dos 114 códigos sobreviventes;
- fundamentos: DFP por DT_RECEB com D+1 (pit.anual, leitura mais antiga disponível) em vez de fund.csv;
- setor: setor_pit (FCA) em cada data; controle estatal: FCA PIT ∪ lista manual da v2.1 (diferenças relatadas);
- valor de mercado: pit.mc (ON+PN, sem units) em vez de preço de um código × ações totais;
- proventos nos sinais (check 2 e dy das financeiras): dividendos e JCP pagos do DFC (pit.anual/pit.ttm);
- volume do check 7: COTAHIST, todas as classes e units da empresa, todos os CODBDI mantidos;
- instrumento de cada empresa: regra da v2.1 (maior volume, sem units quando há ON/PN) nos 63 pregões antes de
  cada revisão de junho.
As regras (9 checks, S9, elegibilidade, V com percentil no setor e no próprio histórico, α, V mínimo, tetos) são as
da v2.1. Nada aqui calcula retorno.
"""
import bisect
import math
import os
import sys
from collections import defaultdict
from dataclasses import dataclass, fields
from datetime import date

AQUI = os.path.dirname(os.path.abspath(__file__))
V3 = os.path.dirname(AQUI)
sys.path.insert(0, os.path.join(V3, "pipeline"))
from pit import PIT, iso  # noqa: E402
import trava  # noqa: E402

START, END = "2018-06-29", "2026-10-30"          # v2.1: START, END
HIST_START = "2013-06-28"                        # v2.1: histórico próprio de V (insumo de sinal, não desempenho)
CHECKS = ["roe", "dividendos", "crescimento", "setor_centenario", "endividamento", "blue_chip",
          "independencia", "lideranca", "idade_empresa"]
ROE_MIN = 0.10
NOT_CENTENARY = {"Comunicação e Informática"}
# lista manual da v2.1 (bt/src/market.py: STATE): cd_cvm -> estatal até (None = no período todo)
# Correções da rc5 (seção 1.8): CESP com o código 2577 (a v2.1 usava 26620, o da holding atual) e Telebrás (11258).
STATE_V21 = {1023: None, 1155: None, 1120: None, 1210: None, 2453: None, 19445: None, 18627: None,
             9512: None, 23159: None, 23795: None, 2437: "2022-06-14", 14311: "2023-08-10",
             14443: "2024-07-22", 24295: "2019-07-23", 2577: "2018-10-19", 11258: None}
MODOS_ESTATAL = ("uniao", "fca", "manual")
PERIODO_INTEIRO = ("2018-06-01", "2026-10-31")  # (a): janela do código da v2.1, só o desenvolvimento
MIN_PREGOES_CODIGO = 60                          # v2.1: close.notna().sum() > 60


@dataclass(frozen=True)
class Adaptacoes:
    """Chaves que desfazem as adaptações da etapa 0 (rc6). Todas False = principal ("v2.1 adaptada")."""
    codigo_periodo_inteiro: bool = False
    capex_zero: bool = False
    bancos_v21: bool = False
    sem_units: bool = False

    @classmethod
    def literal(cls):
        return cls(True, True, True, True)

    def ativas(self):
        return tuple(f.name for f in fields(self) if getattr(self, f.name))

    def rotulo(self):
        return "+".join(self.ativas()) or "adaptada"


def _nan(x):
    return x is None or (isinstance(x, float) and math.isnan(x))


def _mediana(v):
    s = sorted(v)
    n = len(s)
    return None if n == 0 else (s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2)


class Fund:
    """Leitura anual no formato da v2.1 (campos de fund.csv), a partir de pit.anual."""
    __slots__ = ("fin", "banco", "rev", "ebit", "ni_parent", "eq_parent", "debt", "cash", "da", "fco", "capex", "div",
                 "dt_receb", "fonte")

    def __init__(self, a, capex_zero=False):
        self.fin = bool(a.get("_fin"))
        self.banco = a.get("_tipo_plano") == "banco"
        self.rev = a.get("receita")
        self.ni_parent = a.get("lucro_contr")
        self.eq_parent = a.get("pl_contr")
        self.ebit = None if self.fin else a.get("ebit")
        # v2.1: dívida e caixa com as contas ausentes como zero (não financeiras)
        self.debt = None if self.fin else (a.get("divida_cp") or 0.0) + (a.get("divida_lp") or 0.0)
        self.cash = None if self.fin else (a.get("caixa") or 0.0) + (a.get("aplic_fin") or 0.0)
        da = a.get("da")
        self.da = None if self.fin or da is None else (abs(da) or None)
        self.fco = None if self.fin else a.get("fco")
        self.capex = None if self.fin else a.get("capex")      # PIT: sem linha de capex -> ausente (v2.1: zero)
        if capex_zero and not self.fin and self.capex is None:
            self.capex = 0.0                                    # (b): capex ausente = 0, como a v2.1
        self.div = a.get("dividendos")                          # DFC: dividendos + JCP pagos (positivo)
        self.dt_receb = a.get("_dt_receb")
        self.fonte = a.get("_fonte")


class SinaisV21:
    def __init__(self, pit=None, modo_estatal="uniao", adaptacoes=None, log=print):
        assert modo_estatal in MODOS_ESTATAL
        self.p = pit or PIT()
        self.modo_estatal = modo_estatal
        self.ad = adaptacoes or Adaptacoes()
        self._f = {}
        self._u = {}
        self._cod_inteiro = None
        self.diferencas_estatal = []
        if self.ad.codigo_periodo_inteiro and log:
            log("AVISO (etapa 0, --codigo-periodo-inteiro): o código de cada empresa é escolhido pelo volume médio de "
                "%s a %s inteiro, como a v2.1; isso olha à frente de propósito e só serve à decomposição." % PERIODO_INTEIRO)

    # ------------------------------------------------------------------ dados
    def universo(self, d):
        d = iso(d)
        if d not in self._u:
            self._u[d] = self.p.universo(d, units=not self.ad.sem_units)
        return self._u[d]

    def f(self, cd, fy, d):
        k = (cd, fy, iso(d))
        if k not in self._f:
            a = self.p.anual(cd, fy, d)
            self._f[k] = None if a is None else Fund(a, capex_zero=self.ad.capex_zero)
        return self._f[k]

    def last_fy(self, cd, d):
        return self.p.ultimo_exercicio(cd, d)

    def setor(self, cd, d):
        s = self.p.setor(cd, d)
        return (s or {}).get("setor") or "Sem setor"

    def estatal(self, cd, d):
        """Controle estatal em d: FCA PIT (controle_norm ESTATAL/ESTATAL_HOLDING) e lista manual da v2.1."""
        c = self.p.controle(cd, d)
        fca = None if c is None else c["estatal"]
        st = STATE_V21.get(cd, "x")
        man = st is None or (st != "x" and iso(d) < st)
        if fca is not None and fca != man:
            self.diferencas_estatal.append((iso(d), cd, fca, man))
        if self.modo_estatal == "fca":
            return bool(fca) if fca is not None else man
        if self.modo_estatal == "manual":
            return man
        return bool(fca) or man

    def instrumento(self, cd, d):
        """Regra da v2.1: maior volume financeiro, sem units quando há ON/PN; aqui pelos 63 pregões até d, inclusive
        (CODBDI 02). (a) codigo_periodo_inteiro: pelo volume médio do desenvolvimento inteiro; (d) sem_units: nunca
        uma unit."""
        if self.ad.codigo_periodo_inteiro:
            return self.codigos_periodo_inteiro().get(cd)
        cands = []
        for isin in self.p.isins_cd.get(cd, ()):
            g = self.p.papel[isin]["grupo"]
            if g not in ("ON", "PN", "UNT"):
                continue
            if g == "UNT" and (self.ad.sem_units or not self.p.unit_propria(isin, d)[0]):
                continue
            n, vol, _ = self.p.liquidez(isin, d)
            if vol > 0:
                cands.append((g, vol, isin))
        acoes = [c for c in cands if c[0] != "UNT"]
        pool = acoes or cands
        return max(pool, key=lambda c: (c[1], c[2]))[2] if pool else None

    def codigos_periodo_inteiro(self):
        """(a) Código da v2.1 escolhido uma vez por empresa: maior volume médio CODBDI 02 por pregão com negócio em
        PERIODO_INTEIRO (jun/2018–out/2026), com mais de 60 pregões com negócio, sem units quando há ON/PN. Olha à
        frente de propósito (decomposição). Nunca lê volumes da amostra reservada (jul/2012–mai/2018)."""
        if self._cod_inteiro is not None:
            return self._cod_inteiro
        a, b = PERIODO_INTEIRO
        assert date.fromisoformat(a) >= trava.DESENVOLVIMENTO[0] and date.fromisoformat(b) <= trava.DESENVOLVIMENTO[1]
        trava.checa_janela(date.fromisoformat(a), date.fromisoformat(b))
        j0 = bisect.bisect_left(self.p.sess, a)
        j1 = bisect.bisect_right(self.p.sess, b) - 1
        out = {}
        for cd, isins in self.p.isins_cd.items():
            cands = []
            for isin in isins:
                g = self.p.papel[isin]["grupo"]
                if g not in ("ON", "PN", "UNT"):
                    continue
                if g == "UNT" and (self.ad.sem_units or not self.p.unit_propria(isin, b)[0]):
                    continue
                s = self.p._serie(isin)
                if s is None:
                    continue
                i02 = s["i02"]
                lo, hi = bisect.bisect_left(i02, j0), bisect.bisect_right(i02, j1)
                if hi - lo > MIN_PREGOES_CODIGO:
                    cands.append((g, (s["vcum02"][hi] - s["vcum02"][lo]) / (hi - lo), isin))
            acoes = [c for c in cands if c[0] != "UNT"]
            pool = acoes or cands
            if pool:
                out[cd] = max(pool, key=lambda c: (c[1], c[2]))[2]
        self._cod_inteiro = out
        return out

    def mcap(self, cd, d):
        """MC de pit.mc; ausente quando a identificação é 'nao_identificado' (emenda rc6, 1: V indefinido)."""
        m = self.p.mc(cd, d)
        if m is None or m["mc"] is None or m.get("identificacao") == "nao_identificado":
            return None
        return m["mc"]

    def ipca_dec(self, y, d):
        i = self.p.ipca(d)
        if i is None or i["mes"] < "%d-12" % y:
            return None
        return self.p.ipca_mes("%d-12" % y)

    def volume_cd(self, cd, d, n=63):
        """Volume financeiro diário da empresa (todas as classes e units, todos os CODBDI mantidos) nos n pregões
        até d: lista com None nos pregões sem negócio em nenhum papel (v2.1: sum(min_count=1).tail(63))."""
        ses = self.p.sessoes(None, d)[-n:]
        out = []
        for s in ses:
            tot, algum = 0.0, False
            for isin in self.p.isins_cd.get(cd, ()):
                if self.p.papel[isin]["grupo"] not in ("ON", "PN", "UNT"):
                    continue
                v = self._vol_dia(isin, s)
                if v is not None:
                    tot += v
                    algum = True
            out.append(tot if algum else None)
        return out

    def _vol_dia(self, isin, s):
        ser = self.p._serie(isin)
        if ser is None:
            return None
        j = self.p.sidx[s]
        k = bisect.bisect_left(ser["i"], j)
        return ser["v"][k] if k < len(ser["i"]) and ser["i"][k] == j else None

    def primeiro_negocio(self, cd):
        best = None
        for isin in self.p.isins_cd.get(cd, ()):
            ser = self.p._serie(isin)
            if ser is not None and len(ser["i"]):
                d = self.p.sess[ser["i"][0]]
                best = d if best is None or d < best else best
        return best

    # ------------------------------------------------------------------ checks (bt/src/backtest.py: checks)
    def checks(self, cd, R, rev_leader):
        L = self.last_fy(cd, R)
        out = dict.fromkeys(CHECKS)
        if L is None:
            return out, None
        F = {t: self.f(cd, t, R) for t in range(L - 5, L + 1)}
        fin = F[L].fin
        # 1 ROE
        roes, ok_eq = [], True
        for t in range(L - 4, L + 1):
            a, b = F.get(t), F.get(t - 1)
            if a is None or _nan(a.ni_parent) or _nan(a.eq_parent):
                roes = None
                break
            eq = a.eq_parent if (b is None or _nan(b.eq_parent)) else (a.eq_parent + b.eq_parent) / 2
            ok_eq &= a.eq_parent > 0
            roes.append(a.ni_parent / eq if eq > 0 else -1)
        out["roe"] = None if roes is None else bool(ok_eq and _mediana(roes) > ROE_MIN)
        # 2 dividendos: exercícios L-4..L com dividendos/JCP pagos no DFC (regra PIT dos sinais)
        first = self.primeiro_negocio(cd)
        if first is None or first > "%d-01-31" % (L - 4):
            out["dividendos"] = None
        else:
            anos = [F.get(t) for t in range(L - 4, L + 1)]
            if any(a is None or a.div is None for a in anos):
                out["dividendos"] = None
            else:
                out["dividendos"] = sum(a.div > 0 for a in anos) >= 4
        # 3 crescimento real
        a, b = F.get(L), F.get(L - 5)
        i1, i0 = self.ipca_dec(L, R), self.ipca_dec(L - 5, R)
        if a is None or b is None or not i1 or not i0:
            out["crescimento"] = None
        else:
            g = []
            if not a.banco and not _nan(a.rev) and not _nan(b.rev) and b.rev > 0 and a.rev > 0:
                g.append((a.rev / b.rev) / (i1 / i0) > 1)
            if not _nan(a.ni_parent) and not _nan(b.ni_parent) and b.ni_parent > 0 and a.ni_parent > 0:
                g.append((a.ni_parent / b.ni_parent) / (i1 / i0) > 1)
            # bancos (rc5): sem receita na base, o check 3 usa só o lucro dos controladores
            # (c) bancos_v21: como o código da v2.1 com receita ausente: indefinido sem comparação de lucro
            ref = a.ni_parent if (a.banco and not self.ad.bancos_v21) else a.rev
            out["crescimento"] = any(g) if g else (False if not _nan(ref) else None)
        # 4 setor centenário
        out["setor_centenario"] = self.setor(cd, R) not in NOT_CENTENARY
        # 6 DL/EBITDA < 2 nos 5 exercícios (não financeiras)
        if fin:
            out["endividamento"] = None
        else:
            res = []
            for t_ in range(L - 4, L + 1):
                x = F.get(t_)
                if x is None or _nan(x.ebit) or _nan(x.debt) or _nan(x.cash):
                    res = None
                    break
                dl, ebitda = x.debt - x.cash, x.ebit + (0 if _nan(x.da) else x.da)
                res.append(dl <= 0 or (ebitda > 0 and dl / ebitda < 2))
            out["endividamento"] = None if res is None else all(res)
        # 7 blue chip
        mc = self.mcap(cd, R)
        fv = [v for v in self.volume_cd(cd, R) if v is not None]
        out["blue_chip"] = None if mc is None or len(fv) < 40 else bool(mc >= 10e9 and sum(fv) / len(fv) >= 50e6)
        # 9 independência (controle estatal)
        out["independencia"] = not self.estatal(cd, R)
        # 10 liderança
        # bancos (rc5): liderança pelo maior lucro dos controladores entre os bancos do setor
        if a is not None and a.banco and not self.ad.bancos_v21:
            out["lideranca"] = None if _nan(a.ni_parent) else bool(rev_leader.get(("banco", self.setor(cd, R))) == cd)
        else:
            out["lideranca"] = None if a is None or _nan(a.rev) else bool(rev_leader.get(self.setor(cd, R)) == cd)
        # 11 idade
        fd = self.p.fundacao(cd, R)
        if not fd:
            out["idade_empresa"] = None
        else:
            r = date.fromisoformat(iso(R))
            try:
                lim = r.replace(year=r.year - 30)
            except ValueError:
                lim = r.replace(year=r.year - 30, day=28)
            out["idade_empresa"] = fd["data"] <= lim.isoformat()
        return out, L

    def leaders(self, R):
        """Maior receita por setor PIT entre todas as companhias com DFP do último exercício disponível; para os
        bancos (plano de contas de banco, sem receita na base), maior lucro dos controladores entre os bancos do setor
        (chave ('banco', setor))."""
        best = {}
        for cd in self.p.docs:
            L = self.last_fy(cd, R)
            if L is None or L < int(iso(R)[:4]) - 2:
                continue
            r = self.f(cd, L, R)
            if r is None:
                continue
            s = self.setor(cd, R)
            if r.banco and self.ad.bancos_v21:                  # (c): receita ausente, fora da liderança (v2.1)
                continue
            if r.banco:                                         # bancos: maior lucro dos controladores (rc5)
                k, v = ("banco", s), r.ni_parent
            else:
                k, v = s, r.rev
            if _nan(v):
                continue
            if k not in best or v > best[k][1]:
                best[k] = (cd, v)
        return {s: v[0] for s, v in best.items()}

    def revisao(self, R):
        """Revisão anual de junho: checks, S9, elegibilidade (ok) e instrumento, para as empresas de U_R."""
        R = iso(R)
        U = self.universo(R)
        lead = self.leaders(R)
        rv = {}
        for cd, m in U.items():
            if not isinstance(cd, int) or not m.incluida:
                continue
            ch, L = self.checks(cd, R, lead)
            n = sum(v is True for v in ch.values())
            miss = sum(v is None for v in ch.values())
            rv[cd] = dict(S9=2 * n - 9, N=n, miss=miss, L=L, ok=(miss <= 2 and 2 * n - 9 >= 1 and L is not None),
                          instrumento=self.instrumento(cd, R), setor=self.setor(cd, R), via_unit=m.via_unit, **ch)
        return rv

    # ------------------------------------------------------------------ valuation (bt/src/backtest.py)
    def painel(self, d, cds=None):
        """Métricas de V no fim de mês d para as empresas de U_d (ou cds)."""
        d = iso(d)
        if cds is None:
            cds = [cd for cd, m in self.universo(d).items() if isinstance(cd, int) and m.incluida]
        rows = []
        for cd in cds:
            mc = self.mcap(cd, d)
            L = self.last_fy(cd, d)
            if mc is None or L is None or mc <= 0:
                continue
            x = self.f(cd, L, d)
            if x is None:
                continue
            r = dict(date=d, cd=cd, fin=int(x.fin), mcap=mc, sector=self.setor(cd, d))
            r["ey"] = x.ni_parent / mc if not _nan(x.ni_parent) else None
            if x.fin:
                r["by"] = x.eq_parent / mc if not _nan(x.eq_parent) else None
                t = self.p.ttm(cd, d)
                dv = None if t is None else t.get("dividendos")
                r["dy"] = dv / mc if dv is not None else None          # DFC 12 meses / MC (regra PIT)
            else:
                ev = mc + x.debt - x.cash if not _nan(x.debt) else None
                r["ebit_ev"] = x.ebit / ev if (ev is not None and ev > 0 and not _nan(x.ebit)) else None
                r["fcfy"] = (x.fco + x.capex) / mc if (not _nan(x.fco) and not _nan(x.capex)) else None
            rows.append(r)
        return rows

    @staticmethod
    def v_scores(paineis):
        """V por (data, empresa): média por métrica de (percentil no setor ou no universo + percentil no próprio
        histórico de até 60 meses, com ≥ 24)/2; ≥ 2 métricas. paineis: lista de linhas em ordem de data."""
        mets = {0: ["ey", "ebit_ev", "fcfy"], 1: ["ey", "by", "dy"]}
        por_data = defaultdict(list)
        for r in paineis:
            por_data[r["date"]].append(r)
        out, hist = {}, {}
        for d in sorted(por_data):
            g = por_data[d]
            for fin in (0, 1):
                gg = [r for r in g if r["fin"] == fin]
                for m in mets[fin]:
                    vals = [(r["cd"], r["sector"], r[m]) for r in gg if r.get(m) is not None]
                    if not vals:
                        continue
                    by_sec = defaultdict(list)
                    for cd, sec, v in vals:
                        by_sec[sec].append(v)
                    allv = [v for _, _, v in vals]
                    for cd, sec, v in vals:
                        peers = by_sec[sec] if len(by_sec[sec]) >= 5 else allv
                        cs = (sum(u < v for u in peers) + 0.5 * sum(u == v for u in peers)) / len(peers)
                        h = hist.get((cd, m), [])[-60:]
                        parts = [cs]
                        if len(h) >= 24:
                            parts.append((sum(u < v for u in h) + 0.5 * sum(u == v for u in h)) / len(h))
                        out.setdefault((d, cd), []).append(sum(parts) / len(parts))
                        hist.setdefault((cd, m), []).append(v)
        return {k: (sum(v) / len(v) if len(v) >= 2 else None) for k, v in out.items()}

    # ------------------------------------------------------------------ tudo
    def construir(self, inicio=START, fim=END, hist_inicio=HIST_START, log=print):
        """Revisões de junho, painel de V (desde hist_inicio, só insumo de sinal), setor e instrumento por mês."""
        meses = self.p.fins_de_mes(hist_inicio, fim)
        paineis = []
        for d in meses:
            paineis.extend(self.painel(d))
            if log and d[5:7] == "12":
                log("painel", d, len(paineis))
        V = self.v_scores(paineis)
        reviews = {}
        for d in self.p.fins_de_mes(inicio, fim):
            if d[5:7] == "06":
                reviews[int(d[:4])] = self.revisao(d)
                if log:
                    log("revisao", d, sum(x["ok"] for x in reviews[int(d[:4])].values()))
        setores, instr = {}, {}
        for d in self.p.fins_de_mes(inicio, fim):
            U = self.universo(d)
            setores[d] = {cd: self.setor(cd, d) for cd in U if isinstance(cd, int)}
        return {"V": V, "paineis": paineis, "reviews": reviews, "setores": setores,
                "diferencas_estatal": sorted(set(self.diferencas_estatal)), "modo_estatal": self.modo_estatal,
                "adaptacoes": self.ad.ativas(), "rotulo": self.ad.rotulo(),
                "olha_a_frente": self.ad.codigo_periodo_inteiro}
