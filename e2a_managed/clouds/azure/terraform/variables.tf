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

variable "location" {
  type    = string
  default = "eastus2"
}

variable "zone_redundant" {
  type    = bool
  default = false
}

variable "chat_deployment" {
  type        = string
  description = "Deployment name = the profile's model_id."
  default     = "gpt-5"
}

variable "chat_model" {
  type    = string
  default = "gpt-5"
}

variable "chat_model_format" {
  type        = string
  description = "The vendor of the chat model as Azure names it: OpenAI, or xAI for Grok (grok_azure sets it)."
  default     = "OpenAI"
  validation {
    condition     = contains(["OpenAI", "xAI"], var.chat_model_format)
    error_message = "chat_model_format must be OpenAI or xAI."
  }
}

variable "chat_model_version" {
  type    = string
  default = "2025-08-07"
}

variable "chat_capacity_k_tpm" {
  type    = number
  default = 100
}

variable "embedding_deployment" {
  type    = string
  default = "text-embedding-3-large"
}

variable "search_index" {
  type    = string
  default = "e2a-knowledge"
}

variable "task_queue" {
  type        = string
  description = "Name of the Service Bus queue for tasks, in the tenant's own namespace."
  default     = "e2a-tasks"
}

variable "dlq_max_receives" {
  type        = number
  description = "Deliveries before Service Bus itself parks a message. Keep it above consumer_max_deliveries (5): E2A parks a message with its own reason, Service Bus with MaxDeliveryCountExceeded."
  default     = 10
}
