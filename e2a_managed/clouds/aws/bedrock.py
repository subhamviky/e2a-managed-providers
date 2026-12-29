"""Amazon Bedrock platform services, shared by every model provider on AWS.

Embeddings, vector storage, reranking, guardrails, prompt management and the AgentCore
gateway/runtime are AWS's managed services, not a model vendor's: the Anthropic profile
and the Meta (Llama) profile on AWS bind the same classes. All calls go through boto3
with the standard credential chain (task role, IRSA, GitHub OIDC in CI); no keys appear
in config. Clients are injectable, so tests use botocore's Stubber with the real
service models (request shapes are validated against AWS's own API definitions).

    TitanEmbeddingModel              BaseEmbeddingModel   Titan Text Embeddings V2
    S3VectorsIndex                   BaseVectorIndex      Amazon S3 Vectors (+ client-side keyword fusion)
    BedrockReranker                  ManagedReranker      Bedrock Rerank API (Cohere Rerank 3.5 / Amazon Rerank)
    BedrockKnowledgeBaseRAGPipeline  BaseRAGPipeline      Knowledge Bases: managed chunk/embed/hybrid search
    BedrockGuardrailStage            IngressStage         Bedrock Guardrails ApplyGuardrail
    BedrockPromptRegistry            BasePromptRegistry   Bedrock Prompt Management
    AgentCoreGatewayTool             MCPToolService       AgentCore Gateway (managed MCP endpoint, OAuth)
    AgentCoreRuntime                 DelegatedRuntime     AgentCore Runtime (hosted agent; tools via the Gateway)
"""
import json
import logging
import re
import uuid
from urllib.parse import quote
from typing import Any, Dict, FrozenSet, List, Optional

from e2a import BasePromptRegistry, resolve_config

from ...capabilities import Capability as C
from ...codec import ProviderResponseError
from ...delegated import DelegatedRuntime, delegated_result
from ...guardrails import ManagedGuardrailStage, Verdict
from ...managed_llm import CONNECTION_KEYS
from ...managed_rag import (ManagedEmbeddingModel, ManagedRAGPipeline, ManagedReranker, ManagedVectorIndex,
                            description_entry, filter_texts, page_number, stored_description)
from ...mcp_gateway import BearerGatewayTool


def _boto(service: str, config: Dict[str, Any], **options: Any):
    """A boto3 client; `options` are botocore Config settings. The clients for embeddings, vectors,
    reranking, retrieval, guardrails and prompts pass none: E2A does not repeat those calls, which can be
    repeated safely, so boto3's own retries are the only ones and stay on. AgentCoreRuntime does."""
    import boto3
    from botocore.config import Config
    return boto3.client(service, region_name=resolve_config("aws_region", config),
                        config=Config(**options) if options else None)


# ------------------------------------------------------------------------ embeddings
class TitanEmbeddingModel(ManagedEmbeddingModel):
    default_model_id = "amazon.titan-embed-text-v2:0"

    def _build_client(self, config):
        return _boto("bedrock-runtime", config)

    def _embed(self, text: str) -> List[float]:
        body: Dict[str, Any] = {"inputText": text, "normalize": True}
        dims = resolve_config("embedding_dimensions", self.config)
        if dims:
            body["dimensions"] = int(dims)
        resp = self.client.invoke_model(modelId=self.model_id, body=json.dumps(body),
                                        contentType="application/json", accept="application/json")
        return json.loads(resp["body"].read())["embedding"]

    def embed_documents(self, texts):
        return [self._embed(t) for t in texts]          # Titan V2 embeds one text per call

    def embed_query(self, text):
        return self._embed(text)


