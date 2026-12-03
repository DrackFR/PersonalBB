"""University of Michigan Surveys of Consumers (keyless): headline CSVs, the data archive's all-respondent table and the
demographic subsets, for ECST (wes.py).

Three public tools, free and without a key:
- Main site files https://www.sca.isr.umich.edu/files/<name>.csv: tbmics (Index of Consumer Sentiment since 1952),
  tbmiccice (current conditions and expectations), tbmpx1px5 (median expected inflation, next year and next 5 years).
  They change at each release (preliminary on the 2nd Friday of the month, final two weeks later), so they carry the
  current month.
- Data archive https://data.sca.isr.umich.edu/data-archive/mine.php (POST table=all): 358 all-respondent series
  (relative scores, means, medians, percentiles and every response share), monthly from 1978, quarterly, yearly.
- Subsets https://data.sca.isr.umich.edu/subset/output.php (POST): the same variables by age, region, gender, income and
  education group (monthly; quarterly and yearly add finer age, income and education bands).
The archive and the subsets are published after an embargo of four weeks after the month's final release, so they run
about one month behind the main files. Political party identification exists only as a binary .xls table behind a
per-link hash: not read.
Licence (https://data.sca.isr.umich.edu/agreement.php): internal, non-commercial use with the attribution "Surveys of
Consumers, University of Michigan"; no redistribution. This single-user terminal shows them and never re-publishes.
"""

import csv
import io
import urllib.parse
from datetime import date

from .. import config, net
from ..kvcache import cached
from ..net import SourceError, cached_file, now_iso

SOURCE = "University of Michigan"
FILES = "https://www.sca.isr.umich.edu/files"
ARCHIVE = "https://data.sca.isr.umich.edu/data-archive/mine.php"
SUBSET = "https://data.sca.isr.umich.edu/subset/output.php"
AGREEMENT = "https://data.sca.isr.umich.edu/agreement.php"
TTL = 12 * 3600
ATTRIBUTION = "Surveys of Consumers, University of Michigan"
FIRST_YEAR = {"M": 1978, "Q": 1960, "A": 1960}  # archive / subset coverage
MONTHS = {m: i for i, m in enumerate(("january", "february", "march", "april", "may", "june", "july", "august",
                                       "september", "october", "november", "december"), start=1)}
QUARTERS = {"jan.-mar.": 1, "apr.-jun.": 2, "jul.-sep.": 3, "oct.-dec.": 4}

# ------------------------------------------------------------------ catalogue

# Units as (pt, en).
U_IDX = ("Índice 1º tri 1966=100", "Index Q1 1966=100")
U_BAL = ("% saldo", "% Bal")
U_MEAN = ("Média, %", "Mean, %")
U_MED = ("Mediana, %", "Median, %")
U_RESP = ("% dos entrevistados", "% of respondents")
U_NET = ("Saldo, p.p.", "Net, pp")
U_USD = ("US$", "US$")
U_USD_MED = ("Mediana, US$", "Median, US$")
U_CENTS = ("Centavos de US$ por galão", "US cents per gallon")
U_CENTS_MED = ("Mediana, centavos por galão", "Median, cents per gallon")
U_VAR = ("Variância", "Variance")
U_SD = ("Desvio-padrão, p.p.", "Std. dev., pp")
U_PCT = ("%", "%")
DK = ("NS/NR", "DK; NA")


def _fsu(var: str, f, s, u, dk: bool = True, order: str = "fsu") -> list[tuple]:
    """Response shares of a better/same/worse question: (stat, pt, en, unit). f/s/u are (pt, en)."""
    parts = {"f": (f"{var}_f", *f, U_RESP), "s": (f"{var}_s", *s, U_RESP), "u": (f"{var}_u", *u, U_RESP)}
    out = [parts[k] for k in order]
    if dk:
        out.append((f"{var}_dk", *DK, U_RESP))
    return out


def _prob(var: str) -> list[tuple]:
    bands = [("0", "0%"), ("0124", "1-24%"), ("2549", "25-49%"), ("50", "50%"), ("5174", "51-74%"), ("7599", "75-99%"),
             ("100", "100%")]
    return [(f"{var}_{c}", f"Probabilidade {b}", f"Probability {b}", U_RESP) for c, b in bands] + [(f"{var}_dk", *DK, U_RESP)]


def _trend(var: str) -> list[tuple]:
    rows = [("bb", "Aumento contínuo", "Continuous increase"), ("bs", "Aumento intermitente", "Intermittent increase"),
            ("ss", "Sem mudança", "Remain unchanged"), ("ws", "Queda intermitente", "Intermittent decline"),
            ("ww", "Queda contínua", "Continuous decline"), ("bw", "Mudança mista", "Mixed change")]
    return [(f"{var}_{c}", pt, en, U_RESP) for c, pt, en in rows] + [(f"{var}_dk", *DK, U_RESP)]


def _dist(var: str, unit_mean, extra: tuple = ()) -> list[tuple]:
    """Price-expectation distribution (tables 32-33): response bands then the summary statistics."""
    bands = [("dwn", "Queda", "Down"), ("0", "Estável", "Same"), ("12", "Alta de 1-2%", "Up by 1-2%"),
             ("34", "Alta de 3-4%", "Up by 3-4%"), ("5", "Alta de 5%", "Up by 5%"), ("69", "Alta de 6-9%", "Up by 6-9%"),
             ("1014", "Alta de 10-14%", "Up by 10-14%"), ("15p", "Alta de 15% ou mais", "Up by 15%+"),
             ("dkup", "Alta, NS quanto", "Up; DK how much")]
    return ([(f"{var}_{c}", pt, en, U_RESP) for c, pt, en in bands] + [(f"{var}_dk", *DK, U_RESP)]
            + [(f"{var}_mean", "Média", "Mean", unit_mean), (f"{var}_p25", "Percentil 25", "25th percentile", unit_mean),
               (f"{var}_p75", "Percentil 75", "75th percentile", unit_mean),
               (f"{var}_r50", "Intervalo interquartil (p75-p25)", "Interquartile range (75th-25th)", U_SD),
               (f"{var}_std", "Desvio-padrão", "Standard deviation", U_SD), (f"{var}_var", "Variância", "Variance", U_VAR),
               *extra])


