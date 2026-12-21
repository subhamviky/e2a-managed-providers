"""Offline tests for the Cloud Run entry point, smoke script and deploy files.

The settings, body cap, uvicorn options and file checks run everywhere. The
loopback round trip (real uvicorn, official A2A SDK client, the smoke script)
needs the optional A2A SDK and runs in the a2a-sdk-compatibility CI job.
"""
import asyncio
import contextlib
import io
import json
import os
import re
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from examples.concrete_agents import a2a_cloud_run as cr
from examples.concrete_agents import a2a_cloud_run_smoke as smoke

REPO = Path(__file__).resolve().parents[2]
DEPLOY = REPO / "deploy" / "gcp" / "cloudrun"
PUBLIC = "-----BEGIN PUBLIC KEY-----\nMIIB\n-----END PUBLIC KEY-----\n"
VALID = {"PORT": "8080", "CONCRETE_A2A_PUBLIC_URL": "https://svc-123.us-central1.run.app",
         "CONCRETE_A2A_JWT_PUBLIC_KEY": PUBLIC, "CONCRETE_A2A_JWT_ISSUER": "issuer",
         "CONCRETE_A2A_JWT_AUDIENCE": "https://svc-123.us-central1.run.app"}

try:
    import a2a  # noqa: F401
    import uvicorn
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    HAS_SDK = True
except ImportError:
    HAS_SDK = False


class Settings(unittest.TestCase):
    def test_valid_settings(self):
        s = cr.settings_from_environment(VALID)
        self.assertEqual((s.port, s.public_url, s.limit_concurrency, s.max_body_bytes),
                         (8080, "https://svc-123.us-central1.run.app", 8, 16384))
        self.assertEqual(cr.settings_from_environment({**VALID, "PORT": ""}).port, 8080)

    def test_fail_closed(self):
        cases = {
            "no url": {"CONCRETE_A2A_PUBLIC_URL": ""},
            "http url": {"CONCRETE_A2A_PUBLIC_URL": "http://svc.run.app"},
            "loopback http": {"CONCRETE_A2A_PUBLIC_URL": "http://127.0.0.1:8080"},
            "url with path": {"CONCRETE_A2A_PUBLIC_URL": "https://svc.run.app/a2a"},
            "url with userinfo": {"CONCRETE_A2A_PUBLIC_URL": "https://u:p@svc.run.app"},
            "no key": {"CONCRETE_A2A_JWT_PUBLIC_KEY": ""},
            "no issuer": {"CONCRETE_A2A_JWT_ISSUER": " "},
            "no audience": {"CONCRETE_A2A_JWT_AUDIENCE": ""},
            "symmetric secret": {"CONCRETE_A2A_JWT_PUBLIC_KEY": "hs256-shared-secret"},
            "private key": {"CONCRETE_A2A_JWT_PUBLIC_KEY": PUBLIC + "-----BEGIN PRIVATE KEY-----"},
            "port 0": {"PORT": "0"}, "port text": {"PORT": "http"}, "port 65536": {"PORT": "65536"},
            "concurrency 0": {"CONCRETE_A2A_LIMIT_CONCURRENCY": "0"},
            "concurrency 65": {"CONCRETE_A2A_LIMIT_CONCURRENCY": "65"},
            "body 100": {"CONCRETE_A2A_MAX_BODY_BYTES": "100"},
            "body float": {"CONCRETE_A2A_MAX_BODY_BYTES": "2048.0"},
        }
        for name, change in cases.items():
            with self.subTest(name), self.assertRaises(ValueError):
                cr.settings_from_environment({**VALID, **change})

    def test_main_refuses_to_start_without_settings(self):
        with patch.dict(os.environ, {}, clear=True), self.assertRaises(SystemExit) as cm:
            cr.main()
        self.assertIn("refusing to start", str(cm.exception.code))

    def test_uvicorn_options(self):
        options = cr.uvicorn_options(cr.settings_from_environment(
            {**VALID, "PORT": "9090", "CONCRETE_A2A_LIMIT_CONCURRENCY": "4"}))
        self.assertEqual(options["host"], "0.0.0.0")
        self.assertEqual(options["port"], 9090)
        self.assertEqual(options["limit_concurrency"], 4)
        self.assertEqual(options["timeout_keep_alive"], 5)
        self.assertFalse(options["proxy_headers"])
        self.assertFalse(options["server_header"])


