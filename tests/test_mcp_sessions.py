"""EMP-045: the gateway tools through the official MCP client, against the SDK's own server and against
scripted answers. The outcomes are those of the plain call, and a material tools/call leaves once."""
import asyncio
import contextlib
import json
import time

import httpx
import httpx2
import pytest
import uvicorn
from e2a import E2A_CONFIG, PhysicalOutcome
from mcp.server.mcpserver import MCPServer

from e2a_managed import mcp_gateway
from e2a_managed.clouds.gcp.services import IAPGatewayTool
from e2a_managed.mcp_gateway import BearerGatewayTool

from .test_mcp_gateway import CASES, OK, PROGRESS, answer, fetches, raw  # noqa: F401  (fetches is a fixture)

MODERN, HANDSHAKE = "2026-07-28", ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")


# ------------------------------------------------------------------------ the SDK's server over HTTP
class Server:
    def __init__(self, **options):
        self.posted, self.requests = [], []
        server = MCPServer("ledger")

        @server.tool()
        async def post(amount: int, note: str | None = "none", wait: float = 0.0) -> str:
            self.posted.append(amount)
            await asyncio.sleep(wait)
            return f"posted {amount} {note}"
        self.app = server.streamable_http_app(**options)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        body = b""
        while scope["method"] == "POST":
            part = await receive()
            body += part.get("body", b"")
            if not part.get("more_body"):
                break
        headers = {k.decode(): v.decode() for k, v in scope["headers"]}
        self.requests.append((scope["method"], json.loads(body).get("method") if body else None, headers))
        sent = False

        async def again():
            nonlocal sent
            if sent or scope["method"] != "POST":
                return await receive()
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        await self.app(scope, again, send)

    def calls(self):
        return [headers for _, method, headers in self.requests if method == "tools/call"]


@contextlib.asynccontextmanager
async def serving(**options):
    app = Server(**options)
    server = uvicorn.Server(uvicorn.Config(app, port=0, log_level="error", timeout_graceful_shutdown=1))
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.01)
    app.url = f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}/mcp"
    try:
        yield app
    finally:
        server.should_exit = True
        await task


def ledger(server, revision=None, material=True, **config):
    return BearerGatewayTool({"mcp_server_url": server.url, "mcp_client_protocol_version": revision, **config},
                             tool_name="post", material=material)


@pytest.mark.parametrize("options", [{}, {"json_response": True}, {"stateless_http": True}], ids=str)
@pytest.mark.parametrize("revision", [None, MODERN, *HANDSHAKE])
async def test_a_call_works_against_the_sdk_server(revision, options):
    async with serving(**options) as server:
        tool = ledger(server, revision)
        for amount in (1, 2):
            out = await tool.execute({"amount": amount, "note": None}, {}, tenant_id="t1", idempotency_key="k")
            assert out["outcome"] is PhysicalOutcome.COMMITTED, out
            assert out["result"]["structuredContent"] == {"result": f"posted {amount} None"}
        assert server.posted == [1, 2]
        for headers in server.calls():
            assert headers["mcp-protocol-version"] == (revision or MODERN)
            assert ("mcp-session-id" in headers) is (revision in HANDSHAKE and "stateless_http" not in options)
            assert headers.get("mcp-name") == ("post" if revision in (None, MODERN) else None)
        started = [m for _, m, _ in server.requests if m in ("server/discover", "initialize")]
        assert len(started) == 1                                   # the second call uses what the first agreed


async def test_a_plain_call_names_what_is_missing():
    """The state before EMP-045, which stays without the extra: the server's refusal now says what to install."""
    async with serving() as server:
        tool = BearerGatewayTool({"mcp_server_url": server.url}, tool_name="post", material=True,
                                 transport=httpx.AsyncHTTPTransport())
        out = await tool.execute({"amount": 1}, {}, tenant_id="t1", idempotency_key="k")
    assert out["status"] == 400 and out["outcome"] is PhysicalOutcome.NOT_COMMITTED and server.posted == []
    assert out["error"]["code"] == -32600 and "e2a-managed-providers[mcp]" in out["error"]["message"]


async def test_each_tenant_and_each_user_has_a_session_of_its_own():
    async with serving() as server:
        tool = ledger(server, HANDSHAKE[0], material=False)
        callers = [("t1", "ann"), ("t1", "bob"), ("t2", "ann"), ("t1", "ann")]
        for tenant, user in callers:
            await tool.execute({"amount": 1}, {}, tenant_id=tenant, gateway_token=user)
        sessions = [h["mcp-session-id"] for h in server.calls()]
        assert len(set(sessions)) == 3 and sessions[0] == sessions[3]
        owners = {}
        for _, _, headers in server.requests:                      # nothing of a session was sent for anybody else
            if "mcp-session-id" in headers:
                owners.setdefault(headers["mcp-session-id"], set()).add((headers["x-tenant-id"], headers["authorization"]))
        assert sorted(map(len, owners.values())) == [1, 1, 1]
        assert not any(user in key for key in tool._sessions._known for user in ("ann", "bob"))


