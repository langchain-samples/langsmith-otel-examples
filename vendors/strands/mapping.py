"""Fix up Strands Agents OTLP JSON so it reads well in LangSmith. Stdlib only.

With the recommended semconv opt-in (see README.md), Strands writes prompts, completions,
tool arguments and results as gen_ai.* span attributes, which LangSmith reads directly.
One thing needs fixing:

  container spans   invoke_agent puts gen_ai.request.model on the agent span, and without
                    the opt-in every span carries gen_ai.system. LangSmith makes any span
                    with either one an LLM run, so each agent call shows up as an extra LLM
                    run. Only `chat` spans are model calls and `execute_tool` spans are tool
                    calls; every other Strands operation (invoke_agent,
                    execute_event_loop_cycle, multi-agent nodes) becomes a chain.
                    -> langsmith.span.kind = chain

The shared collector applies the same rule (transform/strands in collector/config.yaml).
This module is for the harness. To send without a collector, use LangSmith's Strands
exporter (langsmith_tracing.py), which applies the same run types. Threads need no
mapping: set langsmith.metadata.thread_id with Agent(trace_attributes=...).

  python mapping.py < fixtures/support_chat.json
"""

from __future__ import annotations

import copy
import json

SCOPE = "strands.telemetry.tracer"
KEEP_OPS = {"chat", "execute_tool"}


def _op(span: dict) -> str | None:
    for a in span.get("attributes", []):
        if a["key"] == "gen_ai.operation.name":
            return a["value"].get("stringValue")
    return None


def map_otlp(otlp: dict) -> dict:
    """Return a copy of a Strands OTLP JSON export with the fix-ups applied."""
    out = copy.deepcopy(otlp)
    for rs in out.get("resourceSpans", []):
        for ss in rs.get("scopeSpans", []):
            if ss.get("scope", {}).get("name") != SCOPE:
                continue
            for span in ss.get("spans", []):
                op = _op(span)
                if op is not None and op not in KEEP_OPS:
                    span["attributes"] = [a for a in span.get("attributes", []) if a["key"] != "langsmith.span.kind"]
                    span["attributes"].append({"key": "langsmith.span.kind", "value": {"stringValue": "chain"}})
    return out


if __name__ == "__main__":
    import sys

    print(json.dumps(map_otlp(json.load(sys.stdin)), indent=2))
