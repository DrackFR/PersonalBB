"""ALRT monitor: first scan backfills without flooding, new filings alert once, read flags, watch filtering (offline)."""

from _isolation import TMP as _TMP  # noqa: F401

import io
import json
import unittest
import zipfile
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from personalbb_worker import alerts, config, store
from personalbb_worker.sources import edgar

TODAY = date.today()
D = lambda n: (TODAY - timedelta(days=n)).isoformat()  # noqa: E731
HEADER = ("CNPJ_Companhia;Nome_Companhia;Codigo_CVM;Data_Referencia;Categoria;Tipo;Especie;Assunto;Data_Entrega;"
          "Tipo_Apresentacao;Protocolo_Entrega;Versao;Link_Download")


def ipe_row(proto, cd, cat, subject, delivered, version="1"):
    return (f"33.000.167/0001-01;PETROLEO BRASILEIRO S.A.;{cd};{delivered};{cat};;;{subject};{delivered};AP;{proto};{version};"
            f"https://www.rad.cvm.gov.br/ENET/frmDownloadDocumento.aspx?numProtocolo={proto}")


def sec_sub(filings):
    keys = ("form", "filingDate", "accessionNumber", "primaryDocument", "items", "primaryDocDescription", "acceptanceDateTime", "reportDate")
    return {"name": "Apple Inc.", "filings": {"recent": {k: [f.get(k, "") for f in filings] for k in keys}}}


