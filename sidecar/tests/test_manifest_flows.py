"""G2 guard: every HTTP-contracted response gets an execution manifest (C12) and every manifest flow belongs to a
contract. A contract added without a manifest.FLOWS entry would otherwise silently carry no manifest."""

from _isolation import TMP as _TMP  # noqa: F401  (must come before personalbb_worker)

import unittest

from personalbb_worker import manifest
from personalbb_worker.contracts.schemas import CONTRACTS


class ContractsHaveManifestFlows(unittest.TestCase):
    def test_every_http_contract_has_a_flow_and_every_flow_a_contract(self):
        http = {c.tag for c in CONTRACTS if c.routes}  # ask_sql.v1 is in-process only (no route)
        flows = set(manifest.FLOWS)
        self.assertEqual(sorted(http - flows), [], "contracted routes without a manifest.FLOWS entry (C12)")
        self.assertEqual(sorted(flows - {c.tag for c in CONTRACTS}), [], "manifest.FLOWS entries without a contract")


if __name__ == "__main__":
    unittest.main()
