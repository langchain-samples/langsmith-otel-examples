"""Shared pieces for the harness: OTLP JSON helpers, vendor loading, and run prediction.

Stdlib only, so vendor mappings and checks run without installing anything.

`predict_runs` approximates how LangSmith's OTLP endpoint turns spans into runs: run name,
run type, whether inputs, outputs, and token usage are filled in, and the thread ID. It
follows the public rules of LangSmith's converter (`langsmith.*`, `gen_ai.*` attributes and
GenAI span events, OpenInference keys) but is not the converter itself. `harness/verify.py` is the real check: it sends to LangSmith and
reads the runs back.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import os
import secrets
import time
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
VENDORS_DIR = REPO_ROOT / "vendors"
THREAD_KEYS = ("langsmith.metadata.thread_id", "langsmith.metadata.session_id", "langsmith.metadata.conversation_id")

# ---- OTLP JSON --------------------------------------------------------------


def decode(value: dict) -> Any:
    if "stringValue" in value:
        return value["stringValue"]
    if "intValue" in value:
        return int(value["intValue"])
    if "doubleValue" in value:
        return float(value["doubleValue"])
    if "boolValue" in value:
        return bool(value["boolValue"])
    if "arrayValue" in value:
        return [decode(v) for v in value["arrayValue"].get("values", [])]
    if "kvlistValue" in value:
        return {kv["key"]: decode(kv.get("value", {})) for kv in value["kvlistValue"].get("values", [])}
    return None


def attrs(item: dict) -> dict[str, Any]:
    return {a["key"]: decode(a.get("value", {})) for a in item.get("attributes", [])}


def iter_spans(otlp: dict) -> Iterator[tuple[dict, dict, dict]]:
    """Yield (resource, scope, span) for every span."""
    for rs in otlp.get("resourceSpans", []):
        for ss in rs.get("scopeSpans", []):
            for sp in ss.get("spans", []):
                yield rs.get("resource", {}), ss.get("scope", {}), sp


def merge(payloads: list[dict]) -> dict:
    return {"resourceSpans": [rs for p in payloads for rs in p.get("resourceSpans", [])]}


def read_archive(path: Path) -> dict:
    """Read the collector's file exporter output (one OTLP JSON document per line)."""
    lines = [line for line in path.read_text().splitlines() if line.strip()]
    return merge([json.loads(line) for line in lines])


def refresh_ids(otlp: dict, now_ns: int | None = None) -> dict:
    """Copy with new trace and span IDs, shifted so the trace ends now.

    Lets you send the same fixture more than once without LangSmith treating it as an
    update of an earlier run, and keeps it inside the default time window.
    """
    out = copy.deepcopy(otlp)
    spans = [sp for _, _, sp in iter_spans(out)]
    if not spans:
        return out
    new_ids: dict[str, str] = {}

    def remap(old: str, nbytes: int) -> str:
        if old not in new_ids:
            new_ids[old] = secrets.token_hex(nbytes)
        return new_ids[old]

    end = max(int(sp.get("endTimeUnixNano") or sp["startTimeUnixNano"]) for sp in spans)
    shift = (now_ns or time.time_ns()) - end
    for sp in spans:
        sp["traceId"] = remap(sp["traceId"], 16)
        sp["spanId"] = remap(sp["spanId"], 8)
        if sp.get("parentSpanId"):
            sp["parentSpanId"] = remap(sp["parentSpanId"], 8)
        for key in ("startTimeUnixNano", "endTimeUnixNano"):
            if sp.get(key):
                sp[key] = str(int(sp[key]) + shift)
        for ev in sp.get("events", []):
            if ev.get("timeUnixNano"):
                ev["timeUnixNano"] = str(int(ev["timeUnixNano"]) + shift)
    return out


def trace_ids(otlp: dict) -> list[str]:
    return sorted({sp["traceId"] for _, _, sp in iter_spans(otlp)})


# ---- vendors ----------------------------------------------------------------


