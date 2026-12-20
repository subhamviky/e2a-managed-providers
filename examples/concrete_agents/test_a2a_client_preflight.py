"""Client-side preflight constraints for the synthetic loopback A2A example."""
import asyncio
import unittest
from examples.concrete_agents.a2a_sdk_client import investigate


class A2AClientPreflightTests(unittest.TestCase):
    def test_rejects_non_loopback_target_before_sdk_import(self):
        for url in ("https://example.org", "http://192.0.2.10:8766", "http://evil.local:8766"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                asyncio.run(investigate(url))

    def test_rejects_malformed_loopback_lookalikes(self):
        for url in (
            "http://127.0.0.1:8766@evil.example",
            "http://localhost:8766@evil.example",
            "http://127.0.0.1:8766.evil.example",
            "http://127.0.0.1:8766/path",
            "http://127.0.0.1:8766/?x=1",
            "http://127.0.0.1:8766/#frag",
            "http://127.0.0.1:bad",
            "http://127.0.0.1:99999",
            "http://user:pass@127.0.0.1:8766",
            "https://127.0.0.1:8766",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                asyncio.run(investigate(url))

    def test_does_not_use_deprecated_a2a_client(self):
        # Runs without the SDK: the client must be built with ClientFactory.
        import ast
        from pathlib import Path
        tree = ast.parse((Path(__file__).parent / "a2a_sdk_client.py").read_text())
        names = {alias.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
                 for alias in node.names}
        self.assertNotIn("A2AClient", names)
        self.assertIn("ClientFactory", names)
        called = {node.func.id for node in ast.walk(tree)
                  if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
        self.assertNotIn("A2AClient", called)

    def test_rejects_unknown_synthetic_tenant_before_sdk_import(self):
        with self.assertRaisesRegex(ValueError, "unknown synthetic tenant"):
            asyncio.run(investigate("http://127.0.0.1:8766", tenant="other"))


if __name__ == "__main__":
    unittest.main()
