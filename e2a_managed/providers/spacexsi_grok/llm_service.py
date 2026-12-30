"""Grok models of SpaceXSI (formerly xAI), over the Responses API, on four routes.

Grok serves the OpenAI-compatible Responses API on its own endpoint, and Microsoft, AWS and Google serve
the same wire for the Grok models they operate. So these adapters are the Responses adapter of this
package (openai_azure) with Grok's differences, through the official `openai` SDK:

    GrokAPILLMService       Grok API, https://api.grok.com/v1            key XAI_API_KEY
    FoundryGrokLLMService   Microsoft Foundry, <resource>/openai/v1      Entra ID or key; model = deployment name
    BedrockGrokLLMService   Amazon Bedrock, bedrock-runtime /openai/v1   AWS credentials (SigV4), geo or global id
    VertexGrokLLMService    Google Cloud, /endpoints/openapi             Application Default Credentials

What differs from the OpenAI models
  * reasoning.effort: `max` is `xhigh` where the model has it (Grok 4.6 and later), `minimal` is `low`.
    On Google Cloud the two pages of the documentation disagree, so no effort is sent there.
  * the encrypted reasoning is asked for in every call, because Grok reasons without an effort too. It
    returns only to Grok: another provider's reasoning is never sent, nor Grok's to another provider.
  * remote MCP tools exist on the Grok API only. It knows no `require_approval`, so a server that asks for
    one is refused here instead of being called without it.
  * images are PNG, JPEG or WebP, by data or https URL. Documents are refused: a file input starts a
    search loop on the provider's side.
  * the error body is {"code": ..., "error": "<text>"}; the SDK keeps only the text, so the code is read
    from the HTTP answer.
  * web search and X search are not offered: they send parts of a prompt to a search outside E2A's control.
"""
import asyncio
import threading
from typing import Any, Dict, FrozenSet, List, Optional

from ...capabilities import Capability as C
from ...codec import RATE_LIMIT_CODES
from ...managed_llm import log_unknown_limit
from ..openai_azure.llm_service import (AzureOpenAIResponsesLLMService, OpenAIResponsesLLMService,
                                        classify_streamed_error, mcp_tools, openai_error_code)

FOUNDRY_SCOPE = "https://ai.azure.com/.default"        # the scope that Microsoft documents for Grok
_LOW_TO_XHIGH = ("low", "medium", "high", "xhigh")


def grok_effort(effort: Optional[str], model_id: str, highest: str = "xhigh") -> Optional[str]:
    """E2A's effort (minimal | low | medium | high | max) as a level that the model takes. Its lowest
    level is `low`; a level that it lacks at the top becomes its highest one."""
    if not effort:
        return None
    model = str(model_id)
    top = "medium" if "grok-4.3" in model else "high" if "grok-4.5" in model else highest
    wanted = {"minimal": "low", "max": "xhigh"}.get(effort, effort)
    if wanted not in _LOW_TO_XHIGH:
        return wanted
    return _LOW_TO_XHIGH[min(_LOW_TO_XHIGH.index(wanted), _LOW_TO_XHIGH.index(top))]


def grok_error_code(error: BaseException) -> Optional[str]:
    """The code of an error of the Grok API. The SDK reduces its body to the text under `error`."""
    code, _ = openai_error_code(error)
    if code:
        return str(code)
    try:
        body = error.response.json()                   # type: ignore[attr-defined]
    except Exception:                                  # no HTTP answer, or no JSON in it
        return None
    code = body.get("code") if isinstance(body, dict) else None
    return str(code) if code else None


def classify_grok_error(error: BaseException):
    """E2A's classification. Every 429 is throttling: Grok documents no code for spent credits, so an
    unknown one is logged once. A wrong key is HTTP 400 on this API, which E2A does not retry either."""
    if getattr(error, "status_code", None) == 429:
        log_unknown_limit("grok", grok_error_code(error), RATE_LIMIT_CODES)
    return classify_streamed_error(error)


