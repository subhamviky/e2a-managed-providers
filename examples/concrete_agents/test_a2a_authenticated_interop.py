"""Full loopback A2A SDK roundtrip through opt-in JWT-authenticated ASGI app."""
import asyncio
import json
import os
import socket
import threading
import time
import unittest
from unittest.mock import patch

try:
    import jwt
    import uvicorn
    import a2a
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives import serialization
except ImportError:
    jwt = None


@unittest.skipIf(jwt is None, "optional A2A SDK, uvicorn and PyJWT[crypto] required")
class AuthenticatedA2AInteropTests(unittest.TestCase):
    def test_signed_sdk_roundtrip_and_cross_tenant_rejection(self):
        from examples.concrete_agents.a2a_sdk_specialist import create_authenticated_app
        from examples.concrete_agents.a2a_sdk_client import investigate
        import httpx

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        private = key.private_bytes(serialization.Encoding.PEM,
                                    serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()).decode()
        public = key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
        now = int(time.time())
        token = jwt.encode({"sub": "svc:finance", "tenant": "alpha",
                            "iss": "https://issuer.example", "aud": "finance-a2a",
                            "iat": now, "exp": now + 300}, private, algorithm="RS256")

        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        with patch.dict(os.environ, {"CONCRETE_A2A_PORT": str(port)}):
            app = create_authenticated_app(verification_key=public,
                                           issuer="https://issuer.example",
                                           audience="finance-a2a")
        server = uvicorn.Server(uvicorn.Config(
            app, host="127.0.0.1", port=port, log_level="error", lifespan="off"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.05)
            self.assertTrue(server.started)
            url = f"http://127.0.0.1:{port}"
            result = asyncio.run(investigate(url, bearer_token=token))
            payload = json.dumps(result["response"])
            self.assertIn("INV-101", payload)
            self.assertIn("writes", payload)
            self.assertNotIn("INV-999", payload)

            denied = asyncio.run(investigate(url, tenant="beta", bearer_token=token))
            denied_payload = json.dumps(denied["response"])
            self.assertIn("rejected", denied_payload)
            self.assertNotIn("INV-999", denied_payload)

            with httpx.Client(timeout=5) as http:
                response = http.get(url + "/.well-known/agent-card.json")
                self.assertEqual(response.status_code, 401)
                response = http.get(url + "/.well-known/agent-card.json",
                                    headers={"Authorization": "Bearer forged"})
                self.assertEqual(response.status_code, 401)
        finally:
            server.should_exit = True
            thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
