"""The gateway tools' transport on the official MCP client (extra `mcp`, EMP-045): sessions, and every
protocol revision that the installed package knows. mcp_gateway.py imports this module only when it needs it.

The package speaks the protocol: it finds the revision, starts a session where the server has one, and sets
the headers and the metadata. Whether the tool ran is decided here, from the HTTP answer itself, because the
package turns a cut-off or unreadable answer into an error that looks like the server's own refusal.

  * One tools/call leaves the process per call. No redirect is followed, and nothing repeats it, except that
    a read is sent once more after a 404 for its session.
  * What was agreed with a server is kept per server, tenant, identity and revision, so a later call is one
    request. No connection or background task outlives a call: a tool may be used from several event loops.
"""
import json
import threading
import uuid
from collections import OrderedDict
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Dict, List, Optional, Union

import httpx
import httpx2
from e2a import PhysicalOutcome
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import ConnectionClosedError, MCPError          # the first since mcp 2.4
from mcp.shared.jsonrpc_dispatcher import JSONRPCDispatcher
from mcp_types import (ClientCapabilities, DiscoverResult, Implementation, InitializedNotification,
                       InitializeRequest, InitializeRequestParams, InitializeResult)
from mcp_types.version import HANDSHAKE_PROTOCOL_VERSIONS, MODERN_PROTOCOL_VERSIONS
from opentelemetry.propagate import inject                  # its API comes with mcp
from pydantic import ValidationError

from .mcp_gateway import _message, _typed_result

SESSION_HEADER = "mcp-session-id"
MAX_SESSIONS = 256                      # per tool; the least recently used is forgotten here
_CLIENT = Implementation(name="e2a-managed-providers", version="1")


@dataclass(frozen=True)
class Agreed:
    """What the start of a connection settled: the server's answer with the revision, and its session if it has one."""
    answer: Union[InitializeResult, DiscoverResult]
    session_id: Optional[str]


class Sessions:
    """The agreements of one tool. The caller's key names the server, the tenant and the identity."""

    def __init__(self) -> None:
        self._known: "OrderedDict[str, Agreed]" = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: str) -> Optional[Agreed]:
        with self._lock:
            if key in self._known:
                self._known.move_to_end(key)
            return self._known.get(key)

    def put(self, key: str, agreed: Agreed) -> None:
        with self._lock:
            self._known[key] = agreed
            self._known.move_to_end(key)
            while len(self._known) > MAX_SESSIONS:
                self._known.popitem(last=False)

    def drop(self, key: str, agreed: Optional[Agreed]) -> None:
        """Forget `agreed`, unless another call has replaced it already."""
        with self._lock:
            if agreed is not None and self._known.get(key) is agreed:
                del self._known[key]


def check_revision(revision: Optional[str]) -> None:
    known = (*HANDSHAKE_PROTOCOL_VERSIONS, *MODERN_PROTOCOL_VERSIONS)
    if revision is not None and revision not in known:
        raise ValueError(f"mcp_client_protocol_version {revision!r} is not a revision that the installed mcp package "
                         f"speaks; it knows {', '.join(known)}")


# ------------------------------------------------------------------------ what went over the wire
@dataclass
class _Answer:
    status: int
    headers: Dict[str, str]
    chunks: List[bytes] = field(default_factory=list)

    def response(self) -> httpx.Response:
        try:
            return httpx.Response(self.status, headers=self.headers, content=b"".join(self.chunks))
        except httpx.DecodingError:                      # cut off inside a compressed body
            return httpx.Response(self.status)


class _Copied(httpx2.AsyncByteStream):
    """A response body that keeps a copy of what the MCP client reads."""

    def __init__(self, stream: Any, chunks: List[bytes]) -> None:
        self._stream, self._chunks = stream, chunks

    async def __aiter__(self) -> AsyncIterator[bytes]:
        async for chunk in self._stream:
            self._chunks.append(chunk)
            yield chunk

    async def aclose(self) -> None:
        await self._stream.aclose()


