#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
cadastro.py - base point-in-time de cadastro das companhias abertas (dados abertos da CVM).

Uso:  python3 -I /home/claude/v3/pipeline/cadastro.py [--saida DB] [--relatorio MD]

Constroi do zero (idempotente) /home/claude/v3/base/cadastro.sqlite e
/home/claude/v3/base/relatorio_cadastro.md a partir de:
  cad_cia_aberta.csv, FCA 2010-2026, FRE 2010-2026, IPE 2010-2026.
So biblioteca padrao (Python >= 3.10). Os zips sao lidos em streaming, nada e extraido.

REGRA DE DISPONIBILIDADE (olhar a frente):
  * Um documento FCA/FRE so existe para o modelo a partir do DT_RECEB do documento que contem
    o valor (ID_Documento da linha). As subtabelas (geral, valor_mobiliario, FRE...) trazem so a
    ultima versao de cada (empresa, DT_REFER) no momento do download; o conteudo das versoes
    anteriores nao e recuperavel e nao e usado.
  * Para registros repetidos em varios documentos (um evento de desdobramento aparece em varios
    FRE), disponivel_em = menor DT_RECEB entre os documentos observados que o contem.
  * IPE: Data_Entrega (menor entrega entre as linhas do mesmo protocolo).
  * As datas tem granularidade de dia: o consumidor deve usar um valor so em datas ESTRITAMENTE
    posteriores a disponivel_em (D+1).
  * O cadastro (cad_cia_aberta.csv) e um retrato do fim de out/2026: seus campos de setor,
    situacao do emissor, tipo de mercado e controle NAO sao point-in-time (ver tabela doc_colunas).
Periodo reservado jul/2012-mai/2018: nenhum retorno ou estatistica de desempenho e calculado aqui.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import io
import json
import os
import re
import sqlite3
import sys
import unicodedata
import zipfile
from collections import Counter, defaultdict

# ----------------------------------------------------------------------------- caminhos
UP = "/mnt/user-data/uploads"
DIR_LOCAL = UP + "/Local--PersonalBB/data/raw/cvm"
DIR_HYPIR = UP + "/hypir--PersonalBB/dados/cvm"
CAD_CSV = DIR_LOCAL + "/cad_cia_aberta.csv"
TERMINAL_DB = "/home/claude/bt/data/personalbb.sqlite"
SAIDA_DB = "/home/claude/v3/base/cadastro.sqlite"
SAIDA_MD = "/home/claude/v3/base/relatorio_cadastro.md"

ANOS = list(range(2010, 2027))
IPE_ANOS = list(range(2010, 2027))

csv.field_size_limit(10_000_000)


def zip_path(tipo: str, ano: int) -> str:
    if tipo == "ipe":
        base = DIR_HYPIR if ano <= 2024 else DIR_LOCAL
    else:
        base = DIR_HYPIR if ano <= 2012 else DIR_LOCAL
    return f"{base}/{tipo}_cia_aberta_{ano}.zip"


# ----------------------------------------------------------------------------- anomalias
class Anomalias:
    """Contador por (tabela, tipo) + ate N exemplos."""

    def __init__(self, n_exemplos: int = 12):
        self.n = Counter()
        self.ex = defaultdict(list)
        self.cap = n_exemplos

    def add(self, tabela: str, tipo: str, chave, detalhe: str = ""):
        k = (tabela, tipo)
        self.n[k] += 1
        if len(self.ex[k]) < self.cap:
            self.ex[k].append((str(chave), str(detalhe)[:300]))


ANOM = Anomalias()

# ----------------------------------------------------------------------------- leitura / parse
_RE_DATA = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_RE_DATA_BR = re.compile(r"^(\d{2})/(\d{2})/(\d{4})$")


def iter_csv(caminho_zip: str, membro: str):
    """Gera dicts de um CSV (latin-1, ';') dentro de um zip, em streaming."""
    with zipfile.ZipFile(caminho_zip) as z:
        with z.open(membro) as f:
            tf = io.TextIOWrapper(f, encoding="latin-1", newline="")
            rd = csv.reader(tf, delimiter=";")
            try:
                cab = next(rd)
            except StopIteration:
                return
            cab = [c.strip().lstrip("﻿").lstrip("ï»¿") for c in cab]
            n = len(cab)
            for i, linha in enumerate(rd, start=2):
                if len(linha) != n:
                    ANOM.add("_leitura", "linha_com_colunas_diferentes",
                             f"{os.path.basename(caminho_zip)}:{membro}:{i}", f"{len(linha)} vs {n}")
                    if len(linha) < n:
                        linha = linha + [""] * (n - len(linha))
                    else:
                        linha = linha[:n]
                yield dict(zip(cab, linha))


def membros_zip(caminho_zip: str):
    with zipfile.ZipFile(caminho_zip) as z:
        return set(z.namelist())


def s(v) -> str:
    return (v or "").strip()


def sn(v):
    v = s(v)
    return v if v else None


def data(v, tabela="", campo="", chave=""):
    """ISO yyyy-mm-dd ou None. Datas invalidas/placeholder viram None e entram nas anomalias."""
    v = s(v)
    if not v:
        return None
    m = _RE_DATA_BR.match(v)
    if m:
        v = f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    if not _RE_DATA.match(v):
        ANOM.add(tabela, f"data_formato_invalido:{campo}", chave, v)
        return None
    try:
        d = dt.date.fromisoformat(v)
    except ValueError:
        ANOM.add(tabela, f"data_invalida:{campo}", chave, v)
        return None
    if d.year < 1800 or d.year > 2035:
        ANOM.add(tabela, f"data_fora_de_faixa:{campo}", chave, v)
        return None
    return v


def num(v):
    v = s(v)
    if not v:
        return None
    try:
        f = float(v.replace(",", ".")) if ("," in v and "." not in v) else float(v)
    except ValueError:
        return None
    if f == int(f) and abs(f) < 9e15:
        return int(f)
    return f


def cd_int(v):
    v = s(v)
    if not v:
        return None
    try:
        return int(v)
    except ValueError:
        return None


def sem_acento(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c))


def up(t) -> str:
    return sem_acento(s(t)).upper()


def sha256_arquivo(caminho: str) -> str:
    h = hashlib.sha256()
    with open(caminho, "rb") as f:
        for bloco in iter(lambda: f.read(1 << 20), b""):
            h.update(bloco)
    return h.hexdigest()


def dia_mais(d: str, n: int) -> str:
    return (dt.date.fromisoformat(d) + dt.timedelta(days=n)).isoformat()


def dias_entre(a: str, b: str) -> int:
    return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days


# ----------------------------------------------------------------------------- normalizacoes
def sit_emissor_norm(t) -> str:
    u = up(t)
    if not u:
        return ""
    if "PRE" in u and "OPERACION" in u:
        return "PRE_OPERACIONAL"
    if "OPERACIONAL" in u:
        return "OPERACIONAL"
    if "RECUPERACAO JUDICIAL" in u:
        return "RECUPERACAO_JUDICIAL"
    if "RECUPERACAO EXTRAJUDICIAL" in u:
        return "RECUPERACAO_EXTRAJUDICIAL"
    if "LIQUIDACAO EXTRAJUDICIAL" in u:
        return "LIQUIDACAO_EXTRAJUDICIAL"
    if "LIQUIDACAO JUDICIAL" in u:
        return "LIQUIDACAO_JUDICIAL"
    if "FALEN" in u or "FALID" in u:
        return "FALENCIA"
    if "PARALISAD" in u:
        return "PARALISADA"
    return "OUTRA"


def motivo_cancel_grupo(t) -> str:
    u = up(t)
    if not u:
        return ""
    if "MIGRACAO" in u:
        return "MIGRACAO_RES60"
    if "361/02" in u:
        return "OPA_CVM361"
    if "VOLUNTARIO" in u or "A PEDIDO" in u:
        return "VOLUNTARIO"
    if "INCORPORACAO" in u:
        return "INCORPORACAO"
    if "OFICIO" in u:
        return "DE_OFICIO"
    if ("EXTINCAO" in u or "LIQUIDACAO" in u or "TRANSFORMACAO" in u or "BACEN" in u):
        return "EXTINCAO_LIQUIDACAO_TRANSFORMACAO"
    if "03/78" in u or "229/95" in u or "ENQUADRAMENTO" in u:
        return "NORMA_CVM_ANTIGA"
    return "OUTRO"


def tipo_mercado_norm(t) -> str:
    u = up(t)
    if u.startswith("BOLSA"):
        return "BOLSA"
    if "NAO" in u and "ORGANIZADO" in u:
        return "BALCAO_NAO_ORGANIZADO"
    if "ORGANIZADO" in u:
        return "BALCAO_ORGANIZADO"
    return u


def controle_norm(t) -> str:
    return up(t).replace(" ", "_")


_PREF_HOLDING = re.compile(r"^\s*Emp\.\s*Adm\.\s*Part\.\s*-?\s*", re.I)


def setor_base(t: str):
    """(setor_sem_prefixo_holding, eh_holding)."""
    t = s(t)
    if not t:
        return "", 0
    if _PREF_HOLDING.match(t):
        return _PREF_HOLDING.sub("", t).strip(), 1
    return t, 0


# --- tickers
_RE_TICKER = re.compile(r"^[A-Z][A-Z0-9][A-Z]{2}\d{1,2}$")  # 4 caracteres (B3SA3 tem digito) + 1-2 digitos
_RE_TICKER_SUF = re.compile(r"^[A-Z][A-Z0-9][A-Z]{2}\d{1,2}[A-Z]$")
INI_PLACEHOLDER = {"1977-07-20"}  # data-padrao da migracao do cadastro; datas 01-jan tambem sao descartadas (pregao fechado)
VM_EQUITY = {
    "Ações Ordinárias", "Ações Preferenciais", "Units",
    "Certificados de depósito de valores mobiliários", "Certificados de Depósito de Valores Mobiliários",
    "BDRs", "Bônus de Subscrição",
}


def ticker_norm(raw):
    """(ticker_normalizado, formato) formato in {'padrao','sufixo_letra','invalido','vazio'}."""
    t = s(raw).upper().replace(" ", "")
    if not t:
        return None, "vazio"
    t2 = re.sub(r"^([A-Z][A-Z0-9][A-Z]{2})0(\d)$", r"\1\2", t)  # BSLI03 -> BSLI3
    if _RE_TICKER.match(t2):
        return t2, "padrao"
    if _RE_TICKER_SUF.match(t2):
        return t2, "sufixo_letra"
    return t, "invalido"


def tipo_titulo(vm: str, sigla: str) -> str:
    vm = s(vm)
    sg = s(sigla).upper()
    if vm == "Ações Ordinárias":
        return sg if sg.startswith("ON") else "ON"
    if vm == "Ações Preferenciais":
        return sg if sg.startswith("PN") else "PN"
    if vm == "Units":
        return "UNIT"
    if vm.lower().startswith("certificados de depósito de valores"):
        return "CDVM"
    if vm == "BDRs":
        return "BDR"
    if vm == "Bônus de Subscrição":
        return "BONUS"
    if vm == "Debêntures":
        return "DEB"
    if vm == "Debêntures Conversíveis":
        return "DEB_CONV"
    return "OUTRO"


_ACAO = r"(?:a[cç](?:[ãa]o|[õo]es)\s+)?"
_RE_ON = re.compile(r"(\d+)\s*(?:\(\w+\)\s*)?" + _ACAO + r"(?:ordin[aá]rias?|ons?)\b", re.I)
_RE_PN = re.compile(r"(\d+)\s*(?:\(\w+\)\s*)?" + _ACAO + r"(?:preferenciais?|pn[a-z]?s?)\b", re.I)
_RE_TK = re.compile(r"(\d+)\s*([A-Za-z]{4})(\d{1,2})\b")
_RE_CONECTOR = re.compile(r"\b(?:e|and|de|cada|uma|um|units?)\b|[\d\s+,;/&\-\.()]", re.I)


def parse_unit(comp: str):
    """Composicao de unit em texto livre -> (on, pn, status). status: ok|parcial|nao_parseado|vazio.
    'parcial' = ha outros ativos na composicao (ex.: recibos de subscricao) ou so uma das pontas foi lida."""
    c = s(comp)
    if not c or c.upper() in ("N/A", "NÃO APLICÁVEL", "0", "-"):
        return None, None, "vazio"
    on = pn = None
    resto = c
    tks = list(_RE_TK.finditer(c))
    if tks:
        for m in tks:
            suf = m.group(3)
            if suf == "3":
                on = (on or 0) + int(m.group(1))
            elif suf in ("4", "5", "6", "7", "8"):
                pn = (pn or 0) + int(m.group(1))
        resto = _RE_TK.sub("", c)
    else:
        for m in _RE_ON.finditer(c):
            on = (on or 0) + int(m.group(1))
        for m in _RE_PN.finditer(c):
            pn = (pn or 0) + int(m.group(1))
        resto = _RE_PN.sub("", _RE_ON.sub("", c))
    if on is None and pn is None:
        return None, None, "nao_parseado"
    resto = _RE_CONECTOR.sub("", resto)
    return on, pn, ("ok" if not resto else "parcial")


