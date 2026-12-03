"""datawire (Data Wire): the templates (pt/en, currencies), the implied move, the track record (no look-ahead, n/a under
60 sessions, 'the same as' threshold), the grade map against format.ts RECO, the headline corpus, upsert / dedupe (a Yahoo
revision in place, a headline never overwrites Yahoo, scope), the desk selection, the FIRS merge with the 8-K alias, the
REDACT helper, the Yahoo tag test of newspages, and the DEMO3 fixtures."""

from _isolation import TMP as _TMP  # noqa: F401  (must precede package import)

import json  # noqa: E402
import re  # noqa: E402
import unittest  # noqa: E402
from datetime import date, datetime, timedelta, timezone  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest import mock  # noqa: E402

from personalbb_worker import ai_exposure, config, datawire as dw, newspages, store  # noqa: E402

TODAY = date(2026, 12, 3)


def _ds(r, lang="en"):
    return json.loads(r[f"ds_{lang}"])


def _closes(path, start=date(2025, 6, 2)):
    """Business-day closes following `path` (a list of daily returns)."""
    out, px, d = [], 100.0, start
    for ret in path:
        while d.weekday() >= 5:
            d += timedelta(days=1)
        px *= 1 + ret
        out.append({"date": d.isoformat(), "close": px})
        d += timedelta(days=1)
    return out


class Formatting(unittest.TestCase):
    def test_money_and_currencies(self):
        self.assertEqual(dw.money(60, "USD", "en"), "$60")
        self.assertEqual(dw.money(148.5, "USD", "en"), "$148.50")
        self.assertEqual(dw.money(148.5, "USD", "pt"), "US$ 148,50")
        self.assertEqual(dw.money(0.23, "BRL", "pt"), "R$ 0,23")
        self.assertEqual(dw.money(0.23, "BRL", "en"), "R$0.23")
        self.assertEqual(dw.money(2, "CAD", "en"), "C$2")
        self.assertEqual(dw.money(1234.5, "BRL", "pt"), "R$ 1.234,50")
        self.assertEqual(dw.money(None, "USD", "pt"), "n/d")
        self.assertEqual(dw.big(1.2e9, "USD", "en"), "$1.2 billion")
        self.assertEqual(dw.big(3.12e8, "BRL", "pt"), "R$ 312,0 mi")

    def test_minor_unit_currencies_show_the_major_unit(self):
        # Yahoo quotes London in pence (GBp), Johannesburg in cents (ZAc), Tel Aviv in agorot (ILA)
        self.assertEqual(dw.money(2450, "GBp", "en"), "£24.50")
        self.assertEqual(dw.money(2400, "GBX", "pt"), "£ 24")
        self.assertEqual(dw.money(2450, "GBP", "en"), "£2,450")
        self.assertEqual(dw.money(12345, "ZAc", "en"), "123.45 ZAR")
        self.assertEqual(dw.big(5e9, "GBp", "en"), "£50.0 million")
        self.assertEqual(dw.big(5e7, "GBp", "en"), "£500,000")

    def test_pct_and_days(self):
        self.assertEqual(dw.pct(0.312, "en"), "31%")
        self.assertEqual(dw.pct(0.061, "pt"), "6,1%")
        self.assertEqual(dw.pct(0.12, "en", True), "+12%")
        self.assertEqual(dw.pct(-0.35, "en", True), "-35%")
        self.assertEqual(dw.day_text("2026-07-14", "en"), "Jul 14")
        self.assertEqual(dw.day_text("2026-07-14", "pt"), "14 jul")

    def test_names(self):
        self.assertEqual(dw.short_name("Citigroup Inc."), "Citigroup")
        self.assertEqual(dw.short_name("Fastenal Co."), "Fastenal")
        self.assertEqual(dw.short_name("Demonstração S.A. (fictícia)"), "Demonstração")
        self.assertEqual(dw.ticker_label("C.US"), "C US")
        self.assertEqual(dw.ticker_label("PETR4"), "PETR4 BZ")
        self.assertEqual(dw.parse_amount("45,50", "pt"), 45.5)
        self.assertEqual(dw.parse_amount("1.234,56", "pt"), 1234.56)
        self.assertEqual(dw.parse_amount("148.50", "en"), 148.5)
        self.assertEqual(dw.parse_amount("1,234.5", "en"), 1234.5)

    def test_registry_names_read_like_names(self):
        # brapi/B3 registry names: all caps, S/A in the middle, double-encoded UTF-8
        self.assertEqual(dw.pretty_name("CIA SIDERURGICA NACIONAL"), "Cia Siderurgica Nacional")
        self.assertEqual(dw.pretty_name("CVC BRASIL OPERADORA E AGÊNCIA DE VIAGENS S.A."), "CVC Brasil Operadora e Agência de Viagens S.A.")
        self.assertEqual(dw.pretty_name("WIZ CO PARTICIPAÃ‡Ã•ES"), "WIZ CO Participações")
        self.assertEqual(dw.pretty_name("Macy's, Inc."), "Macy's, Inc.")
        self.assertEqual(dw.short_name("VIBRA ENERGIA S/A"), "Vibra Energia")
        self.assertEqual(dw.short_name("PETROLEO BRASILEIRO S.A. PETROBRAS"), "Petroleo Brasileiro")
        self.assertEqual(dw.short_name("LOJAS QUERO-QUERO S/A"), "Lojas Quero-Quero")
        self.assertEqual(dw.short_name("CVC BRASIL OPERADORA E AGÊNCIA DE VIAGENS S.A."), "CVC Brasil Operadora")
        self.assertEqual(dw.short_name("AZEVEDO E TRAVASSOS"), "Azevedo e Travassos")
        self.assertEqual(dw.short_name("BCO BRADESCO S.A."), "Banco Bradesco")
        self.assertEqual(dw.short_name("JPMorgan Chase & Co."), "JPMorgan Chase")
        self.assertEqual(dw.short_name("Procter & Gamble Company"), "Procter & Gamble")

    def test_portuguese_grades_read_in_english(self):
        self.assertEqual(dw.grade_text("Compra", "en"), "Buy")
        self.assertEqual(dw.grade_text("Neutro", "en"), "Neutral")
        self.assertEqual(dw.grade_text("Overweight", "en"), "Overweight")
        self.assertEqual(dw.grade_text("Market Perform", "en"), "Market Perform")
        self.assertEqual(dw.grade_text("Buy", "pt"), "compra")


