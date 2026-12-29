"""The managed MCP gateway tool reports a posting as done or not done only on proof (EMP-001)."""
import asyncio
import base64
import json
import time
from types import SimpleNamespace

import httpx
import httpx2
import pytest
from e2a import BaseAgent, BaseWorkflow, Step, Steps, gateway_user
from e2a_inmemory_adapters import InMemoryIdempotencyStore

from e2a_managed.clouds.aws.bedrock import AgentCoreGatewayTool
from e2a_managed.clouds.azure.services import APIMGatewayTool
from e2a_managed.clouds.gcp.services import IAPGatewayTool
from e2a_managed.mcp_gateway import BearerGatewayTool

OK = {"isError": False, "content": []}


def answer(status=200, **message):
    return lambda rpc: httpx.Response(status, json={"jsonrpc": "2.0", "id": rpc["id"], **message})


def error(status, code):
    return answer(status, error={"code": code, "message": "m"})


def stream(*messages, status=200):
    """Server-sent events; 'ID' stands for the request's id."""
    def respond(rpc):
        events = [json.dumps({"jsonrpc": "2.0", **{k: rpc["id"] if v == "ID" else v for k, v in m.items()}}) for m in messages]
        return httpx.Response(status, headers={"content-type": "text/event-stream; charset=utf-8"},
                              text="".join(f"event: message\r\ndata: {e}\r\n\r\n" for e in events))
    return respond


def raw(status, **kwargs):
    return lambda rpc: httpx.Response(status, **kwargs)


PROGRESS = {"method": "notifications/progress", "params": {"progress": 1}}
CASES = {
    "result": (answer(result=OK), "COMMITTED"),
    "result in an event stream": (stream({"id": "ID", "result": OK}), "COMMITTED"),
    "result after a notification": (stream(PROGRESS, {"id": "ID", "result": OK}), "COMMITTED"),
    "complete": (answer(result={"resultType": "complete", **OK}), "COMMITTED"),
    "waits for an answer (EMP-044)": (answer(result={"resultType": "input_required", "requestState": "s"}), "NOT_COMMITTED"),
    "a task that still runs": (answer(result={"resultType": "task", "taskId": "1"}), "UNKNOWN"),
    "a type nobody knows": (answer(result={"resultType": None}), "UNKNOWN"),
    "tool error": (answer(result={"isError": True, "content": []}), "NOT_COMMITTED"),
    "4xx with an error": (error(400, -32603), "NOT_COMMITTED"),
    "4xx with a page": (raw(403, text="<html>no</html>"), "NOT_COMMITTED"),
    "unknown method": (error(200, -32601), "NOT_COMMITTED"),
    "invalid params": (error(200, -32602), "NOT_COMMITTED"),
    "internal error": (error(200, -32603), "UNKNOWN"),
    "internal error in an event stream": (stream({"id": "ID", "error": {"code": -32603, "message": "m"}}), "UNKNOWN"),
    "5xx with an error": (error(504, -32001), "UNKNOWN"),
    "5xx with a page": (raw(502, text="<html>Bad gateway</html>"), "UNKNOWN"),
    "5xx empty": (raw(503), "UNKNOWN"),
    "redirect to a login": (raw(302, headers={"location": "https://login"}), "UNKNOWN"),
    "202 empty": (raw(202), "UNKNOWN"),
    "200 empty": (raw(200), "UNKNOWN"),
    "200 without a result": (raw(200, json={}), "UNKNOWN"),
    "200 with a list": (raw(200, json=[]), "UNKNOWN"),
    "result that is no object": (answer(result="ok"), "UNKNOWN"),
    "stream cut off": (raw(200, headers={"content-type": "text/event-stream"}, text='data: {"jsonrpc"'), "UNKNOWN"),
    "stream with another id": (stream({"id": 0, "result": OK}), "UNKNOWN"),
}


def gateway(respond, sent):
    def handler(request):
        sent.append(request)
        return respond(json.loads(request.content))
    return APIMGatewayTool({"mcp_server_url": "https://gw.example/mcp"}, tool_name="post", material=True,
                           transport=httpx.MockTransport(handler))


@pytest.mark.parametrize("respond, outcome", CASES.values(), ids=CASES.keys())
def test_the_outcome_is_typed_from_the_answer(respond, outcome):
    sent = []
    out = asyncio.run(gateway(respond, sent).execute({"amount": 20}, {}, tenant_id="t1", idempotency_key="k"))
    assert out["outcome"].value == outcome and out["physical_success"] is (outcome == "COMMITTED")
    assert len(sent) == 1
    refused_by_tool = bool((out.get("result") or {}).get("isError"))
    assert ("error" in out) is not (out["physical_success"] or refused_by_tool)


class Post(BaseAgent):
    def _build_messages(self, state, ctx):
        return None

    def _act(self, state, ctx, io_modify):
        return [io_modify.call("post", {"amount": 20})]


