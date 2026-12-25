# Gemini Developer API — Design

<!-- e2a-docs-link -->
**Documentation:** [Enterprise-to-Agentic (E2A) Framework Documentation](https://subhamviky.github.io/e2a-docs/) · [Gemini API](https://subhamviky.github.io/e2a-docs/providers/gemini_api/) · [Family guide (PDF)](https://github.com/subhamviky/e2a-docs/blob/main/pdf/E2A_Family_Guide.pdf)
<!-- /e2a-docs-link -->

### Gemini operated by Google through the Gemini Developer API: the Interactions API, managed agents, remote MCP and File Search

*This document places Gemini within E2A when the E2A service calls the Gemini Developer API with an API key. Google operates the service. The Interactions API is now Google's recommended interface; `generateContent` remains fully supported as the legacy one. It records only what differs from the core design. The enterprise route, Gemini on Google Cloud, is a separate document.*

| | |
|---|---|
| Framework | E2A, with `e2a-adapters` and `e2a-managed-providers` |
| Document type | Provider design document (HLD + LLD), Google Gemini series |
| Author | Subham Gupta, Principal Platform Architect |
| Original design baseline | `e2a-framework` `v1.9.1`; `e2a-managed-providers` `main`: the `gemini_api` profile, `GeminiAPILLMService` and `GeminiAPIEmbeddingModel` (subclasses of the Vertex adapters, `google-genai` with an API key) |
| Date | 24 November 2026 (the `gemini_api` profile; product facts checked on 16 November 2026) |
| Status | Implemented: the `gemini_api` profile (`generateContent`, offline replay and `check_llm_service`). Interactions API, managed agents, remote MCP and File Search: Documented. |

> **Disclaimer.** This is independent reference material for studying software architecture. It has no affiliation with, and no endorsement by, Google, Amazon / AWS, Microsoft or any other company named, and it is not a substitute for any provider's products, documentation or terms. Product names are trademarks of their owners. Product facts change: they were checked on the date shown, against the sources listed in the last section; check them again before use. Provided "as is", without warranty; not legal, compliance, security or procurement advice. Full text: [DISCLAIMER.md](../DISCLAIMER.md).

## Current implementation and release context

The gemini_api profile binds the native generateContent path and Gemini embeddings. The adaptive integration uses that inference binding with the separately pinned orchestration package. Interactions, hosted agents, remote MCP and File Search remain outside this binding.

Managed providers v0.5.0 pins E2A core and adapter source v1.23.0. Use the [release and evidence index](../README.md) to select a verified consumer combination.

## 1. Variant identity

| | Gemini Developer API |
|---|---|
| Operator and data processor | Google |
| Identity | API key from a secret store (OAuth also documented) |
| Interfaces | **Interactions API** (GA since June 2026; recommended; new capabilities launch there). `generateContent` (legacy, fully supported). Both through the unified `google-genai` SDK. |
| Models (stable) | `gemini-4-carbon`, `gemini-4-argon`, `gemini-4-hydrogen` (1,048,576-token context; explicit caching not supported), `gemini-3.8-flash`, and others. `gemini-2.5-pro` is deprecated; from 1 December 2026 its requests route to `gemini-3.8-flash`. |
| Agent runtime | **Managed agents (public preview)**: the Antigravity agent and Deep Research run in a Google-hosted Linux sandbox; custom agents add instructions, skills, files, remote MCP servers and functions. The sandbox has unrestricted outbound network by default. |
| Data | **Paid services:** Google's paid-service terms apply. **Unpaid services:** content may be used to improve products, and human reviewers may read it; apps for users in the EEA, Switzerland or the UK must use only paid services. Interactions are **stored by default** (`store=false` opts out). API logging is on by default for billed projects, kept up to 55 days, and is shared with Google only if the owner shares a dataset. |
| Pattern (core Section 3.2) | 1, or 4 when called from AWS or Azure |

![Figure 1 — Gemini Developer API: interfaces, hosted tools and managed agents](images/gm1_gemini_api_hld.png)

## 2. Profile

The **`gemini_api`** profile (hub design note GCP-01) targets the Developer API. It extends the `gcp` cloud profile (Firestore stores, Pub/Sub, Secret Manager, identity claims) and binds:

| Seam | Binding |
|---|---|
| `llm_service` | `GeminiAPILLMService`: `VertexGeminiLLMService` with the client built from an API key (`gemini_api_key`, env `GEMINI_API_KEY`; on Cloud Run a Secret Manager secret mounted as that variable), not `vertexai=True`; request `labels` and a Vertex `cached_content` name are not sent |
| `embedding_model` | `GeminiAPIEmbeddingModel` |
| `observability_engine`, `infra_provisioner`, `release_pipeline` | the Google Cloud classes |

No managed Google Cloud AI service beyond the model is bound (no Vector Search, Ranking API, Model Armor, Agent Engine): retrieval and guardrails stay with the service. The Developer API is rate-limited, and depending on the plan Google may use prompts to improve its products: synthetic data only.

**Rate limits in the process.** The profile sets E2A's `max_rpm` and `max_tpm` low (8 and 200,000 by default; set them to the project's limits shown in AI Studio). `gemini_max_requests_per_day` (200 by default) is a per-process daily budget: a call over it never leaves the process and fails as HTTP 429, which E2A classifies as throttled.

