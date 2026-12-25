"""EMP-005/006/007/008/010: a failed answer or a refused document is never a success."""
import io
import json
from types import SimpleNamespace

import httpx
import pytest
from e2a import ModelRefusal

from e2a_managed.clouds.aws.bedrock import AgentCoreRuntime
from e2a_managed.clouds.azure.services import AzureAISearchIndex
from e2a_managed.clouds.gcp.services import VertexAgentEngineRuntime, VertexVectorSearchIndex
from e2a_managed.codec import (ProviderResponseError, gemini_to_result, openai_chat_to_result,
                               openai_responses_to_result)
from e2a_managed.managed_rag import ParagraphIndexingPipeline, VectorIndexWriteError
from e2a_managed.providers.anthropic_aws.delegated_runtime import ClaudeManagedAgentsRuntime
from e2a_managed.providers.google_vertex.llm_service import VertexGeminiLLMService
from e2a_managed.providers.ogx.llm_service import OGXLLMService, OGXVectorIndex
from e2a_managed.providers.openai_azure.delegated_runtime import ResponsesAgentRuntime
from e2a_managed.providers.openai_azure.llm_service import AzureOpenAIResponsesLLMService
from e2a_managed.release import ManagedReleasePipeline


# ----------------------------------------------------------------- EMP-005 codecs
def responses(status, **extra):
    return {"model": "gpt", "status": status, "output": [
        {"type": "message", "content": [{"type": "output_text", "text": "half a sen"}]}],
        "usage": {"input_tokens": 3, "output_tokens": 2}, **extra}


@pytest.mark.parametrize("status", ["failed", "cancelled", "in_progress", "queued"])
def test_openai_responses_failed_or_unfinished_raises(status):
    with pytest.raises(ProviderResponseError):
        openai_responses_to_result(responses(status, error={"code": "server_error", "message": "boom"}))


def test_openai_responses_incomplete_reasons():
    out = openai_responses_to_result(responses("incomplete", incomplete_details={"reason": "max_output_tokens"}))
    assert out["metadata"]["stop_reason"] == "max_tokens" and out["text"] == "half a sen"
    out = openai_responses_to_result(responses("incomplete", incomplete_details={"reason": "content_filter"}))
    assert out["metadata"]["stop_reason"] == "refusal"
    assert out["metadata"]["refusal_category"] == "content_filter" and "half" not in out["text"]
    with pytest.raises(ProviderResponseError):
        openai_responses_to_result(responses("incomplete", incomplete_details={"reason": "other"}))


def gemini(finish, text="half a sen"):
    return {"model_version": "gemini", "candidates": [
        {"finish_reason": finish, "content": {"parts": [{"text": text}]}}],
        "usage_metadata": {"prompt_token_count": 3, "candidates_token_count": 2}}


@pytest.mark.parametrize("finish", ["MALFORMED_FUNCTION_CALL", "OTHER", "UNEXPECTED_TOOL_CALL",
                                    "FINISH_REASON_UNSPECIFIED"])
def test_gemini_failed_finish_raises(finish):
    with pytest.raises(ProviderResponseError):
        gemini_to_result(gemini(finish))