class Grades(unittest.TestCase):
    def test_rank_map_matches_format_ts(self):
        src = (Path(__file__).resolve().parents[2] / "apps" / "desktop" / "src" / "format.ts").read_text(encoding="utf-8")
        block = src[src.index("const RECO"):src.index("const RECO_CLS")]
        pairs = re.findall(r'\["([a-z_ ]+)",\s*(\d)', block)
        self.assertGreater(len(pairs), 8)
        for keys, rank in pairs:
            for k in keys.split():
                self.assertEqual(dw.rank_of(k), int(rank), k)
        self.assertEqual(dw.rank_of("In-Line"), 3)
        self.assertEqual(dw.rank_of("Market Perform"), 3)
        self.assertIsNone(dw.rank_of("Speculative"))
        self.assertEqual(dw.grade_text("Overweight", "pt"), "overweight")
        self.assertEqual(dw.grade_text("Buy", "pt"), "compra")
        self.assertEqual(dw.grade_text("In-Line", "en"), "In-Line")

    def test_action_kinds(self):
        self.assertEqual(dw.action_kind({"action": "main", "target": 148.5, "prior_target": 147, "target_action": "Raises"}), "pt_up")
        self.assertEqual(dw.action_kind({"action": "main", "target": 135, "prior_target": 150, "target_action": "Lowers"}), "pt_down")
        self.assertEqual(dw.action_kind({"action": "reit", "target": 150, "prior_target": 150, "target_action": "Maintains"}), "reit")
        self.assertEqual(dw.action_kind({"action": "up"}), "up")
        self.assertEqual(dw.action_kind({"action": "init", "target": 150, "target_action": "Announces"}), "init")


class AnalystTemplates(unittest.TestCase):
    def story(self, a, **kw):
        base = {"date": "2026-12-02", "firm": "Argus", "from": "Buy", "to": "Buy", "action": "main", "target": None, "prior_target": None, "target_action": None}
        return dw.analyst_story("C.US", "Citigroup Inc.", "USD", {**base, **a}, today=TODAY, **kw)

    def test_titles_pt_en(self):
        cut = self.story({"target": 60, "prior_target": 67, "target_action": "Lowers"}, price=45.8)
        self.assertEqual(cut["title_en"], "Citigroup PT Cut to $60 from $67 at Argus")
        self.assertEqual(cut["title_pt"], "Argus corta preço-alvo de Citigroup para US$ 60, de US$ 67")
        ds = _ds(cut)
        self.assertEqual(ds["lead"], "Argus cut the target on Citigroup Inc. to $60 from $67. Maintains Buy rating.")
        self.assertEqual(ds["bullets"][0], "New PT implies a 31% increase from last price ($45.80).")
        self.assertIn("Mantém recomendação de compra.", _ds(cut, "pt")["lead"])
        self.assertIn("implica alta de 31% sobre o último preço", _ds(cut, "pt")["bullets"][0])
        up = self.story({"target": 148.5, "prior_target": 147, "target_action": "Raises", "firm": "JP Morgan", "to": "Overweight", "from": "Overweight"})
        self.assertEqual(up["title_en"], "Citigroup PT Raised to $148.50 from $147 at JP Morgan")
        self.assertEqual(up["title_pt"], "JP Morgan eleva preço-alvo de Citigroup para US$ 148,50, de US$ 147")
        upg = self.story({"action": "up", "from": "Neutral", "to": "Buy", "target": 164, "firm": "HSBC"})
        self.assertEqual(upg["title_en"], "Citigroup Upgraded to Buy at HSBC; PT $164")
        self.assertEqual(upg["title_pt"], "HSBC eleva recomendação de Citigroup para compra; preço-alvo US$ 164")
        self.assertTrue(upg["alert"])
        dn = self.story({"action": "down", "from": "Buy", "to": "Neutral", "firm": "PI Financial"})
        self.assertEqual(dn["title_en"], "Citigroup Downgraded to Neutral at PI Financial")
        self.assertEqual(dn["title_pt"], "PI Financial rebaixa recomendação de Citigroup para neutro")
        self.assertIn("from Buy", _ds(dn)["lead"])
        dpt = self.story({"action": "down", "from": "Buy", "to": "Hold", "firm": "Melius", "target": 185, "prior_target": 315})
        self.assertTrue(_ds(dpt)["lead"].endswith("to Hold from Buy. PT cut to $185 from $315."))
        self.assertTrue(_ds(dpt, "pt")["lead"].endswith("Preço-alvo reduzido para US$ 185, de US$ 315."))
        ini = self.story({"action": "init", "from": None, "to": "Outperform", "target": 150, "firm": "RBC"})
        self.assertEqual(ini["title_en"], "RBC Starts Citigroup at Outperform; PT $150")
        self.assertEqual(ini["title_pt"], "RBC inicia cobertura de Citigroup com recomendação de outperform; preço-alvo US$ 150")
        rei = self.story({"action": "reit", "to": "Outperform", "target": 150, "prior_target": 150, "target_action": "Maintains", "firm": "RBC"})
        self.assertEqual(rei["title_en"], "Citigroup Outperform Rating Reiterated at RBC; PT $150")
        self.assertIn("(unchanged)", _ds(rei)["lead"])
        self.assertFalse(rei["alert"])

    def test_implied_decrease_and_alert_on_big_target_change(self):
        r = self.story({"target": 40, "prior_target": 60, "target_action": "Lowers"}, price=50)
        self.assertEqual(_ds(r)["bullets"][0], "New PT implies a 20% decrease from last price ($50).")
        self.assertIn("queda de 20%", _ds(r, "pt")["bullets"][0])
        self.assertTrue(r["alert"])
        f = json.loads(r["facts"])
        self.assertEqual((f["px_ref"], round(f["implied"], 2)), (50, -0.2))

    def test_key_table_links_and_bullets(self):
        hist = [{"date": "2026-12-02", "firm": "Argus", "to": "Buy", "action": "main", "target": 60, "prior_target": 67, "target_action": "Lowers"},
                {"date": "2026-10-14", "firm": "RBC", "to": "Outperform", "action": "main", "target": 135, "prior_target": 150, "target_action": "Lowers"}]
        eps = {"end": "2026-09-30", "reported": "2026-10-28", "actual": 1.86, "estimate": 1.75}
        r = self.story({"target": 60, "prior_target": 67, "target_action": "Lowers"}, price=45.8, history=hist, last_eps=eps,
                       rec={"buy": 19, "hold": 5, "sell": 0}, target={"mean": 150.11, "upside": 0.26})
        self.assertEqual(r["key"], "anr:C.US:2026-12-02:argus")
        ds = _ds(r)
        self.assertIn("Citigroup reported earnings that topped estimates for the quarter on Oct 28.", ds["bullets"])
        self.assertIn("24 analysts: 19 buy, 5 hold, 0 sell; mean PT $150.11 (+26% vs. last price).", ds["bullets"])
        self.assertEqual(ds["table"]["cols"], ["Date", "Firm", "Action", "Rating", "PT", "Prior PT"])
        self.assertEqual(ds["table"]["rows"][0], ["Dec 2", "Argus", "Cuts PT", "Buy", "$60", "$67"])
        self.assertEqual(ds["table"]["caption"], "Recent rating actions on C US:")
        self.assertEqual(ds["links"][0], {"label": "View Argus rating history", "cmd": "C.US ANR", "head": True})
        self.assertEqual(_ds(r, "pt")["table"]["cols"][3], "Recomendação")
        self.assertIn("lucro por ação acima das estimativas", " ".join(b for b in _ds(r, "pt")["bullets"] if isinstance(b, str)))
        # an earnings report older than 45 days says nothing
        old = self.story({"target": 60}, last_eps={**eps, "reported": "2026-08-01"})
        self.assertFalse(any("reported earnings" in str(b) for b in _ds(old)["bullets"]))


