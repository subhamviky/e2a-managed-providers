# Standards-based A2A SDK specialist (optional integration)

## Why this is different from custom remote delegation
The [earlier custom HTTP specialist](REMOTE_DELEGATION.md) demonstrates two-process communication, but does not implement the A2A protocol. This example instead constructs a server using the **official A2A Python SDK**: `A2AStarletteApplication`, `DefaultRequestHandler`, `AgentCard`, `AgentExecutor`, `EventQueue` and `InMemoryTaskStore`. The SDK, not application code, owns the A2A HTTP/JSON-RPC wire protocol and Agent Card exposure.

## Run locally
```bash
pip install 'a2a-sdk[http-server]==0.3.22' uvicorn
python -m examples.concrete_agents.a2a_sdk_specialist
```

Server binds `127.0.0.1:8766` by default. The agent card advertises the synthetic finance investigation skill. Use an A2A-compatible client to discover the card and submit a text message containing `{"tenant":"alpha","carrier":null}`. The specialist returns a JSON text message with a read-only investigation result and `writes: 0`.

Unit tests (no SDK needed): `python -m unittest examples.concrete_agents.test_a2a_sdk_specialist`.

## Responsibility boundaries
- **SDK:** A2A protocol, Agent Card, request/response routing, task state storage.
- **Specialist agent:** owns the multi-step invoice investigation, not just one tool call.
- **E2A:** enterprise identity, policy, durable idempotency, approvals, audit and transactional controls remain integration requirements, not features of this demo.
- **Application:** validates allowed tenant and carrier and rejects unexpected input fields.

## Evidence and security
This is a concrete **SDK-based server implementation**, not proof of a successfully executed remote A2A exchange. The optional SDK integration was not installed, executed or interoperability-tested while authoring this change. The unit tests validate only request shape, not SDK compatibility. SDK versions can change signatures; pin and integration-test the chosen version before production use.

**Do not expose the server publicly.** The supplied tenant is self-declared, not derived from authenticated claims. In-memory tasks are not durable; cancellation is unsupported; the demo has no authentication, TLS, retries, deadlines, persistent audit or deployed runtime. A follow-up acceptance gate must run a real SDK client/server exchange and verify cancellation, errors, identity and task lifecycle before claiming production-grade A2A.