class _Wire:
    """Watches the HTTP messages of one connection."""

    def __init__(self, idempotency_key: Optional[str]) -> None:
        self._idempotency_key = idempotency_key
        self.call_id: Any = None                         # set when the tools/call leaves
        self.answers: List[_Answer] = []                 # to the tools/call; more than one if its stream was resumed
        self.status: Optional[int] = None                # of the latest answer to another message
        self.session_id: Optional[str] = None

    async def on_request(self, request: httpx2.Request) -> None:
        message = json.loads(request.content) if request.method == "POST" else {}
        method = request.extensions["e2a.mcp"] = message.get("method")
        if method == "tools/call":
            if self.call_id is not None:
                raise httpx2.RequestError("a tools/call is sent once", request=request)
            self.call_id = message["id"]
            if self._idempotency_key:                    # the key belongs to the tool's effect, not to the handshake
                request.headers["Idempotency-Key"] = self._idempotency_key

    async def on_response(self, response: httpx2.Response) -> None:
        method = response.request.extensions.get("e2a.mcp")
        if method == "tools/call" or "last-event-id" in response.request.headers:
            wanted = ("content-type", "content-encoding")
            answer = _Answer(response.status_code, {k: response.headers[k] for k in wanted if k in response.headers})
            self.answers.append(answer)
            try:
                answer.chunks.append(response.content)       # a transport that has read, and decoded, the body itself
                answer.headers.pop("content-encoding", None)
            except httpx2.ResponseNotRead:
                response.stream = _Copied(response.stream, answer.chunks)
        elif method:
            self.status = response.status_code
            if method == "initialize":
                self.session_id = response.headers.get(SESSION_HEADER)

    def result(self) -> Optional[Dict[str, Any]]:
        """E2A's typed result of the tools/call; None when no answer at all arrived."""
        for answer in self.answers:
            response = answer.response()
            if {"result", "error"} & set(_message(response, self.call_id)):
                return _typed_result(response, self.call_id)
        # a later answer belongs to the resumed stream: its status says nothing about the call
        return _typed_result(self.answers[0].response(), self.call_id) if self.answers else None


# ------------------------------------------------------------------------ one connection
class _NoSpan:
    """In place of the package's own span of a request, whose status is the server's error text, not masked
    (EMP-050). The call is already in E2A's tool span."""
    response: Any = None

    def start_attempt(self, request_id: Any) -> None:
        pass


class _Dispatcher(JSONRPCDispatcher):
    """Request ids that no other connection of the same session uses (the package counts from 1 in each), and
    no spans of its own; the server still gets the trace context of the current span."""

    async def send_raw_request(self, method, params, opts=None, **kwargs):
        meta = dict((params or {}).get("_meta") or {})
        inject(meta)
        return await super().send_raw_request(
            method, {**(params or {}), "_meta": meta} if meta else params,
            {**(opts or {}), "request_id": f"e2a-{uuid.uuid4().hex}", "_span": _NoSpan()}, **kwargs)


@asynccontextmanager
async def _connection(endpoint: str, headers: Dict[str, str], timeout: Optional[float],
                      transport: Optional[httpx2.AsyncBaseTransport], wire: _Wire):
    async with httpx2.AsyncClient(
            headers=headers, timeout=timeout, transport=transport, max_redirects=0,
            event_hooks={"request": [wire.on_request], "response": [wire.on_response]}) as http:
        async with streamable_http_client(endpoint, http_client=http, terminate_on_close=False,
                                          max_sse_event_size=None, keep_open_on_network_error=True) as streams:
            # with validate_tool_results the client would list the tools after the call, and could then fail it
            async with ClientSession(dispatcher=_Dispatcher(*streams), client_info=_CLIENT,
                                     validate_tool_results=False) as session:
                yield session


def _first(error: BaseException) -> BaseException:
    """The error inside the task groups of the MCP client."""
    while isinstance(error, BaseExceptionGroup):
        error = error.exceptions[0]
    return error


def _network_error(error: Optional[BaseException]) -> bool:
    return isinstance(error, ConnectionClosedError) and error.__cause__ is not None


