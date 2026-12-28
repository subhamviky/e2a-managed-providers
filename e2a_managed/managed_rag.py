"""RAG on managed services through E2A's v1.2 ports.

E2A splits retrieval into two shared ports (one embedding model, one index, so the
write and read sides cannot drift) plus two read-side hooks (_rerank,
_evaluate_answer). Managed services map onto them as:

    BaseEmbeddingModel  <- Titan / text-embedding-3 / gemini-embedding / OGX embeddings
    BaseVectorIndex     <- S3 Vectors / Azure AI Search / Vertex Vector Search / OGX vector stores
    BaseReranker        <- ManagedReranker: Bedrock Rerank (Cohere / Amazon), Azure semantic
                           ranker, Vertex AI Ranking API (E2A's port since v1.6.1)
    _evaluate_answer    <- lexical_groundedness() by default; providers may plug a managed check

Since E2A v1.5.1 retrieve() hands the query to _rerank(), and since v1.6.1 the reranker is
E2A's port (BaseRAGPipeline.reranker), so a cross-encoder scores (query, passage) pairs with
no tagging of hits. Embedding models declare `dimensions` (embedding_dimensions), which E2A
checks against an index that declares its own.

E2A v1.25.0 adds three optional abilities of an index. What each class here does with them, and why no
class declares supports_change_numbers, is in docs/ARCHITECTURE.md, "Retrieval".
"""
import abc
import logging
import math
import re
from collections.abc import Mapping
from decimal import Decimal
from typing import Any, Dict, FrozenSet, List, Optional

from e2a import BaseEmbeddingModel, BaseIndexingPipeline, BaseRAGPipeline, BaseReranker, BaseVectorIndex, \
    RAGPipeline, resolve_config

try:
    from e2a import SearchFilter
    from e2a.rag import HIT_FIELDS
except ImportError:                      # E2A before v1.25.0, which a project may pin: it passes no filter
    SearchFilter, HIT_FIELDS = Any, ("source", "page", "version")

from . import config_keys  # noqa: F401
from .capabilities import Capability


class VectorIndexWriteError(RuntimeError):
    """The search service refused some documents of a write (EMP-006): the HTTP
    call succeeded but individual documents failed, so the write must not be
    reported as indexed. `failed_keys` names the refused chunk/document keys."""

    def __init__(self, service: str, failed_keys: List[str], detail: str = "") -> None:
        self.service, self.failed_keys = service, list(failed_keys)
        super().__init__(f"{service} refused {len(self.failed_keys)} document(s): "
                         f"{', '.join(self.failed_keys)}" + (f" ({detail})" if detail else ""))


_WORD = re.compile(r"[a-z0-9]+")
_STOP = set("a an and are as at be by can do does for from has have how i if in is it its of on or our the "
            "their this to we what when which who why will with within".split())


def content_words(text: str) -> set:
    return {w for w in _WORD.findall((text or "").lower()) if w not in _STOP}


