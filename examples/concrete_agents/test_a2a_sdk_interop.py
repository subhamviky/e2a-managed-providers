"""Optional full local A2A SDK client/server integration test.

Only run when a2a-sdk and uvicorn are installed. This is not a cloud test.
"""
import asyncio
import json
import socket
import threading
import time
import unittest
import warnings

class A2AInteropTests(unittest.TestCase):
    def test_official_sdk_roundtrip(self):
        try:
            import a2a
            import uvicorn
        except ImportError:
            self.skipTest("optional A2A SDK/server not installed")
        from examples.concrete_agents.a2a_sdk_specialist import create_app
        from examples.concrete_agents.a2a_sdk_client import investigate

        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        import os
        previous = os.environ.get("CONCRETE_A2A_PORT")
        os.environ["CONCRETE_A2A_PORT"] = str(port)
        try:
            app = create_app()
            config = uvicorn.Config(app, host="127.0.0.1", port=port,
                                    log_level="error", lifespan="off")
            server = uvicorn.Server(config)
            thread = threading.Thread(target=server.run, daemon=True)
            thread.start()
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.05)
            self.assertTrue(server.started, "A2A server failed to start")
            try:
                with warnings.catch_warnings(record=True) as caught:
                    warnings.simplefilter("always")
                    result = asyncio.run(investigate(f"http://127.0.0.1:{port}"))
                self.assertFalse([w for w in caught if "A2AClient is deprecated" in str(w.message)],
                                 "client still uses the deprecated A2AClient")
                self.assertEqual(result["agent_card_name"], "Synthetic Finance Investigator")
                payload = json.dumps(result["response"])
                self.assertIn("INV-101", payload)
                self.assertIn("writes", payload)
                self.assertNotIn("INV-102", payload, "zero-delta invoice should not appear in discrepancy findings")
                self.assertNotIn("INV-999", payload, "alpha response leaked beta invoice")

                beta = asyncio.run(investigate(f"http://127.0.0.1:{port}",
                                               tenant="beta", carrier="C1"))
                beta_payload = json.dumps(beta["response"])
                self.assertIn("INV-999", beta_payload)
                self.assertNotIn("INV-101", beta_payload, "beta response leaked alpha invoice")

                filtered = asyncio.run(investigate(f"http://127.0.0.1:{port}",
                                                   tenant="alpha", carrier="C2"))
                filtered_payload = json.dumps(filtered["response"])
                self.assertIn("INV-103", filtered_payload)
                self.assertNotIn("INV-101", filtered_payload, "carrier filter ignored")
            finally:
                server.should_exit = True
                thread.join(timeout=5)
        finally:
            if previous is None:
                os.environ.pop("CONCRETE_A2A_PORT", None)
            else:
                os.environ["CONCRETE_A2A_PORT"] = previous

if __name__ == "__main__":
    unittest.main()
