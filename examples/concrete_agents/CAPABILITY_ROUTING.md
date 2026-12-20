# Agent versus MCP versus direct tool — capability routing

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
