"""DLIB: derivative and bond conventions library — the main interest-rate swaps, futures and government bonds.

Static, documented data (no network): day counts, payment frequencies, reference index and fixing, spot and payment
lags, calendars, business-day convention, contract size and tick for futures, and how the price / rate is quoted, each
with the public document it comes from. These are the market-standard terms of each product as published by the
administrator or exchange; a specific trade can deviate (the confirmation rules). `checked` is the date the entry was
last compared with its source.

GET /api/dlib?q=&family=   family: OIS, IRS, INFL, OPT, FUT, BOND; q matches the id, name, currency or any field text.
GET /api/dlib/price        one trade's own terms: schedule, accruals, PV, par rate, DV01 (irdd.py).

Entries added on 2026-12-12 without a line-by-line comparison against the exchange / administrator page carry
"checked": None (the UI says "a conferir"): the specification is the market standard as generally published, the
linked page is the authority.
"""

CHECKED = "2026-12-12"
FAMILIES = {"OIS": ("Swaps OIS (overnight)", "Overnight index swaps"), "IRS": ("Swaps de juros (IBOR / pré)", "Interest-rate swaps"),
            "INFL": ("Swaps de inflação", "Inflation swaps"), "OPT": ("Opções de juros", "Interest-rate options"),
            "FUT": ("Futuros de juros", "Interest-rate futures"), "BOND": ("Títulos públicos", "Government bonds")}
FIELDS = {"index": ("Índice", "Index"), "fixed": ("Perna fixa", "Fixed leg"), "float": ("Perna flutuante", "Floating leg"),
          "day_count": ("Base de dias", "Day count"), "frequency": ("Frequência", "Frequency"),
          "fixing": ("Fixing / acúmulo", "Fixing / accrual"), "spot": ("Liquidação (spot)", "Spot / settlement"),
          "payment_lag": ("Defasagem de pagamento", "Payment lag"), "calendar": ("Calendário", "Calendar"),
          "bdc": ("Ajuste de dia útil", "Business-day convention"), "contract": ("Contrato", "Contract"),
          "tick": ("Variação mínima", "Tick"), "quote": ("Cotação", "Quotation"), "expiry": ("Vencimento", "Expiry"),
          "settlement": ("Ajuste / entrega", "Settlement / delivery"), "coupon": ("Cupom", "Coupon"), "yield": ("Convenção de taxa", "Yield convention"),
          "lag": ("Defasagem do índice", "Index lag"), "exercise": ("Exercício", "Exercise"), "premium": ("Prêmio", "Premium"),
          "underlying": ("Ativo objeto", "Underlying"), "note": ("Observação", "Note")}

