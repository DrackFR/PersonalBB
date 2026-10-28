"""Synthetic fixture data for offline development and tests.

Everything here is FICTIONAL (company "Demonstração S.A.", ticker DEMO3) and
is labelled 'FIXTURE' in every response so it can never be mistaken for data.
"""

import math
import random
from datetime import date, timedelta

from .calendar_br import is_business_day

SOURCE = "FIXTURE (sintético)"
TICKER = "DEMO3"

SECURITY = {"id": "BR:DEMO3", "ticker": "DEMO3", "name": "Demonstração S.A. (fictícia)", "cnpj": "00.000.000/0001-00",
            "cd_cvm": "0", "isin": "BRDEMOACNOR0", "class": "EQ", "currency": "BRL", "mic": "BVMF",
            "source": SOURCE, "ingested_at": None}

COMPANY = {"cd_cvm": "0", "cnpj": "00.000.000/0001-00", "name": "DEMONSTRAÇÃO S.A.", "trade_name": "DEMO",
           "sector": "Fictício - Dados de Teste", "situation": "ATIVO", "registered": "2000-01-01",
           "category": "Categoria A", "city": "SÃO PAULO", "uf": "SP", "control": "PRIVADO", "source": SOURCE}


def bars(days: int = 1100) -> list[dict]:
    rng = random.Random(42)
    out = []
    px = 20.0
    d = date.today() - timedelta(days=days)
    while d <= date.today():
        if is_business_day(d):
            r = rng.gauss(0.0003, 0.018)
            o = px
            c = max(1.0, px * math.exp(r))
            h = max(o, c) * (1 + abs(rng.gauss(0, 0.006)))
            l = min(o, c) * (1 - abs(rng.gauss(0, 0.006)))
            out.append({"date": d.isoformat(), "open": round(o, 2), "high": round(h, 2), "low": round(l, 2),
                        "close": round(c, 2), "volume": round(rng.uniform(5e6, 4e7))})
            px = c
        d += timedelta(days=1)
    return out


def dividends() -> list[dict]:
    y = date.today().year
    return [
        {"ex_date": f"{y - 1}-04-28", "pay_date": f"{y - 1}-05-20", "approved": f"{y - 1}-04-10", "rate": 0.85,
         "label": "DIVIDENDO", "related": f"Exercício {y - 2}", "isin": "BRDEMOACNOR0"},
        {"ex_date": f"{y - 1}-11-25", "pay_date": f"{y - 1}-12-18", "approved": f"{y - 1}-11-10", "rate": 0.42,
         "label": "JCP", "related": f"3T{y - 1}", "isin": "BRDEMOACNOR0"},
        {"ex_date": f"{y}-04-27", "pay_date": f"{y}-05-19", "approved": f"{y}-04-09", "rate": 0.91,
         "label": "DIVIDENDO", "related": f"Exercício {y - 1}", "isin": "BRDEMOACNOR0"},
    ]


def statement(stmt: str) -> dict:
    y = date.today().year - 1
    cur, prev = f"ÚLTIMO|{y}-01-01|{y}-12-31", f"PENÚLTIMO|{y - 1}-01-01|{y - 1}-12-31"
    data = {
        "DRE": [("3.01", "Receita de Venda de Bens e/ou Serviços", 1, 125_400, 118_900),
                ("3.02", "Custo dos Bens e/ou Serviços Vendidos", 1, -78_300, -76_100),
                ("3.03", "Resultado Bruto", 1, 47_100, 42_800),
                ("3.04", "Despesas/Receitas Operacionais", 1, -19_800, -18_200),
                ("3.05", "Resultado Antes do Resultado Financeiro e dos Tributos", 1, 27_300, 24_600),
                ("3.06", "Resultado Financeiro", 1, -4_100, -5_300),
                ("3.08", "Imposto de Renda e Contribuição Social sobre o Lucro", 1, -7_200, -6_000),
                ("3.11", "Lucro/Prejuízo Consolidado do Período", 1, 16_000, 13_300)],
        "BPA": [("1", "Ativo Total", 1, 410_000, 392_000),
                ("1.01", "Ativo Circulante", 2, 98_000, 91_500),
                ("1.01.01", "Caixa e Equivalentes de Caixa", 3, 31_000, 27_400),
                ("1.02", "Ativo Não Circulante", 2, 312_000, 300_500)],
        "BPP": [("2", "Passivo Total", 1, 410_000, 392_000),
                ("2.01", "Passivo Circulante", 2, 72_000, 69_000),
                ("2.02", "Passivo Não Circulante", 2, 168_000, 171_000),
                ("2.03", "Patrimônio Líquido Consolidado", 2, 170_000, 152_000)],
        "DFC_MI": [("6.01", "Caixa Líquido Atividades Operacionais", 1, 33_500, 30_100),
                   ("6.02", "Caixa Líquido Atividades de Investimento", 1, -21_000, -19_400),
                   ("6.03", "Caixa Líquido Atividades de Financiamento", 1, -8_900, -9_700)],
    }[stmt]
    rows = [{"code": c, "label": l, "depth": d, "values": {cur: v, prev: p}} for c, l, d, v, p in data]
    if stmt in ("BPA", "BPP"):
        cur, prev = f"ÚLTIMO||{y}-12-31", f"PENÚLTIMO||{y - 1}-12-31"
        rows = [{**r, "values": dict(zip((cur, prev), r["values"].values()))} for r in rows]
    return {"dt_refer": f"{y}-12-31", "versao": 1, "escala": "MIL", "moeda": "REAL", "available_at": f"{y + 1}-03-15",
            "columns": [cur, prev], "rows": rows, "meta": {"source": SOURCE, "fetched_at": None}, "restated": False,
            "fixture": True}


def filings() -> dict:
    y = date.today().year
    items = [
        {"delivered": f"{y}-08-14", "reference": f"{y}-06-30", "category": "Comunicado ao Mercado", "type": "", "kind": "",
         "subject": "Resultado do 2T (fictício)", "version": "1", "link": ""},
        {"delivered": f"{y}-04-27", "reference": f"{y}-04-27", "category": "Aviso aos Acionistas", "type": "", "kind": "",
         "subject": "Pagamento de dividendos (fictício)", "version": "1", "link": ""},
        {"delivered": f"{y}-03-15", "reference": f"{y}-03-15", "category": "Fato Relevante", "type": "", "kind": "",
         "subject": "Aquisição de ativo (fictício)", "version": "1", "link": ""},
    ]
    return {"items": items, "meta": {"source": SOURCE, "fetched_at": None}}


def macro(series_id: str, label: str, unit: str, base: float, vol: float, freq: str = "D") -> dict:
    rng = random.Random(hash(series_id) & 0xFFFF)
    out = []
    v = base
    d = date.today() - timedelta(days=365 * 3)
    step = timedelta(days=1 if freq == "D" else 30)
    while d <= date.today():
        if freq != "D" or is_business_day(d):
            v = v + rng.gauss(0, vol)
            out.append({"date": d.isoformat(), "value": round(v, 4)})
        d += step
    return {"id": series_id, "label": label + " (FIXTURE)", "unit": unit, "freq": freq, "obs": out, "source": SOURCE,
            "ingested_at": None, "stale": False, "error": None, "fixture": True}
