"""RMS x ASK: the thesis pack and the ready-made prompts / workflows that let the assistant ground a thesis review in
the user's own research (docs/rms.md, image 3).

  * pack(ticker, months) -> one dict with everything a review needs: the thesis (current text, history), the research
    fields with the dates they were set, price performance (since the thesis, since the recommendation, over the
    window, against the index), analyst consensus (ANR), the last reported quarters (EM), news of the window, the
    latest RMS notes, the KPI log and deterministic checks (no AI). Every block is {..., source, asof} or {error}:
    one failing source never hides the others. Route: GET /api/rms/pack/<ticker>?months=3.
  * review_prompt / prompts: the question a "Ask AI" button sends; GET /api/rms/ask/prompts?ticker=.
  * WORKFLOWS: built-in ASK workflows in the shape of askflows.BUILTIN ({"pt": spec, "en": spec}); SYSTEM_HINT: the
    paragraph ai.SYSTEM carries about RMS.

Personal data (the thesis, notes, targets): ai_exposure class PERSONAL.
"""

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import rms, store
from .net import now_iso

NEWS_CAP = 25
NOTES_CAP = 10
KPI_CAP = 20
THESIS_CAP = 6000
QUARTERS = 4
STALE_MODEL_DAYS = 120
STALE_NOTE_DAYS = 90
_B3 = re.compile(r"^[A-Z]{4}\d{1,2}$")


# ------------------------------------------------------------------ helpers

def _day(s):
    try:
        return date.fromisoformat(str(s)[:10])
    except (TypeError, ValueError):
        return None


def _days_since(s, today: date):
    d = _day(s)
    return (today - d).days if d else None


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _chg(last, base):
    return last / base - 1 if last is not None and base else None


def _guard(fn):
    try:
        return fn()
    except Exception as e:  # noqa: BLE001 — a block fails alone
        return {"error": f"{e}"[:200] or e.__class__.__name__}


# ------------------------------------------------------------------ blocks that read the local store

def _research(cur: dict) -> dict:
    out = {}
    for key, f in (("stage", rms.F_STAGE), ("rec", rms.F_REC), ("base_target", rms.F_TARGET), ("bull_target", rms.F_BULL),
                   ("bear_target", rms.F_BEAR), ("theme", rms.F_THEME), ("analyst", rms.F_ANALYST),
                   ("conviction", rms.F_CONVICTION), ("catalysts", rms.F_CATALYSTS), ("risks", rms.F_RISKS),
                   ("init_date", rms.F_INIT_DATE), ("model_date", rms.F_MODEL_DATE)):
        c = cur.get(f)
        out[key] = {"value": c["value"], "as_of": c["as_of"], "author": c.get("author")} if c else None
    out["source"] = "RMS (UD_BUYSIDE_EQ_*)"
    out["asof"] = rms.today()
    return out


def _thesis(ticker: str, cur: dict) -> dict:
    c = cur.get(rms.F_THESIS)
    hist = [r for r in rms.field_history(ticker, rms.F_THESIS) if r["value"]]
    versions = [{"as_of": r["as_of"], "author": r.get("author"), "doc_id": r.get("doc_id"), "chars": len(str(r["value"])),
                 "excerpt": str(r["value"])[:300]} for r in reversed(hist)][:10]
    return {"text": str(c["value"])[:THESIS_CAP] if c else None, "as_of": c["as_of"] if c else None,
            "author": c.get("author") if c else None, "field": rms.F_THESIS, "n_versions": len(hist),
            "versions": versions, "source": "RMS", "asof": rms.today()}


def _notes(ticker: str) -> dict:
    rms.db()
    rows = store.rows(
        "SELECT d.* FROM rms_doc d JOIN rms_doc_ticker t ON t.doc_id=d.id WHERE t.ticker=? AND d.status!='archived' "
        "ORDER BY d.doc_date DESC, d.id DESC LIMIT ?", (ticker, NOTES_CAP))
    items = []
    for r in rows:
        s = rms.summary(r, 400)
        items.append({k: s[k] for k in ("id", "title", "doc_type", "doc_date", "owner", "status", "excerpt")})
    return {"items": items, "n": len(items), "source": "RMS", "asof": rms.today()}


