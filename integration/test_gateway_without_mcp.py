"""The MCP gateway tools in an environment without the extra `mcp`, such as one with the orchestration's
adaptive agents (EMP-045): plain calls as before, and a clear message where the extra is needed."""
import asyncio
import importlib.util
import json

import httpx
import pytest

from e2a_managed.mcp_gateway import BearerGatewayTool

CONFIG = {"mcp_server_url": "https://gw.example/mcp"}


def test_the_extra_is_not_installed_here():
    assert importlib.util.find_spec("mcp_types") is None          # part of mcp 2 only


def test_a_plain_call_works():
    sent = []

    def handler(request):
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": sent[0]["id"], "result": {"content": []}})
    tool = BearerGatewayTool(CONFIG, tool_name="read", transport=httpx.MockTransport(handler))
    assert asyncio.run(tool.execute({}, {}, tenant_id="t1"))["physical_success"]
    assert [m["method"] for m in sent] == ["tools/call"]


def test_a_configured_revision_names_the_extra():
    tool = BearerGatewayTool({**CONFIG, "mcp_client_protocol_version": "2026-07-28"}, tool_name="read")
    with pytest.raises(ValueError, match=r"e2a-managed-providers\[mcp\]"):
        asyncio.run(tool.execute({}, {}, tenant_id="t1"))
