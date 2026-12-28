variable "tenant_id" {
  type        = string
  description = "Tenant the landing zone serves."
}

variable "tenancy_model" {
  type        = string
  description = "POOL (shared tables, namespace filters) or SILO."
  default     = "POOL"
  validation {
    condition     = contains(["POOL", "SILO"], var.tenancy_model)
    error_message = "tenancy_model must be POOL or SILO."
  }
}

variable "availability_tier" {
  type    = string
  default = "STANDARD"
}

variable "region" {
  type    = string
  default = "us-east-1"
}

variable "az_count" {
  type    = number
  default = 1
}

variable "model_ids" {
  type        = list(string)
  description = "Bedrock model / inference-profile ids the services may invoke (profile model_id, fallback)."
  default     = ["anthropic.claude-opus-5-5"]
}

variable "embedding_model_id" {
  type    = string
  default = "amazon.titan-embed-text-v2:0"
}

variable "vector_index_name" {
  type    = string
  default = "e2a-knowledge"
}

variable "idempotency_table" {
  type    = string
  default = "e2a-idempotency"
}

variable "checkpoint_table" {
  type    = string
  default = "e2a-checkpoints"
}

variable "state_table" {
  description = "versioned rows and leases (DYNAMODB_STATE_TABLE of e2a-adapters' aws profile)"
  type        = string
  default     = "e2a-state"
}

variable "task_queue" {
  type        = string
  description = "Name of the SQS queue for tasks. Messages that cannot be processed go to <name>-dlq."
  default     = "e2a-tasks"
}

variable "dlq_max_receives" {
  type        = number
  description = "Deliveries before SQS itself parks a message. Keep it above consumer_max_deliveries (5): E2A parks a message with the reason, SQS without."
  default     = 10
}

variable "alarm_topic_arns" {
  type        = list(string)
  description = "SNS topics that hear of parked messages (none: the alarm is only shown in CloudWatch)."
  default     = []
}

variable "tool_secrets" {
  type        = list(string)
  description = "Existing Secrets Manager secrets, by name or ARN, that the tools read (E2A_SECRET_HEADERS). A missing one stops the plan."
  default     = []
  validation {
    condition     = alltrue([for s in var.tool_secrets : trimspace(s) != "" && !strcontains(s, "*")])
    error_message = "tool_secrets names each secret; it takes no pattern."
  }
}
