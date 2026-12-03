from _isolation import TMP as _TMP  # noqa: F401  (pins temp state/data dirs before personalbb_worker is imported)

import json
import re
import unittest
from datetime import datetime, timezone
from pathlib import Path

from personalbb_worker.net import SourceError
from personalbb_worker.sources import regfeeds_br as M
from personalbb_worker.sources import regulatory_feeds as R
from personalbb_worker.sources import research_feeds as rf

FIX = Path(__file__).resolve().parent / "fixtures" / "regs"
NOW = datetime(2026, 12, 3, 9, 0, tzinfo=timezone.utc)
FEED = {f["id"]: f for f in M.FEEDS}
OPEN_LICENCES = {R.GOVBR, R.BRPUB}
LICENCES = OPEN_LICENCES | {R.COPY}

# Trimmed real bodies, fetched through the worker on 2026-12-03 (2-5 items each, some chosen to be filtered out).
FIXTURES = {"cvm_legislacao": "xml", "cvm_audiencias": "xml", "cvm_decisoes": "xml", "cvm_informativos": "xml",
            "cvm_noticias": "html", "bcb_normativos": "xml", "bcb_copas": "xml", "bcb_comunicados": "json",
            "bcb_atos": "json", "susep_normas": "json", "previc_normas": "json", "rfb_normas": "json",
            "rfb_noticias": "xml", "cam_proposicoes": "json", "sen_processos": "json", "b3_oficios": "html"}


def load(feed_id: str, ext: str | None = None) -> str:
    return rf.decode((FIX / f"{feed_id}.{ext or FIXTURES[feed_id]}").read_bytes())


def direct(feed_id: str, text: str) -> list[dict]:
    """The module's own parser (base parsers through R), deduped and sorted like regulatory_feeds.parse, so these tests
    do not depend on the other region modules (EndToEndTest runs the assembled registry)."""
    f = FEED[feed_id]
    rows, seen = [], set()
    for r in {**R.BASE_PARSERS, **M.PARSERS}[f["parser"]](f, text, NOW):
        if r and r["key"] not in seen:
            seen.add(r["key"])
            rows.append(r)
    rows.sort(key=lambda r: r["published_at"] or "", reverse=True)
    return rows[:f["cap"]]


def rows_of(feed_id: str) -> list[dict]:
    return direct(feed_id, load(feed_id))


def by_title(rows: list[dict], start: str) -> dict:
    for r in rows:
        if r["title"].startswith(start):
            return r
    raise AssertionError(f"no row titled {start!r} in {[r['title'] for r in rows]}")