# ----------------------------------------------------------------------------- DDL
DDL = """
PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF; PRAGMA temp_store=MEMORY;

CREATE TABLE meta (chave TEXT PRIMARY KEY, valor TEXT);
CREATE TABLE meta_entrada (arquivo TEXT PRIMARY KEY, bytes INTEGER, sha256 TEXT);
CREATE TABLE doc_colunas (tabela TEXT, coluna TEXT, regra TEXT);
CREATE TABLE anomalia (tabela TEXT, tipo TEXT, n INTEGER, exemplos TEXT);
CREATE TABLE verificacao (nome TEXT, ok INTEGER, detalhe TEXT);

-- 1. cadastro (retrato do fim de out/2026; um registro por CD_CVM)
CREATE TABLE empresa (
  cd_cvm INTEGER PRIMARY KEY, cnpj TEXT, denom_social TEXT, denom_comerc TEXT,
  dt_reg TEXT, dt_const TEXT, dt_cancel TEXT, motivo_cancel TEXT, motivo_cancel_grupo TEXT,
  sit TEXT, dt_ini_sit TEXT, setor_ativ TEXT, setor_base TEXT, setor_holding INTEGER,
  tp_merc TEXT, categ_reg TEXT, dt_ini_categ TEXT,
  sit_emissor TEXT, sit_emissor_norm TEXT, dt_ini_sit_emissor TEXT, controle_acionario TEXT,
  uf TEXT, municipio TEXT, pais TEXT,
  cnpj_multiplo INTEGER,
  primeira_fca_receb TEXT, ultima_fca_receb TEXT, primeira_fre_receb TEXT, ultima_fre_receb TEXT,
  primeira_ipe TEXT, ultima_ipe TEXT, n_ipe INTEGER, n_fato_relevante INTEGER,
  saida_disponivel_em TEXT  -- = dt_cancel (ato administrativo; ver relatorio)
);

-- 2. FCA: indice de documentos (todas as versoes) e conteudo 'geral' (so a ultima versao por empresa/DT_REFER)
CREATE TABLE fca_documento (
  id_doc INTEGER PRIMARY KEY, cd_cvm INTEGER, cnpj TEXT, dt_refer TEXT, versao INTEGER, dt_receb TEXT,
  categ_doc TEXT, link TEXT,
  n_versoes_ref INTEGER, ultima_versao_ref INTEGER, primeira_receb_ref TEXT,
  obsoleto_na_chegada INTEGER, tem_geral INTEGER, tem_valor_mobiliario INTEGER
);
CREATE TABLE fca_geral (
  id_doc INTEGER PRIMARY KEY, cd_cvm INTEGER, cnpj TEXT, dt_refer TEXT, versao INTEGER, dt_receb TEXT,
  nome_empresarial TEXT, dt_nome_empresarial TEXT, nome_anterior TEXT, dt_const TEXT, dt_reg TEXT,
  categ_registro TEXT, dt_categ_registro TEXT, sit_registro TEXT, dt_sit_registro TEXT,
  pais_origem TEXT, setor TEXT, setor_base TEXT, setor_holding INTEGER, descricao_atividade TEXT,
  sit_emissor TEXT, sit_emissor_norm TEXT, dt_sit_emissor TEXT,
  controle TEXT, controle_norm TEXT, dt_controle TEXT,
  fim_exercicio_dia INTEGER, fim_exercicio_mes INTEGER,
  mercados TEXT, n_valores_mobiliarios INTEGER,
  ultima_versao_ref INTEGER, obsoleto_na_chegada INTEGER, disponivel_em TEXT
);
CREATE TABLE fca_geral_pit (   -- intervalos [disp_ini, disp_fim) do estado conhecido; ignora docs obsoletos na chegada
  cd_cvm INTEGER, disp_ini TEXT, disp_fim TEXT, setor TEXT, setor_base TEXT, setor_holding INTEGER,
  sit_emissor_norm TEXT, dt_sit_emissor TEXT, controle_norm TEXT, categ_registro TEXT, sit_registro TEXT,
  mercados TEXT, id_doc_ini INTEGER, n_docs INTEGER, ultima_confirmacao TEXT
);
CREATE TABLE setor_pit (cd_cvm INTEGER, disp_ini TEXT, disp_fim TEXT, setor TEXT, setor_base TEXT, setor_holding INTEGER, id_doc_ini INTEGER);
CREATE TABLE sit_emissor_pit (cd_cvm INTEGER, disp_ini TEXT, disp_fim TEXT, sit_emissor_norm TEXT, dt_sit_emissor TEXT, id_doc_ini INTEGER);

-- 3. listagem (FCA valor_mobiliario), uma linha por valor mobiliario por documento
CREATE TABLE listagem (
  id_doc INTEGER, cd_cvm INTEGER, cnpj TEXT, dt_refer TEXT, versao INTEGER, dt_receb TEXT,
  valor_mobiliario TEXT, tipo_titulo TEXT, equity_like INTEGER, sigla_classe TEXT, classe_pn TEXT,
  ticker_raw TEXT, ticker TEXT, ticker_formato TEXT,
  unit_provavel INTEGER, composicao_raw TEXT, unit_on INTEGER, unit_pn INTEGER, unit_parse TEXT,
  mercado TEXT, entidade_adm TEXT, segmento TEXT,
  dt_ini_negociacao TEXT, dt_fim_negociacao TEXT, dt_ini_listagem TEXT, dt_fim_listagem TEXT,
  obsoleto_na_chegada INTEGER, disponivel_em TEXT
);
CREATE TABLE ticker_intervalo (
  ticker TEXT, cd_cvm INTEGER, cnpj TEXT, tipos TEXT, mercados TEXT, segmentos TEXT,
  valido_de TEXT,            -- inicio declarado de negociacao (min, sem placeholders) ou, sem ele, conhecido_desde
  valido_de_fonte TEXT,      -- 'declarado' | 'conhecido_desde' | 'placeholder_descartado' (usa conhecido_desde)
  ini_declarado_bruto TEXT,  -- min(Data_Inicio_Negociacao) como veio, para auditoria
  conhecido_desde TEXT,      -- DT_RECEB do primeiro documento que lista o ticker (disponibilidade)
  confirmado_ate TEXT,       -- DT_RECEB do ultimo documento que lista o ticker
  fim_declarado TEXT,        -- Data_Fim_Negociacao declarada (max)
  fim_provavel TEXT,         -- fim_declarado | DT_RECEB do 1o documento sem o ticker | DT_CANCEL | NULL (aberto)
  fim_conhecido_em TEXT,     -- quando o fim passou a ser conhecido (DT_RECEB do doc que o evidencia)
  fim_fonte TEXT,            -- declarado | ausencia | cancelamento | aberto
  fim_incerto INTEGER,       -- 1 se o fim por ausencia vem so do ultimo documento da empresa
  n_docs INTEGER, n_lacunas INTEGER,  -- lacunas de 1 documento preenchidas (omissao pontual no FCA)
  primeiro_dt_refer TEXT, ultimo_dt_refer TEXT, unit_on INTEGER, unit_pn INTEGER
);
CREATE TABLE ticker_conflito (
  ticker TEXT, cd_cvm_a INTEGER, cd_cvm_b INTEGER, ini_a TEXT, fim_a TEXT, ini_b TEXT, fim_b TEXT,
  dias_sobreposicao INTEGER, sobreposicao_estrita INTEGER, tipo TEXT
);

-- 4-6. FRE
CREATE TABLE fre_documento (
  id_doc INTEGER PRIMARY KEY, cd_cvm INTEGER, cnpj TEXT, dt_refer TEXT, versao INTEGER, dt_receb TEXT,
  categ_doc TEXT, link TEXT, n_versoes_ref INTEGER, ultima_versao_ref INTEGER, primeira_receb_ref TEXT,
  obsoleto_na_chegada INTEGER
);
CREATE TABLE fre_evento_acoes (
  id_doc INTEGER, id_evento INTEGER, cd_cvm INTEGER, cnpj TEXT, dt_refer TEXT, versao INTEGER, dt_receb TEXT,
  data_aprovacao TEXT, tipo_evento TEXT, tipo_norm TEXT,
  on_antes REAL, pn_antes REAL, total_antes REAL, on_depois REAL, pn_depois REAL, total_depois REAL,
  razao_on REAL, razao_pn REAL, razao_total REAL, razao_consistente INTEGER,
  chave_evento TEXT, disponivel_em TEXT, primeira_obs INTEGER, n_docs INTEGER
);
CREATE TABLE fre_evento_acoes_classe (
  id_doc INTEGER, id_evento INTEGER, cd_cvm INTEGER, classe TEXT, classe_norm TEXT,
  qtd_antes REAL, qtd_depois REAL, razao REAL, chave_evento TEXT
);
CREATE TABLE fre_dividendos_exercicio (
  id_doc INTEGER, cd_cvm INTEGER, cnpj TEXT, dt_refer TEXT, versao INTEGER, dt_receb TEXT,
  dt_ini_exercicio TEXT, dt_fim_exercicio TEXT, lucro_liquido_ajustado REAL, roe_pct REAL,
  lucro_retido REAL, payout_pct REAL, dividendo_total REAL, dt_aprov_retencao TEXT,
  chave TEXT, disponivel_em TEXT, primeira_obs INTEGER, n_docs INTEGER
);
CREATE TABLE fre_dividendos (
  id_doc INTEGER, cd_cvm INTEGER, cnpj TEXT, dt_refer TEXT, versao INTEGER, dt_receb TEXT,
  dt_ini_exercicio TEXT, dt_fim_exercicio TEXT, especie_acao TEXT, classe_acao TEXT, classe_norm TEXT,
  tipo_provento TEXT, tipo_norm TEXT, montante REAL, dt_pagamento TEXT,
  chave TEXT, disponivel_em TEXT, primeira_obs INTEGER, n_docs INTEGER
);
CREATE TABLE fre_capital (   -- capital_social_classe_acao x capital_social
  id_doc INTEGER, cd_cvm INTEGER, cnpj TEXT, dt_refer TEXT, versao INTEGER, dt_receb TEXT,
  id_capital INTEGER, tipo_capital TEXT, dt_aprovacao TEXT, classe TEXT, classe_norm TEXT, quantidade REAL,
  chave TEXT, disponivel_em TEXT, primeira_obs INTEGER, n_docs INTEGER
);
CREATE TABLE fre_tesouraria (   -- valor_mobiliario_tesouraria_movimentacao, so Valor_Mobiliario = Acoes
  id_doc INTEGER, cd_cvm INTEGER, cnpj TEXT, dt_refer TEXT, versao INTEGER, dt_receb TEXT,
  dt_ini_exercicio TEXT, dt_fim_exercicio TEXT, especie_acao TEXT, classe_acao TEXT, classe_norm TEXT, descricao TEXT,
  qtd_inicial REAL, qtd_adquirida REAL, qtd_alienada REAL, qtd_cancelada REAL, qtd_final REAL, pct_circulacao REAL,
  cadeia_dif REAL,      -- final - (inicial + adquirida - alienada - cancelada); NULL se inicial ou final ausente
  cadeia_ok INTEGER,    -- 1 se |cadeia_dif| <= 0.5; 0 = linha sinalizada; NULL = nao verificavel
  chave TEXT, disponivel_em TEXT, primeira_obs INTEGER, n_docs INTEGER
);
CREATE TABLE fre_tesouraria_posicao (   -- valor_mobiliario_tesouraria_ultimo_exercicio (so FRE ref. 2010-2016), por lote
  id_doc INTEGER, cd_cvm INTEGER, cnpj TEXT, dt_refer TEXT, versao INTEGER, dt_receb TEXT,
  especie_acao TEXT, classe_acao TEXT, classe_norm TEXT, descricao TEXT,
  quantidade REAL, preco_medio REAL, dt_aquisicao TEXT, pct_circulacao REAL,
  chave TEXT, disponivel_em TEXT, primeira_obs INTEGER, n_docs INTEGER
);
CREATE TABLE fre_capital_total (   -- capital_social (ON, PN, total por tipo de capital)
  id_doc INTEGER, cd_cvm INTEGER, cnpj TEXT, dt_refer TEXT, versao INTEGER, dt_receb TEXT,
  id_capital INTEGER, tipo_capital TEXT, dt_aprovacao TEXT, valor_capital REAL,
  qtd_on REAL, qtd_pn REAL, qtd_total REAL,
  chave TEXT, disponivel_em TEXT, primeira_obs INTEGER, n_docs INTEGER
);

-- 7. controle
CREATE TABLE controle (
  id_doc INTEGER, cd_cvm INTEGER, cnpj TEXT, dt_refer TEXT, versao INTEGER, dt_receb TEXT,
  id_acionista INTEGER, acionista TEXT, tipo_pessoa TEXT, cpf_cnpj TEXT,
  id_relacionado INTEGER, acionista_relacionado TEXT, cpf_cnpj_relacionado TEXT, nivel INTEGER,
  qtd_on REAL, pct_on REAL, qtd_pn REAL, pct_pn REAL, qtd_total REAL, pct_total REAL,
  nacionalidade TEXT, uf TEXT, residente_exterior TEXT, dt_composicao TEXT, dt_ult_alteracao TEXT,
  controlador INTEGER, acordo_acionistas INTEGER, disponivel_em TEXT
);
CREATE TABLE controle_resumo (   -- por documento FRE com posicao acionaria
  id_doc INTEGER PRIMARY KEY, cd_cvm INTEGER, dt_refer TEXT, versao INTEGER, dt_receb TEXT,
  n_acionistas INTEGER, n_controladores INTEGER, soma_pct_on_ctrl REAL, soma_pct_total_ctrl REAL,  -- so nivel 0
  tem_controlador INTEGER, obsoleto_na_chegada INTEGER
);

-- 8. IPE
CREATE TABLE controle_pit (   -- documentos FRE com posicao acionaria, nao obsoletos: [disp_ini, disp_fim)
  cd_cvm INTEGER, id_doc INTEGER, dt_refer TEXT, disp_ini TEXT, disp_fim TEXT
);
CREATE TABLE ipe (
  cd_cvm INTEGER, cnpj TEXT, nome TEXT, dt_ref TEXT, categoria TEXT, tipo TEXT, especie TEXT, assunto TEXT,
  dt_entrega TEXT, tipo_apresentacao TEXT, protocolo TEXT, versao INTEGER,
  num_protocolo INTEGER, num_sequencia INTEGER, num_versao INTEGER, link TEXT,
  fato_relevante INTEGER, reapresentacao INTEGER, ano_arquivo INTEGER,
  chave_protocolo TEXT, disponivel_em TEXT
);
"""

