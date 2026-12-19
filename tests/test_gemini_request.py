"""Golden dictionaries for Vertex and Developer API Gemini requests.

Recorded against the pre-extraction hooks. Vertex-only keys are ``labels`` and
``cached_content``. ``cache_handle`` is not that cache name.
"""
import inspect
import json

from e2a_managed.managed_llm import ManagedLLMService
from e2a_managed.providers.google_gemini_api.llm_service import GeminiAPILLMService
from e2a_managed.providers.google_vertex.llm_service import VertexGeminiLLMService

USER = [{"role": "user", "content": "hello"}]
SYSTEM = [{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}]
TOOLS = [{"name": "get_order", "description": "One order", "parameters": {
    "type": "object", "properties": {"order_id": {"type": "string"}}, "required": ["order_id"]}}]
SCHEMA = {"type": "object", "properties": {"cause": {"type": "string"}}, "required": ["cause"]}


def _call(service, model, temperature, max_tokens, tools, stops, handle, kwargs, messages=None):
    return service._build_request(messages or USER, model, temperature, max_tokens, tools, stops, handle, {}, kwargs)


def _parameters(method):
    return [(item.name, item.kind) for item in inspect.signature(method).parameters.values()]


def test_hook_signatures_and_inheritance_stay_public():
    base = _parameters(ManagedLLMService._build_request)
    assert _parameters(VertexGeminiLLMService._build_request) == base
    assert _parameters(GeminiAPILLMService._build_request) == base
    assert GeminiAPILLMService.__mro__[1] is VertexGeminiLLMService
    assert VertexGeminiLLMService.__name__ == "VertexGeminiLLMService"
    assert GeminiAPILLMService.__name__ == "GeminiAPILLMService"


def test_plain_message_and_absent_optional_fields():
    vertex = _call(VertexGeminiLLMService({}), "gemini-3.8-flash", None, 128, None, None, None, {})
    api = _call(GeminiAPILLMService({}), "gemini-3.8-flash", None, 128, None, None, None, {})
    assert vertex == {
        "model": "gemini-3.8-flash",
        "contents": [{"role": "user", "parts": [{"text": "hello"}]}],
        "config": {"max_output_tokens": 128, "labels": {"e2a-tenant": "unknown"}},
    }
    assert api == {
        "model": "gemini-3.8-flash",
        "contents": [{"role": "user", "parts": [{"text": "hello"}]}],
        "config": {"max_output_tokens": 128},
    }
    assert tuple(vertex["config"]) == ("max_output_tokens", "labels")
    assert tuple(api["config"]) == ("max_output_tokens",)
    assert json.dumps(vertex, separators=(",", ":")) == (
        '{"model":"gemini-3.8-flash","contents":[{"role":"user","parts":[{"text":"hello"}]}],'
        '"config":{"max_output_tokens":128,"labels":{"e2a-tenant":"unknown"}}}'
    )


def test_system_tools_sampling_schema_stops_and_vertex_only_fields():
    kwargs = {
        "tenant_id": "X" * 70,
        "response_schema": SCHEMA,
        "cached_content": "caches/1",
    }
    vertex = _call(VertexGeminiLLMService({}), "gemini-3.8-flash", 0.2, 64.9, TOOLS, ["END"],
                   "ignored-handle", kwargs, SYSTEM)
    api = _call(GeminiAPILLMService({}), "gemini-3.8-flash", 0.2, 64.9, TOOLS, ["END"],
                "ignored-handle", kwargs, SYSTEM)
    assert vertex["config"]["max_output_tokens"] == 64 and isinstance(vertex["config"]["max_output_tokens"], int)
    assert vertex["config"]["temperature"] == 0.2
    assert vertex["config"]["system_instruction"] == "sys"
    assert vertex["contents"] == [{"role": "user", "parts": [{"text": "hi"}]}]
    assert vertex["config"]["tools"][0]["function_declarations"][0]["name"] == "get_order"
    assert vertex["config"]["stop_sequences"] == ["END"]
    assert vertex["config"]["response_mime_type"] == "application/json"
    assert vertex["config"]["response_json_schema"] == SCHEMA
    assert vertex["config"]["labels"] == {"e2a-tenant": ("x" * 63)}
    assert len(vertex["config"]["labels"]["e2a-tenant"]) == 63
    assert vertex["config"]["cached_content"] == "caches/1"
    assert "ignored-handle" not in json.dumps(vertex)
    assert "labels" not in api["config"] and "cached_content" not in api["config"]
    assert "ignored-handle" not in json.dumps(api)
    assert tuple(vertex["config"]) == (
        "max_output_tokens", "labels", "temperature", "system_instruction", "tools", "stop_sequences",
        "response_mime_type", "response_json_schema", "cached_content")
    assert tuple(api["config"]) == (
        "max_output_tokens", "temperature", "system_instruction", "tools", "stop_sequences",
        "response_mime_type", "response_json_schema")
    shared = {k: v for k, v in vertex["config"].items() if k not in ("labels", "cached_content")}
    assert api["config"] == shared


