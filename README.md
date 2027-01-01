# e2a-managed-providers

<!-- e2a-docs-link -->

**Documentation:** [Enterprise-to-Agentic (E2A) Framework: Guides and API Reference](https://subhamviky.github.io/e2a-docs/) · [Choose a provider](https://subhamviky.github.io/e2a-docs/providers/) · [Compare the profiles](https://subhamviky.github.io/e2a-docs/providers/profiles/) · [Family guide (PDF)](https://github.com/subhamviky/e2a-docs/blob/main/pdf/E2A_Family_Guide.pdf)

<!-- /e2a-docs-link -->

![Managed Provider Bindings](docs/assets/managed-providers-banner.png)

[![ci](https://github.com/subhamviky/e2a-managed-providers/actions/workflows/ci.yml/badge.svg)](https://github.com/subhamviky/e2a-managed-providers/actions/workflows/ci.yml)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)

Frontier-provider managed services (Anthropic, OpenAI, Google, Meta, SpaceXSI) behind the
vendor-neutral E2A contracts, chosen by configuration. [The challenges it handles, at a glance](#challenges-handled-at-a-glance).

**Positioning:** This is a production-derived enterprise extension layer around managed AI services, not a replacement for them. It applies 13+ years of enterprise platform, customer advisory and transactional-system experience to the domain contracts, governance, approvals, evaluation, auditability and transaction safety that sit around a provider's models, retrieval, guardrails and agent runtimes. Consume the managed capability first; extend it where enterprise invariants require; build only the validated gap.

For a read-only walkthrough of configuration-based provider selection behind the E2A model contract, see the [Agent Framework Studio](https://subhamviky.github.io/enterprise-agentic-showcase/framework-studio/). It does not call providers.

> **Disclaimer.** Independent reference material for studying software architecture. There is
> no affiliation with, sponsorship by or endorsement by Anthropic, OpenAI, Google, Meta, SpaceXSI (xAI),
> Amazon / AWS, Microsoft or any other company named, and nothing here is a substitute for any
> provider's products, services, documentation, terms or support. Product names are trademarks
> of their owners, used only to identify the services. Facts change: check the provider's
> current documentation. Provided "as is", without warranty; not legal, compliance, security or
> procurement advice. Use of any provider's service is governed solely by that provider's terms.
> Full text: [docs/design/DISCLAIMER.md](docs/design/DISCLAIMER.md).

**Model-directed tool execution (optional):** [real function-call loop and offline tests](examples/concrete_agents/MODEL_TOOL_LOOP.md); live API requires explicit credentials and is not yet verified.

**Concrete agent examples:** [run five synthetic scenarios with CLI](examples/concrete_agents/README.md) · [design and evidence roadmap](docs/design/CONCRETE_AGENT_ENGINEERING.md). These are offline fixtures, not live managed agents.

**Concrete agents — consolidated design:** [business case, use cases, HLD, LLD, security, testing and evidence](docs/design/CONCRETE_AGENTS_DESIGN.md) · [PDF](docs/design/CONCRETE_AGENTS_DESIGN.pdf).

<!-- design-docs-link -->

**Design documents:** [this repository's design documents, Markdown and PDF](#design-documents) · [every design document across the portfolio](https://github.com/subhamviky/subhamviky/blob/main/DESIGN_DOCUMENTS.md)

<!-- /design-docs-link -->

## Challenges handled at a glance

**e2a-managed-providers binds frontier models and managed AI services to E2A's vendor-neutral contracts, chosen by configuration.** E2A owns the cross-cutting controls ([E2A's table](https://github.com/subhamviky/e2a-framework#challenges-handled-at-a-glance)); this package handles what differs between providers. Detail: [Evidence](#evidence), [what stays neutral and what is vendor](#supported-e2a-versions), [Retries](#retries), and [what is not proven](docs/CHALLENGES.md).

| Challenge | How it is handled | Proof |
|---|---|---|
| **Distributed-system (deterministic)** | | |
| Lock-in to one provider or cloud | A profile per provider, `extends` its cloud profile; switching is configuration; the deployment's release gate checks the profile before deploying | [profiles](tests/test_profiles_and_bindings.py), [release](tests/test_iac_release_conformance.py) |
| Retry storms across SDK and framework | One retry authority: E2A retries by error class (`llm_sdk_max_retries` = 0); an account or spend limit fails at once and is not retried | [contract](tests/test_llm_contract.py), [adapters](tests/test_llm_adapters.py) |
| Stores that behave differently per cloud | DynamoDB, Firestore and Cosmos stores each pass E2A's store contract on emulators | [stores](tests/test_stores_contract.py) |
| Cross-tenant retrieval | Vector search and knowledge bases filter by tenant (S3 Vectors, Bedrock KB, Vertex, OGX) | [AWS](tests/test_aws_services.py), [GCP, Azure, Meta](tests/test_azure_gcp_meta_services.py) |
| One tenant's key or region used for another | One provider client per set of connection values; a value passed for a call holds for that call | [connections](tests/test_client_per_connection.py) |
| Retired models in production | A model lifecycle table; the release pipeline refuses a retired model | [lifecycle](tests/test_lifecycle.py) |
| A release nobody evaluated | Without a RAG evaluation, or with one that returns NaN, the release is INCOMPLETE and nothing is rolled out, unless the project opts out (`release_rag_eval_required: false`); the report then says NOT_EVALUATED and gives no score. Only a clear "false" counts. This package has no attack cases: until the project adds its own (`_run_dynamic_security_checks`), `dynamic_security` is NOT_CONFIGURED and the release INCOMPLETE; `release_gate_allow_missing_evals: true` lets it pass | [release gate](tests/test_failed_answers_and_rag_writes.py) |
| Secrets in profiles | The release gate refuses literal secrets; keys come from the environment | [release](tests/test_iac_release_conformance.py) |
| **AI-specific (probabilistic)** | | |
| Providers that answer differently | Every adapter, through the provider's real SDK on a replayed wire, passes E2A's model contract: text, tools, structured output, stream, refusal, DLP, throttle, truncation | [contract](tests/test_llm_contract.py) |
| Refusals and content filters | Mapped to E2A's `ModelRefusal` (a Foundry output block too); a refusal route on Claude profiles | [adapters](tests/test_llm_adapters.py) |
| Injection and unsafe content | Bedrock Guardrails, Prompt Shields, Model Armor behind E2A's `ManagedGuardrailStage`; an outage, or a text Model Armor did not fully check, fails closed | [guardrails](tests/test_guardrails_e2a.py), [AWS](tests/test_aws_services.py), [Model Armor](tests/test_azure_gcp_meta_services.py) |
| A feature the model lacks | Declared per adapter; a missing one fails at startup, not mid-request | [profiles](tests/test_profiles_and_bindings.py) |
| Managed agent runtimes reaching writes | `DelegatedRuntime`: read tools only; a material tool can never be given to a runtime | [delegated](tests/test_delegated_runtimes.py) |
| Free-tier cost | The `gemini_api` daily budget stops calls before they leave the process | [gemini](tests/test_gemini_api.py) |

All account-free and in CI; one profile (`gemini_api`) has also run live with synthetic data.

## Concrete agents: start here

Hands-on concrete agents built on E2A and these provider bindings: a carrier-invoice discrepancy investigation with tool, MCP, retrieval, model, A2A and deterministic approval steps. Synthetic data; not production code.

| If you are looking at | Read |
| --- | --- |
| Applied AI architecture, specialist solutions architecture | [trust boundaries and data contracts](docs/design/CONCRETE_AGENTS_DESIGN.md#111-data-contracts-and-trust-boundaries) → the [provider design documents](docs/design/README.md) and the [models × clouds matrix](docs/design/matrix/MODEL_CLOUD_MATRIX.md) → the [agentic platform map](docs/design/platforms/AGENTIC_PLATFORM_MAP.md) |
| Forward deployed engineering, applied AI engineering | [business case, use cases and requirements](docs/design/CONCRETE_AGENTS_DESIGN.md) → [offline evals](examples/concrete_agents/evals/README.md) → [threat model](docs/design/CONCRETE_AGENT_THREAT_MODEL.md) → [evidence ledger](docs/design/CONCRETE_AGENT_EVIDENCE_LEDGER.md) |
| Agentic AI platform architecture | [ownership and implementation map](docs/design/CONCRETE_AGENTS_DESIGN.md#4-high-level-design-and-ownership) → [governed capabilities on E2A](examples/concrete_agents/governed/README.md) → [Cloud Run deployment](docs/design/CLOUD_RUN_DEPLOYMENT.md) → [ADR 0009](docs/engineering/adr/0009-recorded-live-evidence-and-owner-run-deployment.md) |
| Charges, settlement and payment platforms | [data contracts, task lifecycle and failures](docs/design/CONCRETE_AGENTS_DESIGN.md#111-data-contracts-and-trust-boundaries) → the [finance reference applications](https://github.com/subhamviky/enterprise-agentic-showcase/blob/main/docs/PORTFOLIO_ARCHITECTURE_AND_NAVIGATION.md) |
| A read-only visual tour | [agent patterns tour](https://subhamviky.github.io/enterprise-agentic-showcase/agent-patterns/) (explains the examples; does not run them) |

Managed coding agents (Claude Code, OpenAI Codex, the GitHub Copilot coding agent, Gemini CLI, GitLab Duo) work at build time and integrate with the family through A2C's standing context and `aidlc-verify` gate, not through this repository, which binds the platforms that run agents. See the [platform map, Section 4.1](docs/design/platforms/AGENTIC_PLATFORM_MAP.md#41-managed-coding-agents-on-github-and-gitlab-standing-context-and-the-change-gate).

Live evidence: an 81-case offline eval gate runs in CI. A live Gemini API free-tier run was recorded on 2026-12-21 and CI replays the recording ([report](docs/design/evidence/live-gemini-20261221.md)). The authenticated A2A specialist was deployed once to Cloud Run on 2026-12-21 and torn down ([evidence](docs/design/evidence/cloud-run-20261221/README.md)).

**Design documents:** how each provider's managed services fit E2A (replaced, extended or left
to E2A), with HLD, LLD and diagrams, in [docs/design](docs/design/README.md).

The three projects of the Order-to-Cash landscape
([order-to-cash-agentic-ai](https://github.com/subhamviky/order-to-cash-agentic-ai),
[payment-reconciliation-engine](https://github.com/subhamviky/payment-reconciliation-engine),
[financial-settlement-platform](https://github.com/subhamviky/financial-settlement-platform))
are built on [E2A](https://github.com/subhamviky/e2a-framework) and run on
`SimulatedLLMService`, with cloud as Terraform and containers as Compose. This repository
answers one question: **can those E2A seams carry real managed AI services without
changing project code?** It does this in code, with no provider or cloud account, in the
same way the projects treat cloud (IaC tested against mock providers).

> This is an architecture reference, like the projects. Only the `gemini_api` profile has
> called a live provider, and only the A2A example has run in a cloud, once, for about 12
> minutes. The Terraform modules have never been applied in a real cloud account. What *is*
> executed is listed under [Evidence](#evidence); what is not is in
> [docs/CHALLENGES.md](docs/CHALLENGES.md).

## The profiles

A profile is one YAML file: it binds a class to each E2A seam and supplies the profile layer
of E2A's resolution order (`kwargs > config > env > profile > default`). Every provider
profile **extends the cloud profile of its cloud** from [e2a-adapters](https://github.com/subhamviky/e2a-framework/tree/main/adapters)
(`aws`, `gcp`, `azure`), which binds the infrastructure: stores, message broker, outbox,
secret store and identity claims. A provider profile adds only the AI services and overrides
what it must.

| Profile | Models | Retrieval | Guardrails | Agent runtime | Infrastructure (from the cloud profile) | Telemetry |
|---|---|---|---|---|---|---|
| `anthropic_bedrock` | Claude on Amazon Bedrock | Titan embeddings, S3 Vectors, Bedrock Rerank (Cohere) | Bedrock Guardrails | AgentCore Runtime + Gateway (MCP) | `aws`: DynamoDB, SQS/SNS, outbox, Secrets Manager, Cognito claims | CloudWatch / X-Ray |
| `anthropic_claude_platform_aws` | Claude Platform on AWS (MCP connector, Managed Agents) | same AWS services | Bedrock Guardrails | Claude Managed Agents (`ant apply`) | `aws` | CloudWatch / X-Ray |
| `openai_azure` | OpenAI on Azure AI Foundry (v1 Responses API, Entra ID) | text-embedding-3, Azure AI Search (hybrid + semantic ranker) | AI Content Safety (Prompt Shields) | Responses-API agent, APIM as MCP gateway | `azure`: Cosmos DB, Service Bus, outbox, Key Vault, Entra ID claims | Application Insights |
| `google_vertex` | Gemini on Vertex AI | gemini-embedding, Vector Search (dense+sparse), Ranking API | Model Armor | Vertex AI Agent Engine, IAP MCP gateway | `gcp`: Firestore, Pub/Sub, outbox, Secret Manager, Identity Platform claims | Cloud Trace / Logging |
| `gemini_api` | Gemini through the Gemini Developer API (API key) | gemini-embedding; retrieval stays with the service | E2A stages | — | `gcp`: Firestore, Pub/Sub, outbox, Secret Manager, Identity Platform claims | Cloud Trace / Logging |
| `grok_api` | Grok through the Grok API of SpaceXSI (API key; remote MCP servers with read tools) | gemini-embedding; retrieval stays with the service | E2A stages | Responses-API agent | `gcp` | Cloud Trace / Logging |
| `grok_azure` | Grok in Microsoft Foundry (v1 Responses API, Entra ID) | as `openai_azure` | AI Content Safety (Prompt Shields) | Responses-API agent, APIM as MCP gateway | `azure` | Application Insights |
| `grok_bedrock` | Grok on Amazon Bedrock (Responses API, SigV4) | as `anthropic_bedrock` | Bedrock Guardrails | AgentCore Runtime + Gateway (MCP) | `aws` | CloudWatch / X-Ray |
| `grok_vertex` | Grok on Google Cloud (OpenAI-compatible Responses API) | as `google_vertex` | Model Armor | Vertex AI Agent Engine, IAP MCP gateway | `gcp` | Cloud Trace / Logging |
| `ogx_aws` | Llama (or any model) via OGX, formerly Llama Stack, on ECS (Bedrock inference) | OGX embeddings + vector stores | Bedrock Guardrails (OGX moderation in its Responses loop, optional) | OGX Responses API | `aws` | CloudWatch |

Each pairing is the one most commonly used in practice: Claude mostly runs on Bedrock (and
on Claude Platform on AWS for Anthropic's full API surface), OpenAI on Azure, and Gemini on
Vertex. Grok is operated by its vendor and by all three clouds over the same Responses API, so it has a profile for each
([design documents](docs/design/grok/README.md); offline evidence, no live call). Meta has no cloud of its own; Llama runs on the clouds' AI platforms or self-hosted.
The self-hosted path is OGX (formerly Llama Stack, renamed in April 2026), an open server the
customer runs, here on AWS. `meta_llama_aws` remains for one release as an alias of `ogx_aws`. Cohere appears where enterprises actually meet it, as the Bedrock
Rerank model. Which vendors were left out, and why, is in [docs/CHALLENGES.md](docs/CHALLENGES.md).

`python -m e2a_managed matrix` prints the [capability matrix](docs/CAPABILITY_MATRIX.md),
generated from the bindings. `python -m e2a_managed lifecycle <profile>` checks the configured
model ids against their published retirement dates (`e2a_managed/model_lifecycle.yaml`): a
retired id fails the release pipeline and CI, and one retiring within 90 days is reported.

## Switching provider is configuration

```python
from e2a_managed import bindings_from_profile

bindings = bindings_from_profile()                 # E2A_PROVIDER_PROFILE=openai_azure
service = AssistantService(..., llm=bindings.llm_service)
workflow.execute(state, config=bindings.config(tools=tools, governance_engine=governance))
```

Services generated by [A2C](https://github.com/subhamviky/a2c-framework) v1.4+ already bind
their model this way (`services/bindings.py`, E2A's `simulated` profile by default). The three
existing projects still build `SimulatedLLMService` in one factory each (`build_o2c_llm()`,
`build_triage_llm()`, `build_audit_llm()`); that factory is the one line a project changes
to adopt a profile. After that, a provider change is `E2A_PROVIDER_PROFILE` plus that
provider's variables (`python -m e2a_managed env <profile>` prints them).

**Vendor parameters per call.** Every vendor key is registered in E2A's central registry,
so the framework's own rule applies: a keyword passed to the inherited public method wins
for that call.

```python
agent.run(state, config, reasoning_effort="high")      # Claude effort / OpenAI reasoning / Gemini thinking
llm.process_inference(messages, tenant_id="acme", model_id="anthropic.claude-opus-4-8")
rag.retrieve(query, config, tenant_id="acme", rerank_top_n=5)
```

Java follows the same rule: `ctx.withSettings(Map.of("reasoning_effort", "high"))` wins
over the environment ([java/](java/)).

## Layout

```
e2a_managed/                     the vendor half; the neutral half is E2A's (docs/UPSTREAM.md)
  config_keys.py                 the vendor keys (the cloud keys are e2a-adapters')
  profile.py  bindings.py  capabilities.py                      re-exports of E2A's bindings and capabilities
  codec.py                       canonical conversation ↔ Anthropic / OpenAI Responses / OpenAI Chat / Gemini wire
  managed_llm.py                 ManagedLLMService(BaseLLMAgentService): provider hooks, features, refusals
  managed_rag.py                 embedding / index bases, ManagedReranker(e2a.BaseReranker), ManagedRAGPipeline
  guardrails.py                  E2A's ManagedGuardrailStage (v1.6.1), re-exported; providers add _screen
  delegated.py                   E2A's DelegatedRuntime (v1.6.1), re-exported; bound per agent with a scope
  mcp_gateway.py                 ManagedMCPGatewayTool(MCPToolService)
  mcp_client.py                  its transport on the official MCP client (extra `mcp`)
  observability.py  iac.py  release.py                          BaseObservability / BaseInfraProvisioner / BasePipeline
  offline.py  swap.py  pytest_plugin.py                         offline wire replay through the real SDKs
  providers/
    anthropic_aws/   llm_service.py  delegated_runtime.py  managed_agents/  profiles/
    openai_azure/    llm_service.py  delegated_runtime.py  profiles/
    google_vertex/   llm_service.py  profiles/
    google_gemini_api/  llm_service.py  profiles/   (GCP-01: Gemini Developer API)
    spacexsi_grok/   llm_service.py  delegated_runtime.py  infra.py  profiles/   (Grok, four routes)
    ogx/             llm_service.py  infra.py  distribution/config.yaml  terraform/  profiles/
    meta_llama/      the meta_llama_aws alias profile and old class names (one release)
  clouds/                        services shared by every provider on a cloud
    aws/    bedrock.py  substrate.py  terraform/ (+ extensions/)
    azure/  services.py  terraform/
    gcp/    services.py  terraform/ (+ extensions/)
java/                            LlmService adapters for e2a-core (Java) on the official SDKs; CI builds them
                                 against e2a-java 1.23.0; released with their own tag, java-v0.3.0
examples/                        run_landscape.py, run_project_suites.sh, live_smoke.py, aws_bindings_check.py
  concrete_agents/               the finance agents, governed capabilities and evals (not in the package)
deploy/gcp/cloudrun/             scripts to run the A2A example on Cloud Run
integration/                     tests that need orchestration, or an installation without the extra `mcp`
.github/workflows/               ci.yml, concrete-agent-evidence.yml, newest-sdks.yml (no accounts),
                                 deploy-{aws,azure,gcp}.yml (OIDC, inert by default)
docs/                            ARCHITECTURE, CAPABILITY_MATRIX, TESTING, CHALLENGES, TERRAFORM_STATE, UPSTREAM;
                                 design/ (design documents), engineering/ (decisions, security, operations)
```

## Evidence

Everything below runs with no account (in CI on every push):

(One profile, `gemini_api`, has also run live: see [`docs/CHALLENGES.md`](docs/CHALLENGES.md). The checks below are the account-free ones; no live call is part of them, and the other profiles have made no live call.)

| Check | Result |
|---|---|
| This package's tests: profiles, every LLM adapter through its **real SDK** (unary, streaming, tool round trip, structured output, per-call override, refusal and fallback, E2A DLP still applied), AWS services against AWS's own API models (botocore Stubber), Azure, Google Cloud and OGX REST shapes, **E2A's model contract (`check_llm_service`, 10 scenarios) on every profile**, the claim and checkpoint stores (e2a-adapters) against **E2A's own contract kit** (`e2a.port_contract`) on moto and, races included, on DynamoDB Local and the Firestore and Cosmos DB emulators, delegated runtimes, IaC manifests, release gate, E2A conformance | all pass; 3 are skipped without the emulators, and CI runs those 3 on them |
| The three projects' **own** test suites, at their latest `main`, each in its own venv with this package and the E2A release that the project pins (v1.22.0 when v0.6.0 was made), with the model binding swapped to each profile; O2C and audit-ai a second time with their state on the Firestore and Cosmos DB emulators | pass on every profile; no project file changed. One test of each project is left out: it checks the model factory that the swap replaces, and runs in the project's own CI. CI writes the full table to each run's summary (`EVIDENCE_FILE`). |
| Landscape scenario per profile (`examples/run_landscape.py`): policy answer, payment exceptions, order placed, order paused for four-eyes approval, audit finding flagged and explained | every profile |
| Java adapters (anthropic-java, openai-java, google-genai) against local wire replay | run in CI |
| Terraform `fmt`, `validate` and `test` with mock providers | run in CI for AWS (16 tests), Google Cloud (9), Azure (7) and OGX (2) |

### Supported E2A versions

Managed providers v0.8.2 pins the Python core (1.30.0) and the adapters (1.17.0) to the E2A v1.30.0 Git tag,
the version orchestration v0.6.3 pins too, so they install together. v0.8.1 pins E2A v1.29.0 and orchestration v0.6.2; v0.8.0 and v0.7.0 pin E2A v1.28.0, like
orchestration v0.6.1. v0.6.1 pins E2A v1.27.0, like orchestration
v0.6.0. v0.6.0 pins E2A v1.25.0, like orchestration
v0.5.4. v0.5.0 pins E2A v1.23.0, like orchestration
v0.5.3. v0.4.1 pins E2A v1.22.0, like A2C v1.17.0
and orchestration v0.5.2. v0.4.0 and v0.3.3 pin E2A v1.20.2, and v0.3.2 remains the pin for E2A v1.20.1.
Use the same Git source in consumer manifests, including the adapters subdirectory.
Consumers on an earlier E2A release should keep their compatible provider tag.

Optional orchestration v0.6.3 uses the same core source. CI checks that its
adaptive extra and this package's Gemini extra can be installed together. Neither is
required for other provider profiles. Java pins remain unchanged. v0.2.6 with
orchestration v0.3.1 remains the pair for E2A v1.16.0.

Cloud infrastructure comes from e2a-adapters. Every provider profile `extends` the cloud profile of its cloud (`aws`, `gcp`,
`azure`), which binds the stores, the message broker, the secret store and the identity claims; a
provider profile adds only the AI services and overrides what it must. Its profiles, bindings
and capabilities are E2A's own (`e2a.bindings`, `e2a.capabilities`), its refusals are E2A's
`ModelRefusal`, and every adapter is checked with E2A's model contract
(`e2a.port_contract.check_llm_service`). Since v1.6.1 the vendor-neutral half of every managed
service is E2A's too, and this package keeps only the vendor half:

| E2A (neutral) | Here (vendor) |
|---|---|
| `model_routes`; `refusal_fallback_server` skips E2A's route | `fallback_model_id` becomes a refusal route on every Claude profile (server-side fallback is not offered on the AWS platforms) |
| the `features` map: E2A drops or refuses what a model cannot take, and checks every structured result | each adapter's `features` and its `reasoning_effort` mapping |
| `ManagedGuardrailStage` and its egress variant: fail closed, `FirewallRefusal` | Bedrock Guardrails, Prompt Shields, Model Armor (`_screen`) |
| `DelegatedRuntime`: read tools only, tenant-scoped tool calls, `delegated_max_turns` | Managed Agents, Responses API, AgentCore, Agent Engine sessions |
| `BaseReranker` port, `dimensions` check | Bedrock Rerank, Vertex Ranking, Azure semantic ranker |
| `_auth_headers` hook | gateway identity (AgentCore, APIM, IAP) |
| `scopes` | profiles that bind a runtime to one agent: `scopes: {"agent:<name>": {"llm_service": "@delegated_runtime"}}` |

This package is registered as an E2A provider package (entry point `e2a.providers`), which is
what lets profiles bind its classes.

The project suites install this package with its `[all]` extra into each project's venv and then the project, whose
own E2A pin wins. So they also prove that the model adapters still work with that earlier E2A. What needs E2A
v1.25.0, such as filters, spans and the release pipeline, does not work there.

### Retries

E2A (v1.5.1+) retries a model call by error class: throttled, overloaded and transient
failures, honouring `Retry-After` within the request deadline, and throttling never opens the
circuit. So the provider SDKs do not retry (`llm_sdk_max_retries` = 0): one retry authority.
OpenAI, Grok and Claude can also report a server error, an overload or a rate limit inside an HTTP 200 answer or stream; it is
retried like the same error with an HTTP status, and every other error there is final.
`check_llm_service` proves it for every profile: a replayed HTTP 429 is retried by E2A through
each provider's real SDK.

Wire replay means the real provider SDK builds, signs (SigV4 for Bedrock) and parses the
calls; only the HTTP endpoint is replaced by a responder backed by the projects' own rules.
See [docs/TESTING.md](docs/TESTING.md).

## Quick start

```bash
pip install -e ".[dev]"
pytest -q                                              # 3 store tests skip without the emulators
python -m e2a_managed profiles
python -m e2a_managed verify openai_azure
python examples/run_landscape.py google_vertex          # needs the three projects installed
```

The extra `mcp` lets the MCP gateway tools talk to servers with sessions and with protocol revision 2026-07-28
([docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#mcp-gateway-tools)). It is part of `dev`, not of `all`.

The three skipped tests run the stores' contract, races included, on DynamoDB Local and the
Firestore and Cosmos DB emulators. Start them and set `DYNAMODB_LOCAL_ENDPOINT`,
`FIRESTORE_EMULATOR_HOST` and `COSMOS_EMULATOR_ENDPOINT`, as CI does
([.github/workflows/ci.yml](.github/workflows/ci.yml), [docs/TESTING.md](docs/TESTING.md)).

## Licence and trademarks

Apache License 2.0 ([LICENSE](LICENSE)).

This is an independent project. It is not affiliated with, endorsed by or sponsored by Anthropic, OpenAI, Google, Meta, SpaceXSI (xAI), Amazon Web Services, Microsoft or Cohere. Their names and services are referred to only to describe what this code integrates with, and they are the trademarks of their respective owners.

The full disclaimer is in [docs/design/DISCLAIMER.md](docs/design/DISCLAIMER.md).

Provider services, APIs, models, features, regions and availability may change over time. The integrations and architecture examples in this repository are reference implementations and should be validated against the respective provider's current official documentation and terms before production use.

## Verification and evidence

[Concrete agent verification ledger](docs/design/CONCRETE_AGENT_EVIDENCE_LEDGER.md) summarizes CI-verified examples, local A2A SDK interoperability, ownership boundaries and remaining live managed-service acceptance gates.

<!-- design-docs:begin -->
## Design documents

Each design document is Markdown here, with a PDF copy to view or download where one exists.

| Document | Read | PDF |
|---|---|---|
| **Core and maps:** Managed providers core design | [Markdown](docs/design/core/E2A_MANAGED_PROVIDERS_CORE_DESIGN.md) | [View](docs/design/core/E2A_Managed_Providers_Core_Design.pdf) · [Download](https://github.com/subhamviky/e2a-managed-providers/raw/main/docs/design/core/E2A_Managed_Providers_Core_Design.pdf) |
| **Core and maps:** Models × clouds matrix | [Markdown](docs/design/matrix/MODEL_CLOUD_MATRIX.md) | [View](docs/design/matrix/Model_Cloud_Matrix.pdf) · [Download](https://github.com/subhamviky/e2a-managed-providers/raw/main/docs/design/matrix/Model_Cloud_Matrix.pdf) |
| **Core and maps:** Agentic platforms × E2A family map | [Markdown](docs/design/platforms/AGENTIC_PLATFORM_MAP.md) | [View](docs/design/platforms/Agentic_Platform_Map.pdf) · [Download](https://github.com/subhamviky/e2a-managed-providers/raw/main/docs/design/platforms/Agentic_Platform_Map.pdf) |
| **Anthropic:** Claude operated by Anthropic | [Markdown](docs/design/anthropic/ANTHROPIC_OPERATED_CLAUDE_DESIGN.md) | [View](docs/design/anthropic/Anthropic_Operated_Claude_Design.pdf) · [Download](https://github.com/subhamviky/e2a-managed-providers/raw/main/docs/design/anthropic/Anthropic_Operated_Claude_Design.pdf) |
| **Anthropic:** Claude on Amazon Bedrock | [Markdown](docs/design/anthropic/CLAUDE_ON_AMAZON_BEDROCK_DESIGN.md) | [View](docs/design/anthropic/Claude_on_Amazon_Bedrock_Design.pdf) · [Download](https://github.com/subhamviky/e2a-managed-providers/raw/main/docs/design/anthropic/Claude_on_Amazon_Bedrock_Design.pdf) |
| **Anthropic:** Claude in Microsoft Foundry | [Markdown](docs/design/anthropic/CLAUDE_IN_MICROSOFT_FOUNDRY_DESIGN.md) | [View](docs/design/anthropic/Claude_in_Microsoft_Foundry_Design.pdf) · [Download](https://github.com/subhamviky/e2a-managed-providers/raw/main/docs/design/anthropic/Claude_in_Microsoft_Foundry_Design.pdf) |
| **Anthropic:** Claude on Google Cloud | [Markdown](docs/design/anthropic/CLAUDE_ON_GOOGLE_CLOUD_DESIGN.md) | [View](docs/design/anthropic/Claude_on_Google_Cloud_Design.pdf) · [Download](https://github.com/subhamviky/e2a-managed-providers/raw/main/docs/design/anthropic/Claude_on_Google_Cloud_Design.pdf) |
| **OpenAI:** OpenAI API | [Markdown](docs/design/openai/OPENAI_API_DESIGN.md) | [View](docs/design/openai/OpenAI_API_Design.pdf) · [Download](https://github.com/subhamviky/e2a-managed-providers/raw/main/docs/design/openai/OpenAI_API_Design.pdf) |
| **OpenAI:** OpenAI in Microsoft Foundry | [Markdown](docs/design/openai/OPENAI_IN_MICROSOFT_FOUNDRY_DESIGN.md) | [View](docs/design/openai/OpenAI_in_Microsoft_Foundry_Design.pdf) · [Download](https://github.com/subhamviky/e2a-managed-providers/raw/main/docs/design/openai/OpenAI_in_Microsoft_Foundry_Design.pdf) |
| **OpenAI:** OpenAI on Amazon Bedrock | [Markdown](docs/design/openai/OPENAI_ON_AMAZON_BEDROCK_DESIGN.md) | [View](docs/design/openai/OpenAI_on_Amazon_Bedrock_Design.pdf) · [Download](https://github.com/subhamviky/e2a-managed-providers/raw/main/docs/design/openai/OpenAI_on_Amazon_Bedrock_Design.pdf) |
| **OpenAI:** OpenAI on Google Cloud | [Markdown](docs/design/openai/OPENAI_ON_GOOGLE_CLOUD_DESIGN.md) | [View](docs/design/openai/OpenAI_on_Google_Cloud_Design.pdf) · [Download](https://github.com/subhamviky/e2a-managed-providers/raw/main/docs/design/openai/OpenAI_on_Google_Cloud_Design.pdf) |
| **Google Gemini:** Gemini Developer API | [Markdown](docs/design/gemini/GEMINI_API_DESIGN.md) | [View](docs/design/gemini/Gemini_API_Design.pdf) · [Download](https://github.com/subhamviky/e2a-managed-providers/raw/main/docs/design/gemini/Gemini_API_Design.pdf) |
| **Google Gemini:** Gemini on Google Cloud | [Markdown](docs/design/gemini/GEMINI_ON_GOOGLE_CLOUD_DESIGN.md) | [View](docs/design/gemini/Gemini_on_Google_Cloud_Design.pdf) · [Download](https://github.com/subhamviky/e2a-managed-providers/raw/main/docs/design/gemini/Gemini_on_Google_Cloud_Design.pdf) |
| **Meta Llama:** Llama on cloud AI platforms | [Markdown](docs/design/meta/LLAMA_ON_CLOUD_PLATFORMS_DESIGN.md) | [View](docs/design/meta/Llama_on_Cloud_Platforms_Design.pdf) · [Download](https://github.com/subhamviky/e2a-managed-providers/raw/main/docs/design/meta/Llama_on_Cloud_Platforms_Design.pdf) |
| **Meta Llama:** OGX and self-hosted Llama | [Markdown](docs/design/meta/OGX_SELF_HOSTED_LLAMA_DESIGN.md) | [View](docs/design/meta/OGX_Self_Hosted_Llama_Design.pdf) · [Download](https://github.com/subhamviky/e2a-managed-providers/raw/main/docs/design/meta/OGX_Self_Hosted_Llama_Design.pdf) |
| **Grok (SpaceXSI):** Grok API | [Markdown](docs/design/grok/GROK_API_DESIGN.md) | [View](docs/design/grok/Grok_API_Design.pdf) · [Download](https://github.com/subhamviky/e2a-managed-providers/raw/main/docs/design/grok/Grok_API_Design.pdf) |
| **Grok (SpaceXSI):** Grok in Microsoft Foundry | [Markdown](docs/design/grok/GROK_IN_MICROSOFT_FOUNDRY_DESIGN.md) | [View](docs/design/grok/Grok_in_Microsoft_Foundry_Design.pdf) · [Download](https://github.com/subhamviky/e2a-managed-providers/raw/main/docs/design/grok/Grok_in_Microsoft_Foundry_Design.pdf) |
| **Grok (SpaceXSI):** Grok on Amazon Bedrock | [Markdown](docs/design/grok/GROK_ON_AMAZON_BEDROCK_DESIGN.md) | [View](docs/design/grok/Grok_on_Amazon_Bedrock_Design.pdf) · [Download](https://github.com/subhamviky/e2a-managed-providers/raw/main/docs/design/grok/Grok_on_Amazon_Bedrock_Design.pdf) |
| **Grok (SpaceXSI):** Grok on Google Cloud | [Markdown](docs/design/grok/GROK_ON_GOOGLE_CLOUD_DESIGN.md) | [View](docs/design/grok/Grok_on_Google_Cloud_Design.pdf) · [Download](https://github.com/subhamviky/e2a-managed-providers/raw/main/docs/design/grok/Grok_on_Google_Cloud_Design.pdf) |
| **Concrete agents:** Concrete agents: business case to verification | [Markdown](docs/design/CONCRETE_AGENTS_DESIGN.md) | [View](docs/design/CONCRETE_AGENTS_DESIGN.pdf) · [Download](https://github.com/subhamviky/e2a-managed-providers/raw/main/docs/design/CONCRETE_AGENTS_DESIGN.pdf) |
| **Concrete agents:** Concrete agent engineering | [Markdown](docs/design/CONCRETE_AGENT_ENGINEERING.md) | — |
| **Concrete agents:** Threat model | [Markdown](docs/design/CONCRETE_AGENT_THREAT_MODEL.md) | — |
| **Concrete agents:** Capability and verification ledger | [Markdown](docs/design/CONCRETE_AGENT_EVIDENCE_LEDGER.md) | — |
| **Concrete agents:** Cloud Run deployment | [Markdown](docs/design/CLOUD_RUN_DEPLOYMENT.md) | — |
| **Concrete agents:** Live provider acceptance | [Markdown](docs/design/LIVE_PROVIDER_ACCEPTANCE.md) | — |
| **Records:** Engineering records (ADRs, security, operations) | [Folder](docs/engineering/) | [View](docs/engineering/E2A_Managed_Providers_Engineering_Records.pdf) · [Download](https://github.com/subhamviky/e2a-managed-providers/raw/main/docs/engineering/E2A_Managed_Providers_Engineering_Records.pdf) |

Every design document across the portfolio, in one table: [design document index](https://github.com/subhamviky/subhamviky/blob/main/DESIGN_DOCUMENTS.md).
<!-- design-docs:end -->
