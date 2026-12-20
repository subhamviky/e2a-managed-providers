# Concrete Agents — Business, Architecture, Implementation and Verification

**Authoritative repository:** `e2a-managed-providers` · **Source:** `examples/concrete_agents/` · **Updated:** 2026-12-20

> **Evidence boundary:** These are independent portfolio implementations: deterministic fixtures, mocked provider/HTTP integration, local HTTP delegation, and CI-verified official A2A SDK interoperability including signed JWT. Live managed MCP, live Claude inference, deployed Bedrock Knowledge Bases, public A2A hosting and production financial execution are **not** established by this work. See the [evidence ledger](CONCRETE_AGENT_EVIDENCE_LEDGER.md).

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
| [jwt_gateway.py](../../examples/concrete_agents/jwt_gateway.py), [a2a_authenticated_server.py](../../examples/concrete_agents/a2a_authenticated_server.py) | Signature/issuer/audience/expiry validation, trusted identity context, fail-closed launcher | Signed-JWT loopback acceptance; not production identity lifecycle |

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

## 8. Testing and evidence

Run the offline suite from the repository root:

```bash
python -m examples.concrete_agents.agents all
python -m unittest discover -s examples/concrete_agents -p 'test_*.py'
python -m unittest examples.concrete_agents.test_a2a_sdk_interop -v
```

The official A2A interoperability test requires the pinned optional SDK dependencies; the authenticated integration test is covered by the dedicated `concrete-agent-evidence` workflow. The [verification ledger](CONCRETE_AGENT_EVIDENCE_LEDGER.md) records which merge commits and CI jobs were actually checked. Do not infer current CI status solely from documentation.

**Negative-path matrix:** cross-tenant invoices and policies; malformed/looping cursors; truncated pagination; missing/retired citations; unknown tool or MCP schema; tool-step exhaustion; model JSON errors and contradictory financial amounts; unauthorized write intent; JWT expiry, issuer/audience mismatch, forged signature and missing credentials; A2A cross-tenant requests.

**Live acceptance gates:** provision isolated managed resources, synthetic data and least-privilege identity; record timestamped sanitized provider traces, versions, cost/latency and failure cases; validate gateway discovery/call, real inference, indexed retrieval, end-to-end approvals and durable recovery before promoting any claim to deployed or production-ready.

## 9. Architecture decisions and trade-offs

- **Reuse → extend → build:** prefer E2A interfaces, provider SDKs and managed services; build only finance-specific validation and specialist behavior.
- **Offline-first:** cheap, reproducible and negative-path-friendly, but not proof of external provider reliability.
- **MCP versus A2A:** MCP exposes tool interfaces; A2A delegates specialist goals across agent boundaries. Neither substitutes for application authorization.
- **Model proposes; deterministic code verifies:** preserves finance invariants, at the cost of extra validation and occasional refusal.
- **No autonomous financial posting:** protects system-of-record integrity while leaving durable approval/execution integration as a separate deliverable.

## 10. Detailed source references

Read [concrete-agent examples](../../examples/concrete_agents/README.md), [model tool loop](../../examples/concrete_agents/MODEL_TOOL_LOOP.md), [capability routing](../../examples/concrete_agents/CAPABILITY_ROUTING.md), [MCP wire](../../examples/concrete_agents/MCP_WIRE.md), [grounded RAG](../../examples/concrete_agents/GROUNDED_RAG.md), [Bedrock KB](../../examples/concrete_agents/BEDROCK_KB.md), [Claude native](../../examples/concrete_agents/CLAUDE_NATIVE.md), [remote delegation](../../examples/concrete_agents/REMOTE_DELEGATION.md), [A2A SDK](../../examples/concrete_agents/A2A_SDK.md), [A2A interoperability and authenticated execution](../../examples/concrete_agents/A2A_INTEROP.md), and the [evidence ledger](CONCRETE_AGENT_EVIDENCE_LEDGER.md). The existing [engineering design and historical roadmap](CONCRETE_AGENT_ENGINEERING.md) remains supplementary.

---
