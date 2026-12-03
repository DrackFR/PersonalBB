"""RMS search (RMS-2a): boolean search over the user's research documents with finance synonyms, filters, facets,
match counts, excerpts and trends. Contract: docs/rms.md ("rmssearch.py").

Query language, parsed once into a tree:
  words · "quoted phrases" · and / or / not in any case (also && || ! and -word, -"phrase", -(group)) · parentheses ·
  prefix* · field filters ticker:NVDA tag:ai type:earnings owner:ana team:"buyside eq" topic:capex (also community:,
  template:, source:; a trailing * makes the value a prefix) · plain spaces = AND. Precedence NOT > AND > OR.
  Input never raises: unbalanced parentheses, dangling operators and stray symbols are dropped.
The tree is compiled twice: (a) FTS5 MATCH expressions over rms_fts (each subtree FTS can express becomes one
MATCH; user text only reaches FTS as quoted alphanumeric tokens, so it can never be FTS syntax; a failing MATCH
falls back to (b)), and (b) a Python evaluator over accent-free lower-case tokens, used when SQLite has no FTS5. Both
tokenise like unicode61 remove_diacritics, so they return the same documents. Field filters and negations that FTS
cannot express are combined as sets of document ids.

Synonyms: built-in finance groups (EN + PT-BR) and the user's groups (kv "rms.synonyms") expand every positive word
or phrase (never under NOT, never a prefix); adjacent words are tried as a phrase first ("supply chain"). query.
n_synonyms counts the extra terms (the "N Synonyms" control); synonyms=0 turns it off.
matches = occurrences of the positive terms and their synonyms in title + body + attachment text, each occurrence
counted once (longest term first).
Industry / sector of a security come from the worker's caches only (brapi asset list and quote profiles, the CVM
company register through security.cd_cvm): read-only SQL, never the network.

Everything here is the user's own research (ai_exposure PERSONAL).
"""

import json
import re
import sqlite3
import time
import unicodedata
from collections import Counter
from datetime import date, timedelta

from . import rms, store

KV_SYNONYMS = "rms.synonyms"
MAX_Q = 2000            # characters of a query that are read
MAX_DEPTH = 40          # parenthesis levels kept (deeper ones are ignored)
MAX_QUERY_LEAVES = 100  # words / phrases / fields read from one query
MAX_LEAVES = 400        # text terms after synonym expansion
MAX_LIMIT = 500
EXCERPT_CHARS = 240
EXCERPT_SCAN = 400_000
FACET_CAP = 100
TREND_TOP = 15
SORTS = ("relevance", "date", "matches")
BYS = ("month", "week", "quarter")
FTS_WEIGHTS = "10.0, 1.0, 4.0, 3.0, 0.6"  # bm25 weights: title, body, tickers, tags, attachments
FACETS = ("type", "team", "owner", "tag", "community", "topic", "industry", "sector", "ticker", "template", "source")
ANNOTATIONS = ("", "any", "annotated", "comments", "attachments", "none")

FIELDS = {
    "ticker": "ticker", "tickers": "ticker", "security": "ticker", "sec": "ticker",
    "tag": "tag", "tags": "tag", "type": "type", "doctype": "type", "doc_type": "type",
    "owner": "owner", "author": "owner", "team": "team", "topic": "topic", "topics": "topic",
    "community": "community", "template": "template", "page": "template", "pages": "template", "source": "source",
}

# ---------------------------------------------------------------- built-in synonym groups (EN + PT-BR)
# Every key (accent-free lower-case tokens) belongs to one group only (test_rms_search checks it); a user group that
# shares a key with a built-in one is merged into it. Words that are too common in either language on their own
# ("em", "real", "meta", "ev", "brl") are left out.