def _kpis(ticker: str) -> dict:
    rms.db()
    rows = store.rows("SELECT id, name, period, expected, actual, consensus, unit, comment, doc_id FROM rms_kpi "
                      "WHERE ticker=? ORDER BY updated_at DESC, id DESC LIMIT ?", (ticker, KPI_CAP))
    for r in rows:
        r["surprise"] = _chg(_num(r["actual"]), _num(r["expected"])) if r["expected"] else None
    return {"rows": rows, "source": "RMS", "asof": rms.today()}


# ------------------------------------------------------------------ blocks that call other sources

def _price_block(ticker, cur, months, today, prices_fn):
    pp = rms.price_path(ticker, prices_fn)
    bars, last, last_d = pp["bars"], pp["last"], pp["date"]
    start = (today - timedelta(days=round(months * 30.4))).isoformat()
    thesis_d = (cur.get(rms.F_THESIS) or {}).get("as_of")
    rec_d = (cur.get(rms.F_REC) or {}).get("as_of")

    def since(day):
        if not day:
            return None
        c = rms.close_on(bars, day)
        return {"from": c[0], "close": c[1], "chg": _chg(last, c[1])} if c else None

    idx_t = "^BVSP" if _B3.match(ticker) else "^GSPC"
    idx = {"ticker": idx_t}
    try:
        ip = rms.price_path(idx_t, prices_fn)
        ic = rms.close_on(ip["bars"], start)
        idx.update({"last": ip["last"], "chg_window": _chg(ip["last"], ic[1]) if ic else None})
    except Exception as e:  # noqa: BLE001
        idx["error"] = f"{e}"[:160]
    win = since(start)
    rel = None
    if win and win["chg"] is not None and idx.get("chg_window") is not None:
        rel = win["chg"] - idx["chg_window"]
    return {"last": last, "date": last_d, "since_thesis": since(thesis_d), "since_rec": since(rec_d),
            "window": {**(win or {}), "months": months, "from_requested": start}, "index": idx,
            "relative_to_index": rel, "source": pp.get("source"), "asof": last_d}


def _market(ticker: str) -> str:
    """The spelling the consensus / earnings sources expect: a bare US code ("NVDA") as NVDA.US (rmsviews.us_ticker)."""
    try:
        from .rmsviews import us_ticker
        return us_ticker(ticker) or ticker
    except Exception:  # noqa: BLE001
        return ticker


def _consensus_block(ticker, deps):
    fn = deps.get("consensus")
    if fn is None:
        from . import analyst
        fn = analyst.snapshot
        ticker = _market(ticker)
    s = fn(ticker)
    return {"target": s.get("target"), "rec": s.get("rec"), "trend": (s.get("trend") or [])[:2],
            "periods": s.get("periods"), "forward_pe": s.get("forward_pe"), "price": s.get("price"),
            "recent_actions": (s.get("actions") or [])[:8], "source": s.get("source"),
            "asof": s.get("ingested_at") or now_iso()}