class WriteOff(BaseWorkflow):
    def _build_workflow(self, ctx):
        return Steps(Step("post", Post(), material=True))

    def _generate_idempotency_key(self, state, ctx):
        return "writeoff-S1"

    def _handle_error(self, error, state, ctx):
        state["error"] = str(error)


@pytest.mark.parametrize("respond", [error(504, -32001), raw(502, text="<html/>"), raw(302)])
def test_an_unclear_posting_is_reconciled_and_never_sent_again(respond):
    sent = []
    config = {"idempotency_store": InMemoryIdempotencyStore(), "tools": {"post": gateway(respond, sent)}}
    first, again = (WriteOff().execute({"tenant_id": "t1"}, config) for _ in range(2))
    assert first["outcome"] == "UNKNOWN" and again["status"] == "RECOVERY_REQUIRED"
    assert len(sent) == 1


# ------------------------------------------------------------------------ IAP: the Google ID token
def id_token(audience, expires_in=3600):
    def part(claims):
        return base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"{part({'alg': 'none'})}.{part({'aud': audience, 'exp': time.time() + expires_in})}."


@pytest.fixture
def fetches(monkeypatch):
    """The audiences for which google-auth was asked for a token; `expires_in` and `delay` in seconds."""
    state = SimpleNamespace(audiences=[], expires_in=3600, delay=0.0)

    def fetch(request, audience, **kwargs):
        state.audiences.append(audience)
        time.sleep(state.delay)
        return id_token(audience, state.expires_in)
    monkeypatch.setattr("google.oauth2.id_token.fetch_id_token", fetch)
    return state


def iap(sent, **config):
    def handler(request):
        sent.append(request.headers["authorization"])
        return answer(result=OK)(json.loads(request.content))
    return IAPGatewayTool({"mcp_server_url": "https://tools.example/mcp", **config}, tool_name="read",
                          transport=httpx.MockTransport(handler))


async def test_several_calls_share_one_id_token(fetches):
    """EMP-046: each call asked the metadata server for a new one."""
    sent = []
    tool = iap(sent)
    await asyncio.gather(*(tool.execute({}, {}, tenant_id="t1") for _ in range(5)))
    out = await tool.execute({}, {}, tenant_id="t1")
    assert out["physical_success"] and fetches.audiences == ["https://tools.example"]
    assert len(sent) == 6 and len(set(sent)) == 1 and sent[0].startswith("Bearer ")
    await tool.execute({}, {"mcp_server_url": "https://other.example/mcp"}, tenant_id="t1")
    assert fetches.audiences[1:] == ["https://other.example"]          # a token goes to its own server only


async def test_a_token_near_its_end_is_renewed_and_a_given_one_is_used(fetches):
    fetches.expires_in, sent = 200, []                    # renewed 300 seconds before it expires
    tool = iap(sent)
    for _ in range(2):
        await tool.execute({}, {}, tenant_id="t1")
    assert len(fetches.audiences) == 2
    await tool.execute({}, {}, tenant_id="t1", gateway_token="given")
    assert len(fetches.audiences) == 2 and sent[-1] == "Bearer given"


async def test_fetching_the_id_token_does_not_stop_other_requests(fetches):
    fetches.delay, ticks = 0.3, []

    async def other_requests():
        while True:
            ticks.append(time.monotonic())
            await asyncio.sleep(0.01)
    other = asyncio.create_task(other_requests())
    await iap([]).execute({}, {}, tenant_id="t1")
    other.cancel()
    assert max(b - a for a, b in zip(ticks, ticks[1:])) < 0.2


# ------------------------------------------------------------------------ EMP-052: a person's token is required
TECHNICAL = {"mcp_server_url": "https://gw.example/mcp", "agentcore_gateway_url": "https://gw.example/mcp",
             "auth_token": "technical", "azure_apim_subscription_key": "technical"}
TRANSPORTS = {"plain": httpx, "mcp client": httpx2}


def user_tool(kind, sent, transport, **config):
    library = TRANSPORTS[transport]
    return kind({**TECHNICAL, **config}, tool_name="read", transport=library.MockTransport(
        lambda request: sent.append(request) or library.Response(500)))


@pytest.mark.parametrize("transport", TRANSPORTS)
@pytest.mark.parametrize("kind", [BearerGatewayTool, AgentCoreGatewayTool, IAPGatewayTool, APIMGatewayTool])
@pytest.mark.parametrize("token", [{}, {"gateway_token": None}, {"gateway_token": ""}, {"gateway_token": " "}], ids=str)
async def test_with_require_user_a_call_without_the_users_token_stays_in_the_process(kind, transport, token, fetches):
    sent = []
    with pytest.raises(PermissionError, match="require_user"):
        await user_tool(kind, sent, transport, require_user=True).execute({}, {}, tenant_id="t1", **token)
    with pytest.raises(PermissionError, match="require_user"):       # nor when the transport hook is called directly
        await user_tool(kind, sent, transport, require_user=True)._send_request(
            "https://gw.example/mcp", {"id": 1, "params": {"name": "read"}}, token="technical", timeout=1, **token)
    assert sent == [] and fetches.audiences == []


