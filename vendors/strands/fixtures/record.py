"""Record a real Strands Agents trace offline, for fixtures/support_chat.json.

Runs a Strands Agent with a scripted model (no Bedrock, API keys, or network) and exports
the spans Strands emits as OTLP JSON. Re-record after upgrading strands-agents:

  OTEL_SEMCONV_STABILITY_OPT_IN=gen_ai_latest_experimental,gen_ai_span_attributes_only,gen_ai_usage_on_model_spans_only \
    uv run python fixtures/record.py chat-demo-0001 > fixtures/support_chat.json

The argument is the thread ID, set with Agent(trace_attributes=...) as in
langsmith_tracing.py. The opt-in puts messages in span attributes instead of span events,
which is the setting this sample recommends (see README.md). Without it, Strands writes
messages as span events. The fixture is raw Strands output: no LangSmith fix-ups applied.
"""

import base64
import json
import sys

from google.protobuf.json_format import MessageToDict
from opentelemetry.exporter.otlp.proto.common.trace_encoder import encode_spans
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from strands import Agent, tool
from strands.models.model import Model
from strands.telemetry import tracer as strands_tracer

ORDERS = {"1042": "shipped Tuesday, arriving Friday"}


@tool
def lookup_order(order_id: str) -> str:
    """Look up the shipping status of an order."""
    return ORDERS.get(order_id, "not found")


class ScriptedModel(Model):
    """Plays back one canned response per model call, as Bedrock-style stream events."""

    def __init__(self, script):
        self._script = list(script)
        self.config = {"model_id": "us.anthropic.claude-sonnet-4-20250514-v1:0"}

    def update_config(self, **model_config):
        self.config.update(model_config)

    def get_config(self):
        return self.config

    async def structured_output(self, output_model, prompt, system_prompt=None, **kwargs):
        raise NotImplementedError
        yield  # pragma: no cover

    async def stream(self, messages, tool_specs=None, system_prompt=None, **kwargs):
        step = self._script.pop(0)
        yield {"messageStart": {"role": "assistant"}}
        if step.get("text"):
            yield {"contentBlockStart": {"start": {}}}
            yield {"contentBlockDelta": {"delta": {"text": step["text"]}}}
            yield {"contentBlockStop": {}}
        for name, args in step.get("tools", []):
            yield {"contentBlockStart": {"start": {"toolUse": {"name": name, "toolUseId": f"tooluse_{name}"}}}}
            yield {"contentBlockDelta": {"delta": {"toolUse": {"input": json.dumps(args)}}}}
            yield {"contentBlockStop": {}}
        yield {"messageStop": {"stopReason": "tool_use" if step.get("tools") else "end_turn"}}
        yield {
            "metadata": {
                "usage": {
                    "inputTokens": step["in"],
                    "outputTokens": step["out"],
                    "totalTokens": step["in"] + step["out"],
                },
                "metrics": {"latencyMs": 420},
            }
        }


def main(thread_id: str | None, wrap=lambda exporter: exporter) -> dict:
    """Run the scripted conversation and return its spans as OTLP JSON.

    `wrap` gets the in-memory exporter and returns the one to attach, so tests can put
    an exporter wrapper (such as LangSmith's) in front of it.
    """
    exporter = InMemorySpanExporter()
    provider = TracerProvider(resource=Resource.create({"service.name": "strands-support-agent"}))
    provider.add_span_processor(SimpleSpanProcessor(wrap(exporter)))
    # Apps call StrandsTelemetry() or trace.set_tracer_provider() once at startup. Here a fresh
    # Strands tracer per recording rereads OTEL_SEMCONV_STABILITY_OPT_IN and uses this provider,
    # since OTel's global provider can only be set once per process.
    strands_tracer._tracer_instance = None
    tracer = strands_tracer.get_tracer()
    tracer.tracer_provider, tracer.tracer = provider, provider.get_tracer(tracer.service_name)
    script = [
        {"tools": [("lookup_order", {"order_id": "1042"})], "in": 412, "out": 18},
        {"text": "Order 1042 shipped Tuesday and should arrive Friday.", "in": 455, "out": 14},
        {"text": "You're welcome. Have a good day!", "in": 480, "out": 9},
    ]
    agent = Agent(
        name="support_agent",
        model=ScriptedModel(script),
        system_prompt="You are a support agent for an online store. Keep replies short.",
        tools=[lookup_order],
        callback_handler=None,
        trace_attributes={"langsmith.metadata.thread_id": thread_id} if thread_id else None,
    )
    agent("Hi, where is my order 1042?")
    agent("Great, thanks.")
    provider.force_flush()
    out = MessageToDict(encode_spans(exporter.get_finished_spans()))
    for rs in out["resourceSpans"]:
        for ss in rs["scopeSpans"]:
            for sp in ss["spans"]:
                for k in ("traceId", "spanId", "parentSpanId"):
                    if k in sp:
                        sp[k] = base64.b64decode(sp[k]).hex()
    return out


if __name__ == "__main__":
    print(json.dumps(main(sys.argv[1] if len(sys.argv) > 1 else None), indent=2))
