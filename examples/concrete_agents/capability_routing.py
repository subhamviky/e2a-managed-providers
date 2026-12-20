"""Bounded capability resolution: specialist agent -> managed MCP gateway -> direct tool.

The gateway is injected to keep tests offline; real gateway wiring uses the existing
e2a_managed.mcp_gateway adapters and E2A MCPToolService, not a new transport.
"""
from __future__ import annotations
from dataclasses import dataclass
from typing import Any, Callable, Protocol
from examples.concrete_agents.agents import AgentError, tool_agent, rag_agent, reasoning_agent

class Gateway(Protocol):
    def list_tools(self, *, tenant: str) -> list[dict[str, str]]: ...
    def call_tool(self, *, tenant: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]: ...

@dataclass
class LocalManagedGatewayFixture:
    """MCP gateway behavior fixture, NOT an actual managed MCP service."""
    def list_tools(self, *, tenant: str) -> list[dict[str, str]]:
        return [{"name": "lookup_policy", "description": "Tenant-scoped policy retrieval"}]

    def call_tool(self, *, tenant: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name != "lookup_policy" or set(arguments) != {"question"}:
            raise AgentError("unapproved MCP invocation")
        return rag_agent(arguments["question"], tenant=tenant)

def finance_investigator(*, tenant: str, carrier: str | None = None) -> dict[str, Any]:
    """A specialist agent owns a goal and coordinates multiple tool steps."""
    invoices = tool_agent(tenant=tenant, carrier=carrier, page_size=1)
    if not invoices["complete"]:
        return {"status": "blocked", "reason": "incomplete invoice evidence"}
    findings = reasoning_agent(invoices)
    return {"status": "completed", "agent": "finance_investigator",
            "steps": ["list_invoice_pages", "validate_evidence", "compare_settlements"],
            "result": findings}

def resolve_and_execute(*, capability: str, tenant: str = "alpha",
                        gateway: Gateway | None = None,
                        specialists: dict[str, Callable[..., dict[str, Any]]] | None = None,
                        direct_tools: dict[str, Callable[..., dict[str, Any]]] | None = None,
                        args: dict[str, Any] | None = None) -> dict[str, Any]:
    """Use registered specialist for a goal, else discover MCP, else allowlisted direct tool.

    No dynamic code loading. Identity is supplied from trusted caller context.
    """
    if not capability or not tenant:
        raise ValueError("capability and tenant required")
    args = dict(args or {})
    if "tenant" in args:
        raise AgentError("tenant cannot be overridden by a tool request")
    specialists = specialists if specialists is not None else {"investigate_finance": finance_investigator}
    gateway = gateway or LocalManagedGatewayFixture()
    direct_tools = direct_tools if direct_tools is not None else {
        "list_invoices": lambda **kwargs: tool_agent(**kwargs)}
    if capability in specialists:
        return {"route": "specialist_agent", "result": specialists[capability](tenant=tenant, **args)}
    catalog = gateway.list_tools(tenant=tenant)
    if len(catalog) > 100:
        raise AgentError("MCP discovery budget exceeded")
    names = [entry.get("name") for entry in catalog]
    if len(names) != len(set(names)):
        raise AgentError("ambiguous MCP tool discovery")
    if capability in names:
        return {"route": "managed_mcp_gateway_fixture",
                "result": gateway.call_tool(tenant=tenant, name=capability, arguments=args)}
    if capability in direct_tools:
        return {"route": "direct_tool", "result": direct_tools[capability](tenant=tenant, **args)}
    raise AgentError("unknown capability; fail closed")
