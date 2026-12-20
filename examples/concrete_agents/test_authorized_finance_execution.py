import unittest
from examples.concrete_agents.authorized_finance_execution import investigate_as_principal
from examples.concrete_agents.trusted_identity import VerifiedPrincipal


class AuthorizedFinanceExecutionTests(unittest.TestCase):
    def test_matching_principal_can_read_synthetic_findings(self):
        output = investigate_as_principal(
            '{"tenant":"alpha","carrier":null}', VerifiedPrincipal("svc:finance", "alpha"))
        self.assertEqual(output["tenant"], "alpha")
        self.assertEqual(output["writes"], 0)
        self.assertIn("INV-101", str(output))

    def test_tenant_spoofing_rejected_before_domain_execution(self):
        with self.assertRaisesRegex(PermissionError, "tenant mismatch"):
            investigate_as_principal(
                '{"tenant":"beta","carrier":null}', VerifiedPrincipal("svc:finance", "alpha"))

    def test_no_verified_principal_rejected(self):
        with self.assertRaises(PermissionError):
            investigate_as_principal('{"tenant":"alpha","carrier":null}', None)

    def test_write_intent_rejected(self):
        with self.assertRaises(ValueError):
            investigate_as_principal(
                '{"tenant":"alpha","carrier":null,"post_ledger":true}',
                VerifiedPrincipal("svc:finance", "alpha"))


if __name__ == "__main__":
    unittest.main()
