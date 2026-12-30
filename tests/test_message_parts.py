"""EMP-023: images and documents of a message reach each provider in its own form, through its real SDK."""
import base64
import json
from types import SimpleNamespace

import pytest

from e2a_managed.codec import (UnsupportedContentError, messages_to_anthropic, messages_to_gemini, messages_to_openai_chat,
                               messages_to_openai_responses)
from e2a_managed.offline import offline_llm_service
from e2a_managed.providers.anthropic_aws.delegated_runtime import ClaudeManagedAgentsRuntime
from e2a_managed.providers.openai_azure.delegated_runtime import ResponsesAgentRuntime

from .conftest import PROFILES, SYSTEM

PNG, PDF = base64.b64encode(b"\x89PNG scan \xff\xfe").decode(), base64.b64encode(b"%PDF-1.7 page").decode()
TEXT = {"type": "text", "text": "What is the total?"}
IMAGE = {"type": "image", "media_type": "image/png", "data": PNG}
IMAGE_URL = {"type": "image", "media_type": "image/png", "url": "https://files.example.com/scan.png"}
DOCUMENT = {"type": "document", "media_type": "application/pdf", "data": PDF}
DOCUMENT_URL = {"type": "document", "media_type": "application/pdf", "url": "https://files.example.com/a.pdf"}

