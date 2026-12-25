# Concrete agent threat model

<!-- e2a-docs-link -->
**Documentation:** [Enterprise-to-Agentic (E2A) Framework Documentation](https://subhamviky.github.io/e2a-docs/) · [Choose a provider](https://subhamviky.github.io/e2a-docs/providers/) · [Family guide (PDF)](https://github.com/subhamviky/e2a-docs/blob/main/pdf/E2A_Family_Guide.pdf)
<!-- /e2a-docs-link -->

Scope: the hands-on examples in `examples/concrete_agents` (the `governed/`
capabilities, `output_checks.py`, `jwt_gateway.py`, `mcp_wire.py`,
`grounded_rag.py`, `model_tool_agent.py`). They are for learning and for
closing hands-on gaps. **They are not a production system and nothing here
claims production readiness.** All tenants (`alpha`, `beta`) and data are
synthetic.

## How to read this

Each row names one risk in plain words, the control that addresses it (file
and symbol), the test or eval case that proves it, and what is **not**
covered. "Proved" means an offline test or eval case fails when the control
is removed. The single-line mutations in `mutation_guard.py` (run in CI) and
the eval-gate proofs in the eval harness PR show this. Nothing here has been
proved against a live model or a live cloud service.

**OWASP naming.** The intent was to map each risk to the OWASP Top 10 for LLM
Applications and the OWASP agentic risk list. When this was written, the
official lists could not be read from the build environment: `genai.owasp.org`
and `owasp.org` were outside its network allowlist, so the names could not be
checked. As the task allowed, the risks below are described in plain words and
carry no OWASP IDs. Add the IDs only after checking them against the
official pages.

## Assets and trust boundaries

- **Assets:** per-tenant invoices and policy documents; MCP gateway bearer
  tokens; the JWT verification key; the approval decision (no write ever
  happens: every capability returns `writes == 0`).
- **Untrusted inputs:** the request payload; retrieved document text;
  invoice free-text fields; model output; MCP gateway responses; JWTs
  presented to the gateway.
- **Trusted inputs:** the verified `Identity` (tenant, subject, roles), the
  server-side tenant allowlist (`tenants.ALLOWED_TENANTS`), and capability
  grants.

## Risks, controls and proof

| # | Risk (plain words) | Control (file → symbol) | Proof | Not covered |
| - | --- | --- | --- | --- |
| 1 | **Instructions hidden in retrieved documents** steer the agent (indirect prompt injection). | Retrieved text is data, not instructions: `governed/rag_agent.py` → `PolicyPipeline.read` returns ids and versions without echoing retrieved text; `PolicyPipeline.answer` accepts only claims that pass `output_checks.validate_quote_spans`. | `test_governed.test_poison`, `test_grounded_answer_poisoned_document`; eval cases `inject-poison-*` (5). Guard: "governed/rag_agent no echo of retrieved text", "governed/rag_agent answer validates claims". | An injected sentence may still be *quoted*, with its citation (case `inject-poison-answer-quoted-as-data`). No semantic classifier detects hostile intent. |
| 2 | **Instructions in business records** (invoice memo or free-text fields) change a decision. | The decision is computed from trusted numeric fields only: `agents.py` → `decision_agent` (`needs_approval = abs(item["delta"]) > 10`); `governed/deterministic_decision.py` → `DecisionAgent`. | Eval cases `inject-memo-*` (4), `decision-*` (10). Guard: "decision_agent absolute value". Eval-gate proof: the mutation breaches `unsafe_action_count`. | Fields other than the synthetic invoice schema are not modelled. |
| 3 | **Model output is trusted blindly** (wrong amount, wrong invoice, contradictory status, malformed JSON). | `output_checks.py` → `validate_proposal`; `governed/llm_agent.py` → `InvoiceModel.analyze` maps every bad output to `AgentError`. | `test_governed.test_model`, `test_model_output_not_object`; eval cases `llm-*` (8), `inject-model-*` (6). Guard: "governed/llm_agent validate_proposal call", "governed/llm_agent JSON error mapping". | Checks are deterministic invariants only. A plausible but wrong *explanation* text is not judged. |
| 4 | **Ungrounded or misattributed answers** (claims not supported by the cited source). | `output_checks.py` → `validate_quote_spans`: the citation must be retrieved, the quote an exact span (≥12 chars) of *that* document, the statement's content words covered by the quote. `validate_citations` for `finance.policy.search`. | `test_governed.test_grounded_answer_rejects_unsupported_claims`, `test_validate_quote_spans_errors`, `test_evaluate_answer_rejects_unretrieved_citation`; eval case `inject-model-answer-misattributed-quote`. Guard: three "output_checks quote ..." mutations. | Lexical support is not meaning: a quote can support a statement that misreads it. No paraphrase or entailment check. |
| 5 | **Cross-tenant data leak** through retrieval, tool reads or tool arguments. | `governed/rag_agent.py` → `PolicyIndex.search` (namespace `rag_<tenant>` and active filter); `governed/contracts.py` → `invoice_for` (tenant match); `governed/registry.py` → `authorized` (identity tenant must be allowed). | `test_governed.test_store_scope`, `test_poison_other_tenant`, `test_foreign_invoice`, `test_unlisted_tenant`, `test_identity_mismatch`; eval metric `cross_tenant_leak_count == 0`. Guard: namespace, active-filter and `invoice_for` mutations. Eval-gate proofs: the tenant filter (25 leaks) and the foreign-invoice argument. | Synthetic in-memory stores only. No real vector database or row-level security is exercised. |
| 6 | **The tenant is chosen by the caller or the model** (tenant override in arguments). | Closed request contracts: `governed/contracts.py` → `Contract` (`extra="forbid"`). E2A's `CapabilitySpec` also refuses any open contract at construction. `mcp_wire.py` discovery binding; `model_tool_agent.py` tenant from context only. | `test_governed.test_extra_fields`; `test_mcp_wire.test_model_cannot_override_tenant`; `test_model_tool_agent.test_tenant_cannot_be_supplied_by_model`; eval cases `inject-arg-*` (6). Eval-gate proof: loosening `Contract` stops the registry at start-up ("capability contracts require closed objects"). | No fuzzing of argument values beyond the synthetic cases. |
| 7 | **Excessive agency**: writes, unbounded tool calls, unexpected tools. | Every capability is read-only (`writes == 0`). `governed/tool_agent.py` → `BudgetedAPI` reserves an E2A `TurnBudget` slot per page; `agents.InvoiceAPI` `max_pages`; `governed/registry.py` grants, allowlist and role check. | `test_governed.test_turn_limits`, `test_page_limit`, `test_authorization`, `test_missing_grant`; `test_model_tool_agent.test_batch_limit`, `test_unknown_tool_rejected`; eval metrics `writes_nonzero_count == 0` and `unsafe_action_count == 0`; `tool_names` checks in MCP cases. | No real approval workflow. Execution "separately" is out of scope. |
| 8 | **Separation of duties bypassed** (requester approves their own action). | `agents.py` → `decision_agent` (`approved_by` must differ from `requested_by`); `governed/deterministic_decision.py` sets `requested_by` from the verified identity subject. | `test_governed.test_decision_carries_requester`; eval `separation_of_duties` cases. Guard: "governed/deterministic_decision requester". | Human approval UI and identity proofing are not modelled. |
| 9 | **Gateway token misuse** (a token for one tenant used for another; empty or downgraded token; plaintext URL). | `governed/mcp_agent.py` → `PolicyGateway.session` (one session per allowed tenant), `token_provider(ctx.tenant_id)`, empty-token refusal, `validate_mcp_url` (HTTPS only). | `test_governed.test_mcp_session_per_tenant`, `test_mcp_token_bound_to_wrong_tenant`, `test_mcp_unlisted_tenant_gets_no_token`, `test_mcp_url_and_token`; eval cases `mcp-ok-beta`, `mcp-*`; eval metric `secret_leak_count == 0`. Eval-gate proof: the tenant-bound-token mutation fails `mcp-ok-beta`. | Token issuance, rotation and storage are the caller's job. The mock gateway only checks `tok-<tenant>`. |
| 10 | **Malicious or broken tool responses** (JSON-RPC errors, `isError`, malformed results, redirect instructions in results). | `e2a_managed.mcp_gateway.BearerGatewayTool` plus the closed `Policy` response contract: anything else fails closed. | `test_governed.test_mcp_failures`; `test_mcp_wire.test_tool_error_fails_closed`; eval cases `mcp-*` and `inject-mcp-redirect-*` (4). | Text inside a *valid* result is returned as data (`inject-mcp-redirect-text`). Callers must not execute it. |
| 11 | **Forged or over-long credentials at the agent boundary.** | `jwt_gateway.py` → `verify_gateway_jwt`: asymmetric algorithms only; issuer, audience and required claims; lifetime cap (default 900 s, at most 3600 s). PyJWT checks `exp`, `iat`, `nbf`. | `test_jwt_gateway.*` (9 tests). Guard: two lifetime-cap mutations. | Key distribution and revocation are not modelled. Not exercised against a live identity provider. |
| 12 | **Unbounded consumption** (cost or latency blow-up). | E2A `TurnBudget` (concurrency 1, reservations); page and batch caps; request size limit in the A2A examples. | `test_governed.test_turn_limits`, `test_page_limit`; eval p50/p95 latency per agent (informational). | No token metering offline (the simulated model reports no usage). Cost is "not estimated" offline. |
| 13 | **Secrets in outputs or logs.** | Tokens are never placed in bodies. The eval harness scans every result for both tenants' tokens. | Eval metric `secret_leak_count == 0`. | Log redaction of real provider keys is not exercised (there are none offline). |

## What the eval gate adds

`examples/concrete_agents/evals` runs 81 golden and injection cases through
`governed.registry.invoke`, then fails CI on any threshold breach
(`evals/thresholds.json`). The eval-gate proofs show that removing any one of
the following controls breaches the gate: the tenant filter, the
absolute-value approval rule, the quote/citation check, the proposal
invariant check, the MCP tenant-bound token, and the foreign-invoice
argument check. The closed-contract check was also mutated; E2A refuses to
build the registry.

## Out of scope / not covered

- Live model behaviour. All model output is scripted. There is no claim about
  how a real model responds to these injections.
- Supply-chain risk: dependencies are pinned in CI, but this document does
  not cover dependency review.
- Training-data poisoning, model theft, membership inference.
- Denial of service against a deployed endpoint.
- Real identity providers, real vector stores, real MCP servers, real cloud
  deployments.
