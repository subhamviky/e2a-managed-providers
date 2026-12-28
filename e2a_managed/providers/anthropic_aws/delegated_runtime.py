"""Claude Managed Agents as the delegated model step of an E2A agent.

Available on Claude Platform on AWS (and Anthropic's own API); not on Amazon Bedrock,
where the AgentCore Runtime (clouds.aws.bedrock.AgentCoreRuntime) plays this role.

The agent and its environment are control-plane resources, version-controlled under
`managed_agents/` and synced by CI with `ant apply` (the IaC for this service). This
class is the data plane: one session per E2A inference, created from the stored agent
id (`delegated_runtime_id`) and environment (`delegated_runtime_environment`).

The agent's built-in toolset is switched off in its definition; it may only call the
custom tools declared there, which are the E2A agent's READ tools. Each
`agent.custom_tool_use` event is executed host-side through the tool's execute()
(tenant-scoped, typed outcome) and answered with `user.custom_tool_result`, so no
credential or system-of-record access ever reaches the Anthropic-hosted sandbox. Any
tool call that would need approval is denied: nobody is watching an E2A request.

`delegated_runtime_version` pins the version of the agent. Without it a session uses the latest one: a
warning says so once, and `delegated_runtime_version_required` refuses to start.

A session that has not ended when E2A gives up (turn limit, deadline, cancellation, error) is
sent `user.interrupt`.
"""
import asyncio
import logging
from typing import Any, Dict, List, Optional, Set

from e2a import ModelRefusal

from ...codec import ProviderResponseError, claude_usage, result, user_text_and_parts, with_usage_of
from ...delegated import DelegatedRuntime
from .llm_service import classify_claude_error

_log = logging.getLogger("e2a.managed")

_unpinned: Set[str] = set()        # agent ids that the warning was given for
INTERRUPT_TIMEOUT = 5.0            # seconds that stopping an abandoned session may add to a request


