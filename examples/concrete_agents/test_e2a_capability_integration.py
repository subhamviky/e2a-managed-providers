"""Consumer integration: existing E2A registry governs the finance routing fixture.

The original resolve_and_execute demo is intentionally a local illustration. This
test proves an application can instead declare equivalent read implementations
once and dispatch through E2A's typed, authorized capability boundary.
"""
import unittest

from pydantic import BaseModel, ConfigDict
from e2a import (CapabilityReadTool, CapabilityRegistry, CapabilitySpec,
                 Identity, ImplementationBinding, ReadAccess, RequestContext)
from examples.concrete_agents.capability_routing import resolve_and_execute


class FinanceInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    carrier: str


class FinanceOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    route: str


class E2ACapabilityIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.identity = Identity("alpha", "analyst", ["finance_read"])

        def authorized(identity, args):
            return identity.tenant_id == "alpha" and "finance_read" in identity.roles

        def adapter(capability):
            async def execute(args, ctx):
                self.calls.append(capability)
                output = resolve_and_execute(
                    capability=capability, tenant=ctx.tenant_id,
                    args={"carrier": args.carrier} if capability != "lookup_policy" else {"question": "approval"},
                )
                return {"route": output["route"]}
            return execute

        bindings = (
            ImplementationBinding("finance.specialist", 1, (1,), "agent", "local",
                                  "read", 10, adapter("investigate_finance"), authorized),
            ImplementationBinding("finance.mcp", 1, (1,), "service", "mcp",
                                  "read", 20, adapter("lookup_policy"), authorized),
            ImplementationBinding("finance.direct", 1, (1,), "service", "local",
                                  "read", 30, adapter("list_invoices"), authorized),
        )
        spec = CapabilitySpec("finance.investigate", 1, "Read invoice evidence",
                              FinanceInput, FinanceOutput, "read", authorized, bindings)
        self.registry = CapabilityRegistry([spec])

    def invoke(self, *, tenant="alpha", grants=None, payload=None, identity=None):
        tool = CapabilityReadTool(
            self.registry, "finance.investigate", 1,
            identity=identity or self.identity,
            granted_implementations=grants if grants is not None else
                {"finance.specialist", "finance.mcp", "finance.direct"},
        )
        ctx = RequestContext.begin(tenant_id=tenant, correlation_id="finance-test")
        return ReadAccess(ctx, tools={"investigate": tool}).call(
            "investigate", {"carrier": "C1"} if payload is None else payload)

    def test_preferred_specialist_uses_governed_registry(self):
        result = self.invoke()
        self.assertEqual(result["status"], "COMPLETED")
        self.assertEqual(result["implementation_id"], "finance.specialist")
        self.assertEqual(result["body"], {"route": "specialist_agent"})
        self.assertEqual(self.calls, ["investigate_finance"])

    def test_mcp_and_direct_are_explicitly_granted_alternatives(self):
        mcp = self.invoke(grants={"finance.mcp", "finance.direct"})
        self.assertEqual(mcp["body"], {"route": "managed_mcp_gateway_fixture"})
        self.assertEqual(mcp["implementation_id"], "finance.mcp")
        direct = self.invoke(grants={"finance.direct"})
        self.assertEqual(direct["body"], {"route": "direct_tool"})
        self.assertEqual(self.calls, ["lookup_policy", "list_invoices"])

    def test_untrusted_tenant_and_arguments_fail_closed(self):
        for kwargs in (
            {"tenant": "beta"},
            {"payload": {"carrier": "C1", "tenant": "beta"}},
            {"payload": {"carrier": "C1", "unexpected": "value"}},
            {"identity": Identity("alpha", "viewer", [])},
            {"grants": set()},
        ):
            with self.subTest(kwargs=kwargs):
                self.assertNotEqual(self.invoke(**kwargs)["status"], "COMPLETED")
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
