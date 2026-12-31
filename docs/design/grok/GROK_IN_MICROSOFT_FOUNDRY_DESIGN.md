# Grok in Microsoft Foundry — Design

<!-- e2a-docs-link -->
**Documentation:** [Enterprise-to-Agentic (E2A) Framework Documentation](https://subhamviky.github.io/e2a-docs/) · [Choose a provider](https://subhamviky.github.io/e2a-docs/providers/) · [Family guide (PDF)](https://github.com/subhamviky/e2a-docs/blob/main/pdf/E2A_Family_Guide.pdf)
<!-- /e2a-docs-link -->

### Grok models operated by Microsoft: Entra ID, the v1 API, and the Azure services around the model

*This document places Grok models within E2A when Microsoft operates them as Foundry Models sold by Azure. It covers the Responses API of the Foundry resource, the services of the `openai_azure` profile around it, and the landing zone. It records only what differs from the core design.*

| | |
|---|---|
| Framework | E2A, with `e2a-adapters` and `e2a-managed-providers` |
| Document type | Provider design document (HLD + LLD), Grok series |
| Author | Subham Gupta, Principal Platform Architect |
| Original design baseline | `e2a-framework` `v1.28.0`; `e2a-managed-providers` `v0.8.0`: profile `grok_azure`: `FoundryGrokLLMService`, `FoundryGrokAgentRuntime`, `FoundryGrokInfraProvisioner` |
| Date | 30 December 2026 (product facts checked on this date) |
| Status | **Implemented** (`grok_azure`), offline |

> **Disclaimer.** This is independent reference material for studying software architecture. It has no affiliation with, and no endorsement by, SpaceXSI (xAI), Microsoft, Amazon / AWS, Google or any other company named, and it is not a substitute for any provider's products, documentation or terms. Product names are trademarks of their owners. Product facts change: they were checked on the date shown, against the sources listed in the last section; check them again before use. Provided "as is", without warranty; not legal, compliance, security or procurement advice. Full text: [DISCLAIMER.md](../DISCLAIMER.md).

## Current implementation and release context

The `grok_azure` profile binds a Grok deployment and the Azure services that `openai_azure` uses. No call to a live Grok model was made. What this document calls Implemented is shown by offline replay through the official SDK and by contract tests.

Managed providers v0.8.1 pins E2A core and adapter source v1.29.0. Use the [release and evidence index](../README.md) to select a verified consumer combination.

## 1. Variant identity

| | Grok in Microsoft Foundry |
|---|---|
| Operator | Microsoft (Foundry Models sold by Azure) |
| API | the v1 API: `https://<resource>.services.ai.azure.com/openai/v1`; `model` is the **deployment name** |
| Identity | Microsoft Entra ID (`DefaultAzureCredential`, scope `https://ai.azure.com/.default`); an API key only when configured |
| Billing, audit | Azure subscription; Azure Monitor and activity logs |
| Models | `grok-4.7`, version `1`, format `xAI`: generally available, retires 5 October 2027. `grok-4.6` and `grok-4.3` are previews |
| Effort | low, medium, high in the table for the Responses API; `xhigh` is listed for Chat Completions only |
| Pattern (core Section 3.2) | 3 |

![Figure 1 — Grok in Microsoft Foundry: the implemented `grok_azure` profile](images/x3_foundry_grok_hld.png)

## 2. Profile

`grok_azure` `extends` the `azure` cloud profile and takes the same services as `openai_azure`:

| Seam | Binding |
|---|---|
| `llm_service` | `FoundryGrokLLMService` |
| `delegated_runtime` | `FoundryGrokAgentRuntime` (`delegated_runtime_id` names the deployment, else `model_id`) |
| `embedding_model` | `AzureOpenAIEmbeddingModel` in the same resource |
| `vector_index`, `reranker` | `AzureAISearchIndex` (hybrid), `AzureSemanticRanker` |
| `guardrail_stage` | `AzureContentSafetyStage` (Prompt Shields) |
| `mcp_gateway_tool` | `APIMGatewayTool` |
| `infra_provisioner` | `FoundryGrokInfraProvisioner`: the shared Azure module with a Grok deployment |
| `observability_engine`, `release_pipeline` | the Azure substrate classes |

| Setting | Default | Note |
|---|---|---|
| `AZURE_OPENAI_ENDPOINT` | none | the endpoint of the Foundry resource; the variable keeps the name that the Azure profiles share |
| `LLM_MODEL_ID` | `grok-4.7` | the deployment name |
| `GROK_FOUNDRY_MODEL` | the deployment name | the model behind the deployment, when its name is another one. The landing zone deploys it |

**Landing zone.** An account of kind `OpenAI` offers OpenAI models only. With `chat_model_format = "xAI"`, the Azure module creates an account of kind `AIServices`, deploys Grok beside the OpenAI embedding model, and gives the service the role Cognitive Services User. An existing `openai_azure` landing zone is not changed. Switching it to Grok replaces the account.

## 3. Dispositions that differ from the core

| Responsibility | Disposition | This variant |
|---|---|---|
| Output, caching, reasoning between tool turns | as the [Grok API document](GROK_API_DESIGN.md) | the same Responses wire |
| Reasoning control | REPLACE | `max` becomes `high`, the highest level that Microsoft lists for the Responses API |
| Refusal outcome | COMPOSE | E2A's `model_routes` (`fallback_model_id` names a second deployment, of an OpenAI model for example) |
| Content safety | COMPOSE | `AzureContentSafetyStage` stays the control that E2A relies on. An answer of the platform filter, HTTP 400 `content_filter` or a blocked output, becomes `REFUSED` as in `openai_azure` |
| `MCPToolService` | REPLACE transport, EXTEND policy | API Management as the MCP gateway. Tools that the service itself calls are not offered |
| `DelegatedRuntime` | EXTEND | the Responses loop with read tools answered host-side. Foundry Agent Service with Grok: Documented |
| `BaseVectorIndex`, `BaseReranker` | REPLACE | Azure AI Search and its semantic ranker, with one filter for each tenant |

Everything else keeps the core default: the business idempotency key, approval, `_act` through `io_modify`, `_confirm`, and tenant resolution at ingress.

## 4. Sequences that differ

None. A guarded call runs as in [OpenAI in Microsoft Foundry](../openai/OPENAI_IN_MICROSOFT_FOUNDRY_DESIGN.md), Section 4, and a tool turn as in the [Grok API document](GROK_API_DESIGN.md), Section 4.

## 5. Error mapping

| Signal | E2A result | Design intent |
|---|---|---|
| 429 | throttled: retried within the deadline | same |
| 5xx | transient or overloaded: retried within the deadline | same |
| `server_error`, `rate_limit_exceeded` or `slow_down` inside a 200 answer or stream | transient or throttled: retried like the same error with an HTTP status; every other code there: no retry, `FAILED` | same |
| 400 `content_filter`, or a blocked output | `REFUSED` (category `content_filter`), then `model_routes`; no retry | same |
| 400 other (unknown deployment name, invalid request) | deterministic: no retry, `FAILED` | same |
| 401 / 403 (Entra token, missing role) | auth: no retry, alert | same |
| 200 with a `refusal` content part, or `incomplete` with reason `content_filter` | `ModelRefusal`, then `model_routes`, else `REFUSED` | same. The vendor documents neither signal for Grok clearly: **To validate** |

## 6. Security, NFRs and cost

- **Identity.** Managed identity with the role Cognitive Services User; no key. The role to create the deployment, Cognitive Services Contributor, belongs to the pipeline and not to the service.
- **Data.** Microsoft operates the model. Read the data terms of Foundry Models sold by Azure for Grok before you send personal data, and choose the deployment type by residency.
- **Lifecycle.** `python -m e2a_managed lifecycle grok_azure` compares the model with Microsoft's published dates. A deployment with another name needs `GROK_FOUNDRY_MODEL` for the landing zone, and its date must be checked by hand.
- **Quota.** The limits depend on the capacity of the deployment. Which quantity one unit of capacity stands for with Grok is **To validate**: set `chat_capacity` accordingly.
- **Cost drivers.** Tokens by deployment type, AI Search units, semantic ranker queries, Content Safety calls, API Management. The default context budget of 150,000 stays below the point where the price of the Grok API doubles; check the price list of Azure.

## 7. Evidence

| Item | Status |
|---|---|
| Model call, tools, structured output, stream, effort, content filter → `REFUSED` | Implemented: offline replay of the real SDK; `check_llm_service` |
| Entra scope and endpoint | Implemented, offline |
| Landing zone with an `AIServices` account and an xAI deployment | Implemented: `terraform test` with a mock provider. Never applied |
| Java: `OpenAiResponsesLlmService.grokAzure()` (API key) | Implemented, offline |
| Unit of the deployment capacity, refusal format | To validate |
| Live behaviour, quotas, latency | Not covered: needs live tests |

## 8. Sources (checked 30 December 2026)

| Fact | Source |
|---|---|
| Models, API types, endpoint, scope, effort, deployment command | Microsoft Learn, "Use Grok models in Microsoft Foundry" (updated 24 November 2026) |
| Retirement dates | Microsoft Learn, "Model retirement schedule" |
| Models sold by Azure | Microsoft Learn, "Foundry Models sold by Azure" |
| Wire | SpaceXSI, REST API reference "Responses" |