def grok_mcp_tools(servers: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The remote MCP servers for the Grok API, which has no `require_approval`."""
    for server in servers or []:
        if server.get("require_approval", "never") != "never":
            raise ValueError(f"MCP server {server.get('name')!r} asks for require_approval, which the Grok API does not "
                             "support: it would call the tools without an approval. Use an E2A tool instead")
    return [{k: v for k, v in tool.items() if k != "require_approval"} for tool in mcp_tools(servers)]


def grok_api_client(config: Dict[str, Any], kwargs: Dict[str, Any], resolve, **options: Any):
    from openai import AsyncOpenAI
    key = resolve("grok_api_key", config, kwargs)
    if not key:                 # else the SDK would send OPENAI_API_KEY to this endpoint
        raise ValueError("grok_api_key (XAI_API_KEY) is not set: the Grok API needs an API key")
    return AsyncOpenAI(base_url=str(resolve("grok_api_base_url", config, kwargs)).rstrip("/"), api_key=key, **options)


class GrokResponsesLLMService(OpenAIResponsesLLMService):
    """The Responses wire with Grok's differences, independent of who hosts it."""
    provider = "grok"
    capabilities: FrozenSet[str] = frozenset({C.TOOL_USE, C.STRUCTURED_OUTPUT, C.STREAMING, C.PROMPT_CACHING,
                                              C.REASONING_EFFORT, C.REFUSAL_FALLBACK})
    highest_effort = "xhigh"

    def _effort(self, effort):
        return effort                                  # what the model takes is decided with the model id, below

    def _classify_error(self, error):
        return classify_grok_error(error)

    def _unsupported(self, model_id):
        return {"stop_sequences": "Grok models reject the stop parameter"}

    def _mcp_tools(self, config, kwargs):
        return []                                      # the clouds do not offer remote MCP tools for Grok

    def _build_request(self, messages, model_id, temperature, max_tokens, tools, stop_sequences,
                       cache_handle, config, kwargs) -> Dict[str, Any]:
        req = super()._build_request(messages, model_id, temperature, max_tokens, tools, stop_sequences,
                                     cache_handle, config, kwargs)
        if "reasoning" in req:
            req["reasoning"] = {"effort": grok_effort(req["reasoning"]["effort"], model_id, self.highest_effort)}
        if not req["store"]:
            req["include"] = ["reasoning.encrypted_content"]
        return req


class GrokAPILLMService(GrokResponsesLLMService):
    platform = "grok_api"
    capabilities: FrozenSet[str] = GrokResponsesLLMService.capabilities | {C.MCP_CONNECTOR}

    def _mcp_tools(self, config, kwargs):
        return grok_mcp_tools(self._param("mcp_servers", config, kwargs))

    def _build_client(self, config, kwargs):
        return grok_api_client(config, kwargs, self._param, **self._sdk_options(config, kwargs))


class FoundryGrokLLMService(GrokResponsesLLMService, AzureOpenAIResponsesLLMService):
    """Grok operated by Microsoft: the client and the content filter of the Azure adapter, Grok's request.
    Microsoft lists low, medium and high for the Responses API, so `max` is `high` here."""
    platform = "azure_ai_foundry"
    token_scope = FOUNDRY_SCOPE
    highest_effort = "high"


class BedrockGrokLLMService(GrokResponsesLLMService):
    """Grok operated by AWS. The SDK signs each request with the AWS credentials of the process, or sends
    the Bedrock API key of AWS_BEARER_TOKEN_BEDROCK when that is set. Grok 4.7 is served only through a geo
    or global inference profile (us.xai.grok-4.7, global.xai.grok-4.7)."""
    platform = "bedrock"

    def _build_client(self, config, kwargs):
        from openai import AsyncOpenAI
        from openai.providers import bedrock
        region = self._param("aws_region", config, kwargs)
        return AsyncOpenAI(provider=bedrock(endpoint="runtime", region=region,
                                            base_url=f"https://bedrock-runtime.{region}.amazonaws.com/openai/v1"),
                           **self._sdk_options(config, kwargs))


class AdcTokenProvider:
    """The access token of Application Default Credentials for each request, renewed before it expires."""

    def __init__(self) -> None:
        self._lock, self._credentials = threading.Lock(), None

    def _token(self) -> str:
        import google.auth
        import google.auth.transport.requests
        with self._lock:
            if self._credentials is None:
                self._credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
            if not self._credentials.valid:
                self._credentials.refresh(google.auth.transport.requests.Request())
            return self._credentials.token

    async def __call__(self) -> str:
        return await asyncio.to_thread(self._token)


class VertexGrokLLMService(GrokResponsesLLMService):
    """Grok operated by Google Cloud. Its reasoning page says that Grok models take no reasoning_effort and
    its model page lists reasoning, so E2A drops the effort (param_dropped) and the model's default applies."""
    platform = "vertex_ai"
    capabilities: FrozenSet[str] = GrokResponsesLLMService.capabilities - {C.REASONING_EFFORT}
    features = {"structured_output": "native", "reasoning": "none"}

    def _effort(self, effort):
        return None

    def _build_client(self, config, kwargs):
        from openai import AsyncOpenAI
        project = self._param("gcp_project", config, kwargs)
        if not project:
            raise ValueError("gcp_project (GOOGLE_CLOUD_PROJECT) is not set: the endpoint of Grok on Google Cloud needs it")
        location = self._param("grok_vertex_location", config, kwargs)
        return AsyncOpenAI(base_url=f"https://aiplatform.googleapis.com/v1/projects/{project}/locations/{location}"
                                    "/endpoints/openapi",
                           api_key=AdcTokenProvider(), **self._sdk_options(config, kwargs))
