"""SCORE: explainable fundamental scores per fiscal year — Piotroski F (2000), Altman Z (1968 / Z' 1983 / Z'' 1995 /
Z''-EMS) and Beneish M (1999, 8 variables) — for B3 companies (CVM DFP) and US companies (SEC XBRL, 10-K).

Every score is shown with each component, the inputs it used (value, fiscal year and the account / XBRL concept it came
from) and a status: ok · missing (with the list of missing inputs) · not_applicable (with the reason) · undefined (a
denominator ≤ 0). User conditions: the scores respect the sector and the availability of each account; missing data
never becomes zero.

Data (read through the same layers FIN and DCF use; nothing is fetched from a provider here)
  Brazil  CVM DFP (annual, consolidated), parsed by sources/cvm.load_facts into store.fundamental_fact. Each fiscal year
          comes from the LATEST filing that reports it: the next year's DFP restates it as its comparative column
          ("PENÚLTIMO"), so a restated year uses its restated figures; otherwise its own DFP ("ÚLTIMO"), highest version.
          A field the latest filing lacks falls back to the older filing (provenance kept per field). Values in R$ (each
          account × its ESCALA_MOEDA). Accounts by fixed CVM code checked against their label (banks reuse codes for
          other lines) or found by wording where companies name their own lines (D&A, share issuance in the cash flow).
  US      SEC companyfacts (us-gaap), 10-K/20-F/40-F flows covering a full fiscal year (350–380 days) and balances at the
          fiscal-year end; per period the value of the latest filing (restatements win), concepts in priority order
          with the concept used recorded per period. Values in US$.
  Years   Fiscal years are aligned on period-end dates (the prior year is the one ending 330–400 days earlier: 52/53-week
          years drift), never on list position; a gap year leaves the year-over-year tests missing.

Piotroski F-score (Piotroski 2000, "Value Investing: The Use of Historical Financial Statement Information…")
  F1 ROA = NI_t / TA_{t−1} > 0            F2 CFO_t / TA_{t−1} > 0           F3 ΔROA = ROA_t − ROA_{t−1} > 0
  F4 ACCRUAL: CFO_t / TA_{t−1} > ROA_t    F5 ΔLEVER: LTD / average TA fell   F6 ΔLIQUID: current ratio rose
  F7 EQ_OFFER: no common equity issued    F8 ΔMARGIN: gross margin rose      F9 ΔTURN: Sales_t / TA_{t−1} rose
  NI = income from continuing operations attributable to the parent, as in the paper (Compustat IB: after minority
  interest, before discontinued items). B3: 3.11.01, minus the discontinued result (3.10) allocated pro rata to the
  parent's share of 3.11 when there is one; US: IncomeLossFromContinuingOperationsAttributableToParent, else
  NetIncomeLoss. CFO and total assets stay consolidated (NCI included), so for a group with large NCI F4 compares
  slightly different perimeters (user decision 2026-11-10: follow the paper). Beneish TATA keeps the consolidated
  continuing income (field ni). Scaling by beginning-of-year assets as in the
  paper (F1, F2 and F4 are sign tests, so only their shown ratio needs TA_{t−1}). F5: leverage unchanged at zero (no
  long-term debt either year) passes — leverage did not rise. F7: Piotroski: "EQ_OFFER equal to one if the firm did not
  issue common equity in the year preceding portfolio formation" — the signal is raising external equity (a firm that
  cannot fund itself internally). Brazil — share-issuance inflows in the financing
  section of the cash flow statement (6.03: capital increases — also net of issue costs or by the controlling
  shareholders —, share issues/subscriptions, IPO/follow-on, AFAC, stock-option exercises, treasury-share sales;
  non-controlling interests, capital put into subsidiaries, buybacks and cost lines excluded); "no issuance" (0) only
  when every positive financing line is known not to be equity (debt, leases, derivatives…); a section without lines
  or with an unclassifiable inflow leaves F7 missing. Materiality (EQ_ISSUE_MATERIALITY = 0.5%): the CVM cash flow
  reports every option exercise and treasury-share delivery to share plans as its own line, so a strict "> 0" turned
  F7 into a "has a share plan" flag (WEG failed 2023–2025 on R$3–8M, 0.02–0.05% of its R$15–23bn start-of-year
  equity); issuance up to 0.5% of book equity at the start of the year (PL_{t−1}; PL_t when the prior year is absent) is immaterial — not a capital
  raise — and passes; above it, of any kind, fails; with that equity unknown or ≤ 0 any issuance fails (the paper's
  strict rule). US — weighted average basic shares of year t vs t−1 taken from the SAME 10-K (both
  on one share basis, so splits do not trip the test), net of buybacks; a rise of up to 0.5% (employee-plan dilution)
  passes, above it fails. Score = tests passed among the tests that could be computed,
  shown as k/n with the missing tests listed; a missing test never counts as a failure.
Altman Z (variant chosen per sector and market, shown with the reason; zones of that variant)
  Z   (1968, listed manufacturers)   1.2·X1 + 1.4·X2 + 3.3·X3 + 0.6·X4m + 0.999·X5   safe > 2.99, distress < 1.81
  Z'  (1983, private firms)          0.717·X1 + 0.847·X2 + 3.107·X3 + 0.420·X4b + 0.998·X5   > 2.90, < 1.23
  Z'' (1995, non-manufacturers)      6.56·X1 + 3.26·X2 + 6.72·X3 + 1.05·X4b                  > 2.60, < 1.10
  Z''-EMS (1995, emerging markets)   3.25 + Z''                                              > 5.85, < 4.35
  X1 = (CA − CL)/TA · X2 = retained earnings/TA · X3 = EBIT/TA · X4m = market value of equity/total liabilities ·
  X4b = book equity/total liabilities · X5 = sales/TA. Default: B3 → Z''-EMS (Altman, Hartzell & Peck's model for
  emerging-market companies; book equity, no sales term, so it works across sectors and needs no share price); US
  manufacturers (SIC 2000–3999) → Z with MVE = close on or before the fiscal-year end × shares outstanding at that date
  (us-gaap CommonStockSharesOutstanding as first filed, else the 10-K cover count adjusted for splits in between); other
  US companies → Z''. Any variant can be forced (?variant=z|zp|zpp|ems); a B3 Z uses point-in-time shares (pitshares,
  known on the DFP receipt date) × the close on or before the fiscal-year end — often unavailable without a paid brapi
  history or imported COTAHIST, and then shown as missing. Brazil X2: Lei 6.404 sends each year's profit to reserves or
  dividends, so retained earnings = profit reserves (2.03.04) + retained earnings/accumulated losses (2.03.05); reserves
  capitalised into share capital leave X2 (understated).
Beneish M-score (Beneish 1999, "The Detection of Earnings Manipulation", 8-variable unweighted probit)
  M = −4.84 + 0.920·DSRI + 0.528·GMI + 0.404·AQI + 0.892·SGI + 0.115·DEPI − 0.172·SGAI + 4.679·TATA − 0.327·LVGI;
  DSRI = (REC/Sales)_t ÷ (REC/Sales)_{t−1} · GMI = GM_{t−1} ÷ GM_t · AQI = [1 − (CA+PPE)/TA]_t ÷ […]_{t−1} ·
  SGI = Sales_t ÷ Sales_{t−1} · DEPI = [D/(D+PPE)]_{t−1} ÷ [D/(D+PPE)]_t · SGAI = (SGA/Sales)_t ÷ (…)_{t−1} ·
  LVGI = [(CL+LTD)/TA]_t ÷ […]_{t−1} · TATA = (NI from continuing operations − CFO)/TA_t (the cash-flow form of total
  accruals; Beneish computed it from balance-sheet changes). Flag: M > −1.78 (Beneish 1999's cut-off for the 8-variable
  model; −2.22, often quoted, belongs to other versions). D = depreciation; CVM cash flows add back D&A together, so
  for B3 D includes amortisation (of intangibles, right-of-use assets and acquisition step-ups — "mais-valia" — on
  fixed assets and intangibles, consistent with that D&A total) but not the amortisation of debt costs, goodwill,
  amortised-cost instruments, prepaid items, contract assets/costs, inventory step-ups or tax lines.
Missing data: Altman and Beneish are linear models — with any required term missing there is no total (null), the
available components are still shown with the missing list. No index is ever replaced by a neutral 1.0 or a 0.
Sector: banks, insurers, other financials (CVM sector — the exchange B3 itself included —, a bank statement layout —
  DRE "intermediação financeira" or a balance sheet without current/non-current split —, SIC 6000–6499 / 6700–6799
  except REITs, or a 10-K without current/non-current split that reports deposits, loans, interest income or
  premiums, also when the SEC profile/SIC is unavailable) → Altman and Beneish not
  applicable (funding is raw material; no current/non-current split, no gross margin or COGS, accruals dominated by
  loans/deposits); Piotroski not applicable as a score: F1 ROA, F3 ΔROA and F7 EQ_OFFER are still computed and shown
  as information, the other six tests are marked not applicable. Utilities and real estate get caveats.

Reference implementation read for methodology (FinceptTerminal 4.5.1, EquityValuationModels.cpp) — differences found:
  ROA, ΔROA and ΔTURN on end-of-year instead of beginning-of-year assets, ΔLEVER on end-of-year instead of average
  assets; a missing long-term debt line taken as 0 (Piotroski ΔLEVER and Beneish LVGI); Beneish indices whose inputs
  are missing replaced by a neutral 1.0 (up to two per score); Altman uses whatever market cap is passed (today's) with
  statements of a past year; X5 coefficient 1.0 instead of the published 0.999 (immaterial). Formulas otherwise match.

Years   B3: the window is anchored on the newest DFP the company has filed (Jan–Mar the newest fiscal year is two
          years back), loading one more DFP so the oldest year keeps its t−2 balance.
Routes (ROUTES_GET): /api/fscore/<ticker>[?variant=auto|z|zp|zpp|ems&years=1..10&refresh=1] and
/api/fscore/<ticker>/summary. Results are cached in kv ("fscore:" namespace) for TTL seconds (ERR_TTL when a source
failed while building; a build where every CVM load failed raises SourceError, so nothing empty is cached).
side_effect_query(q, ticker) tells ai_exposure which queries start downloads/paid calls (refresh, Z on B3).
Helpers for other screens: summary(ticker) (DESC/COMP rows) and screen_metrics(cur_rows, prev_rows, prev2_rows,
sector) (SCREEN, from the DFP rows build_screen_metrics already reads).
"""

import json
import math
import re
import time
import unicodedata
from bisect import bisect_right
from datetime import date

from . import kvcache, store
from .net import now_iso

CACHE_VERSION = 3  # v2: F7 with the 0.5% materiality rule; v3: Piotroski on income attributable to the parent
TTL = 6 * 3600
ERR_TTL = 30 * 60  # a result built while a source failed
MAX_YEARS = 10
PRICE_STALE_DAYS = 10
BENEISH_CUTOFF = -1.78
EQ_ISSUE_MATERIALITY = 0.005  # F7: equity issued ≤ 0.5% of PL_{t−1} (B3) / weighted shares up ≤ 0.5% (US) is immaterial
SRC_BR = "CVM DFP (dados.cvm.gov.br)"
SRC_US = "SEC EDGAR XBRL companyfacts (10-K)"


def msg(pt: str, en: str) -> list[str]:
    return [pt, en]


def _norm(s: str | None) -> str:
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()


def _code_key(c: str):
    return [int(x) if x.isdigit() else x for x in c.split(".")]


def _num(v) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _days(a: str, b: str) -> int:
    return (date.fromisoformat(b[:10]) - date.fromisoformat(a[:10])).days


# ------------------------------------------------------------------ fields

FIELDS = {  # key: (pt, en)
    "revenue": ("Receita líquida", "Revenue"),
    "gp": ("Lucro bruto", "Gross profit"),
    "sga": ("Despesas com vendas + gerais e administrativas", "SG&A expense"),
    "ebit": ("EBIT (resultado antes do resultado financeiro e dos tributos)", "EBIT (operating income)"),
    "ni": ("Lucro líquido das operações continuadas", "Net income from continuing operations"),
    "ni_parent": ("Lucro das operações continuadas atribuível aos controladores",
                  "Income from continuing operations attributable to the parent"),
    "cfo": ("Caixa líquido das atividades operacionais", "Cash from operations"),
    "da": ("Depreciação e amortização (DFC)", "Depreciation & amortisation"),
    "ta": ("Ativo total", "Total assets"),
    "ca": ("Ativo circulante", "Current assets"),
    "cl": ("Passivo circulante", "Current liabilities"),
    "tl": ("Passivo total (circulante + não circulante)", "Total liabilities"),
    "equity": ("Patrimônio líquido consolidado", "Total equity"),
    "re": ("Lucros retidos (reservas de lucros + lucros/prejuízos acumulados)", "Retained earnings"),
    "rec": ("Contas a receber (circulante)", "Receivables (current)"),
    "ppe": ("Imobilizado líquido", "Net PP&E"),
    "ltd": ("Dívida de longo prazo", "Long-term debt"),
    "eq_issue": ("Emissão de ações no ano (DFC)", "Equity issued in the year (cash flow)"),
    "shares": ("Ações, média ponderada (10-K)", "Weighted average shares (10-K)"),
    "shares_prior": ("Ações do ano anterior, mesmo 10-K", "Prior-year shares, same 10-K"),
    "mve": ("Valor de mercado do PL no fim do exercício", "Market value of equity at fiscal year end"),
}


# ------------------------------------------------------------------ Brazil: CVM rows -> fields (pure)

