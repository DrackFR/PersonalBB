"""INS for US issuers: SEC Form 4 parser, filing listing/paging, 4/A replacement, aggregates, route and fixtures.

No network: edgar is mocked or net.get_bytes answers from in-memory payloads.
"""
from _isolation import TMP as _TMP  # noqa: F401

import json
import re
import unittest
from datetime import date
from unittest import mock

from personalbb_worker import config, insiders, net
from personalbb_worker.sources import edgar, edgar_form4 as f4

ASOF = date(2026, 11, 10)

# Trimmed Form 4 shaped like EDGAR's ownershipDocument: joint filers (officer + 10% owner), a sale under a 10b5-1
# plan, a sale whose price is only in a footnote, an option exercise (non-derivative M) and its derivative leg.
JOINT = """<?xml version="1.0"?>
<ownershipDocument>
  <schemaVersion>X0508</schemaVersion>
  <documentType>4</documentType>
  <periodOfReport>2026-10-01</periodOfReport>
  <aff10b5One>true</aff10b5One>
  <issuer><issuerCik>0001234567</issuerCik><issuerName>Example Corp</issuerName>
    <issuerTradingSymbol>ZZTE</issuerTradingSymbol></issuer>
  <reportingOwner>
    <reportingOwnerId><rptOwnerCik>0001111111</rptOwnerCik><rptOwnerName>Doe Jane</rptOwnerName></reportingOwnerId>
    <reportingOwnerRelationship><isDirector>false</isDirector><isOfficer>true</isOfficer>
      <isTenPercentOwner>false</isTenPercentOwner><officerTitle>Chief Executive Officer</officerTitle>
    </reportingOwnerRelationship>
  </reportingOwner>
  <reportingOwner>
    <reportingOwnerId><rptOwnerCik>0002222222</rptOwnerCik><rptOwnerName>Doe Family Trust</rptOwnerName></reportingOwnerId>
    <reportingOwnerRelationship><isDirector>0</isDirector><isOfficer>0</isOfficer>
      <isTenPercentOwner>1</isTenPercentOwner></reportingOwnerRelationship>
  </reportingOwner>
  <nonDerivativeTable>
    <nonDerivativeTransaction>
      <securityTitle><value>Common Stock</value></securityTitle>
      <transactionDate><value>2026-10-01</value></transactionDate>
      <transactionCoding><transactionFormType>4</transactionFormType><transactionCode>S</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>1000</value></transactionShares>
        <transactionPricePerShare><value>150.50</value><footnoteId id="F1"/></transactionPricePerShare>
        <transactionAcquiredDisposedCode><value>D</value></transactionAcquiredDisposedCode>
      </transactionAmounts>
      <postTransactionAmounts><sharesOwnedFollowingTransaction><value>99000</value></sharesOwnedFollowingTransaction></postTransactionAmounts>
      <ownershipNature><directOrIndirectOwnership><value>D</value></directOrIndirectOwnership></ownershipNature>
    </nonDerivativeTransaction>
    <nonDerivativeTransaction>
      <securityTitle><value>Common Stock</value></securityTitle>
      <transactionDate><value>2026-10-01</value></transactionDate>
      <transactionCoding><transactionCode>S</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>500</value></transactionShares>
        <transactionPricePerShare><footnoteId id="F2"/></transactionPricePerShare>
        <transactionAcquiredDisposedCode><value>D</value></transactionAcquiredDisposedCode>
      </transactionAmounts>
      <postTransactionAmounts><sharesOwnedFollowingTransaction><value>20000</value></sharesOwnedFollowingTransaction></postTransactionAmounts>
      <ownershipNature><directOrIndirectOwnership><value>I</value></directOrIndirectOwnership>
        <natureOfOwnership><value>By Trust</value></natureOfOwnership></ownershipNature>
    </nonDerivativeTransaction>
    <nonDerivativeTransaction>
      <securityTitle><value>Common Stock</value></securityTitle>
      <transactionDate><value>2026-10-01-05:00</value></transactionDate>
      <transactionCoding><transactionCode>M</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>2000</value></transactionShares>
        <transactionPricePerShare><value></value></transactionPricePerShare>
        <transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode>
      </transactionAmounts>
      <postTransactionAmounts><sharesOwnedFollowingTransaction><value>101000</value></sharesOwnedFollowingTransaction></postTransactionAmounts>
      <ownershipNature><directOrIndirectOwnership><value>D</value></directOrIndirectOwnership></ownershipNature>
    </nonDerivativeTransaction>
  </nonDerivativeTable>
  <derivativeTable>
    <derivativeTransaction>
      <securityTitle><value>Stock Option (Right to Buy)</value></securityTitle>
      <conversionOrExercisePrice><value>80</value></conversionOrExercisePrice>
      <transactionDate><value>2026-10-01</value></transactionDate>
      <transactionCoding><transactionCode>P</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>2000</value></transactionShares>
        <transactionPricePerShare><value>0</value></transactionPricePerShare>
        <transactionAcquiredDisposedCode><value>D</value></transactionAcquiredDisposedCode>
      </transactionAmounts>
      <underlyingSecurity><underlyingSecurityTitle><value>Common Stock</value></underlyingSecurityTitle></underlyingSecurity>
      <postTransactionAmounts><sharesOwnedFollowingTransaction><value>0</value></sharesOwnedFollowingTransaction></postTransactionAmounts>
      <ownershipNature><directOrIndirectOwnership><value>D</value></directOrIndirectOwnership></ownershipNature>
    </derivativeTransaction>
  </derivativeTable>
  <footnotes><footnote id="F1">Weighted average price.</footnote><footnote id="F2">Price range 149-151.</footnote></footnotes>
</ownershipDocument>"""


