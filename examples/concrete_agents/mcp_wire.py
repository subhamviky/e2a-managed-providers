"""MCP Streamable HTTP discovery/call adapter for optional managed gateways.

Existing e2a_managed.mcp_gateway.BearerGatewayTool remains the production
E2A-governed invocation path. This example demonstrates dynamic discovery.
"""
from __future__ import annotations
import json
import os
from typing import Any
import httpx
from examples.concrete_agents.agents import AgentError

class MCPWireGateway:
    def __init__(self, endpoint: str, *, token: str | None = None,
                 transport: httpx.BaseTransport | None = None,
                 timeout: float = 10, max_tools: int = 50):
        if not endpoint.startswith("https://") and not (
            transport is not None and endpoint.startswith("http://mcp.test/")
        ):
            raise ValueError("MCP endpoint must use HTTPS")
        if not 1 <= max_tools <= 200:
            raise ValueError("invalid discovery budget")
        self.endpoint = endpoint
        self.token = token
        self.transport = transport
        self.timeout = timeout
        self.max_tools = max_tools
        self.session_id: str | None = None
        self._next_id = 0
        self._catalog: dict[str, dict[str, Any]] = {}
        self._initialized = False
        self._discovery_tenant: str | None = None

    def _rpc(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._next_id += 1
        headers = {"Accept": "application/json, text/event-stream",
                   "Content-Type": "application/json",
                   "MCP-Protocol-Version": "2025-06-18"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        request = {"jsonrpc": "2.0", "id": self._next_id, "method": method,
                   "params": params or {}}
        try:
            with httpx.Client(transport=self.transport, timeout=self.timeout) as client:
                response = client.post(self.endpoint, headers=headers, json=request)
                response.raise_for_status()
                if response.headers.get("mcp-session-id"):
                    self.session_id = response.headers["mcp-session-id"]
                content_type = response.headers.get("content-type", "").lower()
                if "application/json" in content_type:
                    data = response.json()
                elif "text/event-stream" in content_type:
                    events = [line[5:].strip() for line in response.text.splitlines()
                              if line.startswith("data:")]
                    matched = [json.loads(e) for e in events if e and e != "[DONE]"]
                    data = next((e for e in matched if e.get("id") == self._next_id), None)
                    if data is None:
                        raise AgentError("MCP response ID missing")
                else:
                    raise AgentError("unsupported MCP response content type")
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404 and self.session_id:
                # The server ended the session: forget it so the next call
                # initializes a new one instead of failing forever (EMP-016).
                self.session_id = None
                self._initialized = False
            raise AgentError("MCP gateway request failed") from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise AgentError("MCP gateway request failed") from exc
        if not isinstance(data, dict) or data.get("jsonrpc") != "2.0" or data.get("id") != self._next_id:
            raise AgentError("invalid MCP response envelope")
        if "error" in data:
            raise AgentError("MCP gateway rejected request")
        result = data.get("result")
        if not isinstance(result, dict):
            raise AgentError("invalid MCP result")
        return result

    def _initialize(self) -> None:
        if self._initialized:
            return
        try:
            result = self._rpc("initialize", {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "e2a-concrete-agents", "version": "0.1"},
            })
            if not result.get("protocolVersion"):
                raise AgentError("MCP negotiation failed")
            # Stateless gateways may accept requests without a session; a stateful
            # server requires the initialized notification before tools/list.
            headers = {"Accept": "application/json, text/event-stream",
                       "Content-Type": "application/json",
                       "MCP-Protocol-Version": result["protocolVersion"]}
            if self.token:
                headers["Authorization"] = "Bearer " + self.token
            if self.session_id:
                headers["Mcp-Session-Id"] = self.session_id
            with httpx.Client(transport=self.transport, timeout=self.timeout) as client:
                try:
                    response = client.post(self.endpoint, headers=headers, json={
                        "jsonrpc": "2.0", "method": "notifications/initialized"})
                    response.raise_for_status()
                except httpx.HTTPError as exc:
                    raise AgentError("MCP initialization notification failed") from exc
        except AgentError:
            # A failed handshake must not poison the client: drop the session
            # and stay uninitialized so the next call starts over (EMP-016).
            self.session_id = None
            self._initialized = False
            raise
        self._initialized = True

    def list_tools(self, *, tenant: str) -> list[dict[str, Any]]:
        if not tenant:
            raise AgentError("trusted tenant context required")
        self._initialize()
        tools: list[dict[str, Any]] = []
        cursor = None
        seen: set[str] = set()
        for _ in range(10):
            params = {"cursor": cursor} if cursor else {}
            result = self._rpc("tools/list", params)
            batch = result.get("tools")
            if not isinstance(batch, list):
                raise AgentError("malformed MCP catalog")
            tools.extend(batch)
            if len(tools) > self.max_tools:
                raise AgentError("MCP tool catalog budget exceeded")
            cursor = result.get("nextCursor")
            if not cursor:
                break
            if cursor in seen:
                raise AgentError("MCP catalog cursor loop")
            seen.add(cursor)
        else:
            raise AgentError("MCP catalog page budget exceeded")
        names = [tool.get("name") for tool in tools]
        if any(not isinstance(name, str) or not name for name in names) or len(set(names)) != len(names):
            raise AgentError("invalid or duplicate MCP tool names")
        self._catalog = {tool["name"]: tool for tool in tools}
        self._discovery_tenant = tenant
        return tools

    def call_tool(self, *, tenant: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if not tenant or tenant != self._discovery_tenant or name not in self._catalog:
            raise AgentError("tool not discovered or unauthorized")
        if not isinstance(arguments, dict) or "tenant" in arguments:
            raise AgentError("untrusted tool arguments")
        self._initialize()   # no-op unless the session expired and was reset
        # The gateway is responsible for authoritative tenant identity/claims.
        # The caller must bind its token to the tenant; never trust a model field.
        result = self._rpc("tools/call", {"name": name, "arguments": arguments})
        if result.get("isError"):
            raise AgentError("MCP tool returned an error")
        if result.get("resultType", "complete") != "complete":
            raise AgentError("MCP tool did not complete")          # input_required, or a task that still runs
        return result

def configured_gateway() -> MCPWireGateway:
    endpoint = os.environ.get("CONCRETE_AGENT_MCP_URL")
    if not endpoint:
        raise AgentError("Set CONCRETE_AGENT_MCP_URL explicitly")
    return MCPWireGateway(endpoint, token=os.environ.get("CONCRETE_AGENT_MCP_TOKEN"))
