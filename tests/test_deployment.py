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


def create_landing_zone(suffix=""):
    db, sqs = boto3.client("dynamodb", region_name="us-east-1"), boto3.client("sqs", region_name="us-east-1")
    for name in TABLES:
        db.create_table(TableName=name + suffix, BillingMode="PAY_PER_REQUEST",
                        KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
                        AttributeDefinitions=[{"AttributeName": k, "AttributeType": "S"} for k in ("pk", "sk")])
    for name in (f"tasks{suffix}", f"tasks{suffix}-dlq"):
        sqs.create_queue(QueueName=name)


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
        create_landing_zone()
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


@pytest.mark.parametrize("profile", ["anthropic_bedrock", "anthropic_claude_platform_aws", "ogx_aws", "grok_bedrock"])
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


# ------------------------------------------------------------------ EMP-059, EMP-061, EMP-068: through the workflows
def variables_of(cloud):
    """{name: the text of its block} of the Terraform variables."""
    text = (ROOT / f"e2a_managed/clouds/{cloud}/terraform/variables.tf").read_text()
    return dict(re.findall(r'(?ms)^variable "(\w+)" {\n(.*?)^}$', text))


def provision(profile, out_dir, tenancy="POOL"):
    """The manifest, and the variables file as the workflow writes it."""
    b = bindings_from_profile(profile)
    manifest = type(b.infra_provisioner)(b.config(), out_dir=out_dir).provision_landing_zone(
        "acme", tenancy, "HIGH", config=b.profile.config)
    assert manifest["status"] == "PROVISIONED", manifest.get("error_trace")
    return manifest["topology_maps"], json.loads((out_dir / "acme.auto.tfvars.json").read_text())


def test_deploy_aws_passes_the_optional_variables():
    _, step = steps("aws")
    terraform = step["Terraform"]["env"]
    assert terraform["TF_VAR_name_suffix"] == step[
        "Use each infrastructure binding once, and ask IAM whether the Tier-2 role may do the same"]["env"]["NAME_SUFFIX"] \
        == "${{ inputs.name_suffix }}"
    assert terraform["TF_VAR_prompt_arns"] == "${{ vars.PROMPT_ARNS || '[]' }}"
    assert step["Landing-zone variables from the profile"]["env"]["RERANK_MODEL_ID"] == "${{ vars.RERANK_MODEL_ID }}"
    assert {n.removeprefix("TF_VAR_") for n in terraform if n.startswith("TF_VAR_")} <= set(variables_of("aws"))
    workflow = yaml.safe_load((ROOT / ".github/workflows/deploy-aws.yml").read_text())
    assert workflow[True]["workflow_dispatch"]["inputs"]["name_suffix"]["default"] == ""      # YAML reads "on" as true


@pytest.mark.parametrize("change, code", [
    ('  # aws_dynamodb_table.state["state"] must be replaced', 1),
    ('  # aws_dynamodb_table.state["idempotency"] will be destroyed', 1),
    ('  # aws_dynamodb_table.state["state"] will be updated in-place', 0),
    ('  # aws_dynamodb_table.state["state"] will be created', 0),
    ('  # aws_bedrock_guardrail_version.input must be replaced', 0)])
def test_a_run_with_another_suffix_never_deletes_tables(change, code, tmp_path):
    _, step = steps("aws")
    (tmp_path / "terraform").write_text(f"#!/bin/sh\necho \"ran $1\"\n[ \"$1\" != show ] || echo '{change}'\n")
    (tmp_path / "terraform").chmod(0o755)
    env = {**dict.fromkeys(STATE["aws"][1], "x"), "TENANT": "acme"}
    done, said = run_script(step["Terraform"]["run"], env, f"{tmp_path}:")
    assert done == code and ("ran apply" in said) is (code == 0)
    assert ("::error::Nothing was deployed" in said and change.strip() in said) is (code == 1)


@pytest.mark.parametrize("in_file", [False, True], ids=["option", "variables file"])
def test_the_check_uses_the_names_with_the_suffix(in_file, account, monkeypatch):
    create_landing_zone("-b")                                    # beside the first tenant's
    calls = set()
    monkeypatch.setattr(check, "refused_for", lambda role, seen, region: calls.update(seen) or [])
    if in_file:
        account.write_text(json.dumps({**json.loads(account.read_text()), "name_suffix": "-b"}))
    option = [] if in_file else ["--name-suffix=-b"]
    assert check.main(["--variables", str(account), *option, "--role", "arn:aws:iam::123456789012:role/r"]) == 0
    assert {name for _, name in calls} == {"claims-b", "checkpoints-b", "rows-b", "tasks-b", "tasks-b-dlq", SECRET}


