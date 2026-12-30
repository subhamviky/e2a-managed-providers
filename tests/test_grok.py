"""Grok on its four routes: what differs from the OpenAI models on the same Responses wire. Offline, through the
real OpenAI SDK on a replayed wire; no call to a provider was made."""
import json
from types import SimpleNamespace

import httpx2
import pytest

from e2a_managed import bindings_from_profile
from e2a_managed.codec import messages_to_openai_responses, openai_responses_to_result
from e2a_managed.lifecycle import check_models, check_profile
from e2a_managed.offline import _import_cls, offline_llm_service
from e2a_managed.providers.spacexsi_grok import llm_service as grok
from e2a_managed.providers.spacexsi_grok.delegated_runtime import FoundryGrokAgentRuntime, GrokAgentRuntime

from .conftest import SYSTEM, USER
from .test_delegated_runtimes import SCHEMA, ReadOrder

ROUTES = {"grok_api": ("https://api.grok.com/v1/responses", "grok-4.7", "xhigh"),
          "grok_azure": ("https://offline-replay.services.ai.azure.com/openai/v1/responses", "grok-4.7", "high"),
          "grok_bedrock": ("https://bedrock-runtime.us-east-1.amazonaws.com/openai/v1/responses", "us.xai.grok-4.7", "xhigh"),
          "grok_vertex": ("https://aiplatform.googleapis.com/v1/projects/offline-replay/locations/global/endpoints/openapi"
                          "/responses", "xai/grok-4.7", None)}
SERVER = {"name": "o2c", "url": "https://o2c.example.com/mcp", "allowed_tools": ["get_order"]}
REASONING = {"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "opaque"}


async def sent(profile, **config):
    svc, rt = offline_llm_service(profile, lambda m: "ok", **config)
    out = await svc.process_inference([SYSTEM, USER], tenant_id="acme")
    assert out["status"] == "SUCCESS", out
    return rt.requests[-1]


@pytest.mark.parametrize("profile", ROUTES)
async def test_each_route_sends_the_request_of_its_endpoint(profile):
    url, model, highest = ROUTES[profile]
    request = await sent(profile, reasoning_effort="max")
    body = request["body"]
    assert request["url"] == url and body["model"] == model
    assert body["store"] is False and body["include"] == ["reasoning.encrypted_content"]
    assert body.get("reasoning") == ({"effort": highest} if highest else None)
    assert "stop" not in body and "metadata" not in body and "temperature" not in body


async def test_bedrock_requests_are_signed_for_the_bedrock_service():
    headers = (await sent("grok_bedrock"))["headers"]
    assert headers["authorization"].startswith("AWS4-HMAC-SHA256") and "/us-east-1/bedrock/aws4_request" in headers["authorization"]


@pytest.mark.parametrize("model,effort,highest,expected", [
    ("grok-4.7", "max", "xhigh", "xhigh"), ("us.xai.grok-4.6", "max", "xhigh", "xhigh"), ("grok-4.7", "minimal", "xhigh", "low"),
    ("grok-4.5", "max", "xhigh", "high"), ("xai.grok-4.3", "high", "xhigh", "medium"), ("grok-4.7", "max", "high", "high"),
    ("grok-4.7", "medium", "xhigh", "medium"), ("grok-4.7", None, "xhigh", None)])
def test_an_effort_becomes_a_level_that_the_model_takes(model, effort, highest, expected):
    assert grok.grok_effort(effort, model, highest) == expected


async def test_without_an_effort_the_reasoning_is_still_asked_for():
    body = (await sent("grok_api", reasoning_effort=None))["body"]
    assert "reasoning" not in body and body["include"] == ["reasoning.encrypted_content"]
    assert "include" not in (await sent("grok_api", openai_store_responses=True))["body"]


async def test_vertex_drops_the_effort_and_says_so():
    svc, rt = offline_llm_service("grok_vertex", lambda m: "ok")
    log = []
    await svc.process_inference([USER], tenant_id="acme", reasoning_effort="high", message_log=log)
    assert "reasoning" not in rt.requests[-1]["body"]
    assert any(e.get("event") == "param_dropped" and e.get("param") == "reasoning_effort" for e in log)


# ------------------------------------------------------------------ reasoning stays with its provider
def response(*output):
    return {"status": "completed", "model": "m", "output": list(output)}


def test_encrypted_reasoning_goes_back_only_to_the_provider_that_made_it():
    call = {"type": "function_call", "call_id": "c1", "name": "get_order", "arguments": "{}"}
    for maker, other in (("grok", "openai"), ("openai", "grok")):
        calls = openai_responses_to_result(response(REASONING, call), provider=maker)["tool_calls"]
        history = [{"role": "assistant", "content": "", "tool_calls": calls}]
        assert [i["type"] for i in messages_to_openai_responses(history, maker)[1]] == ["reasoning", "function_call"]
        assert [i["type"] for i in messages_to_openai_responses(history, other)[1]] == ["function_call"]


# ------------------------------------------------------------------ remote MCP servers
async def test_only_the_grok_api_gets_remote_mcp_tools_and_no_approval_field():
    assert (await sent("grok_api", mcp_servers=[SERVER]))["body"]["tools"] == [
        {"type": "mcp", "server_label": "o2c", "server_url": SERVER["url"], "allowed_tools": ["get_order"]}]
    for profile in ("grok_azure", "grok_bedrock", "grok_vertex"):
        assert "tools" not in (await sent(profile, mcp_servers=[SERVER]))["body"]


@pytest.mark.parametrize("change,words", [({"require_approval": "always"}, "does not support"), ({"allowed_tools": []}, "allowed_tools")])
async def test_a_server_that_needs_an_approval_or_names_no_tools_is_refused(change, words):
    svc, rt = offline_llm_service("grok_api", lambda m: "ok", mcp_servers=[{**SERVER, **change}])
    out = await svc.process_inference([USER], tenant_id="acme")
    assert out["status"] == "FAILED" and "'o2c'" in out["error"] and words in out["error"] and rt.requests == []


# ------------------------------------------------------------------ errors: {"code": ..., "error": "<text>"}
def failing(monkeypatch, status, body, headers=None, profile="grok_api"):
    svc, _ = offline_llm_service(profile, lambda m: "ok")
    calls = []

    def handler(request):
        calls.append(request)
        return httpx2.Response(status, json=body, headers=headers or {})
    client = svc._client.with_options(http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)))
    svc._client = client
    return svc, calls


