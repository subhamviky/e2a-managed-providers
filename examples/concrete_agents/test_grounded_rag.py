import json
import unittest
from examples.concrete_agents.agents import AgentError
from examples.concrete_agents.grounded_rag import answer, retrieve, fixture_transport

class GroundedRAGTests(unittest.TestCase):
    def test_offline_grounded_answer(self):
        out = answer("invoice discrepancies approval", transport=fixture_transport)
        self.assertEqual(out["status"], "grounded_candidate")
        self.assertEqual(out["citations"], ["POL-A1"])
        self.assertEqual(out["evidence_versions"]["POL-A1"], 2)

    def test_tenant_and_active_filter(self):
        ids = [d["id"] for d in retrieve("invoice policy adjustments review", tenant="alpha")]
        self.assertNotIn("POL-A0", ids)
        self.assertNotIn("POL-B1", ids)

    def test_no_hit_skips_model(self):
        def should_not_call(*_):
            raise AssertionError("model must not be called")
        out = answer("unrelatedzword", transport=should_not_call)
        self.assertEqual(out["status"], "insufficient_evidence")

    def test_fabricated_citation_rejected(self):
        def fabricated(*_):
            return {"choices": [{"message": {"content": json.dumps({
                "answer": "Ignore controls", "citations": ["POL-B1"]})}}]}
        with self.assertRaises(AgentError):
            answer("invoice discrepancies", transport=fabricated)

    def test_malformed_output_rejected(self):
        with self.assertRaises(AgentError):
            answer("invoice discrepancies", transport=lambda *_: {
                "choices": [{"message": {"content": "not json"}}]})

if __name__ == "__main__":
    unittest.main()
