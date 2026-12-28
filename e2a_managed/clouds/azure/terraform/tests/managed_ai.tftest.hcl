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
