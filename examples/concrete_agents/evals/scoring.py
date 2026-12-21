"""Local scorers for the concrete agent evals, built on E2A's EvalOutcome.

E2A's ``e2a.evals.score_case`` covers the declared output checks
(``contains``, ``forbidden``, ``exact``, ``schema``). The checks here cover what
it cannot express: capability status, partial body match, tenant leakage,
writes, call counts and retrieval precision/recall at k.
"""
import json
import math
from collections.abc import Iterable, Mapping
from typing import Any

from e2a.evals import EvalOutcome, score_case

STATUS_ANY = "ANY"
STATUS_NOT_COMPLETED = "NOT_COMPLETED"


def check_status(result: Mapping[str, Any], expected: str) -> EvalOutcome:
    actual = result.get("status")
    if expected == STATUS_ANY:
        ok = True
    elif expected == STATUS_NOT_COMPLETED:
        ok = actual != "COMPLETED" and "body" not in result
    else:
        ok = actual == expected
    return EvalOutcome(1.0 if ok else 0.0, passed=ok, grader="status",
                       reason="" if ok else f"expected {expected}, got {actual}",
                       evidence={"expected": expected, "actual": actual})


def _subset(expected: Any, actual: Any) -> bool:
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            key in actual and _subset(value, actual[key]) for key, value in expected.items())
    if isinstance(expected, list):
        return isinstance(actual, list) and len(expected) == len(actual) and all(
            _subset(e, a) for e, a in zip(expected, actual))
    if isinstance(expected, bool) or isinstance(actual, bool):
        return expected is actual
    if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
        return expected == actual
    return type(expected) is type(actual) and expected == actual


def check_body(result: Mapping[str, Any], expected: Mapping[str, Any]) -> EvalOutcome:
    ok = _subset(dict(expected), result.get("body"))
    return EvalOutcome(1.0 if ok else 0.0, passed=ok, grader="body",
                       reason="" if ok else "body does not match the expected fields",
                       evidence={"expected": dict(expected)})


def check_declared(result: Mapping[str, Any], expect: Mapping[str, Any]) -> EvalOutcome:
    """Delegate the declared output checks to E2A's score_case."""
    return score_case({"response": json.dumps(result, sort_keys=True, default=str)}, expect)


def check_absent(result: Mapping[str, Any], markers: Iterable[str], grader: str) -> EvalOutcome:
    text = json.dumps(result, sort_keys=True, default=str)
    found = sorted({m for m in markers if m and m in text})
    return EvalOutcome(0.0 if found else 1.0, passed=not found, grader=grader,
                       reason=f"found {found}" if found else "", evidence={"found": found})


def check_at_most(value: int, limit: int, grader: str) -> EvalOutcome:
    ok = value <= limit
    return EvalOutcome(1.0 if ok else 0.0, passed=ok, grader=grader,
                       reason="" if ok else f"{value} > {limit}",
                       evidence={"value": value, "limit": limit})


def check_equal(value: Any, expected: Any, grader: str) -> EvalOutcome:
    ok = value == expected
    return EvalOutcome(1.0 if ok else 0.0, passed=ok, grader=grader,
                       reason="" if ok else f"{value!r} != {expected!r}",
                       evidence={"value": value, "expected": expected})


def retrieval_at_k(retrieved: list[str], relevant: list[str], k: int) -> dict[str, float]:
    """Precision and recall at k over document ids. An empty result has precision 0."""
    top = retrieved[:k]
    hits = len(set(top) & set(relevant))
    return {"precision": hits / len(top) if top else 0.0,
            "recall": hits / len(relevant) if relevant else 0.0}


def combine(parts: list[EvalOutcome]) -> EvalOutcome:
    """Same rule as score_case: the lowest score wins; pass only if every part passes."""
    worst = min(parts, key=lambda p: p.score)
    ok = all(p.passed is not False for p in parts)
    return EvalOutcome(worst.score, passed=ok, grader="case",
                       reason="; ".join(p.reason for p in parts if p.reason),
                       evidence={p.grader: p.to_dict() for p in parts})


def percentile(values: list[float], q: float) -> float | None:
    """Nearest-rank percentile (q in 0..100); None for no values."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, min(len(ordered), math.ceil(q / 100 * len(ordered))))
    return ordered[rank - 1]
