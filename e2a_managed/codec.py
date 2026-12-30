"""Canonical E2A conversation <-> provider wire formats.

E2A agents speak one vendor-neutral shape; each provider SDK speaks its own. All
translation lives here, as plain dict functions (every SDK accepts dicts and returns
pydantic objects, which `as_dict` flattens), so adapters stay thin and the four
mappings can be read side by side.

Canonical conversation
    {"role": "system" | "user" | "assistant" | "tool", "content": str | [part, ...],
     "tool_calls": [{"id", "name", "arguments": dict}],      # assistant only
     "tool_call_id": str}                                     # tool only
Canonical parts of a user or tool message (e2a.llm_types; system and assistant messages hold text only)
    {"type": "text", "text"}
    {"type": "image", "media_type", "data" (base64) | "url" | "file_id"}
    {"type": "document", "media_type" (application/pdf), "data" (base64) | "url" | "file_id"}
What a provider has no form for raises UnsupportedContentError before anything is sent. A text file goes
in a text part: E2A's checks read text, not what is inside an image or a document.
A tool call of a result may carry "provider_data": what the provider needs back with the tool
result (Claude's thinking blocks, OpenAI's reasoning items, Gemini's thought signatures). Send the
result's tool_calls back unchanged. It is opaque, only the provider that made it reads it, and it
holds no answer text.
Canonical tool declaration (BaseLLMAgentService._compile_tool_schemas)
    {"name", "description", "parameters": <JSON schema>}
Canonical result (what _dispatch_upstream_call returns to the E2A base class)
    {"text": str, "tool_calls": [...], "metadata": {"tokens_used", "input_tokens",
     "output_tokens", "stop_reason", "provider_request_id", "model"},
     "usage": {"input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"}}
usage is there when the provider reported it. Its four numbers do not overlap, each has its own price, and
tokens_used is their sum: input_tokens is the input at the normal price. OpenAI and Gemini count cached
tokens inside their input, Claude counts them outside. metadata.input_tokens is all the input.
"""
import base64
import binascii
import json
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

from e2a import resolve_config

from . import config_keys  # noqa: F401

Msg = Dict[str, Any]


class ProviderResponseError(RuntimeError):
    """The provider ended the answer in a failed, cancelled or unfinished state
    (EMP-005). Raised instead of returning the partial text as a success, so E2A
    reports the call FAILED; a policy stop is a refusal result, not this error.
    `status_code` is the HTTP status that the same fault has when it is not inside a 200 answer: E2A
    decides by it whether to retry (EMP-065). None: it does not say, and the call is final."""

    def __init__(self, provider: str, status: Any, detail: str = "", status_code: Optional[int] = None) -> None:
        self.provider, self.status, self.status_code = provider, status, status_code
        super().__init__(f"{provider} response ended as {status}" + (f": {detail}" if detail else ""))


class UnsupportedContentError(ValueError):
    """A message part that the provider has no form for (EMP-023). Raised before anything is sent. The
    content itself is never in the message."""

    def __init__(self, provider: str, kind: Any, reason: str) -> None:
        self.provider, self.kind = provider, kind
        super().__init__(f"{provider} cannot be sent this {kind} part: {reason}")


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
           output_tokens: int = 0, cache_read_tokens: int = 0, cache_write_tokens: int = 0,
           stop_reason: Optional[str] = None, request_id: Optional[str] = None,
           model: Optional[str] = None, usage_reported: bool = True) -> Dict[str, Any]:
    """input_tokens is the input at the normal price, without the cached tokens (EMP-025)."""
    usage = {"input_tokens": int(input_tokens or 0), "output_tokens": int(output_tokens or 0),
             "cache_read_tokens": int(cache_read_tokens or 0), "cache_write_tokens": int(cache_write_tokens or 0)}
    total = sum(usage.values())
    out: Dict[str, Any] = {"text": text or "", "metadata": {
        "tokens_used": total, "input_tokens": total - usage["output_tokens"],
        "output_tokens": usage["output_tokens"], "stop_reason": stop_reason,
        "provider_request_id": request_id, "model": model}}
    if usage_reported:                    # missing usage is not zero usage
        out["usage"] = usage
    if tool_calls:
        out["tool_calls"] = tool_calls
    return out


