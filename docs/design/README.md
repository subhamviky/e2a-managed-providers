# Design documents — managed providers in E2A

<!-- e2a-docs-link -->
**Documentation:** [Enterprise-to-Agentic (E2A) Framework Documentation](https://subhamviky.github.io/e2a-docs/) · [Choose a provider](https://subhamviky.github.io/e2a-docs/providers/) · [Family guide (PDF)](https://github.com/subhamviky/e2a-docs/blob/main/pdf/E2A_Family_Guide.pdf)
<!-- /e2a-docs-link -->

> **Disclaimer.** Independent reference material for studying software architecture. There is no affiliation with, and no endorsement by, any company named, and nothing here is a substitute for any provider's products, documentation or terms. Product names are trademarks of their owners. Facts change: check the provider's current documentation. Provided "as is"; not legal, compliance, security or procurement advice. Full text: [DISCLAIMER.md](DISCLAIMER.md).

These documents show how the managed services of model providers and clouds fit the E2A framework. Each responsibility is decided by one rule:
- **replace** E2A's responsibility when the managed service meets every point of the replacement gate;
- **extend**, **adapt** or **compose** it when the service covers only part of it;
- **retain** E2A's handling when no managed service provides it.

They are reference documents, not product guides.

**Concrete agents — end-to-end application design:** [business case, use cases, HLD, LLD, verification and production gates](CONCRETE_AGENTS_DESIGN.md) · [PDF](CONCRETE_AGENTS_DESIGN.pdf). This is the authoritative concrete-agent reference; the [engineering roadmap](CONCRETE_AGENT_ENGINEERING.md) and [evidence ledger](CONCRETE_AGENT_EVIDENCE_LEDGER.md) provide supporting detail. Related: [threat model](CONCRETE_AGENT_THREAT_MODEL.md) · [Cloud Run deployment](CLOUD_RUN_DEPLOYMENT.md) · [live provider acceptance](LIVE_PROVIDER_ACCEPTANCE.md) · [offline evals](../../examples/concrete_agents/evals/README.md).

## How to read them

1. Start with the **core design**. It defines the decision model, the four owners, the seams, the E2A responsibilities written once, and the sequences shared by every provider.
2. Then read the **models × clouds matrix**. It maps every model family to every cloud, with the hosting pattern, status and governing document of each combination, and what each cloud adds around the model.
3. For agents rather than models, read the **agentic platforms map**. It maps the coding tools and managed agent platforms of AWS, Microsoft, Google, Anthropic and OpenAI to P0, G2C, A2C and E2A, as a conceptual view and a mechanism view.
4. Then read a provider's folder. Each provider document records only what differs from the core for that provider and hosting pattern.

Each document exists as Markdown (read here) and as a PDF beside it (for reading on any device, and for sharing).

| Document | Contents | PDF |
|---|---|---|
| [Core design](core/E2A_MANAGED_PROVIDERS_CORE_DESIGN.md) | Disposition model and replacement gate; HLD (owners, hosting patterns, capability packs); LLD (seams, profile composition, kernel dispositions); common sequences; failure, security and evidence models | [PDF](core/E2A_Managed_Providers_Core_Design.pdf) |
| [Models × clouds matrix](matrix/MODEL_CLOUD_MATRIX.md) | Every model family on every cloud: hosting pattern, status, profile and governing document per combination; cross-cloud (P4) rules; the services each cloud adds around the model. Replaces the former E2A Multi-Cloud Reference | [PDF](matrix/Model_Cloud_Matrix.pdf) |
| [Agentic platforms × E2A family](platforms/AGENTIC_PLATFORM_MAP.md) | The agentic coding tools and managed agent platforms of AWS, Microsoft (with GitHub), Google, Anthropic, OpenAI and GitLab against P0, G2C, A2C and E2A: five conceptual layers, a mechanism map for building software (with managed coding agents and the `aidlc-verify` change gate) and one for running agents (disposition and status per seam), one section per provider, cross-vendor standards (MCP, AGENTS.md, A2A, OpenTelemetry GenAI), gaps and backlog candidates | [PDF](platforms/Agentic_Platform_Map.pdf) |
| [Anthropic](anthropic/README.md) | Four documents by operator: Claude operated by Anthropic (Claude API, Claude Platform on AWS, Google Cloud Anthropic managed); Claude on Amazon Bedrock; Claude on Google Cloud (Google managed); Claude in Microsoft Foundry | in the folder |
| [OpenAI](openai/README.md) | Four documents by operator: OpenAI API (OpenAI operates); OpenAI in Microsoft Foundry (Implemented, `openai_azure`); OpenAI on Amazon Bedrock; OpenAI on Google Cloud | in the folder |
| [Google Gemini](gemini/README.md) | Two documents: Gemini Developer API; Gemini on Google Cloud (Implemented, `google_vertex`), including use from AWS and Azure | in the folder |
| [Meta Llama](meta/README.md) | Two documents: Llama on cloud AI platforms (Bedrock, Agent Platform, Foundry); OGX (formerly Llama Stack) and self-hosted Llama (Implemented, `ogx_aws`) | in the folder |
| [Grok (SpaceXSI)](grok/README.md) | Four documents by operator, all Implemented offline: Grok API (`grok_api`); Grok in Microsoft Foundry (`grok_azure`); Grok on Amazon Bedrock (`grok_bedrock`); Grok on Google Cloud (`grok_vertex`) | in the folder |

For a worked example, see the [managed-service finance case study](https://github.com/subhamviky/e2a-framework/blob/main/docs/architecture-journey/05-managed-service-composition-case-study.md). It uses the provider design material to compare implementation options and identify which controls the finance service owns.

## Evidence labels

| Label | Meaning |
|---|---|
| **Implemented** | In this repository or E2A, exercised by contract tests, emulators or offline replay (not proof of production behaviour) |
| **E2A contract** | E2A's port exists with a contract suite; the binding is described, not implemented here |
| **Documented** | Described by the provider's own documentation (source and date given); not implemented here |
| **To validate** | Logically sound, not stated as supported by the provider; confirm before use |

## Diagrams and PDFs

The figures are PNG files rendered from sources in each `diagrams/` folder. The PlantUML sources share `common/style.puml`; the Graphviz sources carry their style inline. The PDFs are built from the present Markdown, and [`docs/pdfs.json`](../pdfs.json) lists them. Both are built with `tools/build_docs.py` of [e2a-framework](https://github.com/subhamviky/e2a-framework); its first lines say what it needs. From a clone of e2a-framework:

```bash
python tools/build_docs.py <path to this repository>            # --check compares the PDFs with the Markdown
```

## Release compatibility and evidence

Managed providers v0.8.0 pins E2A v1.28.0 core and adapter sources. The
adapter package at that source tag is v1.17.0. Its offline Gemini
compatibility job uses orchestration v0.6.1, which pins the same core. For an
earlier E2A release, see the pairs in
[Supported E2A versions](../../README.md#supported-e2a-versions).

Native provider bindings implement model and service ports. Infrastructure
adapters are owned by the E2A adapters distribution. Assess managed
replacement by the customer's actual requirements and provider evidence.
Domain authorization, approval binding, the write effect and confirmation
remain with the authoritative application. See the
[provider validation limits](../CHALLENGES.md) and
[released manifest](https://github.com/subhamviky/e2a-managed-providers/blob/v0.8.0/pyproject.toml).

The provider-specific designs, model/cloud matrix and agentic platform map
include **Current implementation and release context** sections. The
original design baselines and provider observation dates apply to the
historical sections. The matrix includes the implemented Gemini Developer API profile.
