"""CVM open data on investment funds (dados.cvm.gov.br, ODbL): raw files, listings and a streaming CSV reader.

Files (';'-separated, latin-1, '.' decimals, ISO dates):
  * CDA, FI/DOC/CDA/DADOS/cda_fi_YYYYMM.zip — month-end portfolios, one CSV per asset block. BLC_4 holds listed
    shares, units, BDRs, lent and borrowed shares with CD_ATIVO (B3 ticker) and CD_ISIN; cda_fi_PL_YYYYMM.csv holds
    each fund's net assets. The zip is ~15–60 MB (≈180 MB of CSV), published ~40 days after the month and rewritten
    as late filings and the end of confidentiality periods come in. From 15/11/2025 CVM publishes the files as
    cda_fie_* (FIDC and FIAGRO classes added): both names are listed and read, the cda_fie_ file winning when a month
    is listed under both, and every BLC_4 / PL member of a zip is read (a fund is taken from the first member that
    carries it). The structured-fund cda_fie_YYYYMM.csv with its own schema and the CONFID files are not read.
  * Informe diário, FI/DOC/INF_DIARIO/DADOS/inf_diario_fi_YYYYMM.zip — per fund (class) and day: quota, net assets,
    subscriptions (CAPTC_DIA), redemptions (RESG_DIA), number of holders; ~550 thousand rows a month, updated daily
    during the month it covers. It covers FIF (ex-ICVM 555) funds only: FII, FIDC and FIP file other reports.
  * Registry, FI/CAD/DADOS/registro_fundo_classe.zip — registro_fundo.csv (fund: administrator, manager; one row per
    co-manager) and registro_classe.csv (class: CNPJ_Classe, Classificacao, Classe_Cotas). Unpunctuated CNPJs.
  * FII monthly report, FII/DOC/INF_MENSAL/DADOS/inf_mensal_fii_YYYY.zip — geral (ISIN, segment, administrator,
    Data_Entrega), complemento (net assets, holders, NAV per unit, monthly returns and distribution yield, as
    fractions) and ativo_passivo; Data_Referencia is the first day of the month; one row per version.
Resolução CVM 175 renamed the fund columns (CNPJ_FUNDO → CNPJ_FUNDO_CLASSE, TP_FUNDO → TP_FUNDO_CLASSE, the FII
CNPJ_Fundo/Nome_Fundo → …_Classe) from Dec/2023 on; FI_ALIASES / FII_ALIASES fold the old names into the new ones
by column presence, never by date (both layouts coexist in the files of 2023–2025).
Layouts were checked against real trimmed files and parsers published by other projects; this build cannot reach
dados.cvm.gov.br. In fixtures mode every file is synthesised here (fictitious funds, labelled FIXTURE).
"""

import csv
import io
import random
import re
import sys
import zipfile
from datetime import date, timedelta

from .. import config, fixtures, kvcache
from ..calendar_br import is_business_day
from ..net import SourceError, cached_file, get_bytes

SOURCE = "CVM"
BASE = "https://dados.cvm.gov.br/dados"
DIRS = {"cda": "FI/DOC/CDA/DADOS", "diario": "FI/DOC/INF_DIARIO/DADOS", "fii": "FII/DOC/INF_MENSAL/DADOS",
        "reg": "FI/CAD/DADOS"}
FILES = {"cda": "cda_fi_{key}.zip", "diario": "inf_diario_fi_{key}.zip", "fii": "inf_mensal_fii_{key}.zip",
         "reg": "registro_fundo_classe.zip"}
_LISTED = {"cda": r"(cda_fie?_(\d{6})\.zip)", "diario": r"(inf_diario_fi_(\d{6})\.zip)", "fii": r"(inf_mensal_fii_(\d{4})\.zip)"}
LISTING_TTL = 12 * 3600
FI_ALIASES = {"CNPJ_FUNDO": "CNPJ_FUNDO_CLASSE", "TP_FUNDO": "TP_FUNDO_CLASSE"}
FII_ALIASES = {"CNPJ_Fundo": "CNPJ_Fundo_Classe", "Nome_Fundo": "Nome_Fundo_Classe", "Tipo_Fundo": "Tipo_Fundo_Classe"}
FIXTURE_STAMP = "fixture"
_NOT_DIGIT = re.compile(r"\D")

csv.field_size_limit(min(sys.maxsize, 2**31 - 1))  # free-text asset descriptions can exceed the 128 KiB default


# ------------------------------------------------------------------ values

