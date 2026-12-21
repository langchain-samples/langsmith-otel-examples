"""Pull finished ElevenLabs conversations and send them to LangSmith. No webhooks.

Polls the ElevenLabs API for completed conversations, fetches each one with
`GET /v1/convai/conversations/{id}?format=opentelemetry`, translates it, and
posts it to the collector (or straight to LangSmith with TRACE_VIA=direct). Only outbound HTTPS is needed, so it runs behind a
firewall. Progress is kept in .bridge_state.json so each call is sent once.

  uv run python -m demo.bridge.sync              # one pass over the last 24 hours
  uv run python -m demo.bridge.sync --watch      # keep polling every 30 seconds
  uv run python -m demo.bridge.sync --conversation-id conv_...   # one call
  uv run python -m demo.bridge.sync --since-hours 168            # backfill a week

Needs an ElevenLabs API key with ConvAI read access.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

import httpx
from dotenv import load_dotenv

from demo.bridge.otlp import export, trace_via

load_dotenv()

STATE_FILE = Path(os.environ.get("BRIDGE_STATE_FILE", ".bridge_state.json"))
FINAL_STATUSES = {"done", "failed"}


def eleven_client() -> httpx.Client:
    base = os.environ.get("ELEVENLABS_API_BASE", "https://api.elevenlabs.io").rstrip("/")
    return httpx.Client(
        base_url=f"{base}/v1/convai", headers={"xi-api-key": os.environ["ELEVENLABS_API_KEY"]}, timeout=30
    )


def load_state() -> dict:
    return json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {"sent": []}


def save_state(state: dict) -> None:
    state["sent"] = state["sent"][-5000:]
    STATE_FILE.write_text(json.dumps(state))


def list_finished(client: httpx.Client, since_unix: int, agent_id: str | None):
    """Yield IDs of conversations that started after `since_unix` and finished processing."""
    cursor = None
    while True:
        params: dict = {"page_size": 100, "call_start_after_unix": since_unix}
        if agent_id:
            params["agent_id"] = agent_id
        if cursor:
            params["cursor"] = cursor
        page = client.get("/conversations", params=params).raise_for_status().json()
        for conv in page.get("conversations", []):
            if conv.get("status") in FINAL_STATUSES:
                yield conv["conversation_id"]
        cursor = page.get("next_cursor")
        if not page.get("has_more") or not cursor:
            return


def send(client: httpx.Client, conversation_id: str) -> bool:
    conv = client.get(f"/conversations/{conversation_id}", params={"format": "opentelemetry"}).raise_for_status().json()
    if not conv.get("otlp_traces"):
        print(f"{conversation_id}: no otlp_traces in response, skipping")
        return False
    resp = export(conv)
    ok = resp.status_code < 300
    print(f"{conversation_id}: {trace_via()} {resp.status_code}")
    return ok


def run_once(since_hours: float, agent_id: str | None) -> int:
    state = load_state()
    sent = set(state["sent"])
    since = int(time.time() - since_hours * 3600)
    count = 0
    with eleven_client() as client:
        for cid in list_finished(client, since, agent_id):
            if cid in sent:
                continue
            if send(client, cid):
                state["sent"].append(cid)
                sent.add(cid)
                count += 1
    save_state(state)
    return count


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--watch", action="store_true", help="poll until interrupted")
    ap.add_argument("--interval", type=int, default=30, help="seconds between polls with --watch")
    ap.add_argument("--since-hours", type=float, default=24)
    ap.add_argument(
        "--agent-id",
        default=os.environ.get("ELEVENLABS_AGENT_ID") or None,
        help="only this agent (default: ELEVENLABS_AGENT_ID; pass '' for all agents)",
    )
    ap.add_argument("--conversation-id", action="append", help="send specific conversations and exit")
    args = ap.parse_args()

    if args.conversation_id:
        with eleven_client() as client:
            for cid in args.conversation_id:
                send(client, cid)
        return

    while True:
        n = run_once(args.since_hours, args.agent_id or None)
        print(f"sent {n} conversation(s)")
        if not args.watch:
            return
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
