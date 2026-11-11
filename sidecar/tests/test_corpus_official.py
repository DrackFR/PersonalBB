from _isolation import TMP as _TMP  # noqa: F401

# Financial corpus (C10 open half), values fetched live from the official publishers on 2026-11-10:
# corpus/official.json. The answers are stored with publisher, exact URL and retrieval date in corpus/fixtures/*.json;
# nothing is fetched here. Where the product has a parser for the source (BCB SGS, BCB Olinda PTAX, brapi), a stand-in
# for the HTTP call hands it the stored answer, so the product's own parsing is part of what is compared. Expected
# values are the published ones, read here straight from the stored answers by code that shares nothing with the
# product (and typed in the case, for the reader); the product's own results recorded in the cases ("product") are
# only a dated record, never an expectation.

import math
import re
import unittest
import urllib.parse
from datetime import date, datetime, timedelta
from unittest import mock

from corpus import check, check_all, fixture, load
from personalbb_worker import calendar_br, config, futures, fx, markethours, quantdata, stats_api, store, totalreturn
from personalbb_worker.sources import bcb, bcb_olinda, brapi, cboe

CASES = load("official")
SGS = fixture("bcb_sgs_cdi")
B3_DI = fixture("b3_di_accumulated")
PTAX = fixture("bcb_ptax")
ANBIMA = {int(y): set(ds) for y, ds in fixture("anbima_feriados_nacionais")["years"].items()}
B3_CAL = fixture("b3_calendario")["years"]
MGLU = fixture("b3_eventos_mglu")
US = fixture("nyse_cboe")


def iso(br: str) -> str:
    """dd/mm/yyyy -> yyyy-mm-dd (the date format of BCB SGS and of B3's listed-company answers)."""
    return f"{br[6:10]}-{br[3:5]}-{br[:2]}"


def weekdays(year: int):
    d = date(year, 1, 1)
    while d.year == year:
        if d.weekday() < 5:
            yield d
        d += timedelta(days=1)


def official(series: str) -> dict[str, str]:
    """{iso date: published decimal string} of one stored SGS answer."""
    return {iso(r["data"]): r["valor"] for r in SGS[series]["rows"]}


# ------------------------------------------------------------------ CDI (BCB SGS 12 / 4389 / 4391, B3 factor)

def sgs_api(url, source, timeout=30, headers=None):
    """Stand-in for api.bcb.gov.br: the stored answer of the series named in the URL, cut to the requested window."""
    m = re.search(r"bcdata\.sgs\.(\d+)/dados\?formato=json&dataInicial=([\d/]+)&dataFinal=([\d/]+)$", url)
    a, b = iso(m.group(2)), iso(m.group(3))
    return [dict(r) for r in SGS[f"sgs{m.group(1)}"]["rows"] if a <= iso(r["data"]) <= b]


def _clear_sgs():
    store.db().execute("DELETE FROM macro_obs WHERE series='SGS:12'")
    store.db().execute("DELETE FROM kv WHERE k='sgs:12'")
    store.db().commit()


