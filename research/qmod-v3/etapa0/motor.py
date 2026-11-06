"""Motor da etapa 0 ("v2.1 adaptada à base histórica corrigida", rc6): carteira da v2.1 (bt/src/backtest.py: simulate)
com os dados da seção 3.

Regras da v2.1 mantidas: revisão anual em junho (elegíveis = ok), saída só depois de duas revisões seguidas fora,
alvo por water_fill de T = α·Q + (1−α)·V (V ausente conta 0) com tetos de 25% por empresa e 40% por setor, venda
por concentração acima de 35% até 25%, compra só com V ≥ 0,30, preenchimento das distâncias com o teto do setor, sobra
proporcional ao alvo até alvo × 1,5, aporte de R$ 1.000 no fim do mês, custo de 0,1%, quantidades fracionárias.

Dados pela seção 3 (o que muda):
- execução principal (`execucao='fechamento_t'`, decisão da rc5): como na v2.1, no fechamento do próprio fim de mês t;
  sem negócio em t (compras: só no CODBDI 02), a ordem segue para os pregões seguintes (compra cancelada depois de 10
  pregões, o dinheiro fica no caixa; venda pendente até haver negócio). Sensibilidade `secao31`: fechamento do
  primeiro pregão depois de t com negócio, como na seção 3.1;
- caixa rende o CDI de cada dia útil bancário, inclusive feriados só da B3;
- proventos a receber na data-ex (não financiam compras) e caixa no pagamento; JCP líquido de 15%; estimados nos
  cenários base / 50% / zero;
- desdobramentos, trocas de código, incorporações por ações e espécie pela base de eventos; evento de quantidade sem
  razão bloqueia compras da empresa e marca a trajetória como não validada;
- saídas da bolsa na data documentada (ou no cancelamento) pelo valor documentado ou pelo cenário da seção 3.6;
  suspensas carregadas pelo último preço;
- posições por ISIN, somadas por empresa (uma empresa, uma posição): trocar o instrumento não força venda.

Correções da aprovação de metodologia e da rc6:
- B1: no pregão d, o CDI de [pregão anterior, d) rende antes de os proventos pagos em d entrarem no caixa (enquanto
  eram proventos a receber, não rendiam). Os pagamentos do dia ficam em `_a_creditar` e entram em K depois do CDI e
  antes das execuções do dia (`_credita`, chamado por `run` e no início de `_executa`);
- execução `fechamento_t`: a compra sem negócio tem 10 tentativas no total, contando a do próprio t (antes, 11);
- `sem_units` (decomposição (d)): nenhuma compra em unit;
- proveniência do caixa estimado (`rastrear_estimados`, não muda nenhum número do motor): em K e nos proventos a
  receber, a parte que veio de créditos com `credito_estimado`; cada débito de K tira dela a mesma proporção
  (pro rata); o CDI mantém as proporções. Relatório em `caixa_estimado()` (chaves de qmodv3/sim.py).

Este módulo não é executado na construção da camada PIT: `Motor.run` só roda depois do registro da rc5 e das
aprovações, e chama trava.checa_janela.
"""
import bisect
import math
import os
import sys
from dataclasses import dataclass
from datetime import date

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(AQUI), "pipeline"))
sys.path.insert(0, "/home/claude/bt/src")
import trava  # noqa: E402
from qv2 import water_fill  # noqa: E402  (referência da v2.1, só biblioteca padrão)

# seção 3.6: fração do último preço por motivo em (base, pessimista, otimista)
EXIT = {"voluntario": (1.0, 0.8, 1.0), "incorporacao": (1.0, 0.8, 1.0), "migracao": (1.0, 0.8, 1.0),
        "falencia": (0.0, 0.0, 0.25), "liquidacao": (0.0, 0.0, 0.25), "extincao": (0.0, 0.0, 0.25),
        "oficio": (0.0, 0.0, 0.25), "outros": (1.0, 0.5, 1.0)}
