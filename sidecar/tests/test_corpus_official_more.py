from _isolation import TMP as _TMP  # noqa: F401

# Financial corpus (C10 open half, second batch), values fetched on 2026-11-10: the cases of corpus/official.json that
# test_corpus_official.py does not cover. B3 sessions of 2010-2018 from the exchange's own quote files (COTAHIST) and
# archived calendars; corporate-action factors of ITUB, PETR and VALE and the restatement on real as-traded closes;
# CDI of 2015-2016 and 2020; PTAX at the year end for seven currencies; NYSE holidays of 2020-2025 and the VX expiries
# of expired contracts; the normal quantiles. Same method as the first module: the answers are stored with their
# provenance in corpus/fixtures, nothing is fetched here, the product's own parsers run on the stored answers, and the
# expected values are read from those answers by code that shares nothing with the product.

import math
import re
import unittest
import urllib.parse
from datetime import date, datetime, timedelta
from unittest import mock

import test_corpus_official as base
from corpus import check, check_all, fixture, load
from personalbb_worker import calendar_br, config, futures, fx, markethours, quantdata, risk, stats_api, store, totalreturn
from personalbb_worker.sources import bcb, bcb_olinda, brapi, cboe

CASES = load("official")
ANBIMA = base.ANBIMA
SESS = fixture("b3_sessoes_cotahist")
CAL_OLD = fixture("b3_calendario_2011_2018")["years"]
CAL_NEW = fixture("b3_calendario")["years"]
EVENTS = fixture("b3_eventos_itub_petr_vale")["tickers"]
MGLU = fixture("b3_eventos_mglu")
QUOTES = {(r["ticker"], r["date"]): r["record"] for r in fixture("b3_cotahist_fechamentos")["records"]}
SGS2 = fixture("bcb_sgs_cdi_2015_2020")["windows"]
B3_DI2 = fixture("b3_di_accumulated_2015_2020")
PTAX2 = fixture("bcb_ptax_2024_year_end")
NYSE = fixture("nyse_archive")["copies"]
VX = fixture("cboe_vx_history")["contracts"]
NIST = fixture("nist_normal")


def is_weekday(iso: str) -> bool:
    return date.fromisoformat(iso).weekday() < 5


# ------------------------------------------------------------------ B3 sessions 2010-2018 (COTAHIST, archived calendars)

def no_session(year: int) -> set[str]:
    """Weekdays of the year for which B3 published no quotes."""
    y = str(year)
    if y in SESS["annual"]["years"]:
        return set(SESS["annual"]["years"][y]["weekdays_without_session"])
    return set(SESS["daily"]["years"][y]["weekdays_without_file"])


def sessions(year: int) -> int:
    y = str(year)
    return SESS["annual"]["years"][y]["sessions"] if y in SESS["annual"]["years"] else SESS["daily"]["years"][y]["files"]


def national_holidays(year: int) -> set[str]:
    return {d for d in ANBIMA[year] if is_weekday(d)}


def last_business_day(year: int) -> str:
    return max(d.isoformat() for d in base.weekdays(year) if d.isoformat() not in ANBIMA[year])