class RegistryShapeTest(unittest.TestCase):
    def test_every_feed_is_well_formed(self):
        ids = [f["id"] for f in M.FEEDS]
        self.assertEqual(len(ids), len(set(ids)), "duplicate ids")
        mirror_urls = {rf.FEED_BY_ID[m]["url"] for m in R.MIRRORS if m in rf.FEED_BY_ID}
        known = {**R.BASE_PARSERS, **M.PARSERS}
        for f in M.FEEDS:
            with self.subTest(feed=f["id"]):
                self.assertRegex(f["id"], r"^[a-z0-9_]+$")
                self.assertTrue(f["id"].startswith(f["regulator"].lower() + "_"), "id is prefixed by the regulator code")
                self.assertIn(f["regulator"], ("CVM", "BCB", "SUSEP", "PREVIC", "RFB", "CAM", "SEN", "B3"))
                self.assertNotIn(f["id"], R.MIRRORS)
                self.assertNotIn(f["id"], rf.FEED_BY_ID, "same id as a BI feed")
                self.assertTrue(f["url"].startswith("https://"))
                self.assertNotIn(f["url"], mirror_urls, "BI already polls this URL (mirror)")
                self.assertEqual(f["jurisdiction"], "BR")
                self.assertIn(f["jurisdiction"], R.JURISDICTIONS)
                self.assertEqual(f["region"], R.JURISDICTIONS["BR"][2])
                self.assertEqual(f["region"], "BR")
                self.assertIn(f["parser"], known)
                self.assertIn(f["text"], R.TEXTS)
                self.assertTrue(f["type"] is None or f["type"] in R.TYPES)
                self.assertIn(f["licence"], LICENCES)
                if f["text"] == "show":
                    self.assertIn(f["licence"], OPEN_LICENCES, "text is shown only for official acts and gov.br pages")
                if f["licence"] == R.COPY:
                    self.assertEqual(f["text"], "none")
                self.assertGreaterEqual(f["poll"], 60)
                self.assertTrue(f["regulator"] and f["publisher"] and f["name"])
                self.assertEqual(f["lang"], "pt")
                if f["method"] == "POST":
                    self.assertIsInstance(f["body"], dict)
                else:
                    self.assertEqual(f["method"], "GET")

    def test_no_url_is_polled_by_bi(self):
        """Not the same URL as any BI feed (mirrors or not), so an item is never fetched by both screens."""
        bi_urls = {f["url"] for f in rf.FEEDS}
        for f in M.FEEDS:
            self.assertNotIn(f["url"], bi_urls, f["id"])
        # the BI mirrors of Brazil are not listed again under another id
        for m in ("govbr_cade", "govbr_fazenda", "camara_eco"):
            self.assertIn(m, R.MIRRORS)
            self.assertNotIn(rf.FEED_BY_ID[m]["url"], {f["url"] for f in M.FEEDS})

    def test_parsers_are_prefixed_and_used(self):
        for name in M.PARSERS:
            self.assertTrue(name.startswith("br_"), name)
            self.assertNotIn(name, R.BASE_PARSERS)
        used = {f["parser"] for f in M.FEEDS}
        self.assertEqual(set(M.PARSERS) - used, set(), "a parser no feed uses")

    def test_core_feeds(self):
        core = [f["id"] for f in M.FEEDS if f["core"]]
        self.assertLessEqual(len(core), 3)
        self.assertIn("bcb_normativos", core)
        self.assertIn("cvm_legislacao", core)

    def test_registry_assembles_with_this_module(self):
        for name, fn in M.PARSERS.items():
            self.assertIs(R.parsers()[name], fn)
        for fid in FEED:
            self.assertIs(R.by_id(fid), FEED[fid])

    def test_every_parser_has_a_fixture(self):
        for fid, ext in FIXTURES.items():
            path = FIX / f"{fid}.{ext}"
            self.assertTrue(path.is_file(), fid)
            self.assertLessEqual(path.stat().st_size, 40_000, fid)
        for parser in M.PARSERS:
            with self.subTest(parser=parser):
                self.assertTrue(any(FEED[f]["parser"] == parser for f in FIXTURES), parser)

    def test_placeholders(self):
        url = R.url_of(FEED["cam_proposicoes"], NOW)
        self.assertIn("dataInicio=2026-11-26&dataFim=2026-12-03", url)
        self.assertNotIn("{", url)
        self.assertTrue(R.url_of(FEED["bcb_normativos"], NOW).endswith("?ano=2025"))  # "from that year on": no gap at the turn of the year
        body = R._fill(FEED["rfb_normas"]["body"], FEED["rfb_normas"], NOW)
        self.assertEqual((body["dataInicio"], body["dataFim"]), ("03/11/2026", "03/12/2026"))
        self.assertIs(body["skipAggregations"], True)
        self.assertEqual(body["tiposAtosSelecionados"], M._SIJUT_TYPES)
        self.assertEqual(FEED["rfb_normas"]["headers"]["Content-Type"], "application/json; charset=UTF-8")
        # the BCB search query is fully encoded (no raw space or quote in the URL)
        for fid in ("bcb_comunicados", "bcb_atos"):
            self.assertNotRegex(FEED[fid]["url"], r"[ \"]")
            self.assertIn("rowlimit=", FEED[fid]["url"])


