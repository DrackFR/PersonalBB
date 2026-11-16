from _isolation import TMP as _TMP  # noqa: F401

# Financial corpus (C10 open half, third batch), values fetched on 2026-11-11 from B3's yearly quote files (COTAHIST):
# the exchange's sessions of 1998-2009; real as-traded prices around the Petrobras and Vale splits and around the
# provider-only events of ITUB4 and MGLU3; and the listed events that B3's own prices contradict (Vale's bonus of 1997
# and reverse split of 1996, two misdated ITUB4 rows). Same method as the other two modules: stored rows with their
# provenance in corpus/fixtures, nothing fetched here, the product's parsers and mappings run on the stored provider
# answers, expected values read from the stored official rows by code that shares nothing with the product.
# Fourth batch (2026-11-11): the sessions of 1986-1997, which fix the day from which futures.is_trading_day is valid
# (futures.SESSIONS_VALID_FROM), and BCB's own calculator for the accumulated CDI.

import unittest
from datetime import date, timedelta

import test_corpus_official as base
import test_corpus_official_more as more
from corpus import check, fixture, load
from unittest import mock

from personalbb_worker import calendar_br, futures, quantdata, totalreturn
from personalbb_worker.sources import bcb, brapi

CASES = load("official")
ANBIMA = base.ANBIMA
SESS = fixture("b3_sessoes_cotahist_1998_2009")["years"]
QUOTES2 = {(r["code"], r["date"]): r["record"] for r in fixture("b3_cotahist_fechamentos_2")["records"]}
SESS_OLD = fixture("b3_sessoes_cotahist_1986_1997")["years"]
BCB_CALC = fixture("bcb_calculadora_cdi")


# ------------------------------------------------------------------ national holidays before ANBIMA's list (1998-2000)

def gauss_easter(year: int) -> date:
    """Gauss's Easter algorithm for the Gregorian calendar (not the product's Meeus/Jones/Butcher form)."""
    a, b, c = year % 19, year % 4, year % 7
    k = year // 100
    p = (13 + 8 * k) // 25
    q = k // 4
    m = (15 - p + k - q) % 30
    n = (4 + k - q) % 7
    d = (19 * a + m) % 30
    e = (2 * b + 4 * c + 6 * d + n) % 7
    days = 22 + d + e                                  # days from 1 March
    if d == 29 and e == 6:
        days -= 7
    elif d == 28 and e == 6 and (11 * m + 11) % 30 < 19:
        days -= 7
    return date(year, 3, 1) + timedelta(days=days - 1)


def holidays_by_law(year: int) -> set[str]:
    """The national holidays of a year before 2024, from the laws: eight fixed dates, Carnival Monday and Tuesday,
    Good Friday and Corpus Christi."""
    e = gauss_easter(year)
    fixed = {date(year, m, d) for m, d in ((1, 1), (4, 21), (5, 1), (9, 7), (10, 12), (11, 2), (11, 15), (12, 25))}
    return {d.isoformat() for d in fixed | {e - timedelta(days=48), e - timedelta(days=47), e - timedelta(days=2), e + timedelta(days=60)}}


def national(year: int) -> set[str]:
    return ANBIMA[year] if year in ANBIMA else holidays_by_law(year)


def no_session(year: int) -> set[str]:
    return set(SESS[str(year)]["weekdays_without_session"])


def last_business_day(year: int) -> str:
    return max(d.isoformat() for d in base.weekdays(year) if d.isoformat() not in national(year))


