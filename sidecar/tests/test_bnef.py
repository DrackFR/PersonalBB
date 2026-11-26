"""BNEF: OWID / Ember / ONS / CCEE / ANEEL / EIA parsers on rows captured from the live files of 2026-11-25, the theme
classifier, research filters over a fake BI handler, the tables and the background job; all offline."""

import _isolation  # noqa: F401

import io
import json
import time
import unittest
import zipfile
from datetime import date
from unittest import mock

from personalbb_worker import bi_feed, bnef as B, config
from personalbb_worker.net import SourceError
from personalbb_worker.sources import aneel, ccee, eia_outlook as E, ember, ons_power as O, owid

OWID_CSV = """Entity,Code,Year,Share of new cars that are electric
Brazil,BRA,2024,6.4
Brazil,BRA,2025,9
World,OWID_WRL,2024,22
World,OWID_WRL,2025,25
Africa,,2025,1
""".encode()
OWID_STACK = """Entity,Code,Year,Other renewables,Bioenergy,Solar,Wind,Hydropower,Nuclear,Gas,Oil,Coal
Brazil,BRA,2024,0,54.1,74.2,107.65,417.1,15.73,46.8,12.2,17.9
Brazil,BRA,2025,0,55.12,88.64,117.58,388.63,15.87,54.85,12.65,17.19
""".encode()
OWID_META = json.dumps({"chart": {"title": "Share of new cars sold that are electric", "subtitle": "x", "citation": "International Energy Agency. Global EV Outlook 2026."},
                        "columns": {"a": {"lastUpdated": "2026-06-15", "citationShort": "y"}}}).encode()
EAR = b"""id_subsistema;nom_subsistema;ear_data;ear_max_subsistema;ear_verif_subsistema_mwmes;ear_verif_subsistema_percentual
NE;NORDESTE;2026-01-01;51616.053;23936.509;46.3742
N ;NORTE;2026-01-01;15596.595;8530.426;54.6942
S ;SUL;2026-01-01;20000;10000;50.0
SE;SUDESTE;2026-01-01;200000;90000;45.0
S ;SUL;2026-11-24;19907.678;16382.552;82.2926
"""
CMO = b"""id_subsistema;nom_subsistema;din_instante;val_cmomediasemanal;val_cmoleve;val_cmomedia;val_cmopesada
N;NORTE;2026-01-02;289.25;289.25;289.25;289.25
SE;SUDESTE;2026-11-27;9.20;8.75;9.37;9.76
"""
BAL_HEAD = "id_subsistema;nom_subsistema;din_instante;val_gerhidraulica;val_gertermica;val_gereolica;val_gersolar;val_carga;val_intercambio\n"
COFF = ("id_subsistema;nom_subsistema;id_estado;nom_estado;nom_usina;id_ons;ceg;din_instante;val_geracao;val_geracaolimitada;val_disponibilidade;"
        "val_geracaoreferencia;val_geracaoreferenciafinal;cod_razaorestricao;cod_origemrestricao;dsc_restricao;id_pontoconexao;nom_pontoconexao;"
        "nom_agenteoperador;val_geracaonaorealizadaapurada;num_minutos_rel;num_minutos_cnf;num_minutos_ene;num_minutos_restricao\n"
        "N;Norte;MA;Maranhão;Conj. Paulino Neves;CJU_MAPLN;-;2026-10-01 00:00:00;403.784;;406.0;426.048;;;;;MAMR--500-A;MIRANDA II500kVA;SIMM;;;;;\n"
        "NE;Nordeste;BA;Bahia;Conj. Araçás;CJU_BAARA;-;2026-10-01 08:30:00;55.529;53.633;151.8;106.673;106.673;CNF;SIS;Controle do fluxo: FNESE;BAIGD-230-B;IGAPORA II;AUREN;51.144;0;17;13;30\n"
        "NE;Nordeste;BA;Bahia;Conj. Araçás;CJU_BAARA;-;2026-10-01 09:00:00;35.023;35.0;151.8;115.726;115.726;ENE;SIS;x;BAIGD-230-B;IGAPORA II;AUREN;80.703;0;30;0;30\n").encode()
