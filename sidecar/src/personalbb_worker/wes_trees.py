"""ECST concept trees: category -> concept -> series, per country (data only; wes.py serves them).

United States: FRED (keyless graph CSV), University of Michigan Surveys of Consumers, OECD composite confidence and
IMF WEO. Brazil: BCB SGS, Ipeadata (CNI, CNC, Fecomercio-SP, FGV construction, IBGE), OECD CLI, IMF WEO. Any other
country: a generic tree built from OECD (CLI, CPI, unemployment, GDP, production, rates), IMF WEO (annual, with
projections) and World Bank (demographics, trade shares) — rows without data for a country stay empty with a reason.

Every FRED id here answered on 2026-12-03 (graph/api/series metadata + fredgraph.csv); SGS codes were matched against
labelled Ipeadata series or BCB catalogue titles where marked in the research notes; Ipeadata codes are catalogue
entries. Node ids are dotted paths (surveys.consumer.indicators.finances.pago); a leaf's id ends in its series slug.

Leaf series: {source, id, ticker, unit (en), unit_pt, chg (pct = % changes make sense, pp = show differences),
freq (D|W|M|Q|A), sa (bool)} plus source-specific keys (column for UMich, oecd = (alias, key) for OECD).
"""

import copy

from .sources import umich

FRED, UMICH, SGS, IPEA, OECD, IMF, WB = "fred", "umich", "sgs", "ipea", "oecd", "imf", "wb"
# source id -> display name, label [pt, en], site, attribution (shown in the table notes)
SOURCES = {
    FRED: {"name": "FRED", "label": ["FRED (Fed de St. Louis)", "FRED (St. Louis Fed)"], "url": "https://fred.stlouisfed.org",
           "attribution": "FRED, Federal Reserve Bank of St. Louis (series from BLS, BEA, Census, the Federal Reserve and others)"},
    UMICH: {"name": umich.SOURCE, "label": ["Universidade de Michigan", "University of Michigan"],
            "url": "https://data.sca.isr.umich.edu", "attribution": umich.ATTRIBUTION, "licence": umich.AGREEMENT},
    SGS: {"name": "BCB SGS", "label": ["BCB SGS", "BCB SGS"], "url": "https://www3.bcb.gov.br/sgspub/",
          "attribution": "Banco Central do Brasil — SGS (IBGE, FGV, Fipe and other original producers)"},
    IPEA: {"name": "Ipeadata", "label": ["Ipeadata", "Ipeadata"], "url": "https://www.ipeadata.gov.br",
           "attribution": "Ipeadata (CNI, CNC, Fecomercio-SP, FGV, IBGE and other original producers)"},
    OECD: {"name": "OECD", "label": ["OCDE", "OECD"], "url": "https://data-explorer.oecd.org",
           "attribution": "OECD Data Explorer (CC BY 4.0)"},
    IMF: {"name": "IMF WEO", "label": ["FMI WEO", "IMF WEO"], "url": "https://www.imf.org/external/datamapper",
          "attribution": "IMF World Economic Outlook (annual; the current and later years are projections)"},
    WB: {"name": "World Bank WDI", "label": ["Banco Mundial", "World Bank"], "url": "https://data.worldbank.org",
         "attribution": "World Bank WDI (CC BY 4.0)"},
}

# unit key -> (pt, en, change kind)
UNITS = {
    "pct": ("%", "%", "pp"), "pctgdp": ("% do PIB", "% of GDP", "pp"), "saar": ("% anualizada", "% ann. rate", "pp"),
    "yoy": ("% a/a", "% y/y", "pp"), "qoq": ("% t/t", "% q/q", "pp"), "pp": ("p.p.", "pp", "pp"),
    "diff": ("Índice de difusão", "Diffusion index", "pp"), "idx": ("Índice", "Index", "pct"),
    "idx_z": ("Índice (0 = média)", "Index (0 = average)", "pp"), "idx_gdp": ("Índice (escala % a/a do PIB)", "Index (GDP % y/y scale)", "pp"),
    "idx17": ("Índice 2017=100", "Index 2017=100", "pct"), "idx22": ("Índice 2022=100", "Index 2022=100", "pct"),
    "idx8284": ("Índice 1982-84=100", "Index 1982-84=100", "pct"), "idx82": ("Índice 1982=100", "Index 1982=100", "pct"),
    "idx09": ("Índice nov/2009=100", "Index Nov 2009=100", "pct"), "idx00": ("Índice 2000=100", "Index 2000=100", "pct"),
    "idx07": ("Índice 2007=100", "Index 2007=100", "pct"), "idx05": ("Índice dez/2005=100", "Index Dec 2005=100", "pct"),
    "idxjan00": ("Índice jan/2000=100", "Index Jan 2000=100", "pct"), "idx80": ("Índice 1º tri 1980=100", "Index 1980 Q1=100", "pct"),
    "idx06": ("Índice jan/2006=100", "Index Jan 2006=100", "pct"), "idx71": ("Índice 5/fev/1971=100", "Index Feb 5 1971=100", "pct"),
    "ics": umich.U_IDX + ("pct",), "bal": umich.U_BAL + ("pp",), "med_pct": umich.U_MED + ("pp",),
    "bn": ("US$ bi", "US$ bn", "pct"), "bn17": ("US$ bi encadeados 2017", "US$ bn, chained 2017", "pct"),
    "mn": ("US$ mi", "US$ mn", "pct"), "mn17": ("US$ mi encadeados 2017", "US$ mn, chained 2017", "pct"),
    "mn8284": ("US$ mi de 1982-84", "US$ mn, 1982-84 $", "pct"), "usd17": ("US$ encadeados 2017", "Chained 2017 US$", "pct"),
    "usd": ("US$", "US$", "pct"), "usdh": ("US$ por hora", "US$ per hour", "pct"), "hours": ("Horas", "Hours", "pct"),
    "weeks": ("Semanas", "Weeks", "pct"), "th": ("Mil", "Thous.", "pct"), "thp": ("Mil pessoas", "Thous. persons", "pct"),
    "persons": ("Pessoas", "Persons", "pct"), "num": ("Número", "Number", "pct"), "thu": ("Mil unidades", "Thous. units", "pct"),
    "mnu": ("Milhões de unidades", "Mil. units", "pct"), "units": ("Unidades", "Units", "pct"), "ratio": ("Razão", "Ratio", "pp"),
    "months": ("Meses de oferta", "Months' supply", "pp"), "binary": ("+1 ou 0", "+1 or 0", "pp"),
    "sd": ("Desvios-padrão", "Std. deviations", "pp"), "years": ("Anos", "Years", "pp"),
    "per1000": ("Por 1.000 pessoas", "Per 1,000 people", "pp"), "usdbbl": ("US$ por barril", "US$ per barrel", "pct"),
    "usdeur": ("US$ por euro", "US$ per euro", "pct"),
    # Brazil
    "brl_mn": ("R$ mi", "BRL mn", "pct"), "brl_th": ("R$ mil", "BRL thous.", "pct"), "brl": ("R$", "BRL", "pct"),
    "brl_usd": ("R$ por US$", "BRL per US$", "pct"), "brl_eur": ("R$ por euro", "BRL per euro", "pct"),
    "pct_m": ("% a.m.", "% m/m", "pp"), "pct_a": ("% a.a.", "% p.a.", "pp"), "pct_d": ("% a.d.", "% per day", "pp"),
    "pct_12m": ("% em 12 meses", "% 12 months", "pp"), "pct_inc": ("% da renda", "% of income", "pp"),
    "share": ("Proporção (0-1)", "Share (0-1)", "pp"),
    "bp": ("p.b.", "bp", "pp"),
}


# ------------------------------------------------------------------ builders

def G(slug, pt, en, *children, default_source=None, unavailable=None, note=None) -> dict:
    """A concept group. `unavailable` = (pt, en) reason when no free source exists (the node stays, empty)."""
    out = {"slug": slug, "label": [pt, en], "children": list(children)}
    if default_source:
        out["default_source"] = default_source
    if unavailable:
        out["unavailable"] = list(unavailable)
    if note:
        out["note"] = list(note)
    return out


def _leaf(slug, pt, en, source, sid, ticker, unit, freq, sa, chg=None, **extra) -> dict:
    upt, uen, kind = UNITS[unit]
    return {"slug": slug, "label": [pt, en],
            "series": {"source": source, "id": sid, "ticker": ticker, "unit": uen, "unit_pt": upt, "chg": chg or kind,
                       "freq": freq, "sa": sa, **extra}}


def F(sid, pt, en, unit, freq, sa=True, chg=None, **extra) -> dict:
    return _leaf(sid.lower(), pt, en, FRED, sid, f"FRED:{sid}", unit, freq, sa, chg, **extra)


def S(code, pt, en, unit, freq, sa=False, chg=None, **extra) -> dict:
    return _leaf(f"sgs{code}", pt, en, SGS, str(code), f"SGS:{code}", unit, freq, sa, chg, **extra)


def I(code, pt, en, unit, freq="M", sa=False, chg=None, **extra) -> dict:  # noqa: E743 (Ipeadata)
    return _leaf(code.lower(), pt, en, IPEA, code, f"IPEA:{code}", unit, freq, sa, chg, **extra)


def O(alias, key, pt, en, unit, freq="M", sa=True, chg=None) -> dict:  # noqa: E743 (OECD)
    """OECD series of a curated flow alias (sources/oecd.FLOWS); `key` may hold {C} for the country code."""
    slug = "oecd_" + key.replace("{C}.", "").replace(".", "_").replace("{C}", "").lower().strip("_")
    return _leaf(slug, pt, en, OECD, f"{alias}.{key}", f"OECD:{alias}.{key}", unit, freq, sa, chg, oecd=[alias, key])


def W(ind, pt, en, unit) -> dict:
    """IMF WEO indicator (annual; ecst.WEO ids); the country is filled in by finalize()."""
    return _leaf(f"weo_{ind.lower()}", pt, en, IMF, ind, f"IMF:{ind}.{{C}}", unit, "A", False, weo=ind)


