# Cloud Run deployment of the A2A finance specialist

<!-- e2a-docs-link -->
**Documentation:** [Enterprise-to-Agentic (E2A) Framework Documentation](https://subhamviky.github.io/e2a-docs/) · [Choose a provider](https://subhamviky.github.io/e2a-docs/providers/) · [Family guide (PDF)](https://github.com/subhamviky/e2a-docs/blob/main/pdf/E2A_Family_Guide.pdf)
<!-- /e2a-docs-link -->

**Status: one owner run, 2026-12-21.** The specialist was deployed once to a
Google Cloud free-trial project, passed all five smoke steps against the deployed
service and was torn down after about 12 minutes. The redacted files are in
[evidence/cloud-run-20261221](evidence/cloud-run-20261221/README.md). It is a
hands-on example on synthetic data, **not a production deployment**.

## Design

- **Entry point:** `examples/concrete_agents/a2a_cloud_run.py` (opt-in). It runs uvicorn on `0.0.0.0:$PORT` with `--limit-concurrency 16` (above the Cloud Run `--concurrency 8`: uvicorn counts idle keep-alive connections and 503s at its limit, EMP-015), a 5 s keep-alive and a 10 s graceful shutdown, and no proxy or server headers. The Agent Card URL comes from `CONCRETE_A2A_PUBLIC_URL`.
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

## Evidence record (2026-12-21 owner run)

Filled from the [redacted evidence](evidence/cloud-run-20261221/README.md). A field
the files do not show says so.

| Field | Record |
| --- | --- |
| Operator and date (UTC) | Subham Gupta, 2026-12-21 (`metadata.json`) |
| Git SHA deployed | `81654e4` (merge of PR #101 on `main`) |
| Region / service / image digest | `us-central1` / `concrete-a2a` / `sha256:d73dc1ea…bed30` |
| gcloud SDK version | 595.0.0 (client annotation in `service.yaml`) |
| Pre-flight output (hourly-billed resources found: none / list) | Not kept for the deploying run. It ran in a new project created for this deployment |
| Deploy settings confirmed in `service.yaml` (minScale 0, maxScale 1, concurrency 8, CPU throttling) | Revision template: no `minScale` (default 0), `maxScale` 1, concurrency 8, CPU throttling on. A service-level `maxScale` of 3 also appears; `deploy.sh` does not set it and its origin is not determined |
| Smoke: card without token → 401 | 401 (pass) |
| Smoke: card with forged token → 401 | 401 (pass) |
| Smoke: alpha with alpha token → alpha evidence, writes 0 | As expected (pass) |
| Smoke: beta with alpha token → rejected | Rejected (pass) |
| Smoke: oversized body → 413 | 413 (pass) |
| Cold-start and request latency from `logs.txt` | Request latencies 2.4–17.3 ms, one unauthenticated request 442 ms (cause not known). Single samples; no cold start was measured |
| Time the service was up (deploy → teardown) | 10:07:12 → 10:19:33 UTC (service deleted), about 12 minutes |
| Teardown output (all four resources deleted or absent) | All four deleted (`teardown.log`) |
| Billing report checked after teardown (cost shown) | Checked 2026-12-23 from the owner's billing exports, 21–23 Dec 2026, by SKU, deployment project. Before the trial credit: ₹0.044627 (₹0.04), almost all Cloud Run CPU (19 s). With every credit applied: ₹0.000273 (₹0.00). See [the evidence](evidence/cloud-run-20261221/README.md) |
| Result: PASS / FAIL / NOT RUN | PASS for the smoke steps (second attempt, 5 of 5). A first attempt ran 3 of 5 because the operator's shell lacked the A2A SDK; it is kept in the evidence |

Attach only redacted files from `deploy/gcp/cloudrun/evidence/<stamp>/`. Never
attach the private key, a token, the project number or IP addresses.