SCEN_SAIDA = {"base": 0, "pess": 1, "otim": 2}
SCEN_EST = {"base": 1.0, "50": 0.5, "zero": 0.0}
PRIO = {"div": 0, "jcp": 0, "rights": 0, "inkind": 1, "split": 2, "split_unknown": 2, "convert": 3,
        "merger_shares": 3}
QTY_KINDS = ("split", "split_unknown", "inkind", "convert", "merger_shares")


@dataclass(frozen=True)
class ParamsV21:
    alpha: float = 0.7
    vmin: float = 0.30
    cap_emp: float = 0.25
    cap_set: float = 0.40
    folga: float = 0.50
    trim: float = 0.35
    cost: float = 0.001
    aporte: float = 1000.0
    jcp_ir: float = 0.15
    janela_exec: int = 10
    execucao: str = "fechamento_t"      # fechamento_t (principal, v2.1) | secao31 (sensibilidade)
    cenario_estimados: str = "base"      # base | 50 | zero (eventos estimados; seção 3.5)
    cenario_saida: str = "base"          # base | pess | otim (seção 3.6, sem documento)
    inicio: str = "2018-06-29"
    fim: str = "2026-10-30"
    sem_units: bool = False              # decomposição (d): units não são compráveis
    adaptacoes: tuple = ()               # rótulo das adaptações desfeitas (decomposição da etapa 0, rc6)
    rastrear_estimados: bool = True      # proveniência do caixa estimado (só relato)


@dataclass
class Ordem:
    cd: int
    isin: str
    lado: str             # compra | venda
    valor: float = 0.0    # compras: ordem por valor
    qtd: float = 0.0      # vendas
    criada: int = 0
    motivo: str = ""