def _earnings_block(ticker, deps):
    fn = deps.get("earnings")
    if fn is not None:
        return fn(ticker)
    from . import earnmatrix
    ticker = _market(ticker)
    today = rms.today()
    figs = {}
    meta = None
    for code in ("SALES", "EPS", "EBIT", "NI"):
        m = earnmatrix.matrix(ticker, code, 3)
        meta = meta or m
        cells = []
        for row in m["years"]:
            for k, q in enumerate(row["quarters"]):
                if q["value"] is not None and (q.get("available_at") or q["end"]) <= today:
                    cells.append((q["end"], q["value"], row["fy"], k + 1))
        figs[code] = {c[0]: c for c in cells}
    ends = sorted(set(figs["SALES"]) | set(figs["EPS"]))[-QUARTERS:]
    rows = []
    for e in ends:
        def v(code):
            c = figs[code].get(e)
            return c[1] if c else None
        sales = v("SALES")
        rows.append({"period_end": e, "revenue": sales, "eps": v("EPS"), "ebit": v("EBIT"), "net_income": v("NI"),
                     "ebit_margin": v("EBIT") / sales if sales and v("EBIT") is not None else None,
                     "net_margin": v("NI") / sales if sales and v("NI") is not None else None})
    for i, r in enumerate(rows):
        yoy = next((p for p in rows if p["period_end"][5:] == r["period_end"][5:] and p["period_end"] < r["period_end"]), None)
        r["revenue_yoy"] = _chg(r["revenue"], yoy["revenue"]) if yoy else None
    out = {"quarters": rows, "currency": meta.get("currency"), "source": (meta.get("meta") or {}).get("source"),
           "asof": (meta.get("meta") or {}).get("as_of") or now_iso()}
    if not rows:
        out["note"] = "sem trimestres reportados no terminal / no reported quarters in the terminal"
    elif len(rows) < QUARTERS:
        out["note"] = f"só {len(rows)} trimestres disponíveis / only {len(rows)} quarters available"
    return out


def _pick(d: dict, keys):
    for k in keys:
        if d.get(k):
            return d[k]
    return None


def _news_block(ticker, months, deps):
    fn = deps.get("news")
    if fn is None:
        from . import app
        start = (date.today() - timedelta(days=round(months * 30.4))).isoformat()
        res = app.h_news({"ticker": ticker, "tickers": ticker, "limit": "80", "from": start})
    else:
        res = fn(ticker, months)
    raw = res.get("results") or res.get("items") or res.get("groups") or []
    start = (date.fromisoformat(rms.today()) - timedelta(days=round(months * 30.4))).isoformat()
    items = []
    for r in raw:
        if not isinstance(r, dict):
            continue
        d = str(_pick(r, ("published_at", "latest", "time", "delivered", "date")) or "")[:10]
        if d and d < start:
            continue
        title = _pick(r, ("title", "subject", "headline"))
        if not title:
            continue
        items.append({"date": d or None, "title": str(title)[:240],
                      "source": _pick(r, ("publisher", "src", "source", "category")),
                      "url": _pick(r, ("url", "link"))})
    items.sort(key=lambda x: x["date"] or "", reverse=True)
    meta = res.get("meta") or {}
    return {"items": items[:NEWS_CAP], "n_total": len(items), "from": start,
            "source": meta.get("source") or res.get("source") or "news", "asof": now_iso()}


# ------------------------------------------------------------------ deterministic checks (no AI)

