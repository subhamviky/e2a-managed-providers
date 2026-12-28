"""Managed agent runtimes stay inside the E2A agent lifecycle and may only read."""
import asyncio
import json
from types import SimpleNamespace

import pytest
from e2a import BaseAgent, BaseToolService

from e2a_managed.delegated import MaterialToolRefused
from e2a_managed.offline import ReplayTransport, error_response, offline_client
from e2a_managed.providers.anthropic_aws.delegated_runtime import ClaudeManagedAgentsRuntime
from e2a_managed.providers.ogx.llm_service import OGXResponsesRuntime
from e2a_managed.providers.openai_azure.delegated_runtime import ResponsesAgentRuntime

SCHEMA = {"description": "One order", "parameters": {"type": "object", "properties": {"order_id": {"type": "string"}}}}


class ReadOrder(BaseToolService):
    material = False

    def __init__(self):
        self.calls = []

    def _build_payload(self, payload, config=None, **kwargs):
        return payload

    def _validate_input(self, payload, config=None, **kwargs):
        return "order_id" in payload

    def _get_endpoint(self, config=None, tenant_id=None, **kwargs):
        return "mem://orders"

    async def _send_request(self, endpoint, body, token=None, timeout=None, config=None, **kwargs):
        self.calls.append((kwargs.get("tenant_id"), body))
        return {"status": 200, "physical_success": True, "order": {"id": body["order_id"], "state": "SHIPPED"}}


class PlaceOrder(ReadOrder):
    material = True


def test_a_material_tool_can_never_be_given_to_a_runtime():
    with pytest.raises(MaterialToolRefused):
        ResponsesAgentRuntime({}, tools={"place_order": (PlaceOrder(), SCHEMA)})


async def test_responses_runtime_answers_function_calls_host_side_with_the_tenant():
    def responder(messages):
        if messages[-1]["role"] == "tool":
            state = json.loads(messages[-1]["content"])["order"]["state"]
            return f"ORD-7 is {state}."
        return {"text": "", "tool_calls": [{"id": "c1", "name": "get_order", "arguments": {"order_id": "ORD-7"}}]}
    rt = ReplayTransport("openai_responses", responder)
    tool = ReadOrder()
    runtime = ResponsesAgentRuntime({"delegated_runtime_id": "gpt-5", "delegated_max_turns": 3},
                                    client=offline_client("openai", rt), tools={"get_order": (tool, SCHEMA)})
    out = await runtime.process_inference([{"role": "system", "content": "You help."},
                                           {"role": "user", "content": "Where is ORD-7?"}], tenant_id="acme")
    assert out["text"] == "ORD-7 is SHIPPED."
    assert tool.calls == [("acme", {"order_id": "ORD-7"})]
    assert rt.requests[0]["body"]["tools"][0]["name"] == "get_order" and rt.requests[0]["body"]["store"] is False


async def test_runtime_tool_budget_is_enforced():
    rt = ReplayTransport("openai_responses", lambda m: {"text": "", "tool_calls": [
        {"id": f"c{len(m)}", "name": "get_order", "arguments": {"order_id": "X"}}]})
    runtime = ResponsesAgentRuntime({"delegated_runtime_id": "gpt-5", "delegated_max_turns": 2},
                                    client=offline_client("openai", rt), tools={"get_order": (ReadOrder(), SCHEMA)})
    out = await runtime.process_inference([{"role": "user", "content": "loop"}], tenant_id="acme")
    assert out["status"] == "FAILED" and out["error_type"] == "DelegatedTurnLimit"


async def test_a_spend_limit_is_not_retried_by_the_delegated_runtimes_either():
    """EMP-024"""
    rt = ReplayTransport("openai_responses", lambda m: {"error_status": 429, "error_code": "api_key_spend_limit_exceeded"})
    runtime = ResponsesAgentRuntime({"delegated_runtime_id": "gpt-5"}, client=offline_client("openai", rt))
    out = await runtime.process_inference([{"role": "user", "content": "x"}], tenant_id="acme")
    assert out["error_kind"] == "deterministic" and len(rt.requests) == 1

    rt = ReplayTransport("anthropic", lambda m: {})
    rt._handle = lambda *a: rt.requests.append(a) or error_response(
        {"error_status": 429, "error_code": "enforced_spend_limit_reached"})
    runtime = ClaudeManagedAgentsRuntime({"delegated_runtime_id": "a", "delegated_runtime_environment": "e"},
                                         client=offline_client("anthropic", rt, {"platform": "claude_platform_aws"}))
    out = await runtime.process_inference([{"role": "user", "content": "x"}], tenant_id="acme")
    assert out["error_kind"] == "deterministic" and len(rt.requests) == 1


