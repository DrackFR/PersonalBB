"""PRED: read-only prediction-markets monitor over Kalshi and Polymarket (no keys, no trading).

One model for both venues — an event row:
  {"venue": "kalshi"|"polymarket", "id", "question", "event", "category", "kind", "outcomes": [outcome],
   "volume", "volume24", "liquidity", "open_interest", "volume_unit": "contracts"|"USD", "close_time", "url", …}
  outcome = {"id", "name", "price" (implied probability 0–1), "bid", "ask", "last", "change24" (probability points,
   0–1 scale), "volume", "volume24", "close_time", "rules"?}
  kind: "binary" (one YES contract), "exclusive" (one outcome wins: Fed decision buckets, candidates), "ladder"
  (Kalshi "above X%" strikes: cumulative, not exclusive) or "set" (independent YES contracts in one event).
The lead outcome of a row is the only one (binary), the most likely (exclusive) or the one nearest 50% (ladder/set:
the strike where the market is split, e.g. "Fed funds above 4.00%" at 79% → median between 4.00 and 4.25).

Kalshi has no category listing or text search on its public API (all open events are ~12 000, 200 MB), so each
category reads a curated set of series (tickers checked live on 2026-11-09) and text search matches the Kalshi series
catalogue (titles, cached a day) before reading the matching series. Polymarket lists by tag and has its own search.
Prices are implied probabilities set by traders — not forecasts, and they include fees, spreads and risk premia.

Macro odds for other screens (WIRP/CAL): /api/pred/fomc (next FOMC meetings: decision odds from Kalshi KXFEDDECISION
and Polymarket "Fed Decision in <month>?", plus the Kalshi KXFED rate ladder as a distribution), /api/pred/copom
(Kalshi KXCBDECISIONBRAZIL, Polymarket "Bank of Brazil decision"), /api/pred/cpi (Kalshi KXCPI / KXCPIYOY /
KXCPICOREYOY ladders as distributions, Polymarket US inflation events).
"""

import re
import unicodedata

from .net import SourceError
from .sources import kalshi as ks
from .sources import polymarket_gamma as pg

# key → (pt, en, Kalshi series, Polymarket tag slug)
CATS = {
    "TOP": ("Destaques", "Top", ["KXFEDDECISION", "KXCPIYOY", "KXPRESPERSON", "KXCBDECISIONBRAZIL", "KXBTCMAXY"], None),
    "FED": ("Fed / juros EUA", "Fed / US rates", ["KXFEDDECISION", "KXFED", "KXRATECUTCOUNT", "KXFEDCHGCOUNT", "KXFEDFUNDSYEAR",
                                                  "KXFEDCUT", "KXFEDHIKE"], "fed-rates"),
    "INFL": ("Inflação", "Inflation", ["KXCPI", "KXCPIYOY", "KXCPICORE", "KXCPICOREYOY", "KXPCECORE"], "inflation"),
    "ECON": ("Economia", "Economics", ["KXGDP", "KXPAYROLLS", "KXU3", "KXFEDDECISION", "KXCPIYOY"], "economy"),
    "BRASIL": ("Brasil", "Brazil", ["KXCBDECISIONBRAZIL", "KXBRRATECUT", "KXBRAZILINF", "KXBRINFHIGH", "KXBRAZILGDP", "KXBRAZILU",
                                    "KXBRCHAMBERPRES", "KXBRSENATEPRES", "KXTARIFFRATEBR", "KXDEMORAESOUT"], "brazil"),
    "POLITICS": ("Política", "Politics", ["KXPRESPERSON", "KXPRESNOMD", "KXPRESNOMR", "KXCONTROLH", "KXCONTROLS"], "politics"),
    "GEO": ("Geopolítica", "Geopolitics", [], "geopolitics"),
    "CRYPTO": ("Cripto", "Crypto", ["KXBTCMAXY", "KXBTCMINY", "KXETHMAXY"], "crypto"),
}
CAT_ALIASES = {"BR": "BRASIL", "BRAZIL": "BRASIL", "FOMC": "FED", "RATES": "FED", "JUROS": "FED", "CPI": "INFL",
               "INFLATION": "INFL", "INFLACAO": "INFL", "ECONOMY": "ECON", "ECONOMIA": "ECON", "POLITICA": "POLITICS",
               "POL": "POLITICS", "GEOPOLITICS": "GEO", "CRIPTO": "CRYPTO", "ALL": "TOP"}