class CdiOfficialTest(unittest.TestCase):
    def setUp(self):
        _clear_sgs()
        with mock.patch.object(bcb, "get_json", side_effect=sgs_api):
            self.rates = quantdata.cdi_rates("2023-12-01")          # the product's SGS parser on the BCB answer

    def tearDown(self):
        _clear_sgs()

    def test_sgs12_points_and_annualisation(self):
        c = CASES["OFF-CDI-POINTS"]
        i, e = c["inputs"], c["expected"]
        daily, annual = official("sgs12"), official("sgs4389")
        self.assertEqual(len(daily), e["observations"])
        check(self, len(self.rates), e["observations"], c, "rate", msg="observations")
        for d, v in daily.items():                                   # every published point, not only the chosen ones
            check(self, self.rates[d] * 100, float(v), c, "rate", msg=d)
        for d, want, want_aa in zip(i["dates"], e["rate_pct_ad"], e["annualised_pct_aa"], strict=True):
            self.assertEqual((float(daily[d]), float(annual[d])), (want, want_aa), d)    # the typed values are BCB's
            check(self, self.rates[d] * 100, want, c, "rate", msg=d)
            check(self, ((1 + self.rates[d]) ** 252 - 1) * 100, want_aa, c, "annualised", msg=d)
        for d in i["no_rate"]:
            self.assertNotIn(d, daily)
            self.assertNotIn(d, self.rates)

    def test_accumulated_factor_against_b3(self):
        c = CASES["OFF-CDI-ACCUM-B3"]
        e, daily = c["expected"], official("sgs12")
        for k, ((a, b), want, du) in enumerate(zip(c["inputs"]["intervals"], e["factor"], e["du"], strict=True)):
            iv = B3_DI["intervals"][k]
            self.assertEqual((iv["start"], iv["end"], float(iv["answer"]["fator"])), (a, b, want))   # typed = B3's answer
            self.assertEqual((iso(iv["answer"]["dataInicial"]), iso(iv["answer"]["dataFinal"])), (a, b))
            self.assertEqual(sum(1 for d in daily if a <= d < b), du, (a, b))                         # BCB's own day count
            got = quantdata.cdi_index([a, b], self.rates)[-1]
            check(self, got, want, c, msg=(a, b))
            # same factor along the product's own business-day grid, and the same day count
            da, db = date.fromisoformat(a), date.fromisoformat(b)
            grid = [(da + timedelta(days=n)).isoformat() for n in range((db - da).days + 1)
                    if calendar_br.is_business_day(da + timedelta(days=n))]
            self.assertEqual((grid[0], grid[-1]), (a, b))
            check(self, quantdata.cdi_index(grid, self.rates)[-1], want, c, msg=("grid", a, b))
            check(self, calendar_br.business_days(da, db), du, c, msg=("du", a, b))
            self.assertAlmostEqual(got, c["product"]["factor"][k], delta=1e-12)                         # dated record
        self.assertEqual(c["product"]["du"], e["du"])

    def test_month_accumulated_against_bcb(self):
        c = CASES["OFF-CDI-MONTH-BCB"]
        monthly = {d[:7]: v for d, v in official("sgs4391").items()}
        self.assertEqual(sorted(monthly), c["inputs"]["months"])
        for k, (ym, want) in enumerate(zip(c["inputs"]["months"], c["expected"]["pct_am"], strict=True)):
            self.assertEqual(float(monthly[ym]), want, ym)                                              # typed = BCB's
            y, m = int(ym[:4]), int(ym[5:])
            a = futures.first_business_day(y, m)
            b = futures.first_business_day(y + (m == 12), m % 12 + 1)
            got = (quantdata.cdi_index([a.isoformat(), b.isoformat()], self.rates)[-1] - 1) * 100
            check(self, got, want, c, msg=ym)
            self.assertAlmostEqual(got, c["product"]["pct_am"][k], delta=1e-6)                          # dated record


# ------------------------------------------------------------------ PTAX (BCB Olinda)

def olinda_api(url, source, timeout=30, headers=None):
    """Stand-in for olinda.bcb.gov.br CotacaoMoedaPeriodo: the stored rows of the currency, cut to the requested
    window and to the $filter the product sends."""
    path, _, query = url.partition("?")
    assert "CotacaoMoedaPeriodo" in path, url
    q = {k: v[0] for k, v in urllib.parse.parse_qs(query).items()}
    a, b = (datetime.strptime(q[k].strip("'"), "%m-%d-%Y").date().isoformat() for k in ("@dataInicial", "@dataFinalCotacao"))
    rows = [dict(r) for r in PTAX[q["@moeda"].strip("'")]["value"] if a <= r["dataHoraCotacao"][:10] <= b]
    if "Fechamento" in q.get("$filter", ""):
        rows = [r for r in rows if r["tipoBoletim"] == "Fechamento"]
    return {"value": rows}


def _clear_ptax():
    store.db().execute("DELETE FROM kv WHERE k LIKE 'ptax:%' OR k LIKE 'fxh:%'")
    store.db().execute("DELETE FROM macro_obs WHERE series LIKE 'PTAX:%'")
    store.db().commit()


