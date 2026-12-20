"""Two-process HTTP specialist delegation (not yet standards-based A2A).

A remote finance investigator owns a multi-step goal; the caller validates
task identity, tenant, outcome and time budget. Synthetic data only.
"""
from __future__ import annotations
import argparse
import hmac
import json
import os
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse
from examples.concrete_agents.endpoint_validation import validate_endpoint
import httpx
from examples.concrete_agents.tenants import is_allowed_tenant
from examples.concrete_agents.agents import AgentError
from examples.concrete_agents.capability_routing import finance_investigator

MAX_BYTES = 16384
TASKS: dict[str, dict] = {}
LOCK = threading.Lock()

def create_handler(shared_token: str):
    class SpecialistHandler(BaseHTTPRequestHandler):
        def _reply(self, code: int, payload: dict):
            data = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/.well-known/agent-card.json":
                self._reply(200, {"name": "synthetic-finance-investigator",
                                  "description": "Investigates synthetic invoices; read-only",
                                  "skills": [{"id": "investigate_finance",
                                              "name": "Investigate finance discrepancies"}],
                                  "protocol": "custom-http-delegation-v1",
                                  "standards_a2a": False})
            else:
                self._reply(404, {"error": "not_found"})

        def do_POST(self):
            if self.path != "/tasks":
                return self._reply(404, {"error": "not_found"})
            provided = self.headers.get("Authorization", "")
            if not shared_token or not hmac.compare_digest(provided, "Bearer " + shared_token):
                return self._reply(401, {"error": "unauthorized"})
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if size < 1 or size > MAX_BYTES:
                    return self._reply(413, {"error": "invalid_size"})
                request = json.loads(self.rfile.read(size))
                if not isinstance(request, dict) or set(request) != {
                    "task_id", "tenant", "capability", "args"}:
                    return self._reply(400, {"error": "invalid_task"})
                task_id, tenant = request["task_id"], request["tenant"]
                if not isinstance(task_id, str) or not 1 <= len(task_id) <= 100:
                    return self._reply(400, {"error": "invalid_task_id"})
                if not is_allowed_tenant(tenant):
                    return self._reply(403, {"error": "unauthorized_tenant"})
                if request["capability"] != "investigate_finance":
                    return self._reply(400, {"error": "unsupported_capability"})
                args = request["args"]
                if not isinstance(args, dict) or set(args) - {"carrier"}:
                    return self._reply(400, {"error": "invalid_arguments"})
                if args.get("carrier") is not None and not isinstance(args["carrier"], str):
                    return self._reply(400, {"error": "invalid_carrier"})
                with LOCK:
                    if task_id in TASKS:
                        previous = TASKS[task_id]
                        if previous["request"] != request:
                            return self._reply(409, {"error": "task_id_conflict"})
                        if previous["response"] is None:
                            return self._reply(409, {"error": "task_in_progress"})
                        return self._reply(200, previous["response"])
                    # Atomic reservation prevents concurrent duplicate execution.
                    TASKS[task_id] = {"request": request, "response": None}
                try:
                    result = finance_investigator(tenant=tenant, **args)
                    response = {"task_id": task_id, "tenant": tenant,
                                "status": result["status"], "result": result,
                                "writes": 0}
                except Exception:
                    with LOCK:
                        TASKS.pop(task_id, None)
                    return self._reply(500, {"error": "execution_failed"})
                with LOCK:
                    TASKS[task_id]["response"] = response
                self._reply(200, response)
            except (ValueError, TypeError, UnicodeDecodeError):
                self._reply(400, {"error": "invalid_json"})

        def log_message(self, fmt, *args):
            pass  # Avoid logging tenant payloads or tokens.
    return SpecialistHandler

def delegate(*, endpoint: str, token: str, tenant: str = "alpha",
             carrier: str | None = None, task_id: str | None = None,
             timeout: float = 10.0, transport: httpx.BaseTransport | None = None) -> dict:
    test_host = "agent.test" if transport is not None else None
    if not validate_endpoint(endpoint, allow_test_host=test_host):
        raise AgentError("remote endpoint must use HTTPS except loopback/test")
    if not token or not tenant or timeout <= 0:
        raise ValueError("token, tenant and positive timeout required")
    task_id = task_id or str(uuid.uuid4())
    request = {"task_id": task_id, "tenant": tenant,
               "capability": "investigate_finance", "args": {"carrier": carrier}}
    try:
        with httpx.Client(transport=transport, timeout=timeout) as client:
            card = client.get(endpoint.rstrip("/") + "/.well-known/agent-card.json")
            card.raise_for_status()
            description = card.json()
            if description.get("protocol") != "custom-http-delegation-v1":
                raise AgentError("incompatible remote specialist")
            response = client.post(endpoint.rstrip("/") + "/tasks", json=request,
                                   headers={"Authorization": "Bearer " + token})
            response.raise_for_status()
            result = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise AgentError("remote delegation failed or timed out") from exc
    if not isinstance(result, dict) or result.get("task_id") != task_id or result.get("tenant") != tenant:
        raise AgentError("remote response identity mismatch")
    if result.get("status") != "completed" or result.get("writes") != 0:
        raise AgentError("remote task incomplete or unapproved write")
    return result

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["server", "client"])
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--tenant", default="alpha")
    args = parser.parse_args()
    token = os.environ.get("CONCRETE_AGENT_DELEGATION_TOKEN")
    if not token:
        parser.error("Set CONCRETE_AGENT_DELEGATION_TOKEN")
    if args.mode == "server":
        print("Synthetic specialist listening on loopback; no financial writes", flush=True)
        ThreadingHTTPServer(("127.0.0.1", args.port), create_handler(token)).serve_forever()
    else:
        result = delegate(endpoint=f"http://127.0.0.1:{args.port}", token=token,
                          tenant=args.tenant)
        print(json.dumps(result, indent=2))

if __name__ == "__main__":
    main()
