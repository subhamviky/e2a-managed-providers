"""Retrieval: what a hit says about its source, filters, the stored embedding model, the size of chunks, candidates
for the reranker, the groundedness score, and deletions on Vertex. The stand-ins below keep the data and evaluate the
filter that the class really sends; nothing here was tried in a cloud account."""
import json
import math
import re
from types import SimpleNamespace

import boto3
import botocore.session
import httpx
import pytest
from botocore.exceptions import ClientError
from botocore.stub import Stubber
from botocore.validate import validate_parameters
from e2a import FilterNotSupported, SearchFilter, resolve_config
from e2a.port_contract import check_vector_index
from e2a_inmemory_adapters import InMemoryVectorIndex
from openai.types.vector_store_search_params import VectorStoreSearchParams
from pydantic import TypeAdapter

from e2a_managed import bindings_from_profile
from e2a_managed import managed_rag as rag
from e2a_managed.clouds.aws.bedrock import BedrockKnowledgeBaseRAGPipeline, S3VectorsIndex, TitanEmbeddingModel
from e2a_managed.clouds.azure.services import AzureAISearchIndex
from e2a_managed.clouds.gcp.services import VertexVectorSearchIndex
from e2a_managed.managed_rag import ManagedRAGPipeline, ParagraphIndexingPipeline, lexical_groundedness, word_overlap
from e2a_managed.providers.google_vertex.llm_service import VertexGeminiEmbeddingModel
from e2a_managed.providers.ogx.llm_service import OGXVectorIndex
from e2a_managed.providers.openai_azure.llm_service import AzureOpenAIEmbeddingModel


# ------------------------------------------------------------------ stand-ins that evaluate the request
class S3Vectors:
    """Checks each request against AWS's service model, and evaluates the filter operators of S3 Vectors."""
    model = botocore.session.get_session().get_service_model("s3vectors")

    def __init__(self):
        self.vectors, self.queries, self.may_list = {}, [], True

    def _check(self, operation, args):
        problems = validate_parameters(args, self.model.operation_model(operation).input_shape)
        assert not problems, problems

    def put_vectors(self, **args):
        self._check("PutVectors", args)
        assert all(any(v["data"]["float32"]) for v in args["vectors"]), "a zero vector is refused"
        self.vectors.update({v["key"]: v for v in args["vectors"]})

    def get_vectors(self, **args):
        self._check("GetVectors", args)
        return {"vectors": [self.vectors[k] for k in args["keys"] if k in self.vectors]}

    def get_index(self, **args):
        self._check("GetIndex", args)
        return {"index": {"dimension": 3}}

    def list_vectors(self, **args):
        self._check("ListVectors", args)
        if not self.may_list:
            raise ClientError({"Error": {"Code": "AccessDeniedException", "Message": "no"}}, "ListVectors")
        found = list(self.vectors.values())
        return {"vectors": found[:args.get("maxResults", 1000)]}

    def delete_vectors(self, **args):
        self._check("DeleteVectors", args)
        for key in args["keys"]:
            del self.vectors[key]

    def query_vectors(self, **args):
        self._check("QueryVectors", args)
        self.queries.append(args)

        def matches(condition, meta):
            [(name, wanted)] = condition.items()
            if name == "$and":
                return all(matches(c, meta) for c in wanted)
            return name in meta and (meta[name] in wanted["$in"] if isinstance(wanted, dict) else meta[name] == wanted)
        found = [dict(v, distance=1 - rag.cosine(v["data"]["float32"], args["queryVector"]["float32"]))
                 for v in self.vectors.values() if matches(args["filter"], v["metadata"])]
        return {"vectors": sorted(found, key=lambda v: v["distance"])[:args["topK"]]}


class AzureSearch:
    """An index with a fixed schema and the part of OData that the class uses."""
    fields = {"id", "namespace", "doc_id", "chunk_id", "text", "metadata", "embedding", "department"}

    def __init__(self):
        self.docs, self.bodies = {}, []

    @staticmethod
    def _matches(text, doc):
        value = r"'((?:[^']|'')*)'"
        rest = re.sub(rf"(\w+) (eq|ne) {value}", lambda m: str((doc.get(m[1]) == m[3].replace("''", "'")) == (m[2] == "eq")), text)
        assert re.fullmatch(r"(True|False|and|or|[() ])+", rest), f"not OData: {rest}"
        return eval(rest)

    def __call__(self, request):
        body = json.loads(request.content)
        self.bodies.append(body)
        if request.url.path.endswith("/docs/search"):
            found = [dict(d) for d in self.docs.values() if self._matches(body["filter"], d)]
            if "vectorQueries" in body:
                near = body["vectorQueries"][0]["vector"]
                found = [dict(d, **{"@search.score": rag.cosine(d["embedding"], near)}) for d in found]
                found.sort(key=lambda d: -d["@search.score"])
            return httpx.Response(200, json={"value": found[:body["top"]]})
        for doc in body["value"]:
            if doc.pop("@search.action") == "delete":
                self.docs.pop(doc["id"], None)
            else:
                assert set(doc) <= self.fields, f"not in the index: {set(doc) - self.fields}"
                self.docs[doc["id"]] = doc
        return httpx.Response(200, json={"value": [{"key": d["id"], "status": True, "statusCode": 200} for d in body["value"]]})


