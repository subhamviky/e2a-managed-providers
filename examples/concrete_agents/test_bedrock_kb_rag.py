import unittest
from examples.concrete_agents.agents import AgentError
from examples.concrete_agents.bedrock_kb_rag import retrieve, OfflineBedrockClient

class Client:
    def __init__(self, rows):
        self.rows = rows
        self.kwargs = None
    def retrieve(self, **kwargs):
        self.kwargs = kwargs
        return {"retrievalResults": self.rows}

def row(tenant="alpha", active=True):
    return {"content": {"text": "Carrier approval is mandatory."},
            "metadata": {"tenant_id": tenant, "active": active,
                         "document_id": "DOC-1", "version": 2}}

class BedrockKBTests(unittest.TestCase):
    def call(self, client):
        return retrieve(question="carrier approval", tenant="alpha",
                        knowledge_base_id="KB-TEST", client=client, top_k=3)

    def test_managed_request_filter_and_evidence(self):
        client = Client([row()])
        result = self.call(client)
        self.assertEqual(result["status"], "evidence_ready")
        filt = client.kwargs["retrievalConfiguration"]["vectorSearchConfiguration"]["filter"]
        self.assertEqual(filt, {"equals": {"key": "tenant_id", "value": "alpha"}})

    def test_cross_tenant_response_rejected(self):
        with self.assertRaises(AgentError):
            self.call(Client([row("beta")]))

    def test_inactive_policy_excluded(self):
        self.assertEqual(self.call(Client([row(active=False)]))["status"],
                         "insufficient_evidence")

    def test_no_hit(self):
        self.assertEqual(self.call(Client([]))["evidence"], [])

    def test_result_budget(self):
        with self.assertRaises(AgentError):
            self.call(Client([row()] * 4))

    def test_offline_fixture(self):
        self.assertEqual(self.call(OfflineBedrockClient())["evidence"][0]["id"],
                         "KB-POL-01")

if __name__ == "__main__":
    unittest.main()
