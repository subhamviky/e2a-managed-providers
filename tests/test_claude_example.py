"""EMP-029: the native Claude example through the real `anthropic` client. Its own tests use a fake client,
which accepts any argument."""
import json

from e2a_managed.offline import ReplayTransport
from examples.concrete_agents.claude_reasoning import analyze

INVOICE = {"tenant": "alpha", "invoice_id": "INV-101", "invoice_amount": 110, "settlement_amount": 100}
ANSWER = {"status": "review", "invoice_id": "INV-101", "discrepancy": 10, "rationale": "Difference requires review"}


def test_the_example_runs_with_the_installed_sdk():
    import httpx2
    from anthropic import Anthropic
    rt = ReplayTransport("anthropic", lambda messages: json.dumps(ANSWER))
    client = Anthropic(api_key="offline", max_retries=0, http_client=httpx2.Client(transport=rt.httpx2()))
    result = analyze(invoice=INVOICE, client=client, model="claude-opus-5-5")
    assert result["status"] == "validated_proposal" and result["proposal"] == ANSWER and result["writes"] == 0
    assert set(rt.requests[0]["body"]) == {"model", "max_tokens", "system", "messages"}
