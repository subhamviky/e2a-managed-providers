"""Synthetic tenants shared by the offline examples."""

ALLOWED_TENANTS = frozenset({"alpha", "beta"})


def is_allowed_tenant(value: object) -> bool:
    return isinstance(value, str) and value in ALLOWED_TENANTS
