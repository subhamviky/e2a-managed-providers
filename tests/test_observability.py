"""EMP-049, EMP-050: metrics and spans through the OpenTelemetry SDK, read back in memory."""
import asyncio
import json
import logging
import time

import pytest
from e2a import BaseAgent
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode

from e2a_managed.clouds.aws.substrate import AWSObservability
from e2a_managed.observability import ManagedObservability
from e2a_managed.offline import offline_llm_service

from .test_delegated_runtimes import ReadOrder

PRICE = {"m": {"input_per_mtok": 5.0, "output_per_mtok": 25.0, "cache_read_per_mtok": 0.5}}
USAGE = {"input_tokens": 1000, "output_tokens": 200, "cache_read_input_tokens": 5000}


class Telemetry:
    """An engine on its own SDK providers: the global ones can be set only once per process."""

    def __init__(self, cls=AWSObservability, **config):
        self.reader, self.exporter, self.provider = InMemoryMetricReader(), InMemorySpanExporter(), TracerProvider()
        self.provider.add_span_processor(SimpleSpanProcessor(self.exporter))
        self.engine = cls({"otel_service_name": "orders", **config})
        self.engine._meter = MeterProvider([self.reader]).get_meter("e2a")
        self.engine._tracer = self.provider.get_tracer("e2a")

    def points(self, name):
        data = self.reader.get_metrics_data()
        return [(dict(p.attributes), getattr(p, "value", None) or getattr(p, "sum", None))
                for r in data.resource_metrics for s in r.scope_metrics for m in s.metrics if m.name == name
                for p in m.data.data_points]

    def spans(self):
        return {s.name: s for s in self.exporter.get_finished_spans()}


async def one_call(telemetry, **config):
    svc, _ = offline_llm_service("anthropic_bedrock", lambda m: {"text": "ok", "usage": USAGE}, model_id="m",
                                 model_price_table=PRICE, observability_engine=telemetry.engine, **config)
    return await svc.process_inference([{"role": "user", "content": "x"}], tenant_id="acme", agent_name="Router")


async def test_calls_tokens_and_cost_of_the_model_reach_the_metrics():
    telemetry = Telemetry()
    await one_call(telemetry)
    labels = {"service": "orders", "agent": "Router", "status": "SUCCESS", "model": "m"}
    assert telemetry.points("e2a.llm.inference_total") == [(labels, 1)]
    assert telemetry.points("e2a.llm.cost_usd") == [(labels, 0.0125)]
    tokens = {p["direction"]: n for p, n in telemetry.points("e2a.llm.tokens")}
    assert tokens == {"input": 1000, "output": 200, "cache_read": 5000}


async def test_the_tenant_is_a_label_only_when_a_setting_asks_for_it():
    for setting in (False, True):
        telemetry = Telemetry(otel_metrics_tenant_label=setting)
        await one_call(telemetry)
        for name in ("e2a.llm.inference_total", "e2a.llm.tokens", "e2a.llm.cost_usd"):
            assert all(p.get("tenant_id") == ("acme" if setting else None) for p, _ in telemetry.points(name))


async def test_each_instrument_is_created_once():
    telemetry, created = Telemetry(), []
    meter = telemetry.engine._meter
    for kind in ("create_counter", "create_histogram"):
        make = getattr(meter, kind)
        setattr(meter, kind, lambda name, make=make, **kw: created.append(name) or make(name, **kw))
    for _ in range(3):
        await one_call(telemetry)
        telemetry.engine.record_telemetry([{"level": "ERROR", "event": "x"}], "c1")
    assert sorted(created) == ["e2a.error_count", "e2a.llm.cost_usd", "e2a.llm.inference_total", "e2a.llm.tokens",
                               "e2a.total_tokens"]
    assert telemetry.points("e2a.error_count") == [({"service": "orders"}, 3)]


async def test_without_the_sdk_metrics_are_logged(caplog):
    caplog.set_level(logging.INFO, "e2a.managed.telemetry")
    telemetry = Telemetry()
    telemetry.engine._meter = telemetry.engine._tracer = None
    assert (await one_call(telemetry))["status"] == "SUCCESS"            # and a span that does nothing
    assert {"e2a.llm.cost_usd": 0.0125} in [json.loads(r.getMessage()).get("metrics") for r in caplog.records]


# ------------------------------------------------------------------ spans
class FailingLookup(ReadOrder):
    async def _send_request(self, *args, **kwargs):
        await asyncio.sleep(0.03)
        raise ConnectionError("no route for jane.doe@example.com, card 4111 1111 1111 1111")


