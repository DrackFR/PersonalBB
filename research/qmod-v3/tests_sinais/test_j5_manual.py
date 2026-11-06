"""J5 nas quatro variantes, conferido à mão em 7 empresas × exercícios 2020 e 2023 (DFP consolidado).

    python3 -I tests_sinais/test_j5_manual.py

As linhas de cada variante foram escolhidas à mão, lendo as descrições do arquivo da CVM (listadas abaixo, em
CONTAS). Os valores vêm direto do zip do DFP; a conta é impressa e comparada com a ficha de qmodv3.sinais em
t = dia seguinte ao DT_RECEB do DFP (o TTM é o próprio exercício). Só sinais.
"""
import datetime
import os
import sqlite3
import sys
import zipfile

AQUI = os.path.dirname(os.path.abspath(__file__))
V3 = os.path.dirname(AQUI)
sys.path.insert(0, V3)
sys.path.insert(0, os.path.join(V3, "pipeline"))
sys.path.insert(0, AQUI)
from pit import PIT  # noqa: E402
from qmodv3.sinais import Config, Sinais  # noqa: E402
import cvm_financeiro as ex  # noqa: E402  (só o leitor de CSV; a escolha das linhas é a de CONTAS)

RAW = "/mnt/user-data/uploads/Local--PersonalBB/data/raw/cvm"
NOMES = {12653: "Klabin", 13986: "Suzano", 20575: "JBS", 9512: "Petrobras", 4170: "Vale", 20087: "Embraer",
         3980: "Gerdau"}
# (cd, ano): (b: subcontas de câmbio/derivativos retiradas, c: linhas de juros pagos, observação)
CONTAS = {
    (3980, 2020): (["3.06.02.02"], ["6.01.03.01", "6.01.03.03"], "b: tira 'variação cambial, líquida'; 'perdas c/ instrumentos financeiros' sem 'derivativo' fica; c: juros de empréstimos + juros de arrendamento (6.01.03.03), incluídos na rc6 (round 2)"),
    (3980, 2023): (["3.06.02.02"], ["6.01.03.01", "6.01.03.03"], "idem"),
    (4170, 2020): ([], ["6.01.03.03"], "b: subcontas zeradas (nada a tirar)"),
    (4170, 2023): ([], ["6.01.03.03"], "idem"),
    (9512, 2020): ([], ["6.03.04"], "b: 'variações monetárias e cambiais líquidas' é mista, fica (marcada); c: 'amortizações de juros'"),
    (9512, 2023): ([], ["6.03.04"], "idem"),
    (12653, 2020): ([], ["6.01.01.07", "6.01.02.12", "6.03.09"], "b: sem subcontas (total); c: 6.01.01.07 vale 0"),
    (12653, 2023): ([], ["6.01.02.12", "6.03.09"], "b: sem subcontas"),
    (13986, 2020): ([], ["6.01.03.01", "6.01.03.02"], "b: sem subcontas; c: juros e juros da recompra de bonds"),
    (13986, 2023): ([], ["6.01.03.01"], "d: resultado financeiro positivo → não aplicável"),
    (20087, 2020): ([], [], "b: só variação monetária (fica); c: nenhuma linha de juros pagos → não calculável"),
    (20087, 2023): ([], ["6.01.02.15"], "c: 'juros pagos' em 6.01.02"),
    (20575, 2020): ([], ["6.01.03.01"], "b: sem subcontas"),
    (20575, 2023): ([], ["6.01.03.01"], "b: sem subcontas"),
}

FALHAS = []


def confere(nome, obtido, esperado, tol=1e-6):
    ok = (obtido is None and esperado is None) or (obtido is not None and esperado is not None and
                                                  abs(obtido - esperado) <= tol * max(1.0, abs(esperado)))
    if not ok:
        FALHAS.append(nome)
    return "ok" if ok else "ERRO"


