"""Create (or update) the demo ElevenLabs agent and its client tool.

  uv run python -m demo.voice.setup_agent

Creates a client tool `ask_care_navigator` and a "Clinic front desk" agent that
uses it, allows text-only sessions, and writes ELEVENLABS_AGENT_ID and
ELEVENLABS_TOOL_ID to .env. Re-running updates both instead of making new ones.

A client tool runs in whatever process holds the conversation (voice/chat.py),
so the deep agent runs on your machine and ElevenLabs never needs to reach it.
"""

from __future__ import annotations

import os
from pathlib import Path

import httpx
from dotenv import load_dotenv, set_key

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"
load_dotenv(ENV_FILE)
TOOL_NAME = "ask_care_navigator"

PROMPT = """You are the front desk voice assistant for a multi-specialty clinic.
Greet callers, keep replies short and friendly, and confirm details back to them.

For anything about clinic policies, insurance coverage, referrals, or open appointment
times, call the ask_care_navigator tool with the caller's full question, including the plan
name and specialty if they gave them. Read its answer back in your own words. Never invent
policies, prices, or times. Do not read IDs or internal notes aloud.

This is a demo with synthetic data. Do not collect real health information."""

TOOL_CONFIG = {
    "type": "client",
    "name": TOOL_NAME,
    "description": "Ask the care navigator (a research agent) about clinic policies, insurance "
    "coverage, referrals, or available appointment slots. Returns a short spoken-style answer.",
    "expects_response": True,
    "response_timeout_secs": 90,
    "parameters": {
        "type": "object",
        "properties": {
            "question": {
                "type": "string",
                "description": "The caller's question in full, including plan name, specialty, and day if known.",
            }
        },
        "required": ["question"],
    },
}


def main() -> None:
    base = os.environ.get("ELEVENLABS_API_BASE", "https://api.elevenlabs.io").rstrip("/")
    client = httpx.Client(base_url=base, headers={"xi-api-key": os.environ["ELEVENLABS_API_KEY"]}, timeout=30)

    tool_id = os.environ.get("ELEVENLABS_TOOL_ID")
    if tool_id:
        tool = client.patch(f"/v1/convai/tools/{tool_id}", json={"tool_config": TOOL_CONFIG})
    else:
        tool = client.post("/v1/convai/tools", json={"tool_config": TOOL_CONFIG})
    if tool.status_code >= 300:
        raise SystemExit(f"Saving tool failed: HTTP {tool.status_code} {tool.text[:300]}")
    tool_id = tool_id or tool.json()["id"]
    print(f"Saved client tool {TOOL_NAME}: {tool_id}")

    prompt: dict = {"prompt": PROMPT, "tool_ids": [tool_id]}
    if llm := os.environ.get("ELEVENLABS_LLM"):
        prompt["llm"] = llm
    body = {
        "name": "Clinic front desk (LangSmith OTel demo)",
        "conversation_config": {
            "agent": {
                "first_message": "Hi, thanks for calling the clinic. How can I help you today?",
                "language": "en",
                "prompt": prompt,
            },
        },
        "platform_settings": {
            # Let voice/chat.py start text-only sessions (no audio billing, no microphone).
            "overrides": {"conversation_config_override": {"conversation": {"text_only": True}}},
        },
        "tags": ["langsmith-otel-demo"],
    }

    agent_id = os.environ.get("ELEVENLABS_AGENT_ID")
    if agent_id:
        resp = client.patch(f"/v1/convai/agents/{agent_id}", json=body)
        action = "Updated"
    else:
        resp = client.post("/v1/convai/agents/create", json=body)
        action = "Created"
    if resp.status_code >= 300:
        raise SystemExit(f"{action} agent failed: HTTP {resp.status_code} {resp.text[:300]}")
    agent_id = agent_id or resp.json()["agent_id"]
    print(f"{action} agent: {agent_id}")

    ENV_FILE.touch(exist_ok=True)
    set_key(str(ENV_FILE), "ELEVENLABS_AGENT_ID", agent_id)
    set_key(str(ENV_FILE), "ELEVENLABS_TOOL_ID", tool_id)
    print(f"Saved ELEVENLABS_AGENT_ID and ELEVENLABS_TOOL_ID to {ENV_FILE}")
    print(f"Open it: https://elevenlabs.io/app/agents/agents/{agent_id}")


if __name__ == "__main__":
    main()
