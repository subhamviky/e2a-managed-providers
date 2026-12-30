"""Every model adapter through its provider's REAL SDK, offline (wire replay)."""
import json

import pytest

from e2a_managed.managed_llm import ModelRefusal
from e2a_managed.offline import offline_llm_service

from .conftest import PROFILES, SYSTEM, USER

GROK = ["grok_api", "grok_azure", "grok_bedrock", "grok_vertex"]
TOOLS = [{"name": "get_order", "description": "One order", "parameters": {
    "type": "object", "properties": {"order_id": {"type": "string"}}, "required": ["order_id"]}}]


@pytest.mark.parametrize("profile", PROFILES)
async def test_unary_and_stream(profile):
    svc, rt = offline_llm_service(profile, lambda m: f"answer to: {m[-1]['content']}")
    out = await svc.process_inference([SYSTEM, USER], tenant_id="acme")
    assert out["status"] == "SUCCESS" and out["text"] == "answer to: What is our refund policy?"
    assert out["tokens_used"] > 0
    chunks = [c async for c in svc.process_inference_stream([SYSTEM, USER], tenant_id="acme")]
    assert "".join(chunks) == "answer to: What is our refund policy?"
    assert len(rt.requests) == 2


@pytest.mark.parametrize("profile", PROFILES)
async def test_tool_call_round_trip(profile):
    def responder(messages):
        if messages[-1]["role"] == "tool":
            return f"Order status: {messages[-1]['content']}"
        return {"text": "", "tool_calls": [{"id": "call_1", "name": "get_order", "arguments": {"order_id": "ORD-1"}}]}
    svc, rt = offline_llm_service(profile, responder)
    first = await svc.process_inference([SYSTEM, USER], tenant_id="acme", tools=TOOLS)
    assert first["action"] == "TOOL_CALL_DETECTED"
    call = first["tool_calls"][0]
    assert call["name"] == "get_order" and call["arguments"] == {"order_id": "ORD-1"}
    history = [SYSTEM, USER, {"role": "assistant", "content": "", "tool_calls": first["tool_calls"]},
               {"role": "tool", "tool_call_id": call["id"], "content": "SHIPPED"}]
    second = await svc.process_inference(history, tenant_id="acme", tools=TOOLS)
    assert second["text"] == "Order status: SHIPPED"


@pytest.mark.parametrize("profile,path,expected", [
    ("anthropic_bedrock", ("output_config", "effort"), "high"),
    ("openai_azure", ("reasoning", "effort"), "high"),
    ("google_vertex", ("generationConfig", "thinkingConfig"), None),
])
async def test_vendor_parameter_passed_per_call_wins_over_the_profile(profile, path, expected):
    svc, rt = offline_llm_service(profile, lambda m: "ok")
    await svc.process_inference([SYSTEM, USER], tenant_id="acme", reasoning_effort="high")
    body = rt.requests[-1]["body"]
    value = body.get(path[0], {}).get(path[1])
    if expected is None:
        assert value                                  # gemini-3.8-flash: a thinking level, not a budget
        assert value.get("thinkingLevel", value.get("thinking_level")) == "HIGH"
    else:
        assert value == expected


async def test_claude_never_sends_sampling_parameters_and_caches_the_static_prefix():
    svc, rt = offline_llm_service("anthropic_bedrock", lambda m: "ok", min_cache_threshold=1)
    await svc.process_inference([{"role": "system", "content": "policy " * 50}, USER], tenant_id="acme")
    body = rt.requests[-1]["body"]
    assert "temperature" not in body
    assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert body["model"] == "anthropic.claude-opus-5-5"


async def test_structured_output_is_requested_on_the_wire():
    schema = {"type": "object", "properties": {"intent": {"type": "string"}}, "required": ["intent"]}
    svc, rt = offline_llm_service("openai_azure", lambda m: json.dumps({"intent": "X"}))
    out = await svc.process_inference([SYSTEM, USER], tenant_id="acme", response_schema=schema)
    assert out["structured_output"] == {"intent": "X"}
    assert rt.requests[-1]["body"]["text"]["format"]["schema"] == schema


