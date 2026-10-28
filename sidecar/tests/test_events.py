from _isolation import TMP as _TMP  # noqa: F401

"""ERN / EVTS: market-model math against hand calculations, CAR windows, the after-close timing rule,
aggregation statistics, the calendar-form parser (and the stdlib PDF reader), estimated dates and the opt-in
AI extraction (mocked — no network, no tokens)."""

import json
import math
import unittest
import zlib
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import events, pdftext, store
from personalbb_worker.sources import cvm_events


def sessions(start: str, n: int) -> list[str]:
    """n weekdays from start (a synthetic session calendar)."""
    d, out = date.fromisoformat(start), []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def synthetic(n=400, alpha=0.0005, beta=1.2, shocks=None, start="2023-01-02", skip=()):
    """Benchmark with deterministic wiggles and a stock that follows α + β·Rm + small noise, plus abnormal shocks
    {session index: return}. `skip` = session indices on which the stock does not trade."""
    days = sessions(start, n)
    shocks = shocks or {}
    m, s = [1000.0], [10.0]
    for i in range(1, n):
        rm = 0.01 * math.sin(i * 0.7) + 0.004 * math.cos(i * 1.9)
        eps = 0.002 * math.sin(i * 2.3 + 1)
        m.append(m[-1] * (1 + rm))
        s.append(s[-1] * (1 + alpha + beta * rm + eps + shocks.get(i, 0.0)))
    bench = dict(zip(days, m))
    stock = {d: p for i, (d, p) in enumerate(zip(days, s)) if i not in skip}
    return days, stock, bench


class OlsAndVarianceTest(unittest.TestCase):
    def test_ols_hand_calculation(self):
        xs = [0.01, -0.02, 0.03, 0.00, 0.02]
        ys = [0.012, -0.018, 0.035, 0.001, 0.019]
        f = events.ols(xs, ys)
        # By hand: x̄ = 0.008, ȳ = 0.0098, Sxx = 0.00148, Sxy = 0.001518, Syy = 0.0015748
        self.assertAlmostEqual(f["beta"], 0.001518 / 0.00148, places=12)          # 1.0256756757
        self.assertAlmostEqual(f["alpha"], 0.0098 - 0.001518 / 0.00148 * 0.008, places=12)  # 0.0015945946
        self.assertAlmostEqual(f["s2"], (0.0015748 - 0.001518 ** 2 / 0.00148) / 3, places=14)  # SSR / (n − 2)
        self.assertAlmostEqual(f["mx"], 0.008)
        self.assertAlmostEqual(f["sxx"], 0.00148)
        self.assertEqual(f["n"], 5)

    def test_ols_rejects_flat_market(self):
        with self.assertRaises(ValueError):
            events.ols([0.01] * 5, [0.0, 0.01, 0.02, 0.0, 0.01])

    def test_car_variance_hand_calculation(self):
        fit = {"s2": 1e-4, "n": 100, "mx": 0.001, "sxx": 0.01}
        # L = 3, ΣRm = −0.005: σ²·[3 + 9/100 + (−0.005 − 0.003)²/0.01] = 1e-4 · 3.0964
        self.assertAlmostEqual(events.car_variance(fit, [0.01, -0.02, 0.005]), 3.0964e-4, places=12)


