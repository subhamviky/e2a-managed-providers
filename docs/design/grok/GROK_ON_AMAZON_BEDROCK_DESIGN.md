# Grok on Amazon Bedrock — Design

<!-- e2a-docs-link -->
**Documentation:** [Enterprise-to-Agentic (E2A) Framework Documentation](https://subhamviky.github.io/e2a-docs/) · [Choose a provider](https://subhamviky.github.io/e2a-docs/providers/) · [Family guide (PDF)](https://github.com/subhamviky/e2a-docs/blob/main/pdf/E2A_Family_Guide.pdf)
<!-- /e2a-docs-link -->

### Grok models operated by AWS: signed requests, inference profiles, and the AWS services around the model

*This document places Grok models within E2A when AWS operates them on Amazon Bedrock. It covers the OpenAI-compatible Responses API of `bedrock-runtime`, inference profiles, the IAM rights they need, and the AWS services around the model. It records only what differs from the core design.*

| | |
|---|---|
| Framework | E2A, with `e2a-adapters` and `e2a-managed-providers` |
| Document type | Provider design document (HLD + LLD), Grok series |
| Author | Subham Gupta, Principal Platform Architect |
| Original design baseline | `e2a-framework` `v1.28.0`; `e2a-managed-providers` `v0.8.0`: profile `grok_bedrock`: `BedrockGrokLLMService` |
| Date | 30 December 2026 (product facts checked on this date) |
| Status | **Implemented** (`grok_bedrock`), offline |

> **Disclaimer.** This is independent reference material for studying software architecture. It has no affiliation with, and no endorsement by, SpaceXSI (xAI), Microsoft, Amazon / AWS, Google or any other company named, and it is not a substitute for any provider's products, documentation or terms. Product names are trademarks of their owners. Product facts change: they were checked on the date shown, against the sources listed in the last section; check them again before use. Provided "as is", without warranty; not legal, compliance, security or procurement advice. Full text: [DISCLAIMER.md](../DISCLAIMER.md).

## Current implementation and release context

The `grok_bedrock` profile binds Grok on Bedrock and the AWS services that `anthropic_bedrock` uses. No call to a live Grok model was made. What this document calls Implemented is shown by offline replay through the official SDK and by contract tests.

Managed providers v0.8.0 pins E2A core and adapter source v1.28.0. Use the [release and evidence index](../README.md) to select a verified consumer combination.

## 1. Variant identity

| | Grok on Amazon Bedrock |
|---|---|
| Operator | AWS |
| API | Responses API at `https://bedrock-runtime.<region>.amazonaws.com/openai/v1` |
| Identity | AWS credentials of the process: the OpenAI SDK signs each request (SigV4, service `bedrock`). A Bedrock API key in `AWS_BEARER_TOKEN_BEDROCK` is used instead when it is set |
| Billing, audit | AWS account; CloudTrail |
| Models | `us.xai.grok-4.7` (United States) or `global.xai.grok-4.7` (any region). The bare id `xai.grok-4.7` is not served. End of life no sooner than 28 September 2027 |
| Context | 524,288 tokens, shared by input and output |
| Not offered | tools that run at the provider, remote MCP servers included |
| Pattern (core Section 3.2) | 3 |

![Figure 1 — Grok on Amazon Bedrock: the implemented `grok_bedrock` profile](images/x4_bedrock_grok_hld.png)

## 2. Profile

`grok_bedrock` `extends` the `aws` cloud profile and takes the same services as `anthropic_bedrock`:

| Seam | Binding |
|---|---|
| `llm_service` | `BedrockGrokLLMService` |
| `embedding_model` | `TitanEmbeddingModel` |
| `vector_index`, `reranker` | `S3VectorsIndex`, `BedrockReranker` |
| `guardrail_stage` | `BedrockGuardrailStage` |
| `prompt_registry` | `BedrockPromptRegistry` |
| `mcp_gateway_tool`, `delegated_runtime` | `AgentCoreGatewayTool`, `AgentCoreRuntime` |
| `observability_engine`, `infra_provisioner`, `release_pipeline` | the AWS substrate classes |

The extra `grok-bedrock` needs `openai[bedrock]` 3.2 or later: that version is the first that signs for `bedrock-runtime`.

**Landing zone.** An inference profile needs three rights for `bedrock:InvokeModel`: the profile, the model in each region it can use, and for the OpenAI-compatible endpoint the project `default` of the account. The AWS module derives them from `model_ids` and grants the project only when a Grok model is listed.

## 3. Dispositions that differ from the core

| Responsibility | Disposition | This variant |
|---|---|---|
| Output, reasoning, caching, stop sequences | as the [Grok API document](GROK_API_DESIGN.md) | the same Responses wire; effort low to xhigh; caching is implicit |
| Refusal outcome | COMPOSE | E2A's `model_routes`. `fallback_model_id` is empty by default; it can name another Grok model on Bedrock |
| Content safety | COMPOSE | `BedrockGuardrailStage` through `ApplyGuardrail`, before the call, as for Claude on Bedrock |
| `MCPToolService` | REPLACE transport, EXTEND policy | AgentCore Gateway. Grok on Bedrock calls no remote server itself |
| `DelegatedRuntime` | EXTEND | AgentCore Runtime with your own agent and read tools only |
| `BaseVectorIndex`, `BaseReranker` | REPLACE | S3 Vectors and Bedrock Rerank, with a namespace for each tenant |

Everything else keeps the core default: the business idempotency key, approval, `_act` through `io_modify`, `_confirm`, and tenant resolution at ingress.

## 4. Sequences that differ

None. A tool turn runs as in the [Grok API document](GROK_API_DESIGN.md), Section 4; only the signature differs.

## 5. Error mapping

| Signal | E2A result | Design intent |
|---|---|---|
| 429 | throttled: retried within the deadline | same |
| 5xx | transient or overloaded: retried within the deadline | same |
| `server_error`, `rate_limit_exceeded` or `slow_down` inside a 200 answer or stream | transient or throttled: retried like the same error with an HTTP status; every other code there: no retry, `FAILED` | same |
| 400 (for example the bare model id) | deterministic: no retry, `FAILED` | same |
| 401 / 403 (signature, missing right, no access to the model) | auth: no retry, alert | same |
| 200 with a `refusal` content part, or `incomplete` with reason `content_filter` | `ModelRefusal`, then `model_routes`, else `REFUSED` | same. The vendor documents neither signal for Grok clearly: **To validate** |
| `BedrockGuardrailStage` match | `GovernanceRefusal` at the guardrail stage | same |

## 6. Security, NFRs and cost

- **Identity.** The task role of the service; no key. An empty `AWS_BEARER_TOKEN_BEDROCK` keeps it that way.
- **Residency.** `us.` keeps processing in the United States. `global.` can use any commercial region; do not choose it when the region matters.
- **Lifecycle.** Grok 4.7: no sooner than 28 September 2027. Grok 4.6: no sooner than 18 August 2027. The release pipeline reports a model that retires within 90 days.
- **Cost drivers.** For 1 million tokens of Grok 4.7: $2.20 input, $0.55 cached input and $6.60 output with `us.`; $2.00, $0.50 and $6.00 with `global.`. Then guardrail units, Rerank queries and AgentCore.

## 7. Evidence

| Item | Status |
|---|---|
| Model call, tools, structured output, stream, effort | Implemented: offline replay of the real SDK; `check_llm_service` |
| SigV4 signature for service `bedrock` | Implemented: the SDK signs the replayed request. Accepted by AWS: To validate |
| Rights for the profile, the model and the project | Implemented: `terraform test` with a mock provider. Never applied |
| Titan, S3 Vectors, Rerank, Guardrails, AgentCore | Implemented: AWS service classes, offline |
| Refusal format | To validate |
| Java | Not implemented for this route |
| Live behaviour, quotas, latency | Not covered: needs live tests |

## 8. Sources (checked 30 December 2026)

| Fact | Source |
|---|---|
| Ids, endpoint, context, effort, features, dates, prices, IAM example | AWS, Bedrock model cards "Grok 4.7" and "Grok 4.6" |
| Bedrock sign-in of the SDK | OpenAI Python SDK, `openai.providers.bedrock` (3.2.0 and later) |
| Wire | SpaceXSI, REST API reference "Responses" |
