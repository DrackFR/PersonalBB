from _isolation import TMP as _TMP  # noqa: F401

import base64
import json
import unittest
import zlib
from copy import deepcopy
from unittest.mock import patch

from personalbb_worker import lab_data as lab, lab_data_imports as imports, lab_data_reconcile as reconcile_mod
from personalbb_worker import net


def sample(tool):
    return deepcopy(lab.TOOLS[tool]["example"])


def run(tool, data):
    snapshot = deepcopy(data)
    out = lab.TOOLS[tool]["run"](data)
    json.dumps(out, allow_nan=False)
    assert data == snapshot, "input mutated"
    return out


def by(rows, key):
    return {r[key]: r for r in rows}


# ---------------------------------------------------------------- 04 source ablation
def _obs(uid, period, cutoff, scheduled, baseline, actual, released, **extra):
    return dict(id=uid, company="X", period=period, cutoff=cutoff, scheduled=scheduled, baseline=baseline,
                baseline_at=cutoff, actual=actual, released=released, **extra)


def _sig(uid, source, value, weight, available, cost):
    return dict(id=uid, source=source, value=value, weight=weight, available=available, cost=cost)


def forecast_case():
    # Both observations sit 20 days before the scheduled release, so they share one fixed horizon.
    return dict(kpi="Receita", unit="R$ mi", observations=[
        _obs("A", "T1", "2026-04-15T18:00Z", "2026-05-05T18:00Z", 100, 110, "2026-05-05T18:30Z",
             consensus=104, consensus_at="2026-04-14T12:00Z", revised=112, revised_at="2026-06-01T12:00Z"),
        _obs("B", "T2", "2026-07-15T18:00Z", "2026-08-04T18:00Z", 200, 190, "2026-08-04T19:00Z",
             consensus=195, consensus_at="2026-07-16T12:00Z")],
        signals=[_sig("A", "cartões", 6, 1, "2026-04-10T00:00Z", 2),
                 _sig("B", "cartões", -4, 1, "2026-07-10T00:00Z", 2),
                 _sig("A", "satélite", 4, .5, "2026-04-20T00:00Z", 7),   # after A's cut-off, before release
                 _sig("B", "satélite", 10, 1, "2026-07-01T00:00Z", 7),
                 _sig("B", "web", 1, 1, "2026-08-10T00:00Z", 1)])        # after B's release


class SourceAblation(unittest.TestCase):
    def test_paired_errors_by_hand(self):
        out = run("04", forecast_case())
        f = by(out["forecasts"], "id")
        # A = 100 + 6 (satélite arrived after the cut-off); B = 200 - 4 + 10 (web arrived after the release).
        self.assertEqual(f["A"]["forecast"], 106)
        self.assertEqual(f["B"]["forecast"], 206)
        self.assertEqual(f["A"]["late_sources"], "satélite")
        self.assertEqual(f["B"]["late_sources"], "web")
        rows = by(out["comparison"], "source")
        everything = rows["Todas × referência"]
        # |110-106| = 4, |190-206| = 16 -> 10; baseline |110-100| = |190-200| = 10 -> 10.
        self.assertEqual((everything["n"], everything["mae"], everything["without_mae"]), (2, 10, 10))
        self.assertEqual(everything["late"], 2)
        self.assertEqual(everything["cost"], 19)  # 2+2+7+7+1
        cards = rows["cartões"]
        # Without cartões: A 106-6=100 (err 10), B 206+4=210 (err 20) -> 15; reduction 15 - 10 = 5.
        self.assertEqual((cards["n"], cards["coverage"], cards["without_mae"], cards["reduction"]), (2, 1, 15, 5))
        sat = rows["satélite"]
        # Only B used satélite: model 16, without 206-10=196 -> 6; paired n=1 of 2.
        self.assertEqual((sat["n"], sat["total"], sat["coverage"]), (1, 2, .5))
        self.assertEqual((sat["mae"], sat["without_mae"], sat["reduction"]), (16, 6, -10))
        self.assertEqual((sat["late"], sat["cost"]), (1, 14))
        web = rows["web"]
        self.assertEqual((web["n"], web["reduction"], web["late"]), (0, None, 1))
        # B's released - available for cartões: 2026-08-04T19:00 - 2026-07-10T00:00 = 25 d 19 h.
        self.assertIsNotNone(cards["lead_days"])

    def test_late_sources_are_explanatory(self):
        out = run("04", forecast_case())
        timing = {(s["id"], s["source"]): (s["status"], s["timing"], s["eligible"]) for s in out["sources"]}
        self.assertEqual(timing[("A", "satélite")], ("explicativa", "após o corte", False))
        self.assertEqual(timing[("B", "web")], ("explicativa", "após a divulgação", False))
        self.assertEqual(timing[("A", "cartões")], ("disponível", "antes do corte", True))

    def test_consensus_only_if_dated_before_cutoff(self):
        out = run("04", forecast_case())
        f = by(out["forecasts"], "id")
        self.assertIsNone(f["B"]["consensus"])
        self.assertEqual(f["B"]["late_inputs"], "consensus")
        everything = by(out["comparison"], "source")["Todas × referência"]
        # Only A pairs with a timely consensus: |110-104| = 6 against the model's 4.
        self.assertEqual((everything["consensus_n"], everything["consensus_mae"], everything["consensus_model_mae"]),
                         (1, 6, 4))

    def test_first_release_vs_revision(self):
        out = run("04", forecast_case())
        a = by(out["forecasts"], "id")["A"]
        self.assertEqual((a["actual"], a["revised"], a["revision"]), (110, 112, 2))
        everything = by(out["comparison"], "source")["Todas × referência"]
        self.assertEqual((everything["revised_n"], everything["revised_mae"]), (1, 6))  # |112-106|
        bad = forecast_case()
        bad["observations"][0]["revised_at"] = "2026-05-01T00:00Z"
        with self.assertRaisesRegex(ValueError, "revised_at"):
            run("04", bad)

    def test_frozen_hash_ignores_outcome(self):
        done = run("04", forecast_case())
        pending = forecast_case()
        for o in pending["observations"]:
            o.update(actual=None, released="", revised=None)
        before = run("04", pending)
        self.assertEqual([f["sha256"] for f in done["forecasts"]], [f["sha256"] for f in before["forecasts"]])
        self.assertEqual(before["comparison"], [])