class PanelTimingTest(unittest.TestCase):
    def setUp(self):
        dates = ["2024-03-06", "2024-03-07", "2024-03-08", "2024-03-11", "2024-03-12"]
        self.pan = events.Panel({d: 10.0 + i for i, d in enumerate(dates)}, {d: 100.0 for d in dates})

    def test_after_close_counts_on_next_session(self):
        self.assertEqual(self.pan.dates[self.pan.day0("2024-03-07", "amc")], "2024-03-08")
        self.assertEqual(self.pan.dates[self.pan.day0("2024-03-07", "bmo")], "2024-03-07")
        self.assertEqual(self.pan.dates[self.pan.day0("2024-03-07", "dmh")], "2024-03-07")

    def test_non_session_date_maps_to_next_session(self):
        for timing in ("amc", "bmo"):  # Saturday filing: Monday either way
            self.assertEqual(self.pan.dates[self.pan.day0("2024-03-09", timing)], "2024-03-11")

    def test_after_last_session_has_no_day0(self):
        self.assertIsNone(self.pan.day0("2024-03-12", "amc"))
        self.assertIsNotNone(self.pan.day0("2024-03-12", "bmo"))

    def test_reaction_returns_from_close_before_day0(self):
        k0 = self.pan.day0("2024-03-07", "amc")  # day 0 = 03-08 (close 12), base = 03-07 (close 11)
        r = self.pan.reaction(k0, (0, 1, 3))
        self.assertEqual(r["base"], "2024-03-07")
        self.assertAlmostEqual(r["r0"], 12 / 11 - 1)
        self.assertAlmostEqual(r["r1"], 13 / 11 - 1)
        self.assertIsNone(r["r3"])  # past the data
        self.assertAlmostEqual(r["x1"], r["r1"] - 0.0)  # flat benchmark

    def test_missing_trades_forward_filled_and_not_clean(self):
        days = sessions("2024-01-01", 6)
        pan = events.Panel({d: 10.0 + i for i, d in enumerate(days) if i != 3}, {d: 100.0 + i for i, d in enumerate(days)})
        self.assertIsNone(pan.p[3])
        self.assertEqual(pan.pf[3], pan.pf[2])
        self.assertEqual(pan.rs[3], 0.0)
        self.assertAlmostEqual(pan.rs[4], 14 / 12 - 1)  # catch-up on the next trade
        self.assertFalse(pan.clean[3])
        self.assertFalse(pan.clean[4])
        self.assertTrue(pan.clean[5])

    def test_ny_time_from_sec_acceptance(self):
        self.assertEqual(events.ny_time("2026-07-30T20:30:28.000Z"), ("2026-07-30", "16:30", "amc"))  # EDT
        self.assertEqual(events.ny_time("2026-01-29T21:30:33.000Z"), ("2026-01-29", "16:30", "amc"))  # EST
        self.assertEqual(events.ny_time("2025-10-30T11:00:00.000Z")[2], "bmo")
        self.assertEqual(events.ny_time("2025-06-10T14:00:00.000Z")[2], "dmh")
        self.assertEqual(events.ny_time("2025-03-07T01:10:00.000Z")[:2], ("2025-03-06", "20:10"))  # late filing, NY date


class MarketModelCarTest(unittest.TestCase):
    def test_injected_abnormal_returns_recovered(self):
        k0 = 300
        days, stock, bench = synthetic(shocks={k0: 0.05, k0 + 1: 0.01})
        pan = events.Panel(stock, bench)
        fit, why = pan.fit(k0)
        self.assertIsNone(why)
        self.assertEqual(fit["n"], 221)  # sessions −250 … −30
        self.assertAlmostEqual(fit["beta"], 1.2, delta=0.05)
        c0, _ = pan.car(k0, 0, 0, fit)
        c11, v11 = pan.car(k0, -1, 1, fit)
        self.assertAlmostEqual(c0, 0.05, delta=0.006)
        self.assertAlmostEqual(c11, 0.06, delta=0.01)
        # AR is exactly R − α̂ − β̂·Rm
        self.assertAlmostEqual(pan.ar(k0, 0, fit), pan.rs[k0] - fit["alpha"] - fit["beta"] * pan.rm[k0], places=15)
        self.assertAlmostEqual(c11, sum(pan.ar(k0, k, fit) for k in (-1, 0, 1)), places=15)
        self.assertAlmostEqual(v11, events.car_variance(fit, [pan.rm[k0 + k] for k in (-1, 0, 1)]), places=18)

    def test_window_past_data_is_none(self):
        _, stock, bench = synthetic(n=320)
        pan = events.Panel(stock, bench)
        fit, _ = pan.fit(310)
        self.assertEqual(pan.car(310, 0, 5, fit)[0] is not None, True)
        self.assertEqual(pan.car(310, -5, 20, fit), (None, None))

    def test_short_estimation_reported(self):
        _, stock, bench = synthetic(n=200)
        fit, why = events.Panel(stock, bench).fit(120)
        self.assertIsNone(fit)
        self.assertIn("estimação curta", why)