def _owner_xml(owner, name, director=True, officer=False, title=None):
    return f"""<reportingOwner><reportingOwnerId><rptOwnerCik>{owner}</rptOwnerCik><rptOwnerName>{name}</rptOwnerName></reportingOwnerId>
<reportingOwnerRelationship><isDirector>{int(director)}</isDirector><isOfficer>{int(officer)}</isOfficer>
<officerTitle>{title or ''}</officerTitle></reportingOwnerRelationship></reportingOwner>"""


def doc(owner="0003333333", name="Roe Rick", period="2026-09-15", code="P", qty=100, price=10.0, date_="2026-09-15",
        doc_type="4", original=None, director=True, officer=False, title=None, issuer="0001234567",
        security="Common Stock", owners_xml=None):
    px = f"<value>{price}</value>" if price is not None else ""
    orig = f"<dateOfOriginalSubmission>{original}</dateOfOriginalSubmission>" if original else ""
    return f"""<ownershipDocument><documentType>{doc_type}</documentType><periodOfReport>{period}</periodOfReport>{orig}
<issuer><issuerCik>{issuer}</issuerCik><issuerName>Example Corp</issuerName><issuerTradingSymbol>ZZTE</issuerTradingSymbol></issuer>
{owners_xml or _owner_xml(owner, name, director, officer, title)}
<nonDerivativeTable><nonDerivativeTransaction><securityTitle><value>{security}</value></securityTitle>
<transactionDate><value>{date_}</value></transactionDate><transactionCoding><transactionCode>{code}</transactionCode></transactionCoding>
<transactionAmounts><transactionShares><value>{qty}</value></transactionShares><transactionPricePerShare>{px}</transactionPricePerShare>
<transactionAcquiredDisposedCode><value>{'D' if code == 'S' else 'A'}</value></transactionAcquiredDisposedCode></transactionAmounts>
<postTransactionAmounts><sharesOwnedFollowingTransaction><value>5000</value></sharesOwnedFollowingTransaction></postTransactionAmounts>
<ownershipNature><directOrIndirectOwnership><value>D</value></directOrIndirectOwnership></ownershipNature>
</nonDerivativeTransaction></nonDerivativeTable></ownershipDocument>"""


def recent(rows):
    """filings.recent parallel arrays from (accession, filingDate, form, primaryDocument)."""
    return {"accessionNumber": [r[0] for r in rows], "filingDate": [r[1] for r in rows], "form": [r[2] for r in rows],
            "reportDate": [r[1] for r in rows], "primaryDocument": [r[3] for r in rows]}


# ------------------------------------------------------------------ parser

