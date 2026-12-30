output "AZURE_OPENAI_ENDPOINT" {
  value = local.openai_only ? azurerm_cognitive_account.openai.endpoint : "https://${azurerm_cognitive_account.openai.custom_subdomain_name}.services.ai.azure.com/"
}

output "AZURE_SEARCH_ENDPOINT" {
  value = "https://${azurerm_search_service.this.name}.search.windows.net"
}

output "AZURE_CONTENT_SAFETY_ENDPOINT" {
  value = azurerm_cognitive_account.content_safety.endpoint
}

output "COSMOS_ENDPOINT" {
  value = azurerm_cosmosdb_account.state.endpoint
}

output "APPLICATIONINSIGHTS_CONNECTION_STRING" {
  value     = azurerm_application_insights.this.connection_string
  sensitive = true
}

output "COSMOS_DATABASE" {
  value = azurerm_cosmosdb_sql_database.e2a.name
}

output "COSMOS_CONTAINER" {
  value = azurerm_cosmosdb_sql_container.state["e2a"].name
}

output "SERVICEBUS_NAMESPACE" {
  value = "${azurerm_servicebus_namespace.this.name}.servicebus.windows.net"
}

output "KEYVAULT_URL" {
  value = "https://${azurerm_key_vault.tools.name}.vault.azure.net"
}

# not a profile variable: the queue name that the application gives to the message broker
output "TASK_QUEUE" {
  value = azurerm_servicebus_queue.tasks.name
}
