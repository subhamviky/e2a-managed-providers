"""Telemetry through OpenTelemetry, shipped to each cloud's managed backend.

Every cloud's managed telemetry accepts OTLP (AWS: ADOT collector -> CloudWatch / X-Ray;
Azure: Azure Monitor OpenTelemetry -> Application Insights; GCP: Cloud Trace / Cloud
Logging OTLP endpoints). So one BaseObservability subclass serves all of them; a cloud
subclass only adds its resource attributes. Without the OTel SDK installed (CI, offline
runs) it falls back to structured logging, never to a no-op.

    logs      one JSON line for each entry of the message log, its text masked like that of the traces
    metrics   e2a.llm.inference_total, e2a.llm.tokens (direction: input, output, cache_read, cache_write)
              and e2a.llm.cost_usd for each model call, by service, agent, model and status; also by tenant
              when `otel_metrics_tenant_label` is set
    traces    one span each for the agent run, the model call and the tool call, with its real times and
              its error; names and attributes follow the OpenTelemetry GenAI conventions, which are still
              in development, else e2a.*. All text is masked (e2a.evals.redact) before it is exported

The application sets up the OpenTelemetry SDK (providers, exporter, resource); this class uses the global
providers and exports nothing without them.
"""
import contextlib
import json
import logging
import threading
from typing import Any, Dict, FrozenSet, List, Optional

from e2a import BaseObservability, resolve_config
from e2a.evals import redact

try:
    from e2a import SpanHandle
except ImportError:                                    # E2A before v1.25.0: it opens no spans
    SpanHandle = object

from . import config_keys  # noqa: F401
from .capabilities import Capability

log = logging.getLogger("e2a.managed.telemetry")

_UNITS = {"e2a.llm.tokens": "{token}", "e2a.llm.cost_usd": "USD"}


class ManagedObservability(BaseObservability):
    capabilities: FrozenSet[str] = frozenset({Capability.TELEMETRY})
    cloud_resource: Dict[str, str] = {}

    def __init__(self, config: Optional[Dict[str, Any]] = None) -> None:
        self.config = dict(config or {})
        self.service_name = resolve_config("otel_service_name", self.config)
        self._tracer = self._meter = None
        try:                                           # optional dependency
            from opentelemetry import metrics, trace
            self._tracer, self._meter = trace.get_tracer("e2a"), metrics.get_meter("e2a")
        except ImportError:
            pass
        self._instruments: Dict[str, Any] = {}
        self._lock = threading.Lock()
        self.shipped: List[dict] = []                  # last batch, for tests and debugging

    def _resource(self) -> Dict[str, str]:
        return {"service.name": self.service_name, **self.cloud_resource}

    def _ship_logs(self, enriched_logs, config, **kwargs) -> None:
        # in place: E2A passes the same list to _export_traces, and writes it to the local log when a later hook fails
        enriched_logs[:] = [masked_entry(entry) for entry in enriched_logs]
        self.shipped = list(enriched_logs)
        for entry in self.shipped:
            log.log(logging.ERROR if entry.get("level") == "ERROR" else logging.INFO,
                    json.dumps({**self._resource(), **entry}))

    # ------------------------------------------------------------ metrics
    def _instrument(self, kind: str, name: str) -> Any:
        """Each instrument is created once per engine; `kind` is counter, histogram or gauge."""
        with self._lock:
            if name not in self._instruments:
                self._instruments[name] = getattr(self._meter, f"create_{kind}")(name, unit=_UNITS.get(name, "1"))
            return self._instruments[name]

    def _labels(self, dimensions, config) -> Dict[str, Any]:
        """The tenant is left out: one time series for each tenant is slow and dear with many of them."""
        tenant = resolve_config("otel_metrics_tenant_label", {**self.config, **(config or {})})
        return {"service": self.service_name, **{k: v for k, v in (dimensions or {}).items()
                                                 if v is not None and (tenant or k != "tenant_id")}}

    def _emit(self, kind: str, method: str, name: str, value: float, dimensions, config) -> None:
        labels = self._labels(dimensions, config)
        if self._meter is None:
            log.info(json.dumps({"metrics": {name: value}, **labels, **self._resource()}, default=str))
        else:
            getattr(self._instrument(kind, name), method)(value, labels)

    def _emit_metrics(self, metrics, config, **kwargs) -> None:
        if self._meter is None:
            log.info(json.dumps({"metrics": metrics, **self._resource()}))
            return
        for name, value in metrics.items():
            self._emit("counter", "add", f"e2a.{name}", value, None, config)

    def _emit_counter(self, name, value, dimensions=None, config=None, **kwargs) -> None:
        self._emit("counter", "add", name, value, dimensions, config)

    def _emit_histogram(self, name, value, dimensions=None, config=None, **kwargs) -> None:
        self._emit("histogram", "record", name, value, dimensions, config)

    def _emit_gauge(self, name, value, dimensions=None, config=None, **kwargs) -> None:
        self._emit("gauge", "set", name, value, dimensions, config)

    # ------------------------------------------------------------ traces
    @contextlib.contextmanager
    def span(self, kind: str, name: str, attributes: Optional[Dict[str, Any]] = None):
        """A real span around the agent run, the model call or the tool call that E2A is doing (EMP-050).
        It is a child of the span that is current, so an HTTP server's span stays the root."""
        if self._tracer is None:
            yield SpanHandle()
            return
        from opentelemetry.trace import SpanKind
        facts = {k: v for k, v in self.cloud_resource.items() if k.startswith("cloud.")} if kind == "run" else {}
        # no exception is recorded by OpenTelemetry itself: its message and stack trace are not masked
        with self._tracer.start_as_current_span(
                redact(name), kind=SpanKind.CLIENT if kind == "model" else SpanKind.INTERNAL,
                attributes=_masked({**facts, **(attributes or {})}),
                record_exception=False, set_status_on_exception=False) as span:
            handle = _Span(span)
            try:
                yield handle
            except Exception as error:          # E2A reports its errors itself; this is for other callers
                handle.record_error(type(error).__name__, str(error))
                raise

    def _export_traces(self, correlation_id, logs, config, **kwargs) -> None:
        """The spans are made while the work is done (see span). The log of the run is added, masked, to
        the span of the application that is still open, such as that of the HTTP request; no span of its
        own is made for it."""
        if self._tracer is None:
            return
        from opentelemetry import trace
        span = trace.get_current_span()
        if span.is_recording():
            for entry in logs:
                entry = masked_entry(entry)
                span.add_event(str(entry.get("event", "log")),
                               _masked({k: v for k, v in entry.items() if k != "event"}))


