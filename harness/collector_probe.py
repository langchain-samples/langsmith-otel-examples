"""Synthetic spans that exercise collector rules the vendor fixtures don't reach.

  python -m harness.collector_probe send http://localhost:4318/v1/traces
  python -m harness.collector_probe check collector/data/traces.jsonl

The spans carry PII keys in resource, span and span event attributes, LiveKit STT and TTS
spans (a model name but no inference operation), and a source the app set itself. They
are tagged source=probe, so the per-vendor checks in harness.check ignore them.
"""

from __future__ import annotations

import json
import re
import sys
import time
import urllib.request
from pathlib import Path

from harness.core import attrs, iter_spans, read_archive

SOURCE = "probe"
PII = {
    "lk.pii.participant_identity": "sip_+15551230000",
    "lk.pii.sip.phoneNumber": "+15551230000",
    "lk.sip.trunkPhoneNumber": "+15559870000",
    "lk.pii.room_name": "call-+15551230000",
    "elevenlabs.dynamic_variable.system__caller_id": "+15551230000",
    "langsmith.metadata.dynamic_variable_system__caller_id": "+15551230000",
    "elevenlabs.telephony.from_number": "+15551230000",
}
# Kept: LiveKit's turn text feeds input.value/output.value.
KEEP = {"lk.pii.user_input": "where is my order"}


def _kv(d: dict) -> list[dict]:
    return [{"key": k, "value": {"stringValue": v}} for k, v in d.items()]


def payload() -> dict:
    now = time.time_ns()

    def span(i: int, name: str, extra: dict, events: list | None = None) -> dict:
        return {
            "traceId": "0" * 31 + "1",
            "spanId": f"{i:016x}",
            "name": name,
            "kind": 1,
            "startTimeUnixNano": str(now - 1_000_000),
            "endTimeUnixNano": str(now),
            "attributes": _kv({"langsmith.metadata.source": SOURCE, **extra}),
            "events": events or [],
        }

    return {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": _kv({"service.name": "probe-agent", "lk.pii.participant_identity": "sip_+1555"})
                },
                "scopeSpans": [
                    {
                        "scope": {"name": "livekit-agents"},
                        "spans": [
                            span(
                                1,
                                "agent_turn",
                                {**PII, **KEEP},
                                [{"name": "participant_linked", "timeUnixNano": str(now), "attributes": _kv(PII)}],
                            ),
                            span(2, "user_turn", {"gen_ai.request.model": "deepgram/nova-3"}),
                            span(3, "tts_request", {"gen_ai.request.model": "cartesia/sonic-3"}),
                            span(
                                4,
                                "llm_request",
                                {"gen_ai.request.model": "gpt-4.1-mini", "gen_ai.operation.name": "chat"},
                            ),
                        ],
                    }
                ],
            }
        ]
    }


def send(url: str) -> None:
    req = urllib.request.Request(
        url, data=json.dumps(payload()).encode(), headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        print(f"probe: HTTP {resp.status} -> {url}")


def check(archive: Path) -> list[str]:
    errors = []
    text = archive.read_text()
    for key in PII:
        if re.search(rf'"key":\s*"{re.escape(key)}"', text):
            errors.append(f"{key} not redacted")
    spans = {
        sp["name"]: attrs(sp)
        for _, _, sp in iter_spans(read_archive(archive))
        if attrs(sp).get("langsmith.metadata.source") == SOURCE
    }
    if len(spans) != 4:
        return errors + [f"expected 4 probe spans with source={SOURCE!r} kept, got {len(spans)}"]
    for name in ("user_turn", "tts_request"):
        if spans[name].get("langsmith.span.kind") != "chain":
            errors.append(f"{name}: STT/TTS span not marked as a chain")
    if "langsmith.span.kind" in spans["llm_request"]:
        errors.append("llm_request: model call should stay an LLM run")
    if spans["agent_turn"].get("input.value") != KEEP["lk.pii.user_input"]:
        errors.append("agent_turn: input.value not copied from lk.pii.user_input")
    return errors


def main() -> int:
    if len(sys.argv) != 3 or sys.argv[1] not in ("send", "check"):
        print(__doc__)
        return 2
    if sys.argv[1] == "send":
        send(sys.argv[2])
        return 0
    errors = check(Path(sys.argv[2]))
    for e in errors:
        print(f"FAIL: {e}")
    if not errors:
        print("probe: PII removed from resource, span and event attributes; STT/TTS spans are chains; app source kept")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