def B(ind, pt, en, unit) -> dict:
    """World Bank WDI indicator (annual)."""
    return _leaf("wb_" + ind.lower().replace(".", "_"), pt, en, WB, ind, f"WB:{ind}.{{C}}", unit, "A", False, wb=ind)


def U(var: str) -> dict:
    """University of Michigan variable (main statistic, components below it in the All Respondents tab)."""
    table, stat, pt, en, unit, comps = umich.VARS[var]
    kind = "pct" if unit in (umich.U_IDX, umich.U_USD_MED) else "pp"
    return {"slug": stat, "label": [pt, en],
            "series": {"source": UMICH, "id": stat, "ticker": umich.ticker(stat), "unit": unit[1], "unit_pt": unit[0],
                       "chg": kind, "freq": "M", "sa": False, "column": umich.column(stat), "table": table,
                       "components": [{"id": c[0], "label": [c[1], c[2]], "ticker": umich.ticker(c[0]),
                                       "column": umich.column(c[0]), "unit": c[3][1], "unit_pt": c[3][0],
                                       "chg": "pct" if c[3] == umich.U_USD else "pp"} for c in comps]}}


def UM(column: str) -> dict:
    """Memo column of the archive's all-respondent table (sentiment by group)."""
    pt, en = umich.MEMO[column]
    return {"slug": column, "label": [f"Sentimento — {pt}", f"Sentiment — {en}"],
            "series": {"source": UMICH, "id": column, "ticker": umich.ticker(column, "memo"), "unit": umich.U_IDX[1],
                       "unit_pt": umich.U_IDX[0], "chg": "pct", "freq": "M", "sa": False, "column": column, "memo": True}}


def umich_children() -> list[dict]:
    """The University of Michigan part of Consumer Confidence, laid out like the reference screen."""
    out = []
    for slug, pt, en, subs in umich.TREE:
        out.append(G(slug, pt, en, *[G(s, spt, sen, *[U(v) for v in vs]) for s, spt, sen, vs in subs]))
    out.append(G("memo", "Memo: sentimento por grupo", "Memo: Sentiment by Group", *[UM(c) for c in umich.MEMO]))
    pt, en = umich.PARTY_NOTE.split(" / ")
    out.append(G("party", "Identificação partidária", "Political Party Identification", unavailable=(pt, en)))
    return out


def weo_children() -> list[dict]:
    return [W("NGDP_RPCH", "PIB real (var. %)", "Real GDP growth", "pct"),
            W("PCPIPCH", "Inflação média", "Inflation, average", "pct"),
            W("PCPIEPCH", "Inflação fim de período", "Inflation, end of period", "pct"),
            W("LUR", "Desemprego", "Unemployment rate", "pct"),
            W("BCA_NGDPD", "Conta corrente", "Current account", "pctgdp"),
            W("GGXCNL_NGDP", "Resultado nominal do governo", "Government net lending/borrowing", "pctgdp"),
            W("GGXWDG_NGDP", "Dívida bruta do governo", "Government gross debt", "pctgdp"),
            W("NGDPD", "PIB nominal (US$ bi)", "GDP, current prices (US$ bn)", "bn"),
            W("NGDPDPC", "PIB per capita (US$)", "GDP per capita (US$)", "usd")]


# ------------------------------------------------------------------ United States

CLI_KEY = "{C}.M.{M}.IX._Z.AA.IX._Z.H"