def claude_usage(usage: Any) -> Dict[str, Any]:
    """Claude's input_tokens leaves out what was read from and written to the cache."""
    u = as_dict(usage)
    return {"input_tokens": u.get("input_tokens"), "output_tokens": u.get("output_tokens"),
            "cache_read_tokens": u.get("cache_read_input_tokens"),
            "cache_write_tokens": u.get("cache_creation_input_tokens"), "usage_reported": bool(u)}


def _openai_usage(usage: Optional[Msg], inputs: str, outputs: str) -> Dict[str, Any]:
    """OpenAI's input count includes both kinds of cached tokens; <inputs>_details tells them apart."""
    u = usage or {}
    details = u.get(f"{inputs}_details") or {}
    read, write = int(details.get("cached_tokens") or 0), int(details.get("cache_write_tokens") or 0)
    return {"input_tokens": max(0, int(u.get(inputs) or 0) - read - write), "output_tokens": u.get(outputs),
            "cache_read_tokens": read, "cache_write_tokens": write, "usage_reported": bool(u)}


def with_usage_of(out: Dict[str, Any], calls: List[Dict[str, Any]]) -> Dict[str, Any]:
    """The last result of a loop, with the tokens of all its model calls (one usage dict each)."""
    summed = {k: sum(u.get(k) or 0 for u in calls)
              for k in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")}
    whole = result(**summed, usage_reported=any(calls))
    counts = {k: whole["metadata"][k] for k in ("tokens_used", "input_tokens", "output_tokens")}
    return {**out, "metadata": {**out["metadata"], **counts}, **({"usage": whole["usage"]} if any(calls) else {})}


def closing_result(raw: Dict[str, Any]) -> Dict[str, Any]:
    """The last element of a stream: the result without its text, which was streamed piece by piece."""
    return {**raw, "text": "", "stop_reason": raw["metadata"]["stop_reason"]}


# ----------------------------------------------------------------------- images and documents
def estimate_tokens(message: Msg, config: Msg, of_text: Callable[[Msg], int]) -> int:
    """E2A's estimate for the context budget and the quota, before the call. The printed form of a base64
    image is far longer than what the model reads, so an image and a document count as a configured number."""
    content = message.get("content")
    if not isinstance(content, (list, tuple)):
        return of_text(message)
    kinds = [p.get("type") if isinstance(p, dict) else None for p in content]
    rest = [p for p, kind in zip(content, kinds) if kind not in ("image", "document")]
    return (of_text({**message, "content": rest}) + kinds.count("image") * int(resolve_config("image_token_estimate", config))
            + kinds.count("document") * int(resolve_config("document_token_estimate", config)))


def _source(provider: str, part: Msg, sources: Tuple[str, ...], media_types: Tuple[str, ...],
            schemes: Tuple[str, ...] = ("https", "http")) -> Tuple[str, str, str]:
    """(source, value, media type) of an image or document part that the provider can take."""
    def refuse(reason: str):
        raise UnsupportedContentError(provider, part["type"], reason)
    given = [k for k in ("data", "url", "file_id") if part.get(k)]
    if len(given) != 1 or not isinstance(part[given[0]], str):
        refuse("it needs exactly one of data (base64 text), url or file_id")
    source, value, media_type = given[0], part[given[0]], str(part.get("media_type") or "").lower()
    if source not in sources:
        refuse(f"{source} is not supported, use {' or '.join(sources)}")
    if media_type not in media_types and (media_type or source == "data"):
        refuse(f"the media type {media_type or 'is missing'!r} is not one of {', '.join(media_types)}"
               + (" (send a text file as a text part)" if media_type.startswith("text/") else ""))
    if source == "data":
        try:
            base64.b64decode(value, validate=True)
        except (binascii.Error, ValueError):
            refuse("data is not base64 text")
    if source == "url" and value.partition("://")[0].lower() not in schemes:
        refuse(f"the url must start with {' or '.join(s + '://' for s in schemes)}")
    return source, value, media_type


def _parts(provider: str, message: Msg, convert: Callable[[Msg], Msg]) -> Any:
    """The content of a user or tool message: text as text, a list as the provider's own parts. A list
    from a tool that holds no parts is the tool's data, and goes as text."""
    content = message.get("content")
    listed = isinstance(content, (list, tuple))
    if listed and message.get("role") == "tool":
        listed = any(isinstance(p, dict) and "type" in p for p in content)
    if not listed:
        return "" if content is None else str(content)
    out = []
    for part in content:
        kind = part.get("type") if isinstance(part, dict) else type(part).__name__
        if kind not in ("text", "image", "document"):
            raise UnsupportedContentError(provider, kind, "a part is of type text, image or document")
        if kind == "text" and not isinstance(part.get("text"), str):
            raise UnsupportedContentError(provider, kind, "it has no text")
        out.append(convert(part))
    return out or ""


def _flat(provider: str, messages: List[Msg]) -> List[Msg]:
    """System and assistant messages with their text parts joined: no provider takes an image there."""
    out = []
    for m in messages:
        if m.get("role") in ("system", "assistant") and isinstance(m.get("content"), (list, tuple)):
            other = next((p for p in m["content"] if not (isinstance(p, dict) and p.get("type") == "text")), None)
            if other is not None:
                raise UnsupportedContentError(provider, other.get("type") if isinstance(other, dict) else type(other).__name__,
                                              f"a {m['role']} message holds text only")
            m = {**m, "content": "".join(str(p.get("text") or "") for p in m["content"])}
        out.append(m)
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


# ----------------------------------------------------------------------- tool declarations
def _parameters(tool: Msg) -> Msg:
    """The schema of a tool as E2A's _compile_tool_schemas reads it. A stream gets the tools as the caller
    wrote them, not compiled, and a tool without arguments may leave the schema out (EMP-066)."""
    return tool.get("parameters", tool.get("input_schema", {"type": "object", "properties": {}}))


# ----------------------------------------------------------------------- Anthropic Messages
def tools_to_anthropic(tools: Optional[List[Msg]], strict: bool = False) -> List[Msg]:
    out = []
    for t in tools or []:
        tool = {"name": t["name"], "description": t.get("description", ""), "input_schema": _parameters(t)}
        if strict:
            tool["strict"] = True
        out.append(tool)
    return out


def _anthropic_part(part: Msg) -> Msg:
    if part["type"] == "text":
        return {"type": "text", "text": part["text"]}
    media = ("image/jpeg", "image/png", "image/gif", "image/webp") if part["type"] == "image" else ("application/pdf",)
    source, value, media_type = _source("anthropic", part, ("data", "url", "file_id"), media)
    return {"type": part["type"], "source": {
        "data": {"type": "base64", "media_type": media_type, "data": value},
        "url": {"type": "url", "url": value}, "file_id": {"type": "file", "file_id": value}}[source]}


def user_text_and_parts(messages: List[Msg]) -> List[Msg]:
    """One list of Claude content blocks for a runtime that takes a single user message: the system text,
    then the user messages. Neighbouring texts become one block."""
    system, rest = split_system(_flat("anthropic", messages))
    blocks: List[Msg] = [{"type": "text", "text": f"Context from the operator:\n{system}"}] if system else []
    for m in rest:
        if m.get("role") != "user":
            continue
        content = _parts("anthropic", m, _anthropic_part)
        for block in [{"type": "text", "text": content}] if isinstance(content, str) else content:
            if blocks and block["type"] == blocks[-1]["type"] == "text":
                blocks[-1] = {"type": "text", "text": f"{blocks[-1]['text']}\n\n{block['text']}"}
            else:
                blocks.append(block)
    return blocks or [{"type": "text", "text": ""}]


def messages_to_anthropic(messages: List[Msg], cache_system: bool = False) -> Tuple[Any, List[Msg]]:
    system, rest = split_system(_flat("anthropic", messages))
    wire: List[Msg] = []
    for m in rest:
        role = m.get("role")
        if role == "tool":
            block = {"type": "tool_result", "tool_use_id": m["tool_call_id"],
                     "content": _parts("anthropic", m, _anthropic_part)}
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
            wire.append({"role": "assistant" if role == "assistant" else "user",
                         "content": _parts("anthropic", m, _anthropic_part)})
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
    return result("".join(text), calls, stop_reason=m.get("stop_reason"), request_id=request_id,
                  model=m.get("model"), **claude_usage(m.get("usage")))


# ----------------------------------------------------------------------- OpenAI errors inside a 200 answer
RATE_LIMIT_CODES = frozenset({"rate_limit_exceeded", "slow_down"})        # 429s that do clear: retried


def _number(value: Any) -> Optional[int]:
    return int(value) if not isinstance(value, bool) and str(value).isdecimal() else None


def openai_retryable_status(code: Any, kind: Any = None, status: Any = None) -> Optional[int]:
    """The HTTP status of an OpenAI error that came inside a 200 answer, when a retry can help: 500 for a
    server error, 429 for a rate limit (EMP-065). None for every other code, such as a spend limit or an
    invalid prompt. `kind` is the error's type, which counts only when it has no code. OGX puts the HTTP status itself into
    `code` or `status_code` (`status`); a code that is a word goes before it."""
    if kind == "insufficient_quota":
        return None
    number = _number(status if code in (None, "") else code)
    if number is not None:
        return number if number == 429 or 500 <= number < 600 else None
    name = code or kind
    return 500 if name == "server_error" else 429 if name in RATE_LIMIT_CODES else None


def openai_error(provider: str, error: Msg, status: Any = None, detail: Optional[str] = None) -> ProviderResponseError:
    code = error.get("code")
    return ProviderResponseError(provider, status or str(code or "error"),       # a text: E2A reads a number as HTTP
                                 str(error.get("message") or "") if detail is None else detail,
                                 openai_retryable_status(code, error.get("type"), error.get("status_code")))


# ----------------------------------------------------------------------- OpenAI Responses API
def tools_to_openai_responses(tools: Optional[List[Msg]]) -> List[Msg]:
    return [{"type": "function", "name": t["name"], "description": t.get("description", ""),
             "parameters": _parameters(t), "strict": False} for t in tools or []]


_OPENAI_IMAGES = ("image/png", "image/jpeg", "image/webp", "image/gif")
_GROK_IMAGES = ("image/png", "image/jpeg", "image/webp")


def _responses_part(part: Msg, provider: str = "openai") -> Msg:
    if part["type"] == "text":
        return {"type": "input_text", "text": part["text"]}
    image = part["type"] == "image"
    if provider == "grok":          # its file inputs start a search loop on the provider's side
        if not image:
            raise UnsupportedContentError(provider, "document", "send the text of the document as a text part")
        source, value, media_type = _source(provider, part, ("data", "url"), _GROK_IMAGES, ("https",))
    else:
        source, value, media_type = _source("openai", part, ("data", "url", "file_id"),
                                            _OPENAI_IMAGES if image else ("application/pdf",))
    if source == "data":
        value = f"data:{media_type};base64,{value}"
    if image:
        return {"type": "input_image", "detail": "auto", "file_id" if source == "file_id" else "image_url": value}
    return {"type": "input_file", **({"filename": "document.pdf"} if source == "data" else {}),
            {"data": "file_data", "url": "file_url", "file_id": "file_id"}[source]: value}


def messages_to_openai_responses(messages: List[Msg], provider: str = "openai") -> Tuple[Optional[str], List[Msg]]:
    """`provider` is who serves the wire: reasoning that another provider encrypted is not sent to it."""
    system, rest = split_system(_flat(provider, messages))
    items: List[Msg] = []

    def part(p: Msg) -> Msg:
        return _responses_part(p, provider)
    for m in rest:
        role = m.get("role")
        if role == "tool":
            items.append({"type": "function_call_output", "call_id": m["tool_call_id"],
                          "output": _parts(provider, m, part)})
        elif role == "assistant" and m.get("tool_calls"):
            call = lambda c: {"type": "function_call", "call_id": c["id"], "name": c["name"],
                              "arguments": json.dumps(c.get("arguments", {}))}
            turn = _kept_turn(provider, m)
            if turn is not None:            # reasoning items go back unchanged, before the call they led to
                items += [e["item"] if "item" in e else {"role": "assistant", "content": x} if "text" in e else call(x)
                          for e, x in _replay(turn, m)]
            else:
                if m.get("content"):
                    items.append({"role": "assistant", "content": m["content"]})
                items += [call(c) for c in m["tool_calls"]]
        else:
            items.append({"role": "assistant" if role == "assistant" else "user",
                          "content": _parts(provider, m, part)})
    return system or None, items


def openai_responses_to_result(response: Any, request_id: Optional[str] = None, provider: str = "openai") -> Dict[str, Any]:
    r = as_dict(response)
    status = r.get("status")
    incomplete_reason = (r.get("incomplete_details") or {}).get("reason")
    if status == "incomplete" and incomplete_reason == "content_filter":
        out = result("blocked by the provider's content filter", stop_reason="refusal",
                     request_id=request_id, model=r.get("model"),
                     **_openai_usage(r.get("usage"), "input_tokens", "output_tokens"))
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
        raise openai_error(provider, error, status, detail)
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
                                  model=r.get("model"),
                                  **_openai_usage(r.get("usage"), "input_tokens", "output_tokens"))
        elif kind == "function_call":
            calls.append({"id": item.get("call_id") or item.get("id"), "name": item["name"],
                          "arguments": _args(item.get("arguments"))})
            turn.append({"call": calls[-1]["id"]})
    _keep_turn(provider, turn, calls)
    stop = "tool_use" if calls else ("max_tokens" if (r.get("incomplete_details") or {}).get("reason") ==
                                     "max_output_tokens" else "end_turn")
    return result("".join(text), calls, stop_reason=stop, request_id=request_id, model=r.get("model"),
                  **_openai_usage(r.get("usage"), "input_tokens", "output_tokens"))