class AggregateTest(unittest.TestCase):
    def test_cross_sectional_t_hand_calculation(self):
        a = events.aggregate([0.01, 0.03, -0.01, 0.05], [1e-4] * 4, [200] * 4)
        # mean 0.02; deviations ±0.01, ±0.03 → s² = 0.002/3; t = 0.02 / (√(0.002/3)/2) = 1.549193
        self.assertAlmostEqual(a["mean"], 0.02)
        self.assertAlmostEqual(a["sd"], math.sqrt(0.002 / 3))
        self.assertAlmostEqual(a["t"], 0.02 / (math.sqrt(0.002 / 3) / 2), places=10)
        self.assertAlmostEqual(a["pos"], 0.75)
        self.assertAlmostEqual(a["median"], 0.02)
        self.assertAlmostEqual(a["sign_z"], (3 - 2) / 1.0)

    def test_patell_and_bmp(self):
        a = events.aggregate([0.02, 0.04], [0.0004, 0.0016], [102, 102])
        # SCAR = 1 and 1; Patell Z = 2 / √(2 · 100/98) = 1.4
        self.assertAlmostEqual(a["patell_z"], 1.4, places=10)
        self.assertIsNone(a["bmp_t"])  # identical SCARs: no dispersion
        b = events.aggregate([0.01, 0.02, 0.03], [1e-4] * 3, [250] * 3)
        # SCAR = 1, 2, 3 → mean 2, sd 1 → BMP t = 2·√3
        self.assertAlmostEqual(b["bmp_t"], 2 * math.sqrt(3), places=10)

    def test_t_distribution_p_values(self):
        self.assertAlmostEqual(events.p_t(2.776445, 4), 0.05, places=5)
        self.assertAlmostEqual(events.p_t(12.7062, 1), 0.05, places=4)
        self.assertAlmostEqual(events.p_t(1.959964, 10 ** 7), 0.05, places=5)
        self.assertAlmostEqual(events.p_t(0.0, 10), 1.0)
        self.assertAlmostEqual(events.p_norm(1.959964), 0.05, places=6)

    def test_empty_and_single(self):
        self.assertEqual(events.aggregate([], [], [])["n"], 0)
        one = events.aggregate([0.03], [1e-4], [200])
        self.assertIsNone(one["t"])
        self.assertAlmostEqual(one["mean"], 0.03)


class RunStudyTest(unittest.TestCase):
    def test_gap_merge_drop_and_path(self):
        days, stock, bench = synthetic(n=420, shocks={300: 0.04, 360: -0.03})
        pan = events.Panel(stock, bench)
        evs = [
            {"type": "FR", "date": days[299], "subject": "a", "link": "L1"},     # day 0 = 300 (after close)
            {"type": "FR", "date": days[301], "subject": "b", "link": None},     # 2 sessions later: merged
            {"type": "FR", "date": days[359], "subject": "c", "link": None},     # day 0 = 360
            {"type": "FR", "date": days[50], "subject": "d", "link": None},      # too early: short estimation
        ]
        res = events.run_study({"X": (pan, evs)}, [(-1, 1), (0, 5)], events.EST, 5, "amc", (-1, 5))
        ok = [e for e in res["events"] if e["status"] == "ok"]
        self.assertEqual(len(ok), 2)
        self.assertEqual(res["n_merged"], 1)
        self.assertEqual(res["n_dropped"], 1)
        first = next(e for e in ok if e["date"] == days[299])
        self.assertEqual(first["d0"], days[300])
        self.assertEqual(first["merged"], [days[301]])
        self.assertEqual(first["n_docs"], 2)
        self.assertAlmostEqual(first["cars"]["[-1,+1]"]["car"], 0.04, delta=0.01)
        agg = {a["window"]: a for a in res["aggregate"]}
        self.assertEqual(agg["[-1,+1]"]["n"], 2)
        self.assertAlmostEqual(agg["[-1,+1]"]["mean"], (0.04 - 0.03) / 2, delta=0.01)
        self.assertEqual([p["k"] for p in res["path"]], list(range(-1, 6)))
        self.assertEqual(res["path"][0]["n"], 2)

    def test_no_trade_on_day0_dropped(self):
        days, stock, bench = synthetic(n=400, skip={300})
        res = events.run_study({"X": (events.Panel(stock, bench), [{"type": "USER", "date": days[299]}])},
                               [(-1, 1)], events.EST, 0, "amc", (-1, 1))
        self.assertEqual(res["events"][0]["reason"], "sem negócio no dia 0")

    def test_windows_and_labels(self):
        self.assertEqual(events.wlabel((-1, 1)), "[-1,+1]")
        self.assertEqual(events.wlabel((0, 5)), "[0,+5]")
        self.assertEqual(events.wlabel((-5, 0)), "[-5,0]")
        self.assertEqual(events._window("-2,10"), (-2, 10))
        self.assertEqual(events._window("[-2:+10]"), (-2, 10))
        self.assertIsNone(events._window(""))
        with self.assertRaises(ValueError):
            events._window("5,1")
        self.assertEqual(events._est_window("-300,-40"), (-300, -40))
        with self.assertRaises(ValueError):
            events._est_window("-50,-30")  # too short


