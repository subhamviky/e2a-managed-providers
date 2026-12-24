"""Canonical E2A conversation <-> provider wire formats.

E2A agents speak one vendor-neutral shape; each provider SDK speaks its own. All
translation lives here, as plain dict functions (every SDK accepts dicts and returns
pydantic objects, which `as_dict` flattens), so adapters stay thin and the four
mappings can be read side by side.

Canonical conversation
    {"role": "system" | "user" | "assistant" | "tool", "content": str,
     "tool_calls": [{"id", "name", "arguments": dict}],      # assistant only
     "tool_call_id": str}                                     # tool only
A tool call of a result may carry "provider_data": what the provider needs back with the tool
result (Claude's thinking blocks, OpenAI's reasoning items, Gemini's thought signatures). Send the
result's tool_calls back unchanged. It is opaque, only the provider that made it reads it, and it
holds no answer text.
Canonical tool declaration (BaseLLMAgentService._compile_tool_schemas)
    {"name", "description", "parameters": <JSON schema>}
Canonical result (what _dispatch_upstream_call returns to the E2A base class)
    {"text": str, "tool_calls": [...], "metadata": {"tokens_used", "input_tokens",
     "output_tokens", "stop_reason", "provider_request_id", "model"}}
"""
import base64
import json
import uuid
from typing import Any, Dict, List, Optional, Tuple

Msg = Dict[str, Any]


class ProviderResponseError(RuntimeError):
    """The provider ended the answer in a failed, cancelled or unfinished state
    (EMP-005). Raised instead of returning the partial text as a success, so E2A
    reports the call FAILED; a policy stop is a refusal result, not this error."""

    def __init__(self, provider: str, status: Any, detail: str = "") -> None:
        self.provider, self.status = provider, status
        super().__init__(f"{provider} response ended as {status}" + (f": {detail}" if detail else ""))


def as_dict(obj: Any) -> Dict[str, Any]:
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return obj
    for attr in ("model_dump", "to_dict"):
        fn = getattr(obj, attr, None)
        if callable(fn):
            try:
                return fn(mode="json") if attr == "model_dump" else fn()
            except TypeError:
                return fn()
    return dict(vars(obj))


def _args(value: Any) -> Dict[str, Any]:
    """Tool arguments arrive as a dict or a JSON string depending on the provider.
    Never string-match serialized input: parse it."""
    if isinstance(value, dict):
        return value
    if not value:
        return {}
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return {"_raw": value}
    return parsed if isinstance(parsed, dict) else {"value": parsed}


def split_system(messages: List[Msg]) -> Tuple[str, List[Msg]]:
    system = "\n\n".join(str(m.get("content", "")) for m in messages if m.get("role") == "system")
    return system, [m for m in messages if m.get("role") != "system"]


def result(text: str = "", tool_calls: Optional[list] = None, *, input_tokens: int = 0,
           output_tokens: int = 0, stop_reason: Optional[str] = None, request_id: Optional[str] = None,
           model: Optional[str] = None) -> Dict[str, Any]:
    out: Dict[str, Any] = {"text": text or "", "metadata": {
        "tokens_used": int(input_tokens or 0) + int(output_tokens or 0), "input_tokens": int(input_tokens or 0),
        "output_tokens": int(output_tokens or 0), "stop_reason": stop_reason,
        "provider_request_id": request_id, "model": model}}
    if tool_calls:
        out["tool_calls"] = tool_calls
    return out


# ----------------------------------------------------------------------- reasoning between tool turns
def _keep_turn(provider: str, turn: List[Msg], calls: List[Msg]) -> None:
    """Attach the assistant turn's order and opaque items to its first tool call. An entry is
    {"text": True} or {"call": id}, with what belongs to that part, or {"item": <opaque item>}."""
    if calls and any(set(entry) - {"text", "call"} for entry in turn):
        calls[0]["provider_data"] = {"provider": provider, "turn": turn}