# ---------------------------------------------------------------- 17 Copom
def copom_case(surprises=(0, 10, 20), moves=(5, 10, 15)):
    meetings, sessions, quotes = [], [], []
    for i, (s, m) in enumerate(zip(surprises, moves), 1):
        d = f"2026-0{i}-14"
        sessions.append(dict(calendar="DI", open=f"{d}T09:00-03:00", close=f"{d}T18:00-03:00"))
        meetings.append(dict(id=str(i), published=f"{d}T14:00-03:00", decision_pct=12 + s / 100, implied_pct=12,
                             implied_at=f"{d}T13:00-03:00", source="teste"))
        quotes += [dict(instrument="DI 1A", calendar="DI", type="rate_pct", at=f"{d}T13:55-03:00", value=12.0),
                   dict(instrument="DI 1A", calendar="DI", type="rate_pct", at=f"{d}T14:10-03:00", value=12 + m / 100)]
    return dict(minutes=30, meetings=meetings, sessions=sessions, quotes=quotes, news=[])


class Copom(unittest.TestCase):
    def test_surprise_separated_from_repricing(self):
        out = run("17", copom_case())
        clean = out["clean_windows"][0]
        # reaction = 5 + 0.5 x surprise exactly: slope 0.5 bp per bp, intercept 5 bp of repricing without surprise.
        self.assertEqual(clean["n"], 3)
        self.assertAlmostEqual(clean["mean"], 10)
        self.assertAlmostEqual(clean["mean_surprise_bp"], 10)
        self.assertAlmostEqual(clean["slope_per_bp"], .5)
        self.assertAlmostEqual(clean["intercept"], 5)
        self.assertIn("sem inferência causal", out["interpretation"])

    def test_in_session_window_and_timezone(self):
        p = copom_case()
        r = run("17", p)["reactions"][0]
        self.assertFalse(r["next_session"])
        self.assertEqual(r["window_open"], "2026-01-14T17:00:00+00:00")  # 14:00-03:00 in UTC
        q = deepcopy(p)
        q["meetings"][0]["published"] = "2026-01-14T17:00:00Z"
        self.assertEqual(run("17", q)["reactions"][0]["reaction"], r["reaction"])

    def test_closed_market_uses_next_session(self):
        p = sample("17")
        r = run("17", p)["reactions"][0]
        # Published 18:35 after the 18:00 close: the window opens at the next session (09:00-03:00 = 12:00Z).
        self.assertTrue(r["next_session"])
        self.assertEqual(r["window_open"], "2026-01-15T12:00:00+00:00")
        self.assertEqual(r["before_at"], "2026-01-14T20:59:00+00:00")

    def test_competing_news_flagged_and_excluded(self):
        p = copom_case()
        p["news"] = [dict(at="2026-02-14T14:05-03:00", title="Payroll")]
        out = run("17", p)
        flagged = [r for r in out["reactions"] if r["status"] == "eventos concorrentes"]
        self.assertEqual([r["meeting"] for r in flagged], ["2"])
        self.assertEqual(flagged[0]["other_news"], "Payroll")
        self.assertEqual(out["clean_windows"][0]["n"], 2)
        self.assertIsNone(out["clean_windows"][0]["slope_per_bp"])  # fewer than 3 clean windows

    def test_text_diff_and_limits(self):
        p = sample("17")
        changes = run("17", p)["changes"]
        self.assertTrue(any("12,25%" in c["after"] for c in changes))
        p["meetings"][0]["text"] = "x " * 150_000
        with self.assertRaisesRegex(ValueError, "previous/text"):
            run("17", p)


