# Managed-AI substrate for E2A services on AWS, shared by the anthropic_* and meta_llama_aws
# profiles and grok_bedrock. Values come from AWSInfraProvisioner (<tenant>.auto.tfvars.json). Applied by CI
# with GitHub OIDC; tested offline with `terraform test` against a mock provider.
terraform {
  required_version = ">= 1.7"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }

  # Remote state: deploy-aws.yml adds the rest with -backend-config. The storage and the way to move
  # a local state are in docs/TERRAFORM_STATE.md; `terraform init -backend=false` is enough for tests.
  backend "s3" {
    encrypt = true
  }
}

provider "aws" {
  region = var.region
}

locals {
  name = "e2a-${var.tenant_id}"
  tags = { "e2a:tenant" = var.tenant_id, "e2a:tenancy" = var.tenancy_model, "e2a:tier" = var.availability_tier }
  # A version of a prompt is a resource of its own, <prompt ARN>:<version>.
  prompt_arns = length(var.prompt_arns) > 0 ? flatten([for p in var.prompt_arns : [p, "${p}:*"]]) : [
    "arn:aws:bedrock:${var.region}:${data.aws_caller_identity.this.account_id}:prompt/*",
  ]
  # Bedrock model ARNs the Tier-2 role may invoke: foundation models and cross-region profiles.
  # The prefix of a cross-region profile (us. eu. apac. global.) is not part of the model's own id. A global
  # profile also calls the ARN without a region, which the * covers.
  model_arns = concat(flatten([for m in var.model_ids : [
    "arn:aws:bedrock:*::foundation-model/${replace(m, "/^(us|eu|apac|global)\\./", "")}",
    "arn:aws:bedrock:${var.region}:${data.aws_caller_identity.this.account_id}:inference-profile/${m}",
    ]]), anytrue([for m in var.model_ids : can(regex("^((us|global)\\.)?xai\\.", m))]) ? [
    # Grok through the OpenAI-compatible endpoint also needs the account's default project.
    "arn:aws:bedrock:${var.region}:${data.aws_caller_identity.this.account_id}:project/default",
  ] : [])
}

# name_suffix keeps the tenants of one account apart. With the default "" every name stays as it was: a table
# with another name is a new, empty table.
locals {
  tables = {
    idempotency = "${var.idempotency_table}${var.name_suffix}"
    checkpoints = "${var.checkpoint_table}${var.name_suffix}"
    state       = "${var.state_table}${var.name_suffix}"
  }
  task_queue = "${var.task_queue}${var.name_suffix}"
}

data "aws_caller_identity" "this" {}

# ---- E2A state (e2a-adapters' DynamoDB stores, bound by its "aws" profile): idempotency claims,
# approval checkpoints, and versioned rows and leases; one item per key under pk/sk, every change
# one conditional write
resource "aws_dynamodb_table" "state" {
  for_each     = local.tables
  name         = each.value
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "pk"
  range_key    = "sk"

  attribute {
    name = "pk"
    type = "S"
  }

  attribute {
    name = "sk"
    type = "S"
  }

  ttl {
    attribute_name = "ttl" # garbage collection only; correctness uses expires_at in the record
    enabled        = true
  }

  point_in_time_recovery {
    enabled = true
  }

  server_side_encryption {
    enabled = true
  }

  tags = local.tags
}

# ---- Messages (e2a-adapters' SQSBroker): the task queue and its parked messages. The name <queue>-dlq
# is the broker's rule (sqs_dead_letter_suffix).
resource "aws_sqs_queue" "parked" {
  name                      = "${local.task_queue}-dlq"
  message_retention_seconds = 1209600 # 14 days; the time in the task queue counts too
  sqs_managed_sse_enabled   = true
  tags                      = local.tags
}

resource "aws_sqs_queue" "tasks" {
  name                       = local.task_queue
  visibility_timeout_seconds = 300 # E2A's claim on a message (idempotency_lease_seconds)
  sqs_managed_sse_enabled    = true
  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.parked.arn
    maxReceiveCount     = var.dlq_max_receives
  })
  tags = local.tags
}

resource "aws_cloudwatch_metric_alarm" "parked" {
  alarm_name          = "${local.task_queue}-parked-messages"
  alarm_description   = "Messages of ${local.task_queue} could not be processed and wait in ${local.task_queue}-dlq."
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  dimensions          = { QueueName = aws_sqs_queue.parked.name }
  statistic           = "Maximum"
  comparison_operator = "GreaterThanThreshold"
  threshold           = 0
  period              = 300
  evaluation_periods  = 1
  treat_missing_data  = "notBreaching"
  alarm_actions       = var.alarm_topic_arns
  tags                = local.tags
}

# ---- Tool credentials (e2a-adapters' SecretsManagerCredentialProvider): only looked up here, so that the
# role can name each one. The secret and its value are yours, and are never part of this state.
data "aws_secretsmanager_secret" "tool" {
  for_each = toset(var.tool_secrets)
  arn      = startswith(each.value, "arn:") ? each.value : null
  name     = startswith(each.value, "arn:") ? null : each.value
}