CLAUDE = {
    "text": TEXT,
    "image": {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": PNG}},
    "image_url": {"type": "image", "source": {"type": "url", "url": IMAGE_URL["url"]}},
    "document": {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": PDF}},
    "document_url": {"type": "document", "source": {"type": "url", "url": DOCUMENT_URL["url"]}},
}
RESPONSES = {
    "text": {"type": "input_text", "text": TEXT["text"]},
    "image": {"type": "input_image", "detail": "auto", "image_url": f"data:image/png;base64,{PNG}"},
    "image_url": {"type": "input_image", "detail": "auto", "image_url": IMAGE_URL["url"]},
    "document": {"type": "input_file", "filename": "document.pdf", "file_data": f"data:application/pdf;base64,{PDF}"},
    "document_url": {"type": "input_file", "file_url": DOCUMENT_URL["url"]},
}
GEMINI = {
    "text": {"text": TEXT["text"]},
    "image": {"inlineData": {"mimeType": "image/png", "data": PNG}},
    "image_url": {"fileData": {"mimeType": "image/png", "fileUri": IMAGE_URL["url"]}},
    "document": {"inlineData": {"mimeType": "application/pdf", "data": PDF}},
    "document_url": {"fileData": {"mimeType": "application/pdf", "fileUri": DOCUMENT_URL["url"]}},
}
CHAT = {
    "text": TEXT,
    "image": {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{PNG}"}},
    "image_url": {"type": "image_url", "image_url": {"url": IMAGE_URL["url"]}},
    "document": {"type": "file", "file": {"filename": "document.pdf", "file_data": f"data:application/pdf;base64,{PDF}"}},
}
GROK = {k: v for k, v in RESPONSES.items() if not k.startswith("document")}
WIRE = {"anthropic_bedrock": CLAUDE, "anthropic_claude_platform_aws": CLAUDE, "openai_azure": RESPONSES,
        "google_vertex": GEMINI, "gemini_api": GEMINI, "ogx_aws": CHAT,
        **dict.fromkeys(("grok_api", "grok_azure", "grok_bedrock", "grok_vertex"), GROK)}
PARTS = {"image": IMAGE, "image_url": IMAGE_URL, "document": DOCUMENT, "document_url": DOCUMENT_URL}


def user_content(body):
    if "contents" in body:
        # the Google SDK writes bytes in the url-safe alphabet and the inner names in snake case; the API takes both
        names = {"mime_type": "mimeType", "file_uri": "fileUri"}
        parts = [{k: v if k == "text" else {names.get(n, n): x for n, x in v.items()} for k, v in p.items()}
                 for p in body["contents"][-1]["parts"]]
        for part in parts:
            if "inlineData" in part:
                part["inlineData"]["data"] = base64.b64encode(base64.urlsafe_b64decode(part["inlineData"]["data"])).decode()
        return parts
    return (body.get("messages") or body.get("input"))[-1]["content"]


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("kind", PARTS)
async def test_an_image_or_document_is_sent_in_the_providers_own_form(profile, kind):
    svc, rt = offline_llm_service(profile, lambda m: "42 EUR")
    message = {"role": "user", "content": [TEXT, PARTS[kind]]}
    out = await svc.process_inference([SYSTEM, message], tenant_id="acme")
    if kind not in WIRE[profile]:                     # Chat Completions has no document by url, Grok none
        assert out["error_type"] == "UnsupportedContentError" and rt.requests == []
        return
    assert out["status"] == "SUCCESS", out
    expected = [WIRE[profile]["text"], WIRE[profile][kind]]
    assert user_content(rt.requests[-1]["body"]) == expected
    assert [c async for c in svc.process_inference_stream([SYSTEM, message], tenant_id="acme")] == ["42 EUR"]
    assert user_content(rt.requests[-1]["body"]) == expected


BAD = {
    "an unknown type": {"type": "video", "url": "https://v.example.com/a.mp4"},
    "a provider's own part": {"type": "image_url", "image_url": {"url": "https://files.example.com/a.png"}},
    "no type": {"text": "x"},
    "not a dict": "x",
    "a text part without text": {"type": "text"},
    "an unknown media type": {**IMAGE, "media_type": "image/tiff"},
    "no media type": {"type": "image", "data": PNG},
    "a text file": {"type": "document", "media_type": "text/plain", "data": PNG},
    "no source": {"type": "image", "media_type": "image/png"},
    "two sources": {**IMAGE, "url": IMAGE_URL["url"]},
    "bytes": {**IMAGE, "data": b"\x89PNG"},
    "no base64": {**IMAGE, "data": "secret text"},
    "a local file": {**IMAGE_URL, "url": "file:///etc/passwd"},
}


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("case", BAD)
async def test_a_part_without_a_form_is_a_typed_error_before_anything_is_sent(profile, case):
    svc, rt = offline_llm_service(profile, lambda m: "ok")
    messages = [{"role": "user", "content": [TEXT, BAD[case]]}]
    out = await svc.process_inference(messages, tenant_id="acme")
    assert out["status"] == "FAILED" and out["error_type"] == "UnsupportedContentError"
    assert out["error_kind"] == "deterministic" and "secret text" not in out["error"]
    with pytest.raises(UnsupportedContentError):
        [c async for c in svc.process_inference_stream(messages, tenant_id="acme")]
    assert rt.requests == []


CODECS = [messages_to_anthropic, messages_to_openai_responses, messages_to_openai_chat, messages_to_gemini]


@pytest.mark.parametrize("codec", CODECS)
def test_system_and_assistant_messages_take_text_parts_only(codec):
    def conversation(**content):
        return [{"role": "system", "content": content.get("system", "rules")}, {"role": "user", "content": "hi"},
                {"role": "assistant", "content": content.get("assistant", "hello there")}]
    split = [{"type": "text", "text": "hello "}, {"type": "text", "text": "there"}]
    assert codec(conversation(system=[{"type": "text", "text": "rules"}], assistant=split)) == codec(conversation())
    for role in ("system", "assistant"):
        with pytest.raises(UnsupportedContentError, match=f"a {role} message"):
            codec(conversation(**{role: [IMAGE]}))


def tool_turn(content):
    return [{"role": "user", "content": "read it"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "name": "scan", "arguments": {}}]},
            {"role": "tool", "tool_call_id": "c1", "content": content}]


def test_a_tool_can_answer_with_an_image_where_the_provider_takes_one():
    assert messages_to_anthropic(tool_turn([TEXT, IMAGE]))[1][-1]["content"][0]["content"] == [TEXT, CLAUDE["image"]]
    assert messages_to_openai_responses(tool_turn([TEXT, IMAGE]))[1][-1]["output"] == [RESPONSES["text"], RESPONSES["image"]]
    answer = messages_to_gemini(tool_turn([TEXT, IMAGE]))[1][-1]["parts"][0]["function_response"]
    assert answer["response"] == {"result": TEXT["text"]}
    assert answer["parts"] == [{"inline_data": {"mime_type": "image/png", "data": base64.b64decode(PNG)}}]
    with pytest.raises(UnsupportedContentError, match="text only"):
        messages_to_openai_chat(tool_turn([TEXT, IMAGE]))
    assert messages_to_openai_chat(tool_turn([TEXT]))[-1]["content"] == [TEXT]


@pytest.mark.parametrize("profile", ["anthropic_bedrock", "openai_azure", "google_vertex"])
async def test_an_image_from_a_tool_passes_the_real_sdk(profile):
    svc, rt = offline_llm_service(profile, lambda m: "ok")
    out = await svc.process_inference(tool_turn([TEXT, IMAGE]), tenant_id="acme")
    assert out["status"] == "SUCCESS" and "image/png" in json.dumps(rt.requests[-1]["body"])


@pytest.mark.parametrize("data", [[], [1, 2], [{"order_id": "ORD-1", "state": "SHIPPED"}], {"state": "SHIPPED"}, 7])
def test_data_that_a_tool_returned_is_sent_as_before(data):
    assert messages_to_anthropic(tool_turn(data))[1][-1]["content"][0]["content"] == str(data)
    assert messages_to_openai_responses(tool_turn(data))[1][-1]["output"] == str(data)
    assert messages_to_openai_chat(tool_turn(data))[-1]["content"] == str(data)
    assert messages_to_gemini(tool_turn(data))[1][-1]["parts"][0]["function_response"]["response"] == {"result": data}


@pytest.mark.parametrize("kind,limit", [(IMAGE, "image_token_estimate"), (DOCUMENT, "document_token_estimate")])
async def test_the_context_budget_does_not_count_base64_text(kind, limit):
    large = {**kind, "data": base64.b64encode(b"x" * 3_000_000).decode()}
    messages = [{"role": "user", "content": [TEXT, large]}]
    svc, rt = offline_llm_service("openai_azure", lambda m: "ok", context_budget=20_000)
    assert (await svc.process_inference(messages, tenant_id="acme"))["status"] == "SUCCESS"
    text_only = svc._estimate_tokens({"role": "user", "content": [TEXT]})
    assert svc._estimate_tokens(messages[0]) == text_only + {"image_token_estimate": 1600,
                                                             "document_token_estimate": 10_000}[limit]
    small, rt = offline_llm_service("openai_azure", lambda m: "ok", context_budget=20_000, **{limit: 20_000})
    out = await small.process_inference(messages, tenant_id="acme")
    assert "Context overflow" in out["error"] and rt.requests == []
    runtime = ResponsesAgentRuntime({limit: 5}, client=object())
    assert runtime._estimate_tokens(messages[0]) == text_only + 5


async def test_a_claude_managed_session_gets_the_image_too():
    sent = []

    class Stream:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def __aiter__(self):
            yield SimpleNamespace(type="session.status_idle", stop_reason=SimpleNamespace(type="end_turn"))

    async def send(session_id, events):
        sent.extend(events)

    async def create(**kw):
        return SimpleNamespace(id="sesn_1")
    client = SimpleNamespace(beta=SimpleNamespace(sessions=SimpleNamespace(
        create=create, events=SimpleNamespace(send=send, stream=lambda session_id: Stream()))))
    runtime = ClaudeManagedAgentsRuntime({}, client=client)
    out = await runtime.process_inference(
        [{"role": "system", "content": "ctx"}, {"role": "user", "content": "first"},
         {"role": "user", "content": [TEXT, IMAGE]}], tenant_id="acme")
    assert out["status"] == "SUCCESS"
    assert sent[0]["content"] == [{"type": "text", "text": "Context from the operator:\nctx\n\nfirst\n\nWhat is the total?"},
                                  CLAUDE["image"]]
    sent.clear()
    out = await runtime.process_inference([{"role": "user", "content": [BAD["an unknown type"]]}], tenant_id="acme")
    assert out["error_type"] == "UnsupportedContentError" and sent == []