class CvmTest(unittest.TestCase):
    def test_legislacao(self):
        rows = rows_of("cvm_legislacao")
        self.assertEqual(len(rows), 3)
        # Resolução CVM 19 (2021) came back because an amendment edited its page: dropped by the age limit
        self.assertFalse(any(r["ref"] == "Resolução CVM 19" for r in rows))
        r = by_title(rows, "Resolução CVM 252 — Altera as Resoluções CVM nº 17")
        self.assertEqual(r["url"], "https://conteudo.cvm.gov.br/legislacao/resolucoes/resol252.html")
        self.assertEqual(r["published_at"], "2026-12-02T02:07:53Z")   # pubDate kept: within 10 days of the DOU date
        self.assertIsNone(r["updated_at"])
        self.assertEqual((r["type"], r["ref"]), ("final", "Resolução CVM 252"))
        self.assertEqual(r["doc_url"], "https://conteudo.cvm.gov.br/export/sites/cvm/legislacao/resolucoes/anexos/200/resol252.pdf")
        self.assertEqual(r["extra"]["dou_date"], "2026-12-01")
        self.assertEqual(r["extra"]["act_date"], "2026-11-27")
        self.assertFalse(r["significant"])
        self.assertTrue(r["abstract"].startswith("Altera as Resoluções CVM nº 17"))
        self.assertNotIn("Publicada", r["abstract"])
        r = by_title(rows, "Resolução CVM 251 — Altera a Resolução CVM nº 9, de 27 de outubro de 2020.")
        self.assertEqual(r["published_at"], "2026-11-09")   # DOU date (the day alone), not the edit
        self.assertEqual(r["updated_at"], "2026-11-23T19:35:06Z")
        self.assertEqual(r["extra"]["consultation"], "SDM 02/2025")
        r = by_title(rows, "Ofício Circular CVM/SEP 08/26 — Grupo de Trabalho de Tokenização")
        self.assertEqual(r["type"], "guidance")
        self.assertIsNone(r["doc_url"])

    def test_audiencias(self):
        rows = rows_of("cvm_audiencias")
        self.assertEqual(len(rows), 3)
        r = by_title(rows, "Consulta Pública SNC 05/26 — Aprova a Orientação Técnica OCPC nº 06(R1)")
        self.assertEqual((r["type"], r["ref"], r["comment_close"]), ("consultation", "SNC 05/2026", "2026-12-07"))
        self.assertEqual(r["extra"]["phase"], "Aberta para manifestações")
        self.assertFalse(r["significant"])
        self.assertNotIn("Prazo", r["summary"])
        self.assertNotIn("Fase", r["summary"])
        r = by_title(rows, "Consulta Pública SDM 03/2025")
        self.assertEqual((r["ref"], r["comment_close"], r["extra"]["phase"]), ("SDM 03/2025", "2025-10-10", "Norma publicada"))
        self.assertTrue(r["significant"])   # SDM = rulemaking; SNC = accounting pronouncements
        self.assertEqual(by_title(rows, "Consulta Pública SNC 02/26")["extra"]["phase"], "Em análise")

    def test_decisoes(self):
        rows = rows_of("cvm_decisoes")
        self.assertEqual(len(rows), 2)
        r = by_title(rows, "Extratos de ata da reunião do Colegiado nº 32 de 27.10.2026")
        self.assertEqual(r["type"], "decision")
        self.assertEqual(r["extra"]["meeting_date"], "2026-10-27")
        self.assertEqual(r["extra"]["meeting"], "Ordinária")
        self.assertEqual(r["extra"]["processes"], ["19957.010124/2025-99", "19957.016195/2026-86"])
        self.assertTrue(r["summary"].startswith("Decisão referente ao Proc. 19957.016195/2026-86"))
        self.assertNotIn("Participantes", r["summary"])
        r = by_title(rows, "Ata da reunião extraordinária do Colegiado de 16.11.2026")
        self.assertEqual(r["extra"]["meeting"], "Extraordinária")
        self.assertEqual(r["extra"]["meeting_date"], "2026-11-16")

    def test_informativos(self):
        rows = rows_of("cvm_informativos")
        self.assertEqual(len(rows), 2)
        r = rows[0]
        self.assertEqual(r["title"], "Informativo da Reunião Extraordinária do Colegiado de 27/11/2026")
        self.assertTrue(r["url"].startswith("https://conteudo.cvm.gov.br/export/sites/cvm/publicacao/informativos_colegiado/"))
        self.assertEqual(r["doc"], "pdf")
        self.assertEqual(r["extra"]["meeting_date"], "2026-11-27")
        self.assertEqual(r["published_at"], "2026-12-02T23:05:56Z")


class VoltoTest(unittest.TestCase):
    def test_home_page_news(self):
        rows = rows_of("cvm_noticias")
        self.assertEqual(len(rows), 3)
        for r in rows:
            self.assertTrue(r["url"].startswith("https://www.gov.br/cvm/pt-br/assuntos/noticias/"))
            self.assertEqual(r["extra"]["kicker"], "CVM 50 ANOS")
            self.assertIn("Sistema Financeiro e Mercado", r["cats"])
        r = rows[0]
        self.assertTrue(r["title"].startswith("#Dia3: Conferência CVM 50 anos termina"))
        self.assertEqual(r["published_at"], "2026-12-02T20:57:00Z")
        self.assertTrue(r["summary"].startswith("Após três dias de diálogos"))

    def page(self, items: list[dict]) -> str:
        state = json.dumps({"router": {"x": "__U__"}, "content": {"data": {"blocks": {"a": {"href": items}}}}})
        return f'<html><body><script>window.__data={state.replace(chr(34) + "__U__" + chr(34), "undefined")};</script></body></html>'

    def test_only_the_agency_site_and_dated_items(self):
        items = [{"@id": "https://www.gov.br/cvm/pt-br/assuntos/noticias/2026/a", "@type": "News Item", "title": "Própria",
                  "description": "x", "effective": "2026-12-01T10:00:00+00:00"},
                 {"@id": "https://www.gov.br/fazenda/pt-br/assuntos/noticias/2026/b", "@type": "News Item", "title": "Outra",
                  "effective": "2026-12-01T10:00:00+00:00"},
                 {"@id": "https://www.gov.br/cvm/pt-br/assuntos/noticias/2026/c", "@type": "News Item", "title": "Sem data",
                  "effective": None},
                 {"@id": "https://www.gov.br/cvm/pt-br/assuntos/x", "@type": "Document", "title": "Página",
                  "effective": "2026-12-01T10:00:00+00:00"}]
        rows = direct("cvm_noticias", self.page(items))
        self.assertEqual([r["title"] for r in rows], ["Própria"])

    def test_page_without_state(self):
        with self.assertRaises(SourceError):
            direct("cvm_noticias", "<html><body><p>Manutenção</p></body></html>")
        with self.assertRaises(SourceError):
            direct("cvm_noticias", "<html><script>window.__data={\"content\": {oops}};</script></html>")


