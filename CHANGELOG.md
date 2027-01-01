# Changelog

Newest first. [Keep a Changelog](https://keepachangelog.com). This file was started with the engineering records (28 November 2026) and records what is known from the repository's tags and pull requests; earlier history is in the git log.

## Unreleased

- Added the four Grok design document links (`GROK_API_DESIGN.md`, `GROK_IN_MICROSOFT_FOUNDRY_DESIGN.md`, `GROK_ON_AMAZON_BEDROCK_DESIGN.md`, `GROK_ON_GOOGLE_CLOUD_DESIGN.md` and their PDFs) to the `README.md` Design documents table.
- Replaced `§` section symbols with `Section` / `Sections` in `docs/design/CONCRETE_AGENTS_DESIGN.md`.

## v0.8.2

- **Pin E2A v1.30.0** (core and adapters; adapters stay 1.17.0) and **orchestration v0.6.3** in the compatibility job. No code change in this package ([E2A changelog](https://github.com/subhamviky/e2a-framework/blob/v1.30.0/CHANGELOG.md)).
- `AGENTS.md` and `CLAUDE.md` tell a coding agent or a new contributor where the truth lives, how code is written (the E2A coding standard) and what to run before finishing. No code change.

## v0.8.1

- **Pin E2A v1.29.0** (core and adapters; adapters stay 1.17.0) and orchestration v0.6.2 in the compatibility job. No code change in this package. In your own agents, rename the hook parameter `messages` (the run's output log) to `agent_log`; the old name works until E2A's next minor release and warns. The prompt keeps its name. Read the [E2A changelog](https://github.com/subhamviky/e2a-framework/blob/v1.29.0/CHANGELOG.md).
- **The landscape scenario follows order-to-cash.** `O2CAssistant.handle` now takes one `AssistantQuery`; `examples/run_landscape.py` passed five values and failed against the project's current `main`.

## v0.8.0

Grok models of SpaceXSI (xAI), on four routes. Nothing changes for the existing profiles, except the corrections listed below. **No live Grok model was called and no landing zone was applied**; the evidence is offline replay through the official SDK, contract tests and Terraform tests.

**New: Grok**

- **Four profiles**, named after the model family:
  - `grok_api`: the Grok API with an API key (`XAI_API_KEY`), remote MCP servers with read tools, and a Responses-API agent as delegated runtime, on the `gcp` cloud profile;
  - `grok_azure`: Microsoft Foundry with Entra ID and the services of `openai_azure`;
  - `grok_bedrock`: Amazon Bedrock with signed requests and the services of `anthropic_bedrock`;
  - `grok_vertex`: Google Cloud with Application Default Credentials and the services of `google_vertex`. Its limits stay inside Google's default quota: 10 requests a minute, 2,048 output tokens.
- **One adapter on the Responses API**, through the `openai` SDK. Effort `max` becomes `xhigh`, or the highest level that the model and the route have. On Google Cloud no effort is sent, because Google's own pages disagree.
- **Encrypted reasoning stays with its provider**, also when a conversation moves between Grok and OpenAI.
- **Left out on purpose:** documents, web search and X search are not offered. An MCP server that asks for `require_approval` is refused, because the Grok API has no approval step.
- **Terraform.** Azure: `chat_model_format = "xAI"` creates an `AIServices` account with a Grok deployment. The default is unchanged. AWS: a Grok model in `model_ids` also gives the right to the project `default`.
- **Lifecycle.** Retirement dates of Grok in Foundry and on Bedrock. An entry can now name its own `source` and `checked` date.
- **Extras** `grok-api`, `grok-azure`, `grok-bedrock` (needs `openai` 3.2 or later) and `grok-vertex`; all are part of `all`.
- **Java 0.3.0** (tag java-v0.3.0): `grok_api` and `grok_azure`.
- **Documents.** [Design documents for the four routes](docs/design/grok/README.md), Markdown and PDF, a Grok row in the models × clouds matrix, and [ADR 0010](docs/engineering/adr/0010-grok-over-the-responses-wire-on-four-routes.md).

**Corrected**

- **Azure: sign-in with Entra ID works after `pip install e2a-managed-providers[openai-azure]`.** The asynchronous credentials need `aiohttp`, which the extra did not install; without it the client failed with `ImportError: aiohttp package is not installed`. The extra `azure` now includes it.
- **AWS: the right to call a model through an `eu.`, `apac.` or `global.` inference profile.** The Terraform module removed only the prefix `us.`, so the right to the model itself had a wrong name.

**To upgrade:** nothing is needed. If you deploy with Terraform on AWS and use a `global.`, `eu.` or `apac.` model id, plan and apply again.

## v0.7.0

A release without attack cases no longer passes, log entries are masked, and the landing zones have what the profiles use. **Several defaults change. Read "To upgrade" first.** Nothing here was tried in a real cloud account or against a live model.

**Versions**

- **Pin E2A core v1.28.0; the adapters stay at 1.17.0.** It installs together with orchestration v0.6.1 and A2C v1.21.0. The Java module is unchanged (java-v0.2.0). What matters here:
  - the managed guardrails (Bedrock Guardrails, Content Safety, Model Armor) get every text of a request, not only `query`. Each text is one call of the service, or two with Content Safety. Name your own long texts in `guardrail_trusted_fields`;
  - with `model_routes`, tokens and cost are counted once; they were counted twice;
  - with `with gateway_user(token, tenant_id=...)` a gateway tool in a governed workflow gets the user's own token. So `require_user` now works there ([ARCHITECTURE.md](docs/ARCHITECTURE.md)).

**Release gate**

- **A release whose attack cases never ran no longer says that they passed (EMP-055). Security. Behaviour change: releases that passed are now INCOMPLETE.** The stage `dynamic_security` answered `PASSED`, although this package has no attack cases. It now says `NOT_CONFIGURED`, and nothing is rolled out, as for a missing RAG evaluation. Implement `_run_dynamic_security_checks` in your pipeline class (true: all cases passed; false: one failed), or set `release_gate_allow_missing_evals: true`. The report still says `NOT_CONFIGURED` then. Any other answer of the hook is an error; a text such as "FAILED" counted as passed. The three deploy workflows have the new input `allow_missing_evals`, off by default; `skip_rag_eval` alone is no longer enough there.
- **Only a clear "false" switches the RAG evaluation off (EMP-056). Behaviour change.** An empty or mistyped `RELEASE_RAG_EVAL_REQUIRED` counted as an opt-out. Empty now means required, and an unknown word fails the release with an error that names the setting. The text "false" or "no" in a configuration works too; it was read as true. `release_gate_allow_missing_evals` is read in the same way, but empty means false.
- **`rag_eval` must return a finite number (EMP-055). Behaviour change.** `True` and infinity passed every threshold, and a text was converted. They are errors now. NaN still means "could not score".

**Logs and traces**

- **Log entries are masked like the traces (EMP-057). Security. Behaviour change.** The entries of the message log were written with personal data in them. They now go through the same masking, at every depth and in the keys: e-mail addresses, card numbers, phone numbers that start with `+`, US social security numbers with hyphens, and the text `Bearer <token>`. This also holds when a later step of the telemetry fails, and for the local log of `ManagedReleasePipeline`. An entry that cannot be masked is replaced by `log_entry_withheld`. Two keys with the same masked text are numbered: `[email]`, `[email] 2`. An identifier of 13 to 19 digits that is stored as text looks like a card number and becomes `[card]`. API keys, passwords, other tokens, names and postal addresses are not recognised. A workflow without an observability engine writes through E2A's own local log, which stays unmasked.
- **A card number stored as a number is masked (EMP-064). Security. Behaviour change.** This holds for logs and traces: whole numbers of 13 to 19 digits with a valid check digit, except those that can be a time since 1970. Token counts, durations, amounts and times stay as they are, also inside a nested attribute of a span. About one in ten other identifiers of that length has a valid check digit by chance and is masked too.

**Model calls**

- **A passing fault inside an HTTP 200 answer is retried (EMP-065). Behaviour change.** OpenAI and OGX can report `server_error`, `rate_limit_exceeded` or `slow_down`, or the number 429 or 5xx, in an answer or a stream, and Claude `overloaded_error`, `api_error`, `timeout_error` or `rate_limit_error` in a stream. Such a call ended at once. E2A now retries it like the same error with an HTTP status, a stream only until its first text is shown. Every other error there, a spend limit too, is still final. Gemini needed no change.
- **A tool without `parameters` works in a stream (EMP-066).** The stream ended with a `KeyError`. Such a tool now has an empty object schema, as in a normal call, and `input_schema` is accepted too.

**Retrieval**

- **`managed_rag()` works with a Bedrock knowledge base (EMP-062).** It stopped with "set embedding_model on both sides or on neither". A knowledge base embeds its documents itself, so no model is asked for. `ingest()` puts every document in `failed_keys` and logs why: the service reads its documents from its own data source. A pipeline of your own can declare the same with `embeds_itself = True`.
- **A knowledge base result without text no longer stops the search (EMP-063).** A result such as an image raised a `KeyError`. It is left out, and one warning gives the number and the kinds, without content. A search can therefore return fewer hits than `top_k`.

**Deployment** (Terraform; planned with mock providers only)

- **The Google Cloud landing zone has the message queue and the rights on the tool secrets (EMP-059). Security.** New: the topic and the subscription `e2a-<tenant>-tasks` (output `TASK_QUEUE`), the same pair with `-dlq` for parked messages, and the rights of the Tier-2 service account on these four and on the secrets that `E2A_SECRET_HEADERS` names, also in another project. The long form of a name needs a version, such as `projects/<project>/secrets/<name>/versions/latest`.
- **The Azure landing zone has them too (EMP-060). Security.** New: a Service Bus namespace without keys, with the queue `e2a-tasks`; an empty Key Vault for the tools' secrets, without purge protection, which is your choice; the rights of the Tier-2 identity to send, receive and read secrets. Outputs: `SERVICEBUS_NAMESPACE`, `KEYVAULT_URL`, `TASK_QUEUE`.
- **A second tenant fits in one AWS account and region (EMP-061).** The new variable `name_suffix`, also an input of `deploy-aws`, is added to the names of the tables, the queues and the alarm. Without it every name stays as it was. Never set or change it for a landing zone that exists: its tables would be replaced, and their data lost. `deploy-aws` now stops before the apply when a plan deletes a table.
- **Reranking and prompts on AWS are limited (EMP-068). Security. Behaviour change.** The Tier-2 role may call one reranker (`rerank_model_id`, default `cohere.rerank-v3-5:0`). Before, it had `bedrock:Rerank` but not the `bedrock:InvokeModel` that AWS asks for too. The new variable `prompt_arns` limits the prompts; without it the role reads all prompts of the account in its region, as before.
- `providers/ogx/terraform` has a commented example of a remote state.

**Examples, version and documents**

- **The model tool example sends no temperature (EMP-058).** Current reasoning models refuse the parameter. `grounded_rag.py` uses the same request.
- **`e2a_managed.__version__` is the version of the installed package (EMP-067).** It said 0.1.0. A source tree that is not installed says `0+unknown`. The capability matrix already had `gemini_api`; a test now compares it with the code.
- The design documents were read against the code and corrected. Among other things, they now say that a guardrail stage does not see retrieved text by itself, and that a model may not run between an approval and the posting.

**To upgrade**

1. Read "To upgrade" in the [E2A changelog](https://github.com/subhamviky/e2a-framework/blob/v1.28.0/CHANGELOG.md) for v1.28.0.
2. Decide on the attack cases: implement `_run_dynamic_security_checks`, or set `release_gate_allow_missing_evals: true` (`E2A_RELEASE_GATE_ALLOW_MISSING_EVALS`). Without either, no release is rolled out.
3. Check `RELEASE_RAG_EVAL_REQUIRED`: only false, no, off or 0 opt out.
4. With a managed guardrail: expect more calls, and put your own long texts, such as policies, into `guardrail_trusted_fields`. A text that the service does not accept, for example because it is too long, refuses the request.
5. If a search in your logs depends on personal data or on numeric identifiers of 13 to 19 digits, change it.
6. Only if you deploy with the Terraform modules:
   - AWS: if the service has another `RERANK_MODEL_ID`, give the repository variable, or `rerank_model_id`, the same value.
   - Azure: the module needs azurerm 4.42 or later. Service Bus Standard has a monthly base price; check it for your region.
   - The deployment identities need more rights: [TERRAFORM_STATE.md](docs/TERRAFORM_STATE.md) lists them.

## v0.6.1

- **Pin E2A core v1.27.0 and adapters 1.17.0.** No code change here. It installs together with orchestration v0.6.0 and A2C v1.20.1. What matters here:
  - an agent that calls a model after its approval and then posts is refused (`MODEL_AFTER_APPROVAL`);
  - the context budget keeps a tool call and its result together, and counts the arguments of a tool call;
  - a checkpoint store of your own must accept `decision_reason` in `decide()`;
  - with the Firestore conversation store, update every instance before you use chat turns.

  Read "To upgrade" in the [E2A changelog](https://github.com/subhamviky/e2a-framework/blob/v1.27.0/CHANGELOG.md) for v1.26.0 and v1.27.0. The Java module is unchanged (java-v0.2.0).

## v0.6.0

A picture reaches the model, a filter limits the search, and cost, time and errors are visible. **Several defaults change. Read "To upgrade" first.** Nothing here was tried in a real cloud account.

**Versions**

- **Pin E2A core v1.25.0 and adapters 1.16.0.** It installs together with orchestration v0.5.4 and A2C v1.20.0. The Java module is unchanged (java-v0.2.0). What matters here:
  - `retrieve()` refuses an unknown argument, and a filter that the index does not support;
  - a tenant or table name that contains `#` has a new key in the DynamoDB, Firestore and Cosmos DB stores;
  - the firewall searches every text field of a request for injected instructions; name exceptions with `trusted_fields`.

**Release gate**

- **`release_rag_eval_required: false` works with E2A v1.24.0 and later.** E2A now fails a score of NaN, which this package used for "not evaluated". The report of such a release now has an empty `rag_eval_score` (it was NaN) and `ragas_gate: NOT_CONFIGURED` (it was `PASSED`); the deployment metadata says `NOT_EVALUATED`, as before. The setting covers only the RAG evaluation: a pipeline of your own without attack cases stays INCOMPLETE.

**Messages, tokens and streams**

- **Images and PDF documents reach the model (EMP-023). Behaviour change.** A message with a list of parts was sent as the printed form of that list, so the model never saw the image, and no error appeared. Text, image and document parts of a user or tool message are now sent in each provider's own form, as base64 data, as a URL or as a file id where the provider has one (table in [ARCHITECTURE.md](docs/ARCHITECTURE.md)). Every other part raises `UnsupportedContentError` before anything is sent. The context budget and the quota count `image_token_estimate` (1,600) and `document_token_estimate` (10,000) instead of the length of the base64 text. E2A's checks and the managed guardrails do not read what is inside an image or a PDF. Checked against the SDKs' types and a replay server, not against live services.
- **`cost_usd` is right for every provider, with cached tokens (EMP-025). Behaviour change: recorded costs rise.** Claude, OpenAI and OGX priced every token as input. Every result now has a `usage` of four counts that do not overlap: `input_tokens` (at the normal price), `output_tokens`, `cache_read_tokens`, `cache_write_tokens`. The delegated runtimes report them too. `usage.input_tokens` of Gemini no longer contains the cached tokens, and `tokens_used` of Claude now does. One price for each kind: higher prices for long prompts, one-hour caches or priority tiers are not covered.
- **A stream ends with its stop reason, tool calls and usage (E2A-063, the adapters' side).** Read them with E2A's `process_inference_stream(..., include_result=True)`; without the option a caller gets only text, as before. The OGX adapter now asks for the usage with `stream_options`.

**Managed agents**

- **The version of a Claude managed agent can be pinned (EMP-035).** A session named only the agent id, which means its latest version, so a change of the agent reached the application without a release. Set `delegated_runtime_version`. Without it nothing changes, except one warning. `delegated_runtime_version_required: true` refuses to start without it; use it in production. `python -m e2a_managed agents` lists ids and versions, and `deploy-aws.yml` writes them into its summary (not tried in a real workspace).

**Metrics and traces**

- **Calls, tokens and cost of the model reach the metrics (EMP-049).** `e2a.llm.inference_total`, `e2a.llm.tokens` and `e2a.llm.cost_usd`, by service, agent, model and status. The tenant is a label only with `otel_metrics_tenant_label`: with many tenants it makes many time series.
- **Traces show times and errors, and their text is masked (EMP-050). Security. Behaviour change.** The agent run, the model call and each tool call now have their own span, with names of the OpenTelemetry GenAI conventions. The single span `e2a.request`, made after the run with a copy of the message log, is gone. When the application has a span open, such as that of the HTTP request, the log is added to it as events. Names, attributes, events and error messages are masked with `e2a.evals.redact` before they are exported. The gateway tools switch off the spans of the MCP client, which carried the server's error text unmasked. The masking knows e-mail addresses, card, phone and US social security numbers and bearer tokens, not the names of people.

**Dependencies and tests**

- **This package still runs beside an earlier E2A that a project pins,** as far as the model adapters and the gateway tools go (tested with the three projects on E2A v1.22.0).
- **Each SDK stops before its next major version (EMP-030).** The new workflow `newest-sdks.yml` runs the offline tests every Monday with the newest versions, without these limits. It blocks nothing.
- The offline replay (`e2a_managed/offline.py`) streams tool calls, and a responder can give the `usage` of an answer.
- The Cosmos emulator test no longer fails when the emulator refuses to delete the test container after the contract has passed.

**Retrieval**

- **A filter limits the search inside a tenant (E2A-065). Security. Behaviour change.** `retrieve(filter={"department": "hr"})` was accepted and ignored. It is now part of the query of S3 Vectors, Azure AI Search, Vertex Vector Search, OGX and Bedrock Knowledge Bases, together with the tenant. Azure can filter only by fields that the index has: name them in `azure_search_filter_fields`, else the call is refused. An unknown argument of `retrieve()` raises a `TypeError`.
- **Every hit can say its source, page and version (EMP-037).** `ParagraphIndexingPipeline` stores `source`, `page`, `version` and the fields of `metadata` of a document. Bedrock Knowledge Bases returns the address and the page of the service; both were dropped. An address can be confidential: show it only to callers who may open the document.
- **The groundedness score sees negations and changed figures (EMP-038). Behaviour change.** "Refunds are not issued within 14 days" and "within 41 days" scored 1.0 against "Refunds are issued within 14 days". Both are now 0. The older measure is `word_overlap()`. It is still a comparison of words, for English negations only; the docstring of `lexical_groundedness()` lists what it cannot see.
- **Another embedding model is refused on a filled index (EMP-039). Behaviour change.** The first ingestion into an empty S3 Vectors or Azure index stores the model with it. A different model then raises a `ValueError`. An index without an entry gives a warning and works as before. On Vertex the entry is two labels that you store once by hand. OGX needs none, because a store embeds both passages and questions with its own model.
- **A long paragraph is split (EMP-042). Behaviour change.** The limit is `chunk_max_chars`, by default 3 characters for each token that the embedding model accepts, with an overlap of `chunk_overlap_chars` (200). Shorter paragraphs keep their chunk ids. `chunk_join_headings` puts a Markdown heading before its text; it is off.
- **The reranker chooses from 20 passages, not from 5 (EMP-043). Behaviour change.** This is E2A's new `rag_candidates`. Azure takes 50 nearest passages into its fusion and semantic ranker (`azure_search_candidates`); it was four times the number of results.
- **Bedrock: managed knowledge bases, and the reranker works (EMP-040).** `bedrock_knowledge_base_type: managed` sends the request in the managed form with the user of `retrieve(user_id=...)`, so that the service applies the rights of the documents. Take the id from a verified token. Without it the call is refused, unless `bedrock_knowledge_base_user_required` is false; an empty value counts as true. `BedrockKnowledgeBaseRAGPipeline(config, reranker=...)` uses the reranker, and `rerank_top_n` from the settings counts.
- **Vertex: a deletion that may be incomplete is reported (EMP-054). Behaviour change.** Deleting a document that another process wrote removes the ids `#0` to `#255` and now puts the document in `failed_keys`. With `vertex_delete_ids`, or for a document that this process wrote, it succeeds as before. Writing a document still succeeds, because a new document cannot be told from one that another process wrote; a warning is logged once.
- **No index here keeps change numbers (E2A-064).** None of the services can compare a number and replace a whole document in one step. A document with a `change_number` therefore goes to `failed_keys`. `ParagraphIndexingPipeline` passes the numbers on to an index of your own that keeps them.

Nothing of this was tried in a real cloud account. The requests were checked against the SDKs' types and stand-ins.

**MCP gateway tools**

- **The gateway tools work with servers that have sessions, and with protocol revision 2026-07-28 (EMP-045).** Until now they sent one bare `tools/call`, which a server with sessions refuses with 400. Install the new extra `e2a-managed-providers[mcp]` (mcp 2.4 or later), and the official MCP client agrees on the revision and starts the session. **Behaviour change when mcp 2.4 or later is installed:** the first call to a server sends one or more extra requests, and a gateway that answers nothing but `tools/call` no longer works; inject an httpx transport to keep the plain call. `mcp_client_protocol_version` (E2A v1.25.0) demands one revision. A session belongs to one server, tenant, identity and token. A material call is still sent once, and a lost answer is `UNKNOWN`. Without the extra nothing changes, except that the 400 now says what to install. An injected transport must be an httpx2 one for the MCP client. mcp 2 and langchain-mcp-adapters 0.3.2 cannot be installed together, so the extra is in `dev`, not in `all`. Tested against the server of mcp 2.4.1 in a local process with the revisions 2024-11-05, 2025-03-26, 2025-06-18, 2025-11-25 and 2026-07-28; not with a gateway in a cloud account.
- **`require_user` refuses a gateway call without the user's token (EMP-052). Security. Off by default.** Without `gateway_token` a call goes out with the configured technical identity (`auth_token`, or the service's own ID token with IAP), and its rights apply instead of the person's. With `require_user: true` (`MCP_GATEWAY_REQUIRE_USER`) such a call raises `PermissionError` and nothing is sent, not even the start of a session. `APIMGatewayTool` sends only a subscription key, so with the setting it refuses every call. Leave it off for jobs without a person, and for the tools of a governed E2A workflow: E2A v1.25.0 cannot pass a user's token to a tool there, so every such call is refused. A value that is neither true nor false is an error.

**Deployment** (none of this has run in a real cloud account)

The three deployment workflows are still switched off by default.

- **A second deployment knows the first one (EMP-047). Behaviour change.** `deploy-aws`, `deploy-gcp` and `deploy-azure` lost Terraform's state with their machine, so a second run tried to create everything again. The state is now in S3 (with a DynamoDB lock table), Google Cloud Storage or Azure Blob Storage, one per tenant. A workflow stops at its first step, and names what is missing, until the variables for that storage are set; it never creates the storage. It installs Terraform 1.9.8, the version of the tests, runs one deployment of a tenant at a time, and accepts only `a-z`, `0-9` and hyphens in a tenant.
- **The AWS landing zone has what the profile's outbox, message broker and tool secrets need (EMP-048). Security. Behaviour change.** The Tier-2 role could not read the outbox, and there was no queue. New are: `dynamodb:Query` on the state table; the queue `e2a-tasks` and its `e2a-tasks-dlq`, with the rights that the broker uses; a CloudWatch alarm when one parked message waits; and the right to read the secrets that `E2A_SECRET_HEADERS` names. Each of these rights names its resource.
- **New check after an installation on AWS (EMP-048).** `examples/aws_bindings_check.py`, or the input `check_bindings` of `deploy-aws`, uses each store, the queue and the secrets once, and asks IAM whether the Tier-2 role may do the same. Run it before a consumer reads the queue.

**To upgrade**

Everybody:

1. Read "To upgrade" in the [E2A changelog](https://github.com/subhamviky/e2a-framework/blob/v1.25.0/CHANGELOG.md) for v1.24.0 and v1.25.0.
2. A script that reads `rag_eval_score` of a release without an evaluation gets `None`, not NaN.

Model calls, metrics and traces:

- Check budgets and alerts on `cost_usd` and `tokens_used`; the old numbers were too low. Add `cache_read_per_mtok` and `cache_write_per_mtok` to `model_price_table`: without them cached tokens cost the input price.
- Change dashboards that look for the span `e2a.request`.
- A message part that is not `text`, `image` or `document` is now an error, for example an `image_url` part in OpenAI's own form. Send a text file as a text part.
- In production, set `DELEGATED_RUNTIME_VERSION` and `DELEGATED_RUNTIME_VERSION_REQUIRED=true` when you use Claude managed agents.
- A project that needs a newer major version of an SDK than the extras allow has to wait for a release of this package.

Retrieval:

- **Did a call pass a filter?** It had no effect until now: check what those users could see. For the filter to find documents that are already stored: S3 Vectors and OGX need nothing if the field was stored with the chunks. Azure needs the field in the index (`Edm.String`, filterable), its name in `azure_search_filter_fields`, and a new ingestion. Vertex needs a new ingestion. `ParagraphIndexingPipeline` stored no extra fields before, so its documents have to be ingested again on every index.
- To get `source`, `page` and `version` in hits, add them to the documents and ingest again. Bedrock Knowledge Bases needs nothing.
- `metadata`, `source`, `page` and `version` of a document were ignored by `ParagraphIndexingPipeline` and are now stored. Take out what should not be. S3 Vectors limits the filterable metadata of a vector.
- **Thresholds on the groundedness score mean something else.** Most scores stay equal or fall. Measure your golden answers again before you set a threshold, or call `word_overlap()` in `_evaluate_answer` to keep the old measure.
- If you know which model filled an existing index, store it once: `index.write_description({"embedding_model": ..., "dimensions": ...})`. To change the model, fill a new index.
- `managed_rag()` now reads the index when it is built, so the index must exist and be reachable at the start.
- A document with a paragraph over the limit gets new chunk ids at its next ingestion; the old chunks are removed. Set `chunk_max_chars` to 0 to switch the splitting off, and to about a third of the default for Chinese or Japanese text.
- Set `rag_candidates` to 5 to keep the old number of candidates. A reranker may bill by the number of passages.
- Vertex: a consumer that deletes documents written by another process now sees them in `failed_keys`. Give it `vertex_delete_ids`.
- An index class of your own with its own `search()` keeps working. It needs `supports_filter = True` and the argument `filter` before a filter can be used.

MCP gateway tools:

- To use servers with sessions, install the extra `mcp`. If a package of yours already brings mcp 2.4 or later, the tools use its client from now on: try them against your gateway first.

Deployment (only if you deploy with these Terraform modules or workflows)

1. Create the storage for the state, set its variables, and move a state that you have on your own machine **before** the first run. The commands are in [`docs/TERRAFORM_STATE.md`](docs/TERRAFORM_STATE.md). A state can contain secrets as plain text, so limit who can read it.
2. Create the secrets of your tools in Secrets Manager yourself and set `E2A_SECRET_HEADERS` as a variable of the repository too. A secret that does not exist stops the plan. Set `ALARM_TOPIC_ARNS` to be told of parked messages.
3. The deployment role on AWS must also manage SQS queues and CloudWatch alarms, and call `secretsmanager:DescribeSecret`.
4. Costs on AWS, outside the free tier (list prices as known when this was written; check them for your region): the alarm about 0.10 USD a month; the two queues nothing while idle, then about 0.40 USD per million requests; a tool secret about 0.40 USD a month; the state bucket and its lock table a few cents.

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
