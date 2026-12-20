"""Client-side preflight constraints for the synthetic loopback A2A example."""
import asyncio
import unittest
from examples.concrete_agents.a2a_sdk_client import investigate


class A2AClientPreflightTests(unittest.TestCase):
    def test_rejects_non_loopback_target_before_sdk_import(self):
        for url in ("https://example.org", "http://192.0.2.10:8766", "http://evil.local:8766"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                asyncio.run(investigate(url))

    def test_rejects_unknown_synthetic_tenant_before_sdk_import(self):
        with self.assertRaisesRegex(ValueError, "unknown synthetic tenant"):
            asyncio.run(investigate("http://127.0.0.1:8766", tenant="other"))


if __name__ == "__main__":
    unittest.main()