DOC_COLUNAS = [
    ("empresa", "setor_ativ, tp_merc, sit_emissor*, controle_acionario, categ_reg, sit, uf",
     "RETRATO fim out/2026. NAO point-in-time: usar fca_geral_pit/setor_pit/sit_emissor_pit para o historico."),
    ("empresa", "dt_cancel, motivo_cancel*, saida_disponivel_em",
     "Data administrativa do cancelamento; considerar conhecido em dt_cancel (D+1 para uso). Nao ha data de publicacao separada."),
    ("empresa", "dt_reg, dt_const, cnpj, denom_*", "Fatos historicos fixos; usar a partir de dt_reg."),
    ("fca_geral", "todas", "disponivel_em = dt_receb do documento (ID_Documento). So a ultima versao de cada (empresa, DT_REFER) tem conteudo."),
    ("fca_geral_pit", "disp_ini/disp_fim", "Intervalo [disp_ini, disp_fim): estado conhecido; documentos obsoletos na chegada ficam fora."),
    ("listagem", "todas", "disponivel_em = dt_receb. ticker so existe nos FCA com DT_REFER >= 2018 (campo vazio antes)."),
    ("ticker_intervalo", "conhecido_desde", "Usar o mapeamento ticker->cd_cvm so a partir de conhecido_desde; valido_de/valido_ate dizem o periodo que ele descreve."),
    ("ticker_intervalo", "valido_ate/fim_provavel", "Retrospectivo. Para uso em data t, tratar como ativo ate fim_conhecido_em."),
    ("fre_*", "disponivel_em", "Menor dt_receb entre os documentos FRE observados que contem o mesmo registro (primeira_obs=1 marca essa linha)."),
    ("fre_tesouraria", "disponivel_em", "Menor dt_receb entre os FRE que trazem o mesmo registro (mesmos movimentos e quantidade final). Cada FRE traz os 3 ultimos exercicios; versoes que divergem sobre um exercicio passado ficam como linhas separadas, cada uma com a sua disponibilidade."),
    ("fre_tesouraria", "dt_fim_exercicio", "Fim do exercicio a que o saldo se refere; o saldo so existe para o modelo a partir de disponivel_em, nao de dt_fim_exercicio."),
    ("fre_tesouraria_posicao", "todas", "Posicao em tesouraria por lote declarada no FRE (so ref. 2010-2016), sem data de referencia explicita; disponivel_em como nas demais tabelas FRE."),
    ("fre_evento_acoes", "data_aprovacao", "Data do evento (AGE/RCA). O FRE e documental e tardio: para data-ex usar IPE/COTAHIST."),
    ("fre_dividendos", "dt_pagamento", "Data de pagamento declarada; pode ser posterior a dt_receb."),
    ("controle", "disponivel_em", "dt_receb do FRE; dt_composicao/dt_ult_alteracao sao datas de conteudo, nao de disponibilidade."),
    ("ipe", "disponivel_em", "Menor Data_Entrega entre as linhas do mesmo protocolo. dt_ref e a data do ato, nao a de entrega."),
    ("*", "datas", "Granularidade de dia: usar valor so em datas estritamente posteriores a disponivel_em."),
]


# ----------------------------------------------------------------------------- utilidades de banco
def ins(con, tabela, colunas, linhas):
    if not linhas:
        return
    q = f"INSERT INTO {tabela} ({','.join(colunas)}) VALUES ({','.join('?' * len(colunas))})"
    con.executemany(q, linhas)


def marcar_obsoletos(docs):
    """docs: lista de dicts com cd_cvm, dt_refer, dt_receb, id_doc.
    obsoleto_na_chegada=1 se, ate o dia do recebimento (inclusive), a empresa ja tinha recebido
    um documento com ano de DT_REFER posterior."""
    por = defaultdict(list)
    for d in docs:
        por[d["cd_cvm"]].append(d)
    for cd, lst in por.items():
        lst.sort(key=lambda d: (d["dt_receb"] or "9999", d["dt_refer"] or "", d["id_doc"]))
        i, maxref = 0, ""
        n = len(lst)
        while i < n:
            j = i
            while j < n and lst[j]["dt_receb"] == lst[i]["dt_receb"]:
                j += 1
            # a ordem das referencias e anual (FRE tem DT_REFER pontuais dentro do ano, que nao tornam o anual obsoleto)
            grupo_max = max([maxref] + [(x["dt_refer"] or "")[:4] for x in lst[i:j]])
            for x in lst[i:j]:
                x["obsoleto_na_chegada"] = 1 if (x["dt_refer"] or "")[:4] < grupo_max else 0
            maxref = grupo_max
            i = j


def marcar_versoes(docs):
    g = defaultdict(list)
    for d in docs:
        g[(d["cd_cvm"], d["dt_refer"])].append(d)
    for lst in g.values():
        mx = max(x["versao"] or 0 for x in lst)
        pr = min((x["dt_receb"] for x in lst if x["dt_receb"]), default=None)
        for x in lst:
            x["n_versoes_ref"] = len(lst)
            x["ultima_versao_ref"] = 1 if (x["versao"] or 0) == mx else 0
            x["primeira_receb_ref"] = pr


def ler_indice(tipo: str, tabela: str):
    """Indice de documentos FCA/FRE de todos os anos -> dict id_doc -> doc."""
    docs = {}
    for ano in ANOS:
        zp = zip_path(tipo, ano)
        for r in iter_csv(zp, f"{tipo}_cia_aberta_{ano}.csv"):
            idd = cd_int(r["ID_DOC"])
            cd = cd_int(r["CD_CVM"])
            if idd is None or cd is None:
                ANOM.add(tabela, "indice_sem_id_ou_cd", r.get("ID_DOC"), str(r)[:200])
                continue
            d = {
                "id_doc": idd, "cd_cvm": cd, "cnpj": s(r["CNPJ_CIA"]),
                "dt_refer": data(r["DT_REFER"], tabela, "DT_REFER", idd),
                "versao": cd_int(r["VERSAO"]),
                "dt_receb": data(r["DT_RECEB"], tabela, "DT_RECEB", idd),
                "categ_doc": s(r["CATEG_DOC"]), "link": sn(r["LINK_DOC"]), "ano_arquivo": ano,
            }
            if d["dt_receb"] is None:
                ANOM.add(tabela, "indice_sem_dt_receb", idd, d["cnpj"])
            if idd in docs:
                ANOM.add(tabela, "id_doc_repetido_no_indice", idd, f"{docs[idd]['ano_arquivo']} e {ano}")
                continue
            docs[idd] = d
    return docs


# ----------------------------------------------------------------------------- 0. entradas
def registrar_entradas(con):
    arqs = [CAD_CSV]
    for t in ("fca", "fre", "ipe"):
        for a in ANOS:
            arqs.append(zip_path(t, a))
    linhas = []
    for a in arqs:
        linhas.append((a, os.path.getsize(a), sha256_arquivo(a)))
    ins(con, "meta_entrada", ["arquivo", "bytes", "sha256"], linhas)


# ----------------------------------------------------------------------------- 1. empresa
def construir_empresa(con):
    por = {}
    mercs = defaultdict(set)
    with open(CAD_CSV, encoding="latin-1", newline="") as f:
        for r in csv.DictReader(f, delimiter=";"):
            cd = cd_int(r["CD_CVM"])
            if cd is None:
                ANOM.add("empresa", "cadastro_sem_cd_cvm", r.get("CNPJ_CIA"), r.get("DENOM_SOCIAL"))
                continue
            tm = tipo_mercado_norm(r["TP_MERC"])
            if tm:
                mercs[cd].add(tm)
            if cd in por:
                # duplicatas so diferem em TP_MERC (verificado); qualquer outra divergencia vira anomalia
                for c in ("CNPJ_CIA", "DT_CANCEL", "SIT", "SETOR_ATIV", "SIT_EMISSOR", "MOTIVO_CANCEL", "DT_REG"):
                    if s(por[cd][c]) != s(r[c]):
                        ANOM.add("empresa", f"duplicata_cd_cvm_diverge:{c}", cd, f"{por[cd][c]} | {r[c]}")
                continue
            por[cd] = r
    snap = max(
        [d for r in por.values() for d in (s(r["DT_INI_SIT"]), s(r["DT_CANCEL"]), s(r["DT_INI_SIT_EMISSOR"]), s(r["DT_REG"]), s(r["DT_INI_CATEG"])) if d]
    )
    cnpj_n = Counter(s(r["CNPJ_CIA"]) for r in por.values())
    linhas = []
    for cd, r in sorted(por.items()):
        k = f"{cd}"
        dtc = data(r["DT_CANCEL"], "empresa", "DT_CANCEL", k)
        sit = s(r["SIT"])
        sb, hold = setor_base(r["SETOR_ATIV"])
        if sit == "CANCELADA" and not dtc:
            ANOM.add("empresa", "cancelada_sem_dt_cancel", k, r["DENOM_SOCIAL"])
        if dtc and sit != "CANCELADA":
            ANOM.add("empresa", "dt_cancel_sem_situacao_cancelada", k, f"{sit} {dtc}")
        if sit == "CANCELADA" and not s(r["MOTIVO_CANCEL"]):
            ANOM.add("empresa", "cancelada_sem_motivo", k, r["DENOM_SOCIAL"])
        dreg = data(r["DT_REG"], "empresa", "DT_REG", k)
        if dtc and dreg and dtc < dreg:
            ANOM.add("empresa", "dt_cancel_anterior_a_dt_reg", k, f"{dreg} > {dtc}")
        linhas.append((
            cd, s(r["CNPJ_CIA"]), s(r["DENOM_SOCIAL"]), s(r["DENOM_COMERC"]), dreg,
            data(r["DT_CONST"], "empresa", "DT_CONST", k), dtc, s(r["MOTIVO_CANCEL"]) or None,
            motivo_cancel_grupo(r["MOTIVO_CANCEL"]) or None, sit,
            data(r["DT_INI_SIT"], "empresa", "DT_INI_SIT", k), s(r["SETOR_ATIV"]) or None, sb or None, hold,
            "|".join(sorted(mercs[cd])) or None, s(r["CATEG_REG"]) or None,
            data(r["DT_INI_CATEG"], "empresa", "DT_INI_CATEG", k),
            up(r["SIT_EMISSOR"]) or None, sit_emissor_norm(r["SIT_EMISSOR"]) or None,
            data(r["DT_INI_SIT_EMISSOR"], "empresa", "DT_INI_SIT_EMISSOR", k),
            controle_norm(r["CONTROLE_ACIONARIO"]) or None,
            s(r["UF"]) or None, s(r["MUN"]) or None, s(r["PAIS"]) or None,
            1 if cnpj_n[s(r["CNPJ_CIA"])] > 1 else 0,
            None, None, None, None, None, None, 0, 0, dtc,
        ))
    ins(con, "empresa", [
        "cd_cvm", "cnpj", "denom_social", "denom_comerc", "dt_reg", "dt_const", "dt_cancel", "motivo_cancel",
        "motivo_cancel_grupo", "sit", "dt_ini_sit", "setor_ativ", "setor_base", "setor_holding", "tp_merc",
        "categ_reg", "dt_ini_categ", "sit_emissor", "sit_emissor_norm", "dt_ini_sit_emissor",
        "controle_acionario", "uf", "municipio", "pais", "cnpj_multiplo",
        "primeira_fca_receb", "ultima_fca_receb", "primeira_fre_receb", "ultima_fre_receb",
        "primeira_ipe", "ultima_ipe", "n_ipe", "n_fato_relevante", "saida_disponivel_em"], linhas)
    con.execute("INSERT INTO meta VALUES ('cadastro_retrato_ate', ?)", (snap,))
    return {r_cd: None for r_cd in por}


