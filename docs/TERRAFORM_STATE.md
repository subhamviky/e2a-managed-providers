# Terraform's state, and what a deployment needs

The workflows `deploy-aws`, `deploy-gcp` and `deploy-azure` are switched off until the repository variable `E2A_DEPLOY_ENABLED` is `true`. **They have never run in a real cloud account.** What is tested, without an account: the scripts of the workflows, and Terraform's plan against mock providers.

Terraform remembers in its state what it has created. Each run is on a new machine, so the state must be somewhere else, or the second run tries to create everything again. The workflows keep it in a storage of yours. They do not create that storage: without the variables below they stop, name what is missing and change nothing.

| Workflow | Repository or environment variables | Lock | One state per tenant |
|---|---|---|---|
| `deploy-aws` | `TF_STATE_BUCKET`, `TF_STATE_REGION`, `TF_STATE_LOCK_TABLE` | a DynamoDB table | `e2a-managed-providers/aws/<tenant>.tfstate` |
| `deploy-gcp` | `TF_STATE_BUCKET` | built in | `e2a-managed-providers/gcp/<tenant>/default.tfstate` |
| `deploy-azure` | `TF_STATE_STORAGE_ACCOUNT`, `TF_STATE_CONTAINER` | built in | `e2a-managed-providers/azure/<tenant>.tfstate` |

The three AWS profiles of one tenant share a state, because their resources have the same names. AWS uses a DynamoDB table because these modules are tested with Terraform 1.9.8, and S3 locks without a table only from 1.10. The workflows install the same 1.9.8.

**One tenant per AWS account and region.** `deploy-aws` uses the tenancy `POOL`, in which the tables and the queue have the
same names for every tenant, but each tenant has a state of its own. A second tenant in the same account and region
therefore fails on the names that exist already, unless it has a suffix.

For the second tenant set the input `name_suffix` of `deploy-aws`, such as `-acme`, in every run of that tenant. If you
run Terraform yourself, set `TF_VAR_name_suffix=-acme`. The tables, the queue, its `-dlq` and the alarm then end with it. The outputs `DYNAMODB_IDEMPOTENCY_TABLE`,
`DYNAMODB_CHECKPOINT_TABLE`, `DYNAMODB_STATE_TABLE` and `TASK_QUEUE` have the full names: give them to the service.
`examples/aws_bindings_check.py` needs the suffix too (`--name-suffix=-acme`); the workflow passes it. **Never set or
change it for a landing zone that exists: Terraform replaces its tables, and their data is lost.** `deploy-aws` stops
before the apply when the plan deletes a table; your own run does not. Without a suffix, every name is as before. With the tenancy `SILO`, the variables file already has the tenant in the
names of the queue and of two tables, but not of the state table: set `state_table` too, and not `name_suffix`.

`providers/ogx/terraform` has no workflow and no remote state. Its `main.tf` has an example in a comment, with a key of its
own, `e2a-managed-providers/aws-ogx/<tenant>.tfstate`. The identity that applies it needs the same rights on that path.

## Create the storage, once

**A state can contain secrets as plain text.** Keep the storage private and versioned, and let only the deployment identity and the few people who repair deployments read it. All three clouds encrypt it by default.

```bash
# AWS. The deployment role needs, for the state: s3:ListBucket on the bucket, s3:GetObject and s3:PutObject on
# e2a-managed-providers/aws/*, and dynamodb:DescribeTable, GetItem, PutItem and DeleteItem on the lock table.
aws s3api create-bucket --bucket "$BUCKET" --region "$REGION" --create-bucket-configuration LocationConstraint="$REGION"   # us-east-1: without the last option
aws s3api put-bucket-versioning --bucket "$BUCKET" --versioning-configuration Status=Enabled
aws s3api put-public-access-block --bucket "$BUCKET" --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
aws dynamodb create-table --region "$REGION" --table-name "$LOCK_TABLE" --billing-mode PAY_PER_REQUEST \
  --attribute-definitions AttributeName=LockID,AttributeType=S --key-schema AttributeName=LockID,KeyType=HASH

# Google Cloud. The deployment account needs roles/storage.objectUser on this bucket.
gcloud storage buckets create "gs://$BUCKET" --location="$REGION" --uniform-bucket-level-access --public-access-prevention
gcloud storage buckets update "gs://$BUCKET" --versioning

# Azure. The deployment identity needs "Storage Blob Data Contributor" on this container.
az storage account create --name "$ACCOUNT" --resource-group "$GROUP" --location "$REGION" --sku Standard_LRS --allow-blob-public-access false --allow-shared-key-access false --min-tls-version TLS1_2
az storage account blob-service-properties update --account-name "$ACCOUNT" --resource-group "$GROUP" --enable-versioning true
az storage container create --name tfstate --account-name "$ACCOUNT" --auth-mode login
```

## Move a state that you already have

If you applied a module from your own machine, do this in the module's folder, where `terraform.tfstate` is, before the first run of the workflow. Keep the local file until `terraform plan` shows no change, then delete it.

```bash
terraform init -migrate-state -backend-config="bucket=$BUCKET" -backend-config="key=e2a-managed-providers/aws/$TENANT.tfstate" -backend-config="region=$REGION" -backend-config="dynamodb_table=$LOCK_TABLE"   # AWS
terraform init -migrate-state -backend-config="bucket=$BUCKET" -backend-config="prefix=e2a-managed-providers/gcp/$TENANT"   # Google Cloud
terraform init -migrate-state -backend-config="storage_account_name=$ACCOUNT" -backend-config="container_name=tfstate" -backend-config="key=e2a-managed-providers/azure/$TENANT.tfstate"   # Azure
```