@pytest.mark.parametrize("profile", ["anthropic_bedrock", "anthropic_claude_platform_aws", "ogx_aws", "grok_bedrock"])
def test_the_role_gets_the_reranker_of_the_service(profile, monkeypatch, tmp_path):
    default = re.search(r'default\s+= "([^"]+)"', variables_of("aws")["rerank_model_id"]).group(1)
    assert provision(profile, tmp_path)[1].get("rerank_model_id", default) == default
    monkeypatch.setenv("RERANK_MODEL_ID", "")                    # an unset repository variable
    assert provision(profile, tmp_path)[1].get("rerank_model_id", default) == default
    monkeypatch.setenv("RERANK_MODEL_ID", "amazon.rerank-v1:0")
    assert provision(profile, tmp_path)[1]["rerank_model_id"] == "amazon.rerank-v1:0"


def test_deploy_gcp_gives_the_right_to_read_the_secrets_of_the_service(monkeypatch, tmp_path):
    for cloud in ("aws", "gcp"):
        assert steps(cloud)[1]["Landing-zone variables from the profile"]["env"]["E2A_SECRET_HEADERS"] \
            == "${{ vars.E2A_SECRET_HEADERS }}"
    monkeypatch.setenv("E2A_SECRET_HEADERS", json.dumps([
        {"target": "https://b.example", "secret": "projects/other/secrets/b/versions/3"},
        {"target": "https://a.example", "secret": "a"}, {"target": "https://a.example/v2", "secret": "a"}]))
    written = provision("google_vertex", tmp_path)[1]
    assert written["tool_secrets"] == ["a", "projects/other/secrets/b/versions/3"]
    pattern = re.search(r'regex\("([^"]+)"', variables_of("gcp")["tool_secrets"]).group(1)
    assert not re.search(pattern, "projects/other/secrets/b")     # the service cannot read it without a version
    assert all(re.search(pattern, s) for s in written["tool_secrets"])
    monkeypatch.setenv("E2A_SECRET_HEADERS", "")                 # an unset repository variable
    assert provision("google_vertex", tmp_path)[1]["tool_secrets"] == []


def test_azure_needs_no_names_because_the_vault_holds_only_the_tools_secrets():
    module = (ROOT / "e2a_managed/clouds/azure/terraform/main.tf").read_text()
    assert re.search(r'secrets\s+= { scope = azurerm_key_vault.tools.id, role = "Key Vault Secrets User" }', module)
    assert "tool_secrets" not in variables_of("azure")


@pytest.mark.parametrize("tenancy", ["POOL", "SILO"])
@pytest.mark.parametrize("profile, cloud", [("google_vertex", "gcp"), ("openai_azure", "azure"), ("grok_azure", "azure"),
                                            ("grok_api", "gcp"), ("grok_vertex", "gcp")])
def test_the_manifest_names_the_queue_its_reader_and_the_deliveries_of_the_module(profile, cloud, tenancy, tmp_path):
    from e2a import resolve_config
    maps, written = provision(profile, tmp_path, tenancy)
    module, declared = (ROOT / f"e2a_managed/clouds/{cloud}/terraform/main.tf").read_text(), variables_of(cloud)
    data, rights = maps["data_perimeter"], maps["iam_governance"]
    assert set(written) <= set(declared)
    deliveries = int(re.search(r"default\s+= (\d+)", declared["dlq_max_receives"]).group(1))
    assert data["dlq_max_receives"] == written["dlq_max_receives"] == deliveries
    assert deliveries > resolve_config("consumer_max_deliveries", {}) + 1
    if cloud == "gcp":
        names = re.search(r"(?m)^  queues = {(.+)}$", module).group(1).replace("${local.name}", "e2a-acme")
        assert dict(re.findall(r'(tasks|parked) = "([^"]+)"', names)) == {
            "tasks": data["pubsub_task_queue"], "parked": data["pubsub_parked_messages"]}
        for tier in ("tier2", "tier4"):
            block = re.search(rf'(?s)"google_project_iam_member" "{tier}" {{(.*?)\n}}', module).group(1)
            assert set(rights[f"{tier}_role"].split(",")) == set(re.findall(r'"(roles/[^"]+)"', block))
        assert set(rights["tier2_queue_role"].split(",")) == set(re.findall(r'"(roles/pubsub[^"]+)"', module))
        assert rights["tier2_secret_role"] in module
    else:
        assert data["task_queue"] == written["task_queue"] and f'"{data["task_queue"]}"' in declared["task_queue"]
        block = re.search(r'(?s)"azurerm_role_assignment" "tier2" {(.*?)\n}', module).group(1)
        openai, other = re.search(r'local.openai_only \? ("[^"]+") : ("[^"]+")', block).groups()
        block = re.sub(r'local.openai_only \? "[^"]+" : "[^"]+"', openai if profile == "openai_azure" else other, block)
        assert {r.split(" (")[0] for r in rights["tier2"]} - {"Cosmos DB Built-in Data Contributor"} \
            == set(re.findall(r'role = "([^"]+)"', block))
        assert rights["tier4"] == ["Search Index Data Contributor"]
