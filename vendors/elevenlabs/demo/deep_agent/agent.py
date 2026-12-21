"""Care navigator: a LangChain deep agent the voice agent hands harder questions to.

With TRACE_VIA=collector (default), the LangSmith SDK runs in OTel mode, so spans
leave the process as OTLP and pass through the collector like the ElevenLabs
traces. With TRACE_VIA=direct, it uses normal LangSmith tracing. Each run is
tagged with the ElevenLabs conversation ID as `thread_id`, which puts the voice
call and the deep agent work in the same LangSmith thread.

Try it on its own:
  uv run python -m demo.deep_agent.agent "Does Gold PPO cover physical therapy, and when can I book?"
"""

from __future__ import annotations

import os
import sys
import uuid

from dotenv import load_dotenv

load_dotenv()


def configure_tracing() -> None:
    """Point LangSmith tracing at the collector (OTLP) or straight at LangSmith."""
    os.environ.setdefault("LANGSMITH_TRACING", "true")
    if os.environ.get("TRACE_VIA", "collector").strip().lower() == "direct":
        # Normal LangSmith SDK tracing. Derive the API URL from the OTLP endpoint so
        # self-hosted works with one setting: https://host/api/v1/otel/v1/traces -> https://host/api/v1
        otlp = os.environ.get("LANGSMITH_OTLP_TRACES_ENDPOINT", "")
        if otlp.endswith("/otel/v1/traces"):
            os.environ.setdefault("LANGSMITH_ENDPOINT", otlp.removesuffix("/otel/v1/traces"))
        return
    os.environ.setdefault("LANGSMITH_TRACING_MODE", "otel")
    os.environ.setdefault("OTEL_EXPORTER_OTLP_ENDPOINT", os.environ.get("OTEL_COLLECTOR_URL", "http://localhost:4318"))
    os.environ.setdefault("OTEL_SERVICE_NAME", "care-navigator-deep-agent")
    # The collector adds LangSmith auth, so the app never needs to know the destination.
    os.environ.setdefault("OTEL_EXPORTER_OTLP_HEADERS", "x-source=deep-agent")


configure_tracing()

from deepagents import create_deep_agent  # noqa: E402

from demo.deep_agent.clinic_data import COVERAGE, POLICIES, SLOTS  # noqa: E402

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


def ask(question: str, conversation_id: str | None = None, agent=None) -> str:
    """Answer one question. `conversation_id` links this run to the ElevenLabs call."""
    global _agent
    if agent is None:
        _agent = _agent or build_agent()
        agent = _agent
    thread_id = conversation_id or f"local-{uuid.uuid4()}"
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
