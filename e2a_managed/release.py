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
    the deployment metadata then says NOT_EVALUATED, E2A's report says NOT_CONFIGURED for the stage,
    and the score is empty. The first setting covers the RAG evaluation alone, and only a clear "false"
    switches it off;
  * the attack cases of the dynamic security stage are the project's: this package has none, so the stage
    is NOT_CONFIGURED and the release INCOMPLETE (EMP-055) until a subclass implements
    `_run_dynamic_security_checks` (True: all cases passed, False: one failed; any other answer is an error). A project without cases
    opts out with `release_gate_allow_missing_evals: true`; the stage still says NOT_CONFIGURED.

Each cloud subclass maps `_compile_artifact` to its registry (ECR / ACR / Artifact
Registry) and `_execute_deployment_rollout` to its rollout (Lambda/ECS alias shift,
Container Apps revisions, Cloud Run traffic split). In this repository both describe
the step and return its metadata; the GitHub Actions workflow per cloud does the work.
"""
import math
import os
import subprocess
import sys
from decimal import Decimal
from numbers import Real
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Union

from e2a import BasePipeline, resolve_config
from e2a.pipeline import NOT_CONFIGURED

from .bindings import bindings_from_profile
from .capabilities import Capability
from .config_keys import required_unless_false, strict_bool
from .lifecycle import ModelRetired, check_profile
from .observability import masked_entry


_ALLOW, _ALLOW_ENV = "release_gate_allow_missing_evals", "E2A_RELEASE_GATE_ALLOW_MISSING_EVALS"


class _AnswerOnce:
    """The answer to the one question whether evaluations may be missing, which E2A asks right after the
    attack cases. With the answer it takes itself out of the caller's config, which is as it was before."""

    def __init__(self, config: Dict[str, Any], answer: bool) -> None:
        self._config, self._answer, self._before = config, answer, {k: v for k, v in config.items() if k == _ALLOW}
        config[_ALLOW] = self

    def __bool__(self) -> bool:
        self._config.pop(_ALLOW, None)
        self._config.update(self._before)
        return self._answer