def _kept_turn(provider: str, message: Msg) -> Optional[List[Msg]]:
    """The turn that `provider` left on this message; None when there is none, when another provider
    made it, or when the calls are no longer the ones it belongs to."""
    calls = message.get("tool_calls") or []
    data = next((c["provider_data"] for c in calls if isinstance(c.get("provider_data"), dict)), None)
    if not data or data.get("provider") != provider:
        return None
    turn = data.get("turn") or []
    return turn if [e["call"] for e in turn if "call" in e] == [c["id"] for c in calls] else None


def _replay(turn: List[Msg], message: Msg):
    """The kept entries with their canonical content: (entry, text | call | None). The text is the
    message's own, so what a filter removed from it stays removed; it goes where the text was."""
    calls = {c["id"]: c for c in message["tool_calls"]}
    text = str(message.get("content") or "")
    if text and not any("text" in e for e in turn):
        yield {"text": True}, text
        text = ""
    for entry in turn:
        if "text" in entry:
            if text:
                yield entry, text
                text = ""
        else:
            yield entry, calls.get(entry.get("call"))


# ----------------------------------------------------------------------- Anthropic Messages
def tools_to_anthropic(tools: Optional[List[Msg]], strict: bool = False) -> List[Msg]:
    out = []
    for t in tools or []:
        tool = {"name": t["name"], "description": t.get("description", ""), "input_schema": t["parameters"]}
        if strict:
            tool["strict"] = True
        out.append(tool)
    return out


def messages_to_anthropic(messages: List[Msg], cache_system: bool = False) -> Tuple[Any, List[Msg]]:
    system, rest = split_system(messages)
    wire: List[Msg] = []
    for m in rest:
        role = m.get("role")
        if role == "tool":
            block = {"type": "tool_result", "tool_use_id": m["tool_call_id"], "content": str(m.get("content", ""))}
            if wire and wire[-1]["role"] == "user" and isinstance(wire[-1]["content"], list) and \
                    all(b.get("type") == "tool_result" for b in wire[-1]["content"]):
                wire[-1]["content"].append(block)        # parallel results go back in ONE user message
            else:
                wire.append({"role": "user", "content": [block]})
        elif role == "assistant" and m.get("tool_calls"):
            use = lambda c: {"type": "tool_use", "id": c["id"], "name": c["name"], "input": c.get("arguments", {})}
            turn = _kept_turn("anthropic", m)
            if turn is not None:            # thinking blocks go back unchanged and in their place
                blocks = [e["item"] if "item" in e else {"type": "text", "text": x} if "text" in e else use(x)
                          for e, x in _replay(turn, m)]
            else:
                blocks = [{"type": "text", "text": m["content"]}] if m.get("content") else []
                blocks += [use(c) for c in m["tool_calls"]]
            wire.append({"role": "assistant", "content": blocks})
        else:
            wire.append({"role": "assistant" if role == "assistant" else "user", "content": str(m.get("content", ""))})
    system_param: Any = system or None
    if system and cache_system:
        system_param = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]
    return system_param, wire


def anthropic_to_result(message: Any, request_id: Optional[str] = None) -> Dict[str, Any]:
    m = as_dict(message)
    if m.get("stop_reason") == "pause_turn":       # the server-side loop paused: not a finished answer
        raise ProviderResponseError("anthropic", "pause_turn")
    text, calls, turn = [], [], []
    for block in m.get("content") or []:
        if block.get("type") == "text":
            text.append(block.get("text", ""))
            turn.append({"text": True})
        elif block.get("type") == "tool_use":
            calls.append({"id": block["id"], "name": block["name"], "arguments": _args(block.get("input"))})
            turn.append({"call": block["id"]})
        elif block.get("type") in ("thinking", "redacted_thinking"):
            turn.append({"item": {k: v for k, v in block.items() if v is not None}})
    _keep_turn("anthropic", turn, calls)
    usage = m.get("usage") or {}
    return result("".join(text), calls, input_tokens=usage.get("input_tokens", 0),
                  output_tokens=usage.get("output_tokens", 0), stop_reason=m.get("stop_reason"),
                  request_id=request_id, model=m.get("model"))


# ----------------------------------------------------------------------- OpenAI Responses API
def tools_to_openai_responses(tools: Optional[List[Msg]]) -> List[Msg]:
    return [{"type": "function", "name": t["name"], "description": t.get("description", ""),
             "parameters": t["parameters"], "strict": False} for t in tools or []]