class B3Sessions2010To2018Test(unittest.TestCase):
    def test_sessions_against_the_quote_files(self):
        c = CASES["OFF-B3-SESSIONS-2010-2018"]
        e = c["expected"]
        first, last = c["inputs"]["years"]
        compared = 0
        for y in range(first, last + 1):
            closed, days = no_session(y), [d.isoformat() for d in base.weekdays(y)]
            self.assertEqual(len(days) - len(closed), sessions(y), y)
            self.assertEqual(sessions(y), e["sessions_per_year"][str(y)], y)
            self.assertLessEqual(national_holidays(y), closed, y)                     # no session on a national holiday
            self.assertEqual(sorted(closed - national_holidays(y)), e["closed_national_business_days"][str(y)], y)
            for d in days:
                check(self, futures.is_trading_day(date.fromisoformat(d)), d not in closed, c, msg=d)
                compared += 1
        self.assertEqual(compared, e["weekdays_compared"])
        for d in e["shortened_sessions_2014_world_cup"]:                              # special hours, still a session
            self.assertNotIn(d, no_session(2014))
            check(self, futures.is_trading_day(date.fromisoformat(d)), True, c, msg=d)
        self.assertIn("037/2014", CAL_OLD["2014"]["notes"])

    def test_the_quote_files_agree_with_the_exchange_calendars(self):
        # 2011-2016: the exchange's own list of no-trading days is the COTAHIST result, weekday by weekday
        for y in range(2011, 2017):
            listed = {r["date"] for r in CAL_OLD[str(y)]["rows"] if is_weekday(r["date"])}
            self.assertEqual(listed, no_session(y), y)
            self.assertIn(str(y), CAL_OLD[str(y)]["heading"])
        # 2017-2018: every no-session day has an entry, and every entry that says "no trading" is a no-session day
        for y in (2017, 2018):
            rows = {r["date"]: r["says"] for r in CAL_OLD[str(y)]["rows"]}
            self.assertLessEqual(no_session(y), set(rows), y)
            self.assertLessEqual({d for d, s in rows.items() if s in ("no_trading", "local_holiday", "christmas_eve") and is_weekday(d)}, no_session(y), y)
            self.assertTrue(all(d not in no_session(y) for d, s in rows.items() if s == "late_open"), y)
        # the daily-file method on the years whose B3 calendar is stored: identical
        a, b = CASES["OFF-B3-SESSIONS-2010-2018"]["inputs"]["method_check_years"]
        for y in range(a, b + 1):
            official = {r["date"] for r in CAL_NEW[str(y)] if r["equities"] == "no_trading" and is_weekday(r["date"])}
            self.assertEqual(no_session(y), official, y)
        self.assertNotIn("2020-07-09", no_session(2020))
        self.assertNotIn("2020-11-20", no_session(2020))

    def test_sao_paulo_closures_2010_2018(self):
        # History: C10-B2, second part. Before futures.SP_CLOSURES listed these 20 days is_trading_day answered True.
        c = CASES["OFF-B3-SP-CLOSURES-2010-2018"]
        dates = c["inputs"]["dates"]
        official = []
        for y in range(2010, 2019):
            official += sorted(no_session(y) - national_holidays(y) - {f"{y}-12-24", last_business_day(y)})
        self.assertEqual(official, dates)                                             # the typed dates are the files' result
        words = ("São Paulo", "Revolução Constitucionalista", "Consciência Negra", "Copa do Mundo")
        for d in dates:
            if d[:4] != "2010":                                                        # 2010: no archived calendar
                row = next(r for r in CAL_OLD[d[:4]]["rows"] if r["date"] == d)
                self.assertTrue(any(w in row["event"] for w in words), row)
            self.assertNotIn(d, ANBIMA[int(d[:4])])                                    # a national business day
            self.assertTrue(calendar_br.is_business_day(date.fromisoformat(d)), d)
            check(self, futures.is_trading_day(date.fromisoformat(d)), c["expected"]["session"], c, msg=d)
        every = set(dates) | set(CASES["OFF-B3-SP-CLOSURES"]["inputs"]["dates"])
        self.assertEqual(len(every), c["expected"]["all_local_closures_2010_2021"])
        # the product's list for 2010-2021 is exactly the dates backed by a stored official row: nothing from memory
        # (the whole list, 1998-2021, is compared in test_corpus_official_old)
        check(self, {d.isoformat() for d in futures.SP_CLOSURES if d.year >= 2010}, every, c, msg="futures.SP_CLOSURES from 2010")


# ------------------------------------------------------------------ corporate actions (B3 events, B3 quote files)

SHARE_LABELS = ("DESDOBRAMENTO", "GRUPAMENTO", "BONIFICACAO")


def product_events(ticker: str) -> list[dict]:
    """stats_api.h_events on the provider answer stored for the ticker (the product's own mapping)."""
    rows = MGLU["brapi"]["stockDividends"] if ticker == "MGLU3" else EVENTS[ticker]["brapi"]["stockDividends"]
    store.db().execute("DELETE FROM kv WHERE k=?", (f"events:{ticker}",))
    store.db().commit()
    try:
        with mock.patch.object(stats_api, "get_json", return_value={"results": [{"dividendsData": {"stockDividends": rows}}]}):
            return stats_api.h_events({}, ticker)["items"]
    finally:
        store.db().execute("DELETE FROM kv WHERE k=?", (f"events:{ticker}",))
        store.db().commit()


