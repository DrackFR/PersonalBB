"""CFTC Commitments of Traders (publicreporting.cftc.gov, Socrata) — SERIES CFTC:<contract code>.<measure>, keyless.

Contract codes are the CFTC contract market codes (102741 = Brazilian real, 088691 = gold, 067651 = WTI, 13874A =
E-mini S&P 500, 043602 = 10-year T-note). Measures, futures-only reports, weekly, dated on the report's "as of"
Tuesday:
  legacy (6dca-aqww, every contract): OI, NET_NONCOMM (default), NONCOMM_LONG/SHORT/SPREAD, NET_COMM, COMM_LONG/SHORT,
      NET_NONREPT, NONREPT_LONG/SHORT
  disaggregated (72hh-3qpy, commodities): NET_MM, MM_LONG/SHORT/SPREAD (managed money), NET_PM (producer/merchant),
      NET_SWAP, NET_OTHER (+ _LONG/_SHORT)
  traders in financial futures (gpe5-46if, financials): NET_LEV (leveraged funds), NET_AM (asset managers),
      NET_DEALER (+ _LONG/_SHORT/_SPREAD)
  NET_<group>_PCT = net position as % of open interest.
search() matches contract names (and commodity names) of every contract reported in the last year; report(code)
returns the latest week of all three reports for one contract (positions, weekly changes, % of OI, traders).
"""

import math
import re
import unicodedata
import urllib.parse
from datetime import date, timedelta

from ..kvcache import cached
from ..net import SourceError, get_json

SOURCE = "CFTC"
PREFIX = "CFTC"
KEY = None
KEY_REQUIRED = False
API = "https://publicreporting.cftc.gov/resource"
URL = "https://www.cftc.gov/MarketReports/CommitmentsofTraders/index.htm"
DATASETS = {"L": "6dca-aqww", "D": "72hh-3qpy", "T": "gpe5-46if"}
REPORTS = {"L": "legacy", "D": "disaggregated", "T": "tff"}
TTL = 12 * 3600
WEEK = 7 * 86400
DATE = "report_date_as_yyyy_mm_dd"
_CODE = re.compile(r"^[A-Z0-9]{3,8}$")

# measure group: report, class stem (Socrata field names), label pt
GROUPS = {
    "NONCOMM": ("L", "noncomm", "não comerciais (especuladores)"),
    "COMM": ("L", "comm", "comerciais (hedgers)"),
    "NONREPT": ("L", "nonrept", "não reportáveis (pequenos)"),
    "PM": ("D", "prod_merc", "produtores/comerciantes"),
    "SWAP": ("D", "swap", "swap dealers"),
    "MM": ("D", "m_money", "managed money"),
    "OTHER": ("D", "other_rept", "outros reportáveis"),
    "DEALER": ("T", "dealer", "dealers/intermediários"),
    "AM": ("T", "asset_mgr", "asset managers/institucionais"),
    "LEV": ("T", "lev_money", "leveraged funds"),
}
# exact position columns per (report, class): long, short, spread (None where the report has none)
POS = {
    ("L", "noncomm"): ("noncomm_positions_long_all", "noncomm_positions_short_all", "noncomm_postions_spread_all"),
    ("L", "comm"): ("comm_positions_long_all", "comm_positions_short_all", None),
    ("L", "nonrept"): ("nonrept_positions_long_all", "nonrept_positions_short_all", None),
    ("D", "prod_merc"): ("prod_merc_positions_long", "prod_merc_positions_short", None),
    ("D", "swap"): ("swap_positions_long_all", "swap__positions_short_all", "swap__positions_spread_all"),
    ("D", "m_money"): ("m_money_positions_long_all", "m_money_positions_short_all", "m_money_positions_spread"),
    ("D", "other_rept"): ("other_rept_positions_long", "other_rept_positions_short", "other_rept_positions_spread"),
    ("D", "nonrept"): ("nonrept_positions_long_all", "nonrept_positions_short_all", None),
    ("T", "dealer"): ("dealer_positions_long_all", "dealer_positions_short_all", "dealer_positions_spread_all"),
    ("T", "asset_mgr"): ("asset_mgr_positions_long", "asset_mgr_positions_short", "asset_mgr_positions_spread"),
    ("T", "lev_money"): ("lev_money_positions_long", "lev_money_positions_short", "lev_money_positions_spread"),
    ("T", "other_rept"): ("other_rept_positions_long", "other_rept_positions_short", "other_rept_positions_spread"),
    ("T", "nonrept"): ("nonrept_positions_long_all", "nonrept_positions_short_all", None),
}
CLASS_LABEL = {"noncomm": "Não comerciais", "comm": "Comerciais", "nonrept": "Não reportáveis", "prod_merc": "Produtores/comerciantes",
               "swap": "Swap dealers", "m_money": "Managed money", "other_rept": "Outros reportáveis", "dealer": "Dealers",
               "asset_mgr": "Asset managers", "lev_money": "Leveraged funds"}