async def test_calls_that_share_a_session_get_their_own_answers():
    async with serving() as server:
        tool = ledger(server, HANDSHAKE[0], material=False)
        await tool.execute({"amount": 0}, {}, tenant_id="t1")
        outs = await asyncio.gather(*(tool.execute({"amount": n, "wait": 0.2 - n / 50}, {}, tenant_id="t1")
                                      for n in range(1, 9)))
        assert [o["result"]["structuredContent"]["result"] for o in outs] == [f"posted {n} none" for n in range(1, 9)]
        assert len({h["mcp-session-id"] for h in server.calls()}) == 1


@pytest.mark.parametrize("material", [True, False])
async def test_an_ended_session_is_replaced_and_nothing_is_posted_twice(material):
    async with serving() as server:
        tool = ledger(server, HANDSHAKE[0], material=material)
        await tool.execute({"amount": 1}, {}, tenant_id="t1", idempotency_key="k1")
        old = server.calls()[0]["mcp-session-id"]
        async with httpx.AsyncClient() as http:
            assert (await http.delete(server.url, headers={"mcp-session-id": old})).status_code == 200
        out = await tool.execute({"amount": 2}, {}, tenant_id="t1", idempotency_key="k2")
        assert out["physical_success"] and server.posted == [1, 2]
        assert server.calls()[-1]["mcp-session-id"] != old
        assert len(server.calls()) == (2 if material else 3)       # a material call found out before it was sent


@pytest.mark.parametrize("revision", [MODERN, HANDSHAKE[0]])
async def test_the_deadline_holds_and_the_outcome_is_unknown(revision):
    async with serving() as server:
        started = time.monotonic()
        out = await ledger(server, revision).execute({"amount": 1, "wait": 20}, {"timeout": 1.0}, tenant_id="t1",
                                                     idempotency_key="k")
        assert out["outcome"] is PhysicalOutcome.UNKNOWN and time.monotonic() - started < 3
        assert server.posted == [1] and len(server.calls()) == 1


# ------------------------------------------------------------------------ scripted answers
class Script:
    """An MCP server of one era whose answer to tools/call is given; `requests` are (method, headers)."""

    def __init__(self, call, era="session", **others):
        self.call, self.era, self.others, self.requests, self.sessions = call, era, others, [], 0

    def __call__(self, request):
        rpc = json.loads(request.content) if request.content else {"method": request.method}
        method = rpc["method"]
        self.requests.append((method, dict(request.headers)))
        respond = self.others.get(method) or getattr(self, "_" + method.split("/")[-1])
        out = respond(rpc)
        headers = {k: v for k, v in out.headers.items() if k in ("content-type", "location", "mcp-session-id")}
        content = out.stream if isinstance(out, httpx2.Response) else out.content
        return httpx2.Response(out.status_code, headers=headers,
                               **({"stream": content} if isinstance(out, httpx2.Response) else {"content": content}))

    def _discover(self, rpc):
        if self.era == "session":
            return answer(error={"code": -32601, "message": "no"})(rpc)
        return answer(result={"resultType": "complete", "supportedVersions": [MODERN], "capabilities": {},
                              "ttlMs": 0, "cacheScope": "private"})(rpc)

    def _initialize(self, rpc):
        self.sessions += 1
        out = answer(result={"protocolVersion": HANDSHAKE[0], "capabilities": {},
                             "serverInfo": {"name": "s", "version": "1"}})(rpc)
        out.headers["mcp-session-id"] = f"s{self.sessions}"
        return out

    def _initialized(self, rpc):
        return httpx.Response(202)

    def _GET(self, rpc):
        return httpx.Response(405)

    def _ping(self, rpc):
        return answer(result={})(rpc)

    def _call(self, rpc):
        return self.call(rpc)

    def sent(self, method="tools/call"):
        return [headers for m, headers in self.requests if m == method]


def scripted(script, kind=BearerGatewayTool, material=True, **config):
    return kind({"mcp_server_url": "https://gw.example/mcp", **config}, tool_name="post", material=material,
                transport=httpx2.MockTransport(script))


def lost(error=httpx2.ReadError):
    def respond(rpc):
        raise error("connection lost")
    return respond


MORE = {"a redirect that keeps the method": (raw(307, headers={"location": "https://gw.example/mcp/"}), "UNKNOWN"),
        "no answer": (lost(), "UNKNOWN"),
        "a modern refusal": (answer(400, error={"code": -32602, "message": "m"}), "NOT_COMMITTED"),
        "a parse error the server reports": (answer(error={"code": -32700, "message": "m"}), "NOT_COMMITTED"),
        "a page": (raw(200, html="<html>ok</html>"), "UNKNOWN"),
        "json cut off": (raw(200, headers={"content-type": "application/json"}, text='{"jsonrpc": "2.0", "id'), "UNKNOWN")}


