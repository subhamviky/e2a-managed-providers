# ADR 0009: Live evidence is a committed recording from an owner run; deployment is owner-run at zero spend

- **Status:** Proposed
- **Date:** 2026-12-21
- **Deciders:** the repository owner (to accept on merge)

## Context

The concrete agents had offline, mocked and loopback evidence only (ADR 0003, ADR 0008). Two gaps remained: no real model had answered a concrete-agent case, and the authenticated A2A specialist had never run outside a test process.

The constraints:
- The only cloud account is a Google Cloud free trial that ends around 2027-02-23 and will not be upgraded.
- Vertex AI Gemini is off limits.
- The only live model route is the Gemini API free tier through an AI Studio key (`gemini_api` profile). Google may use free-tier prompts and outputs to improve its products, so only synthetic data may be sent.
- Anything with hourly or idle charges is forbidden.
- CI has no key and no cloud credentials.

## Options considered

1. **Leave the evidence offline.** Cheapest, but no real model or hosted runtime is ever exercised.
2. **Call the live API in CI.** Needs a key in CI, is rate-limited, sends data on every push and makes CI depend on a third party.
3. **Record once, replay in CI (chosen for the model).** The owner runs the real adapter against the free tier. An HTTP-level recorder saves the exchanges after checking them, and CI replays the saved file through the same adapter.
4. **Deploy from CI.** Needs cloud credentials in CI and leaves resources that can bill.
5. **Owner-run deployment kit (chosen for hosting).** CI builds the image and checks that it fails closed. The owner runs the deploy, smoke, evidence and teardown scripts with zero-spend settings.

## Decision

- **Live model evidence** is a recording committed from a real, dated owner run, with operator and date in its metadata. CI replays it. Before saving, the recorder refuses:
  - any host other than the Gemini API over HTTPS
  - the key anywhere in the file
  - request or response bodies that match a deny pattern (e-mail, phone, long digit strings, cloud keys, private keys)

  It also caps requests and wall time, and stops on quota exhaustion.
- **Hosted runtime evidence** comes from the owner running `deploy/gcp/cloudrun` scripts:
  - minimum instances 0
  - no load balancer, static IP or other always-on resource
  - a JWT gate on every request
  - a teardown script that removes everything it created

  The evidence file is committed only from a real run.
- **Ledger wording** stays "Pending owner run" until such a file is committed. Afterwards, a Gemini row may read only "Live free-tier run recorded on `<date>`; CI replays the recording".

## Consequences

- A real model and a real hosted runtime can be shown without giving CI any secret or cloud access.
- A recording proves one dated run, not ongoing model quality. Model drift after that date is not covered.
- Until the owner runs the steps, both rows remain unproven, and the documents say so.
- The free-tier and trial limits bound what can be shown. Revisit if a funded account or a different provider becomes available, or if the trial ends before the owner run.
