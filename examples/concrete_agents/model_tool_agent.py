"""Model-directed tool invocation using an OpenAI-compatible chat-completions endpoint.

No external SDK dependency. Offline tests inject a transport; real calls are opt-in.
This is *not* LangGraph, Claude native Messages API or managed AgentCore.
"""
from __future__ import annotations

import argparse
import json
import os
import urllib.error
import urllib.request
from typing import Any, Callable
from examples.concrete_agents.agents import InvoiceAPI, AgentError

TOOL = {
    "type": "function",
    "function": {
        "name": "list_invoices",
        "description": "Read tenant-scoped invoices with a bounded cursor and carrier filter.",
        "parameters": {
            "type": "object",
            "properties": {
                "carrier": {"type": ["string", "null"]},
                "cursor": {"type": ["string", "null"]},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100},
            },
            "additionalProperties": False,
        },
    },
}

def http_transport(messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
    key = os.environ.get("CONCRETE_AGENT_API_KEY")
    endpoint = os.environ.get("CONCRETE_AGENT_CHAT_COMPLETIONS_URL")
    model = os.environ.get("CONCRETE_AGENT_MODEL")
    if not key or not endpoint or not model:
        raise AgentError("Explicit endpoint, model and API key are required for live calls")
    if not endpoint.startswith("https://"):
        raise AgentError("Only HTTPS model endpoints are supported")
    request = urllib.request.Request(
        endpoint,
        data=json.dumps({"model": model, "messages": messages, "tools": tools,
                         "tool_choice": "auto", "temperature": 0}).encode(),
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            result = json.load(response)
    except (urllib.error.URLError, TimeoutError) as exc:
        raise AgentError("Model request failed") from exc
    if not isinstance(result, dict) or not result.get("choices"):
        raise AgentError("Malformed model response")
    return result

def run(*, tenant: str = "alpha", prompt: str = "Find carrier C1 invoices.",
        transport: Callable | None = None, max_steps: int = 4,
        max_records: int = 50) -> dict[str, Any]:
    """Model selects tools; host validates arguments and enforces trusted tenant."""
    if not 1 <= max_steps <= 20 or not 1 <= max_records <= 500:
        raise ValueError("invalid execution budget")
    transport = transport or http_transport
    api = InvoiceAPI()
    messages = [
        {"role": "system", "content": "You investigate invoices. Use list_invoices for evidence. "
         "Never claim that a partial page is complete. You cannot execute writes."},
        {"role": "user", "content": prompt},
    ]
    trace = []
    for _ in range(max_steps):
        response = transport(messages, [TOOL])
        entry = response["choices"][0]
        choice = entry["message"]
        calls = choice.get("tool_calls") or []
        # A cut-off or blocked answer is not a completed one, and tool calls
        # in a truncated response may carry incomplete arguments: never run
        # them (EMP-017). Some compatible servers omit finish_reason; treat a
        # missing value as before, for compatibility.
        finish = entry.get("finish_reason")
        if finish in ("length", "content_filter") or (not calls and finish not in (None, "stop")):
            return {"status": "blocked" if finish == "content_filter" else "incomplete",
                    "answer": None, "finish_reason": finish,
                    "partial_answer": choice.get("content") or "",
                    "trace": trace, "steps": len(trace), "model_usage": response.get("usage")}
        if not calls:
            if not (choice.get("content") or "").strip():
                return {"status": "incomplete", "answer": None, "finish_reason": finish,
                        "partial_answer": "", "trace": trace, "steps": len(trace),
                        "model_usage": response.get("usage")}
            return {"status": "completed", "answer": choice.get("content") or "",
                    "trace": trace, "steps": len(trace), "model_usage": response.get("usage")}
        if len(calls) > 3:
            raise AgentError("too many tools in one model response")
        messages.append(choice)
        for call in calls:
            if call.get("type") != "function" or call.get("function", {}).get("name") != "list_invoices":
                raise AgentError("unapproved tool")
            try:
                args = json.loads(call["function"]["arguments"])
            except (ValueError, TypeError, KeyError) as exc:
                raise AgentError("invalid tool arguments") from exc
            if not isinstance(args, dict) or set(args) - {"carrier", "cursor", "limit"}:
                raise AgentError("unapproved tool arguments")
            limit = args.get("limit", 2)
            if type(limit) is not int or not 1 <= limit <= 20:
                raise AgentError("invalid page size")
            if args.get("cursor") is not None and not isinstance(args["cursor"], str):
                raise AgentError("invalid cursor")
            if args.get("carrier") is not None and not isinstance(args["carrier"], str):
                raise AgentError("invalid carrier")
            page = api.list_invoices(tenant=tenant, carrier=args.get("carrier"),
                                     cursor=args.get("cursor"), limit=limit)
            if len(page.items) > max_records:
                raise AgentError("record budget exceeded")
            result = {"items": page.items, "next_cursor": page.next_cursor,
                      "complete": page.next_cursor is None}
            messages.append({"role": "tool", "tool_call_id": call["id"],
                             "content": json.dumps(result)})
            trace.append({"tool": "list_invoices", "arguments": args,
                          "records": len(page.items), "complete": result["complete"]})
    return {"status": "budget_exhausted", "answer": None, "trace": trace,
            "steps": len(trace)}

def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tenant", default="alpha")
    parser.add_argument("--prompt", default="List carrier C1 invoices and identify discrepancies.")
    args = parser.parse_args()
    print(json.dumps(run(tenant=args.tenant, prompt=args.prompt), indent=2))

if __name__ == "__main__":
    main()