BUILTIN_SYNONYMS: list[list[str]] = [
    ["ai", "artificial intelligence", "inteligência artificial", "ia", "genai", "generative ai", "ia generativa",
     "llm", "llms", "large language model", "machine learning", "aprendizado de máquina", "deep learning"],
    ["hyperscaler", "hyperscalers", "cloud capex", "data center", "data centers", "datacenter", "datacenters",
     "centro de dados", "centros de dados", "cloud computing", "computação em nuvem", "ai infrastructure",
     "infraestrutura de ia"],
    ["supply chain", "supply chains", "cadeia de suprimentos", "cadeia de fornecimento", "cadeia produtiva",
     "supplier", "suppliers", "fornecedor", "fornecedores", "logistics", "logística", "sourcing", "procurement"],
    ["growth", "crescimento", "expansion", "expansão", "grow", "growing", "crescer", "acceleration", "aceleração"],
    ["margin", "margins", "margem", "margens", "gross margin", "margem bruta", "operating margin",
     "margem operacional", "ebitda margin", "margem ebitda", "profitability", "rentabilidade"],
    ["guidance", "outlook", "projeção", "projeções", "perspectiva", "perspectivas", "forecast", "forecasts",
     "previsão", "previsões"],
    ["buyback", "buybacks", "share repurchase", "share repurchases", "repurchase", "recompra", "recompras",
     "recompra de ações", "programa de recompra"],
    ["dividend", "dividends", "dividendo", "dividendos", "proventos", "jcp", "juros sobre capital próprio",
     "interest on capital", "payout", "dividend yield"],
    ["earnings", "resultado", "resultados", "lucro", "lucro líquido", "net income", "eps", "lpa", "profit",
     "quarterly results", "resultado trimestral"],
    ["capex", "capital expenditure", "capital expenditures", "capital spending", "investimento", "investimentos",
     "investment plan", "plano de investimentos"],
    ["debt", "dívida", "dívidas", "leverage", "alavancagem", "net debt", "dívida líquida", "endividamento",
     "borrowing", "refinancing", "refinanciamento"],
    ["m&a", "merger", "mergers", "acquisition", "acquisitions", "aquisição", "aquisições", "fusão", "fusões",
     "takeover", "incorporação", "consolidation", "consolidação"],
    ["regulation", "regulatory", "regulação", "regulatório", "regulatória", "regulamentação", "regulator",
     "regulador", "agência reguladora"],
    ["rates", "interest rates", "interest rate", "juros", "taxa de juros", "selic", "fed funds", "monetary policy",
     "política monetária", "copom", "fomc", "rate cut", "rate cuts", "corte de juros", "rate hike", "alta de juros"],
    ["inflation", "inflação", "ipca", "cpi", "igp-m", "igpm", "pce", "price index", "índice de preços",
     "disinflation", "desinflação"],
    ["fx", "currency", "currencies", "câmbio", "cambial", "dólar", "dollar", "exchange rate", "taxa de câmbio",
     "moeda"],
    ["revenue", "revenues", "receita", "receitas", "sales", "vendas", "top line", "faturamento", "net revenue",
     "receita líquida"],
    ["valuation", "multiple", "multiples", "múltiplo", "múltiplos", "p/e", "price to earnings", "preço/lucro",
     "ev/ebitda", "fair value", "valor justo"],
    ["price target", "target price", "preço-alvo", "upside", "potencial de valorização"],
    ["rating", "recommendation", "recomendação", "upgrade", "downgrade", "rebaixamento", "elevação de recomendação",
     "rating change"],
    ["cash flow", "fluxo de caixa", "fcf", "free cash flow", "fluxo de caixa livre", "cash generation",
     "geração de caixa", "cash conversion", "conversão de caixa"],
    ["ebitda", "lajida", "adjusted ebitda", "ebitda ajustado", "ebit", "operating income", "resultado operacional",
     "lucro operacional"],
    ["costs", "cost", "custos", "custo", "opex", "despesas", "expenses", "cost cutting", "corte de custos",
     "efficiency", "eficiência"],
    ["pricing", "pricing power", "poder de preço", "price increase", "price increases", "aumento de preços",
     "reajuste", "reajustes", "precificação"],
    ["tariff", "tariffs", "tarifa", "tarifas", "trade war", "guerra comercial", "protectionism", "protecionismo",
     "import duty", "imposto de importação"],
    ["recession", "recessão", "slowdown", "desaceleração", "downturn", "contraction", "contração", "hard landing",
     "pouso forçado"],
    ["esg", "sustainability", "sustentabilidade", "climate", "clima", "carbon", "carbono", "emissions", "emissões",
     "net zero", "governance", "governança"],
    ["energy transition", "transição energética", "renewables", "renewable energy", "renováveis",
     "energia renovável", "solar", "wind power", "energia eólica", "eólica", "green hydrogen", "hidrogênio verde"],
    ["oil", "petróleo", "crude", "brent", "wti", "opec", "opep", "oil price", "preço do petróleo"],
    ["iron ore", "minério de ferro", "minério", "steel", "aço", "siderurgia", "mining", "mineração"],
    ["semiconductor", "semiconductors", "semicondutor", "semicondutores", "chip", "chips", "gpu", "gpus",
     "foundry", "wafer", "wafers"],
    ["china", "chinese", "chinês", "chinesa", "chineses", "beijing", "pequim"],
    ["consumer", "consumers", "consumo", "consumidor", "consumidores", "consumer spending", "household consumption",
     "consumo das famílias", "retail", "varejo"],
    ["credit", "crédito", "default", "defaults", "inadimplência", "npl", "delinquency", "provisions", "provisão",
     "provisões", "pdd", "credit risk", "risco de crédito"],
    ["ipo", "ipos", "initial public offering", "oferta pública inicial", "follow-on", "equity offering",
     "oferta de ações", "abertura de capital", "listing"],
    ["management", "management team", "ceo", "cfo", "gestão", "administração", "diretoria", "c-suite",
     "board of directors", "conselho de administração"],
    ["competition", "competitor", "competitors", "competitive", "concorrência", "concorrente", "concorrentes",
     "competição", "market share", "participação de mercado"],
    ["litigation", "lawsuit", "lawsuits", "litígio", "processo judicial", "processos judiciais", "contingency",
     "contingência", "contingências", "legal risk", "settlement"],
    ["privatization", "privatização", "desestatização", "state-owned", "estatal", "estatais", "soe"],
    ["tax", "taxes", "taxation", "imposto", "impostos", "tributação", "tributário", "tributária", "tax reform",
     "reforma tributária", "icms"],
    ["labor", "labour", "employment", "emprego", "empregos", "unemployment", "desemprego", "payroll", "payrolls",
     "wages", "salários", "mão de obra"],
    ["housing", "real estate", "imobiliário", "imobiliária", "mercado imobiliário", "mortgage", "mortgages",
     "financiamento imobiliário", "homebuilder", "homebuilders", "incorporadora", "incorporadoras"],
    ["agribusiness", "agronegócio", "agro", "soy", "soybeans", "soja", "corn", "milho", "harvest", "safra",
     "crop", "crops", "grains", "grãos"],
    ["electricity", "energia elétrica", "power generation", "geração de energia", "utilities", "utility",
     "hydropower", "hidrelétrica", "transmission lines", "linhas de transmissão"],
    ["fintech", "fintechs", "payments", "pagamentos", "pix", "digital bank", "digital banking", "banco digital",
     "acquiring", "adquirência"],
    ["e-commerce", "ecommerce", "online retail", "comércio eletrônico", "marketplace", "marketplaces",
     "varejo online", "varejo digital"],
    ["electric vehicle", "electric vehicles", "veículo elétrico", "veículos elétricos", "battery", "batteries",
     "bateria", "baterias", "lithium", "lítio"],
    ["geopolitics", "geopolitical", "geopolítica", "geopolítico", "war", "guerra", "sanctions", "sanções",
     "conflict", "conflito"],
    ["fiscal", "fiscal deficit", "déficit fiscal", "public debt", "dívida pública", "fiscal framework",
     "arcabouço fiscal", "budget", "orçamento", "primary balance", "resultado primário"],
    ["software", "saas", "subscription", "subscriptions", "assinatura", "assinaturas", "recurring revenue",
     "receita recorrente", "arr"],
    ["cybersecurity", "cyber", "cibersegurança", "segurança cibernética", "ransomware", "data breach",
     "vazamento de dados"],
    ["healthcare", "health care", "saúde", "pharma", "pharmaceutical", "farmacêutica", "drug", "drugs",
     "medicamento", "medicamentos", "biotech", "glp-1"],
    ["telecom", "telecommunications", "telecomunicações", "5g", "fiber", "fibra óptica", "broadband",
     "banda larga"],
    ["aerospace", "aeroespacial", "space economy", "satellite", "satellites", "satélite", "satélites", "rocket",
     "rockets", "foguete", "foguetes", "launch vehicle"],
    ["airline", "airlines", "aviation", "aviação", "companhia aérea", "companhias aéreas", "jet fuel",
     "querosene de aviação", "air travel"],
    ["bank", "banks", "banco", "bancos", "banking", "bancário", "bancária", "lender", "lenders",
     "net interest margin", "margem financeira"],
    ["insurance", "insurer", "insurers", "seguro", "seguros", "seguradora", "seguradoras", "reinsurance",
     "resseguro"],
    ["volatility", "volatilidade", "vix", "risk-off", "aversão a risco", "drawdown", "sell-off", "selloff"],
    ["liquidity", "liquidez", "cash position", "posição de caixa", "working capital", "capital de giro"],
    ["restructuring", "reestruturação", "recuperação judicial", "chapter 11", "bankruptcy", "falência",
     "layoffs", "demissões"],
    ["dilution", "diluição", "share issuance", "emissão de ações", "capital increase", "aumento de capital",
     "secondary offering", "oferta subsequente"],
    ["commodities", "commodity", "commodity prices", "preços de commodities", "metals", "metais", "copper",
     "cobre"],
]

# ---------------------------------------------------------------- text normalisation (unicode61 remove_diacritics)

_TOKEN = re.compile(r"[^\W_]+")
_COMB = re.compile("[̀-ͯ]")  # combining diacritical marks (after NFD)
SEP = "\x01"                           # column separator token: a phrase never spans two columns
_TOKSEP = re.compile(r"[^\W_]+|\x01")


def fold(s) -> str:
    """Accent-free lower case (length may change): what the tokens are compared on."""
    s = str(s or "").lower()
    if not s.isascii():
        s = _COMB.sub("", unicodedata.normalize("NFD", s))
    return s


def tokens(s) -> list[str]:
    """Accent-free lower-case alphanumeric tokens, split like FTS5 unicode61."""
    return _TOKEN.findall(fold(s))


def _key(s) -> str:
    return " ".join(tokens(s))


class _FoldMap(dict):
    """str.translate table: every character to one accent-free lower-case character (offsets stay valid)."""

    def __missing__(self, k):
        c = chr(k)
        f = _COMB.sub("", unicodedata.normalize("NFD", c.lower()))
        v = f[0] if f else c
        self[k] = v
        return v


_FOLD_MAP = _FoldMap()


def fold_same(s: str) -> str:
    """fold() that keeps the length of the text, so match offsets apply to the original."""
    return s.lower() if s.isascii() else s.translate(_FOLD_MAP)


def _tkey(t) -> str:
    """Ticker as compared: upper case, first word ("RKLB US" -> RKLB), without B3's ".SA"."""
    s = str(t or "").strip().upper()
    s = s.split()[0] if s else ""
    return s[:-3] if s.endswith(".SA") else s


# ---------------------------------------------------------------- parser

class Leaf:
    """A word / phrase (kind "text": toks, prefix) or a field filter (kind "field": field, value, prefix)."""
    __slots__ = ("kind", "text", "toks", "prefix", "field", "value", "term")

    def __init__(self, kind: str, text: str, toks=(), prefix: bool = False, field: str | None = None,
                 value: str | None = None):
        self.kind, self.text, self.toks, self.prefix = kind, text, tuple(toks), prefix
        self.field, self.value, self.term = field, value, None

    @property
    def key(self) -> str:
        return " ".join(self.toks)

    def __repr__(self):
        return f"Leaf({show(self)})"