@pytest.mark.parametrize("status,body,kind", [
    (429, {"code": "slow_down", "error": "ramping too fast"}, "throttled"),
    (400, {"code": "invalid-argument", "error": "Incorrect API key provided"}, "deterministic"),
    (403, {"code": "permission-denied", "error": "blocked"}, "auth")])
async def test_an_error_of_the_grok_api_has_its_class(status, body, kind, monkeypatch):
    svc, calls = failing(monkeypatch, status, body)
    out = await svc.process_inference([USER], tenant_id="acme")
    assert out["status"] == "FAILED" and out["error_kind"] == kind
    assert len(calls) == (1 if kind != "throttled" else 3)       # E2A repeats a throttled call, and only that


async def test_an_unknown_limit_code_is_logged_from_the_raw_body(monkeypatch, caplog):
    svc, _ = failing(monkeypatch, 429, {"code": "credits-spent-test", "error": "no credits"})
    with caplog.at_level("WARNING", logger="e2a.managed"):
        await svc.process_inference([USER], tenant_id="acme")
    assert "grok answered HTTP 429 with the unknown code 'credits-spent-test'" in caplog.text


def test_an_error_without_a_json_answer_has_no_code():
    assert grok.grok_error_code(RuntimeError("x")) is None

    def broken():
        raise ValueError("no JSON")
    error = RuntimeError("x")
    error.response = SimpleNamespace(json=broken)
    assert grok.grok_error_code(error) is None


async def test_the_content_filter_of_foundry_is_a_refusal():
    svc, _ = offline_llm_service("grok_azure", lambda m: {"error_status": 400, "error_code": "content_filter"})
    out = await svc.process_inference([USER], tenant_id="acme")
    assert out["status"] == "REFUSED" and out["refusal"]["category"] == "content_filter"


# ------------------------------------------------------------------ clients
def build(profile, **config):
    b = bindings_from_profile(profile)
    svc = _import_cls(b.profile.bindings["llm_service"])({**b.profile.config, **config})
    return svc._sdk_client({}, {})


def test_the_grok_api_client_never_falls_back_to_another_key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "openai-key")
    with pytest.raises(ValueError, match="XAI_API_KEY"):
        build("grok_api")
    monkeypatch.setenv("XAI_API_KEY", "grok-key")
    client = build("grok_api", grok_api_base_url="https://us.api.grok.com/v1/")
    assert client.api_key == "grok-key" and str(client.base_url) == "https://us.api.grok.com/v1/" and client.max_retries == 0


def test_the_bedrock_client_uses_the_region_of_the_profile():
    client = build("grok_bedrock", aws_region="us-west-2")
    assert str(client.base_url) == "https://bedrock-runtime.us-west-2.amazonaws.com/openai/v1/" and client.max_retries == 0


