"""XL: Excel formulas over the worker's own data (BDP / BDH / BDS in the Bloomberg sense), as text Excel can read.

  GET /api/xl/bdp?sec=PETR4&fld=PX_LAST[,COMP_PE]           one value, or one TSV row for several fields
  GET /api/xl/bdh?sec=PETR4&fld=PX_LAST&start=…&end=…&per=D|W|M|Q|Y&fmt=tsv|csv|json
  GET /api/xl/bds?sec=PETR4&fld=DVD_HIST                    bulk table (dividends, index members, Focus, DI1…)
  GET /api/xl/bdp?sec=ECO:BR:IPCA&fld=ECO_SURVEY,ECO_ACTUAL,ECO_SURPRISE   economic release and surprise (xl_econ)
  GET /api/xl/bds?sec=ECO:US&fld=ECO_CALENDAR               economic calendar of a country or region
  GET /api/xl/bdp?sec=SGS:433&fld=NAME,SERIES_FREQ,SERIES_NEXT_RELEASE     series metadata
  GET /api/xl/flds?q=                                       the supported fields
  GET /api/xl/addin.bas                                     excel/PersonalBB.bas (VBA UDFs), port set to this worker

Securities: B3 tickers (PETR4), US and crypto as markets.route reads them (AAPL.US, BTC-USD.CRYPTO; "AAPL US",
"PETR4 BZ Equity" and "BTC-USD" are folded in), brapi indices (^BVSP), macro series ids exactly as /api/series
takes them (SGS:432, FRED:DGS10, IPEA:…, PTAX:USD, ECB:USD, IMF:…, DBN:…, WB:…), Focus expectations (FOCUS:IPCA,
ref=<year>) and economic indicators (ECO:BR:IPCA, ECO:US:CPI; ECO:BR, ECO:GLOBAL… for the calendar tables).
Every value comes from the existing handlers (app.h_prices, app._series, app.h_div, app.h_fin RAT, comps,
totalreturn, focus, members, curves); nothing here calls a provider.

Text output is locale-neutral: dot decimal, no thousands separator, no exponent, ISO dates, "\\n" between rows.
dec=, gives a comma decimal (and ";" as the CSV delimiter) for pt-BR Excel. In text mode a failure is a 200
response whose body is "#N/A <reason>", so the cell says why (WEBSERVICE shows #VALUE! on any non-200); with
fmt=json errors are raised like every other route (400 / 502).
"""

import csv
import functools
import io
import math
import re
import traceback
import unicodedata
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from . import config
from .docviewer import Raw

# Source checkout: repo/excel; installed app: resources/excel (next to resources/sidecar).
ADDIN = next((p for p in (Path(__file__).resolve().parents[3] / "excel" / "PersonalBB.bas",
                          Path(__file__).resolve().parents[2] / "excel" / "PersonalBB.bas") if p.exists()),
             Path(__file__).resolve().parents[3] / "excel" / "PersonalBB.bas")
SERIES_PREFIXES = ("SGS", "FRED", "IPEA", "IMF", "PTAX", "ECB")
YELLOW_KEYS = {"EQUITY", "INDEX", "CURNCY", "COMDTY", "GOVT", "CORP", "MTGE", "MUNI", "PFD", "MMKT"}
PERS = ("D", "W", "M", "Q", "Y")
MAX_YEARS = 40
MAX_FIELDS = 12
NA = "#N/A"


class XLError(LookupError):
    """A short, user-facing reason (shown after #N/A in the cell)."""


# ------------------------------------------------------------------ field catalogue

EQ = ("br", "us", "cr")
PX = ("br", "us", "cr", "idx")
ALLQ = ("br", "us", "cr", "idx", "ser", "foc")
ECOQ = ("eco",)
GLOBAL = ("global",)
KIND_LABEL = {"br": "B3", "us": "EUA", "cr": "Cripto", "idx": "Índices (^)", "ser": "Séries macro", "foc": "Focus",
              "eco": "Indicadores (ECO:)", "global": "—"}
FRACTION = "fração (0.05 = 5%)"

