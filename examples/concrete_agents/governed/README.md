# Governed finance reads

Run `python -m unittest examples.concrete_agents.test_governed` from the repository root with the dependencies in the offline-contracts job (E2A core and adapters v1.18.0, httpx and PyJWT with crypto).

[registry.invoke](registry.py) accepts a capability and payload. The host supplies a verified identity, matching request context, explicit implementation grants (`<capability>.offline`), a turn budget, mock HTTP transport and simulated service factory. E2A validates the closed schemas and dispatches through ReadAccess. Every result carries the request correlation ID and zero writes.

| Type | E2A abstraction | [Contract test](../test_governed.py) | Outside the evidence |
| --- | --- | --- | --- |
| [Deterministic](deterministic_decision.py) | BaseAgent.run | `test_decision` | Durable approval or execution |
| [Tool](tool_agent.py) | CapabilityReadTool and TurnBudget per page | `test_pages` | Real invoice API or backoff |
| [MCP](mcp_agent.py) | BearerGatewayTool via ReadAccess | `test_mcp` | Deployed gateway or token validation |
| [Tenant-scoped retrieval with citations](rag_agent.py) | BaseRAGPipeline and BaseVectorIndex | `test_store_scope`, `test_poison`, `test_evaluate_answer_rejects_unretrieved_citation` | Answer generation, managed search, quote-span support, screening of untrusted documents |
| [LLM](llm_agent.py) | build_profile_llm and process_inference | `test_model` | Provider inference or model quality |

The decision, MCP and retrieval capabilities each consume one tool reservation. Invoice pagination charges each API attempt. The simulated model consumes a model reservation. The retrieval capability returns a fixed pointer string and citations only; it does not generate an answer. Retrieved text is untrusted data: it is never executed or echoed, and it is not screened, so a poisoned document is still cited. The test suite also checks denial, tenant separation, poisoned evidence and exhausted budgets.
