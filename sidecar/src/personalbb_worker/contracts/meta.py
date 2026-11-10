"""What each contracted response says about itself: the "metadata" block (currency, unit, frequency, calendar,
adjustment basis, asof / publication / collection times, stale and partial flags with their reason, usage rules).

Builders read the handler's payload only; they return a new dict and never mutate the payload (handlers may hand
out cached objects). Package imports are lazy so the declarations stay importable without the worker's config.

Conventions (docs/contracts.md):
- stale = the data may not be current: a cached copy was served after a failed refresh (payload "stale_reason", or
  an error message carrying a CACHE_MARKERS phrase, as markets / macroseries / bcb write them), or the last value is
  older than STALE_DAYS. A source that failed while a fallback delivered fresh data is a note, not stale.
- an index (measure "index") has no currency: it is in points or base 100; the quote currency stays in
  security.currency. A rate or share (measure "percent") has none either.
"""

from datetime import date, timedelta

FREQS = ("D", "W", "M", "Q", "A")
CALENDARS = ("B3", "NYSE", "exchange", "calendar_days", "publisher")
BASES = ("unadjusted", "split_adjusted", "total_return", "as_published", "mixed")
MEASURES = ("price", "index", "percent", "level")
DIVIDEND_STATUS = ("fetched", "not_fetched", "failed", "unavailable")

COTAHIST = "B3 COTAHIST (manual)"  # sources.cotahist.SOURCE (raw, as-traded closes)
FIXTURE = "FIXTURE"  # fixtures.SOURCE starts with it
# Daily markets: a last price older than this many calendar days is flagged stale (weekends and B3/NYSE holidays fit).
STALE_DAYS = {"B3": 5, "NYSE": 5, "exchange": 5, "calendar_days": 2}
# The exact phrases the price modules write when they served a cached copy after a failed refresh
# (macroseries._sgs/_cmd/_ibov: "… servindo cache"; markets._yf_prices: "falha ao atualizar — dados em cache de …").
# Not "dados em cache" alone: "sem dados em cache" means the opposite.
CACHE_MARKERS = ("servindo cache", "falha ao atualizar — dados em cache")
# Markets whose prices are strictly positive (a 0 there is a missing value written as zero). Commodities (WTI went
# negative in 2020), Yahoo futures and custom indices may legitimately be <= 0.
POSITIVE_MARKETS = {"BR", "US", "CRYPTO", "PERP", "INDEX", "FX"}
YF_POSITIVE_CLASSES = {"EQ", "ETF", "FUND", "FX", "CRYPTO"}
YF_DIVIDEND_CLASSES = {"EQ", "ETF", "FUND"}
YIELD_INDICES = {"^TNX", "^TYX", "^FVX", "^IRX"}  # Cboe Treasury yield indices on Yahoo: values are % a.a.
# Export rule of personal data (ai_exposure class "personal": ledger, portfolio analytics, saved cases, CIX…): the
# user may export it to their own computer; it is never shared or sent anywhere by the app, and ASK reads it only with
# the opt-in in ASK → Ajustes.
PERSONAL_NOTE = ("dados pessoais: exportação só para uso próprio (arquivo local); não compartilhar; "
                 "o ASK só lê com a permissão em ASK → Ajustes")
INDEX_NO_CURRENCY = "índice: pontos / base 100, sem moeda (a moeda de cotação fica em security.currency)"


# ------------------------------------------------------------------ shared pieces

def licences(sources) -> list[dict]:
    """Licence of each source, from the SOURCES connector registry (not duplicated here)."""
    from .. import connectors
    out, seen = [], set()
    for s in sources or ():
        if not s or s in seen:
            continue
        seen.add(s)
        hit = next((c for c in connectors.CONNECTORS
                    if c.get("source") and (s == c["source"] or s.startswith(c["source"]))), None)
        out.append({"source": s, "licence": hit.get("licence") if hit else None})
    return out