def test_temperature_zero_is_sent_and_blank_cache_is_not():
    zero = _call(VertexGeminiLLMService({}), "gemini-3.8-flash", 0, 32, None, [], None, {"tenant_id": "ACME"})
    assert zero["config"]["temperature"] == 0.0 and isinstance(zero["config"]["temperature"], float)
    assert zero["config"]["labels"] == {"e2a-tenant": "acme"}
    assert "stop_sequences" not in zero["config"]
    for blank in ("", 0, None, False):
        req = _call(VertexGeminiLLMService({}), "gemini-3.8-flash", None, 8, None, None, "handle",
                    {"cached_content": blank})
        assert "cached_content" not in req["config"]
        api = _call(GeminiAPILLMService({}), "gemini-3.8-flash", None, 8, None, None, "handle",
                    {"cached_content": "caches/1"})
        assert "cached_content" not in api["config"] and "labels" not in api["config"]


def test_thinking_budget_level_and_models_without_thinking_control():
    vertex = VertexGeminiLLMService({})
    budget = _call(vertex, "gemini-2.5-flash", None, 8, None, None, None, {"reasoning_effort": "high"})
    level = _call(vertex, "gemini-3.8-flash", None, 8, None, None, None, {"reasoning_effort": "high"})
    none = _call(vertex, "gemma-4-26b-a4b-it", None, 8, None, None, None, {"reasoning_effort": "high"})
    assert budget["config"]["thinking_config"] == {"thinking_budget": 24576}
    assert "thinking_level" not in budget["config"]["thinking_config"]
    assert level["config"]["thinking_config"] == {"thinking_level": "HIGH"}
    assert "thinking_config" not in none["config"]
    api = _call(GeminiAPILLMService({}), "gemini-2.5-flash", None, 8, None, None, "handle",
                {"reasoning_effort": "minimal", "cached_content": "caches/1", "tenant_id": "Acme"})
    assert api["config"]["thinking_config"] == {"thinking_budget": 0}
    assert "labels" not in api["config"] and "cached_content" not in api["config"]


def test_subclass_param_and_effort_overrides_still_apply():
    class Lower(VertexGeminiLLMService):
        def _effort(self, effort):
            return "minimal" if effort == "high" else effort

    class Forced(GeminiAPILLMService):
        def _param(self, key, config, kwargs):
            if key == "reasoning_effort":
                return "max"
            return super()._param(key, config, kwargs)

    lowered = _call(Lower({}), "gemini-3.8-flash", None, 8, None, None, None, {"reasoning_effort": "high"})
    forced = _call(Forced({}), "gemini-3-pro-preview", None, 8, None, None, None, {})
    assert lowered["config"]["thinking_config"] == {"thinking_level": "LOW"}
    assert forced["config"]["thinking_config"] == {"thinking_level": "HIGH"}
    assert "labels" not in forced["config"]


