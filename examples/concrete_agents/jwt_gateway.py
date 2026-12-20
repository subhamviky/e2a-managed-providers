"""Optional JWT verification for a trusted A2A gateway.

Requires PyJWT and a configured verification key supplied out-of-band.
Never derive verification keys, issuer or audience from token claims.
"""
from examples.concrete_agents.tenants import is_allowed_tenant
from examples.concrete_agents.verified_gateway_adapter import execute_with_verified_gateway_claims


def verify_gateway_jwt(token: str, *, verification_key: str, issuer: str,
                       audience: str, algorithms: tuple[str, ...] = ("RS256",)) -> dict:
    if not isinstance(token, str) or not token or len(token) > 8192:
        raise PermissionError("invalid bearer token")
    if not verification_key or not issuer or not audience:
        raise PermissionError("gateway verifier configuration required")
    if not algorithms or any(alg not in ("RS256", "ES256") for alg in algorithms):
        raise PermissionError("unsupported verification algorithm")
    try:
        import jwt
        claims = jwt.decode(token, key=verification_key, algorithms=list(algorithms),
                            issuer=issuer, audience=audience,
                            options={"require": ["exp", "iat", "iss", "aud", "sub", "tenant"]})
    except ImportError as exc:
        raise RuntimeError("Install optional PyJWT[crypto] to verify gateway tokens") from exc
    except jwt.PyJWTError as exc:
        raise PermissionError("JWT verification failed") from exc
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