class B3Sessions1998To2009Test(unittest.TestCase):
    def test_the_holiday_rule_used_before_2001_is_anbimas_list(self):
        for y in range(2001, 2024):                     # the law-based list is ANBIMA's wherever ANBIMA has one
            self.assertEqual(holidays_by_law(y), ANBIMA[y], y)
        for y in range(2001, 2051):                     # and the Easter used is ANBIMA's Good Friday + 2
            self.assertIn((gauss_easter(y) - timedelta(days=2)).isoformat(), ANBIMA[y], y)
        self.assertEqual((gauss_easter(1998), gauss_easter(1999), gauss_easter(2000)), (date(1998, 4, 12), date(1999, 4, 4), date(2000, 4, 23)))

    def test_sessions_against_the_quote_files(self):
        c = CASES["OFF-B3-SESSIONS-1998-2009"]
        e = c["expected"]
        first, last = c["inputs"]["years"]
        compared = 0
        for y in range(first, last + 1):
            closed, days = no_session(y), [d.isoformat() for d in base.weekdays(y)]
            self.assertEqual(len(days) - len(closed), SESS[str(y)]["sessions"], y)
            self.assertEqual(SESS[str(y)]["sessions"], e["sessions_per_year"][str(y)], y)
            holidays = {d for d in national(y) if more.is_weekday(d)}
            self.assertLessEqual(holidays, closed, y)                                  # never a session on a national holiday
            self.assertEqual(sorted(closed - holidays), e["closed_national_business_days"][str(y)], y)
            self.assertIn(f"{y}-12-24" if more.is_weekday(f"{y}-12-24") else last_business_day(y), closed, y)
            self.assertIn(last_business_day(y), closed, y)                             # the rule the product assumes held
            for d in days:
                check(self, futures.is_trading_day(date.fromisoformat(d)), d not in closed, c, msg=d)
                compared += 1
        self.assertEqual(compared, e["weekdays_compared"])
        for d in e["sessions_on_20_nov_before_the_city_holiday"] + e["session_on"]:
            self.assertNotIn(d, no_session(int(d[:4])))
            check(self, futures.is_trading_day(date.fromisoformat(d)), True, c, msg=d)

    def test_closures_1998_2009(self):
        # History: C10-B2, third part. Before futures.SP_CLOSURES listed these 23 days is_trading_day answered True.
        c = CASES["OFF-B3-CLOSURES-1998-2009"]
        dates = c["inputs"]["dates"]
        official = []
        for y in range(1998, 2010):
            holidays = {d for d in national(y) if more.is_weekday(d)}
            official += sorted(no_session(y) - holidays - {f"{y}-12-24", last_business_day(y)})
        self.assertEqual(official, dates)                                              # the typed dates are the files' result
        local = {(1, 25), (7, 9), (11, 20)}
        for d in dates:
            dd = date.fromisoformat(d)
            if d in c["inputs"]["holy_thursday"]:
                self.assertEqual(dd, gauss_easter(dd.year) - timedelta(days=3), d)
            else:
                self.assertIn((dd.month, dd.day), local, d)
            self.assertTrue(calendar_br.is_business_day(dd), d)                        # a national business day for the product
            check(self, futures.is_trading_day(dd), c["expected"]["session"], c, msg=d)
        later = set(CASES["OFF-B3-SP-CLOSURES-2010-2018"]["inputs"]["dates"]) | set(CASES["OFF-B3-SP-CLOSURES"]["inputs"]["dates"])
        every = set(dates) | later
        self.assertEqual(len(every), c["expected"]["all_closures_1998_2021"])
        # the product's list is exactly the dates backed by a stored official row: nothing from memory
        check(self, {d.isoformat() for d in futures.SP_CLOSURES}, every, c, msg="futures.SP_CLOSURES")


class SessionsValidFromTest(unittest.TestCase):
    def test_before_1998_the_function_is_not_the_exchange_calendar(self):
        # History: the constant was added on 2026-11-11 with this case (a documented limit, no behaviour change).
        c = CASES["OFF-B3-SESSIONS-BEFORE-1998"]
        e = c["expected"]
        first, last = c["inputs"]["years"]
        check(self, futures.SESSIONS_VALID_FROM, date.fromisoformat(e["valid_from"]), c, msg="futures.SESSIONS_VALID_FROM")
        self.assertEqual(last + 1, futures.SESSIONS_VALID_FROM.year)
        self.assertIn("SESSIONS_VALID_FROM", futures.is_trading_day.__doc__)
        self.assertLess(max(futures.SP_CLOSURES).year, 2022)
        self.assertGreaterEqual(min(futures.SP_CLOSURES), futures.SESSIONS_VALID_FROM)       # no explicit date before the boundary
        weekend = []
        for y in range(first, last + 1):
            f, want = SESS_OLD[str(y)], e["years"][str(y)]
            closed = set(f["weekdays_without_session"])
            days = [d.isoformat() for d in base.weekdays(y)]
            self.assertEqual(len(days) - len(closed) + len(f["weekend_sessions"]), f["sessions"], y)
            self.assertEqual(f["sessions"], want["sessions"], y)
            weekend += f["weekend_sessions"]
            # the days on which the product and the exchange's file disagree, both ways
            says_session = sorted(d for d in days if d in closed and futures.is_trading_day(date.fromisoformat(d)))
            says_closed = sorted(d for d in days if d not in closed and not futures.is_trading_day(date.fromisoformat(d)))
            check(self, says_session, want["closed_but_rule_says_session"], c, msg=(y, "closed, product says session"))
            check(self, says_closed, want["session_but_rule_says_closed"], c, msg=(y, "session, product says closed"))
            self.assertGreaterEqual(len(says_session) + len(says_closed), 2, y)              # every year before the boundary is wrong somewhere
            # what did hold in every year: no session on 24 Dec nor on the year's last business day
            last_bd = max(d for d in days if d not in holidays_by_law(y))
            self.assertIn(last_bd, closed, y)
            if more.is_weekday(f"{y}-12-24"):
                self.assertIn(f"{y}-12-24", closed, y)
        self.assertEqual(weekend, e["weekend_sessions"])
        self.assertEqual(sum(len(v["closed_but_rule_says_session"]) for v in e["years"].values()), 62)
        self.assertEqual(sum(len(v["session_but_rule_says_closed"]) for v in e["years"].values()), 10)
        # and from the boundary on the stored files have no disagreement at all (1998-2009 here; 2010-2026 in the other cases)
        for y in range(futures.SESSIONS_VALID_FROM.year, 2010):
            closed = no_session(y)
            self.assertEqual([d.isoformat() for d in base.weekdays(y) if futures.is_trading_day(d) != (d.isoformat() not in closed)], [], y)