# ------------------------------------------------------------------------ vector index
class S3VectorsIndex(ManagedVectorIndex):
    """One S3 Vectors index; tenants are separated by a `namespace` metadata filter
    (POOL tenancy) and by their own keys, `<namespace>/<chunk id>`, so two tenants can
    store the same document id. An index filled before v0.4.0 holds keys without the
    namespace: fill a new index (see the changelog). SILO tenancy = one index per tenant, set via vector_index_name.
    S3 Vectors is vector-only, and so is this index: it declares vector_search, not
    hybrid_search. Keyword relevance is the reranker's job (BedrockReranker on E2A's
    BaseReranker port; the AWS profiles recommend `rerank`), not a client-side fusion here.

    Filter (E2A-065): a metadata filter of the query, together with the namespace. All metadata is
    stored as text and always was, so a filter also works on documents that are in the index already. Only
    `text` cannot be filtered by (see the Terraform extension).
    Description (EMP-039): one vector for the whole index, with the key `e2a-index-description` and without
    a namespace, so that no search finds it.
    No change numbers (E2A-064): PutVectors has no condition."""
    supports_filter = True
    description_scope = "index"
    _DESCRIPTION = "e2a-index-description"                   # every other key holds a "/"

    def _build_client(self, config):
        return _boto("s3vectors", config)

    @property
    def bucket(self) -> str:
        return resolve_config("s3_vector_bucket", self.config)

    def upsert(self, namespace, chunks, vectors):
        # quoted, so that no namespace can contain the separator
        items = [{"key": f"{quote(namespace, safe='')}/{c['metadata']['chunk_id']}", "data": {"float32": [float(x) for x in v]},
                  "metadata": {**{k: str(val) for k, val in c["metadata"].items()}, "namespace": namespace,
                               "text": c["text"]}} for c, v in zip(chunks, vectors)]
        for i in range(0, len(items), 500):                  # PutVectors batch limit
            self.client.put_vectors(vectorBucketName=self.bucket, indexName=self.index_name,
                                    vectors=items[i:i + 500])

    def delete(self, namespace, doc_id):
        keys, token = [], None
        while True:
            page = self.client.list_vectors(vectorBucketName=self.bucket, indexName=self.index_name,
                                            returnMetadata=True, **({"nextToken": token} if token else {}))
            keys += [v["key"] for v in page.get("vectors", [])
                     if (v.get("metadata") or {}).get("doc_id") == doc_id
                     and (v.get("metadata") or {}).get("namespace") == namespace]
            token = page.get("nextToken")
            if not token:
                break
        for i in range(0, len(keys), 500):                   # DeleteVectors takes at most 500 keys
            self.client.delete_vectors(vectorBucketName=self.bucket, indexName=self.index_name, keys=keys[i:i + 500])

    def read_description(self, namespace=None):
        found = self.client.get_vectors(vectorBucketName=self.bucket, indexName=self.index_name,
                                        keys=[self._DESCRIPTION], returnMetadata=True).get("vectors", [])
        return stored_description(found[0].get("metadata")) if found else None

    def _store_description(self, description, namespace):
        size = description.get("dimensions") or self.client.get_index(
            vectorBucketName=self.bucket, indexName=self.index_name)["index"]["dimension"]
        self.client.put_vectors(vectorBucketName=self.bucket, indexName=self.index_name, vectors=[
            {"key": self._DESCRIPTION, "data": {"float32": [1.0] + [0.0] * (int(size) - 1)},     # zeros are refused
             "metadata": description_entry(description)}])

    def is_empty(self, namespace=None):
        from botocore.exceptions import ClientError
        try:
            page = self.client.list_vectors(vectorBucketName=self.bucket, indexName=self.index_name, maxResults=2)
        except ClientError as e:                             # a role that only searches may not list
            if e.response["Error"]["Code"] in ("AccessDenied", "AccessDeniedException"):
                return False
            raise
        return not page.get("nextToken") and all(v["key"] == self._DESCRIPTION for v in page.get("vectors", []))

    def search(self, namespace, query_text, query_vector, top_k, filter=None):
        condition: Dict[str, Any] = {"namespace": namespace}
        if filter is not None:
            fields = filter_texts(filter)
            if not all(fields.values()):
                return []
            condition = {"$and": [condition, *({k: {"$in": v}} for k, v in fields.items())]}
        found, token = [], None
        while len(found) < int(top_k):                       # one page holds at most 100 results
            page = self.client.query_vectors(vectorBucketName=self.bucket, indexName=self.index_name,
                                             topK=int(top_k), queryVector={"float32": [float(x) for x in query_vector]},
                                             filter=condition, returnMetadata=True, returnDistance=True,
                                             **({"nextToken": token} if token else {}))
            found += page.get("vectors", [])
            token = page.get("nextToken")
            if not token:
                break
        return [{"chunk_id": h["key"].removeprefix(f"{quote(namespace, safe='')}/"), "text": h["metadata"].get("text", ""),
                 **{k: v for k, v in h["metadata"].items() if k not in ("text", "namespace")},
                 "score": round(1 - float(h.get("distance", 0.0)), 4)}
                for h in found[:int(top_k)]]


