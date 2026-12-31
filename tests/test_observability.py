"""EMP-049, EMP-050: metrics and spans through the OpenTelemetry SDK, read back in memory."""
import asyncio
import enum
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

    def _prepare(self, state, ctx, io_read, agent_log):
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
    assert "jane.doe" not in exported and "4111 1111" not in exported and "abcdefghij" not in exported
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


# ------------------------------------------------------------------ EMP-057 logs, EMP-064 numbers
SECRETS = {"note": "for jane.doe@example.com", "nested": {"jane.doe@example.com": ["card 4111 1111 1111 1111"]},
           "error": ValueError("Bearer abcdefghijklmnopqrstuvwxyz"), "card": 4111111111111111}


def shipped(caplog):
    return [r.getMessage() for r in caplog.records if r.name == "e2a.managed.telemetry" and "metrics" not in r.getMessage()]


def test_log_entries_are_masked_like_the_traces(caplog):
    caplog.set_level(logging.INFO)
    telemetry = Telemetry()
    telemetry.engine.record_telemetry([{"event": "refund", "level": "ERROR", "tokens_used": 5200, **SECRETS}], "corr-1",
                                      tenant_id="acme")
    (line,) = shipped(caplog)
    assert not any(s in caplog.text + str(telemetry.engine.shipped) for s in ("jane.doe", "4111 1111", "41111111", "abcdefghij"))
    entry = json.loads(line)
    assert entry["nested"] == {"[email]": ["card [card]"]} and entry["card"] == "[card]" and entry["error"] == "[bearer]"
    assert entry["tokens_used"] == 5200 and entry["correlation_id"] == "corr-1" and entry["tenant_id"] == "acme"
    assert isinstance(entry["host_epoch_ms"], int) and entry["service.name"] == "orders"


def test_masking_keeps_the_value_of_an_enum_and_every_numeric_key(caplog):
    class Status(str, enum.Enum):
        PAUSED = "PAUSED"
    caplog.set_level(logging.INFO)
    entry = {"event": "step", "status": Status.PAUSED, "at": {1798000000000: "a", 1798000001000: "b", 4111111111111111: "c"}}
    Telemetry().engine.record_telemetry([entry], "corr-1", tenant_id="acme")
    (line,) = map(json.loads, shipped(caplog))
    assert line["status"] == "PAUSED" and line["at"] == {"1798000000000": "a", "1798000001000": "b", "[card]": "c"}


class Hostile:
    def __str__(self):
        raise RuntimeError("jane.doe@example.com")


@pytest.mark.parametrize("value, error", [(Hostile(), "RuntimeError"), (10 ** 5000, "ValueError")], ids=["text", "number"])
def test_an_entry_that_cannot_be_masked_is_left_out_everywhere(value, error, caplog):
    caplog.set_level(logging.DEBUG)                    # also E2A's own fallback, which writes the raw entries
    telemetry = Telemetry()
    entries = [{"event": "bad", "note": "jane.doe@example.com", "value": value}, {"event": "good"}]
    with telemetry.provider.get_tracer("app").start_as_current_span("POST /orders"):
        telemetry.engine.record_telemetry(entries, "corr-1", tenant_id="acme")
    withheld, good = map(json.loads, shipped(caplog))
    assert withheld["event"] == "log_entry_withheld" and withheld["error_type"] == error and good["event"] == "good"
    assert [e.name for e in telemetry.spans()["POST /orders"].events] == ["log_entry_withheld", "good"]
    assert "jane.doe" not in caplog.text


@pytest.mark.parametrize("card", [4111111111111111, 5500005555555559, 378282246310005, 2223003122003222, 4222222222222,
                                  6011000990139424, 4111111111111111.0])
def test_a_card_number_stored_as_a_number_is_masked_in_a_trace(card):
    telemetry = Telemetry()
    with telemetry.engine.span("tool", "pay", {"account": card}) as span:
        span.set_attributes({"later": card, "list": [card, 1]})
    attributes = telemetry.spans()["pay"].attributes
    assert attributes["account"] == attributes["later"] == "[card]" and attributes["list"] == "['[card]', 1]"


def test_ordinary_numbers_stay_numbers():
    numbers = {"tokens": 1_250_000, "latency_ms": 812.5, "cost": 0.0125, "amount_minor": 5_000_000_000_000, "negative": -5,
               "zero": 0, "flag": True, "large": 1e300, "infinite": float("inf"), "phone_like": 14155550123}
    for epoch in range(1_798_000_000, 1_798_000_025):  # one in ten has a valid check digit
        numbers.update({f"{epoch}s": epoch, f"{epoch}ms": epoch * 10 ** 3, f"{epoch}us": epoch * 10 ** 6 + 7,
                        f"{epoch}ns": epoch * 10 ** 9 + 7})
    telemetry = Telemetry()
    with telemetry.engine.span("tool", "pay", numbers):
        pass
    assert dict(telemetry.spans()["pay"].attributes) == numbers


@pytest.mark.parametrize("hook", ["_emit_metrics", "_export_traces"])
def test_the_entries_stay_masked_when_a_later_step_of_the_telemetry_fails(hook, caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    engine = Telemetry().engine

    def fails(*args, **kwargs):
        raise ConnectionError("collector down")
    monkeypatch.setattr(engine, hook, fails)
    engine.record_telemetry([{"event": "refund", **SECRETS}], "corr-1", tenant_id="acme")
    assert "Telemetry dispatch failed" in caplog.text and "[email]" in caplog.text
    assert not any(s in caplog.text for s in ("jane.doe", "4111 1111", "41111111", "abcdefghij"))


def test_numbers_inside_a_nested_attribute_stay_as_they_are():
    telemetry = Telemetry()
    with telemetry.engine.span("tool", "pay", {"order": {"at": 1798000000000, "minor": 5_000_000_000_000, "card": 4111111111111111},
                                               "times": [1798000000000, 7]}):
        pass
    attributes = telemetry.spans()["pay"].attributes
    assert attributes["order"] == "{'at': 1798000000000, 'minor': 5000000000000, 'card': '[card]'}"
    assert attributes["times"] == "[1798000000000, 7]"


def test_two_keys_with_the_same_masked_text_are_both_kept(caplog):
    caplog.set_level(logging.INFO)
    entry = {"event": "sent", "to": {"a@example.com": 1, "b@example.com": 2, "[email] 2": 3, "c@example.com": 4}}
    Telemetry().engine.record_telemetry([entry], "corr-1", tenant_id="acme")
    (line,) = map(json.loads, shipped(caplog))
    assert line["to"] == {"[email]": 1, "[email] 2": 2, "[email] 2 2": 3, "[email] 3": 4}
