# 0008. Keep governed finance examples beside the fixtures

Status — Proposed

The offline fixtures make individual business rules easy to exercise. They cannot demonstrate that application code uses E2A authorization, request context or call budgets.

Keep the fixtures and compose them in `examples/concrete_agents/governed/`. Import E2A directly for capability dispatch, decision hooks, retrieval and model selection. Use the repository's bearer gateway with a mock transport. Share pure output checks so both paths enforce the same invoice and citation rules.

These contracts exercise synthetic reads and proposals only. Defer managed retrieval, quote-span grounding, provider evaluation and production authentication. Examples remain unpackaged while we decide whether to ship them or keep them as repository examples.

The retrieval capability is tenant-scoped retrieval with citations; it does not generate answers. Retrieved documents are untrusted data: they are never executed or echoed, and they are not screened. Screening or quarantine of untrusted documents, and answer generation with quote-span checks, are deferred.