@pytest.mark.parametrize("era", ["session", "modern"])
@pytest.mark.parametrize("respond, outcome", [*CASES.values(), *MORE.values()], ids=[*CASES, *MORE])
async def test_the_outcome_is_that_of_the_answer_and_the_call_is_sent_once(respond, outcome, era):
    """The MCP client reports an unreadable answer with the codes of a refusal; it must not count as one."""
    script = Script(respond, era)
    out = await scripted(script, retries=3).execute({"amount": 20}, {}, tenant_id="t1", idempotency_key="k")
    assert out["outcome"].value == outcome and out["physical_success"] is (outcome == "COMMITTED"), out
    assert len(script.sent()) == 1


async def test_a_read_whose_answer_is_lost_is_repeated_by_e2a_and_a_material_call_never():
    script = Script(lost())
    with pytest.raises(httpx.NetworkError):
        await scripted(script, material=False).execute({}, {"retries": 1, "retry_base_backoff": 0.01}, tenant_id="t1",
                                                       safe_to_retry=True)
    assert len(script.sent()) == 2
    script = Script(lost())
    out = await scripted(script).execute({}, {"retries": 1, "retry_base_backoff": 0.01}, tenant_id="t1",
                                         idempotency_key="k", safe_to_retry=True)
    assert out["outcome"] is PhysicalOutcome.UNKNOWN and len(script.sent()) == 1


@pytest.mark.parametrize("start", [lost(httpx2.ConnectError), raw(401), raw(503), answer(result={"no": "version"})])
async def test_nothing_is_committed_when_the_connection_does_not_start(start):
    script = Script(answer(result=OK), **{"server/discover": start, "initialize": start})
    out = await scripted(script).execute({}, {}, tenant_id="t1", idempotency_key="k")
    assert out["outcome"] is PhysicalOutcome.NOT_COMMITTED and "was not called" in out["error"]
    assert script.sent() == []


async def test_a_session_that_ends_between_the_check_and_the_call_is_not_answered_by_a_second_call():
    script = Script(answer(result=OK))
    tool = scripted(script)
    await tool.execute({}, {}, tenant_id="t1", idempotency_key="k1")
    script.call = raw(404)
    out = await tool.execute({}, {}, tenant_id="t1", idempotency_key="k2")
    assert out["outcome"] is PhysicalOutcome.NOT_COMMITTED and len(script.sent()) == 2
    script.call = answer(result=OK)
    await tool.execute({}, {}, tenant_id="t1", idempotency_key="k3")
    assert [h["mcp-session-id"] for h in script.sent()] == ["s1", "s1", "s2"]


async def test_a_server_without_ping_keeps_its_session():
    script = Script(answer(result=OK), ping=answer(error={"code": -32601, "message": "no"}))
    tool = scripted(script)
    for _ in range(2):
        assert (await tool.execute({}, {}, tenant_id="t1", idempotency_key="k"))["physical_success"]
    assert [h["mcp-session-id"] for h in script.sent()] == ["s1", "s1"]


async def test_an_answer_on_a_resumed_stream_counts_without_a_second_call():
    ids = []

    def cut(rpc):
        ids.append(rpc["id"])
        return raw(200, headers={"content-type": "text/event-stream"}, text="id: 7\nretry: 1\ndata: \n\n")(rpc)

    def resumed(rpc):
        if not ids:
            return httpx.Response(405)
        events = [PROGRESS, {"id": ids[0], "result": OK}]
        return httpx.Response(200, headers={"content-type": "text/event-stream"},
                              text="".join(f"data: {json.dumps({'jsonrpc': '2.0', **e})}\n\n" for e in events))
    script = Script(cut, GET=resumed)
    out = await scripted(script).execute({}, {}, tenant_id="t1", idempotency_key="k")
    assert out["outcome"] is PhysicalOutcome.COMMITTED and len(script.sent()) == 1
    assert script.sent("GET")[-1]["last-event-id"] == "7"


async def test_the_identity_is_on_every_request_and_the_idempotency_key_only_on_the_call():
    script = Script(answer(result=OK))
    await scripted(script).execute({}, {}, tenant_id="t1", gateway_token="ann", idempotency_key="k")
    assert {m for m, _ in script.requests} >= {"server/discover", "initialize", "notifications/initialized", "tools/call"}
    for method, headers in script.requests:
        assert headers["authorization"] == "Bearer ann" and headers["x-tenant-id"] == "t1"
        assert headers.get("idempotency-key") == ("k" if method == "tools/call" else None)