# ----------------------------------------------------------------------------- 2/3. FCA
def construir_fca(con, dt_cancel_por_cd):
    docs = ler_indice("fca", "fca_documento")
    lst = list(docs.values())
    marcar_versoes(lst)
    marcar_obsoletos(lst)

    # --- geral
    geral = {}
    for ano in ANOS:
        zp = zip_path("fca", ano)
        for r in iter_csv(zp, f"fca_cia_aberta_geral_{ano}.csv"):
            idd = cd_int(r["ID_Documento"])
            d = docs.get(idd)
            if d is None:
                ANOM.add("fca_geral", "geral_sem_documento_no_indice", idd, r.get("Nome_Empresarial"))
                continue
            cd = cd_int(r["Codigo_CVM"])
            if cd != d["cd_cvm"]:
                ANOM.add("fca_geral", "cd_cvm_diverge_do_indice", idd, f"{cd} vs {d['cd_cvm']}")
            if s(r["CNPJ_Companhia"]) != d["cnpj"]:
                ANOM.add("fca_geral", "cnpj_diverge_do_indice", idd, f"{r['CNPJ_Companhia']} vs {d['cnpj']}")
            if idd in geral:
                ANOM.add("fca_geral", "geral_repetido", idd, "")
                continue
            geral[idd] = (ano, r)

    # --- valor mobiliario
    vm_por_doc = defaultdict(list)
    for ano in ANOS:
        zp = zip_path("fca", ano)
        for r in iter_csv(zp, f"fca_cia_aberta_valor_mobiliario_{ano}.csv"):
            idd = cd_int(r["ID_Documento"])
            if idd not in docs:
                ANOM.add("listagem", "vm_sem_documento_no_indice", idd, r.get("Nome_Empresarial"))
                continue
            vm_por_doc[idd].append(r)

    # fca_documento
    linhas = []
    for d in lst:
        d["tem_geral"] = 1 if d["id_doc"] in geral else 0
        d["tem_vm"] = 1 if d["id_doc"] in vm_por_doc else 0
        linhas.append((d["id_doc"], d["cd_cvm"], d["cnpj"], d["dt_refer"], d["versao"], d["dt_receb"], d["categ_doc"], d["link"],
                       d["n_versoes_ref"], d["ultima_versao_ref"], d["primeira_receb_ref"], d["obsoleto_na_chegada"],
                       d["tem_geral"], d["tem_vm"]))
    ins(con, "fca_documento", ["id_doc", "cd_cvm", "cnpj", "dt_refer", "versao", "dt_receb", "categ_doc", "link",
                               "n_versoes_ref", "ultima_versao_ref", "primeira_receb_ref", "obsoleto_na_chegada",
                               "tem_geral", "tem_valor_mobiliario"], linhas)

    # fca_geral
    gl = []
    gdocs = []
    for idd, (ano, r) in sorted(geral.items()):
        d = docs[idd]
        k = str(idd)
        sb, hold = setor_base(r["Setor_Atividade"])
        mercs = sorted({tipo_mercado_norm(v["Mercado"]) for v in vm_por_doc.get(idd, []) if s(v["Mercado"])})
        dtsit = data(r["Data_Situacao_Emissor"], "fca_geral", "Data_Situacao_Emissor", k)
        if dtsit and d["dt_receb"] and dtsit > d["dt_receb"]:
            ANOM.add("fca_geral", "dt_situacao_emissor_posterior_ao_recebimento", k, f"{dtsit} > {d['dt_receb']}")
        if not s(r["Setor_Atividade"]):
            ANOM.add("fca_geral", "setor_vazio", k, f"cd={d['cd_cvm']} ref={d['dt_refer']}")
        if not s(r["Situacao_Emissor"]):
            ANOM.add("fca_geral", "situacao_emissor_vazia", k, f"cd={d['cd_cvm']} ref={d['dt_refer']}")
        row = (
            idd, d["cd_cvm"], d["cnpj"], d["dt_refer"], d["versao"], d["dt_receb"],
            s(r["Nome_Empresarial"]), data(r["Data_Nome_Empresarial"], "fca_geral", "Data_Nome_Empresarial", k),
            sn(r["Nome_Empresarial_Anterior"]), data(r["Data_Constituicao"], "fca_geral", "Data_Constituicao", k),
            data(r["Data_Registro_CVM"], "fca_geral", "Data_Registro_CVM", k),
            sn(r["Categoria_Registro_CVM"]), data(r["Data_Categoria_Registro_CVM"], "fca_geral", "Data_Categoria", k),
            sn(r["Situacao_Registro_CVM"]), data(r["Data_Situacao_Registro_CVM"], "fca_geral", "Data_Situacao_Registro", k),
            sn(r["Pais_Origem"]), sn(r["Setor_Atividade"]), sb or None, hold, sn(r["Descricao_Atividade"]),
            up(r["Situacao_Emissor"]) or None, sit_emissor_norm(r["Situacao_Emissor"]) or None, dtsit,
            sn(r["Especie_Controle_Acionario"]), controle_norm(r["Especie_Controle_Acionario"]) or None,
            data(r["Data_Especie_Controle_Acionario"], "fca_geral", "Data_Especie_Controle", k),
            cd_int(r["Dia_Encerramento_Exercicio_Social"]), cd_int(r["Mes_Encerramento_Exercicio_Social"]),
            "|".join(mercs) or None, len(vm_por_doc.get(idd, [])),
            d["ultima_versao_ref"], d["obsoleto_na_chegada"], d["dt_receb"],
        )
        gl.append(row)
        gdocs.append(d | {"row": row})
    ins(con, "fca_geral", [
        "id_doc", "cd_cvm", "cnpj", "dt_refer", "versao", "dt_receb", "nome_empresarial", "dt_nome_empresarial",
        "nome_anterior", "dt_const", "dt_reg", "categ_registro", "dt_categ_registro", "sit_registro",
        "dt_sit_registro", "pais_origem", "setor", "setor_base", "setor_holding", "descricao_atividade",
        "sit_emissor", "sit_emissor_norm", "dt_sit_emissor", "controle", "controle_norm", "dt_controle",
        "fim_exercicio_dia", "fim_exercicio_mes", "mercados", "n_valores_mobiliarios",
        "ultima_versao_ref", "obsoleto_na_chegada", "disponivel_em"], gl)

    # --- intervalos PIT (documentos nao obsoletos, ordenados por recebimento)
    cols = con.execute("PRAGMA table_info(fca_geral)").fetchall()
    ix = {c[1]: c[0] for c in cols}
    por_cd = defaultdict(list)
    for g in gdocs:
        if not g["obsoleto_na_chegada"]:
            por_cd[g["cd_cvm"]].append(g)

    def colapsa(chave_fn, saida_fn):
        out = []
        for cd, lst2 in por_cd.items():
            lst2.sort(key=lambda g: (g["dt_receb"] or "9999", g["dt_refer"] or "", g["id_doc"]))
            atual = None
            for g in lst2:
                st = chave_fn(g["row"], ix)
                if atual is None or st != atual["st"]:
                    if atual is not None:
                        atual["fim"] = g["dt_receb"]
                    atual = {"cd": cd, "ini": g["dt_receb"], "fim": None, "st": st, "id": g["id_doc"], "n": 1, "uc": g["dt_receb"], "row": g["row"]}
                    out.append(atual)
                else:
                    atual["n"] += 1
                    atual["uc"] = g["dt_receb"]
        # descarta intervalos de duracao zero
        return [o for o in out if not (o["fim"] is not None and o["fim"] <= o["ini"])]

    def v(row, ix, c):
        return row[ix[c]]

    ger = colapsa(lambda r, ix: tuple(v(r, ix, c) for c in ("setor", "sit_emissor_norm", "dt_sit_emissor", "controle_norm", "categ_registro", "sit_registro", "mercados")), None)
    ins(con, "fca_geral_pit", ["cd_cvm", "disp_ini", "disp_fim", "setor", "setor_base", "setor_holding", "sit_emissor_norm",
                               "dt_sit_emissor", "controle_norm", "categ_registro", "sit_registro", "mercados",
                               "id_doc_ini", "n_docs", "ultima_confirmacao"],
        [(o["cd"], o["ini"], o["fim"], v(o["row"], ix, "setor"), v(o["row"], ix, "setor_base"), v(o["row"], ix, "setor_holding"),
          v(o["row"], ix, "sit_emissor_norm"), v(o["row"], ix, "dt_sit_emissor"), v(o["row"], ix, "controle_norm"),
          v(o["row"], ix, "categ_registro"), v(o["row"], ix, "sit_registro"), v(o["row"], ix, "mercados"),
          o["id"], o["n"], o["uc"]) for o in ger])
    st = colapsa(lambda r, ix: (v(r, ix, "setor"),), None)
    ins(con, "setor_pit", ["cd_cvm", "disp_ini", "disp_fim", "setor", "setor_base", "setor_holding", "id_doc_ini"],
        [(o["cd"], o["ini"], o["fim"], v(o["row"], ix, "setor"), v(o["row"], ix, "setor_base"), v(o["row"], ix, "setor_holding"), o["id"]) for o in st])
    se = colapsa(lambda r, ix: (v(r, ix, "sit_emissor_norm"), v(r, ix, "dt_sit_emissor")), None)
    ins(con, "sit_emissor_pit", ["cd_cvm", "disp_ini", "disp_fim", "sit_emissor_norm", "dt_sit_emissor", "id_doc_ini"],
        [(o["cd"], o["ini"], o["fim"], v(o["row"], ix, "sit_emissor_norm"), v(o["row"], ix, "dt_sit_emissor"), o["id"]) for o in se])

    # --- listagem
    ll = []
    linhas_tk = []  # para o consolidado
    for idd, rs in sorted(vm_por_doc.items()):
        d = docs[idd]
        for r in rs:
            k = f"{idd}"
            vmn = s(r["Valor_Mobiliario"])
            tt = tipo_titulo(vmn, r["Sigla_Classe_Acao_Preferencial"])
            eq = 1 if vmn in VM_EQUITY else 0
            tk, fmt = ticker_norm(r["Codigo_Negociacao"])
            comp = s(r["Composicao_BDR_Unit"])
            uon, upn, ust = parse_unit(comp) if comp else (None, None, "vazio")
            if ust in ("ok", "parcial") and (uon is None) != (upn is None):
                uon, upn = (uon or 0), (upn or 0)  # composicao so cita uma classe de acao: a outra e zero
            unit_prov = 1 if (tt in ("UNIT", "CDVM") or (eq and tk and re.search(r"11$", tk) and tt not in ("BONUS", "BDR"))) else 0
            if tk is None and fmt == "vazio":
                tk_raw = None
            else:
                tk_raw = s(r["Codigo_Negociacao"])
            if fmt == "invalido":
                ANOM.add("listagem", "ticker_formato_invalido", k, f"{tk_raw!r} ({vmn}, cd={d['cd_cvm']})")
            row = (
                idd, d["cd_cvm"], d["cnpj"], d["dt_refer"], d["versao"], d["dt_receb"], vmn, tt, eq,
                sn(r["Sigla_Classe_Acao_Preferencial"]), sn(r["Classe_Acao_Preferencial"]),
                tk_raw, tk if fmt in ("padrao", "sufixo_letra") else None, fmt,
                unit_prov, comp or None, uon, upn, ust,
                tipo_mercado_norm(r["Mercado"]) or None, sn(r["Sigla_Entidade_Administradora"]), sn(r["Segmento"]),
                data(r["Data_Inicio_Negociacao"], "listagem", "Data_Inicio_Negociacao", k),
                data(r["Data_Fim_Negociacao"], "listagem", "Data_Fim_Negociacao", k),
                data(r["Data_Inicio_Listagem"], "listagem", "Data_Inicio_Listagem", k),
                data(r["Data_Fim_Listagem"], "listagem", "Data_Fim_Listagem", k),
                d["obsoleto_na_chegada"], d["dt_receb"],
            )
            if row[22] and row[23] and row[23] < row[22]:
                ANOM.add("listagem", "fim_negociacao_anterior_ao_inicio", k, f"{tk_raw} {row[22]}..{row[23]}")
            ll.append(row)
    ins(con, "listagem", [
        "id_doc", "cd_cvm", "cnpj", "dt_refer", "versao", "dt_receb", "valor_mobiliario", "tipo_titulo", "equity_like",
        "sigla_classe", "classe_pn", "ticker_raw", "ticker", "ticker_formato", "unit_provavel", "composicao_raw",
        "unit_on", "unit_pn", "unit_parse", "mercado", "entidade_adm", "segmento", "dt_ini_negociacao",
        "dt_fim_negociacao", "dt_ini_listagem", "dt_fim_listagem", "obsoleto_na_chegada", "disponivel_em"], ll)
    return docs


