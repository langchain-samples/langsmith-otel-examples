"""Record a real Strands session and check what LangSmith would get, collector and direct."""

import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(HERE / "fixtures"), str(HERE), str(HERE.parent.parent)]

from langsmith.integrations.strands_agents import LangSmithSpanExporter  # noqa: E402

import record  # noqa: E402
from harness.core import compare, predict_runs, summarize, vendors  # noqa: E402
from langsmith_tracing import SEMCONV_OPT_IN, add_semconv_opt_in  # noqa: E402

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


def test_defaults_show_messages_but_repeat_usage_on_agent_runs(monkeypatch):
    """Without the opt-in, LangSmith reads messages from Strands' span events. The fix-up is
    still needed for run types, and agent runs repeat the model calls' token usage."""
    monkeypatch.delenv("OTEL_SEMCONV_STABILITY_OPT_IN", raising=False)
    payload = record.main(THREAD)
    raw = summarize(predict_runs(payload))
    assert raw["run_types"] == {"llm": 8, "tool": 1}
    assert raw["with_inputs"] == 8 and raw["with_outputs"] == raw["runs"]
    assert raw["with_usage"] == 5  # 3 model calls plus 2 agent runs
    strands = next(v for v in vendors() if v.name == "strands")
    assert summarize(predict_runs(strands.map(payload)))["run_types"] == EXPECTED["mapped"]["run_types"]
    direct = summarize(predict_runs(record.main(THREAD, wrap=LangSmithSpanExporter)))
    assert direct["run_types"] == EXPECTED["mapped"]["run_types"]


def test_partial_opt_in_loses_model_inputs(monkeypatch):
    """gen_ai_latest_experimental alone moves messages into an event LangSmith doesn't read."""
    monkeypatch.setenv("OTEL_SEMCONV_STABILITY_OPT_IN", "gen_ai_latest_experimental")
    chats = [r for r in predict_runs(record.main(THREAD)) if r["name"] == "chat"]
    assert chats and not any(r["inputs"] for r in chats)


def test_opt_in_is_added_to_existing_values(monkeypatch):
    monkeypatch.setenv("OTEL_SEMCONV_STABILITY_OPT_IN", "http,gen_ai_latest_experimental")
    assert add_semconv_opt_in().split(",") == ["http", *SEMCONV_OPT_IN.split(",")]