def us_tree() -> list[dict]:
    U_ = UMICH
    return [
        G("key", "Indicadores-chave", "Key Indicators",
          F("GDPC1", "PIB real", "Real GDP", "bn17", "Q"),
          F("A191RL1Q225SBEA", "PIB real, var. % t/t anualizada", "Real GDP, % q/q SAAR", "saar", "Q"),
          F("CPIAUCSL", "CPI cheio", "CPI, all items", "idx8284", "M"),
          F("CPILFESL", "Núcleo do CPI (ex-alimentos e energia)", "Core CPI (ex food & energy)", "idx8284", "M"),
          F("PCEPILFE", "Núcleo do PCE", "Core PCE price index", "idx17", "M"),
          F("UNRATE", "Taxa de desemprego", "Unemployment rate", "pct", "M"),
          F("PAYEMS", "Emprego não agrícola (payroll)", "Nonfarm payrolls", "thp", "M"),
          F("INDPRO", "Produção industrial", "Industrial production", "idx22", "M"),
          F("RSAFS", "Vendas no varejo e alimentação", "Retail & food services sales", "mn", "M"),
          F("HOUST", "Início de construções residenciais", "Housing starts", "thu", "M"),
          F("UMCSENT", "Sentimento do consumidor (UMich, cópia FRED)", "Consumer sentiment (UMich, FRED copy)", "ics", "M", False),
          F("FEDFUNDS", "Fed funds efetiva", "Effective fed funds rate", "pct", "M", False),
          F("DGS10", "Treasury 10 anos", "10-year Treasury yield", "pct", "D", False)),
        G("gdp", "Contas nacionais (PIB)", "National Accounts (GDP)",
          F("GDPC1", "PIB real", "Real GDP", "bn17", "Q"),
          F("GDP", "PIB nominal", "Nominal GDP", "bn", "Q"),
          F("A191RL1Q225SBEA", "PIB real, var. % t/t anualizada", "Real GDP, % q/q SAAR", "saar", "Q"),
          F("PCECC96", "Consumo pessoal real", "Real personal consumption", "bn17", "Q"),
          F("GPDIC1", "Investimento privado bruto real", "Real gross private domestic investment", "bn17", "Q"),
          F("GCEC1", "Consumo e investimento do governo, real", "Real government consumption & investment", "bn17", "Q"),
          F("NETEXC", "Exportações líquidas reais", "Real net exports", "bn17", "Q", chg="pp"),
          F("EXPGSC1", "Exportações reais", "Real exports", "bn17", "Q"),
          F("IMPGSC1", "Importações reais", "Real imports", "bn17", "Q"),
          F("A261RX1Q020SBEA", "Renda interna bruta real (GDI)", "Real gross domestic income", "bn17", "Q"),
          F("GDPDEF", "Deflator implícito do PIB", "GDP implicit price deflator", "idx17", "Q"),
          F("A939RX0Q048SBEA", "PIB real per capita", "Real GDP per capita", "usd17", "Q"),
          F("CP", "Lucros corporativos após impostos", "Corporate profits after tax", "bn", "Q"),
          F("OPHNFB", "Produtividade do trabalho (setor não agrícola)", "Labor productivity (nonfarm business)", "idx17", "Q"),
          F("GDPNOW", "GDPNow, Fed de Atlanta (modelo)", "GDPNow, Atlanta Fed (model nowcast)", "saar", "Q")),
        G("prices", "Preços", "Prices",
          G("consumer", "Ao consumidor", "Consumer",
            F("CPIAUCSL", "CPI cheio", "CPI, all items", "idx8284", "M"),
            F("CPIAUCNS", "CPI cheio, sem ajuste sazonal", "CPI, all items (NSA)", "idx8284", "M", False),
            F("CPILFESL", "Núcleo do CPI", "Core CPI", "idx8284", "M"),
            F("CPIENGSL", "CPI energia", "CPI energy", "idx8284", "M"),
            F("CPIUFDSL", "CPI alimentos", "CPI food", "idx8284", "M"),
            F("CUSR0000SAH1", "CPI moradia", "CPI shelter", "idx8284", "M"),
            F("CUSR0000SAS", "CPI serviços", "CPI services", "idx8284", "M"),
            F("CUSR0000SASLE", "CPI serviços exceto energia", "CPI services less energy", "idx8284", "M"),
            F("PCEPI", "Deflator do PCE", "PCE price index", "idx17", "M"),
            F("PCEPILFE", "Núcleo do PCE", "Core PCE price index", "idx17", "M")),
          G("altcore", "Núcleos alternativos", "Alternative Core Measures",
            F("MEDCPIM158SFRBCLE", "CPI mediano, Fed de Cleveland", "Median CPI, Cleveland Fed", "saar", "M"),
            F("TRMMEANCPIM158SFRBCLE", "CPI média aparada 16%, Fed de Cleveland", "16% trimmed-mean CPI, Cleveland Fed", "saar", "M"),
            F("CORESTICKM159SFRBATL", "CPI de preços rígidos (núcleo), Fed de Atlanta", "Sticky-price core CPI, Atlanta Fed", "yoy", "M"),
            F("PCETRIM12M159SFRBDAL", "PCE média aparada, Fed de Dallas", "Trimmed-mean PCE, Dallas Fed", "yoy", "M")),
          G("producer", "Ao produtor e comércio exterior", "Producer & Trade Prices",
            F("PPIFIS", "PPI demanda final", "PPI final demand", "idx09", "M"),
            F("PPIACO", "PPI todas as commodities", "PPI all commodities", "idx82", "M", False),
            F("IR", "Preços de importação", "Import price index", "idx00", "M", False),
            F("IQ", "Preços de exportação", "Export price index", "idx00", "M", False)),
          G("expectations", "Expectativas de inflação", "Inflation Expectations",
            F("MICH", "Expectativa de inflação 1 ano (UMich, cópia FRED)", "1-year inflation expectation (UMich, FRED copy)", "pct", "M", False),
            F("EXPINF1YR", "Inflação esperada 1 ano, Fed de Cleveland (modelo)", "1-year expected inflation, Cleveland Fed (model)", "pct", "M", False),
            F("T5YIE", "Inflação implícita 5 anos", "5-year breakeven inflation", "pct", "D", False),
            F("T10YIE", "Inflação implícita 10 anos", "10-year breakeven inflation", "pct", "D", False),
            U("px1"), U("px5"))),
        G("labor", "Mercado de trabalho", "Labor Market",
          F("PAYEMS", "Emprego não agrícola (payroll)", "Nonfarm payrolls", "thp", "M"),
          F("UNRATE", "Taxa de desemprego", "Unemployment rate", "pct", "M"),
          F("U6RATE", "Desemprego ampliado (U-6)", "U-6 underemployment rate", "pct", "M"),
          F("CIVPART", "Taxa de participação", "Labor force participation rate", "pct", "M"),
          F("EMRATIO", "Razão emprego/população", "Employment-population ratio", "pct", "M"),
          F("CLF16OV", "Força de trabalho civil", "Civilian labor force", "thp", "M"),
          F("CES0500000003", "Salário médio por hora, setor privado", "Average hourly earnings, private", "usdh", "M"),
          F("AWHAETP", "Horas semanais médias, setor privado", "Average weekly hours, private", "hours", "M"),
          F("ICSA", "Pedidos iniciais de seguro-desemprego", "Initial jobless claims", "num", "W"),
          F("CCSA", "Pedidos contínuos de seguro-desemprego", "Continuing jobless claims", "num", "W"),
          F("JTSJOL", "Vagas abertas (JOLTS)", "Job openings (JOLTS)", "th", "M"),
          F("JTSHIL", "Contratações (JOLTS)", "Hires (JOLTS)", "th", "M"),
          F("JTSQUR", "Taxa de pedidos de demissão (JOLTS)", "Quits rate (JOLTS)", "pct", "M"),
          F("ECIALLCIV", "Índice de custo do emprego", "Employment cost index", "idx05", "Q"),
          F("ADPMNUSNERSA", "Emprego privado ADP (mensal)", "ADP private payrolls (monthly)", "persons", "M"),
          F("ADPWNUSNERSA", "Emprego privado ADP (semanal)", "ADP private payrolls (weekly)", "persons", "W"),
          F("UEMPMEAN", "Duração média do desemprego", "Average weeks unemployed", "weeks", "M")),
        G("retail", "Varejo e atacado", "Retail & Wholesale Sector",
          F("RSAFS", "Vendas no varejo e alimentação", "Retail & food services sales", "mn", "M"),
          F("RSXFS", "Vendas no varejo (sem alimentação fora)", "Retail trade sales", "mn", "M"),
          F("RRSFS", "Vendas reais no varejo e alimentação", "Real retail & food services sales", "mn8284", "M"),
          F("RSNSR", "Varejo não-loja (comércio eletrônico)", "Nonstore retailers", "mn", "M"),
          F("RSFSDP", "Bares e restaurantes", "Food services & drinking places", "mn", "M"),
          F("RSGASS", "Postos de gasolina", "Gasoline stations", "mn", "M"),
          F("MRTSSM44X72USS", "Varejo e alimentação (pesquisa mensal)", "Retail trade & food services (monthly survey)", "mn", "M"),
          F("TOTALSA", "Vendas totais de veículos", "Total vehicle sales", "mnu", "M"),
          F("DAUTOSA", "Vendas de automóveis domésticos", "Domestic auto sales", "thu", "M"),
          F("WHLSLRSMSA", "Vendas do atacado", "Merchant wholesalers' sales", "mn", "M")),
        G("industrial", "Setor industrial", "Industrial Sector",
          F("INDPRO", "Produção industrial", "Industrial production", "idx22", "M"),
          F("IPMAN", "Produção industrial: transformação", "Industrial production: manufacturing", "idx22", "M"),
          F("IPMINE", "Produção industrial: mineração", "Industrial production: mining", "idx22", "M"),
          F("IPUTIL", "Produção industrial: utilidades", "Industrial production: utilities", "idx22", "M"),
          F("TCU", "Utilização da capacidade, total", "Capacity utilization, total", "pct", "M"),
          F("MCUMFN", "Utilização da capacidade, transformação", "Capacity utilization, manufacturing", "pct", "M"),
          F("DGORDER", "Encomendas de bens duráveis", "Durable goods orders", "mn", "M"),
          F("ADXTNO", "Encomendas de duráveis ex-transporte", "Durable goods orders ex transportation", "mn", "M"),
          F("NEWORDER", "Encomendas de bens de capital ex-defesa ex-aeronaves", "Core capital goods orders", "mn", "M"),
          F("ANDENO", "Encomendas de bens de capital ex-defesa", "Nondefense capital goods orders", "mn", "M"),
          F("AMTMNO", "Encomendas totais da indústria", "Total manufacturing new orders", "mn", "M"),
          F("AMTMVS", "Embarques da indústria", "Manufacturing shipments", "mn", "M")),
        G("inventories", "Estoques da indústria e comércio", "Manufacturing & Trade Inventories",
          F("BUSINV", "Estoques das empresas", "Total business inventories", "mn", "M"),
          F("TOTBUSSMSA", "Vendas totais das empresas", "Total business sales", "mn", "M"),
          F("ISRATIO", "Estoques/vendas, total", "Inventories-to-sales ratio", "ratio", "M"),
          F("MNFCTRIMSA", "Estoques da indústria", "Manufacturers' inventories", "mn", "M"),
          F("MNFCTRIRSA", "Estoques/vendas, indústria", "Manufacturers' inventories-to-sales", "ratio", "M"),
          F("RETAILIMSA", "Estoques do varejo", "Retailers' inventories", "mn", "M"),
          F("RETAILIRSA", "Estoques/vendas, varejo", "Retailers' inventories-to-sales", "ratio", "M"),
          F("WHLSLRIMSA", "Estoques do atacado", "Merchant wholesalers' inventories", "mn", "M"),
          F("WHLSLRIRSA", "Estoques/vendas, atacado", "Wholesalers' inventories-to-sales", "ratio", "M"),
          F("AISRSA", "Estoques/vendas de automóveis", "Auto inventory-to-sales ratio", "ratio", "M"),
          F("CMRMTSPL", "Vendas reais da indústria e comércio", "Real manufacturing & trade sales", "mn17", "M")),
        G("services", "Setor de serviços", "Services Sector",
          F("PCES", "Consumo de serviços", "Personal consumption: services", "bn", "M"),
          F("PCESC96", "Consumo real de serviços", "Real personal consumption: services", "bn17", "M"),
          F("SRVPRD", "Emprego em serviços", "Service-providing employment", "thp", "M"),
          F("CES0800000001", "Emprego em serviços privados", "Private service-providing employment", "thp", "M"),
          F("USLAH", "Emprego em lazer e hospitalidade", "Leisure & hospitality employment", "thp", "M"),
          F("CUSR0000SASLE", "CPI serviços exceto energia", "CPI services less energy", "idx8284", "M"),
          F("TSSOSBACTSAMFRBDAL", "Atividade de serviços do Texas, Fed de Dallas", "Texas service sector activity, Dallas Fed", "diff", "M")),
        G("whole", "Atividade da economia", "Whole Economy Activity",
          F("CFNAI", "Índice de atividade nacional, Fed de Chicago", "Chicago Fed National Activity Index", "idx_z", "M", False),
          F("CFNAIMA3", "CFNAI, média de 3 meses", "CFNAI, 3-month average", "idx_z", "M", False),
          F("WEI", "Índice econômico semanal (Lewis-Mertens-Stock)", "Weekly Economic Index (Lewis-Mertens-Stock)", "idx_gdp", "W", False),
          F("USPHCI", "Índice coincidente, Fed de Filadélfia", "Coincident index, Philadelphia Fed", "idx07", "M"),
          F("BBKMGDP", "PIB mensal BBK, Fed de Chicago (modelo)", "BBK monthly real GDP, Chicago Fed (model)", "saar", "M"),
          F("GDPNOW", "GDPNow, Fed de Atlanta (modelo)", "GDPNow, Atlanta Fed (model nowcast)", "saar", "Q"),
          F("STLENI", "Nowcast do PIB, Fed de St. Louis (modelo)", "Real GDP nowcast, St. Louis Fed (model)", "saar", "Q"),
          F("RECPROUSM156N", "Probabilidade de recessão suavizada (modelo)", "Smoothed recession probability (model)", "pct", "M", False),
          F("JHGDPBRINDX", "Indicador de recessão baseado no PIB", "GDP-based recession indicator", "pp", "Q", False),
          F("SAHMREALTIME", "Regra de Sahm (tempo real)", "Sahm rule recession indicator (real time)", "pp", "M"),
          F("USREC", "Recessão NBER (1 = sim)", "NBER recession indicator (1 = recession)", "binary", "M", False)),
        G("surveys", "Pesquisas e indicadores cíclicos", "Surveys/Cyclical Indicators",
          G("sentiment", "Indicadores de sentimento econômico", "Economic Sentiment Indicators",
            O("CLI", CLI_KEY.replace("{M}", "CCICP"), "Confiança do consumidor composta, OCDE", "OECD composite consumer confidence", "idx"),
            O("CLI", CLI_KEY.replace("{M}", "BCICP"), "Confiança empresarial composta, OCDE", "OECD composite business confidence", "idx"),
            F("USEPUINDXM", "Incerteza de política econômica (mensal)", "Economic policy uncertainty (monthly)", "idx", "M", False),
            F("USEPUINDXD", "Incerteza de política econômica (diária)", "Economic policy uncertainty (daily)", "idx", "D", False)),
          G("business", "Condições de negócios", "Business Conditions",
            F("GACDFSA066MSFRBPHI", "Fed de Filadélfia: atividade geral atual", "Philadelphia Fed: current general activity", "diff", "M"),
            F("NOCDFSA066MSFRBPHI", "Fed de Filadélfia: novas encomendas", "Philadelphia Fed: new orders", "diff", "M"),
            F("GAFDFSA066MSFRBPHI", "Fed de Filadélfia: atividade futura", "Philadelphia Fed: future general activity", "diff", "M"),
            F("PPCDFSA066MSFRBPHI", "Fed de Filadélfia: preços pagos", "Philadelphia Fed: prices paid", "diff", "M"),
            F("GACDISA066MSFRBNY", "Fed de Nova York (Empire State): condições gerais", "New York Fed (Empire State): general conditions", "diff", "M"),
            F("GACDINA066MNFRBNY", "Empire State: condições gerais, sem ajuste", "Empire State: general conditions (NSA)", "diff", "M", False),
            F("BACTSAMFRBDAL", "Fed de Dallas: atividade industrial do Texas", "Dallas Fed: Texas manufacturing activity", "diff", "M"),
            F("TSSOSBACTSAMFRBDAL", "Fed de Dallas: atividade de serviços do Texas", "Dallas Fed: Texas service sector activity", "diff", "M"),
            F("CFSBCACTIVITY", "Fed de Chicago: índice de atividade (pesquisa)", "Chicago Fed survey: activity index", "diff", "M", False)),
          G("consumer", "Confiança do consumidor", "Consumer Confidence",
            *umich_children(),
            G("other", "Outras fontes", "Other Sources",
              F("UMCSENT", "Sentimento do consumidor (UMich, cópia FRED, defasada 1 mês)", "Consumer sentiment (UMich, FRED copy, 1-month delay)", "ics", "M", False),
              F("MICH", "Expectativa de inflação 1 ano (UMich, cópia FRED)", "1-year inflation expectation (UMich, FRED copy)", "pct", "M", False),
              O("CLI", CLI_KEY.replace("{M}", "CCICP"), "Confiança do consumidor composta, OCDE", "OECD composite consumer confidence", "idx")),
            default_source=U_,
            note=("The Conference Board: índice pago, não incluído", "The Conference Board index is paid: not included")),
          G("housing_survey", "Pesquisa do mercado imobiliário", "Housing Market Survey",
            U("hom"), U("shom"), U("homval"), U("hompx1"), U("hompx5"),
            note=("Índice NAHB/Wells Fargo só como .xls binário: não incluído", "NAHB/Wells Fargo index only as a binary .xls: not included")),
          G("financial", "Condições financeiras", "Financial Conditions",
            F("NFCI", "Condições financeiras nacionais, Fed de Chicago", "Chicago Fed National Financial Conditions", "idx_z", "W", False),
            F("ANFCI", "NFCI ajustado", "Adjusted NFCI", "idx_z", "W", False),
            F("NFCICREDIT", "NFCI: crédito", "NFCI: credit subindex", "idx_z", "W", False),
            F("NFCIRISK", "NFCI: risco", "NFCI: risk subindex", "idx_z", "W", False),
            F("NFCILEVERAGE", "NFCI: alavancagem", "NFCI: leverage subindex", "idx_z", "W", False),
            F("STLFSI4", "Estresse financeiro, Fed de St. Louis", "St. Louis Fed financial stress", "idx_z", "W", False),
            F("KCFSI", "Estresse financeiro, Fed de Kansas City", "Kansas City Fed financial stress", "idx_z", "M", False)),
          G("leading", "Indicadores antecedentes", "Leading Indicators",
            F("USALOLITOAASTSAM", "Indicador antecedente composto OCDE (cópia FRED)", "OECD composite leading indicator (FRED copy)", "idx", "M"),
            F("BBKMLEIX", "Índice antecedente BBK, Fed de Chicago", "BBK leading index, Chicago Fed", "sd", "M"),
            F("T10Y3M", "Inclinação Treasury 10 anos - 3 meses", "10y-3m Treasury spread", "pct", "D", False),
            F("AWHMAN", "Horas semanais médias, indústria", "Average weekly hours, manufacturing", "hours", "M"),
            F("PERMIT", "Licenças de construção", "Building permits", "thu", "M"),
            F("ICSA", "Pedidos iniciais de seguro-desemprego", "Initial jobless claims", "num", "W"),
            F("NEWORDER", "Encomendas de bens de capital ex-defesa ex-aeronaves", "Core capital goods orders", "mn", "M"),
            F("UMCSENT", "Sentimento do consumidor (UMich, cópia FRED)", "Consumer sentiment (UMich, FRED copy)", "ics", "M", False)),
          G("lagging", "Indicadores defasados", "Lagging Indicators",
            F("UEMPMEAN", "Duração média do desemprego", "Average weeks unemployed", "weeks", "M"),
            F("ISRATIO", "Estoques/vendas, total", "Inventories-to-sales ratio", "ratio", "M"),
            F("CUSR0000SAS", "CPI serviços", "CPI services", "idx8284", "M"),
            F("BUSLOANS", "Empréstimos comerciais e industriais", "Commercial & industrial loans", "bn", "M"),
            F("DPRIME", "Taxa prime", "Bank prime loan rate", "pct", "D", False),
            F("ULCNFB", "Custo unitário do trabalho", "Unit labor costs (nonfarm business)", "idx17", "Q"),
            F("TOTALSL", "Crédito ao consumidor", "Consumer credit outstanding", "mn", "M")),
          G("coincident", "Indicadores coincidentes", "Coincident Indicators",
            F("USPHCI", "Índice coincidente, Fed de Filadélfia", "Coincident index, Philadelphia Fed", "idx07", "M"),
            F("PAYEMS", "Emprego não agrícola (payroll)", "Nonfarm payrolls", "thp", "M"),
            F("W875RX1", "Renda pessoal real exceto transferências", "Real personal income ex transfers", "bn17", "M"),
            F("INDPRO", "Produção industrial", "Industrial production", "idx22", "M"),
            F("CMRMTSPL", "Vendas reais da indústria e comércio", "Real manufacturing & trade sales", "mn17", "M")),
          G("fedsurveys", "Pesquisas do Federal Reserve", "Federal Reserve Surveys",
            F("GACDFSA066MSFRBPHI", "Fed de Filadélfia: atividade geral atual", "Philadelphia Fed: current general activity", "diff", "M"),
            F("GACDISA066MSFRBNY", "Fed de Nova York (Empire State): condições gerais", "New York Fed (Empire State): general conditions", "diff", "M"),
            F("BACTSAMFRBDAL", "Fed de Dallas: atividade industrial do Texas", "Dallas Fed: Texas manufacturing activity", "diff", "M"),
            F("TSSOSBACTSAMFRBDAL", "Fed de Dallas: atividade de serviços do Texas", "Dallas Fed: Texas service sector activity", "diff", "M"),
            F("CFSBCACTIVITY", "Fed de Chicago: índice de atividade (pesquisa)", "Chicago Fed survey: activity index", "diff", "M", False),
            F("FRBKCLMCILA", "Fed de Kansas City: mercado de trabalho (nível)", "Kansas City Fed labor market conditions: level", "idx_z", "M"),
            F("FRBKCLMCIM", "Fed de Kansas City: mercado de trabalho (momento)", "Kansas City Fed labor market conditions: momentum", "idx_z", "M"),
            note=("Richmond e Kansas City (indústria) publicam só planilhas: não incluídos",
                  "Richmond and Kansas City manufacturing surveys publish spreadsheets only: not included")),
          G("sloos", "Pesquisa com diretores de crédito (SLOOS)", "Senior Loan Officer Opinion Survey",
            F("DRTSCILM", "Bancos apertando padrões: C&I grandes e médias empresas", "Net % tightening standards: C&I loans, large & middle firms", "pct", "Q", False),
            F("DRTSCIS", "Bancos apertando padrões: C&I pequenas empresas", "Net % tightening standards: C&I loans, small firms", "pct", "Q", False),
            F("DRSDCILM", "Demanda mais forte: C&I grandes e médias empresas", "Net % reporting stronger C&I demand, large & middle firms", "pct", "Q", False),
            F("DRSDCIS", "Demanda mais forte: C&I pequenas empresas", "Net % reporting stronger C&I demand, small firms", "pct", "Q", False),
            F("DRTSCLCC", "Bancos apertando padrões: cartão de crédito", "Net % tightening standards: credit cards", "pct", "Q", False),
            F("STDSAUTO", "Bancos apertando padrões: financiamento de veículos", "Net % tightening standards: auto loans", "pct", "Q", False),
            F("DEMAUTO", "Demanda mais forte: financiamento de veículos", "Net % reporting stronger auto loan demand", "pct", "Q", False),
            F("SUBLPDHMSENQ", "Bancos apertando padrões: hipotecas elegíveis a GSE", "Net % tightening standards: GSE-eligible mortgages", "pct", "Q", False)),
          G("icsc", "Vendas de redes de lojas (ICSC)", "ICSC Chain Store Sales",
            unavailable=("Sem fonte gratuita", "No free source")),
          G("redbook", "Vendas no varejo Johnson Redbook", "Johnson Redbook Retail Sales",
            unavailable=("Sem fonte gratuita (dado pago)", "No free source (paid data)")),
          G("government", "Condições de governo", "Government Conditions",
            U("govt"),
            F("USEPUINDXM", "Incerteza de política econômica (mensal)", "Economic policy uncertainty (monthly)", "idx", "M", False))),
        G("housing", "Habitação e imóveis", "Housing and Real Estate",
          F("HOUST", "Início de construções residenciais", "Housing starts", "thu", "M"),
          F("HOUST1F", "Início de construções unifamiliares", "Single-family housing starts", "thu", "M"),
          F("PERMIT", "Licenças de construção", "Building permits", "thu", "M"),
          F("COMPUTSA", "Construções concluídas", "Housing completions", "thu", "M"),
          F("UNDCONTSA", "Unidades em construção", "Units under construction", "thu", "M"),
          F("HSN1F", "Vendas de casas novas", "New home sales", "thu", "M"),
          F("MSACSR", "Oferta de casas novas", "New homes, months' supply", "months", "M"),
          F("MSPUS", "Preço mediano de casas novas vendidas", "Median sales price of new houses", "usd", "Q", False),
          F("EXHOSLUSM495S", "Vendas de casas usadas", "Existing home sales", "units", "M"),
          F("CSUSHPINSA", "Índice de preços de imóveis Case-Shiller (nacional)", "Case-Shiller national home price index", "idxjan00", "M", False),
          F("USSTHPI", "Índice de preços de imóveis FHFA", "FHFA all-transactions house price index", "idx80", "Q", False),
          F("MORTGAGE30US", "Taxa hipotecária fixa 30 anos", "30-year fixed mortgage rate", "pct", "W", False),
          F("TTLCONS", "Gastos com construção", "Total construction spending", "mn", "M"),
          F("PRRESCONS", "Gastos com construção residencial privada", "Private residential construction spending", "mn", "M"),
          F("RRVRUSQ156N", "Taxa de vacância de aluguéis", "Rental vacancy rate", "pct", "Q", False),
          F("RHORUSQ156N", "Taxa de propriedade da moradia", "Homeownership rate", "pct", "Q", False)),
        G("household", "Setor pessoal / famílias", "Personal/Household Sector",
          F("PI", "Renda pessoal", "Personal income", "bn", "M"),
          F("DSPIC96", "Renda disponível real", "Real disposable personal income", "bn17", "M"),
          F("W875RX1", "Renda pessoal real exceto transferências", "Real personal income ex transfers", "bn17", "M"),
          F("PCE", "Consumo pessoal", "Personal consumption expenditures", "bn", "M"),
          F("PCEC96", "Consumo pessoal real", "Real personal consumption expenditures", "bn17", "M"),
          F("PSAVERT", "Taxa de poupança pessoal", "Personal saving rate", "pct", "M"),
          F("TOTALSL", "Crédito ao consumidor", "Consumer credit outstanding", "mn", "M"),
          F("REVOLSL", "Crédito rotativo ao consumidor", "Revolving consumer credit", "mn", "M"),
          F("TDSP", "Serviço da dívida, % da renda disponível", "Debt service, % of disposable income", "pct", "Q"),
          F("HDTGPDUSQ163N", "Dívida das famílias / PIB", "Household debt to GDP", "ratio", "Q", False),
          F("TNWBSHNO", "Patrimônio líquido das famílias", "Household net worth", "mn", "Q", False),
          F("CMDEBT", "Dívida das famílias (títulos e empréstimos)", "Household debt (securities & loans)", "mn", "Q"),
          F("DRCCLACBS", "Inadimplência em cartões de crédito", "Credit card delinquency rate", "pct", "Q")),
        G("trade", "Comércio exterior e balanço de pagamentos", "Intl Trade & BoP",
          F("BOPGSTB", "Balança de bens e serviços", "Trade balance: goods & services", "mn", "M", chg="pp"),
          F("BOPGTB", "Balança de bens", "Trade balance: goods", "mn", "M", chg="pp"),
          F("BOPTEXP", "Exportações de bens e serviços", "Exports of goods & services", "mn", "M"),
          F("BOPTIMP", "Importações de bens e serviços", "Imports of goods & services", "mn", "M"),
          F("IEABC", "Saldo em conta corrente", "Current account balance", "mn", "Q", chg="pp"),
          F("EXPCH", "Exportações para a China", "Exports to China", "mn", "M", False),
          F("IMPCH", "Importações da China", "Imports from China", "mn", "M", False),
          F("IR", "Preços de importação", "Import price index", "idx00", "M", False),
          F("IQ", "Preços de exportação", "Export price index", "idx00", "M", False),
          F("DTWEXBGS", "Índice amplo do dólar (nominal)", "Nominal broad dollar index", "idx06", "D", False)),
        G("govfin", "Finanças públicas e dívida", "Government Finance & Debt",
          F("MTSDS133FMS", "Resultado federal mensal", "Federal surplus/deficit (monthly)", "mn", "M", False, chg="pp"),
          F("FYFSD", "Resultado federal (ano fiscal)", "Federal surplus/deficit (fiscal year)", "mn", "A", False, chg="pp"),
          F("FYFSGDA188S", "Resultado federal, % do PIB", "Federal surplus/deficit, % of GDP", "pctgdp", "A", False),
          F("FGRECPT", "Receitas correntes federais", "Federal current receipts", "bn", "Q"),
          F("FGEXPND", "Despesas correntes federais", "Federal current expenditures", "bn", "Q"),
          F("A091RC1Q027SBEA", "Despesa federal com juros", "Federal interest payments", "bn", "Q"),
          F("GFDEBTN", "Dívida pública federal total", "Total public debt", "mn", "Q", False),
          F("FYGFDPUN", "Dívida em poder do público", "Federal debt held by the public", "mn", "Q", False),
          F("GFDEGDQ188S", "Dívida pública federal, % do PIB", "Total public debt, % of GDP", "pctgdp", "Q"),
          F("FDHBFIN", "Dívida federal em poder de estrangeiros", "Federal debt held by foreign investors", "bn", "Q", False),
          F("WTREGEN", "Conta do Tesouro no Fed (TGA)", "Treasury General Account", "mn", "W", False)),
        G("monetary", "Setor monetário", "Monetary Sector",
          F("DFEDTARU", "Meta de fed funds: teto", "Fed funds target range: upper", "pct", "D", False),
          F("DFEDTARL", "Meta de fed funds: piso", "Fed funds target range: lower", "pct", "D", False),
          F("FEDFUNDS", "Fed funds efetiva (mensal)", "Effective fed funds rate (monthly)", "pct", "M", False),
          F("DFF", "Fed funds efetiva (diária)", "Effective fed funds rate (daily)", "pct", "D", False),
          F("IORB", "Juros sobre reservas", "Interest on reserve balances", "pct", "D", False),
          F("SOFR", "SOFR", "SOFR", "pct", "D", False),
          F("RRPONTSYD", "Reverse repo overnight do Fed", "Fed overnight reverse repo", "bn", "D", False),
          F("WALCL", "Ativos totais do Fed", "Fed total assets", "mn", "W", False),
          F("WRESBAL", "Reservas bancárias no Fed", "Reserve balances at the Fed", "mn", "W", False),
          F("BOGMBASE", "Base monetária", "Monetary base", "bn", "M", False),
          F("M1SL", "M1", "M1 money stock", "bn", "M"),
          F("M2SL", "M2", "M2 money stock", "bn", "M"),
          F("M2V", "Velocidade do M2", "M2 velocity", "ratio", "Q"),
          F("TOTBKCR", "Crédito bancário total", "Bank credit, all commercial banks", "bn", "W"),
          F("BUSLOANS", "Empréstimos comerciais e industriais", "Commercial & industrial loans", "bn", "M")),
        G("financial", "Indicadores financeiros", "Financial Indicators",
          F("DGS3MO", "Treasury 3 meses", "3-month Treasury yield", "pct", "D", False),
          F("DGS2", "Treasury 2 anos", "2-year Treasury yield", "pct", "D", False),
          F("DGS10", "Treasury 10 anos", "10-year Treasury yield", "pct", "D", False),
          F("DGS30", "Treasury 30 anos", "30-year Treasury yield", "pct", "D", False),
          F("T10Y2Y", "Inclinação 10 anos - 2 anos", "10y-2y Treasury spread", "pct", "D", False),
          F("T10Y3M", "Inclinação 10 anos - 3 meses", "10y-3m Treasury spread", "pct", "D", False),
          F("BAMLC0A0CM", "Spread corporativo grau de investimento (ICE BofA)", "Investment-grade corporate OAS (ICE BofA)", "pct", "D", False),
          F("BAMLH0A0HYM2", "Spread high yield (ICE BofA)", "High-yield OAS (ICE BofA)", "pct", "D", False),
          F("DAAA", "Yield de bonds corporativos Aaa (Moody's)", "Moody's Aaa corporate yield", "pct", "D", False),
          F("DBAA", "Yield de bonds corporativos Baa (Moody's)", "Moody's Baa corporate yield", "pct", "D", False),
          F("SP500", "S&P 500", "S&P 500", "idx", "D", False),
          F("NASDAQCOM", "Nasdaq Composite", "Nasdaq Composite", "idx71", "D", False),
          F("VIXCLS", "VIX", "VIX", "idx", "D", False),
          F("DTWEXBGS", "Índice amplo do dólar (nominal)", "Nominal broad dollar index", "idx06", "D", False),
          F("DEXUSEU", "Dólares por euro", "US dollars per euro", "usdeur", "D", False),
          F("DCOILWTICO", "Petróleo WTI", "WTI crude oil", "usdbbl", "D", False)),
        G("demographics", "Demografia", "Demographics",
          F("POPTHM", "População", "Population", "th", "M", False),
          F("B230RC0Q173SBEA", "População (contas nacionais, trimestral)", "Population (national accounts, quarterly)", "th", "Q", False),
          F("CNP16OV", "População civil de 16 anos ou mais", "Civilian noninstitutional population 16+", "thp", "M", False),
          F("CLF16OV", "Força de trabalho civil", "Civilian labor force", "thp", "M"),
          F("LFWA64TTUSM647S", "População em idade ativa (15-64)", "Working-age population (15-64)", "persons", "M"),
          F("POPTOTUSA647NWDB", "População total (Banco Mundial)", "Total population (World Bank)", "persons", "A", False),
          F("SPPOPGROWUSA", "Crescimento populacional", "Population growth", "pct", "A", False),
          F("SPPOP65UPTOZSUSA", "População com 65 anos ou mais (% do total)", "Population ages 65+ (% of total)", "pct", "A", False),
          F("SPDYNLE00INUSA", "Expectativa de vida ao nascer", "Life expectancy at birth", "years", "A", False),
          F("SPDYNCBRTINUSA", "Taxa bruta de natalidade", "Crude birth rate", "per1000", "A", False)),
        G("weo", "Perspectivas do FMI (anual, com projeções)", "IMF World Economic Outlook (annual, with projections)", *weo_children()),
    ]