def b3_rows(ticker: str) -> list[dict]:
    return MGLU["b3"]["stockDividends"] if ticker == "MGLU3" else EVENTS[ticker]["b3"]["stockDividends"]


def quote(ticker: str, day: str) -> dict:
    """One COTAHIST record, read by position (B3's published layout)."""
    line = QUOTES[(ticker, day)]
    assert len(line) == 245 and line[:2] == "01" and line[2:10] == day.replace("-", "") and line[12:24].strip() == ticker, line
    return {"close": int(line[108:121]) / 100, "especi": line[39:49].split(), "isin": line[230:242], "dismes": int(line[242:245])}


class B3FactorsMoreTest(unittest.TestCase):
    def test_itub_petr_vale_events(self):
        c = CASES["OFF-B3-FACTORS-ITUB-PETR-VALE"]
        e = c["expected"]
        for ticker, isin in c["inputs"]["tickers"].items():
            rows = [r for r in b3_rows(ticker) if r["isinCode"] == isin]
            official = sorted((base.iso(r["lastDatePrior"]), r["label"], r["factor"], base.b3_new_per_old(r)) for r in rows if r["label"] in SHARE_LABELS)
            self.assertEqual([(x["date"], x["label"], x["b3_factor"]) for x in e[ticker]], [x[:3] for x in official], ticker)
            for x, (_, _, _, ratio) in zip(e[ticker], official, strict=True):
                self.assertAlmostEqual(x["new_per_old"], ratio, delta=1e-12)
            items = product_events(ticker)
            got = dict(brapi.share_events(items))
            for x in e[ticker]:
                if "product_compared_in" in x:          # listed events B3's own prices contradict: compared in their own cases
                    continue
                check(self, got[x["date"]], x["new_per_old"], c, msg=(ticker, x["date"]))
            for d in e["not_share_events"].get(ticker, []):
                self.assertTrue(any(base.iso(r["lastDatePrior"]) == d and r["label"] not in SHARE_LABELS for r in rows), d)
                self.assertTrue(any(i["date"] == d for i in items), d)                 # the provider carries the row
                self.assertNotIn(d, got)                                               # and the product does not restate by it

    def test_restatement_on_real_as_traded_closes(self):
        c = CASES["OFF-B3-REAL-CLOSES"]
        e = c["expected"]
        for k, ev in enumerate(c["inputs"]["events"]):
            cum, ex = quote(ev["ticker"], ev["cum"]), quote(ev["ticker"], ev["ex"])
            self.assertEqual((cum["close"], ex["close"]), (e["cum_close"][k], e["ex_close"][k]), ev)   # typed = B3's records
            self.assertEqual(cum["isin"], ex["isin"])
            self.assertIn(e["ex_marker"][k], ex["especi"], ev)                         # B3 marks the ex date
            self.assertNotIn(e["ex_marker"][k], cum["especi"], ev)
            self.assertEqual(ex["dismes"], cum["dismes"] + 1, ev)                      # and opens a new distribution number
            if ev["factor_source"] == "B3":                                            # the factor is B3's own row
                row = next(r for r in b3_rows(ev["ticker"]) if base.iso(r["lastDatePrior"]) == ev["cum"] and r["isinCode"] == cum["isin"])
                self.assertEqual(row["label"], ev["label"])
                self.assertAlmostEqual(base.b3_new_per_old(row), ev["new_per_old"], delta=1e-12)
            else:                                                                      # B3's events answer does not have it
                self.assertFalse(any(base.iso(r["lastDatePrior"]) == ev["cum"] for r in b3_rows(ev["ticker"])), ev)
            want = cum["close"] / ev["new_per_old"] / ex["close"]
            self.assertAlmostEqual(want, e["restated_cum_over_ex"][k], delta=1e-12)
            restated = totalreturn.to_current_units([ev["cum"], ev["ex"]], [cum["close"], ex["close"]], [True, True], product_events(ev["ticker"]))
            got = restated[0] / restated[1]
            check(self, got, want, c, "restated", msg=ev)
            check(self, got, 1.0, c, "continuity", msg=ev)
            self.assertGreater(abs(cum["close"] / ex["close"] - 1), 0.02, ev)          # unrestated, the pair is not continuous

    def test_itub4_2011_the_official_facts(self):
        # The facts of OFF-B3-ITUB4-2011, kept out of the expectedFailure below.
        c = CASES["OFF-B3-ITUB4-2011"]
        i, e = c["inputs"], c["expected"]
        cum, ex = quote(i["ticker"], i["cum"]), quote(i["ticker"], i["ex"])
        self.assertEqual((cum["close"], ex["close"]), (e["cum_close"], e["ex_close"]))
        self.assertEqual(cum["isin"], ex["isin"])
        self.assertIn(e["ex_marker"], ex["especi"])
        self.assertLess(abs(cum["close"] / ex["close"] - 1), c["tolerances"]["continuity"])   # 1.87%: the unit did not change
        rows = [r for r in b3_rows(i["ticker"]) if r["isinCode"] == cum["isin"] and base.iso(r["lastDatePrior"])[:4] == "2011"]
        self.assertEqual([(r["label"], r["factor"], base.iso(r["lastDatePrior"])) for r in rows], [("GRUPAMENTO", "0,01000000000", i["cum"])])
        given = [r for r in EVENTS[i["ticker"]]["brapi"]["stockDividends"] if r["lastDatePrior"][:10] == i["cum"]]
        self.assertEqual([(r["label"], r["factor"]) for r in given], [("GRUPAMENTO", 0.01)])       # what the product is given

    def test_net_zero_events_are_only_the_confirmed_ones(self):
        from personalbb_worker.sources import brapi
        # the two ITUB classes are in the set (the whole set is compared with the stored rows in test_corpus_official_old)
        self.assertLessEqual({("BRITUBACNOR4", "2011-10-31"), ("BRITUBACNPR1", "2011-10-31")}, brapi.NET_ZERO_EVENTS)
        row = {"label": "GRUPAMENTO", "factor": 0.01, "completeFactor": "1 para 100", "isinCode": "BRITUBACNOR4",
               "lastDatePrior": "2011-10-31T03:00:00.000Z", "approvedOn": "2011-04-25T03:00:00.000Z"}
        item = brapi.share_event_item(row)   # ITUB3: 28.06 on 2011-10-31, 27.49 on 2011-11-01 (COTAHIST_A2011)
        self.assertEqual((item["factor"], item["factor_listed"], item["label"], item["date"]),
                         (1.0, 0.01, "GRUPAMENTO", "2011-10-31"))
        self.assertEqual(brapi.share_events([item]), [("2011-10-31", 1.0)])
        for other in ({**row, "isinCode": "BRMGLUACNOR2"}, {**row, "lastDatePrior": "2011-11-01T03:00:00.000Z"}):
            kept = brapi.share_event_item(other)   # a real reverse split elsewhere keeps its factor
            self.assertEqual(kept["factor"], 0.01)
            self.assertNotIn("factor_listed", kept)

    def test_itub4_2011_reverse_split_had_no_net_effect(self):
        # C10-B3 (fixed 2026-11-11): the one-legged GRUPAMENTO 0.01 of 2011-10-31 used to be applied as a real 100:1
        # reverse split (closes and proceeds before it 100 times too large). brapi.NET_ZERO_EVENTS lists the two ITUB
        # classes, confirmed on B3's as-traded quotes; the item keeps its label with factor 1 and `factor_listed`.
        c = CASES["OFF-B3-ITUB4-2011"]
        i, e = c["inputs"], c["expected"]
        cum, ex = quote(i["ticker"], i["cum"]), quote(i["ticker"], i["ex"])
        items = product_events(i["ticker"])
        restated = totalreturn.to_current_units([i["cum"], i["ex"]], [cum["close"], ex["close"]], [True, True], items)
        check(self, restated[0] / restated[1], e["restated_cum_over_ex"], c, "continuity", msg="closes")
        divs = brapi.restate_dividends([dict(d) for d in i["dividends"]], items)
        check(self, divs[0]["rate"] / divs[1]["rate"], e["dividend_rate_ratio"], c, "dividend", msg="proceeds")


