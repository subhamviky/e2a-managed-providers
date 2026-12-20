"""Run the existing approval rule as a proposal-only BaseAgent."""
from typing import Literal

from e2a import BaseAgent, Identity, RequestContext

from ..agents import decision_agent, reasoning_agent
from .contracts import Contract, InvoiceRequest, invoice_for


class Decision(Contract):
    invoice_id: str
    delta: int
    # "no_discrepancy" is a first-class outcome: amount equals settlement, so
    # the reasoning fixture reports no finding and nothing needs approval.
    status: Literal["no_discrepancy", "approval_required", "eligible_for_separate_execution"]
    idempotency_key: None
    requested_by: str


class DecisionAgent(BaseAgent):
    def __init__(self, identity: Identity):
        self.identity = identity

    def _build_messages(self, state: dict, ctx: RequestContext) -> None:
        row = invoice_for(state["request"], ctx)
        facts = reasoning_agent({"items": [row], "complete": True})
        state["requested_by"] = self.identity.subject
        state["proposal"] = decision_agent(facts, requested_by=state["requested_by"])
        state.update(writes=0, correlation_id=ctx.correlation_id)

    async def propose(self, args: InvoiceRequest, ctx: RequestContext) -> dict:
        result = self.run({"request": args}, ctx=ctx)
        if result.get("errors"):
            raise PermissionError("decision unavailable")
        decisions = result["proposal"].get("decisions")
        if decisions is None:
            raise PermissionError("decision unavailable")
        if not decisions:
            return {"invoice_id": args.invoice_id, "delta": 0, "status": "no_discrepancy",
                    "idempotency_key": None, "requested_by": result["requested_by"]}
        return {**decisions[0], "requested_by": result["requested_by"]}