class PtaxOfficialTest(unittest.TestCase):
    def setUp(self):
        _clear_ptax()
        self._patches = [mock.patch.object(bcb_olinda, "get_json", side_effect=olinda_api), mock.patch.object(config, "MODE", "live")]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        _clear_ptax()

    def test_fixings_cross_and_carry_over_carnaval(self):
        c = CASES["OFF-PTAX"]
        i, e = c["inputs"], c["expected"]
        days = e["fixing_dates"]
        start, end = date.fromisoformat(i["start"]), date.fromisoformat(i["end"])

        # the published closings, read from the stored answers without the product
        def closings(ccy, field):
            return {r["dataHoraCotacao"][:10]: r[field] for r in PTAX[ccy]["value"] if r["tipoBoletim"] == "Fechamento"}
        self.assertEqual(sorted(closings("USD", "cotacaoVenda")), days)
        self.assertEqual([closings("USD", "cotacaoVenda")[d] for d in days], e["usd_close_ask"])
        self.assertEqual([closings("USD", "cotacaoCompra")[d] for d in days], e["usd_close_bid"])
        self.assertEqual([closings("EUR", "cotacaoVenda")[d] for d in days], e["eur_close_ask"])
        self.assertEqual([closings("EUR", "paridadeVenda")[d] for d in days], e["eur_parity_ask"])

        # the product's parser
        usd = bcb_olinda.ptax("USD", start, end)
        close = {b["date"]: b for b in usd if b["type"] == "CLOSE"}
        self.assertEqual(sorted(close), days)                         # no fixing on 10-13 Feb (weekend + Carnaval)
        check_all(self, [close[d]["ask"] for d in days], e["usd_close_ask"], c, "fixing", msg="USD ask")
        check_all(self, [close[d]["bid"] for d in days], e["usd_close_bid"], c, "fixing", msg="USD bid")
        opening = next(b for b in usd if b["date"] == "2024-02-14" and b["type"] == "OPEN")
        self.assertEqual(opening["time"], e["ash_wednesday_open"])    # the day after the holiday opens late
        eur = {b["date"]: b for b in bcb_olinda.ptax("EUR", start, end, closing_only=True)}
        check_all(self, [eur[d]["ask"] for d in days], e["eur_close_ask"], c, "fixing", msg="EUR ask")
        check_all(self, [eur[d]["par_ask"] for d in days], e["eur_parity_ask"], c, "fixing", msg="EUR parity as parsed")

        # cross EUR/USD rebuilt by the product from the two BRL rates against the parity BCB publishes
        ccys = ["BRL", "USD", "EUR"]
        for d, ask, parity in zip(days, e["usd_close_ask"], e["eur_parity_ask"], strict=True):
            m = fx.matrix("PTAX", ccys, date.fromisoformat(d), "ask")
            self.assertEqual(m["date"], d)
            check(self, m["matrix"][1][0], ask, c, "fixing", msg=("USD/BRL", d))
            check(self, m["matrix"][2][1], parity, c, "parity", msg=("EUR/USD", d))
        tue = fx.matrix("PTAX", ccys, date(2024, 2, 13), "ask")       # Carnaval Tuesday: the last fixing is Friday's
        self.assertEqual([tue["date"], tue["prev_date"]], e["matrix_date_on_carnaval_tuesday"])

        # history -> carry forward -> conversion of a USD series
        rate_on = quantdata.ptax(date.today().year - 2023)
        for d, want in e["carried"].items():
            check(self, rate_on(d), want, c, "fixing", msg=("carried", d))
        s = {"ticker": "X.US", "currency": "USD", "dates": i["usd_series"]["dates"], "close": i["usd_series"]["close"],
             "tr": list(i["usd_series"]["close"]), "divs": []}
        out = quantdata.to_brl(s, rate_on)
        self.assertEqual(out["dates"], s["dates"])
        check_all(self, out["close"], e["brl_close"], c, "brl", msg="BRL close")


# ------------------------------------------------------------------ business days (ANBIMA, BCB)

def anbima_du(year: int) -> int:
    """Weekdays of the year that are not in ANBIMA's list (never calendar_br)."""
    return sum(1 for d in weekdays(year) if d.isoformat() not in ANBIMA[year])


class BusinessDaysOfficialTest(unittest.TestCase):
    def test_holidays_and_du_per_year_against_anbima(self):
        c = CASES["OFF-ANBIMA-DU"]
        first, last = c["inputs"]["years"]
        totals = c["expected"]["du_per_year"]
        self.assertEqual(sorted(int(y) for y in totals), list(range(first, last + 1)))
        for y in range(first, last + 1):
            self.assertEqual(anbima_du(y), totals[str(y)], y)                       # the typed totals are the list's
            check(self, calendar_br.business_days(date(y, 1, 1), date(y + 1, 1, 1)), totals[str(y)], c, msg=("du", y))
            check(self, {d.isoformat() for d in calendar_br.holidays(y)}, ANBIMA[y], c, msg=("holidays", y))

    def test_cdi_publication_days_against_bcb(self):
        c = CASES["OFF-CDI-DAYS-BCB"]
        first, last = c["inputs"]["years"]
        years = SGS["sgs12_days_per_year"]["years"]
        self.assertEqual(sorted(int(y) for y in years), list(range(first, last + 1)))
        self.assertEqual(sum(v["observations"] for v in years.values()), 6281)
        for y in range(first, last + 1):
            no_rate, n = set(years[str(y)]["weekdays_without_rate"]), years[str(y)]["observations"]
            # the two official sources agree: no CDI rate exactly on ANBIMA's weekday holidays
            self.assertEqual(no_rate, {d for d in ANBIMA[y] if date.fromisoformat(d).weekday() < 5}, y)
            self.assertEqual(n, anbima_du(y), y)
            check(self, {d.isoformat() for d in weekdays(y) if not calendar_br.is_business_day(d)}, no_rate, c, msg=("no rate", y))
            check(self, calendar_br.business_days(date(y, 1, 1), date(y + 1, 1, 1)), n, c, msg=("days", y))


