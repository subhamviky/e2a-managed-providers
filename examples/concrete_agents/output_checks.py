"""Pure output checks shared by the fixtures and governed examples."""
import math
import re
from typing import Any

from examples.concrete_agents.agents import AgentError


# Some models (Gemma 4 on the Gemini API, owner-run 2026-12-21) wrap a correct JSON answer in one Markdown fence.
# Only that exact shape is unwrapped: one fence around the whole output, optional "json" tag, no other text.
# The content then goes through the same JSON parsing and deterministic invariants as an unfenced answer.
_ONE_JSON_FENCE = re.compile(r"\A```(?:json)?[ \t]*\n(.*)\n```\Z", re.DOTALL)


def unwrap_json_fence(text: Any) -> Any:
    if not isinstance(text, str):
        return text
    match = _ONE_JSON_FENCE.match(text.strip())
    if match and "```" not in match.group(1):
        return match.group(1)
    return text


def validate_proposal(parsed: Any, invoice: dict[str, Any]) -> None:
    if not isinstance(parsed, dict) or set(parsed) != {
        "status", "invoice_id", "discrepancy", "rationale"}:
        raise AgentError("model output violates contract")
    expected = round(float(invoice["invoice_amount"]) - float(invoice["settlement_amount"]), 2)
    discrepancy = parsed["discrepancy"]
    # json.loads accepts NaN/Infinity, and abs(NaN - expected) > tolerance is
    # False, so a non-finite discrepancy would pass the recalculation below.
    # Refuse it (and a non-finite expected value) explicitly (EMP-019).
    if (parsed["invoice_id"] != invoice["invoice_id"]
        or parsed["status"] not in ("review", "no_issue")
        or isinstance(discrepancy, bool)
        or not isinstance(discrepancy, (int, float))
        or not math.isfinite(discrepancy)
        or not math.isfinite(expected)
        or abs(discrepancy - expected) > 0.001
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


MIN_QUOTE_CHARS = 12
_CONTENT_WORD = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset({"the", "and", "for", "with", "that", "this", "must", "are", "is",
                        "be", "to", "of", "a", "an", "in", "on", "by", "or", "before"})


def _content_words(text: str) -> set[str]:
    return {w for w in _CONTENT_WORD.findall(text.lower()) if w not in _STOPWORDS}


def validate_quote_spans(parsed: Any, retrieved: list[dict[str, Any]], *,
                         max_claims: int = 5) -> list[dict[str, str]]:
    """Every claim must quote an exact span of a document it cites.

    ``parsed`` is ``{"claims": [{"statement", "citation", "quote"}, ...]}``.
    Each citation must be a retrieved document; each quote must be an exact,
    case-sensitive substring of that document's text, at least
    ``MIN_QUOTE_CHARS`` long; and each statement may only use content words
    that appear in its own quote. This is a lexical support check, not
    entailment: it rejects unsupported words, not every misreading.
    """
    texts = {doc["id"]: doc["text"] for doc in retrieved}
    if not isinstance(parsed, dict) or set(parsed) != {"claims"}:
        raise AgentError("unexpected grounded answer schema")
    claims = parsed["claims"]
    if not isinstance(claims, list) or not 1 <= len(claims) <= max_claims:
        raise AgentError("grounded answer needs 1 to %d claims" % max_claims)
    seen = set()
    for claim in claims:
        if not isinstance(claim, dict) or set(claim) != {"statement", "citation", "quote"}:
            raise AgentError("unexpected claim schema")
        statement, citation, quote = claim["statement"], claim["citation"], claim["quote"]
        if not all(isinstance(v, str) for v in (statement, citation, quote)):
            raise AgentError("claim fields must be strings")
        if citation not in texts:
            raise AgentError("claim cites a document that was not retrieved")
        if len(quote.strip()) < MIN_QUOTE_CHARS or quote not in texts[citation]:
            raise AgentError("quote is not an exact span of the cited document")
        words = _content_words(statement)
        if not words or not words <= _content_words(quote):
            raise AgentError("statement is not supported by its quote")
        if (citation, quote) in seen:
            raise AgentError("duplicate claim")
        seen.add((citation, quote))
    return claims