@pytest.mark.parametrize("finish", ["SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "RECITATION", "SPII"])
def test_gemini_policy_finish_is_a_refusal(finish):
    out = gemini_to_result(gemini(finish))
    assert out["metadata"]["stop_reason"] == "refusal" and out["metadata"]["refusal_category"] == finish.lower()


def test_gemini_no_candidates_is_not_an_empty_success():
    with pytest.raises(ProviderResponseError):
        gemini_to_result({"candidates": []})
    out = gemini_to_result({"candidates": [], "prompt_feedback": {"block_reason": "SAFETY"}})
    assert out["metadata"]["stop_reason"] == "refusal"


def test_chat_no_choices_or_unknown_finish_raises():
    with pytest.raises(ProviderResponseError):
        openai_chat_to_result({"choices": []})
    with pytest.raises(ProviderResponseError):
        openai_chat_to_result({"choices": [{"message": {"content": "x"}, "finish_reason": "error"}]})


async def test_unary_failed_and_refused_answers_end_failed_or_refused():
    client = SimpleNamespace(responses=SimpleNamespace(
        create=lambda **kw: _await(responses("failed", error={"code": "x", "message": "boom"}))))
    svc = AzureOpenAIResponsesLLMService({}, client=client)
    out = await svc.process_inference([{"role": "user", "content": "hi"}], tenant_id="acme")
    assert out["status"] == "FAILED"

    models = SimpleNamespace(generate_content=lambda **kw: _await(gemini("RECITATION")))
    svc = VertexGeminiLLMService({}, client=SimpleNamespace(aio=SimpleNamespace(models=models)))
    out = await svc.process_inference([{"role": "user", "content": "hi"}], tenant_id="acme")
    assert out["status"] == "REFUSED"


# ----------------------------------------------------------------- EMP-005 streams
class FakeStream:
    def __init__(self, events):
        self.events = events

    def __aiter__(self):
        async def gen():
            for event in self.events:
                yield event
        return gen()


async def collect(stream):
    return [chunk async for chunk in stream]


def openai_stream_service(events):
    client = SimpleNamespace(responses=SimpleNamespace(create=lambda **kw: _await(FakeStream(events))))
    return AzureOpenAIResponsesLLMService({}, client=client), client


async def _await(value):
    return value


@pytest.mark.parametrize("kind,status", [("response.failed", "failed"), ("response.incomplete", "incomplete")])
async def test_openai_stream_terminal_failure_raises(kind, status):
    svc, client = openai_stream_service([
        SimpleNamespace(type="response.output_text.delta", delta="half"),
        SimpleNamespace(type=kind, response=responses(status, error={"code": "x", "message": "boom"},
                                                       incomplete_details={"reason": "other"}))])
    with pytest.raises(ProviderResponseError):
        await collect(svc._stream(client, {"model": "gpt"}))


async def test_openai_stream_content_filter_is_a_refusal_and_missing_terminal_raises():
    svc, client = openai_stream_service([
        SimpleNamespace(type="response.incomplete",
                        response=responses("incomplete", incomplete_details={"reason": "content_filter"}))])
    with pytest.raises(ModelRefusal):
        await collect(svc._stream(client, {"model": "gpt"}))
    svc, client = openai_stream_service([SimpleNamespace(type="response.output_text.delta", delta="half")])
    with pytest.raises(ProviderResponseError):
        await collect(svc._stream(client, {"model": "gpt"}))


def gemini_stream_service(chunks):
    models = SimpleNamespace(generate_content_stream=lambda **kw: _await(FakeStream(chunks)))
    client = SimpleNamespace(aio=SimpleNamespace(models=models))
    return VertexGeminiLLMService({}, client=client), client


async def test_gemini_stream_abnormal_finish_and_missing_finish_raise():
    svc, client = gemini_stream_service([gemini(None), gemini("MALFORMED_FUNCTION_CALL")])
    with pytest.raises(ProviderResponseError):
        await collect(svc._stream(client, {"model": "gemini"}))
    svc, client = gemini_stream_service([gemini(None)])
    with pytest.raises(ProviderResponseError):
        await collect(svc._stream(client, {"model": "gemini"}))
    svc, client = gemini_stream_service([gemini(None, "ok"), gemini("STOP", "")])
    assert await collect(svc._stream(client, {"model": "gemini"})) == ["ok"]


async def test_ogx_chat_stream_content_filter_is_a_refusal():
    chunks = [{"choices": [{"delta": {"content": "half"}, "finish_reason": None}]},
              {"choices": [{"delta": {}, "finish_reason": "content_filter"}]}]
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
        create=lambda **kw: _await(FakeStream(chunks)))))
    svc = OGXLLMService({}, client=client)
    with pytest.raises(ModelRefusal):
        await collect(svc._stream(client, {"model": "llama"}))


# ----------------------------------------------------------------- EMP-005 delegated runtimes
async def test_responses_runtime_failed_response_is_not_a_success():
    client = SimpleNamespace(responses=SimpleNamespace(
        create=lambda **kw: _await(responses("failed", error={"code": "x", "message": "boom"}))))
    runtime = ResponsesAgentRuntime({"delegated_runtime_id": "gpt"}, client=client)
    out = await runtime.process_inference([{"role": "user", "content": "hi"}], tenant_id="acme")
    assert out["status"] == "FAILED"


class FakeClaudeSessions:
    def __init__(self, events):
        self._events = events
        self.events = SimpleNamespace(stream=self._stream, send=self._send)

    async def create(self, **kw):
        return SimpleNamespace(id="sesn_1")

    async def _send(self, session_id, events):
        pass

    def _stream(self, session_id):
        events = self._events

        class Stream:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            def __aiter__(self):
                async def gen():
                    for event in events:
                        yield event
                return gen()
        return Stream()


@pytest.mark.parametrize("events", [
    [SimpleNamespace(type="agent.message", content=[SimpleNamespace(type="text", text="partial")]),
     SimpleNamespace(type="session.status_terminated")],
    [SimpleNamespace(type="agent.message", content=[SimpleNamespace(type="text", text="partial")])],
])
async def test_claude_managed_session_terminated_or_broken_off_fails(events):
    client = SimpleNamespace(beta=SimpleNamespace(sessions=FakeClaudeSessions(events)))
    runtime = ClaudeManagedAgentsRuntime(
        {"delegated_runtime_id": "agent_01", "delegated_runtime_environment": "env_01"}, client=client)
    out = await runtime.process_inference([{"role": "user", "content": "hi"}], tenant_id="acme")
    assert out["status"] == "FAILED"


