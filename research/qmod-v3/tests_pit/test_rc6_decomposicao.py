"""Decomposição da etapa 0 (rc6): cada chave muda só a sua peça. Sinais (revisão de junho: checks, S9, elegibilidade,
instrumento; painel de V: yields e MC) em 3 revisões, com e sem cada chave, sobre dados reais. Nenhum retorno.

    python3 -I tests_pit/test_rc6_decomposicao.py

Peças esperadas:
  (a) codigo_periodo_inteiro: só o campo `instrumento` da revisão; painel igual;
  (b) capex_zero: só `fcfy` no painel, e só onde o capex do exercício é ausente; revisão igual;
  (c) bancos_v21: só crescimento/liderança (e S9, N, miss, ok, que derivam deles) dos bancos; painel igual;
  (d) sem_units: saem do universo só empresas que entravam pelas units (via_unit); nas que ficam, só `instrumento`
      (onde era uma unit) e `via_unit`; painel igual para as que ficam.
"""
import os
import sys
import traceback

AQUI = os.path.dirname(os.path.abspath(__file__))
V3 = os.path.dirname(AQUI)
sys.path.insert(0, os.path.join(V3, "pipeline"))
sys.path.insert(0, os.path.join(V3, "etapa0"))
from pit import PIT  # noqa: E402
from sinais import SinaisV21, Adaptacoes  # noqa: E402

P = PIT()
DATAS = ("2019-06-28", "2022-06-30", "2025-06-30")
_BASE = {}


def sinais(ad, R):
    s = SinaisV21(P, adaptacoes=ad, log=None)
    rv = s.revisao(R)
    pn = {r["cd"]: r for r in s.painel(R)}
    return s, rv, pn


def base(R):
    if R not in _BASE:
        _BASE[R] = sinais(Adaptacoes(), R)
    return _BASE[R]


def difs(a, b):
    """{cd: {campo}} dos campos diferentes nas chaves comuns."""
    out = {}
    for cd in set(a) & set(b):
        d = {k for k in set(a[cd]) | set(b[cd]) if a[cd].get(k) != b[cd].get(k)}
        if d:
            out[cd] = d
    return out


def test_a_codigo_periodo_inteiro():
    tot = 0
    for R in DATAS:
        s0, rv0, pn0 = base(R)
        s1, rv1, pn1 = sinais(Adaptacoes(codigo_periodo_inteiro=True), R)
        assert set(rv0) == set(rv1) and pn0 == pn1
        d = difs(rv0, rv1)
        assert all(v == {"instrumento"} for v in d.values()), d
        tot += len(d)
        print("    %s: instrumento diferente em %d de %d empresas" % (R, len(d), len(rv0)))
    assert tot > 0


def test_b_capex_zero():
    tot = 0
    for R in DATAS:
        s0, rv0, pn0 = base(R)
        s1, rv1, pn1 = sinais(Adaptacoes(capex_zero=True), R)
        assert rv0 == rv1 and set(pn0) == set(pn1)
        d = difs(pn0, pn1)
        for cd, campos in d.items():
            assert campos == {"fcfy"}, (cd, campos)
            L = s0.last_fy(cd, R)
            x = s0.f(cd, L, R)
            assert not x.fin and x.capex is None and x.fco is not None and pn0[cd]["fcfy"] is None
            assert pn1[cd]["fcfy"] == x.fco / pn1[cd]["mcap"]
        tot += len(d)
        print("    %s: fcfy diferente em %d de %d linhas do painel" % (R, len(d), len(pn0)))
    assert tot > 0


def test_c_bancos_v21():
    tot = 0
    for R in DATAS:
        s0, rv0, pn0 = base(R)
        s1, rv1, pn1 = sinais(Adaptacoes(bancos_v21=True), R)
        assert set(rv0) == set(rv1) and pn0 == pn1
        d = difs(rv0, rv1)
        for cd, campos in d.items():
            assert campos <= {"crescimento", "lideranca", "S9", "N", "miss", "ok"}, (cd, campos)
            assert s0.f(cd, rv0[cd]["L"], R).banco, cd
        bancos = [cd for cd in rv0 if rv0[cd]["L"] and s0.f(cd, rv0[cd]["L"], R).banco]
        for cd in bancos:
            assert rv1[cd]["lideranca"] is None                    # receita ausente: indefinido (código da v2.1)
        tot += len(d)
        print("    %s: %d bancos no universo; %d com checks diferentes (%s)" % (
            R, len(bancos), len(d), ", ".join("%d: %s" % (cd, "/".join(sorted(v))) for cd, v in sorted(d.items()))))
    assert tot > 0


def test_d_sem_units():
    tot = 0
    for R in DATAS:
        s0, rv0, pn0 = base(R)
        s1, rv1, pn1 = sinais(Adaptacoes(sem_units=True), R)
        U0 = s0.universo(R)
        assert set(rv1) <= set(rv0)
        saem = set(rv0) - set(rv1)
        assert all(U0[cd].via_unit for cd in saem), [cd for cd in saem if not U0[cd].via_unit]
        d = difs(rv0, rv1)
        for cd, campos in d.items():
            assert campos <= {"instrumento", "via_unit"}, (cd, campos)
            if "instrumento" in campos:
                assert P.papel[rv0[cd]["instrumento"]]["grupo"] == "UNT"
                assert P.papel[rv1[cd]["instrumento"]]["grupo"] in ("ON", "PN")
        assert all(P.papel[x["instrumento"]]["grupo"] != "UNT" for x in rv1.values() if x["instrumento"])
        assert {cd: pn0[cd] for cd in pn1} == pn1 and set(pn0) - set(pn1) == saem & set(pn0)
        tot += len(saem) + len(d)
        print("    %s: saem %d empresas (%s); instrumento ON/PN no lugar da unit em %d" % (
            R, len(saem), ", ".join(map(str, sorted(saem))), sum("instrumento" in v for v in d.values())))
    assert tot > 0


def test_literal_e_aviso():
    """--literal = as quatro; a (a) avisa e marca a saída; o código pelo período inteiro não lê pregões antes de
    jun/2018 e passa pela trava."""
    ad = Adaptacoes.literal()
    assert ad.ativas() == ("codigo_periodo_inteiro", "capex_zero", "bancos_v21", "sem_units")
    avisos = []
    s = SinaisV21(P, adaptacoes=Adaptacoes(codigo_periodo_inteiro=True), log=avisos.append)
    assert avisos and "olha à frente" in avisos[0]
    c = s.codigos_periodo_inteiro()
    assert c and all(P.papel[i]["cd_cvm"] == cd for cd, i in c.items())
    import trava
    import sinais as sm
    a, b = sm.PERIODO_INTEIRO
    assert a >= trava.DESENVOLVIMENTO[0].isoformat() and b <= trava.DESENVOLVIMENTO[1].isoformat()


TESTES = [v for k, v in sorted(globals().items()) if k.startswith("test_")]

if __name__ == "__main__":
    ok = 0
    for fn in TESTES:
        try:
            fn()
            print("ok  ", fn.__name__)
            ok += 1
        except Exception:
            print("FALHA", fn.__name__)
            traceback.print_exc()
    print("%d/%d casos passaram" % (ok, len(TESTES)))
    sys.exit(0 if ok == len(TESTES) else 1)