# ------------------------------------------------------------------ B3 sessions (B3 trading calendar)

def b3_closed(year: int) -> set[str]:
    return {r["date"] for r in B3_CAL[str(year)] if r["equities"] == "no_trading"}


def b3_marked(kind: str) -> list[str]:
    return sorted(r["date"] for rows in B3_CAL.values() for r in rows if r["equities"] == kind)


class B3SessionsOfficialTest(unittest.TestCase):
    def test_sessions_against_the_b3_calendar(self):
        c = CASES["OFF-B3-SESSIONS"]
        i, e = c["inputs"], c["expected"]
        skip = set(i["left_to_OFF-B3-SP-CLOSURES"])
        self.assertEqual(skip, set(CASES["OFF-B3-SP-CLOSURES"]["inputs"]["dates"]))
        self.assertEqual(sorted(int(y) for y in B3_CAL), i["years"])
        compared = 0
        for y in i["years"]:
            closed = b3_closed(y)
            self.assertEqual(sum(1 for d in weekdays(y) if d.isoformat() not in closed), e["sessions_per_year"][str(y)], y)
            for d in weekdays(y):
                if d.isoformat() in skip:
                    continue
                check(self, futures.is_trading_day(d), d.isoformat() not in closed, c, msg=d)
                compared += 1
        self.assertEqual(compared, e["weekdays_compared"])
        self.assertEqual(b3_marked("trading"), e["trading_on_sao_paulo_holidays"])
        self.assertEqual(b3_marked("late_open"), e["late_open_is_a_session"])
        for d in e["trading_on_sao_paulo_holidays"] + e["late_open_is_a_session"]:
            check(self, futures.is_trading_day(date.fromisoformat(d)), True, c, msg=d)
        # what the calendar says about Dec 24 and the year's last business day (they stay business days: CDI accrues)
        for d in ("2019-12-24", "2019-12-31", "2020-12-24", "2020-12-31", "2021-12-24", "2021-12-31", "2022-12-30", "2023-12-29",
                  "2024-12-24", "2024-12-31", "2025-12-24", "2025-12-31", "2026-12-24", "2026-12-31"):
            self.assertIn(d, b3_closed(int(d[:4])), d)
            self.assertNotIn(d, ANBIMA[int(d[:4])], d)
            check(self, calendar_br.is_business_day(date.fromisoformat(d)), True, c, msg=("DU", d))

    def test_sao_paulo_closures_are_in_the_official_calendar(self):
        # The facts of OFF-B3-SP-CLOSURES, kept out of the expectedFailure below so a wrong fixture cannot hide there.
        c = CASES["OFF-B3-SP-CLOSURES"]
        by_date = {r["date"]: r for rows in B3_CAL.values() for r in rows}
        for d, event in zip(c["inputs"]["dates"], c["expected"]["events"], strict=True):
            self.assertEqual((by_date[d]["equities"], by_date[d]["event"]), ("no_trading", event), d)
            self.assertLess(date.fromisoformat(d).weekday(), 5, d)
            self.assertNotIn(d, ANBIMA[int(d[:4])], d)                 # a national business day: DU is not affected
            self.assertTrue(calendar_br.is_business_day(date.fromisoformat(d)), d)

    def test_sao_paulo_closures_before_2022(self):
        # C10-B2 (fixed 2026-11-10 for the days B3's calendars confirm): futures.SP_CLOSURES lists the São Paulo
        # holidays of 2019 and 2021 on which B3 did not trade (in 2020 it did trade on 9 Jul and 20 Nov, see
        # OFF-B3-SESSIONS). Years before 2019 are not modelled: their calendars were not retrieved.
        c = CASES["OFF-B3-SP-CLOSURES"]
        for d, want in zip(c["inputs"]["dates"], c["expected"]["session"], strict=True):
            check(self, futures.is_trading_day(date.fromisoformat(d)), want, c, msg=d)