# D&A add-backs in the operating section of the cash flow (6.01). Excluded: debt-cost and transaction-cost
# amortisation, goodwill (ágio), financial instruments at amortised cost, prepaid/deferred items, tax lines, fair-value
# changes, inventory step-ups, IFRS 15 contract assets/costs, provision accretion (AVP) and write-offs (baixas) that are
# not depreciation lines themselves. Labels checked against every DFP 2024 add-back line.
DA_RX = re.compile(r"deprec|amortiz|exaust|deplec")
DA_NOT = re.compile(r"emprest|financiament|debent|juros|transac|captac|titulos|premio|agio|venda|aliena|recebi|resgate"
                    r"|custo amortiz|ao custo|despesas? (antecipad|diferid)|tribut|fiscal|imposto|\bir\b|pis|cofins|credito"
                    r"|encargo|emissao|dividas?\b|valor justo|apreciac|receitas?\b|estoque|ativos? (de )?contrat|ativo contratual"
                    r"|contratos? com clientes|setorial|\bavp\b|abandono|grandes reparos|indenizac|remensurac"
                    r"|^(?!.*deprec).*\bbaixas?\b")
# Share issuance in the financing section (6.03): capital increases (also when net of issue costs or made by the
# controlling shareholders), share issues/subscriptions/IPOs, AFAC, stock-option exercises and treasury-share sales —
# anything that puts new or reissued common shares in other hands for cash, as Compustat's "sale of common stock"
# Piotroski used. Not issuance: lines that are themselves costs, buybacks, capital put into or raised by subsidiaries /
# associates, and non-controlling interests. Labels checked against every positive 6.03 line of DFP 2024.
ISSUE_RX = re.compile(r"aumento d[eo] (reserva de )?capital|emiss\w* de (novas )?acoes|acoes emitidas|novas acoes"
                      r"|integraliza\w* d[eo] capital|capital (social )?integralizado|subscri\w* d[eo] (capital|acoes)"
                      r"|aportes? d[eo] capital|oferta (publica )?(primaria )?de acoes|follow.?on|\bipo\b|ingresso de capital"
                      r"|\bafac\b|futuro aumento de capital|exercicio d[eo] (plano de )?opc|opcoes? de (compra de )?acoes exercid"
                      r"|stock option|acoes exercidas|tesouraria|novos acionistas")
ISSUE_NOT = re.compile(r"nao.?controlador|minoritari|participacao de terceiros|recompra|aquisic"
                       r"|(?<!opcao de )(?<!opcoes de )compras? de acoes|^[^a-z]*(custos?|gastos?|despesas?"
                       r"|pagamentos?)\b|\b(em|de|da|das|na|nas|pelas?|para) (controladas?|coligadas?|subsidiarias?|investidas?"
                       r"|joint)\b|debent|\bscps?\b|fidc")
# Positive financing lines that are certainly not common-equity issuance (debt, leases, derivatives, related-party
# loans, receivables sales, NCI, discontinued operations, FX effects…). A positive line matching neither this nor
# ISSUE_RX leaves the issuance test unknown — it could hide an issue — instead of being read as "no issuance".
NOT_EQUITY_RX = re.compile(
    r"emprest|meprest|financ|debent|capt|capit?ac|mutuo|partes relacionadas|ligadas|intragrupo|derivativ|swap|hedge"
    r"|instrumento|termo|titulo|\bnotas?\b|notes|bonds?\b|perpetuo|cedula|\bccb\b|\bcri\b|\bcra\b|letras?|dividas?\b"
    r"|arrendament|leasing|direito de uso|cessao|cessoes|recebiveis|creditorio|risco sacado|fornecedor|forfait|vendor"
    r"|floor plan|cambi|variac|repasse|finame|bndes|subvenc|incentivo|deposito|cauc|vinculad|restrito|fundo|garantia"
    r"|fianca|margem|aplicac|resgate|liquidac|juros|rendimento|dividend|nao.?controlador|minoritari|participacao de terceiros"
    r"|\bscps?\b|fidc|cotas|descontinuad|mantidas? para venda|combinacao de negocios|incorporac|parcelament|tribut|obrigac"
    r"|passivo|contas a pagar|debito|receita diferida|compromisso|ajustes? de avaliacao|transferencia|recompra|aquisic"
    r"|amortiz|pagamento|emprestado|tomad|obtid|capatac|dinheiro de terceiros"
    r"|\b(em|de|da|das|na|nas|pelas?|para) (controladas?|coligadas?|subsidiarias?|investidas?|joint)\b")
FIN_SECTORS = ("banco", "intermediacao financeira", "segurad", "previdencia", "arrendamento mercantil", "credito imobiliario",
               "securitizacao", "factoring", "capitalizacao", "bolsas de valores", "sociedades de credito",
               "credito e financiamento")
UTIL_SECTORS = ("energia eletrica", "saneamento")
REAL_ESTATE_SECTORS = ("construcao civil", "imobiliar", "imoveis")
# CVM's SETOR_ATIV, with its abbreviations ("Emp. Adm. Part. - Máqs., Equip., Veíc. e Peças")
MFG_SECTORS = ("maquinas", "maqs", "equip", "veic", "metalurgia", "siderurgia", "textil", "petroquimic", "papel e celulose",
               "alimentos", "bebidas", "fumo", "farmaceutic", "brinquedos", "embalage", "eletroeletronic", "eletroelet",
               "material de transporte", "quimic", "calcados", "industria")


def stmt_map(rows: list[dict], ordem: str | None = None) -> dict[str, dict[str, tuple[float | None, str]]]:
    """{statement: {code: (value in currency units, label)}} from CVM fact rows (statement, cd_conta, ds_conta, value,
    escala; ordem/dt_ini optional). ESCALA_MOEDA MIL → ×1000. Flows keep the longest period per account (DFP has one)."""
    best: dict[tuple, tuple] = {}
    for r in rows:
        if ordem is not None and r.get("ordem") != ordem:
            continue
        code = r.get("cd_conta") or ""
        if not code or code.startswith("3.99"):
            continue
        v = _num(r.get("value"))
        if v is not None and (r.get("escala") or "").strip().upper() == "MIL":
            v *= 1000.0
        k = (r.get("statement"), code)
        start = r.get("dt_ini") or ""
        cur = best.get(k)
        if cur is None or (start and (not cur[0] or start < cur[0])):
            best[k] = (start, v, r.get("ds_conta") or "")
    out: dict[str, dict] = {}
    for (st, code), (_, v, label) in best.items():
        out.setdefault(st, {})[code] = (v, label)
    return out


def _coded(st: dict, code: str, *needles: str, avoid: tuple = ()) -> tuple[float | None, str | None]:
    """A fixed CVM account, checked against its label."""
    x = st.get(code)
    if not x:
        return None, None
    n = _norm(x[1])
    if not any(nd in n for nd in needles) or any(a in n for a in avoid):
        return None, None
    return x[0], f"{code} {x[1]}"


def _labelled(st: dict, depth: int, *needles: str, parent: str | None = None) -> tuple[float | None, str | None, str | None]:
    """First account at `depth` (under `parent`) whose label holds every needle: (value, "code label", code)."""
    for code in sorted(st, key=_code_key):
        if code.count(".") + 1 != depth or (parent and not code.startswith(parent + ".")):
            continue
        if all(nd in _norm(st[code][1]) for nd in needles):
            return st[code][0], f"{code} {st[code][1]}", code
    return None, None, None


def _match(st: dict, prefix: str, rx: re.Pattern, not_rx: re.Pattern | None = None, sign: int = 0) -> tuple[float | None, list[str]]:
    """Sum of the outermost accounts under `prefix` whose label matches rx (and not not_rx); sign>0 keeps inflows only."""
    picked: list[str] = []
    total = 0.0
    for code in sorted(st, key=_code_key):
        if not code.startswith(prefix + ".") or any(code.startswith(p + ".") for p in picked):
            continue
        v, label = st[code]
        n = _norm(label)
        if v is None or not rx.search(n) or (not_rx and not_rx.search(n)):
            continue
        if (sign > 0 and v < 0) or (sign < 0 and v > 0):
            continue
        picked.append(code)
        total += v
    return (total, [f"{c} {st[c][1]}" for c in picked]) if picked else (None, [])


def _equity_issue(dfc: dict) -> tuple[float | None, str | None]:
    """Common shares issued for cash in the year, from the financing section (6.03): (amount, where). The sum of the
    issuance inflows when there are any. 0.0 only when the section is reported and every positive line in it is known
    not to be an equity issue (a reported "no issuance"); None — unknown, never imputed — when there is no financing
    section, a section total without lines, or a positive line that cannot be classified (the reason is returned)."""
    total = dfc.get("6.03")
    if not total:
        return None, None
    iss, iss_src = _match(dfc, "6.03", ISSUE_RX, ISSUE_NOT, sign=1)
    if iss is not None:
        return iss, " + ".join(iss_src)
    codes = [c for c in dfc if c.startswith("6.03.")]
    leaves = [c for c in codes if not any(o.startswith(c + ".") for o in codes)]
    if not leaves:
        if total[0] == 0:
            return 0.0, "6.03 — fluxo de financiamento zerado (sem emissão de ações)"
        return None, "6.03 — total sem linhas detalhadas: não dá para saber se houve emissão de ações"
    unknown = []
    for c in sorted(leaves, key=_code_key):
        v, label = dfc[c]
        n = _norm(label)
        if v is None or v <= 0 or ISSUE_NOT.search(n) or NOT_EQUITY_RX.search(n):
            continue
        unknown.append(f"{c} {label}")
    if unknown:
        return None, f"6.03 — entradas não classificadas (podem incluir emissão de ações): {'; '.join(unknown[:4])}"
    return 0.0, "6.03 — nenhuma linha de emissão de ações no fluxo de financiamento (todas as entradas classificadas)"


def _br_ni_parent(dre: dict, ni_cont: float | None, ni_src: str | None) -> tuple[float | None, str | None]:
    """Income from continuing operations attributable to the parent (Piotroski's NI: Compustat IB is after minority
    interest and before discontinued items). CVM's DRE has continuing income only consolidated (3.09) and the parent's
    share only for the whole result (3.11.01), so: 3.11.01 when there is no discontinued result (3.10 absent or 0);
    otherwise 3.11.01 − 3.10 × (3.11.01 / 3.11) — the discontinued result allocated in the proportion of the total
    result, stated in the source; None (with the reason) when that allocation is undefined. Without a parent/NCI split
    the consolidated continuing income is used only when no non-controlling line is reported."""
    tot, s_tot, tot_code = _labelled(dre, 2, "consolidado do periodo")
    par = s_par = None
    nci_reported = False
    if tot_code:
        for code in sorted(dre, key=_code_key):
            if not code.startswith(tot_code + ".") or code.count(".") != 2:
                continue
            n = _norm(dre[code][1])
            if "nao control" in n or "minorit" in n:
                nci_reported = nci_reported or bool(dre[code][0])
            elif "controladora" in n and par is None:
                par, s_par = dre[code][0], f"{code} {dre[code][1]}"
    if par is None:
        if not nci_reported and ni_cont is not None:
            return ni_cont, f"{ni_src} (sem parcela de não controladores informada / no non-controlling share reported)"
        return None, "DRE sem lucro atribuído aos controladores / no income attributable to the parent in the DRE"
    disc, s_disc, _ = _labelled(dre, 2, "descontinuad")
    if not disc:
        return par, s_par
    share = par / tot if tot else None
    if share is None or not 0 <= share <= 2:
        return None, (f"{s_disc}: resultado descontinuado não alocável aos controladores (participação {share!r}) / "
                      "discontinued result cannot be allocated to the parent")
    return par - disc * share, (f"{s_par} − {s_disc} × {s_par.split(' ', 1)[0]}/{s_tot.split(' ', 1)[0]} "
                                "(descontinuadas na proporção do resultado / discontinued allocated pro rata)")