# Portuguese words of a search → the venues' English (both kept: "petrobras" stays as is)
SYNONYMS = {"brasil": "brazil", "inflacao": "inflation", "eleicao": "election", "eleicoes": "election", "juros": "rate",
            "desemprego": "unemployment", "pib": "gdp", "petroleo": "oil", "ouro": "gold", "copom": "brazil central bank",
            "presidente": "president", "guerra": "war", "tarifa": "tariff", "tarifas": "tariffs", "dolar": "dollar",
            "recessao": "recession", "bolsa": "stock", "cessar-fogo": "ceasefire", "eua": "us"}
SEARCH_SERIES = 10
DECISIONS = [("cut50", "Corte ≥50 bp", "Cut ≥50 bp", -50), ("cut25", "Corte 25 bp", "Cut 25 bp", -25),
             ("hold", "Manutenção", "Hold", 0), ("hike25", "Alta 25 bp", "Hike 25 bp", 25), ("hike50", "Alta ≥50 bp", "Hike ≥50 bp", 50)]
SOURCES = ["Kalshi (api.elections.kalshi.com, dados públicos)", "Polymarket (gamma-api.polymarket.com, clob.polymarket.com)"]


def _fold(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c)).lower()


def lead(row: dict) -> dict | None:
    outs = [o for o in row.get("outcomes") or [] if o.get("price") is not None]
    if not outs:
        return None
    if row.get("kind") in ("ladder", "set"):
        return min(outs, key=lambda o: abs(o["price"] - 0.5))
    return max(outs, key=lambda o: o["price"])


def _order(row: dict) -> dict:
    """Outcomes in display order: ladders by strike, the rest by probability."""
    outs = row.get("outcomes") or []
    if row.get("kind") == "ladder":
        outs.sort(key=lambda o: (o.get("floor") if o.get("floor") is not None else o.get("cap") or 0))
    else:
        outs.sort(key=lambda o: -(o.get("price") or 0))
    return row


def summary(row: dict, top: int = 4) -> dict:
    """A list row: the event without rules and long outcome lists, plus the lead outcome's figures."""
    _order(row)
    ld = lead(row)
    outs = row.get("outcomes") or []
    shown = outs if row.get("kind") == "ladder" else sorted(outs, key=lambda o: -(o.get("price") or 0))
    keep = ("venue", "id", "series", "slug", "question", "event", "category", "kind", "volume", "volume24", "liquidity",
            "open_interest", "volume_unit", "close_time", "url", "restricted")
    return {**{k: row.get(k) for k in keep},
            "lead": ld["name"] if ld else None, "prob": ld["price"] if ld else None, "change24": ld.get("change24") if ld else None,
            "bid": ld.get("bid") if ld else None, "ask": ld.get("ask") if ld else None,
            "lead_close": ld.get("close_time") if ld else None, "n_outcomes": len(outs),
            "top": [{"name": o["name"], "price": o.get("price")} for o in shown[:top]]}


def _terms(text: str) -> list[list[str]]:
    """Each word of a search with its English synonym: [["brasil", "brazil"], ["inflacao", "inflation"]]."""
    out = []
    for w in re.findall(r"[\w\-]+", _fold(text)):
        if len(w) < 2:
            continue
        alt = SYNONYMS.get(w)
        out.append([w] + ([alt] if alt else []))
    return out


