"""Record a real Strands session and check what LangSmith would get, collector and direct."""

import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(HERE / "fixtures"), str(HERE), str(HERE.parent.parent)]

from langsmith.integrations.strands_agents import LangSmithSpanExporter  # noqa: E402

import record  # noqa: E402
from harness.core import compare, predict_runs, summarize  # noqa: E402
from langsmith_tracing import SEMCONV_OPT_IN  # noqa: E402

EXPECTED = json.loads((HERE / "expected.json").read_text())
THREAD = EXPECTED["raw"]["thread_id"]


@pytest.fixture
def opt_in(monkeypatch):
    monkeypatch.setenv("OTEL_SEMCONV_STABILITY_OPT_IN", SEMCONV_OPT_IN)


def test_recording_matches_expected_raw(opt_in):
    """The installed strands-agents still emits what the fixture shows."""
    assert compare(EXPECTED["raw"], predict_runs(record.main(THREAD))) == []


def test_direct_mode_matches_expected_mapped(opt_in):
    """LangSmith's Strands exporter gives the same runs as the collector's fix-up."""
    assert compare(EXPECTED["mapped"], predict_runs(record.main(THREAD, wrap=LangSmithSpanExporter))) == []


def test_without_opt_in_messages_are_lost_unless_exported_by_langsmith(monkeypatch):
    """Strands' default puts messages in span events, which LangSmith's OTLP endpoint ignores."""
    monkeypatch.delenv("OTEL_SEMCONV_STABILITY_OPT_IN", raising=False)
    raw = summarize(predict_runs(record.main(THREAD)))
    assert raw["with_inputs"] == raw["with_outputs"] == 0
    assert raw["run_types"] == {"llm": 8, "tool": 1}
    direct = summarize(predict_runs(record.main(THREAD, wrap=LangSmithSpanExporter)))
    assert direct["run_types"] == EXPECTED["mapped"]["run_types"]
    assert direct["with_inputs"] == direct["runs"]