# ------------------------------------------------------------------ calendar form

def _row(p, y, x, t):
    return (p, y, x, t)


# Positioned text as read from Petrobras' 2026 calendar (CVM form), trimmed.
CAL_ITEMS = [
    _row(1, 793.4, 160.1, "CALENDÁRIO ANUAL DE EVENTOS CORPORATIVOS"),
    _row(1, 779.8, 37.5, "Denominação Social:"), _row(1, 779.8, 126.9, "PETROLEO BRASILEIRO S.A. PETROBRAS"),
    _row(1, 718.4, 45.8, "Data de referência:"), _row(1, 718.4, 130.4, "2026"),
    _row(1, 698.7, 87.6, "Datas programadas para divulgação de informações periódicas e eventuais"),
    _row(1, 668.0, 42.0, "Demonstrações Financeiras Anuais Completas e Demonstrações Financeiras"),
    _row(1, 657.2, 42.0, "Padronizadas – DFP relativas ao exercício social findo em 31/12/2025"),
    _row(1, 662.6, 460.0, "05/03/2026"),
    _row(1, 586.3, 42.0, "Formulário de Referência, relativo ao exercício social em curso"), _row(1, 586.3, 460.0, "22/05/2026"),
    _row(1, 526.1, 42.0, "Informações Trimestrais – ITR"),
    _row(1, 508.6, 42.0, "Referentes ao 1º trimestre"), _row(1, 508.6, 460.0, "11/05/2026"),
    _row(1, 473.7, 42.0, "Referentes ao 3º trimestre"), _row(1, 473.7, 460.0, "10/11/2026"),
    _row(1, 443.6, 42.0, "Informações Trimestrais traduzidas para o inglês"),
    _row(1, 426.1, 42.0, "Referentes ao 1º trimestre"), _row(1, 426.1, 460.0, "11/05/2026"),
    _row(1, 361.1, 42.0, "Assembleia Geral Ordinária"),
    _row(1, 308.6, 42.0, "Realização da Assembleia Geral Ordinária (Envio do sumário das principais deliberações"),
    _row(1, 297.8, 42.0, "ou da ata da Assembleia)"), _row(1, 303.2, 460.0, "16/04/2026"),
    _row(1, 267.7, 42.0, "Apresentação Pública sobre Divulgação de Resultados"),
    _row(1, 250.2, 42.0, "Referentes ao exercício social"), _row(1, 250.2, 460.0, "06/03/2026"),
    _row(1, 232.7, 42.0, "Referentes ao 3º trimestre"), _row(1, 232.7, 460.0, "11/11/2026"),
    _row(2, 792.3, 42.0, "Alterações efetuadas:"),
    _row(2, 775.6, 42.0, "Data de divulgação da Reunião Pública com Analistas alterada de 30/11/2026 para 24/11/2026"),
]


