# Changelog

Newest first. [Keep a Changelog](https://keepachangelog.com). This file was started with the engineering records (28 November 2026) and records what is known from the repository's tags and pull requests; earlier history is in the git log.

## java-v0.2.0

Only the Java module `e2a-managed-llm`. The Python package stays v0.5.0.

- **Built and tested with e2a-java 1.23.0** (before: 1.3.0). The adapters did not need a change. What changes for you comes from `e2a-core`: a workflow sends a material step once, and a key with an unknown outcome waits for a person. Read the [E2A changelog](https://github.com/subhamviky/e2a-framework/blob/v1.23.0/CHANGELOG.md) from v1.21.0.
- **New test: the adapters inside an E2A workflow.** An accepted answer posts once, and a repeat posts nothing. After a cut-off answer, a refusal or a passed deadline, nothing is posted.

## v0.5.0

What did not happen is not reported as done, and a call that costs money is not repeated behind E2A's back. **Several defaults change. Read "To upgrade" first.**

**Versions**

- **Pin E2A core v1.23.0 and adapters 1.15.0.** It installs together with orchestration v0.5.3. What matters here with a cloud profile:
  - a tool with a material effect is sent once, also through a gateway, unless it sets `honours_idempotency_key = True`;
  - the DynamoDB stores use the credentials of the `Table` that they are given;
  - retrieval without an `embedding_model` raises an error. `OGXVectorIndex` declares `keyword_search = True`, because OGX embeds the question itself, so it works without one;
  - the release gate has the status `INCOMPLETE`.

**Security**

- **An MCP server without a list of tools is refused (EMP-051). Security. Behaviour change.** The provider calls the tools of `mcp_servers` itself, without an approval, so `allowed_tools` is the only limit. A server without it was accepted with all its tools, and Claude Platform did not read the list at all. Every adapter that passes MCP servers to a provider (OpenAI Responses, the Responses and OGX runtimes, Claude Platform) now refuses such a server by name before the call, and sends the list in the provider's form. The value must be a list of tool names; OpenAI's filter object is not accepted.
- **Azure AI Search: a quote in a namespace stays part of the value in a search too (EMP-003). Security.** The deletion filter already doubled quotes; the search filter did not. One helper now writes the values of both, so an id such as `O'Brien.md` works everywhere.
- **Model Armor: a text that was not checked is refused (EMP-004). Security. Behaviour change.** When filters failed or were skipped, or the answer was empty, the request went on. That now counts as an outage: closed, or open with `guardrail_fail_open`. Sensitive data that was found and not masked is refused, also with `guardrail_fail_open`. **A template that only inspects for sensitive data, such as the one in `e2a_managed/clouds/gcp/terraform/extensions/model_armor`, now refuses requests that passed before**; to let them continue masked, give the template a de-identification setting. A filter that found nothing no longer counts as a match, so masked text is used when the other filters are clean.
- **Each call uses its own key, region, endpoint and timeout (EMP-009). Security.** The values of the first call were kept for all later ones. A model adapter now holds one client per set of connection values, at most 32 (the least recently used is dropped). The delegated runtimes do the same, and AgentCore reads an `aws_region` passed for the call.

**Release gate**

- **The release gate no longer passes a RAG evaluation that never ran (EMP-010). Behaviour change.** With no `rag_eval` bound, `ManagedReleasePipeline` recorded a score of 1.0, a PASSED gate and SUCCESS. The status is now `INCOMPLETE` (E2A v1.23.0), the `error` says why, `rag_eval_score` is empty and nothing is rolled out. Bind `rag_eval=` to run the gate. A project with nothing to evaluate opts out with one setting, `release_rag_eval_required: false` (`RELEASE_RAG_EVAL_REQUIRED`) or E2A's own `release_gate_allow_missing_evals: true`: the release goes on, the deployment metadata says `NOT_EVALUATED`, and `rag_eval_score` is NaN, not a number that nobody measured (E2A's own stage list still shows `ragas_gate: PASSED`). The deploy workflows bind no evaluation, so they fail at this gate unless they are started with the new `skip_rag_eval` input.
- **A RAG evaluation that returns NaN does not pass the release gate (EMP-053). Behaviour change.** NaN is below no threshold, so the release ended with SUCCESS. It is now INCOMPLETE, like a missing evaluation, and `release_rag_eval_required: false` applies to both.

**Answers, limits and retries**

- **A failed or cut-off model answer is no longer a success (EMP-005). Behaviour change.** An OpenAI Responses answer that ends `failed`/`cancelled`/unfinished, a Gemini finish such as `MALFORMED_FUNCTION_CALL`/`OTHER`, a stream that ends on `response.failed`/`response.incomplete` or without its terminal event, a terminated or broken-off Claude Managed Agents session, and an AgentCore / Vertex Agent Engine error object now raise `ProviderResponseError` (the call ends FAILED) instead of returning empty or partial text as SUCCESS. A content-filter stop (OpenAI `incomplete`/`content_filter`, Gemini `RECITATION`/`SPII` and the other policy finishes, a blocked Gemini prompt) is a refusal, routed like any other `ModelRefusal`. `max_output_tokens`/`MAX_TOKENS` truncation is unchanged. Claude and OGX streams are checked the same way: one that breaks off raises, and one that ends in a refusal is a refusal. A Claude Managed Agents `session.error` that the platform is retrying does not end the call; how the session ends decides.
- **Two more spend limits are not retried (EMP-024).** OpenAI `api_key_spend_limit_exceeded` and Claude `enforced_spend_limit_reached` / `contract_spend_limit_reached` were treated as throttling. They now end after one attempt as `deterministic`, also in the delegated runtimes. A 429 code that this package does not know is still retried, and logged once per process.
- **`gemini_api`: one retry authority (EMP-028). Behaviour change.** The profile set `llm_sdk_max_retries` to 2, so that one request could make nine HTTP calls while the daily limit counted three. The default is now 0, as in the other profiles. A deployment that copied `LLM_SDK_MAX_RETRIES=2` from the example environment file should remove it.
- **AgentCore Runtime: a hosted agent is started once per attempt (EMP-032). Behaviour change.** boto3 repeated the call inside each of E2A's three attempts: up to nine runs for one request, and no answer after 60 seconds. boto3 now makes one attempt (`llm_sdk_max_retries` applies, default 0) and waits as long as `llm_max_latency`. Raise that value for a slow agent. The boto3 clients for embeddings, vectors, reranking, retrieval, guardrails and prompts keep boto3's retries, because E2A does not repeat those calls.
- **AgentCore Runtime: an answer that is not JSON is named (EMP-034).** An event stream failed with a JSON parsing error. The error now gives the content type and what the contract asks for.
- **A Claude Managed Agents session is stopped when E2A gives up (EMP-033).** After the turn limit, the deadline, a cancellation or an error, the session went on working at the provider. It is now sent `user.interrupt`, unless it has ended. This can add up to five seconds to such a request. When the interrupt itself fails, the session id is logged and the first error is reported.
- **A parameter that the model cannot use is dropped and logged (EMP-026, EMP-027).** Gemini 3.6 Flash, 3.5 Flash-Lite and every later model ignore `temperature`, and Google announced that later generations will refuse it. It is now sent only to older Gemini models and Gemma. OpenAI's Responses API has no `stop_sequences`. Both cases write `param_dropped` to the message log. A temperature of 0 never made the answers of these models repeatable.
- **The IAP gateway tool keeps its ID token (EMP-046).** Each call fetched a new one and blocked the event loop meanwhile. The token is now kept per audience and renewed 300 seconds before it expires (`workload_token_refresh_seconds`), and it is fetched in a thread. `IAPGatewayTool._auth_headers` returns only a `gateway_token` given for the call; the fetched token is added when the request is sent.

**Retrieval**

- **Documents the search service refused are no longer reported as indexed (EMP-006, EMP-007, EMP-008). Behaviour change.** Azure AI Search per-document results are read on upsert and delete: a refused document raises `VectorIndexWriteError` naming its chunk id, so it lands in `failed_keys`. An OGX vector-store file is awaited to its final status (bounded by `ogx_vector_file_timeout`); `failed`/`cancelled` raises the same way. Re-ingesting a document through `ParagraphIndexingPipeline` deletes its old chunks first, so a shorter new version leaves no stale paragraph searchable; if the write then fails, the document is in `failed_keys` and a retry re-ingests it whole. Azure delete pages until nothing is left (a document over 1,000 chunks is fully removed), and Vertex delete honours `vertex_delete_ids` for documents another process indexed. From a flat list, only the ids `<doc>#..` of the document being deleted are used, never those of another document; ids of another form need the `{doc_id: [ids]}` mapping. On S3 Vectors, old chunks are deleted in batches of 500, the service's limit, so a longer document can be ingested again.
- **S3 Vectors: a search returns more than 100 results (EMP-041).** The service answers in pages of at most 100. They are now read until `top_k` is reached.

**Java and examples**

- **Java adapters: unfinished answers, deadlines, reasoning effort (EMP-011, EMP-012, EMP-020).**
  A failed, cancelled or cut-off model answer is no longer returned as a normal
  `LlmResponse`: refusals (including a blocked Gemini prompt and an OpenAI chat
  `refusal` field) throw `ModelRefusalException`, other unfinished end states throw the
  new `ModelIncompleteException` carrying the provider's reason. The request deadline
  now bounds the call: an expired deadline sends nothing (`DeadlineExceededException`)
  and the time left is passed as the SDK request timeout. `reasoning_effort` matches
  Python: Claude `minimal` becomes `low`, OpenAI `max` becomes `high`, and Gemini gets
  a thinking budget (2.x) or an accepted thinking level (3+), nothing for Gemma. Note
  the Gemini default `medium` now sends a thinking config, as in Python.
- **Example and Cloud Run fixes (EMP-013 to EMP-019).** `teardown.sh` counts a resource as absent only on a `NOT_FOUND` answer and stops with an error on any other `gcloud` failure (it also verifies the project first); the `deploy.sh` pre-flight reports a refused Cloud Run service list as "not checked". The JWT gate derives its one allowed algorithm from the configured key (RSA → RS256, EC P-256 → ES256) and refuses other key types at start-up, so an EC key no longer starts and then rejects every valid token. uvicorn's concurrency limit is 16, above the Cloud Run `--concurrency 8`, so the eighth concurrent request is not refused with 503. The MCP example client recovers after a failed `notifications/initialized` and re-initializes after the server ends its session. The model tool loop reports `incomplete`/`blocked` instead of `completed` for `finish_reason` `length`/`content_filter` and never runs tool calls from a truncated response. The Bedrock Knowledge Base example filters on `active` before ranking (**the `active` metadata value must be a boolean**). The invoice proposal check refuses non-finite discrepancies (`NaN`/`Infinity`).
- **The native Claude example runs with the current SDK (EMP-029).** `analyze()` passed `temperature`, which `messages.create` no longer knows. The argument is gone from the call and from `analyze()`.
- **The A2A example's install instruction names the version (EMP-036).** It is `a2a-sdk[http-server]==0.3.22`. The example does not run on 1.x.

**To upgrade:**

1. Give each server in `mcp_servers` its `allowed_tools`: the names of the read tools that the model may call.
2. Remove `LLM_SDK_MAX_RETRIES=2` from a `gemini_api` deployment that copied it from the example file.
3. Raise `llm_max_latency` for an AgentCore agent that needs more than 60 seconds.
4. Bind `rag_eval` on the release pipeline, or opt out with `release_rag_eval_required: false`. A script that waits for the status `FAILED` should also know `INCOMPLETE`.
5. Expect `ProviderResponseError` (status FAILED) where a failed or cut-off answer was returned as text before.
6. Model Armor: give the template a de-identification setting if requests with sensitive data are to continue masked.
7. Set `honours_idempotency_key = True` on a posting tool whose target recognises a repeated key, if it is to be retried after a timeout.
8. Read "To upgrade" in the [E2A changelog](https://github.com/subhamviky/e2a-framework/blob/v1.23.0/CHANGELOG.md).

## v0.4.1

- **Pin E2A core v1.22.0 and adapters 1.14.0.** No provider code change. The new Core and adapters change behaviour; with a cloud profile, note these points:
  - a target in `secret_headers` or `workload_token_scopes` is a full address (scheme, host and port must be the same), no longer a text prefix;
  - outbox records that cannot be published are parked after `outbox_max_attempts`: set an alert on `parked` in the sweep report;
  - with a `tool_policy`, an agent that it does not name gets no tool.

  Read "To upgrade" in the [E2A changelog](https://github.com/subhamviky/e2a-framework/blob/v1.22.0/CHANGELOG.md). It installs together with orchestration v0.5.2 and A2C v1.17.0.

## v0.4.0

E2A pins unchanged (core v1.20.2, adapters 1.13.1).

- **S3 Vectors: two tenants can store the same document id (EMP-002). Behaviour change: fill a new index.** The key of a vector was the chunk id alone, so in a shared index the second tenant replaced the first tenant's passage. The key is now `<namespace>/<chunk id>`. Search results keep the chunk id without the namespace. An index filled with an earlier version still holds the old keys: create a new index, ingest the documents again, set `vector_index_name` to it, then delete the old index. Ingesting into the old index would leave both copies of a passage. An index per tenant was not affected, but its keys change too.
- **Reasoning goes back to the model with a tool result (EMP-021, EMP-022).** Gemini 3 needs the thought signature of a function call returned, Claude needs its thinking blocks, and OpenAI needs its reasoning items when nothing is stored. The adapters dropped them. The first tool call of a result now carries them as opaque `provider_data`. **Send the `tool_calls` of a result back unchanged**, also after storing them as JSON. The data holds no answer text, another provider ignores it, and it is left out when the calls were changed. OpenAI requests with a reasoning effort and `store: false` now ask for `reasoning.encrypted_content`.
- **The managed MCP gateway tool reads `resultType` (EMP-044). Behaviour change.** Since MCP revision 2026-07-28 a tool can answer `input_required`, which counted as a finished posting. It is now `NOT_COMMITTED`, with the answer in `result`. Any other type that is not `complete`, such as a task that still runs, is `UNKNOWN` and must be reconciled. An answer without a type is complete, as before.

## v0.3.3

- **Pin E2A core v1.20.2 and adapters 1.13.1.** The DynamoDB and Firestore stores of the profiles now recognise their own write after a lost answer. It installs together with A2C v1.14.4 and orchestration v0.4.4. No provider code change.
- Links to the [documentation website](https://subhamviky.github.io/e2a-docs/) in the README and the design documents.

## v0.3.2

- **Pin E2A core and adapters v1.20.1**, which closes two cases of a repeated posting. It installs together with A2C v1.14.3 and orchestration v0.4.3. No provider code change.

## v0.3.1

- **Pin E2A core and adapters v1.20.0**, the version the whole family now shares, so this package installs together with A2C and orchestration v0.4.2. No provider behavior change from the pin itself.
- **The managed MCP gateway tool no longer reports a posting as done or not done without proof (EMP-001). Behaviour change.** A redirect or an empty answer counted as `COMMITTED`, a 5xx with a JSON-RPC error counted as `NOT_COMMITTED` although the posting may have happened, and an event-stream answer or an HTML error page raised an untyped exception. Now only a 2xx answer that holds a JSON-RPC result is a success. A 4xx, or a JSON-RPC error that says the tool never ran (-32700, -32600, -32601, -32602), is `NOT_COMMITTED`. Everything else is `UNKNOWN` and must be reconciled, as Section 6 of the core design says. Event-stream answers are read. This applies to the AgentCore, API Management, IAP and bearer gateway tools. `tests/test_mcp_gateway.py` covers 21 answers.

## v0.3.0

The A2A client's `response` is now the reply `Message` (or `Task`), not the JSON-RPC envelope: callers that read `response["result"]` must read the reply directly. E2A pins unchanged (v1.18.0).

- Give each tenant its own governed MCP gateway session and a token requested for that tenant; `registry.invoke` accepts a long-lived `mcp_gateway`.
- Build the A2A SDK client with `ClientFactory` instead of the deprecated `A2AClient`; `response` is now the reply `Message` (or `Task`) itself rather than the JSON-RPC envelope.
- Cap gateway JWT lifetime (`exp - iat`) at 15 minutes by default (configurable up to 1 hour) and test PyJWT's `nbf`/`iat` rejection.
- Add five read-only [governed finance examples](examples/concrete_agents/governed/README.md) using E2A v1.18.0 and synthetic tests.
- Add an opt-in Cloud Run entry point for the JWT-authenticated A2A specialist (`a2a_cloud_run.py`), a hash-pinned non-root image, owner-run deploy/smoke/evidence/teardown scripts and [CLOUD_RUN_DEPLOYMENT.md](docs/design/CLOUD_RUN_DEPLOYMENT.md); the SDK client accepts an HTTPS origin only with a bearer token.
- `finance.decision` completes for an invoice with no discrepancy (`status: no_discrepancy`) instead of failing; decisions carry `requested_by`.
- The governed review capability accepts an E2A provider `profile` (default `simulated`); non-JSON model output raises `AgentError`; proposal check messages say "model output".
- The governed RAG capability is described as tenant-scoped retrieval with citations; it does not generate answers.
- The governed MCP gateway takes an injected transport, HTTPS server URL and token provider, and gateway failures are tested.
- Add `examples/concrete_agents/mutation_guard.py` and run it in offline CI.
- Accept ADR 0008: the concrete agent examples stay unpackaged hands-on examples, not production code.
- Offline CI fails if concrete agent coverage drops below 77%.
- Record the CI evidence for the governed examples and file the nested budget reservation issue as e2a-framework#70.
- Add `finance.policy.answer`: claims must quote an exact span of a cited, retrieved document (`output_checks.validate_quote_spans`).
- Add offline golden and prompt-injection evals (`examples/concrete_agents/evals`, 81 synthetic cases) with CI thresholds, and a [concrete agent threat model](docs/design/CONCRETE_AGENT_THREAT_MODEL.md).
- Add a Gemini API (free tier) record/replay eval runner for `finance.review` (`evals/live.py`, `evals/cassette.py`): replay by default and in CI; live recording is owner-run only. `registry.invoke` accepts an optional `bind_profile`.

- Validate delegation and SDK origins with a shared URL parser.
- Centralize the synthetic tenant allowlist in `tenants.py`.
- Test tenant isolation, approval boundaries, discovery binding and tool limits.
- Print concrete agent coverage in offline CI.
- Document that delegation endpoints must be origins (no path) and test each rejected URL form directly.

## v0.2.7

- Align Python core and adapter pins with E2A v1.18.0.
- Vertex and Gemini Developer API request construction share one private builder. `labels` and `cached_content` are emitted only for Vertex, instead of being built and then removed. Public classes, hook signatures, auth and quota are unchanged. See [ADR 0007](docs/engineering/adr/0007-one-gemini-request-builder-for-both-variants.md).
- Check the optional Gemini extra with orchestration v0.4.1, which pins the same core tag. v0.2.6 with orchestration v0.3.1 remains the verified pair for E2A v1.16.0.

## v0.2.6

- Align Python core and adapter pins with E2A v1.16.0.
- Verify the optional Gemini and orchestration v0.3.1 extras with offline replay.

## v0.2.2
### Fixed
- Expose complete Gemini usage to E2A alongside existing metadata. Scope generated tool call IDs to the response so repeated reads remain distinct. Preserve provider-issued IDs.
### Changed
- Align both E2A Git dependencies with v1.12.0. Test the optional Gemini and orchestration extras together in isolation. No transport or Java changes.

## v0.2.1
### Fixed
- A Gemma model rejects a thinking level, so the adapter no longer sends one to it (found by the live probe in the GenAI assistant's repository). The v0.2.1 Git tag contains this fix and reports package version 0.2.0.

## v0.2.0
### Added
- The `gemini_api` profile for the Gemini Developer API (used by the Google Cloud landscape), and the model lifecycle check (a configured model past its retirement date fails).
