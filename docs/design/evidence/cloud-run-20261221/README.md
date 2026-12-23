# Cloud Run owner run, 2026-12-21

One real deployment of the JWT-authenticated A2A specialist to Cloud Run, in a
Google Cloud free-trial project, on synthetic data. It is a hands-on example,
**not a production deployment**. The service was up for about 12 minutes and
then torn down.

## Where these files come from

The operator ran `deploy.sh`, `smoke.sh`, `capture_evidence.sh` and
`teardown.sh` from Cloud Shell and pasted the captured files into the working
session. They were copied here as pasted, with two redactions made while copying:

- `service.yaml`: the deploying account's e-mail in the `creator` and
  `lastModifier` annotations is replaced by `<EMAIL>`. `capture_evidence.sh`
  did not redact e-mail addresses at the time. It does now (`redact.sed`), and
  that rule is tested.
- `teardown.log`: the project id is replaced by `<PROJECT_ID>`. This log is not
  produced by `capture_evidence.sh`.

Everything else was already redacted by `capture_evidence.sh`: the project id
and number, tokens and IP addresses.

| File | What it is |
| --- | --- |
| `metadata.json` | Operator, capture time, git SHA, region, service, image digest |
| `smoke-20261221T101723Z.json` | First smoke attempt: 3 of 5 steps passed (see below) |
| `smoke-20261221T101841Z.json` | Second smoke attempt: 5 of 5 steps passed |
| `service.yaml` | `gcloud run services describe` at capture time |
| `revisions.txt` | The service's four revisions |
| `logs.txt` | The last 6 hours of the service's logs, newest first (at most 100 entries) |
| `teardown.log` | Output of `teardown.sh` |

## What the run shows

**Deployed code.** Git SHA `81654e4` is the merge commit of PR #101 on `main`.
The image digest is `sha256:d73dc1ea…bed30`.

**Smoke, second attempt (10:18:47 UTC): 5 of 5 passed** against
`https://concrete-a2a-mtftqrpcyq-uc.a.run.app`:

| Step | Expected | Observed |
| --- | --- | --- |
| Agent Card without a token | 401 | 401 |
| Agent Card with a forged token | 401 | 401 |
| Tenant alpha with an alpha token | alpha evidence, no beta data, 0 writes | as expected |
| Tenant beta with an alpha token | rejected | rejected |
| Oversized body | 413 | 413 |

The service logs agree with this. At 10:18:42–10:18:47 there are two `GET`
requests answered 401, two authenticated `GET` requests for the card and two
`POST` requests answered 200, and one `POST` answered 413. The A2A rejection of
the wrong tenant comes back inside the JSON-RPC reply, so its HTTP status is 200.

**Smoke, first attempt (10:17:28 UTC): 3 of 5.** The three steps that need no
A2A SDK passed. The two A2A client steps failed with `ImportError` on the
operator's machine: the shell was outside the virtual environment that holds
the pinned SDK. The logs show that no authenticated request reached the service
in that attempt, only two 401s and one 413. The file is kept as a true record of
the attempt.

**Service settings, from `service.yaml`:**

- Revision template: `maxScale` 1, no `minScale` (so the Cloud Run default of 0),
  `containerConcurrency` 8, `cpu-throttling: 'true'`, request timeout 30 s, 1 CPU, 512 MiB.
- Runtime service account `concrete-a2a-run`. The JWT public key comes from Secret Manager.
- `run.googleapis.com/maxScale: '3'` also appears at service level. `deploy.sh` does
  not set it, and where it comes from has not been determined. The revision template's
  limit of 1 is the one `deploy.sh` sets.
- gcloud client version 595.0.0.

**Latency.** Request-log latencies were 2.4 ms to 17.3 ms, except one
unauthenticated card request at 10:17:25 that took 442 ms. No instance start is
logged at that time, so its cause is not known. These are single samples, not a
latency measurement.

**Instances.** Each revision rollout logs `Starting new instance. Reason:
DEPLOYMENT_ROLLOUT`. Instances shut down at 10:12:27 and 10:15:47. The startup
log carries a `StarletteDeprecationWarning` from a2a-sdk 0.3.22, which has no
effect on the run.

**Time up.** The service was created at 10:07:12 UTC (revision 00001) and
deleted by 10:19:33 UTC, about 12 minutes. Revisions 00001 and 00002, at 10:07,
come from an earlier `deploy.sh` run that morning whose console output was not
kept. Revisions 00003 and 00004 come from the run that served the smoke tests.
That run makes a second revision when the reported service URL differs from the
predicted one, to update the Agent Card URL and token audience.

**Teardown (10:19:28–10:19:48 UTC).** It deleted the service, the Artifact
Registry repository and its images, the secret and the service account.

**Billing (checked 2026-12-23).** The owner exported the billing report for
21–23 December 2026, grouped by SKU, with one project selected
([`billing-2026-12-21_2026-12-23.csv`](billing-2026-12-21_2026-12-23.csv), in INR):

| Service | SKU | Usage | Usage cost | Unrounded subtotal |
|---|---|---|---|---|
| Cloud Run | Services CPU (request-based) | 19 s | ₹0.04 | ₹0.000000 |
| Cloud Run | Services memory (request-based) | 9.5 GiB·s | ₹0.00 | ₹0.000000 |
| Cloud Run | Requests | 14 | ₹0.00 | ₹0.000000 |
| Artifact Registry | Storage | 0 GiB·month | ₹0.00 | ₹0.000240 |
| Artifact Registry | Inter-region egress, intercontinental | 0 GiB | ₹0.00 | ₹0.000033 |
| Secret Manager | Secret access operations | 9 | ₹0.00 | ₹0.000000 |
| **Total** | | | **₹0.04** | **₹0.000273 (₹0.00 rounded)** |

The ₹0.04 of Cloud Run CPU is cancelled by the report's "other savings" column;
the export does not say whether that is a free-tier allowance or trial credit.
The owner found no option in the report to exclude credits, so ₹0.04 (usage
cost, before savings) is the cost before any credit. The export names no
project; the owner confirmed that the one project selected was the deployment
project, and its SKUs match the resources the deployment created.

## Not shown by these files

- The pre-flight output of the deploying run was not kept.
- The project still exists until the operator deletes it.
- Nothing about production identity, monitoring, durable tasks, scale or
  availability. There was one instance, one operator and synthetic data.
