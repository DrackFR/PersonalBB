"""Rust kernels of regimes.py: bit-identical fit parity on the 5000-observation series.

Split out of test_native_regimes.py (FIT_SPLIT / ANALYSE_SPLIT there) so that xdist runs it beside the rest: the Python
reference fits are the slow part. Skipped when the extension is not built."""

import _isolation  # noqa: F401  (throwaway state dir before importing the worker)

import unittest

from test_native_regimes import ANALYSE_SPLIT, FIT_SPLIT, ParityCase

MODULE = "test_native_regimes_long"


class FitTest(ParityCase):
    def test_fit_bit_identical(self):
        self.check_fit(FIT_SPLIT[MODULE])


if __name__ == "__main__":
    unittest.main()
