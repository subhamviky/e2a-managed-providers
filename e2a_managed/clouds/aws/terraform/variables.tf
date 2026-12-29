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

variable "rerank_model_id" {
  type        = string
  description = "The reranker that the services may call: the value of RERANK_MODEL_ID, a model id or an ARN."
  default     = "cohere.rerank-v3-5:0"
  validation {
    condition     = trimspace(var.rerank_model_id) != "" && !strcontains(var.rerank_model_id, "*")
    error_message = "rerank_model_id names one model; it takes no pattern."
  }
}

variable "prompt_arns" {
  type        = list(string)
  description = "The Bedrock prompts that the services may read, by ARN without a version; every version of them is included. Empty: all prompts of this account in this region."
  default     = []
  validation {
    condition     = alltrue([for p in var.prompt_arns : can(regex("^arn:[a-z-]+:bedrock:[a-z0-9-]+:[0-9]{12}:prompt/[A-Za-z0-9]+$", p))])
    error_message = "prompt_arns takes ARNs such as arn:aws:bedrock:us-east-1:123456789012:prompt/ABCDEFGHIJ, without a version or a pattern."
  }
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

variable "name_suffix" {
  type        = string
  description = "Added to the names of the tables and the queues, such as -acme, so that a second tenant fits in the same account and region. The outputs have the full names. Setting or changing it for a landing zone that exists replaces its tables, and their data is lost."
  default     = ""
  validation {
    condition     = can(regex("^[A-Za-z0-9_-]*$", var.name_suffix))
    error_message = "name_suffix may have letters, digits, hyphens and underscores only."
  }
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