# ------------------------------------------------------------------ accumulated CDI on BCB's own calculator

class BcbCalculatorTest(unittest.TestCase):
    def setUp(self):
        more._clear_sgs()
        with mock.patch.object(bcb, "get_json", side_effect=more.sgs_api):
            self.rates = quantdata.cdi_rates("2014-12-01")          # the product's SGS parser on the stored BCB answers

    def tearDown(self):
        more._clear_sgs()

    def test_accumulated_cdi_against_the_bcb_calculator(self):
        c = CASES["OFF-CDI-ACCUM-BCB"]
        e = c["expected"]
        b3 = {(x["start"], x["end"]): float(x["answer"]["fator"]) for f in (base.B3_DI, more.B3_DI2) for x in f["intervals"]}
        for k, ((a, b), want) in enumerate(zip(c["inputs"]["intervals"], e["indice"], strict=True)):
            w = BCB_CALC["windows"][k]
            self.assertEqual((base.iso(w["submitted"]["dataInicial"]), base.iso(w["submitted"]["dataFinal"])), (a, b))
            self.assertEqual((w["submitted"]["valorCorrecao"], w["submitted"]["percentualCorrecao"]), ("1000,00", "100,00"))
            self.assertEqual((w["answer"]["dataInicial"], w["answer"]["dataFinal"]), (w["submitted"]["dataInicial"], w["submitted"]["dataFinal"]))
            self.assertEqual(float(w["answer"]["indice"].replace(",", ".")), want, (a, b))       # typed = BCB's answer
            if (a, b) in b3:
                self.assertEqual(b3[(a, b)], want, (a, b))                                       # BCB's index is B3's factor
            check(self, quantdata.cdi_index([a, b], self.rates)[-1], want, c, msg=(a, b))
        self.assertEqual(sum(1 for iv in c["inputs"]["intervals"] if tuple(iv) in b3), 13)
        # the date convention: the window 13 -> 14 Dec 2023 holds the rate of the 13th, not that of the 14th
        a, b = c["inputs"]["same_day_window"]
        self.assertEqual([a, b], c["inputs"]["intervals"][-1])
        daily = base.official("sgs12")
        self.assertEqual((float(daily[a]), float(daily[b])), (e["rate_of_13_dec_2023_pct"], e["rate_of_14_dec_2023_pct"]))
        self.assertEqual(e["indice"][-1], round(1 + e["rate_of_13_dec_2023_pct"] / 100, 8))
        self.assertNotEqual(e["indice"][-1], round(1 + e["rate_of_14_dec_2023_pct"] / 100, 8))
        self.assertEqual(float(BCB_CALC["b3_same_day_window"]["answer"]["fator"]), e["indice"][-1])   # B3's calculator: the same


# ------------------------------------------------------------------ real as-traded prices (yearly and daily quote files)