REPORT_CLASSES = {"L": ["noncomm", "comm", "nonrept"], "D": ["prod_merc", "swap", "m_money", "other_rept", "nonrept"],
                  "T": ["dealer", "asset_mgr", "lev_money", "other_rept", "nonrept"]}
EXAMPLES = [
    ("CFTC:102741.NET_NONCOMM", "Real (CME): posição líquida não comercial", "Brazilian real (CME): net non-commercial"),
    ("CFTC:088691.NET_MM", "Ouro (COMEX): líquido managed money", "Gold (COMEX): net managed money"),
    ("CFTC:067651.NET_MM", "WTI (NYMEX): líquido managed money", "WTI (NYMEX): net managed money"),
    ("CFTC:13874A.NET_LEV", "E-mini S&P 500: líquido leveraged funds", "E-mini S&P 500: net leveraged funds"),
    ("CFTC:043602.OI", "Treasury 10 anos: contratos em aberto", "10-year T-note: open interest"),
]
# Portuguese words → the CFTC's names (search)
SYNONYMS = {"ouro": "gold", "prata": "silver", "cobre": "copper", "petroleo": "crude", "gas": "natural gas", "milho": "corn",
            "soja": "soybean", "trigo": "wheat", "cafe": "coffee", "acucar": "sugar", "algodao": "cotton", "boi": "cattle",
            "euro": "euro fx", "iene": "japanese yen", "libra": "british pound", "bitcoin": "bitcoin", "dolar": "usd"}


def _norm(s: str) -> str:
    s = "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c)).lower()
    return re.sub(r"\b(\d+)[\s-]?(?:years?|yrs?|yr|y|anos?)\b", r"\1y", s)  # "10-YEAR", "10 yr", "10 anos" → "10y"


def _num(v) -> float | None:
    try:
        x = float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def parse_code(code: str) -> tuple[str, str]:
    """(contract code, measure) for '102741.NET_NONCOMM' (measure defaults to NET_NONCOMM)."""
    c, _, m = code.strip().upper().partition(".")
    if not _CODE.match(c):
        raise LookupError("CFTC:<código do contrato>.<medida>, ex.: CFTC:102741.NET_NONCOMM / CFTC:<contract code>.<measure>, e.g. CFTC:102741.NET_NONCOMM")
    return c, m or "NET_NONCOMM"


def parse_measure(m: str) -> tuple[str, str | None, str, str]:
    """(report, class stem or None for OI, kind long|short|spread|net|net_pct|oi, label pt)."""
    if m == "OI":
        return "L", None, "oi", "contratos em aberto"
    kind = "net"
    if m.startswith("NET_") and m.endswith("_PCT"):
        g, kind = m[4:-4], "net_pct"
    elif m.startswith("NET_"):
        g = m[4:]
    else:
        g, _, side = m.rpartition("_")
        kind = side.lower()
        if kind not in ("long", "short", "spread"):
            g = ""
    if g not in GROUPS:
        raise LookupError(f"CFTC: medida {m} desconhecida — ex.: NET_NONCOMM, NET_MM, NET_LEV, OI, MM_LONG, NET_MM_PCT / CFTC: unknown measure {m} — e.g. NET_NONCOMM, NET_MM, NET_LEV, OI, MM_LONG, NET_MM_PCT")
    rep, stem, label = GROUPS[g]
    if kind == "spread" and POS[(rep, stem)][2] is None:
        raise LookupError(f"CFTC: {g} não tem posições de spread / CFTC: {g} has no spread positions")
    word = {"net": "líquido", "net_pct": "líquido (% OI)", "long": "comprado", "short": "vendido", "spread": "spread"}[kind]
    return rep, stem, kind, f"{word} {label}"


def value(row: dict, rep: str, stem: str | None, kind: str) -> float | None:
    """One measure from one row of report `rep` (L, D or T)."""
    oi = _num(row.get("open_interest_all"))
    if kind == "oi":
        return oi
    lf, sf, spf = POS[(rep, stem)]
    long_, short = _num(row.get(lf)), _num(row.get(sf))
    if kind == "long":
        return long_
    if kind == "short":
        return short
    if kind == "spread":
        return _num(row.get(spf)) if spf else None
    if long_ is None or short is None:
        return None
    net = long_ - short
    if kind == "net_pct":
        return round(100 * net / oi, 4) if oi else None
    return net


