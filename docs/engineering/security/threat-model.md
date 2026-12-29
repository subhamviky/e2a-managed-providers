# Threat model: e2a-managed-providers

- **Status:** Draft 2026-11-28, awaiting owner review · STRIDE for a provider layer: the risks are credentials, data sent to providers, and model behaviour.

| # | Threat | Control | Evidence |
|---|---|---|---|
| M1 | **Information disclosure**: provider API keys | credentials come from the environment or a secret store through E2A's credential providers; none is committed; offline tests use replay | `e2a_managed`, tests |
| M2 | **Information disclosure**: personal data sent to a provider | the consumer enables E2A's DLP and redaction; a provider's terms may allow use of the data sent, so only synthetic data may be sent | data handling page |
| M3 | **Tampering**: a model reply that is not what was asked | E2A's evaluation and fallbacks; this layer only transports | E2A |
| M4 | **Denial of service**: quota exhaustion | retries are bounded; consumers degrade to deterministic fallbacks; live runs stop on a 429 | consuming projects |
| M5 | **Supply chain**: provider SDK vulnerabilities and retired models | SDKs pinned; model lifecycle test fails past a retirement date | CI |
| M6 | **Misuse of a profile**: binding a feature the provider lacks | CI step 'every profile binds and provides its features' | CI |
| M7 | **Information disclosure**: a key or personal data saved in a live-model recording (concrete-agent examples) | the recorder refuses non-Gemini hosts, the key anywhere in the file, and deny-pattern matches in request and response bodies; it keeps only the content-type response header | `evals/cassette.py`, `evals/test_live.py` |
| M8 | **Elevation of privilege**: the hosted A2A specialist reachable without identity (concrete-agent examples) | refuses to start without an HTTPS public URL, a public key, issuer and audience; JWT required on every request; body limit; owner-run teardown | `a2a_cloud_run.py`, `test_a2a_cloud_run`, CI job `cloud-run-image` |
| M9 | **Information disclosure**: Terraform's state, which can hold secrets as plain text | the state is in a private, encrypted, versioned storage of the owner, never in the repository or an artifact; the workflows stop without it; who may read it is limited by the owner | `docs/TERRAFORM_STATE.md`, `tests/test_deployment.py` |
| M10 | **Elevation of privilege**: the Tier-2 identity reaches more than its bindings use | AWS: the state tables, the outbox, the queue, its parked messages and each tool secret are named; a test compares the rights with the calls. Reranking is limited to one model by `bedrock:InvokeModel`, the prompts to those in `prompt_arns`. Residual: AWS knows no resource for `bedrock:Rerank`, so that action has `*`; without `prompt_arns` the role reads every prompt of the account in its region. Google Cloud: rights on the tenant's own queues and on the named secrets only; the other roles hold for the project. Azure: rights on the tenant's own queue, and on every secret of the tenant's own vault. Not tried in a real cloud account | `tests/test_deployment.py`, the modules' `terraform test` |
| M11 | **Information disclosure**: personal data or tokens in the logs and traces | every log entry and span is masked before it is written; an entry that cannot be masked is withheld. Residual: names and postal addresses are not recognised, and other instrumentation that a service installs is not masked here | `tests/test_observability.py` |
| M12 | **Tampering**: a release whose attack cases never ran counts as tested | the stage says `NOT_CONFIGURED` and the release is INCOMPLETE, unless the project opts out | `tests/test_failed_answers_and_rag_writes.py` |

The concrete-agent examples have their own risk list: [concrete agent threat model](../../design/CONCRETE_AGENT_THREAT_MODEL.md) (13 risks, each mapped to controls and eval cases).

Residual: dependency and supply-chain risk is managed by pinning tags and running CI, not by signing or an SBOM policy; a consuming project must run the conformance kit to benefit from the safety order; there is no penetration test.