class ParserTest(unittest.TestCase):
    def test_joint_filer_counted_once(self):
        d = f4.parse_form4(JOINT, "0001-26-000001", "2026-10-03", "https://x/xslF345X06/form4.xml")
        self.assertEqual(d["document_type"], "4")
        self.assertEqual(d["period"], "2026-10-01")
        self.assertEqual(len(d["owners"]), 2)
        self.assertEqual(len(d["rows"]), 4)                          # rows of the filing, not × owners
        r = d["rows"][0]
        self.assertEqual(r["name"], "Doe Jane / Doe Family Trust")
        self.assertEqual(r["owner_cik"], "1111111,2222222")
        self.assertEqual(r["role_group"], "officer")                  # most specific group among the filers
        self.assertEqual(r["role"], "Chief Executive Officer")
        self.assertTrue(r["plan_10b5_1"])
        self.assertEqual((r["kind"], r["code"], r["qty"], r["price"], r["value"]), ("sell", "S", 1000, 150.5, 150500))
        self.assertEqual((r["direct"], r["shares_after"], r["acquired_disposed"]), ("D", 99000, "D"))
        self.assertEqual(r["filing_date"], "2026-10-03")
        self.assertEqual(r["accession"], "0001-26-000001")
        self.assertTrue(r["movement"].startswith("S · ") and r["movement_en"].startswith("S · Open market"))

    def test_price_only_in_footnote_is_null(self):
        r = f4.parse_form4(JOINT)["rows"][1]
        self.assertEqual(r["kind"], "sell")
        self.assertIsNone(r["price"])                                 # never 0
        self.assertIsNone(r["value"])
        self.assertEqual((r["direct"], r["nature"]), ("I", "By Trust"))

    def test_other_codes_and_derivatives(self):
        rows = f4.parse_form4(JOINT)["rows"]
        m, deriv = rows[2], rows[3]
        self.assertEqual((m["kind"], m["code"], m["date"]), ("other", "M", "2026-10-01"))  # tz suffix dropped
        self.assertIsNone(m["price"])                                 # empty <value/>
        self.assertEqual(deriv["kind"], "other")                      # derivative rows never count as trades
        self.assertTrue(deriv["derivative"])
        self.assertEqual(deriv["security_type"], "Stock Option (Right to Buy)")
        self.assertEqual(deriv["underlying"], "Common Stock")
        self.assertEqual(deriv["price"], 0)                           # an explicit 0 stays 0

    def test_booleans_and_missing_plan_flag(self):
        d = f4.parse_form4(doc(director=True))
        r = d["rows"][0]
        self.assertEqual((r["role_group"], r["role"]), ("board", "Director"))
        self.assertIsNone(r["plan_10b5_1"])                           # older schemas have no aff10b5One
        self.assertEqual(f4.kind_of("p"), "buy")
        self.assertEqual(f4.movement("Q")[0], "Q · Código não documentado")
        self.assertEqual(f4.movement(None), (None, None))

    def test_rejects_dtd_entities_and_garbage(self):
        for bad in ('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><ownershipDocument/>',
                    "<ownershipDocument><a></ownershipDocument>", "<html></html>"):
            with self.assertRaises(ValueError):
                f4.parse_form4(bad)

    def test_raw_xml_url(self):
        raw, rendered = f4.doc_urls(320193, "0000320193-26-000101", "xslF345X06/wk-form4_1.xml")
        self.assertEqual(raw, "https://www.sec.gov/Archives/edgar/data/320193/000032019326000101/wk-form4_1.xml")
        self.assertTrue(rendered.endswith("/000032019326000101/xslF345X06/wk-form4_1.xml"))


