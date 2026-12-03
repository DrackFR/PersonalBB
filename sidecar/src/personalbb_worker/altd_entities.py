"""ALTD entity registry (docs/altd.md section 7, WP5): which public signals belong to a company.

- Curated mappings live in altd_entities.json (one object per security id as the UI sends it: WING.US, MGLU3), with
  the keys of the contract: name, country, currency, sector, cik, fiscal (an altd_truth rule), kpis, spend (panel
  ids), atp ([{"spider", "country"?}]), domains, wiki ({"en"?, "pt"?}), trends ([{"term", "geo"}]), apps ({"ios",
  "android", "genre", "cc"}), brands ([{"id", "label", ...same keys}]) and notes ([{"pt", "en"}]).
- The user's overrides are kept in kv under "altd:map:<SEC>" (PERSONAL: the user wrote them; never synced, never
  given to the assistant without the personal opt-in). get() lays an override over the curated entity: a key the
  override names replaces the curated value, a key set to null removes it, the other keys stay curated. A saved
  mapping is the whole mapping as the user sees it (the UI editor sends all of it): set_override stores the curated
  keys it leaves out as null, so a key deleted in the editor stays deleted; keys the curated file gains later show.
- A key left out means the default: spend = spend.for_ticker(sec), kpis = altd_truth.kpis_for(sec). An entity without
  a mapping key of its own uses the union of its brands' values for that key (YUM = Taco Bell + KFC + Pizza Hut).
- METRICS is the metric catalogue of section 7 and PROVIDERS its groups.

Stdlib only. Source modules (normalisers) are imported lazily inside set_override, so importing this module is cheap
(altd_capture imports it lazily for the capture universe)."""

import copy
import json
import re
import threading
from pathlib import Path

from . import store

KV_PREFIX = "altd:map:"  # + SEC -> the user's override (JSON object)
JSON_PATH = Path(__file__).with_name("altd_entities.json")
MAX_JSON = 20_000  # characters of one stored override
MAX_LIST = 20      # entries of one list key (spiders, domains, terms, app ids, brands, notes, kpis, panels)
MAX_TEXT = 200     # characters of a text field (name, sector, label, ...)
MAX_NOTE = 600     # characters of one note language

TEXT_KEYS = ("name", "sector")
# the contract keys of an entity mapping; any other key is kept as plain JSON (the UI warns about it)
KNOWN_KEYS = ("name", "country", "currency", "sector", "cik", "fiscal", "kpis", "spend", "atp", "domains", "wiki",
              "trends", "apps", "brands", "notes")
BRAND_ONLY = ("id", "label")
MARKS = ("sec", "custom")  # added by get(); dropped from an override

_SEC = re.compile(r"[A-Z0-9][A-Z0-9.\-]{0,23}")
_B3 = re.compile(r"[A-Z0-9]{4}\d{1,2}")
_BRAND_ID = re.compile(r"^[a-z0-9][a-z0-9_\-]{0,39}$")
_LANG = re.compile(r"^[a-z]{2,3}$")

PROVIDERS = {
    "sm": {"label": ["Second Measure (modelado)", "Second Measure (modeled)"],
           "note": {"pt": "Sinais modelados de painéis públicos de gasto por categoria e da contagem de lojas: não são "
                          "dados de cartão da empresa.",
                    "en": "Signals modeled from public category spending panels and the store count: not the "
                          "company's own card data."}},
    "feeds": {"label": ["Feeds licenciados", "Licensed feeds"],
              "note": {"pt": "Métricas de um feed de painel importado em SMF (dados que você licenciou).",
                       "en": "Metrics of a panel feed imported in SMF (data you licensed)."}},
    "store": {"label": ["Lojas", "Stores"],
              "note": {"pt": "Listagens dos localizadores de lojas (All the Places): presença, não tráfego.",
                       "en": "Store-locator listings (All the Places): footprint, not traffic."}},
    "web": {"label": ["Web e busca", "Web and search"],
            "note": {"pt": "Atenção pública: visualizações na Wikipedia, interesse no Google Trends e posição de "
                           "popularidade do domínio (não são visitas).",
                     "en": "Public attention: Wikipedia pageviews, Google Trends interest and the domain's popularity "
                           "rank (not visits)."}},
    "apps": {"label": ["Apps", "Apps"],
             "note": {"pt": "Contadores das lojas de apps capturados por dia: avaliações não são downloads.",
                      "en": "App store counters captured daily: ratings are not downloads."}},
}


