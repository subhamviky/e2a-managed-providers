mock_provider "azurerm" {
  mock_data "azurerm_client_config" {
    defaults = { tenant_id = "00000000-0000-0000-0000-000000000001" }
  }
}

variables {
  tenant_id = "acme"
}

run "keys_are_disabled_everywhere" {
  command = plan
  assert {
    condition = (azurerm_cognitive_account.openai.local_auth_enabled == false
      && azurerm_cognitive_account.content_safety.local_auth_enabled == false
      && azurerm_search_service.this.local_authentication_enabled == false
      && azurerm_servicebus_namespace.this.local_auth_enabled == false
      && azurerm_key_vault.tools.rbac_authorization_enabled == true
    && azurerm_cosmosdb_account.state.local_authentication_disabled == true)
    error_message = "Entra ID only: no service may accept keys"
  }
}

run "openai_stays_as_it_was" {
  command = plan
  assert {
    condition     = azurerm_cognitive_account.openai.kind == "OpenAI" && azurerm_cognitive_deployment.chat.model[0].format == "OpenAI" && azurerm_role_assignment.tier2["openai"].role_definition_name == "Cognitive Services OpenAI User"
    error_message = "the default is an Azure OpenAI account with an OpenAI model"
  }
}

run "grok_gets_a_foundry_resource" {
  command = plan
  variables {
    chat_deployment    = "grok-4.7"
    chat_model         = "grok-4.7"
    chat_model_format  = "xAI"
    chat_model_version = "1"
  }
  assert {
    condition     = azurerm_cognitive_account.openai.kind == "AIServices" && azurerm_cognitive_deployment.chat.model[0].format == "xAI" && azurerm_cognitive_deployment.embedding.model[0].format == "OpenAI"
    error_message = "a Grok deployment needs an account of kind AIServices; the embeddings stay OpenAI's"
  }
  assert {
    condition     = azurerm_role_assignment.tier2["openai"].role_definition_name == "Cognitive Services User" && azurerm_cognitive_account.openai.local_auth_enabled == false
    error_message = "the OpenAI role covers no Grok model, and no key is accepted"
  }
  assert {
    condition     = output.AZURE_OPENAI_ENDPOINT == "https://oai-e2a-acme.services.ai.azure.com/"
    error_message = "Microsoft documents the services.ai.azure.com host for Grok"
  }
}

run "semantic_ranker_and_state_containers" {
  command = plan
  assert {
    condition     = azurerm_search_service.this.semantic_search_sku == "standard" && length(azurerm_cosmosdb_sql_container.state) == 1
    error_message = "hybrid+semantic search and both E2A containers are required"
  }
}

run "the_broker_and_the_secrets_have_their_settings" {
  command = plan
  assert {
    condition     = output.SERVICEBUS_NAMESPACE == "sb-e2a-acme.servicebus.windows.net" && output.KEYVAULT_URL == "https://kv-e2a-acme.vault.azure.net" && output.TASK_QUEUE == "e2a-tasks"
    error_message = "the outputs are the values of the azure profile's variables"
  }
  assert {
    condition     = azurerm_servicebus_queue.tasks.lock_duration == "PT5M" && azurerm_servicebus_queue.tasks.max_delivery_count == 10
    error_message = "the lock is as long as E2A's claim, and E2A parks a message before Service Bus does"
  }
}

run "tier2_uses_the_queue_and_reads_the_secrets_and_no_more" {
  command = plan
  assert {
    condition     = toset([for r in azurerm_role_assignment.tier2 : r.role_definition_name if strcontains(r.role_definition_name, "Service Bus") || strcontains(r.role_definition_name, "Key Vault")]) == toset(["Azure Service Bus Data Sender", "Azure Service Bus Data Receiver", "Key Vault Secrets User"])
    error_message = "tier 2 sends, receives and reads secrets; it owns neither the queue nor the vault"
  }
}

run "a_long_tenant_still_gets_a_vault" {
  command = plan
  variables {
    tenant_id = "a-tenant-with-a-long-name"
  }
  assert {
    condition     = can(regex("^kv-e2a-[0-9a-f]{12}$", azurerm_key_vault.tools.name))
    error_message = "a vault name has 24 characters at most"
  }
}