@pytest.mark.parametrize("cls,provider", [(ResponsesAgentRuntime, "openai"), (OGXResponsesRuntime, "ogx")])
async def test_a_runtime_refuses_an_mcp_server_without_a_list_of_tools(cls, provider):
    """EMP-051"""
    server = {"name": "o2c-tools", "url": "https://o2c.example.com/mcp"}
    for listed in (False, True):
        rt = ReplayTransport("openai_responses", lambda m: "ok")
        servers = [{**server, "allowed_tools": ["get_order"]}] if listed else [server]
        out = await cls({"delegated_runtime_id": "m", "mcp_servers": servers}, client=offline_client(provider, rt)) \
            .process_inference([{"role": "user", "content": "x"}], tenant_id="acme")
        if listed:
            assert rt.requests[0]["body"]["tools"][0]["allowed_tools"] == ["get_order"]
        else:
            assert "'o2c-tools'" in out["error"] and out["error_kind"] == "deterministic" and rt.requests == []


class FakeSessions:
    """Duck-typed async Managed Agents session API: emits a custom tool call, then the answer."""

    def __init__(self):
        self.sent, self.created = [], []
        self.events = SimpleNamespace(stream=self._stream, send=self._send)

    async def create(self, **kw):
        self.created.append(kw)
        return SimpleNamespace(id="sesn_1")

    async def _send(self, session_id, events):
        self.sent.extend(events)

    def _stream(self, session_id):
        sessions = self

        class Stream:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            def __aiter__(self):
                async def gen():
                    yield SimpleNamespace(type="agent.custom_tool_use", id="sevt_1", name="get_order",
                                          input={"order_id": "ORD-9"})
                    yield SimpleNamespace(type="session.status_idle",
                                          stop_reason=SimpleNamespace(type="requires_action"))
                    result = json.loads(sessions.sent[-1]["content"][0]["text"])
                    yield SimpleNamespace(type="agent.message",
                                          content=[SimpleNamespace(type="text", text=f"ORD-9: {result['order']['state']}")])
                    yield SimpleNamespace(type="span.model_request_end",
                                          model_usage=SimpleNamespace(input_tokens=20, output_tokens=4))
                    yield SimpleNamespace(type="session.status_idle", stop_reason=SimpleNamespace(type="end_turn"))
                return gen()
        return Stream()


async def test_claude_managed_agents_runtime_round_trip():
    sessions = FakeSessions()
    client = SimpleNamespace(beta=SimpleNamespace(sessions=sessions))
    tool = ReadOrder()
    runtime = ClaudeManagedAgentsRuntime({"delegated_runtime_id": "agent_01", "delegated_runtime_environment": "env_01"},
                                         client=client, tools={"get_order": (tool, SCHEMA)})
    out = await runtime.process_inference([{"role": "system", "content": "ctx"},
                                           {"role": "user", "content": "ORD-9?"}], tenant_id="acme")
    assert out["text"] == "ORD-9: SHIPPED" and out["tokens_used"] == 24
    assert sessions.created[0]["agent"] == "agent_01" and sessions.created[0]["metadata"]["tenant_id"] == "acme"
    assert sessions.sent[0]["type"] == "user.message"
    assert sessions.sent[1]["type"] == "user.custom_tool_result" and sessions.sent[1]["custom_tool_use_id"] == "sevt_1"
    assert tool.calls == [("acme", {"order_id": "ORD-9"})]


def test_a_scope_binds_the_runtime_to_one_agent_and_the_full_lifecycle_runs():
    """E2A v1.6.1 scopes replace DelegatedAgent: the runtime is this agent's llm_service only."""
    class Advisor(BaseAgent):
        agent_name = "Advisor"

        def _build_messages(self, state, ctx):
            return [{"role": "system", "content": "advisor"}, {"role": "user", "content": state["query"]}]

        def _evaluate_output(self, response, state, ctx):
            return 1.0 if "SHIPPED" in response.get("text", "") else 0.0

        def _fallback(self, state, ctx):
            return {"text": "fallback"}

        def _handle_error(self, error, state, ctx):
            state["error"] = str(error)

    def responder(messages):
        if messages[-1]["role"] == "tool":
            return "It is SHIPPED."
        return {"text": "", "tool_calls": [{"id": "c1", "name": "get_order", "arguments": {"order_id": "ORD-1"}}]}
    rt = ReplayTransport("openai_responses", responder)
    runtime = ResponsesAgentRuntime({"delegated_runtime_id": "gpt-5"}, client=offline_client("openai", rt),
                                    tools={"get_order": (ReadOrder(), SCHEMA)})
    config = {"llm_service": object(), "scopes": {"agent:Advisor": {"llm_service": runtime}}}
    state = Advisor().run({"query": "Where is ORD-1?"}, config, tenant_id="acme")
    assert state["evaluation"] == "ACCEPTED" and state["response"]["text"] == "It is SHIPPED."


