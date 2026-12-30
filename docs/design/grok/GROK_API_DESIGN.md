# Grok API — Design

<!-- e2a-docs-link -->
**Documentation:** [Enterprise-to-Agentic (E2A) Framework Documentation](https://subhamviky.github.io/e2a-docs/) · [Choose a provider](https://subhamviky.github.io/e2a-docs/providers/) · [Family guide (PDF)](https://github.com/subhamviky/e2a-docs/blob/main/pdf/E2A_Family_Guide.pdf)
<!-- /e2a-docs-link -->

### Grok models operated by SpaceXSI: Responses API, remote MCP tools, an agent loop answered by E2A

*This document places Grok models within E2A when SpaceXSI operates the service and the E2A service calls the Grok API directly. It covers the Responses API for model calls, remote MCP servers called by the provider, and a Responses-API agent as the delegated runtime. It records only what differs from the core design.*

| | |
|---|---|
| Framework | E2A, with `e2a-adapters` and `e2a-managed-providers` |
| Document type | Provider design document (HLD + LLD), Grok series |
| Author | Subham Gupta, Principal Platform Architect |
| Original design baseline | `e2a-framework` `v1.28.0`; `e2a-managed-providers` `v0.8.0`: profile `grok_api`: `GrokAPILLMService`, `GrokAgentRuntime` |
| Date | 30 December 2026 (product facts checked on this date) |
| Status | **Implemented** (`grok_api`), offline |

> **Disclaimer.** This is independent reference material for studying software architecture. It has no affiliation with, and no endorsement by, SpaceXSI (xAI), Microsoft, Amazon / AWS, Google or any other company named, and it is not a substitute for any provider's products, documentation or terms. Product names are trademarks of their owners. Product facts change: they were checked on the date shown, against the sources listed in the last section; check them again before use. Provided "as is", without warranty; not legal, compliance, security or procurement advice. Full text: [DISCLAIMER.md](../DISCLAIMER.md).

## Current implementation and release context

The `grok_api` profile binds the Grok API for models and extends the `gcp` cloud profile for infrastructure. No call to a live Grok model was made. What this document calls Implemented is shown by offline replay through the official SDK and by contract tests.

Managed providers v0.8.0 pins E2A core and adapter source v1.28.0. Use the [release and evidence index](../README.md) to select a verified consumer combination.

## 1. Variant identity

| | Grok API |
|---|---|
| Operator and data processor | SpaceXSI |
| API | Responses API, `https://api.grok.com/v1` (the older Chat Completions API is deprecated); United States endpoint `https://us.api.grok.com/v1` for Grok 4.6 and 4.7, at 10% more |
| Identity | API key as a bearer token (`XAI_API_KEY`), held in the deployment's secret store |
| Billing | SpaceXSI |
| Models | `grok-4.7` (default): 500,000 tokens of context, text and image input, always reasoning. Also `grok-4.6`, `grok-4.5`, `grok-4.3` |
| Data | Every request is kept for 30 days for an abuse audit, with `store: false` too. Zero Data Retention is a setting of the whole team, and switches off stored responses, files, collections and batches. API data is not used for training without permission. |
| Network | Public endpoint; mutual TLS on a separate host (Documented) |
| Pattern (core Section 3.2) | 1 |

![Figure 1 — The Grok API behind E2A: the implemented `grok_api` profile](images/x1_grok_api_hld.png)

## 2. Profile

`grok_api` `extends` the `gcp` cloud profile, like `gemini_api`. The model leaves the cloud; claims, checkpoints, outbox, broker and secrets stay in it.

| Seam | Binding |
|---|---|
| `llm_service` | `GrokAPILLMService` |
| `delegated_runtime` | `GrokAgentRuntime` (Responses tool loop; read tools answered host-side; `delegated_runtime_id` names the model, else `model_id`) |
| `embedding_model` | `VertexGeminiEmbeddingModel`: the profile binds no embedding model of the Grok API |
| `observability_engine`, `infra_provisioner`, `release_pipeline` | the Google Cloud substrate classes |
| retrieval, guardrail | not bound: E2A's own stages and the service's index. Bind `VertexVectorSearchIndex` and `ModelArmorStage` through `factories` when the service needs them |

To run on another cloud, keep the two Grok bindings and extend `aws` or `azure` in a profile of your own.

| Setting | Default | Note |
|---|---|---|
| `XAI_API_KEY` | none | Required. Without it the client is not built, so an OpenAI key is never sent to this endpoint |
| `GROK_API_BASE_URL` | `https://api.grok.com/v1` | the United States endpoint, for example |
| `LLM_CONTEXT_BUDGET` | 150,000 | below the 200,000 prompt tokens at which the price of the whole request doubles |

## 3. Dispositions that differ from the core

| Responsibility | Disposition | This variant |
|---|---|---|
| `_format_and_validate_output` | REPLACE implementation | `text.format` with `type: json_schema`; E2A validates the result again |
| Reasoning control | REPLACE | `reasoning.effort` low, medium, high or xhigh. It cannot be switched off on Grok 4.6 and 4.7. `max` becomes the highest level of the model, `minimal` becomes `low` |
| Reasoning between tool turns | ADAPT | encrypted reasoning is asked for in every stateless call and sent back to Grok only |
| `_apply_kv_caching` | REPLACE | automatic prefix caching; E2A's cache handle becomes `prompt_cache_key`, which the vendor recommends |
| Sampling, stop sequences | ADAPT | no temperature is sent; `stop` is rejected by the model, so it is dropped and logged (`param_dropped`) |
| Response storage | ADAPT | `store: false`; the provider's 30-day audit copy remains |
| Refusal outcome | COMPOSE | no documented server-side fallback: E2A's `model_routes` answer |
| `MCPToolService` transport | REPLACE transport, EXTEND policy | the `mcp` tool type: the provider calls the server. Each server needs `allowed_tools`, read tools only. There is no approval step, so a server with `require_approval` other than `never` is refused before the call |
| `DelegatedRuntime` | EXTEND | `GrokAgentRuntime`: the shared Responses loop, with E2A's read tools answered host-side under the tenant, and a turn limit. It sends no `metadata`, which this API does not support |
| `BaseVectorIndex` + retrieval | RETAIN | Collections (hosted search) could pass the gate with one collection for each tenant. Not implemented |
| Web search, X search, code execution | RETAIN (not offered) | they act on the prompt outside E2A's control |
| Grok Build, Agent SDK | not bound | a coding tool and a TypeScript library that runs inside an application. Documented only |

Everything else keeps the core default: the business idempotency key, approval, `_act` through `io_modify`, `_confirm`, and tenant resolution at ingress.

## 4. Sequences that differ

![Figure 2 — A tool turn with Grok: reasoning returns only to its provider](images/x2_seq_grok_tool_turn.png)

The model call, failure handling, unknown effects, outbox and identity follow the core's Section 5.

## 5. Error mapping

The body of an error is `{"code": "...", "error": "text"}`. The SDK keeps only the text, so the adapter reads the code from the HTTP answer.

| Signal | E2A result | Design intent |
|---|---|---|
| 429, for example `slow_down` with `retry-after` | throttled: retried within the deadline | same |
| 429 with an unknown code | throttled, and the code is logged once | The vendor documents no code for spent credits. When one is seen, it becomes a deterministic error |
| 5xx | transient or overloaded: retried within the deadline | same |
| 400, also for a **wrong API key** | deterministic: no retry, `FAILED` | same |
| 401 (no valid authorization), 403 (permission, blocked key) | auth: no retry, `FAILED`, alert | same |
| 422 (a field with a wrong value) | deterministic: no retry, `FAILED` | same |
| `server_error`, `rate_limit_exceeded` or `slow_down` inside a 200 answer or stream | transient or throttled: retried like the same error with an HTTP status; every other code there: no retry, `FAILED` | same |
| 200 with a `refusal` content part, or `incomplete` with reason `content_filter` | `ModelRefusal`, then `model_routes`, else `REFUSED` | same. The vendor documents neither signal for Grok clearly: **To validate** |

A request that breaks the usage guidelines can be stopped before the model runs, and is charged with a fee. That is one more reason to screen texts with E2A's stages first.

## 6. Security, NFRs and cost

- **Identity.** One key for each environment, from the secret store. No workload identity federation is documented.
- **Data.** Prompts leave the cloud account. Decide on Zero Data Retention with the provider before you send tenant data. The United States endpoint does not cover files, collections and tools that run at the provider.
- **Tenancy.** An MCP server that the provider calls sits outside E2A's call path. It must limit the data to the tenant itself, or the capability is not used for tenant data.
- **Content rules.** The model can decline in its own words, in a normal answer. E2A cannot tell this from an answer; evaluate it in the release pipeline.
- **Output limit.** `max_output_tokens` covers the visible text only. Reasoning tokens are charged in addition, so bound the cost by effort.
- **Cost drivers.** For 1 million tokens of `grok-4.7`: $2.00 input, $0.50 cached input, $6.00 output. From 200,000 prompt tokens on, the whole request costs twice as much.

## 7. Evidence

| Item | Status |
|---|---|
| Model call, tools, structured output, stream, effort, cache key, MCP tool shape | Implemented: offline replay of the real SDK; `check_llm_service` |
| Error codes read from the body; a missing key stops the client | Implemented, offline |
| Responses tool loop as delegated runtime | Implemented: `GrokAgentRuntime`, offline |
| Java: `OpenAiResponsesLlmService.grokApi()` | Implemented, offline |
| How a refusal is reported | To validate |
| Collections, Grok Build, Agent SDK | Documented |
| Live behaviour, quotas, latency | Not covered: needs live tests |

## 8. Sources (checked 30 December 2026)

| Fact | Source |
|---|---|
| Models, context, prices, effort levels | SpaceXSI, "Models", "Pricing", "Grok 4.7", "Reasoning" (docs.grok.com) |
| Responses API fields, `store`, unsupported fields, errors | SpaceXSI, REST API reference "Responses"; "Debugging" |
| United States endpoint | SpaceXSI, "Regions" |
| Retention, Zero Data Retention, training | SpaceXSI, FAQ "Security" |
| Remote MCP tools and their limits | SpaceXSI, "Tools" |
| Caching | SpaceXSI, "Prompt caching" |
| Rate limits | SpaceXSI, "Rate limits" |