class TrackRecord(unittest.TestCase):
    def test_buy_hold_sell_and_no_look_ahead(self):
        closes = _closes([0.0] + [0.01] * 80 + [-0.01] * 80)
        d = [c["date"] for c in closes]
        acts = [{"date": d[0], "to": "Buy"}, {"date": d[80], "to": "Hold"}, {"date": d[120], "to": "Sell"}]
        tr = dw.track_record(acts, closes, date.fromisoformat(d[-1]), days=365)
        # long on 80 up days, flat for 40 down days, short for 40 down days
        self.assertAlmostEqual(tr["firm"], 1.01 ** 80 * 1.01 ** 40 - 1, places=9)
        self.assertAlmostEqual(tr["stock"], closes[-1]["close"] / closes[0]["close"] - 1, places=9)
        self.assertEqual(tr["sessions"], len(closes) - 1)
        # an action dated on day k earns nothing of day k's own return: entry at that day's close
        late = dw.track_record([{"date": d[1], "to": "Buy"}], _closes([0.0, 0.5] + [0.0] * 70), date.fromisoformat(d[-1]))
        self.assertAlmostEqual(late["firm"], 0.0, places=9)

    def test_na_under_60_sessions_and_wording(self):
        closes = _closes([0.0] + [0.001] * 40)
        tr = dw.track_record([{"date": closes[0]["date"], "to": "Buy"}], closes, TODAY)
        self.assertEqual(tr, {"na": "sessions", "sessions": 0} if tr["sessions"] == 0 else {"na": "sessions", "sessions": tr["sessions"]})
        b = dw._track_bullet("Argus", "Citigroup", {"na": "sessions", "sessions": 40}, TODAY, "en")
        self.assertIn("n/a", b["text"])
        self.assertIn("Method", b["tip"])
        same = dw._track_bullet("Argus", "Citigroup", {"firm": 0.105, "stock": 0.10, "sessions": 250, "start": "2025-11-20"}, TODAY, "en")
        self.assertEqual(same["text"], "Following Argus's rating calls on Citigroup returned +10% over the past year, about the same as the stock (+10%).")
        diff = dw._track_bullet("Argus", "Citigroup", {"firm": -0.35, "stock": 0.12, "sessions": 250, "start": "2025-11-20"}, TODAY, "pt")
        self.assertEqual(diff["text"], "Seguir as recomendações de Argus para Citigroup rendeu -35% no último ano, contra +12% da ação.")


