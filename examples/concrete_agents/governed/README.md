# Governed finance reads

Hands-on examples, not production code: they show how application code uses E2A governance, with synthetic data and no live calls.

Run `python -m unittest examples.concrete_agents.test_governed` from the repository root with the dependencies in the offline-contracts job (E2A core and adapters v1.18.0, httpx and PyJWT with crypto).

[registry.invoke](registry.py) accepts a capability and payload. The host supplies a verified identity, matching request context, explicit implementation grants (`<capability>.offline`), a turn budget, an HTTP transport (a mock in tests), the MCP server URL and a token provider called with the trusted tenant id (or a long-lived `mcp_gateway` that keeps one session per tenant), and a simulated service factory. `profile` defaults to `simulated`. E2A validates the closed schemas and dispatches through ReadAccess. Every result carries the request correlation ID and zero writes.

| Type | E2A abstraction | [Contract test](../test_governed.py) | Outside the evidence |
| --- | --- | --- | --- |
| [Deterministic](deterministic_decision.py) | BaseAgent.run | `test_decision`, `test_decision_no_discrepancy`, `test_decision_negative_delta`, `test_decision_carries_requester` | Durable approval or execution |
| [Tool](tool_agent.py) | CapabilityReadTool and TurnBudget per page | `test_pages`, `test_page_limit` | Real invoice API or backoff |
| [MCP](mcp_agent.py) | BearerGatewayTool via ReadAccess, one client session and tenant-bound token per tenant | `test_mcp`, `test_mcp_failures`, `test_mcp_url_and_token`, `test_mcp_session_per_tenant`, `test_mcp_token_bound_to_wrong_tenant`, `test_mcp_unlisted_tenant_gets_no_token` | Deployed gateway, gateway-side token validation, MCP protocol sessions |
| [Tenant-scoped retrieval with citations](rag_agent.py) | BaseRAGPipeline and BaseVectorIndex | `test_store_scope`, `test_poison`, `test_poison_other_tenant`, `test_evaluate_answer_rejects_unretrieved_citation` | Answer generation, managed search, quote-span support, screening of untrusted documents |
| [LLM](llm_agent.py) | build_profile_llm (profile selectable, `simulated` by default) and process_inference | `test_model`, `test_profile_default_uses_factory`, `test_profile_named_uses_binder`, `test_profile_env_selects_binder`, `test_model_output_not_object` | Provider inference or model quality |

The decision, MCP and retrieval capabilities each consume one tool reservation. Invoice pagination charges each API attempt. The simulated model consumes a model reservation. The retrieval capability returns a fixed pointer string and citations only; it does not generate an answer. Retrieved text is untrusted data: it is never executed or echoed, and it is not screened, so a poisoned document is still cited. The test suite also checks denial (including an unlisted tenant), tenant separation, poisoned evidence, gateway failures and exhausted budgets. `finance.invoices.read` and `finance.review` are budget-checked only at the leaf (see ADR 0008). Run `python -m examples.concrete_agents.mutation_guard` to confirm that each guarded control still fails the tests when it is removed.