@pytest.mark.parametrize("era", ["session", "modern"])
@pytest.mark.parametrize("respond", [answer(error={"code": -32000, "message": "no account for jane.doe@example.com"}),
                                     answer(400, error={"code": -32602, "message": "jane.doe@example.com"}), lost()])
def test_the_mcp_client_exports_no_server_text(respond, era, monkeypatch):
    """EMP-050: with a global tracer provider the package's own spans carried the server's error text, not masked."""
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    exporter, provider = InMemorySpanExporter(), TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr("mcp.shared._otel._tracer", provider.get_tracer("mcp-python-sdk"))
    bodies = []
    script = Script(respond, era)

    def server(request):
        bodies.append(json.loads(request.content or b"{}"))
        return script(request)
    with provider.get_tracer("app").start_as_current_span("app") as span:
        asyncio.run(scripted(server).execute({}, {}, tenant_id="t1", idempotency_key="k"))
    trace_id = f"{span.get_span_context().trace_id:032x}"
    assert [s.name for s in exporter.get_finished_spans()] == ["app"]
    assert "jane.doe" not in "".join(s.to_json() for s in exporter.get_finished_spans())
    call = next(b for b in bodies if b.get("method") == "tools/call")
    assert trace_id in call["params"]["_meta"]["traceparent"]                    # the server can still join the trace


async def test_iap_fetches_one_id_token_for_the_handshake_and_the_calls(fetches):  # noqa: F811
    script = Script(answer(result=OK))
    tool = scripted(script, IAPGatewayTool)
    for _ in range(2):
        assert (await tool.execute({}, {}, tenant_id="t1", idempotency_key="k"))["physical_success"]
    assert fetches.audiences == ["https://gw.example"] and script.sessions == 1


def test_a_tool_can_be_used_from_several_event_loops():
    script = Script(answer(result=OK))
    tool = scripted(script)
    for _ in range(2):
        assert asyncio.run(tool.execute({}, {}, tenant_id="t1", idempotency_key="k"))["physical_success"]
    assert script.sessions == 1


@pytest.mark.parametrize("revision, says", [("2025-06-18", "2025-11-25"), (MODERN, "was not called")])
async def test_a_server_of_another_revision_is_refused_when_one_is_configured(revision, says):
    script = Script(answer(result=OK))                             # answers 2025-11-25 to everybody
    out = await scripted(script, mcp_client_protocol_version=revision).execute({}, {}, tenant_id="t1", idempotency_key="k")
    assert out["outcome"] is PhysicalOutcome.NOT_COMMITTED and says in out["error"] and script.sent() == []


async def test_an_earlier_e2a_that_does_not_know_the_setting_still_works(monkeypatch):
    """A project may pin an E2A before v1.25.0; ci.yml, project-suites, runs this package on it."""
    monkeypatch.delitem(E2A_CONFIG, "mcp_client_protocol_version")
    script = Script(answer(result=OK))
    assert (await scripted(script).execute({}, {}, tenant_id="t1", idempotency_key="k"))["physical_success"]
    with pytest.raises(ValueError, match="is not a revision"):
        await scripted(script, mcp_client_protocol_version="2027-01-01").execute({}, {}, tenant_id="t1")


async def test_an_unknown_revision_is_refused_before_anything_is_sent():
    script = Script(answer(result=OK))
    with pytest.raises(ValueError, match="mcp_client_protocol_version '2027-01-01'.*2026-07-28"):
        await scripted(script, mcp_client_protocol_version="2027-01-01").execute({}, {}, tenant_id="t1")
    assert script.requests == []


async def test_without_the_package_a_configured_revision_names_the_extra(monkeypatch):
    monkeypatch.setitem(__import__("sys").modules, "mcp.client.session", None)      # as if it were not installed
    monkeypatch.delitem(__import__("sys").modules, "e2a_managed.mcp_client", raising=False)
    monkeypatch.delattr("e2a_managed.mcp_client", raising=False)
    mcp_gateway._mcp_client.cache_clear()
    try:
        sent = []
        plain = httpx.MockTransport(lambda r: sent.append(r) or answer(result=OK)(json.loads(r.content)))
        config = {"mcp_server_url": "https://gw.example/mcp"}
        out = await BearerGatewayTool(config, tool_name="read", transport=plain).execute({}, {}, tenant_id="t1")
        assert out["physical_success"] and len(sent) == 1
        for tool in (BearerGatewayTool({**config, "mcp_client_protocol_version": MODERN}, tool_name="read"),
                     scripted(Script(answer(result=OK)))):
            with pytest.raises(ValueError, match=r"e2a-managed-providers\[mcp\]"):
                await tool.execute({}, {}, tenant_id="t1")
    finally:
        mcp_gateway._mcp_client.cache_clear()
