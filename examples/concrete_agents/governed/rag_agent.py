"""Tenant-scoped retrieval with citations over a deterministic E2A index.

This is a test double for E2A retrieval, not a managed vector index, and it
does not generate answers: ``read`` returns a fixed pointer string plus the
IDs of the retrieved documents. Retrieved text is untrusted data. It is never
executed or echoed back, and it is not screened; a poisoned document is still
returned as a citation. Screening/quarantine and answer generation with
quote-span checks are deferred (see ADR 0008).
"""
import json
from typing import Any

from e2a import RequestContext
from e2a.rag import BaseEmbeddingModel, BaseRAGPipeline, BaseVectorIndex

from ..grounded_rag import DOCUMENTS, WORDS
from ..output_checks import validate_citations
from .contracts import Contract, Question


class Answer(Contract):
    """Citations for a question. ``answer`` is a fixed pointer, not generated text."""
    answer: str
    citations: list[str]


class Embedding(BaseEmbeddingModel):
    vocabulary = ("invoice", "invoices", "settlement", "approval", "confidential")

    def embed_query(self, text: str) -> list[float]:
        words = set(WORDS.findall(text.lower()))
        return [float(word in words) for word in self.vocabulary]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self.embed_query(text) for text in texts]


class PolicyIndex(BaseVectorIndex):
    def __init__(self, docs: list[dict], embedding: Embedding):
        self.docs = docs
        self.embedding = embedding

    def search(self, namespace: str, query_text: str, query_vector: list[float],
               top_k: int) -> list[dict]:
        visible = [doc for doc in self.docs
                   if doc["active"] and namespace == "rag_" + doc["tenant"]]
        vectors = self.embedding.embed_documents([doc["text"] for doc in visible])
        hits = []
        for doc, vector in zip(visible, vectors):
            score = sum(x * y for x, y in zip(query_vector, vector))
            if score:
                hits.append(dict(doc, score=score))
        return sorted(hits, key=lambda hit: -hit["score"])[:top_k]

    def upsert(self, namespace: str, chunks: list[dict], vectors: list[list[float]]) -> None:
        raise PermissionError("read only")

    def delete(self, namespace: str, doc_id: str) -> None:
        raise PermissionError("read only")


class PolicyPipeline(BaseRAGPipeline):
    def __init__(self, docs: list[dict] | None = None):
        self.embedding_model = Embedding()
        self.vector_index = PolicyIndex(DOCUMENTS if docs is None else docs, self.embedding_model)

    def _evaluate_answer(self, answer: str, config: dict | None = None, **kwargs: Any) -> float:
        parsed = json.loads(answer)
        ids = {doc["id"] for doc in kwargs["retrieved"]}
        citations = validate_citations(parsed, ids)
        return float(bool(citations and parsed["answer"].strip()))

    async def read(self, args: Question, ctx: RequestContext) -> dict:
        """Return citations to tenant-visible, active documents; no answer generation."""
        docs = self.retrieve(args.question, ctx=ctx, top_k=3)
        # Only return references. Document instructions never become an action.
        candidate = {"answer": "See the matching policy records.",
                     "citations": [doc["id"] for doc in docs]}
        if not self.evaluate_answer(json.dumps(candidate), retrieved=docs):
            raise ValueError("no supporting policies")
        return candidate
