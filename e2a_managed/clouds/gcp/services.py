"""Google Cloud platform services shared by every model provider on GCP.

    VertexVectorSearchIndex     BaseVectorIndex   Vertex AI Vector Search, hybrid (dense + sparse)
    VertexRankingReranker       ManagedReranker   Vertex AI Ranking API (semantic-ranker)
    ModelArmorStage             IngressStage      Model Armor sanitizeUserPrompt (PI/jailbreak, RAI, SDP)
    VertexAgentEngineRuntime    DelegatedRuntime  an ADK agent on Vertex AI Agent Engine
    IAPGatewayTool              MCPToolService    MCP server on Cloud Run behind IAP / Apigee (ID token)
    GCPObservability, GCPManagedInfraProvisioner, GCPReleasePipeline

The stores, broker and secret store come from e2a-adapters' "gcp" profile, which google_vertex extends.

REST calls carry an ADC bearer token; the httpx transport is injectable for tests.
"""
import asyncio
import hashlib
import json
import re
import threading
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional

import httpx
from e2a import GCPInfraProvisioner, resolve_config
from e2a_adapters.workload import GoogleIdTokenCredentialProvider, jwt_expiry

from ...capabilities import Capability as C
from ...codec import ProviderResponseError
from ...delegated import DelegatedRuntime, delegated_result
from ...guardrails import ManagedGuardrailStage, Verdict
from ...iac import TerraformInfraProvisioner
from ...managed_rag import ManagedReranker, ManagedVectorIndex, content_words
from ...mcp_gateway import ManagedMCPGatewayTool
from ...observability import ManagedObservability
from ...release import ManagedReleasePipeline

TERRAFORM = Path(__file__).parent / "terraform"
SPARSE_DIM = 2 ** 20


def adc_token() -> str:
    import google.auth
    import google.auth.transport.requests
    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    creds.refresh(google.auth.transport.requests.Request())
    return creds.token


class _GoogleRest:
    def __init__(self, config: Optional[Dict[str, Any]] = None, transport: Any = None,
                 token: Optional[str] = None) -> None:
        self.config, self.transport, self._token = dict(config or {}), transport, token

    def _post(self, url: str, body: Dict[str, Any]) -> Dict[str, Any]:
        with httpx.Client(transport=self.transport, timeout=30.0) as http:
            resp = http.post(url, json=body, headers={"Authorization": f"Bearer {self._token or adc_token()}"})
            resp.raise_for_status()
            return resp.json() if resp.content else {}

    @property
    def location(self) -> str:
        return resolve_config("gcp_location", self.config)

    @property
    def project(self) -> str:
        return resolve_config("gcp_project", self.config)


def sparse_vector(text: str) -> Dict[str, List]:
    """Term-frequency sparse embedding (hashed terms) for Vector Search's hybrid query:
    the keyword leg of E2A's hybrid contract, fused with the dense leg by the service."""
    counts: Dict[int, float] = {}
    for w in content_words(text):
        idx = int(hashlib.sha1(w.encode()).hexdigest(), 16) % SPARSE_DIM
        counts[idx] = counts.get(idx, 0.0) + 1.0
    return {"dimensions": list(counts), "values": list(counts.values())}