# ----------------------------------------------------------------------- OpenAI Chat Completions
def tools_to_openai_chat(tools: Optional[List[Msg]]) -> List[Msg]:
    return [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                              "parameters": _parameters(t)}} for t in tools or []]


def _chat_part(part: Msg) -> Msg:
    if part["type"] == "text":
        return {"type": "text", "text": part["text"]}
    if part["type"] == "image":
        source, value, media_type = _source("openai chat", part, ("data", "url"), _OPENAI_IMAGES)
        return {"type": "image_url", "image_url": {
            "url": f"data:{media_type};base64,{value}" if source == "data" else value}}
    source, value, media_type = _source("openai chat", part, ("data", "file_id"), ("application/pdf",))
    return {"type": "file", "file": {"file_id": value} if source == "file_id" else {
        "filename": "document.pdf", "file_data": f"data:{media_type};base64,{value}"}}


def _chat_tool_part(part: Msg) -> Msg:
    if part["type"] != "text":
        raise UnsupportedContentError("openai chat", part["type"], "a tool message holds text only")
    return _chat_part(part)


def messages_to_openai_chat(messages: List[Msg]) -> List[Msg]:
    wire: List[Msg] = []
    for m in _flat("openai chat", messages):
        role = m.get("role")
        if role == "tool":
            wire.append({"role": "tool", "tool_call_id": m["tool_call_id"],
                         "content": _parts("openai chat", m, _chat_tool_part)})
        elif role == "assistant" and m.get("tool_calls"):
            wire.append({"role": "assistant", "content": m.get("content") or None, "tool_calls": [
                {"id": c["id"], "type": "function",
                 "function": {"name": c["name"], "arguments": json.dumps(c.get("arguments", {}))}}
                for c in m["tool_calls"]]})
        else:
            wire.append({"role": role if role in ("system", "assistant") else "user",
                         "content": _parts("openai chat", m, _chat_part)})
    return wire


