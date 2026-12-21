import hashlib
import hmac
import json
import time
from pathlib import Path

import pytest
from fastapi import HTTPException

from demo.bridge.otlp import destination
from demo.bridge.webhook import verify_signature
from mapping import _usage, transform

SAMPLE = json.loads((Path(__file__).parent.parent / "fixtures" / "conversation_otlp.json").read_text())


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


def _sign(body: bytes, secret: str, ts: int) -> str:
    return f"t={ts},v0=" + hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()


def test_signature_accepts_valid_and_rejects_tampered_or_stale():
    body, secret, now = b'{"a":1}', "whsec", int(time.time())
    verify_signature(body, _sign(body, secret, now), secret)
    with pytest.raises(HTTPException):
        verify_signature(b'{"a":2}', _sign(body, secret, now), secret)
    with pytest.raises(HTTPException):
        verify_signature(body, _sign(body, secret, now - 3600), secret)
    with pytest.raises(HTTPException):
        verify_signature(body, None, secret)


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
