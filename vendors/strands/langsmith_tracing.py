"""Send Strands Agents traces to LangSmith, through the shared collector or directly.

Call `setup_langsmith_tracing()` once at startup, before creating any Agent, and pass
`trace_attributes=thread_attributes(<conversation id>)` to each Agent so its runs group
into one LangSmith thread.

TRACE_VIA=collector (default): OTLP to OTEL_COLLECTOR_URL. The collector holds the LangSmith
                               key and applies the Strands fix-up (transform/strands in
                               collector/config.yaml).
TRACE_VIA=direct:              OTLP straight to LangSmith through LangSmith's own Strands
                               exporter (`langsmith[strands-agents]`), which sets the same
                               run types in process.
"""

from __future__ import annotations

import os

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter

DEFAULT_LANGSMITH_OTLP = "https://api.smith.langchain.com/otel/v1/traces"

# Messages as span attributes (LangSmith doesn't read span events), current GenAI attribute
# names, and token usage only on model spans so trace totals aren't counted twice.
SEMCONV_OPT_IN = "gen_ai_latest_experimental,gen_ai_span_attributes_only,gen_ai_usage_on_model_spans_only"


def thread_attributes(thread_id: str) -> dict[str, str]:
    """Agent(trace_attributes=...) value that puts every span of the agent in one LangSmith thread."""
    return {"langsmith.metadata.thread_id": thread_id}


def setup_langsmith_tracing(*, service_name: str = "strands-agent", via: str | None = None) -> TracerProvider:
    """Install a global tracer provider that exports Strands spans to the collector or LangSmith.

    Sets OTEL_SEMCONV_STABILITY_OPT_IN to SEMCONV_OPT_IN unless you already set it. Strands
    reads it when the first Agent is created, so call this before that.
    """
    os.environ.setdefault("OTEL_SEMCONV_STABILITY_OPT_IN", SEMCONV_OPT_IN)
    via = (via or os.environ.get("TRACE_VIA") or "collector").lower()
    exporter: SpanExporter
    if via == "collector":
        endpoint = os.environ.get("OTEL_COLLECTOR_URL", "http://localhost:4318").rstrip("/") + "/v1/traces"
        exporter = OTLPSpanExporter(endpoint=endpoint)
    elif via == "direct":
        from langsmith.integrations.strands_agents import LangSmithSpanExporter

        headers = {
            "x-api-key": os.environ["LANGSMITH_API_KEY"],
            "Langsmith-Project": os.environ.get("LANGSMITH_PROJECT", "langsmith-otel-examples"),
        }
        if os.environ.get("LANGSMITH_WORKSPACE_ID"):
            headers["X-Tenant-Id"] = os.environ["LANGSMITH_WORKSPACE_ID"]
        endpoint = os.environ.get("LANGSMITH_OTLP_TRACES_ENDPOINT") or DEFAULT_LANGSMITH_OTLP
        exporter = LangSmithSpanExporter(OTLPSpanExporter(endpoint=endpoint, headers=headers))
    else:
        raise ValueError(f"TRACE_VIA must be 'collector' or 'direct', not {via!r}")

    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
    provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    return provider