# ------------------------------------------------------------------ Brazil

def br_tree() -> list[dict]:
    return [
        G("key", "Indicadores-chave", "Key Indicators",
          S(24364, "IBC-Br dessazonalizado", "IBC-Br economic activity index (SA)", "idx", "M", True),
          S(22109, "PIB, índice encadeado dessazonalizado", "GDP, chained volume index (SA)", "idx", "Q", True),
          S(433, "IPCA mensal", "IPCA inflation, m/m", "pct_m", "M"),
          S(13522, "IPCA em 12 meses", "IPCA inflation, 12 months", "pct_12m", "M"),
          S(24369, "Taxa de desocupação (PNAD Contínua)", "Unemployment rate (PNAD Contínua)", "pct", "M"),
          S(432, "Selic meta", "Selic target rate", "pct_a", "D"),
          S(1, "Dólar PTAX venda", "USD/BRL PTAX (ask)", "brl_usd", "D"),
          S(4513, "Dívida líquida do setor público", "Public sector net debt", "pctgdp", "M")),
        G("gdp", "Contas nacionais (PIB)", "National Accounts (GDP)",
          S(22099, "PIB, índice encadeado", "GDP, chained volume index", "idx", "Q"),
          S(22109, "PIB, índice encadeado dessazonalizado", "GDP, chained volume index (SA)", "idx", "Q", True),
          S(22110, "Consumo das famílias (dessaz.)", "Household consumption (SA)", "idx", "Q", True),
          S(22111, "Consumo do governo (dessaz.)", "Government consumption (SA)", "idx", "Q", True),
          S(22113, "Formação bruta de capital fixo (dessaz.)", "Gross fixed capital formation (SA)", "idx", "Q", True),
          S(22114, "Exportações (dessaz.)", "Exports (SA)", "idx", "Q", True),
          S(22115, "Importações (dessaz.)", "Imports (SA)", "idx", "Q", True),
          S(22105, "Agropecuária (dessaz.)", "Agriculture (SA)", "idx", "Q", True),
          S(22106, "Indústria (dessaz.)", "Industry (SA)", "idx", "Q", True),
          S(22107, "Serviços (dessaz.)", "Services (SA)", "idx", "Q", True),
          S(4380, "PIB mensal, valores correntes", "Monthly GDP, current prices", "brl_mn", "M"),
          S(4382, "PIB acumulado em 12 meses, valores correntes", "GDP, 12-month sum, current prices", "brl_mn", "M"),
          S(7326, "PIB, variação real anual", "Real GDP growth, annual", "pct", "A"),
          S(24363, "IBC-Br", "IBC-Br economic activity index", "idx", "M"),
          S(24364, "IBC-Br dessazonalizado", "IBC-Br economic activity index (SA)", "idx", "M", True)),
        G("prices", "Preços", "Prices",
          G("consumer", "Ao consumidor (IPCA, INPC)", "Consumer (IPCA, INPC)",
            S(433, "IPCA mensal", "IPCA, m/m", "pct_m", "M"),
            S(13522, "IPCA em 12 meses", "IPCA, 12 months", "pct_12m", "M"),
            S(7478, "IPCA-15", "IPCA-15, m/m", "pct_m", "M"),
            S(188, "INPC mensal", "INPC, m/m", "pct_m", "M"),
            S(11428, "IPCA preços livres", "IPCA market prices", "pct_m", "M"),
            S(4449, "IPCA preços monitorados", "IPCA regulated prices", "pct_m", "M"),
            S(10844, "IPCA serviços", "IPCA services", "pct_m", "M"),
            S(4447, "IPCA comercializáveis", "IPCA tradables", "pct_m", "M"),
            S(4448, "IPCA não comercializáveis", "IPCA non-tradables", "pct_m", "M"),
            S(10841, "IPCA bens não duráveis", "IPCA non-durable goods", "pct_m", "M"),
            S(10842, "IPCA bens semiduráveis", "IPCA semi-durable goods", "pct_m", "M"),
            S(10843, "IPCA bens duráveis", "IPCA durable goods", "pct_m", "M"),
            S(1635, "IPCA alimentação e bebidas", "IPCA food & beverages", "pct_m", "M")),
          G("core", "Núcleos do IPCA", "IPCA Core Measures",
            S(4466, "Núcleo médias aparadas com suavização (MS)", "Core, trimmed mean smoothed (MS)", "pct_m", "M"),
            S(11426, "Núcleo médias aparadas sem suavização (MA)", "Core, trimmed mean (MA)", "pct_m", "M"),
            S(11427, "Núcleo por exclusão (EX0)", "Core, exclusion (EX0)", "pct_m", "M"),
            S(16121, "Núcleo por exclusão (EX2)", "Core, exclusion (EX2)", "pct_m", "M"),
            S(16122, "Núcleo de dupla ponderação (DP)", "Core, double weighting (DP)", "pct_m", "M")),
          G("general", "Índices gerais e ao produtor", "General & Producer Prices",
            S(189, "IGP-M", "IGP-M, m/m", "pct_m", "M"),
            S(190, "IGP-DI", "IGP-DI, m/m", "pct_m", "M"),
            S(7447, "IGP-10", "IGP-10, m/m", "pct_m", "M"),
            S(225, "IPA-DI (produtor)", "IPA-DI producer prices, m/m", "pct_m", "M"),
            S(7450, "IPA-M (produtor)", "IPA-M producer prices, m/m", "pct_m", "M"),
            S(191, "IPC-DI (FGV)", "IPC-DI consumer prices (FGV), m/m", "pct_m", "M"),
            S(192, "INCC-DI (construção)", "INCC-DI construction costs, m/m", "pct_m", "M"),
            S(193, "IPC-Fipe", "IPC-Fipe consumer prices, m/m", "pct_m", "M"))),
        G("labor", "Mercado de trabalho", "Labor Market",
          S(24369, "Taxa de desocupação (PNAD Contínua)", "Unemployment rate (PNAD Contínua)", "pct", "M"),
          S(24379, "Pessoas ocupadas", "Employed persons", "thp", "M"),
          S(24380, "Pessoas desocupadas", "Unemployed persons", "thp", "M"),
          S(24381, "Rendimento médio real efetivo", "Average real effective earnings", "brl", "M",
            note=["O SGS data esta série um mês antes do Ipeadata", "SGS dates this series one month earlier than Ipeadata"]),
          I("CAGED12_SALDON12", "Saldo de empregos formais (Novo Caged)", "Net formal jobs (Novo Caged)", "num", chg="pp"),
          I("CAGED12_SALDONAJU12", "Saldo de empregos formais, com ajuste (Novo Caged)", "Net formal jobs, adjusted (Novo Caged)", "num", chg="pp"),
          I("CAGED12_ADMISN12", "Admissões (Novo Caged)", "Hires (Novo Caged)", "num")),
        G("retail", "Varejo e atacado", "Retail & Wholesale Sector",
          S(1455, "PMC: volume de vendas do varejo", "Retail sales volume (PMC)", "idx", "M"),
          S(28473, "PMC: volume do varejo (dessaz.)", "Retail sales volume (PMC, SA)", "idx", "M", True),
          S(28485, "PMC: volume do varejo ampliado (dessaz.)", "Broad retail sales volume (PMC, SA)", "idx", "M", True),
          I("PMC12_IVVRNAMP12", "PMC: vendas reais do varejo ampliado", "Broad retail real sales (PMC)", "idx"),
          S(7384, "Vendas de automóveis pelas concessionárias (Fenabrave)", "Car sales by dealers (Fenabrave)", "units", "M"),
          S(1378, "Vendas de autoveículos, total (Anfavea)", "Vehicle sales, total (Anfavea)", "units", "M")),
        G("industrial", "Setor industrial", "Industrial Sector",
          S(21859, "Produção industrial, indústria geral (PIM)", "Industrial production, total (PIM)", "idx", "M"),
          S(21861, "Produção industrial, extrativa", "Industrial production, mining", "idx", "M"),
          S(21862, "Produção industrial, transformação", "Industrial production, manufacturing", "idx", "M"),
          I("PIMPFN12_QIIGSNNAS12", "Produção industrial, indústria geral (dessaz.)", "Industrial production, total (SA)", "idx", sa=True),
          S(1373, "Produção de veículos (Anfavea)", "Vehicle production (Anfavea)", "units", "M"),
          S(24352, "Utilização da capacidade (FGV)", "Capacity utilization (FGV)", "pct", "M", True),
          I("CNI12_NUCAPD12", "Utilização da capacidade (CNI, dessaz.)", "Capacity utilization (CNI, SA)", "pct", sa=True),
          I("CNI12_VENRED12", "Faturamento real da indústria (CNI, dessaz.)", "Industrial real sales (CNI, SA)", "idx", sa=True),
          I("CNI12_HTRABD12", "Horas trabalhadas na indústria (CNI, dessaz.)", "Industrial hours worked (CNI, SA)", "idx", sa=True)),
        G("services", "Setor de serviços", "Services Sector",
          S(21637, "PMS: receita nominal de serviços", "Services nominal revenue (PMS)", "idx", "M"),
          I("PMS12_RRSSA12", "PMS: receita real de serviços (dessaz.)", "Services real revenue (PMS, SA)", "idx", sa=True)),
        G("surveys", "Pesquisas e indicadores cíclicos", "Surveys/Cyclical Indicators",
          G("consumer", "Confiança do consumidor", "Consumer Confidence",
            S(4393, "Confiança do consumidor (Fecomercio-SP)", "Consumer confidence (Fecomercio-SP)", "idx", "M"),
            S(4394, "Condições econômicas atuais (Fecomercio-SP)", "Current economic conditions (Fecomercio-SP)", "idx", "M"),
            S(4395, "Expectativas do consumidor (Fecomercio-SP)", "Consumer expectations (Fecomercio-SP)", "idx", "M"),
            I("CNC12_ICF12", "Intenção de consumo das famílias (CNC)", "Family consumption intention (CNC)", "idx"),
            I("CNC12_ICFAB12", "Intenção de consumo, renda até 10 salários mínimos (CNC)", "Consumption intention, income up to 10 minimum wages (CNC)", "idx"),
            I("CNC12_ICFAC12", "Intenção de consumo, renda acima de 10 salários mínimos (CNC)", "Consumption intention, income above 10 minimum wages (CNC)", "idx"),
            note=("Índices de confiança da FGV IBRE (consumidor, indústria, serviços, comércio, IIE-Br) são pagos: não incluídos",
                  "FGV IBRE confidence indices (consumer, industry, services, commerce, IIE-Br) are paid: not included")),
          G("business", "Confiança empresarial", "Business Confidence",
            I("CNI12_ICEIGER12", "Confiança do empresário industrial (ICEI, CNI)", "Industrial business confidence (ICEI, CNI)", "idx"),
            I("CNI12_ICEICA12", "ICEI: condições atuais", "ICEI: current conditions", "idx"),
            I("CNI12_ICEIEXP12", "ICEI: expectativas", "ICEI: expectations", "idx"),
            I("CNC12_ICEC12", "Confiança do empresário do comércio (ICEC, CNC)", "Retail business confidence (ICEC, CNC)", "idx"),
            I("FGV12_ICSTCA12", "Confiança da construção (FGV, dessaz.)", "Construction confidence (FGV, SA)", "idx", sa=True),
            I("FGV12_IECSTCA12", "Construção: expectativas (FGV, dessaz.)", "Construction: expectations (FGV, SA)", "idx", sa=True),
            I("FGV12_ISACSTCA12", "Construção: situação atual (FGV, dessaz.)", "Construction: current situation (FGV, SA)", "idx", sa=True)),
          G("debt", "Endividamento das famílias (CNC)", "Household Debt Survey (CNC)",
            I("CNC12_PEICT12", "Famílias endividadas", "Families in debt", "share"),
            I("CNC12_PEICA12", "Famílias com contas em atraso", "Families with overdue bills", "share"),
            I("CNC12_PEICSC12", "Famílias sem condição de pagar contas em atraso", "Families unable to pay overdue bills", "share")),
          G("leading", "Indicadores antecedentes (OCDE)", "Leading Indicators (OECD)",
            O("CLI", CLI_KEY.replace("{M}", "LI"), "Indicador antecedente composto, OCDE", "OECD composite leading indicator", "idx"),
            O("CLI", CLI_KEY.replace("{M}", "CCICP"), "Confiança do consumidor composta, OCDE", "OECD composite consumer confidence", "idx"),
            O("CLI", CLI_KEY.replace("{M}", "BCICP"), "Confiança empresarial composta, OCDE", "OECD composite business confidence", "idx"))),
        G("housing", "Habitação e imóveis", "Housing and Real Estate",
          S(21340, "Índice de valores de garantia de imóveis residenciais (IVG-R)", "Residential collateral value index (IVG-R)", "idx", "M"),
          S(192, "INCC-DI (custo da construção)", "INCC-DI construction costs, m/m", "pct_m", "M"),
          I("FGV12_NUCI12", "Construção: utilização da capacidade (FGV)", "Construction: capacity utilization (FGV)", "pct")),
        G("household", "Setor pessoal / famílias", "Personal/Household Sector",
          S(29037, "Endividamento das famílias (% da renda)", "Household debt (% of income)", "pct_inc", "M"),
          S(29038, "Endividamento das famílias ex-imobiliário", "Household debt ex mortgages (% of income)", "pct_inc", "M"),
          S(29034, "Comprometimento de renda das famílias", "Household debt service (% of income)", "pct_inc", "M"),
          S(29035, "Comprometimento de renda ex-imobiliário", "Household debt service ex mortgages (% of income)", "pct_inc", "M"),
          S(21112, "Inadimplência das pessoas físicas (recursos livres)", "Household default rate (non-earmarked credit)", "pct", "M")),
        G("trade", "Comércio exterior e balanço de pagamentos", "Intl Trade & BoP",
          S(22707, "Balança comercial (BP), saldo mensal", "Trade balance (BoP), monthly", "mn", "M", chg="pp"),
          S(22708, "Exportações de bens (BP)", "Goods exports (BoP)", "mn", "M"),
          S(22709, "Importações de bens (BP)", "Goods imports (BoP)", "mn", "M"),
          S(22701, "Transações correntes, saldo mensal", "Current account, monthly", "mn", "M", chg="pp"),
          S(23079, "Transações correntes em 12 meses", "Current account, 12 months", "pctgdp", "M"),
          S(22885, "Investimento direto no país", "Direct investment in Brazil", "mn", "M", chg="pp"),
          S(3546, "Reservas internacionais (liquidez, mensal)", "International reserves (monthly)", "mn", "M"),
          S(13621, "Reservas internacionais (diário)", "International reserves (daily)", "mn", "D")),
        G("govfin", "Finanças públicas e dívida", "Government Finance & Debt",
          S(4513, "Dívida líquida do setor público", "Public sector net debt", "pctgdp", "M"),
          S(13762, "Dívida bruta do governo geral", "General government gross debt", "pctgdp", "M"),
          S(5793, "NFSP primário em 12 meses (+ = déficit)", "Primary borrowing requirement, 12m (+ = deficit)", "pctgdp", "M"),
          S(5727, "NFSP nominal em 12 meses (+ = déficit)", "Nominal borrowing requirement, 12m (+ = deficit)", "pctgdp", "M"),
          S(4649, "NFSP primário, setor público consolidado, mensal (+ = déficit)", "Primary borrowing requirement, consolidated public sector, monthly (+ = deficit)", "brl_mn", "M", chg="pp")),
        G("monetary", "Setor monetário", "Monetary Sector",
          S(432, "Selic meta", "Selic target rate", "pct_a", "D"),
          S(4189, "Selic efetiva no mês (anualizada)", "Effective Selic, monthly (annualised)", "pct_a", "M"),
          S(4390, "Selic acumulada no mês", "Selic accumulated in the month", "pct_m", "M"),
          S(4389, "CDI anualizado (252)", "CDI rate, annualised (252)", "pct_a", "D"),
          S(1788, "Base monetária", "Monetary base", "brl_th", "M"),
          S(27791, "M1", "M1 money supply", "brl_th", "M"),
          S(27810, "M2", "M2 money supply", "brl_th", "M"),
          S(27813, "M3", "M3 money supply", "brl_th", "M"),
          S(27815, "M4", "M4 money supply", "brl_th", "M"),
          S(20539, "Saldo de crédito total", "Total credit outstanding", "brl_mn", "M"),
          S(20540, "Saldo de crédito, pessoas jurídicas", "Credit outstanding, firms", "brl_mn", "M"),
          S(20541, "Saldo de crédito, pessoas físicas", "Credit outstanding, households", "brl_mn", "M"),
          S(20714, "Taxa média de juros do crédito", "Average lending rate", "pct_a", "M"),
          S(20783, "Spread médio do crédito", "Average lending spread", "pp", "M"),
          S(21082, "Inadimplência do crédito total", "Total loan default rate", "pct", "M")),
        G("financial", "Indicadores financeiros", "Financial Indicators",
          S(1, "Dólar PTAX venda", "USD/BRL PTAX (ask)", "brl_usd", "D"),
          S(21619, "Euro PTAX venda", "EUR/BRL PTAX (ask)", "brl_eur", "D"),
          I("JPM366_EMBI366", "EMBI+ Risco-Brasil (série encerrada)", "EMBI+ Brazil spread (discontinued)", "bp", "D"),
          note=("Ibovespa não está no SGS: use as funções de mercado", "Ibovespa is not in SGS: use the market functions")),
        G("demographics", "Demografia", "Demographics",
          F("POPTOTBRA647NWDB", "População total (Banco Mundial)", "Total population (World Bank)", "persons", "A", False),
          F("SPPOPGROWBRA", "Crescimento populacional", "Population growth", "pct", "A", False)),
        G("weo", "Perspectivas do FMI (anual, com projeções)", "IMF World Economic Outlook (annual, with projections)", *weo_children()),
    ]


