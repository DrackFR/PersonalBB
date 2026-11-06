"""Aprovação de metodologia da emenda rc6: só as mudanças (eventos/caixa, sim.py, pit.py, etapa 0, trava, sinais v3).

    cd /home/claude/v3/tests_metodologia && python3 -I -W ignore test_rc6.py -v

Bases só para leitura; dados sintéticos nos motores; nenhum retorno calculado. Testes marcados BUG falham de propósito.
"""
import bisect
import collections
import datetime
import hashlib
import importlib.util
import os
import random
import re
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)
from comum import V3, ro  # noqa: E402

sys.path.insert(0, V3)
sys.path.insert(0, os.path.join(V3, "tests"))
import trava  # noqa: E402
from pit import PIT  # noqa: E402

SIM_ANTIGO = "/tmp/claude-0/-home-claude/bfed29d9-3f65-5e4c-9dc3-0b25fac3b0eb/scratchpad/orig/qmodv3/sim.py"
SHA_ANTIGO = "7fc3396b3987487a0cb8da555dc23747c74be90b068ac3cad5824fdb82336802"
P = None


def setUpModule():
    global P
    P = PIT()


def _sess():
    return [r[0] for r in ro("precos.sqlite").execute("SELECT data FROM pregao ORDER BY data")]


def _banco():
    return [r[0] for r in ro("macro.sqlite").execute("SELECT data FROM cdi ORDER BY data")]


def _ultimo(lst, d):
    i = bisect.bisect_right(lst, d) - 1
    return lst[i] if i >= 0 else None