class Vendor:
    """A folder under vendors/ with an expected.json."""

    def __init__(self, path: Path):
        self.path = path
        self.name = path.name
        self.spec = json.loads((path / "expected.json").read_text())

    def __repr__(self) -> str:
        return f"Vendor({self.name})"

    @property
    def fixture(self) -> dict:
        return json.loads((self.path / self.spec["fixture"]).read_text())

    @property
    def mapping_runs_in(self) -> str | None:
        """'bridge' (your code before export), 'collector' (the shared collector), or None."""
        return (self.spec.get("mapping") or {}).get("runs_in")

    def map(self, otlp: dict) -> dict:
        """Apply the vendor's mapping.py, or return the payload unchanged if it has none."""
        mapping = self.spec.get("mapping")
        if not mapping:
            return otlp
        file = self.path / mapping["file"]
        spec = importlib.util.spec_from_file_location(f"vendor_mapping_{self.name}", file)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.map_otlp(otlp)

    def payload(self, stage: str) -> dict:
        """The fixture as LangSmith would receive it: 'raw' (straight from the vendor) or 'mapped'."""
        if stage == "raw":
            return self.fixture
        if stage == "mapped":
            return self.map(self.fixture)
        raise ValueError(f"unknown stage {stage!r}")

    def spans_from(self, otlp: dict) -> dict:
        """Only this vendor's spans, picked by the source tag the shared collector adds."""
        tag = self.spec.get("source_tag")
        keep = {"resourceSpans": []}
        for rs in otlp.get("resourceSpans", []):
            scope_spans = []
            for ss in rs.get("scopeSpans", []):
                spans = [sp for sp in ss.get("spans", []) if attrs(sp).get("langsmith.metadata.source") == tag]
                if spans:
                    scope_spans.append({**ss, "spans": spans})
            if scope_spans:
                keep["resourceSpans"].append({**rs, "scopeSpans": scope_spans})
        return keep


def vendors(names: list[str] | None = None) -> list[Vendor]:
    found = [Vendor(p.parent) for p in sorted(VENDORS_DIR.glob("*/expected.json"))]
    if names:
        found = [v for v in found if v.name in names]
        missing = set(names) - {v.name for v in found}
        if missing:
            raise SystemExit(f"no vendor folder with expected.json: {', '.join(sorted(missing))}")
    return found


# ---- prediction ---------------------------------------------------------------

RUN_TYPES = {"tool", "chain", "llm", "retriever", "embedding", "prompt", "parser"}
INPUT_KEYS = (
    "gen_ai.input.messages",
    "input.value",
    "traceloop.entity.input",
    "gen_ai.prompt",
    "gen_ai.tool.call.arguments",
    "gen_ai.system_instructions",
)
OUTPUT_KEYS = (
    "gen_ai.output.messages",
    "output.value",
    "traceloop.entity.output",
    "gen_ai.completion",
    "gen_ai.tool.call.result",
)
USAGE_KEYS = (
    "langsmith.usage_metadata",
    "gen_ai.usage.input_tokens",
    "gen_ai.usage.output_tokens",
    "gen_ai.usage.prompt_tokens",
    "gen_ai.usage.completion_tokens",
    "llm.token_count.prompt",
)


def _filled(a: dict, key: str) -> bool:
    v = a.get(key)
    return v is not None and v != "" and v != "[]" and v != "{}"


def _indexed(a: dict, prefix: str) -> bool:
    return any(k.startswith(prefix + ".") and k[len(prefix) + 1 :].split(".")[0].isdigit() for k in a)


def run_type(a: dict) -> str:
    """Base kind rule, then the tool rules, which win when present (as in LangSmith)."""
    kind = "chain"
    if "langsmith.span.kind" in a:
        k = str(a["langsmith.span.kind"]).lower()
        kind = k if k in RUN_TYPES else "chain"
    elif "gen_ai.system" in a or "gen_ai.request.model" in a:
        kind = "llm"
    elif "gen_ai.operation.name" in a:
        op = str(a["gen_ai.operation.name"]).lower()
        kind = {"chat": "llm", "completion": "llm", "embedding": "embedding", "execute_tool": "tool"}.get(op, "chain")
    elif "openinference.span.kind" in a or "traceloop.span.kind" in a:
        k = str(a.get("openinference.span.kind") or a.get("traceloop.span.kind")).lower()
        kind = {"tool": "tool", "llm": "llm", "retriever": "retriever", "embedding": "embedding"}.get(k, "chain")
    if (
        a.get("gen_ai.tool.name") is not None
        or str(a.get("gen_ai.operation.name", "")).lower() == "execute_tool"
        or "gen_ai.tool.call.arguments" in a
        or "gen_ai.tool.call.result" in a
    ):
        kind = "tool"
    return kind


# GenAI span events LangSmith reads. Each counts only if it carries one of the keys the
# converter extracts; Semantic Kernel puts the whole message in gen_ai.event.content.
_MESSAGE_KEYS = ("content", "role", "gen_ai.event.content")
_CHOICE_KEYS = ("finish_reason", "message", "message.content", "message.role", "gen_ai.event.content")
INPUT_EVENTS = {"gen_ai.system.message", "gen_ai.user.message"}
OUTPUT_EVENTS = {"gen_ai.assistant.message", "gen_ai.tool.message"}