def _money(var: str, bands: list[tuple]) -> list[tuple]:
    return ([(f"{var}_{c}", pt, en, U_RESP) for c, pt, en in bands] + [(f"{var}_dk", *DK, U_RESP)]
            + [(f"{var}_p25", "Percentil 25", "25th percentile", U_USD), (f"{var}_p75", "Percentil 75", "75th percentile", U_USD),
               (f"{var}_r50", "Intervalo interquartil (p75-p25)", "Interquartile range (75th-25th)", U_USD)])


def _reasons(var: str, rows: list[tuple]) -> list[tuple]:
    """Reasons tables: share of respondents per reason (positive codes) and the net balances (n*)."""
    return [(f"{var}_{c}", pt, en, U_NET if c.startswith("n") else U_RESP) for c, pt, en in rows]


# variable -> (archive table, main statistic, pt, en, unit, components [(stat, pt, en, unit)])
VARS: dict[str, tuple] = {
    "ics": (1, "ics", "Sentimento do consumidor", "Consumer Sentiment", U_IDX, []),
    "icc": (5, "icc", "Condições econômicas atuais", "Current Economic Conditions", U_IDX, []),
    "ice": (5, "ice", "Expectativas do consumidor", "Consumer Expectations", U_IDX, []),
    "pago": (6, "pago_r", "Situação financeira atual vs 1 ano atrás (% saldo)", "Current Financial Situation vs 1 Year Ago (% Bal)", U_BAL,
             _fsu("pago", ("Melhor", "Better"), ("Igual", "Same"), ("Pior", "Worse"))
             + _reasons("pagorn", [("hy", "Melhor: renda maior", "Better: income is higher"),
                                   ("ha", "Melhor: ativos maiores", "Better: assets are higher"),
                                   ("ld", "Melhor: dívidas menores", "Better: debts are lower"),
                                   ("ly", "Pior: renda menor", "Worse: income is lower"),
                                   ("hp", "Pior: preços maiores", "Worse: prices are higher"),
                                   ("la", "Pior: ativos menores", "Worse: assets are lower"),
                                   ("hd", "Pior: dívidas maiores", "Worse: debts are higher"),
                                   ("ny", "Saldo: renda", "Relative: income"),
                                   ("nad", "Saldo: ativos/dívidas", "Relative: assets/debt")])),
    "pexp": (8, "pexp_r", "Mudança esperada na situação financeira em 1 ano (% saldo)", "Expected Change in Financial Situation in a Year (% Bal)", U_BAL,
             _fsu("pexp", ("Melhor", "Better off"), ("Igual", "Same"), ("Pior", "Worse"))),
    "ptrd": (9, "ptrd_r", "Tendência anual da situação financeira passada e esperada (% saldo)", "Annual Trend in Past & Expected Household Financial Situation (% Bal)", U_BAL,
             _trend("ptrd")),
    "pago5": (10, "pago5_r", "Situação financeira atual vs 5 anos atrás (% saldo)", "Current Financial Situation vs 5 Years Ago (% Bal)", U_BAL,
              _fsu("pago5", ("Melhor", "Better"), ("Igual", "Same"), ("Pior", "Worse"))),
    "pexp5": (11, "pexp5_r", "Situação financeira esperada em 5 anos (% saldo)", "Expected Financial Situation in 5 Years (% Bal)", U_BAL,
              _fsu("pexp5", ("Melhor", "Better off"), ("Igual", "Same"), ("Pior", "Worse"))),
    "ptrd5": (12, "ptrd5_r", "Tendência de 5 anos da situação financeira passada e esperada (% saldo)", "5-Year Trend in Past & Expected Household Financial Situation (% Bal)", U_BAL,
              _trend("ptrd5")),
    "inex": (13, "inex_r", "Aumento esperado da renda familiar em 1 ano (% saldo)", "Expected Increase in Household Income in 1 Year (% Bal)", U_BAL,
             [("inex_dwn", "Espera queda", "Expect down", U_RESP), ("inex_0", "Espera estabilidade", "Expect same", U_RESP),
              ("inex_12", "Alta de 1-2%", "Increase 1-2%", U_RESP), ("inex_34", "Alta de 3-4%", "Increase 3-4%", U_RESP),
              ("inex_5", "Alta de 5%", "Increase 5%", U_RESP), ("inex_69", "Alta de 6-9%", "Increase 6-9%", U_RESP),
              ("inex_125", "Alta de 10-24%", "Increase 10-24%", U_RESP), ("inex_25p", "Alta de 25% ou mais", "Increase 25+%", U_RESP),
              ("inex_dkup", "Alta, NS quanto", "DK increase", U_RESP), ("inex_dk", *DK, U_RESP),
              ("inex_med", "Variação mediana esperada", "Median expected change", U_MED)]),
    "rinc": (14, "rinc_r", "Renda familiar real esperada em 1 ano (% saldo)", "Expected Real Household Income in 1 Year (% Bal)", U_BAL,
             _fsu("rinc", ("Renda sobe mais que preços", "Income up more"), ("Renda sobe igual", "Income up same"),
                  ("Preços sobem mais", "Prices up more"))),
    "pinc2": (15, "pinc2_mean", "Probabilidade de aumento da renda pessoal (média, %)", "Probability of Higher Personal Income (Mean, %)", U_MEAN, _prob("pinc2")),
    "pinc": (16, "pinc_mean", "Ganhos de renda real nos próximos 5 anos (média, %)", "Real Income Gains During the Next 5 Years (Mean, %)", U_MEAN, _prob("pinc")),
    "pjob": (17, "pjob_mean", "Probabilidade de perder o emprego nos próximos 5 anos (média, %)", "Job Loss Probability During the Next 5 Years (Mean, %)", U_MEAN, _prob("pjob")),
    "pssa": (18, "pssa_mean", "Probabilidade de renda adequada na aposentadoria (média, %)", "Probability of Adequate Retirement Income (Mean, %)", U_MEAN, _prob("pssa")),
    "pcry": (19, "pcry_r", "Mudança na chance de aposentadoria confortável (% saldo)", "Change in Likelihood of Comfortable Retirement (% Bal)", U_BAL,
             _fsu("pcry", ("Aumentou", "Gone up"), ("Igual", "Stay the same"), ("Diminuiu", "Gone down"))),
    "pstk": (20, "pstk_mean", "Probabilidade de alta da bolsa no próximo ano (média, %)", "Probability of Stock Market Increase in Next Year (Mean, %)", U_MEAN, _prob("pstk")),
    "inv": (21, "inv_md", "Valor atual dos investimentos em ações (mediana, US$)", "Current Value of Stock Market Investments (Median, $)", U_USD_MED,
            _money("inv", [("9", "Menos de US$ 10 mil", "Under $10,000"), ("24", "US$ 10-25 mil", "$10,000-$24,999"),
                           ("49", "US$ 25-50 mil", "$25,000-$49,999"), ("99", "US$ 50-100 mil", "$50,000-$99,999"),
                           ("199", "US$ 100-200 mil", "$100,000-$199,999"), ("499", "US$ 200-500 mil", "$200,000-$499,999"),
                           ("500", "US$ 500 mil ou mais", "$500,000 and up")])),
    "hmv": (22, "hmv_md", "Valor de mercado da residência principal (mediana, US$)", "Current Market Value of Primary Residence (Median, $)", U_USD_MED,
            _money("hmv", [("99", "Menos de US$ 100 mil", "Under $100,000"), ("199", "US$ 100-200 mil", "$100,000-$199,999"),
                           ("299", "US$ 200-300 mil", "$200,000-$299,999"), ("399", "US$ 300-400 mil", "$300,000-$399,999"),
                           ("499", "US$ 400-500 mil", "$400,000-$499,999"), ("500", "US$ 500 mil ou mais", "$500,000 +")])),
    "news": (23, "news_r", "Notícias sobre mudanças recentes nas condições de negócios (% saldo)", "News Heard of Recent Changes in Business Conditions (% Bal)", U_BAL,
             [("news_f", "Favoráveis", "Favorable", U_RESP), ("news_u", "Desfavoráveis", "Unfavorable", U_RESP),
              ("news_n", "Nenhuma menção", "No mention", U_RESP)]
             + _reasons("newsrn", [("f_govt", "Favorável: governo, eleições", "Favorable: government, elections"),
                                   ("f_emp", "Favorável: emprego", "Favorable: employment"),
                                   ("f_dem", "Favorável: demanda maior", "Favorable: higher consumer demand"),
                                   ("f_pri", "Favorável: preços menores", "Favorable: lower prices"),
                                   ("f_cred", "Favorável: crédito mais fácil", "Favorable: easier credit"),
                                   ("f_stk", "Favorável: bolsa", "Favorable: stock market"),
                                   ("f_trd", "Favorável: déficit comercial", "Favorable: trade deficit"),
                                   ("u_govt", "Desfavorável: governo, eleições", "Unfavorable: government, elections"),
                                   ("u_emp", "Desfavorável: desemprego", "Unfavorable: unemployment"),
                                   ("u_dem", "Desfavorável: demanda menor", "Unfavorable: lower consumer demand"),
                                   ("u_pri", "Desfavorável: preços maiores", "Unfavorable: higher prices"),
                                   ("u_cred", "Desfavorável: crédito mais difícil", "Unfavorable: tighter credit"),
                                   ("u_eng", "Desfavorável: crise de energia", "Unfavorable: energy crisis"),
                                   ("u_stk", "Desfavorável: bolsa", "Unfavorable: stock market"),
                                   ("u_trd", "Desfavorável: déficit comercial", "Unfavorable: trade deficit"),
                                   ("np", "Saldo: preços", "Relative: prices"), ("ne", "Saldo: emprego", "Relative: employment"),
                                   ("ng", "Saldo: governo", "Relative: government")])),
    "bago": (25, "bago_r", "Condições de negócios atuais vs 1 ano atrás (% saldo)", "Current Business Conditions vs a Year Ago (% Bal)", U_BAL,
             _fsu("bago", ("Melhores agora", "Better now"), ("Iguais", "Same"), ("Piores agora", "Worse now"))),
    "bexp": (26, "bexp_r", "Mudança esperada nas condições de negócios em 1 ano (% saldo)", "Expected Change in Business Conditions in a Year (% Bal)", U_BAL,
             _fsu("bexp", ("Melhores", "Better"), ("Iguais", "Same"), ("Piores", "Worse"))),
    "btrd": (27, "btrd_r", "Tendência das condições de negócios passadas e esperadas (% saldo)", "Trend in Past & Expected Business Conditions (% Bal)", U_BAL,
             _trend("btrd")),
    "bus12": (28, "bus12_r", "Condições de negócios esperadas no próximo ano (% saldo)", "Business Conditions Expected During the Next Year (% Bal)", U_BAL,
              _fsu("bus12", ("Tempos bons", "Good times"), ("Incertos", "Uncertain"), ("Tempos ruins", "Bad times"))
              + [("bus12_na", "Não respondeu", "NA", U_RESP)]),
    "bus5": (29, "bus5_r", "Condições de negócios esperadas nos próximos 5 anos (% saldo)", "Business Conditions Expected During the Next 5 Years (% Bal)", U_BAL,
             _fsu("bus5", ("Tempos bons", "Good times"), ("Incertos", "Uncertain"), ("Tempos ruins", "Bad times"), dk=False)
             + [("bus5_na", "Não respondeu", "NA", U_RESP)]),
    "umex": (30, "umex_r", "Mudança esperada no desemprego no próximo ano (% saldo)", "Expected Change in Unemployment During the Next Year (% Bal)", U_BAL,
             _fsu("umex", ("Menos", "Less"), ("Igual", "Same"), ("Mais", "More"))),
    "ratex": (31, "ratex_r", "Mudança esperada nos juros no próximo ano (% saldo)", "Expected Change in Interest Rates During the Next Year (% Bal)", U_BAL,
              _fsu("ratex", ("Vão cair", "Go down"), ("Ficam iguais", "Stay the same"), ("Vão subir", "Go up"), order="usf")),
    "px1": (32, "px1_med", "Variação esperada dos preços no próximo ano (mediana, %)", "Expected Change in Prices During the Next Year (Median, %)", U_MED,
            _dist("px1", U_PCT)),
    "px5": (33, "px5_med", "Variação esperada dos preços nos próximos 5 anos (mediana, %)", "Expected Change in Prices During the Next 5 Years (Median, %)", U_MED,
            _dist("px5", U_PCT)),
    "govt": (34, "govt_r", "Avaliação da política econômica do governo (% saldo)", "Opinions About the Government's Economic Policy (% Bal)", U_BAL,
             _fsu("govt", ("Bom trabalho", "Good job"), ("Razoável", "Fair job"), ("Mau trabalho", "Poor job"))),
    "dur": (35, "dur_r", "Condições de compra de bens duráveis (% saldo)", "Buying Conditions for Large Household Durables (% Bal)", U_BAL,
            _fsu("dur", ("Boa hora para comprar", "Good time to buy"), ("Incerto / depende", "Uncertain / depends"),
                 ("Má hora para comprar", "Bad time to buy"), dk=False)
            + _reasons("durrn", [("lp", "Boa hora: preços baixos", "Good time: prices are low"),
                                 ("biap", "Boa hora: preços vão subir", "Good time: prices will increase"),
                                 ("lr", "Boa hora: juros baixos", "Good time: interest rates low"),
                                 ("biar", "Boa hora: juros vão subir", "Good time: rising interest rates"),
                                 ("gt", "Boa hora: tempos bons", "Good time: times good"),
                                 ("hp", "Má hora: preços altos", "Bad time: prices are high"),
                                 ("hr", "Má hora: juros altos", "Bad time: interest rates high"),
                                 ("tb", "Má hora: não pode pagar", "Bad time: can't afford"),
                                 ("fb", "Má hora: futuro incerto", "Bad time: uncertain future"),
                                 ("np", "Saldo: preços", "Relative: prices"), ("nr", "Saldo: juros", "Relative: interest rates"),
                                 ("nt", "Saldo: conjuntura", "Relative: times")])),
    "veh": (37, "veh_r", "Condições de compra de veículos (% saldo)", "Buying Conditions for Vehicles (% Bal)", U_BAL,
            _fsu("veh", ("Boa hora para comprar", "Good time to buy"), ("Incerto", "Uncertain"), ("Má hora para comprar", "Bad time to buy"), dk=False)
            + _reasons("vehrn", [("lp", "Boa hora: preços baixos", "Good time: prices are low"),
                                 ("biap", "Boa hora: preços vão subir", "Good time: prices will increase"),
                                 ("lr", "Boa hora: juros baixos", "Good time: interest rates low"),
                                 ("biar", "Boa hora: juros vão subir", "Good time: rising interest rates"),
                                 ("gt", "Boa hora: tempos bons", "Good time: times good"),
                                 ("mpg", "Boa hora: eficiência de combustível", "Good time: fuel efficiency"),
                                 ("hp", "Má hora: preços altos", "Bad time: prices high"),
                                 ("hr", "Má hora: juros altos", "Bad time: interest rates high"),
                                 ("tb", "Má hora: não pode pagar", "Bad time: can't afford"),
                                 ("fb", "Má hora: futuro incerto", "Bad time: uncertain future"),
                                 ("gas", "Má hora: preço da gasolina", "Bad time: gas prices"),
                                 ("sel", "Má hora: pouca oferta", "Bad time: poor selection"),
                                 ("np", "Saldo: preços", "Relative: prices"), ("nr", "Saldo: juros", "Relative: rates")])),
    "gas1px": (39, "gas1px_md", "Variação esperada da gasolina no próximo ano (mediana, centavos)", "Expected Change in Gasoline Prices During the Next Year (Median, cents)", U_CENTS_MED,
               _fsu("gas1px", ("Queda", "Decrease"), ("Estável", "Remain the same"), ("Alta", "Increase"), order="usf")
               + [("gas1px_mean", "Média", "Mean", U_CENTS)]),
    "gas5px": (40, "gas5px_md", "Variação esperada da gasolina nos próximos 5 anos (mediana, centavos)", "Expected Change in Gasoline Prices During the Next 5 Years (Median, cents)", U_CENTS_MED,
               _fsu("gas5px", ("Queda", "Decrease"), ("Estável", "Remain the same"), ("Alta", "Increase"), order="usf")
               + [("gas5px_mean", "Média", "Mean", U_CENTS)]),
    "hom": (41, "hom_r", "Condições de compra de imóveis (% saldo)", "Buying Conditions for Houses (% Bal)", U_BAL,
            _fsu("hom", ("Boa hora para comprar", "Good time to buy"), ("Incerto / depende", "Uncertain / depends"),
                 ("Má hora para comprar", "Bad time to buy"), dk=False)
            + _reasons("homrn", [("lp", "Boa hora: preços baixos", "Good time: prices low"),
                                 ("biap", "Boa hora: preços vão subir", "Good time: prices will increase"),
                                 ("lr", "Boa hora: juros baixos", "Good time: interest rates low"),
                                 ("biar", "Boa hora: juros vão subir", "Good time: rising interest rates"),
                                 ("inv", "Boa hora: bom investimento", "Good time: good investment"),
                                 ("gt", "Boa hora: tempos bons", "Good time: times good"),
                                 ("hp", "Má hora: preços altos", "Bad time: prices are high"),
                                 ("hr", "Má hora: juros altos", "Bad time: interest rates high"),
                                 ("tb", "Má hora: não pode pagar", "Bad time: can't afford"),
                                 ("fb", "Má hora: futuro incerto", "Bad time: uncertain future"),
                                 ("cd", "Má hora: mau investimento", "Bad time: bad investment"),
                                 ("np", "Saldo: preços", "Relative: prices"), ("nr", "Saldo: juros", "Relative: interest rates"),
                                 ("nt", "Saldo: conjuntura", "Relative: time"), ("ni", "Saldo: investimento", "Relative: investment")])),
    "shom": (43, "shom_r", "Condições de venda de imóveis (% saldo)", "Selling Conditions for Houses (% Bal)", U_BAL,
             _fsu("shom", ("Boa hora para vender", "Good time to sell"), ("Incerto / depende", "Uncertain / depends"),
                  ("Má hora para vender", "Bad time to sell"), dk=False)
             + _reasons("shomrn", [("hp", "Boa hora: preços altos", "Good time: prices are high"),
                                   ("siap", "Boa hora: preços não vão subir", "Good time: prices won't go up"),
                                   ("lr", "Boa hora: juros baixos", "Good time: interest rates low"),
                                   ("siar", "Boa hora: juros vão subir", "Good time: rising interest rates"),
                                   ("gt", "Boa hora: tempos bons", "Good time: times good"),
                                   ("inv", "Boa hora: valorização", "Good time: appreciation"),
                                   ("lp", "Má hora: preços baixos", "Bad time: prices are low"),
                                   ("hr", "Má hora: juros altos", "Bad time: interest rates high"),
                                   ("tb", "Má hora: comprador não pode pagar", "Bad time: can't afford"),
                                   ("fb", "Má hora: futuro incerto", "Bad time: uncertain future"),
                                   ("cd", "Má hora: desvalorização", "Bad time: depreciation"),
                                   ("np", "Saldo: preços", "Relative: prices"), ("nr", "Saldo: juros", "Relative: interest rates"),
                                   ("nt", "Saldo: conjuntura", "Relative: times"), ("ni", "Saldo: investimento", "Relative: investment")])),
    "homval": (45, "homval_r", "Variação do valor dos imóveis no último ano (% saldo)", "Change in Home Values During the Past Year (% Bal)", U_BAL,
               _fsu("homval", ("Valorizou", "Value increased"), ("Igual", "Value same"), ("Desvalorizou", "Value decreased"))),
    "hompx1": (46, "hompx1_md", "Variação esperada do valor dos imóveis no próximo ano (mediana, %)", "Expected Change in Home Values During the Next Year (Median, %)", U_MED,
               _fsu("hompx1", ("Alta", "Increase"), ("Igual", "Same"), ("Queda", "Decrease"))
               + [("hompx1_mean", "Média", "Mean", U_PCT), ("hompx1_p25", "Percentil 25", "25th percentile", U_PCT),
                  ("hompx1_p75", "Percentil 75", "75th percentile", U_PCT),
                  ("hompx1_r50", "Intervalo interquartil (p75-p25)", "Interquartile range (75th-25th)", U_SD),
                  ("hompx1_var", "Variância", "Variance", U_VAR)]),
    "hompx5": (47, "hompx5_md", "Variação esperada do valor dos imóveis nos próximos 5 anos (mediana, %)", "Expected Change in Home Values During the Next 5 Years (Median, %)", U_MED,
               _fsu("hompx5", ("Alta", "Increase"), ("Igual", "Same"), ("Queda", "Decrease"))
               + [("hompx5_mean", "Média", "Mean", U_PCT), ("hompx5_p25", "Percentil 25", "25th percentile", U_PCT),
                  ("hompx5_p75", "Percentil 75", "75th percentile", U_PCT),
                  ("hompx5_r50", "Intervalo interquartil (p75-p25)", "Interquartile range (75th-25th)", U_SD),
                  ("hompx5_var", "Variância", "Variance", U_VAR)]),
}
# Sentiment by group, columns of the archive's all-respondent table (tables 2-4): column -> (pt, en).
MEMO = {
    "ics_inc31": ("Renda: terço inferior", "Income: bottom third"), "ics_inc32": ("Renda: terço do meio", "Income: middle third"),
    "ics_inc33": ("Renda: terço superior", "Income: top third"), "ics_a1834": ("Idade 18-34", "Age 18-34"),
    "ics_a3554": ("Idade 35-54", "Age 35-54"), "ics_a5597": ("Idade 55+", "Age 55+"), "ics_ne": ("Região Nordeste (EUA)", "Northeast"),
    "ics_nc": ("Região Centro-Norte (EUA)", "North Central"), "ics_s": ("Região Sul (EUA)", "South"), "ics_w": ("Região Oeste (EUA)", "West"),
}
# Survey sections, in the order of the reference screen: (slug, pt, en, variables).
TREE = [
    ("headline", "Destaques da pesquisa do consumidor", "Survey of Consumers Headline",
     [("q11966", "1º tri 1966=100", "Q1 1966=100", ["ics", "icc", "ice"])]),
    ("indicators", "Indicadores da pesquisa", "Survey Indicators",
     [("finances", "Finanças pessoais", "Personal Finances",
       ["pago", "pexp", "ptrd", "pago5", "pexp5", "ptrd5", "inex", "rinc", "pinc2", "pinc", "pjob"]),
      ("savings", "Poupança e aposentadoria", "Savings And Retirement", ["pssa", "pcry", "pstk", "inv", "hmv"]),
      ("economy", "Condições econômicas", "Economic Conditions", ["news", "bago", "bexp", "btrd", "bus12", "bus5"]),
      ("expectations", "Expectativas de desemprego, juros, preços e governo", "Unemployment, Interest Rates, Prices, Government Expectations",
       ["umex", "ratex", "px1", "px5", "govt"]),
      ("durables", "Condições de compra de duráveis e veículos", "Household Durables And Vehicle Buying Conditions",
       ["dur", "veh", "gas1px", "gas5px"]),
      ("homes", "Condições de compra e venda de imóveis", "Home Buying And Selling Conditions",
       ["hom", "shom", "homval", "hompx1", "hompx5"])]),
]
PARTY_NOTE = ("Identificação partidária só existe como planilha .xls binária com link assinado (tabela 5b); "
              "não é lida — sem dado / Party identification exists only as a signed-link binary .xls (table 5b); "
              "not read — no data")