class BcbTest(unittest.TestCase):
    def test_normativos(self):
        rows = rows_of("bcb_normativos")
        self.assertEqual(len(rows), 4)
        r = by_title(rows, "Resolução CMN nº 5.353 — Altera a Resolução CMN nº 5.095")
        self.assertEqual(r["regulator"], "CMN")
        self.assertEqual((r["type"], r["ref"]), ("final", "Resolução CMN 5.353"))
        self.assertEqual(r["extra"], {"tipo": "Resolução CMN", "numero": "5353", "act_date": "2026-11-26"})
        self.assertEqual(r["url"], "https://www.bcb.gov.br/estabilidadefinanceira/exibenormativo?tipo=Resolu%C3%A7%C3%A3o+CMN&numero=5353")
        self.assertEqual(r["published_at"], "2026-12-02T18:52:28Z")
        self.assertFalse(r["significant"])
        self.assertTrue(by_title(rows, "Resolução CMN nº 5.351 — Disciplina")["significant"])
        r = by_title(rows, "Instrução Normativa BCB nº 791 — Dispõe sobre")
        self.assertFalse(r["significant"])   # BCB normative instructions are implementing detail
        self.assertEqual(r["ref"], "Instrução Normativa BCB 791")
        r = by_title(rows, "Resolução BCB nº 608 — Altera")
        self.assertNotEqual(r.get("regulator"), "CMN")
        self.assertLessEqual(len(r["title"]), 240)
        self.assertTrue(r["title"].endswith("…"))
        self.assertGreater(len(r["abstract"]), len(r["title"]))   # the full ementa
        for r in rows:
            self.assertNotIn("BC - ", r["title"])

    def test_copas(self):
        rows = rows_of("bcb_copas")
        self.assertEqual([r["title"] for r in rows], ["COPAS - 49ª Sessão - 09.11.2026 - Ata", "COPAS - 49ª Sessão - 09.11.2026 - Pauta"])
        for r in rows:
            self.assertEqual(r["type"], "enforcement")
            self.assertIsNone(r["ref"])
            self.assertTrue(r["url"].startswith("https://www.bcb.gov.br/conteudo/decap/PautasAtasCopat/"))

    def test_comunicados_without_routine_operations(self):
        rows = rows_of("bcb_comunicados")
        # of Ofpub repo offers, UPC, the "Pm"/"PMm" rates, names of people and one cancellation notice: the notice
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual(r["title"], "Comunicado nº 46.389 — Divulga intenção de cancelar a autorização para funcionamento da Qesh Instituição de Pagamento Ltda.")
        self.assertEqual((r["type"], r["ref"]), ("notice", "Comunicado 46.389"))
        self.assertEqual(r["url"], "https://www.bcb.gov.br/estabilidadefinanceira/exibenormativo?tipo=Comunicado&numero=46389")
        self.assertEqual(r["published_at"], "2026-11-30T12:37:15Z")
        self.assertEqual(r["extra"]["department"], "DEORF")

    def test_other_acts(self):
        rows = rows_of("bcb_atos")
        self.assertEqual(len(rows), 3)
        self.assertFalse(any("Ato de Diretor" in r["title"] for r in rows))   # staff appointed to an inquiry
        r = by_title(rows, "Resolução Conjunta nº 22 — Estabelece condições")
        self.assertEqual((r["type"], r["ref"]), ("final", "Resolução Conjunta 22"))
        self.assertTrue(r["significant"])
        r = by_title(rows, "Ato do Presidente nº 1.394 — Decreta a liquidação extrajudicial")
        self.assertEqual(r["type"], "enforcement")
        self.assertEqual(r["extra"]["numero"], "1394")

    def test_noise_filter(self):
        noisy = ["Divulga o resultado de leilões de swap", "Divulga a realização de leilão de Swap Cambial Tradicional",
                 "Divulga as Taxas Básicas Financeiras (TBF), os Redutores \"R\" e as Taxas Referenciais (TR)",
                 "Divulga o valor da Unidade Padrão de Capital (UPC).", "Prorroga o prazo para conclusão de inquérito",
                 "Divulga nome aprovado de pessoas eleitas/nomeadas para cargos", 'Divulga a taxa de juros "Jm" e o fator de ajuste "a5"',
                 "Divulga as condições para o acolhimento de depósitos voluntários a prazo de instituições financeiras."]
        for s in noisy:
            self.assertRegex(s, M._BCB_NOISE)
        self.assertIsNone(M._BCB_NOISE.search("Divulga intenção de cancelar a autorização para funcionamento da X Ltda."))

    def test_search_errors(self):
        with self.assertRaises(SourceError):
            direct("bcb_comunicados", '{"TotalRows": 0}')
        with self.assertRaises(SourceError):
            direct("bcb_comunicados", "<html>erro</html>")
        bad = {"Rows": [{"TipodoNormativoOWSCHCS": "Comunicado", "NumeroOWSNMBR": "abc"}, "x",
                        {"TipodoNormativoOWSCHCS": "Comunicado", "NumeroOWSNMBR": "46000.0", "AssuntoNormativoOWSMTXT": "",
                         "data": "2026-12-01T10:00:00Z"}]}
        self.assertEqual(direct("bcb_comunicados", json.dumps(bad)), [])

    def test_atom_on_an_html_page(self):
        self.assertEqual(direct("bcb_normativos", "<html><body>Erro 500</body></html>"), [])


