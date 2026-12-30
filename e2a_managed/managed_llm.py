"""ManagedLLMService: the shared shape of every frontier-provider model adapter.

E2A's BaseLLMAgentService already owns everything that is not wire transport: prompt
sanitising, context budget, KV-cache handle, tool-schema compilation, tenant and pod
permits, RPM/TPM quota, the circuit breaker, the upstream deadline, DLP and usage
accounting. A provider adapter implements only _dispatch_upstream_call/_stream.

This class narrows that further to four provider hooks, and settles three questions
once for all providers:

1. Who retries. E2A (v1.5.1+) retries a model call by error class: throttled, overloaded and
   transient failures, honouring Retry-After within the deadline, and throttling never opens
   the circuit. So the SDKs' own retries are 0 (`llm_sdk_max_retries`): one retry authority,
   no multiplied load in an outage, and every failure visible to E2A's classification.
2. Per-call vendor parameters. Every vendor key is resolved with
   self._resolve_param(key, config, kwargs): a keyword passed to agent.run(...) or
   process_inference(...) wins over the profile and the environment for that call.
3. Refusals. A provider decline is E2A's typed ModelRefusal (status REFUSED, routed to the
   agent's _fallback). Answering it with another model is E2A's (v1.6.1 `model_routes`): a
   configured `fallback_model_id` becomes the route [{on: [refusal], to: <id>}] when the
   deployment sets no model_routes of its own. No adapter retries a refusal itself.
4. Features (E2A v1.6.1). Each adapter declares `features`: whether it has native structured
   output, accepts sampling parameters, and how it reasons. E2A drops or refuses what the
   model cannot take, before the request is built; the adapter maps the rest.

Subclasses implement:
    _build_client(config, kwargs)                     -> SDK client (never at import time)
    _build_request(messages, model_id, ..., config, kwargs) -> provider request dict
    _send(client, request)                            -> provider response (awaitable)
    _parse(response)                                  -> canonical result (codec.*_to_result)
    _stream(client, request)                          -> async iterator of text chunks, and last the
                                                         closing result (codec.closing_result)
"""
import abc
import logging
import threading
from collections import OrderedDict
from typing import Any, AsyncIterator, Callable, Dict, FrozenSet, List, Optional, Set

from e2a import BaseLLMAgentService, BaseObservability, resolve_config
from e2a import ModelRefusal as _E2AModelRefusal

from . import config_keys  # noqa: F401
from .codec import estimate_tokens

_log = logging.getLogger("e2a.managed")


# E2A's own since v1.6.0: raised here, it becomes status REFUSED (never retried, not a failure),
# and BaseAgent routes it to the agent's _fallback.
ModelRefusal = _E2AModelRefusal


# E2A v1.25.0 reads the closing result of a stream (stop reason, tool calls, usage); an earlier one takes
# only text. A project that pins an earlier release still runs with this package.
READS_CLOSING_RESULT = hasattr(BaseObservability, "span")


# Every value that decides which account, place and transport settings a provider client uses.
# Two calls share a client only when all of them are equal. An adapter whose _build_client reads
# another key adds it to its own `connection_keys`.
CONNECTION_KEYS = ("llm_sdk_max_retries", "llm_sdk_timeout", "aws_region", "anthropic_aws_workspace_id",
                   "azure_openai_endpoint", "azure_openai_api_key", "gcp_project", "gcp_location",
                   "gemini_api_key", "ogx_url", "ogx_api_key", "grok_api_key", "grok_api_base_url",
                   "grok_vertex_location")


_unknown_limits: Set[tuple] = set()


def log_unknown_limit(provider: str, code: Any, known: FrozenSet[str]) -> None:
    """Providers add 429 codes at any time. One that is not known is retried as throttling; it is
    logged once per process, so that a new spend limit does not stay hidden behind the retries."""
    if code and str(code) not in known | {"429"} and (provider, code) not in _unknown_limits:
        _unknown_limits.add((provider, code))
        _log.warning("%s answered HTTP 429 with the unknown code %r: treated as throttling and retried", provider, code)