class AmendmentTest(unittest.TestCase):
    def test_4a_replaces_original_rows(self):
        orig = f4.parse_form4(doc(qty=100), "A-1", "2026-09-16")
        other = f4.parse_form4(doc(owner="0004444444", name="Poe Ann", qty=7), "A-2", "2026-09-16")
        amend = f4.parse_form4(doc(qty=150, doc_type="4/A", original="2026-09-16"), "A-3", "2026-09-20")
        rows = f4.apply_amendments([amend, orig, other])
        self.assertEqual(sorted(r["qty"] for r in rows), [7, 150])   # the original's 100 is gone
        self.assertEqual(rows[0]["accession"], "A-3")                 # newest filing first
        self.assertTrue(rows[0]["amendment"])

    def test_originals_never_replace_each_other(self):
        a = f4.parse_form4(doc(qty=1), "B-1", "2026-09-16")
        b = f4.parse_form4(doc(qty=2), "B-2", "2026-09-17")          # same owner + period, second original
        self.assertEqual(len(f4.apply_amendments([a, b])), 2)
        # an amendment naming its original's date replaces only that one
        c = f4.parse_form4(doc(qty=3, doc_type="4/A", original="2026-09-16"), "B-3", "2026-09-25")
        self.assertEqual(sorted(r["qty"] for r in f4.apply_amendments([a, b, c])), [2, 3])
        # without the date the latest earlier filing is replaced
        d = f4.parse_form4(doc(qty=4, doc_type="4/A"), "B-4", "2026-09-26")
        self.assertEqual(sorted(r["qty"] for r in f4.apply_amendments([a, b, d])), [1, 4])

    def test_amendment_without_original_stands(self):
        d = f4.parse_form4(doc(qty=9, doc_type="4/A", original="2025-01-01"), "C-1", "2026-09-26")
        self.assertEqual([r["qty"] for r in f4.apply_amendments([d])], [9])

    def test_amendment_correcting_the_date_replaces_its_original(self):
        orig = f4.parse_form4(doc(qty=100, period="2026-09-14", date_="2026-09-14"), "D-1", "2026-09-16")
        fix = f4.parse_form4(doc(qty=100, period="2026-09-15", date_="2026-09-15", doc_type="4/A",
                                 original="2026-09-16"), "D-2", "2026-09-20")
        rows = f4.apply_amendments([orig, fix])
        self.assertEqual([(r["accession"], r["date"]) for r in rows], [("D-2", "2026-09-15")])   # not counted twice

    def test_amendment_whose_original_is_not_loaded_replaces_nothing(self):
        unrelated = f4.parse_form4(doc(qty=1), "E-1", "2026-09-16")          # same owner + period, another original
        amend = f4.parse_form4(doc(qty=2, doc_type="4/A", original="2025-01-01"), "E-2", "2026-09-26")
        self.assertEqual(sorted(r["qty"] for r in f4.apply_amendments([unrelated, amend])), [1, 2])

    def test_amendment_adding_a_joint_filer_replaces_its_original(self):
        orig = f4.parse_form4(doc(qty=100), "F-1", "2026-09-16")
        both = _owner_xml("0003333333", "Roe Rick") + _owner_xml("0005555555", "Roe Holdings LLC", director=False)
        amend = f4.parse_form4(doc(qty=100, doc_type="4/A", original="2026-09-16", owners_xml=both), "F-2", "2026-09-20")
        self.assertEqual(amend["owner_key"][0], "3333333,5555555")
        rows = f4.apply_amendments([orig, amend])
        self.assertEqual([r["accession"] for r in rows], ["F-2"])
        # an unrelated owner's filing on the original's date is never taken for it
        other = f4.parse_form4(doc(owner="0004444444", name="Poe Ann", qty=7), "F-3", "2026-09-16")
        self.assertEqual(sorted(r["accession"] for r in f4.apply_amendments([orig, other, amend])), ["F-2", "F-3"])


# ------------------------------------------------------------------ listing (edgar mocked)

SUB = {"name": "EXAMPLE CORP", "filings": {
    "recent": recent([
        ("0001-26-000009", "2026-11-02", "4", "xslF345X06/form4.xml"),
        ("0001-26-000008", "2026-10-20", "8-K", "x8k.htm"),
        ("0001-26-000007", "2026-10-03", "4/A", "xslF345X06/form4a.xml"),
        ("0001-26-000006", "2026-03-01", "4", "xslF345X05/form4.xml"),
        ("0001-26-000005", "2026-02-01", "4", "form4.htm"),          # pre-XML style: skipped with a note
    ]),
    "files": [
        {"name": "CIK0001234567-submissions-001.json", "filingFrom": "2025-06-01", "filingTo": "2026-01-31"},
        {"name": "CIK0001234567-submissions-002.json", "filingFrom": "2024-01-01", "filingTo": "2025-05-31"},
        {"name": "CIK0001234567-submissions-003.json", "filingFrom": "2020-01-01", "filingTo": "2023-12-31"},
    ]}}
PAGES = {
    "CIK0001234567-submissions-001.json": recent([("0001-25-000004", "2025-12-10", "4", "xslF345X05/form4.xml"),
                                                  ("0001-25-000003", "2025-07-10", "10-Q", "q.htm")]),
    "CIK0001234567-submissions-002.json": recent([("0001-25-000002", "2025-03-10", "4", "xslF345X05/form4.xml")]),
    "CIK0001234567-submissions-003.json": recent([("0001-22-000001", "2022-03-10", "4", "xslF345X05/form4.xml")]),
}