class Headlines(unittest.TestCase):
    POS = [
        ("XP eleva preço-alvo da Vale para R$ 85,00", ("XP", "pt_up", 85.0, None)),
        ("BTG Pactual corta preço-alvo do Itaú para R$ 40, ante R$ 45", ("BTG Pactual", "pt_down", 40.0, 45.0)),
        ("Safra reduz preço-alvo de Magazine Luiza de R$ 20 para R$ 15", ("Safra", "pt_down", 15.0, 20.0)),
        ("Goldman Sachs eleva recomendação da Petrobras para compra", ("Goldman Sachs", "up", None, None)),
        ("Itaú BBA rebaixa recomendação de Ambev para neutro", ("Itaú BBA", "down", None, None)),
        ("UBS BB inicia cobertura da Embraer com recomendação de compra", ("UBS BB", "init", None, None)),
        ("Morgan Stanley raises Apple price target to $250 from $230", ("Morgan Stanley", "pt_up", 250.0, 230.0)),
        ("Barclays cuts Tesla's price target to $200", ("Barclays", "pt_down", 200.0, None)),
        ("Nvidia PT raised to $1,200 from $1,000 at Jefferies", ("Jefferies", "pt_up", 1200.0, 1000.0)),
        ("Boeing upgraded to buy at Bank of America", ("Bank of America", "up", None, None)),
        ("Citigroup downgraded to neutral by Argus", ("Argus", "down", None, None)),
        ("Wells Fargo upgrades Ford to overweight", ("Wells Fargo", "up", None, None)),
        ("Jefferies initiates coverage of Oracle at hold", ("Jefferies", "init", None, None)),
    ]
    NEG = ["XP eleva projeção de PIB para 2,5%", "Petrobras eleva preço da gasolina em 5%", "Intel cuts jobs as sales slump",
           "Fed raises rates by 25 basis points", "BTG eleva preço-alvo do Ibovespa para 160 mil pontos", "Copom eleva Selic para 15%",
           "Apple raises prices of iPhones in India", "Vale corta produção de minério", "Goldman Sachs eleva estimativa de lucro do Itaú",
           "Amazon target: Wall Street sees more upside"]

    def test_corpus(self):
        for title, (firm, kind, to, prior) in self.POS:
            h = dw.parse_headline(title)
            self.assertIsNotNone(h, title)
            self.assertEqual((h["firm"], h["kind"], h["target"], h["prior_target"]), (firm, kind, to, prior), title)
        for title in self.NEG:
            self.assertIsNone(dw.parse_headline(title), title)

    def test_headline_story_needs_one_ticker_and_names_the_outlet(self):
        stories = [{"source": "infomoney", "title": "XP eleva preço-alvo da Vale para R$ 85,00", "tickers": ["VALE3"], "publisher": "InfoMoney",
                    "url": "https://example.com/a", "published_at": "2026-12-03T10:00:00Z"},
                   {"source": "infomoney", "title": "XP eleva preço-alvo da Vale para R$ 85,00", "tickers": ["VALE3", "PETR4"], "publisher": "X",
                    "url": "https://example.com/b", "published_at": "2026-12-03T10:00:00Z"}]
        with mock.patch.object(newspages, "stories", return_value=stories), mock.patch.object(dw, "_last_close", return_value={"date": "2026-12-02", "close": 68.0}):
            self.assertEqual(dw.gen_headlines(), 1)
        r = store.one("SELECT * FROM datawire_story WHERE key LIKE 'anr:VALE3:%'")
        self.assertEqual(r["origin"], "headline")
        self.assertEqual(r["source"], "InfoMoney")
        self.assertIn("manchete de InfoMoney", _ds(r, "pt")["lead"])
        self.assertEqual(_ds(r, "pt")["links"][0]["url"], "https://example.com/a")
        store.db().execute("DELETE FROM datawire_story")
        store.db().commit()

    def test_headline_currency_comes_from_the_headline(self):
        self.assertEqual(dw.parse_headline("XP eleva preço-alvo da Vale para R$ 85,00")["cur"], "BRL")
        self.assertEqual(dw.parse_headline("Morgan Stanley raises Apple price target to $250 from $230")["cur"], "USD")
        self.assertIsNone(dw.parse_headline("Wells Fargo upgrades Ford to overweight")["cur"])
        # a $ (ADR) target on a story tagged with the B3 ticker: US$, never compared with the R$ close
        stories = [{"source": "yahoo_rss", "title": "JPMorgan raises Petrobras price target to $20 from $18", "tickers": [tk], "publisher": "Yahoo",
                    "url": f"https://example.com/{tk}", "published_at": "2026-12-03T10:00:00Z"} for tk in ("PETR4", "PETR3.SA")]
        with mock.patch.object(newspages, "stories", return_value=stories), mock.patch.object(dw, "_last_close", return_value={"date": "2026-12-02", "close": 37.0}):
            self.assertEqual(dw.gen_headlines(), 2)
        for r in store.rows("SELECT * FROM datawire_story WHERE key LIKE 'anr:PETR%'"):
            self.assertEqual(r["title_en"], "Petrobras PT Raised to $20 from $18 at JPMorgan")
            self.assertIn("US$ 20", r["title_pt"])
            self.assertFalse(any("implies" in str(b) for b in _ds(r)["bullets"]))
            self.assertIsNone(json.loads(r["facts"])["px_ref"])
        store.db().execute("DELETE FROM datawire_story")
        store.db().commit()


