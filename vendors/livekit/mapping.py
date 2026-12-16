"""Fix up LiveKit Agents OTLP JSON so it reads well in LangSmith. Stdlib only.

LiveKit already emits OpenTelemetry GenAI attributes, so most spans map without help:
`llm_request` becomes an LLM run (messages, tools, token usage) and `function_tool` a tool
run. Two things need fixing:

  wrapper spans   LiveKit puts gen_ai.request.model on spans that wrap or aren't LLM calls:
                  llm_node, llm_request_run, start_agent_activity, and in voice sessions
                  user_turn (STT model), tts_node and tts_request (TTS model). LangSmith
                  makes any span with a model name an LLM run, so each model call would show
                  up three times and speech steps would look like LLM calls. Real inference
                  spans also set gen_ai.operation.name to chat, generate_content or
                  text_completion; every other span with a model becomes a chain.
                  -> langsmith.span.kind = chain
  agent_turn      the user's words and the reply are in lk.pii.* attributes, which LangSmith
                  keeps as metadata only.
                  -> input.value / output.value, so the turn has inputs and outputs

The shared collector applies the same rules (transform/livekit in collector/config.yaml),
which is the normal place for them. This module is for the harness and for sending
without a collector. Threads need no mapping: set langsmith.metadata.thread_id with
`set_tracer_provider(metadata=...)` in your agent (see README.md).

  python mapping.py < fixtures/support_call.json
"""

from __future__ import annotations

import copy
import json

SCOPE = "livekit-agents"
INFERENCE_OPS = {"chat", "generate_content", "text_completion"}
TURN_IO = {"input.value": "lk.pii.user_input", "output.value": "lk.pii.response.text"}


def _set(span: dict, key: str, value: dict) -> None:
    span["attributes"] = [a for a in span.get("attributes", []) if a["key"] != key] + [{"key": key, "value": value}]


def is_wrapper(attributes: dict) -> bool:
    """A span with a model name that isn't a model call. Takes decoded attribute values."""
    return "gen_ai.request.model" in attributes and attributes.get("gen_ai.operation.name") not in INFERENCE_OPS


def _decoded(span: dict) -> dict:
    return {a["key"]: next(iter(a["value"].values()), None) for a in span.get("attributes", []) if a.get("value")}


def map_otlp(otlp: dict) -> dict:
    """Return a copy of a LiveKit OTLP JSON export with the fix-ups applied."""
    out = copy.deepcopy(otlp)
    for rs in out.get("resourceSpans", []):
        for ss in rs.get("scopeSpans", []):
            if ss.get("scope", {}).get("name") != SCOPE:
                continue
            for span in ss.get("spans", []):
                if is_wrapper(_decoded(span)):
                    _set(span, "langsmith.span.kind", {"stringValue": "chain"})
                if span["name"] == "agent_turn":
                    current = {a["key"]: a["value"] for a in span.get("attributes", [])}
                    for target, source in TURN_IO.items():
                        if source in current:
                            _set(span, target, current[source])
    return out


if __name__ == "__main__":
    import sys

    print(json.dumps(map_otlp(json.load(sys.stdin)), indent=2))
