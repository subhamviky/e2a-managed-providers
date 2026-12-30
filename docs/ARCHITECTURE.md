# Architecture

## Principle: managed services fill E2A's seams; they do not replace its guarantees

E2A already separates *what* an agent does (hooks) from *how* the platform runs it
(framework-owned lifecycle: screening, idempotency, deadlines, quotas, typed outcomes).
Every managed service in this repository is bound to an existing E2A seam. None changes
the lifecycle.

```mermaid
flowchart LR
  subgraph E2A["E2A (unchanged)"]
    WF[BaseWorkflow] --> AG[BaseAgent.run]
    AG --> GOV[Governance stages]
    AG --> LLM[BaseLLMAgentService]
    AG --> RAG[BaseRAGPipeline]
    AG --> TOOLS[io_read / io_modify]
    WF --> STORE[Idempotency / Checkpoint stores]
  end
  P[(profile.yaml)] -->|bindings_from_profile| LLM & RAG & GOV & STORE
  LLM --> A[Claude: Bedrock / Platform on AWS]
  LLM --> O[OpenAI on Azure]
  LLM --> G[Gemini on Vertex]
  LLM --> X[Grok: Grok API / Foundry / Bedrock / Google Cloud]
  LLM --> M[OGX, formerly Llama Stack]
  GOV --> GR[Bedrock Guardrails / Content Safety / Model Armor]
  RAG --> V[S3 Vectors / AI Search / Vector Search / vector_io]
  STORE --> S[DynamoDB / Cosmos DB / Firestore]
```

## Seam map

| E2A seam | Anthropic on AWS | OpenAI on Azure | Google on GCP | OGX (Llama) on AWS |
|---|---|---|---|---|
| `BaseLLMAgentService` | `BedrockClaudeLLMService`, `ClaudePlatformAWSLLMService` (anthropic SDK) | `AzureOpenAIResponsesLLMService` (openai SDK, v1 endpoint) | `VertexGeminiLLMService` (google-genai) | `OGXLLMService` (openai SDK at OGX) |
| `BaseEmbeddingModel` | Titan Text Embeddings V2 | text-embedding-3-large | gemini-embedding-001 | OGX embeddings |
| `BaseVectorIndex` | S3 Vectors (vector-only; the reranker adds keyword relevance) | Azure AI Search (native hybrid) | Vertex Vector Search (dense + sparse) | OGX vector stores (hybrid search) |
| reranker (`_rerank`) | Bedrock Rerank (Cohere 3.5) | semantic ranker | Vertex AI Ranking API | – |
| fully managed RAG (optional) | Bedrock Knowledge Bases | – | – | – |
| `IngressStage` (firewall) | Bedrock Guardrails | Content Safety Prompt Shields | Model Armor | Bedrock Guardrails |
| `BasePromptRegistry` | Bedrock Prompt Management | – | – | OGX prompts |
| `MCPToolService` via gateway | AgentCore Gateway | API Management | IAP / Apigee | (ingress) |
| model-side MCP | MCP connector (Platform on AWS only) | Responses `mcp` tool | – | Responses `mcp` tool |
| delegated runtime | AgentCore Runtime / Claude Managed Agents | Responses-API agent | Agent Engine | OGX Responses |
| idempotency / checkpoint | DynamoDB conditional writes | Cosmos DB ETag | Firestore preconditions | DynamoDB |
| `BaseObservability` | OTel → ADOT → CloudWatch/X-Ray | OTel → App Insights | OTel → Cloud Trace | OTel → CloudWatch |
| `BaseInfraProvisioner` | Terraform (aws) + `ant apply` | Terraform (azurerm) | Terraform (google), reuses E2A's GCP reference | Terraform (aws) + ECS for OGX |
| `BasePipeline` | ECR, Lambda/ECS rollout, OIDC | ACR, Container Apps revisions | Artifact Registry, Cloud Run split | as AWS |

**Grok (SpaceXSI)** has a profile on each cloud and one for its own API. Its column would repeat the others, so only the
model side is listed:

| Profile | `BaseLLMAgentService` (openai SDK, Responses API) | Model-side MCP | Delegated runtime | Everything else |
|---|---|---|---|---|
| `grok_api` | `GrokAPILLMService` | Responses `mcp` tool, read tools only | `GrokAgentRuntime` | as `gemini_api` |
| `grok_azure` | `FoundryGrokLLMService` | – | `FoundryGrokAgentRuntime` | as `openai_azure`; Terraform with an `AIServices` account |
| `grok_bedrock` | `BedrockGrokLLMService` | – | AgentCore Runtime | as `anthropic_bedrock` |
| `grok_vertex` | `VertexGrokLLMService` | – | Agent Engine | as `google_vertex` |

