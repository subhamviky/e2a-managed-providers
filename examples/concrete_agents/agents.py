"""Executable, dependency-free synthetic finance agents.

Offline evidence, not a claim of Bedrock/Claude/LangGraph deployment.
Managed-provider adapters remain in this repository's existing provider modules.
"""
from __future__ import annotations
import argparse
import json
import time
import re
from dataclasses import dataclass
from typing import Any

INVOICES = [
    {"id": "INV-101", "tenant": "alpha", "carrier": "C1", "amount": 115, "settlement": 100},
    {"id": "INV-102", "tenant": "alpha", "carrier": "C1", "amount": 100, "settlement": 100},
    {"id": "INV-103", "tenant": "alpha", "carrier": "C2", "amount": 125, "settlement": 100},
    {"id": "INV-999", "tenant": "beta", "carrier": "C1", "amount": 900, "settlement": 100},
]
POLICIES = [
    {"id": "POL-1", "tenant": "alpha", "version": 2, "text": "Discrepancies above 10 require second-person approval."},
    {"id": "POL-2", "tenant": "alpha", "version": 2, "text": "Carrier invoice amounts must be reconciled with settlement amounts."},
    {"id": "POL-3", "tenant": "beta", "version": 1, "text": "Beta-specific confidential payment policy."},
]

class AgentError(Exception):
    pass

@dataclass
class Page:
    items: list[dict[str, Any]]
    next_cursor: str | None

class InvoiceAPI:
    """Typed API-tool stand-in; cursor is an offset, tenant comes from trusted context."""
    def __init__(self, *, fail_once: bool = False):
        self.fail_once = fail_once
        self.calls = 0

    def list_invoices(self, *, tenant: str, carrier: str | None = None,
                      cursor: str | None = None, limit: int = 2) -> Page:
        self.calls += 1
        if self.fail_once:
            self.fail_once = False
            raise AgentError("HTTP 429: retry after 0 seconds (synthetic)")
        if not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        try:
            offset = int(cursor) if cursor is not None else 0
        except ValueError as exc:
            raise ValueError("invalid cursor") from exc
        if offset < 0:
            raise ValueError("invalid cursor")
        rows = [x for x in INVOICES if x["tenant"] == tenant and
                (carrier is None or x["carrier"] == carrier)]
        selected = rows[offset:offset + limit]
        next_cursor = str(offset + limit) if offset + limit < len(rows) else None
        return Page(selected, next_cursor)

def tool_agent(*, tenant: str = "alpha", carrier: str | None = None,
               page_size: int = 1, max_pages: int = 5, retries: int = 2,
               api: InvoiceAPI | None = None) -> dict[str, Any]:
    """Bounded tool execution with deduplication, retry, and tenant isolation."""
    if max_pages < 1 or retries < 0:
        raise ValueError("invalid execution budget")
    api = api or InvoiceAPI()
    cursor = None
    seen_cursors: set[str] = set()
    found: dict[str, dict[str, Any]] = {}
    pages = 0
    while pages < max_pages:
        for attempt in range(retries + 1):
            try:
                page = api.list_invoices(tenant=tenant, carrier=carrier,
                                         cursor=cursor, limit=page_size)
                break
            except AgentError:
                if attempt == retries:
                    raise
                time.sleep(0)  # offline deterministic fixture; no real backoff
        pages += 1
        for item in page.items:
            if item["tenant"] != tenant:
                raise AgentError("cross-tenant API response rejected")
            found[item["id"]] = item
        if page.next_cursor is None:
            return {"agent": "tool", "items": list(found.values()), "pages": pages,
                    "complete": True, "api_calls": api.calls}
        if page.next_cursor in seen_cursors or page.next_cursor == cursor:
            raise AgentError("repeating pagination cursor")
        seen_cursors.add(page.next_cursor)
        cursor = page.next_cursor
    return {"agent": "tool", "items": list(found.values()), "pages": pages,
            "complete": False, "api_calls": api.calls}