class Node:
    """op "and" (kids, adj: kid i was typed right after kid i-1, no explicit AND), "or" (kids), "not" (one kid)."""
    __slots__ = ("op", "kids", "adj")

    def __init__(self, op: str, kids: list, adj: list | None = None):
        self.op, self.kids = op, kids
        self.adj = adj if adj is not None else [False] * len(kids)

    def __repr__(self):
        return f"Node({show(self)})"


AND, OR, NOT, LP, RP = "&AND", "&OR", "&NOT", "(", ")"

_SCAN = re.compile(r'''
    (?P<sp>\s+)
  | (?P<lp>\()
  | (?P<rp>\))
  | (?P<neg>[-!](?=[("\w]))
  | (?P<fn>[A-Za-z_]+):(?:"(?P<fq>[^"]*)"?|(?P<fv>[^\s()"]*))
  | "(?P<ph>[^"]*)"?
  | (?P<w>[^\s()"]+)
''', re.X)
_OPS = {"and": AND, "&&": AND, "&": AND, "or": OR, "||": OR, "|": OR, "not": NOT}


def _text_leaf(raw: str, quoted: bool) -> Leaf | None:
    s = raw.strip()
    prefix = s.endswith("*")
    toks = tokens(s)
    if not toks:
        return None
    shown = re.sub(r"\s+", " ", s.rstrip("*")).strip().strip(".,;:!?'")
    return Leaf("text", shown or " ".join(toks), toks, prefix)


def _field_leaf(name: str, value: str) -> Leaf | None:
    v = re.sub(r"\s+", " ", value or "").strip()
    prefix = v.endswith("*")
    v = v.rstrip("*").strip()
    if not v:
        return None
    f = FIELDS[name.lower()]
    return Leaf("field", f"{f}:{v}", (), prefix, f, _tkey(v) if f == "ticker" else fold(v))


def _lex(q: str) -> list:
    out: list = []
    leaves = 0
    for m in _SCAN.finditer(q):
        g = m.lastgroup
        if g == "sp":
            continue
        if g in ("lp", "rp"):
            out.append(LP if g == "lp" else RP)
            continue
        if g == "neg":
            out.append(NOT)
            continue
        if leaves >= MAX_QUERY_LEAVES:
            continue
        leaf = None
        if m.group("fn") is not None:  # lastgroup names the inner fq / fv group here
            name = m.group("fn")
            if name.lower() in FIELDS:
                leaf = _field_leaf(name, m.group("fq") if m.group("fq") is not None else m.group("fv"))
            else:
                leaf = _text_leaf(m.group(0), False)
        elif g == "ph":
            leaf = _text_leaf(m.group("ph"), True)
        else:
            w = m.group("w")
            op = _OPS.get(w.lower())
            if op:
                out.append(op)
                continue
            leaf = _text_leaf(w, False)
        if leaf is not None:
            out.append(leaf)
            leaves += 1
    # parentheses: drop the ones beyond MAX_DEPTH and every ")" that closes nothing (or a dropped "(")
    kept, stack = [], []
    for t in out:
        if t is LP:
            ok = sum(stack) < MAX_DEPTH
            stack.append(ok)
            if ok:
                kept.append(t)
        elif t is RP:
            if stack and stack.pop():
                kept.append(t)
        else:
            kept.append(t)
    return kept


def _and(items: list, adj: list | None = None):
    if not items:
        return None
    return items[0] if len(items) == 1 else Node("and", items, adj)


def _or(items: list):
    if not items:
        return None
    return items[0] if len(items) == 1 else Node("or", items)


def _not(x):
    if isinstance(x, Node) and x.op == "not":
        return x.kids[0]
    return Node("not", [x])


class _Parser:
    def __init__(self, toks: list):
        self.t, self.i = toks, 0

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else None

    def parse(self):
        parts = []
        while self.i < len(self.t):
            start = self.i
            n = self.or_()
            if n is not None:
                parts.append(n)
            if self.peek() is RP:
                self.i += 1
            if self.i == start:
                self.i += 1
        return _and(parts)

    def or_(self):
        items = []
        n = self.and_()
        if n is not None:
            items.append(n)
        while self.peek() is OR:
            self.i += 1
            n = self.and_()
            if n is not None:
                items.append(n)
        return _or(items)

    def and_(self):
        items, adj, explicit = [], [], False
        while True:
            t = self.peek()
            if t is None or t is RP or t is OR:
                break
            if t is AND:
                self.i += 1
                explicit = True
                continue
            start = self.i
            n = self.unary()
            if self.i == start:
                self.i += 1
            if n is not None:
                adj.append(bool(items) and not explicit)
                items.append(n)
            explicit = False
        return _and(items, adj)

    def unary(self):
        neg = False
        while self.peek() is NOT:
            self.i += 1
            neg = not neg
        t = self.peek()
        if t is None or t is RP or t is OR or t is AND:
            return None
        self.i += 1
        if t is LP:
            node = self.or_()
            if self.peek() is RP:
                self.i += 1
        else:
            node = t
        if node is None:
            return None
        return _not(node) if neg else node


def parse(q) -> Leaf | Node | None:
    """The query tree (None for an empty query). Never raises."""
    return _Parser(_lex(str(q or "")[:MAX_Q])).parse()


def show(n) -> str:
    """Canonical text of a tree: `(supply AND chain) OR growth OR "data center" OR NOT ticker:NVDA`."""
    if n is None:
        return ""
    if isinstance(n, Leaf):
        if n.kind == "field":
            v = n.text.split(":", 1)[1]
            return (f'{n.field}:"{v}"' if " " in v else f"{n.field}:{v}") + ("*" if n.prefix else "")
        s = n.key if len(n.toks) == 1 else f'"{n.key}"'
        return s + ("*" if n.prefix else "")

    def wrap(k):
        return f"({show(k)})" if isinstance(k, Node) and k.op in ("and", "or") else show(k)
    if n.op == "not":
        return "NOT " + wrap(n.kids[0])
    return (" AND " if n.op == "and" else " OR ").join(wrap(k) for k in n.kids)


def _leaves(n, positive_only: bool = False):
    if n is None:
        return
    if isinstance(n, Leaf):
        yield n
        return
    if n.op == "not" and positive_only:
        return
    for k in n.kids:
        yield from _leaves(k, positive_only)


# ---------------------------------------------------------------- FTS5 compile

def _fts_leaf(leaf: Leaf) -> str:
    return '"' + leaf.key + '"' + (" *" if leaf.prefix else "")


def fts_expression(n) -> str | None:
    """The FTS5 MATCH text of a subtree, or None when FTS cannot express it (field filters, a NOT with nothing
    positive beside it). Tokens are alphanumeric and always quoted: user input never becomes FTS syntax."""
    if isinstance(n, Leaf):
        return _fts_leaf(n) if n.kind == "text" else None
    if n.op == "not":
        return None
    if n.op == "or":
        parts = [fts_expression(k) for k in n.kids]
        return None if any(p is None for p in parts) else "(" + " OR ".join(parts) + ")"
    pos, neg = [], []
    for k in n.kids:
        if isinstance(k, Node) and k.op == "not":
            neg.append(fts_expression(k.kids[0]))
        else:
            pos.append(fts_expression(k))
    if not pos or any(p is None for p in pos + neg):
        return None
    s = "(" + " AND ".join(pos) + ")"
    return f"({s} NOT ({' OR '.join(neg)}))" if neg else s


# ---------------------------------------------------------------- synonyms

def _clean_groups(groups) -> list[list[str]]:
    if groups is None:
        return []
    if not isinstance(groups, list):
        raise ValueError("groups: lista de listas / list of lists")
    out = []
    for g in groups[:200]:
        if isinstance(g, str):
            g = g.split(",")
        if not isinstance(g, list):
            raise ValueError("groups: lista de listas / list of lists")
        seen, members = set(), []
        for m in g[:40]:
            s = re.sub(r"\s+", " ", str(m or "")).strip()[:80]
            k = _key(s)
            if k and k not in seen:
                seen.add(k)
                members.append(s)
        if len(members) >= 2:
            out.append(members)
    return out


