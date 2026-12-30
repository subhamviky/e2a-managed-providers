"""One tenant's key, region or endpoint is never used for another tenant's call."""
from types import SimpleNamespace

import pytest
from e2a import resolve_config

from e2a_managed.bindings import bindings_from_profile
from e2a_managed.clouds.aws.bedrock import AgentCoreRuntime
from e2a_managed.managed_llm import ClientCache
from e2a_managed.offline import _import_cls, encode_gemini
from e2a_managed.providers.anthropic_aws.delegated_runtime import ClaudeManagedAgentsRuntime
from e2a_managed.providers.google_gemini_api.llm_service import GeminiAPILLMService
from e2a_managed.providers.ogx.llm_service import OGXResponsesRuntime
from e2a_managed.providers.openai_azure.delegated_runtime import ResponsesAgentRuntime

from .conftest import USER


def recording(cls):
    """`cls` with a client that answers in the name of the connection it was built with."""
    class Recording(cls):
        built = 0

        def _build_client(self, config, kwargs):
            type(self).built += 1
            key = resolve_config("gemini_api_key", config, kwargs)

            async def generate_content(**request):
                return encode_gemini({}, {"text": f"answered with {key}", "tool_calls": []}, [USER])
            return SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=generate_content)))

        def _parse(self, response):
            return {"text": response["candidates"][0]["content"]["parts"][0]["text"], "metadata": {}}
    return Recording


async def test_each_call_uses_its_own_key_and_equal_ones_share_a_client():
    svc = recording(GeminiAPILLMService)({"gemini_api_key": "KEY-PROFILE", "max_rpm": 600})
    texts = []
    for key in ({"gemini_api_key": "KEY-A"}, {"gemini_api_key": "KEY-B"}, {}, {"gemini_api_key": "KEY-A"}):
        texts.append((await svc.process_inference([USER], tenant_id="acme", **key))["text"])
    by_config = await svc.process_inference([USER], {"gemini_api_key": "KEY-C"}, tenant_id="acme")
    assert texts == [f"answered with KEY-{k}" for k in ("A", "B", "PROFILE", "A")]
    assert by_config["text"] == "answered with KEY-C" and svc.built == 4


@pytest.mark.parametrize("profile,values", [
    ("anthropic_bedrock", {"aws_region": "eu-west-1"}),
    ("anthropic_claude_platform_aws", {"anthropic_aws_workspace_id": "w2"}),
    ("openai_azure", {"azure_openai_api_key": "k2"}), ("openai_azure", {"azure_openai_endpoint": "https://two"}),
    ("google_vertex", {"gcp_project": "p2"}), ("google_vertex", {"gcp_location": "global"}),
    ("gemini_api", {"gemini_api_key": "k2"}), ("ogx_aws", {"ogx_api_key": "k2"}), ("ogx_aws", {"ogx_url": "http://two"}),
    ("grok_api", {"grok_api_key": "k2"}), ("grok_api", {"grok_api_base_url": "https://us.api.grok.com/v1"}),
    ("grok_azure", {"azure_openai_endpoint": "https://two"}), ("grok_bedrock", {"aws_region": "us-west-2"}),
    ("grok_vertex", {"gcp_project": "p2"}), ("grok_vertex", {"grok_vertex_location": "us"}),
    ("ogx_aws", {"llm_sdk_timeout": 5}), ("openai_azure", {"llm_sdk_max_retries": 1}),
])
def test_every_connection_value_selects_its_own_client(profile, values, monkeypatch):
    cls = _import_cls(bindings_from_profile(profile).profile.bindings["llm_service"])
    monkeypatch.setattr(cls, "_build_client", lambda self, config, kwargs: object())
    svc = cls({})
    assert svc._sdk_client({}, values) is not svc._sdk_client({}, {})
    assert svc._sdk_client({}, values) is svc._sdk_client(values, {}) is svc._sdk_client({}, {**values, "top_k": 3})


@pytest.mark.parametrize("cls,values", [
    (ResponsesAgentRuntime, {"azure_openai_api_key": "k2"}), (OGXResponsesRuntime, {"ogx_api_key": "k2"}),
    (ClaudeManagedAgentsRuntime, {"anthropic_aws_workspace_id": "w2"}), (AgentCoreRuntime, {"aws_region": "eu-west-1"}),
])
def test_the_delegated_runtimes_separate_connections_too(cls, values, monkeypatch):
    monkeypatch.setattr(cls, "_build_client", lambda self, config, kwargs: object())
    rt = cls({})
    assert rt._client_for({}, values) is not rt._client_for({}, {})
    assert rt._client_for({}, values) is rt._client_for(values, {})
    injected = object()
    assert cls({}, client=injected)._client_for({}, values) is injected


def test_the_agentcore_client_is_built_for_the_region_of_the_call():
    assert AgentCoreRuntime({})._client_for({"aws_region": "us-east-1"}, {"aws_region": "eu-west-1"}) \
        .meta.region_name == "eu-west-1"


def test_the_number_of_clients_is_limited():
    cache = ClientCache(limit=2)
    first = cache.get("a", object)
    second = cache.get("b", object)
    assert cache.get("a", object) is first                          # used again: the other one is older
    cache.get("c", object)
    assert cache.get("a", object) is first and cache.get("b", object) is not second