# id, aliases, routes (P=BDP H=BDH S=BDS), applies to, unit, pt, en, FLDS id, extra params
_STATIC = [
    ("PX_LAST", ["LAST", "LAST_PRICE", "PX_CLOSE", "CLOSE", "VALUE"], "PH", ALLQ, "moeda · unidade da série",
     "Último fechamento (série macro: último valor; Focus: mediana)", "Last close (macro series: last value; Focus: median)",
     "PX_LAST", ""),
    ("PX_OPEN", ["OPEN"], "PH", EQ, "moeda", "Abertura", "Open", "PX_OHLC", ""),
    ("PX_HIGH", ["HIGH"], "PH", EQ, "moeda", "Máxima", "High", "PX_OHLC", ""),
    ("PX_LOW", ["LOW"], "PH", EQ, "moeda", "Mínima", "Low", "PX_OHLC", ""),
    ("PX_VOLUME", ["VOLUME", "PX_VOL"], "PH", EQ, "ações / contratos", "Volume (BDH semanal/mensal: soma)",
     "Volume (weekly/monthly BDH: sum)", "PX_VOLUME", ""),
    ("PX_ADJ", ["ADJ_CLOSE", "PX_LAST_ADJ"], "PH", EQ, "moeda",
     "Fechamento ajustado (B3: por proventos; EUA: adjClose da Tiingo; cripto: = fechamento)",
     "Adjusted close (B3: for distributions; US: Tiingo adjClose; crypto: = close)", "PX_ADJ", ""),
    ("PX_DATE", ["LAST_UPDATE_DT", "LAST_DATE", "PX_LAST_DATE", "SERIES_LAST_DT", "LAST_OBS_DT"], "P", ALLQ, "data ISO",
     "Data da última observação", "Date of the last observation", "", ""),
    ("CHG_NET_1D", ["NET_CHANGE"], "P", ALLQ, "moeda · unidade da série", "Variação: último − anterior",
     "Change: last − previous", "", ""),
    ("CHG_PCT_1D", [], "P", PX, "% (pontos: 1.5 = 1,5%)", "Variação % do último sobre o anterior",
     "% change of the last over the previous", "", ""),
    ("HIGH_52WEEK", [], "P", EQ, "moeda", "Máxima de 52 semanas (252 pregões; cripto 365 dias)",
     "52-week high (252 sessions; crypto 365 days)", "", ""),
    ("LOW_52WEEK", [], "P", EQ, "moeda", "Mínima de 52 semanas (252 pregões; cripto 365 dias)",
     "52-week low (252 sessions; crypto 365 days)", "", ""),
    ("NAME", ["SECURITY_NAME", "LONG_COMP_NAME", "SERIES_TITLE", "TITLE"], "P", ALLQ, "texto", "Nome / descrição",
     "Name / description", "", ""),
    ("CRNCY", ["CURRENCY"], "P", EQ, "texto (ISO)", "Moeda", "Currency", "", ""),
    ("UNIT", ["SERIES_UNIT"], "P", ("ser", "foc"), "texto", "Unidade da série", "Series unit", "", ""),
    ("TOT_RETURN", [], "P", PX, FRACTION, "Retorno total no período (proventos reinvestidos)",
     "Total return over the period (distributions reinvested)", "TOT_RETURN", "period"),
    ("PX_RETURN", [], "P", PX, FRACTION, "Retorno de preço no período", "Price return over the period", "PX_RETURN", "period"),
    ("DVD_CONTRIB", [], "P", PX, FRACTION, "Contribuição dos proventos (total − preço)",
     "Distributions contribution (total − price)", "DVD_CONTRIB", "period"),
    ("TOT_RETURN_ANN", [], "P", PX, FRACTION + " ao ano", "Retorno total anualizado (só períodos ≥ 1 ano)",
     "Annualised total return (periods ≥ 1 year only)", "TOT_RETURN", "period"),
    ("VOLATILITY", [], "P", PX, FRACTION, "Volatilidade anualizada no período", "Annualised volatility over the period",
     "VOLATILITY", "period"),
    ("MAX_DRAWDOWN", [], "P", PX, FRACTION, "Queda máxima no período", "Maximum drawdown over the period",
     "MAX_DRAWDOWN", "period"),
    ("DY_12M", [], "P", ("br", "us"), FRACTION, "Dividend yield 12 meses", "12-month dividend yield", "DY_12M", ""),
    ("TOT_RETURN_INDEX", ["TOT_RETURN_INDEX_GROSS_DVDS"], "H", PX, "índice (base 100)",
     "Índice de retorno total, base 100 no primeiro dia da janela", "Total-return index, 100 on the window's first day",
     "TOT_RETURN", ""),
    ("FOCUS_MEAN", [], "PH", ("foc",), "unidade do indicador", "Focus: média das projeções", "Focus: mean forecast", "", "ref base"),
    ("FOCUS_SD", [], "PH", ("foc",), "unidade do indicador", "Focus: desvio-padrão", "Focus: standard deviation", "", "ref base"),
    ("FOCUS_MIN", [], "PH", ("foc",), "unidade do indicador", "Focus: mínimo", "Focus: minimum", "", "ref base"),
    ("FOCUS_MAX", [], "PH", ("foc",), "unidade do indicador", "Focus: máximo", "Focus: maximum", "", "ref base"),
    ("FOCUS_RESP", [], "PH", ("foc",), "contagem", "Focus: número de respondentes", "Focus: number of respondents", "", "ref base"),
    # economics: releases and surprises (sec = ECO:<country>:<indicator>), see xl_econ
    ("ECO_NAME", [], "P", ECOQ, "texto", "Nome do indicador (lang=en: em inglês)", "Indicator name (lang=en: in English)", "", "lang"),
    ("ECO_COUNTRY", [], "P", ECOQ, "texto (ISO-2)", "País do indicador", "Country of the indicator", "", ""),
    ("ECO_RELEASE_DT", ["ECO_RELEASE_DATE", "RELEASE_DT"], "P", ECOQ, "data ISO",
     "Data da última divulgação com valor (asof= limita a data)", "Date of the latest release with a value (asof= caps the date)", "", "asof"),
    ("ECO_RELEASE_TIME", ["RELEASE_TIME"], "P", ECOQ, "data-hora UTC (AAAA-MM-DDTHH:MM:SSZ)",
     "Horário da divulgação em UTC (vazio se a fonte não publica o horário)",
     "Release time in UTC (blank when the source publishes no time)", "", "asof"),
    ("ECO_RELEASE_LOCAL", ["RELEASE_LOCAL"], "P", ECOQ, "data-hora local (AAAA-MM-DD HH:MM)",
     "Horário da divulgação no fuso deste computador", "Release time in this computer's time zone", "", "asof"),
    ("ECO_PERIOD", ["REF_PERIOD", "OBSERVATION_PERIOD"], "P", ECOQ, "texto", "Período de referência da divulgação",
     "Reference period of the release", "", "asof"),
    ("ECO_SURVEY", ["SURVEY", "SURVEY_MEDIAN", "CONSENSUS", "ECO_CONSENSUS"], "PH", ECOQ, "unidade do indicador",
     "Consenso antes da divulgação (Focus → TradingView → ForexFactory)",
     "Consensus before the release (Focus → TradingView → ForexFactory)", "", "asof"),
    ("ECO_SURVEY_SOURCE", [], "P", ECOQ, "texto", "Fonte do consenso", "Source of the consensus", "", "asof"),
    ("ECO_ACTUAL", ["ACTUAL"], "PH", ECOQ, "unidade do indicador", "Valor divulgado (primeira leitura)",
     "Released value (first print)", "", "asof"),
    ("ECO_PRIOR", ["PRIOR", "PREVIOUS"], "PH", ECOQ, "unidade do indicador", "Valor anterior, como o calendário o mostrou na divulgação",
     "Prior value, as the calendar showed it at the release", "", "asof"),
    ("ECO_REVISED", ["REVISED"], "PH", ECOQ, "unidade do indicador",
     "Valor revisado: o anterior mostrado na divulgação seguinte (igual ao divulgado = sem revisão)",
     "Revised value: the prior shown with the next release (equal to the actual = not revised)", "", "asof"),
    ("ECO_SURPRISE", ["SURPRISE"], "PH", ECOQ, "unidade do indicador", "Surpresa: divulgado − consenso",
     "Surprise: actual − consensus", "", "asof"),
    ("ECO_SURPRISE_Z", ["SURPRISE_Z", "STD_SURPRISE"], "PH", ECOQ, "desvios-padrão",
     "Surpresa padronizada: surpresa ÷ desvio-padrão das surpresas anteriores do indicador (≥ 8)",
     "Standardised surprise: surprise ÷ standard deviation of the indicator's earlier surprises (≥ 8)", "", "asof"),
    ("ECO_RELEVANCE", ["RELEVANCE", "IMPORTANCE"], "P", ECOQ, "1 a 4", "Relevância (4 = alta)", "Relevance (4 = high)", "", ""),
    ("ECO_UNIT", [], "P", ECOQ, "texto", "Unidade do indicador", "Unit of the indicator", "", ""),
    ("ECO_NEXT_DT", ["ECO_NEXT_DATE", "NEXT_DT"], "P", ECOQ, "data ISO", "Data da próxima divulgação agendada",
     "Date of the next scheduled release", "", ""),
    ("ECO_NEXT_TIME", ["NEXT_TIME"], "P", ECOQ, "data-hora UTC (AAAA-MM-DDTHH:MM:SSZ)", "Horário UTC da próxima divulgação",
     "UTC time of the next release", "", ""),
    ("ECO_NEXT_LOCAL", ["NEXT_LOCAL"], "P", ECOQ, "data-hora local (AAAA-MM-DD HH:MM)",
     "Horário da próxima divulgação no fuso deste computador", "Time of the next release in this computer's time zone", "", ""),
    ("ECO_NEXT_PERIOD", [], "P", ECOQ, "texto", "Período de referência da próxima divulgação",
     "Reference period of the next release", "", ""),
    ("ECO_NEXT_SURVEY", ["NEXT_SURVEY"], "P", ECOQ, "unidade do indicador", "Consenso atual da próxima divulgação",
     "Current consensus for the next release", "", ""),
    # series metadata (sec = SGS:433, FRED:CPIAUCSL, IPEA:…, IMF:…, DBN:…); title = NAME, unit = UNIT, last date = PX_DATE
    ("SERIES_SOURCE", ["SOURCE"], "P", ("ser",), "texto", "Fonte da série", "Source of the series", "", ""),
    ("SERIES_FREQ", ["SERIES_FREQUENCY", "FREQ", "FREQUENCY"], "P", ("ser",), "D W M Q S A",
     "Periodicidade (da fonte; sem ela, inferida do intervalo entre as observações)",
     "Frequency (from the source; without it, inferred from the gap between observations)", "", ""),
    ("SERIES_SA", ["SEASONAL_ADJ", "SEASONAL_ADJUSTMENT"], "P", ("ser",), "SA · NSA · SAAR",
     "Ajuste sazonal: FRED (com a chave gratuita) ou o que o nome da série diz; vazio se a fonte não informa",
     "Seasonal adjustment: FRED (with the free key) or what the series name says; blank when the source does not say", "", ""),
    ("SERIES_LAST_UPDATE", ["LAST_UPDATE"], "P", ("ser",), "data ISO",
     "Última atualização informada pela fonte (FRED com chave, Ipeadata, DBnomics); vazio nas demais",
     "Last update stated by the source (FRED with the key, Ipeadata, DBnomics); blank for the others", "", ""),
    ("SERIES_FETCHED_AT", [], "P", ("ser",), "data-hora UTC", "Quando o worker leu a série na fonte",
     "When the worker read the series from the source", "", ""),
    ("SERIES_NEXT_RELEASE", ["NEXT_RELEASE", "NEXT_RELEASE_DT"], "P", ("ser",), "data ISO",
     "Próxima divulgação: séries ligadas a um evento do CAL (IPCA, payroll…) e qualquer série FRED com a chave gratuita",
     "Next release: series tied to a CAL event (IPCA, payrolls…) and any FRED series with the free key", "", ""),
    # bulk (BDS)
    ("DVD_HIST", ["DVD_HIST_ALL"], "S", ("br", "us"), "tabela",
     "Proventos em dinheiro: data-com, data ex, pagamento, aprovação, valor, tipo (mais recente primeiro)",
     "Cash distributions: cum date, ex date, payment, approval, amount, type (newest first)", "DVD_CASH", "start end"),
    ("INDX_MEMBERS", ["INDX_MWEIGHT", "INDX_MEMBERS_WEIGHTS"], "S", GLOBAL, "tabela",
     "Membros e pesos de um índice B3 (sec = IBOV, IBXX, SMLL, IDIV…)", "Members and weights of a B3 index (sec = IBOV, IBXX, SMLL, IDIV…)",
     "IDX_WEIGHT", ""),
    ("FOCUS_TABLE", ["FOCUS"], "S", GLOBAL, "tabela", "Relatório Focus: mediana por indicador e ano (agora, 1 e 4 semanas antes)",
     "Focus report: median per indicator and year (now, 1 and 4 weeks earlier)", "", ""),
    ("FOCUS_COPOM", ["SELIC_PATH"], "S", GLOBAL, "tabela", "Focus: Selic esperada por reunião do Copom",
     "Focus: expected Selic per Copom meeting", "", "base"),
    ("DI1_CURVE", ["DI_CURVE", "CURVE_DI1"], "S", GLOBAL, "tabela", "Curva DI1 (B3): taxa de ajuste % a.a., Δ bp, termo",
     "DI1 curve (B3): settlement rate % p.a., Δ bp, forward", "", ""),
    ("TD_CURVE", ["TESOURO_CURVE"], "S", GLOBAL, "tabela", "Tesouro Direto: taxas de compra, DI interpolado, inflação implícita",
     "Tesouro Direto: buy rates, interpolated DI, breakeven inflation", "", ""),
    ("RAT_TABLE", ["FIN_RATIOS"], "S", ("br", "us"), "tabela", "Índices FIN RAT por período (colunas = fim do período)",
     "FIN RAT ratios per period (columns = period end)", "FIN_STMT", "doc"),
    ("ECO_RELEASES", ["ECO_HISTORY"], "S", GLOBAL, "tabela",
     "Divulgações de um indicador (sec = ECO:BR:IPCA): data, horário, período, consenso, divulgado, anterior, revisado, surpresa, z",
     "Releases of an indicator (sec = ECO:BR:IPCA): date, time, period, consensus, actual, prior, revised, surprise, z",
     "", "start end lang"),
    ("ECO_CALENDAR", ["ECO_CAL"], "S", GLOBAL, "tabela",
     "Calendário econômico de um país ou região (sec = ECO:BR, ECO:US, ECO:ALL, ECO:GLOBAL, ECO:EU, ECO:JP): −3 a +21 dias",
     "Economic calendar of a country or region (sec = ECO:BR, ECO:US, ECO:ALL, ECO:GLOBAL, ECO:EU, ECO:JP): −3 to +21 days",
     "", "start end relevance all lang"),
    ("ECO_INDICATORS", ["ECO_LIST"], "S", GLOBAL, "tabela",
     "Indicadores de um país ou região (sec = ECO:BR…): id, país, nome, relevância, série, divulgações gravadas",
     "Indicators of a country or region (sec = ECO:BR…): id, country, name, relevance, series, recorded releases",
     "", "relevance"),
]
# Bloomberg mnemonics that mean the same thing (same unit) as one of ours.
_ALIASES_EXTRA = {"PE_RATIO": "COMP_PE", "PX_TO_BOOK_RATIO": "COMP_PVP", "CUR_MKT_CAP": "COMP_MARKET_CAP", "CURR_ENTP_VAL": "COMP_EV"}
_COMP_UNIT = {"multiple": "×", "pct": FRACTION, "money": "moeda", "price": "moeda", "count": "contagem", "text": "texto"}
_RAT_UNIT = {"pct": FRACTION, "money": "moeda (unidades, não milhares)", "x": "×"}
_TR_KEY = {"TOT_RETURN": "tr", "PX_RETURN": "pr", "DVD_CONTRIB": "div_contrib", "TOT_RETURN_ANN": "tr_ann",
           "VOLATILITY": "vol", "MAX_DRAWDOWN": "max_drawdown", "DY_12M": "dy_12m"}