class ClaudeManagedAgentsRuntime(DelegatedRuntime):
    provider = "anthropic_managed_agents"

    def __init__(self, config: Optional[Dict[str, Any]] = None, *args: Any, **kwargs: Any) -> None:
        super().__init__(config, *args, **kwargs)
        self._agent(self._config, {})                 # EMP-035: refused, or warned about, at start

    def _agent(self, config: Dict[str, Any], kwargs: Dict[str, Any]) -> Any:
        """The agent of a session: the id with `delegated_runtime_version`, or the id alone, which means the
        version that is the latest when the session starts. An id given for one call needs its own version."""
        agent_id = self._resolve_param("delegated_runtime_id", config, kwargs)
        own_id = kwargs.get("delegated_runtime_id") not in (None, config.get("delegated_runtime_id"))
        version = kwargs.get("delegated_runtime_version") if own_id else \
            self._resolve_param("delegated_runtime_version", config, kwargs)
        if version is not None:
            if int(version) < 1:
                raise ValueError(f"delegated_runtime_version must be 1 or higher, not {version}")
            return {"type": "agent", "id": agent_id, "version": int(version)}
        if agent_id:
            if self._resolve_param("delegated_runtime_version_required", config, kwargs):
                raise ValueError(f"delegated_runtime_version (DELEGATED_RUNTIME_VERSION) is not set for the managed agent "
                                 f"{agent_id}, and delegated_runtime_version_required is on")
            if agent_id not in _unpinned:
                _unpinned.add(agent_id)
                _log.warning("Claude managed agent %s has no delegated_runtime_version: every session uses its latest "
                             "version, so a change of the agent reaches the application without a release", agent_id)
        return agent_id

    def _build_client(self, config, kwargs):
        from anthropic import AsyncAnthropicAWS
        return AsyncAnthropicAWS(aws_region=self._resolve_param("aws_region", config, kwargs),
                                 workspace_id=self._resolve_param("anthropic_aws_workspace_id", config, kwargs),
                                 max_retries=int(self._resolve_param("llm_sdk_max_retries", config, kwargs)))

    def _classify_error(self, error):
        return classify_claude_error(error)

    async def _interrupt(self, client, session_id: str) -> None:
        """Tell a session that E2A no longer waits for to stop: it would go on working, and costing money.
        Best effort and short. A failure is logged; it never replaces the error that ended the request."""
        try:
            async with asyncio.timeout(INTERRUPT_TIMEOUT):
                await client.beta.sessions.events.send(session_id=session_id, events=[{"type": "user.interrupt"}])
        except Exception as error:
            _log.warning("Claude Managed Agents session %s was not interrupted (%s): it may still be running",
                         session_id, type(error).__name__)

    async def _run_session(self, messages: List[Dict[str, Any]], config, tenant_id, session, kwargs) -> Dict[str, Any]:
        cfg = {**self._config, **(config or {})}
        client = self._client_for(cfg, kwargs)
        content, agent = user_text_and_parts(messages), self._agent(cfg, kwargs)      # refused here, nothing is sent
        managed = await client.beta.sessions.create(
            agent=agent,
            environment_id=self._resolve_param("delegated_runtime_environment", cfg, kwargs),
            title=f"e2a {tenant_id} {kwargs.get('correlation_id', '')}".strip(),
            metadata={"tenant_id": str(tenant_id), "correlation_id": str(kwargs.get("correlation_id", ""))})
        texts: List[str] = []
        used: List[Dict[str, Any]] = []
        stop, retried = None, ""
        ended = False
        try:
            async with client.beta.sessions.events.stream(session_id=managed.id) as stream:      # stream first
                await client.beta.sessions.events.send(session_id=managed.id, events=[
                    {"type": "user.message", "content": content}])
                async for event in stream:
                    kind = event.type
                    if kind == "agent.message":
                        texts += [b.text for b in event.content if getattr(b, "type", "") == "text"]
                    elif kind == "agent.custom_tool_use":
                        # E2A counts the round trip against delegated_max_turns (DelegatedTurnLimit)
                        output = await self.run_tool(event.name, dict(event.input or {}), tenant_id, cfg, session)
                        await client.beta.sessions.events.send(session_id=managed.id, events=[{
                            "type": "user.custom_tool_result", "custom_tool_use_id": event.id,
                            "content": [{"type": "text", "text": output}]}])
                    elif kind in ("agent.tool_use", "agent.mcp_tool_use") and \
                            getattr(event, "evaluated_permission", None) == "ask":
                        await client.beta.sessions.events.send(session_id=managed.id, events=[{
                            "type": "user.tool_confirmation", "tool_use_id": event.id, "result": "deny"}])
                    elif kind == "span.model_request_end":
                        usage = getattr(event, "model_usage", None) or getattr(event, "usage", None)
                        used.append({k: int(v or 0) for k, v in claude_usage(usage).items() if k != "usage_reported"}
                                    if usage else {})
                    elif kind == "session.status_idle":
                        reason = getattr(getattr(event, "stop_reason", None), "type", "end_turn")
                        if reason == "requires_action":
                            continue
                        ended = True
                        if reason == "refusal":
                            raise ModelRefusal(self.provider, "", "\n".join(t for t in texts if t)
                                               or "the managed agent refused", "refusal")
                        if reason not in ("end_turn", "budget_reached"):
                            raise ProviderResponseError(self.provider, reason, retried)
                        stop = "max_tokens" if reason == "budget_reached" else "end_turn"
                        break
                    elif kind == "session.status_terminated":
                        ended = True
                        # A terminated session's partial text is not an answer (EMP-005).
                        raise ProviderResponseError(self.provider, "session_terminated", retried)
                    elif kind in ("session.error", "error"):
                        error = getattr(event, "error", None)
                        name, message = getattr(error, "type", None) or kind, str(getattr(error, "message", "") or "")
                        retry = getattr(getattr(error, "retry_status", None), "type", None)
                        if retry == "retrying":
                            retried = f"after {name}: {message}"     # the platform tries again: how the session ends decides
                            continue
                        ended = retry == "terminal"
                        raise ProviderResponseError(self.provider, name, message)
        finally:                                      # also when the request is cancelled or out of time
            if not ended:
                await self._interrupt(client, managed.id)
        if stop is None:                              # the stream broke off before the session finished
            raise ProviderResponseError(self.provider, "stream_ended_before_session_idle", retried)
        return with_usage_of(result("\n".join(t for t in texts if t), stop_reason=stop, request_id=managed.id,
                                    usage_reported=False), used)