If an earlier run of a workflow created resources, their state is lost. Import them (`terraform import`) or delete them first.

`terraform init -backend=false`, `validate` and `test` need no storage. For a trial with a local state, put a block `terraform { backend "local" {} }`, on three lines, in a file `backend_override.tf` in the module, and do not commit it.

## The reranker and the prompts on AWS

- **Reranker.** The Tier-2 role may call one, `cohere.rerank-v3-5:0`. If the service has another `RERANK_MODEL_ID`, give the repository variable of that name the same value: `deploy-aws` passes it as `rerank_model_id`. AWS offers no resource for `bedrock:Rerank`, so that action has `*`; `bedrock:InvokeModel` on the model, which the call needs too, is the limit.
- **Prompts.** Without the variable `prompt_arns` the role reads every Bedrock prompt of the account in its region, as before. Name the prompts, by ARN without a version, to limit it to those and their versions, for example `["arn:aws:bedrock:us-east-1:123456789012:prompt/ABCDEFGHIJ"]` in the repository variable `PROMPT_ARNS`, or in `TF_VAR_prompt_arns` if you run Terraform yourself.

## The task queue and the tool secrets on AWS

- **Queue.** The landing zone creates `e2a-tasks` (with `-<tenant>` for a SILO tenant) for the profile's message broker, and `<queue>-dlq` for messages that could not be processed. Give the queue name, the output `TASK_QUEUE`, to your consumer. E2A parks a message with the reason after `consumer_max_deliveries` (5) deliveries. SQS parks it without a reason after 10, for a consumer that crashes.
- **Alarm.** One parked message raises the CloudWatch alarm `<queue>-parked-messages`. Set the variable `ALARM_TOPIC_ARNS` to a list of SNS topics, such as `["arn:aws:sns:eu-west-1:123456789012:oncall"]`, to be told. Without it the alarm is only shown in CloudWatch.
- **Secrets.** Create each tool secret yourself, before the deployment. The variable `E2A_SECRET_HEADERS`, with the same value as in the service, names them by name or ARN, and the Tier-2 role may read exactly those. A secret that does not exist stops the plan. A secret with its own KMS key also needs `kms:Decrypt` on that key, which is not included.
- **Deployment role.** Compared with before, it must also manage SQS queues and CloudWatch alarms, and call `secretsmanager:DescribeSecret`.
- **Check.** With the input `check_bindings`, the workflow uses each store, the queue and the secrets once, and asks IAM whether the Tier-2 role may make the same calls. The deployment role needs data rights on the tables, queues and secrets for it, and `iam:SimulatePrincipalPolicy`. Run it before a consumer reads the queue.

## The task queue and the tool secrets on Google Cloud

- **Queue.** The landing zone creates the topic and the subscription `e2a-<tenant>-tasks`, both with the name in the output `TASK_QUEUE`: publish to it and receive from it. `e2a-<tenant>-tasks-dlq`, again a topic and a subscription, takes the messages that could not be processed. E2A parks a message with the reason after 5 deliveries, Pub/Sub without a reason after about 10. For that, Pub/Sub's own service account gets the right to publish to the `-dlq` topic and to read the task subscription.
- **Secrets.** Create each tool secret yourself. The repository variable `E2A_SECRET_HEADERS`, with the same value as in the service, names them, and the Tier-2 service account may read exactly those. Write the name of a secret of this project (its latest version is read), or `projects/<project>/secrets/<name>/versions/<version>`, for example with `versions/latest`. The long form without a version is refused, because the service cannot read it. For a secret of another project the deployment account needs the right to change its IAM policy there. `deploy-gcp` passes them as `tool_secrets`. A secret that does not exist stops the apply.
- **Deployment account.** Compared with before, it must also manage Pub/Sub topics and subscriptions with their IAM policies, the IAM policies of the named secrets, and read the project (`resourcemanager.projects.get`).

## The task queue and the tool secrets on Azure

- **Queue.** The landing zone creates the Service Bus namespace `sb-e2a-<tenant>` (Standard, which has a monthly base price; no keys) with the queue `e2a-tasks`. Give the outputs `SERVICEBUS_NAMESPACE` and `TASK_QUEUE` to the service. Messages that could not be processed are in the queue's own dead-letter subqueue: E2A parks after 5 deliveries, Service Bus after 10.
- **Secrets.** The landing zone creates an empty Key Vault; the output `KEYVAULT_URL` is its address. The Tier-2 identity may read every secret in it, so put only the secrets of this tenant's tools there. You need the role "Key Vault Secrets Officer" on the vault to add them. The name is `kv-e2a-<tenant>`, or, for a tenant of more than 17 characters, `kv-e2a-` and a hash, because a vault name has 24 characters at most. **Purge protection is off.** Whoever may purge vaults can remove a deleted vault and its secrets for good before the retention time ends. Switching it on (`purge_protection_enabled = true`) is your choice: Azure never lets you switch it off again, and a deleted vault then keeps its name until that time is over.
- **Network.** Both can be reached from public networks, with an Entra login only. Private endpoints are not part of this module.
- **Deployment identity.** Compared with before, it must also manage Service Bus and Key Vault, and assign roles on both.

Neither cloud has an alarm on parked messages here, unlike AWS. In all three clouds the Tier-2 identity has these rights, not Tier 1 or Tier 4. **None of this has run in a real cloud account:** it is validated against the providers' schemas and planned with mock providers, which does not show whether the cloud accepts a name or a right.