class Clerk(BaseAgent):
    agent_name = "Clerk"

    def _prepare(self, state, ctx, io_read, messages):
        state["found"] = io_read.call("lookup", {"order_id": "x"})

    def _build_messages(self, state, ctx):
        return [{"role": "user", "content": state["query"]}]

    def _evaluate_output(self, response, state, ctx):
        return 1.0

    def _fallback(self, state, ctx):
        return {"text": "fallback"}

    def _handle_error(self, error, state, ctx):
        state["error"] = str(error)


def run_clerk(telemetry, tool, query="Where is my order?"):
    svc, _ = offline_llm_service("anthropic_bedrock", lambda m: {"text": "ok", "usage": USAGE}, model_id="m",
                                 model_price_table=PRICE)
    config = {"llm_service": svc, "tools": {"lookup": tool}, "observability_engine": telemetry.engine, "retries": 0}
    return Clerk().run({"query": query}, config, tenant_id="acme", correlation_id="corr-1")


def test_a_run_with_a_model_call_and_a_failed_tool_is_a_tree_of_three_spans():
    telemetry = Telemetry()
    before = time.time_ns()
    run_clerk(telemetry, FailingLookup())
    after = time.time_ns()
    spans = telemetry.spans()
    assert set(spans) == {"invoke_agent Clerk", "chat m", "execute_tool lookup"}
    run, model, tool = (spans[n] for n in ("invoke_agent Clerk", "chat m", "execute_tool lookup"))
    assert run.parent is None and {model.parent.span_id, tool.parent.span_id} == {run.context.span_id}
    assert len({s.context.trace_id for s in spans.values()}) == 1
    for child in (model, tool):                        # real times, inside those of the run
        assert before <= run.start_time <= child.start_time < child.end_time <= run.end_time <= after
    assert tool.end_time - tool.start_time >= 25_000_000 and tool.end_time <= model.start_time
    assert [n for n, s in spans.items() if s.status.status_code is StatusCode.ERROR] == ["execute_tool lookup"]
    assert tool.attributes["error.type"] and tool.attributes["gen_ai.tool.name"] == "lookup"
    assert model.kind is SpanKind.CLIENT and model.attributes["gen_ai.usage.output_tokens"] == 200
    assert model.attributes["e2a.cost_usd"] == 0.0125 and model.attributes["gen_ai.request.model"] == "m"
    assert run.attributes["gen_ai.operation.name"] == "invoke_agent" and run.attributes["cloud.provider"] == "aws"


def test_text_is_masked_before_the_export():
    telemetry = Telemetry()
    run_clerk(telemetry, FailingLookup(), "I am jane.doe@example.com")
    with telemetry.engine.span("tool", "execute_tool jane.doe@example.com", {
            "e2a.tenant_id": "jane.doe@example.com", "list": ["jane.doe@example.com"], "n": 1, "none": None,
            "mixed": [1, "jane.doe@example.com"]}) as span:
        span.set_attributes({"note": {"mail": "jane.doe@example.com"}})
        span.record_error("Bearer abcdefghijklmnopqrstuvwxyz", "jane.doe@example.com")
    with pytest.raises(ValueError):                    # not E2A's own use: the exception passes through the span
        with telemetry.engine.span("tool", "direct"):
            raise ValueError("card 4111 1111 1111 1111")
    exported = "".join(s.to_json() for s in telemetry.exporter.get_finished_spans())
    assert "jane.doe" not in exported and "4111" not in exported and "abcdefghij" not in exported
    assert "[email]" in exported and "[card]" in exported
    direct = telemetry.spans()["direct"]
    assert direct.status.status_code is StatusCode.ERROR and direct.attributes["error.type"] == "ValueError"
    assert direct.events == ()                         # OpenTelemetry's own exception event has the raw text


def test_the_log_of_a_run_makes_no_second_tree():
    telemetry = Telemetry()
    entry = {"event": "refund", "level": "ERROR", "note": "for jane.doe@example.com"}
    telemetry.engine.record_telemetry([entry], "corr-1", tenant_id="acme")
    assert telemetry.spans() == {}
    with telemetry.provider.get_tracer("app").start_as_current_span("POST /orders"):
        telemetry.engine.record_telemetry([entry], "corr-1", tenant_id="acme")
    (event,) = telemetry.spans()["POST /orders"].events
    assert event.name == "refund" and event.attributes["note"] == "for [email]"


async def test_the_span_of_a_stream_has_its_usage():
    telemetry = Telemetry(ManagedObservability)
    svc, _ = offline_llm_service("anthropic_bedrock", lambda m: {"text": "some text", "usage": USAGE}, model_id="m",
                                 observability_engine=telemetry.engine)
    async for _ in svc.process_inference_stream([{"role": "user", "content": "x"}], tenant_id="acme"):
        pass
    span = telemetry.spans()["chat m"]
    assert span.attributes["e2a.usage.cache_read_tokens"] == 5000 and span.status.status_code is StatusCode.UNSET