# Demographic breakdowns: tab -> {freq: subset group checkboxes}. Suffixes come back in the CSV header.
TABS = {
    "region": {"M": ["region_1", "region_2", "region_3", "region_4"]},
    "age": {"M": ["age_18", "age_35", "age_55"], "Q": ["age_18", "age_35", "age_45", "age_55", "age_65"]},
    "income": {"M": ["inc_1", "inc_2", "inc_3"], "Q": ["inc_1", "inc_2", "inc_3", "inc_4"],
               "A": ["inc_1", "inc_2", "inc_3", "inc_4", "inc_5"]},
    "gender": {"M": ["sex_1", "sex_2"]},
    "education": {"M": ["ehs", "esc", "ecd"], "Q": ["ehs", "esc", "ecd", "egs"]},
}
TAB_LABELS = {"all": ("Todos os entrevistados", "All Respondents"), "region": ("Por região", "By Region"),
              "age": ("Por idade", "By Age"), "income": ("Por faixa de renda", "By Income Bracket"),
              "gender": ("Por gênero", "By Gender"), "education": ("Por escolaridade", "By Education")}
GROUPS = {
    "all": ("Todos", "All"),
    "a1834": ("18-34 anos", "Age 18-34"), "a3554": ("35-54 anos", "Age 35-54"), "a5597": ("55+ anos", "Age 55+"),
    "a3544": ("35-44 anos", "Age 35-44"), "a4554": ("45-54 anos", "Age 45-54"), "a5564": ("55-64 anos", "Age 55-64"),
    "a6597": ("65+ anos", "Age 65+"),
    "w": ("Oeste", "West"), "nc": ("Centro-Norte", "North Central"), "ne": ("Nordeste", "Northeast"), "s": ("Sul", "South"),
    "m": ("Homens", "Male"), "f": ("Mulheres", "Female"),
    "y13": ("Renda: 33% inferiores", "Income: bottom 33%"), "y23": ("Renda: 33% do meio", "Income: middle 33%"),
    "y33": ("Renda: 33% superiores", "Income: top 33%"),
    "y14": ("Renda: 25% inferiores", "Income: bottom 25%"), "y24": ("Renda: 2º quartil", "Income: second 25%"),
    "y34": ("Renda: 3º quartil", "Income: third 25%"), "y44": ("Renda: 25% superiores", "Income: top 25%"),
    "y15": ("Renda: 20% inferiores", "Income: bottom 20%"), "y25": ("Renda: 2º quintil", "Income: second 20%"),
    "y35": ("Renda: 3º quintil", "Income: third 20%"), "y45": ("Renda: 4º quintil", "Income: fourth 20%"),
    "y55": ("Renda: 20% superiores", "Income: top 20%"),
    "ehs": ("Ensino médio ou menos", "High school or less"), "esc": ("Superior incompleto", "Some college"),
    "ecd": ("Superior completo", "College degree"), "egs": ("Pós-graduação", "Graduate studies"),
}
SUBSET_VARS = [v for v in VARS]  # the 39 variables with a main statistic (reasons tables are not needed per group)
MAIN = {VARS[v][1]: v for v in VARS}  # main statistic -> variable
STATS = set(MAIN) | {c[0] for v in VARS.values() for c in v[5]}  # every statistic of the all-respondent table


