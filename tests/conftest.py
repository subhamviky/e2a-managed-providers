import os
import warnings

import pytest

PROFILES = ["anthropic_bedrock", "anthropic_claude_platform_aws", "openai_azure", "google_vertex", "gemini_api", "ogx_aws",
            "grok_api", "grok_azure", "grok_bedrock", "grok_vertex"]


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch):
    """No test may depend on a developer's real cloud credentials or settings."""
    for key in list(os.environ):
        if key.startswith(("AWS_", "AZURE_", "GOOGLE_", "ANTHROPIC_", "OPENAI_", "LLAMA_", "E2A_", "LLM_", "MCP_", "XAI_", "GROK_")):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")


@pytest.fixture
def drop_cosmos_container():
    """Best-effort clean-up of a Cosmos DB test container (the rule of e2a-adapters). The test has already
    passed or failed on its own; the emulator (vnext-preview) at times refuses the deletion with an internal
    PostgresError (E58P01), and that must not turn a passing test into an error."""
    def drop(database, name):
        try:
            database.delete_container(name)
        except Exception as error:                  # noqa: BLE001 - emulator-side fault
            warnings.warn(f"could not delete test container {name}: {error}", stacklevel=2)
    return drop


SYSTEM = {"role": "system", "content": "You are the o2c router agent."}
USER = {"role": "user", "content": "What is our refund policy?"}