def _english(text: str) -> str:
    return " ".join(t[-1] for t in _terms(text)) or text


def _has_all(row: dict, terms: list[list[str]]) -> bool:
    """Every word (or its synonym) in the event's title, slug, tags, rules or outcome names."""
    hay = _fold(" ".join([row.get("question") or "", (row.get("slug") or "").replace("-", " "), " ".join(row.get("tags") or []),
                          row.get("rules") or "", " ".join(o.get("name") or "" for o in row.get("outcomes") or [])]))
    return all(any(re.search(rf"\b{re.escape(w)}", hay) for w in alts) for alts in terms)


def kalshi_search_series(text: str) -> list[str]:
    """Series tickers of the Kalshi catalogue whose ticker or title holds every word (newest KX* series first)."""
    terms = _terms(text)
    if not terms:
        return []
    cat, _, _ = ks.catalog()
    hits = []
    for tk, title, category, freq in cat:
        hay = f"{_fold(tk)} {_fold(title)} {_fold(category)}"
        if all(any(re.search(rf"\b{re.escape(w)}", hay) for w in alts) for alts in terms):
            hits.append((not tk.startswith("KX"), freq == "one_off", len(title), tk))
    hits.sort()
    return [h[-1] for h in hits[:SEARCH_SERIES]]


def listing(cat: str = "TOP", text: str | None = None, venue: str | None = None, limit: int = 120) -> dict:
    rows, errors, ats, stale = [], {}, [], False
    spec = CATS.get(cat, CATS["TOP"])
    if venue in (None, "kalshi"):
        try:
            series = kalshi_search_series(text) if text else spec[2]
            krows, kerr, at, st = ks.many_series(series)
            rows += krows
            errors.update({f"Kalshi {k}": v for k, v in kerr.items()})
            if at:
                ats.append(at)
            stale = stale or st
        except SourceError as e:
            errors["Kalshi"] = str(e)
    if venue in (None, "polymarket") and (text or spec[3] is not None or cat == "TOP"):
        try:
            prow, at, st = pg.search(_english(text)) if text else pg.top_events(spec[3])
            if text:  # Polymarket's search matches any word: keep the events that hold every one (or its synonym)
                prow = [r for r in prow if _has_all(r, _terms(text))]
            rows += prow
            ats.append(at)
            stale = stale or st
        except SourceError as e:
            errors["Polymarket"] = str(e)
    if not rows and errors:
        raise SourceError("Kalshi/Polymarket", "; ".join(f"{k}: {v}" for k, v in errors.items()))
    out = [summary(r) for r in rows if r.get("outcomes")]
    out.sort(key=lambda r: -(r.get("volume24") or 0))
    return {"rows": out[:limit], "errors": errors, "ingested_at": min(ats) if ats else None, "stale": stale,
            "category": cat, "query": text, "categories": {k: [v[0], v[1]] for k, v in CATS.items()}, "sources": SOURCES}


# ------------------------------------------------------------------ detail

def ladder_distribution(outs: list[dict]) -> dict | None:
    """Kalshi "above X" strikes → probability of each interval, the median and the mean (interval midpoints; the open
    ends at ±half a step). Quotes are not always monotone: each interval is clipped at 0 and the set renormalised."""
    pts = sorted((o["floor"], o["price"]) for o in outs if o.get("strike_type") == "greater" and o.get("floor") is not None
                 and o.get("price") is not None)
    if len(pts) < 2:
        return None
    step = min(b[0] - a[0] for a, b in zip(pts, pts[1:])) or 0.25
    # cumulative P(X > k) made non-increasing
    cum, run = [], 1.0
    for k, p in pts:
        run = min(run, p)
        cum.append((k, run))
    buckets = [{"label": f"≤ {cum[0][0]:g}", "lo": None, "hi": cum[0][0], "p": 1 - cum[0][1], "mid": cum[0][0] - step / 2}]
    for (k0, p0), (k1, p1) in zip(cum, cum[1:]):
        buckets.append({"label": f"{k0:g}–{k1:g}", "lo": k0, "hi": k1, "p": max(0.0, p0 - p1), "mid": (k0 + k1) / 2})
    buckets.append({"label": f"> {cum[-1][0]:g}", "lo": cum[-1][0], "hi": None, "p": cum[-1][1], "mid": cum[-1][0] + step / 2})
    tot = sum(b["p"] for b in buckets) or 1.0
    for b in buckets:
        b["p"] = round(b["p"] / tot, 4)
    mean = sum(b["p"] * b["mid"] for b in buckets)
    acc, median = 0.0, None
    for b in buckets:
        acc += b["p"]
        if acc >= 0.5:
            median = b["label"]
            break
    mode = max(buckets, key=lambda b: b["p"])
    return {"buckets": buckets, "mean": round(mean, 4), "median": median, "mode": mode["label"], "mode_p": mode["p"], "step": step}


