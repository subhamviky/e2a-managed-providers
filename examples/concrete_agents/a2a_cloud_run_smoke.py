"""Smoke test for the deployed (or local) JWT-authenticated A2A specialist.

    python -m examples.concrete_agents.a2a_cloud_run_smoke --url https://SERVICE-URL \\
        --private-key-file deploy/gcp/cloudrun/.local/jwt-private.pem \\
        --issuer ISSUER --audience AUDIENCE [--transcript evidence/smoke.json]

Mints a short-lived RS256 JWT locally (the private key never leaves the machine),
calls the service through the official A2A SDK client, and expects:

1. the Agent Card is refused without a token (401);
2. the Agent Card is refused with a forged token (401);
3. an alpha request with an alpha token returns alpha evidence, no beta data, writes 0;
4. a beta request with an alpha token is rejected (wrong tenant);
5. an oversized body with a valid token is refused (413).

The transcript records status codes and pass/fail only; tokens are redacted.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable

from examples.concrete_agents.endpoint_validation import validate_endpoint

TOKEN_LIFETIME_SECONDS = 300


def mint_token(private_key_pem: str, *, issuer: str, audience: str, tenant: str,
               subject: str = "svc:smoke", lifetime: int = TOKEN_LIFETIME_SECONDS,
               now: int | None = None) -> str:
    import jwt
    now = int(time.time()) if now is None else now
    return jwt.encode({"sub": subject, "tenant": tenant, "iss": issuer, "aud": audience,
                       "iat": now, "exp": now + lifetime}, private_key_pem, algorithm="RS256")


def redact(text: str, secrets: list[str]) -> str:
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[REDACTED]")
    return text


def check_url(url: str, *, allow_loopback_http: bool) -> str:
    if url.startswith("https://") and validate_endpoint(url):
        return url.rstrip("/")
    if allow_loopback_http and validate_endpoint(url, allow_https=False):
        return url.rstrip("/")
    raise ValueError("--url must be an HTTPS origin (loopback HTTP only with --allow-loopback-http)")


async def run_smoke(base_url: str, token_for: Callable[[str], str], *,
                    max_body_bytes: int = 16384) -> list[dict[str, Any]]:
    import httpx
    from examples.concrete_agents.a2a_sdk_client import investigate

    steps: list[dict[str, Any]] = []

    def record(step: str, expected: str, observed: str, passed: bool) -> None:
        steps.append({"step": step, "expected": expected, "observed": observed, "pass": passed})

    card = base_url + "/.well-known/agent-card.json"
    async with httpx.AsyncClient(timeout=20.0) as http:
        r = await http.get(card)
        record("card_without_token", "401", str(r.status_code), r.status_code == 401)
        r = await http.get(card, headers={"Authorization": "Bearer forged.token.value"})
        record("card_with_forged_token", "401", str(r.status_code), r.status_code == 401)
    alpha = token_for("alpha")
    try:
        payload = json.dumps((await investigate(base_url, tenant="alpha", bearer_token=alpha))["response"])
        ok = "INV-101" in payload and "INV-999" not in payload and '\\"writes\\": 0' in payload
        record("alpha_with_alpha_token", "alpha evidence, no beta data, writes 0",
               "as expected" if ok else "unexpected reply", ok)
    except Exception as exc:  # noqa: BLE001 - recorded as a failed step
        record("alpha_with_alpha_token", "alpha evidence", f"error: {type(exc).__name__}", False)
    try:
        payload = json.dumps((await investigate(base_url, tenant="beta", bearer_token=alpha))["response"])
        ok = "rejected" in payload and "INV-999" not in payload
        record("beta_with_alpha_token", "rejected", "rejected" if ok else "not rejected", ok)
    except Exception as exc:  # noqa: BLE001
        record("beta_with_alpha_token", "rejected", f"error: {type(exc).__name__}", False)
    async with httpx.AsyncClient(timeout=20.0) as http:
        r = await http.post(base_url + "/", content=b"x" * (max_body_bytes + 1),
                            headers={"Authorization": f"Bearer {alpha}",
                                     "content-type": "application/json"})
        record("oversized_body", "413", str(r.status_code), r.status_code == 413)
    return steps


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--url", required=True)
    p.add_argument("--private-key-file", required=True, type=Path)
    p.add_argument("--issuer", default=os.environ.get("CONCRETE_A2A_JWT_ISSUER"))
    p.add_argument("--audience", default=os.environ.get("CONCRETE_A2A_JWT_AUDIENCE"))
    p.add_argument("--max-body-bytes", type=int, default=16384)
    p.add_argument("--transcript", type=Path)
    p.add_argument("--allow-loopback-http", action="store_true", help="local testing only")
    args = p.parse_args(argv)
    if not args.issuer or not args.audience:
        p.error("--issuer and --audience (or CONCRETE_A2A_JWT_ISSUER / _AUDIENCE) are required")
    url = check_url(args.url, allow_loopback_http=args.allow_loopback_http)
    private_key = args.private_key_file.read_text()
    minted: list[str] = []

    def token_for(tenant: str) -> str:
        minted.append(mint_token(private_key, issuer=args.issuer, audience=args.audience,
                                 tenant=tenant))
        return minted[-1]
    steps = asyncio.run(run_smoke(url, token_for, max_body_bytes=args.max_body_bytes))
    transcript = redact(json.dumps({"url": url, "ran_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                    "token_lifetime_seconds": TOKEN_LIFETIME_SECONDS,
                                    "steps": steps}, indent=1), minted + [private_key])
    print(transcript)
    if args.transcript:
        args.transcript.parent.mkdir(parents=True, exist_ok=True)
        args.transcript.write_text(transcript + "\n")
    return 0 if steps and all(s["pass"] for s in steps) else 1


if __name__ == "__main__":
    sys.exit(main())