class ListingTest(unittest.TestCase):
    def setUp(self):
        self._p = [mock.patch.object(f4, "_submissions", return_value=(SUB, {"fetched_at": "2026-11-10T10:00:00Z"})),
                   mock.patch.object(f4, "_page", side_effect=lambda n: PAGES[n])]
        self.page = None
        for p in self._p:
            m = p.start()
            if p.attribute == "_page":
                self.page = m

    def tearDown(self):
        for p in self._p:
            p.stop()

    def test_window_without_older_pages(self):
        lst = f4.list_filings(1234567, "2026-02-15", "2026-11-10")
        self.assertEqual([f["accession"] for f in lst["filings"]], ["0001-26-000009", "0001-26-000007", "0001-26-000006"])
        self.assertEqual(lst["pages_read"], 0)
        self.page.assert_not_called()
        self.assertIsNone(lst["complete_from"])

    def test_older_pages_only_when_needed(self):
        lst = f4.list_filings(1234567, "2025-01-01", "2026-11-10")
        self.assertEqual(lst["pages_read"], 2)                        # page 003 ends before the window
        self.assertEqual([f["filing_date"] for f in lst["filings"]][-3:], ["2026-02-01", "2025-12-10", "2025-03-10"])
        self.assertIsNone(lst["complete_from"])

    def test_page_cap(self):
        with mock.patch.object(f4, "MAX_PAGES", 1):
            lst = f4.list_filings(1234567, "2021-01-01", "2026-11-10")
        self.assertEqual(lst["pages_read"], 1)
        self.assertEqual(lst["complete_from"], "2025-06-01")
        self.assertNotIn("2025-03-10", [f["filing_date"] for f in lst["filings"]])

    def test_transactions_cap_window_and_notes(self):
        xml = {"0001-26-000009": doc(code="S", qty=10, price=20.0, date_="2026-11-01", period="2026-11-01"),
               "0001-26-000007": doc(code="P", qty=5, price=19.0, date_="2026-10-01", period="2026-10-01", doc_type="4/A"),
               "0001-26-000006": doc(code="P", qty=1, price=1.0, date_="2025-01-02", period="2025-01-02")}  # late filing

        def fetch(cik, f):
            return f4.parse_form4(xml[f["accession"]], f["accession"], f["filing_date"], "L")

        with mock.patch.object(f4, "_cik", return_value={"cik": 1234567, "name": "Example Corp"}), \
                mock.patch.object(f4, "fetch_doc", side_effect=fetch) as fd, mock.patch.object(f4, "MAX_DOCS", 2):
            res = f4.transactions("ZZTE", 10, today=ASOF)   # from 2026-01-13: includes the HTML-only Form 4
        self.assertEqual(fd.call_count, 2)                            # cap: newest documents only
        self.assertTrue(res["truncated"])
        self.assertEqual(res["total"], 3)
        self.assertTrue(any("truncada" in n for n in res["notes"]))
        self.assertTrue(any("sem XML" in n for n in res["notes"]))
        self.assertEqual([r["date"] for r in res["transactions"]], ["2026-11-01", "2026-10-01"])
        self.assertEqual(res["latest_filing"], "2026-11-02")
        self.assertEqual(res["company"], "EXAMPLE CORP")
        self.assertEqual(res["source"], edgar.SOURCE)

    def test_transactions_drop_rows_outside_window(self):
        def fetch(cik, f):
            return f4.parse_form4(doc(date_="2025-01-02", period="2025-01-02"), f["accession"], f["filing_date"], "L")

        with mock.patch.object(f4, "_cik", return_value={"cik": 1234567, "name": "x"}), \
                mock.patch.object(f4, "fetch_doc", side_effect=fetch):
            res = f4.transactions("ZZTE", 9, today=ASOF)
        self.assertEqual(res["transactions"], [])                     # filed in the window, traded before it

    def test_unreadable_documents_counted(self):
        def fetch(cik, f):
            raise ValueError("bad")

        with mock.patch.object(f4, "_cik", return_value={"cik": 1234567, "name": "x"}), \
                mock.patch.object(f4, "fetch_doc", side_effect=fetch):
            res = f4.transactions("ZZTE", 3, today=ASOF)
        self.assertTrue(any("ilegíveis" in n for n in res["notes"]))

    def _run(self, fetch, months=10, **patches):
        ps = [mock.patch.object(f4, "_cik", return_value={"cik": 1234567, "name": "x"})]
        ps += [mock.patch.object(f4, k, v) for k, v in patches.items()]
        for p in ps:
            p.start()
        try:
            with mock.patch.object(f4, "fetch_doc", side_effect=fetch) as fd:
                return f4.transactions("ZZTE", months, today=ASOF), fd
        finally:
            for p in ps:
                p.stop()

    def test_other_issuers_form4_dropped(self):
        # the company filing as reporting owner (10% holder) of another issuer: listed under its CIK, not its insiders
        xml = {"0001-26-000009": doc(code="P", qty=1_000_000, price=50.0, date_="2026-11-01", period="2026-11-01",
                                     issuer="0000797468"),
               "0001-26-000007": doc(code="S", qty=10, price=20.0, date_="2026-10-01", period="2026-10-01"),
               "0001-26-000006": doc(code="P", qty=5, price=19.0, date_="2026-02-27", period="2026-02-27")}

        def fetch(cik, f):
            return f4.parse_form4(xml[f["accession"]], f["accession"], f["filing_date"], "L")

        res, fd = self._run(fetch)
        self.assertEqual(sorted(r["accession"] for r in res["transactions"]), ["0001-26-000006", "0001-26-000007"])
        self.assertTrue(any("outros emissores" in n for n in res["notes"]))
        self.assertEqual((res["total"], res["documents"], res["truncated"]), (2, 2, False))
        # the cap counts the issuer's own documents: a foreign filing does not push a real one out
        res, fd = self._run(fetch, MAX_DOCS=2)
        self.assertEqual(fd.call_count, 3)
        self.assertEqual(res["documents"], 2)
        self.assertFalse(res["truncated"])
        # ... under a hard ceiling of 2 x MAX_DOCS downloads
        res, fd = self._run(fetch, MAX_DOCS=1)
        self.assertEqual(fd.call_count, 2)
        self.assertTrue(res["truncated"])
        self.assertTrue(any("truncada" in n for n in res["notes"]))

    def test_missing_document_skipped_with_note(self):
        def fetch(cik, f):
            if f["accession"] == "0001-26-000007":
                raise net.SourceError(edgar.SOURCE, "HTTP 404", 404)
            return f4.parse_form4(doc(qty=3, date_="2026-10-01", period="2026-10-01"), f["accession"], f["filing_date"], "L")

        res, fd = self._run(fetch)
        self.assertEqual(fd.call_count, 3)
        self.assertEqual(sorted(r["accession"] for r in res["transactions"]), ["0001-26-000006", "0001-26-000009"])
        self.assertTrue(any("1 Form 4 indisponíveis" in n for n in res["notes"]))
        self.assertTrue(res["partial"])

    def test_source_asking_to_wait_stops_the_loop(self):
        def fetch(cik, f):
            if f["accession"] == "0001-26-000007":
                e = net.SourceError(edgar.SOURCE, net.UNAVAILABLE)
                e.retry_after = 30.0
                raise e
            return f4.parse_form4(doc(qty=3, date_="2026-10-01", period="2026-10-01"), f["accession"], f["filing_date"], "L")

        res, fd = self._run(fetch)
        self.assertEqual(fd.call_count, 2)                            # the third document is not requested
        self.assertEqual([r["accession"] for r in res["transactions"]], ["0001-26-000009"])
        self.assertTrue(any("dados parciais" in n for n in res["notes"]))
        self.assertTrue(res["partial"])
        self.assertFalse(res["truncated"])

    def test_no_document_readable_raises_source_error(self):
        def fetch(cik, f):
            raise net.SourceError(edgar.SOURCE, "HTTP 404", 404)

        with self.assertRaises(net.SourceError):
            self._run(fetch)

    def test_brk_retry_with_dash(self):
        calls = []

        def lookup(t):
            calls.append(t)
            return {"cik": 1067983, "name": "BERKSHIRE"} if t == "BRK-B" else None

        with mock.patch.object(edgar, "lookup", side_effect=lookup):
            self.assertEqual(f4._cik("BRK.B")["cik"], 1067983)
            with self.assertRaises(LookupError):
                f4._cik("NOPE")
        self.assertEqual(calls[:2], ["BRK.B", "BRK-B"])


