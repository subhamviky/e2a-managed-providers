import time
import unittest
from examples.concrete_agents.jwt_gateway import (
    algorithm_for_verification_key, verify_gateway_jwt, execute_with_verified_jwt)

try:
    import jwt
    from cryptography.hazmat.primitives.asymmetric import ec, rsa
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

    def test_time_claims(self):
        now = int(time.time())
        accepted = {
            "five minutes": {"iat": now, "exp": now + 300},
            "at the cap": {"iat": now, "exp": now + 900},
            "past nbf": {"nbf": now - 5},
            "nbf equals iat": {"nbf": now},
        }
        for label, claims in accepted.items():
            with self.subTest(accepted=label):
                self.assertEqual(self.verify(self.token(**claims))["tenant"], "alpha")
        rejected = {
            "future nbf": {"nbf": now + 120},
            "future iat": {"iat": now + 120, "exp": now + 400},
            "exp before iat": {"iat": now - 10, "exp": now - 20},
            "over the cap": {"iat": now, "exp": now + 901},
            "thirty days": {"iat": now, "exp": now + 30 * 86400},
            "old long token still unexpired": {"iat": now - 3000, "exp": now + 600},
            "nbf at exp": {"nbf": now + 300},
            "string nbf": {"nbf": "soon"},
        }
        for label, claims in rejected.items():
            with self.subTest(rejected=label), self.assertRaises(PermissionError):
                self.verify(self.token(**claims))

    def test_lifetime_cap_is_configurable_within_bounds(self):
        now = int(time.time())
        token = self.token(iat=now, exp=now + 1800)
        with self.assertRaises(PermissionError):
            self.verify(token)
        claims = verify_gateway_jwt(token, verification_key=self.public_key,
                                    issuer="https://issuer.example", audience="finance-a2a",
                                    max_lifetime_seconds=1800)
        self.assertEqual(claims["sub"], "svc:finance")
        for cap in (0, -1, 3601, 900.0, True, "900", None):
            with self.subTest(cap=cap), self.assertRaises(PermissionError):
                verify_gateway_jwt(self.token(), verification_key=self.public_key,
                                   issuer="https://issuer.example", audience="finance-a2a",
                                   max_lifetime_seconds=cap)

    def test_algorithm_derived_from_key_type(self):
        self.assertEqual(algorithm_for_verification_key(self.public_key), "RS256")
        ec_key = ec.generate_private_key(ec.SECP256R1())
        ec_private = ec_key.private_bytes(serialization.Encoding.PEM,
                                          serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()).decode()
        ec_public = ec_key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
        self.assertEqual(algorithm_for_verification_key(ec_public), "ES256")
        now = int(time.time())
        token = jwt.encode({"sub": "svc:finance", "tenant": "alpha",
                            "iss": "https://issuer.example", "aud": "finance-a2a",
                            "iat": now, "exp": now + 300}, ec_private, algorithm="ES256")
        # No algorithms argument: the EC key alone selects ES256.
        claims = verify_gateway_jwt(token, verification_key=ec_public,
                                    issuer="https://issuer.example", audience="finance-a2a")
        self.assertEqual(claims["tenant"], "alpha")
        # execute_with_verified_jwt has the same derivation (EMP-014).
        output = execute_with_verified_jwt(
            '{"tenant":"alpha","carrier":null}', token, verification_key=ec_public,
            issuer="https://issuer.example", audience="finance-a2a")
        self.assertEqual(output["writes"], 0)
        # An explicit list that excludes the key's algorithm is refused, and
        # listing both never widens an RSA key to ES256.
        with self.assertRaises(PermissionError):
            verify_gateway_jwt(token, verification_key=ec_public,
                               issuer="https://issuer.example", audience="finance-a2a",
                               algorithms=("RS256",))
        with self.assertRaises(PermissionError):
            verify_gateway_jwt(token, verification_key=self.public_key,
                               issuer="https://issuer.example", audience="finance-a2a",
                               algorithms=("RS256", "ES256"))

    def test_rejects_unsupported_algorithms(self):
        with self.assertRaises(PermissionError):
            verify_gateway_jwt(self.token(), verification_key=self.public_key,
                               issuer="https://issuer.example", audience="finance-a2a",
                               algorithms=("HS256",))


if __name__ == "__main__":
    unittest.main()