_FOCUS_KEY = {"PX_LAST": "median", "FOCUS_MEAN": "mean", "FOCUS_SD": "sd", "FOCUS_MIN": "min", "FOCUS_MAX": "max",
              "FOCUS_RESP": "resp"}
_BAR_KEY = {"PX_LAST": "close", "PX_OPEN": "open", "PX_HIGH": "high", "PX_LOW": "low", "PX_VOLUME": "volume", "PX_ADJ": "adj_close"}
_AGG = {"PX_OPEN": "first", "PX_HIGH": "max", "PX_LOW": "min", "PX_VOLUME": "sum"}  # BDH W/M/Q/Y; others: last

UNSUPPORTED = [
    ["Overrides do Bloomberg além de period/ref/base/doc; campos fora desta lista", "Bloomberg overrides beyond period/ref/base/doc; fields not in this list"],
    ["Tempo real / RTD: os valores são o último dado do worker (cotações com atraso da fonte); recalcule para atualizar",
     "Real time / RTD: values are the worker's latest data (source-delayed quotes); recalculate to refresh"],
    ["Contratos futuros, opções e debêntures como sec (use FUT/OPT/DEB no terminal)", "Futures contracts, options and debentures as sec (use FUT/OPT/DEB in the terminal)"],
    ["COMP_* só para ações B3 com brapi Pro; RAT_* para B3 (CVM) e EUA (SEC); sem token brapi a B3 tem ~3 meses de histórico",
     "COMP_* only for B3 stocks with brapi Pro; RAT_* for B3 (CVM) and US (SEC); without a brapi token B3 has ~3 months of history"],
    ["WEBSERVICE: resposta até 32 767 caracteres e só Excel para Windows; tabelas longas → PBDH ou Power Query",
     "WEBSERVICE: responses up to 32,767 characters and Windows Excel only; long tables → PBDH or Power Query"],
]


