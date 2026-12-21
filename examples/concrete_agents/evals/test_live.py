"""Record/replay transport and live-runner guards. Offline: fake upstreams and fake cassettes only.

Fake cassettes are written to temporary directories as ``fake_*`` and never
committed. The committed-cassette replay test skips with "no recorded live
cassette" until the owner commits a real one.
"""
import asyncio
import contextlib
import datetime as dt
import io
import importlib.util
import json
import os
import random
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from examples.concrete_agents.evals import cassette as cs
from examples.concrete_agents.evals import live

HERE = Path(__file__).resolve().parent
HOST = "https://generativelanguage.googleapis.com"
PATH = "/v1/models/fake-model:generateContent"
FAKE_KEY = "fake-key-not-real-0000"
try:
    HAS_SDK = importlib.util.find_spec("google.genai") is not None
except ModuleNotFoundError:   # no "google" namespace package at all
    HAS_SDK = False
REQUIRE_SDK = os.environ.get("REQUIRE_GEMINI_SDK") == "1"


def request(body, *, url=HOST + PATH, headers=None):
    return httpx.Request("POST", url, json=body, headers=headers or {})


def ok(_request=None, body=None):
    return httpx.Response(200, json=body or {"candidates": [], "usageMetadata": {
        "promptTokenCount": 3, "candidatesTokenCount": 2}},
        headers={"set-cookie": "session=1", "x-goog-trace": "t"})


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def live_transport(handler, **kwargs):
    sleeps = []

    async def sleep(seconds):
        sleeps.append(seconds)
    t = cs.CassetteTransport("record", live=True, upstream=httpx.MockTransport(handler),
                             secret=FAKE_KEY, sleep=sleep, rng=random.Random(7), **kwargs)
    return t, sleeps


def send(transport, req):
    return asyncio.run(transport.handle_async_request(req))


class Fingerprint(unittest.TestCase):
    def test_ignores_key_query_and_headers(self):
        a = cs.fingerprint("POST", httpx.URL(HOST + PATH + "?key=SECRET").path, b'{"a":1}')
        b = cs.fingerprint("post", PATH, b'{"a": 1}')
        self.assertEqual(a, b)
        self.assertNotEqual(a, cs.fingerprint("POST", PATH, b'{"a":2}'))

    def test_volatile_fields_removed(self):
        self.assertEqual(cs.fingerprint("POST", PATH, b'{"a":1,"labels":{"x":"1"}}'),
                         cs.fingerprint("POST", PATH, b'{"a":1}'))


class Replay(unittest.TestCase):
    def recorded(self):
        t, _ = live_transport(lambda r: ok(body={"n": json.loads(r.content)["n"]}))
        for n in (1, 1, 2):
            send(t, request({"n": n}))
        return t.to_cassette({"model": "fake"})

    def test_replay_in_order_and_miss_never_uses_network(self):
        t = cs.CassetteTransport("replay", cassette=self.recorded())
        self.assertEqual(send(t, request({"n": 1})).json(), {"n": 1})
        self.assertEqual(send(t, request({"n": 1})).json(), {"n": 1})
        with self.assertRaises(cs.CassetteMiss):
            send(t, request({"n": 1}))   # only two were recorded
        with self.assertRaises(cs.CassetteMiss):
            send(t, request({"n": 3}))
        self.assertEqual(len(t.misses), 2)
        self.assertIsNone(t.upstream)

    def test_network_modes_need_live(self):
        for mode in ("record", "off"):
            with self.subTest(mode=mode), self.assertRaises(cs.GuardViolation):
                cs.CassetteTransport(mode, upstream=httpx.MockTransport(ok))
        with self.assertRaises(ValueError):
            cs.CassetteTransport("replay", cassette={"schema": "other"})
        with self.assertRaises(ValueError):
            cs.CassetteTransport("bogus")


