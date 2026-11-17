"""Demo data for checking HOME with realistic numbers: a ledger, the last two sessions' prices, alert and news rows.

TEST INSTANCES ONLY. It writes through the worker's own modules into whatever state dir the process was started with, so
it refuses unless that is a dev/test profile whose state AND data dirs are outside the real %LOCALAPPDATA%\\PersonalBB
(config.guard_profile already stops such a process at import; this checks again, in case it is called from elsewhere) and
unless the ledger is empty (it never mixes demo rows into someone's entries).

    from demo_ledger import seed            # unit tests: after `import _isolation`
    python scripts/seed_demo_ledger.py NAME  # a test instance's state dir: %LOCALAPPDATA%\\PersonalBB-Dev\\state\\test-NAME

The numbers are chosen so the expected figures are easy to check by hand (BRL, no foreign currency, so no PTAX call):
  PETR4 1000 @ 32.50 + 500 @ 36.80 (avg 33.9333), VALE3 600 @ 61.20, ITUB4 1000 @ 28.90 then 300 sold @ 33.10,
  WEGE3 400 @ 36.40, BBAS3 800 @ 25.10; dividends R$ 1,480.00 (PETR4) and JCP R$ 262.50 (ITUB4); one R$ 19.90 fee.
  Last two sessions' closes: PETR4 37.20 -> 38.05, VALE3 58.40 -> 57.10, ITUB4 33.80 -> 34.15, WEGE3 41.90 -> 42.60,
  BBAS3 27.30 -> 26.90. So: market value 153,800.00, cost 142,490.00, unrealized +11,310.00, realized +1,260.00,
  income 1,742.50, the last session +700.00 (PETR4 +1,275, VALE3 -780, ITUB4 +245, WEGE3 +280, BBAS3 -320).
"""

import json
from datetime import date, datetime, timedelta, timezone

EXPECTED = {"market_value": 153_800.0, "cost": 142_490.0, "unrealized": 11_310.0, "realized": 1_260.0, "income": 1_742.5,
            "day": 700.0, "open": 5, "tickers": ["PETR4", "VALE3", "ITUB4", "WEGE3", "BBAS3"]}

# ticker -> (prev close, last close)
CLOSES = {"PETR4": (37.20, 38.05), "VALE3": (58.40, 57.10), "ITUB4": (33.80, 34.15), "WEGE3": (41.90, 42.60),
          "BBAS3": (27.30, 26.90)}


def _guard() -> None:
    from personalbb_worker import config
    if config.PROFILE not in ("dev", "test"):
        raise SystemExit("demo ledger refused: PERSONALBB_PROFILE is not dev/test")
    for name, d in (("state", config.STATE_DIR), ("data", config.DATA_DIR)):
        if config.inside_real_root(d):
            raise SystemExit(f"demo ledger refused: the {name} dir {d} is inside the real PersonalBB folder")


def _sessions(today: date) -> tuple[str, str]:
    """(previous, last) weekdays up to and including today."""
    out, d = [], today
    while len(out) < 2:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d -= timedelta(days=1)
    return out[1], out[0]


