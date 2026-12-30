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

run "a_cross_region_id_gives_the_right_to_the_model_itself" {
  command = plan
  variables {
    model_ids = ["global.xai.grok-4.7", "us.xai.grok-4.6"]
  }
  assert {
    condition = toset(local.model_arns) == toset([
      "arn:aws:bedrock:*::foundation-model/xai.grok-4.7",
      "arn:aws:bedrock:us-east-1:123456789012:inference-profile/global.xai.grok-4.7",
      "arn:aws:bedrock:*::foundation-model/xai.grok-4.6",
      "arn:aws:bedrock:us-east-1:123456789012:inference-profile/us.xai.grok-4.6",
      "arn:aws:bedrock:us-east-1:123456789012:project/default",
    ])
    error_message = "the role needs the model, the inference profile and, for Grok, the default project"
  }
}

run "other_models_get_no_right_to_the_default_project" {
  command = plan
  assert {
    condition     = !anytrue([for a in local.model_arns : endswith(a, ":project/default")])
    error_message = "only Grok is called through the project"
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

run "without_a_suffix_every_name_stays_as_it_was" {
  command = plan
  assert {
    condition     = output.DYNAMODB_IDEMPOTENCY_TABLE == "e2a-idempotency" && output.DYNAMODB_CHECKPOINT_TABLE == "e2a-checkpoints" && output.DYNAMODB_STATE_TABLE == "e2a-state" && output.TASK_QUEUE == "e2a-tasks"
    error_message = "another name would replace the tables and lose their data"
  }
}

run "a_suffix_keeps_a_second_tenant_apart" {
  command = plan
  variables {
    name_suffix = "-acme"
  }
  assert {
    condition     = output.DYNAMODB_IDEMPOTENCY_TABLE == "e2a-idempotency-acme" && output.DYNAMODB_CHECKPOINT_TABLE == "e2a-checkpoints-acme" && output.DYNAMODB_STATE_TABLE == "e2a-state-acme"
    error_message = "each table must have the suffix"
  }
  assert {
    condition     = output.TASK_QUEUE == "e2a-tasks-acme" && aws_sqs_queue.parked.name == "e2a-tasks-acme-dlq" && aws_cloudwatch_metric_alarm.parked.alarm_name == "e2a-tasks-acme-parked-messages"
    error_message = "the queue, its parked messages and the alarm must have the suffix"
  }
}

run "a_suffix_is_part_of_a_name" {
  command = plan
  variables {
    name_suffix = "/acme"
  }
  expect_failures = [var.name_suffix]
}

run "the_reranker_is_one_model" {
  command = plan
  assert {
    condition     = one([for s in data.aws_iam_policy_document.tier2.statement : s.resources if s.sid == "InvokeRerankModel"]) == toset(["arn:aws:bedrock:us-east-1::foundation-model/cohere.rerank-v3-5:0"])
    error_message = "reranking needs InvokeModel on the reranker, and on no other model"
  }
}

run "the_default_reads_the_prompts_of_this_account" {
  command = plan
  assert {
    condition     = one([for s in data.aws_iam_policy_document.tier2.statement : s.resources if s.sid == "Prompts"]) == toset(["arn:aws:bedrock:us-east-1:123456789012:prompt/*"])
    error_message = "without prompt_arns the prompt registry must keep working"
  }
}

run "named_prompts_are_the_only_ones" {
  command = plan
  variables {
    prompt_arns = ["arn:aws:bedrock:us-east-1:123456789012:prompt/ABCDEFGHIJ"]
  }
  assert {
    condition     = one([for s in data.aws_iam_policy_document.tier2.statement : s.resources if s.sid == "Prompts"]) == toset(["arn:aws:bedrock:us-east-1:123456789012:prompt/ABCDEFGHIJ", "arn:aws:bedrock:us-east-1:123456789012:prompt/ABCDEFGHIJ:*"])
    error_message = "the role may read the named prompts and their versions only"
  }
}

run "a_prompt_is_named_not_matched" {
  command = plan
  variables {
    prompt_arns = ["arn:aws:bedrock:us-east-1:123456789012:prompt/*"]
  }
  expect_failures = [var.prompt_arns]
}
