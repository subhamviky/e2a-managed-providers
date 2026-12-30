"""Every configuration key this package adds, registered in E2A's central registry.

E2A rule 1: no class reads os.getenv() or hard-codes a default; it calls
resolve_config(key, config, kwargs). The order is the framework's own and is never
changed here:

    call-time kwargs  >  config dict (the provider profile)  >  environment  >  default

So any vendor-managed parameter (an effort level, a guardrail version, a deployment
name) can be passed as a keyword to the inherited public method of the class that uses
it (BaseAgent.run(), process_inference(), retrieve(), execute() ...), and that value
wins over the profile and the environment for that one call.

Keys are registered when this module is imported (e2a_managed/__init__ imports it).

Keys E2A owns are not registered here: provider_profile (E2A 1.6.0), reasoning_effort,
guardrail_fields and delegated_max_turns (E2A 1.6.1); the cloud infrastructure keys (aws_region,
gcp_project, the DynamoDB tables, Cosmos DB and Firestore names) are e2a-adapters' (1.7.0).
"""
import json
from typing import Any, List

from e2a import ConfigKey, register_config_key

import e2a_adapters  # noqa: F401  (registers the cloud infrastructure keys this package's classes also read)


def _bool(v: Any) -> bool:
    return v if isinstance(v, bool) else str(v).strip().lower() in ("true", "1", "yes", "on")


def strict_bool(v: Any) -> bool:
    """For a setting that protects something: a value that is neither yes nor no is an error, not "off"."""
    if isinstance(v, bool):
        return v
    text = str(v).strip().lower()
    if text in ("true", "1", "yes", "on"):
        return True
    if text in ("false", "0", "no", "off", ""):
        return False
    raise ValueError(f"expected true or false, got {v!r}")


def required_unless_false(v: Any) -> bool:
    """For a protection that is on by default: only a clear "false" switches it off, an empty value does not."""
    return True if str(v).strip() == "" else strict_bool(v)


def _list(v: Any) -> List[Any]:
    if isinstance(v, (list, tuple)):
        return list(v)
    text = str(v).strip()
    if not text:
        return []
    if text.startswith("["):
        return json.loads(text)
    return [x.strip() for x in text.split(",") if x.strip()]


def _opt_int(v: Any):
    return None if v in (None, "") else int(v)


_COMMON = "Managed providers — common"
_AWS = "Managed providers — Anthropic / OGX on AWS"
_AZURE = "Managed providers — OpenAI on Azure"
_GCP = "Managed providers — Google on Vertex AI"
_OGX = "Managed providers — OGX (formerly Llama Stack)"
_GROK = "Managed providers — SpaceXSI (Grok)"