class Motor:
    def __init__(self, fonte, sinais, params=None):
        self.f, self.s, self.p = fonte, sinais, params or ParamsV21()
        self.dias = fonte.sessoes(self.p.inicio, self.p.fim)
        self.fins = set(fonte.fins_de_mes(self.p.inicio, self.p.fim))
        self.pos = {}              # isin -> quantidade (fracionária, como na v2.1)
        self.ult = {}              # isin -> último preço
        self.K = 0.0
        self.drec = []             # [isin, pagamento, valor líquido, status, crédito estimado]
        self._a_creditar = []      # pagamentos do dia, creditados em K depois do CDI (B1)
        self.prov = {"K_est": 0.0, "cred_est": 0.0, "cred_prov": 0.0, "aportes": 0.0, "compras": 0.0,
                     "compras_est": 0.0, "frac_W": []}
        self.ordens = []
        self.out_count = {}
        self.U, self.S9, self.inst = set(), {}, {}
        self.no_buy, self.dead, self.saiu = set(), set(), set()
        self.alvo = {}
        self.flags = {"nao_validada": [], "estimados": 0, "datas_deslocadas": 0, "canceladas": [],
                      "saidas": [], "eventos_sem_isin": 0}
        self.pm = {"total": 0, "afetados": 0}
        self.est_mes, self.est_qtd = set(), set()
        self.log, self.fills = [], []
        self.ev_ex, self.ev_pay = {}, {}
        for e in fonte.eventos():
            if not e.get("isin"):
                self.flags["eventos_sem_isin"] += 1
                continue
            s = self._sessao(e["ex"])
            if s is None or s < self.dias[0]:
                continue
            if s != e["ex"]:
                self.flags["datas_deslocadas"] += 1
            self.ev_ex.setdefault(s, []).append(e)
        for v in self.ev_ex.values():
            v.sort(key=lambda e: PRIO.get(e["kind"], 9))
        self.saida_em = {}
        for x in fonte.saidas():
            s = self._sessao(x["data"]) if x.get("data") else None
            if s is not None and s >= self.dias[0] and x.get("isin"):
                self.saida_em.setdefault(s, []).append(x)

    # ------------------------------------------------------------------ utilidades
    def _sessao(self, d):
        i = bisect.bisect_left(self.dias, d)
        return self.dias[i] if i < len(self.dias) else None

    def cd(self, isin):
        """Empresa do ISIN; papel sem empresa (ex.: BDR recebido numa incorporação) é a sua própria posição."""
        c = self.f.empresa(isin)
        return c if c is not None else ("isin", isin)

    def H(self):
        """Valor por empresa (uma empresa, uma posição): soma dos ISINs pelo último preço."""
        out = {}
        for isin, q in self.pos.items():
            if q > 1e-12 and self.ult.get(isin):
                c = self.cd(isin)
                out[c] = out.get(c, 0.0) + q * self.ult[isin]
        return out

    def W(self):
        return sum(self.H().values()) + self.K + sum(x[2] for x in self.drec) + sum(x[2] for x in self._a_creditar)

    def _e_unit(self, isin):
        e = getattr(self.f, "e_unit", None)
        return bool(e(isin)) if e else False

    def isins_de(self, cd):
        return [i for i, q in self.pos.items() if q > 1e-12 and self.cd(i) == cd]

    # ------------------------------------------------------------------ execução
    def run(self, hash_modelo_final=None):
        trava.checa_janela(date.fromisoformat(self.dias[0]), date.fromisoformat(self.dias[-1]), hash_modelo_final)
        ant = None
        for idx, d in enumerate(self.dias):
            for isin in set(self.pos) | {o.isin for o in self.ordens}:
                p = self.f.negocio(isin, d)                     # avaliação: qualquer CODBDI mantido
                if p:
                    self.ult[isin] = p
                elif isin not in self.ult:
                    self.ult[isin] = self.f.preco(isin, d)[0]   # sem negócio: último preço (ajustado por eventos)
            self._eventos(idx, d)
            self._pagamentos(d)                                 # a creditar (B1: ainda não rendem o CDI de [ant, d))
            if ant is not None:
                for _, r in self.f.cdi_taxas(ant, d):
                    self._rende(r)                             # dias úteis bancários em [ant, d)
            self._credita()
            self._executa(idx, d)
            self._saidas(d)
            if d in self.fins:
                self._fim_de_mes(idx, d)
                if self.p.execucao == "fechamento_t":
                    self._executa(idx, d)                       # v2.1: ordens do fim de mês no fechamento de t
            self._prov_medida(d)
            ant = d
        return self

    def _eventos(self, idx, d):
        mult = SCEN_EST[self.p.cenario_estimados]
        for e in self.ev_ex.get(d, []):
            isin, kind = e["isin"], e["kind"]
            q = self.pos.get(isin, 0.0)
            c = self.cd(isin)
            est = e.get("status") != "comprovado"
            cred_est = bool(e.get("credito_estimado", e.get("status") == "estimado"))   # proveniência (só relato)
            if q > 0 and est:
                self.flags["estimados"] += 1
                self.est_mes.add(c)
                if kind in QTY_KINDS:
                    self.est_qtd.add(c)
            if kind in ("div", "jcp"):
                if q > 0:
                    v = e["amount"] * q * ((1 - self.p.jcp_ir) if kind == "jcp" else 1.0) * (mult if est else 1.0)
                    if v > 0:
                        self.drec.append([isin, e.get("pay") or e["ex"], v, e.get("status"), cred_est])
            elif kind == "split":
                fct = e["factor"]
                if q > 0:
                    self.pos[isin] = q * fct
                for o in self.ordens:
                    if o.isin == isin and o.lado == "venda":
                        o.qtd *= fct
                if self.f.negocio(isin, d) is None and self.ult.get(isin):
                    self.ult[isin] /= fct
            elif kind == "split_unknown":
                self.no_buy.add(c)
                self._cancela_compras(c, d, "evento_nao_reconciliado")
                if q > 0:
                    self.flags["nao_validada"].append((d, c, isin))
            elif kind == "rights":
                if q > 0 and e.get("value") and e.get("ratio"):
                    v = q * e["ratio"] * e["value"] * (mult if est else 1.0)
                    self.K += v
                    self._prov_caixa(v, cred_est, provento=False)
            elif kind in ("convert", "merger_shares", "inkind"):
                to, ratio = e.get("to_isin"), e.get("ratio") or 1.0
                if not to:
                    self.flags["eventos_sem_isin"] += 1
                    continue
                cto = self.cd(to)
                if q > 0:
                    self.pos[to] = self.pos.get(to, 0.0) + q * ratio
                    if to not in self.ult:
                        p, _ = self.f.preco(to, d)
                        self.ult[to] = p or (self.ult.get(isin, 0.0) / ratio if ratio else None)
                if kind == "inkind":
                    if q > 0 and cto not in self.alvo:
                        self._vende(to, q * ratio, idx, "em_especie", somar=True)
                    continue
                if q > 0:
                    self.pos[isin] = 0.0
                    if kind == "merger_shares" and (e.get("cash") or 0.0) > 0:
                        # incorporação mista (seções 3.5 e 3.6): o dinheiro da relação de troca entra a receber e vai
                        # a K na data documentada (sem cenário de valor: termos documentados; sem IR no motor da v2.1)
                        cs = e.get("cash_status") or e.get("status")
                        cp = e.get("cash_pay") or e["ex"]
                        cp = cp.isoformat() if hasattr(cp, "isoformat") else cp       # pit converte só ex e pay
                        self.drec.append([isin, cp, q * e["cash"], cs, cs == "estimado"])
                for o in list(self.ordens):
                    if o.isin == isin and o.lado == "venda":
                        o.isin, o.qtd, o.cd = to, o.qtd * ratio, cto
                if kind == "convert":
                    for o in self.ordens:
                        if o.isin == isin and o.lado == "compra":
                            o.isin, o.cd = to, cto
                    for k, v in list(self.inst.items()):
                        if v == isin:
                            self.inst[k] = to
                else:
                    self.saiu.add(isin)
                    if self.inst.get(c) == isin or not self.isins_de(c):
                        self._cancela_compras(c, d, "incorporacao")
                        self.dead.add(c)
                        self.U.discard(c)
                    if q > 0 and cto not in self.alvo:
                        self._vende(to, q * ratio, idx, "incorporacao", somar=True)

    def _cancela_compras(self, c, d, motivo):
        for o in [o for o in self.ordens if o.cd == c and o.lado == "compra"]:
            self.ordens.remove(o)
            self.flags["canceladas"].append((d, c, o.valor, motivo))

    def _pagamentos(self, d):
        """Proventos com pagamento até d saem dos a receber; entram em K em `_credita`, depois do CDI do dia (B1)."""
        keep = []
        for x in self.drec:
            if x[1] <= d:
                self._a_creditar.append(x)
            else:
                keep.append(x)
        self.drec = keep

    def _credita(self):
        for x in self._a_creditar:
            self.K += x[2]
            self._prov_caixa(x[2], bool(x[4]) if len(x) > 4 else False)
        self._a_creditar = []

    def _rende(self, r):
        self.K *= 1.0 + r
        if self.p.rastrear_estimados:
            self.prov["K_est"] *= 1.0 + r                       # o CDI mantém as proporções

    # ------------------------------------------------------------------ proveniência do caixa estimado (só relato)
    def _prov_caixa(self, v, est, provento=True):
        """Entrada em K de provento pago (provento=True) ou de direito vendido; como em qmodv3/sim.py, o crédito
        estimado é contado quando entra no caixa."""
        if self.p.rastrear_estimados:
            if provento:
                self.prov["cred_prov"] += v
            if est:
                self.prov["cred_est"] += v
                self.prov["K_est"] += v

    def _prov_debito(self, v, k_antes):
        """Débito de K: tira da parte estimada a mesma proporção (pro rata)."""
        if self.p.rastrear_estimados and v > 0:
            frac = min(1.0, max(0.0, self.prov["K_est"] / k_antes)) if k_antes > 0 else 0.0
            self.prov["K_est"] -= v * frac
            self.prov["compras"] += v
            self.prov["compras_est"] += v * frac

    def drec_estimado(self):
        return sum(x[2] for x in self.drec + self._a_creditar if len(x) > 4 and x[4])

    def _prov_medida(self, d):
        """Fração de W em caixa e a receber estimados no fim do pregão d."""
        if self.p.rastrear_estimados:
            w = self.W()
            if w > 0:
                self.prov["frac_W"].append((d, (self.prov["K_est"] + self.drec_estimado()) / w))

    def caixa_estimado(self):
        """Proveniência do caixa estimado (rc6; mesmas chaves de qmodv3/sim.py `caixa_estimado`, conta única K):
        créditos estimados que entraram no caixa (proventos com `credito_estimado` e direitos estimados), razão para os
        aportes e para todos os proventos pagos, compras executadas financiadas por caixa estimado (soma e fração) e
        fração máxima e média de (caixa estimado + proventos a receber estimados) em W, no fim de cada pregão."""
        pv = self.prov
        div = lambda a, b: a / b if b else 0.0                  # noqa: E731
        fw = pv["frac_W"]
        mx = max(fw, key=lambda x: x[1]) if fw else (None, 0.0)
        return {"creditos_estimados": pv["cred_est"], "aportes": pv["aportes"],
                "creditos_estimados_sobre_aportes": div(pv["cred_est"], pv["aportes"]),
                "creditos_proventos": pv["cred_prov"],
                "creditos_estimados_sobre_proventos": div(pv["cred_est"], pv["cred_prov"]),
                "compras": pv["compras"], "compras_caixa_estimado": pv["compras_est"],
                "compras_caixa_estimado_frac": div(pv["compras_est"], pv["compras"]),
                "frac_W_max": mx[1], "frac_W_max_data": mx[0],
                "frac_W_media": div(sum(x[1] for x in fw), len(fw)),
                "saldo_estimado": pv["K_est"], "drec_estimado": self.drec_estimado()}

    proveniencia_estimados = caixa_estimado

    def _executa(self, idx, d):
        self._credita()                                         # pagamentos do dia antes das execuções (B1)
        c = self.p.cost
        mesmo_dia = self.p.execucao == "fechamento_t"
        lim = self.p.janela_exec - 1 if mesmo_dia else self.p.janela_exec   # 10 tentativas no total
        vendas = [o for o in self.ordens if o.lado == "venda"]
        compras = [o for o in self.ordens if o.lado == "compra"]
        keep = []
        for o in vendas + compras:                              # vendas antes das compras no mesmo pregão
            if o.criada > idx or (o.criada == idx and not mesmo_dia):
                keep.append(o)
                continue
            px = self.f.negocio(o.isin, d, compra=(o.lado == "compra"))
            if px is None:
                if o.lado == "compra" and idx - o.criada >= lim:
                    self.flags["canceladas"].append((d, o.cd, o.valor, "sem_negocio"))
                    continue
                keep.append(o)
                continue
            if o.lado == "compra":
                gasto = min(o.valor, max(0.0, self.K))
                if gasto <= 0:
                    self.flags["canceladas"].append((d, o.cd, o.valor, "sem_caixa"))
                    continue
                q = gasto * (1 - c) / px
                self._prov_debito(gasto, self.K)
                self.K -= gasto
                self.pos[o.isin] = self.pos.get(o.isin, 0.0) + q
                self.ult[o.isin] = px
                self.fills.append((d, o.cd, o.isin, "compra", q, px))
            else:
                q = min(o.qtd, self.pos.get(o.isin, 0.0))
                if q <= 1e-12:
                    continue
                self.K += q * px * (1 - c)
                self.pos[o.isin] -= q
                self.ult[o.isin] = px
                self.fills.append((d, o.cd, o.isin, "venda", q, px))
        self.ordens = keep

    def _saidas(self, d):
        """Saída da bolsa por classe (seção 3.6): valor documentado da classe, ou último preço × fração do cenário.
        A empresa deixa de receber compras quando sai a classe em que ela compra ou a última classe que se mantém."""
        sc = SCEN_SAIDA[self.p.cenario_saida]
        for x in self.saida_em.get(d, []):
            isin = x.get("isin")
            c = self.cd(isin)
            for o in [o for o in self.ordens if o.isin == isin]:
                self.ordens.remove(o)
                if o.lado == "compra":
                    self.flags["canceladas"].append((d, c, o.valor, "saida_da_bolsa"))
            q = self.pos.get(isin, 0.0)
            if q > 1e-12:
                ult = self.ult.get(isin) or (self.f.preco(isin, d)[0] or 0.0)
                vps = x["valor_documentado"] if x.get("valor_documentado") is not None else \
                    ult * EXIT.get(x.get("categoria"), EXIT["outros"])[sc]
                self.K += q * vps
                self.pos[isin] = 0.0
                self.fills.append((d, c, isin, "saida", q, vps))
            self.saiu.add(isin)
            self.flags["saidas"].append((d, c, isin, x.get("categoria"), x.get("valor_documentado")))
            if self.inst.get(c) == isin or not self.isins_de(c):
                self._cancela_compras(c, d, "saida_da_bolsa")
                self.U.discard(c)
                self.dead.add(c)

    def _vende(self, isin, q, idx, motivo, somar=False):
        if q <= 1e-12:
            return
        for o in self.ordens:
            if o.isin == isin and o.lado == "venda":
                o.qtd = o.qtd + q if somar else max(o.qtd, q)
                return
        self.ordens.append(Ordem(self.cd(isin), isin, "venda", qtd=q, criada=idx, motivo=motivo))

    def _vende_valor(self, c, valor, idx, motivo):
        """Venda de `valor` (R$) da empresa, repartida entre os ISINs na proporção do valor de cada um."""
        isins = self.isins_de(c)
        tot = sum(self.pos[i] * self.ult[i] for i in isins if self.ult.get(i))
        if tot <= 0:
            return
        for i in isins:
            if self.ult.get(i):
                self._vende(i, self.pos[i] * min(1.0, valor / tot), idx, motivo)

    # ------------------------------------------------------------------ fim de mês (v2.1)
    def _fim_de_mes(self, idx, d):
        p = self.p
        if int(d[5:7]) == 6:                                    # revisão anual de junho
            rv = self.s.review(int(d[:4]))
            self.S9 = {c: x["S9"] for c, x in rv.items()}
            self.U = {c for c, x in rv.items() if x["ok"]} - self.dead
            for c, x in rv.items():
                if x.get("instrumento"):
                    self.inst[c] = x["instrumento"]
            for c in set(self.H()):
                if c not in self.U:
                    self.out_count[c] = self.out_count.get(c, 0) + 1
                    if self.out_count[c] >= 2:
                        for isin in self.isins_de(c):
                            self._vende(isin, self.pos[isin], idx, "duas_revisoes_fora")
                else:
                    self.out_count[c] = 0
        self.K += p.aporte
        if p.rastrear_estimados:
            self.prov["aportes"] += p.aporte
        H = self.H()
        Wt = sum(H.values()) + self.K + sum(x[2] for x in self.drec)
        setor = {c: self.s.setor(c, d) for c in set(self.U) | set(H)}
        T = {}
        for c in self.U:
            if not self.ult.get(self.inst.get(c)) and not self.f.preco(self.inst.get(c), d)[0]:
                continue
            q = max(0, self.S9.get(c, -9)) / 9
            v = self.s.V(d, c)
            T[c] = p.alpha * q + (1 - p.alpha) * (v if v is not None else 0.0)
        self.alvo = water_fill(T, {k: p.cap_emp for k in T}, {k: setor[k] for k in T},
                               {g: p.cap_set for g in {setor[k] for k in T}}, 1.0) if T else {}
        caixa = self.K
        vendido = {}
        for c, h in H.items():                                  # venda por concentração
            if Wt > 0 and h / Wt > p.trim:
                amt = h - p.cap_emp * Wt
                self._vende_valor(c, amt, idx, "concentracao")
                vendido[c] = amt
                caixa += amt * (1 - p.cost)                     # como na v2.1, a venda financia as compras do mês
        Hn = {c: h - vendido.get(c, 0.0) for c, h in H.items()}

        def pode(c):
            v = self.s.V(d, c)
            return (v is not None and v >= p.vmin and c not in self.no_buy and c not in self.dead
                    and self.inst.get(c) is not None and self.inst.get(c) not in self.saiu
                    and not (p.sem_units and self._e_unit(self.inst.get(c))))
        gap = {c: max(0.0, self.alvo[c] * Wt - Hn.get(c, 0.0)) for c in self.alvo if self.alvo[c] > 0 and pode(c)}
        for g in {setor[k] for k in gap}:
            room = max(0.0, p.cap_set * Wt - sum(h for c, h in Hn.items() if setor.get(c) == g))
            ks = [k for k in gap if setor[k] == g]
            sg = sum(gap[k] for k in ks)
            if sg > room:
                for k in ks:
                    gap[k] *= room / sg
        sgap = sum(gap.values())
        buy = {k: (caixa * g / sgap if sgap > caixa else g) for k, g in gap.items()}
        left = caixa - sum(buy.values())
        if left > 1e-6 and buy:
            lim = {k: max(0.0, min(p.cap_emp, self.alvo[k] * (1 + p.folga)) * Wt - Hn.get(k, 0) - buy[k]) for k in buy}
            capg = {}
            for g in {setor[k] for k in buy}:
                occ = sum(h for c, h in Hn.items() if setor.get(c) == g) + sum(b for k, b in buy.items() if setor[k] == g)
                capg[g] = max(0.0, p.cap_set * Wt - occ)
            extra = water_fill({k: self.alvo[k] for k in buy}, lim, {k: setor[k] for k in buy}, capg, left)
            buy = {k: buy[k] + extra[k] for k in buy}
        for c, amt in buy.items():
            if amt > 0:
                self.ordens.append(Ordem(c, self.inst[c], "compra", valor=amt, criada=idx, motivo="aporte"))
        for c, h in H.items():                                  # exposição a eventos estimados (seção 14.4)
            if h > 0:
                self.pm["total"] += 1
                if c in self.est_mes or c in self.est_qtd:
                    self.pm["afetados"] += 1
        self.est_mes = set()
        self.log.append({"data": d, "W": self.W(), "K": self.K, "drec": sum(x[2] for x in self.drec),
                         "n": len(H), "n_U": len(self.U), "aporte": p.aporte, "ordens": len(self.ordens)})


    # ------------------------------------------------------------------ fim do período
    def suspensas_no_fim(self):
        tail = self.dias[-self.p.janela_exec:]
        return {i for i, q in self.pos.items() if q > 1e-12 and not any(self.f.negocio(i, d) for d in tail)}

    def W_final(self, frac_suspensas=1.0):
        """Patrimônio final com as suspensas a 0%, 50% ou 100% do último preço (seção 3.6)."""
        W = self.W()
        for i in self.suspensas_no_fim():
            W -= (1 - frac_suspensas) * self.pos[i] * self.ult.get(i, 0.0)
        return W

    def exposicao_estimados(self):
        return self.pm["afetados"] / self.pm["total"] if self.pm["total"] else 0.0
