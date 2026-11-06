"""Utilidades da aprovação de metodologia (seção 14.10): caminhos, cópia das bases, normalização para comparação.

Escrito de forma independente de tests_pit/. Só biblioteca padrão. Nada aqui calcula retorno.
"""
import datetime
import math
import os
import shutil
import sqlite3
import sys

AQUI = os.path.dirname(os.path.abspath(__file__))
V3 = os.path.dirname(AQUI)
BASE = os.path.join(V3, "base")
for p in (os.path.join(V3, "pipeline"), os.path.join(V3, "etapa0")):
    if p not in sys.path:
        sys.path.insert(0, p)

DBS = ("precos.sqlite", "fundamentos.sqlite", "cadastro.sqlite", "macro.sqlite", "eventos.sqlite", "financeiro.sqlite")
TMP = os.environ.get("MET_TMP", "/tmp/claude-0/-home-claude/bfed29d9-3f65-5e4c-9dc3-0b25fac3b0eb/scratchpad/met_tmp")


def ro(nome):
    return sqlite3.connect("file:%s?mode=ro" % os.path.join(BASE, nome), uri=True)


def copia_bases(destino, copiar=DBS):
    """Cópia das bases em `destino`: as de `copiar` como arquivos novos, as outras como links simbólicos (só leitura)."""
    os.makedirs(destino, exist_ok=True)
    for db in DBS:
        alvo = os.path.join(destino, db)
        if os.path.lexists(alvo):
            os.remove(alvo)
        if db in copiar:
            shutil.copyfile(os.path.join(BASE, db), alvo)
        else:
            os.symlink(os.path.join(BASE, db), alvo)
    return destino


def mais_dias(d, n):
    return (datetime.date.fromisoformat(d) + datetime.timedelta(days=n)).isoformat()


def norm(x):
    """Forma canônica e comparável (dict ordenado, floats com repr, NaN como texto, conjuntos ordenados)."""
    if isinstance(x, dict):
        return {str(k): norm(v) for k, v in sorted(x.items(), key=lambda kv: str(kv[0]))}
    if isinstance(x, (list, tuple)):
        return [norm(v) for v in x]
    if isinstance(x, (set, frozenset)):
        return sorted(norm(v) for v in x)
    if isinstance(x, float):
        return "nan" if math.isnan(x) else repr(x)
    if isinstance(x, (datetime.date, datetime.datetime)):
        return x.isoformat()
    return x


def diff(a, b, caminho="", out=None, limite=8):
    """Primeiras diferenças entre duas estruturas normalizadas."""
    out = [] if out is None else out
    if len(out) >= limite:
        return out
    if type(a) is not type(b):
        out.append((caminho, a, b))
    elif isinstance(a, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                out.append((caminho + "/" + str(k), a.get(k, "<ausente>"), b.get(k, "<ausente>")))
            else:
                diff(a[k], b[k], caminho + "/" + str(k), out, limite)
            if len(out) >= limite:
                break
    elif isinstance(a, list):
        if len(a) != len(b):
            out.append((caminho + "#len", len(a), len(b)))
        for i, (u, v) in enumerate(zip(a, b)):
            diff(u, v, "%s[%d]" % (caminho, i), out, limite)
            if len(out) >= limite:
                break
    elif a != b:
        out.append((caminho, a, b))
    return out