async def test_mcp_connector_only_where_the_platform_has_it():
    servers = [{"name": "o2c-tools", "url": "https://o2c.example.com/mcp", "allowed_tools": ["get_order", "get_policy"]}]
    platform, rt = offline_llm_service("anthropic_claude_platform_aws", lambda m: "ok", mcp_servers=servers)
    await platform.process_inference([SYSTEM, USER], tenant_id="acme")
    body = rt.requests[-1]["body"]
    assert body["mcp_servers"][0]["name"] == "o2c-tools"
    assert body["tools"] == [{"type": "mcp_toolset", "mcp_server_name": "o2c-tools", "default_config": {"enabled": False},
                              "configs": {"get_order": {"enabled": True}, "get_policy": {"enabled": True}}}]
    bedrock, rt2 = offline_llm_service("anthropic_bedrock", lambda m: "ok", mcp_servers=servers)
    await bedrock.process_inference([SYSTEM, USER], tenant_id="acme")
    assert "mcp_servers" not in rt2.requests[-1]["body"]


@pytest.mark.parametrize("profile", ["anthropic_claude_platform_aws", "openai_azure", "grok_api"])
@pytest.mark.parametrize("allowed", ["missing", None, [], "get_order", [""], [1], {"read_only": True}])
async def test_an_mcp_server_without_a_list_of_tools_is_refused_by_name(profile, allowed):
    """EMP-051: the provider calls these tools itself, without an approval, so the list is the only limit."""
    server = {"name": "o2c-tools", "url": "https://o2c.example.com/mcp", "allowed_tools": allowed}
    if allowed == "missing":
        del server["allowed_tools"]
    listed = {"name": "listed", "url": "https://l.example.com/mcp", "allowed_tools": ["read"]}
    svc, rt = offline_llm_service(profile, lambda m: "ok", mcp_servers=[listed, server])
    out = await svc.process_inference([SYSTEM, USER], tenant_id="acme")
    assert out["status"] == "FAILED" and out["error_kind"] == "deterministic"
    assert "'o2c-tools'" in out["error"] and "allowed_tools" in out["error"] and rt.requests == []


async def test_openai_is_sent_the_list_of_tools_of_an_mcp_server():
    servers = [{"name": "o2c-tools", "url": "https://o2c.example.com/mcp", "allowed_tools": ["get_order"]}]
    svc, rt = offline_llm_service("openai_azure", lambda m: "ok", mcp_servers=servers)
    await svc.process_inference([SYSTEM, USER], tenant_id="acme")
    assert rt.requests[-1]["body"]["tools"] == [{"type": "mcp", "server_label": "o2c-tools", "require_approval": "never",
                                                 "server_url": "https://o2c.example.com/mcp", "allowed_tools": ["get_order"]}]


@pytest.mark.parametrize("profile", ["anthropic_bedrock", "anthropic_claude_platform_aws", "openai_azure",
                                     "google_vertex", *GROK])
async def test_refusal_is_typed_and_routed_by_e2a_to_the_fallback_model(profile):
    def refuse(messages):
        return {"text": "I can't help with that.", "stop_reason": "refusal"}
    svc, rt = offline_llm_service(profile, refuse, fallback_model_id=None)
    out = await svc.process_inference([SYSTEM, USER], tenant_id="acme")
    # E2A v1.6.0: a refusal is a typed policy outcome (REFUSED), not a failure
    assert out["status"] == "REFUSED" and out["refusal"]["detail"] == "I can't help with that."

    calls = []

    def once(messages):
        calls.append(1)
        return {"text": "no", "stop_reason": "refusal"} if len(calls) == 1 else "answered by fallback"
    svc2, rt2 = offline_llm_service(profile, once, fallback_model_id="fallback-model")
    out2 = await svc2.process_inference([SYSTEM, USER], tenant_id="acme")
    assert out2["text"] == "answered by fallback" and len(calls) == 2
    # E2A v1.6.1: fallback_model_id became a model route; E2A records where the answer came from
    assert out2["fallback_from"]["reason"] == "refusal"
    assert "fallback-model" in json.dumps(rt2.requests[-1]["body"]) or "fallback-model" in rt2.requests[-1]["url"]


