"""AWS Bedrock Knowledge Bases managed retrieval with application-owned evidence gates.

Actual AWS calls are opt-in. Offline tests inject a boto3-shaped client.
"""
from __future__ import annotations
import argparse
import json
import os
from typing import Any
from examples.concrete_agents.agents import AgentError

def retrieve(*, question: str, tenant: str, knowledge_base_id: str,
             client: Any, top_k: int = 5) -> dict[str, Any]:
    if not question.strip() or len(question) > 2000:
        raise ValueError("question required, <= 2000 characters")
    if not tenant or not knowledge_base_id or not 1 <= top_k <= 10:
        raise ValueError("trusted tenant, knowledge base ID and bounded top_k required")
    response = client.retrieve(
        knowledgeBaseId=knowledge_base_id,
        retrievalQuery={"text": question},
        retrievalConfiguration={"vectorSearchConfiguration": {
            "numberOfResults": top_k,
            # Filter on tenant AND active before ranking: retired versions
            # must not fill the top_k places and hide the current one
            # (EMP-018). The metadata "active" value must be a boolean.
            # The post-retrieval checks below stay as defence in depth.
            "filter": {"andAll": [
                {"equals": {"key": "tenant_id", "value": tenant}},
                {"equals": {"key": "active", "value": True}},
            ]},
        }},
    )
    rows = response.get("retrievalResults", [])
    if not isinstance(rows, list) or len(rows) > top_k:
        raise AgentError("unexpected managed retrieval result count")
    evidence = []
    for row in rows:
        metadata = row.get("metadata", {})
        if not isinstance(metadata, dict) or metadata.get("tenant_id") != tenant:
            raise AgentError("managed retrieval violated tenant evidence boundary")
        if metadata.get("active") is not True:
            continue
        doc_id = metadata.get("document_id")
        version = metadata.get("version")
        content = row.get("content", {}).get("text")
        if (not isinstance(doc_id, str) or not doc_id
            or not isinstance(version, (int, str))
            or not isinstance(content, str) or not content.strip()):
            raise AgentError("invalid managed retrieval evidence")
        if len(content) > 8000:
            raise AgentError("retrieved chunk exceeds context budget")
        evidence.append({"id": doc_id, "version": version, "text": content,
                         "score": row.get("score")})
    return {"status": "evidence_ready" if evidence else "insufficient_evidence",
            "tenant": tenant, "evidence": evidence,
            "provider": "aws-bedrock-knowledge-bases", "writes": 0}

def live_client():
    if not os.environ.get("AWS_REGION"):
        raise AgentError("AWS_REGION must be explicitly configured")
    try:
        import boto3
    except ImportError as exc:
        raise AgentError("install boto3 for managed retrieval") from exc
    return boto3.client("bedrock-agent-runtime", region_name=os.environ["AWS_REGION"])

class OfflineBedrockClient:
    """Boto3-shaped fake, not a real Bedrock response."""
    def retrieve(self, **kwargs):
        conditions = kwargs["retrievalConfiguration"]["vectorSearchConfiguration"]["filter"]["andAll"]
        assert {"equals": {"key": "tenant_id", "value": "alpha"}} in conditions
        assert {"equals": {"key": "active", "value": True}} in conditions
        return {"retrievalResults": [
            {"content": {"text": "Invoices over threshold require approval."},
             "metadata": {"tenant_id": "alpha", "active": True,
                          "document_id": "KB-POL-01", "version": 3},
             "score": 0.92},
        ]}

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="Invoke AWS Bedrock Knowledge Bases")
    parser.add_argument("--tenant", default="alpha")
    args = parser.parse_args()
    kb = os.environ.get("CONCRETE_AGENT_BEDROCK_KB_ID")
    if args.live and not kb:
        parser.error("Set CONCRETE_AGENT_BEDROCK_KB_ID")
    client = live_client() if args.live else OfflineBedrockClient()
    result = retrieve(question="invoice approval threshold", tenant=args.tenant,
                      knowledge_base_id=kb or "offline-fixture", client=client)
    print(json.dumps(result, indent=2))

if __name__ == "__main__":
    main()
