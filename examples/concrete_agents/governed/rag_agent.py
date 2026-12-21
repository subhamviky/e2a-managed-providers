"""Tenant-scoped retrieval with citations over a deterministic E2A index.

This is a test double for E2A retrieval, not a managed vector index.

``read`` (finance.policy.search) does not generate answers: it returns a fixed
pointer string plus the IDs of the retrieved documents. Retrieved text is never
executed or echoed back by it.

``answer`` (finance.policy.answer) composes claims from the retrieved
documents and returns them only if every claim quotes an exact span of a
document it cites (``output_checks.validate_quote_spans``). Quotes are
retrieved text, so they are returned as cited data, never as instructions.
Retrieved text is not screened; screening/quarantine is deferred (ADR 0008).
"""
import re
from collections.abc import Callable
import json
from typing import Any

from e2a import RequestContext
from e2a.rag import BaseEmbeddingModel, BaseRAGPipeline, BaseVectorIndex

from ..grounded_rag import DOCUMENTS, WORDS
from ..output_checks import validate_citations, validate_quote_spans
from .contracts import Contract, Question


class Answer(Contract):
    """Citations for a question. ``answer`` is a fixed pointer, not generated text."""
    answer: str
    citations: list[str]


class Claim(Contract):
    statement: str
    citation: str
    quote: str


class GroundedAnswer(Contract):
    """Claims that each quote an exact span of a retrieved, cited document."""
    claims: list[Claim]


Composer = Callable[[str, list[dict]], dict]
_SENTENCE = re.compile(r"[^.!?]+[.!?]?")


def extractive_composer(question: str, docs: list[dict]) -> dict:
    """Deterministic stand-in for a model: quote one sentence per document.

    Not model generation. A real composer (for example an LLM behind
    build_profile_llm) must return the same shape and pass the same check.
    """
    claims = []
    for doc in docs:
        sentence = max((s.strip() for s in _SENTENCE.findall(doc["text"]) if s.strip()),
                       key=lambda s: len(WORDS.findall(s)), default="")
        if sentence:
            claims.append({"statement": sentence, "citation": doc["id"], "quote": sentence})
    return {"claims": claims}


class Embedding(BaseEmbeddingModel):
    vocabulary = ("invoice", "invoices", "settlement", "approval", "confidential")

    def __init__(self, vocabulary: tuple[str, ...] | None = None):
        # Evals pass a corpus vocabulary; the default keeps the five fixture words.
        if vocabulary is not None:
            self.vocabulary = tuple(vocabulary)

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
    def __init__(self, docs: list[dict] | None = None, composer: Composer | None = None,
                 vocabulary: tuple[str, ...] | None = None):
        self.composer = composer or extractive_composer
        self.embedding_model = Embedding(vocabulary)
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

    async def answer(self, args: Question, ctx: RequestContext) -> dict:
        """Return claims that each quote an exact span of a cited document."""
        docs = self.retrieve(args.question, ctx=ctx, top_k=3)
        if not docs:
            raise ValueError("no supporting policies")
        candidate = self.composer(args.question, [dict(doc) for doc in docs])
        return {"claims": validate_quote_spans(candidate, docs)}