def digits(v: str | None) -> str:
    return _NOT_DIGIT.sub("", v or "")


def fmt_cnpj(d: str) -> str:
    return f"{d[:2]}.{d[2:5]}.{d[5:8]}/{d[8:12]}-{d[12:]}" if len(d) == 14 else d


def num(v: str | None) -> float | None:
    """'1234.5', '2.5E-05' or a stray '1.234,5' -> float; blank or unparsable -> None (never 0)."""
    s = (v or "").strip()
    if not s:
        return None
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


# ------------------------------------------------------------------ files

class Csv:
    """One CSV member of a CVM zip, streamed: rows as lists of strings, columns found by name.

    Read without quote handling (QUOTE_NONE): fund and asset names carry unbalanced double quotes that would
    otherwise swallow the separators of the following rows. A row whose field count differs from the header (a ';'
    inside a text field) cannot be aligned and is skipped; `bad` counts them."""

    def __init__(self, z: zipfile.ZipFile, member: str, aliases: dict[str, str] | None = None):
        self.member = member
        self._fh = io.TextIOWrapper(z.open(member), encoding="latin-1", newline="")
        self._rows = csv.reader(self._fh, delimiter=";", quoting=csv.QUOTE_NONE)
        header = [h.strip() for h in next(self._rows, [])]
        self.cols = {(aliases or {}).get(h, h): i for i, h in enumerate(header)}
        self.width = len(header)
        self.bad = 0

    def col(self, name: str) -> int | None:
        return self.cols.get(name)

    def need(self, name: str) -> int:
        """Index of a column the parser cannot do without; a missing one means CVM changed the layout."""
        if name not in self.cols:
            raise SourceError(SOURCE, f"layout mudou: coluna {name} ausente em {self.member}")
        return self.cols[name]

    def __iter__(self):
        for row in self._rows:
            if len(row) == self.width:
                yield row
            elif row:
                self.bad += 1

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._fh.close()


def member(z: zipfile.ZipFile, part: str) -> str | None:
    """First member whose name contains `part` (case-insensitive): '_BLC_4_', '_PL_', 'registro_classe'…"""
    return next(iter(members(z, part)), None)


def members(z: zipfile.ZipFile, part: str) -> list[str]:
    """Every member whose name contains `part` (case-insensitive), in archive order."""
    return [n for n in z.namelist() if part.lower() in n.lower()]


def files_by_key(found) -> dict[str, str]:
    """{key: file name} from (name, key) pairs of a listing. A month listed as both cda_fi_ and cda_fie_ takes the
    renamed cda_fie_ file, the one that also carries FIDC and FIAGRO ('_' sorts before 'e', so it comes last)."""
    return {key: name for name, key in sorted(set(found))}


def published(kind: str, force: bool = False) -> dict:
    """Files CVM publishes for `kind` ('cda' | 'diario': YYYYMM; 'fii': YYYY): "keys" oldest first and "files"
    {key: name}, read from the directory listing (cached 12 h; a failed refresh serves the previous listing as stale)."""
    if config.MODE == "fixtures":
        files = _fixture_files(kind)
        return {"keys": sorted(files), "files": files, "ingested_at": None, "stale": False}

    def fetch():
        html = get_bytes(f"{BASE}/{DIRS[kind]}/", SOURCE, timeout=60).decode("latin-1")
        return files_by_key(re.findall(_LISTED[kind], html))
    files, ingested, stale = kvcache.cached(f"cvmfunds:files:{kind}", 0 if force else LISTING_TTL, fetch)
    if not files:
        raise SourceError(SOURCE, f"nenhum arquivo publicado em {DIRS[kind]}")
    return {"keys": sorted(files), "files": files, "ingested_at": ingested, "stale": stale}


def open_zip(kind: str, key: str, ttl: float, name: str | None = None):
    """(source for zipfile.ZipFile, meta) of one published file (`name` as listed; default the classic name): the
    raw-cache path (net.cached_file: a failed refresh returns the previous copy with meta['stale']), or synthetic
    bytes in fixtures mode."""
    if config.MODE == "fixtures":
        return io.BytesIO(fixture_zip(kind, key)), {"fetched_at": FIXTURE_STAMP, "source": fixtures.SOURCE}
    name = name or FILES[kind].format(key=key)
    return cached_file(f"{BASE}/{DIRS[kind]}/{name}", SOURCE, name, ttl)


# ------------------------------------------------------------------ fixtures (fictitious funds, FIXTURE label)