def tab_groups(tab: str, freq: str) -> list[str]:
    """Subset checkboxes of a breakdown tab at a frequency (the monthly set when no finer one exists)."""
    if tab not in TABS:
        raise ValueError(f"breakdown: {tab} — use all|{'|'.join(TABS)} / breakdown: {tab} — use all|{'|'.join(TABS)}")
    groups = TABS[tab]
    return groups.get(freq) or groups.get("Q" if freq == "A" else "M") or groups["M"]


def parse_ticker(ticker: str) -> tuple[str, str]:
    """UMICH:<STAT>[_<GROUP>] -> (column stat, group suffix). UMICH:ICS -> (ics, all); UMICH:PAGO_R_A1834 ->
    (pago_r, a1834); UMICH:PAGO_F -> (pago_f, all) (a component, not the female group of 'pago');
    UMICH:ICS_INC31 -> (ics_inc31, memo)."""
    s = (ticker or "").split(":", 1)[-1].strip().lower()
    if s in MEMO:
        return s, "memo"
    stat, _, grp = s.rpartition("_")
    if stat in STATS and grp in GROUPS:
        return stat, grp
    if s in STATS:
        return s, "all"
    raise LookupError(f"UMich: série {ticker} desconhecida / UMich: unknown series {ticker}")


def column(stat: str, group: str = "all") -> str:
    return stat if group == "memo" else f"{stat}_{group}"


