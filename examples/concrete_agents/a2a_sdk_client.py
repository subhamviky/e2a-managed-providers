"""Official A2A SDK client for local finance specialist interoperability.

Uses the SDK for card resolution and message/send. Optional SDK dependency.
"""
from __future__ import annotations
import argparse
import asyncio
import json
import uuid
from examples.concrete_agents.tenants import is_allowed_tenant
from examples.concrete_agents.endpoint_validation import validate_endpoint

async def investigate(base_url: str, *, tenant: str = "alpha", carrier: str | None = None,
                      bearer_token: str | None = None) -> dict:
    if not validate_endpoint(base_url, allow_https=False):
        raise ValueError("This unauthenticated demo client only supports a plain loopback HTTP origin")
    if not is_allowed_tenant(tenant):
        raise ValueError("unknown synthetic tenant")
    import httpx
    from a2a.client import A2AClient, A2ACardResolver
    from a2a.types import Message, MessageSendParams, Part, Role, SendMessageRequest, TextPart

    if bearer_token is not None and (not isinstance(bearer_token, str) or not bearer_token
                                     or any(ch.isspace() for ch in bearer_token)):
        raise ValueError("invalid bearer token")
    headers = {"Authorization": f"Bearer {bearer_token}"} if bearer_token else {}
    async with httpx.AsyncClient(timeout=15.0, headers=headers) as http:
        resolver = A2ACardResolver(httpx_client=http, base_url=base_url.rstrip("/"))
        card = await resolver.get_agent_card()
        if not any(skill.id == "finance_investigation" for skill in card.skills):
            raise ValueError("remote Agent Card lacks finance investigation skill")
        client = A2AClient(httpx_client=http, agent_card=card)
        message = Message(
            role=Role.user,
            message_id=str(uuid.uuid4()),
            parts=[Part(root=TextPart(text=json.dumps({"tenant": tenant, "carrier": carrier})))],
        )
        result = await client.send_message(
            SendMessageRequest(id=str(uuid.uuid4()), params=MessageSendParams(message=message))
        )
        # The SDK wraps protocol responses in a root model; expose a
        # JSON-serializable envelope without claiming a particular task status.
        return {"agent_card_name": card.name,
                "response": result.model_dump(mode="json", exclude_none=True)}

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8766")
    parser.add_argument("--tenant", default="alpha")
    parser.add_argument("--carrier")
    args = parser.parse_args()
    print(json.dumps(asyncio.run(investigate(args.url, tenant=args.tenant,
                                            carrier=args.carrier)), indent=2))

if __name__ == "__main__":
    main()
