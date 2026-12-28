"""GCP-01: the gemini_api profile, Gemini through the Developer API on the free tier."""
import asyncio
import datetime as dt
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from e2a_managed.bindings import bindings_from_profile
from e2a_managed.offline import offline_llm_service
from e2a_managed.providers.google_gemini_api.llm_service import GeminiAPILLMService

SYSTEM = {"role": "system", "content": "You are the finance investigator."}
USER = {"role": "user", "content": "Why is line L-7 unmatched?"}


def run(coro):
    return asyncio.run(coro)


def test_calls_go_to_the_developer_api_with_a_key_and_no_vertex_only_fields():
    svc, rt = offline_llm_service("gemini_api", lambda m: "ok")
    out = run(svc.process_inference([SYSTEM, USER], tenant_id="acme", reasoning_effort="low"))
    req = rt.requests[-1]
    assert out["status"] == "SUCCESS" and out["text"] == "ok"
    assert req["url"].startswith("https://generativelanguage.googleapis.com/") and "aiplatform" not in req["url"]
    assert req["headers"].get("x-goog-api-key") == "offline-replay-key"
    assert "labels" not in json.dumps(req["body"]) and "cachedContent" not in json.dumps(req["body"])
    assert req["body"]["systemInstruction"]["parts"][0]["text"] == SYSTEM["content"]


def test_structured_output_is_requested_on_the_wire():
    schema = {"type": "object", "properties": {"cause": {"type": "string"}}, "required": ["cause"]}
    svc, rt = offline_llm_service("gemini_api", lambda m: json.dumps({"cause": "amount differs by 0.10"}))
    out = run(svc.process_inference([SYSTEM, USER], tenant_id="acme", response_schema=schema))
    assert out["structured_output"] == {"cause": "amount differs by 0.10"}
    gen = rt.requests[-1]["body"]["generationConfig"]
    assert gen["responseMimeType"] == "application/json"


def test_the_daily_free_tier_budget_stops_calls_before_they_leave_the_process():
    svc, rt = offline_llm_service("gemini_api", lambda m: "ok", gemini_max_requests_per_day=2, llm_retries=0)
    for _ in range(2):
        assert run(svc.process_inference([SYSTEM, USER], tenant_id="acme"))["status"] == "SUCCESS"
    third = run(svc.process_inference([SYSTEM, USER], tenant_id="acme"))
    assert third["status"] != "SUCCESS" and len(rt.requests) == 2            # the third never left
    assert "daily Gemini request budget" in json.dumps(third)


def test_the_budget_resets_each_utc_day():
    from e2a_managed.providers.google_gemini_api.llm_service import DailyQuotaExhausted, _DailyBudget
    budget, day = _DailyBudget(), dt.date(2026, 11, 24)
    budget.take(1, day)
    with pytest.raises(DailyQuotaExhausted) as error:
        budget.take(1, day)
    assert error.value.status_code == 429                                    # E2A classifies it as throttled
    budget.take(1, day + dt.timedelta(days=1))


def test_without_a_key_the_client_is_refused_with_a_clear_message(monkeypatch):
    from e2a_managed.providers.google_gemini_api.llm_service import gemini_api_client
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        gemini_api_client({})


def test_the_profile_extends_the_gcp_cloud_profile_and_binds_no_paid_ai_service(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "placeholder-project")
    profile = bindings_from_profile("gemini_api", verify=False).profile
    assert profile.bindings["idempotency_store"].endswith("FirestoreIdempotencyStore")
    assert profile.bindings["message_broker"].endswith("PubSubBroker")
    paid = ("vector_index", "reranker", "guardrail_stage", "delegated_runtime", "mcp_gateway_tool")
    assert not any(k in profile.bindings for k in paid)
    assert int(profile.config["max_rpm"]) <= 15 and int(profile.config["gemini_max_requests_per_day"]) > 0


def test_gemini_canonical_usage_and_tool_call_identity():
    from e2a_managed.codec import gemini_to_result

    call = {"name": "lookup", "args": {"query": "item"}}
    response = {"candidates": [{"content": {"parts": [{"function_call": call}]}}],
                "usage_metadata": {"prompt_token_count": 20, "candidates_token_count": 4, "thoughts_token_count": 3}}
    first = gemini_to_result(response, request_id="first")
    second = gemini_to_result(response, request_id="second")
    assert first["usage"] == {"input_tokens": 20, "output_tokens": 7, "cache_read_tokens": 0, "cache_write_tokens": 0}
    assert first["metadata"]["tokens_used"] == 27
    assert first["tool_calls"][0]["id"] != second["tool_calls"][0]["id"]
    assert gemini_to_result(response)["tool_calls"] != gemini_to_result(response)["tool_calls"]
    call["id"] = "provided"
    assert gemini_to_result(response)["tool_calls"][0]["id"] == "provided"
    del response["usage_metadata"]["prompt_token_count"]
    assert "usage" not in gemini_to_result(response)


def test_with_the_profiles_defaults_a_busy_model_gets_three_calls(monkeypatch):
    """EMP-028: E2A makes three attempts and the SDK none of its own, so that the daily budget counts every
    call. The client is the adapter's own, against a local server that always answers 503."""
    calls = []

    class Busy(BaseHTTPRequestHandler):
        def do_POST(self):
            calls.append(self.path)
            self.rfile.read(int(self.headers["Content-Length"]))
            body = json.dumps({"error": {"code": 503, "message": "high demand", "status": "UNAVAILABLE"}}).encode()
            self.send_response(503)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), Busy)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    try:
        svc = GeminiAPILLMService(bindings_from_profile("gemini_api", verify=False).profile.config)
        out = run(svc.process_inference([USER], tenant_id="acme"))
    finally:
        server.shutdown()
        server.server_close()
    assert out["status"] == "FAILED" and out["error_kind"] == "overloaded"
    assert len(calls) == 3 == svc._budget._used