def _fold(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c)).casefold()


def _fd(fid, aliases, routes, kinds, unit, pt, en, flds="", params="", group=""):
    return {"id": fid, "aliases": list(aliases), "bdp": "P" in routes, "bdh": "H" in routes, "bds": "S" in routes,
            "kinds": list(kinds), "markets": " · ".join(KIND_LABEL[k] for k in kinds), "unit": unit, "name": pt,
            "name_en": en, "flds": flds, "params": params.split(), "group": group}


def _group(fid: str, routes: str) -> str:
    if "S" in routes and "P" not in routes and "H" not in routes:
        return "BDS"
    if fid.startswith("FOCUS_"):
        return "Focus"
    if fid.startswith("ECO_"):
        return "Economia (ECO)"
    if fid.startswith("SERIES_"):
        return "Séries"
    if fid in _TR_KEY or fid == "TOT_RETURN_INDEX":
        return "Retorno"
    return "Preço"


def catalogue() -> list[dict]:
    from . import comps, ratios, xl_econ_datasets
    out = [_fd(*row, group=_group(row[0], row[2])) for row in _STATIC]
    for fid, item in xl_econ_datasets.datasets().items():
        params = " ".join(item["source"]["point"].get("query", {}))
        views = " | ".join(item["excel"])
        pt, en = item["title"]
        out.append({**_fd(fid, [], "S", GLOBAL, "tabela", f"{pt} (view: {views})", f"{en} (view: {views})",
                          params=f"{params} view", group="Economia (ECO)"), "views": list(item["excel"])})
    for key, pt, en, kind in comps.METRICS:
        fid = f"COMP_{key.upper()}"
        third = " (terceiros)" if key in comps.THIRD_PARTY and "terceiros" not in pt else ""
        out.append(_fd(fid, [a for a, t in _ALIASES_EXTRA.items() if t == fid], "P", ("br",), _COMP_UNIT.get(kind, kind),
                       f"{pt}{third} — brapi Pro, como em COMP", f"{en} — brapi Pro, as in COMP", fid, "", "Múltiplos (COMP)"))
    for code, pt, en, unit in ratios.ROWS:
        fid = f"RAT_{code.upper()}"
        out.append(_fd(fid, [], "P", ("br", "us"), _RAT_UNIT.get(unit, unit), f"{pt} — FIN RAT, período mais recente com valor",
                       f"{en} — FIN RAT, latest period with a value", fid, "doc", "Índices (FIN RAT)"))
    return out


def _index() -> tuple[dict, dict]:
    cat = catalogue()
    by_id = {f["id"]: f for f in cat}
    alias = {a: f["id"] for f in cat for a in f["aliases"]}
    return by_id, alias


def resolve_field(raw: str, by_id: dict, alias: dict) -> dict:
    f = re.sub(r"\s+", "_", (raw or "").strip().upper())
    if not f:
        raise XLError("informe fld / provide fld")
    fid = f if f in by_id else alias.get(f)
    if not fid:
        raise XLError(f"campo desconhecido: {f} (veja /api/xl/flds) / unknown field: {f} (see /api/xl/flds)")
    return by_id[fid]


def parse_fields(raw: str, route: str) -> list[dict]:
    by_id, alias = _index()
    names = [x for x in re.split(r"[,;]", raw or "") if x.strip()]
    if not names:
        raise XLError("informe fld / provide fld")
    if len(names) > MAX_FIELDS:
        raise XLError(f"no máximo {MAX_FIELDS} campos por fórmula / at most {MAX_FIELDS} fields per formula")
    out = []
    for n in names:
        f = resolve_field(n, by_id, alias)
        if not f[route]:
            where = [r.upper() for r in ("bdp", "bdh", "bds") if f[r]]
            raise XLError(f"{f['id']} não vale em {route.upper()} (use {'/'.join(where)}) / {f['id']} does not apply in {route.upper()} (use {'/'.join(where)})")
        out.append(f)
    return out


# ------------------------------------------------------------------ securities, dates, numbers

def norm_sec(raw: str) -> str:
    """PETR4 · AAPL.US · "AAPL US" · "PETR4 BZ Equity" · BTC-USD(.CRYPTO) · ^BVSP · SGS:432 · FOCUS:IPCA · ECO:BR:IPCA."""
    toks = " ".join((raw or "").split()).upper().split(" ") if (raw or "").strip() else []
    if len(toks) == 1 and ":" in toks[0] and _prefixed(toks[0].split(":", 1)[0]):
        # series ids keep the provider's own characters (DBN:IMF/WEO:2024-04/BRA.NGDP_RPCH, ECO:US:TV:<title>)
        if not re.fullmatch(r"[A-Z0-9]{2,8}:[A-Z0-9^][A-Z0-9.\-:_^/@+=]{0,120}", toks[0]):
            raise XLError(f"sec inválido: {raw} / invalid sec: {raw}")
        return toks[0]
    if toks and toks[-1] in YELLOW_KEYS:
        toks = toks[:-1]
    if not toks:
        raise XLError("informe sec / provide sec")
    if len(toks) == 2:
        t, m = toks
        if m == "US":
            return f"{t}.US"
        if m in ("BZ", "BS", "BR"):
            return t
        if m in ("CRYPTO", "CR"):
            return f"{t if '-' in t else t + '-USD'}.CRYPTO"
    if len(toks) != 1 or not re.fullmatch(r"[A-Z0-9^][A-Z0-9.\-:_^]{0,40}", toks[0]):
        raise XLError(f"sec inválido: {raw} / invalid sec: {raw}")
    s = toks[0]
    if re.fullmatch(r"[A-Z0-9]{2,6}-[A-Z]{3,4}", s):
        return f"{s}.CRYPTO"
    return s


def _prefixed(prefix: str) -> str | None:
    """Kind of an id with this prefix: Focus, an economic indicator or a series of /api/series."""
    if prefix in ("FOCUS", "ECO"):
        return "foc" if prefix == "FOCUS" else "eco"
    if prefix in SERIES_PREFIXES:
        return "ser"
    from . import globalseries  # WB:, DBN:, ESTAT:, OECD:, BIS:, BLS:… (ecst.series)
    return "ser" if globalseries.has(prefix) else None


def classify(sec: str) -> str:
    if ":" in sec:
        prefix = sec.split(":", 1)[0]
        kind = _prefixed(prefix)
        if kind:
            return kind
        raise XLError(f"prefixo desconhecido: {prefix}: (use {', '.join(SERIES_PREFIXES)}, FOCUS ou ECO) / unknown prefix: {prefix}: (use {', '.join(SERIES_PREFIXES)}, FOCUS or ECO)")
    if sec.startswith("^"):
        return "idx"
    from . import markets
    r = markets.route(sec)
    if r is None:
        return "br"
    if markets.is_macro(r):  # CDI.IDX, BRENT.CMD, USDBRL.FX…: price series only (stats_api.closes serves them)
        return "idx"
    return "us" if r.market == "US" else "cr"


def _add_months(d: date, n: int) -> date:
    y, m = divmod(d.month - 1 + n, 12)
    y, m = d.year + y, m + 1
    last = (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)).day
    return date(y, m, min(d.day, last))