SIGA = "\r\n".join([
    '"DatGeracaoConjuntoDados";"NomEmpreendimento";"SigUFPrincipal";"SigTipoGeracao";"DscFaseUsina";"DscOrigemCombustivel";"DatEntradaOperacao";"MdaPotenciaOutorgadaKw";"MdaPotenciaFiscalizadaKw"',
    '"2026-11-01";"E";"MG";"PCH";"Operação";"Hídrica";"1953-11-20";"1400,00";"1400"',
    '"2026-11-01";"W";"BA";"EOL";"Construção não iniciada";"Eólica";"";"30000,00";",00"',
    '"2026-11-01";"S";"BA";"UFV";"Operação";"Solar";"2025-01-20";"50000,00";"48000,00"',
    '"2026-11-01";"B";"SP";"UTE";"Operação";"Biomassa";"2010-01-01";"20000,00";"20000,00"',
    '"2026-11-01";"X";"SP";"UTE";"Revogada";"Fóssil";"";"1,00";"1,00"'])


def xlsx(sheets: dict[str, list[list]]) -> bytes:
    """A minimal workbook (shared strings + numbers), laid out as Excel writes it."""
    sst: list[str] = []
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        parts, rels = [], []
        for i, (name, rows) in enumerate(sheets.items(), 1):
            parts.append(f'<sheet name="{name}" sheetId="{i}" r:id="rId{i}"/>')
            rels.append(f'<Relationship Id="rId{i}" Type="t" Target="worksheets/sheet{i}.xml"/>')
            xml = []
            for r, row in enumerate(rows, 1):
                cells = []
                for c, v in enumerate(row):
                    if v is None:
                        continue
                    col = chr(65 + c) if c < 26 else "A" + chr(65 + c - 26)
                    if isinstance(v, str):
                        if v not in sst:
                            sst.append(v)
                        cells.append(f'<c r="{col}{r}" t="s"><v>{sst.index(v)}</v></c>')
                    else:
                        cells.append(f'<c r="{col}{r}" s="4"><v>{v}</v></c>')
                xml.append(f'<row r="{r}" spans="1:9">{"".join(cells)}</row>')
            z.writestr(f"xl/worksheets/sheet{i}.xml", f"<worksheet><sheetData>{''.join(xml)}</sheetData></worksheet>")
        z.writestr("xl/workbook.xml", f"<workbook><sheets>{''.join(parts)}</sheets></workbook>")
        z.writestr("xl/_rels/workbook.xml.rels", f"<Relationships>{''.join(rels)}</Relationships>")
        z.writestr("xl/sharedStrings.xml", "<sst>" + "".join(f"<si><t xml:space=\"preserve\">{s.replace('&', '&amp;')}</t></si>" for s in sst) + "</sst>")
    return buf.getvalue()


MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
STEO = xlsx({
    "Dates": [["Forecast Month -", None, None, "November 2026"], ["Last Historical Month--- ", None, None, 202610.0]],
    "1tab": [["Table of Contents", "Table 1.  U.S. Energy Markets Summary "], [None, "EIA"], ["Forecast date:", None, 2026.0] + [None] * 11 + [2027.0],
             ["Thursday, November 5, 2026", None] + MONTHS + MONTHS, ["COPRPUS", "(million barrels per day)"] + [13.0 + i / 10 for i in range(24)]],
})
AEO8 = xlsx({"cb2026.d021826b": [
    [None, "cb2026.d021826b"], [], [None, None, "Report", "Annual Energy Outlook 2026"], [None, None, "Scenario", "cb2026", None, "Counterfactual Baseline"],
    [None, None, "Release Date", None, "April 2026"], [None, " Supply, Disposition"] + [float(2025 + i) for i in range(12)] + ["2025-2050"],
    ["ESD000:ga_TotalElectric", "Total Net Electricity Generation"] + [4517.5 + 10 * i for i in range(12)]]})