def user_synonyms() -> list[list[str]]:
    """The user's synonym groups (kv rms.synonyms)."""
    raw = store.kv_get(KV_SYNONYMS)
    if not raw:
        return []
    try:
        return _clean_groups(json.loads(raw))
    except (TypeError, ValueError):
        return []


def set_synonyms(groups) -> dict:
    """Replace the user's synonym groups → the same shape as GET /api/rms/synonyms."""
    if groups is None:
        raise ValueError("groups obrigatório / groups required")
    clean = _clean_groups(groups)
    rms.db()
    store.kv_set(KV_SYNONYMS, json.dumps(clean, ensure_ascii=False))
    return synonyms()


def synonyms() -> dict:
    return {"builtin": BUILTIN_SYNONYMS, "user": user_synonyms(), "n_builtin": len(BUILTIN_SYNONYMS)}


def _build_index(groups: list[list[str]]) -> dict[str, list[tuple[str, str]]]:
    """key -> [(key, display)] of its group; groups that share a key are merged."""
    sets: list[dict[str, str]] = []
    for g in groups:
        members: dict[str, str] = {}
        for m in g:
            k = _key(m)
            if k and k not in members:
                members[k] = str(m).strip()
        if len(members) < 2:
            continue
        hit = [s for s in sets if any(k in s for k in members)]
        merged: dict[str, str] = {}
        for s in hit:
            for k, v in s.items():
                merged.setdefault(k, v)
        for k, v in members.items():
            merged.setdefault(k, v)
        sets = [s for s in sets if not any(s is h for h in hit)] + [merged]
    idx: dict[str, list[tuple[str, str]]] = {}
    for s in sets:
        items = list(s.items())
        for k in s:
            idx[k] = items
    return idx


_INDEX: dict = {"sig": None, "idx": None}


def synonym_index() -> dict[str, list[tuple[str, str]]]:
    raw = store.kv_get(KV_SYNONYMS) or ""
    if _INDEX["sig"] != raw or _INDEX["idx"] is None:
        _INDEX["idx"] = _build_index(BUILTIN_SYNONYMS + user_synonyms())
        _INDEX["sig"] = raw
    return _INDEX["idx"]


class _Plan:
    """The expanded tree plus what the response reports: terms, synonyms added, the positive text leaves."""

    def __init__(self, root, idx: dict, off: set):
        self.root, self.idx, self.off = root, idx, off
        self.terms: list[str] = []
        self._term_of: dict[str, int] = {}
        self.synonyms: list[dict] = []
        self._added: set[str] = set()
        self.orig = {lf.key for lf in _leaves(root, True) if lf.kind == "text"}
        self.n = sum(1 for lf in _leaves(root) if lf.kind == "text")
        self.tree = self._expand(root) if root is not None else None
        self.pos = [lf for lf in _leaves(self.tree, True) if lf.kind == "text"]
        self.n_synonyms = sum(len(s["adds"]) for s in self.synonyms)

    def _term(self, key: str, display: str) -> int:
        if key not in self._term_of:
            self._term_of[key] = len(self.terms)
            self.terms.append(display)
        return self._term_of[key]

    def _syn(self, leaf: Leaf, tid: int, extra=()) -> Leaf | Node:
        grp = None if (leaf.prefix or leaf.key in self.off) else self.idx.get(leaf.key)
        if not grp:
            return _or([*extra, leaf]) if extra else leaf
        room = max(0, MAX_LEAVES - self.n)
        adds = [(k, d) for k, d in grp if k != leaf.key and k not in self.orig][:room]
        self.n += len(adds)
        new = [(k, d) for k, d in adds if k not in self._added]
        self._added.update(k for k, _ in adds)
        if new:
            self.synonyms.append({"term": leaf.text, "adds": [d for _, d in new]})
        syn = []
        for k, d in adds:
            s = Leaf("text", d, k.split())
            s.term = tid
            syn.append(s)
        return _or([*extra, leaf, *syn])

    def _expand(self, n):
        if isinstance(n, Leaf):
            if n.kind != "text":
                return n
            tid = self._term(n.key + ("*" if n.prefix else ""), n.text + ("*" if n.prefix else ""))
            n.term = tid
            return self._syn(n, tid)
        if n.op == "not":
            return n
        if n.op == "or":
            return _or([self._expand(k) for k in n.kids])
        kids, adj, out, out_adj, i = n.kids, n.adj, [], [], 0

        def plain(k):
            return isinstance(k, Leaf) and k.kind == "text" and len(k.toks) == 1 and not k.prefix
        while i < len(kids):
            best = None
            if self.idx and plain(kids[i]):
                j = i
                while j + 1 < len(kids) and adj[j + 1] and plain(kids[j + 1]) and j - i < 5:
                    j += 1
                for e in range(j, i, -1):
                    key = " ".join(k.key for k in kids[i:e + 1])
                    if key in self.idx and key not in self.off:
                        best = (e, key)
                        break
            if best:
                e, key = best
                words = kids[i:e + 1]
                display = " ".join(k.text for k in words)
                self.orig.add(key)
                tid = self._term(key, display)
                for w in words:
                    w.term = tid
                phrase = Leaf("text", display, key.split())
                phrase.term = tid
                out.append(self._syn(phrase, tid, extra=[Node("and", list(words), [False] + [True] * (len(words) - 1))]))
                out_adj.append(False)
                i = e + 1
            else:
                out.append(self._expand(kids[i]))
                out_adj.append(adj[i] if i < len(adj) else False)
                i += 1
        return _and(out, out_adj)


# ---------------------------------------------------------------- params

def _s(params, name) -> str:
    v = params.get(name)
    if v is None:
        return ""
    if isinstance(v, (list, tuple)):
        return ",".join(str(x) for x in v)
    return str(v).strip()


def _list(params, name) -> list[str]:
    v = params.get(name)
    if v is None or v == "":
        return []
    items = v if isinstance(v, (list, tuple)) else str(v).split(",")
    return [s for s in (re.sub(r"\s+", " ", str(x)).strip() for x in items) if s][:200]


def _int(params, name, default: int, lo: int, hi: int) -> int:
    v = params.get(name)
    if v is None or v == "":
        return default
    try:
        n = int(str(v).strip())
    except ValueError:
        raise ValueError(f"{name}: inteiro / integer") from None
    return max(lo, min(hi, n))


def _flag(params, name, default: bool) -> bool:
    v = params.get(name)
    if v is None or v == "":
        return default
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() not in ("0", "false", "no", "off", "nao", "não")


def _day(v, end: bool = False) -> str | None:
    """YYYY, YYYY-MM or YYYY-MM-DD → YYYY-MM-DD (the last day of the period when end)."""
    s = str(v or "").strip()
    if not s:
        return None
    try:
        if re.fullmatch(r"\d{4}", s):
            return f"{s}-12-31" if end else f"{s}-01-01"
        if re.fullmatch(r"\d{4}-\d{2}", s):
            y, m = int(s[:4]), int(s[5:])
            first = date(y, m, 1)
            if not end:
                return first.isoformat()
            return (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)).isoformat()
        return date.fromisoformat(s[:10]).isoformat()
    except ValueError:
        raise ValueError(f"data inválida / invalid date: {s!r} (AAAA-MM-DD)") from None


# ---------------------------------------------------------------- security cache (sector / industry), read-only

_BRAPI_LIST: dict = {"epoch": None, "map": {}, "source": None}


def _chunks(xs, n: int = 400):
    xs = list(xs)
    for i in range(0, len(xs), n):
        yield xs[i:i + n]