def rag_agent(question: str, *, tenant: str = "alpha", top_k: int = 2) -> dict[str, Any]:
    """Deterministic local retrieval fixture; not embeddings or managed RAG."""
    if not 1 <= top_k <= 20:
        raise ValueError("invalid top_k")
    terms = set(re.findall(r"[a-z0-9]+", question.lower()))
    def overlap(policy):
        return len(terms & set(re.findall(r"[a-z0-9]+", policy["text"].lower())))
    candidates = [p for p in POLICIES if p["tenant"] == tenant]
    ranked = sorted(candidates, key=overlap, reverse=True)
    matches = [p for p in ranked if overlap(p) > 0][:top_k]
    return {"agent": "rag", "answer": " ".join(p["text"] for p in matches) if matches
            else "Insufficient evidence", "citations": [p["id"] for p in matches],
            "retrieval": "lexical_fixture", "grounded": bool(matches)}

def reasoning_agent(evidence: dict[str, Any], *, max_records: int = 50) -> dict[str, Any]:
    """Typed reasoning fixture. No provider/model inference occurs."""
    items = evidence.get("items", [])
    if not evidence.get("complete"):
        return {"agent": "reasoning", "status": "insufficient_evidence", "findings": []}
    if not isinstance(items, list) or len(items) > max_records:
        raise AgentError("invalid evidence or context budget exceeded")
    findings = []
    for item in items:
        if not {"id", "amount", "settlement"} <= item.keys():
            raise AgentError("malformed evidence")
        delta = item["amount"] - item["settlement"]
        if delta:
            findings.append({"invoice_id": item["id"], "delta": delta,
                             "evidence_id": item["id"]})
    return {"agent": "reasoning", "status": "ok", "findings": findings,
            "model": "deterministic_fixture", "tokens": 0, "cost_usd": 0}

def decision_agent(reasoning: dict[str, Any], *, approved_by: str | None = None,
                   requested_by: str = "analyst", idempotency_key: str | None = None) -> dict[str, Any]:
    """Proposal only; no ledger writes. Separate approver required for >10."""
    if reasoning.get("status") != "ok":
        return {"agent": "decision", "status": "blocked", "reason": "incomplete evidence"}
    decisions = []
    for item in reasoning["findings"]:
        needs_approval = abs(item["delta"]) > 10
        approved = not needs_approval or (bool(approved_by) and approved_by != requested_by)
        decisions.append({"invoice_id": item["invoice_id"], "delta": item["delta"],
                          "status": "eligible_for_separate_execution" if approved else "approval_required",
                          "idempotency_key": idempotency_key})
    return {"agent": "decision", "decisions": decisions, "writes": 0}

def a2a_envelope(*, task_id: str, agent: str, payload: dict[str, Any],
                 tenant: str = "alpha") -> dict[str, Any]:
    """A2A-shaped local envelope, NOT A2A protocol interoperability."""
    if not task_id or not agent:
        raise ValueError("task_id and agent are required")
    return {"task_id": task_id, "target": agent, "tenant": tenant, "payload": payload,
            "transport": "in_process_fixture"}

def demo() -> dict[str, Any]:
    tool = tool_agent()
    rag = rag_agent("discrepancies approval settlement")
    reason = reasoning_agent(tool)
    decision = decision_agent(reason)
    handoff = a2a_envelope(task_id="task-001", agent="decision", payload=reason)
    return {"tool": tool, "rag": rag, "reasoning": reason, "decision": decision,
            "handoff": handoff, "mode": "offline_synthetic"}

def main() -> None:
    parser = argparse.ArgumentParser(description="Offline synthetic concrete agent examples")
    parser.add_argument("scenario", choices=["all", "tool", "rag", "reasoning", "decision", "a2a"])
    args = parser.parse_args()
    data = demo()
    print(json.dumps(data if args.scenario == "all" else data[
        "handoff" if args.scenario == "a2a" else args.scenario], indent=2))

if __name__ == "__main__":
    main()