def parse_date(raw, today: date | None = None) -> date | None:
    """ISO, YYYYMMDD, an Excel serial (45292), TODAY, or relative to today: -10D -2W -6M -1Y, +30D (also YTD)."""
    today = today or date.today()
    s = str(raw or "").strip().upper()
    if not s:
        return None
    if s in ("TODAY", "HOJE", "0"):
        return today
    if s == "YTD":
        return date(today.year - 1, 12, 31)
    if m := re.fullmatch(r"([+-])(\d{1,4})([DWMY])", s):
        n, u = int(m.group(2)) * (1 if m.group(1) == "+" else -1), m.group(3)
        if u == "D":
            return today + timedelta(days=n)
        if u == "W":
            return today + timedelta(weeks=n)
        return _add_months(today, n * (12 if u == "Y" else 1))
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
            return date.fromisoformat(s)
        if re.fullmatch(r"\d{8}", s):
            return date(int(s[:4]), int(s[4:6]), int(s[6:]))
        if re.fullmatch(r"\d{4,5}(\.0+)?", s) and 1 <= float(s) < 2958466:
            return date(1899, 12, 30) + timedelta(days=int(float(s)))  # Excel 1900 date system
    except ValueError:
        pass
    raise XLError(f"data inválida: {raw} (use AAAA-MM-DD, AAAAMMDD, -1Y, -6M, -30D) / invalid date: {raw} (use YYYY-MM-DD, YYYYMMDD, -1Y, -6M, -30D)")


def fmt_num(x, dec: str = ".") -> str:
    """Locale-neutral number: dot decimal (comma with dec=,), no thousands separator, no exponent, ≤ 10 decimals."""
    if isinstance(x, bool):
        s = "1" if x else "0"
    elif isinstance(x, int):
        s = str(x)
    else:
        x = float(x)
        if not math.isfinite(x):
            return ""
        r = round(x, 10) or 0.0  # no "-0"
        s = format(Decimal(repr(r)), "f")
        if "." in s:
            s = s.rstrip("0").rstrip(".")
        if s in ("-0", ""):
            s = "0"
    return s.replace(".", ",") if dec == "," else s


def _cell(v, dec: str, none: str = "") -> str:
    if v is None:
        return none
    if isinstance(v, (int, float)):
        return fmt_num(v, dec)
    return re.sub(r"[\t\r\n]+", " ", str(v))


# ------------------------------------------------------------------ data access (existing handlers only)

class Sec:
    """One security for one request; each data source is loaded at most once."""

    def __init__(self, sec: str, q: dict):
        self.id, self.q, self.kind = sec, q, classify(sec)
        self._memo: dict = {}

    def _once(self, key, fn):
        if key not in self._memo:
            self._memo[key] = fn()
        return self._memo[key]

    def check(self, f: dict):
        if "global" not in f["kinds"] and self.kind not in f["kinds"]:
            raise XLError(f"{f['id']} não se aplica a {KIND_LABEL[self.kind]} ({self.id}); vale para {f['markets']} / {f['id']} does not apply to {KIND_LABEL[self.kind]} ({self.id}); applies to {f['markets']}")

    # -- prices (B3 / US / crypto) through app.h_prices, which routes US and crypto via markets.prices
    def prices(self) -> dict:
        def load():
            from . import app
            p = app.h_prices({}, self.id)
            bars = [b for b in p.get("bars") or [] if b.get("close") is not None]
            if not bars:
                why = "; ".join(p.get("errors") or [])
                raise XLError(f"sem preços para {self.id}: {why or 'nenhuma barra'} / no prices for {self.id}: {why or 'no bars'}")
            return {**p, "bars": bars}
        return self._once("prices", load)

    def index_closes(self) -> list[tuple[str, float]]:
        def load():
            from . import stats_api
            c, src = stats_api.closes(self.id)
            pts = sorted((d, v) for d, v in c.items() if v is not None)
            if not pts:
                raise XLError(f"sem histórico para {self.id} / no history for {self.id}")
            return pts
        return self._once("idx", load)

    def series(self, years: int = 5) -> dict:
        def load():
            from . import app
            return app._series(self.id, max(1, min(MAX_YEARS, years)))
        return self._once(("ser", years), load)

    def eco(self, future: bool = False) -> list[dict]:
        """Releases of the indicator (xl_econ.releases); future=True also asks CAL for the next scheduled one."""
        from . import xl_econ
        cc, ind = xl_econ.parse(self.id)
        if not ind:
            raise XLError(f"{self.id} é um país ou região: use BDS ECO_CALENDAR ou ECO_INDICATORS; os campos ECO_* pedem um indicador (ECO:BR:IPCA)"
                          f" / {self.id} is a country or region: use BDS ECO_CALENDAR or ECO_INDICATORS; ECO_* fields take an indicator (ECO:BR:IPCA)")
        if ("eco", True) in self._memo:
            return self._memo[("eco", True)]
        return self._once(("eco", future), lambda: xl_econ.releases(ind, cc, future))

    def focus(self) -> dict:
        def load():
            from . import focus
            key = self.id.split(":", 1)[1]
            q = {"ref": self.q.get("ref") or str(date.today().year), "base": self.q.get("base") or "0"}
            h = focus.h_history(q, key)
            return {**h, "obs": sorted(h["obs"], key=lambda o: o["date"])}
        return self._once("foc", load)

    def tr(self) -> dict:
        def load():
            from . import totalreturn
            period = (self.q.get("period") or "1Y").upper()
            if period not in totalreturn.PERIODS:
                raise XLError(f"period ∈ {' '.join(totalreturn.PERIODS)}")
            return totalreturn.analyse(totalreturn.record(self.id), period, date.today())
        return self._once("tr", load)

    def comp(self) -> dict:
        if self.kind != "br":
            raise XLError("COMP_* só para ações B3 (brapi Pro); para EUA use RAT_* / COMP_* only for B3 stocks (brapi Pro); for US use RAT_*")

        def load():
            from . import comps
            return comps.metrics(comps.h_pro({}, self.id))
        return self._once("comp", load)

    def ratios(self) -> dict:
        def load():
            from . import app
            doc = (self.q.get("doc") or "DFP").upper()
            if doc not in ("DFP", "ITR"):
                raise XLError("doc ∈ DFP (anual) ITR (trimestral) / doc ∈ DFP (annual) ITR (quarterly)")
            r = app.h_fin({"stmt": "RAT", "doc": doc}, self.id)
            scale = 1e6 if self.kind == "us" else (1000.0 if r.get("escala") == "MIL" else 1.0)
            return {**r, "money_scale": scale}
        return self._once("rat", load)

    # -- one observation series per kind for PX_LAST-style fields: [(date, value)]
    def last_obs(self) -> list[tuple[str, float]]:
        today = date.today().isoformat()
        if self.kind in EQ:
            return [(b["date"], b["close"]) for b in self.prices()["bars"]]
        if self.kind == "idx":
            return self.index_closes()
        if self.kind == "ser":
            obs = [(o["date"], o["value"]) for o in self.series()["obs"] if o.get("value") is not None and o["date"] <= today]
            if not obs:
                raise XLError(f"série {self.id} sem observações / series {self.id} has no observations")
            return obs
        obs = [(o["date"], o["median"]) for o in self.focus()["obs"] if o.get("median") is not None]
        if not obs:
            raise XLError(f"Focus {self.id} sem observações / Focus {self.id} has no observations")
        return obs

    def point(self, fid: str):
        k = self.kind
        if k == "eco":
            from . import xl_econ
            return xl_econ.point(self.eco(fid.startswith("ECO_NEXT_")), fid, self.q)
        if fid.startswith("SERIES_"):
            from . import xl_econ
            return xl_econ.series_point(self, fid)
        if fid.startswith("COMP_"):
            return self.comp().get(fid[5:].lower())
        if fid.startswith("RAT_"):
            r = self.ratios()
            row = next((x for x in r.get("rows") or [] if x["code"] == fid[4:].lower()), None)
            if not row:
                return None
            for c in r.get("columns") or []:  # newest first
                v = row["values"].get(c)
                if v is not None:
                    return v * r["money_scale"] if row.get("unit") == "money" else v
            return None
        if fid in _TR_KEY:
            return self.tr()["metrics"].get(_TR_KEY[fid])
        if k == "foc" and fid in _FOCUS_KEY:
            return self.focus()["obs"][-1].get(_FOCUS_KEY[fid]) if self.focus()["obs"] else None
        if fid in ("PX_LAST", "PX_DATE", "CHG_NET_1D", "CHG_PCT_1D"):
            obs = self.last_obs()
            (d, v), prev = obs[-1], (obs[-2][1] if len(obs) > 1 else None)
            if fid == "PX_LAST":
                return v
            if fid == "PX_DATE":
                return d
            if prev is None:
                return None
            return v - prev if fid == "CHG_NET_1D" else ((v / prev - 1) * 100 if prev else None)
        if fid == "NAME":
            if k in EQ:
                return (self.prices().get("security") or {}).get("name")
            if k == "idx":
                from . import macroseries, markets, stats_api
                r = markets.route(self.id)
                return macroseries.SPECS.get(r.id, {}).get("name") if markets.is_macro(r) else stats_api.label(self.id)
            if k == "ser":
                return self.series().get("label")
            f = self.focus()
            return f"{(f.get('label') or [self.id])[0]} — {f.get('ref')}"
        if fid == "UNIT":
            return (self.series() if k == "ser" else self.focus()).get("unit")
        if fid == "CRNCY":
            return (self.prices().get("security") or {}).get("currency")
        bars = self.prices()["bars"]
        if fid in _BAR_KEY:
            return bars[-1].get(_BAR_KEY[fid])
        if fid in ("HIGH_52WEEK", "LOW_52WEEK"):
            span = bars[-(365 if k == "cr" else 252):]
            if fid == "HIGH_52WEEK":
                return max((b.get("high") if b.get("high") is not None else b["close"]) for b in span)
            return min((b.get("low") if b.get("low") is not None else b["close"]) for b in span)
        raise XLError(f"{fid} não disponível para {self.id} / {fid} not available for {self.id}")

    def history(self, fid: str, start: date) -> dict[str, float]:
        """{date: value} for a BDH field (unfiltered; the caller cuts the window)."""
        k = self.kind
        if k == "eco":
            from . import xl_econ
            return xl_econ.history(self.eco(), fid, self.q)
        if fid == "TOT_RETURN_INDEX":
            from . import totalreturn
            rec = totalreturn.record(self.id)
            _, tr = totalreturn.chain(rec["closes"], rec["divs"], rec["splits"])
            return dict(zip(rec["dates"], tr))
        if k in EQ:
            key = _BAR_KEY[fid]
            return {b["date"]: b.get(key) for b in self.prices()["bars"]}
        if k == "idx":
            return dict(self.index_closes())
        if k == "ser":
            years = math.ceil((date.today() - start).days / 365.25) + 1
            return {o["date"]: o["value"] for o in self.series(years)["obs"]}
        return {o["date"]: o.get(_FOCUS_KEY[fid]) for o in self.focus()["obs"]}