# ------------------------------------------------------------------------ rerank
class BedrockReranker(ManagedReranker):
    default_model = "cohere.rerank-v3-5:0"

    def _build_client(self, config):
        return _boto("bedrock-agent-runtime", config)

    def rerank(self, query, hits, top_n, config=None):
        if not hits:
            return []
        region = resolve_config("aws_region", self.config)
        model = self.model_id or self.default_model
        arn = model if model.startswith("arn:") else f"arn:aws:bedrock:{region}::foundation-model/{model}"
        resp = self.client.rerank(
            queries=[{"type": "TEXT", "textQuery": {"text": query}}],
            sources=[{"type": "INLINE", "inlineDocumentSource": {"type": "TEXT", "textDocument": {"text": h["text"]}}}
                     for h in hits],
            rerankingConfiguration={"type": "BEDROCK_RERANKING_MODEL", "bedrockRerankingConfiguration": {
                "numberOfResults": min(int(top_n), len(hits)), "modelConfiguration": {"modelArn": arn}}})
        return [dict(hits[r["index"]], rerank_score=float(r["relevanceScore"])) for r in resp["results"]]


# ------------------------------------------------------------------------ fully managed RAG
def _location(result: Dict[str, Any]) -> Optional[str]:
    """The address of the document: Retrieve has one member for each type of data source."""
    for name, place in (result.get("location") or {}).items():
        if isinstance(place, dict) and name != "sqlLocation":                 # that one is a query, not an address
            address = place.get("uri") or place.get("url") or place.get("id")
            if address:
                return address
    return (result.get("metadata") or {}).get("x-amz-bedrock-kb-source-uri") or result.get("documentId")


class BedrockKnowledgeBaseRAGPipeline(ManagedRAGPipeline):
    """Knowledge Bases own chunking, embedding and hybrid search (data synced from S3), so
    _search_index calls Retrieve directly and no embedding port is used. Tenant isolation
    is a metadata filter on `tenant_id` (written by the ingestion job).

    `bedrock_knowledge_base_type` (EMP-040): 'vector' for a knowledge base with its own vector store,
    'managed' for a managed one. HYBRID is asked of the first; a store that cannot do it searches by
    vectors only, without an error. For the managed type pass `user_id` to retrieve(): the service returns only
    documents that this user may read, and it trusts the id. Take it from a verified token (Identity.subject),
    never from the request text. Without it the call is refused, unless
    `bedrock_knowledge_base_user_required` is false.

    `reranker` works as in ManagedRAGPipeline. A hit has `source` and `page` from the service, and `version` when
    the metadata of the document has it (EMP-037). A `source` or `page` in that metadata wins. The address can be
    confidential: show it only to a caller who may open the document.
    A filter (E2A-065) is part of Retrieve, together with the tenant. Values keep their type: 4 is not '4'.
    A result without text, such as an image, is left out and counted in the log (EMP-063)."""
    namespace_prefix = "kb"
    embeds_itself = True                                     # managed_rag() asks for no embedding model
    capabilities: FrozenSet[str] = frozenset({C.MANAGED_RETRIEVAL, C.HYBRID_SEARCH})
    supports_filter = True

    def __init__(self, config: Optional[Dict[str, Any]] = None, client: Any = None, reranker: Any = None) -> None:
        super().__init__(config, reranker=reranker)
        self._client = client

    @property
    def client(self):
        if self._client is None:
            self._client = _boto("bedrock-agent-runtime", self.config)
        return self._client

    def _embed_query(self, query, config=None, **kwargs):
        return []                                            # embedded by the managed service

    def _search_index(self, query_text, query_vector, config=None, tenant_id=None, user_id=None, filter=None, **kwargs):
        cfg = {**self.config, **(config or {})}
        kind = resolve_config("bedrock_knowledge_base_type", cfg, kwargs)
        if kind not in ("vector", "managed"):
            raise ValueError(f"bedrock_knowledge_base_type is 'vector' or 'managed', not {kind!r}")
        if user_id and kind != "managed":
            raise ValueError("user_id: only a managed knowledge base checks the rights of a user "
                             "(bedrock_knowledge_base_type)")
        if kind == "managed" and not user_id and resolve_config("bedrock_knowledge_base_user_required", cfg, kwargs):
            raise ValueError("a managed knowledge base needs retrieve(user_id=...), the verified user, to apply the rights "
                             "of the documents; without such rights set bedrock_knowledge_base_user_required to false")
        condition: Dict[str, Any] = {"equals": {"key": "tenant_id", "value": tenant_id}}
        if filter is not None:
            condition = {"andAll": [condition, *(
                {"equals": {"key": k, "value": v[0]}} if len(v) == 1 else
                {"orAll": [{"equals": {"key": k, "value": one}} for one in v]} for k, v in filter.conditions)]}
        search = {"numberOfResults": int(kwargs.get("top_k", resolve_config("rag_top_k", cfg, kwargs))),
                  "filter": condition}
        resp = self.client.retrieve(
            knowledgeBaseId=resolve_config("bedrock_knowledge_base_id", cfg, kwargs),
            retrievalQuery={"text": query_text},
            retrievalConfiguration={"managedSearchConfiguration": search} if kind == "managed" else
                                   {"vectorSearchConfiguration": {**search, "overrideSearchType": "HYBRID"}},
            **({"userContext": {"userId": str(user_id)}} if user_id else {}))
        results = resp.get("retrievalResults", [])
        contents = [r.get("content") or {} for r in results]
        textless = [str(c.get("type") or "no type") for c in contents if not c.get("text")]
        if textless:
            logging.warning("knowledge base: %d of %d results without text were left out (%s)", len(textless), len(results),
                            ", ".join(sorted(set(textless))))
        return [self._hit(i, r) for i, r in enumerate(results) if contents[i].get("text")]

    @staticmethod
    def _hit(i: int, r: Dict[str, Any]) -> Dict[str, Any]:
        meta = r.get("metadata") or {}
        found = {"source": _location(r), "page": page_number(meta.get("x-amz-bedrock-kb-document-page-number"))}
        return {"chunk_id": meta.get("x-amz-bedrock-kb-chunk-id", str(i)),
                "text": r["content"]["text"], "score": float(r.get("score", 0.0)),
                **{k: v for k, v in found.items() if v is not None},
                **{k: v for k, v in meta.items() if not k.startswith("x-amz")}}


