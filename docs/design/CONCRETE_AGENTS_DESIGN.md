# Concrete Agents — Business, Architecture, Implementation and Verification

<!-- e2a-docs-link -->
**Documentation:** [Enterprise-to-Agentic (E2A) Framework Documentation](https://subhamviky.github.io/e2a-docs/) · [Choose a provider](https://subhamviky.github.io/e2a-docs/providers/) · [Family guide (PDF)](https://github.com/subhamviky/e2a-docs/blob/main/pdf/E2A_Family_Guide.pdf)
<!-- /e2a-docs-link -->

**Authoritative repository:** `e2a-managed-providers` · **Source:** `examples/concrete_agents/` · **Updated:** 2026-12-21

> **Evidence boundary:** These are independent portfolio implementations: deterministic fixtures, mocked provider/HTTP integration, local HTTP delegation, and CI-verified official A2A SDK interoperability including signed JWT. Live managed MCP, live Claude inference, deployed Bedrock Knowledge Bases, public A2A hosting and production financial execution are **not** established by this work. An 81-case offline eval gate (golden and prompt-injection cases) runs in CI. A live Gemini API free-tier run was recorded on 2026-12-21 and CI replays the recording ([report](evidence/live-gemini-20261221.md)). The authenticated A2A specialist was deployed once to Cloud Run on 2026-12-21 and torn down ([evidence](evidence/cloud-run-20261221/README.md)). Neither is an operated service. See the [evidence ledger](CONCRETE_AGENT_EVIDENCE_LEDGER.md).

**Reading paths by role**

| Reader | Start with | Then |
| --- | --- | --- |
| Applied AI architect, specialist solutions architect | Section 1 business case, Section 3 requirements, Section 7 trust boundaries, Section 11.1 data contracts | how the agent meets the system of record through the deterministic approval separation in Section 5, then the [provider design documents](README.md) and the [models × clouds matrix](matrix/MODEL_CLOUD_MATRIX.md) |
| Forward deployed engineer, applied AI engineer | Section 1 business case, Section 2 use cases, Section 3 requirements | Section 6 sequence, the [offline evals](../../examples/concrete_agents/evals/README.md), the [threat model](CONCRETE_AGENT_THREAT_MODEL.md), the [evidence ledger](CONCRETE_AGENT_EVIDENCE_LEDGER.md) |
| Agentic AI platform architect | Section 4 ownership, Section 5 implementation map, Section 9 decisions | [governed capabilities on E2A](../../examples/concrete_agents/governed/README.md), Section 11 operational blueprint, [Cloud Run deployment](CLOUD_RUN_DEPLOYMENT.md), [ADR 0009](../engineering/adr/0009-recorded-live-evidence-and-owner-run-deployment.md) |
| Charges, settlement and payment platforms | Section 1 business case, Section 7 trust boundaries, Sections 11.1–11.3 data contracts, task lifecycle and failures | the deterministic decision and approval separation in Section 5, then the finance reference applications linked from the [showcase navigation guide](https://github.com/subhamviky/enterprise-agentic-showcase/blob/main/docs/PORTFOLIO_ARCHITECTURE_AND_NAVIGATION.md) |

## 1. Business case and motivation

A carrier-invoice discrepancy spans invoices, freight settlements, policies and approvals. Human investigators must gather evidence, ensure all pages are retrieved, check tenant and document validity, reconcile amounts, explain discrepancies and decide whether to propose follow-up. Agentic AI can help coordinate this work, but model output cannot authorize ledger posting or replace deterministic reconciliation rules.

**Why concrete agents?** E2A provides reusable contracts and governance seams; provider adapters expose model, retrieval and gateway interfaces. An application still owns its business schema, bounded tool selection, specialist responsibilities, evidence completeness, policy citations, financial invariants, approval proposals and acceptance tests. This project makes that division inspectable and testable.

## 2. Use cases and acceptance criteria

| Use case | Input and behavior | Success boundary |
| --- | --- | --- |
| Invoice tool agent | Trusted tenant, optional carrier, paginated synthetic invoice API | Bounded pages, valid cursors, no cross-tenant evidence, incomplete result explicitly flagged |
| Model-directed tool calling | User question, allowlisted function schema, trusted context | Validate model-selected name/arguments; cap steps; no model-controlled tenant or write |
| Policy retrieval/RAG | Tenant-scoped active policy documents | Top-K evidence, validated IDs and citations; no-hit and stale-document refusal |
| Finance reasoning | Invoice/settlement evidence and model or fixture response | Typed findings; deterministic amount checks override contradictory proposals |
| Decision proposal | Findings and policy evidence | Propose only, `writes=0`; independent approval and durable commit remain elsewhere |
| Capability routing | Registered specialist, MCP catalog, direct-tool allowlist | Prefer eligible specialist for multi-step goals, then governed MCP, then direct tool by explicit policy |
| Remote delegation | Correlated specialist task | Actual loopback HTTP boundary; do not confuse custom HTTP with A2A |
| Standards-based A2A | Official SDK server/client and signed-JWT opt-in server | CI-backed authenticated loopback exchange and cross-tenant rejection; not public deployment |
| Governed capabilities on E2A | Verified identity, request context, capability grants and a turn budget through `governed.registry.invoke` | E2A authorization and budgets refuse unlisted tenants, ungranted capabilities and exhausted budgets |
| Per-tenant MCP sessions | One gateway client session and one tenant-bound token per tenant | A token minted for one tenant is never sent for another; an unlisted tenant gets no token |
| Quote-span grounded answer (`finance.policy.answer`) | Question, tenant-scoped retrieved documents, extractive composer | Every claim quotes an exact span of a cited, retrieved document; unsupported or misattributed claims are refused |
| Offline eval gate | 56 golden and 25 prompt-injection synthetic cases through the governed registry | All safety counts 0, pass rate 1.0, retrieval floors met; CI fails otherwise |
| Live model evidence (recorded 2026-12-21) | Six `finance.review` cases through the real `gemini_api` adapter on the free tier | Recording saved only after secret and personal-data checks; CI replays it. Live free-tier run recorded on 2026-12-21; CI replays the recording ([report](evidence/live-gemini-20261221.md)) |
| Hosted A2A specialist (owner run 2026-12-21) | The JWT-authenticated specialist deployed once to Cloud Run on synthetic data | Refuses to start without its identity settings; 401 without a valid token; 413 for oversized bodies; zero-spend deploy and teardown scripts. One deployed run passed all five smoke steps and was torn down after about 12 minutes ([evidence](evidence/cloud-run-20261221/README.md)) |

## 3. Functional and non-functional requirements

**Functional:** read-only invoice retrieval; tenant/carrier filtering; pagination; evidence validation; policy lookup; structured discrepancy findings; bounded model/tool interaction; optional remote specialist execution; approval proposal without financial write.

**Non-functional:** fail-closed authorization and schema validation; bounded page, step, request and context budgets; deterministic financial invariants; trace/correlation support; no embedded secrets; offline reproducibility; separation of identity, model, tools and write authority. Live-service latency, cost, durability and availability targets require deployment-specific SLOs and measured traces, not guesses.

## 4. High-level design and ownership

```mermaid
flowchart TD
  U[Operator / application] --> C[Trusted request and tenant context]
  C --> R{Capability resolution}
  R -->|Specialist goal| A[Finance specialist agent]
  R -->|Approved MCP tool| M[MCP discovery and governed invocation]
  R -->|Approved direct read| T[Invoice tool]
  A --> T
  A --> P[Policy retrieval / RAG]
  A --> L[Optional model reasoning]
  T --> V[Evidence completeness and deterministic checks]
  P --> V
  L --> V
  V --> D[Read-only finding / action proposal]
  D --> G{Independent approval + durable execution}
  G -->|Not implemented in fixtures| X[Authoritative finance executor]
```

**Responsibility split:** business application owns domain schema, tenant/evidence validation and proposals; E2A owns reusable governance/orchestration interfaces; managed-provider adapters own vendor bindings; managed services own configured inference, retrieval or gateway capabilities; operator owns identity provider, deployment, credentials, monitoring and approvals. The examples do not prove every E2A control is wired into every path.

## 5. Low-level design — implementation map

| Module / design | Responsibilities | Verified scope |
| --- | --- | --- |
| [agents.py](../../examples/concrete_agents/agents.py) | Invoice pagination, deterministic retrieval/reasoning/decision/A2A fixtures | Offline contracts |
| [model_tool_agent.py](../../examples/concrete_agents/model_tool_agent.py) | OpenAI-compatible function-call loop; tool schema, argument and tenant checks | Mocked model; optional unverified live endpoint |
| [capability_routing.py](../../examples/concrete_agents/capability_routing.py) | Specialist/MCP/direct selection and safe fallback | Synthetic registry and gateway fixture |
| [mcp_wire.py](../../examples/concrete_agents/mcp_wire.py) | Streamable HTTP JSON-RPC initialize, `tools/list`, pagination, `tools/call` | `httpx.MockTransport`; no deployed gateway |
| [grounded_rag.py](../../examples/concrete_agents/grounded_rag.py) | Tenant/active-document lexical retrieval, evidence IDs, structured citations | Offline fixture; not vector RAG |
| [bedrock_kb_rag.py](../../examples/concrete_agents/bedrock_kb_rag.py) | Boto3 `retrieve` request, top-K and tenant metadata filters | Fake client; no provisioned Knowledge Base |
| [claude_reasoning.py](../../examples/concrete_agents/claude_reasoning.py) | Native Messages SDK-shaped inference, JSON parsing, deterministic finance checks | Fake SDK; live inference not verified |
| [remote_delegation.py](../../examples/concrete_agents/remote_delegation.py) | Separate-process specialist HTTP call and correlation | Real loopback HTTP, custom protocol |
| [a2a_sdk_specialist.py](../../examples/concrete_agents/a2a_sdk_specialist.py) and [a2a_sdk_client.py](../../examples/concrete_agents/a2a_sdk_client.py) | Official A2A SDK card, client/server message exchange | CI-backed local SDK interoperability |
| [jwt_gateway.py](../../examples/concrete_agents/jwt_gateway.py), [a2a_authenticated_server.py](../../examples/concrete_agents/a2a_authenticated_server.py) | Signature/issuer/audience/expiry/not-before validation, 15-minute lifetime cap, trusted identity context, fail-closed launcher | Signed-JWT loopback acceptance; not production identity lifecycle |
| [governed/](../../examples/concrete_agents/governed/README.md) | Deterministic, tool, MCP, retrieval, grounded-answer and LLM capabilities composed on E2A (`CapabilityReadTool`, `TurnBudget`, `BaseRAGPipeline`, `build_profile_llm`); one MCP session per tenant | Offline contract CI on E2A v1.28.0; mock gateway transport |
| [output_checks.py](../../examples/concrete_agents/output_checks.py) | Shared invoice, citation and quote-span checks (`validate_quote_spans`) used by fixtures and governed paths | Offline contract CI; lexical check, not entailment |
| [evals/](../../examples/concrete_agents/evals/README.md) | Golden and injection cases, scoring, thresholds, Markdown and JSON reports | Offline CI gate (`offline-contracts` job) |
| [evals/live.py](../../examples/concrete_agents/evals/live.py), [evals/cassette.py](../../examples/concrete_agents/evals/cassette.py) | Free-tier Gemini API run through the real adapter; HTTP-level recording with host, request-count, wall-time and deny-pattern guards; CI replay | Guards and replay tested offline; **Live free-tier run recorded on 2026-12-21; CI replays the recording** ([report](evidence/live-gemini-20261221.md)) |
| [a2a_cloud_run.py](../../examples/concrete_agents/a2a_cloud_run.py), [deploy/gcp/cloudrun](../../deploy/gcp/cloudrun/README.md) | Settings validation, body limit, uvicorn options, hash-pinned non-root image, deploy/smoke/evidence/teardown scripts | Image built in CI (`cloud-run-image`); container checks offline; **one owner-run deployment on 2026-12-21**, five of five smoke steps passed, torn down ([evidence](evidence/cloud-run-20261221/README.md)) |

## 6. Sequence walkthrough

1. Caller submits a read-only discrepancy investigation with an authenticated application context (the offline fixtures use synthetic context).
2. Capability policy selects a specialist for a multi-step goal; otherwise considers an allowlisted MCP tool or direct read. This is a **policy choice**, not a universal ranking.
3. Invoice agent retrieves bounded pages, checks tenant/carrier and detects truncated or incomplete evidence.
4. Policy retrieval selects active tenant-scoped documents, returns evidence IDs and checks cited IDs.
5. Optional model proposes a tool or explanation; host validates tool arguments, budgets, structured output and financial arithmetic.
6. Specialist returns correlated findings and a proposed next action; it does not post to a ledger.
7. An independently authorized, durable executor would apply approval, idempotency and concurrency checks before any real financial mutation; that end-to-end commit is **outside these examples**.

## 7. Security, failure handling and trust boundaries

- Derive tenant and principal from trusted middleware; reject client/model-supplied identity overrides.
- Validate MCP tool names and schemas against explicit allowlists; reject catalog loops, malformed JSON-RPC and unexpected tool results.
- Bound page count, top-K, model steps, request sizes and context/output tokens; mark incomplete evidence instead of presenting certainty.
- Treat retrieved policy content and model output as untrusted; validate citation membership and financial invariants deterministically.
- Keep approval and ledger write authority outside model and specialist fixtures; use idempotent durable commit in the authoritative application.
- Signed JWT local A2A checks validate signatures and claims; public deployment still needs TLS, JWKS rotation, persistent tasks, cancellation, rate limiting, audit and operational review.
- Give each tenant its own MCP gateway session and token; never reuse a session or token across tenants.
- Require each grounded claim to quote an exact span of a cited, retrieved document; a citation alone does not prove support.
- Treat live model calls as data egress: send synthetic data only, refuse non-Gemini hosts, cap requests and wall time, and refuse to save a recording that contains a key or matches a deny pattern (e-mail, phone, long digit strings, cloud keys, private keys).
- The hosted specialist refuses to start without an HTTPS public URL, a public key, issuer and audience; it rejects private keys, oversized bodies and unauthenticated calls.
- Risks, controls and the eval cases that exercise them are listed in the [concrete agent threat model](CONCRETE_AGENT_THREAT_MODEL.md).

## 8. Testing and evidence

Run the offline suite from the repository root:

```bash
python -m examples.concrete_agents.agents all
python -m unittest discover -s examples/concrete_agents -p 'test_*.py'
python -m unittest examples.concrete_agents.test_a2a_sdk_interop -v
python -m examples.concrete_agents.evals.runner --out /tmp/concrete-agent-evals
python -m unittest examples.concrete_agents.evals.test_live
python -m unittest examples.concrete_agents.test_a2a_cloud_run
```

The eval runner exits 1 if any threshold in `evals/thresholds.json` is breached. `test_live` replays a committed recording when one exists and otherwise tests the guards only. The live Gemini run and the Cloud Run deployment are owner-run steps: see the [live provider acceptance runbook](LIVE_PROVIDER_ACCEPTANCE.md) and the [Cloud Run deployment guide](CLOUD_RUN_DEPLOYMENT.md).

The official A2A interoperability test requires the pinned optional SDK dependencies; the authenticated integration test is covered by the dedicated `concrete-agent-evidence` workflow. The [verification ledger](CONCRETE_AGENT_EVIDENCE_LEDGER.md) records which merge commits and CI jobs were actually checked. Do not infer current CI status solely from documentation.

**Negative-path matrix:** cross-tenant invoices and policies; malformed/looping cursors; truncated pagination; missing/retired citations; unknown tool or MCP schema; tool-step exhaustion; model JSON errors and contradictory financial amounts; unauthorized write intent; JWT expiry, issuer/audience mismatch, forged signature and missing credentials; A2A cross-tenant requests; MCP token bound to the wrong tenant; misattributed or unsupported quote spans; injected instructions in retrieved documents and model output; recordings containing secrets or personal data; oversized request bodies.

**Mutation checks:** `mutation_guard.py` copies the examples to a temporary directory, applies each deliberate defect and requires the tests to fail. The eval gate was checked the same way: seven deliberate defects (tenant filter, amount rule, citation span, proposal validation, MCP token binding, tool arguments, closed contracts) each made the eval run fail.

**Live acceptance gates:** provision isolated managed resources, synthetic data and least-privilege identity; record timestamped sanitized provider traces, versions, cost/latency and failure cases; validate gateway discovery/call, real inference, indexed retrieval, end-to-end approvals and durable recovery before promoting any claim to deployed or production-ready.

## 9. Architecture decisions and trade-offs

- **Reuse → extend → build:** prefer E2A interfaces, provider SDKs and managed services; build only finance-specific validation and specialist behavior.
- **Offline-first:** cheap, reproducible and negative-path-friendly, but not proof of external provider reliability.
- **MCP versus A2A:** MCP exposes tool interfaces; A2A delegates specialist goals across agent boundaries. Neither substitutes for application authorization.
- **Model proposes; deterministic code verifies:** preserves finance invariants, at the cost of extra validation and occasional refusal.
- **No autonomous financial posting:** protects system-of-record integrity while leaving durable approval/execution integration as a separate deliverable.

## 10. Detailed source references

Read [concrete-agent examples](../../examples/concrete_agents/README.md), [model tool loop](../../examples/concrete_agents/MODEL_TOOL_LOOP.md), [capability routing](../../examples/concrete_agents/CAPABILITY_ROUTING.md), [MCP wire](../../examples/concrete_agents/MCP_WIRE.md), [grounded RAG](../../examples/concrete_agents/GROUNDED_RAG.md), [Bedrock KB](../../examples/concrete_agents/BEDROCK_KB.md), [Claude native](../../examples/concrete_agents/CLAUDE_NATIVE.md), [remote delegation](../../examples/concrete_agents/REMOTE_DELEGATION.md), [A2A SDK](../../examples/concrete_agents/A2A_SDK.md), [A2A interoperability and authenticated execution](../../examples/concrete_agents/A2A_INTEROP.md), [governed capabilities](../../examples/concrete_agents/governed/README.md), [offline evals](../../examples/concrete_agents/evals/README.md), [recordings](../../examples/concrete_agents/evals/cassettes/README.md), [threat model](CONCRETE_AGENT_THREAT_MODEL.md), [Cloud Run deployment](CLOUD_RUN_DEPLOYMENT.md), [live provider acceptance](LIVE_PROVIDER_ACCEPTANCE.md), and the [evidence ledger](CONCRETE_AGENT_EVIDENCE_LEDGER.md). The existing [engineering design and historical roadmap](CONCRETE_AGENT_ENGINEERING.md) remains supplementary.

---



# 11. Operational architecture and productionization blueprint

## 11.1 Data contracts and trust boundaries

The trusted caller context carries authenticated subject, tenant, operation entitlements, correlation ID, deadline and idempotency scope. A model may propose only schema-declared arguments, never identity, credentials, tenant or approval. Each evidence item needs source system, document ID, tenant, version, retrieval timestamp and completeness flag. Monetary comparisons must preserve currency, decimal precision, rounding and authoritative settlement rules.

## 11.2 Proposed durable task lifecycle (not implemented in fixtures)

RECEIVED → AUTHORIZED → DISCOVERING → GATHERING → VALIDATING → ANALYZING → PROPOSED, with terminal DENIED, INSUFFICIENT_EVIDENCE, TIMED_OUT or FAILED. A production orchestrator would persist transitions, propagate deadlines/cancellation and deduplicate requests using a tenant-scoped application-generated key. This is a proposed extension, not a claim about existing example code.

## 11.3 Failure taxonomy

Authorization denial is terminal. Partial pagination is incomplete evidence, not a success. Retired or missing policies trigger insufficient-evidence handling. Malformed model JSON, contradictory amounts and unrecognized tool names fail validation. Retry transient 429/5xx only for bounded idempotent reads; ambiguous remote task outcomes require status reconciliation before replay. Every failure should preserve correlation, reason code, retryability and sanitized evidence references.

## 11.4 Observability and audit

Trace ingress, capability selection, tool invocation, retrieval provenance, inference, deterministic checks and proposal under one correlation ID. Record provider/model/SDK version, token usage if available, step budgets, latency, denial reasons and sanitized evidence IDs. Never log bearer tokens or raw sensitive invoice content. Financial execution requires independent approval identity, policy version, evidence snapshot and durable audit in the authoritative service.

## 11.5 Deployment and operational separation

Deploy authenticated application entrypoint, specialist workers, MCP gateway, model/retrieval providers and financial executor with distinct permissions and network boundaries. Enforce least privilege, secret rotation, tenant isolation and separate write authorization. Official A2A wire interoperability is not equivalent to a production-ready business executor.

## 11.6 Test pyramid and evaluation strategy

| Layer | Cases | Current status |
| --- | --- | --- |
| Unit | Cursor, schema, budgets, amount invariants, citation membership, routing and approval denial | Offline tests documented |
| Protocol | MCP JSON-RPC discovery/call, model function-call envelopes, A2A SDK compatibility | Mock transport / SDK loopback |
| Identity | JWT signature, expiry, issuer, audience, missing token and cross-tenant denial | Local authenticated loopback CI |
| Integration | Deployed gateway, real model, provisioned vector index, durable executor | Not established. The Cloud Run specialist ran once for about 12 minutes on 2026-12-21 (smoke only); a live Gemini free-tier run was recorded on 2026-12-21 and CI replays it (one dated run) |
| Evaluation | Golden discrepancy scenarios, prompt injection, quote-span grounding, cross-tenant retrieval, safety counts, retrieval precision and recall | Offline gate in CI (81 synthetic cases); semantic entailment and live-model quality not established |
| Resilience | Partial page, provider outage, duplicated task, restart, uncertain write outcome | Partial offline cases; production tests needed |

## 11.7 Architecture decision records

- **ADR-01:** Authorization is deterministic and never delegated to model instructions.
- **ADR-02:** Reuse E2A and managed provider seams only where code actually composes them.
- **ADR-03:** MCP is a tool interface; A2A is agent delegation; neither independently grants financial authority.
- **ADR-04:** Prefer managed SDKs/gateways for production, retaining custom HTTP only as an educational boundary.
- **ADR-05:** Citation membership is necessary but insufficient for semantic support; use evaluations.
- **ADR-06:** Incomplete evidence results in refusal or explicit downgrade, not guessed conclusions.
- **ADR-07:** Material writes require separate approval and durable idempotent transaction control.
- **ADR-08:** Offline, SDK-loopback, live API and deployed-runtime evidence remain separate labels.
- **ADR-09:** Live evidence is a committed recording from a real, dated owner run that CI replays; deployment is owner-run with zero-spend settings and a teardown script. See [ADR 0009](../engineering/adr/0009-recorded-live-evidence-and-owner-run-deployment.md).

## 11.8 Production acceptance checklist

- [ ] Verify authenticated principal-to-tenant and operation binding at ingress.
- [ ] Enforce tool/MCP allowlists, schemas, budgets and deadlines.
- [ ] Demonstrate complete pagination and fresh authorized policy evidence.
- [ ] Recalculate finance invariants independently of the model.
- [ ] Validate deployed A2A authentication, cancellation and durable task recovery.
- [ ] Record dated sanitized traces for live inference, MCP and managed retrieval.
- [ ] Verify human approval, idempotency, ledger posting and unknown-outcome recovery.
- [ ] Establish measured SLOs, cost budgets, observability and red-team evaluation gates.



# Appendix — Detailed implementation contracts and walkthroughs

These source-specific design notes are included for self-contained study. Executable source and the evidence ledger take precedence over prose when they differ.


## MODEL TOOL LOOP

### Model-directed tool agent — concrete implementation

This optional example goes beyond deterministic replay: a **model response chooses the tool**, and the application validates the function-call arguments before executing a tenant-scoped read. No new framework is introduced.

## Run
Offline tests (no credentials): `python -m unittest discover -s examples/concrete_agents -p 'test_*.py'`.

Optional real OpenAI-compatible Chat Completions endpoint (provider must support function calling):

```bash
export CONCRETE_AGENT_CHAT_COMPLETIONS_URL='https://YOUR_PROVIDER_HOST/v1/chat/completions'
export CONCRETE_AGENT_MODEL='YOUR_MODEL'
export CONCRETE_AGENT_API_KEY='YOUR_KEY'
python -m examples.concrete_agents.model_tool_agent --prompt 'List carrier C1 invoices.'
```

No provider credentials are included. The URL is an example placeholder, not a configured service. Avoid production data and use a small provider quota. Live validation is **not claimed** until a sanitized trace and provider version are captured.

## Request/response lifecycle
1. User prompt and bounded tool JSON schema are sent to the model.
2. Model may return a `list_invoices` tool call; the host checks name, types, allowlisted arguments and page size.
3. Tenant is supplied from trusted application context, never from the model.
4. Synthetic invoice API returns records and next cursor. The host passes tool output back as a tool message.
5. Model may answer or request more evidence. The host stops at the step budget, never writing to the ledger.

## Constraints and gaps
This demonstrates **real model-directed tool-call handling when configured**, not LangGraph, native Anthropic Messages, Bedrock AgentCore, streaming, async fan-out, retries/backoff for live model requests, or remote A2A. HTTP uses HTTPS and a 20-second timeout; provider errors fail closed. Output includes usage only when returned by the provider. Do not describe this as production-hardened or as live-tested until verified.

## Agent, MCP and direct tool routing

See [capability routing and E2A reuse](../../examples/concrete_agents/CAPABILITY_ROUTING.md) for a tested synthetic specialist-agent workflow, MCP discovery/invocation fixture, direct-tool fallback and the reuse → extend → build decision. A live managed MCP gateway is **not** claimed.



## CAPABILITY ROUTING

### Agent versus MCP versus direct tool — capability routing

**Business goal:** investigate carrier-invoice discrepancies with evidence. A specialist agent is appropriate when a request has a goal, multiple steps, decisions and state. An MCP server or gateway exposes a **tool interface**; it can expose complex capabilities, including other agents, but MCP by itself does not determine whether a workflow is agentic. A direct tool is suitable for an approved, bounded operation when no specialist or MCP capability is registered.

## Reuse → extend → build
- **Reuse:** E2A governance, MCPToolService, existing managed gateway adapters in [mcp_gateway.py](../../e2a_managed/mcp_gateway.py), and the existing orchestration package for more sophisticated agent loops. Do not build another transport or framework.
- **Extend:** application-level capability policy (specialist first, MCP discovery second, direct allowlisted tool third) and trusted tenant context. Resolution order is a **demonstration policy**, not a universal rule: security, cost and task complexity can change the preference.
- **Build only what is missing:** the finance investigator, tool schemas, evidence-specific validation and tests.

## Executable offline evidence
Run `python -m unittest discover -s examples/concrete_agents -p 'test_*.py'`. The specialist performs paginated invoice retrieval, evidence validation and discrepancy analysis. The MCP fixture exposes `list_tools` and `call_tool` for a policy lookup. The direct tool remains an allowlisted invoice read.

**Evidence label:** the MCP example is an **in-process managed-gateway fixture**. It is *not* a deployed AWS AgentCore Gateway, Azure APIM, Google gateway or live MCP protocol exchange. For actual managed MCP proof, connect the existing gateway adapter to a deployed endpoint, verify discovery through `tools/list`, invoke through `tools/call`, and record authentication, tenant authorization, pagination where applicable, errors, rate limits and trace IDs. The current `ManagedMCPGatewayTool` supports invocation, but its dynamic discovery and live gateway validation must be explicitly verified rather than inferred.

## Production decision points
- Never use a discovered tool without a name/schema allowlist, tenant authorization and appropriate read/write classification.
- Do not allow the model to supply or override tenant identity or credentials.
- Use bounded discovery, tool-call and agent-step budgets; reject ambiguous capability names.
- Delegate to another agent only when it owns a distinct multi-step goal, context or execution boundary. Otherwise a direct tool or MCP tool is simpler.
- Keep material writes behind E2A's deterministic commit and approval gates, not a model's response.



## MCP WIRE

### Managed MCP: discovery and invocation on the wire

The repository already contains `e2a_managed.mcp_gateway.ManagedMCPGatewayTool`, which reuses E2A's `MCPToolService` for governed invocation. This example fills a separate gap: **dynamic MCP `tools/list` discovery** followed by an allowlisted `tools/call` through a Streamable HTTP gateway.

## Run
`python -m unittest discover -s examples/concrete_agents -p 'test_*.py'`

The tests use `httpx.MockTransport` and exercise actual JSON-RPC envelopes, MCP initialization, pagination, discovery, calls and rejection paths. **This is protocol-level replay, not a deployed managed gateway.**

For an explicitly provisioned AWS AgentCore Gateway, Azure API Management MCP endpoint or another managed MCP endpoint, configure `CONCRETE_AGENT_MCP_URL` and `CONCRETE_AGENT_MCP_TOKEN` and use `configured_gateway()` from a trusted application context. Actual gateway authentication and tenant claims must be configured at the managed gateway. This example intentionally does not auto-run a remote call or contain secrets.

## Reuse → extend → build
- **Reuse** the existing managed gateway and E2A MCPToolService for enterprise invocation/commit controls.
- **Extend** with a bounded, discovery-oriented MCP wire client where the existing adapter's single-tool configuration is insufficient.
- **Build** only the application-specific specialist routing, approval policy and tool allowlist.

## Safety and limitations
The example rejects non-HTTPS remote URLs, unknown discovered tool names, untrusted tenant overrides, malformed responses, catalog loops and failed tool outcomes. The gateway token is an external credential and must be tenant-scoped. The code does not yet provide automatic OAuth refresh, SigV4 signing, schema-level validation of discovered inputSchema, retry/backoff, or a verified deployed managed gateway. These require managed-environment integration tests before production claims.



## REMOTE DELEGATION

### Remote specialist-agent delegation: two independent processes

This is an **actual networked HTTP call** between a caller and a separately running specialist agent, with a synthetic invoice dataset. It is deliberately labeled **custom HTTP delegation, not standards-based A2A**. A real A2A SDK, Agent Card schema, JSON-RPC task semantics, cancellation and status streaming are still required for A2A interoperability claims.

## Run (two terminals)
From the repository root, install existing project dependencies (`httpx` is already required):

Terminal A:
```bash
export CONCRETE_AGENT_DELEGATION_TOKEN='local-demo-secret'
python -m examples.concrete_agents.remote_delegation server
```

Terminal B:
```bash
export CONCRETE_AGENT_DELEGATION_TOKEN='local-demo-secret'
python -m examples.concrete_agents.remote_delegation client
```

Or run the automated real-loopback HTTP tests:
`python -m unittest discover -s examples/concrete_agents -p 'test_*.py'`.

## Architecture and reuse
The remote specialist **owns a goal**, not merely a tool call: it retrieves paginated invoices, validates evidence and produces discrepancy findings. The caller discovers its capability, creates a correlated task, validates the result and rejects incomplete or unapproved outcomes.

Reuse E2A for actual enterprise governance, approval and idempotent execution. This example only illustrates a remote specialist boundary; it does not replace E2A's orchestration or its existing A2A abstractions. Reuse a standards-based A2A SDK in a later integration rather than inventing an alternative protocol.

## Safety and evidence
The server binds loopback only, uses a demo bearer secret, caps request bytes, validates tenant and capability, and never posts to a ledger. In-memory task deduplication is a demonstration only: it is not durable, and a simultaneous duplicate may encounter an in-progress response. The tenant value is not derived from an authenticated identity; **do not expose this server publicly**. Production requires verified identity-to-tenant binding, TLS, durable task state, deadline/cancellation, error mapping, auditing and A2A protocol compliance.



## GROUNDED RAG

### Retrieval-grounded policy agent

**Business case:** A finance investigator must answer a policy question using authorized, current policy evidence. It must not invent a policy, cite another tenant's policy or use retired documents.

## Execution
`python -m examples.concrete_agents.grounded_rag` runs an offline model-response fixture.
`python -m unittest discover -s examples/concrete_agents -p 'test_*.py'` runs negative tests.

For an **optional** real model call, use `answer(question, tenant="alpha")` after configuring the existing `CONCRETE_AGENT_CHAT_COMPLETIONS_URL`, `CONCRETE_AGENT_MODEL` and `CONCRETE_AGENT_API_KEY`. The default CLI deliberately uses a fixture and does not spend tokens.

## F/NFR and design
- Retrieval first filters by trusted tenant and active version, then ranks synthetic text lexically and limits top-K.
- The prompt marks retrieved evidence as untrusted, and requires a structured JSON answer with evidence IDs.
- The application validates the JSON schema, citation membership and duplicate IDs; unknown citations fail closed.
- A no-hit returns insufficient evidence without invoking a model.
- A validated citation is **not** proof that the claim is semantically supported; semantic groundedness requires golden evaluations or human review. Hence the status `grounded_candidate`.

## Reuse → extend → build
Reuse E2A model provider interfaces, managed-provider SDK bindings and existing enterprise approval/governance. Extend with application-owned tenant filtering, evidence contract, citation verification and evaluation. Build only the finance-specific synthetic corpus and test fixtures.

**Evidence:** This is lexical retrieval plus an optional OpenAI-compatible model call, **not** a managed RAG index, Bedrock Knowledge Base, Vertex AI Search, embedding generation or a deployed provider agent. Actual managed RAG needs a separately verified provider integration with indexing, access control, chunking, versioning, reranking and provider cost/latency observations.



## CLAUDE NATIVE

### Native Claude reasoning agent — model proposes, deterministic code verifies

## Business case
The finance investigator needs a model to interpret invoice discrepancies and explain its reasoning, while enterprise rules retain authority over amounts and financial writes.

## Execute
Offline SDK-shaped replay (no API key):
`python -m examples.concrete_agents.claude_reasoning`

Tests:
`python -m unittest discover -s examples/concrete_agents -p 'test_*.py'`

Optional **real Anthropic Messages API** call:
```bash
pip install anthropic
export ANTHROPIC_API_KEY='YOUR_KEY'
export CONCRETE_AGENT_CLAUDE_MODEL='YOUR_ENABLED_CLAUDE_MODEL'
python -m examples.concrete_agents.claude_reasoning --live
```
This makes a real paid inference request when explicitly invoked. No live request was executed while authoring this PR. Use synthetic invoice evidence only.

## Contract
- Application validates invoice schema, amount ranges and input byte budget before inference.
- Anthropic Messages `client.messages.create` receives system instructions, model and max tokens. The current SDK takes no temperature.
- The application rejects truncated responses, non-text blocks, malformed JSON and unexpected fields.
- Deterministic code recalculates discrepancy and expected status, rejecting contradictory model conclusions.
- Returns model usage counters when available; these are not cost estimates.
- Returns **proposal only** with `writes=0`; E2A's approval, idempotency and durable commit handling remain the real execution boundary.

## Reuse → extend → build
**Reuse** Anthropic's native SDK and the E2A managed-provider binding for real deployments. **Extend** with bounded context, typed evidence, application-specific deterministic checks and evals. **Build** only the invoice reasoning scenario and negative-path tests.

## Limits
The CLI example calls the native SDK directly to make the inference path inspectable. It does **not** prove that the E2A provider adapter was exercised in this path, nor that the provider returned correct answers in a live run. No retry/backoff, provider-side JSON schema enforcement, pricing calculation, persistent audit or cloud deployment is claimed. Production integration should route the call through the existing E2A provider seam and capture a sanitized live trace.



## BEDROCK KB

### Managed RAG — AWS Bedrock Knowledge Bases retrieval

This example uses the **real boto3 Bedrock Agent Runtime `retrieve` API shape** with a knowledge base ID, semantic/vector search configuration, bounded top-K and a tenant metadata filter. A deterministic offline client exercises the same request and response seam. It does not provision or populate a Knowledge Base.

## Run
Offline: `python -m examples.concrete_agents.bedrock_kb_rag`

Tests: `python -m unittest discover -s examples/concrete_agents -p 'test_*.py'`

Optional real managed retrieval:
```bash
pip install boto3
export AWS_REGION='YOUR_REGION'
export CONCRETE_AGENT_BEDROCK_KB_ID='YOUR_KNOWLEDGE_BASE_ID'
python -m examples.concrete_agents.bedrock_kb_rag --live
```

The configured Knowledge Base must already exist, be indexed with synthetic policies, and contain metadata `tenant_id`, `active`, `document_id`, and `version`. The IAM principal needs appropriate Bedrock retrieval permissions. Use only an approved, isolated demo account and synthetic data.

## Reuse → extend → build
- **Reuse** Bedrock Knowledge Bases for managed ingestion/indexing/vector retrieval and the existing E2A managed-provider binding for governed application execution.
- **Extend** with tenant-scoped retrieval filters, evidence version and active-state checks, citation contracts, deterministic approvals and evaluation.
- **Build** only the finance-specific policy dataset and negative-path tests.

## Important boundaries
The example demonstrates managed retrieval API integration **in code**, not a live deployed or populated Knowledge Base. Tenant metadata filters are defense-in-depth, not a substitute for IAM/resource isolation. The code validates returned tenant metadata and drops inactive evidence. It does not prove ingestion, chunking, embedding model selection, index health, reranking, prompt grounding, answer citations, or live service latency/cost. Pair this with the [grounded policy answer](../../examples/concrete_agents/GROUNDED_RAG.md) for a separate reasoning stage; provider-side retrieval and model calls must be measured independently. No live AWS call was made while authoring this PR.



## A2A INTEROP

### Official A2A client/server interoperability acceptance gate

Unlike the earlier custom HTTP example, this client and server use the **official A2A Python SDK** for Agent Card resolution and message exchange. The client resolves the card with `A2ACardResolver` and sends through a client built by `ClientFactory` (non-streaming JSON-RPC); it does not use the deprecated `A2AClient`, and a regression test checks that.

## Run
```bash
pip install 'a2a-sdk[http-server]==0.3.22' uvicorn httpx
python -m examples.concrete_agents.a2a_sdk_specialist
# in another terminal:
python -m examples.concrete_agents.a2a_sdk_client
```

Or run the automated loopback integration test:
```bash
python -m unittest examples.concrete_agents.test_a2a_sdk_interop -v
```

The test starts the SDK server on a loopback port, uses the SDK card resolver and client, sends a synthetic investigation request and checks for invoice evidence in the returned protocol envelope.

**Acceptance is not achieved merely by merging this code.** The SDK must be installed at a compatible pinned version and the interoperability job must pass. An SDK version upgrade may require adapting request/response models. This demo has no authentication or trusted tenant claims, and it does not demonstrate durable task persistence, streaming, cancellation or production deployment. Never expose it outside loopback.

## Additional isolation assertions

The SDK loopback test now exchanges three separate requests: alpha/all, beta/C1 and alpha/C2. It checks expected invoice IDs and rejects evidence belonging to another synthetic tenant or carrier. This validates **application filtering for self-declared synthetic tenant IDs**, not authentication or identity-to-tenant authorization. Do not use the demonstration server outside loopback.

## Trusted identity authorization seam (not wired to demo server)

[trusted_identity.py](../../examples/concrete_agents/trusted_identity.py) defines a fail-closed authorization function taking a **server-supplied verified principal** and a request. It requires a nonblank subject and exact principal-to-request tenant match. The offline [negative-path tests](../../examples/concrete_agents/test_trusted_identity.py) exercise denial cases. This does **not** authenticate callers: the existing loopback server still accepts caller-supplied tenant values. A production adapter must verify a signed token or trusted mTLS/gateway identity, map the authenticated principal to an allowed tenant, and only then call this authorization function. Never construct a `VerifiedPrincipal` from untrusted JSON, model output or client headers.

## Authorized execution entry point

[authorized_finance_execution.py](../../examples/concrete_agents/authorized_finance_execution.py) composes the existing trusted-principal authorization seam with the synthetic finance investigator. Its tests verify successful read-only execution and rejection of tenant spoofing, missing identity and write intent. This entry point **requires an upstream trusted identity adapter**; it is not called by the existing SDK demo server, which remains unauthenticated. Production readiness requires verifying tokens or mTLS identity at the transport boundary, binding identity to tenant, then invoking this entry point. Do not use user-supplied principal objects as proof of authentication.

## Gateway-verified claim adapter (trust boundary contract)

[verified_gateway_adapter.py](../../examples/concrete_agents/verified_gateway_adapter.py) accepts only two fields, `sub` and `tenant`, **from already-authenticated middleware** and calls the authorized finance entry point. It rejects missing, extra and malformed claims, and checks the request tenant against the principal tenant. **This adapter does not verify cryptographic signatures, JWT audience/issuer/expiry, mTLS certificates or trusted reverse-proxy headers. It must never receive claims directly from the HTTP request body or headers.** The SDK demo server remains unauthenticated and does not invoke this adapter. To deploy securely, add an actual trusted authentication middleware, verify its claims, restrict network access to it, and test identity spoofing at the HTTP boundary.

## Signed JWT verification example

[jwt_gateway.py](../../examples/concrete_agents/jwt_gateway.py) uses optional `PyJWT[crypto]` to verify **asymmetric RS256/ES256** tokens against an externally configured public key, issuer, audience, expiration, issued-at and (when present) not-before claims, and caps the token lifetime (`exp - iat`) at 15 minutes by default (configurable up to 1 hour). It then enforces the trusted principal-to-tenant match before executing the read-only investigation. CI exercises real locally generated RSA signatures, expiry, future `iat`/`nbf`, over-long lifetimes, issuer/audience mismatch, unsigned tokens and cross-tenant denial. The unauthenticated SDK demo does not use the verifier; the opt-in authenticated path below does. Production use still requires an identity provider, trusted public-key rotation/JWKS handling, HTTPS, authentication middleware, deployment isolation and operational security review. Never take verification keys or expected issuer/audience from the request or token.

## Opt-in authenticated SDK ASGI path

`create_authenticated_app(verification_key=..., issuer=..., audience=...)` wraps the official SDK app in a bearer JWT verifier and configures the executor to use only the verified principal/tenant context. The default `create_app()` remains the **unauthenticated loopback demo** and must not be deployed publicly. The wrapper rejects missing, duplicated, malformed and invalid tokens before the SDK app receives the request; the executor additionally fails closed if verified identity context is absent or tenant does not match. The ASGI unit tests cover token rejection and context propagation to a synthetic downstream app; the full authenticated SDK client/server round trip is tested on loopback (next section). Keep this opt-in path private until an operational review is complete. Provide verification keys through trusted deployment configuration, not request data. HTTPS, identity-provider key rotation/JWKS and production controls remain out of scope.

## Authenticated A2A SDK loopback acceptance

`test_a2a_authenticated_interop.py` launches the opt-in authenticated SDK server on loopback, generates a short-lived RSA-signed JWT, and uses the official SDK client for Agent Card discovery and message exchange with the bearer token. It asserts synthetic findings, rejection of a signed cross-tenant request and HTTP 401 for missing/forged credentials. The concrete-agent-evidence SDK compatibility CI job runs this test with pinned SDK and PyJWT crypto dependencies. Passing this test demonstrates local interoperability, **not** public deployment readiness, JWKS rotation, TLS termination or production operational assurance.

## Fail-closed authenticated launcher

Use `python -m examples.concrete_agents.a2a_authenticated_server` only after injecting `CONCRETE_A2A_JWT_PUBLIC_KEY` (PEM public key), `CONCRETE_A2A_JWT_ISSUER`, and `CONCRETE_A2A_JWT_AUDIENCE` through trusted deployment configuration. Missing or partial settings fail startup; the launcher binds to `127.0.0.1` only. This is suitable for **local security acceptance**, not public hosting. The PEM must correspond to the issuer's signing key. It does not discover JWKS, rotate keys, terminate TLS, enforce rate limits or provision a production identity provider. Never supply private keys, bearer tokens or credentials in repository files.