def cosine(a: List[float], b: List[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def field_texts(value: Any) -> List[str]:
    """How a metadata value may stand in an index that stores text: 4 as '4' or '4.0'."""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if type(value) is int and abs(value) < 2 ** 53:
        return [str(value), str(float(value))]
    return [str(value)]


def filter_texts(filter: SearchFilter) -> Dict[str, List[str]]:
    """The conditions of a filter for an index that stores metadata as text (E2A-065): each field once, with
    all texts that satisfy it. No text for a field: its conditions exclude each other, nothing can be found.
    The namespace is not a field to filter by: it separates the tenants, and the index sets it itself."""
    out: Dict[str, List[str]] = {}
    for field, values in filter.conditions:
        if field == "namespace":
            raise ValueError("filter: 'namespace' separates the tenants and cannot be filtered by")
        texts = [t for v in values for t in field_texts(v)]
        out[field] = [t for t in out[field] if t in texts] if field in out else list(dict.fromkeys(texts))
    return out


def page_number(value: Any) -> Any:
    """JSON services return a page as 4.0."""
    return int(value) if isinstance(value, float) and value.is_integer() else value


# Longest input in tokens, found by a part of the model id. The figures are those the providers are known to
# publish; they were not looked up again for this release and not tried against a service. chunk_max_chars overrides.
EMBEDDING_INPUT_TOKENS = {"amazon.titan-embed-text": 8192, "text-embedding-3": 8191, "text-embedding-ada-002": 8191,
                          "gemini-embedding-001": 2048}


class ManagedEmbeddingModel(BaseEmbeddingModel):
    """An embedding model behind a managed API. `model_id` is resolved from config so the
    E2A check 'documents and queries use the same model' compares real model ids.
    `max_input_tokens` (None = not known) limits the size of a chunk, see ParagraphIndexingPipeline."""
    capabilities: FrozenSet[str] = frozenset({Capability.EMBEDDINGS})
    max_input_tokens: Optional[int] = None

    def __init__(self, config: Optional[Dict[str, Any]] = None, client: Any = None) -> None:
        self.config = dict(config or {})
        self.model_id = str(resolve_config("embedding_model_id", self.config) or self.default_model_id)
        dims = resolve_config("embedding_dimensions", self.config)
        if dims:
            self.dimensions = int(dims)
        self.max_input_tokens = next((n for name, n in EMBEDDING_INPUT_TOKENS.items() if name in self.model_id),
                                     self.max_input_tokens)
        self._client = client

    default_model_id = "unspecified"

    @property
    def client(self) -> Any:
        if self._client is None:
            self._client = self._build_client(self.config)
        return self._client

    @abc.abstractmethod
    def _build_client(self, config: Dict[str, Any]) -> Any:
        """Provider SDK client."""


class ManagedVectorIndex(BaseVectorIndex):
    """An index behind a managed service. An index with a description_scope implements read_description()
    and _store_description()."""
    capabilities: FrozenSet[str] = frozenset({Capability.VECTOR_SEARCH})

    def __init__(self, config: Optional[Dict[str, Any]] = None, client: Any = None) -> None:
        self.config = dict(config or {})
        self.index_name = str(resolve_config("vector_index_name", self.config))
        self._client = client

    @property
    def client(self) -> Any:
        if self._client is None:
            self._client = self._build_client(self.config)
        return self._client

    @abc.abstractmethod
    def _build_client(self, config: Dict[str, Any]) -> Any:
        """Provider SDK client."""

    def delete_before_write(self, namespace: str, doc_id: str) -> None:
        """Remove the old chunks of a document that is about to be written, which may be new."""
        self.delete(namespace, doc_id)

    def write_description(self, description: Dict[str, Any], namespace: Optional[str] = None) -> None:
        """Keep which embedding model fills the index (EMP-039). An existing entry stays. A service that refuses
        the entry does not stop the documents: that is logged, and later changes of the model stay unnoticed."""
        if self.read_description(namespace) is None:
            try:
                self._store_description(description, namespace)
            except Exception as e:
                logging.warning("%s: the embedding model could not be stored with the index (%s), so a later change of "
                                "the model will not be noticed", type(self).__name__, e)

    def _store_description(self, description: Dict[str, Any], namespace: Optional[str]) -> None:
        raise NotImplementedError


def stored_description(entry: Optional[Mapping[str, Any]]) -> Optional[Dict[str, Any]]:
    """E2A's description from the entry of a service, where the values are text."""
    if not entry or not entry.get("embedding_model"):
        return None
    dimensions = entry.get("dimensions")
    return {"embedding_model": str(entry["embedding_model"]), "dimensions": int(dimensions) if dimensions else None}


def description_entry(description: Mapping[str, Any]) -> Dict[str, str]:
    return {k: str(description[k]) for k in ("embedding_model", "dimensions") if description.get(k) is not None}


class ManagedReranker(BaseReranker):
    capabilities: FrozenSet[str] = frozenset({Capability.RERANK})

    def __init__(self, config: Optional[Dict[str, Any]] = None, client: Any = None) -> None:
        self.config = dict(config or {})
        self.model_id = resolve_config("rerank_model_id", self.config)
        self._client = client

    @property
    def client(self) -> Any:
        if self._client is None:
            self._client = self._build_client(self.config)
        return self._client

    @abc.abstractmethod
    def _build_client(self, config: Dict[str, Any]) -> Any:
        """Provider SDK client."""

    @abc.abstractmethod
    def rerank(self, query: str, hits: List[dict], top_n: int, config: Dict[str, Any] = None) -> List[dict]:
        """E2A's BaseReranker: the top_n hits, best first, each with a `rerank_score`."""


class ManagedRAGPipeline(BaseRAGPipeline):
    """Read side over the managed ports. A project subclasses it only to change the
    groundedness rule or the citation format."""
    namespace_prefix = "rag"

    def __init__(self, config: Optional[Dict[str, Any]] = None, embedding_model: BaseEmbeddingModel = None,
                 vector_index: BaseVectorIndex = None, reranker: Optional[BaseReranker] = None,
                 namespace_prefix: Optional[str] = None) -> None:
        self.config = dict(config or {})
        self.embedding_model, self.vector_index, self.reranker = embedding_model, vector_index, reranker
        if namespace_prefix:
            self.namespace_prefix = namespace_prefix

    def _rerank(self, results, config=None, **kwargs):
        """E2A's default (the bound reranker port, with the query) cut to 3 when rerank_top_n
        is not set; without a reranker, the index's own scores order the hits."""
        top_n = kwargs.pop("rerank_top_n", None) or resolve_config("rerank_top_n", config, kwargs) or 3
        if self.reranker is None:
            results = sorted(results or [], key=lambda r: -float(r.get("score", 0.0)))
        return super()._rerank(results, config, rerank_top_n=int(top_n), **kwargs)

    def _evaluate_answer(self, answer, config=None, **kwargs) -> float:
        """Provider-neutral lexical groundedness; an adapter may replace it with a managed
        grounding check (Bedrock contextual grounding, Azure groundedness detection)."""
        return lexical_groundedness(answer, kwargs.get("retrieved", []))


def word_overlap(answer: str, retrieved: List[dict]) -> float:
    """Share of answer sentences whose content words are >= 60% present in the passages. It does not
    see a negation or a changed figure: "within 41 days" passes for "within 14 days" (EMP-038).
    Until v0.5.0 this was lexical_groundedness()."""
    evidence = set().union(*(content_words(r.get("text", "")) for r in retrieved)) if retrieved else set()
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", (answer or "").strip()) if s]
    if not sentences or not evidence:
        return 0.0
    grounded = sum(1 for s in sentences if (w := content_words(s)) and len(w & evidence) / len(w) >= 0.6)
    return grounded / len(sentences)


_NEGATION = re.compile(r"\b(?:not|no|never|none|neither|nor|cannot|without)\b|n't\b", re.I)
_NOT_A_NEGATION = re.compile(r"\b(?:no|not) (?:later|earlier|more|less|fewer|longer) than\b|\bnot only\b", re.I)
_FIGURE = re.compile(r"\d+(?:[.,]\d+)*")
_THOUSANDS = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")
_LIST_ITEM = re.compile(r"\n\s*\n|\n(?=\s*(?:[-*\u2022#|]|\d+[.)]\s))")
_LIST_MARK = re.compile(r"\s*(?:[-*\u2022#]+|\d+[.)])\s+")


def _figures(text: str) -> set:
    """1,060.00 and 1060 are the same figure; another notation (1.060,00) equals only itself."""
    return {Decimal(f.replace(",", "")) if _THOUSANDS.fullmatch(f) else f for f in _FIGURE.findall(text)}


def _statements(text: str) -> List[tuple]:
    """(words, figures, negated) of each sentence. A single line break does not end one: text may be wrapped."""
    out = []
    for item in _LIST_ITEM.split((text or "").strip()):
        for sentence in re.split(r"(?<=[.!?])\s+", _LIST_MARK.sub("", item, count=1).strip() if item else ""):
            if sentence:
                plain = _NOT_A_NEGATION.sub(" ", sentence.replace("\u2019", "'"))
                words = {w for w in content_words(_NEGATION.sub(" ", plain)) if not w.isdigit()}
                out.append((words, _figures(sentence), bool(_NEGATION.search(plain))))
    return out


def lexical_groundedness(answer: str, retrieved: List[dict]) -> float:
    """Share of answer sentences that the passages support, by words alone (EMP-038). A sentence counts when

      * at least 60% of its content words and figures are in the passages (word_overlap()),
      * each of its figures is in a passage sentence that shares two more words with it, and
      * the passage sentence closest to it is negated exactly when it is negated.

    It is no proof of the meaning. It does not see: a figure as a word ("fourteen"), two figures of similar
    sentences exchanged, another unit, opposites ("before" / "after"), a negation without a negating word
    ("refused", "non-refundable") or in another language than English, and a left-out condition. A right
    sentence that joins an affirmed and a negated statement can be refused. For more, bind the provider's
    grounding check, or let the model quote its sources."""
    evidence = [s for r in retrieved or [] for s in _statements(r.get("text", ""))]
    known = set().union(*(words | figures for words, figures, _ in evidence))

    def supported(words: set, figures: set, negated: bool) -> bool:
        said = words | figures
        if not said or len(said & known) / len(said) < 0.6:
            return False
        if any(not any(f in there and len(words & near) >= min(2, len(words)) for near, there, _ in evidence)
               for f in figures):
            return False

        def closeness(statement):
            there = statement[0] | statement[1]
            return len(said & there), -len(there)
        best = max(map(closeness, evidence))
        return any(e[2] == negated for e in evidence if closeness(e) == best)
    sentences = _statements(answer)
    return sum(supported(*s) for s in sentences) / len(sentences) if sentences and evidence else 0.0


CHARS_PER_TOKEN = 3                      # a cautious average for European languages; Chinese or Japanese need about 1
_SENTENCE_END = re.compile(r"[.!?]\s")
_SPACE = re.compile(r"\s")
_HEADING = re.compile(r"#{1,6}[ \t]+[^\n]+")


def split_text(text: str, limit: int, overlap: int = 0) -> List[str]:
    """Pieces of at most `limit` characters, all text kept (EMP-042). Cut after a sentence, else at a space, else
    anywhere. Each piece repeats up to `overlap` characters (at most a quarter of the limit) of the one before."""
    if limit < 1 or overlap < 0:
        raise ValueError(f"split_text: limit {limit} must be positive and overlap {overlap} not negative")
    pieces, start, overlap = [], 0, min(overlap, limit // 4)
    while len(text) - start > limit:
        low, end = start + limit // 2, start + limit
        ends = [m.end() for m in _SENTENCE_END.finditer(text, low, end)] or \
               [m.end() for m in _SPACE.finditer(text, low, end)]
        end = ends[-1] if ends else end
        pieces.append(text[start:end])
        space = _SPACE.search(text, end - overlap, end - 1) if overlap else None
        start = space.end() if space else end - overlap
    return [p for p in (*pieces, text[start:]) if p.strip()]


def _join_headings(paragraphs: List[str]) -> List[str]:
    out, waiting = [], []
    for paragraph in paragraphs:
        waiting.append(paragraph)
        if not _HEADING.fullmatch(paragraph):
            out.append("\n\n".join(waiting))
            waiting = []
    return out + (["\n\n".join(waiting)] if waiting else [])


class ParagraphIndexingPipeline(BaseIndexingPipeline):
    """Write side: one chunk per paragraph, chunk id = '<doc>#<n>'. Re-ingesting
    a document replaces it: its old chunks are deleted before the new ones are
    written, so a shorter new version leaves nothing stale behind (EMP-007).
    If the write then fails, the document is in failed_keys and a retry
    re-ingests it whole.

    A paragraph over `chunk_max_chars` is split, with `chunk_overlap_chars` repeated (EMP-042). The
    default limit is 3 characters for each token that the embedding model accepts; a model that does not
    declare max_input_tokens has none. `chunk_join_headings` puts a Markdown heading before the text that
    follows it; it is off, because it changes the chunks of existing indexes.

    `source`, `page` and `version` of a document, and the fields of its `metadata`, are stored with
    every chunk (EMP-037): hits return them, and a filter can use them. `page` belongs to the whole
    document, so ingest each page as a document of its own. A source address can be confidential: show it
    only to a caller who may open the document."""
    namespace_prefix = "rag"

    def __init__(self, embedding_model: BaseEmbeddingModel, vector_index: BaseVectorIndex,
                 namespace_prefix: Optional[str] = None, config: Optional[Dict[str, Any]] = None) -> None:
        self.embedding_model, self.vector_index = embedding_model, vector_index
        self.config = dict(config or {})
        if namespace_prefix:
            self.namespace_prefix = namespace_prefix

    def _write_index(self, chunks, vectors, config=None, tenant_id=None, **kwargs):
        namespace = f"{self.namespace_prefix}_{tenant_id}"
        remove = getattr(self.vector_index, "delete_before_write", self.vector_index.delete)
        for doc_id in dict.fromkeys((c.get("metadata") or {}).get("doc_id") for c in chunks):
            if doc_id is not None:
                remove(namespace, doc_id)
        super()._write_index(chunks, vectors, config, tenant_id=tenant_id, **kwargs)

    def _apply_change(self, doc_id, change_number, chunks, vectors, config=None, tenant_id=None, **kwargs) -> bool:
        """E2A-064: an index that keeps change numbers replaces the whole document itself."""
        return super()._apply_change(doc_id, change_number, chunks, vectors, config, tenant_id=tenant_id, **kwargs)

    def _chunk_limit(self, config, kwargs) -> int:
        limit = resolve_config("chunk_max_chars", config, kwargs)
        if limit is None:
            limit = (getattr(self.embedding_model, "max_input_tokens", None) or 0) * CHARS_PER_TOKEN
        return int(limit)

    def _chunk_documents(self, document, config=None, **kwargs):
        config = {**self.config, **(config or {})}
        paragraphs = [p.strip() for p in document["text"].split("\n\n") if p.strip()]
        if not paragraphs:
            raise ValueError(f"{document['id']}: empty document")
        if resolve_config("chunk_join_headings", config, kwargs):
            paragraphs = _join_headings(paragraphs)
        limit = self._chunk_limit(config, kwargs)
        if limit:                                             # 0: no limit
            overlap = int(resolve_config("chunk_overlap_chars", config, kwargs))
            paragraphs = [piece for p in paragraphs for piece in split_text(p, limit, overlap)]
        given = document.get("metadata")
        fields = {**(given if isinstance(given, Mapping) else {}), **{f: document.get(f) for f in HIT_FIELDS
                                                                      if document.get(f) is not None}}
        fields = {k: v for k, v in fields.items() if v is not None}
        return [{"text": p, "metadata": {**fields, "chunk_id": f"{document['id']}#{i}", "doc_id": document["id"]}}
                for i, p in enumerate(paragraphs)]

    def _handle_error(self, error, document, config=None, **kwargs):
        pass                                    # the base already lists the document in failed_keys


class _NoIngestionHere(ParagraphIndexingPipeline):
    """The write side beside a service that reads its documents from its own data source: every document
    that is given to ingest() is in failed_keys, and the log says why."""

    def __init__(self) -> None:
        super().__init__(None, None)

    def _handle_error(self, error, document, config=None, **kwargs):
        logging.warning("managed_rag: a document was not ingested: the bound rag_pipeline embeds its documents itself, "
                        "so add them to its data source and synchronise it")


def managed_rag(bindings, namespace_prefix: str = "rag") -> RAGPipeline:
    """Compose E2A's RAGPipeline facade from a profile's bound ports. A bound rag_pipeline that declares
    `embeds_itself`, such as the Bedrock knowledge base, needs no embedding model and no index (EMP-062);
    its documents come from its data source, not through ingest()."""
    if getattr(bindings.rag_pipeline, "embeds_itself", False):
        return RAGPipeline(_NoIngestionHere(), bindings.rag_pipeline)
    model, index = bindings.embedding_model, bindings.vector_index
    read = bindings.rag_pipeline or ManagedRAGPipeline(bindings.config(), model, index, bindings.reranker,
                                                       namespace_prefix)
    return RAGPipeline(ParagraphIndexingPipeline(model, index, namespace_prefix, bindings.config()), read)
