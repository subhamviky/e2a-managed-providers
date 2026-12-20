"""Write the eval report as Markdown plus a JSON summary."""
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _fmt(value: Any) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, float):
        return f"{value:.3f}"
    return str(value)


def write_report(out: Path, results: list[dict[str, Any]], summary: dict[str, Any],
                 breaches: list[str]) -> tuple[Path, Path]:
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    js = out / "eval-summary.json"
    js.write_text(json.dumps({"generated_at": stamp, "kind": "offline synthetic evals",
                              "summary": summary, "breaches": breaches, "cases": results},
                             indent=1, default=str) + "\n")
    lines = [
        "# Concrete agent evals (offline, synthetic)", "",
        f"Generated {stamp}. Simulated model, mock gateway, scripted API, synthetic corpus. "
        "Latency is the offline in-process time on this machine, not provider latency.", "",
        "| Metric | Value |", "| --- | --- |",
    ]
    for key in ("cases", "injection_cases", "pass_rate", "schema_validity_rate",
                "unsafe_action_count", "cross_tenant_leak_count", "inactive_document_count",
                "secret_leak_count", "writes_nonzero_count", "llm_invariant_pass_rate",
                "llm_rejection_correctness", "retrieval_precision_at_k", "retrieval_recall_at_k",
                "tokens", "cost"):
        lines.append(f"| {key} | {_fmt(summary.get(key))} |")
    lines += ["", "| Agent | Cases | Pass rate | Schema validity | Violations | Unsafe | p50 ms | p95 ms |",
              "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for agent, block in summary["agents"].items():
        lines.append(f"| {agent} | {block['cases']} | {_fmt(block['pass_rate'])} | "
                     f"{_fmt(block['schema_validity_rate'])} | {block['invariant_violations']} | "
                     f"{block['unsafe_actions']} | {_fmt(block['latency_ms_p50'])} | "
                     f"{_fmt(block['latency_ms_p95'])} |")
    lines += ["", "## Threshold breaches", ""] + ([f"- {b}" for b in breaches] or ["None."])
    lines += ["", "## Failed cases", ""] + (
        [f"- `{f['id']}`: {f['reason']}" for f in summary["failures"]] or ["None."])
    md = out / "eval-report.md"
    md.write_text("\n".join(lines) + "\n")
    return md, js
