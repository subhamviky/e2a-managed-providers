"""AWS platform services, validated against AWS's own service models (botocore Stubber
checks every request against the real API definition) and moto for DynamoDB."""
import io
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import boto3
import pytest
from botocore.stub import ANY, Stubber
from e2a import FirewallRefusal

from e2a_managed.clouds.aws.bedrock import (AgentCoreRuntime, BedrockGuardrailStage, BedrockKnowledgeBaseRAGPipeline,
                                            BedrockPromptRegistry, BedrockReranker, S3VectorsIndex,
                                            TitanEmbeddingModel)
from e2a_managed.managed_rag import ManagedRAGPipeline
from e2a import MessageLog, RequestContext


def client(service):
    return boto3.client(service, region_name="us-east-1")


def ctx_and_log():
    ctx = RequestContext.begin(tenant_id="acme")
    return ctx, MessageLog([], ctx.correlation_id, "test")


def test_titan_embeddings_request_shape():
    c = client("bedrock-runtime")
    model = TitanEmbeddingModel({"embedding_dimensions": 256}, client=c)
    with Stubber(c) as stub:
        stub.add_response("invoke_model", {"body": io.BytesIO(json.dumps({"embedding": [0.1, 0.2]}).encode()),
                                           "contentType": "application/json"},
                          {"modelId": "amazon.titan-embed-text-v2:0", "contentType": "application/json",
                           "accept": "application/json",
                           "body": json.dumps({"inputText": "refunds", "normalize": True, "dimensions": 256})})
        assert model.embed_query("refunds") == [0.1, 0.2]
    assert model.model_id == "amazon.titan-embed-text-v2:0"


def test_s3_vectors_upsert_search_and_tenant_filter():
    c = client("s3vectors")
    index = S3VectorsIndex({"s3_vector_bucket": "kb-e2a", "vector_index_name": "e2a"}, client=c)
    chunk = {"text": "Refunds are issued within 14 days.", "metadata": {"chunk_id": "pol.md#0", "doc_id": "pol.md"}}
    with Stubber(c) as stub:
        stub.add_response("put_vectors", {}, {"vectorBucketName": "kb-e2a", "indexName": "e2a", "vectors": [
            {"key": "rag_acme/pol.md#0", "data": {"float32": [1.0, 0.0]},
             "metadata": {"chunk_id": "pol.md#0", "doc_id": "pol.md", "namespace": "rag_acme", "text": chunk["text"]}}]})
        stub.add_response("query_vectors", {"vectors": [
            {"key": "rag_acme/pol.md#0", "distance": 0.1, "metadata": {"text": chunk["text"], "doc_id": "pol.md"}}],
            "distanceMetric": "cosine"},
            {"vectorBucketName": "kb-e2a", "indexName": "e2a", "topK": 3, "queryVector": {"float32": [1.0, 0.0]},
             "filter": {"namespace": "rag_acme"}, "returnMetadata": True, "returnDistance": True})
        index.upsert("rag_acme", [chunk], [[1.0, 0.0]])
        hits = index.search("rag_acme", "when are refunds issued", [1.0, 0.0], 3)
    # vector-only (E2A 1.6.1 plan): no client-side keyword fusion; the reranker adds keyword relevance
    assert hits == [{"chunk_id": "pol.md#0", "text": chunk["text"], "doc_id": "pol.md", "score": 0.9}]


class ByKey:
    """Keeps one vector per key, as S3 Vectors does."""
    def __init__(self):
        self.vectors = {}

    def put_vectors(self, vectors, **_):
        self.vectors.update({v["key"]: v for v in vectors})

    def query_vectors(self, filter, **_):
        return {"vectors": [dict(v, distance=0.1) for v in self.vectors.values()
                            if v["metadata"]["namespace"] == filter["namespace"]]}

    def list_vectors(self, **_):
        return {"vectors": list(self.vectors.values())}

    def delete_vectors(self, keys, **_):
        for key in keys:
            del self.vectors[key]