def usage(pattern: str, sources, refs=()) -> dict:
    """Export and ASK rules. The AI class is ai_exposure's class of the route (the policy lives there); a response
    naming a CIX custom index is personal, as ai_exposure treats it."""
    from .. import ai_exposure as ax
    cls = ax.route_class(pattern) or ax.NEVER  # unclassified fails closed, like the ASK policy
    if cls == ax.PUBLIC and ax.references_custom_index(*refs):
        cls = ax.PERSONAL
    lic = licences(sources)
    licensed = [s for s in sources or () if "factset" in str(s).lower()]
    personal_use = sorted({x["source"] for x in lic if x["licence"] and any(
        w in x["licence"].lower() for w in ("uso pessoal", "não distribuir", "personal use"))})
    note = None
    if licensed:
        note = "dados FactSet licenciados: fora das exportações"
    elif cls == ax.NEVER:
        note = "rota fora da exportação"
    elif cls == ax.PERSONAL:
        note = PERSONAL_NOTE
    elif personal_use:
        note = "uso pessoal — não redistribuir (" + ", ".join(personal_use) + ")"
    return {"export": cls != ax.NEVER and not licensed, "export_note": note, "ai_class": cls, "licences": lic}


def infer_freq(dates: list[str]) -> str | None:
    """The frequency CALC and ECON infer (ecst.infer_freq, so the three agree); None under 3 observations, where
    ecst would answer "A" by default."""
    tail = [d for d in dates if d][-13:]
    if len(tail) < 3:
        return None
    from ..ecst import infer_freq as ecst_freq  # lazy: ecst pulls in fx/bcb (config)
    return ecst_freq([{"date": d} for d in tail])


def currency_of_unit(unit: str | None) -> str | None:
    u = (unit or "").strip()
    for prefix, cur in (("R$", "BRL"), ("US$", "USD"), ("€", "EUR"), ("£", "GBP")):
        if u.startswith(prefix):
            return cur
    return None


def measure_of(unit: str | None) -> str | None:
    """Index vs rate vs price vs level, from the published unit (so a % rate is never read as an index). A money per
    unit quote (R$/US$, R$/EUR, US$/bbl) is a price, as the same FX id is in /api/prices."""
    u = (unit or "").strip().lower()
    if not u:
        return None
    if "%" in u or u in ("pp", "p.p.") or "a.a." in u or "a.m." in u:
        return "percent"
    if "índice" in u or "indice" in u or "index" in u or "=100" in u or u in ("pts", "pontos", "points"):
        return "index"
    if currency_of_unit(unit) and "/" in u:
        return "price"
    return "level"


def rate_period(unit: str | None) -> str | None:
    """Period of a % rate as published: a.a. (per year), a.m. (per month), a.d. (per day)."""
    u = (unit or "").lower()
    return next((p for p in ("a.a.", "a.m.", "a.d.") if p in u), None)


def cache_stale(errors) -> str | None:
    """The first error saying a cached copy was served, or None."""
    return next((str(e) for e in errors or () if any(m in str(e).lower() for m in CACHE_MARKERS)), None)


def base(**fields) -> dict:
    """A metadata block with every field present; null fields get their reason from `why` (field -> reason)."""
    why = fields.pop("why", {})
    m = {"currency": None, "unit": None, "frequency": None, "calendar": None, "measure": None, "adjustment": None,
         "transformation": None, "asof": None, "published_at": None, "ingested_at": None,
         "stale": False, "stale_reason": None, "partial": False, "partial_reason": None,
         "missing_values": 0, "missing_reason": None, "revision": None, "usage": None, "null_reasons": {}, "notes": [],
         "volume_unit": None}
    m.update(fields)
    m["null_reasons"] = {k: r for k, r in why.items() if m.get(k) is None and r}
    return m


def _age_stale(asof: str | None, calendar: str | None, today: date) -> str | None:
    limit = STALE_DAYS.get(calendar or "")
    if not asof or limit is None:
        return None
    days = (today - date.fromisoformat(asof)).days
    return f"último dado em {asof} ({days} dias)" if days > limit else None


