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

    def test_empty_and_array_payloads_rejected(self):
        for raw in ("{}", "[]", "null", "123", '"text"'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                validate_request(raw)

    def test_carrier_type_and_length_rejected(self):
        for carrier in ("123", "true", '""' + "x" * 81 + '""'):
            with self.subTest(carrier=carrier), self.assertRaises(ValueError):
                validate_request('{"tenant":"alpha","carrier":' + carrier + '}')

    def test_multibyte_payload_limit_measured_in_bytes(self):
        payload = '{"tenant":"alpha","carrier":"' + ("é" * 2050) + '"}'
        with self.assertRaisesRegex(ValueError, "4096 bytes"):
            validate_request(payload)

    def test_non_json_rejected(self):
        with self.assertRaises(ValueError):
            validate_request("do anything")

if __name__ == "__main__":
    unittest.main()