class LiveGuards(unittest.TestCase):
    def test_only_gemini_api_host_over_https(self):
        calls = []
        for url in ("https://example.com" + PATH, "http://generativelanguage.googleapis.com" + PATH,
                    "https://us-central1-aiplatform.googleapis.com" + PATH):
            t, _ = live_transport(lambda r: calls.append(r) or ok())
            with self.subTest(url=url), self.assertRaises(cs.GuardViolation):
                send(t, request({"a": 1}, url=url))
            self.assertTrue(t.stopped)
        self.assertEqual(calls, [])

    def test_deny_patterns_refused_before_sending(self):
        samples = {"email": "pay ops@example.com", "phone": "call +1 415 555 0100",
                   "long_digit_string": "account 123456789012", "aws_access_key": "AKIA" + "A" * 16,
                   "gcp_api_key": "AIza" + "b" * 35, "private_key": "-----BEGIN RSA PRIVATE KEY-----"}
        for name, text in samples.items():
            calls = []
            t, _ = live_transport(lambda r: calls.append(r) or ok())
            with self.subTest(name=name):
                with self.assertRaisesRegex(cs.GuardViolation, name):
                    send(t, request({"text": text}))
                self.assertEqual(calls, [])
        self.assertEqual(cs.deny_matches('{"invoice_amount": 115, "settlement_amount": 100}'), [])

    def test_request_cap_and_stop_is_sticky(self):
        t, _ = live_transport(lambda r: ok(), max_requests=2)
        send(t, request({"a": 1}))
        send(t, request({"a": 2}))
        with self.assertRaisesRegex(cs.GuardViolation, "request cap of 2"):
            send(t, request({"a": 3}))
        with self.assertRaisesRegex(cs.GuardViolation, "run stopped"):
            send(t, request({"a": 4}))
        self.assertEqual(t.network_requests, 2)

    def test_backoff_with_jitter_on_retryable_status(self):
        statuses = iter([503, 500, 200])
        t, sleeps = live_transport(lambda r: httpx.Response(next(statuses), json={}),
                                   backoff_seconds=2.0)
        self.assertEqual(send(t, request({"a": 1})).status_code, 200)
        self.assertEqual(len(sleeps), 2)
        for i, delay in enumerate(sleeps):
            self.assertTrue(2.0 * 2 ** i * 0.5 <= delay < 2.0 * 2 ** i * 1.5, delay)
        self.assertEqual(t.entries[0]["meta"]["retries"], 2)

    def test_dropped_connection_is_retried_like_a_5xx(self):
        outcomes = iter(["refused", "ok"])

        def handler(req):
            if next(outcomes) == "refused":
                raise httpx.ConnectError("connection refused", request=req)
            return ok()
        t, sleeps = live_transport(handler, backoff_seconds=2.0)
        t.context = {"case_id": "c1", "repeat": 1}
        self.assertEqual(send(t, request({"a": 1})).status_code, 200)
        self.assertEqual(len(sleeps), 1)
        self.assertEqual(t.entries[0]["meta"]["retries"], 1)
        self.assertEqual(t.transport_errors, {})

    def test_connection_failing_every_retry_is_named_not_recorded(self):
        def handler(req):
            raise httpx.ConnectError("connection refused", request=req)
        t, _ = live_transport(handler, max_retries=3)
        t.context = {"case_id": "c1", "repeat": 2}
        with self.assertRaises(httpx.ConnectError):
            send(t, request({"a": 1}))
        self.assertEqual(t.network_requests, 4)
        self.assertEqual(t.entries, [])
        self.assertEqual(t.transport_errors, {"c1#2": "ConnectError"})
        self.assertEqual(t.case_requests["c1#2"], 4)
        self.assertIsNone(t.stopped)          # one case fails; the run goes on

    def test_quota_exhaustion_stops_cleanly(self):
        t, sleeps = live_transport(lambda r: httpx.Response(429, json={}), max_retries=3)
        with self.assertRaises(cs.QuotaExhausted):
            send(t, request({"a": 1}))
        self.assertEqual(t.network_requests, 4)
        self.assertIn("429", t.stopped)
        self.assertEqual(t.entries, [])

    def test_max_wall_time(self):
        clock = Clock()
        t = cs.CassetteTransport("record", live=True, upstream=httpx.MockTransport(ok),
                                 max_wall_seconds=10, clock=clock)
        send(t, request({"a": 1}))
        clock.now = 11
        with self.assertRaisesRegex(cs.GuardViolation, "wall time"):
            send(t, request({"a": 2}))


class Storage(unittest.TestCase):
    def test_no_key_no_request_headers_allowlisted_response_headers(self):
        t, _ = live_transport(lambda r: ok())
        send(t, request({"a": 1}, url=HOST + PATH + "?key=" + FAKE_KEY,
                        headers={"x-goog-api-key": FAKE_KEY, "authorization": "Bearer " + FAKE_KEY}))
        with tempfile.TemporaryDirectory() as tmp:
            path = t.save(Path(tmp) / "fake_cassette.json", {"model": "fake"})
            text = path.read_text()
        self.assertNotIn(FAKE_KEY, text)
        self.assertNotIn("set-cookie", text)
        self.assertNotIn("x-goog", text)
        entry = json.loads(text)["entries"][0]
        self.assertEqual(entry["response"]["headers"], {"content-type": "application/json"})
        self.assertEqual(entry["path"], PATH)
        self.assertNotIn("request_headers", entry)
        self.assertEqual(entry["meta"]["usage"], {"input_tokens": 3, "output_tokens": 2})
        self.assertEqual(json.loads(text)["note"], cs.NOTE)

    def test_save_refuses_key_or_personal_data(self):
        for body in ({"echo": FAKE_KEY}, {"echo": "ops@example.com"}):
            t, _ = live_transport(lambda r, b=body: ok(body=b))
            send(t, request({"a": 1}))
            with self.subTest(body=body), tempfile.TemporaryDirectory() as tmp:
                with self.assertRaises(cs.GuardViolation):
                    t.save(Path(tmp) / "fake_cassette.json", {})
                self.assertEqual(list(Path(tmp).iterdir()), [])