def test_foundry_uses_the_scope_that_microsoft_documents_for_grok(monkeypatch):
    seen = []
    from azure.identity import aio
    monkeypatch.setattr(aio, "get_bearer_token_provider", lambda credential, scope: seen.append(scope) or (lambda: "t"))
    client = build("grok_azure", azure_openai_endpoint="https://r.services.ai.azure.com")
    assert str(client.base_url) == "https://r.services.ai.azure.com/openai/v1/"
    build("openai_azure", azure_openai_endpoint="https://r.openai.azure.com")
    assert seen == ["https://ai.azure.com/.default", "https://cognitiveservices.azure.com/.default"]


async def test_the_google_client_renews_its_token_only_when_it_is_no_longer_valid(monkeypatch):
    import google.auth

    class Credentials:
        valid, token, renewed = False, None, 0

        def refresh(self, request):
            self.renewed += 1
            self.valid, self.token = True, f"token-{self.renewed}"
    credentials = Credentials()
    monkeypatch.setattr(google.auth, "default", lambda scopes: (credentials, "p"))
    provider = grok.AdcTokenProvider()
    assert [await provider(), await provider()] == ["token-1", "token-1"]
    credentials.valid = False
    assert await provider() == "token-2"
    with pytest.raises(ValueError, match="GOOGLE_CLOUD_PROJECT"):
        build("grok_vertex")
    client = build("grok_vertex", gcp_project="p1")
    assert str(client.base_url) == "https://aiplatform.googleapis.com/v1/projects/p1/locations/global/endpoints/openapi/"


# ------------------------------------------------------------------ the delegated agent
@pytest.mark.parametrize("runtime,effort,tools", [(GrokAgentRuntime, "xhigh", 1), (FoundryGrokAgentRuntime, "high", 0)])
async def test_the_delegated_agent_sends_no_metadata_and_keeps_its_reasoning(runtime, effort, tools):
    answers = [response(REASONING, {"type": "function_call", "call_id": "c1", "name": "get_order",
                                   "arguments": json.dumps({"order_id": "ORD-7"})}),
               response({"type": "message", "content": [{"type": "output_text", "text": "shipped"}]})]
    requests = []

    async def create(**request):
        requests.append(json.loads(json.dumps(request)))
        return answers[len(requests) - 1]

    rt = runtime({"model_id": "grok-4.7", "reasoning_effort": "max", "mcp_servers": [SERVER]},
                 client=SimpleNamespace(responses=SimpleNamespace(create=create)), tools={"get_order": (ReadOrder(), SCHEMA)})
    out = await rt.process_inference([USER], tenant_id="acme")
    assert out["text"] == "shipped", out
    assert all("metadata" not in r and r["store"] is False and r["include"] == ["reasoning.encrypted_content"]
               and r["reasoning"] == {"effort": effort} for r in requests)
    assert [t for t in requests[0]["tools"] if t["type"] == "mcp"] == [
        {"type": "mcp", "server_label": "o2c", "server_url": SERVER["url"], "allowed_tools": ["get_order"]}][:tools]
    assert [i.get("type") for i in requests[1]["input"][1:]] == ["reasoning", "function_call", "function_call_output"]


# ------------------------------------------------------------------ landing zone and lifecycle
def test_the_azure_landing_zone_gets_a_grok_deployment(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_MODEL_ID", "chat")
    monkeypatch.setenv("GROK_FOUNDRY_MODEL", "grok-4.7")
    b = bindings_from_profile("grok_azure")
    manifest = type(b.infra_provisioner)(b.config(), out_dir=tmp_path).provision_landing_zone(
        "acme", "POOL", "HIGH", config=b.profile.config)
    written = json.loads((tmp_path / "acme.auto.tfvars.json").read_text())
    assert {k: v for k, v in written.items() if k.startswith("chat_")} == {
        "chat_deployment": "chat", "chat_model": "grok-4.7", "chat_model_format": "xAI", "chat_model_version": "1"}
    assert "Cognitive Services OpenAI User" not in manifest["topology_maps"]["iam_governance"]["tier2"]


def test_the_retirement_dates_of_grok_name_their_own_source_and_day():
    [bedrock] = [f for f in check_profile("grok_bedrock") if f["key"] == "model_id"]
    assert bedrock["retires"] == "2027-09-28" and bedrock["checked"] == "2026-12-30" and "Grok 4.7" in bedrock["source"]
    [foundry] = check_models("foundry", {"model_id": "grok-4.7"})
    assert foundry["retires"] == "2027-10-05" and foundry["source"].startswith("Microsoft Learn")
