# Model-directed tool agent — concrete implementation

This optional example goes beyond deterministic replay: a **model response chooses the tool**, and the application validates the function-call arguments before executing a tenant-scoped read. No new framework is introduced.

## Run
Offline tests (no credentials): `python -m unittest discover -s examples/concrete_agents -p 'test_*.py'`.

Optional real OpenAI-compatible Chat Completions endpoint (provider must support function calling):

```bash
export CONCRETE_AGENT_CHAT_COMPLETIONS_URL='https://YOUR_PROVIDER_HOST/v1/chat/completions'
export CONCRETE_AGENT_MODEL='YOUR_MODEL'
export CONCRETE_AGENT_API_KEY='YOUR_KEY'
python -m examples.concrete_agents.model_tool_agent --prompt 'List carrier C1 invoices.'
```

No provider credentials are included. The URL is an example placeholder, not a configured service. Avoid production data and use a small provider quota. Live validation is **not claimed** until a sanitized trace and provider version are captured.

## Request/response lifecycle
1. User prompt and bounded tool JSON schema are sent to the model.
2. Model may return a `list_invoices` tool call; the host checks name, types, allowlisted arguments and page size.
3. Tenant is supplied from trusted application context, never from the model.
4. Synthetic invoice API returns records and next cursor. The host passes tool output back as a tool message.
5. Model may answer or request more evidence. The host stops at the step budget, never writing to the ledger.

## Constraints and gaps
This demonstrates **real model-directed tool-call handling when configured**, not LangGraph, native Anthropic Messages, Bedrock AgentCore, streaming, async fan-out, retries/backoff for live model requests, or remote A2A. HTTP uses HTTPS and a 20-second timeout; provider errors fail closed. Output includes usage only when returned by the provider. Do not describe this as production-hardened or as live-tested until verified.

## Agent, MCP and direct tool routing

See [capability routing and E2A reuse](../../examples/concrete_agents/CAPABILITY_ROUTING.md) for a tested synthetic specialist-agent workflow, MCP discovery/invocation fixture, direct-tool fallback and the reuse → extend → build decision. A live managed MCP gateway is **not** claimed.
