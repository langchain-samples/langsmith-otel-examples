"""Translate ElevenLabs post-call OTLP JSON into LangSmith's OTel conventions.

ElevenLabs emits `elevenlabs.*` attributes only. LangSmith's /otel/v1/traces
endpoint ingests them, but without inputs, outputs, run types, token usage, or
threads, because it reads `gen_ai.*` / `langsmith.*` keys for those. This
module adds those keys and leaves the original attributes in place (LangSmith
keeps them as `otel.span.*` metadata).

Mapping:
  elevenlabs.conversation         -> chain (root); inputs = transcript, outputs = analysis
  elevenlabs.recv.user_transcript -> chain "user_turn"; inputs = user message
  elevenlabs.recv.agent_response  -> llm; inputs = conversation so far, outputs = reply,
                                     usage + cost from elevenlabs.llm_usage.*
  elevenlabs.tool.{name}          -> tool; inputs = params, outputs = result

Every span gets thread_id = conversation_id so calls group in the Threads view. Leaf tool
spanIds are rewritten to a deterministic hash so a live deep-agent run can parent under
them (distributed tracing) before this export arrives.
Works on a single, complete post-call trace (webhook or GET ?format=opentelemetry). This is the
reference for what LangSmith needs; collector/processors/elevenlabs does the same in the collector.
Stdlib only, so harness/ can load it without the demo's dependencies:
  python mapping.py < fixtures/conversation_otlp.json
"""

from __future__ import annotations

import copy
import hashlib
import json
from typing import Any

PREFIX = "elevenlabs."
USAGE_PREFIX = "elevenlabs.llm_usage."
USAGE_CATEGORIES = (  # longest first so "input_cache_read" wins over "input"
    "output_total_reasoning_portion",
    "input_cache_write",
    "input_cache_read",
    "output_total",
    "input",
)
ROOT_METADATA_KEYS = {
    "agent_id",
    "agent_name",
    "conversation_id",
    "conversation_product",
    "status",
    "session.duration_ms",
    "source",
    "user_id",
    "environment",
    "cost",
    "cost_fiat",
    "authorization_method",
    "termination_reason",
}
ROOT_METADATA_PREFIXES = ("analysis.", "dynamic_variable.", "telephony.", "batch.", "visited_agents.")


# ---- Distributed-tracing IDs -------------------------------------------------
# The mapping sets every span's traceId to sha256(conversation_id)[:32] rather than
# relying on ElevenLabs' own value. Tool spans are leaves, so the mapping rewrites their
# spanId to a deterministic value the live deep agent can parent under before the
# ElevenLabs export arrives.


def trace_id_for_conversation(conversation_id: str) -> str:
    """32-hex OpenTelemetry trace ID for an ElevenLabs conversation."""
    return hashlib.sha256(conversation_id.encode()).hexdigest()[:32]


def span_id_for_tool_call(conversation_id: str, tool_name: str, call_index: int = 0) -> str:
    """16-hex OpenTelemetry span ID for the Nth call to `tool_name` in a conversation.

    `call_index` is 0-based, ordered by startTimeUnixNano in the post-call export.
    The live client tool handler and the post-call mapping must agree on this.
    """
    if not isinstance(tool_name, str) or not tool_name or "/" in tool_name or ":" in tool_name:
        raise ValueError(f"tool_name must be a non-empty identifier, got {tool_name!r}")
    if not isinstance(call_index, int) or isinstance(call_index, bool) or call_index < 0:
        raise ValueError(f"call_index must be a non-negative int, got {call_index!r}")
    key = f"{conversation_id}:tool:{tool_name}:{call_index}"
    return hashlib.sha256(key.encode()).hexdigest()[:16]


# ---- OTLP JSON attribute helpers -------------------------------------------


def _decode(value: dict) -> Any:
    if "stringValue" in value:
        return value["stringValue"]
    if "intValue" in value:
        return int(value["intValue"])
    if "doubleValue" in value:
        return float(value["doubleValue"])
    if "boolValue" in value:
        return bool(value["boolValue"])
    return None