# ------------------------------------------------------------------ any other country

def generic_tree() -> list[dict]:
    """OECD + IMF WEO + World Bank template; {C} is the country code of each source."""
    cpi_yoy = O("CPI", "{C}.M.N.CPI.PA._T.N.GY", "Inflação ao consumidor, a/a", "Consumer price inflation, y/y", "yoy", sa=False)
    core_yoy = O("CPI", "{C}.M.N.CPI.PA._TXCP01_NRG.N.GY", "Inflação ex-alimentos e energia, a/a", "Inflation ex food & energy, y/y", "yoy", sa=False)
    une = O("UNE", "{C}.UNE_LF_M.PT_LF_SUB._Z.Y._T.Y_GE15._Z.M", "Taxa de desemprego (harmonizada)", "Unemployment rate (harmonised)", "pct")
    gdp_q = O("QNA", "Q.Y.{C}.S1.S1.B1GQ._Z._Z._Z.PC.L.G1.T0102", "PIB real, var. % t/t", "Real GDP, % q/q", "qoq", "Q")
    gdp_y = O("QNA", "Q.Y.{C}.S1.S1.B1GQ._Z._Z._Z.PC.L.GY.T0102", "PIB real, var. % a/a", "Real GDP, % y/y", "yoy", "Q")
    cli = O("CLI", CLI_KEY.replace("{M}", "LI"), "Indicador antecedente composto, OCDE", "OECD composite leading indicator", "idx")
    longr = O("FIN", "{C}.M.IRLT.PA._Z._Z._Z._Z.N", "Juro de longo prazo (10 anos)", "Long-term interest rate (10y)", "pct", sa=False)
    w = {k: c for c in weo_children() for k in [c["series"]["weo"]]}
    return [
        G("key", "Indicadores-chave", "Key Indicators", cli, gdp_q, cpi_yoy, core_yoy, une, longr, w["NGDP_RPCH"]),
        G("gdp", "Contas nacionais (PIB)", "National Accounts (GDP)", gdp_q, gdp_y, w["NGDP_RPCH"], w["NGDPD"], w["NGDPDPC"]),
        G("prices", "Preços", "Prices", cpi_yoy, core_yoy,
          O("CPI", "{C}.M.N.CPI.IX._T.N._Z", "Índice de preços ao consumidor", "Consumer price index", "idx", sa=False),
          O("CPI", "{C}.M.N.CPI.IX._TXCP01_NRG.N._Z", "Índice de preços ex-alimentos e energia", "CPI ex food & energy", "idx", sa=False),
          w["PCPIPCH"], w["PCPIEPCH"]),
        G("labor", "Mercado de trabalho", "Labor Market", une, w["LUR"]),
        G("industrial", "Setor industrial", "Industrial Sector",
          O("IND", "{C}.M.PRVM.IX.BTE.Y._Z._Z.N", "Produção industrial (dessaz.)", "Industrial production (SA)", "idx"),
          O("IND", "{C}.M.PRVM.IX.C.Y._Z._Z.N", "Produção da indústria de transformação (dessaz.)", "Manufacturing production (SA)", "idx")),
        G("retail", "Varejo e atacado", "Retail & Wholesale Sector",
          O("IND", "{C}.M.TOVM.IX.G47.Y._Z._Z.N", "Volume de vendas no varejo (dessaz.)", "Retail trade volume (SA)", "idx")),
        G("surveys", "Pesquisas e indicadores cíclicos", "Surveys/Cyclical Indicators", cli,
          O("CLI", CLI_KEY.replace("{M}", "CCICP"), "Confiança do consumidor composta, OCDE", "OECD composite consumer confidence", "idx"),
          O("CLI", CLI_KEY.replace("{M}", "BCICP"), "Confiança empresarial composta, OCDE", "OECD composite business confidence", "idx")),
        G("financial", "Indicadores financeiros", "Financial Indicators", longr,
          O("FIN", "{C}.M.IR3TIB.PA._Z._Z._Z._Z.N", "Juro de curto prazo (3 meses)", "Short-term interest rate (3m)", "pct", sa=False),
          O("FIN", "{C}.M.SHARE.IX._Z._Z._Z._Z.N", "Índice de preços de ações", "Share price index", "idx", sa=False)),
        G("trade", "Comércio exterior e balanço de pagamentos", "Intl Trade & BoP", w["BCA_NGDPD"],
          B("NE.EXP.GNFS.ZS", "Exportações de bens e serviços (% do PIB)", "Exports of goods & services (% of GDP)", "pctgdp"),
          B("NE.IMP.GNFS.ZS", "Importações de bens e serviços (% do PIB)", "Imports of goods & services (% of GDP)", "pctgdp")),
        G("govfin", "Finanças públicas e dívida", "Government Finance & Debt", w["GGXCNL_NGDP"], w["GGXWDG_NGDP"]),
        G("demographics", "Demografia", "Demographics",
          B("SP.POP.TOTL", "População total", "Total population", "persons"),
          B("SP.POP.GROW", "Crescimento populacional", "Population growth", "pct"),
          B("SP.DYN.LE00.IN", "Expectativa de vida ao nascer", "Life expectancy at birth", "years"),
          B("SP.POP.65UP.TO.ZS", "População com 65 anos ou mais (% do total)", "Population ages 65+ (% of total)", "pct")),
        G("weo", "Perspectivas do FMI (anual, com projeções)", "IMF World Economic Outlook (annual, with projections)", *weo_children()),
    ]


