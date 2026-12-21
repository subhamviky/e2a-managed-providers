"""Select an E2A provider profile; offline callers pass "simulated".

``profile=None`` reads ``E2A_PROVIDER_PROFILE`` exactly as
``build_profile_llm`` does. Tests inject ``bind_profile`` so no real
provider is ever resolved.
"""
import json
from collections.abc import Callable
from typing import Any, Literal

from e2a import BaseLLMAgentService, RequestContext, build_profile_llm
from e2a.adaptive import TurnBudget

from ..agents import AgentError
from ..claude_reasoning import SYSTEM, MAX_OUTPUT_TOKENS
from ..output_checks import unwrap_json_fence, validate_proposal
from .contracts import Contract, InvoiceRequest, invoice_for


class Proposal(Contract):
    invoice_id: str
    status: Literal["review", "no_issue"]
    discrepancy: float
    rationale: str


class InvoiceModel:
    def __init__(self, factory: Callable[[], BaseLLMAgentService], budget: TurnBudget,
                 profile: str | None = None, *,
                 bind_profile: Callable[[str], Any] | None = None):
        self.factory = factory
        self.budget = budget
        self.profile = profile
        self.bind_profile = bind_profile

    async def analyze(self, args: InvoiceRequest, ctx: RequestContext) -> dict:
        row = invoice_for(args, ctx)
        invoice = dict(invoice_id=row["id"], invoice_amount=row["amount"],
                       settlement_amount=row["settlement"], tenant=ctx.tenant_id)
        messages = [{"role": "system", "content": SYSTEM},
                    {"role": "user", "content": json.dumps(invoice)}]
        with self.budget.reserve("model", depth=1, tokens=1024, cost_micros=0):
            service = build_profile_llm(self.profile, simulated_factory=self.factory,
                                        bind_profile=self.bind_profile)
            response = await service.process_inference(
                messages, config={"max_tokens": MAX_OUTPUT_TOKENS},
                tenant_id=ctx.tenant_id, correlation_id=ctx.correlation_id,
                deadline=ctx.deadline)
        if response.get("status") != "SUCCESS" or response.get("tool_calls"):
            raise ValueError("expected completed inference")
        try:
            parsed = json.loads(unwrap_json_fence(response["text"]))
        except (TypeError, ValueError) as exc:
            raise AgentError("model output is not valid JSON") from exc
        if not isinstance(parsed, dict):
            raise AgentError("model output is not a JSON object")
        validate_proposal(parsed, invoice)
        return parsed