def checks(research: dict, price: dict, notes: dict, today: date) -> list[dict]:
    """[{id, level: ok|info|warn|alert, pt, en, value}] from the blocks above (a block with an error is skipped)."""
    out = []

    def add(i, level, pt, en, value=None):
        out.append({"id": i, "level": level, "pt": pt, "en": en, "value": value})

    def val(k):
        c = research.get(k) if "error" not in research else None
        return _num(c["value"]) if c else None

    last = price.get("last") if "error" not in price else None
    base, bull, bear = val("base_target"), val("bull_target"), val("bear_target")
    if last is not None:
        if bear is not None:
            if last <= bear:
                add("price_vs_bear", "alert", f"Preço {last:g} no alvo pessimista ou abaixo ({bear:g})",
                    f"Price {last:g} at or below the bear target ({bear:g})", _chg(last, bear))
            else:
                add("price_vs_bear", "ok", f"Preço {_chg(last, bear):+.1%} acima do alvo pessimista",
                    f"Price {_chg(last, bear):+.1%} above the bear target", _chg(last, bear))
        if base is not None:
            if last >= base:
                add("price_vs_base", "warn", f"Preço {last:g} já atingiu o alvo base ({base:g})",
                    f"Price {last:g} has reached the base target ({base:g})", _chg(base, last))
            else:
                add("price_vs_base", "ok", f"Falta {_chg(base, last):+.1%} até o alvo base",
                    f"{_chg(base, last):+.1%} to the base target", _chg(base, last))
        if bull is not None and last >= bull:
            add("price_vs_bull", "warn", f"Preço acima do alvo otimista ({bull:g})", f"Price above the bull target ({bull:g})")
    rec = research.get("rec") if "error" not in research else None
    exp = _chg(base, last) if base is not None and last else None
    if rec and exp is not None:
        sign = rms.REC_SIGN.get(rec["value"], 0)
        if sign > 0 and exp < 0:
            add("rec_vs_return", "alert", f"Recomendação {rec['value']} com retorno esperado negativo ({exp:+.1%})",
                f"{rec['value']} recommendation with a negative expected return ({exp:+.1%})", exp)
        elif sign < 0 and exp > 0.10:
            add("rec_vs_return", "warn", f"Recomendação {rec['value']} com retorno esperado de {exp:+.1%}",
                f"{rec['value']} recommendation with an expected return of {exp:+.1%}", exp)
        else:
            add("rec_vs_return", "ok", "Recomendação coerente com o retorno esperado",
                "Recommendation consistent with the expected return", exp)
    md = research.get("model_date") if "error" not in research else None
    if md:
        age = _days_since(md["value"], today)
        if age is not None and age > STALE_MODEL_DAYS:
            add("stale_model", "warn", f"Modelo sem atualização há {age} dias", f"Model not updated for {age} days", age)
    else:
        add("stale_model", "info", "Data do último modelo não registrada", "Last model date not recorded")
    items = notes.get("items") if "error" not in notes else None
    if items is not None:
        age = _days_since(items[0]["doc_date"], today) if items else None
        if age is None:
            add("days_since_note", "warn", "Nenhuma nota no RMS para este ativo", "No RMS note for this security")
        else:
            add("days_since_note", "warn" if age > STALE_NOTE_DAYS else "ok", f"Última nota há {age} dias",
                f"Last note {age} days ago", age)
    return out


# ------------------------------------------------------------------ the pack

def pack(ticker: str, months=3, prices_fn=None, deps: dict | None = None) -> dict:
    """Everything to review the user's RMS thesis on a ticker. `deps` (tests): {consensus, earnings, news} callables."""
    t = rms._norm_ticker(ticker)
    try:
        months = max(1, min(24, int(float(months))))
    except (TypeError, ValueError):
        months = 3
    deps = deps or {}
    today = date.fromisoformat(rms.today())
    cur = _guard(lambda: rms.field_current(t))
    cur_ok = cur if "error" not in cur else {}
    # network blocks in parallel; local SQLite reads stay on this thread
    with ThreadPoolExecutor(max_workers=4) as ex:
        f_price = ex.submit(_guard, lambda: _price_block(t, cur_ok, months, today, prices_fn))
        f_cons = ex.submit(_guard, lambda: _consensus_block(t, deps))
        f_earn = ex.submit(_guard, lambda: _earnings_block(t, deps))
        f_news = ex.submit(_guard, lambda: _news_block(t, months, deps))
        research = _guard(lambda: _research(cur_ok)) if "error" not in cur else cur
        thesis = _guard(lambda: _thesis(t, cur_ok)) if "error" not in cur else cur
        notes = _guard(lambda: _notes(t))
        kpis = _guard(lambda: _kpis(t))
        price, cons, earn, news = f_price.result(), f_cons.result(), f_earn.result(), f_news.result()
    return {"ticker": t, "months": months, "asof": today.isoformat(), "thesis": thesis, "research": research,
            "price": price, "consensus": cons, "earnings": earn, "news": news, "notes": notes, "kpis": kpis,
            "checks": _guard(lambda: checks(research, price, notes, today)),
            "errors": {k: v["error"] for k, v in (("thesis", thesis), ("research", research), ("price", price),
                                                  ("consensus", cons), ("earnings", earn), ("news", news),
                                                  ("notes", notes), ("kpis", kpis)) if "error" in v}}