# ------------------------------------------------------------------ aggregates

class AggregatesTest(unittest.TestCase):
    def rows(self):
        a = f4.parse_form4(JOINT, "J", "2026-10-03")["rows"]
        b = f4.parse_form4(doc(code="P", qty=100, price=10.0, date_="2026-09-15"), "K", "2026-09-16")["rows"]
        return a + b

    def test_summary_and_roles(self):
        rows = self.rows()
        s = insiders.summary(rows)
        self.assertEqual((s["buys"], s["sells"], s["others"]), (1, 2, 2))
        self.assertEqual(s["buy_value"], 1000)
        self.assertEqual(s["sell_value"], 150500)                     # the footnote-priced sale has no value
        self.assertEqual(s["sell_qty"], 1500)
        roles = {r["role_group"]: r for r in insiders.by_role(rows)}
        self.assertEqual(roles["officer"]["en"], "Officers")
        self.assertEqual(roles["board"]["pt"], "Conselho de Administração")
        self.assertEqual(roles["board"]["net_value"], 1000)
        months = {m["month"]: m for m in insiders.by_month(rows)}
        self.assertEqual(months["2026-10"]["sells"], 2)
        self.assertEqual(months["2026-09"]["buys"], 1)

    def _us(self, *docs):
        rows = [r for i, x in enumerate(docs) for r in f4.parse_form4(x, f"Q-{i}", "2026-10-03")["rows"]]
        res = {"company": "x", "cik": 1234567, "transactions": rows, "notes": [], "source": edgar.SOURCE}
        with mock.patch.object(config, "MODE", "live"), mock.patch.object(f4, "transactions", return_value=res):
            return insiders.insiders("ZZTE.US")

    def test_share_classes_not_added_up(self):
        r = self._us(doc(code="S", qty=1_000, price=170.0, date_="2026-10-01", security="Class A Common Stock"),
                     doc(code="S", qty=2_000, price=168.0, date_="2026-10-01", security="Class C Capital Stock"),
                     doc(code="P", qty=10, price=100.0, date_="2026-09-01", security="Class C Capital Stock"))
        s = r["summary"]
        self.assertEqual((s["buy_qty"], s["sell_qty"], s["net_qty"]), (None, None, None))
        self.assertEqual(s["sell_value"], 170_000 + 336_000)          # USD values still summed
        self.assertEqual(s["net_value"], 1_000 - 506_000)
        self.assertTrue(all(m["net_qty"] is None for m in r["by_month"]))
        self.assertTrue(all(g["sell_qty"] is None for g in r["by_role"]))
        self.assertTrue(any("mais de um título" in n and "Class C Capital Stock" in n for n in r["notes"]))

    def test_same_class_spelled_differently_still_summed(self):
        r = self._us(doc(code="S", qty=1_000, price=10.0, date_="2026-10-01", security="Common Stock"),
                     doc(code="S", qty=500, price=10.0, date_="2026-10-02", security="Common Stock, $0.01 par value"))
        self.assertEqual(r["summary"]["sell_qty"], 1_500)
        self.assertFalse(any("mais de um título" in n for n in r["notes"]))


