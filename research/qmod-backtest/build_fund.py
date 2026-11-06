"""Extrai fundamentos anuais point-in-time dos ZIPs DFP da CVM (2013-2026).

Para cada (empresa, exercício) guarda até duas leituras: a do próprio DFP (ÚLTIMO) e a reapresentada como
PENÚLTIMO no DFP seguinte. Cada leitura vale a partir do DT_RECEB da maior versão daquele ZIP (os números do
ZIP são os da última versão). No backtest, usa-se a leitura mais antiga já disponível na data.
Saída: fund.csv
"""
import csv, io, re, sys, zipfile
from collections import defaultdict

DATA = sys.argv[1]
OUT = sys.argv[2]
YEARS = range(2013, 2027)
STMTS = ("DRE", "BPA", "BPP", "DFC_MI")


def rd(z, name):
    try:
        f = z.open(name)
    except KeyError:
        return []
    return csv.DictReader(io.TextIOWrapper(f, encoding="latin-1", newline=""), delimiter=";")


def val(r):
    v = float(r["VL_CONTA"] or 0)
    return v * 1000 if r.get("ESCALA_MOEDA", "").upper() == "MIL" else v


out = []
for y in YEARS:
    z = zipfile.ZipFile(f"{DATA}/dfp_cia_aberta_{y}.zip")
    # índice: maior versão por (cd, dt_refer) e seu DT_RECEB
    idx = {}
    for r in rd(z, f"dfp_cia_aberta_{y}.csv"):
        k = (str(int(r["CD_CVM"])), r["DT_REFER"])
        v = int(r["VERSAO"])
        if k not in idx or v > idx[k][0]:
            idx[k] = (v, r["DT_RECEB"])
    # contas: acc[basis][(cd, dt_refer, ordem)][stmt][cd_conta] = (ds, valor)
    acc = {b: defaultdict(lambda: defaultdict(dict)) for b in ("con", "ind")}
    for b in ("con", "ind"):
        for st in STMTS:
            for r in rd(z, f"dfp_cia_aberta_{st}_{b}_{y}.csv"):
                k = (str(int(r["CD_CVM"])), r["DT_REFER"], r["ORDEM_EXERC"][:3].upper())
                acc[b][k][st][r["CD_CONTA"]] = (r["DS_CONTA"], val(r))
    keys = set(acc["con"]) | set(acc["ind"])
    for k in keys:
        cd, dt_refer, ordem = k
        if k in acc["con"] and acc["con"][k]["DRE"]:
            basis, s = "con", acc["con"][k]
        else:
            basis, s = "ind", acc["ind"][k]
        dre, bpa, bpp, dfc = s["DRE"], s["BPA"], s["BPP"], s["DFC_MI"]
        if not dre or not bpp:
            continue
        g = lambda d, c: d[c][1] if c in d else None
        ds301 = dre.get("3.01", ("", None))[0].lower()
        fin = "intermedia" in ds301 or "prêmios" in ds301 or "premios" in ds301
        # lucro: total e atribuído aos controladores
        ni_total, ni_parent = None, None
        for c, (ds, v) in sorted(dre.items()):
            dl = ds.lower()
            if c.count(".") == 1 and ("lucro" in dl or "prejuízo" in dl or "resultado" in dl) and ("período" in dl or "exercício" in dl) and "antes" not in dl and "operaç" not in dl:
                ni_total = v  # o último nível-2 com 'lucro/prejuízo do período'
        for c, (ds, v) in dre.items():
            dl = ds.lower()
            if c.count(".") == 2 and ("controlador" in dl and "não" not in dl and "nao" not in dl):
                ni_parent = v
        if ni_parent is None:
            ni_parent = ni_total
        # PL: conta de nível 2 do passivo que começa com 'Patrimônio Líquido'
        eq_total, eq_minor = None, 0.0
        for c, (ds, v) in bpp.items():
            if c.count(".") == 1 and ds.lower().startswith("patrim"):
                eq_total = v
                pref = c
        if eq_total is not None:
            for c, (ds, v) in bpp.items():
                if c.startswith(pref + ".") and c.count(".") == 2 and "não controlador" in ds.lower():
                    eq_minor = v
        eq_parent = None if eq_total is None else eq_total - (eq_minor or 0.0)
        rev = g(dre, "3.01")
        ebit = None if fin else g(dre, "3.05")
        debt = None if fin else (g(bpp, "2.01.04") or 0.0) + (g(bpp, "2.02.01") or 0.0)
        cash = None if fin else (g(bpa, "1.01.01") or 0.0) + (g(bpa, "1.01.02") or 0.0)
        da, fco, capex = None, None, None
        if dfc and not fin:
            fco = g(dfc, "6.01")
            da = sum(abs(v) for c, (ds, v) in dfc.items() if c.startswith("6.01.01.") and re.search(r"deprecia|amortiza|exaust", ds.lower())) or None
            capex = sum(v for c, (ds, v) in dfc.items() if c.startswith("6.02.") and v < 0 and re.search(r"imobilizad|intang", ds.lower()) and not re.search(r"venda|alienaç", ds.lower()))
        v_, receb = idx.get((cd, dt_refer), (None, None))
        if receb is None:
            continue
        fy = int(dt_refer[:4]) - (1 if ordem.startswith("PEN") else 0)
        out.append(dict(cd_cvm=cd, fy=fy, zip_year=y, ordem=ordem, avail=receb, basis=basis, fin=int(fin),
                        rev=rev, ebit=ebit, ni_total=ni_total, ni_parent=ni_parent, eq_total=eq_total,
                        eq_parent=eq_parent, debt=debt, cash=cash, da=da, fco=fco, capex=capex))
    print(y, len(out), flush=True)

with open(OUT, "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(out[0]))
    w.writeheader()
    w.writerows(out)
