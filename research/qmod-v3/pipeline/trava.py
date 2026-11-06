"""Trava da amostra reservada (seção 14.1 da especificação v3) e liberação da simulação pelo registro.

Toda função que calcula desempenho (retornos, TWR, TIR, drawdown, Sharpe, comparações) chama `checa_janela`
com o intervalo avaliado. Dados da amostra reservada podem entrar como insumo de sinais (janelas de 252 pregões,
fundamentos), como declarado no pré-registro; nenhum resultado de desempenho pode ser calculado dentro dela
antes do pré-registro 2. A liberação exige o hash do modelo final: 64 caracteres hexadecimais que constem da seção
"Pré-registro 2" de `qmod-v3-preregistro.md` (aprovação de metodologia, item 7: antes qualquer texto liberava).

`checa_liberacao` confere, antes da simulação de desenvolvimento, que o SHA-256 de `modelo-quantamental-v3.md` é o
da tabela "Versão em vigor" do registro e que essa versão é 3.0-rc6 ou posterior.
"""
import hashlib
import os
import re
from datetime import date

RESERVADA = (date(2012, 7, 1), date(2018, 5, 31))
DESENVOLVIMENTO = (date(2018, 6, 1), date(2026, 10, 31))
RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REGISTRO = os.environ.get("QMOD_REGISTRO", os.path.join(RAIZ, "qmod-v3-preregistro.md"))
ESPECIFICACAO = os.environ.get("QMOD_ESPECIFICACAO", os.path.join(RAIZ, "modelo-quantamental-v3.md"))
VERSAO_MINIMA = (3, 0, 6)          # 3.0-rc6
HEX64 = re.compile(r"[0-9a-f]{64}")


class AmostraReservada(RuntimeError):
    pass


class NaoLiberado(RuntimeError):
    pass


def _texto(caminho):
    with open(caminho, encoding="utf-8") as f:
        return f.read()


def secao(texto, titulo):
    """Trecho do markdown do título (linha que começa por `#...# titulo`) até o próximo título de nível igual ou
    superior; '' se não existir."""
    linhas = texto.split("\n")
    ini, nivel = None, None
    for i, ln in enumerate(linhas):
        m = re.match(r"^(#+)\s+(.*)$", ln)
        if not m:
            continue
        if ini is None and m.group(2).strip().startswith(titulo):
            ini, nivel = i, len(m.group(1))
        elif ini is not None and len(m.group(1)) <= nivel:
            return "\n".join(linhas[ini:i])
    return "\n".join(linhas[ini:]) if ini is not None else ""


def hash_registrado(h, registro=None):
    """True se h tem 64 caracteres hexadecimais e consta da seção 'Pré-registro 2' do registro."""
    if not isinstance(h, str) or not HEX64.fullmatch(h.strip().lower()):
        return False
    try:
        s2 = secao(_texto(registro or REGISTRO), "Pré-registro 2")
    except OSError:
        return False
    return h.strip().lower() in s2.lower()


def checa_janela(inicio, fim, hash_modelo_final=None, registro=None):
    """Levanta AmostraReservada se [inicio, fim] cruza a amostra reservada sem o pré-registro 2 (hash do modelo final
    com 64 caracteres hexadecimais, registrado na seção 'Pré-registro 2')."""
    a, b = RESERVADA
    if inicio <= b and fim >= a and not hash_registrado(hash_modelo_final, registro):
        raise AmostraReservada(
            f"desempenho pedido para {inicio}..{fim}, que cruza a amostra reservada {a}..{b}; "
            "só depois do pré-registro 2 (hash do modelo final, 64 caracteres hexadecimais, registrado na seção "
            "'Pré-registro 2' do registro)")
    return True


def _versao(txt):
    """'3.0-rc6' -> (3, 0, 6); '3.0' (final) -> (3, 0, 10**6); None se ilegível."""
    m = re.search(r"(\d+)\.(\d+)(?:-rc(\d+))?", txt or "")
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3)) if m.group(3) else 10 ** 6


def versao_em_vigor(registro=None):
    """(versão, sha256) da tabela 'Versão em vigor' do registro."""
    s = secao(_texto(registro or REGISTRO), "Versão em vigor")
    if not s:
        return None, None
    titulo = s.split("\n", 1)[0]
    ver = titulo.split(":", 1)[1].strip() if ":" in titulo else None
    h = None
    for ln in s.split("\n"):
        cel = [c.strip().strip("`").strip() for c in ln.strip().strip("|").split("|")]
        if len(cel) >= 2 and cel[0].upper().startswith("SHA-256"):
            h = cel[1].lower()
        if len(cel) >= 2 and cel[0] == "Documento" and ver is None:
            ver = cel[1]
    return ver, h


def checa_liberacao(registro=None, especificacao=None):
    """Levanta NaoLiberado se a especificação em vigor não for 3.0-rc6 ou posterior ou se o SHA-256 do arquivo da
    especificação não for o registrado na tabela 'Versão em vigor'. Devolve (versão, sha256)."""
    registro, especificacao = registro or REGISTRO, especificacao or ESPECIFICACAO
    try:
        ver, h = versao_em_vigor(registro)
    except OSError as e:
        raise NaoLiberado("registro ilegível: %s" % e)
    v = _versao(ver)
    if v is None or v < VERSAO_MINIMA:
        raise NaoLiberado("versão em vigor no registro: %s; a simulação exige 3.0-rc6 ou posterior" % ver)
    if not h or not HEX64.fullmatch(h):
        raise NaoLiberado("SHA-256 da versão em vigor ausente ou malformado no registro: %r" % h)
    try:
        with open(especificacao, "rb") as f:
            atual = hashlib.sha256(f.read()).hexdigest()
    except OSError as e:
        raise NaoLiberado("especificação ilegível: %s" % e)
    if atual != h:
        raise NaoLiberado("SHA-256 de %s (%s) difere do registrado para %s (%s)" % (especificacao, atual, ver, h))
    return ver, h


def recorta_desenvolvimento(datas):
    """Datas dentro do período de desenvolvimento, em ordem."""
    a, b = DESENVOLVIMENTO
    return [d for d in sorted(datas) if a <= d <= b]
