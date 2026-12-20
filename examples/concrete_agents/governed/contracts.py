"""Closed capability contracts and trusted, tenant-scoped evidence."""
from pydantic import BaseModel, ConfigDict, Field
from e2a import RequestContext

from ..agents import INVOICES


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class InvoiceRequest(Contract):
    invoice_id: str = Field(min_length=1, max_length=64)


class Question(Contract):
    question: str = Field(min_length=1, max_length=500)


def invoice_for(args: InvoiceRequest, ctx: RequestContext) -> dict:
    for row in INVOICES:
        if row["tenant"] == ctx.tenant_id and row["id"] == args.invoice_id:
            return dict(row)
    raise PermissionError("invoice unavailable")