class CalendarParseTest(unittest.TestCase):
    def test_dates_and_labels(self):
        self.assertEqual(cvm_events.iso("10/11/2026"), "2026-11-10")
        self.assertIsNone(cvm_events.iso("31/02/2026"))
        self.assertIsNone(cvm_events.iso("sem data"))
        self.assertEqual(cvm_events.qlabel("2026-09-30"), "3T26")
        self.assertEqual(cvm_events.qlabel("2025-12-31"), "4T25")
        self.assertEqual(cvm_events.qlabel("2026-03-31"), "1T26")

    def test_parse_form(self):
        c = cvm_events.parse_calendar(CAL_ITEMS)
        self.assertEqual(c["company"], "PETROLEO BRASILEIRO S.A. PETROBRAS")
        self.assertEqual(c["reference_year"], 2026)
        got = [(e["kind"], e["period"], e["date"]) for e in c["events"]]
        self.assertIn(("DFP", "4T25", "2026-03-05"), got)
        self.assertIn(("FRE", None, "2026-05-22"), got)
        self.assertIn(("ITR", "1T26", "2026-05-11"), got)
        self.assertIn(("ITR", "3T26", "2026-11-10"), got)
        self.assertIn(("EN", None, "2026-05-11"), got)        # English version, not a second ITR
        self.assertIn(("AGO", None, "2026-04-16"), got)
        self.assertIn(("CALL", "4T25", "2026-03-06"), got)    # "exercício social" → previous fiscal year
        self.assertIn(("CALL", "3T26", "2026-11-11"), got)
        self.assertEqual(sum(1 for k, _, _ in got if k == "ITR"), 2)
        ago = next(e for e in c["events"] if e["kind"] == "AGO")
        self.assertIn("ata da Assembleia", ago["label"])     # wrapped label joined
        self.assertEqual(len(c["changes"]), 1)
        self.assertNotIn("2026-11-30", [d for _, _, d in got])  # change log dates are not events

    def test_no_dates(self):
        self.assertEqual(cvm_events.parse_calendar([_row(1, 700, 40, "texto qualquer")])["events"], [])

    def test_classify(self):
        self.assertEqual(cvm_events.classify("", "Demonstrações Financeiras Anuais Completas … findo em 31/12/2025", 2026),
                         ("DFP", "2025-12-31"))
        self.assertEqual(cvm_events.classify("Informações Trimestrais – ITR", "Referentes ao 2º trimestre", 2026),
                         ("ITR", "2026-06-30"))
        self.assertEqual(cvm_events.classify("Lista de Reuniões Públicas com Analistas", "Reunião pública", 2026)[0], "REUNIAO")
        self.assertEqual(cvm_events.classify("", "Informe sobre o Código Brasileiro de Governança Corporativa", 2026)[0], "CBGC")


def tiny_pdf() -> bytes:
    """A two-run PDF: an Identity-H font with a ToUnicode CMap (Flate content) and a WinAnsi literal string."""
    content = zlib.compress(b"BT /F1 10 Tf 1 0 0 1 42 500 Tm <00410042> Tj ET\n"
                            b"BT /F2 9 Tf 1 0 0 1 460 500 Tm (10/11/2026) Tj 0 -20 Td [(Linha) -250 (dois)] TJ ET")
    cmap = b"begincmap 1 beginbfrange <0041> <0042> <00C1> endbfrange endcmap"
    objs = [
        b"<</Type/Catalog/Pages 2 0 R>>",
        b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
        b"<</Type/Page/Parent 2 0 R/Resources<</Font<</F1 5 0 R/F2 7 0 R>>>>/Contents 4 0 R>>",
        b"<</Length %d/Filter/FlateDecode>>\nstream\n" % len(content) + content + b"\nendstream",
        b"<</Type/Font/Subtype/Type0/BaseFont/X/Encoding/Identity-H/ToUnicode 6 0 R>>",
        b"<</Length %d>>\nstream\n" % len(cmap) + cmap + b"\nendstream",
        b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica/Encoding/WinAnsiEncoding>>",
    ]
    out = b"%PDF-1.4\n"
    for i, o in enumerate(objs, 1):
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    return out + b"trailer\n<</Root 1 0 R>>\n%%EOF\n"


class PdfTextTest(unittest.TestCase):
    def test_extract_runs(self):
        runs = pdftext.extract(tiny_pdf())
        self.assertIn((1, 500.0, 42.0, "ÁÂ"), runs)          # 2-byte codes through the CMap
        self.assertIn((1, 500.0, 460.0, "10/11/2026"), runs)
        self.assertIn((1, 480.0, 460.0, "Linha dois"), runs)  # TJ with a word gap, after Td
        self.assertEqual(pdftext.lines(runs)[0], "ÁÂ 10/11/2026")

    def test_not_a_pdf(self):
        self.assertEqual(pdftext.extract(b"<html></html>"), [])