# cnpj, name, manager index, CVM classification, Classe_Cotas
FX_FUNDS = [
    ("00000000000101", "DEMO AÇÕES FIF (fictício)", 0, "Ações", "N"),
    ("00000000000202", "DEMO DIVIDENDOS FIF AÇÕES (fictício)", 0, "Ações", "N"),
    ("00000000000303", "EXEMPLO MACRO FIF MULTIMERCADO (fictício)", 1, "Multimercado", "N"),
    ("00000000000404", "EXEMPLO PREVIDÊNCIA FIFE AÇÕES (fictício)", 1, "Ações", "N"),
    ("00000000000505", "TESTE SMALL CAPS FIF AÇÕES (fictício)", 2, "Ações", "N"),
    ("00000000000606", "DEMO FIC FIF AÇÕES (fictício)", 0, "Ações", "S"),
    ("00000000000707", "EXEMPLO RENDA FIXA FIF (fictício)", 2, "Renda Fixa", "N"),
    ("00000000000808", "EXEMPLO CAMBIAL FIF (fictício)", 1, "Cambial", "N"),
]
FX_MANAGERS = [("00000000000191", "GESTORA DEMO A (fictícia)"), ("00000000000272", "GESTORA EXEMPLO B (fictícia)"),
               ("00000000000353", "GESTORA TESTE C (fictícia)")]
# ticker, ISIN, description, price
FX_STOCKS = [("DEMO3", "BRDEMOACNOR0", "DEMO ON (fictícia)", 20.0), ("PETR4", "BRPETRACNPR6", "PETROBRAS PN", 38.0),
             ("VALE3", "BRVALEACNOR0", "VALE ON", 60.0), ("TAEE11", "BRTAEECDAM10", "TAESA UNT", 35.0)]
# fund index -> {ticker: shares}; fund 2 sells out of PETR4 in the newest month, fund 4 buys DEMO3 only then
FX_HOLD = {0: {"DEMO3": 400_000, "PETR4": 900_000, "VALE3": 300_000}, 1: {"PETR4": 1_200_000, "TAEE11": 800_000, "DEMO3": 150_000},
           2: {"PETR4": 200_000}, 3: {"PETR4": 500_000, "VALE3": 250_000}, 4: {"DEMO3": 600_000, "TAEE11": 100_000}}
FX_FII = [("11000000000111", "FII DEMONSTRAÇÃO LOGÍSTICA (fictício)", "BRDMOLCTF000", "Logística", "Renda", 120e6, 0.0078),
          ("22000000000122", "FII EXEMPLO RECEBÍVEIS (fictício)", "BRDMOPCTF001", "Títulos e Val. Mob.", "Títulos e Valores Mobiliários", 450e6, 0.0095),
          ("33000000000133", "FII TESTE SHOPPINGS (fictício)", "BRDMOSCTF002", "Shoppings", "Renda", 800e6, 0.0068)]
CDA_HEADER = ("TP_FUNDO_CLASSE;CNPJ_FUNDO_CLASSE;DENOM_SOCIAL;DT_COMPTC;TP_APLIC;TP_ATIVO;EMISSOR_LIGADO;TP_NEGOC;"
              "QT_VENDA_NEGOC;VL_VENDA_NEGOC;QT_AQUIS_NEGOC;VL_AQUIS_NEGOC;QT_POS_FINAL;VL_MERC_POS_FINAL;"
              "VL_CUSTO_POS_FINAL;DT_CONFID_APLIC;CD_ATIVO;DS_ATIVO;CD_ISIN;DT_INI_VIGENCIA;DT_FIM_VIGENCIA")
DIARIO_HEADER = "TP_FUNDO_CLASSE;CNPJ_FUNDO_CLASSE;ID_SUBCLASSE;DT_COMPTC;VL_TOTAL;VL_QUOTA;VL_PATRIM_LIQ;CAPTC_DIA;RESG_DIA;NR_COTST"
REG_FUNDO_HEADER = ("ID_Registro_Fundo;CNPJ_Fundo;Codigo_CVM;Data_Registro;Data_Constituicao;Tipo_Fundo;Denominacao_Social;"
                    "Data_Cancelamento;Situacao;Data_Inicio_Situacao;Data_Adaptacao_RCVM175;Data_Inicio_Exercicio_Social;"
                    "Data_Fim_Exercicio_Social;Patrimonio_Liquido;Data_Patrimonio_Liquido;Diretor;CNPJ_Administrador;"
                    "Administrador;Tipo_Pessoa_Gestor;CPF_CNPJ_Gestor;Gestor")