Platform services (embeddings, vectors, guardrails, gateways, stores) live under
`clouds/<cloud>/` because they belong to the cloud, not to the model vendor: the Anthropic
and OGX profiles on AWS bind the same classes.

## Who owns what (one owner per runtime concern)

| Concern | Owner | How |
|---|---|---|
| Retries, circuit breaker | E2A `ResiliencePolicy` | SDK `max_retries=0` (`llm_sdk_max_retries`), so there's no double retry and outages stay visible |
| Deadline | E2A `Deadline` | the SDK timeout is only a backstop |
| Quota (RPM/TPM) | E2A token bucket | provider quotas are the outer limit; `max_rpm`/`max_tpm` should be set below them |
| Prompt cache | E2A decides *what* (static prefix ≥ threshold) | provider decides *how*: Claude `cache_control`, OpenAI and Grok `prompt_cache_key`, Gemini `cached_content` |
| Reasoning depth | `reasoning_effort` | Claude `output_config.effort`, OpenAI `reasoning.effort`, Gemini `thinking_level/budget` |
| Sampling | not sent to Claude, OpenAI and Grok | current reasoning models reject it; still sent to Llama and to the Gemini models that use it. From Gemini 3.6 Flash and 3.5 Flash-Lite on it is ignored, so the adapter drops it and logs `param_dropped` |
| Refusal | `ModelRefusal` (typed); E2A's `model_routes` answer it with another model | `fallback_model_id` becomes a refusal route on every Claude profile here; a platform that falls back server-side declares `refusal_fallback_server`, and E2A then takes no route (Anthropic documents server-side fallback, beta, for the Claude API and Claude Models on Google Cloud, Anthropic managed) |
| Input screening | E2A pattern firewall **and** the managed guardrail | the managed stage fails closed; since E2A v1.28.0 it screens every text of the request, one call for each, except `guardrail_trusted_fields` |
| Output DLP | E2A egress DLP | always on, whatever the provider does |
| Material effects | E2A `_act` through `io_modify` | never handed to a managed runtime (see below) |

## Delegated agent runtimes

Managed agent runtimes run the reasoning loop on the provider's side. Binding them as a
replacement for `BaseAgent` would move idempotency, approvals and material actions out
of E2A. So a runtime becomes the agent's **model step**:

```
screen → _prepare → decide → _apply_policy → _build_messages
      → infer == DelegatedRuntime (one managed session/run)
      → _evaluate_output → _act (io_modify) → _confirm → redaction
```

* A tool marked `material = True` cannot be bound to a runtime (`MaterialToolRefused`).
* Host-side tool calls (Claude Managed Agents custom tools, Responses function calls) run
  through the tool's own `execute()`, scoped to the request's tenant.
* Runtimes that call tools themselves (AgentCore, Agent Engine) reach only the read
  targets declared in the gateway's IaC.
* The run is bounded by `delegated_max_turns` and by E2A's request deadline.

* A Claude managed agent runs in the version named by `delegated_runtime_version`. Without it every
  session uses the latest version: a warning says so at start, and
  `delegated_runtime_version_required` refuses to start.

## MCP gateway tools

`BearerGatewayTool`, `AgentCoreGatewayTool`, `IAPGatewayTool` and `APIMGatewayTool` send one `tools/call` per
call and report `COMMITTED`, `NOT_COMMITTED` or `UNKNOWN` from the HTTP answer.

| | Without the extra `mcp` | With `e2a-managed-providers[mcp]` (mcp 2.4 or later) |
|---|---|---|
| Server | only one that accepts a call without a session | with sessions, without them, and revision 2026-07-28 |
| Revision | none is sent; `mcp_client_protocol_version` is refused | the newest that both sides speak, or exactly `mcp_client_protocol_version` |
| Injected `transport` | httpx | httpx2. With an httpx transport the tool sends plain calls, as without the extra |

- The first call asks the server for its revision and, before 2026-07-28, starts a session. Later calls of the
  same tool object reuse what was agreed. A session belongs to one server, tenant, identity and token; the memory holds
  a digest of the credentials, not the credentials. A renewed token starts a new session.
- A material call is sent once: no redirect is followed and nothing repeats it. An answer that is lost or cannot
  be read is `UNKNOWN`. When the connection could not be started, the tool was not called: `NOT_COMMITTED`.
- When a session has ended (404), a read is sent once more in a new session. A material call checks an earlier
  session with a `ping` first, so it finds that out before anything is posted. If the session ends just after
  that check, the outcome is `NOT_COMMITTED`, and the next call starts a new session.