def messages_to_openai_responses(messages: List[Msg]) -> Tuple[Optional[str], List[Msg]]:
    system, rest = split_system(messages)
    items: List[Msg] = []
    for m in rest:
        role = m.get("role")
        if role == "tool":
            items.append({"type": "function_call_output", "call_id": m["tool_call_id"],
                          "output": str(m.get("content", ""))})
        elif role == "assistant" and m.get("tool_calls"):
            call = lambda c: {"type": "function_call", "call_id": c["id"], "name": c["name"],
                              "arguments": json.dumps(c.get("arguments", {}))}
            turn = _kept_turn("openai", m)
            if turn is not None:            # reasoning items go back unchanged, before the call they led to
                items += [e["item"] if "item" in e else {"role": "assistant", "content": x} if "text" in e else call(x)
                          for e, x in _replay(turn, m)]
            else:
                if m.get("content"):
                    items.append({"role": "assistant", "content": m["content"]})
                items += [call(c) for c in m["tool_calls"]]
        else:
            items.append({"role": "assistant" if role == "assistant" else "user", "content": str(m.get("content", ""))})
    return system or None, items


def openai_responses_to_result(response: Any, request_id: Optional[str] = None) -> Dict[str, Any]:
    r = as_dict(response)
    status = r.get("status")
    incomplete_reason = (r.get("incomplete_details") or {}).get("reason")
    if status == "incomplete" and incomplete_reason == "content_filter":
        out = result("blocked by the provider's content filter", stop_reason="refusal",
                     request_id=request_id, model=r.get("model"))
        out["metadata"]["refusal_category"] = "content_filter"
        return out
    if status not in (None, "completed") and not (status == "incomplete"
                                                  and incomplete_reason == "max_output_tokens"):
        # failed / cancelled / still running / incomplete for another reason: the
        # partial output is not an answer (EMP-005). A missing status is left
        # alone: some OpenAI-compatible servers omit it on a finished response.
        error = r.get("error") if isinstance(r.get("error"), dict) else {}
        detail = (": ".join(str(x) for x in (error.get("code"), error.get("message")) if x)
                  or (str(r["error"]) if r.get("error") else "")
                  or (str(incomplete_reason) if status == "incomplete" else ""))
        raise ProviderResponseError("openai", status, detail)
    text, calls, turn = [], [], []
    for item in r.get("output") or []:
        kind = item.get("type")
        # without a stored response, a reasoning item can only be read again from its encrypted content
        if kind == "reasoning" and (item.get("encrypted_content") or r.get("store")):
            turn.append({"item": {k: v for k, v in item.items() if v is not None and k != "status"}})
        if kind == "message":
            turn.append({"text": True})
            for part in item.get("content") or []:
                if part.get("type") == "output_text":
                    text.append(part.get("text", ""))
                elif part.get("type") == "refusal":
                    return result(part.get("refusal", ""), stop_reason="refusal", request_id=request_id,
                                  model=r.get("model"))
        elif kind == "function_call":
            calls.append({"id": item.get("call_id") or item.get("id"), "name": item["name"],
                          "arguments": _args(item.get("arguments"))})
            turn.append({"call": calls[-1]["id"]})
    _keep_turn("openai", turn, calls)
    usage = r.get("usage") or {}
    stop = "tool_use" if calls else ("max_tokens" if (r.get("incomplete_details") or {}).get("reason") ==
                                     "max_output_tokens" else "end_turn")
    return result("".join(text), calls, input_tokens=usage.get("input_tokens", 0),
                  output_tokens=usage.get("output_tokens", 0), stop_reason=stop, request_id=request_id,
                  model=r.get("model"))


# ----------------------------------------------------------------------- OpenAI Chat Completions
def tools_to_openai_chat(tools: Optional[List[Msg]]) -> List[Msg]:
    return [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                              "parameters": t["parameters"]}} for t in tools or []]