class ScriptedSessions(FakeSessions):
    """Emits the given events, then stays open like a session that is still at work. `on_interrupt` runs
    when the interrupt is sent."""

    def __init__(self, events, then=None, on_interrupt=None):
        super().__init__()
        self.script, self.then, self.on_interrupt = events, then or asyncio.Event().wait, on_interrupt

    async def _send(self, session_id, events):
        await super()._send(session_id, events)
        if events[0]["type"] == "user.interrupt" and self.on_interrupt:
            await self.on_interrupt()

    def _stream(self, session_id):
        sessions = self

        class Stream:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def __aiter__(self):
                for event in sessions.script:
                    yield event
                await sessions.then()
        return Stream()


def managed(sessions, **config):
    return ClaudeManagedAgentsRuntime({"delegated_runtime_id": "a", "delegated_runtime_environment": "e", **config},
                                      client=SimpleNamespace(beta=SimpleNamespace(sessions=sessions)),
                                      tools={"get_order": (ReadOrder(), SCHEMA)})


def tool_use(n):
    return SimpleNamespace(type="agent.custom_tool_use", id=f"sevt_{n}", name="get_order", input={"order_id": "X"})


def kinds(sessions):
    return [e["type"] for e in sessions.sent]


ASK = [{"role": "user", "content": "x"}]


async def test_a_session_past_the_turn_limit_is_told_to_stop():
    """EMP-033: E2A gave up and the session went on at the provider."""
    sessions = ScriptedSessions([tool_use(1), tool_use(2)])
    out = await managed(sessions, delegated_max_turns=1).process_inference(ASK, tenant_id="acme")
    assert out["error_type"] == "DelegatedTurnLimit"
    assert kinds(sessions) == ["user.message", "user.custom_tool_result", "user.interrupt"]


async def test_a_session_past_the_deadline_is_told_to_stop():
    sessions = ScriptedSessions([])
    out = await managed(sessions).process_inference(ASK, tenant_id="acme", deadline=0.1)
    assert out["error_type"] == "DeadlineExceeded" and kinds(sessions) == ["user.message", "user.interrupt"]


async def test_a_session_of_a_cancelled_request_is_told_to_stop():
    sessions = ScriptedSessions([])
    task = asyncio.create_task(managed(sessions, llm_max_latency=30).process_inference(ASK, tenant_id="acme"))
    while not sessions.sent:
        await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert kinds(sessions) == ["user.message", "user.interrupt"]


async def test_a_failing_or_hanging_interrupt_hides_nothing_and_ends(monkeypatch, caplog):
    monkeypatch.setattr("e2a_managed.providers.anthropic_aws.delegated_runtime.INTERRUPT_TIMEOUT", 0.05)

    async def fail():
        raise ConnectionError("gone")
    for on_interrupt in (fail, asyncio.Event().wait):
        sessions = ScriptedSessions([tool_use(1)], on_interrupt=on_interrupt)
        out = await asyncio.wait_for(managed(sessions, delegated_max_turns=0).process_inference(ASK, tenant_id="acme"), 2)
        assert out["error_type"] == "DelegatedTurnLimit" and kinds(sessions)[-1] == "user.interrupt"
        sessions = ScriptedSessions([], on_interrupt=on_interrupt)
        out = await asyncio.wait_for(managed(sessions).process_inference(ASK, tenant_id="acme", deadline=0.05), 2)
        assert out["error_type"] == "DeadlineExceeded"
    assert sum("sesn_1" in r.getMessage() for r in caplog.records) == 4


@pytest.mark.parametrize("last,error", [
    (SimpleNamespace(type="session.status_idle", stop_reason=SimpleNamespace(type="end_turn")), None),
    (SimpleNamespace(type="session.status_idle", stop_reason=SimpleNamespace(type="retries_exhausted")), "ProviderResponseError"),
    (SimpleNamespace(type="session.status_terminated"), "ProviderResponseError"),
    (SimpleNamespace(type="session.error", error=SimpleNamespace(
        type="unknown_error", message="", retry_status=SimpleNamespace(type="terminal"))), "ProviderResponseError"),
])
async def test_a_session_that_has_ended_gets_no_interrupt(last, error):
    sessions = ScriptedSessions([last])
    out = await managed(sessions).process_inference(ASK, tenant_id="acme")
    assert out.get("error_type") == error and kinds(sessions) == ["user.message"]


