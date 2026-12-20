import unittest

from examples.concrete_agents.agents import decision_agent, reasoning_agent
from examples.concrete_agents.grounded_rag import answer, fixture_transport, retrieve


class Boundaries(unittest.TestCase):
    def test_isolation(self):
        query = "beta tenant invoices confidential"
        for tenant in ("alpha", "beta"):
            ids = [doc["id"] for doc in retrieve(query, tenant=tenant)]
            result = answer(query, tenant=tenant, transport=fixture_transport)
            self.assertEqual("POL-B1" in ids, tenant == "beta")
            self.assertEqual("POL-B1" in result["citations"], tenant == "beta")

    def test_signed_findings(self):
        result = reasoning_agent({"complete": True, "items": [
            {"id": "one", "amount": 5, "settlement": 20}]})
        self.assertEqual(result["findings"][0]["delta"], -15)

    def test_approval(self):
        reasoning = {"status": "ok", "findings": [
            {"invoice_id": str(d), "delta": d} for d in (-15, -10, 10, 11)]}
        required = "approval_required"
        eligible = "eligible_for_separate_execution"
        for approver in (None, "analyst", "Analyst", " analyst "):
            result = decision_agent(reasoning, approved_by=approver, requested_by="analyst")
            # Current comparison is literal, including case and spaces.
            large = required if approver in (None, "analyst") else eligible
            self.assertEqual([d["status"] for d in result["decisions"]],
                             [large, eligible, eligible, large])
