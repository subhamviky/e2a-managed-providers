"""EMP-005/006/007/008/010: a failed answer or a refused document is never a success."""
import io
import json
import math
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import yaml
from e2a import ModelRefusal
from e2a.config import E2A_CONFIG

from e2a_managed.clouds.aws.bedrock import AgentCoreRuntime, S3VectorsIndex
from e2a_managed.clouds.aws.substrate import AWSReleasePipeline
from e2a_managed.clouds.azure.services import AzureAISearchIndex, AzureReleasePipeline
from e2a_managed.clouds.gcp.services import GCPReleasePipeline, VertexAgentEngineRuntime, VertexVectorSearchIndex
from e2a_managed.codec import (ProviderResponseError, gemini_to_result, openai_chat_to_result,
                               openai_responses_to_result)
from e2a_managed.managed_rag import ParagraphIndexingPipeline, VectorIndexWriteError
from e2a_managed.offline import offline_llm_service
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
    text, closing = await collect(svc._stream(client, {"model": "gemini"}))
    assert text == "ok" and closing["stop_reason"] == "end_turn"


async def test_ogx_chat_stream_content_filter_is_a_refusal():
    chunks = [{"choices": [{"delta": {"content": "half"}, "finish_reason": None}]},
              {"choices": [{"delta": {}, "finish_reason": "content_filter"}]}]
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
        create=lambda **kw: _await(FakeStream(chunks)))))
    svc = OGXLLMService({}, client=client)
    with pytest.raises(ModelRefusal):
        await collect(svc._stream(client, {"model": "llama"}))


CLAUDE_AND_OGX = ["anthropic_bedrock", "anthropic_claude_platform_aws", "ogx_aws"]


async def read_stream(profile, stop=None, cut=False):
    svc, wire = offline_llm_service(profile, lambda m: {"text": "Half a sentence and some more.", "stop_reason": stop})
    if cut:                                           # the connection ends before the events that end the answer
        whole = wire.encode_sse
        wire.encode_sse = lambda *a: whole(*a).split(b"event: message_delta")[0] \
            .replace(b'"finish_reason": "stop"', b'"finish_reason": null')
    return await collect(svc.process_inference_stream([{"role": "user", "content": "hi"}], tenant_id="acme"))


@pytest.mark.parametrize("profile", CLAUDE_AND_OGX)
async def test_claude_and_ogx_streams_that_break_off_or_are_refused_raise(profile):
    with pytest.raises(ProviderResponseError):
        await read_stream(profile, cut=True)
    with pytest.raises(ModelRefusal):
        await read_stream(profile, "refusal")


@pytest.mark.parametrize("profile", CLAUDE_AND_OGX)
@pytest.mark.parametrize("stop", [None, "max_tokens"])
async def test_claude_and_ogx_streams_that_end_or_reach_the_token_limit_just_end(profile, stop):
    assert "".join(await read_stream(profile, stop)) == "Half a sentence and some more."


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


def session_event(kind, **fields):
    return SimpleNamespace(type=kind, **fields)


def session_error(retry):
    return session_event("session.error", error=SimpleNamespace(
        type="model_overloaded_error", message="overloaded", retry_status=retry and SimpleNamespace(type=retry)))


ANSWER = session_event("agent.message", content=[SimpleNamespace(type="text", text="whole answer")])
IDLE = session_event("session.status_idle", stop_reason=SimpleNamespace(type="end_turn"))


@pytest.mark.parametrize("events,status", [
    ([session_error("retrying"), session_error("retrying"), ANSWER, IDLE], "SUCCESS"),
    ([session_error("retrying")], "FAILED"),                                   # broke off while retrying
    ([session_error("retrying"), session_error("exhausted"), IDLE], "FAILED"),
    ([session_error("terminal"), ANSWER, IDLE], "FAILED"),
    ([session_error(None), ANSWER, IDLE], "FAILED"),                           # no word that it is retried
    ([session_error("retrying"), session_event("session.status_terminated")], "FAILED"),
    ([session_error("retrying"), session_event("session.status_idle",
                                               stop_reason=SimpleNamespace(type="retries_exhausted"))], "FAILED"),
])
async def test_claude_managed_session_error_the_platform_retries_is_not_the_end(events, status):
    client = SimpleNamespace(beta=SimpleNamespace(sessions=FakeClaudeSessions(events)))
    out = await ClaudeManagedAgentsRuntime({}, client=client).process_inference(
        [{"role": "user", "content": "hi"}], tenant_id="acme")
    assert out["status"] == status, out.get("error")
    if status == "SUCCESS":
        assert out["text"] == "whole answer"
    else:
        assert "overloaded" in out["error"]                                    # the cause is not lost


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