class BnwebTest(unittest.TestCase):
    def test_susep(self):
        rows = rows_of("susep_normas")
        self.assertEqual(len(rows), 3)   # the Portaria DIORE suspending a registration is dropped
        self.assertFalse(any(r["title"].startswith("Portaria") for r in rows))
        r = by_title(rows, "Resolução CNSP nº 498 — Dispõe sobre o regime administrativo sancionador")
        self.assertEqual(r["url"], "https://www2.susep.gov.br/safe/bnportal/internet/pt-BR/search/57264")
        self.assertEqual(r["doc_url"], "https://www2.susep.gov.br/safe/scripts/bnweb/bnmapi.exe?router=upload%2F34333")
        self.assertEqual((r["type"], r["ref"], r["effective_on"]), ("final", "Resolução CNSP nº 498", "2027-01-01"))
        self.assertEqual(r["published_at"], "2026-11-16")
        self.assertTrue(r["significant"])
        self.assertEqual(r["extra"]["signed"], "2026-11-13")
        self.assertEqual(r["extra"]["status"], "Vigente")
        self.assertEqual(r["extra"]["codigo"], 57264)
        r = by_title(rows, "Edital de Consulta Pública SUSEP nº 20/2026 — Decide prorrogar")
        self.assertEqual((r["type"], r["ref"]), ("consultation", "Edital de Consulta Pública SUSEP nº 20/2026"))
        r = by_title(rows, "Resolução SUSEP nº 98 — Altera a Circular Susep nº 648")
        self.assertEqual(r["effective_on"], "2027-01-02")
        self.assertFalse(r["significant"])

    def test_previc(self):
        rows = rows_of("previc_normas")
        # dropped: a Resolução CNSP (polled from SUSEP), a ministry portaria (feed deny), a praise portaria (not normative)
        self.assertEqual(len(rows), 2)
        r = by_title(rows, "Ofício Circular nº 34/2026 — A Superintendência Nacional de Previdência Complementar")
        self.assertEqual((r["type"], r["ref"]), ("guidance", "Ofício Circular nº 34/2026"))
        self.assertNotIn("Cumprimentando", r["abstract"])
        self.assertEqual(r["url"], "https://previc.bnweb.org/bnportal/internet/pt-BR/search/2132")
        self.assertTrue(r["doc_url"].startswith("https://previc.bnweb.org/scripts/bnweb/bnmapi.exe?router=upload%2F"))
        r = by_title(rows, "Portaria Previc nº 817 — Dispõe sobre a agenda regulatória")
        self.assertIn("atos normativos", r["abstract"])   # "norma+vos": PDF ligature repaired
        self.assertNotIn("+", r["abstract"])

    def test_tidy_act(self):
        self.assertEqual(M._tidy_act("RESOLUCAO CNSP n.º 498"), "Resolução CNSP nº 498")
        self.assertEqual(M._tidy_act("PORTARIA DIORE/ SUSEP n.º 176"), "Portaria DIORE/SUSEP nº 176")
        self.assertEqual(M._tidy_act("EDITAL DE CONSULTA PÚBLICA SUSEP n.º 20"), "Edital de Consulta Pública SUSEP nº 20")

    def test_errors(self):
        with self.assertRaises(SourceError):
            direct("susep_normas", '{"error": "router"}')
        self.assertEqual(direct("susep_normas", '{"pagination": {}, "data": [{"codigo": null}, "x"]}'), [])


class ReceitaTest(unittest.TestCase):
    def test_sijut(self):
        rows = rows_of("rfb_normas")
        self.assertEqual(len(rows), 3)
        r = by_title(rows, "Ato Conjunto RFB/CGIBS nº 9/2026 — Regulamenta o Programa Nacional de Conformidade Tributária")
        self.assertEqual(r["url"], "https://normas.receita.fazenda.gov.br/sijut2consulta/link.action?idAto=154826")
        self.assertEqual((r["type"], r["ref"]), ("final", "Ato Conj. RFB/CGIBS 9/2026"))
        self.assertTrue(r["significant"])
        self.assertEqual(r["published_at"], "2026-12-02")
        self.assertEqual(r["extra"], {"id": 154826, "act_date": "2026-12-01", "organs": "RFB/CGIBS", "in_force": True})
        r = by_title(rows, "Ato Declaratório Interpretativo RFB nº 6/2026")
        self.assertEqual((r["type"], r["ref"]), ("guidance", "ADI RFB 6/2026"))
        r = by_title(rows, "Instrução Normativa RFB nº 2351/2026 — Altera")
        self.assertEqual((r["type"], r["ref"], r["significant"]), ("final", "IN RFB 2351/2026", False))

    def test_sijut_errors(self):
        with self.assertRaises(SourceError):
            direct("rfb_normas", '{"mensagem": "erro"}')

    def test_news_through_the_govbr_parser(self):
        rows = rows_of("rfb_noticias")
        # of a news item, a booklet page, the carousel copy of a news item and the news item itself: the two news pages
        self.assertEqual(len(rows), 2)
        for r in rows:
            self.assertRegex(r["url"], r"^https://www\.gov\.br/receitafederal/pt-br/assuntos/noticias/2026/dezembro/")
        self.assertTrue(rows[0]["title"].startswith("MF e CGIBS aperfeiçoam regulamento da CBS e do IBS"))


