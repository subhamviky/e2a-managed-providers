"""Official A2A SDK client for local finance specialist interoperability.

Uses the SDK for card resolution and message/send. Optional SDK dependency:
``pip install 'a2a-sdk[http-server]==0.3.22'`` (this example does not run on 1.x).
Built on the SDK's ``ClientFactory``; the deprecated ``A2AClient`` is not used.
``response`` is the JSON form of the single reply: a ``Message`` or, if the
server answers with a task, the ``Task``.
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
    # Without a token only the loopback demo origin is allowed; an authenticated
    # call may also reach an HTTPS origin (for example a deployed Cloud Run URL).
    if not validate_endpoint(base_url, allow_https=bearer_token is not None):
        raise ValueError("unauthenticated calls only support a plain loopback HTTP origin; "
                         "an HTTPS origin requires a bearer token")
    if not is_allowed_tenant(tenant):
        raise ValueError("unknown synthetic tenant")
    import httpx
    from a2a.client import A2ACardResolver, ClientConfig, ClientFactory
    from a2a.types import Message, Part, Role, TextPart

    if bearer_token is not None and (not isinstance(bearer_token, str) or not bearer_token
                                     or any(ch.isspace() for ch in bearer_token)):
        raise ValueError("invalid bearer token")
    headers = {"Authorization": f"Bearer {bearer_token}"} if bearer_token else {}
    async with httpx.AsyncClient(timeout=15.0, headers=headers) as http:
        resolver = A2ACardResolver(httpx_client=http, base_url=base_url.rstrip("/"))
        card = await resolver.get_agent_card()
        if not any(skill.id == "finance_investigation" for skill in card.skills):
            raise ValueError("remote Agent Card lacks finance investigation skill")
        # The demo server does not stream; request one blocking reply over the
        # same authenticated httpx client used for card resolution.
        config = ClientConfig(streaming=False, httpx_client=http)
        client = ClientFactory(config).create(card)
        message = Message(
            role=Role.user,
            message_id=str(uuid.uuid4()),
            parts=[Part(root=TextPart(text=json.dumps({"tenant": tenant, "carrier": carrier})))],
        )
        replies = []
        async for event in client.send_message(message):
            # A Message, or a (Task, update) pair; keep the task snapshot.
            replies.append(event[0] if isinstance(event, tuple) else event)
        if len(replies) != 1:
            raise ValueError(f"expected one reply from the specialist, got {len(replies)}")
        # Expose a JSON-serializable reply without claiming a particular task status.
        return {"agent_card_name": card.name,
                "response": replies[0].model_dump(mode="json", exclude_none=True)}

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
