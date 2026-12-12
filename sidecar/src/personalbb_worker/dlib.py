"""DLIB: derivative and bond conventions library — the main interest-rate swaps, futures and government bonds.

Static, documented data (no network): day counts, payment frequencies, reference index and fixing, spot and payment
lags, calendars, business-day convention, contract size and tick for futures, and how the price / rate is quoted, each
with the public document it comes from. These are the market-standard terms of each product as published by the
administrator or exchange; a specific trade can deviate (the confirmation rules). `checked` is the date the entry was
last compared with its source.

GET /api/dlib?q=&family=   family: OIS, IRS, FUT, BOND; q matches the id, name, currency or any field text.
"""

CHECKED = "2026-12-12"
FAMILIES = {"OIS": ("Swaps OIS (overnight)", "Overnight index swaps"), "IRS": ("Swaps de juros (IBOR / pré)", "Interest-rate swaps"),
            "FUT": ("Futuros de juros", "Interest-rate futures"), "BOND": ("Títulos públicos", "Government bonds")}
FIELDS = {"index": ("Índice", "Index"), "fixed": ("Perna fixa", "Fixed leg"), "float": ("Perna flutuante", "Floating leg"),
          "day_count": ("Base de dias", "Day count"), "frequency": ("Frequência", "Frequency"),
          "fixing": ("Fixing / acúmulo", "Fixing / accrual"), "spot": ("Liquidação (spot)", "Spot / settlement"),
          "payment_lag": ("Defasagem de pagamento", "Payment lag"), "calendar": ("Calendário", "Calendar"),
          "bdc": ("Ajuste de dia útil", "Business-day convention"), "contract": ("Contrato", "Contract"),
          "tick": ("Variação mínima", "Tick"), "quote": ("Cotação", "Quotation"), "expiry": ("Vencimento", "Expiry"),
          "settlement": ("Ajuste / entrega", "Settlement / delivery"), "coupon": ("Cupom", "Coupon"), "yield": ("Convenção de taxa", "Yield convention")}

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


def search(q: str = "", family: str = "") -> list[dict]:
    q, family = q.strip().lower(), family.strip().upper()
    out = []
    for e in ENTRIES:
        if family and e["family"] != family:
            continue
        text = " ".join([e["id"], e["currency"], *e["name"], *e["fields"].values()]).lower()
        if q and not all(w in text for w in q.split()):
            continue
        out.append({**e, "checked": CHECKED})
    return out


def h_dlib(q):
    family = (q.get("family") or "").upper()
    if family and family not in FAMILIES:
        raise ValueError(f"family: {', '.join(FAMILIES)}")
    return {"rows": search(q.get("q") or "", family), "families": {k: list(v) for k, v in FAMILIES.items()},
            "fields": {k: list(v) for k, v in FIELDS.items()}, "checked": CHECKED,
            "note": {"pt": "Termos padrão de mercado publicados pelo administrador ou bolsa; uma operação pode divergir (vale a confirmação).",
                     "en": "Market-standard terms published by the administrator or exchange; a given trade may differ (the confirmation governs)."}}


ROUTES_GET = [(r"^/api/dlib$", h_dlib)]
