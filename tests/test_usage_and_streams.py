"""EMP-025: the exact cost of a call, cached tokens included; E2A-063: what a stream reports at its end.
Every answer goes through the provider's real SDK (wire replay), with usage fields as its types name them."""
import json

import pytest

from e2a_managed import managed_llm
from e2a_managed.codec import gemini_to_result, openai_chat_to_result, openai_responses_to_result
from e2a_managed.offline import ReplayTransport, offline_client, offline_llm_service
from e2a_managed.providers.ogx.llm_service import OGXResponsesRuntime
from e2a_managed.providers.openai_azure.delegated_runtime import ResponsesAgentRuntime

from .conftest import PROFILES, SYSTEM, USER
from .test_llm_adapters import TOOLS

# One call: 1,000 tokens at the normal input price, 200 output, 5,000 read from the cache, 400 written to it
CLAUDE = {"input_tokens": 1000, "output_tokens": 200, "cache_read_input_tokens": 5000, "cache_creation_input_tokens": 400}
RESPONSES = {"input_tokens": 6400, "output_tokens": 200, "total_tokens": 6600,
             "input_tokens_details": {"cached_tokens": 5000, "cache_write_tokens": 400},
             "output_tokens_details": {"reasoning_tokens": 150}}
CHAT = {"prompt_tokens": 6400, "completion_tokens": 200, "total_tokens": 6600,
        "prompt_tokens_details": {"cached_tokens": 5000, "cache_write_tokens": 400}}
GEMINI = {"promptTokenCount": 6000, "candidatesTokenCount": 50, "thoughtsTokenCount": 150, "cachedContentTokenCount": 5000,
          "totalTokenCount": 6200}                    # Google reports no cache writes with an answer
USAGE = {"anthropic_bedrock": CLAUDE, "anthropic_claude_platform_aws": CLAUDE, "openai_azure": RESPONSES,
         "google_vertex": GEMINI, "gemini_api": GEMINI, "ogx_aws": CHAT,
         **dict.fromkeys(("grok_api", "grok_azure", "grok_bedrock", "grok_vertex"), RESPONSES)}
PRICE = {"input_per_mtok": 5.0, "output_per_mtok": 25.0, "cache_read_per_mtok": 0.5, "cache_write_per_mtok": 6.25}


def written(profile):
    return 0 if USAGE[profile] is GEMINI else 400


def expected(profile):
    return {"input_tokens": 1000, "output_tokens": 200, "cache_read_tokens": 5000, "cache_write_tokens": written(profile)}


def cost(profile):                                    # 0.005 + 0.005 + 0.0025 + 0.0025
    return 0.0125 if USAGE[profile] is GEMINI else 0.015


@pytest.mark.parametrize("profile", PROFILES)
async def test_a_call_costs_exactly_what_its_four_kinds_of_token_cost(profile):
    svc, _ = offline_llm_service(profile, lambda m: {"text": "ok", "usage": USAGE[profile]}, model_id="m",
                                 model_price_table={"m": PRICE})
    out = await svc.process_inference([SYSTEM, USER], tenant_id="acme")
    assert out["usage"] == expected(profile) and out["cost_usd"] == cost(profile)
    assert out["tokens_used"] == 6200 + written(profile) == out["metadata"]["tokens_used"]
    assert out["metadata"]["input_tokens"] == 6000 + written(profile)          # all the input, cached or not


@pytest.mark.parametrize("profile,usage", [
    ("anthropic_bedrock", {"input_tokens": 1600, "output_tokens": 784}),
    ("openai_azure", {"input_tokens": 1600, "output_tokens": 784, "total_tokens": 2384}),
    ("ogx_aws", {"prompt_tokens": 1600, "completion_tokens": 784, "total_tokens": 2384}),
    ("google_vertex", {"promptTokenCount": 1600, "candidatesTokenCount": 784, "totalTokenCount": 2384}),
])
async def test_a_call_without_a_cache_prices_the_output_as_output(profile, usage):
    svc, _ = offline_llm_service(profile, lambda m: {"text": "ok", "usage": usage}, model_id="m",
                                 model_price_table={"m": PRICE})
    out = await svc.process_inference([SYSTEM, USER], tenant_id="acme")
    assert out["cost_usd"] == 0.0276 and out["tokens_used"] == 2384           # 0.008 + 0.0196


def test_a_refusal_reports_the_tokens_it_cost_and_never_zero_for_unknown():
    filtered = {"status": "incomplete", "incomplete_details": {"reason": "content_filter"}}
    declined = {"status": "completed", "output": [{"type": "message", "content": [{"type": "refusal", "refusal": "no"}]}]}
    chat = {"choices": [{"message": {"refusal": "no"}, "finish_reason": "stop"}]}
    for convert, answer, usage in ((openai_responses_to_result, filtered, RESPONSES),
                                   (openai_responses_to_result, declined, RESPONSES), (openai_chat_to_result, chat, CHAT)):
        out = convert({**answer, "usage": usage})
        assert out["metadata"]["stop_reason"] == "refusal" and out["usage"] == expected("openai_azure")
        assert "usage" not in convert(answer)
    blocked = {"prompt_feedback": {"block_reason": "SAFETY"}}
    assert "usage" not in gemini_to_result(blocked)
    assert gemini_to_result({**blocked, "usage_metadata": {"prompt_token_count": 9}})["usage"]["input_tokens"] == 9


