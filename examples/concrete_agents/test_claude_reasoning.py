import json
import unittest
from types import SimpleNamespace
from examples.concrete_agents.agents import AgentError
from examples.concrete_agents.claude_reasoning import analyze

class FakeClient:
    def __init__(self, payload=None, stop_reason="end_turn"):
        self.payload = payload or {"status": "review", "invoice_id": "INV-101",
                                   "discrepancy": 10, "rationale": "Difference requires review"}
        self.stop_reason = stop_reason
        self.messages = self
        self.last = None
    def create(self, **kwargs):
        self.last = kwargs
        return SimpleNamespace(
            stop_reason=self.stop_reason,
            content=[SimpleNamespace(type="text", text=json.dumps(self.payload))],
            usage=SimpleNamespace(input_tokens=40, output_tokens=20))

class ClaudeReasoningTests(unittest.TestCase):
    def setUp(self):
        self.invoice = {"tenant": "alpha", "invoice_id": "INV-101",
                        "invoice_amount": 110, "settlement_amount": 100}

    def test_validated_inference_contract(self):
        client = FakeClient()
        result = analyze(invoice=self.invoice, client=client, model="fixture")
        self.assertEqual(result["status"], "validated_proposal")
        self.assertEqual(result["writes"], 0)
        self.assertEqual(result["usage"]["input_tokens"], 40)
        self.assertEqual(client.last["temperature"], 0)

    def test_hallucinated_discrepancy_rejected(self):
        client = FakeClient({"status": "review", "invoice_id": "INV-101",
                             "discrepancy": 1000, "rationale": "incorrect"})
        with self.assertRaises(AgentError):
            analyze(invoice=self.invoice, client=client, model="fixture")

    def test_non_finite_discrepancy_rejected(self):
        # EMP-019: json.loads accepts NaN/Infinity; the recalculation check
        # must refuse them instead of validating the proposal. The invoice
        # here is 110 against 100, so the true discrepancy is 10.
        for bad in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(discrepancy=bad):
                client = FakeClient({"status": "review", "invoice_id": "INV-101",
                                     "discrepancy": bad,
                                     "rationale": "Difference requires review"})
                with self.assertRaises(AgentError):
                    analyze(invoice=self.invoice, client=client, model="fixture")

    def test_truncated_response_rejected(self):
        with self.assertRaises(AgentError):
            analyze(invoice=self.invoice, client=FakeClient(stop_reason="max_tokens"),
                    model="fixture")

    def test_wrong_invoice_rejected(self):
        client = FakeClient({"status": "review", "invoice_id": "INV-OTHER",
                             "discrepancy": 10, "rationale": "wrong identity"})
        with self.assertRaises(AgentError):
            analyze(invoice=self.invoice, client=client, model="fixture")

    def test_bad_evidence_rejected_before_model(self):
        with self.assertRaises(AgentError):
            analyze(invoice={**self.invoice, "invoice_amount": True},
                    client=FakeClient(), model="fixture")

if __name__ == "__main__":
    unittest.main()