def _event_io(sp: dict) -> tuple[bool, bool]:
    """Whether the span's events fill inputs and outputs (LangSmith reads these first)."""
    inputs = outputs = False
    for ev in sp.get("events", []):
        name, a = ev.get("name"), attrs(ev)
        if name == "gen_ai.content.prompt":
            inputs |= isinstance(a.get("gen_ai.prompt"), str)
        elif name == "gen_ai.content.completion":
            outputs |= isinstance(a.get("gen_ai.completion"), str)
        elif name in INPUT_EVENTS:
            inputs |= any(a.get(k) is not None for k in _MESSAGE_KEYS)
        elif name in OUTPUT_EVENTS:
            outputs |= any(a.get(k) is not None for k in _MESSAGE_KEYS)
        elif name == "gen_ai.choice":
            outputs |= any(a.get(k) not in (None, "") for k in _CHOICE_KEYS) or "tool_calls.0.id" in a
    return inputs, outputs


def _is_tool_call(a: dict) -> bool:
    return str(a.get("gen_ai.operation.name", "")).lower() == "execute_tool" or any(
        k in a for k in ("tool_arguments", "tool_response", "gen_ai.tool.call.arguments", "gen_ai.tool.call.result")
    )


def run_name(name: str, a: dict) -> str:
    """LangSmith replaces the span name with the first of these that is set."""
    for key, applies in (
        ("langsmith.trace.name", True),
        ("traceloop.entity.name", True),
        ("tool.name", str(a.get("openinference.span.kind", "")) == "TOOL"),
        ("gen_ai.tool.name", _is_tool_call(a)),
    ):
        if applies and isinstance(a.get(key), str) and a[key]:
            return a[key]
    return name


def predict_runs(otlp: dict) -> list[dict]:
    """One summary per span: name, run_type, inputs, outputs, usage, thread_id."""
    runs = []
    for _, _, sp in iter_spans(otlp):
        a = attrs(sp)
        event_inputs, event_outputs = _event_io(sp)
        usage = any(_filled(a, k) for k in USAGE_KEYS)
        runs.append(
            {
                "name": run_name(sp["name"], a),
                "run_type": run_type(a),
                "inputs": event_inputs or any(_filled(a, k) for k in INPUT_KEYS) or _indexed(a, "gen_ai.prompt"),
                # Token usage is stored under outputs.usage_metadata, so it creates outputs too.
                "outputs": (
                    event_outputs
                    or usage
                    or any(_filled(a, k) for k in OUTPUT_KEYS)
                    or _indexed(a, "gen_ai.completion")
                ),
                "usage": usage,
                "thread_id": next((a[k] for k in THREAD_KEYS if a.get(k)), None),
            }
        )
    return runs


# ---- comparison -----------------------------------------------------------------


def summarize(runs: list[dict]) -> dict:
    return {
        "runs": len(runs),
        "run_types": dict(sorted(Counter(r["run_type"] for r in runs).items())),
        "with_inputs": sum(r["inputs"] for r in runs),
        "with_outputs": sum(r["outputs"] for r in runs),
        "with_usage": sum(r["usage"] for r in runs),
        "with_thread_id": sum(bool(r["thread_id"]) for r in runs),
    }


def compare(expected: dict, runs: list[dict]) -> list[str]:
    """Differences between an expected.json stage and run summaries (predicted or read back)."""
    errors = []
    got = Counter(r["run_type"] for r in runs)
    for rt, n in expected.get("run_types", {}).items():
        if got.get(rt, 0) != n:
            errors.append(f"expected {n} {rt} runs, got {got.get(rt, 0)}")
    for rt in set(got) - set(expected.get("run_types", {})):
        errors.append(f"expected no {rt} runs, got {got[rt]}")

    want_thread = expected.get("thread_id")
    if want_thread:
        bad = [r["name"] for r in runs if r["thread_id"] != want_thread]
        if bad:
            errors.append(f"{len(bad)} runs without thread_id={want_thread!r}, e.g. {bad[0]}")
    elif want_thread is False and any(r["thread_id"] for r in runs):
        errors.append("expected no thread_id, but some runs have one")

    for want in expected.get("runs", []):
        matching = [r for r in runs if r["name"] == want["name"]]
        if "count" in want and len(matching) != want["count"]:
            errors.append(f"{want['name']}: expected {want['count']} runs, got {len(matching)}")
        for r in matching:
            for field in ("run_type", "inputs", "outputs", "usage"):
                if field in want and r[field] != want[field]:
                    errors.append(f"{want['name']}: expected {field}={want[field]!r}, got {r[field]!r}")
                    break
    return errors


def env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name, "")
    return value if value else default


def langsmith_otlp_endpoint() -> str:
    """LANGSMITH_OTLP_TRACES_ENDPOINT, else LANGSMITH_ENDPOINT + /otel/v1/traces, else US cloud."""
    if env("LANGSMITH_OTLP_TRACES_ENDPOINT"):
        return env("LANGSMITH_OTLP_TRACES_ENDPOINT")
    if env("LANGSMITH_ENDPOINT"):
        return env("LANGSMITH_ENDPOINT").rstrip("/") + "/otel/v1/traces"
    return "https://api.smith.langchain.com/otel/v1/traces"
