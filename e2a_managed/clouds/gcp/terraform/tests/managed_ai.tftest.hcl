mock_provider "google" {
  mock_data "google_project" {
    defaults = { number = "123456789012" }
  }
}

variables {
  tenant_id  = "acme"
  project_id = "e2a-test"
}

run "vector_search_streams_and_matches_the_embedding_size" {
  command = plan
  assert {
    condition     = google_vertex_ai_index.knowledge.index_update_method == "STREAM_UPDATE" && google_vertex_ai_index.knowledge.metadata[0].config[0].dimensions == 768
    error_message = "streaming index sized to the profile's embedding_dimensions is required"
  }
}

run "tier2_can_use_vertex_and_model_armor" {
  command = plan
  assert {
    condition     = contains(keys(google_project_iam_member.tier2), "roles/aiplatform.user") && contains(keys(google_project_iam_member.tier2), "roles/modelarmor.user")
    error_message = "tier 2 needs Vertex AI and Model Armor"
  }
}

run "the_broker_finds_its_queue_and_the_parked_messages" {
  command = plan
  assert {
    condition     = output.TASK_QUEUE == "e2a-acme-tasks" && google_pubsub_topic.queue["tasks"].name == output.TASK_QUEUE && google_pubsub_topic.queue["parked"].name == "${output.TASK_QUEUE}-dlq" && google_pubsub_subscription.parked.name == "${output.TASK_QUEUE}-dlq"
    error_message = "the topic and the subscription have one name, and the parked messages are in <name>-dlq"
  }
  assert {
    condition     = google_pubsub_subscription.tasks.dead_letter_policy[0].max_delivery_attempts == 10 && google_pubsub_subscription.tasks.expiration_policy[0].ttl == "" && google_pubsub_subscription.parked.expiration_policy[0].ttl == ""
    error_message = "a message is parked after 10 deliveries, and no subscription may expire"
  }
  assert {
    condition     = contains(keys(google_project_service.apis), "pubsub.googleapis.com") && contains(keys(google_project_service.apis), "secretmanager.googleapis.com")
    error_message = "the APIs must be on"
  }
}

run "the_queue_rights_are_on_the_queue_only" {
  command = plan
  assert {
    condition     = alltrue([for m in google_pubsub_topic_iam_member.tier2 : m.role == "roles/pubsub.publisher"]) && alltrue([for m in google_pubsub_subscription_iam_member.tier2 : m.role == "roles/pubsub.subscriber"]) && length(google_pubsub_topic_iam_member.tier2) == 2 && length(google_pubsub_subscription_iam_member.tier2) == 2
    error_message = "tier 2 publishes to and receives from the tasks and the parked messages"
  }
  assert {
    condition     = !anytrue([for role in concat(keys(google_project_iam_member.tier2), keys(google_project_iam_member.tier4)) : startswith(role, "roles/pubsub.") || startswith(role, "roles/secretmanager.")])
    error_message = "no right on every queue or secret of the project"
  }
  assert {
    condition     = google_pubsub_topic_iam_member.agent.topic == "e2a-acme-tasks-dlq" && google_pubsub_subscription_iam_member.agent.subscription == "e2a-acme-tasks" && google_pubsub_topic_iam_member.agent.member == "serviceAccount:service-123456789012@gcp-sa-pubsub.iam.gserviceaccount.com"
    error_message = "without these rights of Pub/Sub's own account no message is ever parked by itself"
  }
}

run "only_the_named_secrets_can_be_read" {
  command = plan
  variables {
    tool_secrets = ["partner-api-token", "projects/other/secrets/shared/versions/3"]
  }
  assert {
    condition     = toset(keys(google_secret_manager_secret_iam_member.tool)) == toset(["projects/e2a-test/secrets/partner-api-token", "projects/other/secrets/shared"]) && alltrue([for m in google_secret_manager_secret_iam_member.tool : m.role == "roles/secretmanager.secretAccessor"])
    error_message = "the credential provider reads the named secrets"
  }
  assert {
    condition     = toset([for m in google_secret_manager_secret_iam_member.tool : "${m.project}:${m.secret_id}"]) == toset(["e2a-test:partner-api-token", "other:shared"])
    error_message = "the right is in the secret's own project"
  }
}

run "no_right_on_secrets_when_no_tool_needs_one" {
  command = plan
  assert {
    condition     = length(google_secret_manager_secret_iam_member.tool) == 0
    error_message = "without tool_secrets the account must not read any secret"
  }
}

run "a_secret_is_named_not_matched" {
  command = plan
  variables {
    tool_secrets = ["partner-*"]
  }
  expect_failures = [var.tool_secrets]
}

run "a_long_name_has_a_version" {
  command = plan
  variables {
    tool_secrets = ["projects/other/secrets/shared"]
  }
  expect_failures = [var.tool_secrets]
}

run "a_short_name_has_none" {
  command = plan
  variables {
    tool_secrets = ["partner-api-token/versions/3"]
  }
  expect_failures = [var.tool_secrets]
}
