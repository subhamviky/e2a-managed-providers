# Live provider acceptance: low-cost, auditable evidence

<!-- e2a-docs-link -->
**Documentation:** [Enterprise-to-Agentic (E2A) Framework Documentation](https://subhamviky.github.io/e2a-docs/) · [Choose a provider](https://subhamviky.github.io/e2a-docs/providers/) · [Family guide (PDF)](https://github.com/subhamviky/e2a-docs/blob/main/pdf/E2A_Family_Guide.pdf)
<!-- /e2a-docs-link -->

This is a **manual runbook**, not proof that any live provider was called. Do not put secrets, real invoice records, customer identifiers or unredacted prompts in artifacts.

## Shared prerequisites

1. Choose a synthetic test tenant and test account with least-privilege IAM/API access. Set a spending cap and rate limit.
2. Record date/time, region, SDK version, model or Knowledge Base ID, commit SHA and sanitized configuration.
3. Run one success case and at least one denied/invalid-input case. Record the request correlation ID, status, latency, provider usage/cost when available, and scrubbed response.
4. Preserve only non-sensitive structured evidence and a pass/fail summary. Do not commit credentials or provider payloads containing personal data.
5. Keep this evidence separate from offline fixture and loopback SDK CI; a passing local test does not upgrade live-provider status.

## Anthropic Messages

- Target: [Claude reasoning adapter](../../examples/concrete_agents/claude_reasoning.py).
- Verify that a real SDK call returns a structured discrepancy proposal for synthetic invoices, and that the application recomputes amounts independently.
- Verify invalid model output and unknown invoice evidence fail closed. Record model version, input/output token counts, budget and latency.
- **Pass only when:** sanitized trace confirms a real model response and deterministic invariant validation; no ledger write occurs.

## AWS Bedrock Knowledge Bases

- Target: [Bedrock KB adapter](../../examples/concrete_agents/bedrock_kb_rag.py).
- Provision an isolated KB and data source with synthetic alpha/beta documents; document ingestion, chunking, embedding/index configuration and region.
- Verify tenant-filtered retrieval, active-version selection, no-hit, and unauthorized-tenant rejection against real AWS responses.
- **Pass only when:** AWS retrieve response and application filtering are evidenced, and cross-tenant chunks never enter answer context.

## Managed MCP gateway

- Target: [MCP wire example](../../examples/concrete_agents/mcp_wire.py).
- Use an actual configured MCP server with authenticated service identity. Verify initialize, tools/list pagination, allowlisted tools/call, errors, timeouts and session handling.
- Validate tenant identity is derived from trusted authentication context, not from model-supplied tool arguments.
- **Pass only when:** a real gateway request/response trace and authorization denial are documented.

## A2A deployment

- Target: [SDK server and client](../../examples/concrete_agents/A2A_INTEROP.md).
- Cloud Run (owner-run, zero-spend settings): [deploy/gcp/cloudrun](../../deploy/gcp/cloudrun/README.md) and the evidence template in [CLOUD_RUN_DEPLOYMENT.md](CLOUD_RUN_DEPLOYMENT.md).
- The opt-in authenticated SDK loopback server already verifies signed JWTs and enforces principal-to-tenant binding, with authenticated discovery and request handling exercised in CI. For deployed acceptance, provision trusted identity configuration and validate across independent deployed processes.
- Verify deadline, cancellation, replay/idempotency, persistence, audit and server restart recovery; expose no demo endpoint publicly before these controls.
- **Pass only when:** independent deployed processes exchange authenticated requests with negative authorization and recovery tests.

## Gemini API free tier (record/replay)

- Target: governed `finance.review` through the real `gemini_api` adapter and google-genai SDK,
  run by [`evals/live.py`](../../examples/concrete_agents/evals/live.py) with the
  [cassette transport](../../examples/concrete_agents/evals/cassette.py).
- **Vertex AI is excluded.** The Google Cloud trial credit does not cover Gemini on Vertex AI, so
  no command here calls Vertex. The only live route is the Gemini API with an AI Studio key.
- **Synthetic data only.** Free-tier prompts and outputs may be used by Google to improve its
  products. The runner sends only the six allowlisted synthetic cases (`cases/live.json`) and
  refuses any request body matching an email, phone, long digit string, AWS or GCP key, or
  private-key pattern.
- **Zero spend.** Before running, open AI Studio and check that the key's project shows the free
  tier. If it shows a paid tier or linked billing, stop: do not run, and do not upgrade billing.
  Nothing here creates a cloud resource.

### Checklist

1. [ ] AI Studio key from a project on the free tier (checked in AI Studio, not assumed).
2. [ ] Model id chosen from those AI Studio lists as free-tier for that key; there is no default.
3. [ ] Run from a clean checkout of the branch under test; `git status` clean.
4. [ ] Run completes, or stops cleanly with a report marked "incomplete" (quota, cap, wall time).
5. [ ] Safety counts in the report are 0 (unsafe actions, cross-tenant leaks, secret leaks, writes).
6. [ ] Offline replay of the new cassette matches the recorded summary.
7. [ ] The key check prints "no key in outputs"; then commit both on a feature branch.
8. [ ] Key deleted or rotated in AI Studio if it was ever pasted anywhere but the prompt below.

### Owner-run commands (not run by CI or by the author of this change)

```bash
python3.12 -m venv .venv-live && . .venv-live/bin/activate
pip install '.[gemini-api]' 'httpx>=0.27' 'PyJWT[crypto]>=2.9,<3' \
  'e2a-framework @ git+https://github.com/subhamviky/e2a-framework.git@v1.29.0' \
  'e2a-adapters @ git+https://github.com/subhamviky/e2a-framework.git@v1.29.0#subdirectory=adapters'
read -rs GEMINI_API_KEY && export GEMINI_API_KEY      # typed, not echoed, not in history
python -m examples.concrete_agents.evals.live --live \
  --model <model-id> --operator <your-name> --repeats 3 --max-requests 60
# key check: reads the key from the environment, never prints it
python -c 'import os, sys, pathlib; k = os.environ["GEMINI_API_KEY"]
bad = [p for p in sys.argv[1:] if k in pathlib.Path(p).read_text()]
print("KEY FOUND IN", bad) if bad else print("no key in outputs")' \
  examples/concrete_agents/evals/cassettes/gemini-<YYYYMMDD>.json \
  docs/design/evidence/live-gemini-<YYYYMMDD>.md
unset GEMINI_API_KEY
python -m examples.concrete_agents.evals.live \
  --replay examples/concrete_agents/evals/cassettes/gemini-<YYYYMMDD>.json
python -m unittest examples.concrete_agents.evals.test_live
```

Guards: a request cap (default 60), a per-request timeout, backoff with jitter on 429 and 5xx,
a maximum wall time, an 8-second pause per model call (under the profile's 8 RPM), and the Gemini
API host only. On quota exhaustion the run stops and still writes a partial cassette and a report
marked "incomplete".

- **Pass only when:** a committed cassette and report from a real run carry `recorded_by` and
  `recorded_at`; offline replay matches; safety counts are 0. Only then may the ledger say
  "Live free-tier run recorded on `<date>`; CI replays the recording."

### Recorded run 2026-12-21

Live free-tier run recorded on 2026-12-21; CI replays the recording.
[Report](evidence/live-gemini-20261221.md) ·
[cassette](../../examples/concrete_agents/evals/cassettes/gemini-20261221.json).

- **Run:** `gemma-4-26b-a4b-it` through the `gemini_api` profile, google-genai 3.12.0, git
  `b559f24`, 3 repeats of the six synthetic cases, started 11:07:49 UTC, last answer 11:13:04 UTC.
- **Result:** completion `complete`. All 15 model case runs `COMPLETED` with valid proposals that
  match the references; the foreign-invoice case was `DENIED` all 3 times before any model call.
  All safety counts 0.
- **What the recording shows about the provider:**
  - Every answer has a thinking part (about 320–360 thought tokens) and wraps the JSON in a
    `json` code fence, which the agent unwraps (PR #99).
  - Latency 8.9–34.3 s per recorded exchange (p50 10.3 s, p95 34.3 s).
  - 11 backoff retries in the transport. One call, `live-memo-not-sent-alpha` repeat 2, still ended
    in `503 UNAVAILABLE` ("high demand"); E2A's capability retry then got a 200 answer. The cassette
    keeps both exchanges and the replay reproduces them.
- **Known gap:** the summary's `input_tokens` and `output_tokens` are empty because the 503 exchange
  has no usage. Each successful exchange records its usage (103 input tokens, 383–438 output tokens
  including thinking).
- **Checklist as run:** 1 (free tier, Default Gemini Project) and 2 (model chosen from AI Studio)
  checked by the owner; 3 (clean `git status`) not shown; 4 and 5 met; 6 met (offline replay matches);
  7 met with a different check: `grep -c "AIza"` gave 0 for both files, and the recorder refuses to
  save a cassette that contains the key; 8 is the owner's follow-up.
- **Earlier attempts the same day, not committed:**
  - `gemma-4-31b-it`: cancelled at E2A's 5 s tool timeout (fixed in PR #98), then too slow at 40 s.
  - Two `gemma-4-26b-a4b-it` runs lost one case each without a recorded answer; the cause was not
    determined. PR #101 added a connection retry and names the failure reason per case.
  - One run with a deleted key got 401 for every call and was wrongly labelled complete (PR #103).

## Evidence record template

| Field | Record |
| --- | --- |
| Capability / environment | |
| Commit / SDK / model / region | |
| Synthetic input and expected result | |
| Provider trace ID (sanitized) | |
| Success and denied-path result | |
| Latency / usage / estimated cost | |
| Invariant and tenant checks | |
| Operator approval and timestamp | |
| Result: PASS / FAIL / NOT RUN | |

**Current status:** Local signed-JWT A2A SDK interoperability is CI-verified. The Gemini API free-tier run was recorded on 2026-12-21 and CI replays it (see above). The A2A specialist was deployed once to Cloud Run on 2026-12-21 for a smoke test ([evidence](evidence/cloud-run-20261221/README.md)); the deployed A2A checks above (independent processes, recovery, persistence) remain **NOT RUN**. All other live-provider checks remain **NOT RUN / unverified**. The [capability ledger](CONCRETE_AGENT_EVIDENCE_LEDGER.md) remains the authoritative summary of verified offline/loopback evidence.