class Storage(unittest.TestCase):
    def setUp(self):
        dw._db().execute("DELETE FROM datawire_story")
        dw._db().commit()

    def a(self, **kw):
        base = {"date": "2026-12-02", "firm": "Argus", "from": "Buy", "to": "Buy", "action": "main", "target": 60, "prior_target": 67, "target_action": "Lowers"}
        return {**base, **kw}

    def test_revision_updates_in_place_and_headline_never_overwrites_yahoo(self):
        first = dw.analyst_story("C.US", "Citigroup Inc.", "USD", self.a(), today=TODAY)
        self.assertEqual(dw.upsert([first], now="2026-12-02T12:00:00Z"), 1)
        self.assertEqual(dw.upsert([first], now="2026-12-02T12:10:00Z"), 0)  # unchanged: no write
        rev = dw.analyst_story("C.US", "Citigroup Inc.", "USD", self.a(target=61), today=TODAY)
        self.assertEqual(dw.upsert([rev], now="2026-12-02T13:00:00Z"), 1)
        rows = store.rows("SELECT * FROM datawire_story")
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["first_seen"], rows[0]["updated_at"]), ("2026-12-02T12:00:00Z", "2026-12-02T13:00:00Z"))
        self.assertIn("$61", rows[0]["title_en"])
        head = dw.analyst_story("C.US", "Citigroup", "USD", self.a(target=99), today=TODAY, origin="headline", outlet="X", url="https://x")
        self.assertEqual(head["key"], first["key"])
        self.assertEqual(dw.upsert([head]), 0)
        self.assertIn("$61", store.one("SELECT title_en FROM datawire_story")["title_en"])

    def test_firm_names_of_two_sources_share_a_key(self):
        for a, b in (("Goldman Sachs", "Goldman"), ("BofA Securities", "Bank of America"), ("Morgan Stanley", "MS"), ("JP Morgan", "J.P. Morgan"),
                     ("Itaú BBA", "Itaú"), ("BTG Pactual", "BTG"), ("Evercore ISI", "Evercore"), ("RBC Capital", "RBC"), ("Citigroup", "Citi")):
            self.assertEqual(dw.firm_key(a), dw.firm_key(b), (a, b))
        self.assertNotEqual(dw.firm_key("Morgan Stanley"), dw.firm_key("JPMorgan"))
        self.assertNotEqual(dw.firm_key("Credit Suisse"), dw.firm_key("Credit Agricole"))
        self.assertEqual(dw.firm_key("Argus"), "argus")

    def test_a_headline_one_day_off_the_yahoo_action_is_the_same_story(self):
        y = dw.analyst_story("C.US", "Citigroup Inc.", "USD", self.a(firm="BofA Securities"), today=TODAY)
        h = dw.analyst_story("C.US", "Citigroup", "USD", self.a(firm="Bank of America", date="2026-12-03"), today=TODAY, origin="headline", outlet="X")
        self.assertEqual(dw.upsert([y]), 1)
        self.assertEqual(dw.upsert([h]), 0)
        self.assertEqual(len(store.rows("SELECT key FROM datawire_story")), 1)
        # the other way round: the Yahoo version, arriving later, replaces the headline one
        dw._db().execute("DELETE FROM datawire_story")
        dw._db().commit()
        dw.upsert([h])
        dw.upsert([y])
        self.assertEqual([r["origin"] for r in store.rows("SELECT origin FROM datawire_story")], ["yahoo"])

    def test_scope_personal_becomes_public_never_the_reverse(self):
        r = dw.analyst_story("ZZZ.US", "Zed Corp", "USD", self.a(), today=TODAY, scope="personal")
        dw.upsert([r])
        dw.upsert([{**r, "scope": "public"}])
        self.assertEqual(store.one("SELECT scope FROM datawire_story")["scope"], "public")
        dw.upsert([{**r, "scope": "personal", "digest": "changed"}])
        self.assertEqual(store.one("SELECT scope FROM datawire_story")["scope"], "public")

    def test_items_hide_personal_rows_in_a_model_call(self):
        now = datetime.now(timezone.utc)
        today = now.date().isoformat()
        pub = dw.analyst_story("C.US", "Citigroup Inc.", "USD", self.a(date=today), today=now.date())
        per = dw.analyst_story("ZZZ.US", "Zed Corp", "USD", self.a(date=today), today=now.date(), scope="personal")
        dw.upsert([pub, per])
        self.assertEqual(len(dw.items(hours=24)), 2)
        with ai_exposure.model_call(False):
            got = dw.items(hours=24)
        self.assertEqual([s["tickers"] for s in got], [["C.US"]])
        out = dw.drop_personal({"items": [{"scope": "personal"}, {"scope": "public"}, {"key": "x"}]})
        self.assertEqual(out["items"], [{"scope": "public"}, {"key": "x"}])