- Sessions are not closed with a DELETE; the server ends them when they are idle. A tool whose credentials differ
  in every call, such as signed requests, starts a session for each.
- Not supported: the answers to `input_required`, tasks, and tools with `x-mcp-header` parameters, which a server
  of revision 2026-07-28 refuses without their headers.
- mcp 2 and langchain-mcp-adapters 0.3.2 cannot be installed together, so the extra is not part of `all`.

`BearerGatewayTool` falls back to the configured `auth_token`, and `IAPGatewayTool` to the service's own ID token,
when a call has no `gateway_token`. The rights of that technical identity then apply, not those of the person.
Set `require_user: true` (`MCP_GATEWAY_REQUIRE_USER`) where people act: such a call is refused with a
`PermissionError` before anything is sent. `APIMGatewayTool` sends only a subscription key, which names no person,
so with `require_user` it refuses every call.

Your own code gives the token with the call: `tool.execute(..., gateway_token=...)`. For a tool that a governed E2A
workflow or agent calls (`io_read.call(...)`, `io_modify.call(...)`), run it in a block (E2A v1.28.0):

```python
from e2a import gateway_user

with gateway_user(user_token, tenant_id=identity.tenant_id):       # both from the verified request
    workflow.execute(state, config)
```

- Only the tools that send a user's token get it, so not `APIMGatewayTool`, and only in requests of that tenant.
  Without a block, or in a request of another tenant, a call with `require_user` is refused as before.
- E2A keeps the token in no state, log, span or checkpoint. A workflow that paused has none any more: `resume()`
  needs a block of its own, with the token of the person on whose behalf it continues.
- With an E2A before v1.28.0, which a project may pin, there is no such block: a call with `require_user` in a workflow is
  always refused.

All of this was tested against the server of mcp 2.4.1 in a local process with the revisions 2024-11-05 to
2026-07-28, and with scripted answers. It was not tried with a gateway in a cloud account.

## Images and documents in a message

The `content` of a user or tool message is a text or a list of parts, in E2A's form
(`e2a.llm_types`). Each adapter sends a part in its provider's own form. What the provider has no
form for raises `UnsupportedContentError` before anything is sent.

| Part | Claude | OpenAI Responses | Gemini | Chat Completions (OGX) |
|---|---|---|---|---|
| image, base64 `data` | yes | yes | yes | yes |
| image, `url` | yes | yes | yes, with `media_type` | yes |
| PDF, base64 `data` | yes | yes | yes | yes |
| PDF, `url` | yes | yes | yes, with `media_type` | no |
| `file_id` of the provider's file store | yes | yes | no (use the file's `url`) | PDF only |
| in a tool message | yes | yes | yes | no, text only |

* Images: PNG, JPEG, WebP and GIF; for Gemini PNG, JPEG, WebP, HEIC and HEIF. Documents: PDF only.
  Send a text file as a text part.
* **E2A's checks do not read what is inside an image or a PDF.** The search for injected instructions
  and the managed guardrails see text. Treat what a model reads from a file as untrusted input.
* A `url` is fetched by the provider, not by this package, and only `https`, `http` (and `gs` for
  Gemini) are accepted.
* The context budget and the quota count `image_token_estimate` (1,600) for an image and
  `document_token_estimate` (10,000) for a document, not the length of the base64 text. Raise the
  second for long documents: too low a value lets a request through that the provider then refuses.
* The forms were checked against the types of the installed SDKs and sent through those SDKs to a
  replay server, not to a live service. Whether a model, or a server behind OGX, reads images or PDFs
  is up to that model. Whether Bedrock accepts a `url` or a `file_id` was not confirmed.

## Retrieval

What each index does with the optional abilities of E2A v1.25.0 or later. Everything here was checked against the SDKs'
types and stand-ins that evaluate the requests, not in a cloud account.

| | S3 Vectors | Azure AI Search | Vertex Vector Search | OGX | Bedrock Knowledge Bases |
|---|---|---|---|---|---|
| Filter inside a tenant, `retrieve(filter={...})` | metadata filter | OData, only fields named in `azure_search_filter_fields` | restricts | `filters` on file attributes | `andAll` with the tenant |
| Documents that are already stored | can be filtered | ingest again after adding the field to the index | ingest again (`doc_id` works at once) | can be filtered | as the ingestion job wrote them |
| Where the embedding model is stored | a vector `e2a-index-description` | a document `e2a-index-description` | labels of the Index, stored by hand | not needed: the store has one model and embeds both sides | not needed: the service embeds |
| Document change numbers (E2A-064) | no | no | no | no | no ingestion here |