# ----------------------------------------------------------------------------- tickers consolidados
def construir_tickers(con):
    """ticker -> cd_cvm com intervalos. Episodios = corridas consecutivas de documentos (nao obsoletos,
    com valor mobiliario) em que a empresa lista o ticker."""
    cancel = dict(con.execute("SELECT cd_cvm, dt_cancel FROM empresa"))
    cnpj_de = dict(con.execute("SELECT cd_cvm, cnpj FROM empresa"))
    # documentos (nao obsoletos) em que a empresa lista ao menos um ticker valido de titulo de capital:
    # so eles sao observacoes de presenca/ausencia (FCA anteriores a 2018 nao trazem ticker)
    tk_por_doc = defaultdict(lambda: defaultdict(list))  # cd -> id_doc -> linhas
    for r in con.execute(
            "SELECT cd_cvm, id_doc, ticker, tipo_titulo, mercado, segmento, dt_ini_negociacao, dt_fim_negociacao, unit_on, unit_pn, dt_refer "
            "FROM listagem WHERE equity_like=1 AND ticker IS NOT NULL AND obsoleto_na_chegada=0"):
        tk_por_doc[r[0]][r[1]].append(r)
    docs = defaultdict(list)
    for idd, cd, ref, rec in con.execute(
            "SELECT id_doc, cd_cvm, dt_refer, dt_receb FROM fca_documento WHERE tem_valor_mobiliario=1 AND obsoleto_na_chegada=0"):
        if idd in tk_por_doc[cd]:
            docs[cd].append((rec or "9999", ref or "", idd))
    for lst in docs.values():
        lst.sort()
    saida = []
    for cd, dlist in docs.items():
        todos = defaultdict(set)  # ticker -> ids de docs
        for _, _, idd in dlist:
            for r in tk_por_doc[cd].get(idd, []):
                todos[r[2]].add(idd)
        for tk, ids in todos.items():
            # corridas de documentos que listam o ticker; lacunas de 1 documento sao omissoes pontuais
            n = len(dlist)
            pres = [idd in ids for (_, _, idd) in dlist]
            corridas, i = [], 0
            while i < n:
                if not pres[i]:
                    i += 1
                    continue
                j, lac = i, 0
                raiz = tk[:4]
                while True:
                    while j + 1 < n and pres[j + 1]:
                        j += 1
                    if j + 2 < n and pres[j + 2]:  # lacuna de 1 documento: omissao pontual
                        lac += 1
                        j += 2
                        continue
                    if j + 3 < n and pres[j + 3] and all(
                            any(x[2][:4] == raiz for x in tk_por_doc[cd].get(dlist[g][2], [])) for g in (j + 1, j + 2)):
                        lac += 2  # lacuna de 2 documentos em que a empresa segue listando outros titulos da mesma raiz
                        j += 3
                        continue
                    break
                corridas.append((i, j, lac))
                i = j + 1
            for i0, i1, lac in corridas:
                rows = [r for k in range(i0, i1 + 1) for r in tk_por_doc[cd].get(dlist[k][2], []) if r[2] == tk]
                rec0, ref0, _ = dlist[i0]
                recN, refN, _ = dlist[i1]
                ini_bruto = min([r[6] for r in rows if r[6]], default=None)
                ini_ok = min([r[6] for r in rows if r[6] and r[6] not in INI_PLACEHOLDER and not r[6].endswith("-01-01")], default=None)
                fim_decl = max([r[7] for r in rows if r[7]], default=None)
                ausente = dlist[i1 + 1][0] if i1 + 1 < n else None
                incerto = 0
                if fim_decl and fim_decl >= (ini_ok or ini_bruto or "0000"):
                    recs_fim = [dlist[k][0] for k in range(i0, i1 + 1)
                                if any(r[7] for r in tk_por_doc[cd].get(dlist[k][2], []) if r[2] == tk)]
                    fim_prov, fim_cn, fonte = fim_decl, min(recs_fim), "declarado"
                elif ausente:
                    fim_prov, fim_cn, fonte = ausente, ausente, "ausencia"
                    incerto = 1 if i1 + 1 == n - 1 else 0
                elif cancel.get(cd):
                    fim_prov, fim_cn, fonte = cancel[cd], max(cancel[cd], recN), "cancelamento"
                else:
                    fim_prov, fim_cn, fonte = None, None, "aberto"
                tipos = sorted({r[3] for r in rows})
                merc = sorted({r[4] for r in rows if r[4]})
                segs = sorted({r[5] for r in rows if r[5]})
                uon = [r[8] for r in rows if r[8] is not None]
                upn = [r[9] for r in rows if r[9] is not None]
                if ini_ok:
                    valido_de, vfonte = ini_ok, "declarado"
                else:
                    valido_de, vfonte = rec0, ("placeholder_descartado" if ini_bruto else "conhecido_desde")
                saida.append((tk, cd, cnpj_de.get(cd), "|".join(tipos), "|".join(merc) or None, "|".join(segs) or None,
                              valido_de, vfonte, ini_bruto, rec0, recN, fim_decl, fim_prov, fim_cn, fonte, incerto,
                              i1 - i0 + 1, lac, ref0, refN, uon[-1] if uon else None, upn[-1] if upn else None))
    ins(con, "ticker_intervalo", ["ticker", "cd_cvm", "cnpj", "tipos", "mercados", "segmentos", "valido_de", "valido_de_fonte",
                                  "ini_declarado_bruto", "conhecido_desde", "confirmado_ate", "fim_declarado", "fim_provavel",
                                  "fim_conhecido_em", "fim_fonte", "fim_incerto", "n_docs", "n_lacunas", "primeiro_dt_refer",
                                  "ultimo_dt_refer", "unit_on", "unit_pn"], saida)

    # conflitos: mesmo ticker, empresas diferentes, intervalos sobrepostos
    por_tk = defaultdict(list)
    for r in con.execute("SELECT ticker, cd_cvm, valido_de, fim_provavel, confirmado_ate, fim_declarado FROM ticker_intervalo"):
        por_tk[r[0]].append(r)
    conf = []
    FUTURO = "9999-12-31"
    for tk, lst in por_tk.items():
        for i in range(len(lst)):
            for j in range(i + 1, len(lst)):
                a, b = lst[i], lst[j]
                if a[1] == b[1]:
                    continue
                ia, fa = a[2], a[3] or FUTURO
                ib, fb = b[2], b[3] or FUTURO
                ini, fim = max(ia, ib), min(fa, fb)
                if ini > fim:
                    continue
                dias = dias_entre(ini, fim) if fim != FUTURO else dias_entre(ini, "2026-11-02")
                # versao estrita: fim = fim declarado ou ultimo documento que lista
                fas, fbs = (a[5] or a[4]), (b[5] or b[4])
                ini_s, fim_s = max(ia, ib), min(fas, fbs)
                estrita = 1 if ini_s <= fim_s else 0
                tipo = "sobreposicao_curta" if dias <= 366 else "sobreposicao_longa"
                conf.append((tk, a[1], b[1], ia, a[3], ib, b[3], dias, estrita, tipo))
    ins(con, "ticker_conflito", ["ticker", "cd_cvm_a", "cd_cvm_b", "ini_a", "fim_a", "ini_b", "fim_b",
                                 "dias_sobreposicao", "sobreposicao_estrita", "tipo"], conf)