# ------------------------------------------------------------------ countries

# ISO-2 -> (ISO-3, pt, en, region); codes of the euro area per source in AREA_CODES.
COUNTRIES = {
    "US": ("USA", "Estados Unidos", "United States", "Americas"), "BR": ("BRA", "Brasil", "Brazil", "Americas"),
    "CA": ("CAN", "Canadá", "Canada", "Americas"), "MX": ("MEX", "México", "Mexico", "Americas"),
    "AR": ("ARG", "Argentina", "Argentina", "Americas"), "CL": ("CHL", "Chile", "Chile", "Americas"),
    "CO": ("COL", "Colômbia", "Colombia", "Americas"), "CR": ("CRI", "Costa Rica", "Costa Rica", "Americas"),
    "EA": ("EA20", "Zona do euro", "Euro area", "Europe"), "DE": ("DEU", "Alemanha", "Germany", "Europe"),
    "FR": ("FRA", "França", "France", "Europe"), "IT": ("ITA", "Itália", "Italy", "Europe"), "ES": ("ESP", "Espanha", "Spain", "Europe"),
    "GB": ("GBR", "Reino Unido", "United Kingdom", "Europe"), "NL": ("NLD", "Países Baixos", "Netherlands", "Europe"),
    "BE": ("BEL", "Bélgica", "Belgium", "Europe"), "AT": ("AUT", "Áustria", "Austria", "Europe"), "CH": ("CHE", "Suíça", "Switzerland", "Europe"),
    "SE": ("SWE", "Suécia", "Sweden", "Europe"), "NO": ("NOR", "Noruega", "Norway", "Europe"), "DK": ("DNK", "Dinamarca", "Denmark", "Europe"),
    "FI": ("FIN", "Finlândia", "Finland", "Europe"), "IE": ("IRL", "Irlanda", "Ireland", "Europe"), "PT": ("PRT", "Portugal", "Portugal", "Europe"),
    "GR": ("GRC", "Grécia", "Greece", "Europe"), "PL": ("POL", "Polônia", "Poland", "Europe"), "CZ": ("CZE", "Tchéquia", "Czechia", "Europe"),
    "HU": ("HUN", "Hungria", "Hungary", "Europe"), "SK": ("SVK", "Eslováquia", "Slovakia", "Europe"), "SI": ("SVN", "Eslovênia", "Slovenia", "Europe"),
    "EE": ("EST", "Estônia", "Estonia", "Europe"), "LV": ("LVA", "Letônia", "Latvia", "Europe"), "LT": ("LTU", "Lituânia", "Lithuania", "Europe"),
    "LU": ("LUX", "Luxemburgo", "Luxembourg", "Europe"), "IS": ("ISL", "Islândia", "Iceland", "Europe"), "TR": ("TUR", "Turquia", "Türkiye", "Europe"),
    "IL": ("ISR", "Israel", "Israel", "Middle East & Africa"), "SA": ("SAU", "Arábia Saudita", "Saudi Arabia", "Middle East & Africa"),
    "ZA": ("ZAF", "África do Sul", "South Africa", "Middle East & Africa"),
    "JP": ("JPN", "Japão", "Japan", "Asia-Pacific"), "CN": ("CHN", "China", "China", "Asia-Pacific"), "IN": ("IND", "Índia", "India", "Asia-Pacific"),
    "KR": ("KOR", "Coreia do Sul", "South Korea", "Asia-Pacific"), "ID": ("IDN", "Indonésia", "Indonesia", "Asia-Pacific"),
    "AU": ("AUS", "Austrália", "Australia", "Asia-Pacific"), "NZ": ("NZL", "Nova Zelândia", "New Zealand", "Asia-Pacific"),
}
AREA_CODES = {"EA": {OECD: "EA20", IMF: "EURO", WB: "EMU"}}
CURATED = {"US": us_tree, "BR": br_tree}
_ALIASES = {"USA": "US", "EUA": "US", "BRA": "BR", "BRASIL": "BR", "UK": "GB", "EUROZONE": "EA", "EURO": "EA", "EMU": "EA", "EA20": "EA"}