ENTRIES = [
    {"id": "USD-SOFR-OIS", "family": "OIS", "currency": "USD", "name": ["Swap OIS SOFR", "USD SOFR OIS"], "fields": {
        "index": "SOFR (NY Fed), compounded in arrears", "fixed": "ACT/360, annual (single payment ≤ 1Y)",
        "float": "ACT/360, annual, daily compounded SOFR", "spot": "T+2", "payment_lag": "2 business days",
        "calendar": "US Government Securities (SIFMA) + New York", "bdc": "Modified Following"},
     "source": "https://www.isda.org/a/7KpgE/ISDA-2021-Interest-Rate-Derivatives-Definitions.pdf"},
    {"id": "EUR-ESTR-OIS", "family": "OIS", "currency": "EUR", "name": ["Swap OIS €STR", "EUR €STR OIS"], "fields": {
        "index": "€STR (ECB), compounded in arrears", "fixed": "ACT/360, annual", "float": "ACT/360, annual",
        "spot": "T+2", "payment_lag": "1 business day", "calendar": "TARGET2", "bdc": "Modified Following"},
     "source": "https://www.ecb.europa.eu/stats/financial_markets_and_interest_rates/euro_short-term_rate/html/index.en.html"},
    {"id": "EUR-EURIBOR6M-IRS", "family": "IRS", "currency": "EUR", "name": ["Swap EURIBOR 6M", "EUR EURIBOR 6M IRS"], "fields": {
        "index": "EURIBOR 6M (EMMI)", "fixed": "30/360 (Bond basis), annual", "float": "ACT/360, semiannual",
        "fixing": "2 TARGET days before the period start", "spot": "T+2", "payment_lag": "0", "calendar": "TARGET2",
        "bdc": "Modified Following"},
     "source": "https://www.emmi-benchmarks.eu/benchmarks/euribor/"},
    {"id": "GBP-SONIA-OIS", "family": "OIS", "currency": "GBP", "name": ["Swap OIS SONIA", "GBP SONIA OIS"], "fields": {
        "index": "SONIA (Bank of England), compounded in arrears", "fixed": "ACT/365F, annual", "float": "ACT/365F, annual",
        "spot": "T+0", "payment_lag": "0", "calendar": "London", "bdc": "Modified Following"},
     "source": "https://www.bankofengland.co.uk/markets/sonia-benchmark"},
    {"id": "JPY-TONA-OIS", "family": "OIS", "currency": "JPY", "name": ["Swap OIS TONA", "JPY TONA OIS"], "fields": {
        "index": "TONA (Bank of Japan), compounded in arrears", "fixed": "ACT/365F, annual", "float": "ACT/365F, annual",
        "spot": "T+2", "payment_lag": "2 business days", "calendar": "Tokyo", "bdc": "Modified Following"},
     "source": "https://www.boj.or.jp/en/statistics/market/short/mutan/index.htm"},
    {"id": "CHF-SARON-OIS", "family": "OIS", "currency": "CHF", "name": ["Swap OIS SARON", "CHF SARON OIS"], "fields": {
        "index": "SARON (SIX), compounded in arrears", "fixed": "ACT/360, annual", "float": "ACT/360, annual",
        "spot": "T+2", "payment_lag": "2 business days", "calendar": "Zurich", "bdc": "Modified Following"},
     "source": "https://www.six-group.com/en/products-services/the-swiss-stock-exchange/market-data/indices/swiss-reference-rates.html"},
    {"id": "BRL-DIxPRE", "family": "IRS", "currency": "BRL", "name": ["Swap DI × pré (B3)", "BRL DI × fixed swap (B3)"], "fields": {
        "index": "CDI (B3), % of CDI (usually 100 %)", "fixed": "(1 + K)^(DU/252) on the notional",
        "float": "Π (1 + CDI_d)^(1/252) over the business days", "day_count": "Business/252 (DU/252)",
        "frequency": "zero-coupon: one net exchange at maturity", "fixing": "CDI of each business day (published the same evening)",
        "calendar": "B3 / ANBIMA national holidays", "bdc": "Following"},
     "source": "https://www.b3.com.br/pt_br/produtos-e-servicos/registro/derivativos-de-balcao/swap/"},
    {"id": "BRL-DIxIPCA", "family": "IRS", "currency": "BRL", "name": ["Swap DI × IPCA (B3)", "BRL DI × IPCA swap (B3)"], "fields": {
        "index": "CDI vs IPCA + real rate", "fixed": "IPCA index ratio × (1 + real)^(DU/252)", "float": "Π (1 + CDI_d)^(1/252)",
        "day_count": "Business/252 (DU/252)", "frequency": "zero-coupon: one net exchange at maturity",
        "fixing": "IPCA number-index (IBGE), pro-rata with the ANBIMA projection between releases", "calendar": "B3 / ANBIMA"},
     "source": "https://www.b3.com.br/pt_br/market-data-e-indices/servicos-de-dados/market-data/consultas/mercado-de-derivativos/indicadores/indicadores-financeiros/"},
    {"id": "B3-DI1", "family": "FUT", "currency": "BRL", "name": ["Futuro de DI1 (B3)", "B3 one-day DI future (DI1)"], "fields": {
        "contract": "PU = 100,000 / (1 + r)^(DU/252); R$ 1.00 per PU point", "quote": "rate % p.a. (252 business days), 3 decimals",
        "tick": "0.001 p.p. (short maturities 0.005 per B3 rules)",
        "expiry": "first business day of the contract month; last trade the business day before",
        "settlement": "daily: Ajuste = (PA_t − PA_(t−1) · (1 + CDI_(t−1))^(1/252)) · R$1 · contracts; buying rate = selling PU",
        "calendar": "B3"},
     "source": "https://www.b3.com.br/pt_br/produtos-e-servicos/negociacao/juros/futuro-de-taxa-media-de-depositos-interfinanceiros-de-um-dia.htm"},
    {"id": "CME-SR3", "family": "FUT", "currency": "USD", "name": ["Futuro SOFR 3 meses (CME)", "CME Three-Month SOFR future"], "fields": {
        "contract": "$2,500 × index points ($25 per basis point)", "quote": "100 − compounded SOFR over the reference quarter",
        "tick": "0.0025 (nearest), 0.005 otherwise", "expiry": "reference quarter from the 3rd Wednesday (IMM) of the contract month",
        "settlement": "cash, to SOFR compounded in arrears (ACT/360) over the quarter", "calendar": "US Government Securities"},
     "source": "https://www.cmegroup.com/markets/interest-rates/stirs/three-month-sofr.contractSpecs.html"},
    {"id": "CME-ZQ", "family": "FUT", "currency": "USD", "name": ["Futuro Fed funds 30 dias (CBOT)", "CBOT 30-Day Fed Funds future"], "fields": {
        "contract": "$5,000,000 notional, $41.67 per basis point", "quote": "100 − average daily EFFR of the contract month",
        "tick": "0.0025 (nearest month), 0.005 otherwise", "expiry": "last business day of the contract month",
        "settlement": "cash, to the month's simple average of EFFR (calendar days, weekends take Friday's rate)"},
     "source": "https://www.cmegroup.com/markets/interest-rates/stirs/30-day-federal-fund.contractSpecs.html"},
    {"id": "CBOT-ZN", "family": "FUT", "currency": "USD", "name": ["Futuro T-Note 10 anos (CBOT)", "CBOT 10-Year T-Note future"], "fields": {
        "contract": "$100,000 face; deliverable notes with 6.5 to 10 years left on the first day of the delivery month",
        "quote": "points and 1/32 of 100", "tick": "1/2 of 1/32 ($15.625)",
        "expiry": "Mar/Jun/Sep/Dec; last trade 7th business day before the month's last business day",
        "settlement": "physical delivery; invoice = futures price × conversion factor (6 % yield) + accrued"},
     "source": "https://www.cmegroup.com/markets/interest-rates/us-treasury/10-year-us-treasury-note.contractSpecs.html"},
    {"id": "EUREX-FGBL", "family": "FUT", "currency": "EUR", "name": ["Futuro Euro-Bund (Eurex)", "Eurex Euro-Bund future"], "fields": {
        "contract": "€100,000 notional German government bond, 6 % coupon; deliverable Bunds with 8.5 to 10.5 years left",
        "quote": "percent of par, 2 decimals", "tick": "0.01 (€10)",
        "expiry": "Mar/Jun/Sep/Dec; delivery day the 10th calendar day (or next exchange day), last trade 2 days before",
        "settlement": "physical delivery; conversion factor"},
     "source": "https://www.eurex.com/ex-en/markets/int/fix/government-bonds/Euro-Bund-Futures-137298"},
    {"id": "UST-NOTE", "family": "BOND", "currency": "USD", "name": ["Treasury notes e bonds", "US Treasury notes and bonds"], "fields": {
        "coupon": "fixed, semiannual", "day_count": "ACT/ACT (ICMA)", "spot": "T+1",
        "quote": "price in 1/32 of 100, clean", "yield": "semiannual bond-equivalent (street convention)"},
     "source": "https://www.treasurydirect.gov/marketable-securities/treasury-notes/"},
    {"id": "UST-BILL", "family": "BOND", "currency": "USD", "name": ["Treasury bills", "US Treasury bills"], "fields": {
        "coupon": "zero (discount)", "day_count": "ACT/360 (discount rate)", "spot": "T+1",
        "quote": "discount rate; investment rate = bond-equivalent yield (ACT/365)", "yield": "BEY"},
     "source": "https://www.treasurydirect.gov/marketable-securities/treasury-bills/"},
    {"id": "BR-LTN", "family": "BOND", "currency": "BRL", "name": ["LTN (Tesouro Prefixado)", "LTN (Brazil zero-coupon)"], "fields": {
        "coupon": "zero; R$ 1,000 at maturity", "day_count": "DU/252", "spot": "D+1 (secondary), D+0 Tesouro Direto",
        "quote": "rate % p.a.; PU = 1000/(1 + r)^(DU/252), truncated to 6 decimals", "yield": "annual effective, DU/252"},
     "source": "https://www.tesourotransparente.gov.br/publicacoes/metodologia-de-calculo-dos-titulos-publicos-federais-ofertados-nos-leiloes"},
    {"id": "BR-NTNF", "family": "BOND", "currency": "BRL", "name": ["NTN-F (Prefixado com juros semestrais)", "NTN-F (Brazil fixed coupon)"], "fields": {
        "coupon": "10 % p.a., paid semiannually: R$ 48.80885 per R$ 1,000 (1.10^½ − 1)", "day_count": "DU/252",
        "spot": "D+1", "quote": "rate % p.a.; PU = Σ flows/(1 + r)^(DU/252)", "yield": "annual effective, DU/252",
        "calendar": "coupons on Jan 1 and Jul 1 (next business day)"},
     "source": "https://www.tesourotransparente.gov.br/publicacoes/metodologia-de-calculo-dos-titulos-publicos-federais-ofertados-nos-leiloes"},
    {"id": "BR-NTNB", "family": "BOND", "currency": "BRL", "name": ["NTN-B (Tesouro IPCA+ com juros)", "NTN-B (Brazil inflation-linked)"], "fields": {
        "coupon": "6 % p.a. real on the IPCA-indexed VNA, semiannual (2.956301 % per period)", "day_count": "DU/252",
        "spot": "D+1", "quote": "real rate % p.a.; cotação % of VNA, PU = VNA × cotação",
        "fixing": "VNA by IPCA index ratio, pro-rata with the projected IPCA between the 15ths",
        "calendar": "coupons on May 15/Nov 15 or Feb 15/Aug 15 by series"},
     "source": "https://www.tesourotransparente.gov.br/publicacoes/metodologia-de-calculo-dos-titulos-publicos-federais-ofertados-nos-leiloes"},
    {"id": "DE-BUND", "family": "BOND", "currency": "EUR", "name": ["Bund (Alemanha)", "German Bund"], "fields": {
        "coupon": "fixed, annual", "day_count": "ACT/ACT (ICMA)", "spot": "T+2", "quote": "clean price, % of par",
        "yield": "annual (ISMA)"},
     "source": "https://www.deutsche-finanzagentur.de/en/federal-securities/types-of-federal-securities/federal-bonds"},
    {"id": "UK-GILT", "family": "BOND", "currency": "GBP", "name": ["Gilt convencional (Reino Unido)", "UK conventional gilt"], "fields": {
        "coupon": "fixed, semiannual", "day_count": "ACT/ACT (ICMA)", "spot": "T+1",
        "quote": "clean price, £ per £100", "yield": "semiannual (DMO formula)", "settlement": "ex-dividend 7 business days before the coupon"},
     "source": "https://www.dmo.gov.uk/media/0ltleaqx/yldeqns.pdf"},
    {"id": "JP-JGB", "family": "BOND", "currency": "JPY", "name": ["JGB (Japão)", "Japanese government bond"], "fields": {
        "coupon": "fixed, semiannual", "day_count": "ACT/365F", "spot": "T+1", "quote": "clean price, ¥ per ¥100",
        "yield": "simple yield (Japanese convention); compound yield also published"},
     "source": "https://www.mof.go.jp/english/policy/jgbs/"},
]



