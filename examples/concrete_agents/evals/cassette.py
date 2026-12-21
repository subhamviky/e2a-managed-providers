"""Record/replay httpx transport for Gemini API (free tier) eval runs.

Modes:

* ``replay`` (default): answer from a cassette. A request with no recorded
  answer raises :class:`CassetteMiss`; the network is never used.
* ``record``: forward to the Gemini API and store each exchange. Allowed only
  when the caller passes ``live=True`` (the live runner sets it only with
  ``--live`` and a key in the environment).
* ``off``: forward without storing. Also requires ``live=True``.

What is stored: method, path, the canonical request body, response status,
response headers from :data:`RESPONSE_HEADER_ALLOWLIST`, the response body and
per-entry metadata. Never stored: the API key, any request header, any query
parameter. :meth:`CassetteTransport.save` refuses to write a cassette that
contains the key anywhere, or a pattern from :data:`DENY_PATTERNS` in a
request or response body.

The fingerprint is the SHA-256 of canonical JSON of method, path (no query)
and the request body with :data:`VOLATILE_BODY_KEYS` removed.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import random
import re
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import httpx

SCHEMA = "concrete-agent-cassette/1"
NOTE = "Free-tier Gemini API run; synthetic data only"
GEMINI_API_HOST = "generativelanguage.googleapis.com"
MODES = ("replay", "record", "off")
RESPONSE_HEADER_ALLOWLIST = ("content-type",)
VOLATILE_BODY_KEYS = frozenset({"labels"})
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})

# Anything that looks like personal data or a credential must never leave the
# process (live) or be written to a cassette.
DENY_PATTERNS = {
    "email": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    "phone": re.compile(r"\+\d{1,3}[\s-]?\(?\d{2,4}\)?[\s-]?\d{3,4}[\s-]?\d{3,4}"
                        r"|\b\d{3}[-.\s]\d{3}[-.\s]\d{4}\b"),
    "long_digit_string": re.compile(r"\d{9,}"),
    "aws_access_key": re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    "gcp_api_key": re.compile(r"AIza[0-9A-Za-z_\-]{35}"),
    "private_key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
}


class CassetteMiss(LookupError):
    """Replay found no recorded answer for a request."""


class GuardViolation(RuntimeError):
    """A live-run guard refused a request (host, cap, deny pattern, wall time)."""


class QuotaExhausted(RuntimeError):
    """The provider kept answering 429 after the allowed retries."""


def deny_matches(text: str) -> list[str]:
    return sorted(name for name, pattern in DENY_PATTERNS.items() if pattern.search(text))


def _strip(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _strip(v) for k, v in sorted(value.items()) if k not in VOLATILE_BODY_KEYS}
    if isinstance(value, list):
        return [_strip(v) for v in value]
    return value


def canonical_body(content: bytes) -> Any:
    if not content:
        return None
    try:
        return _strip(json.loads(content))
    except ValueError:
        return {"_sha256": hashlib.sha256(content).hexdigest()}


def fingerprint(method: str, path: str, content: bytes) -> str:
    canonical = json.dumps({"method": method.upper(), "path": path, "body": canonical_body(content)},
                           sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def usage_of(body: Any) -> dict[str, int | None]:
    usage = body.get("usageMetadata", {}) if isinstance(body, dict) else {}
    return {"input_tokens": usage.get("promptTokenCount"),
            "output_tokens": ((usage.get("candidatesTokenCount") or 0)
                              + (usage.get("thoughtsTokenCount") or 0)) if usage else None}


class CassetteTransport(httpx.AsyncBaseTransport):
    def __init__(self, mode: str = "replay", *, cassette: dict[str, Any] | None = None,
                 live: bool = False, upstream: httpx.AsyncBaseTransport | None = None,
                 secret: str | None = None, max_requests: int = 60, max_retries: int = 3,
                 backoff_seconds: float = 2.0, max_wall_seconds: float = 900.0,
                 sleep=asyncio.sleep, clock=time.monotonic, rng: random.Random | None = None):
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        if mode != "replay" and not live:
            raise GuardViolation(f"mode {mode!r} reaches the network and needs live=True")
        if mode != "replay" and upstream is None:
            raise ValueError("a live mode needs an upstream transport")
        if max_requests < 1:
            raise ValueError("max_requests must be at least 1")
        self.mode, self.live, self.upstream, self.secret = mode, live, upstream, secret
        self.max_requests, self.max_retries = max_requests, max_retries
        self.backoff_seconds, self.max_wall_seconds = backoff_seconds, max_wall_seconds
        self.sleep, self.clock, self.rng = sleep, clock, rng or random.Random()
        self.cassette = cassette or {"schema": SCHEMA, "entries": []}
        if self.cassette.get("schema") != SCHEMA:
            raise ValueError(f"unsupported cassette schema {self.cassette.get('schema')!r}")
        self._queues: dict[str, list[dict]] = defaultdict(list)
        for entry in self.cassette.get("entries", []):
            self._queues[entry["fingerprint"]].append(entry)
        self.entries: list[dict[str, Any]] = []
        self.network_requests = 0
        self.started = clock()
        self.context: dict[str, Any] = {}
        # Set when a live guard stops the run. E2A may turn the exception into a
        # FAILED result, so the runner reads this flag; later requests are refused.
        self.stopped: str | None = None
        self.misses: list[str] = []
        # Per case ("<case_id>#<repeat>"): network requests sent, and the exception class that escaped the
        # transport, if any. The report names them, so a lost case says why instead of only "FAILED".
        self.case_requests: dict[str, int] = defaultdict(int)
        self.transport_errors: dict[str, str] = {}

    def _case_key(self) -> str:
        return f"{self.context.get('case_id')}#{self.context.get('repeat')}"

    # ---------------------------------------------------------------- replay
    def _replay(self, request: httpx.Request, fp: str) -> httpx.Response:
        queue = self._queues.get(fp)
        if not queue:
            miss = f"no recorded answer for {request.method} {request.url.path} ({fp[:12]})"
            self.misses.append(miss)
            raise CassetteMiss(miss)
        entry = queue.pop(0)
        self.entries.append(entry)
        response = entry["response"]
        return httpx.Response(response["status"], headers=response["headers"],
                              content=json.dumps(response["body"]).encode(), request=request)

    # ---------------------------------------------------------------- live
    def _check_live(self, request: httpx.Request) -> None:
        if request.url.scheme != "https" or request.url.host != GEMINI_API_HOST:
            raise GuardViolation(f"host {request.url.host!r} is not the Gemini API host")
        if self.clock() - self.started > self.max_wall_seconds:
            raise GuardViolation("max wall time reached")
        found = deny_matches(request.content.decode("utf-8", "replace"))
        if found:
            raise GuardViolation(f"request body matches deny patterns {found}; synthetic data only")

    async def _forward(self, request: httpx.Request) -> tuple[httpx.Response, int]:
        attempt = 0
        while True:
            if self.network_requests >= self.max_requests:
                raise GuardViolation(f"request cap of {self.max_requests} reached")
            if self.clock() - self.started > self.max_wall_seconds:
                raise GuardViolation("max wall time reached")
            self.network_requests += 1
            self.case_requests[self._case_key()] += 1
            try:
                response = await self.upstream.handle_async_request(request)
                await response.aread()
            except httpx.TransportError as exc:
                # A refused or dropped connection (seen from Cloud Shell) is retried like a 5xx answer.
                if attempt >= self.max_retries:
                    raise
                attempt += 1
                await self.sleep(self.backoff_seconds * (2 ** (attempt - 1)) * (0.5 + self.rng.random()))
                continue
            if response.status_code not in RETRY_STATUSES or attempt >= self.max_retries:
                if response.status_code == 429:
                    raise QuotaExhausted("Gemini API kept answering 429 (free-tier quota)")
                return response, attempt
            delay = self.backoff_seconds * (2 ** attempt) * (0.5 + self.rng.random())
            attempt += 1
            await self.sleep(delay)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        content = await request.aread()
        fp = fingerprint(request.method, request.url.path, content)
        if self.mode == "replay":
            return self._replay(request, fp)
        if self.stopped:
            raise GuardViolation(f"run stopped: {self.stopped}")
        started = self.clock()
        try:
            self._check_live(request)
            response, retries = await self._forward(request)
        except (GuardViolation, QuotaExhausted) as exc:
            self.stopped = str(exc)
            self.transport_errors[self._case_key()] = type(exc).__name__
            raise
        except Exception as exc:
            self.transport_errors[self._case_key()] = type(exc).__name__
            raise
        body_bytes = response.content
        try:
            body = json.loads(body_bytes) if body_bytes else None
        except ValueError:
            body = {"_non_json": body_bytes.decode("utf-8", "replace")}
        headers = {k: v for k, v in response.headers.items() if k.lower() in RESPONSE_HEADER_ALLOWLIST}
        entry = {"fingerprint": fp, "method": request.method, "path": request.url.path,
                 "request_body": canonical_body(content),
                 "response": {"status": response.status_code, "headers": headers, "body": body},
                 "meta": {"recorded_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                          "latency_ms": round((self.clock() - started) * 1000, 1),
                          "retries": retries, "usage": usage_of(body), **self.context}}
        self.entries.append(entry)
        return httpx.Response(response.status_code, headers=headers, content=body_bytes, request=request)

    # ---------------------------------------------------------------- persistence
    def to_cassette(self, header: dict[str, Any]) -> dict[str, Any]:
        return {"schema": SCHEMA, "note": NOTE, **header, "entries": self.entries}

    def save(self, path: Path, header: dict[str, Any]) -> Path:
        data = self.to_cassette(header)
        text = json.dumps(data, indent=1, sort_keys=True)
        if self.secret and self.secret in text:
            raise GuardViolation("refusing to save: the cassette contains the API key")
        # Hashes (fingerprints, git SHA) are metadata; scan the exchanged data.
        found = deny_matches(json.dumps([[e.get("request_body"), e["response"]["body"]]
                                         for e in self.entries]))
        if found:
            raise GuardViolation(f"refusing to save: cassette matches deny patterns {found}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n")
        return path


def load_cassette(path: Path) -> dict[str, Any]:
    data = json.loads(Path(path).read_text())
    if data.get("schema") != SCHEMA:
        raise ValueError(f"unsupported cassette schema {data.get('schema')!r}")
    return data