async def test_agentcore_error_object_is_not_an_empty_success():
    client = SimpleNamespace(invoke_agent_runtime=lambda **kw: {
        "response": io.BytesIO(json.dumps({"error": {"code": "RuntimeError", "message": "boom"}}).encode()),
        "statusCode": 200})
    runtime = AgentCoreRuntime({"delegated_runtime_id": "arn:aws:bedrock-agentcore:us-east-1:1:runtime/x"},
                               client=client)
    out = await runtime.process_inference([{"role": "user", "content": "hi"}], tenant_id="acme")
    assert out["status"] == "FAILED"


async def test_vertex_agent_engine_error_object_is_not_an_empty_success():
    transport = httpx.MockTransport(lambda request: httpx.Response(
        200, json={"error": {"code": 500, "status": "INTERNAL", "message": "boom"}}))
    runtime = VertexAgentEngineRuntime(
        {"vertex_agent_engine": "projects/p/locations/us-central1/reasoningEngines/9"},
        transport=transport, token="t")
    out = await runtime.process_inference([{"role": "user", "content": "hi"}], tenant_id="acme")
    assert out["status"] == "FAILED"


# ----------------------------------------------------------------- EMP-006/008 Azure
def azure_index(handler):
    return AzureAISearchIndex({"azure_search_endpoint": "https://s", "azure_search_api_key": "k",
                               "vector_index_name": "e2a"}, transport=httpx.MockTransport(handler))


def test_azure_upsert_207_refused_document_raises_with_chunk_id():
    def handler(request):
        docs = json.loads(request.content)["value"]
        return httpx.Response(207, json={"value": [
            {"key": d["id"], "status": False, "errorMessage": "bad vector", "statusCode": 400} for d in docs]})
    with pytest.raises(VectorIndexWriteError) as caught:
        azure_index(handler).upsert("rag_acme", [{"text": "t", "metadata": {"chunk_id": "pol#0",
                                                                             "doc_id": "pol"}}], [[0.0]])
    assert caught.value.failed_keys == ["pol#0"]


def test_azure_delete_pages_past_1000_and_checks_each_document():
    stored = {f"id{i}": {"namespace": "rag_acme", "doc_id": "pol"} for i in range(1001)}

    def handler(request):
        body = json.loads(request.content)
        if request.url.path.endswith("/docs/search"):
            hits = [key for key, doc in stored.items() if doc["doc_id"] == "pol"][:body["top"]]
            return httpx.Response(200, json={"value": [{"id": key} for key in hits]})
        results = []
        for doc in body["value"]:
            stored.pop(doc["id"], None)
            results.append({"key": doc["id"], "status": True, "statusCode": 200})
        return httpx.Response(207, json={"value": results})

    azure_index(handler).delete("rag_acme", "pol")
    assert stored == {}


def test_azure_delete_refused_document_raises():
    def handler(request):
        if request.url.path.endswith("/docs/search"):
            return httpx.Response(200, json={"value": [{"id": "id0"}]})
        return httpx.Response(207, json={"value": [
            {"key": "id0", "status": False, "errorMessage": "locked", "statusCode": 409}]})

    with pytest.raises(VectorIndexWriteError):
        azure_index(handler).delete("rag_acme", "pol")


# ----------------------------------------------------------------- EMP-008 Vertex
def test_vertex_delete_uses_configured_ids_past_the_guessed_range():
    sent = []

    def handler(request):
        sent.extend(json.loads(request.content)["datapoint_ids"])
        return httpx.Response(200, json={})

    ids = [f"pol#{i}" for i in range(300)]
    index = VertexVectorSearchIndex(
        {"vertex_index": "projects/p/locations/us-central1/indexes/1", "gcp_location": "us-central1",
         "vertex_delete_ids": {"pol": ids}}, transport=httpx.MockTransport(handler), token="t")
    index.delete("rag_acme", "pol")
    assert sorted(sent, key=lambda x: int(x.rsplit("#", 1)[1])) == [f"rag_acme/pol#{i}" for i in range(300)]


# ----------------------------------------------------------------- EMP-006 OGX
class FakeOGXFiles:
    def __init__(self, statuses):
        self.statuses = list(statuses)
        self.attached = []

    def list(self, **kw):
        return []

    def create(self, **kw):
        self.attached.append(kw)
        return SimpleNamespace(id=kw["file_id"], status=self.statuses.pop(0), last_error=None)

    def retrieve(self, file_id, **kw):
        return SimpleNamespace(id=file_id, status=self.statuses.pop(0),
                               last_error=SimpleNamespace(message="cannot parse"))

    def delete(self, *args, **kw):
        return SimpleNamespace(deleted=True)