# ---------------------------------------------------------------- 07 rail corridors
HEADER = "Mes_Ano;Ferrovia;Mercadoria_ANTT;Estacao_Origem;UF_Origem;Estacao_Destino;UF_Destino;TU;TKU\n"


def rail_case(csv_text):
    p = sample("07")
    p.update(antt_csv=csv_text, asof="2026-04-30", rail_known="2026-03-14")
    return p


class Corridors(unittest.TestCase):
    def test_totals_by_railway(self):
        text = (HEADER + "01/2026;F1;Soja;A;MT;B;SP;1.000;750.000\n"
                "01/2026;F1;Milho;A;MT;B;SP;2.500;1.250.000\n"
                "01/2026;F2;Açúcar;C;SP;Santos;SP;400;12.000\n")
        out = run("07", rail_case(text))
        nets = {(n["month"], n["railway"]): n for n in out["networks"]}
        # F1: 1,000 + 2,500 = 3,500 t; 750,000 + 1,250,000 = 2,000,000 TKU; 2,000,000 / 3,500 = 571.43 km.
        self.assertEqual((nets[("2026-01", "F1")]["tu"], nets[("2026-01", "F1")]["tku"]), (3500, 2_000_000))
        self.assertAlmostEqual(nets[("2026-01", "F1")]["average_km"], 2_000_000 / 3500)
        self.assertEqual((nets[("2026-01", "F2")]["tu"], nets[("2026-01", "F2")]["rows"]), (400, 1))
        self.assertEqual(by(out["rail_routes"], "cargo")["Açúcar"]["destination"], "Santos/SP")

    def test_modes_never_summed(self):
        out = run("07", rail_case(HEADER + "01/2026;F1;Soja;A;MT;B;SP;1.000;750.000\n"))
        row = out["comparison"][0]
        # Rail stays rail; port tonnes and customs exports sit in their own columns.
        self.assertEqual((row["tu"], row["tku"], row["port_t"], row["export_t"]), (1000, 750000, 880, 775))

    def test_port_needs_confirmed_dated_link(self):
        p = rail_case(HEADER + "01/2026;F1;Soja;A;MT;B;SP;1.000;750.000\n")
        port = by(run("07", p)["external"], "dataset")["port_t"]
        self.assertIsNone(port["company"])  # P1 has no ownership link at all
        p["ownership"].append({"asset": "P1", "company": "PORTO", "from": "2025-01-01", "until": "",
                               "known": "2025-02-01", "evidence": "Contrato", "confirmed": False})
        self.assertIsNone(by(run("07", p)["external"], "dataset")["port_t"]["company"])
        p["ownership"][-1]["confirmed"] = True
        self.assertEqual(by(run("07", p)["external"], "dataset")["port_t"]["company"], "PORTO")
        p["ownership"][-1]["from"] = "2026-01-15"  # link starts mid-month: not attributed for January
        self.assertIsNone(by(run("07", p)["external"], "dataset")["port_t"]["company"])
        p["ownership"][-1].update(**{"from": "2025-01-01", "known": "2026-05-01"})  # known after asof
        self.assertIsNone(by(run("07", p)["external"], "dataset")["port_t"]["company"])

    def test_availability(self):
        p = rail_case(HEADER + "01/2026;F1;Soja;A;MT;B;SP;1.000;750.000\n04/2026;F1;Soja;A;MT;B;SP;1;1\n")
        p["asof"] = "2026-04-29"
        out = run("07", p)
        self.assertEqual([n["month"] for n in out["networks"]], ["2026-01"])
        self.assertEqual(out["excluded"], 1)  # April closes on 04-30, after asof 04-29
        p["rail_known"] = "2026-05-01"
        self.assertEqual(run("07", p)["networks"], [])

    def test_malformed_files(self):
        cases = {"linha 2 com 10 colunas": HEADER + "01/2026;F1;Soja;A;MT;B;SP;1.000;750.000;9\n",
                 "faltam colunas SIADE TKU": HEADER.replace(";TKU", "") + "01/2026;F1;Soja;A;MT;B;SP;1.000\n",
                 "corrompidos": HEADER + "01/2026;F1;Carv�o;A;MT;B;SP;1;1\n",
                 "TU: esperado inteiro": HEADER + "01/2026;F1;Soja;A;MT;B;SP;1,5;1\n",
                 "linha SIADE repetida": HEADER + "01/2026;F1;Soja;A;MT;B;SP;1;1\n01/2026;F1;Soja;A;MT;B;SP;1;1\n"}
        for message, text in cases.items():
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                run("07", rail_case(text))


