"""REIT-style classes for FIIs and US REITs (reitclass.py)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import unittest

from personalbb_worker import reitclass as R


class Classify(unittest.TestCase):
    def test_fii_segments(self):
        cases = {
            ("Logística", "tijolo"): "IND", ("Lajes Corporativas", "tijolo"): "OFF",
            ("Shoppings", "tijolo"): "RET", ("Títulos e Val. Mob.", "papel"): "MTG",
            ("Fundo de Fundos", "fof"): "FOF", ("Híbrido", "hibrido"): "DIV", ("Hospital", "tijolo"): "HLT",
            ("Residencial", "tijolo"): "RES", ("Agências de Bancos", "tijolo"): "BNK", ("Hotel", "tijolo"): "HOT",
            ("Educacional", "tijolo"): "EDU",
        }
        for (seg, typ), code in cases.items():
            self.assertEqual(R.classify(seg, typ), code, seg)

    def test_type_decides_when_segment_is_generic(self):
        self.assertEqual(R.classify("Outros", "papel"), "MTG")
        self.assertEqual(R.classify("Outros", "fof"), "FOF")
        self.assertEqual(R.classify("Outros", "tijolo"), "OTH")
        self.assertEqual(R.classify(None, None), "OTH")

    def test_paper_and_fof_types_beat_the_segment(self):
        self.assertEqual(R.classify("Logística", "papel"), "MTG")
        self.assertEqual(R.classify("Multicategoria", "fof"), "FOF")
        self.assertEqual(R.classify("Logística", "tijolo"), "IND")

    def test_gics_subindustries(self):
        cases = {"Industrial REITs": "IND", "Office REITs": "OFF", "Retail REITs": "RET",
                 "Multi-Family Residential REITs": "RES", "Health Care REITs": "HLT", "Data Center REITs": "DC",
                 "Self-Storage REITs": "STO", "Telecom Tower REITs": "TWR", "Hotel & Resort REITs": "HOT",
                 "Timber REITs": "TIM", "Diversified REITs": "DIV", "Mortgage REITs": "MTG"}
        for g, code in cases.items():
            self.assertEqual(R.classify(g), code, g)

    def test_short_keywords_match_whole_words_only(self):
        self.assertEqual(R.classify("CRI"), "MTG")
        self.assertNotEqual(R.classify("Escritórios e crianças"), "MTG")

    def test_labels_and_table(self):
        self.assertEqual(R.label("IND"), "Logístico e industrial")
        self.assertEqual(R.label("IND", "en"), "Industrial & logistics")
        self.assertEqual(R.label("???"), "Outros")
        self.assertEqual(R.gics("MTG"), "Mortgage REITs")
        self.assertEqual({r["code"] for r in R.table()}, set(R.CLASSES))


if __name__ == "__main__":
    unittest.main()