def h_pack(q, ticker):
    """Everything to review the user's RMS thesis on a ticker: the UD_BUYSIDE_EQ_THESIS text and its history, rec / base /
    bull / bear targets with dates, stage, price performance since the thesis and vs the index, analyst consensus,
    last reported quarters, news of the window (months=3), latest RMS notes, KPIs and deterministic checks. Call this
    first for any thesis review; each block has source and asof or an error."""
    return pack(ticker, q.get("months") or 3)


# ------------------------------------------------------------------ prompts (UI "Ask AI" buttons) and workflows

REVIEW_EN = ("Review my firm's investment thesis on {t} from the UD_BUYSIDE_EQ_THESIS field and evaluate whether it "
             "remains on-track based on recent market events, news, and analyst sentiment. Specifically, compare my "
             "thesis assumptions against current analyst consensus, recent earnings performance, and major news "
             "developments over the past {m} months.")
REVIEW_PT = ("Revise a tese de investimento da minha casa sobre {t}, do campo UD_BUYSIDE_EQ_THESIS, e avalie se ela "
             "continua no caminho com base em eventos de mercado, notícias e sentimento dos analistas. Compare "
             "especificamente as premissas da minha tese com o consenso atual dos analistas, o desempenho recente de "
             "resultados e os principais acontecimentos nas notícias dos últimos {m} meses.")


def review_prompt(ticker: str, lang: str = "en", months=3) -> str:
    t = str(ticker or "").strip().upper() or "<TICKER>"
    return (REVIEW_PT if lang == "pt" else REVIEW_EN).format(t=t, m=int(months or 3))


def prompts(ticker: str | None = None, months=3) -> dict:
    t = str(ticker or "").strip().upper() or None
    tt = t or "<TICKER>"
    items = [
        {"id": "thesis_review", "label_pt": "Revisar tese", "label_en": "Review thesis",
         "prompt": review_prompt(tt, "en", months)},
        {"id": "what_changed", "label_pt": "O que mudou", "label_en": "What changed",
         "prompt": (f"What changed in my research on {tt} over the last 30 days? Use /api/rms/fields/{tt}/history and "
                    f"the newest notes (/api/rms/docs?ticker={tt}).")},
        {"id": "stage_compare", "label_pt": "Comparar ideias do estágio", "label_en": "Compare ideas in stage",
         "prompt": "Compare my ideas in the ACTIVE stage using /api/rms/pipeline: expected return, risk/reward, "
                   "conviction and latest note; rank them and say which deserve attention."},
    ]
    for i in items:  # the Portuguese question for the UI that sends the user's language
        if i["id"] == "thesis_review":
            i["prompt_pt"] = review_prompt(tt, "pt", months)
    return {"ticker": t, "prompts": items}


def h_prompts(q):
    """The ready-made ASK questions over the user's RMS research (thesis review, what changed, compare a stage) for the
    "Ask AI" chips; pure, no side effects. ticker= fills the placeholder."""
    return prompts(q.get("ticker"), q.get("months") or 3)


SYSTEM_HINT = (
    "The user's own research lives in RMS (personal data: needs the ASK personal-data opt-in). Custom data fields "
    "UD_* per security (UD_BUYSIDE_EQ_THESIS = investment thesis, _REC, _TARGET_PX / _BULL_TARGET / _BEAR_TARGET, "
    "_IDEA_STAGE, _CATALYSTS, _RISKS…) with their dated history are at /api/rms/fields/<ticker>; notes and documents "
    "at /api/rms/search?q= and /api/rms/docs?ticker= (one document with its attachment list at /api/rms/docs/<id>; an "
    "attachment's extracted text, paged, at /api/rms/attachments/<id>/text); model portfolios (ALOC) at "
    "/api/alloc, one with its sleeves, targets and drift at /api/alloc/<id> and its rebalance trades at "
    "/api/alloc/<id>/rebalance?cash=; the idea pipeline at /api/rms/pipeline. For any question about "
    "the user's thesis on a security, call /api/rms/pack/<ticker> FIRST (thesis, targets, price since the thesis, "
    "consensus, last quarters, news, notes, KPIs, checks in one answer), then the consensus, earnings and news routes "
    "only for what it lacks. Quote the user's thesis as theirs, cite the date of every figure and never treat a "
    "missing block as zero.")

