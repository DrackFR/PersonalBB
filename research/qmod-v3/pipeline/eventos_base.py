import os
"""Base comum da camada de eventos (pipeline/eventos.py): caminhos, leitura só-leitura e utilidades de calendário.

Regra da amostra reservada (jul/2012–mai/2018): aqui só se leem preços nas datas candidatas a evento
(mudanças de DISMES, eventos documentados, ±3 pregões), para reconciliação. Nenhum retorno é calculado.
"""
import bisect
import collections
import json
import math
import re
import sqlite3
import unicodedata

BASE = "/home/claude/v3/base"
PRECOS = BASE + "/precos.sqlite"
CADASTRO = BASE + "/cadastro.sqlite"
FUNDAMENTOS = BASE + "/fundamentos.sqlite"
TERMINAL = "/home/claude/bt/data/personalbb.sqlite"
OUT_DB = BASE + "/eventos.sqlite"
OUT_REL = BASE + "/relatorio_eventos.md"

JANELA = ("2012-07-01", "2018-05-31")
DESENV = ("2018-06-01", "2026-10-31")
TOL_PRECO = 0.15          # concordância 5 (seção 3.5): razão do preço cru em ±15%


def em_janela(d):
    return d is not None and JANELA[0] <= d <= JANELA[1]


def ro(path):
    return sqlite3.connect("file:%s?mode=ro" % path, uri=True)