# ------------------------------------------------------------------------ Vector Search
class VertexVectorSearchIndex(_GoogleRest, ManagedVectorIndex):
    """Streaming-update index (upsertDatapoints/removeDatapoints) + public index endpoint
    (findNeighbors). Tenants are a `namespace` restrict on every datapoint; the passage
    text and metadata live in `embedding_metadata` (returned with the neighbours)."""
    capabilities: FrozenSet[str] = frozenset({C.VECTOR_SEARCH, C.HYBRID_SEARCH})

    def __init__(self, config=None, transport=None, token=None, client=None):
        _GoogleRest.__init__(self, config, transport, token)
        ManagedVectorIndex.__init__(self, config, client)
        self._written: Dict[tuple, set] = {}

    def _build_client(self, config):
        return None

    def _api(self, resource: str, verb: str) -> str:
        return f"https://{self.location}-aiplatform.googleapis.com/v1/{resource}:{verb}"

    def upsert(self, namespace, chunks, vectors):
        points = [{"datapoint_id": f"{namespace}/{c['metadata']['chunk_id']}", "feature_vector": list(v),
                   "sparse_embedding": sparse_vector(c["text"]),
                   "restricts": [{"namespace": "namespace", "allow_list": [namespace]},
                                 {"namespace": "doc_id", "allow_list": [str(c["metadata"].get("doc_id"))]}],
                   "embedding_metadata": {**c["metadata"], "text": c["text"]}}
                  for c, v in zip(chunks, vectors)]
        self._post(self._api(resolve_config("vertex_index", self.config), "upsertDatapoints"), {"datapoints": points})
        for c in chunks:
            self._written.setdefault((namespace, str(c["metadata"].get("doc_id"))), set()).add(
                f"{namespace}/{c['metadata']['chunk_id']}")

    def delete(self, namespace, doc_id):
        """removeDatapoints takes ids only. Ids written by this process are remembered.
        For documents indexed elsewhere, config `vertex_delete_ids` names their chunk
        ids (or full datapoint ids) and exactly those are removed (EMP-008): a
        {doc_id: [ids]} mapping, or a flat list, of which only the paragraph-chunker
        ids of this document ('<doc>#..') apply, because every ingest deletes first
        and an id of another document must stay. Ids of another form need the
        mapping. Without an id for the document, the
        paragraph-chunker ids '<doc>#0..N' are removed (removing an absent id is a
        no-op), N = vertex_max_chunks_per_doc."""
        configured = self.config.get("vertex_delete_ids")
        if configured is None:
            configured = (self.config.get("profile_settings") or {}).get("vertex_delete_ids")
        if configured is None:
            configured = resolve_config("vertex_delete_ids", self.config)
        if isinstance(configured, dict):
            configured = configured.get(doc_id) or configured.get(str(doc_id)) or []
        else:
            configured = [c for c in configured or []
                          if str(c).removeprefix(f"{namespace}/").rpartition("#")[0] == str(doc_id)]
        ids = set(self._written.get((namespace, doc_id), set()))
        ids |= {str(c) if str(c).startswith(f"{namespace}/") else f"{namespace}/{c}" for c in configured or []}
        if not ids:
            limit = int(resolve_config("vertex_max_chunks_per_doc", self.config) or 256)
            ids = {f"{namespace}/{doc_id}#{i}" for i in range(limit)}
        ids = sorted(ids)
        for i in range(0, len(ids), 1000):
            self._post(self._api(resolve_config("vertex_index", self.config), "removeDatapoints"),
                       {"datapoint_ids": ids[i:i + 1000]})
        self._written.pop((namespace, doc_id), None)

    def search(self, namespace, query_text, query_vector, top_k):
        body = {"deployed_index_id": resolve_config("vertex_deployed_index_id", self.config),
                "return_full_datapoint": True,
                "queries": [{"neighbor_count": int(top_k), "rrf": {"alpha": 0.5},
                             "datapoint": {"feature_vector": list(query_vector),
                                           "sparse_embedding": sparse_vector(query_text),
                                           "restricts": [{"namespace": "namespace", "allow_list": [namespace]}]}}]}
        resp = self._post(self._api(resolve_config("vertex_index_endpoint", self.config), "findNeighbors"), body)
        out = []
        for n in (resp.get("nearestNeighbors") or [{}])[0].get("neighbors", []):
            meta = dict((n.get("datapoint") or {}).get("embeddingMetadata") or {})
            out.append({**meta, "chunk_id": meta.get("chunk_id") or n["datapoint"]["datapointId"],
                        "text": meta.pop("text", ""), "score": float(n.get("distance", 0.0)),
                        "sparse": n.get("sparseDistance")})
        return out


