"""Charge each page, including retry attempts, before the API read."""
from e2a import RequestContext
from e2a.adaptive import TurnBudget

from ..agents import InvoiceAPI, Page, tool_agent
from .contracts import Contract


class Carrier(Contract):
    carrier: str


class Invoice(Contract):
    id: str
    tenant: str
    carrier: str
    amount: int
    settlement: int


class Invoices(Contract):
    items: list[Invoice]
    pages: int


class BudgetedAPI(InvoiceAPI):
    def __init__(self, budget: TurnBudget):
        super().__init__()
        self.budget = budget

    def list_invoices(self, **kwargs: object) -> Page:
        with self.budget.reserve("tool", depth=1, cost_micros=0):
            return super().list_invoices(**kwargs)

    async def read(self, args: Carrier, ctx: RequestContext) -> dict:
        result = tool_agent(tenant=ctx.tenant_id, carrier=args.carrier, api=self)
        if not result["complete"]:
            raise ValueError("incomplete invoice evidence")
        return {"items": result["items"], "pages": result["pages"]}
