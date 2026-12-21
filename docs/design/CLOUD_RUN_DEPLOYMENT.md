# Cloud Run deployment of the A2A finance specialist

**Status: Pending owner run.** No deployment has been made. This page is the
design and the evidence template for the owner's run. It is a hands-on example on
synthetic data, **not a production deployment**.

## Design

- **Entry point:** `examples/concrete_agents/a2a_cloud_run.py` (opt-in). It runs uvicorn on `0.0.0.0:$PORT` with `--limit-concurrency 8`, a 5 s keep-alive and a 10 s graceful shutdown, and no proxy or server headers. The Agent Card URL comes from `CONCRETE_A2A_PUBLIC_URL`.
- **Request path:** a request body cap (16 KiB, 413), then the JWT gate (`a2a_asgi_auth.authenticated_asgi_app` → `jwt_gateway.verify_gateway_jwt`, RS256/ES256, 15-minute lifetime cap), then the official A2A SDK app with verified-identity execution.
- **No unauthenticated route.** Cloud Run's TCP startup probe checks the port.
- **Fail-closed start:** an HTTPS public URL, a PEM public key, an issuer and an audience are required. Private keys and symmetric secrets are refused.
- **Image:** `deploy/gcp/cloudrun/Dockerfile`. The base image is `python:3.12.16-slim-bookworm`, pinned by digest. Every dependency is pinned with a hash; the image runs as non-root UID 10001 and contains only the 11 runtime modules.
- **Owner scripts:** `deploy/gcp/cloudrun/{deploy,smoke,capture_evidence,teardown}.sh`. See its README for the zero-spend rules and an explanation of the public URL and the JWT gate.

## Offline evidence (CI)

| Check | Where |
| --- | --- |
| Settings fail closed (17 invalid configurations) and the uvicorn options | `test_a2a_cloud_run.Settings` (offline-contracts) |
| Body cap: declared length, streamed length, replay of a body within the cap | `test_a2a_cloud_run.BodyLimit` |
| The smoke script passes against the Cloud Run app on loopback, through the real SDK client; the transcript has no token | `test_a2a_cloud_run.LoopbackRoundTrip` (a2a-sdk-compatibility) |
| Card publishes the configured HTTPS URL; 401 without a token; 413 for an oversized body | same |
| Dockerfile pinned and non-root; requirements hashed; scripts parse, have no hard-coded project and are idempotent; keys and evidence are gitignored | `test_a2a_cloud_run.DeployFiles` |
| Real image build; non-root; refuses to start; 401/401/401/413 | CI job `cloud-run-image` |
| Mutation guard: HTTPS URL, private-key refusal, both body caps | `mutation_guard.py` |

## Evidence template (fill from a real run; leave "NOT RUN" otherwise)

| Field | Record |
| --- | --- |
| Operator and date (UTC) | NOT RUN |
| Git SHA deployed | NOT RUN |
| Region / service / image digest | NOT RUN |
| gcloud SDK version | NOT RUN |
| Pre-flight output (hourly-billed resources found: none / list) | NOT RUN |
| Deploy settings confirmed in `service.yaml` (minScale 0, maxScale 1, concurrency 8, CPU throttling) | NOT RUN |
| Smoke: card without token → 401 | NOT RUN |
| Smoke: card with forged token → 401 | NOT RUN |
| Smoke: alpha with alpha token → alpha evidence, writes 0 | NOT RUN |
| Smoke: beta with alpha token → rejected | NOT RUN |
| Smoke: oversized body → 413 | NOT RUN |
| Cold-start and request latency from `logs.txt` | NOT RUN |
| Time the service was up (deploy → teardown) | NOT RUN |
| Teardown output (all four resources deleted or absent) | NOT RUN |
| Billing report checked after teardown (cost shown) | NOT RUN |
| Result: PASS / FAIL / NOT RUN | NOT RUN |

Attach only redacted files from `deploy/gcp/cloudrun/evidence/<stamp>/`. Never
attach the private key, a token, the project number or IP addresses.