# ------------------------------------------------------------------ route end to end (net mocked)

TICKERS = {"0": {"cik_str": 7654321, "ticker": "ZZUS", "title": "Zz Test Corp"}}


def sub_e2e():
    return {"name": "ZZ TEST CORP", "filings": {"recent": recent([
        ("0007654321-26-000002", "2026-10-20", "4", "xslF345X06/wk-form4_2.xml"),
        ("0007654321-26-000001", "2026-10-02", "4", "xslF345X06/wk-form4_1.xml"),
        ("0007654321-25-000001", "2024-01-02", "4", "xslF345X05/old.xml"),
    ]), "files": []}}


class RouteTest(unittest.TestCase):
    def test_end_to_end(self):
        bodies = {
            "https://www.sec.gov/files/company_tickers.json": json.dumps(TICKERS),
            "https://data.sec.gov/submissions/CIK0007654321.json": json.dumps(sub_e2e()),
            "https://www.sec.gov/Archives/edgar/data/7654321/000765432126000002/wk-form4_2.xml":
                doc(code="S", qty=300, price=50.0, date_="2026-10-17", period="2026-10-17", officer=True, director=False,
                    title="CFO", issuer="0007654321"),
            "https://www.sec.gov/Archives/edgar/data/7654321/000765432126000001/wk-form4_1.xml":
                doc(code="P", qty=100, price=40.0, date_="2026-09-30", period="2026-09-30", issuer="0007654321"),
        }
        seen = []

        def get_bytes(url, source, timeout=60, headers=None):
            seen.append(url)
            self.assertIn("User-Agent", headers or {})
            return bodies[url].encode("utf-8")

        with mock.patch.object(config, "MODE", "live"), \
                mock.patch.object(config, "SEC_USER_AGENT", "Test Runner test@example.invalid"), \
                mock.patch.object(net, "get_bytes", side_effect=get_bytes):
            r = insiders.h_insiders({"months": "6"}, "zzus.us")
            again = insiders.h_insiders({"months": "6"}, "ZZUS.US")
        self.assertEqual((r["market"], r["currency"], r["symbol"], r["fixture"]), ("US", "USD", "ZZUS.US", False))
        self.assertEqual(r["company"], "ZZ TEST CORP")
        self.assertEqual(len(r["transactions"]), 2)
        self.assertEqual(r["transactions"][0]["role"], "CFO")
        self.assertEqual(r["summary"]["buy_value"], 4000)
        self.assertEqual(r["summary"]["sell_value"], 15000)
        self.assertEqual(r["summary"]["net_value"], -11000)
        self.assertEqual(r["summary"]["basis"], "computed")
        self.assertEqual(r["notes"], [])
        self.assertEqual(r["latest_filing"], "2026-10-20")
        self.assertTrue(r["transactions"][0]["link"].endswith("/xslF345X06/wk-form4_2.xml"))
        self.assertNotIn("https://www.sec.gov/Archives/edgar/data/7654321/000765432125000001/old.xml", seen)  # outside
        self.assertEqual(len(seen), 4)                                # second call served from cache
        self.assertEqual(again["summary"], r["summary"])

    def test_route_pattern(self):
        pat = dict(insiders.ROUTES_GET)
        self.assertIn(r"^/api/insiders/([A-Za-z0-9.\-]+)$", pat)
        for path in ("/api/insiders/AAPL.US", "/api/insiders/BRK-B.US", "/api/insiders/PETR4"):
            self.assertTrue(re.match(r"^/api/insiders/([A-Za-z0-9.\-]+)$", path))
        self.assertIn("q: months=", insiders.h_insiders.__doc__)