# ------------------------------------------------------------------------ Ranking API
class VertexRankingReranker(_GoogleRest, ManagedReranker):
    default_model = "semantic-ranker-default@latest"

    def __init__(self, config=None, transport=None, token=None, client=None):
        _GoogleRest.__init__(self, config, transport, token)
        ManagedReranker.__init__(self, config, client)

    def _build_client(self, config):
        return None

    def rerank(self, query, hits, top_n, config=None):
        if not hits:
            return []
        name = (f"projects/{self.project}/locations/global/rankingConfigs/"
                f"{resolve_config('vertex_ranking_config', self.config)}")
        resp = self._post(f"https://discoveryengine.googleapis.com/v1/{name}:rank",
                          {"model": self.model_id or self.default_model, "query": query, "topN": int(top_n),
                           "records": [{"id": str(i), "content": h["text"]} for i, h in enumerate(hits)]})
        return [dict(hits[int(r["id"])], rerank_score=float(r.get("score", 0.0))) for r in resp.get("records", [])]


# ------------------------------------------------------------------------ Model Armor
class ModelArmorStage(_GoogleRest, ManagedGuardrailStage):
    """sanitizeUserPrompt against a Model Armor template (prompt injection & jailbreak,
    responsible-AI filters, malicious URLs, Sensitive Data Protection). A MATCH_FOUND
    filter result refuses. Only a template with SDP de-identification lets sensitive data
    continue, as masked text; an inspect-only one refuses it. An answer in which filters
    failed or were skipped counts as an outage: closed, or open with `guardrail_fail_open`."""
    name = "model_armor"

    def __init__(self, config=None, client=None, transport=None, token=None, fail_open=None):
        _GoogleRest.__init__(self, config, transport, token)
        ManagedGuardrailStage.__init__(self, config, client, fail_open)

    def _build_client(self, config):
        return None

    def _screen(self, text, ctx):
        template = resolve_config("model_armor_template", self.config)
        location = re.search(r"/locations/([^/]+)/", template).group(1)
        resp = self._post(f"https://modelarmor.{location}.rep.googleapis.com/v1/{template}:sanitizeUserPrompt",
                          {"userPromptData": {"text": text}})
        res = resp.get("sanitizationResult") or {}
        complete = res.get("invocationResult") == "SUCCESS"
        if res.get("filterMatchState") == "MATCH_FOUND":
            filters = res.get("filterResults") or {}
            hits = sorted(name for name, fr in filters.items() if '"MATCH_FOUND"' in json.dumps(fr))
            masked = ((filters.get("sdp") or {}).get("sdpFilterResult") or {}) \
                .get("deidentifyResult", {}).get("data", {}).get("text")
            if complete and hits == ["sdp"] and masked is not None:
                return Verdict(True, sanitized=masked)
            return Verdict(False, hits)
        if not complete or res.get("filterMatchState") != "NO_MATCH_FOUND":
            raise RuntimeError(f"Model Armor did not check the text: invocationResult {res.get('invocationResult')}")
        return Verdict(True)


# ------------------------------------------------------------------------ Agent Engine
class VertexAgentEngineRuntime(_GoogleRest, DelegatedRuntime):
    """An ADK agent deployed on Vertex AI Agent Engine, queried with :query. Its tools are
    MCP tools reached through IAP/Apigee (read targets only), so no host-side loop.
    Contract with the deployed agent's `query` method: input {"messages", "tenant_id"}
    -> output {"text", "usage"}."""
    provider = "vertex_agent_engine"

    def __init__(self, config=None, client=None, tools=None, transport=None, token=None, **kwargs):
        DelegatedRuntime.__init__(self, config, client, tools, **kwargs)
        _GoogleRest.__init__(self, config, transport, token)

    def _build_client(self, config, kwargs):
        return None

    async def _run_session(self, messages, config, tenant_id, session, kwargs):
        engine = self._resolve_param("vertex_agent_engine", {**self._config, **(config or {})}, kwargs)
        location = re.search(r"/locations/([^/]+)/", engine).group(1)
        resp = await asyncio.to_thread(self._post, f"https://{location}-aiplatform.googleapis.com/v1/{engine}:query",
                                       {"class_method": "query",
                                        "input": {"messages": messages, "tenant_id": tenant_id}})
        if resp.get("error"):
            return delegated_result(self.provider, resp)          # raises on the error object (EMP-005)
        if not isinstance(resp.get("output"), dict):
            raise ProviderResponseError(self.provider, "malformed_response", "no output object")
        return delegated_result(self.provider, resp["output"])