# ----------------------------------------------------------------------------- 4-7. FRE
def construir_fre(con):
    docs = ler_indice("fre", "fre_documento")
    lst = list(docs.values())
    marcar_versoes(lst)
    marcar_obsoletos(lst)
    ins(con, "fre_documento", ["id_doc", "cd_cvm", "cnpj", "dt_refer", "versao", "dt_receb", "categ_doc", "link",
                               "n_versoes_ref", "ultima_versao_ref", "primeira_receb_ref", "obsoleto_na_chegada"],
        [(d["id_doc"], d["cd_cvm"], d["cnpj"], d["dt_refer"], d["versao"], d["dt_receb"], d["categ_doc"], d["link"],
          d["n_versoes_ref"], d["ultima_versao_ref"], d["primeira_receb_ref"], d["obsoleto_na_chegada"]) for d in lst])

    def doc_de(r, campo, tabela):
        idd = cd_int(r["ID_Documento"])
        d = docs.get(idd)
        if d is None:
            ANOM.add(tabela, "linha_sem_documento_no_indice", idd, r.get("Nome_Companhia"))
        return d

    def membro(ano, t):
        return f"fre_cia_aberta_{t}_{ano}.csv"

    def dedup_obs(rows, idx_chave, idx_receb, idx_doc, idx_disp, idx_prim, idx_n):
        """preenche disponivel_em (menor dt_receb por chave), primeira_obs e n_docs."""
        menor = {}
        docs_k = defaultdict(set)
        for r in rows:
            k, rec = r[idx_chave], r[idx_receb] or "9999"
            if k not in menor or (rec, r[idx_doc]) < menor[k]:
                menor[k] = (rec, r[idx_doc])
            docs_k[k].add(r[idx_doc])
        out = []
        for r in rows:
            k = r[idx_chave]
            r = list(r)
            m = menor[k]
            r[idx_disp] = None if m[0] == "9999" else m[0]
            r[idx_prim] = 1 if (r[idx_doc] == m[1]) else 0
            r[idx_n] = len(docs_k[k])
            out.append(tuple(r))
        return out

    # ---- eventos de acoes
    tipo_map = {"DESDOBRAMENTO": "SPLIT", "GRUPAMENTO": "REVERSE_SPLIT", "BONIFICACAO": "BONUS"}
    ev = []
    ev_cls = []
    classes = defaultdict(list)
    for ano in ANOS:
        zp = zip_path("fre", ano)
        nm = membro(ano, "capital_social_desdobramento_classe_acao")
        if nm in membros_zip(zp):
            for r in iter_csv(zp, nm):
                idd = cd_int(r["ID_Documento"])
                classes[(idd, cd_int(r["ID_Capital_Social_Desdobramento"]))].append(r)
    for ano in ANOS:
        zp = zip_path("fre", ano)
        nm = membro(ano, "capital_social_desdobramento")
        if nm not in membros_zip(zp):
            continue
        for r in iter_csv(zp, nm):
            d = doc_de(r, "", "fre_evento_acoes")
            if d is None:
                continue
            ide = cd_int(r["ID_Capital_Social_Desdobramento"])
            k = f"{d['id_doc']}/{ide}"
            da = data(r["Data_Aprovacao"], "fre_evento_acoes", "Data_Aprovacao", k)
            tp = s(r["Tipo_Evento"])
            tn = tipo_map.get(up(tp), "OUTRO")
            oa, pa, ta = (num(r["Quantidade_Acoes_Ordinarias_Antes_Aprovacao"]), num(r["Quantidade_Acoes_Preferenciais_Antes_Aprovacao"]),
                          num(r["Quantidade_Total_Acoes_Antes_Aprovacao"]))
            od, pd_, td = (num(r["Quantidade_Acoes_Ordinarias_Depois_Aprovacao"]), num(r["Quantidade_Acoes_Preferenciais_Depois_Aprovacao"]),
                           num(r["Quantidade_Total_Acoes_Depois_Aprovacao"]))

            def razao(a, b):
                return (b / a) if (a and b is not None and a > 0) else None
            rt, ro, rp = razao(ta, td), razao(oa, od), razao(pa, pd_)
            cons = None
            if rt is not None:
                if tn == "SPLIT" or tn == "BONUS":
                    cons = 1 if rt > 1.0000001 else 0
                elif tn == "REVERSE_SPLIT":
                    cons = 1 if rt < 0.9999999 else 0
                if cons == 0:
                    ANOM.add("fre_evento_acoes", f"razao_incoerente_com_tipo:{tn}", k, f"cd={d['cd_cvm']} {da} {tp} {ta}->{td}")
            else:
                ANOM.add("fre_evento_acoes", "sem_razao_calculavel", k, f"cd={d['cd_cvm']} {da} {tp} {ta}->{td}")
            if da and d["dt_receb"] and da > d["dt_receb"]:
                ANOM.add("fre_evento_acoes", "aprovacao_posterior_ao_recebimento", k, f"cd={d['cd_cvm']} aprov {da} > receb {d['dt_receb']}")
            chave = "|".join(str(x) for x in (d["cd_cvm"], da, tn, oa, pa, ta, od, pd_, td))
            ev.append([d["id_doc"], ide, d["cd_cvm"], d["cnpj"], d["dt_refer"], d["versao"], d["dt_receb"], da, tp, tn,
                       oa, pa, ta, od, pd_, td, ro, rp, rt, cons, chave, None, None, None])
            for c in classes.get((d["id_doc"], ide), []):
                a, b = num(c["Quantidade_Acoes_Antes_Aprovacao"]), num(c["Quantidade_Acoes_Depois_Aprovacao"])
                cl = s(c["Tipo_Classe_Acao_Preferencial"])
                ev_cls.append((d["id_doc"], ide, d["cd_cvm"], cl, norm_classe(cl), a, b, razao(a, b), chave))
    ev = dedup_obs(ev, 20, 6, 0, 21, 22, 23)
    ins(con, "fre_evento_acoes", ["id_doc", "id_evento", "cd_cvm", "cnpj", "dt_refer", "versao", "dt_receb", "data_aprovacao",
                                  "tipo_evento", "tipo_norm", "on_antes", "pn_antes", "total_antes", "on_depois", "pn_depois",
                                  "total_depois", "razao_on", "razao_pn", "razao_total", "razao_consistente", "chave_evento",
                                  "disponivel_em", "primeira_obs", "n_docs"], ev)
    ins(con, "fre_evento_acoes_classe", ["id_doc", "id_evento", "cd_cvm", "classe", "classe_norm", "qtd_antes", "qtd_depois",
                                         "razao", "chave_evento"], ev_cls)

    # ---- dividendos
    ex, dv = [], []
    for ano in ANOS:
        zp = zip_path("fre", ano)
        nms = membros_zip(zp)
        nm = membro(ano, "distribuicao_dividendos")
        if nm in nms:
            for r in iter_csv(zp, nm):
                d = doc_de(r, "", "fre_dividendos_exercicio")
                if d is None:
                    continue
                k = str(d["id_doc"])
                di = data(r["Data_Inicio_Exercicio_Social"], "fre_dividendos_exercicio", "Data_Inicio_Exercicio", k)
                df = data(r["Data_Fim_Exercicio_Social"], "fre_dividendos_exercicio", "Data_Fim_Exercicio", k)
                v = [num(r[c]) for c in ("Lucro_Liquido_Ajustado", "Taxa_Retorno_Patrimonio_Liquido_Emissor", "Lucro_Liquido_Retido",
                                         "Dividendo_Distribuido_Lucro_Liquido_Ajustado", "Dividendo_Distribuido_Total")]
                da = data(r["Data_Aprovacao_Retencao"], "fre_dividendos_exercicio", "Data_Aprovacao_Retencao", k)
                chave = "|".join(str(x) for x in [d["cd_cvm"], di, df] + v + [da])
                ex.append([d["id_doc"], d["cd_cvm"], d["cnpj"], d["dt_refer"], d["versao"], d["dt_receb"], di, df, *v, da, chave, None, None, None])
        nm = membro(ano, "distribuicao_dividendos_classe_acao")
        if nm in nms:
            for r in iter_csv(zp, nm):
                d = doc_de(r, "", "fre_dividendos")
                if d is None:
                    continue
                k = str(d["id_doc"])
                di = data(r["Data_Inicio_Exercicio_Social"], "fre_dividendos", "Data_Inicio_Exercicio", k)
                df = data(r["Data_Fim_Exercicio_Social"], "fre_dividendos", "Data_Fim_Exercicio", k)
                dp = data(r["Data_Pagamento_Dividendo"], "fre_dividendos", "Data_Pagamento", k)
                tipo = s(r["Dividendo_Distribuido"])
                m = num(r["Montante"])
                cl = s(r["Classe_Acao"])
                chave = "|".join(str(x) for x in (d["cd_cvm"], di, df, s(r["Especie_Acao"]), cl, tipo, m, dp))
                dv.append([d["id_doc"], d["cd_cvm"], d["cnpj"], d["dt_refer"], d["versao"], d["dt_receb"], di, df,
                           s(r["Especie_Acao"]) or None, cl or None, norm_classe(cl) if cl else None, tipo or None,
                           tipo_provento(tipo), m, dp, chave, None, None, None])
    ex = dedup_obs(ex, 14, 5, 0, 15, 16, 17)
    ins(con, "fre_dividendos_exercicio", ["id_doc", "cd_cvm", "cnpj", "dt_refer", "versao", "dt_receb", "dt_ini_exercicio", "dt_fim_exercicio",
                                          "lucro_liquido_ajustado", "roe_pct", "lucro_retido", "payout_pct", "dividendo_total",
                                          "dt_aprov_retencao", "chave", "disponivel_em", "primeira_obs", "n_docs"], ex)
    dv = dedup_obs(dv, 15, 5, 0, 16, 17, 18)
    ins(con, "fre_dividendos", ["id_doc", "cd_cvm", "cnpj", "dt_refer", "versao", "dt_receb", "dt_ini_exercicio", "dt_fim_exercicio",
                                "especie_acao", "classe_acao", "classe_norm", "tipo_provento", "tipo_norm", "montante",
                                "dt_pagamento", "chave", "disponivel_em", "primeira_obs", "n_docs"], dv)

    # ---- capital
    cap, cap_tot = [], []
    for ano in ANOS:
        zp = zip_path("fre", ano)
        nms = membros_zip(zp)
        pais = {}
        nm = membro(ano, "capital_social")
        if nm in nms:
            for r in iter_csv(zp, nm):
                d = doc_de(r, "", "fre_capital_total")
                if d is None:
                    continue
                idc = cd_int(r["ID_Capital_Social"])
                k = f"{d['id_doc']}/{idc}"
                da = data(r["Data_Autorizacao_Aprovacao"], "fre_capital_total", "Data_Autorizacao_Aprovacao", k)
                tc = s(r["Tipo_Capital"])
                qo, qp, qt = num(r["Quantidade_Acoes_Ordinarias"]), num(r["Quantidade_Acoes_Preferenciais"]), num(r["Quantidade_Total_Acoes"])
                vc = num(r["Valor_Capital"])
                pais[(d["id_doc"], idc)] = (tc, da)
                if qt is not None and qo is not None and qp is not None and abs((qo + qp) - qt) > 0.5:
                    ANOM.add("fre_capital_total", "on_mais_pn_diferente_do_total", k, f"cd={d['cd_cvm']} {tc} {qo}+{qp}!={qt}")
                chave = "|".join(str(x) for x in (d["cd_cvm"], tc, da, vc, qo, qp, qt))
                cap_tot.append([d["id_doc"], d["cd_cvm"], d["cnpj"], d["dt_refer"], d["versao"], d["dt_receb"], idc, tc, da, vc,
                                qo, qp, qt, chave, None, None, None])
        nm = membro(ano, "capital_social_classe_acao")
        if nm in nms:
            for r in iter_csv(zp, nm):
                d = doc_de(r, "", "fre_capital")
                if d is None:
                    continue
                idc = cd_int(r["ID_Capital_Social"])
                tc, da = pais.get((d["id_doc"], idc), (None, None))
                if tc is None:
                    ANOM.add("fre_capital", "classe_sem_capital_social_pai", f"{d['id_doc']}/{idc}", f"cd={d['cd_cvm']}")
                cl = s(r["Tipo_Classe_Acao_Preferencial"])
                q = num(r["Quantidade_Acoes"])
                chave = "|".join(str(x) for x in (d["cd_cvm"], tc, da, cl, q))
                cap.append([d["id_doc"], d["cd_cvm"], d["cnpj"], d["dt_refer"], d["versao"], d["dt_receb"], idc, tc, da, cl,
                            norm_classe(cl), q, chave, None, None, None])
    cap = dedup_obs(cap, 12, 5, 0, 13, 14, 15)
    cap_tot = dedup_obs(cap_tot, 13, 5, 0, 14, 15, 16)
    ins(con, "fre_capital", ["id_doc", "cd_cvm", "cnpj", "dt_refer", "versao", "dt_receb", "id_capital", "tipo_capital", "dt_aprovacao",
                             "classe", "classe_norm", "quantidade", "chave", "disponivel_em", "primeira_obs", "n_docs"], cap)
    ins(con, "fre_capital_total", ["id_doc", "cd_cvm", "cnpj", "dt_refer", "versao", "dt_receb", "id_capital", "tipo_capital",
                                   "dt_aprovacao", "valor_capital", "qtd_on", "qtd_pn", "qtd_total", "chave", "disponivel_em",
                                   "primeira_obs", "n_docs"], cap_tot)

    # ---- tesouraria (movimentacao por exercicio social; cada FRE traz os 3 ultimos exercicios)
    tes, pos = [], []
    for ano in ANOS:
        zp = zip_path("fre", ano)
        nms = membros_zip(zp)
        nm = membro(ano, "valor_mobiliario_tesouraria_movimentacao")
        if nm in nms:
            for r in iter_csv(zp, nm):
                if up(r["Valor_Mobiliario"]) != "ACOES":
                    continue
                d = doc_de(r, "", "fre_tesouraria")
                if d is None:
                    continue
                k = f"{d['id_doc']}"
                di = data(r["Data_Inicio_Exercicio_Social"], "fre_tesouraria", "Data_Inicio_Exercicio_Social", k)
                df = data(r["Data_Fim_Exercicio_Social"], "fre_tesouraria", "Data_Fim_Exercicio_Social", k)
                esp, cl = s(r["Especie_Acao"]), s(r["Tipo_Classe_Acao_Preferencial"])
                cn = norm_classe(cl) if cl else norm_classe(esp)
                qi, qa, ql, qc, qf = (num(r["Quantidade_Inicial"]), num(r["Quantidade_Adquirida"]), num(r["Quantidade_Alienada"]),
                                      num(r["Quantidade_Cancelada"]), num(r["Quantidade_Final"]))
                dif = ok = None
                if qi is not None and qf is not None:
                    dif = qf - (qi + (qa or 0) - (ql or 0) - (qc or 0))
                    ok = 1 if abs(dif) <= 0.5 else 0
                    if ok == 0:
                        ANOM.add("fre_tesouraria", "final_diferente_de_inicial_mais_movimentos", f"{d['id_doc']}/{df}/{cn}",
                                 f"cd={d['cd_cvm']} ini={qi} +{qa} -{ql} -{qc} != fin={qf}")
                elif qf is None:
                    ANOM.add("fre_tesouraria", "quantidade_final_ausente", f"{d['id_doc']}/{df}/{cn}", f"cd={d['cd_cvm']}")
                pc = num(r["Percentual_Relacao_Valores_Mobiliarios_Circulacao"])
                desc = s(r["Descricao_Valor_Mobiliario"])
                chave = "|".join(str(x) for x in (d["cd_cvm"], di, df, esp, cl, desc, qi, qa, ql, qc, qf))
                tes.append([d["id_doc"], d["cd_cvm"], d["cnpj"], d["dt_refer"], d["versao"], d["dt_receb"], di, df, esp, cl, cn, desc,
                            qi, qa, ql, qc, qf, pc, dif, ok, chave, None, None, None])
        nm = membro(ano, "valor_mobiliario_tesouraria_ultimo_exercicio")
        if nm in nms:
            for r in iter_csv(zp, nm):
                if up(r["Valor_Mobiliario"]) != "ACOES":
                    continue
                d = doc_de(r, "", "fre_tesouraria_posicao")
                if d is None:
                    continue
                esp, cl = s(r["Especie_Acao"]), s(r["Tipo_Classe_Acao_Preferencial"])
                cn = norm_classe(cl) if cl else norm_classe(esp)
                q, pm = num(r["Quantidade_Valor_Mobiliario"]), num(r["Valor_Preco_Medio"])
                da = data(r["Data_Aquisicao"], "fre_tesouraria_posicao", "Data_Aquisicao", str(d["id_doc"]))
                pc = num(r["Percentual_Circulacao"])
                desc = s(r["Descricao_Valor_Mobiliario"])
                chave = "|".join(str(x) for x in (d["cd_cvm"], esp, cl, desc, q, pm, da))
                pos.append([d["id_doc"], d["cd_cvm"], d["cnpj"], d["dt_refer"], d["versao"], d["dt_receb"], esp, cl, cn, desc,
                            q, pm, da, pc, chave, None, None, None])
    tes = dedup_obs(tes, 20, 5, 0, 21, 22, 23)
    pos = dedup_obs(pos, 14, 5, 0, 15, 16, 17)
    ins(con, "fre_tesouraria", ["id_doc", "cd_cvm", "cnpj", "dt_refer", "versao", "dt_receb", "dt_ini_exercicio", "dt_fim_exercicio",
                                "especie_acao", "classe_acao", "classe_norm", "descricao", "qtd_inicial", "qtd_adquirida",
                                "qtd_alienada", "qtd_cancelada", "qtd_final", "pct_circulacao", "cadeia_dif", "cadeia_ok",
                                "chave", "disponivel_em", "primeira_obs", "n_docs"], tes)
    ins(con, "fre_tesouraria_posicao", ["id_doc", "cd_cvm", "cnpj", "dt_refer", "versao", "dt_receb", "especie_acao", "classe_acao",
                                        "classe_norm", "descricao", "quantidade", "preco_medio", "dt_aquisicao", "pct_circulacao",
                                        "chave", "disponivel_em", "primeira_obs", "n_docs"], pos)

    # ---- controle (posicao_acionaria)
    # ID_Acionista_Relacionado aponta para o acionista "pai" na cadeia de controle; os percentuais de quem tem pai
    # sao relativos ao pai, nao a companhia. nivel=0: acionista direto da companhia.
    resumo = {}
    for ano in ANOS:
        zp = zip_path("fre", ano)
        nm = membro(ano, "posicao_acionaria")
        if nm not in membros_zip(zp):
            continue
        por_doc = defaultdict(list)
        for r in iter_csv(zp, nm):
            d = doc_de(r, "", "controle")
            if d is None:
                continue
            por_doc[d["id_doc"]].append((d, r))
        buf = []
        for idd, rs_ in por_doc.items():
            d = rs_[0][0]
            pai = {}
            for _, r in rs_:
                ia, ir = cd_int(r["ID_Acionista"]), cd_int(r["ID_Acionista_Relacionado"])
                if ia is not None and ia not in pai:
                    pai[ia] = ir

            def nivel(ia, ir):
                n, vistos = 0, set()
                while ir is not None and ir not in vistos:
                    n += 1
                    vistos.add(ir)
                    ir = pai.get(ir)
                return n
            rs = resumo.setdefault(idd, [d, 0, 0, 0.0, 0.0])
            for _, r in rs_:
                ctrl = 1 if up(r["Acionista_Controlador"]) in ("S", "SIM") else 0
                acordo = 1 if up(r["Participante_Acordo_Acionistas"]) in ("S", "SIM") else 0
                ia, ir = cd_int(r["ID_Acionista"]), cd_int(r["ID_Acionista_Relacionado"])
                niv = nivel(ia, ir)
                agregado = (not s(r["Tipo_Pessoa_Acionista"])) and not ctrl
                if not agregado and niv == 0:
                    rs[1] += 1
                if ctrl and niv == 0:
                    rs[2] += 1
                    rs[3] += num(r["Percentual_Acao_Ordinaria_Circulacao"]) or 0.0
                    rs[4] += num(r["Percentual_Total_Acoes_Circulacao"]) or 0.0
                if not (ctrl or acordo):
                    continue
                k = f"{idd}"
                buf.append((
                    idd, d["cd_cvm"], d["cnpj"], d["dt_refer"], d["versao"], d["dt_receb"], ia, s(r["Acionista"]),
                    sn(r["Tipo_Pessoa_Acionista"]), sn(r["CPF_CNPJ_Acionista"]), ir,
                    sn(r["Acionista_Relacionado"]), sn(r["CPF_CNPJ_Acionista_Relacionado"]), niv,
                    num(r["Quantidade_Acao_Ordinaria_Circulacao"]), num(r["Percentual_Acao_Ordinaria_Circulacao"]),
                    num(r["Quantidade_Acao_Preferencial_Circulacao"]), num(r["Percentual_Acao_Preferencial_Circulacao"]),
                    num(r["Quantidade_Total_Acoes_Circulacao"]), num(r["Percentual_Total_Acoes_Circulacao"]),
                    sn(r["Nacionalidade"]), sn(r["Sigla_UF"]), sn(r["Residente_Exterior"]),
                    data(r["Data_Composicao_Capital_Social"], "controle", "Data_Composicao_Capital_Social", k),
                    data(r["Data_Ultima_Alteracao"], "controle", "Data_Ultima_Alteracao", k),
                    ctrl, acordo, d["dt_receb"],
                ))
        ins(con, "controle", [
            "id_doc", "cd_cvm", "cnpj", "dt_refer", "versao", "dt_receb", "id_acionista", "acionista", "tipo_pessoa", "cpf_cnpj",
            "id_relacionado", "acionista_relacionado", "cpf_cnpj_relacionado", "nivel", "qtd_on", "pct_on", "qtd_pn", "pct_pn",
            "qtd_total", "pct_total", "nacionalidade", "uf", "residente_exterior", "dt_composicao", "dt_ult_alteracao",
            "controlador", "acordo_acionistas", "disponivel_em"], buf)
    linhas = []
    for idd, (d, n_ac, n_ct, so, st) in resumo.items():
        if so > 100.5 or st > 100.5:
            ANOM.add("controle", "soma_pct_controladores_diretos_acima_de_100", idd, f"cd={d['cd_cvm']} ref={d['dt_refer']} on={so:.2f} total={st:.2f}")
        linhas.append((idd, d["cd_cvm"], d["dt_refer"], d["versao"], d["dt_receb"], n_ac, n_ct, round(so, 4), round(st, 4),
                       1 if n_ct else 0, d["obsoleto_na_chegada"]))
    ins(con, "controle_resumo", ["id_doc", "cd_cvm", "dt_refer", "versao", "dt_receb", "n_acionistas", "n_controladores",
                                 "soma_pct_on_ctrl", "soma_pct_total_ctrl", "tem_controlador", "obsoleto_na_chegada"], linhas)
    # intervalos de vigencia do estado de controle conhecido
    pc = defaultdict(list)
    for idd, (d, *_r) in resumo.items():
        if not d["obsoleto_na_chegada"]:
            pc[d["cd_cvm"]].append((d["dt_receb"] or "9999", d["dt_refer"] or "", idd))
    out = []
    for cd, lst2 in pc.items():
        lst2.sort()
        for i, (rec, ref, idd) in enumerate(lst2):
            fim = lst2[i + 1][0] if i + 1 < len(lst2) else None
            if fim is not None and fim <= rec:
                continue
            out.append((cd, idd, ref, rec, fim))
    ins(con, "controle_pit", ["cd_cvm", "id_doc", "dt_refer", "disp_ini", "disp_fim"], out)
    return docs


