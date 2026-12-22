"""Offline checks for every vendor folder, plus the harness itself."""

import copy
import json
import re
import time

import pytest

from harness.core import REPO_ROOT, attrs, compare, iter_spans, predict_runs, refresh_ids, run_type, vendors
from harness.send import prepare
from harness.verify import langsmith_trace_ids, otel_trace_to_langsmith, summarize_run

VENDORS = vendors()


@pytest.mark.parametrize("vendor", VENDORS, ids=lambda v: v.name)
@pytest.mark.parametrize("stage", ["raw", "mapped"])
def test_fixture_matches_expected(vendor, stage):
    assert compare(vendor.spec[stage], predict_runs(vendor.payload(stage))) == []


@pytest.mark.parametrize("vendor", VENDORS, ids=lambda v: v.name)
def test_mapping_keeps_every_span_and_leaves_fixture_alone(vendor):
    fixture = vendor.fixture
    before = copy.deepcopy(fixture)
    mapped = vendor.map(fixture)
    assert fixture == before
    assert len(list(iter_spans(mapped))) == len(list(iter_spans(fixture)))


def test_every_vendor_folder_is_checked():
    """vendors() only finds folders with an expected.json; one without would skip every check."""
    folders = {p.name for p in (REPO_ROOT / "vendors").iterdir() if p.is_dir() and not p.name.startswith(".")}
    assert folders == {v.name for v in VENDORS}


@pytest.mark.parametrize("vendor", VENDORS, ids=lambda v: v.name)
def test_vendor_folder_has_the_basics(vendor):
    assert (vendor.path / "README.md").exists()
    assert vendor.spec.get("source_tag"), "the shared collector tags each vendor; say which tag"
    config = (REPO_ROOT / "collector" / "config.yaml").read_text()
    assert f'"langsmith.metadata.source"], "{vendor.spec["source_tag"]}")' in config


def test_livekit_inference_ops_agree_everywhere():
    """mapping.py, langsmith_tracing.py, and the collector's transform/livekit use one rule."""
    livekit = REPO_ROOT / "vendors" / "livekit"
    from_py = lambda path: set(
        re.findall(r'"(\w+)"', re.search(r"INFERENCE_OPS = \{(.*?)\}", path.read_text()).group(1))
    )
    config = (REPO_ROOT / "collector" / "config.yaml").read_text()
    from_config = set(re.search(r'"gen_ai\.operation\.name"\], "\^\(([^)]*)\)\$"\)', config).group(1).split("|"))
    assert from_py(livekit / "mapping.py") == from_py(livekit / "langsmith_tracing.py") == from_config


def test_livekit_voice_spans_are_not_llm_runs():
    """Voice sessions add spans the text-only fixture lacks; STT and TTS name a model too."""

    def span(name, **a):
        return {"name": name, "attributes": [{"key": k, "value": {"stringValue": v}} for k, v in a.items()]}

    model, op = "gen_ai.request.model", "gen_ai.operation.name"
    spans = [
        span("user_turn", **{model: "deepgram/nova-3"}),
        span("tts_node", **{model: "cartesia/sonic-3"}),
        span("tts_request", **{model: "cartesia/sonic-3"}),
        span("realtime_inference", **{model: "gpt-realtime", op: "generate_content"}),
        span("llm_request", **{model: "gpt-4.1-mini", op: "chat"}),
    ]
    otlp = {"resourceSpans": [{"scopeSpans": [{"scope": {"name": "livekit-agents"}, "spans": spans}]}]}
    livekit = next(v for v in VENDORS if v.name == "livekit")
    types = {r["name"]: r["run_type"] for r in predict_runs(livekit.map(otlp))}
    assert types == {
        "user_turn": "chain",
        "tts_node": "chain",
        "tts_request": "chain",
        "realtime_inference": "llm",
        "llm_request": "llm",
    }


def test_strands_ops_agree_everywhere():
    """mapping.py and the collector's transform/strands keep the same operations."""
    from_py = set(
        re.findall(
            r'"(\w+)"',
            re.search(r"KEEP_OPS = \{(.*?)\}", (REPO_ROOT / "vendors" / "strands" / "mapping.py").read_text()).group(1),
        )
    )
    rule = next(
        line
        for line in (REPO_ROOT / "collector" / "config.yaml").read_text().splitlines()
        if '"strands.telemetry.tracer"' in line and "IsMatch" in line
    )
    from_config = set(re.search(r'"\^\(([^)]*)\)\$"', rule).group(1).split("|"))
    assert from_py == from_config == {"chat", "execute_tool"}