def messages_to_openai_chat(messages: List[Msg]) -> List[Msg]:
    wire: List[Msg] = []
    for m in messages:
        role = m.get("role")
        if role == "tool":
            wire.append({"role": "tool", "tool_call_id": m["tool_call_id"], "content": str(m.get("content", ""))})
        elif role == "assistant" and m.get("tool_calls"):
            wire.append({"role": "assistant", "content": m.get("content") or None, "tool_calls": [
                {"id": c["id"], "type": "function",
                 "function": {"name": c["name"], "arguments": json.dumps(c.get("arguments", {}))}}
                for c in m["tool_calls"]]})
        else:
            wire.append({"role": role if role in ("system", "assistant") else "user",
                         "content": str(m.get("content", ""))})
    return wire


def openai_chat_to_result(completion: Any, request_id: Optional[str] = None) -> Dict[str, Any]:
    c = as_dict(completion)
    if c.get("error"):
        error = c["error"] if isinstance(c["error"], dict) else {}
        raise ProviderResponseError("openai", error.get("code") or "error", str(error.get("message") or ""))
    if not c.get("choices"):
        raise ProviderResponseError("openai", "no_choices")
    choice = c["choices"][0]
    msg = choice.get("message") or {}
    calls = [{"id": t.get("id"), "name": t["function"]["name"], "arguments": _args(t["function"].get("arguments"))}
             for t in msg.get("tool_calls") or []]
    usage = c.get("usage") or {}
    finish = choice.get("finish_reason")
    stop = {"stop": "end_turn", "tool_calls": "tool_use", "function_call": "tool_use", "length": "max_tokens",
            "content_filter": "refusal"}.get(finish, finish)
    if finish is not None and stop == finish:        # an end state we do not know is not a success
        raise ProviderResponseError("openai", finish)
    if msg.get("refusal") or stop == "refusal":
        out = result(msg.get("refusal") or "blocked by the provider's content filter", stop_reason="refusal",
                     request_id=request_id, model=c.get("model"))
        out["metadata"]["refusal_category"] = "content_filter" if stop == "refusal" else ""
        return out
    return result(msg.get("content") or "", calls, input_tokens=usage.get("prompt_tokens", 0),
                  output_tokens=usage.get("completion_tokens", 0), stop_reason=stop, request_id=request_id,
                  model=c.get("model"))


# ----------------------------------------------------------------------- Gemini (google-genai)
def tools_to_gemini(tools: Optional[List[Msg]]) -> List[Msg]:
    if not tools:
        return []
    return [{"function_declarations": [{"name": t["name"], "description": t.get("description", ""),
                                        "parameters_json_schema": t["parameters"]} for t in tools]}]


def _signature(value: Any) -> Dict[str, str]:
    """Bytes from the SDK, or the base64 text of its JSON dump, as plain base64 text."""
    if not value:
        return {}
    if isinstance(value, str):
        value = base64.urlsafe_b64decode(value.replace("+", "-").replace("/", "_") + "=" * (-len(value) % 4))
    return {"signature": base64.b64encode(value).decode()}


def messages_to_gemini(messages: List[Msg]) -> Tuple[Optional[str], List[Msg]]:
    system, rest = split_system(messages)
    names: Dict[str, str] = {}            # Gemini answers a function by name; its own call id goes along
    native: Dict[str, str] = {}
    contents: List[Msg] = []
    for m in rest:
        role = m.get("role")
        if role == "tool":
            part = {"function_response": {"name": names.get(m["tool_call_id"], m["tool_call_id"]),
                                          "response": {"result": m.get("content", "")},
                                          **({"id": native[m["tool_call_id"]]} if m["tool_call_id"] in native else {})}}
            if contents and contents[-1]["role"] == "user" and "function_response" in contents[-1]["parts"][0]:
                contents[-1]["parts"].append(part)
            else:
                contents.append({"role": "user", "parts": [part]})
        elif role == "assistant":
            parts: List[Msg] = []
            turn = _kept_turn("google", m)
            if turn is None:
                turn = ([{"text": True}] if m.get("content") else []) + \
                    [{"call": c["id"]} for c in m.get("tool_calls") or []]
            for e, x in _replay(turn, m) if m.get("tool_calls") else [({"text": True}, m["content"])] if m.get("content") else []:
                if "text" in e:
                    part = {"text": x}
                else:
                    names[x["id"]] = x["name"]
                    part = {"function_call": {"name": x["name"], "args": x.get("arguments", {})}}
                    if e.get("native_id"):
                        native[x["id"]] = part["function_call"]["id"] = x["id"]
                if e.get("signature"):      # Gemini 3 and newer refuse the turn without it
                    part["thought_signature"] = base64.b64decode(e["signature"])
                parts.append(part)
            contents.append({"role": "model", "parts": parts})
        else:
            contents.append({"role": "user", "parts": [{"text": str(m.get("content", ""))}]})
    return system or None, contents