def _query(ds: str, **params) -> list[dict]:
    d = get_json(f"{API}/{DATASETS[ds]}.json?{urllib.parse.urlencode(params)}", SOURCE, timeout=60)
    if not isinstance(d, list):
        raise SourceError(SOURCE, str((d or {}).get("message") or "resposta inesperada / unexpected response")[:200])
    return d


def _history(ds: str, code: str, years: int) -> dict:
    cols = sorted({c for (r, _), fields in POS.items() if r == ds for c in fields if c})
    start = (date.today() - timedelta(days=round(365.25 * years) + 7)).isoformat()
    rows = _query(ds, **{"$select": ",".join([DATE, "market_and_exchange_names", "open_interest_all", *cols]),
                         "$where": f"cftc_contract_market_code='{code}' AND {DATE} >= '{start}'",
                         "$order": f"{DATE} ASC", "$limit": 5000})
    return {"name": rows[-1].get("market_and_exchange_names", code) if rows else None,
            "rows": [{k: v for k, v in r.items() if k != "market_and_exchange_names"} for r in rows]}


def trim(obs: list[dict], years: int) -> list[dict]:
    cut = (date.today() - timedelta(days=round(365.25 * years))).isoformat()
    return [o for o in obs if o["date"] >= cut]


def series(code: str, years: int) -> dict:
    contract, measure = parse_code(code)
    rep, stem, kind, mlabel = parse_measure(measure)
    data, ingested, stale = cached(f"cftc:{rep}:{contract}:{years}", TTL, lambda: _history(rep, contract, years))
    if not data["rows"]:
        what = {"D": "relatório desagregado (só commodities)", "T": "relatório TFF (só financeiros)"}.get(rep, "relatório legado")
        what_en = {"D": "disaggregated report (commodities only)", "T": "TFF report (financials only)"}.get(rep, "legacy report")
        raise LookupError(f"CFTC: contrato {contract} sem dados no {what} / CFTC: contract {contract} has no data in the {what_en}")
    by = {}
    for r in data["rows"]:
        if r.get(DATE):
            by[r[DATE][:10]] = value(r, rep, stem, kind)
    obs = [{"date": d, "value": v} for d, v in sorted(by.items())]
    return {"id": f"{PREFIX}:{code}", "label": f"{data['name']} — {mlabel}", "unit": "% OI" if kind == "net_pct" else "contratos",
            "freq": "W", "obs": trim(obs, years), "source": SOURCE, "url": URL, "ingested_at": ingested, "stale": stale,
            "error": None}


# ------------------------------------------------------------------ search

def _catalog() -> dict:
    def fetch():
        since = (date.today() - timedelta(days=365)).isoformat()
        cols = "cftc_contract_market_code,market_and_exchange_names,commodity_name,contract_units"
        legacy = _query("L", **{"$select": f"{cols},max({DATE}) as last,max(open_interest_all) as oi", "$group": cols,
                                "$where": f"{DATE} > '{since}'", "$limit": 50000})
        avail = {}
        for ds in ("D", "T"):
            rows = _query(ds, **{"$select": "cftc_contract_market_code", "$group": "cftc_contract_market_code",
                                 "$where": f"{DATE} > '{since}'", "$limit": 50000})
            avail[ds] = sorted({r.get("cftc_contract_market_code") for r in rows if r.get("cftc_contract_market_code")})
        return {"legacy": legacy, **avail}

    data, _, _ = cached("cftc:catalog", WEEK, fetch)
    return data


def contracts(cat: dict) -> list[dict]:
    """One row per contract code usable in an id (latest name), biggest open interest first."""
    best: dict[str, dict] = {}
    for r in cat.get("legacy") or []:
        code = (r.get("cftc_contract_market_code") or "").strip()
        if not _CODE.match(code):
            continue
        if code not in best or (r.get("last") or "") > (best[code].get("last") or ""):
            best[code] = r
    d, t = set(cat.get("D") or []), set(cat.get("T") or [])
    out = [{"code": c, "name": r.get("market_and_exchange_names") or c, "commodity": r.get("commodity_name") or "",
            "units": r.get("contract_units") or "", "last": (r.get("last") or "")[:10], "oi": _num(r.get("oi")) or 0,
            "disaggregated": c in d, "tff": c in t} for c, r in best.items()]
    out.sort(key=lambda x: -x["oi"])
    return out


