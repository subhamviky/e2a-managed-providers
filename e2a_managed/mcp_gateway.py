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

With the extra `mcp` installed the tools talk through the official MCP client (mcp_client.py): sessions,
and the protocol revisions the package knows, 2026-07-28 included. Without it, or with an injected httpx
transport, a tool sends one plain tools/call, which only a server without sessions accepts.

Direction 2, exposing the projects' own tools: their BaseMCPServer subclasses stay as
they are; the gateway is IaC that targets the service's /mcp route (see each cloud's
terraform). Nothing in the server changes.
"""
import abc
import functools
import hashlib
import itertools
import json
import re
from typing import Any, Dict, FrozenSet, Optional

import httpx
from e2a import E2A_CONFIG, MCPToolService, PhysicalOutcome, resolve_config

from .capabilities import Capability
from .config_keys import strict_bool

_ids = itertools.count(1)

# JSON-RPC errors that say the tool never ran: parse error, invalid request, unknown method, invalid params
_NEVER_RAN = frozenset({-32700, -32600, -32601, -32602})


_EXTRA = ("install e2a-managed-providers[mcp] (mcp 2.4 or later, which cannot be installed together with "
          "langchain-mcp-adapters)")


@functools.lru_cache(maxsize=None)
def _mcp_client() -> Any:
    """The module mcp_client, or None without the extra `mcp` (an older mcp package counts as none)."""
    try:
        from . import mcp_client
    except ImportError:
        return None
    return mcp_client


def _revision(config: Dict[str, Any], kwargs: Dict[str, Any]) -> Optional[str]:
    """The configured protocol revision. E2A has the key since v1.25.0; a project may pin an earlier one."""
    key = "mcp_client_protocol_version"
    if key in E2A_CONFIG:
        return resolve_config(key, config, kwargs) or None
    return kwargs.get(key) or config.get(key) or None


def _with_hint(out: Dict[str, Any]) -> Dict[str, Any]:
    """A plain call was refused by a server that wants a session or another revision: say what is missing."""
    error = out.get("error")
    text = str(error.get("message") or "") if isinstance(error, dict) else ""
    if out["status"] == 400 and re.search(r"session|protocol.?version", text, re.IGNORECASE):
        hint = f"this server needs an MCP session or a protocol revision: {_EXTRA}, and inject no httpx transport"
        out["error"] = {**error, "message": f"{text} ({hint})"}
    return out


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
    """One MCP tool reached through a managed gateway. material=False by default (reads).

    transport: an httpx2 transport is used by the MCP client; an httpx transport cannot be, so with one the
    tool sends plain calls, as without the extra `mcp`.
    With `require_user` a call without its user's token is refused before anything is sent."""
    capabilities: FrozenSet[str] = frozenset({Capability.MCP_GATEWAY})
    gateway_url_key = "mcp_server_url"
    sends_user_token = True              # False: _auth_headers does not send kwargs['gateway_token']

    def __init__(self, config: Optional[Dict[str, Any]] = None, tool_name: Optional[str] = None,
                 material: bool = False, transport: Any = None) -> None:
        self.config = dict(config or {})
        self.tool_name, self.material, self.transport = tool_name, material, transport
        client = _mcp_client()
        self._sessions = client.Sessions() if client else None

    def _check_call(self, config: Optional[Dict[str, Any]], kwargs: Dict[str, Any]) -> None:
        """Refuse a call that must not leave the process: PermissionError or ValueError, which E2A never retries."""
        cfg = self._cfg(config)
        if strict_bool(resolve_config("require_user", cfg, kwargs)):
            if not self.sends_user_token:
                raise PermissionError(f"require_user is set, and {type(self).__name__} sends no user's token to the "
                                      "gateway: nothing was sent")
            if not str(kwargs.get("gateway_token") or "").strip():
                raise PermissionError("require_user is set, and the call has no gateway_token (the user's token): "
                                      "nothing was sent")
        revision = _revision(cfg, kwargs)
        plain = isinstance(self.transport, httpx.AsyncBaseTransport)
        if _mcp_client() is None:
            if revision or not (plain or self.transport is None):
                raise ValueError(f"mcp_client_protocol_version and httpx2 transports need the MCP client: {_EXTRA}")
        elif revision and plain:
            raise ValueError("mcp_client_protocol_version needs the MCP client, which takes an httpx2 transport, "
                             "not an httpx one")
        else:
            _mcp_client().check_revision(revision)

    def _validate_input(self, payload, config=None, **kwargs):
        self._check_call(config, kwargs)                 # first of all: also before a token is fetched
        return super()._validate_input(payload, config, **kwargs)

    def _get_endpoint(self, config=None, tenant_id=None, **kwargs):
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
        self._check_call(config, kwargs)
        auth = kwargs.pop("auth_headers", None)
        if auth is None:
            auth = self._auth_headers(endpoint, config, **kwargs)
        headers = dict(auth)
        if kwargs.get("tenant_id"):
            headers["X-Tenant-Id"] = kwargs["tenant_id"]
        client = None if isinstance(self.transport, httpx.AsyncBaseTransport) else _mcp_client()
        if client:
            revision = _revision(self._cfg(config), kwargs)
            # a session belongs to one server, tenant and identity; only a digest of the credentials is kept
            owner = [endpoint, revision, kwargs.get("tenant_id"), kwargs.get("gateway_token"), sorted(headers.items())]
            return await client.call_tool(
                endpoint, body["params"], headers=headers, idempotency_key=kwargs.get("idempotency_key"),
                timeout=timeout, transport=self.transport, revision=revision, sessions=self._sessions,
                key=hashlib.sha256(json.dumps(owner).encode()).hexdigest(), material=self.material,
                raise_when_lost=not self.material or self.honours_idempotency_key)
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", **headers}
        if kwargs.get("idempotency_key"):
            headers["Idempotency-Key"] = kwargs["idempotency_key"]
        async with httpx.AsyncClient(transport=self.transport, timeout=timeout) as http:
            resp = await http.post(endpoint, json=body, headers=headers)
        return _with_hint(_typed_result(resp, body.get("id")))


class BearerGatewayTool(ManagedMCPGatewayTool):
    """OAuth/JWT bearer (AgentCore Gateway inbound auth, Apigee, OGX ingress).
    The token comes from kwargs['gateway_token'] (per call) or config/env `auth_token`. The second is a
    technical identity: with `require_user` a call without the first is refused."""

    def _auth_headers(self, endpoint, config=None, **kwargs):
        token = kwargs.get("gateway_token") or resolve_config("auth_token", self._cfg(config), kwargs)
        return {"Authorization": f"Bearer {token}"} if token else {}
