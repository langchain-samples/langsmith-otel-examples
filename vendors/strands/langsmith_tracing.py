"""Send Strands Agents traces to LangSmith, through the shared collector or directly.

Call `setup_langsmith_tracing()` once at startup, before creating any Agent, and pass
`trace_attributes=thread_attributes(<conversation id>)` to each Agent so its runs group
into one LangSmith thread.

TRACE_VIA=collector (default): OTLP to OTEL_COLLECTOR_URL. The collector holds the LangSmith
                               key and applies the Strands fix-up (transform/strands in
                               collector/config.yaml).
TRACE_VIA=direct:              OTLP straight to LangSmith through LangSmith's own Strands
                               exporter (`langsmith[strands-agents]`), which sets run types
                               in process. Comparison only. Endpoint: LANGSMITH_OTLP_TRACES_ENDPOINT, else
                               LANGSMITH_ENDPOINT + /otel/v1/traces, else the US cloud.
TRACE_VIA=raw:                 OTLP straight to LangSmith with no fix-up, to compare with
                               the other two. Same endpoint and headers as direct.
"""

from __future__ import annotations

import logging
import os

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter

DEFAULT_LANGSMITH_OTLP = "https://api.smith.langchain.com/otel/v1/traces"

log = logging.getLogger(__name__)

# Current GenAI attribute names, messages as span attributes, and token usage only on model
# spans, so agent runs don't repeat the token counts of the model calls inside them.
# All three together: gen_ai_latest_experimental alone moves messages into an event that
# LangSmith doesn't read, and model runs lose their inputs.
SEMCONV_OPT_IN = "gen_ai_latest_experimental,gen_ai_span_attributes_only,gen_ai_usage_on_model_spans_only"


def thread_attributes(thread_id: str) -> dict[str, str]:
    """Agent(trace_attributes=...) value that puts every span of the agent in one LangSmith thread."""
    return {"langsmith.metadata.thread_id": thread_id}


def add_semconv_opt_in() -> str:
    """Add SEMCONV_OPT_IN's values to OTEL_SEMCONV_STABILITY_OPT_IN, keeping any already set."""
    current = [t.strip() for t in os.environ.get("OTEL_SEMCONV_STABILITY_OPT_IN", "").split(",") if t.strip()]
    value = ",".join(current + [t for t in SEMCONV_OPT_IN.split(",") if t not in current])
    os.environ["OTEL_SEMCONV_STABILITY_OPT_IN"] = value
    return value


def langsmith_otlp_endpoint() -> str:
    if os.environ.get("LANGSMITH_OTLP_TRACES_ENDPOINT"):
        return os.environ["LANGSMITH_OTLP_TRACES_ENDPOINT"]
    if os.environ.get("LANGSMITH_ENDPOINT"):
        return os.environ["LANGSMITH_ENDPOINT"].rstrip("/") + "/otel/v1/traces"
    return DEFAULT_LANGSMITH_OTLP


def setup_langsmith_tracing(*, service_name: str = "strands-agent", via: str | None = None) -> TracerProvider:
    """Export Strands spans to the collector or LangSmith, and return the tracer provider used.

    Adds SEMCONV_OPT_IN to OTEL_SEMCONV_STABILITY_OPT_IN. Strands reads it when the first
    Agent is created, so call this before that. If something already installed an OTel SDK
    tracer provider (ADOT, opentelemetry-instrument, StrandsTelemetry), the exporter is added
    to that provider, because OTel only lets the global provider be set once.
    """
    add_semconv_opt_in()
    via = (via or os.environ.get("TRACE_VIA") or "collector").lower()
    exporter: SpanExporter
    if via == "collector":
        endpoint = os.environ.get("OTEL_COLLECTOR_URL", "http://localhost:4318").rstrip("/") + "/v1/traces"
        exporter = OTLPSpanExporter(endpoint=endpoint)
    elif via in ("direct", "raw"):
        headers = {
            "x-api-key": os.environ["LANGSMITH_API_KEY"],
            "Langsmith-Project": os.environ.get("LANGSMITH_PROJECT", "langsmith-otel-examples"),
        }
        if os.environ.get("LANGSMITH_WORKSPACE_ID"):
            headers["X-Tenant-Id"] = os.environ["LANGSMITH_WORKSPACE_ID"]
        exporter = OTLPSpanExporter(endpoint=langsmith_otlp_endpoint(), headers=headers)
        if via == "direct":
            from langsmith.integrations.strands_agents import LangSmithSpanExporter

            exporter = LangSmithSpanExporter(exporter)
    else:
        raise ValueError(f"TRACE_VIA must be 'collector', 'direct' or 'raw', not {via!r}")

    existing = trace.get_tracer_provider()
    if isinstance(existing, TracerProvider):
        log.info("adding the LangSmith exporter to the tracer provider already installed")
        existing.add_span_processor(BatchSpanProcessor(exporter))
        return existing
    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
    provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    return provider