REG_CLASSE_HEADER = ("ID_Registro_Fundo;ID_Registro_Classe;CNPJ_Classe;Codigo_CVM;Data_Registro;Data_Constituicao;Data_Inicio;"
                     "Tipo_Classe;Denominacao_Social;Situacao;Data_Inicio_Situacao;Classificacao;Indicador_Desempenho;"
                     "Classe_Cotas;Classificacao_Anbima;Tributacao_Longo_Prazo;Entidade_Investimento;"
                     "Permitido_Aplicacao_CemPorCento_Exterior;Classe_ESG;Forma_Condominio;Exclusivo;Publico_Alvo;"
                     "Patrimonio_Liquido;Data_Patrimonio_Liquido;CNPJ_Auditor;Auditor;CNPJ_Custodiante;Custodiante;"
                     "CNPJ_Controlador;Controlador")
FII_GERAL_HEADER = ("Tipo_Fundo_Classe;CNPJ_Fundo_Classe;Data_Referencia;Versao;Data_Entrega;Nome_Fundo_Classe;Data_Funcionamento;"
                    "Publico_Alvo;Codigo_ISIN;Quantidade_Cotas_Emitidas;Fundo_Exclusivo;Cotistas_Vinculo_Familiar;Mandato;"
                    "Segmento_Atuacao;Tipo_Gestao;Prazo_Duracao;Data_Prazo_Duracao;Encerramento_Exercicio_Social;"
                    "Mercado_Negociacao_Bolsa;Mercado_Negociacao_MBO;Mercado_Negociacao_MB;Entidade_Administradora_BVMF;"
                    "Entidade_Administradora_CETIP;Nome_Administrador;CNPJ_Administrador")
FII_COMP_HEADER = ("CNPJ_Fundo_Classe;Data_Referencia;Versao;Data_Informacao_Numero_Cotistas;Total_Numero_Cotistas;"
                   "Numero_Cotistas_Pessoa_Fisica;Valor_Ativo;Patrimonio_Liquido;Cotas_Emitidas;Valor_Patrimonial_Cotas;"
                   "Percentual_Despesas_Taxa_Administracao;Percentual_Despesas_Agente_Custodiante;"
                   "Percentual_Rentabilidade_Efetiva_Mes;Percentual_Rentabilidade_Patrimonial_Mes;"
                   "Percentual_Dividend_Yield_Mes;Percentual_Amortizacao_Cotas_Mes")
FII_AP_HEADER = ("CNPJ_Fundo_Classe;Data_Referencia;Versao;Total_Necessidades_Liquidez;Disponibilidades;Total_Investido;"
                 "Direitos_Bens_Imoveis;FII;CRI;CRI_CRA;LCI;LCI_LCA;Acoes_Sociedades_Atividades_FII;Valores_Receber;"
                 "Rendimentos_Distribuir;Total_Passivo")
_FX_CDA_LAG = 2      # newest synthetic portfolio: two months before the current one
_FX_CDA_MONTHS = 4   # the two oldest use the pre-Res. 175 header, the newest the cda_fie_ names
_FX_FLOW_MONTHS = 15  # the three oldest use the pre-Res. 175 header


def _month(d: date, back: int) -> str:
    n = d.year * 12 + d.month - 1 - back
    return f"{n // 12}{n % 12 + 1:02d}"


def _fixture_keys(kind: str) -> list[str]:
    today = date.today()
    if kind == "cda":
        return [_month(today, _FX_CDA_LAG + i) for i in reversed(range(_FX_CDA_MONTHS))]
    if kind == "diario":
        return [_month(today, i) for i in reversed(range(_FX_FLOW_MONTHS))]
    return [str(today.year - 1), str(today.year)]


def _fixture_files(kind: str) -> dict[str, str]:
    keys = _fixture_keys(kind)
    files = {k: FILES.get(kind, "{key}").format(key=k) for k in keys}
    if kind == "cda":
        files[keys[-1]] = f"cda_fie_{keys[-1]}.zip"
    return files