def _m(provider, pt, en, kind, freq, unit, basis, history, key, invert=False, brand=True):
    return {"provider": provider, "label": [pt, en], "kind": kind, "freq": freq, "unit": unit, "basis": basis,
            "history": history, "invert": invert, "key": key, "brand": brand}


# id -> {"provider", "label": [pt, en], "kind", "freq", "unit", "basis", "history": backfilled|captured|on_demand,
# "invert" (lower is better), "key" (the mapping key it needs), "brand" (has per-brand series)}
METRICS = {
    "sm_modeled": _m("sm", "Vendas observadas (modelado)", "Observed Sales (modeled)", "growth", "M", "pct",
                     "modeled", "backfilled", "atp|spend"),
    "sm_category": _m("sm", "Gasto da categoria", "Category spend", "flow", "M", "panel", "category_panel",
                      "backfilled", "spend", brand=False),
    "feed_sales": _m("feeds", "Vendas observadas (feed)", "Observed Sales (feed)", "flow", "D", "currency",
                     "licensed_panel", "backfilled", "feed", brand=False),
    "feed_transactions": _m("feeds", "Transações observadas (feed)", "Observed Transactions (feed)", "flow", "D",
                            "count", "licensed_panel", "backfilled", "feed", brand=False),
    "feed_customers": _m("feeds", "Clientes observados (feed)", "Observed Customers (feed)", "stock", "M", "count",
                         "licensed_panel", "backfilled", "feed", brand=False),
    "feed_atv": _m("feeds", "Ticket médio (feed)", "Average Transaction Value (feed)", "level", "M", "currency",
                   "licensed_panel", "backfilled", "feed", brand=False),
    "feed_tpc": _m("feeds", "Transações por cliente (feed)", "Transactions per Customer (feed)", "level", "M", "ratio",
                   "licensed_panel", "backfilled", "feed", brand=False),
    "feed_spc": _m("feeds", "Vendas por cliente (feed)", "Sales per Customer (feed)", "level", "M", "currency",
                   "licensed_panel", "backfilled", "feed", brand=False),
    "store_count": _m("store", "Contagem de lojas (All the Places)", "Store count (All the Places)", "stock", "W",
                      "count", "store_locator", "backfilled", "atp"),
    "wiki_views": _m("web", "Visualizações na Wikipedia", "Wikipedia pageviews", "flow", "D", "views", "pageviews",
                     "on_demand", "wiki"),
    "gtrends": _m("web", "Interesse no Google Trends", "Google Trends interest", "index", "W", "index_0_100",
                  "search_interest", "on_demand", "trends"),
    "web_rank": _m("web", "Posição de popularidade (Tranco)", "Tranco popularity rank", "rank", "D", "rank",
                   "popularity_rank", "captured", "domains", invert=True),
    "ios_ratings": _m("apps", "Fluxo de avaliações iOS", "iOS rating flow", "flow", "D", "ratings/day", "app_store",
                      "captured", "apps.ios"),
    "android_installs": _m("apps", "Instalações Android (fluxo)", "Android installs (flow)", "flow", "D",
                           "installs/day", "app_store", "captured", "apps.android"),
    "ios_rank": _m("apps", "Posição na App Store (categoria)", "App Store category rank", "rank", "D", "rank",
                   "app_store", "captured", "apps.ios", invert=True),
}

_lock = threading.Lock()
_curated_cache: dict = {}


# ------------------------------------------------------------------ ids

def is_supported(sec: str) -> bool:
    """A US share (.US) or a B3 share: the markets altd_truth serves."""
    return (sec.endswith(".US") and len(sec) > 3) or bool(_B3.fullmatch(sec))


