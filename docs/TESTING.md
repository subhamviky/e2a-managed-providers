# Testing without accounts

| Level | What runs | What it proves |
|---|---|---|
| 1. Contract | profiles load, every seam binds lazily, capability check, E2A conformance | configuration alone selects a provider; the package follows E2A's rules |
| 2. Wire replay | each **real provider SDK** against `ReplayTransport` (`e2a_managed/offline.py`) | request mapping, auth signing, response/stream/tool-call parsing, per-call overrides |
| 3. Service models | AWS calls through botocore `Stubber` (validates against AWS's own API definitions); DynamoDB on moto | AWS request shapes are valid, not just plausible |
| 4. REST shapes | Azure AI Search / Content Safety, Vertex Vector Search / Ranking / Model Armor / Agent Engine, OGX via httpx mocks | documented request bodies and response parsing |
| 4a. MCP server | the gateway tools against the SDK's own server in a local process, every protocol revision (`tests/test_mcp_sessions.py`); the orchestration job checks them without the extra `mcp` (`integration/test_gateway_without_mcp.py`) | sessions, revisions, and one `tools/call` per posting; not a gateway in a cloud account |
| 5. Store contract | the same claim/checkpoint tests on DynamoDB (moto; DynamoDB Local in CI) and on the Firestore and Cosmos DB emulators (in CI) | E2A's exactly-once semantics on each cloud |
| 5b. Vector index contract | E2A's `check_vector_index` on S3 Vectors, Azure AI Search and Vertex, against stand-ins that evaluate the filter that is sent (`tests/test_retrieval.py`) | a filter is part of the search and stays inside the tenant; another embedding model is refused |
| 6. Project suites | the three projects' own pytest suites with `-p e2a_managed.pytest_plugin` | no project code changes; agents behave identically behind every provider |
| 7. IaC | `terraform fmt`, `validate`, `test` with `mock_provider` | the landing zone and managed-AI resources plan cleanly; that the queue and the rights of the Tier-2 identity are there on each cloud, and on AWS the alarm |
| 8. Java | each `LlmService` through anthropic-java / openai-java / google-genai against a local HTTP replay server | the Java gateway maps E2A messages and settings correctly |
| 9. Live (opt-in) | `examples/live_smoke.py`, `E2A_SWAP_LIVE=true` | real service behaviour: needs credentials |
| 10. After an installation on AWS (opt-in) | `examples/aws_bindings_check.py`, input `check_bindings` of `deploy-aws` | each store, the queue and the tool secrets work once, and IAM allows the same calls to the Tier-2 role. Run it before a consumer reads the queue. Offline it runs against moto (`tests/test_deployment.py`), which compares its calls with the policy in `main.tf`; it has not run in a real AWS account |

The extras limit each SDK to the major versions that CI tests. The workflow `newest-sdks.yml` installs the
newest versions without these limits every Monday and runs levels 1 to 5. A failure there blocks nothing: it
says that an adapter needs work before a limit is raised.

## How the project suites are swapped

```bash
E2A_PROVIDER_PROFILE=google_vertex \
E2A_SWAP_FACTORIES=o2c_agent_service.services.llm:build_o2c_llm \
pytest -p e2a_managed.pytest_plugin            # in order-to-cash-agentic-ai/o2c-agent-service
```

The plugin wraps the project's factory before its conftest imports it. The factory still
builds the project's `SimulatedLLMService`, and returns the provider's adapter around
it. The rules answer behind the provider's wire format, and anything the tests read from
the simulator (`_rules`, `usage_summary()`) is forwarded to it.
