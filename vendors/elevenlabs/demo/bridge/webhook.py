"""Optional push mode: receive ElevenLabs post-call webhooks and forward to the collector.

Use this instead of demo.bridge.sync when you can expose a public HTTPS endpoint and
want traces seconds after each call. Setup is in the README ("Push mode").

  ELEVENLABS_WEBHOOK_SECRET=... uv run uvicorn demo.bridge.webhook:app --port 8080
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import time

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request

from demo.bridge.otlp import export

load_dotenv()
log = logging.getLogger("demo.bridge.webhook")
SIGNATURE_TOLERANCE_SECS = 30 * 60  # same window as the ElevenLabs SDK

app = FastAPI()


def verify_signature(body: bytes, header: str | None, secret: str, now: float | None = None) -> None:
    """Check `ElevenLabs-Signature: t={unix},v0={hex hmac_sha256(secret, f"{t}.{body}")}`."""
    if not header:
        raise HTTPException(401, "missing ElevenLabs-Signature")
    parts = dict(p.split("=", 1) for p in header.split(",") if "=" in p)
    ts, sig = parts.get("t"), parts.get("v0")
    if not ts or not sig or not ts.isdigit():
        raise HTTPException(401, "malformed ElevenLabs-Signature")
    if abs((now or time.time()) - int(ts)) > SIGNATURE_TOLERANCE_SECS:
        raise HTTPException(401, "stale ElevenLabs-Signature")
    expected = hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, sig):
        raise HTTPException(401, "bad ElevenLabs-Signature")


@app.post("/elevenlabs/webhook")
async def elevenlabs_webhook(request: Request):
    body = await request.body()
    verify_signature(body, request.headers.get("elevenlabs-signature"), os.environ["ELEVENLABS_WEBHOOK_SECRET"])
    payload = json.loads(body)

    event_type = payload.get("type")
    if event_type and not event_type.endswith("_otel"):
        return {"ignored": event_type}  # audio, JSON transcripts, call-initiation failures

    resp = export(payload)
    if resp.status_code >= 300:
        log.error("trace rejected: %s %s", resp.status_code, resp.text[:300])
        raise HTTPException(502, "trace rejected downstream")  # 5xx: ElevenLabs retries if enabled
    return {"ok": True}


@app.get("/healthz")
def healthz():
    return {"ok": True}