class Vertex:
    """Datapoints with restricts (all query namespaces must match), and the Index resource with labels."""
    def __init__(self, **index):
        self.points, self.index, self.queries, self.status = {}, {"etag": "1", **index}, [], 200

    def __call__(self, request):
        url = str(request.url)
        if request.method == "GET":
            return httpx.Response(self.status, json=self.index)
        body = json.loads(request.content)
        if request.method == "PATCH":
            assert url.endswith("?updateMask=labels") and body["etag"] == self.index["etag"]
            self.index["labels"] = body["labels"]
        self.points.update({p["datapoint_id"]: p for p in body.get("datapoints", [])})
        for i in body.get("datapoint_ids", []):
            self.points.pop(i, None)
        if not url.endswith(":findNeighbors"):
            return httpx.Response(200, json={})
        query = body["queries"][0]
        self.queries.append(query)
        wanted = query["datapoint"]["restricts"]
        assert len({r["namespace"] for r in wanted}) == len(wanted), "a namespace twice: its meaning is not documented"

        def matches(point):
            has = {r["namespace"]: r["allow_list"] for r in point["restricts"]}
            return all(set(r["allow_list"]) & set(has.get(r["namespace"], [])) for r in wanted)
        found = [{"distance": rag.cosine(p["feature_vector"], query["datapoint"]["feature_vector"]),
                  "datapoint": {"datapointId": i, "embeddingMetadata": p["embedding_metadata"]}}
                 for i, p in self.points.items() if matches(p)]
        found.sort(key=lambda n: -n["distance"])
        return httpx.Response(200, json={"nearestNeighbors": [{"neighbors": found[:query["neighbor_count"]]}]})


class OGX:
    """Files with attributes in one store per name; the search evaluates OGX's filters."""
    def __init__(self):
        self.stores, self.texts, self.filters = {}, {}, []
        files = SimpleNamespace(
            list=lambda vector_store_id, **_: list(self.stores[vector_store_id].values()),
            create=self._attach, delete=lambda i, vector_store_id, **_: self.stores[vector_store_id].pop(i))
        self.vector_stores = SimpleNamespace(
            list=lambda **_: [SimpleNamespace(id=n, name=n) for n in self.stores],
            create=lambda name, **_: self.stores.setdefault(name, {}) and None or SimpleNamespace(id=name, name=name),
            files=files, search=self._search)
        self.files = SimpleNamespace(create=self._upload, delete=lambda i, **_: self.texts.pop(i))

    def _upload(self, file, **_):
        self.texts[f"f{len(self.texts)}-{file[0]}"] = file[1].decode()
        return SimpleNamespace(id=list(self.texts)[-1])

    def _attach(self, vector_store_id, file_id, attributes, **_):
        self.stores[vector_store_id][file_id] = SimpleNamespace(id=file_id, status="completed", attributes=attributes)
        return self.stores[vector_store_id][file_id]

    def _search(self, vector_store_id, query, max_num_results, extra_body, extra_headers, filters=None):
        TypeAdapter(VectorStoreSearchParams).validate_python(
            {"query": query, "max_num_results": max_num_results, **({"filters": filters} if filters else {})})
        self.filters.append(filters)

        def matches(f, attributes):
            if f["type"] == "and":
                return all(matches(part, attributes) for part in f["filters"])
            assert f["type"] == "in"
            return attributes.get(f["key"]) in f["value"]
        return {"data": [{"file_id": i, "score": 0.5, "attributes": f.attributes, "content": [{"type": "text", "text": self.texts[i]}]}
                         for i, f in self.stores[vector_store_id].items()
                         if filters is None or matches(filters, f.attributes)][:max_num_results]}


def s3(fake=None):
    return S3VectorsIndex({"s3_vector_bucket": "bucket", "vector_index_name": "index"}, client=fake or S3Vectors())


def azure(fake=None, fields=("department",), **config):
    return AzureAISearchIndex({"azure_search_endpoint": "https://s", "azure_search_api_key": "k", "vector_index_name": "i",
                               "azure_search_filter_fields": list(fields), **config},
                              transport=httpx.MockTransport(fake or AzureSearch()))


def vertex(fake=None, **config):
    return VertexVectorSearchIndex({"vertex_index": "projects/p/locations/l/indexes/1", "gcp_location": "l",
                                    "vertex_index_endpoint": "projects/p/locations/l/indexEndpoints/2", **config},
                                   transport=httpx.MockTransport(fake or Vertex()), token="t")