@pytest.mark.parametrize("profile", PROFILES)
async def test_e2a_owns_dlp_and_retries(profile):
    svc, rt = offline_llm_service(profile, lambda m: "Customer SSN is 123-45-6789.")
    out = await svc.process_inference([SYSTEM, USER], tenant_id="acme")
    assert "123-45-6789" not in out["text"] and out["dlp_redactions"] == 1
    # E2A (v1.5.1+) retries model calls by error class, so the SDKs do not: one retry authority.
    assert svc._sdk_options({}, {})["max_retries"] == 0


@pytest.mark.parametrize("profile", PROFILES)
async def test_each_adapter_declares_its_features_and_e2a_drops_what_it_cannot_take(profile):
    svc, rt = offline_llm_service(profile, lambda m: '{"ok": true}')
    features = svc._features_for({})
    assert features.get("structured_output") == "native"
    log = []
    out = await svc.process_inference([SYSTEM, USER], tenant_id="acme", reasoning_effort="high", message_log=log,
                                      response_schema={"type": "object", "required": ["ok"]})
    assert out["status"] == "SUCCESS" and out["structured_output_valid"] is True
    dropped = [e.get("param") for e in log if e.get("event") == "param_dropped"]
    assert ("reasoning_effort" in dropped) == (features.get("reasoning") == "none")


def test_server_side_fallback_is_sent_only_by_a_class_that_declares_it():
    # Claude Platform on AWS does not offer server-side fallback: no `fallbacks`, no beta header
    from e2a_managed.capabilities import Capability as C
    from e2a_managed.providers.anthropic_aws.llm_service import FALLBACK_BETA, ClaudePlatformAWSLLMService
    platform = ClaudePlatformAWSLLMService.__new__(ClaudePlatformAWSLLMService)
    req = platform._build_request([SYSTEM, USER], "m", None, 64, None, None, None, {}, {})
    assert "fallbacks" not in req and FALLBACK_BETA not in req.get("betas", [])
    assert C.REFUSAL_FALLBACK_SERVER not in ClaudePlatformAWSLLMService.capabilities

    class WithServerFallback(ClaudePlatformAWSLLMService):      # a platform that offers it
        server_side_fallbacks = True
    other = WithServerFallback.__new__(WithServerFallback)
    req = other._build_request([SYSTEM, USER], "m", None, 64, None, None, None, {}, {})
    assert req["fallbacks"] == "default" and FALLBACK_BETA in req["betas"]


@pytest.mark.parametrize("model,effort,level", [
    ("gemini-3.8-flash", "max", "HIGH"),           # no XHIGH on this model: its highest instead
    ("gemini-3.8-flash", "xhigh", "HIGH"),
    ("gemini-3.8-flash", "minimal", "LOW"),        # no MINIMAL: its lowest
    ("gemini-4-carbon", "medium", "MEDIUM"),
    ("gemini-4-hydrogen", "max", "XHIGH"),
    ("gemini-3.6-flash", "minimal", "MINIMAL"),
    ("gemini-3-pro-preview", "medium", "LOW"),     # low or high only: lowered, never raised
    ("gemini-future-model", "high", "HIGH"),       # unknown model: low, medium, high
])
def test_gemini_thinking_level_is_one_the_model_accepts(model, effort, level):
    from e2a_managed.providers.google_vertex.llm_service import thinking_level
    assert thinking_level(model, effort) == level