# ------------------------------------------------------------------ CDI 2015-2016 and 2020

def _rows(series: int) -> list[dict]:
    """Every stored row of an SGS series (both fetches), oldest first."""
    rows = {base.iso(r["data"]): r for w in SGS2 if w["series"] == series for r in w["rows"]}
    rows.update({base.iso(r["data"]): r for r in base.SGS[f"sgs{series}"]["rows"]})
    return [rows[d] for d in sorted(rows)]


def sgs_api(url, source, timeout=30, headers=None):
    m = re.search(r"bcdata\.sgs\.(\d+)/dados\?formato=json&dataInicial=([\d/]+)&dataFinal=([\d/]+)$", url)
    a, b = base.iso(m.group(2)), base.iso(m.group(3))
    return [dict(r) for r in _rows(int(m.group(1))) if a <= base.iso(r["data"]) <= b]


def _clear_sgs():
    store.db().execute("DELETE FROM macro_obs WHERE series='SGS:12'")
    store.db().execute("DELETE FROM kv WHERE k='sgs:12'")
    store.db().commit()


class CdiOlderWindowsTest(unittest.TestCase):
    def setUp(self):
        _clear_sgs()
        with mock.patch.object(bcb, "get_json", side_effect=sgs_api):
            self.rates = quantdata.cdi_rates("2014-12-01")
        self.daily = {base.iso(r["data"]): r["valor"] for w in SGS2 if w["series"] == 12 for r in w["rows"]}

    def tearDown(self):
        _clear_sgs()

    def test_accumulated_factor_against_b3(self):
        c = CASES["OFF-CDI-ACCUM-B3-2015-2020"]
        e = c["expected"]
        for d, v in self.daily.items():
            self.assertEqual(self.rates[d] * 100, float(v) / 100 * 100, d)            # the parser on the older windows
        self.assertEqual(min(float(v) for d, v in self.daily.items() if d[:4] == "2020"), 0.007469)   # the low-rate year
        self.assertEqual(max(float(v) for d, v in self.daily.items() if d[:4] == "2016"), 0.052496)   # the high-rate year
        for k, ((a, b), want, du) in enumerate(zip(c["inputs"]["intervals"], e["factor"], e["du"], strict=True)):
            iv = B3_DI2["intervals"][k]
            self.assertEqual((iv["start"], iv["end"], float(iv["answer"]["fator"])), (a, b, want))
            self.assertEqual((base.iso(iv["answer"]["dataInicial"]), base.iso(iv["answer"]["dataFinal"])), (a, b))
            self.assertEqual(sum(1 for d in self.daily if a <= d < b), du, (a, b))
            check(self, quantdata.cdi_index([a, b], self.rates)[-1], want, c, msg=(a, b))
            check(self, calendar_br.business_days(date.fromisoformat(a), date.fromisoformat(b)), du, c, msg=("du", a, b))
        self.assertAlmostEqual(e["factor"][0] * e["factor"][1], e["factor"][2], delta=1e-8)   # B3's own figures compound

    def test_month_accumulated_against_bcb(self):
        c = CASES["OFF-CDI-MONTH-BCB-2015-2020"]
        monthly = {base.iso(r["data"])[:7]: float(r["valor"]) for w in SGS2 if w["series"] == 4391 for r in w["rows"]}
        self.assertEqual(len(monthly), c["expected"]["months"])
        for (a, b) in c["inputs"]["windows"]:
            self.assertIn(a, monthly)
            self.assertIn(b, monthly)
        for ym, want in c["expected"]["sample"].items():
            self.assertEqual(monthly[ym], want, ym)
        for ym, want in monthly.items():
            y, m = int(ym[:4]), int(ym[5:])
            a = futures.first_business_day(y, m)
            b = futures.first_business_day(y + (m == 12), m % 12 + 1)
            check(self, (quantdata.cdi_index([a.isoformat(), b.isoformat()], self.rates)[-1] - 1) * 100, want, c, msg=ym)


