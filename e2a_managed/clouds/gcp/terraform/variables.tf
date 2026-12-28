variable "tenant_id" {
  type = string
}

variable "tenancy_model" {
  type    = string
  default = "POOL"
  validation {
    condition     = contains(["POOL", "SILO"], var.tenancy_model)
    error_message = "tenancy_model must be POOL or SILO."
  }
}

variable "availability_tier" {
  type    = string
  default = "STANDARD"
}

variable "project_id" {
  type = string
}

variable "region" {
  type    = string
  default = "us-central1"
}

variable "vector_index_name" {
  type    = string
  default = "e2a-knowledge"
}

variable "embedding_dimensions" {
  type    = number
  default = 768
}

variable "dlq_max_receives" {
  type        = number
  description = "Deliveries (5 to 100) before Pub/Sub itself parks a message. Keep it above consumer_max_deliveries (5): E2A parks a message with the reason, Pub/Sub without."
  default     = 10
  validation {
    condition     = var.dlq_max_receives >= 5 && var.dlq_max_receives <= 100
    error_message = "Pub/Sub takes 5 to 100 deliveries."
  }
}

variable "tool_secrets" {
  type        = list(string)
  description = "Existing Secret Manager secrets that the tools read (E2A_SECRET_HEADERS): the name of a secret of this project, or projects/<project>/secrets/<name>, also with /versions/<version>."
  default     = []
  validation {
    condition     = alltrue([for s in var.tool_secrets : can(regex("^(projects/[^/*]+/secrets/)?[A-Za-z0-9_-]+(/versions/[^/*]+)?$", s))])
    error_message = "tool_secrets names each secret; it takes no pattern."
  }
}