async def test_gemini_2_5_still_gets_a_thinking_budget():
    svc, rt = offline_llm_service("google_vertex", lambda m: "ok", model_id="gemini-2.5-flash")
    await svc.process_inference([SYSTEM, USER], tenant_id="acme", reasoning_effort="high")
    cfg = rt.requests[-1]["body"]["generationConfig"]["thinkingConfig"]
    assert cfg.get("thinkingBudget", cfg.get("thinking_budget")) == 24576


def dropped(log):
    return [e["param"] for e in log if e["event"] == "param_dropped"]


@pytest.mark.parametrize("profile,model,sent", [
    ("google_vertex", "gemini-3.8-flash", False), ("gemini_api", "gemini-3.6-flash", False),
    ("gemini_api", "gemini-3.5-flash-lite", False), ("google_vertex", "gemini-4-argon", False),
    ("google_vertex", "gemini-10-flash", False), ("google_vertex", "publishers/google/models/gemini-3.8-flash", False),
    ("google_vertex", "gemini-3.5-flash", True), ("google_vertex", "gemini-3.1-pro-preview", True),
    ("google_vertex", "gemini-2.5-flash", True), ("gemini_api", "gemma-4-26b-a4b-it", True),
])
async def test_temperature_goes_only_to_gemini_models_that_use_it(profile, model, sent):
    """EMP-026: from 3.6 Flash and 3.5 Flash-Lite on, Gemini ignores the sampling parameters."""
    svc, rt = offline_llm_service(profile, lambda m: "ok")            # the model of the call decides, not the profile's
    log = []
    await svc.process_inference([SYSTEM, USER], tenant_id="acme", model_id=model, temperature=0.0, message_log=log)
    assert ("temperature" in rt.requests[-1]["body"]["generationConfig"]) is sent
    assert dropped(log) == ([] if sent else ["temperature"])
    log = []
    assert [c async for c in svc.process_inference_stream([USER], tenant_id="acme", model_id=model, message_log=log)]
    assert ("temperature" in rt.requests[-1]["body"]["generationConfig"]) is sent
    assert dropped(log) == ([] if sent else ["temperature"])


async def test_stop_sequences_that_the_responses_api_cannot_take_are_reported():
    """EMP-027, and one entry however often the call is retried."""
    calls = []

    def responder(messages):
        calls.append(1)
        return {"error_status": 503} if len(calls) == 1 else "ok"
    svc, rt = offline_llm_service("openai_azure", responder)
    log = []
    await svc.process_inference([SYSTEM, USER], tenant_id="acme", stop_sequences=["END"], message_log=log)
    assert len(rt.requests) == 2 and "stop" not in rt.requests[-1]["body"] and dropped(log) == ["stop_sequences"]
    log = []
    assert [c async for c in svc.process_inference_stream([USER], tenant_id="acme", stop_sequences=["END"], message_log=log)]
    assert dropped(log) == ["stop_sequences"]
    log = []
    await svc.process_inference([SYSTEM, USER], tenant_id="acme", message_log=log)
    assert dropped(log) == []


async def test_a_gemma_model_is_sent_no_thinking_setting():
    """The Gemini Developer API refuses a thinking level for Gemma 4 (live probe, GCP-02): the request carries none,
    while its system instruction and other settings are unchanged."""
    svc, rt = offline_llm_service("google_vertex", lambda m: "ok", model_id="gemma-4-26b-a4b-it")
    await svc.process_inference([SYSTEM, USER], tenant_id="acme", reasoning_effort="high")
    body = rt.requests[-1]["body"]
    assert "thinkingConfig" not in body["generationConfig"] and "thinking_config" not in body["generationConfig"]
    assert body.get("systemInstruction") or body.get("system_instruction")


# ------------------------------------------------------------------ provider error classes (P-2)
@pytest.mark.parametrize("code", ["credit_balance_exhausted", "organization_spend_limit_exceeded",
                                  "project_spend_limit_exceeded", "organization_usage_limit_exceeded",
                                  "api_key_spend_limit_exceeded"])