def search(text: str, limit: int = 20) -> list[dict]:
    terms = []
    for t in _norm(text).split():
        terms += SYNONYMS.get(t, t).split()
    if not terms:
        return []
    out = []
    for c in contracts(_catalog()):
        if not all(t in _norm(f"{c['name']} {c['commodity']} {c['code']}") for t in terms):
            continue
        measures = [("NET_NONCOMM", "líquido não comercial")]
        if c["disaggregated"]:
            measures.append(("NET_MM", "líquido managed money"))
        if c["tff"]:
            measures.append(("NET_LEV", "líquido leveraged funds"))
        for m, label in measures:
            out.append({"id": f"{PREFIX}:{c['code']}.{m}", "code": f"{c['code']}.{m}", "name": f"{c['name']} — {label}",
                        "source": SOURCE, "freq": "W", "unit": "contratos", "updated": c["last"] or None, "active": True})
    return out[:limit]


# ------------------------------------------------------------------ latest report

def _pick(row: dict, *names: str) -> float | None:
    for n in names:
        if n in row:
            return _num(row[n])
    return None


def class_row(row: dict, stem: str) -> dict:
    """Positions, weekly changes, % of OI and trader counts of one trader class (field names vary by report)."""
    out = {"class": stem, "label": CLASS_LABEL[stem]}
    for side in ("long", "short", "spread"):
        out[side] = _pick(row, f"{stem}_positions_{side}_all", f"{stem}_positions_{side}", f"{stem}__positions_{side}_all",
                          f"{stem}_postions_{side}_all")
        out[f"chg_{side}"] = _pick(row, f"change_in_{stem}_{side}_all", f"change_in_{stem}_{side}",
                                   *([f"change_in_{stem}_spead_all"] if side == "spread" else []))
        out[f"pct_{side}"] = _pick(row, f"pct_of_oi_{stem}_{side}_all", f"pct_of_oi_{stem}_{side}")
        out[f"traders_{side}"] = _pick(row, f"traders_{stem}_{side}_all", f"traders_{stem}_{side}")
    lg, sh = out["long"], out["short"]
    out["net"] = lg - sh if lg is not None and sh is not None else None
    cl, cs = out["chg_long"], out["chg_short"]
    out["chg_net"] = cl - cs if cl is not None and cs is not None else None
    return out


def build_report(code: str, rows: dict) -> dict:
    """The latest row of each report → {code, name, date, units, open_interest, reports: {legacy|disaggregated|tff: …}}."""
    reports, head = {}, None
    for ds in ("L", "D", "T"):
        r = (rows.get(ds) or [None])[0]
        if not r:
            continue
        head = head or r
        reports[REPORTS[ds]] = {"date": (r.get(DATE) or "")[:10], "open_interest": _num(r.get("open_interest_all")),
                                "chg_open_interest": _num(r.get("change_in_open_interest_all")),
                                "traders_total": _num(r.get("traders_tot_all")),
                                "classes": [class_row(r, s) for s in REPORT_CLASSES[ds]]}
    if not head:
        raise LookupError(f"CFTC: contrato {code} sem relatórios / CFTC: contract {code} has no reports")
    return {"code": code, "name": head.get("market_and_exchange_names"), "commodity": head.get("commodity_name"),
            "units": head.get("contract_units"), "date": (head.get(DATE) or "")[:10],
            "open_interest": _num(head.get("open_interest_all")), "reports": reports}


def report(code: str) -> dict:
    contract, _ = parse_code(code)

    def fetch():
        return {ds: _query(ds, **{"$where": f"cftc_contract_market_code='{contract}'", "$order": f"{DATE} DESC", "$limit": 1})
                for ds in ("L", "D", "T")}

    rows, ingested, stale = cached(f"cftc:report:{contract}", TTL, fetch)
    return {**build_report(contract, rows), "source": SOURCE, "url": URL, "ingested_at": ingested, "stale": stale}


def test() -> str:
    rows = _query("L", **{"$where": "cftc_contract_market_code='102741'", "$order": f"{DATE} DESC", "$limit": 1})
    if not rows:
        raise SourceError(SOURCE, "resposta sem observações / response without observations")
    net = value(rows[0], "L", "noncomm", "net")
    return f"Real (CME) {rows[0][DATE][:10]}: líquido não comercial {net:+,.0f} contratos".replace(",", ".")