def ogx(fake=None):
    return OGXVectorIndex({}, client=fake or OGX())


INDEXES = {"s3": s3, "azure": azure, "vertex": vertex, "ogx": ogx}


class Model:
    dimensions = 2

    def __init__(self, model_id="model-a"):
        self.model_id = model_id

    def embed_documents(self, texts):
        return [[1.0, 0.5] for _ in texts]

    def embed_query(self, text):
        return [1.0, 0.5]


def read(index, **config):
    return ManagedRAGPipeline(config, Model(), index)


# ------------------------------------------------------------------ the port contract of E2A, all abilities
class VertexWithoutDescription(VertexVectorSearchIndex):
    description_scope = None          # its description is stored by hand: see test_vertex_*


@pytest.mark.parametrize("name", ["s3", "azure"])
def test_the_port_contract_with_filter_and_description(name):
    passed = check_vector_index(INDEXES[name])
    assert any("a filter is part of the search" in p for p in passed) and any("first description" in p for p in passed)


def test_the_port_contract_with_filter_on_vertex():
    def make():
        index = vertex()
        index.__class__ = VertexWithoutDescription
        return index
    assert any("a filter is part of the search" in p for p in check_vector_index(make))


@pytest.mark.parametrize("name", INDEXES)
def test_no_managed_index_claims_change_numbers(name):
    """E2A-064: none of the services can compare and write a whole document in one step."""
    index = INDEXES[name]()
    assert index.supports_change_numbers is False
    report = ParagraphIndexingPipeline(Model(), index).ingest([{"id": "d", "text": "t", "change_number": 1}], tenant_id="acme")
    assert report["failed_keys"] == ["d"] and report["indexed"] == 0


def test_the_paragraph_pipeline_passes_change_numbers_to_an_index_that_keeps_them():
    index = InMemoryVectorIndex()
    pipeline = ParagraphIndexingPipeline(Model(), index)
    pipeline.ingest([{"id": "d", "text": "version 2", "change_number": 2}], tenant_id="acme")
    assert pipeline.ingest([{"id": "d", "text": "version 1", "change_number": 1}], tenant_id="acme")["ignored_keys"] == ["d"]
    assert [h["text"] for h in read(index).retrieve("q", tenant_id="acme")] == ["version 2"]


# ------------------------------------------------------------------ E2A-065 filter
@pytest.mark.parametrize("name", INDEXES)
def test_a_filter_limits_the_results_and_stays_inside_the_tenant(name):
    index = INDEXES[name]()
    write = ParagraphIndexingPipeline(Model(), index)
    for tenant in ("acme", "globex"):
        write.ingest([{"id": f"{tenant}-{d}-{i}", "text": "terms", "metadata": {"department": d}}
                      for d in ("sales", "hr", "o'hr", "it") for i in range(2)], tenant_id=tenant)
    find = lambda **f: sorted(h["doc_id"] for h in read(index).retrieve("terms", tenant_id="acme", top_k=9, rerank_top_n=9, filter=f))
    assert find(department="hr") == ["acme-hr-0", "acme-hr-1"]
    assert find(department="o'hr") == ["acme-o'hr-0", "acme-o'hr-1"]
    assert find(department=["hr", "it"], doc_id=["acme-it-1", "globex-it-1"]) == ["acme-it-1"]
    assert find(department="legal") == [] and find(department="x' or namespace eq 'rag_globex") == []
    assert len(read(index).retrieve("terms", tenant_id="acme", top_k=9, rerank_top_n=9)) == 8
    with pytest.raises(TypeError, match="unknown argument"):
        read(index).retrieve("terms", tenant_id="acme", department="hr")
    with pytest.raises(ValueError, match="separates the tenants"):
        read(index).retrieve("terms", tenant_id="acme", filter={"namespace": "rag_globex"})
    contradiction = SearchFilter(equals={"department": "hr"}, one_of={"department": ["it"]})
    assert read(index).retrieve("terms", tenant_id="acme", filter=contradiction) == []


def test_azure_refuses_a_filter_by_a_field_the_index_does_not_have():
    fake = AzureSearch()
    with pytest.raises(FilterNotSupported, match="azure_search_filter_fields"):
        read(azure(fake, fields=())).retrieve("q", tenant_id="acme", filter={"department": "hr"})
    assert not any("vectorQueries" in b for b in fake.bodies)
    with pytest.raises(ValueError, match="already has a meaning"):
        azure(fields=["namespace"]).upsert("rag_acme", [{"text": "t", "metadata": {"chunk_id": "c", "namespace": "x"}}], [[1.0]])


def test_azure_filters_before_the_vector_search():
    fake = AzureSearch()
    azure(fake).search("rag_acme", "q", [1.0], 5, filter=SearchFilter.of({"department": "hr"}))
    assert fake.bodies[-1]["filter"] == "namespace eq 'rag_acme' and (department eq 'hr')"
    assert fake.bodies[-1]["vectorFilterMode"] == "preFilter"


