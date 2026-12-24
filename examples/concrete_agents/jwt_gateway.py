"""Optional JWT verification for a trusted A2A gateway.

Requires PyJWT and a configured verification key supplied out-of-band.
Never derive verification keys, issuer or audience from token claims.

Time claims: PyJWT rejects an expired token, a future ``iat``, a future or
non-numeric ``nbf`` and ``exp`` before ``iat`` (no leeway); the tests pin that.
An ``nbf`` at or after ``exp`` is therefore rejected too, because an unexpired
token with such an ``nbf`` has a future ``nbf``. ``nbf`` stays optional because
many identity providers omit it. This module adds a cap on the token lifetime
(``exp - iat``): ``max_lifetime_seconds``, 15 minutes by default, at most 1 hour.
"""
from numbers import Real

from examples.concrete_agents.tenants import is_allowed_tenant
from examples.concrete_agents.verified_gateway_adapter import execute_with_verified_gateway_claims

DEFAULT_MAX_LIFETIME_SECONDS = 900
MAX_LIFETIME_CEILING_SECONDS = 3600


def _number(value: object) -> bool:
    return isinstance(value, Real) and not isinstance(value, bool)


def algorithm_for_verification_key(verification_key: str) -> str:
    """The one JWS algorithm that fits the configured public key.

    RSA keys verify RS256 and EC P-256 keys verify ES256. Anything else
    (another curve, Ed25519, a private key, unparseable PEM) is refused, so a
    server configured with an EC key can never start and then reject every
    valid ES256 token because RS256 was assumed (EMP-014).
    """
    try:
        from cryptography.hazmat.primitives.asymmetric import ec, rsa
        from cryptography.hazmat.primitives.serialization import load_pem_public_key
    except ImportError as exc:
        raise RuntimeError("Install optional PyJWT[crypto] to verify gateway tokens") from exc
    try:
        key = load_pem_public_key(verification_key.encode())
    except (ValueError, TypeError) as exc:
        raise PermissionError("JWT verification key is not a PEM public key") from exc
    if isinstance(key, rsa.RSAPublicKey):
        return "RS256"
    if isinstance(key, ec.EllipticCurvePublicKey) and isinstance(key.curve, ec.SECP256R1):
        return "ES256"
    raise PermissionError("unsupported JWT verification key: RSA (RS256) or EC P-256 (ES256) required")


def verify_gateway_jwt(token: str, *, verification_key: str, issuer: str,
                       audience: str, algorithms: tuple[str, ...] | None = None,
                       max_lifetime_seconds: int = DEFAULT_MAX_LIFETIME_SECONDS) -> dict:
    if not isinstance(token, str) or not token or len(token) > 8192:
        raise PermissionError("invalid bearer token")
    if not verification_key or not issuer or not audience:
        raise PermissionError("gateway verifier configuration required")
    if algorithms is not None and (
            not algorithms or any(alg not in ("RS256", "ES256") for alg in algorithms)):
        raise PermissionError("unsupported verification algorithm")
    # Only the algorithm matching the configured key type is ever allowed,
    # even if the caller lists both: an RSA key must not verify ES256 and
    # an EC key must not be held to RS256.
    algorithm = algorithm_for_verification_key(verification_key)
    if algorithms is not None and algorithm not in algorithms:
        raise PermissionError("verification algorithm does not match the configured key")
    algorithms = (algorithm,)
    if (type(max_lifetime_seconds) is not int
            or not 1 <= max_lifetime_seconds <= MAX_LIFETIME_CEILING_SECONDS):
        raise PermissionError("token lifetime cap must be 1 to 3600 seconds")
    try:
        import jwt
        claims = jwt.decode(token, key=verification_key, algorithms=list(algorithms),
                            issuer=issuer, audience=audience,
                            options={"require": ["exp", "iat", "iss", "aud", "sub", "tenant"]})
    except ImportError as exc:
        raise RuntimeError("Install optional PyJWT[crypto] to verify gateway tokens") from exc
    except jwt.PyJWTError as exc:
        raise PermissionError("JWT verification failed") from exc
    issued, expires = claims.get("iat"), claims.get("exp")
    if not _number(issued) or not _number(expires):
        raise PermissionError("numeric iat and exp required")
    if not 0 < expires - issued <= max_lifetime_seconds:
        raise PermissionError("token lifetime exceeds the configured cap")
    if not isinstance(claims.get("sub"), str) or not claims["sub"].strip():
        raise PermissionError("verified subject required")
    if not is_allowed_tenant(claims.get("tenant")):
        raise PermissionError("verified tenant required")
    return {"sub": claims["sub"], "tenant": claims["tenant"]}


def execute_with_verified_jwt(raw_request: str, token: str, *,
                              verification_key: str, issuer: str, audience: str) -> dict:
    claims = verify_gateway_jwt(token, verification_key=verification_key,
                                issuer=issuer, audience=audience)
    return execute_with_verified_gateway_claims(raw_request, claims)
