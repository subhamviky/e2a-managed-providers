"""Require the offline contract tests to fail for each known single-line mutation.

Run from the repository root:

    python -m examples.concrete_agents.mutation_guard

For every mutation the script copies ``examples/concrete_agents`` and
``e2a_managed`` into a fresh temporary directory, replaces the target text
(which must occur exactly once), and runs the same unittest discovery as CI.
The working tree is never modified. It exits non-zero if the unmutated copy
fails, a target is missing or ambiguous (so a refactor cannot silently
disable a guard), or a mutation survives (the tests still pass).
"""
import argparse
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = Path("examples/concrete_agents")
COPIED = (PACKAGE, Path("e2a_managed"), Path("deploy/gcp/cloudrun"),
          Path("docs/design/evidence"))       # reports that committed live cassettes must have
TEST_COMMAND = (sys.executable, "-m", "unittest", "discover", "-s", str(PACKAGE),
                "-p", "test_*.py")


@dataclass(frozen=True)
class Mutation:
    name: str
    path: str
    old: str
    new: str


MUTATIONS = (
    Mutation("grounded_rag tenant filter", "grounded_rag.py",
             'if doc["tenant"] != tenant or not doc["active"]:',
             'if not doc["active"]:'),
    Mutation("decision_agent absolute value", "agents.py",
             'needs_approval = abs(item["delta"]) > 10',
             'needs_approval = item["delta"] > 10'),
    Mutation("mcp_wire tenant binding", "mcp_wire.py",
             "if not tenant or tenant != self._discovery_tenant or name not in self._catalog:",
             "if not tenant or name not in self._catalog:"),
    Mutation("model_tool_agent batch cap", "model_tool_agent.py",
             "if type(limit) is not int or not 1 <= limit <= 20:",
             "if type(limit) is not int or not 1 <= limit:"),
    Mutation("governed/rag_agent namespace filter", "governed/rag_agent.py",
             'if doc["active"] and namespace == "rag_" + doc["tenant"]]',
             'if doc["active"]]'),
    Mutation("governed/rag_agent active filter", "governed/rag_agent.py",
             'if doc["active"] and namespace == "rag_" + doc["tenant"]]',
             'if namespace == "rag_" + doc["tenant"]]'),
    Mutation("governed/llm_agent validate_proposal call", "governed/llm_agent.py",
             "        validate_proposal(parsed, invoice)\n",
             "        pass\n"),
    Mutation("governed/registry role check", "governed/registry.py",
             ' and "finance_read" in identity.roles',
             ""),
    Mutation("governed/registry allowlist check", "governed/registry.py",
             "return is_allowed_tenant(identity.tenant_id) and ",
             "return "),
    Mutation("governed/tool_agent budget reservation", "governed/tool_agent.py",
             'with self.budget.reserve("tool", depth=1, cost_micros=0):',
             "if True:"),
    Mutation("governed/mcp_agent tenant propagation", "governed/mcp_agent.py",
             "args.model_dump(), tenant_id=ctx.tenant_id,",
             'args.model_dump(), tenant_id="alpha",'),
    Mutation("governed/contracts.invoice_for tenant check", "governed/contracts.py",
             'if row["tenant"] == ctx.tenant_id and row["id"] == args.invoice_id:',
             'if row["id"] == args.invoice_id:'),
    # B1: a zero-delta invoice must complete as a no-discrepancy decision.
    Mutation("governed/deterministic_decision no-discrepancy outcome",
             "governed/deterministic_decision.py",
             "        if not decisions:\n",
             "        if False:\n"),
    # B2: the requester must be the verified identity subject.
    Mutation("governed/deterministic_decision requester", "governed/deterministic_decision.py",
             'state["requested_by"] = self.identity.subject',
             'state["requested_by"] = "analyst"'),
    # B3: the selected profile and binder must reach build_profile_llm.
    Mutation("governed/llm_agent profile pass-through", "governed/llm_agent.py",
             "build_profile_llm(self.profile, simulated_factory=self.factory,",
             'build_profile_llm("simulated", simulated_factory=self.factory,'),
    Mutation("governed/llm_agent binder pass-through", "governed/llm_agent.py",
             "bind_profile=self.bind_profile)",
             "bind_profile=None)"),
    Mutation("governed/llm_agent JSON error mapping", "governed/llm_agent.py",
             'raise AgentError("model output is not valid JSON") from exc',
             "raise"),
    # B4: retrieved text must never be echoed in the body.
    Mutation("governed/rag_agent no echo of retrieved text", "governed/rag_agent.py",
             'candidate = {"answer": "See the matching policy records.",',
             'candidate = {"answer": " ".join(doc["text"] for doc in docs),'),
    # B5: HTTPS-only MCP URL and no empty-token fallback.
    Mutation("governed/mcp_agent HTTPS-only URL", "governed/mcp_agent.py",
             'return (parsed.scheme == "https" and bool(host)',
             'return (parsed.scheme in ("https", "http") and bool(host)'),
    Mutation("governed/mcp_agent empty token refusal", "governed/mcp_agent.py",
             "if not isinstance(token, str) or not token.strip():",
             "if False:"),
    # Per-tenant MCP sessions: token, client session and allowlist follow ctx.tenant_id.
    Mutation("governed/mcp_agent tenant-bound token", "governed/mcp_agent.py",
             "token = self.token_provider(ctx.tenant_id)",
             'token = self.token_provider("alpha")'),
    Mutation("governed/mcp_agent session per tenant", "governed/mcp_agent.py",
             "tool = self.session(ctx.tenant_id)",
             'tool = self.session("alpha")'),
    Mutation("governed/mcp_agent session allowlist", "governed/mcp_agent.py",
             "        if not is_allowed_tenant(tenant_id):\n",
             "        if False:\n"),
    # Quote-span grounding for finance.policy.answer.
    Mutation("output_checks quote citation retrieved", "output_checks.py",
             "        if citation not in texts:\n",
             "        if False:\n"),
    Mutation("output_checks quote exact span of cited doc", "output_checks.py",
             "or quote not in texts[citation]:",
             'or quote not in " ".join(texts.values()):'),
    Mutation("output_checks statement supported by quote", "output_checks.py",
             "if not words or not words <= _content_words(quote):",
             "if not words:"),
    Mutation("governed/rag_agent answer validates claims", "governed/rag_agent.py",
             'return {"claims": validate_quote_spans(candidate, docs)}',
             'return {"claims": candidate["claims"]}'),
    # Gemini record/replay: replay-only unless live, Gemini API host, deny list,
    # request cap, and nothing secret written to a cassette.
    Mutation("evals/cassette live required for network modes", "evals/cassette.py",
             'if mode != "replay" and not live:',
             "if False:"),
    Mutation("evals/cassette Gemini API host only", "evals/cassette.py",
             'if request.url.scheme != "https" or request.url.host != GEMINI_API_HOST:',
             "if False:"),
    Mutation("evals/cassette deny list before sending", "evals/cassette.py",
             'found = deny_matches(request.content.decode("utf-8", "replace"))',
             "found = []"),
    Mutation("evals/cassette request cap", "evals/cassette.py",
             "if self.network_requests >= self.max_requests:",
             "if False:"),
    Mutation("evals/cassette response header allowlist", "evals/cassette.py",
             "if k.lower() in RESPONSE_HEADER_ALLOWLIST}",
             "}"),
    Mutation("evals/cassette key never saved", "evals/cassette.py",
             "if self.secret and self.secret in text:",
             "if False:"),
    # JWT lifetime cap (PyJWT itself enforces exp, iat and nbf).
    Mutation("jwt_gateway lifetime cap", "jwt_gateway.py",
             "if not 0 < expires - issued <= max_lifetime_seconds:",
             "if not 0 < expires - issued:"),
    Mutation("jwt_gateway lifetime cap bounds", "jwt_gateway.py",
             "or not 1 <= max_lifetime_seconds <= MAX_LIFETIME_CEILING_SECONDS):",
             "or not 1 <= max_lifetime_seconds):"),
    # Cloud Run entry point: fail-closed settings and the request body cap.
    Mutation("a2a_cloud_run HTTPS public URL", "a2a_cloud_run.py",
             'if not public_url.startswith("https://") or not validate_endpoint(public_url):',
             "if not validate_endpoint(public_url):"),
    Mutation("a2a_cloud_run private key refused", "a2a_cloud_run.py",
             '    if "PRIVATE KEY" in key:\n',
             "    if False:\n"),
    Mutation("a2a_cloud_run declared body length cap", "a2a_cloud_run.py",
             "if not value.isdigit() or int(value) > max_bytes:",
             "if not value.isdigit():"),
    Mutation("a2a_cloud_run streamed body cap", "a2a_cloud_run.py",
             "            if size > max_bytes:\n",
             "            if False:\n"),
)