# ------------------------------------------------------------------ estimated dates and upcoming

class EstimateTest(unittest.TestCase):
    DELS = [
        {"doc": "ITR", "dt_refer": "2025-09-30", "filed": "2025-11-06"},
        {"doc": "DFP", "dt_refer": "2025-12-31", "filed": "2026-03-05"},
        {"doc": "ITR", "dt_refer": "2026-06-30", "filed": "2026-08-06"},
        {"doc": "ITR", "dt_refer": "2025-06-30", "filed": "2025-08-07"},
    ]

    def test_last_year_plus_52_weeks(self):
        out = events.estimate_dates(self.DELS, date(2026, 10, 28), 150, set())
        got = {(e["kind"], e["period"]): e for e in out}
        self.assertEqual(got[("ITR", "3T26")]["date"], "2026-11-05")   # 2025-11-06 (Thu) + 364 d = Thu
        self.assertEqual(got[("ITR", "3T26")]["status"], "estimado")
        self.assertEqual(got[("DFP", "4T26")]["date"], "2027-03-04")
        self.assertNotIn(("ITR", "2T26"), got)                          # already delivered
        self.assertNotIn(("ITR", "2T27"), got)                          # beyond the horizon

    def test_official_date_wins(self):
        out = events.estimate_dates(self.DELS, date(2026, 10, 28), 150, {("ITR", "2026-09-30")})
        self.assertEqual([e["period"] for e in out], ["4T26"])

    def test_rolls_over_holiday_and_overdue(self):
        out = events.estimate_dates([{"doc": "ITR", "dt_refer": "2025-09-30", "filed": "2025-12-26"}],
                                    date(2026, 12, 20), 30, set())
        self.assertEqual(out[0]["date"], "2026-12-28")  # 2026-12-25 is Christmas (Friday) → Monday
        late = events.estimate_dates([{"doc": "ITR", "dt_refer": "2025-09-30", "filed": "2025-11-06"}],
                                     date(2026, 11, 10), 30, set())
        self.assertTrue(late[0]["overdue"])

    def test_upcoming_merges_official_and_estimates(self):
        cal = {"ref_year": 2026, "version": "2", "delivered": "2026-09-04", "link": "https://www.rad.cvm.gov.br/x",
               "status": "ok", "events": [
                   {"kind": "ITR", "period_end": "2026-06-30", "period": "2T26", "date": "2026-08-06", "label": "2º"},
                   {"kind": "ITR", "period_end": "2026-09-30", "period": "3T26", "date": "2026-11-10", "label": "3º"},
                   {"kind": "CALL", "period_end": "2026-09-30", "period": "3T26", "date": "2026-11-11", "label": "3º"},
                   {"kind": "AGO", "period_end": None, "period": None, "date": "2026-04-16", "label": "AGO"},
                   {"kind": "REUNIAO", "period_end": None, "period": None, "date": "2026-10-20", "label": "Apimec"}]}
        up, summ = events._b3_upcoming("9512", [cal], self.DELS, date(2026, 10, 28), 180, events.RESULT_KINDS + ("AGO", "REUNIAO"))
        got = {(e["kind"], e.get("period"), e["date"], e["status"]) for e in up}
        self.assertEqual(got, {("ITR", "3T26", "2026-11-10", "oficial"), ("CALL", "3T26", "2026-11-11", "oficial"),
                               ("DFP", "4T26", "2027-03-04", "estimado")})
        self.assertEqual(summ[0]["events"], 5)

    def test_releases_prefer_same_or_previous_day_press_release(self):
        dels = {"1": [{"doc": "DFP", "dt_refer": "2023-12-31", "filed": "2024-03-08", "versions": 1, "last_filed": "2024-03-08",
                       "id_doc": "1"},
                      {"doc": "ITR", "dt_refer": "2024-03-31", "filed": "2024-05-13", "versions": 2, "last_filed": "2024-06-01",
                       "id_doc": "2"}]}
        ipe = [{"category": "Dados Econômico-Financeiros", "type": "Press-release", "delivered": "2024-03-07", "link": "P1",
                "subject": "Resultado 4T23"},
               {"category": "Dados Econômico-Financeiros", "type": "Press-release", "delivered": "2024-05-03", "link": "P0",
                "subject": "Relatório de produção"},  # 10 days earlier: not the results release
               {"category": "Dados Econômico-Financeiros", "type": "Demonstrações Financeiras Intermediárias",
                "delivered": "2024-05-13", "link": "D2", "subject": ""}]
        with mock.patch.object(cvm_events, "deliveries", return_value=dels):
            rel = events.b3_releases("1", 2024, 2024, ipe)
        dfp, itr = rel
        self.assertEqual((dfp["release"], dfp["early_press"], dfp["link"]), ("2024-03-07", True, "P1"))
        self.assertEqual((itr["release"], itr["early_press"], itr["link"]), ("2024-05-13", False, "D2"))
        self.assertEqual(itr["period"], "1T24")