# ------------------------------------------------------------------ PTAX at the year end, seven currencies

def olinda_api(url, source, timeout=30, headers=None):
    path, _, query = url.partition("?")
    assert "CotacaoMoedaPeriodo" in path, url
    q = {k: v[0] for k, v in urllib.parse.parse_qs(query).items()}
    a, b = (datetime.strptime(q[k].strip("'"), "%m-%d-%Y").date().isoformat() for k in ("@dataInicial", "@dataFinalCotacao"))
    rows = [dict(r) for r in PTAX2[q["@moeda"].strip("'")]["value"] if a <= r["dataHoraCotacao"][:10] <= b]
    if "Fechamento" in q.get("$filter", ""):
        rows = [r for r in rows if r["tipoBoletim"] == "Fechamento"]
    return {"value": rows}


class PtaxYearEndTest(unittest.TestCase):
    def setUp(self):
        base._clear_ptax()
        self._patches = [mock.patch.object(bcb_olinda, "get_json", side_effect=olinda_api), mock.patch.object(config, "MODE", "live")]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        base._clear_ptax()

    def test_closing_order_year_end_and_parities_by_currency_type(self):
        c = CASES["OFF-PTAX-YEAR-END"]
        i, e = c["inputs"], c["expected"]
        ccys, day, year_end = i["ccys"], i["date"], i["year_end"]

        # the published values, read from the stored answers without the product
        def closing(ccy, d, field):
            return next(r[field] for r in PTAX2[ccy]["value"] if r["tipoBoletim"] == "Fechamento" and r["dataHoraCotacao"][:10] == d)
        types = {r["simbolo"]: r["tipoMoeda"] for r in PTAX2["Moedas"]["value"]}
        self.assertEqual({k: types[k] for k in e["type"]}, e["type"])
        self.assertEqual({k: closing(k, day, "cotacaoVenda") for k in e["close_ask_30_dec"]}, e["close_ask_30_dec"])
        self.assertEqual({k: closing(k, day, "paridadeVenda" if types[k] == "B" else "paridadeCompra") for k in e["parity_30_dec"]}, e["parity_30_dec"])
        self.assertEqual([closing("USD", d, "cotacaoVenda") for d in e["fixing_dates"]], e["usd_close_ask"])
        self.assertEqual(closing("JPY", year_end, "cotacaoVenda"), e["jpy_close_ask_31_dec"])

        # parser: closings only, every fixing date
        usd = bcb_olinda.ptax("USD", date(2024, 12, 26), date(2025, 1, 3), closing_only=True)
        self.assertEqual([b["date"] for b in usd], e["fixing_dates"])
        check_all(self, [b["ask"] for b in usd], e["usd_close_ask"], c, "fixing", msg="USD closings")

        # 30 Dec: the closing shares its timestamp with the last intermediate bulletin and is not that bulletin
        m = fx.matrix("PTAX", ccys, date.fromisoformat(day), "ask")
        self.assertEqual(m["date"], day)
        row = {r["ccy"]: r for r in m["fixings"]}
        self.assertEqual([[b["type"], b["time"], b["ask"]] for b in row["USD"]["bulletins"]], e["usd_bulletins_30_dec"])
        for k, want in e["close_ask_30_dec"].items():
            check(self, row[k]["value"], want, c, "fixing", msg=("close", k))
            check(self, row[k]["ask"], want, c, "fixing", msg=("ask", k))

        def at(a, b):
            return m["matrix"][ccys.index(a)][ccys.index(b)]
        for k, parity in e["parity_30_dec"].items():
            if types[k] == "B":                                   # US dollars per unit: the currency's cross in dollars
                check(self, at(k, "USD"), parity, c, "parity", msg=("type B", k))
            else:                                                  # units per US dollar: the dollar's cross in the currency
                check(self, at("USD", k), parity, c, "parity_jpy" if k == "JPY" else "parity", msg=("type A", k))

        # 31 Dec: an opening and a closing bulletin only, repeating the dollar of the 30th
        y = fx.matrix("PTAX", ccys, date.fromisoformat(year_end), "ask")
        self.assertEqual((y["date"], y["prev_date"]), (year_end, day))
        yrow = {r["ccy"]: r for r in y["fixings"]}
        self.assertEqual([[b["type"], b["time"], b["ask"]] for b in yrow["USD"]["bulletins"]], e["usd_bulletins_31_dec"])
        check(self, yrow["USD"]["value"], e["close_ask_30_dec"]["USD"], c, "fixing", msg="USD on 31 Dec")
        check(self, yrow["JPY"]["value"], e["jpy_close_ask_31_dec"], c, "fixing", msg="JPY on 31 Dec")


