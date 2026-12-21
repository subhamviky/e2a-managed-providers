# Concrete agent capability and verification ledger

Last verified: 2026-12-20. Source of authenticated A2A CI evidence: merge commit [`f97870ee`](https://github.com/subhamviky/e2a-managed-providers/commit/f97870ee17030bbf37636bc1a2cddcd9ae7aab81) (PR #77), whose `concrete-agent-evidence` workflow passed. PR #78's merge commit [`dd889451`](https://github.com/subhamviky/e2a-managed-providers/commit/dd8894514441fcfa766143ad733141d2be09d3b3) also passed concrete-agent evidence. For the governed examples, the `concrete-agent-evidence` push run [50644381763](https://github.com/subhamviky/e2a-managed-providers/actions/runs/50644381763) on merge commit [`517464f`](https://github.com/subhamviky/e2a-managed-providers/commit/517464f92329af8eb8a5fef92ea3c27daf377d0a) (PR #87) passed: 126 tests OK (2 optional SDK tests skipped in that job and run in the SDK job), offline coverage 80%, and all 20 mutation-guard mutations killed. Do not infer later CI results without checking them. The Cloud Run row cites the owner run of 2026-12-21 and its committed, redacted evidence. The live Gemini row cites the committed recording of 2026-12-21, which the `gemini-record-replay` CI job replays.

These examples are hands-on exercises that close practical gaps in using E2A (authorization, request context, budgets, retrieval scoping, gateway failures). They are not production code and are not shipped in the package.

**Verified result:** Offline agent contract tests and official SDK loopback compatibility tests passed in `concrete-agent-evidence`, including a signed-JWT authenticated SDK client/server roundtrip and denial checks. These do not demonstrate deployed A2A or live managed providers.

| Capability | Implementation | Evidence level | Remaining acceptance |
| --- | --- | --- | --- |
| Governed Deterministic | [deterministic_decision.py](../../examples/concrete_agents/governed/deterministic_decision.py); tests `test_decision`, `test_decision_no_discrepancy`, `test_decision_negative_delta`, `test_decision_carries_requester`, `test_unlisted_tenant` | Offline contract CI, built on E2A v1.18.0 | Durable approval or execution |
| Governed Tool | [tool_agent.py](../../examples/concrete_agents/governed/tool_agent.py); tests `test_pages`, `test_page_limit`, `test_unlisted_tenant` | Offline contract CI, built on E2A v1.18.0 | Real invoice API or backoff; capability-level budget check (leaf-only today, see ADR 0008) |
| Governed MCP | [mcp_agent.py](../../examples/concrete_agents/governed/mcp_agent.py); tests `test_mcp`, `test_mcp_failures`, `test_mcp_url_and_token`, `test_mcp_session_per_tenant`, `test_mcp_token_bound_to_wrong_tenant`, `test_mcp_unlisted_tenant_gets_no_token`, `test_unlisted_tenant` | Offline contract CI, built on E2A v1.18.0 | Deployed gateway, gateway-side token validation, MCP protocol sessions |
| Governed tenant-scoped retrieval with citations (no answer generation) | [rag_agent.py](../../examples/concrete_agents/governed/rag_agent.py); tests `test_store_scope`, `test_poison`, `test_poison_other_tenant`, `test_evaluate_answer_rejects_unretrieved_citation`, `test_unlisted_tenant` | Offline contract CI, built on E2A v1.18.0 | Answer generation, managed search, screening of untrusted documents |
| Governed quote-span grounded answer (extractive composer, no model) | [rag_agent.py](../../examples/concrete_agents/governed/rag_agent.py), [output_checks.py](../../examples/concrete_agents/output_checks.py); tests `test_grounded_answer`, `test_grounded_answer_rejects_unsupported_claims`, `test_grounded_answer_poisoned_document`, `test_composer_sees_only_tenant_documents`, `test_validate_quote_spans_errors`, `test_unlisted_tenant` | Offline contract CI, built on E2A v1.18.0 | Model-generated claims, entailment beyond word overlap, screening of untrusted documents |
| Governed LLM | [llm_agent.py](../../examples/concrete_agents/governed/llm_agent.py); tests `test_model`, `test_profile_default_uses_factory`, `test_profile_named_uses_binder`, `test_profile_env_selects_binder`, `test_invoke_profile_default_is_simulated`, `test_model_output_not_object`, `test_unlisted_tenant` | Offline contract CI, built on E2A v1.18.0 | Provider inference (managed profiles are selected only through an injected test binder) or model quality |
| Offline golden and injection evals over the governed capabilities | [evals/](../../examples/concrete_agents/evals/README.md); 81 synthetic cases (25 injection) through `governed.registry.invoke`; thresholds in `evals/thresholds.json`; [threat model](CONCRETE_AGENT_THREAT_MODEL.md) | Offline contract CI (scripted model, mock gateway), built on E2A v1.18.0 | Any live model run (no live provider has been evaluated); semantic grounding beyond word overlap; token and cost metering |
| Live Gemini API free-tier eval with record/replay (`finance.review` through the real `gemini_api` adapter) | [evals/live.py](../../examples/concrete_agents/evals/live.py), [evals/cassette.py](../../examples/concrete_agents/evals/cassette.py); tests in `evals/test_live.py` (fake upstream and `fake_*` cassettes only) | **Live free-tier run recorded on 2026-12-21; CI replays the recording.** [Report](evidence/live-gemini-20261221.md), [cassette](../../examples/concrete_agents/evals/cassettes/gemini-20261221.json), [run notes](LIVE_PROVIDER_ACCEPTANCE.md#recorded-run-2026-12-21). Offline CI also exercises record and replay against a fake upstream | One dated run, so model drift after that date is not covered; summary token totals (empty in this run); cost; other models; Vertex AI excluded |
| Paginated invoice API | [agents.py](../../examples/concrete_agents/agents.py) | Offline contract CI | Real API auth, retries and backoff |
| Model-directed function calling | [model_tool_agent.py](../../examples/concrete_agents/model_tool_agent.py) | Mocked model transport CI | Live provider trace, latency and cost |
| Specialist routing / agent > MCP > direct | [capability_routing.py](../../examples/concrete_agents/capability_routing.py) | Offline contract CI | Bind to real E2A registry and governed MCP gateway |
| MCP Streamable HTTP | [mcp_wire.py](../../examples/concrete_agents/mcp_wire.py) | Mocked HTTP protocol CI | Real remote managed MCP gateway and authenticated identity |
| Grounded policy RAG | [grounded_rag.py](../../examples/concrete_agents/grounded_rag.py) | Offline retrieval/model fixture CI | Semantic grounding evals, real vector retrieval |
| Bedrock Knowledge Bases | [bedrock_kb_rag.py](../../examples/concrete_agents/bedrock_kb_rag.py) | Mocked boto3 client CI | Provision KB, ingest/chunk/embed/index, live retrieve and ACL |
| Claude Messages reasoning | [claude_reasoning.py](../../examples/concrete_agents/claude_reasoning.py) | Fake SDK client CI | Live inference, golden dataset and usage/cost trace |
| Deterministic finance approval | [agents.py](../../examples/concrete_agents/agents.py) | Offline contract CI | Durable idempotency, independent approval, audit and execution integration |
| Custom HTTP remote delegation | [remote_delegation.py](../../examples/concrete_agents/remote_delegation.py) | Actual loopback HTTP CI | Production identity, durable tasks, timeouts and retry |
| Official A2A SDK | [server](../../examples/concrete_agents/a2a_sdk_specialist.py), [client](../../examples/concrete_agents/a2a_sdk_client.py) | **SDK loopback interoperability + signed-JWT authenticated roundtrip CI** | Deployed identity integration, cancellation, persistence, restart recovery and deployment |
| Cloud Run deployment of the JWT-authenticated A2A specialist | [a2a_cloud_run.py](../../examples/concrete_agents/a2a_cloud_run.py), [deploy/gcp/cloudrun](../../deploy/gcp/cloudrun/README.md); tests `test_a2a_cloud_run`; CI job `cloud-run-image` | **One owner run on 2026-12-21** ([redacted evidence](evidence/cloud-run-20261221/README.md)): deployed from `81654e4` to a free-trial project on synthetic data; all five smoke steps passed against the deployed service (401 without a token, 401 with a forged token, alpha evidence with 0 writes, cross-tenant rejection, 413); torn down after about 12 minutes. Offline as before: fail-closed settings, body cap, loopback SDK smoke and image build | Production identity provider, monitoring, durable tasks, scale and availability; billing check after teardown; origin of the service-level `maxScale` of 3 |
| Streamlit architecture tour | [showcase](https://github.com/subhamviky/enterprise-agentic-showcase/blob/main/showcase/views/concrete_agents.py) | Source review only | Hosted page visual acceptance and actual recorded replay |

## Architectural ownership

- **Managed services:** provider inference, knowledge-base retrieval, SDK protocol and gateway capabilities when configured.
- **E2A and A2C:** reusable orchestration, provider adapters, governance interfaces and developer workflow; the examples do not prove every E2A control is wired into every scenario.
- **Application specialist:** financial use case, tenant/evidence checks, bounded decisions, no autonomous ledger write.
- **Operator:** cloud account, access policy, deployment, credential management, monitoring, live evaluations, approvals.

## Interview-ready walkthrough

Start with a disputed carrier invoice. The specialist retrieves all authorized invoice pages, validates completeness and compares settlement amounts. MCP is a tool-access mechanism, not a substitute for the multi-step specialist. The model can propose a tool call or reasoning output, but the application validates schema, tenant, evidence and financial invariants. For remote delegation, the official A2A SDK carries a message between independently running processes. A human-owned approval and durable executor would be needed before any financial posting.

## Explicit limitations

- Passing signed-JWT SDK loopback tests establish **local authenticated protocol interoperability and tenant denial**, not a secure production A2A service.
- No Bedrock Knowledge Base, managed MCP gateway, or native Claude call has been verified against a live account.
- The Streamlit page is an explanatory tour, not an execution-trace viewer.
- The examples are portfolio demonstrations; they are not claims of professional production LLM platform operations.
- The repository contains a model-directed function-calling loop, **not a verified LangChain/LangGraph implementation** in these examples. Other E2A orchestration modules are separate.
- A future live-evidence exercise should use synthetic data, a cost ceiling, sanitized logs, timestamps, model/SDK versions and explicit pass/fail gates.

## Live validation runbook

Use the [live provider acceptance checklist](LIVE_PROVIDER_ACCEPTANCE.md) before upgrading any capability from mocked/loopback evidence to live API or deployed runtime evidence.