def norm_sec(raw) -> str:
    """'WING US Equity', 'wing.us', 'WING' (curated), 'MGLU3.SA', 'PETR4 BZ' -> 'WING.US' / 'MGLU3' / 'PETR4'.
    ValueError when it is not a security id."""
    text = " ".join(str(raw or "").split())
    if not text:
        raise ValueError("sec: obrigatório / sec: required")
    from . import xl  # lazy: the Excel add-in's parser of Bloomberg-style ids
    try:
        s = xl.norm_sec(text)
    except LookupError as e:  # xl.XLError
        raise ValueError(str(e)) from None
    s = s.upper()
    if s.endswith(".SA"):
        s = s[:-3]
    if not _SEC.fullmatch(s):
        raise ValueError(f"código de ativo inválido: {raw!r} / invalid security id: {raw!r}")
    if "." not in s and not _B3.fullmatch(s) and (f"{s}.US" in _curated() or re.fullmatch(r"[A-Z]{1,5}", s)):
        s = f"{s}.US"  # a bare ticker of letters only: a US share (as spend.for_ticker reads it)
    return s


def _default_country(sec: str) -> tuple[str | None, str | None]:
    if sec.endswith(".US"):
        return "US", "USD"
    if _B3.fullmatch(sec):
        return "BR", "BRL"
    return None, None


# ------------------------------------------------------------------ curated file and overrides

def _curated() -> dict:
    with _lock:
        if "entities" not in _curated_cache:
            data = json.loads(JSON_PATH.read_text(encoding="utf-8"))
            _curated_cache["entities"] = {str(k).upper(): v for k, v in (data.get("entities") or {}).items()}
        return _curated_cache["entities"]


def curated_ids() -> list[str]:
    return sorted(_curated())


def _override(sec: str) -> dict | None:
    try:
        raw = store.kv_get(KV_PREFIX + sec)
    except Exception:  # noqa: BLE001 — a read-only or damaged store still serves the curated mappings
        return None
    if not raw:
        return None
    try:
        d = json.loads(raw)
    except ValueError:
        return None
    return d if isinstance(d, dict) and d else None


def _override_ids() -> list[str]:
    try:
        rows = store.db().execute("SELECT k FROM kv WHERE k >= ? AND k < ?", (KV_PREFIX, KV_PREFIX[:-1] + ";"))
        return sorted(r[0][len(KV_PREFIX):] for r in rows if r[0].startswith(KV_PREFIX))
    except Exception:  # noqa: BLE001
        return []


def get(sec: str, curated_only: bool = False) -> dict | None:
    """The entity of a security: the curated mapping with the user's override laid over it (curated_only=True leaves
    the override out), plus "sec" and "custom" (an override exists and was applied). None when neither exists."""
    s = norm_sec(sec)
    cur = _curated().get(s)
    ov = None if curated_only else _override(s)
    if cur is None and ov is None:
        return None
    out = copy.deepcopy(cur) if cur else {}
    for k, v in (ov or {}).items():
        if k in MARKS:
            continue
        if v is None:
            out.pop(k, None)
        else:
            out[k] = copy.deepcopy(v)
    country, currency = _default_country(s)
    if not out.get("country") and country:
        out["country"] = country
    if not out.get("currency") and currency:
        out["currency"] = currency
    out["sec"] = s
    out["custom"] = bool(ov)
    return out


def all_mappings(curated_only: bool = False) -> list[dict]:
    """Every mapped entity (curated and the user's overrides): the capture universe of altd_capture.universe()."""
    ids = set(_curated()) | (set() if curated_only else set(_override_ids()))
    out = []
    for s in sorted(ids):
        try:
            e = get(s, curated_only=curated_only)
        except ValueError:
            continue
        if e:
            out.append(e)
    return out


def _same_as_curated(clean: dict, sec: str) -> bool:
    """Whether a checked mapping is the curated one as get() shows it (default country / currency included)."""
    view = get(sec, curated_only=True) if sec in _curated() else None
    if not view:
        return False
    try:
        base = clean_mapping({k: v for k, v in view.items() if k not in MARKS}, country=_default_country(sec)[0])
    except ValueError:
        return False
    return {k: v for k, v in clean.items() if v is not None} == base