class FakeVertex:
    def __init__(self):
        self.points = {}

    def __call__(self, request):
        if request.method == "GET":                   # the index itself, with its labels (EMP-039)
            return httpx.Response(200, json={})
        body = json.loads(request.content)
        self.points.update({p["datapoint_id"]: p for p in body.get("datapoints", [])})
        for i in body.get("datapoint_ids", []):
            self.points.pop(i, None)
        return httpx.Response(200, json={})


def vertex(fake, **config):
    return VertexVectorSearchIndex({"vertex_index": "projects/p/locations/l/indexes/1", "gcp_location": "l", **config},
                                   transport=httpx.MockTransport(fake), token="t")


def vertex_chunks(doc_id, *names):
    return [{"text": "t", "metadata": {"chunk_id": f"{doc_id}#{n}", "doc_id": doc_id}} for n in names]


@pytest.mark.parametrize("ids", [["a.md#0", "a.md#1"], ["rag_acme/a.md#0", "rag_acme/a.md#1"]])
def test_vertex_flat_delete_list_never_removes_another_document(ids):
    fake = FakeVertex()
    report = ParagraphIndexingPipeline(FakeEmbedding(), vertex(fake, vertex_delete_ids=ids)).ingest(
        [{"id": "a.md", "text": "one\n\ntwo"}, {"id": "b.md", "text": "three"}], tenant_id="acme")
    assert report["indexed"] == 2
    assert sorted(fake.points) == ["rag_acme/a.md#0", "rag_acme/a.md#1", "rag_acme/b.md#0"]


def test_vertex_flat_delete_list_applies_to_the_document_its_ids_name():
    fake = FakeVertex()
    for doc_id in ("a", "a#b", "ab"):                 # written by another process
        vertex(fake).upsert("rag_acme", vertex_chunks(doc_id, 0, 300), [[0.0]] * 2)
    vertex(fake).upsert("rag_globex", vertex_chunks("a", 0, 300), [[0.0]] * 2)
    ids = ["a#0", "a#300", "a#b#0", "a#b#300", "ab#0", "rag_globex/a#0", "intro"]
    vertex(fake, vertex_delete_ids=ids).delete("rag_acme", "a")
    assert sorted(fake.points) == ["rag_acme/a#b#0", "rag_acme/a#b#300", "rag_acme/ab#0", "rag_acme/ab#300",
                                   "rag_globex/a#0", "rag_globex/a#300"]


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


class FakeS3Vectors:
    def __init__(self):
        self.vectors = {}

    def put_vectors(self, vectors, **_):
        self.vectors.update({v["key"]: v for v in vectors})

    def get_vectors(self, keys, **_):
        return {"vectors": [self.vectors[k] for k in keys if k in self.vectors]}

    def list_vectors(self, **_):
        return {"vectors": list(self.vectors.values())}

    def delete_vectors(self, keys, **_):
        assert 1 <= len(keys) <= 500, "DeleteVectors takes 1 to 500 keys"
        for key in keys:
            del self.vectors[key]


@pytest.mark.parametrize("paragraphs", [500, 501, 1001])
def test_a_document_of_more_than_500_paragraphs_can_be_replaced_on_s3_vectors(paragraphs):
    client = FakeS3Vectors()
    pipeline = ParagraphIndexingPipeline(FakeEmbedding(), S3VectorsIndex({"s3_vector_bucket": "b"}, client=client))
    long = "\n\n".join(f"p{i}" for i in range(paragraphs))
    assert pipeline.ingest([{"id": "long.md", "text": long}], tenant_id="acme")["failed_keys"] == []
    report = pipeline.ingest([{"id": "long.md", "text": "short"}], tenant_id="acme")
    assert report["indexed"] == 1 and report["failed_keys"] == []
    assert sorted(client.vectors) == ["e2a-index-description", "rag_acme/long.md#0"]       # EMP-039: which model filled it


# ----------------------------------------------------------------- EMP-010 release gate
class AttackCasesPass(ManagedReleasePipeline):
    """A project whose attack cases ran and passed: the tests below are about the RAG evaluation."""

    def _run_dynamic_security_checks(self, config, **kwargs):
        return True


def test_release_gate_without_rag_eval_does_not_pass():
    report = ManagedReleasePipeline({}, profile=None).run_pipeline(
        {"faithfulness_threshold": 0.5}, skip_tests=True)
    assert report["status"] != "SUCCESS"
    assert report.get("rag_eval_score") != 1.0 and report.get("ragas_gate") != "PASSED"
    assert "rag_eval" in report.get("error", "")


