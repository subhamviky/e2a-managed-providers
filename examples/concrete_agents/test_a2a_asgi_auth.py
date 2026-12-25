import time
import unittest
from examples.concrete_agents.a2a_asgi_auth import authenticated_asgi_app, verified_claims

try:
    import jwt
    from cryptography.hazmat.primitives.asymmetric import ec, rsa
    from cryptography.hazmat.primitives import serialization
except ImportError:
    jwt = None


@unittest.skipIf(jwt is None, "optional PyJWT[crypto] not installed")
class ASGIAuthenticationTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.private = key.private_bytes(serialization.Encoding.PEM,
                                        serialization.PrivateFormat.PKCS8,
                                        serialization.NoEncryption()).decode()
        cls.public = key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()

    def token(self, **changes):
        now = int(time.time())
        claims = {"sub": "svc:finance", "tenant": "alpha", "iss": "https://issuer.example",
                  "aud": "finance-a2a", "iat": now, "exp": now + 300}
        claims.update(changes)
        return jwt.encode(claims, self.private, algorithm="RS256")

    @classmethod
    def ec_keys(cls):
        key = ec.generate_private_key(ec.SECP256R1())
        private = key.private_bytes(serialization.Encoding.PEM,
                                    serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()).decode()
        public = key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
        return private, public

    async def call(self, headers, verification_key=None):
        observed = []
        async def downstream(scope, receive, send):
            observed.append(verified_claims.get())
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})
        gateway = authenticated_asgi_app(
            downstream, verification_key=verification_key or self.public,
            issuer="https://issuer.example", audience="finance-a2a")
        events = []
        async def send(event):
            events.append(event)
        await gateway({"type": "http", "headers": headers, "path": "/"},
                      lambda: None, send)
        return events, observed

    async def test_valid_token_reaches_downstream_with_verified_claims(self):
        events, observed = await self.call([(b"authorization", ("Bearer " + self.token()).encode())])
        self.assertEqual(events[0]["status"], 200)
        self.assertEqual(observed[0]["tenant"], "alpha")
        self.assertIsNone(verified_claims.get())

    async def test_es256_token_with_ec_key_reaches_downstream(self):
        # EMP-014: an EC P-256 key must verify ES256, not be held to RS256.
        private, public = self.ec_keys()
        now = int(time.time())
        token = jwt.encode({"sub": "svc:finance", "tenant": "alpha",
                            "iss": "https://issuer.example", "aud": "finance-a2a",
                            "iat": now, "exp": now + 300}, private, algorithm="ES256")
        events, observed = await self.call(
            [(b"authorization", ("Bearer " + token).encode())], verification_key=public)
        self.assertEqual(events[0]["status"], 200)
        self.assertEqual(observed[0]["tenant"], "alpha")

    async def test_unsupported_key_type_refuses_to_start(self):
        key = ec.generate_private_key(ec.SECP384R1())
        public = key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
        with self.assertRaises(ValueError):
            authenticated_asgi_app(lambda *a: None, verification_key=public,
                                   issuer="https://issuer.example", audience="finance-a2a")

    async def test_missing_duplicate_and_invalid_credentials_rejected(self):
        valid = (b"authorization", ("Bearer " + self.token()).encode())
        for headers in ([], [valid, valid], [(b"authorization", b"Bearer forged")],
                        [(b"authorization", ("Bearer " + self.token(aud="other")).encode())],
                        [(b"authorization", b"Basic abc")]):
            with self.subTest(headers=len(headers)):
                events, observed = await self.call(headers)
                self.assertEqual(events[0]["status"], 401)
                self.assertEqual(observed, [])


if __name__ == "__main__":
    unittest.main()