async def test_an_openai_account_limit_fails_at_once_and_is_not_retried(code):
    svc, rt = offline_llm_service("openai_azure", lambda m: {"error_status": 429, "error_code": code})
    out = await svc.process_inference([SYSTEM, USER], tenant_id="acme")
    assert out["status"] == "FAILED" and out["error_kind"] == "deterministic"
    assert len(rt.requests) == 1                     # waiting would not clear it: no retry


@pytest.mark.parametrize("profile", ["anthropic_bedrock", "anthropic_claude_platform_aws"])
@pytest.mark.parametrize("code,attempts", [("enforced_spend_limit_reached", 1), ("contract_spend_limit_reached", 1),
                                           ("ramp_limit_exceeded", 2), (None, 2)])
async def test_a_claude_spend_limit_fails_at_once_and_a_rate_limit_is_retried(profile, code, attempts):
    """EMP-024: all of them are HTTP 429 with type rate_limit_error; error.details.error_code tells them apart."""
    svc, rt = offline_llm_service(profile, lambda m: {"error_status": 429, "error_code": code}, llm_max_retries=1)
    out = await svc.process_inference([SYSTEM, USER], tenant_id="acme")
    assert out["status"] == "FAILED" and len(rt.requests) == attempts
    assert out["error_kind"] == ("deterministic" if attempts == 1 else "throttled")


@pytest.mark.parametrize("profile", ["anthropic_bedrock", "openai_azure", *GROK])
async def test_an_unknown_429_code_is_retried_and_logged_once(profile, caplog, monkeypatch):
    monkeypatch.setattr("e2a_managed.managed_llm._unknown_limits", set())
    svc, rt = offline_llm_service(profile, lambda m: {"error_status": 429, "error_code": "new_limit"}, llm_max_retries=1)
    out = await svc.process_inference([SYSTEM, USER], tenant_id="acme")
    assert out["error_kind"] == "throttled" and len(rt.requests) == 2
    assert sum("'new_limit'" in r.getMessage() for r in caplog.records) == 1


async def test_an_openai_insufficient_quota_type_is_an_account_limit_too():
    svc, rt = offline_llm_service("openai_azure", lambda m: {"error_status": 429, "error_code": "billing_hard_limit",
                                                            "error_type": "insufficient_quota"})
    out = await svc.process_inference([SYSTEM, USER], tenant_id="acme")
    assert out["error_kind"] == "deterministic" and len(rt.requests) == 1


async def test_an_ordinary_openai_rate_limit_is_still_retried():
    calls = []

    def responder(messages):
        calls.append(1)
        return {"error_status": 429, "error_code": "rate_limit_exceeded"} if len(calls) == 1 else "ok"
    svc, rt = offline_llm_service("openai_azure", responder)
    out = await svc.process_inference([SYSTEM, USER], tenant_id="acme")
    assert out["text"] == "ok" and len(rt.requests) == 2


async def test_a_foundry_content_filter_block_is_refused_not_failed():
    svc, rt = offline_llm_service("openai_azure", lambda m: {"error_status": 400, "error_code": "content_filter"})
    out = await svc.process_inference([SYSTEM, USER], tenant_id="acme")
    assert out["status"] == "REFUSED" and out["refusal"]["category"] == "content_filter"
    assert len(rt.requests) == 1


async def test_a_foundry_content_filter_block_routes_to_the_fallback_deployment():
    calls = []

    def responder(messages):
        calls.append(1)
        return {"error_status": 400, "error_code": "content_filter"} if len(calls) == 1 else "answered by fallback"
    svc, rt = offline_llm_service("openai_azure", responder, fallback_model_id="gpt-fallback")
    out = await svc.process_inference([SYSTEM, USER], tenant_id="acme")
    assert out["text"] == "answered by fallback" and out["fallback_from"]["reason"] == "refusal"