def br_fields(st: dict) -> tuple[dict, dict, dict]:
    """Score fields of one CVM column: (values, sources, layout flags). Expenses as positive numbers."""
    dre, bpa, bpp, dfc = (st.get(k) or {} for k in ("DRE", "BPA", "BPP", "DFC_MI"))
    vals: dict[str, float | None] = {}
    src: dict[str, str] = {}

    def put(key, v, where):
        vals[key] = v
        if v is not None and where:
            src[key] = where

    put("revenue", *_coded(dre, "3.01", "receita"))
    put("gp", *_coded(dre, "3.03", "bruto"))
    sell, s1 = _coded(dre, "3.04.01", "vendas")
    gna, s2 = _coded(dre, "3.04.02", "administrativ")
    put("sga", abs(sell) + abs(gna) if sell is not None and gna is not None else None, f"{s1} + {s2}" if s1 and s2 else None)
    ebit, s, _ = _labelled(dre, 2, "antes do resultado financeiro")
    put("ebit", ebit, s)
    ni, s, _ = _labelled(dre, 2, "liquido", "operacoes continuadas")
    if ni is None:
        ni, s, _ = _labelled(dre, 2, "consolidado do periodo")
    put("ni", ni, s)
    par, par_src = _br_ni_parent(dre, ni, s)
    put("ni_parent", par, par_src)
    if par is None and par_src:
        src["ni_parent"] = par_src  # why it is unknown, shown with the missing input
    put("cfo", *_coded(dfc, "6.01", "operaciona"))
    da, das = _match(dfc, "6.01", DA_RX, DA_NOT)
    put("da", abs(da) if da is not None else None, " + ".join(das))
    put("ta", *_coded(bpa, "1", "ativo"))
    put("ca", *_coded(bpa, "1.01", "circulante", avoid=("nao circulante",)))
    put("rec", *_coded(bpa, "1.01.03", "receber"))
    put("ppe", *_coded(bpa, "1.02.03", "imobilizad"))
    cl, s_cl = _coded(bpp, "2.01", "circulante", avoid=("nao circulante",))
    put("cl", cl, s_cl)
    ncl, s_ncl = _coded(bpp, "2.02", "nao circulante")
    put("tl", cl + ncl if cl is not None and ncl is not None else None, f"{s_cl} + {s_ncl}" if s_cl and s_ncl else None)
    put("ltd", *_coded(bpp, "2.02.01", "emprest", "financ"))
    eq, s_eq, eq_code = _labelled(bpp, 2, "patrimonio liquido")
    put("equity", eq, s_eq)
    res, s_res, _ = _labelled(bpp, 3, "reservas de lucro", parent=eq_code) if eq_code else (None, None, None)
    acc = s_acc = None
    if eq_code:
        for code in sorted(bpp, key=_code_key):
            if code.startswith(eq_code + ".") and code.count(".") == 2:
                n = _norm(bpp[code][1])
                if "lucros acumulados" in n or "prejuizos acumulados" in n or "lucros/prejuizos acumulados" in n:
                    acc, s_acc = bpp[code][0], f"{code} {bpp[code][1]}"
                    break
    parts = [x for x in (res, acc) if x is not None]
    put("re", sum(parts) if parts else None, " + ".join(x for x in (s_res, s_acc) if x))
    iss, iss_where = _equity_issue(dfc)
    put("eq_issue", iss, iss_where)
    if iss is None and iss_where:
        src["eq_issue"] = iss_where  # why it is unknown, shown with the missing input
    ca_label = _norm((bpa.get("1.01") or (None, ""))[1])
    layout = {"bank": "intermediacao financeira" in _norm((dre.get("3.01") or (None, ""))[1])
              or (bool(bpa.get("1")) and bool(bpa.get("1.01")) and "circulante" not in ca_label)}
    return vals, src, layout


def fy_label(end: str) -> str:
    return f"FY {end[:4]}" if end[5:7] == "12" else f"FY {end[:4]} ({end[5:7]}/{end[:4]})"


RESTATE_KEYS = ("revenue", "ni", "ni_parent", "ta", "equity", "cfo")


def br_periods(filings: list[dict]) -> list[dict]:
    """Fiscal years (oldest first) from CVM DFP filings [{dt_refer, versao, available_at, rows}] (latest version of each
    filing). Each year comes from the newest filing reporting it (its own DFP as ÚLTIMO, or a later DFP's comparative
    PENÚLTIMO column); a field that filing lacks falls back to older ones (per-field provenance)."""
    cands: dict[str, list[dict]] = {}
    for f in filings:
        rows = f["rows"]
        for ordem in ("ÚLTIMO", "PENÚLTIMO"):
            rs = [r for r in rows if r.get("ordem") == ordem]
            if not rs:
                continue
            if ordem == "ÚLTIMO":
                end = f["dt_refer"]
            else:
                ends = [r["dt_fim"] for r in rs if r.get("statement") in ("BPA", "BPP") and r.get("dt_fim")] or \
                       [r["dt_fim"] for r in rs if r.get("dt_fim")]
                if not ends:
                    continue
                end = max(ends)
                if end >= f["dt_refer"]:
                    continue
            vals, src, layout = br_fields(stmt_map(rs))
            cands.setdefault(end, []).append({"filing": f["dt_refer"], "versao": f["versao"], "available_at": f.get("available_at"),
                                              "ordem": ordem, "vals": vals, "src": src, "layout": layout})
    out = []
    for end in sorted(cands):
        cs = sorted(cands[end], key=lambda c: (c["filing"], c["versao"]), reverse=True)
        newest = cs[0]
        own = next((c for c in cs if c["ordem"] == "ÚLTIMO"), None)
        values, src, origin = {}, {}, {}
        for k in FIELDS:
            for c in cs:
                if c["vals"].get(k) is not None:
                    values[k] = c["vals"][k]
                    src[k] = c["src"].get(k)
                    if c is not newest:
                        origin[k] = f"DFP {c['filing'][:4]} v{c['versao']}"
                    break
            else:
                values[k] = None
                why = next((c["src"][k] for c in cs if c["src"].get(k)), None)
                if why:
                    src[k] = why  # the reason it is unknown (e.g. unclassified financing inflows)
        restated = []
        if own is not None and own is not newest:
            for k in RESTATE_KEYS:
                a, b = own["vals"].get(k), newest["vals"].get(k)
                if a is not None and b is not None and abs(a - b) > 0.005 * max(abs(a), abs(b), 1.0):
                    restated.append(k)
        if all(values.get(k) is None for k in ("ta", "revenue", "ni")):
            continue
        out.append({
            "end": end, "label": fy_label(end), "fy": int(end[:4]), "values": values, "src": src, "origin": origin,
            "filing": {"doc": "DFP", "year": int(newest["filing"][:4]), "dt_refer": newest["filing"], "versao": newest["versao"],
                       "available_at": newest["available_at"], "comparative": newest["ordem"] == "PENÚLTIMO"},
            "own_filing": {"versao": own["versao"], "available_at": own["available_at"]} if own else None,
            "restated": restated, "layout": {"bank": any(c["layout"]["bank"] for c in cs)},
        })
    return out


# ------------------------------------------------------------------ sector

def classify_br(sector: str | None, layout_bank: bool) -> dict:
    n = _norm(sector)
    caveats = [msg("Lucros retidos (X2): pela Lei 6.404 o lucro do ano vai para reservas ou dividendos, então usamos "
                   "reservas de lucros + lucros/prejuízos acumulados; reservas capitalizadas no capital social deixam o X2 "
                   "subestimado.",
                   "Retained earnings (X2): under Lei 6.404 each year's profit goes to reserves or dividends, so profit "
                   "reserves + retained earnings/accumulated losses are used; reserves capitalised into share capital leave "
                   "X2 understated.")]
    if any(k in n for k in FIN_SECTORS) or layout_bank:
        reason = (msg(f"setor CVM: {sector}", f"CVM sector: {sector}") if any(k in n for k in FIN_SECTORS)
                  else msg("demonstrações no formato de instituição financeira (DRE de intermediação financeira ou balanço sem "
                           "circulante/não circulante)",
                           "statements in a financial-institution layout (financial-intermediation income statement or a "
                           "balance sheet without current/non-current split)"))
        return {"kind": "financial", "financial": True, "reason": reason, "manufacturer": False, "label": sector, "caveats": []}
    if "emp. adm. part" in n or "emp adm part" in n:
        caveats.append(msg("Holding (Emp. Adm. Part.): scores sobre o consolidado.", "Holding company: scores use the "
                           "consolidated statements."))
    if any(k in n for k in UTIL_SECTORS):
        caveats.append(msg("Concessionária regulada: ativos de concessão/contrato (ICPC 01, IFRS 15) e retorno regulado deixam "
                           "X1, X3 e o giro baixos por natureza, e o AQI do Beneish trata ativos de contrato como 'moles' — "
                           "compare com pares do setor.",
                           "Regulated utility: concession/contract assets (ICPC 01, IFRS 15) and regulated returns keep X1, X3 "
                           "and turnover low by nature, and Beneish's AQI treats contract assets as 'soft' — compare with "
                           "sector peers."))
        kind = "utility"
    elif any(k in n for k in REAL_ESTATE_SECTORS):
        caveats.append(msg("Incorporação/imobiliário: terrenos e unidades em estoque no circulante e receita por % de conclusão "
                           "(POC) inflam X1 e distorcem DSRI/AQI; propriedades a valor justo movem o lucro.",
                           "Real estate: land and units in inventory (current assets) and percentage-of-completion revenue "
                           "inflate X1 and distort DSRI/AQI; investment property at fair value moves earnings."))
        kind = "real_estate"
    elif any(k in n for k in MFG_SECTORS):
        kind = "manufacturer"
    else:
        kind = "other"
    return {"kind": kind, "financial": False, "reason": None, "manufacturer": kind == "manufacturer", "label": sector,
            "caveats": caveats}


def classify_us(sic, description: str | None, layout_bank: bool = False) -> dict:
    """layout_bank: the 10-K balance sheet has no current/non-current split and reports bank or insurance lines
    (deposits, loans, interest income, premiums) — the fallback when the SIC code is unknown or not financial."""
    s = int(sic) if str(sic or "").strip().isdigit() else None
    label = f"SIC {s} ({description})" if s is not None else (description or None)
    caveats = []
    if s is not None and (6000 <= s <= 6499 or (6700 <= s <= 6799 and s != 6798)):
        return {"kind": "financial", "financial": True, "reason": msg(f"setor financeiro: {label}", f"financial sector: {label}"),
                "manufacturer": False, "label": label, "caveats": [], "sic": s}
    if layout_bank:
        return {"kind": "financial", "financial": True, "manufacturer": False, "label": label, "caveats": [], "sic": s,
                "reason": msg("balanço no formato de banco/seguradora (sem circulante/não circulante, com depósitos, "
                              "empréstimos, receita de juros ou prêmios)" + (f"; {label}" if label else "; SIC desconhecido"),
                              "bank/insurer balance-sheet layout (no current/non-current split; deposits, loans, interest "
                              "income or premiums)" + (f"; {label}" if label else "; SIC unknown"))}
    if s is not None and (6500 <= s <= 6553 or s == 6798):
        kind = "real_estate"
        caveats.append(msg("Imobiliário/REIT: ativos imobiliários a custo depreciado e alavancagem estrutural; compare com pares.",
                           "Real estate/REIT: property at depreciated cost and structural leverage; compare with peers."))
    elif s is not None and 4900 <= s <= 4999:
        kind = "utility"
        caveats.append(msg("Concessionária regulada: retorno regulado e ativos de longa vida deixam X1, X3 e o giro baixos por "
                           "natureza; compare com pares.",
                           "Regulated utility: regulated returns and long-lived assets keep X1, X3 and turnover low by nature; "
                           "compare with peers."))
    elif s is not None and 2000 <= s <= 3999:
        kind = "manufacturer"
    else:
        kind = "other"
    return {"kind": kind, "financial": False, "reason": None, "manufacturer": kind == "manufacturer", "label": label,
            "caveats": caveats, "sic": s}


# ------------------------------------------------------------------ Altman variants

VARIANTS = {
    "z": {"name": "Z (1968)", "const": 0.0, "coef": {"x1": 1.2, "x2": 1.4, "x3": 3.3, "x4": 0.6, "x5": 0.999}, "x4": "mve",
          "zones": (1.81, 2.99), "paper": "Altman (1968), Journal of Finance 23(4)"},
    "zp": {"name": "Z' (1983)", "const": 0.0, "coef": {"x1": 0.717, "x2": 0.847, "x3": 3.107, "x4": 0.420, "x5": 0.998},
           "x4": "book", "zones": (1.23, 2.90), "paper": "Altman (1983), Corporate Financial Distress (private firms)"},
    "zpp": {"name": "Z'' (1995)", "const": 0.0, "coef": {"x1": 6.56, "x2": 3.26, "x3": 6.72, "x4": 1.05}, "x4": "book",
            "zones": (1.10, 2.60), "paper": "Altman, Hartzell & Peck (1995), non-manufacturers"},
    "ems": {"name": "Z''-EMS (1995)", "const": 3.25, "coef": {"x1": 6.56, "x2": 3.26, "x3": 6.72, "x4": 1.05}, "x4": "book",
            "zones": (4.35, 5.85), "paper": "Altman, Hartzell & Peck (1995), emerging-market corporates (+3.25)"},
}


def choose_variant(market: str, sector: dict, override: str | None = None) -> dict:
    v = (override or "auto").lower()
    if v not in ("auto", *VARIANTS):
        raise ValueError(f"variant deve ser auto, {', '.join(VARIANTS)} / variant must be auto, {', '.join(VARIANTS)}")
    if v != "auto":
        auto = choose_variant(market, sector)["id"]
        return {"id": v, "forced": True, "auto": auto,
                "reason": msg(f"Variante escolhida pelo usuário (a automática seria {VARIANTS[auto]['name']}).",
                              f"Variant chosen by the user (automatic would be {VARIANTS[auto]['name']}).")}
    if market == "BR":
        why = ("indústria listada no Brasil" if sector.get("manufacturer") else "empresa brasileira não industrial/serviços")
        why_en = ("listed Brazilian manufacturer" if sector.get("manufacturer") else "Brazilian non-manufacturer/services company")
        return {"id": "ems", "forced": False, "auto": "ems",
                "reason": msg(f"{why}: Z''-EMS, o modelo de Altman para empresas de mercados emergentes (estimado com "
                              "emissores do México/Brasil): sem o termo vendas/ativo, que varia por setor, e com PL contábil, "
                              "sem depender de cotação; constante 3,25 calibra 0 ≈ rating D.",
                              f"{why_en}: Z''-EMS, Altman's model for emerging-market companies: no sales/assets term (it "
                              "varies by industry) and book equity, so no share price is needed; the 3.25 constant calibrates "
                              "0 ≈ a D rating.")}
    if sector.get("manufacturer"):
        return {"id": "z", "forced": False, "auto": "z",
                "reason": msg("Indústria listada nos EUA (SIC 2000–3999): Z original de 1968, estimado com indústrias "
                              "listadas; X4 usa o valor de mercado no fim do exercício.",
                              "Listed US manufacturer (SIC 2000–3999): the original 1968 Z, estimated on listed "
                              "manufacturers; X4 uses the market value at fiscal year end.")}
    return {"id": "zpp", "forced": False, "auto": "zpp",
            "reason": msg("Empresa americana não industrial: Z'' (1995), sem o termo vendas/ativo (varia por setor) e com PL "
                          "contábil.",
                          "US non-manufacturer: Z'' (1995), without the sales/assets term (it varies by industry) and with "
                          "book equity.")}