class BodyLimit(unittest.TestCase):
    def call(self, max_bytes, messages, headers=()):
        seen, sent = [], []

        async def app(scope, receive, send):
            seen.append(await receive())
            await send({"type": "http.response.start", "status": 200, "headers": []})

        async def receive():
            return messages.pop(0)

        async def send(message):
            sent.append(message)
        asyncio.run(cr.body_limited_app(app, max_bytes)(
            {"type": "http", "headers": list(headers)}, receive, send))
        status = next(m["status"] for m in sent if m["type"] == "http.response.start")
        return status, seen

    def test_declared_length_over_limit(self):
        status, seen = self.call(10, [], [(b"content-length", b"11")])
        self.assertEqual((status, seen), (413, []))
        status, seen = self.call(10, [], [(b"content-length", b"-1")])
        self.assertEqual((status, seen), (413, []))

    def test_streamed_body_over_limit(self):
        chunks = [{"type": "http.request", "body": b"x" * 6, "more_body": True},
                  {"type": "http.request", "body": b"x" * 6, "more_body": False}]
        status, seen = self.call(10, chunks)
        self.assertEqual((status, seen), (413, []))

    def test_body_within_limit_is_replayed_whole(self):
        chunks = [{"type": "http.request", "body": b"ab", "more_body": True},
                  {"type": "http.request", "body": b"cd", "more_body": False}]
        status, seen = self.call(10, chunks, [(b"content-length", b"4")])
        self.assertEqual(status, 200)
        self.assertEqual(seen, [{"type": "http.request", "body": b"abcd", "more_body": False}])