def test_a_foundry_output_block_in_content_filters_is_a_refusal():
    from e2a_managed.providers.openai_azure.llm_service import AzureOpenAIResponsesLLMService
    svc = AzureOpenAIResponsesLLMService({}, client=object())
    response = {"id": "r1", "model": "gpt", "status": "completed", "output": [
        {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": ""}]}],
        "usage": {"input_tokens": 1, "output_tokens": 0},
        "content_filters": [{"blocked": True, "source_type": "completion", "content_filter_results": {}}]}
    out = svc._parse(response)
    assert out["metadata"]["stop_reason"] == "refusal" and out["metadata"]["refusal_category"] == "content_filter"
    clean = dict(response, content_filters=[{"blocked": False}])
    assert svc._parse(clean)["metadata"]["stop_reason"] != "refusal"


# ------------------------------------------------------------------ EMP-065 an error inside a 200 answer
FAULTS = [("server_error", True, "transient"), ("rate_limit_exceeded", True, "throttled"),
          ("invalid_prompt", False, "unknown"), ("insufficient_quota", False, "unknown")]


def first_answer_fails(profile, broken, streamed):
    """The service of a profile whose first answer is HTTP 200 with an error in it."""
    svc, rt = offline_llm_service(profile, lambda m: "the answer", llm_max_retries=1, retry_base_backoff=0.001)
    name = "encode_sse" if streamed else "encode"
    encode = getattr(rt, name)

    def once(body, answer, messages):
        whole = encode(body, answer, messages)
        return broken(whole) if len(rt.requests) == 1 else whole
    setattr(rt, name, once)
    return svc, rt


def sse(event):
    return f"event: {event.get('type', 'message')}\ndata: {json.dumps(event)}\n\n".encode()


@pytest.mark.parametrize("code,retried,kind", FAULTS)
@pytest.mark.parametrize("profile", ["openai_azure", "ogx_aws", *GROK])
async def test_a_passing_openai_fault_inside_an_answer_is_retried(profile, code, retried, kind):
    error = {"code": code, "message": "try again"}
    svc, rt = first_answer_fails(profile, lambda whole: {**whole, "error": error, **(
        {"status": "failed", "output": []} if profile != "ogx_aws" else {"choices": []})}, streamed=False)
    out = await svc.process_inference([SYSTEM, USER], tenant_id="acme")
    assert len(rt.requests) == (2 if retried else 1)
    assert out["text"] == "the answer" if retried else (out["status"], out["error_kind"]) == ("FAILED", kind)


@pytest.mark.parametrize("code,retried,kind", FAULTS)
@pytest.mark.parametrize("profile,event", [(p, event) for p in ("openai_azure", *GROK) for event in (
    lambda e: {"type": "error", "sequence_number": 0, "param": None, **e},
    lambda e: {"type": "error", "error": e},                                         # the SDK raises this one itself
    lambda e: {"type": "response.failed", "sequence_number": 0,
               "response": {"id": "r", "object": "response", "status": "failed", "error": e, "output": []}},
)] + [("ogx_aws", lambda e: {"error": e})])                                          # and this one
async def test_a_passing_openai_fault_inside_a_stream_is_retried(profile, event, code, retried, kind):
    svc, rt = first_answer_fails(profile, lambda whole: sse(event({"code": code, "message": "try again"})), streamed=True)

    async def read():
        return "".join([c async for c in svc.process_inference_stream([SYSTEM, USER], tenant_id="acme")])
    if retried:
        assert await read() == "the answer"
    else:
        with pytest.raises(Exception, match="try again"):
            await read()
    assert len(rt.requests) == (2 if retried else 1)


@pytest.mark.parametrize("profile", ["anthropic_bedrock", "anthropic_claude_platform_aws"])
@pytest.mark.parametrize("error,retried,kind", [
    ({"type": "overloaded_error"}, True, "overloaded"), ({"type": "api_error"}, True, "transient"),
    ({"type": "rate_limit_error"}, True, "throttled"), ({"type": "invalid_request_error"}, False, "unknown"),
    ({"type": "rate_limit_error", "details": {"error_code": "enforced_spend_limit_reached"}}, False, "deterministic")])
async def test_a_passing_claude_fault_inside_a_stream_is_retried(profile, error, retried, kind):
    svc, rt = first_answer_fails(profile, lambda whole: sse({"type": "error", "error": {"message": "try again", **error}}),
                                 streamed=True)
    seen, classify = [], svc._classify_error
    svc._classify_error = lambda e: seen.append(classify(e)) or seen[-1]

    async def read():
        return "".join([c async for c in svc.process_inference_stream([SYSTEM, USER], tenant_id="acme")])
    if retried:
        assert await read() == "the answer"
    else:
        with pytest.raises(Exception, match="try again"):
            await read()
    assert len(rt.requests) == (2 if retried else 1) and {c.kind for c in seen} == {kind}


@pytest.mark.parametrize("error,retried,kind", [
    ({"code": 429}, True, "throttled"), ({"code": "503"}, True, "overloaded"), ({"code": 500, "type": "server_error"}, True, "transient"),
    ({"status_code": 502, "type": "server_error"}, True, "transient"), ({"status_code": 429}, True, "throttled"),
    ({"code": 400, "type": "server_error"}, False, "unknown"), ({"code": 429, "type": "insufficient_quota"}, False, "unknown"),
    ({"code": "insufficient_quota", "status_code": 429}, False, "unknown"), ({"code": True}, False, "unknown")])
@pytest.mark.parametrize("streamed", [True, False])
async def test_a_numeric_ogx_fault_inside_an_answer_is_retried(error, retried, kind, streamed):
    error = {"message": "try again", **error}
    svc, rt = first_answer_fails("ogx_aws", lambda whole: sse({"error": error}) if streamed
                                 else {**whole, "error": error, "choices": []}, streamed=streamed)
    seen, classify = [], svc._classify_error
    svc._classify_error = lambda e: seen.append(classify(e)) or seen[-1]
    try:
        if streamed:
            text = "".join([c async for c in svc.process_inference_stream([SYSTEM, USER], tenant_id="acme")])
        else:
            text = (await svc.process_inference([SYSTEM, USER], tenant_id="acme")).get("text")
    except Exception:
        text = None
    assert (text == "the answer") is retried and len(rt.requests) == (2 if retried else 1)
    assert {c.kind for c in seen} == {kind}


def test_an_error_without_a_code_is_known_by_its_type():
    from e2a import classify_error

    from e2a_managed.codec import ProviderResponseError, openai_chat_to_result
    for error, kind in (({"type": "server_error", "code": None}, "transient"),
                        ({"type": "server_error", "code": "project_spend_limit_exceeded"}, "unknown"),
                        ({"type": "invalid_request_error"}, "unknown")):
        with pytest.raises(ProviderResponseError) as caught:
            openai_chat_to_result({"error": {"message": "m", **error}})
        assert classify_error(caught.value).kind == kind


# ------------------------------------------------------------------ EMP-066 a tool without a schema
@pytest.mark.parametrize("profile", PROFILES)
async def test_a_tool_without_a_schema_is_declared_the_same_in_a_call_and_in_a_stream(profile):
    svc, rt = offline_llm_service(profile, lambda m: "ok")
    tools = [{"name": "list_open_orders"},
             {"name": "get_order", "input_schema": {"type": "object", "properties": {"id": {"type": "string"}}}}]
    assert (await svc.process_inference([SYSTEM, USER], tenant_id="acme", tools=tools))["status"] == "SUCCESS"
    assert "".join([c async for c in svc.process_inference_stream([SYSTEM, USER], tenant_id="acme", tools=tools)]) == "ok"
    called, streamed = (json.dumps(r["body"]["tools"], sort_keys=True) for r in rt.requests)
    assert called == streamed and '"properties": {}' in called and '"id"' in called
