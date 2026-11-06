"""Camada point-in-time (PIT) do backtest pré-registrado da QMOD v3 (especificação 3.0-rc5, seções 3, 4, 6.3, 9.1, com a
emenda rc6, 1: identificação do valor de mercado em `mc`).

Só biblioteca padrão (Python 3.10+). Todos os bancos são abertos só para leitura. Cada acessor recebe uma data t
('AAAA-MM-DD' ou datetime.date) e devolve só o que era conhecido em t:

- documentos da CVM (DFP, ITR, parecer, composição do capital): só depois do DT_RECEB (dt_receb < t, D+1);
- FCA/FRE (setor, situação, controle, units, capital, tesouraria): só depois de disponivel_em (disponivel_em < t);
- cancelamento de registro (cadastro): só depois de DT_CANCEL;
- IPCA do mês m: a partir do dia 15 de m+1 (segunda-feira se cair no fim de semana): disponivel_em <= t;
- Tesouro Direto: taxa de compra da manhã de t (data <= t);
- preços: fechamento até t (data <= t); eventos: a partir da data-ex; caixa de proventos: no pagamento.

Uso:
    from pit import PIT
    p = PIT()                                  # ou PIT(base="/caminho/de/uma/copia")
    u = p.universo("2019-06-28")               # {cd_cvm: Membro}
    p.mc(20257, "2019-06-28"), p.ttm(19348, "2024-09-30"), p.j2(1520, "2020-03-31"), p.taxas("2019-06-28")

Datas devolvidas são strings ISO. Valores monetários em R$. Nada aqui calcula retorno; as funções que medem
evolução de valor no tempo (cdi_fator, serie_ibov) chamam trava.checa_janela.
"""
import bisect
import datetime
import inspect
import json
import math
import os
import sqlite3
import sys
from array import array
from collections import defaultdict

AQUI = os.path.dirname(os.path.abspath(__file__))
if AQUI not in sys.path:
    sys.path.insert(0, AQUI)
import trava  # noqa: E402
from eventos_sim import carrega_para_sim  # noqa: E402

BASE = os.path.join(os.path.dirname(AQUI), "base")
IPCA_REF_MES = "2026-09"            # liquidez mínima a preços de set/2026 (seções 3.2 e 13.1)
LIQ_MIN = 2_000_000.0
SESSOES_MIN, JAN_SESSOES, JAN_VOL, JAN_MC = 200, 252, 63, 21
DFP_MIN = 3
RECONC = (0.67, 1.5)               # seção 3.4
RESID = (0.5, 2.0)                 # emenda rc6, 1: residual da unit entre 0,5 e 2 vezes o preço da outra classe
ESCALA_PB = 2.5                    # âncora de escala de N: |log10(P/VPA)| acima disso é erro de ×1000
HIP_MIN = 0.05                     # emenda rc6, 1: hipótese com 5% ou mais das ações em circulação
SENS = (0.8, 1.25)                 # emenda rc6, 1: sensibilidade do MC sob hipótese
PRE_FAM, REAL_FAM = ("LTN", "NTN-F"), ("NTN-B", "NTN-B Principal")
SEM_CUPOM = ("LTN", "NTN-B Principal")
J2A, J2B, J2C, ALERTA = ("adversa", "abstencao", "continuidade"), ("ressalva",), ("continuidade_ambigua",), \
    ("continuidade_terceiro",)
ESTATAL = ("ESTATAL", "ESTATAL_HOLDING")
RECUP = ("RECUPERACAO_JUDICIAL", "RECUPERACAO_EXTRAJUDICIAL", "FALENCIA", "LIQUIDACAO_JUDICIAL",
         "LIQUIDACAO_EXTRAJUDICIAL")


def iso(d):
    """date | datetime | 'AAAA-MM-DD' -> 'AAAA-MM-DD'."""
    if d is None:
        return None
    if isinstance(d, (datetime.date, datetime.datetime)):
        return d.strftime("%Y-%m-%d")
    return str(d)[:10]


def _date(s):
    return datetime.date.fromisoformat(iso(s))


def _ro(path):
    if not os.path.exists(path):
        raise FileNotFoundError(path)
    return sqlite3.connect("file:%s?mode=ro" % path, uri=True, check_same_thread=False)


def _rows(con, sql, args=()):
    cur = con.execute(sql, args)
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, r)) for r in cur]


def _cols(con, tabela):
    return {r[1] for r in con.execute("PRAGMA table_info(%s)" % tabela)}


def _classe_grupo(classe):
    """ON | PN (todas as preferenciais) | UNT | None."""
    if not classe:
        return None
    c = classe.upper()
    if c.startswith("ON"):
        return "ON"
    if c.startswith("PN"):
        return "PN"
    if c in ("UNT", "UNIT"):
        return "UNT"
    return None


def _parametros(fn):
    try:
        return set(inspect.signature(fn).parameters)
    except (TypeError, ValueError):
        return set()


def _capex_sinal(out, flags):
    """Capex dos sinais (esclarecimento da rc5): imobilizado e intangível (`capex`) mais ativo de contrato e ativo
    financeiro/indenizável de concessão (`capex_contrato`, CPC 47 e ICPC 01). O valor de cvm.py fica em
    `capex_imobilizado`. Sem linha de capex e sem capex de contrato, fica ausente (inconclusivo)."""
    if "capex" not in out and "capex_contrato" not in out:
        return
    cap, con = out.get("capex"), out.get("capex_contrato")
    out["capex_imobilizado"] = cap
    if con:
        flags.append("capex_contrato")
        out["capex"] = (cap or 0.0) + con
    else:
        out["capex"] = cap


def _desconta_tesouraria(cap_on, cap_pn, tes_on, tes_pn, flags):
    """N por classe = capital − tesouraria, sem N negativo: a tesouraria maior que o capital da classe vai para a outra
    classe, se ela a comporta ('tesouraria_reatribuida'; Vale 2018–2019: 59,4 mi de PNA em tesouraria do fim de 2016–17,
    convertidas em ON, contra 12 golden shares); senão é descartada ('tesouraria_descartada')."""
    tes = {"ON": tes_on, "PN": tes_pn}
    cap = {"ON": cap_on, "PN": cap_pn}
    for g, o in (("ON", "PN"), ("PN", "ON")):
        if tes[g] > cap[g] + 0.5:
            if cap[o] - tes[o] >= tes[g]:
                tes[o] += tes[g]
                flags.append("tesouraria_reatribuida")
            else:
                flags.append("tesouraria_descartada")
            tes[g] = 0.0
    return cap["ON"] - tes["ON"], cap["PN"] - tes["PN"]


class Membro(dict):
    """Linha do universo: dict com cd_cvm, incluida, motivo, instrumento (ISIN), ticker, via_unit, ..."""
    __getattr__ = dict.get


