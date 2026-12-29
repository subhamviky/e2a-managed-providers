# Managed-AI substrate for E2A services on Google Cloud (google_vertex profile): APIs,
# one service account per tier, Vertex AI Vector Search (streaming, hybrid-capable),
# Firestore for E2A state, Pub/Sub for tasks, and IAM. Gemini and the Ranking API need no resources, only
# the APIs and roles. Model Armor is in extensions/ (recent resource type).
terraform {
  required_version = ">= 1.7"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
  }

  # Remote state: deploy-gcp.yml adds the rest with -backend-config. The storage and the way to move
  # a local state are in docs/TERRAFORM_STATE.md; `terraform init -backend=false` is enough for tests.
  backend "gcs" {}
}

provider "google" {
  project = var.project_id
  region  = var.region
}

locals {
  name = "e2a-${var.tenant_id}"
  apis = ["aiplatform.googleapis.com", "discoveryengine.googleapis.com", "modelarmor.googleapis.com",
    "firestore.googleapis.com", "run.googleapis.com", "cloudtrace.googleapis.com", "logging.googleapis.com",
  "pubsub.googleapis.com", "secretmanager.googleapis.com"]
}

resource "google_project_service" "apis" {
  for_each           = toset(local.apis)
  service            = each.value
  disable_on_destroy = false
}

resource "google_service_account" "tier" {
  for_each     = toset(["tier1", "tier2", "tier4"])
  account_id   = "${local.name}-${each.value}"
  display_name = "E2A ${each.value} (${var.tenant_id})"
}

resource "google_project_iam_member" "tier2" {
  for_each = toset(["roles/aiplatform.user", "roles/modelarmor.user", "roles/discoveryengine.viewer",
  "roles/datastore.user", "roles/cloudtrace.agent", "roles/logging.logWriter"])
  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.tier["tier2"].email}"
}

resource "google_project_iam_member" "tier4" {
  for_each = toset(["roles/aiplatform.user", "roles/datastore.user"])
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.tier["tier4"].email}"
}

# ---- Vertex AI Vector Search: streaming updates, tree-AH, cosine (dense; sparse added per datapoint)
resource "google_vertex_ai_index" "knowledge" {
  display_name        = "${local.name}-${var.vector_index_name}"
  region              = var.region
  index_update_method = "STREAM_UPDATE"
  metadata {
    config {
      dimensions                  = var.embedding_dimensions
      approximate_neighbors_count = 50
      distance_measure_type       = "COSINE_DISTANCE"
      feature_norm_type           = "UNIT_L2_NORM"
      algorithm_config {
        tree_ah_config {
          leaf_node_embedding_count = 1000
        }
      }
    }
  }
  depends_on = [google_project_service.apis]
}

resource "google_vertex_ai_index_endpoint" "knowledge" {
  display_name            = "${local.name}-endpoint"
  region                  = var.region
  public_endpoint_enabled = true
}

resource "google_vertex_ai_index_endpoint_deployed_index" "knowledge" {
  index_endpoint    = google_vertex_ai_index_endpoint.knowledge.id
  index             = google_vertex_ai_index.knowledge.id
  deployed_index_id = replace("${local.name}_knowledge", "-", "_")
}

# ---- Firestore (native mode): E2A claims and checkpoints
resource "google_firestore_database" "state" {
  name        = var.tenancy_model == "SILO" ? "${local.name}-state" : "(default)"
  location_id = var.region
  type        = "FIRESTORE_NATIVE"
  depends_on  = [google_project_service.apis]
}

# e2a-adapters' Firestore stores set a "ttl" timestamp on claims: garbage collection only,
# correctness uses their own expiry fields.
resource "google_firestore_field" "ttl" {
  for_each   = toset(["e2a"]) # e2a-adapters' "gcp" profile keeps every E2A record in one collection
  database   = google_firestore_database.state.name
  collection = each.value
  field      = "ttl"
  ttl_config {}
}

# ---- Messages (e2a-adapters' PubSubBroker): one name for the topic, to which it publishes, and for the
# subscription, from which it receives. <subscription>-dlq, for the topic and the subscription of the parked
# messages, is the broker's rule (pubsub_dead_letter_suffix).
data "google_project" "this" {
  project_id = var.project_id
}

locals {
  queues = { tasks = "${local.name}-tasks", parked = "${local.name}-tasks-dlq" }
  # Pub/Sub's own account, which moves a message to the parked ones after the last delivery
  pubsub_agent = "serviceAccount:service-${data.google_project.this.number}@gcp-sa-pubsub.iam.gserviceaccount.com"
}

resource "google_pubsub_topic" "queue" {
  for_each   = local.queues
  name       = each.value
  depends_on = [google_project_service.apis]
}

resource "google_pubsub_subscription" "tasks" {
  name                 = local.queues.tasks
  topic                = google_pubsub_topic.queue["tasks"].id
  ack_deadline_seconds = 300 # E2A's claim on a message (idempotency_lease_seconds)
  dead_letter_policy {
    dead_letter_topic     = google_pubsub_topic.queue["parked"].id
    max_delivery_attempts = var.dlq_max_receives
  }
  expiration_policy {
    ttl = "" # never; the default deletes a subscription that nobody used for 31 days
  }
}

resource "google_pubsub_subscription" "parked" {
  name                       = local.queues.parked
  topic                      = google_pubsub_topic.queue["parked"].id
  message_retention_duration = "1209600s" # 14 days
  expiration_policy {
    ttl = ""
  }
}

resource "google_pubsub_topic_iam_member" "tier2" {
  for_each = local.queues
  topic    = google_pubsub_topic.queue[each.key].name
  role     = "roles/pubsub.publisher"
  member   = "serviceAccount:${google_service_account.tier["tier2"].email}"
}

resource "google_pubsub_subscription_iam_member" "tier2" {
  for_each     = { tasks = google_pubsub_subscription.tasks.name, parked = google_pubsub_subscription.parked.name }
  subscription = each.value
  role         = "roles/pubsub.subscriber"
  member       = "serviceAccount:${google_service_account.tier["tier2"].email}"
}

resource "google_pubsub_topic_iam_member" "agent" {
  topic  = google_pubsub_topic.queue["parked"].name
  role   = "roles/pubsub.publisher"
  member = local.pubsub_agent
}

resource "google_pubsub_subscription_iam_member" "agent" {
  subscription = google_pubsub_subscription.tasks.name
  role         = "roles/pubsub.subscriber"
  member       = local.pubsub_agent
}

# ---- Tool credentials (e2a-adapters' SecretManagerCredentialProvider): the right to read each named secret.
# The secret and its value are yours, and are never part of this state.
resource "google_secret_manager_secret_iam_member" "tool" {
  for_each  = toset([for s in var.tool_secrets : startswith(s, "projects/") ? replace(s, "/\\/versions\\/.*$/", "") : "projects/${var.project_id}/secrets/${s}"])
  project   = split("/", each.value)[1] # of the secret: with another one, each apply would replace the right
  secret_id = split("/", each.value)[3]
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.tier["tier2"].email}"
}