def openai_chat_to_result(completion: Any, request_id: Optional[str] = None) -> Dict[str, Any]:
    c = as_dict(completion)
    if c.get("error"):
        error = c["error"] if isinstance(c["error"], dict) else {}
        raise openai_error("openai", error)
    if not c.get("choices"):
        raise ProviderResponseError("openai", "no_choices")
    choice = c["choices"][0]
    msg = choice.get("message") or {}
    calls = [{"id": t.get("id"), "name": t["function"]["name"], "arguments": _args(t["function"].get("arguments"))}
             for t in msg.get("tool_calls") or []]
    finish = choice.get("finish_reason")
    stop = {"stop": "end_turn", "tool_calls": "tool_use", "function_call": "tool_use", "length": "max_tokens",
            "content_filter": "refusal"}.get(finish, finish)
    if finish is not None and stop == finish:        # an end state we do not know is not a success
        raise ProviderResponseError("openai", finish)
    if msg.get("refusal") or stop == "refusal":
        out = result(msg.get("refusal") or "blocked by the provider's content filter", stop_reason="refusal",
                     request_id=request_id, model=c.get("model"),
                     **_openai_usage(c.get("usage"), "prompt_tokens", "completion_tokens"))
        out["metadata"]["refusal_category"] = "content_filter" if stop == "refusal" else ""
        return out
    return result(msg.get("content") or "", calls, stop_reason=stop, request_id=request_id, model=c.get("model"),
                  **_openai_usage(c.get("usage"), "prompt_tokens", "completion_tokens"))


