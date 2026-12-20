"""A read-only bearer gateway with a mandatory offline transport."""
import httpx
from e2a import RequestContext
from e2a_managed.mcp_gateway import BearerGatewayTool

from .contracts import Contract, Question


class Policy(Contract):
    text: str


class PolicyGateway:
    def __init__(self, transport: httpx.MockTransport):
        if not isinstance(transport, httpx.MockTransport):
            raise ValueError("offline transport required")
        self.tool = BearerGatewayTool({"mcp_server_url": "https://mcp.test/mcp"},
                                      tool_name="lookup_policy", transport=transport)

    async def read(self, args: Question, ctx: RequestContext) -> dict:
        result = await self.tool.execute(
            args.model_dump(), tenant_id=ctx.tenant_id, gateway_token="synthetic",
            correlation_id=ctx.correlation_id, deadline=ctx.deadline)
        if not result.get("physical_success"):
            raise ValueError("gateway read failed")
        return result["result"]["structuredContent"]