@pytest.mark.parametrize("transport", TRANSPORTS)
@pytest.mark.parametrize("kind", [BearerGatewayTool, AgentCoreGatewayTool, IAPGatewayTool])
async def test_with_require_user_the_users_token_is_the_only_identity(kind, transport, fetches):
    sent = []
    await user_tool(kind, sent, transport, require_user=True).execute({}, {}, tenant_id="t1", gateway_token="ann")
    assert sent and {r.headers["authorization"] for r in sent} == {"Bearer ann"} and fetches.audiences == []


async def test_a_subscription_key_is_no_person():
    sent = []
    with pytest.raises(PermissionError, match="require_user.*APIMGatewayTool"):
        await user_tool(APIMGatewayTool, sent, "plain", require_user=True).execute({}, {}, gateway_token="ann")
    assert sent == []


async def test_require_user_is_off_by_default_and_can_come_from_the_call_or_the_environment(monkeypatch):
    sent = []
    tool = user_tool(BearerGatewayTool, sent, "plain")
    await tool.execute({}, {}, tenant_id="t1")                       # a job without a person
    assert sent[0].headers["authorization"] == "Bearer technical"
    with pytest.raises(PermissionError):
        await tool.execute({}, {"require_user": "true"}, tenant_id="t1")
    monkeypatch.setenv("MCP_GATEWAY_REQUIRE_USER", "on")
    with pytest.raises(PermissionError):
        await tool.execute({}, {}, tenant_id="t1")
    with pytest.raises(ValueError, match="true or false"):           # a typing mistake does not switch it off
        await tool.execute({}, {"require_user": "ture"}, tenant_id="t1")
    assert len(sent) == 1


def test_a_refused_posting_in_a_workflow_sends_nothing():
    sent = []
    tool = user_tool(BearerGatewayTool, sent, "plain", require_user=True)
    tool.material = True
    out = WriteOff().execute({"tenant_id": "t1"}, {"idempotency_store": InMemoryIdempotencyStore(), "tools": {"post": tool}})
    assert out["failure"]["error"] == "PermissionError" and "require_user" in out["errors"][0]
    assert out.get("outcome") != "UNKNOWN" and sent == []


# ------------------------------------------------------------------------ the user's token in a governed workflow (E2A-090)
class Look(Post):
    def _act(self, state, ctx, io_modify):
        return []

    def _prepare(self, state, ctx, io_read):
        state["answer"] = io_read.call("post", {})


class Lookup(WriteOff):
    def _build_workflow(self, ctx):
        return Steps(Step("look", Look()))


def run(workflow, tool, tenant="t1"):
    tool.material = workflow is WriteOff
    return workflow().execute({"tenant_id": tenant}, {"idempotency_store": InMemoryIdempotencyStore(), "tools": {"post": tool}})


@pytest.mark.parametrize("transport", TRANSPORTS)
@pytest.mark.parametrize("kind", [BearerGatewayTool, AgentCoreGatewayTool, IAPGatewayTool])
@pytest.mark.parametrize("workflow", [WriteOff, Lookup])
def test_a_workflow_calls_the_gateway_with_the_users_token(workflow, kind, transport, fetches):
    sent = []
    with gateway_user("ann-token", tenant_id="t1"):
        out = run(workflow, user_tool(kind, sent, transport, require_user=True))
    assert sent and {r.headers["authorization"] for r in sent} == {"Bearer ann-token"} and fetches.audiences == []
    assert "ann-token" not in repr(out)


def test_a_posting_with_the_users_token_is_committed():
    sent = []

    def respond(request):
        sent.append(request.headers["authorization"])
        return answer(result=OK)(json.loads(request.content))
    tool = BearerGatewayTool({**TECHNICAL, "require_user": True}, tool_name="post", transport=httpx.MockTransport(respond))
    with gateway_user("ann-token", tenant_id="t1"):
        out = run(WriteOff, tool)
    assert "failure" not in out and sent == ["Bearer ann-token"]


@pytest.mark.parametrize("kind, tenant", [(BearerGatewayTool, "t2"), (APIMGatewayTool, "t1")], ids=["other tenant", "key"])
def test_the_users_token_stays_with_its_tenant_and_with_the_tools_that_send_it(kind, tenant):
    sent = []
    with gateway_user("ann-token", tenant_id="t1"):
        out = run(WriteOff, user_tool(kind, sent, "plain", require_user=True), tenant)
    assert out["failure"]["error"] == "PermissionError" and "require_user" in out["errors"][0] and sent == []