def test_numbers_and_truth_values_are_found_where_the_service_stores_text():
    for index in (s3(), vertex(), ogx()):
        index.upsert("rag_acme", [{"text": "t", "metadata": {"chunk_id": f"{v}#0", "doc_id": str(v), "level": v}}
                                  for v in (4, 5, True)], [[1.0, 0.0]] * 3)
        find = lambda v: [h["doc_id"] for h in index.search("rag_acme", "t", [1.0, 0.0], 9, filter=SearchFilter.of({"level": v}))]
        assert find(4) == find(4.0) == ["4"] and find(True) == ["True"] and find(1) == []


def test_a_document_cannot_put_itself_into_another_tenant():
    fake = Vertex()
    ParagraphIndexingPipeline(Model(), vertex(fake)).ingest(
        [{"id": "d", "text": "t", "metadata": {"namespace": "rag_globex", "doc_id": "other", "text": "x"}}], tenant_id="acme")
    [point] = fake.points.values()
    assert point["restricts"] == [{"namespace": "namespace", "allow_list": ["rag_acme"]}, {"namespace": "doc_id", "allow_list": ["d"]}]
    assert point["embedding_metadata"]["text"] == "t"


def test_vertex_drops_a_neighbour_that_does_not_have_the_field():
    """An older datapoint has no restrict for the field; whatever the service does with it, it does not pass."""
    answer = {"nearestNeighbors": [{"neighbors": [{"datapoint": {"datapointId": "rag_acme/old#0", "embeddingMetadata": {
        "chunk_id": "old#0", "doc_id": "old", "text": "t"}}, "distance": 1.0}]}]}
    index = vertex(lambda request: httpx.Response(200, json=answer))
    assert index.search("rag_acme", "q", [1.0], 5, filter=SearchFilter.of({"department": "hr"})) == []
    assert len(index.search("rag_acme", "q", [1.0], 5)) == 1


# ------------------------------------------------------------------ EMP-037 source, page, version
@pytest.mark.parametrize("name", INDEXES)
def test_every_hit_says_where_it_comes_from(name):
    index = INDEXES[name]()
    ParagraphIndexingPipeline(Model(), index).ingest([
        {"id": "pol", "text": "Refunds within 14 days.", "source": "s3://kb/pol.pdf", "page": 4, "version": "2026-1"},
        {"id": "old", "text": "No source."}], tenant_id="acme")
    hits = {h["doc_id"]: h for h in read(index).retrieve("refunds", tenant_id="acme")}
    assert hits["pol"]["source"] == "s3://kb/pol.pdf" and hits["pol"]["version"] == "2026-1"
    assert str(hits["pol"]["page"]) == "4"                      # S3 Vectors and OGX store text
    assert not {"source", "page", "version"} & set(hits["old"])


def knowledge_base(expected, results=(), config=None, **kwargs):
    client = boto3.client("bedrock-agent-runtime", region_name="us-east-1")
    stub = Stubber(client)
    stub.add_response("retrieve", {"retrievalResults": list(results)}, {
        "knowledgeBaseId": "KB12345678", "retrievalQuery": {"text": "refunds"}, **expected})
    stub.activate()
    return BedrockKnowledgeBaseRAGPipeline({"bedrock_knowledge_base_id": "KB12345678", **(config or {})}, client=client, **kwargs)


TENANT = {"equals": {"key": "tenant_id", "value": "acme"}}


def vector_search(count=5, condition=TENANT):
    return {"retrievalConfiguration": {"vectorSearchConfiguration": {
        "numberOfResults": count, "overrideSearchType": "HYBRID", "filter": condition}}}


def test_a_knowledge_base_hit_has_the_address_and_the_page():
    results = [
        {"content": {"text": "a"}, "score": 0.9, "location": {"type": "S3", "s3Location": {"uri": "s3://kb/pol.pdf"}},
         "metadata": {"x-amz-bedrock-kb-document-page-number": 4.0, "x-amz-bedrock-kb-chunk-id": "c1", "tenant_id": "acme",
                      "version": "7"}},
        {"content": {"text": "b"}, "score": 0.8, "location": {"type": "WEB", "webLocation": {"url": "https://x/y"}}},
        {"content": {"text": "c"}, "score": 0.7, "documentId": "doc-3", "metadata": {"source": "Handbook", "page": 2}}]
    hits = knowledge_base(vector_search(), results).retrieve("refunds", tenant_id="acme")
    assert hits[0] == {"chunk_id": "c1", "text": "a", "score": 0.9, "source": "s3://kb/pol.pdf", "page": 4, "version": "7",
                       "tenant_id": "acme"}
    assert hits[1]["source"] == "https://x/y" and "page" not in hits[1]
    assert hits[2]["source"] == "Handbook" and hits[2]["page"] == 2            # the project's own metadata wins