class Sources(unittest.TestCase):
    def test_owid_csv_and_meta(self):
        d = owid.parse(OWID_CSV)
        self.assertEqual(d["columns"], ["Share of new cars that are electric"])
        self.assertEqual(d["rows"]["BRA"], {2024: [6.4], 2025: [9.0]})
        self.assertNotIn("", d["rows"])
        m = owid.parse_meta(OWID_META)
        self.assertEqual((m["citation"], m["updated"]), ("International Energy Agency. Global EV Outlook 2026.", "2026-06-15"))
        with self.assertRaises(SourceError):
            owid.parse(b"<!doctype html>")
        with self.assertRaises(SourceError):
            owid.parse(b"Entity,Code,Year,x\nBrazil,BRA,2025,abc\n")

    def test_owid_registry(self):
        for slug, (topic, pt, en, unit, digits, factor) in owid.CHARTS.items():
            self.assertIn(topic, owid.TOPICS, slug)
            self.assertTrue(pt and en and len(unit) == 2 and factor > 0 and 0 <= digits <= 3, slug)
            self.assertIn("tab=chart", owid.url(slug))

    def test_ember(self):
        g = ember.reduce_generation(b"""Area,ISO 3 code,Date,Area type,Electricity source,Is aggregated source,Generation (TWh)
Brazil,BRA,2026-08-01,Country or economy,Hydro,False,31.557
Brazil,BRA,2026-08-01,Country or economy,Solar,False,10.314
Brazil,BRA,2026-08-01,Country or economy,Clean,True,55.2
ASEAN,,2026-08-01,Region,Solar,False,0.6
Brazil,BRA,2026-08-01,Country or economy,Wind,False,
""")
        self.assertEqual(list(g), ["BRA"])
        self.assertEqual(g["BRA"]["2026-08"][:3], [31.557, None, 10.314])
        p = ember.parse_prices(b"Country,ISO3 Code,Date,Price (EUR/MWhe)\nGermany,DEU,2026-10-01,169.53\nGermany,DEU,2026-11-01,233.36\n")
        self.assertEqual(p, {"DEU": {"2026-10": 169.53, "2026-11": 233.36}})
        with self.assertRaises(SourceError):
            ember.parse_prices(b"a,b\n1,2\n")

    def test_ons(self):
        e = O.parse_ear(EAR)
        self.assertEqual(e["2026-01-01"]["NE"], 46.3742)
        want = 100 * (23936.509 + 8530.426 + 10000 + 90000) / (51616.053 + 15596.595 + 20000 + 200000)
        self.assertAlmostEqual(e["2026-01-01"]["SIN"], want, places=3)
        self.assertNotIn("SIN", e["2026-11-24"])
        self.assertEqual(O.parse_cmo(CMO)["2026-11-27"], {"SE": 9.2})
        rows = BAL_HEAD + "".join(f"SIN;SIN;2026-01-01 {h:02d}:00:00;{100 + h};50;20;{0 if h < 12 else 24};170;0\n" for h in range(24))
        rows += "SIN;SIN;2026-01-02 00:00:00;1;1;1;1;1;0\nS  ;SUL;2026-01-01 00:00:00;1;1;1;1;1;0\n"
        b = O.parse_balance(rows.encode())
        self.assertEqual(b["SIN"], {"2026-01-01": [111.5, 50.0, 20.0, 12.0, 170.0]})
        self.assertEqual(b["S"], {})
        with self.assertRaises(SourceError):
            O.parse_cmo(b"a;b\n1;2\n")

    def test_curtailment_is_half_hour_energy(self):
        c = O.reduce_curtailment(COFF)
        self.assertEqual(c["days"], {"2026-10-01": {"CNF": round(51.144 / 2000, 4), "ENE": round(80.703 / 2000, 4)}})
        self.assertAlmostEqual(c["cut"], round((51.144 + 80.703) / 2000, 3))
        self.assertAlmostEqual(c["generated"], round((403.784 + 55.529 + 35.023) / 2000, 3))
        self.assertEqual(list(c["states"]), ["BA"])
        with self.assertRaises(SourceError):
            O.reduce_curtailment(COFF.split(b"\n")[0])

    def test_ccee(self):
        idx = ccee.parse_index({"result": {"resources": [{"name": "pld_horario_2026", "id": "r26"}, {"name": "pld_historico_semanal_2001_2020", "id": "x"}]}})
        self.assertEqual(idx, {"2026": "r26"})
        recs = [{"_id": 2, "MES_REFERENCIA": "202611", "SUBMERCADO": "NORTE", "DIA": "25", "HORA": 0, "PLD_HORA": 57.31},
                {"MES_REFERENCIA": "202611", "SUBMERCADO": "SUDESTE", "DIA": "25", "HORA": 23, "PLD_HORA": "239.26"},
                {"MES_REFERENCIA": "202610", "SUBMERCADO": "SUL", "DIA": "1", "HORA": 1, "PLD_HORA": 1}, {"MES_REFERENCIA": "202611", "DIA": "x"}]
        d = ccee.parse_month({"result": {"records": recs}}, "202611")
        self.assertEqual(list(d), ["2026-11-25"])
        self.assertEqual((d["2026-11-25"]["N"][0], d["2026-11-25"]["SE"][23], d["2026-11-25"]["N"][1]), (57.31, 239.26, None))
        with self.assertRaises(SourceError):
            ccee.parse_month({}, "202611")

    def test_aneel(self):
        self.assertEqual([aneel.number(x) for x in ("1.400,00", ",00", "", "abc", "3972")], [1400.0, 0.0, None, None, 3972.0])
        for data in (SIGA.encode("utf-8"), SIGA.encode("latin-1")):
            d = aneel.reduce(data)
            self.assertEqual((d["date"], d["rows"]), ("2026-11-01", 4))
            self.assertEqual(d["phases"]["solar"]["operating"], [1, 0.048])  # inspected power, not the granted 50 MW
            self.assertEqual(d["phases"]["wind"]["not_started"], [1, 0.03])
            self.assertEqual(d["phases"]["biomass"]["operating"][0], 1)
            self.assertEqual(d["years"]["solar"], {"2025": 0.048})
            self.assertEqual(d["states"]["BA"], {"not_started": 0.03, "operating": 0.048})

    def test_eia_workbooks(self):
        s = E.parse_steo(STEO)
        self.assertEqual((s["issue"], s["forecast_from"]), ("November 2026", "2026-11"))
        self.assertEqual(len(s["series"]["COPRPUS"]), 24)
        self.assertAlmostEqual(s["series"]["COPRPUS"]["2027-01"], 14.2)
        a = E.parse_aeo(AEO8, 8)
        self.assertEqual((a["report"], a["case"], a["released"]), ("Annual Energy Outlook 2026", "Counterfactual Baseline", "April 2026"))
        self.assertEqual(a["series"]["ESD000:ga_TotalElectric"]["2025"], 4517.5)
        self.assertEqual(len(a["series"]["ESD000:ga_TotalElectric"]), 12)
        for bad in (b"<html>404</html>", xlsx({"x": [["a"]]})):
            with self.assertRaises(SourceError):
                E.parse_steo(bad)
        self.assertEqual([E.col_index(x) for x in ("A", "Z", "AA", "BV")], [0, 25, 26, 73])