class _AmbientIdToken:
    """google-auth's ID token for an audience (a service account file or the metadata server), with its expiry."""

    def token(self, audience: str):
        import google.auth.transport.requests
        import google.oauth2.id_token
        token = google.oauth2.id_token.fetch_id_token(google.auth.transport.requests.Request(), audience)
        return token, jwt_expiry(token)


class IAPGatewayTool(ManagedMCPGatewayTool):
    """An MCP server on Cloud Run behind IAP (or Apigee): a Google-signed ID token for the
    service's audience; kwargs['gateway_token'] overrides per call, and `require_user` demands it.
    The token is kept per audience until `workload_token_refresh_seconds` (300) before it expires."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._id_tokens = GoogleIdTokenCredentialProvider(
            _AmbientIdToken(), {}, resolve_config("workload_token_refresh_seconds", self.config))
        self._fetching = threading.Lock()                    # calls that arrive together fetch one token

    def _auth_headers(self, endpoint, config=None, **kwargs):
        """The given token, else None: E2A calls this hook on the event loop, and a token may have to be
        fetched over the network. _send_request does that in a thread."""
        token = kwargs.get("gateway_token")
        return {"Authorization": f"Bearer {token}"} if token else None

    def _id_token_headers(self, endpoint: str) -> Dict[str, str]:
        with self._fetching:
            return self._id_tokens.headers(endpoint, scope=endpoint.split("/mcp")[0])

    async def _send_request(self, endpoint, body, token=None, timeout=None, config=None, **kwargs):
        self._check_call(config, kwargs)                         # before the service's own token is fetched
        if kwargs.get("auth_headers") is None:
            kwargs["auth_headers"] = (self._auth_headers(endpoint, config, **kwargs)
                                      or await asyncio.to_thread(self._id_token_headers, endpoint))
        return await super()._send_request(endpoint, body, token=token, timeout=timeout, config=config, **kwargs)


# ------------------------------------------------------------------------ substrate
class GCPObservability(ManagedObservability):
    cloud_resource = {"cloud.provider": "gcp", "telemetry.backend": "cloud-trace + cloud-logging (OTLP)"}


class GCPManagedInfraProvisioner(TerraformInfraProvisioner, GCPInfraProvisioner):
    """Inherits E2A's GCP landing-zone reference (network, edge, perimeter, compute, IAM per
    tier, GCP Workflows saga) and adds the managed AI resources and the Terraform output."""
    terraform_dir = TERRAFORM

    def _define_edge_security(self, networks, config=None, **kwargs):
        return {**super()._define_edge_security(networks, config, **kwargs), "mcp_gateway": "iap on cloud run"}

    def _define_iam_governance_framework(self, compute, data_meta, config=None, **kwargs):
        iam = super()._define_iam_governance_framework(compute, data_meta, config, **kwargs)
        iam["tier2_role"] += ",roles/aiplatform.user,roles/modelarmor.user,roles/discoveryengine.viewer"
        return iam

    def _managed_ai_resources(self, config):
        return {"model_id": resolve_config("model_id", config), "vector_index": resolve_config("vector_index_name", config),
                "embedding_dimensions": resolve_config("embedding_dimensions", config), "model_armor_template": True}

    def _tfvars(self, manifest, config):
        ai = manifest["topology_maps"]["managed_ai"]
        return {**super()._tfvars(manifest, config), "project_id": resolve_config("gcp_project", config),
                "region": resolve_config("gcp_location", config), "vector_index_name": ai["vector_index"],
                "embedding_dimensions": ai["embedding_dimensions"] or 768}


class GCPReleasePipeline(ManagedReleasePipeline):
    registry = "artifact-registry"
    rollout = "cloud run traffic split (canary)"