def _e(id_, family, ccy, pt, en, source, **fields) -> dict:
    return {"id": id_, "family": family, "currency": ccy, "name": [pt, en], "fields": fields, "source": source, "checked": None}


_ISDA = "https://www.isda.org/a/7KpgE/ISDA-2021-Interest-Rate-Derivatives-Definitions.pdf"
_CME = "https://www.cmegroup.com/markets/interest-rates.html"
_EUREX = "https://www.eurex.com/ex-en/markets/int/fix/government-bonds"
ENTRIES += [
    # ---- more OIS
    _e("USD-FF-OIS", "OIS", "USD", "Swap OIS Fed funds", "USD Fed funds OIS", "https://www.newyorkfed.org/markets/reference-rates/effr",
       index="EFFR (NY Fed), compounded in arrears", fixed="ACT/360, annual", float="ACT/360, annual", spot="T+2",
       payment_lag="2 business days", calendar="New York", bdc="Modified Following"),
    _e("CAD-CORRA-OIS", "OIS", "CAD", "Swap OIS CORRA", "CAD CORRA OIS", "https://www.bankofcanada.ca/rates/interest-rates/corra/",
       index="CORRA (Bank of Canada), compounded in arrears", day_count="ACT/365F", calendar="Toronto", bdc="Modified Following"),
    _e("AUD-AONIA-OIS", "OIS", "AUD", "Swap OIS AONIA", "AUD AONIA OIS", "https://www.rba.gov.au/statistics/cash-rate/",
       index="AONIA (RBA cash rate), compounded in arrears", day_count="ACT/365F", calendar="Sydney", bdc="Modified Following"),
    _e("SGD-SORA-OIS", "OIS", "SGD", "Swap OIS SORA", "SGD SORA OIS", "https://www.mas.gov.sg/monetary-policy/sora",
       index="SORA (MAS), compounded in arrears", day_count="ACT/365F", calendar="Singapore", bdc="Modified Following"),
    _e("INR-MIBOR-OIS", "OIS", "INR", "Swap OIS MIBOR", "INR MIBOR OIS", "https://www.fbil.org.in/",
       index="FBIL overnight MIBOR, compounded", day_count="ACT/365F", calendar="Mumbai",
       note="non-deliverable offshore versions settle in USD"),
    _e("THB-THOR-OIS", "OIS", "THB", "Swap OIS THOR", "THB THOR OIS", "https://www.bot.or.th/en/financial-markets/thor.html",
       index="THOR (Bank of Thailand), compounded in arrears", day_count="ACT/365F", calendar="Bangkok"),
    _e("CLP-CAMARA-OIS", "OIS", "CLP", "Swap Cámara (ICP)", "CLP Cámara swap (ICP)", "https://www.bcentral.cl/",
       index="ICP (Índice Cámara Promedio, overnight interbank)", day_count="ACT/360",
       frequency="zero-coupon up to 18 months, semiannual beyond", calendar="Santiago"),
    _e("COP-IBR-OIS", "OIS", "COP", "Swap IBR overnight", "COP IBR OIS", "https://www.banrep.gov.co/en/ibr",
       index="IBR overnight (Banco de la República), compounded", day_count="ACT/360",
       frequency="zero-coupon up to 18 months, quarterly beyond", calendar="Bogotá"),
    # ---- IBOR / term-rate swaps
    _e("AUD-BBSW-IRS", "IRS", "AUD", "Swap BBSW", "AUD BBSW swap", "https://www.asx.com.au/connectivity-and-data/information-services/benchmarks/benchmark-rates",
       index="BBSW 3M (≤ 3 years) or 6M (> 3 years), ASX", fixed="ACT/365F, quarterly (≤ 3Y) or semiannual (> 3Y)",
       float="ACT/365F, same frequency as the index tenor", calendar="Sydney", bdc="Modified Following"),
    _e("NZD-BKBM-IRS", "IRS", "NZD", "Swap BKBM", "NZD BKBM swap", "https://www.nzfma.org/",
       index="BKBM 3M (NZFMA)", fixed="ACT/365F, semiannual", float="ACT/365F, quarterly", calendar="Wellington + Auckland"),
    _e("SEK-STIBOR-IRS", "IRS", "SEK", "Swap STIBOR 3M", "SEK STIBOR 3M swap", "https://www.swfmac.se/",
       index="STIBOR 3M", fixed="30/360, annual", float="ACT/360, quarterly", spot="T+2", calendar="Stockholm"),
    _e("NOK-NIBOR-IRS", "IRS", "NOK", "Swap NIBOR 6M", "NOK NIBOR 6M swap", "https://www.referanserenter.no/",
       index="NIBOR 6M (3M up to 1 year)", fixed="30/360, annual", float="ACT/360, semiannual", spot="T+2", calendar="Oslo"),
    _e("DKK-CIBOR-IRS", "IRS", "DKK", "Swap CIBOR 6M", "DKK CIBOR 6M swap", "https://www.finansdanmark.dk/",
       index="CIBOR 6M", fixed="30/360, annual", float="ACT/360, semiannual", spot="T+2", calendar="Copenhagen"),
    _e("PLN-WIBOR-IRS", "IRS", "PLN", "Swap WIBOR 6M", "PLN WIBOR 6M swap", "https://gpwbenchmark.pl/",
       index="WIBOR 6M (3M up to 1 year); WIRON replacement planned", fixed="ACT/ACT, annual", float="ACT/365F, semiannual",
       spot="T+2", calendar="Warsaw"),
    _e("CZK-PRIBOR-IRS", "IRS", "CZK", "Swap PRIBOR 6M", "CZK PRIBOR 6M swap", "https://www.cnb.cz/en/financial-markets/money-market/pribor/",
       index="PRIBOR 6M", fixed="ACT/360, annual", float="ACT/360, semiannual", spot="T+2", calendar="Prague"),
    _e("HUF-BUBOR-IRS", "IRS", "HUF", "Swap BUBOR 6M", "HUF BUBOR 6M swap", "https://www.mnb.hu/en/statistics",
       index="BUBOR 6M", fixed="ACT/365F, annual", float="ACT/360, semiannual", spot="T+2", calendar="Budapest"),
    _e("ZAR-JIBAR-IRS", "IRS", "ZAR", "Swap JIBAR 3M", "ZAR JIBAR 3M swap", "https://www.resbank.co.za/",
       index="JIBAR 3M (ZARONIA replacement under way)", fixed="ACT/365F, quarterly", float="ACT/365F, quarterly",
       spot="T+0", calendar="Johannesburg"),
    _e("MXN-TIIE-IRS", "IRS", "MXN", "Swap TIIE", "MXN TIIE swap", "https://www.banxico.org.mx/",
       index="TIIE 28 días (legacy) / TIIE de Fondeo compounded (new trades since 2025)",
       fixed="ACT/360, every 28 days", float="ACT/360, every 28 days", spot="T+1", calendar="Mexico City",
       note="periods of 28 days (13 per year), not calendar months"),
    _e("HKD-HIBOR-IRS", "IRS", "HKD", "Swap HIBOR 3M", "HKD HIBOR 3M swap", "https://www.hkab.org.hk/",
       index="HIBOR 3M (HKAB)", fixed="ACT/365F, quarterly", float="ACT/365F, quarterly", spot="T+0", calendar="Hong Kong"),
    _e("KRW-CD-IRS", "IRS", "KRW", "Swap CD 91 dias", "KRW CD 91-day swap", "https://www.kofiabond.or.kr/",
       index="KRW CD 91-day (KOFIA)", fixed="ACT/365F, quarterly", float="ACT/365F, quarterly", spot="T+1", calendar="Seoul"),
    _e("CNY-REPO-IRS", "IRS", "CNY", "Swap repo 7 dias (FR007)", "CNY 7-day repo swap (FR007)", "https://www.chinamoney.com.cn/english/",
       index="FR007 (7-day fixing repo rate), compounded weekly", fixed="ACT/365F, quarterly", float="ACT/365F, quarterly",
       calendar="Beijing (CFETS)"),
    # ---- inflation swaps
    _e("USD-CPI-ZCIS", "INFL", "USD", "Swap de inflação CPI-U zero cupom", "USD CPI-U zero-coupon inflation swap", _ISDA,
       index="US CPI-U NSA (BLS)", lag="3 months, daily interpolation (as for TIPS)",
       fixed="N × ((1 + K)^T − 1), one payment at maturity", float="N × (CPI(T) / CPI(0) − 1)", calendar="New York"),
    _e("EUR-HICPX-ZCIS", "INFL", "EUR", "Swap de inflação HICPxT zero cupom", "EUR HICPxT zero-coupon inflation swap", _ISDA,
       index="Euro HICP ex-tobacco NSA (Eurostat)", lag="3 months, no interpolation (monthly index)",
       fixed="N × ((1 + K)^T − 1), one payment at maturity", float="N × (HICPxT(T) / HICPxT(0) − 1)", calendar="TARGET2"),
    _e("EUR-FRCPI-ZCIS", "INFL", "EUR", "Swap de inflação França (CPI ex-tabaco)", "French CPI ex-tobacco zero-coupon swap", _ISDA,
       index="France CPI ex-tobacco (INSEE)", lag="3 months", fixed="N × ((1 + K)^T − 1)", float="N × (CPI(T) / CPI(0) − 1)",
       calendar="TARGET2"),
    _e("GBP-RPI-ZCIS", "INFL", "GBP", "Swap de inflação RPI zero cupom", "GBP RPI zero-coupon inflation swap", _ISDA,
       index="UK RPI (ONS)", lag="2 months, no interpolation", fixed="N × ((1 + K)^T − 1)", float="N × (RPI(T) / RPI(0) − 1)",
       calendar="London", note="RPI is aligned with CPIH from February 2030 (UK Statistics Authority reform)"),
    # ---- options
    _e("USD-SOFR-SWAPTION", "OPT", "USD", "Swaption SOFR", "USD SOFR swaption", _ISDA,
       underlying="USD SOFR OIS starting at expiry (spot-starting from the exercise date)", exercise="European",
       premium="currency amount, paid spot after trade date", quote="normal (bp/yr) volatility or premium; ATM strike = forward swap rate",
       settlement="physical (into the swap) or cash"),
    _e("EUR-SWAPTION", "OPT", "EUR", "Swaption EURIBOR", "EUR EURIBOR swaption", _ISDA,
       underlying="EUR EURIBOR 6M IRS (3M for 1-year underlyings)", exercise="European",
       quote="normal (bp/yr) volatility; ATM = forward swap rate", settlement="cash (collateralised cash price) or physical"),
    _e("USD-SOFR-CAPFLOOR", "OPT", "USD", "Cap / floor SOFR", "USD SOFR cap / floor", _ISDA,
       underlying="quarterly caplets on SOFR compounded in arrears over each period", day_count="ACT/360",
       quote="flat normal volatility or premium", premium="upfront"),
    _e("B3-IDI-OPT", "OPT", "BRL", "Opção sobre IDI (B3)", "B3 option on the IDI index", "https://www.b3.com.br/pt_br/produtos-e-servicos/negociacao/juros/",
       underlying="IDI index (CDI accrued since 2003, base 100,000)", exercise="European", quote="premium in index points",
       settlement="cash, financial", calendar="B3"),
    _e("B3-COPOM-OPT", "OPT", "BRL", "Opção digital de Copom (B3)", "B3 Copom digital option", "https://www.b3.com.br/pt_br/produtos-e-servicos/negociacao/juros/",
       underlying="change of the Selic target at one Copom meeting", exercise="digital: pays R$ 1.00 per contract if the decision equals the strike",
       quote="premium in R$ (≈ probability)", settlement="cash, the business day after the decision"),
    # ---- more futures
    _e("CME-SR1", "FUT", "USD", "Futuro SOFR 1 mês (CME)", "CME One-Month SOFR future", "https://www.cmegroup.com/markets/interest-rates/stirs/one-month-sofr.contractSpecs.html",
       contract="$41.67 per basis point ($5,000,000 × 1/360-day month convention)", quote="100 − arithmetic average of daily SOFR in the month",
       tick="0.0025 (nearest month), 0.005 otherwise", settlement="cash, to the month's average SOFR"),
    _e("CBOT-ZT", "FUT", "USD", "Futuro T-Note 2 anos (CBOT)", "CBOT 2-Year T-Note future", _CME,
       contract="$200,000 face; deliverable notes with 1y9m–2y left and original term ≤ 5y3m",
       quote="points and 1/32, tick 1/8 of 1/32", settlement="physical delivery; conversion factor (6 %)"),
    _e("CBOT-ZF", "FUT", "USD", "Futuro T-Note 5 anos (CBOT)", "CBOT 5-Year T-Note future", _CME,
       contract="$100,000 face; deliverable notes with ≥ 4y2m left and original term ≤ 5y3m",
       quote="points and 1/32, tick 1/4 of 1/32", settlement="physical delivery; conversion factor (6 %)"),
    _e("CBOT-TN", "FUT", "USD", "Futuro Ultra 10 anos (CBOT)", "CBOT Ultra 10-Year T-Note future", _CME,
       contract="$100,000 face; deliverable notes with 9y5m–10y left", quote="points and 1/32, tick 1/2 of 1/32",
       settlement="physical delivery; conversion factor (6 %)"),
    _e("CBOT-ZB", "FUT", "USD", "Futuro T-Bond (CBOT)", "CBOT Treasury Bond future", _CME,
       contract="$100,000 face; deliverable bonds with 15–25 years left", quote="points and 1/32, tick 1/32",
       settlement="physical delivery; conversion factor (6 %)"),
    _e("CBOT-UB", "FUT", "USD", "Futuro Ultra T-Bond (CBOT)", "CBOT Ultra Treasury Bond future", _CME,
       contract="$100,000 face; deliverable bonds with ≥ 25 years left", quote="points and 1/32, tick 1/32",
       settlement="physical delivery; conversion factor (6 %)"),
    _e("EUREX-FGBS", "FUT", "EUR", "Futuro Euro-Schatz (Eurex)", "Eurex Euro-Schatz future", _EUREX,
       contract="€100,000, 6 % notional coupon; deliverable German government debt with 1.75–2.25 years left",
       quote="percent of par", tick="0.005 (€5)", settlement="physical delivery; conversion factor"),
    _e("EUREX-FGBM", "FUT", "EUR", "Futuro Euro-Bobl (Eurex)", "Eurex Euro-Bobl future", _EUREX,
       contract="€100,000, 6 % notional coupon; deliverable 4.5–5.5 years", quote="percent of par", tick="0.01 (€10)",
       settlement="physical delivery; conversion factor"),
    _e("EUREX-FGBX", "FUT", "EUR", "Futuro Euro-Buxl (Eurex)", "Eurex Euro-Buxl future", _EUREX,
       contract="€100,000, 4 % notional coupon; deliverable 24–35 years", quote="percent of par", tick="0.02 (€20)",
       settlement="physical delivery; conversion factor"),
    _e("EUREX-FOAT", "FUT", "EUR", "Futuro Euro-OAT (Eurex)", "Eurex Euro-OAT future", _EUREX,
       contract="€100,000, 6 % notional coupon; deliverable French OATs with 8.5–10.5 years left", quote="percent of par",
       tick="0.01 (€10)", settlement="physical delivery; conversion factor"),
    _e("EUREX-FBTP", "FUT", "EUR", "Futuro Euro-BTP longo (Eurex)", "Eurex Long-Term Euro-BTP future", _EUREX,
       contract="€100,000, 6 % notional coupon; deliverable Italian BTPs with 8.5–11 years left", quote="percent of par",
       tick="0.01 (€10)", settlement="physical delivery; conversion factor"),
    _e("ICE-LONG-GILT", "FUT", "GBP", "Futuro Long Gilt (ICE)", "ICE Long Gilt future", "https://www.ice.com/products/37650330/Long-Gilt-Future",
       contract="£100,000 nominal, 4 % notional coupon; deliverable gilts with 8y9m–13y left", quote="percent of par",
       tick="0.01 (£10)", settlement="physical delivery; any business day of the delivery month (seller's choice)"),
    _e("ICE-EURIBOR3M", "FUT", "EUR", "Futuro EURIBOR 3 meses (ICE)", "ICE Three-Month EURIBOR future", "https://www.ice.com/products/38527986/Three-Month-Euribor-Futures",
       contract="€1,000,000 notional (€25 per basis point)", quote="100 − EURIBOR 3M", tick="0.005 (€12.50)",
       settlement="cash, to the EURIBOR 3M fixing two TARGET days before the third Wednesday"),
    _e("ICE-SONIA3M", "FUT", "GBP", "Futuro SONIA 3 meses (ICE)", "ICE Three-Month SONIA future", "https://www.ice.com/products/68361266/Three-Month-SONIA-Index-Futures",
       quote="100 − SONIA compounded over the IMM quarter", settlement="cash, to compounded SONIA (ACT/365F)"),
    _e("OSE-JGB10", "FUT", "JPY", "Futuro JGB 10 anos (OSE)", "OSE 10-Year JGB future", "https://www.jpx.co.jp/english/derivatives/products/jgb/jgb-futures/",
       contract="¥100 million face, 6 % standard coupon; deliverable JGBs with 7–11 years left", quote="per ¥100 face",
       tick="¥0.01 (¥10,000)", settlement="physical delivery; conversion factor"),
    _e("MX-CGB", "FUT", "CAD", "Futuro CGB 10 anos (Bourse de Montréal)", "Montréal Exchange 10-Year CGB future", "https://www.m-x.ca/en/trading/interest-rate-derivatives",
       contract="C$100,000 nominal, 6 % notional coupon; deliverable Canada bonds with 8–10.5 years left", quote="per C$100",
       tick="0.01 (C$10)", settlement="physical delivery; conversion factor"),
    _e("B3-DAP", "FUT", "BRL", "Futuro de cupom de IPCA (DAP, B3)", "B3 IPCA coupon future (DAP)", "https://www.b3.com.br/pt_br/produtos-e-servicos/negociacao/juros/",
       quote="real rate % p.a. (DU/252)", contract="PU = 100,000 / (1 + r)^(DU/252), point value updated by the IPCA",
       expiry="15th of the contract month (NTN-B months)", settlement="daily adjustment; cash at expiry", calendar="B3"),
]


def search(q: str = "", family: str = "") -> list[dict]:
    q, family = q.strip().lower(), family.strip().upper()
    out = []
    for e in ENTRIES:
        if family and e["family"] != family:
            continue
        text = " ".join([e["id"], e["currency"], *e["name"], *e["fields"].values()]).lower()
        if q and not all(w in text for w in q.split()):
            continue
        out.append({**e, "checked": e.get("checked", CHECKED)})
    return out


def h_dlib(q):
    family = (q.get("family") or "").upper()
    if family and family not in FAMILIES:
        raise ValueError(f"family: {', '.join(FAMILIES)}")
    return {"rows": search(q.get("q") or "", family), "families": {k: list(v) for k, v in FAMILIES.items()},
            "fields": {k: list(v) for k, v in FIELDS.items()}, "checked": CHECKED,
            "note": {"pt": "Termos padrão de mercado publicados pelo administrador ou bolsa; uma operação pode divergir (vale a confirmação).",
                     "en": "Market-standard terms published by the administrator or exchange; a given trade may differ (the confirmation governs)."}}


def _price(q):
    from . import irdd
    return irdd.h_price(q)


ROUTES_GET = [(r"^/api/dlib$", h_dlib), (r"^/api/dlib/price$", _price)]
