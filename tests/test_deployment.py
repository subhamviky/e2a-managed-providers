"""Deployment: Terraform's remote state (EMP-047), and the AWS landing zone against what the bindings of its
profile really call (EMP-048). No account: moto, and the workflows' own scripts run with a stand-in terraform."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import boto3
import pytest
import yaml
from e2a.config import E2A_CONFIG
from e2a_adapters.gcp import PubSubBroker
from moto import mock_aws

from e2a_managed import bindings_from_profile
from e2a_managed.clouds.aws.bedrock import BedrockReranker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "examples"))
import aws_bindings_check as check  # noqa: E402

AWS_TF = (ROOT / "e2a_managed/clouds/aws/terraform/main.tf").read_text()
STATE = {
    "aws": ("s3", ["TF_STATE_BUCKET", "TF_STATE_REGION", "TF_STATE_LOCK_TABLE"],
            ["bucket=x", "key=e2a-managed-providers/aws/acme.tfstate", "region=x", "dynamodb_table=x"]),
    "gcp": ("gcs", ["TF_STATE_BUCKET"], ["bucket=x", "prefix=e2a-managed-providers/gcp/acme"]),
    "azure": ("azurerm", ["TF_STATE_STORAGE_ACCOUNT", "TF_STATE_CONTAINER"],
              ["storage_account_name=x", "container_name=x", "key=e2a-managed-providers/azure/acme.tfstate"]),
}


# ------------------------------------------------------------------ EMP-047
def steps(cloud):
    text = (ROOT / f".github/workflows/deploy-{cloud}.yml").read_text()
    job = yaml.safe_load(text)["jobs"]["deploy"]
    return job, {s["name"]: s for s in job["steps"] if "name" in s}


def run_script(script, env, path=""):
    done = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", script], capture_output=True, text=True,
                          env={"PATH": path + os.environ["PATH"], **env})
    return done.returncode, done.stdout + done.stderr


@pytest.mark.parametrize("cloud", STATE)
def test_the_state_is_remote_and_its_place_comes_from_the_repository_variables(cloud, tmp_path):
    backend, names, wanted = STATE[cloud]
    module = (ROOT / f"e2a_managed/clouds/{cloud}/terraform/main.tf").read_text()
    assert re.search(rf'(?m)^  backend "{backend}" {{', module)
    job, step = steps(cloud)
    terraform = step["Terraform"]
    assert all(terraform["env"][name] == f"${{{{ vars.{name} }}}}" for name in names)
    assert job["concurrency"] == f"deploy-{cloud}-${{{{ inputs.tenant }}}}"

    (tmp_path / "terraform").write_text('#!/bin/sh\nfor a in "$@"; do echo "$a"; done\n')
    (tmp_path / "terraform").chmod(0o755)
    code, said = run_script(terraform["run"], {**dict.fromkeys(names, "x"), "TENANT": "acme"}, f"{tmp_path}:")
    assert code == 0
    assert re.findall(r"-backend-config=(.+)", said) == wanted
    assert said.index("init") < said.index("\nplan") < said.index("\napply")


@pytest.mark.parametrize("cloud", STATE)
def test_a_deployment_without_a_place_for_the_state_stops_and_names_what_is_missing(cloud):
    _, names, _ = STATE[cloud]
    job, step = steps(cloud)
    guard = step["Terraform's state has a place outside this runner"]
    assert job["steps"].index(guard) == 1                                 # before any login
    everything = {**dict.fromkeys(names, "x"), "TENANT": "acme"}
    assert run_script(guard["run"], everything) == (0, "")
    for name in names:
        code, said = run_script(guard["run"], {**everything, name: ""})
        assert code == 1 and said.strip().endswith(f": {name}")
    for tenant in ("", "../other", "a b", "Acme", "$(id)"):
        assert run_script(guard["run"], {**everything, "TENANT": tenant})[0] == 1


def test_the_deployment_uses_the_terraform_version_that_the_tests_use():
    ci = re.search(r"terraform_version: (\S+)", (ROOT / ".github/workflows/ci.yml").read_text()).group(1)
    for cloud in STATE:
        text = (ROOT / f".github/workflows/deploy-{cloud}.yml").read_text()
        assert re.findall(r"terraform_version: (\S+)", text) == [ci]


# ------------------------------------------------------------------ EMP-048
def statements():
    """{sid: (actions, resources as written)} of the Tier-2 role."""
    document = re.search(r'(?ms)^data "aws_iam_policy_document" "tier2" {\n(.*?)^}$', AWS_TF).group(1)
    found = re.findall(r'sid\s+= "(\w+)"\n\s+actions\s+= \[([^\]]*)\].*\n\s+resources = (.+)\n', document)
    assert len(found) == document.count("sid ")
    return {sid: (set(re.findall(r'"([^"]+)"', actions)), resources) for sid, actions, resources in found}


TABLES = {"claims", "checkpoints", "rows"}
SECRET = "partner-api-token"
# what each resource expression of the policy means for the names in this test
MEANS = {
    "[for t in aws_dynamodb_table.state : t.arn]": TABLES,
    '[aws_dynamodb_table.state["state"].arn]': {"rows"},
    "[aws_sqs_queue.tasks.arn]": {"tasks"},
    "[aws_sqs_queue.parked.arn]": {"tasks-dlq"},
    "[for s in data.aws_secretsmanager_secret.tool : s.arn]": {SECRET},
}


def allowed():
    return {(action, name) for actions, resources in statements().values() for name in MEANS.get(resources, ())
            for action in actions}


@pytest.fixture
def account(monkeypatch, tmp_path):
    """The tables, the queues and the secret of the landing zone, in moto."""
    monkeypatch.setenv("E2A_PROVIDER_PROFILE", "anthropic_bedrock")
    monkeypatch.setenv("E2A_SECRET_HEADERS", json.dumps([{"target": "https://api.example", "secret": SECRET}]))
    monkeypatch.setattr(boto3, "DEFAULT_SESSION", None)
    variables = tmp_path / "acme.auto.tfvars.json"
    variables.write_text(json.dumps({"region": "us-east-1", "idempotency_table": "claims", "checkpoint_table": "checkpoints",
                                     "state_table": "rows", "task_queue": "tasks"}))
    with mock_aws():
        db, sqs = boto3.client("dynamodb", region_name="us-east-1"), boto3.client("sqs", region_name="us-east-1")
        for name in TABLES:
            db.create_table(TableName=name, BillingMode="PAY_PER_REQUEST",
                            KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
                            AttributeDefinitions=[{"AttributeName": k, "AttributeType": "S"} for k in ("pk", "sk")])
        for name in ("tasks", "tasks-dlq"):
            sqs.create_queue(QueueName=name)
        boto3.client("secretsmanager", region_name="us-east-1").create_secret(Name=SECRET, SecretString="not-a-real-token")
        yield variables


def test_the_role_may_do_what_each_binding_does_and_no_more(account, monkeypatch, capsys):
    calls = set()
    monkeypatch.setattr(check, "refused_for", lambda role, seen, region: calls.update(seen) or [])
    assert check.main(["--variables", str(account), "--role", "arn:aws:iam::123456789012:role/e2a-acme-tier2"]) == 0
    said = capsys.readouterr().out
    for binding in ("idempotency_store", "checkpoint_store", "transactional_store", "lease", "outbox_store",
                    "message_broker", "credential_provider"):
        assert f"{binding}: ok" in said
    assert "not-a-real-token" not in said
    assert calls <= allowed(), f"refused in AWS: {sorted(calls - allowed())}"
    unused = {c for c in allowed() - calls if not c[0].startswith("dynamodb:") or c[0] == "dynamodb:Query"}
    assert not unused, f"rights that no binding uses: {sorted(unused)}"


def test_the_new_rights_name_their_resources():
    for sid in ("State", "Outbox", "Tasks", "ParkedMessages", "ToolSecrets"):
        actions, resources = statements()[sid]
        assert "*" not in resources and not any("*" in a for a in actions)
        assert resources in MEANS


# ------------------------------------------------------------------ EMP-059, EMP-060, EMP-068
@pytest.mark.parametrize("cloud, wanted", [
    ("gcp", {"FIRESTORE_DATABASE"}),
    ("azure", {"COSMOS_ENDPOINT", "COSMOS_DATABASE", "COSMOS_CONTAINER", "SERVICEBUS_NAMESPACE", "KEYVAULT_URL"})])
def test_the_outputs_are_the_settings_of_the_cloud_profile(cloud, wanted):
    folder = ROOT / f"e2a_managed/clouds/{cloud}/terraform"
    outputs = set(re.findall(r'(?m)^output "(\w+)"', (folder / "outputs.tf").read_text()))
    known = {key.env for key in E2A_CONFIG.values()}
    assert wanted <= outputs & known and "TASK_QUEUE" in outputs


def test_the_parked_messages_are_where_the_pubsub_broker_looks():
    module = (ROOT / "e2a_managed/clouds/gcp/terraform/main.tf").read_text()
    name = dict(re.findall(r'(tasks|parked) = "([^"]+)"', re.search(r"(?m)^  queues = {(.+)}$", module).group(1)))
    assert name["parked"] == name["tasks"] + PubSubBroker.from_config({"gcp_project": "p"}).suffix


def test_the_role_may_call_the_reranker_that_the_profile_binds():
    variables = (ROOT / "e2a_managed/clouds/aws/terraform/variables.tf").read_text()
    default = re.search(r'variable "rerank_model_id" {.*?default\s+= "([^"]+)"', variables, re.S).group(1)
    assert default == BedrockReranker.default_model
    assert [sid for sid, (_, resources) in statements().items() if resources.startswith('["*"]')] == ["Rerank"]


def test_the_check_names_a_missing_queue(account, capsys):
    sqs = boto3.client("sqs", region_name="us-east-1")
    sqs.delete_queue(QueueUrl=sqs.get_queue_url(QueueName="tasks-dlq")["QueueUrl"])
    assert check.main(["--variables", str(account)]) == 1
    assert "::error::A binding does not work" in capsys.readouterr().out


def test_the_check_leaves_a_message_of_somebody_else_alone(account, capsys):
    sqs = boto3.client("sqs", region_name="us-east-1")
    url = sqs.get_queue_url(QueueName="tasks")["QueueUrl"]
    sqs.send_message(QueueUrl=url, MessageBody='{"order": 1}')
    assert check.main(["--variables", str(account)]) == 1
    assert "not from this check" in capsys.readouterr().out
    left = [m["Body"] for _ in range(3) for m in sqs.receive_message(QueueUrl=url, MaxNumberOfMessages=10).get("Messages", [])]
    assert '{"order": 1}' in left


def test_the_check_says_which_calls_the_role_may_not_make(monkeypatch):
    asked = []

    class Client:
        def describe_secret(self, SecretId):
            return {"ARN": f"arn:aws:secretsmanager:eu-west-1:123456789012:secret:{SecretId}-AbCdEf"}

        def simulate_principal_policy(self, PolicySourceArn, ActionNames, ResourceArns):
            asked.append((ActionNames[0], ResourceArns[0]))
            return {"EvaluationResults": [{"EvalDecision": "implicitDeny" if "Query" in ActionNames[0] else "allowed"}]}

    monkeypatch.setattr(check.boto3, "client", lambda *a, **k: Client())
    refused = check.refused_for("arn:aws:iam::123456789012:role/r", {
        ("dynamodb:Query", "rows"), ("sqs:SendMessage", "tasks"), ("secretsmanager:GetSecretValue", SECRET)}, "eu-west-1")
    assert refused == ["dynamodb:Query on rows"]
    assert asked == [("dynamodb:Query", "arn:aws:dynamodb:eu-west-1:123456789012:table/rows"),
                     ("secretsmanager:GetSecretValue", f"arn:aws:secretsmanager:eu-west-1:123456789012:secret:{SECRET}-AbCdEf"),
                     ("sqs:SendMessage", "arn:aws:sqs:eu-west-1:123456789012:tasks")]


@pytest.mark.parametrize("profile", ["anthropic_bedrock", "anthropic_claude_platform_aws", "ogx_aws"])
def test_the_provisioner_names_the_queue_and_the_secrets_of_the_profile(profile, monkeypatch, tmp_path):
    monkeypatch.setenv("E2A_SECRET_HEADERS", json.dumps([
        {"target": "https://b.example", "secret": "b"}, {"target": "https://a.example", "secret": "a"},
        {"target": "https://a.example/v2", "secret": "a"}]))
    b = bindings_from_profile(profile)
    type(b.infra_provisioner)(b.config(), out_dir=tmp_path).provision_landing_zone("acme", "SILO", "HIGH", config=b.profile.config)
    written = json.loads((tmp_path / "acme.auto.tfvars.json").read_text())
    assert written["task_queue"] == "e2a-tasks-acme" and written["tool_secrets"] == ["a", "b"]
    declared = re.findall(r'(?m)^variable "(\w+)"', (ROOT / "e2a_managed/clouds/aws/terraform/variables.tf").read_text())
    assert set(written) <= set(declared)
    # E2A parks a message with its reason after consumer_max_deliveries; SQS alone would lose the reason
    from e2a import resolve_config
    assert written["dlq_max_receives"] > resolve_config("consumer_max_deliveries", {}) + 1
    monkeypatch.setenv("E2A_SECRET_HEADERS", "")                 # an unset repository variable
    type(b.infra_provisioner)(b.config(), out_dir=tmp_path).provision_landing_zone("acme", "POOL", "HIGH", config=b.profile.config)
    assert json.loads((tmp_path / "acme.auto.tfvars.json").read_text())["tool_secrets"] == []