# ------------------------------------------------------------------ corporate-action factor (B3 listed companies)

def b3_new_per_old(row: dict) -> float:
    """B3's convention: split and bonus as the percentage of new shares per share held, reverse split as the ratio."""
    f = float(row["factor"].replace(".", "").replace(",", "."))
    return f if row["label"] == "GRUPAMENTO" else 1 + f / 100


class B3FactorOfficialTest(unittest.TestCase):
    def setUp(self):
        store.db().execute("DELETE FROM kv WHERE k='events:MGLU3'")
        store.db().commit()

    tearDown = setUp

    def test_mglu3_split_reverse_split_and_bonus(self):
        c = CASES["OFF-B3-FACTOR-MGLU3"]
        i, e = c["inputs"], c["expected"]
        # the official events, read from B3's answer
        b3 = sorted((iso(r["lastDatePrior"]), r["label"], r["factor"], b3_new_per_old(r)) for r in MGLU["b3"]["stockDividends"])
        self.assertEqual([(x["date"], x["label"], x["b3_factor"]) for x in e["events"]], [x[:3] for x in b3])
        for x, (_, _, _, ratio) in zip(e["events"], b3, strict=True):
            self.assertAlmostEqual(x["new_per_old"], ratio, delta=1e-12)
        # the product on the provider answer of the same day
        payload = {"results": [{"dividendsData": {"stockDividends": MGLU["brapi"]["stockDividends"]}}]}
        with mock.patch.object(stats_api, "get_json", return_value=payload):
            items = stats_api.h_events({}, i["ticker"])["items"]
        by_date = {x["date"]: x for x in items}
        got = dict(brapi.share_events(items))
        for x in e["events"]:
            self.assertEqual(by_date[x["date"]]["label"], x["label"])
            check(self, got[x["date"]], x["new_per_old"], c, msg=("new per old", x["date"]))
        # every provider row with an approval date is one of B3's three events (the rest are the provider's own additions)
        self.assertEqual({x["date"] for x in items if x["approved"]}, {x["date"] for x in e["events"]})
        # restatement: a bar or a proceed dated on or before a last cum date is in old shares
        bars = i["bars"]
        want = [p / math.prod(x[3] for x in b3 if x[0] >= d) for d, p in zip(bars["dates"], bars["raw_close"])]
        for w, typed in zip(want, e["close_current_units"], strict=True):
            self.assertAlmostEqual(w, typed, delta=1e-9)                # the typed values are B3's ratios applied by hand
        closes = totalreturn.to_current_units(bars["dates"], bars["raw_close"], [True] * len(bars["dates"]), items)
        check_all(self, closes, e["close_current_units"], c, msg="closes")
        divs = brapi.restate_dividends([dict(d) for d in i["dividends"]], items)
        check_all(self, [d["rate"] for d in divs], e["dividend_rate"], c, msg="proceeds")


# ------------------------------------------------------------------ NYSE holidays and Cboe VX expiries

class UsCalendarsOfficialTest(unittest.TestCase):
    def test_nyse_holidays_2026_2028(self):
        c = CASES["OFF-NYSE-HOLIDAYS"]
        self.assertEqual(c["expected"], US["nyse"]["holidays"])
        for y in c["inputs"]["years"]:
            check(self, {d.isoformat() for d in markethours.nyse_holidays(y)}, set(c["expected"][str(y)]), c, msg=y)
        self.assertEqual(len(c["expected"]["2028"]), 9)                 # no New Year's Day holiday in 2028

    def test_vx_expiries_of_the_listed_contracts(self):
        c = CASES["OFF-VX-EXPIRY"]
        codes = "FGHJKMNQUVXZ"
        listed = {}
        for r in US["cboe_vx"]["contracts"]:
            m = re.fullmatch(r"VX/([FGHJKMNQUVXZ])(\d)", r["symbol"])    # monthly contracts only
            if m:
                mm, dd, yy = r["expiration"].split("/")
                listed[(2020 + int(m.group(2)), codes.index(m.group(1)) + 1)] = f"{yy}-{mm}-{dd}"
        self.assertEqual(listed, {tuple(k): v for k, v in zip(c["inputs"]["contracts"], c["expected"]["expiry"], strict=True)})
        for (y, m), want in listed.items():
            check(self, cboe.vx_expiry(y, m), date.fromisoformat(want), c, msg=(y, m))
        self.assertEqual(date(2027, 5, 18).weekday(), 1)                # the holiday branch: a Tuesday


if __name__ == "__main__":
    unittest.main()