async def _start(session: ClientSession, revision: Optional[str]) -> None:
    """Agree on a revision: the newest that both sides speak, or exactly the configured one."""
    if revision in HANDSHAKE_PROTOCOL_VERSIONS:
        session.adopt(await session.send_request(
            InitializeRequest(params=InitializeRequestParams(
                protocol_version=revision, capabilities=ClientCapabilities(), client_info=_CLIENT)), InitializeResult))
    else:
        try:
            await session.discover()
        except (MCPError, RuntimeError, ValidationError) as error:
            if revision is not None or _network_error(error):
                raise
            await session.initialize()                   # a server of the older revisions
            return
    if revision not in (None, session.protocol_version):
        raise RuntimeError(f"the server answered with revision {session.protocol_version}, and "
                           f"mcp_client_protocol_version asks for {revision}")
    if revision in HANDSHAKE_PROTOCOL_VERSIONS:
        await session.send_notification(InitializedNotification())


async def _check_session(session: ClientSession, wire: _Wire) -> None:
    """Before a material call: is a session of an earlier call still there? If not, that shows here, before
    anything was posted."""
    try:
        await session.send_ping()
    except MCPError as error:
        if isinstance(error, ConnectionClosedError) or wire.status != 200:
            raise                                        # else the server is there and does not know ping


async def call_tool(endpoint: str, params: Dict[str, Any], *, headers: Dict[str, str], idempotency_key: Optional[str],
                    timeout: Optional[float], transport: Optional[httpx2.AsyncBaseTransport], revision: Optional[str],
                    sessions: Sessions, key: str, material: bool, raise_when_lost: bool) -> Dict[str, Any]:
    """One tools/call as E2A's typed result. A lost connection is raised as httpx.NetworkError when
    `raise_when_lost`, so that E2A may repeat the call; otherwise its outcome is NOT_COMMITTED if the
    tools/call had not left, else UNKNOWN."""
    for attempt in (1, 2):
        agreed = sessions.get(key) if attempt == 1 else None
        wire, error, now = _Wire(idempotency_key), None, agreed
        own = {**headers, "Accept-Encoding": "identity"}
        if agreed and agreed.session_id:
            own[SESSION_HEADER] = agreed.session_id
        try:
            async with _connection(endpoint, own, timeout, transport, wire) as session:
                if agreed is None:
                    await _start(session, revision)
                    now = Agreed(session.initialize_result or session.discover_result, wire.session_id)
                else:
                    session.adopt(agreed.answer)
                    if material and agreed.session_id:
                        await _check_session(session, wire)
                await session.call_tool(params["name"], params.get("arguments"), meta=params.get("_meta"),
                                        allow_input_required=True, allow_claimed=True)
        except Exception as e:                           # noqa: BLE001  what it means is read from the wire below
            error = _first(e)
        result = wire.result()
        if result is not None and wire.answers[0].status < 400:
            sessions.put(key, now)
        else:
            sessions.drop(key, agreed)

        if wire.call_id is None:                         # the tools/call never left
            if agreed and wire.status is not None:
                continue                                 # the server refused the ping: start again
            if raise_when_lost and _network_error(error):
                raise httpx.NetworkError(f"MCP gateway: {error}") from error
            return {"status": wire.status or "NOT_SENT", "physical_success": False,
                    "error": f"the tool was not called, because the connection could not be started: {error}",
                    "outcome": PhysicalOutcome.NOT_COMMITTED}
        lost = result is None or (_network_error(error) and result.get("outcome") is PhysicalOutcome.UNKNOWN)
        if lost:
            if raise_when_lost:
                raise httpx.NetworkError(f"MCP gateway: {error}") from error
            return {"status": "UNKNOWN", "physical_success": False,
                    "error": f"no answer to the tool call: {error}", "outcome": PhysicalOutcome.UNKNOWN}
        if result["status"] == 404 and agreed and agreed.session_id and not material:
            continue                                     # the session has ended: a read is sent once more in a new one
        return result
    raise AssertionError("unreachable")                  # the second attempt has no earlier session