def zone(z: float | None, variant: str) -> str | None:
    if z is None:
        return None
    lo, hi = VARIANTS[variant]["zones"]
    return "safe" if z > hi else "distress" if z < lo else "grey"


# ------------------------------------------------------------------ components (pure)

class _Ctx:
    """Collects the inputs and missing fields of one component."""

    def __init__(self, periods: dict[str, dict | None], names: dict[str, str]):
        self.periods = periods  # role ("t", "t-1", "t-2") -> period or None
        self.names = names      # role -> label shown when the period itself is missing
        self.inputs: list[dict] = []
        self.missing: list[dict] = []
        self.undefined: list[str] = []

    def get(self, field: str, role: str = "t", required: bool = True):
        p = self.periods.get(role)
        if p is None:
            if required:
                self.missing.append({"field": field, "period": self.names[role], "role": role, "no_statement": True})
            return None
        v = p["values"].get(field)
        self.inputs.append({"field": field, "period": p["label"], "end": p["end"], "role": role, "value": v,
                            "account": p["src"].get(field), "origin": (p.get("origin") or {}).get(field)})
        if v is None and required:
            self.missing.append({"field": field, "period": p["label"], "role": role})
        return v

    def positive(self, x, what_pt: str, what_en: str):
        """A denominator: None when missing, flagged undefined when ≤ 0."""
        if x is None:
            return None
        if x <= 0:
            self.undefined.append(f"{what_pt} ≤ 0|{what_en} ≤ 0")
            return None
        return x


def _component(key: str, label: list[str], formula: str, ctx: _Ctx | None, value=None, passed=None, coef=None,
               status: str | None = None, reason: list[str] | None = None, note: list[str] | None = None,
               unit: str = "x", test: bool = False) -> dict:
    """One test / term. unit (for display): pct (fraction shown in %), dpct (difference of fractions, in p.p.),
    x (ratio or index), money (currency units)."""
    if status is None:
        status = "missing" if ctx and ctx.missing else "undefined" if ctx and ctx.undefined else "ok"
    if status != "ok":
        value = None  # no value from partial inputs
    out = {"key": key, "label": label, "formula": formula, "value": value, "unit": unit, "status": status,
           "missing": ctx.missing if ctx else [], "inputs": ctx.inputs if ctx else []}
    if ctx and ctx.undefined:
        out["undefined"] = [msg(*u.split("|")) for u in ctx.undefined]
    if test:
        out["pass"] = passed if status == "ok" else None
    if coef is not None:
        out["coef"] = coef
        out["contrib"] = coef * value if status == "ok" and value is not None else None
    if reason:
        out["reason"] = reason
    if note:
        out["note"] = note
    return out


def _div(a, b):
    return a / b if a is not None and b not in (None, 0) else None


def _pct(x: float, lang: str) -> str:
    """0.00163 -> '0,16%' (pt) / '0.16%' (en); two decimals, enough to show a 0.5% threshold."""
    s = f"{x * 100:.2f}%"
    return s.replace(".", ",") if lang == "pt" else s


def _mi(v: float, lang: str) -> str:
    """Currency units in millions: 4261000 -> '4,3 mi' (pt) / '4.3M' (en)."""
    s = f"{v / 1e6:,.1f}"
    return s.replace(",", "_").replace(".", ",").replace("_", ".") + " mi" if lang == "pt" else s + "M"


FIN_NA = msg("não se aplica a instituições financeiras (captação é matéria-prima; sem circulante, margem bruta ou giro "
             "comparáveis)",
             "not applicable to financial institutions (funding is raw material; no comparable current split, gross "
             "margin or turnover)")


def piotroski(c: dict, p: dict | None, pp: dict | None, market: str, financial: bool = False, labels: dict | None = None) -> dict:
    """The nine tests for fiscal year c (p = prior year, pp = the year before it; None when absent)."""
    roles = {"t": c, "t-1": p, "t-2": pp}
    names = labels or {"t": c["label"], "t-1": f"FY {c['fy'] - 1}", "t-2": f"FY {c['fy'] - 2}"}
    tests = []

    def ctx():
        return _Ctx(roles, names)

    def na(key, pt, en, formula):
        tests.append(_component(key, msg(pt, en), formula, None, status="not_applicable", reason=FIN_NA, test=True))

    # F1 ROA > 0
    x = ctx()
    ni = x.get("ni_parent")
    ta1 = x.get("ta", "t-1", required=False)
    tests.append(_component("f1_roa", msg("ROA > 0", "ROA > 0"), "LL_t / AT_{t−1} > 0", x,
                            value=_div(ni, ta1) if ta1 and ta1 > 0 else None, passed=ni > 0 if ni is not None else None,
                            unit="pct", test=True,
                            note=msg("teste de sinal: decide pelo lucro; o ROA aparece quando há o ativo do ano anterior",
                                     "sign test: decided by net income; ROA shown when prior-year assets exist")))
    # F2 CFO > 0
    if financial:
        na("f2_cfo", "Caixa operacional > 0", "Operating cash flow > 0", "FCO_t / AT_{t−1} > 0")
    else:
        x = ctx()
        cfo = x.get("cfo")
        ta1 = x.get("ta", "t-1", required=False)
        tests.append(_component("f2_cfo", msg("Caixa operacional > 0", "Operating cash flow > 0"), "FCO_t / AT_{t−1} > 0", x,
                                value=_div(cfo, ta1) if ta1 and ta1 > 0 else None, passed=cfo > 0 if cfo is not None else None,
                                unit="pct", test=True))
    # F3 ΔROA > 0
    x = ctx()
    ni, ta1 = x.get("ni_parent"), x.positive(x.get("ta", "t-1"), "ativo total t−1", "total assets t−1")
    ni1, ta2 = x.get("ni_parent", "t-1"), x.positive(x.get("ta", "t-2"), "ativo total t−2", "total assets t−2")
    roa, roa1 = _div(ni, ta1), _div(ni1, ta2)
    d = roa - roa1 if roa is not None and roa1 is not None else None
    tests.append(_component("f3_droa", msg("ROA subiu", "ROA improved"), "LL_t/AT_{t−1} − LL_{t−1}/AT_{t−2} > 0", x,
                            value=d, passed=d > 0 if d is not None else None, unit="dpct", test=True))
    # F4 accruals: CFO > NI
    if financial:
        na("f4_accrual", "Caixa operacional > lucro", "Cash flow > net income", "FCO_t/AT_{t−1} > LL_t/AT_{t−1}")
    else:
        x = ctx()
        cfo, ni = x.get("cfo"), x.get("ni_parent")
        ta1 = x.get("ta", "t-1", required=False)
        acc =_div(ni - cfo, ta1) if ni is not None and cfo is not None and ta1 and ta1 > 0 else None
        tests.append(_component("f4_accrual", msg("Caixa operacional > lucro", "Cash flow > net income"),
                                "FCO_t/AT_{t−1} > LL_t/AT_{t−1}  ⇔  FCO_t > LL_t", x, value=acc,
                                passed=cfo > ni if cfo is not None and ni is not None else None, unit="pct", test=True,
                                note=msg("valor = acréscimos (LL − FCO)/AT_{t−1}; negativo é bom",
                                         "value = accruals (NI − CFO)/TA_{t−1}; negative is good")))
    # F5 ΔLEVER
    if financial:
        na("f5_lever", "Alavancagem caiu", "Leverage fell", "DLP_t/AT médio_t < DLP_{t−1}/AT médio_{t−1}")
    else:
        x = ctx()
        l0, l1 = x.get("ltd"), x.get("ltd", "t-1")
        a0, a1, a2 = x.get("ta"), x.get("ta", "t-1"), x.get("ta", "t-2")
        avg0 = x.positive((a0 + a1) / 2 if a0 is not None and a1 is not None else None, "ativo médio t", "average assets t")
        avg1 = x.positive((a1 + a2) / 2 if a1 is not None and a2 is not None else None, "ativo médio t−1", "average assets t−1")
        lev0, lev1 = _div(l0, avg0), _div(l1, avg1)
        d = lev0 - lev1 if lev0 is not None and lev1 is not None else None
        both_zero = l0 == 0 and l1 == 0
        tests.append(_component("f5_lever", msg("Alavancagem caiu", "Leverage fell"), "DLP_t/AT médio_t < DLP_{t−1}/AT médio_{t−1}", x,
                                value=d, passed=(d < 0 or both_zero) if d is not None else None, unit="dpct", test=True,
                                note=msg("sem dívida de longo prazo nos dois anos conta como 'não subiu'",
                                         "no long-term debt in either year counts as 'did not rise'") if both_zero else None))
    # F6 ΔLIQUID
    if financial:
        na("f6_liquid", "Liquidez corrente subiu", "Current ratio rose", "AC_t/PC_t > AC_{t−1}/PC_{t−1}")
    else:
        x = ctx()
        ca0, cl0 = x.get("ca"), x.positive(x.get("cl"), "passivo circulante t", "current liabilities t")
        ca1, cl1 = x.get("ca", "t-1"), x.positive(x.get("cl", "t-1"), "passivo circulante t−1", "current liabilities t−1")
        r0, r1 = _div(ca0, cl0), _div(ca1, cl1)
        d = r0 - r1 if r0 is not None and r1 is not None else None
        tests.append(_component("f6_liquid", msg("Liquidez corrente subiu", "Current ratio rose"), "AC_t/PC_t > AC_{t−1}/PC_{t−1}", x,
                                value=d, passed=d > 0 if d is not None else None, unit="x", test=True))
    # F7 EQ_OFFER — immaterial issuance (≤ EQ_ISSUE_MATERIALITY) is not a capital raise (see the module docstring)
    x = ctx()
    lim_pt, lim_en = _pct(EQ_ISSUE_MATERIALITY, "pt"), _pct(EQ_ISSUE_MATERIALITY, "en")
    if market == "BR":
        iss = x.get("eq_issue")
        why = c["src"].get("eq_issue") if iss is None else None
        note = None
        if why:
            passed = None
            note = msg(f"sem resposta segura, então ausente (não zero): {why}",
                       f"no safe answer, so missing (not zero) — CVM financing section: {why}")
        elif iss is None or iss <= 0:
            passed = True if iss is not None else None
        else:
            base, base_lbl = x.get("equity", "t-1", required=False), names["t-1"]
            if base is None:
                base, base_lbl = x.get("equity", required=False), names["t"]
            if base is not None and base > 0:
                share = iss / base
                passed = share <= EQ_ISSUE_MATERIALITY
                amt = f"R$ {_mi(iss, 'pt')} = {_pct(share, 'pt')} do PL de {base_lbl}", f"R$ {_mi(iss, 'en')} = {_pct(share, 'en')} of {base_lbl} equity"
                note = (msg(f"{amt[0]} — até {lim_pt}: imaterial (exercício de opções, ações em tesouraria entregues a planos, "
                            "ajustes), não é captação de capital; conta como sem emissão",
                            f"{amt[1]} — up to {lim_en}: immaterial (option exercises, treasury shares delivered to share "
                            "plans, adjustments), not a capital raise; counts as no issuance") if passed else
                        msg(f"{amt[0]} — acima de {lim_pt}: emissão de ações", f"{amt[1]} — above {lim_en}: equity issued"))
            else:
                passed = False
                note = msg(f"PL do início do ano indisponível ou ≤ 0: qualquer emissão reprova (sem limite de {lim_pt})",
                           f"start-of-year equity unknown or ≤ 0: any issuance fails (no {lim_en} allowance)")
        tests.append(_component("f7_eqoffer", msg("Sem emissão de ações", "No equity issued"),
                                f"emissão de ações no DFC (6.03) ≤ {lim_pt} do PL_{{t−1}}", x, value=iss,
                                passed=passed, unit="money", test=True, note=note))
    else:
        s0, s1 = x.get("shares"), x.get("shares_prior")
        d = _div(s0 - s1, s1) if s0 is not None and s1 is not None and s1 > 0 else None
        passed = (d <= EQ_ISSUE_MATERIALITY if d is not None
                  else s0 <= s1 if s0 is not None and s1 is not None else None)
        note = msg(f"ações médias +{_pct(d, 'pt')} — até {lim_pt}: diluição imaterial (planos de ações), conta como sem emissão",
                   f"weighted shares +{_pct(d, 'en')} — up to {lim_en}: immaterial (share-plan) dilution, counts as no "
                   "issuance") if d is not None and 0 < d <= EQ_ISSUE_MATERIALITY else None
        tests.append(_component("f7_eqoffer", msg("Sem emissão de ações", "No equity issued"),
                                f"ações médias_t ≤ ações médias_{{t−1}} × (1 + {lim_pt}) (mesmo 10-K)", x, value=d,
                                passed=passed, unit="pct", test=True, note=note))
    # F8 ΔMARGIN
    if financial:
        na("f8_margin", "Margem bruta subiu", "Gross margin rose", "LB_t/R_t > LB_{t−1}/R_{t−1}")
    else:
        x = ctx()
        g0, r0 = x.get("gp"), x.positive(x.get("revenue"), "receita t", "revenue t")
        g1, r1 = x.get("gp", "t-1"), x.positive(x.get("revenue", "t-1"), "receita t−1", "revenue t−1")
        m0, m1 = _div(g0, r0), _div(g1, r1)
        d = m0 - m1 if m0 is not None and m1 is not None else None
        tests.append(_component("f8_margin", msg("Margem bruta subiu", "Gross margin rose"), "LB_t/R_t > LB_{t−1}/R_{t−1}", x,
                                value=d, passed=d > 0 if d is not None else None, unit="dpct", test=True))
    # F9 ΔTURN
    if financial:
        na("f9_turn", "Giro do ativo subiu", "Asset turnover rose", "R_t/AT_{t−1} > R_{t−1}/AT_{t−2}")
    else:
        x = ctx()
        r0, a1 = x.get("revenue"), x.positive(x.get("ta", "t-1"), "ativo total t−1", "total assets t−1")
        r1, a2 = x.get("revenue", "t-1"), x.positive(x.get("ta", "t-2"), "ativo total t−2", "total assets t−2")
        t0, t1 = _div(r0, a1), _div(r1, a2)
        d = t0 - t1 if t0 is not None and t1 is not None else None
        tests.append(_component("f9_turn", msg("Giro do ativo subiu", "Asset turnover rose"), "R_t/AT_{t−1} > R_{t−1}/AT_{t−2}", x,
                                value=d, passed=d > 0 if d is not None else None, unit="x", test=True))
    ok = [t for t in tests if t["status"] == "ok"]
    gaps = [t["key"] for t in tests if t["status"] in ("missing", "undefined")]
    passed = sum(1 for t in ok if t["pass"])
    if financial:
        return {"score": None, "max": None, "available": len(ok), "missing_tests": gaps, "status": "not_applicable",
                "reason": FIN_NA, "info_score": passed, "info_max": len(ok), "tests": tests}
    return {"score": passed if ok else None, "max": len(ok), "available": len(ok), "missing_tests": gaps,
            "status": "no_data" if not ok else "ok" if len(ok) == 9 else "partial", "tests": tests}


