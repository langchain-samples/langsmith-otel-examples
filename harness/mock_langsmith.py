"""Stand-in for LangSmith's OTLP endpoint, for offline tests. Stdlib only.

  python -m harness.mock_langsmith            # listens on :9999

Accepts any POST and appends one JSON line per request to MOCK_LOG (default
/tmp/harness_mock_langsmith.log) with the path, content type, and LangSmith headers.
It doesn't decode bodies: the collector sends gzipped protobuf. To see what the
collector exported, read its file archive instead (harness/collector_check.sh does).
"""

from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

LOG = Path(os.environ.get("MOCK_LOG", "/tmp/harness_mock_langsmith.log"))
PORT = int(os.environ.get("MOCK_PORT", "9999"))


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self._reply(b"{}")

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        entry = {
            "path": self.path,
            "content_type": self.headers.get("Content-Type"),
            "project": self.headers.get("Langsmith-Project"),
            "has_api_key": bool(self.headers.get("x-api-key")),
        }
        with LOG.open("a") as f:
            f.write(json.dumps(entry) + "\n")
        self._reply(b"{}")

    def _reply(self, body: bytes) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