def ogx_index(statuses, **config):
    files = FakeOGXFiles(statuses)
    client = SimpleNamespace(
        vector_stores=SimpleNamespace(
            list=lambda **kw: [SimpleNamespace(name="e2a-knowledge-rag_acme", id="vs_1")],
            files=files),
        files=SimpleNamespace(create=lambda **kw: SimpleNamespace(id="file_1"),
                              delete=lambda *a, **kw: SimpleNamespace(deleted=True)))
    return OGXVectorIndex({"ogx_vector_file_poll_interval": 0, **config}, client=client)


def test_ogx_upsert_failed_file_raises_with_chunk_id():
    with pytest.raises(VectorIndexWriteError) as caught:
        ogx_index(["failed"]).upsert("rag_acme", [{"text": "t", "metadata": {"chunk_id": "pol#0",
                                                                              "doc_id": "pol"}}], [[0.0]])
    assert caught.value.failed_keys == ["pol#0"]


def test_ogx_upsert_waits_for_the_final_status():
    ogx_index(["in_progress", "completed"]).upsert(
        "rag_acme", [{"text": "t", "metadata": {"chunk_id": "pol#0", "doc_id": "pol"}}], [[0.0]])
    with pytest.raises(VectorIndexWriteError):
        ogx_index(["in_progress", "in_progress"], ogx_vector_file_timeout=0).upsert(
            "rag_acme", [{"text": "t", "metadata": {"chunk_id": "pol#0", "doc_id": "pol"}}], [[0.0]])


# ----------------------------------------------------------------- EMP-007 shorter document
class FakeEmbedding:
    model_id = "fake"
    dimensions = 2

    def embed_documents(self, texts):
        return [[1.0, 0.0] for _ in texts]

    def embed_query(self, text):
        return [1.0, 0.0]


class MemoryIndex:
    def __init__(self):
        self.rows = {}

    def upsert(self, namespace, chunks, vectors):
        for chunk in chunks:
            self.rows[(namespace, chunk["metadata"]["chunk_id"])] = chunk

    def delete(self, namespace, doc_id):
        self.rows = {k: v for k, v in self.rows.items()
                     if not (k[0] == namespace and v["metadata"].get("doc_id") == doc_id)}

    def search(self, namespace, query_text, query_vector, top_k):
        return [{"text": c["text"], "chunk_id": c["metadata"]["chunk_id"], "score": 1.0}
                for (ns, _), c in self.rows.items() if ns == namespace][:top_k]


def test_reingesting_a_shorter_document_leaves_no_stale_paragraph():
    index = MemoryIndex()
    pipeline = ParagraphIndexingPipeline(FakeEmbedding(), index)
    pipeline.ingest([{"id": "pol", "text": "Refund window 14 days.\n\nGoodwill credit up to 500 EUR."}],
                    tenant_id="acme")
    report = pipeline.ingest([{"id": "pol", "text": "Refund window 7 days."}], tenant_id="acme")
    assert report["indexed"] == 1 and report["failed_keys"] == []
    texts = [row["text"] for row in index.rows.values()]
    assert texts == ["Refund window 7 days."]


def test_ingest_reports_refused_documents_in_failed_keys():
    def azure_handler(request):
        if request.url.path.endswith("/docs/search"):
            return httpx.Response(200, json={"value": []})
        docs = json.loads(request.content)["value"]
        return httpx.Response(207, json={"value": [
            {"key": d["id"], "status": False, "errorMessage": "bad vector", "statusCode": 400} for d in docs]})

    report = ParagraphIndexingPipeline(FakeEmbedding(), azure_index(azure_handler)).ingest(
        [{"id": "pol", "text": "Refund window 14 days."}], tenant_id="acme")
    assert report["indexed"] == 0 and report["failed_keys"] == ["pol"]

    report = ParagraphIndexingPipeline(FakeEmbedding(), ogx_index(["failed"])).ingest(
        [{"id": "pol", "text": "Refund window 14 days."}], tenant_id="acme")
    assert report["indexed"] == 0 and report["failed_keys"] == ["pol"]


# ----------------------------------------------------------------- EMP-010 release gate
def test_release_gate_without_rag_eval_does_not_pass():
    report = ManagedReleasePipeline({}, profile=None).run_pipeline(
        {"faithfulness_threshold": 0.5}, skip_tests=True)
    assert report["status"] != "SUCCESS"
    assert report.get("rag_eval_score") != 1.0 and report.get("ragas_gate") != "PASSED"
    assert "rag_eval" in report.get("error", "")


def test_release_gate_with_rag_eval_still_passes():
    report = ManagedReleasePipeline({}, profile=None, rag_eval=lambda config: 0.9).run_pipeline(
        {"faithfulness_threshold": 0.5}, skip_tests=True)
    assert report["status"] == "SUCCESS", report.get("error")
