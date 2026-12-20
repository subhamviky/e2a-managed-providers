import json
import unittest
from examples.concrete_agents.a2a_sdk_specialist import validate_request

class A2ASpecialistContractTests(unittest.TestCase):
    def test_valid_synthetic_request(self):
        self.assertEqual(validate_request('{"tenant":"alpha","carrier":null}'),
                         {"tenant": "alpha", "carrier": None})

    def test_cross_tenant_rejected(self):
        with self.assertRaises(ValueError):
            validate_request('{"tenant":"another","carrier":null}')

    def test_extra_fields_rejected(self):
        with self.assertRaises(ValueError):
            validate_request('{"tenant":"alpha","carrier":null,"post_ledger":true}')

    def test_oversized_request_rejected_before_json_parse(self):
        with self.assertRaisesRegex(ValueError, "4096 bytes"):
            validate_request(" " * 4097)

    def test_non_string_request_rejected(self):
        with self.assertRaises(ValueError):
            validate_request(None)

    def test_non_json_rejected(self):
        with self.assertRaises(ValueError):
            validate_request("do anything")

if __name__ == "__main__":
    unittest.main()