# ---------------------------------------------------------------- 13 decision attribution
class Attribution(unittest.TestCase):
    def test_bridge_by_hand(self):
        out = run("13", sample("13"))
        books = by(out["books"], "book")
        # Day 1: 1000 in; policy 60 sh + 400 cash; ideal buys 80 @ 10 -> 200 cash.
        # Day 2: carry 0.1% and dividend 0.40 on opening shares, then delayed buys 80 @ 11, actual 75 @ 11 + 2 fee.
        # policy 400.4+24 + 60x12 = 1144.4 | ideal 200.2+32 + 80x12 = 1192.2 | delayed 1001-880 + 960 = 1081
        # gross 1001-825 + 900 = 1076 | actual 1001-825-2 + 900 = 1074
        expected = dict(policy=1144.4, ideal=1192.2, delayed=1081, gross=1076, actual=1074)
        for book, value in expected.items():
            self.assertAlmostEqual(books[book]["value"], value)
        steps = by(out["attribution"], "effect")
        self.assertAlmostEqual(steps["alocação"]["total"], 47.8)
        self.assertAlmostEqual(steps["atraso/preço"]["total"], -111.2)
        self.assertAlmostEqual(steps["quantidade/caixa"]["total"], -5)
        self.assertAlmostEqual(steps["custos"]["total"], -2)
        self.assertAlmostEqual(steps["custos"]["expenses"], -2)
        # 47.8 - 111.2 - 5 - 2 = -70.4 = 1074 - 1144.4, residual shown explicitly.
        self.assertAlmostEqual(out["difference"], -70.4)
        self.assertAlmostEqual(out["residual"], 0, places=9)
        self.assertAlmostEqual(steps["alocação"]["dividends"], 8)      # 32 - 24
        self.assertAlmostEqual(steps["alocação"]["cash_carry"], -.2)   # 0.2 - 0.4
        self.assertAlmostEqual(books["policy"]["carry"], .4)
        # Same external flows in every book.
        self.assertEqual({h["net_flows"] for h in out["history"]}, {1000})

    def test_no_current_weight_or_proxy_in_the_past(self):
        p = sample("13")
        p["policy"][0]["known"] = "2026-01-06"
        with self.assertRaisesRegex(ValueError, "policy"):
            run("13", p)
        p = sample("13")
        p["prices"][0]["ticker"] = "ETF"
        p["proxies"][0].update(until="", known="2026-01-06")  # proxy decided after the session it would fill
        with self.assertRaisesRegex(ValueError, "prices"):
            run("13", p)
        p["proxies"][0]["known"] = "2026-01-05"
        used = run("13", p)["proxies_used"][0]
        self.assertEqual((used["proxy"], used["known"]), ("ETF", "2026-01-05"))

    def test_bounds(self):
        p = sample("13")
        p["sessions"][1]["cash_return"] = 5
        with self.assertRaisesRegex(ValueError, "cash_return"):
            run("13", p)


# ---------------------------------------------------------------- 15 physical exposure
class Exposure(unittest.TestCase):
    def test_range_without_dependency(self):
        out = run("15", sample("15"))
        links = by(out["links"], "asset")
        # Terminal: 0.8 x 0.4 x 0.4 x (1-0.2) = 0.1024, x dependency 0.7 = 0.07168 (point).
        # Pátio: 1 x 0.4 x 0.8 x (1-0.5) = 0.16, no dependency -> range 0 to 0.16.
        self.assertAlmostEqual(links["Terminal"]["low"], .07168)
        self.assertAlmostEqual(links["Terminal"]["high"], .07168)
        self.assertEqual(links["Pátio"]["low"], 0)
        self.assertAlmostEqual(links["Pátio"]["high"], .16)
        for link in links.values():
            for key in ("evidence", "valid_from", "until", "known", "stake"):
                self.assertIn(key, link)
        service = out["services"][0]
        # Same service: low = max(0.07168, 0); high = min(0.4, 0.07168 + 0.16) = 0.23168, never 0.4 + 0.4.
        self.assertAlmostEqual(service["high"], .23168)
        self.assertEqual(service["estimate"], "faixa")
        self.assertEqual(out["companies"][0]["estimate"], "faixa")

    def test_point_only_with_dependency(self):
        p = sample("15")
        p["links"][1]["dependency"] = 0.5
        company = run("15", p)["companies"][0]
        # Pátio becomes 0.5 x 0.16 = 0.08; service low = max(0.07168, 0.08), high = 0.07168 + 0.08.
        self.assertEqual(company["estimate"], "ponto")
        self.assertAlmostEqual(company["low"], .08)
        self.assertAlmostEqual(company["high"], .15168)

    def test_unconfirmed_and_not_in_force(self):
        p = sample("15")
        p["links"][1]["confirmed"] = False
        p["links"].append(dict(p["links"][0], asset="Futuro", known="2026-02-01"))
        p["shocks"].append(dict(asset="Ilha", outage=1))
        out = run("15", p)
        self.assertEqual([u["asset"] for u in out["unconfirmed"]], ["Pátio"])
        self.assertAlmostEqual(out["companies"][0]["high"], .07168)
        self.assertEqual(out["links_not_in_force"], 1)
        self.assertEqual(out["shocks_without_link"], "Ilha")


