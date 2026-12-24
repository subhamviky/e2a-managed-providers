"""Opt-in ASGI bearer-token boundary for the official A2A SDK demo.

The wrapper verifies JWT before delegating to the SDK application. The verified
claims travel through a context variable scoped to the current ASGI request.
"""
from contextvars import ContextVar
from examples.concrete_agents.jwt_gateway import algorithm_for_verification_key, verify_gateway_jwt

verified_claims = ContextVar("a2a_verified_claims", default=None)


def authenticated_asgi_app(app, *, verification_key: str, issuer: str, audience: str):
    if not verification_key or not issuer or not audience:
        raise ValueError("JWT verifier configuration required")
    # Derive the one allowed algorithm from the key type now, at start-up:
    # an EC P-256 key means ES256, an RSA key RS256, and any other key type
    # refuses to start instead of rejecting every token with 401 (EMP-014).
    try:
        algorithms = (algorithm_for_verification_key(verification_key),)
    except PermissionError as exc:
        raise ValueError(str(exc)) from exc

    async def gateway(scope, receive, send):
        if scope["type"] != "http":
            await app(scope, receive, send)
            return
        headers = [(k.lower(), v) for k, v in scope.get("headers", []) if k.lower() == b"authorization"]
        try:
            if len(headers) != 1:
                raise PermissionError("exactly one bearer authorization header required")
            scheme, separator, token = headers[0][1].decode("ascii").partition(" ")
            if scheme.lower() != "bearer" or not separator or not token or " " in token:
                raise PermissionError("invalid bearer authorization header")
            claims = verify_gateway_jwt(token, verification_key=verification_key,
                                        issuer=issuer, audience=audience,
                                        algorithms=algorithms)
        except (PermissionError, UnicodeDecodeError):
            await send({"type": "http.response.start", "status": 401,
                        "headers": [(b"content-type", b"application/json")]})
            await send({"type": "http.response.body", "body": b'{"error":"unauthorized"}'})
            return
        marker = verified_claims.set(claims)
        try:
            await app(scope, receive, send)
        finally:
            verified_claims.reset(marker)
    return gateway