def test_release_gate_with_rag_eval_still_passes():
    report = AttackCasesPass({}, profile=None, rag_eval=lambda config: 0.9).run_pipeline(
        {"faithfulness_threshold": 0.5}, skip_tests=True)
    assert report["status"] == "SUCCESS", report.get("error")


def test_release_gate_without_rag_eval_is_incomplete_and_rolls_nothing_out():
    report = ManagedReleasePipeline({}, profile=None).run_pipeline({"faithfulness_threshold": 0.5}, skip_tests=True)
    assert report["status"] == "INCOMPLETE" and report["stages"]["ragas_gate"] == "NOT_CONFIGURED"
    assert "release_rag_eval_required" in report["error"]
    assert report["rag_eval_score"] is None and "deployment_metadata" not in report


@pytest.mark.parametrize("key,value", [("release_rag_eval_required", False), ("release_gate_allow_missing_evals", True)])
@pytest.mark.parametrize("where", ["project", "run", "call", "environment"])
def test_a_project_can_opt_out_and_the_report_invents_no_score(where, key, value, monkeypatch):
    """Either this package's setting or E2A's own is enough."""
    if where == "environment":
        monkeypatch.setenv(E2A_CONFIG[key].env, str(value))
    off = {key: value}
    report = AttackCasesPass(off if where == "project" else {}, profile=None).run_pipeline(
        {"faithfulness_threshold": 0.5, **(off if where == "run" else {})}, skip_tests=True,
        **(off if where == "call" else {}))
    assert report["status"] == "SUCCESS", report.get("error")
    assert report["deployment_metadata"]["rag_evaluation"] == "NOT_EVALUATED"
    assert report["rag_eval_score"] is None and report["stages"]["ragas_gate"] == "NOT_CONFIGURED"


def test_a_missing_attack_set_is_incomplete_too_and_only_e2as_setting_covers_both():
    def run(**config):
        return ManagedReleasePipeline(config, profile=None).run_pipeline({"faithfulness_threshold": 0.5, **config}, skip_tests=True)
    both, attacks = run(), run(release_rag_eval_required=False)
    assert both["status"] == attacks["status"] == "INCOMPLETE"
    assert "no rag_eval function is bound" in both["error"] and "no cases for dynamic_security:" in both["error"]
    assert "rag_eval" not in attacks["error"] and "dynamic_security" in attacks["error"]
    assert "deployment_metadata" not in attacks
    assert run(release_gate_allow_missing_evals=True)["status"] == "SUCCESS"


@pytest.mark.parametrize("project", [{"release_rag_eval_required": False}, {"release_gate_allow_missing_evals": True}])
def test_an_opt_out_leaves_the_callers_config_as_it_was_also_when_the_run_fails(project):
    """The config of a run may be used again, for a project that did not opt out."""
    class Failing(ManagedReleasePipeline):
        def _compile_artifact(self, artifact_name, config, **kwargs):
            return False

    class FailedAttack(ManagedReleasePipeline):
        def _run_dynamic_security_checks(self, config, **kwargs):
            return False
    for before in ({"faithfulness_threshold": 0.5}, {"release_gate_allow_missing_evals": False}):
        config, own = dict(before), {k: v for k, v in project.items() if k not in before}
        for kind in (Failing, FailedAttack):
            assert kind(project, profile=None).run_pipeline(config, skip_tests=True)["status"] == "FAILED"
            assert config == before
        pipeline = AttackCasesPass(project, profile=None)
        for _ in range(2):
            status = pipeline.run_pipeline(config, skip_tests=True)["status"]
            assert status == ("SUCCESS" if own else "INCOMPLETE") and config == before      # the run's own value wins
        assert AttackCasesPass({}, profile=None).run_pipeline(config, skip_tests=True)["status"] == "INCOMPLETE"


def test_an_opt_out_does_not_switch_off_an_evaluation_that_is_bound():
    pipeline = AttackCasesPass({"release_rag_eval_required": False}, profile=None, rag_eval=lambda config: 0.4)
    assert pipeline.run_pipeline({"faithfulness_threshold": 0.5}, skip_tests=True)["status"] == "FAILED"
    pipeline.rag_eval = lambda config: 0.9
    report = pipeline.run_pipeline({"faithfulness_threshold": 0.5}, skip_tests=True)
    assert report["rag_eval_score"] == 0.9 and report["deployment_metadata"]["rag_evaluation"] == "EVALUATED"


