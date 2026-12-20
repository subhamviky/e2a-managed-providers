# Retrieval-grounded policy agent

**Business case:** A finance investigator must answer a policy question using authorized, current policy evidence. It must not invent a policy, cite another tenant's policy or use retired documents.

## Execution
`python -m examples.concrete_agents.grounded_rag` runs an offline model-response fixture.
`python -m unittest discover -s examples/concrete_agents -p 'test_*.py'` runs negative tests.

For an **optional** real model call, use `answer(question, tenant="alpha")` after configuring the existing `CONCRETE_AGENT_CHAT_COMPLETIONS_URL`, `CONCRETE_AGENT_MODEL` and `CONCRETE_AGENT_API_KEY`. The default CLI deliberately uses a fixture and does not spend tokens.

## F/NFR and design
- Retrieval first filters by trusted tenant and active version, then ranks synthetic text lexically and limits top-K.
- The prompt marks retrieved evidence as untrusted, and requires a structured JSON answer with evidence IDs.
- The application validates the JSON schema, citation membership and duplicate IDs; unknown citations fail closed.
- A no-hit returns insufficient evidence without invoking a model.
- A validated citation is **not** proof that the claim is semantically supported; semantic groundedness requires golden evaluations or human review. Hence the status `grounded_candidate`.

## Reuse → extend → build
Reuse E2A model provider interfaces, managed-provider SDK bindings and existing enterprise approval/governance. Extend with application-owned tenant filtering, evidence contract, citation verification and evaluation. Build only the finance-specific synthetic corpus and test fixtures.

**Evidence:** This is lexical retrieval plus an optional OpenAI-compatible model call, **not** a managed RAG index, Bedrock Knowledge Base, Vertex AI Search, embedding generation or a deployed provider agent. Actual managed RAG needs a separately verified provider integration with indexing, access control, chunking, versioning, reranking and provider cost/latency observations.