def set_override(sec: str, mapping: dict | None) -> dict:
    """Check and store the user's mapping for a security (None or {} removes it: back to the curated mapping). The
    mapping is the whole mapping the user wants: curated keys it leaves out are stored as null (removed); a mapping
    equal to the curated one removes the override. ValueError on a bad mapping (the message names the key).
    -> the merged entity (get), or {"sec", "custom": False} when the security has no mapping left."""
    s = norm_sec(sec)
    if not is_supported(s):
        raise ValueError(f"{s}: ALTD cobre ações dos EUA (.US) e da B3 / ALTD covers US (.US) and B3 shares")
    key = KV_PREFIX + s
    clean = None
    if mapping is not None and mapping != {}:
        if not isinstance(mapping, dict):
            raise ValueError("mapping: objeto JSON ou null / mapping: a JSON object or null")
        # a mapping without "country" gets the security's (get() shows it so): the default geo of its trends terms
        clean = clean_mapping(mapping, country=_default_country(s)[0])
        if _same_as_curated(clean, s):
            clean = None
        else:
            for k in _curated().get(s) or {}:
                if k not in clean and k not in MARKS:
                    clean[k] = None  # left out of the saved mapping: removed
    if clean is None:
        conn = store.db()
        conn.execute("DELETE FROM kv WHERE k=?", (key,))
        conn.commit()
    else:
        text = json.dumps(clean, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        if len(text) > MAX_JSON:
            raise ValueError(f"mapping: grande demais (máx. {MAX_JSON} caracteres) / mapping: too large "
                             f"(max {MAX_JSON} characters)")
        store.kv_set(key, text)
    return get(s) or {"sec": s, "custom": False}


# ------------------------------------------------------------------ validation (lazy imports: source normalisers)

def _err(where: str, pt: str, en: str) -> ValueError:
    return ValueError(f"mapping.{where}: {pt} / mapping.{where}: {en}")


def _text(v, where: str, limit: int = MAX_TEXT) -> str:
    if not isinstance(v, str) or not v.strip():
        raise _err(where, "texto não vazio", "non-empty text")
    s = " ".join(v.split())
    if len(s) > limit:
        raise _err(where, f"no máximo {limit} caracteres", f"at most {limit} characters")
    return s


def _list(v, where: str) -> list:
    if not isinstance(v, list):
        raise _err(where, "deve ser uma lista", "must be a list")
    if len(v) > MAX_LIST:
        raise _err(where, f"no máximo {MAX_LIST} itens", f"at most {MAX_LIST} items")
    return v


def _label(v, where: str):
    if isinstance(v, str):
        return _text(v, where)
    if isinstance(v, list) and len(v) == 2 and all(isinstance(x, str) for x in v) and any(x.strip() for x in v):
        return [" ".join(x.split())[:MAX_TEXT] for x in v]
    if isinstance(v, dict) and any(isinstance(v.get(k), str) and v[k].strip() for k in ("pt", "en")):
        return {k: " ".join(str(v.get(k) or "").split())[:MAX_TEXT] for k in ("pt", "en")}
    raise _err(where, "texto, [pt, en] ou {pt, en}", "text, [pt, en] or {pt, en}")


def _note(v, where: str) -> dict:
    if isinstance(v, str):
        t = _text(v, where, MAX_NOTE)
        return {"pt": t, "en": t}
    if isinstance(v, dict) and any(isinstance(v.get(k), str) and v[k].strip() for k in ("pt", "en")):
        pt = " ".join(str(v.get("pt") or v.get("en") or "").split())[:MAX_NOTE]
        en = " ".join(str(v.get("en") or v.get("pt") or "").split())[:MAX_NOTE]
        return {"pt": pt, "en": en}
    raise _err(where, "nota {pt, en} ou texto", "a {pt, en} note or text")


def _extra(v, where: str, depth: int = 0):
    """An unknown key's value: kept as given (the UI warns), if it is plain JSON of limited depth."""
    if depth > 4:
        raise _err(where, "aninhamento demais", "nested too deep")
    if v is None or isinstance(v, (bool, int, float)):
        return v
    if isinstance(v, str):
        return v[:MAX_NOTE]
    if isinstance(v, list):
        return [_extra(x, where, depth + 1) for x in _list(v, where)]
    if isinstance(v, dict):
        return {str(k)[:60]: _extra(x, where, depth + 1) for k, x in list(v.items())[:MAX_LIST]}
    raise _err(where, "valor JSON inválido", "invalid JSON value")


def clean_mapping(m: dict, brand: bool = False, where: str = "", country: str | None = None) -> dict:
    """The checked and normalised mapping (an entity, or with brand=True one of its brands). ValueError on bad input.
    Keys set to null are kept as null (they clear the curated value). A trends term saved without a geo gets the
    mapping's own country, else `country` (set_override passes the security's; a brand gets its entity's), the
    region the reader would search it in -- a brand of a Brazilian company is not searched in the US."""
    from . import altd_truth, spend  # lazy: KPI ids, fiscal rules, panel ids
    from .sources import alltheplaces, appstores, gtrends, tranco, wikiviews
    if not isinstance(m, dict):
        raise _err(where or "mapping", "deve ser um objeto", "must be an object")
    out: dict = {}
    pre = f"{where}." if where else ""
    own = m.get("country").strip().upper() if isinstance(m.get("country"), str) else ""
    home = own if re.fullmatch(r"[A-Z]{2}", own) else (country or None)
    for k, v in m.items():
        k = str(k)
        at = f"{pre}{k}"
        if k in MARKS:
            continue
        if v is None:
            if brand and k in BRAND_ONLY:
                raise _err(at, "obrigatório numa marca", "required in a brand")
            out[k] = None
            continue
        if k in TEXT_KEYS:
            out[k] = _text(v, at)
        elif k == "country":
            c = _text(v, at).upper()
            if not re.fullmatch(r"[A-Z]{2}", c):
                raise _err(at, "código de país de 2 letras (US, BR)", "2-letter country code (US, BR)")
            out[k] = c
        elif k == "currency":
            c = _text(v, at).upper()
            if not re.fullmatch(r"[A-Z]{3}", c):
                raise _err(at, "código de moeda de 3 letras (USD, BRL)", "3-letter currency code (USD, BRL)")
            out[k] = c
        elif k == "cik":
            c = str(v).strip()
            if not re.fullmatch(r"\d{1,10}", c):
                raise _err(at, "só dígitos", "digits only")
            out[k] = c
        elif k == "fiscal":
            if not isinstance(v, dict):
                raise _err(at, "regra fiscal {type, ...}", "a fiscal rule {type, ...}")
            rule = {x: v[x] for x in ("type", "months", "weekday", "anchor_day", "weeks", "days") if x in v}
            try:
                altd_truth._check_rule(rule)
            except ValueError as e:
                raise _err(at, str(e), str(e)) from None
            out[k] = rule
        elif k == "kpis":
            ids = []
            for i, x in enumerate(_list(v, at)):
                kid = str(x or "").strip().lower()
                if kid not in altd_truth.KPI_DEFS:
                    raise _err(f"{at}[{i}]", f"KPI desconhecido {x!r} ({', '.join(altd_truth.KPI_DEFS)})",
                               f"unknown KPI {x!r} ({', '.join(altd_truth.KPI_DEFS)})")
                if kid not in ids:
                    ids.append(kid)
            out[k] = ids
        elif k == "spend":
            reg = spend.panels()
            ids = []
            for i, x in enumerate(_list(v, at)):
                pid = str(x or "").strip()
                if pid not in reg:
                    raise _err(f"{at}[{i}]", f"painel desconhecido {pid!r} (veja SMF / spend)",
                               f"unknown panel {pid!r} (see SMF / spend)")
                if pid not in ids:
                    ids.append(pid)
            out[k] = ids
        elif k == "atp":
            rows = []
            for i, x in enumerate(_list(v, at)):
                name, cc = (x.get("spider"), x.get("country")) if isinstance(x, dict) else (x, None)
                try:
                    sp = alltheplaces.norm_spider(name)
                except ValueError as e:
                    raise _err(f"{at}[{i}].spider", str(e), str(e)) from None
                row = {"spider": sp}
                if cc:
                    c = str(cc).strip().upper()
                    if not re.fullmatch(r"[A-Z]{2}", c):
                        raise _err(f"{at}[{i}].country", "código de país de 2 letras", "2-letter country code")
                    row["country"] = c
                if row not in rows:
                    rows.append(row)
            out[k] = rows
        elif k == "domains":
            doms = []
            for i, x in enumerate(_list(v, at)):
                try:
                    d = tranco.normalize_domain(x)
                except ValueError as e:
                    raise _err(f"{at}[{i}]", str(e), str(e)) from None
                if d not in doms:
                    doms.append(d)
            out[k] = doms
        elif k == "wiki":
            if not isinstance(v, dict):
                raise _err(at, '{"en": artigo, "pt": artigo}', '{"en": article, "pt": article}')
            w = {}
            for lang, art in list(v.items())[:6]:
                if not _LANG.match(str(lang)):
                    raise _err(f"{at}.{lang}", "idioma de 2 letras (en, pt)", "2-letter language (en, pt)")
                try:
                    w[str(lang)] = wikiviews.norm_article(art).replace("_", " ")
                except ValueError as e:
                    raise _err(f"{at}.{lang}", str(e), str(e)) from None
            out[k] = w
        elif k == "trends":
            rows = []
            for i, x in enumerate(_list(v, at)):
                term, geo = (x.get("term"), x.get("geo")) if isinstance(x, dict) else (x, None)
                try:
                    (t,) = gtrends.norm_terms([term])
                    g = gtrends.norm_geo(geo if geo is not None else (home or "US"))
                except ValueError as e:
                    raise _err(f"{at}[{i}]", str(e), str(e)) from None
                row = {"term": t, "geo": g}
                if row not in rows:
                    rows.append(row)
            out[k] = rows
        elif k == "apps":
            if not isinstance(v, dict):
                raise _err(at, '{"ios": [ids], "android": [pacotes], "cc": [países]}',
                           '{"ios": [ids], "android": [packages], "cc": [countries]}')
            a: dict = {}
            try:
                if v.get("ios"):
                    a["ios"] = appstores.norm_ids(_list(v["ios"], f"{at}.ios"))
                if v.get("android"):
                    pk = []
                    for x in _list(v["android"], f"{at}.android"):
                        p = appstores.norm_package(x)
                        if p not in pk:
                            pk.append(p)
                    a["android"] = pk
                if v.get("genre") not in (None, ""):
                    a["genre"] = appstores.norm_genre(v["genre"])
                if v.get("cc"):
                    cc = []
                    for x in _list(v["cc"], f"{at}.cc"):
                        c = appstores.norm_cc(x)
                        if c not in cc:
                            cc.append(c)
                    a["cc"] = cc
            except ValueError as e:
                raise _err(at, str(e), str(e)) from None
            out[k] = a
        elif k == "notes":
            out[k] = [_note(x, f"{at}[{i}]") for i, x in enumerate(_list(v, at))]
        elif k == "brands":
            if brand:
                raise _err(at, "marcas não podem ter marcas", "brands cannot have brands")
            bs, seen = [], set()
            for i, x in enumerate(_list(v, at)):
                b = clean_mapping(x, brand=True, where=f"{at}[{i}]", country=home)
                if b["id"] in seen:
                    raise _err(f"{at}[{i}].id", f"repetido: {b['id']}", f"repeated: {b['id']}")
                seen.add(b["id"])
                bs.append(b)
            out[k] = bs
        elif brand and k == "id":
            bid = str(v).strip().lower()
            if not _BRAND_ID.match(bid):
                raise _err(at, "id de marca: letras minúsculas, dígitos, _ ou -",
                           "brand id: lowercase letters, digits, _ or -")
            out[k] = bid
        elif brand and k == "label":
            out[k] = _label(v, at)
        else:
            out[k] = _extra(v, at)
    if brand:
        for k in BRAND_ONLY:
            if k not in out:
                raise _err(f"{where}.{k}" if where else k, "obrigatório numa marca", "required in a brand")
    return out


# ------------------------------------------------------------------ helpers for the routes

def has_key(m: dict, key: str) -> bool:
    """Whether a mapping (entity or brand) maps a metric key: atp, spend, wiki, trends, domains, apps.ios,
    apps.android."""
    if not isinstance(m, dict):
        return False
    if key.startswith("apps."):
        apps = m.get("apps")
        return isinstance(apps, dict) and bool(apps.get(key[5:]))
    v = m.get(key)
    if key == "wiki":
        return isinstance(v, dict) and any(isinstance(x, str) and x.strip() for x in v.values())
    return bool(v)


def parts(entity: dict, key: str) -> list[dict]:
    """The mappings behind an entity-level series of one key: the entity itself when it maps the key, else each of its
    brands that does."""
    if has_key(entity, key):
        return [entity]
    return [b for b in entity.get("brands") or [] if isinstance(b, dict) and has_key(b, key)]


def brand(entity: dict, brand_id: str) -> dict | None:
    return next((b for b in entity.get("brands") or [] if isinstance(b, dict) and b.get("id") == brand_id), None)
