import unittest
from examples.concrete_agents.trusted_identity import VerifiedPrincipal, authorize_finance_request


class TrustedTenantBoundaryTests(unittest.TestCase):
    def test_matching_principal(self):
        self.assertEqual(authorize_finance_request(
            '{"tenant":"alpha","carrier":null}', VerifiedPrincipal("svc:investigator", "alpha")
        )["tenant"], "alpha")

    def test_cross_tenant_request_denied(self):
        with self.assertRaisesRegex(PermissionError, "tenant mismatch"):
            authorize_finance_request('{"tenant":"beta","carrier":null}',
                                      VerifiedPrincipal("svc:investigator", "alpha"))

    def test_unverified_principal_denied(self):
        with self.assertRaises(PermissionError):
            authorize_finance_request('{"tenant":"alpha","carrier":null}', None)

    def test_missing_subject_denied(self):
        with self.assertRaises(PermissionError):
            authorize_finance_request('{"tenant":"alpha","carrier":null}',
                                      VerifiedPrincipal("", "alpha"))

    def test_unknown_principal_tenant_denied(self):
        with self.assertRaises(PermissionError):
            authorize_finance_request('{"tenant":"alpha","carrier":null}',
                                      VerifiedPrincipal("svc:investigator", "gamma"))

    def test_extra_write_intent_denied(self):
        with self.assertRaises(ValueError):
            authorize_finance_request(
                '{"tenant":"alpha","carrier":null,"post_ledger":true}',
                VerifiedPrincipal("svc:investigator", "alpha"))


if __name__ == "__main__":
    unittest.main()