# ---------------------------------------------------------------- 19 fund redemption
class Redemption(unittest.TestCase):
    def test_lag_and_inferred_split(self):
        p = sample("19")
        p["funds"][0]["date"] = "2025-12-31"
        p["holdings"][1]["inferred"] = True
        row = run("19", p)["pressure"][0]
        # Look-through path FIC (2025-12-31) -> F1 (2026-01-31): oldest date 2025-12-31, 60 days before asof.
        self.assertEqual((row["oldest_position"], row["lag_days"]), ("2025-12-31", 60))
        # Proportional 31.5 and cash-first 15, all inferred.
        self.assertAlmostEqual(row["inferred_sales"], 31.5)
        self.assertEqual(row["published_sales"], 0)
        self.assertAlmostEqual(row["inferred_cash_first"], 15)

    def test_no_double_counting(self):
        p = sample("19")
        audit = [a for a in run("19", p)["transmission"] if a["scenario"] == "proportional"]
        f1 = by(audit, "fund")["F1"]
        # F1 external NAV = 200 - 100 held by FIC; request = 100 x 10% + 25 passed from FIC = 35, not 200 x 10% + 25.
        self.assertAlmostEqual(f1["redeemed"], 35)
        self.assertAlmostEqual(f1["from_funds"], 25)

    def test_unknown_cash_upper_bound(self):
        p = sample("19")
        p["funds"][1]["cash"] = None
        audit = by([a for a in run("19", p)["transmission"] if a["scenario"] == "cash_first"], "fund")
        # Unknown cash: unmapped 200 - 180 = 20 is the maximum usable cash, and it is flagged.
        self.assertTrue(audit["F1"]["assumed_max_cash"])
        self.assertAlmostEqual(audit["F1"]["cash_used"], 20)

    def test_cycles(self):
        p = sample("19")
        p["holdings"][1]["value"] = 170
        p["holdings"].append(dict(fund="F1", asset="FIC", is_fund=True, value=10, inferred=False))
        with self.assertRaisesRegex(ValueError, "ciclo"):
            run("19", p)


# ---------------------------------------------------------------- 23 oil by stake in force
class OilStakes(unittest.TestCase):
    def test_report_transfer_case(self):
        out = run("23", sample("23"))
        jan, jul = out["monthly"]
        # 31,000 m3 x 6.28981 / 31 days = 6,289.81 boe/d; the July transfer to 50% leaves January untouched.
        self.assertAlmostEqual(jan["attributable"], 6289.81)
        self.assertAlmostEqual(jul["attributable"], 3144.905)
        self.assertAlmostEqual(jan["operated"], 6289.81)
        self.assertEqual(jul["operated"], 0)
        self.assertAlmostEqual(jan["comparable"], 3144.905)  # current 50% structure applied to January
        jan_field = out["fields"][0]
        # Capacity 8,000 with 1 of 31 days offline: 6,289.81 / (8,000 x 30/31).
        self.assertAlmostEqual(jan_field["utilization"], 6289.81 / (8000 * 30 / 31))

    def test_no_history_is_not_a_fact(self):
        p = sample("23")
        p["stakes"].pop(0)
        jan = run("23", p)["monthly"][0]
        self.assertIsNone(jan["attributable"])
        self.assertEqual((jan["historical"], jan["missing_stakes"]), ("não", 1))
        self.assertAlmostEqual(jan["comparable"], 3144.905)

    def test_recorded_exit_is_zero(self):
        p = sample("23")
        p["stakes"].pop(1)  # 100% until 2026-07-01, nothing after: the company left the field
        jan, jul = run("23", p)["monthly"]
        self.assertAlmostEqual(jan["attributable"], 6289.81)
        self.assertEqual((jul["attributable"], jul["operated"]), (0, 0))
        self.assertEqual((jan["comparable"], jul["comparable"]), (0, 0))  # not in the current structure

    def test_reconciliation_scope_and_unit(self):
        p = sample("23")
        p["reports"] = [dict(company="PETR4", month="2026-07", value=3.1, unit="mil boe/d",
                             known="2026-08-01", source="RI")]
        jul = run("23", p)["monthly"][1]
        self.assertEqual((jul["reported"], jul["report_scope"]), (3100, "attributable"))
        self.assertAlmostEqual(jul["residual"], 44.905)
        p["reports"][0].update(scope="operated", value=0)
        self.assertEqual(run("23", p)["monthly"][1]["residual"], 0)
        p["reports"][0]["unit"] = "bbl"
        with self.assertRaisesRegex(ValueError, "reports"):
            run("23", p)

    def test_strict_anp_csv(self):
        p = sample("23")
        p["anp_csv"] = "Mês/Ano;Campo;Óleo;Condensado;Gás Associado\n1/2026;A;30.000,00;;0\n1/2026;A;1.000,00;0;0\n"
        out = run("23", p)
        self.assertAlmostEqual(out["monthly"][0]["attributable"], 6289.81)  # 30,000 + 1,000 m3
        self.assertEqual(out["blank_cells"], 1)
        p["anp_csv"] = p["anp_csv"].replace("1.000,00", "mil")
        with self.assertRaisesRegex(ValueError, "linha 3"):
            run("23", p)