class AlertsTest(unittest.TestCase):
    def setUp(self):
        conn = alerts._db()
        for t in ("alert_item", "alert_watch"):
            conn.execute(f"DELETE FROM {t}")
        conn.execute("DELETE FROM kv WHERE k LIKE 'alerts:%'")
        conn.execute("INSERT OR REPLACE INTO security(id, ticker, name, cd_cvm, source, ingested_at) VALUES "
                     "('BR:PETR4','PETR4','Petrobras','9512','t','t'), ('BR:PETR3','PETR3','Petrobras','9512','t','t'), "
                     "('BR:VALE3','VALE3','Vale','4170','t','t')")
        edgar._db().execute("INSERT OR REPLACE INTO us_security VALUES ('AAPL', 320193, 'Apple Inc.', 't', 't')")
        conn.commit()
        alerts._state["cvm_at"] = 0.0
        self.ipe = [ipe_row("P-OLD", "9512", "Fato Relevante", "Antigo", D(20)),
                    ipe_row("P-1", "9512", "Fato Relevante", "Plano estratégico", D(2)),
                    ipe_row("P-2", "9512", "Comunicado ao Mercado", "Produção", D(1)),
                    ipe_row("P-NOISE", "9512", "Valores Mobiliários negociados e detidos (art. 11 da Instr. CVM nº 358)", "", D(1)),
                    ipe_row("P-ANCIENT", "9512", "Fato Relevante", "Fora da janela", D(90)),
                    ipe_row("P-OTHER", "1023", "Fato Relevante", "Outra companhia", D(1))]
        self.sec = [{"form": "8-K", "filingDate": D(3), "accessionNumber": "0000320193-26-000001", "primaryDocument": "a8k.htm",
                     "items": "2.02,9.01", "acceptanceDateTime": f"{D(3)}T16:30:00.000Z"},
                    {"form": "4", "filingDate": D(1), "accessionNumber": "0000320193-26-000002", "primaryDocument": "f4.xml"}]

    def _files(self, url, source, name, ttl, headers=None):
        path = Path(_TMP) / "alerts_fixture" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if name.startswith("ipe_"):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                rows = self.ipe if str(TODAY.year) in name else []
                z.writestr(name.replace(".zip", ".csv"), ("\n".join([HEADER, *rows]) + "\n").encode("latin-1"))
            path.write_bytes(buf.getvalue())
        else:
            path.write_text(json.dumps(sec_sub(self.sec)), "utf-8")
        return path, {"fetched_at": "2026-01-01T00:00:00+00:00"}

    def poll(self):
        with mock.patch.object(alerts, "cached_file", side_effect=self._files) as cf, \
                mock.patch.object(config, "SEC_USER_AGENT", "Test test@example.com"), mock.patch.object(config, "MODE", "live"):
            out = alerts.poll(force=True)
        return out, cf

    def test_first_run_backfills_without_flood_then_alerts_once(self):
        res = alerts.set_watch(["petr4", "PETR4", "AAPL.US", "BTC-USD.CRYPTO", "^BVSP"])
        self.assertEqual(res["watch"], ["AAPL.US", "PETR4"])
        self.assertEqual(sorted(res["ignored"]), ["BTC-USD.CRYPTO", "^BVSP"])
        self.poll()
        d = alerts.items()
        self.assertEqual(d["unread_count"], 0)                                  # fresh install: nothing new
        subjects = [i["subject"] for i in d["items"]]
        self.assertIn("Plano estratégico", subjects)                           # last few days shown, as read
        self.assertNotIn("Antigo", subjects)                                    # older backfill hidden
        self.assertTrue(all(i["read"] and i["backfill"] for i in d["items"]))
        self.assertFalse(any("negociados" in (i["category"] or "") for i in d["items"]))  # routine paperwork skipped
        sec = [i for i in d["items"] if i["source"] == "SEC"]
        self.assertEqual([i["category"] for i in sec], ["8-K"])                 # Form 4 is not watched
        self.assertEqual(sec[0]["importance"], "high")
        self.assertIn("2.02 Results of operations", sec[0]["subject"])
        self.assertEqual(sec[0]["filed"], f"{D(3)}T16:30:00Z")
        self.assertTrue(sec[0]["link"].startswith("https://www.sec.gov/Archives/edgar/data/320193/000032019326000001/"))

        # A new fato relevante and a new 8-K show up: each becomes exactly one unread alert.
        self.ipe.append(ipe_row("P-NEW", "9512", "Fato Relevante", "Aquisição", D(0)))
        self.sec.insert(0, {"form": "8-K", "filingDate": D(0), "accessionNumber": "0000320193-26-000009", "primaryDocument": "b.htm",
                            "items": "5.02", "acceptanceDateTime": f"{D(0)}T08:00:00.000Z"})
        out, _ = self.poll()
        self.assertEqual(out["cvm"]["new"], 1)
        self.assertEqual(out["sec"]["new"], 1)
        self.poll()                                                             # seen again: no duplicate
        d = alerts.items(unread=True)
        self.assertEqual(d["unread_count"], 2)
        self.assertEqual(sorted(i["subject"] for i in d["items"]), ["Aquisição", "Item 5.02 Directors/officers change"])
        self.assertTrue(all(i["importance"] == "high" for i in d["items"]))
        self.assertEqual(store.one("SELECT COUNT(*) AS n FROM alert_item WHERE key LIKE 'CVM:P-NEW%'")["n"], 1)
        self.assertFalse(any(i["subject"] == "Antigo" for i in alerts.items()["items"]))
        # since=<id> returns only what arrived after the client's last id
        last = max(i["id"] for i in alerts.items()["items"] if i["backfill"])
        self.assertEqual(len(alerts.items(since=last)["items"]), 2)

    def test_read_flags(self):
        alerts.set_watch(["PETR4"])
        self.poll()
        self.ipe += [ipe_row("P-A", "9512", "Fato Relevante", "A", D(0)), ipe_row("P-B", "9512", "Aviso aos Acionistas", "B", D(0))]
        self.poll()
        d = alerts.items(unread=True)
        self.assertEqual(d["unread_count"], 2)
        self.assertEqual({i["subject"]: i["importance"] for i in d["items"]}, {"A": "high", "B": "normal"})
        a = next(i["id"] for i in d["items"] if i["subject"] == "A")
        self.assertEqual(alerts.mark_read([a])["updated"], 1)
        self.assertEqual(alerts.items()["unread_count"], 1)
        self.assertEqual(alerts.items(high=True, unread=True)["items"], [])
        alerts.mark_read("all")
        self.assertEqual(alerts.items()["unread_count"], 0)
        alerts.mark_read([a], read=False)
        self.assertEqual(alerts.items()["unread_count"], 1)
        with self.assertRaises(ValueError):
            alerts.mark_read("everything")

    def test_watch_set_filters_and_readding_does_not_flood(self):
        alerts.set_watch(["PETR4", "VALE3"])
        self.poll()
        self.ipe.append(ipe_row("P-N", "9512", "Fato Relevante", "Novo", D(0)))
        self.poll()
        self.assertEqual(alerts.items()["unread_count"], 1)
        # Another class of the same company keeps the alerts (same CVM code); dropping the company hides them.
        res = alerts.set_watch(["PETR3", "VALE3"])
        self.assertEqual(res["removed"], ["PETR4"])
        self.poll()
        d = alerts.items()
        self.assertEqual(d["unread_count"], 1)
        self.assertEqual({i["ticker"] for i in d["items"]}, {"PETR3"})
        alerts.set_watch(["VALE3"])
        d = alerts.items()
        self.assertEqual((d["items"], d["unread_count"], d["watch"]), ([], 0, ["VALE3"]))
        # Re-adding later: filings delivered meanwhile are backfill (read), not a flood of alerts.
        self.ipe.append(ipe_row("P-GAP", "9512", "Fato Relevante", "Durante a ausência", D(0)))
        alerts.set_watch(["VALE3", "PETR4"])
        self.poll()
        d = alerts.items()
        self.assertEqual(d["unread_count"], 1)                                   # only the earlier unread one
        self.assertTrue(next(i for i in d["items"] if i["subject"] == "Durante a ausência")["read"])

    def test_unresolved_and_missing_sec_contact(self):
        alerts.set_watch(["ZZZZ3", "MSFT.US"])
        with mock.patch.object(alerts, "cached_file", side_effect=self._files) as cf, \
                mock.patch.object(config, "SEC_USER_AGENT", ""), mock.patch.object(config, "MODE", "live"):
            alerts.poll(force=True)
        self.assertEqual(cf.call_count, 0)                                       # nothing resolvable: no download
        errs = {t["ticker"]: t["last_error"] for t in alerts.items()["status"]["tickers"]}
        self.assertIn("CVM", errs["ZZZZ3"])
        self.assertIn("SEC_USER_AGENT", errs["MSFT.US"])

    def test_poll_is_exclusive(self):
        with alerts._poll_lock, mock.patch.object(config, "MODE", "live"):
            self.assertEqual(alerts.poll(), {"polled": False, "reason": "busy"})

    def test_acceptance_time(self):
        self.assertEqual(alerts._utc("2026-07-30T20:30:28.000Z"), "2026-07-30T20:30:28Z")
        self.assertIsNone(alerts._utc(""))


if __name__ == "__main__":
    unittest.main()