def altman(c: dict, variant: str, financial: bool = False, sector_reason: list[str] | None = None) -> dict:
    spec = VARIANTS[variant]
    if financial:
        return {"z": None, "zone": None, "variant": variant, "status": "not_applicable", "missing": [], "components": [],
                "reason": msg("Altman Z não se aplica a bancos, seguradoras e outras financeiras: o modelo mede solvência de "
                              "empresas operacionais (capital de giro, EBIT sobre ativo), e o passivo de uma financeira é sua "
                              "matéria-prima." + (f" ({sector_reason[0]})" if sector_reason else ""),
                              "Altman Z does not apply to banks, insurers and other financials: it measures the solvency of "
                              "operating companies (working capital, EBIT over assets), and a financial's liabilities are its "
                              "raw material." + (f" ({sector_reason[1]})" if sector_reason else ""))}
    roles = {"t": c}
    names = {"t": c["label"]}
    comps = []
    coef = spec["coef"]

    x = _Ctx(roles, names)
    ca, cl, ta = x.get("ca"), x.get("cl"), x.positive(x.get("ta"), "ativo total", "total assets")
    comps.append(_component("x1", msg("Capital de giro / ativo", "Working capital / assets"), "(AC − PC) / AT", x,
                            value=_div(ca - cl, ta) if ca is not None and cl is not None else None, coef=coef["x1"]))
    x = _Ctx(roles, names)
    re_, ta = x.get("re"), x.positive(x.get("ta"), "ativo total", "total assets")
    comps.append(_component("x2", msg("Lucros retidos / ativo", "Retained earnings / assets"), "LR / AT", x,
                            value=_div(re_, ta), coef=coef["x2"]))
    x = _Ctx(roles, names)
    ebit, ta = x.get("ebit"), x.positive(x.get("ta"), "ativo total", "total assets")
    comps.append(_component("x3", msg("EBIT / ativo", "EBIT / assets"), "EBIT / AT", x, value=_div(ebit, ta), coef=coef["x3"]))
    x = _Ctx(roles, names)
    if spec["x4"] == "mve":
        mve = x.get("mve")
        tl = x.positive(x.get("tl"), "passivo total", "total liabilities")
        comps.append(_component("x4", msg("Valor de mercado do PL / passivo total", "Market value of equity / total liabilities"),
                                "VM / PT", x, value=_div(mve, tl), coef=coef["x4"],
                                note=(c.get("mve_info") or {}).get("note")))
    else:
        eq = x.get("equity")
        tl = x.positive(x.get("tl"), "passivo total", "total liabilities")
        comps.append(_component("x4", msg("PL contábil / passivo total", "Book equity / total liabilities"), "PL / PT", x,
                                value=_div(eq, tl), coef=coef["x4"]))
    if "x5" in coef:
        x = _Ctx(roles, names)
        rev, ta = x.get("revenue"), x.positive(x.get("ta"), "ativo total", "total assets")
        comps.append(_component("x5", msg("Vendas / ativo", "Sales / assets"), "R / AT", x, value=_div(rev, ta), coef=coef["x5"]))
    missing = [m for k in comps for m in k["missing"]]
    bad = [k["key"] for k in comps if k["status"] != "ok"]
    z = spec["const"] + sum(k["contrib"] for k in comps) if not bad else None
    return {"z": z, "zone": zone(z, variant), "variant": variant, "status": "ok" if not bad else "missing" if missing else "undefined",
            "missing": missing, "missing_components": bad, "const": spec["const"], "components": comps,
            "mve": c.get("mve_info") if spec["x4"] == "mve" else None}


BENEISH_COEF = {"dsri": 0.920, "gmi": 0.528, "aqi": 0.404, "sgi": 0.892, "depi": 0.115, "sgai": -0.172, "tata": 4.679,
                "lvgi": -0.327}
BENEISH_CONST = -4.84


def beneish(c: dict, p: dict | None, financial: bool = False, labels: dict | None = None) -> dict:
    if financial:
        return {"m": None, "flag": None, "status": "not_applicable", "missing": [], "components": [],
                "reason": msg("Beneish M não se aplica a financeiras: recebíveis, margem bruta, imobilizado e acréscimos de uma "
                              "instituição financeira não têm o significado do modelo (estimado com empresas não financeiras).",
                              "Beneish M does not apply to financials: receivables, gross margin, PP&E and accruals of a "
                              "financial institution do not mean what the model (estimated on non-financial firms) assumes.")}
    roles = {"t": c, "t-1": p}
    names = labels or {"t": c["label"], "t-1": f"FY {c['fy'] - 1}"}
    comps = []

    def add(key, pt, en, formula, x, value):
        comps.append(_component(key, msg(pt, en), formula, x, value=value, coef=BENEISH_COEF[key]))

    x = _Ctx(roles, names)
    r0, s0 = x.get("rec"), x.positive(x.get("revenue"), "receita t", "revenue t")
    r1, s1 = x.get("rec", "t-1"), x.positive(x.get("revenue", "t-1"), "receita t−1", "revenue t−1")
    q1 = x.positive(_div(r1, s1), "recebíveis/receita t−1", "receivables/revenue t−1")
    add("dsri", "Dias de recebíveis (DSRI)", "Days' sales in receivables (DSRI)", "(Rec_t/R_t) ÷ (Rec_{t−1}/R_{t−1})", x,
        _div(_div(r0, s0), q1))
    x = _Ctx(roles, names)
    g0, s0 = x.get("gp"), x.positive(x.get("revenue"), "receita t", "revenue t")
    g1, s1 = x.get("gp", "t-1"), x.positive(x.get("revenue", "t-1"), "receita t−1", "revenue t−1")
    m0 = x.positive(_div(g0, s0), "margem bruta t", "gross margin t")
    add("gmi", "Margem bruta (GMI)", "Gross margin (GMI)", "MB_{t−1} ÷ MB_t", x, _div(_div(g1, s1), m0))
    x = _Ctx(roles, names)
    ca0, pp0, ta0 = x.get("ca"), x.get("ppe"), x.positive(x.get("ta"), "ativo total t", "total assets t")
    ca1, pp1, ta1 = x.get("ca", "t-1"), x.get("ppe", "t-1"), x.positive(x.get("ta", "t-1"), "ativo total t−1", "total assets t−1")
    aq0 = 1 - (ca0 + pp0) / ta0 if None not in (ca0, pp0, ta0) else None
    aq1 = 1 - (ca1 + pp1) / ta1 if None not in (ca1, pp1, ta1) else None
    aq1 = x.positive(aq1, "qualidade do ativo t−1", "asset quality t−1")
    add("aqi", "Qualidade do ativo (AQI)", "Asset quality (AQI)", "[1 − (AC+Imob)/AT]_t ÷ [1 − (AC+Imob)/AT]_{t−1}", x, _div(aq0, aq1))
    x = _Ctx(roles, names)
    s0, s1 = x.get("revenue"), x.positive(x.get("revenue", "t-1"), "receita t−1", "revenue t−1")
    add("sgi", "Crescimento da receita (SGI)", "Sales growth (SGI)", "R_t ÷ R_{t−1}", x, _div(s0, s1))
    x = _Ctx(roles, names)
    d0, pp0 = x.get("da"), x.get("ppe")
    d1, pp1 = x.get("da", "t-1"), x.get("ppe", "t-1")
    rate0 = x.positive(_div(d0, d0 + pp0) if d0 is not None and pp0 is not None else None, "taxa de depreciação t", "depreciation rate t")
    rate1 = _div(d1, d1 + pp1) if d1 is not None and pp1 is not None else None
    add("depi", "Depreciação (DEPI)", "Depreciation (DEPI)", "[D/(D+Imob)]_{t−1} ÷ [D/(D+Imob)]_t", x, _div(rate1, rate0))
    x = _Ctx(roles, names)
    a0, s0 = x.get("sga"), x.positive(x.get("revenue"), "receita t", "revenue t")
    a1, s1 = x.get("sga", "t-1"), x.positive(x.get("revenue", "t-1"), "receita t−1", "revenue t−1")
    q1 = x.positive(_div(a1, s1), "despesas VGA/receita t−1", "SG&A/revenue t−1")
    add("sgai", "Despesas de vendas, gerais e adm. (SGAI)", "SG&A (SGAI)", "(VGA_t/R_t) ÷ (VGA_{t−1}/R_{t−1})", x, _div(_div(a0, s0), q1))
    x = _Ctx(roles, names)
    ni, cfo, ta0 = x.get("ni"), x.get("cfo"), x.positive(x.get("ta"), "ativo total t", "total assets t")
    add("tata", "Acréscimos totais / ativo (TATA)", "Total accruals / assets (TATA)", "(LL contínuo_t − FCO_t) ÷ AT_t", x,
        _div(ni - cfo, ta0) if ni is not None and cfo is not None else None)
    x = _Ctx(roles, names)
    cl0, l0, ta0 = x.get("cl"), x.get("ltd"), x.positive(x.get("ta"), "ativo total t", "total assets t")
    cl1, l1, ta1 = x.get("cl", "t-1"), x.get("ltd", "t-1"), x.positive(x.get("ta", "t-1"), "ativo total t−1", "total assets t−1")
    lv1 = x.positive(_div(cl1 + l1, ta1) if cl1 is not None and l1 is not None else None, "alavancagem t−1", "leverage t−1")
    add("lvgi", "Alavancagem (LVGI)", "Leverage (LVGI)", "[(PC+DLP)/AT]_t ÷ [(PC+DLP)/AT]_{t−1}", x,
        _div(_div(cl0 + l0, ta0) if cl0 is not None and l0 is not None else None, lv1))
    missing = [m for k in comps for m in k["missing"]]
    bad = [k["key"] for k in comps if k["status"] != "ok"]
    m = BENEISH_CONST + sum(k["contrib"] for k in comps) if not bad else None
    return {"m": m, "flag": (m > BENEISH_CUTOFF) if m is not None else None, "cutoff": BENEISH_CUTOFF, "const": BENEISH_CONST,
            "status": "ok" if not bad else "missing" if missing else "undefined", "missing": missing,
            "missing_components": bad, "components": comps}


def _prior(periods: list[dict], p: dict | None) -> dict | None:
    """The fiscal year ending 330–400 days before p (52/53-week years drift)."""
    if p is None:
        return None
    best = None
    for q in periods:
        gap = _days(q["end"], p["end"])
        if 330 <= gap <= 400 and (best is None or abs(gap - 365) < abs(_days(best["end"], p["end"]) - 365)):
            best = q
    return best


def score_years(periods: list[dict], market: str, sector: dict, variant: str, years: int = MAX_YEARS) -> list[dict]:
    """Scores of the newest `years` fiscal years (newest first). periods: oldest first, each with values/src/label."""
    out = []
    fin = bool(sector.get("financial"))
    for c in sorted(periods, key=lambda q: q["end"], reverse=True)[:years]:
        p = _prior(periods, c)
        pp = _prior(periods, p)
        labels = {"t": c["label"], "t-1": p["label"] if p else f"FY {c['fy'] - 1}",
                  "t-2": pp["label"] if pp else f"FY {c['fy'] - 2}"}
        out.append({"fy": c["fy"], "label": c["label"], "end": c["end"], "prior_end": p["end"] if p else None,
                    "filing": c.get("filing"), "restated": c.get("restated") or [],
                    "piotroski": piotroski(c, p, pp, market, fin, labels),
                    "altman": altman(c, variant, fin, sector.get("reason")),
                    "beneish": beneish(c, p, fin, labels)})
    return out


# ------------------------------------------------------------------ data loading (Brazil)

