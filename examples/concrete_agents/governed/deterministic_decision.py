"""Run the existing approval rule as a proposal-only BaseAgent."""
from e2a import BaseAgent, Identity, RequestContext

from ..agents import decision_agent, reasoning_agent
from .contracts import Contract, InvoiceRequest, invoice_for


class Decision(Contract):
    invoice_id: str
    delta: int
    status: str
    idempotency_key: None


class DecisionAgent(BaseAgent):
    def __init__(self, identity: Identity):
        self.identity = identity

    def _build_messages(self, state: dict, ctx: RequestContext) -> None:
        row = invoice_for(state["request"], ctx)
        facts = reasoning_agent({"items": [row], "complete": True})
        state["proposal"] = decision_agent(facts, requested_by=self.identity.subject)
        state.update(writes=0, correlation_id=ctx.correlation_id)

    async def propose(self, args: InvoiceRequest, ctx: RequestContext) -> dict:
        result = self.run({"request": args}, ctx=ctx)
        if result.get("errors"):
            raise PermissionError("decision unavailable")
        return result["proposal"]["decisions"][0]