def merge_chat_chunk(whole: Msg, chunk: Msg) -> None:
    """Add one chunk of a chat stream to `whole`, which becomes the completion a normal call returns. The
    text is left out. A tool call arrives in pieces that share an index; the usage comes in the last chunk."""
    message = whole.setdefault("choices", [{"message": {"tool_calls": []}}])[0]["message"]
    for key in ("model", "usage"):
        whole[key] = chunk.get(key) or whole.get(key)
    for choice in chunk.get("choices") or []:
        whole["choices"][0]["finish_reason"] = choice.get("finish_reason") or whole["choices"][0].get("finish_reason")
        for piece in (choice.get("delta") or {}).get("tool_calls") or []:
            index, function = piece.get("index"), piece.get("function") or {}
            call = next((c for c in message["tool_calls"] if c["index"] == index), None)
            if call is None:
                call = {"index": index, "id": None, "function": {"name": "", "arguments": ""}}
                message["tool_calls"].append(call)
            call["id"] = piece.get("id") or call["id"]
            call["function"]["name"] = function.get("name") or call["function"]["name"]
            call["function"]["arguments"] += function.get("arguments") or ""


# ----------------------------------------------------------------------- Gemini (google-genai)
def tools_to_gemini(tools: Optional[List[Msg]]) -> List[Msg]:
    if not tools:
        return []
    return [{"function_declarations": [{"name": t["name"], "description": t.get("description", ""),
                                        "parameters_json_schema": _parameters(t)} for t in tools]}]