def _keys(row: dict) -> None:
    for o in row.get("outcomes") or []:
        if row["venue"] == "kalshi":
            o["hist_key"] = f"{row.get('series')}|{o['id']}"
            o["book_key"] = o["id"]
        else:
            o["hist_key"] = o.get("token")
            o["book_key"] = o.get("token")


def history(venue: str, key: str, rng: str = "1M") -> tuple[list, str, bool]:
    if venue == "kalshi":
        series, _, ticker = (key or "").partition("|")
        if not series or not ticker:
            raise ValueError("chave de histórico da Kalshi deve ser SÉRIE|MERCADO / Kalshi history key must be SERIES|MARKET")
        return ks.history(series, ticker, rng)
    if venue == "polymarket":
        if not key or not key.isdigit():
            raise ValueError("chave de histórico da Polymarket deve ser o token do resultado / Polymarket history key must be the outcome token")
        return pg.history(key, rng)
    raise ValueError("venue deve ser kalshi ou polymarket / venue must be kalshi or polymarket")


def book(venue: str, key: str) -> tuple[dict, str, bool]:
    if venue == "kalshi":
        if not re.fullmatch(r"[A-Za-z0-9._\-]+", key or ""):
            raise ValueError("mercado Kalshi inválido / invalid Kalshi market")
        return ks.book(key)
    if venue == "polymarket":
        if not key or not key.isdigit():
            raise ValueError("token Polymarket inválido / invalid Polymarket token")
        return pg.book(key)
    raise ValueError("venue deve ser kalshi ou polymarket / venue must be kalshi or polymarket")


def detail(venue: str, eid: str, rng: str = "1M", outcome: str | None = None, lines: int = 4) -> dict:
    if venue == "kalshi":
        row, at, stale = ks.get_event(eid)
    elif venue == "polymarket":
        row, at, stale = pg.get_event(eid)
    else:
        raise ValueError("venue deve ser kalshi ou polymarket / venue must be kalshi or polymarket")
    _order(row)
    _keys(row)
    ld = lead(row)
    outs = row["outcomes"]
    if row["kind"] == "ladder":
        picks = sorted(outs, key=lambda o: abs((o.get("price") or 0) - 0.5))[:lines]
        picks.sort(key=lambda o: o.get("floor") or 0)
    else:
        picks = outs[:lines]
    sel = next((o for o in outs if o["id"] == outcome), None) or ld
    if sel and sel not in picks:
        picks = [sel] + picks[: lines - 1]
    errors, series = {}, []
    for o in picks:
        if not o.get("hist_key"):
            continue
        try:
            pts, _, _ = history(venue, o["hist_key"], rng)
            series.append({"id": o["id"], "name": o["name"], "points": pts})
        except (SourceError, ValueError) as e:
            errors["histórico"] = str(e)
    ob = None
    if sel and sel.get("book_key"):
        try:
            ob, _, _ = book(venue, sel["book_key"])
        except (SourceError, ValueError) as e:
            errors["livro"] = str(e)
    dist = ladder_distribution(outs) if row["kind"] == "ladder" else None
    return {**row, "lead": ld["id"] if ld else None, "selected": sel["id"] if sel else None, "range": rng,
            "history": series, "book": ob, "distribution": dist, "errors": errors,
            "ingested_at": at, "stale": stale, "source": ks.SOURCE if venue == "kalshi" else pg.SOURCE}


