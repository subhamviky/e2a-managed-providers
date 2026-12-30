# Grok (SpaceXSI) — design documents

<!-- e2a-docs-link -->
**Documentation:** [Enterprise-to-Agentic (E2A) Framework Documentation](https://subhamviky.github.io/e2a-docs/) · [Choose a provider](https://subhamviky.github.io/e2a-docs/providers/) · [Family guide (PDF)](https://github.com/subhamviky/e2a-docs/blob/main/pdf/E2A_Family_Guide.pdf)
<!-- /e2a-docs-link -->

> **Disclaimer.** This is independent reference material for studying software architecture. It has no affiliation with, and no endorsement by, SpaceXSI (xAI), Microsoft, Amazon / AWS, Google or any other company named, and it is not a substitute for any provider's products, documentation or terms. Product names are trademarks of their owners. Product facts change: they were checked on the date shown, against the sources listed in the last section; check them again before use. Provided "as is", without warranty; not legal, compliance, security or procurement advice. Full text: [DISCLAIMER.md](../DISCLAIMER.md).

Grok models reach an E2A service by four routes. As with the other model families, they split by **who operates the service**, which decides the data processor, the identity, the billing and which hosted features exist. Hence four documents and four profiles. Each document records only what differs from the [core design](../core/E2A_MANAGED_PROVIDERS_CORE_DESIGN.md).

The vendor's name differs by source: SpaceXSI in its own documentation, SpaceXAI at Microsoft, xAI at AWS and Google and in the environment variable `XAI_API_KEY`. The profiles are therefore named after the model family, `grok`.

| Document | Operator | Identity | Remote MCP by the service · guardrail of the cloud · effort | Status here | PDF |
|---|---|---|---|---|---|
| [Grok API](GROK_API_DESIGN.md) | SpaceXSI | API key | yes · none · low to xhigh | **Implemented** (`grok_api`) | [PDF](Grok_API_Design.pdf) |
| [Grok in Microsoft Foundry](GROK_IN_MICROSOFT_FOUNDRY_DESIGN.md) | Microsoft | Entra ID | no · Content Safety · low to high | **Implemented** (`grok_azure`) | [PDF](Grok_in_Microsoft_Foundry_Design.pdf) |
| [Grok on Amazon Bedrock](GROK_ON_AMAZON_BEDROCK_DESIGN.md) | AWS | AWS credentials (SigV4) | no · Bedrock Guardrails · low to xhigh | **Implemented** (`grok_bedrock`) | [PDF](Grok_on_Amazon_Bedrock_Design.pdf) |
| [Grok on Google Cloud](GROK_ON_GOOGLE_CLOUD_DESIGN.md) | Google Cloud | Application Default Credentials | no · Model Armor · not sent | **Implemented** (`grok_vertex`) | [PDF](Grok_on_Google_Cloud_Design.pdf) |

"Implemented" means exercised by offline replay through the official SDK and by E2A's contract tests. No live call was made on any of the four routes.

**What changes E2A's part:**
- **One wire on all four routes.** Each offers the OpenAI-compatible Responses API, so Grok reuses this package's Responses adapter through the official `openai` SDK. `GrokResponsesLLMService` holds the differences, and each route changes only the client: endpoint and credential.
- **Reasoning belongs to its provider.** Grok returns encrypted reasoning, which goes back to Grok between tool turns. When a conversation moves to another provider, that provider's request leaves it out, and the other way round.
- **Effort is mapped to what the model takes.** E2A's `max` becomes `xhigh` on Grok 4.6 and 4.7, `high` on Grok 4.5 and in Foundry, and `medium` on Grok 4.3. `minimal` becomes `low`.
- **Remote MCP servers only on the Grok API, and only read tools.** The API has no approval step for them, so a server that asks for `require_approval` is refused. On the clouds, MCP runs through E2A and the gateway of the cloud.
- **Text and images, no documents.** A file input starts a search loop on the provider's side, outside E2A's control, so the adapter refuses it.
- **No web search or X search.** Both send parts of a prompt to a search that E2A does not control. They are not offered as capabilities.
- **No embeddings.** No Grok embedding model is bound; each profile uses the embedding model of its cloud.
- **In every variant, E2A keeps:**
  - the business idempotency key;
  - approval;
  - `_act` through `io_modify`;
  - `_confirm`;
  - tenant resolution at ingress.

**To validate with an account**, in this order: how a refusal is reported on each route; the signed Responses call on Bedrock; whether Grok on Google Cloud takes an effort; the capacity unit of a Foundry deployment.

The decision and its options are in [ADR 0010](../../engineering/adr/0010-grok-over-the-responses-wire-on-four-routes.md). All product facts were checked on 30 December 2026 against the documentation of SpaceXSI, Microsoft, AWS and Google; each document lists its sources.