def test_where_mapping_happens_when_sending():
    v = {x.name: x for x in VENDORS}
    _, label = prepare(v["livekit"], "collector")
    assert label == "raw, the collector maps it"
    payload, label = prepare(v["livekit"], "direct")
    assert label == "mapped here"
    assert any(attrs(sp).get("langsmith.span.kind") == "chain" for _, _, sp in iter_spans(payload))
    _, label = prepare(v["elevenlabs"], "collector")
    assert label == "raw, the collector maps it"  # the Go processor, collector/processors/elevenlabs
    payload, label = prepare(v["elevenlabs"], "direct")
    assert label == "mapped here"
    assert any(attrs(sp).get("langsmith.span.kind") == "llm" for _, _, sp in iter_spans(payload))
    _, label = prepare(v["elevenlabs"], "direct", raw=True)
    assert label == "raw"


def test_refresh_ids_keeps_structure_and_moves_to_now():
    fixture = VENDORS[0].fixture
    fresh = refresh_ids(fixture, now_ns=time.time_ns())
    old = [sp for _, _, sp in iter_spans(fixture)]
    new = [sp for _, _, sp in iter_spans(fresh)]
    assert {sp["traceId"] for sp in new}.isdisjoint({sp["traceId"] for sp in old})
    ids = {sp["spanId"] for sp in new}
    assert all(sp["parentSpanId"] in ids for sp in new if sp.get("parentSpanId"))
    assert abs(max(int(sp["endTimeUnixNano"]) for sp in new) - time.time_ns()) < 60e9
    assert [int(b["endTimeUnixNano"]) - int(b["startTimeUnixNano"]) for b in new] == [
        int(a["endTimeUnixNano"]) - int(a["startTimeUnixNano"]) for a in old
    ]


@pytest.mark.parametrize(
    ("attributes", "expected"),
    [
        ({}, "chain"),
        ({"gen_ai.request.model": "gpt-4.1"}, "llm"),
        ({"gen_ai.request.model": "gpt-4.1", "langsmith.span.kind": "chain"}, "chain"),
        ({"gen_ai.operation.name": "execute_tool"}, "tool"),
        ({"langsmith.span.kind": "chain", "gen_ai.tool.name": "lookup"}, "tool"),  # tool rules run last
        ({"langsmith.span.kind": "nonsense"}, "chain"),
    ],
)
def test_run_type_rules(attributes, expected):
    assert run_type(attributes) == expected


def test_compare_reports_differences():
    runs = [{"name": "a", "run_type": "llm", "inputs": True, "outputs": False, "usage": True, "thread_id": "t"}]
    assert compare({"run_types": {"llm": 1}, "thread_id": "t", "runs": [{"name": "a", "outputs": False}]}, runs) == []
    errors = compare(
        {"run_types": {"llm": 2, "tool": 1}, "thread_id": "x", "runs": [{"name": "a", "outputs": True}]}, runs
    )
    assert len(errors) == 4


def test_summarize_run_reads_langsmith_runs():
    run = {
        "name": "llm_request",
        "run_type": "llm",
        "inputs": {"messages": []},
        "outputs": {},
        "total_tokens": 30,
        "thread_id": None,
        "metadata": {"thread_id": "room-1"},
    }
    assert summarize_run(run) == {
        "name": "llm_request",
        "run_type": "llm",
        "inputs": True,
        "outputs": False,
        "usage": True,
        "thread_id": "room-1",
    }
    assert otel_trace_to_langsmith("85ac6791935fa391ecf8ff83bb2be7da") == "85ac6791-935f-a391-ecf8-ff83bb2be7da"


def test_langsmith_trace_ids_tries_trace_id_then_root_span_id():
    otlp = {
        "resourceSpans": [
            {
                "scopeSpans": [
                    {
                        "spans": [
                            {"traceId": "c731729b9e25264fcd45b68812580202", "spanId": "e0478592a7048673"},
                            {
                                "traceId": "c731729b9e25264fcd45b68812580202",
                                "spanId": "1111111111111111",
                                "parentSpanId": "e0478592a7048673",
                            },
                        ]
                    }
                ]
            }
        ]
    }
    assert langsmith_trace_ids(otlp) == {
        "c731729b9e25264fcd45b68812580202": [
            "c731729b-9e25-264f-cd45-b68812580202",
            "00000000-0000-0000-e047-8592a7048673",
        ]
    }


def test_elevenlabs_go_processor_reference_is_current():
    """collector/processors/elevenlabs checks its output against this file; keep it in step with mapping.py."""
    v = {x.name: x for x in VENDORS}["elevenlabs"]
    golden = json.loads((v.path / "fixtures" / "conversation_mapped.json").read_text())
    assert v.map(v.fixture) == golden


def test_expected_files_are_valid_json():
    for path in (REPO_ROOT / "vendors").glob("*/expected.json"):
        json.loads(path.read_text())