# ------------------------------------------------------------------ resampling

def _period_key(d: str, per: str):
    if per == "D":
        return d
    y, m = int(d[:4]), int(d[5:7])
    if per == "W":
        return tuple(date.fromisoformat(d).isocalendar()[:2])
    if per == "M":
        return y, m
    if per == "Q":
        return y, (m - 1) // 3
    return y


def resample(rows: list[list], fields: list[str], per: str) -> list[list]:
    """rows = [[date, v1, v2…]] ascending. One row per period, dated by its last observation:
    open = first, high = max, low = min, volume = sum, everything else = last."""
    if per == "D":
        return rows
    out, group, key = [], [], None

    def flush():
        if not group:
            return
        row = [group[-1][0]]
        for i, f in enumerate(fields, 1):
            vals = [r[i] for r in group if r[i] is not None]
            agg = _AGG.get(f, "last")
            row.append(None if not vals else vals[0] if agg == "first" else max(vals) if agg == "max"
                       else min(vals) if agg == "min" else sum(vals) if agg == "sum" else vals[-1])
        out.append(row)

    for r in rows:
        k = _period_key(r[0], per)
        if k != key:
            flush()
            group, key = [], k
        group.append(r)
    flush()
    return out


# ------------------------------------------------------------------ output

def _fmt(q) -> str:
    f = (q.get("fmt") or "tsv").lower()
    f = {"text": "tsv", "txt": "tsv", "tab": "tsv"}.get(f, f)
    if f not in ("tsv", "csv", "json"):
        raise XLError("fmt ∈ tsv csv json")
    return f


def _dec(q) -> str:
    d = q.get("dec") or "."
    if d not in (".", ","):
        raise XLError("dec ∈ . ,")
    return d


def _flag(q, key: str, default: bool) -> bool:
    v = (q.get(key) or "").strip().lower()
    return default if not v else v in ("1", "true", "yes", "sim", "y", "s")


def text(body: str, ctype: str = "text/plain") -> Raw:
    return Raw(body.encode("utf-8"), f"{ctype}; charset=utf-8", {"Cache-Control": "no-store"})


def na(e) -> Raw:
    msg = str(e) if not isinstance(e, KeyError) else f"campo ausente: {e}"
    msg = msg.split(" / ", 1)[0]  # "pt / en" messages: a spreadsheet cell keeps the Portuguese half
    msg = re.sub(r"\s+", " ", msg or type(e).__name__).strip()
    return text(f"{NA} {msg[:240]}")


def table_out(columns: list[str], rows: list[list], q: dict, meta: dict, hdr_default: bool = True):
    fmt = _fmt(q)
    if fmt == "json":
        return {"columns": columns, "rows": rows, "count": len(rows), **meta}
    dec = _dec(q)
    lines = ([columns] if _flag(q, "hdr", hdr_default) else []) + [[_cell(v, dec) for v in r] for r in rows]
    if fmt == "csv":
        buf = io.StringIO()
        csv.writer(buf, delimiter=";" if dec == "," else ",", lineterminator="\n").writerows(lines)
        return text(buf.getvalue().rstrip("\n"), "text/csv")
    return text("\n".join("\t".join(r) for r in lines))


def guarded(fn):
    """Text mode: any failure becomes a 200 "#N/A <reason>" body; fmt=json keeps the normal error path."""
    @functools.wraps(fn)
    def handler(q, *args):
        if (q.get("fmt") or "").lower() == "json":
            return fn(q, *args)
        try:
            return fn(q, *args)
        except (LookupError, ValueError) as e:
            return na(e)
        except Exception as e:  # SourceError and anything unexpected
            from .net import SourceError
            if not isinstance(e, SourceError):
                traceback.print_exc()
            return na(e)
    return handler


# ------------------------------------------------------------------ handlers

def _window(q) -> tuple[date, date]:
    today = date.today()
    start = parse_date(q.get("start"), today) or _add_months(today, -12)
    end = parse_date(q.get("end"), today) or today
    if start > end:
        raise XLError(f"start {start} depois de end {end} / start {start} after end {end}")
    return start, end