def ticker(stat: str, group: str = "all") -> str:
    return "UMICH:" + (stat if group in ("all", "memo") else f"{stat}_{group}").upper()


# ------------------------------------------------------------------ parsing (pure)

def _num(cell: str) -> float | None:
    cell = (cell or "").strip()
    if cell in ("", ".", "NA", "na"):
        return None
    try:
        v = float(cell.replace(",", ""))
    except ValueError:
        return None
    return v if v == v else None


def _rows(text: str) -> list[list[str]]:
    return [r for r in csv.reader(io.StringIO(text.lstrip("﻿")))]


def _pack(dates: list[str], cols: dict[str, list]) -> dict:
    """Compact cache form: {"dates": [...], "cols": {name: [value|None aligned with dates]}}."""
    return {"dates": dates, "cols": cols}


def unpack(data: dict) -> dict[str, list[tuple[str, float]]]:
    dates = data.get("dates") or []
    out = {}
    for name, vals in (data.get("cols") or {}).items():
        out[name] = [(d, v) for d, v in zip(dates, vals) if v is not None]
    return out


def _table(header: list[str], body: list[tuple[str, list[str]]], keep=None) -> dict:
    """header = value column names; body = [(date, cells)] -> packed, sorted by date, last duplicate wins."""
    by_date: dict[str, list[str]] = {}
    for d, cells in body:
        by_date[d] = cells
    dates = sorted(by_date)
    cols = {}
    for j, name in enumerate(header):
        name = name.strip().lower()
        if not name or (keep is not None and not keep(name)):
            continue
        cols[name] = [_num(by_date[d][j]) if j < len(by_date[d]) else None for d in dates]
    return _pack(dates, cols)


