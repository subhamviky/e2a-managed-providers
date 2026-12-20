"""Offline executable contract and negative-path tests."""
import unittest
from examples.concrete_agents.agents import (
    AgentError, InvoiceAPI, a2a_envelope, decision_agent, demo,
    rag_agent, reasoning_agent, tool_agent,
)

class ConcreteAgentTests(unittest.TestCase):
    def test_end_to_end(self):
        data = demo()
        self.assertEqual(data["mode"], "offline_synthetic")
        self.assertEqual(data["decision"]["writes"], 0)
        self.assertEqual(data["tool"]["pages"], 3)

    def test_pagination_and_tenant_boundary(self):
        data = tool_agent(page_size=1)
        self.assertEqual(len(data["items"]), 3)
        self.assertTrue(all(i["tenant"] == "alpha" for i in data["items"]))
        self.assertEqual(len(tool_agent(tenant="beta")["items"]), 1)

    def test_retry_and_partial_page_budget(self):
        data = tool_agent(api=InvoiceAPI(fail_once=True))
        self.assertEqual(data["api_calls"], 4)  # 3 pages plus the first 429 retry
        self.assertFalse(tool_agent(max_pages=1)["complete"])

    def test_invalid_cursor_and_limit(self):
        with self.assertRaises(ValueError):
            InvoiceAPI().list_invoices(tenant="alpha", cursor="broken")
        with self.assertRaises(ValueError):
            tool_agent(page_size=0)

    def test_rag_tenant_filter_and_no_hit(self):
        data = rag_agent("approval", tenant="alpha")
        self.assertIn("POL-1", data["citations"])
        self.assertNotIn("POL-3", data["citations"])
        self.assertFalse(rag_agent("unrelatedword")["grounded"])

    def test_no_reasoning_on_partial_evidence(self):
        data = reasoning_agent(tool_agent(max_pages=1))
        self.assertEqual(data["status"], "insufficient_evidence")

    def test_separate_approver_and_no_write(self):
        reasoning = reasoning_agent(tool_agent())
        blocked = decision_agent(reasoning, approved_by="analyst")
        self.assertTrue(any(d["status"] == "approval_required" for d in blocked["decisions"]))
        allowed = decision_agent(reasoning, approved_by="reviewer")
        self.assertEqual(allowed["writes"], 0)
        self.assertTrue(any(d["status"] == "eligible_for_separate_execution" for d in allowed["decisions"]))

    def test_a2a_is_explicitly_local(self):
        self.assertEqual(a2a_envelope(task_id="t1", agent="rag", payload={})["transport"],
                         "in_process_fixture")

if __name__ == "__main__":
    unittest.main()