@pytest.mark.parametrize("required", [True, False])
def test_an_evaluation_that_cannot_score_is_incomplete_unless_the_project_opts_out(required):
    """EMP-053: NaN is below no threshold, so it passed the gate as if it were a good score."""
    report = AttackCasesPass({"release_rag_eval_required": required}, profile=None,
                             rag_eval=lambda config: math.nan).run_pipeline(
        {"faithfulness_threshold": 0.5}, skip_tests=True)
    if required:
        assert report["status"] == "INCOMPLETE" and "NaN" in report["error"]
        assert "deployment_metadata" not in report
    else:
        assert report["status"] == "SUCCESS" and report["rag_eval_score"] is None
        assert report["deployment_metadata"]["rag_evaluation"] == "NOT_EVALUATED"


@pytest.mark.parametrize("cloud", ["aws", "azure", "gcp"])
def test_the_deploy_workflows_require_the_evaluation_unless_asked_to_skip_it(cloud):
    text = (Path(__file__).parents[1] / f".github/workflows/deploy-{cloud}.yml").read_text()
    assert yaml.load(text, yaml.BaseLoader)["on"]["workflow_dispatch"]["inputs"]["skip_rag_eval"]["default"] == "false"
    assert "RELEASE_RAG_EVAL_REQUIRED: ${{ !inputs.skip_rag_eval }}" in text
    assert yaml.load(text, yaml.BaseLoader)["on"]["workflow_dispatch"]["inputs"]["allow_missing_evals"]["default"] == "false"
    assert "E2A_RELEASE_GATE_ALLOW_MISSING_EVALS: ${{ inputs.allow_missing_evals }}" in text


# ----------------------------------------------------------------- EMP-055 attack cases that never ran
@pytest.mark.parametrize("cls", [ManagedReleasePipeline, AWSReleasePipeline, AzureReleasePipeline, GCPReleasePipeline])
def test_a_release_whose_attack_cases_never_ran_does_not_say_they_passed(cls):
    config = {"faithfulness_threshold": 0.5}
    report = cls({}, profile=None, rag_eval=lambda config: 0.9).run_pipeline(config, skip_tests=True)
    assert report["stages"]["dynamic_security"] == "NOT_CONFIGURED" and report["stages"]["ragas_gate"] == "PASSED"
    assert report["status"] == "INCOMPLETE" and "deployment_metadata" not in report
    assert "dynamic_security" in report["error"] and "rag_eval" not in report["error"]


@pytest.mark.parametrize("where", ["project", "run", "call", "environment"])
def test_a_project_without_attack_cases_opts_out_with_e2as_setting(where, monkeypatch):
    if where == "environment":
        monkeypatch.setenv("E2A_RELEASE_GATE_ALLOW_MISSING_EVALS", "true")
    off, before = {"release_gate_allow_missing_evals": True}, {"faithfulness_threshold": 0.5}
    config = {**before, **(off if where == "run" else {})}
    pipeline = ManagedReleasePipeline(off if where == "project" else {}, profile=None, rag_eval=lambda config: 0.9)
    report = pipeline.run_pipeline(config, skip_tests=True, **(off if where == "call" else {}))
    assert report["status"] == "SUCCESS", report.get("error")
    assert report["stages"]["dynamic_security"] == "NOT_CONFIGURED" and report["rag_eval_score"] == 0.9
    assert config == {**before, **(off if where == "run" else {})}


def test_attack_cases_that_ran_decide_and_leave_the_callers_config_alone():
    config = {"faithfulness_threshold": 0.5}
    for cases in (True, False):
        class Cases(ManagedReleasePipeline):
            def _run_dynamic_security_checks(self, config, **kwargs):
                return cases
        report = Cases({"release_gate_allow_missing_evals": True}, profile=None, rag_eval=lambda config: 0.9).run_pipeline(
            config, skip_tests=True)
        assert report["status"] == ("SUCCESS" if cases else "FAILED") and config == {"faithfulness_threshold": 0.5}
        assert report["stages"].get("dynamic_security") == ("PASSED" if cases else None)


# ----------------------------------------------------------------- EMP-056 the opt-out must be clear
@pytest.mark.parametrize("value,status", [("", "INCOMPLETE"), (" ", "INCOMPLETE"), ("true", "INCOMPLETE"), ("no", "SUCCESS"),
                                          ("False", "SUCCESS"), ("ture", "FAILED"), ("disabled", "FAILED")])
