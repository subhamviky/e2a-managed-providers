"""A Responses-API agent run as the delegated model step of an E2A agent.

The Responses API runs a hosted tool loop: remote MCP tools are called by the service
itself; function tools come back to the caller. This runtime:
  * offers the E2A agent's READ tools as function tools and answers each call host-side
    (tenant-scoped execute(), typed outcome) in the next request;
  * optionally adds remote MCP servers (`mcp_servers`, each with its `allowed_tools`: read tools only, because require_approval is never);
  * stops at `delegated_max_turns` round trips; the E2A request deadline bounds the whole run.

The same class drives OpenAI on Azure and OGX's OpenAI-compatible Responses API
(the ogx profile binds a subclass that changes the client and adds OGX's tenant header).
"""
from typing import Any, Dict, List

from e2a import ModelRefusal

from ...codec import (messages_to_openai_responses, openai_responses_to_result, tools_to_openai_responses,
                      with_usage_of)
from ...delegated import DelegatedRuntime
from .llm_service import azure_openai_credential, azure_v1_base_url, classify_openai_error, mcp_tools


class ResponsesAgentRuntime(DelegatedRuntime):
    provider = "openai_responses_agent"
    wire_provider = "openai"                      # whose encrypted reasoning the calls carry
    include = ("reasoning.encrypted_content",)    # nothing is stored: the reasoning travels with the calls

    def _build_client(self, config, kwargs):
        from openai import AsyncOpenAI
        return AsyncOpenAI(base_url=azure_v1_base_url(self._resolve_param("azure_openai_endpoint", config, kwargs)),
                           api_key=azure_openai_credential(config, kwargs),
                           max_retries=int(self._resolve_param("llm_sdk_max_retries", config, kwargs)))

    def _classify_error(self, error):
        return classify_openai_error(error)

    def _request_extras(self, config, tenant_id) -> Dict[str, Any]:
        """SDK-level extras (extra_headers / extra_body) a platform adds to every request."""
        return {}

    def _request_metadata(self, tenant_id) -> Dict[str, Any]:
        return {"metadata": {"tenant_id": str(tenant_id)}}

    def _effort(self, effort, model_id):
        return "high" if effort == "max" else effort            # as OpenAIResponsesLLMService._effort

    def _mcp_tools(self, config, kwargs) -> List[Dict[str, Any]]:
        return mcp_tools(self._resolve_param("mcp_servers", config, kwargs))

    def _model(self, config, kwargs) -> str:
        return self._resolve_param("delegated_runtime_id", config, kwargs) or \
            self._resolve_param("model_id", config, kwargs)

    async def _run_session(self, messages: List[Dict[str, Any]], config, tenant_id, session, kwargs) -> Dict[str, Any]:
        cfg = {**self._config, **(config or {})}
        client = self._client_for(cfg, kwargs)
        instructions, items = messages_to_openai_responses(messages, self.wire_provider)
        tools = tools_to_openai_responses(self.tool_declarations()) + \
            self._mcp_tools(cfg, kwargs)
        model = self._model(cfg, kwargs)
        effort = self._effort(self._resolve_param("reasoning_effort", cfg, kwargs), model)
        used: List[Dict[str, Any]] = []
        while True:                                     # run_tool raises DelegatedTurnLimit past the budget
            req: Dict[str, Any] = {"model": model, "input": items, "store": False,
                                   **self._request_metadata(tenant_id)}
            if instructions:
                req["instructions"] = instructions
            if tools:
                req["tools"] = tools
            if effort:
                req["reasoning"] = {"effort": effort}
                if self.include:
                    req["include"] = list(self.include)
            req.update(self._request_extras(cfg, tenant_id))
            out = openai_responses_to_result(await client.responses.create(**req),     # raises on failed (EMP-005)
                                             provider=self.wire_provider)
            if out["metadata"].get("stop_reason") == "refusal":
                raise ModelRefusal(self.provider, str(req.get("model", "")), out.get("text", ""),
                                   str(out["metadata"].get("refusal_category") or ""))
            used.append(out.get("usage") or {})
            calls = out.get("tool_calls") or []
            if not calls:
                return with_usage_of(out, used)
            # replay the calls with the reasoning that led to them, then their outputs
            items += messages_to_openai_responses([{"role": "assistant", "tool_calls": calls}], self.wire_provider)[1]
            for call in calls:
                items.append({"type": "function_call_output", "call_id": call["id"],
                              "output": await self.run_tool(call["name"], call["arguments"], tenant_id, cfg, session)})