# ---------------------------------------------------------------- 28 custody reconciliation
STATEMENT = ("id;date;account;currency;kind;ticker;qty;price;amount\n"
             "1;05/01/2026;A;BRL;APORTE;-;0;0;1.000,00\n"
             "2;06/01/2026;A;BRL;COMPRA;ABC3;10;12,00;120,00\n"
             "3;06/01/2026;A;BRL;TAXA;-;0;0;2,50\n"
             "1;05/01/2026;B;USD;APORTE;-;0;0;300,00\n")


def statement_case(text=STATEMENT, ledger=None):
    return dict(columns="id date account currency kind ticker qty price amount", pdf_base64="",
                statement_text=text, statement=[], ledger=ledger or [])


def _pdf(content, extra=b""):
    stream = zlib.compress(content)
    return (b"%PDF-1.4\n1 0 obj\n<</Type /Page /Contents 2 0 R>>\nendobj\n2 0 obj\n<</Filter /FlateDecode>>\nstream\n"
            + stream + b"\nendstream\nendobj\n" + extra + b"%%EOF")


class Custody(unittest.TestCase):
    def test_idempotent_import(self):
        once = run("28", statement_case())
        twice = run("28", statement_case(STATEMENT + STATEMENT.split("\n", 1)[1]))
        self.assertEqual(twice["duplicate_rows"], 4)
        for key in ("balances", "differences", "unparsed", "review", "events"):
            self.assertEqual(once[key], twice[key])
        self.assertEqual(run("28", statement_case()), once)

    def test_accounts_currencies_fees(self):
        out = run("28", statement_case())
        cash = {(b["account"], b["currency"]): b["statement"] for b in out["balances"] if b["asset"] == "CASH"}
        # A/BRL: 1,000 - 10 x 12 - 2.50 fee = 877.50; B/USD stays apart: 300.
        self.assertEqual(cash, {("A", "BRL"): 877.5, ("B", "USD"): 300})
        self.assertTrue(out["review"])  # empty ledger: everything is missing there
        self.assertEqual(out["ledger_writes"], 0)

    def test_divergences_go_to_review_without_writes(self):
        ledger = [dict(id="1", date="2026-01-05", account="A", currency="BRL", kind="DEPOSIT", amount=1000),
                  dict(id="2", date="2026-01-06", account="A", currency="BRL", kind="BUY", ticker="ABC3",
                       qty=10, price=11.15, amount=-111.50000000000001),  # LEDGER REAL rounding
                  dict(id="3", date="2026-01-06", account="A", currency="BRL", kind="FEE", amount=-2.5),
                  dict(id="1", date="2026-01-05", account="B", currency="USD", kind="DEPOSIT", amount=300)]
        with patch("personalbb_worker.ledger.add", side_effect=AssertionError("write")), \
                patch("personalbb_worker.ledger.reverse", side_effect=AssertionError("write")):
            out = run("28", statement_case(ledger=ledger))
        self.assertTrue(out["review"])
        self.assertEqual(out["ledger_writes"], 0)
        self.assertEqual([(d["id"], d["status"]) for d in out["differences"]], [("2", "price, amount")])
        abc = next(b for b in out["balances"] if b["asset"] == "ABC3")
        # Cost 10 x 12 against 10 x 11.15: 8.50 to review; cash gap -120 + 111.50 = -8.50.
        self.assertAlmostEqual(abc["cost_gap"], 8.5)
        cash = next(b for b in out["balances"] if b["asset"] == "CASH" and b["account"] == "A")
        self.assertAlmostEqual(cash["gap"], -8.5)
        # No write path in the module: no ledger, store or SQL handle.
        for name in ("ledger", "store", "sqlite3", "connect"):
            self.assertNotIn(name, vars(reconcile_mod))

    def test_conflicting_duplicate_goes_to_review(self):
        text = STATEMENT + "3;06/01/2026;A;BRL;TAXA;-;0;0;9,99\n"
        out = run("28", statement_case(text))
        self.assertIn("id repetido com dados diferentes no extrato",
                      [d["status"] for d in out["differences"]])
        self.assertTrue(out["review"])

    def test_unparsed_lines_reported(self):
        text = STATEMENT + "4;31/02/2026;A;BRL;APORTE;-;0;0;1\n5;06/01/2026;A;BRL;COMPRA;ABC3;10\nTotal do período\n"
        unparsed = run("28", statement_case(text))["unparsed"]
        reasons = {u["line"]: u["reason"] for u in unparsed}
        self.assertIn("date", reasons[6])
        self.assertEqual(reasons[7], "número inesperado de colunas")
        self.assertEqual(reasons[8], "número inesperado de colunas")

    def test_snapshot_applies_at_end_of_day(self):
        rows = [dict(id="c", date="2026-01-05", account="A", currency="BRL", kind="CASH", amount=900),
                dict(id="d", date="2026-01-05", account="A", currency="BRL", kind="DEPOSIT", amount=100)]
        p = dict(statement=rows, ledger=[dict(rows[0])], statement_text="", pdf_base64="")
        cash = next(b for b in run("28", p)["balances"] if b["asset"] == "CASH")
        self.assertEqual(cash["statement"], 900)  # the end-of-day balance already includes the deposit

    def test_pdf_bombs_refused(self):
        p = statement_case("")
        p["pdf_base64"] = base64.b64encode(_pdf(b"0" * (9 * 1024 * 1024))).decode()
        with self.assertRaisesRegex(ValueError, "CSV"):
            run("28", p)
        page = b"BT (1 2026-01-05 A BRL DEPOSIT - 0 0 5) Tj ET\n" + b"%" * 4000
        many = b"3 0 obj\n<</Type /Page /Contents [" + b"2 0 R " * 3000 + b"]>>\nendobj\n"
        p["pdf_base64"] = base64.b64encode(_pdf(page, many)).decode()
        with self.assertRaisesRegex(ValueError, "CSV"):
            run("28", p)
        p["pdf_base64"] = base64.b64encode(b"%PDF-1.4\n" + b"1 0 obj\n" * 1000).decode()
        with self.assertRaisesRegex(ValueError, "CSV"):
            run("28", p)

    def test_small_pdf_reads(self):
        p = statement_case("")
        p["pdf_base64"] = base64.b64encode(_pdf(b"BT 1 0 0 1 10 700 Tm (1 2026-01-05 A BRL DEPOSIT - 0 0 5) Tj ET")).decode()
        out = run("28", p)
        self.assertEqual((out["events"], out["unparsed"]), (1, []))