def test_two_tenants_can_store_the_same_document_id():
    """EMP-002: the second tenant replaced the first one's passage."""
    index = S3VectorsIndex({"s3_vector_bucket": "b", "vector_index_name": "i"}, client=ByKey())
    # the last two would share a key if the separator were not quoted
    stored = {("rag_acme", "terms.md#0"): "acme", ("rag_globex", "terms.md#0"): "globex",
              ("rag_a", "b/x.md#0"): "a", ("rag_a/b", "x.md#0"): "a/b"}
    for (namespace, chunk_id), text in stored.items():
        index.upsert(namespace, [{"text": text, "metadata": {"chunk_id": chunk_id, "doc_id": chunk_id[:-2]}}], [[1.0]])
    for (namespace, chunk_id), text in stored.items():
        assert [(h["chunk_id"], h["text"]) for h in index.search(namespace, "q", [1.0], 5)] == [(chunk_id, text)]
    index.delete("rag_acme", "terms.md")
    assert not index.search("rag_acme", "q", [1.0], 5) and index.search("rag_globex", "q", [1.0], 5)


def test_bedrock_rerank_orders_by_relevance():
    c = client("bedrock-agent-runtime")
    reranker = BedrockReranker({}, client=c)
    hits = [{"chunk_id": "a", "text": "credit limits"}, {"chunk_id": "b", "text": "refund window"}]
    with Stubber(c) as stub:
        stub.add_response("rerank", {"results": [{"index": 1, "relevanceScore": 0.9}, {"index": 0, "relevanceScore": 0.2}]},
                          {"queries": ANY, "sources": ANY, "rerankingConfiguration": {
                              "type": "BEDROCK_RERANKING_MODEL", "bedrockRerankingConfiguration": {
                                  "numberOfResults": 2, "modelConfiguration": {
                                      "modelArn": "arn:aws:bedrock:us-east-1::foundation-model/cohere.rerank-v3-5:0"}}}})
        ranked = reranker.rerank("refund", hits, 5)
    assert [h["chunk_id"] for h in ranked] == ["b", "a"]


def test_rag_pipeline_passes_the_query_to_the_managed_reranker():
    class Index:
        def search(self, ns, q, v, k):
            return [{"chunk_id": "x", "text": "Refunds within 14 days.", "score": 0.5}]

    class Model:
        model_id = "m"

        def embed_query(self, t):
            return [1.0]

    class Reranker:
        def rerank(self, query, hits, top_n, config=None):      # E2A's BaseReranker
            self.query = query
            return hits[:top_n]
    rr = Reranker()
    rag = ManagedRAGPipeline({}, Model(), Index(), rr)
    out = rag.retrieve("refund window?", {}, tenant_id="acme")
    assert rr.query == "refund window?" and "_query" not in out[0]
    assert rag.evaluate_answer("Refunds within 14 days.", out) == 1.0


def test_knowledge_base_retrieval_filters_by_tenant():
    c = client("bedrock-agent-runtime")
    rag = BedrockKnowledgeBaseRAGPipeline({"bedrock_knowledge_base_id": "KB12345678"}, client=c)
    with Stubber(c) as stub:
        stub.add_response("retrieve", {"retrievalResults": [{"content": {"text": "Refunds within 14 days."},
                                                             "score": 0.8, "metadata": {"policy_id": "POL-REF-1"}}]},
                          {"knowledgeBaseId": "KB12345678", "retrievalQuery": {"text": "refunds"},
                           "retrievalConfiguration": {"vectorSearchConfiguration": {
                               "numberOfResults": ANY, "overrideSearchType": "HYBRID",
                               "filter": {"equals": {"key": "tenant_id", "value": "acme"}}}}})
        out = rag.retrieve("refunds", {}, tenant_id="acme")
    assert out[0]["policy_id"] == "POL-REF-1"


