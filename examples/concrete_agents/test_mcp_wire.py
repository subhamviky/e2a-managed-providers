import json
import unittest
import httpx
from examples.concrete_agents.agents import AgentError
from examples.concrete_agents.mcp_wire import MCPWireGateway

class MCPWireTests(unittest.TestCase):
    def gateway(self, *, bad=False, paging=False):
        seen = []
        def handler(request):
            body = json.loads(request.content)
            seen.append(body)
            if body["method"] == "notifications/initialized":
                return httpx.Response(202)
            if body["method"] == "initialize":
                result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                          "serverInfo": {"name": "fixture", "version": "1"}}
            elif body["method"] == "tools/list":
                if paging and not body["params"].get("cursor"):
                    result = {"tools": [{"name": "lookup_policy"}], "nextCursor": "page2"}
                else:
                    result = {"tools": [{"name": "read_invoice"}] if paging else
                              [{"name": "lookup_policy"}]}
            elif body["method"] == "tools/call":
                result = {"isError": bad, "content": [{"type": "text", "text": "approved"}]}
            else:
                return httpx.Response(400)
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": result})
        return MCPWireGateway("http://mcp.test/mcp", transport=httpx.MockTransport(handler)), seen

    def test_discovery_binding(self):
        gateway, seen = self.gateway()
        with self.assertRaises(AgentError):
            gateway.call_tool(tenant="alpha", name="lookup_policy", arguments={})
        gateway.list_tools(tenant="alpha")
        with self.assertRaises(AgentError):
            gateway.call_tool(tenant="beta", name="lookup_policy", arguments={})
        self.assertNotIn("tools/call", [entry["method"] for entry in seen])

    def test_initialize_discover_and_invoke(self):
        gateway, seen = self.gateway()
        self.assertEqual(gateway.list_tools(tenant="alpha")[0]["name"], "lookup_policy")
        result = gateway.call_tool(tenant="alpha", name="lookup_policy",
                                   arguments={"question": "approval"})
        self.assertEqual(result["content"][0]["text"], "approved")
        self.assertEqual([x["method"] for x in seen],
                         ["initialize", "notifications/initialized", "tools/list", "tools/call"])

    def test_paginated_catalog(self):
        gateway, _ = self.gateway(paging=True)
        self.assertEqual(len(gateway.list_tools(tenant="alpha")), 2)

    def test_discovered_tool_allowlist(self):
        gateway, _ = self.gateway()
        gateway.list_tools(tenant="alpha")
        with self.assertRaises(AgentError):
            gateway.call_tool(tenant="alpha", name="write_ledger", arguments={})

    def test_model_cannot_override_tenant(self):
        gateway, _ = self.gateway()
        gateway.list_tools(tenant="alpha")
        with self.assertRaises(AgentError):
            gateway.call_tool(tenant="alpha", name="lookup_policy",
                              arguments={"tenant": "beta"})

    def test_tool_error_fails_closed(self):
        gateway, _ = self.gateway(bad=True)
        gateway.list_tools(tenant="alpha")
        with self.assertRaises(AgentError):
            gateway.call_tool(tenant="alpha", name="lookup_policy", arguments={})

if __name__ == "__main__":
    unittest.main()
