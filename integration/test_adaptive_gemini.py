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


def test_typed_logical_read_round_trip():
    from pydantic import BaseModel, ConfigDict, Field

    from e2a import CapabilityRegistry, CapabilitySpec, ImplementationBinding
    from e2a_orchestration.adaptive.agents import AdaptiveEvidenceAgent
    from e2a_orchestration.adaptive.middleware import Prices
    from e2a_orchestration.tools.governed_tools import LogicalRead

    class Record(BaseModel):
        model_config = ConfigDict(extra="forbid")
        number: int = Field(gt=0)

    class LookupRequest(BaseModel):
        model_config = ConfigDict(extra="forbid")
        record: Record

    class LookupResponse(BaseModel):
        model_config = ConfigDict(extra="forbid")
        summary: str

    calls = []

    def authorize(who, args):
        return who.tenant_id == "tenant" and who.subject == "user" and args.record.number == 7

    async def lookup(args, ctx):
        calls.append((ctx.tenant_id, args.record.number))
        return {"summary": "verified"}

    binding = ImplementationBinding("fixture.local", 1, (1,), "service", "local", "read", 10,
                                    lookup, authorize, cost_micros=0)
    capability = CapabilitySpec("fixture.lookup", 1, "Find an authorized record", LookupRequest,
                                LookupResponse, "read", authorize, (binding,))
    read = LogicalRead(CapabilityRegistry([capability]), capability.capability_id, 1,
                       frozenset({binding.implementation_id}), lambda body: body["summary"])
    replies = iter([
        {"text": "", "tool_calls": [{"id": "lookup-7", "name": "lookup",
                                    "arguments": {"record": {"number": 7}}}]},
        "verified",
    ])
    service, replay = offline_llm_service("gemini_api", lambda _: next(replies))
    agent = AdaptiveEvidenceAgent(
        identity=Identity("tenant", "user"), config={"llm_service": service, "adaptive_tokens": 20000},
        reads={"lookup": read}, authorize=lambda *_: True, redact=str,
        evaluate=lambda text, facts: text == "verified" and len(facts) == 1,
        prices=Prices(0), reuse_prepared_answer=True,
    )
    result = agent.investigate("Find record seven")
    assert result["evaluation"] == "ACCEPTED"
    assert result["evidence"] == [{"source": "lookup", "capability_id": "fixture.lookup",
                                   "capability_version": 1, "untrusted_data": "verified"}]
    assert calls == [("tenant", 7)]
    assert result["adaptive_usage"]["reserved"]["tool_calls"] == 1
    assert len(replay.requests) == 2
