"""MCP through a managed gateway.

Real deployments rarely let an agent reach MCP servers directly. A managed gateway sits
in front of them and adds identity, authorization, rate limits and audit:

    AWS     Bedrock AgentCore Gateway (OAuth/JWT inbound, IAM outbound)
    Azure   API Management MCP server support (subscription key / Entra ID)
    GCP     Apigee or Cloud Run + IAP (Google ID token)
    OGX     OGX tool runtime (MCP provider) behind the platform's ingress

E2A's MCPToolService already speaks MCP Streamable HTTP (JSON-RPC tools/call over
POST) and reuses BaseToolService's resilience, commit gate and typed outcomes. Only
two things are gateway specific: the endpoint and the auth header. Both are hooks here.

Direction 2, exposing the projects' own tools: their BaseMCPServer subclasses stay as
they are; the gateway is IaC that targets the service's /mcp route (see each cloud's
terraform). Nothing in the server changes.
"""
import abc
import itertools
import json
from typing import Any, Dict, FrozenSet, Optional

import httpx
from e2a import MCPToolService, PhysicalOutcome

from . import config_keys  # noqa: F401
from .capabilities import Capability

_ids = itertools.count(1)

# JSON-RPC errors that say the tool never ran: parse error, invalid request, unknown method, invalid params
_NEVER_RAN = frozenset({-32700, -32600, -32601, -32602})


def _message(resp: httpx.Response, request_id: Any) -> Dict[str, Any]:
    """The JSON-RPC answer in an HTTP response, sent as JSON or as an event stream (Streamable
    HTTP allows both); {} when there is none."""
    try:
        if "text/event-stream" not in resp.headers.get("content-type", "").lower():
            data = resp.json()
            return data if isinstance(data, dict) else {}
        for event in resp.text.replace("\r\n", "\n").split("\n\n"):
            text = "\n".join(line[5:].strip() for line in event.split("\n") if line.startswith("data:"))
            data = json.loads(text) if text else None
            # a stream may carry notifications before the answer
            if isinstance(data, dict) and data.get("id") == request_id and ("result" in data or "error" in data):
                return data
    except ValueError:                         # empty, HTML or cut off
        pass
    return {}


def _typed_result(resp: httpx.Response, request_id: Any) -> Dict[str, Any]:
    """E2A's typed outcome of one tools/call (core design, Section 6). Success needs a 2xx answer that
    holds a complete result. A 4xx, or an error that says the tool never ran, is NOT_COMMITTED. Everything else
    is UNKNOWN: the request was sent, so the effect may exist and must be reconciled.

    Since MCP revision 2026-07-28 a result names its type; without one it is complete. "input_required"
    asks for more input before the original request can be completed, so nothing is posted yet. Another
    type, such as a task that still runs, says nothing about the effect."""
    data = _message(resp, request_id)
    result, error = data.get("result"), data.get("error")
    if resp.is_success and error is None and isinstance(result, dict):
        kind = result.get("resultType", "complete")
        if kind != "complete":
            waiting = kind == "input_required"
            return {"status": resp.status_code, "physical_success": False, "result": result,
                    "error": "the tool needs more input before it can run (input_required)" if waiting
                             else f"the result is not complete (resultType {kind!r})",
                    "outcome": PhysicalOutcome.NOT_COMMITTED if waiting else PhysicalOutcome.UNKNOWN}
        return {"status": resp.status_code, "physical_success": not result.get("isError", False), "result": result}
    code = error.get("code") if isinstance(error, dict) else None
    definitive = resp.is_client_error or code in _NEVER_RAN
    return {"status": resp.status_code, "physical_success": False,
            "error": error if error is not None else f"HTTP {resp.status_code} without a JSON-RPC result",
            "outcome": PhysicalOutcome.NOT_COMMITTED if definitive else PhysicalOutcome.UNKNOWN}


class ManagedMCPGatewayTool(MCPToolService):
    """One MCP tool reached through a managed gateway. material=False by default (reads)."""
    capabilities: FrozenSet[str] = frozenset({Capability.MCP_GATEWAY})
    gateway_url_key = "mcp_server_url"

    def __init__(self, config: Optional[Dict[str, Any]] = None, tool_name: Optional[str] = None,
                 material: bool = False, transport: Optional[httpx.AsyncBaseTransport] = None) -> None:
        self.config = dict(config or {})
        self.tool_name, self.material, self.transport = tool_name, material, transport

    def _get_endpoint(self, config=None, tenant_id=None, **kwargs):
        from e2a import resolve_config
        return resolve_config(self.gateway_url_key, {**self.config, **(config or {})}, kwargs)

    def _build_payload(self, payload, config=None, **kwargs):
        body = super()._build_payload(payload, config, mcp_tool_name=kwargs.get("mcp_tool_name", self.tool_name),
                                      **{k: v for k, v in kwargs.items() if k != "mcp_tool_name"})
        body["id"] = next(_ids)
        return body

    @abc.abstractmethod
    def _auth_headers(self, endpoint: str, config: Optional[Dict[str, Any]] = None, **kwargs: Any) -> Dict[str, str]:
        """E2A's hook (v1.6.1): the gateway credentials (OAuth bearer, SigV4, subscription key,
        ID token). `config` is the call's config; this tool's own config is merged in by
        _cfg(). E2A calls it once per call and hands the result to _send_request."""

    def _cfg(self, config: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        return {**self.config, **(config or {})}

    async def _send_request(self, endpoint, body, token=None, timeout=None, config=None, **kwargs):
        auth = kwargs.pop("auth_headers", None)
        if auth is None:
            auth = self._auth_headers(endpoint, config, **kwargs)
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", **auth}
        if kwargs.get("tenant_id"):
            headers["X-Tenant-Id"] = kwargs["tenant_id"]
        if kwargs.get("idempotency_key"):
            headers["Idempotency-Key"] = kwargs["idempotency_key"]
        async with httpx.AsyncClient(transport=self.transport, timeout=timeout) as client:
            resp = await client.post(endpoint, json=body, headers=headers)
        return _typed_result(resp, body.get("id"))


class BearerGatewayTool(ManagedMCPGatewayTool):
    """OAuth/JWT bearer (AgentCore Gateway inbound auth, Apigee, OGX ingress).
    The token comes from kwargs['gateway_token'] (per call) or config/env `auth_token`."""

    def _auth_headers(self, endpoint, config=None, **kwargs):
        from e2a import resolve_config
        token = kwargs.get("gateway_token") or resolve_config("auth_token", self._cfg(config), kwargs)
        return {"Authorization": f"Bearer {token}"} if token else {}
