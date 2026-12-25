# Native Claude reasoning agent — model proposes, deterministic code verifies

## Business case
The finance investigator needs a model to interpret invoice discrepancies and explain its reasoning, while enterprise rules retain authority over amounts and financial writes.

## Execute
Offline SDK-shaped replay (no API key):
`python -m examples.concrete_agents.claude_reasoning`

Tests:
`python -m unittest discover -s examples/concrete_agents -p 'test_*.py'`

Optional **real Anthropic Messages API** call:
```bash
pip install anthropic
export ANTHROPIC_API_KEY='YOUR_KEY'
export CONCRETE_AGENT_CLAUDE_MODEL='YOUR_ENABLED_CLAUDE_MODEL'
python -m examples.concrete_agents.claude_reasoning --live
```
This makes a real paid inference request when explicitly invoked. No live request was executed while authoring this PR. Use synthetic invoice evidence only.

## Contract
- Application validates invoice schema, amount ranges and input byte budget before inference.
- Anthropic Messages `client.messages.create` receives system instructions, model and max tokens. The current SDK takes no temperature.
- The application rejects truncated responses, non-text blocks, malformed JSON and unexpected fields.
- Deterministic code recalculates discrepancy and expected status, rejecting contradictory model conclusions.
- Returns model usage counters when available; these are not cost estimates.
- Returns **proposal only** with `writes=0`; E2A's approval, idempotency and durable commit handling remain the real execution boundary.

## Reuse → extend → build
**Reuse** Anthropic's native SDK and the E2A managed-provider binding for real deployments. **Extend** with bounded context, typed evidence, application-specific deterministic checks and evals. **Build** only the invoice reasoning scenario and negative-path tests.

## Limits
The CLI example calls the native SDK directly to make the inference path inspectable. It does **not** prove that the E2A provider adapter was exercised in this path, nor that the provider returned correct answers in a live run. No retry/backoff, provider-side JSON schema enforcement, pricing calculation, persistent audit or cloud deployment is claimed. Production integration should route the call through the existing E2A provider seam and capture a sanitized live trace.
