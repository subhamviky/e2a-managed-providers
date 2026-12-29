"""After an installation on AWS: use each infrastructure binding of E2A_PROVIDER_PROFILE once.

    python examples/aws_bindings_check.py --variables <tenant>.auto.tfvars.json [--name-suffix=-acme] [--role <Tier-2 role ARN>]

It uses the claims, checkpoints, rows, lease, outbox, message broker and tool secrets through the
profile's own adapters, with the credentials it runs under, so a missing table, queue or secret shows
here and not at the first request. Give --name-suffix when the landing zone was applied with the Terraform
variable name_suffix. With --role it then asks IAM (simulate-principal-policy) whether
that role may make the same calls: the workflow's own role is another one. It needs
iam:SimulatePrincipalPolicy and secretsmanager:DescribeSecret for that.

Run it before a consumer reads the task queue: it sends one message, reads it back and parks it. It
never deletes a message of somebody else, and stops when it meets one. What it writes to the tables has
the tenant or name "bindings-check-..."; a claim and a checkpoint stay there for an hour, and DynamoDB
deletes them after that. No secret value is printed.

Tested offline against moto. It has not run in a real AWS account.
"""
import argparse
import json
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

import boto3
from e2a import resolve_config

from e2a_managed import bindings_from_profile

Call = Tuple[str, str]                             # IAM action, the resource as the call names it
_TRANSACT = {"Put": "PutItem", "Update": "UpdateItem", "Delete": "DeleteItem", "ConditionCheck": "ConditionCheckItem"}


class Recorder:
    """Every call that boto3 clients made after this point send, as IAM sees it."""

    def __init__(self) -> None:
        self.calls: Set[Call] = set()
        session = boto3.session.Session()
        session.events.register("provide-client-params.*.*", self._seen)
        boto3.DEFAULT_SESSION = session             # the adapters call boto3.client()

    def _seen(self, params: Dict[str, Any], model: Any, **_: Any) -> None:
        service, operation = model.service_model.service_name, model.name
        if operation == "TransactWriteItems":       # IAM checks each item, not the transaction
            for item in params["TransactItems"]:
                for kind, part in item.items():
                    self.calls.add((f"dynamodb:{_TRANSACT[kind]}", part["TableName"]))
        elif service == "dynamodb":
            self.calls.add((f"dynamodb:{operation}", params["TableName"]))
        elif service == "sqs":
            name = params.get("QueueName") or params["QueueUrl"].rsplit("/", 1)[-1]
            self.calls.add((f"sqs:{operation}", name))
        elif service == "secretsmanager":
            self.calls.add((f"secretsmanager:{operation}", params["SecretId"]))


def expect(condition: Any, what: str) -> None:
    if not condition:
        raise RuntimeError(what)


def _take(receive, probe: str, queue: str, give_back=None):
    """Our own probe from a queue. A message of somebody else goes back at once, and ends the check."""
    for _ in range(10):
        for message in receive():
            if message.body.get("probe") == probe:
                return message
            if give_back:
                give_back(message)
                raise RuntimeError(f"{queue} holds messages that are not from this check. Run it before the queue is in use.")
        time.sleep(1)                              # SQS may answer "empty" while a message is there
    raise RuntimeError(f"the message sent to {queue} did not come back")