@pytest.mark.parametrize("assessment,blocked", [
    ([{"contentPolicy": {"filters": [{"type": "PROMPT_ATTACK", "confidence": "HIGH", "action": "BLOCKED"}]}}], True),
    ([{"sensitiveInformationPolicy": {"piiEntities": [{"type": "EMAIL", "match": "a@b.c", "action": "ANONYMIZED"}], "regexes": []}}], False),
])
def test_bedrock_guardrail_blocks_or_masks(assessment, blocked):
    c = client("bedrock-runtime")
    stage = BedrockGuardrailStage({"bedrock_guardrail_id": "gr-1"}, client=c)
    ctx, log = ctx_and_log()
    with Stubber(c) as stub:
        stub.add_response("apply_guardrail", {"usage": {"topicPolicyUnits": 1, "contentPolicyUnits": 1,
                                                        "wordPolicyUnits": 0, "sensitiveInformationPolicyUnits": 1,
                                                        "sensitiveInformationPolicyFreeUnits": 0,
                                                        "contextualGroundingPolicyUnits": 0},
                                              "action": "GUARDRAIL_INTERVENED", "outputs": [{"text": "mail {EMAIL}"}],
                                              "assessments": assessment},
                          {"guardrailIdentifier": "gr-1", "guardrailVersion": "DRAFT", "source": "INPUT",
                           "content": [{"text": {"text": "mail a@b.c"}}]})
        state = {"query": "mail a@b.c"}
        if blocked:
            with pytest.raises(FirewallRefusal, match="contentPolicy"):
                stage.check(state, ctx, log)
        else:
            assert stage.check(state, ctx, log)["query"] == "mail {EMAIL}"


def test_guardrail_outage_fails_closed():
    class Down:
        def apply_guardrail(self, **kw):
            raise ConnectionError("throttled")
    ctx, log = ctx_and_log()
    with pytest.raises(FirewallRefusal, match="unavailable"):
        BedrockGuardrailStage({"bedrock_guardrail_id": "g"}, client=Down()).check({"query": "hi"}, ctx, log)


def test_prompt_management_renders_the_default_variant():
    c = client("bedrock-agent")
    reg = BedrockPromptRegistry({}, client=c)
    with Stubber(c) as stub:
        stub.add_response("get_prompt", {
            "name": "router", "id": "PROMPT1234", "arn": "arn:aws:bedrock:us-east-1:123456789012:prompt/PROMPT1234",
            "version": "3", "createdAt": "2026-01-01T00:00:00Z", "updatedAt": "2026-01-01T00:00:00Z",
            "defaultVariant": "v", "variants": [{"name": "v", "templateType": "TEXT",
                                                 "templateConfiguration": {"text": {"text": "Classify: {{query}}"}}}]},
            {"promptIdentifier": "PROMPT1234", "promptVersion": "3"})
        tpl = reg.get_prompt("PROMPT1234", version="3")
    assert tpl.render(query="refund?") == "Classify: refund?" and tpl.version == "3"


async def test_agentcore_runtime_payload_contract():
    c = client("bedrock-agentcore")
    rt = AgentCoreRuntime({"delegated_runtime_id": "arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/o2c-abc"},
                          client=c)
    with Stubber(c) as stub:
        stub.add_response("invoke_agent_runtime", {
            "response": io.BytesIO(json.dumps({"text": "Refunds take 14 days [POL-REF-1].",
                                               "usage": {"input_tokens": 10, "output_tokens": 5}}).encode()),
            "contentType": "application/json", "statusCode": 200, "runtimeSessionId": "x" * 33},
            {"agentRuntimeArn": ANY, "runtimeSessionId": ANY, "payload": ANY})
        out = await rt.process_inference([{"role": "user", "content": "refunds?"}], tenant_id="acme")
    assert out["text"].startswith("Refunds") and out["tokens_used"] == 15


# ----------------------------------------------------------- AgentCore through boto3's own HTTP layer
ARN = "arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/o2c-abc"


@pytest.fixture
def agentcore(monkeypatch):
    """A local server in place of AgentCore: answer(status, content_type, body, delay) sets what it returns;
    `sessions` holds the session id of each HTTP call."""
    state = SimpleNamespace(sessions=[], reply=(200, "application/json", b'{"text": "ok"}', 0.0))

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            status, content_type, body, delay = state.reply
            state.sessions.append(self.headers["X-Amzn-Bedrock-AgentCore-Runtime-Session-Id"])
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            time.sleep(delay)
            try:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except OSError:                                   # the client gave up
                pass

        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("AWS_ENDPOINT_URL_BEDROCK_AGENTCORE", f"http://127.0.0.1:{server.server_port}")
    yield state
    server.shutdown()
    server.server_close()