class Themes(unittest.TestCase):
    def test_words_with_boundaries(self):
        self.assertEqual(B.themes_of("Governo corta gastos em evento no nível federal"), [])  # 'gas', 'ev' inside words
        self.assertEqual(B.themes_of("Empower and develop"), [])
        self.assertIn("ev", B.themes_of("China's EVs outsell combustion cars"))
        self.assertIn("grid", B.themes_of("ANEEL aprova leilão de transmissão"))
        self.assertIn("hydrogen", B.themes_of("Hidrogênio verde: novo eletrolisador"))
        self.assertIn("solar", B.themes_of("Nova usina fotovoltaica no Ceará"))
        self.assertNotIn("oilgas", B.themes_of("Boil water notice"))

    def test_lead_needs_two_words_and_nodes_count(self):
        self.assertEqual(B.themes_of("A quiet week", "one reactor was mentioned"), [])
        self.assertEqual(B.themes_of("A quiet week", "a reactor and uranium"), ["nuclear"])
        self.assertEqual(B.themes_of("Silver falls", None, ["carbon"]), [])  # a feed's default node alone is not enough
        self.assertEqual(B.themes_of("A quiet week", "an offshore wind project", ["wind"]), ["wind"])

    def test_every_theme_has_words_and_a_known_chart(self):
        for k, spec in B.THEMES.items():
            self.assertTrue(spec["pt"] and spec["en"], k)
            if spec["chart"]:
                sid, _ = spec["chart"]
                slug = sid.partition(":")[2].partition("#")[0]
                self.assertTrue(sid in B.LIVE or slug in owid.CHARTS or sid.startswith("eia:aeo:"), sid)

    def test_weekly(self):
        w = B.weekly(["2026-11-25T10:00:00+00:00", "2026-11-23", "2026-11-22", "bad", ""], date(2026, 11, 25), 3)
        self.assertEqual([(x["week"], x["n"]) for x in w], [("2026-11-09", 0), ("2026-11-16", 1), ("2026-11-23", 2)])


