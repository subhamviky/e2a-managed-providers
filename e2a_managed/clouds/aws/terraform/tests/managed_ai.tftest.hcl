# Offline: `terraform test` with a mock AWS provider. No account, no network.
mock_provider "aws" {
  mock_data "aws_caller_identity" {
    defaults = { account_id = "123456789012" }
  }
  mock_data "aws_iam_policy_document" {
    defaults = { json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}" }
  }
}

variables {
  tenant_id = "acme"
  model_ids = ["anthropic.claude-opus-5-5", "anthropic.claude-opus-4-8"]
}

run "guardrail_blocks_prompt_attacks" {
  command = plan
  assert {
    condition     = contains([for f in aws_bedrock_guardrail.input.content_policy_config[0].filters_config : f.type], "PROMPT_ATTACK")
    error_message = "the ingress guardrail must filter prompt attacks"
  }
}

run "state_tables_are_conditional_write_ready" {
  command = plan
  assert {
    condition     = aws_dynamodb_table.state["idempotency"].hash_key == "pk" && aws_dynamodb_table.state["idempotency"].range_key == "sk" && aws_dynamodb_table.state["checkpoints"].range_key == "sk" && aws_dynamodb_table.state["checkpoints"].billing_mode == "PAY_PER_REQUEST" && aws_dynamodb_table.state["state"].range_key == "sk"
    error_message = "E2A stores need pk-keyed on-demand tables"
  }
}

run "tenancy_model_is_validated" {
  command = plan
  variables {
    tenancy_model = "SHARED"
  }
  expect_failures = [var.tenancy_model]
}

run "outbox_broker_and_secrets_have_their_rights" {
  command = plan
  variables {
    tool_secrets = ["partner-api-token"]
  }
  assert {
    condition     = contains(flatten([for s in data.aws_iam_policy_document.tier2.statement : s.actions if s.sid == "Outbox"]), "dynamodb:Query")
    error_message = "the outbox reads its waiting records with Query"
  }
  assert {
    condition     = alltrue([for a in ["sqs:GetQueueUrl", "sqs:SendMessage", "sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:ChangeMessageVisibility"] : contains(flatten([for s in data.aws_iam_policy_document.tier2.statement : s.actions if s.sid == "Tasks"]), a)])
    error_message = "the message broker sends, receives, deletes and delays tasks"
  }
  assert {
    condition     = contains(flatten([for s in data.aws_iam_policy_document.tier2.statement : s.actions if s.sid == "ToolSecrets"]), "secretsmanager:GetSecretValue")
    error_message = "the credential provider reads the named secrets"
  }
}

run "no_right_on_secrets_when_no_tool_needs_one" {
  command = plan
  assert {
    condition     = !contains([for s in data.aws_iam_policy_document.tier2.statement : s.sid], "ToolSecrets")
    error_message = "without tool_secrets the role must not read any secret"
  }
}

run "parked_messages_raise_an_alarm" {
  command = plan
  assert {
    condition     = aws_sqs_queue.tasks.name == "e2a-tasks" && aws_sqs_queue.parked.name == "e2a-tasks-dlq" && aws_sqs_queue.parked.message_retention_seconds == 1209600
    error_message = "the broker looks for the parked messages of e2a-tasks in e2a-tasks-dlq"
  }
  assert {
    condition     = aws_cloudwatch_metric_alarm.parked.dimensions["QueueName"] == "e2a-tasks-dlq" && aws_cloudwatch_metric_alarm.parked.threshold == 0 && aws_cloudwatch_metric_alarm.parked.comparison_operator == "GreaterThanThreshold"
    error_message = "one parked message must raise the alarm"
  }
}

run "a_secret_is_named_not_matched" {
  command = plan
  variables {
    tool_secrets = ["partner-*"]
  }
  expect_failures = [var.tool_secrets]
}