def parse_main(text: str, rename: dict[str, str] | None = None) -> dict:
    """Main-site CSV (tbmics, tbmiccice, tbmpx1px5; quarterly tbq*): `Month,YYYY,<cols>` with month names
    ('November') or `QUARTER,YYYY,...` with 'Jan.-Mar.' -> packed {dates, cols}. Columns renamed with `rename`
    (upper-case file names -> archive names)."""
    rows = _rows(text)
    if not rows or len(rows[0]) < 3 or rows[0][0].strip().lower() not in ("month", "quarter"):
        raise SourceError(SOURCE, "CSV da UMich em formato inesperado / UMich CSV in an unexpected format")
    rename = {k.lower(): v for k, v in (rename or {}).items()}
    header = [rename.get(h.strip().lower(), h.strip().lower()) for h in rows[0][2:]]
    body = []
    for r in rows[1:]:
        if len(r) < 3:
            continue
        label, year = r[0].strip().lower(), r[1].strip()
        if not year.isdigit():
            continue
        if label in MONTHS:
            d = f"{year}-{MONTHS[label]:02d}-01"
        elif label in QUARTERS:
            d = f"{year}-{(QUARTERS[label] - 1) * 3 + 1:02d}-01"
        else:
            continue
        body.append((d, r[2:]))
    return _table(header, body)