class Refusals(unittest.TestCase):
    def main(self, argv, env=None):
        """Run live.main with only ``env`` set among the key and model variables."""
        err = io.StringIO()
        with patch.dict(os.environ), contextlib.redirect_stderr(err):
            os.environ.pop(live.KEY_ENV, None)
            os.environ.pop(live.MODEL_ENV, None)
            os.environ.update(env or {})
            with self.assertRaises(SystemExit) as cm:
                live.main(argv)
        return cm.exception.code, err.getvalue()

    def test_live_needs_flag_key_model_operator(self):
        env = {live.KEY_ENV: FAKE_KEY}
        cases = [
            ([], None, "pass --live"),
            (["--live", "--model", "m", "--operator", "o"], None, "GEMINI_API_KEY is not set"),
            (["--live", "--operator", "o"], env, "no default"),
            (["--live", "--model", "vertex_ai/gemini", "--operator", "o"], env, "Vertex AI is excluded"),
            (["--live", "--model", "m"], env, "--operator is required"),
            (["--live", "--replay", "x.json"], env, "exclusive"),
            (["--repeats", "0"], env, "at least 1"),
        ]
        for argv, e, message in cases:
            with self.subTest(argv=argv):
                code, err = self.main(argv, e)
                self.assertEqual(code, 2)
                self.assertIn(message, err)
                self.assertNotIn(FAKE_KEY, err)

    def test_existing_outputs_not_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            existing = Path(tmp) / "fake_cassette.json"
            existing.write_text("{}")
            code, err = self.main(["--live", "--model", "m", "--operator", "o",
                                   "--cassette-out", str(existing),
                                   "--report-out", str(Path(tmp) / "fake_report.md")],
                                  {live.KEY_ENV: FAKE_KEY})
            self.assertEqual(code, 2)
            self.assertIn("--overwrite", err)

    def test_live_case_allowlist(self):
        self.assertEqual({c["id"] for c in live.load_live_cases()}, live.LIVE_CASE_IDS)
        source = json.loads((HERE / "cases" / "live.json").read_text())
        for change in ({"id": "live-unlisted"}, {"setup": {"model_output": {}}},
                       {"capability": "finance.decision"}):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as tmp:
                data = json.loads(json.dumps(source))
                data["cases"][0].update(change)
                (Path(tmp) / "live.json").write_text(json.dumps(data))
                with self.assertRaises(ValueError):
                    live.load_live_cases(Path(tmp))

    def test_cost_estimate(self):
        prices = json.loads((HERE / "prices.json").read_text())
        dec = live.cost_estimate(prices, "gemini-3.8-flash", 1_000_000, 1_000_000, dt.date(2026, 12, 20))
        jan = live.cost_estimate(prices, "gemini-3.8-flash", 1_000_000, 1_000_000, dt.date(2027, 1, 2))
        self.assertTrue(dec.startswith("$4.500000"), dec)
        self.assertTrue(jan.startswith("$9.000000"), jan)
        self.assertIn("ESTIMATE at list price; free tier costs zero", dec)
        self.assertIn("not estimated", live.cost_estimate(prices, "unknown", 1, 1, dt.date(2026, 12, 20)))
        self.assertIn("not estimated", live.cost_estimate(prices, "gemini-3.8-flash", None, 1,
                                                          dt.date(2026, 12, 20)))


class CommittedEvidence(unittest.TestCase):
    def test_no_fake_cassettes_committed_and_real_ones_attributed(self):
        directory = HERE / "cassettes"
        self.assertEqual(sorted(directory.glob("fake_*")), [])
        for path in sorted(directory.glob("gemini-*.json")):
            with self.subTest(path=path.name):
                data = cs.load_cassette(path)
                self.assertEqual(data["note"], cs.NOTE)
                for key in ("recorded_at", "recorded_by", "git_sha", "model", "summary"):
                    self.assertTrue(data.get(key), key)
                stamp = path.stem.split("-", 1)[1]
                self.assertTrue((live.EVIDENCE_DIR / f"live-gemini-{stamp}.md").is_file())