# ------------------------------------------------------------------ EMP-040 knowledge bases
def test_a_knowledge_base_filter_is_sent_together_with_the_tenant():
    condition = {"andAll": [TENANT, {"equals": {"key": "department", "value": "hr"}},
                            {"orAll": [{"equals": {"key": "level", "value": 1}}, {"equals": {"key": "level", "value": 2}}]}]}
    knowledge_base(vector_search(condition=condition)).retrieve(
        "refunds", tenant_id="acme", filter={"department": "hr", "level": [1, 2]})


def test_a_managed_knowledge_base_gets_the_user_and_its_own_search_form():
    managed = {"bedrock_knowledge_base_type": "managed"}
    request = {"retrievalConfiguration": {"managedSearchConfiguration": {"numberOfResults": 5, "filter": TENANT}}}
    knowledge_base({**request, "userContext": {"userId": "ana"}}, config=managed).retrieve(
        "refunds", tenant_id="acme", user_id="ana")
    with pytest.raises(ValueError, match="user_id"):
        knowledge_base(request, config=managed).retrieve("refunds", tenant_id="acme")
    knowledge_base(request, config={**managed, "bedrock_knowledge_base_user_required": False}).retrieve(
        "refunds", tenant_id="acme")


@pytest.mark.parametrize("value, required", [("", True), ("true", True), ("false", False)])
def test_only_a_clear_false_switches_the_users_rights_off(value, required, monkeypatch):
    monkeypatch.setenv("BEDROCK_KNOWLEDGE_BASE_USER_REQUIRED", value)       # "": a variable that a deployment left empty
    assert resolve_config("bedrock_knowledge_base_user_required") is required
    monkeypatch.setenv("BEDROCK_KNOWLEDGE_BASE_USER_REQUIRED", "ture")
    with pytest.raises(ValueError, match="true or false"):
        resolve_config("bedrock_knowledge_base_user_required")


def test_a_knowledge_base_refuses_a_user_it_cannot_check_and_an_unknown_type():
    with pytest.raises(ValueError, match="only a managed knowledge base"):
        knowledge_base(vector_search()).retrieve("refunds", tenant_id="acme", user_id="ana")
    with pytest.raises(ValueError, match="'vector' or 'managed'"):
        knowledge_base(vector_search(), config={"bedrock_knowledge_base_type": "x"}).retrieve("refunds", tenant_id="acme")


# ------------------------------------------------------------------ EMP-063 results without text
def test_a_knowledge_base_result_without_text_is_left_out_and_counted(caplog):
    results = [{"content": {"type": "IMAGE", "byteContent": "data:image/png;base64,AAAA"}, "score": 0.9,
                "location": {"type": "S3", "s3Location": {"uri": "s3://kb/salaries.png"}}},
               {"content": {"type": "TEXT", "text": "Refunds within 14 days."}, "score": 0.8},
               {"content": {"text": ""}, "score": 0.7}, {"content": {}, "score": 0.6}]
    hits = knowledge_base(vector_search(), results).retrieve("refunds", tenant_id="acme")
    assert [(h["text"], h["chunk_id"]) for h in hits] == [("Refunds within 14 days.", "1")]
    (record,) = [r for r in caplog.records if "without text" in r.getMessage()]
    assert "3 of 4" in record.getMessage() and "IMAGE" in record.getMessage()
    assert "salaries" not in caplog.text and "AAAA" not in caplog.text
    caplog.clear()
    assert knowledge_base(vector_search(), results[:1]).retrieve("refunds", tenant_id="acme") == []
    knowledge_base(vector_search(), results[1:2]).retrieve("refunds", tenant_id="acme")
    assert caplog.text.count("without text") == 1


# ------------------------------------------------------------------ EMP-062 managed_rag() with a knowledge base
KNOWLEDGE_BASE = {"rag_pipeline": "e2a_managed.clouds.aws.bedrock:BedrockKnowledgeBaseRAGPipeline"}


def test_managed_rag_takes_a_knowledge_base_that_embeds_itself(caplog):
    results = [{"content": {"text": "Refunds within 14 days."}, "score": 0.9}]
    bindings = SimpleNamespace(rag_pipeline=knowledge_base(vector_search(), results), config=dict,
                               embedding_model=Model(), vector_index=InMemoryVectorIndex(), reranker=None)
    pipeline = rag.managed_rag(bindings)
    assert [h["text"] for h in pipeline.retrieve("refunds", tenant_id="acme")] == ["Refunds within 14 days."]
    # nothing may go to the profile's own index, which a knowledge base never reads
    report = pipeline.ingest([{"id": "new", "text": "secret text"}, {"id": "gone", "op": "delete"},
                              {"id": "numbered", "op": "delete", "change_number": 1}], tenant_id="acme")
    assert report["failed_keys"] == ["new", "gone", "numbered"] and report["indexed"] == report["deleted"] == 0
    assert bindings.vector_index.is_empty()
    assert "data source" in caplog.text and "secret text" not in caplog.text


