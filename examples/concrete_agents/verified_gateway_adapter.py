"""Fail-closed adapter for externally verified gateway identity claims.

Only a trusted authentication middleware may call this adapter. It validates
the structure of a gateway assertion, but does NOT verify a token or mTLS peer.
"""
from collections.abc import Mapping
from examples.concrete_agents.tenants import is_allowed_tenant
from examples.concrete_agents.authorized_finance_execution import investigate_as_principal
from examples.concrete_agents.trusted_identity import VerifiedPrincipal


def principal_from_verified_gateway_claims(claims: Mapping) -> VerifiedPrincipal:
    if not isinstance(claims, Mapping):
        raise PermissionError("verified gateway claims required")
    if set(claims) != {"sub", "tenant"}:
        raise PermissionError("unexpected verified gateway claim fields")
    subject, tenant = claims["sub"], claims["tenant"]
    if not isinstance(subject, str) or not subject.strip():
        raise PermissionError("verified subject required")
    if not is_allowed_tenant(tenant):
        raise PermissionError("verified tenant required")
    return VerifiedPrincipal(subject=subject, tenant=tenant)


def execute_with_verified_gateway_claims(raw_request: str, claims: Mapping) -> dict:
    """Entry point for middleware-supplied, already-authenticated claims only."""
    return investigate_as_principal(
        raw_request, principal_from_verified_gateway_claims(claims))