def norm_txt(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().upper()
    return re.sub(r"[^A-Z0-9 ]+", " ", s).strip()


def mediana(v):
    v = sorted(v)
    n = len(v)
    if not n:
        return None
    return v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2


def flag_tokens(flag):
    """Sinalizador ESPECI ('ED', 'EDJ', 'EB', 'EG'...) -> conjunto de letras de direito após o 'E'."""
    f = (flag or "").strip()
    if not f.startswith("E"):
        return set()
    return set(f[1:])


def flag_qtd(flag):
    t = flag_tokens(flag)
    return "B" in t or "G" in t


def flag_caixa(flag):
    t = flag_tokens(flag)
    return bool(t & {"D", "J", "R"})


def tipo_isin(isin):
    """Classificação do ISIN pelo tipo (posições 7-9): ACN ação, CDA/UNT unit, BDR, D0x direito, R0x recibo, N0x bônus."""
    t = isin[6:9]
    if t == "ACN":
        return "acao"
    if t in ("CDA", "UNT"):
        return "unit"
    if t == "BDR":
        return "bdr"
    if t[0] == "D" and t[1:].isdigit():
        return "direito"
    if t[0] == "R" and t[1:].isdigit():
        return "recibo"
    if t[0] == "N" and t[1:].isdigit():
        return "bonus"
    return "outro"


class Calendario:
    def __init__(self, days):
        self.days = days
        self.idx = {d: i for i, d in enumerate(days)}

    def prox_apos(self, d):
        """Primeiro pregão estritamente depois de d."""
        i = bisect.bisect_right(self.days, d)
        return self.days[i] if i < len(self.days) else None

    def em_ou_apos(self, d):
        i = bisect.bisect_left(self.days, d)
        return self.days[i] if i < len(self.days) else None

    def ate(self, d):
        i = bisect.bisect_right(self.days, d) - 1
        return self.days[i] if i >= 0 else None

    def limite_pagamento(self, fim):
        """Data-limite do caixa (rc6, R1): o documento sustenta pagamento até o último dia útil bancário <= fim (CDI do
        SGS 12, que inclui os dias sem pregão, como 31/12); o crédito entra no primeiro pregão >= esse dia, nunca antes.
        Depois do fim dos dados, a própria data (fica em D^rec)."""
        if fim > self.days[-1]:
            return fim
        ub = _dias_uteis_bancarios()
        i = bisect.bisect_right(ub, fim) - 1
        lb = ub[i] if i >= 0 else fim
        return self.em_ou_apos(lb) or fim

    def desloc(self, d, k):
        i = self.idx.get(d)
        if i is None:
            i = bisect.bisect_left(self.days, d)
        j = i + k
        return self.days[j] if 0 <= j < len(self.days) else None

    def dist(self, a, b):
        return bisect.bisect_left(self.days, b) - bisect.bisect_left(self.days, a)


class Precos:
    """Fechamentos crus por ISIN e mudanças de DISMES (com razão recalculada só nas datas candidatas)."""

    def __init__(self):
        con = ro(PRECOS)
        self.cal = Calendario([r[0] for r in con.execute("SELECT data FROM pregao ORDER BY data")])
        self.close = collections.defaultdict(dict)       # isin -> {data: fechamento}
        self.info = {}                                    # isin -> dict(first, last, n, vol, classe, codbdis, nomres)
        self.tick_dia = collections.defaultdict(dict)     # isin -> {data: ticker}
        for d, isin, tk, cb, classe, nomres, fe, vol in con.execute(
                "SELECT data, isin, ticker, codbdi, classe, nomres, fechamento, voltot FROM cotacao"):
            self.close[isin][d] = fe
            self.tick_dia[isin][d] = tk
            i = self.info.get(isin)
            if i is None:
                i = self.info[isin] = {"first": d, "last": d, "n": 0, "vol": 0.0, "classe": collections.Counter(),
                                       "codbdi": collections.Counter(), "nomres": nomres, "last_nomres_d": d,
                                       "last02": None, "vol_dev": 0.0}
            i["n"] += 1
            i["vol"] += vol or 0.0
            if d >= DESENV[0]:
                i["vol_dev"] += vol or 0.0
            i["classe"][classe] += 1
            i["codbdi"][cb] += 1
            if d < i["first"]:
                i["first"] = d
            if d > i["last"]:
                i["last"] = d
            if d >= i["last_nomres_d"]:
                i["last_nomres_d"], i["nomres"] = d, nomres
            if cb == "02" and (i["last02"] is None or d > i["last02"]):
                i["last02"] = d
        self.sorted_days = {isin: sorted(v) for isin, v in self.close.items()}
        self.ticker_isin = collections.defaultdict(list)  # ticker -> [(isin, primeira, ultima, sessoes)]
        self.isin_tickers = collections.defaultdict(list)
        for tk, isin, a, b, n in con.execute(
                "SELECT ticker, isin, primeira_data, ultima_data, sessoes FROM ticker_isin"):
            self.ticker_isin[tk].append((isin, a, b, n))
            self.isin_tickers[isin].append((tk, a, b, n))
        self.dm = collections.defaultdict(list)           # isin -> [dict] em ordem de data
        for row in con.execute(
                "SELECT isin, data, ticker, dismes_ant, dismes_novo, especi, especi_ant, data_ant, sessoes_lacuna, "
                "fech_ant, abertura, fechamento, janela_reservada FROM dismes_mudanca ORDER BY isin, data"):
            isin, d, tk, da, dn, e, ea, dant, lac, fa, ab, fe, jan = row
            self.dm[isin].append({"isin": isin, "data": d, "ticker": tk, "especi": e, "especi_ant": ea,
                                  "flag": (e or "")[4:8].strip(), "data_ant": dant, "lacuna": lac,
                                  "fech_ant": fa, "abertura": ab, "fechamento": fe, "janela": jan,
                                  # razão recalculada aqui: permitido só porque é data candidata (mudança de DISMES)
                                  "r": (fe / fa) if fa and fe else None})
        self.liq = list(con.execute(
            "SELECT data_ref, isin, ticker, sessoes_neg_252, vol_medio_63 FROM liquidez_mensal"))
        con.close()

    def ticker_em(self, isin, d):
        """Ticker do ISIN no pregão d (ou o último antes, ou o primeiro depois)."""
        td = self.tick_dia.get(isin, {})
        if d in td:
            return td[d]
        ds = self.sorted_days.get(isin, [])
        i = bisect.bisect_right(ds, d) - 1
        if i >= 0:
            return td[ds[i]]
        return td[ds[0]] if ds else None

    def isin_do_ticker(self, tk, d=None):
        lst = self.ticker_isin.get(tk, [])
        if not lst:
            return None
        if d:
            ok = [x for x in lst if x[1] <= d <= x[2]]
            if ok:
                return max(ok, key=lambda x: x[3])[0]
        return max(lst, key=lambda x: (x[2], x[3]))[0]

    def fech_ate(self, isin, d, max_sess=10):
        """Último fechamento do ISIN em ou antes de d (até max_sess pregões), e a data."""
        ds = self.sorted_days.get(isin, [])
        i = bisect.bisect_right(ds, d) - 1
        if i < 0:
            return None, None
        dd = ds[i]
        if self.cal.dist(dd, d) > max_sess:
            return None, None
        return self.close[isin][dd], dd

    def fech_apos(self, isin, d, max_sess=10):
        ds = self.sorted_days.get(isin, [])
        i = bisect.bisect_left(ds, d)
        if i >= len(ds):
            return None, None
        dd = ds[i]
        if self.cal.dist(d, dd) > max_sess:
            return None, None
        return self.close[isin][dd], dd

    def dm_para(self, isin, E, max_sess=10):
        """Mudança de DISMES que registra um evento com data-ex E: a primeira com data >= E e data_ant < E.

        Se o papel não negociou em E, a mudança aparece no primeiro pregão seguinte com negócio (marcado)."""
        for c in self.dm.get(isin, []):
            if c["data"] >= E:
                if c["data_ant"] is not None and c["data_ant"] < E and self.cal.dist(E, c["data"]) <= max_sess:
                    return c
                return None
        return None


def load_brapi():
    """brapi:<T>:max:v3 (dividendos, eventos de ações), events:<T> (eventos com ISIN) e barras ajustadas."""
    con = ro(TERMINAL)
    out = {}
    for k, v in con.execute("SELECT k, v FROM kv WHERE k LIKE 'brapi:%:max:v3'"):
        d = json.loads(v).get("data") or {}
        t = k.split(":")[1]
        out[t] = {"dividends": d.get("dividends") or [], "share_events": d.get("share_events") or [],
                  "events": [], "bars": {}}
    for k, v in con.execute("SELECT k, v FROM kv WHERE k LIKE 'events:%'"):
        t = k.split(":", 1)[1]
        d = (json.loads(v).get("data") or {}).get("items") or []
        out.setdefault(t, {"dividends": [], "share_events": [], "events": [], "bars": {}})["events"] = d
    for t, d, cl in con.execute("SELECT ticker, date, close FROM price_bar WHERE source='brapi'"):
        if t in out:
            out[t]["bars"][d] = cl
    con.close()
    return out


def rnd(x, n=6):
    return None if x is None else round(x, n)


def simples(f, tol=0.04):
    """Razão 'redonda' mais próxima (para nota de eventos sem documento): k, 1/k, 1+b."""
    cands = [k for k in (2, 3, 4, 5, 6, 8, 10, 20, 25, 50, 100, 1000)]
    cands = cands + [1 / k for k in cands] + [1 + b / 100 for b in (5, 10, 15, 20, 25, 30, 40, 50, 60, 75)] + \
        [1.5, 2.5, 1 / 1.5]
    best = min(cands, key=lambda c: abs(math.log(f / c)))
    return best if abs(math.log(f / best)) <= tol else None


_UB = None


def _dias_uteis_bancarios():
    """Dias úteis bancários: as datas da taxa CDI (SGS 12) em base/macro.sqlite."""
    global _UB
    if _UB is None:
        import sqlite3
        con = sqlite3.connect("file:%s?mode=ro" % os.path.join(os.path.dirname(OUT_DB), "macro.sqlite"), uri=True)
        _UB = [r[0] for r in con.execute("SELECT data FROM cdi ORDER BY data")]
        con.close()
    return _UB