def security_info(tickers) -> dict[str, dict]:
    """{ticker: {sector, industry, source}} from the worker's caches (no network): brapi's asset list (sector,
    subsector), brapi quote profiles (summaryProfile), the CVM company register (security.cd_cvm → company.sector).
    Tickers without a cached value are left out."""
    want: dict[str, list[str]] = {}
    for t in tickers:
        k = _tkey(t)
        if k:
            want.setdefault(k, []).append(t)
    if not want:
        return {}
    conn = store.db()
    try:
        tabs = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'view')")}
    except sqlite3.Error:
        return {}
    found: dict[str, tuple] = {}
    if "brapi_pro_list" in tabs:
        try:
            r = conn.execute("SELECT payload_json, fetched_epoch, source FROM brapi_pro_list WHERE k='stocks'").fetchone()
            if r is not None:
                if _BRAPI_LIST["epoch"] != r[1]:
                    m = {}
                    for s in json.loads(r[0]) or []:
                        if isinstance(s, dict) and s.get("stock") and (s.get("sector") or s.get("subsector")):
                            m[str(s["stock"]).upper()] = (s.get("sector") or None, s.get("subsector") or None)
                    _BRAPI_LIST.update(epoch=r[1], map=m, source=r[2])
                for k in want:
                    v = _BRAPI_LIST["map"].get(k)
                    if v:
                        found[k] = (v[0], v[1], _BRAPI_LIST["source"] or "brapi")
        except (sqlite3.Error, ValueError, TypeError):
            pass
    miss = [k for k in want if k not in found or not found[k][1]]
    if miss and "brapi_pro_quote" in tabs:
        for chunk in _chunks(miss):
            try:
                rows = conn.execute(f"SELECT ticker, payload_json, source FROM brapi_pro_quote WHERE ticker IN "
                                    f"({','.join('?' * len(chunk))})", chunk).fetchall()
            except sqlite3.Error:
                break
            for r in rows:
                try:
                    prof = (json.loads(r[1]) or {}).get("summaryProfile") or {}
                except (TypeError, ValueError, AttributeError):
                    continue
                if not isinstance(prof, dict):
                    continue
                sec = prof.get("sectorDisp") or prof.get("sector")
                ind = prof.get("industryDisp") or prof.get("industry")
                if sec or ind:
                    k = str(r[0]).upper()
                    old = found.get(k) or (None, None, None)
                    found[k] = (old[0] or sec, old[1] or ind, old[2] or r[2])
    miss = [k for k in want if k not in found]
    if miss and {"security", "company"} <= tabs:
        for chunk in _chunks(miss):
            try:
                rows = conn.execute(
                    "SELECT s.ticker, c.sector FROM security s JOIN company c ON c.cd_cvm = s.cd_cvm WHERE s.ticker IN "
                    f"({','.join('?' * len(chunk))}) AND c.sector IS NOT NULL AND c.sector <> ''", chunk).fetchall()
            except sqlite3.Error:
                break
            for r in rows:
                found.setdefault(str(r[0]).upper(), (r[1], None, "CVM"))
    out = {}
    for k, ts in want.items():
        if k in found:
            sec, ind, src = found[k]
            for t in ts:
                out[t] = {"sector": sec, "industry": ind, "source": src}
    return out


# ---------------------------------------------------------------- the filtered universe

_META = ("id, title, doc_type, template, tickers, tags, topics, team, owner, community, status, source, doc_date, "
         "pinned")


def _jl(s) -> list[str]:
    if not s or s == "[]":
        return []
    try:
        v = json.loads(s)
    except (TypeError, ValueError):
        return []
    return [str(x) for x in v] if isinstance(v, list) else []


def _universe(conn, params, need_sectors: bool) -> dict[int, dict]:
    """Documents that pass every filter (the query aside): {id: meta}."""
    where, args = [], []
    st = _list(params, "status")
    if not st:
        statuses = ["published", "draft"]
    elif [s.lower() for s in st] == ["all"]:
        statuses = None
    else:
        statuses = [s.lower() for s in st]
        bad = [s for s in statuses if s not in rms.STATUSES]
        if bad:
            raise ValueError(f"status: {', '.join(rms.STATUSES)}, all")
    if statuses:
        where.append(f"status IN ({','.join('?' * len(statuses))})")
        args += statuses
    d0, d1 = _day(params.get("from")), _day(params.get("to"), end=True)
    if d0:
        where.append("doc_date >= ?")
        args.append(d0)
    if d1:
        where.append("doc_date <= ?")
        args.append(d1)
    after = _int(params, "after_id", 0, 0, 2 ** 62)
    if after:
        where.append("id > ?")
        args.append(after)
    sql = f"SELECT {_META} FROM rms_doc" + (" WHERE " + " AND ".join(where) if where else "")
    rows = conn.execute(sql, args).fetchall()
    ncom = dict(conn.execute("SELECT doc_id, COUNT(*) FROM rms_comment GROUP BY doc_id").fetchall())
    natt = dict(conn.execute("SELECT doc_id, COUNT(*) FROM rms_attachment GROUP BY doc_id").fetchall())

    types = {t.lower() for t in _list(params, "types") + _list(params, "type")}
    sets = {name: {fold(x) for x in _list(params, name)}
            for name in ("teams", "owners", "communities", "templates", "sources", "tags", "topics", "industries",
                         "sectors")}
    want_t = [_tkey(t) for t in _list(params, "tickers") + _list(params, "ticker")]
    want_t = [t for t in dict.fromkeys(want_t) if t]
    match_all = _s(params, "match").lower() == "all"
    ann = _s(params, "annotations").lower()
    if ann not in ANNOTATIONS:
        raise ValueError("annotations: any | annotated | comments | attachments | none")

    docs: dict[int, dict] = {}
    for r in rows:
        d = dict(r)
        d["tickers"], d["tags"], d["topics"] = _jl(d["tickers"]), _jl(d["tags"]), _jl(d["topics"])
        d["tkeys"] = [_tkey(t) for t in d["tickers"]]
        d["n_comments"], d["n_attachments"] = ncom.get(d["id"], 0), natt.get(d["id"], 0)
        if types and (d["doc_type"] or "").lower() not in types:
            continue
        if want_t:
            have = set(d["tkeys"])
            if (match_all and not all(t in have for t in want_t)) or (not match_all and not have.intersection(want_t)):
                continue
        if ann == "annotated" and not (d["n_comments"] or d["n_attachments"]):
            continue
        if ann == "comments" and not d["n_comments"]:
            continue
        if ann == "attachments" and not d["n_attachments"]:
            continue
        if ann == "none" and (d["n_comments"] or d["n_attachments"]):
            continue
        ok = True
        for name, col in (("teams", "team"), ("owners", "owner"), ("communities", "community"),
                          ("templates", "template"), ("sources", "source")):
            if sets[name] and fold(d[col]) not in sets[name]:
                ok = False
                break
        if ok and sets["tags"] and not sets["tags"].intersection(fold(t) for t in d["tags"]):
            ok = False
        if ok and sets["topics"] and not sets["topics"].intersection(fold(t) for t in d["topics"]):
            ok = False
        if ok:
            docs[d["id"]] = d
    if need_sectors or sets["industries"] or sets["sectors"]:
        info = security_info({t for d in docs.values() for t in d["tickers"]})
        for i in list(docs):
            d = docs[i]
            secs = [info[t] for t in d["tickers"] if t in info]
            d["sector"] = next((s["sector"] for s in secs if s["sector"]), None)
            d["industry"] = next((s["industry"] for s in secs if s["industry"]), None)
            d["sector_set"] = {s["sector"] for s in secs if s["sector"]}
            d["industry_set"] = {s["industry"] for s in secs if s["industry"]}
            if sets["industries"] and not sets["industries"].intersection(fold(x) for x in d["industry_set"]):
                del docs[i]
            elif sets["sectors"] and not sets["sectors"].intersection(fold(x) for x in d["sector_set"]):
                del docs[i]
    return docs


def _texts(conn, ids) -> dict[int, tuple[str, str, list[tuple[str, str]]]]:
    """{id: (title, body, [(attachment name, text)])}."""
    out: dict[int, tuple] = {}
    for chunk in _chunks(ids):
        marks = ",".join("?" * len(chunk))
        for r in conn.execute(f"SELECT id, title, body FROM rms_doc WHERE id IN ({marks})", chunk).fetchall():
            out[r[0]] = (r[1] or "", r[2] or "", [])
        for r in conn.execute(f"SELECT doc_id, name, text FROM rms_attachment WHERE doc_id IN ({marks}) AND text IS NOT "
                              f"NULL AND text <> '' ORDER BY id", chunk).fetchall():
            if r[0] in out:
                out[r[0]][2].append((r[1] or "", r[2]))
    return out


