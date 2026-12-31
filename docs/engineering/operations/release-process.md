# Release process: e2a-managed-providers

1. **Branch and pull request.** CI (`ci`): DynamoDB Local and the Firestore and Cosmos DB emulators start; unit, contract and offline wire-replay tests for every provider with the real SDKs; every profile binds and provides its features; the model lifecycle test (a configured model past its retirement date fails); then, per profile, the project test suites and the landscape scenario offline; `terraform test` with mock providers.
2. **Merge to `main`.**
3. **Tag `vX.Y.Z`.** Consumers pin the tag. Before tagging, check that the core and adapter sources in `pyproject.toml` name the same released E2A tag, that `.github/workflows` names it too, with the orchestration release that pins it, and that the orchestration compatibility job passes. v0.8.1 pins E2A v1.29.0 and orchestration v0.6.2. A tag is never moved.
4. **Rollback.** Consumers repin the previous tag.

Compatibility: depends on a specific E2A tag (stated in the repository); a change of E2A's contracts is a coordinated release.
