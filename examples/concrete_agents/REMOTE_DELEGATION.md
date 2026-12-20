# Remote specialist-agent delegation: two independent processes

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
Endpoints must be origins (`https://host[:port]`, or `http://127.0.0.1:PORT` / `http://localhost:PORT` for loopback): `validate_endpoint` rejects any path, so a service behind a path-prefixed reverse proxy is not supported, because the client appends `/tasks` and `/.well-known/agent-card.json` itself.

The server binds loopback only, uses a demo bearer secret, caps request bytes, validates tenant and capability, and never posts to a ledger. In-memory task deduplication is a demonstration only: it is not durable, and a simultaneous duplicate may encounter an in-progress response. The tenant value is not derived from an authenticated identity; **do not expose this server publicly**. Production requires verified identity-to-tenant binding, TLS, durable task state, deadline/cancellation, error mapping, auditing and A2A protocol compliance.