def main():
    p = PIT()
    S = Sinais(p, Config.completo(trava_origem="2023-01-31"))
    fund = sqlite3.connect("file:%s?mode=ro" % os.path.join(V3, "base", "fundamentos.sqlite"), uri=True)
    tab = []
    for ano in (2020, 2023):
        z = zipfile.ZipFile(os.path.join(RAW, "dfp_cia_aberta_%d.zip" % ano))
        dre = ex.le(z, "dfp_cia_aberta_DRE_con_%d.csv" % ano, ("3.",))
        dfc = ex.le(z, "dfp_cia_aberta_DFC_MI_con_%d.csv" % ano, ("6.01", "6.03"))
        for cd in NOMES:
            k = next(k for k in dre if k[0] == cd and k[1] == "%d-12-31" % ano and k[3] == "ult")
            acum = lambda per: {c: (v[0], v[2]) for c, v in per[min(per, key=lambda x: x[0] or "")].items()}  # noqa: E731
            lin, fl = acum(dre[k]), (acum(dfc[k]) if k in dfc else {})
            rb, rc, obs = CONTAS[(cd, ano)]
            ebit = lin["3.05"][1]
            df = lin["3.06.02"][1]
            rf = lin["3.06"][1]
            den = {"a": abs(df), "b": abs(df - sum(lin[c][1] for c in rb)),
                   "c": (-sum(fl[c][1] for c in rc)) if rc else None, "d": abs(rf) if rf < 0 else None}
            receb = fund.execute("SELECT dt_receb FROM documento WHERE cd_cvm=? AND doc='DFP' AND dt_refer=? AND "
                                 "tem_numeros=1", (cd, "%d-12-31" % ano)).fetchone()[0]
            t = (datetime.date.fromisoformat(receb) + datetime.timedelta(days=1)).isoformat()
            f = S.ficha(cd, t)
            var = f["J"]["J5"]["variantes"]
            assert f["dt_refer_ttm"] == "%d-12-31" % ano and f["doc_ttm"] == "DFP", (cd, ano, f["dt_refer_ttm"])
            print("== %s %d (t = %s)  EBIT = %.1f mi; %s" % (NOMES[cd], ano, t, ebit / 1e6, obs))
            print("   linhas b: %s | linhas c: %s" % (
                ", ".join("%s %s = %.1f" % (c, lin[c][0][:40], lin[c][1] / 1e6) for c in rb) or "nenhuma",
                ", ".join("%s %s = %.1f" % (c, fl[c][0][:50], fl[c][1] / 1e6) for c in rc) or "nenhuma"))
            linha = [NOMES[cd], str(ano), "%.0f" % (ebit / 1e6)]
            for v in "abcd":
                esp = den[v]
                x = var[v]
                if v == "d" and rf >= 0:
                    st = confere("%s %d d" % (NOMES[cd], ano), 1.0 if x.get("nao_aplicavel") else 0.0, 1.0)
                    print("   %s d) resultado financeiro %.1f ≥ 0 → não aplicável" % (st, rf / 1e6))
                    linha.append("n/a")
                    continue
                if esp is None:
                    st = confere("%s %d %s" % (NOMES[cd], ano, v), 1.0 if not x["calculavel"] else 0.0, 1.0)
                    print("   %s %s) não calculável (%s); com fallback, vale a)" % (st, v, ",".join(x["flags"])))
                    linha.append("—")
                    continue
                st = confere("%s %d %s" % (NOMES[cd], ano, v), x["den"], esp)
                cob = ebit / esp
                st2 = confere("%s %d %s sinal" % (NOMES[cd], ano, v), 1.0 if x["sinal"] else 0.0, 1.0 if cob < 1 else 0.0)
                print("   %s/%s %s) den = %.1f mi; EBIT/den = %.1f/%.1f = %.2f → J5 %s  [flags: %s]" % (
                    st, st2, v, esp / 1e6, ebit / 1e6, esp / 1e6, cob, "SIM" if cob < 1 else "não",
                    ",".join(x["flags"]) or "-"))
                linha.append("%.2f%s" % (cob, "*" if cob < 1 else ""))
            tab.append(linha)
    print("\n| Empresa | Ano | EBIT (R$ mi) | a) bruta | b) sem câmbio/deriv. | c) juros pagos | d) resultado líquido |")
    print("|---|---|---:|---:|---:|---:|---:|")
    for x in tab:
        print("| " + " | ".join(x) + " |")
    print("(* = cobertura < 1: J5 elimina; — = não calculável; n/a = resultado financeiro ≥ 0)")
    print("%d conferências com falha: %s" % (len(FALHAS), FALHAS))
    sys.exit(1 if FALHAS else 0)


if __name__ == "__main__":
    main()
