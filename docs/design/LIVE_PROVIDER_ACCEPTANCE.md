# Live provider acceptance: low-cost, auditable evidence

This is a **manual runbook**, not proof that any live provider was called. Do not put secrets, real invoice records, customer identifiers or unredacted prompts in artifacts.

## Shared prerequisites

1. Choose a synthetic test tenant and test account with least-privilege IAM/API access. Set a spending cap and rate limit.
2. Record date/time, region, SDK version, model or Knowledge Base ID, commit SHA and sanitized configuration.
3. Run one success case and at least one denied/invalid-input case. Record the request correlation ID, status, latency, provider usage/cost when available, and scrubbed response.
4. Preserve only non-sensitive structured evidence and a pass/fail summary. Do not commit credentials or provider payloads containing personal data.
5. Keep this evidence separate from offline fixture and loopback SDK CI; a passing local test does not upgrade live-provider status.

## Anthropic Messages

- Target: [Claude reasoning adapter](../../examples/concrete_agents/claude_reasoning.py).
- Verify that a real SDK call returns a structured discrepancy proposal for synthetic invoices, and that the application recomputes amounts independently.
- Verify invalid model output and unknown invoice evidence fail closed. Record model version, input/output token counts, budget and latency.
- **Pass only when:** sanitized trace confirms a real model response and deterministic invariant validation; no ledger write occurs.

## AWS Bedrock Knowledge Bases

- Target: [Bedrock KB adapter](../../examples/concrete_agents/bedrock_kb_rag.py).
- Provision an isolated KB and data source with synthetic alpha/beta documents; document ingestion, chunking, embedding/index configuration and region.
- Verify tenant-filtered retrieval, active-version selection, no-hit, and unauthorized-tenant rejection against real AWS responses.
- **Pass only when:** AWS retrieve response and application filtering are evidenced, and cross-tenant chunks never enter answer context.

## Managed MCP gateway

- Target: [MCP wire example](../../examples/concrete_agents/mcp_wire.py).
- Use an actual configured MCP server with authenticated service identity. Verify initialize, tools/list pagination, allowlisted tools/call, errors, timeouts and session handling.
- Validate tenant identity is derived from trusted authentication context, not from model-supplied tool arguments.
- **Pass only when:** a real gateway request/response trace and authorization denial are documented.

## A2A deployment

- Target: [SDK server and client](../../examples/concrete_agents/A2A_INTEROP.md).
- Cloud Run (owner-run, zero-spend settings): [deploy/gcp/cloudrun](../../deploy/gcp/cloudrun/README.md) and the evidence template in [CLOUD_RUN_DEPLOYMENT.md](CLOUD_RUN_DEPLOYMENT.md).
- The opt-in authenticated SDK loopback server already verifies signed JWTs and enforces principal-to-tenant binding, with authenticated discovery and request handling exercised in CI. For deployed acceptance, provision trusted identity configuration and validate across independent deployed processes.
- Verify deadline, cancellation, replay/idempotency, persistence, audit and server restart recovery; expose no demo endpoint publicly before these controls.
- **Pass only when:** independent deployed processes exchange authenticated requests with negative authorization and recovery tests.

## Evidence record template

| Field | Record |
| --- | --- |
| Capability / environment | |
| Commit / SDK / model / region | |
| Synthetic input and expected result | |
| Provider trace ID (sanitized) | |
| Success and denied-path result | |
| Latency / usage / estimated cost | |
| Invariant and tenant checks | |
| Operator approval and timestamp | |
| Result: PASS / FAIL / NOT RUN | |

**Current status:** Local signed-JWT A2A SDK interoperability is CI-verified. All live-provider and **deployed** A2A checks above remain **NOT RUN / unverified** until actual traces are collected and reviewed. The [capability ledger](CONCRETE_AGENT_EVIDENCE_LEDGER.md) remains the authoritative summary of verified offline/loopback evidence.