_TOOLS = ["api_get", "show_table", "show_chart"]

_REVIEW_STEP_EN = (
    "Review my firm's investment thesis on $TICKER from the UD_BUYSIDE_EQ_THESIS field and evaluate whether it "
    "remains on-track based on recent market events, news, and analyst sentiment. Specifically, compare my thesis "
    "assumptions against current analyst consensus, recent earnings performance, and major news developments over the "
    "past $MONTHS months. Read /api/rms/pack/$TICKER?months=$MONTHS first, then the consensus (/api/analyst/$TICKER), "
    "earnings (/api/em/$TICKER) and news (/api/news?ticker=$TICKER) routes only for gaps. Title: '$TICKER Investment "
    "Thesis Review — <date>'. Restate the thesis (author, date), then numbered sections: 1. Earnings performance "
    "(quarterly table with show_table: Quarter | Revenue | EPS | margins), 2. Consensus vs our assumptions, 3. News & "
    "events, 4. Valuation vs targets (bear/base/bull, rec, price since the thesis), 5. Risks to the thesis. End with a "
    "verdict: On track / At risk / Off track, with reasons. Cite the source and date of every figure; missing data is "
    "not zero; the pack's checks are deterministic facts.")
_REVIEW_STEP_PT = (
    "Revise a tese de investimento da minha casa sobre $TICKER, do campo UD_BUYSIDE_EQ_THESIS, e avalie se ela "
    "continua no caminho com base em eventos de mercado, notícias e sentimento dos analistas. Compare as premissas da "
    "minha tese com o consenso atual, o desempenho recente de resultados e as principais notícias dos últimos $MONTHS "
    "meses. Leia primeiro /api/rms/pack/$TICKER?months=$MONTHS e só depois consenso (/api/analyst/$TICKER), "
    "resultados (/api/em/$TICKER) e notícias (/api/news?ticker=$TICKER) para o que faltar. Título: '$TICKER "
    "Investment Thesis Review — <data>'. Reescreva a tese (autor, data) e siga com seções numeradas: 1. Desempenho de "
    "resultados (tabela trimestral com show_table: Trimestre | Receita | LPA | margens), 2. Consenso vs nossas "
    "premissas, 3. Notícias e eventos, 4. Valuation vs alvos (pessimista/base/otimista, recomendação, preço desde a "
    "tese), 5. Riscos para a tese. Termine com o veredito: No caminho / Em risco / Fora do caminho, com os motivos. "
    "Cite fonte e data de cada número; dado ausente não é zero; os checks do pack são fatos determinísticos.")

