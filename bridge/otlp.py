"""Post an OTLP JSON trace to the collector's OTLP/HTTP receiver."""

from __future__ import annotations

import json
import os

import httpx

from bridge.transform import transform


def collector_traces_url() -> str:
    return os.environ.get("OTEL_COLLECTOR_URL", "http://localhost:4318").rstrip("/") + "/v1/traces"


def export(elevenlabs_otlp: dict, client: httpx.Client | None = None) -> httpx.Response:
    """Translate an ElevenLabs OTLP export and send it to the collector."""
    body = json.dumps(transform(elevenlabs_otlp))
    headers = {"Content-Type": "application/json"}
    if client is not None:
        return client.post(collector_traces_url(), content=body, headers=headers)
    return httpx.post(collector_traces_url(), content=body, headers=headers, timeout=30)