# ====================================================================== 1. eventos: momento do caixa e trava
class R1_MomentoDoCaixa(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ev = ro("eventos.sqlite")
        cls.banco = _banco()
        fd = ro("fundamentos.sqlite")
        cls.fim_dfp = {(cd, dr[:4]): dr for cd, dr in fd.execute("SELECT cd_cvm, dt_refer FROM documento WHERE doc='DFP'")}
        md = collections.defaultdict(collections.Counter)
        for (cd, _), dr in cls.fim_dfp.items():
            md[cd][dr[5:]] += 1
        cls.md = {cd: c.most_common(1)[0][0] for cd, c in md.items()}

    def test_nunca_antes_da_data_ex(self):
        from eventos_sim import carrega_para_sim
        for mom in ("data_limite", "presumido"):
            evs, _ = carrega_para_sim(db=os.path.join(V3, "base", "eventos.sqlite"), de="2008-01-01", ate="2099-12-31",
                                      momento_pagamento=mom)
            ruins = [e for e in evs if e["kind"] in ("div", "jcp") and e["pay"] < e["ex"]]
            if mom == "data_limite":
                self.assertEqual(ruins, [], ruins[:3])
            else:     # sensibilidade otimista: pagamento presumido antes da data-ex só pode creditar na data-ex
                self.assertTrue(all(e["status"] == "estimado" or e.get("pagamento") == "data_limite" for e in ruins))

    def test_data_limite_e_credito_estimado(self):
        from eventos_sim import carrega_para_sim
        evs, _ = carrega_para_sim(db=os.path.join(V3, "base", "eventos.sqlite"), de="2008-01-01", ate="2099-12-31")
        for e in evs:
            if e["kind"] in ("div", "jcp") and e.get("pagamento") == "data_limite":
                self.assertTrue(e["credito_estimado"], e)
            if e.get("bloqueado"):
                self.assertEqual(e["amount"], 0.0)

    def test_bloqueados_nao_creditam(self):
        r = self.ev.execute("SELECT COUNT(*), SUM(usar_no_sim=0), SUM(status='estimado'), SUM(fontes LIKE '%agregado:%') "
                            "FROM evento WHERE credito_bloqueado=1").fetchone()
        self.assertEqual(r[0], r[1])
        self.assertEqual(r[0], r[2])
        self.assertEqual(r[0], r[3])

    def _limite_dfc(self):
        out = []
        for tk, cd, ex, pay, fo, nota in self.ev.execute(
                "SELECT ticker, cd_cvm, ex, pay, fontes, nota FROM evento WHERE kind IN ('div','jcp') AND usar_no_sim=1 "
                "AND pagamento='data_limite' AND nota LIKE '%fim do período do DFC%'"):
            m = re.search(r"agregado:dfc:(\d{4})", fo or "")
            f = self.fim_dfp.get((cd, m.group(1))) if m else None
            if f:
                out.append((tk, ex, pay, f, _ultimo(self.banco, f)))
        return out

    def test_BUG_data_limite_do_dfc_antes_do_ultimo_dia_util_do_periodo(self):
        """BUG R1 (eventos_caixa.py, estima_agregado: `lim = P.cal.ate(fim)`): a data-limite do caixa estimado pelo DFC é
        o último PREGÃO até o fim do período, mas o DFC sustenta pagamentos até o último DIA ÚTIL BANCÁRIO do período
        (31/12 é dia útil bancário sem pregão em 2018–2021, 2024, 2025: há 42 pagamentos documentados em 31/12). O
        crédito cai em 30/12, um pregão antes do que o documento sustenta, e financia as compras do fim de dezembro.
        Correção: data-limite = primeiro pregão >= último dia útil bancário <= fim do período."""
        lst = self._limite_dfc()
        self.assertGreater(len(lst), 1000)
        cedo = [x for x in lst if x[2] < x[4]]
        self.assertEqual(cedo, [], "%d de %d créditos antes do último dia útil do período; ex.: %s" % (
            len(cedo), len(lst), cedo[:3]))

    def test_BUG_data_limite_exercicio_seguinte_antes_do_ultimo_dia_util(self):
        """BUG R1 (eventos_momento.py, limite_exercicio_seguinte/_sessao_ate: `P.cal.ate(fim)`): mesmo defeito na
        data-limite do fim do exercício seguinte e no prazo documentado."""
        cedo, n = [], 0
        for tk, cd, ex, pay in self.ev.execute(
                "SELECT ticker, cd_cvm, ex, pay FROM evento WHERE kind IN ('div','jcp') AND usar_no_sim=1 "
                "AND pagamento='data_limite' AND nota LIKE '%fim do exercício seguinte%'"):
            md = self.md.get(cd, "12-31")
            y = int(ex[:4])
            f = "%d-%s" % (y, md)
            if f < ex:
                f = "%d-%s" % (y + 1, md)
            f = "%d-%s" % (int(f[:4]) + 1, md)
            if f > self.banco[-1]:
                continue
            n += 1
            if pay < _ultimo(self.banco, f):
                cedo.append((tk, ex, pay, f))
        self.assertGreater(n, 500)
        self.assertEqual(cedo, [], "%d de %d; ex.: %s" % (len(cedo), n, cedo[:3]))

    def test_regra_exercicio_seguinte_contra_pagamentos_documentados(self):
        """Observação: nos proventos comprovados com pagamento documentado (brapi), 0,9% (42 de 4.837) são pagos depois
        do fim do exercício seguinte ao da data-ex; para os comprovados sem data (722), a data-limite pode anteceder o
        pagamento real nessa frequência. Já o fim do ano da data-ex anteciparia 20% (972)."""
        sess = _sess()
        n = tarde = tarde_ano = 0
        for ex, pay in self.ev.execute(
                "SELECT ex, pay FROM evento WHERE kind IN ('div','jcp') AND status='comprovado' AND pagamento='documentado' "
                "AND usar_no_sim=1 AND ex BETWEEN '2018-06-01' AND '2025-12-31' AND fontes LIKE 'brapi%'"):
            n += 1
            tarde += _ultimo(sess, "%d-12-31" % (int(ex[:4]) + 1)) < pay
            tarde_ano += max(_ultimo(sess, ex[:4] + "-12-31"), ex) < pay
        self.assertLess(tarde / n, 0.02)
        self.assertGreater(tarde_ano / n, 0.15)

    def test_trava_ano_usa_precos_depois_da_data_ex(self):
        """Observação (eventos_momento.trava_plausibilidade): a regra anual (30%) usa o fechamento médio do ano inteiro,
        inclusive pregões depois da data-ex; o mesmo evento é ou não creditado conforme os preços futuros. Só retira
        crédito (nunca antecipa caixa)."""
        import eventos_momento as em

        class Cal:
            def __init__(self, days):
                self.days = days

            def desloc(self, d, k):
                i = self.days.index(d) + k
                return self.days[i] if 0 <= i < len(self.days) else None

        class PP:
            def __init__(self, close):
                self.close = close
                self.cal = Cal(sorted(close["X"]))

            def fech_ate(self, isin, d, max_sess=10):
                ds = [x for x in self.close[isin] if x <= d]
                return (self.close[isin][max(ds)], max(ds)) if ds else (None, None)

        dias = ["2021-%02d-15" % m for m in range(1, 13)]
        res = []
        for depois in (10.0, 2.0):
            close = {"X": {d: (10.0 if d <= "2021-03-15" else depois) for d in dias}}
            evs = [{"kind": "div", "isin": "X", "ex": "2021-03-15", "value": 1.0, "usar": 1, "fontes": "agregado:dfc:2021"},
                   {"kind": "div", "isin": "X", "ex": "2021-02-15", "value": 1.2, "usar": 1, "fontes": "agregado:dfc:2021"}]
            em.trava_plausibilidade(PP(close), evs, {})
            res.append([e["usar"] for e in evs])
        self.assertEqual(res[0], [1, 1])
        self.assertEqual(res[1], [0, 0])          # mesmos dados até a data-ex; só os preços posteriores mudaram

    def test_acoes_em_com_fatores(self):
        import eventos_caixa as ec
        capl = {1: [{"ref": "2020-01-10", "on": 100.0, "pn": 0.0, "fonte": "fre"}]}
        fat = {1: {"ON": [("2020-06-01", 2.0)]}}
        self.assertEqual(ec.acoes_em(capl, {}, 1, "2020-05-31", fat), (100.0, 0.0))
        self.assertEqual(ec.acoes_em(capl, {}, 1, "2020-06-01", fat), (200.0, 0.0))
        self.assertEqual(ec.acoes_em(capl, {}, 1, "2019-12-31", fat), (100.0, 0.0))   # 1ª leitura depois de d


# ====================================================================== 2. sim.py: rastreio não muda números
def _carrega_antigo(corrige_r2=False):
    """sim.py anterior à rc6 (SHA 7fc3396b…). Com corrige_r2, aplica ao texto dele só a correção R2 da rc6 (o CDI de
    d−1 rende antes dos créditos de d), para conferir que o resto do motor não mudou."""
    with open(SIM_ANTIGO, "rb") as f:
        raw = f.read()
    h = hashlib.sha256(raw).hexdigest()
    src = raw.decode("utf-8")
    if corrige_r2:
        a = """        self._settle_pending_inkind(idx, d)
        self._events(idx, d)
        self._payments(d)
        r = self.m.cdi.get(self.days[idx - 1], 0.0) if idx > 0 else 0.0
        for k in self.K:
            self.K[k] *= 1 + r                               # saldo de d−1 rende a taxa de d−1
"""
        b = """        r = self.m.cdi.get(self.days[idx - 1], 0.0) if idx > 0 else 0.0
        for k in self.K:
            self.K[k] *= 1 + r                               # saldo de d−1 rende a taxa de d−1
        self._settle_pending_inkind(idx, d)
        self._events(idx, d)
        self._payments(d)
"""
        assert src.count(a) == 1
        src = src.replace(a, b)
    nome = "sim_antigo_r2" if corrige_r2 else "sim_antigo"
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(nome, loader=None))
    sys.modules[nome] = mod
    exec(compile(src, SIM_ANTIGO, "exec"), mod.__dict__)
    return mod, h


