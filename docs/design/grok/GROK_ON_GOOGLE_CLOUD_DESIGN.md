# Grok on Google Cloud — Design

<!-- e2a-docs-link -->
**Documentation:** [Enterprise-to-Agentic (E2A) Framework Documentation](https://subhamviky.github.io/e2a-docs/) · [Choose a provider](https://subhamviky.github.io/e2a-docs/providers/) · [Family guide (PDF)](https://github.com/subhamviky/e2a-docs/blob/main/pdf/E2A_Family_Guide.pdf)
<!-- /e2a-docs-link -->

### Grok models operated by Google Cloud: the OpenAI-compatible endpoint and the Google services around the model

*This document places Grok models within E2A when Google Cloud operates them as partner models. It covers the Responses API of the OpenAI-compatible endpoint, Application Default Credentials, the small default quota, and the Google services around the model. It records only what differs from the core design.*

| | |
|---|---|
| Framework | E2A, with `e2a-adapters` and `e2a-managed-providers` |
| Document type | Provider design document (HLD + LLD), Grok series |
| Author | Subham Gupta, Principal Platform Architect |
| Original design baseline | `e2a-framework` `v1.28.0`; `e2a-managed-providers` `v0.8.0`: profile `grok_vertex`: `VertexGrokLLMService` |
| Date | 30 December 2026 (product facts checked on this date) |
| Status | **Implemented** (`grok_vertex`), offline |

> **Disclaimer.** This is independent reference material for studying software architecture. It has no affiliation with, and no endorsement by, SpaceXSI (xAI), Microsoft, Amazon / AWS, Google or any other company named, and it is not a substitute for any provider's products, documentation or terms. Product names are trademarks of their owners. Product facts change: they were checked on the date shown, against the sources listed in the last section; check them again before use. Provided "as is", without warranty; not legal, compliance, security or procurement advice. Full text: [DISCLAIMER.md](../DISCLAIMER.md).

## Current implementation and release context

The `grok_vertex` profile binds Grok on Google Cloud and the services that `google_vertex` uses. No call to a live Grok model was made. What this document calls Implemented is shown by offline replay through the official SDK and by contract tests.

Managed providers v0.8.0 pins E2A core and adapter source v1.28.0. Use the [release and evidence index](../README.md) to select a verified consumer combination.

## 1. Variant identity

| | Grok on Google Cloud |
|---|---|
| Operator | Google Cloud (partner model, managed API) |
| API | Responses API at `https://aiplatform.googleapis.com/v1/projects/<project>/locations/global/endpoints/openapi` |
| Identity | Application Default Credentials or Workload Identity: a short-lived access token for each request |
| Billing, audit | Google Cloud project; Cloud Audit Logs |
| Models | `xai/grok-4.7`, generally available since 30 September 2026; context 524,288 tokens |
| Location | `global`, and a United States multi-region (Documented). Grok is not served in the region of the other services |
| Default quota | 20 requests, 2.27 million input tokens and 21,000 output tokens a minute for the project |
| Pattern (core Section 3.2) | 3 |

![Figure 1 — Grok on Google Cloud: the implemented `grok_vertex` profile](images/x5_google_grok_hld.png)

## 2. Profile

`grok_vertex` `extends` the `gcp` cloud profile and takes the same services as `google_vertex`:

| Seam | Binding |
|---|---|
| `llm_service` | `VertexGrokLLMService` |
| `embedding_model` | `VertexGeminiEmbeddingModel` |
| `vector_index`, `reranker` | `VertexVectorSearchIndex` (hybrid), `VertexRankingReranker` |
| `guardrail_stage` | `ModelArmorStage` |
| `delegated_runtime`, `mcp_gateway_tool` | `VertexAgentEngineRuntime`, `IAPGatewayTool` |
| `observability_engine`, `infra_provisioner`, `release_pipeline` | the Google Cloud substrate classes |

| Setting | Default | Note |
|---|---|---|
| `GROK_VERTEX_LOCATION` | `global` | of the model only; `GOOGLE_CLOUD_LOCATION` stays the region of the other services |
| `LLM_MAX_RPM` | 10 | with 2,048 output tokens a call, this stays inside the default quota |
| `LLM_MAX_OUTPUT_TOKENS` | 2,048 | raise both with the quota. `LLM_MAX_RPM` counts in one process: share it between replicas |

## 3. Dispositions that differ from the core

| Responsibility | Disposition | This variant |
|---|---|---|
| Output, caching, stop sequences, reasoning between tool turns | as the [Grok API document](GROK_API_DESIGN.md) | the same Responses wire |
| Reasoning control | none | Two pages of Google's documentation disagree: one says that Grok models take no `reasoning_effort`, the model page lists reasoning. The adapter sends no effort and logs `param_dropped`; the model's default applies. **To validate** |
| Quota | COMPOSE | E2A's rate limit is set below the default quota, so a burst waits in E2A instead of failing at Google |
| Refusal outcome | COMPOSE | E2A's `model_routes` |
| Content safety | COMPOSE | `ModelArmorStage` before the call |
| `MCPToolService` | REPLACE transport, EXTEND policy | MCP servers on Cloud Run behind IAP. The service calls no remote server itself |
| `DelegatedRuntime` | EXTEND | an ADK agent on Agent Engine with read tools only |
| `BaseVectorIndex`, `BaseReranker` | REPLACE | Vector Search and the Ranking API, with a namespace for each tenant |

Everything else keeps the core default: the business idempotency key, approval, `_act` through `io_modify`, `_confirm`, and tenant resolution at ingress.

## 4. Sequences that differ

None. A tool turn runs as in the [Grok API document](GROK_API_DESIGN.md), Section 4. The access token is renewed before it expires, in a thread, so the event loop is not blocked.

## 5. Error mapping

| Signal | E2A result | Design intent |
|---|---|---|
| 429 (quota) | throttled: retried within the deadline | same |
| 5xx | transient or overloaded: retried within the deadline | same |
| `server_error`, `rate_limit_exceeded` or `slow_down` inside a 200 answer or stream | transient or throttled: retried like the same error with an HTTP status; every other code there: no retry, `FAILED` | same |
| 400, 404 (location, model id) | deterministic: no retry, `FAILED` | same |
| 401 / 403 (token, missing role, model not enabled) | auth: no retry, alert | same |
| 200 with a `refusal` content part, or `incomplete` with reason `content_filter` | `ModelRefusal`, then `model_routes`, else `REFUSED` | same. The vendor documents neither signal for Grok clearly: **To validate** |
| `ModelArmorStage` match | `GovernanceRefusal` at the guardrail stage | same |

## 6. Security, NFRs and cost

- **Identity.** The service account with the role Vertex AI User; no key.
- **Residency.** `global` promises no region. The host name of the United States multi-region was not verified, so the adapter supports the shared host only.
- **Data.** `store` is false by default at Google, and the adapter sends it too. Read Google's data terms for partner models before you send personal data.
- **Lifecycle.** No retirement date was checked for this route, so `lifecycle` reports none for Grok here.
- **Cost drivers.** Tokens, Vector Search nodes, Ranking queries, Model Armor calls. The context budget of 150,000 stays below the point where the price of the Grok API doubles; check Google's price list.

## 7. Evidence

| Item | Status |
|---|---|
| Model call, tools, structured output, stream | Implemented: offline replay of the real SDK; `check_llm_service` |
| Renewal of the access token | Implemented, offline |
| Vector Search, Ranking, Model Armor, Agent Engine, IAP | Implemented: Google Cloud service classes, offline |
| Effort, refusal format, United States multi-region | To validate |
| Java | Not implemented for this route |
| Live behaviour, quotas, latency | Not covered: needs live tests |

## 8. Sources (checked 30 December 2026)

| Fact | Source |
|---|---|
| Models, endpoint, `store`, availability | Google Cloud, "Grok models" (partner models; updated 23 December 2026) |
| Context, quota, locations, general availability | Google Cloud, model page "Grok 4.7" |
| Effort | Google Cloud, "Reasoning" for managed models, against the model page |
| Wire | SpaceXSI, REST API reference "Responses" |