class SmokeHelpers(unittest.TestCase):
    def test_url_rules(self):
        self.assertEqual(smoke.check_url("https://svc.run.app/", allow_loopback_http=False),
                         "https://svc.run.app")
        for url in ("http://svc.run.app", "http://127.0.0.1:8080", "https://svc.run.app/x"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                smoke.check_url(url, allow_loopback_http=False)
        self.assertEqual(smoke.check_url("http://127.0.0.1:8080", allow_loopback_http=True),
                         "http://127.0.0.1:8080")

    def test_redact(self):
        self.assertEqual(smoke.redact("a tok b tok", ["tok", ""]), "a [REDACTED] b [REDACTED]")

    def test_client_https_needs_token(self):
        from examples.concrete_agents.a2a_sdk_client import investigate
        with self.assertRaisesRegex(ValueError, "requires a bearer token"):
            asyncio.run(investigate("https://svc.run.app"))
        with self.assertRaises(ValueError):
            asyncio.run(investigate("https://svc.run.app/path", bearer_token="t"))


class DeployFiles(unittest.TestCase):
    def test_dockerfile(self):
        text = (DEPLOY / "Dockerfile").read_text()
        self.assertRegex(text, r"(?m)^FROM python:3\.12\.\d+-slim-\w+@sha256:[0-9a-f]{64}$")
        self.assertRegex(text, r"(?m)^USER 10001:10001$")
        self.assertIn("--require-hashes", text)
        self.assertIn('CMD ["python", "-m", "examples.concrete_agents.a2a_cloud_run"]', text)
        self.assertNotRegex(text, r"(?im)^(ENV|ARG)\s.*(KEY|SECRET|TOKEN|PASSWORD)\s*=")
        copied = set(re.findall(r"examples/concrete_agents/(\w+\.py)", text))
        allowed = set(re.findall(r"!examples/concrete_agents/(\w+\.py)",
                                 (DEPLOY / "Dockerfile.dockerignore").read_text()))
        self.assertEqual(copied, allowed)
        for name in copied:
            self.assertTrue((REPO / "examples" / "concrete_agents" / name).is_file(), name)

    def test_requirements_pinned_with_hashes(self):
        lines = (DEPLOY / "requirements.txt").read_text().replace("\\\n", " ").splitlines()
        reqs = [line for line in lines if line and not line.startswith("#")]
        self.assertGreater(len(reqs), 10)
        for req in reqs:
            with self.subTest(req=req.split()[0]):
                self.assertRegex(req, r"^[A-Za-z0-9_.\-]+==[\w.]+ (\s*--hash=sha256:[0-9a-f]{64})+\s*$")
        names = {r.split("==")[0].lower() for r in reqs}
        self.assertLessEqual({"a2a-sdk", "uvicorn", "pyjwt", "cryptography"}, names)

    def test_scripts(self):
        scripts = ["deploy.sh", "smoke.sh", "capture_evidence.sh", "teardown.sh"]
        common = (DEPLOY / "common.sh").read_text()
        self.assertIn('set -euo pipefail', common)
        self.assertIn(': "${PROJECT_ID:?', common)
        self.assertIn(': "${REGION:?', common)
        for name in scripts + ["common.sh"]:
            path = DEPLOY / name
            text = path.read_text()
            with self.subTest(name=name):
                self.assertEqual(subprocess.run(["bash", "-n", str(path)]).returncode, 0)
                if name != "common.sh":
                    self.assertIn('source "$(dirname "${BASH_SOURCE[0]}")/common.sh"', text)
                    self.assertTrue(os.access(path, os.X_OK))
                # No project id is hard-coded: every --project goes through $PROJECT_ID.
                self.assertNotRegex(text, r"--project[ =](?!\"\$PROJECT_ID\")")
                self.assertNotIn("aiplatform", text)       # no Vertex AI
                for forbidden in ("compute addresses create", "forwarding-rules create",
                                  "container clusters create", "sql instances create",
                                  "--min-instances 1", "--no-cpu-throttling"):
                    self.assertNotIn(forbidden, text)
        deploy = (DEPLOY / "deploy.sh").read_text()
        for flag in ("--min-instances 0", "--max-instances 1", "--cpu-throttling",
                     "--allow-unauthenticated", "--set-secrets", "secretmanager.secretAccessor"):
            self.assertIn(flag, deploy)
        self.assertNotIn("roles/owner", deploy)
        self.assertNotIn("roles/editor", deploy)
        teardown = (DEPLOY / "teardown.sh").read_text()
        for step in ("run services delete", "artifacts repositories delete", "secrets delete",
                     "iam service-accounts delete"):
            self.assertIn(step, teardown)
        self.assertEqual(teardown.count("describe"), 4)   # every delete is guarded: idempotent

    def test_redaction_rules(self):
        sample = ("serving.knative.dev/creator: owner.name+x@example.com\n"
                  "serviceAccountName: concrete-a2a-run@<PROJECT_ID>.iam.gserviceaccount.com\n"
                  "Authorization: Bearer eyJ.abc-def_ghi\n"
                  "INFO:     203.0.113.7:55106 - \"POST / HTTP/1.1\" 413\n"
                  "TIMESTAMP: 2026-12-21T10:18:47.598171Z [10:19:28] fe80:0:0:0:1:2:3:4\n")
        out = subprocess.run(["sed", "-E", "-f", str(DEPLOY / "redact.sed")], input=sample,
                             capture_output=True, text=True, check=True).stdout
        self.assertIn("creator: <EMAIL>", out)
        self.assertNotIn("example.com", out)
        self.assertIn("concrete-a2a-run@<PROJECT_ID>.iam.gserviceaccount.com", out)
        self.assertIn("Bearer [REDACTED]", out)
        self.assertNotIn("eyJ", out)
        self.assertIn("<IP>:55106", out)
        self.assertNotIn("203.0.113.7", out)
        self.assertIn("2026-12-21T10:18:47.598171Z [10:19:28]", out)   # times are kept
        self.assertNotIn("fe80", out)
        capture = (DEPLOY / "capture_evidence.sh").read_text()
        self.assertIn('-f "$HERE/redact.sed"', capture)

    def test_keys_and_evidence_are_ignored(self):
        inside = subprocess.run(["git", "rev-parse", "--is-inside-work-tree"], cwd=REPO,
                                capture_output=True, text=True)
        if inside.stdout.strip() != "true":
            self.skipTest("not a git checkout (the mutation guard's temporary copy)")
        for path in ("deploy/gcp/cloudrun/.local/jwt-private.pem",
                     "deploy/gcp/cloudrun/evidence/smoke.json"):
            with self.subTest(path=path):
                r = subprocess.run(["git", "check-ignore", "-q", path], cwd=REPO)
                self.assertEqual(r.returncode, 0)


@unittest.skipUnless(HAS_SDK, "optional A2A SDK, uvicorn and PyJWT[crypto] required")
class LoopbackRoundTrip(unittest.TestCase):
    """The Cloud Run app on loopback with the official SDK client and the smoke script."""

    def test_smoke_passes_against_local_cloud_run_app(self):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        private = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()).decode()
        public = key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        # The env path only accepts HTTPS; the loopback test builds settings directly.
        settings = cr.CloudRunSettings(port=port, public_url=url, verification_key=public,
                                       issuer="smoke-issuer", audience="smoke-audience")
        server = uvicorn.Server(uvicorn.Config(cr.create_cloud_run_app(settings), host="127.0.0.1",
                                               port=port, log_level="error", lifespan="off"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.05)
            self.assertTrue(server.started)
            with tempfile.TemporaryDirectory() as tmp:
                key_file = Path(tmp) / "jwt-private.pem"
                key_file.write_text(private)
                transcript = Path(tmp) / "smoke.json"
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    rc = smoke.main(["--url", url, "--private-key-file", str(key_file),
                                     "--issuer", "smoke-issuer", "--audience", "smoke-audience",
                                     "--transcript", str(transcript), "--allow-loopback-http"])
                data = json.loads(transcript.read_text())
                self.assertEqual(rc, 0, out.getvalue())
                self.assertEqual([s["step"] for s in data["steps"]],
                                 ["card_without_token", "card_with_forged_token",
                                  "alpha_with_alpha_token", "beta_with_alpha_token",
                                  "oversized_body"])
                self.assertTrue(all(s["pass"] for s in data["steps"]), data)
                text = transcript.read_text() + out.getvalue()
                self.assertNotIn("eyJ", text)               # no JWT in the transcript
                self.assertNotIn("PRIVATE KEY", text)
        finally:
            server.should_exit = True
            thread.join(timeout=5)

    def test_card_publishes_configured_https_url(self):
        from starlette.testclient import TestClient
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        private = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()).decode()
        public = key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
        settings = cr.settings_from_environment({**VALID, "CONCRETE_A2A_JWT_PUBLIC_KEY": public})
        token = smoke.mint_token(private, issuer="issuer", audience=settings.audience, tenant="alpha")
        with TestClient(cr.create_cloud_run_app(settings)) as client:
            card = "/.well-known/agent-card.json"
            self.assertEqual(client.get(card).status_code, 401)
            self.assertEqual(client.get("/healthz").status_code, 401)   # no unauthenticated route
            r = client.get(card, headers={"Authorization": f"Bearer {token}"})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json()["url"], "https://svc-123.us-central1.run.app/")
            r = client.post("/", content=b"x" * 16385, headers={"Authorization": f"Bearer {token}"})
            self.assertEqual(r.status_code, 413)

if __name__ == "__main__":
    unittest.main()