def _zip(files: dict[str, list[str]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, lines in files.items():
            z.writestr(name, ("\n".join(lines) + "\n").encode("latin-1"))
    return buf.getvalue()


def month_end(key: str) -> date:
    """Last calendar day of a YYYYMM key."""
    y, m = int(key[:4]), int(key[4:])
    return date(y + m // 12, m % 12 + 1, 1) - timedelta(days=1)


def fixture_zip(kind: str, key: str) -> bytes:
    return {"cda": _fx_cda, "diario": _fx_diario, "reg": lambda _k: _fx_reg(), "fii": _fx_fii}[kind](key)


def _fx_cda(key: str) -> bytes:
    keys = _fixture_keys("cda")
    i = keys.index(key) if key in keys else 0
    newest, old_layout = i == len(keys) - 1, i < 2
    header = CDA_HEADER.replace("TP_FUNDO_CLASSE;CNPJ_FUNDO_CLASSE", "TP_FUNDO;CNPJ_FUNDO") if old_layout else CDA_HEADER
    tp = "FI" if old_layout else "CLASSES - FIF"
    dt = month_end(key).isoformat()
    blc, pl = [header], [header.split(";DT_COMPTC")[0] + ";DT_COMPTC;VL_PATRIM_LIQ"]
    for j, hold in FX_HOLD.items():
        cnpj, name = fmt_cnpj(FX_FUNDS[j][0]), FX_FUNDS[j][1]
        total = 0.0
        for ticker, isin, desc, price in FX_STOCKS:
            shares = hold.get(ticker)
            if not shares or (j == 2 and newest) or (j == 4 and ticker == "DEMO3" and not newest):
                continue
            qty = round(shares * (1 + 0.04 * ((i + j) % 3 - 1)))
            px = price * (1 + 0.03 * (i - 1.5))
            lent = round(qty * 0.2) if j == 1 and ticker == "PETR4" else 0
            code = "" if j == 3 and ticker == "PETR4" else ticker   # reported by ISIN only: folded into PETR4
            for aplic, q in (("Ações", qty - lent), ("Ações e outros TVM cedidos em empréstimo", lent)):
                if q:
                    blc.append(f"{tp};{cnpj};{name};{dt};{aplic};Ação ordinária;N;Para negociação;0;0;{q // 10};"
                               f"{q // 10 * px:.2f};{q};{q * px:.2f};{q * px * 0.9:.2f};;{code};{desc};{isin};2000-01-01;")
            total += qty * px
        if j == 2:   # the macro fund is short VALE3 (shares borrowed and sold)
            blc.append(f"{tp};{cnpj};{name};{dt};Obrigações por ações e outros TVM recebidos em empréstimo;Ação ordinária;N;"
                       f"Para negociação;;;;;100000;{100000 * 60:.2f};;;VALE3;VALE ON;BRVALEACNOR0;2000-01-01;")
        pl.append(f"{tp};{cnpj};{name};{dt};{max(total, 15e6) / (0.3 if j == 2 else 0.9):.2f}")
    prefix = "cda_fie" if newest else "cda_fi"
    return _zip({f"{prefix}_BLC_4_{key}.csv": blc, f"{prefix}_PL_{key}.csv": pl})


def _fx_diario(key: str) -> bytes:
    """Daily rows rebuilt from one deterministic path, so consecutive months join up. Fund 0 is reported twice (old
    and new label) in the 4th oldest month; fund 6 has two subclasses after the switch to the new layout."""
    keys = _fixture_keys("diario")
    i = keys.index(key) if key in keys else 0
    old_layout = i < 3
    rng = random.Random(7)
    pl = [300e6, 150e6, 900e6, 400e6, 80e6, 120e6, 2e9, 50e6]
    quota = [1.0 + 0.1 * j for j in range(8)]
    drift = [0.002, 0.0, -0.003, 0.001, 0.004, 0.002, 0.001, -0.002]   # daily net flow as a share of net assets
    day, last = month_end(keys[0]).replace(day=1), min(date.today() - timedelta(days=1), month_end(key))
    header = DIARIO_HEADER.replace("TP_FUNDO_CLASSE;CNPJ_FUNDO_CLASSE;ID_SUBCLASSE", "TP_FUNDO;CNPJ_FUNDO") if old_layout else DIARIO_HEADER
    out = [header]
    while day <= last:
        if is_business_day(day):
            for j, (cnpj, _name, _m, classe, _fic) in enumerate(FX_FUNDS):
                ret = rng.gauss(0.0004, 0.012 if classe == "Ações" else 0.002)
                inflow, outflow = pl[j] * max(0.0, rng.gauss(0.004 + drift[j], 0.003)), pl[j] * max(0.0, rng.gauss(0.004, 0.003))
                quota[j] *= 1 + ret
                pl[j] = pl[j] * (1 + ret) + inflow - outflow
                if day.strftime("%Y%m") != key:
                    continue
                cot = int(pl[j] / 25_000)
                parts = [("SUB1", 0.6, 1.0), ("SUB2", 0.4, 1.02)] if j == 6 and not old_layout else [("", 1.0, 1.0)]
                for sub, w, qx in parts:
                    vals = f"{pl[j] * w:.2f};{quota[j] * qx:.8f};{pl[j] * w:.2f};{inflow * w:.2f};{outflow * w:.2f};{int(cot * w)}"
                    labels = ["FI", "CLASSES - FIF"] if j == 0 and i == 3 else ["FI" if old_layout else "CLASSES - FIF"]
                    for tp in labels:
                        ident = f"{tp};{fmt_cnpj(cnpj)}" + ("" if old_layout else f";{sub}")
                        out.append(f"{ident};{day.isoformat()};{vals}")
        day += timedelta(days=1)
    return _zip({f"inf_diario_fi_{key}.csv": out})


def _fx_reg() -> bytes:
    fundo, classe = [REG_FUNDO_HEADER], [REG_CLASSE_HEADER]
    for j, (cnpj, name, m, cls, fic) in enumerate(FX_FUNDS):
        gdoc, gname = FX_MANAGERS[m]
        fundo.append(f"{j + 1};{cnpj};{j + 1};2015-01-01;2015-01-01;FIF;{name};;Em Funcionamento Normal;2015-01-01;2024-06-30;;;"
                     f"1000.00;2026-01-31;;00000000000999;ADMINISTRADORA DEMO (fictícia);PJ;{gdoc};{gname}")
        classe.append(f"{j + 1};{j + 101};{cnpj};{j + 1};2015-01-01;2015-01-01;2015-01-01;Classes de Cotas de Fundos FIF;"
                      f"{name};Em Funcionamento Normal;2015-01-01;{cls};CDI;{fic};;;;;N;Aberto;N;Geral;1000.00;2026-01-31;;;;;;")
    return _zip({"registro_fundo.csv": fundo, "registro_classe.csv": classe})


def _fx_fii(key: str) -> bytes:
    year, today = int(key), date.today()
    months = 12 if year < today.year else today.month - 1
    geral, comp, ap = [FII_GERAL_HEADER], [FII_COMP_HEADER], [FII_AP_HEADER]
    for k, (cnpj, name, isin, seg, mandate, pl0, dy0) in enumerate(FX_FII):
        for m in range(1, months + 1):
            n = (year - today.year + 1) * 12 + m
            ref, cotas = f"{year}-{m:02d}-01", 1e6 * (k + 1)
            pl = pl0 * (1 + 0.004 * n)
            dy, ret = dy0 * (1 + 0.05 * ((m + k) % 3 - 1)), 0.006 + 0.004 * ((m * (k + 2)) % 3 - 1)
            filed = month_end(f"{year}{m:02d}") + timedelta(days=15)
            if filed > today:
                break
            geral.append(f"Classe;{fmt_cnpj(cnpj)};{ref};1;{filed.isoformat()};{name};2012-03-01;INVESTIDORES EM GERAL;{isin};"
                         f"{cotas:.0f};N;N;{mandate};{seg};Ativa;Indeterminado;;31/12;S;N;N;S;N;"
                         "ADMINISTRADORA DEMO (fictícia);00000000000999")
            comp.append(f"{fmt_cnpj(cnpj)};{ref};1;{ref};{int(pl / 3000)};{int(pl / 3300)};{pl * 1.05:.2f};{pl:.2f};{cotas:.0f};"
                        f"{pl / cotas:.6f};0.00075;0.00002;{ret:.6f};{ret - dy:.6f};{dy:.6f};0")
            imoveis, papel = (pl * 0.9, 0.0) if k != 1 else (0.0, pl * 0.92)
            ap.append(f"{fmt_cnpj(cnpj)};{ref};1;{pl * 0.06:.2f};{pl * 0.01:.2f};{pl:.2f};{imoveis:.2f};{pl * 0.02:.2f};"
                      f"{papel:.2f};0;0;0;0;{pl * 0.01:.2f};{pl * dy:.2f};{pl * 0.05:.2f}")
    return _zip({f"inf_mensal_fii_geral_{key}.csv": geral, f"inf_mensal_fii_complemento_{key}.csv": comp,
                 f"inf_mensal_fii_ativo_passivo_{key}.csv": ap})
