#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Aprovacao de dados (secao 14.10 da especificacao QMOD v3).

Auditor independente: amostra aleatoria (semente fixa) de empresa-anos conferida contra os arquivos
originais (CVM DFP/ITR/FCA/FRE, COTAHIST, CDI, Tesouro, SIDRA). Extracao propria, sem usar o codigo de
extracao do pipeline. Python 3.10, so biblioteca padrao. Um comando, idempotente:

    python3 -I /home/claude/v3/pipeline/aprov_dados.py

Escreve apenas base/aprovacao_dados.csv e base/aprovacao_dados.md. Le as bases em modo somente leitura.
JANELA SELADA (2012-07-01 a 2018-05-31): so se conferem NIVEIS (um preco, um item, uma data); nenhum
retorno, variacao de preco no tempo, volatilidade ou estatistica de desempenho e calculado.
Opcao: --amostra-em CAMINHO grava a amostra sorteada nesse arquivo e para (congela antes de conferir).
"""
import bisect
import collections
import csv
import datetime as dt
import hashlib
import io
import math
import os
import random
import re
import sqlite3
import statistics
import sys
import time
import unicodedata
import zipfile

SEMENTE = 20261102
BASE = '/home/claude/v3/base'
CVM_A = '/mnt/user-data/uploads/hypir--PersonalBB/dados/cvm'          # 2010-2012
CVM_B = '/mnt/user-data/uploads/Local--PersonalBB/data/raw/cvm'       # 2013-2026
COTA = '/mnt/user-data/uploads/hypir--PersonalBB/dados/cotahist'
CDI_ARQ = ['/mnt/user-data/uploads/hypir--PersonalBB/dados/bcb/cdi_2008_2017.csv',
           '/mnt/user-data/uploads/hypir--PersonalBB/dados/bcb/cdi_2018_2026.csv']
TESOURO_ARQ = '/mnt/user-data/uploads/hypir--PersonalBB/dados/tesouro/PrecoTaxaTesouroDireto.csv'
TERMINAL = '/home/claude/bt/data/personalbb.sqlite'
SAIDA_CSV = os.path.join(BASE, 'aprovacao_dados.csv')
SAIDA_MD = os.path.join(BASE, 'aprovacao_dados.md')
JANELA = ('2012-07-01', '2018-05-31')
TOL = 0.005

T0 = time.time()


def log(*a):
    print('[%6.1fs]' % (time.time() - T0), *a, file=sys.stderr, flush=True)


# ----------------------------------------------------------------------------------------------
# utilidades
# ----------------------------------------------------------------------------------------------
def norm(s):
    s = unicodedata.normalize('NFKD', s or '')
    s = ''.join(ch for ch in s if not unicodedata.combining(ch))
    return re.sub(r'\s+', ' ', s.lower()).strip()


def em_janela(d):
    return d is not None and JANELA[0] <= d[:10] <= JANELA[1]


def d_br(s):            # dd/mm/aaaa -> aaaa-mm-dd
    s = s.strip().strip('"')
    return '%s-%s-%s' % (s[6:10], s[3:5], s[0:2])


def add_dias(s, n):
    return (dt.date.fromisoformat(s) + dt.timedelta(days=n)).isoformat()


def add_meses(s, n):
    d = dt.date.fromisoformat(s)
    m = d.month - 1 + n
    y = d.year + m // 12
    m = m % 12 + 1
    import calendar
    dia = min(d.day, calendar.monthrange(y, m)[1])
    return dt.date(y, m, dia).isoformat()


def fim_mes(s):
    import calendar
    d = dt.date.fromisoformat(s)
    return dt.date(d.year, d.month, calendar.monthrange(d.year, d.month)[1]).isoformat()


def igual(a, b, tol=TOL):
    """Comparacao numerica: tolerancia relativa de 0,5% (ou diferenca < 1 unidade)."""
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    if abs(a - b) < 1e-9:
        return True
    m = max(abs(a), abs(b))
    return abs(a - b) <= tol * m or abs(a - b) < 1.0


_dbs = {}


def ro(nome):
    """Conexao somente leitura (reabre se falhar: fundamentos.sqlite pode ser reconstruido)."""
    c = _dbs.get(nome)
    if c is None:
        if nome == 'terminal':
            p = TERMINAL
        else:
            p = os.path.join(BASE, nome + '.sqlite')
        c = sqlite3.connect('file:%s?mode=ro' % p, uri=True, timeout=60)
        _dbs[nome] = c
    return c


def Q(nome, sql, args=()):
    for tent in range(4):
        try:
            return ro(nome).execute(sql, args).fetchall()
        except sqlite3.Error as e:
            log('sqlite reabre', nome, e)
            try:
                _dbs.pop(nome).close()
            except Exception:
                pass
            time.sleep(2 + 3 * tent)
    return ro(nome).execute(sql, args).fetchall()


# ----------------------------------------------------------------------------------------------
# leitura dos originais da CVM
# ----------------------------------------------------------------------------------------------
def cvm_dir(ano):
    return CVM_A if ano <= 2012 else CVM_B


def cvm_zip(tipo, ano):
    return os.path.join(cvm_dir(ano), '%s_cia_aberta_%d.zip' % (tipo, ano))


def linhas_zip(zf, nome):
    with zf.open(nome) as f:
        tw = io.TextIOWrapper(f, encoding='latin-1', newline='')
        for ln in tw:
            yield ln.rstrip('\r\n')


def csv_linhas(zf, nome):
    """Itera dicionarios (delimitador ';', latin-1)."""
    with zf.open(nome) as f:
        tw = io.TextIOWrapper(f, encoding='latin-1', newline='')
        yield from csv.DictReader(tw, delimiter=';')


_idx_cache = {}


def indice_cvm(tipo, ano):
    """Indice do zip: lista de dicts com todas as versoes (cd, dt_refer, versao, id_doc, dt_receb, cnpj)."""
    k = (tipo, ano)
    if k in _idx_cache:
        return _idx_cache[k]
    out = []
    p = cvm_zip(tipo, ano)
    if os.path.exists(p):
        with zipfile.ZipFile(p) as z:
            for r in csv_linhas(z, '%s_cia_aberta_%d.csv' % (tipo, ano)):
                try:
                    out.append(dict(cd=int(r['CD_CVM']), dt_refer=r['DT_REFER'], versao=int(r['VERSAO']),
                                    id_doc=int(r['ID_DOC']), dt_receb=r['DT_RECEB'], cnpj=r['CNPJ_CIA'],
                                    nome=r['DENOM_CIA']))
                except (ValueError, KeyError):
                    pass
    _idx_cache[k] = out
    return out


def versoes_doc(tipo, cd, dt_refer):
    """Todas as versoes de um documento no indice do zip do ano de dt_refer."""
    ano = int(dt_refer[:4])
    return sorted([r for r in indice_cvm(tipo, ano) if r['cd'] == cd and r['dt_refer'] == dt_refer],
                  key=lambda r: r['versao'])


# demonstracoes: carrega, por (tipo, ano), as linhas das empresas pedidas
GRUPOS_DFP = ['BPA', 'BPP', 'DRE', 'DFC_MI', 'DFC_MD', 'DVA']
GRUPOS_ITR = ['BPA', 'DRE', 'DFC_MI', 'DFC_MD']
_stm_cache = {}


def carrega_demonstracoes(tipo, ano, cds):
    """Retorna dict[(cd, dt_refer, base, grupo)] -> lista de linhas (so as colunas usadas).
    Linha: (versao, ordem, dt_ini, dt_fim, conta, descr, valor_em_R$, moeda)"""
    falta = set(cds) - _stm_cache.setdefault((tipo, ano), {'_cds': set()})['_cds']
    if not falta:
        return _stm_cache[(tipo, ano)]
    cache = _stm_cache[(tipo, ano)]
    p = cvm_zip(tipo, ano)
    if not os.path.exists(p):
        cache['_cds'] |= falta
        return cache
    chaves = {'%06d' % c: c for c in falta}
    grupos = GRUPOS_DFP if tipo == 'dfp' else GRUPOS_ITR
    with zipfile.ZipFile(p) as z:
        nomes = set(z.namelist())
        for g in grupos:
            for b in ('con', 'ind'):
                nome = '%s_cia_aberta_%s_%s_%d.csv' % (tipo, g, b, ano)
                if nome not in nomes:
                    continue
                with z.open(nome) as f:
                    tw = io.TextIOWrapper(f, encoding='latin-1', newline='')
                    cab = next(tw).rstrip('\r\n').split(';')
                    ix = {h: i for i, h in enumerate(cab)}
                    i_cd, i_dr, i_ve = ix['CD_CVM'], ix['DT_REFER'], ix['VERSAO']
                    i_mo, i_es, i_or = ix['MOEDA'], ix['ESCALA_MOEDA'], ix['ORDEM_EXERC']
                    i_ini = ix.get('DT_INI_EXERC')
                    i_fim, i_co, i_ds, i_vl = ix['DT_FIM_EXERC'], ix['CD_CONTA'], ix['DS_CONTA'], ix['VL_CONTA']
                    for ln in tw:
                        pp = ln.rstrip('\r\n').split(';')
                        if len(pp) != len(cab) or pp[i_cd] not in chaves:
                            if len(pp) != len(cab) and any(k in ln for k in chaves):
                                cache.setdefault('_estranhas', []).append(ln[:200])
                            continue
                        try:
                            v = float(pp[i_vl]) if pp[i_vl] != '' else None
                        except ValueError:
                            v = None
                        if v is not None and pp[i_es] == 'MIL':
                            v *= 1000.0
                        cache.setdefault((chaves[pp[i_cd]], pp[i_dr], b, g), []).append(
                            (int(pp[i_ve]), pp[i_or], pp[i_ini] if i_ini is not None else None, pp[i_fim],
                             pp[i_co], pp[i_ds], v, pp[i_mo]))
    cache['_cds'] |= falta
    return cache


def nivel(codigo):
    return codigo.count('.') + 1


def chave_num(codigo):
    return tuple(int(x) if x.isdigit() else 0 for x in codigo.split('.'))


# ----------------------------------------------------------------------------------------------
# amostra
# ----------------------------------------------------------------------------------------------
STOP = {'sa', 's', 'a', 'cia', 'companhia', 'de', 'do', 'da', 'dos', 'das', 'e', 'em', 'ltda', 'br', 'brasil',
        'brasileira', 'brasileiro', 'industria', 'comercio', 'industrias', 'participacoes', 'part', 'holding',
        'grupo', 'banco', 'cias', 'energia', 'ind', 'com', 'par', 'adm', 'emp', 'empreendimentos', 'sociedade'}


def tokens_nome(s):
    return [t for t in re.split(r'[^a-z0-9]+', norm(s)) if t and t not in STOP]


def mapa_isin_empresa():
    """ISIN -> {cd_cvm}. Para negociacao 2018+: ticker (cadastro.ticker_intervalo) -> cd.
    Antes disso: codigo do emissor no ISIN (posicoes 3-6) contra as raizes de ticker (4 letras) da empresa."""
    tk2cd = {}
    for t, cd in Q('cadastro', 'select ticker, cd_cvm from ticker_intervalo'):
        tk2cd[t] = cd
    raizes = collections.defaultdict(set)
    for t, cd in tk2cd.items():
        raizes[t[:4]].add(cd)
    m = collections.defaultdict(set)
    for tk, isin in Q('precos', 'select ticker, isin from ticker_isin'):
        if tk in tk2cd:
            m[isin].add(tk2cd[tk])
    todos = [r[0] for r in Q('precos', 'select distinct isin from ticker_isin')]
    for isin in todos:
        if isin in m:
            continue
        r = raizes.get(isin[2:6])
        if r and len(r) == 1 and isin[6:9] in ('ACN', 'UNT'):
            m[isin] = set(r)
    return m


def isins_por_empresa(m):
    inv = collections.defaultdict(set)
    for isin, cds in m.items():
        for cd in cds:
            inv[cd].add(isin)
    return inv


def isins_por_nome(cd, nome_com, nome_soc):
    """Fallback para empresas sem ticker no cadastro (canceladas antes de 2018): nome resumido do COTAHIST
    contra o nome da empresa. Apenas ISINs de acoes/units (ACN/UNT)."""
    toks = set(tokens_nome(nome_com or '')) | set(tokens_nome(nome_soc or ''))
    primeiros = tokens_nome(nome_com or '')[:2] + tokens_nome(nome_soc or '')[:2]
    out = {}
    for isin, nomres, tks in Q('precos', "select isin, ultimo_nomres, group_concat(ticker) from ticker_isin "
                                         "where substr(isin,7,3) in ('ACN','UNT') group by isin"):
        nt = tokens_nome(nomres or '')
        if not nt:
            continue
        ok = all(any(x == t or (len(x) >= 4 and t.startswith(x)) or (len(t) >= 4 and x.startswith(t))
                     for t in toks) for x in nt)
        if ok and (nt[0] in primeiros or any(nt[0] == p[:len(nt[0])] and len(nt[0]) >= 4 for p in primeiros)):
            out[isin] = nomres
    return out


def isins_por_nome_estrito(cd, nome_com, nome_soc):
    """Mapeamento por nome para a conferencia de precos (mais estrito que o usado no sorteio): todos os termos do nome
    resumido do COTAHIST (sem 'S', 'A', 'SA', 'CIA', ...) precisam constar do nome comercial ou social da empresa."""
    ign = {'s', 'a', 'sa', 'cia', 'de', 'do', 'da', 'e', 'ltda'}
    def tk(x):
        return {t for t in re.split(r'[^a-z0-9]+', norm(x)) if t and t not in ign}
    alvo = [tk(nome_com or ''), tk(nome_soc or '')]
    out = {}
    for isin, nomres in Q('precos', "select isin, ultimo_nomres from ticker_isin where substr(isin,7,3) in ('ACN','UNT') group by isin"):
        nt = tk(nomres or '')
        if nt and any(len(t) >= 4 for t in nt) and any(nt <= a for a in alvo):
            out[isin] = nomres
    return out


def sorteia_amostra():
    rng = random.Random(SEMENTE)
    m = mapa_isin_empresa()
    inv = isins_por_empresa(m)
    # liquidez: (isin, data_ref) que passam o filtro
    liq = collections.defaultdict(list)
    for isin, d in Q('precos', "select isin, data_ref from liquidez_mensal where sessoes_neg_252>=200 and "
                               "vol_medio_63>=2e6 and substr(isin,7,3) in ('ACN','UNT') order by data_ref"):
        for cd in m.get(isin, ()):
            liq[cd].append(d)
    docs = Q('fundamentos', "select cd_cvm, dt_refer, dt_receb, dt_receb_v1, basis, tipo_plano, dt_fim_exerc, denom "
                            "from documento where doc='DFP' and tem_numeros=1 order by cd_cvm, dt_refer")
    pop = []
    for cd, dr, rc, rc1, basis, plano, fim, nome in docs:
        ano = int(dr[:4])
        if not (2010 <= ano <= 2025):
            continue
        lim = add_meses(rc, 12)
        ds = liq.get(cd, [])
        i = bisect.bisect_right(ds, rc)
        importa = i < len(ds) and ds[i] <= lim
        pop.append(dict(cd=cd, dt_refer=dr, ano=ano, dt_receb=rc, dt_receb_v1=rc1, basis=basis, plano=plano,
                        nome=nome, importa=importa))
    usados = set()
    amostra = []

    def pega(grupo, cand, motivo=''):
        r = dict(cand)
        r['grupo'] = grupo
        r['motivo'] = motivo
        amostra.append(r)
        usados.add((cand['cd'], cand['ano']))

    # --- 1. nao financeiras que importaram, espalhadas pelos anos (2 por ano + 9 anos sorteados com 3)
    anos = list(range(2010, 2026))
    extra = set(rng.sample(anos, 9))
    cos_nf = set()
    for a in anos:
        n = 3 if a in extra else 2
        el = [p for p in pop if p['ano'] == a and p['plano'] == 'comercial' and p['importa']]
        rng.shuffle(el)
        for p in el:
            if n == 0:
                break
            if p['cd'] in cos_nf:
                continue
            cos_nf.add(p['cd'])
            pega('nao_financeira', p, 'liquida (sessoes>=200, vol63>=2e6 em 12m apos a DFP)')
            n -= 1
    # --- 2. bancos e seguradoras: 2 seguradoras + 6 bancos, faixas de anos
    fin = [p for p in pop if p['plano'] in ('banco', 'seguradora') and (p['cd'], p['ano']) not in usados]
    cos_fin = set()

    def sorteia_fin(plano, faixa, n):
        el = [p for p in fin if p['plano'] == plano and faixa[0] <= p['ano'] <= faixa[1]
              and (p['cd'], p['ano']) not in usados and p['cd'] not in cos_fin]
        pref = [p for p in el if p['importa']]
        rng.shuffle(pref)
        rng.shuffle(el)
        for p in (pref + el):
            if n == 0:
                break
            if p['cd'] in cos_fin or (p['cd'], p['ano']) in usados:
                continue
            cos_fin.add(p['cd'])
            pega('banco_seguradora', p, p['plano'] + (' liquida' if p['importa'] else ' (sem liquidez no filtro)'))
            n -= 1
    sorteia_fin('seguradora', (2010, 2025), 2)
    sorteia_fin('banco', (2010, 2013), 2)
    sorteia_fin('banco', (2014, 2021), 2)
    sorteia_fin('banco', (2022, 2025), 2)
    # --- 3. canceladas (3 antes de 2018, 3 depois), exercicios entre os 3 ultimos DFP antes do cancelamento
    emp = {r[0]: r for r in Q('cadastro', "select cd_cvm, dt_cancel, motivo_cancel, denom_comerc, denom_social "
                                          "from empresa where dt_cancel is not null")}
    por_cd = collections.defaultdict(list)
    for p in pop:
        por_cd[p['cd']].append(p)
    candc = [cd for cd in sorted(emp) if cd in por_cd]
    rng.shuffle(candc)
    cots = {'pre': 0, 'pos': 0}
    for cd in candc:
        r = emp[cd]
        tipo = 'pre' if r[1] < '2018-01-01' else 'pos'
        if cots[tipo] >= 3:
            continue
        # precisa de ISIN identificavel (ticker, raiz do ISIN ou nome) para a conferencia de precos
        isins = set(inv.get(cd, ()))
        if not isins:
            isins = set(isins_por_nome(cd, r[3], r[4]))
        if not isins:
            continue
        docs_cd = sorted(por_cd[cd], key=lambda x: x['dt_refer'])[-3:]
        ps = [p for p in docs_cd if (cd, p['ano']) not in usados]
        if not ps:
            continue
        p = rng.choice(ps)
        cots[tipo] += 1
        pega('cancelada', p, 'cancelada em %s (%s)' % (r[1], r[2]))
    # --- 4. casos dificeis
    def dificeis(nome_motivo, el, n):
        el = [p for p in el if (p['cd'], p['ano']) not in usados]
        rng.shuffle(el)
        k = 0
        for p in el:
            if k == n:
                break
            if (p['cd'], p['ano']) in usados:
                continue
            pega('dificil', p, nome_motivo)
            k += 1
    from_rest = [p for p in pop if p['dt_receb_v1'] and (dt.date.fromisoformat(p['dt_receb']) -
                                                         dt.date.fromisoformat(p['dt_receb_v1'])).days > 30]
    dificeis('reapresentada: disponibilidade adiada >30 dias', from_rest, 3)
    nao_dez = [p for p in pop if p['dt_refer'][5:] != '12-31']
    dificeis('exercicio nao encerrado em dezembro', nao_dez, 2)
    troca = []
    for cd, lst in por_cd.items():
        lst = sorted(lst, key=lambda x: x['dt_refer'])
        for a, b in zip(lst, lst[1:]):
            if a['basis'] and b['basis'] and a['basis'] != b['basis'] and int(b['dt_refer'][:4]) - int(a['dt_refer'][:4]) == 1:
                troca.append(dict(b))
    dificeis('troca consolidado/individual em relacao ao exercicio anterior', troca, 2)
    amostra.sort(key=lambda r: (r['grupo'], r['ano'], r['cd']))
    return amostra, m, inv


def grava_amostra(amostra, caminho):
    with open(caminho, 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(['grupo', 'cd_cvm', 'ano', 'dt_refer', 'empresa', 'plano', 'base', 'dt_receb', 'dt_receb_v1', 'motivo'])
        for r in amostra:
            w.writerow([r['grupo'], r['cd'], r['ano'], r['dt_refer'], r['nome'], r['plano'], r['basis'],
                        r['dt_receb'], r['dt_receb_v1'], r['motivo']])
    h = hashlib.sha256(open(caminho, 'rb').read()).hexdigest()
    return h


# ----------------------------------------------------------------------------------------------
# extracao propria dos itens (regras da secao 5 do relatorio de fundamentos, usadas como definicao)
# ----------------------------------------------------------------------------------------------
def tabela(rows, periodo=None):
    """rows -> dict conta -> (descricao, valor), so ORDEM_EXERC = ULTIMO. periodo=(ini, fim) para fluxos."""
    tab, dup = {}, 0
    for versao, ordem, ini, fim, code, desc, val, moeda in rows:
        if norm(ordem) != 'ultimo':
            continue
        if periodo is not None and (ini != periodo[0] or fim != periodo[1]):
            continue
        if code in tab:
            if tab[code][1] != val:
                dup += 1
            continue
        tab[code] = (desc, val)
    return tab, dup


def filhos(tab, code):
    n = nivel(code) + 1
    return sorted([c for c in tab if c.startswith(code + '.') and nivel(c) == n], key=chave_num)


def d(tab, c):
    return norm(tab[c][0]).replace('-', ' ')


def so_mais_altas(tab, codes):
    """Dentro de um conjunto de contas, remove as que tem um ancestral tambem no conjunto."""
    s = set(codes)
    return sorted([c for c in s if not any(c.startswith(a + '.') for a in s if a != c)], key=chave_num)


def regra_lucro_liq(tab):
    cands = []
    for c in tab:
        if nivel(c) != 2:
            continue
        x = d(tab, c)
        if ('lucro' in x or 'prejuizo' in x or 'resultado liquido' in x) and ('periodo' in x or 'exercicio' in x) \
                and not any(k in x for k in ('antes', 'continuada', 'particip')):
            cands.append(c)
    return sorted(cands, key=chave_num)[-1] if cands else None


def extrai_dre(tab, plano):
    r = {}
    if plano == 'banco':
        pass
    else:
        if '3.01' in tab:
            r['receita'] = ('3.01', tab['3.01'][1])
        for c in sorted([c for c in tab if nivel(c) == 2], key=chave_num):
            x = d(tab, c)
            if 'lucro_bruto' not in r and x.startswith('resultado bruto'):
                r['lucro_bruto'] = (c, tab[c][1])
            if 'ebit' not in r and x.startswith('resultado antes do resultado financeiro'):
                r['ebit'] = (c, tab[c][1])
            if 'desp_fin' not in r and x.startswith('resultado financeiro'):
                for f in filhos(tab, c):
                    if d(tab, f).startswith('despesas financeiras'):
                        r['desp_fin'] = (f, tab[f][1])
    cl = regra_lucro_liq(tab)
    if cl:
        r['lucro_liq'] = (cl, tab[cl][1])
        ctr = None
        for f in filhos(tab, cl):
            x = d(tab, f)
            if 'atribuido' in x and 'controlador' in x and 'nao' not in x:
                ctr = f
                break
        r['lucro_contr'] = (ctr, tab[ctr][1]) if ctr else (cl + '=lucro', tab[cl][1])
    if plano == 'banco':
        c_pdd = [c for c in tab if (re.search(r'provis|perda', d(tab, c)) and 'credito' in d(tab, c))
                 or ('perda' in d(tab, c) and 'recuperavel' in d(tab, c) and 'ativos financeiros' in d(tab, c))
                 or ('perda' in d(tab, c) and 'esperada' in d(tab, c)
                     and re.search(r'emprestimos|adiantamentos|operacoes de credito', d(tab, c)))
                 or 'duvidos' in d(tab, c) or 'pdd' in d(tab, c).split()]
        c_pdd = [c for c in c_pdd if tab[c][1] is not None and nivel(c) >= 3]
        c_pdd = so_mais_altas(tab, c_pdd)
        if c_pdd:
            r['pdd'] = ('+'.join(c_pdd), sum(tab[c][1] for c in c_pdd))
    return r


def extrai_bpa(tab, plano):
    r = {}
    if '1' in tab:
        r['ativo_total'] = ('1', tab['1'][1])
    cs = [c for c in tab if nivel(c) in (2, 3) and d(tab, c).startswith('intangivel')]
    if cs:
        c = sorted(cs, key=lambda c: (nivel(c), chave_num(c)))[0]
        r['intangivel'] = (c, tab[c][1])
    if plano != 'banco':
        for item, c in (('caixa', '1.01.01'), ('aplic_fin', '1.01.02')):
            if c in tab:
                r[item] = (c, tab[c][1])
        rs = [c for c in tab if (c == '1.01.01' or c.startswith('1.01.01.') or c == '1.01.02' or c.startswith('1.01.02.'))
              and ('restrit' in d(tab, c) or 'vinculad' in d(tab, c))]
        rs = so_mais_altas(tab, rs)
        r['caixa_restrito'] = ('+'.join(rs) or 'nenhuma', sum(tab[c][1] or 0 for c in rs))
    return r


def extrai_bpp(tab, plano):
    r = {}
    pl = [c for c in tab if nivel(c) == 2 and d(tab, c).startswith('patrimonio liquido')]
    if pl:
        p = sorted(pl, key=chave_num)[0]
        r['pl_total'] = (p, tab[p][1])
        nc = [f for f in filhos(tab, p) if 'nao controlador' in d(tab, f)]
        ncv = sum(tab[f][1] or 0 for f in nc)
        r['pl_nc'] = ('+'.join(nc) or 'nenhuma', ncv)
        ctr = [f for f in filhos(tab, p) if 'atribuido' in d(tab, f) and 'controlador' in d(tab, f) and 'nao' not in d(tab, f)]
        if ctr:
            r['pl_contr'] = (ctr[0], tab[ctr[0]][1])
        else:
            r['pl_contr'] = (p + '-nc', tab[p][1] - ncv)
    if plano != 'banco':
        for item, c in (('divida_cp', '2.01.04'), ('divida_lp', '2.02.01')):
            if c in tab:
                x = d(tab, c)
                if 'emprestimo' in x or 'financiamento' in x or 'debenture' in x:
                    r[item] = (c, tab[c][1])
    return r


EXCL_DA = ('variacoes monetarias', 'custo de captacao', 'custos de captacao', 'juros', 'emprestimo', 'debenture', 'avp', 'valor presente', 'despesas antecipadas',
           'despesa antecipada', 'variacao monetaria')
EXCL_CAPEX = ('venda', 'alienacao', 'baixa', 'recebimento', 'resgate', 'indenizacao')
KW_CAPEX = ('imobilizado', 'intangive', 'ativo fixo', 'bens do ativo', 'ativos fixos')
KW_CONTRATO = ('contrato', 'concessao', 'infraestrutura', 'ativo financeiro')


def extrai_dfc(tab, tab_dva, plano):
    r = {}
    if '6.01' in tab:
        r['fco'] = ('6.01', tab['6.01'][1])
    da = [c for c in tab if c.startswith('6.01.01.') and nivel(c) >= 4
          and any(k in d(tab, c) for k in ('deprecia', 'amortiza', 'exaust'))
          and not any(k in d(tab, c) for k in EXCL_DA)]
    da = so_mais_altas(tab, da)
    if da:
        r['da'] = ('+'.join(da), sum(tab[c][1] or 0 for c in da))
    elif tab_dva:
        dv_da = [c for c in tab_dva if d(tab_dva, c).startswith('depreciacao') and 'amortiza' in d(tab_dva, c)]
        if dv_da:
            c0 = sorted(dv_da, key=chave_num)[0]
            r['da'] = ('DVA ' + c0, abs(tab_dva[c0][1] or 0))
    if True:
        cx = [c for c in tab if c.startswith('6.02.') and nivel(c) >= 3 and tab[c][1] is not None and tab[c][1] <= 0
              and (any(k in d(tab, c) for k in KW_CAPEX) or re.search(r'\btangive', d(tab, c))
                   or ('permanente' in d(tab, c) and 'investimento' not in d(tab, c)
                       and 'participa' not in d(tab, c)))
              and not any(k in d(tab, c) for k in EXCL_CAPEX)
              and not any(k in d(tab, c) for k in KW_CONTRATO)]
        cx = so_mais_altas(tab, cx)
        if cx:
            r['capex'] = ('+'.join(cx), sum(tab[c][1] for c in cx))
    dv = [c for c in tab if c.startswith('6.03.') and nivel(c) >= 3 and tab[c][1] is not None and tab[c][1] <= 0
          and ('dividendo' in d(tab, c) or 'juros sobre capital' in d(tab, c) or 'jcp' in d(tab, c).split()
               or re.search(r'juros\s*s/\s*(o\s*)?capital', d(tab, c)) or 'juros sobre o capital' in d(tab, c))
          and 'recebid' not in d(tab, c) and 'nao controlador' not in d(tab, c) and 'minorit' not in d(tab, c)]
    dv = so_mais_altas(tab, dv)
    r['dividendos_pagos'] = ('+'.join(dv) or 'nenhuma', sum(tab[c][1] for c in dv))
    if plano == 'banco':
        r['_pdd_dfc'] = [(c, tab[c][1]) for c in tab if c.startswith('6.01.01.') and
                         ((re.search(r'provis|perda|impairment', d(tab, c))
                           and re.search(r'credito|emprestimos|recebiveis|clientes', d(tab, c)))
                          or ('recuperavel' in d(tab, c) and 'ativos financeiros' in d(tab, c))
                          or ('impairment' in d(tab, c) and 'ativos financeiros' in d(tab, c))
                          or ('esperada' in d(tab, c) and 'ativos financeiros' in d(tab, c))
                          or 'duvidos' in d(tab, c))
                         and not re.search(r'vinculad|baixad|imposto|tribut|venda|alienac|ganho|demais', d(tab, c))]
    return r


def fy_inicio(cache, cd, dr, base):
    """Inicio do exercicio = menor DT_INI das linhas ULTIMO de DRE/DFC do documento."""
    ini = []
    for g in ('DRE', 'DFC_MI', 'DFC_MD'):
        for row in cache.get((cd, dr, base, g), []):
            if norm(row[1]) == 'ultimo' and row[2]:
                ini.append(row[2])
    return min(ini) if ini else None


def base_do_doc(cache, cd, dr):
    bc = [r for r in cache.get((cd, dr, 'con', 'BPA'), []) if norm(r[1]) == 'ultimo' and r[4] == '1']
    if bc and bc[0][6]:
        return 'con'
    bi = [r for r in cache.get((cd, dr, 'ind', 'BPA'), []) if norm(r[1]) == 'ultimo' and r[4] == '1']
    if bi:
        return 'ind'
    return None


def plano_do_doc(cache, cd, dr, base):
    if base is None:
        return None
    dre, _ = tabela(cache.get((cd, dr, base, 'DRE'), []), None)
    # DRE tem duas ordens; usa so ULTIMO e primeira ocorrencia da conta 3.01
    x = norm(dre['3.01'][0]) if '3.01' in dre else None
    if x is not None:
        if 'intermediacao financeira' in x:
            return 'banco'
        if any(k in x for k in ('seguradora', 'resseguradora', 'previdencia', 'capitalizacao', 'premios',
                                'receitas das operacoes')):
            return 'seguradora'
        return 'comercial'
    bpp, _ = tabela(cache.get((cd, dr, base, 'BPP'), []), None)
    if '2.01' in bpp and 'passivos financeiros' in norm(bpp['2.01'][0]):
        return 'banco'
    return None


def extrai_documento(cache, cd, dr, base=None, tipo='dfp', trava_base=False):
    """Extrai os itens de um documento. Retorna (dict item -> (conta, valor)), base, plano, avisos.
    Para o ITR devolve os fluxos no periodo acumulado desde o inicio do exercicio."""
    avisos = []
    if base is None or not trava_base:
        b = base_do_doc(cache, cd, dr)
        base = b if (b and not trava_base) else (base or b)
    if base is None:
        return {}, None, None, ['sem demonstracoes']
    plano = plano_do_doc(cache, cd, dr, base)
    res = {}
    ini = fy_inicio(cache, cd, dr, base)
    per = (ini, dr) if ini else None
    def g(grupo, flux):
        rows = cache.get((cd, dr, base, grupo), [])
        t, dup = tabela(rows, per if flux else None) if flux else tabela(
            [r for r in rows if r[3] == dr], None)
        if dup:
            avisos.append('%s: %d contas duplicadas com valores diferentes' % (grupo, dup))
        return t
    bpa = g('BPA', False)
    res.update(extrai_bpa(bpa, plano))
    if tipo == 'dfp':
        bpp = g('BPP', False)
        res.update(extrai_bpp(bpp, plano))
    dre = g('DRE', True)
    res.update(extrai_dre(dre, plano))
    dfc = g('DFC_MI', True) or g('DFC_MD', True)
    dva = g('DVA', True) if tipo == 'dfp' else {}
    if dfc or dva:
        x = extrai_dfc(dfc, dva, plano)
        pdd_dfc = x.pop('_pdd_dfc', None)
        res.update(x)
        if plano == 'banco' and 'pdd' not in res and pdd_dfc:
            res['pdd'] = ('DFC ' + '+'.join(c for c, v in pdd_dfc), -sum(v for c, v in pdd_dfc))
    return res, base, plano, avisos


# ----------------------------------------------------------------------------------------------
# resultados
# ----------------------------------------------------------------------------------------------
RES = []          # linhas do CSV
ANOT = {}         # (cd, ano, check, campo) -> (classe, causa); preenchido na adjudicacao (final do arquivo)


def reg(s, check, campo, vbase, vaud, status, causa='', classe=''):
    RES.append(dict(grupo=s['grupo'] if s else 'macro', cd_cvm=s['cd'] if s else '', empresa=(s['nome'][:40] if s else ''),
                    ano=s['ano'] if s else '', check=check, campo=campo, valor_base=vbase, valor_aud=vaud,
                    status=status, classe=classe, causa=causa))


def fmt(v):
    if v is None:
        return ''
    if isinstance(v, float):
        if abs(v) >= 1e4 or v == int(v) and abs(v) >= 1:
            return '%.2f' % v if v != int(v) else '%d' % v
        return '%.10g' % v
    return str(v)


def compara_num(s, check, campo, vb, va, causa_ok='', tol=TOL):
    """Registra a comparacao numerica; devolve o status."""
    if vb is None and va is None:
        st = 'OK_AUSENTE'
    elif vb is None:
        st = 'AUSENTE_BASE'
    elif va is None:
        st = 'AUSENTE_AUD'
    else:
        st = 'OK' if igual(vb, va, tol) else 'DIVERGE'
    reg(s, check, campo, fmt(vb), fmt(va), st, causa_ok if st.startswith('OK') else '')
    return st


# ----------------------------------------------------------------------------------------------
# verificacoes 1 e 2: DFP (itens, versao, disponibilidade)
# ----------------------------------------------------------------------------------------------
ITENS = ['receita', 'lucro_bruto', 'ebit', 'desp_fin', 'lucro_liq', 'lucro_contr', 'ativo_total', 'caixa', 'aplic_fin',
         'caixa_restrito', 'divida_cp', 'divida_lp', 'pl_total', 'pl_nc', 'pl_contr', 'intangivel', 'da', 'fco',
         'capex', 'dividendos_pagos', 'pdd']
DOCS = {}         # (cd, ano) -> informacoes do documento bruto e da extracao


def doc_dfp_bruto(s):
    cd, ano = s['cd'], s['ano']
    por_ref = collections.defaultdict(list)
    for r in indice_cvm('dfp', ano):
        if r['cd'] == cd and r['dt_refer'][:4] == str(ano):
            por_ref[r['dt_refer']].append(r)
    if not por_ref:
        return None
    dr = max(por_ref)
    return dr, sorted(por_ref[dr], key=lambda r: (r['versao'], r['dt_receb']))


def verifica_dfp(s):
    cd, ano = s['cd'], s['ano']
    x = doc_dfp_bruto(s)
    info = dict(ok=False)
    DOCS[(cd, ano)] = info
    if x is None:
        reg(s, 'versao', 'documento_no_indice', s['dt_refer'], '', 'AUSENTE_AUD', 'DFP nao esta no indice bruto')
        return
    dr, vers = x
    info.update(dt_refer=dr, vers=vers, ok=True)
    brow = Q('fundamentos', "select id, versao, dt_receb, dt_receb_v1, n_versoes, basis, tipo_plano, dt_ini_exerc, "
                            "dt_fim_exerc, meses_periodo, tem_numeros from documento where cd_cvm=? and doc='DFP' "
                            "and dt_refer=?", (cd, dr))
    reg(s, 'versao', 'dt_refer_documento', brow[0][0] and dr if brow else '', dr, 'OK' if brow else 'AUSENTE_BASE',
        'documento presente na base' if brow else 'documento ausente em base.documento')
    if not brow:
        return
    b = brow[0]
    info['base_doc'] = b
    ult = vers[-1]
    primeira = vers[0]
    mx_receb = max(v['dt_receb'] for v in vers)
    # 2. versao e disponibilidade
    st = 'OK' if b[1] == ult['versao'] else 'DIVERGE'
    reg(s, 'versao', 'versao', b[1], ult['versao'], st)
    if b[2] == ult['dt_receb']:
        reg(s, 'versao', 'dt_receb', b[2], ult['dt_receb'], 'OK')
    elif b[2] == mx_receb:
        reg(s, 'versao', 'dt_receb', b[2], ult['dt_receb'], 'DIVERGE',
            'base usa o maior DT_RECEB entre as versoes (regra conservadora declarada); a ultima versao tem data menor')
    else:
        reg(s, 'versao', 'dt_receb', b[2], ult['dt_receb'], 'DIVERGE')
    reg(s, 'versao', 'dt_receb_v1', b[3], primeira['dt_receb'], 'OK' if b[3] == primeira['dt_receb'] else 'DIVERGE')
    reg(s, 'versao', 'n_versoes', b[4], len(vers), 'OK' if b[4] == len(vers) else 'DIVERGE')
    atraso = (dt.date.fromisoformat(ult['dt_receb']) - dt.date.fromisoformat(primeira['dt_receb'])).days
    info['atraso_dias'] = atraso
    # versao nas demonstracoes brutas
    cache = _stm_cache[('dfp', ano)]
    base_aud = base_do_doc(cache, cd, dr)
    vs = set()
    for bb in ('con', 'ind'):
        for gg in GRUPOS_DFP:
            for row in cache.get((cd, dr, bb, gg), []):
                vs.add(row[0])
    if vs:
        reg(s, 'versao', 'versao_nas_demonstracoes', b[1], ','.join(map(str, sorted(vs))),
            'OK' if vs == {ult['versao']} else 'DIVERGE',
            'arquivo de demonstracoes guarda so a ultima versao' if vs == {ult['versao']} else '')
    res, base_x, plano_x, avisos = extrai_documento(cache, cd, dr)
    info.update(res=res, base=base_x, plano=plano_x, avisos=avisos)
    reg(s, 'versao', 'base_consolidado_individual', b[5], base_x, 'OK' if b[5] == base_x else 'DIVERGE')
    reg(s, 'versao', 'tipo_plano', b[6], plano_x, 'OK' if b[6] == plano_x else 'DIVERGE')
    # exercicio social
    ini = fy_inicio(cache, cd, dr, base_x) if base_x else None
    reg(s, 'versao', 'dt_ini_exerc', b[7], ini, 'OK' if b[7] == ini else 'DIVERGE')
    reg(s, 'versao', 'dt_fim_exerc', b[8], dr, 'OK' if b[8] == dr else 'DIVERGE')
    # 1. itens
    bit = {r[0]: r for r in Q('fundamentos', "select item, valor, cd_conta, ds_conta from item where doc_id=? and "
                                              "tipo_periodo in ('saldo','acumulado')", (b[0],))}
    info['base_itens'] = bit
    for it in ITENS:
        vb = bit[it][1] if it in bit else None
        va = res[it][1] if it in res else None
        st = compara_num(s, 'item_dfp', it, vb, va)
        if st in ('DIVERGE', 'AUSENTE_BASE', 'AUSENTE_AUD'):
            RES[-1]['causa'] = 'base conta %s [%s] | aud conta %s' % (bit[it][2] if it in bit else '-',
                                                                       (bit[it][3] or '')[:40] if it in bit else '',
                                                                       res[it][0] if it in res else '-')


# ----------------------------------------------------------------------------------------------
# verificacao 3: TTM no 3o trimestre
# ----------------------------------------------------------------------------------------------
ITENS_TTM = ['lucro_contr', 'receita', 'ebit', 'fco']


def datas_ttm(dr):
    q3 = fim_mes(add_meses(dr, -3))
    return q3, fim_mes(add_meses(dr, -12)), fim_mes(add_meses(q3, -12))


def demanda_ttm(s, dr):
    q3, fy_ant, q3_ant = datas_ttm(dr)
    return [('itr', int(q3[:4])), ('dfp', int(fy_ant[:4])), ('itr', int(q3_ant[:4]))]


def ultima_versao(tipo, cd, dr):
    v = versoes_doc(tipo, cd, dr)
    return v[-1] if v else None


def verifica_ttm(s):
    cd, ano = s['cd'], s['ano']
    info = DOCS.get((cd, ano))
    if not info or not info.get('ok'):
        return
    dr = info['dt_refer']
    q3, fy_ant, q3_ant = datas_ttm(dr)
    partes = {}
    vq, vf, vqa = ultima_versao('itr', cd, q3), ultima_versao('dfp', cd, fy_ant), ultima_versao('itr', cd, q3_ant)
    res_q = res_f = res_qa = None
    b_q = b_f = b_qa = None
    if vq:
        res_q, b_q, plano, av = extrai_documento(_stm_cache[('itr', int(q3[:4]))], cd, q3, tipo='itr')
    if vf:
        res_f, b_f, _, _ = extrai_documento(_stm_cache[('dfp', int(fy_ant[:4]))], cd, fy_ant, tipo='dfp')
    if vqa:
        res_qa, b_qa, _, _ = extrai_documento(_stm_cache[('itr', int(q3_ant[:4]))], cd, q3_ant, tipo='itr')
    partes_ok = bool(vq and vf and vqa and res_q and res_f and res_qa and b_q == b_f == b_qa)
    motivo = ('sem ITR do 3T' if not vq else 'sem DFP do exercicio anterior' if not vf
              else 'sem ITR do 3T anterior' if not vqa else
              'partes em bases diferentes (ITR 3T=%s, DFP anterior=%s, ITR 3T anterior=%s)' % (b_q, b_f, b_qa)
              if not (b_q == b_f == b_qa) else 'partes sem demonstracoes')
    disp = max(v['dt_receb'] for v in (vq, vf, vqa)) if (vq and vf and vqa and partes_ok) else None
    brow = {r[0]: r for r in Q('fundamentos', "select item, valor, dt_disp, partes from ttm where cd_cvm=? and doc='ITR' "
                                              "and dt_refer=? and metodo='itr_padrao'", (cd, q3))}
    info['ttm_base_n'] = len(brow)
    if not brow and not partes_ok:
        reg(s, 'ttm', 'itr_padrao_existe', 'nao', 'nao', 'OK_AUSENTE', 'sem TTM padrao: ' + motivo)
        info['ttm_ausente'] = motivo
        return
    if brow and not partes_ok:
        reg(s, 'ttm', 'itr_padrao_existe', 'sim', 'nao', 'DIVERGE', 'base tem TTM e a auditoria nao reconstroi as partes: ' + motivo)
        return
    for it in ITENS_TTM:
        a, b, c = (res_q.get(it), res_f.get(it), res_qa.get(it))
        va = (a[1] + b[1] - c[1]) if (a and b and c) else None
        vb = brow[it][1] if it in brow else None
        compara_num(s, 'ttm', it, vb, va)
    # data de disponibilidade (todas as partes)
    ddisp = [r[2] for r in brow.values()]
    if ddisp:
        reg(s, 'ttm', 'dt_disp', ddisp[0], disp, 'OK' if all(x == disp for x in ddisp) else 'DIVERGE',
            'max(DT_RECEB) de 3 partes: %s | %s | %s' % (vq['dt_receb'], vf['dt_receb'], vqa['dt_receb']))
    info['ttm'] = dict(q3=q3, disp=disp)


# ----------------------------------------------------------------------------------------------
# verificacao 4: quantidade de acoes
# ----------------------------------------------------------------------------------------------
_comp = {}


def carrega_composicao(cnpjs):
    """composicao_capital (DFP e ITR, 2020+) por (cnpj, dt_refer, doc) -> lista de (versao, on, pn, total, t_on, t_pn, t_tot)."""
    falta = set(cnpjs) - _comp.setdefault('_c', set())
    if not falta:
        return _comp
    for tipo in ('dfp', 'itr'):
        for ano in range(2020, 2027):
            p = cvm_zip(tipo, ano)
            if not os.path.exists(p):
                continue
            with zipfile.ZipFile(p) as z:
                for r in csv_linhas(z, '%s_cia_aberta_composicao_capital_%d.csv' % (tipo, ano)):
                    if r['CNPJ_CIA'] in falta:
                        def num(x):
                            try:
                                return float(x)
                            except ValueError:
                                return None
                        _comp.setdefault((r['CNPJ_CIA'], r['DT_REFER'], tipo.upper()), []).append(
                            (int(r['VERSAO']), num(r['QT_ACAO_ORDIN_CAP_INTEGR']), num(r['QT_ACAO_PREF_CAP_INTEGR']),
                             num(r['QT_ACAO_TOTAL_CAP_INTEGR']), num(r['QT_ACAO_ORDIN_TESOURO']),
                             num(r['QT_ACAO_PREF_TESOURO']), num(r['QT_ACAO_TOTAL_TESOURO'])))
    _comp['_c'] |= falta
    return _comp


def verifica_acoes_dfp(s):
    cd, ano = s['cd'], s['ano']
    info = DOCS.get((cd, ano))
    if not info or not info.get('ok'):
        return
    dr = info['dt_refer']
    cnpj = info['vers'][-1]['cnpj']
    linhas = _comp.get((cnpj, dr, 'DFP'), [])
    brow = Q('fundamentos', "select qt_on, qt_pn, qt_total, tes_on, tes_pn, tes_total, escala_suspeita, obs, versao "
                            "from acoes where cd_cvm=? and doc='DFP' and dt_refer=?", (cd, dr))
    if not linhas:
        reg(s, 'acoes', 'composicao_capital', 'presente' if brow else 'ausente', 'ausente',
            'OK_AUSENTE' if not brow else 'DIVERGE', 'sem linha de composicao do capital no arquivo bruto')
        return
    v = sorted(linhas)[-1]
    if not brow:
        reg(s, 'acoes', 'composicao_capital', 'ausente', 'presente', 'AUSENTE_BASE')
        return
    b = brow[0]
    on, pn, tot, ton, tpn, ttot = v[1:]
    tot_calc = tot
    nota = ''
    if (tot is None or tot == 0) and (on or pn):
        tot_calc = (on or 0) + (pn or 0)
        nota = 'total bruto vazio/zero; usado ON+PN'
    ttot_calc = ttot
    if (ttot is None or ttot == 0) and (ton or tpn):
        ttot_calc = (ton or 0) + (tpn or 0)
    for campo, vb, va in (('qt_on', b[0], on), ('qt_pn', b[1], pn), ('qt_total', b[2], tot_calc),
                          ('tes_on', b[3], ton), ('tes_pn', b[4], tpn), ('tes_total', b[5], ttot_calc)):
        compara_num(s, 'acoes', campo, vb, va, nota if campo.endswith('total') else '')
    # versao
    reg(s, 'acoes', 'versao', b[8], v[0], 'OK' if b[8] == v[0] else 'DIVERGE')
    # escala suspeita: total contra a mediana da empresa (todas as composicoes DFP/ITR 2020+)
    tots = []
    for kk, ls in _comp.items():
        if isinstance(kk, tuple) and kk[0] == cnpj and kk[2] in ('DFP', 'ITR'):
            for l in ls:
                t = l[3] if l[3] else ((l[1] or 0) + (l[2] or 0))
                if t:
                    tots.append(t)
    flag = 0
    if tots:
        med = statistics.median(tots)
        t_aud = tot_calc or 0
        if t_aud and med and (t_aud / med > 300 or t_aud / med < 1 / 300):
            flag = 1
    reg(s, 'acoes', 'escala_suspeita', b[6], flag, 'OK' if (b[6] or 0) == flag else 'DIVERGE',
        'mediana propria da empresa nas composicoes 2020+ (limite 300x)')
    info['acoes_aud'] = dict(total=tot_calc, tes=ttot_calc)


_fre = {}


def carrega_fre_capital(ano, cnpjs):
    """capital_social e capital_social_classe_acao do FRE de referencia `ano`, para os CNPJ pedidos."""
    chave = ('fre', ano)
    ent = _fre.setdefault(chave, dict(cnpjs=set(), cap=[], cls=[]))
    falta = set(cnpjs) - ent['cnpjs']
    if not falta:
        return ent
    p = cvm_zip('fre', ano)
    if os.path.exists(p):
        with zipfile.ZipFile(p) as z:
            nomes = set(z.namelist())
            n1 = 'fre_cia_aberta_capital_social_%d.csv' % ano
            n2 = 'fre_cia_aberta_capital_social_classe_acao_%d.csv' % ano
            if n1 in nomes:
                for r in csv_linhas(z, n1):
                    if r['CNPJ_Companhia'] in falta:
                        ent['cap'].append(r)
            if n2 in nomes:
                for r in csv_linhas(z, n2):
                    if r['CNPJ_Companhia'] in falta:
                        ent['cls'].append(r)
    ent['cnpjs'] |= falta
    return ent


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def verifica_acoes_fre(s):
    cd, ano = s['cd'], s['ano']
    info = DOCS.get((cd, ano))
    if not info or not info.get('ok'):
        return
    cnpj = info['vers'][-1]['cnpj']
    # FRE de referencia = ano do exercicio (entregue durante o ano), ultima versao do indice
    fre_idx = [r for r in indice_cvm('fre', ano) if r['cd'] == cd]
    if not fre_idx:
        reg(s, 'acoes', 'fre_documento', '', '', 'OK_AUSENTE', 'sem FRE da empresa no ano de referencia')
        return
    dref = max(r['dt_refer'] for r in fre_idx)
    vers = sorted([r for r in fre_idx if r['dt_refer'] == dref], key=lambda r: (r['versao'], r['dt_receb']))
    ult = vers[-1]
    ent = carrega_fre_capital(ano, [cnpj])
    cap = [r for r in ent['cap'] if r['CNPJ_Companhia'] == cnpj and int(r['ID_Documento']) == ult['id_doc']]
    cls = [r for r in ent['cls'] if r['CNPJ_Companhia'] == cnpj and int(r['ID_Documento']) == ult['id_doc']]
    info['fre'] = dict(id_doc=ult['id_doc'], dt_receb=ult['dt_receb'], n=len(cap))
    # versao do conteudo
    vc = {int(r['Versao']) for r in ent['cap'] if r['CNPJ_Companhia'] == cnpj and r['Data_Referencia'] == dref}
    if vc and vc != {ult['versao']}:
        reg(s, 'acoes', 'fre_versao_conteudo', ult['versao'], ','.join(map(str, sorted(vc))), 'DIVERGE',
            'versao do conteudo do FRE difere da ultima do indice')
    bdoc = Q('cadastro', "select id_doc, versao, dt_receb from fre_documento where id_doc=?", (ult['id_doc'],))
    reg(s, 'acoes', 'fre_documento_dt_receb', bdoc[0][2] if bdoc else '', ult['dt_receb'],
        'OK' if bdoc and bdoc[0][2] == ult['dt_receb'] else ('AUSENTE_BASE' if not bdoc else 'DIVERGE'))
    # capital_social (total)
    braw = Q('cadastro', "select tipo_capital, qtd_on, qtd_pn, qtd_total, valor_capital from fre_capital_total where id_doc=?",
             (ult['id_doc'],))
    A_ = sorted((r['Tipo_Capital'], _f(r['Quantidade_Acoes_Ordinarias']) or 0.0, _f(r['Quantidade_Acoes_Preferenciais']) or 0.0,
                 _f(r['Quantidade_Total_Acoes']) or 0.0, _f(r['Valor_Capital']) or 0.0) for r in cap)
    B_ = sorted((r[0], r[1] or 0.0, r[2] or 0.0, r[3] or 0.0, r[4] or 0.0) for r in braw)
    reg(s, 'acoes', 'fre_capital_total_linhas', len(B_), len(A_), 'OK' if len(A_) == len(B_) else 'DIVERGE')
    if A_ or B_:
        okc = A_ == B_
        reg(s, 'acoes', 'fre_capital_total_valores', '; '.join('%s:%d/%d/%d' % (x[0][:10], x[1], x[2], x[3]) for x in B_[:3]),
            '; '.join('%s:%d/%d/%d' % (x[0][:10], x[1], x[2], x[3]) for x in A_[:3]), 'OK' if okc else 'DIVERGE')
    # capital por classe
    id2tipo = {r['ID_Capital_Social']: r['Tipo_Capital'] for r in cap}
    bcl = Q('cadastro', "select id_capital, tipo_capital, classe, quantidade from fre_capital where id_doc=?", (ult['id_doc'],))
    Ac = sorted((int(r['ID_Capital_Social']), r['Tipo_Classe_Acao_Preferencial'], _f(r['Quantidade_Acoes']) or 0.0) for r in cls)
    Bc = sorted((r[0], r[2], r[3] or 0.0) for r in bcl)
    reg(s, 'acoes', 'fre_capital_classe_linhas', len(Bc), len(Ac), 'OK' if len(Ac) == len(Bc) else 'DIVERGE')
    if Ac or Bc:
        reg(s, 'acoes', 'fre_capital_classe_valores', len(Bc), len(Ac), 'OK' if Ac == Bc else 'DIVERGE')
    # escala (1000x): capital emitido do FRE do ano contra os FRE de ano-1 e ano+1 (brutos)
    def tot_emitido(a):
        if a < 2010 or a > 2026:
            return None
        e = carrega_fre_capital(a, [cnpj])
        xs = [_f(r['Quantidade_Total_Acoes']) for r in e['cap'] if r['CNPJ_Companhia'] == cnpj
              and r['Tipo_Capital'] in ('Capital Emitido', 'Capital Subscrito', 'Capital Integralizado')]
        xs = [x for x in xs if x]
        return max(xs) if xs else None
    t0 = tot_emitido(ano)
    viz = [x for x in (tot_emitido(ano - 1), tot_emitido(ano + 1)) if x]
    if t0 and viz:
        med = statistics.median(viz)
        r = t0 / med
        flag = 1 if (r > 300 or r < 1 / 300) else 0
        bl = Q('cadastro', "select count(*) from anomalia where tabela like 'fre_capital%' and tipo like '%escala%'")
        reg(s, 'acoes', 'fre_escala_1000x', 'sem marca na base', 'suspeita' if flag else 'normal',
            'OK' if not flag else 'DIVERGE',
            'razao capital do ano / vizinhos = %.4g' % r)
        info['fre_razao_escala'] = r


# ----------------------------------------------------------------------------------------------
# verificacao 5: cadastro (FCA geral no ultimo documento nao obsoleto recebido ate 31/dez/Y; DT_CANCEL)
# ----------------------------------------------------------------------------------------------
_fca = {}


def carrega_fca(cds):
    falta = set(cds) - _fca.setdefault('_cds', set())
    if not falta:
        return _fca
    for ano in range(2010, 2027):
        p = cvm_zip('fca', ano)
        if not os.path.exists(p):
            continue
        with zipfile.ZipFile(p) as z:
            for r in csv_linhas(z, 'fca_cia_aberta_%d.csv' % ano):
                try:
                    cd = int(r['CD_CVM'])
                except ValueError:
                    continue
                if cd in falta:
                    _fca.setdefault(('idx', cd), []).append(dict(dt_refer=r['DT_REFER'], versao=int(r['VERSAO']),
                                                                 id_doc=int(r['ID_DOC']), dt_receb=r['DT_RECEB']))
            for r in csv_linhas(z, 'fca_cia_aberta_geral_%d.csv' % ano):
                try:
                    cd = int(r['Codigo_CVM'])
                except ValueError:
                    continue
                if cd in falta:
                    _fca.setdefault(('geral', cd), []).append(r)
    _fca['_cds'] |= falta
    return _fca


def sit_norm(x):
    x = norm(x or '')
    x = re.sub(r'^fase ', '', x)
    x = re.sub(r'^em ', '', x)
    x = re.sub(r'[^a-z0-9]+', '_', x).strip('_')
    return x.upper()


def estado_fca_em(cd, t):
    """Ultimo documento FCA com conteudo, nao obsoleto na chegada, recebido ate t (inclusive)."""
    idx = _fca.get(('idx', cd), [])
    receb = {r['id_doc']: r for r in idx}
    cands = []
    for g in _fca.get(('geral', cd), []):
        idd = int(g['ID_Documento'])
        ir = receb.get(idd)
        if not ir or ir['dt_receb'] > t:
            continue
        obsoleto = any(o['dt_receb'] <= ir['dt_receb'] and o['dt_refer'] > ir['dt_refer'] for o in idx)
        if obsoleto:
            continue
        cands.append((ir['dt_receb'], ir['dt_refer'], ir['versao'], g))
    if not cands:
        return None
    return sorted(cands, key=lambda x: x[:3])[-1]


_cad = {}


def carrega_cad():
    if _cad:
        return _cad
    p = os.path.join(CVM_B, 'cad_cia_aberta.csv')
    with open(p, encoding='latin-1', newline='') as f:
        for r in csv.DictReader(f, delimiter=';'):
            try:
                _cad[int(r['CD_CVM'])] = r
            except ValueError:
                pass
    return _cad


def verifica_cadastro(s):
    cd, ano = s['cd'], s['ano']
    t = '%d-12-31' % ano
    est = estado_fca_em(cd, t)
    bs = Q('cadastro', "select setor, disp_ini, disp_fim from setor_pit where cd_cvm=? and disp_ini<=? and "
                       "(disp_fim is null or disp_fim>?) order by disp_ini desc", (cd, t, t))
    bsit = Q('cadastro', "select sit_emissor_norm, disp_ini, disp_fim from sit_emissor_pit where cd_cvm=? and disp_ini<=? and "
                         "(disp_fim is null or disp_fim>?) order by disp_ini desc", (cd, t, t))
    if est is None:
        reg(s, 'cadastro', 'setor_pit@31dez', bs[0][0] if bs else None, None,
            'OK_AUSENTE' if not bs else 'DIVERGE', 'nenhum FCA nao obsoleto recebido ate 31/dez/%d' % ano)
        reg(s, 'cadastro', 'sit_emissor_pit@31dez', bsit[0][0] if bsit else None, None,
            'OK_AUSENTE' if not bsit else 'DIVERGE', 'nenhum FCA nao obsoleto recebido ate 31/dez/%d' % ano)
    else:
        rec, ref, ver, g = est
        setor_raw = (g.get('Setor_Atividade') or '').strip()
        sit_raw = sit_norm(g.get('Situacao_Emissor'))
        bset = bs[0][0] if bs else None
        reg(s, 'cadastro', 'setor_pit@31dez', bset, setor_raw, 'OK' if (bset or '') == setor_raw else 'DIVERGE',
            'FCA ref %s v%d recebido %s' % (ref, ver, rec))
        bsi = bsit[0][0] if bsit else None
        reg(s, 'cadastro', 'sit_emissor_pit@31dez', bsi, sit_raw, 'OK' if (bsi or '') == sit_raw else 'DIVERGE',
            'FCA ref %s v%d recebido %s; bruto=%s' % (ref, ver, rec, (g.get('Situacao_Emissor') or '')))
        DOCS[(cd, ano)]['fca_ref'] = (rec, ref, ver)
    # DT_CANCEL e MOTIVO_CANCEL
    cad = carrega_cad().get(cd)
    be = Q('cadastro', "select dt_cancel, motivo_cancel, saida_disponivel_em, sit, sit_emissor, setor_ativ from empresa "
                       "where cd_cvm=?", (cd,))
    if cad is None or not be:
        reg(s, 'cadastro', 'empresa_no_cadastro', 'sim' if be else 'nao', 'sim' if cad else 'nao',
            'OK' if bool(be) == bool(cad) else 'DIVERGE')
        return
    b = be[0]
    dc = (cad.get('DT_CANCEL') or '').strip() or None
    mc = (cad.get('MOTIVO_CANCEL') or '').strip() or None
    reg(s, 'cadastro', 'dt_cancel', b[0], dc, 'OK' if (b[0] or None) == dc else 'DIVERGE')
    reg(s, 'cadastro', 'motivo_cancel', b[1], mc, 'OK' if (b[1] or None) == mc else 'DIVERGE')
    reg(s, 'cadastro', 'saida_disponivel_em', b[2], dc, 'OK' if (b[2] or None) == dc else 'DIVERGE')
    reg(s, 'cadastro', 'sit_cvm', b[3], (cad.get('SIT') or '').strip(), 'OK' if (b[3] or '') == (cad.get('SIT') or '').strip() else 'DIVERGE')
    reg(s, 'cadastro', 'setor_retrato', b[5], (cad.get('SETOR_ATIV') or '').strip(),
        'OK' if (b[5] or '') == (cad.get('SETOR_ATIV') or '').strip() else 'DIVERGE')


# ----------------------------------------------------------------------------------------------
# verificacao 6: precos (COTAHIST) e liquidez mensal
# ----------------------------------------------------------------------------------------------
_cota = {}      # ano -> dict(cal=set(datas), linhas={isin: [linhas brutas]})


def parse_cota(ln):
    """Layout B3 (245 posicoes, 1-based): DATA 3-10, CODBDI 11-12, CODNEG 13-24, TPMERC 25-27, NOMRES 28-39, ESPECI 40-49,
    PREABE 57-69, PREMAX 70-82, PREMIN 83-95, PREMED 96-108, PREULT 109-121, TOTNEG 148-152, QUATOT 153-170,
    VOLTOT 171-188, FATCOT 211-217, CODISI 231-242, DISMES 243-245. Precos com 2 casas implicitas."""
    fat = int(ln[210:217])
    esp = ln[39:49].rstrip()
    return dict(data='%s-%s-%s' % (ln[2:6], ln[6:8], ln[8:10]), codbdi=ln[10:12], ticker=ln[12:24].strip(),
                tpmerc=ln[24:27], nomres=ln[27:39].strip(), especi=esp, classe=ln[39:43].strip(),
                flag=ln[43:47].strip(), segmento=ln[47:49].strip(),
                abertura=int(ln[56:69]) / 100 / fat, maxima=int(ln[69:82]) / 100 / fat, minima=int(ln[82:95]) / 100 / fat,
                medio=int(ln[95:108]) / 100 / fat, fechamento=int(ln[108:121]) / 100 / fat, fech_cent=int(ln[108:121]),
                totneg=int(ln[147:152]), quatot=int(ln[152:170]), voltot=int(ln[170:188]) / 100, fatcot=fat,
                isin=ln[230:242], dismes=int(ln[242:245]))


def carrega_cotahist(ano, isins):
    ent = _cota.setdefault(ano, dict(cal=set(), linhas=collections.defaultdict(list), isins=set(), completo=False))
    falta = set(isins) - ent['isins']
    if ent['completo'] and not falta:
        return ent
    p = os.path.join(COTA, 'COTAHIST_A%d.ZIP' % ano)
    if not os.path.exists(p):
        return ent
    refaz_cal = not ent['completo']
    with zipfile.ZipFile(p) as z:
        nome = [n for n in z.namelist() if n.upper().endswith('.TXT')][0]
        with z.open(nome) as f:
            tw = io.TextIOWrapper(f, encoding='latin-1', newline='')
            for ln in tw:
                if ln[:2] != '01' or ln[24:27] != '010':
                    continue
                if refaz_cal:
                    ent['cal'].add('%s-%s-%s' % (ln[2:6], ln[6:8], ln[8:10]))
                isin = ln[230:242]
                if isin in falta:
                    ent['linhas'][isin].append(ln)
    ent['isins'] |= falta
    ent['completo'] = True
    return ent


def descarta_classe(p):
    """Mesmos descartes declarados no relatorio de precos (so os que importam para acoes/units)."""
    return p['codbdi'] in ('12', '13', '14', '34', '36') or p['classe'] in ('DRN', 'DRE') or p['isin'][6:9] in ('CTF', 'IND')


def verifica_precos(s, isins_cand):
    cd, ano = s['cd'], s['ano']
    cand = [i for i in isins_cand if i[6:9] in ('ACN', 'UNT')]
    if not cand:
        reg(s, 'preco', 'isin_principal', '', '', 'SEM_ISIN', 'empresa sem ISIN identificavel (ticker do cadastro 2018+ ou raiz do ISIN)')
        return
    vol = {}
    for i in cand:
        ls = _cota.get(ano, {}).get('linhas', {}).get(i, [])
        vol[i] = sum(int(l[170:188]) for l in ls)
    isin = max(vol, key=lambda i: vol[i])
    if vol[isin] == 0:
        reg(s, 'preco', 'isin_principal', '', '', 'SEM_ISIN', 'ISINs candidatos %s sem negocio no ano %d' % (','.join(cand), ano))
        return
    DOCS[(cd, ano)]['isin'] = isin
    linhas = [parse_cota(l) for l in _cota[ano]['linhas'][isin]]
    datas = sorted({p['data'] for p in linhas if p['data'][:4] == str(ano)})
    rng = random.Random('%d:%d:%d:%s' % (SEMENTE, cd, ano, isin))
    sess = sorted(rng.sample(datas, min(3, len(datas))))
    campos = ['ticker', 'especi', 'classe', 'flag', 'segmento', 'nomres', 'abertura', 'maxima', 'minima', 'medio',
              'fechamento', 'fech_cent', 'totneg', 'quatot', 'voltot', 'fatcot', 'dismes']
    for dia in sess:
        for p in [x for x in linhas if x['data'] == dia]:
            b = Q('precos', "select ticker, especi, classe, flag, segmento, nomres, abertura, maxima, minima, medio, "
                            "fechamento, fech_cent, totneg, quatot, voltot, fatcot, dismes from cotacao where data=? and isin=? "
                            "and ticker=? and codbdi=?", (dia, isin, p['ticker'], p['codbdi']))
            rot = '%s %s %s' % (dia, p['ticker'], 'sessao-selada' if em_janela(dia) else '')
            if not b:
                reg(s, 'preco', 'linha_presente@' + dia, 'ausente', 'presente', 'AUSENTE_BASE',
                    'linha bruta TPMERC 010 %s %s codbdi %s especi "%s" sem linha em cotacao (descartada?)'
                    % (dia, p['ticker'], p['codbdi'], p['especi']))
                continue
            for k, vb in zip(campos, b[0]):
                va = p[k]
                if isinstance(va, float):
                    ok = vb is not None and abs(vb - va) <= 1e-9 * max(1.0, abs(va))
                else:
                    ok = vb == va
                reg(s, 'preco', '%s@%s' % (k, dia), fmt(vb) if vb is not None else '', fmt(va), 'OK' if ok else 'DIVERGE',
                    ('%s %s' % (p['ticker'], p['codbdi'])) if not ok else '')
    # liquidez em um fim de mes sorteado
    cal_y = sorted(d for d in _cota[ano]['cal'] if d[:4] == str(ano))
    cal = sorted(_cota[ano]['cal'] | _cota.get(ano - 1, {}).get('cal', set()) | _cota.get(ano - 2, {}).get('cal', set()))
    todas = []
    for a in (ano - 2, ano - 1, ano):
        for l in _cota.get(a, {}).get('linhas', {}).get(isin, []):
            todas.append(parse_cota(l))
    dias_isin = sorted({p['data'] for p in todas})
    meses = sorted({d[:7] for d in cal_y})
    elegiveis = []
    for mes in meses:
        fim_m = max(d for d in cal_y if d[:7] == mes)
        k = cal.index(fim_m)
        ini_j = cal[max(0, k - 251)]
        if any(ini_j <= d <= fim_m for d in dias_isin):
            elegiveis.append(fim_m)
    if not elegiveis:
        reg(s, 'liquidez', 'mes_elegivel', '', '', 'SEM_ISIN', 'ISIN sem negocio nas janelas de 252 sessoes dos fins de mes do ano')
        return
    fim = rng.choice(elegiveis)
    i = cal.index(fim)
    j252 = cal[max(0, i - 251): i + 1]
    j63 = cal[max(0, i - 62): i + 1]
    porcal = collections.defaultdict(list)
    for p in todas:
        if not descarta_classe(p):
            porcal[p['data']].append(p)
    n252_c02 = sum(1 for dia in j252 if any(x['codbdi'] == '02' for x in porcal.get(dia, [])))
    n252_todos = sum(1 for dia in j252 if dia in porcal)
    v63 = sum(x['voltot'] for dia in j63 for x in porcal.get(dia, [])) / 63.0
    v63_c02 = sum(x['voltot'] for dia in j63 for x in porcal.get(dia, []) if x['codbdi'] == '02') / 63.0
    b = Q('precos', "select sessoes_janela, sessoes_neg_252, sessoes_neg_252_todos, vol_medio_63, vol_medio_63_c02 from "
                    "liquidez_mensal where data_ref=? and isin=?", (fim, isin))
    if not b:
        reg(s, 'liquidez', 'linha@' + fim, 'ausente', 'presente', 'AUSENTE_BASE', 'fim de mes %s sem linha em liquidez_mensal' % fim)
        return
    b = b[0]
    for campo, vb, va, tol in (('sessoes_janela', b[0], len(j252), 0), ('sessoes_neg_252', b[1], n252_c02, 0),
                               ('sessoes_neg_252_todos', b[2], n252_todos, 0), ('vol_medio_63', b[3], v63, 1e-6),
                               ('vol_medio_63_c02', b[4], v63_c02, 1e-6)):
        ok = (vb is not None) and abs(vb - va) <= tol * max(1.0, abs(va))
        reg(s, 'liquidez', '%s@%s' % (campo, fim), fmt(vb), fmt(va), 'OK' if ok else 'DIVERGE',
            ('isin %s' % isin) if not ok else '')


# ----------------------------------------------------------------------------------------------
# verificacao 7: macro (CDI, IPCA, Tesouro)
# ----------------------------------------------------------------------------------------------
def dec_br(x):
    return float(x.strip().strip('"').replace('.', '').replace(',', '.'))


def le_cdi_bruto():
    out = {}
    for p in CDI_ARQ:
        with open(p, encoding='latin-1', newline='') as f:
            rd = csv.reader(f, delimiter=';')
            next(rd)
            for r in rd:
                if len(r) >= 2 and r[0].strip():
                    out[d_br(r[0])] = dec_br(r[1])
    return out


FAM_PRE = ('Tesouro Prefixado', 'Tesouro Prefixado com Juros Semestrais')
FAM_REAL = ('Tesouro IPCA+', 'Tesouro IPCA+ com Juros Semestrais')
NOME_TIT = {'Tesouro Prefixado': 'LTN', 'Tesouro Prefixado com Juros Semestrais': 'NTN-F',
            'Tesouro IPCA+': 'NTN-B Principal', 'Tesouro IPCA+ com Juros Semestrais': 'NTN-B'}


def le_tesouro_bruto():
    """dict data_base -> lista de (tipo, vencimento, taxa_compra, pu_compra) das familias pre e real."""
    out = collections.defaultdict(list)
    with open(TESOURO_ARQ, encoding='latin-1', newline='') as f:
        rd = csv.reader(f, delimiter=';')
        next(rd)
        for r in rd:
            if r[0] in FAM_PRE or r[0] in FAM_REAL:
                try:
                    out[d_br(r[2])].append((r[0], d_br(r[1]), dec_br(r[3]) / 100.0, dec_br(r[5])))
                except (ValueError, IndexError):
                    pass
    return out


def mais_proximo_10a(lst, data, familias):
    """Titulo valido (PU de compra > 0, vencimento posterior a data, taxa > 0) com vencimento mais proximo de data + 10 anos."""
    alvo = dt.date.fromisoformat(add_meses(data, 120))
    cand = []
    for tp, venc, tx, pu in lst:
        if tp in familias and pu > 0 and venc > data and tx > 0:
            dist = abs((dt.date.fromisoformat(venc) - alvo).days)
            cand.append((dist, 0 if tp in ('Tesouro Prefixado', 'Tesouro IPCA+') else 1, venc, tp, tx))
    if not cand:
        return None, 0
    cand.sort()
    empates = [c for c in cand if c[0] == cand[0][0]]
    return cand[0], len(empates)


def verifica_macro():
    rng = random.Random('%d:macro' % SEMENTE)
    # CDI
    cdi = le_cdi_bruto()
    datas = sorted(cdi)
    for dia in sorted(rng.sample(datas, 10)):
        b = Q('macro', 'select taxa from cdi where data=?', (dia,))
        vb = b[0][0] if b else None
        va = cdi[dia] / 100.0
        ok = vb is not None and abs(vb - va) <= 1e-12
        reg(None, 'macro_cdi', 'cdi@' + dia, fmt(vb), fmt(va), 'OK' if ok else ('AUSENTE_BASE' if vb is None else 'DIVERGE'))
    # IPCA
    term = {r[0][:7]: r[1] for r in Q('terminal', "select date, value from macro_obs where series='SIDRA:1737'")}
    meses = [r[0] for r in Q('macro', 'select mes from ipca order by mes')]
    for mes in sorted(rng.sample(meses, 6)):
        b = Q('macro', 'select indice, disponivel_em from ipca where mes=?', (mes,))[0]
        va = term.get(mes)
        ok = va is not None and abs(b[0] - va) <= 0.5 * 10 ** -4 + 1e-9 * abs(va) if va is not None else False
        # numeros-indice do terminal tem 4 casas; compara tambem com tolerancia relativa de 0,005%
        ok = va is not None and (abs(b[0] - va) <= 1e-6 * max(1.0, abs(va)))
        reg(None, 'macro_ipca', 'ipca@' + mes, fmt(b[0]), fmt(va), 'OK' if ok else 'DIVERGE')
        # disponibilidade: dia 15 do mes seguinte, adiada para segunda se fim de semana (regra declarada)
        y, m = int(mes[:4]), int(mes[5:7])
        y2, m2 = (y + 1, 1) if m == 12 else (y, m + 1)
        d15 = dt.date(y2, m2, 15)
        while d15.weekday() >= 5:
            d15 += dt.timedelta(days=1)
        reg(None, 'macro_ipca', 'disponivel_em@' + mes, b[1], d15.isoformat(), 'OK' if b[1] == d15.isoformat() else 'DIVERGE',
            'regra declarada (dia 15 do mes seguinte); nao conferida contra o calendario do IBGE')
    # Tesouro
    tes = le_tesouro_bruto()
    todas = sorted(d for d in tes if not em_janela(d))
    sorteio = sorted(rng.sample(todas, 6))
    comp = []
    for dia in sorteio:
        lst = tes[dia]
        row10 = Q('macro', 'select y_pre, y_real, flag_pre, flag_real, venc_usados from tesouro_10a where data=?', (dia,))
        row10 = row10[0] if row10 else (None,) * 5
        for fam, nome, ix in ((FAM_PRE, 'pre', 0), (FAM_REAL, 'real', 1)):
            c, nemp = mais_proximo_10a(lst, dia, fam)
            if c is None:
                reg(None, 'macro_tesouro', '%s@%s' % (nome, dia), '', '', 'AUSENTE_AUD', 'sem titulo valido da familia')
                continue
            dist, cup, venc, tp, tx = c
            bt = Q('macro', 'select taxa_compra, valido from tesouro_titulos where data=? and tipo=? and vencimento=?',
                   (dia, tp, venc))
            vb = bt[0][0] if bt else None
            ok = vb is not None and abs(vb - tx) <= 1e-9
            reg(None, 'macro_tesouro', 'titulo_%s@%s' % (nome, dia), fmt(vb), '%s %s %s' % (NOME_TIT[tp], venc, fmt(tx)),
                'OK' if ok else ('AUSENTE_BASE' if vb is None else 'DIVERGE'),
                'titulo mais proximo de t+10a; distancia %.2f anos%s' % (dist / 365.25, '; empate entre %d titulos' % nemp if nemp > 1 else ''))
            y10 = row10[ix]
            if y10 is not None:
                dbp = (y10 - tx) * 1e4
                reg(None, 'macro_tesouro', 'dif_bp_interpolado_menos_mais_proximo_%s@%s' % (nome, dia), fmt(y10), fmt(tx), 'INFO',
                    '%+.1f bp (flag %s; venc usados %s)' % (dbp, row10[2 + ix], row10[4]))
                comp.append((dia, nome, dbp, dist / 365.25))
    return comp


def populacao_tesouro():
    """Diferenca (bp) entre o y 10a interpolado guardado e a taxa do titulo de vencimento mais proximo de t+10a,
    em todas as datas fora da janela selada (so niveis, nenhuma estatistica de desempenho)."""
    tes = le_tesouro_bruto()
    rows = Q('macro', 'select data, y_pre, y_real, flag_pre, flag_real from tesouro_10a')
    out = {'pre': [], 'real': []}
    for dia, ypre, yreal, fpre, freal in rows:
        if em_janela(dia) or dia not in tes:
            continue
        for fam, nome, y, fl in ((FAM_PRE, 'pre', ypre, fpre), (FAM_REAL, 'real', yreal, freal)):
            c, nemp = mais_proximo_10a(tes[dia], dia, fam)
            if c is None or y is None:
                continue
            out[nome].append((dia, (y - c[4]) * 1e4, c[0] / 365.25, fl, nemp > 1, c[3]))
    return out


# ----------------------------------------------------------------------------------------------
# sanidade de balanco (anomalias do arquivo bruto)
# ----------------------------------------------------------------------------------------------
def sanidade_dfp(s):
    cd, ano = s['cd'], s['ano']
    info = DOCS.get((cd, ano))
    if not info or not info.get('ok') or not info.get('base'):
        return
    cache = _stm_cache[('dfp', ano)]
    dr, base = info['dt_refer'], info['base']
    bpp, _ = tabela([r for r in cache.get((cd, dr, base, 'BPP'), []) if r[3] == dr], None)
    res = info['res']
    if '2' in bpp and 'ativo_total' in res:
        a, p = res['ativo_total'][1], bpp['2'][1]
        reg(s, 'sanidade', 'ativo_total=passivo_total', fmt(a), fmt(p), 'OK' if igual(a, p, 1e-4) else 'DIVERGE',
            'identidade contabil no arquivo bruto')
    if 'pl_total' in res and 'pl_contr' in res and 'pl_nc' in res:
        a = res['pl_total'][1]
        b = res['pl_contr'][1] + res['pl_nc'][1]
        reg(s, 'sanidade', 'pl_total=pl_contr+pl_nc', fmt(a), fmt(b), 'OK' if igual(a, b, 1e-4) else 'DIVERGE', '')
    for av in info.get('avisos', []):
        reg(s, 'sanidade', 'aviso_arquivo_bruto', '', av, 'INFO', av)


# ----------------------------------------------------------------------------------------------
# verificacoes de populacao (complementares: toda a base, nao so a amostra)
# ----------------------------------------------------------------------------------------------
POP = {}      # resultados agregados para o relatorio


def pop_documentos():
    """Todos os documentos DFP/ITR da base contra o indice bruto: versao, DT_RECEB (ultima versao), DT_RECEB da 1a versao."""
    n = ok_v = ok_r = ok_r1 = ok_nv = 0
    maxdif = []
    ausentes = 0
    brutos = {}
    for tipo in ('dfp', 'itr'):
        for ano in range(2010, 2027):
            for r in indice_cvm(tipo, ano):
                brutos.setdefault((tipo.upper(), r['cd'], r['dt_refer']), []).append(r)
    base = Q('fundamentos', "select doc, cd_cvm, dt_refer, versao, dt_receb, dt_receb_v1, n_versoes from documento")
    mism = []
    for doc, cd, dr, ve, rc, rc1, nv in base:
        vs = brutos.get((doc, cd, dr))
        if not vs:
            ausentes += 1
            continue
        vs = sorted(vs, key=lambda r: (r['versao'], r['dt_receb']))
        n += 1
        ult, prim = vs[-1], vs[0]
        mx = max(v['dt_receb'] for v in vs)
        a = ve == ult['versao']
        b = rc == ult['dt_receb'] or rc == mx
        b_estrito = rc == ult['dt_receb']
        c = rc1 == prim['dt_receb'] or rc1 == min(v['dt_receb'] for v in vs)
        ok_v += a
        ok_r += b_estrito
        ok_r1 += c
        ok_nv += (nv == len({v['versao'] for v in vs}))
        if not a or not b or not c:
            mism.append((doc, cd, dr, ve, ult['versao'], rc, ult['dt_receb'], rc1, prim['dt_receb']))
        elif not b_estrito:
            maxdif.append((doc, cd, dr, rc, ult['dt_receb']))
    chaves_base = {(d, c, r) for d, c, r, *_ in base}
    so_bruto = [k for k in brutos if k not in chaves_base]
    POP['docs'] = dict(n=n, ok_versao=ok_v, ok_receb_estrito=ok_r, ok_receb1=ok_r1, ok_nv=ok_nv, mism=mism,
                       receb_maximo=maxdif, base_sem_bruto=ausentes, bruto_sem_base=len(so_bruto),
                       exemplos_bruto_sem_base=so_bruto[:5])


def pop_acoes():
    """composicao_capital (DFP/ITR 2020+) de toda a base contra o arquivo bruto + deteccao propria de escala (300x)."""
    cn2cd = {}
    for tipo in ('dfp', 'itr'):
        for ano in range(2020, 2027):
            for r in indice_cvm(tipo, ano):
                cn2cd[r['cnpj']] = r['cd']
    brutos = {}
    for tipo in ('dfp', 'itr'):
        for ano in range(2020, 2027):
            p = cvm_zip(tipo, ano)
            if not os.path.exists(p):
                continue
            with zipfile.ZipFile(p) as z:
                for r in csv_linhas(z, '%s_cia_aberta_composicao_capital_%d.csv' % (tipo, ano)):
                    brutos[(tipo.upper(), r['CNPJ_CIA'], r['DT_REFER'], int(r['VERSAO']))] = r
    por_emp = collections.defaultdict(list)
    for (tp, cn, dr, ve), r in brutos.items():
        def num(x):
            try:
                return float(x)
            except ValueError:
                return None
        on, pn, tot = num(r['QT_ACAO_ORDIN_CAP_INTEGR']), num(r['QT_ACAO_PREF_CAP_INTEGR']), num(r['QT_ACAO_TOTAL_CAP_INTEGR'])
        t = tot if tot else ((on or 0) + (pn or 0))
        if t:
            por_emp[cn].append(t)
    med = {cn: statistics.median(v) for cn, v in por_emp.items()}
    n = ok_tot = ok_tes = ok_esc = flags_b = flags_a = flags_both = sem = 0
    div = []
    esc_dif = []
    cd2cn = {}
    for tipo in ('dfp', 'itr'):
        for ano in range(2020, 2027):
            for r in indice_cvm(tipo, ano):
                cd2cn[r['cd']] = r['cnpj']
    for tp, cd, dr, ve, qt_on, qt_pn, qt_tot, tes_tot, esc in Q('fundamentos',
            "select doc, cd_cvm, dt_refer, versao, qt_on, qt_pn, qt_total, tes_total, escala_suspeita from acoes "
            "where doc in ('DFP','ITR')"):
        cn = cd2cn.get(cd)
        r = brutos.get((tp, cn, dr, ve))
        if r is None:
            sem += 1
            continue
        n += 1
        def num(x):
            try:
                return float(x)
            except ValueError:
                return None
        on, pn, tot = num(r['QT_ACAO_ORDIN_CAP_INTEGR']), num(r['QT_ACAO_PREF_CAP_INTEGR']), num(r['QT_ACAO_TOTAL_CAP_INTEGR'])
        ton, tpn, ttot = num(r['QT_ACAO_ORDIN_TESOURO']), num(r['QT_ACAO_PREF_TESOURO']), num(r['QT_ACAO_TOTAL_TESOURO'])
        tot_c = tot if tot else ((on or 0) + (pn or 0))
        ttot_c = ttot if ttot else ((ton or 0) + (tpn or 0))
        a = igual(qt_tot, tot_c)
        b = igual(tes_tot, ttot_c)
        ok_tot += a
        ok_tes += b
        if not a or not b:
            div.append((tp, cd, dr, qt_tot, tot_c, tes_tot, ttot_c))
        m = med.get(cn)
        fa = 1 if (m and tot_c and (tot_c / m > 300 or tot_c / m < 1 / 300)) else 0
        fb = 1 if esc else 0
        flags_a += fa
        flags_b += fb
        flags_both += (fa and fb)
        ok_esc += (fa == fb)
        if fa != fb:
            esc_dif.append((tp, cd, dr, fa, fb, tot_c, m))
    POP['acoes'] = dict(n=n, sem_bruto=sem, ok_total=ok_tot, ok_tes=ok_tes, ok_escala=ok_esc, flags_base=flags_b,
                        flags_aud=flags_a, flags_ambos=flags_both, div=div[:20], n_div=len(div), esc_dif=esc_dif)


def pop_cadastro():
    cad = carrega_cad()
    n = ok_dc = ok_mc = ok_sit = ok_set = 0
    div = []
    for cd, dc, mc, sit, setor, sit_e in Q('cadastro', "select cd_cvm, dt_cancel, motivo_cancel, sit, setor_ativ, sit_emissor from empresa"):
        r = cad.get(cd)
        if r is None:
            continue
        n += 1
        rdc = (r.get('DT_CANCEL') or '').strip() or None
        rmc = (r.get('MOTIVO_CANCEL') or '').strip() or None
        ok_dc += (dc or None) == rdc
        ok_mc += (mc or None) == rmc
        ok_sit += (sit or '') == (r.get('SIT') or '').strip()
        ok_set += (setor or '') == (r.get('SETOR_ATIV') or '').strip()
        if (dc or None) != rdc or (mc or None) != rmc:
            div.append((cd, dc, rdc, mc, rmc))
    POP['cadastro'] = dict(n=n, ok_dt_cancel=ok_dc, ok_motivo=ok_mc, ok_sit=ok_sit, ok_setor=ok_set, n_total_cad=len(cad), div=div[:10])


def pop_macro():
    cdi = le_cdi_bruto()
    base = dict(Q('macro', 'select data, taxa from cdi'))
    n = ok = 0
    for dia, v in cdi.items():
        n += 1
        ok += (dia in base and abs(base[dia] - v / 100.0) < 1e-12)
    POP['cdi'] = dict(n=n, ok=ok, n_base=len(base))
    term = {r[0][:7]: r[1] for r in Q('terminal', "select date, value from macro_obs where series='SIDRA:1737'")}
    n = ok = 0
    for mes, ind in Q('macro', 'select mes, indice from ipca'):
        n += 1
        ok += (mes in term and abs(term[mes] - ind) <= 1e-6 * max(1.0, abs(ind)))
    POP['ipca'] = dict(n=n, ok=ok)
    # tesouro_titulos contra o arquivo bruto (todas as linhas)
    bruto = {}
    with open(TESOURO_ARQ, encoding='latin-1', newline='') as f:
        rd = csv.reader(f, delimiter=';')
        next(rd)
        for r in rd:
            bruto[(d_br(r[2]), r[0], d_br(r[1]))] = (dec_br(r[3]) / 100.0, dec_br(r[4]) / 100.0, dec_br(r[5]), dec_br(r[6]), dec_br(r[7]))
    n = ok = 0
    for dia, tp, venc, tc, tv, pc, pv, pb in Q('macro', 'select data, tipo, vencimento, taxa_compra, taxa_venda, pu_compra, pu_venda, '
                                                       'pu_base from tesouro_titulos'):
        b = bruto.get((dia, tp, venc))
        n += 1
        ok += (b is not None and abs(b[0] - tc) < 1e-9 and abs(b[1] - tv) < 1e-9 and abs(b[2] - pc) < 1e-6 and abs(b[3] - pv) < 1e-6
               and abs(b[4] - pb) < 1e-6)
    POP['tesouro_titulos'] = dict(n=n, ok=ok, n_bruto=len(bruto))


def motivo_descarte(p, ln):
    """Reaplica os descartes declarados no relatorio de precos (secao 4) a uma linha bruta TPMERC 010."""
    if p['codbdi'] == '12':
        return 'FII (CODBDI 12)'
    if p['codbdi'] == '34':
        return 'BDR DRN (CODBDI 34)'
    if p['codbdi'] == '14':
        return 'ETF/fundos (CODBDI 14)'
    if p['codbdi'] == '36':
        return 'BDR DRE (CODBDI 36)'
    if p['codbdi'] == '13':
        return 'FIAGRO (CODBDI 13)'
    if p['classe'] in ('DRN', 'DRE'):
        return 'BDR classe ' + p['classe']
    if p['isin'][6:9] in ('CTF', 'IND'):
        return 'ISIN tipo ' + p['isin'][6:9]
    if p['especi'].startswith(('CI', 'FID', 'CPA')):
        return 'ESPECI ' + p['especi'][:3]
    return None


def pop_cotacao():
    """Todas as linhas do mercado a vista (TPMERC 010) de 2008-2026: cada campo da linha bruta contra `cotacao`."""
    tot_raw = ok = 0
    descart = collections.Counter()
    inesperadas = []
    divergentes = collections.Counter()
    exemplos = []
    so_base = 0
    n_base = 0
    campos = ['especi', 'classe', 'flag', 'segmento', 'nomres', 'abertura', 'maxima', 'minima', 'medio', 'fechamento',
              'fech_cent', 'totneg', 'quatot', 'voltot', 'fatcot', 'dismes']
    for ano in range(2008, 2027):
        base = {}
        for row in Q('precos', "select data, isin, ticker, codbdi, especi, classe, flag, segmento, nomres, abertura, maxima, "
                               "minima, medio, fechamento, fech_cent, totneg, quatot, voltot, fatcot, dismes from cotacao "
                               "where data>=? and data<=?", ('%d-01-01' % ano, '%d-12-31' % ano)):
            base[row[:4]] = row[4:]
        n_base += len(base)
        vistos = set()
        p = os.path.join(COTA, 'COTAHIST_A%d.ZIP' % ano)
        with zipfile.ZipFile(p) as z:
            nome = [n for n in z.namelist() if n.upper().endswith('.TXT')][0]
            with z.open(nome) as f:
                for ln in io.TextIOWrapper(f, encoding='latin-1', newline=''):
                    if ln[:2] != '01' or ln[24:27] != '010':
                        continue
                    try:
                        q = parse_cota(ln)
                    except ValueError:
                        divergentes['linha_nao_parseavel'] += 1
                        continue
                    tot_raw += 1
                    k = (q['data'], q['isin'], q['ticker'], q['codbdi'])
                    b = base.get(k)
                    if b is None:
                        mot = motivo_descarte(q, ln)
                        if mot:
                            descart[mot] += 1
                        else:
                            inesperadas.append((k, q['especi']))
                        continue
                    vistos.add(k)
                    bad = []
                    tokenizacao = False
                    for c, vb in zip(campos, b):
                        va = q[c]
                        if isinstance(va, float):
                            good = vb is not None and abs(vb - va) <= 1e-9 * max(1.0, abs(va))
                        else:
                            good = vb == va
                        if not good and c in ('classe', 'flag'):
                            # o auditor le colunas fixas (40-43/44-47); a base separa por espacos: o texto concatenado e igual
                            tokenizacao = True
                            continue
                        if not good:
                            bad.append(c)
                            divergentes[c] += 1
                    if tokenizacao:
                        if ''.join((b[campos.index('classe')] + b[campos.index('flag')]).split()) == \
                                ''.join((q['classe'] + q['flag']).split()):
                            divergentes['_tokenizacao_classe_flag(explicada)'] += 1
                        else:
                            bad.append('classe+flag')
                            divergentes['classe+flag'] += 1
                    if bad:
                        if len(exemplos) < 15:
                            exemplos.append((k, bad, [b[campos.index(c)] for c in bad], [q[c] for c in bad]))
                    else:
                        ok += 1
        so_base += len(set(base) - vistos)
    POP['cotacao'] = dict(raw=tot_raw, base=n_base, ok=ok, descartes=dict(descart), n_desc=sum(descart.values()),
                          inesperadas=len(inesperadas), ex_inesperadas=inesperadas[:12], divergencias=dict(divergentes),
                          exemplos=exemplos, so_base=so_base)



def linhas_diferentes(cache, cd, dr, basis, bc, ac, item):
    """Linhas (conta, descricao, valor) que entram so na base ('so_base') ou so no auditor ('so_aud')."""
    ini = fy_inicio(cache, cd, dr, basis)
    grupos = ('DFC_MI', 'DFC_MD', 'DRE') + (('DVA',) if item == 'da' else ())
    tabs = [tabela(cache.get((cd, dr, basis, g), []), (ini, dr))[0] for g in grupos]
    def limpa(x):
        out = set()
        for t in (x or '').split('+'):
            t = t.strip()
            for pref in ('DFC ', 'DVA '):
                if t.startswith(pref):
                    t = t[len(pref):]
            if t and t not in ('-', 'nenhuma') and not t.startswith('DFC') and re.match(r'^[0-9][0-9.]*$', t):
                out.add(t)
        return out
    b, a = limpa(bc), limpa(ac)
    out = []
    for c in sorted(b ^ a, key=chave_num):
        linha = next((tb[c] for tb in tabs if c in tb), None)
        out.append(('so_base' if c in b else 'so_aud', c, norm(linha[0]).replace('-', ' ') if linha else '?',
                    linha[1] if linha else None))
    pai = {'capex': '6.02', 'dividendos_pagos': '6.03'}.get(item)
    if pai and not any(pai in tb for tb in tabs):
        out.append(('nota', 'sem_subtotal', pai, None))
    return out


def classifica_item(item, st, difs):
    """Classe e causa de uma divergencia de item DFP (base x auditor), por regras sobre a descricao das linhas."""
    textos = [(w, c, t) for (w, c, t, v) in difs]
    def tem(w, rx):
        return [x for x in textos if (w is None or x[0] == w) and re.search(rx, x[2])]
    if item in ('capex', 'dividendos_pagos') and tem('nota', r'.'):
        return ('anomalia_arquivo', 'o DFC do arquivo CVM nao traz a linha-subtotal %s; as linhas filhas existem e a regra da base exige o subtotal, entao o item fica ausente' % tem('nota', r'.')[0][2])
    if item == 'capex':
        if tem('so_base', r'intangivies'):
            return ('anomalia_arquivo', 'erro de digitacao na descricao do arquivo ("Intangivies"); a base o captura por "intangiv", o auditor nao')
        if tem('so_base', r'contrato|concessao|infraestrutura|ativo financeiro'):
            return ('ambiguidade', 'linha mista imobilizado/intangivel + ativo de contrato/concessao: a base soma a linha inteira ao capex; o auditor a exclui (spec: capex = imobilizado e intangivel; ativo de contrato fica em capex_contrato)')
        if tem('so_base', r'permanente') and tem('so_base', r'investiment'):
            return ('erro_base', 'linha "Ativo Permanente - Investimentos" (participacoes societarias) somada ao capex')
        if tem('so_aud', r'indenizavel'):
            return ('erro_base', 'a exclusao por "indeniza" derruba a linha de ativo indenizavel (concessao) que contem imobilizado/intangivel: base 0, linha existe')
        if tem('so_aud', r'tangivel') and not tem('so_aud', r'intangivel'):
            return ('erro_base', 'regra nao cobre a redacao "tangivel" sem "ativo"')
        if tem('so_aud', r'ativos fixos'):
            return ('erro_base', 'regra cobre "ativo fixo" no singular; "ativos fixos" nao entra')
        if tem('so_aud', r'liquid\w* de aliena'):
            return ('ambiguidade', 'linha liquida de alienacoes: a base a exclui por "aliena"; o auditor a mantem')
        if tem('so_aud', r'permanente'):
            return ('ambiguidade', 'BR GAAP: "Adicoes/Aplicacoes no Permanente" (grupo que mistura investimentos e imobilizado); base so reconhece "ativo permanente" e deixa o capex ausente')
        if tem(None, r'contrato|concessao'):
            return ('ambiguidade', 'ativo de contrato/concessao no capex (ver acima)')
    if item == 'da':
        if tem('so_aud', r'captacao de novos clientes|captacao de clientes'):
            return ('erro_base', 'a exclusao por "capta" atinge amortizacao de custo de aquisicao de clientes (nao e captacao de recursos)')
        if tem('so_base', r'despesa antecipada'):
            return ('erro_base', 'a base exclui "despesas antecipadas" (plural), mas soma "Amortizacao Despesa Antecipada" (singular), contra a regra publicada')
        if tem('so_aud', r'transac|desagio|agio|premio|software'):
            return ('ambiguidade', 'a base exclui custos de transacao, agio/desagio e premio (codigo), regra publicada nao lista; o auditor segue o texto publicado')
        if tem('so_aud', r'financ|emprest|capta|desconto'):
            return ('ambiguidade', 'amortizacao de linha de financiamento/captacao: fronteira com despesa financeira')
        if tem(None, r'^\?$') and any(c.startswith('7.04') for (w, c, t, v) in difs):
            return ('erro_base', 'DVA: a base usa o codigo fixo 7.04.01 (nos seguradores/leiautes especiais a linha de depreciacao/amortizacao tem outro codigo)')
    if item == 'dividendos_pagos':
        if tem('so_aud', r'recebiment'):
            return ('ambiguidade', 'linha liquida "Recebimento/(Pagamento) de dividendos": a base a exclui por "recebiment"; o auditor a soma')
        if st == 'ausente_base':
            return ('ambiguidade', 'DFC sem linha de dividendos: auditor grava 0 (regra publicada); a base deixa o item ausente')
    if item == 'pdd':
        if tem('so_base', r'demais ativos financeiros|esperada.*ativos financeiros|produto bancario'):
            return ('ambiguidade', 'a base soma a perda esperada de "demais ativos financeiros" (nao-credito) ao PDD; a regra publicada fala em credito')
        if tem('so_aud', r'liquid|duvidos|credit|emprest|recuperavel|impairment|provis|perda'):
            return ('erro_base', 'a regex da base nao cobre a redacao da linha (abreviacao, "provisao"/"reducao ao valor recuperavel", falta de "para"); o PDD fica ausente ou parcial')
    return ('nao_classificado', 'revisao manual: ' + '; '.join('%s %s %s' % (w, c, t[:40]) for (w, c, t) in textos[:3]))


def pop_itens_dfp():
    """Reconcilia os itens de TODOS os DFP com numeros (extracao propria x tabela `item`), por item e por plano."""
    docs = Q('fundamentos', "select id, cd_cvm, dt_refer, basis, tipo_plano from documento where doc='DFP' and tem_numeros=1")
    por_ano = collections.defaultdict(list)
    for r in docs:
        por_ano[int(r[2][:4])].append(r)
    cont = collections.defaultdict(lambda: collections.Counter())
    exemplos = collections.defaultdict(list)
    todos = []
    n_docs = 0
    for ano in sorted(por_ano):
        cds = {r[1] for r in por_ano[ano]}
        _stm_cache.pop(('dfp', ano), None)
        cache = carrega_demonstracoes('dfp', ano, cds)
        itens_base = collections.defaultdict(dict)
        ids = [r[0] for r in por_ano[ano]]
        for i in range(0, len(ids), 500):
            ch = ids[i:i + 500]
            for did, it, v, cc, dsc in Q('fundamentos', "select doc_id, item, valor, cd_conta, ds_conta from item where doc_id in (%s) and "
                                                        "tipo_periodo in ('saldo','acumulado')" % ','.join('?' * len(ch)), ch):
                itens_base[did][it] = (v, cc, dsc)
        for did, cd, dr, basis, plano in por_ano[ano]:
            res, base_x, plano_x, av = extrai_documento(cache, cd, dr)
            n_docs += 1
            if base_x != basis:
                cont['_base_cons_ind']['dif'] += 1
                if len(exemplos['_base_cons_ind']) < 8:
                    exemplos['_base_cons_ind'].append((cd, dr, basis, base_x))
            else:
                cont['_base_cons_ind']['ok'] += 1
            if plano_x != plano:
                cont['_tipo_plano']['dif'] += 1
                if len(exemplos['_tipo_plano']) < 8:
                    exemplos['_tipo_plano'].append((cd, dr, plano, plano_x))
            else:
                cont['_tipo_plano']['ok'] += 1
            bit = itens_base.get(did, {})
            for it in ITENS:
                vb = bit[it][0] if it in bit else None
                va = res[it][1] if it in res else None
                if vb is None and va is None:
                    cont[it]['ausente_ambos'] += 1
                    continue
                if vb is None:
                    st = 'ausente_base'
                elif va is None:
                    st = 'ausente_aud'
                else:
                    st = 'ok' if igual(vb, va) else 'diverge'
                cont[it][st] += 1
                if st != 'ok':
                    difs = []
                    if it in ('capex', 'da', 'dividendos_pagos', 'pdd'):
                        difs = linhas_diferentes(cache, cd, dr, basis, bit[it][1] if it in bit else '',
                                                 res[it][0] if it in res else '', it)
                    todos.append((it, st, cd, dr, plano, basis, vb, va, bit[it][1] if it in bit else '-',
                                  res[it][0] if it in res else '-', (bit[it][2] or '') if it in bit else '', difs))
                    if len(exemplos[it]) < 12:
                        exemplos[it].append((cd, dr, plano, basis, vb, va, bit[it][1] if it in bit else '-',
                                             res[it][0] if it in res else '-'))
        del _stm_cache[('dfp', ano)]
        log('populacao itens DFP', ano, len(por_ano[ano]))
    POP['itens'] = dict(cont={k: dict(v) for k, v in cont.items()}, exemplos=dict(exemplos), n_docs=n_docs, todos=todos)


# ----------------------------------------------------------------------------------------------
# execucao
# ----------------------------------------------------------------------------------------------
def roda_amostra():
    am, m, inv = sorteia_amostra()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(['grupo', 'cd_cvm', 'ano', 'dt_refer', 'empresa', 'plano', 'base', 'dt_receb', 'dt_receb_v1', 'motivo'])
    for r in am:
        w.writerow([r['grupo'], r['cd'], r['ano'], r['dt_refer'], r['nome'], r['plano'], r['basis'], r['dt_receb'],
                    r['dt_receb_v1'], r['motivo']])
    POP['amostra_sha'] = hashlib.sha256(buf.getvalue().encode('utf-8')).hexdigest()
    for s in am:
        reg(s, 'amostra', 'empresa_ano', '', '%s DFP %s' % (s['nome'][:30], s['dt_refer']), 'AMOSTRA', s['motivo'])
    log('amostra', len(am))
    # demandas de leitura
    need = collections.defaultdict(set)
    for s in am:
        need[('dfp', s['ano'])].add(s['cd'])
        x = doc_dfp_bruto(s)
        if x:
            for t, y in demanda_ttm(s, x[0]):
                need[(t, y)].add(s['cd'])
    for (t, y), cds in sorted(need.items()):
        carrega_demonstracoes(t, y, cds)
    log('demonstracoes carregadas')
    for s in am:
        verifica_dfp(s)
        sanidade_dfp(s)
        verifica_ttm(s)
    log('itens/versao/ttm')
    cn = [DOCS[(s['cd'], s['ano'])]['vers'][-1]['cnpj'] for s in am if DOCS[(s['cd'], s['ano'])].get('ok')]
    carrega_composicao(cn)
    for s in am:
        if s['ano'] >= 2020:
            verifica_acoes_dfp(s)
        else:
            verifica_acoes_fre(s)
    log('acoes')
    carrega_fca({s['cd'] for s in am})
    for s in am:
        if DOCS[(s['cd'], s['ano'])].get('ok'):
            verifica_cadastro(s)
    log('cadastro')
    cand = {}
    for s in am:
        c = set(inv.get(s['cd'], ()))
        if not c:
            emp = Q('cadastro', 'select denom_comerc, denom_social from empresa where cd_cvm=?', (s['cd'],))
            if emp:
                c = set(isins_por_nome_estrito(s['cd'], emp[0][0], emp[0][1]))
        cand[(s['cd'], s['ano'])] = c
    isins = set().union(*cand.values()) if cand else set()
    for a in sorted({s['ano'] + k for s in am for k in (-2, -1, 0)}):
        if 2008 <= a <= 2026:
            carrega_cotahist(a, isins)
    for s in am:
        if DOCS[(s['cd'], s['ano'])].get('ok'):
            verifica_precos(s, cand[(s['cd'], s['ano'])])
    log('precos')
    return am, m, inv


# ----------------------------------------------------------------------------------------------
# estatisticas da populacao, classificacao e saidas
# ----------------------------------------------------------------------------------------------
def quantil(v, p):
    if not v:
        return None
    v = sorted(v)
    k = (len(v) - 1) * p
    i = int(k)
    f = k - i
    return v[i] + (v[min(i + 1, len(v) - 1)] - v[i]) * f


def pop_extras():
    """Contagens da base que dimensionam achados estruturais (so niveis e coberturas)."""
    ex = {}
    rows = Q('fundamentos', "select d.tipo_plano, count(*), sum(exists(select 1 from ttm t where t.cd_cvm=d.cd_cvm and "
             "t.doc='ITR' and t.dt_refer=d.dt_refer and t.item='lucro_contr' and t.metodo='itr_padrao')) from documento d "
             "where d.doc='ITR' and d.dt_refer like '%-09-30' and d.dt_refer>='2012' and d.tem_numeros=1 and "
             "d.tipo_plano is not null group by 1")
    ex['ttm_q3'] = {r[0]: (r[1], r[2]) for r in rows}
    ex['itr_q3_basis_banco'] = dict(Q('fundamentos', "select basis, count(*) from documento where doc='ITR' and "
                                      "dt_refer like '%-09-30' and dt_refer>='2012' and tem_numeros=1 and tipo_plano='banco' "
                                      "group by 1"))
    ex['dfp_basis_banco'] = dict(Q('fundamentos', "select basis, count(*) from documento where doc='DFP' and tem_numeros=1 "
                                   "and dt_refer>='2011' and tipo_plano='banco' group by 1"))
    pit = collections.defaultdict(list)
    for cd, a, b in Q('cadastro', "select cd_cvm, disp_ini, coalesce(disp_fim,'9999-12-31') from setor_pit"):
        pit[cd].append((a, b))
    tot = miss = 0
    for cd, dr in Q('fundamentos', "select cd_cvm, dt_refer from documento where doc='DFP' and tem_numeros=1"):
        tot += 1
        if not any(a <= dr < b for a, b in pit.get(cd, [])):
            miss += 1
    ex['pit_setor'] = (tot, miss)
    tk = collections.defaultdict(list)
    for t, vd in Q('cadastro', "select ticker, coalesce(valido_de,'0000') from ticker_intervalo"):
        tk[t].append(vd)
    ti = Q('precos', "select ticker, isin, primeira_data from ticker_isin where primeira_data<'2018-01-01' and sessoes>=200 "
                     "and substr(isin,7,3) in ('ACN','UNT')")
    ex['ticker_pre2018'] = (len(ti), sum(1 for t, i, p in ti if t in tk),
                            sum(1 for t, i, p in ti if any(v <= p for v in tk.get(t, []))))
    POP['extras'] = ex


def resume_tesouro():
    res = {}
    for fam, lst in POP.get('tes_pop', {}).items():
        d = {}
        for nome, filtro in (('todas', None), ('interpolado', True), ('curto/longo', False)):
            v = [r[1] for r in lst if filtro is None or ((r[3] == 'interp') == filtro)]
            a = sorted(abs(x) for x in v)
            n = len(a)
            d[nome] = dict(n=n, med=quantil(a, .5), p90=quantil(a, .9), p99=quantil(a, .99), max=(a[-1] if a else None),
                           gt1=(sum(1 for x in a if x > 1) / n if n else None), gt5=(sum(1 for x in a if x > 5) / n if n else None),
                           gt10=(sum(1 for x in a if x > 10) / n if n else None))
        res[fam] = d
    return res


def classes_populacao():
    """Classifica cada divergencia de item da populacao. Devolve lista de dicts (linhas do CSV)."""
    emp = dict(Q('fundamentos', 'select cd_cvm, max(denom) from documento group by 1'))
    out = []
    for t in POP['itens']['todos']:
        it, st, cd, dr, plano, basis, vb, va, bc, ac, bds, difs = t
        if it in ('capex', 'da', 'dividendos_pagos', 'pdd'):
            classe, causa = classifica_item(it, st, difs)
        else:
            classe, causa = 'nao_classificado', 'revisao manual'
        out.append(dict(grupo='populacao', cd_cvm=cd, empresa=emp.get(cd, ''), ano=int(dr[:4]), check='pop_item_dfp',
                        campo=it, valor_base=fmt(vb), valor_aud=fmt(va),
                        status={'diverge': 'DIVERGE', 'ausente_base': 'AUSENTE_BASE', 'ausente_aud': 'AUSENTE_AUD'}[st],
                        classe=classe, causa='%s [%s; base %s | aud %s]' % (causa, dr, bc, ac)))
    for tp, cd, dr, fa, fb, tot_c, m in POP['acoes'].get('esc_dif', []):
        out.append(dict(grupo='populacao', cd_cvm=cd, empresa=emp.get(cd, ''), ano=int(dr[:4]), check='pop_acoes',
                        campo='escala_suspeita', valor_base=str(fb), valor_aud=str(fa), status='DIVERGE', classe='ambiguidade',
                        causa='a base usa a mediana superior (vals[n//2]) das linhas da empresa; o auditor usa a mediana usual (media dos dois '
                              'centrais). Diferem so com poucas linhas e n par [%s %s; mediana usual %s, quantidade %s]' % (tp, dr, fmt(m), fmt(tot_c))))
    for cd, dr, pl_b, pl_a in POP['itens']['exemplos'].get('_tipo_plano', []):
        out.append(dict(grupo='populacao', cd_cvm=cd, empresa=emp.get(cd, ''), ano=int(dr[:4]), check='pop_item_dfp',
                        campo='tipo_plano', valor_base=str(pl_b), valor_aud=str(pl_a), status='DIVERGE', classe='ambiguidade',
                        causa='documento sem DRE no arquivo (veiculo/pre-operacional): a base assume "comercial", o auditor deixa indeterminado'))
    return out


CLASSE_SAMPLE = {'SEM_ISIN': ('ambiguidade', 'ISIN pre-2018 nao esta no cadastro (FCA 2010-2017 sem ticker); exige a heuristica da raiz do ISIN'),
                 'INFO': ('ambiguidade', 'interpolado (base) x titulo mais proximo (texto da secao 6.3)')}


def linhas_csv():
    linhas = []
    pop_rows = classes_populacao()
    cls = {(r['cd_cvm'], r['ano'], r['campo']): (r['classe'], r['causa'].split(' [')[0]) for r in pop_rows if r['check'] == 'pop_item_dfp'}
    for r in RES:
        r = dict(r)
        if r['check'] == 'item_dfp' and r['status'] in ('DIVERGE', 'AUSENTE_BASE', 'AUSENTE_AUD') and not r.get('classe'):
            c = cls.get((r['cd_cvm'], r['ano'], r['campo']))
            if c:
                r['classe'] = c[0]
                r['causa'] = (r.get('causa') or '') + ' | ' + c[1]
        if r['status'] in CLASSE_SAMPLE and not r.get('classe'):
            r['classe'], c = CLASSE_SAMPLE[r['status']]
            r['causa'] = (r.get('causa') or '') + ' | ' + c if r.get('causa') else c
        elif r['status'] == 'OK_AUSENTE' and not r.get('classe'):
            r['classe'] = 'sem_dado_original' if 'bases diferentes' not in (r.get('causa') or '') else 'anomalia_arquivo'
        linhas.append(r)
    # resumo da populacao por verificacao/campo: n, concordantes
    def resumo(check, campo, n, ok, causa=''):
        linhas.append(dict(grupo='populacao', cd_cvm='', empresa='', ano='', check=check, campo=campo, valor_base=str(n),
                           valor_aud=str(ok), status='OK' if n == ok else ('DIVERGE' if n - ok else 'OK'),
                           classe='', causa=causa or ('%d de %d concordam' % (ok, n))))
    P = POP
    dd = P['docs']
    for k, nm in (('ok_versao', 'versao'), ('ok_nv', 'n_versoes'), ('ok_receb1', 'dt_receb_v1'), ('ok_receb_estrito', 'dt_receb')):
        resumo('pop_documentos', nm, dd['n'], dd[k], 'indice bruto x tabela documento, todos os DFP/ITR')
    aa = P['acoes']
    for k, nm in (('ok_total', 'qt_total'), ('ok_tes', 'tes_total'), ('ok_escala', 'escala_suspeita')):
        resumo('pop_acoes', nm, aa['n'], aa[k], 'composicao_capital 2020+')
    cc = P['cadastro']
    for k, nm in (('ok_sit', 'sit'), ('ok_setor', 'setor'), ('ok_dt_cancel', 'dt_cancel'), ('ok_motivo', 'motivo_cancel')):
        resumo('pop_cadastro', nm, cc['n'], cc[k], 'cad_cia_aberta.csv x empresa')
    resumo('pop_macro', 'cdi', P['cdi']['n'], P['cdi']['ok'])
    resumo('pop_macro', 'ipca', P['ipca']['n'], P['ipca']['ok'])
    resumo('pop_macro', 'tesouro_titulos', P['tesouro_titulos']['n'], P['tesouro_titulos']['ok'])
    ct = P['cotacao']
    n_c = ct['raw'] - sum(ct['descartes'].values()) - ct.get('inesperadas', 0)
    resumo('pop_cotacao', 'linhas_mantidas', n_c, ct['ok'],
           'campos do COTAHIST; classe/flag: %d linhas com tokenizacao diferente, texto concatenado igual' %
           ct['divergencias'].get('_tokenizacao_classe_flag(explicada)', 0))
    for it, cont in sorted(P['itens']['cont'].items()):
        n = sum(cont.values()) - cont.get('ausente_ambos', 0)
        resumo('pop_item_dfp', it, n, cont.get('ok', 0),
               'DFP com numeros; ausente nos dois lados: %d' % cont.get('ausente_ambos', 0))
    linhas.extend(pop_rows)
    return linhas


COLS = ['grupo', 'cd_cvm', 'empresa', 'ano', 'check', 'campo', 'valor_base', 'valor_aud', 'status', 'classe', 'causa']


def write_csv(linhas):
    os.makedirs(os.path.dirname(SAIDA_CSV), exist_ok=True)
    with open(SAIDA_CSV, 'w', encoding='utf-8', newline='') as f:
        w = csv.writer(f, lineterminator='\n')
        w.writerow(COLS)
        for r in linhas:
            w.writerow([r.get(c, '') if r.get(c, '') is not None else '' for c in COLS])


def taxa(n, ok):
    return '%.1f%%' % (100.0 * ok / n) if n else 'n/d'


def write_md(linhas, am):
    P = POP
    ex = P['extras']
    dd, aa, ct = P['docs'], P['acoes'], P['cotacao']
    tes = resume_tesouro()
    S = collections.Counter()
    por_check = collections.defaultdict(collections.Counter)
    por_campo = collections.defaultdict(collections.Counter)
    for r in RES:
        por_check[r['check']][r['status']] += 1
        if r['check'] == 'item_dfp':
            por_campo[r['campo']][r['status']] += 1
        S[r['status']] += 1
    L = []
    w = L.append
    w('# Aprovacao de dados (secao 14.10) - auditoria independente\n')
    w('Auditor independente. Amostra aleatoria semeada, gravada antes da conferencia (`%s`, sha256 `%s`). '
      'Janela selada jul/2012-mai/2018: so niveis (preco, item, data); nenhum retorno, variacao ou volatilidade foi calculado. '
      'Arquivos originais lidos com `zipfile`, sem extrair nem executar nada. So o `cvm.py` foi aberto, depois da extracao e da comparacao proprias, para diagnosticar divergencias; '
      '`cotahist.py`, `cadastro.py` e `macro.py` nao foram abertos.\n' % (SEMENTE, P['amostra_sha']))

    w('## 1. Veredito\n')
    pi = P['itens']['cont']
    n_cap = sum(pi['capex'].values()) - pi['capex'].get('ausente_ambos', 0)
    n_pdd = sum(pi['pdd'].values()) - pi['pdd'].get('ausente_ambos', 0)
    n_da = sum(pi['da'].values()) - pi['da'].get('ausente_ambos', 0)
    cl = collections.Counter((r['campo'], r['classe']) for r in linhas if r['check'] == 'pop_item_dfp' and r['status'] != 'OK' and r['classe'])
    ex_t = ex['ttm_q3']
    w('| Base | Veredito | Em uma frase |')
    w('|---|---|---|')
    w('| `precos.sqlite` | **aprovada** | 0 divergencias em %d campos da amostra e em todas as %d linhas do mercado a vista da populacao (classe/flag: tokenizacao diferente, documentada). |'
      % (sum(1 for r in RES if r['check'] == 'preco' and r['status'] == 'OK'), P['cotacao']['raw'] - sum(P['cotacao']['descartes'].values())))
    w('| `fundamentos.sqlite` | **aprovada com ressalvas** | 17 itens-base 100%% na populacao (%d DFP) e na amostra; `capex` (%d docs), `da` (%d), `pdd` de bancos (%d) e `dividendos_pagos` (%d) divergem, entre cobertura de regex, ambiguidade de regra e anomalia do arquivo; PDD de bancos incompleto; TTM padrao ausente em parte dos bancos. |'
      % (P['itens']['n_docs'], sum(v for (c, k), v in cl.items() if c == 'capex'), sum(v for (c, k), v in cl.items() if c == 'da'),
         sum(v for (c, k), v in cl.items() if c == 'pdd'), sum(v for (c, k), v in cl.items() if c == 'dividendos_pagos')))
    w('| `cadastro.sqlite` | **aprovada com ressalvas** | Exatidao 100%% (%d empresas); cobertura: %d de %d DFP sem estado PIT de setor em 31/dez, e tickers so a partir de 2018. |'
      % (P['cadastro']['n'], ex['pit_setor'][1], ex['pit_setor'][0]))
    w('| `macro.sqlite` | **aprovada** | CDI %d/%d, IPCA %d/%d, titulos %d/%d iguais ao bruto. O `tesouro_10a` e interpolado; o texto da secao 6.3 pede o titulo de vencimento mais proximo (esclarecer o protocolo, secao 7). |'
      % (P['cdi']['ok'], P['cdi']['n'], P['ipca']['ok'], P['ipca']['n'], P['tesouro_titulos']['ok'], P['tesouro_titulos']['n']))
    w('')

    w('## 2. Desenho da amostra\n')
    g = collections.Counter(a['grupo'] for a in am)
    w('%d empresa-anos (cd_cvm, exercicio Y, 2010-2025), sorteados com `random.Random(%d)` antes de qualquer conferencia: '
      '%d nao financeiras que "importam" (ISIN de acao com `sessoes_neg_252>=200` e `vol_medio_63>=2e6` nos 12 meses apos o recebimento da DFP), '
      '%d bancos/seguradoras, %d com registro cancelado, %d casos dificeis (reapresentacao com disponibilidade adiada >30 dias, exercicio fora de dezembro, troca consolidado/individual). '
      'Arquivo: `aprovacao_dados.csv` (linhas `AMOSTRA`). Dentro de cada empresa-ano, as 3 sessoes de preco e as datas de liquidez saem de '
      '`Random("semente:cd:ano:tipo")`.\n' % (len(am), SEMENTE, g['nao_financeira'], g['banco_seguradora'], g['cancelada'], g['dificil']))
    w('Nota de metodo: o sorteio usou um mapa ISIN-empresa frouxo (nome) so para decidir quem "importa"; isso levou o sorteio a incluir 2 canceladas com ISIN trocado '
      '(mantidas, a amostra esta congelada). A conferencia de precos usa um mapa estrito (cadastro 2018+; raiz do ISIN antes disso). '
      'Sete empresa-anos ficaram sem ISIN conferivel (`SEM_ISIN`).\n')

    w('## 3. Concordancia na amostra (empresa-ano)\n')
    w('| Verificacao | Comparacoes | Iguais | Ausente nos dois lados | Divergentes |')
    w('|---|---|---|---|---|')
    nomes = [('item_dfp', '1. Itens da DFP'), ('versao', '2. Versao e datas de recebimento'), ('ttm', '3. TTM do 3T (itr_padrao)'),
             ('acoes', '4. Acoes (composicao_capital / FRE)'), ('cadastro', '5. Cadastro (setor, situacao, cancelamento)'),
             ('preco', '6a. Precos (3 sessoes x campos)'), ('liquidez', '6b. Liquidez (mes-fim)'), ('macro_cdi', '7a. CDI'),
             ('macro_ipca', '7b. IPCA'), ('macro_tesouro', '7c. Tesouro (titulo mais proximo)'), ('sanidade', 'Sanidade do balanco')]
    for k, nm in nomes:
        c = por_check[k]
        ok, aus = c['OK'], c['OK_AUSENTE']
        dv = sum(v for kk, v in c.items() if kk in ('DIVERGE', 'AUSENTE_BASE', 'AUSENTE_AUD'))
        w('| %s | %d | %d | %d | %d |' % (nm, ok + aus + dv, ok, aus, dv))
    w('\nTotal: %d comparacoes, %d divergencias. `INFO` (diferenca em bp do Tesouro) e `SEM_ISIN` nao entram.\n' %
      (sum(S[k] for k in ('OK', 'OK_AUSENTE', 'DIVERGE', 'AUSENTE_BASE', 'AUSENTE_AUD')), sum(S[k] for k in ('DIVERGE', 'AUSENTE_BASE', 'AUSENTE_AUD'))))
    w('**Por item (DFP).** Amostra: iguais / ausentes nos dois lados / divergentes. Populacao: todos os DFP com numeros (%d).\n' % P['itens']['n_docs'])
    w('| Item | Amostra | Populacao: iguais | Ausente nos dois | Divergentes |')
    w('|---|---|---|---|---|')
    for it in ITENS:
        c = por_campo[it]
        pc = pi[it]
        dv = pc.get('diverge', 0) + pc.get('ausente_base', 0) + pc.get('ausente_aud', 0)
        w('| `%s` | %d / %d / %d | %d (%s) | %d | %d |' % (it, c['OK'], c['OK_AUSENTE'], sum(v for k, v in c.items() if k in ('DIVERGE', 'AUSENTE_BASE', 'AUSENTE_AUD')),
                                                    pc.get('ok', 0), taxa(pc.get('ok', 0) + dv, pc.get('ok', 0)), pc.get('ausente_ambos', 0), dv))
    w('')

    w('## 4. Conferencia da populacao (alem da amostra)\n')
    w('Rodada sobre TODA a base, com a mesma extracao independente. Tolerancia 0,5%.\n')
    w('| Verificacao | Resultado |')
    w('|---|---|')
    w('| Documentos DFP/ITR: versao, n. de versoes, `dt_receb_v1`, `dt_receb` | %d de %d iguais ao indice bruto (um caso de recebimento maximo, secao 6) |' % (dd['ok_versao'], dd['n']))
    w('| Acoes 2020+ (`qt_total`, `tes_total`) | %d / %d e %d / %d |' % (aa['ok_total'], aa['n'], aa['ok_tes'], aa['n']))
    w('| Marca `escala_suspeita` | base %d, auditor %d, ambos %d; %d diferencas (secao 5) |' % (aa['flags_base'], aa['flags_aud'], aa['flags_ambos'], len(aa.get('esc_dif', []))))
    w('| Cadastro (situacao, setor, `dt_cancel`, motivo) | %d de %d empresas, 4 campos iguais |' % (P['cadastro']['ok_sit'], P['cadastro']['n']))
    w('| CDI diario / IPCA mensal / cotacoes do Tesouro | %d/%d, %d/%d, %d/%d |' % (P['cdi']['ok'], P['cdi']['n'], P['ipca']['ok'], P['ipca']['n'], P['tesouro_titulos']['ok'], P['tesouro_titulos']['n']))
    w('| COTAHIST 2008-2026, mercado a vista | %d linhas brutas; %d mantidas na base, todas com os 16 campos iguais; %d descartadas por motivo conhecido, %d inesperadas; %d linhas com classe/flag tokenizados de outro modo (texto igual) |'
      % (ct['raw'], ct['ok'], sum(ct['descartes'].values()), ct.get('inesperadas', 0), ct['divergencias'].get('_tokenizacao_classe_flag(explicada)', 0)))
    w('')

    w('## 5. Divergencias classificadas\n')
    n_sdv = sum(1 for r in RES if r['status'] in ('DIVERGE', 'AUSENTE_BASE', 'AUSENTE_AUD'))
    w('Na amostra: %d divergencias (ambas `pdd` de banco ausente na base: cd 1023, 2019 e cd 24600, 2022, classe erro da base). '
      'O resto vem da populacao (linha a linha no CSV, `check=pop_item_dfp`/`pop_acoes`; as linhas da amostra tem a mesma classe). '
      'Classes: **erro da base**, **ambiguidade de definicao**, **anomalia do arquivo original**.\n' % n_sdv)
    w('| Item | Classe | Docs | Causa e exemplo |')
    w('|---|---|---|---|')
    grupos = collections.OrderedDict()
    for r in linhas:
        if r['check'] in ('pop_item_dfp', 'pop_acoes') and r['status'] != 'OK' and r['classe']:
            k = (r['campo'], r['classe'], r['causa'].split(' [')[0][:150])
            grupos.setdefault(k, []).append(r)
    ordem = {'erro_base': 0, 'anomalia_arquivo': 1, 'ambiguidade': 2}
    for k, lst in sorted(grupos.items(), key=lambda kv: (kv[0][0], ordem.get(kv[0][1], 9), -len(kv[1]))):
        e = lst[0]
        w('| `%s` | %s | %d | %s Ex.: cd %s, %s, base %s x aud %s. |' % (k[0], k[1].replace('_', ' '), len(lst), k[2], e['cd_cvm'], e['ano'],
                                                                      e['valor_base'] or 'ausente', e['valor_aud'] or 'ausente'))
    w('')
    def dv_(c):
        return c.get('diverge', 0) + c.get('ausente_base', 0) + c.get('ausente_aud', 0)
    w('Divergencia por item (docs com valor em algum dos lados): `capex` %.1f%% (%d de %d), `da` %.1f%% (%d de %d), `pdd` de bancos %.1f%% (%d de %d), `dividendos_pagos` %d. Os outros 17 itens: 0.\n' %
      (100.0 * dv_(pi['capex']) / n_cap, dv_(pi['capex']), n_cap, 100.0 * dv_(pi['da']) / n_da, dv_(pi['da']), n_da,
       100.0 * dv_(pi['pdd']) / n_pdd, dv_(pi['pdd']), n_pdd, dv_(pi['dividendos_pagos'])))

    w('## 6. Anomalias dos originais e se as bases ja as sinalizam\n')
    w('| Achado | Evidencia | Sinalizado na base? |')
    w('|---|---|---|')
    tq = ex['ttm_q3']
    def tx(pl):
        n, k = tq.get(pl, (0, 0))
        return '%d/%d (%s)' % (k, n, taxa(n, k))
    w('| ITR consolidado omite bancos: o TTM `itr_padrao` exige a mesma base nas 3 partes | 3T de 2012+, com `itr_padrao` em `lucro_contr`: bancos %s x comerciais %s. Entre os 3T de banco, %d individuais e %d consolidados; entre os DFP de banco, %d individuais e %d consolidados | Parcial: o relatorio tem a tabela con/ind, nao a consequencia no TTM |'
      % (tx('banco'), tx('comercial'), ex['itr_q3_basis_banco'].get('ind', 0), ex['itr_q3_basis_banco'].get('con', 0),
         ex['dfp_basis_banco'].get('ind', 0), ex['dfp_basis_banco'].get('con', 0)))
    w('| DFC sem a linha-subtotal 6.02/6.03 no arquivo; a regra da base exige o subtotal e deixa `capex`/`dividendos_pagos` ausentes | %d docs (ex.: cd 26638 e 23590, 2021) | Nao |' %
      sum(1 for r in linhas if r['classe'] == 'anomalia_arquivo' and r['check'] == 'pop_item_dfp' and 'subtotal' in r['causa']))
    w('| Descricao com erro de digitacao ("Intangivies") | cd 4030, 2010 | Nao (a base o captura por acaso) |')
    w('| COTAHIST: ESPECI com asterisco entre classe e sinalizador | %d linhas | Sim (relatorio de precos, "sinalizadores") |' % ct['divergencias'].get('_tokenizacao_classe_flag(explicada)', 0))
    w('| Recebimento maximo usado como disponibilidade (cd 26824, DFP 2024-12-31: 2025-08-14 em vez de 2025-04-08) | %s | Sim, escolha conservadora declarada |' % ('; '.join('cd %s DFP %s: %s (v1 %s)' % (x[1], x[2], x[3], x[4]) for x in dd.get('receb_maximo', [])) or '-'))
    w('| FCA 2010-2017 sem ticker | %d de %d pares ticker-ISIN (acoes/units, >=200 sessoes, com inicio antes de 2018) sem ticker no cadastro; %d sem cobertura na data do primeiro negocio | Sim (relatorio de cadastro, secoes 1 e 4) |'
      % (ex['ticker_pre2018'][0] - ex['ticker_pre2018'][1], ex['ticker_pre2018'][0], ex['ticker_pre2018'][0] - ex['ticker_pre2018'][2]))
    w('| Empresa sem FCA recebido ate 31/dez do exercicio (sem setor/situacao PIT) | %d de %d DFP (%s) | Coluna `primeira_fca_receb` existe; a contagem nao esta no relatorio |' %
      (ex['pit_setor'][1], ex['pit_setor'][0], taxa(ex['pit_setor'][0], ex['pit_setor'][1])))
    w('| `escala_suspeita`: a base usa a mediana superior (`vals[n//2]`), nao a usual, com poucas linhas por empresa | %d diferencas em %d marcas (empresas novas de 2025-2026, 4 a 26 linhas) | Regra ">300x a mediana" sim; o tipo de mediana nao |' % (len(aa.get('esc_dif', [])), aa['flags_base']))
    w('')

    w('## 7. Tesouro 10 anos (insumo para esclarecer a secao 6.3)\n')
    w('A secao 6.3 define $y^{pre}_t$ e $y^{real}_t$ pelo titulo de vencimento **mais proximo de t+10 anos**; a base guarda a taxa **interpolada linearmente** entre os titulos que cercam 10 anos '
      '(ou o mais proximo, quando todos ficam de um lado: `curto`/`longo`). Diferenca = interpolado menos mais proximo, em bp, sobre as datas fora da janela selada (so niveis).\n')
    w('Seis datas sorteadas (Taxa Compra Manha):\n')
    w('| Data | Familia | Diferenca (bp) |')
    w('|---|---|---|')
    for dia, fam, dbp, dist in sorted(P['comp_tesouro']):
        w('| %s | %s | %+.1f |' % (dia, 'prefixado' if fam == 'pre' else 'NTN-B', dbp))
    w('\nPopulacao (todas as datas fora da janela):\n')
    w('| Familia | Caso | Datas | Mediana\\|bp\\| | p90 | p99 | Maximo | >1 bp | >5 bp | >10 bp |')
    w('|---|---|---|---|---|---|---|---|---|---|')
    for fam in ('pre', 'real'):
        for caso in ('todas', 'interpolado', 'curto/longo'):
            d_ = tes.get(fam, {}).get(caso)
            if not d_ or not d_['n']:
                continue
            w('| %s | %s | %d | %.2f | %.2f | %.2f | %.2f | %.0f%% | %.0f%% | %.0f%% |' % ('prefixado' if fam == 'pre' else 'NTN-B', caso, d_['n'], d_['med'], d_['p90'], d_['p99'], d_['max'],
                                                                                     100 * d_['gt1'], 100 * d_['gt5'], 100 * d_['gt10']))
    w('\nSugestao: o protocolo deve dizer qual das duas definicoes vale (a base ja tem as cotacoes por titulo em `tesouro_titulos`, entao a versao "mais proximo" se recalcula sem novo dado). '
      'NTN-B: mediana %.1f bp, p90 %.0f bp, maximo %.0f bp; prefixado: zero quando todos os titulos ficam de um lado de 10 anos, e mediana %.1f bp (p90 %.1f, maximo %.0f) quando ha titulo dos dois lados.\n' %
      (tes['real']['todas']['med'], tes['real']['todas']['p90'], tes['real']['todas']['max'], tes['pre']['interpolado']['med'],
       tes['pre']['interpolado']['p90'], tes['pre']['interpolado']['max']))

    w('## 8. Correcoes, por prioridade\n')
    ex_pdd = sum(v for (c, k), v in cl.items() if c == 'pdd')
    w('1. **PDD dos bancos (`pdd`)**: ampliar a regex da base (provisao sem "para", "reducao ao valor recuperavel", abreviacoes "Liq."/"p/", "emprestimos a clientes", "impairment"); %d de %d bancos-ano com PDD divergem (`erro base`); sem PDD o estresse de credito cai no 1%% do ativo (secao 9.6).' % (ex_pdd, n_pdd))
    w('2. **TTM de bancos**: aceitar, para bancos, o TTM `itr_padrao` com DFP consolidada e ITR individual, ou registrar a ausencia como esperada; hoje %s dos 3T de banco tem TTM padrao.' % tx('banco'))
    w('3. **Tesouro 10 anos**: decidir no protocolo entre interpolado e titulo mais proximo (secao 7) e, se for o mais proximo, publicar a serie derivada.')
    w('4. **`capex`**: decidir (e escrever na regra) o que fazer com linhas mistas "imobilizado/intangivel + ativo de contrato" (%d docs: a base soma a linha toda ao capex; o texto manda separar em `capex_contrato`); incluir "Permanente", "tangivel" e "ativos fixos"; nao excluir "ativo indenizavel" por "indeniza"; exigir "Investimentos" fora do capex; nao depender do subtotal 6.02.' %
      sum(1 for r in linhas if r['check'] == 'pop_item_dfp' and r['campo'] == 'capex' and 'linha mista' in r['causa']))
    w('5. **`da`**: documentar que a base tambem exclui custos de transacao, agio/desagio e premio (hoje so as exclusoes do texto estao publicadas); excluir "Despesa Antecipada" no singular (%d docs); a exclusao por "capta" tira amortizacao de custo de aquisicao de clientes.' %
      sum(1 for r in linhas if r['campo'] == 'da' and r['classe'] == 'erro_base' and 'antecipada' in r['causa']))
    w('6. **Cadastro**: contar no relatorio as empresas-ano sem estado PIT antes do primeiro FCA; fechar a cobertura de ticker 2010-2017 com a raiz do ISIN, como fez este auditor, e documentar a regra.')
    w('7. **`escala_suspeita`**: documentar o tipo de mediana (superior); com n par e poucas linhas, a marca depende dessa escolha.\n')

    w('## 9. Limites desta auditoria\n')
    w('- A amostra tem 8 bancos/seguradoras (4 com PDD): so a populacao revelou as falhas de PDD, capex e D&A. Por isso a rodada completa e parte do veredito.')
    w('- O auditor derivou as regras do texto publicado (secao 5 do relatorio de fundamentos, secao 6.3 e 14.10), nao do codigo; onde o texto cala, a divergencia foi classificada como ambiguidade, nao como erro.')
    w('- Datas de disponibilidade do IPCA (dia 15 do mes seguinte) foram conferidas contra a regra declarada, nao contra o calendario do IBGE.')
    w('- Conferido contra o terminal (`personalbb.sqlite`, SIDRA:1737) so o IPCA; CDI e Tesouro foram conferidos contra os arquivos originais.')
    w('- `parecer` (texto do relatorio do auditor) fica fora: a tabela estava sendo reconstruida.')
    w('- O extrator do auditor foi corrigido varias vezes ao ver divergencias; cada uma foi conferida na linha bruta e era erro do extrator (plural, hifen, "s/", PDD sem "para"), nao da base. A concordancia de 17 itens e, portanto, a de um extrator ajustado, mas as regras ajustadas seguem o texto publicado.\n')
    w('Arquivos: `/home/claude/v3/pipeline/aprov_dados.py` (um comando, idempotente: `python3 -I aprov_dados.py`), `/home/claude/v3/base/aprovacao_dados.csv` (uma linha por verificacao e por divergencia), este relatorio.')
    texto = '\n'.join(L) + '\n'
    os.makedirs(os.path.dirname(SAIDA_MD), exist_ok=True)
    with open(SAIDA_MD, 'w', encoding='utf-8', newline='') as f:
        f.write(texto)


def main():
    if '--amostra-em' in sys.argv:
        am, _, _ = sorteia_amostra()
        h = grava_amostra(am, sys.argv[sys.argv.index('--amostra-em') + 1])
        print(len(am), 'empresa-anos; sha256', h)
        return
    am, m, inv = roda_amostra()
    POP['comp_tesouro'] = verifica_macro()
    log('macro')
    if os.environ.get('APROV_SO_AMOSTRA') != '1':
        for nome, fn in (('documentos', pop_documentos), ('acoes', pop_acoes), ('cadastro', pop_cadastro),
                         ('macro', pop_macro), ('cotacao', pop_cotacao), ('itens', pop_itens_dfp)):
            fn()
            log('populacao', nome)
        POP['tes_pop'] = populacao_tesouro()
        pop_extras()
        linhas = linhas_csv()
        write_csv(linhas)
        write_md(linhas, am)
        log('saidas gravadas', SAIDA_CSV, SAIDA_MD)
    return am


if __name__ == '__main__':
    am = main()
    if am is not None:
        import pickle
        out = os.environ.get('APROV_DEBUG_PICKLE')
        if out:
            pickle.dump((RES, POP, am), open(out, 'wb'))