def _br_filings(cd: str) -> list[dict]:
    rows = store.rows("SELECT dt_refer, MAX(versao) AS versao FROM fundamental_fact WHERE cd_cvm=? AND doc='DFP' "
                      "GROUP BY dt_refer ORDER BY dt_refer", (cd,))
    out = []
    for v in rows:
        facts = store.rows("SELECT statement, ordem, dt_ini, dt_fim, cd_conta, ds_conta, value, escala, available_at "
                           "FROM fundamental_fact WHERE cd_cvm=? AND doc='DFP' AND dt_refer=? AND versao=?",
                           (cd, v["dt_refer"], v["versao"]))
        out.append({"dt_refer": v["dt_refer"], "versao": int(v["versao"]), "rows": facts,
                    "available_at": next((f["available_at"] for f in facts if f.get("available_at")), None)})
    return out


def _br_window(load, read, years: int, today: date | None = None) -> tuple[list[dict], dict]:
    """Fiscal-year periods for `years` scores, anchored on the newest DFP the company has actually filed: from
    January until the DFPs arrive (about late March) the newest fiscal year is two years back, and its t−2 balance
    must still be loaded. load(year) loads one DFP (raises on failure), read() -> br_periods of what is stored.
    Returns (periods of the newest year and the years + 1 before it, oldest first; {"DFP y": error})."""
    today = today or date.today()
    last = today.year - 1
    errors: dict[str, str] = {}
    tried: set[int] = set()

    def load_years(ys):
        for y in ys:
            if y in tried:
                continue
            tried.add(y)
            try:
                load(y)
            except Exception as e:  # noqa: BLE001 — a missing year leaves its tests missing, not the page
                if y <= last:
                    errors[f"DFP {y}"] = str(e)

    # `years` scores need years + 1 DFPs: DFP y also carries y − 1 (comparative), the t−2 balance of the oldest year.
    load_years(range(last - years, last + 2))
    periods = read()
    newest = max((p["fy"] for p in periods), default=None)
    if newest is not None and newest < last:  # this year's DFP not filed yet: one more year back for the oldest t−2
        load_years(range(newest - years, last - years))
        periods = read()
        newest = max((p["fy"] for p in periods), default=newest)
    if newest is not None:
        periods = [p for p in periods if p["fy"] >= newest - years - 1]
        if today.month <= 4:  # DFPs are due by the end of March: until then a year not published yet is no error
            for y in [y for y in tried if y > newest]:
                errors.pop(f"DFP {y}", None)
    return periods, errors


def _br_data(ticker: str, years: int) -> dict:
    from . import app, fixtures
    from .net import SourceError
    from .sources import cvm
    sec = app.resolve(ticker)
    if sec.get("source") == fixtures.SOURCE:
        raise LookupError("SCORE precisa de demonstrações reais (DEMO3 é fictício) / SCORE needs real financial statements (DEMO3 is fictitious)")
    app._need_cvm(sec)
    cd = cvm._norm_cvm(sec["cd_cvm"])
    periods, errors = _br_window(lambda y: cvm.load_facts(cd, "DFP", y), lambda: br_periods(_br_filings(cd)), years)
    if not periods and errors:
        # nothing to show because CVM failed (not because the company has no DFP): no 6-hour cache of an empty page —
        # kvcache keeps serving an older copy (stale) or the panel shows the error
        raise SourceError("CVM DFP", f"indisponível para {ticker.upper()} — " + "; ".join(f"{k}: {v}" for k, v in errors.items())[:400])
    co = cvm.company(cd) or {}
    layout_bank = bool(periods and periods[-1]["layout"]["bank"])
    sector = classify_br(co.get("sector"), layout_bank)
    return {"ticker": ticker.upper(), "market": "BR", "cd_cvm": cd, "name": sec.get("name") or co.get("trade_name") or co.get("name"),
            "id": f"CVM {cd}", "currency": "BRL", "sector": sector, "periods": periods, "errors": errors,
            "source": SRC_BR, "cnpj": sec.get("cnpj") or co.get("cnpj")}


def _close_on(bars: list[dict], day: str) -> dict | None:
    ds = [b["date"] for b in bars]
    i = bisect_right(ds, day) - 1
    while i >= 0 and not bars[i].get("close"):
        i -= 1
    if i < 0 or _days(bars[i]["date"], day) > PRICE_STALE_DAYS:
        return None
    return bars[i]


def _pit_close(b: dict, cotahist_source: str) -> tuple[float, bool]:
    """(close, as_traded) for pitshares.market_cap. A COTAHIST bar is the as-traded price of that day: since C08
    app.h_prices restates COTAHIST to current shares and keeps the traded price in close_raw, so close_raw wins when
    present (else the bar is still raw). Other bars (brapi) are in current units: as_traded False."""
    if b.get("source") == cotahist_source:
        raw = _num(b.get("close_raw"))
        return (raw if raw and raw > 0 else b["close"]), True
    return b["close"], False


def _br_mve(data: dict) -> None:
    """Market value at each fiscal year end for the original Z: pitshares point-in-time shares (known on the DFP receipt
    date) × the class closes on or before the year end (brapi history / imported COTAHIST, as pitshares pairs them)."""
    from . import app, pitshares
    from .sources import cotahist
    periods = data["periods"]
    if not periods:
        return
    notes = pitshares.ensure(range(min(p["fy"] for p in periods) - 1, max(p["fy"] for p in periods) + 2), fundamentals=False)
    book = pitshares.pit()
    cd = data["cd_cvm"]
    tickers = sorted({e["ticker"] for e in book.by_cd.get(cd, [])})
    bars: dict[str, list] = {}
    for t in tickers:
        try:
            bars[t] = [b for b in app.h_prices({}, t)["bars"] if b.get("close")]
        except Exception:  # noqa: BLE001 — that class has no price: the other class (or none) is used
            bars[t] = []
    events = {t: pitshares.events_of(t) for t in tickers if bars.get(t)}
    for p in periods:
        day = p["end"]
        cutoff = (p.get("own_filing") or {}).get("available_at") or (p.get("filing") or {}).get("available_at") or day

        used: dict[str, str] = {}

        def price_of(x, day=day, used=used):
            b = _close_on(bars.get(x) or [], day)
            if b:
                used[x] = f"{x} {b['date']} ({b.get('source')})"
            if not b:
                return None
            close, as_traded = _pit_close(b, cotahist.SOURCE)
            return close, events.get(x), as_traded
        sig = book.signals(cd, cutoff[:10], day, price_of)
        closes = ", ".join(used[k] for k in sorted(used)) or day
        if not sig:
            p["values"]["mve"] = None
            p["mve_info"] = {"value": None, "date": day, "note": msg(
                f"sem valor de mercado em {day}: sem cotação até {PRICE_STALE_DAYS} dias antes (histórico brapi pago ou COTAHIST "
                "importado) ou sem contagem de ações conhecida na data",
                f"no market value on {day}: no close within {PRICE_STALE_DAYS} days before (paid brapi history or imported "
                "COTAHIST) or no share count known on that date")}
            continue
        sh = sig["shares"]
        p["values"]["mve"] = sig["mcap"]
        p["src"]["mve"] = f"ações {sh['doc']} {sh['dt_refer']} (v{sh['versao']}) × fechamento {closes}"
        p["mve_info"] = {"value": sig["mcap"], "date": day, "shares_doc": sh["doc"], "shares_date": sh["dt_refer"],
                         "closes": sorted(used.values()), "approx": sig.get("approx") or [], "note": msg(
                             f"VM = ações em circulação por classe ({sh['doc']} {sh['dt_refer']}, conhecidas em {cutoff[:10]}) × "
                             f"fechamento de {closes}" + (f"; aproximações: {', '.join(sig['approx'])}" if sig.get("approx") else ""),
                             f"MVE = shares outstanding per class ({sh['doc']} {sh['dt_refer']}, known on {cutoff[:10]}) × close of "
                             f"{closes}" + (f"; approximations: {', '.join(sig['approx'])}" if sig.get("approx") else ""))}
    if notes:
        data["errors"]["pitshares"] = "; ".join(notes[:3])


# ------------------------------------------------------------------ data loading (US)