def _join(msgs, n=2) -> str:
    msgs = [str(m) for m in msgs if m]
    return "; ".join(msgs[:n]) + (f" (+{len(msgs) - n})" if len(msgs) > n else "")


# ------------------------------------------------------------------ prices (flow 1)

_MARKET = {  # market -> (calendar, measure)
    "BR": ("B3", "price"), "US": ("NYSE", "price"), "YF": ("exchange", "price"), "CRYPTO": ("calendar_days", "price"),
    "PERP": ("calendar_days", "price"), "INDEX": ("publisher", "index"), "FX": ("publisher", "price"),
    "CMDTY": ("exchange", "price"), "CIX": (None, "index"),
}


def market_of(sec: dict) -> str:
    return sec.get("market") or "BR"


def positive_rule(sec: dict) -> bool:
    """Whether this security's prices must be > 0. A Yahoo id whose class could not be read (quote unavailable:
    markets._yf_security answers "EQ" with unresolved) gets no rule: it may be a future."""
    mkt = market_of(sec)
    if mkt == "YF":
        return not sec.get("unresolved") and sec.get("class") in YF_POSITIVE_CLASSES
    return mkt in POSITIVE_MARKETS


def _yf_kind(sec: dict) -> str:
    if sec.get("unresolved"):
        return "unknown"
    if str(sec.get("symbol") or "").upper() in YIELD_INDICES:
        return "yield"
    return str(sec.get("class") or "EQ")


def price_adjustment(market: str, sources: set, payload: dict, fixture: bool, sec: dict) -> dict:
    """Basis of close and adj_close, per market (see the module docstrings of app.h_prices / markets.prices)."""
    status = payload.get("dividends_status")
    if market == "BR":
        # h_prices restates raw COTAHIST bars to today's shares with brapi's share events (cotahist_units "current",
        # close_raw = as traded); without the events they stay raw ("raw"): mixed next to brapi's bars.
        cot, others = COTAHIST in sources, sources - {COTAHIST}
        units = payload.get("cotahist_units")
        note = "adj_close = close × Π(1 − D/P) nas datas-com (proventos brutos, JCP antes do IR)"
        if fixture:
            close = "unadjusted"
        elif cot and payload.get("cotahist_check"):
            close = "mixed"
            note = (f"COTAHIST convertido não confere com a brapi ({payload['cotahist_check']}): base mista. " + note)
        elif cot and units == "raw":
            close = "mixed" if others else "unadjusted"
            note = ("eventos de ações da brapi não lidos: COTAHIST como negociado" +
                    (", brapi em ações atuais — um desdobramento no período aparece como salto em close. " if others
                     else ". ") + note)
        else:
            close = "split_adjusted"
            if cot:
                note = ("COTAHIST convertido para ações atuais com os eventos da brapi (close_raw = como negociado). "
                        + note)
        with_divs = fixture or status == "fetched"
        if not with_divs:
            note = "proventos não obtidos: adj_close = close"
        return {"close": close, "adj_close": ("total_return" if close != "mixed" else "mixed") if with_divs else close,
                "note": note}
    if market == "US":
        tiingo, fallback = "Tiingo" in sources, sources - {"Tiingo"} - {s for s in sources if s.startswith("Finnhub")}
        adj = "total_return" if tiingo and not fallback else "mixed" if tiingo else "unadjusted"
        return {"close": "unadjusted", "adj_close": adj,
                "note": "close bruto (como negociado; split_adj = desdobramentos posteriores à barra); "
                        "adj_close = adjClose da Tiingo (desdobramentos e dividendos)" if tiingo else
                        "close bruto; sem Tiingo, adj_close = close (Polygon/Yahoo de reserva)"}
    if market == "YF":
        kind = _yf_kind(sec)
        if kind in YF_DIVIDEND_CLASSES:
            return {"close": "split_adjusted", "adj_close": "total_return",
                    "note": "Yahoo: close ajustado por desdobramentos; adj_close inclui dividendos"}
        if kind in ("INDEX", "yield"):
            return {"close": "as_published", "adj_close": "as_published", "note": "índice como publicado"}
        if kind == "unknown":
            return {"close": "as_published", "adj_close": "as_published",
                    "note": "classe do ativo desconhecida (cotação Yahoo indisponível): base como publicada"}
        return {"close": "unadjusted", "adj_close": "unadjusted", "note": "sem eventos corporativos: adj_close = close"}
    if market in ("CRYPTO", "PERP"):
        return {"close": "unadjusted", "adj_close": "unadjusted", "note": "sem eventos corporativos: adj_close = close"}
    return {"close": "as_published", "adj_close": "as_published", "note": None}