# ---------------------------------------------------------------- evaluation (FTS5 sets or the Python engine)

class _FtsFailed(Exception):
    pass


class _Engine:
    def __init__(self, conn, docs: dict[int, dict], fts: bool):
        self.conn, self.docs, self.fts = conn, docs, fts
        self.universe = set(docs)
        self._cache: dict[str, set] = {}
        self._idx: dict[int, tuple[str, set, int]] | None = None
        self.texts: dict[int, tuple] = {}

    def count_tokens(self, i: int) -> list[str]:
        """Tokens of title, body and attachments (SEP between them) — what `matches` counts."""
        if self._idx is not None and i in self._idx:
            s, _st, end = self._idx[i]
            return s[1:end].split(" ")
        if i not in self.texts:
            self.texts.update(_texts(self.conn, [i]))
        return _doc_tokens(self.texts.get(i, ("", "", [])))

    # FTS5
    def _match(self, expr: str) -> set:
        if expr not in self._cache:
            try:
                rows = self.conn.execute("SELECT rowid FROM rms_fts WHERE rms_fts MATCH ?", (expr,)).fetchall()
            except sqlite3.Error as e:
                raise _FtsFailed(str(e)) from None
            self._cache[expr] = {r[0] for r in rows} & self.universe
        return self._cache[expr]

    def scores(self, leaves: list[Leaf]) -> dict[int, float]:
        """-bm25 (higher = better) of every document that has one of the positive terms."""
        if not leaves:
            return {}
        expr = " OR ".join(dict.fromkeys(_fts_leaf(lf) for lf in leaves))
        try:
            rows = self.conn.execute(f"SELECT rowid, bm25(rms_fts, {FTS_WEIGHTS}) FROM rms_fts WHERE rms_fts MATCH ?",
                                     (expr,)).fetchall()
        except sqlite3.Error:
            return {}
        return {r[0]: -r[1] for r in rows if r[0] in self.universe}

    # Python
    def _index(self) -> dict[int, tuple[str, set, int]]:
        """{id: (" tok tok … ", token set, end of the counted part)}: title, body, attachments, then tickers and
        tags (the rms_fts columns), one tokenisation per document."""
        if self._idx is None:
            self.texts.update(_texts(self.conn, [i for i in self.universe if i not in self.texts]))
            idx = {}
            for i in self.universe:
                d = self.docs[i]
                toks = _doc_tokens(self.texts.get(i, ("", "", [])), d["tickers"], d["tags"])
                counted = " ".join(toks[:_nth_sep(toks, 3)])
                s = " " + counted + " " + " ".join(toks[_nth_sep(toks, 3):]) + " "
                idx[i] = (s, set(toks), len(counted) + 1)
            self._idx = idx
        return self._idx

    def _like_leaf(self, leaf: Leaf) -> set:
        ck = "like:" + leaf.key + ("*" if leaf.prefix else "")
        if ck not in self._cache:
            idx = self._index()
            if len(leaf.toks) == 1 and not leaf.prefix:
                t = leaf.toks[0]
                hit = {i for i, (_s, st, _e) in idx.items() if t in st}
            else:
                pat = " " + leaf.key + ("" if leaf.prefix else " ")
                hit = {i for i, (s, _st, _e) in idx.items() if pat in s}
            self._cache[ck] = hit
        return self._cache[ck]

    def _field(self, leaf: Leaf) -> set:
        f, v, pre = leaf.field, leaf.value, leaf.prefix
        out = set()
        for i, d in self.docs.items():
            if f == "ticker":
                vals = d["tkeys"]
                ok = any(t.startswith(v) for t in vals) if pre else v in vals
            elif f in ("tag", "topic"):
                vals = [fold(x) for x in d["tags" if f == "tag" else "topics"]]
                ok = any(x.startswith(v) for x in vals) if pre else v in vals
            elif f == "type":
                dt = (d["doc_type"] or "").lower()
                vals = [dt, *(fold(x) for x in rms.DOC_TYPES.get(dt, ()))]
                ok = any(x.startswith(v) for x in vals) if pre else v in vals
            elif f in ("owner", "team", "community"):
                s = fold(d[f])
                ok = s.startswith(v) if pre else v in s
            else:  # template, source
                s = fold(d[f])
                ok = s.startswith(v) if pre else s == v
            if ok:
                out.add(i)
        return out

    def ids(self, n) -> set:
        if self.fts:
            expr = fts_expression(n)
            if expr is not None:
                return self._match(expr)
        if isinstance(n, Leaf):
            if n.kind == "field":
                return self._field(n)
            return self._match(_fts_leaf(n)) if self.fts else self._like_leaf(n)
        if n.op == "not":
            return self.universe - self.ids(n.kids[0])
        if n.op == "or":
            out: set = set()
            for k in n.kids:
                out |= self.ids(k)
            return out
        pos = [k for k in n.kids if not (isinstance(k, Node) and k.op == "not")]
        neg = [k.kids[0] for k in n.kids if isinstance(k, Node) and k.op == "not"]
        out = set(self.universe)
        for k in pos:
            out &= self.ids(k)
            if not out:
                return out
        for k in neg:
            out -= self.ids(k)
        return out

    def term_ids(self, leaves: list[Leaf]) -> set:
        """Documents that hold any of these text leaves."""
        if not leaves:
            return set()
        if self.fts:
            return self._match(" OR ".join(dict.fromkeys(_fts_leaf(lf) for lf in leaves)))
        out: set = set()
        for lf in leaves:
            out |= self._like_leaf(lf)
        return out


def _counter(leaves: list[Leaf]):
    """A function tokens -> Counter(term id -> occurrences): longest term first, each occurrence counted once."""
    exact: dict[str, list] = {}
    pref1: list[tuple[str, int]] = []
    for lf in leaves:
        if len(lf.toks) == 1 and lf.prefix:
            pref1.append((lf.toks[0], lf.term))
        else:
            exact.setdefault(lf.toks[0], []).append((lf.toks, lf.prefix, lf.term))
    for v in exact.values():
        v.sort(key=lambda x: (-len(x[0]), x[1]))
    pref1.sort(key=lambda x: -len(x[0]))
    first = frozenset(exact)
    ptuple = tuple(p for p, _ in pref1)

    def count(toks: list) -> Counter:
        # only positions where a term can start; a position inside the previous hit is skipped (same result as a
        # left-to-right scan that jumps over each hit)
        if ptuple:
            cand = [i for i, t in enumerate(toks) if t in first or t.startswith(ptuple)]
        else:
            cand = [i for i, t in enumerate(toks) if t in first]
        c: Counter = Counter()
        n, free = len(toks), 0
        for i in cand:
            if i < free:
                continue
            t = toks[i]
            step = 0
            for ph, pre, term in exact.get(t, ()):
                L = len(ph)
                if i + L > n:
                    continue
                if L > 1:
                    if tuple(toks[i:i + L - 1]) != ph[:-1]:
                        continue
                    last = toks[i + L - 1]
                    if not (last.startswith(ph[-1]) if pre else last == ph[-1]):
                        continue
                c[term] += 1
                step = L
                break
            if not step and ptuple and t.startswith(ptuple):
                for p, term in pref1:
                    if t.startswith(p):
                        c[term] += 1
                        step = 1
                        break
            if step:
                free = i + step
        return c
    return count


def _doc_tokens(text: tuple, tickers=(), tags=()) -> list[str]:
    """Tokens of title, body, attachments' text (joined like rms_fts.extra) and, when given, tickers and tags, with
    a SEP token between the columns."""
    title, body, att = text
    cols = [title or "", body or "", "\n".join(t for _, t in att)]
    if tickers or tags:
        cols += [" ".join(tickers), " ".join(tags)]
    return _TOKSEP.findall(fold(SEP.join(c.replace(SEP, " ") for c in cols)))


