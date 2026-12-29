"""No-network tests for genuine model-directed function-call loop."""
import io
import json
import unittest
from unittest.mock import patch
from examples.concrete_agents.agents import InvoiceAPI
from examples.concrete_agents.agents import AgentError
from examples.concrete_agents.model_tool_agent import run

def tool_response(arguments, name="list_invoices"):
    return {"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [
        {"id": "call_1", "type": "function", "function": {
            "name": name, "arguments": json.dumps(arguments)}}]}}]}

class ToolLoopTests(unittest.TestCase):
    def test_batch_limit(self):
        for count in (4, 3):
            api = InvoiceAPI()
            response = tool_response({})
            message = response["choices"][0]["message"]
            call = message["tool_calls"][0]
            message["tool_calls"] = [dict(call, id=str(i)) for i in range(count)]
            with patch("examples.concrete_agents.model_tool_agent.InvoiceAPI", return_value=api):
                if count == 4:
                    with self.assertRaisesRegex(AgentError, "^too many tools in one model response$"):
                        run(transport=lambda *_: response, max_steps=1)
                    self.assertEqual(api.calls, 0)
                else:
                    run(transport=lambda *_: response, max_steps=1)
                    self.assertEqual(api.calls, 3)

    def test_model_selects_tool_and_receives_evidence(self):
        calls = []
        def transport(messages, tools):
            calls.append(messages)
            self.assertEqual(tools[0]["function"]["name"], "list_invoices")
            if len(calls) == 1:
                return tool_response({"carrier": "C1", "limit": 2})
            self.assertEqual(messages[-1]["role"], "tool")
            evidence = json.loads(messages[-1]["content"])
            self.assertTrue(evidence["complete"])
            self.assertEqual(len(evidence["items"]), 2)
            return {"choices": [{"message": {"role": "assistant", "content": "Two invoices."}}],
                    "usage": {"total_tokens": 42}}
        result = run(transport=transport)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["model_usage"]["total_tokens"], 42)

    def test_tenant_cannot_be_supplied_by_model(self):
        with self.assertRaises(AgentError):
            run(transport=lambda *_: tool_response({"tenant": "beta", "limit": 2}))

    def test_unknown_tool_rejected(self):
        with self.assertRaises(AgentError):
            run(transport=lambda *_: tool_response({}, "post_ledger"))

    def test_budget_exhaustion_not_success(self):
        result = run(transport=lambda *_: tool_response({"limit": 1}), max_steps=1)
        self.assertEqual(result["status"], "budget_exhausted")

    def test_cut_off_and_blocked_answers_are_not_completed(self):
        # EMP-017: length/content_filter must not report "completed".
        for finish, status in (("length", "incomplete"), ("content_filter", "blocked")):
            with self.subTest(finish_reason=finish):
                response = {"choices": [{"finish_reason": finish, "message": {
                    "role": "assistant", "content": "INV-101 has a discre"}}]}
                result = run(transport=lambda *_, r=response: r)
                self.assertEqual(result["status"], status)
                self.assertIsNone(result["answer"])
                self.assertEqual(result["finish_reason"], finish)

    def test_truncated_tool_calls_are_not_executed(self):
        api = InvoiceAPI()
        response = tool_response({"carrier": "C1"})
        response["choices"][0]["finish_reason"] = "length"
        with patch("examples.concrete_agents.model_tool_agent.InvoiceAPI", return_value=api):
            result = run(transport=lambda *_: response)
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(api.calls, 0)

    def test_stop_with_text_completes_empty_answer_does_not(self):
        done = {"choices": [{"finish_reason": "stop", "message": {
            "role": "assistant", "content": "done"}}]}
        self.assertEqual(run(transport=lambda *_: done)["status"], "completed")
        empty = {"choices": [{"finish_reason": "stop", "message": {
            "role": "assistant", "content": ""}}]}
        self.assertEqual(run(transport=lambda *_: empty)["status"], "incomplete")

    def test_the_request_has_no_temperature(self):
        """Current reasoning models refuse the parameter with HTTP 400 (EMP-058)."""
        sent = []
        def urlopen(request, timeout):
            sent.append(json.loads(request.data))
            return io.StringIO(json.dumps({"choices": [{"finish_reason": "stop", "message": {
                "role": "assistant", "content": "done"}}]}))
        env = {"CONCRETE_AGENT_API_KEY": "test", "CONCRETE_AGENT_MODEL": "m",
               "CONCRETE_AGENT_CHAT_COMPLETIONS_URL": "https://model.example/v1/chat/completions"}
        with patch.dict("os.environ", env), patch("urllib.request.urlopen", urlopen):
            self.assertEqual(run()["status"], "completed")
        self.assertEqual(set(sent[0]), {"model", "messages", "tools", "tool_choice"})

    def test_bad_parameter_rejected(self):
        with self.assertRaises(AgentError):
            run(transport=lambda *_: tool_response({"limit": 1000}))

if __name__ == "__main__":
    unittest.main()
