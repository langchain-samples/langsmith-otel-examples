"""Send LiveKit Agents traces to LangSmith, through the shared collector or directly.

Call `setup_langsmith_tracing(thread_id=ctx.room.name)` at the top of your entrypoint.
The thread ID is fixed per tracer provider, and LiveKit has one tracer per process. That is
one call per process with the default process executor on Linux and macOS. With the thread
executor (the default on Windows and in Jupyter), concurrent calls share the last thread ID.

TRACE_VIA=collector (default): OTLP to OTEL_COLLECTOR_URL. The collector holds the LangSmith
                               key and applies the LiveKit fix-ups (collector/config.yaml).
TRACE_VIA=direct:              OTLP straight to LangSmith. LangSmithFixups below applies the
                               same fix-ups in process, just before export. Endpoint:
                               LANGSMITH_OTLP_TRACES_ENDPOINT, else LANGSMITH_ENDPOINT +
                               /otel/v1/traces, else the US cloud.
"""

from __future__ import annotations

import os
from collections.abc import Sequence

from livekit.agents.telemetry import set_tracer_provider
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter, SpanExportResult

DEFAULT_LANGSMITH_OTLP = "https://api.smith.langchain.com/otel/v1/traces"
INFERENCE_OPS = {"chat", "generate_content", "text_completion"}
TURN_IO = {"input.value": "lk.pii.user_input", "output.value": "lk.pii.response.text"}


def fixup_attributes(name: str, attributes: dict) -> dict:
    """LangSmith fix-ups for one livekit-agents span (same rules as mapping.py and the collector).

    Spans with a model name that aren't model calls (llm_node, llm_request_run, user_turn,
    tts_node, ...) become chains; agent turns get the caller's words and the reply as
    inputs and outputs.
    """
    out = dict(attributes)
    if "gen_ai.request.model" in out and out.get("gen_ai.operation.name") not in INFERENCE_OPS:
        out["langsmith.span.kind"] = "chain"
    if name == "agent_turn":
        for target, source in TURN_IO.items():
            if source in out:
                out[target] = out[source]
    return out


class LangSmithFixups(SpanExporter):
    """Wrap an exporter and apply the LiveKit fix-ups to each span just before export.

    Runs at export time because LiveKit sets model and operation attributes after a span
    starts, and ended spans are read-only.
    """

    def __init__(self, exporter: SpanExporter) -> None:
        self._exporter = exporter

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        return self._exporter.export([self._fix(span) for span in spans])

    @staticmethod
    def _fix(span: ReadableSpan) -> ReadableSpan:
        scope = span.instrumentation_scope.name if span.instrumentation_scope else None
        if scope != "livekit-agents":
            return span
        return ReadableSpan(
            name=span.name,
            context=span.context,
            parent=span.parent,
            resource=span.resource,
            attributes=fixup_attributes(span.name, dict(span.attributes or {})),
            events=span.events,
            links=span.links,
            kind=span.kind,
            status=span.status,
            start_time=span.start_time,
            end_time=span.end_time,
            instrumentation_scope=span.instrumentation_scope,
        )

    def shutdown(self) -> None:
        self._exporter.shutdown()

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return self._exporter.force_flush(timeout_millis)


def langsmith_otlp_endpoint() -> str:
    if os.environ.get("LANGSMITH_OTLP_TRACES_ENDPOINT"):
        return os.environ["LANGSMITH_OTLP_TRACES_ENDPOINT"]
    if os.environ.get("LANGSMITH_ENDPOINT"):
        return os.environ["LANGSMITH_ENDPOINT"].rstrip("/") + "/otel/v1/traces"
    return DEFAULT_LANGSMITH_OTLP


def check_config(via: str | None = None) -> str:
    """Validate TRACE_VIA and its settings. Call at worker startup so a bad .env fails there,
    not in every call's entrypoint."""
    via = (via or os.environ.get("TRACE_VIA") or "collector").lower()
    if via not in ("collector", "direct"):
        raise ValueError(f"TRACE_VIA must be 'collector' or 'direct', not {via!r}")
    if via == "direct" and not os.environ.get("LANGSMITH_API_KEY"):
        raise ValueError("TRACE_VIA=direct needs LANGSMITH_API_KEY")
    return via


def setup_langsmith_tracing(
    thread_id: str,
    *,
    service_name: str = "livekit-agent",
    via: str | None = None,
    allow_pii: bool = True,
) -> TracerProvider:
    """Install a tracer provider for LiveKit that exports OTLP to the collector or LangSmith.

    thread_id becomes langsmith.metadata.thread_id on every span, which groups the call in
    LangSmith's Threads view. allow_pii=False strips transcripts and tool payloads (lk.pii.*
    attributes) before export.
    """
    via = check_config(via)
    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
    if via == "collector":
        endpoint = os.environ.get("OTEL_COLLECTOR_URL", "http://localhost:4318").rstrip("/") + "/v1/traces"
        headers: dict[str, str] = {}
    elif via == "direct":
        endpoint = langsmith_otlp_endpoint()
        headers = {
            "x-api-key": os.environ["LANGSMITH_API_KEY"],
            "Langsmith-Project": os.environ.get("LANGSMITH_PROJECT", "langsmith-otel-examples"),
        }
        if os.environ.get("LANGSMITH_WORKSPACE_ID"):
            headers["X-Tenant-Id"] = os.environ["LANGSMITH_WORKSPACE_ID"]

    exporter: SpanExporter = OTLPSpanExporter(endpoint=endpoint, headers=headers)
    if via == "direct":
        exporter = LangSmithFixups(exporter)
    provider.add_span_processor(BatchSpanProcessor(exporter))
    set_tracer_provider(provider, metadata={"langsmith.metadata.thread_id": thread_id}, allow_pii=allow_pii)
    return provider