def _null_zero_ohlc(bars: list[dict]) -> tuple[list[dict], int]:
    """open/high/low of 0 or less on a positive-price market are missing values written as 0: null them (copies)."""
    out, n = [], 0
    for b in bars:
        bad = [k for k in ("open", "high", "low") if type(b.get(k)) in (int, float) and b[k] <= 0]
        if bad:
            n += len(bad)
            b = {**b, **{k: None for k in bad}}
        out.append(b)
    return out, n


def _volume_unit(market: str, sources: set, sec: dict) -> str | None:
    """COTAHIST's volume is the traded amount in R$ (VOLTOT); brapi, Tiingo, Yahoo and the exchanges give shares or
    units of the base asset. The stored data is unchanged: the unit is stated."""
    if market == "BR":
        cot, others = COTAHIST in sources, sources - {COTAHIST}
        if cot and others:
            return "misto: BRL negociado (COTAHIST) e ações (brapi)"
        return "BRL" if cot else "shares" if others else None
    if market in ("US", "YF"):
        return "shares"
    if market in ("CRYPTO", "PERP"):
        return f"{str(sec.get('ticker') or '').split('-')[0] or 'base'} (unidades do ativo)"
    return None


def prices(path: str, payload: dict, pattern: str, today: date | None = None) -> dict:
    today = today or date.today()
    sec = payload.get("security") or {}
    bars = payload.get("bars") or []
    sources = set(payload.get("sources") or [])
    fixture = any(str(s).startswith(FIXTURE) for s in sources) or str(sec.get("source") or "").startswith(FIXTURE)
    market = market_of(sec)
    calendar, measure = _MARKET.get(market, (None, None))
    notes = [str(n) for n in payload.get("notes") or []]
    unit = sec.get("unit")
    if market == "YF":
        kind = _yf_kind(sec)
        if kind == "INDEX":
            measure = "index"
        elif kind == "yield":
            measure, unit = "percent", unit or "% a.a."
        elif kind == "unknown":
            notes.append("classe do ativo Yahoo desconhecida (cotação indisponível): sem regra de preço positivo")
    out_bars = bars
    if positive_rule(sec):
        out_bars, zeros = _null_zero_ohlc(bars)
        if zeros:
            notes.append(f"{zeros} valores open/high/low ≤ 0 tratados como ausentes (null)")
    cur = None
    if measure not in ("index", "percent"):
        cur = sec.get("currency") or ("BRL" if market == "BR" else "USD" if market == "US" else None)
    if not unit and cur:
        if market in ("BR", "US") or (market == "YF" and sec.get("class") in YF_DIVIDEND_CLASSES):
            unit = f"{cur}/share"
        elif market == "CRYPTO":
            unit = f"{cur}/{str(sec.get('ticker') or '').split('-')[0] or 'unit'}"
        elif measure == "price":
            unit = cur
    closes = [b for b in out_bars if b.get("close") is not None]
    asof = closes[-1]["date"] if closes else None
    errors = [str(e) for e in payload.get("errors") or []]
    stale_reason = payload.get("stale_reason") or cache_stale(errors) or (None if fixture else _age_stale(asof, calendar, today))
    notes += [f"fonte: {e}" for e in errors if e != stale_reason]
    status = payload.get("dividends_status")
    partial = None
    if not bars:
        partial = "sem barras de preço"
    elif market == "BR" and not fixture and status in ("not_fetched", "failed", "unavailable"):
        partial = f"{payload.get('dividends_note') or 'proventos não obtidos'}: adj_close = close"
    missing = len(out_bars) - len(closes)
    frequency = infer_freq([b["date"] for b in closes[-13:]]) or ("D" if calendar else None)
    volume_unit = _volume_unit(market, sources, sec)
    return {**payload, "bars": out_bars, "metadata": base(
        currency=cur, unit=unit, frequency=frequency, calendar=calendar, measure=measure,
        adjustment=price_adjustment(market, sources, payload, fixture, sec), asof=asof,
        ingested_at=payload.get("ingested_at"),
        stale=stale_reason is not None, stale_reason=stale_reason, partial=partial is not None, partial_reason=partial,
        missing_values=missing, missing_reason="fonte sem fechamento nesta data" if missing else None,
        usage=usage(pattern, sorted(sources), (path, str(sec.get("ticker") or ""))), notes=notes, volume_unit=volume_unit,
        why={"currency": INDEX_NO_CURRENCY if measure == "index" else "rendimento em %: sem moeda" if measure == "percent"
             else "moeda não informada pela fonte",
             "unit": "unidade não informada pela fonte",
             "frequency": "frequência não identificada (menos de 3 observações)",
             "calendar": "índice customizado: calendário dos componentes" if market == "CIX" else "calendário não identificado",
             "asof": "sem preços", "published_at": "preço de mercado: a data do pregão é asof (sem data de publicação)",
             "ingested_at": "sem registro de coleta (fixture ou série calculada)"})}