def quote(code: str, day: str) -> dict:
    """One COTAHIST record read by position, prices per share (PREABE and PREULT divided by FATCOT)."""
    line = QUOTES2[(code, day)]
    assert len(line) == 245 and line[:2] == "01" and line[2:10] == day.replace("-", "") and line[12:24].strip() == code, line
    lot = int(line[210:217])
    return {"open": int(line[56:69]) / 100 / lot, "close": int(line[108:121]) / 100 / lot, "especi": line[39:49].split(),
            "isin": line[230:242], "dismes": int(line[242:245]), "lot": lot}


def product_ratio(ticker: str, days: list[str], prices: list[float]) -> list[float]:
    """Each restated price over the next one, restated by the product with the events it derives for the ticker."""
    r = totalreturn.to_current_units(days, prices, [True] * len(days), more.product_events(ticker))
    return [a / b for a, b in zip(r, r[1:])]


class B3RealPricesOlderTest(unittest.TestCase):
    def test_restatement_on_real_prices_cum_close_to_ex_open(self):
        c = CASES["OFF-B3-REAL-CLOSES-2"]
        e = c["expected"]
        for k, ev in enumerate(c["inputs"]["events"]):
            cum, ex = quote(ev["code"], ev["cum"]), quote(ev["code"], ev["ex"])
            self.assertEqual((cum["close"], ex["open"]), (e["cum_close"][k], e["ex_open"][k]), ev)        # typed = B3's records
            self.assertEqual(cum["isin"], ex["isin"])
            self.assertIn(e["ex_marker"][k], ex["especi"], ev)
            self.assertNotIn(e["ex_marker"][k], cum["especi"], ev)
            self.assertEqual(ex["dismes"], cum["dismes"] + 1, ev)
            listed = [r for r in more.b3_rows(ev["ticker"]) if base.iso(r["lastDatePrior"]) == ev["cum"] and r["isinCode"] == cum["isin"]]
            if ev["factor_source"] == "B3":                                            # the factor is B3's own row
                self.assertEqual([r["label"] for r in listed], [ev["label"]], ev)
                self.assertAlmostEqual(base.b3_new_per_old(listed[0]), ev["new_per_old"], delta=1e-12)
            else:                                                                      # B3's events answer does not have it
                self.assertEqual(listed, [], ev)
            want = cum["close"] / ev["new_per_old"] / ex["open"]
            self.assertAlmostEqual(want, e["restated_cum_over_ex_open"][k], delta=1e-12)
            (got,) = product_ratio(ev["ticker"], [ev["cum"], ev["ex"]], [cum["close"], ex["open"]])
            check(self, got, want, c, "restated", msg=ev)
            check(self, got, 1.0, c, "continuity", msg=ev)
            self.assertGreater(abs(cum["close"] / ex["open"] - 1), c["tolerances"]["continuity"], ev)   # unrestated: not continuous
        self.assertEqual(quote("PETR4", "2000-06-21")["lot"], 1000)                    # quoted per thousand before the event
        self.assertEqual(quote("PETR4", "2000-06-23")["lot"], 1)
        # the other share classes of the listed events, on B3's numbers alone
        for k, x in enumerate(c["inputs"]["other_classes"]):
            cum, ex = quote(x["code"], x["cum"]), quote(x["code"], x["ex"])
            row = next(r for r in more.b3_rows(x["code"][:4] + ("4" if x["code"].startswith("PETR") else "3"))
                       if base.iso(r["lastDatePrior"]) == x["cum"] and r["isinCode"] == cum["isin"])
            self.assertAlmostEqual(base.b3_new_per_old(row), x["new_per_old"], delta=1e-12)
            want = cum["close"] / x["new_per_old"] / ex["open"]
            self.assertAlmostEqual(want, e["other_classes_restated_cum_over_ex_open"][k], delta=1e-12)
            self.assertLess(abs(want - 1), c["tolerances"]["continuity"], x)

    def test_vale_1997_bonus_did_not_change_the_share(self):
        # History: found 2026-11-11. The product halved VALE3 prices before 22 Apr 1997 (listed BONIFICACAO 100%);
        # the two (ISIN, date) pairs are now in brapi.NET_ZERO_EVENTS.
        c = CASES["OFF-B3-VALE-1997"]
        i, e = c["inputs"], c["expected"]
        for k, cls in enumerate(i["classes"]):
            cum, ex = quote(cls["code"], i["cum"]), quote(cls["code"], i["ex"])
            self.assertEqual((cum["close"], ex["open"], ex["close"]), (e["cum_close"][k], e["ex_open"][k], e["ex_close"][k]))
            self.assertEqual((cum["isin"], ex["isin"]), (cls["isin"], cls["isin"]))
            self.assertIn(e["ex_marker"], ex["especi"])
            self.assertLess(abs(cum["close"] / ex["open"] - 1), 0.005, cls)            # the price did not move, let alone halve
            row = next(r for r in more.b3_rows(i["ticker"]) if r["isinCode"] == cls["isin"] and base.iso(r["lastDatePrior"]) == i["cum"])
            self.assertEqual((row["label"], row["factor"]), (e["listed"]["label"], e["listed"]["b3_factor"]))
            self.assertEqual(base.b3_new_per_old(row), e["listed"]["new_per_old"])
            self.assertIn((cls["isin"], i["cum"]), brapi.NET_ZERO_EVENTS)
        item = next(x for x in more.product_events(i["ticker"]) if x["date"] == i["cum"])
        check(self, item["factor"], e["factor_applied"], c, "factor", msg="factor applied")
        self.assertEqual((item["factor_listed"], item["label"]), (2, "BONIFICACAO"))
        on = i["classes"][0]["code"]
        (got,) = product_ratio(i["ticker"], [i["cum"], i["ex"]], [quote(on, i["cum"])["close"], quote(on, i["ex"])["open"]])
        check(self, got, e["restated_cum_over_ex_open"], c, "continuity", msg="VALE3 18 -> 22 Apr 1997")

    def test_net_zero_events_are_exactly_the_stored_ones(self):
        # Every pair in brapi.NET_ZERO_EVENTS is backed by two stored B3 records showing that the price did not move
        # by the listed factor: ITUB3 / ITUB4 on 2011-10-31 (C10-B3) and Vale ON / PN on 1997-04-18.
        backed = {}
        for (code, cum, ex) in (("ITUB3", "2011-10-31", "2011-11-01"), ("VAL 3", "1997-04-18", "1997-04-22"), ("VAL 4", "1997-04-18", "1997-04-22")):
            a, b = quote(code, cum), quote(code, ex)
            self.assertEqual(a["isin"], b["isin"])
            backed[(a["isin"], cum)] = a["close"] / b["close"]
        a, b = more.quote("ITUB4", "2011-10-31"), more.quote("ITUB4", "2011-11-01")     # stored with the first batch
        backed[(a["isin"], "2011-10-31")] = a["close"] / b["close"]
        for pair, step in backed.items():
            self.assertLess(abs(step - 1), 0.05, pair)
        self.assertEqual(brapi.NET_ZERO_EVENTS, set(backed))

    def test_vale_1996_the_official_facts(self):
        # The facts of OFF-B3-VALE-1996, kept out of the expectedFailure below.
        c = CASES["OFF-B3-VALE-1996"]
        i, e = c["inputs"], c["expected"]
        pn_cum, pn_ex = quote(i["pn"]["code"], i["pn"]["cum"]), quote(i["pn"]["code"], i["pn"]["ex"])
        on_cum, on_ex = quote(i["on"]["code"], i["on"]["cum"]), quote(i["on"]["code"], i["on"]["ex"])
        self.assertEqual((pn_cum["close"], pn_ex["close"], pn_ex["open"]), (e["pn_cum_close_per_share"], e["pn_ex_close"], e["pn_ex_open"]))
        self.assertEqual((on_cum["close"], on_ex["open"]), (e["on_cum_close_per_share"], e["on_ex_open"]))
        self.assertEqual((pn_cum["lot"], pn_ex["lot"], on_cum["lot"], on_ex["lot"]), (1000, 1, 1000, 1))
        self.assertIn("EBD", pn_ex["especi"])
        tol = c["tolerances"]["ratio"]
        self.assertLess(abs(pn_cum["close"] / pn_ex["close"] - e["new_per_old_shown_by_prices"]), tol)   # 0.00800
        self.assertLess(abs(on_cum["close"] / on_ex["open"] - e["new_per_old_shown_by_prices"]), tol)    # 0.00827
        self.assertLess(abs(on_cum["close"] / e["new_per_old_shown_by_prices"] / on_ex["open"] - 1), c["tolerances"]["continuity"])
        for q in (pn_cum, on_cum):                                                     # what B3 lists for both classes
            row = next(r for r in more.b3_rows(i["ticker"]) if r["isinCode"] == q["isin"] and base.iso(r["lastDatePrior"]) == i["last_cum_listed"])
            self.assertEqual((row["label"], row["factor"]), (e["listed"]["label"], e["listed"]["b3_factor"]))

    def test_vale_1996_listed_factor_is_not_the_one_the_prices_show(self):
        # C10-B5 (fixed 2026-11-11): Vale's event of 1996-04-10 is listed with factor 0.1; B3's prices show 0.008. The
        # product applied 0.1 (prices and proceeds on or before it 12.5 times too small); brapi.FACTOR_CORRECTIONS now
        # gives both classes the factor the prices show, with the listed one in `factor_listed`.
        from personalbb_worker.sources import brapi
        self.assertEqual(brapi.FACTOR_CORRECTIONS, {("BRVALEACNOR0", "1996-04-10"): 0.008,
                                                    ("BRVALEACNPR7", "1996-04-10"): 0.008})
        c = CASES["OFF-B3-VALE-1996"]
        i, e = c["inputs"], c["expected"]
        on = i["on"]
        (got,) = product_ratio(i["ticker"], [on["cum"], on["ex"]], [quote(on["code"], on["cum"])["close"], quote(on["code"], on["ex"])["open"]])
        check(self, got, e["restated_cum_over_ex_open"], c, "continuity", msg="VALE3 9 -> 11 Apr 1996")

    def test_itub4_misdated_events_the_official_facts(self):
        # The facts of OFF-B3-ITUB4-EVENT-DATES, kept out of the expectedFailure below.
        c = CASES["OFF-B3-ITUB4-EVENT-DATES"]
        i, e = c["inputs"], c["expected"]
        tol = c["tolerances"]["continuity"]
        given = {r["lastDatePrior"][:10]: r for r in more.EVENTS[i["ticker"]]["brapi"]["stockDividends"]}
        for k, ev in enumerate(i["events"]):
            q = [quote(i["code"], d) for d in ev["sessions"]]
            self.assertEqual([x["close"] for x in q], e["closes"][k])
            self.assertEqual((ev["sessions"][0], ev["sessions"][1]), (e["last_cum_by_the_quotes"][k], e["first_ex_session"][k]))
            self.assertNotIn(e["ex_marker"], q[0]["especi"])                           # the marker appears on the provider's date
            self.assertIn(e["ex_marker"], q[1]["especi"])
            self.assertGreater(q[1]["dismes"], q[0]["dismes"])
            self.assertEqual(q[2]["dismes"], q[1]["dismes"])
            self.assertEqual(ev["provider_last_cum"], ev["sessions"][1])               # i.e. the first ex session
            row = given[ev["provider_last_cum"]]
            self.assertEqual((row["label"], row["factor"]), ("BONIFICACAO", ev["factor"]))
            self.assertIn("manual", row["remarks"])
            self.assertFalse(any(base.iso(r["lastDatePrior"]) in ev["sessions"] for r in more.b3_rows(i["ticker"])))   # not in B3's answer
            self.assertLess(abs(q[0]["close"] / ev["factor"] / q[1]["close"] - 1), tol, ev)   # continuous with the right date
            self.assertLess(abs(q[1]["close"] / q[2]["close"] - 1), tol, ev)
        # the share is the same line under two codes
        self.assertLess(abs(quote("ITAU4", "2009-05-19")["close"] / quote("ITUB4", "2009-05-20")["open"] - 1), 0.01)

    def test_itub4_misdated_events_restate_the_ex_session(self):
        # C10-B4 (fixed 2026-11-11): two of the provider's ITUB4 rows carry the first ex session as last cum date, so
        # the bars of 2007-10-01 and 2008-06-02 were restated as if they were before the bonus.
        # brapi.MISDATED_EVENTS moves both to the real last cum session (the listed date stays in `date_listed`).
        from personalbb_worker.sources import brapi
        self.assertEqual(brapi.MISDATED_EVENTS, {("BRITUBACNPR1", "2007-10-01"): "2007-09-28",
                                                 ("BRITUBACNPR1", "2008-06-02"): "2008-05-30"})
        c = CASES["OFF-B3-ITUB4-EVENT-DATES"]
        i, e = c["inputs"], c["expected"]
        for k, ev in enumerate(i["events"]):
            for step in product_ratio(i["ticker"], ev["sessions"], e["closes"][k]):
                check(self, step, e["restated_step"], c, "continuity", msg=ev["sessions"])


if __name__ == "__main__":
    unittest.main()