def norm_classe(t: str) -> str:
    u = up(t)
    m = re.match(r"^(PREFERENCIAL|ORDINARIA)\s+CLASSE\s+([A-Z]+)$", u)
    if m:
        return ("PN" if m.group(1) == "PREFERENCIAL" else "ON") + m.group(2)
    if u.startswith("PREFERENCIAL"):
        return "PN"
    if u.startswith("ORDINARIA"):
        return "ON"
    return u or ""


def tipo_provento(t: str) -> str:
    u = up(t)
    if "JUROS" in u:
        return "JCP"
    if "OBRIGATORIO" in u:
        return "DIV_OBRIGATORIO"
    if "PRIORITARIO MINIMO" in u:
        return "DIV_PRIORITARIO_MINIMO"
    if "PRIORITARIO FIXO" in u:
        return "DIV_PRIORITARIO_FIXO"
    if u == "OUTROS":
        return "OUTROS"
    return u or ""


# ----------------------------------------------------------------------------- 8. IPE
_RE_LINK = re.compile(r"numProtocolo=(\d+)&numSequencia=(\d+)&numVersao=(\d+)")
LINK_TPL = ("https://www.rad.cvm.gov.br/ENET/frmDownloadDocumento.aspx?Tela=ext&descTipo=IPE&CodigoInstituicao=1"
            "&numProtocolo={}&numSequencia={}&numVersao={}")


def construir_ipe(con):
    vistos = set()
    n_dup = 0
    cols = ["cd_cvm", "cnpj", "nome", "dt_ref", "categoria", "tipo", "especie", "assunto", "dt_entrega", "tipo_apresentacao",
            "protocolo", "versao", "num_protocolo", "num_sequencia", "num_versao", "link", "fato_relevante", "reapresentacao",
            "ano_arquivo", "chave_protocolo", "disponivel_em"]
    for ano in IPE_ANOS:
        zp = zip_path("ipe", ano)
        buf = []
        for r in iter_csv(zp, f"ipe_cia_aberta_{ano}.csv"):
            m = _RE_LINK.search(s(r["Link_Download"]))
            ids = tuple(int(x) for x in m.groups()) if m else None
            if ids is None:
                ANOM.add("ipe", "link_sem_protocolo", ano, s(r["Link_Download"])[:120])
            else:
                if ids in vistos:
                    n_dup += 1
                    continue
                vistos.add(ids)
            cd = cd_int(r["Codigo_CVM"])
            link = s(r["Link_Download"])
            if ids and link == LINK_TPL.format(*ids):
                link = None  # reconstruivel (view v_ipe)
            elif ids:
                ANOM.add("ipe", "link_fora_do_padrao", ano, s(r["Link_Download"])[:140])
            de = data(r["Data_Entrega"], "ipe", "Data_Entrega", f"{ano}")
            dr = data(r["Data_Referencia"], "ipe", "Data_Referencia", f"{ano}")
            if cd is None:
                ANOM.add("ipe", "sem_codigo_cvm", ano, s(r["Nome_Companhia"]))
            cat = s(r["Categoria"])
            tipo_ap = s(r["Tipo_Apresentacao"])
            prot = s(r["Protocolo_Entrega"])
            chave = prot if prot else (f"L{ids[0]}" if ids else None)
            buf.append((cd, s(r["CNPJ_Companhia"]), s(r["Nome_Companhia"]), dr, cat, sn(r["Tipo"]), sn(r["Especie"]), sn(r["Assunto"]),
                        de, tipo_ap, prot or None, cd_int(r["Versao"]), ids[0] if ids else None, ids[1] if ids else None,
                        ids[2] if ids else None, link, 1 if cat == "Fato Relevante" else 0, 1 if tipo_ap.startswith("RE") or tipo_ap.startswith("RC") else 0,
                        ano, chave, de))
        ins(con, "ipe", cols, buf)
    con.execute("INSERT INTO meta VALUES ('ipe_duplicatas_exatas_removidas', ?)", (str(n_dup),))
    con.execute("INSERT INTO meta VALUES ('ipe_link_template', ?)", (LINK_TPL,))
    con.execute("CREATE INDEX ix_ipe_chave ON ipe(chave_protocolo)")
    # disponivel_em = menor entrega entre as linhas do mesmo protocolo
    con.execute("""
        UPDATE ipe SET disponivel_em = (SELECT MIN(i2.dt_entrega) FROM ipe i2 WHERE i2.chave_protocolo = ipe.chave_protocolo)
        WHERE chave_protocolo IS NOT NULL""")
    n_ant = con.execute("SELECT COUNT(*) FROM ipe WHERE disponivel_em < dt_entrega").fetchone()[0]
    con.execute("INSERT INTO meta VALUES ('ipe_linhas_com_entrega_anterior_no_mesmo_protocolo', ?)", (str(n_ant),))
    for r in con.execute("SELECT cd_cvm, dt_ref, dt_entrega, categoria FROM ipe WHERE dt_ref > dt_entrega LIMIT 15"):
        ANOM.add("ipe", "dt_referencia_posterior_a_entrega", r[0], f"ref {r[1]} > entrega {r[2]} ({r[3]})")
    n = con.execute("SELECT COUNT(*) FROM ipe WHERE dt_ref > dt_entrega").fetchone()[0]
    ANOM.n[("ipe", "dt_referencia_posterior_a_entrega")] = n


# ----------------------------------------------------------------------------- pos-processamento
def completar_empresa(con):
    con.execute("""UPDATE empresa SET
        primeira_fca_receb=(SELECT MIN(dt_receb) FROM fca_documento d WHERE d.cd_cvm=empresa.cd_cvm),
        ultima_fca_receb=(SELECT MAX(dt_receb) FROM fca_documento d WHERE d.cd_cvm=empresa.cd_cvm),
        primeira_fre_receb=(SELECT MIN(dt_receb) FROM fre_documento d WHERE d.cd_cvm=empresa.cd_cvm),
        ultima_fre_receb=(SELECT MAX(dt_receb) FROM fre_documento d WHERE d.cd_cvm=empresa.cd_cvm)""")
    con.execute("""CREATE TEMP TABLE _ipe_agg AS SELECT cd_cvm, MIN(disponivel_em) mi, MAX(disponivel_em) ma, COUNT(*) n, SUM(fato_relevante) fr
                   FROM ipe GROUP BY cd_cvm""")
    con.execute("""UPDATE empresa SET
        primeira_ipe=(SELECT mi FROM _ipe_agg a WHERE a.cd_cvm=empresa.cd_cvm),
        ultima_ipe=(SELECT ma FROM _ipe_agg a WHERE a.cd_cvm=empresa.cd_cvm),
        n_ipe=COALESCE((SELECT n FROM _ipe_agg a WHERE a.cd_cvm=empresa.cd_cvm),0),
        n_fato_relevante=COALESCE((SELECT fr FROM _ipe_agg a WHERE a.cd_cvm=empresa.cd_cvm),0)""")
    # cd_cvm presentes nas fontes mas ausentes do cadastro
    for tab in ("fca_documento", "fre_documento", "ipe"):
        for (cd, n) in con.execute(f"SELECT cd_cvm, COUNT(*) FROM {tab} WHERE cd_cvm IS NOT NULL AND cd_cvm NOT IN (SELECT cd_cvm FROM empresa) GROUP BY cd_cvm"):
            ANOM.add(tab, "cd_cvm_ausente_do_cadastro", cd, f"{n} linhas")
    for r in con.execute("""SELECT cd_cvm, dt_cancel, ultima_fca_receb, ultima_fre_receb FROM empresa
                            WHERE dt_cancel IS NOT NULL AND (ultima_fca_receb > dt_cancel OR ultima_fre_receb > dt_cancel)"""):
        ANOM.add("empresa", "documento_recebido_apos_dt_cancel", r[0], f"cancel {r[1]} fca {r[2]} fre {r[3]}")
    for r in con.execute("""SELECT cd_cvm, dt_cancel, ultima_ipe FROM empresa WHERE dt_cancel IS NOT NULL AND ultima_ipe > date(dt_cancel,'+30 day')"""):
        ANOM.add("empresa", "ipe_mais_de_30d_apos_dt_cancel", r[0], f"cancel {r[1]} ultimo ipe {r[2]}")
    con.execute("""CREATE VIEW v_ipe AS SELECT cd_cvm, cnpj, nome, dt_ref, categoria, tipo, especie, assunto, dt_entrega, disponivel_em,
        tipo_apresentacao, protocolo, versao, num_protocolo, num_sequencia, num_versao,
        COALESCE(link, 'https://www.rad.cvm.gov.br/ENET/frmDownloadDocumento.aspx?Tela=ext&descTipo=IPE&CodigoInstituicao=1&numProtocolo='
                 || num_protocolo || '&numSequencia=' || num_sequencia || '&numVersao=' || num_versao) AS link,
        fato_relevante, reapresentacao FROM ipe""")
    con.execute("CREATE VIEW v_evento_acoes_unico AS SELECT * FROM fre_evento_acoes WHERE primeira_obs=1")
    con.execute("CREATE VIEW v_dividendos_unico AS SELECT * FROM fre_dividendos WHERE primeira_obs=1")
    # saldo final de tesouraria por (empresa, fim de exercicio, classe, descricao): um valor por documento FRE, e so as
    # linhas em que o valor muda em relacao ao documento anterior (ordem de dt_receb). disponivel_em = dt_receb do 1o documento
    # que traz aquele valor. n_versoes > 1: documentos discordam sobre o saldo daquele exercicio (cada um com a sua data).
    con.execute("""CREATE VIEW v_tesouraria_fim_exercicio AS
        WITH d AS (
          SELECT cd_cvm, dt_fim_exercicio, classe_norm, descricao, id_doc, MIN(dt_receb) AS dt_receb, COUNT(*) AS n_linhas,
                 SUM(qtd_inicial) AS qtd_inicial, SUM(qtd_adquirida) AS qtd_adquirida, SUM(qtd_alienada) AS qtd_alienada,
                 SUM(qtd_cancelada) AS qtd_cancelada, SUM(qtd_final) AS qtd_final,
                 MIN(COALESCE(cadeia_ok, 1)) AS cadeia_ok
          FROM fre_tesouraria WHERE qtd_final IS NOT NULL AND dt_fim_exercicio IS NOT NULL
          GROUP BY cd_cvm, dt_fim_exercicio, classe_norm, descricao, id_doc),
        e AS (
          SELECT d.*, LAG(qtd_final) OVER w AS f_ant, LAG(qtd_inicial) OVER w AS i_ant, LAG(qtd_adquirida) OVER w AS a_ant,
                 LAG(qtd_alienada) OVER w AS l_ant, LAG(qtd_cancelada) OVER w AS c_ant, LAG(n_linhas) OVER w AS n_ant
          FROM d WINDOW w AS (PARTITION BY cd_cvm, dt_fim_exercicio, classe_norm, descricao ORDER BY dt_receb, id_doc)),
        f AS (
          SELECT * FROM e WHERE f_ant IS NULL OR qtd_final IS NOT f_ant OR qtd_inicial IS NOT i_ant OR qtd_adquirida IS NOT a_ant
                 OR qtd_alienada IS NOT l_ant OR qtd_cancelada IS NOT c_ant OR n_linhas IS NOT n_ant)
        SELECT cd_cvm, dt_fim_exercicio, classe_norm, descricao, qtd_inicial, qtd_adquirida, qtd_alienada, qtd_cancelada, qtd_final,
               n_linhas, cadeia_ok, id_doc, dt_receb AS disponivel_em,
               ROW_NUMBER() OVER (PARTITION BY cd_cvm, dt_fim_exercicio, classe_norm, descricao ORDER BY dt_receb, id_doc) AS versao_n,
               COUNT(*) OVER (PARTITION BY cd_cvm, dt_fim_exercicio, classe_norm, descricao) AS n_versoes,
               (MIN(qtd_final) OVER (PARTITION BY cd_cvm, dt_fim_exercicio, classe_norm, descricao)
                != MAX(qtd_final) OVER (PARTITION BY cd_cvm, dt_fim_exercicio, classe_norm, descricao)) AS qtd_final_diverge
        FROM f""")
    con.execute("CREATE VIEW v_capital_unico AS SELECT * FROM fre_capital WHERE primeira_obs=1")
    con.execute("""CREATE VIEW v_ticker_cd AS SELECT ticker, cd_cvm, valido_de, fim_provavel AS valido_ate, conhecido_desde,
                   fim_conhecido_em, tipos FROM ticker_intervalo""")