# ------------------------------------------------------------------ total return (flow 1)

_KIND = {"br": ("B3", "BRL"), "us": ("NYSE", "USD"), "crypto": ("calendar_days", None), "yf": ("exchange", None),
         "index": ("publisher", None), "cmdty": ("exchange", None), "fx": ("publisher", None)}


def tr_item(item: dict, pattern: str, path: str, today: date) -> dict:
    kind = item.get("kind")
    calendar, cur0 = _KIND.get(kind, (None, None))
    cur = None if kind == "index" else item.get("currency") or cur0
    errors = item.get("errors") or []
    stale = item.get("stale_reason") or cache_stale(errors) or _age_stale(
        item.get("last_date"), calendar if kind in ("br", "us", "crypto", "yf") else None, today)
    partial = []
    if item.get("partial"):
        partial.append(f"histórico menor que o período: medido desde {(item.get('metrics') or {}).get('since')}")
    if kind == "br" and item.get("dividends_status") in ("not_fetched", "failed", "unavailable"):
        partial.append("proventos não obtidos: retorno total = preço")
    dates = item.get("dates") or []
    return {**item, "metadata": base(
        currency=cur, unit="índice (1,0 no início do período)", frequency=infer_freq(dates), calendar=calendar,
        measure="index", adjustment={"value": "total_return", "note": "tr: proventos reinvestidos na data ex; pr: só preço. "
                                     + str(item.get("basis") or "")},
        transformation="rebase", asof=item.get("last_date"), ingested_at=item.get("ingested_at"),
        stale=stale is not None, stale_reason=stale, partial=bool(partial), partial_reason="; ".join(partial) or None,
        usage=usage(pattern, item.get("sources") or [], (path, str(item.get("ticker") or ""))),
        why={"currency": INDEX_NO_CURRENCY if kind == "index" else "moeda não informada pela fonte",
             "frequency": "frequência não identificada (menos de 3 observações)",
             "calendar": "calendário não identificado",
             "asof": "sem histórico", "published_at": "preço de mercado: a data do pregão é asof (sem data de publicação)",
             "ingested_at": "coleta não registrada por esta fonte"})}


def total_return(path: str, payload: dict, pattern: str, today: date | None = None) -> dict:
    return tr_item(payload, pattern, path, today or date.today())


