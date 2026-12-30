# Challenges, gaps and what is not proven

## Not proven, by design

* **One profile has run live: `gemini_api`.** On 25 November 2026 the GenAI assistant used it in a
  Google Cloud project (`gemini-3.5-flash-lite`): the calls worked, and showed
  what offline replay cannot: the model sometimes answers 503 "high demand" and then a call can
  wait its whole SDK timeout (set `LLM_SDK_TIMEOUT` low, and leave `LLM_SDK_MAX_RETRIES` at 0,
  so an agent falls back quickly); and Gemini wraps JSON in a markdown code fence even when asked for plain
  JSON (the agent must read a JSON object from a fence). Details in
  `docs/design/gemini/GEMINI_API_DESIGN.md`, Section 7. A second free-tier run, of the finance example with a
  Gemma model, was recorded on 21 December 2026, and CI replays it
  ([report](design/evidence/live-gemini-20261221.md)). The statement below holds for the other profiles.
* **No live call was made** (all profiles except `gemini_api`). The adapters are exercised through the real provider SDKs
  with the HTTP layer replaced. That proves request building, auth signing (SigV4 for
  Bedrock), parsing, streaming and tool-call mapping as the SDKs implement them. It does
  not prove service-side behaviour: quotas, latency, model quality, content-filter
  decisions, or regional availability. `examples/live_smoke.py` and the `live_smoke`
  input of the deploy workflows are the first step once credentials exist.
* **Wire fixtures can drift.** The replay encoders follow each provider's public API
  reference. Pin SDK versions; an SDK upgrade plus `e2a_managed/offline.py` is what to
  re-check.
* **Model quality.** The projects' golden and red-team evals only mean something against
  a real model. Offline they run against the deterministic rules.

## Resources and APIs to verify before a first deployment

| Item | Why | Where |
|---|---|---|
| Filters, stored embedding model, managed knowledge bases | written from the SDKs' types; never run against a real index. Try a filter that must find nothing before you rely on it for access rights | `clouds/*`, `providers/ogx/llm_service.py`, [ARCHITECTURE.md](ARCHITECTURE.md), "Retrieval" |
| `aws_s3vectors_*`, `aws_bedrockagentcore_*`, `google_model_armor_template` | recent Terraform resource types; attribute names written from provider docs, not validated here | `*/terraform/extensions/` (CI validates them non-blocking) |
| OGX `config.yaml` schema | renamed from Llama Stack in April 2026; 1.x APIs are stable, the distribution format still moves | `providers/ogx/distribution/config.yaml` |
| Vertex Vector Search delete | `removeDatapoints` takes ids only; ids are remembered per process. A deletion of a document that another process wrote removes `<doc>#0..N` and is reported in `failed_keys`, unless `vertex_delete_ids` names its ids | `clouds/gcp/services.py` |
| Agent Engine `:query` and AgentCore payload contracts | defined by the agent code you deploy; this repo states the contract it expects | `clouds/*/…Runtime` docstrings |
| Model ids (`claude-opus-5-5`, `gpt-5`, `gemini-3.8-flash`, `meta.llama4-maverick…`) | availability differs per region and account | profiles (all overridable by env) |
| Grok: how a refusal is reported | not clearly documented; the adapter maps a `refusal` part and `content_filter`. A model that declines in its own words looks like a normal answer | `providers/spacexsi_grok/llm_service.py` |
| Grok on Bedrock: the signed Responses call | the OpenAI SDK signs it; never sent to AWS | `BedrockGrokLLMService` |
| Grok on Google Cloud: effort, and the host name of the United States multi-region | two pages of the documentation disagree on the effort, so none is sent; only `global` was read in an example | `VertexGrokLLMService` |
| Grok in Foundry: the unit of `chat_capacity` | the module's default was chosen for OpenAI models | `clouds/azure/terraform` |
| Azure OpenAI `reasoning`, `prompt_cache_key` on your deployment | supported per model/deployment | `providers/openai_azure/llm_service.py` |

## Platform gaps (what a profile cannot do)

* **Bedrock** has no Anthropic MCP connector, server-side refusal fallbacks, Managed Agents,
  web search or Batches API. Use Claude Platform on AWS when they are needed; the capability
  check refuses the combination at startup.
* **Anthropic has no embedding model.** Embeddings come from the cloud (Titan on AWS).
* **Grok:** no embedding model is bound (embeddings come from the cloud), and documents, web search and X search are not
  offered. The Grok API keeps every request for 30 days unless the team has Zero Data Retention. Remote MCP servers
  work on the Grok API only and without an approval step, so read tools only.
* **OGX embeds vector-store files itself** with the store's embedding model, so the vectors E2A
  computes are not sent; each chunk is one file, which makes replace and delete exact.
* **No managed prompt registry is bound for Azure or GCP** (none is stable enough to bind).
  Prompts stay in code or in E2A's `BasePromptRegistry` with your own store.
* **S3 Vectors is vector-only, and so is `S3VectorsIndex`** (it declares `vector_search`, not
  `hybrid_search`). Keyword relevance comes from the bound reranker (Bedrock Rerank on E2A's
  `BaseReranker`), not from a client-side fusion, which was removed with E2A v1.6.1.
  OpenSearch Serverless would give native hybrid at higher cost.

* **A shared S3 Vectors index has one key space for all tenants**, so the key holds the namespace
  (`<namespace>/<chunk id>`). An index filled before v0.4.0 must be filled anew.
* **Reasoning models want their reasoning back with a tool result**: Gemini thought signatures,
  Claude thinking blocks, OpenAI and Grok encrypted reasoning items. The first tool call of a result carries
  them as `provider_data`; an application sends `tool_calls` back unchanged and never reads it.

## Design tensions

* **Double ownership.** Retries, quotas, caching and screening exist on both sides. The
  repository makes E2A the single owner of each (docs/ARCHITECTURE.md): since E2A v1.5.1 that
  includes model-call retries (the SDKs' own are 0). Teams must keep E2A quotas below
  provider quotas, or they will see provider 429s instead of E2A's typed admission refusals.
* **Managed agent runtimes vs E2A's guarantees.** Solved by binding them as the model step
  with read-only tools. Workflows that need the runtime to *act* (place orders) are
  deliberately not supported.
* **Sampling parameters.** Current Claude and OpenAI reasoning models reject `temperature`.
  Gemini ignores it from 3.6 Flash and 3.5 Flash-Lite on. E2A's `temperature` key therefore only
  reaches Llama and older Gemini models; for a newer one it is dropped and logged (`param_dropped`).
  A temperature of 0 does not make the answers of these models repeatable.
* **Stop sequences.** The OpenAI Responses API has no such parameter, and Grok rejects it. They are dropped and logged.
* **Latency SLOs.** E2A's default `llm_max_latency` (3 s) suits a simulator, not a hosted
  model. Profiles raise it to 60 s; the request deadline still bounds every call.
* **Which vendors.** Grok was added in v0.8.0, after Microsoft, AWS and Google Cloud had begun to operate it.
  Mistral and Cohere were considered and left out; Cohere already appears where enterprises use it
  (Bedrock Rerank). Adding a vendor is a folder plus a profile file.
* **Java scope.** Only the model gateway (`LlmService`) is provided in Java, because that is
  what e2a-core in Java exposes and where the Spring services would call a model. RAG,
  guardrails and runtimes stay in the Python services, as in the landscape today.
