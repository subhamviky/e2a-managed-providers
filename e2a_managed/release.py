"""CI/CD: E2A's seven-stage release gate, with the managed-provider checks added.

BasePipeline runs: static security -> tests -> capacity budget -> scaffold contracts ->
RAG eval gate -> artifact matrix -> dynamic security -> rollout. For a managed-provider
deployment two checks matter that a simulated build never needed:

  * the profile's bindings can be built and provide every required feature
    (Bindings.verify), checked in the static stage, before anything is deployed;
  * no configured model id is past its published retirement date (lifecycle.check_profile,
    also in the static stage); ids retiring soon are reported in `lifecycle_findings`;
  * the RAG/answer evaluation runs against the bound provider when credentials exist
    (live), and against the offline wire replay otherwise; CI marks which one ran.
    With no `rag_eval` bound, or one that returns NaN because it cannot score, the release is
    INCOMPLETE (E2A v1.23.0) and nothing is rolled out: an evaluation that never ran is not a
    perfect score. A project with nothing to evaluate opts out with one setting, either
    `release_rag_eval_required: false` or E2A's own `release_gate_allow_missing_evals: true`;
    the deployment metadata then says NOT_EVALUATED and the score is NaN.

Each cloud subclass maps `_compile_artifact` to its registry (ECR / ACR / Artifact
Registry) and `_execute_deployment_rollout` to its rollout (Lambda/ECS alias shift,
Container Apps revisions, Cloud Run traffic split). In this repository both describe
the step and return its metadata; the GitHub Actions workflow per cloud does the work.
"""
import math
import subprocess
import sys
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Union

from e2a import BasePipeline, resolve_config
from e2a.pipeline import NOT_CONFIGURED

from .bindings import bindings_from_profile
from .capabilities import Capability
from .lifecycle import ModelRetired, check_profile


class ManagedReleasePipeline(BasePipeline):
    capabilities: FrozenSet[str] = frozenset({Capability.RELEASE_PIPELINE})
    registry: str = "registry"
    rollout: str = "rollout"
    rag_evaluation: str = "NOT_EVALUATED"

    def __init__(self, config: Optional[Dict[str, Any]] = None, profile: Optional[str] = None,
                 test_command: Optional[List[str]] = None,
                 rag_eval: Optional[Callable[[Dict[str, Any]], float]] = None) -> None:
        super().__init__()
        self.config = dict(config or {})
        self.profile = profile
        self.test_command = test_command or [sys.executable, "-m", "pytest", "-q"]
        self.rag_eval = rag_eval
        self.lifecycle_findings: List[Dict[str, Any]] = []

    def _run_static_security_scans(self, config, **kwargs) -> bool:
        cfg = {**self.config, **config}
        secrets = [k for k, v in cfg.items() if isinstance(v, str) and k.endswith(("_key", "_secret", "_token"))
                   and v and not v.startswith("${")]
        if secrets:
            raise ValueError(f"literal secrets in the release config: {sorted(secrets)}")
        if self.profile:                     # every seam builds and every required feature is provided
            bindings_from_profile(self.profile, overrides=kwargs.get("binding_overrides"), verify=True)
            self.lifecycle_findings = check_profile(self.profile, kwargs.get("binding_overrides"),
                                                    today=kwargs.get("today"))
            retired = [f for f in self.lifecycle_findings if f["status"] == "RETIRED"]
            if retired:
                raise ModelRetired("; ".join(f"{f['key']}={f['model']} retired on {f['platform']} on {f['retires']}"
                                             + (f" (replacement: {f['replacement']})" if f.get("replacement") else "")
                                             for f in retired))
        return True

    def _execute_test_suite(self, config, **kwargs) -> bool:
        if kwargs.get("skip_tests"):
            return True
        return subprocess.run(self.test_command, check=False).returncode == 0

    def _run_rag_eval(self, config, **kwargs) -> Union[float, str]:
        self.rag_evaluation = "NOT_EVALUATED"
        score = float(self.rag_eval(config)) if self.rag_eval else math.nan
        if not math.isnan(score):
            self.rag_evaluation = "EVALUATED"
            return score
        cfg = {**self.config, **config}
        if resolve_config("release_rag_eval_required", cfg, kwargs) \
                and not resolve_config("release_gate_allow_missing_evals", cfg, kwargs):
            return NOT_CONFIGURED                # E2A ends the run as INCOMPLETE before the rollout
        return math.nan                          # opted out: no score, and NaN is below no threshold

    def _incomplete_reason(self, stages) -> str:
        if "ragas_gate" not in stages:
            return super()._incomplete_reason(stages)
        others = [s for s in stages if s != "ragas_gate"]
        return (("the bound rag_eval returned NaN, so it could not score" if self.rag_eval else
                 "no rag_eval function is bound, so the RAG evaluation was not run")
                + ". Bind rag_eval=<callable returning the faithfulness score> on the pipeline, or set "
                "release_rag_eval_required to false when there is nothing to evaluate."
                + (" Also: " + super()._incomplete_reason(others) if others else ""))

    def _compile_artifact(self, artifact_name, config, **kwargs) -> bool:
        """The image is built and pushed by the cloud's workflow (docker build/push with
        OIDC); here the step only checks the artifact is one the matrix knows."""
        return artifact_name in self.required_artifact_matrix

    def _run_dynamic_security_checks(self, config, **kwargs) -> bool:
        return True

    def _execute_deployment_rollout(self, strategy, config, **kwargs) -> dict:
        return {"strategy": strategy, "rollout": self.rollout, "profile": self.profile,
                "rag_evaluation": self.rag_evaluation}