@pytest.mark.parametrize("where", ["project", "run", "call", "environment"])
def test_only_a_clear_false_releases_without_a_rag_evaluation(where, value, status, monkeypatch):
    if where == "environment":                                 # "": a variable that a deployment left empty
        monkeypatch.setenv("RELEASE_RAG_EVAL_REQUIRED", value)
    given = {"release_rag_eval_required": value}
    report = AttackCasesPass(given if where == "project" else {}, profile=None).run_pipeline(
        {"faithfulness_threshold": 0.5, **(given if where == "run" else {})}, skip_tests=True,
        **(given if where == "call" else {}))
    assert report["status"] == status, report.get("error")
    if status == "FAILED":
        assert "RELEASE_RAG_EVAL_REQUIRED" in report["error"] and "expected true or false" in report["error"]


# ----------------------------------------------------------------- what opens the gate, and what an answer may be
ALLOW, ALLOW_ENV = "release_gate_allow_missing_evals", "E2A_RELEASE_GATE_ALLOW_MISSING_EVALS"


@pytest.mark.parametrize("value,opens", [("false", False), ("no", False), ("0", False), (" ", False), ("true", True), ("ture", None)])
@pytest.mark.parametrize("where", ["project", "run", "call", "environment"])
@pytest.mark.parametrize("cls", [ManagedReleasePipeline, AttackCasesPass])
def test_missing_evaluations_are_allowed_only_by_a_clear_true(cls, where, value, opens, monkeypatch):
    if where == "environment":
        monkeypatch.setenv(ALLOW_ENV, value)
    given, before = {ALLOW: value}, {"faithfulness_threshold": 0.5}
    config = {**before, **(given if where == "run" else {})}
    kept = dict(config)
    report = cls(given if where == "project" else {}, profile=None).run_pipeline(
        config, skip_tests=True, **(given if where == "call" else {}))
    if opens is None:
        assert report["status"] == "FAILED" and ALLOW in report["error"] and "expected true or false" in report["error"]
    elif opens:
        assert report["status"] == "SUCCESS", report.get("error")
    else:                                    # E2A reads the text of a call itself, so that run fails instead
        assert report["status"] == ("FAILED" if where == "call" else "INCOMPLETE")
        assert ALLOW in report["error"] or "rag_eval" in report["error"]
    assert ("deployment_metadata" in report) is bool(opens) and config == kept


@pytest.mark.parametrize("answer", ["FAILED", "PASSED", math.nan, 1, None, [], {"failed": 3}], ids=repr)
def test_an_attack_hook_answers_with_true_false_or_not_configured(answer):
    class Cases(ManagedReleasePipeline):
        def _run_dynamic_security_checks(self, config, **kwargs):
            return answer
    for allow in (True, False):
        report = Cases({ALLOW: allow}, profile=None, rag_eval=lambda config: 0.9).run_pipeline(
            {"faithfulness_threshold": 0.5}, skip_tests=True)
        assert report["status"] == "FAILED" and "must return True, False or NOT_CONFIGURED" in report["error"]


@pytest.mark.parametrize("own_hook", [False, True])
@pytest.mark.parametrize("score", [True, math.inf, -math.inf, "0.9", None], ids=repr)
def test_an_evaluation_answers_with_a_finite_number(score, own_hook):
    class Own(AttackCasesPass):
        def _run_rag_eval(self, config, **kwargs):
            return score
    pipeline = Own({}, profile=None) if own_hook else AttackCasesPass({}, profile=None, rag_eval=lambda config: score)
    report = pipeline.run_pipeline({"faithfulness_threshold": 0.5}, skip_tests=True)
    assert report["status"] == "FAILED" and "must return a finite number" in report["error"]


def test_a_project_with_its_own_evaluation_hook_has_the_same_gate():
    class Own(ManagedReleasePipeline):
        def _run_rag_eval(self, config, **kwargs):
            return 0.9
    for allow, status in (("false", "INCOMPLETE"), ("true", "SUCCESS")):
        assert Own({ALLOW: allow}, profile=None).run_pipeline(
            {"faithfulness_threshold": 0.5}, skip_tests=True)["status"] == status


def test_the_local_log_of_a_release_is_masked(caplog):
    caplog.set_level("INFO")
    log = [{"event": "start", "by": "jane.doe@example.com", "card": 4111111111111111}]
    report = ManagedReleasePipeline({}, profile=None).run_pipeline({}, message_log=log, skip_tests=True)
    assert "[email]" in caplog.text and "jane.doe" not in caplog.text and "4111111" not in caplog.text
    assert report["message_log"][0]["by"] == "jane.doe@example.com"          # the report belongs to the caller
