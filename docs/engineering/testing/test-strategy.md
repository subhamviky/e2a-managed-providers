# Test strategy: e2a-managed-providers

| Layer | What it proves |
|---|---|
| Unit and contract | each provider's models, embeddings, vector search, rerankers, guardrails and delegated runtimes honour E2A's contracts |
| Offline wire replay | real SDKs against recorded exchanges: no accounts, deterministic |
| Profile checks | every profile binds, and provides the features it claims |
| Model lifecycle | a configured model past its retirement date fails the build |
| Stores on emulators | DynamoDB Local, Firestore, Cosmos DB: the stores' contract, races included |
| Project suites per profile | the projects' own tests run on each profile, offline |
| Landscape scenario per profile | the five-service scenario, offline |
| Concrete-agent contracts | `examples/concrete_agents`: governed capabilities on E2A, MCP, A2A SDK loopback with signed JWT, Cloud Run settings; a mutation guard requires each deliberate defect to fail the tests |
| Concrete-agent evals | 81 synthetic golden and prompt-injection cases; the CI gate fails on any breached threshold ([evals](../../../examples/concrete_agents/evals/README.md)) |
| Terraform with mock providers | the landing zones plan cleanly; names, queues and rights are the ones the profiles use; not applied in a cloud |
| Recorded live evidence (one owner run, 2026-12-21) | a free-tier Gemini API run recorded by the owner and replayed in CI ([ADR 0009](../adr/0009-recorded-live-evidence-and-owner-run-deployment.md)) |
| Live probe | `landscape/probe_model.py` in the assistant repository calls each model with the features the adapter sends (found the Gemma thinking-level rejection) |

Gaps: live provider behaviour is sampled by probes and evaluations, not by CI; retired or changed models are caught only if the catalogue is current.