class Desks(unittest.TestCase):
    def rows(self):
        now = "2026-12-03T12:00:00Z"
        us = dw.analyst_story("C.US", "Citigroup Inc.", "USD", {"date": "2026-12-03", "firm": "Argus", "to": "Buy", "action": "main",
                                                                 "target": 60, "prior_target": 61, "target_action": "Lowers"}, today=TODAY)
        br = dw.dividend_story("PETR4", "Petrobras", "BRL", [{"label": "JCP", "rate": 0.5, "approved": "2026-12-03", "ex_date": "2026-12-08"}], None)
        mac = dw.macro_story({"rid": "BR:PIM@2026-12-03", "indicator": "BR:PIM", "country": "BR", "title_pt": "Produção industrial", "title_en": "Industrial production",
                              "ref": "10/2026", "actual": 0.6, "actual_unit": "%", "prior": -0.8, "s": 0.1, "z": None,
                              "release_at": "2026-12-03T12:00:00Z", "consensus": {"source": "TradingView", "value": 0.5, "unit": "%"}})
        return [{**r, "first_seen": now, "updated_at": now} for r in (us, br, mac)]

    def test_desk_mapping_and_macro_flag(self):
        now = datetime(2026, 12, 3, 13, 0, tzinfo=timezone.utc)
        rows = self.rows()
        self.assertEqual([s["tickers"] for s in dw.select(rows, "na", now=now)], [["C.US"]])
        live = dw.select(rows, "live", now=now)
        self.assertEqual([s["dw_kind"] for s in live], ["macro"])
        self.assertTrue(live[0]["macro"])
        self.assertEqual(live[0]["regions"], ["BR"])
        self.assertEqual(dw.select(rows, "insight", now=now), [])
        self.assertEqual(len(dw.select(rows, "", now=now)), 3)
        self.assertEqual([s["dw_kind"] for s in dw.select(rows, "", ticker="PETR4", now=now)], ["dividends"])
        en = dw.select(rows, "", now=now, lang="en", kinds=["macro"])[0]
        self.assertEqual(en["title"], "Brazil Industrial production (10/2026): 0.6%; Est. 0.5%")
        self.assertEqual(en["publisher"], dw.PUBLISHER)
        self.assertEqual(en["group"], "data")
        self.assertIn("pt", en["ds"])
        self.assertTrue(en["summary"].startswith("Industrial production came in at 0.6% for 10/2026, above the consensus of 0.5%"))
        # a date-only event first seen the same day shows when it was seen; an old one shows its date
        self.assertEqual(dw.shown_at({"event_at": "2026-12-03", "has_time": 0, "first_seen": "2026-12-03T11:00:00Z"}), "2026-12-03T11:00:00Z")
        self.assertEqual(dw.shown_at({"event_at": "2026-11-20", "has_time": 0, "first_seen": "2026-12-03T11:00:00Z"}), "2026-11-20")
        self.assertEqual(dw.shown_at({"event_at": "2026-12-02", "has_time": 0, "first_seen": "2026-12-03T06:37:00Z"}), "2026-12-02")
        res = {"earnings": {"earningsChart": {"quarterly": [{"periodEndDate": {"raw": 1793404800}, "reportedDate": {"raw": 1796245260}},
                                                            {"periodEndDate": {"raw": 1785456000}, "reportedDate": {"raw": 1788134400}}]}}}
        self.assertEqual(dw.reported_at(res, "2026-10-31"), "2026-12-02T21:01:00Z")
        self.assertIsNone(dw.reported_at(res, "2026-07-31"))  # a bare date: no clock time
        self.assertIsNone(dw.reported_at({}, "2026-10-31"))

    def test_macro_without_a_comparable_consensus_claims_no_side(self):
        r = dw.macro_story({"rid": "US:X@2026-12-03", "indicator": "US:X", "country": "US", "title_en": "Jobless claims", "title_pt": "Pedidos de seguro-desemprego",
                            "actual": 220, "actual_unit": "K", "s": None, "z": None, "reason": "units", "release_at": "2026-12-03T13:30:00Z",
                            "consensus": {"source": "TV", "value": 0.22, "unit": "M"}})
        en, pt = _ds(r)["lead"], _ds(r, "pt")["lead"]
        self.assertNotIn("in line", en)
        self.assertNotIn("em linha", pt)
        self.assertIn("in a different unit", en)
        self.assertIn("em outra unidade", pt)

    def test_wire_merges_and_alias_drops_the_raw_8k(self):
        raw = {"key": "8k:0001-26-000001", "source": "sec_8k", "publisher": "SEC EDGAR", "code": "SEC", "group": "wire", "kind": "oficial",
               "title": "Citigroup: 8-K — Results", "url": "https://sec.example", "summary": "Item 2.02: Results.", "published_at": "2026-12-03T11:00:00Z",
               "latest": "2026-12-03T11:00:00Z", "topics": [], "cats": [], "tickers": ["C.US"], "others": [], "outlets": 1, "alert": True,
               "regions": ["NA"], "lang": "en", "macro": False, "doc": None, "authors": []}
        ern = dw.earnings_story("C.US", "Citigroup Inc.", "USD", {"end": "2026-09-30", "reported": "2026-12-03", "actual": 1.86, "estimate": 1.75, "label": "Q3 FY26"},
                                aliases=[raw["key"]])
        self.assertEqual(ern["title_en"], "Citigroup Q3 FY26 EPS $1.86 vs. Est. $1.75")
        self.assertEqual(ern["title_pt"], "Citigroup: LPA de US$ 1,86 no Q3 FY26; consenso US$ 1,75")
        story = dw.story({**ern, "first_seen": "2026-12-03T11:05:00Z", "updated_at": "2026-12-03T11:05:00Z"}, "en")
        with mock.patch.object(newspages, "stories", return_value=[]), mock.patch.object(newspages, "sec_8k", return_value=[raw]), \
                mock.patch.object(dw, "items", return_value=[story]):
            items, errors = newspages.wire("na", 72)
        self.assertEqual([s["key"] for s in items], [ern["key"]])
        with mock.patch.object(newspages, "stories", return_value=[]), mock.patch.object(newspages, "sec_8k", return_value=[raw]), \
                mock.patch.object(dw, "items", side_effect=RuntimeError("boom")):
            items, errors = newspages.wire("na", 72)
        self.assertEqual([s["key"] for s in items], [raw["key"]])  # a Data Wire failure never fails the wire
        self.assertEqual(errors[0]["source"], "Data Wire")


