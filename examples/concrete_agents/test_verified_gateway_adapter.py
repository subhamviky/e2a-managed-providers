import unittest
from examples.concrete_agents.verified_gateway_adapter import (
    execute_with_verified_gateway_claims, principal_from_verified_gateway_claims)


class VerifiedGatewayAdapterTests(unittest.TestCase):
    def test_valid_verified_claims(self):
        output = execute_with_verified_gateway_claims(
            '{"tenant":"alpha","carrier":null}', {"sub": "svc:finance", "tenant": "alpha"})
        self.assertEqual(output["writes"], 0)
        self.assertIn("INV-101", str(output))

    def test_cross_tenant_denied(self):
        with self.assertRaisesRegex(PermissionError, "tenant mismatch"):
            execute_with_verified_gateway_claims(
                '{"tenant":"beta","carrier":null}', {"sub": "svc:finance", "tenant": "alpha"})

    def test_invalid_claim_shapes_fail_closed(self):
        for claims in (None, {}, {"sub": "svc"}, {"sub": "", "tenant": "alpha"},
                       {"sub": "svc", "tenant": "gamma"},
                       {"sub": "svc", "tenant": "alpha", "admin": True},
                       {"sub": 123, "tenant": "alpha"}):
            with self.subTest(claims=claims), self.assertRaises(PermissionError):
                principal_from_verified_gateway_claims(claims)

    def test_write_intent_denied(self):
        with self.assertRaises(ValueError):
            execute_with_verified_gateway_claims(
                '{"tenant":"alpha","carrier":null,"post_ledger":true}',
                {"sub": "svc:finance", "tenant": "alpha"})


if __name__ == "__main__":
    unittest.main()