# ------------------------------------------------------------------ EMP-035: the version of the managed agent
def versioned(**config):
    sessions = FakeSessions()
    runtime = ClaudeManagedAgentsRuntime({"delegated_runtime_environment": "env_01", **config},
                                         client=SimpleNamespace(beta=SimpleNamespace(sessions=sessions)),
                                         tools={"get_order": (ReadOrder(), SCHEMA)})
    return runtime, sessions


@pytest.fixture
def warned(monkeypatch, caplog):
    monkeypatch.setattr("e2a_managed.providers.anthropic_aws.delegated_runtime._unpinned", set())
    return lambda: sum("delegated_runtime_version" in r.getMessage() for r in caplog.records)


async def test_a_session_uses_the_configured_version_of_the_agent(warned):
    runtime, sessions = versioned(delegated_runtime_id="agent_01", delegated_runtime_version="7",
                                  delegated_runtime_version_required=True)
    assert (await runtime.process_inference(ASK, tenant_id="acme"))["status"] == "SUCCESS"
    await runtime.process_inference(ASK, tenant_id="acme", delegated_runtime_version=8)
    assert [c["agent"] for c in sessions.created] == [{"type": "agent", "id": "agent_01", "version": v} for v in (7, 8)]
    assert warned() == 0


async def test_without_a_version_the_latest_one_is_used_and_one_warning_says_so(warned):
    runtime, sessions = versioned(delegated_runtime_id="agent_01")
    assert warned() == 1                               # at start, not with the first request
    for _ in range(2):
        await runtime.process_inference(ASK, tenant_id="acme")
    assert [c["agent"] for c in sessions.created] == ["agent_01"] * 2 and warned() == 1


def test_the_strict_setting_refuses_to_start_without_a_version(monkeypatch):
    with pytest.raises(ValueError, match="DELEGATED_RUNTIME_VERSION"):
        versioned(delegated_runtime_id="agent_01", delegated_runtime_version_required=True)
    versioned(delegated_runtime_version_required=True)               # no managed agent is configured: nothing to pin
    with pytest.raises(ValueError, match="1 or higher"):
        versioned(delegated_runtime_id="agent_01", delegated_runtime_version=0)
    from e2a_managed import bindings_from_profile
    monkeypatch.setenv("DELEGATED_RUNTIME_ID", "agent_01")
    monkeypatch.setenv("DELEGATED_RUNTIME_VERSION_REQUIRED", "true")
    with pytest.raises(ValueError, match="DELEGATED_RUNTIME_VERSION"):
        bindings_from_profile("anthropic_claude_platform_aws", verify=True)
    monkeypatch.setenv("DELEGATED_RUNTIME_VERSION", "3")
    bindings_from_profile("anthropic_claude_platform_aws", verify=True)


async def test_the_version_of_one_agent_is_not_used_for_another(warned):
    runtime, sessions = versioned(delegated_runtime_id="agent_01", delegated_runtime_version=7)
    await runtime.process_inference(ASK, tenant_id="acme", delegated_runtime_id="agent_02")
    assert sessions.created[0]["agent"] == "agent_02" and warned() == 1
    strict, sessions = versioned(delegated_runtime_id="agent_01", delegated_runtime_version=7,
                                 delegated_runtime_version_required=True)
    out = await strict.process_inference(ASK, tenant_id="acme", delegated_runtime_id="agent_02")
    assert out["error_kind"] == "deterministic" and sessions.created == []


def test_the_real_sdk_sends_the_pinned_version():
    import anthropic
    import httpx2
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx2.Response(500, json={})
    client = anthropic.Anthropic(api_key="k", max_retries=0, http_client=httpx2.Client(transport=httpx2.MockTransport(handler)))
    runtime, _ = versioned(delegated_runtime_id="agent_01", delegated_runtime_version=7)
    with pytest.raises(anthropic.InternalServerError):
        client.beta.sessions.create(agent=runtime._agent(runtime._config, {}), environment_id="env_01")
    assert seen[0]["agent"] == {"type": "agent", "id": "agent_01", "version": 7}


def test_the_agents_command_lists_the_versions_to_pin():
    import anthropic
    import httpx2
    from e2a_managed.__main__ import _agents

    def handler(request):
        assert request.url.path == "/v1/agents"
        return httpx2.Response(200, json={"data": [{"type": "agent", "id": "agent_01", "version": 7, "name": "advisor"}],
                                          "next_page": None})
    client = anthropic.Anthropic(api_key="k", http_client=httpx2.Client(transport=httpx2.MockTransport(handler)))
    assert _agents(client).splitlines()[-1] == "| agent_01 | 7 | advisor |"