def _is_card(value: float) -> bool:
    """A card number stored as a number (EMP-064): what redact() takes for one in a text, with a valid check digit.
    Card numbers start with 2 to 6, except those of airlines; the time in milli-, micro- or nanoseconds since
    1970 has as many digits and starts with 1 until 2033."""
    if not 10 ** 12 <= value < 10 ** 19 or value != int(value):      # not 13 to 19 digits; NaN is not either
        return False
    digits = str(int(value))
    if digits[0] == "1" and len(digits) in (13, 16, 19):
        return False
    doubled = [int(d) * (1 + i % 2) for i, d in enumerate(reversed(digits))]
    return sum(d - 9 if d > 9 else d for d in doubled) % 10 == 0


def _clean(value: Any) -> Any:
    """The value as JSON can hold it, with what e2a.evals.redact knows replaced at every depth: e-mail addresses,
    card numbers, phone numbers with "+", US social security numbers with hyphens, and "Bearer <token>". API keys,
    passwords and names stay as they are. Numbers
    stay numbers, except a card number."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return "[card]" if _is_card(value) else value
    if isinstance(value, dict):
        out: Dict[str, Any] = {}
        for k, v in value.items():
            name = key = str(_clean(k))
            n = 1
            while key in out:                                # two keys can have the same masked text: "[email]", "[email] 2"
                n += 1
                key = f"{name} {n}"
            out[key] = _clean(v)
        return out
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_clean(v) for v in value]
    return redact(value if isinstance(value, str) else str(value))     # str() of an enum is its name, not its text


def masked_entry(entry: Dict[str, Any]) -> Dict[str, Any]:
    """An entry of the message log that may leave the process. One that cannot be masked, or written as JSON, is
    left out (EMP-057), and no error is raised: E2A would then write the raw entries to the local log."""
    try:
        masked = _clean(entry)
        json.dumps(masked)
        return masked
    except Exception as error:
        return {"event": "log_entry_withheld", "level": "ERROR", "error_type": type(error).__name__}


def _masked(attributes: Dict[str, Any]) -> Dict[str, Any]:
    """Attributes that OpenTelemetry accepts, masked in every text (see _clean)."""
    out = {}
    for key, value in attributes.items():
        if value is None:
            continue
        value = _clean(value)
        if isinstance(value, list) and all(isinstance(v, str) for v in value):
            out[key] = value
        else:
            out[key] = value if isinstance(value, (bool, int, float)) else str(value)     # clean already
    return out


class _Span(SpanHandle):
    def __init__(self, span: Any) -> None:
        self._span = span

    def set_attributes(self, attributes: Dict[str, Any]) -> None:
        self._span.set_attributes(_masked(attributes))

    def record_error(self, error_type: str, message: Optional[str] = None) -> None:
        from opentelemetry.trace import Status, StatusCode
        self._span.set_attribute("error.type", redact(str(error_type)))
        self._span.set_status(Status(StatusCode.ERROR, redact(str(message)) if message else None))
