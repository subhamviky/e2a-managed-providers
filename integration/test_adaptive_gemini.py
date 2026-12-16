"""Real SDK, synthetic messages, offline transport. Run with the optional adaptive extra."""
import pytest

from e2a import Identity
from e2a_managed.offline import offline_llm_service


class Lookup:
    material = False

    def __init__(self):
        self.calls = []

    async def execute(self, payload, config, ctx, **kwargs):
        self.calls.append((ctx.tenant_id, payload["query"]))
        return {"physical_success": True, "body": "verified"}


@pytest.mark.parametrize("reads", [0, 1, 2])
@pytest.mark.parametrize("reuse", [False, True])
def test_adaptive_round_trip(reads, reuse):
    from e2a_orchestration.adaptive.agents import AdaptiveEvidenceAgent
    from e2a_orchestration.adaptive.middleware import Prices
    from e2a_orchestration.tools.governed_tools import Read

    scripted = iter(range(1, reads + 1))

    def respond(messages):
        index = next(scripted, None)
        if index is None:
            return "answer"
        return {"text": "", "tool_calls": [{"id": str(index), "name": "lookup",
                                            "arguments": {"query": str(index)}}]}

    service, replay = offline_llm_service("gemini_api", respond)
    tool = Lookup()
    agent = AdaptiveEvidenceAgent(
        identity=Identity("tenant", "user"),
        config={"llm_service": service, "tools": {"lookup": tool}, "adaptive_tokens": 20000},
        reads={"lookup": Read("lookup", lambda result: result["body"])},
        authorize=lambda who, name, args: who.subject == "user" and name == "lookup",
        redact=str, evaluate=lambda text, facts: text == "answer" and len(facts) == reads,
        prices=Prices(0), reuse_prepared_answer=reuse)
    result = agent.investigate("investigate")
    assert result["evaluation"] == "ACCEPTED"
    assert result["adaptive_usage"]["tokens"] > 0
    assert len(replay.requests) == reads + (1 if reuse else 2)
    assert tool.calls == [("tenant", str(i + 1)) for i in range(reads)]