# ------------------------------------------------------------------ NYSE holidays (archived tables), VX expiries, quantiles

MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


def nyse_column(captured: str, year: int) -> set[str]:
    """The holidays of one year in the archived table captured on that day ('Monday, January 20' -> 2020-01-20)."""
    table = next(x["table"] for x in NYSE if x["captured"] == captured)
    col = table[0].index(str(year))
    out = set()
    for row in table[1:]:
        m = re.search(rf"({'|'.join(MONTHS)}) (\d{{1,2}})", row[col])
        if m:
            out.add(date(year, MONTHS.index(m.group(1)) + 1, int(m.group(2))).isoformat())
    return out


class UsCalendarsMoreTest(unittest.TestCase):
    def test_nyse_holidays_2020_2025_from_archived_tables(self):
        c = CASES["OFF-NYSE-HOLIDAYS-ARCHIVE"]
        for y, captured in c["inputs"]["years"].items():
            want = set(c["expected"][y])
            self.assertEqual(nyse_column(captured, int(y)), want, y)                   # typed = the archived table
            check(self, {d.isoformat() for d in markethours.nyse_holidays(int(y))}, want, c, msg=y)
        self.assertNotIn("2021-06-18", c["expected"]["2021"])                          # no Juneteenth holiday before 2022
        self.assertIn("2022-06-20", c["expected"]["2022"])
        # the recalled lists of CAL-NYSE-HOLIDAYS are these tables
        recalled = load("calendars")["CAL-NYSE-HOLIDAYS"]["expected"]
        for y in ("2020", "2021", "2022", "2024"):
            self.assertEqual(sorted(recalled[y]), c["expected"][y], y)

    def test_vx_expiries_of_expired_contracts(self):
        c = CASES["OFF-VX-EXPIRY-HISTORY"]
        for (y, m), want, label in zip(c["inputs"]["contracts"], c["expected"]["expiry"], c["expected"]["label"], strict=True):
            f = next(x for x in VX if x["url"].endswith(f"/VX_{want}.csv"))
            self.assertEqual(f["last_row"][:2], [want, label])                         # the contract's last trade date
            self.assertLess(f["first_row"][0], want)
            check(self, cboe.vx_expiry(y, m), date.fromisoformat(want), c, msg=(y, m))
        # the recalled dates of CAL-VX-EXPIRY are these (May 2027 is in OFF-VX-EXPIRY)
        recalled = load("calendars")["CAL-VX-EXPIRY"]
        got = {tuple(k): v for k, v in zip(recalled["inputs"]["contracts"], recalled["expected"]["expiry"])}
        for (y, m), want in zip(c["inputs"]["contracts"], c["expected"]["expiry"]):
            self.assertEqual(got[(y, m)], want)
        self.assertEqual(set(got) - {tuple(k) for k in c["inputs"]["contracts"]}, {(2027, 5)})

    def test_normal_quantiles(self):
        c = CASES["OFF-NORMAL-QUANTILES"]
        self.assertEqual(NIST["probabilities"], c["inputs"]["conf"])
        self.assertEqual(NIST["normal_row"], c["expected"]["z"])
        for conf, z in zip(c["inputs"]["conf"], c["expected"]["z"], strict=True):
            var, es = risk.param_var_es(1.0, conf)
            check(self, var, z, c, msg=conf)
            self.assertGreater(es, var)
        # VAR-PARAM's 10-digit quantiles (recalled) round to the published 3 decimals
        ref = load("risk")["VAR-PARAM"]
        for conf, z in ((0.95, 1.645), (0.99, 2.326)):
            self.assertEqual(round(ref["expected"][str(conf)]["var"] / ref["inputs"]["sigma"], 3), z)
        self.assertTrue(math.isclose(ref["expected"]["0.95"]["var"] / ref["inputs"]["sigma"], 1.644853627, abs_tol=1e-9))


if __name__ == "__main__":
    unittest.main()