# ---------------------------------------------------------------- import adapters
NOW = "2026-12-12T10:00:00+00:00"


class Imports(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(imports.net, "now_iso", return_value=NOW)
        patcher.start()
        self.addCleanup(patcher.stop)
        mode = patch.object(imports.config, "MODE", "live")
        mode.start()
        self.addCleanup(mode.stop)

    def test_ledger_requires_explicit_true(self):
        entries = [dict(id=1, trade_date="2026-01-05", account="A", ticker=None, currency="BRL", kind="DEPOSIT",
                        qty=0.0, price=0.0, amount=500.0, reverses_id=None),
                   dict(id=2, trade_date="2026-01-06", account="A", ticker="ABC3", currency="BRL", kind="BUY",
                        qty=10.0, price=11.15, amount=-111.50000000000001, reverses_id=None),
                   dict(id=3, trade_date="2026-01-07", account="A", ticker="ABC3", currency="BRL", kind="REVERSAL",
                        qty=0.0, price=0.0, amount=111.5, reverses_id=2)]
        with patch("personalbb_worker.ledger.entries", return_value=entries) as read:
            for value in (None, "true", 1, "1"):
                with self.subTest(value=value), self.assertRaisesRegex(ValueError, "Confirme"):
                    lab.import_data("28", {"confirm_ledger": value})
            read.assert_not_called()
            out = lab.import_data("28", {"confirm_ledger": True})
        self.assertEqual([e["id"] for e in out["ledger"]], ["1"])  # the reversed buy and the reversal drop out
        self.assertEqual((out["statement"], out["statement_text"], out["pdf_base64"]), ([], "", ""))
        out["statement"] = [dict(out["ledger"][0])]
        self.assertFalse(run("28", out)["review"])

    def test_rail_capture_dates_and_encoding(self):
        raw = (HEADER + "01/2026;EFC;Carvão Mineral;A;MA;B;PA;33.420;28.774.620\n").encode("latin-1")
        with patch.object(imports.net, "get_bytes", return_value=raw):
            out = lab.import_data("07", {})
        self.assertEqual((out["asof"], out["rail_known"]), ("2026-12-12", "2026-12-12"))
        self.assertIn("Carvão", out["antt_csv"])
        self.assertEqual(run("07", out)["networks"][0]["tku"], 28_774_620)
        with patch.object(imports.net, "get_bytes", side_effect=net.SourceError("ANTT SIADE", "fora do ar")):
            with self.assertRaisesRegex(ValueError, "ANTT SIADE: fonte indisponível"):
                lab.import_data("07", {})
        with patch.object(imports.net, "get_bytes", return_value=b"outra;coisa\n1;2\n"):
            with self.assertRaisesRegex(ValueError, "SIADE"):
                lab.import_data("07", {})

    def test_copom_keeps_unknown_time_blank(self):
        doc = dict(title="Copom eleva a taxa Selic para 15,00% a.a.", date="2026-06-18", published=None,
                   url="https://www.bcb.gov.br", blocks=[dict(text="Elevar para 15,00%.")])
        with patch("personalbb_worker.cbank.h_copom_doc", side_effect=[doc, LookupError("x")]):
            out = lab.import_data("17", {"meeting": "270"})
        meeting = out["meetings"][0]
        self.assertEqual((meeting["published"], meeting["decision_pct"], meeting["implied_pct"]), ("", 15.0, None))
        self.assertEqual(meeting["publication_date"], "2026-06-18")
        with patch("personalbb_worker.cbank.h_copom_doc", side_effect=LookupError("x")):
            with self.assertRaisesRegex(ValueError, "BCB Copom"):
                lab.import_data("17", {"meeting": "999"})

    def test_holdings_capture_date(self):
        res = dict(date="2026-08-31", ingested_at="2026-11-20T03:00:00+00:00", holders=[
            dict(cnpj="1", pct_pl=.05, value=50.0), dict(cnpj="2", pct_pl=None, value=10.0)])
        with patch("personalbb_worker.cvmfunds.holders", return_value=res):
            out = lab.import_data("19", {"ticker": "ABC3", "redemption": .2})
        self.assertEqual(out["funds"], [dict(fund="1", nav=1000.0, cash=None, redemption=.2, date="2026-08-31",
                                             known="2026-11-20")])
        self.assertEqual(run("19", out)["pressure"][0]["proportional"], 10)  # 50 x 20%

    def test_forecast_availability_is_capture_time(self):
        res = dict(open=dict(end="2026-12-31", estimate_adj=.08, consensus=.06), kpi=dict(id="revenue"),
                   metric=dict(id="sm_modeled"))
        with patch("personalbb_worker.altd.h_kpi", return_value=res):
            out = lab.import_data("04", {"ticker": "ABC3"})
        obs = out["observations"][0]
        self.assertEqual((obs["cutoff"], obs["consensus_at"], out["signals"][0]["available"]), (NOW, NOW, NOW))
        with patch("personalbb_worker.altd.h_kpi", return_value=dict(open=dict(estimate_adj=.1))):
            with self.assertRaisesRegex(ValueError, "formato inesperado"):
                lab.import_data("04", {"ticker": "ABC3"})

    def test_production_has_no_history(self):
        with patch.object(imports.anp_prod, "parse_concessionarios", return_value={"A": {"PETR4": .5}}), \
                patch.object(imports.anp_prod, "_discover_csv_urls",
                             return_value=["https://www.gov.br/anp/pm/2026-01.csv"]), \
                patch.object(imports.anp_prod, "parse_production_csv", return_value={"202601": {"A": [31000.0, 0.0]}}), \
                patch.object(imports.net, "get_bytes", return_value=b""), \
                patch.object(imports.anp_prod, "PRODUCERS", {"PETR4": {}}):
            out = lab.import_data("23", {"ticker": "PETR4", "year": "2026"})
        self.assertEqual(out["stakes"][0]["from"], "2026-12-12")
        jan = run("23", out)["monthly"][0]
        self.assertIsNone(jan["attributable"])          # current registry is not a historical stake
        self.assertAlmostEqual(jan["comparable"], 3144.905)

    def test_fixtures_and_bad_tool(self):
        with patch.object(imports.config, "MODE", "fixtures"), self.assertRaisesRegex(ValueError, "conectado"):
            lab.import_data("07", {})
        with self.assertRaises(ValueError):
            lab.import_data("13", {})


# ---------------------------------------------------------------- robustness
class Robustness(unittest.TestCase):
    BAD = (None, "", "abc", [], {}, True, float("nan"), float("inf"), 1e308, -1, "2026-13-45")

    def test_every_field_fails_cleanly(self):
        def walk(obj, path=()):
            items = obj.items() if isinstance(obj, dict) else enumerate(obj) if isinstance(obj, list) else ()
            for k, v in items:
                yield path + (k,)
                yield from walk(v, path + (k,))

        for tool in lab.TOOLS:
            base = sample(tool)
            for path in list(walk(base)):
                for value in self.BAD + ("<del>",):
                    data = deepcopy(base)
                    target = data
                    for k in path[:-1]:
                        target = target[k]
                    if value == "<del>":
                        target.pop(path[-1])
                    else:
                        target[path[-1]] = value
                    try:
                        run(tool, data)
                    except ValueError as exc:
                        self.assertTrue(str(exc) and "Out of range" not in str(exc), (tool, path, value))
                    except Exception as exc:  # noqa: BLE001
                        self.fail(f"{tool} {path}={value!r}: {type(exc).__name__}: {exc}")

    def test_overflow_is_a_value_error(self):
        p = sample("04")
        p["signals"][0].update(value=1e18, weight=1e18)
        p["observations"][0]["baseline"] = -1e18
        out = run("04", p)  # large but finite
        self.assertTrue(out["forecasts"])
        with self.assertRaises(ValueError):
            lab.TOOLS["13"]["run"]("not a dict")


if __name__ == "__main__":
    unittest.main()