# ------------------------------------------------------------------------ guardrails
def _blocked(node: Any, policy: str = "guardrail") -> List[str]:
    """Policy names (contentPolicy, sensitiveInformationPolicy, ...) holding a BLOCKED item."""
    found: List[str] = []
    if isinstance(node, dict):
        if node.get("action") == "BLOCKED":
            found.append(policy)
        for key, value in node.items():
            found += _blocked(value, key if key.endswith("Policy") else policy)
    elif isinstance(node, list):
        for value in node:
            found += _blocked(value, policy)
    return found


class BedrockGuardrailStage(ManagedGuardrailStage):
    """ApplyGuardrail on the input: content filters (incl. prompt attack), denied topics,
    word filters, sensitive information (PII block or mask). A BLOCKED assessment refuses;
    an ANONYMIZED-only intervention continues with the masked text."""
    name = "bedrock_guardrail"

    def _build_client(self, config):
        return _boto("bedrock-runtime", config)

    def _screen(self, text, ctx):
        resp = self.client.apply_guardrail(
            guardrailIdentifier=resolve_config("bedrock_guardrail_id", self.config),
            guardrailVersion=str(resolve_config("bedrock_guardrail_version", self.config)),
            source="INPUT", content=[{"text": {"text": text}}])
        if resp.get("action") != "GUARDRAIL_INTERVENED":
            return Verdict(True)
        blocked = sorted(set(_blocked(resp.get("assessments") or [])))
        if blocked:
            return Verdict(False, blocked)
        outputs = resp.get("outputs") or []
        return Verdict(True, sanitized=outputs[0]["text"] if outputs else None)


# ------------------------------------------------------------------------ prompts
class _Template:
    def __init__(self, text: str, version: str) -> None:
        self.text, self.version = text, version

    def render(self, **variables: Any) -> str:
        return re.sub(r"\{\{\s*(\w+)\s*\}\}", lambda m: str(variables.get(m.group(1), m.group(0))), self.text)