# ------------------------------------------------------------------ macro odds (FOMC, Copom, CPI)

def decision_key(name: str) -> str | None:
    """'Cut >25bps' / '50+ bps decrease' / 'Cut more than 25bps' → cut50; 'Fed maintains rate' / 'No Change' → hold."""
    s = _fold(name)
    if any(w in s for w in ("no change", "maintain", "hold", "unchanged", "manutencao")):
        return "hold"
    cut = any(w in s for w in ("cut", "decrease", "lower", "corte"))
    hike = any(w in s for w in ("hike", "increase", "raise", "alta"))
    if cut == hike:
        return None
    big = any(w in s for w in ("50+", ">25", "> 25", "more than 25", "50 bp", "50bp", "75", "100"))
    return ("cut" if cut else "hike") + ("50" if big else "25")


def _decision_block(row: dict) -> dict:
    probs, raw = {}, {}
    for o in row.get("outcomes") or []:
        k = decision_key(o["name"])
        if k and o.get("price") is not None:
            probs[k] = round(probs.get(k, 0) + o["price"], 4)
            raw[k] = o["name"]
    tot = sum(probs.values())
    exp = round(sum(probs.get(k, 0) * bps for k, _, _, bps in DECISIONS) / tot, 1) if tot else None
    return {"id": row["id"], "question": row["question"], "url": row.get("url"), "probs": probs, "names": raw,
            "sum": round(tot, 4), "exp_bps": exp, "volume": row.get("volume"), "volume24": row.get("volume24"),
            "volume_unit": row.get("volume_unit"), "close_time": row.get("close_time")}


MONTHS = {m: i + 1 for i, m in enumerate(("january", "february", "march", "april", "may", "june", "july", "august",
                                          "september", "october", "november", "december"))}


def _meeting_key(row: dict) -> str | None:
    ct = row.get("close_time") or row.get("strike_date")
    if not ct:
        return None
    y, mo = int(ct[:4]), int(ct[5:7])
    m = re.search(r"decision in ([A-Za-z]+)", row.get("question") or "", re.I)
    if m and m.group(1).lower() in MONTHS:  # Polymarket closes some events the morning after the meeting
        tm = MONTHS[m.group(1).lower()]
        if tm != mo:
            y = y - 1 if tm > mo else y
            mo = tm
    return f"{y:04d}-{mo:02d}"