# Gemini finishes that are a policy decline (a refusal E2A routes), as opposed to
# a failed generation (MALFORMED_FUNCTION_CALL, OTHER, ...), which raises.
_GEMINI_REFUSAL_FINISHES = frozenset({"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "RECITATION", "SPII",
                                      "IMAGE_SAFETY", "IMAGE_PROHIBITED_CONTENT", "IMAGE_RECITATION"})


def gemini_to_result(response: Any, request_id: Optional[str] = None) -> Dict[str, Any]:
    r = as_dict(response)
    block_reason = (r.get("prompt_feedback") or {}).get("block_reason")
    if not r.get("candidates"):
        if block_reason:                              # the prompt itself was refused
            out = result("blocked by the provider's content filter", stop_reason="refusal",
                         request_id=request_id or r.get("response_id"), model=r.get("model_version"))
            out["metadata"]["refusal_category"] = str(block_reason).lower()
            return out
        raise ProviderResponseError("google", "no_candidates")
    cand = r["candidates"][0]
    text, calls, turn = [], [], []
    for i, part in enumerate(((cand.get("content") or {}).get("parts")) or []):
        if part.get("thought"):
            continue                                  # thought summaries are not the answer
        signature = _signature(part.get("thought_signature"))
        if part.get("text"):
            text.append(part["text"])
            turn.append({"text": True, **signature})
        fc = part.get("function_call")
        if fc:
            # Part indexes restart on each response. Preserve native IDs and scope
            # synthesized IDs to the response so two reads of one tool can coexist.
            call_id = fc.get("id") or f"call_{i}_{r.get('response_id') or request_id or uuid.uuid4().hex}"
            calls.append({"id": call_id, "name": fc["name"],
                          "arguments": _args(fc.get("args"))})
            turn.append({"call": call_id, **signature, **({"native_id": True} if fc.get("id") else {})})
    usage = r.get("usage_metadata") or {}
    finish = cand.get("finish_reason")
    finish = getattr(finish, "name", finish)          # an SDK enum that was not dumped to JSON
    if finish is not None and finish not in ("STOP", "MAX_TOKENS") and finish not in _GEMINI_REFUSAL_FINISHES \
            and not block_reason:
        # MALFORMED_FUNCTION_CALL / OTHER / UNEXPECTED_TOOL_CALL / ...: a failed
        # or cut-off generation, never a success with the partial text (EMP-005).
        raise ProviderResponseError("google", finish, str(cand.get("finish_message") or ""))
    _keep_turn("google", turn, calls)
    refusal = finish in _GEMINI_REFUSAL_FINISHES or bool(block_reason)
    stop = "refusal" if refusal else "tool_use" if calls else \
        {"STOP": "end_turn", "MAX_TOKENS": "max_tokens"}.get(finish, finish)
    inputs = usage.get("prompt_token_count")
    outputs = usage.get("candidates_token_count")
    total_output = (outputs or 0) + (usage.get("thoughts_token_count") or 0)
    out = result("".join(text) or ("blocked by the provider's content filter" if refusal else ""),
                 [] if refusal else calls, input_tokens=inputs or 0, output_tokens=total_output,
                 stop_reason=stop, request_id=request_id or r.get("response_id"), model=r.get("model_version"))
    if refusal:
        out["metadata"]["refusal_category"] = str(block_reason or finish).lower()
    # Preserve legacy metadata. Missing usage must remain distinguishable from zero.
    if inputs is not None and outputs is not None:
        out["usage"] = {"input_tokens": inputs, "output_tokens": total_output}
    return out
