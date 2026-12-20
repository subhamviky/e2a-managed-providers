import json
import threading
import unittest
from http.server import ThreadingHTTPServer
from examples.concrete_agents.agents import AgentError
from examples.concrete_agents.remote_delegation import create_handler, delegate, TASKS

class RemoteDelegationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), create_handler("test-token"))
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.endpoint = "http://127.0.0.1:" + str(cls.server.server_port)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)

    def setUp(self):
        with __import__("examples.concrete_agents.remote_delegation", fromlist=["LOCK"]).LOCK:
            TASKS.clear()

    def test_real_remote_http_roundtrip(self):
        result = delegate(endpoint=self.endpoint, token="test-token", task_id="roundtrip")
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["result"]["agent"], "finance_investigator")
        self.assertEqual(result["writes"], 0)

    def test_same_task_id_is_idempotent(self):
        first = delegate(endpoint=self.endpoint, token="test-token", task_id="same")
        second = delegate(endpoint=self.endpoint, token="test-token", task_id="same")
        self.assertEqual(first, second)
        self.assertEqual(len(TASKS), 1)

    def test_wrong_token_fails(self):
        with self.assertRaises(AgentError):
            delegate(endpoint=self.endpoint, token="wrong", task_id="bad-token")

    def test_tenant_boundary(self):
        result = delegate(endpoint=self.endpoint, token="test-token", tenant="beta",
                          task_id="beta")
        self.assertEqual(result["tenant"], "beta")
        self.assertEqual(result["result"]["result"]["findings"][0]["invoice_id"], "INV-999")

    def test_conflicting_replay_rejected(self):
        delegate(endpoint=self.endpoint, token="test-token", task_id="collision")
        with self.assertRaises(AgentError):
            delegate(endpoint=self.endpoint, token="test-token", task_id="collision",
                     carrier="C2")

if __name__ == "__main__":
    unittest.main()