def _date(freq: str, *parts: str) -> str | None:
    try:
        if freq == "M":
            if len(parts) == 1:  # yyyymm
                p = parts[0].strip()
                y, m = int(p[:4]), int(p[4:6])
            else:
                m, y = int(parts[0]), int(parts[1])
            return f"{y}-{m:02d}-01" if 1 <= m <= 12 else None
        if freq == "Q":
            if len(parts) == 1:  # yyyyq
                p = parts[0].strip()
                y, q = int(p[:4]), int(p[4:])
            else:
                q, y = int(parts[0]), int(parts[1])
            return f"{y}-{(q - 1) * 3 + 1:02d}-01" if 1 <= q <= 4 else None
        y = int(parts[0])
        return f"{y}-01-01"
    except (ValueError, IndexError):
        return None


def parse_archive(text: str, keep=None) -> tuple[str, dict]:
    """Data-archive CSV (mine.php): line 1 a title ('All Tables'), line 2 the header `Month,yyyy,…` (monthly),
    `Quarter,yyyy,…` (quarterly) or `yyyy,…` (yearly); data rows end with a trailing comma.
    -> (freq M|Q|A, packed {dates, cols}); annual rows are dated YYYY-01-01."""
    rows = _rows(text)
    hi = next((i for i, r in enumerate(rows[:5]) if r and r[0].strip().lower() in ("month", "quarter", "yyyy")), None)
    if hi is None:
        raise SourceError(SOURCE, "arquivo da UMich sem cabeçalho reconhecível / UMich archive without a recognisable header")
    head = [h.strip().lower() for h in rows[hi]]
    freq = {"month": "M", "quarter": "Q", "yyyy": "A"}[head[0]]
    lead = 1 if freq == "A" else 2
    body = []
    for r in rows[hi + 1:]:
        if len(r) <= lead:
            continue
        d = _date(freq, *r[:lead])
        if d:
            body.append((d, r[lead:]))
    return freq, _table(head[lead:], body, keep)


def parse_subset(text: str, keep=None) -> tuple[str, dict]:
    """Subset CSV (output.php): header `yyyymm` (monthly), `yyyyq` (quarterly) or `yyyy` (yearly), then
    `<var>_<stat>_<group>` columns. -> (freq, packed)."""
    rows = _rows(text)
    if not rows or not rows[0]:
        raise SourceError(SOURCE, "subconjunto da UMich vazio / empty UMich subset")
    first = rows[0][0].strip().lower()
    freq = {"yyyymm": "M", "yyyyq": "Q", "yyyy": "A"}.get(first)
    if freq is None:
        raise SourceError(SOURCE, "subconjunto da UMich em formato inesperado / UMich subset in an unexpected format")
    body = []
    for r in rows[1:]:
        if len(r) < 2:
            continue
        d = _date(freq, r[0])
        if d:
            body.append((d, r[1:]))
    return freq, _table([h.strip().lower() for h in rows[0][1:]], body, keep)