MANAGED_KEYS = [
    # ---- common: profile selection and who owns which runtime concern
    ConfigKey("llm_sdk_max_retries", "LLM_SDK_MAX_RETRIES", 0, int, _COMMON,
              "Provider SDK retries. 0: E2A (v1.5.1+) retries model calls by error class, honouring "
              "Retry-After within the deadline, so it is the only retry authority (no double retry)"),
    ConfigKey("model_retirement_warn_days", "MODEL_RETIREMENT_WARN_DAYS", 90, int, _COMMON,
              "lifecycle check — warn when a configured model retires within this many days "
              "(a retired model fails the release)"),
    ConfigKey("llm_sdk_timeout", "LLM_SDK_TIMEOUT", 60.0, float, _COMMON,
              "ManagedLLMService — SDK HTTP timeout; the E2A deadline still bounds every call"),
    ConfigKey("release_rag_eval_required", "RELEASE_RAG_EVAL_REQUIRED", True, required_unless_false, _COMMON,
              "ManagedReleasePipeline — False: a project with nothing to evaluate needs no rag_eval function; an empty value counts as True, any other word is an error. E2A's release_gate_allow_missing_evals covers this and missing attack cases"),
    ConfigKey("fallback_model_id", "LLM_FALLBACK_MODEL_ID", None, str, _COMMON,
              "ManagedLLMService — the model a refusal is routed to: becomes E2A's model_routes [{on: [refusal], to: <id>}] when model_routes is not set (E2A 1.6.1)"),
    ConfigKey("mcp_servers", "MCP_SERVERS", [], _list, _COMMON,
              "provider MCP connector — [{name, url, allowed_tools, token_env}] remote MCP servers the model may call; allowed_tools (the names of the read tools) is required"),
    ConfigKey("require_user", "MCP_GATEWAY_REQUIRE_USER", False, strict_bool, _COMMON,
              "MCP gateway tools — True: refuse a call without gateway_token (the user's token) instead of using the configured technical identity; nothing is sent. In a governed E2A workflow or agent the token comes from `with gateway_user(token, tenant_id=...)` (E2A v1.28.0). Leave the setting off for jobs without a person"),
    ConfigKey("embedding_model_id", "EMBEDDING_MODEL_ID", None, str, _COMMON,
              "Managed embedding models — provider model / deployment id"),
    ConfigKey("embedding_dimensions", "EMBEDDING_DIMENSIONS", None, _opt_int, _COMMON,
              "Managed embedding models — output dimensions where the model supports it"),
    ConfigKey("vector_index_name", "VECTOR_INDEX_NAME", "e2a-knowledge", str, _COMMON,
              "Managed vector indexes — index / collection name (the tenant namespace is added)"),
    ConfigKey("chunk_max_chars", "CHUNK_MAX_CHARS", None, _opt_int, _COMMON,
              "ParagraphIndexingPipeline — a longer paragraph is split; unset: 3 characters for each token the embedding model accepts (Titan V2 24576, gemini-embedding-001 6144), no limit for an unknown model; 0: no limit. Chinese or Japanese text needs about a third"),
    ConfigKey("chunk_overlap_chars", "CHUNK_OVERLAP_CHARS", 200, int, _COMMON,
              "ParagraphIndexingPipeline — characters that a piece of a split paragraph repeats from the one before (at most a quarter of the limit)"),
    ConfigKey("chunk_join_headings", "CHUNK_JOIN_HEADINGS", False, _bool, _COMMON,
              "ParagraphIndexingPipeline — True: a Markdown heading is a part of the text that follows it. This changes the chunks: ingest all documents again"),
    ConfigKey("rerank_model_id", "RERANK_MODEL_ID", None, str, _COMMON,
              "Managed rerankers — provider rerank model"),
    ConfigKey("delegated_runtime_id", "DELEGATED_RUNTIME_ID", None, str, _COMMON,
              "Delegated runtimes — managed agent id / runtime ARN / engine resource"),
    ConfigKey("delegated_runtime_environment", "DELEGATED_RUNTIME_ENVIRONMENT", None, str, _COMMON,
              "Delegated runtimes — environment / endpoint qualifier"),
    ConfigKey("otel_service_name", "OTEL_SERVICE_NAME", "e2a-service", str, _COMMON,
              "ManagedObservability — service.name resource attribute"),
    ConfigKey("otel_metrics_tenant_label", "OTEL_METRICS_TENANT_LABEL", False, _bool, _COMMON,
              "ManagedObservability — add tenant_id as a label to the model metrics. Only with few tenants: every tenant makes its own time series"),
    ConfigKey("otlp_endpoint", "OTEL_EXPORTER_OTLP_ENDPOINT", None, str, _COMMON,
              "ManagedObservability — OTLP collector (ADOT, Azure Monitor agent, Cloud Trace collector)"),

    ConfigKey("image_token_estimate", "IMAGE_TOKEN_ESTIMATE", 1600, int, _COMMON,
              "context budget and quota — tokens counted for one image of a message before the call (the provider's own count follows with the answer)"),
    ConfigKey("document_token_estimate", "DOCUMENT_TOKEN_ESTIMATE", 10000, int, _COMMON,
              "context budget and quota — tokens counted for one document (PDF) of a message before the call; raise it for long documents"),

    # ---- AWS (Anthropic on Bedrock / Claude Platform on AWS, OGX on AWS)
    ConfigKey("anthropic_aws_workspace_id", "ANTHROPIC_AWS_WORKSPACE_ID", None, str, _AWS,
              "ClaudePlatformAWSLLMService — workspace of Claude Platform on AWS"),
    ConfigKey("anthropic_betas", "ANTHROPIC_BETAS", [], _list, _AWS,
              "Claude adapters — extra beta flags (e.g. mcp-client-2025-11-20)"),
    ConfigKey("delegated_runtime_version", "DELEGATED_RUNTIME_VERSION", None, _opt_int, _AWS,
              "ClaudeManagedAgentsRuntime — the version of the managed agent delegated_runtime_id that every session uses; unset: its latest version, with a warning"),
    ConfigKey("delegated_runtime_version_required", "DELEGATED_RUNTIME_VERSION_REQUIRED", False, strict_bool, _AWS,
              "ClaudeManagedAgentsRuntime — True: refuse to start with an agent id and no delegated_runtime_version (for production)"),
    ConfigKey("bedrock_guardrail_id", "BEDROCK_GUARDRAIL_ID", None, str, _AWS, "BedrockGuardrailStage"),
    ConfigKey("bedrock_guardrail_version", "BEDROCK_GUARDRAIL_VERSION", "DRAFT", str, _AWS, "BedrockGuardrailStage"),
    ConfigKey("bedrock_knowledge_base_id", "BEDROCK_KNOWLEDGE_BASE_ID", None, str, _AWS,
              "BedrockKnowledgeBaseRAGPipeline — fully managed retrieval"),
    ConfigKey("bedrock_knowledge_base_type", "BEDROCK_KNOWLEDGE_BASE_TYPE", "vector", str, _AWS,
              "BedrockKnowledgeBaseRAGPipeline — 'vector' (with its own vector store) or 'managed'"),
    ConfigKey("bedrock_knowledge_base_user_required", "BEDROCK_KNOWLEDGE_BASE_USER_REQUIRED", True, required_unless_false, _AWS,
              "BedrockKnowledgeBaseRAGPipeline — a managed knowledge base is searched only with retrieve(user_id=...); False: also without, for documents without rights of their own"),
    ConfigKey("s3_vector_bucket", "S3_VECTOR_BUCKET", None, str, _AWS, "S3VectorsIndex"),
    ConfigKey("bedrock_prompt_arn_prefix", "BEDROCK_PROMPT_ARN_PREFIX", None, str, _AWS,
              "BedrockPromptRegistry — prompt ids are resolved under this ARN prefix"),
    ConfigKey("agentcore_gateway_url", "AGENTCORE_GATEWAY_URL", None, str, _AWS,
              "AgentCore Gateway — the managed MCP endpoint in front of the E2A MCP servers"),

    # ---- Azure (OpenAI on Azure AI Foundry)
    ConfigKey("azure_openai_endpoint", "AZURE_OPENAI_ENDPOINT", None, str, _AZURE,
              "Azure OpenAI v1 API — https://<resource>.openai.azure.com (the /openai/v1/ route is added)"),
    ConfigKey("azure_openai_api_key", "AZURE_OPENAI_API_KEY", None, str, _AZURE,
              "Azure OpenAI — key auth; leave unset to use Entra ID (managed identity)", secret=True),
    ConfigKey("openai_store_responses", "OPENAI_STORE_RESPONSES", False, _bool, _AZURE,
              "Responses API `store` — False keeps no server-side copy unless a delegated runtime needs it"),
    ConfigKey("azure_search_endpoint", "AZURE_SEARCH_ENDPOINT", None, str, _AZURE, "AzureAISearchIndex"),
    ConfigKey("azure_search_api_key", "AZURE_SEARCH_API_KEY", None, str, _AZURE, "AzureAISearchIndex", secret=True),
    ConfigKey("azure_search_semantic_config", "AZURE_SEARCH_SEMANTIC_CONFIG", "default", str, _AZURE,
              "AzureAISearchIndex — semantic ranker configuration"),
    ConfigKey("azure_search_filter_fields", "AZURE_SEARCH_FILTER_FIELDS", [], _list, _AZURE,
              "AzureAISearchIndex — metadata fields that the index has as filterable Edm.String fields; they are written with each chunk and can be used in retrieve(filter=...)"),
    ConfigKey("azure_search_candidates", "AZURE_SEARCH_CANDIDATES", 50, int, _AZURE,
              "AzureAISearchIndex — nearest passages (k) that go into the fusion and to the semantic ranker, at least top_k"),
    ConfigKey("azure_content_safety_endpoint", "AZURE_CONTENT_SAFETY_ENDPOINT", None, str, _AZURE,
              "AzureContentSafetyStage — Prompt Shields + text analysis"),
    ConfigKey("azure_content_safety_key", "AZURE_CONTENT_SAFETY_KEY", None, str, _AZURE,
              "AzureContentSafetyStage", secret=True),
    ConfigKey("azure_apim_subscription_key", "AZURE_APIM_SUBSCRIPTION_KEY", None, str, _AZURE,
              "API Management as MCP gateway", secret=True),

    # ---- Google Cloud (Gemini on Vertex AI)
    ConfigKey("gcp_location", "GOOGLE_CLOUD_LOCATION", "us-central1", str, _GCP, "every Google client"),
    ConfigKey("vertex_index_endpoint", "VERTEX_INDEX_ENDPOINT", None, str, _GCP,
              "VertexVectorSearchIndex — projects/../indexEndpoints/.. (query)"),
    ConfigKey("vertex_deployed_index_id", "VERTEX_DEPLOYED_INDEX_ID", None, str, _GCP, "VertexVectorSearchIndex"),
    ConfigKey("vertex_index", "VERTEX_INDEX", None, str, _GCP,
              "VertexVectorSearchIndex — projects/../indexes/.. (streaming upsert)"),
    ConfigKey("vertex_ranking_config", "VERTEX_RANKING_CONFIG", "default_ranking_config", str, _GCP,
              "VertexRankingReranker — Vertex AI Ranking API config"),
    ConfigKey("model_armor_template", "MODEL_ARMOR_TEMPLATE", None, str, _GCP,
              "ModelArmorStage — projects/../locations/../templates/.."),
    ConfigKey("vertex_agent_engine", "VERTEX_AGENT_ENGINE", None, str, _GCP,
              "VertexAgentEngineRuntime — projects/../reasoningEngines/.."),
    ConfigKey("vertex_delete_ids", "VERTEX_DELETE_IDS", [], _list, _GCP,
              "VertexVectorSearchIndex.delete — the chunk ids (or full datapoint ids) of documents "
              "indexed by another process, whose ids this process did not write: a mapping "
              "{doc_id: [chunk ids]} in the config dict, or a list, of which only the ids "
              "'<doc>#..' of the document being deleted apply"),
    ConfigKey("vertex_max_chunks_per_doc", "VERTEX_MAX_CHUNKS_PER_DOC", 256, int, _GCP,
              "VertexVectorSearchIndex.delete — how many paragraph-chunker ids ('<doc>#0..N') to "
              "remove for a document this process did not write and vertex_delete_ids does not name. A deletion is then reported in failed_keys, because more may be left"),

    # ---- Google (Gemini Developer API, GCP-01): the free-tier route to Gemini
    ConfigKey("gemini_api_key", "GEMINI_API_KEY", None, str, _GCP,
              "GeminiAPILLMService / GeminiAPIEmbeddingModel — AI Studio key (Secret Manager on Cloud Run)", secret=True),
    ConfigKey("gemini_max_requests_per_day", "GEMINI_MAX_REQUESTS_PER_DAY", 0, int, _GCP,
              "GeminiAPILLMService — per-process daily request budget (free tier); 0 = no budget; over it: HTTP 429"),

    # ---- OGX (formerly Llama Stack): the customer-run server in front of Llama or any model
    ConfigKey("ogx_url", "OGX_URL", "http://localhost:8321", str, _OGX,
              "every OGX client (the OpenAI SDK at <url>/v1)"),
    ConfigKey("ogx_api_key", "OGX_API_KEY", None, str, _OGX,
              "OGX's own API key, when the server's auth uses one", secret=True),
    ConfigKey("ogx_service_tenant", "OGX_SERVICE_TENANT", "e2a-service", str, _OGX,
              "OGX tenant (x-tenant-id) for calls that carry no request tenant: embeddings, prompts"),
    ConfigKey("ogx_search_mode", "OGX_SEARCH_MODE", "hybrid", str, _OGX,
              "OGXVectorIndex — vector store search mode: hybrid, vector or keyword"),
    ConfigKey("ogx_guardrails", "OGX_GUARDRAILS", False, _bool, _OGX,
              "OGXResponsesRuntime — ask OGX to run its configured moderation endpoint inside the loop"),
    ConfigKey("ogx_vector_file_timeout", "OGX_VECTOR_FILE_TIMEOUT", 120.0, float, _OGX,
              "OGXVectorIndex.upsert — seconds to wait for an attached file to finish indexing "
              "before the document is reported failed"),
    ConfigKey("ogx_vector_file_poll_interval", "OGX_VECTOR_FILE_POLL_INTERVAL", 1.0, float, _OGX,
              "OGXVectorIndex.upsert — seconds between status checks of an attached file"),

    # ---- SpaceXSI (Grok): the Grok API, and Grok models operated by a cloud
    ConfigKey("grok_api_key", "XAI_API_KEY", None, str, _GROK,
              "GrokAPILLMService / GrokAgentRuntime — key of the Grok API (Secret Manager on Cloud Run)", secret=True),
    ConfigKey("grok_api_base_url", "GROK_API_BASE_URL", "https://api.grok.com/v1", str, _GROK,
              "GrokAPILLMService / GrokAgentRuntime — the endpoint; https://us.api.grok.com/v1 keeps inference in the United States"),
    ConfigKey("grok_foundry_model", "GROK_FOUNDRY_MODEL", None, str, _GROK,
              "FoundryGrokInfraProvisioner — the Grok model behind the Foundry deployment model_id; unset: the deployment is named like the model"),
    ConfigKey("grok_vertex_location", "GROK_VERTEX_LOCATION", "global", str, _GROK,
              "VertexGrokLLMService — location of the Grok endpoint on Google Cloud; the other Google services keep gcp_location"),
]

for _spec in MANAGED_KEYS:
    register_config_key(_spec)
