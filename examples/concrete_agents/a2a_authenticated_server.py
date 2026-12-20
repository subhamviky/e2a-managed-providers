"""Opt-in authenticated A2A server launcher with fail-closed deployment settings.

Use trusted secret injection for the PEM public key. Never expose the legacy
unauthenticated demo server on a non-loopback interface.
"""
import os
from examples.concrete_agents.a2a_sdk_specialist import (
    configured_loopback_port, create_authenticated_app)


def authenticated_app_from_environment():
    key = os.environ.get("CONCRETE_A2A_JWT_PUBLIC_KEY", "")
    issuer = os.environ.get("CONCRETE_A2A_JWT_ISSUER", "")
    audience = os.environ.get("CONCRETE_A2A_JWT_AUDIENCE", "")
    if not all((key.strip(), issuer.strip(), audience.strip())):
        raise ValueError("authenticated A2A requires JWT public key, issuer and audience")
    if "BEGIN PUBLIC KEY" not in key:
        raise ValueError("JWT verification key must be an asymmetric PEM public key")
    return create_authenticated_app(verification_key=key, issuer=issuer, audience=audience)


def main():
    try:
        import uvicorn
    except ImportError as exc:
        raise SystemExit("Install optional a2a-sdk, uvicorn and PyJWT[crypto]") from exc
    app = authenticated_app_from_environment()
    uvicorn.run(app, host="127.0.0.1", port=configured_loopback_port())


if __name__ == "__main__":
    main()
