"""Record a real LiveKit Agents trace offline, for fixtures/support_call.json.

Runs a text-only AgentSession with a scripted LLM (no LiveKit server, model, or API keys)
and exports the spans LiveKit emits as OTLP JSON. Re-record after upgrading livekit-agents:

  uv run python fixtures/record.py room-demo-0001 > fixtures/support_call.json

The argument is the thread ID, set with set_tracer_provider(metadata=...) as in
langsmith_tracing.py. The fixture is raw LiveKit output: no LangSmith fix-ups applied.
"""

import asyncio
import base64
import json
import sys

from google.protobuf.json_format import MessageToDict
from livekit.agents import Agent, AgentSession, RunContext, function_tool, llm
from livekit.agents.telemetry import set_tracer_provider
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS
from opentelemetry.exporter.otlp.proto.common.trace_encoder import encode_spans
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

ORDERS = {"1042": "shipped Tuesday, arriving Friday"}


class ScriptedStream(llm.LLMStream):
    def __init__(self, owner, *, step, **kw):
        self._step = step
        super().__init__(owner, **kw)

    async def _run(self):
        s = self._step
        calls = [
            llm.FunctionToolCall(name=n, arguments=json.dumps(a), call_id=f"call_{n}") for n, a in s.get("tools", [])
        ]
        self._event_ch.send_nowait(
            llm.ChatChunk(id="chunk", delta=llm.ChoiceDelta(role="assistant", content=s.get("text"), tool_calls=calls))
        )
        self._event_ch.send_nowait(
            llm.ChatChunk(
                id="chunk",
                usage=llm.CompletionUsage(
                    prompt_tokens=s["in"], completion_tokens=s["out"], total_tokens=s["in"] + s["out"]
                ),
            )
        )


class ScriptedLLM(llm.LLM):
    def __init__(self, script):
        super().__init__()
        self._script = list(script)

    @property
    def model(self):
        return "gpt-4.1-mini"

    @property
    def provider(self):
        return "openai"

    def chat(self, *, chat_ctx, tools=None, conn_options=DEFAULT_API_CONNECT_OPTIONS, **kw):
        return ScriptedStream(
            self, step=self._script.pop(0), chat_ctx=chat_ctx, tools=tools or [], conn_options=conn_options
        )


class SupportAgent(Agent):
    def __init__(self):
        super().__init__(instructions="You are a phone support agent for an online store. Keep replies short.")

    @function_tool
    async def lookup_order(self, context: RunContext, order_id: str) -> str:
        """Look up the shipping status of an order."""
        return ORDERS.get(order_id, "not found")


async def main(thread_id: str | None):
    exporter = InMemorySpanExporter()
    provider = TracerProvider(resource=Resource.create({"service.name": "livekit-support-agent"}))
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    set_tracer_provider(provider, metadata={"langsmith.metadata.thread_id": thread_id} if thread_id else None)
    script = [
        {"tools": [("lookup_order", {"order_id": "1042"})], "in": 412, "out": 18},
        {"text": "Order 1042 shipped Tuesday and should arrive Friday.", "in": 455, "out": 14},
        {"text": "You're welcome. Have a good day!", "in": 480, "out": 9},
    ]
    async with AgentSession(llm=ScriptedLLM(script)) as session:
        await session.start(SupportAgent())
        await session.run(user_input="Hi, where is my order 1042?")
        await session.run(user_input="Great, thanks.")
    provider.force_flush()
    spans = exporter.get_finished_spans()
    out = MessageToDict(encode_spans(spans))
    for rs in out["resourceSpans"]:
        for ss in rs["scopeSpans"]:
            for sp in ss["spans"]:
                for k in ("traceId", "spanId", "parentSpanId"):
                    if k in sp:
                        sp[k] = base64.b64decode(sp[k]).hex()
    return out


if __name__ == "__main__":
    print(json.dumps(asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else None)), indent=2))