def resolve(country: str | None) -> str:
    """ISO-2 code of a country argument (ISO-2, ISO-3 or alias); ValueError when unknown."""
    c = (country or "US").strip().upper()
    c = _ALIASES.get(c, c)
    if c in COUNTRIES:
        return c
    by3 = {v[0]: k for k, v in COUNTRIES.items()}
    if c in by3:
        return by3[c]
    raise ValueError(f"país {country} não suportado — veja /api/econ/wes/countries / country {country} not supported — see /api/econ/wes/countries")


def code_for(iso2: str, source: str) -> str:
    """Country code a source uses (ISO-3, or the euro-area aggregate code)."""
    return AREA_CODES.get(iso2, {}).get(source) or COUNTRIES[iso2][0]


# ------------------------------------------------------------------ finalize

def _fill(series: dict, iso2: str) -> None:
    if series["source"] == OECD:
        alias, key = series["oecd"]
        key = key.replace("{C}", code_for(iso2, OECD))
        series["oecd"] = [alias, key]
        series["id"] = f"{alias}.{key}"
        series["ticker"] = f"OECD:{alias}.{key}"
    elif series["source"] in (IMF, WB):
        series["country"] = code_for(iso2, series["source"])
        series["ticker"] = series["ticker"].replace("{C}", series["country"])