def _nth_sep(toks: list, n: int) -> int:
    """Index of the n-th SEP token (len(toks) when there are fewer)."""
    k = 0
    for i, t in enumerate(toks):
        if t == SEP:
            k += 1
            if k == n:
                return i
    return len(toks)


# ---------------------------------------------------------------- excerpts

_MD_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_MD_MARK = re.compile(r"[#*`>|~]+|(?<![^\W_])_+|_+(?![^\W_])")


def _plain(s: str) -> str:
    s = _MD_LINK.sub(r"\1", s or "")
    s = _MD_MARK.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


def _hl_regex(leaves: list[Leaf]):
    alts = []
    for lf in sorted(leaves, key=lambda x: (-len(x.toks), -len(x.key))):
        body = r"[\W_]+".join(re.escape(t) for t in lf.toks)
        alts.append(body + (r"[^\W_]*" if lf.prefix else r"(?![^\W_])"))
    alts = list(dict.fromkeys(alts))
    return re.compile(r"(?<![^\W_])(?:" + "|".join(alts) + ")") if alts else None


def _u16(s: str, i: int) -> int:
    return i + sum(1 for ch in s[:i] if ord(ch) > 0xFFFF)


def _windows(text: str, hits: list[tuple[int, int, str]], room: int, shown: set) -> list[tuple[int, int]]:
    chosen: list[tuple[int, int]] = []
    n = len(text)
    for first_pass in (True, False):
        for s, e, key in hits:
            if len(chosen) >= room:
                return chosen
            if any(a <= s and e <= z for a, z in chosen):
                continue
            if first_pass and key in shown:
                continue
            a = max(0, s - max(0, EXCERPT_CHARS - (e - s)) // 3)
            if a:
                sp = text.find(" ", a, s)
                a = sp + 1 if sp >= 0 else a
            z = min(n, a + EXCERPT_CHARS)
            for ca, cz in chosen:  # never overlap an excerpt already chosen
                if ca <= a < cz:
                    a = cz
                if a < ca < z:
                    z = ca
            if not (a <= s and e <= z):
                continue
            if z < n:
                sp = text.rfind(" ", e, z)
                z = sp if sp > e else z
            chosen.append((a, z))
            shown.add(key)
    return chosen


def excerpts(text: tuple, leaves: list[Leaf], limit: int = 3) -> list[dict]:
    """Up to `limit` passages (~240 chars) around the hits, body first then the attachments' text:
    [{text, hl: [[start, end]], source: body|attachment, name?}] — offsets in UTF-16 code units (JS indices) of the
    excerpt's own text."""
    rx = _hl_regex(leaves)
    if rx is None:
        return []
    _title, body, att = text
    out: list[dict] = []
    shown: set = set()
    for source, name, raw in [("body", None, body), *(("attachment", nm, t) for nm, t in att)]:
        if len(out) >= limit:
            break
        plain = _plain(raw[:EXCERPT_SCAN * 2])[:EXCERPT_SCAN]
        f = fold_same(plain)
        hits = [(m.start(), m.end(), re.sub(r"[\W_]+", " ", m.group(0))) for m in rx.finditer(f)]
        if not hits:
            continue
        for a, z in sorted(_windows(plain, hits, limit - len(out), shown)):
            pre = "…" if a > 0 else ""
            seg = pre + plain[a:z] + ("…" if z < len(plain) else "")
            hl = [[_u16(seg, s - a + len(pre)), _u16(seg, e - a + len(pre))] for s, e, _k in hits if s >= a and e <= z]
            item = {"text": seg, "hl": hl, "source": source}
            if name is not None:
                item["name"] = name
            out.append(item)
    return out


# ---------------------------------------------------------------- search

def _plan(params) -> _Plan:
    root = parse(_s(params, "q"))
    idx = synonym_index() if _flag(params, "synonyms", True) else {}
    off = {_key(x) for x in _list(params, "syn_off")}
    return _Plan(root, idx, off)


def _core(params, need_sectors: bool):
    """(plan, docs, matched ids, engine, engine name, fallback reason)."""
    conn = rms.db()
    plan = _plan(params)
    docs = _universe(conn, params, need_sectors)
    fts = rms.fts_available()
    if fts:
        rms.ensure_index()  # rows a cloud-sync version or a restore replaced: re-indexed before they are searched
    name = "fts5" if fts else "like"
    if plan.tree is None:
        return plan, docs, set(docs), _Engine(conn, docs, fts), name, None
    fallback = None
    if fts:
        eng = _Engine(conn, docs, True)
        try:
            return plan, docs, eng.ids(plan.tree), eng, name, None
        except _FtsFailed as e:
            fallback = f"FTS5: {e}"
    eng = _Engine(conn, docs, False)
    return plan, docs, eng.ids(plan.tree), eng, "like", fallback


def _query_out(params, plan: _Plan, engine: str, fallback) -> dict:
    out = {"q": _s(params, "q"), "parsed": show(plan.root), "terms": plan.terms, "synonyms": plan.synonyms,
           "n_synonyms": plan.n_synonyms, "engine": engine,
           "fields": [{"field": lf.field, "value": lf.text.split(":", 1)[1], "prefix": lf.prefix}
                      for lf in _leaves(plan.root) if lf.kind == "field"]}
    if fallback:
        out["fallback"] = fallback
    return out


def _facets(docs: dict, ids) -> dict:
    fac = {k: Counter() for k in FACETS}
    for i in ids:
        d = docs[i]
        fac["type"][d["doc_type"]] += 1
        for k, col in (("team", "team"), ("owner", "owner"), ("community", "community"), ("template", "template"),
                       ("source", "source")):
            if d.get(col):
                fac[k][d[col]] += 1
        for t in dict.fromkeys(d["tags"]):
            fac["tag"][t] += 1
        for t in dict.fromkeys(d["topics"]):
            fac["topic"][t] += 1
        for t in dict.fromkeys(d["tickers"]):
            fac["ticker"][t] += 1
        for x in d.get("sector_set") or ():
            fac["sector"][x] += 1
        for x in d.get("industry_set") or ():
            fac["industry"][x] += 1
    return {k: dict(c.most_common(FACET_CAP)) for k, c in fac.items()}


def search(params: dict) -> dict:
    """The documents that match a query and filters (params: the query names of GET /api/rms/search, strings or
    lists; plus after_id and ids_only) → {query, total, docs, facets} or, with ids_only, {ids, total}."""
    t0 = time.perf_counter()
    params = params or {}
    ids_only = _flag(params, "ids_only", False)
    sort = (_s(params, "sort") or "relevance").lower()
    if sort not in SORTS:
        raise ValueError(f"sort: {' | '.join(SORTS)}")
    limit = _int(params, "limit", 100, 1, MAX_LIMIT)
    offset = _int(params, "offset", 0, 0, 10 ** 7)
    details = _flag(params, "details", False)
    plan, docs, ids, eng, engine, fallback = _core(params, need_sectors=not ids_only)
    conn = eng.conn

    def date_key(i):
        return (docs[i]["doc_date"] or "", i)

    scores: dict[int, float] = {}
    matches: dict[int, int] = {}
    count = _counter(plan.pos) if plan.pos else None

    def count_for(want):
        need = [i for i in want if i not in matches]
        if not need:
            return
        if count is None:
            matches.update((i, 0) for i in need)
            return
        miss = [i for i in need if i not in eng.texts]
        if miss:
            eng.texts.update(_texts(conn, miss))  # one query per 400 ids, not one per document
        for i in need:
            matches[i] = sum(count(eng.count_tokens(i)).values())

    if sort == "relevance" and plan.pos:
        if engine == "fts5":
            scores = eng.scores(plan.pos)
            order = sorted(ids, key=lambda i: (scores.get(i, 0.0), *date_key(i)), reverse=True)
        else:
            count_for(ids)
            order = sorted(ids, key=lambda i: (matches[i], *date_key(i)), reverse=True)
    elif sort == "matches" and plan.pos:
        count_for(ids)
        order = sorted(ids, key=lambda i: (matches[i], *date_key(i)), reverse=True)
    else:
        order = sorted(ids, key=date_key, reverse=True)

    if ids_only:
        return {"ids": order, "total": len(order), "engine": engine}

    page = order[offset:offset + limit]
    count_for(page)
    if engine == "fts5" and plan.pos and not scores:
        scores = eng.scores(plan.pos)
    rows = {}
    for chunk in _chunks(page):
        for r in conn.execute(f"SELECT * FROM rms_doc WHERE id IN ({','.join('?' * len(chunk))})", chunk).fetchall():
            rows[r["id"]] = dict(r)
    if details and plan.pos:
        miss = [i for i in page if i not in eng.texts]
        if miss:
            eng.texts.update(_texts(conn, miss))
    out_docs = []
    for i in page:
        if i not in rows:
            continue
        d, m = rows[i], docs[i]
        if not plan.pos:
            score = None
        elif engine == "fts5":
            score = round(scores.get(i, 0.0), 4)
        else:
            score = matches.get(i, 0)
        s = rms.summary(d)
        s.update({"n_comments": m["n_comments"], "n_attachments": m["n_attachments"], "matches": matches.get(i, 0),
                  "score": score, "industry": m.get("industry"), "sector": m.get("sector")})
        if details:
            s["excerpts"] = excerpts(eng.texts.get(i, ("", "", [])), plan.pos) if plan.pos else []
        out_docs.append(s)
    return {"query": _query_out(params, plan, engine, fallback), "total": len(order), "docs": out_docs,
            "facets": _facets(docs, ids), "sort": sort if plan.pos or sort == "date" else "date", "limit": limit,
            "offset": offset, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1)}