def restricted_mcp_servers(servers: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """The `mcp_servers` an adapter may pass to a provider. The provider calls these tools itself, so
    neither E2A's approvals nor its checks of material tools apply: `allowed_tools` is the only limit.
    A server without a list of tool names is refused by name, before any call (EMP-051)."""
    for server in servers or []:
        allowed = server.get("allowed_tools")
        if not (isinstance(allowed, (list, tuple)) and allowed and all(isinstance(t, str) and t for t in allowed)):
            raise ValueError(f"MCP server {server.get('name')!r} in mcp_servers has no allowed_tools: list the names of the "
                             "read tools that the model may call (without a list it could call every tool of the server)")
    return list(servers or [])


class ClientCache:
    """The provider clients of one service, one per set of connection values, the least recently
    used dropped above `limit`. A dropped client is not closed: a running call may still use it.
    The keys hold credentials, as the clients do, so they are never shown or logged."""

    def __init__(self, limit: int = 32) -> None:
        self._limit, self._lock, self._clients = limit, threading.Lock(), OrderedDict()

    def get(self, connection: Any, build: Callable[[], Any]) -> Any:
        with self._lock:
            if connection not in self._clients:
                self._clients[connection] = build()
            self._clients.move_to_end(connection)
            while len(self._clients) > self._limit:
                self._clients.popitem(last=False)
            return self._clients[connection]


class ManagedLLMService(BaseLLMAgentService):
    provider: str = "abstract"
    platform: str = ""
    capabilities: FrozenSet[str] = frozenset()
    features: Dict[str, str] = {}
    connection_keys = CONNECTION_KEYS

    def __init__(self, config: Optional[Dict[str, Any]] = None, client: Any = None, **kwargs: Any) -> None:
        super().__init__(config, **kwargs)
        self._client = client               # injected in tests / offline runners; else built lazily
        self._clients = ClientCache()      # one per set of connection values: a tenant's key stays its own
        fallback = resolve_config("fallback_model_id", self._config)
        if fallback and not resolve_config("model_routes", self._config):
            self._config = {**self._config, "model_routes": [{"on": ["refusal"], "to": fallback}]}

    # ------------------------------------------------------------ provider hooks
    @abc.abstractmethod
    def _build_client(self, config: Dict[str, Any], kwargs: Dict[str, Any]) -> Any:
        """Construct the provider SDK client from resolved config (credentials come from
        the platform's own chain: IAM role, managed identity, ADC)."""

    @abc.abstractmethod
    def _build_request(self, messages: List[Dict[str, Any]], model_id: str, temperature: Optional[float],
                       max_tokens: int, tools: Optional[List[Dict[str, Any]]], stop_sequences: List[str],
                       cache_handle: Optional[str], config: Dict[str, Any], kwargs: Dict[str, Any]) -> Dict[str, Any]:
        """Map the canonical request to the provider's request parameters."""

    @abc.abstractmethod
    async def _send(self, client: Any, request: Dict[str, Any]) -> Any:
        """One unary provider call."""

    @abc.abstractmethod
    def _parse(self, response: Any) -> Dict[str, Any]:
        """Provider response -> canonical result."""

    @abc.abstractmethod
    def _stream(self, client: Any, request: Dict[str, Any]) -> AsyncIterator[Any]:
        """Async generator of text chunks; its last element is the closing result, a dict."""

    # ------------------------------------------------------------ shared plumbing
    def capabilities_for(self, config: Dict[str, Any]) -> FrozenSet[str]:
        return self.capabilities

    def _sdk_client(self, config: Dict[str, Any], kwargs: Dict[str, Any]) -> Any:
        if self._client is not None:
            return self._client
        cfg = {**self._config, **(config or {})}
        connection = tuple(self._resolve_param(k, cfg, kwargs) for k in self.connection_keys)
        return self._clients.get(connection, lambda: self._build_client(cfg, kwargs))

    def _sdk_options(self, config: Dict[str, Any], kwargs: Dict[str, Any]) -> Dict[str, Any]:
        return {"max_retries": int(self._resolve_param("llm_sdk_max_retries", config, kwargs)),
                "timeout": float(self._resolve_param("llm_sdk_timeout", config, kwargs))}

    def _param(self, key: str, config: Dict[str, Any], kwargs: Dict[str, Any]) -> Any:
        """A vendor parameter: call-time kwargs > profile config > env > default."""
        return self._resolve_param(key, config, kwargs)

    def _estimate_tokens(self, message: Dict[str, Any]) -> int:
        return estimate_tokens(message, self._config, super()._estimate_tokens)

    def _effort(self, effort: Optional[str]) -> Optional[str]:
        """Hook: E2A's reasoning_effort (minimal | low | medium | high | max) in the provider's
        vocabulary. Default: unchanged."""
        return effort

    def _unsupported(self, model_id: str) -> Dict[str, str]:
        """Hook: {parameter: reason} for `temperature` and `stop_sequences` that this model or API cannot
        use. E2A's `features` decide for a whole service; this decides for the model of the call."""
        return {}

    def _drop_unsupported(self, model_id, temperature, stop_sequences, kwargs) -> tuple:
        """(temperature, stop_sequences) without what the model cannot use. Each drop is logged as
        param_dropped, as E2A does, once per request."""
        values = {"temperature": temperature, "stop_sequences": list(stop_sequences or [])}
        log, correlation_id = kwargs.get("message_log"), kwargs.get("correlation_id")
        for param, reason in self._unsupported(model_id).items():
            if values[param] in (None, []):
                continue
            values[param] = None if param == "temperature" else []
            if not any(e.get("event") == "param_dropped" and e.get("param") == param
                       and e.get("correlation_id") == correlation_id for e in log or []):
                self._log(log, correlation_id, "WARN", "param_dropped", param=param, reason=reason)
        return values["temperature"], values["stop_sequences"]

    async def _dispatch_upstream_call(self, messages, model_id, temperature, max_tokens,
                                      tools, stop_sequences, cache_handle, config, **kwargs) -> Dict[str, Any]:
        client = self._sdk_client(config, kwargs)
        temperature, stop_sequences = self._drop_unsupported(model_id, temperature, stop_sequences, kwargs)
        request = self._build_request(messages, model_id, temperature, max_tokens, tools,
                                      stop_sequences, cache_handle, config, kwargs)
        out = self._parse(await self._send(client, request))
        if (out.get("metadata") or {}).get("stop_reason") == "refusal":
            raise ModelRefusal(self.provider, model_id, out.get("text", ""),
                               str((out.get("metadata") or {}).get("refusal_category") or ""))
        return out

    async def _dispatch_upstream_stream(self, messages, model_id, temperature, max_tokens, config, **kwargs):
        client = self._sdk_client(config, kwargs)
        temperature, stop_sequences = self._drop_unsupported(model_id, temperature, kwargs.get("stop_sequences"), kwargs)
        request = self._build_request(messages, model_id, temperature, max_tokens, kwargs.get("tools"),
                                      stop_sequences, None, config, kwargs)
        async for chunk in self._stream(client, request):
            if isinstance(chunk, str) or READS_CLOSING_RESULT:
                yield chunk