def test_usage_that_a_provider_did_not_report_is_not_zero():
    assert "usage" not in openai_chat_to_result({"choices": [{"message": {"content": "x"}, "finish_reason": "stop"}]})
    answer = {"candidates": [{"content": {"parts": [{"text": "x"}]}, "finish_reason": "MAX_TOKENS"}]}
    assert "usage" not in gemini_to_result(answer)
    # an answer cut off while the model was still thinking has no candidate tokens
    out = gemini_to_result({**answer, "usage_metadata": {"prompt_token_count": 10, "thoughts_token_count": 64,
                                                         "tool_use_prompt_token_count": 5}})
    assert out["usage"] == {"input_tokens": 15, "output_tokens": 64, "cache_read_tokens": 0, "cache_write_tokens": 0}


@pytest.mark.parametrize("cls,provider", [(ResponsesAgentRuntime, "openai"), (OGXResponsesRuntime, "ogx")])
async def test_a_delegated_loop_adds_up_the_tokens_of_its_calls(cls, provider):
    answers = [{"text": "", "tool_calls": [{"id": "c1", "name": "nothing", "arguments": {}}], "usage": RESPONSES},
               {"text": "done", "usage": RESPONSES}]
    runtime = cls({"delegated_runtime_id": "m", "model_id": "m", "model_price_table": {"m": PRICE}},
                  client=offline_client(provider, ReplayTransport("openai_responses", lambda m: answers.pop(0))))
    out = await runtime.process_inference([USER], tenant_id="acme")
    assert out["usage"] == {k: 2 * v for k, v in expected("openai_azure").items()}
    assert out["cost_usd"] == 0.03 and out["tokens_used"] == 13200


# ------------------------------------------------------------------ the end of a stream
async def read(svc, **kwargs):
    pieces = [p async for p in svc.process_inference_stream([SYSTEM, USER], tenant_id="acme", include_result=True, **kwargs)]
    assert all(isinstance(p, str) for p in pieces[:-1])
    return "".join(pieces[:-1]), pieces[-1]


@pytest.mark.parametrize("profile", PROFILES)
async def test_a_stream_ends_with_its_usage_cost_and_stop_reason(profile):
    svc, _ = offline_llm_service(profile, lambda m: {"text": "A text of more than one piece.", "usage": USAGE[profile]},
                                 model_id="m", model_price_table={"m": PRICE})
    text, result = await read(svc)
    assert text == result["text"] == "A text of more than one piece." and result["status"] == "SUCCESS"
    assert result["stop_reason"] == "end_turn" and result["usage"] == expected(profile) and result["cost_usd"] == cost(profile)


@pytest.mark.parametrize("profile", PROFILES)
async def test_a_stream_that_was_cut_off_says_so(profile):
    svc, _ = offline_llm_service(profile, lambda m: {"text": "Half a sen", "stop_reason": "max_tokens"})
    _, result = await read(svc)
    assert result["stop_reason"] == "max_tokens" and result["truncated"] is True


@pytest.mark.parametrize("profile", PROFILES)
async def test_a_stream_reports_its_tool_calls_and_they_can_be_answered(profile):
    def responder(messages):
        if messages[-1]["role"] == "tool":
            return f"It is {messages[-1]['content']}"
        return {"text": "Let me look.", "tool_calls": [
            {"id": f"c{n}", "name": "get_order", "arguments": {"order_id": f"ORD-{n}", "note": "a long argument"}} for n in (1, 2)]}
    svc, rt = offline_llm_service(profile, responder)
    text, result = await read(svc, tools=TOOLS)
    assert text == "Let me look." and result["stop_reason"] == "tool_use"
    calls = result["tool_calls"]
    assert [c["arguments"]["order_id"] for c in calls] == ["ORD-1", "ORD-2"] and calls[0]["id"] != calls[1]["id"]
    history = [USER, {"role": "assistant", "content": text, "tool_calls": calls}] + \
        [{"role": "tool", "tool_call_id": c["id"], "content": "SHIPPED"} for c in calls]
    assert (await svc.process_inference(history, tenant_id="acme", tools=TOOLS))["text"] == "It is SHIPPED"


@pytest.mark.parametrize("profile", PROFILES)
async def test_a_refused_stream_is_reported_as_refused(profile):
    svc, _ = offline_llm_service(profile, lambda m: {"text": "no", "stop_reason": "refusal"})
    _, result = await read(svc)
    assert result["status"] == "REFUSED"


async def test_a_gemini_stream_keeps_the_signature_of_a_tool_call():
    svc, rt = offline_llm_service("google_vertex", lambda m: "ok")
    chunks = [[{"text": "Let "}], [{"text": "me look."}],
              [{"functionCall": {"name": "get_order", "args": {}}, "thoughtSignature": "c2lnbmF0dXJl"}]]
    rt.encode_sse = lambda *a: "".join("data: " + json.dumps({"responseId": "r1", "candidates": [
        {"content": {"role": "model", "parts": parts}, **({"finishReason": "STOP"} if parts is chunks[-1] else {})}]}) + "\n\n"
        for parts in chunks).encode()
    text, result = await read(svc, tools=TOOLS)
    assert text == "Let me look."
    turn = result["tool_calls"][0]["provider_data"]["turn"]
    assert turn == [{"text": True}, {"call": result["tool_calls"][0]["id"], "signature": "c2lnbmF0dXJl"}]


async def test_an_earlier_e2a_that_reads_only_text_gets_only_text(monkeypatch):
    monkeypatch.setattr(managed_llm, "READS_CLOSING_RESULT", False)
    svc, _ = offline_llm_service("openai_azure", lambda m: "some text")
    pieces = [p async for p in svc._dispatch_upstream_stream([USER], "m", None, 64, {}, tenant_id="acme")]
    assert pieces and all(isinstance(p, str) for p in pieces)