* **Filter.** The namespace of the tenant always applies too, and cannot be filtered by. S3 Vectors, Azure, Vertex
  and OGX hold the values as text, so `1` and `'1'` are the same there. A passage without the field is not found.
* **Change numbers.** None of these services can compare a number and replace all passages of a document in one
  step, so no index here declares `supports_change_numbers`. A document with a `change_number` goes to
  `failed_keys`. Keep the events of one document in order before they reach the index, for example with a FIFO
  queue per document. `ParagraphIndexingPipeline` passes the numbers on to an index of your own that keeps them.
* **Embedding model.** The first ingestion into an empty index stores the model and its dimensions. Another model is
  then refused with a `ValueError`; an index without an entry gives a warning. Only `ingest()` writes the
  entry. To change the model, fill a new index and set `vector_index_name` to it. For Vertex, and for an index that
  you filled earlier with a model you know, store the entry once:
  `index.write_description({"embedding_model": "gemini-embedding-001", "dimensions": 768})`.
* **Source, page and version.** `ParagraphIndexingPipeline` stores them, and the fields of `metadata`, when a
  document has them, and every hit returns them. Documents ingested before do not have them until they are ingested
  again. Bedrock Knowledge Bases returns address and page at once. A source address can be confidential: show it only
  to callers who may open the document.
* **Size of passages.** A paragraph over `chunk_max_chars` is split. The default is 3 characters for each token of
  the model's limit, which suits European languages; set about a third of it for Chinese or Japanese.
* **Groundedness.** `lexical_groundedness()` compares words, figures and negations. It is no proof of the meaning;
  its docstring lists what it cannot see. The older measure is `word_overlap()`.
* **Bedrock Knowledge Bases.** `bedrock_knowledge_base_type: managed` needs `retrieve(user_id=...)`. The service trusts
  that id, so take it from a verified token. A result without text, such as an image, is left out, and the log says how
  many. `managed_rag()` works with it bound as `rag_pipeline`: `retrieve()` asks the service, and `ingest()` puts every
  document in `failed_keys`, because the service reads its documents from its own data source.

## Tokens, cost, metrics and traces

* Every result has `usage` with `input_tokens`, `output_tokens`, `cache_read_tokens` and
  `cache_write_tokens`. They do not overlap: `input_tokens` is the input at the normal price. OpenAI and
  Gemini count cached tokens inside their input, so the adapter subtracts them; Claude does not.
  `tokens_used` is the sum. With E2A's `model_price_table`, `cost_usd` prices each kind.
* There is one price for each kind. Different prices for long prompts, for a cache of one hour or for
  a priority tier are not covered, and storage of a Gemini context cache is not part of a call.
* A stream ends with the same facts for `process_inference_stream(..., include_result=True)`.
* Metrics: `e2a.llm.inference_total`, `e2a.llm.tokens` (label `direction`) and `e2a.llm.cost_usd`, by
  service, agent, model and status. The tenant is a label only with `otel_metrics_tenant_label`.
* Traces: one span each for the agent run, the model call and each tool call, with real times and the
  error, named after the OpenTelemetry GenAI conventions (still in development). All text in them is
  masked with `e2a.evals.redact`: e-mail addresses, card numbers, phone numbers that start with `+`, US social
  security numbers with hyphens, and the text `Bearer <token>`. API keys, passwords, other tokens, names and postal
  addresses are not recognised.
* The entries of the message log are masked in the same way before they are written as JSON lines (EMP-057). An entry
  that cannot be masked is replaced by `log_entry_withheld`. This holds with one of this package's observability engines
  bound, and for the local log of `ManagedReleasePipeline`; a workflow without an engine uses E2A's own local log, unmasked. A card number stored as a number is masked too (EMP-064):
  13 to 19 digits with a valid check digit that are not the time since 1970; every other number stays a number.
* The MCP client of the extra `mcp` makes spans of its own, with the server's error text unmasked. The gateway tools
  switch them off; the tool span has the call, and the server still gets the trace context. Other instrumentation
  that you install, such as for httpx or a provider's SDK, exports what it exports: this package does not mask it.
* The application sets up the OpenTelemetry SDK. Its providers and exporter decide where the data goes.

## Composition (the reusable part)

`bindings_from_profile()` is generic: it imports `module:Class` per seam and builds each
one lazily as `Class(config=profile_config)`. So a deployment installs only the SDKs of the
profile it runs, and a new provider is a new folder plus a profile file. Startup
verification (`Bindings.verify`) fails fast when a profile requires a capability its
platform does not offer (for example `mcp_connector` on Bedrock).