class PIT:
    def __init__(self, base=BASE, eventos_db=None, carregar_precos=True, momento_pagamento=None):
        """momento_pagamento: repassado a eventos_sim.carrega_para_sim ('data_limite' | 'presumido'), se ele aceitar o
        parâmetro; None = padrão do carregador."""
        self.base = base
        self.momento_pagamento = momento_pagamento
        self.fre_por_quantidade = True      # False: heurística da rc5 em _fre_incluidos (só para comparação)
        self.momento_pagamento_efetivo = None
        self.db_precos = _ro(os.path.join(base, "precos.sqlite"))
        self.db_fund = _ro(os.path.join(base, "fundamentos.sqlite"))
        self.db_cad = _ro(os.path.join(base, "cadastro.sqlite"))
        self.db_macro = _ro(os.path.join(base, "macro.sqlite"))
        self.eventos_db = eventos_db or os.path.join(base, "eventos.sqlite")
        self.db_ev = _ro(self.eventos_db)
        self.meta_fund = dict(self.db_fund.execute("SELECT k, v FROM meta").fetchall())
        self._carrega_calendario()
        self._carrega_papel()
        self._carrega_documentos()
        self._carrega_cadastro()
        self._carrega_macro()
        self._px = None
        self._cache = defaultdict(dict)
        self._ev = None
        if carregar_precos:
            self._carrega_precos()

    # ================================================================== calendário
    def _carrega_calendario(self):
        self.sess = [r[0] for r in self.db_precos.execute("SELECT data FROM pregao ORDER BY data")]
        self.sidx = {d: i for i, d in enumerate(self.sess)}

    def sessoes(self, d0=None, d1=None):
        i = 0 if d0 is None else bisect.bisect_left(self.sess, iso(d0))
        j = len(self.sess) if d1 is None else bisect.bisect_right(self.sess, iso(d1))
        return self.sess[i:j]

    def sessao_ate(self, t):
        """Último pregão <= t (None antes do primeiro)."""
        i = bisect.bisect_right(self.sess, iso(t)) - 1
        return self.sess[i] if i >= 0 else None

    def proxima_sessao(self, t):
        """Primeiro pregão > t (None depois do último)."""
        i = bisect.bisect_right(self.sess, iso(t))
        return self.sess[i] if i < len(self.sess) else None

    def sessao_em_ou_depois(self, t):
        i = bisect.bisect_left(self.sess, iso(t))
        return self.sess[i] if i < len(self.sess) else None

    def fins_de_mes(self, d0=None, d1=None):
        """Último pregão de cada mês. O último mês dos dados só conta se não restar dia útil nele."""
        out = []
        s = self.sess
        for a, b in zip(s, s[1:] + [None]):
            if b is not None:
                if a[:7] != b[:7]:
                    out.append(a)
                continue
            d, resta = _date(a) + datetime.timedelta(days=1), False
            while d.month == _date(a).month:
                if d.weekday() < 5:
                    resta = True
                    break
                d += datetime.timedelta(days=1)
            if not resta:
                out.append(a)
        lo, hi = iso(d0) or "0000", iso(d1) or "9999"
        return [x for x in out if lo <= x <= hi]

    def _janela(self, t, n):
        """(índice inicial, índice final) das n sessões até t, inclusive."""
        s = self.sessao_ate(t)
        if s is None:
            return None
        j = self.sidx[s]
        return max(0, j - n + 1), j

    # ================================================================== papéis e empresas
    def _carrega_papel(self):
        self.papel = {}
        self.isins_cd = defaultdict(list)
        for r in _rows(self.db_ev, "SELECT * FROM papel"):
            r["grupo"] = _classe_grupo(r.get("classe")) or ("UNT" if r.get("tipo") == "unit" else None)
            self.papel[r["isin"]] = r
            if r.get("cd_cvm") is not None:
                self.isins_cd[r["cd_cvm"]].append(r["isin"])
        self.tk_int = defaultdict(list)          # ticker -> [(primeira, ultima, isin)]
        self.isin_tk = defaultdict(list)         # isin -> [(primeira, ultima, ticker)]
        for tk, isin, a, b in self.db_precos.execute(
                "SELECT ticker, isin, primeira_data, ultima_data FROM ticker_isin"):
            self.tk_int[tk].append((a, b, isin))
            self.isin_tk[isin].append((a, b, tk))
        for v in list(self.tk_int.values()) + list(self.isin_tk.values()):
            v.sort()
        self.tk_segmento = {}
        if "papel_segmento" in {r[0] for r in self.db_ev.execute("SELECT name FROM sqlite_master WHERE type='table'")}:
            for isin, tk in self.db_ev.execute("SELECT isin, ticker_sim FROM papel_segmento"):
                if tk and tk not in self.tk_int:
                    self.tk_segmento[tk] = isin
        self.prefixo_cd = defaultdict(set)       # cd -> códigos de emissor (BR XXXX) das ações ON/PN
        for isin, r in self.papel.items():
            if r.get("cd_cvm") is not None and r["grupo"] in ("ON", "PN"):
                self.prefixo_cd[r["cd_cvm"]].add(isin[2:6])

    def empresa_do_isin(self, isin):
        r = self.papel.get(isin)
        return r.get("cd_cvm") if r else None

    def ticker_do_isin(self, isin, t):
        """Ticker do ISIN em t (intervalo que contém t; senão o último iniciado até t)."""
        best = None
        for a, b, tk in self.isin_tk.get(isin, ()):
            if a <= iso(t):
                best = tk
                if iso(t) <= b:
                    return tk
        return best or (self.isin_tk[isin][0][2] if self.isin_tk.get(isin) else None)

    def isin_do_ticker(self, ticker, t, so_papel=True):
        """ISIN que usava o ticker em t (ligação por intervalo do COTAHIST; identidade, não valor)."""
        if ticker in self.tk_segmento:                  # ISIN com dois emissores (papel_segmento): JSLG3_ANT
            return self.tk_segmento[ticker]
        cands = [(a, b, i) for a, b, i in self.tk_int.get(ticker, ()) if not so_papel or i in self.papel]
        if not cands:
            return None
        t = iso(t)
        dentro = [c for c in cands if c[0] <= t <= c[1]]
        if dentro:
            return max(dentro)[2]
        antes = [c for c in cands if c[0] <= t]
        if antes:
            return max(antes, key=lambda c: c[1])[2]
        return min(cands)[2]

    # ================================================================== preços (COTAHIST)
    def _carrega_precos(self):
        """Séries por ISIN (só papéis ON/PN/unit de `papel`): índice da sessão, fechamento, volume, CODBDI 02."""
        alvo = set(self.papel) | self.isins_destino()
        px = {}
        for d, isin, cod, fech, vol in self.db_precos.execute(
                "SELECT data, isin, codbdi, fechamento, voltot FROM cotacao"):
            if isin not in alvo:
                continue
            s = px.get(isin)
            if s is None:
                s = px[isin] = {"i": array("i"), "p": array("d"), "v": array("d"), "c02": bytearray()}
            s["i"].append(self.sidx[d])
            s["p"].append(fech if fech and fech > 0 else float("nan"))
            s["v"].append(vol or 0.0)
            s["c02"].append(1 if cod == "02" else 0)
        for s in px.values():
            o = sorted(range(len(s["i"])), key=s["i"].__getitem__)
            s["i"] = array("i", (s["i"][k] for k in o))
            s["p"] = array("d", (s["p"][k] for k in o))
            s["v"] = array("d", (s["v"][k] for k in o))
            s["c02"] = bytearray(s["c02"][k] for k in o)
            i02 = array("i")
            cum = array("d", [0.0])
            for k in range(len(o)):
                if s["c02"][k]:
                    i02.append(s["i"][k])
                    cum.append(cum[-1] + s["v"][k])
            s["i02"], s["vcum02"] = i02, cum
        self._px = px

    def _serie(self, isin):
        if self._px is None:
            self._carrega_precos()
        return self._px.get(isin)

    def preco(self, isin, t, compra=False, max_sessoes=None):
        """(fechamento, data) do último negócio até t. compra=True: só lote-padrão (CODBDI 02).
        Avaliação e vendas usam todos os CODBDI mantidos (02, 05–09, 58...). max_sessoes limita a defasagem."""
        s = self._serie(isin)
        st = self.sessao_ate(t)
        if s is None or st is None:
            return None, None
        j = self.sidx[st]
        k = bisect.bisect_right(s["i"], j) - 1
        while k >= 0:
            if (not compra or s["c02"][k]) and not math.isnan(s["p"][k]):
                if max_sessoes is not None and j - s["i"][k] > max_sessoes:
                    return None, None
                return s["p"][k], self.sess[s["i"][k]]
            k -= 1
        return None, None

    def negocio(self, isin, d, compra=False):
        """Fechamento se houve negócio no pregão d (compra=True: só CODBDI 02); senão None."""
        s = self._serie(isin)
        if s is None or iso(d) not in self.sidx:
            return None
        j = self.sidx[iso(d)]
        k = bisect.bisect_left(s["i"], j)
        if k < len(s["i"]) and s["i"][k] == j and (not compra or s["c02"][k]) and not math.isnan(s["p"][k]):
            return s["p"][k]
        return None

    def liquidez(self, isin, t):
        """(sessões com negócio no CODBDI 02 nas últimas 252, volume CODBDI 02 somado nas últimas 63, último negócio)."""
        s = self._serie(isin)
        if s is None:
            return 0, 0.0, None
        w252, w63 = self._janela(t, JAN_SESSOES), self._janela(t, JAN_VOL)
        if w252 is None:
            return 0, 0.0, None
        i02 = s["i02"]
        n = bisect.bisect_right(i02, w252[1]) - bisect.bisect_left(i02, w252[0])
        a, b = bisect.bisect_left(i02, w63[0]), bisect.bisect_right(i02, w63[1])
        vol = s["vcum02"][b] - s["vcum02"][a]
        k = bisect.bisect_right(s["i"], w252[1]) - 1
        ult = self.sess[s["i"][k]] if k >= 0 else None
        return n, vol, ult

    def negociou_em(self, isin, t, n_sessoes):
        """True se o ISIN teve negócio (qualquer CODBDI) em alguma das n sessões até t."""
        s = self._serie(isin)
        w = self._janela(t, n_sessoes)
        if s is None or w is None:
            return False
        return bisect.bisect_right(s["i"], w[1]) > bisect.bisect_left(s["i"], w[0])

    # ================================================================== documentos da CVM
    def _carrega_documentos(self):
        self.docs = defaultdict(list)
        cols = _cols(self.db_fund, "documento")
        for r in _rows(self.db_fund, "SELECT * FROM documento"):
            self.docs[r["cd_cvm"]].append(r)
        for v in self.docs.values():
            v.sort(key=lambda r: (r["dt_receb"], r["dt_refer"], r["doc"]))
        self._doc_by_id = {r["id"]: r for v in self.docs.values() for r in v}
        self._item_basis = "basis" in _cols(self.db_fund, "item")
        self._ttm_basis = "basis" in _cols(self.db_fund, "ttm")
        self._comp_basis = "basis" in _cols(self.db_fund, "comparativo")
        self._doc_cols = cols

    def documentos(self, cd, t, doc=None, com_numeros=True):
        """Documentos (DFP/ITR) recebidos antes de t (dt_receb < t), um por (doc, dt_refer): se a base passar a
        guardar o mesmo período em duas bases contábeis, fica a consolidada (regra de cvm.py), senão a individual."""
        t = iso(t)
        rs = [r for r in self.docs.get(cd, ()) if r["dt_receb"] < t and (doc is None or r["doc"] == doc)
              and (not com_numeros or r.get("tem_numeros"))]
        por = {}
        for r in rs:
            k = (r["doc"], r["dt_refer"])
            if k not in por or (r.get("basis") == "con", r["dt_receb"]) > (por[k].get("basis") == "con", por[k]["dt_receb"]):
                por[k] = r
        return sorted(por.values(), key=lambda r: (r["dt_receb"], r["dt_refer"], r["doc"]))

    def versoes_bases(self):
        """Data de geração de cada base (para registrar com cada uso)."""
        out = {"fundamentos": self.meta_fund.get("gerado_em")}
        for nome, con, sql in (("eventos", self.db_ev, "SELECT valor FROM meta WHERE chave='gerado_em'"),):
            try:
                out[nome] = con.execute(sql).fetchone()[0]
            except (sqlite3.Error, TypeError):
                out[nome] = None
        return out

    def n_dfp(self, cd, t):
        """Exercícios distintos com DFP (com números) disponível em t."""
        return len({r["dt_refer"] for r in self.documentos(cd, t, "DFP")})

    def _itens_cd(self, cd):
        c = self._cache["itens"]
        if cd not in c:
            m = defaultdict(dict)
            for r in _rows(self.db_fund, "SELECT * FROM item WHERE cd_cvm=?", (cd,)):
                d = self._doc_by_id.get(r["doc_id"])
                if d is None:
                    continue
                if self._item_basis and r.get("basis") and d.get("basis") and r["basis"] != d["basis"]:
                    continue                                   # uma só base por documento (a do documento)
                if r["dt_fim"] != d["dt_refer"]:
                    continue
                m[r["doc_id"]][(r["item"], r["tipo_periodo"])] = r["valor"]
            c[cd] = m
        return c[cd]

    def _comparativo_cd(self, cd):
        c = self._cache["comp"]
        if cd not in c:
            m = defaultdict(dict)
            for r in _rows(self.db_fund, "SELECT * FROM comparativo WHERE cd_cvm=?", (cd,)):
                d = self._doc_by_id.get(r["doc_id"])
                if d is None:
                    continue
                if self._comp_basis and r.get("basis") and d.get("basis") and r["basis"] != d["basis"]:
                    continue
                m[r["doc_id"]][(r["item"], r["tipo_periodo"], r["dt_fim"])] = r["valor"]
            c[cd] = m
        return c[cd]

    def balanco(self, cd, t):
        """Balanço mais recente disponível em t (DFP ou ITR, maior dt_refer; empate: o recebido por último).
        Devolve dict item -> saldo, mais _doc/_dt_refer/_basis/_dt_receb."""
        ds = self.documentos(cd, t)
        if not ds:
            return None
        d = max(ds, key=lambda r: (r["dt_refer"], r["dt_receb"], r["doc"] == "DFP"))
        it = self._itens_cd(cd).get(d["id"], {})
        out = {k[0]: v for k, v in it.items() if k[1] == "saldo"}
        out.update(_doc=d["doc"], _dt_refer=d["dt_refer"], _basis=d.get("basis"), _dt_receb=d["dt_receb"],
                   _tipo_plano=d.get("tipo_plano"))
        return out

    def anual(self, cd, ano, t):
        """Leitura do exercício encerrado no ano `ano` conhecida em t: a mais antiga disponível (o próprio DFP; na
        falta, a coluna comparativa do DFP seguinte). Fluxos de 12 meses (acumulado) e saldos.
        dividendos (para sinais) = −dividendos_pagos do DFC; capex (para sinais) = capex + capex_contrato."""
        t = iso(t)
        leituras = []
        for d in self.documentos(cd, t, "DFP"):
            if d["dt_refer"][:4] == str(ano):
                leituras.append((d["dt_receb"], "dfp", d))
        if not leituras:
            for d in self.documentos(cd, t, "DFP"):
                if d["dt_refer"][:4] == str(ano + 1):
                    leituras.append((d["dt_receb"], "comparativo", d))
        if not leituras:
            return None
        receb, fonte, d = min(leituras, key=lambda x: x[0])
        out = {}
        if fonte == "dfp":
            for (item, tp), v in self._itens_cd(cd).get(d["id"], {}).items():
                if tp in ("acumulado", "saldo"):
                    out[item] = v
            fim = d["dt_refer"]
        else:
            alvo = [k for k in self._comparativo_cd(cd).get(d["id"], {}) if k[2][:4] == str(ano)]
            fim = max(k[2] for k in alvo) if alvo else None
            for (item, tp, dfim), v in self._comparativo_cd(cd).get(d["id"], {}).items():
                if dfim == fim and tp in ("acumulado", "saldo"):
                    out[item] = v
        if "dividendos_pagos" in out and out["dividendos_pagos"] is not None:
            out["dividendos"] = -out["dividendos_pagos"]
        flags = []
        _capex_sinal(out, flags)
        out.update(_flags=flags, _fonte=fonte, _dt_refer=fim, _dt_receb=receb, _basis=d.get("basis"),
                   _tipo_plano=d.get("tipo_plano"), _meses=d.get("meses_periodo"),
                   _fin=d.get("tipo_plano") in ("banco", "seguradora"))
        return out

    def ultimo_exercicio(self, cd, t):
        """Ano do último exercício com DFP disponível em t."""
        ds = self.documentos(cd, t, "DFP")
        return int(max(d["dt_refer"] for d in ds)[:4]) if ds else None

    def _ttm_cd(self, cd):
        c = self._cache["ttm"]
        if cd not in c:
            c[cd] = _rows(self.db_fund, "SELECT * FROM ttm WHERE cd_cvm=? ORDER BY dt_refer, dt_disp", (cd,))
        return c[cd]

    def ttm(self, cd, t, permite_comparativo=True):
        """Últimos 12 meses do período mais recente com TTM disponível em t (dt_disp < t).
        Método: dfp (4º trimestre) ou itr_padrao; na falta, itr_comparativo (marcado). Uma só base por período:
        a do documento do período (documento.basis), quando a tabela tiver mais de uma.
        Devolve dict item -> valor, mais _dt_refer, _doc, _metodo (por item), _flags, _basis; 'dividendos' =
        −dividendos_pagos; 'capex' = capex + capex_contrato (marcado 'capex_contrato' quando este não é zero). Bancos:
        o TTM do ITR individual usa o DFP lido na base individual (item_outra_base, em cvm.py); conferir _basis ao
        combinar períodos."""
        t = iso(t)
        por = defaultdict(list)
        for r in self._ttm_cd(cd):
            if r["dt_disp"] < t:
                por[(r["dt_refer"], r["doc"])].append(r)
        if not por:
            return None
        (dref, doc) = max(por, key=lambda k: (k[0], k[1] == "DFP"))
        rows = por[(dref, doc)]
        basis_doc = next((d.get("basis") for d in self.documentos(cd, t, doc, com_numeros=False)
                          if d["dt_refer"] == dref), None)
        if self._ttm_basis:
            bases = {r.get("basis") for r in rows}
            escolhida = basis_doc if basis_doc in bases else (sorted(b for b in bases if b)[0] if any(bases) else None)
            rows = [r for r in rows if r.get("basis") in (escolhida, None)]
        else:
            escolhida = basis_doc
        ordem = {"dfp": 0, "itr_padrao": 1, "itr_comparativo": 2}
        out, met, flags = {}, {}, []
        for r in sorted(rows, key=lambda r: ordem.get(r["metodo"], 9)):
            if r["metodo"] == "itr_comparativo" and not permite_comparativo:
                continue
            if r["item"] in out:
                continue
            out[r["item"]] = r["valor"]
            met[r["item"]] = r["metodo"]
        if any(m == "itr_comparativo" for m in met.values()):
            flags.append("itr_comparativo")
        if "dividendos_pagos" in out and out["dividendos_pagos"] is not None:
            out["dividendos"] = -out["dividendos_pagos"]
        _capex_sinal(out, flags)
        plano = next((d.get("tipo_plano") for d in self.docs.get(cd, ())
                      if d["dt_refer"] == dref and d["doc"] == doc), None)
        out.update(_dt_refer=dref, _doc=doc, _metodo=met, _flags=flags, _basis=escolhida, _tipo_plano=plano,
                   _fin=plano in ("banco", "seguradora"))
        return out

    # ================================================================== parecer (J2)
    def _parecer_cd(self, cd):
        c = self._cache["parecer"]
        if cd not in c:
            c[cd] = _rows(self.db_fund, "SELECT * FROM parecer WHERE cd_cvm=?", (cd,))
        return c[cd]

    @staticmethod
    def _efeito(classes):
        cl = set(classes)
        return {"j2a": bool(cl & set(J2A)), "trava_j2c": bool(cl & set(J2C)), "j2b": bool(cl & set(J2B)),
                "alerta": bool(cl & set(ALERTA))}

    def j2(self, cd, t):
        """Efeito do último relatório do auditor (DFP) ou de revisão (ITR) recebido antes de t, pela leitura
        ampliada (`parecer.classes_ampliada`): J2a (adversa/abstenção/continuidade), trava J2c
        (continuidade_ambigua), J2b (ressalva, só se não houver J2a), alerta (continuidade_terceiro).
        j2b_repetida: a ressalva também estava no DFP anterior (regra de venda da seção 4)."""
        t = iso(t)
        rs = [r for r in self._parecer_cd(cd) if r["dt_receb"] and r["dt_receb"] < t and r.get("tem_relatorio")]
        if not rs:
            return None
        u = max(rs, key=lambda r: (r["dt_refer"], r["dt_receb"]))
        cls = [c for c in (u.get("classes_ampliada") or "").split(",") if c]
        ef = self._efeito(cls)
        if ef["j2a"]:
            ef["j2b"] = False
        dfps = sorted((r for r in rs if r["doc"] == "DFP"), key=lambda r: r["dt_refer"])
        rep = False
        if len(dfps) >= 2:
            a = [c for c in (dfps[-1].get("classes_ampliada") or "").split(",") if c]
            b = [c for c in (dfps[-2].get("classes_ampliada") or "").split(",") if c]
            rep = "ressalva" in a and "ressalva" in b
        try:
            alertas = json.loads(u["alertas"]) if u.get("alertas") else []
        except ValueError:
            alertas = [u["alertas"]]
        ef.update(classes=cls, classe=u.get("classe_ampliada"), doc=u["doc"], dt_refer=u["dt_refer"],
                  dt_receb=u["dt_receb"], trecho=u.get("trecho"), alertas=alertas, j2b_repetida=rep)
        return ef

    # ================================================================== cadastro PIT
    def _carrega_cadastro(self):
        c = self.db_cad
        self.setor_int = defaultdict(list)
        for r in _rows(c, "SELECT * FROM setor_pit ORDER BY cd_cvm, disp_ini"):
            self.setor_int[r["cd_cvm"]].append(r)
        self.sit_int = defaultdict(list)
        for r in _rows(c, "SELECT * FROM sit_emissor_pit ORDER BY cd_cvm, disp_ini"):
            self.sit_int[r["cd_cvm"]].append(r)
        self.fca_int = defaultdict(list)
        for r in _rows(c, "SELECT * FROM fca_geral_pit ORDER BY cd_cvm, disp_ini"):
            self.fca_int[r["cd_cvm"]].append(r)
        self.empresa = {r["cd_cvm"]: r for r in _rows(c, "SELECT * FROM empresa")}
        self.fca_const = defaultdict(list)
        for cd, dc, disp in c.execute("SELECT cd_cvm, dt_const, disponivel_em FROM fca_geral "
                                      "WHERE dt_const IS NOT NULL AND obsoleto_na_chegada=0 ORDER BY disponivel_em"):
            self.fca_const[cd].append((disp, dc))
        self.listagem = defaultdict(list)
        for r in _rows(c, "SELECT * FROM listagem WHERE obsoleto_na_chegada=0 ORDER BY cd_cvm, disponivel_em"):
            self.listagem[r["cd_cvm"]].append(r)
        self.capital = defaultdict(list)
        for r in _rows(c, "SELECT * FROM fre_capital_total WHERE tipo_capital='Capital Integralizado' "
                          "AND primeira_obs=1 ORDER BY cd_cvm, disponivel_em, dt_aprovacao"):
            self.capital[r["cd_cvm"]].append(r)
        self.tesouraria = defaultdict(list)
        for r in _rows(c, "SELECT * FROM v_tesouraria_fim_exercicio ORDER BY cd_cvm, disponivel_em"):
            self.tesouraria[r["cd_cvm"]].append(r)
        self.fre_eventos = defaultdict(list)
        for r in _rows(c, "SELECT * FROM v_evento_acoes_unico"):
            self.fre_eventos[r["cd_cvm"]].append(r)

    @staticmethod
    def _vigente(intervalos, t):
        """Intervalo [disp_ini, disp_fim) do cadastro, com D+1: vale para disp_ini < t <= disp_fim."""
        t = iso(t)
        for r in reversed(intervalos):
            if r["disp_ini"] < t and (r["disp_fim"] is None or t <= r["disp_fim"]):
                return r
        return None

    def setor(self, cd, t):
        """Setor CVM PIT (setor_base, sem o prefixo de holding), com setor e marca de holding."""
        r = self._vigente(self.setor_int.get(cd, ()), t)
        return None if r is None else {"setor": r["setor_base"], "setor_bruto": r["setor"],
                                       "holding": r["setor_holding"], "desde": r["disp_ini"]}

    def situacao(self, cd, t):
        """Situação do emissor PIT (FCA): OPERACIONAL, RECUPERACAO_JUDICIAL, FALENCIA... e o início."""
        r = self._vigente(self.sit_int.get(cd, ()), t)
        if r is None:
            return None
        return {"situacao": r["sit_emissor_norm"], "inicio": r["dt_sit_emissor"], "desde": r["disp_ini"],
                "j8": r["sit_emissor_norm"] in RECUP and (r["dt_sit_emissor"] or "") <= iso(t)}

    def controle(self, cd, t):
        """Controle acionário PIT do FCA: ESTATAL, PRIVADO, ESTRANGEIRO (e _HOLDING)."""
        r = self._vigente(self.fca_int.get(cd, ()), t)
        if r is None or r.get("controle_norm") is None:
            return None
        return {"controle": r["controle_norm"], "estatal": r["controle_norm"] in ESTATAL, "desde": r["disp_ini"],
                "dt_controle": r.get("dt_controle")}

    def fundacao(self, cd, t):
        """Data de constituição: FCA disponível em t; senão o cadastro (retrato, marcado)."""
        best = None
        for disp, dc in self.fca_const.get(cd, ()):
            if disp < iso(t):
                best = dc
        if best:
            return {"data": best, "fonte": "fca"}
        e = self.empresa.get(cd)
        if e and e.get("dt_const"):
            return {"data": e["dt_const"], "fonte": "cadastro_retrato"}
        return None

    def cancelamento(self, cd, t):
        """Cancelamento do registro conhecido em t (DT_CANCEL < t)."""
        e = self.empresa.get(cd)
        if e and e.get("dt_cancel") and e["dt_cancel"] < iso(t):
            return {"dt_cancel": e["dt_cancel"], "motivo": e.get("motivo_cancel"), "grupo": e.get("motivo_cancel_grupo")}
        return None

    def registro(self, cd, t):
        """Registro PIT consolidado: setor, situação, controle, fundação e cancelamento."""
        return {"setor": self.setor(cd, t), "situacao": self.situacao(cd, t), "controle": self.controle(cd, t),
                "fundacao": self.fundacao(cd, t), "cancelamento": self.cancelamento(cd, t)}

    # ================================================================== units (FCA)
    def unit_composicao(self, cd, t, ticker=None):
        """Composição da unit pelo último FCA da empresa disponível em t (disponivel_em < t).
        estado: ok | parcial | vazio | nao_parseado (unit listada, composição ilegível) | sem_unit (FCA disponível sem
        unit: ainda não formada ou desmembrada) | sem_fca. Com mais de uma unit, escolhe a do ticker, se informado."""
        t = iso(t)
        rs = [r for r in self.listagem.get(cd, ()) if r["disponivel_em"] < t]
        if not rs:
            return {"estado": "sem_fca", "on": None, "pn": None}
        ult = max(rs, key=lambda r: (r["dt_refer"], r["disponivel_em"]))
        doc = [r for r in rs if r["id_doc"] == ult["id_doc"]]
        units = [r for r in doc if r.get("unit_provavel") and (r.get("mercado") or "BOLSA").find("BOLSA") >= 0]
        base = {"id_doc": ult["id_doc"], "dt_refer": ult["dt_refer"], "disponivel_em": ult["disponivel_em"]}
        if not units:
            return dict(base, estado="sem_unit", on=None, pn=None)
        u = None
        if ticker:
            u = next((r for r in units if r.get("ticker") == ticker), None)
        if u is None:
            ok = [r for r in units if r.get("unit_parse") == "ok"]
            u = (ok or units)[0]
        return dict(base, estado=u.get("unit_parse") or "vazio", on=u.get("unit_on"), pn=u.get("unit_pn"),
                    ticker=u.get("ticker"), composicao_raw=u.get("composicao_raw"))

    def unit_historico(self, cd, t):
        """Composição da unit em cada FCA disponível até t, só quando muda: formação, mudança, desmembramento."""
        t = iso(t)
        docs = sorted({(r["disponivel_em"], r["dt_refer"], r["id_doc"]) for r in self.listagem.get(cd, ())
                       if r["disponivel_em"] < t})
        out, ant = [], None
        for disp, _, _ in docs:
            c = self.unit_composicao(cd, _date(disp) + datetime.timedelta(days=1))
            chave = (c["estado"] == "sem_unit", c.get("on"), c.get("pn"))
            if chave != ant:
                if ant is None:
                    tipo = "sem_unit" if chave[0] else "formacao"
                elif chave[0]:
                    tipo = "desmembramento"
                elif ant[0]:
                    tipo = "formacao"
                else:
                    tipo = "mudanca"
                out.append(dict(c, mudanca=tipo))
            ant = chave
        return out

    def unit_propria(self, isin, t):
        """(é unit de ações da própria empresa?, composição, motivo). Critérios: ISIN de unit vinculado à empresa;
        código de emissor do ISIN igual ao das ações ON/PN da empresa; composição do FCA em t, se legível, só com
        ON/PN. Sem composição legível em t, aceita pelo ISIN e marca 'composicao_desconhecida'."""
        r = self.papel.get(isin)
        if not r or r["grupo"] != "UNT" or r.get("cd_cvm") is None:
            return False, None, "nao_unit"
        cd = r["cd_cvm"]
        pref = self.prefixo_cd.get(cd, set())
        if pref and isin[2:6] not in pref:
            return False, None, "isin_de_outro_emissor"
        comp = self.unit_composicao(cd, t, self.ticker_do_isin(isin, t))
        if comp["estado"] == "ok" and ((comp.get("on") or 0) + (comp.get("pn") or 0)) > 0:
            return True, comp, "ok"
        return True, comp, "composicao_desconhecida"

    # ================================================================== universo (seção 3.2)
    def limiar_liquidez(self, t):
        i, ref = self.ipca(t), self.ipca_mes(IPCA_REF_MES)
        return LIQ_MIN * (i["indice"] / ref) if i and ref else None

    def universo(self, t, detalhar=True, units=True):
        """Universo U_t (seção 3.2, rc5). Para cada empresa com ação ON/PN ou unit negociada nos últimos 252 pregões:
        incluida (bool), motivo (da 1ª regra que falha), instrumento = ISIN de maior volume CODBDI 02 em 63 pregões,
        via_unit (só passa por causa das units), e os números de cada regra. Papéis sem empresa vinculada saem com
        motivo 'sem_vinculo' (chave = 'isin:<ISIN>'). A janela de 63 pregões termina em t, inclusive.
        units=False (decomposição da etapa 0, `--sem-units`): as units ficam excluídas ('sem_units'), não contam para
        as regras 1 e 2 nem podem ser a classe negociada."""
        t = iso(t)
        lim = self.limiar_liquidez(t)
        w252 = self._janela(t, JAN_SESSOES)
        out = {}
        if w252 is None:
            return out
        por_cd = defaultdict(list)
        for isin, r in self.papel.items():
            s = self._serie(isin)
            if s is None:
                continue
            if bisect.bisect_right(s["i"], w252[1]) == bisect.bisect_left(s["i"], w252[0]):
                continue                                        # sem negócio nos 252 pregões
            if r.get("cd_cvm") is None:
                out["isin:" + isin] = Membro(cd_cvm=None, incluida=False, motivo="sem_vinculo", isin=isin)
                continue
            por_cd[r["cd_cvm"]].append(isin)
        for cd, isins in por_cd.items():
            inst = []
            for isin in isins:
                g = self.papel[isin]["grupo"]
                n, vol, ult = self.liquidez(isin, t)
                info = {"isin": isin, "grupo": g, "sessoes_252": n, "vol_63": vol, "ultimo": ult,
                        "ticker": self.ticker_do_isin(isin, t)}
                if g == "UNT" and not units:
                    info["excluido"] = "sem_units"
                elif g == "UNT":
                    ok, comp, mot = self.unit_propria(isin, t)
                    info.update(unit_propria=ok, unit_motivo=mot,
                                composicao=(comp.get("on"), comp.get("pn")) if comp else None)
                    if not ok:
                        info["excluido"] = mot
                elif g not in ("ON", "PN"):
                    info["excluido"] = "classe_" + str(self.papel[isin].get("classe"))
                inst.append(info)
            validos = [x for x in inst if "excluido" not in x]
            acoes = [x for x in validos if x["grupo"] in ("ON", "PN")]
            r1 = any(x["sessoes_252"] >= SESSOES_MIN for x in validos)
            r1_sem_unit = any(x["sessoes_252"] >= SESSOES_MIN for x in acoes)
            vol = sum(x["vol_63"] for x in validos) / JAN_VOL
            vol_sem_unit = sum(x["vol_63"] for x in acoes) / JAN_VOL
            r2 = lim is not None and vol >= lim
            r2_sem_unit = lim is not None and vol_sem_unit >= lim
            ndfp = self.n_dfp(cd, t)
            r3 = ndfp >= DFP_MIN
            motivo = None
            if not validos:
                motivo = "sem_on_pn_unit_propria"
            elif not r1:
                motivo = "sessoes_252"
            elif not r2:
                motivo = "volume_63"
            elif not r3:
                motivo = "dfp_menos_de_3"
            neg = max(validos, key=lambda x: (x["vol_63"], x["grupo"] != "UNT"), default=None)
            flags = []
            if any(self.papel[x["isin"]].get("confianca") == "baixa" for x in validos):
                flags.append("vinculo_baixa_confianca")
            if any(x.get("unit_motivo") == "composicao_desconhecida" for x in validos):
                flags.append("unit_composicao_desconhecida")
            m = Membro(cd_cvm=cd, incluida=motivo is None, motivo=motivo,
                       instrumento=neg["isin"] if neg and neg["vol_63"] > 0 else None,
                       ticker=neg["ticker"] if neg and neg["vol_63"] > 0 else None,
                       grupo_instrumento=neg["grupo"] if neg and neg["vol_63"] > 0 else None,
                       via_unit=motivo is None and not (r1_sem_unit and r2_sem_unit and acoes),
                       tem_unit=any(x["grupo"] == "UNT" for x in validos),
                       vol_medio_63=vol, limiar=lim, n_dfp=ndfp, flags=flags)
            if detalhar:
                m["instrumentos"] = inst
            out[cd] = m
        return out

    # ================================================================== ações em circulação e MC (seção 3.4)
    def _eventos_qtd(self):
        if self._ev is None:
            self._carrega_eventos()
        return self._ev["qtd"]

    def _leituras_n(self, cd):
        """Leituras de N por classe, em ordem de disponibilidade: FRE (capital integralizado − tesouraria do fim do
        último exercício informado) e composição do capital (DFP/ITR 2020+)."""
        c = self._cache["leituras_n"]
        if cd in c:
            return c[cd]
        datas = set()
        for r in self.capital.get(cd, ()):
            datas.add(r["disponivel_em"])
        for r in self.tesouraria.get(cd, ()):
            datas.add(r["disponivel_em"])
        out = []
        for disp in sorted(d for d in datas if d):
            cap = [r for r in self.capital.get(cd, ()) if r["disponivel_em"] <= disp]
            if not cap:
                continue
            k = max(cap, key=lambda r: (r["dt_aprovacao"] or "", r["disponivel_em"]))
            tes = self._tesouraria_em(cd, disp, inclusive=True)
            flags = ["fre"]
            if tes is None:
                tes = {"ON": 0.0, "PN": 0.0}
                flags.append("tesouraria_ausente")
            elif tes.get("_exercicio") and k["dt_aprovacao"] and tes["_exercicio"][:4] < str(int(k["dt_aprovacao"][:4]) - 2):
                flags.append("tesouraria_defasada")
            cap_on, cap_pn = k["qtd_on"] or 0.0, k["qtd_pn"] or 0.0
            on, pn = _desconta_tesouraria(cap_on, cap_pn, tes.get("ON", 0.0), tes.get("PN", 0.0), flags)
            out.append({"disp": disp, "ref": disp, "refs": [disp] + ([k["dt_aprovacao"]] if k["dt_aprovacao"] else []),
                        "on": on, "pn": pn, "fonte": "fre", "flags": flags, "aprovacao": k["dt_aprovacao"],
                        "cap_total": cap_on + cap_pn})
        for r in _rows(self.db_fund, "SELECT * FROM acoes WHERE cd_cvm=? ORDER BY dt_receb, dt_refer", (cd,)):
            if not r.get("dt_receb") or r.get("qt_total") is None:
                continue
            fl = ["composicao"] + (["escala_suspeita_base"] if r.get("escala_suspeita") else [])
            on, pn = _desconta_tesouraria(r["qt_on"] or 0.0, r["qt_pn"] or 0.0, r["tes_on"] or 0.0, r["tes_pn"] or 0.0, fl)
            if on + pn <= 0:
                continue
            out.append({"disp": r["dt_receb"], "ref": r["dt_refer"], "refs": [r["dt_refer"], r["dt_receb"]],
                        "on": on, "pn": pn, "fonte": "composicao", "flags": fl})
        out.sort(key=lambda x: (x["disp"], x["fonte"] == "composicao", x["ref"]))
        c[cd] = out
        return out

    def _ancora(self, cd, x):
        """Escala absoluta de cada leitura de N aceita (a 1ª, as reconciliadas e as novas bases): se o P/VPA implícito no
        pregão de chegada (preço de cada classe × N / PL dos controladores do último balanço disponível) estiver fora de
        10^±2,5 e a leitura ÷1000 ou ×1000 o trouxer para dentro, corrige e marca. Sem preço ou com PL <= 0, não
        mexe. Só dados até a chegada da leitura."""
        c = self._cache["ancora"]
        chave = (cd, x["disp"], x["fonte"], x["on"], x["pn"])
        if chave not in c:
            k = 1.0
            b = self.balanco(cd, x["disp"]) or {}
            pl = b.get("pl_contr") or b.get("pl_total")
            if pl and pl > 0:
                px = {}
                for g in ("ON", "PN"):
                    isin = self._isin_classe(cd, g, x["disp"])[0]
                    px[g] = self.preco(isin, x["disp"])[0] if isin else None
                mc = 0.0
                for g, q in (("ON", x["on"]), ("PN", x["pn"])):
                    p = px[g] or px["PN" if g == "ON" else "ON"]
                    if q > 0 and p:
                        mc += p * q
                if mc > 0:
                    lg = math.log10(mc / pl)
                    if abs(lg) > ESCALA_PB:
                        for kk in (0.001, 1000.0):
                            if abs(lg + math.log10(kk)) <= ESCALA_PB:
                                k = kk
            c[chave] = k
        k = c[chave]
        if k == 1.0:
            return x
        return dict(x, on=x["on"] * k, pn=x["pn"] * k,
                    flags=x["flags"] + ["escala_ancora_div1000" if k < 1 else "escala_ancora_x1000"])

    def _tesouraria_em(self, cd, t, inclusive=False):
        """Ações em tesouraria no fim do último exercício informado no FRE, conhecido em t (versão mais recente)."""
        t = iso(t)
        rs = [r for r in self.tesouraria.get(cd, ()) if (r["disponivel_em"] <= t if inclusive else r["disponivel_em"] < t)]
        if not rs:
            return None
        ex = max(r["dt_fim_exercicio"] for r in rs)
        ult = {}
        for r in rs:
            if r["dt_fim_exercicio"] != ex:
                continue
            k = (r["classe_norm"], r["descricao"])
            if k not in ult or (r["disponivel_em"], r["versao_n"]) > (ult[k]["disponivel_em"], ult[k]["versao_n"]):
                ult[k] = r
        out = {"ON": 0.0, "PN": 0.0, "_exercicio": ex}
        for (cl, _), r in ult.items():
            g = _classe_grupo(cl)
            if g in ("ON", "PN"):
                out[g] += r["qtd_final"] or 0.0
        return out

    def _ev_classe(self, cd, grupo):
        """Eventos de quantidade da empresa para a classe (ON ou PN), em ordem de data-ex."""
        return [e for e in self._eventos_qtd().get(cd, ()) if self.papel.get(e["isin"], {}).get("grupo") == grupo]

    def _fre_incluidos(self, cd, leitura):
        """Eventos do FRE aprovados em [A − 180 d, A], com A a data de aprovação do capital, e disponíveis até a
        leitura: [(aprovação, razão, incluído)]. incluído: o capital lido já contém o evento. Quando o FRE do evento traz
        as quantidades antes e depois, decide a quantidade: o capital bruto (ON + PN) mais perto do 'depois' que do
        'antes' contém o evento (Bradesco 2016: o FRE repete o capital de 2015, anterior à bonificação de 10% aprovada
        com o mesmo A, e o evento não está nele). Sem as quantidades, vale a regra da rc5 (contido)."""
        if leitura["fonte"] != "fre" or not leitura.get("aprovacao"):
            return []
        a = _date(leitura["aprovacao"])
        rs = []
        for r in self.fre_eventos.get(cd, ()):
            if not r.get("data_aprovacao") or not r.get("razao_total") or (r.get("disponivel_em") or "9") > leitura["disp"]:
                continue
            ap = _date(r["data_aprovacao"])
            if a - datetime.timedelta(days=180) <= ap <= a and abs(r["razao_total"] - 1) > 1e-6:
                rs.append((ap, r))
        cap = leitura.get("cap_total")
        out = []
        for ap, r in rs:
            inc = True
            # eventos aprovados na mesma data formam uma cadeia (Mahle 2012: grupamento 1:100 e desdobramento 300:1;
            # Santander 2014: bonificação e grupamento): o capital contém a cadeia se estiver mais perto de algum
            # 'depois' do que de qualquer 'antes' da cadeia
            grupo = [x for y, x in rs if y == ap]
            antes = [x["total_antes"] for x in grupo if x.get("total_antes") and x["total_antes"] > 0]
            depois = [x["total_depois"] for x in grupo if x.get("total_depois") and x["total_depois"] > 0]
            if self.fre_por_quantidade and cap and cap > 0 and antes and depois:
                inc = min(abs(math.log(cap / d)) for d in depois) <= min(abs(math.log(cap / x)) for x in antes)
            out.append((ap, r["razao_total"], inc))
        return out

    def _estado(self, cd, leitura, T):
        """(on, pn, flags) da leitura levada à data T (<= t), só com o que se sabe em T: eventos de quantidade com
        data-ex em (ref, T] (base de eventos); para o FRE, eventos aprovados até a aprovação do capital já estão no
        capital: o evento observado na B3 até T com a mesma razão (±2%, até 180 dias depois da aprovação) não é
        aplicado de novo; o que ainda não teve data-ex em T é desfeito pela razão do FRE."""
        T = iso(T)
        inc = self._fre_incluidos(cd, leitura)
        out, flags = [], []
        for grupo, q in (("ON", leitura["on"]), ("PN", leitura["pn"])):
            f, usados = 1.0, set()
            evs = self._ev_classe(cd, grupo)
            for ap, raz, contido in inc:
                lim = (ap + datetime.timedelta(days=180)).isoformat()
                par = next((e for e in evs if e["kind"] == "split" and ap.isoformat() < e["ex"] <= min(lim, T)
                            and abs(e["factor"] / raz - 1) < 0.02 and id(e) not in usados), None)
                if not contido:                                # capital anterior ao evento: aplica na data-ex
                    if par is not None:
                        usados.add(id(par))
                        f *= par["factor"]
                        flags.append("evento_fora_do_fre")
                        if par["status"] != "comprovado":
                            flags.append("evento_qtd_estimado")
                    else:
                        flags.append("evento_fora_do_fre_pendente")
                elif par is not None:
                    usados.add(id(par))
                    flags.append("evento_ja_no_fre")
                elif T < lim:
                    f /= raz                                   # aprovado, ainda sem data-ex em T
                    flags.append("evento_fre_pendente")
            for e in evs:
                if id(e) in usados or not (leitura["ref"] < e["ex"] <= T):
                    continue
                if e["kind"] == "split_unknown":
                    flags.append("evento_qtd_nao_reconciliado")
                    continue
                f *= e["factor"]
                if e["status"] != "comprovado":
                    flags.append("evento_qtd_estimado")
            out.append((q * f, f))
        return out[0][0], out[1][0], out[0][1], out[1][1], flags

    def acoes_circulacao(self, cd, t):
        """N por classe em t (seção 3.4 revisada): composição do capital (DFP/ITR 2020+) ou, antes, FRE (capital
        integralizado − tesouraria do fim do último exercício), atualizado pelos eventos de quantidade com data-ex
        entre a referência e t. Reconciliação (leituras comparadas na data de chegada da nova, com os eventos conhecidos
        até lá): variação fora de [0,67; 1,5] descarta a leitura, salvo escala ×1000 (corrigida e marcada) ou duas
        leituras seguidas que concordam entre si (nova base, marcada). Depois da 1ª composição do capital, o FRE não
        a substitui."""
        t = iso(t)
        lst = [x for x in self._leituras_n(cd) if x["disp"] < t]
        if not lst:
            return None
        aceita, pend, descartes, viu_comp = None, None, [], False
        for x in lst:
            if x["fonte"] == "fre" and viu_comp:
                continue
            viu_comp = viu_comp or x["fonte"] == "composicao"
            x = dict(x, flags=list(x["flags"]))
            if aceita is None:
                aceita = self._ancora(cd, x)                   # escala absoluta da 1ª leitura (EMAE: FRE de 2011 ×1000)
                continue
            T = x["disp"]
            ant = sum(self._estado(cd, aceita, T)[:2])
            ok = None
            for esc in (1.0, 1000.0, "anterior"):               # escala ×1000: composição informada em milhares
                for ref in x["refs"]:                           # a referência alternativa: eventos entre a data de
                    k = 1.0 if esc == "anterior" else esc         # referência e a de chegada já contados
                    y = dict(x, ref=ref, on=x["on"] * k, pn=x["pn"] * k)
                    novo = sum(self._estado(cd, y, T)[:2])
                    r = novo / ant if ant > 0 else None
                    if esc == "anterior" and r is not None:      # a nova é 1000× maior: a anterior estava em milhares
                        r = r / 1000.0
                    if r is not None and RECONC[0] <= r <= RECONC[1]:
                        ok = y
                        if esc == 1000.0:
                            y["flags"] = y["flags"] + ["escala_x1000"]
                        elif esc == "anterior":
                            y["flags"] = y["flags"] + ["escala_anterior_em_milhares"]
                        if ref != x["ref"]:
                            y["flags"] = y["flags"] + ["referencia_na_chegada" if ref == x["disp"] else "referencia_aprovacao"]
                        break
                if ok:
                    break
            if ok:
                aceita, pend = self._ancora(cd, ok), None      # âncora também nas aceitas (IPO: 1ª leitura sem preço)
                continue
            novo = sum(self._estado(cd, x, T)[:2])
            r = novo / ant if ant > 0 else None
            p_tot = sum(self._estado(cd, pend, T)[:2]) if pend is not None else 0.0
            if p_tot > 0 and RECONC[0] <= novo / p_tot <= RECONC[1]:
                # nova base (ETER e MERC: composições em milhares adotadas sem ×1000 depois de um aumento de capital):
                # ×1000 ou ÷1000 quando aproxima a nova base da aceita e a deixa a menos de 5× dela, e não há evento de
                # quantidade sem razão entre as duas (Blue Tech: grupamentos sem razão explicam o salto); depois, a
                # âncora absoluta (P/VPA)
                sem_razao = any(e["kind"] == "split_unknown" and aceita["ref"] < e["ex"] <= T
                                for e in self._eventos_qtd().get(cd, ()))
                k = 1.0
                if ant > 0 and novo > 0 and not sem_razao:
                    k = min((1.0, 1000.0, 0.001), key=lambda k: abs(math.log(novo * k / ant)))
                    if not (0.2 <= novo * k / ant <= 5.0):
                        k = 1.0
                x["flags"].append("nova_base_sem_evento")
                if k != 1.0:
                    x.update(on=x["on"] * k, pn=x["pn"] * k)
                    x["flags"].append("escala_x1000" if k > 1 else "escala_div1000")
                aceita, pend = self._ancora(cd, x), None
            else:
                x["flags"].append("descartada_reconciliacao")
                descartes.append({"disp": x["disp"], "fonte": x["fonte"], "razao": r})
                pend = x
        on, pn, fon, fpn, fl = self._estado(cd, aceita, t)
        flags = sorted(set(aceita["flags"] + fl + (["leituras_descartadas"] if descartes else [])))
        return {"on": on, "pn": pn, "fonte": aceita["fonte"], "ref": aceita["ref"], "disp": aceita["disp"],
                "fator_on": fon, "fator_pn": fpn, "flags": flags, "descartes": descartes}

    def _isin_classe(self, cd, grupo, t):
        """ISIN da classe (ON ou PN) usado no preço: entre os que negociaram nos 21 pregões, o de maior volume CODBDI 02
        em 63 pregões; senão o de maior volume; senão o de negócio mais recente."""
        cands = [i for i in self.isins_cd.get(cd, ()) if self.papel[i]["grupo"] == grupo]
        if not cands:
            return None, []
        info = []
        for i in cands:
            n, vol, ult = self.liquidez(i, t)
            p, d = self.preco(i, t)
            info.append((self.negociou_em(i, t, JAN_MC), vol, d or "", i))
        info.sort(reverse=True)
        return info[0][3], [x[3] for x in info if x[0]]

    def _units_mc(self, cd, t):
        """Units próprias com negócio nos 21 pregões, por volume CODBDI 02 de 63 pregões (decrescente; empate: a
        primeira). comp_ok: composição legível no FCA de t (n_on, n_pn)."""
        out = []
        for i in self.isins_cd.get(cd, ()):
            if self.papel[i]["grupo"] != "UNT" or not self.negociou_em(i, t, JAN_MC):
                continue
            ok, comp, mot = self.unit_propria(i, t)
            if not ok:
                continue
            p, d = self.preco(i, t, max_sessoes=JAN_MC - 1)
            if not p:
                continue
            n_on, n_pn = (comp or {}).get("on") or 0, (comp or {}).get("pn") or 0
            out.append({"isin": i, "preco_unit": p, "data_preco": d, "on": n_on, "pn": n_pn,
                        "comp_ok": mot == "ok" and n_on + n_pn > 0, "vol63": self.liquidez(i, t)[1]})
        out.sort(key=lambda x: -x["vol63"])
        return out

    def _residual(self, t, x, y, isin_y, unit):
        """Preço da classe x pelo residual da unit (emenda rc6, 1): no pregão mais recente dos 21 em que a unit e a
        classe y negociaram, P_x = (P_unit − n_y·P_y)/n_x, com a composição vigente. Válido se P_x > 0 e
        0,5·P_y <= P_x <= 2·P_y. None se não houver pregão comum ou n_x = 0."""
        nx, ny = unit[x.lower()], unit[y.lower()]
        w = self._janela(t, JAN_MC)
        if not nx or w is None:
            return None
        for j in range(w[1], w[0] - 1, -1):
            s = self.sess[j]
            pu, py = self.negocio(unit["isin"], s), self.negocio(isin_y, s)
            if pu and py:
                px = (pu - ny * py) / nx
                return {"preco": px, "data": s, "preco_unit": pu, "preco_outra": py, "n_x": nx, "n_y": ny,
                        "unit": unit["isin"], "valido": px > 0 and RESID[0] * py <= px <= RESID[1] * py}
        return None

    def mc(self, cd, t):
        """Valor de mercado em t (seção 3.4 com a emenda rc6, 1): Σ_{ON,PN} P_cru × N, sem units (não duplica).

        Preço de cada classe: o próprio (último fechamento, qualquer CODBDI, com negócio nos 21 pregões até t; várias
        PN: o da PN de maior volume, marcado 'pn_varias_classes'). Classe sem preço próprio (sem negócio nos 21 pregões
        ou nunca negociada), sem usar o último preço próprio:
          1. residual da unit, quando a unit e a outra classe negociaram no mesmo pregão dos 21 (o mais recente com as
             duas): P_x = (P_unit − n_y·P_y)/n_x, composição vigente; só vale se P_x > 0 e 0,5·P_y <= P_x <= 2·P_y;
          2. senão, hipótese de preço igual por ação: o preço por ação do instrumento negociado da empresa (entre a
             outra classe com preço próprio e a unit com composição legível, o de maior volume CODBDI 02 em 63 pregões;
             empate: a classe), isto é, P_y ou P_unit/(n_on + n_pn).

        identificacao: 'proprio' (todas com preço próprio; também quando só classes com menos de 5% das ações em
        circulação vão pela hipótese, marcado 'hipotese_menor_5pct'), 'residual', 'hipotese' (alguma classe pela
        hipótese com 5% ou mais das ações) ou 'nao_identificado' (nenhum instrumento da empresa negociou nos 21
        pregões; 'mc' sai pelo último preço próprio, marcado, só para relato: o chamador trata V como indefinido).
        frac_hipotese: fração das ações em circulação precificadas pela hipótese. sens (só com classe pela hipótese):
        MC com essas classes a 0,8 e 1,25 vez o preço da hipótese e pelo último preço próprio (None se alguma não tem).
        Sob hipótese: V e sinais calculados, compras ordinárias permitidas, compras extras não (decisão do chamador)."""
        t = iso(t)
        n = self.acoes_circulacao(cd, t)
        if n is None:
            return None
        flags = list(n["flags"])
        partes = {}
        for grupo, q in (("ON", n["on"]), ("PN", n["pn"])):
            if q <= 0.5:
                continue
            isin, com_preco = self._isin_classe(cd, grupo, t)
            if grupo == "PN" and len(com_preco) > 1:
                flags.append("pn_varias_classes")
            ult_p, ult_d = self.preco(isin, t) if isin else (None, None)
            p, d = self.preco(isin, t, max_sessoes=JAN_MC - 1) if isin else (None, None)
            if p is not None and not self.negociou_em(isin, t, JAN_MC):
                p, d = None, None
            partes[grupo] = {"isin": isin, "preco": p, "data_preco": d, "n": q,
                             "fonte": "proprio" if p is not None else None,
                             "ultimo_proprio": ult_p if p is None else None,
                             "data_ultimo_proprio": ult_d if p is None else None}
            if ult_p is None:
                flags.append("classe_nunca_negociada_" + grupo.lower())
        sem = [g for g, x in partes.items() if x["fonte"] is None]
        units = self._units_mc(cd, t) if sem else []
        ident = "proprio"
        for g in sem:
            x = partes[g]
            y = "PN" if g == "ON" else "ON"
            yp = partes.get(y)
            outra = yp if yp is not None and yp["fonte"] == "proprio" else None
            u_ok = [u for u in units if u["comp_ok"]]
            # 1. residual da unit (a unit de maior volume que contém a classe x)
            u_res = next((u for u in u_ok if u[g.lower()]), None)
            if outra is not None and u_res is not None:
                r = self._residual(t, g, y, outra["isin"], u_res)
                if r is not None and r["valido"]:
                    x.update(preco=r["preco"], data_preco=r["data"], fonte="residual", residual=r)
                    flags.append("preco_residual_unit_" + g.lower())
                    continue
                if r is not None:
                    x["residual_rejeitado"] = r
                    flags.append("residual_rejeitado_" + g.lower())
            # 2. hipótese de preço igual por ação
            cands = []
            if outra is not None:
                cands.append((self.liquidez(outra["isin"], t)[1], 1, outra["preco"], outra["data_preco"],
                              "outra_classe", outra["isin"]))
            for u in u_ok[:1]:
                cands.append((u["vol63"], 0, u["preco_unit"] / (u["on"] + u["pn"]), u["data_preco"], "unit",
                              u["isin"]))
            if cands:
                c = max(cands, key=lambda c: (c[0], c[1]))
                x.update(preco=c[2], data_preco=c[3], fonte="hipotese", hipotese_de=c[4], hipotese_isin=c[5])
                flags.append("preco_hipotese_%s_%s" % (c[4], g.lower()))
        tot_n = sum(x["n"] for x in partes.values())
        hip = [g for g, x in partes.items() if x["fonte"] == "hipotese"]
        frac_hip = sum(partes[g]["n"] for g in hip) / tot_n if tot_n > 0 else 0.0
        if any(x["fonte"] is None for x in partes.values()):
            # nenhum instrumento utilizável negociou nos 21 pregões: não identificado (só relato)
            ident = "nao_identificado"
            flags.append("mc_nao_identificado")
            if any(u for u in units if not u["comp_ok"]):
                flags.append("unit_sem_composicao")
            for g, x in partes.items():
                if x["fonte"] is None and x["ultimo_proprio"] is not None:
                    x.update(preco=x["ultimo_proprio"], data_preco=x["data_ultimo_proprio"], fonte="ultimo_proprio")
            for g, x in partes.items():                     # classe nunca negociada: último preço da outra classe
                if x["fonte"] is None:
                    outra = [y for k, y in partes.items() if k != g and y["preco"] is not None]
                    if outra:
                        x.update(preco=outra[0]["preco"], data_preco=outra[0]["data_preco"],
                                 fonte="ultimo_proprio_outra_classe")
            frac_hip = 0.0
        elif hip and frac_hip >= HIP_MIN:
            ident = "hipotese"
        elif any(x["fonte"] == "residual" for x in partes.values()):
            ident = "residual"
        if hip and ident != "hipotese" and ident != "nao_identificado":
            flags.append("hipotese_menor_5pct")
        if hip and ident != "nao_identificado":
            fixo = sum(x["preco"] * x["n"] for g, x in partes.items() if g not in hip)
            ult = [partes[g]["ultimo_proprio"] for g in hip]
            sens = {"mc_0.8": fixo + sum(SENS[0] * partes[g]["preco"] * partes[g]["n"] for g in hip),
                    "mc_1.25": fixo + sum(SENS[1] * partes[g]["preco"] * partes[g]["n"] for g in hip),
                    "mc_ultimo_proprio": (fixo + sum(partes[g]["ultimo_proprio"] * partes[g]["n"] for g in hip))
                    if all(u is not None for u in ult) else None}
        else:
            sens = None
        out = {"partes": partes, "n": n, "identificacao": ident, "frac_hipotese": frac_hip, "sens": sens,
               "incerto": bool(sem)}
        if any(x["preco"] is None for x in partes.values()):
            flags.append("sem_preco")
            out.update(mc=None, flags=sorted(set(flags)))
            return out
        out.update(mc=sum(x["preco"] * x["n"] for x in partes.values()), flags=sorted(set(flags)))
        return out

    def _preco_unit(self, cd, t):
        """Preço por ação de uma unit própria com composição legível e negócio nos 21 pregões (a de maior volume):
        preço / (n_on + n_pn)."""
        u = next((u for u in self._units_mc(cd, t) if u["comp_ok"]), None)
        if u is None:
            return None
        return {"isin": u["isin"], "preco_unit": u["preco_unit"], "preco_por_acao": u["preco_unit"] / (u["on"] + u["pn"]),
                "on": u["on"], "pn": u["pn"]}

    # ================================================================== eventos e saídas
    def _carrega_eventos(self):
        """Eventos e saídas de base/eventos.sqlite via eventos_sim.carrega_para_sim, com ISIN e empresa.
        Saídas: uma por classe (ticker -> sessão de saída, categoria da seção 3.6, valor documentado ou None);
        metadados (ISIN, empresa, situação do documento) de `saida_papel`, ou de `saida` em bases antigas."""
        kw = {}
        if self.momento_pagamento is not None:
            if "momento_pagamento" in _parametros(carrega_para_sim):
                kw["momento_pagamento"] = self.momento_pagamento
                self.momento_pagamento_efetivo = self.momento_pagamento
            else:                                   # carregador sem o parâmetro: comportamento atual, marcado
                self.momento_pagamento_efetivo = None
                print("AVISO: eventos_sim.carrega_para_sim não aceita momento_pagamento; carregado sem ele "
                      "(pedido: %s)" % self.momento_pagamento, file=sys.stderr)
        ev, dl = carrega_para_sim(db=self.eventos_db, de="2008-01-01", ate="2099-12-31", **kw)
        lst = []
        for e in ev:
            e = dict(e)
            e["ex"] = iso(e["ex"])
            if e.get("pay"):
                e["pay"] = iso(e["pay"])
            if "credito_estimado" not in e:         # carregador sem o campo: crédito estimado = status estimado (como sim.py)
                e["credito_estimado"] = e["kind"] in ("div", "jcp", "rights") and e.get("status") == "estimado"
                e["credito_estimado_derivado"] = True
            e["isin"] = self.isin_do_ticker(e["ticker"], e["ex"])
            e["cd_cvm"] = self.empresa_do_isin(e["isin"]) if e["isin"] else None
            if e.get("to_ticker"):
                e["to_isin"] = (self.isin_do_ticker(e["to_ticker"], e["ex"])
                                or self.isin_do_ticker(e["to_ticker"], e["ex"], so_papel=False))
            lst.append(e)
        lst.sort(key=lambda e: e["ex"])
        qtd = defaultdict(list)
        for e in lst:
            if e["kind"] in ("split", "split_unknown") and e["cd_cvm"] is not None:
                qtd[e["cd_cvm"]].append(e)
        tabelas = {r[0] for r in self.db_ev.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        meta = {}
        if "saida_papel" in tabelas:
            for r in _rows(self.db_ev, "SELECT * FROM saida_papel"):
                meta.setdefault(r["ticker"], []).append(r)
        saidas = {}
        for tk, (sess, cat, val) in dl.items():
            sess = iso(sess)
            m = next((r for r in meta.get(tk, ()) if r.get("sessao_saida") == sess), None) or \
                (meta.get(tk) or [None])[0]
            isin = (m or {}).get("isin") or self.isin_do_ticker(tk, sess)
            cd = self.empresa_do_isin(isin) if isin else None
            if cd is None and m:
                cd = m.get("cd_cvm")
            saidas[isin or tk] = {"ticker": tk, "isin": isin, "cd_cvm": cd, "data": sess, "categoria": cat,
                                  "valor_documentado": val, "tratamento": (m or {}).get("tratamento"),
                                  "status": (m or {}).get("status"), "doc_ref": (m or {}).get("doc_ref")}
        # Conferência: termos documentados em dinheiro valem na data documentada mesmo sem cancelamento (seção 3.6).
        # Desde a correção de eventos_sim (03/11) todos chegam por carrega_para_sim e este laço não acrescenta nada;
        # numa base antiga, a classe que faltar entra de saida_papel, marcada.
        for tk, rs in meta.items():
            for m in rs:
                if m.get("tratamento") != "dinheiro" or not m.get("sessao_saida") or m.get("valor_documentado") is None:
                    continue
                isin = m.get("isin")
                if isin in saidas or tk in dl:
                    continue
                saidas[isin] = {"ticker": tk, "isin": isin, "cd_cvm": self.empresa_do_isin(isin) or m.get("cd_cvm"),
                                "data": iso(m["sessao_saida"]), "categoria": m.get("categoria"),
                                "valor_documentado": m["valor_documentado"], "tratamento": "dinheiro",
                                "status": m.get("status"), "doc_ref": m.get("doc_ref"),
                                "fonte": "saida_papel_sem_cancelamento"}
        self._ev = {"lista": lst, "qtd": qtd, "saidas": saidas}

    def isins_destino(self):
        """ISINs recebidos em eventos (incorporação, espécie, troca de código), inclusive fora de `papel` (BDRs)."""
        if self._ev is None:
            self._carrega_eventos()
        return {e["to_isin"] for e in self._ev["lista"] if e.get("to_isin")}

    def eventos(self, de, ate, cd=None):
        """Eventos com data-ex em [de, ate] (carrega_para_sim, usar_no_sim=1), com isin, cd_cvm e status."""
        if self._ev is None:
            self._carrega_eventos()
        de, ate = iso(de), iso(ate)
        return [e for e in self._ev["lista"] if de <= e["ex"] <= ate and (cd is None or e["cd_cvm"] == cd)]

    def eventos_conhecidos(self, t, cd=None):
        """Eventos já em vigor em t (data-ex <= t)."""
        return self.eventos("0000-01-01", t, cd)

    def proventos_pagos(self, de, ate, cd=None):
        """Proventos cujo caixa entra em [de, ate] (data de pagamento) e já com data-ex até `ate` (correção B2 da
        aprovação de metodologia: pagamento anterior à data-ex não aparece antes da data-ex)."""
        if self._ev is None:
            self._carrega_eventos()
        return [e for e in self._ev["lista"] if e["kind"] in ("div", "jcp") and e.get("pay")
                and iso(de) <= e["pay"] <= iso(ate) and e["ex"] <= iso(ate) and (cd is None or e["cd_cvm"] == cd)]

    def saidas(self, t=None):
        """Saídas da bolsa lançadas até t (data de lançamento <= t), uma por classe: termos documentados na data
        documentada (liquidação da OPA), mesmo sem DT_CANCEL; sem documento, na sessão do cancelamento, pelo cenário da
        seção 3.6. Incorporações em ações saem por evento merger_shares. Chave: ISIN."""
        if self._ev is None:
            self._carrega_eventos()
        return {k: v for k, v in self._ev["saidas"].items() if t is None or (v["data"] and v["data"] <= iso(t))}

    def saida_empresa(self, cd, t=None):
        for v in self.saidas(t).values():
            if v["cd_cvm"] == cd:
                return v
        return None

    # ================================================================== macro
    def _carrega_macro(self):
        m = self.db_macro
        self.cdi = m.execute("SELECT data, taxa FROM cdi ORDER BY data").fetchall()
        self._cdi_d = [r[0] for r in self.cdi]
        self._ipca = m.execute("SELECT mes, indice, disponivel_em FROM ipca ORDER BY mes").fetchall()
        self._ibov = dict(m.execute("SELECT data, nivel FROM ibov"))
        self._tes = None

    def ipca(self, t):
        """Último número-índice divulgado até t (disponivel_em <= t): {'mes', 'indice', 'disponivel_em'}."""
        best = None
        for mes, ind, disp in self._ipca:
            if disp <= iso(t) and (best is None or mes > best[0]):
                best = (mes, ind, disp)
        return None if best is None else {"mes": best[0], "indice": best[1], "disponivel_em": best[2]}

    def ipca_mes(self, mes):
        for m, ind, _ in self._ipca:
            if m == mes:
                return ind
        return None

    def cdi_taxas(self, d0, d1):
        """[(dia, taxa)] dos dias úteis bancários em [d0, d1): cada taxa rende de seu dia até o seguinte."""
        a, b = bisect.bisect_left(self._cdi_d, iso(d0)), bisect.bisect_left(self._cdi_d, iso(d1))
        return self.cdi[a:b]

    def cdi_fator(self, d0, d1, hash_modelo_final=None):
        """Fator de crescimento do CDI de d0 (saldo do fim do pregão d0) até d1: Π(1+taxa) dos dias úteis bancários
        em [d0, d1), inclusive dias sem pregão (feriados só da B3). Função de desempenho: chama a trava."""
        trava.checa_janela(_date(d0), _date(d1), hash_modelo_final)
        f = 1.0
        for _, r in self.cdi_taxas(d0, d1):
            f *= 1.0 + r
        return f

    def ibov(self, d):
        """(nível, marcado) do Ibovespa no pregão d. Nos 3 pregões ausentes da fonte repete o fechamento anterior."""
        d = iso(d)
        if d in self._ibov:
            return self._ibov[d], False
        prev = [x for x in self._ibov if x < d]
        return (self._ibov[max(prev)], True) if prev else (None, True)

    def serie_ibov(self, d0, d1, hash_modelo_final=None):
        """{pregão: (nível, marcado)} em [d0, d1] (benchmark: função de desempenho, chama a trava)."""
        trava.checa_janela(_date(d0), _date(d1), hash_modelo_final)
        return {d: self.ibov(d) for d in self.sessoes(d0, d1)}

    def _tesouro(self):
        if self._tes is None:
            tes = defaultdict(lambda: defaultdict(list))
            for d, tit, venc, tx in self.db_macro.execute(
                    "SELECT data, titulo, vencimento, taxa_compra FROM tesouro_titulos WHERE valido=1 "
                    "AND titulo IN ('LTN','NTN-F','NTN-B','NTN-B Principal') AND taxa_compra IS NOT NULL ORDER BY data"):
                fam = "pre" if tit in PRE_FAM else "real"
                tes[fam][d].append((tit, venc, tx))
            self._tes = {f: (sorted(v), v) for f, v in tes.items()}
        return self._tes

    def _mais_proximo(self, fam, t):
        datas, por = self._tesouro()[fam]
        i = bisect.bisect_right(datas, iso(t)) - 1
        if i < 0:
            return None
        d = datas[i]
        td = _date(t)
        try:
            alvo = td.replace(year=td.year + 10)
        except ValueError:
            alvo = td.replace(year=td.year + 10, day=28)
        best = None
        for tit, venc, tx in por[d]:
            dist = abs((_date(venc) - alvo).days)
            k = (dist, 0 if tit in SEM_CUPOM else 1, venc)
            if best is None or k < best[0]:
                best = (k, {"titulo": tit, "vencimento": venc, "taxa": tx, "data_cotacao": d,
                            "distancia_dias": dist, "defasada": d != iso(t)})
        return best[1]

    def taxas(self, t):
        """Taxas da seção 6.3 em t pela regra do vencimento mais próximo de t + 10 anos (sem interpolação):
        y_pre (LTN ou NTN-F), y_real (NTN-B ou NTN-B Principal), taxa de compra da manhã; empate -> sem cupom; sem
        cotação em t -> último dia anterior. π = (1+y_pre)/(1+y_real) − 1; g = 1,02(1+π) − 1."""
        pre, real = self._mais_proximo("pre", t), self._mais_proximo("real", t)
        if pre is None or real is None:
            return None
        pi = (1 + pre["taxa"]) / (1 + real["taxa"]) - 1
        return {"y_pre": pre["taxa"], "y_real": real["taxa"], "pi": pi, "g": 1.02 * (1 + pi) - 1,
                "pre": pre, "real": real}


__all__ = ["PIT", "Membro", "iso"]


# ================================================================== resultado financeiro e juros pagos (rc6, J5 c/d)
# Acessor PIT de base/financeiro.sqlite (pipeline/cvm_financeiro.py). Este bloco é anexado ao fim de pit.py sem mudar
# o resto (pipeline/pit_financeiro.patch); até lá, qmodv3/sinais.py o usa por este módulo (instala(PIT)).
import json as _json_fin
import os as _os_fin
import sqlite3 as _sqlite3_fin

try:                                         # anexado a pit.py, iso já existe; como módulo separado, vem de pit
    iso  # noqa: B018
except NameError:
    from pit import iso  # noqa: E402

FIN_ITENS = ("rf", "rec_fin", "desp_fin", "fx", "jp")


def _fin_linhas(self, cd):
    """Linhas acumuladas de financeiro.sqlite da empresa: (doc, dt_refer, versao, basis, ordem) -> linha."""
    c = self._cache["financeiro"]
    if cd not in c:
        if not hasattr(self, "db_fin"):
            path = _os_fin.path.join(self.base, "financeiro.sqlite")
            self.db_fin = _sqlite3_fin.connect("file:%s?mode=ro" % path, uri=True, check_same_thread=False) \
                if _os_fin.path.exists(path) else None
        out = {}
        if self.db_fin is not None:
            cur = self.db_fin.execute("SELECT * FROM documento WHERE cd_cvm=? AND tipo_periodo='acumulado'", (cd,))
            cols = [x[0] for x in cur.description]
            for r in cur:
                d = dict(zip(cols, r))
                out[(d["doc"], d["dt_refer"], d["versao"], d["basis"], d["ordem"])] = d
        c[cd] = out
    return c[cd]


def _fin_partes(txt):
    """'YTD:ITR 2019-03-31 v1 receb 2019-04-24' | 'FY:DFP … base ind' | 'YTD-1 comparativo:ITR …' ->
    (sinal, doc, dt_refer, versao, dt_receb, ordem, base forçada)."""
    out = []
    for p in _json_fin.loads(txt):
        tag, resto = p.split(":", 1)
        w = resto.split()
        doc, dref, ver, receb = w[0], w[1], int(w[2][1:]), w[4]
        base = "ind" if "base ind" in resto else None
        sinal = -1 if tag.startswith("YTD-1") else 1
        out.append((sinal, doc, dref, ver, receb, "pen" if "comparativo" in tag else "ult", base))
    return out


def financeiro_ttm(self, cd, t, item, ancora="ebit", permite_comparativo=True):
    """Últimos 12 meses de um item de financeiro.sqlite (rf, rec_fin, desp_fin, fx, jp) com exatamente as regras de
    ttm(): o mesmo período, documento, base e método do TTM do item `ancora` (padrão: o EBIT do J5), e as mesmas
    partes (DFP; ou acumulado do ITR + exercício anterior − acumulado do ano anterior, este pela coluna comparativa do
    próprio ITR no método itr_comparativo; a parte FY na base individual quando a de ttm() a lê assim). Disponível
    só com dt_disp < t (todas as partes com dt_receb < t).
    Devolve None (sem TTM) ou {"valor", "dt_refer", "doc", "metodo", "basis", "partes": [{doc, dt_refer, versao,
    dt_receb, ordem, basis, valor, n_jp, n_sub, misto}], "flags"}; "valor" é None se faltar o item em alguma parte."""
    if item not in FIN_ITENS:
        raise ValueError(item)
    t = iso(t)
    tt = self.ttm(cd, t, permite_comparativo=permite_comparativo)
    if not tt:
        return None
    met = tt["_metodo"].get(ancora)
    if met is None:
        return None
    row = next((r for r in self._ttm_cd(cd) if r["dt_refer"] == tt["_dt_refer"] and r["doc"] == tt["_doc"]
                and r["item"] == ancora and r["metodo"] == met and r["dt_disp"] < t
                and (r.get("basis") in (tt["_basis"], None))), None)
    if row is None or not row.get("partes"):
        return None
    linhas = self._fin_linhas(cd)
    partes, flags, val = [], [], 0.0
    for sinal, doc, dref, ver, receb, ordem, base in _fin_partes(row["partes"]):
        b = base or row.get("basis") or tt["_basis"]
        x = linhas.get((doc, dref, ver, b, ordem))
        if receb >= t:
            raise AssertionError("parte do TTM recebida em t ou depois: %s %s %s" % (cd, doc, dref))
        v = None if x is None else x.get(item)
        partes.append({"doc": doc, "dt_refer": dref, "versao": ver, "dt_receb": receb, "ordem": ordem, "basis": b,
                       "valor": v, "n_jp": None if x is None else x.get("n_jp"),
                       "n_sub": None if x is None else x.get("n_sub"), "misto": None if x is None else x.get("misto"),
                       "tem_dfc": None if x is None else x.get("tem_dfc")})
        if x is None:
            flags.append("parte_sem_financeiro")
        if val is not None:
            val = None if v is None else val + sinal * v
    if met == "itr_comparativo":
        flags.append("itr_comparativo")
    return {"valor": val, "dt_refer": tt["_dt_refer"], "doc": tt["_doc"], "metodo": met, "basis": tt["_basis"],
            "partes": partes, "flags": flags}


def instala(cls):
    """Liga o acessor à classe PIT (equivale ao bloco anexado a pit.py)."""
    if not hasattr(cls, "financeiro_ttm"):
        cls._fin_linhas = _fin_linhas
        cls.financeiro_ttm = financeiro_ttm
    return cls


try:                                         # anexado a pit.py: liga o acessor à classe definida acima
    instala(PIT)  # noqa: F821
except NameError:
    pass