# ------------------------------------------------------------------ fixtures

class FixtureTest(unittest.TestCase):
    def test_demo_us_offline(self):
        with mock.patch.object(config, "MODE", "live"), mock.patch.object(net, "get_bytes") as g, \
                mock.patch.object(net, "get_json") as j:
            r = insiders.h_insiders({}, "demo.us")
            g.assert_not_called()
            j.assert_not_called()
        self.assertTrue(r["fixture"])
        self.assertEqual((r["market"], r["currency"]), ("US", "USD"))
        self.assertIn("FIXTURE", r["source"])
        self.assertGreater(r["summary"]["buys"], 0)
        self.assertGreater(r["summary"]["sells"], 0)
        self.assertTrue(any(t["kind"] == "other" for t in r["transactions"]))
        self.assertTrue(all("FICT" in (t["name"] or "") for t in r["transactions"]))
        self.assertTrue(any(" / " in (t["name"] or "") for t in r["transactions"]))  # joint filing
        sells = [t for t in r["transactions"] if t["kind"] == "sell"]
        self.assertTrue(any(t["price"] is None for t in sells))       # footnote-only price
        self.assertTrue(any(t["amendment"] and t["price"] == 161.5 for t in sells))  # 4/A replaced the original
        self.assertFalse(any(t["price"] == 160.0 for t in sells))
        self.assertEqual({g["role_group"] for g in r["by_role"]} - {"officer", "board", "tenPercent", "other"}, set())
        a = insiders.h_insiders({"months": "3"}, "DEMO.US")
        self.assertLess(len(a["transactions"]), len(r["transactions"]))

    def test_fixtures_mode_only_demo(self):
        with mock.patch.object(config, "MODE", "fixtures"), mock.patch.object(net, "get_bytes") as g:
            with self.assertRaises(LookupError):
                insiders.insiders("AAPL.US")
            self.assertTrue(insiders.insiders("DEMO.US")["fixture"])
            g.assert_not_called()

    def test_br_response_marks_market(self):
        from personalbb_worker import fixtures
        r = insiders.h_insiders({}, fixtures.TICKER)
        self.assertEqual((r["market"], r["currency"]), ("BR", "BRL"))


if __name__ == "__main__":
    unittest.main()