def _encode(value: Any) -> dict:
    if isinstance(value, bool):
        return {"boolValue": value}
    if isinstance(value, int):
        return {"intValue": str(value)}
    if isinstance(value, float):
        return {"doubleValue": value}
    if isinstance(value, str):
        return {"stringValue": value}
    return {"stringValue": json.dumps(value, default=str)}


def _attrs(span: dict) -> dict[str, Any]:
    return {a["key"]: _decode(a.get("value", {})) for a in span.get("attributes", [])}


def _maybe_json(raw: Any) -> Any:
    if not isinstance(raw, str):
        return raw
    try:
        return json.loads(raw)
    except ValueError:  # truncated at 4 KB by ElevenLabs, or plain text
        return raw


class _Writer:
    """Collects attributes to add to one span, overwriting existing keys."""

    def __init__(self) -> None:
        self.attrs: dict[str, Any] = {}

    def set(self, key: str, value: Any) -> None:
        if value is not None and value != "":
            self.attrs[key] = value

    def meta(self, key: str, value: Any) -> None:
        self.set(f"langsmith.metadata.{key}", value)

    def apply(self, span: dict) -> None:
        kept = [a for a in span.get("attributes", []) if a["key"] not in self.attrs]
        span["attributes"] = kept + [{"key": k, "value": _encode(v)} for k, v in self.attrs.items()]


# ---- usage ------------------------------------------------------------------