@guarded
def h_bdp(q):
    """One value per field for one security; several fields (fld=PX_LAST,COMP_PE) give one TSV row, and a field
    that fails (unknown, not applicable, no data at the source) fills only its own cell with #N/A."""
    names = [x.strip() for x in re.split(r"[,;]", q.get("fld") or "") if x.strip()]
    if len(names) <= 1:
        parse_fields(q.get("fld"), "bdp")  # one field: its error is the whole answer
    elif len(names) > MAX_FIELDS:
        raise XLError(f"no máximo {MAX_FIELDS} campos por fórmula / at most {MAX_FIELDS} fields per formula")
    sec = Sec(norm_sec(q.get("sec")), q)
    by_id, alias = _index()
    cols, values, errors = [], {}, {}
    for n in names:
        key = re.sub(r"\s+", "_", n.upper())
        try:
            f = resolve_field(n, by_id, alias)
            key = f["id"]
            if not f["bdp"]:
                raise XLError(f"{f['id']} não vale em BDP (use {'/'.join(r.upper() for r in ('bdh', 'bds') if f[r])}) / {f['id']} does not apply in BDP (use {'/'.join(r.upper() for r in ('bdh', 'bds') if f[r])})")
            sec.check(f)
            values[key] = sec.point(key)
        except Exception as e:
            if len(names) == 1:
                raise
            if not isinstance(e, (LookupError, ValueError)) and type(e).__name__ != "SourceError":
                traceback.print_exc()
            values[key] = None
            errors[key] = re.sub(r"\s+", " ", str(e)).strip()[:240]
        cols.append(key)
    if _fmt(q) == "json":
        return {"sec": sec.id, "kind": sec.kind, "fields": cols, "values": values, "errors": errors,
                "params": {k: q[k] for k in ("period", "ref", "base", "doc", "asof", "lang") if q.get(k)}}
    dec = _dec(q)
    cells = [f"{NA} {errors[c].split(' / ', 1)[0]}" if c in errors else _cell(values[c], dec, f"{NA} sem dado") for c in cols]
    lines = ([cols] if _flag(q, "hdr", False) else []) + [cells]
    if _fmt(q) == "csv":
        buf = io.StringIO()
        csv.writer(buf, delimiter=";" if dec == "," else ",", lineterminator="\n").writerows(lines)
        return text(buf.getvalue().rstrip("\n"), "text/csv")
    return text("\n".join("\t".join(r) for r in lines))


@guarded
def h_bdh(q):
    """History with a date column: start/end (ISO, AAAAMMDD, Excel serial, -1Y), per=D|W|M|Q|Y, points=N (last N)."""
    fields = parse_fields(q.get("fld"), "bdh")
    sec = Sec(norm_sec(q.get("sec")), q)
    for f in fields:
        sec.check(f)
    start, end = _window(q)
    per = (q.get("per") or "D").upper()[:1]
    if per not in PERS:
        raise XLError("per ∈ D W M Q Y")
    s, e = start.isoformat(), end.isoformat()
    cols = []
    for f in fields:
        h = {d: v for d, v in sec.history(f["id"], start).items() if s <= d <= e}
        if f["id"] == "TOT_RETURN_INDEX":
            base = next((h[d] for d in sorted(h) if h[d]), None)
            h = {d: (v / base * 100 if v is not None and base else None) for d, v in h.items()}
        cols.append(h)
    dates = sorted({d for h in cols for d, v in h.items() if v is not None})
    rows = resample([[d, *(h.get(d) for h in cols)] for d in dates], [f["id"] for f in fields], per)
    pts = q.get("points")
    if pts:
        if not str(pts).isdigit() or int(pts) < 1:
            raise XLError("points = inteiro ≥ 1 / points = integer ≥ 1")
        rows = rows[-int(pts):]
    if not rows and _fmt(q) != "json":
        raise XLError(f"sem dados de {sec.id} entre {s} e {e} / no data for {sec.id} between {s} and {e}")
    meta = {"sec": sec.id, "kind": sec.kind, "fields": [f["id"] for f in fields], "start": s, "end": e, "per": per}
    return table_out(["date", *(f["id"] for f in fields)], rows, q, meta)


def _bds_dvd(sec: Sec, q) -> tuple[list, list, dict]:
    from . import app
    from .calendar_br import add_business_days
    d = app.h_div({}, sec.id)
    s = parse_date(q.get("start")) if q.get("start") else None
    e = parse_date(q.get("end")) if q.get("end") else None
    rows = []
    for it in d.get("items") or []:
        raw = (it.get("ex_date") or "")[:10]
        if not raw:
            continue
        if sec.kind == "br":  # brapi dates proceeds by the last cum date; B3 goes ex on the next session
            cum, ex = raw, add_business_days(date.fromisoformat(raw), 1).isoformat()
        else:
            cum, ex = None, raw
        if (s and ex < s.isoformat()) or (e and ex > e.isoformat()):
            continue
        rows.append([cum, ex, it.get("pay_date") or None, it.get("approved") or None, it.get("rate"), it.get("label")])
    rows.sort(key=lambda r: r[1], reverse=True)
    return (["cum_date", "ex_date", "pay_date", "approved", "amount", "type"], rows,
            {"source": d.get("source"), "ingested_at": d.get("ingested_at"),
             "basis": "valor bruto por ação atual (JCP antes do IR)" if sec.kind == "br" else "divCash (Tiingo) na data ex"})


def _bds_members(sec_raw: str, q) -> tuple[list, list, dict]:
    from . import members
    d = members.members(sec_raw or "IBOV")
    rows = [[r["ticker"], r["name"], r["weight"], r["qty"], r["sector"], r["subsector"], r["type"]] for r in d["rows"]]
    return (["ticker", "name", "weight", "qty", "sector", "subsector", "type"], rows,
            {"index": d["index"], "date": d.get("date"), "source": d.get("source"), "ingested_at": d.get("ingested_at")})


def _bds_focus(q) -> tuple[list, list, dict]:
    from . import focus
    d = focus.h_summary({})
    rows = []
    for r in d["rows"]:
        for y in d["years"]:
            c = r["cells"].get(y)
            if not c:
                continue
            st = c.get("streak") or {}
            rows.append([r["key"], r["label"][0], r["unit"], int(y), c.get("now"), c.get("w1"), c.get("w4"), st.get("dir"),
                         st.get("n"), c.get("mean"), c.get("sd"), c.get("min"), c.get("max"), c.get("resp"), c.get("now5"),
                         c.get("resp5"), c.get("date")])
    cols = ["indicator", "label", "unit", "ref_year", "median", "median_1w", "median_4w", "trend", "trend_weeks", "mean",
            "sd", "min", "max", "respondents", "median_5d", "respondents_5d", "date"]
    return cols, rows, {"date": d.get("date"), "source": d.get("source"), "ingested_at": d.get("ingested_at")}


def _bds_copom(q) -> tuple[list, list, dict]:
    from . import focus
    d = focus.h_copom({"base": q.get("base") or "0"})
    rows = [[m["meeting"], m["median"], m.get("w4"), m.get("mean"), m.get("sd"), m.get("min"), m.get("max"), m.get("resp")]
            for m in d.get("meetings") or []]
    return (["meeting", "median", "median_4w", "mean", "sd", "min", "max", "respondents"], rows,
            {"date": d.get("date"), "source": d.get("source"), "ingested_at": d.get("ingested_at")})