# ---- Bedrock Guardrails: prompt attacks and harmful content blocked, PII masked or blocked
resource "aws_bedrock_guardrail" "input" {
  name                      = "${local.name}-input"
  blocked_input_messaging   = "This request was blocked by the platform's safety policy."
  blocked_outputs_messaging = "The response was blocked by the platform's safety policy."
  description               = "E2A ingress guardrail (BedrockGuardrailStage)"

  content_policy_config {
    dynamic "filters_config" {
      for_each = ["HATE", "INSULTS", "SEXUAL", "VIOLENCE", "MISCONDUCT"]
      content {
        type            = filters_config.value
        input_strength  = "HIGH"
        output_strength = "HIGH"
      }
    }
    filters_config {
      type            = "PROMPT_ATTACK"
      input_strength  = "HIGH"
      output_strength = "NONE"
    }
  }

  sensitive_information_policy_config {
    pii_entities_config {
      type   = "EMAIL"
      action = "ANONYMIZE"
    }
    pii_entities_config {
      type   = "CREDIT_DEBIT_CARD_NUMBER"
      action = "BLOCK"
    }
    pii_entities_config {
      type   = "US_SOCIAL_SECURITY_NUMBER"
      action = "BLOCK"
    }
  }

  tags = local.tags
}

resource "aws_bedrock_guardrail_version" "input" {
  guardrail_arn = aws_bedrock_guardrail.input.guardrail_arn
  description   = "released by CI"
}

# ---- Tier-2 role (orchestration + agents): model, guardrail, rerank, retrieval, state,
# the task queue and the named secrets only
data "aws_iam_policy_document" "tier2_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com", "ecs-tasks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "tier2" {
  name               = "${local.name}-tier2"
  assume_role_policy = data.aws_iam_policy_document.tier2_assume.json
  tags               = local.tags
}

data "aws_iam_policy_document" "tier2" {
  statement {
    sid       = "InvokeApprovedModels"
    actions   = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
    resources = concat(local.model_arns, ["arn:aws:bedrock:*::foundation-model/${var.embedding_model_id}"])
  }
  statement {
    sid       = "Guardrail"
    actions   = ["bedrock:ApplyGuardrail"]
    resources = [aws_bedrock_guardrail.input.guardrail_arn]
  }
  statement {
    sid       = "Rerank"
    actions   = ["bedrock:Rerank"]
    resources = ["*"] # AWS knows no resource for this action; the model is limited by InvokeModel, which the call needs too
  }
  statement {
    sid       = "InvokeRerankModel"
    actions   = ["bedrock:InvokeModel"]
    resources = [startswith(var.rerank_model_id, "arn:") ? var.rerank_model_id : "arn:aws:bedrock:${var.region}::foundation-model/${var.rerank_model_id}"]
  }
  statement {
    sid       = "Vectors"
    actions   = ["s3vectors:QueryVectors", "s3vectors:GetVectors", "s3vectors:PutVectors", "s3vectors:DeleteVectors", "s3vectors:ListVectors"]
    resources = ["arn:aws:s3vectors:${var.region}:${data.aws_caller_identity.this.account_id}:bucket/${local.name}-vectors/index/${var.vector_index_name}"]
  }
  statement {
    sid       = "State"
    actions   = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem"] # rows can be deleted
    resources = [for t in aws_dynamodb_table.state : t.arn]
  }
  statement {
    sid       = "Outbox"
    actions   = ["dynamodb:Query"] # the outbox reads its waiting records in order; no other store does
    resources = [aws_dynamodb_table.state["state"].arn]
  }
  statement {
    sid       = "Tasks"
    actions   = ["sqs:GetQueueUrl", "sqs:SendMessage", "sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:ChangeMessageVisibility"]
    resources = [aws_sqs_queue.tasks.arn]
  }
  statement {
    sid       = "ParkedMessages"
    actions   = ["sqs:GetQueueUrl", "sqs:SendMessage", "sqs:ReceiveMessage", "sqs:DeleteMessage"]
    resources = [aws_sqs_queue.parked.arn]
  }
  dynamic "statement" {
    for_each = length(var.tool_secrets) > 0 ? [1] : []
    content {
      sid       = "ToolSecrets"
      actions   = ["secretsmanager:GetSecretValue"]
      resources = [for s in data.aws_secretsmanager_secret.tool : s.arn]
    }
  }
  statement {
    sid       = "Prompts"
    actions   = ["bedrock:GetPrompt"]
    resources = local.prompt_arns
  }
}

resource "aws_iam_role_policy" "tier2" {
  name   = "managed-ai"
  role   = aws_iam_role.tier2.id
  policy = data.aws_iam_policy_document.tier2.json
}

resource "aws_cloudwatch_log_group" "otel" {
  name              = "/e2a/${var.tenant_id}/otel"
  retention_in_days = 30
  tags              = local.tags
}

resource "aws_ecr_repository" "images" {
  for_each             = toset(["e2a-orchestration-engine", "e2a-rag-retrieval-worker", "e2a-mcp-server-worker"])
  name                 = "${local.name}/${each.value}"
  image_tag_mutability = "IMMUTABLE"
  image_scanning_configuration {
    scan_on_push = true
  }
  tags = local.tags
}