def seed(today: date | None = None, now: datetime | None = None) -> dict:
    """Write the demo ledger, prices, watch list, alerts, a SALT rule with a trigger, news and news verdicts.
    Returns {"expected": EXPECTED, "wrote": {...}}. Refuses on a non-empty ledger."""
    _guard()
    from personalbb_worker import ai, aidocs, alerts, ledger, newsfeed, salt, store  # noqa: F401 — ai before aidocs (they import each other)
    today = today or date.today()
    now = now or datetime.now(timezone.utc)
    if (store.one("SELECT COUNT(*) AS n FROM ledger_txn") or {"n": 0})["n"]:
        raise SystemExit("demo ledger refused: the ledger already has entries")
    D = lambda n: (today - timedelta(days=n)).isoformat()  # noqa: E731
    iso = lambda h: (now - timedelta(hours=h)).isoformat(timespec="seconds")  # noqa: E731
    zulu = lambda h: iso(h).replace("+00:00", "Z")  # noqa: E731

    for e in (dict(kind="DEPOSIT", trade_date=D(420), amount=150_000),
              dict(kind="BUY", trade_date=D(300), ticker="PETR4", qty=1000, price=32.50),
              dict(kind="BUY", trade_date=D(120), ticker="PETR4", qty=500, price=36.80),
              dict(kind="BUY", trade_date=D(250), ticker="VALE3", qty=600, price=61.20),
              dict(kind="BUY", trade_date=D(280), ticker="ITUB4", qty=1000, price=28.90),
              dict(kind="SELL", trade_date=D(90), ticker="ITUB4", qty=300, price=33.10),
              dict(kind="BUY", trade_date=D(200), ticker="WEGE3", qty=400, price=36.40),
              dict(kind="BUY", trade_date=D(150), ticker="BBAS3", qty=800, price=25.10),
              dict(kind="DIVIDEND", trade_date=D(45), ticker="PETR4", amount=1480.00),
              dict(kind="JCP", trade_date=D(30), ticker="ITUB4", amount=262.50),
              dict(kind="FEE", trade_date=D(300), amount=19.90)):
        ledger.add(e)

    prev, last = _sessions(today)
    conn = store.db()
    stamp = now.isoformat(timespec="seconds")
    for tk, (p, l) in CLOSES.items():
        for d, c in ((prev, p), (last, l)):
            conn.execute("INSERT OR REPLACE INTO price_bar(ticker, date, open, high, low, close, volume, source, ingested_at) "
                         "VALUES (?,?,?,?,?,?,?,?,?)", (tk, d, c, c, c, c, 1_000_000, "demo-seed", stamp))
    conn.commit()

    # watch list (as the UI syncs it) and filings seen after / before the last visit
    aconn = alerts._db()
    for i, tk in enumerate(CLOSES):
        aconn.execute("INSERT OR REPLACE INTO alert_watch(ticker, market, entity, name, primed, added_at) VALUES (?,?,?,?,1,?)",
                      (tk, "CVM", f"demo-{i}", tk, stamp))
    items = [("demo:fr-1", "PETR4", "Petrobras", "Fato Relevante", "Plano estratégico 2026-2030", "high", iso(3), 0),
             ("demo:cm-1", "VALE3", "Vale", "Comunicado ao Mercado", "Produção e vendas do 3T26", "normal", iso(5), 0),
             ("demo:old-1", "ITUB4", "Itaú Unibanco", "Aviso aos Acionistas", "Pagamento de JCP", "normal", iso(96), 1),
             ("demo:bf-1", "BBAS3", "Banco do Brasil", "Comunicado ao Mercado", "Primeira varredura (backfill)", "normal", iso(2), 0)]
    for key, tk, co, cat, subj, imp, seen, read in items:
        aconn.execute(
            "INSERT OR REPLACE INTO alert_item(key, entity, ticker, company, source, category, type, subject, filed, filed_date, link, "
            "version, importance, first_seen_at, read, backfill, hidden) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0)",
            (key, f"demo-{list(CLOSES).index(tk)}", tk, co, "CVM", cat, None, subj, None, today.isoformat(), None, "1", imp, seen,
             read, 1 if key == "demo:bf-1" else 0))
    aconn.commit()

    # a SALT rule that fired an hour ago
    sconn = salt._db()
    cur = sconn.execute("INSERT INTO salt_rule(kind, ticker, value, dir, enabled, fired_day, created_at, updated_at) VALUES "
                        "('above','PETR4',38.0,NULL,1,?,?,?)", (today.isoformat(), stamp, stamp))
    sconn.execute("INSERT INTO salt_trigger(rule_id, day, at, ticker, kind, message, value, detail, link, acked) VALUES (?,?,?,?,?,?,?,?,?,0)",
                  (cur.lastrowid, today.isoformat(), iso(1), "PETR4", "above", "PETR4 cruzou acima de 38,00 (38,05)", 38.05,
                   json.dumps({"level": 38.0}), None))
    sconn.commit()

    # news: a Copom statement (an alert story), a story carried by two outlets, plain items; verdicts for the first three
    nconn = newsfeed._db()
    news = [("demo:n1", "bcb_copom", "Comunicado do Copom", "Copom mantém a Selic e indica cautela com o cenário fiscal", '["juros"]', "[]", "c1", zulu(2)),
            ("demo:n2", "infomoney", "Mercados", "Petrobras sobe com petróleo e plano de investimentos", '["empresas"]', '["PETR4"]', "c2", zulu(3)),
            ("demo:n3", "valor", "Empresas", "Petrobras detalha plano de investimentos até 2030", '["empresas"]', '["PETR4"]', "c2", zulu(2.5)),
            ("demo:n4", "exame", "Mercados", "Ibovespa fecha em alta e dólar recua com fluxo estrangeiro", '["mercados","cambio"]', "[]", "c4", zulu(6)),
            ("demo:n5", "g1_economia", "Economia", "Preço do café sobe no varejo em outubro", '["inflacao"]', "[]", "c5", zulu(9))]
    for key, src, cat, title, topics, tks, cluster, when in news:
        nconn.execute("INSERT OR REPLACE INTO news_item(key, source, category, title, url, summary, published_at, collected_at, topics, "
                      "tickers, cluster_key, off_topic) VALUES (?,?,?,?,?,?,?,?,?,?,?,NULL)",
                      (key, src, cat, title, f"https://example.invalid/{key}", None, when, when, topics, tks, cluster))
    nconn.commit()
    rconn = aidocs._rank_db()
    for key, score, why in (("demo:n1", 5, "decisão de juros"), ("demo:n2", 4, "grande empresa"), ("demo:n4", 3, "contexto de mercado")):
        rconn.execute("INSERT OR REPLACE INTO news_ai (id, lang, version, score, tr, why, at, src) VALUES (?,?,?,?,?,?,?,?)",
                      (key, "pt", aidocs.RANK_VERSION, score, "", why, stamp, "pt"))
    rconn.commit()
    return {"expected": EXPECTED, "wrote": {"ledger": 11, "price_bars": len(CLOSES) * 2, "watch": len(CLOSES), "alert_items": len(items),
                                            "salt_triggers": 1, "news": len(news), "news_verdicts": 3}}
