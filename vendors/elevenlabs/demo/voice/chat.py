"""Talk to the ElevenLabs agent; its tool calls run the deep agent locally.

  uv run python -m demo.voice.chat           # type messages (text-only session)
  uv run python -m demo.voice.chat --mic     # speak (needs `uv sync --extra mic`)

Try: "Does the Gold PPO plan cover physical therapy? When's the next opening?"
Type /quit (or Ctrl+C with --mic) to hang up. The script prints the
conversation ID; run `uv run python -m demo.bridge.sync` once ElevenLabs finishes
post-call analysis (usually under a minute) to send the call to LangSmith.
"""

from __future__ import annotations

import argparse
import os
import signal
import threading
from collections import defaultdict

from dotenv import load_dotenv
from elevenlabs.client import ElevenLabs
from elevenlabs.conversational_ai.conversation import ClientTools, Conversation

load_dotenv()

from demo.deep_agent.agent import ask, flush_traces  # noqa: E402  (configures OTel tracing first)

TOOL_NAME = "ask_care_navigator"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mic", action="store_true", help="use microphone and speakers instead of text")
    args = ap.parse_args()

    client = ElevenLabs(api_key=os.environ["ELEVENLABS_API_KEY"])
    holder: dict[str, Conversation] = {}
    agent_done = threading.Event()
    tool_counts: dict[str, int] = defaultdict(int)
    tool_counts_lock = threading.Lock()

    def ask_care_navigator(params: dict) -> str:
        conv = holder["conversation"]
        question = params.get("question", "")
        with tool_counts_lock:
            idx = tool_counts[TOOL_NAME]
            tool_counts[TOOL_NAME] = idx + 1
        print(f"\n  [tool] care navigator <- {question!r}")
        answer = ask(
            question,
            conversation_id=conv._conversation_id,
            parent_tool=TOOL_NAME,
            tool_call_index=idx,
        )
        print(f"  [tool] care navigator -> {answer!r}")
        return answer

    tools = ClientTools()
    tools.register(TOOL_NAME, ask_care_navigator)

    audio = None
    if args.mic:
        from elevenlabs.conversational_ai.default_audio_interface import DefaultAudioInterface

        audio = DefaultAudioInterface()

    def on_agent(text: str) -> None:
        print(f"\nagent: {text}")
        agent_done.set()

    conversation = Conversation(
        client,
        os.environ["ELEVENLABS_AGENT_ID"],
        requires_auth=True,
        audio_interface=audio,  # None = text-only session
        client_tools=tools,
        callback_agent_response=on_agent,
        callback_user_transcript=(lambda t: print(f"\nyou: {t}")) if args.mic else None,
    )
    holder["conversation"] = conversation
    conversation.start_session()

    try:
        if args.mic:
            signal.signal(signal.SIGINT, lambda *_: conversation.end_session())
            conversation.wait_for_session_end()
        else:
            agent_done.wait(15)  # first message
            while True:
                text = input("\nyou> ").strip()
                if text in {"/quit", "/exit", "quit", "exit"}:
                    break
                if text:
                    agent_done.clear()
                    conversation.send_user_message(text)
                    agent_done.wait(120)
            conversation.end_session()
    except (KeyboardInterrupt, EOFError):
        conversation.end_session()

    conversation_id = conversation.wait_for_session_end()
    flush_traces()
    print(f"\nConversation ID: {conversation_id}")
    print("Next: uv run python -m demo.bridge.sync   (after post-call analysis finishes)")


if __name__ == "__main__":
    main()
