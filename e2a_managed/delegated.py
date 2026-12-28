"""Managed agent runtimes, kept inside the E2A agent lifecycle.

The base is E2A's own since v1.6.1 (`e2a.DelegatedRuntime`): a managed runtime (Claude Managed
Agents, Bedrock AgentCore Runtime, the OpenAI Responses API with hosted tools, Vertex AI Agent
Engine, OGX's Responses API) is the model step of one agent, never a replacement for it:

    BaseAgent.run():  screen -> _prepare -> decide -> _apply_policy -> _build_messages
                      -> infer  == DelegatedRuntime: one managed session      <- delegated
                      -> _evaluate_output -> _act (io_modify) -> _confirm -> redaction

E2A enforces, for every runtime: read tools only (MaterialToolRefused), host-side tool calls
through the tool's own execute() for the request's tenant (`run_tool`), and a session bounded
by `delegated_max_turns` (DelegatedTurnLimit) and by the request deadline.

Bind a runtime to one agent with an E2A scope; the rest of the workflow keeps its own
llm_service (this replaces the earlier DelegatedAgent, which overrode a protected seam):

    config:
      scopes: {"agent:research": {"llm_service": "@delegated_runtime"}}

Each runtime here implements `_run_session(messages, config, tenant_id, session, kwargs)` and
its client. The class below adds to E2A's base what the model adapters of this package do too:
one client per set of connection values.
"""
from typing import Any, Dict, Optional

from e2a import DelegatedRuntime as _E2ADelegatedRuntime
from e2a import DelegatedTurnLimit, MaterialToolRefused, ModelRefusal

from .codec import ProviderResponseError, estimate_tokens, result
from .managed_llm import CONNECTION_KEYS, ClientCache

__all__ = ["DelegatedRuntime", "DelegatedTurnLimit", "MaterialToolRefused"]


class DelegatedRuntime(_E2ADelegatedRuntime):
    connection_keys = CONNECTION_KEYS

    def __init__(self, config: Optional[Dict[str, Any]] = None, client: Any = None, tools: Any = None,
                 **kwargs: Any) -> None:
        super().__init__(config, client, tools, **kwargs)
        self._clients = ClientCache()

    def _estimate_tokens(self, message: Dict[str, Any]) -> int:
        return estimate_tokens(message, self._config, super()._estimate_tokens)

    def _client_for(self, config: Dict[str, Any], kwargs: Dict[str, Any]) -> Any:
        if self._client is not None:                     # injected
            return self._client
        cfg = {**self._config, **(config or {})}
        connection = tuple(self._resolve_param(k, cfg, kwargs) for k in self.connection_keys)
        return self._clients.get(connection, lambda: self._build_client(cfg, kwargs))


def delegated_result(provider: str, data: Any, request_id: Optional[str] = None) -> Dict[str, Any]:
    """The canonical result of a delegated runtime's {text, usage, stop_reason} reply.
    An error object, a failed/cancelled/terminated stop, or a reply with no text
    field at all raises instead of returning empty text as a success (EMP-005);
    a refusal stop is E2A's typed ModelRefusal."""
    if not isinstance(data, dict):
        raise ProviderResponseError(provider, "malformed_response", type(data).__name__)
    error = data.get("error") or data.get("errorMessage") or data.get("error_message")
    if error:
        if isinstance(error, dict):
            detail = ": ".join(str(x) for x in (error.get("code") or error.get("status"),
                                                error.get("message")) if x)
            raise ProviderResponseError(provider, error.get("status") or error.get("code") or "error", detail)
        raise ProviderResponseError(provider, "error", str(error))
    stop = data.get("stop_reason")
    if stop is None and data.get("status") in ("failed", "cancelled", "canceled", "terminated", "error",
                                               "refusal", "incomplete", "in_progress", "running"):
        stop = data["status"]
    stop = stop or "end_turn"
    if stop == "refusal":
        raise ModelRefusal(provider, "", str(data.get("text") or "the delegated agent refused"), "refusal")
    if stop not in ("end_turn", "max_tokens", "completed", "success", "SUCCESS"):
        raise ProviderResponseError(provider, stop)
    if "text" not in data:
        raise ProviderResponseError(provider, "malformed_response", "no text field")
    usage = data.get("usage") or {}
    return result(data.get("text") or "", input_tokens=usage.get("input_tokens", 0),
                  output_tokens=usage.get("output_tokens", 0), cache_read_tokens=usage.get("cache_read_tokens", 0),
                  cache_write_tokens=usage.get("cache_write_tokens", 0), usage_reported=bool(usage),
                  stop_reason="max_tokens" if stop == "max_tokens" else "end_turn", request_id=request_id)