def _bds_curve(fid: str) -> tuple[list, list, dict]:
    from . import curves
    c = curves.br_curve()
    if fid == "DI1_CURVE":
        rows = [[r["symbol"], r["expiry"], r["du"], r["years"], r["rate"], r.get("chg_bp"), r.get("forward"), r.get("date")]
                for r in c["di"]]
        return (["symbol", "expiry", "du", "years", "rate", "chg_bp", "forward", "date"], rows,
                {"date": c.get("date"), "unit": "% a.a. (DU/252)", **(c.get("sources") or {}).get("DI1", {})})
    rows = [[r["symbol"], r["name"], r["kind"], r["maturity"], r["du"], r["years"], r["rate"], r.get("sell_rate"), r.get("di"),
             r.get("bei"), r.get("spread_bp")] for r in c["titles"]]
    return (["symbol", "name", "kind", "maturity", "du", "years", "rate", "sell_rate", "di", "bei", "spread_bp"], rows,
            {"date": c.get("td_date"), "unit": "% a.a.", **(c.get("sources") or {}).get("Tesouro Direto", {})})


def _bds_ratios(sec: Sec) -> tuple[list, list, dict]:
    r = sec.ratios()
    cols = list(r.get("columns") or [])
    rows = []
    for x in r.get("rows") or []:
        k = r["money_scale"] if x.get("unit") == "money" else 1
        rows.append([f"RAT_{x['code'].upper()}", x["label"], x.get("label_en"), _RAT_UNIT.get(x.get("unit"), x.get("unit")),
                     *((x["values"].get(c) * k if x["values"].get(c) is not None else None) for c in cols)])
    return (["field", "label", "label_en", "unit", *(c.split("|")[-1] for c in cols)], rows,
            {"doc": r.get("doc"), "basis": "valores monetários em unidades da moeda"})


@guarded
def h_bds(q):
    """Bulk table: DVD_HIST, INDX_MEMBERS (sec = index code), FOCUS_TABLE, FOCUS_COPOM, DI1_CURVE, TD_CURVE, RAT_TABLE,
    ECO_RELEASES (sec = ECO:BR:IPCA), ECO_CALENDAR and ECO_INDICATORS (sec = ECO:BR, ECO:US, ECO:GLOBAL…)."""
    from . import xl_econ_datasets

    fields = parse_fields(q.get("fld"), "bds")
    if len(fields) != 1:
        raise XLError("BDS aceita um campo por fórmula / BDS accepts one field per formula")
    f = fields[0]
    fid = f["id"]
    if fid == "INDX_MEMBERS":
        sec_id = (q.get("sec") or "IBOV").strip().upper()
        cols, rows, meta = _bds_members(sec_id, q)
    elif fid == "FOCUS_TABLE":
        sec_id, (cols, rows, meta) = "FOCUS", _bds_focus(q)
    elif fid == "FOCUS_COPOM":
        sec_id, (cols, rows, meta) = "FOCUS", _bds_copom(q)
    elif fid in ("DI1_CURVE", "TD_CURVE"):
        sec_id, (cols, rows, meta) = "BR", _bds_curve(fid)
    elif fid in xl_econ_datasets.datasets():
        sec_id, cols, rows, meta = xl_econ_datasets.table(fid, q)
    elif fid.startswith("ECO_"):
        from . import xl_econ
        sec_id, cols, rows, meta = xl_econ.bds(fid, q)
    else:
        sec = Sec(norm_sec(q.get("sec")), q)
        sec.check(f)
        sec_id = sec.id
        cols, rows, meta = _bds_dvd(sec, q) if fid == "DVD_HIST" else _bds_ratios(sec)
    if not rows and _fmt(q) != "json":
        raise XLError(f"{fid}: tabela vazia para {sec_id} / {fid}: empty table for {sec_id}")
    return table_out(cols, rows, q, {"sec": sec_id, "field": fid, **meta})


@guarded
def h_flds(q):
    """Supported fields (accent-insensitive search over id, aliases, names, markets and unit)."""
    items = catalogue()
    total = len(items)
    words = _fold(q.get("q") or "").split()
    if words:
        hay = lambda f: _fold(" ".join([f["id"], *f["aliases"], f["name"], f["name_en"], f["markets"], f["unit"], f["group"]]))  # noqa: E731
        hit = lambda w, h: w in h or (len(w) > 5 and w[:-2] in h)  # noqa: E731  ("dividendo" finds "dividend")
        items = [f for f in items if all(hit(w, hay(f)) for w in words)]
    if _fmt(q) == "json":
        return {"items": items, "total": total, "base_url": f"http://{config.HOST}:{config.PORT}",
                "routes": ["bdp", "bdh", "bds"], "unsupported": UNSUPPORTED,
                "securities": ["PETR4", "AAPL.US", "BTC-USD.CRYPTO", "^BVSP", "SGS:432", "FRED:DGS10", "PTAX:USD", "FOCUS:IPCA",
                               "IBOV (INDX_MEMBERS)", "ECO:BR:IPCA", "ECO:US:CPI", "ECO:BR (ECO_CALENDAR, ECO_INDICATORS)"],
                "params": {"period": "1M 3M 6M YTD 1Y 3Y 5Y 10Y MAX", "ref": "ano (Focus)", "base": "0 (30 dias) | 1 (5 dias úteis)",
                           "doc": "DFP | ITR", "per": "D W M Q Y", "dec": ". | ,", "fmt": "tsv csv json", "hdr": "0 | 1",
                           "points": "últimos N", "asof": "data (ECO_*: divulgação até essa data)", "lang": "pt | en (nomes ECO)",
                           "relevance": "1 | 2 | 3 | 4 (mínimo, tabelas ECO)", "all": "1 (ECO_CALENDAR: também atas, feriados…)"}}
    rows = [[f["id"], "/".join(r.upper() for r in ("bdp", "bdh", "bds") if f[r]), f["markets"], f["unit"], f["name"],
             f["name_en"], " ".join(f["aliases"]), " ".join(f["params"]), f["flds"]] for f in items]
    return table_out(["id", "routes", "markets", "unit", "name", "name_en", "aliases", "params", "flds"], rows, q, {})


def h_addin(q):
    """The VBA module (excel/PersonalBB.bas) with PBB_PORT set to this worker's port (or ?port=)."""
    if not ADDIN.is_file():
        raise LookupError("excel/PersonalBB.bas não está nesta instalação / excel/PersonalBB.bas is not in this installation")
    port = str(q.get("port") or config.PORT)
    if not port.isdigit() or not 0 < int(port) < 65536:
        raise ValueError("port inválida / invalid port")
    src = ADDIN.read_bytes().decode("ascii", errors="replace").replace("\r\n", "\n")
    src = re.sub(r"(Public Const PBB_PORT As Long = )\d+", lambda m: m.group(1) + port, src)
    body = src.replace("\n", "\r\n").encode("ascii", errors="replace")  # the VBA editor imports ANSI with CRLF
    return Raw(body, "text/plain; charset=us-ascii",
               {"Content-Disposition": 'attachment; filename="PersonalBB.bas"', "Cache-Control": "no-store"})


ROUTES_GET = [
    (r"^/api/xl/bdp$", h_bdp),
    (r"^/api/xl/bdh$", h_bdh),
    (r"^/api/xl/bds$", h_bds),
    (r"^/api/xl/flds$", h_flds),
    (r"^/api/xl/addin\.bas$", h_addin),
]