class OtherStories(unittest.TestCase):
    def test_moves_dividends_mna(self):
        m = dw.move_story({"ticker": "MGLU3", "name": "Magazine Luiza S.A.", "close": 9.1, "change_pct": -0.111, "traded": 3.12e8, "sector": "Retail Trade"},
                          "B3", "2026-12-03", since="2026-03-12", related=[{"title": "Varejista cai após balanço", "url": "https://n.example"}])
        self.assertEqual(m["title_en"], "Magazine Luiza Slumps 11%, Most Since Mar 12")
        self.assertEqual(m["title_pt"], "Magazine Luiza despenca 11%, maior queda desde 12 mar")
        self.assertIn("R$ 312,0 mi negociados", _ds(m, "pt")["lead"])
        self.assertTrue(m["alert"])
        self.assertIsNone(dw.move_story({"ticker": "X", "change_pct": 0.02}, "B3", "2026-12-03"))
        d = dw.dividend_story("EQTL3", "Equatorial Energia S.A.", "BRL", [{"label": "JCP", "rate": 0.23, "approved": "2026-11-30", "ex_date": "2026-12-03",
                                                                          "pay_date": "2026-12-30"}], {"date": "2026-12-02", "close": 37.7})
        self.assertEqual(d["title_pt"], "Equatorial Energia declara JCP de R$ 0,23 por ação; data-com 3 dez")
        self.assertEqual(d["title_en"], "Equatorial Energia Declares Interest on Equity of R$0.23/Share; Cum-Date Dec 3")
        self.assertIn("0,61%", _ds(d, "pt")["bullets"][0])
        self.assertEqual(d["key"], "div:EQTL3:2026-11-30:jcp")
        two = dw.dividend_story("X", "X", "BRL", [{"label": "JCP", "rate": 0.1, "approved": "2026-11-30", "ex_date": "2026-12-03"},
                                                  {"label": "JCP", "rate": 0.1, "approved": "2026-11-30", "ex_date": "2027-01-03"}], None)
        self.assertEqual(len(_ds(two)["table"]["rows"]), 2)
        deal = dw.mna_story({"id": "BR:123:x:2026-11-27", "market": "BR", "target": {"name": "Alvo S.A."}, "acquirer": {"name": "Compradora S.A."},
                             "type": "incorporacao", "status": "announced", "confidence": "high", "last": "2026-12-02",
                             "filings": [{"date": "2026-12-02", "form": "Fato Relevante", "title": "Incorporação", "link": "https://cvm.example"}]})
        self.assertEqual(deal["title_pt"], "Alvo: incorporação anunciada com Compradora")
        self.assertEqual(deal["key"], "mna:BR:123:x:2026-11-27:announced")

    def test_move_session_dates_and_tense(self):
        utc = timezone.utc
        # 03:40 BRT on a Thursday: the movers still show Wednesday's B3 session, closed at 18:00 BRT (21:00Z: New York is
        # on standard time, B3 closes an hour later)
        self.assertEqual(dw.market_session("B3", datetime(2026, 12, 3, 6, 40, tzinfo=utc)), ("2026-12-02", "2026-12-02T21:00:00Z"))
        self.assertEqual(dw.market_session("B3", datetime(2026, 12, 3, 20, 30, tzinfo=utc)), ("2026-12-03", None))  # 17:30 BRT: still trading
        self.assertEqual(dw.market_session("B3", datetime(2026, 7, 2, 21, 0, tzinfo=utc)), ("2026-07-02", "2026-07-02T20:00:00Z"))  # US DST: 17:00
        # exchange holidays stand like weekends: the last real session
        self.assertEqual(dw.market_session("B3", datetime(2026, 12, 25, 15, 0, tzinfo=utc)), ("2026-12-23", "2026-12-23T21:00:00Z"))
        self.assertEqual(dw.market_session("US", datetime(2026, 11, 26, 18, 0, tzinfo=utc)), ("2026-11-25", "2026-11-25T21:00:00Z"))
        self.assertEqual(dw.market_session("B3", datetime(2026, 11, 23, 12, 0, tzinfo=utc))[0], "2026-11-19")  # after Fri Nov 20
        self.assertEqual(dw.market_session("US", datetime(2026, 4, 3, 15, 0, tzinfo=utc))[0], "2026-04-02")  # Good Friday
        self.assertEqual(dw.market_session("US", datetime(2026, 10, 12, 15, 0, tzinfo=utc)), ("2026-10-12", None))  # Columbus Day: open
        self.assertEqual(dw.market_session("US", datetime(2026, 7, 2, 21, 0, tzinfo=utc)), ("2026-07-02", "2026-07-02T20:00:00Z"))  # EDT
        self.assertEqual(dw.market_session("B3", datetime(2026, 12, 31, 15, 0, tzinfo=utc))[0], "2026-12-30")  # last business day: no session
        self.assertEqual(dw.market_session("B3", datetime(2026, 12, 3, 15, 0, tzinfo=utc)), ("2026-12-03", None))
        self.assertEqual(dw.market_session("US", datetime(2026, 12, 3, 22, 0, tzinfo=utc)), ("2026-12-03", "2026-12-03T21:00:00Z"))
        # Monday before the open: Friday's session
        self.assertEqual(dw.market_session("US", datetime(2026, 12, 7, 12, 0, tzinfo=utc))[0], "2026-12-04")
        m = {"ticker": "MGLU3", "name": "MAGAZINE LUIZA S.A.", "close": 9.1, "change_pct": -0.111}
        live, done = dw.move_story(m, "B3", "2026-12-03"), dw.move_story(m, "B3", "2026-12-02", closed_at="2026-12-02T20:00:00Z")
        self.assertIsNone(live["event_at"])
        self.assertEqual(done["event_at"], "2026-12-02T20:00:00Z")
        self.assertIn("Magazine Luiza S.A. caía 11%", _ds(live, "pt")["lead"])
        self.assertIn("Magazine Luiza S.A. caiu 11%", _ds(done, "pt")["lead"])
        self.assertEqual(done["title_en"], "Magazine Luiza Slumps 11%")

    def test_moves_written_intraday_are_corrected_at_the_close(self):
        from personalbb_worker import movers
        dw._db().execute("DELETE FROM datawire_story")
        dw._db().commit()
        mv = lambda tk, c: {"ticker": tk, "name": tk, "close": 10.0, "change_pct": c, "traded": 1e8}  # noqa: E731
        big8 = [mv(f"BIG{i}3", 0.12) for i in range(8)]
        rounds = [
            {"as_of": "2026-12-03T15:00:00Z", "gainers": [mv("FADE3", 0.06), mv("KEEP3", 0.09)], "losers": [mv("GONE3", -0.07)]},
            {"as_of": "2026-12-03T22:00:00Z", "gainers": big8 + [mv("KEEP3", 0.055), mv("FADE3", 0.02)], "losers": []},
        ]
        for d in rounds:
            fake = lambda q, d=d: {**d, "currency": "BRL"} if q["market"] == "B3" else {"as_of": d["as_of"], "gainers": [], "losers": []}  # noqa: E731
            with mock.patch.object(movers, "h_movers", side_effect=fake), mock.patch.object(newspages, "stories", return_value=[]):
                dw.gen_moves()
            if d is rounds[0]:
                self.assertEqual(store.one("SELECT event_at FROM datawire_story WHERE key='mov:FADE3:2026-12-03'")["event_at"], None)
        got = {r["ticker"]: r for r in store.rows("SELECT * FROM datawire_story WHERE kind='moves'")}
        self.assertNotIn("FADE3", got)  # closed +2%: under MOVE_MIN
        self.assertNotIn("GONE3", got)  # left the ranking
        keep = got["KEEP3"]
        self.assertEqual(keep["event_at"], "2026-12-03T21:00:00Z")
        self.assertFalse(keep["alert"])
        self.assertEqual(json.loads(keep["facts"])["change_pct"], 0.055)
        self.assertIn("subiu", _ds(keep, "pt")["lead"])
        self.assertEqual(sum(1 for t in got if t.startswith("BIG")), 8)
        dw._db().execute("DELETE FROM datawire_story")
        dw._db().commit()

    def test_biggest_since_needs_history(self):
        closes = _closes([0.0] + [0.001] * 30 + [-0.09] + [0.001] * 40)
        self.assertEqual(dw.biggest_since(closes, -0.08, "2099-01-01"), closes[31]["date"])
        self.assertIsNone(dw.biggest_since(closes[:50], -0.08, "2099-01-01"))
        self.assertIsNone(dw.biggest_since(closes, -0.20, "2099-01-01"))


