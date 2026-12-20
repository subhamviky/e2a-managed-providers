import unittest
from examples.concrete_agents.agents import AgentError
from examples.concrete_agents.capability_routing import resolve_and_execute

class RoutingTests(unittest.TestCase):
    def test_specialist_owns_multistep_goal(self):
        out = resolve_and_execute(capability="investigate_finance")
        self.assertEqual(out["route"], "specialist_agent")
        self.assertEqual(len(out["result"]["steps"]), 3)

    def test_mcp_discovery_and_call(self):
        out = resolve_and_execute(capability="lookup_policy", args={"question": "approval"})
        self.assertEqual(out["route"], "managed_mcp_gateway_fixture")
        self.assertIn("POL-1", out["result"]["citations"])

    def test_direct_fallback(self):
        out = resolve_and_execute(capability="list_invoices", args={"carrier": "C1"})
        self.assertEqual(out["route"], "direct_tool")

    def test_unknown_rejected(self):
        with self.assertRaises(AgentError):
            resolve_and_execute(capability="write_ledger")

    def test_tenant_cannot_be_overridden(self):
        with self.assertRaises(AgentError):
            resolve_and_execute(capability="lookup_policy", args={"tenant": "beta"})

if __name__ == "__main__":
    unittest.main()
