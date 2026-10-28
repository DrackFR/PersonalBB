"""PIT shares / universe (pitshares): composição do capital parsing with versions and DT_RECEB gating, shares_asof
edge cases, TTM income, class-level market cap, universe_asof with a delisted name and coverage (offline)."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from datetime import date, timedelta

from personalbb_worker import pitshares as P
from personalbb_worker import store

COT = "B3 COTAHIST (manual)"


def reset():
    conn = P.db()
    for t in ("pit_shares", "pit_fund", "pit_company", "pit_listing", "pit_loaded"):
        conn.execute(f"DELETE FROM {t}")
    conn.execute("DELETE FROM price_bar WHERE ticker IN ('OLDC3', 'SURV3', 'ZZZZ3', 'ZZZZ11', 'SPLT3')")
    conn.commit()
    P._bump()


def share_row(cd, doc, dt_refer, versao, dt_receb, on, pn=0.0, tes_on=0.0, tes_pn=0.0, cnpj=None):
    return {"cd_cvm": cd, "cnpj": cnpj or f"CNPJ{cd}", "doc": doc, "dt_refer": dt_refer, "versao": versao, "dt_receb": dt_receb,
            "qt_on": on, "qt_pn": pn, "qt_total": on + pn, "tes_on": tes_on, "tes_pn": tes_pn, "tes_total": tes_on + tes_pn}


def fund_row(cd, doc, dt_refer, dt_receb, equity=None, ni=None, ni_start=None, versao=1):
    P.db().execute("INSERT OR REPLACE INTO pit_fund VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                   (cd, doc, dt_refer, versao, dt_receb, "con", equity, equity, ni, ni, ni_start, "t"))


def listing(cnpj, cd, year, kind, ticker="", start=None, end=None, unit=None):
    P.db().execute("INSERT OR REPLACE INTO pit_listing VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   (cnpj, cd, year, kind, "", ticker, start, end, unit[0] if unit else None, unit[1] if unit else None, f"Co {cd}"))


def company(cd, cnpj, reg, cancel=None, name=None):
    P.db().execute("INSERT OR REPLACE INTO pit_company VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   (cd, cnpj, name or f"Company {cd}", name or f"Co {cd}", reg, cancel, "", "ATIVO" if not cancel else "CANCELADA",
                    "BOLSA", "Categoria A", ""))


def bars(ticker, dates, close, volume=1e6, isin="", source=COT):
    P.db().executemany("INSERT OR REPLACE INTO price_bar VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       [(ticker, d, c, c, c, c, volume, 10, isin, source, "t") for d, c in zip(dates, close if isinstance(close, list) else [close] * len(dates))])


def bdays(start: str, end: str) -> list[str]:
    d, e, out = date.fromisoformat(start), date.fromisoformat(end), []
    while d <= e:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


class ParseTest(unittest.TestCase):
    def test_composicao_versions_join_index(self):
        index = P.parse_index([
            {"CNPJ_CIA": "11.111.111/0001-11", "DT_REFER": "2024-03-31", "VERSAO": "1", "CD_CVM": "009512", "DT_RECEB": "2024-05-10"},
            {"CNPJ_CIA": "11.111.111/0001-11", "DT_REFER": "2024-03-31", "VERSAO": "2", "CD_CVM": "009512", "DT_RECEB": "2024-07-01"},
        ])
        rows = [
            {"CNPJ_CIA": "11.111.111/0001-11", "DT_REFER": "2024-03-31", "VERSAO": "1", "QT_ACAO_ORDIN_CAP_INTEGR": "700",
             "QT_ACAO_PREF_CAP_INTEGR": "300", "QT_ACAO_TOTAL_CAP_INTEGR": "1000", "QT_ACAO_ORDIN_TESOURO": "10",
             "QT_ACAO_PREF_TESOURO": "5", "QT_ACAO_TOTAL_TESOURO": "15"},
            {"CNPJ_CIA": "11.111.111/0001-11", "DT_REFER": "2024-03-31", "VERSAO": "2", "QT_ACAO_ORDIN_CAP_INTEGR": "700",
             "QT_ACAO_PREF_CAP_INTEGR": "400", "QT_ACAO_TOTAL_CAP_INTEGR": "", "QT_ACAO_ORDIN_TESOURO": "0",
             "QT_ACAO_PREF_TESOURO": "0", "QT_ACAO_TOTAL_TESOURO": "0"},
            {"CNPJ_CIA": "99.999.999/0001-99", "DT_REFER": "2024-03-31", "VERSAO": "1", "QT_ACAO_ORDIN_CAP_INTEGR": "5",
             "QT_ACAO_PREF_CAP_INTEGR": "0", "QT_ACAO_TOTAL_CAP_INTEGR": "5"},          # not in the index: no receipt date
        ]
        out = P.parse_composicao(rows, index, "ITR")
        self.assertEqual(len(out), 2)
        v1, v2 = sorted(out, key=lambda r: r["versao"])
        self.assertEqual((v1["cd_cvm"], v1["dt_receb"], v1["qt_total"], v1["tes_total"]), ("9512", "2024-05-10", 1000, 15))
        self.assertEqual((v2["dt_receb"], v2["qt_total"]), ("2024-07-01", 1100))          # total from ON + PN

    def test_dt_receb_gating_per_version(self):
        reset()
        idx = P.parse_index([{"CNPJ_CIA": "A", "DT_REFER": "2024-03-31", "VERSAO": v, "CD_CVM": "1", "DT_RECEB": r}
                             for v, r in (("1", "2024-05-10"), ("2", "2024-07-01"))])
        rows = [{"CNPJ_CIA": "A", "DT_REFER": "2024-03-31", "VERSAO": v, "QT_ACAO_ORDIN_CAP_INTEGR": q,
                 "QT_ACAO_PREF_CAP_INTEGR": "0", "QT_ACAO_TOTAL_CAP_INTEGR": q} for v, q in (("1", "1000000"), ("2", "1200000"))]
        P.store_shares(P.parse_composicao(rows, idx, "ITR"))
        P.store_shares([share_row("1", "DFP", "2023-12-31", 1, "2024-02-20", 900000)])
        P._bump()
        p = P.pit()
        self.assertEqual(p.shares_asof("1", "2024-02-19"), None)                       # nothing received yet
        self.assertEqual(p.shares_asof("1", "2024-02-20")["outstanding"], 900000)       # the DFP from its receipt day
        self.assertEqual(p.shares_asof("1", "2024-05-09")["dt_refer"], "2023-12-31")    # Q1 not received yet
        s = p.shares_asof("1", "2024-06-01")
        self.assertEqual((s["versao"], s["outstanding"]), (1, 1000000))                 # v1 only: v2 arrives later
        s = p.shares_asof("1", "2024-07-01")
        self.assertEqual((s["versao"], s["outstanding"]), (2, 1200000))                 # the restatement from its DT_RECEB

    def test_fca_and_units(self):
        idx = {("C1", "2024-01-01", 1): ("123", "2024-02-01")}
        rows = [
            {"CNPJ_Companhia": "C1", "Versao": "1", "Valor_Mobiliario": "Ações Ordinárias", "Mercado": "Bolsa",
             "Codigo_Negociacao": "abcd03", "Data_Inicio_Negociacao": "2018-05-14", "Data_Inicio_Listagem": "1977-07-20",
             "Data_Fim_Negociacao": "", "Nome_Empresarial": "ABCD SA"},
            {"CNPJ_Companhia": "C1", "Versao": "1", "Valor_Mobiliario": "Ações Preferenciais", "Mercado": "Bolsa",
             "Sigla_Classe_Acao_Preferencial": "PNA", "Codigo_Negociacao": "ABCD5", "Data_Inicio_Negociacao": "2001-01-02"},
            {"CNPJ_Companhia": "C1", "Versao": "1", "Valor_Mobiliario": "Units", "Mercado": "Bolsa", "Codigo_Negociacao": "ABCD11",
             "Composicao_BDR_Unit": "1 ação ordinária e 4 ações preferenciais"},
            {"CNPJ_Companhia": "C1", "Versao": "1", "Valor_Mobiliario": "Debêntures", "Mercado": "Balcão Organizado"},
            {"CNPJ_Companhia": "C1", "Versao": "0", "Valor_Mobiliario": "Ações Ordinárias", "Mercado": "Bolsa", "Codigo_Negociacao": "OLD3"},
        ]
        out = {r["ticker"]: r for r in P.parse_fca(rows, idx, 2024)}
        self.assertEqual(set(out), {"ABCD3", "ABCD5", "ABCD11"})                         # old version and debentures dropped
        self.assertEqual((out["ABCD3"]["kind"], out["ABCD3"]["start"], out["ABCD3"]["cd_cvm"]), ("ON", "1977-07-20", "123"))
        self.assertEqual((out["ABCD5"]["kind"], out["ABCD5"]["pn_class"]), ("PN", "PNA"))
        self.assertEqual((out["ABCD11"]["unit_on"], out["ABCD11"]["unit_pn"]), (1.0, 4.0))
        self.assertEqual(P.parse_unit("1 ON / 2 PN"), (1.0, 2.0))
        self.assertEqual(P.parse_unit("2 ações preferenciais e 1 ação ordinária"), (1.0, 2.0))
        self.assertIsNone(P.parse_unit("N/A"))
        self.assertEqual(P.norm_ticker("bsli04"), "BSLI4")
        self.assertIsNone(P.norm_ticker("000000"))

    def test_statements_equity_parent_and_ytd_income(self):
        def row(code, desc, v, ini="", fim="2024-06-30", scale="MIL", ordem="ÚLTIMO"):
            return {"CD_CVM": "000042", "DT_REFER": "2024-06-30", "VERSAO": "1", "ESCALA_MOEDA": scale, "ORDEM_EXERC": ordem,
                    "DT_INI_EXERC": ini, "DT_FIM_EXERC": fim, "CD_CONTA": code, "DS_CONTA": desc, "VL_CONTA": str(v)}
        bpp = [row("2.01", "Passivo Circulante", 50), row("2.03", "Patrimônio Líquido Consolidado", 1000),
               row("2.03.01", "Capital Social Realizado", 800), row("2.03.09", "Participação dos Acionistas Não Controladores", 100),
               row("2.03", "Patrimônio Líquido Consolidado", 900, ordem="PENÚLTIMO")]
        eq = P.parse_statement_rows(bpp, "BPP")[("42", "2024-06-30", 1)]
        self.assertEqual((eq["equity"], eq["equity_parent"]), (1_000_000, 900_000))
        dre = [row("3.09", "Lucro/Prejuízo antes dos tributos", 99, "2024-01-01"),
               row("3.11", "Lucro/Prejuízo Consolidado do Período", 30, "2024-04-01"),
               row("3.11", "Lucro/Prejuízo Consolidado do Período", 50, "2024-01-01"),
               row("3.11.01", "Atribuído a Sócios da Empresa Controladora", 45, "2024-01-01"),
               row("3.11.02", "Atribuído a Sócios Não Controladores", 5, "2024-01-01"),
               row("3.99", "Lucro por Ação - (Reais / Ação)", 1, "2024-01-01")]
        ni = P.parse_statement_rows(dre, "DRE")[("42", "2024-06-30", 1)]
        self.assertEqual((ni["ni"], ni["ni_parent"], ni["ni_start"]), (50_000, 45_000, "2024-01-01"))   # year to date
        bank = [row("2.07", "Patrimônio Líquido Consolidado", 500, scale="UNIDADE"),
                row("2.07.01", "Patrimônio Líquido Atribuído ao Controlador", 480, scale="UNIDADE")]
        self.assertEqual(P.parse_statement_rows(bank, "BPP")[("42", "2024-06-30", 1)]["equity_parent"], 480)


class SharesAsofTest(unittest.TestCase):
    def setUp(self):
        reset()

    def test_edge_cases(self):
        P.store_shares([
            share_row("7", "ITR", "2022-03-31", 1, "2022-05-10", 1000, 500, tes_on=10, tes_pn=20),
            share_row("8", "ITR", "2024-03-31", 1, "2024-05-10", 5_000_000_000),            # units
            share_row("8", "ITR", "2024-06-30", 1, "2024-08-10", 5_000_000),                # same count filed in thousands
            share_row("9", "FRE", "2019-05-02", 3, "2019-05-02", 2_000_000),
            share_row("9", "ITR", "2019-09-30", 1, "2019-11-01", 2_100_000),
            share_row("9", "FRE", "2020-03-20", 4, "2020-03-20", 2_500_000),
            share_row("9", "FRE", "2020-06-15", 5, "2020-06-15", 2_600_000),
        ])
        P._bump()
        p = P.pit()
        s = p.shares_asof("7", "2022-06-01")
        self.assertEqual((s["out_on"], s["out_pn"], s["outstanding"], s["treasury"]), (990, 480, 1470, 30))
        self.assertIsNone(p.shares_asof("7", "2023-12-01"))                             # > 550 days old: stale
        self.assertIsNone(p.shares_asof("404", "2024-01-01"))                           # unknown company
        s = p.shares_asof("8", "2024-09-01")
        self.assertEqual((s["outstanding"], s["scale"]), (5_000_000_000, 1000))         # thousands → units
        self.assertEqual(p.shares_asof("9", "2020-01-10")["doc"], "ITR")               # ITR newer than FRE 2019
        s = p.shares_asof("9", "2020-03-21")
        self.assertEqual((s["doc"], s["outstanding"]), ("ITR", 2_100_000))             # FRE < 200 days newer: ITR kept
        s = p.shares_asof("9", "2020-06-15")
        self.assertEqual((s["doc"], s["outstanding"]), ("FRE", 2_600_000))             # 259 days newer: the FRE snapshot

    def test_fre_bridges_years_without_composicao(self):
        P.store_shares([share_row("9", "FRE", "2016-05-02", 3, "2016-05-02", 2_000_000),
                        share_row("9", "FRE", "2017-05-02", 5, "2017-05-02", 3_000_000)])
        P._bump()
        p = P.pit()
        self.assertEqual(p.shares_asof("9", "2016-12-31")["outstanding"], 2_000_000)
        self.assertEqual(p.shares_asof("9", "2017-05-02")["outstanding"], 3_000_000)
        self.assertIsNone(p.shares_asof("9", "2016-05-01"))

    def test_ticker_class_and_market_cap(self):
        listing("C7", "7", 2024, "ON", "ABCD3", "2000-01-01")
        listing("C7", "7", 2024, "PN", "ABCD4", "2000-01-01")
        listing("C7", "7", 2024, "UNIT", "ABCD11", "2010-01-01", unit=(1, 2))
        P.store_shares([share_row("7", "ITR", "2024-03-31", 1, "2024-05-10", 1000, 2000)])
        fund_row("7", "ITR", "2024-03-31", "2024-05-10", equity=30000)
        P._bump()
        p = P.pit()
        self.assertEqual(p.cd_of("ABCD4"), "7")
        prices = {"ABCD3": (10.0, [("2024-06-14", 2.0)], False), "ABCD4": (8.0, [], False)}
        mc = p.market_cap("7", "2024-06-01", "2024-06-03", prices.get)
        # The 2:1 split of ON after the filing: brapi closes are in post-split units → shares × 2.
        self.assertAlmostEqual(mc["value"], 1000 * 2 * 10.0 + 2000 * 8.0)
        self.assertEqual(mc["approx"], [])
        mc = p.market_cap("7", "2024-06-01", "2024-06-03", {"ABCD3": (10.0, [], False)}.get)
        self.assertAlmostEqual(mc["value"], 3000 * 10.0)                                # PN borrows the ON price
        self.assertEqual(mc["approx"], ["PN ≈ ON"])
        mc = p.market_cap("7", "2024-06-01", "2024-06-03", {"ABCD11": (30.0, [], False)}.get)
        self.assertAlmostEqual(mc["value"], 3000 * 10.0)                                # unit ÷ 3 shares
        sig = p.signals("7", "2024-06-01", "2024-06-03", {"ABCD3": (10.0, [], False)}.get)
        self.assertAlmostEqual(sig["bp"], 30000 / 30000.0)
        # Raw COTAHIST closes: only splits before the price day count.
        raw = {"ABCD3": (5.0, [("2024-04-30", 2.0), ("2024-09-30", 2.0)], True)}.get
        self.assertAlmostEqual(p.market_cap("7", "2024-06-01", "2024-06-03", raw)["value"], 3000 * 2 * 5.0)

    def test_ttm_income(self):
        fund_row("5", "DFP", "2023-12-31", "2024-03-01", equity=100, ni=120, ni_start="2023-01-01")
        fund_row("5", "ITR", "2023-06-30", "2023-08-10", equity=90, ni=50, ni_start="2023-01-01")
        fund_row("5", "ITR", "2024-06-30", "2024-08-10", equity=110, ni=70, ni_start="2024-01-01")
        fund_row("5", "ITR", "2024-09-30", "2025-09-01", equity=120, ni=99, ni_start="2024-01-01")   # filed a year late
        P._bump()
        p = P.pit()
        self.assertEqual(p.ttm_asof("5", "2024-08-09")["value"], 120)                   # annual (Q2 not received yet)
        t = p.ttm_asof("5", "2024-08-10")
        self.assertEqual((t["value"], t["basis"]), (70 + 120 - 50, "12m"))
        self.assertEqual(p.ttm_asof("5", "2024-12-31")["value"], 140)                   # the late Q3 is not used
        self.assertEqual(p.book_asof("5", "2024-12-31")["value"], 110)
        self.assertIsNone(p.book_asof("5", "2023-08-09"))


class UniverseTest(unittest.TestCase):
    def setUp(self):
        reset()
        # Survivor (listed throughout; ticker known from the 2018+ FCA), a name delisted in 2019 (ticker in the 2018 FCA,
        # COTAHIST bars imported), one gone in 2017 (pre-2018 FCA: no ticker) and an unlisted debt issuer.
        company("1", "S1", "1990-01-01")
        company("2", "S2", "2005-01-01", cancel="2019-06-28")
        company("3", "S3", "2000-01-01", cancel="2017-03-01")
        company("4", "S4", "2000-01-01")
        for y in (2016, 2017, 2018, 2019):
            listing("S1", "1", y, "ON", "SURV3" if y >= 2018 else "", "1990-01-02")
        for y in (2016, 2017, 2018):
            listing("S2", "2", y, "ON", "OLDC3" if y >= 2018 else "", "2005-03-01")
        listing("S3", "3", 2016, "ON", "", "2000-02-01")
        listing("S3", "3", 2017, "ON", "", "2000-02-01", end="2017-02-20")
        days = bdays("2018-06-01", "2019-06-28")
        bars("OLDC3", days, 4.0, volume=3e6, isin="BROLDCACNOR1")
        bars("SURV3", days, 10.0, volume=1e6, isin="BRSURVACNOR5")
        bars("ZZZZ3", days, 1.0, volume=5e5, isin="BRZZZZACNOR0")           # unmapped root: orphan
        bars("ZZZZ11", days, 100.0, volume=9e9, isin="BRZZZZCTF001")        # a fund: not a stock
        bars("SURV3", ["2019-01-02"], 10.0, volume=1e12, isin="BRSURVACNOR5")  # after the date: must not count
        P._bump()

    def test_delisted_member_and_coverage(self):
        u = P.universe_asof("2018-12-28")
        self.assertEqual(u["members"], 2)                                           # S1, S2 (S3 left in 2017)
        self.assertEqual(u["orphans"], 1)
        self.assertEqual(u["priced"], 3)
        self.assertEqual([r["ticker"] for r in u["rows"]], ["OLDC3", "SURV3", "ZZZZ3"])   # by traded value to the date
        self.assertTrue(next(r for r in u["rows"] if r["ticker"] == "ZZZZ3")["orphan"])
        self.assertEqual(u["missing"], [])
        u = P.universe_asof("2019-07-15")
        self.assertEqual(u["members"], 1)                                           # OLDC3 cancelled 2019-06-28
        self.assertEqual([r["ticker"] for r in u["rows"]], [])                      # no bars in the 10 days to the date
        self.assertEqual(len(u["missing"]), 1)
        u = P.universe_asof("2016-12-30", n=10)
        self.assertEqual(u["members"], 3)
        self.assertEqual(u["priced"], 0)
        names = {m["cd_cvm"]: m for m in u["missing"]}
        self.assertEqual(names["3"]["tickers"], [])                                 # left before 2018: no ticker known
        self.assertEqual(names["1"]["tickers"], ["SURV3"])                          # code reported later, used back to its start
        self.assertIn(2016, P.suggest_years("2016-01-01", "2016-12-31"))

    def test_series_prices_count(self):
        dates = bdays("2018-06-01", "2018-12-28")
        s = {"dates": dates, "close": [1.0] * len(dates)}
        u = P.universe_asof("2018-12-28", n=1, series={"SURV3": s}, min_traded=0)
        self.assertEqual(u["rows"][0]["ticker"], "OLDC3")
        self.assertEqual(u["eligible"], 3)
        u = P.universe_asof("2018-12-28", min_traded=2e6)                            # mean R$ traded per session
        self.assertEqual([r["ticker"] for r in u["rows"]], ["OLDC3"])


class TradedTest(unittest.TestCase):
    def test_brapi_raw_volume_restated_by_later_events(self):
        reset()
        # brapi: closes restated to current shares (a 2:1 split after 2024-04-15), volumes as traded that day.
        bars("SPLT3", ["2024-04-12", "2024-04-15"], 5.0, volume=100, source="brapi")
        bars("SPLT3", ["2024-04-16", "2024-04-17"], 5.0, volume=200, source="brapi")
        tr = P.Traded(["SPLT3"], {"SPLT3": [("2024-04-15", 2.0)]})
        self.assertEqual(tr.window("SPLT3", "2024-04-01", "2024-04-15"), (2000.0, 2, "2024-04-15"))   # 10 × 100 each day
        self.assertEqual(tr.window("SPLT3", "2024-04-15", "2024-04-30"), (2000.0, 2, "2024-04-17"))   # 5 × 200 each day
        bars("SPLT3", ["2024-04-16"], 7.0, volume=1500.0)                                                # COTAHIST: R$ volume wins
        tr = P.Traded(["SPLT3"], {"SPLT3": [("2024-04-15", 2.0)]})
        self.assertEqual(tr.window("SPLT3", "2024-04-15", "2024-04-16")[0], 1500.0)
        P.db().execute("DELETE FROM price_bar WHERE ticker='SPLT3'")
        P.db().commit()

    def test_stale_fca_end_ignored_when_still_reported(self):
        reset()
        company("6", "C6", "2000-01-01")
        for y in (2019, 2020, 2021, 2022):
            listing("C6", "6", y, "ON", "CEAX3", "2019-10-24", end="2019-10-28")
        P._bump()
        p = P.pit()
        self.assertEqual([e["ticker"] for e in p.tickers_of("6", "2021-06-30")], ["CEAX3"])
        self.assertIn("6", p.members("2021-06-30"))


class DespikeTest(unittest.TestCase):
    def test_reverse_split_neutralised(self):
        ds = ["2020-01-02", "2020-01-03", "2020-01-06", "2020-01-07"]
        idx, ev = P.despike(ds, [1.0, 1.1, 11.0, 11.55])
        self.assertAlmostEqual(idx[-1], 1.1 * 1.05)
        self.assertEqual(ev, [("2020-01-03", 0.1)])
        idx, ev = P.despike(ds, [10.0, 6.0, 6.3, 6.3])                               # −40%: a real move, kept
        self.assertAlmostEqual(idx[1], 0.6)
        self.assertEqual(ev, [])


if __name__ == "__main__":
    unittest.main()
