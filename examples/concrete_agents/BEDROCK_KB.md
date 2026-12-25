# Managed RAG — AWS Bedrock Knowledge Bases retrieval

This example uses the **real boto3 Bedrock Agent Runtime `retrieve` API shape** with a knowledge base ID, semantic/vector search configuration, bounded top-K and a tenant-plus-active metadata filter (`andAll`: `tenant_id` and `active`, applied before ranking so retired versions cannot fill the top-K places; the `active` metadata value must be a boolean). A deterministic offline client exercises the same request and response seam. It does not provision or populate a Knowledge Base.

## Run
Offline: `python -m examples.concrete_agents.bedrock_kb_rag`

Tests: `python -m unittest discover -s examples/concrete_agents -p 'test_*.py'`

Optional real managed retrieval:
```bash
pip install boto3
export AWS_REGION='YOUR_REGION'
export CONCRETE_AGENT_BEDROCK_KB_ID='YOUR_KNOWLEDGE_BASE_ID'
python -m examples.concrete_agents.bedrock_kb_rag --live
```

The configured Knowledge Base must already exist, be indexed with synthetic policies, and contain metadata `tenant_id`, `active`, `document_id`, and `version`. The IAM principal needs appropriate Bedrock retrieval permissions. Use only an approved, isolated demo account and synthetic data.

## Reuse → extend → build
- **Reuse** Bedrock Knowledge Bases for managed ingestion/indexing/vector retrieval and the existing E2A managed-provider binding for governed application execution.
- **Extend** with tenant-scoped retrieval filters, evidence version and active-state checks, citation contracts, deterministic approvals and evaluation.
- **Build** only the finance-specific policy dataset and negative-path tests.

## Important boundaries
The example demonstrates managed retrieval API integration **in code**, not a live deployed or populated Knowledge Base. Tenant metadata filters are defense-in-depth, not a substitute for IAM/resource isolation. The code also validates returned tenant metadata and drops inactive evidence as defence in depth. It does not prove ingestion, chunking, embedding model selection, index health, reranking, prompt grounding, answer citations, or live service latency/cost. Pair this with the [grounded policy answer](GROUNDED_RAG.md) for a separate reasoning stage; provider-side retrieval and model calls must be measured independently. No live AWS call was made while authoring this PR.
