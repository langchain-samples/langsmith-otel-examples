"""Generate a synthetic ElevenLabs post-call OTLP JSON trace (no real data).

The shape follows https://elevenlabs.io/docs/eleven-agents/customization/opentelemetry-traces:
root `elevenlabs.conversation`, transcript spans `elevenlabs.recv.*`, and
`elevenlabs.tool.{name}` children of the agent span that called the tool.
"""

import json
import os
import time

TRACE_ID = os.urandom(16).hex()
START = int(time.time()) - 120  # call started two minutes ago
NS = 1_000_000_000


def s(key, value):
    if isinstance(value, bool):
        return {"key": key, "value": {"boolValue": value}}
    if isinstance(value, int):
        return {"key": key, "value": {"intValue": str(value)}}
    if isinstance(value, float):
        return {"key": key, "value": {"doubleValue": value}}
    return {"key": key, "value": {"stringValue": value}}


def span(name, start, end, attrs, parent=None, span_id=None, status=1):
    out = {
        "traceId": TRACE_ID,
        "spanId": span_id or os.urandom(8).hex(),
        "name": name,
        "kind": 1,
        "startTimeUnixNano": str(int(start * NS)),
        "endTimeUnixNano": str(int(end * NS)),
        "attributes": attrs,
        "status": {"code": status},
    }
    if parent:
        out["parentSpanId"] = parent
    return out


ROOT = os.urandom(8).hex()
MODEL = "gemini-2.5-flash"
turns = [
    (0, "agent", "Hi, this is the scheduling assistant. How can I help today?"),
    (4, "user", "I need to reschedule my follow-up appointment."),
    (9, "agent", "Sure. Let me look up your upcoming appointments."),
    (20, "user", "Thanks."),
    (22, "agent", "I found your appointment on Tuesday at 10 AM. Would Thursday at 2 PM work instead?"),
    (31, "user", "Yes, Thursday works."),
    (34, "agent", "Done. You're booked for Thursday at 2 PM. Anything else?"),
    (40, "user", "No, that's all."),
    (42, "agent", "Have a great day."),
]
DURATION = 46

spans = []
for i, (t, role, text) in enumerate(turns):
    end = turns[i + 1][0] if i + 1 < len(turns) else DURATION
    attrs = [s("elevenlabs.event.type", role), s("elevenlabs.turn.index", i)]
    if role == "user":
        attrs.append(s("elevenlabs.user.text", text))
        spans.append(span("elevenlabs.recv.user_transcript", START + t, START + end, attrs, ROOT))
        continue
    attrs += [
        s("elevenlabs.agent.text", text),
        s("elevenlabs.producing_llm", MODEL),
        s("elevenlabs.voice_id", "voice_abc123"),
        s("elevenlabs.turn.agent_id", "agent_demo"),
        # Turn 2 waits on a tool call, so it is slow (exercises collector/processors/elevenlabs at the repo root).
        s("elevenlabs.metric.convai_ttf_audio_since_silence_ms", 1874.6 if i == 2 else 812.4 + i),
        s("elevenlabs.metric.convai_llm_service_ttfb_ms", 341.2 + i),
        s("elevenlabs.metric.convai_tts_service_ttfb_ms", 120.7),
        s("elevenlabs.llm_usage.%s.input" % MODEL, json.dumps({"tokens": 900 + 50 * i, "price": 0.00027})),
        s("elevenlabs.llm_usage.%s.input_cache_read" % MODEL, json.dumps({"tokens": 600, "price": 0.00002})),
        s("elevenlabs.llm_usage.%s.output_total" % MODEL, json.dumps({"tokens": 25 + i, "price": 0.00006})),
    ]
    if i == 0:
        attrs = [a for a in attrs if not a["key"].startswith("elevenlabs.metric")]
    agent_id = os.urandom(8).hex()
    spans.append(span("elevenlabs.recv.agent_response", START + t, START + end, attrs, ROOT, agent_id))
    if i == 2:
        spans.append(
            span(
                "elevenlabs.tool.lookup_appointments",
                START + t,
                START + t + 1.42,
                [
                    s("elevenlabs.event.type", "client_tool_call"),
                    s("elevenlabs.tool.name", "lookup_appointments"),
                    s("elevenlabs.tool.latency_ms", 1420.0),
                    s("elevenlabs.tool.params", json.dumps({"patient_ref": "demo-001"})),
                    s("elevenlabs.tool.result", json.dumps({"appointments": [{"id": "apt_1", "when": "Tue 10:00"}]})),
                ],
                agent_id,
            )
        )
    if i == 6:
        spans.append(
            span(
                "elevenlabs.tool.reschedule_appointment",
                START + t,
                START + t + 0.9,
                [
                    s("elevenlabs.event.type", "client_tool_call"),
                    s("elevenlabs.tool.name", "reschedule_appointment"),
                    s("elevenlabs.tool.latency_ms", 900.0),
                    s("elevenlabs.tool.params", json.dumps({"appointment_id": "apt_1", "new_time": "Thu 14:00"})),
                    s("elevenlabs.tool.result", json.dumps({"status": "confirmed"})),
                ],
                agent_id,
            )
        )

root = span(
    "elevenlabs.conversation",
    START,
    START + DURATION,
    [
        s("elevenlabs.agent_id", "agent_demo"),
        s("elevenlabs.agent_name", "Scheduling Assistant (demo)"),
        s("elevenlabs.conversation_id", "conv_demo_%s" % TRACE_ID[:12]),
        s("elevenlabs.status", "done"),
        s("elevenlabs.session.duration_ms", DURATION * 1000),
        s("elevenlabs.source", "post_call_webhook"),
        s("elevenlabs.environment", "staging"),
        s("elevenlabs.user_id", "caller-demo-001"),
        s("elevenlabs.cost", 412),
        s("elevenlabs.termination_reason", "end_call tool was called"),
        s("elevenlabs.analysis.call_successful", "success"),
        s(
            "elevenlabs.analysis.transcript_summary",
            "Caller rescheduled a follow-up from Tuesday 10 AM to Thursday 2 PM.",
        ),
        s(
            "elevenlabs.analysis.evaluation_criteria_results.resolved",
            json.dumps({"criteria_id": "resolved", "result": "success", "rationale": "Appointment moved."}),
        ),
        s("elevenlabs.dynamic_variable.clinic", "Demo Clinic"),
        s("elevenlabs.telephony.direction", "inbound"),
    ],
    span_id=ROOT,
)

payload = {
    "resourceSpans": [
        {
            "resource": {
                "attributes": [
                    s("service.name", "elevenlabs-convai"),
                    s("elevenlabs.conversation_id", "conv_demo_%s" % TRACE_ID[:12]),
                    s("elevenlabs.agent_id", "agent_demo"),
                ]
            },
            "scopeSpans": [{"scope": {"name": "elevenlabs.convai", "version": "1.0.0"}, "spans": [root, *spans]}],
        }
    ]
}

if __name__ == "__main__":
    print(json.dumps(payload, indent=2))