# ---------------------------------------------------------------- trends

def _period_key(d: date, by: str) -> str:
    if by == "month":
        return f"{d.year}-{d.month:02d}"
    if by == "quarter":
        return f"{d.year}-Q{(d.month - 1) // 3 + 1}"
    iy, iw, _ = d.isocalendar()
    return f"{iy}-W{iw:02d}"


def _periods(end: date, by: str, span: int) -> list[tuple[str, date]]:
    out = []
    if by == "month":
        y, m = end.year, end.month
        for _ in range(span):
            out.append((f"{y}-{m:02d}", date(y, m, 1)))
            y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    elif by == "quarter":
        y, q = end.year, (end.month - 1) // 3
        for _ in range(span):
            out.append((f"{y}-Q{q + 1}", date(y, 3 * q + 1, 1)))
            y, q = (y - 1, 3) if q == 0 else (y, q - 1)
    else:
        monday = end - timedelta(days=end.weekday())
        for k in range(span):
            d = monday - timedelta(weeks=k)
            out.append((_period_key(d, "week"), d))
    return out[::-1]


def trends(params: dict) -> dict:
    """Matching documents per period (zero-filled), top tickers / tags / types / owners and documents per query term
    (params: the search filters plus by=month|week|quarter, span=number of periods, default 24)."""
    t0 = time.perf_counter()
    params = params or {}
    by = (_s(params, "by") or "month").lower()
    if by not in BYS:
        raise ValueError(f"by: {' | '.join(BYS)}")
    span = _int(params, "span", 24, 1, 520)
    details = _flag(params, "details", False)
    plan, docs, ids, eng, engine, fallback = _core(params, need_sectors=False)
    end = date.fromisoformat(_day(params.get("to"), end=True) or rms.today()[:10])
    periods = _periods(end, by, span)
    pos = {k: j for j, (k, _d) in enumerate(periods)}
    buckets = [{"period": k, "start": d.isoformat(), "n": 0} for k, d in periods]
    inside = []
    for i in sorted(ids, key=lambda x: (docs[x]["doc_date"] or "", x)):
        try:
            k = _period_key(date.fromisoformat((docs[i]["doc_date"] or "")[:10]), by)
        except ValueError:
            continue
        j = pos.get(k)
        if j is None:
            continue
        buckets[j]["n"] += 1
        if details:
            buckets[j].setdefault("docs", []).append(i)
        inside.append(i)
    tk, tg, ty, ow = Counter(), Counter(), Counter(), Counter()
    for i in inside:
        d = docs[i]
        tk.update(set(d["tickers"]))
        tg.update(set(d["tags"]))
        ty[d["doc_type"]] += 1
        if d.get("owner"):
            ow[d["owner"]] += 1
    in_set = set(inside)
    terms = []
    for tid, label in enumerate(plan.terms):
        lv = [lf for lf in plan.pos if lf.term == tid]
        try:
            n = len(eng.term_ids(lv) & in_set)
        except _FtsFailed:
            n = len(_Engine(eng.conn, docs, False).term_ids(lv) & in_set)
        terms.append({"term": label, "n": n})
    return {"query": _query_out(params, plan, engine, fallback), "by": by, "span": span, "total": len(ids),
            "in_span": len(inside), "buckets": buckets,
            "by_ticker": [{"ticker": t, "n": n} for t, n in tk.most_common(TREND_TOP)],
            "by_tag": [{"tag": t, "n": n} for t, n in tg.most_common(TREND_TOP)],
            "by_type": [{"doc_type": t, "n": n, "label_pt": rms.DOC_TYPES.get(t, (t, t))[0],
                         "label_en": rms.DOC_TYPES.get(t, (t, t))[1]} for t, n in ty.most_common(TREND_TOP)],
            "by_owner": [{"owner": t, "n": n} for t, n in ow.most_common(TREND_TOP)],
            "terms": terms, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1)}


# ---------------------------------------------------------------- routes

def h_search(q):
    """Search the user's research documents (RMS Notebook): boolean query with synonyms, filters, facets, matches.

    q: q= query: words, "phrases", and/or/not, -word, (groups), prefix*, ticker:/tag:/type:/owner:/team:/topic:;
    tickers= comma list of securities; match= any (default) or all, for tickers; types= document types;
    teams= publishing teams; owners= RMS owners; tags= tags; communities= communities; topics= topics;
    industries= industries (security cache); sectors= sectors (security cache); templates= templates (pages);
    sources= manual|import|email…; annotations= any|annotated|comments|attachments|none;
    status= published and draft by default, or archived, or all; from= YYYY-MM-DD (doc date); to= YYYY-MM-DD;
    synonyms= 1 (default) or 0; syn_off= terms whose synonyms stay off; details= 1 adds excerpts with highlights;
    sort= relevance|date|matches; limit= 100 (max 500); offset= 0; after_id= only documents above this id;
    ids_only= 1 returns only the ids and total
    """
    return search(q)


def h_trends(q):
    """Research documents per month / week / quarter for a query and filters (RMS Notebook → Trends).

    q: q= query (same language as /api/rms/search); by= month|week|quarter; span= number of periods, 24 by default;
    details= 1 lists the document ids of each period; tickers= securities; match= any|all; types= document types;
    teams= teams; owners= owners; tags= tags; topics= topics; status= statuses; from= YYYY-MM-DD; to= YYYY-MM-DD
    (the last period ends there, default today); synonyms= 1 or 0
    """
    return trends(q)


def h_synonyms(q):
    """Synonym groups the research search expands: built-in finance groups (EN + PT-BR) and the user's own."""
    return synonyms()


def h_post(body):
    """POST /api/rms/search: {op: "synonyms", groups: [["term", "synonym", …], …]} replaces the user's synonym
    groups (→ the GET /api/rms/synonyms shape); {op: "search", …} and {op: "trends", …} run those reads with a JSON
    body (the same names as their query, list values allowed)."""
    body = body if isinstance(body, dict) else {}
    op = str(body.get("op") or "").strip().lower()
    if op == "synonyms":
        return set_synonyms(body.get("groups"))
    params = {k: v for k, v in body.items() if k != "op"}
    if op == "search":
        return search(params)
    if op == "trends":
        return trends(params)
    raise ValueError("op: synonyms | search | trends")


ROUTES_GET = [
    (r"^/api/rms/search$", h_search),
    (r"^/api/rms/trends$", h_trends),
    (r"^/api/rms/synonyms$", h_synonyms),
]
ROUTES_POST = [
    (r"^/api/rms/search$", h_post),
]
