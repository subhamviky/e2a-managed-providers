"""Optional official A2A Python SDK server for a synthetic finance specialist.

Run with: pip install 'a2a-sdk[http-server]==0.3.22' uvicorn
(version 1.x of the SDK has other types and server classes; this example does not run on it)
Then: python -m examples.concrete_agents.a2a_sdk_specialist

SDK imports are delayed so baseline examples work without optional packages.
"""
from __future__ import annotations
import json
import os
from examples.concrete_agents.tenants import is_allowed_tenant
from examples.concrete_agents.capability_routing import finance_investigator

def validate_request(text: str) -> dict:
    """Validate a strict, synthetic request before entering domain orchestration."""
    if not isinstance(text, str) or len(text.encode("utf-8")) > 4096:
        raise ValueError("request must be a JSON string of at most 4096 bytes")
    try:
        data = json.loads(text)
    except (TypeError, ValueError) as exc:
        raise ValueError("request must be JSON") from exc
    if not isinstance(data, dict) or set(data) != {"tenant", "carrier"}:
        raise ValueError("expected tenant and carrier")
    if not is_allowed_tenant(data["tenant"]):
        raise ValueError("unknown tenant")
    if data["carrier"] is not None and (
        not isinstance(data["carrier"], str) or len(data["carrier"]) > 80
    ):
        raise ValueError("invalid carrier")
    return data

def configured_loopback_port() -> int:
    """Validate the demo port before publishing the Agent Card or binding a server."""
    raw = os.environ.get("CONCRETE_A2A_PORT", "8766")
    try:
        port = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("CONCRETE_A2A_PORT must be an integer from 1 to 65535") from exc
    if not 1 <= port <= 65535:
        raise ValueError("CONCRETE_A2A_PORT must be an integer from 1 to 65535")
    return port

def create_app(*, require_verified_identity: bool = False, card_url: str | None = None):
    """Construct the standards-based SDK ASGI application, not a custom JSON-RPC handler.

    ``card_url`` is the URL published in the Agent Card; the default is the
    loopback demo address. A deployed host passes its configured public URL.
    """
    from a2a.server.agent_execution import AgentExecutor, RequestContext
    from a2a.server.events import EventQueue
    from a2a.server.request_handlers import DefaultRequestHandler
    from a2a.server.tasks import InMemoryTaskStore
    from a2a.server.apps import A2AStarletteApplication
    from a2a.types import AgentCapabilities, AgentCard, AgentSkill
    from a2a.utils import new_agent_text_message

    class FinanceExecutor(AgentExecutor):
        async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
            try:
                if require_verified_identity:
                    from examples.concrete_agents.a2a_asgi_auth import verified_claims
                    from examples.concrete_agents.verified_gateway_adapter import execute_with_verified_gateway_claims
                    claims = verified_claims.get()
                    if claims is None:
                        raise PermissionError("verified identity required")
                    output = execute_with_verified_gateway_claims(context.get_user_input(), claims)
                else:
                    request = validate_request(context.get_user_input())
                    result = finance_investigator(tenant=request["tenant"], carrier=request["carrier"])
                    output = {"status": result["status"], "tenant": request["tenant"],
                              "result": result, "writes": 0}
            except (ValueError, TypeError, PermissionError) as exc:
                output = {"status": "rejected", "error": str(exc), "writes": 0}
            await event_queue.enqueue_event(new_agent_text_message(json.dumps(output)))

        async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
            raise NotImplementedError("Cancellation not supported by this demonstration")

    port = configured_loopback_port() if card_url is None else None
    card = AgentCard(
        name="Synthetic Finance Investigator",
        description="Read-only multi-step finance discrepancy investigation with synthetic records",
        url=card_url or f"http://127.0.0.1:{port}/",
        version="0.1.0",
        default_input_modes=["text"],
        default_output_modes=["text"],
        capabilities=AgentCapabilities(streaming=False),
        skills=[AgentSkill(
            id="finance_investigation",
            name="Finance discrepancy investigation",
            description="Retrieve synthetic invoice evidence and report discrepancy findings",
            tags=["finance", "reconciliation"],
            examples=['{"tenant":"alpha","carrier":null}'],
        )],
    )
    handler = DefaultRequestHandler(agent_executor=FinanceExecutor(),
                                    task_store=InMemoryTaskStore())
    return A2AStarletteApplication(agent_card=card, http_handler=handler).build()

def main():
    try:
        import uvicorn
    except ImportError as exc:
        raise SystemExit("Install optional a2a-sdk and uvicorn dependencies") from exc
    port = configured_loopback_port()
    uvicorn.run(create_app(), host="127.0.0.1", port=port)

if __name__ == "__main__":
    main()

def create_authenticated_app(*, verification_key: str, issuer: str, audience: str,
                             card_url: str | None = None):
    """Create opt-in authenticated A2A SDK app; do not expose the demo app."""
    from examples.concrete_agents.a2a_asgi_auth import authenticated_asgi_app
    return authenticated_asgi_app(
        create_app(require_verified_identity=True, card_url=card_url),
        verification_key=verification_key, issuer=issuer, audience=audience)