# ------------------------------------------------------------------ AI extraction (mocked)

class ExtractTest(unittest.TestCase):
    def setUp(self):
        self.sec = {"ticker": "PETR4", "market": "BR", "name": "PETROBRAS", "cd_cvm": "9512"}
        self.filing = {"ref_year": date.today().year, "version": "2", "delivered": "2026-09-04",
                       "link": "https://www.rad.cvm.gov.br/ENET/frmDownloadDocumento.aspx?x=1"}
        self.sha = "ab" * 32
        self.patches = [
            mock.patch.object(events, "_security", return_value=self.sec),
            mock.patch.object(events, "calendar_filings", return_value={"9512": [self.filing]}),
            mock.patch.object(events.docviewer, "fetch", return_value={"sha256": self.sha, "kind": "pdf"}),
            mock.patch.object(events.aidocs, "_doc", side_effect=lambda sha, kind, title: (
                {"type": "document", "citations": {"enabled": True}, "source": {"type": "base64", "data": "x"}},
                {"kind": "pdf", "pages": 2, "bytes": 1000})),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def test_estimate_then_confirm_then_cached(self):
        answer = {"reference_year": 2026, "events": [
            {"kind": "ITR", "period_end": "2026-09-30", "date": "2026-11-10", "label": "3º trimestre"},
            {"kind": "AGO", "period_end": "", "date": "16/04/2026", "label": "data em formato errado"}]}
        msg = {"content": [{"type": "text", "text": json.dumps(answer)}], "model": "claude-opus-5-5", "_cost": 0.0123,
               "stop_reason": "end_turn"}
        with mock.patch.object(events.ai, "count_tokens", return_value=3000) as ct, \
             mock.patch.object(events.ai, "call", return_value=msg) as call:
            est = events.h_extract({}, "PETR4")
            self.assertTrue(est["estimate"])
            self.assertEqual(est["tokens"], 3000)
            self.assertGreater(est["est_usd"], 0)
            call.assert_not_called()
            sent = ct.call_args[0][0]["messages"][0]["content"][0]
            self.assertNotIn("citations", sent)  # structured output: no citations
            res = events.h_extract({"confirm": True}, "PETR4")
            self.assertEqual(call.call_count, 1)
            req = call.call_args[0][1]
            self.assertEqual(req["output_config"]["format"]["type"], "json_schema")
            self.assertEqual([(e["kind"], e["period"], e["date"]) for e in res["events"]], [("ITR", "3T26", "2026-11-10")])
            self.assertAlmostEqual(res["cost"], 0.0123)
            again = events.h_extract({"confirm": True}, "PETR4")
            self.assertTrue(again["cached"])
            self.assertEqual(again["cost"], 0.0)
            self.assertEqual(call.call_count, 1)  # cached per document and model
        best = json.loads(store.kv_get(events._ai_best_key(self.sha)))
        self.assertEqual(best["events"][0]["date"], "2026-11-10")

    def test_rejects_foreign_document(self):
        with self.assertRaises(ValueError):
            events.h_extract({"link": "https://www.rad.cvm.gov.br/other"}, "PETR4")


if __name__ == "__main__":
    unittest.main()
