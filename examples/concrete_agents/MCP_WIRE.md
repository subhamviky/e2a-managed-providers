# Managed MCP: discovery and invocation on the wire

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