def tra(path: str, payload: dict, pattern: str, today: date | None = None) -> dict:
    today = today or date.today()
    items = [tr_item(it, pattern, path, today) for it in payload.get("items") or []]
    errors = payload.get("errors") or {}
    metas = [it["metadata"] for it in items]
    curs = sorted({m["currency"] for m in metas if m["currency"]})  # an index has none: not a "different currency"
    cals = sorted({m["calendar"] for m in metas if m["calendar"]})
    freqs = {m["frequency"] for m in metas}
    lasts = sorted({it.get("last_date") for it in items if it.get("last_date")})
    stale = [f"{it['ticker']}: {it['metadata']['stale_reason']}" for it in items if it["metadata"]["stale"]]
    partial = [f"{it['ticker']}: {it['metadata']['partial_reason']}" for it in items if it["metadata"]["partial"]]
    if errors:
        partial.insert(0, "sem dados para " + ", ".join(sorted(errors)))
    if len(lasts) > 1 and (date.fromisoformat(lasts[-1]) - date.fromisoformat(lasts[0])).days > 5:
        partial.append(f"últimas datas diferentes ({lasts[0]} … {lasts[-1]}): os retornos não cobrem o mesmo período")
    sources = sorted({s for it in items for s in it.get("sources") or []})
    return {**payload, "items": items, "metadata": base(
        currency=curs[0] if len(curs) == 1 else None, unit="índice (1,0 no início do período)",
        frequency=next(iter(freqs)) if len(freqs) == 1 else None,
        calendar=cals[0] if len(cals) == 1 else None, measure="index",
        adjustment={"value": "total_return", "note": "por item: veja items[].metadata.adjustment"}, transformation="rebase",
        asof=lasts[0] if lasts else None,
        ingested_at=min((m["ingested_at"] for m in metas if m["ingested_at"]), default=None),
        stale=bool(stale), stale_reason=_join(stale, 3) or None, partial=bool(partial), partial_reason=_join(partial, 3) or None,
        usage=usage(pattern, sources, (path, *(str(it.get("ticker") or "") for it in items), *errors)),
        why={"currency": ("itens em moedas diferentes (" + ", ".join(curs) + "): retornos em moeda local, sem conversão")
             if len(curs) > 1 else "itens sem moeda (índices)" if items else "sem itens",
             "frequency": "itens com frequências diferentes" if items else "sem itens",
             "calendar": "itens com calendários diferentes (" + ", ".join(cals) + ")" if len(cals) > 1 else "calendário não identificado",
             "asof": "sem itens", "published_at": "preço de mercado: a data do pregão é asof (sem data de publicação)",
             "ingested_at": "coleta não registrada pelas fontes dos itens"})}


# ------------------------------------------------------------------ macro series (flow 4)

def _revision(sid: str, freq: str | None, fixture: bool) -> dict:
    from .. import vintages
    src = sid.split(":", 1)[0].upper()
    if fixture:
        return {"tracked": False, "history": None, "note": "fixture: sem histórico de revisões"}
    if src == "FRED":
        return {"tracked": True, "history": f"VINT {sid}", "note": "ALFRED (arquivo de vintages do St. Louis Fed)"}
    if src in vintages.NO_CAPTURE:
        return {"tracked": False, "history": None, "note": "fixings não são revisados"}
    if freq in vintages.SKIP_FREQS:
        return {"tracked": False, "history": None, "note": "série diária: revisões não registradas"}
    return {"tracked": True, "history": f"VINT {sid}",
            "note": "captura local: cada revisão é datada quando o terminal a viu (não a data oficial)"}