## 3. Dispositions that differ from the core

| Responsibility | Disposition | This variant |
|---|---|---|
| Model-call interface | ADAPT (decision) | **Keep `generateContent`** for E2A's model step: it is stateless and fully supported. Move to the Interactions API when a needed capability is Interactions-only, with `store=false` set explicitly, since storing is the default. Tracked as a follow-up. |
| `_format_and_validate_output` | REPLACE implementation | `response_mime_type` `application/json` with `response_json_schema`; E2A still validates |
| Reasoning control | REPLACE | `thinking_level` per model (Gemini 3 and later), lowered to a level the model accepts; `thinking_budget` on Gemini 2.5 |
| `_apply_kv_caching` | REPLACE (implicit) | implicit caching. Explicit caches (`cached_content`) are not supported on Gemini 4, so E2A sends one only when given per call. |
| Sampling | ADAPT | temperature is sent only to models that use it; Gemini 3.6 Flash, 3.5 Flash-Lite and later ignore it, so it is dropped and logged (`param_dropped`) |
| Refusal detection | ADAPT | `generateContent`: finish reason `SAFETY`, `PROHIBITED_CONTENT` or `BLOCKLIST` → `ModelRefusal` (codec). Interactions API: a block is **HTTP 400** with code `safety`, `prohibited_content`, `blocklist` or `jailbreak`; E2A must map those codes to `REFUSED` before adopting it. |
| Refusal outcome | COMPOSE | no server-side fallback; E2A's `model_routes` |
| Content safety | COMPOSE | adjustable `safety_settings`; the default threshold is **Off** for Gemini 2.5 and later, so E2A's own governance stages are the control that is always on |
| `DelegatedRuntime` | EXTEND (preview) | managed agents. Preview fails the gate's "generally available" item; if used for evaluation, E2A binds read tools only, locks the sandbox's egress allowlist, and keeps `_act`. |
| `MCPToolService` transport | REPLACE transport, EXTEND policy | Interactions API remote MCP (`type: "mcp_server"`, Streamable HTTP only, `headers` for the token, `allowed_tools` to restrict). No approval step is documented, so only read tools are listed, and the server scopes the tenant itself. |
| Retrieval | conditional REPLACE (gate) | File Search stores; one store per tenant, E2A keeps `evaluate_answer` |
| Batches | REPLACE (offline only) | Batch API for evaluation runs |

Everything else keeps the core default: the business idempotency key, approval, `_act` through `io_modify`, `_confirm`, and tenant resolution at ingress.

## 4. Sequences that differ

None beyond the core's Section 5 while E2A uses `generateContent`. With remote MCP, the shape is the core's Section 5.2 with the Gemini service as the caller of the server.

## 5. Error mapping

| Signal (Gemini "API errors") | E2A result today | Design intent |
|---|---|---|
| 429 `rate_limit_exceeded`, `too_many_requests` | throttled: retried within the deadline | same |
| 429 `quota_exceeded` (daily quota) | throttled: retried | `gemini_api` stops at its own daily budget first (no call sent); a retry policy that recognises the daily quota stays a follow-up |
| 402 `payment_required` (prepay credit depleted) | deterministic: no retry, `FAILED` | same, with an alert |
| 500 `api_error`, 503 `service_unavailable`, 504 `deadline_exceeded` | transient or overloaded: retried within the deadline | same |
| 400 `invalid_request`, `failed_precondition`; 404 `model_not_found` | deterministic: no retry, `FAILED` | same (a retired model id surfaces here) |
| 401 `authentication`, 403 `permission_denied` | auth: no retry, alert | same |
| `generateContent` finish reason `SAFETY` and similar | `ModelRefusal`, then `model_routes`, else `REFUSED` | same |
| Interactions 400 `safety`, `prohibited_content`, `blocklist`, `jailbreak` | deterministic → `FAILED` | `REFUSED` (follow-up, before any Interactions adoption) |
| `malformed_function_call`, `unexpected_tool_call` | deterministic | same; E2A never runs an undeclared tool |

