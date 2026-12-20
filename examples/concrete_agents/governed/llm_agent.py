"""Only the explicitly simulated E2A profile is available here."""
import json
from collections.abc import Callable
from typing import Literal

from e2a import BaseLLMAgentService, RequestContext, build_profile_llm
from e2a.adaptive import TurnBudget

from ..claude_reasoning import SYSTEM, MAX_OUTPUT_TOKENS
from ..output_checks import validate_proposal
from .contracts import Contract, InvoiceRequest, invoice_for


class Proposal(Contract):
    invoice_id: str
    status: Literal["review", "no_issue"]
    discrepancy: float
    rationale: str


class InvoiceModel:
    def __init__(self, factory: Callable[[], BaseLLMAgentService], budget: TurnBudget):
        self.factory = factory
        self.budget = budget

    async def analyze(self, args: InvoiceRequest, ctx: RequestContext) -> dict:
        row = invoice_for(args, ctx)
        invoice = dict(invoice_id=row["id"], invoice_amount=row["amount"],
                       settlement_amount=row["settlement"], tenant=ctx.tenant_id)
        messages = [{"role": "system", "content": SYSTEM},
                    {"role": "user", "content": json.dumps(invoice)}]
        with self.budget.reserve("model", depth=1, tokens=1024, cost_micros=0):
            service = build_profile_llm("simulated", simulated_factory=self.factory)
            response = await service.process_inference(
                messages, config={"max_tokens": MAX_OUTPUT_TOKENS},
                tenant_id=ctx.tenant_id, correlation_id=ctx.correlation_id,
                deadline=ctx.deadline)
        if response.get("status") != "SUCCESS" or response.get("tool_calls"):
            raise ValueError("expected completed inference")
        parsed = json.loads(response["text"])
        validate_proposal(parsed, invoice)
        return parsed