def item(key, title, **kw):
    return {"key": key, "feed": "f", "publisher": "EIA", "code": "EIA", "kind": "analysis", "title": title, "url": "https://x/" + key, "summary": None,
            "published_at": "2026-11-24T10:00:00+00:00", "nodes": [], "regions": ["NA"], "saved": True, "why": "secret", **kw}


FAKE = [item("a", "Solar capacity hits a record", published_at="2026-11-25T09:00:00+00:00", summary="The lead."),
        item("b", "Wind power auction in Brazil", regions=["BR"], kind="news"), item("c", "Lithium battery prices fall", kind="paper", doc="pdf"),
        item("d", "Board meeting", kind="speech", regions=["EMEA"], published_at=None)]


def fake_query(**kw):
    assert kw["group"] == "bnef"
    return {"items": [dict(x) for x in FAKE], "total": len(FAKE)}


def fake_meta(node, used):
    return {"sources": [{"id": "f", "ok": True, "last_ok": "2026-11-25T09:30:00+00:00", "error": None}, {"id": "fed_press", "ok": True, "last_ok": "2026-11-25T10:00:00+00:00", "error": None}],
            "stale": False, "as_of": "x", "status": {"state": "ready"}}


class Research(unittest.TestCase):
    def setUp(self):
        for name, f in (("query", fake_query), ("meta", fake_meta), ("kick_if_empty", lambda: False)):
            p = mock.patch.object(bi_feed, name, f)
            p.start()
            self.addCleanup(p.stop)

    def test_pages_filters_and_private_marks(self):
        r = B.h_research({})
        self.assertEqual((r["total"], [x["key"] for x in r["items"]]), (4, ["a", "b", "c", "d"]))
        self.assertTrue(all("saved" not in x and "why" not in x for x in r["items"]))
        self.assertEqual([x["key"] for x in B.h_research({"region": "br"})["items"]], ["b"])
        self.assertEqual([x["key"] for x in B.h_research({"sector": "storage"})["items"]], ["c"])
        self.assertEqual([x["key"] for x in B.h_research({"sector": "other"})["items"]], ["d"])
        self.assertEqual([x["key"] for x in B.h_research({"type": "policy"})["items"]], ["d"])
        self.assertEqual([x["key"] for x in B.h_research({"q": "lith batt"})["items"]], ["c"])
        self.assertEqual([x["key"] for x in B.h_research({"limit": "1", "offset": "1"})["items"]], ["b"])
        f = B.h_research({"region": "NA"})["facets"]
        self.assertEqual((f["regions"], f["types"]), ({"NA": 2, "BR": 1, "EMEA": 1}, {"analysis": 1, "paper": 1}))

    def test_bad_filters(self):
        for q in ({"region": "XX"}, {"sector": "x"}, {"type": "x"}, {"days": "0"}, {"limit": "x"}):
            with self.assertRaises(ValueError):
                B.h_research(q)

    def test_themes(self):
        t = B.h_themes({})["themes"]
        self.assertEqual({x["id"]: x["count"] for x in t}, {"solar": 1, "wind": 1, "storage": 1})
        self.assertEqual(next(x for x in t if x["id"] == "solar")["lead"]["summary"], "The lead.")

    def test_meta_keeps_the_energy_feeds_only(self):
        m = B.h_research({})["meta"]
        self.assertEqual(([x["id"] for x in m["sources"]], m["as_of"]), (["f"], "2026-11-25T09:30:00+00:00"))


