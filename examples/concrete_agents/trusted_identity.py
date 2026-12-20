"""Pure application authorization boundary for a future authenticated A2A gateway.

The caller cannot assert its own tenant identity. Only a trusted gateway/server
adapter may supply the verified principal context. This module does not perform
authentication and must not be wired to unauthenticated request headers.
"""
from dataclasses import dataclass
from examples.concrete_agents.tenants import is_allowed_tenant
from examples.concrete_agents.a2a_sdk_specialist import validate_request


@dataclass(frozen=True)
class VerifiedPrincipal:
    subject: str
    tenant: str


def authorize_finance_request(raw_request: str, principal: VerifiedPrincipal) -> dict:
    """Validate payload and require exact trusted principal-to-tenant match."""
    if not isinstance(principal, VerifiedPrincipal):
        raise PermissionError("verified principal required")
    if not isinstance(principal.subject, str) or not principal.subject.strip():
        raise PermissionError("verified subject required")
    if not is_allowed_tenant(principal.tenant):
        raise PermissionError("principal tenant not allowed")
    request = validate_request(raw_request)
    if request["tenant"] != principal.tenant:
        raise PermissionError("tenant mismatch")
    return request