class R2_SimProveniencia(unittest.TestCase):
    def test_motor_igual_ao_anterior_a_rc6(self):
        """Mesmos cenários aleatórios sintéticos (tests/test_propriedades.scenario) no sim.py anterior (SHA 7fc3396b…)
        e no atual, cenários de eventos base e pess (o '50' e o 'bloqueado' são novos): estado final idêntico. Desde a
        correção de R2, o anterior é comparado com essa mesma correção aplicada ao seu texto. Desde a incorporação mista
        (03/11, dinheiro da relação de troca no merger_shares, que o sim.py anterior ignorava), os cenários são comparados
        sem os campos cash/cash_pay/cash_status; o dinheiro é testado em tests/test_mecanica.py e test_propriedades.py."""
        import copy
        sem_dinheiro = lambda evs: [{k: v for k, v in e.items() if k not in ("cash", "cash_pay", "cash_status")}
                                    for e in evs]
        import test_propriedades as tp
        from qmodv3 import sim as novo
        antigo, h = _carrega_antigo(corrige_r2=True)
        self.assertEqual(h, SHA_ANTIGO)
        dif = []
        n = 0
        for seed in range(30):
            for mode in ("none", "calendar", "trigger"):
                for ev, ex in (("base", "base"), ("pess", "pess")):
                    est = []
                    for mod in (antigo, novo):
                        m, st, sector, extra = tp.scenario(seed)
                        mm = mod.Market(days=m.days, close=copy.deepcopy(m.close), ibov=m.ibov, cdi=m.cdi,
                                        events=sem_dinheiro(copy.deepcopy(m.events)), delist=copy.deepcopy(m.delist),
                                        month_ends=m.month_ends)
                        s = mod.Sim(mm, st, mod.Params(reserve_mode=mode, event_scenario=ev, exit_scenario=ex,
                                                       aporte=extra["aporte"]), sector=sector)
                        s.K["res"] = extra["res0"] if mode != "none" else 0.0
                        s.run()
                        est.append(repr((s.log, s.fills, s.sent, s.canceled, s.K, s.qty, s.basis, s.tax, s.episodes,
                                         s.imputed, [x[:4] for x in s.drec], s.flags, s.pm)))
                    n += 1
                    if est[0] != est[1]:
                        dif.append((seed, mode, ev))
        self.assertEqual(dif, [])
        self.assertEqual(n, 180)

    def test_BUG_sim_provento_pago_no_dia_rende_cdi_anterior(self):
        """Pré-existente, não mudou na rc6 (qmodv3/sim.py, _day linhas 307–311): _payments(d) credita K_op antes de
        render o CDI do dia anterior: o provento rende enquanto era D^rec (seção 9.1). Corrigido no motor da etapa 0
        (B1), não em sim.py; tests/test_caixa_estimado.py::cdi_mantem_as_fracoes fixa o comportamento antigo."""
        from qmodv3.sim import Market, Sim
        from test_mecanica import bdays, strat, relaxed, prefill
        days = bdays(datetime.date(2024, 1, 2), 12)
        ev = [{"kind": "div", "ticker": "A", "ex": days[2], "pay": days[5], "amount": 1.0, "status": "comprovado"}]
        m = Market(days=days, close={"A": {d: 10.0 for d in days}}, ibov={d: 100.0 for d in days},
                   cdi={d: 0.01 for d in days}, events=ev)
        s = Sim(m, strat([]), relaxed(aporte=0.0))
        prefill(s, {"A": 100})
        orig = s._day
        k = {}

        def spy(idx, d):
            orig(idx, d)
            k[d] = s.K["op"]
        s._day = spy
        s.run()
        self.assertAlmostEqual(k[days[5]], 100.0)


