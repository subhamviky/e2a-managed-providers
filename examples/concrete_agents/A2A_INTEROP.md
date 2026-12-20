# Official A2A client/server interoperability acceptance gate

Unlike the earlier custom HTTP example, this client and server use the **official A2A Python SDK** for Agent Card resolution and message exchange. The client resolves the card with `A2ACardResolver` and sends through a client built by `ClientFactory` (non-streaming JSON-RPC); it does not use the deprecated `A2AClient`, and a regression test checks that.

## Run
```bash
pip install 'a2a-sdk[http-server]==0.3.22' uvicorn httpx
python -m examples.concrete_agents.a2a_sdk_specialist
# in another terminal:
python -m examples.concrete_agents.a2a_sdk_client
```

Or run the automated loopback integration test:
```bash
python -m unittest examples.concrete_agents.test_a2a_sdk_interop -v
```

The test starts the SDK server on a loopback port, uses the SDK card resolver and client, sends a synthetic investigation request and checks for invoice evidence in the returned protocol envelope.

**Acceptance is not achieved merely by merging this code.** The SDK must be installed at a compatible pinned version and the interoperability job must pass. An SDK version upgrade may require adapting request/response models. This demo has no authentication or trusted tenant claims, and it does not demonstrate durable task persistence, streaming, cancellation or production deployment. Never expose it outside loopback.

## Additional isolation assertions

The SDK loopback test now exchanges three separate requests: alpha/all, beta/C1 and alpha/C2. It checks expected invoice IDs and rejects evidence belonging to another synthetic tenant or carrier. This validates **application filtering for self-declared synthetic tenant IDs**, not authentication or identity-to-tenant authorization. Do not use the demonstration server outside loopback.

## Trusted identity authorization seam (not wired to demo server)

[trusted_identity.py](trusted_identity.py) defines a fail-closed authorization function taking a **server-supplied verified principal** and a request. It requires a nonblank subject and exact principal-to-request tenant match. The offline [negative-path tests](test_trusted_identity.py) exercise denial cases. This does **not** authenticate callers: the existing loopback server still accepts caller-supplied tenant values. A production adapter must verify a signed token or trusted mTLS/gateway identity, map the authenticated principal to an allowed tenant, and only then call this authorization function. Never construct a `VerifiedPrincipal` from untrusted JSON, model output or client headers.

## Authorized execution entry point

[authorized_finance_execution.py](authorized_finance_execution.py) composes the existing trusted-principal authorization seam with the synthetic finance investigator. Its tests verify successful read-only execution and rejection of tenant spoofing, missing identity and write intent. This entry point **requires an upstream trusted identity adapter**; it is not called by the existing SDK demo server, which remains unauthenticated. Production readiness requires verifying tokens or mTLS identity at the transport boundary, binding identity to tenant, then invoking this entry point. Do not use user-supplied principal objects as proof of authentication.

## Gateway-verified claim adapter (trust boundary contract)

[verified_gateway_adapter.py](verified_gateway_adapter.py) accepts only two fields, `sub` and `tenant`, **from already-authenticated middleware** and calls the authorized finance entry point. It rejects missing, extra and malformed claims, and checks the request tenant against the principal tenant. **This adapter does not verify cryptographic signatures, JWT audience/issuer/expiry, mTLS certificates or trusted reverse-proxy headers. It must never receive claims directly from the HTTP request body or headers.** The SDK demo server remains unauthenticated and does not invoke this adapter. To deploy securely, add an actual trusted authentication middleware, verify its claims, restrict network access to it, and test identity spoofing at the HTTP boundary.

## Signed JWT verification example

[jwt_gateway.py](jwt_gateway.py) uses optional `PyJWT[crypto]` to verify **asymmetric RS256/ES256** tokens against an externally configured public key, issuer, audience, expiration, issued-at and (when present) not-before claims, and caps the token lifetime (`exp - iat`) at 15 minutes by default (configurable up to 1 hour). It then enforces the trusted principal-to-tenant match before executing the read-only investigation. CI exercises real locally generated RSA signatures, expiry, future `iat`/`nbf`, over-long lifetimes, issuer/audience mismatch, unsigned tokens and cross-tenant denial. The verifier is **not yet connected to the A2A SDK HTTP endpoint**. Production use still requires an identity provider, trusted public-key rotation/JWKS handling, HTTPS, authentication middleware, deployment isolation and operational security review. Never take verification keys or expected issuer/audience from the request or token.

## Opt-in authenticated SDK ASGI path

`create_authenticated_app(verification_key=..., issuer=..., audience=...)` wraps the official SDK app in a bearer JWT verifier and configures the executor to use only the verified principal/tenant context. The default `create_app()` remains the **unauthenticated loopback demo** and must not be deployed publicly. The wrapper rejects missing, duplicated, malformed and invalid tokens before the SDK app receives the request; the executor additionally fails closed if verified identity context is absent or tenant does not match. The ASGI unit tests cover token rejection and context propagation to a synthetic downstream app; **full authenticated SDK client/server loopback interoperability has not yet been demonstrated**. Keep this opt-in path private until that integration test and an operational review are complete. Provide verification keys through trusted deployment configuration, not request data. HTTPS, identity-provider key rotation/JWKS and production controls remain out of scope.

## Authenticated A2A SDK loopback acceptance

`test_a2a_authenticated_interop.py` launches the opt-in authenticated SDK server on loopback, generates a short-lived RSA-signed JWT, and uses the official SDK client for Agent Card discovery and message exchange with the bearer token. It asserts synthetic findings, rejection of a signed cross-tenant request and HTTP 401 for missing/forged credentials. The concrete-agent-evidence SDK compatibility CI job runs this test with pinned SDK and PyJWT crypto dependencies. Passing this test demonstrates local interoperability, **not** public deployment readiness, JWKS rotation, TLS termination or production operational assurance.

## Fail-closed authenticated launcher

Use `python -m examples.concrete_agents.a2a_authenticated_server` only after injecting `CONCRETE_A2A_JWT_PUBLIC_KEY` (PEM public key), `CONCRETE_A2A_JWT_ISSUER`, and `CONCRETE_A2A_JWT_AUDIENCE` through trusted deployment configuration. Missing or partial settings fail startup; the launcher binds to `127.0.0.1` only. This is suitable for **local security acceptance**, not public hosting. The PEM must correspond to the issuer's signing key. It does not discover JWKS, rotate keys, terminate TLS, enforce rate limits or provision a production identity provider. Never supply private keys, bearer tokens or credentials in repository files.
