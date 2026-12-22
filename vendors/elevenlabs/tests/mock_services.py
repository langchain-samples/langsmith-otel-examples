"""Offline stand-ins for ElevenLabs and LangSmith, for the smoke test.

:9998  ElevenLabs API: list + GET ?format=opentelemetry, serving fixtures/conversation_otlp.json
       with the conversation ID rewritten to MOCK_CONVERSATION_ID
:9999  LangSmith: accepts any POST (OTLP at /otel/v1/traces, SDK runs at /runs/...), logs
       path and headers to MOCK_LOG; GET /info returns {} so the SDK uses defaults
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).parent.parent
CONV_ID = os.environ.get("MOCK_CONVERSATION_ID", "conv_mock_0001")
LOG = Path(os.environ.get("MOCK_LOG", "/tmp/mock_langsmith.log"))


def sample() -> dict:
    raw = (ROOT / "fixtures" / "conversation_otlp.json").read_text()
    data = json.loads(raw)
    old = next(
        a["value"]["stringValue"]
        for a in data["resourceSpans"][0]["resource"]["attributes"]
        if a["key"] == "elevenlabs.conversation_id"
    )
    old_trace = next(sp["traceId"] for ss in data["resourceSpans"][0]["scopeSpans"] for sp in ss["spans"])
    new_trace = hashlib.sha256(CONV_ID.encode()).hexdigest()[:32]
    return json.loads(raw.replace(old, CONV_ID).replace(old_trace, new_trace))


class ElevenLabs(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path.startswith("/v1/convai/conversations?"):
            body = {"conversations": [{"conversation_id": CONV_ID, "status": "done"}], "has_more": False}
        elif self.path.startswith(f"/v1/convai/conversations/{CONV_ID}"):
            body = {"conversation_id": CONV_ID, "status": "done", "transcript": [], "otlp_traces": sample()}
        else:
            self.send_error(404)
            return
        out = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *args):
        pass


class LangSmith(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")

    def do_POST(self):  # noqa: N802
        n = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(n)
        trace_id = hashlib.sha256(CONV_ID.encode()).hexdigest()[:32]
        # First fixture tool after mapping; smoke_deep_agent parents under this.
        # Same formula as mapping.span_id_for_tool_call (avoid importing mapping here).
        parent_span = hashlib.sha256(f"{CONV_ID}:tool:lookup_appointments:0".encode()).hexdigest()[:16]
        # JSON OTLP uses hex strings; protobuf OTLP uses raw bytes.
        entry = {
            "path": self.path,
            "content_type": self.headers.get("Content-Type"),
            "project": self.headers.get("Langsmith-Project"),
            "has_api_key": bool(self.headers.get("x-api-key")),
            "bytes": n,
            "has_conversation_id": CONV_ID.encode() in body,  # what links runs into one thread
            "has_trace_id": trace_id.encode() in body or bytes.fromhex(trace_id) in body,
            "has_parent_span_id": parent_span.encode() in body or bytes.fromhex(parent_span) in body,
        }
        with LOG.open("a") as f:
            f.write(json.dumps(entry) + "\n")
        self.send_response(200)
        self.send_header("Content-Type", "application/x-protobuf")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    LOG.write_text("")
    servers = [ThreadingHTTPServer(("0.0.0.0", 9998), ElevenLabs), ThreadingHTTPServer(("0.0.0.0", 9999), LangSmith)]
    for s in servers[1:]:
        threading.Thread(target=s.serve_forever, daemon=True).start()
    print("mock ElevenLabs :9998, mock LangSmith :9999", flush=True)
    servers[0].serve_forever()