US_CONCEPTS = {  # field: (concepts in priority order, kind)
    "revenue": (["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet",
                 "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueGoodsNet"], "flow"),
    "gp": (["GrossProfit"], "flow"),
    "cogs": (["CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold"], "flow"),
    "sga": (["SellingGeneralAndAdministrativeExpense"], "flow"),
    "sm": (["SellingAndMarketingExpense"], "flow"),
    "ga": (["GeneralAndAdministrativeExpense"], "flow"),
    "ebit": (["OperatingIncomeLoss"], "flow"),
    "ni": (["IncomeLossFromContinuingOperations", "NetIncomeLoss", "ProfitLoss"], "flow"),
    # Piotroski's NI (Compustat IB: after minority interest, before discontinued items); NetIncomeLoss is the parent's
    # share including discontinued operations — the fallback when the continuing-operations concept is not tagged
    "ni_parent": (["IncomeLossFromContinuingOperationsAttributableToParent", "NetIncomeLoss"], "flow"),
    "cfo": (["NetCashProvidedByUsedInOperatingActivities", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"], "flow"),
    "da": (["DepreciationDepletionAndAmortization", "DepreciationAndAmortization", "DepreciationAmortizationAndAccretionNet",
            "Depreciation"], "flow"),
    "ta": (["Assets"], "inst"),
    "ca": (["AssetsCurrent"], "inst"),
    "cl": (["LiabilitiesCurrent"], "inst"),
    "tl": (["Liabilities"], "inst"),
    "le": (["LiabilitiesAndStockholdersEquity"], "inst"),
    "equity": (["StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest", "StockholdersEquity"], "inst"),
    "re": (["RetainedEarningsAccumulatedDeficit"], "inst"),
    "rec": (["AccountsReceivableNetCurrent", "ReceivablesNetCurrent"], "inst"),
    "ppe": (["PropertyPlantAndEquipmentNet",
             "PropertyPlantAndEquipmentAndFinanceLeaseRightOfUseAssetAfterAccumulatedDepreciationAndAmortization"], "inst"),
    "ltd": (["LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations"], "inst"),
    "ltd_total": (["LongTermDebt"], "inst"),
    "ltd_cur": (["LongTermDebtCurrent"], "inst"),
}


def _us_series(gaap: dict, concepts: list[str], kind: str, idx: dict) -> dict[str, tuple[dict, str]]:
    """{end: (point, concept)} — the first concept in priority order reporting each period end."""
    from .sources import edgar
    out: dict[str, tuple[dict, str]] = {}
    lo, hi = (350, 380) if kind == "flow" else (0, 0)
    for c in concepts:
        pts, _ = edgar._points(gaap, [c], "USD", edgar.ANNUAL_FORMS, lo, hi, idx)
        for end, pt in pts.items():
            out.setdefault(end, (pt, c))
    return out


US_BANK_CONCEPTS = ("Deposits", "InterestAndDividendIncomeOperating", "LoansAndLeasesReceivableNetReportedAmount",
                    "PremiumsEarnedNet", "LiabilityForFuturePolicyBenefits", "PolicyholderBenefitsAndClaimsIncurredNet")


def _reports(gaap: dict, concept: str, end: str) -> bool:
    units = (gaap.get(concept) or {}).get("units") or {}
    return any(f.get("end") == end and f.get("val") is not None for f in units.get("USD") or [])


def _same_filing_shares(gaap: dict, end: str, prior_end: str) -> tuple[float, float, str] | None:
    """(shares_t, shares_{t−1}, accession) of weighted average basic shares from the latest annual filing that reports
    both years — one share basis, so a split restates both."""
    from .sources import edgar
    vals = (((gaap.get("WeightedAverageNumberOfSharesOutstandingBasic") or {}).get("units") or {}).get("shares")) or []
    by_acc: dict[str, dict] = {}
    for f in vals:
        if f.get("form") not in edgar.ANNUAL_FORMS or not f.get("start") or f["end"] not in (end, prior_end):
            continue
        if not 350 <= _days(f["start"], f["end"]) <= 380:
            continue
        by_acc.setdefault(f.get("accn") or "", {"filed": f.get("filed") or ""})[f["end"]] = f["val"]
    both = [(a, d) for a, d in by_acc.items() if end in d and prior_end in d]
    if not both:
        return None
    acc, d = max(both, key=lambda x: x[1]["filed"])
    return float(d[end]), float(d[prior_end]), acc


def us_periods(gaap: dict, idx: dict) -> list[dict]:
    raw = {k: _us_series(gaap, cs, kind, idx) for k, (cs, kind) in US_CONCEPTS.items()}
    ends = sorted(set(raw["revenue"]) | set(raw["ni"]) | set(raw["cfo"]))
    out = []
    for end in ends:
        vals, src, filed, first = {}, {}, [], []
        for k in raw:
            hit = raw[k].get(end)
            vals[k] = float(hit[0]["value"]) if hit else None
            if hit:
                src[k] = f"us-gaap:{hit[1]}"
                filed.append(hit[0]["filed"])
                first.append(hit[0]["first_filed"])
        if vals["gp"] is None and vals["revenue"] is not None and vals["cogs"] is not None:
            vals["gp"] = vals["revenue"] - vals["cogs"]
            src["gp"] = f"{src['revenue']} − {src['cogs']}"
        if vals["sga"] is None and vals["sm"] is not None and vals["ga"] is not None:
            vals["sga"] = vals["sm"] + vals["ga"]
            src["sga"] = f"{src['sm']} + {src['ga']}"
        if vals["tl"] is None and vals["le"] is not None and vals["equity"] is not None and \
                src.get("equity", "").endswith("IncludingPortionAttributableToNoncontrollingInterest"):
            vals["tl"] = vals["le"] - vals["equity"]
            src["tl"] = f"{src['le']} − {src['equity']}"
        if vals["ltd"] is None and vals["ltd_total"] is not None and vals["ltd_cur"] is not None:
            vals["ltd"] = vals["ltd_total"] - vals["ltd_cur"]
            src["ltd"] = f"{src['ltd_total']} − {src['ltd_cur']}"
        for k in ("cogs", "sm", "ga", "le", "ltd_total", "ltd_cur"):
            vals.pop(k, None)
            src.pop(k, None)
        if vals.get("da") is not None:
            vals["da"] = abs(vals["da"])
        for k in ("sga",):
            if vals.get(k) is not None:
                vals[k] = abs(vals[k])
        pts = [raw[k][end][0] for k in ("revenue", "ni", "cfo") if end in raw[k]]
        fy = next((pt.get("fy") for pt in pts if pt.get("fy")), None) or int(end[:4])
        restated = [k for k in RESTATE_KEYS if raw.get(k, {}).get(end) and raw[k][end][0].get("restated")]
        vals.setdefault("eq_issue", None)
        vals.setdefault("shares", None)
        vals.setdefault("shares_prior", None)
        vals.setdefault("mve", None)
        bank = vals["ca"] is None and vals["cl"] is None and any(_reports(gaap, c, end) for c in US_BANK_CONCEPTS)
        out.append({"end": end, "label": f"FY {fy}", "fy": int(fy), "values": vals, "src": src, "origin": {},
                    "filing": {"doc": "10-K", "available_at": min(first) if first else None,
                               "latest_filed": max(filed) if filed else None},
                    "restated": restated, "layout": {"bank": bank}})
    # one fiscal-year label per period: a fiscal year label repeated (a 10-K/A, a change of year end) keeps the newest end
    seen: dict[int, dict] = {}
    for p in out:
        if p["fy"] in seen:
            p["label"] = f"FY {p['fy']} ({p['end']})"
        seen[p["fy"]] = p
    for p in out:  # EQ_OFFER shares: year t and t−1 from the same 10-K
        prior = _prior(out, p)
        if prior:
            got = _same_filing_shares(gaap, p["end"], prior["end"])
            if got:
                p["values"]["shares"], p["values"]["shares_prior"] = got[0], got[1]
                p["src"]["shares"] = p["src"]["shares_prior"] = f"us-gaap:WeightedAverageNumberOfSharesOutstandingBasic ({got[2]})"
    return out


def _us_mve(data: dict, gaap: dict, dei: dict, route) -> None:
    """MVE at each fiscal year end: close on or before it × shares outstanding at that date (CommonStockSharesOutstanding
    as first filed for that balance date; else the 10-K cover count, restated to the year-end share basis for splits)."""
    from . import markets
    from .sources import tiingo
    try:
        bars = [b for b in markets.prices(route)["bars"] if b.get("close")]
    except Exception as e:  # noqa: BLE001
        bars = []
        data["errors"]["prices"] = str(e)
    splits = sorted((d, e["split_factor"]) for d, e in tiingo.extras(route.id).items()
                    if e.get("split_factor") and abs(e["split_factor"] - 1) > 1e-9)
    cso = (((gaap.get("CommonStockSharesOutstanding") or {}).get("units") or {}).get("shares")) or []
    cover = (((dei.get("EntityCommonStockSharesOutstanding") or {}).get("units") or {}).get("shares")) or []
    for p in data["periods"]:
        end = p["end"]
        b = _close_on(bars, end)
        sh = sorted((f for f in cso if f.get("end") == end and f.get("filed")), key=lambda f: f["filed"])
        shares = date_sh = how = None
        if sh:
            shares, date_sh, how = float(sh[0]["val"]), end, "us-gaap:CommonStockSharesOutstanding"
        else:
            cv = sorted((f for f in cover if f.get("form") in ("10-K", "10-K/A", "20-F", "40-F") and f.get("end")
                         and 0 <= _days(end, f["end"]) <= 150), key=lambda f: f["end"])
            if cv:
                k = 1.0
                for d, f in splits:
                    if end < d <= cv[0]["end"]:
                        k *= f
                shares, date_sh = float(cv[0]["val"]) / k, cv[0]["end"]
                how = "dei:EntityCommonStockSharesOutstanding" + (f" ÷ {k:g} (desdobramentos)" if k != 1.0 else "")
        if b is None or shares is None:
            p["values"]["mve"] = None
            p["mve_info"] = {"value": None, "date": end, "note": msg(
                f"sem valor de mercado em {end}: " + ("sem cotação até 10 dias antes" if b is None else "sem contagem de ações"),
                f"no market value on {end}: " + ("no close within 10 days before" if b is None else "no share count"))}
            continue
        mve = b["close"] * shares
        p["values"]["mve"] = mve
        p["src"]["mve"] = f"{how} × {b['source']} {b['date']}"
        p["mve_info"] = {"value": mve, "date": end, "price": b["close"], "price_date": b["date"], "price_source": b["source"],
                         "shares": shares, "shares_date": date_sh, "note": msg(
                             f"VM = {shares:,.0f} ações ({how}, {date_sh}) × fechamento de {b['date']} ({b['source']})",
                             f"MVE = {shares:,.0f} shares ({how}, {date_sh}) × close of {b['date']} ({b['source']})")}


def _us_data(ticker: str, route, variant: str) -> tuple[dict, dict]:
    from .sources import edgar
    row = edgar.lookup(route.symbol)
    if not row:
        raise LookupError(f"{route.symbol}: CIK não encontrado (defina SEC_USER_AGENT em SOURCES) / {route.symbol}: CIK not found (set SEC_USER_AGENT in SOURCES)")
    cik = int(row["cik"])
    facts, meta = edgar.companyfacts(cik)
    gaap = (facts.get("facts") or {}).get("us-gaap") or {}
    dei = (facts.get("facts") or {}).get("dei") or {}
    idx = edgar.fiscal_index(gaap)
    errors = {}
    sic = desc = None
    try:
        prof = edgar.profile(cik)
        sic, desc = prof.get("sic"), prof.get("sector")
    except Exception as e:  # noqa: BLE001 — without the SIC code the sector stays unknown (shown)
        errors["profile"] = str(e)
    periods = us_periods(gaap, idx)
    newest = max(periods, key=lambda p: p["end"]) if periods else None
    sector = classify_us(sic, desc, bool(newest and newest["layout"]["bank"]))
    choice = choose_variant("US", sector, variant)
    data = {"ticker": route.id, "market": "US", "cik": cik, "name": row.get("name"), "id": f"CIK {cik}", "currency": "USD",
            "sector": sector, "periods": periods, "errors": errors, "source": SRC_US,
            "fetched_at": meta.get("fetched_at")}
    if VARIANTS[choice["id"]]["x4"] == "mve" and not sector["financial"]:
        _us_mve(data, gaap, dei, route)
    return data, choice


# ------------------------------------------------------------------ assembly

LIMITS = [
    msg("Scores contábeis, não previsões: Piotroski foi desenhado para ações de valor (alto valor patrimonial/preço); "
        "Altman e Beneish foram estimados com empresas americanas de décadas atrás — use as zonas como referência, "
        "não como probabilidades para empresas brasileiras.",
        "Accounting scores, not forecasts: Piotroski was designed for value stocks (high book-to-market); Altman and "
        "Beneish were estimated on US firms decades ago — read the zones as reference points, not probabilities for "
        "Brazilian companies."),
    msg("Cada exercício usa os números da última demonstração que o reporta (reapresentações valem); um score antigo "
        "mostrado hoje pode diferir do que se via na época.",
        "Each fiscal year uses the latest filing that reports it (restatements win); an old score shown today may differ "
        "from what was visible at the time."),
    msg("Demonstrações anuais consolidadas (DFP / 10-K); exercícios alinhados pela data de encerramento.",
        "Annual consolidated statements (DFP / 10-K); fiscal years aligned by period-end date."),
    msg("Dado ausente nunca vira zero: teste ou componente sem insumo fica 'ausente', e Z/M ficam sem total.",
        "Missing data never becomes zero: a test or component without its input is 'missing', and Z/M have no total."),
]

METHOD = {
    "piotroski": msg(
        "Piotroski (2000): 9 testes binários — rentabilidade (ROA > 0, FCO > 0, ΔROA > 0, FCO > LL), alavancagem/liquidez "
        "(dívida LP / ativo médio caiu, liquidez corrente subiu, sem emissão de ações) e eficiência (margem bruta subiu, giro "
        "do ativo subiu). ROA e giro sobre o ativo do início do ano. LL = lucro das operações continuadas atribuível aos "
        "controladores, como no artigo (B3: 3.11.01, descontando a parte dos controladores no resultado descontinuado, "
        "quando houver; EUA: IncomeLossFromContinuingOperationsAttributableToParent ou NetIncomeLoss). FCO e ativo "
        "seguem consolidados, então em grupos com muitos minoritários o teste FCO > LL compara perímetros um pouco "
        "diferentes. Emissão "
        "de ações (o artigo: a empresa não emitiu ações ordinárias no ano — o sinal é captar capital de fora): B3 — "
        "entradas de ações no DFC (aumento de capital, subscrição, IPO/follow-on, AFAC, exercício de opções, ações em "
        "tesouraria vendidas ou entregues a planos) até 0,5% do PL do início do ano são imateriais e não reprovam; acima "
        "disso reprovam; com PL desconhecido ou ≤ 0 qualquer emissão reprova. EUA — ações médias ponderadas (mesmo 10-K, "
        "líquidas de recompras) subindo até 0,5% (diluição de planos) não reprovam. Pontuação = testes aprovados entre os "
        "testes calculáveis (k/n); teste ausente não conta como reprovado.",
        "Piotroski (2000): 9 binary tests — profitability (ROA > 0, CFO > 0, ΔROA > 0, CFO > NI), leverage/liquidity "
        "(long-term debt / average assets fell, current ratio rose, no equity issued) and efficiency (gross margin rose, "
        "asset turnover rose). ROA and turnover on beginning-of-year assets. NI = income from continuing operations "
        "attributable to the parent, as in the paper (B3: 3.11.01 less the parent's share of any discontinued result; "
        "US: IncomeLossFromContinuingOperationsAttributableToParent or NetIncomeLoss). CFO and assets stay consolidated, "
        "so for groups with large minority interests the CFO > NI test compares slightly different perimeters. Equity "
        "issuance (the paper: the firm did not issue common equity in the year — the signal is "
        "raising outside capital): B3 — share inflows in the cash flow (capital increases, subscriptions, IPO/follow-on, "
        "AFAC, option exercises, treasury shares sold or delivered to share plans) up to 0.5% of start-of-year book "
        "equity are immaterial and pass; above it they fail; with that equity unknown or ≤ 0 any issuance fails. US — "
        "weighted average shares (same 10-K, net of buybacks) rising by up to 0.5% (share-plan dilution) pass. Score = "
        "tests passed among the computable tests (k/n); a missing test is not a failure."),
    "altman": msg(
        "Altman: combinação linear de X1 = capital de giro/ativo, X2 = lucros retidos/ativo, X3 = EBIT/ativo, X4 = PL "
        "(de mercado no Z, contábil nos demais)/passivo total e X5 = vendas/ativo (só Z e Z'). Sem total se faltar algum termo.",
        "Altman: linear combination of X1 = working capital/assets, X2 = retained earnings/assets, X3 = EBIT/assets, X4 = "
        "equity (market in Z, book in the others)/total liabilities and X5 = sales/assets (Z and Z' only). No total when any "
        "term is missing."),
    "beneish": msg(
        "Beneish (1999), modelo de 8 variáveis: M = −4,84 + 0,920·DSRI + 0,528·GMI + 0,404·AQI + 0,892·SGI + 0,115·DEPI − "
        "0,172·SGAI + 4,679·TATA − 0,327·LVGI. M > −1,78 sinaliza perfil de manipulação de resultados (probabilidade, não "
        "prova). TATA pela forma de fluxo de caixa: (lucro das operações continuadas − FCO)/ativo. Para a B3, D inclui "
        "amortização (o DFC as soma).",
        "Beneish (1999), 8-variable model: M = −4.84 + 0.920·DSRI + 0.528·GMI + 0.404·AQI + 0.892·SGI + 0.115·DEPI − "
        "0.172·SGAI + 4.679·TATA − 0.327·LVGI. M > −1.78 flags an earnings-manipulator profile (a likelihood, not proof). "
        "TATA in its cash-flow form: (income from continuing operations − CFO)/assets. For B3, D includes amortisation "
        "(the cash flow adds them together)."),
}


def _parse(q) -> tuple[str, int, bool]:
    variant = (q.get("variant") or "auto").lower()
    if variant not in ("auto", *VARIANTS):
        raise ValueError(f"variant deve ser auto, {', '.join(VARIANTS)} / variant must be auto, {', '.join(VARIANTS)}")
    y = str(q.get("years") or MAX_YEARS)
    if not y.isdigit() or not 1 <= int(y) <= MAX_YEARS:
        raise ValueError(f"years entre 1 e {MAX_YEARS} / years between 1 and {MAX_YEARS}")
    return variant, int(y), str(q.get("refresh") or "") in ("1", "true")


def build(ticker: str, variant: str = "auto", years: int = MAX_YEARS) -> dict:
    """Full payload: sector, variant, per-year scores (newest first) and the statement inputs."""
    from . import markets
    t = ticker.upper()
    r = markets.route(t)
    if r is not None and r.market != "US":
        raise LookupError(f"SCORE cobre ações da B3 e dos EUA (não {r.id}) / SCORE covers B3 and US stocks (not {r.id})")
    if r is None:
        market = "BR"
        data = _br_data(t, years)
        choice = choose_variant("BR", data["sector"], variant)
        if VARIANTS[choice["id"]]["x4"] == "mve" and not data["sector"]["financial"]:
            _br_mve(data)
    else:
        market = "US"
        data, choice = _us_data(t, r, variant)
    periods = data["periods"]
    res = score_years(periods, market, data["sector"], choice["id"], years)
    spec = VARIANTS[choice["id"]]
    newest = res[0] if res else None
    as_of = None
    if newest and newest.get("filing"):
        as_of = newest["filing"].get("available_at")
    by_end = {p["end"]: p for p in periods}
    shown = set()
    for y in res:  # each scored year with the two years before it (its inputs)
        p = by_end.get(y["end"])
        for _ in range(3):
            if p is None:
                break
            shown.add(p["end"])
            p = _prior(periods, p)
    stmts = [{"end": p["end"], "label": p["label"], "fy": p["fy"], "values": p["values"], "src": p["src"],
              "origin": p.get("origin") or {}, "filing": p.get("filing"), "restated": p.get("restated") or []}
             for p in sorted(periods, key=lambda q: q["end"], reverse=True) if p["end"] in shown]
    notes = []
    if market == "BR":
        notes.append(msg("Cada exercício vem da DFP mais recente que o reporta (a DFP do ano seguinte reapresenta o anterior "
                         "como comparativo); campo ausente nela vem da DFP original.",
                         "Each fiscal year comes from the newest DFP reporting it (the next year's DFP restates it as a "
                         "comparative); a field it lacks comes from the original DFP."))
    else:
        notes.append(msg("Cada exercício usa o valor do 10-K mais recente que o reporta (reapresentações valem); conceito "
                         "XBRL usado indicado por campo.",
                         "Each fiscal year uses the value of the latest 10-K reporting it (restatements win); the XBRL "
                         "concept used is shown per field."))
    return {
        "ticker": data["ticker"], "name": data.get("name"), "market": market, "id": data["id"], "currency": data["currency"],
        "sector": data["sector"], "variant": {**choice, "name": spec["name"], "const": spec["const"], "coef": spec["coef"],
                                              "zones": {"distress": spec["zones"][0], "safe": spec["zones"][1]},
                                              "x4": spec["x4"], "paper": spec["paper"]},
        "beneish_cutoff": BENEISH_CUTOFF, "years": res, "statements": stmts,
        "fields": {k: list(v) for k, v in FIELDS.items()}, "method": METHOD, "limitations": LIMITS,
        "caveats": data["sector"].get("caveats") or [], "notes": notes, "errors": data.get("errors") or {},
        "source": data["source"], "as_of": as_of, "computed_at": now_iso(), "years_requested": years,
    }


def _key(ticker: str, variant: str, years: int) -> str:
    return f"fscore:v{CACHE_VERSION}:{ticker.upper()}:{variant}:{years}"


def _peek(key: str) -> dict | None:
    """The stored cache record ({epoch, ingested_at, data}) of a key, read without refreshing it."""
    try:
        rec = json.loads(store.kv_get(key) or "null")
    except ValueError:
        return None
    return rec if isinstance(rec, dict) and isinstance(rec.get("epoch"), (int, float)) else None


def _ttl_of(rec: dict | None) -> float:
    """TTL, or ERR_TTL for a result built while a source failed (a DFP year, the SEC profile, prices), so a
    transient outage is retried soon instead of being served for six hours."""
    return ERR_TTL if rec and ((rec.get("data") or {}).get("errors")) else TTL


def _fresh(key: str) -> bool:
    rec = _peek(key)
    return rec is not None and time.time() - rec["epoch"] < _ttl_of(rec)


def cached_build(ticker: str, variant: str = "auto", years: int = MAX_YEARS, refresh: bool = False) -> dict:
    key = _key(ticker, variant, years)
    data, ingested, stale = kvcache.cached(key, 0 if refresh else _ttl_of(_peek(key)), lambda: build(ticker, variant, years))
    return {**data, "cached_at": ingested, "stale": stale}


def h_fscore(q, ticker):
    variant, years, refresh = _parse(q)
    return cached_build(ticker, variant, years, refresh)


def _summary_of(d: dict) -> dict:
    y = (d.get("years") or [None])[0]
    sec = d.get("sector") or {}
    if not y:
        return {"ticker": d.get("ticker"), "piotroski": None, "piotroski_max": None, "altman_z": None,
                "altman_variant": d["variant"]["id"], "altman_zone": None, "beneish_m": None, "beneish_flag": None,
                "fiscal_year": None, "status": "no_data", "source": d.get("source"), "as_of": d.get("as_of")}
    pio, alt, ben = y["piotroski"], y["altman"], y["beneish"]
    if sec.get("financial"):
        status = "not_applicable"
    elif pio["status"] == "ok" and alt["status"] == "ok" and ben["status"] == "ok":
        status = "ok"
    else:
        status = "partial"
    missing = sorted({m["field"] for part in (alt, ben) for m in part.get("missing") or []} |
                     {m["field"] for tst in pio["tests"] for m in tst.get("missing") or []})
    return {"ticker": d.get("ticker"), "piotroski": pio["score"], "piotroski_max": pio["max"],
            "piotroski_missing": len(pio["missing_tests"]), "altman_z": alt["z"], "altman_variant": d["variant"]["id"],
            "altman_variant_name": d["variant"]["name"], "altman_zone": alt["zone"], "beneish_m": ben["m"],
            "beneish_flag": ben["flag"], "fiscal_year": y["fy"], "fiscal_year_end": y["end"], "status": status,
            "missing": missing, "financial": bool(sec.get("financial")), "source": d.get("source"), "as_of": d.get("as_of")}


def summary(ticker: str) -> dict:
    """Compact latest-year summary for DESC / COMP rows: reuses a FRESH cached 10-year result (SCORE opened recently),
    else the latest-fiscal-year-only build (3–4 DFPs already on disk / one companyfacts read), cached for TTL. An
    expired 10-year entry is never rebuilt from here."""
    if _fresh(_key(ticker, "auto", MAX_YEARS)):
        return _summary_of(cached_build(ticker, "auto", MAX_YEARS))
    return _summary_of(cached_build(ticker, "auto", 1))


def h_summary(q, ticker):
    return summary(ticker)


def side_effect_query(q, ticker: str) -> bool:
    """For ai_exposure.SIDE_EFFECT_WHEN on /api/fscore/<ticker>: True when the query starts work the ASK assistant
    must not trigger — refresh (skips the cache and rebuilds up to 12 DFP scans) or the original Z on a B3 ticker
    (pitshares downloads CVM FCA/FRE zips for every year and asks brapi for each share class's price history, which
    can be a paid call). The default (auto = Z''-EMS for B3, book equity) only reads CVM DFPs."""
    if str(q.get("refresh") or "").strip().lower() not in ("", "0", "false"):
        return True
    if str(q.get("variant") or "auto").strip().lower() != "z":
        return False
    from . import markets
    try:
        return markets.route(str(ticker).upper()) is None  # None = a B3 ticker (CVM path)
    except Exception:  # noqa: BLE001 — cannot tell: treat as a side effect
        return True


# ------------------------------------------------------------------ SCREEN helper

DFP_STATEMENTS = ("DRE", "BPA", "BPP", "DFC_MI")
_BPA_CODES = ("1", "1.01", "1.01.03", "1.02.03")


def _needed(stmt: str, code: str) -> bool:
    """The accounts br_fields reads: DRE to depth 2 (+ 3.04.01/02 and the parent/NCI split of the period's result,
    3.08–3.13 at depth 3), the four BPA lines, BPP to depth 3 (equity breakdown), the operating (D&A add-backs) and
    financing (share issues) sections of the cash flow."""
    if stmt == "DRE":
        parts = code.split(".")
        return (code.count(".") <= 1 or code in ("3.04.01", "3.04.02")
                or (len(parts) == 3 and parts[1] in ("08", "09", "10", "11", "12", "13")))
    if stmt == "BPA":
        return code in _BPA_CODES
    if stmt == "BPP":
        return code.count(".") <= 2
    return code in ("6.01", "6.03") or code.startswith(("6.01.", "6.03."))


def dfp_rows(path, year: int) -> dict[str, dict[str, list[dict]]]:
    """{cd_cvm: {"ÚLTIMO": rows, "PENÚLTIMO": rows}} from a yearly CVM DFP zip already on disk (cvm._doc_zip), the
    latest version of each company, consolidated statements — the rows screen_metrics takes. Reads the zip only.
    The latest version per company comes from the zip's index (dfp_cia_aberta_<year>.csv, as build_screen_metrics
    reads it) so only those rows — and only the accounts br_fields needs — are kept while streaming (≈ 440
    companies × ~60 accounts × 2 columns). For prev2 (the year before's comparative column) call it on the year − 1
    zip as well."""
    import zipfile
    from .sources import cvm
    latest: dict[str, int] = {}
    by: dict[tuple[str, int], dict[str, list[dict]]] = {}
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        index = f"dfp_cia_aberta_{year}.csv"
        if index in names:
            with z.open(index) as fh:
                for r in cvm._reader(fh):
                    cd, v = cvm._norm_cvm(r.get("CD_CVM")), int(r.get("VERSAO") or 1)
                    latest[cd] = max(latest.get(cd, 0), v)
        for stmt in DFP_STATEMENTS:
            member = f"dfp_cia_aberta_{stmt}_con_{year}.csv"
            if member not in names:
                continue
            with z.open(member) as fh:
                for r in cvm._reader(fh):
                    ordem = r.get("ORDEM_EXERC")
                    code = r.get("CD_CONTA") or ""
                    if ordem not in ("ÚLTIMO", "PENÚLTIMO") or not _needed(stmt, code):
                        continue
                    cd, v = cvm._norm_cvm(r.get("CD_CVM")), int(r.get("VERSAO") or 1)
                    if latest and v != latest.get(cd):
                        continue  # a superseded version (or a company missing from the index)
                    by.setdefault((cd, v), {}).setdefault(ordem, []).append({
                        "statement": stmt, "cd_conta": code, "ds_conta": r.get("DS_CONTA"),
                        "value": _num(r.get("VL_CONTA")), "escala": r.get("ESCALA_MOEDA"),
                        "dt_ini": r.get("DT_INI_EXERC") or None, "dt_fim": r.get("DT_FIM_EXERC")})
    if not latest:  # no index in the zip: keep the highest version seen per company
        for cd, v in by:
            latest[cd] = max(latest.get(cd, 0), v)
    return {cd: by[(cd, v)] for cd, v in latest.items() if (cd, v) in by}


SCREEN_KEYS = ("piotroski", "piotroski_max", "altman_z", "beneish_m", "beneish_flag")


def screen_metrics(cur_rows: list[dict], prev_rows: list[dict] | None = None, prev2_rows: list[dict] | None = None,
                   sector: str | None = None) -> dict:
    """piotroski / piotroski_max / altman_z / beneish_m (+ flags) for one company from DFP rows build_screen_metrics
    reads. *_rows: dicts with statement (DRE/BPA/BPP/DFC_MI), cd_conta, ds_conta, value, escala, dt_fim — cur = the
    DFP's ÚLTIMO column, prev = its PENÚLTIMO column, prev2 = the PENÚLTIMO column of the year before's DFP (optional:
    without it ΔROA, ΔLEVER and ΔTURN are missing and piotroski_max says how many tests were computed). Altman is
    Z''-EMS (book equity; no price needed). Missing inputs give None, never 0."""
    empty = {"piotroski": None, "piotroski_max": None, "altman_z": None, "altman_zone": None, "beneish_m": None,
             "beneish_flag": None, "fscore_status": "no_data"}
    if not cur_rows:
        return empty
    periods = []
    for rows in (prev2_rows, prev_rows, cur_rows):
        if not rows:
            continue
        ends = [r["dt_fim"] for r in rows if r.get("statement") in ("BPA", "BPP") and r.get("dt_fim")]
        if not ends:
            continue  # without its period end the year cannot be aligned: left out (its tests show as missing)
        vals, src, layout = br_fields(stmt_map(rows))
        end = max(ends)
        periods.append({"end": end, "label": fy_label(end), "fy": int(end[:4]), "values": vals, "src": src, "layout": layout})
    if not periods or periods[-1]["end"] != max(r["dt_fim"] for r in cur_rows if r.get("dt_fim")):
        return empty
    cur = periods[-1]
    sec = classify_br(sector, cur["layout"]["bank"])
    y = score_years(periods, "BR", sec, "ems", 1)[0]
    if sec["financial"]:
        return {**empty, "fscore_status": "not_applicable"}
    return {"piotroski": y["piotroski"]["score"], "piotroski_max": y["piotroski"]["max"], "altman_z": y["altman"]["z"],
            "altman_zone": y["altman"]["zone"], "beneish_m": y["beneish"]["m"],
            "beneish_flag": (1.0 if y["beneish"]["flag"] else 0.0) if y["beneish"]["flag"] is not None else None,
            "fscore_status": "ok" if y["piotroski"]["status"] == "ok" and y["altman"]["z"] is not None
            and y["beneish"]["m"] is not None else "partial"}


ROUTES_GET = [
    (r"^/api/fscore/([A-Za-z0-9.\-]+)/summary$", h_summary),
    (r"^/api/fscore/([A-Za-z0-9.\-]+)$", h_fscore),
]