## 6. Security, NFRs and cost

- **Identity.** The API key is a long-lived secret: kept in a secret store, injected by the platform, rotated. For enterprise identity (IAM, no key), use Agent Platform.
- **Data.** Use paid services only for anything carrying business data. Set `store=false` on Interactions; review the AI Studio logging setting for the project.
- **Tenancy.** Remote MCP servers and File Search stores are outside E2A's call path: each scopes the tenant itself.
- **Cost drivers.** Tokens by model (implicit cache hits cheaper), File Search indexing at upload, managed-agent sandbox time, Batch API for offline evaluation.

## 7. Evidence

| Item | Status |
|---|---|
| `generateContent` wire, structured output, thinking levels (lowered per model), refusal finish reasons | Implemented on Agent Platform (offline replay, `check_llm_service`); the same SDK reaches this API |
| The `gemini_api` profile: Developer API endpoint and key header, no Vertex-only fields, structured output, the daily budget (HTTP 429, reset at 00:00 UTC), binding and rate-limit defaults; E2A's model contract (10 checks) | Implemented (`tests/test_gemini_api.py`, `tests/test_llm_contract.py`) |
| Interactions API transport, safety-code mapping, daily-quota classification | Documented: follow-ups |
| Managed agents, remote MCP, File Search | Documented (managed agents in preview) |
| Live behaviour, quotas, latency | The `gemini_api` profile ran live on 25 November 2026 (see below); the Interactions API, managed agents, remote MCP and File Search did not |
| Concrete-agent live eval through this profile, recorded for CI replay | **Live free-tier run recorded on 2026-12-21; CI replays the recording** ([report](../evidence/live-gemini-20261221.md), [evals/live.py](../../../examples/concrete_agents/evals/live.py), [runbook](../LIVE_PROVIDER_ACCEPTANCE.md), [ADR 0009](../../engineering/adr/0009-recorded-live-evidence-and-owner-run-deployment.md)). An offline run of it found that back-to-back calls reach the profile's 8 requests a minute and E2A's throttle then refuses calls with a deadline error; the eval pauses between calls (`--pause-seconds`) and accepts `--max-rpm` |

**Live use of the `gemini_api` profile (25 November 2026).** Used by the GenAI assistant on Cloud Run with `gemini-3.5-flash-lite` and a key from a project without billing. The account's free limits for that model were 15 requests and 250,000 tokens per minute and 500 requests per day, which the profile's defaults (8, 200,000 and 200) stay under; set `LLM_MAX_RPM`, `LLM_MAX_TPM` and `GEMINI_MAX_REQUESTS_PER_DAY` from the AI Studio rate-limit page (for example 12, 200,000 and 400, leaving a margin). What it showed:

| Observation | Consequence for a service using the profile |
|---|---|
| One call answered `503 UNAVAILABLE`, "high demand", and the client waited its default 60-second timeout | set `LLM_SDK_TIMEOUT` (12 s was used) so the agent's fallback answers within seconds. `LLM_SDK_MAX_RETRIES` was 1 in that run; since v0.5.0 the profile's default is 0, because E2A retries and the daily budget counts its attempts only |
| A busy model answered an investigation in 79 s and a proposal in 24 s in the one scenario run; calls with no model took about a second | the model's latency is not a landscape property; plan for degraded answers |
| The model returned its JSON inside a markdown code fence | an agent that parses the reply must accept a fenced or surrounded JSON object, or every such reply falls back |
| A reply that fails an agent's evaluation runs `_fallback` and ends the workflow (E2A observation O-18) | repair what can be repaired in `_evaluate_output` (the request read by rules) instead of ending the request |

## 8. Sources (checked 16 November 2026)

| Fact | Source |
|---|---|
| Interactions API status, `store` default, legacy `generateContent`, remote MCP limitation on Gemini 3 | Google, "Interactions API" (aistudio.google.com/docs/interactions-overview) |
| Models; Gemini 4 model cards (context, caching, features) | Google, "Models" and the model pages |
| `gemini-2.5-pro` deprecation and routing from 1 Dec 2026 | Google, "Deprecations" |
| Thinking levels per model | Google, "Thinking" |
| Safety settings, default threshold, blocked interactions | Google, "Safety settings" |
| Error codes | Google, "API errors" |
| Managed agents, preview, sandbox egress; custom agents | Google, "Agents overview" and "Custom agents" |
| Remote MCP tool fields | Google, "Function calling" |
| Paid and unpaid terms, EEA / Switzerland / UK | Google, "Gemini API Additional Terms of Service" |
| Logging default and retention | Google, "Data logging and sharing" |
| File Search | Google, "File Search" |