class Series(unittest.TestCase):
    def fake_chart(self, data, slug):
        return {**owid.parse(data), "slug": slug, "meta": {"source": "Our World in Data", "url": "u", "fetched_at": "2026-11-25T00:00:00+00:00", "stale": False}}

    def test_lines_stack_and_missing_country(self):
        with mock.patch.object(owid, "chart", lambda s: self.fake_chart(OWID_STACK if "stacked" in s else OWID_CSV, s)), \
                mock.patch.object(owid, "info", lambda s: None):
            s = B.h_series({"slug": "electric-car-sales-share", "country": "BRA,USA"})
            self.assertEqual((s["kind"], [x["key"] for x in s["lines"]], s["lines"][0]["points"][-1]), ("line", ["BRA"], ["2025-12-31", 9.0]))
            self.assertIn("Estados Unidos", s["note"][0])
            self.assertEqual(B.h_series({"slug": "electric-car-sales-share", "country": "USA"})["countries"], ["OWID_WRL"])
            st = B.h_series({"id": "owid:electricity-prod-source-stacked", "country": "BRA"})
            self.assertEqual((st["kind"], len(st["lines"])), ("stack", 9))
            one = B.h_series({"id": "owid:electricity-prod-source-stacked#Solar", "country": "BRA"})
            self.assertEqual(one["lines"][0]["points"][-1], ["2025-12-31", 88.64])
            for bad in ({"id": "owid:nope"}, {"id": "owid:electricity-prod-source-stacked#X"}, {"id": "owid:electric-car-sales", "country": "ZZ"}, {"id": "x"}, {}):
                with self.assertRaises(ValueError):
                    B.h_series(bad)

    def test_tables(self):
        c = self.fake_chart(OWID_CSV, "electric-car-sales-share")
        x = B.latest(c, "BRA", 1.0)
        self.assertEqual((x["year"], x["value"], x["prev"], x["y5"]), (2025, 9.0, 6.4, None))
        self.assertIsNone(B.latest(c, "USA", 1.0))
        self.assertEqual(B.rank(c, "BRA", 1.0), (1, 1))
        self.assertIsNone(B.rank(c, "OWID_WRL", 1.0))
        self.assertEqual(B.annual({f"2026-{m:02d}": 2.0 for m in range(1, 13)} | {"2027-01": 9.0}, "sum"), {"2026": 24.0})
        self.assertEqual(B.annual({f"2026-{m:02d}": float(m) for m in range(1, 13)}, "last"), {"2026": 12.0})
        t = {"2025-11-24": {"SE": 40.0}, "2026-10-25": {"SE": 50.0}, "2026-11-17": {"SE": 54.0}, "2026-11-24": {"SE": 55.0}}
        r = B.ear_table(t)[0]
        self.assertEqual((r["value"], r["d7"], r["d30"], r["y1"]), (55.0, 54.0, 50.0, 40.0))
        p = B.pld_table({"2026-11-24": {"SE": [100.0] * 24}, "2026-11-25": {"SE": [50.0] * 23 + [None]}})[0]
        self.assertEqual((p["value"], p["d1"], p["month"], p["min"]), (50.0, 100.0, 75.0, 50.0))
        m = B.mix_table({"2026-11-23": [60.0, 10.0, 20.0, 10.0, 99.0]})
        self.assertEqual((m["total"], m["rows"][0]["share"], m["rows"][0]["share_y1"], m["load"]), (100.0, 0.6, None, 99.0))

    def test_months_back(self):
        self.assertEqual(B.months_back(3, date(2026, 1, 5)), ["2025-11", "2025-12", "2026-01"])


class Background(unittest.TestCase):
    def test_loading_then_ready_then_error(self):
        with mock.patch.object(config, "MODE", "live"):
            first = B.background("bnef:test:a", 60, lambda: {"x": 1})
            for _ in range(200):
                got = B.background("bnef:test:a", 60, lambda: {"x": 2})
                if got["status"] == "ok":
                    break
                time.sleep(0.02)
            self.assertIn(first["status"], ("loading", "ok"))
            self.assertEqual((got["data"], got["stale"]), ({"x": 1}, False))

            def boom():
                raise SourceError("ONS", "fora do ar / down")

            for _ in range(200):
                got = B.background("bnef:test:b", 60, boom)
                if got["status"] == "error":
                    break
                time.sleep(0.02)
            self.assertIn("down", got["error"])

    def test_fixtures_mode_never_downloads(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            got = B.background("bnef:test:c", 60, lambda: self.fail("fetched"))
        self.assertEqual((got["status"], got["data"]), ("error", None))

    def test_curtailment_table(self):
        one = {"wind": O.reduce_curtailment(COFF), "solar": O.reduce_curtailment(COFF)}
        with mock.patch.object(B, "background", lambda key, ttl, f: {"data": one, "status": "ok", "error": None, "ingested_at": "2026-11-25T00:00:00+00:00", "stale": False}):
            c = B.curtailment(1)
        self.assertEqual((c["status"], c["states"][0]["uf"], [x["key"] for x in c["lines"]]), ("ok", "BA", ["ENE", "CNF"]))
        self.assertAlmostEqual(c["months"][0]["wind"]["rate"], 0.066 / (0.066 + 0.247), places=2)


if __name__ == "__main__":
    unittest.main()