def _copy_tree(target: Path) -> None:
    for relative in COPIED:
        shutil.copytree(ROOT / relative, target / relative,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".coverage"))


def _run_tests(cwd: Path, timeout: float) -> subprocess.CompletedProcess:
    return subprocess.run(TEST_COMMAND, cwd=cwd, capture_output=True, text=True,
                          timeout=timeout, env=None)


def _failed_tests(output: str, limit: int = 3) -> list[str]:
    lines = [line for line in output.splitlines() if line.startswith(("FAIL:", "ERROR:"))]
    return lines[:limit]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--only", help="run only mutations whose name contains this text")
    parser.add_argument("--timeout", type=float, default=120.0)
    args = parser.parse_args(argv)
    selected = [m for m in MUTATIONS if not args.only or args.only in m.name]
    started = time.monotonic()
    problems = []
    with tempfile.TemporaryDirectory(prefix="mutation-guard-") as tmp:
        pristine = Path(tmp) / "pristine"
        _copy_tree(pristine)
        baseline = _run_tests(pristine, args.timeout)
        if baseline.returncode != 0:
            print("BASELINE FAILED: the unmutated copy does not pass\n" + baseline.stderr[-2000:])
            return 2
        print(f"baseline passes ({len(selected)} mutations to check)")
        for index, mutation in enumerate(selected):
            work = Path(tmp) / f"m{index}"
            shutil.copytree(pristine, work)
            target = work / PACKAGE / mutation.path
            source = target.read_text()
            count = source.count(mutation.old)
            if count != 1:
                problems.append(mutation.name)
                print(f"TARGET {'MISSING' if count == 0 else 'AMBIGUOUS'} ({count}): "
                      f"{mutation.name} in {mutation.path}")
                continue
            target.write_text(source.replace(mutation.old, mutation.new))
            try:
                run = _run_tests(work, args.timeout)
            except subprocess.TimeoutExpired:
                print(f"killed (timeout): {mutation.name}")
                continue
            finally:
                shutil.rmtree(work, ignore_errors=True)
            if run.returncode == 0:
                problems.append(mutation.name)
                print(f"SURVIVED: {mutation.name}")
            else:
                summary = run.stderr.strip().splitlines()[-1] if run.stderr.strip() else "failed"
                print(f"killed: {mutation.name}: {summary}")
                for line in _failed_tests(run.stderr):
                    print("    " + line)
    elapsed = time.monotonic() - started
    if problems:
        print(f"{len(problems)} mutation guard problem(s) in {elapsed:.1f}s: {', '.join(problems)}")
        return 1
    print(f"all {len(selected)} mutations killed in {elapsed:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