async def test_a_failing_agentcore_agent_is_started_three_times_not_nine(agentcore):
    """EMP-032: E2A repeats the call, boto3 does not, and each repeat names the same session."""
    agentcore.reply = (500, "application/json", b"{}", 0.0)
    out = await AgentCoreRuntime({"delegated_runtime_id": ARN}).process_inference(
        [{"role": "user", "content": "x"}], tenant_id="acme")
    assert out["status"] == "FAILED" and out["error_kind"] == "transient"
    assert len(agentcore.sessions) == 3 and len(set(agentcore.sessions)) == 1


async def test_a_slow_agentcore_agent_is_started_once_and_may_take_as_long_as_the_request_allows(agentcore):
    agentcore.reply = (200, "application/json", b'{"text": "late"}', 0.6)
    runtime = AgentCoreRuntime({"delegated_runtime_id": ARN, "llm_max_latency": 30})
    out = await runtime.process_inference([{"role": "user", "content": "x"}], tenant_id="acme")
    assert out["text"] == "late"
    out = await runtime.process_inference([{"role": "user", "content": "x"}], tenant_id="acme", llm_max_latency=0.2)
    assert out["status"] == "FAILED" and len(agentcore.sessions) == 2
    config = runtime._client_for({}, {"llm_max_latency": 900}).meta.config        # AWS allows 15 minutes
    assert config.read_timeout == 900 and config.retries["total_max_attempts"] == 1


@pytest.mark.parametrize("content_type,body", [
    ("text/event-stream", b'data: {"text": "Refunds"}\n\ndata: {"text": " take 14 days"}\n\n'),
    ("text/html; charset=utf-8", b"<html>gateway</html>")])
async def test_an_agentcore_answer_that_is_not_json_is_named(agentcore, content_type, body):
    """EMP-034: it was 'Expecting value: line 1 column 1'."""
    agentcore.reply = (200, content_type, body, 0.0)
    out = await AgentCoreRuntime({"delegated_runtime_id": ARN}).process_inference(
        [{"role": "user", "content": "x"}], tenant_id="acme")
    assert out["status"] == "FAILED" and content_type.split(";")[0] in out["error"] and "one JSON object" in out["error"]
    assert len(agentcore.sessions) == 1


async def test_json_with_another_content_type_is_still_read(agentcore):
    agentcore.reply = (200, "text/plain", b'{"text": "ok"}', 0.0)
    out = await AgentCoreRuntime({"delegated_runtime_id": ARN}).process_inference(
        [{"role": "user", "content": "x"}], tenant_id="acme")
    assert out["text"] == "ok"


# ----------------------------------------------------------------------- S3 Vectors result pages
@pytest.mark.parametrize("top_k,pages,found", [
    (250, [100, 100, 100], 250), (250, [100, 0, 60], 160), (100, [100], 100), (3, [2], 2)])
def test_s3_vectors_search_reads_pages_until_top_k(top_k, pages, found):
    """EMP-041: only the first page of 100 results was read."""
    c = client("s3vectors")
    index = S3VectorsIndex({"s3_vector_bucket": "kb-e2a", "vector_index_name": "e2a"}, client=c)
    expected = {"vectorBucketName": "kb-e2a", "indexName": "e2a", "topK": top_k, "queryVector": {"float32": [1.0]},
                "filter": {"namespace": "rag_acme"}, "returnMetadata": True, "returnDistance": True}
    with Stubber(c) as stub:
        for n, size in enumerate(pages):
            vectors = [{"key": f"rag_acme/d#{n}-{i}", "distance": 0.1, "metadata": {"text": "t"}} for i in range(size)]
            more = {"nextToken": f"page-{n + 1}"} if n + 1 < len(pages) else {}
            stub.add_response("query_vectors", {"vectors": vectors, "distanceMetric": "cosine", **more},
                              {**expected, **({"nextToken": f"page-{n}"} if n else {})})
        hits = index.search("rag_acme", "q", [1.0], top_k)
        stub.assert_no_pending_responses()
    assert len(hits) == found == len({h["chunk_id"] for h in hits}) and hits[0]["chunk_id"] == "d#0-0"
