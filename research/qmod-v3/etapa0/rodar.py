"""Etapa 0 ("v2.1 adaptada à base histórica corrigida", rc6): construção dos sinais da v2.1 com a camada PIT e (só
depois do registro da rc6 e das aprovações) a simulação.

    python3 etapa0/rodar.py sinais [--modo-estatal uniao|fca|manual] [chaves de decomposição]
    python3 etapa0/rodar.py simular --liberado-rc6 [--cenario-estimados base|50|zero] [--cenario-saida base|pess|otim]
                                    [--execucao fechamento_t|secao31] [--momento data_limite|presumido]
                                    [chaves de decomposição]

Chaves de decomposição (cada uma desfaz uma adaptação da v2.1 à base corrigida; a mesma combinação em `sinais` e em
`simular`):
    --codigo-periodo-inteiro   (a) código pelo volume médio de jun/2018–out/2026 inteiro (olha à frente; marcado)
    --capex-zero               (b) capex ausente = 0
    --bancos-v21               (c) checks 3 e 10 dos bancos pela receita, como o código da v2.1
    --sem-units                (d) universo sem units (não contam para a liquidez nem são compráveis)
    --literal                  as quatro

`sinais` não calcula retorno (só checks, notas, valor de mercado e yields). `simular` calcula a trajetória da carteira:
exige --liberado-rc6 e, além dele, que o registro (`qmod-v3-preregistro.md`, tabela "Versão em vigor") esteja em
3.0-rc6 ou posterior com o SHA-256 do arquivo da especificação; passa por trava.checa_janela.
"""
import argparse
import os
import pickle
import sys

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)
sys.path.insert(0, os.path.join(os.path.dirname(AQUI), "pipeline"))
from pit import PIT  # noqa: E402
import trava  # noqa: E402
from sinais import SinaisV21, Adaptacoes, START, END  # noqa: E402
from motor import Motor, ParamsV21  # noqa: E402

SAIDA = os.path.join(AQUI, "saida")
AVISO_OLHA = ("AVISO: --codigo-periodo-inteiro escolhe o código de cada empresa pelo volume de jun/2018–out/2026 "
              "inteiro (como a v2.1). Olha à frente de propósito; serve só à decomposição da etapa 0.")


class FontePIT:
    """Adaptador da camada PIT para o motor (preços, CDI, eventos e saídas), indexado por ISIN."""

    def __init__(self, pit):
        self.p = pit
        self._ev = None

    def sessoes(self, d0, d1):
        return self.p.sessoes(d0, d1)

    def fins_de_mes(self, d0, d1):
        return self.p.fins_de_mes(d0, d1)

    def preco(self, isin, d):
        return self.p.preco(isin, d) if isin else (None, None)

    def negocio(self, isin, d, compra=False):
        return self.p.negocio(isin, d, compra)

    def cdi_taxas(self, d0, d1):
        return self.p.cdi_taxas(d0, d1)

    def eventos(self):
        return self.p.eventos("2008-01-01", "2099-12-31")

    def saidas(self):
        return list(self.p.saidas().values())

    def empresa(self, isin):
        return self.p.empresa_do_isin(isin)

    def e_unit(self, isin):
        return (self.p.papel.get(isin) or {}).get("grupo") == "UNT"


class SinaisProntos:
    """Sinais construídos por SinaisV21.construir, no formato do motor."""

    def __init__(self, dados, sinais_obj):
        self.d, self.so = dados, sinais_obj

    def review(self, ano):
        return self.d["reviews"].get(ano, {})

    def V(self, d, cd):
        return self.d["V"].get((d, cd))

    def setor(self, cd, d):
        return self.so.setor(cd, d)


def adaptacoes_de(a):
    if a.literal:
        return Adaptacoes.literal()
    return Adaptacoes(codigo_periodo_inteiro=a.codigo_periodo_inteiro, capex_zero=a.capex_zero,
                      bancos_v21=a.bancos_v21, sem_units=a.sem_units)


def arquivo_sinais(modo_estatal, ad):
    sufixo = "" if not ad.ativas() else "_" + "+".join(ad.ativas())
    return os.path.join(SAIDA, "sinais_%s%s.pkl" % (modo_estatal, sufixo))


def parser():
    ap = argparse.ArgumentParser()
    ap.add_argument("acao", choices=["sinais", "simular"])
    ap.add_argument("--modo-estatal", default="uniao", choices=["uniao", "fca", "manual"])
    ap.add_argument("--liberado-rc6", action="store_true")
    ap.add_argument("--cenario-estimados", default="base", choices=["base", "50", "zero"])
    ap.add_argument("--cenario-saida", default="base", choices=["base", "pess", "otim"])
    ap.add_argument("--execucao", default="fechamento_t", choices=["fechamento_t", "secao31"])
    ap.add_argument("--momento", default="data_limite", choices=["data_limite", "presumido"],
                    help="momento do pagamento dos proventos (repassado a eventos_sim.carrega_para_sim)")
    ap.add_argument("--codigo-periodo-inteiro", action="store_true")
    ap.add_argument("--capex-zero", action="store_true")
    ap.add_argument("--bancos-v21", action="store_true")
    ap.add_argument("--sem-units", action="store_true")
    ap.add_argument("--literal", action="store_true")
    return ap


def main():
    a = parser().parse_args()
    ad = adaptacoes_de(a)
    if ad.codigo_periodo_inteiro:
        print(AVISO_OLHA, file=sys.stderr)
    if a.acao == "simular":
        if not a.liberado_rc6:
            sys.exit("simulação da etapa 0 só depois do registro da rc6 e das aprovações (use --liberado-rc6)")
        try:
            ver, h = trava.checa_liberacao()
        except trava.NaoLiberado as e:
            sys.exit("simulação da etapa 0 recusada (--liberado-rc6 sem registro válido): %s" % e)
        print("registro conferido: %s, SHA-256 %s" % (ver, h))
    os.makedirs(SAIDA, exist_ok=True)
    pit = PIT(momento_pagamento=a.momento if a.acao == "simular" else None)
    so = SinaisV21(pit, a.modo_estatal, ad)
    arq = arquivo_sinais(a.modo_estatal, ad)
    if a.acao == "sinais":
        dados = so.construir(START, END)
        pickle.dump(dados, open(arq, "wb"))
        print("sinais gravados em", arq, "(adaptações desfeitas: %s)" % (", ".join(ad.ativas()) or "nenhuma"))
        return
    dados = pickle.load(open(arq, "rb"))
    assert tuple(dados.get("adaptacoes", ())) == ad.ativas(), "sinais de outra combinação de chaves"
    prm = ParamsV21(cenario_estimados=a.cenario_estimados, cenario_saida=a.cenario_saida, execucao=a.execucao,
                    sem_units=ad.sem_units, adaptacoes=ad.ativas())
    m = Motor(FontePIT(pit), SinaisProntos(dados, so), prm).run()
    tag = "_".join([a.modo_estatal, a.cenario_estimados, a.cenario_saida, a.execucao, a.momento] +
                   (["+".join(ad.ativas())] if ad.ativas() else []))
    pickle.dump({"log": m.log, "fills": m.fills, "flags": m.flags, "params": prm,
                 "adaptacoes": ad.ativas(), "olha_a_frente": ad.codigo_periodo_inteiro,
                 "momento_pagamento": a.momento, "momento_pagamento_efetivo": pit.momento_pagamento_efetivo,
                 "registro": (ver, h), "caixa_estimado": m.caixa_estimado()},
                open(os.path.join(SAIDA, "etapa0_%s.pkl" % tag), "wb"))


if __name__ == "__main__":
    main()
