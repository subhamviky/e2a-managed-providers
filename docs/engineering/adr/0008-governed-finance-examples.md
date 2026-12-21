# 0008. Keep governed finance examples beside the fixtures

Status — Accepted (2026-12-20, by the repository owner, after PRs #87 and #88 merged)

The offline fixtures make individual business rules easy to exercise. They cannot demonstrate that application code uses E2A authorization, request context or call budgets.

Keep the fixtures and compose them in `examples/concrete_agents/governed/`. Import E2A directly for capability dispatch, decision hooks, retrieval and model selection. Use the repository's bearer gateway with a mock transport. Share pure output checks so both paths enforce the same invoice and citation rules.

These contracts exercise synthetic reads and proposals only. Defer managed retrieval, provider evaluation and production authentication. The examples stay unpackaged repository examples. These examples are hands-on exercises that close practical gaps in using E2A (authorization, request context, budgets, retrieval scoping, gateway failures). They are not production code and are not shipped in the package.

The retrieval capability is tenant-scoped retrieval with citations; it does not generate answers. Retrieved documents are untrusted data: they are never executed or echoed, and they are not screened. A separate capability, `finance.policy.answer`, returns claims that each quote an exact span of a cited, retrieved document (`validate_quote_spans`: exact substring, minimum length, statement words drawn from the quote). Its default composer is extractive, not a model, and the check is lexical, not entailment. Screening or quarantine of untrusted documents, and model-generated claims, are deferred.

Nested budget reservations: `CapabilityReadTool` holds one `"tool"` leaf slot for the whole handler call, and E2A v1.18.0's default `adaptive_concurrency` is 1. A handler that reserves its own leaf calls from the same budget is therefore refused. As a workaround, `registry.invoke` passes `budget=None` to the capability tool for `finance.invoices.read` (each page attempt reserves a `"tool"` call) and `finance.review` (inference reserves a `"model"` call). Consequence: these two capabilities are not budget-checked at the capability level, only at the leaf. The other three capabilities take one `"tool"` reservation at the capability level. Filed as [e2a-framework#70](https://github.com/subhamviky/e2a-framework/issues/70); the draft is kept in [docs/engineering/notes/e2a-nested-turn-budget-reservation.md](../notes/e2a-nested-turn-budget-reservation.md). Remove the workaround once E2A offers a fix.