def _usage(attrs: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    """Fold `elevenlabs.llm_usage.{model}.{category}` = {"tokens", "price"} into usage_metadata.

    Model IDs can contain dots (gpt-4.1-mini), so match the category suffix.
    ElevenLabs' `input` excludes cache reads/writes; LangSmith's input_tokens includes them.
    """
    buckets: dict[str, dict[str, float]] = {}
    model = None
    for key, raw in attrs.items():
        if not key.startswith(USAGE_PREFIX):
            continue
        rest = key[len(USAGE_PREFIX) :]
        category = next((c for c in USAGE_CATEGORIES if rest.endswith("." + c)), None)
        if category is None:
            continue
        model = model or rest[: -len(category) - 1]
        value = _maybe_json(raw)
        if not isinstance(value, dict):
            continue
        b = buckets.setdefault(category, {"tokens": 0, "price": 0.0})
        b["tokens"] += int(value.get("tokens") or 0)
        b["price"] += float(value.get("price") or 0)

    if not buckets:
        return {}, model
    tok = lambda c: int(buckets.get(c, {}).get("tokens", 0))
    price = lambda *cs: sum(buckets.get(c, {}).get("price", 0.0) for c in cs)
    input_tokens = tok("input") + tok("input_cache_read") + tok("input_cache_write")
    output_tokens = tok("output_total")
    usage: dict[str, Any] = {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": input_tokens + output_tokens,
        "input_cost": round(price("input", "input_cache_read", "input_cache_write"), 8),
        "output_cost": round(price("output_total"), 8),
        "total_cost": round(price("input", "input_cache_read", "input_cache_write", "output_total"), 8),
    }
    details = {
        k: v
        for k, v in {"cache_read": tok("input_cache_read"), "cache_creation": tok("input_cache_write")}.items()
        if v
    }
    if details:
        usage["input_token_details"] = details
    if tok("output_total_reasoning_portion"):
        usage["output_token_details"] = {"reasoning": tok("output_total_reasoning_portion")}
    return usage, model


# ---- main -------------------------------------------------------------------


def _messages(transcript: list[dict]) -> list[dict]:
    return [{"role": t["role"], "content": t["text"]} for t in transcript if t["text"]]


def unwrap(otlp: dict) -> dict:
    """The bare OTLP export (`{"resourceSpans": [...]}`) from itself, the webhook envelope
    (`{"type": ..., "data": {"otlp_traces": {...}}}`), or a GET conversation body."""
    if "data" in otlp and isinstance(otlp["data"], dict):
        otlp = otlp["data"].get("otlp_traces", otlp["data"])
    elif "otlp_traces" in otlp:
        otlp = otlp["otlp_traces"]
    return {"resourceSpans": otlp.get("resourceSpans", [])}


def transform(otlp: dict) -> dict:
    """Return a copy of an ElevenLabs OTLP JSON export with LangSmith attributes added.

    Accepts anything `unwrap` does. collector/processors/elevenlabs does the same in the
    collector; fixtures/conversation_mapped.json keeps the two in step.
    """
    out = copy.deepcopy(unwrap(otlp))

    for rs in out["resourceSpans"]:
        resource = {a["key"]: _decode(a.get("value", {})) for a in rs.get("resource", {}).get("attributes", [])}
        spans = [sp for ss in rs.get("scopeSpans", []) for sp in ss.get("spans", [])]
        parsed = {id(sp): _attrs(sp) for sp in spans}

        root = next((sp for sp in spans if sp["name"] == "elevenlabs.conversation"), None)
        root_attrs = parsed[id(root)] if root else {}
        conversation_id = root_attrs.get("elevenlabs.conversation_id") or resource.get("elevenlabs.conversation_id")
        agent_id = root_attrs.get("elevenlabs.agent_id") or resource.get("elevenlabs.agent_id")
        agent_name = root_attrs.get("elevenlabs.agent_name")

        # Transcript in order, from the transcript spans.
        turn_spans = [sp for sp in spans if sp["name"].startswith("elevenlabs.recv.")]
        turn_spans.sort(key=lambda sp: (parsed[id(sp)].get("elevenlabs.turn.index", 0), int(sp["startTimeUnixNano"])))
        transcript = []
        for sp in turn_spans:
            a = parsed[id(sp)]
            is_user = sp["name"] == "elevenlabs.recv.user_transcript"
            transcript.append(
                {
                    "span": id(sp),
                    "role": "user" if is_user else "assistant",
                    "text": a.get("elevenlabs.user.text" if is_user else "elevenlabs.agent.text") or "",
                }
            )

        # Rewrite traceIds and leaf tool spanIds so a live deep-agent run can parent
        # under them before this post-call export reaches LangSmith.
        if conversation_id:
            trace_id = trace_id_for_conversation(conversation_id)
            for sp in spans:
                sp["traceId"] = trace_id
            tool_spans = [sp for sp in spans if sp["name"].startswith("elevenlabs.tool.")]
            tool_spans.sort(key=lambda sp: (int(sp["startTimeUnixNano"]), sp["spanId"]))
            tool_counts: dict[str, int] = {}
            for sp in tool_spans:
                a = parsed[id(sp)]
                name = a.get("elevenlabs.tool.name") or sp["name"][len("elevenlabs.tool.") :]
                idx = tool_counts.get(name, 0)
                tool_counts[name] = idx + 1
                sp["spanId"] = span_id_for_tool_call(conversation_id, name, idx)
                for attr in sp.get("attributes", []):
                    if attr["key"] == "elevenlabs.tool_span_id":
                        attr["value"] = {"stringValue": sp["spanId"]}

        for sp in spans:
            a = parsed[id(sp)]
            w = _Writer()
            w.meta("thread_id", conversation_id)
            w.meta("conversation_id", conversation_id)
            w.meta("agent_id", a.get("elevenlabs.turn.agent_id") or agent_id)
            w.meta("ls_provider", "elevenlabs")

            if sp is root:
                w.set("langsmith.span.kind", "chain")
                w.set("langsmith.trace.name", agent_name or "ElevenLabs conversation")
                sp["name"] = agent_name or "ElevenLabs conversation"
                w.set("gen_ai.prompt", json.dumps({"messages": _messages(transcript)}))
                outputs = {
                    "status": a.get("elevenlabs.status"),
                    "termination_reason": a.get("elevenlabs.termination_reason"),
                    "call_successful": a.get("elevenlabs.analysis.call_successful"),
                    "summary": a.get("elevenlabs.analysis.transcript_summary"),
                    "evaluation": {
                        k.split(".")[-1]: _maybe_json(v)
                        for k, v in a.items()
                        if k.startswith("elevenlabs.analysis.evaluation_criteria_results.")
                    }
                    or None,
                    "data_collection": {
                        k.split(".")[-1]: _maybe_json(v)
                        for k, v in a.items()
                        if k.startswith("elevenlabs.analysis.data_collection_results.")
                    }
                    or None,
                }
                w.set("gen_ai.completion", json.dumps({k: v for k, v in outputs.items() if v is not None}))
                for key, value in a.items():
                    short = key[len(PREFIX) :] if key.startswith(PREFIX) else None
                    if short and (short in ROOT_METADATA_KEYS or short.startswith(ROOT_METADATA_PREFIXES)):
                        # "source" is the collector's vendor tag; keep ElevenLabs' own value apart.
                        name = "elevenlabs_source" if short == "source" else short.replace(".", "_")
                        w.meta(name, value)

            elif sp["name"] == "elevenlabs.recv.user_transcript":
                w.set("langsmith.span.kind", "chain")
                sp["name"] = "user_turn"
                w.set(
                    "gen_ai.prompt",
                    json.dumps({"messages": [{"role": "user", "content": a.get("elevenlabs.user.text", "")}]}),
                )
                w.meta("turn_index", a.get("elevenlabs.turn.index"))
                w.meta("interrupted", a.get("elevenlabs.interrupted"))

            elif sp["name"] == "elevenlabs.recv.agent_response":
                w.set("langsmith.span.kind", "llm")
                usage, usage_model = _usage(a)
                model = a.get("elevenlabs.producing_llm") or a.get("elevenlabs.llm_override") or usage_model
                sp["name"] = "agent_response"
                idx = next(i for i, t in enumerate(transcript) if t["span"] == id(sp))
                w.set("gen_ai.prompt", json.dumps({"messages": _messages(transcript[:idx])}))
                reply: dict[str, Any] = {"role": "assistant", "content": a.get("elevenlabs.agent.text", "")}
                w.set("gen_ai.completion", json.dumps({"messages": [reply]}))
                if model:
                    w.set("gen_ai.request.model", model)
                    w.set("gen_ai.response.model", model)
                    w.meta("ls_model_name", model)
                if usage:
                    w.set("langsmith.usage_metadata", json.dumps(usage))
                for key, value in a.items():
                    if key.startswith("elevenlabs.metric."):
                        w.meta(key[len("elevenlabs.metric.") :], value)
                for key in (
                    "voice_id",
                    "interrupted",
                    "ignored_as_backchannel",
                    "platform_event",
                    "reasoning_content",
                    "rag.retrieval_query",
                    "rag.latency_ms",
                    "turn.workflow_node_id",
                    "turn.branch_id",
                    "turn.version_id",
                    "turn.index",
                ):
                    w.meta(key.replace(".", "_"), a.get(PREFIX + key))
                if a.get("elevenlabs.interrupted"):
                    w.set("langsmith.span.tags", "interrupted")

            elif sp["name"].startswith("elevenlabs.tool."):
                w.set("langsmith.span.kind", "tool")
                name = a.get("elevenlabs.tool.name") or sp["name"][len("elevenlabs.tool.") :]
                sp["name"] = name
                params, result = a.get("elevenlabs.tool.params"), a.get("elevenlabs.tool.result")
                if params is not None:
                    w.set("gen_ai.prompt", params)
                if result is not None:
                    w.set("gen_ai.completion", result)
                w.meta("tool_latency_ms", a.get("elevenlabs.tool.latency_ms"))

            w.apply(sp)
    return out


# The interface harness/ expects from every vendor mapping.
map_otlp = transform


if __name__ == "__main__":
    import sys

    print(json.dumps(transform(json.load(sys.stdin)), indent=2))