class YahooTags(unittest.TestCase):
    def test_mentions(self):
        self.assertTrue(newspages.mentions("Citigroup beats estimates", "C.US", "Citigroup Inc."))
        self.assertTrue(newspages.mentions("Banks rally; (C) leads", "C.US", None))
        self.assertFalse(newspages.mentions("Weir Group to buy rival; MongoDB slides", "C.US", "Citigroup Inc."))
        self.assertTrue(newspages.mentions("Apple unveils new iPhone", "AAPL.US", "Apple Inc."))
        self.assertTrue(newspages.mentions("AAPL slips after event", "AAPL.US", None))
        self.assertFalse(newspages.mentions("Bank stocks rise", "BAC.US", "Bank of America Corp"))

    def test_untagged_rows_stay_related(self):
        rows = [{"title": "Okta jumps on guidance", "url": "https://y/1", "summary": None, "at": "2026-12-03T10:00:00Z", "publisher": "Yahoo Finance"},
                {"title": "Citigroup names new CFO", "url": "https://y/2", "summary": None, "at": "2026-12-03T10:00:00Z", "publisher": "Yahoo Finance"}]
        with mock.patch.object(newspages, "yahoo_news", return_value=rows), mock.patch.object(newspages, "_company_name", return_value="Citigroup Inc."):
            got = newspages.yahoo_stories("C.US")
        self.assertEqual([s["tickers"] for s in got], [[], ["C.US"]])


class Fixtures(unittest.TestCase):
    def test_fixture_mode_answers_demo3_stories(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            got = dw.items(hours=72, lang="pt")
            self.assertEqual(dw.run_round(), {"skipped": "fixtures"})
            self.assertEqual(dw.p_run({})["started"], False)
        self.assertTrue(all(s["tickers"] in (["DEMO3"], []) for s in got))
        kinds = {s["dw_kind"] for s in got}
        self.assertEqual(kinds, {"analyst", "earnings", "dividends", "macro"})
        up = next(s for s in got if s["title"].startswith("Banco Demo eleva recomendação"))
        self.assertIn("compra", up["title"])
        self.assertTrue(up["ds"]["pt"]["table"]["rows"])
        self.assertTrue(any(isinstance(b, dict) and "tip" in b for b in up["ds"]["en"]["bullets"]))
        self.assertTrue(all("fictíci" in s["summary"] or s["dw_kind"] == "macro" or "Demonstração" in s["summary"] for s in got))

    def test_dev_and_test_profiles_run_the_sweep_only_on_demand(self):
        for prof, want in (("dev", True), ("test", True), ("", False)):
            with mock.patch.object(config, "PROFILE", prof):
                self.assertEqual(dw._test_profile(), want, prof)

    def test_on_demand_fill_runs_off_the_request_thread_once_per_ttl(self):
        import threading
        started, release = threading.Event(), threading.Event()

        def slow(t, **kw):
            started.set()
            release.wait(5)
            return []
        dw._state["on_demand"].pop("ZZTOP.US", None)
        with mock.patch.object(dw, "analyst_rows", side_effect=slow) as ar, mock.patch.object(dw, "universe", return_value=[]), \
                mock.patch.object(config, "MODE", "live"):
            dw.ensure_ticker("zztop.us")  # returns at once: the fetch waits in its thread
            self.assertTrue(started.wait(5))
            dw.ensure_ticker("ZZTOP.US")  # within the TTL: no second fetch
            release.set()
            self.assertEqual(ar.call_count, 1)
            self.assertEqual(ar.call_args.kwargs["scope"], "personal")
        dw._state["on_demand"].pop("ZZTOP.US", None)

    def test_status_and_route(self):
        d = dw.h_datawire({"kind": "macro,nope", "hours": "24"})
        self.assertIn("status", d)
        self.assertIsInstance(d["items"], list)


if __name__ == "__main__":
    unittest.main()