def indices(con):
    ix = [
        "CREATE INDEX ix_fca_doc_cd ON fca_documento(cd_cvm, dt_refer)",
        "CREATE INDEX ix_fca_geral_cd ON fca_geral(cd_cvm, dt_receb)",
        "CREATE INDEX ix_fca_pit_cd ON fca_geral_pit(cd_cvm, disp_ini)",
        "CREATE INDEX ix_setor_pit_cd ON setor_pit(cd_cvm, disp_ini)",
        "CREATE INDEX ix_sit_pit_cd ON sit_emissor_pit(cd_cvm, disp_ini)",
        "CREATE INDEX ix_list_cd ON listagem(cd_cvm, dt_refer)",
        "CREATE INDEX ix_list_tk ON listagem(ticker)",
        "CREATE INDEX ix_list_doc ON listagem(id_doc)",
        "CREATE INDEX ix_tk ON ticker_intervalo(ticker, valido_de)",
        "CREATE INDEX ix_tk_cd ON ticker_intervalo(cd_cvm)",
        "CREATE INDEX ix_fre_doc_cd ON fre_documento(cd_cvm, dt_refer)",
        "CREATE INDEX ix_ev_cd ON fre_evento_acoes(cd_cvm, data_aprovacao)",
        "CREATE INDEX ix_evc_doc ON fre_evento_acoes_classe(id_doc, id_evento)",
        "CREATE INDEX ix_dv_cd ON fre_dividendos(cd_cvm, dt_fim_exercicio)",
        "CREATE INDEX ix_dve_cd ON fre_dividendos_exercicio(cd_cvm, dt_fim_exercicio)",
        "CREATE INDEX ix_cap_cd ON fre_capital(cd_cvm, dt_receb)",
        "CREATE INDEX ix_capt_cd ON fre_capital_total(cd_cvm, dt_receb)",
        "CREATE INDEX ix_tes_cd ON fre_tesouraria(cd_cvm, dt_fim_exercicio)",
        "CREATE INDEX ix_ctrl_cd ON controle(cd_cvm, dt_receb)",
        "CREATE INDEX ix_ctrl_pit ON controle_pit(cd_cvm, disp_ini)",
        "CREATE INDEX ix_ipe_cd ON ipe(cd_cvm, disponivel_em)",
        "CREATE INDEX ix_ipe_fr ON ipe(fato_relevante, disponivel_em)",
    ]
    for q in ix:
        con.execute(q)


def gravar_anomalias(con):
    linhas = []
    for (tab, tipo), n in sorted(ANOM.n.items()):
        ex = ANOM.ex.get((tab, tipo), [])
        linhas.append((tab, tipo, n, json.dumps(ex, ensure_ascii=False)))
    ins(con, "anomalia", ["tabela", "tipo", "n", "exemplos"], linhas)



# ----------------------------------------------------------------------------- verificacoes (invariantes anti look-ahead)
def verificar(con):
    V = []

    def uma(sql, *a):
        return con.execute(sql, a).fetchone()[0]

    def chk(nome, n_ruim, detalhe=""):
        V.append((nome, 1 if n_ruim == 0 else 0, f"{n_ruim} violacoes. {detalhe}".strip()))

    hoje_max = "2026-11-02"
    chk("fca_geral.disponivel_em = dt_receb (nao nulo)",
        uma("SELECT COUNT(*) FROM fca_geral WHERE disponivel_em IS NULL OR disponivel_em != dt_receb"))
    chk("fca_geral so com documento do indice e conteudo da ultima versao da referencia",
        uma("SELECT COUNT(*) FROM fca_geral WHERE ultima_versao_ref=0"),
        "(documentos cujo conteudo nao e a maior versao do indice; informativo)")
    chk("receipts FCA/FRE/IPE nao estao no futuro (> 2026-11-02)",
        uma("SELECT (SELECT COUNT(*) FROM fca_documento WHERE dt_receb>?)+(SELECT COUNT(*) FROM fre_documento WHERE dt_receb>?)"
            "+(SELECT COUNT(*) FROM ipe WHERE dt_entrega>?)", hoje_max, hoje_max, hoje_max))
    chk("fca_geral_pit: intervalos de uma empresa nao se sobrepoem",
        uma("SELECT COUNT(*) FROM fca_geral_pit a JOIN fca_geral_pit b ON a.cd_cvm=b.cd_cvm AND a.rowid<b.rowid "
            "AND a.disp_ini < COALESCE(b.disp_fim,'9999') AND b.disp_ini < COALESCE(a.disp_fim,'9999')"))
    chk("fca_geral_pit: disp_ini = dt_receb do documento de origem",
        uma("SELECT COUNT(*) FROM fca_geral_pit p JOIN fca_geral g ON g.id_doc=p.id_doc_ini WHERE p.disp_ini != g.dt_receb"))
    chk("fca_geral_pit: nenhum documento obsoleto na chegada como origem",
        uma("SELECT COUNT(*) FROM fca_geral_pit p JOIN fca_geral g ON g.id_doc=p.id_doc_ini WHERE g.obsoleto_na_chegada=1"))
    chk("listagem.disponivel_em = dt_receb (nao nulo)",
        uma("SELECT COUNT(*) FROM listagem WHERE disponivel_em IS NULL OR disponivel_em != dt_receb"))
    chk("ticker_intervalo: conhecido_desde nao anterior ao 1o documento que lista (ticker, empresa)",
        uma("SELECT COUNT(*) FROM ticker_intervalo t WHERE t.conhecido_desde < (SELECT MIN(l.dt_receb) FROM listagem l "
            "WHERE l.ticker=t.ticker AND l.cd_cvm=t.cd_cvm)"))
    chk("ticker_intervalo: existe documento listando o ticker em [conhecido_desde, confirmado_ate]",
        uma("SELECT COUNT(*) FROM ticker_intervalo t WHERE NOT EXISTS (SELECT 1 FROM listagem l WHERE l.ticker=t.ticker AND "
            "l.cd_cvm=t.cd_cvm AND l.dt_receb BETWEEN t.conhecido_desde AND t.confirmado_ate)"))
    chk("ticker_intervalo: nenhum ticker mapeado a partir de FCA anterior a 2018 (campo vazio nessas referencias)",
        uma("SELECT COUNT(*) FROM ticker_intervalo WHERE primeiro_dt_refer < '2018-01-01'"))
    chk("ticker_intervalo: fim_conhecido_em >= conhecido_desde",
        uma("SELECT COUNT(*) FROM ticker_intervalo WHERE fim_conhecido_em IS NOT NULL AND fim_conhecido_em < conhecido_desde"))
    for tab, chave in (("fre_evento_acoes", "chave_evento"), ("fre_dividendos", "chave"), ("fre_dividendos_exercicio", "chave"),
                       ("fre_capital", "chave"), ("fre_capital_total", "chave"), ("fre_tesouraria", "chave"),
                       ("fre_tesouraria_posicao", "chave")):
        chk(f"{tab}: disponivel_em <= dt_receb e nao nulo",
            uma(f"SELECT COUNT(*) FROM {tab} WHERE disponivel_em IS NULL OR dt_receb IS NULL OR disponivel_em > dt_receb"))
        chk(f"{tab}: cada chave tem >= 1 linha primeira_obs=1",
            uma(f"SELECT COUNT(*) FROM (SELECT {chave} FROM {tab} GROUP BY {chave} HAVING SUM(primeira_obs)=0)"))
    chk("controle_pit: intervalos de uma empresa nao se sobrepoem",
        uma("SELECT COUNT(*) FROM controle_pit a JOIN controle_pit b ON a.cd_cvm=b.cd_cvm AND a.rowid<b.rowid "
            "AND a.disp_ini < COALESCE(b.disp_fim,'9999') AND b.disp_ini < COALESCE(a.disp_fim,'9999')"))
    chk("v_tesouraria_fim_exercicio: disponivel_em nao nulo e sem dois valores iguais seguidos na mesma chave",
        uma("SELECT COUNT(*) FROM v_tesouraria_fim_exercicio WHERE disponivel_em IS NULL"))
    chk("controle: disponivel_em = dt_receb", uma("SELECT COUNT(*) FROM controle WHERE disponivel_em != dt_receb OR disponivel_em IS NULL"))
    chk("ipe: disponivel_em <= dt_entrega e nao nulo",
        uma("SELECT COUNT(*) FROM ipe WHERE disponivel_em IS NULL OR disponivel_em > dt_entrega"))
    chk("ipe: sem protocolo duplicado (numProtocolo, sequencia, versao)",
        uma("SELECT COUNT(*) FROM (SELECT 1 FROM ipe GROUP BY num_protocolo, num_sequencia, num_versao HAVING COUNT(*)>1)"))
    chk("empresa: dt_cancel preenchida sse SIT = CANCELADA",
        uma("SELECT COUNT(*) FROM empresa WHERE (dt_cancel IS NOT NULL) != (sit='CANCELADA')"))
    chk("empresa: um registro por CD_CVM", uma("SELECT COUNT(*)-COUNT(DISTINCT cd_cvm) FROM empresa"))
    ins(con, "verificacao", ["nome", "ok", "detalhe"], V)
    return V

# ----------------------------------------------------------------------------- principal
def construir(saida_db: str):
    os.makedirs(os.path.dirname(saida_db), exist_ok=True)
    tmp = saida_db + ".tmp"
    for suf in ("", "-wal", "-shm", "-journal"):
        if os.path.exists(tmp + suf):
            os.remove(tmp + suf)
    con = sqlite3.connect(tmp)
    con.executescript(DDL)
    ins(con, "doc_colunas", ["tabela", "coluna", "regra"], DOC_COLUNAS)
    con.execute("INSERT INTO meta VALUES ('construido_com', ?)", ("cadastro.py; python " + sys.version.split()[0],))
    registrar_entradas(con)
    construir_empresa(con)
    construir_fca(con, None)
    construir_tickers(con)
    construir_fre(con)
    construir_ipe(con)
    completar_empresa(con)
    indices(con)
    verificar(con)
    gravar_anomalias(con)
    con.commit()
    con.execute("ANALYZE")
    con.commit()
    con.close()
    os.replace(tmp, saida_db)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--saida", default=SAIDA_DB)
    ap.add_argument("--relatorio", default=SAIDA_MD)
    ap.add_argument("--sem-relatorio", action="store_true")
    a = ap.parse_args()
    construir(a.saida)
    if not a.sem_relatorio:
        import importlib.util
        # relatorio em modulo auxiliar (mesmo diretorio): cadastro_relatorio.py
        here = os.path.dirname(os.path.abspath(__file__))
        spec = importlib.util.spec_from_file_location("cadastro_relatorio", os.path.join(here, "cadastro_relatorio.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.gerar(a.saida, a.relatorio, TERMINAL_DB)
    print("ok", a.saida)


if __name__ == "__main__":
    main()