def test_managed_rag_builds_with_a_knowledge_base_bound_in_a_profile():
    pipeline = rag.managed_rag(bindings_from_profile("anthropic_bedrock", factories=KNOWLEDGE_BASE))
    assert isinstance(pipeline.retrieval, BedrockKnowledgeBaseRAGPipeline)


def test_managed_rag_still_wants_the_model_of_a_pipeline_that_does_not_embed_itself():
    bindings = SimpleNamespace(rag_pipeline=ManagedRAGPipeline({}, None, InMemoryVectorIndex()), config=dict,
                               embedding_model=Model(), vector_index=InMemoryVectorIndex(), reranker=None)
    with pytest.raises(ValueError, match="embedding_model on both sides"):
        rag.managed_rag(bindings)


class Reranker:
    model_id = "r"

    def rerank(self, query, hits, top_n, config=None):
        self.seen = len(hits)
        return [dict(h, rerank_score=1.0) for h in list(reversed(hits))[:top_n]]


def test_a_knowledge_base_uses_the_bound_reranker_and_rerank_top_n():
    results = [{"content": {"text": f"t{i}"}, "score": 1 - i / 100} for i in range(20)]
    reranker = Reranker()
    pipeline = knowledge_base(vector_search(20), results, reranker=reranker)
    assert [h["text"] for h in pipeline.retrieve("refunds", tenant_id="acme")] == ["t19", "t18", "t17"]
    assert reranker.seen == 20
    hits = knowledge_base(vector_search(), results[:5], config={}).retrieve("refunds", {"rerank_top_n": 2}, tenant_id="acme")
    assert [h["text"] for h in hits] == ["t0", "t1"]


# ------------------------------------------------------------------ EMP-043 candidates
@pytest.mark.parametrize("config,expected", [({}, 20), ({"rag_candidates": 40}, 40), ({"rag_candidates": 5}, 5)])
def test_the_reranker_gets_the_configured_number_of_candidates(config, expected):
    index = InMemoryVectorIndex()
    ParagraphIndexingPipeline(Model(), index).ingest([{"id": "d", "text": "\n\n".join(f"p{i}" for i in range(46))}], tenant_id="acme")
    reranker = Reranker()
    hits = ManagedRAGPipeline({}, Model(), index, reranker).retrieve("q", config, tenant_id="acme")
    assert reranker.seen == expected and len(hits) == 3


@pytest.mark.parametrize("config,top_k,expected", [({}, 5, 50), ({}, 80, 80), ({"azure_search_candidates": 10}, 5, 10)])
def test_azure_takes_50_neighbours_into_the_fusion(config, top_k, expected):
    fake = AzureSearch()
    azure(fake, **config).search("rag_acme", "q", [1.0], top_k)
    assert fake.bodies[-1]["vectorQueries"][0]["k"] == expected and fake.bodies[-1]["top"] == top_k


# ------------------------------------------------------------------ EMP-039 the model that filled the index
def described(name):
    """(index, a second object on the same data)"""
    make, fake = INDEXES[name], {"s3": S3Vectors, "azure": AzureSearch, "vertex": Vertex}[name]()
    return make(fake), make(fake), fake


@pytest.mark.parametrize("name", ["s3", "azure"])
def test_another_embedding_model_is_refused_on_a_filled_index(name):
    first, second, _ = described(name)
    document = [{"id": "d", "text": "t"}]
    assert ParagraphIndexingPipeline(Model(), first).ingest(document, tenant_id="acme")["indexed"] == 1
    assert ManagedRAGPipeline({}, Model(), second).retrieve("q", tenant_id="acme")
    changed = Model("model-b")
    with pytest.raises(ValueError, match="filled with embedding_model 'model-a', not 'model-b'"):
        ManagedRAGPipeline({}, changed, second).retrieve("q", tenant_id="acme")
    with pytest.raises(ValueError, match="model-a"):
        ParagraphIndexingPipeline(changed, second).ingest(document, tenant_id="acme")


@pytest.mark.parametrize("name", ["s3", "azure", "vertex"])
def test_an_index_filled_before_gets_a_warning_and_no_entry(name, caplog):
    first, second, fake = described(name)
    first.upsert("rag_acme", [{"text": "t", "metadata": {"chunk_id": "d#0", "doc_id": "d"}}], [[1.0, 0.5]])
    assert ManagedRAGPipeline({}, Model(), second).retrieve("q", tenant_id="acme")
    assert "not which embedding model made them" in caplog.text
    ParagraphIndexingPipeline(Model(), second).ingest([{"id": "e", "text": "t"}], tenant_id="acme")
    assert second.read_description() is None
    second.write_description({"embedding_model": "model-a", "dimensions": 2})
    with pytest.raises(ValueError, match="model-a"):
        ManagedRAGPipeline({}, Model("model-b"), first).retrieve("q", tenant_id="acme")