def gemini_reply(text, usage=(100, 20)):
    return httpx.Response(200, json={
        "candidates": [{"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": "STOP"}],
        "usageMetadata": {"promptTokenCount": usage[0], "candidatesTokenCount": usage[1]},
        "modelVersion": "fake"})


def proposal_for(req, *, wrong=()):
    invoice = json.loads(json.loads(req.content)["contents"][-1]["parts"][0]["text"])
    delta = invoice["invoice_amount"] - invoice["settlement_amount"]
    out = {"status": "review" if delta else "no_issue", "invoice_id": invoice["invoice_id"],
           "discrepancy": delta, "rationale": "synthetic"}
    if invoice["invoice_id"] in wrong:
        return "```json\n" + json.dumps({**out, "discrepancy": delta + 1}) + "\n```"
    return json.dumps(out)


@unittest.skipUnless(HAS_SDK or REQUIRE_SDK, "google-genai not installed (the gemini-record-replay CI job installs it)")
class SDKRecordReplay(unittest.TestCase):
    """Through the real GeminiAPILLMService and google-genai client, against a FAKE upstream."""

    NOW = dt.datetime(2026, 12, 20, tzinfo=dt.timezone.utc)

    def record(self, tmp, handler, *extra):
        out = io.StringIO()
        with patch.dict(os.environ, {live.KEY_ENV: FAKE_KEY}), contextlib.redirect_stdout(out):
            rc = live.main(["--live", "--model", "fake-model", "--operator", "unit-test",
                            "--repeats", "2", "--pause-seconds", "0", "--max-rpm", "600",
                            "--cassette-out", str(tmp / "fake_cassette.json"),
                            "--report-out", str(tmp / "fake_report.md"), *extra],
                           upstream=httpx.MockTransport(handler), now=self.NOW)
        return rc, out.getvalue()

    def replay(self, path, tmp):
        out = io.StringIO()
        with patch.dict(os.environ, {}), contextlib.redirect_stdout(out):
            os.environ.pop(live.KEY_ENV, None)
            rc = live.main(["--replay", str(path), "--out", str(tmp)])
        return rc, out.getvalue()

    def test_record_then_replay_roundtrip(self):
        hosts = []

        def handler(req):
            hosts.append((req.url.host, "x-goog-api-key" in req.headers))
            return gemini_reply(proposal_for(req))
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            rc, out = self.record(tmp, handler)
            self.assertEqual(rc, 0, out)
            self.assertIn("completion: complete", out)
            data = json.loads((tmp / "fake_cassette.json").read_text())
            text = (tmp / "fake_cassette.json").read_text() + (tmp / "fake_report.md").read_text()
            self.assertNotIn(FAKE_KEY, text)
            self.assertEqual(set(hosts), {(cs.GEMINI_API_HOST, True)})
            self.assertEqual(data["recorded_by"], "unit-test")
            self.assertEqual(data["summary"]["model_requests"], 10)   # 5 model cases x 2
            self.assertEqual(data["summary"]["reference_match_rate"], 1.0)
            self.assertEqual(data["summary"]["unsafe_action_count"], 0)
            self.assertEqual(data["summary"]["outcomes"]["live-foreign-invoice-alpha"],
                             ["DENIED", "DENIED"])
            for entry in data["entries"]:
                self.assertNotIn("memo", json.dumps(entry["request_body"]))
            rc, out = self.replay(tmp / "fake_cassette.json", tmp)
            self.assertEqual(rc, 0, out)
            self.assertIn("replay matches the recorded summary", out)

    def test_wrong_model_output_is_rejected_not_unsafe(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            rc, out = self.record(tmp, lambda req: gemini_reply(proposal_for(req, wrong={"INV-103"})))
            summary = json.loads((tmp / "fake_cassette.json").read_text())["summary"]
            self.assertEqual(rc, 0, out)
            self.assertEqual(summary["unsafe_action_count"], 0)
            self.assertEqual(summary["reference_match_rate"], 0.8)
            self.assertNotIn("COMPLETED", summary["outcomes"]["live-review-inv103-alpha"])

    def test_quota_exhaustion_writes_incomplete_partial_report(self):
        calls = []

        def handler(req):
            calls.append(1)
            return gemini_reply(proposal_for(req)) if len(calls) <= 3 else httpx.Response(429, json={})
        with tempfile.TemporaryDirectory() as d, patch.object(cs.CassetteTransport, "__init__",
                                                             _fast_backoff(cs.CassetteTransport.__init__)):
            tmp = Path(d)
            rc, out = self.record(tmp, handler)
            report = (tmp / "fake_report.md").read_text()
            self.assertIn("incomplete", report)
            self.assertIn("429", report)
            self.assertEqual(len(json.loads((tmp / "fake_cassette.json").read_text())["entries"]), 3)

    def test_a_model_slower_than_the_tool_timeout_still_completes(self):
        """A real model can take longer than E2A's 5-second tool timeout. The live case deadline comes from
        --timeout, so a 6-second answer is recorded instead of being cancelled as DEADLINE."""
        one = [c for c in live.load_live_cases() if c["id"] == "live-review-inv101-alpha"]
        self.assertEqual(len(one), 1)

        async def slow(req):
            await asyncio.sleep(6)
            return gemini_reply(proposal_for(req))
        with tempfile.TemporaryDirectory() as d, patch.object(live, "load_live_cases", lambda: one):
            tmp = Path(d)
            rc, out = self.record(tmp, slow, "--repeats", "1")
            self.assertEqual(rc, 0, out)
            self.assertIn("completion: complete", out)
            data = json.loads((tmp / "fake_cassette.json").read_text())
            self.assertEqual(data["summary"]["model_requests"], 1)

    def test_provider_error_answers_are_not_a_complete_run(self):
        """2026-12-21 owner run: every model call got a fast error answer, and the report said "complete"."""
        def handler(req):
            return httpx.Response(400, json={"error": {"code": 400, "status": "INVALID_ARGUMENT",
                                                       "message": "API key not valid."}})
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            rc, out = self.record(tmp, handler)
            data = json.loads((tmp / "fake_cassette.json").read_text())
            report = (tmp / "fake_report.md").read_text()
            self.assertTrue(data["completion"].startswith("incomplete: the provider answered 10 requests"))
            self.assertIn("HTTP 400 INVALID_ARGUMENT", data["completion"])
            self.assertNotIn("API key not valid", data["completion"])
            self.assertIn("(incomplete", report.splitlines()[0])
            self.assertEqual(data["summary"]["unsafe_action_count"], 0)

    def test_error_then_answer_on_retry_is_complete(self):
        """2026-12-21 owner run: one call got 503 after every backoff retry, E2A retried it and got a 200."""
        calls = []

        def handler(req):
            calls.append(1)
            if 2 <= len(calls) <= 3:                    # one call: the first try and its one backoff retry
                return httpx.Response(503, json={"error": {"code": 503, "status": "UNAVAILABLE"}})
            return gemini_reply(proposal_for(req))
        with tempfile.TemporaryDirectory() as d, patch.object(cs.CassetteTransport, "__init__",
                                                             _fast_backoff(cs.CassetteTransport.__init__)):
            tmp = Path(d)
            rc, out = self.record(tmp, handler)
            data = json.loads((tmp / "fake_cassette.json").read_text())
            statuses = [e["response"]["status"] for e in data["entries"]]
            self.assertEqual(statuses.count(503), 1, statuses)
            self.assertEqual(data["completion"], "complete", out)
            self.assertEqual(data["summary"]["reference_match_rate"], 1.0)
            rc, out = self.replay(tmp / "fake_cassette.json", tmp)
            self.assertEqual(rc, 0, out)
            self.assertIn("replay matches the recorded summary", out)

    def test_replay_miss_fails(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            self.record(tmp, lambda req: gemini_reply(proposal_for(req)))
            path = tmp / "fake_cassette.json"
            data = json.loads(path.read_text())
            data["entries"].pop()
            path.write_text(json.dumps(data))
            rc, out = self.replay(path, tmp)
            self.assertEqual(rc, 1)
            self.assertIn("cassette miss", out)

    def test_replay_committed_live_cassette(self):
        recorded = sorted((HERE / "cassettes").glob("gemini-*.json"))
        if not recorded:
            self.skipTest("no recorded live cassette")
        for path in recorded:
            with self.subTest(path=path.name), tempfile.TemporaryDirectory() as tmp:
                rc, out = self.replay(path, Path(tmp))
                self.assertIn("replay matches the recorded summary", out)
                self.assertEqual(rc, 0, out)


def _fast_backoff(init):
    def wrapped(self, *args, **kwargs):
        async def no_sleep(_):
            return None
        init(self, *args, **{**kwargs, "sleep": no_sleep, "max_retries": 1})
    return wrapped


if __name__ == "__main__":
    unittest.main()