def series(path: str, payload: dict, pattern: str, today: date | None = None) -> dict:
    today = today or date.today()
    obs = payload.get("obs") or []
    sid = str(payload.get("id") or "")
    src = payload.get("source")
    fixture = str(src or "").startswith(FIXTURE)
    vals = [o for o in obs if o.get("value") is not None]
    past = [o for o in vals if str(o.get("date")) <= today.isoformat()]  # later dates are projections (IMF WEO)
    freq = payload.get("freq") if payload.get("freq") in FREQS else infer_freq([o["date"] for o in vals])
    unit = payload.get("unit") or None
    measure = measure_of(unit)
    missing = len(obs) - len(vals)
    stale = (payload.get("error") or "falha ao atualizar: servindo cache") if payload.get("stale") else None
    notes = []
    if len(past) < len(vals):
        notes.append(f"{len(vals) - len(past)} observações depois de hoje (projeções, a partir de "
                     f"{vals[len(past)]['date']}): asof é o último dado até hoje")
    return {**payload, "metadata": base(
        currency=currency_of_unit(unit) if measure in ("price", "level") else None, unit=unit, frequency=freq,
        calendar="publisher", measure=measure,
        adjustment={"value": "as_published", "note": None}, transformation="none",
        asof=past[-1]["date"] if past else None, ingested_at=payload.get("ingested_at"),
        stale=stale is not None, stale_reason=stale, partial=not vals,
        partial_reason=None if vals else (payload.get("error") or "sem observações no período"),
        missing_values=missing, missing_reason="observação publicada sem valor (ex.: '.' no FRED)" if missing else None,
        revision=_revision(sid, freq, fixture), usage=usage(pattern, [src] if src else [], (path, sid)), notes=notes,
        why={"currency": "sem moeda (taxa, índice ou quantidade não monetária)" if unit else "unidade não informada",
             "unit": "unidade não informada pela fonte", "frequency": "frequência não identificada",
             "asof": "só projeções (nenhum dado até hoje)" if vals else "sem observações",
             "published_at": "a fonte não informa a data de divulgação (VINT registra quando cada revisão foi vista)",
             "ingested_at": "sem registro de coleta"})}


def calc(path: str, payload: dict, pattern: str, today: date | None = None) -> dict:
    inputs = payload.get("inputs") or []
    obs = payload.get("obs") or []
    stale = [f"{i.get('id')}: {i.get('error') or 'falha ao atualizar'}" for i in inputs if i.get("stale")]
    measures = {measure_of(i.get("unit")) for i in inputs} - {None}
    notes = []
    if "percent" in measures and measures & {"index", "level", "price"}:
        notes.append("entradas misturam taxa (%) e índice/nível: confira se a fórmula compara grandezas compatíveis")
    periods = sorted({p for i in inputs if (p := rate_period(i.get("unit")))})
    if len(periods) > 1:
        notes.append(f"taxas de períodos diferentes (% {', % '.join(periods)}): converta com ANN/ACC antes de combinar")
    freqs = {i.get("freq") for i in inputs}
    if len(freqs) > 1:
        notes.append(f"frequências diferentes ({', '.join(sorted(str(f) for f in freqs))}) alinhadas pela mais baixa "
                     f"({payload.get('freq')}): último valor de cada período")
    units = {i.get("unit") for i in inputs}
    return {**payload, "metadata": base(
        unit=None, frequency=payload.get("freq") if payload.get("freq") in FREQS else None, calendar="publisher",
        adjustment={"value": "as_published", "note": "fórmula sobre as séries como publicadas"},
        transformation=str(payload.get("expr") or ""), asof=obs[-1]["date"] if obs else None,
        ingested_at=payload.get("ingested_at"), stale=bool(stale), stale_reason=_join(stale, 3) or None,
        usage=usage(pattern, payload.get("sources") or [], (path, str(payload.get("expr") or ""),
                                                            *(str(i.get("id") or "") for i in inputs))),
        notes=notes,
        why={"currency": "resultado de fórmula: moeda não inferida",
             "unit": "resultado de fórmula: unidade não inferida" + (f" (entrada: {next(iter(units))})" if len(units) == 1 else " (veja inputs)"),
             "frequency": "frequência não identificada", "asof": "resultado vazio",
             "published_at": "resultado calculado: sem data de divulgação",
             "ingested_at": "sem registro de coleta das entradas"})}
