# ADR 0010: Grok over the Responses wire, on four routes

- **Status:** Accepted
- **Date:** 2026-12-30 (v0.8.0)
- **Deciders:** repository owner

## Context

Four model families were covered: Claude, OpenAI, Gemini and Llama. `docs/CHALLENGES.md` recorded that a fifth vendor was left out. Grok is now operated by its vendor, Microsoft, AWS and Google Cloud, and all four serve the OpenAI-compatible Responses API. The vendor's name differs between these sources (SpaceXSI, SpaceXAI, xAI).

## Options considered

A) The vendor's own Python SDK (`xai_sdk`) for the Grok API, and other clients for the clouds. B) One adapter on the Responses wire through the official `openai` SDK, with a small class for each route. C) Grok through OGX as an inference provider.

## Decision

B. `GrokResponsesLLMService` extends this package's Responses adapter and holds the differences of the models; four classes change only the endpoint and the credential. The profiles are named after the model family: `grok_api`, `grok_azure`, `grok_bedrock`, `grok_vertex`.

- The Grok API profile extends the `gcp` cloud profile, like `gemini_api`.
- Remote MCP servers only on the Grok API, with read tools only. A server that asks for an approval is refused, because the API has no approval step.
- Web search, X search and file inputs are left out: they work on the prompt outside E2A's control.
- On Google Cloud no effort is sent, because Google's own pages disagree.
- Encrypted reasoning carries the name of its provider and is never sent to another one.

## Consequences

One request builder, one parser and one offline replay serve OpenAI and Grok, so a change to the Responses adapter is tested on both. Features that only `xai_sdk` offers are not available. The Azure landing zone can now create a Foundry resource for models of another vendor. Nothing was called live: how Grok reports a refusal, the signed call on Bedrock, the effort on Google Cloud and the capacity unit in Foundry stay "To validate". Mistral and Cohere are still left out as model vendors.