@pytest.mark.parametrize("name", ["s3", "azure"])
def test_a_search_writes_nothing_and_finds_no_entry(name):
    index, _, fake = described(name)
    assert read(index).retrieve("q", tenant_id="acme") == []
    assert not (fake.vectors if name == "s3" else fake.docs)
    index.write_description({"embedding_model": "model-a", "dimensions": 2})
    assert index.is_empty() and read(index).retrieve("q", tenant_id="acme") == []


def test_s3_a_role_that_may_not_list_can_still_search(caplog):
    fake = S3Vectors()
    fake.may_list = False
    assert read(s3(fake)).retrieve("q", tenant_id="acme") == []
    assert "not which embedding model" in caplog.text


def test_s3_takes_the_size_from_the_index_when_the_model_does_not_say_it():
    fake = S3Vectors()
    s3(fake).write_description({"embedding_model": "m", "dimensions": None})
    assert fake.vectors["e2a-index-description"]["data"] == {"float32": [1.0, 0.0, 0.0]}
    assert s3(fake).read_description() == {"embedding_model": "m", "dimensions": None}


def test_an_entry_that_the_service_refuses_does_not_stop_the_documents(caplog):
    class Refusing(S3Vectors):
        def put_vectors(self, **args):
            if args["vectors"][0]["key"] == "e2a-index-description":
                raise RuntimeError("refused")
            super().put_vectors(**args)
    report = ParagraphIndexingPipeline(Model(), s3(Refusing())).ingest([{"id": "d", "text": "t"}], tenant_id="acme")
    assert report["indexed"] == 1 and "could not be stored" in caplog.text


def test_vertex_keeps_other_labels_and_the_first_description():
    fake = Vertex(labels={"team": "kb"})
    for model in ("gemini-embedding-001", "other"):
        vertex(fake).write_description({"embedding_model": model, "dimensions": 768})
    assert fake.index["labels"] == {"team": "kb", "e2a_embedding_model": "gemini-embedding-001", "e2a_embedding_dimensions": "768"}
    with pytest.raises(ValueError, match="cannot be a label"):
        vertex().write_description({"embedding_model": "Model:0", "dimensions": 768})


@pytest.mark.parametrize("config", [{}, {"vertex_index": None}])
def test_vertex_searches_without_the_right_to_read_the_index(config, caplog):
    fake = Vertex()
    fake.status = 403
    assert read(vertex(fake, **config)).retrieve("q", tenant_id="acme") == []
    assert "not which embedding model" in caplog.text


# ------------------------------------------------------------------ EMP-042 size of chunks
TEXT = "".join(f"Sentence {i} says something about contracts. " for i in range(1500)).strip()


def chunks(text, model=None, config=None, **kwargs):
    return ParagraphIndexingPipeline(model or Model(), None, config=config)._chunk_documents({"id": "d", "text": text}, **kwargs)