class BedrockPromptRegistry(BasePromptRegistry):
    """Prompts versioned in Bedrock Prompt Management, so a business owner can publish a
    new prompt version without a container rebuild (E2A's BasePromptRegistry intent)."""
    capabilities: FrozenSet[str] = frozenset({C.PROMPT_REGISTRY})

    def __init__(self, config: Optional[Dict[str, Any]] = None, client: Any = None) -> None:
        self.config, self._client = dict(config or {}), client

    @property
    def client(self):
        if self._client is None:
            self._client = _boto("bedrock-agent", self.config)
        return self._client

    def get_prompt(self, prompt_id, version="latest", tenant_id=None, config=None, **kwargs):
        prefix = resolve_config("bedrock_prompt_arn_prefix", {**self.config, **(config or {})}, kwargs)
        ident = f"{prefix.rstrip('/')}/{prompt_id}" if prefix and not prompt_id.startswith("arn:") else prompt_id
        args = {"promptIdentifier": ident}
        if version and version != "latest":
            args["promptVersion"] = str(version)
        resp = self.client.get_prompt(**args)
        variant = next((v for v in resp["variants"] if v["name"] == resp.get("defaultVariant")), resp["variants"][0])
        return _Template(variant["templateConfiguration"]["text"]["text"], str(resp.get("version", version)))


# ------------------------------------------------------------------------ AgentCore
class AgentCoreGatewayTool(BearerGatewayTool):
    """An MCP tool behind Bedrock AgentCore Gateway (inbound OAuth/JWT; the gateway's
    targets are the projects' own E2A MCP servers, declared in Terraform)."""
    gateway_url_key = "agentcore_gateway_url"


class AgentCoreRuntime(DelegatedRuntime):
    """An agent hosted on Bedrock AgentCore Runtime. Its tools are reached through the
    AgentCore Gateway (read-only targets), so no host-side tool loop is needed. Payload
    contract (implemented by the hosted agent's entrypoint):
        request  {"messages": [canonical], "tenant_id": str}
        response {"text": str, "usage": {"input_tokens", "output_tokens"}}
    An answer that is not JSON, such as an event stream, breaks it and is refused by its content type.

    Each call starts a run that costs money, so boto3 makes one attempt (`llm_sdk_max_retries` = 0) and
    waits as long as E2A does (`llm_max_latency`; AWS allows a synchronous run of 15 minutes). E2A may
    repeat a failed call. A lost answer does not mean that the agent did not run: every attempt of one
    request has the same runtimeSessionId, by which the agent can recognise it."""
    provider = "aws_agentcore"
    connection_keys = CONNECTION_KEYS + ("llm_max_latency",)

    def _build_client(self, config, kwargs):
        return _boto("bedrock-agentcore", {**config, "aws_region": self._resolve_param("aws_region", config, kwargs)},
                     retries={"total_max_attempts": 1 + int(self._resolve_param("llm_sdk_max_retries", config, kwargs))},
                     read_timeout=float(self._resolve_param("llm_max_latency", config, kwargs)))

    def _not_json(self, content_type: str) -> ProviderResponseError:
        return ProviderResponseError(self.provider, "malformed_response",
                                     f"the hosted agent answered with content type {content_type or 'unknown'}; "
                                     "it must answer with one JSON object (application/json)")

    async def _run_session(self, messages, config, tenant_id, session, kwargs):
        import asyncio
        cfg = {**self._config, **(config or {})}
        client = self._client_for(cfg, kwargs)
        args = {"agentRuntimeArn": self._resolve_param("delegated_runtime_id", cfg, kwargs),
                "runtimeSessionId": f"{tenant_id}-{kwargs.get('correlation_id') or uuid.uuid4()}".ljust(33, "0"),
                "payload": json.dumps({"messages": messages, "tenant_id": tenant_id}).encode()}
        qualifier = self._resolve_param("delegated_runtime_environment", cfg, kwargs)
        if qualifier:
            args["qualifier"] = qualifier

        def invoke():                                        # the answer is read here too, not on the event loop
            resp = client.invoke_agent_runtime(**args)
            kind, body = str(resp.get("contentType") or ""), resp.get("response", b"{}")
            if kind.lower().startswith("text/event-stream"):          # it may stay open: not read
                if hasattr(body, "close"):
                    body.close()
                raise self._not_json(kind)
            try:
                return resp, json.loads((body.read() if hasattr(body, "read") else body) or b"{}")
            except ValueError:
                raise self._not_json(kind) from None
        resp, data = await asyncio.to_thread(invoke)
        if int(resp.get("statusCode") or 200) >= 400:
            detail = data.get("errorMessage") or data.get("message") or "" if isinstance(data, dict) else ""
            raise ProviderResponseError(self.provider, resp.get("statusCode"), str(detail))
        return delegated_result(self.provider, data,
                                request_id=(resp.get("ResponseMetadata") or {}).get("RequestId"))
