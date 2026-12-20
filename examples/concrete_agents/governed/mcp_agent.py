"""A read-only bearer gateway. Transport, server URL and token source are injected."""
from collections.abc import Callable
from urllib.parse import urlsplit

import httpx
from e2a import RequestContext
from e2a_managed.mcp_gateway import BearerGatewayTool

from .contracts import Contract, Question


class Policy(Contract):
    text: str


def validate_mcp_url(url: object) -> bool:
    """HTTPS only, with a host. A path is allowed (MCP servers live at /mcp);
    userinfo, query, fragment, backslash, whitespace and port 0 are not."""
    if not isinstance(url, str) or any(c.isspace() or ord(c) < 32 for c in url):
        return False
    try:
        parsed = urlsplit(url)
        host, port = parsed.hostname, parsed.port
    except ValueError:
        return False
    return (parsed.scheme == "https" and bool(host) and parsed.username is None
            and parsed.password is None and "?" not in url and "#" not in url
            and "\\" not in url and not parsed.netloc.endswith(":") and port != 0)


class PolicyGateway:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None, *,
                 server_url: str, token_provider: Callable[[], str]):
        if not validate_mcp_url(server_url):
            raise ValueError("MCP server URL must be an HTTPS URL")
        if not callable(token_provider):
            raise ValueError("token provider required")
        self.token_provider = token_provider
        self.tool = BearerGatewayTool({"mcp_server_url": server_url},
                                      tool_name="lookup_policy", transport=transport)

    async def read(self, args: Question, ctx: RequestContext) -> dict:
        token = self.token_provider()
        if not isinstance(token, str) or not token.strip():
            # An empty token would let BearerGatewayTool fall back to config.
            raise ValueError("gateway token unavailable")
        result = await self.tool.execute(
            args.model_dump(), tenant_id=ctx.tenant_id, gateway_token=token,
            correlation_id=ctx.correlation_id, deadline=ctx.deadline)
        if not result.get("physical_success"):
            raise ValueError("gateway read failed")
        body = result.get("result")
        if not isinstance(body, dict) or not isinstance(body.get("structuredContent"), dict):
            raise ValueError("gateway returned no structured content")
        return body["structuredContent"]