def _score(value: Any) -> float:
    """The score of an evaluation: a number, NaN when it could not score. True or infinity would pass any threshold."""
    if isinstance(value, bool) or not isinstance(value, (Real, Decimal)) or math.isinf(value):
        raise ValueError(f"the RAG evaluation must return a finite number, got {value!r}")
    return float(value)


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
        self._rag_eval_optional = False

    def _rag_eval_required(self, config: Dict[str, Any], kwargs: Dict[str, Any]) -> bool:
        try:                                 # E2A casts only an environment variable, not a value of a config
            return required_unless_false(resolve_config("release_rag_eval_required", {**self.config, **config}, kwargs))
        except ValueError as e:
            raise ValueError(f"release_rag_eval_required (RELEASE_RAG_EVAL_REQUIRED): {e}") from None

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

    def _allows_missing(self, config: Dict[str, Any], kwargs: Dict[str, Any]) -> bool:
        """release_gate_allow_missing_evals, read strictly: E2A casts only an environment variable, so the text
        "false" from a project, a run or a call was true."""
        merged = {**self.config, **config}
        try:
            value = resolve_config(_ALLOW, merged, kwargs)
            if kwargs.get(_ALLOW) is None and merged.get(_ALLOW) is None:
                value = os.environ.get(_ALLOW_ENV, value)                 # the cast hides an unknown word
            return strict_bool(value)
        except ValueError as e:
            raise ValueError(f"{_ALLOW} ({_ALLOW_ENV}): {e}") from None

    def _scan_for_secrets(self, config, **kwargs) -> List[str]:
        """E2A's first step of a run, before any stage: both opt-outs must be clear, and the answers of the two
        evaluation hooks, a project's own ones too, are checked in this run."""
        for hook in ("_run_rag_eval", "_run_dynamic_security_checks"):
            self.__dict__.pop(hook, None)                    # left by a run that ended before it
        self._rag_eval_optional = not self._rag_eval_required(config, kwargs)
        self._allows_missing(config, kwargs)
        self._check_the_answers()
        return super()._scan_for_secrets(config, **kwargs)

    def _run_rag_eval(self, config, **kwargs) -> Union[float, str]:
        self.rag_evaluation = "NOT_EVALUATED"
        score = _score(self.rag_eval(config)) if self.rag_eval else math.nan
        if math.isnan(score):
            return NOT_CONFIGURED                # nothing was measured: INCOMPLETE, unless the project opted out
        self.rag_evaluation = "EVALUATED"
        return score

    def _check_the_answers(self) -> None:
        """E2A has one setting for every missing evaluation, and reads it from the run, not from the project's
        config. `release_rag_eval_required: false` lets only the RAG evaluation be missing, so the answer
        depends on the attack cases: for this run their hook gives it."""
        evaluate, attack, missing = self._run_rag_eval, self._run_dynamic_security_checks, []

        def rag_eval(config: Dict[str, Any], **kwargs: Any) -> Union[float, str]:
            self.__dict__.pop("_run_rag_eval", None)
            score = evaluate(config, **kwargs)
            if isinstance(score, str) and score == NOT_CONFIGURED:
                missing.append("ragas_gate")
                return score
            return _score(score)

        def attacks(config: Dict[str, Any], **kwargs: Any) -> Union[bool, str]:
            self.__dict__.pop("_run_dynamic_security_checks", None)
            result = attack(config, **kwargs)
            none_ran = isinstance(result, str) and result == NOT_CONFIGURED
            if not none_ran and not isinstance(result, bool):
                raise ValueError(f"_run_dynamic_security_checks must return True, False or NOT_CONFIGURED, got {result!r}")
            if result and (none_ran or missing):             # E2A asks now
                allowed = self._allows_missing(config, kwargs)
                if kwargs.get(_ALLOW) is None:
                    _AnswerOnce(config, allowed or (not none_ran and self._rag_eval_optional))
                elif kwargs[_ALLOW] and not allowed:         # E2A would take this text for true, and it cannot be replaced
                    raise ValueError(f"evaluations are missing, and {_ALLOW}={kwargs[_ALLOW]!r} of the call does not "
                                     "allow that. Pass False, not a text")
            return result
        self._run_rag_eval, self._run_dynamic_security_checks = rag_eval, attacks

    def _flush_logs(self, message_log, config=None, **kwargs) -> None:
        """The local log of a run, masked as ManagedObservability does. The report keeps the entries as they are."""
        super()._flush_logs([masked_entry(entry) for entry in message_log or []], config, **kwargs)

    def _incomplete_reason(self, stages) -> str:
        others = [s for s in stages if s != "ragas_gate"]
        if others == stages or self._rag_eval_optional:
            return super()._incomplete_reason(others)
        return (("the bound rag_eval returned NaN, so it could not score" if self.rag_eval else
                 "no rag_eval function is bound, so the RAG evaluation was not run")
                + ". Bind rag_eval=<callable returning the faithfulness score> on the pipeline, or set "
                "release_rag_eval_required to false when there is nothing to evaluate."
                + (" Also: " + super()._incomplete_reason(others) if others else ""))

    def _compile_artifact(self, artifact_name, config, **kwargs) -> bool:
        """The image is built and pushed by the cloud's workflow (docker build/push with
        OIDC); here the step only checks the artifact is one the matrix knows."""
        return artifact_name in self.required_artifact_matrix

    def _run_dynamic_security_checks(self, config, **kwargs) -> Union[bool, str]:
        """No attack case ran here, which is not a pass (EMP-055). A project with cases overrides this."""
        return NOT_CONFIGURED

    def _execute_deployment_rollout(self, strategy, config, **kwargs) -> dict:
        return {"strategy": strategy, "rollout": self.rollout, "profile": self.profile,
                "rag_evaluation": self.rag_evaluation}