def _signature(value: Any) -> Dict[str, str]:
    """Bytes from the SDK, or the base64 text of its JSON dump, as plain base64 text."""
    if not value:
        return {}
    if isinstance(value, str):
        value = base64.urlsafe_b64decode(value.replace("+", "-").replace("/", "_") + "=" * (-len(value) % 4))
    return {"signature": base64.b64encode(value).decode()}


def _gemini_part(part: Msg) -> Msg:
    if part["type"] == "text":
        return {"text": part["text"]}
    media = ("image/png", "image/jpeg", "image/webp", "image/heic", "image/heif") if part["type"] == "image" \
        else ("application/pdf",)
    source, value, media_type = _source("google", part, ("data", "url"), media, ("https", "http", "gs"))
    if not media_type:                    # the API does not find it out itself
        raise UnsupportedContentError("google", part["type"], "a url needs its media_type")
    if source == "url":
        return {"file_data": {"file_uri": value, "mime_type": media_type}}
    return {"inline_data": {"data": base64.b64decode(value), "mime_type": media_type}}    # the SDK encodes the bytes


def messages_to_gemini(messages: List[Msg]) -> Tuple[Optional[str], List[Msg]]:
    system, rest = split_system(_flat("google", messages))
    names: Dict[str, str] = {}            # Gemini answers a function by name; its own call id goes along
    native: Dict[str, str] = {}
    contents: List[Msg] = []
    for m in rest:
        role = m.get("role")
        if role == "tool":
            answer, media = m.get("content", ""), []
            converted = _parts("google", m, _gemini_part)
            if isinstance(converted, list):              # text in the response, media beside it
                answer, media = "".join(p.get("text", "") for p in converted), [p for p in converted if "text" not in p]
            part = {"function_response": {"name": names.get(m["tool_call_id"], m["tool_call_id"]),
                                          "response": {"result": answer}, **({"parts": media} if media else {}),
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
            converted = _parts("google", m, _gemini_part)
            contents.append({"role": "user", "parts": converted if isinstance(converted, list) else [{"text": converted}]})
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
            asked = (r.get("usage_metadata") or {}).get("prompt_token_count")
            out = result("blocked by the provider's content filter", stop_reason="refusal",
                         request_id=request_id or r.get("response_id"), model=r.get("model_version"),
                         input_tokens=asked or 0, usage_reported=asked is not None)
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
    inputs, cached = usage.get("prompt_token_count"), usage.get("cached_content_token_count") or 0
    outputs = [usage.get(k) for k in ("candidates_token_count", "thoughts_token_count")]
    # The prompt count includes the cached tokens; results of Google's own tools are counted beside it.
    out = result("".join(text) or ("blocked by the provider's content filter" if refusal else ""),
                 [] if refusal else calls, output_tokens=sum(n or 0 for n in outputs),
                 input_tokens=max(0, (inputs or 0) - cached) + (usage.get("tool_use_prompt_token_count") or 0),
                 cache_read_tokens=cached, stop_reason=stop, request_id=request_id or r.get("response_id"),
                 model=r.get("model_version"), usage_reported=inputs is not None and outputs != [None, None])
    if refusal:
        out["metadata"]["refusal_category"] = str(block_reason or finish).lower()
    return out


def merge_gemini_chunk(whole: Msg, chunk: Msg) -> None:
    """Add one chunk of a Gemini stream to `whole`, which becomes the response a normal call returns. Texts
    that follow each other become one part; the usage of the last chunk is that of the whole answer."""
    for key in ("usage_metadata", "response_id", "model_version", "prompt_feedback"):
        whole[key] = chunk.get(key) or whole.get(key)
    for candidate in (chunk.get("candidates") or [])[:1]:
        if not whole.get("candidates"):
            whole["candidates"] = [{"content": {"parts": []}}]
        merged = whole["candidates"][0]
        merged["finish_reason"] = candidate.get("finish_reason") or merged.get("finish_reason")
        parts = merged["content"]["parts"]
        for part in (candidate.get("content") or {}).get("parts") or []:
            last = parts[-1] if parts else {}
            if part.get("text") and last.get("text") and not (part.get("thought") or last.get("thought")
                                                              or last.get("thought_signature")):
                parts[-1] = {**part, "text": last["text"] + part["text"]}
            else:
                parts.append(part)
