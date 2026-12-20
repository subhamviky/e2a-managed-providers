# Concrete agents: executable offline baseline

**Optional model-directed tool calling:** [Function-call loop, CLI and tests](MODEL_TOOL_LOOP.md). Unlike the deterministic fixtures, a configured model can choose a tool; offline tests inject model responses. Live provider execution has not been verified.



**Start here (60 seconds):** Run `python -m examples.concrete_agents.agents all` from the repository root. No cloud account, API key or third-party dependency is needed for these examples. Run `python -m unittest discover -s examples/concrete_agents -p 'test_*.py'` for negative-path checks.

**Scope:** These examples are hands-on exercises that close practical gaps in using E2A (authorization, request context, budgets, retrieval scoping, gateway failures). They are not production code and are not shipped in the package.

These five **synthetic, deterministic fixtures** demonstrate the application-level contracts that a concrete agent must handle. They are **not** live LLM inference, LangGraph execution, Bedrock RAG, Claude API usage or remote A2A protocol interoperability. Provider adapters and optional managed SDK execution live elsewhere in this repository; see [managed-provider design](../../docs/design/README.md) and [capability matrix](../../docs/CAPABILITY_MATRIX.md).

| Example | What it actually executes | What it does not prove |
| --- | --- | --- |
| `tool` | Tenant-scoped paginated API fixture, cursor bounds, retry and partial-result handling | Model-selected tool calls, live HTTP |
| `rag` | Local lexical retrieval, tenant filtering, evidence IDs, no-hit response | Embeddings, managed vector index, live model answer |
| `reasoning` | Structured evidence checks, context budget, discrepancy findings | Claude or other model inference |
| `decision` | Approval boundary, separate approver, proposed outcomes, zero writes | Durable transactional execution |
| `a2a` | Local task envelope and correlation contract | Remote A2A protocol or authentication |

**Consolidated design reference:** [Concrete Agents — business case, HLD, LLD, security, testing and acceptance](../../docs/design/CONCRETE_AGENTS_DESIGN.md) · [PDF](../../docs/design/CONCRETE_AGENTS_DESIGN.pdf).

## Architecture ownership

| Responsibility | Application examples | Existing E2A / adapters | Managed provider |
| --- | --- | --- | --- |
| Business schema, evidence checks, pagination limits | Own | Reusable tool contracts | HTTP/API service |
| Bounded orchestration, governance | Consume | Own | Optional hosted runtime |
| Retrieval fixture | Own for offline mode | Retrieval interfaces | Optional managed index |
| Model inference | Fixture only | Model interfaces and provider bindings | Real inference when explicitly enabled |
| Approval and financial writes | Proposal only | Existing execution governance | Never model-authorized directly |

## Interview walkthrough

1. **Business case:** invoice/settlement mismatch must be investigated with evidence before any action.
2. **Technology choice:** reuse E2A seams; choose deterministic fixtures for reproducible tests and managed providers for separately verified integration.
3. **Failure scenario:** an API returns rate-limit response or truncated pagination. Retry safe reads, mark incomplete results and refuse downstream decisions.
4. **Tradeoff:** local replay is easy and inexpensive, but does not establish provider SDK/runtime or remote protocol experience.
5. **Next evidence gate:** live provider invocation and genuine remote A2A must be implemented and validated separately before claiming those capabilities.

## Known limits

The examples include model-directed tool calls, HTTP delegation and SDK loopback tests. The [governed examples](governed/README.md) exercise E2A with synthetic data and simulated services. See the [evidence ledger](../../docs/design/CONCRETE_AGENT_EVIDENCE_LEDGER.md) for verified boundaries and outstanding live checks.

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

## Official A2A SDK integration (locally verified)

[A2A SDK specialist](A2A_SDK.md) adds an optional SDK-based ASGI server and finance specialist executor. The official SDK client/server interoperability and opt-in signed-JWT authenticated loopback path have CI-backed tests. This does not establish public deployment, task persistence, restart recovery or complete task lifecycle behavior.

## A2A SDK client/server interoperability gate

[SDK client and loopback integration test](A2A_INTEROP.md) use the official A2A client and server libraries. The concrete-agent-evidence CI workflow has passed for the merged authenticated client/server roundtrip. The original unauthenticated example is loopback-only; the opt-in authenticated launcher requires a configured asymmetric verification key, issuer and audience. Neither is production deployment evidence.

## Verification and evidence

[Verified evidence and acceptance ledger](../../docs/design/CONCRETE_AGENT_EVIDENCE_LEDGER.md) summarizes CI-verified examples, local A2A SDK interoperability, ownership boundaries and remaining live managed-service acceptance gates.
