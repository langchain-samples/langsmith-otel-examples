import json
from pathlib import Path

import pytest

from demo.bridge.otlp import destination
from mapping import _usage, span_id_for_tool_call, trace_id_for_conversation, transform

SAMPLE = json.loads((Path(__file__).parent.parent / "fixtures" / "conversation_otlp.json").read_text())
CONV_ID = "conv_demo_6d135e894b7d"


def _spans(otlp):
    return [sp for rs in otlp["resourceSpans"] for ss in rs["scopeSpans"] for sp in ss["spans"]]


def _attrs(span):
    return {a["key"]: next(iter(a["value"].values())) for a in span["attributes"]}


def test_maps_span_kinds_and_names():
    spans = _spans(transform(SAMPLE))
    kinds = {sp["name"]: _attrs(sp)["langsmith.span.kind"] for sp in spans}
    assert kinds["agent_response"] == "llm"
    assert kinds["user_turn"] == "chain"
    assert kinds["lookup_appointments"] == "tool"
    assert kinds["Scheduling Assistant (demo)"] == "chain"


def test_every_span_shares_thread_id():
    spans = _spans(transform(SAMPLE))
    thread_ids = {_attrs(sp)["langsmith.metadata.thread_id"] for sp in spans}
    assert len(thread_ids) == 1 and next(iter(thread_ids)).startswith("conv_demo_")


def test_agent_span_gets_history_reply_and_usage():
    spans = [sp for sp in _spans(transform(SAMPLE)) if sp["name"] == "agent_response"]
    second = _attrs(spans[1])
    history = json.loads(second["gen_ai.prompt"])["messages"]
    assert [m["role"] for m in history] == ["assistant", "user"]
    assert json.loads(second["gen_ai.completion"])["messages"][0]["role"] == "assistant"
    usage = json.loads(second["langsmith.usage_metadata"])
    assert usage["input_tokens"] == usage["input_token_details"]["cache_read"] + 1000
    assert usage["total_cost"] > 0


def test_accepts_envelope_and_get_response():
    bare = transform(SAMPLE)
    assert transform({"type": "post_call_transcription_otel", "data": {"otlp_traces": SAMPLE}}) == bare
    assert transform({"conversation_id": "x", "otlp_traces": SAMPLE}) == bare


def test_does_not_mutate_input():
    before = json.dumps(SAMPLE, sort_keys=True)
    transform(SAMPLE)
    assert json.dumps(SAMPLE, sort_keys=True) == before


def test_usage_handles_dotted_model_ids():
    attrs = {
        "elevenlabs.llm_usage.gpt-4.1-mini.input": '{"tokens": 10, "price": 0.1}',
        "elevenlabs.llm_usage.gpt-4.1-mini.input_cache_read": '{"tokens": 5, "price": 0.01}',
        "elevenlabs.llm_usage.gpt-4.1-mini.output_total": '{"tokens": 3, "price": 0.2}',
    }
    usage, model = _usage(attrs)
    assert model == "gpt-4.1-mini"
    assert usage["input_tokens"] == 15 and usage["output_tokens"] == 3


def test_tool_span_ids_are_deterministic():
    spans = _spans(transform(SAMPLE))
    tools = [sp for sp in spans if _attrs(sp).get("langsmith.span.kind") == "tool"]
    by_name = {sp["name"]: sp["spanId"] for sp in tools}
    assert by_name["lookup_appointments"] == span_id_for_tool_call(CONV_ID, "lookup_appointments", 0)
    assert by_name["reschedule_appointment"] == span_id_for_tool_call(CONV_ID, "reschedule_appointment", 0)


def test_trace_id_and_tool_span_id_attribute_follow_rewrite():
    sample = json.loads(json.dumps(SAMPLE))
    spans_in = sample["resourceSpans"][0]["scopeSpans"][0]["spans"]
    tool = next(sp for sp in spans_in if sp["name"] == "elevenlabs.tool.lookup_appointments")
    tool["attributes"].append({"key": "elevenlabs.tool_span_id", "value": {"stringValue": tool["spanId"]}})
    spans = _spans(transform(sample))
    assert {sp["traceId"] for sp in spans} == {trace_id_for_conversation(CONV_ID)}
    mapped = next(sp for sp in spans if sp["name"] == "lookup_appointments")
    assert _attrs(mapped)["elevenlabs.tool_span_id"] == mapped["spanId"]


def test_span_id_for_tool_call_rejects_bad_inputs():
    with pytest.raises(ValueError):
        span_id_for_tool_call(CONV_ID, "", 0)
    with pytest.raises(ValueError):
        span_id_for_tool_call(CONV_ID, "a:b", 0)
    with pytest.raises(ValueError):
        span_id_for_tool_call(CONV_ID, "tool", -1)


def test_repeated_tool_calls_increment_span_id_index():
    sample = json.loads(json.dumps(SAMPLE))
    scope_spans = sample["resourceSpans"][0]["scopeSpans"][0]["spans"]
    original = next(sp for sp in scope_spans if sp["name"] == "elevenlabs.tool.lookup_appointments")
    dup = json.loads(json.dumps(original))
    dup["spanId"] = "deadbeefdeadbeef"
    dup["startTimeUnixNano"] = str(int(original["startTimeUnixNano"]) + 1)
    scope_spans.append(dup)
    tools = [sp for sp in _spans(transform(sample)) if sp["name"] == "lookup_appointments"]
    tools.sort(key=lambda sp: int(sp["startTimeUnixNano"]))
    assert [sp["spanId"] for sp in tools] == [
        span_id_for_tool_call(CONV_ID, "lookup_appointments", 0),
        span_id_for_tool_call(CONV_ID, "lookup_appointments", 1),
    ]


def test_destination_collector_default(monkeypatch):
    monkeypatch.delenv("TRACE_VIA", raising=False)
    monkeypatch.setenv("OTEL_COLLECTOR_URL", "http://collector:4318/")
    url, headers = destination()
    assert url == "http://collector:4318/v1/traces"
    assert "x-api-key" not in headers  # the collector holds the LangSmith key


def test_destination_direct(monkeypatch):
    monkeypatch.setenv("TRACE_VIA", "direct")
    monkeypatch.setenv("LANGSMITH_API_KEY", "k")
    monkeypatch.setenv("LANGSMITH_PROJECT", "p")
    monkeypatch.setenv("LANGSMITH_OTLP_TRACES_ENDPOINT", "https://ls.example/api/v1/otel/v1/traces")
    monkeypatch.setenv("LANGSMITH_WORKSPACE_ID", "ws")
    url, headers = destination()
    assert url == "https://ls.example/api/v1/otel/v1/traces"
    assert headers == {
        "Content-Type": "application/json",
        "x-api-key": "k",
        "Langsmith-Project": "p",
        "X-Tenant-Id": "ws",
    }

    monkeypatch.setenv("TRACE_VIA", "sideways")
    with pytest.raises(ValueError):
        destination()