def _pre_refactor_vertex(service, messages, model_id, temperature, max_tokens, tools, stop_sequences, kwargs):
    """The Vertex body before the shared builder: convert, then resolve the hooks."""
    from e2a_managed.codec import messages_to_gemini, tools_to_gemini
    from e2a_managed.providers.google_vertex.llm_service import _BUDGET, _NO_THINKING_CONTROL, thinking_level

    system, contents = messages_to_gemini(messages)
    cfg = {"max_output_tokens": int(max_tokens),
           "labels": {"e2a-tenant": str(kwargs.get("tenant_id", "unknown")).lower()[:63]}}
    if temperature is not None:
        cfg["temperature"] = float(temperature)
    if system:
        cfg["system_instruction"] = system
    if tools:
        cfg["tools"] = tools_to_gemini(tools)
    if stop_sequences:
        cfg["stop_sequences"] = stop_sequences
    effort = service._effort(service._param("reasoning_effort", {}, kwargs))
    if effort and not model_id.startswith(_NO_THINKING_CONTROL):
        cfg["thinking_config"] = ({"thinking_budget": _BUDGET.get(effort, 8192)} if model_id.startswith("gemini-2")
                                  else {"thinking_level": thinking_level(model_id, effort)})
    if kwargs.get("response_schema"):
        cfg["response_mime_type"] = "application/json"
        cfg["response_json_schema"] = kwargs["response_schema"]
    if kwargs.get("cached_content"):
        cfg["cached_content"] = kwargs["cached_content"]
    return {"model": model_id, "contents": contents, "config": cfg}


def test_valid_requests_match_the_pre_refactor_vertex_body():
    service = VertexGeminiLLMService({})
    cases = [
        ("gemini-3.8-flash", None, 128, None, None, {}),
        ("gemini-2.5-flash", 0.2, 64, TOOLS, ["END"],
         {"reasoning_effort": "high", "tenant_id": "ACME", "cached_content": "caches/1", "response_schema": SCHEMA}),
        ("gemma-4-26b-a4b-it", 0, 8, None, [], {"reasoning_effort": "max"}),
    ]
    for model, temperature, max_tokens, tools, stops, kwargs in cases:
        current = _call(service, model, temperature, max_tokens, tools, stops, "ignored", kwargs, SYSTEM)
        previous = _pre_refactor_vertex(service, SYSTEM, model, temperature, max_tokens, tools, stops, dict(kwargs))
        assert current == previous
        api = _call(GeminiAPILLMService({}), model, temperature, max_tokens, tools, stops, "ignored", kwargs, SYSTEM)
        stripped = {k: v for k, v in previous["config"].items() if k not in ("labels", "cached_content")}
        assert api["config"] == stripped


def test_hooks_run_before_message_conversion():
    order = []

    class Recording(VertexGeminiLLMService):
        def _param(self, key, config, kwargs):
            order.append(("param", key))
            return "high" if key == "reasoning_effort" else super()._param(key, config, kwargs)

        def _effort(self, effort):
            order.append(("effort", effort))
            return effort

    import e2a_managed.providers.google_vertex.llm_service as vertex

    def spy(messages):
        order.append(("messages", messages))
        return original(messages)

    original = vertex.messages_to_gemini
    vertex.messages_to_gemini = spy
    try:
        _call(Recording({}), "gemini-3.8-flash", None, 8, None, None, None, {})
    finally:
        vertex.messages_to_gemini = original
    assert [step[0] for step in order] == ["param", "effort", "messages"]


def test_a_hook_exception_precedes_malformed_message_conversion():
    class Broken(GeminiAPILLMService):
        def _param(self, key, config, kwargs):
            if key == "reasoning_effort":
                raise ValueError("bad effort")
            return super()._param(key, config, kwargs)

    try:
        Broken({})._build_request(None, "gemini-3.8-flash", "not-a-float", 8, None, None, None, {}, {})
    except ValueError as exc:
        assert str(exc) == "bad effort"
    else:
        raise AssertionError("hook exception did not win")


def test_a_param_override_can_still_supply_vertex_fields():
    class Supplies(VertexGeminiLLMService):
        def _param(self, key, config, kwargs):
            if key == "reasoning_effort":
                kwargs["cached_content"] = "caches/from-hook"
                kwargs["response_schema"] = SCHEMA
            return super()._param(key, config, kwargs)

    request = _call(Supplies({}), "gemini-3.8-flash", None, 8, None, None, None, {})
    assert request["config"]["cached_content"] == "caches/from-hook"
    assert request["config"]["response_json_schema"] == SCHEMA
    api = _call(type("ApiSupplies", (GeminiAPILLMService, Supplies), {})({}),
                "gemini-3.8-flash", None, 8, None, None, None, {})
    assert "cached_content" not in api["config"] and "labels" not in api["config"]