def finalize(nodes: list[dict], iso2: str, prefix: str = "") -> list[dict]:
    """Assign dotted ids, fill country codes, count leaves and list the sources of every group."""
    out = []
    for n in nodes:
        n = copy.deepcopy(n)
        slug = n.pop("slug")
        n["id"] = f"{prefix}.{slug}" if prefix else slug
        if "series" in n:
            _fill(n["series"], iso2)
            out.append(n)
            continue
        kids = finalize(n.get("children") or [], iso2, n["id"])
        n["children"] = kids
        srcs = []
        for k in kids:
            for s in ([k["series"]["source"]] if "series" in k else k.get("sources") or []):
                if s not in srcs:
                    srcs.append(s)
        n["sources"] = srcs
        n["count"] = sum(1 if "series" in k else k.get("count", 0) for k in kids)
        n.setdefault("default_source", srcs[0] if len(srcs) == 1 else ("all" if srcs else None))
        if UMICH in srcs:
            n["breakdowns"] = ["all", *umich.TABS]
        out.append(n)
    return out


_TREES: dict[str, list[dict]] = {}


def tree(iso2: str) -> list[dict]:
    """Finished tree of a country (built once per process; callers must not mutate it)."""
    if iso2 not in _TREES:
        build = CURATED.get(iso2, generic_tree)
        _TREES[iso2] = finalize(build(), iso2)
    return _TREES[iso2]


def walk(nodes: list[dict], path: tuple = ()):
    """(node, path of ancestor labels) for every node, depth first."""
    for n in nodes:
        yield n, path
        if n.get("children"):
            yield from walk(n["children"], path + (n["label"],))


def find(iso2: str, node_id: str) -> tuple[dict, tuple] | tuple[None, None]:
    for n, path in walk(tree(iso2)):
        if n["id"] == node_id:
            return n, path
    return None, None
