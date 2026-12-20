import time
import unittest
from examples.concrete_agents.jwt_gateway import verify_gateway_jwt, execute_with_verified_jwt

try:
    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives import serialization
except ImportError:
    jwt = None


@unittest.skipIf(jwt is None, "optional PyJWT[crypto] not installed")
class JWTGatewayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.private_key = key.private_bytes(serialization.Encoding.PEM,
                                             serialization.PrivateFormat.PKCS8,
                                             serialization.NoEncryption()).decode()
        cls.public_key = key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()

    def token(self, **overrides):
        now = int(time.time())
        claims = {"sub": "svc:finance", "tenant": "alpha", "iss": "https://issuer.example",
                  "aud": "finance-a2a", "iat": now, "exp": now + 300}
        claims.update(overrides)
        return jwt.encode(claims, self.private_key, algorithm="RS256")

    def verify(self, token):
        return verify_gateway_jwt(token, verification_key=self.public_key,
                                  issuer="https://issuer.example", audience="finance-a2a")

    def test_verified_token_executes_read_only(self):
        output = execute_with_verified_jwt(
            '{"tenant":"alpha","carrier":null}', self.token(),
            verification_key=self.public_key, issuer="https://issuer.example",
            audience="finance-a2a")
        self.assertEqual(output["writes"], 0)
        self.assertIn("INV-101", str(output))

    def test_rejects_expired_token(self):
        with self.assertRaises(PermissionError):
            self.verify(self.token(exp=int(time.time()) - 30))

    def test_rejects_wrong_audience_and_issuer(self):
        for claims in ({"aud": "other"}, {"iss": "https://attacker.example"}):
            with self.subTest(claims=claims), self.assertRaises(PermissionError):
                self.verify(self.token(**claims))

    def test_rejects_unsigned_token(self):
        claims = {"sub": "svc:finance", "tenant": "alpha", "iss": "https://issuer.example",
                  "aud": "finance-a2a", "iat": int(time.time()), "exp": int(time.time()) + 300}
        with self.assertRaises(PermissionError):
            self.verify(jwt.encode(claims, key="", algorithm="none"))

    def test_rejects_cross_tenant_even_with_valid_signature(self):
        with self.assertRaisesRegex(PermissionError, "tenant mismatch"):
            execute_with_verified_jwt(
                '{"tenant":"beta","carrier":null}', self.token(),
                verification_key=self.public_key, issuer="https://issuer.example",
                audience="finance-a2a")

    def test_rejects_missing_required_claim(self):
        with self.assertRaises(PermissionError):
            self.verify(self.token(sub=None))

    def test_rejects_unsupported_algorithms(self):
        with self.assertRaises(PermissionError):
            verify_gateway_jwt(self.token(), verification_key=self.public_key,
                               issuer="https://issuer.example", audience="finance-a2a",
                               algorithms=("HS256",))


if __name__ == "__main__":
    unittest.main()
