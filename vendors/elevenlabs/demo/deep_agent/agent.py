"""Care navigator: a LangChain deep agent the voice agent hands harder questions to.

Both TRACE_VIA=collector and TRACE_VIA=direct run the LangSmith SDK in OTel mode
so spans leave as OTLP. With a conversation ID and parent tool name, the root span
nests under ElevenLabs' ask_care_navigator tool span via a deterministic remote
SpanContext (distributed tracing). thread_id still groups everything in Threads.

Try it on its own:
  uv run python -m demo.deep_agent.agent "Does Gold PPO cover physical therapy, and when can I book?"
"""

from __future__ import annotations

import os
import sys
import uuid
from contextlib import contextmanager
from typing import Iterator

from dotenv import load_dotenv

load_dotenv()


def configure_tracing() -> None:
    """Point LangSmith tracing at the collector (OTLP) or straight at LangSmith."""
    os.environ.setdefault("LANGSMITH_TRACING", "true")
    os.environ.setdefault("LANGSMITH_TRACING_MODE", "otel")
    os.environ.setdefault("OTEL_SERVICE_NAME", "care-navigator-deep-agent")
    if os.environ.get("TRACE_VIA", "collector").strip().lower() == "direct":
        # OTel mode posts to LangSmith's OTLP endpoint. Derive the API URL for the
        # SDK, and leave OTEL_EXPORTER_OTLP_HEADERS unset so langsmith[otel] adds
        # x-api-key and Langsmith-Project itself.
        otlp = os.environ.get("LANGSMITH_OTLP_TRACES_ENDPOINT", "")
        if otlp.endswith("/otel/v1/traces"):
            os.environ.setdefault("LANGSMITH_ENDPOINT", otlp.removesuffix("/otel/v1/traces"))
        if otlp:
            os.environ.setdefault("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", otlp)
        return
    os.environ.setdefault("OTEL_EXPORTER_OTLP_ENDPOINT", os.environ.get("OTEL_COLLECTOR_URL", "http://localhost:4318"))
    # The collector adds LangSmith auth, so the app never needs to know the destination.
    os.environ.setdefault("OTEL_EXPORTER_OTLP_HEADERS", "x-source=deep-agent")


configure_tracing()

from deepagents import create_deep_agent  # noqa: E402

from demo.deep_agent.clinic_data import COVERAGE, POLICIES, SLOTS  # noqa: E402
from mapping import span_id_for_tool_call, trace_id_for_conversation  # noqa: E402

SYSTEM_PROMPT = """You are a care navigator for a multi-specialty clinic. A voice assistant
forwards you questions from callers. Use your tools to look up policies, insurance coverage,
and open appointment slots. Check every fact with a tool before stating it.

Your answer is read aloud on a phone call: reply in at most three short sentences, plain
language, no lists or markdown. If you cannot find something, say so."""


def search_policies(topic: str) -> str:
    """Look up a clinic policy. Topics include cancellation, new patients, telehealth, referrals, hours, parking."""
    topic = topic.lower()
    hits = [text for key, text in POLICIES.items() if key in topic or topic in key]
    return "\n".join(hits) or f"No policy found for '{topic}'. Known topics: {', '.join(POLICIES)}."


def check_coverage(plan: str, service: str) -> str:
    """Check what an insurance plan (e.g. 'Silver HMO', 'Gold PPO') covers for a service."""
    result = COVERAGE.get((plan.lower().strip(), service.lower().strip()))
    return result or f"No coverage record for {plan} / {service}."


def find_slots(specialty: str, day: str = "") -> str:
    """Find open appointment slots for a specialty, optionally on a given weekday."""
    days = SLOTS.get(specialty.lower().strip())
    if not days:
        return f"Unknown specialty '{specialty}'. Known: {', '.join(SLOTS)}."
    if day:
        times = days.get(day.lower().strip(), [])
        return f"{specialty} on {day}: {', '.join(times) or 'no openings'}."
    return "; ".join(f"{d}: {', '.join(t)}" for d, t in days.items())


def build_agent(model=None):
    return create_deep_agent(
        model=model or os.environ.get("DEEP_AGENT_MODEL", "anthropic:claude-sonnet-4-5"),
        tools=[search_policies, check_coverage, find_slots],
        system_prompt=SYSTEM_PROMPT,
        name="care_navigator",
    )


_agent = None


@contextmanager
def _elevenlabs_tool_parent(conversation_id: str, tool_name: str, tool_call_index: int) -> Iterator[None]:
    """Attach a remote SpanContext matching the post-call ElevenLabs tool span."""
    from opentelemetry import context, trace
    from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags

    parent = SpanContext(
        trace_id=int(trace_id_for_conversation(conversation_id), 16),
        span_id=int(span_id_for_tool_call(conversation_id, tool_name, tool_call_index), 16),
        is_remote=True,
        trace_flags=TraceFlags(TraceFlags.SAMPLED),
    )
    token = context.attach(trace.set_span_in_context(NonRecordingSpan(parent)))
    try:
        yield
    finally:
        context.detach(token)


def ask(
    question: str,
    conversation_id: str | None = None,
    agent=None,
    parent_tool: str | None = None,
    tool_call_index: int = 0,
) -> str:
    """Answer one question. `conversation_id` links this run to the ElevenLabs call.

    When `parent_tool` is set, the care_navigator root span nests under that
    ElevenLabs tool span (same traceId / parentSpanId the post-call mapping emits).
    """
    global _agent
    if agent is None:
        _agent = _agent or build_agent()
        agent = _agent
    thread_id = conversation_id or f"local-{uuid.uuid4()}"

    def _invoke() -> str:
        result = agent.invoke(
            {"messages": [{"role": "user", "content": question}]},
            config={
                "run_name": "care_navigator",
                "tags": ["deep-agent", "care-navigator"],
                "metadata": {
                    "thread_id": thread_id,
                    "elevenlabs_conversation_id": conversation_id,
                    "source": "deep-agent",
                },
            },
        )
        return result["messages"][-1].text

    if conversation_id and parent_tool:
        with _elevenlabs_tool_parent(conversation_id, parent_tool, tool_call_index):
            return _invoke()
    return _invoke()


def flush_traces() -> None:
    """Export buffered traces before the process exits (both tracing modes)."""
    try:
        from langchain_core.tracers.langchain import wait_for_all_tracers

        wait_for_all_tracers()
    except Exception:  # noqa: BLE001 - best effort on shutdown
        pass
    try:
        from opentelemetry import trace

        provider = trace.get_tracer_provider()
        if hasattr(provider, "force_flush"):
            provider.force_flush()
    except Exception:  # noqa: BLE001 - best effort on shutdown
        pass


if __name__ == "__main__":
    q = " ".join(sys.argv[1:]) or "Does the Gold PPO plan cover physical therapy, and when is the next opening?"
    print(ask(q))
    flush_traces()