class LegislatureTest(unittest.TestCase):
    def test_camara(self):
        rows = rows_of("cam_proposicoes")
        self.assertEqual([r["ref"] for r in rows], ["PL 6077/2026", "PLP 324/2026", "MPV 1399/2026"])   # electoral bill dropped
        r = rows[0]
        self.assertEqual(r["url"], "https://www.camara.leg.br/proposicoesWeb/fichadetramitacao?idProposicao=2661651")
        self.assertEqual(r["type"], "legislation")
        self.assertEqual(r["published_at"], "2026-12-02T22:04:00Z")   # 19:04 in Brasília
        self.assertEqual(r["extra"], {"id": 2661651, "presented": "2026-12-02"})
        self.assertTrue(r["title"].startswith("PL 6077/2026 — Dispõe sobre a concessão de isenção do Imposto"))
        self.assertTrue(by_title(rows, "MPV 1399/2026")["significant"])
        self.assertFalse(by_title(rows, "PLP 324/2026")["significant"])
        with self.assertRaises(SourceError):
            direct("cam_proposicoes", '{"links": []}')

    def test_senado(self):
        rows = rows_of("sen_processos")
        # dropped: an MPV of 2001 whose situation dates from 2023 (age), a civil-procedure bill and a labour bill (subject)
        self.assertEqual([r["ref"] for r in rows], ["PL 4932/2023", "MPV 1399/2026"])
        r = rows[0]
        self.assertEqual(r["url"], "https://www25.senado.leg.br/web/atividade/materias/-/materia/166179")
        self.assertEqual(r["published_at"], "2026-12-02")
        self.assertEqual(r["updated_at"], "2026-12-02T12:41:17Z")
        self.assertTrue(r["summary"].startswith("Incluída na pauta da reunião (02/12/2026). Altera a Lei nº 14.478"))
        self.assertTrue(r["abstract"].startswith("Altera a Lei nº 14.478"))
        self.assertEqual(r["extra"]["situation"], "INCLUÍDA NA PAUTA DA REUNIÃO")
        self.assertEqual(r["extra"]["situation_date"], "2026-12-02")
        r = rows[1]
        self.assertTrue(r["significant"])
        self.assertEqual(r["extra"]["author"], "Presidência da República")

    def test_senado_filters(self):
        base = {"dataSituacaoAtual": "2026-12-01", "dataApresentacao": "2016-05-10", "dataUltimaAtualizacao": "2026-12-01T10:00:00",
                "situacaoAtual": "AGUARDANDO DESIGNAÇÃO DO RELATOR", "ementa": "Altera a Lei nº 6.385, de 7 de dezembro de 1976."}
        items = [dict(base, codigoMateria=1, identificacao="PLS 100/2016", tramitando="Sim"),
                 dict(base, codigoMateria=2, identificacao="REQ 5/2026", tramitando="Sim"),
                 dict(base, codigoMateria=3, identificacao="PL 7/2026", tramitando="Não")]
        rows = direct("sen_processos", json.dumps(items))
        self.assertEqual([r["ref"] for r in rows], ["PLS 100/2016"])
        with self.assertRaises(SourceError):
            direct("sen_processos", '{"erro": 1}')

    def test_subject_filter(self):
        legis = re.compile(M._LEGIS, re.I)
        for s in ("Altera a Lei nº 6.385, de 7 de dezembro de 1976", "Dispõe sobre o mercado de capitais",
                  "isenção do Imposto sobre Operações Financeiras (IOF)", "prestadoras de serviços de ativos virtuais",
                  "fundos de investimento imobiliário", "operações de crédito consignado"):
            self.assertRegex(s, legis)
        for s in ("Altera o Código de Processo Civil para disciplinar audiências públicas",
                  "ressarcimento ao Tesouro Nacional dos recursos do Fundo Partidário",
                  "institui o banco de leite humano", "piso salarial do operador de telemarketing"):
            self.assertNotRegex(s, legis)


