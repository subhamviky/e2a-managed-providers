# Concrete agent engineering: design and implementation

<!-- e2a-docs-link -->
**Documentation:** [Enterprise-to-Agentic (E2A) Framework Documentation](https://subhamviky.github.io/e2a-docs/) · [Choose a provider](https://subhamviky.github.io/e2a-docs/providers/) · [Family guide (PDF)](https://github.com/subhamviky/e2a-docs/blob/main/pdf/E2A_Family_Guide.pdf)
<!-- /e2a-docs-link -->

## Purpose

**Current evidence:** [Verified capability ledger](CONCRETE_AGENT_EVIDENCE_LEDGER.md) documents CI results, links and remaining live/deployment gates. The historical implementation plan below is retained for design context, not as a list of unfinished PRs.

Demonstrate **application-level agent construction** in addition to the reusable E2A managed-provider architecture. [Executable baseline](../../examples/concrete_agents/README.md) is synthetic and offline. Do not conflate fixture execution with managed provider deployment.

## Design
```mermaid
flowchart LR
    U[CLI or showcase replay] --> T[Paginated invoice tool]
    T --> R[Typed evidence reasoning]
    P[Synthetic tenant-scoped policy corpus] --> G[Retrieval and citation]
    G --> R
    R --> D[Deterministic approval proposal]
    D --> X{Separate execution approval?}
    X -->|Not granted| B[Blocked]
    X -->|Granted| E[Existing governed executor - not invoked by fixture]
```

## Production handling matrix

| Concern | Offline baseline | Required live integration acceptance |
| --- | --- | --- |
| API parameters and pagination | Validated cursor, limit, tenant, filters, page cap, duplicate handling | Actual HTTP request, safe retry with backoff/Retry-After, deadline, 401/403/429/5xx, malformed response |
| Tool choice | Explicit scenario dispatch | Model tool schema, bounded model-selected invocation, tool-call trace |
| LLM | Typed deterministic findings, refusal on incomplete evidence | Real model ID/version, inference settings, context/output budget, validated schema, usage/cost, rate-limit handling |
| RAG | Tenant-filtered lexical corpus, citation IDs, no-hit | Document ingest/chunking, embedding/index version, top-K, ACL enforcement, stale/conflicting evidence, grounded citations |
| Deterministic | Approval separation, no writes | Durable idempotency, concurrency control, audit, human-owned approval, compensation/recovery |
| A2A | Local task envelope only | Independent remote process, real A2A protocol SDK, discovery, auth, correlation, cancellation and timeout tests |
| Evaluations | 81-case offline golden and prompt-injection gate in CI (safety counts 0, pass rate 1.0, retrieval floors); live Gemini free-tier run recorded on 2026-12-21; CI replays the recording | Recorded live-model quality over time, semantic entailment, cost/latency budget from real traces |

## Original implementation sequence (completed in PRs #52–#62)
1. **Baseline (this PR):** executable offline contracts, tests, design and navigation.
2. **Provider-specific agents:** implement one true LangChain/LangGraph tool agent and one managed RAG/Claude call only where provider credentials permit; never claim live status without trace.
3. **Remote A2A:** independently runnable agents with verified protocol; update evidence labels.
4. **Showcase:** one compact Concrete Agents page, offline trace replay and links, no new hosting stack.

## Low-cost point 10 enhancements
- Ownership matrix: [baseline index](../../examples/concrete_agents/README.md#architecture-ownership).
- Interview walkthrough: [baseline index](../../examples/concrete_agents/README.md#interview-walkthrough).
- Known limits: [baseline index](../../examples/concrete_agents/README.md#known-limits).
- One non-Gemini live invocation: **conditional**, not part of default offline CI; require explicit cost cap, sanitized timestamped trace and access to credentials.

## Evidence policy
Tag each capability as **offline fixture**, **SDK replay**, **live API**, or **deployed managed runtime**. Never elevate a capability because its provider binding exists. Keep existing provider architecture docs authoritative; link rather than duplicate.

## Agent, MCP and direct tool routing

See [capability routing and E2A reuse](../../examples/concrete_agents/CAPABILITY_ROUTING.md) for a tested synthetic specialist-agent workflow, MCP discovery/invocation fixture, direct-tool fallback and the reuse → extend → build decision. A live managed MCP gateway is **not** claimed.

## MCP protocol discovery

[Streamable HTTP tools/list and tools/call example](../../examples/concrete_agents/MCP_WIRE.md) demonstrates JSON-RPC discovery, pagination and tool invocation with mock transport. It reuses the existing E2A managed MCP adapter as the intended governed invocation seam. **No deployed managed gateway is claimed.**

## Remote specialist execution

[Two-process remote delegation and tests](../../examples/concrete_agents/REMOTE_DELEGATION.md) demonstrate a real HTTP boundary between caller and multi-step finance specialist. This is **custom remote delegation**, not standards-compliant A2A; a standards-based SDK remains a separate acceptance gate.

## Retrieval-grounded agent

[Policy RAG implementation](../../examples/concrete_agents/GROUNDED_RAG.md) adds tenant-scoped active-document retrieval, optional model response, structured answer and citation checks. Offline fixture is the default. This is **not managed vector RAG** or a deployed knowledge base.

## Native Claude reasoning

[Anthropic Messages SDK example](../../examples/concrete_agents/CLAUDE_NATIVE.md) provides optional real Claude inference, bounded evidence, typed JSON validation, deterministic financial invariant checks and offline fake-client tests. Live provider execution is **not verified**.

## AWS managed RAG retrieval

[Bedrock Knowledge Bases retrieval](../../examples/concrete_agents/BEDROCK_KB.md) adds a real boto3 API-shaped integration with bounded top-K, tenant metadata filtering, evidence verification and offline client tests. A live Knowledge Base is **not** provisioned or verified.

## Official A2A SDK integration (verified local interoperability)

[A2A SDK specialist](../../examples/concrete_agents/A2A_SDK.md) and [official SDK client/loopback test](../../examples/concrete_agents/A2A_INTEROP.md) passed the concrete-agent CI workflow after PR #62. Subsequent PRs #70–#78 added verified-principal authorization, JWT verification, authenticated ASGI execution, a CI-backed signed-JWT SDK client/server roundtrip and a fail-closed loopback launcher. This proves **local authenticated** message exchange, not durable, deployed or production-ready A2A. See the [evidence ledger](CONCRETE_AGENT_EVIDENCE_LEDGER.md) for precise status and remaining gates.

## Governed capabilities, evals and hosted evidence (PRs #92–#96)

- **Per-tenant MCP sessions (#92):** the [governed MCP capability](../../examples/concrete_agents/governed/mcp_agent.py) keeps one gateway session and one tenant-bound token per tenant. Offline contract CI.
- **Quote-span grounding (#93):** `finance.policy.answer` returns claims that each quote an exact span of a cited, retrieved document (`output_checks.validate_quote_spans`). The check is lexical, not entailment. Offline contract CI.
- **Offline eval gate and threat model (#94):** [evals](../../examples/concrete_agents/evals/README.md) run 56 golden and 25 injection cases through `governed.registry.invoke`. The [threat model](CONCRETE_AGENT_THREAT_MODEL.md) maps 13 risks to controls and cases. The CI gate fails on any breached threshold.
- **Live Gemini record/replay (#95):** the [live eval](../../examples/concrete_agents/evals/live.py) sends six synthetic `finance.review` cases through the real `gemini_api` adapter on the free tier, and a guarded [recorder](../../examples/concrete_agents/evals/cassette.py) saves the exchanges for CI replay. **Live free-tier run recorded on 2026-12-21; CI replays the recording** ([report](evidence/live-gemini-20261221.md), [run notes](LIVE_PROVIDER_ACCEPTANCE.md#recorded-run-2026-12-21)).
- **Cloud Run deployment kit (#96):** the [hosted specialist](../../examples/concrete_agents/a2a_cloud_run.py) and [deploy scripts](../../deploy/gcp/cloudrun/README.md). CI builds the hash-pinned image and checks that it fails closed. **Owner run on 2026-12-21:** deployed once, five of five smoke steps passed against the service, torn down after about 12 minutes; see the [deployment guide](CLOUD_RUN_DEPLOYMENT.md) and the [redacted evidence](evidence/cloud-run-20261221/README.md).

The decision behind the last two is [ADR 0009](../engineering/adr/0009-recorded-live-evidence-and-owner-run-deployment.md). The consolidated reference is the [concrete agents design](CONCRETE_AGENTS_DESIGN.md).