# ------------------------------------------------------------------ fetching

def _post(url: str, fields: list[tuple[str, str]], timeout: float = 120) -> str:
    """Form POST of a read-only query (retried like a GET) -> decoded text. An HTML answer means the form refused
    the request."""
    body = urllib.parse.urlencode(fields).encode()
    req = net._request(SOURCE, url, data=body, headers={"User-Agent": net.USER_AGENT, "Accept": "text/csv,text/plain,*/*",
                                                        "Content-Type": "application/x-www-form-urlencoded"})
    raw, _ = net._send(req, SOURCE, timeout, True, net._read_all)
    net._stat(SOURCE, True)
    text = net._gunzip(raw).decode("utf-8", "replace")
    if text.lstrip()[:1] == "<":
        raise SourceError(SOURCE, "resposta HTML em vez de CSV / HTML answer instead of CSV")
    return text


def _offline() -> None:
    if config.MODE == "fixtures":
        raise SourceError(SOURCE, "UMich indisponível no modo fixtures / UMich is not available in fixtures mode")


HEADLINE_FILES = [("tbmics", {"ICS_ALL": "ics_all"}), ("tbmiccice", {"ICC": "icc_all", "ICE": "ice_all"}),
                  ("tbmpx1px5", {"PX_MD": "px1_med_all", "PX5_MD": "px5_med_all"})]


def headline() -> tuple[dict[str, list[tuple[str, float]]], str | None, bool]:
    """Monthly headline from the main site (current month included): ics_all, icc_all, ice_all, px1_med_all,
    px5_med_all -> ({column: [(date, value)]}, ingested_at of the oldest file, stale)."""
    _offline()
    out, stamps, stale = {}, [], False
    for name, rename in HEADLINE_FILES:
        p, meta = cached_file(f"{FILES}/{name}.csv", SOURCE, f"{name}.csv", TTL)
        data = parse_main(p.read_text("utf-8", "replace"), rename)
        out.update(unpack(data))
        stamps.append(meta.get("fetched_at"))
        stale = stale or bool(meta.get("stale"))
    return out, min((s for s in stamps if s), default=None), stale


def archive(freq: str = "M", start: int | None = None) -> tuple[dict[str, list[tuple[str, float]]], str, bool]:
    """All-respondent table of the data archive (358 series) from `start` -> ({column: [(date, value)]},
    ingested_at, stale). Cached 12 h per frequency and start year."""
    _offline()
    freq = freq.upper()
    if freq not in ("M", "Q", "A"):
        raise ValueError("freq: M|Q|A")
    start = max(FIRST_YEAR[freq], int(start or date.today().year - 5))

    def fetch():
        text = _post(ARCHIVE, [("table", "all"), ("year", str(start)), ("qorm", {"M": "M", "Q": "Q", "A": "Y"}[freq]),
                               ("order", "asc"), ("format", "Comma-Separated (CSV)")])
        got_freq, data = parse_archive(text)
        if got_freq != freq or not data["dates"]:
            raise SourceError(SOURCE, "arquivo da UMich sem observações / UMich archive without observations")
        return data

    data, ingested, stale = cached(f"wes:umich:v1:all:{freq}:{start}", TTL, fetch)
    return unpack(data), ingested, stale


def subset(tab: str, freq: str = "M", start: int | None = None) -> tuple[dict[str, list[tuple[str, float]]], str, bool]:
    """Main statistic of every variable for all respondents and the groups of a breakdown tab -> ({column: [(date,
    value)]}, ingested_at, stale); columns are <stat>_<group> (ics_a1834, pago_r_w, px1_med_ehs …).
    Cached 12 h per tab, frequency and start year."""
    _offline()
    freq = freq.upper()
    groups = tab_groups(tab, freq)
    start = max(FIRST_YEAR[freq], int(start or date.today().year - 5))
    end = date.today().year
    mains = set(MAIN)

    def keep(col: str) -> bool:
        stat, _, grp = col.rpartition("_")
        return stat in mains and grp in GROUPS

    def fetch():
        fields = [("freq", {"M": "month", "Q": "quarter", "A": "year"}[freq]), ("start_year", str(start)),
                  ("end_year", str(end)), ("all", "on")]
        fields += [(g, "on") for g in groups] + [(v, "on") for v in SUBSET_VARS] + [("scores", "all")]
        got_freq, data = parse_subset(_post(SUBSET, fields), keep)
        if got_freq != freq or not data["dates"] or not data["cols"]:
            raise SourceError(SOURCE, "subconjunto da UMich sem observações / UMich subset without observations")
        return data

    data, ingested, stale = cached(f"wes:umich:v1:sub:{tab}:{freq}:{start}", TTL, fetch)
    return unpack(data), ingested, stale


def latest_release_note(last_month: str | None, today: date | None = None) -> str | None:
    """'prelim' when the month is the current one and its final reading is not out yet (preliminary on the 2nd
    Friday, final two weeks later: before the 4th Friday counts as preliminary) — a calendar rule, not a flag the
    files carry."""
    today = today or date.today()
    if not last_month or last_month[:7] != today.isoformat()[:7]:
        return None
    first = today.replace(day=1)
    fridays = [first.replace(day=d) for d in range(1, 29) if first.replace(day=d).weekday() == 4]
    return "prelim" if len(fridays) >= 4 and today < fridays[3] else None


def test() -> str:
    _offline()
    p, _ = cached_file(f"{FILES}/tbmics.csv", SOURCE, "tbmics.csv", TTL)
    obs = unpack(parse_main(p.read_text("utf-8", "replace"), {"ICS_ALL": "ics_all"})).get("ics_all") or []
    if not obs:
        raise SourceError(SOURCE, "sem observações / no observations")
    return f"ICS {obs[-1][1]} em {obs[-1][0][:7]} ({now_iso()[:10]})"
