"""Base de mercado a partir do sqlite do PersonalBB: preços ajustados (base atual), proventos, eventos,
ações em circulação point-in-time (FRE), cadastro, CDI, IPCA e Ibovespa."""
import csv, json, sqlite3
from collections import defaultdict
import numpy as np
import pandas as pd

EXTRA_MAP = {"BPAC3": "22616", "CMIN3": "25585", "CSNA3": "4030", "MBRF3": "20788"}
SKIP = {"BOVA11", "SMAL11", "SMLL11", "EWZ", "IFIX", "^BVSP", "ODPV3", "KLBN11", "AXIA7"}  # ETFs/índices, duplicata, unit sem ON/PN
EVENTS = {"DESDOBRAMENTO", "GRUPAMENTO", "BONIFICACAO"}

# Controle estatal point-in-time (manual; o campo da CVM reflete só o estado atual e tem erros).
# (cd_cvm, estatal_ate) — None = estatal no período todo.
STATE = {"1023": None, "1155": None, "1120": None, "1210": None, "2453": None, "19445": None, "18627": None,
         "9512": None, "23159": None, "23795": None,
         "2437": "2022-06-14",   # Eletrobras (AXIA3): privatização
         "14311": "2023-08-10",  # Copel: privatização
         "14443": "2024-07-22",  # Sabesp: privatização
         "24295": "2019-07-23",  # BR Distribuidora/Vibra: venda do controle pela Petrobras
         "26620": "2018-10-19"}  # CESP (hoje Auren/AURE3): privatização

# Check 4: setor CVM (sem o prefixo 'Emp. Adm. Part. - ') cuja atividade tem > 100 anos
NOT_CENTENARY = {"Comunicação e Informática"}


def sector_of(s):
    s = s or ""
    return s.replace("Emp. Adm. Part. - ", "").strip() or "Sem setor"


def load(db, cad_csv):
    c = sqlite3.connect(db)
    sec = {r[0]: r[1] for r in c.execute("select ticker, cd_cvm from security where cd_cvm is not null")}
    sec.update(EXTRA_MAP)
    px = pd.read_sql("select ticker, date, close, volume from price_bar where source='brapi'", c, parse_dates=["date"])
    ibov = px[px.ticker == "^BVSP"].set_index("date").close.sort_index()
    px = px[~px.ticker.isin(SKIP) & px.ticker.isin(sec)]
    close = px.pivot_table(index="date", columns="ticker", values="close").sort_index()
    fvol = (px.assign(fv=px.close * px.volume)).pivot_table(index="date", columns="ticker", values="fv").sort_index()
    divs, events, mcap_now = [], [], {}
    for k, v in c.execute("select k, v from kv where k like 'brapi:%:max:v3'"):
        d = json.loads(v)["data"]
        t = d["ticker"]
        if t not in close.columns:
            continue
        mcap_now[t] = d.get("market_cap")
        for x in d.get("dividends") or []:
            if x.get("ex_date") and x.get("rate"):
                divs.append((t, pd.Timestamp(x["ex_date"]), float(x["rate"]), x.get("label")))
        for e in d.get("share_events") or []:
            if e["label"] in EVENTS and e.get("factor"):
                events.append((t, pd.Timestamp(e["date"]), float(e["factor"])))
    divs = pd.DataFrame(divs, columns=["ticker", "ex", "rate", "label"]).drop_duplicates(["ticker", "ex", "rate", "label"])
    events = pd.DataFrame(events, columns=["ticker", "date", "factor"]).drop_duplicates()
    sh = pd.read_sql("select cd_cvm, doc, dt_refer, dt_receb, qt_total, tes_total from pit_shares", c,
                     parse_dates=["dt_refer", "dt_receb"])
    sh["out"] = sh.qt_total - sh.tes_total.fillna(0)
    sh = sh[(sh.doc == "FRE") & (sh.out > 0)].sort_values("dt_receb")
    macro = pd.read_sql("select series, date, value from macro_obs where series in ('SGS:12','SIDRA:1737')", c,
                        parse_dates=["date"])
    cdi = macro[macro.series == "SGS:12"].set_index("date").value.sort_index() / 100.0     # taxa diária
    ipca = macro[macro.series == "SIDRA:1737"].set_index("date").value.sort_index()         # número-índice
    cad = {}
    for r in csv.DictReader(open(cad_csv, encoding="latin-1"), delimiter=";"):
        cd = str(int(r["CD_CVM"]))
        if cd not in cad or r["SIT"] == "ATIVO":
            cad[cd] = r
    tick_by_cd = defaultdict(list)
    for t in close.columns:
        tick_by_cd[sec[t]].append(t)
    comp = {}
    for cd, ts in tick_by_cd.items():
        r = cad.get(cd, {})
        comp[cd] = dict(tickers=sorted(ts), name=(r.get("DENOM_COMERC") or r.get("DENOM_SOCIAL") or cd).strip(),
                        sector=sector_of(r.get("SETOR_ATIV")), dt_const=r.get("DT_CONST") or None)
    # setor de TODAS as companhias (para o proxy de liderança)
    sector_all = {cd: sector_of(r.get("SETOR_ATIV")) for cd, r in cad.items()}
    return dict(close=close, fvol=fvol, divs=divs, events=events, shares=sh, cdi=cdi, ipca=ipca, ibov=ibov,
                comp=comp, sector_all=sector_all, sec=sec, mcap_now=mcap_now)


def event_factor_after(events_t: pd.DataFrame, d):
    """Produto dos fatores (multiplicadores de quantidade) de eventos com data > d."""
    if events_t is None or events_t.empty:
        return 1.0
    return float(np.prod(events_t.loc[events_t.date > d, "factor"])) if (events_t.date > d).any() else 1.0


def shares_cur_basis(sh_cd: pd.DataFrame, events_t: pd.DataFrame, d):
    """Ações em circulação conhecidas em d (último FRE recebido até d, até 550 dias), na base atual de preço."""
    x = sh_cd[sh_cd.dt_receb <= d]
    if x.empty:
        return None
    r = x.iloc[-1]
    if (d - r.dt_receb).days > 550:
        return None
    return r.out * event_factor_after(events_t, r.dt_refer)
