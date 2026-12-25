"""Opt-in Cloud Run entry point for the JWT-authenticated A2A finance specialist.

    python -m examples.concrete_agents.a2a_cloud_run

Hands-on deployment example on synthetic data, not a production service.
Fail-closed: it refuses to start unless every setting below is valid. There is
no unauthenticated mode and no unauthenticated route: the Agent Card and every
JSON-RPC call require a valid RS256/ES256 bearer JWT. Cloud Run's default TCP
startup probe checks the port; there is no health endpoint.

Environment (Cloud Run sets ``PORT``):

``CONCRETE_A2A_PUBLIC_URL``      HTTPS origin published in the Agent Card (required)
``CONCRETE_A2A_JWT_PUBLIC_KEY``  PEM public key; Secret Manager mounts it (required)
``CONCRETE_A2A_JWT_ISSUER``      expected ``iss`` (required)
``CONCRETE_A2A_JWT_AUDIENCE``    expected ``aud`` (required)
``CONCRETE_A2A_LIMIT_CONCURRENCY`` uvicorn --limit-concurrency, 1-64 (default 16;
                                 keep it above the Cloud Run --concurrency, see below)
``CONCRETE_A2A_MAX_BODY_BYTES``  request body cap, 1024-65536 (default 16384); the
                                 user text inside it stays capped at 4096 bytes
"""
from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from examples.concrete_agents.endpoint_validation import validate_endpoint

DEFAULT_PORT = 8080
# Above the Cloud Run --concurrency of 8 that deploy.sh sets: uvicorn counts
# every open connection, idle keep-alive ones included, and answers 503 once
# the count reaches the limit, so a limit equal to the Cloud Run concurrency
# refuses the last request Cloud Run is allowed to send (EMP-015).
DEFAULT_LIMIT_CONCURRENCY = 16
DEFAULT_MAX_BODY_BYTES = 16384
TIMEOUT_KEEP_ALIVE_SECONDS = 5
TIMEOUT_GRACEFUL_SHUTDOWN_SECONDS = 10


@dataclass(frozen=True)
class CloudRunSettings:
    port: int
    public_url: str
    verification_key: str
    issuer: str
    audience: str
    limit_concurrency: int = DEFAULT_LIMIT_CONCURRENCY
    max_body_bytes: int = DEFAULT_MAX_BODY_BYTES


def _bounded_int(env: Mapping[str, str], name: str, default: int, low: int, high: int) -> int:
    raw = env.get(name)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ValueError(f"{name} must be an integer from {low} to {high}") from None
    if not low <= value <= high or str(value) != raw.strip():
        raise ValueError(f"{name} must be an integer from {low} to {high}")
    return value


def settings_from_environment(env: Mapping[str, str] | None = None) -> CloudRunSettings:
    """Validate every setting or raise ValueError; never fall back to a demo mode."""
    env = os.environ if env is None else env
    port = _bounded_int(env, "PORT", DEFAULT_PORT, 1, 65535)
    public_url = env.get("CONCRETE_A2A_PUBLIC_URL", "").strip()
    if not public_url.startswith("https://") or not validate_endpoint(public_url):
        raise ValueError("CONCRETE_A2A_PUBLIC_URL must be an HTTPS origin (no path, query or userinfo)")
    key = env.get("CONCRETE_A2A_JWT_PUBLIC_KEY", "")
    issuer = env.get("CONCRETE_A2A_JWT_ISSUER", "").strip()
    audience = env.get("CONCRETE_A2A_JWT_AUDIENCE", "").strip()
    if not (key.strip() and issuer and audience):
        raise ValueError("JWT public key, issuer and audience are required")
    if "PRIVATE KEY" in key:
        raise ValueError("refusing a private key: mount only the PEM public key")
    if "-----BEGIN PUBLIC KEY-----" not in key:
        raise ValueError("JWT verification key must be an asymmetric PEM public key "
                         "(symmetric secrets are not accepted)")
    # Parse the key at start-up and refuse key types the JWT gate cannot use
    # (only RSA/RS256 and EC P-256/ES256), instead of starting and then
    # answering 401 to every valid token (EMP-014).
    from examples.concrete_agents.jwt_gateway import algorithm_for_verification_key
    try:
        algorithm_for_verification_key(key)
    except PermissionError as exc:
        raise ValueError(str(exc)) from exc
    return CloudRunSettings(
        port=port, public_url=public_url.rstrip("/"), verification_key=key,
        issuer=issuer, audience=audience,
        limit_concurrency=_bounded_int(env, "CONCRETE_A2A_LIMIT_CONCURRENCY",
                                       DEFAULT_LIMIT_CONCURRENCY, 1, 64),
        max_body_bytes=_bounded_int(env, "CONCRETE_A2A_MAX_BODY_BYTES",
                                    DEFAULT_MAX_BODY_BYTES, 1024, 65536))


async def _reply(send, status: int, body: bytes) -> None:
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json")]})
    await send({"type": "http.response.body", "body": body})


def body_limited_app(app, max_bytes: int):
    """Reject any HTTP request body over ``max_bytes`` with 413 before the app reads it."""
    async def limited(scope, receive, send):
        if scope["type"] != "http":
            await app(scope, receive, send)
            return
        for name, value in scope.get("headers", []):
            if name.lower() == b"content-length":
                if not value.isdigit() or int(value) > max_bytes:
                    await _reply(send, 413, b'{"error":"request body too large"}')
                    return
        chunks, size, more = [], 0, True
        while more:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            size += len(chunk)
            if size > max_bytes:
                await _reply(send, 413, b'{"error":"request body too large"}')
                return
            chunks.append(chunk)
            more = message.get("more_body", False)
        replayed = False

        async def replay():
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": b"".join(chunks), "more_body": False}
            return await receive()
        await app(scope, replay, send)
    return limited


def create_cloud_run_app(settings: CloudRunSettings):
    """Body cap, then the JWT gate, then the A2A SDK app with the configured card URL."""
    from examples.concrete_agents.a2a_sdk_specialist import create_authenticated_app
    app = create_authenticated_app(verification_key=settings.verification_key,
                                   issuer=settings.issuer, audience=settings.audience,
                                   card_url=settings.public_url + "/")
    return body_limited_app(app, settings.max_body_bytes)


def uvicorn_options(settings: CloudRunSettings) -> dict[str, Any]:
    """Equivalent to: uvicorn --host 0.0.0.0 --port $PORT --limit-concurrency N
    --timeout-keep-alive 5 --timeout-graceful-shutdown 10 --no-proxy-headers --no-server-header."""
    return {"host": "0.0.0.0", "port": settings.port,
            "limit_concurrency": settings.limit_concurrency,
            "timeout_keep_alive": TIMEOUT_KEEP_ALIVE_SECONDS,
            "timeout_graceful_shutdown": TIMEOUT_GRACEFUL_SHUTDOWN_SECONDS,
            "proxy_headers": False, "server_header": False, "lifespan": "off",
            "log_level": "info"}


def main() -> None:
    try:
        settings = settings_from_environment()   # configuration is checked first
    except ValueError as exc:
        raise SystemExit(f"refusing to start: {exc}") from None
    try:
        import uvicorn
    except ImportError as exc:
        raise SystemExit("Install the pinned deploy/gcp/cloudrun/requirements.txt") from exc
    uvicorn.run(create_cloud_run_app(settings), **uvicorn_options(settings))


if __name__ == "__main__":
    main()
