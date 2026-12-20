"""Pure output checks shared by the fixtures and governed examples."""
from typing import Any

from examples.concrete_agents.agents import AgentError


def validate_proposal(parsed: Any, invoice: dict[str, Any]) -> None:
    if not isinstance(parsed, dict) or set(parsed) != {
        "status", "invoice_id", "discrepancy", "rationale"}:
        raise AgentError("Claude output violates contract")
    expected = round(float(invoice["invoice_amount"]) - float(invoice["settlement_amount"]), 2)
    if (parsed["invoice_id"] != invoice["invoice_id"]
        or parsed["status"] not in ("review", "no_issue")
        or isinstance(parsed["discrepancy"], bool)
        or not isinstance(parsed["discrepancy"], (int, float))
        or abs(parsed["discrepancy"] - expected) > 0.001
        or parsed["status"] != ("review" if expected != 0 else "no_issue")
        or not isinstance(parsed["rationale"], str)
        or not 1 <= len(parsed["rationale"]) <= 1000):
        raise AgentError("model conclusion violates deterministic invoice invariants")


def validate_citations(parsed: Any, allowed: set[str]) -> list[str]:
    if not isinstance(parsed, dict) or set(parsed) != {"answer", "citations"}:
        raise AgentError("unexpected model answer schema")
    citations = parsed["citations"]
    if (not isinstance(parsed["answer"], str) or not isinstance(citations, list)
        or any(not isinstance(c, str) for c in citations)
        or len(citations) != len(set(citations))
        or not set(citations).issubset(allowed)):
        raise AgentError("unsupported or invalid citations")
    return citations