def use_each_binding(b: Any, task_queue: str) -> List[str]:
    """One use of each binding; returns their names. Raises at the first one that does not work."""
    mark = f"bindings-check-{uuid.uuid4().hex[:12]}"
    done: List[str] = []

    def ok(name: str) -> None:
        done.append(name)
        print(f"  {name}: ok")

    claim = b.idempotency_store.claim(mark, tenant_id=mark, fingerprint="f", owner=mark, ttl_seconds=3600)
    expect(claim.status.name == "CLAIMED", f"the claim was not granted: {claim.status}")
    expect(b.idempotency_store.complete(mark, {"ok": True}, tenant_id=mark, owner=mark), "the claim could not be completed")
    ok("idempotency_store")

    checkpoints = type(b.checkpoint_store).from_config(b.config(), ttl_seconds=3600)
    expect(checkpoints.save({"checkpoint_id": mark, "status": "PENDING"}), "the checkpoint was not saved")
    expect(checkpoints.load(mark), "the checkpoint could not be read")
    ok("checkpoint_store")

    expect(b.transactional_store.put(mark, {"ok": True}), "the row was not written")
    expect(b.transactional_store.get(mark) == {"ok": True}, "the row could not be read")
    expect(b.transactional_store.delete(mark), "the row was not deleted")
    ok("transactional_store")

    lease = b.lease.acquire(mark, 30)
    expect(lease, "the lease was not granted")
    b.lease.release(lease)
    ok("lease")

    outbox = type(b.outbox_store).from_config({**b.config(), "outbox_name": mark})    # no sweeper reads this name
    record = outbox.add({"destination": task_queue, "body": {"probe": mark}})
    expect([r["id"] for r in outbox.pending()] == [record], "the outbox record could not be read")
    expect(outbox.mark_published(record, fencing_token=1), "the outbox record could not be marked")
    ok("outbox_store")

    broker = b.message_broker
    broker.publish(task_queue, {"probe": mark})

    def tasks():
        return broker.receive(task_queue, max_messages=1, wait_seconds=5)

    message = _take(tasks, mark, task_queue, lambda m: broker.nack(task_queue, m))
    broker.nack(task_queue, message)
    message = _take(tasks, mark, task_queue, lambda m: broker.nack(task_queue, m))
    broker.dead_letter(task_queue, message, "bindings check")
    parked = _take(lambda: broker.receive_dead_letters(task_queue), mark, task_queue + "-dlq")
    broker.ack_dead_letter(task_queue, parked)
    ok("message_broker")

    secrets = sorted({s["secret"] for s in resolve_config("secret_headers", b.config()) or []})
    for name in secrets:
        expect(b.credential_provider.secret(name), f"the secret {name} has no value")
    if secrets:
        ok("credential_provider")
    else:
        print("  credential_provider: not used, no secret is named in E2A_SECRET_HEADERS")
    return done


def refused_for(role: str, calls: Set[Call], region: str) -> List[str]:
    """The calls that the role may not make, according to IAM."""
    partition, account = role.split(":")[1], role.split(":")[4]

    def arn(action: str, name: str) -> str:
        if name.startswith("arn:"):
            return name
        if action.startswith("secretsmanager:"):
            return boto3.client("secretsmanager", region_name=region).describe_secret(SecretId=name)["ARN"]
        kind = "dynamodb" if action.startswith("dynamodb:") else "sqs"
        return f"arn:{partition}:{kind}:{region}:{account}:{'table/' if kind == 'dynamodb' else ''}{name}"

    iam, refused = boto3.client("iam", region_name=region), []
    for action, name in sorted(calls):
        answer = iam.simulate_principal_policy(PolicySourceArn=role, ActionNames=[action],
                                               ResourceArns=[arn(action, name)])
        if any(r["EvalDecision"] != "allowed" for r in answer["EvaluationResults"]):
            refused.append(f"{action} on {name}")
    return refused


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--variables", required=True, help="the Terraform variables file that was applied")
    parser.add_argument("--name-suffix", default="", help="the Terraform variable name_suffix (a value in the variables file wins, "
                        "as in Terraform). Write it with '=': --name-suffix=-acme")
    parser.add_argument("--role", help="ARN of the Tier-2 role: ask IAM about its rights too")
    args = parser.parse_args(argv)
    applied = json.loads(Path(args.variables).read_text(encoding="utf-8"))
    suffix = applied.get("name_suffix", args.name_suffix)
    task_queue = applied["task_queue"] + suffix
    config = {"aws_region": applied["region"], "dynamodb_idempotency_table": applied["idempotency_table"] + suffix,
              "dynamodb_checkpoint_table": applied["checkpoint_table"] + suffix,
              "dynamodb_state_table": applied.get("state_table", "e2a-state") + suffix}
    recorder = Recorder()
    b = bindings_from_profile(overrides=config)
    print(f"profile {b.profile.name}, queue {task_queue}")
    try:
        use_each_binding(b, task_queue)
    except Exception as error:                      # an AccessDenied or a missing resource, by name
        print(f"::error::A binding does not work: {type(error).__name__}: {error}")
        return 1
    if args.role:
        refused = refused_for(args.role, set(recorder.calls), applied["region"])
        if refused:
            print("::error::The role may not: " + "; ".join(refused))
            return 1
        print(f"  the role may make all {len(recorder.calls)} calls")
    return 0


if __name__ == "__main__":
    sys.exit(main())