def central_bank(kalshi_series: str, poly_tag: str, poly_title: str, ladder_series: str | None = None, n: int = 4) -> dict:
    """Next n meetings: decision odds per venue and, with ladder_series, the Kalshi rate distribution."""
    meetings: dict[str, dict] = {}
    errors, ats, stale = {}, [], False
    try:
        rows, at, st = ks.series_events(kalshi_series)
        ats.append(at)
        stale = stale or st
        for r in rows:
            k = _meeting_key(r)
            if k:
                meetings.setdefault(k, {"meeting": k})["kalshi"] = _decision_block(r)
                meetings[k]["date"] = (r.get("close_time") or "")[:10] or None
    except SourceError as e:
        errors["Kalshi"] = str(e)
    if ladder_series:
        try:
            rows, at, st = ks.series_events(ladder_series)
            ats.append(at)
            for r in rows:
                k = _meeting_key(r)
                dist = ladder_distribution(r.get("outcomes") or [])
                if k and dist:
                    meetings.setdefault(k, {"meeting": k})["kalshi_rate"] = {"id": r["id"], "url": r.get("url"), **dist}
        except SourceError as e:
            errors[f"Kalshi {ladder_series}"] = str(e)
    try:
        rows, at, st = pg.top_events(poly_tag, 60)
        ats.append(at)
        stale = stale or st
        pat = re.compile(poly_title, re.I)
        for r in rows:
            if not pat.search(r.get("question") or ""):
                continue
            k = _meeting_key(r)
            if k:
                meetings.setdefault(k, {"meeting": k})["polymarket"] = _decision_block(r)
                meetings[k].setdefault("date", (r.get("close_time") or "")[:10] or None)
    except SourceError as e:
        errors["Polymarket"] = str(e)
    if not meetings and errors:
        raise SourceError("Kalshi/Polymarket", "; ".join(f"{k}: {v}" for k, v in errors.items()))
    out = sorted(meetings.values(), key=lambda m: m["meeting"])[:n]
    for m in out:
        ps = [m[v]["probs"] for v in ("kalshi", "polymarket") if m.get(v) and m[v]["sum"]]
        m["blend"] = {k: round(sum(p.get(k, 0) / (sum(p.values()) or 1) for p in ps) / len(ps), 4) for k, *_ in DECISIONS} if ps else None
    return {"meetings": out, "decisions": [[k, pt, en, bps] for k, pt, en, bps in DECISIONS], "errors": errors,
            "ingested_at": min(ats) if ats else None, "stale": stale, "sources": SOURCES,
            "note": "Preços de mercado = probabilidades implícitas (não previsões). 'blend' é a média simples das duas "
                    "plataformas, cada uma normalizada para somar 1; '≥50 bp' entra como 50 bp na variação esperada."}


def fomc() -> dict:
    return central_bank("KXFEDDECISION", "fed-rates", r"^fed decision in [a-z]+\??$", ladder_series="KXFED")


def copom() -> dict:
    return central_bank("KXCBDECISIONBRAZIL", "brazil", r"bank of brazil decision in [a-z]+")


NON_US = (r"japan|\buk\b|united kingdom|canada|china|euro|mexico|korea|brazil|australia|india|south africa|germany|"
          r"france|spain|italy|turkey|argentina|russia")
CPI_SERIES = [("KXCPI", "CPI m/m", "CPI m/m"), ("KXCPIYOY", "CPI a/a", "CPI y/y"), ("KXCPICOREYOY", "Núcleo CPI a/a", "Core CPI y/y")]


def cpi() -> dict:
    """US CPI release odds: Kalshi strike ladders as distributions, Polymarket US inflation events as buckets."""
    out, errors, ats = [], {}, []
    for s, pt, en in CPI_SERIES:
        try:
            rows, at, _ = ks.series_events(s)
            ats.append(at)
            for r in sorted(rows, key=lambda r: r.get("close_time") or ""):
                dist = ladder_distribution(r.get("outcomes") or [])
                if dist:
                    out.append({"venue": "kalshi", "series": s, "label": [pt, en], "id": r["id"], "question": r["question"],
                                "release": r.get("close_time"), "url": r.get("url"), **dist})
        except SourceError as e:
            errors[f"Kalshi {s}"] = str(e)
    poly = []
    try:
        rows, at, _ = pg.top_events("inflation", 60)
        ats.append(at)
        for r in rows:
            q = r.get("question") or ""
            if re.search(r"inflation us|\bcpi\b", q, re.I) and not re.search(NON_US, q, re.I) and r.get("kind") == "exclusive":
                poly.append({"venue": "polymarket", "id": r["id"], "question": q, "release": r.get("close_time"), "url": r.get("url"),
                             "buckets": [{"label": o["name"], "p": o.get("price")} for o in r["outcomes"]],
                             "volume": r.get("volume"), "volume24": r.get("volume24")})
    except SourceError as e:
        errors["Polymarket"] = str(e)
    if not out and not poly and errors:
        raise SourceError("Kalshi/Polymarket", "; ".join(f"{k}: {v}" for k, v in errors.items()))
    return {"kalshi": out, "polymarket": poly, "errors": errors, "ingested_at": min(ats) if ats else None, "sources": SOURCES}


