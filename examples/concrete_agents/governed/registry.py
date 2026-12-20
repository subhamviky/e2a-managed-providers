"""One request-scoped registry. Only capability and payload are untrusted."""
from collections.abc import Callable
from typing import Any

import httpx
from e2a import (BaseLLMAgentService, CapabilityReadTool, CapabilityRegistry,
                 CapabilitySpec, Identity, ImplementationBinding, ReadAccess, RequestContext)
from e2a.adaptive import TurnBudget
from pydantic import BaseModel

from ..tenants import is_allowed_tenant
from .contracts import InvoiceRequest, Question
from .deterministic_decision import Decision, DecisionAgent
from .llm_agent import InvoiceModel, Proposal
from .mcp_agent import Policy, PolicyGateway
from .rag_agent import Answer, GroundedAnswer, PolicyPipeline
from .tool_agent import BudgetedAPI, Carrier, Invoices


def authorized(identity: Identity, args: BaseModel) -> bool:
    return is_allowed_tenant(identity.tenant_id) and "finance_read" in identity.roles


def spec(name: str, request: type[BaseModel], response: type[BaseModel],
         handler: Callable, *, kind: str = "service", transport: str = "local") -> CapabilitySpec:
    binding = ImplementationBinding(name + ".offline", 1, (1,), kind, transport,
                                    "read", 1, handler, authorized, cost_micros=0)
    return CapabilitySpec(name, 1, "Synthetic finance read", request, response,
                          "read", authorized, (binding,))


def invoke(capability: str, payload: dict[str, Any], *, ctx: RequestContext,
           identity: Identity, grants: set[str], budget: TurnBudget,
           transport: httpx.AsyncBaseTransport | None,
           mcp_server_url: str | None = None,
           mcp_token_provider: Callable[[str], str] | None = None,
           mcp_gateway: PolicyGateway | None = None,
           simulated_factory: Callable[[], BaseLLMAgentService],
           pipeline: PolicyPipeline | None = None,
           profile: str | None = "simulated",
           bind_profile: Callable[[str], Any] | None = None) -> dict[str, Any]:
    if not isinstance(budget, TurnBudget):
        return dict(status="DENIED", correlation_id=ctx.correlation_id, writes=0)
    # A host keeps one PolicyGateway (one session per tenant) across requests
    # by passing mcp_gateway; otherwise one is built for this request.
    try:
        gateway = mcp_gateway if isinstance(mcp_gateway, PolicyGateway) else PolicyGateway(
            transport, server_url=mcp_server_url, token_provider=mcp_token_provider)
    except ValueError:
        return dict(status="DENIED", correlation_id=ctx.correlation_id, writes=0)
    pipeline = pipeline or PolicyPipeline()
    registry = CapabilityRegistry([
        spec("finance.decision", InvoiceRequest, Decision, DecisionAgent(identity).propose,
             kind="agent"),
        spec("finance.invoices.read", Carrier, Invoices, BudgetedAPI(budget).read),
        spec("finance.policy.mcp", Question, Policy, gateway.read,
             transport="mcp"),
        spec("finance.policy.search", Question, Answer, pipeline.read, kind="rag"),
        spec("finance.policy.answer", Question, GroundedAnswer, pipeline.answer, kind="rag"),
        spec("finance.review", InvoiceRequest, Proposal,
             InvoiceModel(simulated_factory, budget, profile,
                          bind_profile=bind_profile).analyze, kind="agent"),
    ])
    # Page reads and inference reserve their own leaf calls. A second outer
    # reservation would consume the default concurrency slot before they run.
    leaf_budget = None if capability in ("finance.invoices.read", "finance.review") else budget
    try:
        tool = CapabilityReadTool(registry, capability, 1, identity=identity,
                                  granted_implementations=grants, budget=leaf_budget)
    except (KeyError, ValueError, TypeError):
        return dict(status="DENIED", correlation_id=ctx.correlation_id, writes=0)
    result = ReadAccess(ctx, tools={"finance": tool}).call("finance", payload)
    return {**result, "writes": 0, "correlation_id": ctx.correlation_id}