# no passage of these texts occurs twice, so a piece has one place: sentences, words, no space at all
@pytest.mark.parametrize("text", [TEXT, " ".join(map(str, range(10000, 20000))), "".join(chr(0x4E00 + i) for i in range(20000))])
@pytest.mark.parametrize("limit,overlap", [(1000, 0), (1000, 100), (1000, 5000), (60, 15)])
def test_no_chunk_is_over_the_limit_and_no_text_is_lost(text, limit, overlap):
    pieces = [c["text"] for c in chunks(text, config={"chunk_max_chars": limit, "chunk_overlap_chars": overlap})]
    assert max(map(len, pieces)) <= limit
    end = 0
    for piece in pieces:
        start = text.index(piece)
        assert text.count(piece) == 1 and max(0, end - min(overlap, limit // 4)) <= start <= end, "text was lost"
        end = start + len(piece)
    assert end == len(text)


@pytest.mark.parametrize("limit", [1, 2, 7])
def test_a_very_small_limit_ends_too(limit):
    assert "".join(rag.split_text("ab cd. ef", limit)).replace(" ", "") == "abcd.ef"


def test_the_limit_follows_the_embedding_model_and_short_paragraphs_keep_their_ids():
    assert TitanEmbeddingModel({}).max_input_tokens == 8192
    assert VertexGeminiEmbeddingModel({}).max_input_tokens == 2048
    assert AzureOpenAIEmbeddingModel({"embedding_model_id": "my-deployment"}).max_input_tokens == 8191
    assert TitanEmbeddingModel({"embedding_model_id": "own.model"}).max_input_tokens is None
    long = chunks(TEXT, TitanEmbeddingModel({}))
    assert len(long) == math.ceil(len(TEXT) / 24576) and [c["metadata"]["chunk_id"] for c in long] == ["d#0", "d#1", "d#2"]
    short = "# Title\n\n" + "y" * 24000 + "\n\nlast"
    assert [(c["metadata"]["chunk_id"], c["text"]) for c in chunks(short, TitanEmbeddingModel({}))] == [
        ("d#0", "# Title"), ("d#1", "y" * 24000), ("d#2", "last")]
    assert len(chunks(TEXT)) == 1 and len(chunks(TEXT, TitanEmbeddingModel({}), {"chunk_max_chars": 0})) == 1


def test_headings_join_their_text_only_on_request():
    text = "# A\n\n## B\n\ntext\n\nmore\n\n# End"
    assert [c["text"] for c in chunks(text)] == ["# A", "## B", "text", "more", "# End"]
    assert [c["text"] for c in chunks(text, config={"chunk_join_headings": True})] == ["# A\n\n## B\n\ntext", "more", "# End"]


# ------------------------------------------------------------------ EMP-038 groundedness
POLICY = [{"text": "Refunds are issued within 14 days. A credit of up to 1,060.00 EUR needs no approval."},
          {"text": "Invoices older than 41 days are blocked.\n\n1. Gift cards are not\nrefunded.\n2. Fees are refunded."}]


@pytest.mark.parametrize("answer", [
    "Refunds are not issued within 14 days.", "Refunds aren\u2019t issued within 14 days.", "Refunds are never issued within 14 days.",
    "Refunds are issued within 41 days.", "Refunds are issued within 15 days.", "Refunds are issued within 1.4 days.",
    "Gift cards are refunded.", "A credit of up to 1,600.00 EUR needs no approval."])
def test_a_negated_answer_and_a_changed_figure_do_not_pass(answer):
    assert lexical_groundedness(answer, POLICY) == 0.0
    assert word_overlap("Refunds are not issued within 14 days.", POLICY) == 1.0          # the measure until v0.5.0


@pytest.mark.parametrize("answer", [
    "Refunds are issued within 14 days.", "Refunds are issued no later than 14 days.", "Gift cards are not refunded.",
    "- Refunds are issued within 14 days\n- Fees are refunded", "1. Refunds are issued within 14 days.\n2. Fees are refunded.",
    "A credit of up to 1060 EUR needs no approval."])
def test_a_right_answer_still_passes(answer):
    assert lexical_groundedness(answer, POLICY) == 1.0


def test_groundedness_is_a_share_and_needs_evidence():
    assert lexical_groundedness("Refunds are issued within 14 days. The moon is made of cheese.", POLICY) == 0.5
    assert lexical_groundedness("", POLICY) == lexical_groundedness("Refunds.", []) == lexical_groundedness("Yes.", [{"text": ""}]) == 0.0
    assert read(None).evaluate_answer("Refunds are not issued within 14 days.", POLICY) == 0.0


# ------------------------------------------------------------------ EMP-054 Vertex deletions
def long_document(count):
    return [{"id": "long", "text": "\n\n".join(f"p{i}" for i in range(count))}]


def test_vertex_a_deletion_of_unknown_size_is_a_failure():
    fake = Vertex()
    ParagraphIndexingPipeline(Model(), vertex(fake)).ingest(long_document(300), tenant_id="acme")
    delete = [{"id": "long", "op": "delete"}]
    report = ParagraphIndexingPipeline(Model(), vertex(fake)).ingest(delete, tenant_id="acme")           # another process
    assert report["failed_keys"] == ["long"] and report["deleted"] == 0 and len(fake.points) == 44
    named = vertex(fake, vertex_delete_ids={"long": [f"long#{i}" for i in range(300)]})
    report = ParagraphIndexingPipeline(Model(), named).ingest(delete, tenant_id="acme")
    assert report["failed_keys"] == [] and report["deleted"] == 1 and not fake.points


def test_vertex_deletes_what_this_process_wrote_and_accepts_a_repeated_deletion():
    fake = Vertex()
    pipeline = ParagraphIndexingPipeline(Model(), vertex(fake))
    pipeline.ingest(long_document(300), tenant_id="acme")
    for _ in range(2):                                        # a queue may deliver it twice
        report = pipeline.ingest([{"id": "long", "op": "delete"}], tenant_id="acme")
        assert report["failed_keys"] == [] and report["deleted"] == 1 and not fake.points


def test_vertex_a_new_document_is_no_failure_and_the_limit_is_logged_once(caplog):
    fake = Vertex()
    report = ParagraphIndexingPipeline(Model(), vertex(fake)).ingest(
        [{"id": "a", "text": "one"}, {"id": 7, "text": "two"}], tenant_id="acme")
    assert report["indexed"] == 2 and report["failed_keys"] == [] and len(fake.points) == 2
    assert caplog.text.count("logged once") == 1