# ====================================================================== 3. pit.py
class Espiao:
    """Registra a maior data pedida aos acessores de dados de um PIT durante uma chamada."""
    ARG = {"preco": 1, "negocio": 1, "liquidez": 1, "negociou_em": 1, "balanco": 1, "documentos": 1, "unit_propria": 1,
           "unit_composicao": 1, "_isin_classe": 2, "_janela": 0, "sessao_ate": 0, "ttm": 1, "_estado": 2, "ipca": 0,
           "_units_mc": 1}

    def __init__(self, p):
        self.p, self.max, self.orig = p, "", {}
        for nome, pos in self.ARG.items():
            f = getattr(p, nome)
            self.orig[nome] = f

            def w(*a, _f=f, _pos=pos, **kw):
                d = a[_pos] if len(a) > _pos else None
                if isinstance(d, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", d) and d > self.max:
                    self.max = d
                return _f(*a, **kw)
            setattr(p, nome, w)

    def desliga(self):
        for nome, f in self.orig.items():
            setattr(self.p, nome, f)


class R3_Pit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rnd = random.Random(66)
        fms = P.fins_de_mes("2018-06-01", "2026-10-30")
        cls.casos = collections.defaultdict(list)
        for t in rnd.sample(fms, 40):
            for cd, m in P.universo(t, detalhar=False).items():
                if not isinstance(cd, int):
                    continue
                x = P.mc(cd, t)
                if x is None:
                    continue
                cls.casos[x["identificacao"]].append((t, cd))
                for f in x["flags"]:
                    if f.startswith(("escala_ancora", "evento_fora_do_fre", "tesouraria_reatribuida", "escala_div1000",
                                     "residual", "preco_residual")):
                        cls.casos[f].append((t, cd))

    def test_mc_e_n_so_pedem_datas_ate_t(self):
        rnd = random.Random(7)
        amostra = []
        for k, v in self.casos.items():
            amostra += rnd.sample(v, min(15, len(v)))
        self.assertTrue({"hipotese", "nao_identificado"} <= set(self.casos), set(self.casos))
        for t, cd in amostra:
            q = PIT.__new__(PIT)
            q.__dict__.update(P.__dict__)
            q._cache = collections.defaultdict(dict)
            e = Espiao(q)
            q.mc(cd, t)
            self.assertLessEqual(e.max, t, (cd, t))
            e.desliga()

    def test_ancora_so_ate_a_chegada_da_leitura(self):
        n = 0
        for t, cd in sorted(set(self.casos.get("escala_ancora_x1000", []) + self.casos.get("escala_ancora_div1000", []) +
                                random.Random(3).sample(self.casos["proprio"], 30))):
            for x in P._leituras_n(cd):
                if x["disp"] >= t:
                    continue
                q = PIT.__new__(PIT)
                q.__dict__.update(P.__dict__)
                q._cache = collections.defaultdict(dict)
                e = Espiao(q)
                q._ancora(cd, dict(x, flags=list(x["flags"])))
                self.assertLessEqual(e.max, x["disp"], (cd, x["disp"]))
                e.desliga()
                n += 1
        self.assertGreater(n, 100)

    def test_residual_so_na_janela_ate_t(self):
        """_residual percorre só os 21 pregões até t (pregão mais recente com unit e outra classe)."""
        pedidos = []

        class Q:
            sess = P.sess
            _janela = P._janela

            def negocio(self, isin, s, compra=False):
                pedidos.append(s)
                return {"U": 30.0, "Y": 10.0}[isin] if s <= "2022-03-10" else None
        r = PIT._residual(Q(), "2022-03-15", "ON", "PN", "Y", {"isin": "U", "on": 1, "pn": 2})
        self.assertEqual(r["data"], "2022-03-10")
        self.assertAlmostEqual(r["preco"], 10.0)
        self.assertTrue(max(pedidos) <= "2022-03-15")
        self.assertTrue(r["valido"])

    def test_fre_incluidos_so_com_fre_disponivel(self):
        q = PIT.__new__(PIT)
        q.fre_por_quantidade = True
        q.fre_eventos = {1: [{"data_aprovacao": "2016-03-10", "razao_total": 1.1, "disponivel_em": "2016-05-30",
                              "total_antes": 100.0, "total_depois": 110.0},
                             {"data_aprovacao": "2016-03-10", "razao_total": 2.0, "disponivel_em": "2017-05-30",
                              "total_antes": 110.0, "total_depois": 220.0}]}
        lei = {"fonte": "fre", "aprovacao": "2016-03-10", "disp": "2016-06-01", "cap_total": 101.0}
        self.assertEqual(PIT._fre_incluidos(q, 1, lei), [(datetime.date(2016, 3, 10), 1.1, False)])
        lei["cap_total"] = 109.0
        self.assertEqual(PIT._fre_incluidos(q, 1, lei), [(datetime.date(2016, 3, 10), 1.1, True)])

    def test_tesouraria_sem_n_negativo(self):
        from pit import _desconta_tesouraria
        fl = []
        self.assertEqual(_desconta_tesouraria(100.0, 12.0, 0.0, 59.0, fl), (41.0, 12.0))
        self.assertEqual(fl, ["tesouraria_reatribuida"])
        fl = []
        self.assertEqual(_desconta_tesouraria(10.0, 12.0, 0.0, 59.0, fl), (10.0, 12.0))
        self.assertEqual(fl, ["tesouraria_descartada"])

    def test_proventos_pagos_b2(self):
        for t in ("2018-06-29", "2020-12-30", "2024-06-28"):
            self.assertEqual([e for e in P.proventos_pagos("2008-01-01", t) if e["ex"] > t], [])

    def test_financeiro_ttm_mesmas_regras_do_ttm(self):
        rnd = random.Random(11)
        n = 0
        for t in rnd.sample(P.fins_de_mes("2018-06-01", "2026-10-30"), 12):
            inc = [cd for cd, m in P.universo(t, detalhar=False).items() if isinstance(cd, int) and m.incluida]
            for cd in rnd.sample(inc, 8):
                tt = P.ttm(cd, t)
                for it in ("rf", "jp", "fx"):
                    f = P.financeiro_ttm(cd, t, it)
                    if f is None:
                        continue
                    self.assertEqual((f["dt_refer"], f["doc"], f["metodo"]), (tt["_dt_refer"], tt["_doc"],
                                                                             tt["_metodo"]["ebit"]))
                    self.assertTrue(all(x["dt_receb"] < t for x in f["partes"]))
                    docs = {(d["doc"], d["dt_refer"]): d for d in P.documentos(cd, t, com_numeros=False)}
                    for x in f["partes"]:
                        d = docs.get((x["doc"], x["dt_refer"]))
                        self.assertIsNotNone(d, (cd, t, x))
                        self.assertEqual((d["versao"], d["dt_receb"]), (x["versao"], x["dt_receb"]))
                    n += 1
        self.assertGreater(n, 150)

    def test_financeiro_versao_e_data(self):
        f = sqlite3.connect("file:%s?mode=ro" % os.path.join(V3, "base", "financeiro.sqlite"), uri=True)
        f.execute("ATTACH DATABASE ? AS u", ("file:%s?mode=ro" % os.path.join(V3, "base", "fundamentos.sqlite"),))
        r = f.execute("""SELECT COUNT(*), SUM(x.versao=d.versao), SUM(x.dt_receb>d.dt_receb) FROM documento x
            JOIN u.documento d ON d.cd_cvm=x.cd_cvm AND d.doc=x.doc AND d.dt_refer=x.dt_refer
            WHERE x.ordem='ult' AND x.tipo_periodo='acumulado'""").fetchone()
        self.assertEqual(r[0], r[1])          # só a versão guardada em fundamentos
        self.assertEqual(r[2], 0)
        src = open(os.path.join(V3, "pipeline", "pit.py")).read()
        self.assertIn('r["dt_disp"] < t', src)
        self.assertNotIn("x.get(\"dt_receb\")", src[src.index("def financeiro_ttm"):])   # datas só de fundamentos


# ====================================================================== 5. etapa 0 e trava
class FonteSint:
    def __init__(self, dias, px, eventos=(), cdi=0.0):
        self.d, self.px, self.ev, self.r = dias, px, list(eventos), cdi

    def sessoes(self, a, b):
        return [x for x in self.d if a <= x <= b]

    def fins_de_mes(self, a, b):
        return sorted({max(x for x in self.d if x[:7] == m) for m in {x[:7] for x in self.d}} & set(self.sessoes(a, b)))

    def preco(self, isin, d):
        ds = [x for x in self.px.get(isin, {}) if x <= d]
        return (self.px[isin][max(ds)][0], max(ds)) if ds else (None, None)

    def negocio(self, isin, d, compra=False):
        x = self.px.get(isin, {}).get(d)
        return None if x is None or (compra and x[1] != "02") else x[0]

    def cdi_taxas(self, a, b):
        return [(x, self.r) for x in self.d if a <= x < b]

    def eventos(self):
        return self.ev

    def saidas(self):
        return []

    def empresa(self, isin):
        return isin[:4]


class SinaisSint:
    def review(self, ano):
        return {}

    def V(self, d, cd):
        return None

    def setor(self, cd, d):
        return "S"


DIAS = [d.isoformat() for d in (datetime.date(2024, 3, 1) + datetime.timedelta(days=i) for i in range(60))
        if d.weekday() < 5]


class R5_Etapa0(unittest.TestCase):
    def test_b1_corrigido_no_run(self):
        from motor import Motor, ParamsV21
        pay = DIAS[10]
        f = FonteSint(DIAS, {"LLLL3": {d: (10.0, "02") for d in DIAS}}, cdi=0.01,
                      eventos=[{"kind": "div", "isin": "LLLL3", "ex": DIAS[5], "pay": pay, "amount": 1.0,
                                "status": "comprovado"}])
        m = Motor(f, SinaisSint(), ParamsV21(inicio=DIAS[0], fim=pay, aporte=0.0))
        m.pos["LLLL3"] = 100.0
        m.run()
        self.assertAlmostEqual(m.K, 100.0)

    def test_dez_tentativas(self):
        from motor import Motor, Ordem, ParamsV21
        for modo, primeiro in (("fechamento_t", 0), ("secao31", 1)):
            m = Motor(FonteSint(DIAS, {}), SinaisSint(), ParamsV21(inicio=DIAS[0], fim=DIAS[-1], execucao=modo))
            m.K = 100.0
            m.ordens.append(Ordem("JJJJ", "JJJJ3", "compra", valor=100.0, criada=0))
            tent = 0
            for i in range(0, 15):
                if not m.ordens:
                    break
                if i >= primeiro:
                    tent += 1
                m._executa(i, DIAS[i])
            self.assertEqual(tent, 10, modo)

    def test_codigo_periodo_inteiro_nao_le_amostra_reservada(self):
        """(a) olha à frente por construção, marcado; volumes da janela reservada (inflados em memória) não mudam nada."""
        from sinais import SinaisV21, Adaptacoes, PERIODO_INTEIRO
        self.assertEqual(PERIODO_INTEIRO[0], "2018-06-01")
        avisos = []
        so = SinaisV21(P, "uniao", Adaptacoes(codigo_periodo_inteiro=True), log=avisos.append)
        self.assertTrue(any("olha à frente" in a for a in avisos))
        base = dict(so.codigos_periodo_inteiro())
        q = PIT.__new__(PIT)
        q.__dict__.update(P.__dict__)
        px = {}
        j0 = bisect.bisect_left(P.sess, "2018-06-01")
        for isin, s in P._px.items():
            s2 = dict(s)
            k0 = bisect.bisect_left(s["i02"], j0)           # negócios antes de jun/2018: volume +1e15 cada
            s2["vcum02"] = [x + 1e15 * min(k, k0) for k, x in enumerate(s["vcum02"])]
            px[isin] = s2
        q._px = px
        so2 = SinaisV21(q, "uniao", Adaptacoes(codigo_periodo_inteiro=True), log=None)
        self.assertEqual(so2.codigos_periodo_inteiro(), base)
        self.assertEqual(Adaptacoes(codigo_periodo_inteiro=True).ativas(), ("codigo_periodo_inteiro",))

    def test_rodar_recusa_sem_registro_valido(self):
        import rodar
        # Depois do registro da rc6 o registro real libera; a recusa é conferida com a liberação negada (registro
        # inválido simulado), sem flag e com a flag.
        nega = mock.patch.object(rodar.trava, "checa_liberacao",
                                 side_effect=rodar.trava.NaoLiberado("versão em vigor no registro: 3.0-rc5; a simulação exige 3.0-rc6"))
        for argv in (["rodar.py", "simular"], ["rodar.py", "simular", "--liberado-rc6"]):
            with mock.patch.object(rodar, "PIT", side_effect=AssertionError("carregou")), \
                    mock.patch.object(rodar, "Motor", side_effect=AssertionError("simulou")), \
                    mock.patch.object(sys, "argv", argv), nega:
                with self.assertRaises(SystemExit) as cm:
                    rodar.main()
            self.assertIn("rc6", str(cm.exception.code))

    def test_liberacao_e_hash_contra_o_registro(self):
        with tempfile.TemporaryDirectory() as d:
            esp = os.path.join(d, "esp.md")
            open(esp, "w").write("especificação")
            h = hashlib.sha256(open(esp, "rb").read()).hexdigest()
            outro = "c" * 64
            reg = os.path.join(d, "reg.md")
            open(reg, "w").write("# R\n## Pré-registro 1\n### Versão em vigor: 3.0-rc6\n| SHA-256 | `%s` |\n"
                                 "outro: %s\n## Pré-registro 2: modelo final\nSHA-256 do modelo: %s\n" % (h, outro, h))
            self.assertEqual(trava.checa_liberacao(reg, esp), ("3.0-rc6", h))
            open(esp, "a").write(" alterada")
            with self.assertRaises(trava.NaoLiberado):
                trava.checa_liberacao(reg, esp)
            self.assertTrue(trava.checa_janela(datetime.date(2013, 1, 1), datetime.date(2014, 1, 1), h, registro=reg))
            with self.assertRaises(trava.AmostraReservada):      # hash fora da seção do pré-registro 2
                trava.checa_janela(datetime.date(2013, 1, 1), datetime.date(2014, 1, 1), outro, registro=reg)
        # registro real: em 3.0-rc6 desde 3/11, com o SHA-256 do arquivo da especificação
        ver, hreal = trava.checa_liberacao()
        self.assertEqual(ver, "3.0-rc6")
        self.assertEqual(hreal, hashlib.sha256(open(os.path.join(V3, "modelo-quantamental-v3.md"), "rb").read()).hexdigest())
        with tempfile.TemporaryDirectory() as d:                 # o mesmo registro ainda em rc5 é recusado
            reg5 = os.path.join(d, "reg5.md")
            open(reg5, "w").write("# R\n## Pré-registro 1\n### Versão em vigor: 3.0-rc5\n| SHA-256 | `%s` |\n" % hreal)
            with self.assertRaises(trava.NaoLiberado):
                trava.checa_liberacao(reg5, os.path.join(V3, "modelo-quantamental-v3.md"))


# ====================================================================== 6. sinais v3: J5 e trava
class R6_SinaisV3(unittest.TestCase):
    def _s(self):
        from qmodv3.sinais import Config, Sinais
        return Sinais(P, Config.completo(trava_origem="2024-01-01"))

    def test_j5_regra_rc6(self):
        S = self._s()
        a = {"den": 50.0, "calculavel": True}
        casos = [
            (100.0, {"den": 200.0, "calculavel": True}, {"divida_cp": 1.0}, "juros_pagos", True),
            (100.0, {"den": 50.0, "calculavel": True}, {"divida_cp": 1.0}, "juros_pagos", False),
            (100.0, {"den": 0.0, "calculavel": True}, {"divida_cp": 0.0, "divida_lp": 0.0}, "sem_divida", False),
            (100.0, {"den": None, "calculavel": False}, {"divida_cp": 5.0}, "limite_bruta_aprova", False),
            (10.0, {"den": None, "calculavel": False}, {"divida_cp": 5.0}, "inconclusivo", None),
            (None, {"den": 10.0, "calculavel": True}, {"divida_cp": 5.0}, "inconclusivo_sem_ebit", None),
        ]
        for ebit, c, nf, estado, sinal in casos:
            _, r = S._j5_rc6(ebit, {"a": a, "c": c}, nf)
            self.assertEqual((r["estado"], r["sinal"]), (estado, sinal), (ebit, c, nf))

    def test_trava_retorno_total_so_comprovados_e_so_as_duas_datas(self):
        S = self._s()
        rnd = random.Random(4)
        isins = [i for i in rnd.sample(sorted(P._px), 400) if P.papel.get(i, {}).get("grupo") in ("ON", "PN")][:80]
        n_est = 0
        for isin in isins:
            ps = S._passos(isin)
            pv = S._prov_eventos().get(isin, [])
            for i, ip, r, marca in ps:
                a, b = P.sess[ip], P.sess[i]
                no = [e for e in pv if a < e["ex"] <= b]
                if any(e.get("status") != "comprovado" or not e.get("amount") for e in no):
                    self.assertEqual(marca, "provento_estimado_sem_ajuste")
                    n_est += 1
                if r is not None and not no:
                    pa, pb = P.negocio(isin, a), P.negocio(isin, b)
                    if pa and pb:
                        f = 1.0
                        for e in S._split_eventos().get(isin, ()):
                            if a < e["ex"] <= b:
                                f *= e.get("factor") or 1.0
                        self.assertAlmostEqual(r, __import__("math").log(pb * f / pa), places=12)
        self.assertGreater(n_est, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