WORKFLOWS: dict[str, dict[str, dict]] = {
    "builtin-rms-thesis-review": {
        "pt": {"title": "Revisar tese (RMS)",
               "description": "Revisão da tese do campo UD_BUYSIDE_EQ_THESIS contra consenso, resultados e notícias, "
                              "com veredito. Precisa do acesso a dados pessoais no ASK.",
               "params": [{"name": "TICKER", "type": "ticker", "label": "Ativo", "default": "NVDA"},
                          {"name": "MONTHS", "type": "number", "label": "Meses", "default": "3"}],
               "steps": [{"prompt": _REVIEW_STEP_PT, "tools": _TOOLS}]},
        "en": {"title": "Review RMS thesis",
               "description": "Review of the UD_BUYSIDE_EQ_THESIS thesis against consensus, earnings and news, with a "
                              "verdict. Needs personal-data access in ASK.",
               "params": [{"name": "TICKER", "type": "ticker", "label": "Security", "default": "NVDA"},
                          {"name": "MONTHS", "type": "number", "label": "Months", "default": "3"}],
               "steps": [{"prompt": _REVIEW_STEP_EN, "tools": _TOOLS}]},
    },
    "builtin-rms-stage-compare": {
        "pt": {"title": "Comparar ideias do estágio",
               "description": "Compara as ideias de um estágio do RMS (retorno esperado, risco/retorno, convicção, "
                              "última nota).",
               "params": [{"name": "STAGE", "type": "text", "label": "Estágio", "default": "ACTIVE"}],
               "steps": [{"prompt": "Compare minhas ideias no estágio $STAGE usando /api/rms/pipeline?stages=$STAGE: "
                                    "tabela (show_table) com ativo, preço, recomendação, alvo base, retorno esperado, "
                                    "risco/retorno, convicção, dias no estágio e última nota. Ordene por risco/retorno, "
                                    "diga quais merecem atenção agora e por quê (cite data de cada número). Dado "
                                    "ausente não é zero.", "tools": _TOOLS}]},
        "en": {"title": "Compare ideas in a stage",
               "description": "Compares the ideas in one RMS stage (expected return, risk/reward, conviction, latest "
                              "note).",
               "params": [{"name": "STAGE", "type": "text", "label": "Stage", "default": "ACTIVE"}],
               "steps": [{"prompt": "Compare my ideas in the $STAGE stage using /api/rms/pipeline?stages=$STAGE: a "
                                    "table (show_table) with security, price, rec, base target, expected return, "
                                    "risk/reward, conviction, days in stage and latest note. Rank by risk/reward, say "
                                    "which deserve attention now and why (cite the date of every figure). Missing "
                                    "data is not zero.", "tools": _TOOLS}]},
    },
    "builtin-rms-what-changed": {
        "pt": {"title": "O que mudou na minha pesquisa",
               "description": "Mudanças nos campos UD_* e notas novas de um ativo nos últimos N dias.",
               "params": [{"name": "TICKER", "type": "ticker", "label": "Ativo", "default": "NVDA"},
                          {"name": "DAYS", "type": "number", "label": "Dias", "default": "30"}],
               "steps": [{"prompt": "O que mudou na minha pesquisa sobre $TICKER nos últimos $DAYS dias? Use "
                                    "/api/rms/fields/$TICKER/history (campos alterados: antes → depois, data e autor) "
                                    "e as notas novas (/api/rms/docs?ticker=$TICKER, depois /api/rms/docs/<id> das "
                                    "recentes). Resuma alvos, recomendação, estágio, tese e riscos; cite o id e a data "
                                    "de cada nota. Se nada mudou, diga.", "tools": _TOOLS}]},
        "en": {"title": "What changed in my research",
               "description": "Changes in the UD_* fields and new notes on a security over the last N days.",
               "params": [{"name": "TICKER", "type": "ticker", "label": "Security", "default": "NVDA"},
                          {"name": "DAYS", "type": "number", "label": "Days", "default": "30"}],
               "steps": [{"prompt": "What changed in my research on $TICKER over the last $DAYS days? Use "
                                    "/api/rms/fields/$TICKER/history (changed fields: before → after, date and "
                                    "author) and the new notes (/api/rms/docs?ticker=$TICKER, then "
                                    "/api/rms/docs/<id> for the recent ones). Summarise targets, recommendation, "
                                    "stage, thesis and risks; cite the id and date of each note. If nothing changed, "
                                    "say so.", "tools": _TOOLS}]},
    },
}

ROUTES_GET = [
    (r"^/api/rms/pack/([A-Za-z0-9.\-^=]+)$", h_pack),
    (r"^/api/rms/ask/prompts$", h_prompts),
]