class B3Test(unittest.TestCase):
    def test_oficios(self):
        rows = rows_of("b3_oficios")
        self.assertEqual(len(rows), 4)
        r = by_title(rows, "Ofício Circular 079/2026-VPC: Programa de Qualificação Operacional (PQO)")
        self.assertEqual((r["type"], r["ref"]), ("consultation", "Ofício Circular 079/2026-VPC"))
        self.assertEqual(r["published_at"], "2026-12-01")
        self.assertEqual(r["doc"], "pdf")
        self.assertTrue(r["url"].startswith("https://www.b3.com.br/data/files/A0/A3/25/8E/86332A100E75222AAC094EA8/OC%20079-2026-VPC%20"))
        self.assertNotIn(" ", r["url"])
        self.assertIsNone(r["abstract"])   # text "none": B3 content is for personal use
        r = by_title(rows, "Comunicado Externo 063/2026-VNC")
        self.assertEqual((r["type"], r["effective_on"]), ("notice", "2026-12-01"))
        self.assertEqual(r["extra"]["kind"], "Comunicado Externo")
        self.assertEqual(by_title(rows, "Ofício Circular 060/2026-VNC")["effective_on"], "2026-11-30")
        self.assertEqual(by_title(rows, "Ofício Circular 027/2026-VPE")["effective_on"], "2026-11-30")

    def test_layout_change(self):
        with self.assertRaises(SourceError):
            direct("b3_oficios", "<html><body><ul class='accordion list'></ul></body></html>")


class EndToEndTest(unittest.TestCase):
    def test_regulatory_feeds_parse_on_every_fixture(self):
        """regulatory_feeds.parse (registry lookup, dedupe, sort, cap) gives the parser's rows."""
        for fid in FIXTURES:
            with self.subTest(feed=fid):
                rows = R.parse(FEED[fid], load(fid), NOW)
                self.assertGreater(len(rows), 0)
                self.assertEqual([r["key"] for r in rows], [r["key"] for r in rows_of(fid)])
                for r in rows:
                    self.assertTrue(r["title"] and r["url"].startswith("https://"))
                    self.assertLessEqual(len(r["title"]), 300)
                    self.assertNotRegex(r["url"], r"^https://[^/]+//")
                    self.assertNotIn("&amp;", r["url"])
                    self.assertEqual(r["feed"], fid)
                    self.assertEqual(r["lang"], "pt")
                    self.assertTrue(r["type"] is None or r["type"] in R.TYPES)
                    for k in ("comment_close", "effective_on"):
                        self.assertTrue(r[k] is None or re.fullmatch(r"\d{4}-\d{2}-\d{2}", r[k]))
                    self.assertRegex(r["published_at"] or "", r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}:\d{2}Z)?$")  # a bare day when the source gives no time
                    self.assertLessEqual(r["published_at"], "2026-12-03T09:00:00Z")
                    if FEED[fid]["text"] != "show":
                        self.assertIsNone(r["abstract"])
                    if r["ref"]:
                        self.assertNotRegex(r["ref"], r"\s{2}|^\s|\s$")


