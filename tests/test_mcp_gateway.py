"""The managed MCP gateway tool reports a posting as done or not done only on proof (EMP-001)."""
import asyncio
import json

import httpx
import pytest
from e2a import BaseAgent, BaseWorkflow, Step, Steps
from e2a_inmemory_adapters import InMemoryIdempotencyStore

from e2a_managed.clouds.azure.services import APIMGatewayTool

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
