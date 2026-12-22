"""Direct mode: LangSmithFixups on a real LiveKit session gives the same runs as the collector."""

import asyncio
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(HERE / "fixtures"), str(HERE.parent.parent)]

from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter  # noqa: E402

import record  # noqa: E402
from harness.core import compare, predict_runs  # noqa: E402
from langsmith_tracing import LangSmithFixups, fixup_attributes  # noqa: E402


def test_direct_mode_matches_expected(monkeypatch):
    inner = InMemorySpanExporter()

    class FixedUp(LangSmithFixups):
        def __init__(self):
            super().__init__(inner)

        def get_finished_spans(self):
            return inner.get_finished_spans()

    monkeypatch.setattr(record, "InMemorySpanExporter", FixedUp)
    otlp = asyncio.run(record.main("room-demo-0001"))
    expected = json.loads((HERE / "expected.json").read_text())["mapped"]
    assert compare(expected, predict_runs(otlp)) == []


def test_fixup_rules():
    model, op = "gen_ai.request.model", "gen_ai.operation.name"
    assert fixup_attributes("user_turn", {model: "deepgram/nova-3"})["langsmith.span.kind"] == "chain"
    assert fixup_attributes("start_agent_activity", {model: "m", op: "create_agent"})["langsmith.span.kind"] == "chain"
    assert "langsmith.span.kind" not in fixup_attributes("llm_request", {model: "m", op: "chat"})
    assert "langsmith.span.kind" not in fixup_attributes("realtime_inference", {model: "m", op: "generate_content"})
    turn = fixup_attributes("agent_turn", {"lk.pii.user_input": "hi", "lk.pii.response.text": "hello"})
    assert (turn["input.value"], turn["output.value"]) == ("hi", "hello")
