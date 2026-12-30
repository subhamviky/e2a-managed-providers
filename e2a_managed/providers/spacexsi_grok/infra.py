"""The landing zone for Grok in Microsoft Foundry: the shared Azure module with an xAI deployment."""
from e2a import resolve_config

from ...clouds.azure.services import AzureInfraProvisioner


class FoundryGrokInfraProvisioner(AzureInfraProvisioner):
    def _define_iam_governance_framework(self, compute, data_meta, config=None, **kwargs):
        rights = super()._define_iam_governance_framework(compute, data_meta, config, **kwargs)
        # "Cognitive Services OpenAI User" covers OpenAI models only
        return {**rights, "tier2": [r for r in rights["tier2"] if r != "Cognitive Services OpenAI User"]}

    def _tfvars(self, manifest, config):
        model = resolve_config("grok_foundry_model", config) or resolve_config("model_id", config)
        return {**super()._tfvars(manifest, config), "chat_model": model, "chat_model_format": "xAI",
                "chat_model_version": "1"}