class HelperTest(unittest.TestCase):
    def test_br_day(self):
        self.assertEqual(M._br_day("01/12/26"), "2026-12-01")
        self.assertEqual(M._br_day("16/11/2026"), "2026-11-16")
        self.assertEqual(M._br_day("27.10.2026"), "2026-10-27")
        self.assertEqual(M._br_day("27 de novembro de 2026"), "2026-11-27")
        self.assertEqual(M._br_day("1º de dezembro de 2023"), "2023-12-01")
        self.assertEqual(M._br_day("2026-12-02"), "2026-12-02")
        self.assertIsNone(M._br_day("31/02/26"))
        self.assertIsNone(M._br_day(""))

    def test_times(self):
        self.assertEqual(M._at_midnight("16/11/2026"), "2026-11-16T00:00:00-03:00")
        self.assertEqual(M._at_midnight(None), "")
        self.assertEqual(M._local("2026-12-02T19:04"), "2026-12-02T19:04:00-03:00")
        self.assertEqual(M._local("2026-12-02T15:35:50.12"), "2026-12-02T15:35:50-03:00")
        self.assertEqual(M._local("2026-12-02"), "2026-12-02T00:00:00-03:00")
        self.assertEqual(M._local("2026-12-02T21:30:08Z"), "2026-12-02T21:30:08Z")

    def test_day_only(self):
        # A publication day with no time of day stays the source's day (midnight UTC would read as the evening before
        # west of Greenwich); a real time is left to the full timestamp.
        for raw, day in {"2026-12-02": "2026-12-02", "2026-12-02T00:00:00-03:00": "2026-12-02",
                         "2026-11-27T00:00:00+08:00": "2026-11-27", "2026-09-25T00:00": "2026-09-25",
                         "December 2, 2026": "2026-12-02", "11/23/2026": "2026-11-23", "Tue, 25 Nov 2026 00:00:00 +1300": "2026-11-25",
                         "Thu, 27 Nov 2026 00:00:00 GMT": "2026-11-27"}.items():
            self.assertEqual(R.day_only(raw), day, raw)
        for raw in ("2026-12-02T19:04:00-03:00", "2026-12-02T00:00:01Z", "Tue, 25 Nov 2026 09:30:00 +1300", "", None,
                    "not a date"):
            self.assertIsNone(R.day_only(raw), raw)

    def test_shared_parsers_keep_a_bare_day(self):
        # rss / atom / govbr run research_feeds item by item, so each item's own raw date goes through day_only.
        feed = R.feed("t_rss", "FINCEN", "Financial Crimes Enforcement Network", "News", "https://www.fincen.gov/t.rss",
                      jurisdiction="US", licence=R.PD)
        item = "<item><title>{t}</title><link>https://www.fincen.gov/news/{s}</link><pubDate>{d}</pubDate></item>"
        xml = "<rss><channel><title>x</title>" + "".join(item.format(t=f"FinCEN issues notice number {s}", s=s, d=d) for s, d in (
            ("1", "Tue, 02 Dec 2026 00:00:00 +0000"), ("2", "Tue, 02 Dec 2026 15:30:00 +0000"), ("3", "Mon, 01 Dec 2026 00:00:00 -0500"))) + "</channel></rss>"
        rows = R.parse_rss(feed, xml, NOW)
        self.assertEqual([r["published_at"] for r in rows], ["2026-12-02", "2026-12-02T15:30:00Z", "2026-12-01"])
        self.assertTrue(all(r["type"] == feed["type"] and "comment_close" in r for r in rows))  # the REGS fields are there
        rdf = xml.replace("<item>", '<rss:item rdf:about="x">').replace("</item>", "</rss:item>").replace("<title>F", "<rss:title>F").replace(
            "</title><link>", "</rss:title><link>")
        self.assertEqual([r["published_at"] for r in R.parse_rss(feed, rdf, NOW)], ["2026-12-02", "2026-12-02T15:30:00Z", "2026-12-01"])
        atom = ("<feed>" + "".join(f"<entry><title>FinCEN issues notice number {s}</title><link href='https://www.fincen.gov/n/{s}'/>"
                                   f"<updated>{d}</updated></entry>" for s, d in (("1", "2026-12-02T00:00:00Z"), ("2", "2026-12-02T09:00:00Z")))
                + "</feed>")
        self.assertEqual([r["published_at"] for r in R.parse_atom(feed, atom, NOW)], ["2026-12-02", "2026-12-02T09:00:00Z"])

    def test_headline(self):
        self.assertEqual(M._headline("Resolução CVM 1", None), "Resolução CVM 1")
        self.assertEqual(M._headline("Resolução CVM 1", "Dispõe sobre X."), "Resolução CVM 1 — Dispõe sobre X.")
        long = M._headline("Resolução CVM 1", "Dispõe sobre " + "matéria " * 60)
        self.assertLessEqual(len(long), 240)
        self.assertTrue(long.endswith("…"))

    def test_act_type(self):
        cases = {"Resolução CVM": "final", "Instrução Normativa BCB": "final", "Circular SUSEP": "final",
                 "Parecer de Orientação CVM": "guidance", "Ofício Circular": "guidance", "Ofício-Circular CVM/SIN": "guidance",
                 "Ato Declaratório Interpretativo": "guidance", "Deliberação CVM": "decision",
                 "Edital de Consulta Pública SUSEP": "consultation", "Comunicado": "notice"}
        for kind, typ in cases.items():
            self.assertEqual(M._act_type(kind), typ, kind)
        self.assertIsNone(M._act_type("Ato do Presidente"))

    def test_significant(self):
        self.assertTrue(M._significant("Resolução CVM", "Dispõe sobre a oferta pública"))
        self.assertTrue(M._significant("Instrução Normativa RFB", "Estabelece normas"))
        self.assertTrue(M._significant("Ato Conjunto", "Regulamenta o programa"))
        self.assertFalse(M._significant("Resolução CVM", "Altera a Resolução CVM nº 9"))
        self.assertFalse(M._significant("Instrução Normativa BCB", "Dispõe sobre procedimento"))
        self.assertFalse(M._significant("Portaria", "Dispõe sobre"))
        self.assertFalse(M._significant("Resolução CMN", None))

    def test_consultation_ref(self):
        self.assertEqual(M._consultation_ref("SDM 02/25"), "SDM 02/2025")
        self.assertEqual(M._consultation_ref("Consulta Pública SNC nº 5/2026"), "SNC 05/2026")
        self.assertIsNone(M._consultation_ref("Consulta Pública"))

    def test_effective(self):
        self.assertEqual(M._effective("Em 30/11/2026, entrará em vigor o ajuste."), "2026-11-30")
        self.assertEqual(M._effective("As alterações entrarão em vigor dia 30/11/2026."), "2026-11-30")
        self.assertEqual(M._effective("Os parâmetros usuais serão restabelecidos a partir de 01/12/2026."), "2026-12-01")
        self.assertIsNone(M._effective("O programa será prorrogado até 31/03/2027"))
        self.assertIsNone(M._effective(""))


if __name__ == "__main__":
    unittest.main()
