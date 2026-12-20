"""Trusted-principal entry point for the synthetic finance A2A operation.

This function must only be called after an upstream authentication adapter has
verified the caller identity and constructed VerifiedPrincipal from trusted claims.
It does not authenticate a request and is not wired to the public SDK handler.
"""
from examples.concrete_agents.capability_routing import finance_investigator
from examples.concrete_agents.trusted_identity import VerifiedPrincipal, authorize_finance_request


def investigate_as_principal(raw_request: str, principal: VerifiedPrincipal) -> dict:
    request = authorize_finance_request(raw_request, principal)
    result = finance_investigator(tenant=request["tenant"], carrier=request["carrier"])
    return {"status": result["status"], "tenant": request["tenant"],
            "result": result, "writes": 0}
