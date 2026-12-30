"""What a provider needs back with a tool result reaches it unchanged (EMP-021, EMP-022), checked on the
requests that the real SDKs send."""
import copy
import json

import pytest

from e2a_managed.codec import messages_to_anthropic, messages_to_gemini, messages_to_openai_responses
from e2a_managed.offline import ReplayTransport, offline_client, offline_llm_service
from e2a_managed.providers.openai_azure.delegated_runtime import ResponsesAgentRuntime

from .conftest import SYSTEM, USER
from .test_llm_adapters import TOOLS

ARGS = {"order_id": "ORD-1"}
THINKING = {"type": "thinking", "thinking": "I need the order.", "signature": "c2lnLTE="}
REDACTED = {"type": "redacted_thinking", "data": "ZW5jcnlwdGVk"}
REASONING = {"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "gAAAA-1"}
ANTHROPIC = {"id": "msg_1", "type": "message", "role": "assistant", "model": "claude", "stop_reason": "tool_use",
             "stop_sequence": None, "usage": {"input_tokens": 5, "output_tokens": 5}, "content": [
                 THINKING, REDACTED, {"type": "text", "text": "Let me look."},
                 {"type": "tool_use", "id": "call_1", "name": "get_order", "input": ARGS}]}
OPENAI = {"id": "resp_1", "object": "response", "created_at": 1, "status": "completed", "model": "gpt", "store": False,
          "parallel_tool_calls": True, "tool_choice": "auto", "tools": [], "error": None, "incomplete_details": None,
          "instructions": None, "metadata": {}, "temperature": 1, "top_p": 1,
          "usage": {"input_tokens": 5, "output_tokens": 5, "total_tokens": 10,
                    "input_tokens_details": {"cached_tokens": 0}, "output_tokens_details": {"reasoning_tokens": 0}},
          "output": [REASONING, {"type": "function_call", "id": "fc_1", "call_id": "call_1", "name": "get_order",
                                 "arguments": json.dumps(ARGS), "status": "completed"}]}
SIGNATURE = "/+8BAgMEBQ=="            # base64 with characters that differ in the URL alphabet
GEMINI = {"responseId": "r1", "modelVersion": "gemini-3", "candidates": [{"finishReason": "STOP", "content": {
    "role": "model", "parts": [
        {"text": "Let me look."},
        {"functionCall": {"id": "fc-a", "name": "get_order", "args": ARGS}, "thoughtSignature": SIGNATURE},
        {"functionCall": {"id": "fc-b", "name": "get_order", "args": {"order_id": "ORD-2"}}}]}}],
    "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 5, "totalTokenCount": 10}}
FIRST = {"anthropic_bedrock": ANTHROPIC, "anthropic_claude_platform_aws": ANTHROPIC, "openai_azure": OPENAI,
         "google_vertex": GEMINI, "gemini_api": GEMINI,
         **dict.fromkeys(("grok_api", "grok_azure", "grok_bedrock", "grok_vertex"), OPENAI)}


async def two_turns(profile, edit=lambda message: message):
    svc, rt = offline_llm_service(profile, lambda m: "done")
    usual, rt.encode = rt.encode, lambda body, answer, messages: FIRST[profile]
    first = await svc.process_inference([SYSTEM, USER], tenant_id="acme", tools=TOOLS)
    assert first["action"] == "TOOL_CALL_DETECTED", first
    rt.encode = usual
    # the application may keep the conversation as JSON
    calls = json.loads(json.dumps(first["tool_calls"]))
    history = [SYSTEM, USER, edit({"role": "assistant", "content": first["text"], "tool_calls": calls})]
    history += [{"role": "tool", "tool_call_id": c["id"], "content": "SHIPPED"} for c in calls]
    second = await svc.process_inference(history, tenant_id="acme", tools=TOOLS)
    assert second["status"] == "SUCCESS", second
    return rt.requests[0]["body"], rt.requests[1]["body"], calls


@pytest.mark.parametrize("profile", ["google_vertex", "gemini_api"])
async def test_gemini_gets_its_signature_and_its_call_ids_back(profile):
    _, body, _ = await two_turns(profile)
    said, results = body["contents"][-2]["parts"], body["contents"][-1]["parts"]
    signature = said[1]["thoughtSignature"].replace("-", "+").replace("_", "/")
    assert said[0]["text"] == "Let me look." and "thoughtSignature" not in said[0]
    assert signature.rstrip("=") == SIGNATURE.rstrip("=")
    assert "thoughtSignature" not in said[2], "only the first of parallel calls carries one"
    assert [p["functionCall"]["id"] for p in said[1:]] == ["fc-a", "fc-b"]
    assert [p["functionResponse"]["id"] for p in results] == ["fc-a", "fc-b"]


@pytest.mark.parametrize("profile", ["anthropic_bedrock", "anthropic_claude_platform_aws"])
async def test_claude_gets_its_thinking_blocks_back_unchanged_and_in_place(profile):
    _, body, _ = await two_turns(profile)
    assert body["messages"][-2]["content"] == ANTHROPIC["content"]


async def test_openai_gets_its_reasoning_items_back_before_the_call():
    first, body, _ = await two_turns("openai_azure")
    assert first["store"] is False and first["include"] == ["reasoning.encrypted_content"]
    kinds = [i.get("type", i.get("role")) for i in body["input"]]
    assert kinds[-3:] == ["reasoning", "function_call", "function_call_output"]
    assert body["input"][-3] == REASONING


async def test_a_filtered_text_stays_filtered():
    _, body, calls = await two_turns("anthropic_bedrock", lambda m: dict(m, content="[redacted]"))
    assert [b.get("text") for b in body["messages"][-2]["content"] if b["type"] == "text"] == ["[redacted]"]
    assert "Let me look" not in json.dumps(calls), "the opaque data holds no answer text"


async def test_another_provider_does_not_get_the_data():
    _, _, calls = await two_turns("anthropic_bedrock")
    message = {"role": "assistant", "content": "x", "tool_calls": calls}
    for convert in (messages_to_openai_responses, messages_to_gemini):
        assert "c2lnLTE" not in str(convert([message])) and "thinking" not in str(convert([message]))


async def test_calls_that_were_changed_are_sent_without_the_reasoning():
    _, _, calls = await two_turns("anthropic_bedrock")
    more = copy.deepcopy(calls) + [{"id": "call_9", "name": "get_order", "arguments": {}}]
    _, wire = messages_to_anthropic([{"role": "assistant", "content": "", "tool_calls": more}])
    assert [b["type"] for b in wire[0]["content"]] == ["tool_use", "tool_use"]


async def test_the_hosted_loop_keeps_the_reasoning_too():
    class ReadOrder:
        material = False

        async def execute(self, payload, config, **kwargs):
            return {"physical_success": True, "status": "SHIPPED"}
    rt = ReplayTransport("openai_responses", lambda m: "It is SHIPPED.")
    usual = rt.encode
    rt.encode = lambda body, answer, messages: OPENAI if len(rt.requests) == 1 else usual(body, answer, messages)
    runtime = ResponsesAgentRuntime({"delegated_runtime_id": "gpt-5", "reasoning_effort": "medium"},
                                    client=offline_client("openai", rt), tools={"get_order": (ReadOrder(), TOOLS[0]["parameters"])})
    out = await runtime.process_inference([USER], tenant_id="acme")
    assert out["text"] == "It is SHIPPED.", out
    assert REASONING in rt.requests[1]["body"]["input"]