# ------------------------------------------------------------------ routes

def _venue(q) -> str | None:
    v = (q.get("venue") or "").lower() or None
    if v not in (None, "kalshi", "polymarket"):
        raise ValueError("venue deve ser kalshi ou polymarket / venue must be kalshi or polymarket")
    return v


def _rng(q) -> str:
    r = (q.get("range") or "1M").upper()
    if r not in ks.PERIOD:
        raise ValueError(f"range deve ser um de {', '.join(ks.PERIOD)} / range must be one of {', '.join(ks.PERIOD)}")
    return r


def h_markets(q):
    """PRED monitor: open prediction markets of Kalshi and Polymarket by category or text, by 24 h volume.

    q: cat= TOP|FED|INFL|ECON|BRASIL|POLITICS|GEO|CRYPTO (default TOP); q= search words (PT or EN); venue= kalshi|polymarket;
    limit= 1–300 (default 120)"""
    cat = (q.get("cat") or "TOP").upper()
    cat = CAT_ALIASES.get(cat, cat)
    if cat not in CATS:
        raise ValueError(f"categoria deve ser uma de {', '.join(CATS)} / category must be one of {', '.join(CATS)}")
    text = (q.get("q") or "").strip()[:120] or None
    lim = int(q["limit"]) if str(q.get("limit") or "").isdigit() else 120
    return listing(cat, text, _venue(q), max(1, min(300, lim)))


def h_event(q, venue, eid):
    """PRED detail: one event with every outcome, rules, probability history (up to 4 outcomes) and the order book.

    q: range= 1D|1W|1M|3M|MAX (default 1M); outcome= outcome id for the book and the highlighted line"""
    return detail(venue, eid, _rng(q), q.get("outcome") or None)


def h_history(q):
    """PRED: probability history of one outcome.

    q: venue= kalshi|polymarket; key= hist_key of the outcome (Kalshi SERIES|TICKER, Polymarket token); range= 1D|1W|1M|3M|MAX"""
    v = _venue(q)
    if not v:
        raise ValueError("venue é obrigatório / venue is required")
    pts, at, stale = history(v, q.get("key") or "", _rng(q))
    return {"points": pts, "ingested_at": at, "stale": stale}


def h_book(q):
    """PRED: order book of one outcome (YES side; Kalshi asks derived from NO bids).

    q: venue= kalshi|polymarket; key= book_key of the outcome (Kalshi ticker, Polymarket token)"""
    v = _venue(q)
    if not v:
        raise ValueError("venue é obrigatório / venue is required")
    ob, at, stale = book(v, q.get("key") or "")
    return {**ob, "ingested_at": at, "stale": stale}


def h_fomc(q):
    """FOMC odds: next meetings' decision probabilities (Kalshi KXFEDDECISION, Polymarket) and the Kalshi KXFED rate distribution."""
    return fomc()


def h_copom(q):
    """Copom odds: next meetings' decision probabilities (Kalshi KXCBDECISIONBRAZIL, Polymarket 'Bank of Brazil decision')."""
    return copom()


def h_cpi(q):
    """US CPI odds: Kalshi KXCPI / KXCPIYOY / KXCPICOREYOY strike ladders as distributions and Polymarket US inflation buckets."""
    return cpi()


ROUTES_GET = [
    (r"^/api/pred/markets$", h_markets),
    (r"^/api/pred/event/(kalshi|polymarket)/([A-Za-z0-9._\-]+)$", h_event),
    (r"^/api/pred/history$", h_history),
    (r"^/api/pred/book$", h_book),
    (r"^/api/pred/fomc$", h_fomc),
    (r"^/api/pred/copom$", h_copom),
    (r"^/api/pred/cpi$", h_cpi),
]
