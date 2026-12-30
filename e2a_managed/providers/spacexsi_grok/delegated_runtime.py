"""A Grok agent run as the delegated model step of an E2A agent, over the Responses API.

The loop is ResponsesAgentRuntime's: E2A's read tools are answered here, for the tenant of the request, and
nothing is stored at the provider. Grok's differences are those of llm_service.py; in addition the request
carries no `metadata`, which the Grok API does not support (the tenant is in E2A's own records).

    GrokAgentRuntime          Grok API; may also use remote MCP servers (read tools only)
    FoundryGrokAgentRuntime   Grok in Microsoft Foundry
"""
from ..openai_azure.delegated_runtime import ResponsesAgentRuntime
from ..openai_azure.llm_service import azure_openai_credential, azure_v1_base_url
from .llm_service import FOUNDRY_SCOPE, classify_grok_error, grok_api_client, grok_effort, grok_mcp_tools


class GrokAgentRuntime(ResponsesAgentRuntime):
    provider = "grok_responses_agent"
    wire_provider = "grok"
    highest_effort = "xhigh"

    def _build_client(self, config, kwargs):
        return grok_api_client(config, kwargs, self._resolve_param,
                               max_retries=int(self._resolve_param("llm_sdk_max_retries", config, kwargs)))

    def _classify_error(self, error):
        return classify_grok_error(error)

    def _request_metadata(self, tenant_id):
        return {}

    def _request_extras(self, config, tenant_id):
        return {"include": list(self.include)}         # Grok reasons without an effort too

    def _effort(self, effort, model_id):
        return grok_effort(effort, model_id, self.highest_effort)

    def _mcp_tools(self, config, kwargs):
        return grok_mcp_tools(self._resolve_param("mcp_servers", config, kwargs))


class FoundryGrokAgentRuntime(GrokAgentRuntime):
    highest_effort = "high"

    def _build_client(self, config, kwargs):
        from openai import AsyncOpenAI
        return AsyncOpenAI(base_url=azure_v1_base_url(self._resolve_param("azure_openai_endpoint", config, kwargs)),
                           api_key=azure_openai_credential(config, kwargs, scope=FOUNDRY_SCOPE),
                           max_retries=int(self._resolve_param("llm_sdk_max_retries", config, kwargs)))

    def _mcp_tools(self, config, kwargs):
        return []                                      # not offered for Grok in Foundry
