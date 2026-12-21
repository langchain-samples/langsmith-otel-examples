"""Post an ElevenLabs trace as OTLP JSON, through the collector or straight to LangSmith.

TRACE_VIA=collector (default): POST ElevenLabs' export unchanged to the local collector. Its
                               elevenlabs processor maps it, and the collector adds LangSmith
                               auth, the source tag, redaction, and fan-out.
TRACE_VIA=direct:              translate with mapping.py here, then POST to LangSmith's OTLP
                               endpoint with auth headers. No collector.
"""

from __future__ import annotations

import json
import os

import httpx

from mapping import transform, unwrap

DEFAULT_LANGSMITH_OTLP = "https://api.smith.langchain.com/otel/v1/traces"


def trace_via() -> str:
    via = os.environ.get("TRACE_VIA", "collector").strip().lower() or "collector"
    if via not in ("collector", "direct"):
        raise ValueError(f"TRACE_VIA must be 'collector' or 'direct', not {via!r}")
    return via


def destination() -> tuple[str, dict[str, str]]:
    """URL and headers for the current TRACE_VIA. LangSmith needs Content-Type exactly application/json."""
    headers = {"Content-Type": "application/json"}
    if trace_via() == "collector":
        return os.environ.get("OTEL_COLLECTOR_URL", "http://localhost:4318").rstrip("/") + "/v1/traces", headers
    headers["x-api-key"] = os.environ["LANGSMITH_API_KEY"]
    headers["Langsmith-Project"] = os.environ.get("LANGSMITH_PROJECT", "elevenlabs-deepagent-demo")
    if os.environ.get("LANGSMITH_WORKSPACE_ID"):
        headers["X-Tenant-Id"] = os.environ["LANGSMITH_WORKSPACE_ID"]
    endpoint = os.environ.get("LANGSMITH_OTLP_TRACES_ENDPOINT")
    if not endpoint and os.environ.get("LANGSMITH_ENDPOINT"):
        endpoint = os.environ["LANGSMITH_ENDPOINT"].rstrip("/") + "/otel/v1/traces"
    return endpoint or DEFAULT_LANGSMITH_OTLP, headers


def export(elevenlabs_otlp: dict, client: httpx.Client | None = None) -> httpx.Response:
    """Send an ElevenLabs OTLP export to the collector, or translate it and send it to LangSmith."""
    url, headers = destination()
    otlp = transform(elevenlabs_otlp) if trace_via() == "direct" else unwrap(elevenlabs_otlp)
    body = json.dumps(otlp)
    if client is not None:
        return client.post(url, content=body, headers=headers)
    return httpx.post(url, content=body, headers=headers, timeout=30)
