# Release process: e2a-managed-providers

1. **Branch and pull request.** CI (`ci`): DynamoDB Local and the Firestore and Cosmos DB emulators start; unit, contract and offline wire-replay tests for every provider with the real SDKs; every profile binds and provides its features; the model lifecycle test (a configured model past its retirement date fails); then, per profile, the project test suites and the landscape scenario offline; `terraform test` with mock providers.
2. **Merge to `main`.**
3. **Tag `vX.Y.Z`.** Consumers pin the tag. The v0.2.1 tag carries the Gemma fix for E2A v1.11.0. For the 0.2.2 candidate, verify the Python core and adapter Git sources both point to v1.12.0 and the optional orchestration compatibility job passes before tagging. A tag is never moved.
4. **Rollback.** Consumers repin the previous tag.

Compatibility: depends on a specific E2A tag (stated in the repository); a change of E2A's contracts is a coordinated release.
